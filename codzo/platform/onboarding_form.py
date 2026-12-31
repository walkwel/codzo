"""The onboarding form: what HR can build, the default joining form, and the checks on answers.

A form is sections of fields (JSON, saved with onboarding_content's "form" part). Every
field an administrator saves goes through :func:`clean_form`, and every answer a candidate
sends through :func:`draft_answers` (saving as they type: lenient) or
:func:`check_answers` (submitting: every rule). The browser applies the same answer rules
(frontend/src/onboarding/rules.js) and words them the same way; both are checked against
tests/onboarding_rules.json.

Answers are ``{field id: value}``. A value is text, a list of options (checkboxes), a list
of rows (``list``), ``True`` (consent) or ``{"na": True}`` for "Not applicable". Documents
aren't in the answers: they are the person's OnboardingFile rows for that field.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime

from .mail import _zone
from .router import email_problem, phone_problem

SECTIONS_MAX = 30
FIELDS_MAX = 60        # in one section
FORM_FIELDS_MAX = 300  # in the whole form
SUBFIELDS_MAX = 12
OPTIONS_MAX = 60
TEXT_MAX = 5000        # characters in any one answer
ROWS_MAX = 30
FILE_MB_MAX = 10       # one upload; the web server refuses larger requests
FILES_MAX = 10         # in one field

TYPES = {"text", "textarea", "email", "phone", "number", "date", "select", "radio", "checkboxes", "file", "list", "consent",
         "signature", "note"}
SUB_TYPES = TYPES - {"file", "list", "consent", "signature", "note"}  # what a row of a list can hold
WITH_OPTIONS = {"select", "radio", "checkboxes"}
FILE_KINDS = {"pdf": "PDF", "image": "JPG or PNG", "word": "Word"}
PREFILL = {"name", "email", "phone", "course", "roll_number"}
DATE_RULES = {"any", "past", "future"}
ICONS = {"user", "map-pin", "heart", "briefcase", "graduation", "school", "sparkles", "rocket", "users", "id-card", "folder",
         "signature", "file", "bank", "languages", "phone", "calendar", "home", "laptop", "star"}
SAME_AS_TYPES = {"text", "textarea", "phone", "email"}

# Ready-made checks for short text: (what it must match, what to say).
FORMATS = {
    "letters": (re.compile(r"[^\W\d_][^\d_]*"), "Use letters only, without digits."),
    "digits": (re.compile(r"[0-9]+"), "Use digits only."),
    "aadhaar": (re.compile(r"[2-9][0-9]{3} ?[0-9]{4} ?[0-9]{4}"), "An Aadhaar number has 12 digits, for example 2345 6789 0123."),
    "pan": (re.compile(r"[A-Za-z]{5}[0-9]{4}[A-Za-z]"), "A PAN has 5 letters, 4 digits and a letter, for example ABCDE1234F."),
    "pincode": (re.compile(r"[1-9][0-9]{5}"), "A PIN code has 6 digits, for example 160055."),
    "ifsc": (re.compile(r"[A-Za-z]{4}0[A-Za-z0-9]{6}"), "An IFSC code has 11 characters, for example SBIN0001234."),
    "url": (re.compile(r"https?://[^\s/]+\.[^\s]+"), "Enter the full link, starting with https://"),
}
ID = re.compile(r"[a-z][a-z0-9_]{0,39}")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029\ud800-\udfff]")
NA = {"na": True}


def is_na(value) -> bool:
    return isinstance(value, dict) and value.get("na") is True


def today() -> date:
    """Today where the company is (CODZO_MAIL_TIMEZONE), not where the server is."""
    return datetime.now(_zone()).date()


def tidy(value, limit: int, *, lines: bool = False) -> str:
    """Text as stored: no control characters, trimmed, one line unless ``lines``."""
    text = CONTROL.sub("", str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n"))
    if not lines:
        text = " ".join(text.split())
    return text.strip()[:limit]


# ---------------------------------------------------------------- the default form

def _f(id, type, label, **extra) -> dict:
    return {"id": id, "type": type, "label": label, **extra}


LEVELS = ["Beginner", "Intermediate", "Advanced"]
FLUENCY = ["Basic", "Good", "Fluent"]
ONE_DOCUMENT = {"accept": ["pdf", "image"], "max_mb": 5, "max_files": 1}

DEFAULT_FORM = {
    "title": "Internship joining form",
    "intro": "We're glad you're joining us. Fill in each step at your own pace: your answers are saved as you go, and you can "
             "come back to this link any time before you submit.",
    "privacy": "Your details and documents are used only for your joining at Walkwel Technology. They are stored encrypted and "
               "seen only by our HR team.",
    "sections": [
        {"id": "personal", "title": "About you", "icon": "user",
         "description": "The basics, exactly as they appear on your official records.",
         "fields": [
             _f("full_name", "text", "Full name (as per Aadhaar)", prefill="name", min_length=2, max_length=120),
             _f("father_name", "text", "Father's name", max_length=120, width="half"),
             _f("dob", "date", "Date of birth", date_rule="past", width="half"),
             _f("guardian_name", "text", "Parent / guardian's name", max_length=120, width="half",
                help="Whoever we should keep informed. It can be your father."),
             _f("guardian_phone", "phone", "Parent / guardian's mobile number", width="half"),
             _f("mobile", "phone", "Your mobile number", prefill="phone", width="half"),
             _f("personal_email", "email", "Your personal email", prefill="email", locked=True, width="half",
                help="This is the email you verified, so it can't be changed here."),
         ]},
        {"id": "address", "title": "Address & emergency contact", "icon": "map-pin",
         "description": "Where you live, and who we should call if you ever need help.",
         "fields": [
             _f("current_address", "textarea", "Current address", placeholder="House / flat, street, city, state and PIN code",
                min_length=10, max_length=500),
             _f("permanent_address", "textarea", "Permanent address", placeholder="House / flat, street, city, state and PIN code",
                min_length=10, max_length=500, same_as="current_address"),
             _f("emergency_name", "text", "Emergency contact's name", max_length=120, width="half"),
             _f("emergency_relationship", "select", "Relationship to you", width="half",
                options=["Father", "Mother", "Brother", "Sister", "Spouse", "Guardian", "Other relative", "Friend"]),
             _f("emergency_phone", "phone", "Their mobile number", width="half"),
             _f("emergency_alternate", "phone", "Alternate number", allow_na=True, width="half"),
         ]},
        {"id": "internship", "title": "Your internship", "icon": "briefcase",
         "description": "We've filled in what we know. Please check it.",
         "fields": [
             _f("internship_role", "text", "Internship role / domain", default="Trainee", max_length=120, width="half"),
             _f("internship_duration", "text", "Internship duration", default="6 months", max_length=60, width="half"),
             _f("joining_date", "date", "Date of joining", default="2027-01-18", width="half"),
             _f("internship_end", "date", "Expected end date", default="2027-07-18", width="half"),
             _f("mandatory_for_course", "radio", "Is this internship a mandatory part of your course?", options=["Yes", "No"]),
         ]},
        {"id": "education", "title": "Education & college", "icon": "graduation",
         "description": "Your qualifications, starting with the latest.",
         "fields": [
             _f("education", "list", "Your qualifications", item_label="qualification", min_rows=3, max_rows=8,
                help="Add a row if you also have an earlier degree or a diploma.",
                default=[{"qualification": "Current or highest degree"}, {"qualification": "12th standard"},
                         {"qualification": "10th standard"}],
                fields=[
                    _f("qualification", "text", "Qualification", max_length=120, width="half"),
                    _f("institution", "text", "Institution / university / board", max_length=160, width="half"),
                    _f("course", "text", "Course and branch / stream", max_length=120, allow_na=True, width="half"),
                    _f("year", "number", "Year of passing", min=1980, max=2040, whole=True, width="quarter",
                       help="The expected year if you're still studying."),
                    _f("score", "text", "% / CGPA", max_length=20, width="quarter"),
                ]),
             _f("enrolment_number", "text", "Enrolment / roll number", prefill="roll_number", max_length=80, allow_na=True, width="half"),
             _f("current_semester", "text", "Current semester", max_length=40, allow_na=True, width="half"),
             _f("coordinator_name", "text", "Placement / faculty coordinator", max_length=120, allow_na=True, width="half"),
             _f("coordinator_phone", "phone", "Coordinator's contact number", allow_na=True, width="half"),
             _f("upcoming_exams", "textarea", "Upcoming examinations (with dates)", max_length=1000, allow_na=True,
                placeholder="For example: 7th semester finals, 10 to 24 May 2027"),
         ]},
        {"id": "skills", "title": "Skills & languages", "icon": "sparkles",
         "description": "Add as many as you like. Be honest: this helps us place you on the right work.",
         "fields": [
             _f("skills", "list", "Technical skills", item_label="skill", min_rows=1, max_rows=20,
                help="For example PHP, .NET, React, Python, UI/UX, Testing, AI or Prompt Engineering.",
                fields=[
                    _f("skill", "text", "Skill", max_length=80, width="half"),
                    _f("level", "radio", "How good are you at it?", options=LEVELS, width="half"),
                ]),
             _f("languages", "list", "Languages you know", item_label="language", min_rows=1, max_rows=10,
                default=[{"language": "English"}, {"language": "Hindi"}],
                fields=[
                    _f("language", "text", "Language", max_length=60, width="third"),
                    _f("written", "radio", "Written", options=FLUENCY, width="third"),
                    _f("spoken", "radio", "Spoken", options=FLUENCY, width="third"),
                ]),
         ]},
        {"id": "experience", "title": "Internships & projects", "icon": "rocket",
         "description": "Earlier internships, academic projects or anything you've built.",
         "fields": [
             _f("experience", "list", "Previous internships or projects", item_label="internship or project", min_rows=1, max_rows=10,
                allow_na=True, na_label="I don't have any yet",
                fields=[
                    _f("title", "text", "Organization / project title", max_length=160, width="half"),
                    _f("duration", "text", "Duration", max_length=60, width="half", placeholder="For example: 3 months"),
                    _f("work", "textarea", "Your role and the work you did", max_length=1500),
                    _f("technologies", "text", "Technologies used", max_length=300),
                ]),
         ]},
        {"id": "references", "title": "References", "icon": "users",
         "description": "Two people who know you: one from your college and one who can speak for your character.",
         "fields": [
             _f("references", "list", "Your references", item_label="reference", min_rows=2, max_rows=4,
                default=[{"type": "Academic"}, {"type": "Character"}],
                fields=[
                    _f("type", "radio", "Kind of reference", options=["Academic", "Character"]),
                    _f("name", "text", "Name", max_length=120, width="half"),
                    _f("designation", "text", "Designation", max_length=120, width="half"),
                    _f("organization", "text", "Organization", max_length=160, width="half"),
                    _f("phone", "phone", "Contact number", width="half"),
                    _f("email", "email", "Email"),
                ]),
         ]},
        {"id": "identity", "title": "Identity & bank documents", "icon": "id-card",
         "description": "Clear photos or scans, with every corner visible. Your files are encrypted as soon as they reach us.",
         "fields": [
             _f("doc_photo", "file", "Passport-size photograph", accept=["image"], max_mb=5, max_files=1, width="half"),
             _f("doc_aadhaar", "file", "Aadhaar card (front and back)", accept=["pdf", "image"], max_mb=5, max_files=2, width="half"),
             _f("doc_pan", "file", "PAN card", **ONE_DOCUMENT, allow_na=True, na_label="I don't have a PAN card yet", width="half"),
             _f("doc_college_id", "file", "College identity card", accept=["pdf", "image"], max_mb=5, max_files=2, width="half"),
             _f("doc_bank", "file", "Bank passbook copy or cancelled cheque", **ONE_DOCUMENT, help="Used for your stipend, where one applies."),
         ]},
        {"id": "certificates", "title": "Resume & certificates", "icon": "folder",
         "description": "Your latest resume and the certificates behind your education details.",
         "fields": [
             _f("doc_resume", "file", "Latest resume", accept=["pdf", "word"], max_mb=5, max_files=1),
             _f("doc_10th", "file", "10th marksheet / certificate", **ONE_DOCUMENT, width="half"),
             _f("doc_12th", "file", "12th marksheet / certificate or diploma", **ONE_DOCUMENT, width="half"),
             _f("doc_marksheets", "file", "Graduation marksheets", accept=["pdf", "image"], max_mb=5, max_files=10,
                help="Every semester you have so far, or your degree certificate if you've finished."),
             _f("doc_noc", "file", "NOC / permission letter from your college", **ONE_DOCUMENT, allow_na=True, width="half"),
             _f("doc_experience", "file", "Previous internship certificates", accept=["pdf", "image"], max_mb=5, max_files=5,
                allow_na=True, width="half"),
         ]},
        {"id": "declaration", "title": "Declaration & signature", "icon": "signature",
         "description": "Last step. Read this carefully, then sign with your name.",
         "fields": [
             _f("declaration", "consent", "I have read this and I agree",
                text="I certify that the information provided in this form is true and complete to the best of my knowledge.\n\n"
                     "I understand that false or misleading information in this form or in my interview may result in the termination "
                     "of my internship.\n\n"
                     "I understand that my internship is subject to the satisfactory completion of verification checks by the Company."),
             _f("signature", "signature", "Sign by typing your full name", max_length=120,
                help="Typing your name here counts as your signature. Today's date is added when you submit."),
         ]},
    ],
}


# ---------------------------------------------------------------- checking a form HR saves

class FormProblems(Exception):
    """The form can't be saved: each problem names its section and field."""

    def __init__(self, problems: list[dict]):
        super().__init__(problems[0]["message"] if problems else "Check the form")
        self.problems = problems


