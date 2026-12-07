"""Deleting an archived question from the aptitude and technical bank."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.platform.database import Audit, AptitudeQuestion
from test_platform import PREFIX, join, platform  # noqa: F401  (fixture)
from test_rounds import answer, bank, paper, question, rounds_assessment, start


def delete(client, q):
    return client.delete(PREFIX + f"/admin/aptitude/questions/{q['id']}")


def archive(platform, q, action="archive"):
    response = platform.admin.post(PREFIX + f"/admin/aptitude/questions/{q['id']}/{action}")
    assert response.status_code == 200, response.text
    return response.json()


def test_only_an_archived_question_can_be_deleted_by_an_administrator(platform):
    q = question(platform, prompt="What is 9 x 9?", options=["72", "81", "90", "99"], correct_index=1)
    refused = delete(platform.admin, q)
    assert refused.status_code == 409 and "Archive the question first" in refused.json()["detail"]
    archive(platform, q)
    assert delete(TestClient(platform.app), q).status_code == 401
    assert delete(platform.admin, q).status_code == 200
    assert platform.admin.get(PREFIX + f"/admin/aptitude/questions/{q['id']}").status_code == 404
    assert platform.admin.get(PREFIX + "/admin/aptitude/questions?archived=true").json() == []
    assert delete(platform.admin, q).status_code == 404
    with platform.db.sessions() as db:
        entry = db.scalar(select(Audit).where(Audit.action == "aptitude.delete"))
        assert entry.subject_id == q["id"] and "9 x 9" in entry.detail


def test_archive_and_restore_still_work_as_before(platform):
    q = question(platform)
    assert archive(platform, q)["archived"] is True
    assert [r["id"] for r in platform.admin.get(PREFIX + "/admin/aptitude/questions?archived=true").json()] == [q["id"]]
    assert archive(platform, q, "restore")["archived"] is False
    assert [r["id"] for r in platform.admin.get(PREFIX + "/admin/aptitude/questions").json()] == [q["id"]]


@pytest.mark.parametrize("shared", [True, False], ids=["shared list", "per-set list"])
def test_a_question_a_draft_still_uses_cannot_be_deleted(platform, shared):
    questions = bank(platform, count=2)
    draft = rounds_assessment(platform, questions=questions, coding=False, shared=shared, publish=False, title="Draft that uses it")
    archive(platform, questions[0])
    refused = delete(platform.admin, questions[0])
    assert refused.status_code == 409
    assert "“Draft that uses it”" in refused.json()["detail"] and "Remove it there" in refused.json()["detail"]
    with platform.db.sessions() as db:
        assert db.get(AptitudeQuestion, questions[0]["id"]) is not None
    # Once the draft is gone, the question can go too.
    assert platform.admin.delete(PREFIX + f"/admin/assessments/{draft['id']}").status_code == 200
    assert delete(platform.admin, questions[0]).status_code == 200


def test_a_question_left_in_a_drafts_unused_list_still_blocks_deletion(platform):
    # A draft that switched to "same questions for every set" can still hold per-set entries;
    # saving the draft checks both lists, so the question must stay.
    questions = bank(platform, count=2)
    draft = rounds_assessment(platform, questions=questions, coding=False, shared=True, publish=False, title="Switched draft")
    body = platform.admin.get(PREFIX + f"/admin/assessments/{draft['id']}").json()
    for test_set in body["sets"]:
        test_set["aptitude"] = [{"question_id": questions[1]["id"], "marks": 1}]
    update = {k: body[k] for k in ("title", "duration_minutes", "sets", "rounds", "proctoring", "ready_page", "revision")}
    assert platform.admin.put(PREFIX + f"/admin/assessments/{draft['id']}", json=update).status_code == 200
    archive(platform, questions[1])
    assert delete(platform.admin, questions[1]).status_code == 409


def test_deleting_leaves_published_assessments_answers_and_scores_untouched(platform):
    questions = bank(platform, count=4)
    published = rounds_assessment(platform, questions=questions, coding=False)
    client, attempt, _ = join(platform, published)
    assert start(client).status_code == 200
    before = paper(client)
    first = before["questions"][0]
    assert answer(client, first, 0).status_code == 200
    report_before = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()

    target = next(q for q in questions if q["id"] == first["id"])
    archive(platform, target)
    assert delete(platform.admin, target).status_code == 200

    # The candidate's paper is the published copy: same questions, same answer saved.
    after = paper(client)
    assert [q["id"] for q in after["questions"]] == [q["id"] for q in before["questions"]]
    assert after["questions"][0]["answer"] == first["options"][0]["key"]
    assert answer(client, after["questions"][0], 1).status_code == 200  # still answerable
    # The administrator's view of the attempt is unchanged.
    report_after = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report_after["candidate"]["aptitude_questions"] == report_before["candidate"]["aptitude_questions"] == 4
    assert [q["id"] for q in report_after["aptitude"]["questions"]] == [q["id"] for q in report_before["aptitude"]["questions"]]
    # And a new published assessment can still be built from the rest of the bank.
    rounds_assessment(platform, questions=[q for q in questions if q["id"] != target["id"]], coding=False, title="Next drive")
