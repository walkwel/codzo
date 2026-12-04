"""Data-only problem imports and immutable problem snapshots.

Public imports are deliberately narrower than trusted filesystem manifests: no
paths, scripts, checkers, reference solutions, YAML tags or executable generators.
The same type system and judge TestCase objects used by the compiler core remain
the authority for argument serialization and expected output validation.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from .languages import LANGUAGES
from .problems import Comparator, Problem, ProblemError, TestCase, build_problem, parse_input, serialize_input
from .types import Type, parse_type, validate_identifier, validate_value

MAX_PACK_BYTES = 8 * 1024 * 1024
MAX_CASE_BYTES = 1024 * 1024
MAX_HIDDEN_TESTS = 500
MAX_EXAMPLES = 20
MAX_JSON_NODES = 250_000
MAX_JSON_DEPTH = 48
MAX_STARTER_CHARS = 20_000
SAFE_COMPARATORS = frozenset({"exact", "unordered", "unordered_deep", "float"})
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
# An installed library test file stem, e.g. "007-large-complete" (never a path).
_LIBRARY_TEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
_FIELDS = {
    "schema_version", "id", "title", "statement", "difficulty", "category", "tags", "function",
    "structs", "comparator", "limits", "languages", "examples", "hidden_tests", "starter_code",
}


class ProblemImportError(ValueError):
    """A reviewable authoring error, suitable for an authenticated admin response."""


def _error(path: str, message: str) -> None:
    raise ProblemImportError(f"{path}: {message}")


def _object(value: Any, path: str, allowed: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        _error(path, "must be a JSON object")
    if allowed is not None:
        extra = sorted(set(value) - allowed)
        if extra:
            _error(path, f"unknown field(s): {', '.join(extra)}")
    return value


def _text(value: Any, path: str, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        _error(path, "must be a string")
    if not empty and not value.strip():
        _error(path, "must not be empty")
    if len(value) > maximum:
        _error(path, f"must have at most {maximum} characters")
    if "\x00" in value:
        _error(path, "must not contain a null character")
    return value


def _integer(value: Any, path: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        _error(path, f"must be an integer between {minimum} and {maximum}")
    return value


def _array(value: Any, path: str, minimum: int, maximum: int) -> list[Any]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        _error(path, f"must be an array with {minimum} to {maximum} items")
    return value


def _json_value(value: Any, *, bounded: bool = True) -> None:
    """Reject Python objects, cycles, nonfinite numbers and abusive JSON nesting."""
    stack = [iter((value,))]
    nodes = 0
    while stack:
        try:
            item = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        nodes += 1
        if len(stack) > MAX_JSON_DEPTH or (bounded and nodes > MAX_JSON_NODES):
            _error("pack", "JSON is too deeply nested or contains too many values")
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                _error("pack", "JSON object keys must be strings")
            stack.append(iter(item.values()))
        elif type(item) is list:
            stack.append(iter(item))
        elif type(item) is float:
            if not math.isfinite(item):
                _error("pack", "NaN and Infinity are not valid JSON numbers")
        elif item is not None and type(item) not in (str, int, bool):
            _error("pack", "only JSON objects, arrays, strings, finite numbers, booleans and null are allowed")


def _duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            _error("pack", f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _encoded(value: Any) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise ProblemImportError("pack: must contain valid UTF-8 JSON values") from exc


def _decode(payload: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(payload, str):
        try:
            size = len(payload.encode("utf-8"))
        except UnicodeError as exc:
            raise ProblemImportError("pack: must be valid UTF-8 JSON") from exc
        if size > MAX_PACK_BYTES:
            _error("pack", "exceeds the 8 MiB import limit")
        try:
            payload = json.loads(payload, object_pairs_hook=_duplicate_keys)
        except (json.JSONDecodeError, RecursionError, ValueError) as exc:
            if isinstance(exc, ProblemImportError):
                raise
            raise ProblemImportError("pack: invalid JSON; paste the object without Markdown code fences") from exc
    _json_value(payload)
    _object(payload, "pack", _FIELDS)
    if len(_encoded(payload)) > MAX_PACK_BYTES:
        _error("pack", "exceeds the 8 MiB import limit")
    # Detach canonical data from the caller's mutable object.
    return json.loads(_encoded(payload))


def _signature_shape(raw: dict[str, Any]) -> None:
    fn = _object(raw.get("function"), "function", {"name", "params", "returns", "output_param"})
    _text(fn.get("name"), "function.name", 64)
    _text(fn.get("returns"), "function.returns", 128)
    params = _array(fn.get("params"), "function.params", 1, 16)
    for i, param in enumerate(params):
        _object(param, f"function.params[{i}]", {"name", "type"})
        _text(param.get("name"), f"function.params[{i}].name", 64)
        _text(param.get("type"), f"function.params[{i}].type", 128)
    if "output_param" in fn and fn["output_param"] is not None:
        _text(fn["output_param"], "function.output_param", 64)
    structs = _object(raw.get("structs", {}), "structs")
    if len(structs) > 16:
        _error("structs", "at most 16 struct definitions are allowed")
    for name, fields in structs.items():
        _text(name, "struct name", 64)
        validate_identifier(name, "struct name")
        for i, field in enumerate(_array(fields, f"structs.{name}", 1, 32)):
            _object(field, f"structs.{name}[{i}]", {"name", "type"})
            _text(field.get("name"), f"structs.{name}[{i}].name", 64)
            _text(field.get("type"), f"structs.{name}[{i}].type", 128)

    # The core parser checks recursive structs. Preflight also bounds repeated
    # expansion so a small, heavily branching type graph cannot exhaust codegen.
    names = set(structs)
    dependencies = {
        name: [node.name for f in fields for node in parse_type(f["type"], names).walk() if node.kind == "struct"]
        for name, fields in structs.items()
    }
    memo: dict[str, int] = {}

    def expansion(name: str, ancestors: tuple[str, ...] = ()) -> int:
        if name in ancestors:
            _error("structs", "recursive struct definitions are not supported")
        if name not in memo:
            cost = 1
            for child in dependencies[name]:
                cost += expansion(child, ancestors + (name,))
                if cost > 256:
                    _error("structs", "struct dependency graph is too complex")
            memo[name] = cost
        return memo[name]

    for name in structs:
        expansion(name)


def _case_shape(value: Any, path: str) -> dict[str, Any]:
    case = _object(value, path, {"name", "input", "output", "explanation"})
    _object(case.get("input"), f"{path}.input")
    if "output" not in case:
        _error(path, "output is required, including when the expected result is null, false or empty")
    if "name" in case:
        _text(case["name"], f"{path}.name", 100)
    if case.get("explanation") is not None:
        _text(case["explanation"], f"{path}.explanation", 4000, empty=True)
    if len(_encoded(case)) > MAX_CASE_BYTES:
        _error(path, "exceeds the 1 MiB test-case limit")
    return case


def _starter_shape(raw: dict[str, Any]) -> None:
    """Optional per-language starter templates shown to candidates instead of the
    generated ones. The judge's driver is always generated from the signature."""
    starters = _object(raw.get("starter_code", {}), "starter_code", set(LANGUAGES))
    for lang, code in starters.items():
        _text(code, f"starter_code.{lang}", MAX_STARTER_CHARS)


