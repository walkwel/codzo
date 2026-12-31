"""The other parts of onboarding HR can change: the emails, the ending page, the company
brief and the options, each with a ready default (so onboarding works before anyone edits
anything) and the checks a save goes through.

Each part is one OnboardingConfig row holding a small JSON document. ``read`` returns the
saved value or the default; ``clean`` checks what a browser sent. The default company brief
uses only what Walkwel's own website says about the company.
"""
from __future__ import annotations

import base64
import binascii
import copy
import re

from sqlalchemy import select

from .database import OnboardingConfig
from .invite_csv import normal_email
from .onboarding_form import DEFAULT_FORM, ID, FormProblems, clean_form, tidy
from .router import email_problem, phone_problem

TOKEN = re.compile(r"\{([a-z_]+)\}")
SUBJECT_MAX = 200
BODY_MAX = 8000
COMPANY = "Walkwel Technology"

# Fill-ins the emails can use, with what each one stands for (shown in the editor).
PLACEHOLDERS = {
    "name": "The candidate's full name",
    "first_name": "Their first name",
    "link": "Their personal onboarding link (a button in the email)",
    "email": "The email address they must verify with",
    "deadline": "When the link stops working",
    "company": COMPANY,
    "hr_email": "The HR contact address from Options",
}

DEFAULT_EMAIL = {
    "sender_name": "Walkwel HR Team",
    "reply_to": "hr@walkweltech.com",
    "button": "Start my onboarding",
    "subject": "Welcome to Walkwel, {first_name}! Complete your joining form",
    "body": "Hi {name},\n\n"
            "Congratulations! You've been selected to join {company}, and we can't wait to have you with us.\n\n"
            "Before your first day, please complete your joining form. It has your personal details, education, skills and documents, "
            "and everything is saved as you go.\n\n"
            "{link}\n\n"
            "How it works:\n"
            "1. Open the link and enter this email address ({email}) and the phone number you registered with us.\n"
            "2. Enter the 6-digit code we email you.\n"
            "3. Fill in the form, attach your documents and submit.\n\n"
            "Please finish by {deadline}.\n\n"
            "Keep handy: your marksheets, Aadhaar and PAN card, college ID, a passport-size photo, your bank passbook and your latest "
            "resume, as PDFs or clear photos.\n\n"
            "This link is only for you, so please don't forward it. Questions? Just reply to this email.\n\n"
            "Warm regards,\n"
            "Walkwel HR Team",
    "reminder_subject": "Reminder: your Walkwel joining form is waiting",
    "reminder_body": "Hi {first_name},\n\n"
                     "Your joining form for {company} isn't complete yet. Anything you've already filled in is saved, so you can carry on "
                     "where you stopped.\n\n"
                     "{link}\n\n"
                     "Please finish by {deadline}. If something is holding you up, reply to this email and we'll help.\n\n"
                     "Warm regards,\n"
                     "Walkwel HR Team",
}

DEFAULT_FINISH = {
    "headline": "You're all set, {first_name}!",
    "message": "Your joining form has reached our HR team. We'll check your details and get in touch if we need anything else.",
    "bring_title": "What to bring on your joining day",
    "bring_note": "Please carry a self-attested copy of each document along with the originals.",
    "bring": [
        {"title": "Original educational certificates", "note": "For verification."},
        {"title": "Photocopies of your educational documents", "note": "10th, 12th / diploma and graduation marksheets."},
        {"title": "Original Aadhaar and PAN card", "note": "For verification."},
        {"title": "Two passport-size photographs", "note": ""},
        {"title": "College NOC", "note": "If it applies to you."},
        {"title": "Your personal laptop", "note": "In working condition, as instructed."},
    ],
    "company_title": "Get to know Walkwel",
    "company_text": "Who we are, what we build and how we work. A five-minute read before your first day.",
    "questions_title": "Have a question?",
    "questions_text": "Ask our HR team anything about your joining. We'll reply here and by email.",
}

