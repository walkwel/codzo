"""Attempt lifecycle for multi-round assessments.

An attempt that uses rounds stores its lifecycle in ``Candidate.attempt_state``::

    phase   ready -> active <-> between -> done
    rounds  [{key, duration, started_at, deadline, ended_at, end_reason}, ...]
    lock    {violations, open: {kind, since, deadline} | None}

Every transition that only depends on time (a round running out, the next round
opening automatically) is derived by :func:`resolve` from the stored state and the
current server time, so reads never need a write and a candidate who disconnects
cannot pause a timer. Writes persist the resolved state under the candidate lock.

``attempt_state`` is NULL for attempts that use the original single-round flow;
every helper here leaves those attempts unchanged.
"""
from __future__ import annotations

import copy
import logging
import threading
import time as _time
from collections import defaultdict, deque

from sqlalchemy import select

from .database import Assessment, Candidate, IntegrityEvent, Presence, ResponseChoice, Submission, now

logger = logging.getLogger(__name__)

ROUND_KEYS = ("aptitude", "coding")
ROUND_TITLES = {"aptitude": "Aptitude & Technical questionnaire ", "coding": "Coding"}
# A finished round leads to a short introduction screen; the next round starts on
# the candidate's click or automatically after this many seconds.
TRANSITION_SECONDS = 60
# Answer saves already in flight when a round's deadline passes are still accepted.
SAVE_GRACE_SECONDS = 2.0

FINISH_REASONS = {"submitted", "expired", "closed", "auto_submitted", "connection_lost", "terminated"}

# Secure-window policy. Assessments created through the API without a policy keep
# the original behaviour; the administrator interface sends RECOMMENDED values.
PROCTORING_DEFAULTS = {
    "lockdown": False,            # fullscreen secure window with grace-period enforcement
    "grace_seconds": 15,          # time allowed to restore the window after a break
    "max_violations": 3,          # breaks allowed; the next one auto-submits (0 = no limit)
    "camera": "off",              # off | optional | required : periodic webcam snapshots
                                  # (optional: used when the computer has a working camera)
    "screen": "off",              # off | required : entire-screen share snapshots
    "snapshot_interval_seconds": 60,
    "block_clipboard": False,     # block copy/cut/context menu and paste from outside the test
    "single_monitor": False,      # refuse to start (and flag) with an extended display
    "chromium_only": False,       # require Chrome/Edge so Escape can be captured
    "reconnect_grace_seconds": 180,
    "single_session": False,      # a new sign-in ends the candidate's other sessions
    "watermark": False,           # roll-number watermark over questions
    "seb_config_key": "",         # optional Safe Exam Browser Config Key (64 hex)
}
RECOMMENDED_PROCTORING = {**PROCTORING_DEFAULTS, "lockdown": True, "camera": "optional", "block_clipboard": True,
                          "single_monitor": True, "single_session": True, "watermark": True}

# Lock-breaking signals open a grace window; the others are recorded evidence.
BREAKING_SIGNALS = {"fullscreen_exit", "tab_hidden", "window_blur", "screen_share_ended", "camera_ended",
                    "multiple_displays", "page_unload"}
SIGNAL_SEVERITY = {
    "fullscreen_exit": "high", "tab_hidden": "high", "window_blur": "high", "screen_share_ended": "high",
    "camera_ended": "high", "multiple_displays": "high", "page_unload": "high", "devtools_shortcut": "high",
    "external_paste_blocked": "medium", "copy_blocked": "medium", "cut_blocked": "medium", "context_menu_blocked": "low",
    "print_blocked": "medium", "shortcut_blocked": "low", "escape_pressed": "low", "duplicate_tab": "high",
    "offline": "medium", "online": "info", "lock_restored": "info", "keyboard_lock_unavailable": "medium",
    "camera_unavailable": "high", "screen_share_unavailable": "high", "face_not_visible": "medium",
    "visibility_hidden": "medium", "visibility_visible": "info", "paste": "low", "connection_restored": "info",
}


