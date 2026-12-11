from concurrent.futures import ThreadPoolExecutor
from itertools import product
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, insert, select

from codzo.platform import assessment_copy
from codzo.platform.database import Assessment, AssessmentCopyRequest, Audit, Invitation, OutboundEmail, ProblemSnapshot
from test_invitations import STUDENTS, csv_bytes, invite_only, panel, try_join, upload, url
from test_platform import PREFIX, assessment, platform  # noqa: F401
from test_rounds import bank, rounds_assessment


def choices(source, **changes):
    return {"title": "Batch 2", "request_id": uuid4().hex, "source_revision": source["revision"], **changes}


def duplicate(platform, source, body, status=201):
    response = platform.admin.post(url(source, "/copy"), json=body)
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("settings,questions,students", list(product([False, True], repeat=3)))
def test_choices_are_independent(platform, settings, questions, students):
    source = rounds_assessment(platform, questions=bank(platform), shared=False, publish=False, ends_at=2200000000,
                               description="Batch 1 description", instructions="Source rules")
    upload(platform, source, csv_bytes(*STUDENTS))
    assert platform.admin.put(url(source, "/invitation-message"), json={"subject": "For {name}", "body": "Go to {link}"}).is_success
    source = platform.admin.post(url(source, "/publish"), json={"access": "invite_only"}).json()
    result = duplicate(platform, source, choices(source, settings=settings, questions=questions, students=students))
    assert result["title"] == "Batch 2" and result["id"] != source["id"] and result["join_code"] != source["join_code"]
    assert (result["status"], result["revision"], result["ends_at"], result["candidate_count"]) == ("draft", 1, None, 0)
    assert result["description"] == (source["description"] if settings else "")
    assert result["instructions"] == (source["instructions"] if settings else assessment_copy.DEFAULTS["instructions"])
    for key in ("duration_minutes", "ready_page", "proctoring"):
        assert result[key] == (source if settings else assessment_copy.DEFAULTS)[key]
    assert result["access"] == ("invite_only" if settings else "open")
    assert len(result["sets"]) == (2 if settings or questions else 3)
    assert result["rounds"]["aptitude"]["negative_marking"] == (0.25 if settings else 0)
    if questions:
        assert result["sets"] == source["sets"]
        assert not result["rounds"]["aptitude"]["same_for_all_sets"]
    else:
        assert all(not s["aptitude"] and not s["problems"] for s in result["sets"])
    people = panel(platform, result)
    assert people["counts"]["not_sent"] == result["invited_count"] == (3 if students else 0)
    assert people["message"]["is_default"] is (not settings)
    assert people["queue"]["pending"] == 0
    assert platform.admin.get(url(source)).json() == source


def test_contacts_start_fresh_and_both_codes_reach_independent_attempts(platform):
    source = invite_only(platform)
    _, joined = try_join(platform, source)
    assert joined.is_success
    with platform.db.sessions.begin() as db:
        for student in db.scalars(select(Invitation)):
            student.email_status, student.emails_sent, student.email_error, student.email_sent_at = "sent", 2, "old error", 10
    result = duplicate(platform, source, choices(source, questions=True, students=True))
    assert result["rounds"] == {} and result["sets"] == source["sets"]
    people = panel(platform, result)
    assert all(not i["joined"] and i["joined_at"] is None and i["email_status"] == "not_sent"
               and i["emails_sent"] == 0 and not i["email_error"] and i["email_sent_at"] is None for i in people["invitations"])
    assert {i["id"] for i in people["invitations"]}.isdisjoint(i["id"] for i in panel(platform, source)["invitations"])
    assert try_join(platform, result)[1].status_code == 409
    with platform.db.sessions() as db:
        assert db.scalar(select(ProblemSnapshot).where(ProblemSnapshot.assessment_id == result["id"])) is None
        assert db.scalar(select(OutboundEmail)) is None
    assert platform.admin.post(url(result, "/publish")).is_success
    assert try_join(platform, result)[1].is_success
    assert panel(platform, source)["counts"]["joined"] == panel(platform, result)["counts"]["joined"] == 1


@pytest.mark.parametrize("status", ["draft", "published", "closed", "archived"])
def test_source_status_and_deletion(platform, status):
    source = assessment(platform, publish=status != "draft")
    for action in (["close", "archive"] if status == "archived" else ["close"] if status == "closed" else []):
        source = platform.admin.post(url(source, "/" + action)).json()
    request = choices(source, questions=True)
    result = duplicate(platform, source, request)
    if status == "published":  # A live assessment is closed before it can be deleted.
        assert platform.admin.delete(url(source)).status_code == 409
        assert platform.admin.post(url(source, "/close")).is_success
    assert platform.admin.delete(url(source)).is_success
    assert duplicate(platform, source, request)["id"] == result["id"]
    duplicate(platform, source, choices(source), 404)
    assert platform.admin.post(url(result, "/publish")).is_success
    assert platform.admin.post(url(result, "/close")).is_success
    assert platform.admin.delete(url(result)).is_success
    duplicate(platform, source, request, 410)