def _library_case_shape(value: Any, path: str) -> dict[str, Any]:
    case = _object(value, path, {"name", "library"})
    _text(case.get("name"), f"{path}.name", 100)
    stem = _text(case.get("library"), f"{path}.library", 100)
    if not _LIBRARY_TEST.fullmatch(stem):
        _error(f"{path}.library", "must name an installed test file")
    return case


def _validate_pack(raw: dict[str, Any], *, library_tests: bool = False, custom_checker: bool = False) -> None:
    """Imports use the defaults. Edits of an installed library problem may also keep
    hidden tests as references to its installed files and keep its installed
    custom checker (``library_tests`` / ``custom_checker``)."""
    _integer(raw.get("schema_version", 1), "schema_version", 1, 1)
    pid = _text(raw.get("id"), "id", 80)
    if not _ID.fullmatch(pid):
        _error("id", "use lowercase letters, digits and hyphens; begin with a letter or digit")
    _text(raw.get("title"), "title", 160)
    _text(raw.get("statement"), "statement", 100_000)
    if raw.get("difficulty", "Medium") not in ("Easy", "Medium", "Hard"):
        _error("difficulty", "must be Easy, Medium or Hard")
    _text(raw.get("category", "General"), "category", 100)
    tags = _array(raw.get("tags", []), "tags", 0, 20)
    for i, tag in enumerate(tags):
        _text(tag, f"tags[{i}]", 40)
    if len(set(tags)) != len(tags):
        _error("tags", "duplicate tags are not allowed")
    _signature_shape(raw)
    comparator = raw.get("comparator", "exact")
    if isinstance(comparator, str):
        comparator = {"type": comparator}
    comparator = _object(comparator, "comparator", {"type", "tolerance"})
    if comparator.get("type", "exact") not in SAFE_COMPARATORS and not (custom_checker and comparator.get("type") == "custom"):
        _error("comparator.type", "must be exact, unordered, unordered_deep or float; executable custom checkers cannot be imported")
    if "tolerance" in comparator:
        tolerance = comparator["tolerance"]
        if comparator.get("type") != "float" or type(tolerance) not in (int, float) or not 0 < tolerance <= 1:
            _error("comparator.tolerance", "requires the float comparator and a positive number no greater than 1")
    limits = _object(raw.get("limits", {}), "limits", {"time_ms", "memory_mb", "per_language"})
    _integer(limits.get("time_ms", 1000), "limits.time_ms", 100, 10_000)
    _integer(limits.get("memory_mb", 256), "limits.memory_mb", 32, 1024)
    overrides = _object(limits.get("per_language", {}), "limits.per_language", set(LANGUAGES))
    for lang, override in overrides.items():
        _object(override, f"limits.per_language.{lang}", {"time_ms", "memory_mb"})
        if "time_ms" in override:
            _integer(override["time_ms"], f"limits.per_language.{lang}.time_ms", 100, 10_000)
        if "memory_mb" in override:
            _integer(override["memory_mb"], f"limits.per_language.{lang}.memory_mb", 32, 1024)
    languages = _array(raw.get("languages", list(LANGUAGES)), "languages", 1, len(LANGUAGES))
    if any(not isinstance(lang, str) or lang not in LANGUAGES for lang in languages):
        _error("languages", f"choose from {', '.join(LANGUAGES)}")
    if len(set(languages)) != len(languages):
        _error("languages", "duplicate languages are not allowed")
    _starter_shape(raw)
    names: set[str] = set()
    for key, maximum in (("examples", MAX_EXAMPLES), ("hidden_tests", MAX_HIDDEN_TESTS)):
        for i, value in enumerate(_array(raw.get(key), key, 1, maximum), 1):
            if key == "hidden_tests" and library_tests and isinstance(value, dict) and "library" in value:
                case = _library_case_shape(value, f"{key}[{i - 1}]")
            else:
                case = _case_shape(value, f"{key}[{i - 1}]")
            name = case.get("name", f"{'example' if key == 'examples' else 'hidden'}-{i}")
            if name in names:
                _error(key, f"duplicate test-case name {name!r}")
            names.add(name)


