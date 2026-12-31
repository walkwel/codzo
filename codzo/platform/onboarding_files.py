"""Onboarding documents on disk, and what HR downloads: the filled joining form as a PDF, a
ZIP of the form with every document, and a spreadsheet of everyone's answers.

Documents live under <media folder>/onboarding/<person>/<file>, sealed with the server's key
(secret_box), and are only ever read back through the API. What a file is comes from its own
content, never from its name.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
import re
import shutil
import tempfile
import zipfile
from xml.sax.saxutils import escape

from .database import OnboardingFile, uid
from .onboarding_form import CONTROL, show_value
from .proctoring import media_root
from .secret_box import seal_bytes, unseal_bytes

logger = logging.getLogger(__name__)

MEDIA_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "doc": "application/msword",
               "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
KIND_GROUP = {"pdf": "pdf", "jpg": "image", "png": "image", "doc": "word", "docx": "word"}
GROUP_NAMES = {"pdf": "a PDF", "image": "a JPG or PNG photo", "word": "a Word document"}
PERSON_BYTES_MAX = 200 * 1024 * 1024  # everything one person can keep on the server
PERSON_FILES_MAX = 100


class FileProblem(Exception):
    """Why an upload was refused, in plain words."""


# ---------------------------------------------------------------- checking an upload

def file_kind(data: bytes) -> str:
    """pdf, jpg, png, doc or docx from the file's content; raises :class:`FileProblem` otherwise."""
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "doc"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "word/document.xml" in archive.namelist():
                    return "docx"
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            pass
        raise FileProblem("ZIP files and spreadsheets can't be uploaded here. Upload the document itself.")
    if data[4:12] in {b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1", b"ftyphevc"}:
        raise FileProblem("This is an iPhone HEIC photo, which most computers can't open. Save it as a JPG and upload that.")
    raise FileProblem("This file can't be read. Upload a PDF, JPG or PNG.")


def accepted_words(accept: list[str]) -> str:
    names = [GROUP_NAMES[a] for a in accept if a in GROUP_NAMES]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def check_upload(field: dict, data: bytes) -> str:
    """The file's kind when this field takes it; raises :class:`FileProblem` with what to do instead."""
    if not data:
        raise FileProblem("This file is empty. Choose it again.")
    if len(data) > field["max_mb"] * 1024 * 1024:
        raise FileProblem(f"This file is {len(data) / 1024 / 1024:.1f} MB. Upload one of {field['max_mb']} MB or less.")
    kind = file_kind(data)
    if KIND_GROUP[kind] not in field["accept"]:
        raise FileProblem(f"Upload {accepted_words(field['accept'])} here.")
    return kind


def needs_password(kind: str, data: bytes) -> bool:
    """A PDF that may ask for a password (a downloaded e-Aadhaar does): worth a warning, not a refusal."""
    return kind == "pdf" and b"/Encrypt" in data


def clean_name(name: str, kind: str) -> str:
    """The candidate's own file name made safe to save anywhere, with the ending its content calls for."""
    name = CONTROL.sub("", str(name or "")).replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join(re.sub(r'[<>:"|?*%;]', " ", name).split()).strip(". ")
    stem, dot, ending = name.rpartition(".")
    if not dot or ending.lower() not in {"pdf", "jpg", "jpeg", "png", "doc", "docx"}:
        stem = name
    return f"{stem[:100].strip('. ') or 'document'}.{kind}"


# ---------------------------------------------------------------- storage

def person_folder(person_id: str):
    return media_root() / "onboarding" / person_id


def store(person_id: str, field_id: str, name: str, kind: str, data: bytes) -> OnboardingFile:
    """Write the sealed document and return its (unsaved) row. The caller removes the file if the row can't be saved."""
    file_id = uid()
    folder = person_folder(person_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_id
    partial = folder / f"{file_id}.part"
    try:
        partial.write_bytes(seal_bytes(data))
        os.replace(partial, path)  # a crash never leaves half a document under its final name
    except OSError:
        partial.unlink(missing_ok=True)
        raise
    return OnboardingFile(id=file_id, person_id=person_id, field_id=field_id, name=clean_name(name, kind), kind=kind, size=len(data),
                          sha256=hashlib.sha256(data).hexdigest(), path=path.relative_to(media_root()).as_posix())


def _path(row: OnboardingFile):
    root = media_root()
    path = (root / row.path).resolve()
    if root not in path.parents:
        raise FileNotFoundError(row.path)
    return path


def load(row: OnboardingFile) -> bytes:
    """The document as uploaded. Raises FileNotFoundError, or SecretUnreadable when the server's key changed."""
    return unseal_bytes(_path(row).read_bytes())


def remove(paths: list[str]) -> None:
    root = media_root()
    for stored in paths:
        try:
            path = (root / stored).resolve()
            if root in path.parents:
                path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not delete onboarding document %s", stored, exc_info=True)


def remove_person(person_id: str) -> None:
    """Everything stored for one person."""
    if re.fullmatch(r"[0-9a-f]{32}", person_id):
        shutil.rmtree(person_folder(person_id), ignore_errors=True)


def file_dict(row: OnboardingFile) -> dict:
    return {"id": row.id, "name": row.name, "kind": row.kind, "size": row.size, "created_at": row.created_at}


# ---------------------------------------------------------------- names for downloads

def slug(text: str, default: str = "candidate") -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-")[:60] or default


def safe_folder(text: str) -> str:
    return " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text).split()).strip(". ")[:60] or "candidate"


# ---------------------------------------------------------------- the spreadsheet

def answers_csv(people: list[dict]) -> str:
    """One row per person and one column per question. ``people``: {"info": [(header, value)…], "form", "answers", "files"}.

    Columns follow each person's own form, so answers to a question HR has since removed are kept."""
    from .router import csv_safe
    from .onboarding_form import visible_fields
    headers, columns = [], {}
    for person in people:
        for header, _ in person["info"]:
            if header not in headers:
                headers.append(header)
        for _, field in visible_fields(person["form"]):
            if field["type"] != "note":
                columns.setdefault(field["id"], field["label"])
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([csv_safe(h) for h in [*headers, *columns.values()]])
    for person in people:
        info = dict(person["info"])
        fields = {f["id"]: f for _, f in visible_fields(person["form"])}
        row = [info.get(h, "") for h in headers]
        for fid in columns:
            field = fields.get(fid)
            row.append(csv_text(field, person["answers"].get(fid), person["files"].get(fid, [])) if field else "")
        writer.writerow([csv_safe(v) for v in row])
    return "\ufeff" + buffer.getvalue()


def csv_text(field: dict, value, files: list[dict]) -> str:
    if field["type"] == "file":
        return "; ".join(f["name"] for f in files) or show_value(field, value)
    if field["type"] == "list" and isinstance(value, list):
        rows = []
        for row in value:
            parts = [f"{c['label']}: {text}" for c in field["fields"] if (text := show_value(c, row.get(c["id"])))]
            if parts:
                rows.append(", ".join(parts))
        return " | ".join(rows)
    return show_value(field, value)


# ---------------------------------------------------------------- the filled form as a PDF

def photo_for_pdf(data: bytes) -> bytes | None:
    """A small JPEG of an uploaded photo for the form's corner, or None when it can't be read."""
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > 60_000_000:
                return None
            image.draft("RGB", (600, 600))
            photo = ImageOps.exif_transpose(image).convert("RGB")
            photo.thumbnail((420, 540))
            out = io.BytesIO()
            photo.save(out, "JPEG", quality=85)
            return out.getvalue()
    except Exception:  # an unusual or damaged photo never stops the PDF
        logger.info("An onboarding photo could not be placed in the PDF", exc_info=True)
        return None


def form_pdf(*, title: str, person: dict, sections: list[dict], submitted: str, generated: str, reference: str,
             photo: bytes | None = None) -> bytes:
    """The joining form, filled in: one table per section, documents by name, the signature last."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.platypus import BaseDocTemplate, CondPageBreak, Frame, Image as PdfImage, PageTemplate, Paragraph, Spacer, Table, TableStyle
    from . import invigilation_pdf as look
    look.register_fonts()
    s = look.styles()
    label_style = look.style("ob_label", fontSize=8, leading=11, textColor=colors.HexColor(look.INK_MUTED))
    value_style = look.style("ob_value", fontSize=9, leading=12.5)
    head_style = look.style("ob_head", fontName=look.SANS_BOLD, fontSize=11, leading=15, textColor=colors.HexColor(look.INDIGO_DARK))
    signed_style = look.style("ob_signed", fontName=look.SANS_BOLD, fontSize=14, leading=19, textColor=colors.HexColor(look.INDIGO_DARK))
    width, height = A4
    room = width - 32 * mm

    def text(value) -> str:
        return look.esc(value).replace("\n", "<br/>")

    def value_of(item) -> list:
        if item["type"] == "file":
            if item.get("files"):
                return [Paragraph("<br/>".join(text(f["name"]) for f in item["files"]), value_style)]
            return [Paragraph(text(item["value"]) or "—", value_style)]
        if item["type"] == "signature" and item["value"]:
            return [Paragraph(text(item["value"]), signed_style), Paragraph(f"Signed on {escape(submitted)}" if submitted else "Not submitted yet", label_style)]
        return [Paragraph(text(item["value"]) or "—", value_style)]

    grid = TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor(look.INK_LINE)),
                       ("TOPPADDING", (0, 0), (-1, -1), 4.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
                       ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)])

    lines = [Paragraph(text(person["name"]), s["name"]), Spacer(1, 3),
             Paragraph("  ·  ".join(text(v) for v in (person["email"], person["phone"], person["course"]) if v), s["muted"]), Spacer(1, 3),
             Paragraph(f"Submitted {escape(submitted)}" if submitted else "<b>Draft: not submitted yet</b>", s["muted"])]
    if photo:
        picture = PdfImage(io.BytesIO(photo))
        scale = min(28 * mm / picture.imageWidth, 36 * mm / picture.imageHeight)
        picture.drawWidth, picture.drawHeight = picture.imageWidth * scale, picture.imageHeight * scale
        header = Table([[lines, picture]], colWidths=[room - 34 * mm, 34 * mm])
        header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                    ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        story = [header, Spacer(1, 8)]
    else:
        story = [*lines, Spacer(1, 8)]

    for number, section in enumerate(sections, 1):
        story += [CondPageBreak(34 * mm), Spacer(1, 8), Paragraph(f"{number}. {text(section['title'])}", head_style), Spacer(1, 3)]
        rows = []

        def flush():
            if rows:
                table = Table(list(rows), colWidths=[room * 0.36, room * 0.64])
                table.setStyle(grid)
                story.append(table)
                rows.clear()

        for item in section["items"]:
            if item.get("rows") is not None:
                flush()
                story += [Spacer(1, 5), Paragraph(f"<b>{text(item['label'])}</b>", value_style), Spacer(1, 3)]
                columns = item["columns"]
                if not item["rows"]:
                    story.append(Paragraph("—", value_style))
                elif len(columns) <= 5:
                    cells = [[Paragraph(text(c["label"]), s["cell_head"]) for c in columns]]
                    cells += [[Paragraph(text(row[c["id"]]) or "—", s["cell"]) for c in columns] for row in item["rows"]]
                    table = Table(cells, colWidths=[room / len(columns)] * len(columns), repeatRows=1)
                    table.setStyle(look._table_style(rows=len(cells)))
                    story.append(table)
                else:  # too many columns to read side by side: one block per entry
                    for index, row in enumerate(item["rows"], 1):
                        block = Table([[Paragraph(f"<b>{index}. {text(c['label'])}</b>" if at == 0 else text(c["label"]), label_style),
                                        Paragraph(text(row[c["id"]]) or "—", value_style)] for at, c in enumerate(columns)],
                                      colWidths=[room * 0.36, room * 0.64])
                        block.setStyle(grid)
                        story += [block, Spacer(1, 6)]
                continue
            if item["type"] == "consent" and item.get("text"):
                flush()
                for part in item["text"].split("\n"):
                    if part.strip():
                        story += [Paragraph(text(part), value_style), Spacer(1, 4)]
            rows.append([Paragraph(text(item["label"]), label_style), value_of(item)])
        flush()

    def page(canvas, doc):
        canvas.saveState()
        first = doc.page == 1
        band = 30 * mm if first else 0
        if first:
            canvas.setFillColor(colors.HexColor("#141d58"))
            canvas.rect(0, height - band, width, band, stroke=0, fill=1)
            canvas.setFillColor(colors.HexColor("#dcb258"))
            canvas.rect(0, height - band - 1.2 * mm, width, 1.2 * mm, stroke=0, fill=1)
            canvas.setFillColor(colors.HexColor("#eacb86"))
            canvas.setFont(look.SANS_BOLD, 7.5)
            canvas.drawString(16 * mm, height - 11 * mm, "WALKWEL TECHNOLOGY PRIVATE LIMITED")
            canvas.setFillColor(colors.white)
            size = 18
            while size > 9 and pdfmetrics.stringWidth(look.clean(title), look.SANS_BOLD, size) > room:
                size -= 1
            canvas.setFont(look.SANS_BOLD, size)
            canvas.drawString(16 * mm, height - 21 * mm, look.clean(title))
        else:
            canvas.setFont(look.SANS, 7.6)
            canvas.setFillColor(colors.HexColor(look.INK_MUTED))
            canvas.drawString(16 * mm, height - 11 * mm, look.clean(f"{person['name']}  ·  {title}")[:120])
        canvas.setFont(look.SANS, 7)
        canvas.setFillColor(colors.HexColor(look.INK_FAINT))
        canvas.drawString(16 * mm, 8 * mm, f"Page {doc.page}  ·  Reference {reference}")
        canvas.drawRightString(width - 16 * mm, 8 * mm, f"Generated {generated}  ·  Contains personal data: handle securely")
        canvas.restoreState()

    out = io.BytesIO()
    document = BaseDocTemplate(out, pagesize=A4, title=look.clean(f"{title}: {person['name']}"), author="Walkwel Technology",
                               leftMargin=16 * mm, rightMargin=16 * mm)
    first = Frame(16 * mm, 14 * mm, room, height - 14 * mm - 37 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    later = Frame(16 * mm, 14 * mm, room, height - 14 * mm - 17 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    document.addPageTemplates([PageTemplate(id="first", frames=[first], onPage=page, autoNextPageTemplate="later"),
                               PageTemplate(id="later", frames=[later], onPage=page)])
    document.build(story)
    return out.getvalue()


# ---------------------------------------------------------------- the ZIP

def build_zip(entries) -> tempfile._TemporaryFileWrapper:
    """A ZIP on disk from (name, bytes) pairs, made one document at a time so memory stays small."""
    archive_file = tempfile.TemporaryFile(prefix="onboarding-", dir=media_root())
    try:
        with zipfile.ZipFile(archive_file, "w", zipfile.ZIP_STORED) as archive:
            used = set()
            for name, data in entries:
                unique, number = name, 1
                while unique.lower() in used:
                    number += 1
                    stem, dot, ending = name.rpartition(".")
                    unique = f"{stem} ({number}){dot}{ending}" if dot else f"{name} ({number})"
                used.add(unique.lower())
                archive.writestr(unique, data)
        archive_file.seek(0)
        return archive_file
    except BaseException:
        archive_file.close()
        raise


def read_chunks(handle, size: int = 256 * 1024):
    try:
        while chunk := handle.read(size):
            yield chunk
    finally:
        handle.close()