class CandidateRateLimiter:
    """Per-candidate sliding window kept in process memory.

    Database-backed throttles cost a write per call and per-IP limits would punish
    whole colleges behind one NAT address; these limits only stop a single
    candidate's script from flooding answer saves, heartbeats or signals.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.calls: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        moment = _time.monotonic()
        with self.lock:
            calls = self.calls[key]
            while calls and moment - calls[0] > window:
                calls.popleft()
            if len(calls) >= limit:
                return False
            calls.append(moment)
            if len(self.calls) > 20000:
                self.calls = defaultdict(deque, {k: v for k, v in self.calls.items() if v and moment - v[-1] < 120})
            return True


rate_limiter = CandidateRateLimiter()


def limit_candidate(candidate_id: str, scope: str, count: int, window: float = 60.0):
    if not rate_limiter.allow(f"{scope}:{candidate_id}", count, window):
        from fastapi import HTTPException
        raise HTTPException(429, "Too many requests. Please wait a moment; your work is saved.", headers={"Retry-After": "5"})


def proctoring_policy(assessment: Assessment) -> dict:
    return {**PROCTORING_DEFAULTS, **(assessment.proctoring or {})}


def candidate_policy(candidate: Candidate, assessment: Assessment) -> dict:
    """The secure-window policy as it applies to one candidate.

    An administrator can let a single candidate continue without a camera when the
    assessment requires one (no webcam, a broken driver). For that candidate the
    camera becomes optional: it is used if it works and never ends the attempt.
    """
    policy = proctoring_policy(assessment)
    if policy["camera"] == "required" and (candidate.attempt_state or {}).get("camera_exempt"):
        policy = {**policy, "camera": "optional", "camera_exempt": True}
    return policy


def uses_rounds(assessment: Assessment) -> bool:
    return bool(assessment.rounds)


def round_plan(assessment: Assessment) -> list[dict]:
    """Enabled rounds in their fixed order (aptitude first, then coding)."""
    plan = []
    for key in ROUND_KEYS:
        config = (assessment.rounds or {}).get(key) or {}
        if config.get("enabled"):
            plan.append({"key": key, "title": config.get("title") or ROUND_TITLES[key],
                         "duration": int(config.get("duration_minutes") or assessment.duration_minutes) * 60})
    return plan


def new_state(assessment: Assessment) -> dict:
    return {"v": 3, "phase": "ready", "index": 0,
            "rounds": [{"key": r["key"], "duration": r["duration"], "started_at": None, "deadline": None,
                        "ended_at": None, "end_reason": None} for r in round_plan(assessment)],
            "consent": None, "paper": None, "lock": {"violations": 0, "open": None}, "resume": None, "resumes": 0}


def resolve(state: dict, overall_deadline: float, timestamp: float) -> dict:
    """Apply every time-driven transition up to ``timestamp`` (pure; returns a copy)."""
    s = copy.deepcopy(state)
    if s.get("phase") in {"ready", "done"}:
        return s
    rounds = s["rounds"]
    i = s.get("index", 0)
    while i < len(rounds):
        r = rounds[i]
        if r["started_at"] is None:
            # Only later rounds reach this point: the first one starts explicitly.
            previous_end = rounds[i - 1]["ended_at"] if i else timestamp
            if previous_end >= overall_deadline or timestamp >= overall_deadline:
                # No overall time left: this round never opens.
                r.update(ended_at=min(timestamp, overall_deadline), end_reason="not_started")
                i += 1
                continue
            opens_at = previous_end + TRANSITION_SECONDS
            if timestamp >= opens_at:
                r.update(started_at=opens_at, deadline=min(opens_at + r["duration"], overall_deadline), auto_started=True)
            else:
                s.update(index=i, phase="between", opens_at=opens_at)
                return s
        if r["ended_at"] is None:
            if timestamp >= r["deadline"]:
                r.update(ended_at=r["deadline"], end_reason="time_up")
            else:
                s.update(index=i, phase="active")
                s.pop("opens_at", None)
                return s
        i += 1
    s.update(index=len(rounds) - 1, phase="done")
    s.pop("opens_at", None)
    return s


def current_round(state: dict | None) -> str | None:
    """Key of the round accepting answers in a *resolved* state."""
    if not state or state.get("phase") != "active":
        return None
    return state["rounds"][state["index"]]["key"]


def round_entry(state: dict, key: str) -> dict | None:
    return next((r for r in state.get("rounds", []) if r["key"] == key), None)


def state_view(candidate: Candidate, assessment: Assessment, timestamp: float | None = None) -> dict | None:
    """Round summary for API responses (works for unpersisted transitions)."""
    if not candidate.attempt_state:
        return None
    timestamp = timestamp or now()
    s = candidate.attempt_state if candidate.finalized_at else resolve(candidate.attempt_state, candidate.deadline, timestamp)
    titles = {r["key"]: r["title"] for r in round_plan(assessment)}
    phase = "done" if candidate.finalized_at else s.get("phase")
    # An approved resume waits on the ready page; its round is paused, not running.
    resuming = phase == "ready" and bool(s.get("resume"))
    rounds = []
    for index, r in enumerate(s["rounds"]):
        if r.get("end_reason") == "not_started":
            status = "skipped"
        elif r.get("ended_at") is not None:
            status = "completed"
        elif r.get("started_at") is not None:
            status = "paused" if resuming else "active"
        else:
            status = "upcoming"
        rounds.append({"key": r["key"], "title": titles.get(r["key"], ROUND_TITLES.get(r["key"], r["key"])),
                       "duration_minutes": round(r["duration"] / 60), "started_at": r.get("started_at"),
                       "deadline": r.get("deadline"), "ended_at": r.get("ended_at"), "end_reason": r.get("end_reason"),
                       "status": status, "index": index})
    current = s["rounds"][s["index"]] if phase in {"active", "between"} else None
    lock = s.get("lock") or {}
    return {"phase": phase, "round": current["key"] if current and phase == "active" else None,
            "round_deadline": current.get("deadline") if current and phase == "active" else None,
            "next_round": current["key"] if current and phase == "between" else None,
            "next_opens_at": s.get("opens_at") if phase == "between" else None,
            "rounds": rounds, "violations": lock.get("violations", 0),
            "lock_open": lock.get("open"), "resume": s.get("resume"), "resuming": resuming,
            "consented_at": (s.get("consent") or {}).get("at")}


def candidate_status(candidate: Candidate, assessment: Assessment, timestamp: float | None = None) -> str:
    timestamp = timestamp or now()
    if candidate.finalized_at:
        return "completed" if candidate.finish_reason == "submitted" else candidate.finish_reason or "completed"
    state = candidate.attempt_state
    if state:
        if state.get("phase") == "ready":
            if assessment.status != "published":
                return "closed"
            if assessment.ends_at and timestamp >= assessment.ends_at:
                return "expired"
            return "ready"
        if resolve(state, candidate.deadline, timestamp).get("phase") == "done":
            return "expired"
    if timestamp >= candidate.deadline:
        return "expired"
    if assessment.status != "published":
        return "closed"
    return "in_progress"


def round_open(candidate: Candidate, assessment: Assessment, key: str, timestamp: float | None = None, grace: float = 0.0) -> bool:
    """Whether ``key`` currently accepts work. Legacy attempts only have the coding round."""
    timestamp = timestamp or now()
    if candidate.finalized_at or assessment.status != "published":
        return False
    if not candidate.attempt_state:
        return key == "coding" and timestamp < candidate.deadline
    s = resolve(candidate.attempt_state, candidate.deadline, timestamp - grace)
    if current_round(s) == key:
        return True
    if grace > 0:
        # A request or the supervisor may already have recorded the round as ended on
        # time; work arriving within the grace window after that deadline still belongs
        # to it. A round the candidate submitted early gets no grace.
        r = round_entry(candidate.attempt_state, key)
        return bool(r and r.get("end_reason") == "time_up" and r.get("ended_at") is not None
                    and timestamp - grace < r["ended_at"])
    return False


def has_round(assessment: Assessment, key: str) -> bool:
    if not uses_rounds(assessment):
        return key == "coding"
    return any(r["key"] == key for r in round_plan(assessment))


def record_event(db, candidate_id: str, kind: str, detail: str = "", *, severity: str | None = None, round_key: str | None = None):
    db.add(IntegrityEvent(candidate_id=candidate_id, kind=kind[:40], detail=(detail or "")[:500],
                          severity=severity or SIGNAL_SEVERITY.get(kind, "info"), round=round_key))


def activate_written(db, candidate, assessment, configured):
    """Called under Assessment/Candidate locks on finish and by the queue poller."""
    if candidate_status(candidate, assessment) in {"in_progress", "ready"}:
        return
    from .router import counted_ids
    choices = db.scalars(select(ResponseChoice).where(ResponseChoice.candidate_id == candidate.id)).all()
    # Every problem's latest written approach, also where code was submitted after it.
    written = [sid for sid in (counted_ids(choice)["written"] for choice in choices) if sid]
    if not written:
        return
    if not candidate.finalized_at:
        candidate.finalized_at = now()
        candidate.finish_reason = "expired" if now() >= candidate.deadline else "closed"
    candidate.written_locked_at = candidate.written_locked_at or now()
    for submission_id in written:
        row = db.get(Submission, submission_id)
        # "superseded" here: a worker from before both answers were kept discarded this grade
        # during the deploy because later code had been submitted. It counts, so grade it again.
        if row and row.status in {"awaiting_finish", "blocked_config", "superseded"}:
            row.status = "queued" if configured else "blocked_config"
            row.error = None if configured else "Written grading is waiting for administrator configuration. Your response is saved."
            row.lease_owner, row.lease_until = None, None


def finalize(db, candidate: Candidate, assessment: Assessment, reason: str, configured: bool, timestamp: float | None = None,
             detail: str = "") -> bool:
    """End the attempt (idempotent). Returns True when this call ended it."""
    timestamp = timestamp or now()
    if candidate.finalized_at:
        activate_written(db, candidate, assessment, configured)
        return False
    if candidate.attempt_state:
        candidate.attempt_state = _ended_state(resolve(candidate.attempt_state, candidate.deadline, timestamp), timestamp, reason)
    if reason == "submitted":
        reason = "submitted" if timestamp < candidate.deadline and assessment.status == "published" else \
            "expired" if timestamp >= candidate.deadline else "closed"
    candidate.finalized_at = min(timestamp, candidate.deadline) if reason in {"expired"} else timestamp
    candidate.finish_reason = reason
    if reason not in {"submitted", "expired", "closed"}:
        record_event(db, candidate.id, reason, detail or reason.replace("_", " "), severity="high")
    activate_written(db, candidate, assessment, configured)
    return True


def _ended_state(s: dict, timestamp: float, reason: str) -> dict:
    """A resolved state with its open rounds ended at ``timestamp`` (as when an attempt finishes)."""
    for r in s["rounds"]:
        if r["started_at"] is not None and r["ended_at"] is None:
            # "ended" marks the round that was in progress, so a reopen resumes it.
            r.update(ended_at=min(timestamp, r["deadline"]), end_reason="ended", ended_by=reason)
        elif r["started_at"] is None and r["ended_at"] is None:
            r.update(ended_at=timestamp, end_reason="not_started")
    lock = s.get("lock") or {}
    lock["open"] = None
    s.update(phase="done", lock=lock)
    s.pop("opens_at", None)
    return s


class TransitionError(ValueError):
    """An invalid lifecycle request (wrong round, already started, ...)."""


def round_used_seconds(state: dict | None, key: str, timestamp: float) -> float | None:
    """Seconds round ``key`` has run for this candidate: from its start to its end (or
    ``timestamp`` while it runs), without the time it waited for a resume after a reopen.
    ``state`` should be resolved. None when the round never started."""
    r = next((r for r in (state or {}).get("rounds", []) if r.get("key") == key), None)
    if not r or r.get("started_at") is None:
        return None
    used = float(r.get("used_before") or 0)
    if r.get("waiting"):
        return used  # reopened; the clock restarts when the candidate presses Start
    start = r.get("resumed_at") or r["started_at"]
    end = r["ended_at"] if r.get("ended_at") is not None else min(timestamp, r.get("deadline") or timestamp)
    return used + max(0.0, end - start)


def time_used(candidate: Candidate, assessment: Assessment, key: str, timestamp: float | None = None) -> float | None:
    """Seconds the candidate spent in round ``key``, from the server's clock. The original
    single-round flow is all coding: start to finish, less any time it was closed before a reopen."""
    timestamp = timestamp or now()
    if not candidate.attempt_state:
        if key != "coding":
            return None
        end = candidate.finalized_at if candidate.finalized_at is not None else min(timestamp, candidate.deadline)
        return max(0.0, end - candidate.started_at - float(candidate.paused_seconds or 0))
    state = candidate.attempt_state
    if candidate.finalized_at is None:
        state = resolve(state, candidate.deadline, timestamp)
    return round_used_seconds(state, key, timestamp)


def not_open_yet(assessment: Assessment, timestamp: float) -> bool:
    """Before the opening time. Only a reopen scheduled for later leaves joined candidates
    waiting here: a normal publish lets nobody join before it opens."""
    return bool(assessment.starts_at and timestamp < assessment.starts_at)


def opens_message(assessment: Assessment) -> str:
    from .mail import format_time  # the same local time as the invitation emails
    return f"This assessment opens on {format_time(assessment.starts_at)}."


def placeholder_deadline(assessment: Assessment, timestamp: float) -> float:
    """``Candidate.deadline`` is required; before Start it only bounds the ready page."""
    return assessment.ends_at or timestamp + 7 * 86400


def start_attempt(candidate: Candidate, assessment: Assessment, consent: dict, timestamp: float | None = None):
    """Begin the overall timer and the first round, or resume an approved reopen."""
    timestamp = timestamp or now()
    s = copy.deepcopy(candidate.attempt_state)
    if s.get("phase") != "ready":
        raise TransitionError("This assessment has already started")
    if not_open_yet(assessment, timestamp):
        raise TransitionError(opens_message(assessment))
    resume = s.get("resume")
    if resume:
        overall = timestamp + resume["overall_remaining"]
        if assessment.ends_at:
            overall = min(overall, assessment.ends_at)
        index = resume["round_index"]
        current = s["rounds"][index]
        if current.pop("waiting", None):
            # Its time used so far is in ``used_before``; this stretch starts now.
            current["resumed_at"] = timestamp
        current.update(started_at=current.get("started_at") or timestamp,
                       deadline=min(timestamp + resume["round_remaining"], overall), ended_at=None, end_reason=None)
        current.pop("ended_by", None)
        for later in s["rounds"][index + 1:]:
            later.update(started_at=None, deadline=None, ended_at=None, end_reason=None)
            later.pop("ended_by", None)
            later.pop("auto_started", None)
            for timing in ("used_before", "waiting", "resumed_at"):
                later.pop(timing, None)
        s.update(phase="active", index=index, resume=None, resumes=int(s.get("resumes", 0)) + 1)
    else:
        overall = timestamp + assessment.duration_minutes * 60
        if assessment.ends_at:
            overall = min(overall, assessment.ends_at)
        if overall <= timestamp:
            raise TransitionError("This assessment has closed")
        first = s["rounds"][0]
        first.update(started_at=timestamp, deadline=min(timestamp + first["duration"], overall))
        s.update(phase="active", index=0)
        candidate.started_at = timestamp
    lock = s.setdefault("lock", {"violations": 0, "open": None})
    lock["open"] = None
    s["consent"] = {**consent, "at": timestamp}
    candidate.deadline = overall
    candidate.attempt_state = s


def submit_round(candidate: Candidate, assessment: Assessment, key: str, timestamp: float | None = None) -> bool:
    """End the candidate's current round early. Returns True when no round remains."""
    timestamp = timestamp or now()
    s = resolve(candidate.attempt_state, candidate.deadline, timestamp)
    if current_round(s) != key:
        raise TransitionError("This round is not in progress")
    s["rounds"][s["index"]].update(ended_at=timestamp, end_reason="round_submitted")
    s = resolve(s, candidate.deadline, timestamp)
    candidate.attempt_state = s
    return s["phase"] == "done"


