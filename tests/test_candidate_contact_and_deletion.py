"""Candidate contact details (phone and email) and permanent deletion of an assessment."""
from __future__ import annotations

import csv
import io
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text

from codzo.platform.database import (Assessment, Audit, AptitudeAnswer, Candidate, Database, Draft, IntegrityEvent, LoginSession,
                                     ProblemSnapshot, ProctorMedia, ResponseChoice, Submission, now)
from test_platform import PREFIX, assessment, join, platform, submit  # noqa: F401  (fixture)


def sign_in(platform, value, **overrides):
    """A raw join request, for the cases that must be refused."""
    body = {"join_code": value["join_code"], "roll_number": "23CSE777", "name": "Meera Iyer", "course": "B.Tech",
            "phone": "9876543210", "email": "meera.iyer@example.edu", **overrides}
    return TestClient(platform.app).post(PREFIX + "/candidate/join", json={k: v for k, v in body.items() if v is not None})


# ---------------------------------------------------------------- phone and email

def test_phone_and_email_are_saved_and_shown_to_administrators(platform):
    value = assessment(platform)
    candidate, attempt, body = join(platform, value, phone="98765 43210", email="aditi.sharma@example.edu")
    with platform.db.sessions() as db:
        stored = db.scalar(select(Candidate))
        assert (stored.phone, stored.email) == ("98765 43210", "aditi.sharma@example.edu")
    listed = platform.admin.get(PREFIX + "/admin/candidates").json()
    assert (listed[0]["phone"], listed[0]["email"]) == ("98765 43210", "aditi.sharma@example.edu")
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["candidate"]
    assert (report["phone"], report["email"]) == ("98765 43210", "aditi.sharma@example.edu")
    # Findable by either detail from the candidate list.
    assert len(platform.admin.get(PREFIX + "/admin/candidates?search=sharma@example").json()) == 1
    assert len(platform.admin.get(PREFIX + "/admin/candidates?search=98765").json()) == 1
    assert platform.admin.get(PREFIX + "/admin/candidates?search=nobody@example").json() == []
    # The live monitor shows them too, on the board and in the candidate's own view.
    board = platform.admin.get(PREFIX + f"/admin/monitor?assessment_id={value['id']}").json()
    tile = next(row for row in board["candidates"] if row["id"] == attempt["id"])
    assert (tile["phone"], tile["email"]) == ("98765 43210", "aditi.sharma@example.edu")
    live = platform.admin.get(PREFIX + f"/admin/monitor/{attempt['id']}").json()["candidate"]
    assert (live["phone"], live["email"]) == ("98765 43210", "aditi.sharma@example.edu")
    # And they are columns of the CSV export, beside the rest of the candidate's details.
    exported = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}")
    rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("﻿"))))
    assert (rows[0]["phone"], rows[0]["email"]) == ("98765 43210", "aditi.sharma@example.edu")
    assert list(rows[0])[:5] == ["roll_number", "name", "course", "phone", "email"]


@pytest.mark.parametrize("override", [
    {"phone": None}, {"email": None}, {"phone": ""}, {"email": ""},
    {"phone": "abc"}, {"phone": "12345"}, {"phone": "1234567890123456"}, {"phone": "++919876543210"}, {"phone": "98765x43210"},
    {"phone": "9876-5432-10-+"},
    {"email": "plain"}, {"email": "a@b"}, {"email": "a@@b.com"}, {"email": "a b@c.com"}, {"email": "a..b@c.com"},
    {"email": "@college.edu"}, {"email": "name@"}, {"email": "name@-college.edu"}, {"email": "x" * 65 + "@college.edu"},
])
def test_phone_and_email_are_required_and_must_look_valid(platform, override):
    response = sign_in(platform, assessment(platform), **override)
    assert response.status_code == 422, response.text
    with platform.db.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Candidate)) == 0


@pytest.mark.parametrize("phone", ["9876543210", "+91 98765 43210", "+91-98765-43210", "(0172) 255 6677", "98765.43210", "+1 202 555 0143"])
def test_usual_phone_formats_are_accepted_as_typed(platform, phone):
    response = sign_in(platform, assessment(platform), phone=phone)
    assert response.status_code == 200, response.text
    with platform.db.sessions() as db:
        assert db.scalar(select(Candidate.phone)) == phone


