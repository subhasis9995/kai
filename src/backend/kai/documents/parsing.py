"""File -> text for chat attachments and the document store.

Docling (optional, heavy: pulls in torch) is used when it is installed AND enabled; every format also has a small built-in
parser so nothing depends on it. Parsers return plain text; nothing in a file is ever executed.

Images (P45-07) go through Docling if enabled, else RapidOCR (`documents.ocr`) if installed; if neither is
available they raise a clear, actionable error rather than silently returning no text."""
import importlib.util
import io
import logging
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from ..errors import Validation

log = logging.getLogger("kai.documents.parsing")
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".ts", ".tsx", ".yaml", ".yml", ".toml", ".xml", ".ini", ".sql"}
OFFICE_EXT = {".pdf", ".docx", ".xlsx", ".pptx", ".html", ".htm"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
SUPPORTED = TEXT_EXT | OFFICE_EXT | IMAGE_EXT
XML_TAG = re.compile(r"<[^>]+>")


def docling_available() -> bool:
    try:
        return importlib.util.find_spec("docling") is not None
    except Exception:  # noqa: BLE001
        return False


def docling_convert(name: str, data: bytes) -> str:
    """Markdown via Docling. Raises if Docling is missing or fails; callers fall back to the built-in parser."""
    from docling.document_converter import DocumentConverter  # noqa: PLC0415 - optional/heavy (pulls in torch); type: ignore[import-not-found]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / Path(name).name
        p.write_bytes(data)
        return DocumentConverter().convert(str(p)).document.export_to_markdown()


class _Html(HTMLParser):
    SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _zip_xml_from(z: zipfile.ZipFile, members: list[str], para: str) -> str:
    if sum(i.file_size for i in z.infolist()) > 200 * 1024 ** 2:      # zip-bomb guard: check the declared sizes before reading
        raise Validation("this file expands to too much data")
    parts = []
    for m in members:
        if m in z.namelist():
            xml = z.read(m).decode("utf-8", "replace")
            parts.append(XML_TAG.sub("", re.sub(para, "\n", xml)))
    return "\n".join(parts)


def _zip_xml(data: bytes, members: list[str], para: str) -> str:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise Validation("this file is not a valid Office document") from e
    return _zip_xml_from(z, members, para)


def _office(ext: str, data: bytes) -> tuple[str, int | None]:
    if ext == ".docx":
        return _zip_xml(data, ["word/document.xml"], r"</w:p>"), None
    if ext == ".xlsx":
        return _zip_xml(data, ["xl/sharedStrings.xml"], r"</si>"), None
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile as e:
        raise Validation("this file is not a valid Office document") from e
    slides = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n))
    return _zip_xml(data, slides, r"</a:p>"), len(slides) or None


def _pdf(data: bytes) -> tuple[str, int | None]:
    from pypdf import PdfReader  # noqa: PLC0415 - keeps pypdf off the import path for pure-text attachments
    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            raise Validation("this PDF is password protected")
        return "\n".join((p.extract_text() or "") for p in r.pages), len(r.pages)
    except Validation:
        raise
    except Exception as e:  # noqa: BLE001 - pypdf raises many types for corrupt files
        raise Validation("this PDF could not be read", str(e)[:100]) from e


def parse_pages(name: str, data: bytes) -> list[tuple[int, str]]:
    """[(page, text)] - real pages for PDFs (so answers can cite them), one page for everything else."""
    if Path(name).suffix.lower() == ".pdf":
        from pypdf import PdfReader  # noqa: PLC0415
        try:
            r = PdfReader(io.BytesIO(data))
            if r.is_encrypted:
                raise Validation("this PDF is password protected")
            return [(i, p.extract_text() or "") for i, p in enumerate(r.pages, 1)]
        except Validation:
            raise
        except Exception as e:  # noqa: BLE001
            raise Validation("this PDF could not be read", str(e)[:100]) from e
    return [(1, parse_bytes(name, data)[0])]


def parse_bytes(name: str, data: bytes, *, use_docling: bool = False) -> tuple[str, int | None]:
    ext = Path(name).suffix.lower()
    if ext not in SUPPORTED:
        raise Validation(f"file type {ext or '(none)'} is not supported", "Try PDF, DOCX, XLSX, PPTX, HTML, CSV, TXT, MD or JSON")
    if use_docling and ext in OFFICE_EXT | IMAGE_EXT and docling_available():
        try:
            return docling_convert(name, data), None
        except Exception:  # noqa: BLE001 - fall back to the built-in parser
            log.warning("docling failed for %s; using the built-in parser", name, exc_info=True)
    if ext in TEXT_EXT:
        return data.decode("utf-8", errors="replace"), None
    if ext == ".pdf":
        return _pdf(data)
    if ext in (".html", ".htm"):
        p = _Html()
        p.feed(data.decode("utf-8", errors="replace"))
        return "".join(p.out), None
    if ext in IMAGE_EXT:
        from . import ocr  # noqa: PLC0415 - optional/heavy engine; only image attachments need it
        ok, _why = ocr.engine_available()
        if not ok:
            raise Validation("images need OCR", "Enable Docling in Settings, or install RapidOCR (pip install rapidocr-onnxruntime)")
        try:
            return ocr.ocr_text(data), None
        except Exception as e:  # noqa: BLE001 - a bad/corrupt image must not crash the attachment upload
            raise Validation("could not read text from this image", str(e)[:100]) from e
    return _office(ext, data)
