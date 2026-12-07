"""Written grading under a burst: one provider, many candidates finishing together."""
from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import func, select

from codzo.platform import worker as worker_module
from codzo.platform.database import MaintenanceTask, Submission, Throttle
from codzo.platform.worker import PROVIDER_STATE, EvaluationWorkers
from codzo.platform.written_grading import WrittenGradingError
from test_platform import PREFIX, assessment, join, platform  # noqa: F401  (fixture)

RESULT = {"kind": "written", "verdict": "WRITTEN_EVALUATED", "score": 62, "rubric_version": "walkwel-written-v1",
          "model": "frozen-test-model", "criteria": [], "summary": "Graded", "flags": [], "review_required": True}


class SharedProvider:
    """One model for everyone: tracks calls in flight and refuses some with HTTP 429."""
    model = "frozen-test-model"

    def __init__(self, refuse=lambda call: False, available=True):
        self.refuse, self.available = refuse, available
        self.calls = self.in_flight = self.max_in_flight = self.refused = 0

    def configured(self, policy=None):
        return self.available

    async def grade(self, problem, response, guidance="", policy=None):
        self.calls += 1
        call = self.calls
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0.02)
            if self.refuse(call):
                self.refused += 1
                raise WrittenGradingError("The written grading service is busy.", retryable=True, rate_limited=True, retry_after=0.05,
                                          diagnostic="OpenAI HTTP 429 (rate_limit_exceeded): Rate limit reached for requests")
            return dict(RESULT)
        finally:
            self.in_flight -= 1


@pytest.fixture
def provider(platform, monkeypatch):
    shared = SharedProvider()
    monkeypatch.setattr(platform.app.state, "written_grader", shared)
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", shared.model)
    monkeypatch.setenv("CODZO_WRITTEN_GRADE_DELAY_SECONDS", "off")
    return shared


def finished_answers(platform, count, *, finish=True):
    value = assessment(platform, allow_written=True)
    candidates = []
    for index in range(count):
        client, attempt, _ = join(platform, value, roll=f"BURST{index:04}")
        response = client.post(PREFIX + "/candidate/written-submissions", json={
            "problem_id": "two-sum", "idempotency_key": f"burst-request-{index:04}",
            "text": "Use a hash map from value to index. For each number check target - number first. O(n) time, O(n) space."})
        assert response.status_code == 202, response.text
        if finish:
            assert client.post(PREFIX + "/candidate/finalize").status_code == 200
        candidates.append((client, attempt))
    return value, candidates


def written_statuses(platform):
    with platform.db.sessions() as db:
        return dict(db.execute(select(Submission.status, func.count()).where(Submission.kind == "written").group_by(Submission.status)).all())


async def drain(workers, platform, total, deadline=120.0):
    """The real lanes and promoter, as a worker process runs them, until everything is graded."""
    tasks = [asyncio.create_task(workers.loop(index, "written")) for index in range(workers.written_concurrency)]
    tasks.append(asyncio.create_task(workers.promoter()))
    started = time.monotonic()
    try:
        while time.monotonic() - started < deadline:
            await asyncio.sleep(0.25)
            if (await asyncio.to_thread(written_statuses, platform)).get("completed", 0) == total:
                return time.monotonic() - started
        raise AssertionError(f"grading did not finish: {await asyncio.to_thread(written_statuses, platform)}")
    finally:
        workers.stopping = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def test_a_burst_of_finished_answers_drains_completely_with_bounded_calls_despite_rate_limits(platform, provider, monkeypatch):
    monkeypatch.setenv("CODZO_WRITTEN_WORKER_CONCURRENCY", "4")
    provider.refuse = lambda call: call <= 12 and call % 3 == 0  # the provider pushes back at the start
    total = 24
    value, candidates = finished_answers(platform, total)
    workers = EvaluationWorkers(platform.app)
    asyncio.run(drain(workers, platform, total))
    assert written_statuses(platform) == {"completed": total}
    assert provider.refused >= 3 and provider.max_in_flight <= 4
    assert workers.written_lowest < 4  # it slowed down when the provider pushed back
    with platform.db.sessions() as db:
        # Waits imposed by the provider never used up an answer's retries.
        assert set(db.scalars(select(Submission.attempts).where(Submission.kind == "written"))) == {1}
        state = db.get(MaintenanceTask, PROVIDER_STATE)
        assert state.totals["rate_limited"] == provider.refused
    client, attempt = candidates[0]
    assert client.get(PREFIX + "/candidate/attempt").json()["score"] == 62
    queue = platform.admin.get(PREFIX + f"/admin/written/queue?assessment_id={value['id']}").json()
    assert queue["pending"] == 0 and queue["graded_last_10_minutes"] == total and queue["graded_per_minute"] > 0
    assert queue["rate_limited_total"] == provider.refused and queue["eta_minutes"] is None