@pytest.mark.parametrize("email", ["first.last+tag@sub.college.ac.in", "A@B.co", "o'neil@example.org", "roll_23@students.edu"])
def test_usual_email_addresses_are_accepted(platform, email):
    assert sign_in(platform, assessment(platform), email=email).status_code == 200


@pytest.mark.parametrize("field,value,message", [
    ("phone", "", "Enter your phone number, for example 98765 43210 or +91 98765 43210."),
    ("phone", "98765abc10", "A phone number can only have digits (spaces and dashes are fine). Remove “a”, “b” and “c”."),
    ("phone", "{98765}43210", "A phone number can only have digits (spaces and dashes are fine). Remove “{” and “}”."),
    ("phone", "98765+43210", "Put + only at the very start, before the country code, for example 98765 43210 or +91 98765 43210."),
    ("phone", "98765", "This has only 5 digits. Enter your full mobile number (10 digits), for example 98765 43210 or +91 98765 43210."),
    ("phone", "1234567890123456", "This has 16 digits, which is too many for a phone number. Check for extra digits."),
    ("phone", "98 - 76 - 54 - 32 - 10", "This is too long. Write the number with at most 20 characters, for example 98765 43210 or +91 98765 43210."),
    ("phone", "-9876543210", "Start with a digit, or with + followed straight away by the country code, for example 98765 43210 or +91 98765 43210."),
    ("email", "", "Enter your email address, for example name@college.edu."),
    ("email", "priya nair@college.edu", "Remove the spaces from your email address."),
    ("email", "priya.college.edu", "An email address needs an @, for example name@college.edu."),
    ("email", "priya@@college.edu", "Use only one @ in your email address."),
    ("email", "@college.edu", "Add your name before the @, for example name@college.edu."),
    ("email", "priya@", "Add the part after the @, for example name@college.edu."),
    ("email", "priya<3@college.edu", "The part before the @ can't contain “<”."),
    ("email", "priya..nair@college.edu", "Remove the double dot (..) from your email address."),
    ("email", "priya@college", "The part after the @ needs a dot and an ending, for example priya@college.edu."),
    ("email", "priya@college_one.edu", "The part after the @ can only have letters, digits, dots and dashes."),
    ("email", "priya@-college.edu", "Check the part after the @, for example name@college.edu."),
    ("email", "priya@college.", "Check the part after the @, for example name@college.edu."),
])
def test_each_mistake_is_explained_in_plain_words(platform, field, value, message):
    detail = sign_in(platform, assessment(platform), **{field: value}).json()["detail"]
    assert [(d["loc"][-1], d["type"], d["msg"]) for d in detail] == [(field, field, message)]


def test_a_ten_digit_mobile_number_is_accepted(platform):
    # The case reported from testing: a plain 10-digit number must sign in.
    assert sign_in(platform, assessment(platform), phone="9876543210", email="priya.nair@college.edu").status_code == 200


def test_returning_candidate_without_details_gets_them_and_stored_details_are_never_overwritten(platform):
    value = assessment(platform)
    candidate, attempt, body = join(platform, value)
    with platform.db.sessions.begin() as db:  # an attempt that began before contact details were collected
        stored = db.scalar(select(Candidate))
        stored.phone = stored.email = ""
    candidate.post(PREFIX + "/logout")
    assert candidate.post(PREFIX + "/candidate/join", json={**body, "phone": "9000000001", "email": "first@example.edu"}).status_code == 200
    with platform.db.sessions() as db:
        stored = db.scalar(select(Candidate))
        assert (stored.phone, stored.email) == ("9000000001", "first@example.edu")
    candidate.post(PREFIX + "/logout")
    assert candidate.post(PREFIX + "/candidate/join", json={**body, "phone": "9000000002", "email": "second@example.edu"}).status_code == 200
    with platform.db.sessions() as db:
        stored = db.scalar(select(Candidate))
        assert (stored.phone, stored.email) == ("9000000001", "first@example.edu")