DEFAULT_COMPANY = {
    "eyebrow": "Welcome to Walkwel",
    "headline": "Build what matters. Grow where you belong.",
    "intro": "Walkwel is an AI-first engineering studio. Since 2015, we've shipped 200+ products for ambitious startups and global "
             "enterprises.",
    "blocks": [
        {"id": "numbers", "kind": "stats", "title": "Walkwel in numbers", "text": "", "items": [
            {"title": "2015", "text": "Founded in North India"}, {"title": "200+", "text": "Products shipped"},
            {"title": "40+", "text": "Engineers, designers and AI specialists"}, {"title": "10+", "text": "Years of building"}]},
        {"id": "mission", "kind": "quote", "title": "Our mission",
         "text": "To build AI-powered software that solves real problems, delivered with precision, transparency, and a relentless "
                 "commitment to quality.", "items": []},
        {"id": "services", "kind": "cards", "title": "What we do",
         "text": "Every capability is engineered from the ground up with AI at the core.", "items": [
             {"title": "Enterprise AI & Data", "text": ""}, {"title": "GenAI Products", "text": ""},
             {"title": "Agentic Automation", "text": ""}, {"title": "AI-Native Web App Engineering", "text": ""},
             {"title": "AI Commerce", "text": ""}, {"title": "AIOps & Cloud", "text": ""}, {"title": "AI Content", "text": ""}]},
        {"id": "principles", "kind": "cards", "title": "How we work", "text": "Four principles behind every project.", "items": [
            {"title": "Engineering Discipline", "text": "We write code that lasts. Architecture decisions are made for the long game, not the deadline."},
            {"title": "AI as Default", "text": "We don't bolt AI on. It's the first tool we reach for."},
            {"title": "Radical Transparency", "text": "No smoke and mirrors. You see our work, our roadblocks, and our reasoning, in real time."},
            {"title": "Outcome Obsession", "text": "We measure ourselves by what our clients achieve, not the hours logged."}]},
        {"id": "journey", "kind": "steps", "title": "Our story", "text": "", "items": [
            {"title": "2015 · Founded in North India", "text": "A 4-person team ships its first SaaS products."},
            {"title": "2019 · 50+ products", "text": "Expansion to the US and EU, with clients across logistics, e-commerce and govtech."},
            {"title": "2022 · AI-first engineering", "text": "Our whole methodology rebuilt around LLMs, agents and AI ops."},
            {"title": "2025 · 200+ products", "text": "Mohali IT Park, North America and the United Kingdom."}]},
        {"id": "technology", "kind": "chips", "title": "Technologies you'll meet", "text": "", "items": [
            {"title": t, "text": ""} for t in ("React", "Next.js", "Vue.js", "Angular", "TypeScript", "Node.js", "Python", "PostgreSQL",
                                               "MongoDB", "Redis", "GraphQL", "LangChain", "OpenAI API", "PyTorch", "AWS", "GCP", "Azure",
                                               "Docker", "Kubernetes")]},
        {"id": "life", "kind": "cards", "title": "Life at Walkwel", "text": "More than a workplace: a craft studio.", "items": [
            {"title": "Team culture", "text": "Collaborative, AI-first and outcome-driven."},
            {"title": "Grow with purpose", "text": "Upskilling, mentorship and team retreats."},
            {"title": "Real impact", "text": "Work for global clients, from your first projects."}]},
        {"id": "visit", "kind": "text", "title": "Where to find us",
         "text": "A-45, The Atrium, Quark City, Phase 8B, Industrial Area, Sector 74, Sahibzada Ajit Singh Nagar (Mohali), Punjab 160055\n\n"
                 "walkweltech.com", "items": []},
    ],
}

DEFAULT_OPTIONS = {
    "contact_email": "hr@walkweltech.com",
    "contact_phone": "",
    "link_days": 14,
    "notify_email": "hr@walkweltech.com",
    "notify_submitted": True,
    "notify_question": True,
}

BLOCK_KINDS = {"text", "stats", "cards", "steps", "chips", "quote", "photo"}
BLOCKS_MAX = 30
ITEMS_MAX = 40
IMAGE_BYTES_MAX = 400_000
COMPANY_BYTES_MAX = 3_000_000
LINK_DAYS = (1, 90)


class ContentProblems(Exception):
    """What's wrong with a saved part: {field: message}."""

    def __init__(self, problems: dict[str, str]):
        super().__init__(next(iter(problems.values()), "Check the highlighted fields"))
        self.problems = problems


def _address(value) -> str:
    return normal_email(tidy(value, 254))


def template_problem(text: str, *, link: bool) -> str:
    unknown = sorted({key for key in TOKEN.findall(text) if key not in PLACEHOLDERS})
    if unknown:
        return (f"Unknown fill-in{'s' if len(unknown) > 1 else ''}: {', '.join('{' + k + '}' for k in unknown)}. "
                f"Use only: {', '.join('{' + k + '}' for k in PLACEHOLDERS)}.")
    if link and "{link}" not in text:
        return "Include {link} in the message, so candidates can open their form."
    return ""


