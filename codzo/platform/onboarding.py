"""Onboarding as a candidate sees it: open the link, prove who they are, fill in the form,
submit, then the ending page: the company brief, the joining day and questions for HR.

Who gets in: the link holds a random token that belongs to one person. The email and phone
number typed on the page must match that person, then a 6-digit code goes to that email
address, and only the code opens the form. The browser then holds its own cookie,
separate from assessment and administrator sessions and good only for that person.

Guessing is limited per person as well as per address: a code allows five tries and lasts
ten minutes, and too many wrong details or codes lock sign-in for half an hour.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import delete, func, select, text

from . import onboarding_content as content
from . import onboarding_files as files
from . import onboarding_form as forms
from . import onboarding_mail as mails
from .database import (OnboardingEvent, OnboardingFile, OnboardingMessage, OnboardingPerson, OnboardingSession, OutboundEmail, now)
from .invite_csv import normal_email
from .mail import CODE_KIND, CODE_LIFE, _zone, format_time
from .router import StrictModel
from .secret_box import SecretUnreadable, keyed_hash, seal, unseal
from .security import client_ip, throttle

router = APIRouter(prefix="/api/platform/onboarding")

COOKIE = "walkwel_onboarding"
COOKIE_PATH = "/api/platform/onboarding"
SESSION_SECONDS = 12 * 3600
IDLE_SECONDS = 2 * 3600
CODE_TRIES = 5            # wrong tries one code allows
RESEND_SECONDS = 45
HOUR = 3600
CODES_PER_HOUR = 6
WRONG_CODES_PER_HOUR = 15
WRONG_DETAILS_PER_HOUR = 10
LOCK_SECONDS = 30 * 60
MESSAGE_MAX = 2000
MESSAGES_PER_HOUR = 20
EDITABLE = {"invited", "in_progress", "changes"}
FINISHED = {"submitted", "approved"}
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,80}")

NO_LINK = "This link isn't valid. Open the latest link in your onboarding email, exactly as you received it."
ENDED = "For your security you've been signed out. Verify your email again to carry on; everything saved is still there."


def _begin(request: Request, db):
    if request.app.state.platform.is_sqlite:
        db.execute(text("BEGIN IMMEDIATE"))


# ---------------------------------------------------------------- shared with the administrator's API

def new_token() -> tuple[str, str, str]:
    """(token for the link, its hash for looking up, its sealed copy for writing the link again)."""
    token = secrets.token_urlsafe(24)
    return token, token_hash(token), seal(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def phone_key(phone: str) -> str:
    """What two spellings of one number share: its last ten digits (98765 43210 = +91 98765-43210)."""
    return re.sub(r"\D", "", phone or "")[-10:]


def record(db, person: OnboardingPerson, kind: str, detail: str = "", *, actor: str = "", ip: str = "") -> None:
    """Add to the timeline HR sees for this person."""
    db.add(OnboardingEvent(person_id=person.id, kind=kind, detail=detail[:500], actor=actor, ip=ip))


def load_answers(person: OnboardingPerson) -> dict:
    """The saved answers; raises SecretUnreadable when the server's key has changed."""
    if not person.answers:
        return {}
    try:
        value = json.loads(unseal(person.answers))
    except ValueError:
        raise SecretUnreadable from None
    return value if isinstance(value, dict) else {}


def save_answers(person: OnboardingPerson, answers: dict) -> None:
    person.answers = seal(json.dumps(answers, ensure_ascii=False, separators=(",", ":")))
    person.revision = (person.revision or 0) + 1


def person_info(person: OnboardingPerson) -> dict:
    return {"name": person.name, "email": person.email, "phone": person.phone, "course": person.course, "roll_number": person.roll_number}


def person_files(db, person_id: str) -> list[OnboardingFile]:
    return db.scalars(select(OnboardingFile).where(OnboardingFile.person_id == person_id)
                      .order_by(OnboardingFile.created_at, OnboardingFile.id)).all()


def files_by_field(rows) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row.field_id, []).append(files.file_dict(row))
    return grouped


def counts(rows) -> dict[str, int]:
    return {field: len(items) for field, items in files_by_field(rows).items()}


def current_form(db) -> tuple[dict, int]:
    return content.read(db, "form")


