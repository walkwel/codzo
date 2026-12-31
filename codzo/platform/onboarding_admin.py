"""Onboarding for the HR team: choose candidates, send their links, follow and review their
forms, answer questions, download everything, and customise the form, the emails, the ending
page, the company brief, the joining day and the options. Administrators only."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import onboarding_content as content
from . import onboarding_files as files
from . import onboarding_form as forms
from . import onboarding_mail as mails
from .database import (Admin, Assessment, Candidate, OnboardingConfig, OnboardingEvent, OnboardingFile, OnboardingMessage, OnboardingPerson,
                       OnboardingSession, OutboundEmail, now, uid)
from .invite_csv import clean_cell, normal_email
from .mail import LINK_PROBLEM, format_time, link_base, mail_status
from .onboarding import (EDITABLE, FINISHED, MESSAGE_MAX, _begin, end_sessions, file_response, files_by_field, link_state, load_answers,
                         messages_view, new_token, person_files, person_info, record)
from .router import StrictModel, audit, batch_reports, email_problem, phone_problem
from .secret_box import SecretUnreadable, can_seal
from .security import require_admin, throttle

router = APIRouter(prefix="/api/platform/admin/onboarding")

PEOPLE_MAX = 500       # started at once
DAY = 86400
EXPORT_BYTES_MAX = 1024 * 1024 * 1024
STATUS_LABELS = {"invited": "Not started", "in_progress": "Filling in", "submitted": "Submitted", "changes": "Changes asked", "approved": "Approved"}


# ---------------------------------------------------------------- bodies

class NewPerson(StrictModel):
    candidate_id: str | None = Field(default=None, max_length=32)
    name: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=300)
    phone: str = Field(default="", max_length=60)


class StartBody(StrictModel):
    people: list[NewPerson] = Field(min_length=1, max_length=PEOPLE_MAX)
    link_days: int | None = None
    send: bool = True


class PersonBody(StrictModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=300)
    phone: str = Field(max_length=60)


class NoteBody(StrictModel):
    note: str = Field(max_length=4000)


class IdsBody(StrictModel):
    ids: list[str] = Field(min_length=1, max_length=PEOPLE_MAX)


class SendBody(IdsBody):
    reminder: bool = False


class DeadlineBody(IdsBody):
    days: int


class ChangesBody(StrictModel):
    note: str = Field(max_length=2000)


class ReplyBody(StrictModel):
    body: str = Field(max_length=MESSAGE_MAX * 2)


class PartBody(StrictModel):
    version: int = Field(ge=0)
    value: dict[str, Any]


class EmailPreviewBody(StrictModel):
    value: dict[str, Any]
    reminder: bool = False
    person_id: str | None = Field(default=None, max_length=32)


class EmailTestBody(EmailPreviewBody):
    to: str = Field(max_length=300)


# ---------------------------------------------------------------- helpers

def _actor_name(db, actor: str) -> str:
    admin = db.get(Admin, actor)
    return admin.username if admin else "Administrator"


def _get(db, person_id: str, *, lock: bool = False) -> OnboardingPerson:
    person = db.get(OnboardingPerson, person_id, with_for_update=lock or None)
    if person is None:
        raise HTTPException(404, "This person is no longer in onboarding")
    return person


def _refuse(problems: dict):
    first = next(iter(problems.values()))
    raise HTTPException(422, {"message": first if isinstance(first, str) else first[0]["message"], "fields": problems})


def _contact_details(name: str, email: str, phone: str) -> tuple[dict, dict]:
    """(tidied details, what to fix)."""
    details = {"name": clean_cell(name)[:120], "email": normal_email(email), "phone": clean_cell(phone)}
    problems = {}
    if len(details["name"]) < 2:
        problems["name"] = "Enter the person's full name."
    if problem := email_problem(details["email"]):
        problems["email"] = problem
    if problem := phone_problem(details["phone"]):
        problems["phone"] = problem
    return details, problems


def person_row(person: OnboardingPerson, timestamp: float, unread: int = 0) -> dict:
    return {"id": person.id, "name": person.name, "email": person.email, "phone": person.phone, "roll_number": person.roll_number,
            "course": person.course, "assessment_title": person.assessment_title, "status": person.status,
            "link": link_state(person, timestamp), "expires_at": person.expires_at, "progress": person.progress or {},
            "email_status": person.email_status, "email_error": person.email_error, "email_sent_at": person.email_sent_at,
            "emails_sent": person.emails_sent or 0, "created_at": person.created_at, "opened_at": person.opened_at,
            "verified_at": person.verified_at, "last_active_at": person.last_active_at, "submitted_at": person.submitted_at,
            "approved_at": person.approved_at, "question_status": person.question_status, "question_at": person.question_at,
            "unread": unread, "locked": bool(person.locked_until and person.locked_until > timestamp),
            "is_new": person.status == "submitted" and (person.seen_at or 0) < (person.submitted_at or 0)}


def _form_of(db, person: OnboardingPerson) -> dict:
    """The form this person's answers belong to: as submitted, or today's while they're still filling it in."""
    return person.form_snapshot if person.status in FINISHED and person.form_snapshot else content.read(db, "form")[0]


