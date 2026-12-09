"""Invite-only assessments: reading invitation lists, the list API, the join check, the
invitation message, and sending invitation emails (outbox, pacing, retries, SMTP, Graph)."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from codzo.platform import invitations as invitations_api
from codzo.platform import mail
from codzo.platform.database import Invitation, MaintenanceTask, OutboundEmail
from codzo.platform.invite_csv import parse_invite_csv
from codzo.platform.mail import (DEFAULT_BODY, DEFAULT_SUBJECT, GraphTransport, MailConfig, MailError, MailSender, SmtpTransport,
                                 build_message, mail_config, pacing, render, template_problems)
from smtp_sink import FakeSmtpServer
from test_platform import PREFIX, assessment, join, platform  # noqa: F401  (fixture)

HEADER = "Name,Roll No,Email,Course"
STUDENTS = ("Asha Verma,21CS001,asha@college.example,B.Tech CSE",
            "Ravi Kumar,21CS002,ravi@college.example,B.Tech CSE",
            "Meera Nair,21EC003,meera@college.example,B.Tech ECE")


@pytest.fixture(autouse=True)
def server_settings(monkeypatch):
    """The server-level settings email still reads from the environment, cleared; and a key,
    so saved passwords are sealed as on a real server."""
    for name in ("CODZO_INVITE_LINK_BASE", "CODZO_MAIL_TIMEZONE", "CODZO_PUBLIC_ORIGIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODZO_SECRET_KEY", "test-only-secret-key")


SMTP_SETTINGS = {"provider": "smtp", "sender": "placements@college.example", "sender_name": "", "reply_to": "",
                 "per_minute": 600, "smtp_host": "smtp.college.example", "smtp_port": 587, "smtp_security": "starttls",
                 "smtp_username": "placements", "smtp_password": "secret"}


def configure_mail(platform, **changes):
    """Save email settings on the Email settings page (SMTP_SETTINGS, with these changes)."""
    version = platform.admin.get(PREFIX + "/admin/mail-settings").json()["version"]
    response = platform.admin.put(PREFIX + "/admin/mail-settings", json={**SMTP_SETTINGS, **changes, "version": version})
    assert response.status_code == 200, response.text
    return response.json()


def saved_config(platform):
    with platform.db.sessions() as db:
        return mail_config(db)


@pytest.fixture
def mailbox(platform, monkeypatch):
    """Email on, sent to a local SMTP server that keeps what it receives."""
    server = FakeSmtpServer()
    configure_mail(platform, smtp_host="127.0.0.1", smtp_port=server.port, smtp_security="none")
    monkeypatch.setenv("CODZO_INVITE_LINK_BASE", "https://talent.example.com")
    yield server
    server.close()


def csv_bytes(*rows, header=HEADER, newline="\n") -> bytes:
    return (newline.join([header, *rows]) + newline).encode()


def url(a, path=""):
    return PREFIX + f"/admin/assessments/{a['id']}{path}"


def upload(platform, a, data, *, mode="add", skip_invalid=False, status=200):
    response = platform.admin.post(url(a, f"/invitations/import?mode={mode}&skip_invalid={str(skip_invalid).lower()}"), content=data)
    assert response.status_code == status, response.text
    return response.json()


def preview(platform, a, data, *, mode="add"):
    response = platform.admin.post(url(a, f"/invitations/preview?mode={mode}"), content=data)
    assert response.status_code == 200, response.text
    return response.json()


def panel(platform, a):
    response = platform.admin.get(url(a, "/invitations"))
    assert response.status_code == 200, response.text
    return response.json()


def invite_only(platform, rows=STUDENTS, **overrides):
    """A published invite-only assessment with these students on its list."""
    a = assessment(platform, publish=False, **overrides)
    upload(platform, a, csv_bytes(*rows))
    response = platform.admin.post(url(a, "/publish"), json={"access": "invite_only"})
    assert response.status_code == 200, response.text
    return response.json()


def try_join(platform, a, *, roll="21CS001", **overrides):
    client = TestClient(platform.app)
    body = {"join_code": a["join_code"], "roll_number": roll, "name": "Asha Verma", "course": "B.Tech CSE",
            "phone": "+91 98765 43210", "email": "asha@college.example", "pin": "private-pin-123", **overrides}
    return client, client.post(PREFIX + "/candidate/join", json=body)


def send(platform, a, scope="unsent", ids=(), status=200):
    response = platform.admin.post(url(a, "/invitations/send"), json={"scope": scope, "ids": list(ids)})
    assert response.status_code == status, response.text
    return response.json()


def emails(platform):
    with platform.db.sessions() as db:
        rows = db.scalars(select(OutboundEmail).order_by(OutboundEmail.created_at, OutboundEmail.to_address)).all()
        return [SimpleNamespace(**{c.key: getattr(r, c.key) for c in OutboundEmail.__table__.columns}) for r in rows]


def invitation(platform, email):
    with platform.db.sessions() as db:
        row = db.scalar(select(Invitation).where(Invitation.email == email))
        return SimpleNamespace(**{c.key: getattr(row, c.key) for c in Invitation.__table__.columns})


def make_due(platform):
    with platform.db.sessions.begin() as db:
        db.execute(update(OutboundEmail).where(OutboundEmail.status == "queued").values(next_attempt_at=0))


class Scripted:
    """A transport that answers each send from a script: None delivers, a MailError is raised.
    ``by_address`` answers for one recipient (the order within a batch is not fixed)."""

    def __init__(self, *outcomes, by_address=None):
        self.outcomes = list(outcomes)
        self.by_address = dict(by_address or {})
        self.sent = []

    def send(self, message, row):
        if row.to_address in self.by_address:
            outcome = self.by_address.pop(row.to_address)
        else:
            outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        self.sent.append(row.to_address)

    def close(self):
        pass


# ---------------------------------------------------------------- reading the file

def test_parser_reads_a_typical_excel_export():
    data = ("﻿Student Name,Roll No.,E-mail ID,Course\r\n"
            "  Asha Verma ,21cs001, ASHA@College.Example ,B.Tech CSE\r\n"
            "Ravi Kumar,21CS002,Ravi Kumar <ravi@college.example>,B.Tech CSE\r\n"
            "\"Nair, Meera\",21EC003,mailto:meera@college.example,B.Tech ECE\r\n"
            ",,,\r\n"
            "Zero​Width,21EC004,zw@college.example,B.Tech ECE\r\n").encode()
    parsed = parse_invite_csv(data)
    assert not parsed.problems and not parsed.invalid
    assert parsed.columns == {"name": "Student Name", "roll_number": "Roll No.", "email": "E-mail ID", "course": "Course"}
    assert [(r.line, r.name, r.roll_number, r.email) for r in parsed.rows] == [
        (2, "Asha Verma", "21CS001", "asha@college.example"),
        (3, "Ravi Kumar", "21CS002", "ravi@college.example"),
        (4, "Nair, Meera", "21EC003", "meera@college.example"),
        (6, "ZeroWidth", "21EC004", "zw@college.example"),
    ]
    assert parsed.summary()["ready"] == 4


def test_parser_finds_the_header_below_title_lines_with_any_separator():
    data = csv_bytes("Asha Verma;21CS001;asha@college.example;B.Tech CSE", header="Name;Roll No;Email;Course")
    data = b"Batch 1 - placement drive\nDecember 2026\n\n" + data
    parsed = parse_invite_csv(data)
    assert not parsed.problems
    assert parsed.rows[0].email == "asha@college.example" and parsed.rows[0].line == 5
    assert any("Ignored 2 lines above the header" in n for n in parsed.notes)
    tabbed = parse_invite_csv(b"Name\tRoll No\tEmail\tCourse\tPhone\nAsha\t21CS001\tasha@college.example\tCSE\t98765\n")
    assert tabbed.rows[0].course == "CSE" and any("Phone" in n for n in tabbed.notes)


def test_parser_reads_windows_and_utf16_encodings():
    ansi = parse_invite_csv(csv_bytes("Zoë D'Souza,21CS001,zoe@college.example,B.Tech CSE").decode().encode("cp1252"))
    assert ansi.rows[0].name == "Zoë D'Souza" and any("Windows (ANSI)" in n for n in ansi.notes)
    utf16 = parse_invite_csv(csv_bytes("Zoë,21CS001,zoe@college.example,CSE", header="Name\tRoll No\tEmail\tCourse")
                             .decode().replace(",", "\t").encode("utf-16"))
    assert not utf16.problems and utf16.rows[0].name == "Zoë"


@pytest.mark.parametrize("data, says", [
    (b"", "empty"),
    (b"PK\x03\x04rest-of-a-zip", "Excel workbook"),
    (b"%PDF-1.7", "PDF"),
    (b"Name,Roll No,Email,Course\n", "No students"),
    (b"Name,Roll No,Email\nAsha,21CS001,asha@college.example\n", "Missing column: Course"),
    (b"Name,Email,Course\nAsha,asha@college.example,CSE\n", "Missing column: Roll No"),
    (b"Name,Roll No,Email,Email ID,Course\nAsha,1,a@college.example,b@college.example,CSE\n", "Two columns look like the Email"),
    (b"first,second,third\n1,2,3\n", "Couldn't find the header row"),
    (b"Name,Roll No,Email,Course\nA,1,a@x.example,C\x00\n", "unreadable"),
])
def test_parser_refuses_files_it_cannot_use(data, says):
    parsed = parse_invite_csv(data)
    assert parsed.problems and says in " ".join(parsed.problems), parsed.problems
    assert not parsed.importable


def test_parser_limits_the_rows_and_prefers_course_over_branch():
    rows = [f"Student {i},R{i},s{i}@college.example,CSE" for i in range(4)]
    assert "more than 3" in parse_invite_csv(csv_bytes(*rows), max_rows=3).problems[0]
    parsed = parse_invite_csv(csv_bytes("Asha,21CS001,asha@college.example,CSE,Computer", header="Name,Roll No,Email,Course,Branch"))
    assert not parsed.problems and parsed.rows[0].course == "CSE"


def test_parser_reports_each_bad_line():
    parsed = parse_invite_csv(csv_bytes(
        "Asha Verma,21CS001,asha@college.example,CSE",
        ",21CS002,blank.name@college.example,CSE",
        "Bad Email,21CS003,bad.email@,CSE",
        "Two Emails,21CS004,one@college.example; two@college.example,CSE",
        "Excel Roll,2.11E+11,excel@college.example,CSE",
        "Comma, Name,21CS006,comma@college.example,CSE",
        "Long Name" + "x" * 130 + ",21CS007,long@college.example,CSE",
        "No Email,21CS008,,CSE",
    ))
    errors = {r.line: " ".join(r.errors) for r in parsed.rows}
    assert errors[2] == ""
    assert "Name is empty" in errors[3]
    assert "bad.email@" in errors[4]
    assert "one email address per student" in errors[5]
    assert "changed by Excel" in errors[6]
    assert "more values than there are columns" in errors[7]
    assert "longer than 120" in errors[8]
    assert "Email is empty" in errors[9]
    assert [r.line for r in parsed.importable] == [2]


def test_parser_skips_exact_repeats_and_flags_conflicting_ones():
    parsed = parse_invite_csv(csv_bytes(
        "Asha Verma,21CS001,asha@college.example,CSE",
        "ASHA VERMA,21cs001,Asha@College.example,cse",  # the same student again
        "Ravi Kumar,21CS002,ravi@college.example,CSE",
        "Ravi K,21CS009,ravi@college.example,CSE",  # same email, other details
        "Meera Nair,21CS001,meera@college.example,ECE",  # a roll number twice, other emails
    ))
    rows = {r.line: r for r in parsed.rows}
    assert rows[3].duplicate_of == 2 and not rows[3].errors and "line 2" in rows[3].warnings[0]
    assert "same email with different details" in rows[4].errors[0] and "same email" in rows[5].errors[0]
    assert "also on line 2" in rows[6].warnings[0] and rows[6].importable
    summary = parsed.summary()
    assert (summary["ready"], summary["invalid"], summary["duplicates"]) == (2, 2, 1)


# ---------------------------------------------------------------- the list

def test_preview_saves_nothing_and_import_needs_clean_rows_or_skipping(platform):
    a = assessment(platform, publish=False)
    data = csv_bytes(*STUDENTS, "No Email,21CS009,,CSE")
    shown = preview(platform, a, data)
    assert (shown["ready"], shown["invalid"], shown["current_size"]) == (3, 1, 0)
    assert shown["plan"]["added"] == 3 and shown["plan"]["list_size"] == 3
    assert [r["outcome"] for r in shown["rows"]] == ["new", "new", "new", "skipped"]
    assert panel(platform, a)["counts"]["total"] == 0
    refused = platform.admin.post(url(a, "/invitations/import"), content=data)
    assert refused.status_code == 422 and "line 5" in refused.json()["detail"]
    saved = upload(platform, a, data, skip_invalid=True)
    assert (saved["added"], saved["skipped_invalid"], saved["list_size"]) == (3, 1, 3)
    listed = panel(platform, a)
    assert listed["counts"] == {"total": 3, "joined": 0, "not_sent": 3, "queued": 0, "sent": 0, "failed": 0}
    assert {i["email"] for i in listed["invitations"]} == {"asha@college.example", "ravi@college.example", "meera@college.example"}
    bad_file = platform.admin.post(url(a, "/invitations/import"), content=b"PK\x03\x04")
    assert bad_file.status_code == 422 and "Excel" in bad_file.json()["detail"]


def test_adding_updates_details_and_replacing_keeps_students_who_joined(platform):
    a = invite_only(platform)
    join(platform, a, roll="21CS002", email="ravi@college.example")
    changed = csv_bytes("Asha Verma,21CS001,asha@college.example,B.Tech AI", "Kiran Rao,21CS010,kiran@college.example,B.Tech CSE")
    plan = preview(platform, a, changed)["plan"]
    assert (plan["added"], plan["updated"], plan["unchanged"], plan["removed"], plan["list_size"]) == (1, 1, 0, 0, 4)
    upload(platform, a, changed)
    assert invitation(platform, "asha@college.example").course == "B.Tech AI"
    plan = preview(platform, a, changed, mode="replace")["plan"]
    assert (plan["removed"], plan["kept_joined"], plan["list_size"]) == (1, 1, 3)  # Meera goes; Ravi joined, so stays
    saved = upload(platform, a, changed, mode="replace")
    assert saved["removed"] == 1
    assert {i["email"] for i in panel(platform, a)["invitations"]} == {"asha@college.example", "ravi@college.example", "kiran@college.example"}


def test_students_can_be_added_edited_and_removed_one_at_a_time(platform):
    a = invite_only(platform)
    added = platform.admin.post(url(a, "/invitations"), json={"name": " Kiran  Rao ", "email": " Kiran@College.Example ",
                                                              "roll_number": "21cs010", "course": "CSE"})
    assert added.status_code == 201, added.text
    assert (added.json()["name"], added.json()["email"], added.json()["roll_number"]) == ("Kiran Rao", "kiran@college.example", "21CS010")
    again = platform.admin.post(url(a, "/invitations"), json={"name": "Kiran", "email": "kiran@college.example"})
    assert again.status_code == 409
    invalid = platform.admin.post(url(a, "/invitations"), json={"name": "Kiran", "email": "kiran@"})
    assert invalid.status_code == 422 and invalid.json()["detail"][0]["loc"] == ["body", "email"]
    kiran = added.json()["id"]
    moved = platform.admin.put(url(a, f"/invitations/{kiran}"), json={"name": "Kiran Rao", "email": "kiran.rao@college.example"})
    assert moved.status_code == 200 and moved.json()["email"] == "kiran.rao@college.example"
    taken = platform.admin.put(url(a, f"/invitations/{kiran}"), json={"name": "Kiran Rao", "email": "asha@college.example"})
    assert taken.status_code == 409
    join(platform, a, roll="21CS001", email="asha@college.example")
    asha = next(i for i in panel(platform, a)["invitations"] if i["email"] == "asha@college.example")
    locked = platform.admin.put(url(a, f"/invitations/{asha['id']}"), json={"name": "Asha", "email": "asha2@college.example"})
    assert locked.status_code == 409 and "already joined" in locked.json()["detail"]
    renamed = platform.admin.put(url(a, f"/invitations/{asha['id']}"), json={"name": "Asha V", "email": "asha@college.example"})
    assert renamed.status_code == 200
    removed = platform.admin.delete(url(a, f"/invitations/{asha['id']}"))
    assert removed.json() == {"removed": True, "joined": True}
    assert platform.admin.delete(url(a, f"/invitations/{asha['id']}")).status_code == 404
    assert panel(platform, a)["counts"]["total"] == 3


def test_invite_only_needs_a_list_and_shows_on_the_assessment(platform):
    a = assessment(platform, publish=False)
    refused = platform.admin.post(url(a, "/publish"), json={"access": "invite_only"})
    assert refused.status_code == 422 and "invitation list" in refused.json()["detail"]
    assert platform.admin.put(url(a, "/access"), json={"access": "invite_only"}).status_code == 422
    upload(platform, a, csv_bytes(*STUDENTS))
    assert platform.admin.put(url(a, "/access"), json={"access": "invite_only"}).json() == {"access": "invite_only"}
    published = platform.admin.post(url(a, "/publish"))  # no body keeps the access chosen before
    assert published.status_code == 200 and published.json()["access"] == "invite_only"
    listed = next(x for x in platform.admin.get(PREFIX + "/admin/assessments").json() if x["id"] == a["id"])
    assert (listed["access"], listed["invited_count"]) == ("invite_only", 3)
    assert assessment(platform)["access"] == "open"


def test_list_limits_and_archived_assessments(platform, monkeypatch):
    a = assessment(platform, publish=False)
    too_big = platform.admin.post(url(a, "/invitations/preview"), content=b"x" * (2 * 1024 * 1024 + 1))
    assert too_big.status_code == 413
    monkeypatch.setattr(invitations_api, "MAX_LIST", 2)
    assert "at most 2" in preview(platform, a, csv_bytes(*STUDENTS))["problems"][0]
    assert "at most 2" in upload(platform, a, csv_bytes(*STUDENTS), status=422)["detail"]
    monkeypatch.setattr(invitations_api, "MAX_LIST", 5000)
    b = invite_only(platform)
    for action in ("close", "archive"):
        assert platform.admin.post(url(b, f"/{action}")).status_code == 200
    archived = platform.admin.post(url(b, "/invitations/import"), content=csv_bytes(*STUDENTS))
    assert archived.status_code == 409 and "archived" in archived.json()["detail"]
    assert panel(platform, b)["counts"]["total"] == 3  # still readable


def test_preview_points_out_students_invited_to_another_batch(platform):
    invite_only(platform, title="Batch 1")
    second = assessment(platform, publish=False, title="Batch 2")
    rows = preview(platform, second, csv_bytes(STUDENTS[0], "Kiran Rao,21CS010,kiran@college.example,CSE"))["rows"]
    assert rows[0]["warnings"] == ["Also invited to “Batch 1”."] and rows[1]["warnings"] == []


# ---------------------------------------------------------------- joining

def test_invite_only_join_checks_the_email(platform):
    a = invite_only(platform)
    client, response = try_join(platform, a, email="  ASHA@college.example ")
    assert response.status_code == 200, response.text
    assert invitation(platform, "asha@college.example").candidate_id is not None
    # Not on the list: refused beside the email field.
    _, response = try_join(platform, a, roll="21CS099", email="stranger@college.example")
    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail[0]["loc"] == ["body", "email"] and "isn't on the invitation list" in detail[0]["msg"]
    # One attempt per email: another roll number with the same email is refused.
    _, response = try_join(platform, a, roll="21CS050", email="asha@college.example")
    assert response.status_code == 409 and response.json()["detail"][0]["loc"] == ["body", "email"]
    # Signing in again: the same roll number needs the same email.
    _, response = try_join(platform, a, email="ravi@college.example")
    assert response.status_code == 403 and "different email" in response.json()["detail"][0]["msg"]
    _, response = try_join(platform, a, email="asha@college.example")
    assert response.status_code == 200
    counts = panel(platform, a)["counts"]
    assert (counts["joined"], counts["total"]) == (1, 3)
    joined = next(i for i in panel(platform, a)["invitations"] if i["email"] == "asha@college.example")
    assert joined["joined"] and joined["joined_at"]


def test_open_assessments_still_let_anyone_join_and_mark_the_invited(platform):
    a = assessment(platform, publish=False)
    upload(platform, a, csv_bytes(*STUDENTS))
    a = platform.admin.post(url(a, "/publish"), json={"access": "open"}).json()
    assert a["access"] == "open"
    join(platform, a, roll="21CS099", email="stranger@college.example")
    join(platform, a, roll="21CS002", email="Ravi@college.example")
    assert panel(platform, a)["counts"]["joined"] == 1
    # Switching to invite only takes effect for the next join at once.
    assert platform.admin.put(url(a, "/access"), json={"access": "invite_only"}).status_code == 200
    _, response = try_join(platform, a, roll="21CS098", email="stranger2@college.example")
    assert response.status_code == 403, response.text
    _, response = try_join(platform, a, roll="21CS099", email="stranger@college.example")
    assert response.status_code == 200  # an attempt that already began goes on
    assert platform.admin.put(url(a, "/access"), json={"access": "open"}).status_code == 200
    _, response = try_join(platform, a, roll="21CS098", email="stranger2@college.example")
    assert response.status_code == 200


# ---------------------------------------------------------------- the message

def test_message_rules_and_rendering():
    assert template_problems("", "") == ["Add a subject.", "Write the message."]
    problems = template_problems("Hi {nmae}", "Come along")
    assert "Unknown fill-in: {nmae}" in problems[0] and "Include {link} or {code}" in problems[1]
    assert template_problems("Line one\nline two", "{link}") == ["Keep the subject on one line."]
    assert template_problems(DEFAULT_SUBJECT, DEFAULT_BODY) == []
    values = {"name": "Asha <b>V</b> {code}", "email": "asha@college.example", "roll_number": "21CS001", "course": "CSE",
              "assessment": "Batch 1", "code": "AB12CD", "link": "https://talent.example.com/?code=AB12CD", "start_time": "",
              "end_time": "Tue, 15 Dec 2026, 5:00 PM IST", "duration": "90", "sender_name": "Talent by Walkwel"}
    message = render("  Invitation:\t{assessment} ", DEFAULT_BODY, values)
    assert message.subject == "Invitation: Batch 1"
    assert "Opens:" not in message.text and "Closes: Tue, 15 Dec 2026, 5:00 PM IST" in message.text
    assert message.text.startswith("Hi Asha <b>V</b> {code},")  # a value is never read as a fill-in
    assert "Asha &lt;b&gt;V&lt;/b&gt; {code}" in message.html and "<b>V</b>" not in message.html
    assert '<a href="https://talent.example.com/?code=AB12CD"' in message.html
    assert "\n\n\n" not in message.text


def test_message_is_saved_validated_and_previewed(platform, mailbox):
    a = assessment(platform, publish=False, title="Batch 1")
    shown = panel(platform, a)["message"]
    assert (shown["subject"], shown["body"], shown["is_default"]) == (DEFAULT_SUBJECT, DEFAULT_BODY, True)
    bad = platform.admin.put(url(a, "/invitation-message"), json={"subject": "Hi", "body": "No way to join"})
    assert bad.status_code == 422 and "{link}" in bad.json()["detail"]
    sample = platform.admin.post(url(a, "/invitation-message/preview"), json={"subject": "Hi {name}", "body": "Join: {link}"}).json()
    assert sample["sample"] and sample["subject"] == "Hi Asha Verma" and "?code=" in sample["text"]
    upload(platform, a, csv_bytes(*STUDENTS))
    saved = platform.admin.put(url(a, "/invitation-message"), json={"subject": " {assessment} for {name} ", "body": "Code {code}\n"})
    assert saved.json() == {"subject": "{assessment} for {name}", "body": "Code {code}", "is_default": False}
    shown = platform.admin.post(url(a, "/invitation-message/preview"), json={"subject": "{assessment} for {name}", "body": "Code {code}"}).json()
    assert not shown["sample"] and shown["to"] == "asha@college.example" and shown["subject"] == "Batch 1 for Asha Verma"
    reset = platform.admin.put(url(a, "/invitation-message"), json={"subject": DEFAULT_SUBJECT, "body": DEFAULT_BODY})
    assert reset.json()["is_default"] is True
    assert panel(platform, a)["message"]["is_default"] is True


# ---------------------------------------------------------------- sending

def test_sending_needs_email_set_up_and_a_live_assessment(platform, monkeypatch):
    a = assessment(platform, publish=False)
    upload(platform, a, csv_bytes(*STUDENTS))
    refused = send(platform, a, status=409)
    assert "Email isn't set up yet" in refused["detail"] and "Email settings page" in refused["detail"]
    assert panel(platform, a)["email"]["configured"] is False
    configure_mail(platform)
    assert panel(platform, a)["email"]["configured"] is True
    assert "Publish the assessment" in send(platform, a, status=409)["detail"]
    platform.admin.post(url(a, "/publish"))
    assert "CODZO_PUBLIC_ORIGIN" in send(platform, a, status=409)["detail"]  # the default message needs the link
    monkeypatch.setenv("CODZO_INVITE_LINK_BASE", "https://talent.example.com")
    assert send(platform, a)["queued"] == 3
    platform.admin.post(url(a, "/close"))
    assert "closed" in send(platform, a, "failed", status=409)["detail"]


def test_invitations_are_sent_once_and_can_be_resent_or_stopped(platform, mailbox):
    a = invite_only(platform, title="Batch 1")
    assert send(platform, a) == {"queued": 3, "skipped": 0}
    assert send(platform, a) == {"queued": 0, "skipped": 0}  # nothing is unsent any more
    counts = panel(platform, a)["counts"]
    assert (counts["queued"], counts["not_sent"]) == (3, 0)
    assert MailSender(platform.db).run_once() == 3
    received = mailbox.received()
    assert len(received) == 3 and mailbox.logins == ["placements"]
    message = next(m for m in received if m.recipients == ["asha@college.example"])
    assert message["From"] == "Talent by Walkwel <placements@college.example>"
    assert message["Subject"] == "Invitation: Batch 1" and message["Auto-Submitted"] == "auto-generated"
    text = message.get_body(("plain",)).get_content()
    assert f"https://talent.example.com/?code={a['join_code']}" in text and "Only invited email addresses can join" in text
    asha = invitation(platform, "asha@college.example")
    assert (asha.email_status, asha.emails_sent) == ("sent", 1) and asha.email_sent_at
    queued = send(platform, a, "selected", [asha.id, asha.id])
    assert queued == {"queued": 1, "skipped": 0}
    assert send(platform, a, "selected", [asha.id]) == {"queued": 0, "skipped": 1}  # already on its way
    stopped = platform.admin.post(url(a, "/invitations/cancel")).json()
    assert stopped == {"cancelled": 1, "sending": 0}
    assert invitation(platform, "asha@college.example").email_status == "sent"  # back to what it was
    assert MailSender(platform.db).run_once() == 0
    assert [e.status for e in emails(platform)].count("cancelled") == 1


def test_test_emails_go_first_and_say_so(platform, mailbox):
    a = invite_only(platform)
    send(platform, a)
    response = platform.admin.post(url(a, "/invitations/test"), json={"to": "Me@College.example", "subject": "Hi {name}",
                                                                       "body": "Try {link}"})
    assert response.status_code == 202 and response.json()["to"] == "me@college.example"
    bad = platform.admin.post(url(a, "/invitations/test"), json={"to": "me@college.example", "subject": "Hi", "body": "nothing"})
    assert bad.status_code == 422
    sent = Scripted()
    monkey_sender = MailSender(platform.db, transport_factory=lambda config: sent)
    monkey_sender.run_once()
    assert sent.sent[0] == "me@college.example"
    test = next(e for e in emails(platform) if e.kind == "test")
    assert test.subject == "[Test] Hi Asha Verma" and test.invitation_id is None
    assert panel(platform, a)["tests"][0]["status"] == "sent"


def test_temporary_failures_are_retried_and_then_given_up(platform, mailbox):
    a = invite_only(platform, rows=STUDENTS[:1])
    send(platform, a)
    script = Scripted(*[MailError("retry", "421 4.7.0 Try again later")] * mail.MAX_ATTEMPTS)
    sender = MailSender(platform.db, transport_factory=lambda config: script)
    for attempt in range(1, mail.MAX_ATTEMPTS + 1):
        assert sender.run_once() == 1
        (row,) = emails(platform)
        assert row.attempts == attempt
        if attempt < mail.MAX_ATTEMPTS:
            assert row.status == "queued" and row.next_attempt_at > time.time() + 20
            assert invitation(platform, row.to_address).email_error.startswith("Retrying: 421")
            assert sender.run_once() == 0  # not due yet
            make_due(platform)
    assert row.status == "failed" and row.last_error.startswith(f"Gave up after {mail.MAX_ATTEMPTS} tries")
    failed = invitation(platform, "asha@college.example")
    assert failed.email_status == "failed" and "421" in failed.email_error
    assert panel(platform, a)["counts"]["failed"] == 1


def test_rejected_addresses_fail_at_once_and_can_be_retried(platform, mailbox):
    a = invite_only(platform, rows=STUDENTS[:2])
    send(platform, a)
    script = Scripted(by_address={"asha@college.example": MailError("rejected", "550 5.1.1 User unknown")})
    sender = MailSender(platform.db, transport_factory=lambda config: script)
    assert sender.run_once() == 2
    statuses = {e.to_address: e.status for e in emails(platform)}
    assert statuses == {"asha@college.example": "failed", "ravi@college.example": "sent"}
    assert invitation(platform, "asha@college.example").email_error == "550 5.1.1 User unknown"
    assert send(platform, a, "failed") == {"queued": 1, "skipped": 0}
    assert sender.run_once() == 1
    asha = invitation(platform, "asha@college.example")
    assert (asha.email_status, asha.email_error) == ("sent", "")


def test_a_rate_limit_pauses_everyone_without_using_up_tries(platform, mailbox):
    a = invite_only(platform)
    send(platform, a)
    script = Scripted(None, MailError("pause", "452 4.3.2 rate limit exceeded", until=mail.now() + 120))
    sender = MailSender(platform.db, transport_factory=lambda config: script)
    assert sender.run_once() == 3
    rows = emails(platform)
    assert sorted(r.status for r in rows) == ["queued", "queued", "sent"]
    assert all(r.attempts == 0 for r in rows if r.status == "queued")
    status = panel(platform, a)["email"]
    assert status["paused_until"] > time.time() + 100 and "rate limit" in status["pause_reason"]
    assert sender.run_once() == 0
    with platform.db.sessions.begin() as db:
        db.get(MaintenanceTask, "mail").next_run_at = 0  # the pause is over
    assert sender.run_once() == 2
    assert panel(platform, a)["counts"]["sent"] == 3


def test_a_settings_problem_halts_until_fixed_or_resumed(platform, mailbox):
    a = invite_only(platform)
    send(platform, a)
    script = Scripted(MailError("halt", "535 5.7.8 Authentication unsuccessful"))
    sender = MailSender(platform.db, transport_factory=lambda config: script)
    assert sender.run_once() == 3
    assert all(e.status == "queued" and e.attempts == 0 for e in emails(platform))
    status = panel(platform, a)["email"]
    assert status["halted"] and "535" in status["halted_reason"]
    assert sender.run_once() == 0
    assert platform.admin.post(PREFIX + "/admin/mail/resume").status_code == 200
    script.outcomes = [MailError("halt", "535 again")]
    assert sender.run_once() == 3 and panel(platform, a)["email"]["halted"]
    configure_mail(platform, smtp_host="127.0.0.1", smtp_port=mailbox.port, smtp_security="none",
                   sender_name="Placement Cell")  # fixing the settings clears the halt
    assert not panel(platform, a)["email"]["halted"]
    assert sender.run_once() == 3
    assert panel(platform, a)["counts"]["sent"] == 3 and not panel(platform, a)["email"]["halted"]


def test_sending_is_paced_across_workers(platform, mailbox, monkeypatch):
    assert pacing(30) == (10, 5) and pacing(5) == (60, 5) and pacing(600) == (10, 100)
    configure_mail(platform, smtp_host="127.0.0.1", smtp_port=mailbox.port, smtp_security="none",
                   per_minute=12)  # two every ten seconds
    a = invite_only(platform, rows=[f"Student {i},R{i},s{i}@college.example,CSE" for i in range(5)])
    send(platform, a)
    clock = [time.time() // 10 * 10 + 1000]
    monkeypatch.setattr(mail, "now", lambda: clock[0])
    first, second = MailSender(platform.db), MailSender(platform.db)
    assert (first.run_once(), second.run_once(), first.run_once()) == (2, 0, 0)
    clock[0] += 10
    assert (second.run_once(), first.run_once()) == (2, 0)
    clock[0] += 10
    assert first.run_once() + second.run_once() == 1
    assert panel(platform, a)["counts"]["sent"] == 5


def test_an_email_held_by_a_stopped_worker_is_sent_by_another(platform, mailbox, monkeypatch):
    a = invite_only(platform, rows=STUDENTS[:1])
    send(platform, a)
    crashed = MailSender(platform.db)
    (held,) = crashed._claim(saved_config(platform), mail.now())
    other = MailSender(platform.db)
    assert other.run_once() == 0  # its lease still holds
    later = mail.now() + mail.LEASE_SECONDS + 1
    monkeypatch.setattr(mail, "now", lambda: later)
    assert other.run_once() == 1
    crashed._finish(held, None)  # the stopped worker comes back: its report is ignored
    (row,) = emails(platform)
    assert (row.status, row.attempts) == ("sent", 2)
    assert invitation(platform, "asha@college.example").emails_sent == 1


def test_a_changed_address_is_not_marked_by_an_old_email(platform, mailbox):
    a = invite_only(platform, rows=STUDENTS[:1])
    send(platform, a)
    sender = MailSender(platform.db)
    (held,) = sender._claim(saved_config(platform), mail.now())
    asha = invitation(platform, "asha@college.example")
    platform.admin.put(url(a, f"/invitations/{asha.id}"), json={"name": "Asha", "email": "asha.v@college.example"})
    sender._finish(held, None)
    moved = invitation(platform, "asha.v@college.example")
    assert (moved.email_status, moved.emails_sent) == ("not_sent", 0)


def test_deleting_an_assessment_removes_its_list_and_emails(platform, mailbox):
    a = invite_only(platform)
    send(platform, a)
    MailSender(platform.db).run_once()
    send(platform, a, "selected", [invitation(platform, "asha@college.example").id])
    platform.admin.post(url(a, "/close"))
    assert platform.admin.delete(url(a)).status_code == 200
    assert emails(platform) == []
    with platform.db.sessions() as db:
        assert db.scalar(select(Invitation)) is None


# ---------------------------------------------------------------- settings

def test_invitation_links_use_the_public_https_address(monkeypatch):
    monkeypatch.setenv("CODZO_PUBLIC_ORIGIN", "http://127.0.0.1:8078, https://talent.example.com/")
    assert mail.invite_link("AB12") == "https://talent.example.com/?code=AB12"
    monkeypatch.setenv("CODZO_INVITE_LINK_BASE", "https://exam.example.com/")
    assert mail.invite_link("AB12") == "https://exam.example.com/?code=AB12"
    monkeypatch.setenv("CODZO_MAIL_TIMEZONE", "+05:30")
    assert mail.format_time(1_765_794_600) == "Mon, 15 Dec 2025, 4:00 PM UTC+05:30"


# ---------------------------------------------------------------- SMTP and Microsoft 365

def _row(**overrides):
    return SimpleNamespace(**{"id": "0123456789abcdef0123", "kind": "invitation", "invitation_id": None,
                              "to_address": "asha@college.example", "to_name": "Asha Verma", "subject": "Invitation: Batch 1",
                              "text_body": "Hi Asha", "html_body": "<p>Hi Asha</p>", **overrides})


def smtp_config(port, **overrides):
    return MailConfig(**{"provider": "smtp", "sender": "placements@college.example", "sender_name": "Talent by Walkwel",
                         "smtp_host": "127.0.0.1", "smtp_port": port, "smtp_security": "none", "smtp_username": "placements",
                         "smtp_password": "secret", **overrides})


def smtp_outcome(config, row=None):
    transport = SmtpTransport(config, timeout=5)
    row = row or _row()
    try:
        transport.send(build_message(config, row), row)
        return None
    except MailError as exc:
        return exc
    finally:
        transport.close()


def test_smtp_sends_and_sorts_out_each_kind_of_refusal():
    server = FakeSmtpServer(rcpt={"gone@college.example": "550 5.1.1 User unknown",
                                  "full@college.example": "452 4.2.2 Mailbox full"})
    try:
        config = smtp_config(server.port)
        assert smtp_outcome(config) is None
        recipients, body = server.messages[0]
        assert recipients == ["asha@college.example"] and b"Subject: Invitation: Batch 1" in body
        assert smtp_outcome(config, _row(to_address="gone@college.example")).kind == "rejected"
        assert smtp_outcome(config, _row(to_address="full@college.example")).kind == "retry"
        wrong = smtp_outcome(smtp_config(server.port, smtp_password="wrong"))
        assert wrong.kind == "halt" and "535" in wrong.message and "username and password" in wrong.message
        server.data_reply = "451 4.7.0 Message submission rate for this client has exceeded the configured limit"
        paused = smtp_outcome(config)
        assert paused.kind == "pause" and paused.until > time.time()
        server.data_reply = "554 5.7.1 Message rejected as spam"
        assert smtp_outcome(config).kind == "rejected"
    finally:
        server.close()
    unreachable = smtp_outcome(smtp_config(server.port))
    assert unreachable.kind == "pause" and "Couldn't connect" in unreachable.message


def graph_transport(answer):
    calls = []

    def handle(request):
        calls.append(request)
        return answer(request, sum(1 for c in calls if c.url.host == request.url.host))

    config = MailConfig(provider="microsoft365", sender="placements@college.example", sender_name="Talent by Walkwel",
                        reply_to="help@college.example", tenant_id="tenant-id", client_id="client-id", client_secret="client-secret")
    return GraphTransport(config, httpx.Client(transport=httpx.MockTransport(handle)), tokens={}), calls


def token_then(send_answer):
    def answer(request, count):
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": f"token-{count}", "expires_in": 3600})
        return send_answer(request, count)
    return answer


def graph_outcome(transport):
    try:
        transport.send(None, _row())
        return None
    except MailError as exc:
        return exc


def test_microsoft_365_sends_through_graph():
    transport, calls = graph_transport(token_then(lambda request, count: httpx.Response(202)))
    assert graph_outcome(transport) is None and graph_outcome(transport) is None
    login, sent = calls[0], calls[1]
    assert login.url.path == "/tenant-id/oauth2/v2.0/token" and b"grant_type=client_credentials" in login.content
    assert sent.url.path == "/v1.0/users/placements@college.example/sendMail"
    assert sent.headers["Authorization"] == "Bearer token-1"
    payload = json.loads(sent.content)["message"]
    assert payload["toRecipients"] == [{"emailAddress": {"address": "asha@college.example", "name": "Asha Verma"}}]
    assert payload["body"] == {"contentType": "HTML", "content": "<p>Hi Asha</p>"}
    assert payload["replyTo"] == [{"emailAddress": {"address": "help@college.example"}}]
    assert sum(1 for c in calls if c.url.host == "login.microsoftonline.com") == 1  # the token is reused


@pytest.mark.parametrize("answer, kind, says", [
    (lambda r, n: httpx.Response(403, json={"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}}), "halt", "Mail.Send"),
    (lambda r, n: httpx.Response(404, json={"error": {"code": "ErrorInvalidUser", "message": "No mailbox"}}), "halt", "sender address"),
    (lambda r, n: httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"code": "ApplicationThrottled"}}), "pause", "slow down"),
    (lambda r, n: httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}}), "retry", "temporary"),
    (lambda r, n: httpx.Response(400, json={"error": {"code": "ErrorInvalidRecipients", "message": "Bad"}}), "rejected", "refused"),
])
def test_microsoft_365_refusals_are_sorted(answer, kind, says):
    transport, _ = graph_transport(token_then(answer))
    outcome = graph_outcome(transport)
    assert outcome.kind == kind and says in outcome.message, outcome.message
    if kind == "pause":
        assert 25 < outcome.until - time.time() <= 31


def test_microsoft_365_sign_in_problems():
    transport, calls = graph_transport(token_then(lambda request, count: httpx.Response(401) if count == 1 else httpx.Response(202)))
    assert graph_outcome(transport) is None  # a refused token is replaced once
    assert [c.url.host for c in calls].count("login.microsoftonline.com") == 2
    expired = lambda r, n: httpx.Response(401, json={"error": "invalid_client",  # noqa: E731
                                                     "error_description": "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: 1"})
    outcome = graph_outcome(graph_transport(expired)[0])
    assert outcome.kind == "halt" and "AADSTS7000215" in outcome.message and "Trace ID" not in outcome.message

    def offline(request, count):
        raise httpx.ConnectError("no route", request=request)
    assert graph_outcome(graph_transport(offline)[0]).kind == "pause"
