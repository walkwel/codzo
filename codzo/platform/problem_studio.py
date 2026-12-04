"""Problem studio: administrators see every bank problem the way candidates do and
edit it: statement and details, function signature (which generates the drivers),
starter templates, examples, hidden tests, comparison and limits.

Edits are saved beside the original problem (``ProblemEdit``), which is never
modified, so "Restore original" always works. Draft and future assessments use the
edited version when they are published; a published assessment keeps judging the
snapshot it was published with, so nothing changes under a running drive.

Test data travels as JSON *text*: the browser edits text and never re-serialises
numbers, so 64-bit values and long decimals reach the judge exactly as typed. Large
tests (above ``LARGE_TEST_BYTES``) never travel at all: the studio shows a preview
and the draft refers to them with ``{"keep": <name>}``.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text

from .. import codegen
from ..languages import LANGUAGES
from ..platform_import import (MAX_CASE_BYTES, MAX_EXAMPLES, MAX_HIDDEN_TESTS, MAX_PACK_BYTES, ProblemImportError, _array, _build,
                               _case, _duplicate_keys, _encoded, _json_value, _metadata, _object, _validate_pack, problem_from_pack)
from ..problems import Problem, ProblemError, build_problem
from ..sandbox import SandboxError
from .database import Assessment, ImportedProblem, ProblemEdit, now
from .security import require_admin, throttle

router = APIRouter(prefix="/api/platform")
logger = logging.getLogger(__name__)

LARGE_TEST_BYTES = 64 * 1024
PREVIEW_CHARS = 280
CACHE_SIZE = 32
RUN_TIMEOUT_SECONDS = 240
PACK_FIELDS = {"title", "statement", "difficulty", "category", "tags", "function", "structs", "comparator", "limits", "languages",
               "starter_code"}
# What the driver preview shows around the candidate's code.
PLACEHOLDER = {"python": "# … the candidate's Solution class …", "java": "// … the candidate's Solution class …",
               "cpp": "// … the candidate's Solution class …", "c": "/* … the candidate's function … */"}
# The generated program files worth reading, in reading order; shared runtime
# libraries (cz_runtime.py, Cz.java) are left out.
DRIVER_FILES = {"python": ("solution.py", "main.py"), "java": ("Solution.java", "Main.java"), "cpp": ("main.cpp",), "c": ("main.c",)}
COMMENT = {"python": "#", "java": "//", "cpp": "//", "c": "//"}
FAILURES = (ProblemImportError, ProblemError, ValueError, TypeError, KeyError, RecursionError)


# ---------------------------------------------------------------- JSON text

def json_text(value: Any) -> str:
    """Compact, readable JSON for the editor (spaces after separators)."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))


def _reject_constant(name: str):
    raise ValueError(f"{name} is not a valid JSON number")


def parse_json_text(value: Any, path: str) -> Any:
    """Strict JSON from the editor: no duplicate keys, NaN or Infinity."""
    if not isinstance(value, str):
        raise ProblemImportError(f"{path}: write a JSON value")
    if not value.strip():
        raise ProblemImportError(f"{path}: is empty; write a JSON value such as [] or 0")
    if len(value.encode("utf-8")) > MAX_CASE_BYTES:
        raise ProblemImportError(f"{path}: exceeds the 1 MiB test-case limit")
    try:
        parsed = json.loads(value, object_pairs_hook=_duplicate_keys, parse_constant=_reject_constant)
        _json_value(parsed)
    except json.JSONDecodeError as exc:
        raise ProblemImportError(f"{path}: is not valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})") from None
    except ProblemImportError as exc:
        raise ProblemImportError(f"{path}: {str(exc).split(': ', 1)[-1]}") from None
    except (ValueError, RecursionError) as exc:
        raise ProblemImportError(f"{path}: is not valid JSON ({exc})") from None
    return parsed


_PATHS = ((re.compile(r"\bexamples\[(\d+)\](?:\.(input|output|name|explanation))?"), "Example"),
          (re.compile(r"\bhidden_tests\[(\d+)\](?:\.(input|output|name|explanation|library))?"), "Hidden test"))


