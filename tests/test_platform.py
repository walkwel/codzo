"""Platform transactions and authorization; these tests do not execute candidate code.

Real compiler coverage remains in test_sandbox.py. Queue evaluation tests use a
deterministic judge double so infrastructure failures cannot hide platform bugs.
"""
from __future__ import annotations

import csv
import asyncio
import io
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.api import app
from codzo.platform.database import Admin, Candidate, LoginSession, Submission
from codzo.platform.security import COOKIE, verify_password
from codzo.platform.worker import EvaluationWorkers
from codzo.models import SubmissionResult, TestResult as JudgeTestResult, Verdict

PREFIX = "/api/platform"
ADMIN_PASSWORD = "test-administrator-password"


@pytest.fixture
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("CODZO_DATABASE_URL", f"sqlite:///{(tmp_path / 'assessment.db').as_posix()}")
    monkeypatch.setenv("CODZO_ADMIN_USERNAME", "reviewer")
    monkeypatch.setenv("CODZO_ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("CODZO_WORKER_ENABLED", "false")
    monkeypatch.setenv("CODZO_COOKIE_SECURE", "false")
    monkeypatch.delenv("CODZO_PUBLIC_ORIGIN", raising=False)
    with TestClient(app) as admin:
        response = admin.post(PREFIX + "/admin/login", json={"username": "reviewer", "password": ADMIN_PASSWORD})
        assert response.status_code == 200, response.text
        yield SimpleNamespace(admin=admin, db=app.state.platform, app=app, cookie=response.headers["set-cookie"])


def assessment(platform, *, sets=None, publish=True, **overrides):
    body = {"title": "Walkwel campus assessment", "duration_minutes": 90,
            "sets": sets or [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}], **overrides}
    result = platform.admin.post(PREFIX + "/admin/assessments", json=body)
    assert result.status_code == 201, result.text
    value = result.json()
    if publish:
        result = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish")
        assert result.status_code == 200, result.text
        value = result.json()
    return value


def join(platform, current_assessment, *, roll="23CSE001", pin="private-pin-123", **overrides):
    client = TestClient(platform.app)
    body = {"join_code": current_assessment["join_code"], "roll_number": roll,
            "name": "Aditi Sharma", "course": "B.Tech Computer Science", "pin": pin, **overrides}
    response = client.post(PREFIX + "/candidate/join", json=body)
    assert response.status_code == 200, response.text
    return client, response.json(), body


def submit(client, key="request-0001", **overrides):
    body = {"problem_id": "two-sum", "language": "python", "code": "def two_sum(nums, target):\n    return [0, 1]\n",
            "mode": "submit", "idempotency_key": key, **overrides}
    return client.post(PREFIX + "/candidate/submissions", json=body)


def test_sessions_require_auth_and_store_only_opaque_token_hashes(platform):
    anonymous = TestClient(platform.app)
    assert anonymous.get(PREFIX + "/admin/overview").status_code == 401
    assert anonymous.get(PREFIX + "/candidate/attempt").status_code == 401
    assert anonymous.get(PREFIX + "/session").json() == {"role": None}
    assert "httponly" in platform.cookie.lower()
    assert "samesite=strict" in platform.cookie.lower()
    with platform.db.sessions() as db:
        admin = db.scalar(select(Admin))
        assert admin.password_hash != ADMIN_PASSWORD
        assert verify_password(ADMIN_PASSWORD, admin.password_hash)
        sessions = db.scalars(select(LoginSession)).all()
        assert sessions and all(len(row.token_hash) == 64 for row in sessions)
        assert all(row.token_hash != platform.admin.cookies[COOKIE] for row in sessions)


def test_admin_sign_in_page_is_served_by_the_same_app_as_the_candidate_home(platform):
    # "/" is the candidate sign-in and "/admin" the administrator sign-in; the page picks the form from its URL.
    anonymous = TestClient(platform.app)
    home, admin = anonymous.get("/"), anonymous.get("/admin")
    assert admin.status_code == home.status_code
    assert admin.content == home.content
    assert anonymous.get("/admin/", follow_redirects=False).headers.get("location", "").endswith("/admin")