def _whole(value, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > 1e9:
        return default
    return max(low, min(high, int(value)))


def _iso(value) -> str:
    text = str(value or "").strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return ""
    return text if len(text) == 10 and 1900 <= parsed.year <= 2100 else ""


class _Cleaner:
    def __init__(self):
        self.problems: list[dict] = []
        self.ids: set[str] = set()
        self.count = 0

    def say(self, message: str, section: str = "", field: str = "", part: str = ""):
        self.problems.append({"section": section, "field": field, "part": part, "message": message})

    def options(self, raw, where) -> list[str]:
        options = []
        for item in raw if isinstance(raw, list) else []:
            text = tidy(item, 120)
            if text and text not in options:
                options.append(text)
        if len(options) > OPTIONS_MAX:
            self.say(f"Keep it to {OPTIONS_MAX} choices.", *where, "options")
        elif not options:
            self.say("Add at least one choice.", *where, "options")
        return options[:OPTIONS_MAX]

    def field(self, raw, section: str, parent: str = "", taken: set | None = None) -> dict | None:
        taken = self.ids if taken is None else taken
        if not isinstance(raw, dict):
            self.say("This field can't be read. Remove it and add it again.", section)
            return None
        fid = str(raw.get("id") or "")
        where = (section, parent or fid)
        kind = raw.get("type")
        if not ID.fullmatch(fid) or fid in taken:
            self.say("This field can't be read. Remove it and add it again.", *where)
            return None
        if kind not in (SUB_TYPES if parent else TYPES):
            self.say("Choose what kind of answer this is.", *where, "type")
            return None
        taken.add(fid)
        self.count += 1
        label = tidy(raw.get("label"), 200)
        named = f"“{label}”" if label else "this field"
        if not label:
            self.say("Give every field a label, so candidates know what to enter." if not parent else
                     "Give every column a label, so candidates know what to enter.", *where, "label")
        field = {"id": fid, "type": kind, "label": label, "help": tidy(raw.get("help"), 400),
                 "width": raw.get("width") if raw.get("width") in {"half", "third", "quarter"} else "full"}
        if raw.get("hidden") is True:
            field["hidden"] = True
        if kind == "note":
            field["text"] = tidy(raw.get("text"), 3000, lines=True)
            if not field["text"]:
                self.say("Write the text candidates should read.", *where, "text")
            return field
        field["required"] = raw.get("required", True) is not False
        if raw.get("allow_na") is True and kind not in {"consent", "signature"}:
            field["allow_na"] = True
            field["na_label"] = tidy(raw.get("na_label"), 80) or "Not applicable"
        if kind in {"text", "textarea", "email", "phone", "number", "date", "select", "signature"}:
            field["placeholder"] = tidy(raw.get("placeholder"), 160)
        if kind in {"text", "textarea", "signature"}:
            field["min_length"] = _whole(raw.get("min_length"), 0, TEXT_MAX, 0)
            field["max_length"] = _whole(raw.get("max_length"), 1, TEXT_MAX, 2000 if kind == "textarea" else 200)
            if field["min_length"] > field["max_length"]:
                self.say("The shortest answer can't be longer than the longest.", *where, "min_length")
        if kind == "text":
            field["format"] = raw.get("format") if raw.get("format") in FORMATS else ""
        if kind == "number":
            field["whole"] = raw.get("whole") is True
            for key in ("min", "max"):
                value = raw.get(key)
                ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) <= 1e12
                field[key] = value if ok else None
            if field["min"] is not None and field["max"] is not None and field["min"] > field["max"]:
                self.say("The smallest number can't be more than the largest.", *where, "min")
        if kind == "date":
            field["date_rule"] = raw.get("date_rule") if raw.get("date_rule") in DATE_RULES else "any"
        if kind in WITH_OPTIONS:
            field["options"] = self.options(raw.get("options"), where)
        if kind == "consent":
            field["text"] = tidy(raw.get("text"), 5000, lines=True)
            field["required"] = raw.get("required", True) is not False
        if kind == "file":
            accept = [k for k in FILE_KINDS if k in (raw.get("accept") or [])]
            if not accept:
                self.say("Choose at least one kind of file candidates can upload.", *where, "accept")
            field["accept"] = accept
            field["max_mb"] = _whole(raw.get("max_mb"), 1, FILE_MB_MAX, 5)
            field["max_files"] = _whole(raw.get("max_files"), 1, FILES_MAX, 1)
        if kind == "list":
            self.list(raw, field, section)
        elif kind not in {"file", "consent", "signature"}:
            if not parent:
                prefill = raw.get("prefill")
                field["prefill"] = prefill if prefill in PREFILL and kind in {"text", "textarea", "email", "phone"} else ""
                if field["prefill"] and raw.get("locked") is True:
                    field["locked"] = True
                if kind in SAME_AS_TYPES:
                    field["same_as"] = str(raw.get("same_as") or "")[:40]
                self.default(raw, field, where, named)
        return field

    def default(self, raw, field, where, named):
        """The answer candidates start with; it must be one the field itself accepts."""
        value = _coerce(field, raw.get("default"))
        if value in ("", [], None):
            field["default"] = [] if field["type"] == "checkboxes" else ""
            return
        problem = _value_problem(field, value)
        if problem:
            self.say(f"The default for {named} doesn't fit the field: {problem}", *where, "default")
        field["default"] = value

    def list(self, raw, field, section):
        where = (section, field["id"])
        field["item_label"] = tidy(raw.get("item_label"), 60) or "entry"
        field["max_rows"] = _whole(raw.get("max_rows"), 1, ROWS_MAX, 10)
        field["min_rows"] = _whole(raw.get("min_rows"), 1, ROWS_MAX, 1)
        if field["min_rows"] > field["max_rows"]:
            self.say("The fewest rows can't be more than the most.", *where, "min_rows")
        columns, taken = [], set()
        raw_columns = raw.get("fields") if isinstance(raw.get("fields"), list) else []
        if len(raw_columns) > SUBFIELDS_MAX:
            self.say(f"Keep it to {SUBFIELDS_MAX} questions in each row.", *where, "fields")
        for column in raw_columns[:SUBFIELDS_MAX]:
            cleaned = self.field(column, section, parent=field["id"], taken=taken)
            if cleaned:
                cleaned.pop("hidden", None)
                columns.append(cleaned)
        if not columns:
            self.say("Add at least one question to ask in each row.", *where, "fields")
        field["fields"] = columns
        rows = []
        for row in (raw.get("default") if isinstance(raw.get("default"), list) else [])[:field["max_rows"]]:
            if isinstance(row, dict):
                kept = {c["id"]: v for c in columns if (v := _coerce(c, row.get(c["id"]))) not in ("", [], None) and not is_na(v)}
                rows.append(kept)
        field["default"] = rows

    def form(self, raw) -> dict:
        raw = raw if isinstance(raw, dict) else {}
        form = {"title": tidy(raw.get("title"), 120), "intro": tidy(raw.get("intro"), 1000, lines=True),
                "privacy": tidy(raw.get("privacy"), 1000, lines=True), "sections": []}
        if not form["title"]:
            self.say("Give the form a title.", part="title")
        sections = raw.get("sections") if isinstance(raw.get("sections"), list) else []
        if len(sections) > SECTIONS_MAX:
            self.say(f"Keep the form to {SECTIONS_MAX} sections.")
        section_ids = set()
        for item in sections[:SECTIONS_MAX]:
            sid = str(item.get("id") or "") if isinstance(item, dict) else ""
            if not ID.fullmatch(sid) or sid in section_ids:
                self.say("A section can't be read. Remove it and add it again.")
                continue
            section_ids.add(sid)
            section = {"id": sid, "title": tidy(item.get("title"), 80), "description": tidy(item.get("description"), 400),
                       "icon": item.get("icon") if item.get("icon") in ICONS else "file", "fields": []}
            if item.get("hidden") is True:
                section["hidden"] = True
            if not section["title"]:
                self.say("Give every section a title.", sid, part="title")
            fields = item.get("fields") if isinstance(item.get("fields"), list) else []
            if len(fields) > FIELDS_MAX:
                self.say(f"Keep a section to {FIELDS_MAX} fields. Move some to a new section.", sid)
            section["fields"] = [f for raw_field in fields[:FIELDS_MAX] if (f := self.field(raw_field, sid))]
            if not section.get("hidden") and not any(not f.get("hidden") for f in section["fields"]):
                self.say(f"“{section['title'] or 'This section'}” has no fields to show. Add one, or hide the section.", sid)
            form["sections"].append(section)
        if self.count > FORM_FIELDS_MAX:
            self.say(f"Keep the form to {FORM_FIELDS_MAX} fields.")
        fields = {f["id"]: f for s in form["sections"] for f in s["fields"]}
        for section in form["sections"]:
            for field in section["fields"]:
                source = field.get("same_as")
                if source and (source == field["id"] or fields.get(source, {}).get("type") != field["type"]):
                    field["same_as"] = ""  # the field it copied was removed or changed kind
        if not any(f["type"] != "note" for _, f in visible_fields(form)):
            self.say("Add at least one field for candidates to fill in.")
        return form


