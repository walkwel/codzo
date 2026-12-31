"""Candidate and administration APIs for Walkwel assessments."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only

from .. import codegen
from ..languages import LANGUAGES
from ..problems import Problem
from . import attempts as lifecycle
from .attempts import activate_written, candidate_status  # re-exported for workers and tests
from .database import (Admin, AptitudeAnswer, AptitudeQuestion, AptitudeSnapshot, Assessment, Audit, CameraExemption, Candidate,
                       CandidateMessage, Draft, ImportedProblem, IntegrityEvent, Invitation, LoginSession, OutboundEmail, Presence,
                       ProblemEdit, ProblemSnapshot, ProblemState, ProctorMedia, ResponseChoice, ResumeRequest, Submission, now)
from .invite_csv import normal_email
from .security import (COOKIE, client_ip, hash_password, identity, require_admin, require_candidate, require_safe_exam_browser,
                       set_session, throttle, verify_password)

router = APIRouter(prefix="/api/platform")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AdminLogin(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


# A phone number is digits with the usual separators and an optional leading "+"; an email
# address is a plain local@domain.tld. Both are stored as typed (after trimming).
PHONE_CHARACTERS = re.compile(r"^\+?\(?[0-9][0-9 ().-]*$")
EMAIL_ADDRESS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                           r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
EMAIL_LOCAL_CHARACTER = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]")
PHONE_EXAMPLE = "for example 98765 43210 or +91 98765 43210"
EMAIL_EXAMPLE = "for example name@college.edu"


def _quoted(characters: str) -> str:
    """“a”, “b” and “c” (at most five, each once)."""
    shown = [f"“{c}”" for c in dict.fromkeys(characters)][:5]
    return f"{', '.join(shown[:-1])} and {shown[-1]}" if len(shown) > 1 else shown[0]


def phone_problem(value: str) -> str:
    """What to change in a phone number, in plain words ("" when it is fine).

    The sign-in form (frontend/src/candidateForm.js) applies the same checks in the same order."""
    if not value:
        return f"Enter your phone number, {PHONE_EXAMPLE}."
    unusable = "".join(c for c in value if c not in "0123456789 ()+.-")
    if unusable:
        return f"A phone number can only have digits (spaces and dashes are fine). Remove {_quoted(unusable)}."
    if "+" in value[1:]:
        return f"Put + only at the very start, before the country code, {PHONE_EXAMPLE}."
    digits = sum(c.isdigit() for c in value)
    if digits < 7:
        return f"This has only {digits} {'digit' if digits == 1 else 'digits'}. Enter your full mobile number (10 digits), {PHONE_EXAMPLE}."
    if digits > 15:
        return f"This has {digits} digits, which is too many for a phone number. Check for extra digits."
    if len(value) > 20:
        return f"This is too long. Write the number with at most 20 characters, {PHONE_EXAMPLE}."
    if not PHONE_CHARACTERS.fullmatch(value):
        return f"Start with a digit, or with + followed straight away by the country code, {PHONE_EXAMPLE}."
    return ""


def email_problem(value: str) -> str:
    """What to change in an email address, in plain words ("" when it is fine); same checks as the form."""
    if not value:
        return f"Enter your email address, {EMAIL_EXAMPLE}."
    if any(c.isspace() for c in value):
        return "Remove the spaces from your email address."
    if "@" not in value:
        return f"An email address needs an @, {EMAIL_EXAMPLE}."
    if value.count("@") > 1:
        return "Use only one @ in your email address."
    local, domain = value.split("@")
    if not local:
        return f"Add your name before the @, {EMAIL_EXAMPLE}."
    if not domain:
        return f"Add the part after the @, {EMAIL_EXAMPLE}."
    if len(value) > 254:
        return "This email address is too long (at most 254 characters)."
    if len(local) > 64:
        return "The part before the @ is too long (at most 64 characters)."
    unusable = EMAIL_LOCAL_CHARACTER.sub("", local)
    if unusable:
        return f"The part before the @ can't contain {_quoted(unusable)}."
    if ".." in value:
        return "Remove the double dot (..) from your email address."
    if "." not in domain:
        return f"The part after the @ needs a dot and an ending, for example {local}@college.edu."
    if re.search(r"[^A-Za-z0-9.-]", domain):
        return "The part after the @ can only have letters, digits, dots and dashes."
    if not EMAIL_ADDRESS.fullmatch(value):
        return f"Check the part after the @, {EMAIL_EXAMPLE}."
    return ""


class Join(StrictModel):
    join_code: str = Field(min_length=3, max_length=32)
    roll_number: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=2, max_length=120)
    course: str = Field(min_length=1, max_length=120)
    # Lengths are checked in the validators, so a wrong value always gets the plain-words message.
    phone: str
    email: str
    pin: str = Field(default="", max_length=128)

    # The message goes through the context, so characters the candidate typed (a "{", say)
    # can never be read as part of a message template.
    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if problem := phone_problem(value):
            raise PydanticCustomError("phone", "{problem}", {"problem": problem})
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        if problem := email_problem(value):
            raise PydanticCustomError("email", "{problem}", {"problem": problem})
        return value

    @field_validator("pin")
    @classmethod
    def validate_optional_pin(cls, value: str) -> str:
        if value and len(value) < 6:
            raise ValueError("PIN must contain at least 6 characters")
        return value


class Assignment(StrictModel):
    problem_id: str = Field(min_length=1, max_length=100)
    points: float = Field(gt=0, le=1000, allow_inf_nan=False)
    written_guidance: str = Field(default="", max_length=4000)


class AptitudeEntry(StrictModel):
    question_id: str = Field(min_length=1, max_length=32)
    marks: float = Field(default=1, gt=0, le=100, allow_inf_nan=False)


def _unique_aptitude(entries):
    ids = [e.question_id for e in entries]
    if len(ids) != len(set(ids)):
        raise ValueError("An aptitude question can appear only once in a set")


class TestSet(StrictModel):
    name: str = Field(min_length=1, max_length=64)
    problems: list[Assignment] = Field(default_factory=list, max_length=30)
    aptitude: list[AptitudeEntry] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def unique_problems(self):
        ids = [p.problem_id for p in self.problems]
        if len(ids) != len(set(ids)):
            raise ValueError("A problem can appear only once in a set")
        _unique_aptitude(self.aptitude)
        return self


class AptitudeRound(StrictModel):
    enabled: bool = False
    title: str = Field(default="Aptitude & reasoning", min_length=1, max_length=60)
    duration_minutes: int = Field(default=30, ge=5, le=240)
    shuffle_questions: bool = True
    shuffle_options: bool = True
    negative_marking: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    same_for_all_sets: bool = False
    questions: list[AptitudeEntry] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def unique_questions(self):
        _unique_aptitude(self.questions)
        return self


class CodingRound(StrictModel):
    enabled: bool = True
    title: str = Field(default="Coding", min_length=1, max_length=60)
    duration_minutes: int = Field(default=60, ge=5, le=480)


class Rounds(StrictModel):
    aptitude: AptitudeRound = Field(default_factory=AptitudeRound)
    coding: CodingRound = Field(default_factory=CodingRound)

    @model_validator(mode="after")
    def one_round(self):
        if not (self.aptitude.enabled or self.coding.enabled):
            raise ValueError("Enable at least one round")
        return self


class Proctoring(StrictModel):
    lockdown: bool = True
    grace_seconds: int = Field(default=15, ge=5, le=120)
    max_violations: int = Field(default=3, ge=0, le=50)
    # "optional" (the default): candidates may turn on their camera for photos or start
    # without it (recorded for administrators). "required" is the strict choice: no
    # camera, no start, unless an administrator allows a candidate.
    camera: Literal["off", "optional", "required"] = "optional"
    screen: Literal["off", "required"] = "off"
    snapshot_interval_seconds: int = Field(default=60, ge=15, le=600)
    block_clipboard: bool = True
    single_monitor: bool = True
    chromium_only: bool = False
    reconnect_grace_seconds: int = Field(default=180, ge=30, le=3600)
    single_session: bool = True
    watermark: bool = True
    seb_config_key: str = Field(default="", pattern=r"^([0-9a-fA-F]{64})?$")


class ReadyPage(StrictModel):
    headline: str = Field(default="", max_length=140)
    intro: str = Field(default="", max_length=6000)
    dos: list[str] = Field(default_factory=list, max_length=20)
    donts: list[str] = Field(default_factory=list, max_length=20)
    declaration: str = Field(default="", max_length=1200)

    @field_validator("dos", "donts")
    @classmethod
    def short_items(cls, value):
        items = [v.strip() for v in value if v.strip()]
        if any(len(v) > 300 for v in items):
            raise ValueError("Keep each instruction under 300 characters")
        return items


def set_overlap(sets: list[dict], *, coding: bool = True, aptitude: bool = True) -> str | None:
    """Why a set list is refused, or None. Each coding problem, and each aptitude question of a
    set's own list, may be in one set only (``aptitude=False``: the round is off or every set
    shares one list). One pass over the lists; no database access."""
    for on, kind, key, noun in ((coding, "problems", "problem_id", "coding problem"), (aptitude, "aptitude", "question_id", "aptitude question")):
        if not on:
            continue
        holders: dict[str, list[str]] = {}
        for test_set in sets:
            for entry in test_set.get(kind) or []:
                holders.setdefault(entry[key], []).append(test_set["name"])
        shared = {item: names for item, names in holders.items() if len(set(names)) > 1}
        if not shared:
            continue
        names = list(dict.fromkeys(name for held in shared.values() for name in held))
        where = ", ".join(names[:-1]) + f" and {names[-1]}"
        if kind == "problems":
            items = sorted(shared)
            listed = ", ".join(items[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")
            return f"Each coding problem can be in only one set: {listed} {'is' if len(items) == 1 else 'are'} in more than one set ({where})."
        count = len(shared)
        return (f"Each aptitude question can be in only one set: {count} {noun if count == 1 else noun + 's'} "
                f"{'is' if count == 1 else 'are'} in more than one set ({where}). Keep each in one set, "
                "or use the same aptitude questions for every set.")
    return None


class AssessmentBody(StrictModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(default="", max_length=5000)
    instructions: str = Field(default="", max_length=15000)
    allow_written: bool = False
    duration_minutes: int = Field(default=90, ge=5, le=600)
    join_code: str | None = Field(default=None, min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    starts_at: float | None = Field(default=None, allow_inf_nan=False)
    ends_at: float | None = Field(default=None, allow_inf_nan=False)
    sets: list[TestSet] = Field(default_factory=list, max_length=12)
    revision: int | None = Field(default=None, ge=1)
    # Omitted by older clients: the original single coding round without a ready page.
    rounds: Rounds | None = None
    proctoring: Proctoring | None = None
    ready_page: ReadyPage | None = None

    @field_validator("starts_at", "ends_at", mode="before")
    @classmethod
    def parse_date(cls, value):
        if isinstance(value, str) and value:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        return value

    @model_validator(mode="after")
    def valid_schedule(self):
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("Closing time must be after opening time")
        names = [s.name.casefold() for s in self.sets]
        if len(names) != len(set(names)):
            raise ValueError("Set names must be unique")
        if self.rounds:
            for key in ("aptitude", "coding"):
                config = getattr(self.rounds, key)
                if config.enabled and config.duration_minutes > self.duration_minutes:
                    raise ValueError(f"The {config.title} round cannot be longer than the overall duration")
            if self.allow_written and not self.rounds.coding.enabled:
                raise ValueError("Written approaches need the coding round")
        elif self.duration_minutes > 480:
            raise ValueError("duration_minutes must be at most 480")
        aptitude = self.rounds.aptitude if self.rounds else None
        reason = set_overlap([s.model_dump() for s in self.sets], coding=not self.rounds or self.rounds.coding.enabled,
                             aptitude=bool(aptitude and aptitude.enabled and not aptitude.same_for_all_sets))
        if reason:
            raise ValueError(reason)
        return self


class DraftBody(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    language: Literal["c", "cpp", "java", "python", "written"]
    code: str = Field(max_length=64000)
    revision: int | None = Field(default=None, ge=0)

    @field_validator("code", mode="before")
    @classmethod
    def preserve_code(cls, value):
        return value


class SubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_id: str = Field(min_length=1, max_length=100)
    language: Literal["c", "cpp", "java", "python"]
    code: str = Field(min_length=1, max_length=64000)
    mode: Literal["run", "submit"] = "submit"
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


class WrittenSubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=20000)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("text")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Write an approach before submitting")
        return value


class WrittenReviewBody(StrictModel):
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    reason: str = Field(min_length=5, max_length=4000)


def written_configured(request_or_app, policy=None) -> bool:
    app = getattr(request_or_app, "app", request_or_app)
    grader = getattr(app.state, "written_grader", None)
    if not grader:
        return False
    return bool(grader.configured(policy=policy))


class EventBody(StrictModel):
    kind: Literal["visibility_hidden", "visibility_visible", "fullscreen_exit", "paste", "connection_restored"]
    detail: str = Field(default="", max_length=500)


class ResetPinBody(StrictModel):
    pin: str = Field(min_length=6, max_length=128)


class ExtendBody(StrictModel):
    minutes: int = Field(ge=1, le=240)
    reason: str = Field(min_length=5, max_length=500)


class ReviewBody(StrictModel):
    decision: Literal["pending", "shortlisted", "rejected"]
    note: str = Field(default="", max_length=4000)


def summary(p: Problem) -> dict:
    return {"id": p.id, "title": p.title, "difficulty": p.difficulty, "category": p.category, "tags": p.tags,
            "languages": p.languages, "examples": len(p.examples), "hidden_tests": len(p.hidden)}


def problem_detail(p: Problem) -> dict:
    sig = p.signature
    return {**summary(p), "statement": p.statement,
            "signature": {"function": sig.function, "params": [{"name": v.name, "type": str(v.type)} for v in sig.params],
                          "returns": str(sig.returns), "output_param": sig.output_param,
                          "structs": {n: [{"name": f.name, "type": str(f.type)} for f in s.fields] for n, s in sig.structs.items()}},
            "comparator": p.comparator.type,
            "limits": {lang: dict(zip(("time_ms", "memory_mb"), p.limits.for_language(LANGUAGES[lang]))) for lang in p.languages},
            "examples": [{"name": e.name, "input": e.read_input(), "output": e.expected(), "explanation": e.explanation} for e in p.examples],
            "starter_code": p.starter_code(), "unsupported_languages": p.unsupported}


def get_bank_problem(request, db, problem_id: str) -> Problem:
    # An administrator's edit (problem studio) takes the original's place for draft
    # and future assessments; published ones keep their frozen snapshot.
    state = db.get(ProblemState, problem_id)
    if state and state.deleted_at is not None:
        raise HTTPException(404, f"Problem {problem_id!r} was not found")
    edit = db.get(ProblemEdit, problem_id)
    if edit:
        from .problem_studio import edited_problem
        return edited_problem(request.app, edit)
    if problem_id in request.app.state.store:
        return request.app.state.store.get(problem_id)
    imported = db.get(ImportedProblem, problem_id)
    if imported:
        from ..platform_import import problem_from_pack
        return problem_from_pack(imported.payload)
    raise HTTPException(404, f"Problem {problem_id!r} was not found")


def get_snapshot_problem(request, assessment: Assessment, problem_id: str) -> Problem:
    key = (assessment.id, problem_id)
    cache = request.app.state.snapshot_cache
    if key in cache:
        return cache[key]
    with request.app.state.platform.sessions() as db:
        snapshot = db.scalar(select(ProblemSnapshot).where(ProblemSnapshot.assessment_id == assessment.id, ProblemSnapshot.problem_id == problem_id))
        payload = snapshot.payload if snapshot else None
    if not payload:
        raise HTTPException(409, "Published problem snapshot is unavailable. Contact the administrator.")
    from ..platform_import import problem_from_snapshot
    source = request.app.state.store.get(problem_id) if problem_id in request.app.state.store else None
    problem = problem_from_snapshot(payload, source_problem=source)
    if len(cache) >= 64:
        cache.pop(next(iter(cache)), None)
    cache[key] = problem
    return problem


def coding_enabled(assessment: Assessment) -> bool:
    return lifecycle.has_round(assessment, "coding")


def aptitude_total(assessment: Assessment, set_name: str | None = None) -> float:
    from .aptitude import aptitude_config, aptitude_entries
    if not aptitude_config(assessment).get("enabled"):
        return 0.0
    name = set_name or (assessment.sets[0]["name"] if assessment.sets else "")
    return round(sum(float(e.get("marks") or 1) for e in aptitude_entries(assessment, name)), 2)


def assessment_dict(db, assessment: Assessment) -> dict:
    coding = coding_enabled(assessment)
    totals = [(sum(p["points"] for p in s["problems"]) if coding else 0) + aptitude_total(assessment, s["name"]) for s in assessment.sets]
    rounds = assessment.rounds or {}
    return {"id": assessment.id, "title": assessment.title, "description": assessment.description,
            "instructions": assessment.instructions, "join_code": assessment.join_code, "allow_written": assessment.allow_written, "written_policy": assessment.written_policy,
            "duration_minutes": assessment.duration_minutes, "starts_at": assessment.starts_at, "ends_at": assessment.ends_at,
            "status": assessment.status, "sets": assessment.sets, "revision": assessment.revision, "created_at": assessment.created_at,
            "rounds": rounds, "proctoring": assessment.proctoring or {}, "ready_page": assessment.ready_page or {},
            "round_plan": [{"key": r["key"], "title": r["title"], "duration_minutes": r["duration"] // 60} for r in lifecycle.round_plan(assessment)],
            "candidate_count": db.scalar(select(func.count()).select_from(Candidate).where(Candidate.assessment_id == assessment.id)),
            "access": assessment.access or "open",
            "invited_count": db.scalar(select(func.count()).select_from(Invitation).where(Invitation.assessment_id == assessment.id)),
            "total_points": round(max(totals, default=0), 2)}


def assigned(assessment: Assessment, candidate: Candidate) -> dict:
    for test_set in assessment.sets:
        if test_set["name"] == candidate.set_name:
            return test_set
    raise HTTPException(409, "Assigned question set is unavailable. Contact the administrator.")


def candidate_context(db, candidate_id: str, *, writable=False, lock=False):
    assessment = None
    if lock:
        if db.bind.dialect.name == "sqlite":
            # Callers may have already acquired the SQLite write lock. The DBAPI
            # state distinguishes that from SQLAlchemy's implicit transaction.
            if not db.connection().connection.driver_connection.in_transaction:
                db.execute(text("BEGIN IMMEDIATE"))
        assessment_id = db.scalar(select(Candidate.assessment_id).where(Candidate.id == candidate_id))
        if assessment_id:
            # Shared assessment locks permit candidates to save concurrently but
            # fence close/archive transitions until admitted work is committed.
            # Always lock Assessment before Candidate, as enrollment does.
            assessment = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update(read=True))
    query = select(Candidate).where(Candidate.id == candidate_id)
    candidate = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    if not candidate:
        raise HTTPException(401, "Candidate session is no longer available")
    assessment = assessment or db.get(Assessment, candidate.assessment_id)
    if not assessment:
        raise HTTPException(404, "Assessment was not found")
    if writable:
        status = candidate_status(candidate, assessment)
        if status == "ready":
            raise HTTPException(409, "Start your assessment from the ready page first.")
        if status != "in_progress":
            raise HTTPException(409, "This assessment attempt is finished. Your saved work is retained.")
    return candidate, assessment


def ensure_problem(assessment, candidate, problem_id):
    entry = next((p for p in assigned(assessment, candidate)["problems"] if p["problem_id"] == problem_id), None)
    if not entry:
        raise HTTPException(404, "This problem is not part of your assigned set")
    return entry


def best_score_query():
    # Aggregate inside SQL without loading source code or test-result JSON into reports.
    return select(Submission.candidate_id, Submission.problem_id, func.max(Submission.result["score"].as_float())).where(
        Submission.kind == "code", Submission.mode == "submit", Submission.status == "completed", Submission.result["verdict"].as_string() != "INTERNAL_ERROR"
    ).group_by(Submission.candidate_id, Submission.problem_id)


def bounded_score(value):
    try:
        value = float(value or 0)
        return min(100, max(0, value)) if math.isfinite(value) else 0
    except (TypeError, ValueError):
        return 0


def counted_ids(choice) -> dict:
    """The answers of a problem that are evaluated: its latest code and its latest written approach.

    Rows saved before both were kept name a single answer in ``kind``/``submission_id``."""
    if choice.code_submission_id is None and choice.written_submission_id is None:
        return {"code": choice.submission_id if choice.kind == "code" else None,
                "written": choice.submission_id if choice.kind == "written" else None}
    return {"code": choice.code_submission_id, "written": choice.written_submission_id}


def counted_kinds(mode) -> set:
    """The kinds of answer a problem has (``code``/``written``); attempts from before response
    choices have a code mode without the per-kind entries."""
    if "code" not in mode:
        return {mode["kind"]}
    return {kind for kind in ("code", "written") if mode.get(kind)}


def is_counted(mode, submission_id) -> bool:
    """Whether ``submission_id`` is one of the problem's evaluated answers."""
    if not mode or not submission_id:
        return False
    if "code" not in mode:
        return mode.get("submission_id") == submission_id
    return any((mode.get(kind) or {}).get("submission_id") == submission_id for kind in ("code", "written"))


