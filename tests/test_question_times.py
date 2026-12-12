"""Time per aptitude question, time used per round and the addresses of an attempt.

The browser reports question times as running totals on requests it already sends; the server
keeps the larger value, caps it at the round's own time and never lets it touch an answer or a score.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from codzo.platform import attempts as lifecycle
from codzo.platform.aptitude import parse_times
from codzo.platform.database import AptitudeAnswer, Assessment, Candidate, Database, Presence
from codzo.platform.router import DETAILED_FIELDS
from test_platform import PREFIX, join, platform  # noqa: F401  (fixture)
from test_results_export import results
from test_rounds import CLIENT, GOOD, bank, paper, question, rounds_assessment, shift, start

# The detailed download before this change: these keep their order; new fields only follow them.
EARLIER_DETAILED = ["roll_number", "name", "course", "phone", "email", "assessment_title", "set_name", "status", "finish_reason", "score",
                    "max_score", "percentage", "aptitude_score", "aptitude_max", "aptitude_correct", "aptitude_wrong", "aptitude_answered",
                    "aptitude_questions", "coding_score", "coding_max", "code_score", "written_score", "answer_mode", "grade_status",
                    "score_provisional", "code_pending", "code_failed", "written_pending", "written_failed", "written_review_pending",
                    "violations", "high_severity_events", "integrity_events", "review_decision", "review_note"]


def relaxed(platform, **kwargs):
    """Without lockdown, so moving the clock back (shift) doesn't end the attempt as a lost connection."""
    return rounds_assessment(platform, proctoring={"lockdown": False}, **kwargs)


def heartbeat(client, times=None):
    body = {"client_id": CLIENT["client_id"], "secure": GOOD}
    if times is not None:
        body["times"] = times
    response = client.post(PREFIX + "/candidate/heartbeat", json=body)
    assert response.status_code == 200, response.text
    return response


def save(client, q, **body):
    response = client.put(PREFIX + f"/candidate/aptitude/answers/{q['id']}", json=body)
    assert response.status_code == 200, response.text
    return response


def option(q, text):
    return next(o["key"] for o in q["options"] if o["text"] == text)


def stored(platform, candidate_id):
    with platform.db.sessions() as db:
        rows = db.scalars(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == candidate_id))
        return {r.question_id: (r.seconds_on, r.seconds_away, r.visits) for r in rows}


def detailed(platform, assessment_id):
    response = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={assessment_id}")
    return {row["roll_number"]: row for row in csv.DictReader(io.StringIO(response.text.lstrip("﻿")))}