def begin_round(candidate: Candidate, assessment: Assessment, key: str, timestamp: float | None = None):
    """Start the next round before the automatic opening."""
    timestamp = timestamp or now()
    s = resolve(candidate.attempt_state, candidate.deadline, timestamp)
    if s["phase"] == "active" and current_round(s) == key:
        return  # Already started (e.g. it opened automatically); idempotent.
    if s["phase"] != "between" or s["rounds"][s["index"]]["key"] != key:
        raise TransitionError("This round cannot be started now")
    r = s["rounds"][s["index"]]
    r.update(started_at=timestamp, deadline=min(timestamp + r["duration"], candidate.deadline))
    s.update(phase="active")
    s.pop("opens_at", None)
    candidate.attempt_state = s


def reopen(candidate: Candidate, assessment: Assessment, extra_seconds: int, timestamp: float | None = None) -> dict:
    """Let a finished candidate continue where they stopped, with the time they had left.

    Multi-round attempts return to the ready page (re-consent and re-enter the
    secure window); the timer resumes only when the candidate presses Start.
    """
    timestamp = timestamp or now()
    if not candidate.finalized_at:
        raise TransitionError("This attempt has not finished")
    if assessment.status != "published":
        raise TransitionError("Only attempts in a published assessment can be reopened")
    if assessment.ends_at and timestamp >= assessment.ends_at:
        raise TransitionError("The assessment closing time has passed")
    finished = candidate.finalized_at
    overall_remaining = max(0.0, candidate.deadline - finished) + extra_seconds
    if overall_remaining < 30:
        raise TransitionError("No time remains for this attempt. Add extra minutes to reopen it.")
    if not candidate.attempt_state:
        deadline = timestamp + overall_remaining
        if assessment.ends_at:
            deadline = min(deadline, assessment.ends_at)
        # The time between finishing and this reopen is not time spent on the test.
        candidate.paused_seconds = float(candidate.paused_seconds or 0) + max(0.0, timestamp - finished)
        candidate.deadline, candidate.finalized_at, candidate.finish_reason, candidate.written_locked_at = deadline, None, None, None
        return {"overall_remaining": deadline - timestamp}
    s = copy.deepcopy(candidate.attempt_state)
    rounds = s["rounds"]
    index = next((i for i, r in enumerate(rounds) if r.get("end_reason") == "ended"), None)
    if index is None:
        index = next((i for i, r in enumerate(rounds) if r.get("end_reason") == "not_started"), None)
    if index is None:
        index = len(rounds) - 1
    r = rounds[index]
    if r.get("started_at") is not None and r.get("deadline") is not None and r.get("ended_at") is not None:
        round_remaining = max(0.0, r["deadline"] - r["ended_at"]) + extra_seconds
        # Keep the time used so far: the round's clock stops until the candidate presses Start.
        r["used_before"] = round_used_seconds({"rounds": [r]}, r["key"], r["ended_at"])
        r["waiting"] = True
        r.pop("resumed_at", None)
    else:
        round_remaining = r["duration"] + extra_seconds
        r["started_at"] = None
    round_remaining = min(round_remaining, overall_remaining)
    if round_remaining < 30:
        raise TransitionError("No time remains in this round. Add extra minutes to reopen it.")
    for later in rounds[index:]:
        later.update(ended_at=None, end_reason=None)
        later.pop("ended_by", None)
    lock = s.setdefault("lock", {"violations": 0, "open": None})
    lock["open"] = None
    s.update(phase="ready", index=index, resume={"round_index": index, "round_remaining": round_remaining,
                                                 "overall_remaining": overall_remaining, "approved_at": timestamp})
    s.pop("opens_at", None)
    candidate.attempt_state = s
    candidate.deadline = placeholder_deadline(assessment, timestamp)
    candidate.finalized_at, candidate.finish_reason, candidate.written_locked_at = None, None, None
    return s["resume"]


