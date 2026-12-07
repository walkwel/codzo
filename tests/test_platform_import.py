"""Problem authoring contracts, hostile input checks and integration with the core judge."""

import asyncio
import copy
import json
import subprocess
import sys

import pytest

from codzo import codegen
from codzo.config import PROJECT_ROOT, Settings
from codzo.judge import Judge
from codzo.models import Verdict
from codzo.platform_import import (
    MAX_CASE_BYTES, MAX_HIDDEN_TESTS, MAX_JSON_NODES, MAX_PACK_BYTES, ProblemImportError,
    parse_problem_pack, preview_problem_pack, problem_from_pack, problem_from_snapshot,
    problem_template, snapshot_problem,
)
from codzo.problems import Comparator, ProblemStore
from codzo.sandbox import RunResult


@pytest.fixture
def pack():
    return problem_template()


def test_template_is_complete_canonical_and_detached(pack):
    canonical, problem = parse_problem_pack(json.dumps(pack))
    assert canonical == parse_problem_pack(canonical)[0]
    assert problem.id == pack["id"]
    assert len(problem.hidden) == 5
    assert problem.directory is None
    assert all(test.input_path is None and test.expected_path is None for test in problem.tests)
    assert problem.starter_code().keys() == {"c", "cpp", "java", "python"}
    pack["hidden_tests"][0]["output"] = 10
    assert problem.hidden[0].expected() == 0


@pytest.mark.parametrize("field,value,match", [
    ("id", "../../evil", "id"), ("id", "hello.py", "id"),
    ("schema_version", True, "schema_version"), ("schema_version", 2, "schema_version"),
    ("title", " ", "title"), ("statement", "", "statement"),
    ("difficulty", "Expert", "difficulty"), ("tags", ["array", "array"], "duplicate"),
    ("comparator", "custom", "custom checkers"),
    ("comparator", {"type": "float", "tolerance": -0.1}, "tolerance"),
    ("comparator", {"type": "exact", "tolerance": 0.1}, "tolerance"),
    ("comparator", {"type": "float", "tolerance": True}, "tolerance"),
    ("comparator", {"type": "float", "checker": "os.system"}, "unknown"),
    ("languages", ["rust"], "languages"), ("languages", [], "languages"),
    ("languages", ["python", "python"], "duplicate"),
    ("limits", {"time_ms": 0}, "time_ms"), ("limits", {"memory_mb": 4096}, "memory_mb"),
    ("limits", {"time_ms": True}, "time_ms"),
    ("limits", {"per_language": {"python": {"time_ms": -1}}}, "time_ms"),
    ("limits", {"per_language": {"rust": {"time_ms": 1000}}}, "unknown"),
    ("examples", [], "examples"), ("hidden_tests", [], "hidden_tests"),
    ("checker", "import os", "unknown"), ("directory", "../../", "unknown"),
    ("gen", "print('hello')", "unknown"),
])
def test_rejects_unsafe_or_invalid_metadata(pack, field, value, match):
    pack[field] = value
    with pytest.raises(ProblemImportError, match=match):
        problem_from_pack(pack)


@pytest.mark.parametrize("text,match", [
    ('{"id":"first","id":"second"}', "duplicate"),
    ('{"input":{"n":1,"n":2}}', "duplicate"),
    ('{"value":NaN}', "NaN"), ('{"value":Infinity}', "NaN"),
    ("```json\n{}\n```", "invalid JSON"), ("[]", "object"),
])
def test_rejects_ambiguous_and_non_json_text(text, match):
    with pytest.raises(ProblemImportError, match=match):
        problem_from_pack(text)


@pytest.mark.parametrize("input_value,output_value,match", [
    ({"nums": [True]}, 1, "integer"), ({"nums": [1.0]}, 1, "integer"),
    ({"nums": [2**40]}, 0, "range"), ({"nums": []}, False, "integer"),
    ({"nums": [], "extra": 1}, 0, "exactly"), ({}, 0, "exactly"),
    ({"nums": None}, 0, "list"), ({"nums": []}, None, "integer"),
])
def test_input_and_expected_output_use_core_types(pack, input_value, output_value, match):
    pack["hidden_tests"][0] = {"input": input_value, "output": output_value}
    with pytest.raises(ProblemImportError, match=match):
        problem_from_pack(pack)


