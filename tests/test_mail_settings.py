"""The Email settings page: saved settings (secrets sealed and never shown), checks on each
setting, two administrators editing at once, the connection check, test emails, and the
worker picking up a change without a restart."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from codzo.platform import mail, mail_settings, secret_box
from codzo.platform.database import Audit, MailSettings, MaintenanceTask, OutboundEmail
from codzo.platform.mail import MailConfig, MailError, MailSender, check_connection, config_from, settings_problems
from smtp_sink import FakeSmtpServer
from test_platform import PREFIX, platform  # noqa: F401  (fixture)

SETTINGS = PREFIX + "/admin/mail-settings"
PASSWORD = "Correct horse battery staple "  # a password may end with a space
SMTP = {"provider": "smtp", "sender": "Placements@College.example", "sender_name": "Placement Cell", "reply_to": "",
        "per_minute": 30, "smtp_host": "SMTP.College.example", "smtp_port": 587, "smtp_security": "starttls",
        "smtp_username": "placements", "smtp_password": PASSWORD, "tenant_id": "", "client_id": "", "client_secret": None}
M365 = {"provider": "microsoft365", "sender": "placements@college.example", "tenant_id": "college.onmicrosoft.com",
        "client_id": "1f2e3d4c-0000-1111-2222-333344445555", "client_secret": "client-secret-value"}


@pytest.fixture(autouse=True)
def server_key(monkeypatch):
    monkeypatch.setenv("CODZO_SECRET_KEY", "first-key")


def settings(platform):
    response = platform.admin.get(SETTINGS)
    assert response.status_code == 200, response.text
    return response.json()


def save(platform, status=200, version=None, **changes):
    body = {**SMTP, **changes, "version": settings(platform)["version"] if version is None else version}
    response = platform.admin.put(SETTINGS, json=body)
    assert response.status_code == status, response.text
    return response.json()


def stored(platform) -> MailSettings:
    with platform.db.sessions() as db:
        row = db.get(MailSettings, "default")
        db.expunge(row)
        return row


def saved_config(platform) -> MailConfig:
    with platform.db.sessions() as db:
        return mail.mail_config(db)


# ---------------------------------------------------------------- sealing secrets

def test_secrets_are_sealed_with_the_server_key_and_can_change_keys(monkeypatch):
    sealed = secret_box.seal(PASSWORD)
    assert sealed.startswith("fernet:") and PASSWORD.strip() not in sealed and secret_box.seal(PASSWORD) != sealed
    assert secret_box.unseal(sealed) == PASSWORD and secret_box.seal("") == "" and secret_box.unseal("") == ""
    tampered = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]
    with pytest.raises(secret_box.SecretUnreadable):
        secret_box.unseal(tampered)
    monkeypatch.setenv("CODZO_SECRET_KEY", "second-key")
    with pytest.raises(secret_box.SecretUnreadable):
        secret_box.unseal(sealed)  # another server's key
    monkeypatch.setenv("CODZO_SECRET_KEY", "second-key, first-key")  # changing keys: the old one still opens
    assert secret_box.unseal(sealed) == PASSWORD
    monkeypatch.delenv("CODZO_SECRET_KEY")
    assert not secret_box.can_seal() and secret_box.seal("x") == "plain:x" and secret_box.unseal("plain:x") == "x"
    with pytest.raises(secret_box.SecretUnreadable):
        secret_box.unseal(sealed)


# ---------------------------------------------------------------- the rules

def test_each_setting_is_checked_with_a_plain_reason():
    smtp = {**SMTP, "sender": "placements@college.example", "smtp_host": "smtp.college.example"}
    assert settings_problems(smtp) == {} and settings_problems({"provider": ""}) == {}
    cases = [
        ({"provider": "pigeon"}, "provider", "SMTP or Microsoft 365"),
        ({"sender": ""}, "sender", "address invitations are sent from"),
        ({"sender": "placements.college.example"}, "sender", "@"),
        ({"sender_name": "Placement\nCell"}, "sender_name", "line breaks"),
        ({"reply_to": "help@"}, "reply_to", "after the @"),
        ({"per_minute": 0}, "per_minute", "between 1 and 600"),
        ({"per_minute": 601}, "per_minute", "between 1 and 600"),
        ({"smtp_host": ""}, "smtp_host", "server's name"),
        ({"smtp_host": "smtp://smtp.college.example"}, "smtp_host", "no smtp://"),
        ({"smtp_host": "smtp.college.example:587"}, "smtp_host", "Port box"),
        ({"smtp_host": "smtp college"}, "smtp_host", "letters, digits"),
        ({"smtp_port": 0}, "smtp_port", "between 1 and 65535"),
        ({"smtp_port": 70000}, "smtp_port", "between 1 and 65535"),
        ({"smtp_security": "tls"}, "smtp_security", "STARTTLS"),
        ({"smtp_password": ""}, "smtp_password", "password for this username"),
        ({"smtp_username": ""}, "smtp_username", "username this password belongs to"),
    ]
    for change, name, says in cases:
        problems = settings_problems({**smtp, **change})
        assert name in problems and says in problems[name], (change, problems)
    # Email that's off needs nothing, but what's filled in must still make sense.
    assert settings_problems({"provider": "", "sender": "nope"}) == {"sender": settings_problems({**smtp, "sender": "nope"})["sender"]}
    m365 = {**M365}
    assert settings_problems(m365) == {}
    assert settings_problems({**m365, "tenant_id": "0b1c2d3e-0000-1111-2222-333344445555"}) == {}
    assert "tenant_id" in settings_problems({**m365, "tenant_id": "my tenant"})
    assert "client_id" in settings_problems({**m365, "client_id": "client"})
    assert set(settings_problems({"provider": "microsoft365", "sender": "a@b.example"})) == {"tenant_id", "client_id", "client_secret"}


def test_the_saved_settings_explain_what_stops_sending():
    assert "Email isn't set up yet" in config_from({}).problem and "Email settings page" in config_from({}).problem
    config = config_from({**SMTP, "sender": "placements@college.example", "smtp_host": "smtp.college.example", "sender_name": ""})
    assert config.configured and config.sender_name == "Talent by Walkwel"
    assert "secret" not in repr(config) and PASSWORD not in repr(config.summary())
    assert config.summary()["server"] == "smtp.college.example:587 (starttls)"
    broken = config_from({**SMTP, "smtp_host": "", "sender": "placements@college.example"})
    assert broken.problem.startswith("SMTP server: ") and broken.problem.endswith("Fix it on the Email settings page.")
    lost = config_from({**SMTP, "smtp_password": ""}, unreadable=["smtp_password"])
    assert "saved password can't be read" in lost.problem
    assert config_from({**M365}, unreadable=["smtp_password"]).configured  # not a secret Microsoft 365 needs
    before = config_from({**M365}).fingerprint()
    assert config_from({**M365, "client_secret": "rotated"}).fingerprint() != before


# ---------------------------------------------------------------- the page

def test_settings_are_saved_with_the_secret_sealed_and_never_shown(platform):
    empty = settings(platform)
    assert empty["version"] == 0 and empty["settings"]["provider"] == "" and empty["encryption"] is True
    assert empty["status"]["configured"] is False and "Email isn't set up yet" in empty["status"]["problem"]
    assert empty["secrets"]["smtp_password"] == {"saved": False, "encrypted": False, "unreadable": False}
    shown = save(platform)
    assert shown["version"] == 1 and shown["updated_by"] == "reviewer" and shown["updated_at"]
    assert shown["settings"]["sender"] == "placements@college.example" and shown["settings"]["smtp_host"] == "smtp.college.example"
    assert shown["secrets"]["smtp_password"] == {"saved": True, "encrypted": True, "unreadable": False}
    assert shown["status"]["configured"] is True and shown["status"]["server"] == "smtp.college.example:587 (starttls)"
    for response in (platform.admin.get(SETTINGS), platform.admin.put(SETTINGS, json={**SMTP, "smtp_password": None, "version": 1})):
        assert PASSWORD.strip() not in response.text and "fernet:" not in response.text
    row = stored(platform)
    assert row.smtp_password.startswith("fernet:") and PASSWORD.strip() not in row.smtp_password
    assert saved_config(platform).smtp_password == PASSWORD  # kept exactly, trailing space included


def test_an_empty_secret_box_keeps_the_saved_one_and_clearing_the_username_drops_it(platform):
    save(platform)
    sealed = stored(platform).smtp_password
    save(platform, sender_name="Training and Placement Cell", smtp_password=None)
    assert stored(platform).smtp_password != sealed  # sealed again on every save...
    assert saved_config(platform).smtp_password == PASSWORD  # ...and still the same password
    save(platform, smtp_password="new password")
    assert saved_config(platform).smtp_password == "new password"
    relay = save(platform, smtp_username="", smtp_password=None)  # a relay without sign-in
    assert relay["secrets"]["smtp_password"]["saved"] is False and stored(platform).smtp_password == ""
    refused = save(platform, status=422, smtp_username="", smtp_password="orphan")
    assert refused["detail"]["fields"] == {"smtp_username": "Enter the username this password belongs to."}


def test_microsoft_365_settings_and_removing_a_secret(platform):
    shown = save(platform, **M365)
    assert shown["status"]["configured"] and shown["status"]["provider_label"] == "Microsoft 365"
    assert shown["secrets"]["client_secret"]["saved"] and shown["secrets"]["smtp_password"]["saved"]  # both kept
    back = save(platform, client_secret="")  # back to SMTP, the Microsoft 365 secret removed
    assert back["status"]["provider"] == "smtp" and back["secrets"]["client_secret"]["saved"] is False
    refused = save(platform, status=422, **{**M365, "client_secret": None})
    assert refused["detail"]["fields"]["client_secret"].startswith("Enter the client secret")


def test_a_refused_save_names_each_setting_and_changes_nothing(platform):
    save(platform)
    refused = save(platform, status=422, sender="", smtp_host="smtp://x", smtp_port=0, per_minute=10_000)
    assert set(refused["detail"]["fields"]) == {"sender", "smtp_host", "smtp_port", "per_minute"}
    assert refused["detail"]["message"].startswith("Sender address: ")
    assert settings(platform)["version"] == 1 and stored(platform).smtp_host == "smtp.college.example"
    extra = platform.admin.put(SETTINGS, json={**SMTP, "version": 1, "smtp_password_plain": "x"})
    assert extra.status_code == 422
    huge = platform.admin.put(SETTINGS, json={**SMTP, "version": 1, "smtp_password": "x" * 2000})
    assert huge.status_code == 422
    off = save(platform, provider="", sender="", smtp_host="")  # turning email off needs nothing else
    assert off["status"]["configured"] is False and off["secrets"]["smtp_password"]["saved"]


def test_two_administrators_editing_at_once_cannot_overwrite_each_other(platform):
    save(platform)
    stale = save(platform, status=409, version=0, sender_name="Someone else")
    assert "Someone else saved the email settings" in stale["detail"]
    assert settings(platform)["settings"]["sender_name"] == "Placement Cell"
    assert save(platform, version=1, sender_name="Me")["version"] == 2


def test_every_save_is_audited_without_secret_values(platform):
    save(platform)
    save(platform, sender_name="Placement Office", smtp_password="another password")
    save(platform, sender_name="Placement Office", smtp_password=None)
    with platform.db.sessions() as db:
        details = [a.detail for a in db.scalars(select(Audit).where(Audit.action == "mail.settings").order_by(Audit.created_at))]
    assert details[0].startswith("Changed Sending service (off → smtp), Sender address, Sender name")
    assert details[1] == "Changed Sender name, Password changed"
    assert details[2] == "Saved unchanged"
    assert not any(PASSWORD.strip() in d or "another password" in d for d in details)


def test_without_a_server_key_secrets_are_stored_plainly_until_one_is_set(platform, monkeypatch):
    monkeypatch.delenv("CODZO_SECRET_KEY")
    shown = save(platform)
    assert shown["encryption"] is False and shown["secrets"]["smtp_password"] == {"saved": True, "encrypted": False, "unreadable": False}
    assert stored(platform).smtp_password == "plain:" + PASSWORD
    monkeypatch.setenv("CODZO_SECRET_KEY", "first-key")
    assert saved_config(platform).smtp_password == PASSWORD  # still readable
    assert save(platform, smtp_password=None)["secrets"]["smtp_password"]["encrypted"] is True  # sealed by the next save
    assert stored(platform).smtp_password.startswith("fernet:")


def test_a_changed_server_key_asks_for_the_secret_again(platform, monkeypatch):
    save(platform)
    monkeypatch.setenv("CODZO_SECRET_KEY", "a-different-key")
    shown = settings(platform)
    assert shown["secrets"]["smtp_password"] == {"saved": True, "encrypted": True, "unreadable": True}
    assert "saved password can't be read" in shown["status"]["problem"]
    refused = save(platform, status=422, smtp_password=None)
    assert "smtp_password" in refused["detail"]["fields"]
    assert save(platform, smtp_password=PASSWORD)["status"]["configured"]


def test_only_administrators_reach_the_settings(platform):
    outsider = TestClient(platform.app)
    assert outsider.get(SETTINGS).status_code == 401
    assert outsider.put(SETTINGS, json={**SMTP, "version": 0}).status_code == 401
    assert outsider.post(SETTINGS + "/check", json={**SMTP, "version": 0}).status_code == 401
    assert outsider.post(SETTINGS + "/test", json={"to": "me@college.example"}).status_code == 401


# ---------------------------------------------------------------- checking and testing

def test_the_connection_check_signs_in_without_sending_or_saving(platform):
    server = FakeSmtpServer(password=PASSWORD)
    try:
        form = {**SMTP, "smtp_host": "127.0.0.1", "smtp_port": server.port, "smtp_security": "none", "version": 0}
        ok = platform.admin.post(SETTINGS + "/check", json=form).json()
        assert ok["ok"] is True and f"127.0.0.1:{server.port}" in ok["message"] and "signed in as placements" in ok["message"]
        assert server.logins == ["placements"] and server.messages == [] and settings(platform)["version"] == 0
        wrong = platform.admin.post(SETTINGS + "/check", json={**form, "smtp_password": "wrong"}).json()
        assert wrong["ok"] is False and "535" in wrong["message"] and "username and password" in wrong["message"]
        save(platform, smtp_host="127.0.0.1", smtp_port=server.port, smtp_security="none")
        kept = platform.admin.post(SETTINGS + "/check", json={**form, "smtp_password": None, "version": 1}).json()
        assert kept["ok"] is True  # an empty password box checks with the saved password
        invalid = platform.admin.post(SETTINGS + "/check", json={**form, "smtp_host": ""})
        assert invalid.status_code == 422 and "smtp_host" in invalid.json()["detail"]["fields"]
        off = platform.admin.post(SETTINGS + "/check", json={**form, "provider": ""})
        assert off.status_code == 422 and "Choose SMTP or Microsoft 365" in off.json()["detail"]["message"]
    finally:
        server.close()
    gone = platform.admin.post(SETTINGS + "/check", json={**form, "smtp_password": None, "version": 1}).json()
    assert gone["ok"] is False and "Couldn't connect" in gone["message"] and "Retrying" not in gone["message"]


def test_the_connection_check_is_rate_limited(platform):
    form = {**SMTP, "smtp_host": "127.0.0.1", "smtp_port": 9, "smtp_security": "none", "version": 0}
    answers = [platform.admin.post(SETTINGS + "/check", json=form).status_code for _ in range(21)]
    assert answers[:20] == [200] * 20 and answers[20] == 429


def test_microsoft_365_check_signs_in_only():
    calls = []

    def answer(request):
        calls.append(request)
        if request.url.host != "login.microsoftonline.com":
            return httpx.Response(500)
        if b"client_secret=client-secret-value" in request.content:
            return httpx.Response(200, json={"access_token": "token", "expires_in": 3600})
        return httpx.Response(401, json={"error": "invalid_client", "error_description": "AADSTS7000215: Invalid client secret."})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    config = config_from({**M365})
    said = check_connection(config, http=client)
    assert "Signed in to Microsoft 365" in said and "placements@college.example" in said
    assert [c.url.host for c in calls] == ["login.microsoftonline.com"]
    assert calls[0].url.path == "/college.onmicrosoft.com/oauth2/v2.0/token"
    with pytest.raises(MailError) as refused:
        check_connection(config_from({**M365, "client_secret": "expired"}), http=client)
    assert refused.value.kind == "halt" and "AADSTS7000215" in refused.value.message and "Email settings page" in refused.value.message


def test_a_test_email_uses_the_saved_settings_and_reports_back(platform):
    refused = platform.admin.post(SETTINGS + "/test", json={"to": "me@college.example"})
    assert refused.status_code == 409 and "Email isn't set up yet" in refused.json()["detail"]
    server = FakeSmtpServer(password=PASSWORD)
    try:
        save(platform, smtp_host="127.0.0.1", smtp_port=server.port, smtp_security="none")
        assert platform.admin.post(SETTINGS + "/test", json={"to": "me at college"}).status_code == 422
        queued = platform.admin.post(SETTINGS + "/test", json={"to": " Me@College.example "})
        assert queued.status_code == 202 and queued.json()["to"] == "me@college.example"
        assert settings(platform)["tests"][0]["status"] == "queued" and settings(platform)["queue"]["pending"] == 1
        assert MailSender(platform.db).run_once() == 1
        (message,) = server.received()
        assert message.recipients == ["me@college.example"]
        assert message["Subject"] == "[Test] Email settings check from Placement Cell"
        assert message["From"] == "Placement Cell <placements@college.example>"
        assert "Requested by reviewer" in message.get_body(("plain",)).get_content()
        test = settings(platform)["tests"][0]
        assert test["status"] == "sent" and test["sent_at"]
        with platform.db.sessions() as db:
            row = db.scalar(select(OutboundEmail))
            assert row.assessment_id is None and row.kind == "test"
    finally:
        server.close()


def test_the_worker_follows_saved_changes_without_a_restart(platform):
    first, second = FakeSmtpServer(password=PASSWORD), FakeSmtpServer(username="relay", password="relay-pass")
    try:
        save(platform, smtp_host="127.0.0.1", smtp_port=first.port, smtp_security="none")
        sender = MailSender(platform.db)  # one long-running worker
        platform.admin.post(SETTINGS + "/test", json={"to": "one@college.example"})
        assert sender.run_once() == 1 and len(first.messages) == 1
        save(platform, smtp_port=second.port, smtp_host="127.0.0.1", smtp_security="none", smtp_username="relay",
             smtp_password="relay-pass", sender_name="New Name")
        platform.admin.post(SETTINGS + "/test", json={"to": "two@college.example"})
        assert sender.run_once() == 1
        (message,) = second.received()
        assert message["From"] == "New Name <placements@college.example>" and second.logins == ["relay"]
        assert len(first.messages) == 1
    finally:
        first.close()
        second.close()


def test_saving_new_settings_lifts_a_stop_caused_by_the_old_ones(platform):
    save(platform)
    with platform.db.sessions.begin() as db:
        state = mail.maintenance_state(db, mail.MAIL_STATE)
        state.halted_at, state.halted_reason, state.next_run_at = mail.now(), "535 Authentication unsuccessful", mail.now() + 600
    assert settings(platform)["status"]["halted"] is True
    save(platform, smtp_password=None)  # unchanged settings: the stop stays
    assert settings(platform)["status"]["halted"] is True
    shown = save(platform, smtp_password="the right password")
    assert shown["status"]["halted"] is False and shown["status"]["paused_until"] is None
    with platform.db.sessions() as db:
        assert db.get(MaintenanceTask, mail.MAIL_STATE).last_result.get("resumed_because") == "email settings changed"


def test_check_and_test_reject_unknown_fields(platform):
    assert platform.admin.post(SETTINGS + "/test", json={"to": "me@college.example", "cc": "x@y.example"}).status_code == 422
    assert mail_settings.TestEmailBody(to=" A@B.example ").to == "a@b.example"
