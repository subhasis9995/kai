"""PDF forms (A-DOC2): inspect the fillable fields and fill a COPY. Unsupported fields are listed, never skipped silently.

The original document is never modified. After filling, the copy is re-read and every value is verified."""
import io
import logging

from pypdf import PdfReader, PdfWriter

from ..errors import Validation

log = logging.getLogger("kai.documents.pdf")
FF_READONLY, FF_REQUIRED = 1, 2
FF_MULTILINE, FF_RADIO, FF_PUSH, FF_COMBO = 1 << 12, 1 << 15, 1 << 16, 1 << 17
TRUE = {"true", "yes", "on", "1", "y", "checked", "x"}


def _open(data: bytes) -> PdfReader:
    try:
        r = PdfReader(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001 - pypdf raises many types for corrupt files
        raise Validation("this PDF could not be read", str(e)[:100]) from e
    if r.is_encrypted:
        raise Validation("this PDF is password protected")
    return r


def _qualified(annot) -> str:
    parts, node = [], annot
    while node is not None:
        t = node.get("/T")
        if t is not None:
            parts.append(str(t))
        node = node.get("/Parent")
        node = node.get_object() if node is not None else None
    return ".".join(reversed(parts))


def _widgets(reader: PdfReader) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for pi, page in enumerate(reader.pages):
        for a in page.get("/Annots") or []:
            a = a.get_object()
            if a.get("/Subtype") != "/Widget":
                continue
            r = [float(x) for x in a.get("/Rect", [0, 0, 0, 0])]
            out.setdefault(_qualified(a), []).append({"page": pi, "rect": [min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3])]})
    return out


def _flags(f) -> int:
    return int(f.get("/Ff", 0) or 0)


def _kind(f) -> str:
    ft, ff = str(f.get("/FT", "")), _flags(f)
    if ft == "/Tx":
        return "text"
    if ft == "/Btn":
        return "button" if ff & FF_PUSH else "radio" if ff & FF_RADIO else "checkbox"
    if ft == "/Ch":
        return "dropdown" if ff & FF_COMBO else "list"
    if ft == "/Sig":
        return "signature"
    return "unknown"


def _options(f) -> list[dict]:
    out = []
    for o in f.get("/Opt", []) or []:
        if isinstance(o, list) and len(o) == 2:
            out.append({"value": str(o[0]), "label": str(o[1])})
        else:
            out.append({"value": str(o), "label": str(o)})
    return out


def _states(f) -> list[str]:
    return [str(s).lstrip("/") for s in (f.get("/_States_") or [])]


def _value(f):
    v = f.get("/V")
    if v is None:
        return None
    return str(v).lstrip("/") if str(f.get("/FT")) == "/Btn" else str(v)


def inspect(data: bytes) -> dict:
    r = _open(data)
    fields, widgets = [], _widgets(r)
    for name, f in (r.get_fields() or {}).items():
        kind = _kind(f)
        info = {"name": name, "type": kind, "value": _value(f), "required": bool(_flags(f) & FF_REQUIRED),
                "readonly": bool(_flags(f) & FF_READONLY), "fillable": kind not in ("signature", "button", "unknown")}
        if kind in ("dropdown", "list"):
            info["options"] = _options(f)
        elif kind == "radio":
            info["options"] = [{"value": s, "label": s} for s in _states(f) if s != "Off"]
        elif kind == "checkbox":
            info["on_state"] = next((s for s in _states(f) if s != "Off"), "Yes")
        w = widgets.get(name, [])
        info["page"], info["rects"] = (w[0]["page"] if w else None), [x["rect"] for x in w]
        fields.append(info)
    text = "\n".join((p.extract_text() or "") for p in r.pages)[:3000]
    sizes = [[float(p.mediabox.width), float(p.mediabox.height)] for p in r.pages]
    return {"pages": len(r.pages), "page_sizes": sizes, "fields": fields, "text_preview": text,
            "scanned": not fields and len(text.strip()) < 20}


def _norm(kind: str, f, raw):
    if kind == "text":
        return str(raw)
    if kind == "checkbox":
        on = next((s for s in _states(f) if s != "Off"), "Yes")
        yes = raw if isinstance(raw, bool) else str(raw).strip().lower() in TRUE
        return "/" + on if yes else "/Off"
    if kind == "radio":
        states = _states(f)
        for s in states:
            if s != "Off" and s.lower() == str(raw).strip().lower():
                return "/" + s
        raise Validation(f"'{raw}' is not one of the choices", "Choose one of: " + ", ".join(s for s in states if s != "Off"))
    if kind in ("dropdown", "list"):
        for o in _options(f):
            if str(raw).strip().lower() in (o["value"].lower(), o["label"].lower()):
                return o["value"]
        raise Validation(f"'{raw}' is not one of the choices", "Choose one of: " + ", ".join(o["label"] for o in _options(f)))
    raise Validation("this field type cannot be filled automatically")


def fill(data: bytes, values: dict, *, strict=True) -> tuple[bytes, dict]:
    """Return (filled copy, report). report: filled[], skipped[{name,reason}], unknown[], verified[]."""
    r = _open(data)
    fields = r.get_fields() or {}
    if not fields:
        raise Validation("this PDF has no fillable fields", "It may be a scan: use the OCR fill instead")
    unknown = [k for k in values if k not in fields]
    if unknown and strict:
        raise Validation("unknown field(s): " + ", ".join(unknown), "Fields: " + ", ".join(list(fields)[:20]))
    w = PdfWriter(clone_from=r)
    todo, report = {}, {"filled": [], "skipped": [], "unknown": unknown, "verified": []}
    for name, raw in values.items():
        if name in unknown:
            continue
        f = fields[name]
        kind = _kind(f)
        if kind in ("signature", "button", "unknown") or (_flags(f) & FF_READONLY):
            report["skipped"].append({"name": name, "reason": f"read-only or not fillable automatically ({kind})"})
            continue
        todo[name] = _norm(kind, f, raw)
    for page in w.pages:
        if not page.get("/Annots"):
            continue     # pages without widgets: nothing to update (and pypdf would log a warning)
        try:
            w.update_page_form_field_values(page, todo, auto_regenerate=False)
        except Exception as e:  # noqa: BLE001 - pypdf internals on odd forms
            raise Validation("could not write the form values", str(e)[:100]) from e
    w.set_need_appearances_writer(True)
    buf = io.BytesIO()
    w.write(buf)
    out = buf.getvalue()
    back = _open(out).get_fields() or {}
    for name, want in todo.items():
        got = back.get(name, {}).get("/V")
        if got is not None and str(got).lstrip("/") == str(want).lstrip("/"):
            report["verified"].append(name)
            report["filled"].append(name)
        else:
            report["skipped"].append({"name": name, "reason": "value did not persist"})
    return out, report


def page_png(data: bytes, page: int, scale: float = 1.5) -> bytes:
    """Render one page to PNG for the viewer."""
    import pypdfium2 as pdfium  # noqa: PLC0415 - only the viewer needs the renderer; forms fill/inspect never load it
    try:
        doc = pdfium.PdfDocument(data)
    except Exception as e:  # noqa: BLE001
        raise Validation("this PDF could not be rendered", str(e)[:100]) from e
    if page < 0 or page >= len(doc):
        raise Validation(f"page {page + 1} does not exist")
    img = doc[page].render(scale=max(0.5, min(scale, 4.0))).to_pil()
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
