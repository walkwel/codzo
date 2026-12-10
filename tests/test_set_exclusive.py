"""Within one assessment, a coding problem or an aptitude question belongs to one set only.

The aptitude rule does not apply when every set shares one aptitude list. Published assessments
cannot change, so they are never re-checked.
"""
from __future__ import annotations

from codzo.platform.database import Assessment
from test_platform import PREFIX, assessment, join, platform  # noqa: F401  (fixture)
from test_rounds import STRICT, bank


def problems(*ids, points=50):
    return [{"problem_id": problem_id, "points": points} for problem_id in ids]


def marks(questions):
    return [{"question_id": q["id"], "marks": 1} for q in questions]


def body(sets, *, aptitude=None, coding=True, **overrides):
    value = {"title": "One set per question", "duration_minutes": 120, "sets": sets, **overrides}
    if aptitude is not None or not coding:
        value["rounds"] = {"aptitude": {"enabled": True, "duration_minutes": 30, **(aptitude or {})},
                           "coding": {"enabled": coding, "duration_minutes": 60}}
        value["proctoring"] = STRICT
    return value


def create(platform, value):
    return platform.admin.post(PREFIX + "/admin/assessments", json=value)


def store_sets(platform, assessment_id, sets):
    """Write sets straight to the database, as a draft saved before the rule would hold them."""
    with platform.db.sessions() as db:
        row = db.get(Assessment, assessment_id)
        row.sets = sets
        db.commit()


def test_a_coding_problem_in_two_sets_is_refused_and_names_the_problem_and_the_sets(platform):
    response = create(platform, body([{"name": "Set A", "problems": problems("two-sum", "valid-parentheses")},
                                      {"name": "Set B", "problems": problems("two-sum", "group-anagrams")}]))
    assert response.status_code == 422
    assert ("Each coding problem can be in only one set: two-sum is in more than one set (Set A and Set B)."
            in response.text)

    many = create(platform, body([{"name": f"Set {n}", "problems": problems("two-sum", "valid-parentheses", "group-anagrams", "number-of-islands", points=25)}
                                  for n in "ABC"]))
    assert many.status_code == 422
    assert "group-anagrams, number-of-islands, two-sum and 1 more are in more than one set (Set A, Set B and Set C)." in many.text

    separate = create(platform, body([{"name": "Set A", "problems": problems("two-sum", "valid-parentheses")},
                                      {"name": "Set B", "problems": problems("group-anagrams", "number-of-islands")}]))
    assert separate.status_code == 201, separate.text


def test_an_aptitude_question_in_two_sets_own_lists_is_refused(platform):
    questions = bank(platform, 4)
    sets = [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": marks(questions[:2])},
            {"name": "Set B", "problems": problems("valid-parentheses", points=100), "aptitude": marks(questions[1:3])}]
    response = create(platform, body(sets, aptitude={}))
    assert response.status_code == 422
    assert ("Each aptitude question can be in only one set: 1 aptitude question is in more than one set (Set A and Set B). "
            "Keep each in one set, or use the same aptitude questions for every set." in response.text)

    sets[1]["aptitude"] = marks(questions[2:])
    assert create(platform, body(sets, aptitude={})).status_code == 201


