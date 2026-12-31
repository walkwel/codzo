"""Relational platform state. PostgreSQL is recommended for multi-process deployment."""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from sqlalchemy import (Boolean, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, create_engine, event, inspect,
                        select, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


SCHEMA_VERSION = 3


def uid() -> str:
    return uuid.uuid4().hex


def now() -> float:
    return time.time()


class Base(DeclarativeBase):
    pass


class SchemaVersion(Base):
    __tablename__ = "platform_schema_version"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer)


class Admin(Base):
    __tablename__ = "platform_admins"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)


class Assessment(Base):
    __tablename__ = "platform_assessments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    allow_written: Mapped[bool] = mapped_column(Boolean, default=False)
    written_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    join_code: Mapped[str] = mapped_column(String(32), unique=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=90)
    starts_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    ends_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    sets: Mapped[list] = mapped_column(JSON, default=list)
    snapshots: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    # Version 3: ordered rounds, secure-window policy and the admin-managed ready page.
    # An empty ``rounds`` means the original single coding round that starts at join.
    rounds: Mapped[dict] = mapped_column(JSON, default=dict)
    proctoring: Mapped[dict] = mapped_column(JSON, default=dict)
    ready_page: Mapped[dict] = mapped_column(JSON, default=dict)
    # Who can join: "open" (anyone with the code) or "invite_only" (emails on the
    # assessment's invitation list). Additive: older releases ignore both columns.
    access: Mapped[str] = mapped_column(String(16), default="open", server_default="open")
    # The invitation email ({"subject", "body"}); empty means the default message.
    invitation_message: Mapped[dict] = mapped_column(JSON, default=dict)


class AssessmentCopyRequest(Base):
    """A retry returns its original destination, even after the source is removed."""
    __tablename__ = "platform_assessment_copy_requests"
    source_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    destination_id: Mapped[str] = mapped_column(String(32))