def response_states(db, ids):
    """Batch score projections. A problem's latest code and its latest written approach are both
    evaluated; the problem counts the higher of the two (``best``). ``code_marks`` and
    ``written_marks`` keep each kind's own percentage."""
    states = {cid: {"best": {}, "modes": {}, "written": {}, "code": {}, "code_marks": {}, "written_marks": {}} for cid in ids}
    if not ids:
        return states
    for cid, pid, mark in db.execute(best_score_query().where(Submission.candidate_id.in_(ids))):
        states[cid]["best"][pid] = states[cid]["code_marks"][pid] = bounded_score(mark)
    # Legacy attempts predate response choices. Their original best-code rule is
    # preserved, including pending or failed code responses in mode summaries.
    # With a choice, the problem's latest code and latest written approach count, below.
    code_verdicts, code_marks = {}, {}
    for cid, pid, sid, status, verdict, mark in db.execute(select(Submission.candidate_id, Submission.problem_id, Submission.id,
            Submission.status, Submission.result["verdict"].as_string(), Submission.result["score"].as_float())
            .where(Submission.candidate_id.in_(ids), Submission.kind == "code", Submission.mode == "submit")
            .order_by(Submission.created_at.desc(), Submission.id.desc())):
        states[cid]["modes"].setdefault(pid, {"kind": "code", "submission_id": None, "status": None})
        projection = states[cid]["code"].setdefault(pid, {"pending": 0, "latest_status": status, "latest_verdict": verdict})
        projection["pending"] += status in {"queued", "running"}
        code_verdicts[sid] = verdict
        code_marks[sid] = bounded_score(mark) if status == "completed" and verdict != "INTERNAL_ERROR" else 0
    choices = db.scalars(select(ResponseChoice).where(ResponseChoice.candidate_id.in_(ids))).all()
    counted = {choice.id: counted_ids(choice) for choice in choices}
    selected = {c.submission_id for c in choices} | {sid for pair in counted.values() for sid in pair.values() if sid}
    statuses = dict(db.execute(select(Submission.id, Submission.status).where(Submission.id.in_(selected))).all()) if selected else {}
    rows = {s.id: s for s in db.scalars(select(Submission).where(Submission.id.in_(selected), Submission.kind == "written")
                                      .options(load_only(Submission.id, Submission.status, Submission.result)))} if selected else {}
    for choice in choices:
        state, pid, pair = states[choice.candidate_id], choice.problem_id, counted[choice.id]
        # kind/submission_id/status: the latest answer of either kind, as before; code/written: each kind's.
        state["modes"][pid] = {"kind": choice.kind, "submission_id": choice.submission_id,
                               "status": statuses.get(choice.submission_id, "failed"),
                               **{kind: {"submission_id": sid, "status": statuses.get(sid, "failed")} if sid else None
                                  for kind, sid in pair.items()}}
        state["code"].pop(pid, None)
        state["code_marks"].pop(pid, None)
        if pair["code"]:
            status = statuses.get(pair["code"], "failed")
            state["code"][pid] = {"pending": int(status in {"queued", "running"}), "latest_status": status,
                                  "latest_verdict": code_verdicts.get(pair["code"])}
            state["code_marks"][pid] = code_marks.get(pair["code"], 0)
        if pair["written"]:
            row = rows.get(pair["written"])
            state["written"][pid] = row
            result = (row.result or {}) if row else {}
            state["written_marks"][pid] = bounded_score(result.get("effective_score", result.get("score"))) if row and row.status == "completed" else 0
        state["best"][pid] = max(state["code_marks"].get(pid, 0), state["written_marks"].get(pid, 0))
    return states


def coding_entries(assessment, candidate):
    return assigned(assessment, candidate)["problems"] if coding_enabled(assessment) else []


def scores(db, candidate, assessment, best=None):
    if best is None:
        best = response_states(db, [candidate.id])[candidate.id]["best"]
    entries = coding_entries(assessment, candidate)
    maximum = sum(p["points"] for p in entries)
    score = round(sum(p["points"] * best.get(p["problem_id"], 0) / 100 for p in entries), 2)
    return score, maximum, best


def submission_dict(submission, *, include_code=False, selected=None, mask_written=False):
    value = {key: getattr(submission, key) for key in ("id", "problem_id", "kind", "language", "mode", "status", "result", "error", "created_at", "completed_at")}
    value["is_selected"] = selected
    value["is_superseded"] = submission.status == "superseded" or (submission.kind == "written" and selected is False)
    if submission.kind == "written" and submission.result and not include_code:
        # Provider identifiers, grading guidance, audit notes and internal flags
        # belong to the administrator. Candidate feedback is deliberately small.
        value["result"] = {k: v for k, v in submission.result.items() if k in {"kind", "verdict", "score", "effective_score"}}
    if submission.kind == "written" and mask_written and submission.status != "superseded":
        # Written answers can be graded while the test continues; the candidate
        # must not see (and iterate against) a grade before finishing.
        value.update(status="awaiting_finish", result=None, error=None, completed_at=None)
    if include_code:
        value["code"] = submission.code
        value["diagnostic"] = submission.diagnostic
    return value


def draft_dict(draft):
    return {key: getattr(draft, key) for key in ("problem_id", "language", "code", "revision", "updated_at")}


def grading_summary(state):
    rows = state["written"].values()
    pending = sum(row is not None and row.status in {"awaiting_finish", "queued", "running"} for row in rows)
    failed = sum(row is None or row.status in {"failed", "blocked_config"} for row in rows)
    review_pending = sum(row is not None and row.status == "completed" and not (row.result or {}).get("manual_review") for row in rows)
    active_code = [state["code"].get(pid, {}) for pid, mode in state["modes"].items() if "code" in counted_kinds(mode)]
    code_pending = sum(projection.get("pending", 0) for projection in active_code)
    code_failed = sum(projection.get("latest_status") == "failed" or projection.get("latest_status") == "completed" and
                      projection.get("latest_verdict") == "INTERNAL_ERROR" for projection in active_code)
    return {"written_pending": pending, "written_failed": failed, "written_review_pending": review_pending,
            "code_pending": code_pending, "code_failed": code_failed,
            "grade_status": "needs_attention" if failed or review_pending or code_failed else "pending" if pending or code_pending else "complete",
            "score_provisional": bool(pending or failed or review_pending or code_pending or code_failed)}


