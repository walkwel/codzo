"""Operational hiring controls and non-destructive database upgrades."""
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from codzo.platform.database import Audit, Candidate, Database, LoginSession
from codzo.platform.security import COOKIE
from test_platform import PREFIX, assessment, join, platform  # reuse isolated API fixture


def test_reset_pin_revokes_sessions_and_resumes_same_attempt(platform):
    candidate, attempt, body = join(platform, assessment(platform))
    old_cookie = candidate.cookies[COOKIE]
    response = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/reset-pin", json={"pin": "replacement-private-pin"})
    assert response.status_code == 200 and response.json() == {"ok": True}
    assert candidate.get(PREFIX + "/candidate/attempt").status_code == 401
    replay = TestClient(platform.app)
    replay.cookies.set(COOKIE, old_cookie)
    assert replay.get(PREFIX + "/candidate/attempt").status_code == 401
    assert replay.post(PREFIX + "/candidate/join", json=body).status_code == 401
    resumed = replay.post(PREFIX + "/candidate/join", json={**body, "pin": "replacement-private-pin"})
    assert resumed.status_code == 200
    assert resumed.json()["id"] == attempt["id"]
    assert resumed.json()["deadline"] == attempt["deadline"]
    assert "pin" not in str(platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json())


def test_pin_reset_between_verification_and_session_creation_cannot_restore_access(platform, monkeypatch):
    import codzo.platform.router as routes
    from codzo.platform.security import hash_password

    _, attempt, body = join(platform, assessment(platform))
    original = routes.set_session

    def reset_then_create(*args, **kwargs):
        with platform.db.sessions.begin() as db:
            db.get(Candidate, attempt["id"]).pin_hash = hash_password("newly-reset-private-pin")
        return original(*args, **kwargs)

    monkeypatch.setattr(routes, "set_session", reset_then_create)
    candidate = TestClient(platform.app)
    response = candidate.post(PREFIX + "/candidate/join", json=body)
    assert response.status_code == 409
    assert candidate.get(PREFIX + "/candidate/attempt").status_code == 401


def test_time_extension_resumes_expired_attempt_with_global_cutoff(platform):
    cutoff = time.time() + 600
    candidate, attempt, _ = join(platform, assessment(platform, ends_at=cutoff))
    with platform.db.sessions.begin() as db:
        row = db.get(Candidate, attempt["id"])
        row.deadline, row.finalized_at, row.finish_reason = time.time() - 10, time.time(), "expired"
    response = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/extend", json={"minutes": 30, "reason": "Verified college network interruption"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_progress" and response.json()["deadline"] == cutoff
    own = candidate.get(PREFIX + "/candidate/attempt").json()
    assert own["status"] == "in_progress" and own["deadline"] == cutoff
    candidate.post(PREFIX + "/candidate/finalize")
    rejected = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/extend", json={"minutes": 5, "reason": "Final submission cannot be reopened"})
    assert rejected.status_code == 409


def test_time_extension_rejects_closed_assessment_and_invalid_inputs(platform):
    value = assessment(platform)
    _, attempt, _ = join(platform, value)
    endpoint = PREFIX + f"/admin/candidates/{attempt['id']}/extend"
    for payload in ({"minutes": 0, "reason": "valid reason"}, {"minutes": 500, "reason": "valid reason"}, {"minutes": 1, "reason": "x"}):
        assert platform.admin.post(endpoint, json=payload).status_code == 422
    platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/close")
    assert platform.admin.post(endpoint, json={"minutes": 5, "reason": "Closed assessment"}).status_code == 409


def test_hiring_review_is_admin_only_audited_and_private_to_candidate(platform):
    _, attempt, _ = join(platform, assessment(platform))
    candidate = TestClient(platform.app)
    endpoint = PREFIX + f"/admin/candidates/{attempt['id']}/review"
    assert candidate.put(endpoint, json={"decision": "shortlisted", "note": "Strong solution"}).status_code == 401
    response = platform.admin.put(endpoint, json={"decision": "shortlisted", "note": "Follow up with a technical interview."})
    assert response.status_code == 200
    assert response.json()["review_decision"] == "shortlisted"
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report["candidate"]["review_note"] == "Follow up with a technical interview."
    audit = platform.admin.get(PREFIX + "/admin/audit").json()
    assert any(e["action"] == "candidate.review" and e["subject_id"] == attempt["id"] for e in audit)
    assert platform.admin.put(endpoint, json={"decision": "auto_fail"}).status_code == 422


def test_additive_database_upgrade_preserves_existing_candidate_rows(tmp_path):
    path = tmp_path / "existing.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    # Emulate the first platform schema before review fields were introduced.
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE platform_candidates (id VARCHAR(32) PRIMARY KEY, assessment_id VARCHAR(32), roll_number VARCHAR(80), name VARCHAR(120), course VARCHAR(120), pin_hash TEXT, set_name VARCHAR(64), started_at FLOAT, deadline FLOAT, finalized_at FLOAT, finish_reason VARCHAR(30))"))
        connection.execute(text("INSERT INTO platform_candidates (id, name, roll_number) VALUES ('existing-candidate', 'Aditi', 'ROLL1')"))
    engine.dispose()
    database = Database(f"sqlite:///{path.as_posix()}")
    database.initialize()
    database.initialize()  # migration is idempotent
    with database.engine.connect() as connection:
        row = connection.execute(text("SELECT name, review_decision, review_note, attempt_state, joined_at FROM platform_candidates WHERE id = 'existing-candidate'")).one()
        assert tuple(row) == ("Aditi", "pending", "", None, None)
        assert connection.execute(text("SELECT version FROM platform_schema_version WHERE id = 1")).scalar() == 3
    database.close()