class Candidate(Base):
    __tablename__ = "platform_candidates"
    __table_args__ = (UniqueConstraint("assessment_id", "roll_number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    roll_number: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(120))
    course: Mapped[str] = mapped_column(String(120))
    # Contact details given at sign-in. Attempts that predate them hold an empty string.
    phone: Mapped[str] = mapped_column(String(32), default="", server_default="")
    email: Mapped[str] = mapped_column(String(254), default="", server_default="")
    pin_hash: Mapped[str] = mapped_column(Text)
    set_name: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[float] = mapped_column(Float, default=now)
    deadline: Mapped[float] = mapped_column(Float)
    finalized_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String(30), nullable=True)
    written_locked_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_decision: Mapped[str] = mapped_column(String(20), default="pending")
    review_note: Mapped[str] = mapped_column(Text, default="")
    # Version 3. ``attempt_state`` is NULL for attempts that use the original flow.
    joined_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempt_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The address the candidate signed in from; empty for attempts that predate it.
    join_ip: Mapped[str] = mapped_column(String(64), default="", server_default="")
    # Original flow only: time the attempt spent finished before a reopen, so the time
    # used leaves it out (multi-round attempts keep this per round in ``attempt_state``).
    paused_seconds: Mapped[float] = mapped_column(Float, default=0, server_default="0")


class LoginSession(Base):
    __tablename__ = "platform_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[str] = mapped_column(String(32), index=True)
    expires_at: Mapped[float] = mapped_column(Float, index=True)


class Draft(Base):
    __tablename__ = "platform_drafts"
    __table_args__ = (UniqueConstraint("candidate_id", "problem_id", "language"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    problem_id: Mapped[str] = mapped_column(String(100))
    language: Mapped[str] = mapped_column(String(12))
    code: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class Submission(Base):
    __tablename__ = "platform_submissions"
    __table_args__ = (UniqueConstraint("candidate_id", "idempotency_key"), Index("platform_queue_idx", "status", "created_at"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    problem_id: Mapped[str] = mapped_column(String(100))
    language: Mapped[str] = mapped_column(String(12))
    code: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(12), default="code")
    idempotency_key: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    completed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Administrator-only failure detail (provider status, validation reason). Never
    # returned to candidates, who only see the deliberately generic ``error``.
    diagnostic: Mapped[str | None] = mapped_column(Text, nullable=True)


class ResponseChoice(Base):
    """A problem's submitted answers; drafts and sample runs never change it.

    ``kind``/``submission_id`` is the latest answer of either kind. The latest code and the
    latest written approach are both evaluated: ``code_submission_id`` and
    ``written_submission_id`` (NULL in rows written before both were kept, which then
    count ``submission_id`` alone; see router.counted_ids)."""
    __tablename__ = "platform_response_choices"
    __table_args__ = (UniqueConstraint("candidate_id", "problem_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    problem_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(12))
    submission_id: Mapped[str] = mapped_column(ForeignKey("platform_submissions.id"))
    code_submission_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    written_submission_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class IntegrityEvent(Base):
    __tablename__ = "platform_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    severity: Mapped[str] = mapped_column(String(10), default="info")
    round: Mapped[str | None] = mapped_column(String(16), nullable=True)


class AptitudeQuestion(Base):
    """A reusable multiple-choice question: four options and one correct answer."""
    __tablename__ = "platform_aptitude_questions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    category: Mapped[str] = mapped_column(String(60), default="General")
    difficulty: Mapped[str] = mapped_column(String(10), default="Medium")
    prompt: Mapped[str] = mapped_column(Text)
    image: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[list] = mapped_column(JSON)
    correct_index: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    marks: Mapped[float] = mapped_column(Float, default=1)
    lock_options: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class AptitudeSnapshot(Base):
    """Published, immutable copy of a question (including its answer key)."""
    __tablename__ = "platform_aptitude_snapshots"
    __table_args__ = (UniqueConstraint("assessment_id", "question_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    question_id: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON)


class AptitudeAnswer(Base):
    __tablename__ = "platform_aptitude_answers"
    __table_args__ = (UniqueConstraint("candidate_id", "question_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    question_id: Mapped[str] = mapped_column(String(32))
    # Original (unshuffled) option index; NULL when cleared or only visited.
    choice: Mapped[int | None] = mapped_column(Integer, nullable=True)
    marked: Mapped[bool] = mapped_column(Boolean, default=False)
    visited_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    answered_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    changes: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[float] = mapped_column(Float, default=now)
    # Reported by the candidate's browser as running totals (the larger value is kept): seconds
    # the question was on screen, seconds spent outside the exam window while it was open, and
    # how many times it was opened. They never affect the answer or the score.
    seconds_on: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    seconds_away: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    visits: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Presence(Base):
    """Latest secure-window heartbeat; one row per candidate, kept off the Candidate lock."""
    __tablename__ = "platform_presence"
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(String(32), index=True)
    last_seen: Mapped[float] = mapped_column(Float, default=now, index=True)
    client_id: Mapped[str] = mapped_column(String(64), default="")
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    # Every distinct address seen during the attempt, oldest first (``ip`` is the latest).
    ips: Mapped[list] = mapped_column(JSON, default=list)
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    live_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class ProctorMedia(Base):
    __tablename__ = "platform_proctor_media"
    __table_args__ = (Index("ix_platform_proctor_media_compressed", "compressed_at", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    assessment_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    round: Mapped[str | None] = mapped_column(String(16), nullable=True)
    path: Mapped[str] = mapped_column(String(300))
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float, default=now, index=True)
    # Background compression (media_compaction): when this snapshot was processed,
    # and its size before. NULL means not processed yet; a snapshot not worth
    # re-encoding is marked too, with ``original_size == size``.
    compressed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_size: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MaintenanceTask(Base):
    """Shared state of a background maintenance task (one row per task), so several
    API processes agree on its schedule, run it one at a time (lease) and stop it
    for good when it fails (halted, until an administrator resumes it)."""
    __tablename__ = "platform_maintenance"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    halted_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    halted_reason: Mapped[str] = mapped_column(Text, default="")
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    next_run_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_started_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_result: Mapped[dict] = mapped_column(JSON, default=dict)
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class CameraExemption(Base):
    """A roll number allowed, before joining, to start a camera-required assessment
    without a camera (a lab row with no webcams). Joining moves the allowance onto
    the candidate's attempt and deletes this row."""
    __tablename__ = "platform_camera_exemptions"
    __table_args__ = (UniqueConstraint("assessment_id", "roll_number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    roll_number: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)


class Invitation(Base):
    """A student on an assessment's invitation list, keyed by email (stored lowercased).

    ``email_status`` mirrors the latest invitation email: not_sent, queued, sent or failed.
    ``candidate_id`` is set when the student joins with this email."""
    __tablename__ = "platform_invitations"
    __table_args__ = (UniqueConstraint("assessment_id", "email"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    email: Mapped[str] = mapped_column(String(254))
    name: Mapped[str] = mapped_column(String(120))
    roll_number: Mapped[str] = mapped_column(String(80), default="")
    course: Mapped[str] = mapped_column(String(120), default="")
    candidate_id: Mapped[str | None] = mapped_column(ForeignKey("platform_candidates.id"), nullable=True, index=True)
    joined_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    email_status: Mapped[str] = mapped_column(String(12), default="not_sent")
    email_error: Mapped[str] = mapped_column(Text, default="")
    email_sent_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    emails_sent: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class OutboundEmail(Base):
    """One queued email (the outbox), sent by the worker at a shared per-minute pace.

    The message is rendered when it is queued, so later template edits never change an
    email already on its way. status: queued, sending, sent, failed or cancelled."""
    __tablename__ = "platform_outbound_emails"
    __table_args__ = (Index("ix_platform_outbound_emails_due", "status", "next_attempt_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # invitation | test | onboarding (link, reminder) | onboarding_code | onboarding_note
    kind: Mapped[str] = mapped_column(String(16), default="invitation")
    assessment_id: Mapped[str | None] = mapped_column(ForeignKey("platform_assessments.id"), nullable=True, index=True)
    invitation_id: Mapped[str | None] = mapped_column(ForeignKey("platform_invitations.id"), nullable=True, index=True)
    to_address: Mapped[str] = mapped_column(String(254))
    to_name: Mapped[str] = mapped_column(String(120), default="")
    subject: Mapped[str] = mapped_column(String(300))
    text_body: Mapped[str] = mapped_column(Text)
    html_body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[float] = mapped_column(Float, default=now)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    sent_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Onboarding emails: whose they are, and their own sender name and reply address ("" uses
    # the Email settings page's).
    onboarding_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    from_name: Mapped[str] = mapped_column(String(120), default="")
    reply_to: Mapped[str] = mapped_column(String(254), default="")


class MailSettings(Base):
    """The email settings administrators manage on the Email settings page (one row,
    id "default"); the worker reads them before each batch, so a change needs no restart.

    smtp_password and client_secret are stored sealed (secret_box) and never sent to a
    browser. ``version`` counts saves, so two administrators editing at once can't
    overwrite each other unawares."""
    __tablename__ = "platform_mail_settings"
    id: Mapped[str] = mapped_column(String(16), primary_key=True, default="default")
    provider: Mapped[str] = mapped_column(String(16), default="")  # "" (off) | smtp | microsoft365
    sender: Mapped[str] = mapped_column(String(254), default="")
    sender_name: Mapped[str] = mapped_column(String(120), default="")
    reply_to: Mapped[str] = mapped_column(String(254), default="")
    per_minute: Mapped[int] = mapped_column(Integer, default=30)
    smtp_host: Mapped[str] = mapped_column(String(253), default="")
    smtp_port: Mapped[int] = mapped_column(Integer, default=587)
    smtp_security: Mapped[str] = mapped_column(String(10), default="starttls")
    smtp_username: Mapped[str] = mapped_column(String(254), default="")
    smtp_password: Mapped[str] = mapped_column(Text, default="")
    tenant_id: Mapped[str] = mapped_column(String(100), default="")
    client_id: Mapped[str] = mapped_column(String(100), default="")
    client_secret: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=0)
    updated_by: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class ResumeRequest(Base):
    __tablename__ = "platform_resume_requests"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    assessment_id: Mapped[str] = mapped_column(String(32), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    decided_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CandidateMessage(Base):
    __tablename__ = "platform_candidate_messages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("platform_candidates.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="warning")
    text: Mapped[str] = mapped_column(String(1000))
    sender_id: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    acknowledged_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class Audit(Base):
    __tablename__ = "platform_audit"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    actor_id: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(80))
    subject_id: Mapped[str] = mapped_column(String(100), default="")
    detail: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)


class ImportedProblem(Base):
    __tablename__ = "platform_imported_problems"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(Float, default=now)


class ProblemEdit(Base):
    """An administrator's edited version of a bank problem (problem studio).

    The original (installed library files or the imported pack) is never modified,
    so an edit can always be undone by deleting this row. ``payload`` is a complete
    canonical pack; an edit of a library problem may keep hidden tests as
    ``{"name", "library": <file stem>}`` references to its installed test files.
    Published assessments are unaffected: they judge their own frozen snapshot.
    """
    __tablename__ = "platform_problem_edits"
    problem_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    updated_at: Mapped[float] = mapped_column(Float, default=now)
    updated_by: Mapped[str] = mapped_column(String(32), default="")


class ProblemState(Base):
    """Whether a coding test library problem is archived or deleted.

    Library problems without a row are active. Built-in problems are installed files, so
    deleting one keeps a row with ``deleted_at`` set and it is never listed again; deleting
    an imported problem removes its pack and this row together.
    """
    __tablename__ = "platform_problem_states"
    problem_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    deleted_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, default=now)


def maintenance_state(db, name: str) -> MaintenanceTask:
    """The task's shared state row, created on first use and locked for this transaction."""
    state = db.scalar(select(MaintenanceTask).where(MaintenanceTask.name == name).with_for_update())
    if state is None:
        from sqlalchemy.dialects.postgresql import insert as postgres_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        insert = sqlite_insert if db.bind.dialect.name == "sqlite" else postgres_insert
        db.execute(insert(MaintenanceTask).values(name=name, enabled=True, halted_reason="", last_result={}, totals={},
                                                  updated_at=now()).on_conflict_do_nothing(index_elements=["name"]))
        state = db.scalar(select(MaintenanceTask).where(MaintenanceTask.name == name).with_for_update())
    return state


class ProblemSnapshot(Base):
    __tablename__ = "platform_problem_snapshots"
    __table_args__ = (UniqueConstraint("assessment_id", "problem_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("platform_assessments.id"), index=True)
    problem_id: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON)


class Throttle(Base):
    __tablename__ = "platform_throttles"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    window: Mapped[int] = mapped_column(Integer)
    count: Mapped[int] = mapped_column(Integer, default=0)


class OnboardingConfig(Base):
    """What the HR team customises for onboarding, one row per part (onboarding_content.PARTS:
    the form, the emails, the ending page, the company brief, the joining day, the options). A
    part nobody has saved yet has no row and uses the built-in default. ``version`` counts saves,
    so two administrators editing at once can't overwrite each other unawares."""
    __tablename__ = "platform_onboarding_config"
    key: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=0)
    updated_by: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[float] = mapped_column(Float, default=now)


class OnboardingPerson(Base):
    """One person HR has started onboarding: their link, sign-in code and joining form.

    Name, email and phone are copied from the candidate, so deleting the assessment leaves
    onboarding untouched. ``answers`` is sealed JSON (secret_box); documents are
    OnboardingFile rows. ``form_snapshot`` keeps the form exactly as it was when submitted."""
    __tablename__ = "platform_onboarding_people"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token: Mapped[str] = mapped_column(Text)  # sealed: only used to write the link again
    candidate_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    assessment_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assessment_title: Mapped[str] = mapped_column(String(160), default="")
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    phone: Mapped[str] = mapped_column(String(32), default="")
    roll_number: Mapped[str] = mapped_column(String(80), default="")
    course: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(16), default="invited", index=True)  # invited | in_progress | submitted | changes | approved
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    updated_at: Mapped[float] = mapped_column(Float, default=now)
    # The link and its email
    expires_at: Mapped[float] = mapped_column(Float)
    closed_at: Mapped[float | None] = mapped_column(Float, nullable=True)  # HR switched the link off
    email_status: Mapped[str] = mapped_column(String(12), default="not_sent")  # not_sent | queued | sent | failed
    email_error: Mapped[str] = mapped_column(Text, default="")
    email_sent_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    emails_sent: Mapped[int] = mapped_column(Integer, default=0)
    # Signing in: the one-time code (only its keyed hash) and the limits on guessing
    code_hash: Mapped[str] = mapped_column(String(64), default="")
    code_expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    code_sent_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    code_tries: Mapped[int] = mapped_column(Integer, default=0)
    limits: Mapped[dict] = mapped_column(JSON, default=dict)  # {"codes"|"wrong"|"details": [window start, count]}
    locked_until: Mapped[float | None] = mapped_column(Float, nullable=True)
    opened_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_active_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The form
    answers: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    progress: Mapped[dict] = mapped_column(JSON, default=dict)  # {"done": n, "total": n}
    form_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    form_version: Mapped[int] = mapped_column(Integer, default=0)
    submitted_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    submitted_ip: Mapped[str] = mapped_column(String(64), default="")
    submissions: Mapped[int] = mapped_column(Integer, default=0)
    # The HR team's side
    seen_at: Mapped[float | None] = mapped_column(Float, nullable=True)  # last time HR opened this person
    changes_note: Mapped[str] = mapped_column(Text, default="")  # what to correct, shown to the candidate
    note: Mapped[str] = mapped_column(Text, default="")  # private
    approved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_by: Mapped[str] = mapped_column(String(32), default="")
    question_status: Mapped[str] = mapped_column(String(10), default="")  # "" | open | answered | closed
    question_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class OnboardingSession(Base):
    """A verified candidate's browser: separate from assessment and administrator sessions."""
    __tablename__ = "platform_onboarding_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("platform_onboarding_people.id"), index=True)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    seen_at: Mapped[float] = mapped_column(Float, default=now)
    expires_at: Mapped[float] = mapped_column(Float)


class OnboardingFile(Base):
    """A document a candidate uploaded, stored (sealed) under the media folder."""
    __tablename__ = "platform_onboarding_files"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    person_id: Mapped[str] = mapped_column(ForeignKey("platform_onboarding_people.id"), index=True)
    field_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(8))  # pdf | jpg | png | doc | docx, from the file's own content
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float, default=now)


class OnboardingMessage(Base):
    """One message between a candidate and the HR team."""
    __tablename__ = "platform_onboarding_messages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    person_id: Mapped[str] = mapped_column(ForeignKey("platform_onboarding_people.id"), index=True)
    sender: Mapped[str] = mapped_column(String(10))  # candidate | hr
    author: Mapped[str] = mapped_column(String(120), default="")  # the administrator, never shown to the candidate
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    read_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class OnboardingEvent(Base):
    """The timeline HR sees for one person: links sent, sign-ins, uploads, downloads…"""
    __tablename__ = "platform_onboarding_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    person_id: Mapped[str] = mapped_column(ForeignKey("platform_onboarding_people.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(120), default="")  # an administrator's name; "" = the candidate
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[float] = mapped_column(Float, default=now)


def _pool_setting(name: str, default: int, *, minimum: int) -> int:
    """A whole-number pool setting from the environment; anything invalid keeps the default."""
    try:
        value = int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default
    return value if value >= minimum else default


class Database:
    def __init__(self, url: str | None = None):
        url = url or os.getenv("CODZO_DATABASE_URL") or os.getenv("DATABASE_URL") or "sqlite:///./data/walkwel.db"
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        sqlite = url.startswith("sqlite")
        if sqlite and ":memory:" not in url:
            db_path = url.split("///", 1)[-1]
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}} if sqlite else {
            # Per process: with several API workers, workers x (size + overflow) plus the
            # evaluation worker's pool must stay under PostgreSQL's max_connections.
            "pool_size": _pool_setting("CODZO_DB_POOL_SIZE", 12, minimum=1),
            "max_overflow": _pool_setting("CODZO_DB_MAX_OVERFLOW", 12, minimum=0), "pool_pre_ping": True}
        if sqlite and ":memory:" in url:
            from sqlalchemy.pool import StaticPool
            kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **kwargs)
        self.is_sqlite = sqlite
        if sqlite:
            @event.listens_for(self.engine, "connect")
            def configure(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA busy_timeout=30000")
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    def initialize(self):
        # Serialize schema setup and the additive migration under the same lock.
        # Existing compiler installations have no platform tables and start at v1.
        with self.engine.begin() as connection:
            if self.is_sqlite:
                connection.execute(text("BEGIN IMMEDIATE"))
            else:
                connection.execute(text("SELECT pg_advisory_xact_lock(864202610)"))
            Base.metadata.create_all(connection)
            version = connection.execute(text("SELECT version FROM platform_schema_version WHERE id = 1")).scalar()
            if version is not None and version > SCHEMA_VERSION:
                raise RuntimeError("The platform database was created by a newer application version")
            # Upgrade databases created during the initial core-platform rollout;
            # this only adds columns and preserves all candidate work and marks.
            columns = {c["name"] for c in inspect(connection).get_columns("platform_candidates")}
            if "review_decision" not in columns:
                connection.execute(text("ALTER TABLE platform_candidates ADD COLUMN review_decision VARCHAR(20) NOT NULL DEFAULT 'pending'"))
            if "review_note" not in columns:
                connection.execute(text("ALTER TABLE platform_candidates ADD COLUMN review_note TEXT NOT NULL DEFAULT ''"))
            if "written_locked_at" not in columns:
                connection.execute(text("ALTER TABLE platform_candidates ADD COLUMN written_locked_at FLOAT"))
            assessment_columns = {c["name"] for c in inspect(connection).get_columns("platform_assessments")}
            if "allow_written" not in assessment_columns:
                connection.execute(text("ALTER TABLE platform_assessments ADD COLUMN allow_written BOOLEAN NOT NULL DEFAULT FALSE"))
            if "written_policy" not in assessment_columns:
                connection.execute(text("ALTER TABLE platform_assessments ADD COLUMN written_policy JSON NOT NULL DEFAULT '{}'"))
            submission_columns = {c["name"] for c in inspect(connection).get_columns("platform_submissions")}
            if "kind" not in submission_columns:
                connection.execute(text("ALTER TABLE platform_submissions ADD COLUMN kind VARCHAR(12) NOT NULL DEFAULT 'code'"))
            # Version 3 (rounds, aptitude, secure window). New tables are created by
            # create_all above; existing tables only gain nullable/defaulted columns.
            additions = {
                "platform_assessments": {"rounds": "JSON NOT NULL DEFAULT '{}'", "proctoring": "JSON NOT NULL DEFAULT '{}'",
                                         "ready_page": "JSON NOT NULL DEFAULT '{}'",
                                         # Invitation lists (additive: older releases ignore them and keep codes open).
                                         "access": "VARCHAR(16) NOT NULL DEFAULT 'open'",
                                         "invitation_message": "JSON NOT NULL DEFAULT '{}'"},
                # Candidate contact details: additive and defaulted, so older releases simply ignore them.
                "platform_candidates": {"joined_at": "FLOAT", "attempt_state": "JSON",
                                        "phone": "VARCHAR(32) NOT NULL DEFAULT ''", "email": "VARCHAR(254) NOT NULL DEFAULT ''",
                                        # Sign-in address and paused time (additive; older releases ignore them).
                                        "join_ip": "VARCHAR(64) NOT NULL DEFAULT ''", "paused_seconds": "FLOAT NOT NULL DEFAULT 0"},
                # Time per aptitude question, reported by the browser (never used for scoring).
                "platform_aptitude_answers": {"seconds_on": "FLOAT NOT NULL DEFAULT 0", "seconds_away": "FLOAT NOT NULL DEFAULT 0",
                                              "visits": "INTEGER NOT NULL DEFAULT 0"},
                # Every address seen during an attempt.
                "platform_presence": {"ips": "JSON NOT NULL DEFAULT '[]'"},
                "platform_submissions": {"diagnostic": "TEXT"},
                # The latest code and the latest written approach of a problem (nullable: older rows
                # and older releases use kind/submission_id alone).
                "platform_response_choices": {"code_submission_id": "VARCHAR(32)", "written_submission_id": "VARCHAR(32)"},
                "platform_events": {"severity": "VARCHAR(10) NOT NULL DEFAULT 'info'", "round": "VARCHAR(16)"},
                # Onboarding emails (additive: older releases send them like any other email).
                "platform_outbound_emails": {"onboarding_id": "VARCHAR(32)", "from_name": "VARCHAR(120) NOT NULL DEFAULT ''",
                                             "reply_to": "VARCHAR(254) NOT NULL DEFAULT ''"},
                # Background snapshot compression (nullable: older releases simply ignore them).
                "platform_proctor_media": {"compressed_at": "FLOAT", "original_size": "INTEGER"},
            }
            for table, columns in additions.items():
                present = {c["name"] for c in inspect(connection).get_columns(table)}
                for name, definition in columns.items():
                    if name not in present:
                        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))
            # New databases get it from the model; existing ones once their columns exist.
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_platform_proctor_media_compressed "
                                    "ON platform_proctor_media (compressed_at, created_at)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_platform_outbound_emails_onboarding_id "
                                    "ON platform_outbound_emails (onboarding_id)"))
            if version is None:
                connection.execute(text(f"INSERT INTO platform_schema_version (id, version) VALUES (1, {SCHEMA_VERSION})"))
            elif version < SCHEMA_VERSION:
                connection.execute(text(f"UPDATE platform_schema_version SET version = {SCHEMA_VERSION} WHERE id = 1"))

    def close(self):
        self.engine.dispose()