def end_sessions(db, person_id: str) -> None:
    db.execute(delete(OnboardingSession).where(OnboardingSession.person_id == person_id))


def link_state(person: OnboardingPerson, timestamp: float) -> str:
    """open, closed (HR switched it off) or expired. A submitted form keeps its ending page past the deadline."""
    if person.closed_at:
        return "closed"
    if person.expires_at <= timestamp and person.status not in FINISHED:
        return "expired"
    return "open"


def messages_view(db, person_id: str, *, authors: bool = False) -> list[dict]:
    """The conversation. ``authors`` names who replied: for administrators only."""
    rows = db.scalars(select(OnboardingMessage).where(OnboardingMessage.person_id == person_id)
                      .order_by(OnboardingMessage.created_at, OnboardingMessage.id)).all()
    return [{"id": m.id, "sender": m.sender, "body": m.body, "created_at": m.created_at, "read": m.read_at is not None}
            | ({"author": m.author} if authors else {}) for m in rows]


# ---------------------------------------------------------------- limits

def _spent(person: OnboardingPerson, name: str, limit: int, timestamp: float) -> bool:
    start, count = (person.limits or {}).get(name) or (0, 0)
    return timestamp - start < HOUR and count >= limit


def _count(person: OnboardingPerson, name: str, timestamp: float) -> int:
    start, count = (person.limits or {}).get(name) or (0, 0)
    if timestamp - start >= HOUR:
        start, count = timestamp, 0
    person.limits = {**(person.limits or {}), name: [start, count + 1]}
    return count + 1


def _refuse_locked(person: OnboardingPerson, timestamp: float):
    if person.locked_until and person.locked_until > timestamp:
        minutes = max(1, round((person.locked_until - timestamp) / 60))
        raise HTTPException(429, f"Too many wrong attempts. For your security, sign-in is paused for {minutes} "
                                 f"{'minute' if minutes == 1 else 'minutes'}.",
                            headers={"Retry-After": str(int(person.locked_until - timestamp) + 1)})


# ---------------------------------------------------------------- bodies

class LinkBody(StrictModel):
    token: str = Field(min_length=1, max_length=200)


class CodeBody(LinkBody):
    email: str = Field(max_length=300)
    phone: str = Field(max_length=60)


class VerifyBody(LinkBody):
    code: str = Field(max_length=20)


class AnswersBody(StrictModel):
    answers: dict[str, Any]
    revision: int = Field(ge=0)
    form_version: int = Field(ge=0)


class QuestionBody(StrictModel):
    body: str = Field(max_length=MESSAGE_MAX * 2)


# ---------------------------------------------------------------- opening the link and signing in

def _find(db, token: str, *, lock: bool = False) -> OnboardingPerson:
    person = None
    if TOKEN.fullmatch(token):
        query = select(OnboardingPerson).where(OnboardingPerson.token_hash == token_hash(token))
        person = db.scalar(query.with_for_update() if lock else query)
    if person is None:
        raise HTTPException(404, NO_LINK)
    return person


def _session_person(request: Request, db) -> str:
    """The person this browser is signed in as, or ""."""
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        return ""
    timestamp = now()
    session = db.get(OnboardingSession, token_hash(token))
    if session is None or session.expires_at <= timestamp or session.seen_at < timestamp - IDLE_SECONDS:
        return ""
    return session.person_id


def _contact(options: dict) -> dict:
    return {"email": options["contact_email"], "phone": options["contact_phone"]}


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2] if len(name) > 3 else name[:1]}{'•' * 5}@{domain}"


@router.post("/open")
def open_link(request: Request, body: LinkBody):
    """What the page shows first. Nothing about the person is given away before they verify."""
    throttle(request, "onboarding-open", 120, 60)
    with request.app.state.platform.sessions() as db:
        options, _ = content.read(db, "options")
        try:
            person = _find(db, body.token)
        except HTTPException:
            return {"state": "invalid", "signed_in": False, "contact": _contact(options), "message": NO_LINK}
        state = link_state(person, now())
        first, person_id = state == "open" and person.opened_at is None, person.id
        answer = {"state": state, "signed_in": state == "open" and _session_person(request, db) == person.id, "contact": _contact(options)}
    if first:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            person = db.get(OnboardingPerson, person_id, with_for_update=True)
            if person is not None and person.opened_at is None:  # two tabs opened at once count as one
                person.opened_at = now()
                record(db, person, "opened", ip=client_ip(request))
    return answer


