"""Multi-round assessments: aptitude bank, lifecycle, secure window, monitoring and resume."""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import time
import zlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.platform import attempts as lifecycle
from codzo.platform.database import AptitudeAnswer, Candidate, IntegrityEvent, Presence, Submission
from codzo.platform.security import COOKIE
from test_platform import PREFIX, join, platform  # noqa: F401  (fixture)

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
def png_bytes(width=2, height=2):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    rows = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


PNG = "data:image/png;base64," + base64.b64encode(png_bytes()).decode()
STRICT = {"lockdown": True, "grace_seconds": 15, "max_violations": 2, "camera": "required", "screen": "off",
          "snapshot_interval_seconds": 30, "block_clipboard": True, "single_monitor": True, "chromium_only": False,
          "reconnect_grace_seconds": 120, "single_session": True, "watermark": True, "seb_config_key": ""}
CLIENT = {"client_id": "browser-tab-0001", "browser": "Chrome 140", "platform": "Windows", "fullscreen": True,
          "keyboard_lock": True, "displays_extended": False, "camera_ready": True}
CONSENTS = {"rules": True, "lockdown": True, "camera": True, "screen": False}
GOOD = {"fullscreen": True, "visible": True, "focused": True, "camera": True, "displays_extended": False}


def question(platform, **overrides):
    body = {"category": "Quantitative aptitude", "difficulty": "Easy", "prompt": "What is 2 + 2?",
            "options": ["3", "4", "5", "22"], "correct_index": 1, "explanation": "Basic addition.", **overrides}
    response = platform.admin.post(PREFIX + "/admin/aptitude/questions", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def bank(platform, count=4):
    prompts = [("What is 2 + 2?", ["3", "4", "5", "22"], 1, "Quantitative aptitude"),
               ("Next in series 2, 4, 8, ?", ["10", "12", "16", "14"], 2, "Logical reasoning"),
               ("Synonym of rapid", ["Slow", "Quick", "Late", "Calm"], 1, "Verbal ability"),
               ("If all A are B and all B are C, then all A are", ["C", "not C", "D", "None of these"], 0, "Logical reasoning"),
               ("15% of 200", ["20", "25", "30", "35"], 2, "Quantitative aptitude")]
    return [question(platform, prompt=p, options=o, correct_index=c, category=cat) for p, o, c, cat in prompts[:count]]


def rounds_assessment(platform, *, questions, coding=True, aptitude=True, proctoring=None, shared=True, publish=True, **overrides):
    entries = [{"question_id": q["id"], "marks": 1} for q in questions]
    body = {"title": "Campus round with aptitude", "duration_minutes": 120,
            # Per-set lists (shared=False) split the questions: each question is in one set only.
            "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}] if coding else [], "aptitude": [] if shared else entries[::2]},
                     {"name": "Set B", "problems": [{"problem_id": "valid-parentheses", "points": 100}] if coding else [], "aptitude": [] if shared else entries[1::2]}],
            "rounds": {"aptitude": {"enabled": aptitude, "duration_minutes": 30, "same_for_all_sets": shared,
                                    "questions": entries if shared else [], "negative_marking": 0.25},
                       "coding": {"enabled": coding, "duration_minutes": 60}},
            "proctoring": {**STRICT, **(proctoring or {})}, "ready_page": {"headline": "Welcome, future engineer", "dos": ["Stay focused"]},
            **overrides}
    response = platform.admin.post(PREFIX + "/admin/assessments", json=body)
    assert response.status_code == 201, response.text
    value = response.json()
    if publish:
        response = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish")
        assert response.status_code == 200, response.text
        value = response.json()
    return value


def start(client, **client_overrides):
    return client.post(PREFIX + "/candidate/start", json={"accept": True, "consents": CONSENTS, "client": {**CLIENT, **client_overrides}})


def shift(platform, candidate_id, seconds):
    """Move the attempt's clock ``seconds`` into the past (equivalent to time passing)."""
    def back(value):
        return value - seconds if isinstance(value, (int, float)) else value
    with platform.db.sessions.begin() as db:
        c = db.get(Candidate, candidate_id)
        state = json.loads(json.dumps(c.attempt_state))
        for r in state["rounds"]:
            for key in ("started_at", "deadline", "ended_at"):
                r[key] = back(r.get(key))
        if state.get("opens_at"):
            state["opens_at"] = back(state["opens_at"])
        window = (state.get("lock") or {}).get("open")
        if window:
            window["since"], window["deadline"] = back(window["since"]), back(window["deadline"])
        if state.get("consent"):
            state["consent"]["at"] = back(state["consent"]["at"])
        c.attempt_state, c.deadline, c.started_at = state, c.deadline - seconds, c.started_at - seconds
        presence = db.get(Presence, candidate_id)
        if presence:
            presence.last_seen -= seconds


def paper(client):
    response = client.get(PREFIX + "/candidate/aptitude/paper")
    assert response.status_code == 200, response.text
    return response.json()


def answer(client, q, index):
    return client.put(PREFIX + f"/candidate/aptitude/answers/{q['id']}", json={"option": q["options"][index]["key"]})


# ---------------------------------------------------------------- bank and import