def _saved(person: OnboardingPerson) -> dict:
    try:
        return load_answers(person)
    except SecretUnreadable:
        raise HTTPException(503, "This form can't be opened: the server's encryption key (CODZO_SECRET_KEY) has changed. "
                                 "Put the earlier key back, after a comma, to read it.") from None


# ---------------------------------------------------------------- everyone

@router.get("")
def overview(request: Request, actor=Depends(require_admin)):
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        people = db.scalars(select(OnboardingPerson).order_by(OnboardingPerson.created_at.desc(), OnboardingPerson.name)).all()
        unread = _unread(db)
        rows = [person_row(p, timestamp, unread.get(p.id, 0)) for p in people]
        options, _ = content.read(db, "options")
        form, version = content.read(db, "form")
        shown = forms.visible_form(form)
        status = mail_status(db)
        return {"people": rows, "options": options, "mail": {**status, "ready": not mails.sending_problem(db), "reason": mails.sending_problem(db)},
                "encrypted": can_seal(),
                "form": {"title": form["title"], "version": version, "sections": len(shown["sections"]),
                         "fields": sum(f["type"] != "note" for s in shown["sections"] for f in s["fields"]),
                         "documents": sum(f["type"] == "file" for s in shown["sections"] for f in s["fields"])}}


def _unread(db) -> dict[str, int]:
    return dict(db.execute(select(OnboardingMessage.person_id, func.count()).where(
        OnboardingMessage.sender == "candidate", OnboardingMessage.read_at.is_(None)).group_by(OnboardingMessage.person_id)).all())


@router.get("/summary")
def summary(request: Request, actor=Depends(require_admin)):
    """What's waiting for HR, for the badge in the side menu."""
    with request.app.state.platform.sessions() as db:
        questions = db.scalar(select(func.count()).select_from(OnboardingPerson).where(OnboardingPerson.question_status == "open")) or 0
        submitted = db.scalar(select(func.count()).select_from(OnboardingPerson).where(
            OnboardingPerson.status == "submitted", func.coalesce(OnboardingPerson.seen_at, 0) < OnboardingPerson.submitted_at)) or 0
        return {"questions": questions, "submitted": submitted}


@router.get("/eligible")
def eligible(request: Request, assessment_id: str = "", search: str = "", actor=Depends(require_admin)):
    """Candidates who can be onboarded: everyone in one assessment, or the matches of a search across all of them."""
    search = search.strip()
    with request.app.state.platform.sessions() as db:
        query = select(Candidate)
        if assessment_id:
            query = query.where(Candidate.assessment_id == assessment_id)
        elif len(search) < 2:
            return {"candidates": [], "limited": False}
        else:
            like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.where(or_(*(column.ilike(like, escape="\\") for column in (Candidate.name, Candidate.email, Candidate.roll_number, Candidate.phone)))) \
                .order_by(Candidate.started_at.desc()).limit(201)
        rows = db.scalars(query).all()
        limited = not assessment_id and len(rows) > 200
        rows = rows[:200] if limited else rows
        assessments = {a.id: a for a in db.scalars(select(Assessment).where(Assessment.id.in_({c.assessment_id for c in rows})))}
        already = {p.email: p for p in db.scalars(select(OnboardingPerson))}
        result = []
        for report in batch_reports(db, rows, assessments):
            email = normal_email(report["email"])
            known = already.get(email)
            result.append({key: report[key] for key in ("id", "name", "roll_number", "course", "email", "phone", "assessment_id", "assessment_title",
                                                        "status", "score", "max_score", "percentage", "review_decision")}
                          | {"email_problem": email_problem(email), "phone_problem": phone_problem((report["phone"] or "").strip()),
                             "onboarding": {"id": known.id, "status": known.status} if known else None})
        result.sort(key=lambda r: (-r["percentage"], r["name"].casefold(), r["id"]))
        return {"candidates": result, "limited": limited}


