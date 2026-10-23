"""Static checks over the seeded problems (no sandbox needed)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from codzo import codegen
from codzo.compare import compare
from codzo.config import PROJECT_ROOT
from codzo.conformance import all_problems
from codzo.languages import LANGUAGES
from codzo.problems import ProblemStore, parse_input

STORE = ProblemStore(PROJECT_ROOT / "problems")
PROBLEMS = STORE.list()


def test_seeded_problems_cover_categories():
    assert len(PROBLEMS) >= 12
    assert len({p.category for p in PROBLEMS}) >= 10


@pytest.mark.parametrize("problem", PROBLEMS, ids=lambda p: p.id)
def test_problem_is_complete(problem):
    assert problem.statement.strip()
    assert problem.examples, "every problem needs visible examples"
    assert problem.hidden, "run `python -m codzo gen --all` to generate hidden tests"
    assert set(problem.languages) == set(LANGUAGES), problem.unsupported
    for lang in problem.languages:
        ext = LANGUAGES[lang].extension
        assert (problem.directory / "solutions" / f"accepted.{ext}").exists(), f"missing accepted.{ext}"
    for tc in problem.hidden:
        json.loads(tc.expected_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("problem", PROBLEMS + all_problems(), ids=lambda p: p.id)
def test_codegen_for_every_language(problem):
    for lang in problem.languages:
        assert codegen.starter_code(problem.signature, lang).strip()
        files = codegen.build_program(problem.signature, lang, codegen.identity_solution(problem.signature, lang))
        assert files and all(isinstance(v, str) and v for v in files.values())


@pytest.mark.parametrize("problem", PROBLEMS, ids=lambda p: p.id)
def test_python_driver_runs_locally(problem, tmp_path: Path):
    """The generated Python program runs on the host interpreter too (no sandbox)."""
    code = (problem.directory / "solutions" / "accepted.py").read_text(encoding="utf-8")
    for name, content in codegen.build_program(problem.signature, "python", code).items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    for tc in problem.examples:
        result_file = tmp_path / "result.json"
        result_file.unlink(missing_ok=True)
        proc = subprocess.run([sys.executable, "main.py"], input=tc.read_input().encode(), cwd=tmp_path, capture_output=True, timeout=60)
        assert proc.returncode == 0, proc.stderr.decode()
        actual = json.loads(result_file.read_text(encoding="utf-8"))
        ok, msg = compare(tc.expected(), actual, problem.comparator, inputs=lambda: parse_input(problem.signature, tc.read_input()))
        assert ok, msg


def test_c_is_skipped_for_types_without_a_c_shape():
    problem = next(p for p in all_problems() if p.id == "conformance-list<list<list<int>>>")
    assert "c" not in problem.languages and "c" in problem.unsupported
