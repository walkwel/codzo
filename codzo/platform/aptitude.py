"""Aptitude & reasoning round: question bank, publication snapshots, papers and scoring.

Security properties
- Correct answers and explanations exist only in admin responses and snapshots;
  candidate payloads carry question text and options under opaque option keys.
- Each candidate's paper has its own question order (within sections) and option
  order; option keys are salted per attempt, so a key or a letter cannot be shared.
- Answers are accepted only while the candidate's aptitude round is open on the
  server clock, and only for questions on that candidate's paper.
"""
from __future__ import annotations

import base64
import binascii
import copy
import csv
import hashlib
import io
import json
import math
import re
import secrets
import statistics
import zlib
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import bindparam, case, func, or_, select, text

from .attempts import SAVE_GRACE_SECONDS, TransitionError, current_round, limit_candidate, persist, resolve, round_open
from .database import AptitudeAnswer, AptitudeQuestion, AptitudeSnapshot, Assessment, Candidate, now
from .security import require_admin, require_candidate

router = APIRouter(prefix="/api/platform")

MAX_IMAGE_BYTES = 450_000
IMAGE_PATTERN = re.compile(r"^data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$")
CATEGORIES = ("Quantitative aptitude", "Logical reasoning", "Verbal ability", "Data interpretation", "Technical aptitude", "General")
LETTERS = "ABCD"


