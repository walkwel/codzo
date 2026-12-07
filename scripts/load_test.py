"""Opt-in rehearsal against an authorized Walkwel deployment; creates real data.

No synthetic judge is installed here. --submit-code queues real sandbox work.
Use a dedicated published assessment and a unique roll prefix for each rehearsal.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import secrets
import ssl
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

import httpx


class Measurements:
    def __init__(self):
        self.latencies = defaultdict(list)
        self.statuses = defaultdict(Counter)
        self.errors = []
        self.evaluations = []
        self.verdicts = Counter()
        self.peak_pending_jobs = 0
        self.pending_jobs = 0
        self.judge_timeouts = 0

    def report(self):
        stages = {}
        for stage, samples in self.latencies.items():
            values = sorted(samples)
            def percentile(percent):
                return round(values[min(len(values) - 1, max(0, math.ceil(len(values) * percent) - 1))] * 1000, 2)
            stages[stage] = {"requests": len(values), "statuses": dict(self.statuses[stage]),
                             "p50_ms": percentile(.50), "p95_ms": percentile(.95), "p99_ms": percentile(.99),
                             "max_ms": round(values[-1] * 1000, 2)}
        evaluations = sorted(self.evaluations)
        return {"http": stages, "errors": self.errors[:20],
                "judging": {"completed": len(evaluations), "verdicts": dict(self.verdicts),
                            "p95_end_to_end_seconds": round(evaluations[math.ceil(len(evaluations) * .95) - 1], 2) if evaluations else None,
                            "max_end_to_end_seconds": round(evaluations[-1], 2) if evaluations else None,
                            "peak_client_observed_pending": self.peak_pending_jobs,
                            "timed_out_waiting": self.judge_timeouts,
                            "note": "Includes queue wait; HTTP presence results alone do not measure judge throughput."}}


async def run(args):
    metrics = Measurements()
    slots = asyncio.Semaphore(args.concurrency)
    prefix = "/api/platform"
    source = args.submit_code.read_text(encoding="utf-8") if args.submit_code else None

    async def request(client, stage, method, path, **kwargs):
        async with slots:
            start = time.perf_counter()
            try:
                response = await client.request(method, path, **kwargs)
                metrics.statuses[stage][str(response.status_code)] += 1
                if not response.is_success:
                    metrics.errors.append({"stage": stage, "status": response.status_code,
                                           "detail": response.text[:180]})
                    return None
                return response.json()
            except httpx.HTTPError as error:
                metrics.statuses[stage]["transport_error"] += 1
                metrics.errors.append({"stage": stage, "error": type(error).__name__})
                return None
            finally:
                metrics.latencies[stage].append(time.perf_counter() - start)

    # Separate client cookie jars model independent browsers, avoiding accidental
    # sharing of identity when many candidates enroll concurrently.
    # Share trusted certificate configuration, never session cookies. Constructing
    # hundreds of independent certificate stores distorts load-generator timing.
    tls_context = ssl.create_default_context()
    clients = [httpx.AsyncClient(base_url=args.base_url.rstrip("/"), timeout=args.request_timeout, verify=tls_context,
                                limits=httpx.Limits(max_connections=2, max_keepalive_connections=2, keepalive_expiry=60),
                                headers={"Origin": args.base_url.rstrip("/"), "User-Agent": "Walkwel-authorized-rehearsal/1"})
               for _ in range(args.candidates)]
    started = time.perf_counter()
    try:
        async def enroll(index):
            return await request(clients[index], "enroll", "POST", prefix + "/candidate/join", json={
                "join_code": args.join_code, "roll_number": f"{args.roll_prefix}{index:05}",
                "name": f"Rehearsal Candidate {index:05}", "course": "Authorized capacity rehearsal",
                "phone": f"9{index:09d}", "email": f"rehearsal{index:05}@example.com",
                "pin": secrets.token_urlsafe(18),
            })

        attempts = await asyncio.gather(*(enroll(index) for index in range(args.candidates)))
        enrollment_seconds = time.perf_counter() - started
        active = [(client, attempt) for client, attempt in zip(clients, attempts) if attempt]

        async def presence(client, attempt):
            problem = attempt["set"]["problems"][0]
            detail = await request(client, "problem", "GET", prefix + f"/candidate/problems/{problem['id']}")
            if not detail:
                return
            language = args.language if args.language in detail["starter_code"] else next(iter(detail["starter_code"]))
            revision = 0
            for index in range(args.rounds):
                draft = await request(client, "autosave", "PUT", prefix + f"/candidate/problems/{problem['id']}/draft",
                                      json={"language": language, "code": detail["starter_code"][language], "revision": revision})
                if draft:
                    revision = draft["revision"]
                await request(client, "attempt_poll", "GET", prefix + "/candidate/attempt")
                if index + 1 < args.rounds and args.interval:
                    await asyncio.sleep(args.interval)

        presence_started = time.perf_counter()
        await asyncio.gather(*(presence(client, attempt) for client, attempt in active))
        presence_seconds = time.perf_counter() - presence_started

        async def evaluation(client, attempt, index):
            if not any(p["id"] == args.problem_id for p in attempt["set"]["problems"]):
                metrics.errors.append({"stage": "submission_accept", "detail": "Requested problem is absent from a candidate's assigned set"})
                return
            before = time.perf_counter()
            job = await request(client, "submission_accept", "POST", prefix + "/candidate/submissions", json={
                "problem_id": args.problem_id, "language": args.language, "code": source,
                "mode": "submit", "idempotency_key": f"rehearsal-{secrets.token_hex(16)}-{index}",
            })
            if not job:
                return
            metrics.pending_jobs += 1
            metrics.peak_pending_jobs = max(metrics.peak_pending_jobs, metrics.pending_jobs)
            try:
                while time.perf_counter() - before < args.judge_timeout:
                    status = await request(client, "judge_poll", "GET", prefix + f"/candidate/submissions/{job['id']}")
                    if status and status["status"] in ("completed", "failed"):
                        if status["status"] == "completed":
                            metrics.evaluations.append(time.perf_counter() - before)
                            metrics.verdicts[(status.get("result") or {}).get("verdict", "UNKNOWN")] += 1
                        else:
                            metrics.errors.append({"stage": "judge", "detail": status.get("error", "Infrastructure evaluation failure")})
                        return
                    await asyncio.sleep(args.poll_interval)
                metrics.judge_timeouts += 1
            finally:
                metrics.pending_jobs -= 1

        if source is not None:
            await asyncio.gather(*(evaluation(client, attempt, index) for index, (client, attempt) in enumerate(active)))

        elapsed = time.perf_counter() - started
        result = {"base_url": args.base_url, "roll_prefix": args.roll_prefix,
                  "requested_candidates": args.candidates, "enrolled_candidates": len(active),
                  "concurrent_http_limit": args.concurrency, "presence_rounds": args.rounds,
                  "enrollment_seconds": round(enrollment_seconds, 2), "presence_seconds": round(presence_seconds, 2),
                  "elapsed_seconds": round(elapsed, 2), "real_judging_enabled": source is not None, **metrics.report()}
        print(json.dumps(result, indent=2))
        if args.output:
            args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        return 1 if metrics.errors or metrics.judge_timeouts or len(active) != args.candidates else 0
    finally:
        await asyncio.gather(*(client.aclose() for client in clients))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8077")
    parser.add_argument("--join-code", required=True, help="Published assessment dedicated to the rehearsal")
    parser.add_argument("--allow-create-candidates", action="store_true", help="Confirm the target deployment is authorized and rehearsal data may be created")
    parser.add_argument("--candidates", type=int, default=400)
    parser.add_argument("--concurrency", type=int, default=100, help="Maximum concurrent HTTP requests")
    parser.add_argument("--rounds", type=int, default=3, help="Autosave and attempt-poll rounds per candidate")
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--request-timeout", type=float, default=120)
    parser.add_argument("--roll-prefix", default=f"LOAD-{int(time.time())}-")
    parser.add_argument("--submit-code", type=Path, help="Optional source file; enables REAL sandbox jobs")
    parser.add_argument("--problem-id", help="Required with source; use a problem present in every set")
    parser.add_argument("--language", choices=("c", "cpp", "java", "python"), default="python")
    parser.add_argument("--judge-timeout", type=float, default=1200)
    parser.add_argument("--poll-interval", type=float, default=2)
    parser.add_argument("--output", type=Path, help="Optional metrics JSON; contains no cookies or PINs")
    args = parser.parse_args()
    if not args.allow_create_candidates:
        parser.error("Pass --allow-create-candidates only for your authorized rehearsal deployment")
    if not 1 <= args.candidates <= 2000 or not 1 <= args.concurrency <= 1000 or not 1 <= args.rounds <= 100:
        parser.error("candidates 1–2000, concurrency 1–1000 and rounds 1–100 are required")
    if args.interval < 0 or args.request_timeout <= 0 or args.poll_interval <= 0 or args.judge_timeout <= 0:
        parser.error("Timing values must be positive (interval may be zero)")
    if len(args.roll_prefix) > 70:
        parser.error("Roll prefix must be at most 70 characters")
    if urlsplit(args.base_url).scheme not in ("http", "https") or not urlsplit(args.base_url).netloc:
        parser.error("base-url must be an HTTP(S) origin")
    if bool(args.submit_code) != bool(args.problem_id):
        parser.error("--submit-code and --problem-id must be provided together")
    if args.submit_code and not args.submit_code.is_file():
        parser.error("The source file does not exist")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