def test_missing_expected_output_is_not_confused_with_false_or_empty(pack):
    del pack["hidden_tests"][0]["output"]
    with pytest.raises(ProblemImportError, match="output is required"):
        problem_from_pack(pack)
    pack["function"] = {"name": "hasPositive", "params": [{"name": "nums", "type": "int[]"}], "returns": "bool"}
    pack["examples"] = [{"input": {"nums": []}, "output": False}]
    pack["hidden_tests"] = [{"input": {"nums": [-1]}, "output": False}]
    problem = problem_from_pack(pack)
    assert problem.examples[0].expected() is False
    assert problem.hidden[0].expected() is False


def test_tree_null_members_and_empty_outputs_survive_round_trip(pack):
    pack["function"] = {"name": "mirrorTree", "params": [{"name": "root", "type": "TreeNode"}], "returns": "TreeNode"}
    pack["examples"] = [{"input": {"root": [1, None, 2]}, "output": [1, 2, None, 3]}]
    pack["hidden_tests"] = [{"input": {"root": []}, "output": []}]
    canonical, problem = parse_problem_pack(pack)
    assert canonical["examples"][0]["input"]["root"] == [1, None, 2]
    restored = problem_from_snapshot(snapshot_problem(problem))
    assert restored.examples[0].expected() == [1, 2, None, 3]
    assert restored.hidden[0].expected() == []


def test_structs_and_mutated_void_results_are_supported(pack):
    pack["structs"] = {"Point": [{"name": "x", "type": "int"}, {"name": "y", "type": "int"}]}
    pack["function"] = {"name": "movePoint", "params": [{"name": "point", "type": "Point"}], "returns": "void", "output_param": "point"}
    pack["examples"] = [{"input": {"point": {"x": 1, "y": 2}}, "output": {"x": 2, "y": 2}}]
    pack["hidden_tests"] = [{"input": {"point": {"x": -1, "y": 0}}, "output": {"x": 0, "y": 0}}]
    problem = problem_from_pack(pack)
    assert problem.signature.output_param == "point"
    assert str(problem.signature.result_type) == "Point"
    for language in problem.languages:
        assert codegen.build_program(problem.signature, language, codegen.identity_solution(problem.signature, language))


@pytest.mark.parametrize("function", [
    {"name": "main", "params": [{"name": "nums", "type": "int[]"}], "returns": "int"},
    {"name": "solve", "params": [{"name": "a", "type": "int"}, {"name": "a", "type": "int"}], "returns": "int"},
    {"name": "solve", "params": [{"name": "a", "type": "int"}], "returns": "void"},
    {"name": "solve", "params": [{"name": "a", "type": "alien"}], "returns": "int"},
    {"name": "solve", "params": [None], "returns": "int"},
    {"name": "solve", "params": [{"name": "a", "type": "int", "path": "/tmp"}], "returns": "int"},
])
def test_invalid_signature_is_a_reviewable_error(pack, function):
    pack["function"] = function
    with pytest.raises(ProblemImportError):
        problem_from_pack(pack)


def test_struct_recursion_and_exponential_expansion_are_bounded(pack):
    pack["structs"] = {"Loop": [{"name": "nextItem", "type": "Loop"}]}
    with pytest.raises(ProblemImportError, match="recursive"):
        problem_from_pack(pack)
    pack["structs"] = {
        f"Shape{i}": [{"name": f"field{j}", "type": f"Shape{i + 1}" if i < 8 else "int"} for j in range(4)]
        for i in range(9)
    }
    with pytest.raises(ProblemImportError, match="complex"):
        problem_from_pack(pack)


