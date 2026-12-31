"""The invigilation PDF (Reports & insights): every candidate's submitted code and written
approach, with contact details and marks, so a whole assessment can be reviewed together.

The router gathers what the PDF shows with :func:`collect` inside its database session, then
closes the session and lays the file out with :func:`build_pdf` (no database access while the
CPU works). Each API process builds one PDF at a time (:func:`one_at_a_time`).

Each problem shows its submitted answers: its latest code and latest written approach, the two
that are evaluated. Where a kind of answer was never submitted, the work the candidate saved
instead (the editor's saved code and the problem's last run, or a saved written approach) is
printed, marked "Not submitted · not marked"; it never changes any marks. Hidden test details are
never included, only how many tests passed.
"""
from __future__ import annotations

import hashlib
import io
import re
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, String
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, NextPageTemplate, PageBreak, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)
from sqlalchemy import select
from sqlalchemy.orm import load_only

from .database import Draft, Submission, now

# Plain compressed streams, not ASCII85 text: smaller files, made faster. (Only this module uses ReportLab.)
rl_config.useA85 = 0

FONT_DIR = Path(__file__).with_name("fonts")
SANS, SANS_BOLD, MONO, MONO_BOLD = "WalkwelSans", "WalkwelSans-Bold", "WalkwelMono", "WalkwelMono-Bold"

# The app's theme tokens (frontend/src/styles/tokens.css).
INDIGO, INDIGO_DARK, INDIGO_SOFT, INDIGO_LINE = "#4d48df", "#3f3ad0", "#f4f3ff", "#e6e5fe"
INK, INK_MUTED, INK_FAINT, INK_LINE, INK_SOFT = "#0d1333", "#5d668e", "#838bad", "#d6dbea", "#f5f6fb"
EMERALD, EMERALD_SOFT = "#0a7d5c", "#dcf5eb"
GOLD, GOLD_SOFT = "#8a6418", "#fbf3df"
ROSE, ROSE_SOFT = "#bd3459", "#fbe1e8"
SKY = "#1a5aa8"

CODE_LINES_MAX = 400       # source lines shown per answer
CODE_ROWS_MAX = 600        # printed rows (after wrapping) per answer
WRITTEN_CHARS_MAX = 15_000
SAME_CODE_MIN_TOKENS = 25
SAME_WRITTEN_MIN_CHARS = 200

LANGUAGE_LABELS = {"python": "Python", "cpp": "C++", "c": "C", "java": "Java"}
LEXERS = {"python": "python", "cpp": "cpp", "c": "c", "java": "java"}
STATUS_LABELS = {"ready": "Not started", "in_progress": "In progress", "completed": "Completed", "expired": "Expired",
                 "closed": "Closed", "auto_submitted": "Auto-submitted", "connection_lost": "Connection lost",
                 "terminated": "Ended by admin"}
VERDICT_LABELS = {"ACCEPTED": "Accepted", "WRONG_ANSWER": "Wrong answer", "TIME_LIMIT_EXCEEDED": "Time limit exceeded",
                  "MEMORY_LIMIT_EXCEEDED": "Memory limit exceeded", "OUTPUT_LIMIT_EXCEEDED": "Output limit exceeded",
                  "RUNTIME_ERROR": "Runtime error", "COMPILATION_ERROR": "Compilation error",
                  "INTERNAL_ERROR": "Evaluation failed", "SKIPPED": "Skipped"}
SORT_LABELS = {"score_desc": "highest score first", "score_asc": "lowest score first", "recent": "most recently started first"}
ANSWER_LABELS = {"code": "Code", "written": "Written", "mixed": "Code + written", "none": "Nothing"}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
SEPARATOR = "\x1f"
MARGIN = 16 * mm
FRAME_WIDTH = A4[0] - 2 * MARGIN


class PdfBusy(Exception):
    """This API process is already building a PDF."""


_building = threading.Semaphore(1)


@contextmanager
def one_at_a_time():
    """One PDF at a time per API process: a second request is refused rather than queued."""
    if not _building.acquire(blocking=False):
        raise PdfBusy()
    try:
        yield
    finally:
        _building.release()


# ---------------------------------------------------------------- text and numbers

def clean(text) -> str:
    """Text as printed: line breaks normalised, control characters (and lone surrogates) removed."""
    return CONTROL.sub("", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))


def esc(text) -> str:
    """Candidate text inside Paragraph markup: never interpreted as markup."""
    return escape(clean(text))


def number(value) -> str:
    """20 rather than 20.0; at most two decimals."""
    value = round(float(value or 0), 2)
    return str(int(value)) if value == int(value) else f"{value:.2f}".rstrip("0")


def out_of(value, maximum) -> str:
    return f"{number(value)} / {number(maximum)}"


def duration(seconds) -> str:
    """A time span to read at a glance: 8.4 s, 41 s, 5 min 20 s, 26 min, 1 h 04 min. "—" when unknown."""
    if seconds is None:
        return "—"
    seconds = max(0.0, float(seconds))
    if seconds < 9.95:
        return f"{seconds:.1f} s"
    whole = round(seconds)
    if whole < 60:
        return f"{whole} s"
    minutes, rest = divmod(whole, 60)
    if minutes < 10:  # seconds still matter for short spans
        return f"{minutes} min {rest} s" if rest else f"{minutes} min"
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def band(percent: float) -> tuple[str, str]:
    """(text, background) colours for a percentage: green 70 and above, amber 40-69, red below."""
    if percent >= 70:
        return EMERALD, EMERALD_SOFT
    if percent >= 40:
        return GOLD, GOLD_SOFT
    return ROSE, ROSE_SOFT


def when(timestamp) -> str:
    from .mail import format_time
    return format_time(timestamp) if timestamp else ""


def stamp(timestamp: float) -> str:
    """The file name's date and time (India time by default, as in emails)."""
    from .mail import _zone
    return datetime.fromtimestamp(timestamp, _zone()).strftime("%Y%m%d-%H%M")


def file_name(title: str, timestamp: float) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title or "").strip("-").lower()[:60] or "assessment"
    return f"walkwel-invigilation-{slug}-{stamp(timestamp)}.pdf"


# ---------------------------------------------------------------- same answers

@lru_cache(maxsize=8)
def _lexer(language: str):
    name = LEXERS.get(language)
    return get_lexer_by_name(name, stripnl=False, ensurenl=False) if name else None


def lex(code: str, language: str) -> list[tuple]:
    """The code's (token kind, text) pieces, tabs as four spaces; one piece of kind None without a lexer.
    Lexing is the slow part of the PDF, so each answer is lexed once (see mark_same_answers)."""
    text = clean(code).expandtabs(4)
    lexer = _lexer(language)
    return list(lexer.get_tokens(text)) if lexer else [(None, text)]


def code_tokens(code: str, language: str, pieces: list | None = None) -> list[str]:
    """The code's tokens without whitespace, comments and docstrings (so reformatting or new comments don't hide
    a match)."""
    tokens = []
    for kind, value in lex(code, language) if pieces is None else pieces:
        if kind is None:
            tokens += value.split()
        elif value.strip() and kind not in Comment and kind not in String.Doc:
            tokens.append(value)
    return tokens


@lru_cache(maxsize=64)
def _starter_tokens(starter: str, language: str) -> tuple:
    return tuple(code_tokens(starter, language))


def code_fingerprint(code: str, language: str, starter: str | None = None, pieces: list | None = None) -> str | None:
    """Equal for code that is the same apart from spaces and comments; None for short code and the starter code."""
    tokens = code_tokens(code, language, pieces)
    if len(tokens) < SAME_CODE_MIN_TOKENS:
        return None
    if starter and tuple(tokens) == _starter_tokens(starter, language):
        return None
    return hashlib.sha1(SEPARATOR.join([language, *tokens]).encode("utf-8", "replace")).hexdigest()