def test_cross_origin_mutations_are_blocked(platform):
    response = platform.admin.post(PREFIX + "/logout", headers={"Origin": "https://attacker.example"})
    assert response.status_code == 403
    assert platform.admin.get(PREFIX + "/session").json()["role"] == "admin"
    response = platform.admin.post(PREFIX + "/logout", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403


def test_several_configured_origins_are_each_accepted(platform, monkeypatch):
    # A local admin address and the HTTPS tunnel candidates use, at the same time.
    monkeypatch.setenv("CODZO_PUBLIC_ORIGIN", "http://127.0.0.1:8078, 'https://assess.example.ngrok-free.dev/'")
    for origin in ("http://127.0.0.1:8078", "https://assess.example.ngrok-free.dev"):
        response = platform.admin.post(PREFIX + "/admin/aptitude/import/preview", content=b"[]", headers={"Origin": origin})
        assert response.status_code != 403, origin
    response = platform.admin.post(PREFIX + "/logout", headers={"Origin": "https://attacker.example"})
    assert response.status_code == 403
    response = platform.admin.post(PREFIX + "/logout", headers={"Referer": "https://attacker.example/page"})
    assert response.status_code == 403
    assert platform.admin.get(PREFIX + "/session").json()["role"] == "admin"


def test_publication_checks_fairness_and_locks_live_content(platform):
    sets = [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]},
            {"name": "Set B", "problems": [{"problem_id": "valid-parentheses", "points": 50}]}]
    value = assessment(platform, sets=sets, publish=False)
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish").status_code == 422
    body = {"title": value["title"], "duration_minutes": 90, "sets": sets, "revision": value["revision"] + 1}
    assert platform.admin.put(PREFIX + f"/admin/assessments/{value['id']}", json=body).status_code == 409
    sets[1]["problems"][0]["points"] = 100
    body["revision"] = value["revision"]
    assert platform.admin.put(PREFIX + f"/admin/assessments/{value['id']}", json=body).status_code == 200
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish").status_code == 200
    assert platform.admin.put(PREFIX + f"/admin/assessments/{value['id']}", json=body).status_code == 409


def test_resume_requires_original_pin_and_preserves_assignment_and_deadline(platform):
    value = assessment(platform)
    candidate, first, body = join(platform, value, roll=" 23cse001 ")
    candidate.post(PREFIX + "/logout")
    takeover = candidate.post(PREFIX + "/candidate/join", json={**body, "roll_number": "23CSE001", "pin": "wrong-private-pin"})
    assert takeover.status_code == 401
    assert candidate.get(PREFIX + "/candidate/attempt").status_code == 401
    response = candidate.post(PREFIX + "/candidate/join", json={**body, "name": "Replacement Name"})
    assert response.status_code == 200
    resumed = response.json()
    assert (resumed["id"], resumed["set"], resumed["deadline"]) == (first["id"], first["set"], first["deadline"])
    assert resumed["candidate"]["name"] == first["candidate"]["name"]
    with platform.db.sessions() as db:
        assert len(db.scalars(select(Candidate)).all()) == 1


def test_random_allocation_is_balanced_and_session_isolation_holds(platform):
    value = assessment(platform, sets=[{"name": name, "problems": [{"problem_id": "two-sum", "points": 100}]}
                                      for name in ("Set A", "Set B", "Set C")])
    assignments = [join(platform, value, roll=f"ROLL{i:03}")[1]["set"]["name"] for i in range(9)]
    assert {name: assignments.count(name) for name in assignments} == {"Set A": 3, "Set B": 3, "Set C": 3}
    candidate, _, _ = join(platform, value, roll="ROLL010")
    assert candidate.get(PREFIX + "/admin/candidates").status_code == 401
    assert platform.admin.get(PREFIX + "/candidate/attempt").status_code == 401


def test_unassigned_questions_and_other_candidates_jobs_are_inaccessible(platform):
    value = assessment(platform)
    first, _, _ = join(platform, value)
    second, _, _ = join(platform, value, roll="23CSE002")
    queued = submit(first)
    assert queued.status_code == 202
    assert second.get(PREFIX + f"/candidate/submissions/{queued.json()['id']}").status_code == 404
    assert first.get(PREFIX + "/candidate/problems/valid-parentheses").status_code == 404
    assert submit(first, "request-unassigned", problem_id="valid-parentheses").status_code == 404
    assert first.put(PREFIX + "/candidate/problems/valid-parentheses/draft", json={"language": "python", "code": "x"}).status_code == 404
    for path in ("/api/problems", "/api/problems/two-sum"):
        assert second.get(path).status_code in (401, 403, 404)
    assert second.post("/api/submissions", json={"problem_id": "two-sum", "language": "python", "code": "x"}).status_code in (401, 403, 404)


