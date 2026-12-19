"""Chat documents: the text read once at upload, the refusals, and the chat's document list."""

import io
import tracemalloc
import zipfile

import pytest

from app.services.chat_attachments import doc_registry
from app.services.chat_attachments.documents import (
    MAX_DOCX_PARTS,
    MAX_PAGES,
    MAX_TEXT_CHARS,
    DocumentRejected,
    extract,
    pages_of,
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_pdf(pages: list[str]) -> bytes:
    """A small valid PDF: one Helvetica text line per page ('' — a page with no text, as a scan has)."""
    objects: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_ref = 3 + 2 * n
    for i, text in enumerate(pages):
        stream = (f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET" if text else "0 0 1 rg 10 10 100 100 re f").encode()
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
                       f"/Resources << /Font << /F1 {font_ref} 0 R >> >> >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx() -> bytes:
    import docx

    document = docx.Document()
    document.add_heading("Video ideas", 1)
    document.add_paragraph("First video: how we bake bread at 5am.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Title", "Description"
    table.cell(1, 0).text, table.cell(1, 1).text = "Bread", "Sourdough tips"
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


LINE = "Episode notes: we bake sourdough bread at five in the morning every day"


def test_pdf_text_by_page():
    found = extract(make_pdf([LINE, LINE.replace("bread", "rolls")]), "application/pdf")
    assert found.pages == 2
    assert found.text.startswith("--- Page 1 ---\n" + LINE)
    assert "--- Page 2 ---\nEpisode notes: we bake sourdough rolls" in found.text
    assert pages_of(found.text, 2, 2).startswith("--- Page 2 ---") and "Page 1" not in pages_of(found.text, 2, 2)


def test_pdf_over_the_page_limit_is_refused():
    with pytest.raises(DocumentRejected) as exc:
        extract(make_pdf([LINE] * (MAX_PAGES + 1)), "application/pdf")
    assert exc.value.code == "chat_document_too_many_pages"


def test_scan_without_text_is_refused():
    with pytest.raises(DocumentRejected) as exc:
        extract(make_pdf(["", ""]), "application/pdf")
    assert exc.value.code == "chat_document_no_text"


def test_broken_pdf_is_unreadable():
    with pytest.raises(DocumentRejected) as exc:
        extract(b"%PDF-1.4 not really", "application/pdf")
    assert exc.value.code == "chat_document_unreadable"


def test_docx_headings_paragraphs_and_tables():
    found = extract(make_docx(), DOCX)
    assert found.pages is None
    assert found.text == "# Video ideas\nFirst video: how we bake bread at 5am.\nTitle | Description\nBread | Sourdough tips"


def test_docx_bomb_is_refused_before_parsing():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * (61 * 1024 * 1024))
    with pytest.raises(DocumentRejected) as exc:
        extract(out.getvalue(), DOCX)
    assert exc.value.code == "chat_document_too_long"


def test_docx_whose_header_lies_about_its_size_is_refused_unread():
    """The declared size is the sender's word: patched to 1000 bytes, the part still holds 61 MB."""
    out = io.BytesIO()
    real = 61 * 1024 * 1024
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * real)
    lying = out.getvalue().replace(real.to_bytes(4, "little"), (1000).to_bytes(4, "little"))
    with zipfile.ZipFile(io.BytesIO(lying)) as archive:
        assert archive.infolist()[0].file_size == 1000
    tracemalloc.start()
    try:
        with pytest.raises(DocumentRejected) as exc:
            extract(lying, DOCX)
        assert tracemalloc.get_traced_memory()[1] < 20 * 1024 * 1024
    finally:
        tracemalloc.stop()
    assert exc.value.code == "chat_document_unreadable"


def test_docx_of_too_many_parts_or_another_compression_is_refused():
    many, odd = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(many, "w") as archive:
        for n in range(MAX_DOCX_PARTS + 1):
            archive.writestr(f"p{n}", b"")
    with zipfile.ZipFile(odd, "w", zipfile.ZIP_BZIP2) as archive:
        archive.writestr("word/document.xml", b"0")
    for data, code in ((many, "chat_document_too_long"), (odd, "chat_document_unreadable")):
        with pytest.raises(DocumentRejected) as exc:
            extract(data.getvalue(), DOCX)
        assert exc.value.code == code


@pytest.mark.parametrize("data,text", [
    ("Привіт\r\n\r\n\r\nсвіт".encode(), "Привіт\n\nсвіт"),
    # Round 2: short Windows notes an open-ended detector misread.
    ("Espresso €2 – Cake – €4. It’s here!".encode("cp1252"), "Espresso €2 – Cake – €4. It’s here!"),
    ("Le café ouvre à midi, dès lundi, très tôt.".encode("cp1252"), "Le café ouvre à midi, dès lundi, très tôt."),
    ("Привіт, світ".encode("cp1251"), "Привіт, світ"),
    # qa round 3: more Latin than Cyrillic (a link, a code) is still Windows-1251; German and capitals stay 1252.
    ("Анонс: Postory Agent + MCP.\nhttps://postory.io/features/mcp\nПромокод LAUNCH-WINTER.".encode("cp1251"),
     "Анонс: Postory Agent + MCP.\nhttps://postory.io/features/mcp\nПромокод LAUNCH-WINTER."),
    ("Größe: 42, Straße".encode("cp1252"), "Größe: 42, Straße"),
    ("ÉTÉ À PARIS, CAFÉ".encode("cp1252"), "ÉTÉ À PARIS, CAFÉ"),
    ("Нотатки: нове відео про хліб щоранку.".encode("cp1251"), "Нотатки: нове відео про хліб щоранку."),
    ("Нотатки про хліб".encode("utf-16"), "Нотатки про хліб"),
    # qa round 4: short Cyrillic words make no runs.
    ("Ми з 9 до 18. Ви як? — «Їжа»".encode("cp1251"), "Ми з 9 до 18. Ви як? — «Їжа»"),
    ("\ufeff# Title".encode(), "# Title"),
])
def test_text_files_decode(data, text):
    assert extract(data, "text/plain").text == text


def test_empty_long_and_foreign_types_are_refused():
    for data, mime, code in ((b"  \n ", "text/markdown", "chat_document_no_text"),
                             (b"a" * (MAX_TEXT_CHARS + 1), "text/plain", "chat_document_too_long"),
                             (b"x", "image/png", "chat_document_type"),
                             (bytes(range(256)) * 3, "text/plain", "chat_document_unreadable")):
        with pytest.raises(DocumentRejected) as exc:
            extract(data, mime)
        assert exc.value.code == code


class _Row:
    def __init__(self, id, name, text, pages=None):
        self.id, self.file_name, self.text_content, self.page_count = id, name, text, pages
        self.mime_type, self.expires_at = "application/pdf", None


def test_registry_numbers_documents_apart_from_photos():
    state = {"chat_photos": [{"n": 1, "id": "p1", "mime": "image/png"}]}
    delta = doc_registry.documents_delta(state, [_Row("d1", "brief.pdf", "x" * 2500, 3), _Row("d2", None, "y")])
    entries = delta[doc_registry.DOCUMENTS_KEY]
    assert [(e["n"], e["name"], e["chars"]) for e in entries] == [(1, "brief.pdf", 2500), (2, "Document 2", 1)]
    state.update(delta)
    assert doc_registry.documents_delta(state, [_Row("d1", "brief.pdf", "x")]) == {}
    state["chat_photos_removed"] = ["d2"]
    assert [e["n"] for e in doc_registry.live(state)] == [1]
    assert doc_registry.resolve(state, ["d1", "d2"]) == [
        {"id": "d1", "n": 1, "name": "brief.pdf", "pages": 3, "chars": 2500, "expired": False}]
    assert doc_registry.label(entries[0]) == "document 1 · brief.pdf · 3 pages · 2k characters"


def test_documents_facts_and_create_numbers():
    from app.agents.graph.pipeline.chat_documents import CREATE_DOCUMENTS_KEY, create_numbers, documents_facts

    state = {doc_registry.DOCUMENTS_KEY: [{"n": 1, "id": "d1", "name": "a.pdf", "pages": 2, "chars": 900},
                                          {"n": 2, "id": "d2", "name": "b.txt", "chars": 50}],
             "_turn_meta": {"documents": ["d2"]}}
    facts = documents_facts(state)
    assert "read_document(n)" in facts and "- document 2 · b.txt · 1k characters (sent with this message)" in facts
    assert "read_document" not in documents_facts(state, tool=False)
    assert create_numbers(state) == [2]
    state[CREATE_DOCUMENTS_KEY] = [1]
    assert create_numbers(state) == [1]
    assert documents_facts({}) == ""


def test_docx_text_inside_content_controls_is_read():
    """A template's fields (w:sdt) around a block, inside a line, a cell and a row are all read."""
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    def sdt(inner: str) -> str:
        return f"<w:sdt><w:sdtContent>{inner}</w:sdtContent></w:sdt>"

    def p(inner: str) -> str:
        return f"<w:p>{inner}</w:p>"

    run = "<w:r><w:t xml:space='preserve'>{}</w:t></w:r>".format
    cell = "<w:tc>{}</w:tc>".format
    document = docx.Document()
    document.add_paragraph("Intro")
    body = document.element.body
    body.insert(1, parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtContent>{p(run("Block field"))}</w:sdtContent></w:sdt>'))
    body.insert(2, parse_xml(f'<w:p {nsdecls("w")}>{run("Speaker: ")}{sdt(run("Oksana"))}{run(" (confirmed)")}</w:p>'))
    body.insert(3, parse_xml(
        f'<w:tbl {nsdecls("w")}><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>'
        f'<w:tr>{cell(p(run("Venue")))}{sdt(cell(p(run("Rynok 12"))))}</w:tr>'
        f'<w:tr>{cell(p(run("Date")))}{cell(p(sdt(run("1 March"))))}</w:tr>'
        f'{sdt("<w:tr>" + cell(p(run("Price"))) + cell(p(run("95 UAH"))) + "</w:tr>")}</w:tbl>'))
    out = io.BytesIO()
    document.save(out)
    assert extract(out.getvalue(), DOCX).text == (
        "Intro\nBlock field\nSpeaker: Oksana (confirmed)\nVenue | Rynok 12\nDate | 1 March\nPrice | 95 UAH")


async def test_writers_get_a_whole_long_document_and_a_left_out_one_is_named(monkeypatch):
    from app.agents.graph.pipeline import chat_documents

    state = {doc_registry.DOCUMENTS_KEY: [{"n": 1, "id": "d1", "name": "a.txt", "chars": 92_000},
                                          {"n": 2, "id": "d2", "name": "b.txt", "chars": 40_000}],
             chat_documents.CREATE_DOCUMENTS_KEY: [1, 2], "_user_id": "u"}

    async def texts(_state, numbers):
        return {1: "a" * 91_999 + "Z", 2: "b" * 40_000}

    monkeypatch.setattr(doc_registry, "load_texts", texts)
    section = await chat_documents.writer_documents(state)
    assert "aZ" in section and "Not shown, past what one create reads: document 2" not in section
    assert "[… the rest of this document is not shown]" in section  # document 2 cut at the budget
    state[chat_documents.CREATE_DOCUMENTS_KEY] = [1, 1, 2]

    async def big(_state, numbers):
        return {1: "a" * 120_000, 2: "b" * 10}

    monkeypatch.setattr(doc_registry, "load_texts", big)
    assert "Not shown, past what one create reads: document 2" in await chat_documents.writer_documents(state)