def image_damage(kind: str, data: bytes) -> str | None:
    """Structural check so a truncated or corrupt figure is rejected at upload instead of
    showing up blank for candidates. Pixels are not decoded; containers are walked."""
    if kind == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "missing signature"
        position, chunks = 8, []
        while position + 12 <= len(data):
            length = int.from_bytes(data[position:position + 4], "big")
            end = position + 12 + length
            if end > len(data):
                return "truncated"
            body = data[position + 4:position + 8 + length]
            if zlib.crc32(body) != int.from_bytes(data[end - 4:end], "big"):
                return "checksum mismatch"
            chunks.append(body[:4])
            position = end
            if chunks[-1] == b"IEND":
                break
        if not chunks or chunks[0] != b"IHDR" or chunks[-1] != b"IEND" or b"IDAT" not in chunks:
            return "incomplete"
        if not int.from_bytes(data[16:20], "big") or not int.from_bytes(data[20:24], "big"):
            return "empty"
        return None
    if kind == "jpeg":
        # 0xFF in entropy-coded data is always stuffed, so FFD9 near the end is the real EOI.
        return None if b"\xff\xd9" in data[-4096:] else "truncated"
    if kind == "gif":
        return None if data[:6] in (b"GIF87a", b"GIF89a") and b";" in data[-16:] else "truncated"
    if kind == "webp":
        return None if data[8:12] == b"WEBP" and int.from_bytes(data[4:8], "little") + 8 <= len(data) else "truncated"
    return None


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class QuestionBody(StrictModel):
    category: str = Field(default="General", min_length=1, max_length=60)
    difficulty: Literal["Easy", "Medium", "Hard"] = "Medium"
    prompt: str = Field(min_length=3, max_length=8000)
    image: str | None = Field(default=None, max_length=620_000)
    options: list[str] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    explanation: str = Field(default="", max_length=8000)
    tags: list[str] = Field(default_factory=list, max_length=12)
    marks: float = Field(default=1, gt=0, le=100, allow_inf_nan=False)
    lock_options: bool = False
    revision: int | None = Field(default=None, ge=1)

    @field_validator("options")
    @classmethod
    def distinct_options(cls, value):
        cleaned = [v.strip() for v in value]
        if any(not v or len(v) > 1000 for v in cleaned):
            raise ValueError("Each option needs 1 to 1000 characters")
        if len({re.sub(r"\s+", " ", v).casefold() for v in cleaned}) != 4:
            raise ValueError("The four options must be different")
        return cleaned

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value):
        tags = []
        for tag in value:
            tag = tag.strip()[:40]
            if tag and tag.casefold() not in {t.casefold() for t in tags}:
                tags.append(tag)
        return tags

    @field_validator("image")
    @classmethod
    def valid_image(cls, value):
        if value in (None, ""):
            return None
        match = IMAGE_PATTERN.match(value)
        if not match:
            raise ValueError("Images must be PNG, JPEG, WebP or GIF data URLs")
        try:
            data = base64.b64decode(re.sub(r"\s+", "", match.group(2)), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("The image data is not valid base64") from None
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError(f"Images must be at most {MAX_IMAGE_BYTES // 1000} KB")
        signatures = {"png": b"\x89PNG", "jpeg": b"\xff\xd8\xff", "gif": b"GIF8", "webp": b"RIFF"}
        if not data.startswith(signatures[match.group(1)]):
            raise ValueError("The image content does not match its declared type")
        if image_damage(match.group(1), data):
            raise ValueError("The image file is damaged or incomplete. Export it again as PNG or JPEG and re-upload it")
        return f"data:image/{match.group(1)};base64," + base64.b64encode(data).decode()

    @field_validator("prompt")
    @classmethod
    def nonblank_prompt(cls, value):
        if not value.strip():
            raise ValueError("Write the question")
        return value


def question_dict(row: AptitudeQuestion, *, include_image=True) -> dict:
    value = {k: getattr(row, k) for k in ("id", "category", "difficulty", "prompt", "options", "correct_index", "explanation",
                                          "tags", "marks", "lock_options", "archived", "revision", "created_at", "updated_at")}
    value["has_image"] = bool(row.image)
    if include_image:
        value["image"] = row.image
    return value


def apply_question(row: AptitudeQuestion, body: QuestionBody):
    for key, value in body.model_dump(exclude={"revision"}).items():
        setattr(row, key, value)
    row.updated_at = now()


def audit(db, actor, action, subject="", detail=""):
    from .router import audit as record
    record(db, actor, action, subject, detail)


# ---------------------------------------------------------------- bank (admin)

@router.get("/admin/aptitude/questions")
def bank_list(request: Request, search: str = "", category: str = "", difficulty: str = "", archived: bool = False,
              actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        q = select(AptitudeQuestion).where(AptitudeQuestion.archived.is_(archived)).order_by(AptitudeQuestion.created_at.desc())
        if category:
            q = q.where(AptitudeQuestion.category == category)
        if difficulty:
            q = q.where(AptitudeQuestion.difficulty == difficulty)
        rows = db.scalars(q.limit(5000)).all()
        needle = search.strip().casefold()
        if needle:
            rows = [r for r in rows if needle in (r.prompt + " " + " ".join(r.options) + " " + " ".join(r.tags)).casefold()]
        return [question_dict(r, include_image=False) for r in rows]


@router.get("/admin/aptitude/categories")
def bank_categories(request: Request, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        counts = dict(db.execute(select(AptitudeQuestion.category, func.count()).where(AptitudeQuestion.archived.is_(False))
                                 .group_by(AptitudeQuestion.category)).all())
    names = list(CATEGORIES) + sorted(c for c in counts if c not in CATEGORIES)
    return [{"name": name, "count": counts.get(name, 0)} for name in names]


@router.post("/admin/aptitude/questions", status_code=201)
def bank_create(request: Request, body: QuestionBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        row = AptitudeQuestion()
        apply_question(row, body)
        db.add(row)
        db.flush()
        audit(db, actor, "aptitude.create", row.id)
        return question_dict(row)


@router.get("/admin/aptitude/questions/{question_id}")
def bank_get(request: Request, question_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        row = db.get(AptitudeQuestion, question_id)
        if not row:
            raise HTTPException(404, "Question was not found")
        return question_dict(row)


@router.put("/admin/aptitude/questions/{question_id}")
def bank_update(request: Request, question_id: str, body: QuestionBody, actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        row = db.scalar(select(AptitudeQuestion).where(AptitudeQuestion.id == question_id).with_for_update())
        if not row:
            raise HTTPException(404, "Question was not found")
        if body.revision is not None and body.revision != row.revision:
            raise HTTPException(409, "This question was changed in another tab. Reload before saving.")
        apply_question(row, body)
        row.revision += 1
        audit(db, actor, "aptitude.update", row.id)
        return question_dict(row)


@router.post("/admin/aptitude/questions/{question_id}/{action}")
def bank_archive(request: Request, question_id: str, action: Literal["archive", "restore"], actor=Depends(require_admin)):
    with request.app.state.platform.sessions.begin() as db:
        row = db.get(AptitudeQuestion, question_id)
        if not row:
            raise HTTPException(404, "Question was not found")
        row.archived = action == "archive"
        row.updated_at = now()
        audit(db, actor, f"aptitude.{action}", row.id)
        return question_dict(row, include_image=False)


def referenced_question_ids(assessment: Assessment) -> set[str]:
    """Every bank question a draft holds, in the shared list and in each set's own list.
    (Saving a draft checks both lists, so both must keep pointing at existing questions.)"""
    shared = (aptitude_config(assessment).get("questions") or [])
    per_set = [e for s in assessment.sets or [] for e in s.get("aptitude") or []]
    return {e.get("question_id") for e in shared + per_set}


@router.delete("/admin/aptitude/questions/{question_id}")
def bank_delete(request: Request, question_id: str, actor=Depends(require_admin)):
    """Permanently delete an archived question from the bank.

    Published, closed and archived assessments keep their own frozen copy of every question
    (AptitudeSnapshot), so their papers, candidates' answers and scores are unaffected. A
    draft still reads the bank, so a question a draft uses cannot be deleted until the draft
    drops it."""
    with request.app.state.platform.sessions.begin() as db:
        row = db.scalar(select(AptitudeQuestion).where(AptitudeQuestion.id == question_id).with_for_update())
        if not row:
            raise HTTPException(404, "Question was not found")
        if not row.archived:
            raise HTTPException(409, "Only archived questions can be deleted. Archive the question first.")
        drafts = [a.title for a in db.scalars(select(Assessment).where(Assessment.status == "draft").order_by(Assessment.created_at))
                  if question_id in referenced_question_ids(a)]
        if drafts:
            names = ", ".join(f"“{title}”" for title in drafts[:3]) + (f" and {len(drafts) - 3} more" if len(drafts) > 3 else "")
            raise HTTPException(409, f"This question is still used by the draft assessment{'s' if len(drafts) > 1 else ''} {names}. "
                                     "Remove it there, then delete it.")
        audit(db, actor, "aptitude.delete", row.id, row.prompt[:200])
        db.delete(row)
    return {"deleted": True}


# ---------------------------------------------------------------- import

TEMPLATE_CSV = ("category,difficulty,question,option_a,option_b,option_c,option_d,answer,explanation,marks,tags,lock_options\n"
                "Quantitative aptitude,Easy,A train 150 m long passes a pole in 15 seconds. What is its speed in km/h?,"
                "30,36,40,45,B,Speed = 150/15 = 10 m/s = 36 km/h.,1,speed;trains,no\n"
                "Logical reasoning,Medium,\"Find the next number: 2, 6, 12, 20, 30, ?\",36,40,42,44,C,"
                "Differences are 4, 6, 8, 10, 12.,1,series,no\n")


def template() -> dict:
    return {"csv": TEMPLATE_CSV, "json": {"questions": [
        {"category": "Verbal ability", "difficulty": "Easy", "prompt": "Choose the synonym of **candid**.",
         "options": ["Frank", "Secretive", "Careless", "Proud"], "correct_index": 0,
         "explanation": "Candid means frank or honest.", "marks": 1, "tags": ["synonyms"], "lock_options": False},
        {"category": "Logical reasoning", "difficulty": "Medium",
         "prompt": "All roses are flowers. Some flowers fade quickly. Which conclusion follows?",
         "options": ["All roses fade quickly", "Some roses fade quickly", "No rose fades quickly", "None of the above"],
         "correct_index": 3, "explanation": "Neither conclusion is certain.", "marks": 1, "lock_options": True}]},
        "columns": ["category", "difficulty", "question", "option_a", "option_b", "option_c", "option_d", "answer",
                    "explanation", "marks", "tags", "lock_options"],
        "notes": ["answer may be A-D, 1-4 or the exact option text",
                  "lock_options=yes keeps the option order (use it for 'All/None of the above')",
                  "Images can be added after import in the question editor"]}


def _answer_index(answer: str, options: list[str]) -> int:
    value = (answer or "").strip()
    if len(value) == 1 and value.upper() in LETTERS:
        return LETTERS.index(value.upper())
    if value in {"1", "2", "3", "4"}:
        return int(value) - 1
    lowered = [o.strip().casefold() for o in options]
    if value.casefold() in lowered:
        return lowered.index(value.casefold())
    raise ValueError("answer must be A-D, 1-4 or the exact text of one option")


def _flag(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def parse_import(raw: str) -> list[dict]:
    """Rows of {"row", "question" | None, "errors"}; never raises for content errors."""
    raw = raw.lstrip("﻿")
    items: list[tuple[int, Any]] = []
    stripped = raw.strip()
    if not stripped:
        raise HTTPException(422, "The import is empty")
    if stripped[0] in "[{":
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise HTTPException(422, f"Invalid JSON at line {exc.lineno}: {exc.msg}") from None
        questions = data.get("questions") if isinstance(data, dict) else data
        if not isinstance(questions, list):
            raise HTTPException(422, 'JSON imports need a list of questions or {"questions": [...]}')
        for index, item in enumerate(questions, start=1):
            if isinstance(item, dict) and "correct_index" not in item and "answer" in item:
                item = dict(item)
                try:
                    item["correct_index"] = _answer_index(str(item.pop("answer")), item.get("options") or [])
                except ValueError as exc:
                    items.append((index, ValueError(str(exc))))
                    continue
            items.append((index, item))
    else:
        reader = csv.DictReader(io.StringIO(raw))
        expected = {"question", "option_a", "option_b", "option_c", "option_d", "answer"}
        headers = {h.strip().lower() for h in (reader.fieldnames or [])}
        if not expected <= headers:
            raise HTTPException(422, "CSV imports need the columns: " + ", ".join(template()["columns"]))
        for index, raw_row in enumerate(reader, start=2):
            row = {(k or "").strip().lower(): (v or "") for k, v in raw_row.items()}
            options = [row.get(f"option_{c}", "") for c in "abcd"]
            try:
                correct = _answer_index(row.get("answer", ""), options)
            except ValueError as exc:
                items.append((index, ValueError(str(exc))))
                continue
            try:
                marks = float(row.get("marks") or 1)
            except ValueError:
                items.append((index, ValueError("marks must be a number")))
                continue
            items.append((index, {"category": row.get("category") or "General", "difficulty": (row.get("difficulty") or "Medium").strip().capitalize(),
                                  "prompt": row.get("question", ""), "options": options, "correct_index": correct,
                                  "explanation": row.get("explanation", ""), "marks": marks,
                                  "tags": [t for t in re.split(r"[;|]", row.get("tags", "")) if t.strip()],
                                  "lock_options": _flag(row.get("lock_options"))}))
    if len(items) > 2000:
        raise HTTPException(422, "Import at most 2,000 questions at a time")
    parsed = []
    for index, item in items:
        if isinstance(item, ValueError):
            parsed.append({"row": index, "question": None, "errors": [str(item)]})
            continue
        try:
            body = QuestionBody.model_validate(item)
            parsed.append({"row": index, "question": body.model_dump(exclude={"revision"}), "errors": []})
        except ValidationError as exc:
            errors = [f"{'.'.join(str(p) for p in e['loc']) or 'question'}: {e['msg']}" for e in exc.errors()]
            parsed.append({"row": index, "question": None, "errors": errors[:5]})
    return parsed


def _fingerprint(prompt: str, options: list[str]) -> str:
    normal = lambda s: re.sub(r"\s+", " ", s).strip().casefold()
    return hashlib.sha256((normal(prompt) + "\x1f" + "\x1f".join(sorted(normal(o) for o in options))).encode()).hexdigest()


def _duplicates(db, parsed: list[dict]) -> set[str]:
    existing = {_fingerprint(p, o) for p, o in db.execute(select(AptitudeQuestion.prompt, AptitudeQuestion.options))}
    return existing


@router.post("/admin/aptitude/import/preview")
async def import_preview(request: Request, actor=Depends(require_admin)):
    try:
        parsed = parse_import((await request.body()).decode("utf-8"))
    except UnicodeDecodeError:
        raise HTTPException(422, "Imports must use UTF-8 encoding") from None
    with request.app.state.platform.sessions() as db:
        existing = _duplicates(db, parsed)
    seen = set()
    for item in parsed:
        q = item["question"]
        if q:
            fingerprint = _fingerprint(q["prompt"], q["options"])
            item["duplicate"] = fingerprint in existing or fingerprint in seen
            seen.add(fingerprint)
    valid = [p for p in parsed if p["question"] and not p.get("duplicate")]
    return {"rows": parsed, "valid": len(valid), "invalid": sum(not p["question"] for p in parsed),
            "duplicates": sum(bool(p.get("duplicate")) for p in parsed)}


@router.post("/admin/aptitude/import", status_code=201)
async def import_questions(request: Request, actor=Depends(require_admin)):
    try:
        parsed = parse_import((await request.body()).decode("utf-8"))
    except UnicodeDecodeError:
        raise HTTPException(422, "Imports must use UTF-8 encoding") from None
    invalid = [p for p in parsed if not p["question"]]
    if invalid:
        first = invalid[0]
        raise HTTPException(422, f"{len(invalid)} row(s) are invalid. Row {first['row']}: {'; '.join(first['errors'])}")
    created, skipped = [], 0
    with request.app.state.platform.sessions.begin() as db:
        existing = _duplicates(db, parsed)
        for item in parsed:
            q = item["question"]
            fingerprint = _fingerprint(q["prompt"], q["options"])
            if fingerprint in existing:
                skipped += 1
                continue
            existing.add(fingerprint)
            row = AptitudeQuestion(**q)
            db.add(row)
            db.flush()
            created.append(row.id)
        audit(db, actor, "aptitude.import", "", f"{len(created)} created, {skipped} duplicates skipped")
    return {"created": len(created), "skipped_duplicates": skipped, "ids": created}


@router.get("/admin/aptitude/template")
def import_template(actor=Depends(require_admin)):
    return template()


# ---------------------------------------------------------------- assessment structure

def aptitude_config(assessment: Assessment) -> dict:
    return (assessment.rounds or {}).get("aptitude") or {}


def aptitude_entries(assessment: Assessment, set_name: str) -> list[dict]:
    """[{question_id, marks}] for a set: the shared list or the set's own list."""
    config = aptitude_config(assessment)
    if config.get("same_for_all_sets"):
        return list(config.get("questions") or [])
    for test_set in assessment.sets:
        if test_set["name"] == set_name:
            return list(test_set.get("aptitude") or [])
    return []


def all_aptitude_ids(assessment: Assessment) -> list[str]:
    config = aptitude_config(assessment)
    ids = [e["question_id"] for e in config.get("questions") or []] if config.get("same_for_all_sets") else \
        [e["question_id"] for s in assessment.sets for e in s.get("aptitude") or []]
    return list(dict.fromkeys(ids))


def validate_for_publish(db, assessment: Assessment) -> dict[str, dict]:
    """Check the aptitude round and return snapshot payloads keyed by question id."""
    config = aptitude_config(assessment)
    totals = []
    names = [s["name"] for s in assessment.sets] or ["Set A"]
    for name in names:
        entries = aptitude_entries(assessment, name)
        if not entries:
            raise HTTPException(422, f"{name} has no aptitude questions. Add questions or use the same questions for every set.")
        totals.append(round(sum(e["marks"] for e in entries), 5))
    if len(set(totals)) != 1:
        raise HTTPException(422, "Every set's aptitude questions must carry the same total marks")
    payloads = {}
    for question_id in all_aptitude_ids(assessment):
        row = db.get(AptitudeQuestion, question_id)
        if not row:
            raise HTTPException(422, "An aptitude question in this assessment no longer exists")
        if row.archived:
            raise HTTPException(422, f"Restore or remove the archived aptitude question \"{row.prompt[:60]}\" before publishing")
        payloads[row.id] = {k: getattr(row, k) for k in ("id", "category", "difficulty", "prompt", "image", "options",
                                                         "correct_index", "explanation", "marks", "lock_options", "revision")}
    if config.get("negative_marking", 0) and not 0 <= config["negative_marking"] <= 1:
        raise HTTPException(422, "Negative marking must be between 0 and 1 of a question's marks")
    return payloads


def snapshot_map(db, assessment_id: str) -> dict[str, dict]:
    return {row.question_id: row.payload for row in db.scalars(select(AptitudeSnapshot).where(AptitudeSnapshot.assessment_id == assessment_id))}


# ---------------------------------------------------------------- papers

def option_key(salt: str, question_id: str, index: int) -> str:
    return hashlib.sha256(f"{salt}:{question_id}:{index}".encode()).hexdigest()[:12]


def build_paper(assessment: Assessment, candidate: Candidate, snapshots: dict[str, dict]) -> dict:
    """The candidate's own order of questions (shuffled within sections) and options."""
    config = aptitude_config(assessment)
    rng = secrets.SystemRandom()
    entries = aptitude_entries(assessment, candidate.set_name)
    sections: dict[str, list] = {}
    for entry in entries:
        payload = snapshots.get(entry["question_id"])
        if payload:
            sections.setdefault(payload["category"], []).append((entry, payload))
    questions = []
    for items in sections.values():
        if config.get("shuffle_questions", True):
            rng.shuffle(items)
        for entry, payload in items:
            order = [0, 1, 2, 3]
            if config.get("shuffle_options", True) and not payload.get("lock_options"):
                rng.shuffle(order)
            questions.append({"id": payload["id"], "options": order, "marks": float(entry.get("marks") or payload.get("marks") or 1)})
    return {"salt": secrets.token_hex(16), "questions": questions, "built_at": now()}


def ensure_paper(db, candidate: Candidate, assessment: Assessment) -> dict:
    state = candidate.attempt_state or {}
    if state.get("paper"):
        return state["paper"]
    paper = build_paper(assessment, candidate, snapshot_map(db, assessment.id))
    candidate.attempt_state = {**copy.deepcopy(state), "paper": paper}
    return paper


def paper_view(db, candidate: Candidate, assessment: Assessment, paper: dict) -> dict:
    snapshots = snapshot_map(db, assessment.id)
    answers = {a.question_id: a for a in db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == candidate.id))}
    salt = paper["salt"]
    questions = []
    sections: dict[str, int] = {}
    for number, item in enumerate(paper["questions"], start=1):
        payload = snapshots.get(item["id"])
        if not payload:
            continue
        sections[payload["category"]] = sections.get(payload["category"], 0) + 1
        answer = answers.get(item["id"])
        chosen = option_key(salt, item["id"], answer.choice) if answer and answer.choice is not None else None
        questions.append({"id": item["id"], "number": number, "section": payload["category"], "prompt": payload["prompt"],
                          "image": payload.get("image"), "marks": item["marks"],
                          "options": [{"key": option_key(salt, item["id"], index), "text": payload["options"][index]} for index in item["options"]],
                          "answer": chosen, "marked": bool(answer and answer.marked), "visited": bool(answer and answer.visited_at),
                          # Saved timer totals, so a reload or another computer continues from them.
                          "time": [answer.seconds_on or 0, answer.seconds_away or 0, answer.visits or 0] if answer else None})
    config = aptitude_config(assessment)
    return {"questions": questions, "sections": [{"name": k, "count": v} for k, v in sections.items()],
            "negative_marking": float(config.get("negative_marking") or 0),
            "summary": {"total": len(questions), "answered": sum(q["answer"] is not None for q in questions),
                        "marked": sum(q["marked"] for q in questions)}}


# ---------------------------------------------------------------- scoring

def key_override(assessment: Assessment, question_id: str) -> dict:
    return (aptitude_config(assessment).get("key_overrides") or {}).get(question_id) or {}


def score_paper(assessment: Assessment, paper: dict | None, answers: dict[str, AptitudeAnswer], snapshots: dict[str, dict]) -> dict:
    config = aptitude_config(assessment)
    negative = float(config.get("negative_marking") or 0)
    result = {"score": 0.0, "max": 0.0, "answered": 0, "correct": 0, "wrong": 0, "unanswered": 0, "sections": {}}
    if not paper:
        entries = aptitude_entries(assessment, "") if config.get("same_for_all_sets") else []
        result["max"] = round(sum(float(e.get("marks") or 1) for e in entries), 2)
        return result
    for item in paper["questions"]:
        payload = snapshots.get(item["id"])
        if not payload:
            continue
        override = key_override(assessment, item["id"])
        if override.get("action") == "exclude":
            continue
        marks = float(item["marks"])
        section = result["sections"].setdefault(payload["category"], {"score": 0.0, "max": 0.0, "correct": 0, "total": 0})
        section["max"] += marks
        section["total"] += 1
        result["max"] += marks
        answer = answers.get(item["id"])
        choice = answer.choice if answer else None
        if choice is not None:
            result["answered"] += 1
        else:
            result["unanswered"] += 1
        correct_index = override.get("correct_index", payload["correct_index"])
        if override.get("action") == "bonus":
            awarded = marks
            result["correct"] += choice is not None
        elif choice is None:
            awarded = 0.0
        elif choice == correct_index:
            awarded = marks
            result["correct"] += 1
            section["correct"] += 1
        else:
            awarded = -negative * marks
            result["wrong"] += 1
        section["score"] += awarded
        result["score"] += awarded
    result["score"] = round(result["score"], 2)
    result["max"] = round(result["max"], 2)
    for section in result["sections"].values():
        section["score"], section["max"] = round(section["score"], 2), round(section["max"], 2)
    return result


TECHNICAL_REPORT_CATEGORIES = frozenset({
    "android development",
    "computational thinking",
    "computer networks",
    "cross-platform development",
    "data structures & algorithms",
    "database & mysql",
    "databases",
    "dbms",
    "general programming",
    "git",
    "ios development",
    "javascript",
    "mobile app fundamentals",
    "networking",
    "node.js",
    "object-oriented programming",
    "oop",
    "operating systems",
    "php",
    "programming & code output",
    "programming fundamentals",
    "react",
    "security",
    "sql & databases",
    "system design",
    "version control",
    "web & networking",
    "web development",
    "web, apis & git",
})


def is_technical(category: str) -> bool:
    """Group published question categories consistently for report marks and timing."""
    name = (category or "").strip().casefold()
    return name in TECHNICAL_REPORT_CATEGORIES or "technical" in name


def split_technical(assessment: Assessment, set_name: str, result: dict | None, snapshots: dict[str, dict]) -> dict | None:
    """The aptitude round's marks in two parts, technical and the rest, each with the most it
    could be. The parts always add up to the round's score. None without an aptitude round."""
    if not aptitude_config(assessment).get("enabled"):
        return None
    result = result or {}
    sections = result.get("sections") or {}
    if sections:  # scored from the candidate's paper
        technical = sum(s["score"] for name, s in sections.items() if is_technical(name))
        technical_max = sum(s["max"] for name, s in sections.items() if is_technical(name))
        total_max = sum(s["max"] for s in sections.values())
    else:  # no paper yet (not started): what it would hold, as build_paper and score_paper count it
        technical = technical_max = total_max = 0.0
        for entry in aptitude_entries(assessment, set_name):
            payload = snapshots.get(entry["question_id"])
            if not payload or key_override(assessment, entry["question_id"]).get("action") == "exclude":
                continue
            marks = float(entry.get("marks") or payload.get("marks") or 1)
            total_max += marks
            technical_max += marks if is_technical(payload["category"]) else 0
    score = float(result.get("score") or 0)
    return {"aptitude": round(score - technical, 2), "aptitude_max": round(total_max - technical_max, 2),
            "technical": round(technical, 2), "technical_max": round(technical_max, 2),
            "total": round(score, 2), "total_max": round(total_max, 2)}


def batch_scores(db, candidates: list[Candidate], assessments: dict[str, Assessment]) -> dict[str, dict]:
    """Aptitude results for many candidates with one answer query per call."""
    relevant = [c for c in candidates if aptitude_config(assessments[c.assessment_id]).get("enabled")]
    if not relevant:
        return {}
    snapshots = {}
    for assessment_id in {c.assessment_id for c in relevant}:
        snapshots[assessment_id] = snapshot_map(db, assessment_id)
    answers: dict[str, dict[str, AptitudeAnswer]] = {c.id: {} for c in relevant}
    ids = [c.id for c in relevant]
    for start in range(0, len(ids), 500):
        for row in db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id.in_(ids[start:start + 500]))):
            answers[row.candidate_id][row.question_id] = row
    results = {}
    for c in relevant:
        a = assessments[c.assessment_id]
        paper = (c.attempt_state or {}).get("paper")
        result = score_paper(a, paper, answers[c.id], snapshots[c.assessment_id])
        if not paper:
            entries = aptitude_entries(a, c.set_name)
            result["max"] = round(sum(float(e.get("marks") or 1) for e in entries), 2)
            result["unanswered"] = len(entries)
        result["questions"] = len(paper["questions"]) if paper else len(aptitude_entries(a, c.set_name))
        results[c.id] = result
    return results


# ---------------------------------------------------------------- time per question (reported by the browser)
#
# The candidate's browser times each question: seconds on screen, seconds outside the exam
# window while it was open, and visits. The totals ride on requests the page already sends
# (answer saves, the heartbeat, the round submit), so timing adds no requests. They are review
# signals only: nothing here touches an answer or a score.

TIME_GRACE_SECONDS = 120  # the heartbeat after the round ends still brings its last seconds
TIME_SLACK_SECONDS = 5
FAST_SHARE, FAST_FLOOR_SECONDS, AWAY_FLAG_SECONDS, MEDIAN_MINIMUM = 0.25, 3.0, 10.0, 5


def parse_times(raw) -> dict[str, tuple[float, float, int]]:
    """``{question_id: [seconds on screen, seconds away, visits]}`` read leniently: anything
    malformed is dropped, so a time report can never make the request carrying it fail."""
    times: dict[str, tuple[float, float, int]] = {}
    if not isinstance(raw, dict):
        return times
    for question_id, value in list(raw.items())[:300]:
        if not isinstance(question_id, str) or len(question_id) > 32 or not isinstance(value, (list, tuple)) or len(value) < 2:
            continue
        try:
            on, away = float(value[0]), float(value[1])
            visits = int(value[2]) if len(value) > 2 and value[2] is not None else 0
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(on) and math.isfinite(away):
            times[question_id] = (max(0.0, on), max(0.0, away), max(0, visits))
    return times


def body_times(bodies: dict[str, "AnswerBody"]) -> dict[str, tuple[float, float, int]]:
    """The totals carried by answer saves (each field is optional)."""
    return parse_times({qid: [b.seconds or 0, b.away or 0, b.visits or 0] for qid, b in bodies.items()
                        if b.seconds is not None or b.away is not None or b.visits is not None})


def _larger(column, name: str):
    return case((column < bindparam(name), bindparam(name)), else_=column)


def record_times(db, candidate: Candidate, times: dict[str, tuple[float, float, int]], timestamp: float) -> int:
    """Store reported running totals. Each value only grows (the larger one is kept in SQL, so a
    late, repeated or concurrent report is harmless) and is capped at the time the aptitude round
    has actually run on the server's clock. Only rows that exist are updated (opening a question
    saves its row), so no candidate lock is needed. Returns the number of questions updated."""
    if not times or not candidate.attempt_state:
        return 0
    from .attempts import round_used_seconds
    state = candidate.attempt_state
    paper = {q["id"] for q in ((state.get("paper") or {}).get("questions") or [])}
    if candidate.finalized_at is None:
        state = resolve(state, candidate.deadline, timestamp)
    r = next((r for r in state.get("rounds", []) if r.get("key") == "aptitude"), None)
    if not r or r.get("started_at") is None or (r.get("ended_at") is not None and timestamp - r["ended_at"] > TIME_GRACE_SECONDS):
        return 0
    limit = (round_used_seconds(state, "aptitude", timestamp) or 0) + TIME_SLACK_SECONDS
    rows = [{"t_cid": candidate.id, "t_qid": qid, "t_on": round(min(on, limit), 1), "t_away": round(min(away, limit), 1),
             "t_visits": min(visits, 1000)} for qid, (on, away, visits) in times.items() if qid in paper]
    if not rows:
        return 0
    table = AptitudeAnswer.__table__
    statement = (table.update().where(table.c.candidate_id == bindparam("t_cid"), table.c.question_id == bindparam("t_qid"))
                 .values(seconds_on=_larger(table.c.seconds_on, "t_on"), seconds_away=_larger(table.c.seconds_away, "t_away"),
                         visits=_larger(table.c.visits, "t_visits")))
    db.execute(statement, rows)
    return len(rows)


def question_medians(db, assessment_id: str) -> dict[str, tuple[float, int]]:
    """Per question: the median seconds on screen of everyone who has time recorded, and how many."""
    values: dict[str, list[float]] = {}
    for question_id, seconds in db.execute(select(AptitudeAnswer.question_id, AptitudeAnswer.seconds_on)
                                           .join(Candidate, Candidate.id == AptitudeAnswer.candidate_id)
                                           .where(Candidate.assessment_id == assessment_id, AptitudeAnswer.seconds_on > 0)):
        values.setdefault(question_id, []).append(float(seconds))
    return {qid: (statistics.median(times), len(times)) for qid, times in values.items()}


def time_flags(seconds_on: float, seconds_away: float, correct: bool, median: tuple[float, int] | None) -> list[str]:
    """Review signals for one answered question: "fast" (correct in a small share of the usual
    time, once enough candidates have a time) and "away" (correct after time outside the window)."""
    if not correct:
        return []
    flags = []
    if median and median[1] >= MEDIAN_MINIMUM and 0 < seconds_on <= max(FAST_FLOOR_SECONDS, FAST_SHARE * median[0]):
        flags.append("fast")
    if seconds_away >= AWAY_FLAG_SECONDS:
        flags.append("away")
    return flags


def _answered_correctly(assessment: Assessment, payload: dict, question_id: str, answer: AptitudeAnswer | None) -> bool:
    choice = answer.choice if answer else None
    return choice is not None and choice == key_override(assessment, question_id).get("correct_index", payload["correct_index"])


def _has_time(answers) -> bool:
    return any(a.visits or a.seconds_on or a.seconds_away for a in answers)


def time_summaries(db, candidates: list[Candidate], assessments: dict[str, Assessment],
                   snapshots: dict[str, dict[str, dict]]) -> dict[str, dict]:
    """For the downloads, per candidate with an aptitude paper and recorded time: average seconds
    per aptitude and per technical question (on screen), seconds away, and flagged questions."""
    relevant = [c for c in candidates if (c.attempt_state or {}).get("paper") and aptitude_config(assessments[c.assessment_id]).get("enabled")]
    answers: dict[str, dict[str, AptitudeAnswer]] = {c.id: {} for c in relevant}
    ids = [c.id for c in relevant]
    for start in range(0, len(ids), 500):
        for row in db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id.in_(ids[start:start + 500]))):
            answers[row.candidate_id][row.question_id] = row
    medians = {assessment_id: question_medians(db, assessment_id) for assessment_id in {c.assessment_id for c in relevant}}
    summaries = {}
    for c in relevant:
        if not _has_time(answers[c.id].values()):
            continue  # an attempt from before time was recorded
        a, shots = assessments[c.assessment_id], snapshots.get(c.assessment_id) or snapshot_map(db, c.assessment_id)
        totals = {"aptitude": [0.0, 0], "technical": [0.0, 0]}
        away, flagged = 0.0, 0
        for item in c.attempt_state["paper"]["questions"]:
            payload = shots.get(item["id"])
            if not payload:
                continue
            answer = answers[c.id].get(item["id"])
            on, gone = (float(answer.seconds_on or 0), float(answer.seconds_away or 0)) if answer else (0.0, 0.0)
            part = totals["technical" if is_technical(payload["category"]) else "aptitude"]
            part[0] += on
            part[1] += 1
            away += gone
            if time_flags(on, gone, _answered_correctly(a, payload, item["id"], answer), medians[c.assessment_id].get(item["id"])):
                flagged += 1
        questions = totals["aptitude"][1] + totals["technical"][1]
        summaries[c.id] = {"aptitude_avg_seconds": round(totals["aptitude"][0] / totals["aptitude"][1], 1) if totals["aptitude"][1] else None,
                           "technical_avg_seconds": round(totals["technical"][0] / totals["technical"][1], 1) if totals["technical"][1] else None,
                           "aptitude_away_seconds": round(away, 1), "aptitude_flagged_questions": flagged,
                           # The whole round (both parts together), for the invigilation PDF; the downloads don't use it.
                           "round_avg_seconds": round((totals["aptitude"][0] + totals["technical"][0]) / questions, 1) if questions else None}
    return summaries


def candidate_review(db, candidate: Candidate, assessment: Assessment) -> dict | None:
    """Administrator view of the candidate's paper, choices and the answer key."""
    if not aptitude_config(assessment).get("enabled"):
        return None
    from .attempts import time_used
    snapshots = snapshot_map(db, assessment.id)
    answers = {a.question_id: a for a in db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == candidate.id))}
    paper = (candidate.attempt_state or {}).get("paper")
    summary = score_paper(assessment, paper, answers, snapshots)
    if not paper:
        entries = aptitude_entries(assessment, candidate.set_name)
        summary["max"] = round(sum(float(e.get("marks") or 1) for e in entries), 2)
    medians = question_medians(db, assessment.id) if paper else {}
    questions = []
    for number, item in enumerate((paper or {}).get("questions", []), start=1):
        payload = snapshots.get(item["id"])
        if not payload:
            continue
        override = key_override(assessment, item["id"])
        answer = answers.get(item["id"])
        correct_index = override.get("correct_index", payload["correct_index"])
        choice = answer.choice if answer else None
        on, away = (float(answer.seconds_on or 0), float(answer.seconds_away or 0)) if answer else (0.0, 0.0)
        median = medians.get(item["id"])
        questions.append({"number": number, "id": item["id"], "section": payload["category"], "difficulty": payload["difficulty"],
                          "prompt": payload["prompt"], "has_image": bool(payload.get("image")), "options": payload["options"],
                          "display_order": item["options"], "correct_index": correct_index, "chosen_index": choice,
                          "is_correct": override.get("action") == "bonus" or (choice is not None and choice == correct_index),
                          "marks": item["marks"], "override": override or None, "explanation": payload.get("explanation", ""),
                          "changes": answer.changes if answer else 0, "answered_at": answer.answered_at if answer else None,
                          "marked": bool(answer and answer.marked),
                          "seconds": round(on, 1), "away_seconds": round(away, 1), "visits": answer.visits if answer else 0,
                          "median_seconds": round(median[0], 1) if median and median[1] >= MEDIAN_MINIMUM else None,
                          "flags": time_flags(on, away, _answered_correctly(assessment, payload, item["id"], answer), median)})
    recorded = _has_time(answers.values())
    on_total = round(sum(q["seconds"] for q in questions), 1)
    away_total = round(sum(q["away_seconds"] for q in questions), 1)
    round_seconds = time_used(candidate, assessment, "aptitude") if paper else None
    timing = {"recorded": recorded, "seconds": on_total, "away_seconds": away_total,
              "round_seconds": round(round_seconds, 1) if round_seconds is not None else None,
              # Browser totals beyond the server's own round time: the timing can't be trusted.
              "mismatch": bool(recorded and round_seconds is not None and on_total + away_total > round_seconds + 15)}
    return {**summary, "questions": questions, "timing": timing,
            "negative_marking": float(aptitude_config(assessment).get("negative_marking") or 0)}