@pytest.mark.parametrize("kind,input_value,output_value,match", [
    ("map<int,int>", {"01": 1}, {"1": 1}, "canonical decimal"),
    ("map<long,int>", {"1": 1}, {"-0": 1}, "canonical decimal"),
    ("map<char,int>", {"é": 1}, {"a": 1}, "ASCII"),
    ("double", 10**400, 1.0, "finite double"),
    ("double", 1.0, 10**400, "finite double"),
    ("TreeNode", [1, None, None, 2], [1], "reachable parent"),
    ("TreeNode", [1], [1, None], "trailing null"),
])
def test_driver_representations_cannot_create_impossible_expected_answers(pack, kind, input_value, output_value, match):
    pack["function"] = {"name": "echoValue", "params": [{"name": "value", "type": kind}], "returns": kind}
    pack["examples"] = [{"input": {"value": input_value}, "output": output_value}]
    pack["hidden_tests"] = [{"input": {"value": input_value}, "output": output_value}]
    with pytest.raises(ProblemImportError, match=match):
        problem_from_pack(pack)


def test_import_resource_limits_are_enforced(pack):
    pack["hidden_tests"] = [{"input": {"nums": []}, "output": 0}] * (MAX_HIDDEN_TESTS + 1)
    with pytest.raises(ProblemImportError, match="500"):
        problem_from_pack(pack)
    with pytest.raises(ProblemImportError, match="8 MiB"):
        problem_from_pack(" " * (MAX_PACK_BYTES + 1))
    pack = problem_template()
    pack["hidden_tests"][0]["explanation"] = "a" * MAX_CASE_BYTES
    with pytest.raises(ProblemImportError, match="4000"):
        problem_from_pack(pack)
    pack = problem_template()
    pack["hidden_tests"][0]["input"]["nums"] = ["x" * MAX_CASE_BYTES]
    with pytest.raises(ProblemImportError, match="1 MiB"):
        problem_from_pack(pack)
    pack = problem_template()
    pack["hidden_tests"][0]["input"]["nums"] = [0] * MAX_JSON_NODES
    with pytest.raises(ProblemImportError, match="too many"):
        problem_from_pack(pack)
    cyclic = {}
    cyclic["cycle"] = cyclic
    with pytest.raises(ProblemImportError, match="nested"):
        problem_from_pack(cyclic)


def test_duplicate_names_and_nonfinite_numbers_are_rejected(pack):
    pack["hidden_tests"][1]["name"] = pack["hidden_tests"][0]["name"]
    with pytest.raises(ProblemImportError, match="duplicate test-case"):
        problem_from_pack(pack)
    pack = problem_template()
    pack["hidden_tests"][0]["output"] = float("nan")
    with pytest.raises(ProblemImportError, match="NaN"):
        problem_from_pack(pack)


def test_documented_download_matches_runtime_template():
    sample = json.loads((PROJECT_ROOT / "docs" / "problem-import-example.json").read_text(encoding="utf-8"))
    assert sample == problem_template()
    assert problem_from_pack(sample).id == "sum-positive-values-v1"


def test_preview_warns_and_does_not_include_hidden_values(pack):
    pack["hidden_tests"] = [pack["hidden_tests"][0]]
    preview = preview_problem_pack(pack)
    assert preview["problem"]["hidden_tests"] == 1
    assert len(preview["warnings"]) == 2
    assert "empty-array" not in json.dumps(preview)


def test_snapshot_is_detached_and_survives_json_persistence(pack):
    problem = problem_from_pack({**pack, "function": {**pack["function"], "returns": "int[]"},
        "examples": [{"input": {"nums": [1]}, "output": [1]}],
        "hidden_tests": [{"input": {"nums": [2]}, "output": [2]}]})
    snapshot = snapshot_problem(problem)
    problem.hidden[0].expected_value.append(99)
    restored = problem_from_snapshot(json.loads(json.dumps(snapshot)))
    assert restored.hidden[0].expected() == [2]
    assert restored.directory is None
    assert snapshot_problem(restored) == snapshot