def resume_after_close(candidate: Candidate, assessment: Assessment, closed_at: float, timestamp: float | None = None) -> bool:
    """When a closed assessment is published again, let an attempt that was running when it
    closed continue with the time it had left at that moment.

    Like an approved resume, a multi-round attempt returns to the ready page and its timers
    restart when the candidate presses Start. Attempts that had finished before the close
    (submitted, expired, ended by the secure window) and ones that never started are left
    as they are. Returns True when the attempt was resumed.
    """
    timestamp = timestamp or now()
    saved = (copy.deepcopy(candidate.attempt_state), candidate.deadline, candidate.finalized_at,
             candidate.finish_reason, candidate.written_locked_at)
    if candidate.finalized_at is not None:
        # The close ended it (finishing written answers, or the candidate's own Finish while closed).
        if candidate.finish_reason != "closed" or candidate.finalized_at < closed_at - 1:
            return False
    else:
        state = candidate.attempt_state
        if state and state.get("phase") == "ready":
            return False  # not started: the ready page simply works again
        if closed_at >= candidate.deadline:
            return False  # its time had already run out when the assessment closed
        if state:
            resolved = resolve(state, candidate.deadline, closed_at)
            if resolved["phase"] == "done":
                return False
            candidate.attempt_state = _ended_state(resolved, closed_at, "closed")
        candidate.finalized_at, candidate.finish_reason = closed_at, "closed"
    try:
        resume = reopen(candidate, assessment, 0, timestamp)
    except TransitionError:
        # Under 30 seconds were left: leave the attempt exactly as it was.
        (candidate.attempt_state, candidate.deadline, candidate.finalized_at,
         candidate.finish_reason, candidate.written_locked_at) = saved
        return False
    if candidate.attempt_state:
        # The candidate asked for nothing: the ready page says the assessment was reopened.
        candidate.attempt_state = {**candidate.attempt_state, "resume": {**resume, "reason": "assessment_reopened"}}
    return True