@router.post("", status_code=201)
def start(request: Request, body: StartBody, actor=Depends(require_admin)):
    """Create each person's link and (unless told otherwise) queue their email."""
    created, skipped = [], []
    timestamp = now()
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            options, _ = content.read(db, "options")
            email, _ = content.read(db, "email")
            days = body.link_days if body.link_days is not None else options["link_days"]
            _check_days(days)
            if body.send:
                _require_sending(db)
            who = _actor_name(db, actor)
            taken = {e for e in db.scalars(select(OnboardingPerson.email))}
            for item in body.people:
                candidate = db.get(Candidate, item.candidate_id) if item.candidate_id else None
                if item.candidate_id and candidate is None:
                    skipped.append({"name": item.name or "A candidate", "reason": "They were deleted from the assessment."})
                    continue
                details, problems = _contact_details(item.name or (candidate.name if candidate else ""), item.email or (candidate.email if candidate else ""),
                                                     item.phone or (candidate.phone if candidate else ""))
                if problems:
                    skipped.append({"name": details["name"] or details["email"] or "Someone", "reason": next(iter(problems.values()))})
                    continue
                if details["email"] in taken:
                    skipped.append({"name": details["name"], "reason": "Already in onboarding."})
                    continue
                taken.add(details["email"])
                assessment = db.get(Assessment, candidate.assessment_id) if candidate else None
                token, hashed, sealed = new_token()
                person = OnboardingPerson(id=uid(), token_hash=hashed, token=sealed, candidate_id=candidate.id if candidate else None,
                                          assessment_id=assessment.id if assessment else None, assessment_title=assessment.title if assessment else "",
                                          **details, roll_number=candidate.roll_number if candidate else "", course=candidate.course if candidate else "",
                                          status="invited", created_by=actor, created_at=timestamp, updated_at=timestamp, expires_at=timestamp + days * DAY,
                                          email_status="not_sent", emails_sent=0, limits={}, progress={}, revision=0, submissions=0)
                db.add(person)
                db.flush()
                record(db, person, "added", person.assessment_title, actor=who)
                if body.send:
                    mails.queue_link(db, person, email, options, actor=actor)
                    record(db, person, "email", "Onboarding email", actor=who)
                created.append({"id": person.id, "name": person.name})
            if created:
                audit(db, actor, "onboarding.start", "", f"Started onboarding for {len(created)}: {', '.join(c['name'] for c in created)}"[:1000])
    except IntegrityError:  # another administrator added the same person at the same moment
        raise HTTPException(409, "Someone else has just added one of these people. Reload the page and try again.") from None
    return {"created": created, "skipped": skipped, "queued": len(created) if body.send else 0}


def _check_days(days: int):
    low, high = content.LINK_DAYS
    if not low <= days <= high:
        raise HTTPException(422, f"Choose between {low} and {high} days.")


def _require_sending(db):
    status = mail_status(db)
    if not status["configured"]:
        raise HTTPException(409, status["problem"])
    if not link_base():
        raise HTTPException(409, LINK_PROBLEM)


@router.post("/send")
def send(request: Request, body: SendBody, actor=Depends(require_admin)):
    """Send the link again, or a reminder, to people who still have something to fill in."""
    sent, skipped = 0, []
    timestamp = now()
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        _require_sending(db)
        options, _ = content.read(db, "options")
        email, _ = content.read(db, "email")
        who = _actor_name(db, actor)
        for person in db.scalars(select(OnboardingPerson).where(OnboardingPerson.id.in_(body.ids)).order_by(OnboardingPerson.id).with_for_update()):
            state = link_state(person, timestamp)
            if state != "open":
                skipped.append({"name": person.name, "reason": "Their link is switched off." if state == "closed" else "Their link has expired. Extend it first."})
            elif body.reminder and person.status not in EDITABLE:
                skipped.append({"name": person.name, "reason": "They've already submitted."})
            elif not mails.person_link(person):
                skipped.append({"name": person.name, "reason": "Their link can't be read any more. Make a new link first."})
            else:
                mails.queue_link(db, person, email, options, actor=actor, reminder=body.reminder)
                record(db, person, "email", "Reminder" if body.reminder else "Onboarding email", actor=who)
                sent += 1
        if sent:
            audit(db, actor, "onboarding.send", "", f"Queued {'reminders' if body.reminder else 'onboarding emails'} for {sent}")
    return {"queued": sent, "skipped": skipped}


