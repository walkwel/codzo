"""The Email settings page (administrator API): which service sends invitation emails,
the sender, the pace and the sign-in details. They live in the database, so the
placement team can change them without touching the server, and the worker picks up a
change before its next batch.

A password or client secret is write-only: the page only learns whether one is saved.
Sending ``null`` keeps the saved one, ``""`` removes it. Each save carries the version it
edited, so two administrators editing at once can't overwrite each other unawares, and
is audited by setting name (never a secret's value).
"""
from __future__ import annotations

import html
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from .database import Admin, MailSettings, OutboundEmail, now
from .invite_csv import normal_email
from .mail import (DEFAULT_SENDER_NAME, DEFAULTS, FIELD_LABELS, PER_MINUTE_MAX, SECRET_FIELDS, SECRET_MAX, SETTINGS_ID,
                   MailError, check_connection, config_from, format_time, mail_status, resume, settings_problems,
                   stored_settings)
from .router import audit, email_problem
from .secret_box import can_seal, is_sealed, seal
from .security import require_admin, throttle

router = APIRouter(prefix="/api/platform")

TEXT_FIELDS = ("sender", "sender_name", "reply_to", "smtp_host", "smtp_username", "tenant_id", "client_id")


class SettingsBody(BaseModel):
    # Not StrictModel, which strips every string: a password may start or end with a space.
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    provider: Literal["", "smtp", "microsoft365"] = ""
    sender: str = Field(default="", max_length=254)
    sender_name: str = Field(default="", max_length=120)
    reply_to: str = Field(default="", max_length=254)
    per_minute: int = Field(default=30, ge=-(2**31), le=2**31 - 1)  # the range is checked with the other settings
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: int = Field(default=587, ge=-(2**31), le=2**31 - 1)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = Field(default="", max_length=254)
    smtp_password: str | None = Field(default=None, max_length=SECRET_MAX)  # None keeps the saved one; "" removes it
    tenant_id: str = Field(default="", max_length=100)
    client_id: str = Field(default="", max_length=100)
    client_secret: str | None = Field(default=None, max_length=SECRET_MAX)

    @field_validator(*TEXT_FIELDS)
    @classmethod
    def tidy(cls, value: str) -> str:
        return value.strip()

    @field_validator("sender", "reply_to", "smtp_host")
    @classmethod
    def lowercase(cls, value: str) -> str:
        return normal_email(value) if "@" in value else value.lower()


class TestEmailBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    to: str = Field(max_length=254)

    @field_validator("to")
    @classmethod
    def valid_to(cls, value: str) -> str:
        value = normal_email(value)
        if problem := email_problem(value):
            raise PydanticCustomError("email", "{problem}", {"problem": problem})
        return value


def _begin(request, db):
    if request.app.state.platform.is_sqlite:
        db.execute(text("BEGIN IMMEDIATE"))


def _merged(body: SettingsBody, saved: dict) -> dict:
    """The settings as they would be saved: the form, plus the saved secrets it keeps."""
    values = body.model_dump(exclude={"version"})
    if values["smtp_password"] is None:
        # Clearing the username means a server without sign-in: its password goes too.
        values["smtp_password"] = saved["smtp_password"] if values["smtp_username"] else ""
    if values["client_secret"] is None:
        values["client_secret"] = saved["client_secret"]
    return values


def _refuse(problems: dict[str, str]):
    first = next(name for name in DEFAULTS if name in problems)
    raise HTTPException(422, {"message": f"{FIELD_LABELS[first]}: {problems[first]}", "fields": problems})


def _changes(before: dict, after: dict) -> list[str]:
    changed = []
    for name, label in FIELD_LABELS.items():
        if before[name] == after[name]:
            continue
        if name == "provider":
            changed.append(f"{label} ({before[name] or 'off'} → {after[name] or 'off'})")
        elif name in SECRET_FIELDS:
            changed.append(f"{label} {'removed' if not after[name] else 'changed'}")
        else:
            changed.append(label)
    return changed


def _view(db) -> dict:
    row = db.get(MailSettings, SETTINGS_ID)
    values, unreadable = stored_settings(row)
    config = config_from(values, unreadable)
    stored = {name: (getattr(row, name) or "") if row else "" for name in SECRET_FIELDS}
    editor = db.get(Admin, row.updated_by) if row and row.updated_by else None
    pending = db.scalar(select(func.count()).select_from(OutboundEmail).where(OutboundEmail.status.in_(("queued", "sending")))) or 0
    tests = db.scalars(select(OutboundEmail).where(OutboundEmail.kind == "test", OutboundEmail.assessment_id.is_(None))
                       .order_by(OutboundEmail.created_at.desc()).limit(3)).all()
    return {
        "settings": {name: value for name, value in values.items() if name not in SECRET_FIELDS},
        # Never the secret itself: only whether one is saved, and how.
        "secrets": {name: {"saved": bool(stored[name]), "encrypted": is_sealed(stored[name]), "unreadable": name in unreadable}
                    for name in SECRET_FIELDS},
        "version": row.version if row else 0,
        "updated_at": row.updated_at if row else None,
        "updated_by": (editor.username if editor else row.updated_by) if row and row.updated_by else "",
        "encryption": can_seal(),
        "default_sender_name": DEFAULT_SENDER_NAME,
        "per_minute_max": PER_MINUTE_MAX,
        "status": mail_status(db, config),
        "queue": {"pending": pending},
        "tests": [{"id": t.id, "to": t.to_address, "status": t.status, "error": t.last_error, "created_at": t.created_at,
                   "sent_at": t.sent_at} for t in tests],
    }