def test_question_bank_validates_options_images_and_revisions(platform):
    created = question(platform, image=PNG, tags=["addition", "Addition", " "])
    assert created["has_image"] and created["tags"] == ["addition"]
    duplicate = {"prompt": "Pick one", "options": ["A", "a ", "B", "C"], "correct_index": 0}
    assert platform.admin.post(PREFIX + "/admin/aptitude/questions", json=duplicate).status_code == 422
    damaged = bytearray(png_bytes())
    damaged[42] ^= 0xFF  # inside the IDAT data: the chunk checksum no longer matches
    for image in ["data:image/png;base64,not-base64!!", "data:image/svg+xml;base64,PHN2Zz4=",
                  "data:image/png;base64," + base64.b64encode(b"GIF89a....").decode(),
                  "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode(),
                  "data:image/png;base64," + base64.b64encode(png_bytes()[:-12]).decode(),
                  "data:image/png;base64," + base64.b64encode(bytes(damaged)).decode(),
                  "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 64).decode()]:
        bad = {"prompt": "Has image", "options": ["1", "2", "3", "4"], "correct_index": 0, "image": image}
        response = platform.admin.post(PREFIX + "/admin/aptitude/questions", json=bad)
        assert response.status_code == 422, image[:60]
    update = {"prompt": "What is 3 + 3?", "options": ["5", "6", "7", "8"], "correct_index": 1, "revision": created["revision"]}
    assert platform.admin.put(PREFIX + f"/admin/aptitude/questions/{created['id']}", json=update).status_code == 200
    assert platform.admin.put(PREFIX + f"/admin/aptitude/questions/{created['id']}", json=update).status_code == 409
    listed = platform.admin.get(PREFIX + "/admin/aptitude/questions?search=3 %2B 3").json()
    assert [q["id"] for q in listed] == [created["id"]] and "image" not in listed[0]
    assert platform.admin.post(PREFIX + f"/admin/aptitude/questions/{created['id']}/archive").json()["archived"] is True
    assert platform.admin.get(PREFIX + "/admin/aptitude/questions").json() == []
    assert TestClient(platform.app).get(PREFIX + "/admin/aptitude/questions").status_code == 401


def test_csv_and_json_import_preview_is_all_or_nothing_and_skips_duplicates(platform):
    csv_text = ("category,difficulty,question,option_a,option_b,option_c,option_d,answer,explanation,marks,tags,lock_options\n"
                "Quantitative aptitude,easy,Speed of a 150 m train passing a pole in 15 s?,30,36,40,45,B,10 m/s,1,trains,no\n"
                "Logical reasoning,Medium,\"Next: 2, 6, 12, 20, ?\",28,30,32,36,30,,2,series,yes\n")
    preview = platform.admin.post(PREFIX + "/admin/aptitude/import/preview", content=csv_text.encode()).json()
    assert preview["valid"] == 2 and preview["invalid"] == 0
    assert preview["rows"][0]["question"]["correct_index"] == 1 and preview["rows"][1]["question"]["lock_options"] is True
    broken = csv_text + "General,Easy,Missing answer,a,b,c,d,E,,1,,no\n"
    bad = platform.admin.post(PREFIX + "/admin/aptitude/import/preview", content=broken.encode()).json()
    assert bad["invalid"] == 1 and "answer" in bad["rows"][2]["errors"][0]
    assert platform.admin.post(PREFIX + "/admin/aptitude/import", content=broken.encode()).status_code == 422
    assert platform.admin.get(PREFIX + "/admin/aptitude/questions").json() == []
    assert platform.admin.post(PREFIX + "/admin/aptitude/import", content=csv_text.encode()).json()["created"] == 2
    again = platform.admin.post(PREFIX + "/admin/aptitude/import", content=csv_text.encode()).json()
    assert again == {"created": 0, "skipped_duplicates": 2, "ids": []}
    payload = json.dumps({"questions": [{"prompt": "Antonym of ancient", "options": ["Old", "Modern", "Aged", "Antique"], "answer": "Modern"}]})
    assert platform.admin.post(PREFIX + "/admin/aptitude/import", content=payload.encode()).json()["created"] == 1
    assert platform.admin.post(PREFIX + "/admin/aptitude/import/preview", content=b"{not json").status_code == 422
    template = platform.admin.get(PREFIX + "/admin/aptitude/template").json()
    assert "option_a" in template["csv"] and template["json"]["questions"]


# ---------------------------------------------------------------- assessment structure

def test_round_configuration_and_publication_rules(platform):
    questions = bank(platform, 3)
    too_long = {"title": "Too long", "duration_minutes": 40, "sets": [{"name": "Set A"}],
                "rounds": {"aptitude": {"enabled": True, "duration_minutes": 60}, "coding": {"enabled": False}}}
    assert platform.admin.post(PREFIX + "/admin/assessments", json=too_long).status_code == 422
    nothing = {**too_long, "duration_minutes": 90, "rounds": {"aptitude": {"enabled": False}, "coding": {"enabled": False}}}
    assert platform.admin.post(PREFIX + "/admin/assessments", json=nothing).status_code == 422
    written_without_coding = {**too_long, "duration_minutes": 90, "allow_written": True,
                              "rounds": {"aptitude": {"enabled": True, "duration_minutes": 30}, "coding": {"enabled": False}}}
    assert platform.admin.post(PREFIX + "/admin/assessments", json=written_without_coding).status_code == 422
    missing = {"title": "Missing question", "sets": [{"name": "Set A", "aptitude": [{"question_id": "0" * 32, "marks": 1}]}],
               "rounds": {"aptitude": {"enabled": True}, "coding": {"enabled": False}}}
    assert platform.admin.post(PREFIX + "/admin/assessments", json=missing).status_code == 404
    # Per-set lists (each question in one set) must carry equal totals.
    uneven = rounds_assessment(platform, questions=questions, coding=False, publish=False)
    others = [question(platform, prompt=f"Spare question {i}") for i in range(2)]
    sets = [{"name": "Set A", "problems": [], "aptitude": [{"question_id": q["id"], "marks": 1} for q in questions]},
            {"name": "Set B", "problems": [], "aptitude": [{"question_id": q["id"], "marks": 1} for q in others]}]
    rounds = {**uneven["rounds"], "aptitude": {**uneven["rounds"]["aptitude"], "same_for_all_sets": False, "questions": []}}
    body = {"title": uneven["title"], "duration_minutes": 120, "sets": sets, "rounds": rounds, "proctoring": STRICT, "revision": uneven["revision"]}
    assert platform.admin.put(PREFIX + f"/admin/assessments/{uneven['id']}", json=body).status_code == 200
    assert platform.admin.post(PREFIX + f"/admin/assessments/{uneven['id']}/publish").status_code == 422
    archived = rounds_assessment(platform, questions=questions, coding=False, publish=False)
    platform.admin.post(PREFIX + f"/admin/aptitude/questions/{questions[0]['id']}/archive")
    assert "archived" in platform.admin.post(PREFIX + f"/admin/assessments/{archived['id']}/publish").json()["detail"]
    platform.admin.post(PREFIX + f"/admin/aptitude/questions/{questions[0]['id']}/restore")
    value = rounds_assessment(platform, questions=questions)
    assert [r["key"] for r in value["round_plan"]] == ["aptitude", "coding"]
    assert value["total_points"] == 103  # 100 coding + 3 aptitude marks


# ---------------------------------------------------------------- candidate lifecycle

def test_join_does_not_start_timer_and_start_requires_consent(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    assert attempt["status"] == "ready" and attempt["flow"]["phase"] == "ready"
    assert attempt["set"]["problems"] == [] and attempt["round_plan"][0]["key"] == "aptitude"
    assert attempt["ready_page"]["headline"] == "Welcome, future engineer" and attempt["ready_page"]["donts"]
    assert attempt["proctoring"]["camera"] == "required" and "seb_config_key" not in attempt["proctoring"]
    assert client.get(PREFIX + "/candidate/aptitude/paper").status_code == 409
    assert client.get(PREFIX + "/candidate/problems/two-sum").status_code in {404, 409}
    assert client.post(PREFIX + "/candidate/finalize").status_code == 409
    response = client.post(PREFIX + "/candidate/start", json={"accept": True, "consents": {"rules": True}, "client": {**CLIENT, "camera_ready": False}})
    assert response.status_code == 422 and "camera" in response.json()["detail"]
    assert start(client, displays_extended=True).status_code == 422
    started = start(client).json()
    assert started["status"] == "in_progress" and started["flow"]["round"] == "aptitude"
    assert started["flow"]["round_deadline"] - started["server_time"] == pytest.approx(30 * 60, abs=5)
    assert started["deadline"] - started["server_time"] == pytest.approx(120 * 60, abs=5)
    assert start(client).json()["flow"]["round"] == "aptitude"  # idempotent


def test_paper_is_private_shuffled_per_candidate_and_answers_are_validated(platform):
    questions = bank(platform, 5)
    value = rounds_assessment(platform, questions=questions)
    first, a1, _ = join(platform, value, roll="APT001")
    second, a2, _ = join(platform, value, roll="APT002")
    start(first)
    start(second)
    one, two = paper(first), paper(second)
    raw = json.dumps(one)
    assert "correct_index" not in raw and "explanation" not in raw and "Basic addition" not in raw
    assert one["summary"] == {"total": 5, "answered": 0, "marked": 0}
    sections = [q["section"] for q in one["questions"]]
    assert sections == sorted(sections, key=sections.index)  # grouped by section
    keys_one = {o["key"] for q in one["questions"] for o in q["options"]}
    keys_two = {o["key"] for q in two["questions"] for o in q["options"]}
    assert not keys_one & keys_two  # option keys cannot be shared between candidates
    q = one["questions"][0]
    assert answer(first, q, 0).status_code == 200
    assert answer(first, q, 1).json()["answer"] == q["options"][1]["key"]
    marked = first.put(PREFIX + f"/candidate/aptitude/answers/{q['id']}", json={"marked": True}).json()
    assert marked["marked"] and marked["answer"] == q["options"][1]["key"]
    assert first.put(PREFIX + f"/candidate/aptitude/answers/{q['id']}", json={"option": two["questions"][0]["options"][0]["key"]}).status_code == 422
    assert first.put(PREFIX + "/candidate/aptitude/answers/" + "f" * 32, json={"option": "abc"}).status_code == 404
    refreshed = paper(first)
    assert refreshed["questions"][0]["answer"] == q["options"][1]["key"] and refreshed["summary"]["answered"] == 1
    assert [x["id"] for x in refreshed["questions"]] == [x["id"] for x in one["questions"]]  # stable after reload
    batch = first.post(PREFIX + "/candidate/aptitude/answers", json={"answers": [{"question_id": x["id"], "option": x["options"][0]["key"]} for x in one["questions"][1:3]]})
    assert batch.status_code == 200 and len(batch.json()["saved"]) == 2
    with platform.db.sessions() as db:
        row = db.scalar(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == a1["id"], AptitudeAnswer.question_id == q["id"]))
        assert row.changes == 2 and row.marked


def test_rounds_gate_content_transition_and_lock_previous_round(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    assert client.get(PREFIX + "/candidate/problems/two-sum").status_code == 409
    assert client.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": "python", "code": "x"}).status_code == 409
    q = paper(client)["questions"][0]
    submitted = client.post(PREFIX + "/candidate/rounds/aptitude/submit").json()
    assert submitted["flow"]["phase"] == "between" and submitted["flow"]["next_round"] == "coding"
    assert submitted["status"] == "in_progress" and submitted["set"]["problems"] == []
    assert answer(client, q, 0).status_code == 409
    assert client.get(PREFIX + "/candidate/aptitude/paper").status_code == 409
    begun = client.post(PREFIX + "/candidate/rounds/coding/begin").json()
    assert begun["flow"]["round"] == "coding" and len(begun["set"]["problems"]) == 1
    problem = begun["set"]["problems"][0]["id"]
    assert client.get(PREFIX + f"/candidate/problems/{problem}").status_code == 200
    assert client.put(PREFIX + f"/candidate/problems/{problem}/draft", json={"language": "python", "code": "pass"}).status_code == 200
    finished = client.post(PREFIX + "/candidate/finalize").json()
    assert finished["status"] == "completed"
    assert [r["status"] for r in finished["flow"]["rounds"]] == ["completed", "completed"]


def test_time_drives_rounds_without_requests(platform):
    value = rounds_assessment(platform, questions=bank(platform), proctoring={"lockdown": False})
    client, attempt, _ = join(platform, value)
    start(client)
    shift(platform, attempt["id"], 30 * 60 + 5)  # aptitude time is up
    view = client.get(PREFIX + "/candidate/attempt").json()["flow"]
    assert view["phase"] == "between" and view["rounds"][0]["end_reason"] == "time_up"
    shift(platform, attempt["id"], 61)  # transition elapsed: coding opened on its own
    state = client.get(PREFIX + "/candidate/attempt").json()
    assert state["flow"]["round"] == "coding" and state["set"]["problems"]
    # Aptitude ended 66 s ago; coding opened 60 s after that, i.e. 6 s ago.
    assert state["flow"]["round_deadline"] - state["server_time"] == pytest.approx(60 * 60 - 6, abs=3)
    shift(platform, attempt["id"], 60 * 60 + 5)
    assert client.get(PREFIX + "/candidate/attempt").json()["status"] == "expired"
    # The supervisor persists the ending (and releases written grading) on its own.
    assert lifecycle.supervise_attempts(platform.app) == 1
    with platform.db.sessions() as db:
        assert db.get(Candidate, attempt["id"]).finish_reason == "expired"


def test_answers_within_the_grace_window_after_the_aptitude_deadline_are_saved(platform):
    questions = bank(platform)
    value = rounds_assessment(platform, questions=questions, proctoring={"lockdown": False})
    client, attempt, _ = join(platform, value)
    start(client)
    items = paper(client)["questions"]
    shift(platform, attempt["id"], 30 * 60 + 0.5)  # half a second past the aptitude deadline
    # The save itself records the round as ended on time, then must still be accepted.
    assert answer(client, items[3], 2).status_code == 200
    # Another request (a heartbeat) has committed that ending before the next late answer.
    assert client.post(PREFIX + "/candidate/heartbeat", json={"client_id": CLIENT["client_id"], "secure": GOOD}).status_code == 200
    with platform.db.sessions() as db:
        ended = db.get(Candidate, attempt["id"]).attempt_state["rounds"][0]
        assert ended["end_reason"] == "time_up"
    assert answer(client, items[0], 1).status_code == 200
    batch = client.post(PREFIX + "/candidate/aptitude/answers",
                        json={"answers": [{"question_id": items[1]["id"], "option": items[1]["options"][0]["key"]}]})
    assert batch.status_code == 200, batch.text
    with platform.db.sessions() as db:
        row = db.scalar(select(AptitudeAnswer).where(AptitudeAnswer.candidate_id == attempt["id"], AptitudeAnswer.question_id == items[0]["id"]))
        assert row.choice is not None
        assert ended["ended_at"] < row.answered_at < ended["ended_at"] + lifecycle.SAVE_GRACE_SECONDS
    shift(platform, attempt["id"], 2)  # now 2.5 s past the deadline: outside the grace window
    assert answer(client, items[2], 0).status_code == 409
    flow = client.get(PREFIX + "/candidate/attempt").json()["flow"]
    assert flow["phase"] == "between" and flow["rounds"][0]["end_reason"] == "time_up"
    # When aptitude is the only round, its deadline ends the attempt and no grace applies (as before).
    only = rounds_assessment(platform, questions=questions, coding=False, proctoring={"lockdown": False})
    other, solo, _ = join(platform, only, roll="APT-ONLY-1")
    start(other)
    item = paper(other)["questions"][0]
    shift(platform, solo["id"], 30 * 60 + 0.5)
    assert answer(other, item, 0).status_code == 409


def test_overall_deadline_caps_later_rounds(platform):
    value = rounds_assessment(platform, questions=bank(platform), proctoring={"lockdown": False}, duration_minutes=70)
    client, attempt, _ = join(platform, value)
    start(client)
    shift(platform, attempt["id"], 25 * 60)
    client.post(PREFIX + "/candidate/rounds/aptitude/submit")
    begun = client.post(PREFIX + "/candidate/rounds/coding/begin").json()
    # 70 overall - 25 used = 45 minutes left, although the coding round is 60.
    assert begun["flow"]["round_deadline"] - begun["server_time"] == pytest.approx(45 * 60, abs=5)


def test_scoring_negative_marking_and_answer_key_corrections(platform):
    questions = bank(platform, 4)
    value = rounds_assessment(platform, questions=questions, coding=False)
    client, attempt, _ = join(platform, value)
    start(client)
    sheet = paper(client)["questions"]
    by_prompt = {q["prompt"]: q for q in sheet}
    texts = lambda q: [o["text"] for o in q["options"]]
    right = by_prompt["What is 2 + 2?"]
    answer(client, right, texts(right).index("4"))
    wrong = by_prompt["Synonym of rapid"]
    answer(client, wrong, texts(wrong).index("Slow"))
    client.post(PREFIX + "/candidate/finalize")
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    candidate = report["candidate"]
    assert (candidate["aptitude_score"], candidate["aptitude_max"]) == (0.75, 4.0)  # 1 - 0.25
    assert (candidate["aptitude_correct"], candidate["aptitude_wrong"], candidate["aptitude_answered"]) == (1, 1, 2)
    assert candidate["score"] == 0.75 and candidate["max_score"] == 4.0 and candidate["coding_max"] == 0
    review = report["aptitude"]
    rapid = next(q for q in review["questions"] if q["prompt"] == "Synonym of rapid")
    assert rapid["chosen_index"] == 0 and rapid["correct_index"] == 1 and not rapid["is_correct"]
    endpoint = PREFIX + f"/admin/assessments/{value['id']}/aptitude-key/{rapid['id']}"
    assert platform.admin.put(endpoint, json={"action": "set_answer", "reason": "Too short"}).status_code == 422
    assert platform.admin.put(endpoint, json={"action": "set_answer", "correct_index": 0, "reason": "Ambiguous: both accepted by panel"}).status_code == 200
    rescored = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["candidate"]
    assert rescored["aptitude_score"] == 2.0
    unanswered = next(q for q in review["questions"] if q["chosen_index"] is None)
    platform.admin.put(PREFIX + f"/admin/assessments/{value['id']}/aptitude-key/{unanswered['id']}", json={"action": "exclude", "reason": "Printed incorrectly"})
    assert platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["candidate"]["aptitude_max"] == 3.0
    stats = platform.admin.get(PREFIX + f"/admin/assessments/{value['id']}/aptitude").json()
    assert sum(item["stats"]["attempts"] for item in stats) == 2
    exported = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}").text
    assert "aptitude_score" in exported.splitlines()[0]


# ---------------------------------------------------------------- secure window

def test_breaking_signal_opens_grace_and_restore_closes_it(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    response = client.post(PREFIX + "/candidate/secure/signal", json={"kind": "fullscreen_exit", "detail": "Escape held"}).json()
    assert response["lock"]["violations"] == 1 and response["lock"]["open"]["kind"] == "fullscreen_exit"
    assert response["lock"]["open"]["deadline"] - response["server_time"] == pytest.approx(15, abs=2)
    assert client.post(PREFIX + "/candidate/secure/restore", json={"secure": {**GOOD, "fullscreen": False}}).status_code == 409
    restored = client.post(PREFIX + "/candidate/secure/restore", json={"secure": GOOD}).json()
    assert restored["lock"]["open"] is None and restored["status"] == "in_progress"
    noise = client.post(PREFIX + "/candidate/secure/signal", json={"kind": "copy_blocked", "count": 3}).json()
    assert noise["lock"]["violations"] == 1  # evidence only, not a violation
    with platform.db.sessions() as db:
        kinds = [e.kind for e in db.scalars(select(IntegrityEvent).where(IntegrityEvent.candidate_id == attempt["id"]))]
    assert {"fullscreen_exit", "lock_restored", "copy_blocked"} <= set(kinds)


def test_grace_expiry_auto_submits_even_without_a_restore_call(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    client.post(PREFIX + "/candidate/secure/signal", json={"kind": "tab_hidden"})
    shift(platform, attempt["id"], 20)  # 15 s grace + tolerance passed
    blocked = client.put(PREFIX + f"/candidate/aptitude/answers/{'0' * 32}", json={"option": None})
    assert blocked.status_code == 409
    state = client.get(PREFIX + "/candidate/attempt").json()
    assert state["status"] == "auto_submitted"
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert report["candidate"]["finish_reason"] == "auto_submitted"
    assert any(e["kind"] == "auto_submitted" and "15 seconds" in e["detail"] for e in report["events"])


def test_supervisor_enforces_grace_and_lost_connections(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    breaker, broken, _ = join(platform, value, roll="SUP001")
    silent, quiet, _ = join(platform, value, roll="SUP002")
    healthy, ok, _ = join(platform, value, roll="SUP003")
    for client in (breaker, silent, healthy):
        start(client)
    breaker.post(PREFIX + "/candidate/secure/signal", json={"kind": "window_blur"})
    shift(platform, broken["id"], 20)
    shift(platform, quiet["id"], 200)  # no heartbeat for longer than the 120 s allowance
    healthy.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": GOOD})
    assert lifecycle.supervise_attempts(platform.app) == 2
    with platform.db.sessions() as db:
        assert db.get(Candidate, broken["id"]).finish_reason == "auto_submitted"
        assert db.get(Candidate, quiet["id"]).finish_reason == "connection_lost"
        assert db.get(Candidate, ok["id"]).finalized_at is None


def test_violation_limit_auto_submits_and_heartbeat_reconciles_state(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    beat = lambda **secure: client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": {**GOOD, **secure}}).json()
    assert beat(visible=False)["lock"]["violations"] == 1  # the heartbeat alone opens the break
    assert beat()["lock"]["open"] is None                   # and closes it when restored in time
    assert beat(focused=False)["lock"]["violations"] == 2
    beat()
    final = beat(fullscreen=False)                         # third break exceeds the limit of 2
    assert final["status"] == "auto_submitted"


def test_single_session_ends_other_devices(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    first, attempt, body = join(platform, value)
    start(first)
    second = TestClient(platform.app)
    assert second.post(PREFIX + "/candidate/join", json=body).status_code == 200
    assert first.get(PREFIX + "/candidate/attempt").status_code == 401
    assert second.get(PREFIX + "/candidate/attempt").json()["status"] == "in_progress"
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert any(e["kind"] == "new_device_login" for e in report["events"])


def test_resume_request_reopens_same_round_with_remaining_time(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    start(client)
    q = paper(client)["questions"][0]
    answer(client, q, 2)
    shift(platform, attempt["id"], 10 * 60)  # 20 minutes of aptitude remain
    client.post(PREFIX + "/candidate/finalize")
    assert client.post(PREFIX + "/candidate/resume-requests", json={"reason": "short"}).status_code == 422
    made = client.post(PREFIX + "/candidate/resume-requests", json={"reason": "I clicked finish by mistake during aptitude."})
    assert made.status_code == 201
    assert client.post(PREFIX + "/candidate/resume-requests", json={"reason": "Please let me continue the test."}).status_code == 409
    pending = platform.admin.get(PREFIX + f"/admin/resume-requests?assessment_id={value['id']}").json()
    assert [r["name"] for r in pending] == ["Aditi Sharma"]
    decided = platform.admin.post(PREFIX + f"/admin/resume-requests/{pending[0]['id']}/approve", json={"minutes": 5, "note": "Verified with invigilator"})
    assert decided.json()["status"] == "approved"
    resumed = client.get(PREFIX + "/candidate/attempt").json()
    assert resumed["status"] == "ready" and resumed["flow"]["resume"]["round_index"] == 0
    restarted = start(client).json()
    assert restarted["flow"]["round"] == "aptitude"
    assert restarted["flow"]["round_deadline"] - restarted["server_time"] == pytest.approx(25 * 60, abs=10)
    assert paper(client)["questions"][0]["answer"] == q["options"][2]["key"]  # answers retained
    assert platform.admin.post(PREFIX + f"/admin/resume-requests/{pending[0]['id']}/approve", json={}).status_code == 409


# ---------------------------------------------------------------- monitoring, messages and media

def test_monitor_messages_live_view_media_and_terminate(platform, tmp_path, monkeypatch):
    monkeypatch.setenv("CODZO_MEDIA_DIR", str(tmp_path / "media"))
    value = rounds_assessment(platform, questions=bank(platform))
    client, attempt, _ = join(platform, value)
    waiting, _, _ = join(platform, value, roll="WAIT001")
    start(client)
    client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": GOOD, "question": "Q3", "answered": 2})
    upload = client.post(PREFIX + "/candidate/proctor/media?kind=camera", content=JPEG, headers={"Content-Type": "image/jpeg"})
    assert upload.status_code == 201, upload.text
    assert client.post(PREFIX + "/candidate/proctor/media?kind=camera", content=JPEG).status_code == 429
    assert client.post(PREFIX + "/candidate/proctor/media?kind=screen", content=b"not a jpeg").status_code == 422
    assert client.get(PREFIX + f"/admin/media/{upload.json()['id']}").status_code == 401
    board = platform.admin.get(PREFIX + f"/admin/monitor?assessment_id={value['id']}").json()
    assert board["counts"]["in_progress"] == 1 and board["counts"]["ready"] == 1
    row = next(r for r in board["candidates"] if r["id"] == attempt["id"])
    assert row["connected"] and row["round"] == "aptitude" and row["question"] == "Q3" and row["camera_url"]
    assert platform.admin.get(row["camera_url"]).content == JPEG
    sent = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/message", json={"text": "Please look at your screen."})
    assert sent.status_code == 201
    assert platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/watch", json={"seconds": 120}).status_code == 200
    beat = client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": GOOD}).json()
    assert beat["live"] and beat["snapshot_interval"] == 5 and beat["messages"][0]["text"] == "Please look at your screen."
    assert client.post(PREFIX + f"/candidate/messages/{beat['messages'][0]['id']}/ack").json() == {"ok": True}
    duplicate = client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "second-tab-002", "secure": GOOD}).json()
    assert not duplicate["messages"]
    detail = platform.admin.get(PREFIX + f"/admin/monitor/{attempt['id']}").json()
    assert detail["media"][0]["kind"] == "camera" and any(e["kind"] == "duplicate_tab" for e in detail["events"])
    assert detail["consent"]["client"]["keyboard_lock"] is True
    ended = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/terminate", json={"reason": "Impersonation suspected"})
    assert ended.status_code == 200 and ended.json()["status"] == "terminated"
    assert client.post(PREFIX + "/candidate/proctor/media?kind=camera", content=JPEG).status_code == 409
    purged = platform.admin.delete(PREFIX + f"/admin/assessments/{value['id']}/media").json()
    assert purged == {"deleted": 1} and not list((tmp_path / "media").rglob("*.jpg"))
    assert waiting.get(PREFIX + "/candidate/attempt").json()["status"] == "ready"


def monitor_row(platform, assessment_id, candidate_id):
    board = platform.admin.get(PREFIX + f"/admin/monitor?assessment_id={assessment_id}").json()
    return next(r for r in board["candidates"] if r["id"] == candidate_id)


def beat(client, **secure):
    response = client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": {**GOOD, **secure}})
    assert response.status_code == 200, response.text
    return response.json()


def test_heartbeat_pace_follows_the_reconnect_grace_a_live_view_and_a_countdown(platform):
    questions = bank(platform)
    paces = {}
    for grace in (30, 60, 120, 180, 600):
        value = rounds_assessment(platform, questions=questions, proctoring={"reconnect_grace_seconds": grace})
        client, _, _ = join(platform, value, roll=f"PACE-{grace}")
        start(client)
        paces[grace] = beat(client)["heartbeat_seconds"]
    # At least six reports within the reconnect grace, never slower than every 30 s.
    assert paces == {30: 10, 60: 10, 120: 20, 180: 30, 600: 30}

    value = rounds_assessment(platform, questions=questions, proctoring={"reconnect_grace_seconds": 180})
    client, attempt, _ = join(platform, value, roll="PACE-LIVE")
    start(client)
    assert beat(client)["heartbeat_seconds"] == 30
    watch = PREFIX + f"/admin/candidates/{attempt['id']}/watch"
    assert platform.admin.post(watch, json={"seconds": 120}).status_code == 200
    watched = beat(client)
    assert watched["live"] and watched["snapshot_interval"] == 5 and watched["heartbeat_seconds"] == 10
    assert platform.admin.post(watch, json={"seconds": 0}).status_code == 200
    assert beat(client)["heartbeat_seconds"] == 30
    hidden = beat(client, visible=False)  # opens the grace countdown
    assert hidden["lock"]["open"] and hidden["heartbeat_seconds"] == 10
    restored = beat(client)
    assert restored["lock"]["open"] is None and restored["heartbeat_seconds"] == 30
    assert restored["status"] == "in_progress"


def test_heartbeat_reports_what_the_attempt_page_shows(platform):
    """The browser reloads the attempt only when a heartbeat's status, deadline, rounds or
    policy differ from the attempt it shows, so both must describe it the same way."""
    value = rounds_assessment(platform, questions=bank(platform))  # camera required
    client, attempt, _ = join(platform, value)
    start(client)
    fields = ("status", "deadline", "flow", "proctoring")

    def matches():
        shown = client.get(PREFIX + "/candidate/attempt").json()
        reported = beat(client)
        assert {k: reported[k] for k in fields} == {k: shown[k] for k in fields}
        return reported

    first = matches()
    assert first["proctoring"]["camera"] == "required" and first["flow"]["round"] == "aptitude"
    # The placement team lets this candidate continue without a camera: the next heartbeat says so.
    granted = platform.admin.post(PREFIX + f"/admin/candidates/{attempt['id']}/camera-exemption",
                                  json={"reason": "Lab desktop has no webcam; invigilator present"})
    assert granted.status_code == 200
    exempt = matches()
    assert exempt["proctoring"]["camera"] == "optional" and exempt["proctoring"]["camera_exempt"] is True
    # Time moves the attempt to the break between rounds: the heartbeat shows it too.
    shift(platform, attempt["id"], 30 * 60 + 5)
    with platform.db.sessions.begin() as db:
        db.get(Presence, attempt["id"]).last_seen = time.time()  # it kept reporting meanwhile
    between = matches()
    assert between["flow"]["phase"] == "between" and between["flow"]["round"] is None
    assert between["flow"]["rounds"][0]["status"] == "completed"


def test_a_heartbeat_that_ends_the_attempt_reports_the_outcome(platform):
    value = rounds_assessment(platform, questions=bank(platform))
    silent, quiet, _ = join(platform, value, roll="ENDS-001")
    late, overtime, _ = join(platform, value, roll="ENDS-002")
    for client in (silent, late):
        start(client)
    shift(platform, quiet["id"], 200)  # no report for longer than the 120 s reconnect grace
    lost = beat(silent)
    assert lost["status"] == "connection_lost" and lost["flow"]["phase"] == "done"
    assert silent.get(PREFIX + "/candidate/attempt").json()["status"] == "connection_lost"
    shift(platform, overtime["id"], 120 * 60 + 5)  # the whole assessment time is over
    expired = beat(late)
    assert expired["status"] == "expired" and expired["flow"]["phase"] == "done"
    assert beat(late)["status"] == "expired"  # and later reports keep saying so


def test_monitor_connection_window_follows_the_heartbeat_pace(platform):
    questions = bank(platform)
    for grace, connected_for in ((180, 85), (60, 45)):
        value = rounds_assessment(platform, questions=questions, proctoring={"reconnect_grace_seconds": grace})
        client, attempt, _ = join(platform, value, roll=f"SEEN-{grace}")
        start(client)
        beat(client)
        assert monitor_row(platform, value["id"], attempt["id"])["connected"]
        shift(platform, attempt["id"], connected_for - 5)  # one missed report is not a disconnection
        assert monitor_row(platform, value["id"], attempt["id"])["connected"]
        shift(platform, attempt["id"], 10)
        row = monitor_row(platform, value["id"], attempt["id"])
        assert not row["connected"] and row["status"] == "in_progress"
        beat(client)
        assert monitor_row(platform, value["id"], attempt["id"])["connected"]


def test_optional_camera_lets_candidates_start_without_it_and_records_it(platform):
    questions = bank(platform)
    value = rounds_assessment(platform, questions=questions, proctoring={"camera": "optional"})
    client, attempt, _ = join(platform, value)
    assert attempt["proctoring"]["camera"] == "optional" and attempt["proctoring"]["camera_exempt"] is False
    without = {**CLIENT, "camera_ready": False, "camera_issue": "No camera was found (NotFoundError)"}
    # Optional means optional: no camera and no self-declaration are needed to start.
    started = client.post(PREFIX + "/candidate/start", json={"accept": True, "consents": {**CONSENTS, "camera": False}, "client": without})
    assert started.status_code == 200 and started.json()["status"] == "in_progress"
    # No camera is not a broken secure window: heartbeats and a camera signal keep the attempt open.
    beat = client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": {**GOOD, "camera": None}}).json()
    assert beat["lock"]["open"] is None and beat["lock"]["violations"] == 0
    signal = client.post(PREFIX + "/candidate/secure/signal", json={"kind": "camera_ended", "detail": "Camera stopped"}).json()
    assert signal["lock"]["open"] is None and signal["status"] == "in_progress"
    row = monitor_row(platform, value["id"], attempt["id"])
    assert row["camera_mode"] == "optional" and row["camera_missing"] and row["secure"]["camera"] is None
    detail = platform.admin.get(PREFIX + f"/admin/monitor/{attempt['id']}").json()
    assert detail["camera"]["used"] is False and "NotFoundError" in detail["camera"]["issue"]
    # An allowed choice is information on the timeline, never a flag against the candidate.
    assert any(e["kind"] == "camera_unavailable" and e["severity"] == "info" and "No camera was found" in e["detail"]
               for e in detail["events"])
    assert not any(e["kind"] == "camera_unavailable" and e["severity"] != "info" for e in detail["events"])
    # A camera that was on and then stops mid-test is still worth a look (no countdown, though).
    assert any(e["kind"] == "camera_ended" and e["severity"] == "medium" for e in detail["events"])
    # A computer with a working camera uses it as usual.
    other, other_attempt, _ = join(platform, value, roll="CAMERA002")
    assert start(other).status_code == 200
    row = monitor_row(platform, value["id"], other_attempt["id"])
    assert not row["camera_missing"] and row["secure"]["camera"] is True
    # A candidate whose camera works may still choose not to turn it on.
    chooser, chooser_attempt, _ = join(platform, value, roll="CAMERA003")
    skipped = chooser.post(PREFIX + "/candidate/start", json={"accept": True, "consents": {**CONSENTS, "camera": False},
                                                               "client": {**CLIENT, "camera_ready": False, "camera_issue": "The camera was not turned on"}})
    assert skipped.status_code == 200 and skipped.json()["status"] == "in_progress"
    assert monitor_row(platform, value["id"], chooser_attempt["id"])["camera_missing"] is True
    # A camera that is on but without photo consent is not used (no photos without consent).
    unconsented, unconsented_attempt, _ = join(platform, value, roll="CAMERA004")
    assert unconsented.post(PREFIX + "/candidate/start", json={"accept": True, "consents": {**CONSENTS, "camera": False},
                                                                "client": CLIENT}).status_code == 200
    assert platform.admin.get(PREFIX + f"/admin/monitor/{unconsented_attempt['id']}").json()["camera"]["used"] is False
    # Clients of the previous release still send the old self-declaration; it is accepted.
    legacy, _, _ = join(platform, value, roll="CAMERA005")
    assert legacy.post(PREFIX + "/candidate/start", json={"accept": True, "consents": {**CONSENTS, "camera": False, "no_camera": True},
                                                           "client": without}).status_code == 200


def test_camera_is_optional_unless_the_administrator_requires_it(platform):
    questions = bank(platform)
    entries = [{"question_id": q["id"], "marks": 1} for q in questions]
    body = {"title": "Default camera rule", "duration_minutes": 60,
            "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}],
            "rounds": {"aptitude": {"enabled": True, "duration_minutes": 20, "same_for_all_sets": True, "questions": entries},
                       "coding": {"enabled": True, "duration_minutes": 30}},
            # A policy that does not mention the camera gets the default.
            "proctoring": {"lockdown": False}}
    created = platform.admin.post(PREFIX + "/admin/assessments", json=body)
    assert created.status_code == 201 and created.json()["proctoring"]["camera"] == "optional"
    assert platform.admin.post(PREFIX + f"/admin/assessments/{created.json()['id']}/publish").status_code == 200
    client, attempt, _ = join(platform, created.json())
    no_camera = {"accept": True, "consents": {"rules": True}, "client": {**CLIENT, "camera_ready": False}}
    assert client.post(PREFIX + "/candidate/start", json=no_camera).status_code == 200
    # "Required" stays strict.
    strict = rounds_assessment(platform, questions=questions, proctoring={"camera": "required", "lockdown": False})
    other, _, _ = join(platform, strict, roll="STRICT-001")
    refused = other.post(PREFIX + "/candidate/start", json=no_camera)
    assert refused.status_code == 422 and "camera is required" in refused.json()["detail"]


def test_administrator_can_let_one_candidate_continue_without_a_required_camera(platform):
    questions = bank(platform)
    value = rounds_assessment(platform, questions=questions)  # camera required
    client, attempt, _ = join(platform, value)
    no_camera = {"accept": True, "consents": {**CONSENTS, "camera": False}, "client": {**CLIENT, "camera_ready": False}}
    assert client.post(PREFIX + "/candidate/start", json=no_camera).status_code == 422
    path = PREFIX + f"/admin/candidates/{attempt['id']}/camera-exemption"
    assert platform.admin.post(path, json={"reason": "no"}).status_code == 422
    granted = platform.admin.post(path, json={"reason": "Lab desktop has no webcam; invigilator present"})
    assert granted.status_code == 200 and granted.json()["camera_exempt"]["reason"].startswith("Lab desktop")
    policy = client.get(PREFIX + "/candidate/attempt").json()["proctoring"]
    assert policy["camera"] == "optional" and policy["camera_exempt"] is True
    assert client.post(PREFIX + "/candidate/start", json=no_camera).status_code == 200  # no self-declaration needed
    beat = client.post(PREFIX + "/candidate/heartbeat", json={"client_id": "browser-tab-0001", "secure": {**GOOD, "camera": None}}).json()
    assert beat["lock"]["open"] is None and beat["status"] == "in_progress"
    events = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["events"]
    assert {"camera_exempted", "camera_unavailable"} <= {e["kind"] for e in events}
    assert monitor_row(platform, value["id"], attempt["id"])["camera_exempt"] is True
    # Everyone else still needs a camera.
    other, _, _ = join(platform, value, roll="CAMERA-REQ-2")
    assert other.post(PREFIX + "/candidate/start", json=no_camera).status_code == 422
    # Mid-test: a camera that stops opens the countdown; the exemption closes it.
    third, third_attempt, _ = join(platform, value, roll="CAMERA-REQ-3")
    start(third)
    opened = third.post(PREFIX + "/candidate/secure/signal", json={"kind": "camera_ended", "detail": "Driver crashed"}).json()
    assert opened["lock"]["open"]["kind"] == "camera_ended"
    assert platform.admin.post(PREFIX + f"/admin/candidates/{third_attempt['id']}/camera-exemption",
                               json={"reason": "Driver crashed; verified by the invigilator"}).status_code == 200
    state = third.get(PREFIX + "/candidate/attempt").json()
    assert state["status"] == "in_progress" and state["flow"]["lock_open"] is None and state["proctoring"]["camera"] == "optional"
    off = rounds_assessment(platform, questions=questions, proctoring={"camera": "off"})
    _, off_attempt, _ = join(platform, off, roll="NO-CAMERA-POLICY")
    assert platform.admin.post(PREFIX + f"/admin/candidates/{off_attempt['id']}/camera-exemption",
                               json={"reason": "Not needed here at all"}).status_code == 409


def test_camera_rule_changes_after_publishing_relaxing_any_time_and_tightening_only_before_anyone_starts(platform):
    value = rounds_assessment(platform, questions=bank(platform), proctoring={"camera": "optional"})
    rule = PREFIX + f"/admin/assessments/{value['id']}/camera"
    first, first_attempt, _ = join(platform, value, roll="RULE001")
    assert TestClient(platform.app).put(rule, json={"camera": "off"}).status_code == 401
    assert platform.admin.put(rule, json={"camera": "sometimes"}).status_code == 422
    # Nobody has started yet: the rule can become stricter; the ready page follows it.
    changed = platform.admin.put(rule, json={"camera": "required"})
    assert changed.status_code == 200 and changed.json() == {"camera": "required", "changed": True, "countdowns_closed": 0}
    assert platform.admin.put(rule, json={"camera": "required"}).json()["changed"] is False
    assert first.get(PREFIX + "/candidate/attempt").json()["proctoring"]["camera"] == "required"
    assessment = platform.admin.get(PREFIX + f"/admin/assessments/{value['id']}").json()
    assert assessment["status"] == "published" and assessment["revision"] > value["revision"]
    assert start(first).status_code == 200
    opened = first.post(PREFIX + "/candidate/secure/signal", json={"kind": "camera_ended", "detail": "Camera unplugged"}).json()
    assert opened["lock"]["open"]["kind"] == "camera_ended"
    # Relaxing mid-test stops the camera countdown at once.
    relaxed = platform.admin.put(rule, json={"camera": "optional"})
    assert relaxed.status_code == 200 and relaxed.json()["countdowns_closed"] == 1
    state = first.get(PREFIX + "/candidate/attempt").json()
    assert state["status"] == "in_progress" and state["flow"]["lock_open"] is None and state["proctoring"]["camera"] == "optional"
    # Once someone has started, a stricter rule would stop people mid-test.
    refused = platform.admin.put(rule, json={"camera": "required"})
    assert refused.status_code == 409 and "only be relaxed" in refused.json()["detail"]
    # "Not included": no camera check at all, for those working and those still to start.
    assert platform.admin.put(rule, json={"camera": "off"}).json()["changed"] is True
    assert first.get(PREFIX + "/candidate/attempt").json()["proctoring"]["camera"] == "off"
    late, late_attempt, _ = join(platform, value, roll="RULE002")
    assert late_attempt["proctoring"]["camera"] == "off"
    without = {"accept": True, "consents": {**CONSENTS, "camera": False}, "client": {**CLIENT, "camera_ready": False}}
    assert late.post(PREFIX + "/candidate/start", json=without).status_code == 200
    row = monitor_row(platform, value["id"], late_attempt["id"])
    assert row["camera_mode"] == "off" and not row["camera_missing"] and not row["camera_waiting"]
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/close").status_code == 200
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/archive").status_code == 200
    assert platform.admin.put(rule, json={"camera": "optional"}).status_code == 409
    assert platform.admin.put(PREFIX + "/admin/assessments/missing/camera", json={"camera": "off"}).status_code == 404


def test_bulk_camera_waivers_for_everyone_waiting_and_for_roll_numbers_before_they_join(platform):
    questions = bank(platform)
    value = rounds_assessment(platform, questions=questions)  # camera required
    access = PREFIX + f"/admin/assessments/{value['id']}/camera"
    bulk = access + "/exemptions"
    a, a_attempt, _ = join(platform, value, roll="LAB3-001")
    b, b_attempt, _ = join(platform, value, roll="LAB3-002")
    c, c_attempt, _ = join(platform, value, roll="LAB1-001")
    check = PREFIX + "/candidate/camera-check"
    assert a.post(check, json={"status": "missing", "issue": "No camera is connected to this computer"}).json() == {"recorded": True}
    assert a.post(check, json={"status": "missing", "issue": "No camera is connected to this computer"}).json() == {"recorded": False}
    assert b.post(check, json={"status": "blocked", "issue": "Camera access is blocked"}).json()["recorded"] is True
    assert c.post(check, json={"status": "ok"}).json() == {"recorded": False}  # nothing to clear
    assert c.post(check, json={"status": "unknown"}).status_code == 422
    board = platform.admin.get(PREFIX + f"/admin/monitor?assessment_id={value['id']}").json()
    assert board["counts"]["camera_waiting"] == 2
    rows = {r["id"]: r for r in board["candidates"]}
    assert rows[a_attempt["id"]]["camera_waiting"] and rows[a_attempt["id"]]["camera_issue"].startswith("No camera")
    assert not rows[c_attempt["id"]]["camera_waiting"] and rows[c_attempt["id"]]["camera_issue"] is None
    # A camera that starts working again leaves the list.
    assert b.post(check, json={"status": "ok"}).json()["recorded"] is True
    assert b.post(check, json={"status": "failed", "issue": "Camera in use by another app"}).json()["recorded"] is True
    listing = platform.admin.get(access).json()
    assert listing["camera"] == "required" and listing["started"] is False and listing["joined"] == 3
    assert [w["roll_number"] for w in listing["waiting"]] == ["LAB3-001", "LAB3-002"]
    assert listing["waiting"][1]["status_check"] == "failed" and listing["allowed"] == [] and listing["pre_approved"] == []
    # Everyone waiting, in one action.
    assert platform.admin.post(bulk, json={"candidate_ids": [a_attempt["id"]], "reason": "no"}).status_code == 422
    assert platform.admin.post(bulk, json={"reason": "Lab 3 desktops have no webcams"}).status_code == 422
    done = platform.admin.post(bulk, json={"candidate_ids": [w["id"] for w in listing["waiting"]] + ["missing-id"],
                                           "reason": "Lab 3 desktops have no webcams"})
    assert done.status_code == 200
    assert done.json() == {"allowed": 2, "already": 0, "pre_approved": 0, "skipped": 0, "not_found": 1}
    policy = a.get(PREFIX + "/candidate/attempt").json()["proctoring"]
    assert policy["camera"] == "optional" and policy["camera_exempt"] is True
    no_camera = {"accept": True, "consents": {**CONSENTS, "camera": False}, "client": {**CLIENT, "camera_ready": False}}
    assert a.post(PREFIX + "/candidate/start", json=no_camera).status_code == 200
    with platform.db.sessions() as db:
        assert "camera_check" not in db.get(Candidate, a_attempt["id"]).attempt_state  # cleared at start
    assert a.post(check, json={"status": "missing", "issue": "Gone"}).json()["recorded"] is False  # no longer on the ready page
    assert platform.admin.get(PREFIX + f"/admin/monitor?assessment_id={value['id']}").json()["counts"]["camera_waiting"] == 0
    # Roll numbers pasted from the lab plan: joined ones are allowed now, the rest when they join.
    pasted = platform.admin.post(bulk, json={"roll_numbers": [" lab3-002 ", "LAB3-003", "lab3-003", "LAB3-004"],
                                             "reason": "Lab 3 row C has no webcams"})
    assert pasted.status_code == 200
    assert pasted.json() == {"allowed": 0, "already": 1, "pre_approved": 2, "skipped": 0, "not_found": 0}
    again = platform.admin.post(bulk, json={"roll_numbers": ["LAB3-003"], "reason": "Lab 3 row C has no webcams"}).json()
    assert again["already"] == 1 and again["pre_approved"] == 0
    listing = platform.admin.get(access).json()
    assert [p["roll_number"] for p in listing["pre_approved"]] == ["LAB3-003", "LAB3-004"]
    assert [p["roll_number"] for p in listing["allowed"]] == ["LAB3-001", "LAB3-002"] and listing["started"] is True
    early, early_attempt, _ = join(platform, value, roll="lab3-003")
    assert early_attempt["proctoring"]["camera"] == "optional" and early_attempt["proctoring"]["camera_exempt"] is True
    assert early.post(PREFIX + "/candidate/start", json=no_camera).status_code == 200
    events = platform.admin.get(PREFIX + f"/admin/candidates/{early_attempt['id']}").json()["events"]
    assert any(e["kind"] == "camera_exempted" and "before joining" in e["detail"] for e in events)
    # A roll number allowed by mistake can be withdrawn before it joins.
    removed = platform.admin.post(bulk + "/remove", json={"roll_numbers": ["lab3-004", "LAB3-003"]})
    assert removed.status_code == 200 and removed.json() == {"removed": 1}
    assert platform.admin.get(access).json()["pre_approved"] == []
    _, withdrawn, _ = join(platform, value, roll="LAB3-004")
    assert withdrawn["proctoring"]["camera"] == "required" and withdrawn["proctoring"]["camera_exempt"] is False
    assert c.post(PREFIX + "/candidate/start", json=no_camera).status_code == 422  # everyone else still needs a camera
    optional = rounds_assessment(platform, questions=questions, proctoring={"camera": "optional"})
    assert platform.admin.post(PREFIX + f"/admin/assessments/{optional['id']}/camera/exemptions",
                               json={"roll_numbers": ["ANY001"], "reason": "Not needed here"}).status_code == 409
    assert TestClient(platform.app).get(access).status_code == 401


def test_finished_candidates_snapshots_can_be_deleted_one_by_one_or_in_bulk(platform, tmp_path, monkeypatch):
    monkeypatch.setenv("CODZO_MEDIA_DIR", str(tmp_path / "media"))
    value = rounds_assessment(platform, questions=bank(platform))
    people = []
    for roll in ("MEDIA001", "MEDIA002", "MEDIA003"):
        client, attempt, _ = join(platform, value, roll=roll)
        start(client)
        for kind in ("camera", "identity"):
            assert client.post(PREFIX + f"/candidate/proctor/media?kind={kind}", content=JPEG).status_code == 201
        people.append((client, attempt["id"]))
    (first, first_id), (second, second_id), (_, working_id) = people
    first.post(PREFIX + "/candidate/finalize")
    second.post(PREFIX + "/candidate/finalize")
    usage = platform.admin.get(PREFIX + f"/admin/assessments/{value['id']}/media").json()
    assert usage["total"]["count"] == 6 and usage["finished"] == {"candidates": 2, "count": 4, "bytes": 4 * len(JPEG)}
    assert [(r["id"], r["finished"]) for r in usage["candidates"]] == [(first_id, True), (second_id, True), (working_id, False)]
    # A candidate who is still working keeps their evidence.
    assert platform.admin.delete(PREFIX + f"/admin/candidates/{working_id}/media").status_code == 409
    assert monitor_row(platform, value["id"], first_id)["camera_url"]
    one = platform.admin.delete(PREFIX + f"/admin/candidates/{first_id}/media").json()
    assert one == {"deleted": 2, "bytes": 2 * len(JPEG), "candidates": 1}
    assert not (tmp_path / "media" / value["id"] / first_id).exists()
    assert monitor_row(platform, value["id"], first_id)["camera_url"] is None  # no link to a deleted photo
    bulk = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/media/purge",
                               json={"candidate_ids": [first_id, second_id, working_id]}).json()
    assert bulk == {"deleted": 2, "bytes": 2 * len(JPEG), "candidates": 2, "skipped": 1}
    remaining = platform.admin.get(PREFIX + f"/admin/assessments/{value['id']}/media").json()
    assert remaining["total"]["count"] == 2 and [r["id"] for r in remaining["candidates"]] == [working_id]
    assert len(list((tmp_path / "media").rglob("*.jpg"))) == 2
    assert platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/media/purge", json={"candidate_ids": []}).status_code == 422
    assert first.delete(PREFIX + f"/admin/candidates/{first_id}/media").status_code == 401
    actions = {entry["action"] for entry in platform.admin.get(PREFIX + "/admin/audit").json()}
    assert {"media.purge_candidate", "media.purge_candidates"} <= actions


def test_safe_exam_browser_config_key_is_verified(platform):
    key = hashlib.sha256(b"walkwel-seb-settings").hexdigest()
    value = rounds_assessment(platform, questions=bank(platform), proctoring={"seb_config_key": key})
    client = TestClient(platform.app)
    body = {"join_code": value["join_code"], "roll_number": "SEB001", "name": "Ravi Kumar", "course": "B.Tech",
            "phone": "9876543210", "email": "ravi.kumar@example.edu", "pin": "private-pin-123"}
    assert client.post(PREFIX + "/candidate/join", json=body).status_code == 403
    page = "http://testserver/"
    headers = {"X-Walkwel-SEB-Page-Url": page + "#candidate", "X-Walkwel-SEB-Config-Key-Hash": hashlib.sha256((page + key).encode()).hexdigest()}
    assert client.post(PREFIX + "/candidate/join", json=body, headers=headers).status_code == 200
    assert client.get(PREFIX + "/candidate/attempt").status_code == 403
    assert client.get(PREFIX + "/candidate/attempt", headers=headers).json()["proctoring"]["safe_exam_browser"] is True
    url = "http://testserver/api/platform/candidate/attempt"
    classic = {"X-SafeExamBrowser-ConfigKeyHash": hashlib.sha256((url + key).encode()).hexdigest()}
    assert client.get(PREFIX + "/candidate/attempt", headers=classic).status_code == 200
    forged = {**headers, "X-Walkwel-SEB-Page-Url": "https://attacker.example/"}
    assert client.get(PREFIX + "/candidate/attempt", headers=forged).status_code == 403


def test_legacy_assessments_keep_their_original_flow(platform):
    body = {"title": "Legacy coding round", "duration_minutes": 45, "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}]}
    value = platform.admin.post(PREFIX + "/admin/assessments", json=body).json()
    value = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish").json()
    client, attempt, _ = join(platform, value)
    assert attempt["status"] == "in_progress" and "flow" not in attempt and attempt["set"]["problems"]
    assert client.post(PREFIX + "/candidate/start", json={"accept": True}).status_code == 409
    assert client.get(PREFIX + "/candidate/problems/two-sum").status_code == 200
    report = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["candidate"]
    assert report["aptitude_max"] is None and report["max_score"] == 100


def test_written_answers_grade_during_the_test_but_stay_hidden(platform, monkeypatch):
    import asyncio
    from codzo.platform.worker import EvaluationWorkers
    from test_written_platform import GraderDouble
    grader = GraderDouble()
    monkeypatch.setattr(platform.app.state, "written_grader", grader)
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", grader.model)
    monkeypatch.setenv("CODZO_WRITTEN_GRADE_DELAY_SECONDS", "0")
    body = {"title": "Written early", "duration_minutes": 60, "allow_written": True,
            "sets": [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 100}]}]}
    value = platform.admin.post(PREFIX + "/admin/assessments", json=body).json()
    value = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/publish").json()
    client, attempt, _ = join(platform, value)
    job = client.post(PREFIX + "/candidate/written-submissions", json={"problem_id": "two-sum", "text": "Use a hash map. O(n) time.",
                                                                     "idempotency_key": "written-early-0001"}).json()
    workers = EvaluationWorkers(platform.app)
    row = workers.claim("written")
    assert row and row.id == job["id"]  # released while the attempt is in progress
    asyncio.run(workers.evaluate(row))
    with platform.db.sessions() as db:
        assert db.get(Submission, job["id"]).status == "completed"
    own = client.get(PREFIX + "/candidate/attempt").json()
    assert own["score"] == 0 and own["submissions"][0]["status"] == "awaiting_finish" and own["submissions"][0]["result"] is None
    assert client.get(PREFIX + f"/candidate/submissions/{job['id']}").json()["result"] is None
    admin_view = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()
    assert admin_view["submissions"][0]["result"]["score"] == 62
    finished = client.post(PREFIX + "/candidate/finalize").json()
    assert finished["score"] == 62  # revealed only after finishing
