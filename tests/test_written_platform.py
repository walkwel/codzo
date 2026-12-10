"""Written solutions share attempt rules but never enter the compiler pipeline."""
from __future__ import annotations

import asyncio
import csv
import io
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from codzo.platform.database import Assessment, Audit, Candidate, Database, ResponseChoice, Submission
from codzo.platform.worker import EvaluationWorkers
from codzo.platform.written_grading import WrittenGradingError, WrittenGradingUnavailable
from test_platform import PREFIX, assessment, join, platform, submit


class GraderDouble:
    model = "frozen-test-model"

    def __init__(self, available=True, error=None):
        self.available, self.error, self.calls = available, error, []

    def configured(self, policy=None):
        return self.available

    async def grade(self, problem, response, guidance="", policy=None):
        self.calls.append((problem.id, response, guidance, policy))
        if self.error:
            raise self.error
        return {"kind": "written", "verdict": "WRITTEN_EVALUATED", "score": 62,
                "rubric_version": "walkwel-written-v1", "model": self.model,
                "criteria": [{"id": "correctness", "score": 25, "max_score": 40,
                              "feedback": "Algorithm is plausible; some edge cases are not established", "evidence": "hash map"}],
                "summary": "Partially justified approach", "flags": ["missing_edge_cases"], "review_required": True}


@pytest.fixture
def written(platform, monkeypatch):
    grader = GraderDouble()
    monkeypatch.setattr(platform.app.state, "written_grader", grader)
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", grader.model)
    return platform, grader


def written_assessment(written, **kwargs):
    platform, _ = written
    return assessment(platform, allow_written=True, **kwargs)


def write(client, key="written-request-001", response="Use a hash map. Iterate over values, checking target-value before insertion. O(n) time and O(n) space.", **kwargs):
    return client.post(PREFIX + "/candidate/written-submissions", json={"problem_id": "two-sum", "text": response,
                        "idempotency_key": key, **kwargs})


def report(platform, candidate_id):
    response = platform.admin.get(PREFIX + f"/admin/candidates/{candidate_id}")
    assert response.status_code == 200, response.text
    return response.json()


def complete_code(platform, submission_id, score):
    with platform.db.sessions.begin() as db:
        row = db.get(Submission, submission_id)
        row.status, row.result = "completed", {"score": score, "verdict": "ACCEPTED" if score == 100 else "WRONG_ANSWER"}


def test_written_opt_in_and_publish_readiness(written):
    platform, grader = written
    value = assessment(platform)
    assert value["allow_written"] is False
    candidate, _, _ = join(platform, value)
    assert write(candidate).status_code == 422
    assert candidate.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": "written", "code": "approach"}).status_code == 422
    assert candidate.get(PREFIX + "/candidate/problems/two-sum/draft?language=written").status_code == 422
    disabled = written_assessment(written, publish=False)
    grader.available = False
    response = platform.admin.post(PREFIX + f"/admin/assessments/{disabled['id']}/publish")
    assert response.status_code == 422
    assert platform.admin.get(PREFIX + "/admin/grading-config").json()["configured"] is False
    assert candidate.get(PREFIX + "/admin/grading-config").status_code == 401


def test_written_drafts_preserve_text_and_rejoin_without_switching_mode(written):
    platform, grader = written
    value = written_assessment(written)
    candidate, attempt, identity = join(platform, value)
    content = "\n  Approach:\n  use a hash map\n\n"
    path = PREFIX + "/candidate/problems/two-sum/draft"
    saved = candidate.put(path, json={"language": "written", "code": content, "revision": 0})
    assert saved.status_code == 200 and saved.json()["code"] == content
    assert candidate.put(path, json={"language": "written", "code": "stale", "revision": 0}).status_code == 409
    assert candidate.get(path + "?language=written").json()["code"] == content
    assert candidate.put(path, json={"language": "python", "code": "def two_sum(): pass", "revision": 0}).status_code == 200
    resumed = TestClient(platform.app).post(PREFIX + "/candidate/join", json=identity).json()
    assert resumed["assessment"]["allow_written"] is True
    assert resumed["answer_modes"] == {} and len(resumed["drafts"]) == 2
    assert resumed["deadline"] == attempt["deadline"]
    assert EvaluationWorkers(platform.app).claim() is None and not grader.calls


