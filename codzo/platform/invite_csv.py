"""Reading an invitation list (CSV) exported from Excel, Google Sheets or a college portal.

The file needs four columns: Name, Roll No, Email and Course. Email is the key: an
invited student joins with the email address on the list.

What a real export throws at a parser, and what happens to it here:
- encoding: UTF-8 with or without a BOM, UTF-16 ("Unicode text"), and Excel's
  Windows (ANSI) encoding; an .xlsx/.xls/PDF uploaded by mistake gets a clear message;
- separators: comma, semicolon (European Excel), tab or pipe, detected from the header;
- header: spelled loosely ("Roll No.", "Email ID", "Student Name"), with title lines
  above it skipped; missing, unknown or doubled columns are named in the message;
- cells: stray spaces, non-breaking and zero-width spaces, "mailto:" and
  "Name <email>" forms; emails are lowercased, roll numbers uppercased;
- rows: blank rows ignored; an exact repeat of a student is skipped with a warning;
  one email with different details, a bad email, a missing name, a value that is too
  long, several emails in one cell, a line split by an unquoted comma, or a roll
  number Excel turned into "2.11E+11" is an error on that line.

Nothing here touches the database; :func:`parse_invite_csv` never raises for content.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field

MAX_ROWS = 2000
NAME_MAX, ROLL_MAX, COURSE_MAX = 120, 80, 120  # the join form's limits
FIELDS = ("name", "roll_number", "email", "course")
LABELS = {"name": "Name", "roll_number": "Roll No", "email": "Email", "course": "Course"}
# Header spellings seen in college exports, compared after lowercasing and dropping
# everything but letters and digits ("Roll No." -> "rollno", "E-mail ID" -> "emailid").
# The first set wins over the second, so a file with both "Course" and "Branch" uses
# "Course" (and ignores "Branch") instead of calling the column doubled.
HEADER_ALIASES = {
    "name": ({"name", "studentname", "fullname", "candidatename", "nameofstudent", "nameofthestudent", "studentfullname"},
             set()),
    "roll_number": ({"rollno", "rollnumber", "roll", "rollnum", "universityrollno", "universityrollnumber"},
                    {"regno", "registrationno", "registrationnumber", "enrollmentno", "enrolmentno", "enrollmentnumber",
                     "enrolmentnumber", "studentid", "admissionno", "admissionnumber"}),
    "email": ({"email", "emailid", "emailaddress", "mail", "mailid", "studentemail", "studentemailid"},
              {"collegeemail", "collegeemailid", "officialemail", "officialemailid", "emailidofstudent"}),
    "course": ({"course", "coursename"},
               {"program", "programme", "programname", "programmename", "branch", "stream", "degree", "class"}),
}
DELIMITERS = (",", ";", "\t", "|")
HEADER_SEARCH_LINES = 10
EXCEL_NUMBER = re.compile(r"^\d+(?:\.\d+)?E\+?\d+$", re.IGNORECASE)
ANGLE_ADDRESS = re.compile(r"<([^<>]+)>")
INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿"))


@dataclass
class InviteRow:
    line: int
    name: str
    email: str
    roll_number: str
    course: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicate_of: int | None = None  # an exact repeat of that line: skipped, not an error
    outcome: str = ""  # set when compared with the saved list: new, update, same or skipped

    @property
    def importable(self) -> bool:
        return not self.errors and self.duplicate_of is None

    def as_dict(self) -> dict:
        return {"line": self.line, "name": self.name, "email": self.email, "roll_number": self.roll_number,
                "course": self.course, "errors": self.errors, "warnings": self.warnings, "duplicate_of": self.duplicate_of,
                "outcome": self.outcome}


@dataclass
class InviteFile:
    rows: list[InviteRow] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # the file as a whole cannot be used
    notes: list[str] = field(default_factory=list)  # harmless facts worth showing
    columns: dict[str, str] = field(default_factory=dict)  # field -> header text as written

    @property
    def importable(self) -> list[InviteRow]:
        return [r for r in self.rows if r.importable]

    @property
    def invalid(self) -> list[InviteRow]:
        return [r for r in self.rows if r.errors]

    def summary(self) -> dict:
        return {"rows": [r.as_dict() for r in self.rows], "problems": self.problems, "notes": self.notes,
                "columns": self.columns, "ready": len(self.importable), "invalid": len(self.invalid),
                "duplicates": sum(r.duplicate_of is not None and not r.errors for r in self.rows)}


def normal_email(value: str) -> str:
    """The form an email is stored and compared in (the join form's input goes through this too)."""
    return clean_cell(value).lower()


def clean_cell(value: str | None) -> str:
    """Trim, drop invisible characters and control codes, and collapse runs of whitespace."""
    text = unicodedata.normalize("NFC", str(value or "")).translate(INVISIBLE)
    text = "".join(" " if unicodedata.category(c) in {"Zs", "Cc"} else c for c in text)
    return " ".join(text.split())


def header_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", clean_cell(value).lower())


def _decode(data: bytes, result: InviteFile) -> str | None:
    if data.startswith(b"PK\x03\x04") or data.startswith(b"\xd0\xcf\x11\xe0"):
        result.problems.append("This is an Excel workbook, not a CSV file. In Excel choose File > Save As > "
                               "\"CSV UTF-8 (Comma delimited)\", then upload that file.")
        return None
    if data.startswith(b"%PDF"):
        result.problems.append("This is a PDF. Export the student list from Excel or Google Sheets as CSV, then upload that file.")
        return None
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        result.notes.append("Read with the Windows (ANSI) encoding. If any names look wrong, save the file as "
                            "\"CSV UTF-8\" and upload it again.")
        try:
            return data.decode("cp1252")
        except UnicodeDecodeError:
            return data.decode("latin-1")


def _records(text: str, delimiter: str):
    """(first line number, cells) for each record; quoted values may span lines."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    start = 1
    for cells in reader:
        yield start, cells
        start = reader.line_num + 1


def _map_header(cells: list[str]) -> tuple[dict[str, int], dict[str, list[str]], list[str]]:
    """field -> column index, field -> every best-ranked header that named it (more than one
    means the column is doubled), and the headers that are ignored."""
    ranked: dict[str, list[tuple[int, int, str]]] = {}
    ignored = []
    for index, cell in enumerate(cells):
        key = header_key(cell)
        if not key:
            continue
        match = next(((f, rank) for f, tiers in HEADER_ALIASES.items() for rank, aliases in enumerate(tiers) if key in aliases), None)
        if match is None:
            ignored.append(clean_cell(cell))
        else:
            ranked.setdefault(match[0], []).append((match[1], index, clean_cell(cell)))
    mapping: dict[str, int] = {}
    named: dict[str, list[str]] = {}
    for f, columns in ranked.items():
        best = min(rank for rank, _, _ in columns)
        for rank, index, header in columns:
            if rank == best:
                named.setdefault(f, []).append(header)
                mapping.setdefault(f, index)
            else:
                ignored.append(header)
    return mapping, named, ignored


def _find_header(text: str):
    """The delimiter and header that recognise the most columns, within the first lines."""
    best = None
    for delimiter in DELIMITERS:
        try:
            seen = 0
            for line, cells in _records(text, delimiter):
                if not any(c.strip() for c in cells):
                    continue
                seen += 1
                mapping, named, unknown = _map_header(cells)
                if "email" in mapping and len(mapping) >= 2:
                    if best is None or len(mapping) > len(best[3]):
                        best = (delimiter, line, cells, mapping, named, unknown, seen - 1)
                    break
                if seen >= HEADER_SEARCH_LINES:
                    break
        except csv.Error:
            continue
    return best


def _first_line(text: str) -> str:
    line = next((x for x in text.splitlines() if x.strip()), "")
    return clean_cell(line)[:120]


def _extract_email(raw: str) -> tuple[str, str]:
    """(email, problem) from a cell: accepts "mailto:x", "Name <x>" and surrounding quotes."""
    value = clean_cell(raw).strip("'\"")
    angle = ANGLE_ADDRESS.search(value)
    if angle:
        value = angle.group(1).strip()
    if value.lower().startswith("mailto:"):
        value = value[7:].strip()
    if value.count("@") > 1 and re.search(r"[\s,;/]", value):
        return "", "Put one email address per student."
    return value.lower(), ""


def parse_invite_csv(data: bytes, *, max_rows: int = MAX_ROWS) -> InviteFile:
    from .router import email_problem  # the join form's own rules, so every listed email can sign in

    result = InviteFile()
    if not data.strip():
        result.problems.append("The file is empty.")
        return result
    text = _decode(data, result)
    if text is None:
        return result
    if "\x00" in text:
        result.problems.append("This file has unreadable characters. Save it as \"CSV UTF-8 (Comma delimited)\" and upload it again.")
        return result
    found = _find_header(text)
    if found is None:
        result.problems.append("Couldn't find the header row. The first row must name the columns: Name, Roll No, Email, Course. "
                               f"The file starts with: “{_first_line(text)}”")
        return result
    delimiter, header_line, header_cells, mapping, named, unknown, skipped_above = found
    doubled = {f: names for f, names in named.items() if len(names) > 1}
    for f, names in doubled.items():
        result.problems.append(f"Two columns look like the {LABELS[f]} column: " + " and ".join(f"“{n}”" for n in names)
                               + ". Keep one of them.")
    missing = [LABELS[f] for f in FIELDS if f not in mapping]
    if missing:
        result.problems.append(f"Missing column{'s' if len(missing) > 1 else ''}: {', '.join(missing)}. "
                               "The file needs the columns Name, Roll No, Email and Course.")
    result.columns = {f: clean_cell(header_cells[i]) for f, i in mapping.items()}
    if skipped_above:
        result.notes.append(f"Ignored {skipped_above} line{'s' if skipped_above > 1 else ''} above the header row.")
    if unknown:
        result.notes.append("Ignored column" + ("s" if len(unknown) > 1 else "") + ": " + ", ".join(unknown[:8])
                            + (" and more" if len(unknown) > 8 else "") + ".")
    if result.problems:
        return result

    header_width = len(header_cells)
    rows: list[InviteRow] = []
    try:
        for line, cells in _records(text, delimiter):
            if line <= header_line or not any(clean_cell(c) for c in cells):
                continue
            if len(rows) >= max_rows:
                result.problems.append(f"This file has more than {max_rows:,} students. Upload at most {max_rows:,} at a time.")
                return result
            values = {f: cells[i] if i < len(cells) else "" for f, i in mapping.items()}
            email, email_issue = _extract_email(values["email"])
            row = InviteRow(line=line, name=clean_cell(values["name"]), email=email,
                            roll_number=clean_cell(values["roll_number"]).upper(), course=clean_cell(values["course"]))
            if any(clean_cell(c) for c in cells[header_width:]):
                row.errors.append("This line has more values than there are columns. A name or course probably contains "
                                  "a comma: wrap that value in quotes, or remove the comma.")
            if not row.name:
                row.errors.append("Name is empty.")
            elif len(row.name) > NAME_MAX:
                row.errors.append(f"Name is longer than {NAME_MAX} characters.")
            if email_issue:
                row.errors.append(email_issue)
            elif not row.email:
                row.errors.append("Email is empty.")
            else:
                problem = email_problem(row.email)
                if problem:
                    row.errors.append(f"Email “{row.email}”: {problem}")
            if EXCEL_NUMBER.match(row.roll_number):
                row.errors.append(f"Roll No “{row.roll_number}” was changed by Excel into a number. Format the "
                                  "column as Text in Excel, retype the roll numbers, and export again.")
            elif len(row.roll_number) > ROLL_MAX:
                row.errors.append(f"Roll No is longer than {ROLL_MAX} characters.")
            if len(row.course) > COURSE_MAX:
                row.errors.append(f"Course is longer than {COURSE_MAX} characters.")
            rows.append(row)
    except csv.Error as exc:
        result.problems.append(f"Line {len(rows) + header_line + 1} couldn't be read ({exc}). Save the file as "
                               "\"CSV UTF-8 (Comma delimited)\" and upload it again.")
        return result
    if not rows:
        result.problems.append("No students found below the header row.")
        return result
    _mark_repeats(rows)
    result.rows = rows
    return result


def _same_student(a: InviteRow, b: InviteRow) -> bool:
    return (a.name.casefold(), a.roll_number, a.course.casefold()) == (b.name.casefold(), b.roll_number, b.course.casefold())


def _mark_repeats(rows: list[InviteRow]) -> None:
    by_email: dict[str, InviteRow] = {}
    by_roll: dict[str, InviteRow] = {}
    for row in rows:
        if row.email and not any(e.startswith(("Email", "Put one")) for e in row.errors):
            first = by_email.get(row.email)
            if first is None:
                by_email[row.email] = row
            elif _same_student(first, row):
                row.duplicate_of = first.line
                row.warnings.append(f"Same student as line {first.line}; this line is skipped.")
            else:
                row.errors.append(f"Line {first.line} has the same email with different details. Keep one of them.")
                message = f"Line {row.line} has the same email with different details. Keep one of them."
                if message not in first.errors:
                    first.errors.append(message)
        if row.roll_number and row.duplicate_of is None:
            other = by_roll.get(row.roll_number)
            if other is None:
                by_roll[row.roll_number] = row
            elif other.email != row.email:
                row.warnings.append(f"Roll No {row.roll_number} is also on line {other.line}, with another email.")