def _library_case(problem: Problem, base: Problem | None, case: dict[str, Any], path: str, verify: bool) -> TestCase:
    """A hidden test kept as a reference to an installed library test file."""
    if base is None or base.directory is None:
        _error(path, "refers to an installed test, but this problem has no installed tests")
    stem = case["library"]
    folder = (base.directory / "tests").resolve()
    source, expected = (folder / f"{stem}.in").resolve(), (folder / f"{stem}.out").resolve()
    if source.parent != folder or expected.parent != folder or not source.is_file() or not expected.is_file():
        _error(path, f"the installed test {stem!r} is not available")
    test = TestCase(name=case["name"], hidden=True, input_path=source, expected_path=expected)
    if verify:
        # Installed tests were generated for the installed signature; after a signature
        # edit each one must still be a valid input and output for the new one.
        from .codegen.runtime import cz_runtime
        sig = problem.signature
        try:
            values = cz_runtime.parse_values(test.read_input())
            if len(values) != len(sig.params):
                raise ValueError(f"it has {len(values)} input values but the function takes {len(sig.params)} parameters")
            serialize_input(sig, {param.name: value for param, value in zip(sig.params, values)})
            validate_value(test.expected(), sig.result_type, sig.structs, "output")
        except (ValueError, KeyError, OSError) as exc:
            _error(path, f"the installed test {stem!r} does not fit this signature: {exc}")
    return test