def test_draft_preserves_source_and_detects_stale_tabs(platform):
    candidate, _, _ = join(platform, assessment(platform))
    path = PREFIX + "/candidate/problems/two-sum/draft"
    source = "\n# preserve source exactly\ndef two_sum(nums, target):\n    return [0, 1]\n\n"
    response = candidate.put(path, json={"language": "python", "code": source, "revision": 0})
    assert response.status_code == 200, response.text
    assert response.json()["code"] == source
    assert candidate.put(path, json={"language": "python", "code": "old tab", "revision": 0}).status_code == 409
    assert candidate.get(path + "?language=python").json()["code"] == source
    assert candidate.get(path + "?language=cpp").json()["code"] is None
    assert candidate.get(PREFIX + "/candidate/attempt").json()["drafts"][0]["code"] == source


def test_submission_idempotency_and_admission_limit(platform):
    candidate, _, _ = join(platform, assessment(platform))
    first = submit(candidate)
    assert first.status_code == 202
    assert first.json()["status"] == "queued"
    retry = submit(candidate)
    assert retry.status_code == 202 and retry.json()["id"] == first.json()["id"]
    assert submit(candidate, code="different code").status_code == 409
    assert submit(candidate, "request-0002", mode="run").status_code == 202
    assert submit(candidate, "request-0003").status_code == 429
    with platform.db.sessions() as db:
        assert len(db.scalars(select(Submission)).all()) == 2


def test_deadline_is_server_authoritative_and_expired_attempt_remains_readable(platform):
    candidate, attempt, _ = join(platform, assessment(platform))
    with platform.db.sessions.begin() as db:
        db.get(Candidate, attempt["id"]).deadline = time.time() - 1
    assert candidate.get(PREFIX + "/candidate/attempt").json()["status"] == "expired"
    assert submit(candidate).status_code == 409
    assert candidate.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": "python", "code": "x"}).status_code == 409
    finished = candidate.post(PREFIX + "/candidate/finalize")
    assert finished.status_code == 200 and finished.json()["status"] == "expired"


def test_finalize_is_idempotent_retains_accepted_queue_work_and_allows_safe_retry(platform):
    candidate, attempt, _ = join(platform, assessment(platform))
    queued = submit(candidate).json()
    first = candidate.post(PREFIX + "/candidate/finalize")
    second = candidate.post(PREFIX + "/candidate/finalize")
    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == second.json()["status"] == "completed"
    assert submit(candidate).json()["id"] == queued["id"]
    assert submit(candidate, "request-after-close").status_code == 409
    with platform.db.sessions() as db:
        assert db.get(Submission, queued["id"]).status == "queued"
        assert db.get(Candidate, attempt["id"]).finalized_at is not None


def test_scoring_uses_best_submit_only_and_pending_reports_include_source(platform):
    value = assessment(platform, sets=[{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 70},
                                                                                   {"problem_id": "valid-parentheses", "points": 30}]}])
    candidate, attempt, _ = join(platform, value)
    with platform.db.sessions.begin() as db:
        for index, (mode, status, score, verdict) in enumerate([
            ("run", "completed", 100, "ACCEPTED"),
            ("submit", "completed", 50, "WRONG_ANSWER"),
            ("submit", "completed", 25, "WRONG_ANSWER"),
            ("submit", "failed", 100, "INTERNAL_ERROR"),
            ("submit", "completed", 100, "INTERNAL_ERROR"),
            ("submit", "queued", 100, "ACCEPTED"),
        ]):
            db.add(Submission(candidate_id=attempt["id"], assessment_id=value["id"], problem_id="two-sum", language="python",
                              code=f"retained-source-{index}", mode=mode, idempotency_key=f"seed-{index}", status=status,
                              result={"score": score, "verdict": verdict} if status != "queued" else None))
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["score"] == 35 and own["max_score"] == 100
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report["candidate"]["score"] == 35
    assert report["candidate"]["percentage"] == 35
    assert all(s["code"].startswith("retained-source-") for s in report["submissions"])
    assert any(s["status"] == "queued" for s in report["submissions"])


def evaluated(platform, submission_id, score=None, status="completed"):
    with platform.db.sessions.begin() as db:
        row = db.get(Submission, submission_id)
        row.status = status
        row.result = {"score": score, "verdict": "ACCEPTED" if score == 100 else "WRONG_ANSWER"} if status == "completed" else None


