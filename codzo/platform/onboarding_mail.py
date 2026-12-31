"""Onboarding emails: the link and its reminder (HR's own words), the sign-in code, and the
short notes that follow (form received, changes needed, a reply, an alert for HR).

They wait in the same outbox as every other email (mail.MailSender: pace, retries, pause and
halt), so nothing here sends directly. The sign-in code goes ahead of everything else, and
its text is wiped from the outbox as soon as it has been sent.
"""
from __future__ import annotations

import html
import re

from sqlalchemy import delete, update

from .database import OnboardingPerson, OutboundEmail, now
from .mail import CODE_KIND, Rendered, format_time, link_base, mail_status
from .onboarding_content import COMPANY, TOKEN
from .secret_box import SecretUnreadable, unseal

LINK_KIND = "onboarding"
NOTE_KIND = "onboarding_note"
SAMPLE_PERSON = {"name": "Asha Verma", "email": "asha.verma@example.com"}
URL = re.compile(r"https?://[^\s<>\"']+")


# ---------------------------------------------------------------- links and fill-ins

def onboarding_link(token: str) -> str:
    base = link_base()
    return f"{base}/onboarding/{token}" if base else ""


def person_link(person: OnboardingPerson) -> str:
    """The person's own link, or "" when the server's address isn't set or its key changed."""
    try:
        return onboarding_link(unseal(person.token))
    except SecretUnreadable:
        return ""


def first_name(name: str) -> str:
    """The name to greet someone with; an initial ("K. Asha") isn't one."""
    words = name.split()
    return next((w for w in words if len(w.strip(".")) > 1), words[0] if words else "there")


def person_values(name: str, email: str, link: str, expires_at: float | None, options: dict) -> dict:
    return {"name": name, "first_name": first_name(name), "email": email, "link": link, "deadline": format_time(expires_at),
            "company": COMPANY, "hr_email": options["contact_email"]}


def fill(text: str, values: dict) -> str:
    return TOKEN.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


# ---------------------------------------------------------------- the look

def _inline(text: str) -> str:
    """Escaped text with web addresses made clickable."""
    out, last = [], 0
    for match in URL.finditer(text):
        url = match.group(0).rstrip(".,;:!?)")
        out.append(html.escape(text[last:match.start()]))
        out.append(f'<a href="{html.escape(url, quote=True)}" style="color:#4d48df">{html.escape(url)}</a>')
        last = match.start() + len(url)
    out.append(html.escape(text[last:]))
    return "".join(out)


def _button(link: str, label: str) -> str:
    safe = html.escape(link, quote=True)
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:6px 0 10px"><tr>'
            f'<td bgcolor="#4d48df" style="border-radius:10px;background:#4d48df;mso-padding-alt:14px 28px">'
            f'<a href="{safe}" style="display:inline-block;padding:14px 28px;font-size:16px;font-weight:700;color:#ffffff;text-decoration:none">'
            f'{html.escape(label)}</a></td></tr></table>'
            f'<p style="margin:0 0 18px;font-size:12.5px;line-height:1.5;color:#5d668e">If the button doesn\'t work, copy this address into '
            f'your browser:<br><a href="{safe}" style="color:#4d48df;word-break:break-all">{safe}</a></p>')


def _page(inner: str, preview: str = "") -> str:
    """The branded frame every onboarding email shares: plain tables, so every mail app shows it.

    The parts for "mso" are for Outlook on Windows, which ignores max-width and link padding."""
    return ('<!doctype html><html><body style="margin:0;padding:0;background:#f4f5fb">'
            f'<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{html.escape(preview)}</div>'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f5fb"><tr><td align="center" style="padding:28px 14px">'
            '<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0"><tr><td><![endif]-->'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;font-family:Segoe UI,Helvetica,Arial,sans-serif">'
            '<tr><td bgcolor="#141d58" style="padding:26px 32px;border-radius:16px 16px 0 0;background:#141d58">'
            '<span style="font-size:22px;font-weight:800;letter-spacing:-.3px;color:#ffffff">Walkwel</span>'
            '<span style="font-size:13px;color:#eacb86;padding-left:10px">Onboarding</span></td></tr>'
            '<tr><td bgcolor="#dcb258" style="height:4px;line-height:4px;font-size:0;background:#dcb258">&nbsp;</td></tr>'
            '<tr><td bgcolor="#ffffff" style="padding:32px;border-radius:0 0 16px 16px;background:#ffffff;font-size:15px;line-height:1.65;color:#1b2348">'
            f'{inner}</td></tr>'
            f'<tr><td style="padding:18px 32px;font-size:12px;line-height:1.5;color:#5d668e;text-align:center">{html.escape(COMPANY)}</td></tr>'
            '</table><!--[if mso]></td></tr></table><![endif]--></td></tr></table></body></html>')