def clean_form(raw) -> dict:
    """The form as saved; raises :class:`FormProblems` listing everything to fix."""
    cleaner = _Cleaner()
    form = cleaner.form(raw)
    if cleaner.problems:
        raise FormProblems(cleaner.problems)
    return form


def visible_fields(form: dict):
    """(section, field) for everything candidates see, in order."""
    for section in form.get("sections", []):
        if section.get("hidden"):
            continue
        for field in section["fields"]:
            if not field.get("hidden"):
                yield section, field


def visible_form(form: dict) -> dict:
    """The form as sent to candidates: hidden sections and fields left out."""
    shown = {k: v for k, v in form.items() if k != "sections"}
    shown["sections"] = []
    for section in form.get("sections", []):
        fields = [f for f in section["fields"] if not f.get("hidden")]
        if not section.get("hidden") and fields:
            shown["sections"].append({**section, "fields": fields})
    return shown


def find_field(form: dict, field_id: str) -> dict | None:
    return next((f for _, f in visible_fields(form) if f["id"] == field_id), None)


# ---------------------------------------------------------------- answers

def _coerce(field: dict, value):
    """The answer in its stored shape and within hard limits; "" / [] / False when empty. Never raises."""
    kind = field["type"]
    if is_na(value):
        return dict(NA) if field.get("allow_na") else empty(field)
    if kind == "checkboxes":
        chosen = value if isinstance(value, list) else []
        return [o for o in field["options"] if o in chosen]
    if kind == "consent":
        return value is True
    if kind == "list":
        rows = []
        for row in (value if isinstance(value, list) else [])[:field["max_rows"]]:
            row = row if isinstance(row, dict) else {}
            rows.append({c["id"]: _coerce(c, row.get(c["id"])) for c in field["fields"]})
        return rows
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    text = tidy(value, TEXT_MAX, lines=kind == "textarea")
    if kind in {"select", "radio"}:
        return text if text in field["options"] else ""
    if kind == "date":
        return _iso(text)
    if kind in {"email", "phone"}:
        return text[:254]
    if kind == "number":
        return text[:40]
    return text