def extend(candidate: Candidate, assessment: Assessment, seconds: int, timestamp: float | None = None):
    """Add time to an unfinished multi-round attempt: overall and current round deadlines."""
    timestamp = timestamp or now()
    s = resolve(candidate.attempt_state, candidate.deadline, timestamp)
    new_overall = max(candidate.deadline, timestamp) + seconds
    if assessment.ends_at:
        new_overall = min(new_overall, assessment.ends_at)
    if new_overall <= max(candidate.deadline, timestamp):
        raise TransitionError("The assessment closing time prevents a time extension")
    added = new_overall - candidate.deadline
    if s.get("phase") == "active":
        r = s["rounds"][s["index"]]
        r["deadline"] = min(new_overall, max(r["deadline"], timestamp) + added)
    candidate.deadline = new_overall
    candidate.attempt_state = s


def persist(db, candidate: Candidate, assessment: Assessment, configured: bool, timestamp: float | None = None) -> bool:
    """Persist time-driven transitions and enforce the secure window under the candidate lock.

    Safe to call on every candidate write; it is the request-time counterpart of
    :func:`supervise_attempts`, so enforcement never depends on a background worker.
    Returns True when this call ended the attempt. The ending is committed at once
    so that rejecting the triggering request cannot roll the enforcement back.
    """
    before = candidate.finalized_at
    _persist(db, candidate, assessment, configured, timestamp)
    if before is None and candidate.finalized_at is not None:
        db.commit()
        return True
    return False