def friendly(message: str) -> str:
    """'hidden_tests[2].input: …' reads as 'Hidden test 3 input: …' in the studio."""
    for pattern, label in _PATHS:
        message = pattern.sub(lambda m: f"{label} {int(m.group(1)) + 1}" + (f" {m.group(2)}" if m.group(2) else ""), message)
    return message


# ---------------------------------------------------------------- problems

def _installed(app, problem_id: str) -> Problem | None:
    store = app.state.store
    return store.get(problem_id) if problem_id in store else None


def edited_problem(app, edit: ProblemEdit) -> Problem:
    """The edited version of a problem, built once per revision in each process.
    Callers must treat it as read-only (it is shared)."""
    cache = getattr(app.state, "problem_edit_cache", None)
    if cache is None:
        cache = app.state.problem_edit_cache = {}
    key = (edit.problem_id, edit.revision, edit.updated_at)
    problem = cache.get(key)
    if problem is None:
        problem = _build(copy.deepcopy(edit.payload), _installed(app, edit.problem_id), verify_library=False)
        while len(cache) >= CACHE_SIZE:
            cache.pop(next(iter(cache)))
        cache[key] = problem
    return problem


def current_state(app, db, problem_id: str) -> dict[str, Any]:
    """The problem as it is now (edited or original) and its hidden tests in stored form."""
    installed = _installed(app, problem_id)
    imported = None if installed else db.get(ImportedProblem, problem_id)
    if installed is None and imported is None:
        raise HTTPException(404, f"Problem {problem_id!r} was not found")
    edit = db.get(ProblemEdit, problem_id)
    if edit:
        try:
            problem = edited_problem(app, edit)
        except FAILURES as exc:
            raise HTTPException(409, f"The saved edit of this problem can no longer be loaded ({friendly(str(exc))}). "
                                     "Restore the original to continue.") from None
        stored = edit.payload["hidden_tests"]
    elif installed is not None:
        problem = installed
        stored = [{"name": t.name, "library": t.input_path.stem} if t.input_path is not None else _case(installed, t)
                  for t in installed.hidden]
    else:
        problem = problem_from_pack(imported.payload)
        stored = imported.payload["hidden_tests"]
    return {"problem": problem, "source": "library" if installed is not None else "import", "edit": edit, "base": installed,
            "stored": {case["name"]: case for case in stored}}


def _signature_key(meta: dict[str, Any]) -> str:
    return json.dumps({"function": meta.get("function"), "structs": meta.get("structs") or {}}, sort_keys=True)