def written_fingerprint(text: str) -> str | None:
    """Equal for written approaches that are the same apart from spaces and capital letters."""
    squashed = re.sub(r"\s+", "", clean(text).casefold())
    return hashlib.sha1(squashed.encode("utf-8", "replace")).hexdigest() if len(squashed) >= SAME_WRITTEN_MIN_CHARS else None


def mark_same_answers(people: list[dict], problems: dict) -> list[dict]:
    """Note on each answer the other candidates who gave the same one; returns the groups. Each piece of
    code is lexed once here: its tokens give both the same-code check and the coloured lines it prints with."""
    groups: dict[tuple, list] = {}
    for person in people:
        for item in person["items"]:
            for kind in ("code", "written"):
                answer = item[kind]
                if not answer:
                    continue
                if kind == "code":
                    starter = problems[item["problem_id"]]["starter"].get(answer["language"])
                    pieces = lex(answer["text"], answer["language"])
                    answer["lines"] = highlighted_lines(answer["text"], answer["language"], pieces)
                    key = code_fingerprint(answer["text"], answer["language"], starter, pieces)
                else:
                    key = written_fingerprint(answer["text"])
                if key:
                    groups.setdefault((item["problem_id"], kind, key), []).append((person, answer))
    found = []
    for (problem_id, kind, _), members in groups.items():
        if len(members) < 2:
            continue
        for person, answer in members:
            answer["same_as"] = [(other["roll_number"], other["name"]) for other, _ in members if other is not person]
        found.append({"problem_id": problem_id, "kind": kind, "people": [(p["roll_number"], p["name"]) for p, _ in members]})
    found.sort(key=lambda g: (-len(g["people"]), g["problem_id"], g["kind"]))
    return found


# ---------------------------------------------------------------- what the PDF shows

ANSWER_FIELDS = (Submission.id, Submission.candidate_id, Submission.problem_id, Submission.kind, Submission.language,
                 Submission.code, Submission.status, Submission.result, Submission.created_at, Submission.completed_at,
                 Submission.mode)


def collect(db, assessment, shown: list[dict], everyone: list[dict], candidates: dict) -> dict:
    """Everything the PDF needs, as plain values (read inside the router's session).

    ``shown``: the reports in the PDF, filtered and sorted as on the page; ``everyone``: all the
    assessment's reports (for the rank and "showing N of M"); ``candidates``: Candidate rows by id."""
    from .aptitude import aptitude_config, snapshot_map, split_technical, time_summaries
    from .attempts import time_used
    from .router import bounded_score, coding_enabled, coding_entries, saved_work, solution_state

    coding = coding_enabled(assessment)
    aptitude = bool(aptitude_config(assessment).get("enabled"))
    snapshots = assessment.snapshots or {}
    problems: dict[str, dict] = {}
    plans, wanted, legacy = [], set(), set()
    for report in shown:
        candidate = candidates[report["id"]]
        entries = coding_entries(assessment, candidate) if coding else []
        plan = []
        for entry in entries:
            pid = entry["problem_id"]
            if pid not in problems:
                snapshot = snapshots.get(pid) or {}
                detail = snapshot.get("detail") or {}
                problems[pid] = {"id": pid, "title": snapshot.get("title") or detail.get("title") or pid,
                                 "starter": detail.get("starter_code") or {}, "order": len(problems)}
            mode = report["answer_modes"].get(pid) or {}
            if "code" in mode:  # the latest code and the latest written approach, as evaluated
                code_id = (mode.get("code") or {}).get("submission_id")
                written_id = (mode.get("written") or {}).get("submission_id")
                wanted.update(i for i in (code_id, written_id) if i)
            else:  # attempts from before response choices: the latest submitted code (as latest_solutions)
                code_id = written_id = None
                if mode:
                    legacy.add(candidate.id)
            plan.append((entry, pid, code_id, written_id, bool(mode) and "code" not in mode))
        plans.append(plan)

    rows: dict[str, Submission] = {}
    ids = sorted(wanted)
    for start in range(0, len(ids), 500):
        for row in db.scalars(select(Submission).where(Submission.id.in_(ids[start:start + 500])).options(load_only(*ANSWER_FIELDS))):
            rows[row.id] = row
    latest: dict[tuple, Submission] = {}
    legacy_ids = sorted(legacy)
    for start in range(0, len(legacy_ids), 500):
        query = (select(Submission).where(Submission.candidate_id.in_(legacy_ids[start:start + 500]), Submission.kind == "code",
                                          Submission.mode == "submit")
                 .order_by(Submission.created_at.desc(), Submission.id.desc()).options(load_only(*ANSWER_FIELDS)))
        for row in db.scalars(query):
            latest.setdefault((row.candidate_id, row.problem_id), row)
    # Work saved but never submitted (printed, never marked): the saved drafts and each problem's last run.
    drafts: dict[str, list] = {}
    last_runs: dict[tuple, Submission] = {}
    shown_ids = sorted(report["id"] for report in shown) if coding else []
    for start in range(0, len(shown_ids), 500):
        chunk = shown_ids[start:start + 500]
        for draft in db.scalars(select(Draft).where(Draft.candidate_id.in_(chunk))):
            drafts.setdefault(draft.candidate_id, []).append(draft)
        query = (select(Submission).where(Submission.candidate_id.in_(chunk), Submission.kind == "code", Submission.mode == "run")
                 .order_by(Submission.created_at.desc(), Submission.id.desc()).options(load_only(*ANSWER_FIELDS)))
        for row in db.scalars(query):
            last_runs.setdefault((row.candidate_id, row.problem_id), row)

    def answer(row, percent, points):
        if row is None:
            return None
        result = row.result or {}
        percent = bounded_score(percent) if row.status == "completed" else 0
        return {"kind": row.kind, "language": row.language, "text": row.code or "", "status": row.status,
                "state": solution_state(row), "verdict": result.get("verdict"), "passed": result.get("passed"),
                "total": result.get("total"), "percent": percent, "earned": round(points * percent / 100, 2),
                "submitted_at": row.created_at, "summary": (result.get("summary") or "") if row.kind == "written" else "",
                "reviewed": bool(result.get("manual_review")),
                "review_note": str((result.get("manual_review") or {}).get("reason") or "") if row.kind == "written" else "",
                "same_as": []}

    # Marks and times of each round: the same sources as the CSV downloads, read for everyone shown at once.
    timestamp = now()
    paper_times: dict[str, dict] = {}
    question_shots: dict[str, dict] = {}
    if aptitude:
        question_shots = snapshot_map(db, assessment.id)
        paper_times = time_summaries(db, [candidates[r["id"]] for r in shown], {assessment.id: assessment},
                                     {assessment.id: question_shots})

    def rounds_of(report, candidate, problems_assigned: int) -> dict:
        """Aptitude and coding round: marks, the time used and the average time per question or problem
        (None where a round isn't part of the assessment or its time wasn't recorded), then the overall figures."""
        split = split_technical(assessment, report["set_name"],
                                {"score": report["aptitude_score"], "sections": report["aptitude_sections"]}, question_shots)
        apt = None
        if split:
            recorded = paper_times.get(candidate.id) or {}
            paper = ((candidate.attempt_state or {}).get("paper") or {}).get("questions") or []
            parts = []
            if split["aptitude_max"] > 0 and split["technical_max"] > 0:  # both kinds of question: show each
                parts = [("General", split["aptitude"], split["aptitude_max"], recorded.get("aptitude_avg_seconds")),
                         ("Technical", split["technical"], split["technical_max"], recorded.get("technical_avg_seconds"))]
            apt = {"score": split["total"], "max": split["total_max"], "avg_seconds": recorded.get("round_avg_seconds"),
                   "seconds": time_used(candidate, assessment, "aptitude", timestamp), "count": len(paper), "parts": parts}
        cod = None
        if coding:
            seconds = time_used(candidate, assessment, "coding", timestamp)
            cod = {"score": report["coding_score"], "max": report["coding_max"], "seconds": seconds, "count": problems_assigned,
                   "avg_seconds": seconds / problems_assigned if seconds is not None and problems_assigned else None}
        # Overall: all the time used, over every question and problem of the rounds that were started.
        total, count = 0.0, 0
        for part in (apt, cod):
            if part and part["seconds"] is not None and part["count"]:
                total, count = total + part["seconds"], count + part["count"]
        overall = {"score": report["score"], "max": report["max_score"], "seconds": total if count else None, "count": count,
                   "avg_seconds": total / count if count else None}
        return {"aptitude": apt, "coding": cod, "overall": overall}

    # Rank by percentage among everyone in the assessment; candidates with equal marks share a rank.
    percentages = sorted((r["percentage"] for r in everyone), reverse=True)
    first_place = {}
    for index, value in enumerate(percentages, 1):
        first_place.setdefault(value, index)

    people = []
    for report, plan in zip(shown, plans):
        items = []
        for number_, (entry, pid, code_id, written_id, is_legacy) in enumerate(plan, 1):
            code_row = latest.get((report["id"], pid)) if is_legacy else rows.get(code_id) if code_id else None
            written_row = rows.get(written_id) if written_id else None
            points = entry["points"]
            any_answer = code_row is not None or written_row is not None
            best = bounded_score(report["problem_scores"].get(pid)) if any_answer else 0
            items.append({"number": number_, "problem_id": pid, "title": problems[pid]["title"], "points": points,
                          "percent": best, "earned": round(points * best / 100, 2),
                          "code": answer(code_row, report["code_problem_scores"].get(pid), points),
                          "written": answer(written_row, report["written_problem_scores"].get(pid), points),
                          "saved": saved_work(assessment, pid, drafts.get(report["id"], []), last_runs.get((report["id"], pid)),
                                              code_submitted=code_row is not None, written_submitted=written_row is not None)})
        status = report["status"]
        people.append({
            "key": f"c{len(people) + 1}", "name": report["name"] or "", "roll_number": report["roll_number"] or "",
            "email": report["email"] or "", "phone": report["phone"] or "", "set_name": report["set_name"] or "",
            "status": "Ready to resume" if status == "ready" and report.get("resuming") else STATUS_LABELS.get(status, status.replace("_", " ")),
            "started": status != "ready" or bool(report.get("resuming")),
            "score": report["score"], "max_score": report["max_score"], "percentage": report["percentage"],
            "coding_score": report["coding_score"], "coding_max": report["coding_max"],
            "answer_mode": report["answer_mode"], "provisional": bool(report["score_provisional"]),
            "rank": first_place.get(report["percentage"], len(everyone)), "rounds": rounds_of(report, candidates[report["id"]], len(plan)),
            "items": items})

    return {"title": assessment.title or "Assessment", "coding": coding, "allow_written": bool(assessment.allow_written),
            "problems": problems, "people": people, "everyone": len(everyone), "filters": []}