def test_concurrent_retries_and_code_collision(platform, monkeypatch):
    source = assessment(platform, join_code="ABCDEF01")
    responses = iter(["abcdef01", "aa000001", "aa000002"])
    monkeypatch.setattr(assessment_copy.secrets, "token_hex", lambda length: next(responses))
    request = choices(source)
    with ThreadPoolExecutor(2) as threads:
        a, b = list(threads.map(lambda _: duplicate(platform, source, request), range(2)))
    assert a["id"] == b["id"] and a["join_code"] == "AA000001"
    second = duplicate(platform, source, choices(source))
    assert second["join_code"] == "AA000002"
    duplicate(platform, source, {**request, "title": "Another batch"}, 409)
    monkeypatch.setattr(assessment_copy.secrets, "token_hex", lambda length: "abcdef01")
    duplicate(platform, source, choices(source), 503)
    with platform.db.sessions() as db:
        assert db.scalar(select(func.count()).select_from(AssessmentCopyRequest)) == 2
        assert db.scalar(select(func.count()).select_from(Assessment)) == 3
        assert db.scalar(select(func.count()).select_from(Audit).where(Audit.action == "assessment.copy")) == 2


def test_failed_roster_copy_rolls_back_and_can_retry(platform):
    source = invite_only(platform)
    request = choices(source, students=True)

    def interrupt_receipt(db, context, instances):
        if any(isinstance(item, AssessmentCopyRequest) for item in db.new):
            raise RuntimeError("interrupted copy")

    event.listen(platform.db.sessions, "before_flush", interrupt_receipt)
    try:
        with pytest.raises(RuntimeError, match="interrupted copy"):
            platform.admin.post(url(source, "/copy"), json=request)
    finally:
        event.remove(platform.db.sessions, "before_flush", interrupt_receipt)
    with platform.db.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Assessment)) == 1
        assert db.scalar(select(func.count()).select_from(Invitation)) == 3
    assert duplicate(platform, source, request)["invited_count"] == 3


def test_shared_questions_review_only_the_list_that_will_be_copied(platform):
    questions = bank(platform, 3)
    source = rounds_assessment(platform, questions=questions)
    correction = {"action": "set_answer", "correct_index": 0, "reason": "The original key was wrong"}
    assert platform.admin.put(url(source, "/aptitude-key/" + questions[0]["id"]), json=correction).is_success
    assert platform.admin.post(PREFIX + "/admin/problems/two-sum/archive").is_success
    assert platform.admin.delete(PREFIX + "/admin/problems/two-sum").is_success
    with platform.db.sessions.begin() as db:
        row = db.get(Assessment, source["id"])
        row.sets = [*row.sets, {**row.sets[1], "name": "Set C"}]  # Pre-exclusivity published assessment.
    request = choices(source, questions=True)
    review = duplicate(platform, source, request, 409)["detail"]
    assert review["kind"] == "question_review"
    assert {(i["set"], i["id"]) for i in review["issues"]} == {
        ("Set A", "two-sum"), ("Set C", "valid-parentheses"), ("All sets", questions[0]["id"])}
    assert platform.admin.post(PREFIX + "/admin/problems/valid-parentheses/archive").is_success
    fresh = duplicate(platform, source, {**request, "reviewed": review["reviewed"]}, 409)["detail"]
    result = duplicate(platform, source, {**request, "reviewed": fresh["reviewed"]})
    assert all(s["problems"] == [] for s in result["sets"])
    assert "key_overrides" not in result["rounds"]["aptitude"]
    assert result["rounds"]["aptitude"]["questions"] == source["rounds"]["aptitude"]["questions"]
    empty = duplicate(platform, source, choices(source))
    assert empty["rounds"]["aptitude"]["questions"] == []
    assert platform.admin.post(url(empty, "/publish")).status_code == 422


def test_access_staleness_empty_sets_and_large_roster(platform):
    source = platform.admin.post(PREFIX + "/admin/assessments", json={"title": "Empty draft"}).json()
    path = url(source, "/copy")
    assert TestClient(platform.app).post(path, json=choices(source)).status_code in (401, 403)
    assert platform.admin.post(path, json=choices(source, join_code="REUSE")).status_code == 422
    duplicate(platform, source, choices(source, source_revision=50), 409)
    stale = duplicate(platform, source, choices(source, expected_access="invite_only"), 409)
    assert stale["detail"]["kind"] == "stale_source"
    stale = duplicate(platform, source, choices(source, students=True, expected_invited_count=1), 409)
    assert stale["detail"]["kind"] == "stale_source"
    with platform.db.sessions.begin() as db:
        db.execute(insert(Invitation), [{"name": "Student", "email": f"student{i}@example.edu", "assessment_id": source["id"]}
                                        for i in range(5000)])
    draft = duplicate(platform, source, choices(source, students=True))
    assert draft["invited_count"] == 5000
    assert draft["sets"] == [{"name": "Set A", "problems": [], "aptitude": []}]
    assert platform.admin.delete(url(draft)).is_success
    assert platform.admin.get(url(source)).json()["invited_count"] == 5000