def _refuse_unusable(person: OnboardingPerson, timestamp: float):
    state = link_state(person, timestamp)
    if state == "closed":
        raise HTTPException(403, "This link has been switched off by the HR team. Contact them if you think that's a mistake.")
    if state == "expired":
        raise HTTPException(403, "This link has expired. Ask the HR team for a new one.")


@router.post("/code")
def request_code(request: Request, body: CodeBody):
    """Check the email and phone number, then email a sign-in code."""
    throttle(request, "onboarding-code", 60, 300)
    ip, timestamp = client_ip(request), now()
    refusal = None
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _find(db, body.token, lock=True)
        _refuse_unusable(person, timestamp)
        _refuse_locked(person, timestamp)
        same_email = hmac.compare_digest(normal_email(body.email).encode(), person.email.encode())
        typed = phone_key(body.phone)
        same_phone = len(typed) >= 7 and hmac.compare_digest(typed.encode(), phone_key(person.phone).encode())
        if not (same_email and same_phone):
            # Never says which of the two is wrong. Saved before refusing, so the limit holds.
            count = _count(person, "details", timestamp)
            record(db, person, "wrong_details", ip=ip)
            if count >= WRONG_DETAILS_PER_HOUR:
                person.locked_until = timestamp + LOCK_SECONDS
                record(db, person, "locked", "Too many wrong emails or phone numbers", ip=ip)
            refusal = HTTPException(403, "This email and phone number don't match our records. Use the email address this invitation was "
                                         "sent to, and the phone number you gave us during your assessment.")
        elif person.code_sent_at and timestamp - person.code_sent_at < RESEND_SECONDS:
            wait = int(RESEND_SECONDS - (timestamp - person.code_sent_at)) + 1
            raise HTTPException(429, f"We've just sent a code. You can ask for another in {wait} seconds.", headers={"Retry-After": str(wait)})
        elif _spent(person, "codes", CODES_PER_HOUR, timestamp):
            raise HTTPException(429, "You've asked for several codes in the last hour. Check your spam folder, then try again in a while.",
                                headers={"Retry-After": "900"})
        elif mails.sending_problem(db):
            raise HTTPException(503, "We can't send emails right now, so your code can't reach you. Please try again a little later, "
                                     "or contact the HR team.")
        else:
            code = f"{secrets.randbelow(1_000_000):06d}"
            person.code_hash = keyed_hash(f"{person.id}:{code}")
            person.code_sent_at, person.code_expires_at, person.code_tries = timestamp, timestamp + CODE_LIFE, 0
            _count(person, "codes", timestamp)
            email, _ = content.read(db, "email")
            mails.queue_code(db, person, code, email, CODE_LIFE // 60)
            record(db, person, "code_sent", ip=ip)
            sent_to = mask_email(person.email)
    if refusal:
        raise refusal
    return {"sent_to": sent_to, "expires_in": CODE_LIFE, "resend_in": RESEND_SECONDS}


@router.post("/code/status")
def code_status(request: Request, body: LinkBody):
    """Whether the latest code's email has gone out yet, for the page waiting on it."""
    throttle(request, "onboarding-code-status", 240, 60)
    with request.app.state.platform.sessions() as db:
        person = _find(db, body.token)
        row = db.scalar(select(OutboundEmail).where(OutboundEmail.onboarding_id == person.id, OutboundEmail.kind == CODE_KIND)
                        .order_by(OutboundEmail.created_at.desc(), OutboundEmail.id).limit(1))
        state = "none" if row is None else {"sent": "sent", "failed": "failed", "cancelled": "failed"}.get(row.status, "sending")
        if state == "sending" and mails.sending_problem(db):
            state = "failed"
        return {"state": state}


@router.post("/verify")
def verify_code(request: Request, response: Response, body: VerifyBody):
    throttle(request, "onboarding-verify", 60, 300)
    ip, timestamp = client_ip(request), now()
    code = re.sub(r"\D", "", body.code)
    refusal = None
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _find(db, body.token, lock=True)
        _refuse_unusable(person, timestamp)
        _refuse_locked(person, timestamp)
        if not person.code_hash or not person.code_expires_at or person.code_expires_at <= timestamp:
            raise HTTPException(410, "This code has expired. Ask for a new one.")
        if person.code_tries >= CODE_TRIES:
            raise HTTPException(410, "Too many wrong tries with this code. Ask for a new one.")
        if len(code) != 6 or not hmac.compare_digest(keyed_hash(f"{person.id}:{code}"), person.code_hash):
            person.code_tries += 1
            left = CODE_TRIES - person.code_tries
            record(db, person, "wrong_code", ip=ip)
            if _count(person, "wrong", timestamp) >= WRONG_CODES_PER_HOUR:
                person.locked_until = timestamp + LOCK_SECONDS
                record(db, person, "locked", "Too many wrong codes", ip=ip)
            refusal = HTTPException(410 if left <= 0 else 422, "That code isn't right, and it can't be tried again. Ask for a new one." if left <= 0 else
                                    f"That code isn't right. You have {left} {'try' if left == 1 else 'tries'} left.")
        else:
            person.code_hash, person.code_expires_at, person.code_tries = "", None, 0
            person.limits, person.locked_until = {**(person.limits or {}), "wrong": [0, 0], "details": [0, 0]}, None
            person.verified_at = person.verified_at or timestamp
            person.last_active_at = timestamp
            token = secrets.token_urlsafe(40)
            db.execute(delete(OnboardingSession).where(OnboardingSession.expires_at < timestamp))
            db.add(OnboardingSession(token_hash=token_hash(token), person_id=person.id, created_at=timestamp, seen_at=timestamp,
                                     expires_at=timestamp + SESSION_SECONDS))
            record(db, person, "verified", ip=ip)
    if refusal:
        raise refusal
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=SESSION_SECONDS, path=COOKIE_PATH,
                        secure=os.getenv("CODZO_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"})
    return {"ok": True}


