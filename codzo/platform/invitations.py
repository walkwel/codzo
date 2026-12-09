"""Invitation lists, invite-only access and invitation emails (administrator API).

An assessment is either open to anyone with its code (the default, as before) or
invite-only: then a new attempt needs an email address on its invitation list, and
each listed email starts one attempt (see router.candidate_join). The list is
uploaded as CSV (invite_csv), checked in a preview before anything is saved, and can
be edited one student at a time. Invitation emails go through the outbox (mail).

List changes take the assessment's join lock, so they never interleave with a join.
"""
from __future__ import annotations

from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError

from .database import Assessment, Invitation, OutboundEmail, now
from .invite_csv import COURSE_MAX, NAME_MAX, ROLL_MAX, InviteFile, clean_cell, normal_email, parse_invite_csv
from .mail import (BODY_MAX, DEFAULT_BODY, DEFAULT_SUBJECT, LINK_PROBLEM, PLACEHOLDERS, SAMPLE_STUDENT, SUBJECT_MAX,
                   invitation_values, invite_link, mail_config, mail_status, message_template, queue_invitations, render,
                   resume, template_problems)
from .router import StrictModel, audit, email_problem, lock_joins
from .security import require_admin, throttle

router = APIRouter(prefix="/api/platform")

MAX_LIST = 5000
ACCESS = Literal["open", "invite_only"]


# ---------------------------------------------------------------- bodies

class AccessBody(StrictModel):
    access: ACCESS


