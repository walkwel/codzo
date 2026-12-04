"""Problem studio: viewing and editing bank problems without touching the originals."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from codzo.models import SubmissionResult, TestResult as JudgeTestResult, Verdict
from codzo.platform.router import get_bank_problem
from codzo.problems import parse_input
from codzo.sandbox import SandboxError
from test_platform import PREFIX, join, platform  # noqa: F401  (fixture)

STUDIO = PREFIX + "/admin/problems/{}/studio"
EXAMPLE_PACK = json.loads(open("docs/problem-import-example.json", encoding="utf-8").read())


def studio(platform, problem_id):
    response = platform.admin.get(STUDIO.format(problem_id))
    assert response.status_code == 200, response.text
    return response.json()


def draft_from(doc, *, inline_small=False):
    """What the studio sends back: unchanged tests as references, edited ones as text."""
    return {
        "revision": doc["revision"],
        "pack": copy.deepcopy(doc["pack"]),
        "examples": [{"name": e["name"], "input": e["input"], "output": e["output"], "explanation": e["explanation"]} for e in doc["examples"]],
        "hidden_tests": [{"name": t["name"], "input": t["input"], "output": t["output"]} if inline_small and not t["large"]
                         else {"name": t["name"], "keep": t["key"]} for t in doc["hidden_tests"]],
    }


def effective(platform, problem_id):
    with platform.db.sessions() as db:
        return get_bank_problem(SimpleNamespace(app=platform.app), db, problem_id)


def save(platform, problem_id, draft, status=200):
    response = platform.admin.put(STUDIO.format(problem_id), json=draft)
    assert response.status_code == status, response.text
    return response.json()


def import_example(platform, problem_id="studio-sum-v1"):
    pack = {**copy.deepcopy(EXAMPLE_PACK), "id": problem_id, "title": "Studio sum"}
    response = platform.admin.post(PREFIX + "/admin/problems/import", content=json.dumps(pack))
    assert response.status_code == 201, response.text
    return pack


@pytest.mark.parametrize("inline_small", [False, True])
def test_every_library_problem_round_trips_through_the_studio_unchanged(platform, inline_small):
    """Saving a problem without changes keeps every test byte-for-byte: large tests stay
    references to the installed files, and test data sent as text keeps exact values."""
    for original in platform.app.state.store.list():
        doc = studio(platform, original.id)
        assert doc["source"] == "library" and not doc["edited"] and doc["revision"] == 0
        assert doc["pack"]["function"]["name"] == original.signature.function
        assert len(doc["hidden_tests"]) == len(original.hidden) and any(t["large"] for t in doc["hidden_tests"])
        assert all(t["input"] is None and t["preview_input"] for t in doc["hidden_tests"] if t["large"])
        assert doc["drivers"].keys() == set(original.languages)
        draft = draft_from(doc, inline_small=inline_small)
        check = platform.admin.post(STUDIO.format(original.id) + "/check", json=draft).json()
        assert check["ok"] and check["error"] is None, (original.id, check)
        saved = save(platform, original.id, draft)
        assert saved["edited"] and saved["revision"] == 1
        problem = effective(platform, original.id)
        assert problem is not original
        assert str(problem.signature.params) == str(original.signature.params) and problem.signature.function == original.signature.function
        assert problem.comparator.type == original.comparator.type
        assert (problem.comparator.checker is not None) == (original.comparator.type == "custom")
        assert problem.starter_code() == original.starter_code() and problem.languages == original.languages
        assert [t.name for t in problem.examples] == [t.name for t in original.examples]
        for edited, before in zip(problem.examples, original.examples):
            assert parse_input(problem.signature, edited.read_input()) == parse_input(original.signature, before.read_input())
            assert edited.expected() == before.expected()
        assert [t.name for t in problem.hidden] == [t.name for t in original.hidden]
        for edited, before, shown in zip(problem.hidden, original.hidden, doc["hidden_tests"]):
            if shown["large"] or not inline_small:
                assert edited.input_path == before.input_path and edited.expected_path == before.expected_path
            else:
                assert edited.input_path is None
                assert parse_input(problem.signature, edited.read_input()) == parse_input(original.signature, before.read_input())
                assert edited.expected() == before.expected()
        restored = platform.admin.delete(STUDIO.format(original.id), params={"revision": 1})
        assert restored.status_code == 200 and not restored.json()["edited"]
        assert effective(platform, original.id) is original


def test_studio_edits_publish_into_new_assessments_and_never_touch_published_ones(platform):
    doc = studio(platform, "two-sum")
    draft = draft_from(doc)
    draft["pack"]["statement"] = "Edited statement: find two indices that add up to **target**."
    draft["pack"]["title"] = "Two Sum (edited)"
    draft["examples"][0]["explanation"] = "Because nums[0] + nums[1] == 9."
    draft["examples"].append({"name": "example-extra", "input": '{"nums": [3, 3], "target": 6}', "output": "[0, 1]", "explanation": ""})
    removed = draft["hidden_tests"].pop(0)["keep"]
    draft["hidden_tests"].append({"name": "admin-added", "input": '{"nums": [-1, -2, -3, -4, -5], "target": -8}', "output": "[2, 4]"})
    starter = "class Solution:\n    def twoSum(self, nums: List[int], target: int) -> List[int]:\n        # Use a dictionary of seen values.\n        pass\n"
    draft["pack"]["starter_code"] = {"python": starter}
    saved = save(platform, "two-sum", draft)
    assert saved["revision"] == 1 and saved["starter_code"]["python"] == starter
    assert saved["generated_starter"]["python"] != starter
    assert [t["name"] for t in saved["hidden_tests"]][-1] == "admin-added" and removed not in [t["name"] for t in saved["hidden_tests"]]
    listing = {p["id"]: p for p in platform.admin.get(PREFIX + "/admin/problems").json()}
    assert listing["two-sum"]["edited"] and listing["two-sum"]["title"] == "Two Sum (edited)"
    assert listing["two-sum"]["examples"] == len(doc["examples"]) + 1 and not listing["valid-parentheses"]["edited"]
    detail = platform.admin.get(PREFIX + "/admin/problems/two-sum").json()
    assert detail["statement"].startswith("Edited statement") and detail["starter_code"]["python"] == starter
    # A new assessment publishes the edited version: candidates see it.
    body = {"title": "Studio publish", "duration_minutes": 30, "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}]}
    created = platform.admin.post(PREFIX + "/admin/assessments", json=body).json()
    published = platform.admin.post(PREFIX + f"/admin/assessments/{created['id']}/publish").json()
    client, attempt, _ = join(platform, published)
    seen = client.get(PREFIX + "/candidate/problems/two-sum").json()
    assert seen["title"] == "Two Sum (edited)" and seen["statement"].startswith("Edited statement")
    assert seen["starter_code"]["python"] == starter and len(seen["examples"]) == len(doc["examples"]) + 1
    assert seen["hidden_tests"] == len(saved["hidden_tests"])
    # Editing again (or restoring the original) never changes what the published assessment judges.
    draft = draft_from(saved)
    draft["pack"]["statement"] = "Second edit."
    second = save(platform, "two-sum", draft)
    assert second["revision"] == 2
    assert client.get(PREFIX + "/candidate/problems/two-sum").json()["statement"].startswith("Edited statement")
    assert platform.admin.delete(STUDIO.format("two-sum"), params={"revision": 2}).status_code == 200
    assert client.get(PREFIX + "/candidate/problems/two-sum").json()["statement"].startswith("Edited statement")
    from codzo.platform.router import get_snapshot_problem
    from codzo.platform.database import Assessment
    with platform.db.sessions() as db:
        frozen = get_snapshot_problem(SimpleNamespace(app=platform.app), db.get(Assessment, published["id"]), "two-sum")
    assert [t.name for t in frozen.hidden][-1] == "admin-added" and frozen.starter_overrides == {"python": starter}
    assert platform.admin.get(PREFIX + "/admin/problems/two-sum").json()["title"] == "Two Sum"
    audit = [row["action"] for row in platform.admin.get(PREFIX + "/admin/audit").json()]
    assert audit.count("problem.edit") == 2 and "problem.restore" in audit


def test_imported_problems_are_edited_and_restored_the_same_way(platform):
    pack = import_example(platform)
    doc = studio(platform, pack["id"])
    assert doc["source"] == "import" and all(not t["library"] and not t["large"] for t in doc["hidden_tests"])
    draft = draft_from(doc, inline_small=True)
    draft["hidden_tests"][1]["output"] = "4"  # correct a wrong expected answer
    draft["hidden_tests"][1]["input"] = '{"nums": [1, 3, -2]}'
    saved = save(platform, pack["id"], draft)
    assert saved["hidden_tests"][1]["output"] == "4" and saved["hidden_tests"][1]["input"] == '{"nums": [1, 3, -2]}'
    assert effective(platform, pack["id"]).hidden[1].expected() == 4
    # The imported original is untouched and comes back on restore.
    restored = platform.admin.delete(STUDIO.format(pack["id"])).json()
    assert not restored["edited"] and restored["hidden_tests"][1]["output"] == json.dumps(pack["hidden_tests"][1]["output"])


def test_renaming_a_parameter_renames_it_in_kept_tests(platform):
    pack = import_example(platform, "studio-rename-v1")
    doc = studio(platform, pack["id"])
    draft = draft_from(doc)
    draft["pack"]["function"]["params"][0]["name"] = "values"
    for example in draft["examples"]:
        example["input"] = example["input"].replace('"nums"', '"values"')
    # Without the rename map, the kept tests (stored with "nums") no longer fit.
    refused = platform.admin.put(STUDIO.format(pack["id"]), json=draft)
    assert refused.status_code == 422 and "input must provide exactly ['values']" in refused.json()["detail"]
    saved = save(platform, pack["id"], {**draft, "renames": {"nums": "values"}})
    assert all('"values"' in test["input"] and '"nums"' not in test["input"] for test in saved["hidden_tests"])
    problem = effective(platform, pack["id"])
    assert [parse_input(problem.signature, t.read_input()) for t in problem.hidden] == [{"values": c["input"]["nums"]} for c in pack["hidden_tests"]]
    # Installed library tests are positional: a rename leaves them as installed files.
    lib = studio(platform, "two-sum")
    draft = draft_from(lib)
    draft["pack"]["function"]["params"][1]["name"] = "goal"
    for example in draft["examples"]:
        example["input"] = example["input"].replace('"target"', '"goal"')
    save(platform, "two-sum", {**draft, "renames": {"target": "goal"}})
    assert all(t.input_path is not None for t in effective(platform, "two-sum").hidden)


def test_big_integers_and_exact_decimals_survive_editing(platform):
    pack = {**copy.deepcopy(EXAMPLE_PACK), "id": "studio-wide-values", "title": "Wide values",
            "function": {"name": "echo", "params": [{"name": "values", "type": "long[]"}, {"name": "x", "type": "double"}], "returns": "long[]"},
            "examples": [{"input": {"values": [9223372036854775807], "x": 0.1}, "output": [9223372036854775807]}],
            "hidden_tests": [{"name": f"case-{i}", "input": {"values": [-9223372036854775808, 9007199254740993], "x": 1e-300}, "output": [1]}
                             for i in range(5)]}
    assert platform.admin.post(PREFIX + "/admin/problems/import", content=json.dumps(pack)).status_code == 201
    doc = studio(platform, pack["id"])
    assert "9223372036854775807" in doc["examples"][0]["input"] and "9007199254740993" in doc["hidden_tests"][0]["input"]
    draft = draft_from(doc, inline_small=True)
    draft["hidden_tests"][0]["input"] = '{"values": [9007199254740993, -9223372036854775808], "x": 1e-300}'
    save(platform, pack["id"], draft)
    problem = effective(platform, pack["id"])
    assert parse_input(problem.signature, problem.hidden[0].read_input())["values"] == [9007199254740993, -9223372036854775808]
    assert problem.examples[0].expected() == [9223372036854775807]


@pytest.mark.parametrize("change,message", [
    (lambda d: d["hidden_tests"].append({"name": "broken", "input": '{"nums": [1, 2', "output": "3"}), "is not valid JSON"),
    (lambda d: d["hidden_tests"].append({"name": "keys", "input": '{"numbers": [1], "target": 2}', "output": "[0, 0]"}), "input must provide exactly"),
    (lambda d: d["hidden_tests"].append({"name": "dup", "input": '{"nums": [1], "nums": [2], "target": 2}', "output": "[0, 0]"}), "duplicate JSON key"),
    (lambda d: d["hidden_tests"].append({"name": "type", "input": '{"nums": [1], "target": 2}', "output": '"zero"'}), "output"),
    (lambda d: d["hidden_tests"].append({"name": "nan", "input": '{"nums": [NaN], "target": 2}', "output": "[0, 0]"}), "not a valid JSON number"),
    (lambda d: d["hidden_tests"].append({"name": d["hidden_tests"][0]["name"], "input": '{"nums": [1, 1], "target": 2}', "output": "[0, 1]"}), "duplicate test-case name"),
    (lambda d: d["hidden_tests"].append({"name": "ghost", "keep": "no-such-test"}), "reload the studio"),
    (lambda d: d["pack"].update(starter_code={"python": "class Solution:\n    pass\n"}), "must keep the function twoSum"),
    (lambda d: d["pack"].update(starter_code={"ruby": "def two_sum; end"}), "unknown field"),
    (lambda d: d["pack"].update(comparator={"type": "custom"}), "custom checker"),
    (lambda d: d["pack"].update(limits={"time_ms": 10, "memory_mb": 256}), "time_ms"),
    (lambda d: d.update(examples=[]), "examples"),
    # The examples fit the new return type; the installed hidden tests (index pairs) do not.
    (lambda d: (d["pack"]["function"].update(returns="bool[]"), [e.update(output="[true, false]") for e in d["examples"]]),
     "does not fit this signature"),
])
def test_invalid_drafts_are_refused_with_readable_messages(platform, change, message):
    doc = studio(platform, "two-sum")
    draft = draft_from(doc)
    change(draft)
    check = platform.admin.post(STUDIO.format("two-sum") + "/check", json=draft).json()
    assert not check["ok"] and message in check["error"], check["error"]
    refused = platform.admin.put(STUDIO.format("two-sum"), json=draft)
    assert refused.status_code == 422 and message in refused.json()["detail"]
    assert "hidden_tests[" not in refused.json()["detail"]  # positions read as "Hidden test N"
    assert not studio(platform, "two-sum")["edited"]


def test_signature_edits_regenerate_starters_and_drivers_and_revalidate_installed_tests(platform):
    doc = studio(platform, "two-sum")
    draft = draft_from(doc)
    draft["pack"]["function"]["name"] = "pairSum"
    draft["pack"]["function"]["params"][1]["type"] = "long"
    check = platform.admin.post(STUDIO.format("two-sum") + "/check", json=draft).json()
    assert check["ok"], check["error"]
    assert "def pairSum(self, nums: List[int], target: int)" in check["starter_code"]["python"]
    assert "long long target" in check["starter_code"]["cpp"] and "pairSum" in check["drivers"]["cpp"]
    assert "func='pairSum'" in check["drivers"]["python"] and "the candidate's Solution class" in check["drivers"]["java"] + check["drivers"]["python"]
    saved = save(platform, "two-sum", draft)
    problem = effective(platform, "two-sum")
    assert problem.signature.function == "pairSum" and str(problem.signature.params[1].type) == "long"
    assert all(test.input_path is not None for test in problem.hidden)  # installed tests still used
    # A starter written for the old name is refused once the function is renamed.
    draft = draft_from(saved)
    draft["pack"]["starter_code"] = {"python": doc["starter_code"]["python"]}
    assert platform.admin.put(STUDIO.format("two-sum"), json=draft).status_code == 422
    # Stale revisions are refused instead of overwriting another administrator's edit.
    stale = draft_from(doc)
    assert platform.admin.put(STUDIO.format("two-sum"), json=stale).status_code == 409
    assert platform.admin.delete(STUDIO.format("two-sum"), params={"revision": 99}).status_code == 409


def test_custom_checker_problems_keep_their_checker_and_signature(platform):
    doc = studio(platform, "course-schedule-ii")
    assert doc["custom_checker"] and doc["signature_locked"] and doc["pack"]["comparator"] == {"type": "custom"}
    draft = draft_from(doc)
    draft["pack"]["function"]["name"] = "renamed"  # ignored: the installed checker reads the installed signature
    draft["hidden_tests"].append({"name": "admin-cycle", "input": '{"numCourses": 2, "prerequisites": [[0, 1], [1, 0]]}', "output": "[]"})
    saved = save(platform, "course-schedule-ii", draft)
    assert saved["pack"]["function"]["name"] == "findOrder" and saved["hidden_tests"][-1]["name"] == "admin-cycle"
    problem = effective(platform, "course-schedule-ii")
    assert problem.comparator.type == "custom" and problem.comparator.checker is not None
    body = {"title": "Checker publish", "duration_minutes": 30, "sets": [{"name": "Set A", "problems": [{"problem_id": "course-schedule-ii", "points": 100}]}]}
    created = platform.admin.post(PREFIX + "/admin/assessments", json=body).json()
    assert platform.admin.post(PREFIX + f"/admin/assessments/{created['id']}/publish").status_code == 200
    from codzo.platform.router import get_snapshot_problem
    from codzo.platform.database import Assessment
    with platform.db.sessions() as db:
        frozen = get_snapshot_problem(SimpleNamespace(app=platform.app), db.get(Assessment, created["id"]), "course-schedule-ii")
    assert frozen.comparator.type == "custom" and frozen.hidden[-1].name == "admin-cycle"


class RecordingJudge:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def judge(self, problem, language, code, *, mode="submit", stop_on_failure=False, reveal_hidden=None, **_):
        if self.fail:
            raise SandboxError("cannot reach go-judge")
        self.calls.append({"problem": problem, "language": language, "mode": mode, "reveal": reveal_hidden})
        tests = problem.examples + (problem.hidden if mode == "submit" else [])
        results = [JudgeTestResult(index=i + 1, name=t.name, hidden=t.hidden, verdict=Verdict.ACCEPTED, input="shown") for i, t in enumerate(tests)]
        return SubmissionResult(problem_id=problem.id, language=language, mode=mode, verdict=Verdict.ACCEPTED, passed=len(tests),
                                total=len(tests), score=100, time_limit_ms=1000, memory_limit_mb=256, judge_time_ms=1.0, tests=results)


def test_run_judges_the_unsaved_draft_with_hidden_details_for_administrators(platform):
    judge = RecordingJudge()
    platform.app.state.judge = judge
    doc = studio(platform, "two-sum")
    draft = draft_from(doc)
    draft["hidden_tests"] = draft["hidden_tests"][:2] + [{"name": "draft-only", "input": '{"nums": [5, 5], "target": 10}', "output": "[0, 1]"}]
    run = platform.admin.post(STUDIO.format("two-sum") + "/run", json={"language": "python", "code": "class Solution: pass", "mode": "submit", "draft": draft})
    assert run.status_code == 200, run.text
    assert run.json()["total"] == len(doc["examples"]) + 3 and judge.calls[-1]["reveal"] is True
    assert [t.name for t in judge.calls[-1]["problem"].hidden][-1] == "draft-only"
    assert not studio(platform, "two-sum")["edited"]  # running never saves
    saved_run = platform.admin.post(STUDIO.format("two-sum") + "/run", json={"language": "cpp", "code": "x", "mode": "run"})
    assert saved_run.status_code == 200 and saved_run.json()["total"] == len(doc["examples"])
    broken = {**draft, "hidden_tests": [{"name": "bad", "input": "{", "output": "1"}]}
    assert platform.admin.post(STUDIO.format("two-sum") + "/run", json={"language": "python", "code": "x", "draft": broken}).status_code == 422
    platform.app.state.judge = RecordingJudge(fail=True)
    unavailable = platform.admin.post(STUDIO.format("two-sum") + "/run", json={"language": "python", "code": "x"})
    assert unavailable.status_code == 503 and "sandbox" in unavailable.json()["detail"]


def test_studio_is_administrator_only_and_accepts_large_drafts(platform):
    anonymous = TestClient(platform.app)
    assert anonymous.get(STUDIO.format("two-sum")).status_code == 401
    assert anonymous.put(STUDIO.format("two-sum"), json={}).status_code == 401
    assert anonymous.post(STUDIO.format("two-sum") + "/run", json={"language": "python", "code": "x"}).status_code == 401
    assert platform.admin.get(STUDIO.format("no-such-problem")).status_code == 404
    # A draft well above the default 256 KB request limit (inline tests up to the 8 MiB pack limit).
    doc = studio(platform, "two-sum")
    draft = draft_from(doc)
    big = json.dumps({"nums": list(range(60_000)), "target": 119_997})
    draft["hidden_tests"].append({"name": "admin-big", "input": big, "output": "[59998, 59999]"})
    assert len(json.dumps(draft)) > 300_000
    saved = save(platform, "two-sum", draft)
    assert saved["hidden_tests"][-1]["large"] and saved["hidden_tests"][-1]["input"] is None