def empty(field: dict):
    kind = field["type"]
    return [] if kind in {"checkboxes", "list"} else False if kind == "consent" else ""


def is_empty(value) -> bool:
    return value is None or value is False or value == "" or value == []


def _row_is_empty(row: dict) -> bool:
    return all(is_empty(v) for v in row.values())


def _number(value: str) -> float | None:
    if not re.fullmatch(r"[+-]?(\d+(\.\d+)?|\.\d+)", value):
        return None
    return float(value)


def _plain(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _value_problem(field: dict, value) -> str:
    """What's wrong with a filled-in answer, in plain words ("" when it's fine)."""
    kind = field["type"]
    if kind in {"text", "textarea", "signature"}:
        length = len(value)
        if length < field.get("min_length", 0):
            return f"This looks too short. Use at least {field['min_length']} characters."
        if length > field.get("max_length", TEXT_MAX):
            return f"This is too long. Use at most {field['max_length']} characters."
        if field.get("format"):
            pattern, message = FORMATS[field["format"]]
            if not pattern.fullmatch(value):
                return message
    elif kind == "email":
        return email_problem(value)
    elif kind == "phone":
        return phone_problem(value)
    elif kind == "number":
        number = _number(value)
        if number is None:
            return "Enter a number, using digits only."
        if field.get("whole") and not number.is_integer():
            return "Enter a whole number, without decimals."
        if field.get("min") is not None and number < field["min"]:
            return f"This must be {_plain(field['min'])} or more."
        if field.get("max") is not None and number > field["max"]:
            return f"This must be {_plain(field['max'])} or less."
    elif kind == "date":
        chosen = date.fromisoformat(value)
        if field.get("date_rule") == "past" and chosen >= today():
            return "Choose a date in the past."
        if field.get("date_rule") == "future" and chosen < today():
            return "Choose today or a later date."
    return ""


def required_message(field: dict) -> str:
    kind = field["type"]
    message = {"select": "Choose one.", "radio": "Choose one.", "checkboxes": "Choose at least one.", "date": "Choose a date.",
               "consent": "Please read this and tick the box to continue.", "signature": "Type your full name to sign.",
               "file": "Upload this document."}.get(kind, "This is required.")
    if field.get("allow_na"):
        message = message.rstrip(".") + f", or tick “{field.get('na_label') or 'Not applicable'}”."
    return message


def start_answers(form: dict, person: dict) -> dict:
    """What the form shows before the candidate has typed anything: HR's defaults and what we know."""
    answers = {}
    for _, field in visible_fields(form):
        kind = field["type"]
        if kind in {"note", "file", "consent", "signature"}:
            continue
        if kind == "list":
            rows = copy.deepcopy(field.get("default") or [])
            while len(rows) < field["min_rows"]:
                rows.append({})
            answers[field["id"]] = [{c["id"]: row.get(c["id"], empty(c)) for c in field["fields"]} for row in rows]
            continue
        known = str(person.get(field.get("prefill") or "", "") or "")
        value = _coerce(field, known) if known else field.get("default", "")
        answers[field["id"]] = value if not is_empty(value) else empty(field)
    return answers


def current_answers(form: dict, saved: dict, person: dict) -> dict:
    """Saved answers for today's form: fields HR added since start with their defaults, and a
    locked field always shows what's on record."""
    answers = start_answers(form, person)
    for _, field in visible_fields(form):
        fid = field["id"]
        if fid in saved and not (field.get("locked") and answers.get(fid)):
            answers[fid] = _coerce(field, saved[fid])
            if field["type"] == "list" and isinstance(answers[fid], list):
                while len(answers[fid]) < field["min_rows"]:
                    answers[fid].append({c["id"]: empty(c) for c in field["fields"]})
    return answers


def draft_answers(form: dict, raw, person: dict) -> dict:
    """What a browser sent while the candidate is still typing: known fields only, any state."""
    raw = raw if isinstance(raw, dict) else {}
    kept = {}
    locked = start_answers(form, person)
    for _, field in visible_fields(form):
        fid = field["id"]
        if field["type"] == "note" or fid not in raw:
            continue
        if field["type"] == "file":
            if is_na(raw[fid]) and field.get("allow_na"):
                kept[fid] = dict(NA)
            continue
        kept[fid] = locked[fid] if field.get("locked") and locked.get(fid) else _coerce(field, raw[fid])
    return kept


def check_answers(form: dict, answers: dict, files: dict[str, int]) -> tuple[dict, dict[str, str]]:
    """(what to store, {where: what to fix}). ``files`` counts the documents uploaded per field.

    Problems are keyed by field id, or ``list id.row.column`` inside a list. Rows left
    completely empty beyond the fewest allowed are dropped rather than complained about."""
    stored, problems = {}, {}
    for _, field in visible_fields(form):
        fid, kind = field["id"], field["type"]
        if kind == "note":
            continue
        value = answers.get(fid)
        if kind == "file":
            count = files.get(fid, 0)
            if count:
                if count > field["max_files"]:
                    problems[fid] = f"Keep it to {field['max_files']} {'file' if field['max_files'] == 1 else 'files'}. Remove the extra ones."
            elif is_na(value) and field.get("allow_na"):
                stored[fid] = dict(NA)
            elif field["required"]:
                problems[fid] = required_message(field)
            continue
        value = _coerce(field, value)
        if is_na(value):
            stored[fid] = value
            continue
        if kind == "list":
            stored[fid] = _check_rows(field, value, problems)
            continue
        stored[fid] = value
        if is_empty(value):
            if field["required"]:
                problems[fid] = required_message(field)
        elif problem := _value_problem(field, value):
            problems[fid] = problem
    return stored, problems


def _check_rows(field: dict, rows: list[dict], problems: dict) -> list[dict]:
    fid = field["id"]
    filled = [row for row in rows if not _row_is_empty(row)]
    if not filled and not field["required"]:
        return []
    kept = []
    for index, row in enumerate(rows):
        # An untouched row past the fewest needed is simply left out.
        if _row_is_empty(row) and len(filled) >= field["min_rows"]:
            continue
        kept.append(row)
        for column in field["fields"]:
            value = row[column["id"]]
            if is_na(value):
                continue
            if is_empty(value):
                if column["required"]:
                    problems[f"{fid}.{index}.{column['id']}"] = required_message(column)
            elif problem := _value_problem(column, value):
                problems[f"{fid}.{index}.{column['id']}"] = problem
    if len(rows) < field["min_rows"]:
        need = field["min_rows"]
        problems[fid] = f"Add at least {need} {field['item_label']}{'' if need == 1 else ' entries'}."
    return kept


def progress(form: dict, answers: dict, files: dict[str, int]) -> dict:
    """How much of the form is ready: required fields that pass every check."""
    _, problems = check_answers(form, answers, files)
    waiting = {key.split(".")[0] for key in problems}
    needed = [f["id"] for _, f in visible_fields(form) if f["type"] != "note" and (f["required"] or f["id"] in waiting)]
    return {"done": sum(fid not in waiting for fid in needed), "total": len(needed)}


# ---------------------------------------------------------------- reading answers back

def show_date(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return value
    return f"{parsed.day} {parsed:%b %Y}"


def show_value(field: dict, value) -> str:
    """One answer as text ("" when it was left empty)."""
    if is_na(value):
        return field.get("na_label") or "Not applicable"
    if is_empty(value):
        return ""
    if field["type"] == "checkboxes":
        return ", ".join(value)
    if field["type"] == "consent":
        return "Agreed"
    if field["type"] == "date":
        return show_date(value)
    return str(value)


def filled_sections(form: dict, answers: dict, files: dict[str, list[dict]]) -> list[dict]:
    """The form with its answers, for the administrator's page and the PDF."""
    sections = []
    for section in visible_form(form)["sections"]:
        items = []
        for field in section["fields"]:
            if field["type"] == "note":
                continue
            value = answers.get(field["id"])
            item = {"id": field["id"], "type": field["type"], "label": field["label"], "required": field["required"],
                    "na": is_na(value), "value": ""}
            if field["type"] == "file":
                item["files"] = files.get(field["id"], [])
                item["na"] = item["na"] and not item["files"]
                item["value"] = show_value(field, value) if item["na"] else ""
            elif field["type"] == "list" and not item["na"]:
                item["columns"] = [{"id": c["id"], "label": c["label"]} for c in field["fields"]]
                item["item_label"] = field["item_label"]
                item["rows"] = [{c["id"]: show_value(c, row.get(c["id"])) for c in field["fields"]}
                                for row in (value if isinstance(value, list) else []) if isinstance(row, dict) and not _row_is_empty(row)]
            else:
                item["value"] = show_value(field, value)
                if field["type"] == "consent":
                    item["text"] = field.get("text", "")
            items.append(item)
        sections.append({"id": section["id"], "title": section["title"], "icon": section["icon"], "items": items})
    return sections
