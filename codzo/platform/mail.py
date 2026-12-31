'''Outgoing email: settings, invitation messages, providers and the outbox sender.

Administrators keep the settings on the Email settings page (mail_settings.py). They are
one database row (MailSettings), with the password or client secret sealed (secret_box),
and the worker reads them before each batch, so a change needs no restart:

    provider       smtp | microsoft365 ("" leaves email off)
    sender         the address emails come from, its display name, an optional reply-to
    per_minute     the pace (default 30), shared by every worker process
    smtp:          server, port (587), security (starttls | ssl | none), username, password
    microsoft365:  tenant ID, client ID and client secret of an app registration with the
                   Mail.Send application permission (Microsoft Graph sendMail)

Two settings stay with the server: where invitation links point (CODZO_INVITE_LINK_BASE,
else CODZO_PUBLIC_ORIGIN) and the time zone of times in emails (CODZO_MAIL_TIMEZONE).

Messages wait in the outbox table and the worker sends them (:class:`MailSender`):
- at most ``per_minute`` a minute, shared by every worker process;
- a refused address fails that email only; a temporary problem retries it later
  (up to six tries); a crashed worker's emails are picked up when its lease ends;
- a problem that would fail every email pauses sending instead: a refused login,
  sender or permission halts it until the settings change (or an administrator
  retries), and an unreachable server or a rate limit pauses it for a while.
'''
from __future__ import annotations

import hashlib
import html
import logging
import os
import re
import smtplib
import ssl
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from types import SimpleNamespace
from urllib.parse import quote

import httpx
from sqlalchemy import and_, case, or_, select, text, update

from .database import Invitation, MailSettings, MaintenanceTask, OutboundEmail, Throttle, maintenance_state, now
from .secret_box import SecretUnreadable, unseal

logger = logging.getLogger(__name__)

CODE_KIND = "onboarding_code"  # OutboundEmail.kind of a sign-in code: sent before anything else
CODE_LIFE = 600  # seconds a sign-in code works (onboarding.py)
MAIL_STATE = "mail"  # MaintenanceTask row: pause/halt shared by every worker, and the sender's heartbeat
MAX_ATTEMPTS = 6
RETRY_DELAYS = (30, 60, 120, 300, 600)  # seconds before the 2nd to 6th try
LEASE_SECONDS = 180
BATCH = 10
CONNECT_PAUSE = 60
QUOTA_PAUSE = 900
HEARTBEAT_SECONDS = 20
SAMPLE_STUDENT = {"name": "Asha Verma", "email": "asha.verma@example.com", "roll_number": "21CS001", "course": "B.Tech CSE"}


# ---------------------------------------------------------------- settings

SETTINGS_ID = "default"  # the MailSettings row
PROVIDER_LABELS = {"smtp": "SMTP", "microsoft365": "Microsoft 365"}
SECURITY_CHOICES = ("starttls", "ssl", "none")
DEFAULT_SENDER_NAME = "Talent by Walkwel"
PER_MINUTE_MAX = 600
SECRET_MAX = 1024
SECRET_FIELDS = ("smtp_password", "client_secret")
DEFAULTS = {"provider": "", "sender": "", "sender_name": "", "reply_to": "", "per_minute": 30, "smtp_host": "",
            "smtp_port": 587, "smtp_security": "starttls", "smtp_username": "", "smtp_password": "", "tenant_id": "",
            "client_id": "", "client_secret": ""}
FIELD_LABELS = {"provider": "Sending service", "sender": "Sender address", "sender_name": "Sender name",
                "reply_to": "Reply-to address", "per_minute": "Emails a minute", "smtp_host": "SMTP server",
                "smtp_port": "Port", "smtp_security": "Security", "smtp_username": "Username", "smtp_password": "Password",
                "tenant_id": "Directory (tenant) ID", "client_id": "Application (client) ID", "client_secret": "Client secret"}
SETUP_HINT = "An administrator can set it up on the Email settings page."
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
GUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
DOMAIN = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class MailConfig:
    provider: str = ""
    sender: str = ""
    sender_name: str = DEFAULT_SENDER_NAME
    reply_to: str = ""
    per_minute: int = 30
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    problem: str = ""  # why nothing can be sent ("" when configured)

    @property
    def configured(self) -> bool:
        return not self.problem

    def fingerprint(self) -> str:
        """Changes whenever any setting (a password included) changes; never shown."""
        return hashlib.sha256(repr(sorted(asdict(self).items())).encode()).hexdigest()[:24]

    def summary(self) -> dict:
        server = ""
        if self.provider == "smtp":
            server = f"{self.smtp_host}:{self.smtp_port} ({self.smtp_security})"
        elif self.provider == "microsoft365":
            server = "Microsoft Graph"
        return {"configured": self.configured, "provider": self.provider, "provider_label": PROVIDER_LABELS.get(self.provider, ""),
                "sender": self.sender, "sender_name": self.sender_name, "server": server, "per_minute": self.per_minute,
                "problem": self.problem}


CONFIG_FIELDS = {f.name for f in fields(MailConfig)} - {"problem"}


