"""File parsing for chat attachments (P45-04): built-in parsers + optional Docling adapter."""
import io
import zipfile

import pytest

from kai.documents import parsing
from kai.errors import Validation


def make_zip(files: dict[str, str]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return b.getvalue()


def test_docx_text_and_paragraph_breaks():
    xml = "<w:document><w:body><w:p><w:r><w:t>Fee is 4500 rupees</w:t></w:r></w:p><w:p><w:r><w:t>Return by Friday</w:t></w:r></w:p></w:body></w:document>"
    text, _ = parsing.parse_bytes("a.docx", make_zip({"word/document.xml": xml}))
    assert "Fee is 4500 rupees" in text and "Return by Friday" in text
    assert text.index("Fee") < text.index("Return") and "\n" in text


def test_xlsx_shared_strings():
    xml = "<sst><si><t>Rice</t></si><si><t>Dal</t></si></sst>"
    text, _ = parsing.parse_bytes("m.xlsx", make_zip({"xl/sharedStrings.xml": xml}))
    assert "Rice" in text and "Dal" in text


def test_pptx_counts_slides():
    s = "<p:sld><a:p><a:r><a:t>Hello {}</a:t></a:r></a:p></p:sld>"
    text, pages = parsing.parse_bytes("d.pptx", make_zip({"ppt/slides/slide1.xml": s.format(1), "ppt/slides/slide2.xml": s.format(2)}))
    assert pages == 2 and "Hello 1" in text and "Hello 2" in text


def test_html_drops_scripts_and_styles():
    html = b"<html><head><style>p{color:red}</style><script>steal()</script></head><body><h1>Title</h1><p>Body text</p></body></html>"
    text, _ = parsing.parse_bytes("p.html", html)
    assert "Title" in text and "Body text" in text and "steal" not in text and "color" not in text


def test_corrupt_and_unsupported_are_clean_validation_errors():
    with pytest.raises(Validation):
        parsing.parse_bytes("bad.docx", b"not a zip")
    with pytest.raises(Validation):
        parsing.parse_bytes("bad.pdf", b"%PDF-1.4 garbage")
    with pytest.raises(Validation):
        parsing.parse_bytes("x.exe", b"MZ")
    with pytest.raises(Validation, match="OCR"):
        parsing.parse_bytes("scan.png", b"\x89PNG....")


def test_zip_bomb_is_refused():
    big = make_zip({"word/document.xml": "<w:p>" + "a" * 1000 + "</w:p>"})
    z = zipfile.ZipFile(io.BytesIO(big))
    info = z.infolist()[0]
    info.file_size = 300 * 1024 ** 2                                       # claim a huge expansion
    with pytest.raises(Validation, match="too much"):
        parsing._zip_xml_from(z, ["word/document.xml"], r"</w:p>")


def test_docling_used_only_when_enabled_and_installed(monkeypatch):
    calls = []
    monkeypatch.setattr(parsing, "docling_available", lambda: True)
    monkeypatch.setattr(parsing, "docling_convert", lambda n, d: calls.append(n) or "# from docling")
    assert parsing.parse_bytes("a.pdf", b"%PDF-", use_docling=True)[0] == "# from docling" and calls == ["a.pdf"]
    calls.clear()
    with pytest.raises(Validation):                                        # disabled: built-in parser runs (and rejects the junk)
        parsing.parse_bytes("a.pdf", b"%PDF-", use_docling=False)
    assert calls == []


def test_docling_failure_falls_back_to_builtin(monkeypatch):
    monkeypatch.setattr(parsing, "docling_available", lambda: True)

    def boom(n, d):
        raise RuntimeError("model download blocked")
    monkeypatch.setattr(parsing, "docling_convert", boom)
    text, _ = parsing.parse_bytes("n.html", b"<p>still works</p>", use_docling=True)
    assert "still works" in text


def test_docling_not_installed_is_reported_not_crashed(monkeypatch):
    monkeypatch.setattr(parsing, "docling_available", lambda: False)
    assert parsing.parse_bytes("n.txt", b"plain", use_docling=True)[0] == "plain"


def test_image_uses_rapidocr_when_docling_is_off_but_rapidocr_is_installed(monkeypatch):
    """P45-07: images fall back to RapidOCR (documents.ocr) when Docling is not enabled/installed."""
    from kai.documents import ocr

    monkeypatch.setattr(ocr, "engine_available", lambda: (True, "rapidocr"))
    monkeypatch.setattr(ocr, "ocr_text", lambda data: "Invoice #42\nTotal: 500")
    text, pages = parsing.parse_bytes("scan.png", b"\x89PNG....", use_docling=False)
    assert text == "Invoice #42\nTotal: 500" and pages is None


def test_image_ocr_failure_is_a_clean_validation_error(monkeypatch):
    from kai.documents import ocr

    monkeypatch.setattr(ocr, "engine_available", lambda: (True, "rapidocr"))

    def boom(data):
        raise RuntimeError("corrupt image")
    monkeypatch.setattr(ocr, "ocr_text", boom)
    with pytest.raises(Validation, match="could not read text"):
        parsing.parse_bytes("scan.png", b"\x89PNG....", use_docling=False)
