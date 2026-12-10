import io

import pytest

pytest.importorskip("reportlab")
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from kai.documents import pdf
from kai.errors import Validation


def make_form() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawString(72, 740, "Field Trip Permission Slip")
    f = c.acroForm
    f.textfield(name="student_name", tooltip="Student", x=72, y=690, width=200, height=20, borderStyle="inset")
    f.textfield(name="date", x=72, y=650, width=100, height=20)
    f.checkbox(name="permission", x=72, y=610, size=16, buttonStyle="check")
    f.radio(name="transport", value="bus", x=72, y=570, size=14, selected=False)
    f.radio(name="transport", value="car", x=120, y=570, size=14, selected=False)
    f.choice(name="grade", value="3", options=[("Grade 3", "3"), ("Grade 4", "4"), ("Grade 5", "5")], x=72, y=520, width=100,
             height=20, fieldFlags="combo")
    c.showPage()
    c.drawString(72, 740, "Page two, no fields")
    c.showPage()
    c.save()
    return buf.getvalue()


def make_plain() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.drawString(72, 700, "Just a letter, no form")
    c.save()
    return buf.getvalue()


def by_name(data):
    return {f["name"]: f for f in pdf.inspect(data)["fields"]}


def test_inspect_lists_fields_types_options_and_rects():
    info = pdf.inspect(make_form())
    by = {f["name"]: f for f in info["fields"]}
    assert info["pages"] == 2 and not info["scanned"] and "Permission Slip" in info["text_preview"]
    assert by["student_name"]["type"] == "text" and by["student_name"]["page"] == 0 and len(by["student_name"]["rects"]) == 1
    assert by["permission"]["type"] == "checkbox" and by["permission"]["fillable"]
    assert by["transport"]["type"] == "radio" and {o["value"] for o in by["transport"]["options"]} == {"bus", "car"}
    assert by["grade"]["type"] == "dropdown" and [o["label"] for o in by["grade"]["options"]] == ["Grade 3", "Grade 4", "Grade 5"]
    r = by["student_name"]["rects"][0]
    assert r[2] > r[0] and r[3] > r[1]


def test_fill_all_types_verify_and_leave_original_untouched():
    src = make_form()
    out, rep = pdf.fill(src, {"student_name": "Ada Lovelace", "date": "2026-09-30", "permission": True, "transport": "Bus", "grade": "Grade 4"})
    assert set(rep["filled"]) == {"student_name", "date", "permission", "transport", "grade"} and rep["skipped"] == [] and rep["unknown"] == []
    back = by_name(out)
    assert back["student_name"]["value"] == "Ada Lovelace" and back["permission"]["value"] not in (None, "Off")
    assert back["transport"]["value"] == "bus" and back["grade"]["value"] == "4"
    assert by_name(src)["student_name"]["value"] in (None, "")          # the original stays blank
    assert out != src and out.startswith(b"%PDF-")


def test_checkbox_false_and_string_truthiness():
    out, _ = pdf.fill(make_form(), {"permission": "no"})
    assert by_name(out)["permission"]["value"] in ("Off", None)
    out, _ = pdf.fill(make_form(), {"permission": "Yes"})
    assert by_name(out)["permission"]["value"] not in ("Off", None)


def test_bad_choices_and_unknown_fields_are_typed_errors_with_hints():
    with pytest.raises(Validation) as e:
        pdf.fill(make_form(), {"transport": "rocket"})
    assert "bus" in e.value.hint
    with pytest.raises(Validation) as e:
        pdf.fill(make_form(), {"grade": "Grade 9"})
    assert "Grade 3" in e.value.hint
    with pytest.raises(Validation) as e:
        pdf.fill(make_form(), {"nmae": "typo"})
    assert "nmae" in e.value.message and "student_name" in e.value.hint
    out, rep = pdf.fill(make_form(), {"nmae": "typo", "date": "x"}, strict=False)
    assert rep["unknown"] == ["nmae"] and rep["filled"] == ["date"]


def test_no_fields_and_corrupt_and_encrypted():
    info = pdf.inspect(make_plain())
    assert info["fields"] == [] and not info["scanned"]
    with pytest.raises(Validation):
        pdf.fill(make_plain(), {"x": "y"})
    with pytest.raises(Validation):
        pdf.inspect(b"%PDF-1.4 garbage")
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(make_form())))
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(Validation):
        pdf.inspect(buf.getvalue())


def test_page_render_png_and_bounds():
    png = pdf.page_png(make_form(), 0)
    assert png[:4] == b"\x89PNG" and len(png) > 2000
    with pytest.raises(Validation):
        pdf.page_png(make_form(), 5)