def test_times_ride_on_requests_already_sent_and_only_grow(platform):
    value = relaxed(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    q1, q2, q3, _ = paper(client)["questions"]
    shift(platform, attempt["id"], 10 * 60)  # ten minutes into the 30-minute aptitude round

    # The first-visit save and the answer save carry the question's totals.
    save(client, q1, seconds=4.2, away=0, visits=1)
    save(client, q1, option=q1["options"][1]["key"], seconds=12.5, away=3, visits=1)
    # So does the replay of saves queued while offline.
    replay = client.post(PREFIX + "/candidate/aptitude/answers",
                         json={"answers": [{"question_id": q2["id"], "marked": True, "seconds": 7, "away": 0, "visits": 2}]})
    assert replay.status_code == 200, replay.text
    save(client, q3)  # opened, no time reported yet
    assert stored(platform, attempt["id"]) == {q1["id"]: (12.5, 3.0, 1), q2["id"]: (7.0, 0.0, 2), q3["id"]: (0.0, 0.0, 0)}

    # The heartbeat brings the rest. A lower (older) total never reduces one; questions that are
    # not on this paper are ignored.
    heartbeat(client, {q1["id"]: [9, 1, 1], q3["id"]: [20.4, 0, 1], "not-on-paper": [50, 0, 1]})
    assert stored(platform, attempt["id"]) == {q1["id"]: (12.5, 3.0, 1), q2["id"]: (7.0, 0.0, 2), q3["id"]: (20.4, 0.0, 1)}

    # Impossible totals are capped at the time the round has run on the server clock.
    heartbeat(client, {q3["id"]: [99999, 99999, 5000]})
    on, away, visits = stored(platform, attempt["id"])[q3["id"]]
    assert 600 <= on <= 606 and 600 <= away <= 606 and visits == 1000

    # The paper returns the saved totals, so a reload or another computer continues from them.
    assert {q["id"]: q["time"] for q in paper(client)["questions"]}[q1["id"]] == [12.5, 3.0, 1]

    # Submitting the round sends every total once more.
    submitted = client.post(PREFIX + "/candidate/rounds/aptitude/submit", json={"times": {q2["id"]: [30, 2, 3]}})
    assert submitted.status_code == 200, submitted.text
    assert stored(platform, attempt["id"])[q2["id"]] == (30.0, 2.0, 3)
    # The next heartbeat still brings the last seconds, for up to two minutes after the round ends.
    heartbeat(client, {q2["id"]: [31, 2, 3]})
    assert stored(platform, attempt["id"])[q2["id"]] == (31.0, 2.0, 3)
    shift(platform, attempt["id"], 200)
    heartbeat(client, {q2["id"]: [45, 2, 3]})
    assert stored(platform, attempt["id"])[q2["id"]] == (31.0, 2.0, 3)


def test_times_never_change_an_answer_or_a_score(platform):
    value = relaxed(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    sheet = paper(client)["questions"]
    first = next(q for q in sheet if q["prompt"] == "What is 2 + 2?")
    shift(platform, attempt["id"], 10 * 60)
    save(client, first, option=option(first, "4"))
    save(client, sheet[1], option=sheet[1]["options"][0]["key"], marked=True)

    def view():
        detail = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
        answers = [(q["id"], q["chosen_index"], q["changes"], q["answered_at"], q["marked"], q["is_correct"]) for q in detail["aptitude"]["questions"]]
        c = detail["candidate"]
        return answers, (c["score"], c["aptitude_score"], c["aptitude_correct"], c["aptitude_wrong"], c["aptitude_answered"])

    before = view()
    save(client, first, seconds=50, away=5, visits=3)  # a save that carries only times
    heartbeat(client, {first["id"]: [60, 5, 3], sheet[1]["id"]: [10, 0, 1]})
    assert view() == before
    assert stored(platform, attempt["id"])[first["id"]] == (60.0, 5.0, 3)


def test_a_malformed_time_report_never_fails_a_request(platform):
    value = relaxed(platform, questions=bank(platform, 2))
    client, attempt, _ = join(platform, value)
    start(client)
    q = paper(client)["questions"][0]
    shift(platform, attempt["id"], 60)
    save(client, q)
    for times in ["abc", [1, 2], {q["id"]: "x"}, {q["id"]: [1]}, {q["id"]: ["a", "b"]}, {q["id"]: [None, None]},
                  {q["id"]: [1, 2, "x"]}, {"x" * 40: [1, 1, 1]}, {q["id"]: {"on": 4}}]:
        heartbeat(client, times)
    assert stored(platform, attempt["id"])[q["id"]] == (0.0, 0.0, 0)
    # Browsers send no Infinity or NaN (JSON.stringify writes null); the parser drops them anyway.
    assert parse_times({q["id"]: [float("inf"), float("nan"), 1], "ok": [1.5, -2, -1]}) == {"ok": (1.5, 0.0, 0)}
    submitted = client.post(PREFIX + "/candidate/rounds/aptitude/submit", json={"times": "junk"})
    assert submitted.status_code == 200, submitted.text


def take(platform, value, roll, seconds, *, away=0, correct=True):
    client, attempt, _ = join(platform, value, roll=roll)
    start(client)
    shift(platform, attempt["id"], 10 * 60)
    q = next(q for q in paper(client)["questions"] if q["prompt"] == "What is 2 + 2?")
    save(client, q, option=option(q, "4" if correct else "5"), seconds=seconds, away=away, visits=1)
    return attempt


def review(platform, attempt):
    return platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["aptitude"]


def test_review_compares_each_question_with_everyone_and_flags_answers(platform):
    value = relaxed(platform, questions=bank(platform))  # four questions, none technical
    fast = take(platform, value, "24CS001", 2)
    for n in range(2, 5):
        take(platform, value, f"24CS00{n}", 60)
    # Only four times so far: no median yet, so nothing is "much faster than usual".
    item = next(q for q in review(platform, fast)["questions"] if q["prompt"] == "What is 2 + 2?")
    assert item["median_seconds"] is None and item["flags"] == []

    take(platform, value, "24CS005", 60)
    take(platform, value, "24CS006", 60, correct=False)
    away = take(platform, value, "24CS007", 40, away=25)
    shown = review(platform, fast)
    item = next(q for q in shown["questions"] if q["prompt"] == "What is 2 + 2?")
    assert (item["seconds"], item["away_seconds"], item["visits"], item["median_seconds"], item["flags"]) == (2.0, 0.0, 1, 60.0, ["fast"])
    assert shown["timing"]["recorded"] and shown["timing"]["seconds"] == 2.0 and not shown["timing"]["mismatch"]
    assert 595 <= shown["timing"]["round_seconds"] <= 610
    item = next(q for q in review(platform, away)["questions"] if q["prompt"] == "What is 2 + 2?")
    assert item["flags"] == ["away"]

    # The downloads: averages over the four questions, time away, flagged answers.
    _, rows = results(platform, value["id"])
    assert (rows["24CS001"]["Avg seconds per aptitude question"], rows["24CS001"]["Avg seconds per technical question"]) == ("0.5", "")
    assert rows["24CS002"]["Avg seconds per aptitude question"] == "15"
    assert rows["24CS001"]["Coding time (minutes)"] == ""  # the coding round never started
    full = detailed(platform, value["id"])
    assert [full[r]["aptitude_flagged_questions"] for r in ("24CS001", "24CS002", "24CS006", "24CS007")] == ["1", "0", "0", "1"]
    assert full["24CS007"]["aptitude_away_seconds"] == "25.0" and full["24CS001"]["aptitude_avg_seconds"] == "0.5"


def test_totals_beyond_the_round_time_are_marked_unreliable(platform):
    value = relaxed(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    shift(platform, attempt["id"], 10 * 60)
    for q in paper(client)["questions"]:
        save(client, q, seconds=9000, away=0, visits=1)  # each capped at ten minutes, together far beyond them
    timing = review(platform, attempt)["timing"]
    assert timing["mismatch"] and timing["seconds"] > timing["round_seconds"]


@pytest.mark.parametrize("category", ["Technical aptitude", "Data structures & algorithms"])
def test_technical_questions_get_their_own_average(platform, category):
    questions = bank(platform, 2)
    questions.append(question(platform, category=category, prompt="Which structure is first in, first out?",
                              options=["Stack", "Queue", "Tree", "Graph"], correct_index=1))
    value = relaxed(platform, questions=questions)
    client, attempt, _ = join(platform, value, roll="24EC001")
    start(client)
    shift(platform, attempt["id"], 10 * 60)
    for q in paper(client)["questions"]:
        save(client, q, seconds=90 if q["section"] == category else 30, away=0, visits=1)
    _, rows = results(platform, value["id"])
    assert (rows["24EC001"]["Avg seconds per aptitude question"], rows["24EC001"]["Avg seconds per technical question"]) == ("30", "90")


def test_attempts_without_recorded_time_leave_the_time_columns_blank(platform):
    value = relaxed(platform, questions=bank(platform, 2))
    client, attempt, _ = join(platform, value, roll="24ME001")
    start(client)
    q = paper(client)["questions"][0]
    client.put(PREFIX + f"/candidate/aptitude/answers/{q['id']}", json={"option": q["options"][0]["key"]})  # an older page
    _, rows = results(platform, value["id"])
    assert (rows["24ME001"]["Avg seconds per aptitude question"], rows["24ME001"]["Avg seconds per technical question"]) == ("", "")
    assert review(platform, attempt)["timing"]["recorded"] is False


def test_time_used_leaves_out_the_time_an_attempt_was_closed():
    a = Assessment(title="Drive", status="published", duration_minutes=120, ends_at=None, starts_at=None,
                   rounds={"aptitude": {"enabled": True, "duration_minutes": 30}, "coding": {"enabled": True, "duration_minutes": 60}})
    c = Candidate(attempt_state=lifecycle.new_state(a), started_at=0.0, deadline=lifecycle.placeholder_deadline(a, 0.0),
                  paused_seconds=0.0, finalized_at=None)
    assert lifecycle.time_used(c, a, "coding", 500) is None  # not started
    lifecycle.start_attempt(c, a, {"items": {}}, 1000)
    lifecycle.submit_round(c, a, "aptitude", 1600)
    lifecycle.begin_round(c, a, "coding", 1610)
    assert lifecycle.time_used(c, a, "aptitude", 5000) == 600
    assert lifecycle.time_used(c, a, "coding", 1910) == 300  # still running

    # The assessment closes 20 minutes into coding and is reopened 53 minutes later.
    c.attempt_state = lifecycle._ended_state(lifecycle.resolve(c.attempt_state, c.deadline, 2810), 2810, "closed")
    c.finalized_at, c.finish_reason = 2810, "closed"
    assert lifecycle.time_used(c, a, "coding", 9000) == 1200
    lifecycle.reopen(c, a, 0, 6000)
    assert lifecycle.time_used(c, a, "coding", 6500) == 1200  # waiting for Start: not running
    lifecycle.start_attempt(c, a, {"items": {}}, 7000)
    assert lifecycle.time_used(c, a, "coding", 7400) == 1600
    assert lifecycle.time_used(c, a, "aptitude", 7400) == 600


def test_time_used_in_a_single_round_test_leaves_out_a_reopen_gap():
    a = Assessment(title="Classic", status="published", duration_minutes=90, ends_at=None, starts_at=None, rounds={})
    c = Candidate(attempt_state=None, started_at=0.0, deadline=5400.0, paused_seconds=0.0, finalized_at=1200.0, finish_reason="submitted")
    assert lifecycle.time_used(c, a, "coding", 99999) == 1200
    lifecycle.reopen(c, a, 0, 5000)
    assert c.paused_seconds == 3800
    assert lifecycle.time_used(c, a, "coding", 5600) == 1800
    assert lifecycle.time_used(c, a, "aptitude", 5600) is None


def test_addresses_from_sign_in_start_and_the_secure_window(platform, monkeypatch):
    from codzo.platform import proctoring, router
    address = ["10.1.1.5"]
    monkeypatch.setattr(proctoring, "client_ip", lambda request: address[0])
    monkeypatch.setattr(router, "client_ip", lambda request: address[0])
    value = relaxed(platform, questions=bank(platform, 2))
    client, attempt, _ = join(platform, value, roll="24IT001")
    start(client)
    heartbeat(client)
    address[0] = "49.36.12.90"  # e.g. a phone hotspot
    heartbeat(client)
    address[0] = "10.1.1.5"
    heartbeat(client)
    detail = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert detail["ip_addresses"] == ["10.1.1.5", "49.36.12.90"]
    _, rows = results(platform, value["id"])
    assert rows["24IT001"]["IP address"] == "10.1.1.5 → 49.36.12.90"
    assert detailed(platform, value["id"])["24IT001"]["ip_addresses"] == "10.1.1.5 → 49.36.12.90"

    # The list stops growing at 20 addresses, keeping the first ones and the latest.
    for n in range(25):
        address[0] = f"100.64.0.{n}"
        heartbeat(client)
    with platform.db.sessions() as db:
        ips = db.get(Presence, attempt["id"]).ips
    assert len(ips) == 20 and ips[:2] == ["10.1.1.5", "49.36.12.90"] and ips[-1] == "100.64.0.24"
    _, rows = results(platform, value["id"])
    assert rows["24IT001"]["IP address"].endswith(" (+15 more)")


def test_the_new_download_columns_only_follow_the_earlier_ones():
    assert DETAILED_FIELDS[:len(EARLIER_DETAILED)] == EARLIER_DETAILED
    assert DETAILED_FIELDS[len(EARLIER_DETAILED):] == ["aptitude_avg_seconds", "technical_avg_seconds", "aptitude_away_seconds",
                                                       "aptitude_flagged_questions", "coding_minutes", "ip_addresses"]


def trusted_proxies() -> str:
    compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
    return re.search(r"--forwarded-allow-ips=\$\{CODZO_FORWARDED_ALLOW_IPS:-([^}]+)\}", compose).group(1)


def address_seen(trusted, peer, forwarded_for):
    seen = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"][0]

    scope = {"type": "http", "scheme": "http", "client": (peer, 50000),
             "headers": [(b"x-forwarded-for", forwarded_for.encode())] if forwarded_for else []}
    asyncio.run(ProxyHeadersMiddleware(app, trusted_hosts=trusted)(scope, None, None))
    return seen["client"]


def test_the_api_takes_the_address_its_own_proxy_saw():
    trusted = trusted_proxies()
    frontend = "172.18.0.3"  # the frontend container, on the compose network
    assert address_seen(trusted, frontend, "103.21.4.7") == "103.21.4.7"  # host nginx overwrote the header
    # A tunnel that appends the real address after a value the student sent.
    assert address_seen(trusted, frontend, "8.8.8.8, 103.21.4.7") == "103.21.4.7"
    assert address_seen("*", frontend, "8.8.8.8, 103.21.4.7") == "8.8.8.8"  # what trusting every peer allowed
    assert address_seen(trusted, frontend, "192.168.1.23") == "192.168.1.23"  # a lab PC with the server on the campus network
    assert address_seen(trusted, "192.168.16.4", "103.21.4.7") == "103.21.4.7"  # a compose network in 192.168.0.0/16
    assert address_seen(trusted, "103.5.5.5", "1.1.1.1") == "103.5.5.5"  # an untrusted peer's header is ignored


def upgrade_from_old_tables(url):
    """Tables as they were before this change, with one row each; then the platform starts on them."""
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE platform_candidates (id VARCHAR(32) PRIMARY KEY, assessment_id VARCHAR(32), roll_number VARCHAR(80), "
                                "name VARCHAR(120), course VARCHAR(120), pin_hash TEXT, set_name VARCHAR(64), started_at FLOAT, deadline FLOAT, "
                                "finalized_at FLOAT, finish_reason VARCHAR(30))"))
        connection.execute(text("CREATE TABLE platform_aptitude_answers (id VARCHAR(32) PRIMARY KEY, candidate_id VARCHAR(32), question_id VARCHAR(32), "
                                "choice INTEGER, marked BOOLEAN, visited_at FLOAT, answered_at FLOAT, changes INTEGER, updated_at FLOAT)"))
        connection.execute(text("CREATE TABLE platform_presence (candidate_id VARCHAR(32) PRIMARY KEY, assessment_id VARCHAR(32), last_seen FLOAT, "
                                "client_id VARCHAR(64), state JSON, ip VARCHAR(64), user_agent VARCHAR(300), live_until FLOAT, updated_at FLOAT)"))
        connection.execute(text("INSERT INTO platform_candidates (id, name, roll_number) VALUES ('c1', 'Aditi', 'ROLL1')"))
        connection.execute(text("INSERT INTO platform_aptitude_answers (id, candidate_id, question_id, choice, changes) VALUES ('a1', 'c1', 'q1', 2, 1)"))
        connection.execute(text("INSERT INTO platform_presence (candidate_id, assessment_id, last_seen, ip) VALUES ('c1', 'x', 1, '10.0.0.7')"))
    engine.dispose()
    database = Database(url)
    database.initialize()
    database.initialize()  # idempotent
    with database.engine.connect() as connection:
        answer = tuple(connection.execute(text("SELECT choice, changes, seconds_on, seconds_away, visits FROM platform_aptitude_answers")).one())
        candidate = tuple(connection.execute(text("SELECT name, join_ip, paused_seconds FROM platform_candidates")).one())
        presence = connection.execute(text("SELECT ip, ips FROM platform_presence")).one()
    database.close()
    return answer, candidate, (presence[0], presence[1] if isinstance(presence[1], list) else json.loads(presence[1]))


def test_an_existing_database_gains_the_new_columns_with_safe_defaults(tmp_path):
    answer, candidate, presence = upgrade_from_old_tables(f"sqlite:///{(tmp_path / 'existing.db').as_posix()}")
    assert answer == (2, 1, 0.0, 0.0, 0)  # the saved answer is untouched
    assert candidate == ("Aditi", "", 0.0)
    assert presence == ("10.0.0.7", [])