def describe_filters(*, sort, response_type, grading_state, min_score, max_score, search, status) -> list[str]:
    """The page's filters in force, in words, for the summary page."""
    parts = []
    if search.strip():
        parts.append(f"search “{search.strip()}”")
    if status and status != "all":
        parts.append("status: " + STATUS_LABELS.get(status, status.replace("_", " ")).lower())
    if response_type != "all":
        parts.append({"code": "answered with code", "written": "answered with a written approach",
                      "mixed": "answered with code and written", "none": "submitted nothing"}[response_type])
    if grading_state != "all":
        parts.append({"pending": "grading in progress", "complete": "grading complete",
                      "needs_attention": "grading needs attention"}[grading_state])
    if min_score is not None:
        parts.append(f"score at least {number(min_score)}")
    if max_score is not None:
        parts.append(f"score at most {number(max_score)}")
    parts.append("sorted by " + SORT_LABELS.get(sort, sort))
    return parts


# ---------------------------------------------------------------- fonts and styles

_fonts_lock = threading.Lock()
_fonts_ready = False


def register_fonts():
    """DejaVu Sans and Sans Mono (bundled): names and approaches with →, ≤ or ≥ print correctly."""
    global _fonts_ready
    with _fonts_lock:
        if _fonts_ready:
            return
        for name, file in ((SANS, "DejaVuSans.ttf"), (SANS_BOLD, "DejaVuSans-Bold.ttf"), (MONO, "DejaVuSansMono.ttf"),
                           (MONO_BOLD, "DejaVuSansMono-Bold.ttf")):
            pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / file)))
        pdfmetrics.registerFontFamily(SANS, normal=SANS, bold=SANS_BOLD, italic=SANS, boldItalic=SANS_BOLD)
        pdfmetrics.registerFontFamily(MONO, normal=MONO, bold=MONO_BOLD, italic=MONO, boldItalic=MONO_BOLD)
        _fonts_ready = True


def style(name, **kwargs) -> ParagraphStyle:
    base = {"fontName": SANS, "fontSize": 9, "leading": 12.5, "textColor": colors.HexColor(INK)}
    return ParagraphStyle(name, **{**base, **kwargs})


def styles() -> dict:
    return {
        "body": style("body"),
        "muted": style("muted", fontSize=8.5, leading=11.5, textColor=colors.HexColor(INK_MUTED)),
        "small": style("small", fontSize=7.8, leading=10.5, textColor=colors.HexColor(INK_MUTED)),
        "h2": style("h2", fontName=SANS_BOLD, fontSize=12.5, leading=16, textColor=colors.HexColor(INK), spaceBefore=10, spaceAfter=5),
        "name": style("name", fontName=SANS_BOLD, fontSize=17, leading=21, textColor=colors.HexColor(INK)),
        "eyebrow": style("eyebrow", fontName=SANS_BOLD, fontSize=7, leading=9, textColor=colors.HexColor(INK_MUTED)),
        "big": style("big", fontName=SANS_BOLD, fontSize=20, leading=24),
        "round_marks": style("round_marks", fontName=SANS_BOLD, fontSize=14.5, leading=18, spaceAfter=2),
        "problem": style("problem", fontName=SANS_BOLD, fontSize=11.5, leading=15, textColor=colors.HexColor(INDIGO_DARK)),
        "problem_marks": style("problem_marks", fontSize=9, leading=12, alignment=2, textColor=colors.HexColor(INK_MUTED)),
        "meta": style("meta", fontSize=8.3, leading=11.5, textColor=colors.HexColor(INK_MUTED), spaceBefore=6, spaceAfter=3),
        "written": style("written", fontSize=8.8, leading=12.6, backColor=colors.HexColor(INK_SOFT), borderPadding=(6, 7, 6, 7),
                         leftIndent=7, rightIndent=7, spaceBefore=4, spaceAfter=8),
        "flag": style("flag", fontSize=8.2, leading=11, textColor=colors.HexColor(ROSE), backColor=colors.HexColor(ROSE_SOFT),
                      borderPadding=(4, 6, 4, 6), leftIndent=6, rightIndent=6, spaceBefore=4, spaceAfter=6),
        "note": style("note", fontSize=8.5, leading=12, textColor=colors.HexColor(INK_MUTED), backColor=colors.HexColor(INK_SOFT),
                      borderPadding=(5, 7, 5, 7), leftIndent=7, rightIndent=7, spaceBefore=6, spaceAfter=6),
        "cell": style("cell", fontSize=8, leading=10.5),
        "cell_bold": style("cell_bold", fontName=SANS_BOLD, fontSize=8, leading=10.5),
        "cell_head": style("cell_head", fontName=SANS_BOLD, fontSize=7.6, leading=10, textColor=colors.white),
        "bullet": style("bullet", fontSize=8.8, leading=12.5, leftIndent=12, bulletIndent=0, spaceAfter=3),
    }