def clean_email(raw: dict) -> dict:
    value = {"sender_name": tidy(raw.get("sender_name"), 120), "reply_to": _address(raw.get("reply_to")),
             "button": tidy(raw.get("button"), 60) or DEFAULT_EMAIL["button"]}
    problems = {}
    if value["reply_to"] and (problem := email_problem(value["reply_to"])):
        problems["reply_to"] = problem
    if re.search(r'[<>"]', value["sender_name"]):
        problems["sender_name"] = "Leave out < > and quote marks."
    for prefix in ("", "reminder_"):
        subject, body = tidy(raw.get(prefix + "subject"), SUBJECT_MAX + 1), tidy(raw.get(prefix + "body"), BODY_MAX + 1, lines=True)
        value[prefix + "subject"], value[prefix + "body"] = subject, body
        if not subject:
            problems[prefix + "subject"] = "Write a subject."
        elif len(subject) > SUBJECT_MAX:
            problems[prefix + "subject"] = f"Keep the subject under {SUBJECT_MAX} characters."
        elif "{link}" in subject:
            problems[prefix + "subject"] = "Put the link in the message, not in the subject."
        elif problem := template_problem(subject, link=False):
            problems[prefix + "subject"] = problem
        if not body:
            problems[prefix + "body"] = "Write a message."
        elif len(body) > BODY_MAX:
            problems[prefix + "body"] = f"Keep the message under {BODY_MAX:,} characters."
        elif problem := template_problem(body, link=True):
            problems[prefix + "body"] = problem
    if problems:
        raise ContentProblems(problems)
    return value


def _items(raw, limit: int, title_max: int, text_max: int, text_key: str = "text") -> list[dict]:
    items = []
    for item in (raw if isinstance(raw, list) else [])[:limit]:
        if isinstance(item, dict):
            title, text = tidy(item.get("title"), title_max), tidy(item.get(text_key), text_max, lines=True)
            if title or text:
                items.append({"title": title, text_key: text})
    return items


def clean_finish(raw: dict) -> dict:
    value = {"headline": tidy(raw.get("headline"), 120), "message": tidy(raw.get("message"), 1500, lines=True),
             "bring_title": tidy(raw.get("bring_title"), 120), "bring_note": tidy(raw.get("bring_note"), 600, lines=True),
             "bring": _items(raw.get("bring"), ITEMS_MAX, 160, 400, "note"),
             "company_title": tidy(raw.get("company_title"), 120), "company_text": tidy(raw.get("company_text"), 600, lines=True),
             "questions_title": tidy(raw.get("questions_title"), 120), "questions_text": tidy(raw.get("questions_text"), 600, lines=True)}
    problems = {}
    for key, label in (("headline", "the headline"), ("message", "the message"), ("company_title", "the company card's title"),
                       ("questions_title", "the questions title")):
        if not value[key]:
            problems[key] = f"Write {label}."
        elif problem := template_problem(value[key], link=False):
            problems[key] = problem
    if any(not item["title"] for item in value["bring"]):
        problems["bring"] = "Give every item a name."
    if value["bring"] and not value["bring_title"]:
        problems["bring_title"] = "Write a title for the list."
    if problems:
        raise ContentProblems(problems)
    return value


IMAGE = re.compile(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)")


def _image_problem(value: str) -> str:
    match = IMAGE.fullmatch(value)
    if not match:
        return "Choose a JPG, PNG or WebP photo."
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        return "This photo can't be read. Choose it again."
    if len(data) > IMAGE_BYTES_MAX:
        return "This photo is too large. Choose a smaller one."
    kind = {"png": data.startswith(b"\x89PNG\r\n\x1a\n"), "jpeg": data.startswith(b"\xff\xd8\xff"),
            "webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP"}[match.group(1)]
    return "" if kind else "This photo can't be read. Choose it again."


