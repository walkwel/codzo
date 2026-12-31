"""Work a candidate saved but never submitted: shown on the administrator's report for review, never marked."""
from __future__ import annotations

from codzo.platform.database import Draft, Submission
from sqlalchemy import select
from test_platform import PREFIX, assessment, join, platform, submit  # noqa: F401  (fixture)
from test_written_platform import complete_code, write, written, written_assessment  # noqa: F401  (fixture)

FIRST = "def two_sum(nums, target):\n    return [9, 9]\n"
LATEST = "def two_sum(nums, target):\n    seen = {}\n    return [0, 1]\n"
JAVA = "class Solution {\n    int[] twoSum(int[] nums, int target) { return new int[] {0, 1}; }\n}\n"


def save(client, code, language="python"):
    response = client.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": language, "code": code})
    assert response.status_code == 200, response.text


def run(client, key, code, language="python"):
    response = submit(client, key, mode="run", code=code, language=language)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def finish_run(platform, run_id, passed=2, total=3, verdict="WRONG_ANSWER"):
    with platform.db.sessions.begin() as db:
        row = db.get(Submission, run_id)
        row.status, row.result = "completed", {"verdict": verdict, "passed": passed, "total": total, "score": 0}


def report(platform, attempt_id):
    response = platform.admin.get(PREFIX + f"/admin/candidates/{attempt_id}")
    assert response.status_code == 200, response.text
    data = response.json()
    [solution] = data["solutions"]
    return data, solution


def test_code_that_was_only_run_is_shown_with_its_last_run_and_never_marked(platform):
    client, attempt, _ = join(platform, assessment(platform))
    run(client, "sample-run-0001", FIRST)
    save(client, FIRST)
    latest = run(client, "sample-run-0002", LATEST)
    save(client, LATEST)  # the editor saves right after each run
    finish_run(platform, latest)
    assert client.post(PREFIX + "/candidate/finalize").status_code == 200

    data, solution = report(platform, attempt["id"])
    saved = solution["saved_work"]
    assert [(e["language"], e["code"], e["run"], e["starter"]) for e in saved["code"]] == [("python", LATEST, "ran", False)]
    last = saved["last_run"]
    assert last["code"] == LATEST and last["matches_saved"] and (last["passed"], last["total"]) == (2, 3)
    assert last["verdict"] == "WRONG_ANSWER" and last["status"] == "completed" and saved["written"] is None
    # Unchanged: nothing was submitted, so nothing is marked.
    assert solution["submission"] is None and solution["state"] == "none" and solution["earned"] == 0
    assert solution["draft_languages"] == ["python"] and data["candidate"]["score"] == 0


def test_saved_code_that_was_never_run_says_so(platform):
    client, attempt, _ = join(platform, assessment(platform))
    save(client, LATEST)
    save(client, "   \n", language="java")  # a blank draft is left out
    _, solution = report(platform, attempt["id"])
    assert solution["saved_work"] == {"code": [{"language": "python", "code": LATEST, "saved_at": solution["saved_work"]["code"][0]["saved_at"],
                                                "starter": False, "run": "not_run"}],
                                      "last_run": None, "written": None}


def test_code_changed_after_its_last_run_shows_both(platform):
    client, attempt, _ = join(platform, assessment(platform))
    ran = run(client, "sample-run-0001", FIRST)
    save(client, LATEST)
    with platform.db.sessions.begin() as db:  # the run came first
        draft = db.scalar(select(Draft).where(Draft.candidate_id == attempt["id"]))
        db.get(Submission, ran).created_at = draft.updated_at - 30
    _, solution = report(platform, attempt["id"])
    saved = solution["saved_work"]
    assert [(e["code"], e["run"]) for e in saved["code"]] == [(LATEST, "edited")]
    assert saved["last_run"]["code"] == FIRST and not saved["last_run"]["matches_saved"]
    assert saved["last_run"]["status"] == "queued"


def test_code_saved_before_the_last_run_or_in_another_language(platform):
    client, attempt, _ = join(platform, assessment(platform))
    save(client, FIRST)
    save(client, JAVA, language="java")
    ran = run(client, "sample-run-0001", LATEST)
    with platform.db.sessions.begin() as db:
        drafts = {d.language: d for d in db.scalars(select(Draft).where(Draft.candidate_id == attempt["id"]))}
        drafts["python"].updated_at = db.get(Submission, ran).created_at - 60
        drafts["java"].updated_at = db.get(Submission, ran).created_at - 30
    _, solution = report(platform, attempt["id"])
    saved = solution["saved_work"]
    # Newest first: the Java draft, then the Python one the run changed.
    assert [(e["language"], e["run"]) for e in saved["code"]] == [("java", "other_language"), ("python", "differs")]
    assert saved["last_run"]["code"] == LATEST and not saved["last_run"]["matches_saved"]


def test_running_the_starter_code_is_marked_as_such(platform):
    client, attempt, _ = join(platform, assessment(platform))
    starter = platform.admin.get(PREFIX + "/admin/problems/two-sum").json()["starter_code"]["python"]
    run(client, "sample-run-0001", starter)  # unchanged code is never saved as a draft
    _, solution = report(platform, attempt["id"])
    saved = solution["saved_work"]
    assert saved["code"] == [] and saved["last_run"]["starter"] and not saved["last_run"]["matches_saved"]


def test_nothing_extra_is_shown_once_code_was_submitted(platform):
    client, attempt, _ = join(platform, assessment(platform))
    submitted = submit(client, "request-0001", code=FIRST).json()["id"]
    complete_code(platform, submitted, 100)
    run(client, "sample-run-0001", LATEST)
    save(client, LATEST)  # changed afterwards and never submitted again
    _, solution = report(platform, attempt["id"])
    assert solution["saved_work"] is None
    assert solution["submission"]["code"] == FIRST and solution["state"] == "scored" and solution["earned"] == 100


def test_each_kind_shows_its_saved_work_only_when_that_kind_was_not_submitted(written):
    platform, _ = written
    value = written_assessment(written)
    wrote, wrote_attempt, _ = join(platform, value, roll="W001")
    assert write(wrote, "written-request-001").status_code == 202
    save(wrote, LATEST)
    _, solution = report(platform, wrote_attempt["id"])
    assert solution["written"] is not None and solution["code"] is None
    saved = solution["saved_work"]
    assert [(e["code"], e["run"]) for e in saved["code"]] == [(LATEST, "not_run")] and saved["written"] is None

    coded, coded_attempt, _ = join(platform, value, roll="W002")
    complete_code(platform, submit(coded, "request-0001", code=FIRST).json()["id"], 100)
    save(coded, "Use a hash map from value to index.", language="written")
    save(coded, LATEST)  # code was submitted: its later draft is not shown
    _, solution = report(platform, coded_attempt["id"])
    saved = solution["saved_work"]
    assert saved["code"] == [] and saved["last_run"] is None
    assert saved["written"]["text"] == "Use a hash map from value to index."

    blank, blank_attempt, _ = join(platform, value, roll="W003")
    complete_code(platform, submit(blank, "request-0001", code=FIRST).json()["id"], 100)
    save(blank, "  ", language="written")
    assert report(platform, blank_attempt["id"])[1]["saved_work"] is None