# ---------------------------------------------------------------- candidate endpoints

class AnswerBody(StrictModel):
    option: str | None = Field(default=None, max_length=24)
    marked: bool | None = None
    clear: bool = False
    # Optional running totals from the browser's question timer (see record_times). Unbounded
    # here on purpose: record_times caps them, and a strange value must not fail the save.
    seconds: float | None = None
    away: float | None = None
    visits: int | None = None


class BatchAnswer(AnswerBody):
    question_id: str = Field(min_length=1, max_length=32)


class BatchBody(StrictModel):
    answers: list[BatchAnswer] = Field(min_length=1, max_length=200)


def _aptitude_context(request, db, candidate_id, *, write: bool):
    from .router import candidate_context, written_configured
    c, a = candidate_context(db, candidate_id, lock=write)
    if not aptitude_config(a).get("enabled") or not c.attempt_state:
        raise HTTPException(404, "This assessment has no aptitude round")
    if write:
        persist(db, c, a, written_configured(request, a.written_policy))
    return c, a


@router.get("/candidate/aptitude/paper")
def candidate_paper(request: Request, candidate_id=Depends(require_candidate)):
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = _aptitude_context(request, db, candidate_id, write=True)
        if not round_open(c, a, "aptitude"):
            raise HTTPException(409, "The aptitude round is not open. Your saved answers are retained.")
        paper = ensure_paper(db, c, a)
        state = resolve(c.attempt_state, c.deadline, now())
        r = state["rounds"][state["index"]]
        return {**paper_view(db, c, a, paper), "round_deadline": r["deadline"], "server_time": now()}