def settings_problems(values: dict) -> dict[str, str]:
    """What to fix, by setting name ({} when these settings can be saved and used).

    ``values`` holds every setting, secrets in the clear. With email off ("" provider)
    nothing is required, but whatever is filled in must still make sense."""
    from .router import email_problem

    get = lambda name: values.get(name, DEFAULTS[name])  # noqa: E731
    problems: dict[str, str] = {}
    provider = get("provider")
    if provider not in ("", *PROVIDER_LABELS):
        return {"provider": "Choose SMTP or Microsoft 365."}
    if get("sender"):
        if problem := email_problem(get("sender")):
            problems["sender"] = problem
    elif provider:
        problems["sender"] = "Enter the address invitations are sent from."
    if CONTROL.search(get("sender_name")):
        problems["sender_name"] = "The sender name can't contain line breaks."
    if get("reply_to") and (problem := email_problem(get("reply_to"))):
        problems["reply_to"] = problem
    if not isinstance(get("per_minute"), int) or not 1 <= get("per_minute") <= PER_MINUTE_MAX:
        problems["per_minute"] = f"Choose between 1 and {PER_MINUTE_MAX} emails a minute."
    if provider == "smtp":
        host = get("smtp_host")
        if not host:
            problems["smtp_host"] = "Enter the mail server's name, for example smtp.office365.com."
        elif "://" in host or "/" in host:
            problems["smtp_host"] = "Enter only the server's name, for example smtp.office365.com (no smtp:// or https://)."
        elif re.fullmatch(r"[^:\s]+:\d+", host):
            problems["smtp_host"] = "Put the port number in the Port box, not after the server name."
        elif not HOST.fullmatch(host) or ".." in host:
            problems["smtp_host"] = "A server name has only letters, digits, dots and hyphens, for example smtp.office365.com."
        port = get("smtp_port")
        if not isinstance(port, int) or not 0 < port < 65536:
            problems["smtp_port"] = "Enter a port between 1 and 65535 (usually 587, or 465)."
        if get("smtp_security") not in SECURITY_CHOICES:
            problems["smtp_security"] = "Choose STARTTLS (port 587), SSL/TLS (port 465) or none."
        username, password = get("smtp_username"), get("smtp_password")
        if CONTROL.search(username):
            problems["smtp_username"] = "The username can't contain line breaks."
        elif username and not password:
            problems["smtp_password"] = "Enter the password for this username (or clear the username if the server needs no sign-in)."
        elif password and not username:
            problems["smtp_username"] = "Enter the username this password belongs to."
    elif provider == "microsoft365":
        tenant = get("tenant_id")
        if not tenant:
            problems["tenant_id"] = "Enter the Directory (tenant) ID from the app registration in Microsoft Entra."
        elif not (GUID.fullmatch(tenant) or DOMAIN.fullmatch(tenant)):
            problems["tenant_id"] = "Use the Directory (tenant) ID, like 0b1c…-…, or a domain such as college.onmicrosoft.com."
        client = get("client_id")
        if not client:
            problems["client_id"] = "Enter the Application (client) ID from the app registration."
        elif not GUID.fullmatch(client):
            problems["client_id"] = "The Application (client) ID looks like 1f2e3d4c-0000-1111-2222-333344445555."
        if not get("client_secret"):
            problems["client_secret"] = "Enter the client secret's value (from Certificates & secrets)."
    return problems


def config_from(values: dict, unreadable: tuple[str, ...] | list[str] = ()) -> MailConfig:
    """The MailConfig for these settings; its ``problem`` says what stops sending ("" if nothing).

    ``unreadable`` names saved secrets this server couldn't open (its key changed)."""
    settings = {name: values.get(name, default) for name, default in DEFAULTS.items()}
    settings["sender_name"] = settings["sender_name"] or DEFAULT_SENDER_NAME
    config = {name: value for name, value in settings.items() if name in CONFIG_FIELDS}
    provider = settings["provider"]
    if not provider:
        return MailConfig(**config, problem=f"Email isn't set up yet. {SETUP_HINT}")
    needed = {"smtp": ("smtp_password",) if settings["smtp_username"] else (), "microsoft365": ("client_secret",)}
    lost = [name for name in needed.get(provider, ()) if name in unreadable]
    if lost:
        return MailConfig(**config, problem=f"The saved {FIELD_LABELS[lost[0]].lower()} can't be read on this server "
                                            "(its secret key changed). Enter it again on the Email settings page.")
    problems = settings_problems(settings)
    if problems:
        name = next(name for name in DEFAULTS if name in problems)
        return MailConfig(**config, problem=f"{FIELD_LABELS[name]}: {problems[name]} Fix it on the Email settings page.")
    return MailConfig(**config)


def stored_settings(row: MailSettings | None) -> tuple[dict, list[str]]:
    """The saved settings with their secrets opened, and the secrets that couldn't be."""
    if row is None:
        return dict(DEFAULTS), []
    values = {name: getattr(row, name) for name in DEFAULTS}
    unreadable = []
    for name in SECRET_FIELDS:
        try:
            values[name] = unseal(values[name] or "")
        except SecretUnreadable:
            values[name] = ""
            unreadable.append(name)
    return values, unreadable


def mail_config(db) -> MailConfig:
    """The email settings in force (read from the database every time: no restart needed)."""
    values, unreadable = stored_settings(db.get(MailSettings, SETTINGS_ID))
    return config_from(values, unreadable)


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


