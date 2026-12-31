"""Onboarding: who can open a link, the sign-in code, the form and its rules, documents, the
ending page, questions, everything HR can change, and what they can download."""
from __future__ import annotations

import base64
import copy
import csv
import io
import json
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import func, select

from codzo.platform import mail, onboarding, onboarding_admin, onboarding_content as content, onboarding_files as files, onboarding_form as forms
from codzo.platform.database import (Audit, Candidate, OnboardingConfig, OnboardingEvent, OnboardingFile, OnboardingMessage, OnboardingPerson,
                                     OnboardingSession, OutboundEmail, now)
from codzo.platform.mail import MailConfig, MailError, MailSender
from test_platform import PREFIX, assessment, join, platform  # noqa: F401  (fixture)

HR = PREFIX + "/admin/onboarding"
ME = PREFIX + "/onboarding"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 200 + b"\xff\xd9"


def png(size=(300, 400), colour=(77, 72, 223)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "PNG")
    return out.getvalue()


def docx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
    return out.getvalue()


@pytest.fixture(autouse=True)
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("CODZO_SECRET_KEY", "onboarding-test-key")
    monkeypatch.setenv("CODZO_INVITE_LINK_BASE", "https://talent.example")
    monkeypatch.setenv("CODZO_MEDIA_DIR", str(tmp_path / "media"))


@pytest.fixture
def hr(platform):  # noqa: F811
    """The administrator with email switched on, plus shortcuts."""
    saved = platform.admin.put(PREFIX + "/admin/mail-settings", json={
        "version": 0, "provider": "smtp", "sender": "hr@walkwel.example", "sender_name": "Talent", "reply_to": "", "per_minute": 600,
        "smtp_host": "smtp.walkwel.example", "smtp_port": 587, "smtp_security": "starttls", "smtp_username": "hr", "smtp_password": "secret",
        "tenant_id": "", "client_id": "", "client_secret": None})
    assert saved.status_code == 200, saved.text
    return platform


