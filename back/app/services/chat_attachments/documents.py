"""A chat document's text, read once at its confirm.

A user drops a PDF, DOCX, TXT or Markdown file into the chat to write posts from it. Its
text is extracted here, once, by light parsers (pypdfium2 for a PDF's text layer,
python-docx for a DOCX, a decode for text) and stored on its ``chat_attachments`` row;
the agent and the writers work from that text, never the file (no
Docling, no file sent to the model APIs). A file over the limits is refused by a code
the page words, never cut silently: the user must know what we read.

A scan (a PDF with no text layer) is refused for now: no OCR.
"""

from __future__ import annotations

import io
import re
import time
import zipfile
from dataclasses import dataclass

#: The types a chat document may be, and the extension its stored copy keeps.
DOCUMENT_EXTENSIONS = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
    "text/markdown": "md",
}
DOCUMENT_TYPES = frozenset(DOCUMENT_EXTENSIONS)
MAX_DOCUMENT_SIZE = 10 * 1024 * 1024
MAX_PAGES = 30
#: About 30 dense pages; a DOCX or a text file has no pages, so this is its limit.
MAX_TEXT_CHARS = 120_000
#: A PDF whose pages hold fewer characters than this on average has no text layer to speak of: a scan.
MIN_CHARS_PER_PAGE = 40
#: A DOCX is a zip: its parts unpacked may not pass this (a zip bomb under the back's 2 GB), nor their number.
MAX_DOCX_UNPACKED = 60 * 1024 * 1024
MAX_DOCX_PARTS = 2000
DEADLINE_S = 20.0


class DocumentRejected(Exception):
    """A document we do not keep; ``code`` is what the page words."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Extracted:
    text: str
    pages: int | None  # a PDF's page count; None for a DOCX or a text file

    @property
    def chars(self) -> int:
        return len(self.text)


def is_document(mime_type: str | None) -> bool:
    return str(mime_type or "") in DOCUMENT_TYPES


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t ]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _check(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise DocumentRejected("chat_document_unreadable")


def _pdf(data: bytes, deadline: float) -> Extracted:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        # pdfium names a password-protected file only by its message; both are "unreadable" to the user.
        raise DocumentRejected("chat_document_unreadable") from None
    try:
        pages = len(pdf)
        if pages == 0:
            raise DocumentRejected("chat_document_unreadable")
        if pages > MAX_PAGES:
            raise DocumentRejected("chat_document_too_many_pages")
        texts: list[str] = []
        for i in range(pages):
            _check(deadline)
            page = pdf[i]
            try:
                textpage = page.get_textpage()
                try:
                    text = _tidy(textpage.get_text_range())
                finally:
                    textpage.close()
            finally:
                page.close()
            texts.append(text)
    finally:
        pdf.close()
    if sum(len(t) for t in texts) < MIN_CHARS_PER_PAGE * pages:
        raise DocumentRejected("chat_document_no_text")
    body = "\n\n".join(f"--- Page {n} ---\n{t}".rstrip() for n, t in enumerate(texts, 1))
    return Extracted(body, pages)


def _repacked(data: bytes, deadline: float) -> io.BytesIO:
    """The DOCX's parts read in bounded chunks and zipped again, for python-docx to open.

    The size a zip declares proves nothing: ``ZipFile.read`` unpacks a whole member whatever its header says (a
    290 KB file declaring 1000 bytes took 512 MB), while a chunked read stops at the declared size. So the parser
    gets only what a chunked read saw, never the user's archive."""
    out = io.BytesIO()
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as clean:
            members = archive.infolist()
            if len(members) > MAX_DOCX_PARTS:
                raise DocumentRejected("chat_document_too_long")
            for member in members:
                if member.is_dir():
                    continue
                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise DocumentRejected("chat_document_unreadable")  # Word writes no other, and theirs unpack unbounded
                with archive.open(member) as source, clean.open(member.filename, "w") as target:
                    while chunk := source.read(64 * 1024):
                        _check(deadline)
                        total += len(chunk)
                        if total > MAX_DOCX_UNPACKED:
                            raise DocumentRejected("chat_document_too_long")
                        target.write(chunk)
    except DocumentRejected:
        raise
    except Exception:  # a broken, encrypted or hostile zip raises many kinds (BadZipFile, zlib.error, RuntimeError…)
        raise DocumentRejected("chat_document_unreadable") from None
    out.seek(0)
    return out