def test_filesystem_problem_snapshots_inline_tests_and_guards_custom_checker(tmp_path):
    problem = ProblemStore(PROJECT_ROOT / "problems").get("two-sum")
    # Keep real filesystem test access, with one case to avoid duplicating stress fixtures.
    problem.hidden = problem.hidden[:1]
    restored = problem_from_snapshot(snapshot_problem(problem))
    assert restored.hidden[0].read_input() == problem.hidden[0].read_input()
    assert restored.hidden[0].expected() == problem.hidden[0].expected()
    assert restored.hidden[0].input_path is None

    checker = tmp_path / "checker.py"
    checker.write_text("# trusted checker v1", encoding="utf-8")
    problem.directory = tmp_path
    problem.comparator = Comparator(type="custom", checker=lambda inputs, expected, actual: expected == actual)
    snapshot = snapshot_problem(problem)
    with pytest.raises(ProblemImportError, match="unavailable"):
        problem_from_snapshot(snapshot)
    restored = problem_from_snapshot(snapshot, source_problem=problem)
    assert restored.comparator.checker is problem.comparator.checker
    checker.write_text("# trusted checker v2", encoding="utf-8")
    with pytest.raises(ProblemImportError, match="changed"):
        problem_from_snapshot(snapshot, source_problem=problem)


def test_imported_program_executes_through_the_existing_python_driver(pack, tmp_path):
    problem = problem_from_pack(pack)
    solution = "class Solution:\n    def sumPositive(self, nums):\n        return sum(n for n in nums if n > 0)\n"
    for name, content in codegen.build_program(problem.signature, "python", solution).items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    for test in problem.tests:
        run = subprocess.run([sys.executable, "main.py"], input=test.read_input(), text=True,
                             cwd=tmp_path, capture_output=True, timeout=10)
        assert run.returncode == 0, run.stderr
        assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == test.expected()


class InlineSandbox:
    """Exercise the real Judge protocol without depending on local Docker."""

    def __init__(self, *, wrong=False):
        self.commands = []
        self.released = []
        self.wrong = wrong

    async def run(self, cmd):
        self.commands.append(copy.deepcopy(cmd))
        if "copyOutCached" in cmd:
            return RunResult("Accepted", 0, 1000, 4096, 1000,
                             file_ids={name: f"cached-{name}" for name in cmd["copyOutCached"]})
        assert set(cmd["files"][0]) == {"content"}
        nums = json.loads(cmd["files"][0]["content"])
        actual = -1 if self.wrong else sum(n for n in nums if n > 0)
        return RunResult("Accepted", 0, 1000, 4096, 1000,
                         files={"result.json": json.dumps(actual), "stdout": "candidate output", "stderr": ""})

    async def delete_file(self, file_id):
        self.released.append(file_id)


def test_existing_judge_uses_inline_imported_tests_and_hides_hidden_details(pack):
    problem = problem_from_pack(pack)
    sandbox = InlineSandbox()
    judge = Judge(sandbox, Settings())
    result = asyncio.run(judge.judge(problem, "python", "class Solution: pass", reveal_hidden=False))
    assert result.verdict is Verdict.ACCEPTED
    assert result.passed == result.total == 6
    assert result.score == 100
    assert len(sandbox.commands) == 7
    assert sandbox.released
    hidden = [test for test in result.tests if test.hidden]
    assert len(hidden) == 5
    assert all(test.input is None and test.expected is None and test.stdout is None and test.actual is None for test in hidden)

    sandbox = InlineSandbox(wrong=True)
    result = asyncio.run(Judge(sandbox, Settings()).judge(problem, "python", "class Solution: pass", mode="run"))
    assert result.verdict is Verdict.WRONG_ANSWER
    assert result.total == 1
    assert result.tests[0].expected == "7"


@pytest.fixture
def import_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from codzo.api import app

    monkeypatch.setenv("CODZO_DATABASE_URL", f"sqlite:///{(tmp_path / 'imports.db').as_posix()}")
    monkeypatch.setenv("CODZO_ADMIN_USERNAME", "author")
    monkeypatch.setenv("CODZO_ADMIN_PASSWORD", "author-private-password")
    monkeypatch.setenv("CODZO_WORKER_ENABLED", "false")
    monkeypatch.setenv("CODZO_COOKIE_SECURE", "false")
    monkeypatch.delenv("CODZO_PUBLIC_ORIGIN", raising=False)
    with TestClient(app) as client:
        result = client.post("/api/platform/admin/login", json={"username": "author", "password": "author-private-password"})
        assert result.status_code == 200, result.text
        yield client