# ---------------------------------------------------------------- links and times

def link_base() -> str:
    """Where invitation links point: CODZO_INVITE_LINK_BASE, else the first HTTPS public origin."""
    explicit = _env("CODZO_INVITE_LINK_BASE")
    origins = [o.strip() for o in _env("CODZO_PUBLIC_ORIGIN").split(",") if o.strip()]
    base = explicit or next((o for o in origins if o.startswith("https://")), origins[0] if origins else "")
    return base.rstrip("/") if base.startswith(("http://", "https://")) else ""


LINK_PROBLEM = ("Invitation links can't be made yet: the site's public address isn't set on the server "
                "(CODZO_PUBLIC_ORIGIN). Ask whoever runs the server to set it.")


def invite_link(join_code: str) -> str:
    base = link_base()
    return f"{base}/?code={quote(join_code)}" if base else ""


def _zone():
    name = _env("CODZO_MAIL_TIMEZONE") or "Asia/Kolkata"
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # no tz database in the image, or a fixed offset such as "+05:30"
        match = re.fullmatch(r"(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?", name)
        if match:
            sign = -1 if match.group(1) == "-" else 1
            offset = timedelta(hours=int(match.group(2)), minutes=int(match.group(3) or 0))
            return timezone(sign * offset, f"UTC{match.group(1)}{match.group(2).zfill(2)}:{match.group(3) or '00'}")
        if name == "Asia/Kolkata":
            return timezone(timedelta(hours=5, minutes=30), "IST")
        return timezone.utc


def format_time(timestamp: float | None) -> str:
    """"Tue, 15 Dec 2026, 10:00 AM IST" in CODZO_MAIL_TIMEZONE (India time by default)."""
    if not timestamp:
        return ""
    moment = datetime.fromtimestamp(timestamp, _zone())
    return f"{moment:%a}, {moment.day} {moment:%b %Y}, {moment.hour % 12 or 12}:{moment:%M %p} {moment.tzname() or ''}".strip()


# ---------------------------------------------------------------- the message

PLACEHOLDERS = {
    "name": "Student's name (from the list)",
    "email": "Student's email address",
    "roll_number": "Roll No (from the list)",
    "course": "Course (from the list)",
    "assessment": "Assessment title",
    "code": "Assessment code",
    "link": "Link that opens the assessment with the code filled in",
    "start_time": "Opening time, if one is set",
    "end_time": "Closing time, if one is set",
    "duration": "Duration in minutes",
    "sender_name": "Sender name",
}
DEFAULT_SUBJECT = "Invitation: {assessment}"
DEFAULT_BODY = """Hi {name},

You're invited to take the {assessment} assessment.

Link: {link}
Assessment code: {code}
Opens: {start_time}
Closes: {end_time}
Duration: {duration} minutes

When you join, use this email address: {email}. Only invited email addresses can join.
Please use the latest Google Chrome on a laptop or desktop computer.

All the best,
{sender_name}"""
SUBJECT_MAX, BODY_MAX = 200, 10_000
TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def message_template(assessment) -> tuple[str, str, bool]:
    """(subject, body, is_default) of the assessment's invitation email."""
    stored = assessment.invitation_message or {}
    if stored.get("subject") and stored.get("body"):
        return stored["subject"], stored["body"], False
    return DEFAULT_SUBJECT, DEFAULT_BODY, True


def template_problems(subject: str, body: str) -> list[str]:
    problems = []
    if not subject.strip():
        problems.append("Add a subject.")
    elif len(subject) > SUBJECT_MAX:
        problems.append(f"Keep the subject under {SUBJECT_MAX} characters.")
    elif "\n" in subject or "\r" in subject:
        problems.append("Keep the subject on one line.")
    if not body.strip():
        problems.append("Write the message.")
    elif len(body) > BODY_MAX:
        problems.append(f"Keep the message under {BODY_MAX:,} characters.")
    unknown = sorted({key for key in TOKEN.findall(f"{subject}\n{body}") if key not in PLACEHOLDERS})
    if unknown:
        problems.append(f"Unknown fill-in{'s' if len(unknown) > 1 else ''}: {', '.join('{' + k + '}' for k in unknown)}. "
                        f"Use only: {', '.join('{' + k + '}' for k in PLACEHOLDERS)}.")
    if body.strip() and "{link}" not in body and "{code}" not in body:
        problems.append("Include {link} or {code} in the message so students can join.")
    return problems


@dataclass
class Rendered:
    subject: str
    text: str
    html: str


def _fill(line: str, values: dict, *, as_html: bool) -> str:
    out, last = [], 0
    for match in TOKEN.finditer(line):
        before = line[last:match.start()]
        out.append(html.escape(before) if as_html else before)
        key = match.group(1)
        if key in values:
            value = str(values[key])
            if as_html and key == "link" and value:
                out.append(f'<a href="{html.escape(value, quote=True)}" style="color:#5b3fd6">{html.escape(value)}</a>')
            else:
                out.append(html.escape(value) if as_html else value)
        else:  # never saved (templates are validated), but shown literally rather than lost
            out.append(html.escape(match.group(0)) if as_html else match.group(0))
        last = match.end()
    rest = line[last:]
    out.append(html.escape(rest) if as_html else rest)
    return "".join(out)