@pytest.mark.parametrize("response", ["", "  \n\t ", "x" * 20001])
def test_written_rejects_empty_or_oversized_text(written, response):
    platform, _ = written
    candidate, _, _ = join(platform, written_assessment(written))
    assert write(candidate, response=response).status_code == 422
    assert candidate.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": "written", "code": "x" * 20001}).status_code == 422


def test_written_submission_is_immutable_idempotent_authorized_and_waits_for_finish(written):
    platform, grader = written
    value = written_assessment(written)
    candidate, attempt, _ = join(platform, value)
    other, _, _ = join(platform, value, roll="OTHER001")
    submitted = write(candidate)
    assert submitted.status_code == 202
    row = submitted.json()
    assert row["kind"] == row["language"] == "written" and row["status"] == "awaiting_finish"
    assert write(candidate).json()["id"] == row["id"]
    assert write(candidate, response="other").status_code == 409
    assert submit(candidate, key="written-request-001").status_code == 409
    assert other.get(PREFIX + f"/candidate/submissions/{row['id']}").status_code == 404
    assert other.put(PREFIX + f"/admin/submissions/{row['id']}/written-review", json={"score": 99, "reason": "injection"}).status_code == 401
    assert write(candidate, "written-unassigned", problem_id="valid-parentheses").status_code == 404
    assert EvaluationWorkers(platform.app).claim() is None and not grader.calls
    value = report(platform, attempt["id"])["candidate"]
    assert value["written_pending"] == 1 and value["score"] == 0 and value["grade_status"] == "pending"