def test_latest_code_submission_alone_counts_and_replaced_ones_are_removed(platform):
    candidate, attempt, _ = join(platform, assessment(platform))
    first = submit(candidate).json()
    evaluated(platform, first["id"], 100)
    run = submit(candidate, "sample-run-0001", mode="run").json()
    second = submit(candidate, "request-0002", code="def two_sum(nums, target):\n    return [1, 0]\n").json()
    assert candidate.get(PREFIX + f"/candidate/submissions/{first['id']}").status_code == 404
    pending = candidate.get(PREFIX + "/candidate/attempt").json()
    # The latest submission is still evaluating; the earlier 100% no longer counts.
    assert pending["score"] == 0 and pending["code_pending"] == 1 and pending["score_provisional"]
    evaluated(platform, second["id"], 40)
    latest_run = submit(candidate, "sample-run-0002", mode="run").json()
    with platform.db.sessions() as db:
        kept = {(row.mode, row.id) for row in db.scalars(select(Submission).where(Submission.candidate_id == attempt["id"]))}
    assert kept == {("submit", second["id"]), ("run", latest_run["id"])} and run["id"] != latest_run["id"]
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 40
    data = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert data["candidate"]["score"] == 40
    [solution] = data["solutions"]
    assert solution["state"] == "scored" and solution["earned"] == 40 and solution["points"] == 100
    assert solution["submission"]["id"] == second["id"] and solution["submission"]["code"].endswith("return [1, 0]\n")


def test_failed_code_evaluations_can_be_run_again_one_by_one_or_together(platform):
    value = assessment(platform)
    candidate, attempt, _ = join(platform, value)
    job = submit(candidate).json()
    evaluated(platform, job["id"], status="failed")
    data = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert data["candidate"]["code_failed"] == 1 and data["solutions"][0]["state"] == "failed"
    queue = platform.admin.get(PREFIX + f"/admin/code/queue?assessment_id={value['id']}").json()
    assert queue["failed"] == 1 and queue["failures"][0]["id"] == job["id"] and queue["failures"][0]["name"] == "Aditi Sharma"
    rerun = platform.admin.post(PREFIX + f"/admin/submissions/{job['id']}/retry")
    assert rerun.status_code == 200 and rerun.json()["status"] == "queued" and rerun.json()["result"] is None
    assert platform.admin.post(PREFIX + f"/admin/submissions/{job['id']}/retry").status_code == 409  # not failed now
    # After a sandbox outage every failed evaluation of the round is requeued at once.
    evaluated(platform, job["id"], status="failed")
    other, _, _ = join(platform, value, roll="23CSE002")
    other_job = submit(other).json()
    evaluated(platform, other_job["id"], status="failed")
    sample = submit(other, "sample-run-0001", mode="run").json()
    evaluated(platform, sample["id"], status="failed")
    assert platform.admin.post(PREFIX + f"/admin/submissions/{sample['id']}/retry").status_code == 422  # runs never count
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/code/retry-failed").json() == {"requeued": 2}
    with platform.db.sessions() as db:
        assert {db.get(Submission, key).status for key in (job["id"], other_job["id"])} == {"queued"}
    assert candidate.get(PREFIX + "/admin/code/queue").status_code == 401


def test_candidate_problem_never_contains_hidden_cases_or_reference_solutions(platform):
    candidate, _, _ = join(platform, assessment(platform))
    response = candidate.get(PREFIX + "/candidate/problems/two-sum")
    assert response.status_code == 200
    detail = response.json()
    assert detail["examples"] and detail["starter_code"]
    assert "hidden_tests" in detail and isinstance(detail["hidden_tests"], int)
    assert not {"hidden", "reference_solutions", "snapshots", "solutions"}.intersection(detail)