def render(subject: str, body: str, values: dict) -> Rendered:
    """Fill the template. A line whose fill-in has no value (no opening time, say) is left out."""
    lines = []
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        keys = [k for k in TOKEN.findall(line) if k in values]
        if keys and any(not str(values[k]).strip() for k in keys):
            continue
        lines.append(line)
    text_body = re.sub(r"\n{3,}", "\n\n", "\n".join(_fill(line, values, as_html=False) for line in lines)).strip()
    paragraphs, current = [], []
    for line in lines + [""]:
        if line.strip():
            current.append(_fill(line, values, as_html=True))
        elif current:
            paragraphs.append(current)
            current = []
    inner = "".join(f'<p style="margin:0 0 14px">{"<br>".join(p)}</p>' for p in paragraphs)
    html_body = ('<!doctype html><html><body style="margin:0;padding:24px;background:#f5f4fa;'
                 'font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#211d33">'
                 '<div style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:12px;padding:28px;'
                 f'font-size:15px;line-height:1.55">{inner}</div></body></html>')
    filled_subject = " ".join(_fill(subject, values, as_html=False).split())[:300]
    return Rendered(subject=filled_subject, text=text_body, html=html_body)


def invitation_values(assessment, student, config: MailConfig) -> dict:
    """Fill-in values for one student (an Invitation, or a dict such as SAMPLE_STUDENT)."""
    get = (lambda key: student.get(key, "")) if isinstance(student, dict) else (lambda key: getattr(student, key, ""))
    return {"name": get("name"), "email": get("email"), "roll_number": get("roll_number"), "course": get("course"),
            "assessment": assessment.title, "code": assessment.join_code, "link": invite_link(assessment.join_code),
            "start_time": format_time(assessment.starts_at), "end_time": format_time(assessment.ends_at),
            "duration": str(assessment.duration_minutes), "sender_name": config.sender_name}


def queue_invitations(db, assessment, invitations, *, actor: str, config: MailConfig) -> int:
    """Render and queue one email per invitation (rendered now: later edits don't change it)."""
    subject, body, _ = message_template(assessment)
    timestamp = now()
    for invitation in invitations:
        message = render(subject, body, invitation_values(assessment, invitation, config))
        db.add(OutboundEmail(kind="invitation", assessment_id=assessment.id, invitation_id=invitation.id,
                             to_address=invitation.email, to_name=invitation.name, subject=message.subject,
                             text_body=message.text, html_body=message.html, created_by=actor, created_at=timestamp,
                             next_attempt_at=timestamp))
        invitation.email_status = "queued"
        invitation.email_error = ""
        invitation.updated_at = timestamp
    return len(invitations)


def build_message(config: MailConfig, row) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = row.subject
    message["From"] = Address(display_name=getattr(row, "from_name", "") or config.sender_name, addr_spec=config.sender)
    message["To"] = Address(display_name=row.to_name or "", addr_spec=row.to_address)
    if reply_to := getattr(row, "reply_to", "") or config.reply_to:
        message["Reply-To"] = Address(addr_spec=reply_to)
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(idstring=row.id[:16], domain=config.sender.rsplit("@", 1)[-1])
    message["Auto-Submitted"] = "auto-generated"  # asks mail servers not to send out-of-office replies
    message.set_content(row.text_body)
    message.add_alternative(row.html_body, subtype="html")
    return message


# ---------------------------------------------------------------- providers