def test_existing_database_gains_the_contact_columns_without_losing_candidates(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'before.db').as_posix()}")
    database.initialize()
    with database.sessions.begin() as db:
        old = Assessment(title="Before contact details", join_code="OLD12345", sets=[])
        db.add(old)
        db.flush()
        db.add(Candidate(assessment_id=old.id, roll_number="R1", name="Early Candidate", course="B.Tech", pin_hash="x",
                         set_name="Set A", deadline=now() + 60))
    with database.engine.begin() as connection:  # the schema of a release that predates the two columns
        connection.execute(text("ALTER TABLE platform_candidates DROP COLUMN phone"))
        connection.execute(text("ALTER TABLE platform_candidates DROP COLUMN email"))
    database.initialize()
    columns = {column["name"] for column in inspect(database.engine).get_columns("platform_candidates")}
    assert {"phone", "email"} <= columns
    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT name, phone, email FROM platform_candidates")).all() == [("Early Candidate", "", "")]
    database.initialize()  # running it again changes nothing
    database.close()


# ---------------------------------------------------------------- deleting an assessment

def counts(platform, assessment_id, candidate_ids):
    """Rows recorded under one assessment, by table."""
    with platform.db.sessions() as db:
        ids = list(candidate_ids)
        return {
            "assessment": db.scalar(select(func.count()).select_from(Assessment).where(Assessment.id == assessment_id)),
            "candidates": db.scalar(select(func.count()).select_from(Candidate).where(Candidate.assessment_id == assessment_id)),
            "submissions": db.scalar(select(func.count()).select_from(Submission).where(Submission.assessment_id == assessment_id)),
            "choices": db.scalar(select(func.count()).select_from(ResponseChoice).where(ResponseChoice.candidate_id.in_(ids))),
            "drafts": db.scalar(select(func.count()).select_from(Draft).where(Draft.candidate_id.in_(ids))),
            "events": db.scalar(select(func.count()).select_from(IntegrityEvent).where(IntegrityEvent.candidate_id.in_(ids))),
            "media": db.scalar(select(func.count()).select_from(ProctorMedia).where(ProctorMedia.assessment_id == assessment_id)),
            "snapshots": db.scalar(select(func.count()).select_from(ProblemSnapshot).where(ProblemSnapshot.assessment_id == assessment_id)),
            "sessions": db.scalar(select(func.count()).select_from(LoginSession).where(LoginSession.role == "candidate",
                                                                                         LoginSession.subject_id.in_(ids))),
        }


def test_deleting_a_draft_assessment_removes_it_and_is_audited(platform):
    value = assessment(platform, publish=False, title="Mistaken draft")
    anonymous = TestClient(platform.app)
    assert anonymous.delete(PREFIX + f"/admin/assessments/{value['id']}").status_code == 401
    response = platform.admin.delete(PREFIX + f"/admin/assessments/{value['id']}")
    assert response.status_code == 200 and response.json() == {"deleted": True, "candidates": 0, "photos": 0}
    assert platform.admin.get(PREFIX + f"/admin/assessments/{value['id']}").status_code == 404
    assert value["id"] not in [a["id"] for a in platform.admin.get(PREFIX + "/admin/assessments").json()]
    assert platform.admin.delete(PREFIX + f"/admin/assessments/{value['id']}").status_code == 404
    with platform.db.sessions() as db:
        entry = db.scalar(select(Audit).where(Audit.action == "assessment.delete"))
        assert entry.subject_id == value["id"] and "Mistaken draft" in entry.detail