@router.post("/extend")
def extend(request: Request, body: DeadlineBody, actor=Depends(require_admin)):
    """Give people this many days from now (this also reopens an expired link)."""
    _check_days(body.days)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        who = _actor_name(db, actor)
        people = db.scalars(select(OnboardingPerson).where(OnboardingPerson.id.in_(body.ids)).order_by(OnboardingPerson.id).with_for_update()).all()
        for person in people:
            person.expires_at, person.updated_at = now() + body.days * DAY, now()
            record(db, person, "extended", f"Until {format_time(person.expires_at)}", actor=who)
        audit(db, actor, "onboarding.extend", "", f"{len(people)} given {body.days} days")
        return {"updated": len(people)}


# ---------------------------------------------------------------- downloads for everyone

def _export_people(db, ids: list[str]) -> list[OnboardingPerson]:
    query = select(OnboardingPerson).order_by(OnboardingPerson.name)
    if ids:
        query = query.where(OnboardingPerson.id.in_(ids))
    return db.scalars(query).all()


def _csv_entry(db, person: OnboardingPerson, rows) -> dict:
    form = _form_of(db, person)
    return {"info": [("Name", person.name), ("Email", person.email), ("Phone", person.phone), ("Roll number", person.roll_number),
                     ("Course", person.course), ("Assessment", person.assessment_title), ("Status", STATUS_LABELS[person.status]),
                     ("Submitted", format_time(person.submitted_at)), ("Approved", format_time(person.approved_at))],
            "form": form, "answers": forms.current_answers(form, _saved(person), person_info(person)) if person.answers else {},
            "files": files_by_field(rows)}


