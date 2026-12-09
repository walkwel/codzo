"""Secure-window enforcement, live monitoring, snapshots and resume requests.

The browser reports what it can observe (full screen, visibility, focus, camera,
screen share, extra displays). The server keeps the authoritative count of
violations and the grace deadline, reconciles every heartbeat against the policy,
and ends attempts on its own clock through :mod:`attempts` and the supervisor.
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select, text

from . import attempts as lifecycle
from .database import (Assessment, CameraExemption, Candidate, CandidateMessage, IntegrityEvent, Presence, ProctorMedia, ResumeRequest,
                       now)
from .security import client_ip, require_admin, require_candidate

router = APIRouter(prefix="/api/platform")
logger = logging.getLogger(__name__)

MAX_MEDIA_BYTES = 250_000
FINISHED = {"completed", "expired", "closed", "auto_submitted", "connection_lost", "terminated"}
# Heartbeat pace the server asks of each secure window (seconds).
HEARTBEAT_FAST_SECONDS = 10
HEARTBEAT_IDLE_SECONDS = 30


def heartbeat_seconds(policy: dict, urgent: bool = False) -> int:
    """How often a secure window reports. A live view or an open grace countdown needs
    prompt reports; otherwise the window reports at least six times within the
    reconnect grace, so a missed report or two never ends an attempt as disconnected."""
    if urgent:
        return HEARTBEAT_FAST_SECONDS
    return max(HEARTBEAT_FAST_SECONDS, min(HEARTBEAT_IDLE_SECONDS, int(policy["reconnect_grace_seconds"]) // 6))


def connected_seconds(policy: dict) -> int:
    """How recent a heartbeat must be for the monitor to show the candidate as connected:
    one missed report plus slack (45 s at the 10-second pace)."""
    return 2 * heartbeat_seconds(policy) + 25


def media_root() -> Path:
    root = Path(os.getenv("CODZO_MEDIA_DIR", "./data/media")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SecureState(StrictModel):
    fullscreen: bool | None = None
    visible: bool | None = None
    focused: bool | None = None
    keyboard_lock: bool | None = None
    camera: bool | None = None
    screen: bool | None = None
    displays_extended: bool | None = None


class ClientInfo(StrictModel):
    client_id: str = Field(default="", max_length=64)
    browser: str = Field(default="", max_length=80)
    platform: str = Field(default="", max_length=80)
    fullscreen: bool = False
    keyboard_lock: bool = False
    displays_extended: bool | None = None
    camera_ready: bool = False
    # Why the camera is off when it is optional ("No camera was found", "The camera
    # was not turned on"); shown to administrators.
    camera_issue: str | None = Field(default=None, max_length=160)
    screen_surface: str | None = Field(default=None, max_length=20)
    screen_width: int | None = Field(default=None, ge=0, le=20000)
    screen_height: int | None = Field(default=None, ge=0, le=20000)


class Consents(StrictModel):
    rules: bool = False
    lockdown: bool = False
    camera: bool = False
    screen: bool = False
    # Sent when a candidate starts without an optional camera. Earlier releases
    # required it; it is accepted (and recorded with the consent) but never needed.
    no_camera: bool = False


class StartBody(StrictModel):
    accept: bool
    consents: Consents = Field(default_factory=Consents)
    client: ClientInfo = Field(default_factory=ClientInfo)


class HeartbeatBody(StrictModel):
    client_id: str = Field(min_length=4, max_length=64)
    secure: SecureState = Field(default_factory=SecureState)
    round: str | None = Field(default=None, max_length=16)
    question: str | None = Field(default=None, max_length=64)
    answered: int | None = Field(default=None, ge=0, le=1000)
    online: bool = True
    # Aptitude question timer totals not yet sent with an answer save. Read leniently by
    # aptitude.parse_times: a malformed report is dropped and never fails the heartbeat.
    times: Any = None


class RoundActionBody(StrictModel):
    times: Any = None  # the same totals, sent once more when the aptitude round is submitted


class SignalBody(StrictModel):
    kind: Literal["fullscreen_exit", "tab_hidden", "window_blur", "screen_share_ended", "camera_ended", "multiple_displays",
                  "page_unload", "devtools_shortcut", "external_paste_blocked", "copy_blocked", "cut_blocked",
                  "context_menu_blocked", "print_blocked", "shortcut_blocked", "escape_pressed", "duplicate_tab", "offline",
                  "online", "keyboard_lock_unavailable", "camera_unavailable", "screen_share_unavailable", "face_not_visible"]
    detail: str = Field(default="", max_length=400)
    count: int = Field(default=1, ge=1, le=10000)


class RestoreBody(StrictModel):
    secure: SecureState = Field(default_factory=SecureState)


class RequestBody(StrictModel):
    reason: str = Field(min_length=10, max_length=1000)


class MessageBody(StrictModel):
    text: str = Field(min_length=2, max_length=1000)
    kind: Literal["warning", "info"] = "warning"


class ReasonBody(StrictModel):
    reason: str = Field(min_length=5, max_length=500)


class ReopenBody(StrictModel):
    minutes: int = Field(default=0, ge=0, le=240)
    reason: str = Field(min_length=5, max_length=500)
    reset_violations: bool = False


class DecisionBody(StrictModel):
    minutes: int = Field(default=0, ge=0, le=240)
    note: str = Field(default="", max_length=1000)
    reset_violations: bool = False


class WatchBody(StrictModel):
    seconds: int = Field(default=180, ge=0, le=900)


class MediaPurgeBody(StrictModel):
    candidate_ids: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(min_length=1, max_length=5000)


class CameraCheckBody(StrictModel):
    # What the ready page found: a working camera, none at all, access blocked, or a failed start.
    status: Literal["ok", "missing", "blocked", "failed"]
    issue: str = Field(default="", max_length=200)


class CameraRuleBody(StrictModel):
    camera: Literal["off", "optional", "required"]


class CameraExemptionsBody(StrictModel):
    roll_numbers: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=list, max_length=2000)
    candidate_ids: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(default_factory=list, max_length=2000)
    reason: str = Field(min_length=5, max_length=500)


class RollNumbersBody(StrictModel):
    roll_numbers: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(min_length=1, max_length=2000)


def _context(request, db, candidate_id, *, lock=True):
    c, a, configured, _ = _context_ending(request, db, candidate_id, lock=lock)
    return c, a, configured


def _context_ending(request, db, candidate_id, *, lock=True):
    """:func:`_context`, and whether its enforcement ended the attempt just now. That
    ending is committed at once, so the request must not use ``db`` after it."""
    from .router import candidate_context, written_configured
    c, a = candidate_context(db, candidate_id, lock=lock)
    configured = written_configured(request, a.written_policy)
    ended = lifecycle.persist(db, c, a, configured) if lock else False
    return c, a, configured, ended


def _begin(request, db):
    if request.app.state.platform.is_sqlite:
        db.execute(text("BEGIN IMMEDIATE"))


def _client_host(request) -> str:
    return client_ip(request)


MAX_IPS = 20


def ip_history(candidate: Candidate, presence: Presence | None) -> list[str]:
    """Every distinct address of the attempt, oldest first: sign-in, Start, then the secure window."""
    seen: list[str] = []
    consent = (candidate.attempt_state or {}).get("consent") or {}
    for ip in [candidate.join_ip, consent.get("ip"), *((presence.ips or []) if presence else []), presence.ip if presence else None]:
        if ip and ip not in seen:
            seen.append(ip)
    return seen


def _touch_presence(db, request, c: Candidate, client_id: str, state: dict | None = None) -> Presence:
    presence = db.get(Presence, c.id)
    timestamp = now()
    ip = _client_host(request)
    if not presence:
        presence = Presence(candidate_id=c.id, assessment_id=c.assessment_id, last_seen=timestamp, client_id=client_id or "",
                            state={}, ip=ip, ips=[ip] if ip else [], user_agent=(request.headers.get("user-agent") or "")[:300])
        db.add(presence)
    presence.last_seen = timestamp
    presence.updated_at = timestamp
    if client_id:
        presence.client_id = client_id
    seen = list(presence.ips or [])
    if ip and ip not in seen:
        # A new address joins the list (the row is written on every report anyway).
        presence.ips = seen + [ip] if len(seen) < MAX_IPS else seen[:-1] + [ip]
    presence.ip = ip
    presence.user_agent = (request.headers.get("user-agent") or "")[:300]
    if state is not None:
        presence.state = {**(presence.state or {}), **state, "at": timestamp}
    return presence


def _lock_payload(c: Candidate, a: Assessment) -> dict:
    policy = lifecycle.proctoring_policy(a)
    lock = (c.attempt_state or {}).get("lock") or {}
    return {"violations": lock.get("violations", 0), "max_violations": policy["max_violations"],
            "grace_seconds": policy["grace_seconds"], "open": lock.get("open")}


def _breaking_state(policy: dict, secure: SecureState) -> str | None:
    """The first observed condition that breaks the secure window, if any."""
    if not policy["lockdown"]:
        return None
    if secure.fullscreen is False:
        return "fullscreen_exit"
    if secure.visible is False:
        return "tab_hidden"
    if secure.focused is False:
        return "window_blur"
    if policy["screen"] == "required" and secure.screen is False:
        return "screen_share_ended"
    if policy["camera"] == "required" and secure.camera is False:
        return "camera_ended"
    if policy["single_monitor"] and secure.displays_extended is True:
        return "multiple_displays"
    return None


def _camera_view(c: Candidate, a: Assessment, presence_state: dict | None = None) -> dict:
    """How the camera applies to one candidate: its mode, whether it was used at the
    start, and (for an optional camera or an exemption) why it was not."""
    policy = lifecycle.candidate_policy(c, a)
    state = c.attempt_state or {}
    consent = state.get("consent") or {}
    client = consent.get("client") or {}
    used = bool(client.get("camera_ready") and (consent.get("items") or {}).get("camera"))
    # On the ready page of a camera-required assessment, a camera the browser reported
    # missing or failing means this candidate cannot start until the placement team allows it.
    check = state.get("camera_check") if policy["camera"] == "required" and state.get("phase") == "ready" and not c.finalized_at else None
    return {"mode": policy["camera"], "exempt": state.get("camera_exempt") or None,
            "used": used if consent else None, "issue": client.get("camera_issue") if consent and not used else None,
            "missing": policy["camera"] != "off" and bool(consent) and not used and (presence_state or {}).get("camera") is not True,
            "check": check or None, "waiting": bool(check)}


def _status_payload(request, db, c, a):
    from .router import candidate_status
    return {"status": candidate_status(c, a), "flow": lifecycle.state_view(c, a), "lock": _lock_payload(c, a),
            "server_time": now(), "deadline": c.deadline}


# ---------------------------------------------------------------- lifecycle

@router.post("/candidate/start")
def start(request: Request, body: StartBody, candidate_id=Depends(require_candidate)):
    from .router import attempt_dict, candidate_status
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if not c.attempt_state:
            raise HTTPException(409, "This assessment starts automatically")
        status = candidate_status(c, a)
        if status == "in_progress":
            return attempt_dict(request, db, c, a)  # idempotent (double click, retried request)
        if status != "ready":
            raise HTTPException(409, "This assessment is no longer available to start")
        policy = lifecycle.candidate_policy(c, a)
        client = body.client
        # A camera is used only when it works and the candidate consents to photos. An
        # optional camera (the default) is the candidate's choice: starting without it
        # needs no declaration. Only a required camera blocks the start.
        camera_used = client.camera_ready and body.consents.camera
        problems = []
        if not body.accept or not body.consents.rules:
            problems.append("Accept the assessment rules to continue.")
        if policy["lockdown"] and not (body.consents.lockdown and client.fullscreen):
            problems.append("Allow the secure full-screen window to start.")
        if policy["camera"] == "required" and not camera_used:
            problems.append("Allow camera access; your camera is required for this assessment.")
        if policy["screen"] == "required" and not (body.consents.screen and client.screen_surface == "monitor"):
            problems.append("Share your entire screen (not a window or tab) to start.")
        if policy["single_monitor"] and client.displays_extended is True:
            problems.append("Disconnect additional displays, then try again.")
        if policy["chromium_only"] and not client.keyboard_lock:
            problems.append("Use the latest Google Chrome or Microsoft Edge for this assessment.")
        if problems:
            raise HTTPException(422, " ".join(problems))
        try:
            lifecycle.start_attempt(c, a, {"items": body.consents.model_dump(), "client": client.model_dump(),
                                           "ip": _client_host(request), "user_agent": (request.headers.get("user-agent") or "")[:300]})
        except lifecycle.TransitionError as exc:
            raise HTTPException(409, str(exc)) from None
        if "camera_check" in c.attempt_state:
            # The ready page's camera report only matters until the attempt starts.
            c.attempt_state = {key: value for key, value in c.attempt_state.items() if key != "camera_check"}
        if lifecycle.current_round(c.attempt_state) == "aptitude":
            from .aptitude import ensure_paper
            ensure_paper(db, c, a)
        # None means "not monitored", so the live monitor shows no camera or screen icon for it.
        _touch_presence(db, request, c, client.client_id, {"fullscreen": client.fullscreen, "visible": True, "focused": True,
                                                           "camera": True if camera_used else None,
                                                           "screen": True if policy["screen"] == "required" else None,
                                                           "keyboard_lock": client.keyboard_lock, "displays_extended": client.displays_extended})
        resumed = (c.attempt_state or {}).get("resumes", 0)
        lifecycle.record_event(db, c.id, "assessment_resumed" if resumed else "assessment_started",
                               f"{client.browser or 'Browser'} on {client.platform or 'unknown OS'}; keyboard lock {'on' if client.keyboard_lock else 'unavailable'}",
                               severity="info")
        if policy["camera"] == "optional" and not camera_used:
            # Allowed by the policy, so it is information for the timeline, not a flag.
            exempt = bool(policy.get("camera_exempt"))
            reason = "allowed by the placement team" if exempt else (client.camera_issue or "the camera was not turned on (optional)")
            lifecycle.record_event(db, c.id, "camera_unavailable", f"Started without a camera: {reason}", severity="info")
        return attempt_dict(request, db, c, a)


@router.post("/candidate/camera-check")
def camera_check(request: Request, body: CameraCheckBody, candidate_id=Depends(require_candidate)):
    """The ready page reports a required camera that is missing, blocked or failing (or
    working again), so the live monitor lists who cannot start without one."""
    lifecycle.limit_candidate(candidate_id, "camera_check", 30)
    report = {"status": body.status, "issue": body.issue}
    database = request.app.state.platform

    def stale(c):
        state = c.attempt_state or {}
        return not state or state.get("phase") != "ready" or c.finalized_at is not None

    def unchanged(c):
        stored = (c.attempt_state or {}).get("camera_check")
        return not stored if body.status == "ok" else bool(stored) and {k: stored.get(k) for k in report} == report

    # Most reports change nothing (a camera that works, a repeated report): answer
    # those from a plain read, without taking the write lock.
    with database.sessions() as db:
        c = db.get(Candidate, candidate_id)
        if not c:
            raise HTTPException(401, "Candidate session is no longer available")
        if stale(c) or unchanged(c):
            return {"recorded": False}
    with database.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if stale(c) or unchanged(c):
            return {"recorded": False}
        state = dict(c.attempt_state)
        if body.status == "ok":
            state.pop("camera_check", None)
        else:
            state["camera_check"] = {**report, "at": now()}
        c.attempt_state = state
        return {"recorded": True}


@router.post("/candidate/rounds/{key}/{action}")
def round_action(request: Request, key: Literal["aptitude", "coding"], action: Literal["submit", "begin"],
                 body: RoundActionBody | None = None, candidate_id=Depends(require_candidate)):
    from .router import attempt_dict, candidate_status
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if not c.attempt_state or candidate_status(c, a) != "in_progress":
            raise HTTPException(409, "This assessment attempt is not in progress")
        if key == "aptitude" and action == "submit" and body is not None and body.times is not None:
            from .aptitude import parse_times, record_times
            record_times(db, c, parse_times(body.times), now())  # while the round is still open
        try:
            if action == "submit":
                done = lifecycle.submit_round(c, a, key)
                lifecycle.record_event(db, c.id, "round_submitted", f"{lifecycle.ROUND_TITLES[key]} round submitted", severity="info", round_key=key)
                if done:
                    lifecycle.finalize(db, c, a, "submitted", configured)
            else:
                lifecycle.begin_round(c, a, key)
                lifecycle.record_event(db, c.id, "round_started", f"{lifecycle.ROUND_TITLES[key]} round started", severity="info", round_key=key)
        except lifecycle.TransitionError as exc:
            raise HTTPException(409, str(exc)) from None
        if lifecycle.current_round(c.attempt_state) == "aptitude":
            from .aptitude import ensure_paper
            ensure_paper(db, c, a)
        return attempt_dict(request, db, c, a)


# ---------------------------------------------------------------- secure window

@router.post("/candidate/heartbeat")
def heartbeat(request: Request, body: HeartbeatBody, candidate_id=Depends(require_candidate)):
    from .router import candidate_status, client_policy
    lifecycle.limit_candidate(candidate_id, "heartbeat", 40)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured, ended = _context_ending(request, db, candidate_id)
        if ended:
            # This report found the attempt over (time, a lost connection, an expired
            # countdown) and ended it; the browser needs that outcome now.
            return _status_payload(request, db, c, a)
        presence = db.get(Presence, c.id)
        timestamp = now()
        if presence and presence.client_id and presence.client_id != body.client_id and timestamp - presence.last_seen < 30:
            last = (presence.state or {}).get("duplicate_reported", 0)
            if timestamp - last > 60:
                lifecycle.record_event(db, c.id, "duplicate_tab", "The test is open in more than one tab or browser", severity="high")
                presence.state = {**(presence.state or {}), "duplicate_reported": timestamp}
        state = {**body.secure.model_dump(), "round": body.round, "question": body.question, "answered": body.answered}
        presence = _touch_presence(db, request, c, body.client_id, state)
        if body.times is not None:
            from .aptitude import parse_times, record_times
            record_times(db, c, parse_times(body.times), timestamp)
        status = candidate_status(c, a)
        policy = lifecycle.candidate_policy(c, a)
        if status == "in_progress" and c.attempt_state:
            breaking = _breaking_state(policy, body.secure)
            window = ((c.attempt_state or {}).get("lock") or {}).get("open")
            if breaking and not window:
                lifecycle.open_break(db, c, a, breaking, "Reported by the secure-window heartbeat", configured)
            elif not breaking and window and policy["lockdown"]:
                lifecycle.close_break(db, c, a, configured)
        messages = db.scalars(select(CandidateMessage).where(CandidateMessage.candidate_id == c.id, CandidateMessage.acknowledged_at.is_(None))
                              .order_by(CandidateMessage.created_at)).all()
        live = bool(presence.live_until and presence.live_until > timestamp)
        counting_down = bool(((c.attempt_state or {}).get("lock") or {}).get("open"))
        # The browser reloads the attempt only when this report shows a change, so it
        # carries the candidate's secure-window policy (a camera exemption, for one).
        return {**_status_payload(request, db, c, a), "live": live,
                "snapshot_interval": 5 if live else policy["snapshot_interval_seconds"],
                "heartbeat_seconds": heartbeat_seconds(policy, urgent=live or counting_down),
                "proctoring": client_policy(a, c) if c.attempt_state else None,
                "messages": [{"id": m.id, "kind": m.kind, "text": m.text, "created_at": m.created_at} for m in messages]}


@router.post("/candidate/secure/signal")
def secure_signal(request: Request, body: SignalBody, candidate_id=Depends(require_candidate)):
    from .router import candidate_status
    lifecycle.limit_candidate(candidate_id, "signal", 90)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        status = candidate_status(c, a)
        if status not in {"in_progress", "ready"} or not c.attempt_state:
            return _status_payload(request, db, c, a)
        policy = lifecycle.candidate_policy(c, a)
        count = db.scalar(select(func.count()).select_from(IntegrityEvent).where(IntegrityEvent.candidate_id == c.id))
        if status == "in_progress" and policy["lockdown"] and body.kind in lifecycle.BREAKING_SIGNALS:
            if body.kind == "screen_share_ended" and policy["screen"] != "required" or \
               body.kind == "camera_ended" and policy["camera"] != "required" or \
               body.kind == "multiple_displays" and not policy["single_monitor"]:
                lifecycle.record_event(db, c.id, body.kind, body.detail, severity="medium")
            else:
                lifecycle.open_break(db, c, a, body.kind, body.detail, configured)
        elif count < 3000:
            detail = body.detail + (f" ×{body.count}" if body.count > 1 else "")
            lifecycle.record_event(db, c.id, body.kind, detail, round_key=lifecycle.current_round(
                lifecycle.resolve(c.attempt_state, c.deadline, now())) if status == "in_progress" else None)
        return _status_payload(request, db, c, a)


@router.post("/candidate/secure/restore")
def secure_restore(request: Request, body: RestoreBody, candidate_id=Depends(require_candidate)):
    lifecycle.limit_candidate(candidate_id, "restore", 40)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if c.attempt_state and not c.finalized_at:
            breaking = _breaking_state(lifecycle.candidate_policy(c, a), body.secure)
            if breaking:
                raise HTTPException(409, "The secure window is not fully restored yet")
            lifecycle.close_break(db, c, a, configured)
        return _status_payload(request, db, c, a)


@router.post("/candidate/proctor/media", status_code=201)
async def upload_media(request: Request, kind: Literal["camera", "screen", "identity"], candidate_id=Depends(require_candidate)):
    data = await request.body()
    if not data or len(data) > MAX_MEDIA_BYTES:
        raise HTTPException(413, "Snapshots must be JPEG images under 250 KB")
    if not (data.startswith(b"\xff\xd8\xff") and data.rstrip(b"\x00").endswith(b"\xff\xd9")):
        raise HTTPException(422, "Snapshots must be JPEG images")
    from .router import candidate_status
    database = request.app.state.platform
    with database.sessions.begin() as db:
        c = db.get(Candidate, candidate_id)
        a = db.get(Assessment, c.assessment_id) if c else None
        if not c or not a or not c.attempt_state:
            raise HTTPException(404, "This assessment does not record snapshots")
        if candidate_status(c, a) not in {"in_progress", "ready"}:
            raise HTTPException(409, "This attempt has finished")
        presence = db.get(Presence, c.id)
        live = bool(presence and presence.live_until and presence.live_until > now())
        minimum = 2 if live or kind == "identity" else 4
        latest = db.scalar(select(func.max(ProctorMedia.created_at)).where(ProctorMedia.candidate_id == c.id, ProctorMedia.kind == kind))
        if latest and now() - latest < minimum:
            raise HTTPException(429, "Snapshots are being sent too quickly", headers={"Retry-After": str(minimum)})
        folder = media_root() / a.id / c.id
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{int(now() * 1000)}-{kind}-{secrets.token_hex(4)}.jpg"
        path = folder / name
        path.write_bytes(data)
        state = lifecycle.resolve(c.attempt_state, c.deadline, now()) if not c.finalized_at else c.attempt_state
        row = ProctorMedia(candidate_id=c.id, assessment_id=a.id, kind=kind, round=lifecycle.current_round(state),
                           path=str(path.relative_to(media_root())), size=len(data))
        db.add(row)
        db.flush()
        if presence:
            presence.state = {**(presence.state or {}), f"last_{kind}": row.id, f"last_{kind}_at": row.created_at}
        return {"id": row.id}


@router.post("/candidate/messages/{message_id}/ack")
def acknowledge(request: Request, message_id: str, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions.begin() as db:
        message = db.get(CandidateMessage, message_id)
        if not message or message.candidate_id != candidate_id:
            raise HTTPException(404, "Message was not found")
        message.acknowledged_at = message.acknowledged_at or now()
        return {"ok": True}


@router.get("/candidate/resume-requests")
def my_requests(request: Request, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions() as db:
        rows = db.scalars(select(ResumeRequest).where(ResumeRequest.candidate_id == candidate_id).order_by(ResumeRequest.created_at.desc()).limit(5)).all()
        return [{"id": r.id, "status": r.status, "reason": r.reason, "created_at": r.created_at, "decided_at": r.decided_at,
                 "note": r.decision_note} for r in rows]


@router.post("/candidate/resume-requests", status_code=201)
def request_resume(request: Request, body: RequestBody, candidate_id=Depends(require_candidate)):
    from .router import candidate_status
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if candidate_status(c, a) not in FINISHED or a.status != "published":
            raise HTTPException(409, "You can request to continue only after your attempt has ended and while the assessment is open")
        pending = db.scalar(select(func.count()).select_from(ResumeRequest).where(ResumeRequest.candidate_id == c.id, ResumeRequest.status == "pending"))
        if pending:
            raise HTTPException(409, "Your request is already with the placement team")
        total = db.scalar(select(func.count()).select_from(ResumeRequest).where(ResumeRequest.candidate_id == c.id))
        if total >= 3:
            raise HTTPException(429, "You have reached the maximum number of requests. Contact the placement team directly.")
        row = ResumeRequest(candidate_id=c.id, assessment_id=a.id, reason=body.reason)
        db.add(row)
        lifecycle.record_event(db, c.id, "resume_requested", body.reason[:200], severity="info")
        db.flush()
        return {"id": row.id, "status": row.status, "created_at": row.created_at}


# ---------------------------------------------------------------- administrator monitoring

def _media_url(media_id):
    return f"/api/platform/admin/media/{media_id}" if media_id else None


@router.get("/admin/monitor")
def monitor(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Live roster for one assessment; designed for polling every few seconds."""
    from .router import candidate_status
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        policy = lifecycle.proctoring_policy(a)
        candidates = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id).order_by(Candidate.roll_number)).all()
        ids = [c.id for c in candidates]
        presence = {p.candidate_id: p for p in db.scalars(select(Presence).where(Presence.assessment_id == a.id))}
        high = dict(db.execute(select(IntegrityEvent.candidate_id, func.count()).where(IntegrityEvent.candidate_id.in_(ids), IntegrityEvent.severity == "high")
                               .group_by(IntegrityEvent.candidate_id)).all()) if ids else {}
        pending = dict(db.execute(select(ResumeRequest.candidate_id, func.count()).where(ResumeRequest.assessment_id == a.id, ResumeRequest.status == "pending")
                                  .group_by(ResumeRequest.candidate_id)).all())
        from .aptitude import aptitude_entries
        from .router import response_states
        aptitude = {}
        if lifecycle.has_round(a, "aptitude"):
            from .database import AptitudeAnswer
            answered = dict(db.execute(select(AptitudeAnswer.candidate_id, func.count()).where(AptitudeAnswer.candidate_id.in_(ids), AptitudeAnswer.choice.is_not(None))
                                       .group_by(AptitudeAnswer.candidate_id)).all()) if ids else {}
            aptitude = answered
        modes = response_states(db, ids) if ids and lifecycle.has_round(a, "coding") else {}
        rows = []
        for c in candidates:
            view = lifecycle.state_view(c, a, timestamp)
            p = presence.get(c.id)
            state = (p.state or {}) if p else {}
            status = candidate_status(c, a, timestamp)
            seen = p.last_seen if p else None
            connected = bool(seen and timestamp - seen < connected_seconds(policy))
            camera = _camera_view(c, a, state)
            rows.append({
                "id": c.id, "name": c.name, "roll_number": c.roll_number, "course": c.course, "phone": c.phone, "email": c.email,
                "set_name": c.set_name,
                "status": status, "finish_reason": c.finish_reason, "phase": view["phase"] if view else ("done" if c.finalized_at else "active"),
                "round": view["round"] if view else ("coding" if status == "in_progress" else None),
                "round_deadline": view["round_deadline"] if view else None, "deadline": c.deadline if status == "in_progress" else None,
                "next_round": view["next_round"] if view else None, "next_opens_at": view["next_opens_at"] if view else None,
                "violations": view["violations"] if view else 0, "lock_open": view["lock_open"] if view else None,
                "max_violations": policy["max_violations"], "high_events": high.get(c.id, 0),
                "connected": connected, "last_seen": seen, "ip": p.ip if p else None,
                "secure": {k: state.get(k) for k in ("fullscreen", "visible", "focused", "camera", "screen", "keyboard_lock", "displays_extended")},
                "question": state.get("question"), "answered": aptitude.get(c.id, 0),
                "aptitude_total": len(aptitude_entries(a, c.set_name)) if lifecycle.has_round(a, "aptitude") else 0,
                "submitted": len((modes.get(c.id) or {}).get("modes", {})) if modes else 0,
                "coding_total": len(next((s["problems"] for s in a.sets if s["name"] == c.set_name), [])) if lifecycle.has_round(a, "coding") else 0,
                "camera_url": _media_url(state.get("last_camera")), "camera_at": state.get("last_camera_at"),
                "screen_url": _media_url(state.get("last_screen")), "screen_at": state.get("last_screen_at"),
                "camera_mode": camera["mode"], "camera_exempt": bool(camera["exempt"]), "camera_missing": camera["missing"],
                "camera_waiting": camera["waiting"], "camera_issue": (camera["check"] or {}).get("issue") or None,
                "live": bool(p and p.live_until and p.live_until > timestamp), "resume_pending": pending.get(c.id, 0),
                "resuming": bool(view and view["resuming"]),
                "started_at": c.started_at if c.attempt_state is None or (view and view["phase"] != "ready") else None,
            })
        counts = {"total": len(rows), "ready": sum(r["status"] == "ready" for r in rows),
                  "in_progress": sum(r["status"] == "in_progress" for r in rows),
                  "finished": sum(r["status"] in FINISHED for r in rows),
                  "disconnected": sum(r["status"] == "in_progress" and not r["connected"] for r in rows),
                  "lock_open": sum(bool(r["lock_open"]) for r in rows), "flagged": sum(r["high_events"] > 0 for r in rows),
                  "resume_pending": sum(r["resume_pending"] for r in rows), "camera_waiting": sum(r["camera_waiting"] for r in rows),
                  "camera_pre_approved": db.scalar(select(func.count()).select_from(CameraExemption)
                                                   .where(CameraExemption.assessment_id == a.id)) or 0}
        return {"assessment": {"id": a.id, "title": a.title, "status": a.status, "policy": policy,
                               "round_plan": [{"key": r["key"], "title": r["title"], "duration_minutes": r["duration"] // 60} for r in lifecycle.round_plan(a)]},
                "counts": counts, "candidates": rows, "server_time": timestamp}


@router.get("/admin/monitor/{candidate_id}")
def monitor_detail(request: Request, candidate_id: str, actor=Depends(require_admin)):
    from .router import candidate_context, candidate_status
    with request.app.state.platform.sessions() as db:
        c, a = candidate_context(db, candidate_id)
        p = db.get(Presence, c.id)
        events = db.scalars(select(IntegrityEvent).where(IntegrityEvent.candidate_id == c.id).order_by(IntegrityEvent.created_at.desc()).limit(400)).all()
        media = db.scalars(select(ProctorMedia).where(ProctorMedia.candidate_id == c.id).order_by(ProctorMedia.created_at.desc()).limit(120)).all()
        messages = db.scalars(select(CandidateMessage).where(CandidateMessage.candidate_id == c.id).order_by(CandidateMessage.created_at.desc()).limit(50)).all()
        requests = db.scalars(select(ResumeRequest).where(ResumeRequest.candidate_id == c.id).order_by(ResumeRequest.created_at.desc())).all()
        consent = (c.attempt_state or {}).get("consent") or {}
        stored, stored_bytes = db.execute(select(func.count(), func.coalesce(func.sum(ProctorMedia.size), 0))
                                          .where(ProctorMedia.candidate_id == c.id)).one()
        return {"candidate": {"id": c.id, "name": c.name, "roll_number": c.roll_number, "course": c.course, "phone": c.phone, "email": c.email,
                              "set_name": c.set_name,
                              "status": candidate_status(c, a), "finish_reason": c.finish_reason, "deadline": c.deadline,
                              "started_at": c.started_at, "joined_at": c.joined_at, "finalized_at": c.finalized_at},
                "flow": lifecycle.state_view(c, a), "policy": lifecycle.candidate_policy(c, a),
                "camera": _camera_view(c, a, p.state if p else None),
                "media_total": {"count": stored or 0, "bytes": int(stored_bytes or 0)},
                "presence": {"last_seen": p.last_seen, "ip": p.ip, "user_agent": p.user_agent, "state": p.state,
                             "live_until": p.live_until} if p else None,
                "consent": {"at": consent.get("at"), "client": consent.get("client"), "ip": consent.get("ip"), "items": consent.get("items")},
                "events": [{"id": e.id, "kind": e.kind, "detail": e.detail, "severity": e.severity, "round": e.round, "created_at": e.created_at} for e in events],
                "media": [{"id": m.id, "kind": m.kind, "round": m.round, "created_at": m.created_at, "url": _media_url(m.id)} for m in media],
                "messages": [{"id": m.id, "kind": m.kind, "text": m.text, "created_at": m.created_at, "acknowledged_at": m.acknowledged_at} for m in messages],
                "resume_requests": [{"id": r.id, "status": r.status, "reason": r.reason, "created_at": r.created_at, "decided_at": r.decided_at,
                                     "note": r.decision_note, "minutes": r.minutes} for r in requests]}


@router.get("/admin/media/{media_id}")
def media_file(request: Request, media_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        row = db.get(ProctorMedia, media_id)
        if not row:
            raise HTTPException(404, "Snapshot was not found")
        root = media_root()
        path = (root / row.path).resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(404, "Snapshot file is unavailable")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# Presence keys that point the live monitor at a candidate's latest snapshots.
MEDIA_LINKS = ("last_camera", "last_camera_at", "last_screen", "last_screen_at", "last_identity", "last_identity_at")


def _remove_media(db, where) -> tuple[int, int, list[str]]:
    """Delete the snapshot records matching ``where``; returns (count, bytes, stored paths).

    The files are removed by :func:`_unlink_media` once the transaction has committed,
    so a large clean-up never holds the database write lock while the disk works.
    """
    rows = db.execute(select(ProctorMedia.candidate_id, ProctorMedia.path, ProctorMedia.size).where(where)).all()
    if not rows:
        return 0, 0, []
    db.execute(delete(ProctorMedia).where(where))
    owners = list({row.candidate_id for row in rows})
    for presence in db.scalars(select(Presence).where(Presence.candidate_id.in_(owners))):
        state = dict(presence.state or {})
        if any(key in state for key in MEDIA_LINKS):
            presence.state = {key: value for key, value in state.items() if key not in MEDIA_LINKS}
    return len(rows), sum(row.size or 0 for row in rows), [row.path for row in rows]


def _unlink_media(paths: list[str]):
    root = media_root()
    folders = set()
    for stored in paths:
        try:
            path = (root / stored).resolve()
            if root in path.parents:
                path.unlink(missing_ok=True)
                folders.add(path.parent)
        except OSError:
            logger.warning("Could not delete snapshot file %s", stored, exc_info=True)
    for folder in folders:  # each candidate's folder, once it is empty
        try:
            if folder != root and root in folder.parents and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


@router.delete("/admin/assessments/{assessment_id}/media")
def purge_media(request: Request, assessment_id: str, background: BackgroundTasks, actor=Depends(require_admin)):
    """Retention: delete every snapshot of an assessment (files and records)."""
    from .router import audit
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        count, _, paths = _remove_media(db, ProctorMedia.assessment_id == assessment_id)
        audit(db, actor, "media.purge", assessment_id, f"{count} snapshots deleted")
    background.add_task(_unlink_media, paths)  # after the response: the disk work never delays it
    return {"deleted": count}


@router.get("/admin/assessments/{assessment_id}/media")
def media_usage(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Snapshot storage per candidate, so finished candidates' photos can be cleared."""
    from .router import candidate_status
    with request.app.state.platform.sessions() as db:
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        usage = db.execute(select(ProctorMedia.candidate_id, func.count(), func.coalesce(func.sum(ProctorMedia.size), 0),
                                  func.max(ProctorMedia.created_at))
                           .where(ProctorMedia.assessment_id == a.id).group_by(ProctorMedia.candidate_id)).all()
        people = {c.id: c for c in db.scalars(select(Candidate).where(Candidate.id.in_([u[0] for u in usage])))} if usage else {}
        rows = []
        for candidate_id, count, size, last in usage:
            c = people.get(candidate_id)
            if not c:
                continue
            status = candidate_status(c, a)
            view = lifecycle.state_view(c, a)
            rows.append({"id": c.id, "name": c.name, "roll_number": c.roll_number, "set_name": c.set_name, "status": status,
                         "finish_reason": c.finish_reason, "resuming": bool(view and view["resuming"]), "finished": status in FINISHED,
                         "count": count, "bytes": int(size or 0), "last_at": last})
        rows.sort(key=lambda r: (not r["finished"], r["roll_number"]))
        done = [r for r in rows if r["finished"]]
        return {"total": {"count": sum(r["count"] for r in rows), "bytes": sum(r["bytes"] for r in rows)},
                "finished": {"candidates": len(done), "count": sum(r["count"] for r in done), "bytes": sum(r["bytes"] for r in done)},
                "candidates": rows}


@router.post("/admin/assessments/{assessment_id}/media/purge")
def purge_finished_media(request: Request, assessment_id: str, body: MediaPurgeBody, background: BackgroundTasks,
                         actor=Depends(require_admin)):
    """Bulk clean-up: delete the snapshots of the selected candidates whose attempts
    have finished. Candidates still working (or about to resume) are skipped."""
    from .router import audit, candidate_status
    ids = list(dict.fromkeys(body.candidate_ids))
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        people = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id, Candidate.id.in_(ids))).all()
        finished = [c.id for c in people if candidate_status(c, a) in FINISHED]
        count, size, paths = (_remove_media(db, (ProctorMedia.assessment_id == a.id) & ProctorMedia.candidate_id.in_(finished))
                              if finished else (0, 0, []))
        audit(db, actor, "media.purge_candidates", a.id, f"{count} snapshots of {len(finished)} finished candidates deleted")
    background.add_task(_unlink_media, paths)  # after the response: the disk work never delays it
    return {"deleted": count, "bytes": size, "candidates": len(finished), "skipped": len(ids) - len(finished)}


@router.delete("/admin/candidates/{candidate_id}/media")
def purge_candidate_media(request: Request, candidate_id: str, background: BackgroundTasks, actor=Depends(require_admin)):
    """Delete one finished candidate's snapshots (files and records)."""
    from .router import audit, candidate_status
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c = db.get(Candidate, candidate_id)
        a = db.get(Assessment, c.assessment_id) if c else None
        if not c or not a:
            raise HTTPException(404, "Candidate was not found")
        if candidate_status(c, a) not in FINISHED:
            raise HTTPException(409, "Snapshots can be deleted once this candidate's attempt has finished")
        count, size, paths = _remove_media(db, ProctorMedia.candidate_id == c.id)
        audit(db, actor, "media.purge_candidate", c.id, f"{count} snapshots deleted")
    background.add_task(_unlink_media, paths)  # after the response: the disk work never delays it
    return {"deleted": count, "bytes": size, "candidates": 1 if count else 0}


@router.post("/admin/candidates/{candidate_id}/watch")
def watch(request: Request, candidate_id: str, body: WatchBody, actor=Depends(require_admin)):
    """Live view: this candidate's browser sends snapshots every few seconds for a while."""
    with request.app.state.platform.sessions.begin() as db:
        c = db.get(Candidate, candidate_id)
        if not c:
            raise HTTPException(404, "Candidate was not found")
        p = db.get(Presence, c.id)
        if not p:
            raise HTTPException(409, "This candidate has not connected to the secure window yet")
        p.live_until = now() + body.seconds if body.seconds else None
        return {"live_until": p.live_until}


@router.post("/admin/candidates/{candidate_id}/message", status_code=201)
def send_message(request: Request, candidate_id: str, body: MessageBody, actor=Depends(require_admin)):
    from .router import audit
    with request.app.state.platform.sessions.begin() as db:
        c = db.get(Candidate, candidate_id)
        if not c:
            raise HTTPException(404, "Candidate was not found")
        row = CandidateMessage(candidate_id=c.id, kind=body.kind, text=body.text, sender_id=actor)
        db.add(row)
        lifecycle.record_event(db, c.id, "admin_message", body.text[:200], severity="info")
        audit(db, actor, "candidate.message", c.id, body.text[:200])
        db.flush()
        return {"id": row.id}


def _close_camera_countdown(db, c: Candidate, a: Assessment, configured: bool) -> bool:
    """A camera that no longer ends the attempt stops its open countdown."""
    window = ((c.attempt_state or {}).get("lock") or {}).get("open")
    if window and window.get("kind") == "camera_ended" and not c.finalized_at:
        lifecycle.close_break(db, c, a, configured)
        return True
    return False


def _allow_without_camera(db, c: Candidate, a: Assessment, configured: bool, actor: str, reason: str) -> bool:
    """Waive a required camera for one candidate (the caller holds its lock); False
    when it was already waived."""
    from .router import audit
    changed = not c.attempt_state.get("camera_exempt")
    if changed:
        c.attempt_state = {**c.attempt_state, "camera_exempt": {"at": now(), "by": actor, "reason": reason}}
        lifecycle.record_event(db, c.id, "camera_exempted", f"Allowed to continue without a camera: {reason}", severity="info")
        audit(db, actor, "candidate.camera_exempt", c.id, reason)
    _close_camera_countdown(db, c, a, configured)
    return changed


@router.post("/admin/candidates/{candidate_id}/camera-exemption")
def camera_exemption(request: Request, candidate_id: str, body: ReasonBody, actor=Depends(require_admin)):
    """Let one candidate continue without a camera although the assessment requires one."""
    from .router import candidate_status
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if not c.attempt_state:
            raise HTTPException(409, "This attempt does not use the secure window")
        if lifecycle.proctoring_policy(a)["camera"] != "required":
            raise HTTPException(409, "This assessment does not require a camera")
        _allow_without_camera(db, c, a, configured, actor, body.reason)
        return {"camera_exempt": c.attempt_state["camera_exempt"], "status": candidate_status(c, a)}


# Least to most strict. A published assessment can always move left; it moves right
# only until the first candidate starts, so nobody is stopped mid-test.
CAMERA_RULES = ("off", "optional", "required")


def _has_started(c: Candidate) -> bool:
    state = c.attempt_state
    return state is None or c.finalized_at is not None or state.get("phase") != "ready" or bool(state.get("resume"))


def _normal_rolls(values) -> list[str]:
    """Roll numbers as joining stores them (upper case, trimmed), each once."""
    return list(dict.fromkeys(v.upper().strip() for v in values if v.strip()))


@router.get("/admin/assessments/{assessment_id}/camera")
def camera_access(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Who may start without a camera: the assessment's camera rule, candidates stuck on
    the ready page without a working camera, candidates already allowed, and roll
    numbers allowed before joining."""
    from .router import candidate_status
    with request.app.state.platform.sessions() as db:
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        people = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id).order_by(Candidate.roll_number)).all()
        waiting, allowed = [], []
        for c in people:
            who = {"id": c.id, "name": c.name, "roll_number": c.roll_number, "set_name": c.set_name, "status": candidate_status(c, a)}
            camera = _camera_view(c, a)
            if camera["waiting"]:
                waiting.append({**who, "issue": camera["check"].get("issue") or "", "status_check": camera["check"].get("status"),
                                "at": camera["check"].get("at")})
            exempt = (c.attempt_state or {}).get("camera_exempt")
            if exempt:
                allowed.append({**who, "at": exempt.get("at"), "reason": exempt.get("reason") or ""})
        early = db.scalars(select(CameraExemption).where(CameraExemption.assessment_id == a.id).order_by(CameraExemption.roll_number)).all()
        return {"camera": lifecycle.proctoring_policy(a)["camera"], "status": a.status, "started": any(_has_started(c) for c in people),
                "joined": len(people), "waiting": waiting, "allowed": allowed,
                "pre_approved": [{"roll_number": r.roll_number, "reason": r.reason, "at": r.created_at} for r in early]}


@router.put("/admin/assessments/{assessment_id}/camera")
def camera_rule(request: Request, assessment_id: str, body: CameraRuleBody, actor=Depends(require_admin)):
    """Change an assessment's camera rule, including after publishing: "off" skips the
    camera entirely, "optional" uses it where it works, "required" needs one."""
    from .router import audit, written_configured
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if a.status == "archived":
            raise HTTPException(409, "An archived assessment cannot be changed")
        before = lifecycle.proctoring_policy(a)["camera"]
        if body.camera == before:
            return {"camera": before, "changed": False, "countdowns_closed": 0}
        # Joining and starting both wait on the assessment lock held here.
        people = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id).order_by(Candidate.id)
                            .with_for_update().execution_options(populate_existing=True)).all()
        if CAMERA_RULES.index(body.camera) > CAMERA_RULES.index(before) and any(_has_started(c) for c in people):
            raise HTTPException(409, "Candidates have already started, so the camera rule can only be relaxed now.")
        a.proctoring = {**(a.proctoring or {}), "camera": body.camera}
        a.revision += 1
        closed = 0
        if body.camera != "required":
            configured = written_configured(request, a.written_policy)
            closed = sum(_close_camera_countdown(db, c, a, configured) for c in people if c.attempt_state)
        audit(db, actor, "assessment.camera", a.id, f"{before} -> {body.camera}")
        return {"camera": body.camera, "changed": True, "countdowns_closed": closed}


@router.post("/admin/assessments/{assessment_id}/camera/exemptions")
def camera_exemptions(request: Request, assessment_id: str, body: CameraExemptionsBody, actor=Depends(require_admin)):
    """Allow many candidates to start without a camera at once: chosen candidates (such
    as everyone waiting on the ready page) or pasted roll numbers. A roll number that
    has not joined yet is allowed in advance and applied when it joins."""
    from .router import audit, lock_joins, written_configured
    rolls = _normal_rolls(body.roll_numbers)
    ids = list(dict.fromkeys(body.candidate_ids))
    if not rolls and not ids:
        raise HTTPException(422, "Choose candidates or enter roll numbers")
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        # A roll number joining right now either sees this allowance or is found joined here.
        lock_joins(db, assessment_id)
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update(read=True))
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if lifecycle.proctoring_policy(a)["camera"] != "required":
            raise HTTPException(409, "This assessment does not require a camera")
        found = [Candidate.roll_number.in_(rolls)] if rolls else []
        found += [Candidate.id.in_(ids)] if ids else []
        people = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id, or_(*found)).order_by(Candidate.id)
                            .with_for_update().execution_options(populate_existing=True)).all()
        configured = written_configured(request, a.written_policy)
        allowed = already = skipped = 0
        for c in people:
            if not c.attempt_state:
                skipped += 1  # the original single-round flow has no secure window
            elif _allow_without_camera(db, c, a, configured, actor, body.reason):
                allowed += 1
            else:
                already += 1
        joined = {c.roll_number for c in people}
        later = [roll for roll in rolls if roll not in joined]
        listed = set(db.scalars(select(CameraExemption.roll_number).where(CameraExemption.assessment_id == a.id,
                                                                           CameraExemption.roll_number.in_(later)))) if later else set()
        fresh = [roll for roll in later if roll not in listed]
        db.add_all(CameraExemption(assessment_id=a.id, roll_number=roll, reason=body.reason, created_by=actor) for roll in fresh)
        if fresh:
            audit(db, actor, "assessment.camera_preapprove", a.id, f"{len(fresh)} roll numbers: {body.reason}"[:500])
        return {"allowed": allowed, "already": already + len(listed), "pre_approved": len(fresh), "skipped": skipped,
                "not_found": len(set(ids) - {c.id for c in people})}


@router.post("/admin/assessments/{assessment_id}/camera/exemptions/remove")
def remove_camera_preapprovals(request: Request, assessment_id: str, body: RollNumbersBody, actor=Depends(require_admin)):
    """Withdraw roll numbers allowed in advance that have not joined yet."""
    from .router import audit
    rolls = _normal_rolls(body.roll_numbers)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        if not db.get(Assessment, assessment_id):
            raise HTTPException(404, "Assessment was not found")
        removed = db.execute(delete(CameraExemption).where(CameraExemption.assessment_id == assessment_id,
                                                           CameraExemption.roll_number.in_(rolls))).rowcount or 0
        if removed:
            audit(db, actor, "assessment.camera_preapprove_remove", assessment_id, ", ".join(rolls)[:500])
        return {"removed": removed}


@router.post("/admin/candidates/{candidate_id}/terminate")
def terminate(request: Request, candidate_id: str, body: ReasonBody, actor=Depends(require_admin)):
    from .router import audit, report_dict
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        if c.finalized_at:
            raise HTTPException(409, "This attempt has already ended")
        lifecycle.finalize(db, c, a, "terminated", configured, detail=f"Ended by an administrator: {body.reason}")
        audit(db, actor, "candidate.terminate", c.id, body.reason)
        return report_dict(db, c, a)


def _reopen(db, c, a, minutes, reset_violations):
    try:
        lifecycle.reopen(c, a, minutes * 60)
    except lifecycle.TransitionError as exc:
        raise HTTPException(409, str(exc)) from None
    if reset_violations and c.attempt_state:
        state = dict(c.attempt_state)
        state["lock"] = {"violations": 0, "open": None}
        c.attempt_state = state
    p = db.get(Presence, c.id)
    if p:
        p.last_seen = now()
    lifecycle.record_event(db, c.id, "attempt_reopened", f"Reopened with {minutes} extra minutes", severity="info")


@router.post("/admin/candidates/{candidate_id}/reopen")
def reopen(request: Request, candidate_id: str, body: ReopenBody, actor=Depends(require_admin)):
    from .router import audit, report_dict
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        c, a, configured = _context(request, db, candidate_id)
        _reopen(db, c, a, body.minutes, body.reset_violations)
        for pending in db.scalars(select(ResumeRequest).where(ResumeRequest.candidate_id == c.id, ResumeRequest.status == "pending")):
            pending.status, pending.decided_at, pending.decided_by, pending.minutes = "approved", now(), actor, body.minutes
            pending.decision_note = body.reason
        audit(db, actor, "candidate.reopen", c.id, f"{body.minutes} minutes: {body.reason}")
        return report_dict(db, c, a)


@router.get("/admin/resume-requests")
def resume_requests(request: Request, assessment_id: str | None = None, status: str = "pending", actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        q = select(ResumeRequest, Candidate).join(Candidate, Candidate.id == ResumeRequest.candidate_id).order_by(ResumeRequest.created_at.desc())
        if assessment_id:
            q = q.where(ResumeRequest.assessment_id == assessment_id)
        if status != "all":
            q = q.where(ResumeRequest.status == status)
        return [{"id": r.id, "status": r.status, "reason": r.reason, "created_at": r.created_at, "decided_at": r.decided_at,
                 "note": r.decision_note, "minutes": r.minutes, "candidate_id": c.id, "name": c.name, "roll_number": c.roll_number,
                 "finish_reason": c.finish_reason, "assessment_id": c.assessment_id}
                for r, c in db.execute(q.limit(500)).all()]


@router.post("/admin/resume-requests/{request_id}/{decision}")
def decide(request: Request, request_id: str, decision: Literal["approve", "deny"], body: DecisionBody, actor=Depends(require_admin)):
    from .router import audit
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        row = db.get(ResumeRequest, request_id)
        if not row:
            raise HTTPException(404, "Request was not found")
        if row.status != "pending":
            raise HTTPException(409, "This request was already decided")
        c, a, configured = _context(request, db, row.candidate_id)
        if decision == "approve":
            _reopen(db, c, a, body.minutes, body.reset_violations)
        row.status, row.decided_at, row.decided_by = ("approved" if decision == "approve" else "denied"), now(), actor
        row.decision_note, row.minutes = body.note, body.minutes if decision == "approve" else None
        audit(db, actor, f"resume.{decision}", c.id, body.note[:300])
        return {"id": row.id, "status": row.status}