def _save_answer(db, c: Candidate, a: Assessment, question_id: str, body: AnswerBody, timestamp: float) -> dict:
    paper = (c.attempt_state or {}).get("paper")
    item = next((q for q in (paper or {}).get("questions", []) if q["id"] == question_id), None)
    if not item:
        raise HTTPException(404, "This question is not part of your paper")
    salt = paper["salt"]
    choice = None
    if body.option is not None and not body.clear:
        choice = next((i for i in item["options"] if option_key(salt, question_id, i) == body.option), None)
        if choice is None:
            raise HTTPException(422, "This option does not belong to the question")
    row = db.scalar(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == c.id, AptitudeAnswer.question_id == question_id))
    if not row:
        row = AptitudeAnswer(candidate_id=c.id, question_id=question_id, visited_at=timestamp, changes=0)
        db.add(row)
    if body.option is not None or body.clear:
        if row.choice != choice:
            row.changes = (row.changes or 0) + 1
        row.choice = choice
        row.answered_at = timestamp if choice is not None else None
    if body.marked is not None:
        row.marked = body.marked
    row.visited_at = row.visited_at or timestamp
    row.updated_at = timestamp
    return {"question_id": question_id, "answer": option_key(salt, question_id, row.choice) if row.choice is not None else None,
            "marked": bool(row.marked), "saved_at": timestamp}