def _persist(db, candidate: Candidate, assessment: Assessment, configured: bool, timestamp: float | None = None):
    timestamp = timestamp or now()
    if candidate.finalized_at or not candidate.attempt_state:
        return
    state = candidate.attempt_state
    if state.get("phase") == "ready":
        return
    resolved = resolve(state, candidate.deadline, timestamp)
    if resolved != state:
        candidate.attempt_state = resolved
    if resolved["phase"] == "done":
        last = resolved["rounds"][-1]
        finalize(db, candidate, assessment, "submitted" if last.get("end_reason") == "submitted" else "expired", configured,
                 min(timestamp, candidate.deadline))
        return
    if timestamp >= candidate.deadline:
        finalize(db, candidate, assessment, "expired", configured, candidate.deadline)
        return
    policy = proctoring_policy(assessment)
    if not policy["lockdown"]:
        return
    lock = resolved.get("lock") or {}
    window = lock.get("open")
    if window and timestamp > window["deadline"] + 1:
        finalize(db, candidate, assessment, "auto_submitted", configured, timestamp,
                 f"Secure window was not restored within {policy['grace_seconds']} seconds after {window['kind'].replace('_', ' ')}")
        return
    presence = db.get(Presence, candidate.id)
    seen = presence.last_seen if presence else (resolved.get("consent") or {}).get("at") or candidate.started_at
    if seen and timestamp - seen > policy["reconnect_grace_seconds"] + 5:
        finalize(db, candidate, assessment, "connection_lost", configured, timestamp,
                 f"No connection from the secure window for {int(timestamp - seen)} seconds")