# ---------------------------------------------------------------- flowables

class Anchor(Flowable):
    """A bookmark target and outline entry; records the page it lands on."""

    def __init__(self, key: str, title: str, level: int, pages: dict, parent: tuple | None = None):
        super().__init__()
        self.key, self.title, self.level, self.pages, self.parent = key, title, level, pages, parent

    def wrap(self, *_):
        return 0, 0

    def draw(self):
        canvas = self.canv
        if self.parent:  # the "Candidates" heading of the outline, placed with its first candidate
            canvas.bookmarkPage(self.parent[0])
            canvas.addOutlineEntry(self.parent[1], self.parent[0], level=0)
        canvas.bookmarkPage(self.key)
        canvas.addOutlineEntry(clean(self.title)[:120] or "Candidate", self.key, level=self.level)
        self.pages[self.key] = canvas.getPageNumber()


class Tiles(Flowable):
    """Rounded figure tiles, four to a row."""

    def __init__(self, tiles: list[tuple[str, str, str]], per_row=4, height=17 * mm):
        super().__init__()
        self.tiles, self.per_row, self.tile_height = tiles, per_row, height

    def wrap(self, width, _):
        self.width = width
        rows = -(-len(self.tiles) // self.per_row)
        self.height = rows * self.tile_height + (rows - 1) * 3 * mm
        return width, self.height

    @staticmethod
    def _fit(text, font, size, room, smallest):
        """The largest size, down to ``smallest``, at which ``text`` fits ``room``."""
        while size > smallest and pdfmetrics.stringWidth(text, font, size) > room:
            size -= 0.25
        return size

    def draw(self):
        canvas, gap = self.canv, 3 * mm
        tile_width = (self.width - gap * (self.per_row - 1)) / self.per_row
        room = tile_width - 18
        for index, (value, label, colour) in enumerate(self.tiles):
            row, column = divmod(index, self.per_row)
            x = column * (tile_width + gap)
            y = self.height - (row + 1) * self.tile_height - row * gap
            canvas.setFillColor(colors.HexColor(INDIGO_SOFT))
            canvas.setStrokeColor(colors.HexColor(INDIGO_LINE))
            canvas.roundRect(x, y, tile_width, self.tile_height, 6, stroke=1, fill=1)
            canvas.setFillColor(colors.HexColor(colour))
            canvas.setFont(SANS_BOLD, self._fit(value, SANS_BOLD, 15, room, 9))
            canvas.drawString(x + 9, y + self.tile_height - 22, value)
            canvas.setFillColor(colors.HexColor(INK_MUTED))
            canvas.setFont(SANS, self._fit(label, SANS, 7.6, room, 6))
            canvas.drawString(x + 9, y + 9, label)


class Bars(Flowable):
    """Overall marks in five bands, as horizontal bars."""

    def __init__(self, counts: list[int]):
        super().__init__()
        self.counts = counts

    def wrap(self, width, _):
        self.width, self.height = width, len(self.counts) * 6.2 * mm
        return width, self.height

    def draw(self):
        canvas = self.canv
        total = sum(self.counts) or 1
        widest = max(self.counts) or 1
        label_width, count_width = 22 * mm, 30 * mm
        room = self.width - label_width - count_width
        for index, count in enumerate(reversed(self.counts)):  # the top band first
            low = (len(self.counts) - 1 - index) * 20
            y = self.height - (index + 1) * 6.2 * mm + 1.5 * mm
            canvas.setFillColor(colors.HexColor(INK_MUTED))
            canvas.setFont(SANS, 8)
            canvas.drawString(0, y + 1.2 * mm, f"{low}–{low + 20} %")
            canvas.setFillColor(colors.HexColor(INK_SOFT))
            canvas.roundRect(label_width, y, room, 4 * mm, 2, stroke=0, fill=1)
            if count:
                canvas.setFillColor(colors.HexColor(band(low + 10)[0]))
                canvas.roundRect(label_width, y, max(3, room * count / widest), 4 * mm, 2, stroke=0, fill=1)
            canvas.setFillColor(colors.HexColor(INK))
            canvas.setFont(SANS_BOLD, 8)
            canvas.drawString(label_width + room + 3 * mm, y + 1.2 * mm, f"{count}")
            canvas.setFont(SANS, 7.5)
            canvas.setFillColor(colors.HexColor(INK_FAINT))
            canvas.drawString(label_width + room + 11 * mm, y + 1.2 * mm, f"{round(count * 100 / total)} %")


@lru_cache(maxsize=512)
def _token_style(kind) -> tuple[str, bool]:
    """Colours for keywords, strings, numbers, names that are defined or built in, and comments; the rest
    (operators, punctuation, names) in ink, so a line changes colour only a few times."""
    if kind is None:
        return INK, False
    if kind in Comment:
        return INK_FAINT, False
    if kind in Keyword:
        return INDIGO_DARK, True
    if kind in String:
        return EMERALD, False
    if kind in Number:
        return "#b45309", False
    if kind in Name.Function or kind in Name.Class or kind in Name.Builtin:
        return SKY, False
    return INK, False


def highlighted_lines(code: str, language: str, pieces: list | None = None) -> list[list[tuple[str, str, bool]]]:
    """The code as lines of (text, colour, bold) pieces; tabs become four spaces. Neighbouring pieces of
    the same style are joined, and spaces join the piece before them (they look the same in any colour,
    and both mono fonts have the same widths), so a line is drawn with few calls."""
    lines: list[list] = [[]]
    for kind, value in lex(code, language) if pieces is None else pieces:
        colour, bold = _token_style(kind)
        for index, part in enumerate(value.split("\n")):
            if index:
                lines.append([])
            if not part:
                continue
            line = lines[-1]
            if line and (part.isspace() or line[-1][1:] == (colour, bold)):
                line[-1] = (line[-1][0] + part, *line[-1][1:])
            elif line and line[-1][0].isspace():
                line[-1] = (line[-1][0] + part, colour, bold)
            else:
                line.append((part, colour, bold))
    if lines and not lines[-1] and len(lines) > 1:
        lines.pop()  # the final newline
    return lines


_COLOURS: dict[str, colors.Color] = {}


def _colour(value: str) -> colors.Color:
    if value not in _COLOURS:
        _COLOURS[value] = colors.HexColor(value)
    return _COLOURS[value]


class CodeBlock(Flowable):
    """Code with line numbers and colours; long lines wrap, and a long block continues on the next page."""

    SIZE, LEADING, PAD = 7.6, 9.7, 6

    def __init__(self, lines=None, *, rows=None, digits=1, note="", continued=False):
        super().__init__()
        self.lines, self.rows, self.digits, self.note, self.continued = lines, rows, digits, note, continued
        self._width = None

    @classmethod
    def of(cls, code: str, language: str, lines: list | None = None) -> "CodeBlock":
        lines = highlighted_lines(code, language) if lines is None else lines
        note = ""
        if len(lines) > CODE_LINES_MAX:
            note = f"… {len(lines) - CODE_LINES_MAX} more lines not shown: open this candidate in Reports & insights."
            lines = lines[:CODE_LINES_MAX]
        if not any(lines):
            lines = [[("(empty)", INK_FAINT, False)]]
        return cls(lines, digits=len(str(len(lines))), note=note)

    def _gutter(self):
        return pdfmetrics.stringWidth("0" * max(2, self.digits), MONO, self.SIZE) + 10

    def _layout(self, width):
        """Printed rows: (line number or None, pieces) for this width."""
        if self.rows is not None and (self._width == width or self.lines is None):
            return
        per_row = max(20, int((width - 2 * self.PAD - self._gutter()) / pdfmetrics.stringWidth("M", MONO, self.SIZE)))
        rows = []
        for number_, line in enumerate(self.lines, 1):
            current, used, first = [], 0, True
            for text, colour, bold in line:
                while text:
                    room = per_row - used
                    if room <= 0:
                        rows.append((number_ if first else None, current))
                        current, used, first = [], 0, False
                        continue
                    chunk, text = text[:room], text[room:]
                    current.append((chunk, colour, bold))
                    used += len(chunk)
            rows.append((number_ if first else None, current))
        if len(rows) > CODE_ROWS_MAX:
            hidden = len(rows) - CODE_ROWS_MAX
            rows = rows[:CODE_ROWS_MAX]
            self.note = self.note or f"… {hidden} more printed lines not shown: open this candidate in Reports & insights."
        self.rows, self._width = rows, width

    def _note_height(self):
        return 12 if self.note else 0

    def wrap(self, width, _):
        self._layout(width)
        self.width = width
        self.height = len(self.rows) * self.LEADING + 2 * self.PAD + self._note_height()
        return width, self.height

    def split(self, width, height):
        self._layout(width)
        fits = min(int((height - 2 * self.PAD) / self.LEADING), len(self.rows) - 1)  # the last row goes on with the note
        if fits < 3:
            return []
        head = CodeBlock(rows=self.rows[:fits], digits=self.digits, continued=self.continued)
        tail = CodeBlock(rows=self.rows[fits:], digits=self.digits, note=self.note, continued=True)
        head._width = tail._width = width
        return [head, tail]

    def draw(self):
        canvas = self.canv
        gutter = self._gutter()
        canvas.saveState()
        canvas.setFillColor(_colour("#fafaff"))
        canvas.setStrokeColor(_colour(INDIGO_LINE))
        canvas.roundRect(0, 0, self.width, self.height, 5, stroke=1, fill=1)
        canvas.setFillColor(_colour(INDIGO_SOFT))
        canvas.rect(0.5, 0.5, gutter, self.height - 1, stroke=0, fill=1)
        # One text object for the whole block; the font and colour change only when they differ.
        text = canvas.beginText(0, 0)
        font = colour_now = None
        number_size = self.SIZE - 0.6
        y = self.height - self.PAD - self.SIZE
        for number_, pieces in self.rows:
            label = str(number_) if number_ else "↪"
            if font != (MONO, number_size):
                font = (MONO, number_size)
                text.setFont(*font)
            if colour_now != INK_FAINT:
                colour_now = INK_FAINT
                text.setFillColor(_colour(INK_FAINT))
            text.setTextOrigin(gutter - 4 - pdfmetrics.stringWidth(label, MONO, number_size), y)
            text.textOut(label)
            text.setTextOrigin(gutter + self.PAD, y)
            for chunk, colour, bold in pieces:
                wanted = (MONO_BOLD if bold else MONO, self.SIZE)
                if font != wanted:
                    font = wanted
                    text.setFont(*font)
                if colour_now != colour and not chunk.isspace():
                    colour_now = colour
                    text.setFillColor(_colour(colour))
                text.textOut(chunk)
            y -= self.LEADING
        canvas.drawText(text)
        if self.note:
            canvas.setFont(SANS, 7.4)
            canvas.setFillColor(colors.HexColor(GOLD))
            canvas.drawString(gutter + self.PAD, self.PAD, self.note)
        canvas.restoreState()


# ---------------------------------------------------------------- pages

def _cover_page(meta):
    def draw(canvas, doc):
        width, height = A4
        canvas.showOutline()  # open with the bookmarks (one per candidate) in the sidebar
        canvas.saveState()
        canvas.setFillColor(colors.HexColor(INDIGO))
        canvas.rect(0, height - 54 * mm, width, 54 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor(INDIGO_DARK))
        canvas.rect(0, height - 54 * mm, width, 2.2 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor("#c9c7ff"))
        canvas.setFont(SANS_BOLD, 7.5)
        canvas.drawString(16 * mm, height - 15 * mm, "WALKWEL ASSESS  ·  INVIGILATION SHEET")
        canvas.setFillColor(colors.white)
        canvas.setFont(SANS_BOLD, 21)
        lines = simpleSplit(clean(meta["title"]), SANS_BOLD, 21, width - 32 * mm)
        if len(lines) > 2:
            lines = lines[:2]
            lines[1] = lines[1][:-1].rstrip() + "…"
        y = height - 27 * mm
        for line in lines:
            canvas.drawString(16 * mm, y, line)
            y -= 25
        canvas.setFillColor(colors.HexColor(INDIGO_LINE))
        canvas.setFont(SANS, 9.5)
        canvas.drawString(16 * mm, height - 48 * mm, "Every candidate's code and written approach, with contact details and marks")
        canvas.restoreState()
        _footer(canvas, meta)
    return draw


def _running_header(meta):
    def draw(canvas, doc):
        width, height = A4
        canvas.saveState()
        canvas.setFont(SANS, 7.6)
        canvas.setFillColor(colors.HexColor(INK_MUTED))
        title = clean(meta["title"])
        if pdfmetrics.stringWidth(title, SANS, 7.6) > 120 * mm:
            while title and pdfmetrics.stringWidth(title + "…", SANS, 7.6) > 120 * mm:
                title = title[:-1]
            title += "…"
        canvas.drawString(16 * mm, height - 11 * mm, f"{title}  ·  Invigilation sheet")
        canvas.setFont(SANS_BOLD, 7.6)
        canvas.setFillColor(colors.HexColor(INDIGO))
        canvas.drawRightString(width - 16 * mm, height - 11 * mm, "Walkwel Assess")
        canvas.setStrokeColor(colors.HexColor(INDIGO_LINE))
        canvas.setLineWidth(0.7)
        canvas.line(16 * mm, height - 13 * mm, width - 16 * mm, height - 13 * mm)
        canvas.restoreState()
        _footer(canvas, meta)
    return draw


FOOTER_FONT = (SANS_BOLD, 7.4)


def _footer(canvas, meta):
    """ "Page X of Y" on the left (Y is a form filled in when the file is saved) and a privacy note on the right."""
    width, _ = A4
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor(INK_LINE))
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN, 12 * mm, width - MARGIN, 12 * mm)
    canvas.setFont(SANS, 7)
    canvas.setFillColor(colors.HexColor(INK_FAINT))
    canvas.drawRightString(width - MARGIN, 8 * mm, f"Generated {meta['generated']}  ·  Contains personal data: handle securely")
    canvas.setFont(*FOOTER_FONT)
    canvas.setFillColor(colors.HexColor(INK_MUTED))
    page = canvas.getPageNumber()
    meta["last_page"] = max(meta["last_page"], page)
    label = f"Page {page} of "
    canvas.drawString(MARGIN, 8 * mm, label)
    canvas.translate(MARGIN + pdfmetrics.stringWidth(label, *FOOTER_FONT), 8 * mm)
    canvas.doForm("total")
    canvas.restoreState()


