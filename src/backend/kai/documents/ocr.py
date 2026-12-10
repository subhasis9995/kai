"""Scanned forms (A-DOC3): find the blanks on a scanned page and stamp text into them.

The OCR engine is optional (RapidOCR if installed). The geometry is engine-independent: `detect_blanks` works from
word boxes, `overlay_fill` stamps text onto a copy of the PDF at PDF-point positions. The user confirms positions in
the viewer before anything is saved."""
import io
import logging
import re

from ..errors import SandboxUnavailable, Validation

log = logging.getLogger("kai.documents.ocr")
BLANK = re.compile(r"^[_\-.·…]{3,}$")


def engine_available() -> tuple[bool, str]:
    try:
        import rapidocr_onnxruntime  # noqa: F401, PLC0415 - optional dep; only checked when OCR is used
        return True, "rapidocr"
    except ImportError:
        return False, "Install RapidOCR (pip install rapidocr-onnxruntime) to read scanned forms"


def ocr_words(png: bytes) -> list[dict]:
    """[{text, box:[x0,y0,x1,y1] in image pixels}] from the installed engine."""
    ok, why = engine_available()
    if not ok:
        raise SandboxUnavailable("no OCR engine is installed", why)
    from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415 - optional dep, heavy: only OCR calls need it
    result, _ = RapidOCR()(png)
    out = []
    for quad, text, conf in result or []:
        xs, ys = [p[0] for p in quad], [p[1] for p in quad]
        out.append({"text": text, "box": [min(xs), min(ys), max(xs), max(ys)], "conf": float(conf)})
    return out


def ocr_text(data: bytes) -> str:
    """Plain read-order text from an image (photo, screenshot, scan) via the installed OCR engine (P45-07: image
    attachments in chat). Raises SandboxUnavailable if no engine is installed; callers usually check
    `engine_available()` first for a friendlier message."""
    words = ocr_words(data)
    return "\n".join(" ".join(w["text"] for w in row) for row in _lines(words)) if words else ""


def _lines(words: list[dict], tol: float = 0.6) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["box"][1] + w["box"][3]) / 2):
        cy, h = (w["box"][1] + w["box"][3]) / 2, max(1.0, w["box"][3] - w["box"][1])
        for r in rows:
            ry = sum((x["box"][1] + x["box"][3]) / 2 for x in r) / len(r)
            if abs(ry - cy) <= h * tol:
                r.append(w)
                break
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w["box"][0]) for r in rows]


def detect_blanks(words: list[dict], img_w: float, img_h: float, page_w: float, page_h: float, page: int = 0) -> list[dict]:
    """Fields = a label followed by a blank ('Name: ____' or 'Name: <space>'). Returns PDF-point boxes (origin bottom-left)."""
    sx, sy = page_w / img_w, page_h / img_h
    fields, seen = [], {}
    for line in _lines(words):
        for i, w in enumerate(line):
            label_words, blank = [], None
            if BLANK.match(w["text"].strip()) and i > 0:
                blank, label_words = w, [x for x in line[:i] if not BLANK.match(x["text"].strip())][-4:]
            elif w["text"].rstrip().endswith(":") and i == len(line) - 1:
                x0 = w["box"][2] + 6
                blank = {"box": [x0, w["box"][1], min(img_w - 20, x0 + (w["box"][2] - w["box"][0]) * 6), w["box"][3]]}
                label_words = line[max(0, i - 3): i + 1]
            elif w["text"].rstrip().endswith(":") and i + 1 < len(line) and line[i + 1]["box"][0] - w["box"][2] > 40:
                blank = {"box": [w["box"][2] + 6, w["box"][1], line[i + 1]["box"][0] - 6, w["box"][3]]}
                label_words = line[max(0, i - 3): i + 1]
            if blank is None or not label_words:
                continue
            label = re.sub(r"[:_\s]+$", "", " ".join(x["text"] for x in label_words)).strip()
            key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or f"field_{len(fields) + 1}"
            n = seen.get(key, 0)
            seen[key] = n + 1
            b = blank["box"]
            fields.append({"name": key if not n else f"{key}_{n + 1}", "label": label, "type": "text", "page": page,
                           "rect": [round(b[0] * sx, 1), round(page_h - b[3] * sy, 1), round(b[2] * sx, 1), round(page_h - b[1] * sy, 1)],
                           "source": "ocr"})
    return fields


def overlay_fill(data: bytes, placements: list[dict]) -> bytes:
    """placements: [{page, rect:[x0,y0,x1,y1] in PDF points, text}] -> new PDF with the text stamped inside each rect."""
    from pypdf import PdfReader, PdfWriter  # noqa: PLC0415 - only the fill-form path needs these
    from reportlab.pdfgen import canvas  # noqa: PLC0415 - optional dep; only the fill-form path needs it
    if not placements:
        raise Validation("nothing to write")
    r = PdfReader(io.BytesIO(data))
    w = PdfWriter(clone_from=r)
    by_page: dict[int, list[dict]] = {}
    for p in placements:
        if not 0 <= int(p["page"]) < len(r.pages):
            raise Validation(f"page {int(p['page']) + 1} does not exist")
        by_page.setdefault(int(p["page"]), []).append(p)
    for pi, items in by_page.items():
        pg = w.pages[pi]
        pw, ph = float(pg.mediabox.width), float(pg.mediabox.height)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(pw, ph))
        for it in items:
            x0, y0, x1, y1 = [float(v) for v in it["rect"]]
            size = max(6.0, min(12.0, (y1 - y0) * 0.75))
            c.setFont("Helvetica", size)
            text = str(it["text"])[:200]
            while size > 6 and c.stringWidth(text, "Helvetica", size) > (x1 - x0):
                size -= 0.5
                c.setFont("Helvetica", size)
            c.drawString(x0 + 2, y0 + (y1 - y0 - size) / 2 + 1.5, text)
        c.save()
        overlay = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
        pg.merge_page(overlay)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