@router.post("/logout")
def sign_out(request: Request, response: Response):
    token = request.cookies.get(COOKIE, "")
    if token:
        with request.app.state.platform.sessions.begin() as db:
            db.execute(delete(OnboardingSession).where(OnboardingSession.token_hash == token_hash(token)))
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, samesite="strict")
    return {"ok": True}


def require_person(request: Request) -> str:
    """The verified person behind this request (401 once the session has ended)."""
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        person_id = _session_person(request, db)
        person = db.get(OnboardingPerson, person_id) if person_id else None
        if person is None:
            raise HTTPException(401, ENDED)
        _refuse_unusable(person, timestamp)
        session = db.get(OnboardingSession, token_hash(request.cookies[COOKIE]))
        stale = session is not None and timestamp - session.seen_at > 60
    if stale:  # at most one small write a minute keeps the session alive
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            session = db.get(OnboardingSession, token_hash(request.cookies[COOKIE]))
            if session is not None:
                session.seen_at = timestamp
            person = db.get(OnboardingPerson, person_id, with_for_update=True)
            if person is not None:
                person.last_active_at = timestamp
    return person_id


# ---------------------------------------------------------------- the form

def _person(db, person_id: str, *, lock: bool = False) -> OnboardingPerson:
    person = db.get(OnboardingPerson, person_id, with_for_update=lock or None, populate_existing=lock)
    if person is None:
        raise HTTPException(401, ENDED)
    return person


def _editable(person: OnboardingPerson):
    if person.status not in EDITABLE:
        raise HTTPException(409, "You've already submitted this form, so it can't be changed. Ask the HR team if something needs correcting.")


def _unreadable() -> HTTPException:
    return HTTPException(503, "Your saved answers can't be opened right now. Please contact the HR team; nothing has been deleted.")


def _filled(part: dict, person: OnboardingPerson, options: dict) -> dict:
    values = mails.person_values(person.name, person.email, "", None, options)
    return {key: mails.fill(value, values) if isinstance(value, str) else value for key, value in part.items()}