def _apply_starters(problem: Problem, starters: dict[str, str]) -> None:
    for lang, code in starters.items():
        if lang not in problem.languages:
            _error(f"starter_code.{lang}", f"{LANGUAGES[lang].name} is not available for this problem")
        if problem.signature.function not in code:
            _error(f"starter_code.{lang}", f"must keep the function {problem.signature.function}, which the judge calls")
    problem.starter_overrides = dict(starters)


def _build(raw: dict[str, Any], base: Problem | None = None, *, verify_library: bool = True) -> Problem:
    """A judge-ready problem from a validated pack. ``base`` is the installed library
    problem behind an edit: it resolves installed-test references and supplies its
    trusted custom checker. Imports and snapshots never carry either."""
    comparator = raw.get("comparator") or {}
    custom = (comparator if isinstance(comparator, str) else comparator.get("type")) == "custom"
    if custom:
        if base is None or base.comparator.type != "custom" or base.comparator.checker is None:
            _error("comparator", "a custom checker is available only for its installed library problem")
        raw = {**raw, "comparator": {"type": "exact"}}
    problem = build_problem(raw, directory=None, statement=raw["statement"])
    for i, (case, test) in enumerate(zip(raw["examples"], problem.examples), 1):
        test.name = case.get("name", f"example-{i}")
    for i, case in enumerate(raw["hidden_tests"], 1):
        if "library" in case:
            problem.hidden.append(_library_case(problem, base, case, f"hidden_tests[{i - 1}]", verify_library))
            continue
        try:
            text = serialize_input(problem.signature, case["input"])
            validate_value(case["output"], problem.signature.result_type, problem.signature.structs, "output")
        except (ValueError, KeyError) as exc:
            raise ProblemImportError(f"hidden_tests[{i - 1}]: {exc}") from exc
        problem.hidden.append(TestCase(
            name=case.get("name", f"hidden-{i}"), hidden=True, input_text=text,
            expected_value=case["output"], explanation=case.get("explanation"),
        ))
    for key in ("examples", "hidden_tests"):
        for i, case in enumerate(raw[key]):
            if "library" in case:
                continue
            for param in problem.signature.params:
                _validate_transport(case["input"][param.name], param.type, problem.signature.structs,
                                    f"{key}[{i}].input.{param.name}")
            _validate_transport(case["output"], problem.signature.result_type, problem.signature.structs,
                                f"{key}[{i}].output", expected=True)
    if not problem.languages:
        _error("languages", "none of the selected languages supports this function signature")
    _apply_starters(problem, raw.get("starter_code") or {})
    if custom:
        problem.comparator = Comparator(type="custom", checker=base.comparator.checker)
    if base is not None and base.directory is not None and (custom or any("library" in c for c in raw["hidden_tests"])):
        problem.directory = base.directory
    return problem