def compose(state: dict[str, Any], problem_id: str, draft: Any) -> tuple[dict[str, Any], Problem]:
    """Validate a studio draft into (stored payload, judge-ready problem)."""
    draft = _object(draft, "draft")
    pack = _object(draft.get("pack"), "pack")
    unknown = sorted(set(pack) - PACK_FIELDS - {"schema_version", "id"})
    if unknown:
        raise ProblemImportError(f"pack: unknown field(s): {', '.join(unknown)}")
    examples = []
    for i, case in enumerate(_array(draft.get("examples"), "examples", 1, MAX_EXAMPLES)):
        case = _object(case, f"examples[{i}]", {"key", "name", "input", "output", "explanation"})
        entry = {"input": parse_json_text(case.get("input"), f"examples[{i}].input"),
                 "output": parse_json_text(case.get("output"), f"examples[{i}].output")}
        if isinstance(case.get("name"), str) and case["name"].strip():
            entry["name"] = case["name"].strip()
        if isinstance(case.get("explanation"), str) and case["explanation"].strip():
            entry["explanation"] = case["explanation"].strip()
        examples.append(entry)
    # Parameters renamed in the studio ({old: new}); kept tests stored as named inputs
    # follow them. Installed tests are positional, so they need no change.
    renames = draft.get("renames") or {}
    if not isinstance(renames, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in renames.items()):
        raise ProblemImportError("renames: must map earlier parameter names to new ones")
    hidden = []
    for i, case in enumerate(_array(draft.get("hidden_tests"), "hidden_tests", 1, MAX_HIDDEN_TESTS)):
        case = _object(case, f"hidden_tests[{i}]", {"key", "name", "input", "output", "explanation", "keep"})
        name = case["name"].strip() if isinstance(case.get("name"), str) and case["name"].strip() else f"hidden-{i + 1}"
        if case.get("keep") is not None:
            kept = state["stored"].get(case["keep"])
            if kept is None:
                raise ProblemImportError(f"hidden_tests[{i}]: this test changed since the studio opened; reload the studio")
            entry = {**kept, "name": name}
            if renames and isinstance(entry.get("input"), dict):
                entry["input"] = {renames.get(key, key): value for key, value in entry["input"].items()}
        else:
            entry = {"name": name, "input": parse_json_text(case.get("input"), f"hidden_tests[{i}].input"),
                     "output": parse_json_text(case.get("output"), f"hidden_tests[{i}].output")}
            if isinstance(case.get("explanation"), str) and case["explanation"].strip():
                entry["explanation"] = case["explanation"].strip()
        hidden.append(entry)
    raw = {**{key: value for key, value in pack.items() if key in PACK_FIELDS}, "schema_version": 1, "id": problem_id,
           "examples": examples, "hidden_tests": hidden}
    function = raw.get("function")
    if isinstance(function, dict) and function.get("output_param") in (None, ""):
        # Only void functions name an output parameter; the editor sends an empty one.
        raw["function"] = {key: value for key, value in function.items() if key != "output_param"}
    starters = raw.get("starter_code")
    if isinstance(starters, dict):
        # A language left on the generated template sends nothing (or nothing but blanks).
        starters = {lang: code for lang, code in starters.items() if not (isinstance(code, str) and not code.strip())}
        raw["starter_code"] = starters
    if not raw.get("starter_code"):
        raw.pop("starter_code", None)
    base = state["base"]
    custom = state["problem"].comparator.type == "custom"
    if custom:
        # The installed checker reads the installed parameters: its signature and
        # comparison stay as installed.
        installed = _metadata(base)
        raw.update(comparator={"type": "custom"}, function=installed["function"], structs=installed["structs"])
    _json_value(raw)
    if len(_encoded(raw)) > MAX_PACK_BYTES:
        raise ProblemImportError("tests: the edited tests exceed 8 MiB; keep large tests as installed instead of pasting them")
    _validate_pack(raw, library_tests=base is not None, custom_checker=custom)
    verify = base is not None and _signature_key(raw) != _signature_key(_metadata(base))
    problem = _build(raw, base, verify_library=verify)
    stored = {**_metadata(problem), "examples": [_case(problem, test) for test in problem.examples],
              "hidden_tests": [{"name": test.name, "library": test.input_path.stem} if test.input_path is not None else _case(problem, test)
                               for test in problem.hidden]}
    return stored, problem


# ---------------------------------------------------------------- editor document

def _test_size(test) -> int:
    if test.input_path is not None:
        size = test.input_path.stat().st_size
        return size + (test.expected_path.stat().st_size if test.expected_path is not None else 0)
    return len((test.input_text or "").encode("utf-8")) + len(_encoded(test.expected()))


def _head(path, fallback: str) -> str:
    if path is not None:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(PREVIEW_CHARS)
    return fallback[:PREVIEW_CHARS]


def editor_case(problem: Problem, test) -> dict[str, Any]:
    size = _test_size(test)
    entry = {"key": test.name, "name": test.name, "size": size, "library": test.input_path is not None,
             "explanation": test.explanation or ""}
    if size > LARGE_TEST_BYTES:
        entry.update(large=True, input=None, output=None, preview_input=_head(test.input_path, test.input_text or ""),
                     preview_output=_head(test.expected_path, json_text(test.expected()) if test.expected_path is None else ""))
    else:
        entry.update(large=False, input=json_text(_case(problem, test)["input"]), output=json_text(test.expected()))
    return entry


def usage(db, problem_id: str) -> dict[str, list]:
    draft, published = [], []
    for assessment in db.scalars(select(Assessment).where(Assessment.status != "archived").order_by(Assessment.created_at.desc())):
        if any(entry.get("problem_id") == problem_id for test_set in assessment.sets or [] for entry in test_set.get("problems") or []):
            (draft if assessment.status == "draft" else published).append(
                {"id": assessment.id, "title": assessment.title, "status": assessment.status})
    return {"draft": draft, "published": published}