def open_break(db, candidate: Candidate, assessment: Assessment, kind: str, detail: str, configured: bool,
               timestamp: float | None = None) -> dict:
    """Record a lock-breaking signal; opens a grace window or auto-submits at the limit."""
    timestamp = timestamp or now()
    policy = proctoring_policy(assessment)
    s = copy.deepcopy(candidate.attempt_state)
    lock = s.setdefault("lock", {"violations": 0, "open": None})
    round_key = current_round(resolve(s, candidate.deadline, timestamp))
    if lock.get("open"):
        # Already counting down; a second signal for the same break is not a new violation.
        record_event(db, candidate.id, kind, detail, round_key=round_key)
        return {"status": "open", "lock": lock}
    lock["violations"] = int(lock.get("violations", 0)) + 1
    record_event(db, candidate.id, kind, (detail + f" · violation {lock['violations']}").strip(" ·"), round_key=round_key)
    limit = int(policy["max_violations"] or 0)
    if limit and lock["violations"] > limit:
        candidate.attempt_state = s
        finalize(db, candidate, assessment, "auto_submitted", configured, timestamp,
                 f"Secure window left {lock['violations']} times (limit {limit})")
        return {"status": "submitted", "lock": lock}
    lock["open"] = {"kind": kind, "since": timestamp, "deadline": timestamp + int(policy["grace_seconds"])}
    candidate.attempt_state = s
    return {"status": "open", "lock": lock}