def test_deleting_removes_everything_recorded_under_it_and_nothing_else(platform, tmp_path, monkeypatch):
    root = tmp_path / "media"
    monkeypatch.setenv("CODZO_MEDIA_DIR", str(root))
    target = assessment(platform, title="To delete")
    other = assessment(platform, title="To keep", join_code="KEEP-ME")
    people = []
    for assessment_value, roll in ((target, "T1"), (target, "T2"), (other, "K1")):
        client, attempt, _ = join(platform, assessment_value, roll=roll)
        assert submit(client, key=f"request-{roll}-0001").status_code == 202
        assert client.put(PREFIX + "/candidate/problems/two-sum/draft",
                          json={"language": "python", "code": "x = 1", "revision": 0}).status_code == 200
        assert client.post(PREFIX + "/candidate/events", json={"kind": "visibility_hidden", "detail": "Tab changed"}).status_code == 201
        with platform.db.sessions.begin() as db:  # a stored snapshot, as the proctoring upload would leave
            relative = Path(assessment_value["id"]) / attempt["id"] / "snapshot-camera.jpg"
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_bytes(b"\xff\xd8photo\xff\xd9")
            db.add(ProctorMedia(candidate_id=attempt["id"], assessment_id=assessment_value["id"], kind="camera", path=str(relative), size=9))
        people.append((assessment_value["id"], attempt["id"], client, relative))
    target_candidates = [attempt for owner, attempt, _, _ in people if owner == target["id"]]
    kept_candidates = [attempt for owner, attempt, _, _ in people if owner == other["id"]]
    before = counts(platform, target["id"], target_candidates)
    assert all(before[key] >= 1 for key in before), before
    kept_before = counts(platform, other["id"], kept_candidates)

    assert platform.admin.post(PREFIX + f"/admin/assessments/{target['id']}/close").status_code == 200
    response = platform.admin.delete(PREFIX + f"/admin/assessments/{target['id']}")
    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": True, "candidates": 2, "photos": 2}

    assert set(counts(platform, target["id"], target_candidates).values()) == {0}
    assert counts(platform, other["id"], kept_candidates) == kept_before  # the other assessment is untouched
    with platform.db.sessions() as db:
        assert db.scalar(select(func.count()).select_from(AptitudeAnswer)) == 0
    for owner, attempt, client, relative in people:
        if owner == target["id"]:
            assert not (root / relative).exists() and not (root / owner).exists()  # photos and their folders are gone
            assert client.get(PREFIX + "/candidate/attempt").status_code == 401  # and so is the candidate's session
        else:
            assert (root / relative).exists()
            assert client.get(PREFIX + "/candidate/attempt").status_code == 200
    with platform.db.sessions() as db:
        entry = db.scalar(select(Audit).where(Audit.action == "assessment.delete"))
        assert entry.subject_id == target["id"] and "2 candidates" in entry.detail and "2 photos" in entry.detail


def test_deleting_is_refused_while_candidates_are_taking_the_assessment(platform):
    value = assessment(platform)
    _, attempt, _ = join(platform, value)
    refused = platform.admin.delete(PREFIX + f"/admin/assessments/{value['id']}")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This assessment is live. Close it first, then delete it."
    assert counts(platform, value["id"], [attempt["id"]])["assessment"] == 1
    # Closing ends the attempts; after that the assessment can go.
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/close").status_code == 200
    assert platform.admin.delete(PREFIX + f"/admin/assessments/{value['id']}").status_code == 200
    assert set(counts(platform, value["id"], [attempt["id"]]).values()) == {0}


@pytest.mark.parametrize("case", ["everyone finished", "nobody joined", "opens later", "reopened"])
def test_a_live_assessment_is_never_deleted_until_it_is_closed(platform, case):
    # Live means published, whoever is (or isn't) taking it: its access code and invitation links are out.
    value = assessment(platform, **({"starts_at": time.time() + 3600} if case == "opens later" else {}))
    path = PREFIX + f"/admin/assessments/{value['id']}"
    candidates = []
    if case == "everyone finished":
        client, attempt, _ = join(platform, value)
        finished = client.post(PREFIX + "/candidate/finalize")
        assert finished.status_code == 200 and finished.json()["status"] == "completed"
        candidates.append(attempt["id"])
    if case == "reopened":
        assert platform.admin.post(path + "/close").status_code == 200
        assert platform.admin.post(path + "/reopen", json={}).status_code == 200
    refused = platform.admin.delete(path)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This assessment is live. Close it first, then delete it."
    assert platform.admin.get(path).json()["status"] == "published"
    assert counts(platform, value["id"], candidates)["assessment"] == 1
    with platform.db.sessions() as db:
        assert db.scalar(select(Audit).where(Audit.action == "assessment.delete")) is None
    assert platform.admin.post(path + "/close").status_code == 200
    assert platform.admin.delete(path).status_code == 200
    assert set(counts(platform, value["id"], candidates).values()) == {0}