def test_adaptive_concurrency_halves_on_rate_limits_and_recovers_gradually(platform, monkeypatch):
    monkeypatch.setenv("CODZO_WRITTEN_WORKER_CONCURRENCY", "8")
    workers = EvaluationWorkers(platform.app)
    assert workers.written_allowed == 8
    workers.written_throttled()
    assert workers.written_allowed == 4
    workers.written_throttled()
    workers.written_strained()
    assert workers.written_allowed == 1
    workers.written_throttled()
    assert workers.written_allowed == 1  # never below one call
    for allowed in range(1, 8):
        for _ in range(allowed):  # one full round of successes adds one call
            workers.written_succeeded()
        assert workers.written_allowed == allowed + 1
    for _ in range(50):
        workers.written_succeeded()
    assert workers.written_allowed == 8  # never above the configured maximum


def test_a_rate_limit_pause_holds_every_worker_process(platform, provider):
    value, _ = finished_answers(platform, 1)
    first, second = EvaluationWorkers(platform.app), EvaluationWorkers(platform.app)
    first.pause_provider(time.time() + 30, "OpenAI HTTP 429 (rate_limit_exceeded)")
    assert second.claim("written") is None and second.provider_cooldown_until > time.time()
    queue = platform.admin.get(PREFIX + f"/admin/written/queue?assessment_id={value['id']}").json()
    assert queue["provider_paused_until"] > time.time() and "429" in queue["provider_note"] and queue["in_queue"] == 1
    with platform.db.sessions.begin() as db:
        db.get(MaintenanceTask, PROVIDER_STATE).next_run_at = time.time() - 1
    assert EvaluationWorkers(platform.app).claim("written") is not None  # a fresh process continues
    assert platform.admin.get(PREFIX + "/admin/written/queue").json()["provider_paused_until"] is None


def test_a_requests_per_minute_cap_is_shared_by_every_process(platform, provider, monkeypatch):
    monkeypatch.setenv("CODZO_WRITTEN_MAX_REQUESTS_PER_MINUTE", "2")
    finished_answers(platform, 3)
    first, second = EvaluationWorkers(platform.app), EvaluationWorkers(platform.app)
    assert first.claim("written") is not None and second.claim("written") is not None
    assert first.claim("written") is None and second.claim("written") is None  # this minute's two are used
    with platform.db.sessions.begin() as db:
        db.get(Throttle, "written_provider_rpm").window -= 1  # the next minute begins
    assert second.claim("written") is not None
    assert platform.admin.get(PREFIX + "/admin/written/queue").json()["max_requests_per_minute"] == 2


def test_the_promoter_does_not_relock_answers_that_cannot_move(platform, provider, monkeypatch):
    for name in ("CODZO_OPENAI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    _, blocked = finished_answers(platform, 2, finish=False)
    _, waiting = finished_answers(platform, 1, finish=False)
    provider.available = False  # grading stops being configured after publishing
    for client, _ in blocked:
        assert client.post(PREFIX + "/candidate/finalize").status_code == 200  # blocked_config
    monkeypatch.setenv("CODZO_WRITTEN_GRADE_DELAY_SECONDS", "0")  # the in-progress answer would be released now
    locks = []
    original = worker_module.candidate_context

    def counting(db, candidate_id, **kwargs):
        locks.append(candidate_id)
        return original(db, candidate_id, **kwargs)

    monkeypatch.setattr(worker_module, "candidate_context", counting)
    workers = EvaluationWorkers(platform.app)
    for _ in range(4):
        workers.promote_written()
    # Blocked answers are not even looked at; the in-progress one is checked once, then rests.
    assert locks == [waiting[0][1]["id"]]
    assert written_statuses(platform) == {"blocked_config": 2, "awaiting_finish": 1}
    provider.available = True  # grading configured: the blocked answers move on at once
    locks.clear()
    workers.promote_written()
    assert len(locks) == 2 and written_statuses(platform)["queued"] == 2