def render_message(subject: str, body: str, values: dict, *, button: str) -> Rendered:
    """HR's template for one person. A line that is only {link} becomes the button."""
    paragraphs, current = [], []

    def close():
        if current:
            paragraphs.append(f'<p style="margin:0 0 16px">{"<br>".join(current)}</p>')
            current.clear()

    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line in lines:
        if line.strip() == "{link}":
            close()
            paragraphs.append(_button(values["link"], button))
        elif line.strip():
            current.append(_inline(fill(line, values)))
        else:
            close()
    close()
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(fill(line, values) for line in lines)).strip()
    return Rendered(subject=" ".join(fill(subject, values).split())[:300], text=text, html=_page("".join(paragraphs), text[:110]))


def _note(subject: str, paragraphs: list[str], *, link: str = "", button: str = "", quote: str = "", sign: str = "") -> Rendered:
    """One of the short fixed emails."""
    text = "\n\n".join(paragraphs[:1] + ([quote] if quote else []) + paragraphs[1:] + ([link] if link else []) + ([sign] if sign else []))
    parts = [f'<p style="margin:0 0 16px">{_inline(p)}</p>' for p in paragraphs]
    if quote:
        lines = "<br>".join(html.escape(line) for line in quote.split("\n"))
        parts.insert(1, f'<div style="margin:0 0 18px;padding:14px 18px;border-left:4px solid #dcb258;border-radius:0 10px 10px 0;background:#fbf8ef">{lines}</div>')
    if link:
        parts.append(_button(link, button))
    if sign:
        parts.append(f'<p style="margin:0">{"<br>".join(html.escape(line) for line in sign.split(chr(10)))}</p>')
    return Rendered(subject=subject[:300], text=text, html=_page("".join(parts), paragraphs[0]))


# ---------------------------------------------------------------- the outbox

def _queue(db, person, message: Rendered, *, kind: str, email: dict, to: str = "", to_name: str = "", actor: str = "",
           sender_name: str = "", reply_to: str | None = None) -> OutboundEmail:
    timestamp = now()
    row = OutboundEmail(kind=kind, onboarding_id=person.id if person is not None else None,
                        to_address=to or person.email, to_name=to_name if to else person.name, subject=message.subject,
                        text_body=message.text, html_body=message.html, from_name=sender_name or email["sender_name"],
                        reply_to=email["reply_to"] if reply_to is None else reply_to, created_by=actor, created_at=timestamp,
                        next_attempt_at=timestamp)
    db.add(row)
    return row


def queue_link(db, person: OnboardingPerson, email: dict, options: dict, *, actor: str, reminder: bool = False) -> None:
    """The onboarding link (or its reminder), in HR's words, with this person's details filled in."""
    prefix = "reminder_" if reminder else ""
    cancel_queued(db, person.id, LINK_KIND)
    values = person_values(person.name, person.email, person_link(person), person.expires_at, options)
    message = render_message(email[prefix + "subject"], email[prefix + "body"], values, button=email["button"])
    _queue(db, person, message, kind=LINK_KIND, email=email, actor=actor)
    person.email_status, person.email_error, person.updated_at = "queued", "", now()


def queue_code(db, person: OnboardingPerson, code: str, email: dict, minutes: int) -> OutboundEmail:
    cancel_queued(db, person.id, CODE_KIND)
    spaced = f"{code[:3]} {code[3:]}"
    lead = f"Hi {first_name(person.name)}, use this code to open your Walkwel onboarding form:"
    after = (f"It works for {minutes} minutes and only once.",
             "Never share this code. Nobody from Walkwel will ask you for it. If you didn't ask for it, ignore this email: "
             "your form stays locked.")
    inner = (f'<p style="margin:0 0 18px">{html.escape(lead)}</p>'
             '<p style="margin:0 0 18px;padding:18px;border-radius:12px;background:#f4f3ff;text-align:center;font-size:34px;font-weight:800;'
             f'letter-spacing:6px;color:#141d58">{spaced}</p>'
             f'<p style="margin:0 0 12px">{html.escape(after[0])}</p><p style="margin:0;color:#5d668e;font-size:13.5px">{html.escape(after[1])}</p>')
    # The code stays out of the subject, which phones show on a locked screen.
    message = Rendered(subject="Your Walkwel onboarding code", text="\n\n".join((lead, code, *after)), html=_page(inner, lead))
    return _queue(db, person, message, kind=CODE_KIND, email=email)


