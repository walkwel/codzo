"""Durable evaluation workers. Run separately with ``python -m codzo.platform.worker``.

Written answers are graded by one external model, so their lanes are paced to what
the provider accepts, across every worker process:

- adaptive concurrency: a rate-limit response halves the calls in flight, a
  timeout or server error removes one, and a run of successes adds one back, up
  to ``CODZO_WRITTEN_WORKER_CONCURRENCY``;
- a rate-limit pause is shared through the database, so every process waits for
  the provider's ``Retry-After`` instead of each one rediscovering the limit;
- an optional shared cap, ``CODZO_WRITTEN_MAX_REQUESTS_PER_MINUTE``;
- waits imposed by rate limits never consume an answer's retry budget, and every
  answer stays queued in the database until it is graded, however long that takes.

Idle lanes first look for work with a plain read, so an empty queue never takes
the database write lock (which SQLite shares with every candidate's saves).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import signal
import uuid
from types import SimpleNamespace

from sqlalchemy import and_, or_, select, text, update

from ..config import Settings
from ..judge import Judge
from ..problems import ProblemStore
from ..sandbox import GoJudge
from .database import (Assessment, Candidate, Database, MaintenanceTask, ResponseChoice, Submission, Throttle, maintenance_state,
                       now)
from .router import activate_written, candidate_context, counted_ids, ensure_problem, get_snapshot_problem, release_written_early, written_configured
from .written_grading import WrittenGrader, WrittenGradingError, WrittenGradingUnavailable

logger = logging.getLogger(__name__)

# Shared state of the written-grading provider: ``next_run_at`` is the end of a rate
# limit pause every process honours; ``last_result`` holds the latest pace report.
PROVIDER_STATE = "written_provider"
# A candidate whose waiting answers could not be promoted is not re-locked for this long.
PROMOTE_REST_SECONDS = 15.0
PACE_REPORT_SECONDS = 20.0


def _int_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


def written_grade_delay() -> float | None:
    """Seconds a selected written answer waits before grading starts during the test.

    Grading during the test spreads 300-500 candidates' provider calls over the
    round so results are ready when it ends. ``off`` restores grade-after-finish.
    """
    value = os.getenv("CODZO_WRITTEN_GRADE_DELAY_SECONDS", "90").strip().lower()
    if value in {"off", "never", "false", "-1"}:
        return None
    try:
        return float(min(3600, max(0, int(value))))
    except ValueError:
        return 90.0


def written_requests_per_minute() -> int:
    """Optional cap on provider requests per minute, shared by every worker (0: none)."""
    return _int_setting("CODZO_WRITTEN_MAX_REQUESTS_PER_MINUTE", 0, 0, 100_000)


def eligible(timestamp: float):
    """Jobs a worker may claim: queued and past any retry wait, or running on an expired lease."""
    return or_(and_(Submission.status == "queued", or_(Submission.lease_until.is_(None), Submission.lease_until <= timestamp)),
               and_(Submission.status == "running", Submission.lease_until < timestamp))


class EvaluationWorkers:
    def __init__(self, app):
        self.app = app
        self.database = app.state.platform
        self.owner = uuid.uuid4().hex
        self.lease_seconds = _int_setting("CODZO_JOB_LEASE_SECONDS", 90, 15, 600)
        self.concurrency = _int_setting("CODZO_WORKER_CONCURRENCY", 4, 1, 16)
        # Written grading is network-bound, so many concurrent requests are cheap;
        # the provider's rate limits (handled below) are the real ceiling.
        self.written_concurrency = _int_setting("CODZO_WRITTEN_WORKER_CONCURRENCY", 8, 1, 64)
        self.written_max_attempts = _int_setting("CODZO_WRITTEN_MAX_ATTEMPTS", 5, 1, 12)
        self.timeout = _int_setting("CODZO_JOB_TIMEOUT_SECONDS", 900, 30, 3600)
        self.provider_cooldown_until = 0.0
        # Adaptive pacing of provider calls (additive increase, multiplicative decrease).
        self.written_allowed = self.written_concurrency
        self.written_active = 0
        self.written_streak = 0
        self.written_lowest = self.written_concurrency
        self._promote_rest: dict[str, float] = {}
        self._pace_reported = 0.0
        self.tasks = []
        self.stopping = False

    def start(self):
        self.tasks = [asyncio.create_task(self.loop(index, "code"), name=f"evaluation-worker-{index}") for index in range(self.concurrency)]
        self.tasks.extend(asyncio.create_task(self.loop(index, "written"), name=f"written-worker-{index}") for index in range(self.written_concurrency))
        self.tasks.append(asyncio.create_task(self.promoter(), name="written-promoter"))
        self.tasks.append(asyncio.create_task(self.supervise(), name="attempt-supervisor"))
        self.tasks.append(asyncio.create_task(self.mail(), name="mail-sender"))

    async def stop(self):
        self.stopping = True
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    # ---------------------------------------------------------------- pacing

    def written_succeeded(self):
        self.written_streak += 1
        if self.written_allowed < self.written_concurrency and self.written_streak >= self.written_allowed:
            self.written_allowed += 1
            self.written_streak = 0

    def written_throttled(self):
        """The provider said "too many requests": halve the calls in flight."""
        self.written_allowed = max(1, self.written_allowed // 2)
        self.written_streak = 0
        self.written_lowest = min(self.written_lowest, self.written_allowed)

    def written_strained(self):
        """A timeout or server error: one call fewer in flight."""
        self.written_allowed = max(1, self.written_allowed - 1)
        self.written_streak = 0
        self.written_lowest = min(self.written_lowest, self.written_allowed)

    def pause_provider(self, until: float, reason: str):
        """Every worker process waits until ``until`` before calling the provider again."""
        self.provider_cooldown_until = max(self.provider_cooldown_until, until)
        with self.database.sessions.begin() as db:
            if self.database.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            state = maintenance_state(db, PROVIDER_STATE)
            state.next_run_at = max(state.next_run_at or 0.0, until)
            totals = dict(state.totals or {})
            totals["rate_limited"] = int(totals.get("rate_limited", 0)) + 1
            state.totals = totals
            state.last_result = {**(state.last_result or {}), "reason": (reason or "")[:300], "paused_at": now()}
            state.updated_at = now()

    def report_pace(self):
        """Publish this process's pacing for the administrator's grading panel."""
        with self.database.sessions.begin() as db:
            if self.database.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            state = maintenance_state(db, PROVIDER_STATE)
            state.last_result = {**(state.last_result or {}), "pace": {
                "allowed": self.written_allowed, "max": self.written_concurrency, "in_flight": self.written_active,
                "updated_at": now()}}
            state.updated_at = now()

    def _request_slot(self, db, timestamp: float, cap: int) -> bool:
        """Take one of this minute's provider requests (shared by every process)."""
        from sqlalchemy.dialects.postgresql import insert as postgres_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        insert = sqlite_insert if self.database.is_sqlite else postgres_insert
        window = int(timestamp // 60)
        db.execute(insert(Throttle).values(key="written_provider_rpm", window=window, count=0).on_conflict_do_nothing(index_elements=["key"]))
        slot = db.scalar(select(Throttle).where(Throttle.key == "written_provider_rpm").with_for_update())
        if slot.window != window:
            slot.window, slot.count = window, 0
        if slot.count >= cap:
            return False
        slot.count += 1
        return True

    # ---------------------------------------------------------------- written answers

    def grading_may_resume(self) -> bool:
        """Whether answers blocked on configuration could move on now."""
        grader = getattr(self.app.state, "written_grader", None)
        if grader is None:
            return False
        from .written_grading import _key
        return bool(_key()) or bool(grader.configured())

    def promote_written(self):
        # Read identifiers first, then lock Assessment and Candidate in the same
        # order as saves/extensions. A deadline race therefore has one winner.
        timestamp = now()
        delay = written_grade_delay()
        finished = or_(Candidate.finalized_at.is_not(None), Candidate.deadline <= timestamp, Assessment.status != "published")
        # Answers blocked on configuration are only worth a look once grading could run.
        # "superseded": counted written approaches an older worker discarded during a deploy (see activate_written).
        waiting = Submission.status.in_(["awaiting_finish", "blocked_config", "superseded"] if self.grading_may_resume() else ["awaiting_finish", "superseded"])
        ready = finished if delay is None else or_(finished, and_(Submission.status == "awaiting_finish", Submission.created_at <= timestamp - delay))
        self._promote_rest = {cid: until for cid, until in self._promote_rest.items() if until > timestamp}
        query = (select(Submission.candidate_id).join(Candidate, Candidate.id == Submission.candidate_id)
                 .join(Assessment, Assessment.id == Candidate.assessment_id)
                 .where(Submission.kind == "written", waiting, ready))
        if self._promote_rest:
            query = query.where(Submission.candidate_id.not_in(list(self._promote_rest)))
        with self.database.sessions() as db:
            ids = db.scalars(query.distinct().limit(50)).all()
        for candidate_id in ids:
            with self.database.sessions.begin() as db:
                c, a = candidate_context(db, candidate_id, lock=True)
                configured = written_configured(self.app, a.written_policy)
                activate_written(db, c, a, configured)
                if delay is not None:
                    release_written_early(db, c, a, configured, timestamp - delay)
                # `dirty` is optimistic (a no-op assignment counts); is_modified compares values.
                if not db.new and not any(db.is_modified(item) for item in db.dirty):
                    # Nothing could move (a resuming attempt, grading not set up): rest it.
                    self._promote_rest[candidate_id] = timestamp + PROMOTE_REST_SECONDS

    # ---------------------------------------------------------------- claiming

    def work_waiting(self, kind, timestamp: float) -> bool:
        """A plain read (no lock): is anything claimable at all?"""
        query = select(Submission.id).where(eligible(timestamp))
        if kind:
            query = query.where(Submission.kind == kind)
        with self.database.sessions() as db:
            return db.scalar(query.limit(1)) is not None

    def claim(self, kind=None, promote=True):
        timestamp = now()
        if kind != "code":
            if timestamp < self.provider_cooldown_until:
                return None
            # Polling lanes rely on the single promoter task instead of each
            # running the same sweep; direct callers still promote first.
            if promote:
                self.promote_written()
        if not self.work_waiting(kind, timestamp):
            return None
        with self.database.sessions.begin() as db:
            if self.database.is_sqlite:
                db.execute(text("BEGIN IMMEDIATE"))
            q = select(Submission).where(eligible(timestamp)).order_by(Submission.created_at).limit(1)
            if kind:
                q = q.where(Submission.kind == kind)
            if not self.database.is_sqlite:
                q = q.with_for_update(skip_locked=True)
            row = db.scalar(q)
            if row is None:
                return None
            limit = self.written_max_attempts if row.kind == "written" else 3
            if row.attempts >= limit:
                row.status, row.error, row.completed_at = "failed", "Evaluation could not complete after worker recovery. Contact the assessment administrator.", timestamp
                row.diagnostic = (row.diagnostic or "") + f" Gave up after {row.attempts} attempts (lease expired or worker stopped)."
                row.lease_owner, row.lease_until = None, None
                return None
            if row.kind == "written":
                # Respect a rate-limit pause recorded by any worker process.
                provider = db.get(MaintenanceTask, PROVIDER_STATE)
                if provider and provider.next_run_at and provider.next_run_at > timestamp:
                    self.provider_cooldown_until = max(self.provider_cooldown_until, provider.next_run_at)
                    return None
                cap = written_requests_per_minute()
                if cap and not self._request_slot(db, timestamp, cap):
                    return None
            # Each claim gets a unique fencing token, including reclaimed jobs in
            # another coroutine of this same worker process.
            row.status, row.lease_owner, row.lease_until = "running", uuid.uuid4().hex, timestamp + self.lease_seconds
            row.attempts += 1
            return row

    def renew(self, submission_id, lease_owner):
        with self.database.sessions.begin() as db:
            result = db.execute(update(Submission).where(Submission.id == submission_id, Submission.lease_owner == lease_owner, Submission.status == "running").values(lease_until=now() + self.lease_seconds))
            return result.rowcount == 1

    async def heartbeat(self, submission_id, lease_owner):
        while True:
            await asyncio.sleep(self.lease_seconds / 3)
            try:
                if not await asyncio.to_thread(self.renew, submission_id, lease_owner):
                    return
            except Exception:
                logger.exception("Could not renew evaluation lease %s", submission_id)

    def backoff(self, row, retry_after=None):
        if row.kind != "written":
            return 10 * row.attempts
        if retry_after:
            return min(600.0, retry_after + random.uniform(0.5, 3.0))
        # Exponential with jitter (15s, 30s, 60s, ... capped at 5 minutes) so a
        # burst of failures does not retry in lockstep against the provider.
        return min(300.0, 15.0 * 2 ** max(0, row.attempts - 1)) * random.uniform(0.8, 1.25)

    def finish(self, row, result=None, error=None, *, diagnostic=None, retry_after=None, rate_limited=False):
        with self.database.sessions.begin() as db:
            if row.kind == "written":
                c, a = candidate_context(db, row.candidate_id, lock=True)
                choice = db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == c.id, ResponseChoice.problem_id == row.problem_id))
                if not choice or counted_ids(choice)["written"] != row.id:
                    # Never persist a grade for a response that is no longer the
                    # candidate's latest written approach, even after a stale lease.
                    # (Grades may complete during the attempt; candidates cannot see them.)
                    db.execute(update(Submission).where(Submission.id == row.id, Submission.lease_owner == row.lease_owner,
                                                       Submission.status == "running").values(status="superseded", lease_owner=None, lease_until=None, completed_at=now()))
                    return
            values = {"lease_owner": None}
            if error:
                # Waits imposed by provider rate limits do not spend the retry budget.
                attempts = max(0, row.attempts - 1) if rate_limited else row.attempts
                limit = self.written_max_attempts if row.kind == "written" else 3
                values.update(error=error, diagnostic=(diagnostic or error)[:1000], attempts=attempts)
                if attempts < limit:
                    values.update(status="queued", lease_until=now() + self.backoff(row, retry_after))
                else:
                    values.update(status="failed", completed_at=now(), lease_until=None)
            else:
                values.update(status="completed", result=result, error=None, diagnostic=None, completed_at=now(), lease_until=None)
            # Atomic comparison and write prevents a late result from overwriting a
            # newer lease, even when that lease was claimed by this same process.
            db.execute(update(Submission).where(Submission.id == row.id, Submission.lease_owner == row.lease_owner,
                                               Submission.status == "running", Submission.attempts == row.attempts).values(**values))

    def load_problem(self, row):
        with self.database.sessions() as db:
            assessment = db.get(Assessment, row.assessment_id)
            if not assessment:
                raise ValueError("Assessment snapshot is missing")
            return get_snapshot_problem(SimpleNamespace(app=self.app), assessment, row.problem_id)

    def load_written_context(self, row):
        with self.database.sessions() as db:
            assessment = db.get(Assessment, row.assessment_id)
            candidate = db.get(Candidate, row.candidate_id)
            if not assessment or not candidate:
                raise ValueError("Written assessment context is missing")
            entry = ensure_problem(assessment, candidate, row.problem_id)
            return get_snapshot_problem(SimpleNamespace(app=self.app), assessment, row.problem_id), entry.get("written_guidance", ""), assessment.written_policy

    def fail_written(self, row, error, *, blocked=False, retryable=True, diagnostic=None, retry_after=None, rate_limited=False):
        if retryable and not blocked:
            return self.finish(row, error=error, diagnostic=diagnostic, retry_after=retry_after, rate_limited=rate_limited)
        with self.database.sessions.begin() as db:
            db.execute(update(Submission).where(Submission.id == row.id, Submission.lease_owner == row.lease_owner,
                                               Submission.status == "running", Submission.attempts == row.attempts)
                       .values(status="blocked_config" if blocked else "failed", error=error, completed_at=None if blocked else now(),
                               diagnostic=(diagnostic or error)[:1000],
                               lease_owner=None, lease_until=None, attempts=max(0, row.attempts - 1) if blocked else row.attempts))

    async def evaluate(self, row):
        heartbeat = asyncio.create_task(self.heartbeat(row.id, row.lease_owner))
        policy = None
        try:
            if row.kind == "written":
                problem, guidance, policy = await asyncio.to_thread(self.load_written_context, row)
                if not written_configured(self.app, policy):
                    await asyncio.to_thread(self.fail_written, row, "Written grading is waiting for administrator configuration. Your response is saved.", blocked=True)
                    return
                result = await asyncio.wait_for(self.app.state.written_grader.grade(problem, row.code, guidance=guidance, policy=policy), timeout=self.timeout)
                self.written_succeeded()
                await asyncio.to_thread(self.finish, row, result=result)
                return
            problem = await asyncio.to_thread(self.load_problem, row)
            result = await asyncio.wait_for(self.app.state.judge.judge(problem, row.language, row.code, mode=row.mode, stop_on_failure=False, reveal_hidden=False), timeout=self.timeout)
            data = result.model_dump(mode="json")
            # Defense in depth: redact every test marked hidden even if a replacement
            # judge implementation accidentally ignores reveal_hidden=False.
            for test in data.get("tests", []):
                if test.get("hidden"):
                    for key in ("input", "expected", "actual", "stdout", "stderr"):
                        test[key] = None
                    test["name"] = f"Hidden test {test.get('index', '')}"
                    if test.get("message"):
                        test["message"] = "Hidden test evaluation details are private"
            if data.get("verdict") == "INTERNAL_ERROR":
                await asyncio.to_thread(self.finish, row, error="The execution service could not evaluate this code. It will retry automatically.")
            else:
                await asyncio.to_thread(self.finish, row, result=data)
        except asyncio.CancelledError:
            # Retain the lease. Another worker safely recovers the durable job after expiry.
            raise
        except WrittenGradingUnavailable as exc:
            # An absent key can recover automatically once configured. A rejected
            # credential, exhausted quota or unsupported frozen policy needs an
            # explicit admin retry; continuously requeuing it would hammer the provider.
            logger.warning("Written evaluation needs administrator action for %s: %s", row.id, exc.diagnostic)
            blocked = not written_configured(self.app, policy)
            await asyncio.to_thread(self.fail_written, row, "Written grading needs administrator configuration or permission review. Your response is saved.",
                                    blocked=blocked, retryable=False, diagnostic=exc.diagnostic)
        except WrittenGradingError as exc:
            logger.warning("Written evaluation failed for %s: %s", row.id, exc.diagnostic)
            if exc.rate_limited:
                # Fewer calls in flight, and every lane of every process pauses
                # instead of each one rediscovering the limit.
                self.written_throttled()
                try:
                    await asyncio.to_thread(self.pause_provider, now() + (exc.retry_after or 20), exc.diagnostic)
                except Exception:
                    logger.exception("Could not record the provider's rate-limit pause")
                    self.provider_cooldown_until = max(self.provider_cooldown_until, now() + (exc.retry_after or 20))
            elif exc.retryable:
                self.written_strained()
            await asyncio.to_thread(self.fail_written, row, "Written grading could not complete. The response is saved for retry or administrator review.",
                                    retryable=exc.retryable, diagnostic=exc.diagnostic, retry_after=exc.retry_after, rate_limited=exc.rate_limited)
        except Exception as exc:
            logger.exception("Evaluation failed for submission %s", row.id)
            if row.kind == "written":
                self.written_strained()  # a timeout or an unexpected failure: ease off
            error = "Written grading is temporarily unavailable. Your response is saved and will retry automatically." if row.kind == "written" else "The execution service is temporarily unavailable. Your submitted code is saved and will retry automatically."
            await asyncio.to_thread(self.finish, row, error=error, diagnostic=f"Worker error {type(exc).__name__}: {str(exc)[:300]}")
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

    async def promoter(self):
        """Release finished (or debounced in-test) written answers to the grading queue."""
        while not self.stopping:
            try:
                await asyncio.to_thread(self.promote_written)
                if now() - self._pace_reported > PACE_REPORT_SECONDS:
                    self._pace_reported = now()
                    await asyncio.to_thread(self.report_pace)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Could not promote written answers for grading")
            await asyncio.sleep(1)

    async def supervise(self):
        """Server-side enforcement that must not depend on the candidate's browser:
        expired secure-window grace periods, lost connections and round deadlines."""
        from .attempts import supervise_attempts
        while not self.stopping:
            try:
                await asyncio.to_thread(supervise_attempts, self.app)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Attempt supervisor could not complete a sweep")
            await asyncio.sleep(3)

    async def mail(self):
        """Invitation emails from the outbox (mail.MailSender: pace, retries, pause and halt)."""
        from .mail import MailSender
        sender = MailSender(self.database)
        while not self.stopping:
            try:
                handled = await asyncio.to_thread(sender.run_once)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Email sender could not complete a run")
                handled = 0
            await asyncio.sleep(0.2 if handled else 2.0)

    async def loop(self, index, kind=None):
        idle = 0.5
        while not self.stopping:
            try:
                row = None
                if kind == "written":
                    # At most `written_allowed` provider calls in flight in this process.
                    if self.written_active >= self.written_allowed or now() < self.provider_cooldown_until:
                        await asyncio.sleep(1.0)
                        continue
                    self.written_active += 1
                    try:
                        row = await asyncio.to_thread(self.claim, kind, False)
                        if row:
                            await self.evaluate(row)
                    finally:
                        self.written_active -= 1
                else:
                    row = await asyncio.to_thread(self.claim, kind, False)
                    if row:
                        await self.evaluate(row)
                if row:
                    idle = 0.5
                else:
                    await asyncio.sleep(idle)
                    if kind == "written":
                        # Written grading is not latency-sensitive: idle lanes poll less often.
                        idle = min(3.0, idle * 1.5)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Evaluation worker %s could not poll the database", index)
                await asyncio.sleep(2)


async def run():
    settings = Settings.from_env()
    database = Database()
    await asyncio.to_thread(database.initialize)
    sandbox = GoJudge(settings.sandbox_url, settings.sandbox_token)
    app = SimpleNamespace(state=SimpleNamespace(platform=database, store=ProblemStore(settings.problems_dir),
                                               judge=Judge(sandbox, settings), written_grader=WrittenGrader(), snapshot_cache={}))
    workers = EvaluationWorkers(app)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows development console
            pass
    workers.start()
    try:
        await stop.wait()
    finally:
        await workers.stop()
        await sandbox.close()
        database.close()


def main():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