def test_csv_sanitizes_formulas_and_integrity_events_remain_review_signals(platform):
    value = assessment(platform)
    candidate, attempt, _ = join(platform, value, name="=HYPERLINK(1)", course="@danger")
    response = candidate.post(PREFIX + "/candidate/events", json={"kind": "visibility_hidden", "detail": "Tab changed"})
    assert response.status_code == 201
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report["candidate"]["integrity_events"] == 1
    assert report["candidate"]["score"] == 0
    assert report["events"][0]["kind"] == "visibility_hidden"
    exported = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}")
    assert exported.status_code == 200
    row = next(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
    assert row["name"].startswith("'=") and row["course"].startswith("'@")


def test_logout_revokes_session_on_server(platform):
    stolen_cookie = platform.admin.cookies[COOKIE]
    assert platform.admin.post(PREFIX + "/logout").status_code == 200
    replay = TestClient(platform.app)
    replay.cookies.set(COOKIE, stolen_cookie)
    assert replay.get(PREFIX + "/admin/overview").status_code == 401


def test_closed_assessment_blocks_new_enrollment_and_new_code(platform):
    value = assessment(platform)
    candidate, _, body = join(platform, value)
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/close").status_code == 200
    assert submit(candidate).status_code == 409
    new = TestClient(platform.app)
    assert new.post(PREFIX + "/candidate/join", json={**body, "roll_number": "NEW-CANDIDATE"}).status_code == 409
    resumed = new.post(PREFIX + "/candidate/join", json=body)
    assert resumed.status_code == 200 and resumed.json()["status"] == "closed"


def fake_judge_result():
    """Deliberately return hidden data: the platform must redact it again."""
    return SubmissionResult(problem_id="two-sum", language="python", mode="submit", verdict=Verdict.ACCEPTED,
                            passed=2, total=2, score=100, time_limit_ms=4200, memory_limit_mb=256, judge_time_ms=3,
                            tests=[JudgeTestResult(index=0, name="Example 1", hidden=False, verdict=Verdict.ACCEPTED,
                                                   input="public input", expected="public expected", actual="public output"),
                                   JudgeTestResult(index=1, name="secret-boundary-case", hidden=True, verdict=Verdict.ACCEPTED,
                                                   input="secret input", expected="secret expected", actual="secret output",
                                                   stdout="secret stdout", stderr="secret stderr", message="secret diagnostic")])


def test_worker_completes_durable_job_after_finalize_and_redacts_hidden_data(platform, monkeypatch):
    class JudgeDouble:
        async def judge(self, problem, language, code, **kwargs):
            assert kwargs["reveal_hidden"] is False
            assert problem.id == "two-sum" and language == "python"
            return fake_judge_result()

    monkeypatch.setattr(platform.app.state, "judge", JudgeDouble())
    candidate, _, _ = join(platform, assessment(platform))
    job = submit(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    row = workers.claim()
    assert row and row.id == job["id"] and row.status == "running"
    assert workers.claim() is None
    asyncio.run(workers.evaluate(row))
    completed = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
    assert completed["status"] == "completed"
    hidden = completed["result"]["tests"][1]
    assert all(hidden[field] is None for field in ("input", "expected", "actual", "stdout", "stderr"))
    assert "secret" not in str(hidden)
    assert completed["result"]["tests"][0]["input"] == "public input"
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["status"] == "completed" and own["score"] == 100


def test_expired_worker_lease_is_recovered_and_stale_completion_is_ignored(platform):
    candidate, _, _ = join(platform, assessment(platform))
    job = submit(candidate).json()
    first, second = EvaluationWorkers(platform.app), EvaluationWorkers(platform.app)
    stale = first.claim()
    assert stale and second.claim() is None
    with platform.db.sessions.begin() as db:
        db.get(Submission, job["id"]).lease_until = time.time() - 1
    recovered = second.claim()
    assert recovered.id == stale.id and recovered.attempts == 2
    assert first.renew(stale.id, stale.lease_owner) is False
    first.finish(stale, result={"verdict": "ACCEPTED", "score": 100})
    with platform.db.sessions() as db:
        row = db.get(Submission, job["id"])
        assert row.status == "running" and row.lease_owner == recovered.lease_owner
    second.finish(recovered, result={"verdict": "WRONG_ANSWER", "score": 25})
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 25


def test_same_worker_reclaim_uses_a_new_lease_token(platform):
    candidate, _, _ = join(platform, assessment(platform))
    job = submit(candidate).json()
    workers = EvaluationWorkers(platform.app)
    stale = workers.claim()
    with platform.db.sessions.begin() as db:
        db.get(Submission, job["id"]).lease_until = time.time() - 1
    recovered = workers.claim()
    assert recovered.lease_owner != stale.lease_owner
    workers.finish(stale, result={"verdict": "ACCEPTED", "score": 100})
    with platform.db.sessions() as db:
        assert db.get(Submission, job["id"]).status == "running"
    workers.finish(recovered, result={"verdict": "WRONG_ANSWER", "score": 25})
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 25


def test_worker_infrastructure_failure_retries_without_awarding_marks(platform, monkeypatch):
    class UnavailableJudge:
        async def judge(self, *args, **kwargs):
            raise RuntimeError("private upstream details must stay in server logs")

    monkeypatch.setattr(platform.app.state, "judge", UnavailableJudge())
    candidate, _, _ = join(platform, assessment(platform))
    job = submit(candidate).json()
    workers = EvaluationWorkers(platform.app)
    for number in range(3):
        row = workers.claim()
        assert row is not None and row.attempts == number + 1
        asyncio.run(workers.evaluate(row))
        status = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
        assert "private upstream" not in str(status)
        assert status["status"] == ("queued" if number < 2 else "failed")
        with platform.db.sessions.begin() as db:
            db.get(Submission, job["id"]).lease_until = time.time() - 1
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 0
    assert workers.claim() is None