def test_a_shared_aptitude_list_or_a_round_that_is_off_is_not_checked(platform):
    questions = bank(platform, 3)
    one_list = body([{"name": "Set A", "problems": problems("two-sum", points=100)},
                     {"name": "Set B", "problems": problems("valid-parentheses", points=100)}],
                    aptitude={"same_for_all_sets": True, "questions": marks(questions)})
    assert create(platform, one_list).status_code == 201, "one shared list: everyone gets the same questions"

    # The coding rule still applies when the aptitude list is shared.
    one_list["sets"][1]["problems"] = problems("two-sum", points=100)
    assert "Each coding problem can be in only one set" in create(platform, one_list).text

    # A round that is off is not checked: its lists are not used.
    off = body([{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": marks(questions)},
                {"name": "Set B", "problems": problems("valid-parentheses", points=100), "aptitude": marks(questions)}],
               aptitude={"enabled": False})
    assert create(platform, off).status_code == 201
    no_coding = body([{"name": "Set A", "problems": problems("two-sum"), "aptitude": marks(questions[:1])},
                      {"name": "Set B", "problems": problems("two-sum"), "aptitude": marks(questions[1:2])}],
                     aptitude={}, coding=False)
    assert create(platform, no_coding).status_code == 201

    single = create(platform, body([{"name": "Set A", "problems": problems("two-sum", "valid-parentheses")}]))
    assert single.status_code == 201


def test_saving_a_draft_checks_the_rule_too(platform):
    draft = assessment(platform, publish=False, sets=[{"name": "Set A", "problems": problems("two-sum", points=100)},
                                                      {"name": "Set B", "problems": problems("valid-parentheses", points=100)}])
    edit = body([{"name": "Set A", "problems": problems("two-sum", points=100)},
                 {"name": "Set B", "problems": problems("two-sum", points=100)}], revision=draft["revision"])
    response = platform.admin.put(PREFIX + f"/admin/assessments/{draft['id']}", json=edit)
    assert response.status_code == 422 and "two-sum is in more than one set" in response.text
    edit["sets"][1]["problems"] = problems("group-anagrams", points=100)
    assert platform.admin.put(PREFIX + f"/admin/assessments/{draft['id']}", json=edit).status_code == 200


def test_a_draft_saved_before_the_rule_cannot_be_published_until_it_is_fixed(platform):
    questions = bank(platform, 2)
    draft = assessment(platform, publish=False, sets=[{"name": "Set A", "problems": problems("two-sum", points=100)},
                                                      {"name": "Set B", "problems": problems("valid-parentheses", points=100)}])
    store_sets(platform, draft["id"], [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": []},
                                       {"name": "Set B", "problems": problems("two-sum", points=100), "aptitude": []}])
    response = platform.admin.post(PREFIX + f"/admin/assessments/{draft['id']}/publish")
    assert response.status_code == 422
    assert "two-sum is in more than one set (Set A and Set B)" in response.json()["detail"]
    assert platform.admin.get(PREFIX + f"/admin/assessments/{draft['id']}").json()["status"] == "draft"

    # Per-set aptitude lists are checked on publish too.
    with_rounds = platform.admin.post(PREFIX + "/admin/assessments", json=body(
        [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": marks(questions[:1])},
         {"name": "Set B", "problems": problems("valid-parentheses", points=100), "aptitude": marks(questions[1:])}], aptitude={}))
    assert with_rounds.status_code == 201, with_rounds.text
    store_sets(platform, with_rounds.json()["id"],
               [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": marks(questions)},
                {"name": "Set B", "problems": problems("valid-parentheses", points=100), "aptitude": marks(questions)}])
    response = platform.admin.post(PREFIX + f"/admin/assessments/{with_rounds.json()['id']}/publish")
    assert response.status_code == 422 and "2 aptitude questions are in more than one set" in response.json()["detail"]

    store_sets(platform, draft["id"], [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": []},
                                       {"name": "Set B", "problems": problems("valid-parentheses", points=100), "aptitude": []}])
    assert platform.admin.post(PREFIX + f"/admin/assessments/{draft['id']}/publish").status_code == 200


def test_published_assessments_are_never_rechecked(platform):
    published = assessment(platform, sets=[{"name": "Set A", "problems": problems("two-sum", points=100)},
                                           {"name": "Set B", "problems": problems("valid-parentheses", points=100)}])
    # An assessment published before the rule may share a problem between sets: it keeps running.
    store_sets(platform, published["id"], [{"name": "Set A", "problems": problems("two-sum", points=100), "aptitude": []},
                                           {"name": "Set B", "problems": problems("two-sum", points=100), "aptitude": []}])
    for roll in ("23CSE101", "23CSE102"):
        client, attempt, _ = join(platform, published, roll=roll)
        assert client.get(PREFIX + "/candidate/attempt").status_code == 200
    assert platform.admin.get(PREFIX + f"/admin/assessments/{published['id']}").status_code == 200