class PageRef(Flowable):
    """The page a candidate starts on, in the index: a form filled in when the file is saved."""

    FONT = (SANS, 8)

    def __init__(self, key: str):
        super().__init__()
        self.form = f"page_{key}"

    def wrap(self, width, _):
        self.width, self.height = width, 9.6
        return self.width, self.height

    def draw(self):
        self.canv.saveState()
        self.canv.translate(0, 2.2)
        self.canv.doForm(self.form)
        self.canv.restoreState()


class SheetCanvas(Canvas):
    """Draws the numbers only known once everything is placed ("of 412" in the footer, each candidate's
    page in the index) as PDF forms defined when the file is saved, so the file is laid out just once."""

    def __init__(self, *args, meta: dict, **kwargs):
        super().__init__(*args, **kwargs)
        self.meta = meta

    def _number(self, name: str, text: str, font: tuple, colour: str):
        self.beginForm(name, lowerx=-1, lowery=-4, upperx=60, uppery=12)
        self.setFont(*font)
        self.setFillColor(colors.HexColor(colour))
        self.drawString(0, 0, text)
        self.endForm()

    def save(self):
        self._number("total", str(self.meta["last_page"]), FOOTER_FONT, INK_MUTED)
        for key in self.meta["refs"]:
            page = self.meta["found"].get(key)
            self._number(f"page_{key}", str(page) if page else "—", PageRef.FONT, INK)
        super().save()