def call(client, method, path, status=200, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code == status, f"{method} {path}: {response.status_code} {response.text[:600]}"
    return response.json() if "json" in response.headers.get("content-type", "") else response


def emails(platform, **where):  # noqa: F811
    with platform.db.sessions() as db:
        rows = db.scalars(select(OutboundEmail).order_by(OutboundEmail.created_at, OutboundEmail.id)).all()
        rows = [SimpleNamespace(**{c.key: getattr(r, c.key) for c in OutboundEmail.__table__.columns}) for r in rows]
    return [r for r in rows if all(getattr(r, k) == v for k, v in where.items())]


def start(platform, name="Asha Verma", email="asha.verma@example.edu", phone="98765 43210", **extra):  # noqa: F811
    body = call(platform.admin, "POST", HR, 201, json={"people": [{"name": name, "email": email, "phone": phone, **extra}]})
    assert body["created"], body
    person_id = body["created"][0]["id"]
    link = call(platform.admin, "POST", f"{HR}/people/{person_id}/link")["link"]
    return SimpleNamespace(id=person_id, name=name, email=email, phone=phone, link=link, token=link.rsplit("/", 1)[-1])


def latest_code(platform):  # noqa: F811
    text = emails(platform, kind="onboarding_code")[-1].text_body
    return re.search(r"^(\d{6})$", text, re.MULTILINE).group(1)


def ask_code(platform, person, status=200, client=None, **changes):  # noqa: F811
    client = client or TestClient(platform.app)
    return client, call(client, "POST", ME + "/code", status, json={"token": person.token, "email": person.email, "phone": person.phone, **changes})


def skip_wait(platform, person_id, **changes):  # noqa: F811
    with platform.db.sessions.begin() as db:
        row = db.get(OnboardingPerson, person_id)
        for key, value in {"code_sent_at": None, **changes}.items():
            setattr(row, key, value)


def sign_in(platform, person):  # noqa: F811
    skip_wait(platform, person.id)
    client, _ = ask_code(platform, person)
    call(client, "POST", ME + "/verify", json={"token": person.token, "code": latest_code(platform)})
    return client


def good_answers(form, answers):
    """A complete, valid set of answers for any form (documents aside)."""
    def fill(field):
        kind = field["type"]
        if kind in {"text", "textarea", "signature"}:
            return {"": "A perfectly good answer"[:field["max_length"]], "pan": "ABCDE1234F"}.get(field.get("format", ""), "Fine")
        return {"email": "someone@example.edu", "phone": "98765 43210", "number": "2024", "date": "2004-05-17", "consent": True,
                "select": (field.get("options") or [""])[0], "radio": (field.get("options") or [""])[0], "checkboxes": field.get("options")}[kind]
    result = copy.deepcopy(answers)
    for section in form["sections"]:
        for field in section["fields"]:
            if field["type"] in {"note", "file"}:
                continue
            if field["type"] == "list":
                result[field["id"]] = [{c["id"]: row.get(c["id"]) or fill(c) for c in field["fields"]} for row in result[field["id"]]]
            elif not result.get(field["id"]):
                result[field["id"]] = fill(field)
    return result


def upload(client, field, data=PDF, name="file.pdf", status=201):
    return call(client, "POST", f"{ME}/files?field={field}", status, content=data, headers={"X-File-Name": name, "Content-Type": "application/octet-stream"})


def upload_all(client, form):
    for section in form["sections"]:
        for field in section["fields"]:
            if field["type"] == "file":
                photo = "pdf" not in field["accept"]
                upload(client, field["id"], png() if photo else PDF, f"{field['label']}.{'png' if photo else 'pdf'}")


def complete(platform, person):  # noqa: F811
    client = sign_in(platform, person)
    view = call(client, "GET", ME + "/me")
    upload_all(client, view["form"])
    call(client, "POST", ME + "/submit", json={"answers": good_answers(view["form"], view["answers"]), "revision": view["revision"],
                                               "form_version": view["form_version"]})
    return client


def save_part(platform, key, change, status=200):  # noqa: F811
    part = call(platform.admin, "GET", HR + "/config")[key]
    value = copy.deepcopy(part["value"])
    value = change(value) or value  # a change usually edits the copy in place
    return call(platform.admin, "PUT", f"{HR}/config/{key}", status, json={"version": part["version"], "value": value})


def events(platform, person_id):  # noqa: F811
    return [e["kind"] for e in call(platform.admin, "GET", f"{HR}/people/{person_id}")["events"]]


# ---------------------------------------------------------------- the rules, shared with the browser

RULES = json.loads((Path(__file__).parent / "onboarding_rules.json").read_text(encoding="utf-8"))
SKILLS = {"id": "skills", "type": "list", "label": "Skills", "item_label": "skill", "max_rows": 5, "fields": [
    {"id": "skill", "type": "text", "label": "Skill"}, {"id": "level", "type": "radio", "label": "Level", "options": ["Beginner", "Advanced"]}]}


def one_field_form(field):
    return forms.clean_form({"title": "T", "sections": [{"id": "s", "title": "S", "fields": [{"id": "f", "label": "F", **field}]}]})


@pytest.mark.parametrize("case", RULES["cases"], ids=lambda c: c["name"])
def test_each_answer_rule(case):
    value = forms.today().isoformat() if case["value"] == "today" else case["value"]
    form = one_field_form(case["field"])
    _, problems = forms.check_answers(form, {"f": value}, {"f": case["files"]} if case.get("files") else {})
    assert problems.get("f", "") == case["problem"]


@pytest.mark.parametrize("case", RULES["lists"], ids=lambda c: c["name"])
def test_each_list_rule(case):
    form = one_field_form({**SKILLS, "id": "f", "min_rows": case["min_rows"], "required": case.get("required", True)})
    stored, problems = forms.check_answers(form, {"f": case["rows"]}, {})
    assert problems == {("f." + k if k else "f"): v for k, v in case["problems"].items()} and len(stored["f"]) == case["kept"]


def test_the_default_form_is_the_joining_form_with_everything_required():
    form = content.default("form")
    labels = " | ".join(f["label"] for _, f in forms.visible_fields(form))
    for expected in ("Full name (as per Aadhaar)", "Father's name", "Date of birth", "Current address", "Permanent address", "Emergency contact",
                     "Alternate number", "Internship role / domain", "Date of joining", "Internship duration", "Expected end date", "mandatory part",
                     "Your qualifications", "Enrolment / roll number", "Current semester", "coordinator", "Upcoming examinations", "Technical skills",
                     "Languages you know", "Previous internships or projects", "Your references", "10th marksheet", "12th marksheet", "Graduation marksheets",
                     "College identity card", "NOC", "Aadhaar card", "PAN card", "Bank passbook", "Passport-size photograph", "Previous internship certificates",
                     "Latest resume", "I have read this and I agree", "Sign by typing"):
        assert expected in labels, expected
    assert all(f["required"] for _, f in forms.visible_fields(form))
    assert all(c["required"] for _, f in forms.visible_fields(form) if f["type"] == "list" for c in f["fields"])
    declaration = forms.find_field(form, "declaration")["text"]
    assert "true and complete to the best of my knowledge" in declaration and "verification checks by the Company" in declaration
    assert forms.clean_form(form) == form  # saving it unchanged changes nothing


# ---------------------------------------------------------------- choosing candidates and sending

def test_candidates_are_chosen_from_an_assessment_and_emailed_their_own_link(hr):
    a = assessment(hr)
    for i, name in enumerate(("Asha Verma", "Ravi Kumar", "Neha Singh")):
        join(hr, a, roll=f"21CS00{i}", name=name, email=f"{name.split()[0].lower()}@example.edu", phone=f"98765 4321{i}")
    other = assessment(hr, title="Another drive")
    join(hr, other, roll="X1", name="Someone Else", email="else@example.edu")
    found = call(hr.admin, "GET", f"{HR}/eligible?assessment_id={a['id']}")["candidates"]
    assert {c["name"] for c in found} == {"Asha Verma", "Ravi Kumar", "Neha Singh"} and all(c["onboarding"] is None and not c["email_problem"] for c in found)
    assert [c["name"] for c in call(hr.admin, "GET", f"{HR}/eligible?search=else%40")["candidates"]] == ["Someone Else"]
    assert call(hr.admin, "GET", f"{HR}/eligible?search=%25")["candidates"] == []  # a lone % isn't "everyone"
    chosen = [c for c in found if c["name"] != "Neha Singh"]
    result = call(hr.admin, "POST", HR, 201, json={"people": [{"candidate_id": c["id"]} for c in chosen], "link_days": 7})
    assert len(result["created"]) == 2 and result["queued"] == 2 and result["skipped"] == []
    sent = emails(hr, kind="onboarding")
    assert {e.to_address for e in sent} == {"asha@example.edu", "ravi@example.edu"}
    first = next(e for e in sent if e.to_address == "asha@example.edu")
    assert first.subject == "Welcome to Walkwel, Asha! Complete your joining form" and "{" not in first.text_body
    assert first.from_name == "Walkwel HR Team" and first.reply_to == "hr@walkweltech.com"
    links = {re.search(r"https://talent\.example/onboarding/[A-Za-z0-9_-]{32}", e.text_body).group(0) for e in sent}
    assert len(links) == 2 and all(link in e.html_body for e in sent for link in links if link in e.text_body)
    # Choosing them again changes nothing, and says so.
    again = call(hr.admin, "POST", HR, 201, json={"people": [{"candidate_id": c["id"]} for c in found]})
    assert [c["name"] for c in again["created"]] == ["Neha Singh"] and {s["reason"] for s in again["skipped"]} == {"Already in onboarding."}
    assert all(c["onboarding"] for c in call(hr.admin, "GET", f"{HR}/eligible?assessment_id={a['id']}")["candidates"])
    people = call(hr.admin, "GET", HR)["people"]
    assert len(people) == 3 and {p["status"] for p in people} == {"invited"} and all(p["assessment_title"] == a["title"] for p in people)
    assert 6.9 < (next(p for p in people if p["name"] == "Asha Verma")["expires_at"] - now()) / 86400 <= 7
    # Deleting the assessment leaves onboarding untouched.
    call(hr.admin, "POST", f"{PREFIX}/admin/assessments/{a['id']}/close")
    call(hr.admin, "DELETE", f"{PREFIX}/admin/assessments/{a['id']}")
    assert len(call(hr.admin, "GET", HR)["people"]) == 3 and len(emails(hr, kind="onboarding")) == 3


def test_missing_or_wrong_contact_details_are_reported_not_guessed(hr):
    a = assessment(hr)
    _, attempt, _ = join(hr, a)
    with hr.db.sessions.begin() as db:
        candidate = db.scalars(select(Candidate)).one()
        candidate.phone, cid = "", candidate.id  # joined before phone numbers were asked for
    assert "phone number" in call(hr.admin, "GET", f"{HR}/eligible?assessment_id={a['id']}")["candidates"][0]["phone_problem"]
    result = call(hr.admin, "POST", HR, 201, json={"people": [{"candidate_id": cid}, {"name": "B", "email": "b@example.edu", "phone": "9876543210"},
                                                              {"name": "Cee Dee", "email": "nope", "phone": "9876543210"}, {"candidate_id": "gone"}]})
    assert result["created"] == [] and [s["reason"][:24] for s in result["skipped"]] == ["Enter your phone number,", "Enter the person's full ", "An email address needs a", "They were deleted from t"]
    fixed = call(hr.admin, "POST", HR, 201, json={"people": [{"candidate_id": cid, "phone": "91234 56789"}]})
    assert fixed["created"] and call(hr.admin, "GET", HR)["people"][0]["phone"] == "91234 56789"


def test_sending_needs_email_to_be_set_up_but_people_can_be_added_without_it(platform):  # noqa: F811
    people = [{"name": "Asha Verma", "email": "asha@example.edu", "phone": "9876543210"}]
    refused = call(platform.admin, "POST", HR, 409, json={"people": people})
    assert "Email isn't set up yet" in refused["detail"]
    assert call(platform.admin, "GET", HR)["people"] == [] and call(platform.admin, "GET", HR)["mail"]["ready"] is False
    added = call(platform.admin, "POST", HR, 201, json={"people": people, "send": False})
    assert added["queued"] == 0 and emails(platform) == []
    person = call(platform.admin, "GET", HR)["people"][0]
    assert person["email_status"] == "not_sent"
    token = call(platform.admin, "POST", f"{HR}/people/{person['id']}/link")["link"].rsplit("/", 1)[-1]
    # The candidate is told plainly that a code can't reach them, instead of waiting for one.
    blocked = call(TestClient(platform.app), "POST", ME + "/code", 503, json={"token": token, "email": "asha@example.edu", "phone": "9876543210"})
    assert "can't send emails" in blocked["detail"]


def test_every_hr_endpoint_is_for_administrators_only(hr):
    person = start(hr)
    candidate = complete(hr, person)
    file_id = next(f["id"] for s in call(hr.admin, "GET", f"{HR}/people/{person.id}")["sections"] for i in s["items"] for f in i.get("files", []))
    a = assessment(hr)
    assessment_candidate, _, _ = join(hr, a)
    paths = [("GET", ""), ("GET", "/summary"), ("GET", "/eligible"), ("POST", ""), ("POST", "/send"), ("POST", "/extend"), ("GET", "/export.csv"),
             ("GET", "/export.zip"), ("GET", "/config"), ("PUT", "/config/form"), ("POST", "/email/preview"), ("POST", "/email/test"), ("GET", "/email/test/x"),
             ("GET", "/questions"), ("GET", f"/files/{file_id}")]
    paths += [(m, f"/people/{person.id}{p}") for m, p in [("GET", ""), ("PUT", ""), ("DELETE", ""), ("POST", "/link"), ("POST", "/new-link"), ("POST", "/access/close"),
                                                         ("PUT", "/note"), ("POST", "/approve"), ("POST", "/reopen"), ("GET", "/form.pdf"),
                                                         ("POST", "/messages"), ("POST", "/messages/read"), ("POST", "/messages/close")]]
    registered = {(m, path) for path, methods in hr.app.openapi()["paths"].items() if path.startswith(HR) for m in methods}
    assert len(paths) == len(registered)  # a new endpoint has to be added here too
    for client in (TestClient(hr.app), candidate, assessment_candidate):
        for method, path in paths:
            assert client.request(method, HR + path, json={} if method in {"POST", "PUT"} else None).status_code == 401, (method, path)
    # And an administrator or assessment session opens nobody's form.
    for client in (hr.admin, assessment_candidate, TestClient(hr.app)):
        for method, path in [("GET", "/me"), ("PUT", "/answers"), ("POST", "/submit"), ("POST", "/files?field=doc_pan"), ("GET", f"/files/{file_id}"),
                             ("DELETE", f"/files/{file_id}"), ("GET", "/company"), ("GET", "/messages"), ("POST", "/messages"), ("POST", "/messages/read")]:
            assert client.request(method, ME + path, json={} if method in {"POST", "PUT"} else None).status_code == 401, (method, path)


# ---------------------------------------------------------------- opening the link

def test_a_link_gives_nothing_away_before_verification(hr):
    person = start(hr)
    client = TestClient(hr.app)
    opened = client.post(ME + "/open", json={"token": person.token})
    assert opened.json() == {"state": "open", "signed_in": False, "contact": {"email": "hr@walkweltech.com", "phone": ""}}
    assert "Asha" not in opened.text and "opened" in events(hr, person.id)
    client.post(ME + "/open", json={"token": person.token})
    assert events(hr, person.id).count("opened") == 1
    for token in ("", "x", person.token[:-1], person.token + "A", "../../etc/passwd", "a" * 32):
        response = client.post(ME + "/open", json={"token": token})
        assert response.status_code == 422 or response.json()["state"] == "invalid", token
    with hr.db.sessions() as db:
        row = db.get(OnboardingPerson, person.id)
        assert person.token not in row.token and person.token != row.token_hash  # a copy of the database holds no working link


def test_only_the_selected_email_with_its_phone_gets_a_code(hr):
    person, other = start(hr), start(hr, "Ravi Kumar", "ravi@example.edu", "91234 56789")
    for changes in ({"email": "stranger@example.edu"}, {"phone": "90000 00000"}, {"email": other.email}, {"email": other.email, "phone": other.phone},
                    {"phone": ""}, {"phone": "43210"}):
        _, refused = ask_code(hr, person, 403, **changes)
        assert "don't match our records" in refused["detail"]  # and never which of the two is wrong
    assert emails(hr, kind="onboarding_code") == []
    # Spelling differences that mean the same person are fine.
    client, sent = ask_code(hr, person, email=" ASHA.Verma@Example.edu ", phone="+91-98765-43210")
    assert sent == {"sent_to": "as•••••@example.edu", "expires_in": 600, "resend_in": 45}
    email = emails(hr, kind="onboarding_code")[0]
    code = latest_code(hr)
    assert email.to_address == person.email and code not in email.subject
    with hr.db.sessions() as db:
        assert code not in db.get(OnboardingPerson, person.id).code_hash
    call(client, "POST", ME + "/verify", 410, json={"token": other.token, "code": code})  # a code opens only its own link
    call(client, "POST", ME + "/verify", json={"token": person.token, "code": f"{code[:3]} {code[3:]}"})
    view = call(client, "GET", ME + "/me")
    assert view["state"] == "form" and view["person"]["name"] == "Asha Verma"
    call(TestClient(hr.app), "POST", ME + "/verify", 410, json={"token": person.token, "code": code})  # and only once


def test_codes_expire_run_out_of_tries_and_cannot_be_asked_for_endlessly(hr, monkeypatch):
    person = start(hr)
    client, _ = ask_code(hr, person)
    _, wait = ask_code(hr, person, 429)
    assert "another in" in wait["detail"]
    code = latest_code(hr)
    wrong = "000000" if code != "000000" else "111111"
    for left in (4, 3, 2, 1):
        refused = call(client, "POST", ME + "/verify", 422, json={"token": person.token, "code": wrong})
        assert f"You have {left} {'try' if left == 1 else 'tries'} left" in refused["detail"]
    assert "can't be tried again" in call(client, "POST", ME + "/verify", 410, json={"token": person.token, "code": wrong})["detail"]
    call(client, "POST", ME + "/verify", 410, json={"token": person.token, "code": code})  # even the right one, now
    # An old code stops working once a new one is asked for, or once ten minutes pass.
    skip_wait(hr, person.id)
    ask_code(hr, person)
    second = latest_code(hr)
    if second != code:
        assert call(client, "POST", ME + "/verify", 422, json={"token": person.token, "code": code})
    skip_wait(hr, person.id, code_expires_at=now() - 1)
    assert "expired" in call(client, "POST", ME + "/verify", 410, json={"token": person.token, "code": second})["detail"]
    for _ in range(4):
        skip_wait(hr, person.id)
        ask_code(hr, person)
    skip_wait(hr, person.id)
    _, enough = ask_code(hr, person, 429)
    assert "several codes" in enough["detail"]


def test_repeated_guessing_locks_sign_in_and_hr_can_unlock_it(hr):
    person = start(hr)
    for _ in range(onboarding.WRONG_DETAILS_PER_HOUR):
        ask_code(hr, person, 403, phone="90000 00000")
    _, locked = ask_code(hr, person, 429)
    assert "paused for 30 minutes" in locked["detail"]
    assert call(hr.admin, "GET", HR)["people"][0]["locked"] is True and "locked" in events(hr, person.id)
    call(hr.admin, "POST", f"{HR}/people/{person.id}/access/unlock")
    client, _ = ask_code(hr, person)
    code = latest_code(hr)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(onboarding.WRONG_CODES_PER_HOUR):
        skip_wait(hr, person.id, code_tries=0)
        call(client, "POST", ME + "/verify", 422, json={"token": person.token, "code": wrong})
    assert call(client, "POST", ME + "/verify", 429, json={"token": person.token, "code": code})
    skip_wait(hr, person.id, locked_until=now() - 1, limits={})
    call(client, "POST", ME + "/verify", json={"token": person.token, "code": code})


def test_expired_and_switched_off_links_stop_working_at_once(hr):
    person = start(hr)
    client = sign_in(hr, person)
    call(client, "GET", ME + "/me")
    skip_wait(hr, person.id, expires_at=now() - 1)
    assert call(client, "POST", ME + "/open", json={"token": person.token})["state"] == "expired"
    assert "expired" in call(client, "GET", ME + "/me", 403)["detail"]
    ask_code(hr, person, 403)
    assert call(hr.admin, "POST", HR + "/send", json={"ids": [person.id]})["skipped"][0]["reason"].startswith("Their link has expired")
    call(hr.admin, "POST", HR + "/extend", json={"ids": [person.id], "days": 3})
    call(client, "GET", ME + "/me")
    call(hr.admin, "POST", HR + "/extend", 422, json={"ids": [person.id], "days": 0})
    call(hr.admin, "POST", f"{HR}/people/{person.id}/access/close")
    call(client, "GET", ME + "/me", 401)
    assert call(client, "POST", ME + "/open", json={"token": person.token})["state"] == "closed"
    ask_code(hr, person, 403)
    call(hr.admin, "POST", f"{HR}/people/{person.id}/access/open")
    sign_in(hr, person)
    # A new link replaces the old one, signs every browser out and voids a waiting code.
    client = sign_in(hr, person)
    call(hr.admin, "POST", f"{HR}/people/{person.id}/new-link")
    call(client, "GET", ME + "/me", 401)
    assert call(client, "POST", ME + "/open", json={"token": person.token})["state"] == "invalid"


def test_sessions_are_separate_end_when_idle_and_sign_out(hr):
    person = start(hr)
    client = sign_in(hr, person)
    cookie = next(c for c in client.cookies.jar if c.name == "walkwel_onboarding")
    assert cookie.path == "/api/platform/onboarding" and cookie.has_nonstandard_attr("HttpOnly")
    assert "walkwel_session" not in [c.name for c in client.cookies.jar]
    assert call(client, "GET", PREFIX + "/session")["role"] is None
    with hr.db.sessions.begin() as db:
        session = db.scalars(select(OnboardingSession)).one()
        assert session.token_hash != cookie.value
        session.seen_at = now() - onboarding.IDLE_SECONDS - 5
    assert "signed out" in call(client, "GET", ME + "/me", 401)["detail"]
    client = sign_in(hr, person)
    assert call(client, "POST", ME + "/open", json={"token": person.token})["signed_in"] is True
    kept = client.cookies.get("walkwel_onboarding")
    call(client, "POST", ME + "/logout")
    replay = TestClient(hr.app, cookies={"walkwel_onboarding": kept})
    call(replay, "GET", ME + "/me", 401)  # signing out ends it on the server too


def test_requests_from_other_sites_are_refused(hr):
    person = start(hr)
    client = sign_in(hr, person)
    for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        call(client, "POST", ME + "/submit", 403, json={}, headers=headers)


# ---------------------------------------------------------------- filling in the form

def test_the_form_starts_with_what_is_known_and_saves_as_they_go(hr):
    person = start(hr)
    client = sign_in(hr, person)
    view = call(client, "GET", ME + "/me")
    answers = view["answers"]
    assert answers["full_name"] == "Asha Verma" and answers["personal_email"] == person.email and answers["mobile"] == person.phone
    assert answers["internship_role"] == "Trainee" and [r["language"] for r in answers["languages"]] == ["English", "Hindi"]
    assert view["revision"] == 0 and view["files"] == {} and view["deadline_text"]
    answers["father_name"], answers["personal_email"], answers["internship_role"] = "  Raj   Verma ", "attacker@example.edu", ""
    answers["skills"] = [{"skill": "PHP", "level": "Advanced"}, {"skill": "React", "level": ""}]
    answers["nonsense"], answers["doc_noc"] = "x", {"na": True}
    saved = call(client, "PUT", ME + "/answers", json={"answers": answers, "revision": 0, "form_version": 0})
    assert saved["revision"] == 1 and saved["progress"]["done"] > 5
    view = call(sign_in(hr, person), "GET", ME + "/me")  # another device
    assert view["answers"]["father_name"] == "Raj Verma" and view["answers"]["personal_email"] == person.email  # locked
    assert view["answers"]["internship_role"] == "" and "nonsense" not in view["answers"]  # a cleared default stays cleared
    assert len(view["answers"]["skills"]) == 2 and view["answers"]["doc_noc"] == {"na": True}
    # Sent again because the reply got lost on its way, it is the same save and nothing changes.
    assert call(client, "PUT", ME + "/answers", json={"answers": answers, "revision": 0, "form_version": 0})["revision"] == 1
    # The older tab can't overwrite the newer one.
    older = {**answers, "father_name": "Someone Else"}
    assert "another tab" in call(client, "PUT", ME + "/answers", 409, json={"answers": older, "revision": 0, "form_version": 0})["detail"]
    assert call(client, "GET", ME + "/me")["answers"]["father_name"] == "Raj Verma"
    del answers["doc_noc"]
    call(client, "PUT", ME + "/answers", json={"answers": answers, "revision": 1, "form_version": 0})
    assert "doc_noc" not in call(client, "GET", ME + "/me")["answers"]
    row = call(hr.admin, "GET", HR)["people"][0]
    assert row["status"] == "in_progress" and row["progress"]["total"] == 41 and "started" in events(hr, person.id)
    with hr.db.sessions() as db:
        stored = db.get(OnboardingPerson, person.id).answers
        assert stored.startswith("fernet:") and "Verma" not in stored  # encrypted at rest


def test_submitting_needs_every_answer_and_happens_once(hr):
    person = start(hr)
    client = sign_in(hr, person)
    view = call(client, "GET", ME + "/me")
    body = {"answers": view["answers"], "revision": 0, "form_version": 0}
    refused = call(client, "POST", ME + "/submit", 422, json=body)["detail"]
    assert refused["problems"]["father_name"] == "This is required." and refused["problems"]["doc_aadhaar"] == "Upload this document."
    assert refused["problems"]["skills.0.skill"] == "This is required." and refused["problems"]["education.0.institution"]
    assert "PAN card yet" in refused["problems"]["doc_pan"]
    call(client, "GET", ME + "/company", 403)  # not before the form is in
    upload_all(client, view["form"])
    body["answers"] = good_answers(view["form"], view["answers"])
    assert call(client, "POST", ME + "/submit", json={**body, "revision": 5}, status=409)
    assert call(client, "POST", ME + "/submit", json=body) == {"ok": True}
    assert call(client, "POST", ME + "/submit", json=body) == {"ok": True, "already": True}
    call(client, "PUT", ME + "/answers", 409, json=body)
    upload(client, "doc_noc", status=409)
    view = call(client, "GET", ME + "/me")
    assert view["state"] == "finished" and "form" not in view and "answers" not in view
    assert view["finish"]["headline"] == "You're all set, Asha!" and "Your personal laptop" in [b["title"] for b in view["finish"]["bring"]]
    # Coming back later, from the same link, opens the ending page.
    assert call(sign_in(hr, person), "GET", ME + "/me")["state"] == "finished"
    notes = {e.to_address: e.subject for e in emails(hr, kind="onboarding_note")}
    assert set(notes) == {person.email, "hr@walkweltech.com"} and notes["hr@walkweltech.com"] == "Joining form received: Asha Verma"
    assert call(hr.admin, "GET", HR + "/summary") == {"questions": 0, "submitted": 1}
    row = call(hr.admin, "GET", HR)["people"][0]
    assert row["status"] == "submitted" and row["is_new"] and row["progress"] == {"done": 41, "total": 41}


def test_a_submitted_form_stays_open_to_its_owner_past_the_deadline(hr):
    person = start(hr)
    client = complete(hr, person)
    skip_wait(hr, person.id, expires_at=now() - 1)
    assert call(client, "GET", ME + "/me")["state"] == "finished"


# ---------------------------------------------------------------- documents

def test_documents_are_checked_by_content_stored_encrypted_and_only_shown_to_their_owner(hr, tmp_path):
    person, other = start(hr), start(hr, "Ravi Kumar", "ravi@example.edu")
    client, stranger = sign_in(hr, person), sign_in(hr, other)
    row = upload(client, "doc_aadhaar", PDF + b"SECRET-CONTENT", "..\\..\\My Aadhaar <1>.PDF")
    assert row["name"] == "My Aadhaar 1.pdf" and row["kind"] == "pdf" and row["needs_password"] is False
    stored = [p for p in (tmp_path / "media" / "onboarding").rglob("*") if p.is_file()]
    assert len(stored) == 1 and b"SECRET-CONTENT" not in stored[0].read_bytes() and stored[0].name == row["id"]
    own = call(client, "GET", f"{ME}/files/{row['id']}")
    assert own.content == PDF + b"SECRET-CONTENT" and own.headers["content-type"] == "application/pdf" and own.headers["x-content-type-options"] == "nosniff"
    call(stranger, "GET", f"{ME}/files/{row['id']}", 404)
    call(stranger, "DELETE", f"{ME}/files/{row['id']}", 404)
    cases = [("doc_photo", PDF, "photo.jpg", "Upload a JPG or PNG photo here."), ("doc_aadhaar", b"MZ\x90" * 50, "card.pdf", "can't be read"),
             ("doc_aadhaar", b"<html><script>alert(1)</script>", "card.pdf", "can't be read"), ("doc_aadhaar", b"", "card.pdf", "empty"),
             ("doc_photo", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 50, "IMG.HEIC", "HEIC"), ("doc_aadhaar", docx(), "a.docx", "Upload a PDF or a JPG or PNG photo here."),
             ("doc_aadhaar", b"%PDF-" + b"0" * (5 * 1024 * 1024 + 1), "big.pdf", "Upload one of 5 MB or less"), ("doc_resume", JPG, "cv.jpg", "Upload a PDF or a Word document here.")]
    for field, data, name, says in cases:
        assert says in upload(client, field, data, name, 422)["detail"], name
    for field in ("full_name", "missing"):
        upload(client, field, status=409)
    assert upload(client, "doc_resume", docx(), "My CV.docx")["kind"] == "docx"
    assert upload(client, "doc_aadhaar", b"%PDF-1.6 /Encrypt 5 0 R", "locked.pdf")["needs_password"] is True
    assert "up to 2 files" in upload(client, "doc_aadhaar", status=409)["detail"]
    assert len(call(client, "GET", ME + "/me")["files"]["doc_aadhaar"]) == 2
    call(client, "DELETE", f"{ME}/files/{row['id']}")
    assert not stored[0].exists() and len(call(client, "GET", ME + "/me")["files"]["doc_aadhaar"]) == 1
    call(client, "GET", f"{ME}/files/{row['id']}", 404)
    assert client.post(f"{ME}/files?field=doc_noc", content=b"%PDF-" + b"0" * (10 * 1024 * 1024)).status_code == 413


def test_an_upload_that_cannot_be_recorded_leaves_no_file_behind(hr, tmp_path, monkeypatch):
    client = sign_in(hr, start(hr))
    monkeypatch.setattr(onboarding, "_refresh_progress", lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        upload(client, "doc_noc")
    assert [p for p in (tmp_path / "media").rglob("*") if p.is_file()] == []
    with hr.db.sessions() as db:
        assert db.scalar(select(func.count()).select_from(OnboardingFile)) == 0


# ---------------------------------------------------------------- HR reviews

def test_hr_reads_downloads_approves_and_the_history_shows_it(hr):
    person = start(hr)
    complete(hr, person)
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    items = {i["id"]: i for s in detail["sections"] for i in s["items"]}
    assert items["full_name"]["value"] == "Asha Verma" and items["dob"]["value"] == "17 May 2004" and items["declaration"]["value"] == "Agreed"
    assert items["languages"]["rows"][0]["language"] == "English" and items["doc_photo"]["files"][0]["kind"] == "png"
    assert call(hr.admin, "GET", HR + "/summary")["submitted"] == 0  # opening it clears "new"
    photo = items["doc_photo"]["files"][0]["id"]
    shown = call(hr.admin, "GET", f"{HR}/files/{photo}")
    assert shown.content == png() and shown.headers["content-disposition"].startswith("inline")
    assert call(hr.admin, "GET", f"{HR}/files/{photo}?download=1").headers["content-disposition"].startswith("attachment")
    pdf = call(hr.admin, "GET", f"{HR}/people/{person.id}/form.pdf")
    document = PdfReader(io.BytesIO(pdf.content))
    text = " ".join(" ".join(page.extract_text() for page in document.pages).split())
    assert len(document.pages[0].images) == 1  # their photo in the corner
    for expected in ("Internship joining form", "Asha Verma", "asha.verma@example.edu", "17 May 2004", "Declaration & signature", "Signed on",
                     "I certify that the information", "Passport-size photograph.png", "handle securely"):
        assert expected in text, expected
    call(hr.admin, "PUT", f"{HR}/people/{person.id}/note", json={"note": "Great fit"})
    assert call(hr.admin, "POST", f"{HR}/people/{person.id}/approve")["status"] == "approved"
    call(hr.admin, "POST", f"{HR}/people/{person.id}/approve", 409)
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    assert detail["note"] == "Great fit" and detail["approved_by"] == "reviewer"
    kinds = [e["kind"] for e in detail["events"]]
    assert {"added", "email", "code_sent", "verified", "uploaded", "submitted", "viewed", "downloaded", "approved"} <= set(kinds)


def test_hr_can_ask_for_changes_and_the_candidate_corrects_and_resubmits(hr):
    person = start(hr)
    client = complete(hr, person)
    call(hr.admin, "POST", f"{HR}/people/{person.id}/reopen", 422, json={"note": "  "})
    result = call(hr.admin, "POST", f"{HR}/people/{person.id}/reopen", json={"note": "Your Aadhaar photo is blurred.\nPlease upload it again."})
    assert result["status"] == "changes" and result["emailed"] and "blurred" in emails(hr, kind="onboarding_note")[-1].text_body
    call(hr.admin, "POST", f"{HR}/people/{person.id}/reopen", 409, json={"note": "Again"})
    view = call(client, "GET", ME + "/me")
    assert view["state"] == "form" and "blurred" in view["changes_note"] and view["answers"]["father_name"]  # everything still there
    assert view["answers"]["declaration"] is True
    old = view["files"]["doc_aadhaar"][0]["id"]
    call(client, "DELETE", f"{ME}/files/{old}")
    upload(client, "doc_aadhaar", PDF, "clear.pdf")
    call(client, "POST", ME + "/submit", json={"answers": view["answers"], "revision": view["revision"], "form_version": view["form_version"]})
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    assert detail["status"] == "submitted" and detail["submissions"] == 2 and detail["is_new"] and "resubmitted" in [e["kind"] for e in detail["events"]]


def test_downloads_for_everyone(hr):
    asha, ravi, late = start(hr), start(hr, "=Ravi Kumar", "ravi@example.edu", "91234 56789"), start(hr, "Late Comer", "late@example.edu", "91234 56780")
    call(hr.admin, "GET", HR + "/export.zip", 404)
    complete(hr, asha), complete(hr, ravi)
    response = call(hr.admin, "GET", HR + "/export.csv")
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == 3 and {r["Status"] for r in rows} == {"Submitted", "Not started"}
    first = next(r for r in rows if r["Name"] == "Asha Verma")
    assert first["Full name (as per Aadhaar)"] == "Asha Verma" and first["Date of birth"] == "17 May 2004" and first["Aadhaar card (front and back)"].endswith(".pdf")
    assert "Language: English, Written: Basic" in first["Languages you know"] and " | " in first["Languages you know"]
    assert next(r for r in rows if r["Email"] == "ravi@example.edu")["Name"] == "'=Ravi Kumar"  # never run as a formula
    with zipfile.ZipFile(io.BytesIO(call(hr.admin, "GET", HR + "/export.zip").content)) as archive:
        names = archive.namelist()
        assert archive.testzip() is None and "Asha Verma/Asha Verma - joining form.pdf" in names and len({n.split("/")[0] for n in names}) == 2
        assert archive.read(next(n for n in names if n.startswith("Asha Verma/Aadhaar"))) == PDF
    with zipfile.ZipFile(io.BytesIO(call(hr.admin, "GET", f"{HR}/export.zip?ids={asha.id}").content)) as archive:
        assert "Asha Verma - joining form.pdf" in archive.namelist() and len(archive.namelist()) == 12
    # A document lost from the disk is reported inside the download, not skipped silently.
    with hr.db.sessions() as db:
        lost = db.scalars(select(OnboardingFile).where(OnboardingFile.person_id == asha.id, OnboardingFile.field_id == "doc_pan")).one()
    files.remove([lost.path])
    with zipfile.ZipFile(io.BytesIO(call(hr.admin, "GET", f"{HR}/export.zip?ids={asha.id}").content)) as archive:
        assert "PAN card" in archive.read("MISSING DOCUMENTS.txt").decode()
    assert len(call(hr.admin, "GET", f"{HR}/export.csv?ids={late.id}").text.splitlines()) == 2


def test_a_download_survives_someone_being_deleted_or_changed_meanwhile(hr, monkeypatch):
    asha, ravi, zoya = start(hr), start(hr, "Ravi Kumar", "ravi@example.edu", "91234 56789"), start(hr, "Zoya Khan", "zoya@example.edu", "91234 56780")
    complete(hr, asha), complete(hr, ravi), complete(hr, zoya)

    def meanwhile(name, act):
        """Run ``act`` once, just before the server uses ``name``: another administrator at the same moment."""
        original, done = getattr(onboarding_admin, name), []

        def wrapped(*args, **kwargs):
            if not done:
                done.append(1)
                act()
            return original(*args, **kwargs)
        monkeypatch.setattr(onboarding_admin, name, wrapped)

    other = lambda person: lambda: call(hr.admin, "DELETE", f"{HR}/people/{person.id}")  # noqa: E731
    meanwhile("_csv_entry", other(ravi))
    rows = list(csv.DictReader(io.StringIO(call(hr.admin, "GET", HR + "/export.csv").content.decode("utf-8-sig"))))
    assert {r["Name"] for r in rows} >= {"Asha Verma", "Zoya Khan"}
    assert events(hr, asha.id).count("downloaded") == 1
    call(hr.admin, "GET", f"{HR}/people/{ravi.id}", 404)
    meanwhile("_pdf", lambda: call(hr.admin, "PUT", f"{HR}/people/{asha.id}/note", json={"note": "Changed while downloading"}))
    call(hr.admin, "GET", f"{HR}/people/{asha.id}/form.pdf")
    # Deleted after the download was noted but before their folder was reached: the others still arrive.
    meanwhile("_form_of", other(zoya))
    with zipfile.ZipFile(io.BytesIO(call(hr.admin, "GET", HR + "/export.zip").content)) as archive:
        assert archive.testzip() is None and {n.split("/")[0] for n in archive.namelist()} == {"Asha Verma"}
    log = onboarding_admin._log_download
    monkeypatch.setattr(onboarding_admin, "_log_download", lambda *a, **k: (log(*a, **k), call(hr.admin, "DELETE", f"{HR}/people/{asha.id}")) and None)
    assert "no longer" in call(hr.admin, "GET", f"{HR}/export.zip?ids={asha.id}", 404)["detail"]


def test_deleting_someone_removes_everything_they_gave_us(hr, tmp_path):
    person, other = start(hr), start(hr, "Ravi Kumar", "ravi@example.edu")
    client = complete(hr, person)
    call(client, "POST", ME + "/messages", 201, json={"body": "Hello?"})
    upload(sign_in(hr, other), "doc_noc")
    call(hr.admin, "DELETE", f"{HR}/people/{person.id}")
    call(hr.admin, "GET", f"{HR}/people/{person.id}", 404)
    call(client, "GET", ME + "/me", 401)
    with hr.db.sessions() as db:
        for model in (OnboardingFile, OnboardingMessage, OnboardingEvent, OnboardingSession):
            assert db.scalar(select(func.count()).select_from(model).where(model.person_id == person.id)) == 0
        assert db.scalar(select(func.count()).select_from(OutboundEmail).where(OutboundEmail.onboarding_id == person.id)) == 0
        assert db.scalars(select(Audit).where(Audit.action == "onboarding.delete")).one().subject_id == person.id
    left = [p for p in (tmp_path / "media" / "onboarding").rglob("*") if p.is_file()]
    assert len(left) == 1 and left[0].parent.name == other.id
    start(hr)  # the same person can be onboarded again


def test_correcting_an_email_address_replaces_the_link(hr):
    person, other = start(hr), start(hr, "Ravi Kumar", "ravi@example.edu")
    client = sign_in(hr, person)
    body = {"name": "Asha V", "email": "asha.new@example.edu", "phone": person.phone}
    assert call(hr.admin, "PUT", f"{HR}/people/{person.id}", 409, json={**body, "email": other.email})
    refused = call(hr.admin, "PUT", f"{HR}/people/{person.id}", 422, json={**body, "phone": "12", "email": "x"})["detail"]["fields"]
    assert set(refused) == {"phone", "email"}
    row = call(hr.admin, "PUT", f"{HR}/people/{person.id}", json=body)
    assert row["new_link"] and row["email_status"] == "not_sent" and row["email"] == "asha.new@example.edu"
    call(client, "GET", ME + "/me", 401)
    assert call(client, "POST", ME + "/open", json={"token": person.token})["state"] == "invalid"
    assert not call(hr.admin, "PUT", f"{HR}/people/{person.id}", json={**body, "phone": "90000 11111"})["new_link"]
    call(hr.admin, "POST", HR + "/send", json={"ids": [person.id]})
    assert emails(hr, kind="onboarding", status="queued")[-1].to_address == "asha.new@example.edu"


# ---------------------------------------------------------------- questions

def test_questions_and_replies(hr):
    person = start(hr)
    client = sign_in(hr, person)
    call(client, "POST", ME + "/messages", 422, json={"body": "   "})
    call(client, "POST", ME + "/messages", 422, json={"body": "x" * 2001})
    sent = call(client, "POST", ME + "/messages", 201, json={"body": "Is the office open on Saturday?\n<b>Thanks</b>"})
    assert sent["messages"][0]["sender"] == "candidate" and sent["messages"][0]["body"].endswith("<b>Thanks</b>")
    call(client, "POST", ME + "/messages", 201, json={"body": "Also, is there parking?"})
    alerts = [e for e in emails(hr, kind="onboarding_note") if e.to_address == "hr@walkweltech.com"]
    assert len(alerts) == 1 and "&lt;b&gt;" in alerts[0].html_body  # one alert per waiting conversation, and never as HTML
    assert call(hr.admin, "GET", HR + "/summary")["questions"] == 1
    thread = call(hr.admin, "GET", HR + "/questions")["threads"][0]
    assert thread["question_status"] == "open" and thread["unread"] == 2 and len(thread["messages"]) == 2
    call(hr.admin, "POST", f"{HR}/people/{person.id}/messages", 422, json={"body": ""})
    assert call(hr.admin, "POST", f"{HR}/people/{person.id}/messages", 201, json={"body": "Monday to Friday."})["emailed"]
    assert "Monday to Friday." in emails(hr, kind="onboarding_note", to_address=person.email)[-1].text_body
    mine = call(client, "GET", ME + "/messages")["messages"]
    assert mine[-1]["sender"] == "hr" and mine[-1]["read"] is False and "author" not in mine[-1] and mine[0]["read"] is True
    call(client, "POST", ME + "/messages/read")
    assert call(client, "GET", ME + "/messages")["messages"][-1]["read"] is True
    assert call(hr.admin, "GET", HR + "/summary")["questions"] == 0
    call(client, "POST", ME + "/messages", 201, json={"body": "Thanks!"})
    assert call(hr.admin, "POST", f"{HR}/people/{person.id}/messages/close")["question_status"] == "closed"
    for _ in range(onboarding.MESSAGES_PER_HOUR - 3):
        call(client, "POST", ME + "/messages", 201, json={"body": "More"})
    call(client, "POST", ME + "/messages", 429, json={"body": "Too many"})


def test_the_company_brief_opens_after_submitting(hr):
    person = start(hr)
    client = complete(hr, person)
    brief = call(client, "GET", ME + "/company")
    assert brief["headline"] and [b["kind"] for b in brief["blocks"]][:2] == ["stats", "quote"]
    call(client, "GET", ME + "/company")
    assert events(hr, person.id).count("read_company") == 1

    def hide(value):
        value["blocks"][0]["hidden"] = True
    save_part(hr, "company", hide)
    assert "stats" not in [b["kind"] for b in call(client, "GET", ME + "/company")["blocks"]]


def test_the_brief_links_to_the_website(hr):
    client = complete(hr, start(hr))
    brief = call(client, "GET", ME + "/company")
    assert (brief["site"], brief["site_label"]) == ("https://walkweltech.com", "Visit walkweltech.com")

    def saved(site, label=""):
        value = save_part(hr, "company", lambda v: v.update(site=site, site_label=label))["value"]
        return value["site"], value["site_label"]
    assert saved("walkweltech.com/careers", "See our openings") == ("https://walkweltech.com/careers", "See our openings")
    assert saved("https://www.Walkweltech.com:443/a?b=c#d") == ("https://www.Walkweltech.com:443/a?b=c#d", "Visit walkweltech.com")
    # Candidates click on it, so it is an ordinary web page or it isn't saved.
    for bad in ("javascript:alert(1)", "javascript://walkweltech.com/%0aalert(1)", "data:text/html,hi", "mailto:hr@walkweltech.com", "ftp://walkweltech.com",
                "https://walkweltech.com@evil.example", "https://walkweltech", "https://walk weltech.com", 'https://walkweltech.com/"onclick="x', "//walkweltech.com"):
        assert "site" in save_part(hr, "company", lambda v: v.update(site=bad), 422)["detail"]["fields"], bad
    assert saved("", "Visit us") == ("", "Visit us")  # no address, no link
    assert call(client, "GET", ME + "/company")["site"] == ""
    # A brief saved before the link existed gets it, with everything else as HR left it.
    with hr.db.sessions.begin() as db:
        row = db.get(OnboardingConfig, "company")
        row.value = {k: v for k, v in {**row.value, "headline": "Hello"}.items() if not k.startswith("site")}
    brief = call(client, "GET", ME + "/company")
    assert (brief["headline"], brief["site"]) == ("Hello", "https://walkweltech.com")
    # An admin page opened before the link existed saves a brief without one: that's no wish to remove it.
    save_part(hr, "company", lambda v: {k: x for k, x in {**v, "headline": "Hi"}.items() if not k.startswith("site")})
    brief = call(client, "GET", ME + "/company")
    assert (brief["headline"], brief["site"], brief["site_label"]) == ("Hi", "https://walkweltech.com", "Visit walkweltech.com")


def test_the_ending_page_shows_the_joining_day(hr):
    person = start(hr)
    client = complete(hr, person)
    assert "hour by hour" in emails(hr, kind="onboarding_note", to_address=person.email)[0].text_body
    day = call(client, "GET", ME + "/me")["day"]
    # Walkwel's own induction-day itinerary, in order.
    assert [(s["start"], s["end"], s["title"], len(s["items"])) for s in day["stops"]] == [
        ("09:30", "11:30", "Arrival and registration", 4), ("11:30", "12:30", "Induction session", 2),
        ("12:30", "14:30", "Formalities, office tour and lunch", 3), ("14:30", "17:00", "Meet your mentors and managers", 3),
        ("17:00", "18:30", "Leadership interaction", 2), ("18:30", "", "Day closure with HR", 1)]
    assert [f["title"] for f in day["facts"]] == ["Please bring", "Dress code", "Venue"] and day["closing"] == "See you soon, Asha!"
    assert day["starts_at"] == datetime(2027, 1, 18, 4, 0, tzinfo=timezone.utc).timestamp()  # 9:30 am in India, wherever the server is

    def change(value):
        value.update(date="", closing="Bye {name}", stops=[
            {"id": "late", "start": "14:00", "end": "", "icon": "no-such-icon", "title": "Tea", "items": [{"title": " Cake ", "text": ""}, {"title": "", "text": ""}]},
            {"id": "early", "start": "10:15", "end": "14:00", "icon": "key", "title": "Keys", "text": "Two\nlines"},
            {"id": "secret", "start": "10:15", "end": "", "icon": "key", "title": "Not decided yet", "hidden": True}])
    save_part(hr, "day", change)
    day = call(client, "GET", ME + "/me")["day"]
    assert [s["id"] for s in day["stops"]] == ["early", "late"] and day["starts_at"] is None and day["closing"] == "Bye Asha Verma"
    assert day["stops"][1]["icon"] == "star" and day["stops"][1]["items"] == [{"icon": "star", "title": "Cake", "text": ""}]
    assert [s["id"] for s in call(hr.admin, "GET", HR + "/config")["day"]["value"]["stops"]] == ["early", "secret", "late"]

    save_part(hr, "day", lambda v: v.update(show=False))
    assert call(client, "GET", ME + "/me")["day"] is None
    complete(hr, start(hr, "Ravi Kumar", "ravi@example.edu", "9876501234"))
    assert "hour by hour" not in emails(hr, kind="onboarding_note", to_address="ravi@example.edu")[0].text_body


def test_the_joining_day_is_checked(hr):
    def stop(**changes):
        return lambda v: v["stops"][1].update(changes)
    for change, field in ((stop(start=""), "stop.induction.start"), (stop(start="25:00"), "stop.induction.start"), (stop(start="9:30"), "stop.induction.start"),
                          (stop(start="09:30"), "stop.induction.start"), (stop(end="11:30"), "stop.induction.end"), (stop(end="noon"), "stop.induction.end"),
                          (stop(title=" "), "stop.induction.title"), (stop(items=[{"title": "", "text": "Where?"}]), "stop.induction.items"),
                          (stop(id="arrival"), "stops"), (stop(id="../x"), "stops"), (lambda v: v.update(stops=[]), "stops"),
                          (lambda v: v.update(stops=v["stops"] * 3), "stops"), (lambda v: [s.update(hidden=True) for s in v["stops"]] and None, "stops"),
                          (lambda v: v.update(date="18/01/2027"), "date"), (lambda v: v.update(date="2027-02-30"), "date"),
                          (lambda v: v.update(date="0027-01-18"), "date"),
                          (lambda v: v.update(headline=""), "headline"), (lambda v: v.update(closing="Bye {nickname}"), "closing"),
                          (lambda v: v["facts"].append({"title": "", "text": "A pen"}), "facts")):
        assert field in save_part(hr, "day", change, 422)["detail"]["fields"], field
    assert save_part(hr, "day", stop(icon=["star"]))["value"]["stops"][1]["icon"] == "star"  # nothing odd is kept
    save_part(hr, "day", lambda v: v.update(show=False, stops=[]))  # switched off, it may be empty
    call(hr.admin, "PUT", HR + "/config/day", 409, json={"version": 0, "value": content.default("day")})
    with hr.db.sessions() as db:
        assert {row.subject_id for row in db.scalars(select(Audit).where(Audit.action == "onboarding.config"))} == {"day"}


# ---------------------------------------------------------------- customising

def test_hr_can_change_the_form_and_candidates_get_the_new_one(hr):
    person = start(hr)
    client = sign_in(hr, person)
    view = call(client, "GET", ME + "/me")
    view["answers"]["father_name"], view["answers"]["dob"] = "Raj Verma", "2004-05-17"
    call(client, "PUT", ME + "/answers", json={"answers": view["answers"], "revision": 0, "form_version": 0})

    def change(form):
        personal = form["sections"][0]["fields"]
        personal[:] = [f for f in personal if f["id"] != "guardian_phone"]                       # remove
        next(f for f in personal if f["id"] == "dob")["hidden"] = True                            # hide
        next(f for f in personal if f["id"] == "father_name").update(required=False, label="Dad") # rename, make optional
        personal.append({"id": "shirt", "type": "select", "label": "T-shirt size", "options": ["S", "M", "L"], "default": "M"})
        form["sections"].insert(1, {"id": "extra", "title": "A few extras", "icon": "star", "fields": [
            {"id": "hobbies", "type": "list", "label": "Hobbies", "item_label": "hobby", "fields": [{"id": "what", "type": "text", "label": "What"}]},
            {"id": "licence", "type": "file", "label": "Driving licence", "accept": ["pdf"], "max_mb": 1, "required": False}]})
    saved = save_part(hr, "form", change)
    assert saved["version"] == 1 and saved["filling"] == 1 and saved["updated_by"] == "reviewer"
    # Submitting the old form is refused, saving tells the page to reload, and nothing typed is lost.
    stale = {"answers": good_answers(view["form"], view["answers"]), "revision": 1, "form_version": 0}
    assert "updated this form" in call(client, "POST", ME + "/submit", 409, json=stale)["detail"]
    assert call(client, "PUT", ME + "/answers", json={**stale, "answers": view["answers"]})["form_version"] == 1
    view = call(client, "GET", ME + "/me")
    fields = {f["id"]: f for s in view["form"]["sections"] for f in s["fields"]}
    assert "guardian_phone" not in fields and "dob" not in fields and fields["father_name"]["label"] == "Dad" and view["form"]["sections"][1]["title"] == "A few extras"
    assert view["answers"]["father_name"] == "Raj Verma" and view["answers"]["shirt"] == "M" and view["answers"]["hobbies"] == [{"what": ""}]
    assert "1 MB" in upload(client, "licence", b"%PDF-" + b"0" * (1024 * 1024), status=422)["detail"]
    save_part(hr, "form", lambda form: next(f for f in form["sections"][0]["fields"] if f["id"] == "dob").pop("hidden") and None)
    view = call(client, "GET", ME + "/me")
    assert view["answers"]["dob"] == "2004-05-17"  # shown again, with the answer given before
    upload_all(client, view["form"])
    call(client, "POST", ME + "/submit", json={"answers": good_answers(view["form"], view["answers"]), "revision": view["revision"], "form_version": 2})
    # A submitted form is kept as it was, whatever HR changes later.
    save_part(hr, "form", lambda form: form["sections"].pop(1) and None)
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    assert "A few extras" in [s["title"] for s in detail["sections"]] and any(i["label"] == "Hobbies" for s in detail["sections"] for i in s["items"])
    assert "Hobbies" in call(hr.admin, "GET", HR + "/export.csv").text


def test_a_form_that_would_not_work_is_refused_with_the_place_to_fix(hr):
    base = {"title": "T", "sections": [{"id": "s", "title": "S", "fields": [{"id": "a", "type": "text", "label": "A"}]}]}
    field = base["sections"][0]["fields"][0]
    cases = [({"label": ""}, "label"), ({"type": "magic"}, "type"), ({"type": "select", "options": []}, "options"), ({"type": "file", "accept": ["exe"]}, "accept"),
             ({"type": "list", "fields": []}, "fields"), ({"min_length": 50, "max_length": 10}, "min_length"), ({"type": "number", "min": 5, "max": 1}, "min"),
             ({"type": "number", "min": 5, "default": "2"}, "default"), ({"type": "note", "text": ""}, "text"), ({"type": "list", "fields": [{"id": "x", "type": "file", "label": "F"}]}, "type")]
    for change, part in cases:
        form = {**base, "sections": [{**base["sections"][0], "fields": [{**field, **change}]}]}
        refused = call(hr.admin, "PUT", HR + "/config/form", 422, json={"version": 0, "value": form})["detail"]
        assert refused["message"] and any(p["part"] == part and p["section"] == "s" and p["field"] == "a" for p in refused["fields"]["form"]), (change, refused)
    for form in ({}, {"title": "T", "sections": []}, {"title": "T", "sections": [{"id": "s", "title": "S", "fields": []}]},
                 {"title": "T", "sections": [{**base["sections"][0]}, {**base["sections"][0]}]}):
        call(hr.admin, "PUT", HR + "/config/form", 422, json={"version": 0, "value": form})
    # Limits hold whatever a browser sends, and unknown settings are dropped.
    odd = {**base, "evil": 1, "sections": [{**base["sections"][0], "fields": [{**field, "type": "file", "accept": ["pdf", "exe"], "max_mb": 999, "max_files": 999, "onclick": "x"}]}]}
    saved = call(hr.admin, "PUT", HR + "/config/form", json={"version": 0, "value": odd})["value"]
    assert "evil" not in saved and saved["sections"][0]["fields"][0] == {"id": "a", "type": "file", "label": "A", "help": "", "width": "full", "required": True,
                                                                        "accept": ["pdf"], "max_mb": 10, "max_files": 10}
    call(hr.admin, "PUT", HR + "/config/form", 409, json={"version": 0, "value": base})  # someone saved in between


def test_hr_writes_the_emails(hr):
    def change(value):
        value.update(subject="Hello {first_name}", body="Dear {name},\nplease visit\n\n{link}\n\nby {deadline}. Help: {hr_email} https://walkweltech.com.", button="Let's go",
                     sender_name="Priya, Walkwel", reply_to="People@Walkwel.example")
    save_part(hr, "email", change)
    person = start(hr, "K. Asha <b>", "asha@example.edu")
    email = emails(hr, kind="onboarding")[0]
    assert email.subject == "Hello Asha" and email.reply_to == "people@walkwel.example" and email.from_name == "Priya, Walkwel"
    assert "Let&#x27;s go" in email.html_body and "K. Asha &lt;b&gt;" in email.html_body and f'href="{person.link}"' in email.html_body
    assert 'href="https://walkweltech.com"' in email.html_body  # the full stop after it isn't part of the address
    for change, field in ((dict(body="No link here"), "body"), (dict(subject=""), "subject"), (dict(subject="{link}"), "subject"), (dict(body="{link} {salary}"), "body"),
                          (dict(reply_to="nope"), "reply_to"), (dict(reminder_body="x"), "reminder_body")):
        refused = save_part(hr, "email", lambda value: value.update(change) or value, 422)["detail"]
        assert field in refused["fields"], change
    call(hr.admin, "POST", HR + "/send", json={"ids": [person.id], "reminder": True})
    assert emails(hr, kind="onboarding", status="queued")[0].subject.startswith("Reminder:") and len(emails(hr, kind="onboarding", status="cancelled")) == 1
    draft = {**content.default("email"), "subject": "Draft for {name}"}
    preview = call(hr.admin, "POST", HR + "/email/preview", json={"value": draft, "person_id": person.id})
    assert preview["subject"] == "Draft for K. Asha <b>" and "example-link" in preview["text"] and person.token not in preview["html"]
    test = call(hr.admin, "POST", HR + "/email/test", 202, json={"value": draft, "to": "HR@walkwel.example"})
    row = emails(hr, kind="test")[0]
    assert row.subject == "[Test] Draft for Asha Verma" and row.to_address == "hr@walkwel.example"
    assert call(hr.admin, "GET", f"{HR}/email/test/{test['id']}")["status"] == "queued"
    call(hr.admin, "POST", HR + "/email/test", 422, json={"value": draft, "to": "nobody"})


def test_the_ending_page_company_brief_and_options_are_checked(hr):
    save_part(hr, "finish", lambda v: v.update(headline="Done, {first_name}!", bring=[{"title": "ID", "note": ""}, {"title": "", "note": ""}]))
    assert call(hr.admin, "GET", HR + "/config")["finish"]["value"]["bring"] == [{"title": "ID", "note": ""}]
    assert "headline" in save_part(hr, "finish", lambda v: v.update(headline=""), 422)["detail"]["fields"]
    photo = "data:image/png;base64," + base64.b64encode(png()).decode()
    save_part(hr, "company", lambda v: v["blocks"].append({"id": "office", "kind": "photo", "title": "Our office", "text": "", "image": photo}))
    for image in ("", "https://evil.example/x.png", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64," + base64.b64encode(b"<svg>").decode(),
                  "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 500_000).decode()):
        assert "block.bad" in save_part(hr, "company", lambda v: v["blocks"].append({"id": "bad", "kind": "photo", "title": "", "image": image}), 422)["detail"]["fields"]
    assert "block.t" in save_part(hr, "company", lambda v: v["blocks"].append({"id": "t", "kind": "text", "title": "Empty"}), 422)["detail"]["fields"]
    for change, field in ((dict(contact_email=""), "contact_email"), (dict(link_days=0), "link_days"), (dict(link_days="7"), "link_days"), (dict(notify_email=""), "notify_email"),
                          (dict(contact_phone="abc"), "contact_phone")):
        assert field in save_part(hr, "options", lambda v: v.update(change), 422)["detail"]["fields"]
    save_part(hr, "options", lambda v: v.update(link_days=30, notify_email="", notify_submitted=False, notify_question=False))
    person = start(hr)
    assert (call(hr.admin, "GET", HR)["people"][0]["expires_at"] - now()) / 86400 > 29
    client = complete(hr, person)
    call(client, "POST", ME + "/messages", 201, json={"body": "Hi"})
    assert {e.to_address for e in emails(hr, kind="onboarding_note")} == {person.email}  # alerts are off
    call(hr.admin, "PUT", HR + "/config/nothing", 422, json={"version": 0, "value": {}})


# ---------------------------------------------------------------- the worker, and a changed key

class Outbox:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    def __call__(self, config):
        return self

    def send(self, message, row):
        if self.error:
            raise self.error
        self.sent.append((row.kind, str(message["From"]), str(message["Reply-To"]), row))

    def close(self):
        pass


def test_a_code_is_sent_before_everything_else_and_then_forgotten(hr):
    people = [start(hr, f"Person Number{i}", f"p{i}@example.edu") for i in range(12)]
    ask_code(hr, people[0])
    outbox = Outbox()
    sender = MailSender(hr.db, config_source=lambda: MailConfig(provider="smtp", sender="hr@walkwel.example", sender_name="Talent", per_minute=600), transport_factory=outbox)
    assert sender.run_once() == 10 and outbox.sent[0][0] == "onboarding_code" and outbox.sent[1][0] == "onboarding"
    assert outbox.sent[1][1] == "Walkwel HR Team <hr@walkwel.example>" and outbox.sent[1][2] == "hr@walkweltech.com"
    code = emails(hr, kind="onboarding_code")[0]
    assert code.status == "sent" and code.text_body == "" and code.html_body == ""
    assert call(TestClient(hr.app), "POST", ME + "/code/status", json={"token": people[0].token})["state"] == "sent"
    rows = {p["email"]: p for p in call(hr.admin, "GET", HR)["people"]}
    assert sorted({r["email_status"] for r in rows.values()}) == ["queued", "sent"] and sum(r["emails_sent"] for r in rows.values()) == 9
    # A refused address shows on that person; a code that waited too long is dropped, not delivered late.
    failing = MailSender(hr.db, config_source=sender.config_source, transport_factory=Outbox(MailError("rejected", "No such mailbox")))
    failing.run_once()
    assert "No such mailbox" in {p["email_error"] for p in call(hr.admin, "GET", HR)["people"]}
    ask_code(hr, people[1])
    with hr.db.sessions.begin() as db:
        db.scalars(select(OutboundEmail).where(OutboundEmail.kind == "onboarding_code", OutboundEmail.status == "queued")).one().created_at = now() - 700
    late = Outbox()
    MailSender(hr.db, config_source=sender.config_source, transport_factory=late).run_once()
    assert late.sent == [] and [e.text_body for e in emails(hr, kind="onboarding_code", status="cancelled")] == [""]
    assert call(TestClient(hr.app), "POST", ME + "/code/status", json={"token": people[1].token})["state"] == "failed"


class Microsoft:
    """Microsoft 365's two addresses (sign-in and sendMail), answering as they really do."""

    def __init__(self):
        self.signed_in, self.sent, self.answers = 0, [], []

    def __call__(self, request):
        if request.url.host == "login.microsoftonline.com":
            assert request.url.path == "/walkwel.onmicrosoft.com/oauth2/v2.0/token" and b"client_secret=m365-secret" in request.content
            self.signed_in += 1
            return httpx.Response(200, json={"access_token": f"token-{self.signed_in}", "expires_in": 3600})
        assert request.url.path == "/v1.0/users/hr@walkwel.example/sendMail" and request.headers["Authorization"] == f"Bearer token-{self.signed_in}"
        if self.answers:
            return self.answers.pop(0)
        self.sent.append(json.loads(request.content))
        return httpx.Response(202)

    def take(self):
        """What was sent since last time: {address: message}."""
        sent, self.sent = self.sent, []
        return {m["message"]["toRecipients"][0]["emailAddress"]["address"]: SimpleNamespace(
            subject=m["message"]["subject"], html=m["message"]["body"]["content"], kind=m["message"]["body"]["contentType"], kept=m["saveToSentItems"],
            reply_to=[r["emailAddress"]["address"] for r in m["message"].get("replyTo", [])]) for m in sent}


@pytest.fixture
def microsoft(platform):  # noqa: F811
    """Email sent through Microsoft 365, as in production, by the real sender."""
    call(platform.admin, "PUT", PREFIX + "/admin/mail-settings", json={
        "version": 0, "provider": "microsoft365", "sender": "hr@walkwel.example", "sender_name": "Walkwel", "per_minute": 600,
        "tenant_id": "walkwel.onmicrosoft.com", "client_id": "11111111-2222-3333-4444-555555555555", "client_secret": "m365-secret"})
    server = Microsoft()
    sender = MailSender(platform.db, http=httpx.Client(transport=httpx.MockTransport(server)))

    def deliver():
        while sender.run_once():
            pass
        return server.take()
    return SimpleNamespace(admin=platform.admin, app=platform.app, db=platform.db, server=server, deliver=deliver)


def test_every_onboarding_email_goes_out_through_microsoft_365(microsoft):
    hr = microsoft
    assert call(hr.admin, "GET", HR)["mail"] | {"provider": "microsoft365", "sender": "hr@walkwel.example", "ready": True} == call(hr.admin, "GET", HR)["mail"]
    call(hr.admin, "POST", HR + "/email/test", 202, json={"to": "me@walkwel.example", "value": call(hr.admin, "GET", HR + "/config")["email"]["value"], "reminder": False})
    assert hr.deliver()["me@walkwel.example"].subject.startswith("[Test] ")

    person = start(hr)
    link = hr.deliver()[person.email]
    assert link.kind == "HTML" and person.link in link.html and "Asha" in link.subject and link.reply_to == ["hr@walkweltech.com"] and link.kept
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    assert detail["email_status"] == "sent" and detail["emails_sent"] == 1

    client, _ = ask_code(hr, person)
    code = latest_code(hr)
    message = hr.deliver()[person.email]
    # Its digits are only in the message itself: not in the subject, and not left in the mailbox's Sent Items or the outbox.
    assert f"{code[:3]} {code[3:]}" in message.html and code not in message.subject and message.kept is False
    assert emails(hr, kind="onboarding_code")[-1].text_body == "" and call(client, "POST", ME + "/code/status", json={"token": person.token})["state"] == "sent"
    call(client, "POST", ME + "/verify", json={"token": person.token, "code": code})

    view = call(client, "GET", ME + "/me")
    upload_all(client, view["form"])
    call(client, "POST", ME + "/submit", json={"answers": good_answers(view["form"], view["answers"]), "revision": view["revision"], "form_version": view["form_version"]})
    sent = hr.deliver()
    assert "received" in sent[person.email].subject and "Asha Verma" in sent["hr@walkweltech.com"].subject and set(sent) == {person.email, "hr@walkweltech.com"}

    call(client, "POST", ME + "/messages", 201, json={"body": "Where do I park <my> scooter?"})
    alert = hr.deliver()["hr@walkweltech.com"]
    assert "question" in alert.subject and "&lt;my&gt; scooter?" in alert.html
    call(hr.admin, "POST", f"{HR}/people/{person.id}/messages", 201, json={"body": "Basement two."})
    assert "Basement two." in hr.deliver()[person.email].html
    call(hr.admin, "POST", f"{HR}/people/{person.id}/reopen", json={"note": "Your Aadhaar photo is blurred."})
    assert "Your Aadhaar photo is blurred." in hr.deliver()[person.email].html
    call(hr.admin, "POST", HR + "/send", json={"ids": [person.id], "reminder": True})
    assert person.link in hr.deliver()[person.email].html
    assert hr.server.signed_in == 1 and {e.status for e in emails(hr)} == {"sent"}  # one sign-in serves them all


def test_microsoft_365_trouble_is_shown_and_nothing_is_lost(microsoft):
    hr = microsoft
    person = start(hr)
    client, _ = ask_code(hr, person)
    state = lambda: call(client, "POST", ME + "/code/status", json={"token": person.token})["state"]  # noqa: E731
    # Asked to slow down: the code waits and goes out by itself.
    hr.server.answers = [httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"code": "ApplicationThrottled", "message": "Slow down"}})]
    assert hr.deliver() == {} and state() in {"queued", "sending"}
    time.sleep(1.1)
    assert person.email in hr.deliver() and state() == "sent"
    # The app's permission is taken away: HR reads why, and a candidate isn't left waiting for a code.
    call(hr.admin, "POST", HR + "/send", json={"ids": [person.id], "reminder": False})
    hr.server.answers = [httpx.Response(403, json={"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}})]
    assert hr.deliver() == {}
    status = call(hr.admin, "GET", HR)["mail"]
    assert status["ready"] is False and "Mail.Send" in status["reason"]
    skip_wait(hr, person.id)
    assert "can't send emails" in ask_code(hr, person, 503)[1]["detail"]
    # Fixed in Microsoft 365, and "Resume sending" (or saving the settings) lets the waiting email go.
    call(hr.admin, "POST", PREFIX + "/admin/mail/resume")
    assert person.link in hr.deliver()[person.email].html


def test_a_changed_server_key_is_explained_and_loses_nothing(hr, monkeypatch):
    person = start(hr)
    client = complete(hr, person)
    monkeypatch.setenv("CODZO_SECRET_KEY", "another-key")
    detail = call(hr.admin, "GET", f"{HR}/people/{person.id}")
    assert "encryption key" in detail["unreadable"] and detail["sections"] == []
    for path in (f"/people/{person.id}/form.pdf", "/export.csv", "/export.zip"):
        assert "encryption key" in call(hr.admin, "GET", HR + path, 503)["detail"]
    assert "new link" in call(hr.admin, "POST", f"{HR}/people/{person.id}/link", 409)["detail"]
    assert call(client, "GET", ME + "/me")["state"] == "finished"
    monkeypatch.setenv("CODZO_SECRET_KEY", "another-key, onboarding-test-key")
    assert call(hr.admin, "GET", f"{HR}/people/{person.id}")["sections"]
    call(hr.admin, "GET", HR + "/export.zip")


def test_a_page_is_served_for_every_onboarding_link(platform, monkeypatch, tmp_path):  # noqa: F811
    import codzo.api as api
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "index.html").write_text("<html>app</html>")
    monkeypatch.setattr(api, "STATIC", tmp_path)
    client = TestClient(platform.app)
    for path in ("/onboarding", "/onboarding/abc123"):
        page = client.get(path)
        assert page.status_code == 200 and "app" in page.text and page.headers["x-frame-options"] == "DENY"