def driver_text(signature, language: str) -> str:
    """The program the judge compiles around a candidate's code, generated from the
    signature (read-only: change the signature to change it)."""
    files = codegen.build_program(signature, language, PLACEHOLDER[language])
    names = [name for name in DRIVER_FILES[language] if name in files]
    if len(names) == 1:
        return files[names[0]]
    mark = COMMENT[language]
    return "\n\n".join(f"{mark} ===== {name} =====\n{files[name].rstrip()}" for name in names) + "\n"


def studio_document(app, db, problem_id: str) -> dict[str, Any]:
    state = current_state(app, db, problem_id)
    problem, edit = state["problem"], state["edit"]
    custom = problem.comparator.type == "custom"
    pack = {key: value for key, value in _metadata(problem).items() if key in PACK_FIELDS}
    pack["languages"] = list(problem.languages) + [lang for lang in problem.unsupported if lang not in problem.languages]
    return {
        "id": problem_id, "source": state["source"], "edited": edit is not None,
        "revision": edit.revision if edit else 0, "updated_at": edit.updated_at if edit else None,
        "custom_checker": custom, "signature_locked": custom,
        "pack": pack,
        "examples": [editor_case(problem, test) for test in problem.examples],
        "hidden_tests": [editor_case(problem, test) for test in problem.hidden],
        "languages": list(problem.languages), "unsupported_languages": dict(problem.unsupported),
        "generated_starter": problem.generated_starter_code(), "starter_code": problem.starter_code(),
        "drivers": {lang: driver_text(problem.signature, lang) for lang in problem.languages},
        "limits_by_language": {lang: dict(zip(("time_ms", "memory_mb"), problem.limits.for_language(LANGUAGES[lang])))
                               for lang in problem.languages},
        "usage": usage(db, problem_id),
        "large_test_bytes": LARGE_TEST_BYTES,
    }


def _signature_preview(pack: dict[str, Any]) -> Problem:
    """Signature and languages only, so the preview shows starter code and drivers
    while tests are still being written."""
    raw = {"id": "preview", "function": pack.get("function"), "structs": pack.get("structs") or {},
           "languages": pack.get("languages") or list(LANGUAGES), "comparator": "exact"}
    return build_problem(raw, directory=None, statement="")


# ---------------------------------------------------------------- endpoints

def _audit(db, actor, action, subject, detail=""):
    from .router import audit
    audit(db, actor, action, subject, detail)


@router.get("/admin/problems/{problem_id}/studio")
def studio_get(request: Request, problem_id: str, actor=Depends(require_admin)):
    with request.app.state.platform.sessions() as db:
        return studio_document(request.app, db, problem_id)


@router.post("/admin/problems/{problem_id}/studio/check")
def studio_check(request: Request, problem_id: str, draft: dict[str, Any] = Body(...), actor=Depends(require_admin)):
    """Validate a draft without saving: starter code and drivers for its signature,
    and the first problem in its tests, if any."""
    with request.app.state.platform.sessions() as db:
        state = current_state(request.app, db, problem_id)
    result: dict[str, Any] = {"ok": False, "error": None, "signature_error": None, "languages": [], "unsupported_languages": {},
                              "generated_starter": {}, "starter_code": {}, "drivers": {}, "warnings": [], "counts": {}}
    pack = draft.get("pack") if isinstance(draft, dict) else None
    if state["problem"].comparator.type == "custom" and isinstance(pack, dict):
        installed = _metadata(state["base"])
        pack = {**pack, "function": installed["function"], "structs": installed["structs"]}
    try:
        if not isinstance(pack, dict):
            raise ProblemImportError("pack: must be a JSON object")
        preview = _signature_preview(pack)
        overrides = {lang: code for lang, code in (pack.get("starter_code") or {}).items()
                     if isinstance(code, str) and code.strip() and lang in preview.languages}
        result.update(languages=preview.languages, unsupported_languages=dict(preview.unsupported),
                      generated_starter=preview.generated_starter_code(),
                      starter_code={**preview.generated_starter_code(), **overrides},
                      drivers={lang: driver_text(preview.signature, lang) for lang in preview.languages})
    except FAILURES as exc:
        result["signature_error"] = friendly(str(exc))
    try:
        _, problem = compose(state, problem_id, draft)
    except FAILURES as exc:
        result["error"] = friendly(str(exc))
        return result
    warnings = []
    if len(problem.hidden) < 5:
        warnings.append("Use at least five varied hidden tests, including boundary cases, before publishing.")
    warnings += [f"{LANGUAGES[lang].name} is unavailable: {reason}" for lang, reason in problem.unsupported.items()]
    result.update(ok=True, warnings=warnings, counts={"examples": len(problem.examples), "hidden_tests": len(problem.hidden)},
                  limits_by_language={lang: dict(zip(("time_ms", "memory_mb"), problem.limits.for_language(LANGUAGES[lang])))
                                      for lang in problem.languages})
    return result