def _validate_transport(value: Any, kind: Type, structs: Any, path: str, *, expected: bool = False) -> None:
    """Check JSON representations that would otherwise change inside a driver.

    The core's type validator deliberately accepts loose integer map keys and
    level-order arrays. Authored tests must have unambiguous, achievable outputs.
    """
    if kind.kind == "double":
        try:
            finite = math.isfinite(float(value))
        except OverflowError:
            finite = False
        if not finite:
            _error(path, "number exceeds the finite double range")
    elif kind.kind in ("array", "list"):
        for i, child in enumerate(value):
            _validate_transport(child, kind.elem, structs, f"{path}[{i}]", expected=expected)
    elif kind.kind == "map":
        for key, child in value.items():
            if kind.key.kind in ("int", "long") and str(int(key)) != key:
                _error(path, "integer map keys must use canonical decimal strings, such as 0, 1 or -2")
            if kind.key.kind == "char":
                validate_value(key, kind.key, structs, f"{path} key")
            _validate_transport(child, kind.elem, structs, f"{path}[{key!r}]", expected=expected)
    elif kind.kind == "struct":
        for field in structs[kind.name].fields:
            _validate_transport(value[field.name], field.type, structs, f"{path}.{field.name}", expected=expected)
    elif kind.kind == "TreeNode":
        available = 1
        for child in value:
            if available == 0:
                _error(path, "level-order tree has entries with no reachable parent")
            available += 1 if child is not None else -1
        if expected and value and value[-1] is None:
            _error(path, "remove trailing null entries from expected TreeNode output; drivers omit them")


def _case(problem: Problem, test: TestCase) -> dict[str, Any]:
    return {
        "name": test.name, "input": parse_input(problem.signature, test.read_input()), "output": json.loads(_encoded(test.expected())),
        **({"explanation": test.explanation} if test.explanation is not None else {}),
    }


def _metadata(problem: Problem) -> dict[str, Any]:
    """Every pack field except the test cases."""
    sig = problem.signature
    comparator: dict[str, Any] = {"type": problem.comparator.type}
    if problem.comparator.tolerance is not None:
        comparator["tolerance"] = problem.comparator.tolerance
    return {
        "schema_version": 1, "id": problem.id, "title": problem.title, "statement": problem.statement,
        "difficulty": problem.difficulty, "category": problem.category, "tags": list(problem.tags),
        "function": {"name": sig.function, "params": [{"name": p.name, "type": str(p.type)} for p in sig.params],
                     "returns": str(sig.returns), **({"output_param": sig.output_param} if sig.output_param is not None else {})},
        "structs": {name: [{"name": f.name, "type": str(f.type)} for f in struct.fields] for name, struct in sig.structs.items()},
        "comparator": comparator,
        "limits": {"time_ms": problem.limits.time_ms, "memory_mb": problem.limits.memory_mb,
                   "per_language": {lang: dict(limits) for lang, limits in problem.limits.per_language.items()}},
        "languages": list(problem.languages),
        **({"starter_code": dict(problem.starter_overrides)} if problem.starter_overrides else {}),
    }


def _as_pack(problem: Problem) -> dict[str, Any]:
    return {**_metadata(problem), "examples": [_case(problem, test) for test in problem.examples],
            "hidden_tests": [_case(problem, test) for test in problem.hidden]}