def test_problem_authoring_api_previews_imports_versions_and_protects_admin_access(import_api, pack):
    from fastapi.testclient import TestClient
    from codzo.api import app

    root = "/api/platform/admin/problems"
    anonymous = TestClient(app)
    assert anonymous.get(root + "/template").status_code == 401
    assert anonymous.post(root + "/preview", json=pack).status_code == 401
    assert anonymous.post(root + "/import", json=pack).status_code == 401

    assert import_api.get(root + "/template").json() == problem_template()
    preview = import_api.post(root + "/preview", json=pack)
    assert preview.status_code == 200, preview.text
    assert preview.json()["problem"]["hidden_tests"] == 5
    # Preview is read-only.
    assert import_api.get(root + "/" + pack["id"]).status_code == 404
    result = import_api.post(root + "/import", json=pack)
    assert result.status_code == 201, result.text
    assert result.json()["id"] == pack["id"]
    assert import_api.post(root + "/import", json=pack).status_code == 409
    assert import_api.get(root + "/" + pack["id"]).json()["hidden_tests"] == 5
    assert any(p["id"] == pack["id"] and p["source"] == "import" for p in import_api.get(root).json())
    pack["id"] = "sum-positive-values-v2"
    assert import_api.post(root + "/import", json=pack).status_code == 201
    pack["id"] = "two-sum"
    assert import_api.post(root + "/import", json=pack).status_code == 409


@pytest.mark.parametrize("action", ["preview", "import"])
def test_problem_authoring_api_preserves_strict_json_validation(import_api, action):
    endpoint = f"/api/platform/admin/problems/{action}"
    for raw, match in ((b'{"id":"first","id":"second"}', "duplicate"),
                       (b'{"value":NaN}', "NaN"), (b"\xff", "UTF-8"), (b"{broken", "JSON")):
        result = import_api.post(endpoint, content=raw, headers={"Content-Type": "application/json"})
        assert result.status_code == 422, result.text
        assert match in result.json()["detail"]
    result = import_api.post(endpoint, content=b" " * (MAX_PACK_BYTES + 1), headers={"Content-Type": "application/json"})
    assert result.status_code == 413


def test_published_imported_problem_is_frozen_and_private_for_candidates(import_api, pack):
    from fastapi.testclient import TestClient
    from codzo.api import app
    from codzo.platform.database import ImportedProblem

    root = "/api/platform"
    assert import_api.post(root + "/admin/problems/import", json=pack).status_code == 201
    response = import_api.post(root + "/admin/assessments", json={
        "title": "Imported questions rehearsal", "duration_minutes": 30,
        "sets": [{"name": "Set A", "problems": [{"problem_id": pack["id"], "points": 100}]}],
    })
    assert response.status_code == 201, response.text
    assessment = response.json()
    response = import_api.post(root + f"/admin/assessments/{assessment['id']}/publish")
    assert response.status_code == 200, response.text
    assessment = response.json()

    # Even a direct authoring-data change cannot alter an already published round.
    with app.state.platform.sessions.begin() as db:
        imported = db.get(ImportedProblem, pack["id"])
        imported.payload = {**imported.payload, "statement": "Changed after publication"}
    candidate = TestClient(app)
    response = candidate.post(root + "/candidate/join", json={
        "join_code": assessment["join_code"], "roll_number": "PLACEMENT-123", "name": "Test Candidate",
        "course": "B.Tech CSE", "phone": "9876543210", "email": "test.candidate@example.edu", "pin": "private-candidate-pin",
    })
    assert response.status_code == 200, response.text
    response = candidate.get(root + "/candidate/problems/" + pack["id"])
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["statement"] == pack["statement"]
    assert detail["hidden_tests"] == 5
    assert "hidden_tests" in detail and isinstance(detail["hidden_tests"], int)
    assert "all-nonpositive" not in response.text
    assert "hidden_tests\":[" not in response.text