def queue_received(db, person, email: dict, *, day: bool) -> None:
    """``day``: their page also shows the joining day, hour by hour."""
    page = ("to see your joining day hour by hour and what to bring, to read about Walkwel, or to ask us a question." if day else
            "to see what to bring on your joining day, read about Walkwel, or ask us a question.")
    _queue(db, person, _note("We've received your joining form", [
        f"Hi {first_name(person.name)}, thank you! Your joining form and documents have reached our HR team.", f"Open your link any time {page}"],
        link=person_link(person), button="Open my onboarding page", sign=f"Warm regards,\n{email['sender_name']}"), kind=NOTE_KIND, email=email)


def queue_changes(db, person, email: dict, note: str, actor: str) -> None:
    _queue(db, person, _note("Your Walkwel joining form needs a small change", [
        f"Hi {first_name(person.name)}, we've looked through your joining form and need you to correct something:",
        "Your answers are still there. Open your form, make the change and submit it again."],
        quote=note, link=person_link(person), button="Open my form", sign=f"Warm regards,\n{email['sender_name']}"),
        kind=NOTE_KIND, email=email, actor=actor)


def queue_reply(db, person, email: dict, body: str, actor: str) -> None:
    _queue(db, person, _note("HR replied to your question", [
        f"Hi {first_name(person.name)}, our HR team has replied:", "You can answer on your onboarding page."],
        quote=body, link=person_link(person), button="Open the conversation", sign=f"Warm regards,\n{email['sender_name']}"),
        kind=NOTE_KIND, email=email, actor=actor)


def queue_alert(db, person, email: dict, options: dict, *, question: str = "") -> None:
    """Tell HR that a form arrived or someone asked something (names only: details stay in the admin site)."""
    if not options["notify_email"] or not options["notify_question" if question else "notify_submitted"]:
        return
    base = link_base()
    admin = f"{base}/admin" if base else ""
    if question:
        message = _note(f"Onboarding question from {person.name}", [f"{person.name} asked:", "Reply from Onboarding › Questions in the admin site."],
                        quote=question, link=admin, button="Open the admin site")
    else:
        message = _note(f"Joining form received: {person.name}", [f"{person.name} has submitted their joining form.",
                        "Review it from the Onboarding section of the admin site."], link=admin, button="Open the admin site")
    _queue(db, person, message, kind=NOTE_KIND, email=email, to=options["notify_email"], to_name="", sender_name="Walkwel Onboarding", reply_to="")


def cancel_queued(db, person_id: str, kind: str | None = None) -> None:
    """Drop emails for this person that haven't gone out yet."""
    where = [OutboundEmail.onboarding_id == person_id, OutboundEmail.status == "queued"]
    if kind:
        where.append(OutboundEmail.kind == kind)
    changes = {"status": "cancelled", "last_error": "Replaced by a newer email or stopped by an administrator"}
    if kind == CODE_KIND:
        changes |= {"text_body": "", "html_body": ""}
    db.execute(update(OutboundEmail).where(*where).values(**changes))


def forget_emails(db, person_id: str) -> None:
    db.execute(delete(OutboundEmail).where(OutboundEmail.onboarding_id == person_id))


def email_finished(db, row: OutboundEmail, timestamp: float) -> None:
    """The sender finished with an onboarding email: update the person and wipe a sent code."""
    if row.kind == CODE_KIND and row.status != "queued":
        row.text_body = row.html_body = ""
    if row.kind != LINK_KIND:
        return
    person = db.get(OnboardingPerson, row.onboarding_id)
    if person is None or person.email != row.to_address:
        return  # deleted, or the address was corrected meanwhile
    if row.status == "sent":
        person.email_status, person.email_error, person.email_sent_at = "sent", "", timestamp
        person.emails_sent = (person.emails_sent or 0) + 1
    elif row.status == "failed":
        person.email_status, person.email_error = "failed", row.last_error
    else:
        person.email_error = f"Retrying: {row.last_error}"
    person.updated_at = timestamp


def sending_problem(db) -> str:
    """Why emails can't go out right now ("" when they can), in the administrator's words."""
    status = mail_status(db)
    if not status["configured"]:
        return status["problem"]
    if status["halted"]:
        return status["halted_reason"]
    return ""