def _writable_aptitude(c, a, timestamp):
    if not round_open(c, a, "aptitude", timestamp, grace=SAVE_GRACE_SECONDS):
        raise HTTPException(409, "The aptitude round has ended. Answers saved before the deadline are retained.")


@router.put("/candidate/aptitude/answers/{question_id}")
def candidate_answer(request: Request, question_id: str, body: AnswerBody, candidate_id=Depends(require_candidate)):
    limit_candidate(candidate_id, "aptitude-answer", 120)
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = _aptitude_context(request, db, candidate_id, write=True)
        timestamp = now()
        _writable_aptitude(c, a, timestamp)
        saved = _save_answer(db, c, a, question_id, body, timestamp)
        if times := body_times({question_id: body}):
            db.flush()  # the row exists before its time is updated
            record_times(db, c, times, timestamp)
        return saved


@router.post("/candidate/aptitude/answers")
def candidate_answers(request: Request, body: BatchBody, candidate_id=Depends(require_candidate)):
    """Replay answers queued while offline; each is checked like a single save."""
    limit_candidate(candidate_id, "aptitude-batch", 12)
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        c, a = _aptitude_context(request, db, candidate_id, write=True)
        timestamp = now()
        _writable_aptitude(c, a, timestamp)
        saved = [_save_answer(db, c, a, item.question_id, AnswerBody(option=item.option, marked=item.marked, clear=item.clear), timestamp)
                 for item in body.answers]
        if times := body_times({item.question_id: item for item in body.answers}):
            db.flush()
            record_times(db, c, times, timestamp)
        return {"saved": saved}