@router.get("/admin/mail-settings")
def settings_get(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return _view(db)


@router.put("/admin/mail-settings")
def settings_save(request: Request, body: SettingsBody, actor=Depends(require_admin)):
    database = request.app.state.platform
    try:
        with database.sessions.begin() as db:
            _begin(request, db)
            row = db.get(MailSettings, SETTINGS_ID, with_for_update=True)
            if body.version != (row.version if row else 0):
                raise HTTPException(409, "Someone else saved the email settings while you were editing. Reload to see "
                                         "their changes, then make yours again.")
            saved, unreadable = stored_settings(row)
            values = _merged(body, saved)
            if problems := settings_problems(values):
                _refuse(problems)
            before = config_from(saved, unreadable).fingerprint()
            changed = _changes(saved, values)
            if row is None:
                row = MailSettings(id=SETTINGS_ID, version=0)
                db.add(row)
            for name in DEFAULTS:
                # Every save seals the secrets again, with the server's current key.
                setattr(row, name, seal(values[name]) if name in SECRET_FIELDS else values[name])
            row.version = (row.version or 0) + 1
            row.updated_by, row.updated_at = actor, now()
            audit(db, actor, "mail.settings", SETTINGS_ID, ("Changed " + ", ".join(changed)) if changed else "Saved unchanged")
            settings_changed = config_from(values).fingerprint() != before
    except IntegrityError:  # two first saves at once: the other one won
        raise HTTPException(409, "Someone else saved the email settings while you were editing. Reload to see their "
                                 "changes, then make yours again.") from None
    if settings_changed:
        resume(database, reason="email settings changed")  # a stop caused by the old settings no longer applies
    with database.sessions() as db:
        return _view(db)


@router.post("/admin/mail-settings/check")
def settings_check(request: Request, body: SettingsBody, actor=Depends(require_admin)):
    """Sign in with the settings on the form (saved or not); nothing is sent or saved."""
    with request.app.state.platform.sessions() as db:
        saved, _ = stored_settings(db.get(MailSettings, SETTINGS_ID))
    values = _merged(body, saved)
    if not values["provider"]:
        raise HTTPException(422, {"message": "Choose SMTP or Microsoft 365 first.", "fields": {"provider": "Choose SMTP or Microsoft 365."}})
    if problems := settings_problems(values):
        _refuse(problems)
    throttle(request, "mail_settings_check", 20, 600)  # each check opens a connection to the mail service
    try:
        return {"ok": True, "message": check_connection(config_from(values))}
    except MailError as exc:
        return {"ok": False, "message": exc.message.replace(" Retrying shortly.", "")}


@router.post("/admin/mail-settings/test", status_code=202)
def settings_test_email(request: Request, body: TestEmailBody, actor=Depends(require_admin)):
    """Queue a short test email with the saved settings; the page follows it to sent or failed."""
    throttle(request, "mail_settings_test_email", 20, 3600)
    with request.app.state.platform.sessions.begin() as db:
        _begin(request, db)
        values, unreadable = stored_settings(db.get(MailSettings, SETTINGS_ID))
        config = config_from(values, unreadable)
        if not config.configured:
            raise HTTPException(409, config.problem)
        editor = db.get(Admin, actor)
        lines = [f"This is a test email from the Email settings page of {config.sender_name}.",
                 f"It was sent through {config.summary()['provider_label']} from {config.sender}, so invitation emails "
                 "sent the same way should reach this inbox too.",
                 f"Requested by {editor.username if editor else 'an administrator'} on {format_time(now())}."]
        row = OutboundEmail(kind="test", assessment_id=None, to_address=body.to, to_name="",
                            subject=f"[Test] Email settings check from {config.sender_name}"[:300],
                            text_body="\n\n".join(lines), html_body="".join(f"<p>{html.escape(line)}</p>" for line in lines),
                            created_by=actor)
        db.add(row)
        db.flush()
        audit(db, actor, "mail.test", SETTINGS_ID, body.to)
        return {"id": row.id, "to": body.to}