@router.put("/admin/problems/{problem_id}/studio")
def studio_save(request: Request, problem_id: str, draft: dict[str, Any] = Body(...), actor=Depends(require_admin)):
    app = request.app
    database = app.state.platform
    with database.sessions() as db:
        state = current_state(app, db, problem_id)
    try:
        stored, problem = compose(state, problem_id, draft)
    except FAILURES as exc:
        raise HTTPException(422, friendly(str(exc))) from None
    revision = draft.get("revision")
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        edit = db.scalar(select(ProblemEdit).where(ProblemEdit.problem_id == problem_id).with_for_update())
        current = edit.revision if edit else 0
        if revision != current:
            raise HTTPException(409, "This problem was changed in another tab or by another administrator. Reload the studio before saving.")
        if edit:
            edit.payload, edit.revision, edit.updated_at, edit.updated_by = stored, current + 1, now(), actor
        else:
            db.add(ProblemEdit(problem_id=problem_id, payload=stored, revision=1, updated_by=actor))
        _audit(db, actor, "problem.edit", problem_id,
               f"revision {current + 1}: {len(problem.examples)} examples, {len(problem.hidden)} hidden tests")
    with database.sessions() as db:
        return studio_document(app, db, problem_id)


@router.delete("/admin/problems/{problem_id}/studio")
def studio_restore(request: Request, problem_id: str, revision: int | None = None, actor=Depends(require_admin)):
    """Discard the edits: the original problem is used again from now on."""
    database = request.app.state.platform
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        edit = db.scalar(select(ProblemEdit).where(ProblemEdit.problem_id == problem_id).with_for_update())
        if not edit:
            raise HTTPException(409, "This problem has no edits to discard")
        if revision is not None and revision != edit.revision:
            raise HTTPException(409, "This problem was changed in another tab or by another administrator. Reload the studio first.")
        db.delete(edit)
        _audit(db, actor, "problem.restore", problem_id, f"edit revision {edit.revision} discarded")
    with database.sessions() as db:
        return studio_document(request.app, db, problem_id)


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["c", "cpp", "java", "python"]
    code: str = Field(min_length=1, max_length=64000)
    mode: Literal["run", "submit"] = "run"
    # The unsaved studio draft to run against; omitted: the saved version.
    draft: dict[str, Any] | None = None


@router.post("/admin/problems/{problem_id}/studio/run")
async def studio_run(request: Request, problem_id: str, body: RunBody, actor=Depends(require_admin)):
    """Run code against the problem as candidates would, with every test's details
    visible to the administrator (hidden tests included)."""
    await asyncio.to_thread(throttle, request, "studio_run", 40, 60)

    def prepare() -> Problem:
        with request.app.state.platform.sessions() as db:
            state = current_state(request.app, db, problem_id)
        return state["problem"] if body.draft is None else compose(state, problem_id, body.draft)[1]

    try:
        problem = await asyncio.to_thread(prepare)
    except FAILURES as exc:
        raise HTTPException(422, friendly(str(exc))) from None
    if body.language not in problem.languages:
        raise HTTPException(422, f"{LANGUAGES[body.language].name} is not available for this problem")
    try:
        result = await asyncio.wait_for(request.app.state.judge.judge(problem, body.language, body.code, mode=body.mode,
                                                                      stop_on_failure=False, reveal_hidden=True),
                                        timeout=RUN_TIMEOUT_SECONDS)
    except SandboxError as exc:
        logger.warning("Problem studio run could not reach the sandbox: %s", exc)
        raise HTTPException(503, "The code runner (go-judge sandbox) is not reachable. Start it, then run again.") from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "The run took too long and was stopped.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return result.model_dump(mode="json")