def _day_view(db, person: OnboardingPerson, options: dict) -> dict | None:
    """The joining day as this person sees it; None while HR keeps it switched off."""
    day, _ = content.read(db, "day")
    stops = [stop for stop in day["stops"] if not stop.get("hidden")]
    if not day["show"] or not stops:
        return None
    # The exact moment it starts, so a countdown is right on a phone set to any time zone.
    starts_at = datetime.fromisoformat(f"{day['date']}T{stops[0]['start']}").replace(tzinfo=_zone()).timestamp() if day["date"] else None
    return {**_filled(day, person, options), "stops": stops, "starts_at": starts_at}


@router.get("/me")
def me(request: Request, person_id=Depends(require_person)):
    """Everything the page needs: the form with saved answers, or the ending page once submitted."""
    with request.app.state.platform.sessions() as db:
        person = _person(db, person_id)
        options, _ = content.read(db, "options")
        view = {"person": person_info(person), "first_name": mails.first_name(person.name), "status": person.status,
                "contact": _contact(options), "messages": messages_view(db, person.id), "submitted_at": person.submitted_at}
        if person.status in FINISHED:
            finish, _ = content.read(db, "finish")
            return {**view, "state": "finished", "finish": _filled(finish, person, options), "day": _day_view(db, person, options)}
        form, version = current_form(db)
        try:
            saved = load_answers(person)
        except SecretUnreadable:
            raise _unreadable() from None
        rows = person_files(db, person.id)
        return {**view, "state": "form", "form": forms.visible_form(form), "form_version": version, "revision": person.revision or 0,
                "answers": forms.current_answers(form, saved, person_info(person)), "files": files_by_field(rows),
                "deadline": person.expires_at, "deadline_text": format_time(person.expires_at), "changes_note": person.changes_note,
                "today": forms.today().isoformat()}