def _log_download(request: Request, actor: str, people: list[OnboardingPerson], detail: str, summary: str, *, subject: str) -> None:
    """Note a download on each person's timeline and in the audit log, before any of it is sent.

    On its own and after the reading, so a long export holds no lock; someone deleted meanwhile
    is left out, because their timeline is gone too."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        still_here = set(db.scalars(select(OnboardingPerson.id).where(OnboardingPerson.id.in_([p.id for p in people]))
                                    .order_by(OnboardingPerson.id).with_for_update(read=True, key_share=True)))
        who = _actor_name(db, actor)
        for person in people:
            if person.id in still_here:
                record(db, person, "downloaded", detail, actor=who)
        audit(db, actor, "onboarding.export", subject, summary[:1000])


@router.get("/export.csv")
def export_csv(request: Request, ids: str = "", actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        people = _export_people(db, [i for i in ids.split(",") if i])
        if not people:
            raise HTTPException(404, "There's nobody to download yet")
        data = [_csv_entry(db, p, person_files(db, p.id)) for p in people]
    _log_download(request, actor, people, "Spreadsheet", f"Spreadsheet of {len(people)}", subject="")
    return Response(files.answers_csv(data), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="walkwel-onboarding.csv"'})


@router.get("/export.zip")
def export_zip(request: Request, ids: str = "", actor=Depends(require_admin)):
    """Each person's folder: the filled form as a PDF and every document as it was uploaded."""
    chosen = [i for i in ids.split(",") if i]
    with request.app.state.platform.sessions() as db:
        people = [p for p in _export_people(db, chosen) if chosen or p.status in FINISHED]
        if not people:
            raise HTTPException(404, "Nobody has submitted their form yet")
        total = db.scalar(select(func.coalesce(func.sum(OnboardingFile.size), 0)).where(OnboardingFile.person_id.in_([p.id for p in people])))
        if total > EXPORT_BYTES_MAX:
            raise HTTPException(413, "These documents are too large for one download. Select fewer people.")
        for person in people:
            _saved(person)  # refuse now, not halfway through the file, when the answers can't be read
    _log_download(request, actor, people, "Form and documents (ZIP)", f"Form and documents of {', '.join(p.name for p in people)}",
                  subject=people[0].id if len(people) == 1 else "")
    ids = [p.id for p in people]
    name = f"walkwel-onboarding-{files.slug(people[0].name)}.zip" if len(people) == 1 else "walkwel-onboarding-documents.zip"
    database = request.app.state.platform

    def entries():
        used = set()
        for person_id in ids:
            with database.sessions() as db:
                person = db.get(OnboardingPerson, person_id)
                if person is None:  # deleted while this was being prepared
                    if len(ids) == 1:
                        raise HTTPException(404, "This person is no longer in onboarding")
                    continue
                folder = files.safe_folder(person.name)
                if folder.lower() in used:
                    folder = f"{folder} ({person.email.split('@')[0]})"
                used.add(folder.lower())
                prefix = "" if len(ids) == 1 else folder + "/"
                form = _form_of(db, person)
                labels = {f["id"]: f["label"] for s in form["sections"] for f in s["fields"]}
                rows = person_files(db, person.id)
                pdf = _pdf(db, person, rows)
            yield f"{prefix}{files.safe_folder(person.name)} - joining form.pdf", pdf
            missing = []
            for row in rows:
                try:
                    yield f"{prefix}{files.safe_folder(labels.get(row.field_id, 'Other'))} - {row.name}", files.load(row)
                except (OSError, SecretUnreadable):
                    missing.append(f"{labels.get(row.field_id, 'Other')}: {row.name}")
            if missing:  # say so in the folder itself: a silent gap would be found too late
                yield f"{prefix}MISSING DOCUMENTS.txt", ("These documents could not be read from the server:\n\n" + "\n".join(missing) + "\n").encode()

    archive = files.build_zip(entries())
    return StreamingResponse(files.read_chunks(archive), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _pdf(db, person: OnboardingPerson, rows) -> bytes:
    form = _form_of(db, person)
    answers = forms.current_answers(form, _saved(person), person_info(person)) if person.answers else {}
    photo = None
    portrait = next((f["id"] for _, f in forms.visible_fields(form) if f["type"] == "file" and f["accept"] == ["image"]), None)
    row = next((r for r in rows if r.field_id == portrait and r.kind in {"jpg", "png"}), None) if portrait else None
    if row is not None:
        try:
            photo = files.photo_for_pdf(files.load(row))
        except (OSError, SecretUnreadable):
            photo = None
    submitted = format_time(person.submitted_at) if person.status in FINISHED else ""
    return files.form_pdf(title=form["title"], person=person_info(person), sections=forms.filled_sections(form, answers, files_by_field(rows)),
                          submitted=submitted, generated=format_time(now()), reference=person.id[:8].upper(), photo=photo)


# ---------------------------------------------------------------- the customisable parts

def _part_view(db, key: str) -> dict:
    value, version = content.read(db, key)
    row = db.get(OnboardingConfig, key)
    return {"value": value, "version": version, "default": content.default(key),
            "updated_at": row.updated_at if row else None, "updated_by": _actor_name(db, row.updated_by) if row else ""}


PART = Literal["form", "email", "finish", "company", "day", "options"]


@router.get("/config")
def parts(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return {**{key: _part_view(db, key) for key in content.PARTS}, "placeholders": content.PLACEHOLDERS, "today": forms.today().isoformat()}


@router.put("/config/{key}")
def save_part(request: Request, key: PART, body: PartBody, actor=Depends(require_admin)):
    try:
        value = content.clean(key, body.value)
    except content.ContentProblems as exc:
        _refuse(exc.problems)
    taken = HTTPException(409, "Someone else saved this while you were editing. Reload to see their changes, then make yours again.")
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            row = db.get(OnboardingConfig, key, with_for_update=True)
            if body.version != (row.version if row else 0):
                raise taken
            if row is None:
                row = OnboardingConfig(key=key, version=0)
                db.add(row)
            row.value, row.version, row.updated_by, row.updated_at = value, row.version + 1, actor, now()
            audit(db, actor, "onboarding.config", key, {"form": "Changed the joining form", "email": "Changed the onboarding emails",
                                                        "finish": "Changed the ending page", "company": "Changed the company brief",
                                                        "day": "Changed the joining day", "options": "Changed the onboarding options"}[key])
            db.flush()
            filling = db.scalar(select(func.count()).select_from(OnboardingPerson).where(OnboardingPerson.status.in_(("in_progress", "changes")))) or 0
            return {**_part_view(db, key), "filling": filling}
    except IntegrityError:
        raise taken from None


def _preview(db, body: EmailPreviewBody):
    options, _ = content.read(db, "options")
    person = db.get(OnboardingPerson, body.person_id) if body.person_id else None
    name, address = (person.name, person.email) if person else (mails.SAMPLE_PERSON["name"], mails.SAMPLE_PERSON["email"])
    base = link_base() or "https://your-site.example"
    values = mails.person_values(name, address, f"{base}/onboarding/example-link", now() + options["link_days"] * DAY, options)
    prefix = "reminder_" if body.reminder else ""
    template = {**content.default("email"), **{k: str(v) for k, v in body.value.items() if k in content.DEFAULT_EMAIL}}
    return mails.render_message(template[prefix + "subject"][:content.SUBJECT_MAX * 2], template[prefix + "body"][:content.BODY_MAX * 2], values,
                                button=template["button"][:60] or content.DEFAULT_EMAIL["button"]), template


@router.post("/email/preview")
def email_preview(request: Request, body: EmailPreviewBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        message, _ = _preview(db, body)
    return {"subject": message.subject, "html": message.html, "text": message.text}


@router.post("/email/test", status_code=202)
def email_test(request: Request, body: EmailTestBody, actor=Depends(require_admin)):
    """The email exactly as on screen (saved or not), to one address, with sample details and a link that doesn't open."""
    throttle(request, "onboarding_test_email", 20, 3600)
    to = normal_email(body.to)
    if problem := email_problem(to):
        _refuse({"to": problem})
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        status = mail_status(db)
        if not status["configured"]:
            raise HTTPException(409, status["problem"])
        message, template = _preview(db, body)
        reply_to = normal_email(template["reply_to"])
        row = OutboundEmail(kind="test", to_address=to, subject=f"[Test] {message.subject}"[:300], text_body=message.text, html_body=message.html,
                            from_name=forms.tidy(template["sender_name"], 120), reply_to="" if email_problem(reply_to) else reply_to, created_by=actor)
        db.add(row)
        db.flush()
        return {"id": row.id}


@router.get("/email/test/{email_id}")
def email_test_state(request: Request, email_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        row = db.get(OutboundEmail, email_id)
        if row is None or row.kind != "test":
            raise HTTPException(404, "This test email is no longer here")
        reason = mails.sending_problem(db)
        return {"to": row.to_address, "status": "failed" if row.status == "queued" and reason else row.status, "error": row.last_error or reason}


# ---------------------------------------------------------------- one person

@router.get("/people/{person_id}")
def person_detail(request: Request, person_id: str, actor=Depends(require_admin)):
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        person = _get(db, person_id)
        was_new = person.status == "submitted" and (person.seen_at or 0) < (person.submitted_at or 0)
        rows = person_files(db, person.id)
        form = _form_of(db, person)
        unreadable = ""
        sections = []
        try:
            answers = forms.current_answers(form, load_answers(person), person_info(person)) if person.answers or rows else {}
            sections = forms.filled_sections(form, answers, files_by_field(rows)) if person.answers or rows else []
        except SecretUnreadable:
            unreadable = "This form can't be opened: the server's encryption key (CODZO_SECRET_KEY) has changed. Put the earlier key back, after a comma, to read it."
        shown = {f["id"] for _, f in forms.visible_fields(form)}
        events = db.scalars(select(OnboardingEvent).where(OnboardingEvent.person_id == person.id)
                            .order_by(OnboardingEvent.created_at.desc(), OnboardingEvent.id).limit(200)).all()
        view = {**person_row(person, timestamp, _unread(db).get(person.id, 0)), "note": person.note, "changes_note": person.changes_note,
                "sections": sections, "unreadable": unreadable, "form_title": form["title"],
                "other_files": [files.file_dict(r) for r in rows if r.field_id not in shown],
                "submissions": person.submissions or 0, "submitted_ip": person.submitted_ip,
                "approved_by": _actor_name(db, person.approved_by) if person.approved_by else "",
                "messages": messages_view(db, person.id, authors=True),
                "events": [{"id": e.id, "kind": e.kind, "actor": e.actor, "detail": e.detail, "ip": e.ip, "created_at": e.created_at} for e in events]}
    if was_new:
        with request.app.state.platform.sessions.begin() as db:
            db.execute(update(OnboardingPerson).where(OnboardingPerson.id == person_id).values(seen_at=timestamp))
    return view


@router.put("/people/{person_id}")
def person_update(request: Request, person_id: str, body: PersonBody, actor=Depends(require_admin)):
    """Correct someone's details. A new email address gets a new link, and the old one stops working."""
    details, problems = _contact_details(body.name, body.email, body.phone)
    if problems:
        _refuse(problems)
    try:
        with request.app.state.platform.sessions.begin() as db:
            _begin(request, db)
            person = _get(db, person_id, lock=True)
            who = _actor_name(db, actor)
            changed = [label for key, label in (("name", "name"), ("email", "email"), ("phone", "phone")) if getattr(person, key) != details[key]]
            new_email = person.email != details["email"]
            for key, value in details.items():
                setattr(person, key, value)
            if new_email:
                _new_link(db, person)
                person.email_status, person.email_error = "not_sent", ""
            elif "phone" in changed:
                person.locked_until, person.limits = None, {}
            person.updated_at = now()
            if changed:
                record(db, person, "edited", "Changed the " + ", ".join(changed), actor=who)
                audit(db, actor, "onboarding.edit", person.id, f"{person.name}: changed the {', '.join(changed)}")
            db.flush()
            return {**person_row(person, now()), "new_link": new_email}
    except IntegrityError:
        raise HTTPException(409, "Someone else in onboarding already uses this email address.") from None


def _new_link(db, person: OnboardingPerson) -> None:
    """Replace the link: the old one, its codes and any signed-in browser stop working now."""
    _, person.token_hash, person.token = new_token()
    person.code_hash, person.code_expires_at, person.code_sent_at, person.code_tries = "", None, None, 0
    person.locked_until, person.limits = None, {}
    end_sessions(db, person.id)
    mails.cancel_queued(db, person.id)


@router.post("/people/{person_id}/link")
def person_link(request: Request, person_id: str, actor=Depends(require_admin)):
    """The link itself, to share another way (it still needs their email, phone and a code)."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        if not link_base():
            raise HTTPException(409, LINK_PROBLEM)
        link = mails.person_link(person)
        if not link:
            raise HTTPException(409, "This link can't be read any more. Make a new link instead.")
        record(db, person, "link_copied", actor=_actor_name(db, actor))
        return {"link": link}


@router.post("/people/{person_id}/new-link")
def person_new_link(request: Request, person_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        _new_link(db, person)
        person.closed_at, person.email_status, person.email_error, person.updated_at = None, "not_sent", "", now()
        record(db, person, "new_link", actor=_actor_name(db, actor))
        audit(db, actor, "onboarding.new_link", person.id, person.name)
        db.flush()
        return person_row(person, now())


@router.post("/people/{person_id}/access/{action}")
def person_access(request: Request, person_id: str, action: Literal["close", "open", "unlock"], actor=Depends(require_admin)):
    """Switch a link off or on again, or let someone try again before a sign-in pause ends."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        who = _actor_name(db, actor)
        if action == "close":
            person.closed_at = person.closed_at or now()
            end_sessions(db, person.id)
            mails.cancel_queued(db, person.id)
            if person.email_status == "queued":
                person.email_status = "sent" if person.emails_sent else "not_sent"
        elif action == "open":
            person.closed_at = None
        else:
            person.locked_until, person.limits = None, {}
        person.updated_at = now()
        record(db, person, {"close": "closed", "open": "reopened_link", "unlock": "unlocked"}[action], actor=who)
        audit(db, actor, f"onboarding.{action}", person.id, person.name)
        return person_row(person, now())


@router.put("/people/{person_id}/note")
def person_note(request: Request, person_id: str, body: NoteBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        person.note = forms.tidy(body.note, 4000, lines=True)
        return {"note": person.note}


@router.post("/people/{person_id}/approve")
def person_approve(request: Request, person_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        if person.status != "submitted":
            raise HTTPException(409, "Only a submitted form can be approved. Reload to see where it stands.")
        person.status, person.approved_at, person.approved_by, person.seen_at, person.updated_at = "approved", now(), actor, now(), now()
        record(db, person, "approved", actor=_actor_name(db, actor))
        audit(db, actor, "onboarding.approve", person.id, person.name)
        return person_row(person, now())


@router.post("/people/{person_id}/reopen")
def person_reopen(request: Request, person_id: str, body: ChangesBody, actor=Depends(require_admin)):
    """Ask for corrections: the form opens again with their answers, and the note is emailed to them."""
    note = forms.tidy(body.note, 2000, lines=True)
    if not note:
        _refuse({"note": "Say what needs correcting, so the candidate knows what to do."})
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        if person.status not in FINISHED:
            raise HTTPException(409, "This form is already open for the candidate.")
        options, _ = content.read(db, "options")
        email, _ = content.read(db, "email")
        person.status, person.changes_note, person.approved_at, person.approved_by, person.updated_at = "changes", note, None, "", now()
        # The deadline is likely past by now: give them the usual time again.
        person.expires_at = max(person.expires_at, now() + options["link_days"] * DAY)
        record(db, person, "changes", note, actor=_actor_name(db, actor))
        audit(db, actor, "onboarding.changes", person.id, person.name)
        emailed = mail_status(db)["configured"] and bool(link_base()) and not person.closed_at
        if emailed:
            mails.queue_changes(db, person, email, note, actor)
        return {**person_row(person, now()), "emailed": emailed}


@router.delete("/people/{person_id}")
def person_delete(request: Request, person_id: str, background: BackgroundTasks, actor=Depends(require_admin)):
    """Remove someone and everything they gave us: answers, documents, messages, emails and history."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        name = person.name
        for model in (OnboardingSession, OnboardingFile, OnboardingMessage, OnboardingEvent):
            db.execute(delete(model).where(model.person_id == person_id))
        mails.forget_emails(db, person_id)
        db.delete(person)
        audit(db, actor, "onboarding.delete", person_id, f"{name}: answers and documents deleted")
    background.add_task(files.remove_person, person_id)
    return {"ok": True}


@router.get("/people/{person_id}/form.pdf")
def person_pdf(request: Request, person_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        person = _get(db, person_id)
        pdf = _pdf(db, person, person_files(db, person.id))
    _log_download(request, actor, [person], "Form (PDF)", f"Form of {person.name}", subject=person.id)
    name = f"walkwel-joining-form-{files.slug(person.name)}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/files/{file_id}")
def document(request: Request, file_id: str, download: bool = False, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        row = db.get(OnboardingFile, file_id)
        if row is None:
            raise HTTPException(404, "This document is no longer here")
        person = _get(db, row.person_id, lock=True)
        record(db, person, "downloaded" if download else "viewed", row.name, actor=_actor_name(db, actor))
    return file_response(row, download=download)


# ---------------------------------------------------------------- questions

@router.get("/questions")
def questions(request: Request, actor=Depends(require_admin)):
    """Every conversation, those waiting for an answer first."""
    timestamp = now()
    with request.app.state.platform.sessions() as db:
        people = db.scalars(select(OnboardingPerson).where(OnboardingPerson.question_status != "")).all()
        unread = _unread(db)
        order = {"open": 0, "answered": 1, "closed": 2}
        people.sort(key=lambda p: (order.get(p.question_status, 3), -(p.question_at or 0)))
        grouped: dict[str, list] = {p.id: [] for p in people}
        for message in db.scalars(select(OnboardingMessage).where(OnboardingMessage.person_id.in_(list(grouped)))
                                  .order_by(OnboardingMessage.created_at, OnboardingMessage.id)):
            grouped[message.person_id].append({"id": message.id, "sender": message.sender, "author": message.author, "body": message.body,
                                               "created_at": message.created_at, "read": message.read_at is not None})
        return {"threads": [{**person_row(p, timestamp, unread.get(p.id, 0)), "messages": grouped[p.id]} for p in people]}


@router.post("/people/{person_id}/messages", status_code=201)
def reply(request: Request, person_id: str, body: ReplyBody, actor=Depends(require_admin)):
    message = forms.tidy(body.body, MESSAGE_MAX + 1, lines=True)
    if not message:
        raise HTTPException(422, "Write a reply first.")
    if len(message) > MESSAGE_MAX:
        raise HTTPException(422, f"Keep your reply under {MESSAGE_MAX:,} characters.")
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        who = _actor_name(db, actor)
        db.add(OnboardingMessage(person_id=person.id, sender="hr", author=who, body=message))
        _mark_read(db, person.id)
        person.question_status, person.question_at = "answered", now()
        record(db, person, "replied", actor=who)
        email, _ = content.read(db, "email")
        emailed = mail_status(db)["configured"] and bool(link_base())
        if emailed:
            mails.queue_reply(db, person, email, message, actor)
        db.flush()
        return {"messages": messages_view(db, person.id, authors=True), "emailed": emailed}


def _mark_read(db, person_id: str) -> None:
    db.execute(update(OnboardingMessage).where(OnboardingMessage.person_id == person_id, OnboardingMessage.sender == "candidate",
                                               OnboardingMessage.read_at.is_(None)).values(read_at=now()))


@router.post("/people/{person_id}/messages/read")
def mark_read(request: Request, person_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        _mark_read(db, _get(db, person_id).id)
        return {"ok": True}


@router.post("/people/{person_id}/messages/{action}")
def question_state(request: Request, person_id: str, action: Literal["close", "reopen"], actor=Depends(require_admin)):
    """Settle a conversation that needs no reply, or put it back on the list."""
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        person = _get(db, person_id, lock=True)
        if not person.question_status:
            raise HTTPException(409, "This person hasn't asked anything yet.")
        person.question_status = "closed" if action == "close" else "open"
        _mark_read(db, person.id)
        record(db, person, "question_closed" if action == "close" else "question_reopened", actor=_actor_name(db, actor))
        return {"question_status": person.question_status}