def parse_problem_pack(payload: dict[str, Any] | str) -> tuple[dict[str, Any], Problem]:
    """Validate one data-only problem and return canonical JSON plus a judge-ready problem.

    Does not persist, execute candidate/checker code or write files. Persistence
    must reject collisions, so a new version receives a new id and existing
    published assessments retain their frozen problem snapshot.
    """
    raw = _decode(payload)
    try:
        _validate_pack(raw)
        problem = _build(raw)
        canonical = _as_pack(problem)
    except ProblemImportError:
        raise
    except (ProblemError, ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ProblemImportError(str(exc)) from exc
    return canonical, problem


def problem_from_pack(payload: dict[str, Any] | str) -> Problem:
    return parse_problem_pack(payload)[1]


def preview_problem_pack(payload: dict[str, Any] | str) -> dict[str, Any]:
    canonical, problem = parse_problem_pack(payload)
    warnings = [f"{LANGUAGES[lang].name} is unavailable: {reason}" for lang, reason in problem.unsupported.items()]
    if len(problem.hidden) < 5:
        warnings.append("Use at least five varied hidden tests, including boundary cases, before publishing.")
    warnings.append("Import validates types and structure. Review expected answers against an independent solution before publishing.")
    return {"problem": {
        "id": problem.id, "title": problem.title, "difficulty": problem.difficulty, "category": problem.category,
        "tags": problem.tags, "statement": problem.statement, "languages": problem.languages,
        "examples": len(problem.examples), "hidden_tests": len(problem.hidden),
        "signature": {**canonical["function"], "structs": canonical["structs"]},
        "starter_code": problem.starter_code(), "comparator": canonical["comparator"], "limits": canonical["limits"],
    }, "warnings": warnings}


def _checker_digest(problem: Problem) -> str:
    if problem.directory is None or problem.comparator.type != "custom" or problem.comparator.checker is None:
        _error("snapshot", "custom comparator requires its trusted installed problem")
    try:
        return hashlib.sha256((problem.directory / "checker.py").read_bytes()).hexdigest()
    except OSError as exc:
        raise ProblemImportError("snapshot: trusted checker is unavailable") from exc


def snapshot_problem(problem: Problem) -> dict[str, Any]:
    """Freeze existing trusted problem data, including filesystem test contents.

    Store once per assessment problem, rather than once per candidate. Seeded
    stress tests can exceed the public import budget. Custom checkers stay in
    the installed core; only their digest is persisted and verified on restore.
    """
    payload = _as_pack(problem)
    result = {"snapshot_version": 1, "problem": payload}
    if problem.comparator.type == "custom":
        result["checker_sha256"] = _checker_digest(problem)
    return result


def problem_from_snapshot(snapshot: dict[str, Any], source_problem: Problem | None = None) -> Problem:
    """Restore server-created assessment snapshots, never public import payloads."""
    if snapshot.get("snapshot_version") != 1 or not isinstance(snapshot.get("problem"), dict):
        _error("snapshot", "unsupported problem snapshot")
    raw = dict(snapshot["problem"])
    comparator = raw.get("comparator", {})
    kind = comparator if isinstance(comparator, str) else comparator.get("type", "exact")
    custom = kind == "custom"
    if custom:
        if source_problem is None or source_problem.id != raw.get("id") or snapshot.get("checker_sha256") != _checker_digest(source_problem):
            _error("snapshot", "trusted checker changed or is unavailable; restore the original installed problem before judging")
        raw["comparator"] = {"type": "exact"}
    elif kind not in SAFE_COMPARATORS:
        _error("snapshot", "unsupported comparator")
    try:
        problem = _build(raw)
    except (ValueError, TypeError, KeyError) as exc:
        raise ProblemImportError(f"snapshot: {exc}") from exc
    if custom:
        problem.comparator = Comparator(type="custom", checker=source_problem.comparator.checker)
    return problem


def problem_template() -> dict[str, Any]:
    """A small, complete example suitable for download or a JSON editor."""
    return {
        "schema_version": 1, "id": "sum-positive-values-v1", "title": "Sum Positive Values",
        "difficulty": "Easy", "category": "Arrays", "tags": ["arrays", "iteration"],
        "statement": "Return the sum of all strictly positive integers in nums. Return 0 when none are positive.\n\nConstraints: 0 <= nums.length <= 10000; -1000 <= nums[i] <= 1000.",
        "function": {"name": "sumPositive", "params": [{"name": "nums", "type": "int[]"}], "returns": "int"},
        "comparator": {"type": "exact"}, "limits": {"time_ms": 1000, "memory_mb": 256},
        "languages": ["c", "cpp", "java", "python"],
        "examples": [{"input": {"nums": [2, -1, 5, 0]}, "output": 7, "explanation": "Only 2 and 5 are strictly positive."}],
        "hidden_tests": [
            {"name": "empty-array", "input": {"nums": []}, "output": 0},
            {"name": "all-nonpositive", "input": {"nums": [-5, -1, 0]}, "output": 0},
            {"name": "single-positive", "input": {"nums": [8]}, "output": 8},
            {"name": "duplicates", "input": {"nums": [3, 3, -3]}, "output": 6},
            {"name": "mixed-signs", "input": {"nums": [-1000, 1000, 1, 0]}, "output": 1001},
        ],
    }