def close_break(db, candidate: Candidate, assessment: Assessment, configured: bool, timestamp: float | None = None) -> dict:
    timestamp = timestamp or now()
    s = copy.deepcopy(candidate.attempt_state)
    lock = s.setdefault("lock", {"violations": 0, "open": None})
    window = lock.get("open")
    if not window:
        return {"status": "ok", "lock": lock}
    if timestamp > window["deadline"] + 1:
        candidate.attempt_state = s
        policy = proctoring_policy(assessment)
        finalize(db, candidate, assessment, "auto_submitted", configured, timestamp,
                 f"Secure window was not restored within {policy['grace_seconds']} seconds after {window['kind'].replace('_', ' ')}")
        return {"status": "submitted", "lock": lock}
    lock["open"] = None
    candidate.attempt_state = s
    record_event(db, candidate.id, "lock_restored", f"Restored after {timestamp - window['since']:.1f} s ({window['kind'].replace('_', ' ')})")
    return {"status": "ok", "lock": lock}


def supervise_attempts(app) -> int:
    """Background enforcement sweep; returns the number of attempts ended.

    Selects candidates whose stored state says they may need action, then re-checks
    and acts under the same Assessment/Candidate locks the request handlers use.
    """
    from .router import candidate_context, written_configured
    database = app.state.platform
    timestamp = now()
    with database.sessions() as db:
        rows = db.execute(select(Candidate.id, Candidate.attempt_state, Candidate.deadline, Assessment.proctoring,
                                 Presence.last_seen)
                          .join(Assessment, Assessment.id == Candidate.assessment_id)
                          .outerjoin(Presence, Presence.candidate_id == Candidate.id)
                          .where(Candidate.finalized_at.is_(None), Candidate.attempt_state.is_not(None),
                                 Assessment.status == "published")).all()
    due = []
    for candidate_id, state, deadline, proctoring, last_seen in rows:
        if not state or state.get("phase") == "ready":
            continue
        policy = {**PROCTORING_DEFAULTS, **(proctoring or {})}
        resolved = resolve(state, deadline, timestamp)
        window = (resolved.get("lock") or {}).get("open")
        seen = last_seen or (state.get("consent") or {}).get("at")
        if (resolved["phase"] == "done" or timestamp >= deadline
                or (policy["lockdown"] and window and timestamp > window["deadline"] + 1)
                or (policy["lockdown"] and seen and timestamp - seen > policy["reconnect_grace_seconds"] + 5)):
            due.append(candidate_id)
    ended = 0
    for candidate_id in due[:200]:
        try:
            with database.sessions.begin() as db:
                c, a = candidate_context(db, candidate_id, lock=True)
                before = c.finalized_at
                persist(db, c, a, written_configured(app, a.written_policy), timestamp)
                ended += before is None and c.finalized_at is not None
        except Exception:
            logger.exception("Could not supervise attempt %s", candidate_id)
    return ended
