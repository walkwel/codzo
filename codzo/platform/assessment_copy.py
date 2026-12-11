"""Create an independent assessment draft from the selected parts of another assessment."""
from __future__ import annotations

import hashlib
import json
import secrets
from copy import deepcopy
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import insert, select, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .database import (AptitudeQuestion, AptitudeSnapshot, Assessment, AssessmentCopyRequest, ImportedProblem, Invitation,
                       ProblemState, uid)
from .invitations import MAX_LIST
from .router import StrictModel, assessment_dict, audit, lock_joins
from .security import require_admin

router = APIRouter(prefix="/api/platform")
DEFAULTS = json.loads(Path(__file__).with_name("assessment_defaults.json").read_text(encoding="utf-8"))


class CopyBody(StrictModel):
    title: str = Field(min_length=3, max_length=160)
    settings: bool = True
    questions: bool = False
    students: bool = False
    source_revision: int = Field(ge=1)
    expected_access: Literal["open", "invite_only"] | None = None
    expected_invited_count: int | None = Field(default=None, ge=0)
    request_id: UUID
    # Acknowledges the exact omissions and answer-key warnings shown to this admin.
    reviewed: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def draft_fields(source, body):
    fields = deepcopy(DEFAULTS)
    fields["title"] = body.title
    if body.settings:
        for key in ("description", "instructions", "duration_minutes", "allow_written", "proctoring",
                    "ready_page", "invitation_message", "access"):
            fields[key] = deepcopy(getattr(source, key))
        fields["rounds"] = deepcopy(source.rounds or {})
    elif body.questions:
        # The choices must remain visible with the new assessment's standard timings.
        for kind, config in fields["rounds"].items():
            config["enabled"] = (source.rounds or {}).get(kind, {}).get("enabled", kind == "coding" and not source.rounds)
        fields["rounds"]["aptitude"]["same_for_all_sets"] = (source.rounds or {}).get("aptitude", {}).get("same_for_all_sets", False)
    if body.settings or body.questions:
        fields["sets"] = [{"name": s["name"], "problems": [], "aptitude": []} for s in source.sets] or [
            {"name": "Set A", "problems": [], "aptitude": []}]
    if "aptitude" in fields["rounds"]:
        aptitude = fields["rounds"]["aptitude"]
        aptitude.pop("key_overrides", None)
        aptitude["questions"] = []
    return fields


def copy_questions(db, store, source, fields):
    """Resolve the active lists against the current banks. Keep the first placement of older overlaps."""
    config = (source.rounds or {}).get("aptitude", {})
    shared = config.get("same_for_all_sets", False)
    lists = []
    for original, target in zip(source.sets, fields["sets"]):
        if not source.rounds or source.rounds.get("coding", {}).get("enabled"):
            lists.append(("coding", original["name"], original.get("problems", []), target["problems"]))
        if config.get("enabled") and not shared:
            lists.append(("aptitude", original["name"], original.get("aptitude", []), target["aptitude"]))
    if config.get("enabled") and shared:
        lists.append(("aptitude", "All sets", config.get("questions", []), fields["rounds"]["aptitude"]["questions"]))

    coding_ids = {item["problem_id"] for kind, _, entries, _ in lists if kind == "coding" for item in entries}
    aptitude_ids = sorted({item["question_id"] for kind, _, entries, _ in lists if kind == "aptitude" for item in entries})
    available = set()
    labels = {}
    if coding_ids:
        # An active problem may have no state row yet. On PostgreSQL, hold
        # archive/delete writes until their draft-usage check can see this copy.
        # Concurrent copies can share this lock. SQLite already holds its write lock.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("LOCK TABLE platform_problem_states IN SHARE MODE"))
        imported = set(db.scalars(select(ImportedProblem.id).where(ImportedProblem.id.in_(coding_ids))))
        states = {s.problem_id: s for s in db.scalars(select(ProblemState).where(ProblemState.problem_id.in_(coding_ids)))}
        for pid in coding_ids:
            state = states.get(pid)
            if (pid in store or pid in imported) and not (state and (state.archived or state.deleted_at is not None)):
                available.add(("coding", pid))
            labels["coding", pid] = ((source.snapshots or {}).get(pid) or {}).get("title", pid)
    for start in range(0, len(aptitude_ids), 500):
        batch = aptitude_ids[start:start + 500]
        query = select(AptitudeQuestion.id, AptitudeQuestion.prompt, AptitudeQuestion.archived).where(
            AptitudeQuestion.id.in_(batch)).order_by(AptitudeQuestion.id).with_for_update(read=True)
        for qid, prompt, archived in db.execute(query):
            labels["aptitude", qid] = prompt[:100]
            if not archived:
                available.add(("aptitude", qid))
        missing = [qid for qid in batch if ("aptitude", qid) not in labels]
        if missing:
            snapshots = select(AptitudeSnapshot.question_id, AptitudeSnapshot.payload["prompt"].as_string()).where(
                AptitudeSnapshot.assessment_id == source.id, AptitudeSnapshot.question_id.in_(missing))
            for qid, prompt in db.execute(snapshots):
                labels["aptitude", qid] = (prompt or qid)[:100]

    issues = []
    placements = {}
    for kind, name, entries, target in lists:
        for item in entries:
            qid = item["problem_id" if kind == "coding" else "question_id"]
            key = kind, qid
            issue = {"kind": kind, "id": qid, "set": name, "label": labels.get(key, qid)}
            if key not in available:
                issues.append({**issue, "message": "Omit this archived or removed question."})
            elif key in placements:
                issues.append({**issue, "message": f"Omit this duplicate placement. The question is kept in {placements[key]}."})
            else:
                target.append(deepcopy(item))
                placements[key] = name
                if kind == "aptitude" and qid in (config.get("key_overrides") or {}):
                    issues.append({**issue, "message": "Review the bank answer. This assessment had a scoring correction."})
    return issues