@router.put("/answers")
def save_draft(request: Request, body: AnswersBody, person_id=Depends(require_person)):
    """Save as they type. Two tabs or devices can't overwrite each other: the older one is told to reload."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _person(db, person_id, lock=True)
        _editable(person)
        form, version = current_form(db)
        try:
            previous = load_answers(person)
        except SecretUnreadable:
            raise _unreadable() from None
        # Answers to fields HR has hidden meanwhile are kept, in case the field comes back.
        answers = {**previous, **forms.draft_answers(form, body.answers, person_info(person))}
        answers = {k: v for k, v in answers.items() if k not in _file_fields(form) or k in body.answers}
        if body.revision == (person.revision or 0):
            save_answers(person, answers)
        elif answers != previous:  # the same answers are no conflict: that save is here, and only our reply to it got lost
            raise HTTPException(409, "This form was changed in another tab or on another device. Load the latest version to carry on.")
        person.progress = forms.progress(form, forms.current_answers(form, answers, person_info(person)), counts(person_files(db, person.id)))
        timestamp = now()
        if person.status == "invited":
            person.status = "in_progress"
            record(db, person, "started", ip=client_ip(request))
        person.last_active_at = person.updated_at = timestamp
        return {"revision": person.revision, "saved_at": timestamp, "form_version": version, "progress": person.progress}


def _file_fields(form: dict) -> set[str]:
    return {f["id"] for _, f in forms.visible_fields(form) if f["type"] == "file"}


@router.post("/submit")
def submit(request: Request, body: AnswersBody, person_id=Depends(require_person)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _person(db, person_id, lock=True)
        if person.status in FINISHED:
            return {"ok": True, "already": True}  # a second click, or another tab
        if body.revision != (person.revision or 0):
            raise HTTPException(409, "This form was changed in another tab or on another device. Load the latest version to carry on.")
        form, version = current_form(db)
        info = person_info(person)
        answers = forms.current_answers(form, forms.draft_answers(form, body.answers, info), info)
        rows = person_files(db, person.id)
        stored, problems = forms.check_answers(form, answers, counts(rows))
        if body.form_version != version:
            # HR changed the form while it was open: never accept answers to questions the candidate hasn't seen.
            raise HTTPException(409, "The HR team updated this form while you were filling it in. Load the latest version, check it, and submit again.")
        if problems:
            raise HTTPException(422, {"message": "Some answers still need your attention.", "problems": problems})
        timestamp = now()
        wanted = _file_fields(form)
        leftovers = [row for row in rows if row.field_id not in wanted]  # documents for a field that's gone
        for row in leftovers:
            db.delete(row)
        save_answers(person, stored)
        again = bool(person.submissions)
        person.status, person.submitted_at, person.updated_at, person.last_active_at = "submitted", timestamp, timestamp, timestamp
        person.submissions = (person.submissions or 0) + 1
        person.submitted_ip, person.form_snapshot, person.form_version = client_ip(request), form, version
        person.progress = forms.progress(form, stored, counts(r for r in rows if r.field_id in wanted))
        person.changes_note = ""
        record(db, person, "resubmitted" if again else "submitted", ip=client_ip(request))
        email, _ = content.read(db, "email")
        options, _ = content.read(db, "options")
        mails.cancel_queued(db, person.id, mails.LINK_KIND)  # a reminder still waiting has nothing left to remind about
        if person.email_status == "queued":
            person.email_status = "sent" if person.emails_sent else "not_sent"
        mails.queue_received(db, person, email, day=_day_view(db, person, options) is not None)
        mails.queue_alert(db, person, email, options)
        paths = [row.path for row in leftovers]
    files.remove(paths)
    return {"ok": True}


# ---------------------------------------------------------------- documents

@router.post("/files", status_code=201)
async def upload(request: Request, field: str, person_id=Depends(require_person)):
    """One document (the raw file as the body, its name in X-File-Name)."""
    from starlette.concurrency import run_in_threadpool
    data = await request.body()
    return await run_in_threadpool(_store_upload, request, field, unquote(request.headers.get("x-file-name", ""))[:400], data, person_id)


def _store_upload(request: Request, field_id: str, name: str, data: bytes, person_id: str) -> dict:
    database = request.app.state.platform

    def allowed(db, person) -> dict:
        _editable(person)
        form, _ = current_form(db)
        field = forms.find_field(form, field_id)
        if field is None or field["type"] != "file":
            raise HTTPException(409, "The HR team updated this form while you were filling it in. Load the latest version to carry on.")
        rows = person_files(db, person.id)
        if sum(row.field_id == field_id for row in rows) >= field["max_files"]:
            raise HTTPException(409, "Remove the current file before adding another." if field["max_files"] == 1 else
                                f"You can add up to {field['max_files']} files here. Remove one to add another.")
        if len(rows) >= files.PERSON_FILES_MAX or sum(row.size for row in rows) + len(data) > files.PERSON_BYTES_MAX:
            raise HTTPException(413, "You've reached the storage limit for one form. Remove a file or upload smaller ones.")
        return field

    with database.sessions() as db:
        field = allowed(db, _person(db, person_id))
    try:
        kind = files.check_upload(field, data)
    except files.FileProblem as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        row = files.store(person_id, field_id, name, kind, data)
    except OSError:
        files.logger.exception("An onboarding document could not be stored")
        raise HTTPException(503, "The server couldn't store this file. Please try again in a minute.") from None
    try:
        with database.sessions.begin() as db:
            _begin(request, db)
            person = _person(db, person_id, lock=True)
            allowed(db, person)  # again, now that nothing else can change it
            db.add(row)
            db.flush()
            if person.status == "invited":
                person.status = "in_progress"
                record(db, person, "started", ip=client_ip(request))
            _refresh_progress(db, person)
            record(db, person, "uploaded", f"{field['label']}: {row.name}", ip=client_ip(request))
            return {**files.file_dict(row), "field": field_id, "needs_password": files.needs_password(kind, data), "progress": person.progress}
    except BaseException:
        files.remove([row.path])  # never keep a document without its record
        raise


def _refresh_progress(db, person: OnboardingPerson) -> None:
    form, _ = current_form(db)
    try:
        saved = load_answers(person)
    except SecretUnreadable:
        return
    person.progress = forms.progress(form, forms.current_answers(form, saved, person_info(person)), counts(person_files(db, person.id)))
    person.last_active_at = person.updated_at = now()


def _own_file(db, person_id: str, file_id: str) -> OnboardingFile:
    row = db.get(OnboardingFile, file_id)
    if row is None or row.person_id != person_id:
        raise HTTPException(404, "This file is no longer here")
    return row


@router.delete("/files/{file_id}")
def remove_file(request: Request, file_id: str, background: BackgroundTasks, person_id=Depends(require_person)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _person(db, person_id, lock=True)
        _editable(person)
        row = _own_file(db, person_id, file_id)
        path, name = row.path, row.name
        db.delete(row)
        db.flush()
        _refresh_progress(db, person)
        record(db, person, "removed_file", name, ip=client_ip(request))
        result = {"ok": True, "progress": person.progress}
    background.add_task(files.remove, [path])
    return result


def file_response(row: OnboardingFile, *, download: bool) -> Response:
    """A stored document, sent so that a browser can only show or save it, never run it."""
    try:
        data = files.load(row)
    except FileNotFoundError:
        raise HTTPException(404, "This document is missing from the server's storage") from None
    except SecretUnreadable:
        raise HTTPException(503, "This document can't be opened: the server's encryption key (CODZO_SECRET_KEY) has changed") from None
    inline = not download and row.kind in {"pdf", "jpg", "png"}
    ascii_name = re.sub(r"[^A-Za-z0-9 ._()-]", "_", row.name)
    from urllib.parse import quote
    return Response(data, media_type=files.MEDIA_TYPES[row.kind], headers={
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(row.name)}",
        "X-Content-Type-Options": "nosniff"})


@router.get("/files/{file_id}")
def own_file(request: Request, file_id: str, person_id=Depends(require_person)):
    """A candidate can look at what they uploaded for as long as they can still change it."""
    with request.app.state.platform.sessions() as db:
        _editable(_person(db, person_id))
        row = _own_file(db, person_id, file_id)
    return file_response(row, download=False)


# ---------------------------------------------------------------- after submitting

@router.get("/company")
def company(request: Request, person_id=Depends(require_person)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _person(db, person_id, lock=True)
        if person.status not in FINISHED:
            raise HTTPException(403, "The company brief opens once you've submitted your form.")
        value, _ = content.read(db, "company")
        already = db.scalar(select(func.count()).select_from(OnboardingEvent)
                            .where(OnboardingEvent.person_id == person.id, OnboardingEvent.kind == "read_company"))
        if not already:
            record(db, person, "read_company", ip=client_ip(request))
        return {**value, "blocks": [b for b in value["blocks"] if not b.get("hidden")]}


@router.get("/messages")
def my_messages(request: Request, person_id=Depends(require_person)):
    with request.app.state.platform.sessions() as db:
        return {"messages": messages_view(db, person_id)}


@router.post("/messages/read")
def read_messages(request: Request, person_id=Depends(require_person)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        _person(db, person_id, lock=True)
        for message in db.scalars(select(OnboardingMessage).where(OnboardingMessage.person_id == person_id, OnboardingMessage.sender == "hr",
                                                                  OnboardingMessage.read_at.is_(None))):
            message.read_at = now()
        return {"ok": True}


@router.post("/messages", status_code=201)
def ask(request: Request, body: QuestionBody, person_id=Depends(require_person)):
    question = forms.tidy(body.body, MESSAGE_MAX + 1, lines=True)
    if not question:
        raise HTTPException(422, "Write your question first.")
    if len(question) > MESSAGE_MAX:
        raise HTTPException(422, f"Keep your question under {MESSAGE_MAX:,} characters.")
    timestamp = now()
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _person(db, person_id, lock=True)
        recent = db.scalar(select(func.count()).select_from(OnboardingMessage).where(
            OnboardingMessage.person_id == person.id, OnboardingMessage.sender == "candidate", OnboardingMessage.created_at > timestamp - HOUR)) or 0
        if recent >= MESSAGES_PER_HOUR:
            raise HTTPException(429, "You've sent several messages in the last hour. Please wait for the HR team to reply.")
        first_waiting = person.question_status != "open"
        db.add(OnboardingMessage(person_id=person.id, sender="candidate", body=question, created_at=timestamp))
        person.question_status, person.question_at, person.last_active_at = "open", timestamp, timestamp
        record(db, person, "asked", ip=client_ip(request))
        if first_waiting:  # one alert per unanswered conversation, not one per line typed
            email, _ = content.read(db, "email")
            options, _ = content.read(db, "options")
            mails.queue_alert(db, person, email, options, question=question)
        db.flush()
        return {"messages": messages_view(db, person.id)}
