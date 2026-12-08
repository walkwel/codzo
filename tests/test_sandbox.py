"""End-to-end tests against a running go-judge sandbox (skipped when it is not reachable).

    docker compose up -d sandbox
    pytest -m sandbox
"""

import asyncio

import httpx
import pytest

from codzo import codegen
from codzo.config import PROJECT_ROOT, Settings
from codzo.conformance import all_problems
from codzo.judge import judge_once
from codzo.languages import LANGUAGES
from codzo.models import Verdict
from codzo.problems import ProblemStore

SETTINGS = Settings.from_env()


def _sandbox_up() -> bool:
    try:
        return httpx.get(f"{SETTINGS.sandbox_url}/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = [pytest.mark.sandbox, pytest.mark.skipif(not _sandbox_up(), reason="go-judge sandbox is not running")]
STORE = ProblemStore(PROJECT_ROOT / "problems")


def judge(problem, lang, code, **kw):
    return asyncio.run(judge_once(SETTINGS, problem, lang, code, **kw))


@pytest.mark.parametrize("lang", list(LANGUAGES))
def test_two_sum_accepted_in_every_language(lang):
    p = STORE.get("two-sum")
    code = (p.directory / "solutions" / f"accepted.{LANGUAGES[lang].extension}").read_text(encoding="utf-8")
    res = judge(p, lang, code)
    assert res.verdict is Verdict.ACCEPTED, res.message
    assert res.passed == res.total == len(p.tests)


@pytest.mark.parametrize(
    "problem_id, file, verdict",
    [
        ("two-sum", "wrong_answer.py", Verdict.WRONG_ANSWER),
        ("two-sum", "time_limit.cpp", Verdict.TIME_LIMIT_EXCEEDED),
        ("two-sum", "runtime_error.c", Verdict.RUNTIME_ERROR),
        ("two-sum", "compile_error.java", Verdict.COMPILATION_ERROR),
        # A C++ function without a return value: a compile error, not a judge error.
        ("binary-tree-level-order-traversal", "compile_error.cpp", Verdict.COMPILATION_ERROR),
        ("top-k-frequent-elements", "memory_limit.java", Verdict.MEMORY_LIMIT_EXCEEDED),
    ],
)
def test_failure_verdicts(problem_id, file, verdict):
    p = STORE.get(problem_id)
    path = p.directory / "solutions" / file
    lang = {"py": "python", "java": "java", "cpp": "cpp", "c": "c"}[path.suffix[1:]]
    assert judge(p, lang, path.read_text(encoding="utf-8"), stop_on_failure=True).verdict is verdict


def test_hidden_test_details_are_not_revealed():
    p = STORE.get("two-sum")
    code = (p.directory / "solutions" / "wrong_answer.py").read_text(encoding="utf-8")
    res = judge(p, "python", code, reveal_hidden=False)
    hidden = [t for t in res.tests if t.hidden]
    assert hidden and all(t.input is None and t.actual is None and t.stdout is None for t in hidden)


def test_custom_input_uses_reference_solution():
    p = STORE.get("two-sum")
    code = (p.directory / "solutions" / "accepted.py").read_text(encoding="utf-8")
    res = judge(p, "python", code, custom_inputs=[{"nums": [5, 1, 4], "target": 9}])
    assert res.verdict is Verdict.ACCEPTED and res.tests[0].expected == "[0,2]"


@pytest.mark.parametrize("problem", [p for p in all_problems() if p.title.split(" ", 1)[1] in ("string", "map<string,Point>", "TreeNode", "Profile")], ids=lambda p: p.id)
def test_conformance_sample(problem):
    for lang in problem.languages:
        res = judge(problem, lang, codegen.identity_solution(problem.signature, lang), mode="run")
        assert res.verdict is Verdict.ACCEPTED, f"{lang}: {res.message} {[t.message for t in res.tests]}"