class MailError(Exception):
    """kind: ``rejected`` (this address, for good), ``retry`` (this email, later), ``pause``
    (every email, until ``until``) or ``halt`` (every email, until the settings change)."""

    def __init__(self, kind: str, message: str, *, until: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message[:600]
        self.until = until


def _reply(exc) -> str:
    raw = getattr(exc, "smtp_error", b"")
    message = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return f"{getattr(exc, 'smtp_code', '')} {' '.join(message.split())}".strip()[:300]


LIMIT_WORDS = re.compile(r"quota|limit|throttl|too many|rate|try again later", re.IGNORECASE)


class SmtpTransport:
    def __init__(self, config: MailConfig, timeout: float = 30):
        self.config = config
        self.timeout = timeout
        self.client: smtplib.SMTP | None = None

    @property
    def where(self) -> str:
        return f"{self.config.smtp_host}:{self.config.smtp_port}"

    def connect(self):
        """Connect, secure the connection and sign in (nothing is sent)."""
        c = self.config
        context = ssl.create_default_context()
        client = None
        try:
            if c.smtp_security == "ssl":
                client = smtplib.SMTP_SSL(c.smtp_host, c.smtp_port, timeout=self.timeout, context=context)
            else:
                client = smtplib.SMTP(c.smtp_host, c.smtp_port, timeout=self.timeout)
            client.ehlo()
            if c.smtp_security == "starttls":
                client.starttls(context=context)
                client.ehlo()
            if c.smtp_username:
                client.login(c.smtp_username, c.smtp_password)
        except smtplib.SMTPAuthenticationError as exc:
            self._drop(client)
            if re.search(r"unauthori[sz]ed ip", _reply(exc), re.IGNORECASE):  # Brevo's authorised-IP list, for example
                raise MailError("halt", f"The mail service doesn't accept this server's IP address ({_reply(exc)}). Add the server's "
                                        "public IP address to the authorised IPs in your mail service's security settings.") from None
            raise MailError("halt", f"The mail server refused the username or password ({_reply(exc)}). "
                                    "Check the username and password on the Email settings page.") from None
        except smtplib.SMTPNotSupportedError as exc:
            self._drop(client)
            raise MailError("halt", f"The mail server at {self.where} doesn't support this ({exc}). Check the port and "
                                    "security on the Email settings page (STARTTLS on 587, SSL/TLS on 465).") from None
        except ssl.SSLError as exc:
            self._drop(client)
            raise MailError("halt", f"A secure connection to {self.where} failed ({exc.reason or exc}). Use port 587 with "
                                    "STARTTLS, or 465 with SSL/TLS.") from None
        except smtplib.SMTPResponseException as exc:
            self._drop(client)
            if exc.smtp_code >= 500:
                raise MailError("halt", f"The mail server at {self.where} refused the connection ({_reply(exc)}).") from None
            raise MailError("pause", f"The mail server at {self.where} is busy ({_reply(exc)}). Retrying shortly.",
                            until=now() + CONNECT_PAUSE) from None
        except OSError as exc:  # unreachable, refused, timed out, disconnected
            self._drop(client)
            raise MailError("pause", f"Couldn't connect to the mail server at {self.where} ({exc.__class__.__name__}: "
                                     f"{str(exc) or 'no answer'}). Retrying shortly.", until=now() + CONNECT_PAUSE) from None
        self.client = client

    @staticmethod
    def _drop(client):
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def send(self, message: EmailMessage, row) -> None:
        if self.client is None:
            self.connect()
        try:
            self.client.send_message(message, from_addr=self.config.sender, to_addrs=[row.to_address])
        except smtplib.SMTPRecipientsRefused as exc:
            code, reply = next(iter(exc.recipients.values()), (550, b""))
            detail = f"{code} {' '.join((reply.decode('utf-8', 'replace') if isinstance(reply, bytes) else str(reply)).split())}"
            raise MailError("rejected" if code >= 500 else "retry", f"The mail server refused {row.to_address} ({detail[:300]}).") from None
        except smtplib.SMTPSenderRefused as exc:
            if exc.smtp_code >= 500:
                raise MailError("halt", f"The mail server refused the sender {self.config.sender} ({_reply(exc)}). Check that "
                                        "the sender address is a mailbox this login may send as.") from None
            raise MailError("retry", f"The mail server deferred the message ({_reply(exc)}).") from None
        except smtplib.SMTPResponseException as exc:
            reply = _reply(exc)
            if LIMIT_WORDS.search(reply):
                pause = QUOTA_PAUSE if exc.smtp_code >= 500 else CONNECT_PAUSE
                raise MailError("pause", f"The mail server is limiting how fast emails go out ({reply}). Sending resumes "
                                         "automatically.", until=now() + pause) from None
            if exc.smtp_code >= 500:
                raise MailError("rejected", f"The mail server refused this message ({reply}).") from None
            raise MailError("retry", f"The mail server deferred the message ({reply}).") from None
        except (smtplib.SMTPException, OSError) as exc:  # the connection dropped mid-message
            self._drop(self.client)
            self.client = None
            raise MailError("retry", f"The connection to {self.where} dropped while sending ({exc.__class__.__name__}).") from None

    def close(self):
        if self.client is not None:
            try:
                self.client.quit()
            except Exception:
                self._drop(self.client)
            self.client = None


class GraphTransport:
    """Microsoft 365 through Microsoft Graph: client-credentials sign-in, then sendMail."""
    LOGIN = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    SEND = "https://graph.microsoft.com/v1.0/users/{sender}/sendMail"

    def __init__(self, config: MailConfig, client: httpx.Client, tokens: dict):
        self.config = config
        self.client = client
        self.tokens = tokens  # fingerprint -> (token, expires_at), kept by the MailSender

    def _token(self, *, fresh: bool = False) -> str:
        key = self.config.fingerprint()
        cached = self.tokens.get(key)
        if cached and not fresh and cached[1] > time.time() + 120:
            return cached[0]
        try:
            response = self.client.post(self.LOGIN.format(tenant=quote(self.config.tenant_id, safe="")), data={
                "grant_type": "client_credentials", "client_id": self.config.client_id,
                "client_secret": self.config.client_secret, "scope": "https://graph.microsoft.com/.default"})
        except httpx.HTTPError as exc:
            raise MailError("pause", f"Couldn't reach Microsoft sign-in ({exc.__class__.__name__}). Retrying shortly.",
                            until=now() + CONNECT_PAUSE) from None
        if response.status_code == 429 or response.status_code >= 500:
            raise MailError("pause", f"Microsoft sign-in is unavailable (HTTP {response.status_code}). Retrying shortly.",
                            until=now() + _retry_after(response, CONNECT_PAUSE)) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not body.get("access_token"):
            said = str(body.get("error_description") or body.get("error") or f"HTTP {response.status_code}")
            description = " ".join((said.strip().splitlines() or [""])[0].split())  # its first line: no trace IDs
            raise MailError("halt", f"Microsoft 365 sign-in failed: {description[:300]} Check the tenant ID, client ID "
                                    "and client secret on the Email settings page (a client secret expires; create a new "
                                    "one in the app registration if needed).")
        self.tokens[key] = (body["access_token"], time.time() + int(body.get("expires_in") or 3600))
        return body["access_token"]

    def send(self, message: EmailMessage, row) -> None:
        recipient = {"address": row.to_address, **({"name": row.to_name} if row.to_name else {})}
        payload = {"message": {"subject": row.subject, "body": {"contentType": "HTML", "content": row.html_body},
                               "toRecipients": [{"emailAddress": recipient}]},
                   # A copy in the mailbox's Sent Items is a useful record, except of a sign-in code.
                   "saveToSentItems": getattr(row, "kind", "") != CODE_KIND}
        if reply_to := getattr(row, "reply_to", "") or self.config.reply_to:
            payload["message"]["replyTo"] = [{"emailAddress": {"address": reply_to}}]
        url = self.SEND.format(sender=quote(self.config.sender, safe="@"))
        response = None
        for fresh in (False, True):
            token = self._token(fresh=fresh)
            try:
                response = self.client.post(url, json=payload, headers={"Authorization": f"Bearer {token}"})
            except httpx.TimeoutException:
                raise MailError("retry", "Microsoft 365 didn't answer in time.") from None
            except httpx.HTTPError as exc:
                raise MailError("pause", f"Couldn't reach Microsoft 365 ({exc.__class__.__name__}). Retrying shortly.",
                                until=now() + CONNECT_PAUSE) from None
            if response.status_code in (200, 202):
                return
            if response.status_code != 401:
                break  # a 401 is retried once with a fresh token (it may have been revoked or expired early)
        status = response.status_code
        code, detail = _graph_error(response)
        said = f"HTTP {status} {code}: {detail}".strip()[:300]
        if status == 429 or (status == 503 and response.headers.get("Retry-After")):
            raise MailError("pause", f"Microsoft 365 asked us to slow down ({said}). Sending resumes automatically.",
                            until=now() + _retry_after(response, CONNECT_PAUSE))
        if status in (401, 403) or "SendAs" in code or code in {"ErrorAccessDenied", "MailboxNotEnabledForRESTAPI"}:
            raise MailError("halt", f"Microsoft 365 refused to send as {self.config.sender} ({said}). The app needs the "
                                    "Mail.Send application permission with admin consent, and any application access "
                                    "policy must include this mailbox.")
        if status == 404 or code in {"ErrorInvalidUser", "ResourceNotFound"}:
            raise MailError("halt", f"Microsoft 365 has no mailbox {self.config.sender} ({said}). Check the sender address.")
        if status >= 500 or status == 408:
            raise MailError("retry", f"Microsoft 365 had a temporary problem ({said}).")
        raise MailError("rejected", f"Microsoft 365 refused this message ({said}).")

    def close(self):
        pass


def _retry_after(response, default: int) -> int:
    try:
        return min(3600, max(1, int(response.headers.get("Retry-After", default))))
    except (TypeError, ValueError):
        return default


def _graph_error(response) -> tuple[str, str]:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return "", (response.text or "")[:200]
    if isinstance(error, str):
        return error, ""
    return str(error.get("code") or ""), " ".join(str(error.get("message") or "").split())[:200]


# ---------------------------------------------------------------- the outbox sender

def pacing(per_minute: int) -> tuple[int, int]:
    """(seconds, emails) of one sending slot. The minute's allowance is spread over 10-second
    slots, so 30 a minute goes out as 5 every 10 seconds rather than one burst (a burst on
    each side of a minute boundary could break the provider's own per-minute limit)."""
    if per_minute < 6:
        return 60, per_minute
    return 10, per_minute // 6


def _due(timestamp: float):
    return or_(and_(OutboundEmail.status == "queued", OutboundEmail.next_attempt_at <= timestamp),
               and_(OutboundEmail.status == "sending", OutboundEmail.lease_until < timestamp))


def _snapshot(row: OutboundEmail) -> SimpleNamespace:
    return SimpleNamespace(id=row.id, kind=row.kind, invitation_id=row.invitation_id, to_address=row.to_address,
                           to_name=row.to_name, subject=row.subject, text_body=row.text_body, html_body=row.html_body,
                           from_name=row.from_name or "", reply_to=row.reply_to or "")


class MailSender:
    """Sends due outbox emails; :meth:`run_once` is called repeatedly by the worker."""

    def __init__(self, database, *, config_source=None, http: httpx.Client | None = None, transport_factory=None):
        self.database = database
        self.owner = uuid.uuid4().hex
        self.config_source = config_source or self._saved_config  # tests may pass their own
        self.http = http
        self.transport_factory = transport_factory  # tests: config -> transport
        self.tokens: dict = {}
        self._beat = 0.0
        self._quota_until = 0.0  # this minute's sends are used up: nothing to claim before then

    def _begin(self, db):
        if self.database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))

    def _saved_config(self) -> MailConfig:
        with self.database.sessions() as db:
            return mail_config(db)

    def run_once(self) -> int:
        """Send one batch if anything is due; returns how many emails were handled."""
        config = self.config_source()
        timestamp = now()
        if timestamp - self._beat >= HEARTBEAT_SECONDS:
            self._heartbeat(config, timestamp)
        if not config.configured or timestamp < self._quota_until or not self._may_send(config, timestamp):
            return 0
        with self.database.sessions() as db:  # a plain read first: an empty outbox never takes the write lock
            if db.scalar(select(OutboundEmail.id).where(_due(timestamp)).limit(1)) is None:
                return 0
        rows = self._claim(config, timestamp)
        if rows:
            self._deliver(config, rows)
        else:
            seconds, _ = pacing(config.per_minute)
            self._quota_until = (int(timestamp // seconds) + 1) * seconds
        return len(rows)

    def _heartbeat(self, config: MailConfig, timestamp: float):
        self._beat = timestamp
        with self.database.sessions.begin() as db:
            self._begin(db)
            state = maintenance_state(db, MAIL_STATE)
            state.last_result = {**(state.last_result or {}), "seen_at": timestamp, "provider": config.provider}
            state.updated_at = timestamp

    def _may_send(self, config: MailConfig, timestamp: float) -> bool:
        with self.database.sessions() as db:
            state = db.get(MaintenanceTask, MAIL_STATE)
            if state is None:
                return True
            halted = bool(state.halted_at)
            stale_halt = halted and (state.last_result or {}).get("halted_fingerprint") != config.fingerprint()
            paused = bool(state.next_run_at and state.next_run_at > timestamp)
        if stale_halt:  # the settings changed since it stopped: try again
            resume(self.database, reason="settings changed")
            return True
        return not halted and not paused

    def _claim(self, config: MailConfig, timestamp: float) -> list[SimpleNamespace]:
        with self.database.sessions.begin() as db:
            self._begin(db)
            # A code held up past its life would only confuse: it is dropped, and the candidate asks for a new one.
            db.execute(update(OutboundEmail).where(OutboundEmail.kind == CODE_KIND, OutboundEmail.status == "queued",
                                                   OutboundEmail.created_at < timestamp - CODE_LIFE)
                       .values(status="cancelled", last_error="The code expired before it could be sent", text_body="", html_body=""))
            # A sign-in code goes first (someone is waiting for it), then a test, then the rest in order.
            urgency = case((OutboundEmail.kind == CODE_KIND, 0), (OutboundEmail.kind == "test", 1), else_=2)
            query = (select(OutboundEmail).where(_due(timestamp))
                     .order_by(urgency, OutboundEmail.created_at, OutboundEmail.id).limit(BATCH))
            if not self.database.is_sqlite:
                query = query.with_for_update(skip_locked=True)
            rows = db.scalars(query).all()
            granted = self._reserve(db, timestamp, config.per_minute, len(rows))
            claimed = rows[:granted]
            for row in claimed:
                row.status = "sending"
                row.lease_owner = self.owner
                row.lease_until = timestamp + LEASE_SECONDS
                row.attempts += 1
            return [_snapshot(row) for row in claimed]

    def _reserve(self, db, timestamp: float, per_minute: int, wanted: int) -> int:
        """Take up to ``wanted`` of this slot's sends (shared by every worker process)."""
        if wanted <= 0:
            return 0
        seconds, cap = pacing(per_minute)
        from sqlalchemy.dialects.postgresql import insert as postgres_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        insert = sqlite_insert if self.database.is_sqlite else postgres_insert
        window = int(timestamp // seconds)
        db.execute(insert(Throttle).values(key="mail_per_minute", window=window, count=0).on_conflict_do_nothing(index_elements=["key"]))
        slot = db.scalar(select(Throttle).where(Throttle.key == "mail_per_minute").with_for_update())
        if slot.window != window:
            slot.window, slot.count = window, 0
        granted = max(0, min(wanted, cap - slot.count))
        slot.count += granted
        return granted

    def _transport(self, config: MailConfig):
        if self.transport_factory is not None:
            return self.transport_factory(config)
        if config.provider == "smtp":
            return SmtpTransport(config)
        if config.provider == "microsoft365":
            if self.http is None:
                self.http = httpx.Client(timeout=30)
            return GraphTransport(config, self.http, self.tokens)
        raise MailError("halt", f"Email isn't set up yet. {SETUP_HINT}")

    def _deliver(self, config: MailConfig, rows: list[SimpleNamespace]):
        transport = self._transport(config)
        try:
            for index, row in enumerate(rows):
                try:
                    message = build_message(config, row)
                except Exception as exc:  # a header the email library refuses (it raises several types)
                    self._finish(row, MailError("rejected", f"This email couldn't be built ({exc})."))
                    continue
                try:
                    transport.send(message, row)
                except MailError as exc:
                    if exc.kind in {"pause", "halt"}:
                        self._stop(config, exc, rows[index:])
                        return
                    self._finish(row, exc)
                except Exception as exc:  # a bug, not the provider: retry this email, keep going
                    logger.exception("Unexpected error while sending email %s", row.id)
                    self._finish(row, MailError("retry", f"Unexpected error ({exc.__class__.__name__})."))
                else:
                    self._finish(row, None)
        finally:
            transport.close()

    def _finish(self, row: SimpleNamespace, error: MailError | None):
        with self.database.sessions.begin() as db:
            self._begin(db)
            current = db.get(OutboundEmail, row.id, with_for_update=True)
            if current is None or current.status != "sending" or current.lease_owner != self.owner:
                return  # deleted with its assessment, or taken over after this worker's lease ended
            invitation = db.get(Invitation, current.invitation_id) if current.invitation_id else None
            if invitation is not None and invitation.email != current.to_address:
                invitation = None  # the address was changed meanwhile: this email no longer speaks for it
            timestamp = now()
            current.lease_owner = current.lease_until = None
            if error is None:
                current.status, current.sent_at, current.last_error = "sent", timestamp, ""
                if invitation is not None:
                    invitation.email_status, invitation.email_sent_at, invitation.email_error = "sent", timestamp, ""
                    invitation.emails_sent = (invitation.emails_sent or 0) + 1
            elif error.kind == "rejected" or current.attempts >= MAX_ATTEMPTS:
                reason = error.message if error.kind == "rejected" else \
                    f"Gave up after {current.attempts} tries. Last problem: {error.message}"
                current.status, current.last_error = "failed", reason
                if invitation is not None:
                    invitation.email_status, invitation.email_error = "failed", reason
            else:
                delay = RETRY_DELAYS[min(current.attempts, len(RETRY_DELAYS)) - 1]
                current.status, current.next_attempt_at, current.last_error = "queued", timestamp + delay, error.message
                if invitation is not None:
                    invitation.email_error = f"Retrying: {error.message}"
            if invitation is not None:
                invitation.updated_at = timestamp
            if current.onboarding_id:
                from .onboarding_mail import email_finished
                email_finished(db, current, timestamp)

    def _stop(self, config: MailConfig, error: MailError, rows: list[SimpleNamespace]):
        """Pause or halt sending; the unsent emails go back to the queue without using a try."""
        timestamp = now()
        with self.database.sessions.begin() as db:
            self._begin(db)
            for row in rows:
                current = db.get(OutboundEmail, row.id, with_for_update=True)
                if current is not None and current.status == "sending" and current.lease_owner == self.owner:
                    current.status = "queued"
                    current.attempts = max(0, current.attempts - 1)
                    current.lease_owner = current.lease_until = None
                    current.last_error = error.message
            state = maintenance_state(db, MAIL_STATE)
            result = dict(state.last_result or {})
            if error.kind == "halt":
                state.halted_at, state.halted_reason = timestamp, error.message
                result["halted_fingerprint"] = config.fingerprint()
            else:
                state.next_run_at = max(state.next_run_at or 0.0, error.until or timestamp + CONNECT_PAUSE)
                result["pause_reason"] = error.message
            state.last_result = result
            state.updated_at = timestamp
        logger.warning("Email sending %s: %s", "halted" if error.kind == "halt" else "paused", error.message)


def resume(database, *, reason: str = "") -> None:
    """Clear a halt or pause so the next run tries again."""
    with database.sessions.begin() as db:
        if database.is_sqlite:
            db.execute(text("BEGIN IMMEDIATE"))
        state = maintenance_state(db, MAIL_STATE)
        state.halted_at, state.halted_reason, state.next_run_at = None, "", None
        result = {k: v for k, v in (state.last_result or {}).items() if k not in {"halted_fingerprint", "pause_reason"}}
        if reason:
            result["resumed_because"] = reason
        state.last_result = result
        state.updated_at = now()


def mail_status(db, config: MailConfig | None = None) -> dict:
    """What the administrator's panel shows about sending (never a secret)."""
    config = config or mail_config(db)
    state = db.get(MaintenanceTask, MAIL_STATE)
    timestamp = now()
    result = (state.last_result or {}) if state else {}
    paused_until = state.next_run_at if state and state.next_run_at and state.next_run_at > timestamp else None
    base = link_base()
    return {**config.summary(),
            "halted": bool(state and state.halted_at), "halted_reason": state.halted_reason if state and state.halted_at else "",
            "paused_until": paused_until, "pause_reason": result.get("pause_reason", "") if paused_until else "",
            "sender_seen_at": result.get("seen_at"), "link_base": base,
            "link_problem": "" if base else LINK_PROBLEM}


def check_connection(config: MailConfig, *, http: httpx.Client | None = None, timeout: float = 15) -> str:
    """Sign in to the provider without sending anything (the settings page's "Test connection").

    Returns what worked; raises MailError (its message says what to fix)."""
    if config.provider == "smtp":
        transport = SmtpTransport(config, timeout=timeout)
        try:
            transport.connect()
        finally:
            transport.close()
        signed_in = f" and signed in as {config.smtp_username}" if config.smtp_username else " (this server needs no sign-in)"
        return f"Connected to {config.smtp_host}:{config.smtp_port}{signed_in}. Nothing was sent."
    if config.provider == "microsoft365":
        client = http or httpx.Client(timeout=timeout)
        try:
            GraphTransport(config, client, {})._token(fresh=True)
        finally:
            if http is None:
                client.close()
        return (f"Signed in to Microsoft 365. Nothing was sent: send a test email to confirm the app may send as "
                f"{config.sender}.")
    raise MailError("halt", "Choose SMTP or Microsoft 365 first.")