def _docx(data: bytes, deadline: float) -> Extracted:
    package = _repacked(data, deadline)
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(package)
    except Exception:  # python-docx raises many kinds for a broken file
        raise DocumentRejected("chat_document_unreadable") from None
    _unwrap_content_controls(document)
    lines: list[str] = []
    for block in document.iter_inner_content():
        _check(deadline)
        if isinstance(block, Paragraph):
            text = block.text.strip()
            style = (block.style.name if block.style is not None else "") or ""
            if text and style.startswith("Heading"):
                level = style.removeprefix("Heading").strip()
                text = f"{'#' * int(level) if level.isdigit() and 0 < int(level) < 7 else '#'} {text}"
            elif text and style == "Title":
                text = f"# {text}"
            lines.append(text)
        elif isinstance(block, Table):
            for row in block.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                # A merged cell repeats in each column it spans: once is enough.
                kept = [c for n, c in enumerate(cells) if c and (n == 0 or c != cells[n - 1])]
                if kept:
                    lines.append(" | ".join(kept))
            lines.append("")
    return Extracted(_tidy("\n".join(lines)), None)


def _unwrap_content_controls(document) -> None:
    """Replace every content control (``w:sdt``: a template's field — around a block, a run, a cell or a row) by
    what it holds, so ``iter_inner_content`` and ``.text`` see its text (they skip it)."""
    from docx.oxml.ns import qn

    for sdt in reversed(list(document.element.body.iter(qn("w:sdt")))):  # the innermost first
        parent, content = sdt.getparent(), sdt.find(qn("w:sdtContent"))
        if parent is None:
            continue
        at = parent.index(sdt)
        for child in list(content) if content is not None else []:
            parent.insert(at, child)
            at += 1
        parent.remove(sdt)


def _text(data: bytes) -> Extracted:
    """UTF-8 (a BOM or none), UTF-16 by its BOM, else Windows-1251 or -1252 (below); bytes with control
    characters are no text file."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return Extracted(_tidy(data.decode("utf-16")), None)
        except UnicodeDecodeError:
            raise DocumentRejected("chat_document_unreadable") from None
    try:
        return Extracted(_tidy(data.decode("utf-8-sig")), None)
    except UnicodeDecodeError:
        pass
    if _CONTROL.search(data):
        raise DocumentRejected("chat_document_unreadable")  # binary, not text
    # Windows-1251 when most high bytes are Cyrillic words (runs of 3+ of its letters: a note may hold more Latin
    # than Cyrillic, a link or a code); else Windows-1252 (an open-ended detector, then a count of all
    # ASCII letters, each garbled one of them). A note of short words ("…") has no runs, but its
    # letters >= 0xC0 outnumber the ASCII ones, which no Latin text's do.
    high = sum(1 for byte in data if byte >= 0x80)
    cyrillic = sum(len(run) for run in _CP1251_WORDS.findall(data))
    upper = sum(1 for byte in data if byte >= 0xC0)
    ascii_letters = sum(1 for byte in data if 0x41 <= byte <= 0x5A or 0x61 <= byte <= 0x7A)
    windows_1251 = high and (cyrillic * 2 > high or upper > ascii_letters)
    return Extracted(_tidy(data.decode("cp1251" if windows_1251 else "cp1252", errors="replace")), None)


_CONTROL = re.compile(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]")
_CP1251_WORDS = re.compile(rb"[\xa5\xa8\xaa\xaf\xb2\xb3\xb4\xb8\xba\xbf\xc0-\xff]{3,}")


def extract(data: bytes, mime_type: str, *, deadline_s: float = DEADLINE_S) -> Extracted:
    """The document's text, or :class:`DocumentRejected` with its code."""
    if mime_type not in DOCUMENT_TYPES:
        raise DocumentRejected("chat_document_type")
    if len(data) > MAX_DOCUMENT_SIZE:
        raise DocumentRejected("chat_document_too_large")
    deadline = time.monotonic() + deadline_s
    if mime_type == "application/pdf":
        found = _pdf(data, deadline)
    elif DOCUMENT_EXTENSIONS[mime_type] == "docx":
        found = _docx(data, deadline)
    else:
        found = _text(data)
    if not found.text:
        raise DocumentRejected("chat_document_no_text")
    if found.chars > MAX_TEXT_CHARS:
        raise DocumentRejected("chat_document_too_long")
    return found


def pages_of(text: str, from_page: int, to_page: int) -> str:
    """The ``--- Page N ---`` sections ``from_page``..``to_page`` (1-based, inclusive) of a PDF's stored text;
    the whole text when it has no page marks."""
    marks = list(re.finditer(r"^--- Page (\d+) ---$", text, flags=re.M))
    if not marks:
        return text
    out = []
    for i, mark in enumerate(marks):
        n = int(mark.group(1))
        if from_page <= n <= to_page:
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            out.append(text[mark.start():end].strip())
    return "\n\n".join(out)