def report_dict(db, candidate, assessment, best=None, event_count=None, state=None, aptitude=None, flags=None):
    state = state or response_states(db, [candidate.id])[candidate.id]
    best = state["best"] if best is None else best
    coding_score, coding_max, best = scores(db, candidate, assessment, best)
    modes = state["modes"]
    kinds = set().union(*(counted_kinds(v) for v in modes.values()))
    code_marks, written_marks = state.get("code_marks", {}), state.get("written_marks", {})
    entries = coding_entries(assessment, candidate)
    # Marks earned by each kind of answer; coding_score counts the higher of the two per problem.
    code_score = round(sum(p["points"] * code_marks.get(p["problem_id"], 0) / 100 for p in entries), 2)
    written_score = round(sum(p["points"] * written_marks.get(p["problem_id"], 0) / 100 for p in entries), 2)
    if aptitude is None and lifecycle.has_round(assessment, "aptitude"):
        from .aptitude import batch_scores
        aptitude = batch_scores(db, [candidate], {assessment.id: assessment}).get(candidate.id)
    aptitude = aptitude or {}
    score = round(coding_score + aptitude.get("score", 0), 2)
    maximum = round(coding_max + aptitude.get("max", 0), 2)
    view = lifecycle.state_view(candidate, assessment)
    return {"id": candidate.id, "name": candidate.name, "roll_number": candidate.roll_number, "course": candidate.course,
            "phone": candidate.phone, "email": candidate.email,
            "assessment_id": assessment.id, "assessment_title": assessment.title, "set_name": candidate.set_name,
            "status": candidate_status(candidate, assessment), "started_at": candidate.started_at, "deadline": candidate.deadline,
            "joined_at": candidate.joined_at, "finish_reason": candidate.finish_reason,
            "finalized_at": candidate.finalized_at, "score": score, "max_score": maximum,
            "review_decision": candidate.review_decision, "review_note": candidate.review_note,
            "percentage": round(score * 100 / maximum, 2) if maximum else 0, "problem_scores": best,
            "coding_score": coding_score, "coding_max": coding_max,
            "code_score": code_score, "written_score": written_score,
            "code_problem_scores": code_marks, "written_problem_scores": written_marks,
            "aptitude_score": aptitude.get("score"), "aptitude_max": aptitude.get("max"),
            "aptitude_answered": aptitude.get("answered"), "aptitude_correct": aptitude.get("correct"),
            "aptitude_wrong": aptitude.get("wrong"), "aptitude_questions": aptitude.get("questions"),
            "aptitude_sections": aptitude.get("sections"),
            "rounds": [r["key"] for r in lifecycle.round_plan(assessment)] or ["coding"],
            "phase": view["phase"] if view else None, "current_round": view["round"] if view else None,
            "resuming": bool(view and view["resuming"]),
            "violations": view["violations"] if view else 0,
            "answer_mode": "mixed" if len(kinds) > 1 else next(iter(kinds), "none"), "answer_modes": modes,
            **grading_summary(state),
            "high_severity_events": (flags or {}).get(candidate.id, 0),
            "integrity_events": event_count if event_count is not None else db.scalar(select(func.count()).select_from(IntegrityEvent).where(IntegrityEvent.candidate_id == candidate.id))}


def batch_reports(db, candidates, assessments):
    ids = [c.id for c in candidates]
    if not ids:
        return []
    from .aptitude import batch_scores
    states = response_states(db, ids)
    counts = dict(db.execute(select(IntegrityEvent.candidate_id, func.count()).where(IntegrityEvent.candidate_id.in_(ids)).group_by(IntegrityEvent.candidate_id)).all())
    flags = dict(db.execute(select(IntegrityEvent.candidate_id, func.count()).where(IntegrityEvent.candidate_id.in_(ids), IntegrityEvent.severity == "high")
                            .group_by(IntegrityEvent.candidate_id)).all())
    aptitude = batch_scores(db, candidates, assessments)
    return [report_dict(db, c, assessments[c.assessment_id], states[c.id]["best"], counts.get(c.id, 0), state=states[c.id],
                        aptitude=aptitude.get(c.id) or {}, flags=flags) for c in candidates]


DEFAULT_READY_PAGE = {
    "headline": "Before you begin",
    "intro": "Read these instructions carefully. Your timer starts only when you press **Start assessment**.",
    "dos": ["Use a laptop or desktop with a stable internet connection and a charged battery.",
            "Keep this window in full screen until you finish the whole assessment.",
            "If your camera is on, keep your face clearly visible in a well-lit room.",
            "Answer every question yourself. Your work is saved automatically."],
    "donts": ["Do not switch tabs, open other applications or exit full screen.",
              "Do not use another device, a calculator app, notes, AI tools or help from anyone.",
              "Do not copy, paste, take screenshots or record the questions.",
              "Do not refresh or close the browser. Leaving the secure window will auto-submit your test."],
    "declaration": "I will complete this assessment on my own, follow these rules, and accept that leaving the secure window may submit my test automatically.",
}


def coding_started(candidate, assessment) -> bool:
    """Coding problems stay hidden until the candidate's coding round has begun."""
    if not candidate.attempt_state:
        return True
    entry = lifecycle.round_entry(candidate.attempt_state, "coding")
    if entry is None:
        return False
    if entry.get("started_at") is not None:
        return True
    view = lifecycle.resolve(candidate.attempt_state, candidate.deadline, now()) if not candidate.finalized_at else candidate.attempt_state
    entry = lifecycle.round_entry(view, "coding")
    return bool(entry and entry.get("started_at") is not None)


def client_policy(assessment, candidate=None) -> dict:
    policy = lifecycle.candidate_policy(candidate, assessment) if candidate is not None else lifecycle.proctoring_policy(assessment)
    value = {k: policy[k] for k in ("lockdown", "grace_seconds", "max_violations", "camera", "screen", "snapshot_interval_seconds",
                                    "block_clipboard", "single_monitor", "chromium_only", "reconnect_grace_seconds", "watermark")}
    value["safe_exam_browser"] = bool(policy.get("seb_config_key"))
    value["camera_exempt"] = bool(policy.get("camera_exempt"))
    return value


def attempt_dict(request, db, candidate, assessment):
    status = candidate_status(candidate, assessment)
    mask = status in {"in_progress", "ready"}
    state = response_states(db, [candidate.id])[candidate.id]
    best = dict(state["best"])
    if mask:
        for pid, mode in state["modes"].items():
            if "written" in counted_kinds(mode):
                best[pid] = state["code_marks"].get(pid, 0)  # the code's own marks; the written grade stays hidden
    score, maximum, best = scores(db, candidate, assessment, best)
    test_set = assigned(assessment, candidate)
    show_coding = coding_enabled(assessment) and coding_started(candidate, assessment)

    def masked(mode):
        if not mask:
            return mode
        mode = dict(mode)
        if mode["kind"] == "written" and mode.get("status") != "superseded":
            mode["status"] = "awaiting_finish"
        if mode.get("written") and mode["written"]["status"] != "superseded":
            mode["written"] = {**mode["written"], "status": "awaiting_finish"}
        return mode

    modes = {pid: masked(mode) for pid, mode in state["modes"].items()}
    problems = []
    for entry in (test_set["problems"] if show_coding else []):
        payload = assessment.snapshots.get(entry["problem_id"], {})
        # Metadata can be read without parsing the large hidden-test snapshot.
        problems.append({"id": entry["problem_id"], "title": payload.get("title", entry["problem_id"]), "difficulty": payload.get("difficulty", "Medium"),
                         "category": payload.get("category", "General"), "tags": payload.get("tags", []), "languages": payload.get("languages", list(LANGUAGES)),
                         "examples": len(payload.get("examples", [])), "hidden_tests": len(payload.get("hidden_tests", [])),
                         "points": entry["points"], "best_score": best.get(entry["problem_id"], 0),
                         "answer_mode": modes.get(entry["problem_id"], {}).get("kind"),
                         "selected_submission_id": modes.get(entry["problem_id"], {}).get("submission_id")})
    rows = db.scalars(select(Submission).where(Submission.candidate_id == candidate.id).order_by(Submission.created_at.desc()).limit(100)).all() if show_coding else []
    summary = grading_summary(state)
    if mask:
        summary.update(written_pending=0, written_failed=0, written_review_pending=0)
    value = {"id": candidate.id, "candidate": {"id": candidate.id, "name": candidate.name, "roll_number": candidate.roll_number, "course": candidate.course},
             "assessment": {"id": assessment.id, "title": assessment.title, "description": assessment.description, "instructions": assessment.instructions,
                            "duration_minutes": assessment.duration_minutes, "allow_written": assessment.allow_written and coding_enabled(assessment),
                            # Only ahead after a reopen scheduled for later: the ready page waits for it.
                            "starts_at": assessment.starts_at},
             "set": {"name": test_set["name"], "problems": problems, "problem_count": len(test_set["problems"]) if coding_enabled(assessment) else 0},
             "status": status, "started_at": candidate.started_at, "deadline": candidate.deadline, "server_time": now(),
             "score": score, "max_score": maximum, "answer_modes": modes, **summary,
             "submissions": [submission_dict(s, selected=is_counted(state["modes"].get(s.problem_id), s.id), mask_written=mask) for s in rows],
             "drafts": [draft_dict(d) for d in db.scalars(select(Draft).where(Draft.candidate_id == candidate.id))] if show_coding else []}
    if candidate.attempt_state:
        from .aptitude import aptitude_config, aptitude_entries
        plan = lifecycle.round_plan(assessment)
        aptitude_count = len(aptitude_entries(assessment, candidate.set_name)) if aptitude_config(assessment).get("enabled") else 0
        answered = 0
        if aptitude_count:
            from .database import AptitudeAnswer
            answered = db.scalar(select(func.count()).select_from(AptitudeAnswer).where(AptitudeAnswer.candidate_id == candidate.id,
                                                                                      AptitudeAnswer.choice.is_not(None))) or 0
        ready = {**DEFAULT_READY_PAGE, **{k: v for k, v in (assessment.ready_page or {}).items() if v}}
        value.update(flow=lifecycle.state_view(candidate, assessment), proctoring=client_policy(assessment, candidate), ready_page=ready,
                     round_plan=[{"key": r["key"], "title": r["title"], "duration_minutes": r["duration"] // 60,
                                  "items": aptitude_count if r["key"] == "aptitude" else len(test_set["problems"])} for r in plan],
                     aptitude={"total": aptitude_count, "answered": answered,
                               "negative_marking": float(aptitude_config(assessment).get("negative_marking") or 0)},
                     # The camera problem this ready page last reported, so a camera that
                     # works now clears it (and one that always worked sends nothing).
                     camera_check=(candidate.attempt_state.get("camera_check") or {}).get("status"))
    return value


def audit(db, actor, action, subject="", detail=""):
    db.add(Audit(actor_id=actor, action=action, subject_id=subject, detail=detail[:500]))


def select_response(db, candidate, submission):
    """Make ``submission`` the problem's answer of its kind and remove the earlier ones of that kind.

    A problem's latest code and its latest written approach are both evaluated: new code
    replaces earlier code, a new written approach replaces the earlier written approach, and
    the other kind stays. Replaced submissions are deleted, so reports show each kind's
    current answer and storage does not grow with every resubmission. Queued work for them
    simply disappears; a worker already evaluating one finishes harmlessly, because its fenced
    update no longer matches a row (and no provider call is spent on a written answer that
    was not yet graded).
    """
    choice = db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == candidate.id,
                                                   ResponseChoice.problem_id == submission.problem_id))
    if choice:
        counted = counted_ids(choice)  # a row from before both were kept: keep its one answer
        counted[submission.kind] = submission.id
        choice.kind, choice.submission_id = submission.kind, submission.id
        choice.code_submission_id, choice.written_submission_id = counted["code"], counted["written"]
    else:
        db.add(ResponseChoice(candidate_id=candidate.id, problem_id=submission.problem_id,
                              kind=submission.kind, submission_id=submission.id,
                              code_submission_id=submission.id if submission.kind == "code" else None,
                              written_submission_id=submission.id if submission.kind == "written" else None))
    db.flush()  # the choice points at the new answer before the earlier ones go
    db.execute(delete(Submission).where(Submission.candidate_id == candidate.id, Submission.problem_id == submission.problem_id,
                                        Submission.mode == "submit", Submission.kind == submission.kind,
                                        Submission.id != submission.id))


def keep_latest_run(db, candidate, run):
    """Example runs never count; only a problem's latest run is kept for its console."""
    db.execute(delete(Submission).where(Submission.candidate_id == candidate.id, Submission.problem_id == run.problem_id,
                                        Submission.mode == "run", Submission.id != run.id))


def release_written_early(db, candidate, assessment, configured, cutoff):
    """Start grading selected written answers while the attempt continues.

    Only answers submitted before ``cutoff`` (the debounce) are released, so quick
    resubmissions do not each cost a provider call. Results stay hidden from the
    candidate until the attempt ends; a superseded answer's grade is discarded.
    """
    if not configured or candidate_status(candidate, assessment) != "in_progress":
        return
    choices = db.scalars(select(ResponseChoice).where(ResponseChoice.candidate_id == candidate.id)).all()
    for submission_id in filter(None, (counted_ids(choice)["written"] for choice in choices)):
        row = db.get(Submission, submission_id)
        if row and row.status == "awaiting_finish" and row.created_at <= cutoff:
            row.status, row.error, row.lease_owner, row.lease_until = "queued", None, None, None


def enforce(request, db, candidate, assessment):
    """Apply round transitions and secure-window enforcement before a candidate write."""
    lifecycle.persist(db, candidate, assessment, written_configured(request, assessment.written_policy))