class InvitationBody(StrictModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    email: str = Field(max_length=254)
    roll_number: str = Field(default="", max_length=ROLL_MAX)
    course: str = Field(default="", max_length=COURSE_MAX)

    @field_validator("name", "course")
    @classmethod
    def tidy(cls, value: str) -> str:
        return clean_cell(value)

    @field_validator("roll_number")
    @classmethod
    def tidy_roll(cls, value: str) -> str:
        return clean_cell(value).upper()

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = normal_email(value)
        if problem := email_problem(value):
            raise PydanticCustomError("email", "{problem}", {"problem": problem})
        return value

    @model_validator(mode="after")
    def named(self):
        if not self.name:
            raise ValueError("Enter the student's name")
        return self


class MessageBody(StrictModel):
    subject: str = Field(max_length=SUBJECT_MAX * 2)
    body: str = Field(max_length=BODY_MAX * 2)


class PreviewBody(MessageBody):
    invitation_id: str | None = Field(default=None, max_length=32)


class SendBody(StrictModel):
    scope: Literal["unsent", "failed", "selected"]
    ids: list[str] = Field(default_factory=list, max_length=MAX_LIST)


class TestBody(StrictModel):
    to: str = Field(max_length=254)
    subject: str | None = Field(default=None, max_length=SUBJECT_MAX * 2)
    body: str | None = Field(default=None, max_length=BODY_MAX * 2)

    @field_validator("to")
    @classmethod
    def valid_to(cls, value: str) -> str:
        value = normal_email(value)
        if problem := email_problem(value):
            raise PydanticCustomError("email", "{problem}", {"problem": problem})
        return value


# ---------------------------------------------------------------- helpers

def _begin(request, db):
    if request.app.state.platform.is_sqlite:
        db.execute(text("BEGIN IMMEDIATE"))


def _assessment(db, assessment_id: str, *, editable: bool = False) -> Assessment:
    a = db.get(Assessment, assessment_id)
    if not a:
        raise HTTPException(404, "Assessment was not found")
    if editable and a.status == "archived":
        raise HTTPException(409, "This assessment is archived. Its invitation list can no longer change.")
    return a


def _invitation(db, assessment_id: str, invitation_id: str) -> Invitation:
    invitation = db.get(Invitation, invitation_id)
    if invitation is None or invitation.assessment_id != assessment_id:
        raise HTTPException(404, "This student is no longer on the list")
    return invitation


def invitation_dict(i: Invitation) -> dict:
    return {"id": i.id, "name": i.name, "email": i.email, "roll_number": i.roll_number, "course": i.course,
            "email_status": i.email_status, "email_error": i.email_error, "email_sent_at": i.email_sent_at,
            "emails_sent": i.emails_sent or 0, "joined": i.candidate_id is not None, "joined_at": i.joined_at,
            "created_at": i.created_at}


def _release_emails(db, invitation_ids: list[str], *, forget: bool) -> int:
    """Cancel queued emails for these invitations; with ``forget`` also unlink every email
    (sent ones stay in the outbox as history) so the invitations can be deleted."""
    if not invitation_ids:
        return 0
    cancelled = db.execute(update(OutboundEmail).where(OutboundEmail.invitation_id.in_(invitation_ids), OutboundEmail.status == "queued")
                           .values(status="cancelled", last_error="Stopped by an administrator")).rowcount or 0
    if forget:
        db.execute(update(OutboundEmail).where(OutboundEmail.invitation_id.in_(invitation_ids)).values(invitation_id=None))
    return cancelled


def _details(row) -> tuple:
    return row.name, row.roll_number, row.course


def _plan(parsed: InviteFile, existing: dict[str, Invitation], mode: str) -> dict:
    """What saving this file would do to the list; also marks each row's outcome."""
    outcomes = Counter()
    for row in parsed.rows:
        if not row.importable:
            row.outcome = "skipped"
            continue
        current = existing.get(row.email)
        row.outcome = "new" if current is None else "same" if _details(current) == _details(row) else "update"
        outcomes[row.outcome] += 1
    in_file = {r.email for r in parsed.importable}
    leaving = [i for email, i in existing.items() if email not in in_file] if mode == "replace" else []
    removed = [i for i in leaving if i.candidate_id is None]
    size = len(existing) + outcomes["new"] - len(removed)
    return {"added": outcomes["new"], "updated": outcomes["update"], "unchanged": outcomes["same"],
            "removed": len(removed), "kept_joined": len(leaving) - len(removed), "list_size": size,
            "_remove": removed}


def _other_lists(db, assessment_id: str, emails: set[str]) -> dict[str, list[str]]:
    """email -> titles of other active assessments that also invite it (a student in two batches)."""
    found: dict[str, list[str]] = {}
    chunk = sorted(emails)
    for start in range(0, len(chunk), 500):
        rows = db.execute(select(Invitation.email, Assessment.title).join(Assessment, Assessment.id == Invitation.assessment_id)
                          .where(Invitation.email.in_(chunk[start:start + 500]), Invitation.assessment_id != assessment_id,
                                 Assessment.status.in_(("draft", "published")))).all()
        for email, title in rows:
            found.setdefault(email, []).append(title)
    return found


async def _parsed(request) -> InviteFile:
    return parse_invite_csv(await request.body())


def _counts(invitations) -> dict:
    status = Counter(i.email_status for i in invitations)
    return {"total": len(invitations), "joined": sum(i.candidate_id is not None for i in invitations),
            **{key: status.get(key, 0) for key in ("not_sent", "queued", "sent", "failed")}}


# ---------------------------------------------------------------- the panel

@router.get("/admin/assessments/{assessment_id}/invitations")
def invitations_get(request: Request, assessment_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        a = _assessment(db, assessment_id)
        invitations = db.scalars(select(Invitation).where(Invitation.assessment_id == a.id)
                                 .order_by(Invitation.created_at, Invitation.email)).all()
        pending, oldest = db.execute(select(func.count(), func.min(OutboundEmail.created_at)).where(
            OutboundEmail.assessment_id == a.id, OutboundEmail.status.in_(("queued", "sending")))).one()
        tests = db.scalars(select(OutboundEmail).where(OutboundEmail.assessment_id == a.id, OutboundEmail.kind == "test")
                           .order_by(OutboundEmail.created_at.desc()).limit(3)).all()
        subject, body, is_default = message_template(a)
        return {
            "assessment": {"id": a.id, "title": a.title, "status": a.status, "access": a.access or "open", "join_code": a.join_code},
            "invitations": [invitation_dict(i) for i in invitations],
            "counts": _counts(invitations),
            "queue": {"pending": pending, "oldest": oldest},
            "email": mail_status(db),
            "message": {"subject": subject, "body": body, "is_default": is_default,
                        "default_subject": DEFAULT_SUBJECT, "default_body": DEFAULT_BODY},
            "placeholders": [{"key": k, "label": v} for k, v in PLACEHOLDERS.items()],
            "link": invite_link(a.join_code),
            "tests": [{"id": t.id, "to": t.to_address, "status": t.status, "error": t.last_error, "created_at": t.created_at,
                       "sent_at": t.sent_at} for t in tests],
        }


@router.put("/admin/assessments/{assessment_id}/access")
def access_update(request: Request, assessment_id: str, body: AccessBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = _assessment(db, assessment_id, editable=True)
        lock_joins(db, a.id)
        if body.access == "invite_only" and not db.scalar(select(func.count()).select_from(Invitation).where(Invitation.assessment_id == a.id)):
            raise HTTPException(422, "Add at least one student to the invitation list first.")
        if (a.access or "open") != body.access:
            a.access = body.access
            audit(db, actor, "assessment.access", a.id, "invite only" if body.access == "invite_only" else "anyone with the code")
        return {"access": a.access}


# ---------------------------------------------------------------- the list

@router.post("/admin/assessments/{assessment_id}/invitations/preview")
async def invitations_preview(request: Request, assessment_id: str, mode: Literal["add", "replace"] = "add",
                              actor=Depends(require_admin)):
    parsed = await _parsed(request)
    with request.app.state.platform.sessions() as db:
        a = _assessment(db, assessment_id)
        existing = {i.email: i for i in db.scalars(select(Invitation).where(Invitation.assessment_id == a.id))}
        elsewhere = _other_lists(db, a.id, {r.email for r in parsed.importable})
    plan = _plan(parsed, existing, mode)
    for row in parsed.importable:
        for title in elsewhere.get(row.email, [])[:3]:
            row.warnings.append(f"Also invited to “{title}”.")
    summary = parsed.summary()
    plan.pop("_remove")
    problems = list(parsed.problems)
    if not problems and plan["list_size"] > MAX_LIST:
        problems.append(f"The list would have {plan['list_size']:,} students; an assessment can invite at most {MAX_LIST:,}.")
    return {**summary, "problems": problems, "plan": plan, "mode": mode, "current_size": len(existing)}


@router.post("/admin/assessments/{assessment_id}/invitations/import")
async def invitations_import(request: Request, assessment_id: str, mode: Literal["add", "replace"] = "add",
                             skip_invalid: bool = False, actor=Depends(require_admin)):
    parsed = await _parsed(request)
    if parsed.problems:
        raise HTTPException(422, parsed.problems[0])
    invalid = parsed.invalid
    if invalid and not skip_invalid:
        first = invalid[0]
        raise HTTPException(422, f"{len(invalid)} row{'s need' if len(invalid) > 1 else ' needs'} fixing (line {first.line}: "
                                 f"{first.errors[0]}). Fix the file, or choose to skip {'them' if len(invalid) > 1 else 'it'}.")
    rows = parsed.importable
    if not rows:
        raise HTTPException(422, "There are no students to save.")
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            a = _assessment(db, assessment_id, editable=True)
            lock_joins(db, a.id)
            existing = {i.email: i for i in db.scalars(select(Invitation).where(Invitation.assessment_id == a.id))}
            plan = _plan(parsed, existing, mode)
            if plan["list_size"] > MAX_LIST:
                raise HTTPException(422, f"The list would have {plan['list_size']:,} students; an assessment can invite at most {MAX_LIST:,}.")
            timestamp = now()
            for row in rows:
                current = existing.get(row.email)
                if current is None:
                    db.add(Invitation(assessment_id=a.id, email=row.email, name=row.name, roll_number=row.roll_number,
                                      course=row.course, created_by=actor, created_at=timestamp, updated_at=timestamp))
                elif _details(current) != _details(row):
                    current.name, current.roll_number, current.course, current.updated_at = row.name, row.roll_number, row.course, timestamp
            removed = plan["_remove"]
            if removed:
                ids = [i.id for i in removed]
                _release_emails(db, ids, forget=True)
                db.execute(delete(Invitation).where(Invitation.id.in_(ids)))
            skipped = len(invalid)
            duplicates = sum(1 for r in parsed.rows if r.duplicate_of is not None and not r.errors)
            audit(db, actor, "invitations.import", a.id,
                  f"{mode}: {plan['added']} added, {plan['updated']} updated, {plan['removed']} removed, "
                  f"{plan['kept_joined']} joined kept, {skipped} invalid skipped, {duplicates} repeats skipped")
    except IntegrityError:
        raise HTTPException(409, "The list changed while saving. Try again.") from None
    plan.pop("_remove")
    return {**plan, "skipped_invalid": skipped, "skipped_duplicates": duplicates}


@router.post("/admin/assessments/{assessment_id}/invitations", status_code=201)
def invitation_add(request: Request, assessment_id: str, body: InvitationBody, actor=Depends(require_admin)):
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            a = _assessment(db, assessment_id, editable=True)
            lock_joins(db, a.id)
            if db.scalar(select(Invitation.id).where(Invitation.assessment_id == a.id, Invitation.email == body.email)):
                raise HTTPException(409, f"{body.email} is already on the list.")
            if db.scalar(select(func.count()).select_from(Invitation).where(Invitation.assessment_id == a.id)) >= MAX_LIST:
                raise HTTPException(422, f"An assessment can invite at most {MAX_LIST:,} students.")
            invitation = Invitation(assessment_id=a.id, **body.model_dump(), created_by=actor)
            db.add(invitation)
            db.flush()
            audit(db, actor, "invitations.add", a.id, body.email)
            return invitation_dict(invitation)
    except IntegrityError:
        raise HTTPException(409, f"{body.email} is already on the list.") from None


@router.put("/admin/assessments/{assessment_id}/invitations/{invitation_id}")
def invitation_update(request: Request, assessment_id: str, invitation_id: str, body: InvitationBody, actor=Depends(require_admin)):
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            a = _assessment(db, assessment_id, editable=True)
            lock_joins(db, a.id)
            invitation = _invitation(db, a.id, invitation_id)
            if body.email != invitation.email:
                if invitation.candidate_id:
                    raise HTTPException(409, "This student has already joined, so their email can't change.")
                if db.scalar(select(Invitation.id).where(Invitation.assessment_id == a.id, Invitation.email == body.email)):
                    raise HTTPException(409, f"{body.email} is already on the list.")
                # Emails on their way go to the old address: stop them, and start this student afresh.
                _release_emails(db, [invitation.id], forget=False)
                invitation.email = body.email
                invitation.email_status, invitation.email_error, invitation.email_sent_at = "not_sent", "", None
            invitation.name, invitation.roll_number, invitation.course = body.name, body.roll_number, body.course
            invitation.updated_at = now()
            audit(db, actor, "invitations.update", a.id, body.email)
            return invitation_dict(invitation)
    except IntegrityError:
        raise HTTPException(409, f"{body.email} is already on the list.") from None


@router.delete("/admin/assessments/{assessment_id}/invitations/{invitation_id}")
def invitation_remove(request: Request, assessment_id: str, invitation_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = _assessment(db, assessment_id, editable=True)
        lock_joins(db, a.id)
        invitation = _invitation(db, a.id, invitation_id)
        joined = invitation.candidate_id is not None
        _release_emails(db, [invitation.id], forget=True)
        db.delete(invitation)
        audit(db, actor, "invitations.remove", a.id, invitation.email)
        return {"removed": True, "joined": joined}


# ---------------------------------------------------------------- the message

def _validated(subject: str, body: str) -> tuple[str, str]:
    problems = template_problems(subject, body)
    if problems:
        raise HTTPException(422, " ".join(problems))
    return subject.strip(), body.strip()


@router.put("/admin/assessments/{assessment_id}/invitation-message")
def message_update(request: Request, assessment_id: str, body: MessageBody, actor=Depends(require_admin)):
    subject, content = _validated(body.subject, body.body)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = _assessment(db, assessment_id, editable=True)
        default = (subject, content) == (DEFAULT_SUBJECT, DEFAULT_BODY)
        a.invitation_message = {} if default else {"subject": subject, "body": content}
        audit(db, actor, "invitations.message", a.id, "default message" if default else subject)
        return {"subject": subject, "body": content, "is_default": default}


@router.post("/admin/assessments/{assessment_id}/invitation-message/preview")
def message_preview(request: Request, assessment_id: str, body: PreviewBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        config = mail_config(db)
        a = _assessment(db, assessment_id)
        student = None
        if body.invitation_id:
            student = _invitation(db, a.id, body.invitation_id)
        else:
            student = db.scalar(select(Invitation).where(Invitation.assessment_id == a.id).order_by(Invitation.created_at, Invitation.email).limit(1))
        values = invitation_values(a, student or SAMPLE_STUDENT, config)
    message = render(body.subject, body.body, values)
    return {"subject": message.subject, "text": message.text, "html": message.html, "to": values["email"],
            "sample": student is None, "problems": template_problems(body.subject, body.body),
            "link_problem": "" if values["link"] or "{link}" not in body.body else LINK_PROBLEM}


# ---------------------------------------------------------------- sending

def _ready_to_send(a: Assessment, config) -> None:
    if not config.configured:
        raise HTTPException(409, config.problem)
    if a.status == "draft":
        raise HTTPException(409, "Publish the assessment before sending invitations: its code doesn't work until then.")
    if a.status != "published":
        raise HTTPException(409, "This assessment is closed, so its link no longer works. Reopen it to send invitations.")
    subject, body, _ = message_template(a)
    problems = template_problems(subject, body)
    if problems:
        raise HTTPException(409, "Fix the invitation message first: " + " ".join(problems))
    if "{link}" in subject + body and not invite_link(a.join_code):
        raise HTTPException(409, LINK_PROBLEM)


@router.post("/admin/assessments/{assessment_id}/invitations/send")
def invitations_send(request: Request, assessment_id: str, body: SendBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        config = mail_config(db)
        a = _assessment(db, assessment_id)
        _ready_to_send(a, config)
        lock_joins(db, a.id)
        query = select(Invitation).where(Invitation.assessment_id == a.id)
        if body.scope == "unsent":
            query = query.where(Invitation.email_status == "not_sent")
        elif body.scope == "failed":
            query = query.where(Invitation.email_status == "failed")
        else:
            if not body.ids:
                raise HTTPException(422, "Choose at least one student.")
            # A student whose email is already on its way is skipped, so a double click never sends twice.
            query = query.where(Invitation.id.in_(body.ids), Invitation.email_status != "queued")
        targets = db.scalars(query.order_by(Invitation.created_at, Invitation.email).with_for_update()).all()
        queued = queue_invitations(db, a, targets, actor=actor, config=config)
        if queued:
            audit(db, actor, "invitations.send", a.id, f"{queued} queued ({body.scope})")
        skipped = len(set(body.ids)) - queued if body.scope == "selected" else 0
        return {"queued": queued, "skipped": max(0, skipped)}


@router.post("/admin/assessments/{assessment_id}/invitations/cancel")
def invitations_cancel(request: Request, assessment_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        a = _assessment(db, assessment_id)
        lock_joins(db, a.id)
        rows = db.scalars(select(OutboundEmail).where(OutboundEmail.assessment_id == a.id, OutboundEmail.kind == "invitation",
                                                      OutboundEmail.status == "queued").with_for_update()).all()
        ids = {r.invitation_id for r in rows if r.invitation_id}
        for row in rows:
            row.status, row.last_error = "cancelled", "Stopped by an administrator"
        for invitation in db.scalars(select(Invitation).where(Invitation.id.in_(ids))) if ids else []:
            if invitation.email_status == "queued":
                # Back to where it was before this send: sent earlier, or not sent at all.
                invitation.email_status = "sent" if invitation.emails_sent else "not_sent"
                invitation.email_error = ""
        sending = db.scalar(select(func.count()).select_from(OutboundEmail).where(
            OutboundEmail.assessment_id == a.id, OutboundEmail.status == "sending")) or 0
        if rows:
            audit(db, actor, "invitations.cancel", a.id, f"{len(rows)} stopped")
        return {"cancelled": len(rows), "sending": sending}


@router.post("/admin/assessments/{assessment_id}/invitations/test", status_code=202)
def invitations_test(request: Request, assessment_id: str, body: TestBody, actor=Depends(require_admin)):
    throttle(request, "invitation_test_email", 20, 3600)  # before the transaction: it has its own
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        config = mail_config(db)
        if not config.configured:
            raise HTTPException(409, config.problem)
        a = _assessment(db, assessment_id)
        saved_subject, saved_body, _ = message_template(a)
        subject, content = _validated(body.subject if body.subject is not None else saved_subject,
                                      body.body if body.body is not None else saved_body)
        student = db.scalar(select(Invitation).where(Invitation.assessment_id == a.id).order_by(Invitation.created_at, Invitation.email).limit(1))
        message = render(subject, content, invitation_values(a, student or SAMPLE_STUDENT, config))
        row = OutboundEmail(kind="test", assessment_id=a.id, to_address=body.to, to_name="", subject=f"[Test] {message.subject}"[:300],
                            text_body=message.text, html_body=message.html, created_by=actor)
        db.add(row)
        db.flush()
        audit(db, actor, "invitations.test", a.id, body.to)
        return {"id": row.id, "to": body.to}


@router.post("/admin/mail/resume")
def mail_resume(request: Request, actor=Depends(require_admin)):
    resume(request.app.state.platform, reason="an administrator retried")
    with request.app.state.platform.sessions.begin() as db:
        audit(db, actor, "mail.resume")
    return {"resumed": True}
