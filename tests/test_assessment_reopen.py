"""Reopening a closed assessment."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.platform import attempts as lifecycle
from codzo.platform.database import Assessment, Audit, Candidate, IntegrityEvent, now
from test_platform import PREFIX, assessment, join, platform  # noqa: F401  (fixture)
from test_rounds import answer, bank, paper, rounds_assessment, shift, start


def act(platform, a, action, status=200, **body):
    response = platform.admin.post(PREFIX + f"/admin/assessments/{a['id']}/{action}", json=body or None)
    assert response.status_code == status, response.text
    return response.json()


def closed_for(platform, a, seconds, *candidate_ids):
    """Pretend the assessment was closed ``seconds`` ago (the attempts' clocks move with it)."""
    with platform.db.sessions.begin() as db:
        entry = db.scalar(select(Audit).where(Audit.subject_id == a["id"], Audit.action == "assessment.close")
                          .order_by(Audit.created_at.desc()))
        entry.created_at -= seconds
    for candidate_id in candidate_ids:
        shift(platform, candidate_id, seconds)


def status(client):
    return client.get(PREFIX + "/candidate/attempt").json()


def test_only_a_closed_assessment_can_be_reopened(platform):
    draft = rounds_assessment(platform, questions=bank(platform), publish=False)
    assert "Only a closed assessment" in act(platform, draft, "reopen", status=409)["detail"]
    value = rounds_assessment(platform, questions=bank(platform), title="Reopen me")
    act(platform, value, "reopen", status=409)  # published
    assert TestClient(platform.app).post(PREFIX + f"/admin/assessments/{value['id']}/reopen").status_code == 401
    assert platform.admin.post(PREFIX + "/admin/assessments/missing/reopen").status_code == 404

    closed = act(platform, value, "close")
    assert closed["status"] == "closed"
    # Closed works as before: nobody new can join.
    refused = TestClient(platform.app).post(PREFIX + "/candidate/join", json={
        "join_code": value["join_code"], "roll_number": "NEW001", "name": "New Candidate", "course": "BCA",
        "phone": "9876543210", "email": "new@example.edu"})
    assert refused.status_code == 409

    reopened = act(platform, value, "reopen")
    assert reopened["status"] == "published" and reopened["resumed"] == 0
    assert reopened["revision"] == closed["revision"] + 1 and reopened["join_code"] == value["join_code"]
    join(platform, value, roll="NEW001")  # the same access code works again
    with platform.db.sessions() as db:
        assert db.scalar(select(Audit).where(Audit.action == "assessment.reopen")).subject_id == value["id"]
    # Close and archive still work afterwards; an archived assessment stays archived.
    act(platform, value, "close")
    act(platform, value, "archive")
    act(platform, value, "reopen", status=409)


@pytest.mark.parametrize("round_key", ["aptitude", "coding"])
def test_an_attempt_running_at_closing_continues_with_the_time_it_had_left(platform, round_key):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    assert start(client).status_code == 200
    q = paper(client)["questions"][0]
    assert answer(client, q, 2).status_code == 200
    if round_key == "coding":
        assert client.post(PREFIX + "/candidate/rounds/aptitude/submit").status_code == 200
        assert client.post(PREFIX + "/candidate/rounds/coding/begin").status_code == 200
        assert client.put(PREFIX + f"/candidate/problems/{status(client)['set']['problems'][0]['id']}/draft",
                          json={"language": "python", "code": "# my work"}).status_code == 200
    shift(platform, attempt["id"], 10 * 60)  # 10 minutes into the round: 20 (aptitude) or 50 (coding) left

    act(platform, value, "close")
    assert status(client)["status"] == "closed"  # as before
    closed_for(platform, value, 25 * 60, attempt["id"])  # closed for 25 minutes

    reopened = act(platform, value, "reopen")
    assert reopened["resumed"] == 1
    back = status(client)
    assert back["status"] == "ready" and back["flow"]["resume"]["round_index"] == (0 if round_key == "aptitude" else 1)
    assert back["flow"]["resume"]["reason"] == "assessment_reopened"  # the ready page says why
    restarted = start(client).json()
    assert restarted["status"] == "in_progress" and restarted["flow"]["round"] == round_key
    left = (20 if round_key == "aptitude" else 50) * 60
    assert restarted["flow"]["round_deadline"] - restarted["server_time"] == pytest.approx(left, abs=15)
    # Work is retained, and no "connection lost" or violation came from the closed period.
    if round_key == "aptitude":
        assert paper(client)["questions"][0]["answer"] == q["options"][2]["key"]
    else:
        assert restarted["drafts"][0]["code"] == "# my work"
    assert restarted["flow"]["violations"] == 0
    with platform.db.sessions() as db:
        kinds = [e.kind for e in db.scalars(select(IntegrityEvent).where(IntegrityEvent.candidate_id == attempt["id"]))]
        assert "connection_lost" not in kinds and "attempt_reopened" in kinds
    # The resumed attempt is supervised normally again.
    assert lifecycle.supervise_attempts(platform.app) == 0


def test_finished_expired_and_not_started_attempts_stay_as_they_were(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    done, done_attempt, _ = join(platform, value, roll="DONE01")
    start(done)
    assert done.post(PREFIX + "/candidate/finalize").json()["status"] == "completed"
    late, late_attempt, _ = join(platform, value, roll="LATE01")
    start(late)
    shift(platform, late_attempt["id"], 3 * 3600)  # its time ran out before the close
    waiting, waiting_attempt, _ = join(platform, value, roll="WAIT01")  # joined, never started

    act(platform, value, "close")
    closed_for(platform, value, 60)
    assert act(platform, value, "reopen")["resumed"] == 0

    assert status(done)["status"] == "completed"
    assert status(late)["status"] == "expired"
    ready = status(waiting)
    assert ready["status"] == "ready" and not ready["flow"]["resume"]
    started = start(waiting).json()  # the full round, as for anyone starting now
    assert started["flow"]["round_deadline"] - started["server_time"] == pytest.approx(30 * 60, abs=15)
    # A finished attempt can still be reopened one by one, now that the assessment is published.
    reopened = platform.admin.post(PREFIX + f"/admin/candidates/{done_attempt['id']}/reopen",
                                   json={"minutes": 10, "reason": "Asked to continue after the reopen"})
    assert reopened.status_code == 200, reopened.text


def test_an_attempt_the_close_finished_is_resumed_too(platform):
    # Closing finishes attempts that hold written answers (the grading poller), as "closed".
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    shift(platform, attempt["id"], 5 * 60)  # 25 minutes of aptitude left
    act(platform, value, "close")
    with platform.db.sessions.begin() as db:
        c, a = db.get(Candidate, attempt["id"]), db.get(Assessment, value["id"])
        lifecycle.finalize(db, c, a, "closed", configured=False)
    assert status(client)["status"] == "closed"
    assert act(platform, value, "reopen")["resumed"] == 1
    restarted = start(client).json()
    assert restarted["flow"]["round_deadline"] - restarted["server_time"] == pytest.approx(25 * 60, abs=15)


def test_a_passed_closing_time_needs_a_new_one(platform):
    value = rounds_assessment(platform, questions=bank(platform), ends_at=now() + 3600)
    act(platform, value, "close")
    with platform.db.sessions.begin() as db:
        db.get(Assessment, value["id"]).ends_at = now() - 60  # the closing time passes while closed
    assert "Choose a new closing time" in act(platform, value, "reopen", status=422)["detail"]
    assert "in the future" in act(platform, value, "reopen", status=422, ends_at=now() - 10)["detail"]
    new_end = datetime.now(timezone.utc) + timedelta(hours=2)
    reopened = act(platform, value, "reopen", ends_at=new_end.isoformat().replace("+00:00", "Z"))
    assert reopened["status"] == "published" and reopened["ends_at"] == pytest.approx(new_end.timestamp(), abs=1)
    join(platform, value, roll="AFTER01")


def test_a_legacy_single_round_attempt_resumes_straight_away(platform):
    value = assessment(platform)  # the original flow: no rounds, no ready page
    client, attempt, _ = join(platform, value)
    with platform.db.sessions.begin() as db:
        c = db.get(Candidate, attempt["id"])
        c.deadline = now() + 40 * 60  # 40 minutes left
    act(platform, value, "close")
    with platform.db.sessions.begin() as db:
        db.get(Candidate, attempt["id"]).deadline -= 20 * 60
    closed_for(platform, value, 20 * 60)
    assert act(platform, value, "reopen")["resumed"] == 1
    back = status(client)
    assert back["status"] == "in_progress"
    assert back["deadline"] - back["server_time"] == pytest.approx(40 * 60, abs=15)


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def opens_now(platform, value):
    """Pretend the scheduled opening time has arrived."""
    with platform.db.sessions.begin() as db:
        db.get(Assessment, value["id"]).starts_at = now() - 1


def test_a_reopen_can_be_scheduled_with_an_opening_and_a_closing_time(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    waiting, waiting_attempt, _ = join(platform, value, roll="WAIT01")  # joined before the close, never started
    act(platform, value, "close")
    opens, closes = now() + 3600, now() + 3 * 3600
    reopened = act(platform, value, "reopen", starts_at=iso(opens), ends_at=iso(closes))
    assert reopened["status"] == "published"
    assert reopened["starts_at"] == pytest.approx(opens, abs=1) and reopened["ends_at"] == pytest.approx(closes, abs=1)
    with platform.db.sessions() as db:
        entry = db.scalar(select(Audit).where(Audit.action == "assessment.reopen"))
        assert "opening time" in entry.detail and "closing time" in entry.detail

    # Before the opening time nobody new joins, and nobody already joined can start.
    early = TestClient(platform.app).post(PREFIX + "/candidate/join", json={
        "join_code": value["join_code"], "roll_number": "NEW001", "name": "New Candidate", "course": "BCA",
        "phone": "9876543210", "email": "new@example.edu", "pin": "private-pin-123"})
    assert early.status_code == 409 and early.json()["detail"].startswith("This assessment opens on ")
    refused = start(waiting)
    assert refused.status_code == 409 and refused.json()["detail"].startswith("This assessment opens on ")
    view = status(waiting)
    assert view["status"] == "ready" and view["assessment"]["starts_at"] == pytest.approx(opens, abs=1)

    # From the opening time it works as usual, with the full round for someone starting now.
    opens_now(platform, value)
    started = start(waiting).json()
    assert started["status"] == "in_progress"
    assert started["flow"]["round_deadline"] - started["server_time"] == pytest.approx(30 * 60, abs=15)
    join(platform, value, roll="NEW001")


def test_a_scheduled_reopen_keeps_the_time_an_interrupted_attempt_had_left(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    shift(platform, attempt["id"], 10 * 60)  # 20 minutes of aptitude left
    act(platform, value, "close")
    closed_for(platform, value, 5 * 60, attempt["id"])
    assert act(platform, value, "reopen", starts_at=iso(now() + 2 * 3600))["resumed"] == 1
    assert start(client).status_code == 409  # waits for the opening time
    back = status(client)
    assert back["status"] == "ready" and back["flow"]["resume"]["round_remaining"] == pytest.approx(20 * 60, abs=15)
    assert lifecycle.supervise_attempts(platform.app) == 0  # waiting costs nothing
    opens_now(platform, value)
    restarted = start(client).json()
    assert restarted["flow"]["round_deadline"] - restarted["server_time"] == pytest.approx(20 * 60, abs=15)


def test_the_reopen_schedule_is_checked(platform):
    value = rounds_assessment(platform, questions=bank(platform), ends_at=now() + 6 * 3600)
    act(platform, value, "close")
    # The opening time must come before the closing time: the new one, or the one it keeps.
    assert "after opening time" in act(platform, value, "reopen", status=422,
                                       starts_at=iso(now() + 3600), ends_at=iso(now() + 1800))["detail"]
    assert "after opening time" in act(platform, value, "reopen", status=422, starts_at=iso(now() + 7 * 3600))["detail"]
    assert act(platform, value, "reopen", status=422, starts_at="not a date")  # unreadable
    with platform.db.sessions() as db:
        assert db.get(Assessment, value["id"]).status == "closed"  # a refused reopen changes nothing
    # An opening time already past opens it now.
    reopened = act(platform, value, "reopen", starts_at=iso(now() - 60))
    assert reopened["status"] == "published"
    join(platform, value, roll="NOW001")


def test_omitting_the_opening_time_keeps_the_current_one(platform):
    value = rounds_assessment(platform, questions=bank(platform), starts_at=now() - 3600)
    act(platform, value, "close")
    reopened = act(platform, value, "reopen", ends_at=iso(now() + 3600))
    assert reopened["starts_at"] == pytest.approx(value["starts_at"], abs=1)
    join(platform, value, roll="KEEP01")


def test_a_classic_assessment_can_only_reopen_now(platform):
    value = assessment(platform)  # no rounds and no ready page
    act(platform, value, "close")
    assert "can only reopen now" in act(platform, value, "reopen", status=422, starts_at=iso(now() + 3600))["detail"]
    assert act(platform, value, "reopen", starts_at=iso(now() - 60))["status"] == "published"