def require_round(candidate, assessment, key, message=None):
    if not lifecycle.round_open(candidate, assessment, key):
        status = candidate_status(candidate, assessment)
        if status == "ready":
            raise HTTPException(409, "Start your assessment from the ready page first.")
        if status not in {"in_progress"}:
            raise HTTPException(409, "This assessment attempt is finished. Your saved work is retained.")
        raise HTTPException(409, message or f"The {lifecycle.ROUND_TITLES.get(key, key).lower()} round is not open now.")


@router.get("/admin/grading-config")
def grading_config(request: Request, actor=Depends(require_admin)):
    from .written_grading import grading_config as config
    return {**config(), "configured": written_configured(request)}


@router.get("/session")
def session_info(request: Request):
    who = identity(request)
    if who is None:
        return {"role": None}
    with request.app.state.platform.sessions() as db:
        if who[0] == "admin":
            admin = db.get(Admin, who[1])
            return {"role": "admin", "user": {"id": admin.id, "username": admin.username}}
        candidate, assessment = candidate_context(db, who[1])
        return {"role": "candidate", "user": {"id": candidate.id, "name": candidate.name}, "attempt": attempt_dict(request, db, candidate, assessment)}


@router.post("/admin/login")
def admin_login(request: Request, response: Response, body: AdminLogin):
    throttle(request, "admin_login", 12, 300)
    with request.app.state.platform.sessions() as db:
        admin = db.scalar(select(Admin).where(Admin.username == body.username))
        if not admin:
            # Perform comparable work for missing usernames to reduce enumeration.
            verify_password(body.password, "pbkdf2_sha256$310000$invalid$" + "0" * 64)
            raise HTTPException(401, "Invalid username or password")
        if not verify_password(body.password, admin.password_hash):
            raise HTTPException(401, "Invalid username or password")
        set_session(request, response, "admin", admin.id)
        return {"role": "admin", "user": {"id": admin.id, "username": admin.username}}


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE, "")
    if token:
        with request.app.state.platform.sessions.begin() as db:
            db.execute(delete(LoginSession).where(LoginSession.token_hash == hashlib.sha256(token.encode()).hexdigest()))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/admin/assessments")
