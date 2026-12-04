"""Problem definitions: loading, validation and test-case access.

A problem is a folder::

    problems/<id>/
        problem.yaml        # metadata, signature, comparator, limits, inline examples
        statement.md        # description shown to the candidate
        checker.py          # optional: custom comparator `check(inputs, expected, actual)`
        gen.py              # optional: hidden-test generator (see codzo/testgen.py)
        solutions/          # reference + deliberately wrong solutions (used by `selftest`)
        tests/NNN-name.in   # hidden test: one JSON value per parameter, one per line
        tests/NNN-name.out  # expected result as JSON
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from . import codegen
from .languages import LANGUAGES, Language
from .types import Param, Signature, TypeErrorInSpec, VOID, parse_structs, parse_type, validate_identifier, validate_value

COMPARATORS = ("exact", "unordered", "unordered_deep", "float", "custom")
_MISSING = object()
_CACHE_EXPECTED_BELOW = 256 * 1024  # bytes; bigger expected outputs are re-read per use


class ProblemError(ValueError):
    pass


def dump_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def serialize_input(sig: Signature, args: dict[str, Any]) -> str:
    """Driver stdin for named arguments: one compact JSON value per line, in signature order."""
    missing = [p.name for p in sig.params if p.name not in args]
    extra = sorted(set(args) - {p.name for p in sig.params})
    if missing or extra:
        raise ValueError(f"input must provide exactly {[p.name for p in sig.params]} (missing {missing}, unexpected {extra})")
    for p in sig.params:
        validate_value(args[p.name], p.type, sig.structs, p.name)
    return "\n".join(dump_json(args[p.name]) for p in sig.params) + "\n"


def parse_input(sig: Signature, text: str) -> dict[str, Any]:
    """Inverse of serialize_input (used by custom checkers)."""
    from .codegen.runtime import cz_runtime

    values = cz_runtime.parse_values(text)
    return {p.name: v for p, v in zip(sig.params, values)}


@dataclass
class Limits:
    time_ms: int = 1000  # CPU time per test case for C/C++ (other languages are scaled)
    memory_mb: int = 256
    per_language: dict[str, dict[str, int]] = field(default_factory=dict)

    def for_language(self, lang: Language) -> tuple[int, int]:
        """(time_ms, memory_mb) a submission in ``lang`` gets for each test case."""
        override = self.per_language.get(lang.id, {})
        time_ms = int(override.get("time_ms") or round(self.time_ms * lang.time_factor + lang.time_extra_ms))
        memory_mb = int(override.get("memory_mb") or self.memory_mb)
        return time_ms, memory_mb


@dataclass
class Comparator:
    type: str = "exact"
    tolerance: float | None = None  # float comparator default 1e-6
    checker: Callable[..., Any] | None = None


@dataclass
class TestCase:
    name: str
    hidden: bool
    input_text: str | None = None
    input_path: Path | None = None
    expected_value: Any = _MISSING
    expected_path: Path | None = None
    explanation: str | None = None
    _cached: Any = field(default=_MISSING, repr=False)

    def read_input(self) -> str:
        if self.input_text is not None:
            return self.input_text
        assert self.input_path is not None
        return self.input_path.read_text(encoding="utf-8")

    @property
    def input_size(self) -> int:
        if self.input_text is not None:
            return len(self.input_text.encode("utf-8"))
        return self.input_path.stat().st_size if self.input_path else 0

    @property
    def has_expected(self) -> bool:
        return self.expected_value is not _MISSING or self.expected_path is not None

    def expected(self) -> Any:
        if self.expected_value is not _MISSING:
            return self.expected_value
        if self._cached is not _MISSING:
            return self._cached
        assert self.expected_path is not None
        text = self.expected_path.read_text(encoding="utf-8")
        value = json.loads(text)
        if len(text) < _CACHE_EXPECTED_BELOW:
            self._cached = value
        return value


@dataclass
class Problem:
    id: str
    title: str
    difficulty: str
    category: str
    tags: list[str]
    statement: str
    signature: Signature
    comparator: Comparator
    limits: Limits
    languages: list[str]
    examples: list[TestCase]
    hidden: list[TestCase]
    directory: Path | None = None
    unsupported: dict[str, str] = field(default_factory=dict)
    # Administrator-written starter templates (problem studio); languages without
    # one show the template generated from the signature.
    starter_overrides: dict[str, str] = field(default_factory=dict)

    @property
    def tests(self) -> list[TestCase]:
        return self.examples + self.hidden

    def supports(self, lang_id: str) -> bool:
        return lang_id in self.languages

    def generated_starter_code(self) -> dict[str, str]:
        return {lang: codegen.starter_code(self.signature, lang) for lang in self.languages}

    def starter_code(self) -> dict[str, str]:
        return {lang: self.starter_overrides.get(lang) or codegen.starter_code(self.signature, lang) for lang in self.languages}


# ------------------------------------------------------------------------------------------
# loading
# ------------------------------------------------------------------------------------------
def _signature(raw: dict, structs_raw: dict | None) -> Signature:
    structs = parse_structs(structs_raw)
    names = frozenset(structs)
    fn = raw.get("function") or {}
    validate_identifier(fn.get("name"), "function name")
    params = []
    seen = set()
    for p in fn.get("params") or []:
        name = validate_identifier(p.get("name"), "parameter")
        if name in seen:
            raise TypeErrorInSpec(f"duplicate parameter {name!r}")
        seen.add(name)
        params.append(Param(name, parse_type(p.get("type"), names)))
    if not params:
        raise TypeErrorInSpec("a function needs at least one parameter")
    returns = parse_type(fn.get("returns", "void"), names, allow_void=True)
    output_param = fn.get("output_param")
    if returns is VOID or returns.is_void:
        if output_param not in seen:
            raise TypeErrorInSpec("`returns: void` problems must name the mutated argument in `output_param`")
    elif output_param is not None:
        raise TypeErrorInSpec("`output_param` is only valid with `returns: void`")
    return Signature(fn["name"], tuple(params), returns, output_param, structs)


def _load_checker(path: Path, problem_id: str) -> Callable[..., Any]:
    spec = importlib.util.spec_from_file_location(f"codzo_checker_{problem_id.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    if not callable(getattr(module, "check", None)):
        raise ProblemError(f"{path} must define check(inputs, expected, actual)")
    return module.check


def build_problem(raw: dict, directory: Path | None = None, statement: str = "") -> Problem:
    pid = raw.get("id") or (directory.name if directory else None)
    if not pid:
        raise ProblemError("problem needs an id")
    try:
        sig = _signature(raw, raw.get("structs"))
    except TypeErrorInSpec as e:
        raise ProblemError(f"{pid}: {e}") from e

    cmp_raw = raw.get("comparator") or {}
    if isinstance(cmp_raw, str):
        cmp_raw = {"type": cmp_raw}
    comparator = Comparator(type=cmp_raw.get("type", "exact"), tolerance=cmp_raw.get("tolerance"))
    if comparator.type not in COMPARATORS:
        raise ProblemError(f"{pid}: comparator must be one of {COMPARATORS}")
    if comparator.type == "float" and comparator.tolerance is None:
        comparator.tolerance = 1e-6
    if comparator.type == "custom":
        if directory is None or not (directory / "checker.py").exists():
            raise ProblemError(f"{pid}: custom comparator needs a checker.py")
        comparator.checker = _load_checker(directory / "checker.py", pid)

    lim = raw.get("limits") or {}
    limits = Limits(
        time_ms=int(lim.get("time_ms", 1000)),
        memory_mb=int(lim.get("memory_mb", 256)),
        per_language={k: dict(v) for k, v in (lim.get("per_language") or {}).items()},
    )

    wanted = raw.get("languages") or list(LANGUAGES)
    languages, unsupported = [], {}
    for lang in wanted:
        if lang not in LANGUAGES:
            raise ProblemError(f"{pid}: unknown language {lang!r}")
        reason = codegen.unsupported_reason(sig, lang)
        if reason:
            unsupported[lang] = reason
        else:
            languages.append(lang)

    examples = []
    for i, ex in enumerate(raw.get("examples") or [], 1):
        try:
            text = serialize_input(sig, ex.get("input") or {})
            validate_value(ex["output"], sig.result_type, sig.structs, "output")
        except (KeyError, ValueError) as e:
            raise ProblemError(f"{pid}: example {i}: {e}") from e
        examples.append(TestCase(f"example-{i}", hidden=False, input_text=text, expected_value=ex["output"], explanation=ex.get("explanation")))

    hidden = []
    if directory is not None and (directory / "tests").is_dir():
        for inp in sorted((directory / "tests").glob("*.in")):
            out = inp.with_suffix(".out")
            if not out.exists():
                raise ProblemError(f"{pid}: {inp.name} has no matching .out file")
            hidden.append(TestCase(inp.stem, hidden=True, input_path=inp, expected_path=out))

    return Problem(
        id=pid,
        title=raw.get("title", pid),
        difficulty=raw.get("difficulty", "Medium"),
        category=raw.get("category", "General"),
        tags=list(raw.get("tags") or []),
        statement=statement,
        signature=sig,
        comparator=comparator,
        limits=limits,
        languages=languages,
        examples=examples,
        hidden=hidden,
        directory=directory,
        unsupported=unsupported,
    )


def load_problem(directory: Path) -> Problem:
    manifest = directory / "problem.yaml"
    with manifest.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if raw.get("id", directory.name) != directory.name:
        raise ProblemError(f"{manifest}: id {raw.get('id')!r} must match the folder name {directory.name!r}")
    statement_path = directory / "statement.md"
    statement = statement_path.read_text(encoding="utf-8") if statement_path.exists() else ""
    return build_problem(raw, directory, statement)


class ProblemStore:
    """All problems under a directory, loaded once at startup."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._problems: dict[str, Problem] = {}
        self.reload()

    def reload(self) -> None:
        problems = {}
        for manifest in sorted(self.root.glob("*/problem.yaml")):
            problem = load_problem(manifest.parent)
            problems[problem.id] = problem
        self._problems = problems

    def list(self) -> list[Problem]:
        return list(self._problems.values())

    def get(self, problem_id: str) -> Problem:
        try:
            return self._problems[problem_id]
        except KeyError:
            raise KeyError(f"unknown problem {problem_id!r}") from None

    def __contains__(self, problem_id: str) -> bool:
        return problem_id in self._problems