# ---------------------------------------------------------------- answer key corrections (admin)

class KeyBody(StrictModel):
    action: Literal["set_answer", "bonus", "exclude", "reset"]
    correct_index: int | None = Field(default=None, ge=0, le=3)
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def needs_index(self):
        if self.action == "set_answer" and self.correct_index is None:
            raise ValueError("Choose the corrected answer")
        return self


@router.put("/admin/assessments/{assessment_id}/aptitude-key/{question_id}")
def correct_answer_key(request: Request, assessment_id: str, question_id: str, body: KeyBody, actor=Depends(require_admin)):
    """Fix a wrong or ambiguous question after publication; every score recomputes."""
    with request.app.state.platform.sessions.begin() as db:
        if request.app.state.platform.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        a = db.scalar(select(Assessment).where(Assessment.id == assessment_id).with_for_update())
        if not a:
            raise HTTPException(404, "Assessment was not found")
        if a.status == "draft":
            raise HTTPException(409, "Edit the question in the bank before publishing instead")
        snapshot = db.scalar(select(AptitudeSnapshot).where(AptitudeSnapshot.assessment_id == a.id, AptitudeSnapshot.question_id == question_id))
        if not snapshot:
            raise HTTPException(404, "This question is not part of the assessment")
        rounds = copy.deepcopy(a.rounds)
        overrides = rounds.setdefault("aptitude", {}).setdefault("key_overrides", {})
        if body.action == "reset":
            overrides.pop(question_id, None)
        elif body.action == "set_answer":
            overrides[question_id] = {"action": "set_answer", "correct_index": body.correct_index, "reason": body.reason, "at": now(), "by": actor}
        else:
            overrides[question_id] = {"action": body.action, "reason": body.reason, "at": now(), "by": actor}
        a.rounds = rounds
        audit(db, actor, "aptitude.key", f"{a.id}:{question_id}", f"{body.action}: {body.reason}")
        return {"question_id": question_id, "override": overrides.get(question_id)}


@router.get("/admin/assessments/{assessment_id}/aptitude")
def assessment_aptitude(request: Request, assessment_id: str, actor=Depends(require_admin)):
    """Published questions with answer keys, overrides and item statistics."""
    with request.app.state.platform.sessions() as db:
        a = db.get(Assessment, assessment_id)
        if not a:
            raise HTTPException(404, "Assessment was not found")
        snapshots = snapshot_map(db, a.id)
        stats = {qid: {"attempts": 0, "correct": 0, "wrong": 0} for qid in snapshots}
        candidate_ids = db.scalars(select(Candidate.id).where(Candidate.assessment_id == a.id)).all()
        for start in range(0, len(candidate_ids), 500):
            for row in db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id.in_(candidate_ids[start:start + 500]),
                                                              AptitudeAnswer.choice.is_not(None))):
                if row.question_id not in snapshots:
                    continue
                override = key_override(a, row.question_id)
                correct = override.get("correct_index", snapshots[row.question_id]["correct_index"])
                stats[row.question_id]["attempts"] += 1
                stats[row.question_id]["correct" if row.choice == correct else "wrong"] += 1
        return [{**payload, "override": key_override(a, qid) or None, "stats": stats.get(qid)} for qid, payload in snapshots.items()]