@router.post("/admin/assessments/{assessment_id}/copy", status_code=201)
def copy_assessment(request: Request, assessment_id: str, body: CopyBody, actor=Depends(require_admin)):
    database = request.app.state.platform
    signature = fingerprint(body.model_dump(mode="json"))
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        # Same ordering as enrollment: serialize roster changes, then take a shared
        # source row lock. Existing candidates can continue saving during a copy.
        lock_joins(db, assessment_id)
        receipt = db.get(AssessmentCopyRequest, (assessment_id, actor, body.request_id.hex))
        if receipt:
            if receipt.fingerprint != signature:
                raise HTTPException(409, "This copy request was already used with different choices. Start a new copy.")
            destination = db.get(Assessment, receipt.destination_id)
            if not destination:
                raise HTTPException(410, "The copy created by this request has since been deleted.")
            return assessment_dict(db, destination)
        source = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update(read=True))
        if not source:
            raise HTTPException(404, "Assessment was not found")
        stale = {"kind": "stale_source", "message": "The source assessment changed. Review its latest version."}
        if source.revision != body.source_revision or (body.settings and body.expected_access and source.access != body.expected_access):
            raise HTTPException(409, stale)
        fields = draft_fields(source, body)
        if body.questions:
            issues = copy_questions(db, request.app.state.store, source, fields)
            if issues and fingerprint(issues) != body.reviewed:
                raise HTTPException(409, {"kind": "question_review", "issues": issues, "reviewed": fingerprint(issues)})

        contacts = []
        if body.students:
            contacts = db.execute(select(Invitation.name, Invitation.email, Invitation.roll_number, Invitation.course)
                                  .where(Invitation.assessment_id == source.id)
                                  .order_by(Invitation.created_at, Invitation.email).limit(MAX_LIST + 1)).mappings().all()
            if len(contacts) > MAX_LIST:
                raise HTTPException(422, f"An assessment can invite at most {MAX_LIST:,} students.")
            if body.expected_invited_count is not None and body.expected_invited_count != len(contacts):
                raise HTTPException(409, {**stale, "message": "The source invitation list changed size. Review the new count."})
        destination_id = uid()
        new_assessment = sqlite_insert(Assessment) if database.is_sqlite else postgres_insert(Assessment)
        for _ in range(8):
            statement = new_assessment.values(**fields, id=destination_id, join_code=secrets.token_hex(4).upper())
            db.execute(statement.on_conflict_do_nothing(index_elements=[Assessment.join_code]))
            destination = db.get(Assessment, destination_id)
            if destination is not None:
                break
        else:
            raise HTTPException(503, "Could not allocate a new access code. Please retry.")
        if contacts:
            db.execute(insert(Invitation), [{**row, "assessment_id": destination_id, "created_by": actor} for row in contacts])
        db.add(AssessmentCopyRequest(source_id=assessment_id, actor_id=actor, request_id=body.request_id.hex,
                                     fingerprint=signature, destination_id=destination_id))
        audit(db, actor, "assessment.copy", destination_id,
              f"Source {assessment_id}, settings={body.settings}, questions={body.questions}, invitations={len(contacts)}")
        return assessment_dict(db, destination)