def clean_company(raw: dict) -> dict:
    value = {"eyebrow": tidy(raw.get("eyebrow"), 80), "headline": tidy(raw.get("headline"), 160),
             "intro": tidy(raw.get("intro"), 1500, lines=True), "blocks": []}
    problems = {}
    if not value["headline"]:
        problems["headline"] = "Write a headline."
    blocks = raw.get("blocks") if isinstance(raw.get("blocks"), list) else []
    if len(blocks) > BLOCKS_MAX:
        problems["blocks"] = f"Keep it to {BLOCKS_MAX} parts."
    seen, total = set(), 0
    for item in blocks[:BLOCKS_MAX]:
        bid = str(item.get("id") or "") if isinstance(item, dict) else ""
        if not ID.fullmatch(bid) or bid in seen or item.get("kind") not in BLOCK_KINDS:
            problems["blocks"] = "A part can't be read. Remove it and add it again."
            continue
        seen.add(bid)
        block = {"id": bid, "kind": item["kind"], "title": tidy(item.get("title"), 120), "text": tidy(item.get("text"), 5000, lines=True),
                 "items": _items(item.get("items"), ITEMS_MAX, 160, 800) if item["kind"] in {"stats", "cards", "steps", "chips"} else []}
        if item.get("hidden") is True:
            block["hidden"] = True
        if item["kind"] == "photo":
            block["image"] = str(item.get("image") or "")
            total += len(block["image"])
            if not block["image"]:
                problems[f"block.{bid}"] = "Choose a photo, or remove this part."
            elif problem := _image_problem(block["image"]):
                problems[f"block.{bid}"] = problem
        elif item["kind"] in {"text", "quote"}:
            if not block["text"]:
                problems[f"block.{bid}"] = "Write something here, or remove this part."
        elif not block["items"]:
            problems[f"block.{bid}"] = "Add at least one entry, or remove this part."
        value["blocks"].append(block)
    if total > COMPANY_BYTES_MAX:
        problems["blocks"] = "The photos are too large together. Remove one, or choose smaller ones."
    if problems:
        raise ContentProblems(problems)
    return value


def clean_options(raw: dict) -> dict:
    days = raw.get("link_days")
    value = {"contact_email": _address(raw.get("contact_email")), "contact_phone": tidy(raw.get("contact_phone"), 32),
             "link_days": days, "notify_email": _address(raw.get("notify_email")),
             "notify_submitted": raw.get("notify_submitted") is True, "notify_question": raw.get("notify_question") is True}
    problems = {}
    if problem := email_problem(value["contact_email"]):
        problems["contact_email"] = problem
    if value["contact_phone"] and (problem := phone_problem(value["contact_phone"])):
        problems["contact_phone"] = problem
    if isinstance(days, bool) or not isinstance(days, int) or not LINK_DAYS[0] <= days <= LINK_DAYS[1]:
        problems["link_days"] = f"Choose between {LINK_DAYS[0]} and {LINK_DAYS[1]} days."
    if value["notify_email"]:
        if problem := email_problem(value["notify_email"]):
            problems["notify_email"] = problem
    elif value["notify_submitted"] or value["notify_question"]:
        problems["notify_email"] = "Enter the address to notify, or turn both alerts off."
    if problems:
        raise ContentProblems(problems)
    return value


def _clean_form(raw: dict) -> dict:
    try:
        return clean_form(raw)
    except FormProblems as exc:
        raise ContentProblems({"form": exc.problems}) from None  # the builder shows each beside its field


PARTS = {
    "form": (DEFAULT_FORM, _clean_form),
    "email": (DEFAULT_EMAIL, clean_email),
    "finish": (DEFAULT_FINISH, clean_finish),
    "company": (DEFAULT_COMPANY, clean_company),
    "options": (DEFAULT_OPTIONS, clean_options),
}
_DEFAULTS = {key: clean(default) for key, (default, clean) in PARTS.items()}


def default(key: str) -> dict:
    return copy.deepcopy(_DEFAULTS[key])


def clean(key: str, raw) -> dict:
    return PARTS[key][1](raw if isinstance(raw, dict) else {})


def read(db, key: str) -> tuple[dict, int]:
    """(the part in use, its version); version 0 is the built-in default."""
    row = db.get(OnboardingConfig, key)
    if row is None:
        return default(key), 0
    # A part saved by an older release keeps working: settings added since use their default.
    return (row.value if key == "form" else {**default(key), **row.value}), row.version


def read_all(db) -> dict[str, tuple[dict, int]]:
    rows = {row.key: row for row in db.scalars(select(OnboardingConfig))}
    return {key: ((rows[key].value if key == "form" else {**default(key), **rows[key].value}), rows[key].version) if key in rows
            else (default(key), 0) for key in PARTS}