def _table_style(header=True, zebra=True, rows=0):
    commands = [("FONT", (0, 0), (-1, -1), SANS, 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor(INK_LINE))]
    if header:
        commands += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(INDIGO)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                     ("FONT", (0, 0), (-1, 0), SANS_BOLD, 7.6)]
    if zebra:
        commands += [("BACKGROUND", (0, row), (-1, row), colors.HexColor(INK_SOFT)) for row in range(2, rows, 2)]
    return TableStyle(commands)


# ---------------------------------------------------------------- the story

def summary_story(data, s) -> list:
    people, coding = data["people"], data["coding"]
    count = len(people)
    story = [Anchor("summary", "Summary", 0, {}),
             Paragraph(f"Generated <b>{esc(data['generated'])}</b>  ·  Showing <b>{count}</b> of <b>{data['everyone']}</b> "
                       f"candidate{'s' if data['everyone'] != 1 else ''}", s["muted"])]
    if data["filters"]:
        story.append(Paragraph("Filters: " + esc("; ".join(data["filters"])), s["small"]))
    story.append(Spacer(1, 5 * mm))
    if not count:
        story.append(Paragraph("No candidates match these filters. Clear the filters on Reports &amp; insights to include everyone.", s["note"]))
        return story

    def average(values, maxima):
        mean = sum(values) / len(values)
        same = set(maxima)
        return out_of(mean, same.pop()) if len(same) == 1 else f"{number(mean)} marks"

    modes = Counter(p["answer_mode"] for p in people)
    overall = average([p["score"] for p in people], [p["max_score"] for p in people])
    best = max(people, key=lambda p: p["percentage"])["percentage"]
    if coding:
        tiles = [(str(count), "Candidates", INDIGO_DARK),
                 (str(modes["code"] + modes["mixed"]), "Answered with code", INDIGO_DARK),
                 (str(modes["written"] + modes["mixed"]), "Gave a written approach", INDIGO_DARK),
                 (str(modes["mixed"]), "Gave both", INDIGO_DARK),
                 (str(modes["none"]), "Submitted nothing", ROSE if modes["none"] else INDIGO_DARK),
                 (average([p["coding_score"] for p in people], [p["coding_max"] for p in people]), "Average coding marks", INDIGO_DARK),
                 (overall, "Average overall marks", INDIGO_DARK), (f"{number(best)} %", "Highest overall", EMERALD)]
    else:
        tiles = [(str(count), "Candidates", INDIGO_DARK), (overall, "Average overall marks", INDIGO_DARK),
                 (f"{number(best)} %", "Highest overall", EMERALD),
                 (f"{number(min(p['percentage'] for p in people))} %", "Lowest overall", ROSE)]
    story += [Tiles(tiles), Spacer(1, 3 * mm), Paragraph("Overall marks", s["h2"])]
    bands = [0] * 5
    for person in people:
        bands[min(4, int(max(0.0, person["percentage"]) // 20))] += 1
    story.append(Bars(bands))

    if coding and data["problems"]:
        story.append(Paragraph("Problems", s["h2"]))
        header = ["Problem", "Marks", "Code", "Written", "Fully solved", "Average marks"]
        rows = [header]
        for problem in sorted(data["problems"].values(), key=lambda p: p["order"]):
            items = [item for person in people for item in person["items"] if item["problem_id"] == problem["id"]]
            if not items:
                continue
            points = Counter(item["points"] for item in items).most_common(1)[0][0]
            rows.append([Paragraph(esc(problem["title"]), s["cell_bold"]), number(points),
                         str(sum(bool(i["code"]) for i in items)), str(sum(bool(i["written"]) for i in items)),
                         f"{sum(i['percent'] >= 100 for i in items)} of {len(items)}",
                         out_of(sum(i["earned"] for i in items) / len(items), points)])
        fixed = [16 * mm, 16 * mm, 18 * mm, 26 * mm, 28 * mm]
        table = Table(rows, colWidths=[FRAME_WIDTH - sum(fixed), *fixed], repeatRows=1)
        table.setStyle(_table_style(rows=len(rows)))
        story.append(table)

    story.append(Paragraph("Worth a closer look", s["h2"]))
    notes = []
    for kind, label in (("code", "code"), ("written", "written approach")):
        groups = [g for g in data["same"] if g["kind"] == kind]
        if groups:
            people_in = sum(len(g["people"]) for g in groups)
            notes.append(f"<font color='{ROSE}'><b>⚑ {len(groups)} group{'s' if len(groups) > 1 else ''} with the same {label}</b></font> "
                         f"({people_in} candidates; spaces{' and comments' if kind == 'code' else ' and capitals'} ignored). "
                         "Each is marked on the candidate's page.")
            for group in groups[:6]:
                title = data["problems"][group["problem_id"]]["title"]
                names = ", ".join(f"{esc(roll)} {esc(name)}" for roll, name in group["people"][:8])
                more = f" and {len(group['people']) - 8} more" if len(group["people"]) > 8 else ""
                notes.append(f"<font color='{INK_MUTED}'>{esc(title)}:</font> {names}{more}")
            if len(groups) > 6:
                notes.append(f"<font color='{INK_MUTED}'>… and {len(groups) - 6} more groups.</font>")
    nothing = [p for p in people if p["answer_mode"] == "none" and coding]
    if nothing:
        started = sum(p["started"] for p in nothing)
        notes.append(f"<b>{len(nothing)}</b> submitted no answer"
                     + (f" ({len(nothing) - started} never started)" if len(nothing) - started else "") + ".")
    provisional = sum(p["provisional"] for p in people)
    if provisional:
        notes.append(f"<font color='{GOLD}'><b>{provisional}</b> candidate{'s have' if provisional > 1 else ' has'} marks still being "
                     "evaluated or awaiting review: those marks may change.</font>")
    if not notes:
        notes.append(f"<font color='{EMERALD}'><b>✓ Nothing stands out:</b></font> no identical answers, everyone submitted, "
                     "and all marks are final.")
    story += [Paragraph(note, s["bullet"], bulletText="•") for note in notes]
    return story


def index_story(data, s) -> list:
    people = data["people"]
    story = [NextPageTemplate("body"), PageBreak(), Anchor("index", "Index", 0, {}), Paragraph("Index", s["h2"]),
             Paragraph("Select a name to jump to that candidate. Your PDF viewer's bookmarks list everyone too.", s["muted"]),
             Spacer(1, 3 * mm)]
    rows = [["#", "Name", "Roll number", "Coding", "Overall", "Answered", "⚑", "Page"]]
    for index, person in enumerate(people, 1):
        colour = band(person["percentage"])[0]
        flagged = any(answer and answer["same_as"] for item in person["items"] for answer in (item["code"], item["written"]))
        rows.append([str(index),
                     Paragraph(f"<a href='#{person['key']}' color='{INDIGO_DARK}'>{esc(person['name']) or '(no name)'}</a>", s["cell"]),
                     Paragraph(esc(person["roll_number"]), s["cell"]),
                     out_of(person["coding_score"], person["coding_max"]) if data["coding"] else "—",
                     Paragraph(f"<font color='{colour}'><b>{out_of(person['score'], person['max_score'])}</b></font>", s["cell"]),
                     ANSWER_LABELS.get(person["answer_mode"], "—") if data["coding"] else "—",
                     Paragraph(f"<font color='{ROSE}'>⚑</font>", s["cell"]) if flagged else "",
                     PageRef(person["key"])])
    fixed = [30 * mm, 19 * mm, 22 * mm, 24 * mm, 7 * mm, 12 * mm]
    table = Table(rows, colWidths=[9 * mm, FRAME_WIDTH - 9 * mm - sum(fixed), *fixed], repeatRows=1)
    table.setStyle(_table_style(rows=len(rows)))
    story.append(table)
    return story


def answer_meta(kind, answer, points) -> str:
    """The line above an answer: what it is, its state and its marks."""
    parts = []
    if kind == "code":
        parts.append(f"<font color='{INDIGO_DARK}'><b>CODE</b></font>")
        parts.append(esc(LANGUAGE_LABELS.get(answer["language"], answer["language"])))
        state = answer["state"]
        if state == "pending":
            parts.append(f"<font color='{GOLD}'><b>Being evaluated</b></font>")
        elif state == "failed":
            parts.append(f"<font color='{ROSE}'><b>Evaluation failed</b></font>")
        else:
            verdict = answer["verdict"] or ""
            colour = EMERALD if verdict == "ACCEPTED" else ROSE
            parts.append(f"<font color='{colour}'><b>{esc(VERDICT_LABELS.get(verdict, verdict.replace('_', ' ').title() or 'Evaluated'))}</b></font>")
            if answer["total"]:
                parts.append(f"{answer['passed'] or 0} / {answer['total']} tests passed")
    else:
        parts.append(f"<font color='{INDIGO_DARK}'><b>WRITTEN APPROACH</b></font>")
        state, status = answer["state"], answer["status"]
        label = {"pending": ("Waiting for the finish" if status == "awaiting_finish" else "Being evaluated", GOLD),
                 "failed": ("Evaluation failed", ROSE), "review": ("AI graded · review needed", GOLD),
                 "scored": ("Reviewed", EMERALD)}.get(state, (status.replace("_", " ").capitalize(), INK_MUTED))
        parts.append(f"<font color='{label[1]}'><b>{label[0]}</b></font>")
    if answer["state"] == "pending":  # no marks yet: a 0 here would read as a real zero
        parts.append(f"marks to follow (out of {number(points)})")
    else:
        parts.append(f"<b>{out_of(answer['earned'], points)}</b> marks")
    if answer["submitted_at"]:
        parts.append("submitted " + esc(when(answer["submitted_at"])))
    return "  ·  ".join(parts)


def same_line(answer, kind, s) -> Paragraph | None:
    if not answer["same_as"]:
        return None
    shown = answer["same_as"][:10]
    names = ", ".join(f"<b>{esc(roll)}</b> {esc(name)}" for roll, name in shown)
    more = f" and {len(answer['same_as']) - 10} more" if len(answer["same_as"]) > 10 else ""
    ignored = "spaces and comments" if kind == "code" else "spaces and capitals"
    return Paragraph(f"⚑ Same {'code' if kind == 'code' else 'written approach'} as {names}{more} ({ignored} ignored)", s["flag"])


def written_paragraph(text: str, s) -> list:
    text = clean(text).strip()
    note = []
    if len(text) > WRITTEN_CHARS_MAX:
        note = [Paragraph(f"… {len(text) - WRITTEN_CHARS_MAX:,} more characters not shown: open this candidate in "
                          "Reports &amp; insights.", s["small"])]
        text = text[:WRITTEN_CHARS_MAX]
    body = "<br/>".join(escape(line).replace("  ", "&nbsp; ") for line in text.split("\n")) or "(empty)"
    return [Paragraph(body, s["written"]), *note]


NOT_SUBMITTED = f"<font color='{GOLD}'><b>Not submitted · not marked</b></font>"


def language_label(language: str) -> str:
    return esc(LANGUAGE_LABELS.get(language, language))


def run_result(run) -> tuple[str, str]:
    """A run's result as (text, colour). A run checks the examples only."""
    if run["status"] in ("queued", "running"):
        return "Run still being evaluated", GOLD
    if run["status"] != "completed" or run["verdict"] == "INTERNAL_ERROR":
        return "Run could not be evaluated", ROSE
    # Non-breaking spaces: the phrase stays on one line.
    examples = f"examples {run['passed'] or 0} / {run['total'] or 0} passed".replace(" ", " ")
    if run["verdict"] in (None, "ACCEPTED", "WRONG_ANSWER"):
        return examples.capitalize(), EMERALD if run["verdict"] == "ACCEPTED" else GOLD
    return f"{esc(VERDICT_LABELS.get(run['verdict'], str(run['verdict']).replace('_', ' ').capitalize()))} · {examples}", ROSE


def saved_code_story(saved, s) -> list:
    """Code the candidate saved but never submitted (see router.saved_work): each language's saved code,
    then the code at the problem's last run when it differs from all of them."""
    if not saved:
        return []
    story, run = [], saved["last_run"]
    for index, entry in enumerate(saved["code"]):
        relation = entry["run"]
        if relation == "not_run":
            status = "<b>Not run</b>"
        elif relation == "ran":
            text, colour = run_result(run)
            status = f"last run {esc(when(run['ran_at']))}: <font color='{colour}'><b>{text}</b></font>"
        elif relation == "edited":
            status = "<b>Edited after the last run</b>"
        elif relation == "differs":
            status = "<b>Different from the code at the last run</b>"
        else:
            status = f"the last run was in {language_label(run['language'])}"
        parts = [f"<font color='{INDIGO_DARK}'><b>{'LATEST SAVED CODE' if index == 0 else 'SAVED CODE'}</b></font>",
                 NOT_SUBMITTED, language_label(entry["language"]), status]
        if entry["starter"]:
            parts.append("same as the starter code")
        parts.append("saved " + esc(when(entry["saved_at"])))
        story += [Paragraph("  ·  ".join(parts), s["meta"]), CodeBlock.of(entry["code"], entry["language"])]
    if run and not run["matches_saved"]:
        text, colour = run_result(run)
        parts = [f"<font color='{INDIGO_DARK}'><b>CODE AT LAST RUN</b></font>", NOT_SUBMITTED, language_label(run["language"]),
                 f"<font color='{colour}'><b>{text}</b></font>"]
        if run["starter"]:
            parts.append("same as the starter code")
        parts.append("ran " + esc(when(run["ran_at"])))
        story += [Paragraph("  ·  ".join(parts), s["meta"]), CodeBlock.of(run["code"], run["language"])]
    return story


def saved_written_story(saved, s) -> list:
    """A written approach the candidate saved but never submitted."""
    if not saved or not saved["written"]:
        return []
    written = saved["written"]
    meta = "  ·  ".join([f"<font color='{INDIGO_DARK}'><b>SAVED WRITTEN APPROACH</b></font>", NOT_SUBMITTED,
                         "saved " + esc(when(written["saved_at"]))])
    return [Paragraph(meta, s["meta"]), *written_paragraph(written["text"], s)]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def rounds_strip(person, s):
    """Each round side by side: marks, the average time per question or problem, and the time used.
    The aptitude round also shows its two kinds of question when it has both."""
    rounds = person["rounds"]
    columns = []

    def column(label, part, unit, time_label, how_many, extra=()):
        pct = part["score"] * 100 / part["max"] if part["max"] else 0
        used = f"{time_label} <b>{duration(part['seconds'])}</b>" + (f"  ·  {how_many}" if part["count"] else "")
        cell = [Paragraph(label, s["eyebrow"]),
                Paragraph(f"<font color='{band(pct)[0]}'>{out_of(part['score'], part['max'])}</font>", s["round_marks"]),
                Paragraph(f"Average time <b>{duration(part['avg_seconds'])}</b> per {unit}", s["muted"]),
                Paragraph(used, s["muted"])]
        for name, score, maximum, average in extra:
            cell.append(Paragraph(f"{name} <b>{out_of(score, maximum)}</b>  ·  average {duration(average)}", s["small"]))
        columns.append(cell)

    if rounds["aptitude"]:
        apt = rounds["aptitude"]
        column("APTITUDE ROUND", apt, "question", "Round time", _count(apt["count"], "question"), apt["parts"])
    if rounds["coding"]:
        cod = rounds["coding"]
        column("DSA (CODING) ROUND", cod, "problem", "Round time", _count(cod["count"], "problem"))
    if not columns:
        return None
    column("OVERALL", rounds["overall"], "question or problem", "Total time", f"{rounds['overall']['count']} in all")
    strip = Table([columns], colWidths=[FRAME_WIDTH / len(columns)] * len(columns))
    strip.setStyle(TableStyle([("BACKGROUND", (0, 0), (-2, 0), colors.HexColor(INDIGO_SOFT)),
                               ("BACKGROUND", (-1, 0), (-1, 0), colors.HexColor(band(person["percentage"])[1])),
                               ("LINEAFTER", (0, 0), (-2, 0), 1.5, colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                               ("ROUNDEDCORNERS", [7, 7, 7, 7])]))
    return strip


def candidate_story(data, person, s, first: bool, found: dict) -> list:
    pct = person["percentage"]
    colour, soft = band(pct)
    story = [PageBreak(), Anchor(person["key"], f"{person['roll_number']} · {person['name']}".strip(" ·"), 1, found,
                                 parent=("candidates", "Candidates") if first else None)]
    contact = [f"Roll number <b>{esc(person['roll_number']) or '—'}</b>"]
    if person["set_name"]:
        contact.append(esc(person["set_name"]))
    contact.append(esc(person["status"]))
    left = [Paragraph(esc(person["name"]) or "(no name)", s["name"]), Spacer(1, 2),
            Paragraph("  ·  ".join(contact), s["muted"]),
            Paragraph(f"Email <b>{esc(person['email']) or '—'}</b>", s["muted"]),
            Paragraph(f"Phone <b>{esc(person['phone']) or '—'}</b>", s["muted"])]
    right = [Paragraph("OVERALL MARKS", s["eyebrow"]),
             Paragraph(f"<font color='{colour}'>{out_of(person['score'], person['max_score'])}</font>", s["big"]),
             Paragraph(f"{number(pct)} %  ·  Rank <b>{person['rank']}</b> of {data['everyone']}", s["muted"])]
    if data["coding"]:
        right.append(Paragraph(f"Coding marks <b>{out_of(person['coding_score'], person['coding_max'])}</b>", s["muted"]))
    if person["provisional"]:
        right.append(Paragraph(f"<font color='{GOLD}'>Marks may change: evaluation or review pending</font>", s["small"]))
    card = Table([[left, right]], colWidths=[FRAME_WIDTH - 62 * mm, 62 * mm])
    card.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), colors.HexColor(INDIGO_SOFT)),
                              ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(soft)),
                              ("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                              ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                              ("ROUNDEDCORNERS", [7, 7, 7, 7])]))
    story += [card, Spacer(1, 3 * mm)]
    if strip := rounds_strip(person, s):
        story += [strip, Spacer(1, 4 * mm)]
    if not data["coding"]:
        story.append(Paragraph("This assessment has no coding round, so there is no code or written approach to show.", s["note"]))
        return story
    if not person["items"]:
        story.append(Paragraph("No coding problems are assigned to this candidate's set.", s["note"]))
    for item in person["items"]:
        both = item["code"] and item["written"]
        counts = f"Counts <b>{out_of(item['earned'], item['points'])}</b>" + (" (the higher of code and written)" if both else "")
        head = Table([[Paragraph(f"Problem {item['number']}  ·  {esc(item['title'])}", s["problem"]),
                       Paragraph(counts, s["problem_marks"])]], colWidths=[FRAME_WIDTH - 88 * mm, 88 * mm])
        head.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor(INDIGO_LINE)),
                                  ("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                  ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story += [CondPageBreak(45 * mm), Spacer(1, 2 * mm), head]
        saved = item.get("saved")
        if not (item["code"] or item["written"]):
            story.append(Paragraph("No answer submitted for this problem.", s["note"]))
            story += saved_code_story(saved, s) + saved_written_story(saved, s)
            continue
        if item["code"]:
            story.append(Paragraph(answer_meta("code", item["code"], item["points"]), s["meta"]))
            if flag := same_line(item["code"], "code", s):
                story.append(flag)
            story.append(CodeBlock.of(item["code"]["text"], item["code"]["language"], item["code"].get("lines")))
        else:
            story += saved_code_story(saved, s)
        if not item["written"]:
            story += saved_written_story(saved, s)
        if item["written"]:
            story.append(Paragraph(answer_meta("written", item["written"], item["points"]), s["meta"]))
            if flag := same_line(item["written"], "written", s):
                story.append(flag)
            story += written_paragraph(item["written"]["text"], s)
            if item["written"]["summary"] and item["written"]["state"] in {"review", "scored"}:
                story.append(Paragraph(f"<b>AI summary:</b> {esc(item['written']['summary'])}", s["small"]))
            if item["written"].get("review_note"):
                story.append(Paragraph(f"<b>Reviewer's note:</b> {esc(item['written']['review_note'])}", s["small"]))
    return story


def build_pdf(data: dict, generated_at: float) -> bytes:
    """The invigilation PDF, laid out in one pass. The page each candidate starts on (in the index)
    and the page count (in each footer) are filled in when the file is saved; see SheetCanvas."""
    register_fonts()
    # Comparing answers lexes all the code (the slow part), so it happens here, after the database session.
    data = {**data, "generated": when(generated_at), "same": mark_same_answers(data["people"], data["problems"])}
    found: dict = {}
    meta = {"title": data["title"], "generated": data["generated"], "found": found, "last_page": 0,
            "refs": [person["key"] for person in data["people"]]}
    buffer = io.BytesIO()
    _, height = A4
    doc = BaseDocTemplate(buffer, pagesize=A4, title=f"{clean(data['title'])} · Invigilation sheet", author="Walkwel Assess",
                          subject="Candidates' code and written approaches with marks", creator="Walkwel Assess",
                          leftMargin=MARGIN, rightMargin=MARGIN, topMargin=18 * mm, bottomMargin=17 * mm)
    cover = Frame(MARGIN, 17 * mm, FRAME_WIDTH, height - 17 * mm - 62 * mm, id="cover", leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0)
    body = Frame(MARGIN, 17 * mm, FRAME_WIDTH, height - 17 * mm - 18 * mm, id="body", leftPadding=0, rightPadding=0,
                 topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate("cover", [cover], onPage=_cover_page(meta)),
                          PageTemplate("body", [body], onPage=_running_header(meta))])
    s = styles()
    story = summary_story(data, s)
    if data["people"]:
        story += index_story(data, s)
        for index, person in enumerate(data["people"]):
            story += candidate_story(data, person, s, index == 0, found)
    doc.build(story, canvasmaker=lambda *args, **kwargs: SheetCanvas(*args, meta=meta, **kwargs))
    return buffer.getvalue()