def test_latest_code_and_latest_written_both_count_runs_and_drafts_do_not_switch_them(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    code = submit(candidate).json()
    complete_code(platform, code["id"], 90)
    first = write(candidate).json()
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    # The written approach is added beside the code: a submission replaces only its own kind.
    assert candidate.get(PREFIX + f"/candidate/submissions/{code['id']}").status_code == 200
    mode = own["answer_modes"]["two-sum"]
    assert mode["kind"] == "written" and own["set"]["problems"][0]["answer_mode"] == "written"
    assert mode["code"]["submission_id"] == code["id"] and mode["written"]["submission_id"] == first["id"]
    assert mode["written"]["status"] == "awaiting_finish"
    assert own["score"] == 90  # while the test runs, the written grade stays hidden: the code's marks show
    run = submit(candidate, "run-with-written", mode="run").json()
    complete_code(platform, run["id"], 100)
    assert candidate.get(PREFIX + "/candidate/attempt").json()["answer_modes"]["two-sum"]["code"]["submission_id"] == code["id"]
    second = write(candidate, "written-revision-002", response="Refined hash map approach").json()
    assert candidate.get(PREFIX + f"/candidate/submissions/{first['id']}").status_code == 404
    assert candidate.get(PREFIX + f"/candidate/submissions/{code['id']}").status_code == 200
    final_code = submit(candidate, "final-code-request").json()
    complete_code(platform, final_code["id"], 50)
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["score"] == 50  # the latest code counts, not the best one
    assert own["answer_modes"]["two-sum"]["kind"] == "code"
    assert candidate.get(PREFIX + f"/candidate/submissions/{code['id']}").status_code == 404
    assert candidate.get(PREFIX + f"/candidate/submissions/{second['id']}").status_code == 200
    # What remains: the latest code, the latest written approach and the latest example run.
    assert sorted((s["mode"], s["id"]) for s in own["submissions"]) == sorted(
        [("run", run["id"]), ("submit", final_code["id"]), ("submit", second["id"])])
    assert {s["id"] for s in own["submissions"] if s["is_selected"]} == {final_code["id"], second["id"]}
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    job = workers.claim("written")
    assert job.id == second["id"]  # only the latest written approach is graded
    asyncio.run(workers.evaluate(job))  # the grader double gives 62
    assert workers.claim("written") is None
    data = report(platform, attempt["id"])["candidate"]
    assert data["code_score"] == 50 and data["written_score"] == 62 and data["answer_mode"] == "mixed"
    assert data["coding_score"] == data["score"] == 62  # the problem counts the higher of the two


def test_only_latest_written_revision_graded_after_finish_with_frozen_guidance(written, monkeypatch):
    platform, grader = written
    value = written_assessment(written, sets=[{"name": "A", "problems": [{"problem_id": "two-sum", "points": 100,
                                           "written_guidance": "Expected O(n) time; do not reuse an element."}]}])
    candidate, attempt, _ = join(platform, value)
    first = write(candidate).json()
    second = write(candidate, "written-version-two", response="Second immutable hash map approach").json()
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", "different-model-after-publish")
    assert "written_guidance" not in str(candidate.get(PREFIX + "/candidate/attempt").json())
    assert "written_guidance" not in str(candidate.get(PREFIX + "/candidate/problems/two-sum").json())
    assert candidate.post(PREFIX + "/candidate/finalize").status_code == 200
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    assert row.id == second["id"]
    asyncio.run(workers.evaluate(row))
    assert len(grader.calls) == 1 and grader.calls[0][1] == "Second immutable hash map approach"
    assert grader.calls[0][2].startswith("Expected O(n)") and grader.calls[0][3]["model"] == GraderDouble.model
    assert workers.claim("written") is None
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["score"] == 62
    candidate_result = candidate.get(PREFIX + f"/candidate/submissions/{second['id']}").json()["result"]
    assert "criteria" not in candidate_result and "model" not in candidate_result
    data = report(platform, attempt["id"])
    assert data["candidate"]["written_review_pending"] == 1 and data["candidate"]["grade_status"] == "needs_attention"
    assert data["candidate"]["review_decision"] == "pending"
    assert data["candidate"]["score"] == data["candidate"]["written_score"] == 62
    # The first revision was replaced and removed; the report shows the latest answer only.
    assert [s["id"] for s in data["submissions"]] == [second["id"]] and first["id"] != second["id"]
    solution = data["solutions"][0]
    assert solution["submission"]["id"] == second["id"] and solution["state"] == "review" and solution["earned"] == 62


@pytest.mark.parametrize("termination", ["deadline", "close", "archive"])
def test_unattended_terminal_attempts_are_promoted_and_cannot_reopen_after_grading(written, termination):
    platform, _ = written
    value = written_assessment(written)
    candidate, attempt, _ = join(platform, value)
    write(candidate)
    if termination == "deadline":
        with platform.db.sessions.begin() as db:
            db.get(Candidate, attempt["id"]).deadline = time.time() - 1
    else:
        assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/close").status_code == 200
        if termination == "archive":
            assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/archive").status_code == 200
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    assert row and row.status == "running"
    with platform.db.sessions() as db:
        saved = db.get(Candidate, attempt["id"])
        assert saved.finalized_at is not None and saved.written_locked_at is not None
    assert platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/extend", json={"minutes": 5, "reason": "late extension"}).status_code == 409
    asyncio.run(workers.evaluate(row))
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 62


def test_extension_before_promotion_prevents_premature_grading(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    write(candidate)
    with platform.db.sessions.begin() as db:
        db.get(Candidate, attempt["id"]).deadline = time.time() - 1
    response = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/extend", json={"minutes": 5, "reason": "network interruption"})
    assert response.status_code == 200
    assert EvaluationWorkers(platform.app).claim("written") is None and not grader.calls


def test_configuration_outage_retains_raw_response_and_auto_resumes(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    grader.available = False
    assert candidate.post(PREFIX + "/candidate/finalize").status_code == 200
    workers = EvaluationWorkers(platform.app)
    assert workers.claim("written") is None
    blocked = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
    assert blocked["status"] == "blocked_config" and blocked["result"] is None
    data = report(platform, attempt["id"])
    assert data["candidate"]["written_failed"] == 1 and data["submissions"][0]["code"].startswith("Use a hash map")
    grader.available = True
    row = workers.claim("written")
    assert row.id == job["id"]
    asyncio.run(workers.evaluate(row))
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 62


def test_written_retry_failure_never_awards_marks_and_admin_can_recover(written):
    platform, grader = written
    grader.error = WrittenGradingError("private provider failure", retryable=True)
    candidate, attempt, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    for index in range(workers.written_max_attempts):
        row = workers.claim("written")
        assert row and row.attempts == index + 1
        asyncio.run(workers.evaluate(row))
        with platform.db.sessions.begin() as db:
            db.get(Submission, job["id"]).lease_until = time.time() - 1
    saved = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
    assert saved["status"] == "failed" and saved["result"] is None and "private provider" not in str(saved)
    assert report(platform, attempt["id"])["candidate"]["score_provisional"]
    # Administrators see the exact provider reason; candidates never do.
    failed = next(s for s in report(platform, attempt["id"])["submissions"] if s["id"] == job["id"])
    assert "private provider failure" in failed["diagnostic"]
    queue = platform.admin.get(PREFIX + f"/admin/written/queue?assessment_id={attempt['assessment']['id']}").json()
    assert queue["counts"]["failed"] == 1 and "private provider failure" in queue["failures"][0]["diagnostic"]
    grader.error = None
    assert platform.admin.post(PREFIX + f"/admin/submissions/{job['id']}/retry").status_code == 200
    asyncio.run(workers.evaluate(workers.claim("written")))
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 62


def test_configuration_removed_after_claim_does_not_burn_retry_budget(written):
    platform, grader = written
    candidate, _, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    grader.available = False
    asyncio.run(workers.evaluate(row))
    with platform.db.sessions() as db:
        saved = db.get(Submission, job["id"])
        assert saved.status == "blocked_config" and saved.attempts == 0
    grader.available = True
    row = workers.claim("written")
    assert row.attempts == 1
    asyncio.run(workers.evaluate(row))
    assert len(grader.calls) == 1


def test_rejected_credentials_do_not_trigger_unbounded_provider_calls(written):
    platform, grader = written
    candidate, _, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    grader.error = WrittenGradingUnavailable("Credentials rejected upstream")
    workers = EvaluationWorkers(platform.app)
    asyncio.run(workers.evaluate(workers.claim("written")))
    assert candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()["status"] == "failed"
    assert workers.claim("written") is None and len(grader.calls) == 1


def test_manual_review_preserves_ai_score_history_and_fences_late_results(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    path = PREFIX + f"/admin/submissions/{job['id']}/written-review"
    assert platform.admin.put(path, json={"score": 50, "reason": "Careful human review"}).status_code == 409
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    stale = workers.claim("written")
    reviewed = platform.admin.put(path, json={"score": 55, "reason": "Manual assessment during provider outage"})
    assert reviewed.status_code == 200
    workers.finish(stale, result={"score": 99, "verdict": "WRITTEN_EVALUATED"})
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 55
    revised = platform.admin.put(path, json={"score": 58, "reason": "Second reviewer confirmed extra valid edge case"}).json()
    assert revised["result"]["score"] is None and revised["result"]["effective_score"] == 58
    assert len(revised["result"]["manual_reviews"]) == 2
    data = report(platform, attempt["id"])["candidate"]
    assert data["written_review_pending"] == 0 and data["grade_status"] == "complete" and not data["score_provisional"]
    assert platform.admin.post(PREFIX + f"/admin/submissions/{job['id']}/retry").status_code == 409
    with platform.db.sessions() as db:
        assert len(db.scalars(select(Audit).where(Audit.action == "written.review")).all()) == 2


def test_human_override_keeps_original_ai_result_and_requires_reason(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    asyncio.run(workers.evaluate(workers.claim("written")))
    path = PREFIX + f"/admin/submissions/{job['id']}/written-review"
    for body in ({"score": 101, "reason": "valid reason"}, {"score": 50, "reason": ""}, {"score": 50, "reason": "    "}):
        assert platform.admin.put(path, json=body).status_code == 422
    saved = platform.admin.put(path, json={"score": 44, "reason": "Complexity claim does not match the proposed algorithm"}).json()
    assert saved["result"]["score"] == 62 and saved["result"]["effective_score"] == 44 and saved["result"]["criteria"]
    assert report(platform, attempt["id"])["candidate"]["score"] == 44


def test_written_fenced_leases_do_not_overwrite_recovered_results(written):
    platform, _ = written
    candidate, _, _ = join(platform, written_assessment(written))
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    stale = workers.claim("written")
    with platform.db.sessions.begin() as db:
        db.get(Submission, job["id"]).lease_until = time.time() - 1
    current = workers.claim("written")
    assert current.lease_owner != stale.lease_owner
    workers.finish(stale, result={"score": 99, "verdict": "WRITTEN_EVALUATED"})
    workers.finish(current, result={"score": 40, "verdict": "WRITTEN_EVALUATED"})
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 40


def test_only_saved_drafts_are_not_silently_submitted_at_finish(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    assert candidate.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": "written", "code": "Unsubmitted private draft"}).status_code == 200
    candidate.post(PREFIX + "/candidate/finalize")
    assert EvaluationWorkers(platform.app).claim("written") is None and not grader.calls
    data = report(platform, attempt["id"])
    assert not data["submissions"] and data["candidate"]["answer_mode"] == "none"
    assert data["drafts"][0]["code"] == "Unsubmitted private draft"


def test_idempotent_written_retry_after_finish_does_not_mutate_selection(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    earlier = write(candidate).json()
    selected = write(candidate, "last-written-idem", response="Final chosen algorithm").json()
    candidate.post(PREFIX + "/candidate/finalize")
    # The latest answer's request stays idempotent after finishing...
    retry = write(candidate, "last-written-idem", response="Final chosen algorithm")
    assert retry.status_code == 202 and retry.json()["id"] == selected["id"]
    # ...while replaying the replaced request (its answer was removed) is refused.
    assert write(candidate).status_code == 409
    assert write(candidate, "new-after-finish", response="Too late").status_code == 409
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["answer_modes"]["two-sum"]["submission_id"] == selected["id"] != earlier["id"]
    assert [s["id"] for s in report(platform, attempt["id"])["submissions"]] == [selected["id"]]


def test_concurrent_written_revisions_leave_one_selected_immutable_response(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    cookies = dict(candidate.cookies)

    def save(index):
        independent = TestClient(platform.app)
        independent.cookies.update(cookies)
        return write(independent, f"concurrent-written-{index}", response=f"Algorithm revision {index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, range(2)))
    assert all(r.status_code == 202 for r in responses)
    data = report(platform, attempt["id"])
    # The revisions serialize on the candidate lock: the later one replaced the other.
    chosen = [s for s in data["submissions"] if s["is_selected"]]
    assert len(data["submissions"]) == len(chosen) == 1
    assert chosen[0]["id"] in {r.json()["id"] for r in responses}
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    assert row.id == chosen[0]["id"]
    asyncio.run(workers.evaluate(row))
    assert len(grader.calls) == 1


def test_finalize_and_written_save_race_has_one_consistent_winner(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    write(candidate)
    cookies = dict(candidate.cookies)

    def revise():
        other = TestClient(platform.app)
        other.cookies.update(cookies)
        return write(other, "racing-final-written", response="Concurrent revised algorithm")

    with ThreadPoolExecutor(max_workers=2) as pool:
        save_future = pool.submit(revise)
        finish_future = pool.submit(candidate.post, PREFIX + "/candidate/finalize")
        saved, finished = save_future.result(), finish_future.result()
    assert saved.status_code in (202, 409) and finished.status_code == 200
    selected = candidate.get(PREFIX + "/candidate/attempt").json()["answer_modes"]["two-sum"]["submission_id"]
    if saved.status_code == 202:
        assert selected == saved.json()["id"]
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    assert row.id == selected
    asyncio.run(workers.evaluate(row))
    assert workers.claim("written") is None and len(grader.calls) == 1


def test_written_provider_failure_awards_no_written_marks_and_the_code_still_counts(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    code = submit(candidate).json()
    complete_code(platform, code["id"], 100)
    job = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    grader.error = WrittenGradingError("invalid model permission", retryable=False)
    workers = EvaluationWorkers(platform.app)
    asyncio.run(workers.evaluate(workers.claim("written")))
    data = report(platform, attempt["id"])
    assert data["candidate"]["written_score"] == 0 and data["candidate"]["written_failed"] == 1
    assert data["candidate"]["code_score"] == data["candidate"]["score"] == 100  # the code was evaluated too
    assert data["candidate"]["score_provisional"] and data["candidate"]["grade_status"] == "needs_attention"
    assert data["candidate"]["answer_mode"] == "mixed"
    assert next(s for s in data["submissions"] if s["id"] == job["id"])["result"] is None


def test_code_and_written_queue_claims_have_independent_lanes(written):
    platform, _ = written
    value = written_assessment(written)
    notepad, _, _ = join(platform, value)
    written_job = write(notepad).json()
    notepad.post(PREFIX + "/candidate/finalize")
    coder, _, _ = join(platform, value, roll="CODE-LANE")
    code_job = submit(coder).json()
    workers = EvaluationWorkers(platform.app)
    code_row = workers.claim("code")
    assert code_row.id == code_job["id"]
    written_row = workers.claim("written")
    assert written_row.id == written_job["id"]
    assert code_row.lease_owner != written_row.lease_owner


def test_replaced_written_answer_is_removed_and_cannot_be_reviewed_or_retried(written):
    platform, _ = written
    candidate, _, _ = join(platform, written_assessment(written))
    stale = write(candidate).json()
    write(candidate, "latest-admin-check", response="Latest selected approach")
    candidate.post(PREFIX + "/candidate/finalize")
    assert platform.admin.put(PREFIX + f"/admin/submissions/{stale['id']}/written-review", json={"score": 100, "reason": "Cannot use stale response"}).status_code == 404
    assert platform.admin.post(PREFIX + f"/admin/submissions/{stale['id']}/retry").status_code == 404


def test_score_sorting_and_export_follow_same_order(written):
    platform, _ = written
    value = written_assessment(written)
    enrolled = []
    for index, mark in enumerate((25, 100, 50)):
        candidate, attempt, _ = join(platform, value, roll=f"SCORE{index}")
        submitted = submit(candidate).json()
        complete_code(platform, submitted["id"], mark)
        enrolled.append(attempt["id"])
    for sorting, expected in (("score_asc", [25, 50, 100]), ("score_desc", [100, 50, 25])):
        query = f"assessment_id={value['id']}&sort={sorting}"
        rows = platform.admin.get(PREFIX + "/admin/candidates?" + query).json()
        assert [r["score"] for r in rows] == expected
        exported = platform.admin.get(PREFIX + "/admin/reports.csv?" + query)
        records = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
        assert [float(r["score"]) for r in records] == expected


def test_finished_code_results_remain_provisional_until_submit_jobs_complete(written):
    platform, _ = written
    value = assessment(platform)
    candidate, attempt, _ = join(platform, value)
    code = submit(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    pending = report(platform, attempt["id"])["candidate"]
    assert pending["grade_status"] == "pending" and pending["score_provisional"] and pending["code_pending"] == 1
    query = f"assessment_id={value['id']}"
    assert platform.admin.get(PREFIX + "/admin/candidates?" + query + "&grading_state=complete").json() == []
    assert len(platform.admin.get(PREFIX + "/admin/candidates?" + query + "&grading_state=pending").json()) == 1
    exported = platform.admin.get(PREFIX + "/admin/reports.csv?" + query + "&grading_state=pending")
    exported_row = next(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
    assert exported_row["score_provisional"] == "True" and exported_row["code_pending"] == "1"
    complete_code(platform, code["id"], 85)
    final = report(platform, attempt["id"])["candidate"]
    assert final["grade_status"] == "complete" and not final["score_provisional"] and final["code_pending"] == 0
    assert final["score"] == 85


def test_reviewed_mixed_response_stays_provisional_while_code_is_pending(written):
    platform, _ = written
    value = written_assessment(written, sets=[{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 70},
                                                                           {"problem_id": "valid-parentheses", "points": 30}]}])
    candidate, attempt, _ = join(platform, value)
    written_job = write(candidate).json()
    code_job = submit(candidate, problem_id="valid-parentheses").json()
    candidate.post(PREFIX + "/candidate/finalize")
    assert platform.admin.put(PREFIX + f"/admin/submissions/{written_job['id']}/written-review",
                              json={"score": 60, "reason": "Human reviewed the written algorithm"}).status_code == 200
    pending = report(platform, attempt["id"])["candidate"]
    assert pending["answer_mode"] == "mixed" and pending["written_review_pending"] == 0
    assert pending["grade_status"] == "pending" and pending["score_provisional"] and pending["code_pending"] == 1
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score_provisional"]
    complete_code(platform, code_job["id"], 100)
    final = report(platform, attempt["id"])["candidate"]
    assert final["score"] == 72 and final["grade_status"] == "complete" and not final["score_provisional"]


def test_replaced_code_and_sample_runs_do_not_make_written_score_provisional(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    old_code = submit(candidate).json()  # never evaluated: the newer code replaces it
    newer = submit(candidate, "newer-code").json()
    complete_code(platform, newer["id"], 30)
    sample_run = submit(candidate, "sample-run-ignore", mode="run").json()
    selected = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    platform.admin.put(PREFIX + f"/admin/submissions/{selected['id']}/written-review",
                       json={"score": 50, "reason": "Reviewed independent written approach"})
    final = report(platform, attempt["id"])["candidate"]
    assert final["answer_mode"] == "mixed" and final["code_pending"] == final["code_failed"] == 0
    assert final["grade_status"] == "complete" and not final["score_provisional"]
    with platform.db.sessions.begin() as db:
        assert db.get(Submission, old_code["id"]) is None  # replaced by the newer code
        db.get(Submission, sample_run["id"]).status = "failed"
    final = report(platform, attempt["id"])["candidate"]
    assert (final["code_score"], final["written_score"], final["score"]) == (30, 50, 50)
    assert final["grade_status"] == "complete" and not final["score_provisional"]


def test_latest_failed_code_requires_attention_and_later_completion_resolves_it(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, assessment(platform))
    failed = submit(candidate).json()
    with platform.db.sessions.begin() as db:
        db.get(Submission, failed["id"]).status = "failed"
    attention = report(platform, attempt["id"])["candidate"]
    assert attention["code_failed"] == 1 and attention["grade_status"] == "needs_attention" and attention["score_provisional"]
    retried = submit(candidate, "successful-code-again").json()
    complete_code(platform, retried["id"], 75)
    candidate.post(PREFIX + "/candidate/finalize")
    final = report(platform, attempt["id"])["candidate"]
    assert final["code_failed"] == 0 and final["grade_status"] == "complete" and not final["score_provisional"] and final["score"] == 75


def test_candidate_never_receives_ai_feedback_that_might_quote_private_guidance(written, monkeypatch):
    platform, grader = written
    secret = "PRIVATE-EXPECTATION: use a dual-index auxiliary map"
    value = written_assessment(written, sets=[{"name": "A", "problems": [{"problem_id": "two-sum", "points": 100,
                                                                          "written_guidance": secret}]}])
    candidate, attempt, _ = join(platform, value)
    submitted = write(candidate).json()

    async def unsafe_provider_feedback(*args, **kwargs):
        return {"kind": "written", "verdict": "WRITTEN_EVALUATED", "score": 42, "summary": secret,
                "criteria": [{"feedback": secret, "evidence": secret}], "flags": [secret], "limitations": [secret]}

    monkeypatch.setattr(grader, "grade", unsafe_provider_feedback)
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    asyncio.run(workers.evaluate(workers.claim("written")))
    own_submission = candidate.get(PREFIX + f"/candidate/submissions/{submitted['id']}").json()
    own_attempt = candidate.get(PREFIX + "/candidate/attempt").json()
    assert secret not in str(own_submission) and secret not in str(own_attempt)
    assert own_submission["result"] == {"kind": "written", "verdict": "WRITTEN_EVALUATED", "score": 42}
    admin_report = report(platform, attempt["id"])
    assert admin_report["submissions"][0]["result"]["summary"] == secret


def test_mixed_reports_weight_once_and_share_filtering_with_csv(written):
    platform, _ = written
    value = written_assessment(written, sets=[{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 70},
                                                                          {"problem_id": "valid-parentheses", "points": 30}]}])
    candidate, attempt, _ = join(platform, value)
    code = submit(candidate, problem_id="valid-parentheses").json()
    complete_code(platform, code["id"], 100)
    write(candidate)
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    asyncio.run(workers.evaluate(workers.claim("written")))
    data = report(platform, attempt["id"])["candidate"]
    assert data["answer_mode"] == "mixed" and data["code_score"] == 30 and data["written_score"] == 43.4 and data["score"] == 73.4
    _, none, _ = join(platform, value, roll="NO-RESPONSE")
    queries = ("response_type=written&sort=score_desc", "response_type=mixed&grading_state=needs_attention", "min_score=70&max_score=80", "search=23CSE001&status=completed")
    for query in queries:
        query = f"assessment_id={value['id']}&{query}"
        rows = platform.admin.get(PREFIX + "/admin/candidates?" + query).json()
        assert [r["id"] for r in rows] == [attempt["id"]]
        exported = platform.admin.get(PREFIX + "/admin/reports.csv?" + query)
        records = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
        assert len(records) == 1 and records[0]["answer_mode"] == "mixed" and records[0]["written_score"] == "43.4"
    rows = platform.admin.get(PREFIX + f"/admin/candidates?assessment_id={value['id']}&response_type=none").json()
    assert [r["id"] for r in rows] == [none["id"]]
    assert platform.admin.get(PREFIX + "/admin/candidates?min_score=90&max_score=20").status_code == 422


def test_additive_migration_preserves_legacy_rows_and_code_semantics(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    database.initialize()
    with database.sessions.begin() as db:
        a = Assessment(title="Legacy", join_code="LEGACY", sets=[{"name": "A", "problems": [{"problem_id": "two-sum", "points": 100}]}])
        db.add(a)
        db.flush()
        c = Candidate(assessment_id=a.id, roll_number="OLD001", name="Legacy Candidate", course="CS", pin_hash="legacy", set_name="A", deadline=time.time() + 60)
        db.add(c)
        db.flush()
        s = Submission(candidate_id=c.id, assessment_id=a.id, problem_id="two-sum", language="python", mode="submit", code="retained source", idempotency_key="legacy-key", status="completed", result={"score": 80, "verdict": "WRONG_ANSWER"})
        db.add(s)
        db.flush()
        sid = s.id
    # Reconstruct the exact additive shape absent from v1 without dropping work.
    with database.engine.begin() as connection:
        for table, column in (("platform_assessments", "allow_written"), ("platform_assessments", "written_policy"), ("platform_candidates", "written_locked_at"), ("platform_submissions", "kind")):
            connection.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
        connection.execute(text("DROP TABLE platform_response_choices"))
        connection.execute(text("UPDATE platform_schema_version SET version=1 WHERE id=1"))
    database.initialize()
    database.initialize()  # Safe on every worker/API startup.
    with database.sessions() as db:
        restored = db.get(Submission, sid)
        assert restored.code == "retained source" and restored.kind == "code" and restored.result["score"] == 80
        assert db.get(Assessment, restored.assessment_id).allow_written is False
        assert db.scalar(select(ResponseChoice)) is None
    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT version FROM platform_schema_version WHERE id=1")).scalar() == 3
        assert "platform_response_choices" in inspect(connection).get_table_names()
        assert {"platform_aptitude_questions", "platform_presence", "platform_resume_requests"} <= set(inspect(connection).get_table_names())
    database.close()