def assessments(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return [assessment_dict(db, a) for a in db.scalars(select(Assessment).order_by(Assessment.created_at.desc()).limit(500))]


@router.get("/admin/assessments/{assessment_id}")
def assessment_get(request: Request, assessment_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        return assessment_dict(db, a)


def apply_assessment(request, db, assessment, body):
    for test_set in body.sets:
        for p in test_set.problems:
            get_bank_problem(request, db, p.problem_id)
    aptitude_ids = {e.question_id for s in body.sets for e in s.aptitude}
    if body.rounds:
        aptitude_ids |= {e.question_id for e in body.rounds.aptitude.questions}
    if aptitude_ids:
        found = set(db.scalars(select(AptitudeQuestion.id).where(AptitudeQuestion.id.in_(aptitude_ids))))
        if aptitude_ids - found:
            raise HTTPException(404, "An aptitude question was not found in the question bank")
    fields = body.model_dump(exclude={"revision", "join_code"})
    for key in ("rounds", "proctoring", "ready_page"):
        fields[key] = fields[key] or {}
    for key, value in fields.items():
        setattr(assessment, key, value)
    if body.join_code:
        assessment.join_code = body.join_code.upper()


@router.post("/admin/assessments", status_code=201)
def assessment_create(request: Request, body: AssessmentBody, actor=Depends(require_admin)):
    try:
        with request.app.state.platform.sessions.begin() as db:
            a = Assessment(join_code=body.join_code.upper() if body.join_code else secrets.token_hex(4).upper())
            apply_assessment(request, db, a, body)
            db.add(a)
            db.flush()
            audit(db, actor, "assessment.create", a.id)
            return assessment_dict(db, a)
    except IntegrityError:
        raise HTTPException(409, "This join code is already in use") from None


@router.put("/admin/assessments/{assessment_id}")
def assessment_update(request: Request, assessment_id: str, body: AssessmentBody, actor=Depends(require_admin)):
    try:
        with request.app.state.platform.sessions.begin() as db:
            if request.app.state.platform.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
            if not a:
                raise HTTPException(404, "Assessment was not found")
            if a.status != "draft":
                raise HTTPException(409, "Published assessments are immutable. Create a new assessment to change questions or marks.")
            if body.revision is not None and body.revision != a.revision:
                raise HTTPException(409, "This assessment was changed in another tab. Reload before saving.")
            apply_assessment(request, db, a, body)
            a.revision += 1
            audit(db, actor, "assessment.update", a.id)
            db.flush()
            return assessment_dict(db, a)
    except IntegrityError:
        raise HTTPException(409, "This join code is already in use") from None


class ReopenAssessmentBody(StrictModel):
    # When it opens again: a later time schedules the reopen (nobody starts before it); a
    # time already past opens it now. Omitted: keep the current opening time.
    starts_at: float | None = Field(default=None, allow_inf_nan=False)
    # A new closing time; needed when the current one has passed. Omitted: keep the current one.
    ends_at: float | None = Field(default=None, allow_inf_nan=False)

    @field_validator("starts_at", "ends_at", mode="before")
    @classmethod
    def parse_date(cls, value):
        if isinstance(value, str) and value:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        return value


# Registered before the generic transition route, which would otherwise take "/reopen".
@router.post("/admin/assessments/{assessment_id}/reopen")
def assessment_reopen(request: Request, assessment_id: str, body: ReopenAssessmentBody | None = None, actor=Depends(require_admin)):
    """Publish a closed assessment again with the same access code and frozen questions.

    Candidates who had not started can start, new candidates can join, and an attempt that was
    running when the assessment closed continues with the time it had left then (it returns to
    the ready page; see attempts.resume_after_close). Finished attempts stay finished; a single
    candidate can still be reopened from their report."""
    body = body or ReopenAssessmentBody()
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if a.status != "closed":
            raise HTTPException(409, "Only a closed assessment can be reopened")
        timestamp = now()
        if body.ends_at is not None:
            if body.ends_at <= timestamp:
                raise HTTPException(422, "Choose a closing time in the future")
        elif a.ends_at and a.ends_at <= timestamp:
            raise HTTPException(422, "The closing time of this assessment has passed. Choose a new closing time to reopen it.")
        if body.starts_at is not None and body.starts_at > timestamp and not lifecycle.uses_rounds(a):
            # Its attempts have no ready page: one interrupted by the close would carry on at once.
            raise HTTPException(422, "This classic single-round assessment can only reopen now, because students who were in the "
                                     "middle of the test continue straight away. Leave the opening time empty.")
        starts_at = a.starts_at if body.starts_at is None else body.starts_at
        ends_at = a.ends_at if body.ends_at is None else body.ends_at
        if starts_at and ends_at and ends_at <= starts_at:
            raise HTTPException(422, "Closing time must be after opening time")
        a.starts_at, a.ends_at = starts_at, ends_at
        closed_at = db.scalar(select(func.max(Audit.created_at)).where(Audit.subject_id == a.id, Audit.action == "assessment.close")) or timestamp
        a.status = "published"
        a.revision += 1
        resumed = 0
        for c in db.scalars(select(Candidate).where(Candidate.assessment_id == a.id).order_by(Candidate.id).with_for_update()):
            if lifecycle.resume_after_close(c, a, closed_at, timestamp):
                resumed += 1
                presence = db.get(Presence, c.id)
                if presence:
                    presence.last_seen = timestamp
                lifecycle.record_event(db, c.id, "attempt_reopened",
                                       "The assessment was reopened: continuing with the time left when it was closed", severity="info")
        utc = lambda moment: f"{datetime.fromtimestamp(moment, timezone.utc):%Y-%m-%d %H:%M} UTC"  # noqa: E731
        audit(db, actor, "assessment.reopen", a.id, f"{resumed} interrupted attempt{'s' if resumed != 1 else ''} resumed"
                                                    + (f"; opening time {utc(a.starts_at)}" if body.starts_at is not None else "")
                                                    + (f"; closing time {utc(a.ends_at)}" if body.ends_at else ""))
        return {**assessment_dict(db, a), "resumed": resumed}


class PublishBody(StrictModel):
    # Who can join. Omitted (older clients): keep the assessment's current setting.
    access: Literal["open", "invite_only"] | None = None


@router.post("/admin/assessments/{assessment_id}/{action}")
def assessment_transition(request: Request, assessment_id: str, action: Literal["publish", "close", "archive"],
                          body: PublishBody | None = None, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if action == "publish":
            if a.status != "draft":
                raise HTTPException(409, "Only draft assessments can be published")
            access = (body.access if body and body.access else None) or a.access or "open"
            if access == "invite_only" and not db.scalar(select(func.count()).select_from(Invitation).where(Invitation.assessment_id == a.id)):
                raise HTTPException(422, "Add at least one student to the invitation list before publishing an invite-only assessment")
            a.access = access
            # Drafts saved before each question was limited to one set.
            aptitude = (a.rounds or {}).get("aptitude") or {}
            reason = set_overlap(a.sets or [], coding=coding_enabled(a),
                                 aptitude=bool(aptitude.get("enabled") and not aptitude.get("same_for_all_sets")))
            if reason:
                raise HTTPException(422, reason)
            coding = coding_enabled(a)
            if not a.sets:
                raise HTTPException(422, "Add at least one question set before publication")
            if coding and any(not s["problems"] for s in a.sets):
                raise HTTPException(422, "Every set must contain at least one question before publication")
            written = a.allow_written and coding
            if written and not written_configured(request):
                raise HTTPException(422, "Configure an OpenAI key and written grading model before publishing an assessment with written responses")
            if written:
                from .written_grading import grading_config as config
                metadata = config()
                a.written_policy = {key: metadata[key] for key in ("provider", "model", "rubric_version")}
            totals = [round(sum(p["points"] for p in s["problems"]), 5) for s in a.sets] if coding else [0]
            if len(set(totals)) != 1:
                raise HTTPException(422, "All randomly allocated sets must have the same total points")
            if a.ends_at and a.ends_at <= now():
                raise HTTPException(422, "The closing time has already passed")
            aptitude_payloads = {}
            if lifecycle.has_round(a, "aptitude"):
                from .aptitude import validate_for_publish
                aptitude_payloads = validate_for_publish(db, a)
            from ..platform_import import snapshot_problem
            snapshots = {}
            for test_set in (a.sets if coding else []):
                for p in test_set["problems"]:
                    if p["problem_id"] not in snapshots:
                        problem = get_bank_problem(request, db, p["problem_id"])
                        state = db.get(ProblemState, problem.id)
                        if state and state.archived:
                            raise HTTPException(422, f"Restore or remove the archived problem \"{problem.title}\" before publishing")
                        if not problem.examples or not problem.hidden:
                            raise HTTPException(422, f"{problem.title} needs visible examples and hidden test cases before publication")
                        db.add(ProblemSnapshot(assessment_id=a.id, problem_id=problem.id, payload=snapshot_problem(problem)))
                        snapshots[problem.id] = {**summary(problem), "examples": [None] * len(problem.examples), "hidden_tests": [None] * len(problem.hidden), "detail": problem_detail(problem)}
            for question_id, payload in aptitude_payloads.items():
                db.add(AptitudeSnapshot(assessment_id=a.id, question_id=question_id, payload=payload))
            a.snapshots = snapshots
            a.status = "published"
        elif action == "close":
            if a.status != "published":
                raise HTTPException(409, "Only a published assessment can be closed")
            a.status = "closed"
        else:
            if a.status == "published":
                raise HTTPException(409, "Close this assessment before archiving it")
            a.status = "archived"
        a.revision += 1
        audit(db, actor, f"assessment.{action}", a.id, ("invite only" if a.access == "invite_only" else "anyone with the code")
                                                       if action == "publish" else "")
        return assessment_dict(db, a)


@router.delete("/admin/assessments/{assessment_id}")
def assessment_delete(request: Request, assessment_id: str, background: BackgroundTasks, actor=Depends(require_admin)):
    """Permanently delete an assessment and everything recorded under it: its candidates, their
    answers, submissions, scores, events and stored photos. Refused while it is live (published,
    including one that opens later), even when nobody is taking it: its access code and invitation
    links are out. Close it first; closing also ends any attempt in progress."""
    from .proctoring import _remove_media, _unlink_media, media_root

    def forget_photos(paths: list[str], folder: str):
        _unlink_media(paths)
        try:
            (media_root() / folder).rmdir()  # the assessment's own folder, once nothing is left in it
        except OSError:
            pass

    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        # Assessment first, as every candidate request locks it: this waits for work in flight.
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if a.status == "published":
            raise HTTPException(409, "This assessment is live. Close it first, then delete it.")
        people = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id)).all()
        working = sum(1 for c in people if candidate_status(c, a) in {"ready", "in_progress"})
        if working:
            raise HTTPException(409, f"{working} {'candidate is' if working == 1 else 'candidates are'} taking this assessment right now. "
                                     "Close it first to end their attempts, then delete it.")
        title, candidates = a.title, len(people)
        mine = select(Candidate.id).where(Candidate.assessment_id == a.id)
        # Children before parents: the foreign keys are enforced. The photo files go after the commit.
        photos, _, paths = _remove_media(db, or_(ProctorMedia.assessment_id == a.id, ProctorMedia.candidate_id.in_(mine)))
        db.execute(delete(ResponseChoice).where(ResponseChoice.candidate_id.in_(mine)))
        db.execute(delete(Submission).where(or_(Submission.assessment_id == a.id, Submission.candidate_id.in_(mine))))
        for model in (Draft, IntegrityEvent, AptitudeAnswer, Presence, ResumeRequest, CandidateMessage):
            db.execute(delete(model).where(model.candidate_id.in_(mine)))
        db.execute(delete(LoginSession).where(LoginSession.role == "candidate", LoginSession.subject_id.in_(mine)))
        # The invitation list and its emails (they point at candidates, so they go first).
        db.execute(delete(OutboundEmail).where(OutboundEmail.assessment_id == a.id))
        db.execute(delete(Invitation).where(Invitation.assessment_id == a.id))
        db.execute(delete(Candidate).where(Candidate.assessment_id == a.id))
        for model in (AptitudeSnapshot, ProblemSnapshot, CameraExemption):
            db.execute(delete(model).where(model.assessment_id == a.id))
        audit(db, actor, "assessment.delete", a.id, f"{title} · {candidates} candidates · {photos} photos")
        folder = a.id
        db.delete(a)
    background.add_task(forget_photos, paths, folder)  # after the response: the disk work never delays it
    return {"deleted": True, "candidates": candidates, "photos": photos}


@router.get("/admin/problems")
def problem_bank(request: Request, archived: bool = False, actor=Depends(require_admin)):
    """The coding test library: active problems, or the archived ones (?archived=true).
    Deleted problems are never listed."""
    from ..platform_import import problem_from_pack
    from .problem_studio import edited_problem
    with request.app.state.platform.sessions() as db:
        edits = {row.problem_id: row for row in db.scalars(select(ProblemEdit))}
        states = {row.problem_id: row for row in db.scalars(select(ProblemState))}

        def shown(problem_id):
            state = states.get(problem_id)
            if state and state.deleted_at is not None:
                return False
            return bool(state and state.archived) == archived

        def listed(problem_id, original, source):
            extra = {"source": source, "archived": archived}
            edit = edits.get(problem_id)
            if not edit:
                return {**summary(original()), **extra, "edited": False}
            try:
                return {**summary(edited_problem(request.app, edit)), **extra, "edited": True, "updated_at": edit.updated_at}
            except (ValueError, TypeError, KeyError) as exc:
                # One unusable edit must not hide the library: list the original, flagged.
                return {**summary(original()), **extra, "edited": True, "edit_error": str(exc)[:300]}

        core = [listed(p.id, lambda p=p: p, "library") for p in request.app.state.store.list() if shown(p.id)]
        return core + [listed(row.id, lambda row=row: problem_from_pack(row.payload), "import")
                       for row in db.scalars(select(ImportedProblem)) if shown(row.id)]


@router.post("/admin/problems/{problem_id}/{action}")
def problem_archive(request: Request, problem_id: str, action: Literal["archive", "restore"], actor=Depends(require_admin)):
    """Archive a library problem (hidden from the library and the assessment editor) or restore it."""
    with request.app.state.platform.sessions.begin() as db:
        problem = get_bank_problem(request, db, problem_id)  # 404 for unknown or deleted problems
        state = db.get(ProblemState, problem_id)
        if not state:
            state = ProblemState(problem_id=problem_id)
            db.add(state)
        state.archived = action == "archive"
        state.updated_at = now()
        audit(db, actor, f"problem.{action}", problem_id, problem.title)
        return {"id": problem_id, "title": problem.title, "archived": state.archived}


@router.delete("/admin/problems/{problem_id}")
def problem_delete(request: Request, problem_id: str, actor=Depends(require_admin)):
    """Permanently delete an archived problem from the coding test library.

    Published, closed and archived assessments judge their own frozen copy (ProblemSnapshot),
    so their candidates' code, results and scores are unaffected. A draft still reads the
    library, so a problem a draft uses cannot be deleted until the draft drops it. An imported
    problem's pack is removed; a built-in problem's files stay installed but it is never listed
    again. Any problem studio edit goes with it."""
    from .problem_studio import usage
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        problem = get_bank_problem(request, db, problem_id)
        state = db.scalar(select(ProblemState).where(ProblemState.problem_id == problem_id).with_for_update())
        if not (state and state.archived):
            raise HTTPException(409, "Only archived problems can be deleted. Archive the problem first.")
        drafts = [a["title"] for a in reversed(usage(db, problem_id)["draft"])]
        if drafts:
            names = ", ".join(f"“{title}”" for title in drafts[:3]) + (f" and {len(drafts) - 3} more" if len(drafts) > 3 else "")
            raise HTTPException(409, f"This problem is still used by the draft assessment{'s' if len(drafts) > 1 else ''} {names}. "
                                     "Remove it there, then delete it.")
        db.execute(delete(ProblemEdit).where(ProblemEdit.problem_id == problem_id))
        imported = db.get(ImportedProblem, problem_id)
        if imported and problem_id not in request.app.state.store:
            db.delete(imported)
            db.delete(state)
        else:
            state.deleted_at = state.updated_at = now()
        audit(db, actor, "problem.delete", problem_id, problem.title)
    return {"deleted": True}


@router.get("/admin/problems/template")
def problem_import_template(actor=Depends(require_admin)):
    from ..platform_import import problem_template
    return problem_template()


@router.post("/admin/problems/preview")
async def problem_import_preview(request: Request, actor=Depends(require_admin)):
    from ..platform_import import preview_problem_pack
    try:
        return preview_problem_pack((await request.body()).decode("utf-8"))
    except UnicodeDecodeError:
        raise HTTPException(422, "Import JSON must use UTF-8 encoding") from None


@router.post("/admin/problems/import", status_code=201)
async def problem_import(request: Request, actor=Depends(require_admin)):
    from ..platform_import import parse_problem_pack
    try:
        payload, problem = parse_problem_pack((await request.body()).decode("utf-8"))
    except UnicodeDecodeError:
        raise HTTPException(422, "Import JSON must use UTF-8 encoding") from None
    try:
        with request.app.state.platform.sessions.begin() as db:
            if problem.id in request.app.state.store or db.get(ImportedProblem, problem.id):
                state = db.get(ProblemState, problem.id)
                if state and state.deleted_at is not None:
                    raise HTTPException(409, "This problem ID belonged to a deleted built-in problem. Use a new ID.")
                raise HTTPException(409, "This problem ID already exists. Use a new ID for a new version.")
            db.add(ImportedProblem(id=problem.id, payload=payload))
            audit(db, actor, "problem.import", problem.id)
        return summary(problem)
    except IntegrityError:
        raise HTTPException(409, "This problem ID already exists") from None


@router.get("/admin/problems/{problem_id}")
def admin_problem_detail(request: Request, problem_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return problem_detail(get_bank_problem(request, db, problem_id))


JOIN_LOCK_NAMESPACE = 7301  # first key of pg_advisory_xact_lock(namespace, hashtext(assessment id))


def lock_joins(db, assessment_id: str) -> None:
    """Serialise joins to one assessment until the transaction ends.

    PostgreSQL only: SQLite's BEGIN IMMEDIATE already serialises every writer. Joins
    must not overlap each other (balanced set allocation, pre-approvals consumed once),
    but they need not wait for the assessment's candidates, whose heartbeats, answers
    and saves hold the assessment row FOR SHARE.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:namespace, hashtext(:id))"),
                   {"namespace": JOIN_LOCK_NAMESPACE, "id": assessment_id})


def join_lock(db, join_code: str) -> Assessment | None:
    """The assessment for ``join_code``, locked for a join.

    The row is only share-locked, so candidates' requests run on while joins queue on
    the advisory lock; publishing, closing, editing or deleting the assessment (FOR
    UPDATE) still waits for joins in progress, as before.
    """
    assessment_id = db.scalar(select(Assessment.id).where(Assessment.join_code == join_code))
    if not assessment_id:
        return None
    lock_joins(db, assessment_id)
    a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update(read=True))
    # The code may have changed while this join waited (as FOR UPDATE's re-check did).
    return a if a and a.join_code == join_code else None


class _NotInvited(Exception):
    """Raised inside the join transaction; answered after it, once the miss is counted."""


def email_refusal(status: int, message: str) -> HTTPException:
    """A refusal shown beside the sign-in form's email field (same shape as a validation error)."""
    return HTTPException(status, [{"type": "email", "loc": ["body", "email"], "msg": message}])


NOT_INVITED = ("This email address isn't on the invitation list for this assessment. Use the email address "
               "your invitation was sent to, or contact your placement coordinator.")


@router.post("/candidate/join")
def candidate_join(request: Request, response: Response, body: Join):
    throttle(request, "candidate_join", 1200, 60)
    throttle(request, "join_credential_" + hashlib.sha256(f"{body.join_code.upper()}:{body.roll_number.upper()}".encode()).hexdigest(), 12, 300)
    database = request.app.state.platform
    pin_hash = hash_password(body.pin)  # keep CPU work outside the allocation lock
    email = normal_email(body.email)  # exactly as invitation lists store it
    try:
        return _join(request, response, body, database, pin_hash, email)
    except _NotInvited:
        # Count misses per code and client IP, so a script cannot probe the list one email at a
        # time. Generous: a whole lab often shares one public IP, and typos cluster at the start.
        throttle(request, "invite_miss_" + body.join_code.upper(), 300, 600)
        raise email_refusal(403, NOT_INVITED) from None


def _join(request: Request, response: Response, body: Join, database, pin_hash: str, email: str):
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        a = join_lock(db, body.join_code.upper())
        if not a:
            raise HTTPException(404, "This assessment code was not found")
        require_safe_exam_browser(request, (a.proctoring or {}).get("seb_config_key") or "")
        invite_only = (a.access or "open") == "invite_only"
        roll = body.roll_number.upper().strip()
        c = db.scalar(select(Candidate).where(Candidate.assessment_id == a.id, Candidate.roll_number == roll))
        if c:
            if body.pin and not verify_password(body.pin, c.pin_hash):
                raise HTTPException(401, "This roll number is already registered. Contact your assessment coordinator to resume.")
            if invite_only and c.email and normal_email(c.email) != email:
                raise email_refusal(403, "This roll number joined with a different email address. Use the email address "
                                         "your invitation was sent to.")
            # Attempts that began before contact details were collected pick them up when the
            # candidate signs in again. Details already on file are never overwritten here.
            if not c.phone:
                c.phone = body.phone
            if not c.email:
                c.email = body.email
        else:
            if a.status != "published":
                raise HTTPException(409, "This assessment is not accepting candidates")
            invitation = db.scalar(select(Invitation).where(Invitation.assessment_id == a.id, Invitation.email == email))
            if invite_only:
                if invitation is None:
                    raise _NotInvited()
                if invitation.candidate_id:
                    raise email_refusal(409, "This email address has already joined this assessment with another roll number. "
                                             "Sign in with that roll number to continue, or contact your placement coordinator.")
            timestamp = now()
            if lifecycle.not_open_yet(a, timestamp):
                raise HTTPException(409, lifecycle.opens_message(a))
            if a.ends_at and timestamp >= a.ends_at:
                raise HTTPException(409, "This assessment has closed")
            counts = dict(db.execute(select(Candidate.set_name, func.count()).where(Candidate.assessment_id == a.id).group_by(Candidate.set_name)).all())
            minimum = min(counts.get(s["name"], 0) for s in a.sets)
            options = [s["name"] for s in a.sets if counts.get(s["name"], 0) == minimum]
            if lifecycle.uses_rounds(a):
                # Joining allocates the set; the timers start from the ready page.
                c = Candidate(assessment_id=a.id, roll_number=roll, name=body.name, course=body.course, phone=body.phone, email=body.email,
                              pin_hash=pin_hash, set_name=secrets.choice(options), started_at=timestamp, joined_at=timestamp,
                              deadline=lifecycle.placeholder_deadline(a, timestamp), attempt_state=lifecycle.new_state(a),
                              join_ip=client_ip(request))
            else:
                deadline = min(timestamp + a.duration_minutes * 60, a.ends_at or float("inf"))
                c = Candidate(assessment_id=a.id, roll_number=roll, name=body.name, course=body.course, phone=body.phone, email=body.email,
                              pin_hash=pin_hash, set_name=secrets.choice(options), started_at=timestamp, deadline=deadline, joined_at=timestamp,
                              join_ip=client_ip(request))
            db.add(c)
            db.flush()
            if invitation is not None and not invitation.candidate_id:
                # Shown as "Joined" on the list; with invite-only access it also uses up this email.
                invitation.candidate_id, invitation.joined_at = c.id, timestamp
            allowance = db.scalar(select(CameraExemption).where(CameraExemption.assessment_id == a.id, CameraExemption.roll_number == roll))
            if allowance and c.attempt_state is not None:
                # Allowed in advance to start without a camera (a lab row without webcams).
                c.attempt_state = {**c.attempt_state, "camera_exempt": {"at": timestamp, "by": allowance.created_by, "reason": allowance.reason}}
                lifecycle.record_event(db, c.id, "camera_exempted", f"Allowed to continue without a camera (roll number allowed before joining): "
                                                                     f"{allowance.reason}", severity="info")
            if allowance:
                db.delete(allowance)
        policy = lifecycle.proctoring_policy(a)
        if policy["single_session"]:
            others = db.scalar(select(func.count()).select_from(LoginSession).where(LoginSession.role == "candidate", LoginSession.subject_id == c.id,
                                                                                LoginSession.expires_at > now()))
            if others and candidate_status(c, a) in {"in_progress", "ready"}:
                lifecycle.record_event(db, c.id, "new_device_login",
                                       f"Signed in again from {client_ip(request) or 'unknown'}; the previous session was ended",
                                       severity="medium")
        payload = attempt_dict(request, db, c, a)
        candidate_id = c.id
        credential_hash = c.pin_hash
    set_session(request, response, "candidate", candidate_id, credential_hash=credential_hash, exclusive=policy["single_session"])
    return payload


@router.get("/candidate/attempt")
def attempt(request: Request, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions() as db:
        c, a = candidate_context(db, candidate_id)
        return attempt_dict(request, db, c, a)


def require_coding_visible(candidate, assessment):
    if not coding_enabled(assessment):
        raise HTTPException(404, "This assessment has no coding round")
    if not coding_started(candidate, assessment):
        raise HTTPException(409, "The coding round has not started yet.")


@router.get("/candidate/problems/{problem_id}")
def candidate_problem(request: Request, problem_id: str, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions() as db:
        c, a = candidate_context(db, candidate_id)
        require_coding_visible(c, a)
        entry = ensure_problem(a, c, problem_id)
        return {**a.snapshots[problem_id]["detail"], "points": entry["points"]}


@router.get("/candidate/problems/{problem_id}/draft")
def draft_get(request: Request, problem_id: str, language: Literal["c", "cpp", "java", "python", "written"] = "python", candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions() as db:
        c, a = candidate_context(db, candidate_id)
        require_coding_visible(c, a)
        ensure_problem(a, c, problem_id)
        if language == "written" and not a.allow_written:
            raise HTTPException(422, "Written responses are not enabled for this assessment")
        row = db.scalar(select(Draft).where(Draft.candidate_id == c.id, Draft.problem_id == problem_id, Draft.language == language))
        return draft_dict(row) if row else {"problem_id": problem_id, "language": language, "code": None, "revision": 0, "updated_at": None}


@router.put("/candidate/problems/{problem_id}/draft")
def draft_save(request: Request, problem_id: str, body: DraftBody, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = candidate_context(db, candidate_id, lock=True)
        enforce(request, db, c, a)
        require_round(c, a, "coding")
        ensure_problem(a, c, problem_id)
        if body.language == "written" and (not a.allow_written or len(body.code) > 20000):
            raise HTTPException(422, "Written responses must be enabled and contain at most 20,000 characters")
        if body.language != "written" and body.language not in a.snapshots[problem_id]["languages"]:
            raise HTTPException(422, "This language is not available for this problem")
        row = db.scalar(select(Draft).where(Draft.candidate_id == c.id, Draft.problem_id == problem_id, Draft.language == body.language).with_for_update())
        revision = row.revision if row else 0
        if body.revision is not None and body.revision != revision:
            raise HTTPException(409, "This draft changed in another tab. Reload to avoid overwriting your work.")
        if row:
            row.code, row.updated_at, row.revision = body.code, now(), revision + 1
        else:
            row = Draft(candidate_id=c.id, problem_id=problem_id, language=body.language, code=body.code)
            db.add(row)
            db.flush()
        return draft_dict(row)


@router.post("/candidate/submissions", status_code=202)
def candidate_submit(request: Request, body: SubmitBody, candidate_id=Depends(require_candidate)):
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = candidate_context(db, candidate_id, lock=True)
        existing = db.scalar(select(Submission).where(Submission.candidate_id == c.id, Submission.idempotency_key == body.idempotency_key))
        if existing:
            if existing.kind != "code" or any(getattr(existing, k) != getattr(body, k) for k in ("problem_id", "language", "code", "mode")):
                raise HTTPException(409, "This request ID was already used for different code")
            return submission_dict(existing)
        enforce(request, db, c, a)
        if candidate_status(c, a) != "in_progress":
            raise HTTPException(409, "The deadline has passed or this attempt has finished")
        require_round(c, a, "coding")
        ensure_problem(a, c, body.problem_id)
        if body.language not in a.snapshots[body.problem_id]["languages"]:
            raise HTTPException(422, "This language is not available for this problem")
        pending = db.scalar(select(func.count()).select_from(Submission).where(Submission.candidate_id == c.id, Submission.status.in_(["queued", "running"])))
        if pending >= 2:
            raise HTTPException(429, "Please wait for your pending code evaluations to finish", headers={"Retry-After": "3"})
        queued = db.scalar(select(func.count()).select_from(Submission).where(Submission.kind == "code", Submission.status.in_(["queued", "running"])))
        if queued >= 10000:
            raise HTTPException(503, "The evaluation queue is at capacity. Please retry shortly.", headers={"Retry-After": "10"})
        recent = db.scalar(select(func.count()).select_from(Submission).where(Submission.candidate_id == c.id, Submission.created_at > now() - 60))
        if recent >= 20:
            raise HTTPException(429, "Too many evaluations. Please wait a moment.", headers={"Retry-After": "10"})
        # Replaced submissions are deleted, so rows alone no longer show the rate.
        lifecycle.limit_candidate(c.id, "submissions", 20)
        row = Submission(candidate_id=c.id, assessment_id=a.id, kind="code", **body.model_dump())
        db.add(row)
        db.flush()
        if body.mode == "submit":
            select_response(db, c, row)
        else:
            keep_latest_run(db, c, row)
        return submission_dict(row, selected=body.mode == "submit")


@router.post("/candidate/written-submissions", status_code=202)
def candidate_written_submit(request: Request, body: WrittenSubmitBody, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = candidate_context(db, candidate_id, lock=True)
        existing = db.scalar(select(Submission).where(Submission.candidate_id == c.id, Submission.idempotency_key == body.idempotency_key))
        if existing:
            if existing.kind != "written" or existing.problem_id != body.problem_id or existing.code != body.text:
                raise HTTPException(409, "This request ID was already used for a different response")
            return submission_dict(existing, mask_written=candidate_status(c, a) in {"in_progress", "ready"})
        enforce(request, db, c, a)
        if candidate_status(c, a) != "in_progress":
            raise HTTPException(409, "The deadline has passed or this attempt has finished")
        if not a.allow_written:
            raise HTTPException(422, "Written responses are not enabled for this assessment")
        require_round(c, a, "coding")
        ensure_problem(a, c, body.problem_id)
        recent = db.scalar(select(func.count()).select_from(Submission).where(Submission.candidate_id == c.id, Submission.created_at > now() - 60))
        if recent >= 20:
            raise HTTPException(429, "Too many submissions. Please wait a moment.", headers={"Retry-After": "10"})
        lifecycle.limit_candidate(c.id, "submissions", 20)
        row = Submission(candidate_id=c.id, assessment_id=a.id, problem_id=body.problem_id, language="written", code=body.text,
                         kind="written", mode="submit", idempotency_key=body.idempotency_key, status="awaiting_finish")
        db.add(row)
        db.flush()
        select_response(db, c, row)
        return submission_dict(row, selected=True)


@router.get("/candidate/submissions/{submission_id}")
def candidate_submission(request: Request, submission_id: str, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions() as db:
        row = db.get(Submission, submission_id)
        if not row or row.candidate_id != candidate_id:
            raise HTTPException(404, "Submission was not found")
        c, a = candidate_context(db, candidate_id)
        return submission_dict(row, mask_written=candidate_status(c, a) in {"in_progress", "ready"})


@router.post("/candidate/finalize")
def finalize(request: Request, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = candidate_context(db, candidate_id, lock=True)
        configured = written_configured(request, a.written_policy)
        if c.attempt_state:
            enforce(request, db, c, a)
            if candidate_status(c, a) == "ready":
                raise HTTPException(409, "Start your assessment before finishing it.")
            lifecycle.finalize(db, c, a, "submitted", configured)
        elif not c.finalized_at:
            c.finalized_at = now()
            c.finish_reason = "submitted" if c.finalized_at < c.deadline and a.status == "published" else "expired" if c.finalized_at >= c.deadline else "closed"
        activate_written(db, c, a, configured)
        db.flush()
        return attempt_dict(request, db, c, a)


@router.post("/candidate/events", status_code=201)
def record_event(request: Request, body: EventBody, candidate_id=Depends(require_candidate)):
    with request.app.state.platform.sessions.begin() as db:
        c, a = candidate_context(db, candidate_id, lock=True)
        if candidate_status(c, a) != "in_progress":
            return {"ok": True}
        count = db.scalar(select(func.count()).select_from(IntegrityEvent).where(IntegrityEvent.candidate_id == candidate_id))
        if count < 500:
            db.add(IntegrityEvent(candidate_id=candidate_id, kind=body.kind, detail=body.detail))
        return {"ok": True}


@router.get("/admin/candidates")
def candidates(request: Request, assessment_id: str | None = None, sort: Literal["recent", "score_desc", "score_asc"] = "recent",
               response_type: Literal["all", "code", "written", "mixed", "none"] = "all",
               grading_state: Literal["all", "pending", "complete", "needs_attention"] = "all", min_score: float | None = None,
               max_score: float | None = None, search: str = "", status: str = "", actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        q = select(Candidate).order_by(Candidate.started_at.desc())
        if assessment_id:
            q = q.where(Candidate.assessment_id == assessment_id)
        rows = db.scalars(q).all()
        by_id = {a.id: a for a in db.scalars(select(Assessment).where(Assessment.id.in_({c.assessment_id for c in rows})))}
        return filter_reports(batch_reports(db, rows, by_id), sort, response_type, grading_state, min_score, max_score, search, status)


def filter_reports(rows, sort, response_type, grading_state, min_score, max_score, search="", status=""):
    if any(value is not None and not math.isfinite(value) for value in (min_score, max_score)):
        raise HTTPException(422, "Score filters must be finite numbers")
    if min_score is not None and max_score is not None and min_score > max_score:
        raise HTTPException(422, "Minimum score cannot exceed maximum score")
    search = search.strip().casefold()
    rows = [r for r in rows if (response_type == "all" or r["answer_mode"] == response_type or response_type in {"code", "written"} and r["answer_mode"] == "mixed")
            and (grading_state == "all" or r["grade_status"] == grading_state)
            and (min_score is None or r["score"] >= min_score) and (max_score is None or r["score"] <= max_score)
            and (not search or search in f'{r["name"]} {r["roll_number"]} {r["course"]} {r["email"]} {r["phone"]}'.casefold())
            and (not status or status == "all" or r["status"] == status)]
    if sort == "score_desc":
        rows.sort(key=lambda r: (-r["percentage"], -r["score"], r["roll_number"], r["id"]))
    elif sort == "score_asc":
        rows.sort(key=lambda r: (r["percentage"], r["score"], r["roll_number"], r["id"]))
    else:
        rows.sort(key=lambda r: (-r["started_at"], r["id"]))
    return rows


def solution_state(row) -> str:
    """Where a problem's counted submission stands, for the administrator's report."""
    if row is None:
        return "none"
    result = row.result or {}
    if row.status in {"awaiting_finish", "queued", "running"}:
        return "pending"
    if row.status in {"failed", "blocked_config"} or (row.kind == "code" and result.get("verdict") == "INTERNAL_ERROR"):
        return "failed"
    if row.status == "completed":
        return "review" if row.kind == "written" and not result.get("manual_review") else "scored"
    return row.status


def _same_text(first, second) -> bool:
    """Equal apart from line endings and surrounding blank space."""
    return (first or "").replace("\r\n", "\n").strip() == (second or "").replace("\r\n", "\n").strip()


def saved_work(assessment, problem_id, drafts, last_run, *, code_submitted, written_submitted):
    """What a candidate saved for one problem but never submitted, for administrators to read. It is
    never marked, and each kind appears only when that kind has no submitted answer.

    ``code``: the saved code of each language (newest first), each with ``run``, how it relates to the
    problem's last run: ``not_run`` (the problem was never run), ``ran`` (this exact code), ``edited``
    (changed after that run), ``differs`` (saved before it, different) or ``other_language``. Only a
    problem's latest run is kept, so earlier runs can't be told apart. ``last_run``: that run, with
    ``matches_saved`` when its code is one of the saved ones (then it is shown once). ``written``: the
    saved written approach. ``starter`` marks code that is still the problem's starter code. Blank drafts
    are left out; None when nothing is left."""
    starters = (((assessment.snapshots or {}).get(problem_id) or {}).get("detail") or {}).get("starter_code") or {}
    code, run, written = [], None, None
    if not code_submitted:
        if last_run is not None:
            result = last_run.result or {}
            run = {"language": last_run.language, "code": last_run.code or "", "ran_at": last_run.created_at,
                   "status": last_run.status, "verdict": result.get("verdict"), "passed": result.get("passed"),
                   "total": result.get("total"), "starter": _same_text(last_run.code, starters.get(last_run.language)),
                   "matches_saved": False}
        for draft in sorted(drafts, key=lambda d: d.updated_at or 0, reverse=True):
            if draft.problem_id != problem_id or draft.language == "written" or not (draft.code or "").strip():
                continue
            if run is None:
                relation = "not_run"
            elif run["language"] != draft.language:
                relation = "other_language"
            elif _same_text(run["code"], draft.code):
                relation, run["matches_saved"] = "ran", True
            else:
                relation = "edited" if (draft.updated_at or 0) >= (run["ran_at"] or 0) else "differs"
            code.append({"language": draft.language, "code": draft.code, "saved_at": draft.updated_at,
                         "starter": _same_text(draft.code, starters.get(draft.language)), "run": relation})
    if not written_submitted and assessment.allow_written:
        draft = next((d for d in drafts if d.problem_id == problem_id and d.language == "written" and (d.code or "").strip()), None)
        if draft is not None:
            written = {"text": draft.code, "saved_at": draft.updated_at}
    if not (code or run or written):
        return None
    return {"code": code, "last_run": run, "written": written}


def latest_solutions(db, candidate, assessment, report, rows, drafts):
    """One entry per assigned problem with its latest code and its latest written approach (``code``
    and ``written``, both evaluated). The problem's ``score`` is the higher of the two; ``submission``
    and ``state`` describe its latest answer of either kind, as before."""
    by_id = {row.id: row for row in rows}

    def fetch(submission_id):
        return (by_id.get(submission_id) or db.get(Submission, submission_id)) if submission_id else None

    worked = {}
    for draft in drafts:
        worked.setdefault(draft.problem_id, set()).add(draft.language)
    solutions = []
    for entry in coding_entries(assessment, candidate):
        pid = entry["problem_id"]
        mode = report["answer_modes"].get(pid) or {}
        chosen = mode.get("submission_id")
        if chosen:
            row = fetch(chosen)
            code_row = fetch((mode.get("code") or {}).get("submission_id"))
            written_row = fetch((mode.get("written") or {}).get("submission_id"))
        else:  # attempts that predate response choices: the latest submitted code
            row = next((r for r in rows if r.problem_id == pid and r.mode == "submit" and r.kind == "code"), None)
            code_row, written_row = row, None
        score = bounded_score(report["problem_scores"].get(pid)) if row else 0
        # Rows are newest first, so this is the problem's last run (only the latest is kept).
        last_run = next((r for r in rows if r.problem_id == pid and r.mode == "run" and r.kind == "code"), None)
        saved = saved_work(assessment, pid, drafts, last_run,
                           code_submitted=code_row is not None or (row is not None and row.kind == "code"),
                           written_submitted=written_row is not None or (row is not None and row.kind == "written"))

        def part(answer, marks):
            if answer is None:
                return None
            marks = bounded_score(marks)
            return {"submission": submission_dict(answer, include_code=True, selected=True), "state": solution_state(answer),
                    "score": marks, "earned": round(entry["points"] * marks / 100, 2)}

        solutions.append({"problem_id": pid, "points": entry["points"], "state": solution_state(row), "score": score,
                          "earned": round(entry["points"] * score / 100, 2),
                          "submission": submission_dict(row, include_code=True, selected=True) if row else None,
                          "code": part(code_row, report["code_problem_scores"].get(pid)),
                          "written": part(written_row, report["written_problem_scores"].get(pid)),
                          "draft_languages": sorted(worked.get(pid, ())), "saved_work": saved})
    return solutions


@router.get("/admin/candidates/{candidate_id}")
def candidate_report(request: Request, candidate_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        c, a = candidate_context(db, candidate_id)
        report = report_dict(db, c, a)
        from .aptitude import candidate_review
        rows = db.scalars(select(Submission).where(Submission.candidate_id == c.id).order_by(Submission.created_at.desc()).limit(500)).all()
        drafts = db.scalars(select(Draft).where(Draft.candidate_id == c.id)).all()
        from .proctoring import ip_history
        return {"candidate": report, "assessment": assessment_dict(db, a), "flow": lifecycle.state_view(c, a),
                "aptitude": candidate_review(db, c, a), "ip_addresses": ip_history(c, db.get(Presence, c.id)),
                "problems": [{**a.snapshots.get(entry["problem_id"], {}).get("detail", {"id": entry["problem_id"], "title": entry["problem_id"]}),
                              "points": entry["points"], "written_guidance": entry.get("written_guidance", "")} for entry in coding_entries(a, c)],
                "submissions": [submission_dict(row, include_code=True, selected=is_counted(report["answer_modes"].get(row.problem_id), row.id)) for row in rows],
                "solutions": latest_solutions(db, c, a, report, rows, drafts),
                "drafts": [draft_dict(d) for d in drafts],
                "events": [{"id": e.id, "kind": e.kind, "detail": e.detail, "severity": e.severity, "round": e.round, "created_at": e.created_at}
                           for e in db.scalars(select(IntegrityEvent).where(IntegrityEvent.candidate_id == c.id).order_by(IntegrityEvent.created_at))]}


def csv_safe(value):
    """Spreadsheet formula injection protection for user-controlled text."""
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else value


DETAILED_FIELDS = ["roll_number", "name", "course", "phone", "email", "assessment_title", "set_name", "status", "finish_reason", "score",
                   "max_score", "percentage", "aptitude_score", "aptitude_max", "aptitude_correct", "aptitude_wrong", "aptitude_answered",
                   "aptitude_questions", "coding_score", "coding_max", "code_score", "written_score", "answer_mode", "grade_status",
                   "score_provisional", "code_pending", "code_failed", "written_pending", "written_failed", "written_review_pending",
                   "violations", "high_severity_events", "integrity_events", "review_decision", "review_note",
                   # Appended (earlier columns keep their places): timing and addresses, see download_extras.
                   "aptitude_avg_seconds", "technical_avg_seconds", "aptitude_away_seconds", "aptitude_flagged_questions",
                   "coding_minutes", "ip_addresses"]
# The results download: (header, key) in order. Marks columns get "(out of N)" when every row has the same maximum.
RESULT_COLUMNS = [("Name", "name"), ("Roll number", "roll_number"), ("Email", "email"), ("Aptitude marks", "aptitude"),
                  ("Technical aptitude marks", "technical"), ("Aptitude + technical total", "aptitude_total"),
                  ("Coding marks", "coding"), ("Written approach marks", "written"), ("Total marks", "total"),
                  ("Avg seconds per aptitude question", "aptitude_seconds"), ("Avg seconds per technical question", "technical_seconds"),
                  ("Coding time (minutes)", "coding_minutes"), ("IP address", "ip")]


def marks_text(value: float) -> str:
    """20 rather than 20.0; at most two decimals."""
    value = round(float(value), 2)
    return str(int(value)) if value == int(value) else f"{value:.2f}".rstrip("0")


def ip_text(ips: list[str]) -> str:
    shown = " → ".join(ips[:5])
    return shown + (f" (+{len(ips) - 5} more)" if len(ips) > 5 else "")


def download_extras(db, candidates: list[Candidate], assessments: dict[str, Assessment], snapshots: dict[str, dict]) -> dict[str, dict]:
    """Per candidate, the time and address columns of both downloads. Blank (None) where there
    is nothing to show: no such round, never started, or an attempt from before time was recorded."""
    from .aptitude import time_summaries
    from .proctoring import ip_history
    timestamp = now()
    times = time_summaries(db, candidates, assessments, snapshots)
    presence: dict[str, Presence] = {}
    ids = [c.id for c in candidates]
    for start in range(0, len(ids), 500):
        for row in db.scalars(select(Presence).where(Presence.candidate_id.in_(ids[start:start + 500]))):
            presence[row.candidate_id] = row
    extras = {}
    for c in candidates:
        a = assessments[c.assessment_id]
        coding = lifecycle.time_used(c, a, "coding", timestamp) if coding_enabled(a) else None
        extras[c.id] = {"aptitude_avg_seconds": None, "technical_avg_seconds": None, "aptitude_away_seconds": None,
                        "aptitude_flagged_questions": None, **times.get(c.id, {}),
                        "coding_minutes": round(coding / 60, 1) if coding is not None else None,
                        "ip_addresses": ip_text(ip_history(c, presence.get(c.id)))}
    return extras


def result_row(report: dict, assessment: Assessment, snapshots: dict[str, dict], extra: dict | None = None) -> dict:
    """One student's marks: {key: (marks, most possible)}, or None for a round the assessment doesn't
    have; then the time and address columns as text (None leaves the cell blank)."""
    from .aptitude import split_technical
    split = split_technical(assessment, report["set_name"], {"score": report["aptitude_score"], "sections": report["aptitude_sections"]},
                            snapshots)
    coding = coding_enabled(assessment)
    # Marks earned by code and by written approaches; a problem counts the higher of the two in the total.
    row = {"name": report["name"], "roll_number": report["roll_number"], "email": report["email"],
           "aptitude": (split["aptitude"], split["aptitude_max"]) if split else None,
           "technical": (split["technical"], split["technical_max"]) if split else None,
           "aptitude_total": (split["total"], split["total_max"]) if split else None,
           "coding": (report["code_score"], report["coding_max"]) if coding else None,
           "written": (report["written_score"], report["coding_max"]) if coding and assessment.allow_written else None}
    row["total"] = (round((split["total"] if split else 0) + (report["coding_score"] if coding else 0), 2),
                    round((split["total_max"] if split else 0) + (report["coding_max"] if coding else 0), 2))
    extra = extra or {}
    number = lambda value: None if value is None else marks_text(value)  # noqa: E731
    row.update(aptitude_seconds=number(extra.get("aptitude_avg_seconds")), technical_seconds=number(extra.get("technical_avg_seconds")),
               coding_minutes=number(extra.get("coding_minutes")), ip=extra.get("ip_addresses") or None)
    return row


def write_results(writer, reports: list[dict], assessments: dict[str, Assessment], snapshots: dict[str, dict], extras: dict[str, dict]):
    rows = [result_row(r, assessments[r["assessment_id"]], snapshots[r["assessment_id"]], extras.get(r["id"])) for r in reports]
    header = []
    for label, key in RESULT_COLUMNS:
        maxima = {cell[1] for row in rows if isinstance(cell := row[key], tuple)}
        # "(out of 0)" says nothing useful (e.g. a set with no technical questions): leave the label plain.
        header.append(f"{label} (out of {marks_text(maxima.pop())})" if len(maxima) == 1 and max(maxima) > 0 else label)
    writer.writerow(header)
    for row in rows:
        cells = []
        for _, key in RESULT_COLUMNS:
            cell = row[key]
            # Blank: the assessment has no such round. Marks: a number. Anything else: the student's own text.
            cells.append("" if cell is None else marks_text(cell[0]) if isinstance(cell, tuple) else csv_safe(cell))
        writer.writerow(cells)


@router.get("/admin/reports.csv")
def csv_report(request: Request, assessment_id: str | None = None, sort: Literal["recent", "score_desc", "score_asc"] = "recent",
               response_type: Literal["all", "code", "written", "mixed", "none"] = "all",
               grading_state: Literal["all", "pending", "complete", "needs_attention"] = "all", min_score: float | None = None,
               max_score: float | None = None, search: str = "", status: str = "",
               layout: Literal["detailed", "results"] = "detailed", actor=Depends(require_admin)):
    """``layout=results``: the plain sheet (name, roll number, email and marks per part).
    The default, ``detailed``, has every field of the report."""
    with request.app.state.platform.sessions() as db:
        q = select(Candidate).order_by(Candidate.started_at)
        if assessment_id:
            q = q.where(Candidate.assessment_id == assessment_id)
        buffer = io.StringIO(newline="")
        rows = db.scalars(q).all()
        by_id = {a.id: a for a in db.scalars(select(Assessment).where(Assessment.id.in_({c.assessment_id for c in rows})))}
        reports = filter_reports(batch_reports(db, rows, by_id), sort, response_type, grading_state, min_score, max_score, search, status)
        from .aptitude import snapshot_map
        snapshots = {a_id: snapshot_map(db, a_id) for a_id in {r["assessment_id"] for r in reports}}
        shown = {r["id"] for r in reports}
        extras = download_extras(db, [c for c in rows if c.id in shown], by_id, snapshots)
        if layout == "results":
            write_results(csv.writer(buffer), reports, by_id, snapshots, extras)
        else:
            writer = csv.DictWriter(buffer, fieldnames=DETAILED_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for row in reports:
                writer.writerow({k: csv_safe(v) for k, v in {**row, **extras.get(row["id"], {})}.items()})
    name = "walkwel-assessment-results.csv" if layout == "results" else "walkwel-assessment-results-detailed.csv"
    return StreamingResponse(iter(["\ufeff" + buffer.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})


@router.get("/admin/reports.pdf")
def pdf_report(request: Request, assessment_id: str | None = None, sort: Literal["recent", "score_desc", "score_asc"] = "recent",
               response_type: Literal["all", "code", "written", "mixed", "none"] = "all",
               grading_state: Literal["all", "pending", "complete", "needs_attention"] = "all", min_score: float | None = None,
               max_score: float | None = None, search: str = "", status: str = "", actor=Depends(require_admin)):
    """The invigilation PDF of one assessment: every candidate's code and written approach with
    contact details and marks, filtered and sorted as on Reports & insights (invigilation_pdf.py)."""
    from .invigilation_pdf import PdfBusy, build_pdf, collect, describe_filters, file_name, one_at_a_time
    if not assessment_id:
        raise HTTPException(422, "Choose an assessment first")
    try:
        with one_at_a_time():
            with request.app.state.platform.sessions() as db:
                a = db.get(Assessment, assessment_id)
                if a is None:
                    raise HTTPException(404, "Assessment was not found")
                rows = db.scalars(select(Candidate).where(Candidate.assessment_id == a.id).order_by(Candidate.started_at)).all()
                everyone = batch_reports(db, rows, {a.id: a})
                shown = filter_reports(everyone, sort, response_type, grading_state, min_score, max_score, search, status)
                data = collect(db, a, shown, everyone, {c.id: c for c in rows})
            # Laid out after the session closes: no database connection is held while the PDF is built.
            data["filters"] = describe_filters(sort=sort, response_type=response_type, grading_state=grading_state,
                                               min_score=min_score, max_score=max_score, search=search, status=status)
            timestamp = now()
            pdf = build_pdf(data, timestamp)
    except PdfBusy:
        raise HTTPException(429, "A PDF is already being prepared. Try again in a minute.") from None
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{file_name(data["title"], timestamp)}"',
                             "Cache-Control": "no-store"})


@router.post("/admin/candidates/{candidate_id}/reset-pin")
def reset_candidate_pin(request: Request, candidate_id: str, body: ResetPinBody, actor=Depends(require_admin)):
    encoded = hash_password(body.pin)
    with request.app.state.platform.sessions.begin() as db:
        c, _ = candidate_context(db, candidate_id, lock=True)
        c.pin_hash = encoded
        db.execute(delete(LoginSession).where(LoginSession.role == "candidate", LoginSession.subject_id == c.id))
        audit(db, actor, "candidate.reset_pin", c.id)
    return {"ok": True}


@router.post("/admin/candidates/{candidate_id}/extend")
def extend_candidate_time(request: Request, candidate_id: str, body: ExtendBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = candidate_context(db, candidate_id, lock=True)
        if a.status != "published":
            raise HTTPException(409, "Time can only be extended while the assessment is published")
        if c.attempt_state:
            enforce(request, db, c, a)
            try:
                if c.finalized_at:
                    # A finished multi-round attempt resumes from the ready page.
                    lifecycle.reopen(c, a, body.minutes * 60)
                    action = "candidate.reopen"
                elif candidate_status(c, a) == "ready":
                    raise HTTPException(409, "This candidate has not started yet; their full time is still available")
                else:
                    lifecycle.extend(c, a, body.minutes * 60)
                    action = "candidate.extend"
            except lifecycle.TransitionError as exc:
                raise HTTPException(409, str(exc)) from None
            presence = db.get(Presence, c.id)
            if presence:
                presence.last_seen = now()
            audit(db, actor, action, c.id, f"{body.minutes} minutes: {body.reason}")
            return report_dict(db, c, a)
        if c.finalized_at and c.finish_reason == "submitted":
            raise HTTPException(409, "A candidate who submitted their final test cannot resume it")
        if c.written_locked_at:
            raise HTTPException(409, "Written grading has started for this finished attempt. It cannot be reopened.")
        new_deadline = max(c.deadline, now()) + body.minutes * 60
        if a.ends_at:
            new_deadline = min(new_deadline, a.ends_at)
        if new_deadline <= max(c.deadline, now()):
            raise HTTPException(409, "The assessment closing time prevents a time extension")
        c.deadline, c.finalized_at, c.finish_reason = new_deadline, None, None
        audit(db, actor, "candidate.extend", c.id, f"{body.minutes} minutes: {body.reason}")
        return report_dict(db, c, a)


@router.put("/admin/candidates/{candidate_id}/review")
def review_candidate(request: Request, candidate_id: str, body: ReviewBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        c, a = candidate_context(db, candidate_id, lock=True)
        c.review_decision, c.review_note = body.decision, body.note
        audit(db, actor, "candidate.review", c.id, body.decision)
        return report_dict(db, c, a)


def selected_written_for_admin(db, submission_id):
    row = db.get(Submission, submission_id)
    if not row:
        raise HTTPException(404, "Submission was not found")
    c, a = candidate_context(db, row.candidate_id, lock=True)
    row = db.scalar(select(Submission).where(Submission.id == submission_id).with_for_update().execution_options(populate_existing=True))
    if row.kind != "written":
        raise HTTPException(422, "This action applies only to written responses")
    choice = db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == c.id, ResponseChoice.problem_id == row.problem_id))
    if not choice or counted_ids(choice)["written"] != row.id:
        raise HTTPException(409, "This response was superseded and is not selected for scoring")
    if candidate_status(c, a) == "in_progress":
        raise HTTPException(409, "Written responses can be graded only after the attempt finishes")
    return row, c, a


def selected_code_for_admin(db, submission_id):
    row = db.get(Submission, submission_id)
    if not row:
        raise HTTPException(404, "Submission was not found")
    c, a = candidate_context(db, row.candidate_id, lock=True)
    row = db.scalar(select(Submission).where(Submission.id == submission_id).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise HTTPException(404, "Submission was not found")
    if row.kind != "code" or row.mode != "submit":
        raise HTTPException(422, "Only submitted code can be evaluated again")
    choice = db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == c.id, ResponseChoice.problem_id == row.problem_id))
    if choice and counted_ids(choice)["code"] != row.id:
        raise HTTPException(409, "A later submission replaced this one")
    return row, c, a


def code_evaluation_failed(row) -> bool:
    return row.status == "failed" or (row.status == "completed" and (row.result or {}).get("verdict") == "INTERNAL_ERROR")


def requeue_code(row):
    row.status, row.error, row.result, row.completed_at, row.attempts = "queued", None, None, None, 0
    row.lease_owner, row.lease_until = None, None


@router.post("/admin/submissions/{submission_id}/retry")
def retry_submission(request: Request, submission_id: str, actor=Depends(require_admin)):
    """Evaluate a failed submission again: failed code (sandbox outage) or written grading."""
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        found = db.get(Submission, submission_id)
        if found is not None and found.kind == "code":
            row, c, a = selected_code_for_admin(db, submission_id)
            if not code_evaluation_failed(row):
                raise HTTPException(409, "Only failed code evaluations can be run again")
            requeue_code(row)
            audit(db, actor, "code.retry", row.id)
            return submission_dict(row, include_code=True, selected=True)
        row, c, a = selected_written_for_admin(db, submission_id)
        if row.status not in {"failed", "blocked_config"} or (row.result or {}).get("manual_review"):
            raise HTTPException(409, "Only failed or blocked written evaluations can be retried")
        if not written_configured(request, a.written_policy):
            raise HTTPException(409, "Configure written grading before retrying this response")
        activate_written(db, c, a, True)
        row.status, row.error, row.completed_at, row.attempts = "queued", None, None, 0
        row.lease_owner, row.lease_until = None, None
        audit(db, actor, "written.retry", row.id)
        return submission_dict(row, include_code=True, selected=True)


@router.get("/admin/written/queue")
def written_queue(request: Request, assessment_id: str | None = None, actor=Depends(require_admin)):
    """Grading health for a round: counts, queue age, pace, any provider pause and
    exact failure reasons."""
    from .database import MaintenanceTask
    from .worker import PROVIDER_STATE, written_grade_delay, written_requests_per_minute
    from .written_grading import grading_config as config
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        scope = [Submission.kind == "written"]
        if assessment_id:
            scope.append(Submission.assessment_id == assessment_id)
        counts = dict(db.execute(select(Submission.status, func.count()).where(*scope).group_by(Submission.status)).all())
        oldest = db.scalar(select(func.min(Submission.created_at)).where(*scope, Submission.status.in_(["queued", "running"])))
        failures = db.execute(select(Submission.id, Submission.problem_id, Submission.status, Submission.diagnostic, Submission.error,
                                     Submission.attempts, Submission.created_at, Candidate.id, Candidate.name, Candidate.roll_number)
                              .join(Candidate, Candidate.id == Submission.candidate_id)
                              .where(*scope, Submission.status.in_(["failed", "blocked_config"]))
                              .order_by(Submission.created_at.desc()).limit(100)).all()
        recent = db.scalar(select(func.count()).select_from(Submission).where(
            *scope, Submission.status == "completed", Submission.completed_at >= timestamp - 600)) or 0
        provider = db.get(MaintenanceTask, PROVIDER_STATE)
    delay = written_grade_delay()
    pending = sum(counts.get(s, 0) for s in ("awaiting_finish", "queued", "running"))
    # Answers still waiting for their candidate to finish are not the workers' to grade yet.
    in_queue = counts.get("queued", 0) + counts.get("running", 0)
    graded_per_minute = recent / 10
    provider_result = (provider.last_result if provider else None) or {}
    pace = provider_result.get("pace")
    paused_until = provider.next_run_at if provider and provider.next_run_at and provider.next_run_at > timestamp else None
    return {"counts": counts, "pending": pending,
            "oldest_pending_seconds": round(timestamp - oldest) if oldest else 0,
            "configured": written_configured(request), "model": config()["model"],
            "concurrency": int(os.getenv("CODZO_WRITTEN_WORKER_CONCURRENCY", "8") or 8),
            "grade_during_test": delay is not None, "grade_delay_seconds": delay,
            # Pace: answers graded over the last ten minutes and, at that pace, the time left.
            "graded_last_10_minutes": recent, "graded_per_minute": round(graded_per_minute, 1),
            "in_queue": in_queue, "eta_minutes": math.ceil(in_queue / graded_per_minute) if graded_per_minute and in_queue else None,
            # The provider asked for a pause (rate limit): every worker waits until then.
            "provider_paused_until": paused_until, "provider_note": provider_result.get("reason") if paused_until else None,
            "rate_limited_total": int(((provider.totals if provider else None) or {}).get("rate_limited", 0)),
            # Parallel calls the workers currently allow themselves (adapts to rate limits).
            "pace": pace if pace and timestamp - float(pace.get("updated_at") or 0) < 90 else None,
            "max_requests_per_minute": written_requests_per_minute() or None,
            "failures": [{"id": sid, "problem_id": pid, "status": status, "diagnostic": diagnostic or error, "attempts": attempts,
                          "created_at": created, "candidate_id": cid, "name": name, "roll_number": roll}
                         for sid, pid, status, diagnostic, error, attempts, created, cid, name, roll in failures]}


@router.post("/admin/assessments/{assessment_id}/written/retry-failed")
def retry_failed_written(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Requeue every failed or blocked selected written answer in one action."""
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if not written_configured(request, a.written_policy):
            raise HTTPException(409, "Configure written grading before retrying these responses")
        ids = db.scalars(select(Submission.id).where(Submission.assessment_id == assessment_id, Submission.kind == "written",
                                                    Submission.status.in_(["failed", "blocked_config"]))
                         .order_by(Submission.candidate_id)).all()
        retried = 0
        for submission_id in ids:
            try:
                row, c, a = selected_written_for_admin(db, submission_id)
            except HTTPException:
                continue  # superseded or still in progress
            if (row.result or {}).get("manual_review"):
                continue
            activate_written(db, c, a, True)
            row.status, row.error, row.completed_at, row.attempts = "queued", None, None, 0
            row.lease_owner, row.lease_until = None, None
            retried += 1
        audit(db, actor, "written.retry_failed", assessment_id, f"{retried} requeued")
    return {"requeued": retried}


@router.get("/admin/code/queue")
def code_queue(request: Request, assessment_id: str | None = None, actor=Depends(require_admin)):
    """Code evaluation health for a round: submissions still evaluating and failures."""
    with request.app.state.platform.sessions() as db:
        scope = [Submission.kind == "code", Submission.mode == "submit"]
        if assessment_id:
            scope.append(Submission.assessment_id == assessment_id)
        counts = dict(db.execute(select(Submission.status, func.count()).where(*scope).group_by(Submission.status)).all())
        oldest = db.scalar(select(func.min(Submission.created_at)).where(*scope, Submission.status.in_(["queued", "running"])))
        failures = db.execute(select(Submission.id, Submission.problem_id, Submission.diagnostic, Submission.error, Submission.attempts,
                                     Submission.created_at, Candidate.id, Candidate.name, Candidate.roll_number)
                              .join(Candidate, Candidate.id == Submission.candidate_id)
                              .where(*scope, Submission.status == "failed")
                              .order_by(Submission.created_at.desc()).limit(100)).all()
    return {"counts": counts, "pending": counts.get("queued", 0) + counts.get("running", 0), "failed": counts.get("failed", 0),
            "oldest_pending_seconds": round(now() - oldest) if oldest else 0,
            "failures": [{"id": sid, "problem_id": pid, "diagnostic": diagnostic or error, "attempts": attempts, "created_at": created,
                          "candidate_id": cid, "name": name, "roll_number": roll}
                         for sid, pid, diagnostic, error, attempts, created, cid, name, roll in failures]}


@router.post("/admin/assessments/{assessment_id}/code/retry-failed")
def retry_failed_code(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Requeue every failed code evaluation of an assessment, e.g. after a sandbox outage."""
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        if not db.get(Assessment, assessment_id):
            raise HTTPException(404, "Assessment was not found")
        failed = or_(Submission.status == "failed",
                     and_(Submission.status == "completed", Submission.result["verdict"].as_string() == "INTERNAL_ERROR"))
        ids = db.scalars(select(Submission.id).where(Submission.assessment_id == assessment_id, Submission.kind == "code",
                                                    Submission.mode == "submit", failed)
                         .order_by(Submission.candidate_id)).all()
        retried = 0
        for submission_id in ids:
            try:
                row, _, _ = selected_code_for_admin(db, submission_id)
            except HTTPException:
                continue  # replaced by a later submission
            requeue_code(row)
            retried += 1
        audit(db, actor, "code.retry_failed", assessment_id, f"{retried} requeued")
    return {"requeued": retried}


@router.put("/admin/submissions/{submission_id}/written-review")
def review_written_submission(request: Request, submission_id: str, body: WrittenReviewBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        row, c, a = selected_written_for_admin(db, submission_id)
        activate_written(db, c, a, written_configured(request, a.written_policy))
        result = dict(row.result or {"kind": "written", "verdict": "WRITTEN_REVIEWED", "score": None,
                                     "summary": "Evaluated by an administrator", "criteria": [], "flags": []})
        review = {"score": body.score, "reason": body.reason, "reviewed_at": now(), "reviewer_id": actor}
        result["manual_reviews"] = [*result.get("manual_reviews", []), review]
        result.update(effective_score=body.score, manual_review=review, review_required=False)
        row.result, row.status, row.error, row.completed_at = result, "completed", None, now()
        row.lease_owner, row.lease_until = None, None
        audit(db, actor, "written.review", row.id, f"{body.score}/100: {body.reason}")
        return submission_dict(row, include_code=True, selected=True)


@router.get("/admin/overview")
def overview(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        assessments = db.scalars(select(Assessment).order_by(Assessment.created_at.desc())).all()
        by_id = {a.id: a for a in assessments}
        all_candidates = db.scalars(select(Candidate).order_by(Candidate.started_at.desc()).limit(10000)).all()
        reports = batch_reports(db, all_candidates, by_id)
        completed = [r for r in reports if r["status"] not in {"in_progress", "ready"}]
        return {"stats": {"assessments": len(assessments), "live_assessments": sum(a.status == "published" for a in assessments),
                          "candidates": len(reports), "in_progress": sum(r["status"] == "in_progress" for r in reports),
                          "not_started": sum(r["status"] == "ready" for r in reports), "completed": len(completed),
                          "average_score": round(sum(r["percentage"] for r in reports) / len(reports), 1) if reports else 0,
                          "queued_jobs": db.scalar(select(func.count()).select_from(Submission).where(Submission.status.in_(["queued", "running"])))},
                "assessments": [assessment_dict(db, a) for a in assessments], "recent_candidates": reports[:8]}


@router.get("/admin/audit")
def audit_log(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return [{k: getattr(row, k) for k in ("id", "actor_id", "action", "subject_id", "detail", "created_at")} for row in db.scalars(select(Audit).order_by(Audit.created_at.desc()).limit(500))]
