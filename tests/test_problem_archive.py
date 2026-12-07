"""Archiving and deleting coding test library problems (as in the aptitude and technical bank)."""
from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.platform.database import Audit, ImportedProblem, ProblemEdit, ProblemState
from test_platform import PREFIX, assessment, join, platform, submit  # noqa: F401  (fixture)

EXAMPLE_PACK = json.loads(open("docs/problem-import-example.json", encoding="utf-8").read())


def ids(platform, archived=False):
    response = platform.admin.get(PREFIX + "/admin/problems" + ("?archived=true" if archived else ""))
    assert response.status_code == 200, response.text
    return [p["id"] for p in response.json()]


def act(platform, problem_id, action, status=200):
    response = platform.admin.post(PREFIX + f"/admin/problems/{problem_id}/{action}")
    assert response.status_code == status, response.text
    return response.json()


def delete(client, problem_id):
    return client.delete(PREFIX + f"/admin/problems/{problem_id}")


def import_pack(platform, problem_id="archive-sum-v1"):
    pack = {**copy.deepcopy(EXAMPLE_PACK), "id": problem_id, "title": "Archive sum"}
    response = platform.admin.post(PREFIX + "/admin/problems/import", content=json.dumps(pack))
    assert response.status_code == 201, response.text
    return pack


def test_archive_moves_a_problem_to_the_archived_list_and_restore_brings_it_back(platform):
    active = ids(platform)
    assert "two-sum" in active and ids(platform, archived=True) == []
    assert act(platform, "two-sum", "archive")["archived"] is True
    assert "two-sum" not in ids(platform) and ids(platform, archived=True) == ["two-sum"]
    listed = platform.admin.get(PREFIX + "/admin/problems?archived=true").json()[0]
    assert listed["archived"] is True and listed["title"] == "Two Sum"
    # Still viewable in the problem studio while archived.
    assert platform.admin.get(PREFIX + "/admin/problems/two-sum/studio").status_code == 200
    assert act(platform, "two-sum", "restore")["archived"] is False
    assert ids(platform) == active and ids(platform, archived=True) == []
    assert act(platform, "no-such-problem", "archive", status=404)


def test_only_an_archived_problem_can_be_deleted_by_an_administrator(platform):
    refused = delete(platform.admin, "two-sum")
    assert refused.status_code == 409 and "Archive the problem first" in refused.json()["detail"]
    act(platform, "two-sum", "archive")
    assert delete(TestClient(platform.app), "two-sum").status_code == 401
    assert delete(platform.admin, "two-sum").status_code == 200
    assert "two-sum" not in ids(platform) + ids(platform, archived=True)
    for path in ("/admin/problems/two-sum", "/admin/problems/two-sum/studio"):
        assert platform.admin.get(PREFIX + path).status_code == 404
    assert act(platform, "two-sum", "restore", status=404)
    assert delete(platform.admin, "two-sum").status_code == 404
    with platform.db.sessions() as db:
        entry = db.scalar(select(Audit).where(Audit.action == "problem.delete"))
        assert entry.subject_id == "two-sum" and entry.detail == "Two Sum"
        # A built-in problem is installed code: it stays remembered as deleted.
        assert db.get(ProblemState, "two-sum").deleted_at is not None
    # Its ID cannot be reused by an import (it is still installed).
    pack = {**copy.deepcopy(EXAMPLE_PACK), "id": "two-sum"}
    reused = platform.admin.post(PREFIX + "/admin/problems/import", content=json.dumps(pack))
    assert reused.status_code == 409 and "deleted built-in" in reused.json()["detail"]
    # A draft cannot pick it any more.
    body = {"title": "After deletion", "duration_minutes": 60, "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}]}
    assert platform.admin.post(PREFIX + "/admin/assessments", json=body).status_code == 404


def test_deleting_an_imported_problem_removes_its_pack_and_studio_edit(platform):
    import_pack(platform)
    with platform.db.sessions.begin() as db:
        pack = db.get(ImportedProblem, "archive-sum-v1").payload
        db.add(ProblemEdit(problem_id="archive-sum-v1", payload=pack, revision=1))
    act(platform, "archive-sum-v1", "archive")
    assert delete(platform.admin, "archive-sum-v1").status_code == 200
    with platform.db.sessions() as db:
        assert db.get(ImportedProblem, "archive-sum-v1") is None
        assert db.get(ProblemEdit, "archive-sum-v1") is None
        assert db.get(ProblemState, "archive-sum-v1") is None
    # The ID is free again, and a new import starts active.
    import_pack(platform)
    assert "archive-sum-v1" in ids(platform)


def test_a_problem_a_draft_still_uses_cannot_be_deleted_and_cannot_be_published_while_archived(platform):
    draft = assessment(platform, publish=False, title="Draft that uses it")
    act(platform, "two-sum", "archive")
    blocked = platform.admin.post(PREFIX + f"/admin/assessments/{draft['id']}/publish")
    assert blocked.status_code == 422 and 'Restore or remove the archived problem "Two Sum"' in blocked.json()["detail"]
    refused = delete(platform.admin, "two-sum")
    assert refused.status_code == 409
    assert "“Draft that uses it”" in refused.json()["detail"] and "Remove it there" in refused.json()["detail"]
    with platform.db.sessions() as db:
        assert db.get(ProblemState, "two-sum").deleted_at is None
    # Saving the draft still works while the problem is archived (as for aptitude questions).
    body = platform.admin.get(PREFIX + f"/admin/assessments/{draft['id']}").json()
    update = {k: body[k] for k in ("title", "duration_minutes", "sets", "revision")}
    assert platform.admin.put(PREFIX + f"/admin/assessments/{draft['id']}", json=update).status_code == 200
    # Once the draft is gone, the problem can go too.
    assert platform.admin.delete(PREFIX + f"/admin/assessments/{draft['id']}").status_code == 200
    assert delete(platform.admin, "two-sum").status_code == 200


def test_deleting_leaves_published_assessments_candidates_and_scores_untouched(platform):
    published = assessment(platform)
    client, attempt, _ = join(platform, published)
    before = client.get(PREFIX + "/candidate/problems/two-sum").json()
    assert submit(client).status_code == 202
    report_before = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()

    act(platform, "two-sum", "archive")
    assert delete(platform.admin, "two-sum").status_code == 200

    # The candidate keeps working on the published copy.
    assert client.get(PREFIX + "/candidate/problems/two-sum").json() == before
    assert submit(client, key="request-0002").status_code == 202
    report_after = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report_after["candidate"]["max_score"] == report_before["candidate"]["max_score"]
    # The candidate's paper still lists the problem by name, from the published copy.
    paper = client.get(PREFIX + "/candidate/attempt").json()
    assert [(p["id"], p["title"]) for p in paper["set"]["problems"]] == [("two-sum", "Two Sum")]
    assert platform.admin.get(PREFIX + f"/admin/assessments/{published['id']}").status_code == 200


@pytest.mark.parametrize("archived", [False, True])
def test_other_problems_are_unaffected(platform, archived):
    others = [i for i in ids(platform) if i != "two-sum"]
    act(platform, "two-sum", "archive")
    if archived:
        delete(platform.admin, "two-sum")
    assert ids(platform) == others
    assert platform.admin.get(PREFIX + f"/admin/problems/{others[0]}").status_code == 200
