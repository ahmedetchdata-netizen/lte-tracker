import pymupdf
import pytest

from qalam import pagetext
from qalam.document import Document, PasswordNeeded, Restricted, parse_pages
from qalam.textengine import TextStyle, fonts

AR = "تم توقيع العقد رقم 4587 بصيغة PDF مع لا إله (قوس) 14% ثم Microsoft Word هنا."


def png(color=(200, 30, 30), alpha=False, w=60, h=40):
    px = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), alpha)
    px.set_rect(px.irect, color + ((128,) if alpha else ()))
    return px.tobytes("png")


@pytest.fixture
def doc(tmp_path):
    d = Document.blank(3)
    d.add_text(0, (40, 40, 555, 200), AR + "\nSecond line of English\nالسطر الثالث هنا", TextStyle(size=14, line_height=1.0))
    d.add_image(0, (100, 300, 220, 380), png())
    yield d
    d.close()


def texts(d, n=0):
    return [ln.text for ln in d.lines(n)]


def reopen(d, tmp_path, pw=""):
    f = str(tmp_path / "x.pdf")
    d.save(f)
    return Document.open(f, pw)


@pytest.mark.parametrize("family", fonts().bundled)
def test_text_round_trips_in_every_bundled_font(family):
    d = Document.blank(1)
    rows = [AR, "السَّلامُ عَلَيْكُم ورحمة الله", "English with عربي بين الكلام inside, fi ffi (ok).", "بمبلغ 12,500.75 جنيه يوم 15/03/2024"]
    d.add_text(0, (40, 40, 580, 300), "\n".join(rows), TextStyle(family, 12))
    assert texts(d) == rows


def test_edit_one_line_keeps_tight_neighbours(doc):
    ln = doc.lines(0)[1]
    doc.replace_lines(0, [ln], "سطر جديد بدل القديم", doc.style_of(ln))
    assert texts(doc) == [AR, "سطر جديد بدل القديم", "السطر الثالث هنا"]
    new = doc.lines(0)[1]
    assert abs(new.baseline - ln.baseline) < 0.5 and abs(new.size - ln.size) < 0.1


def test_edit_keeps_font_position_and_side(doc):
    ln = doc.lines(0)[0]
    doc.replace_lines(0, [ln], "العقد", doc.style_of(ln))
    new = doc.lines(0)[0]
    assert new.font == "NotoSansArabic" or "Noto Sans Arabic" in new.font
    assert abs(new.rect.x1 - ln.rect.x1) < 1.5      # Arabic stays anchored on the right


def test_paragraph_edit_wraps(tmp_path):
    d = Document.blank(1)
    d.add_text(0, (60, 60, 360, 300), "كلمة " * 60, TextStyle(size=13))
    para = pagetext.paragraphs(d.lines(0))
    assert len(para) == 1 and len(para[0]) > 3
    d.replace_lines(0, para[0], "نص " * 90, d.style_of(para[0][0]))
    ls = d.lines(0)
    assert len(ls) > 3 and max(x.rect.x1 for x in ls) < 362 and min(x.rect.x0 for x in ls) > 58


def test_move_keeps_fonts_and_leaves_the_rest(doc):
    old = doc.lines(0)
    doc.move_lines(0, [old[1]], (30, 200))
    new = {x.text: x for x in doc.lines(0)}
    assert set(new) == {x.text for x in old} and len(doc.lines(0)) == 3
    m = new[old[1].text]
    assert abs(m.baseline - old[1].baseline - 200) < 0.5 and abs(m.rect.x0 - old[1].rect.x0 - 30) < 0.5
    assert m.font == old[1].font and len(doc.images(0)) == 1


def test_undo_redo_and_rollback(doc):
    before = texts(doc)
    doc.delete_lines(0, [doc.lines(0)[0]])
    after = texts(doc)
    assert len(after) == 2
    doc.undo()
    assert texts(doc) == before
    doc.redo()
    assert texts(doc) == after
    with pytest.raises(ZeroDivisionError):
        with doc.edit("x"):
            doc.pdf.delete_page(0)
            1 / 0
    assert texts(doc) == after and len(doc) == 3


def test_replace_all(doc):
    assert doc.replace_all("توقيع", "إلغاء") == 1
    assert "إلغاء العقد" in texts(doc)[0]
    assert doc.replace_all("line", "row") == 1
    assert texts(doc)[1] == "Second row of English"


def test_search_is_forgiving(doc):
    for q in ("لا اله", "ثالث", "MICROSOFT", "٤٥٨٧"):
        assert len(pagetext.find(doc.pdf[0], q)) == 1, q
    assert not pagetext.find(doc.pdf[0], "MICROSOFT", exact=True)


def test_images_move_delete_replace(doc, tmp_path):
    doc.add_image(0, (180, 340, 300, 420), png((10, 10, 200), alpha=True))
    a, b = doc.images(0)
    doc.move_image(0, a, (300, 500, 400, 560))
    rects = [tuple(round(v) for v in i["rect"]) for i in doc.images(0)]
    assert (300, 500, 400, 560) in rects and (180, 340, 300, 420) in rects and len(rects) == 2
    f = tmp_path / "n.png"
    f.write_bytes(png((0, 200, 0)))
    doc.replace_image(0, doc.images(0)[0], str(f))
    assert len(doc.images(0)) == 2
    doc.delete_image(0, doc.images(0)[0])
    assert len(doc.images(0)) == 1
    assert len(texts(doc)) == 3


def test_annotations(doc):
    doc.add_markup(0, "highlight", [doc.lines(0)[0].rect], (1, 1, 0), "ملاحظة")
    for k in ("rect", "ellipse", "line", "arrow"):
        doc.add_shape(0, k, [(50, 400), (150, 460)], (1, 0, 0))
    doc.add_shape(0, "ink", [(200, 400), (220, 420), (240, 410)], (0, 0, 1), 2)
    doc.add_shape(0, "polygon", [(300, 400), (320, 440), (350, 410)], (0, 0, 1), 2)
    doc.add_note(0, (400, 50), "تعليق")
    kinds = [a["type"] for a in doc.annots(0)]
    assert len(kinds) == 8
    for a in list(doc.annots(0)):
        cur = next(x for x in doc.annots(0) if x["type"] == a["type"] and abs(x["rect"].x0 - a["rect"].x0) < 0.5)
        doc.move_annot(0, cur["xref"], cur["rect"] + (30, 30, 30, 30))
    assert sorted(a["type"] for a in doc.annots(0)) == sorted(kinds)
    doc.flatten()
    assert not doc.annots(0)


def test_redaction_removes_the_text(doc, tmp_path):
    doc.redact(0, [doc.lines(0)[0].rect])
    d = reopen(doc, tmp_path)
    assert "العقد" not in "".join(texts(d))


def test_rotated_page_can_be_edited(doc):
    doc.rotate([0], 90)
    doc.add_text(0, (100, 100, 400, 200), "بعد الدوران", TextStyle(size=15))
    ln = [x for x in doc.lines(0) if x.text == "بعد الدوران"]
    assert ln and ln[0].horizontal and abs(ln[0].rect.y0 - 100) < 15
    assert doc.size(0)[0] > doc.size(0)[1]


def test_pages(doc, tmp_path):
    doc.add_text(1, (40, 40, 500, 80), "page two", TextStyle("Arimo", 12))
    doc.reorder([1, 0, 2])
    assert texts(doc, 0) == ["page two"]
    doc.duplicate([0])
    assert len(doc) == 4 and texts(doc, 1) == ["page two"]
    doc.insert_blank(0)
    doc.delete_pages([0, 1])
    assert len(doc) == 3 and texts(doc, 0) == ["page two"]
    with pytest.raises(ValueError):
        doc.delete_pages([0, 1, 2])
    f = tmp_path / "a.pdf"
    doc.extract([1, 0], str(f))
    doc.insert_file(str(f), 0, pages="2")
    assert len(doc) == 4 and texts(doc, 0) == ["page two"]
    assert len(doc.split([[0], [1, 2]], str(tmp_path), "s")) == 2
    doc.resize([0], 842, 1191)
    assert round(doc.size(0)[0]) == 842 and texts(doc, 0) == ["page two"]
    doc.crop([0], (0, 0, 400, 300))
    assert doc.size(0) == (400, 300)
    doc.n_up(4, str(tmp_path / "n.pdf"))
    assert len(pymupdf.open(str(tmp_path / "n.pdf"))) == 1


def test_parse_pages():
    assert parse_pages("1-3, 5", 6) == [0, 1, 2, 4]
    assert parse_pages("٢-", 4) == [1, 2, 3]
    assert parse_pages("3-1", 4) == [2, 1, 0]
    assert parse_pages("", 2) == [0, 1]
    for bad in ("0", "7", "a", "1-9"):
        with pytest.raises(ValueError):
            parse_pages(bad, 6)


def test_password(doc, tmp_path):
    doc.protect("سر123", "owner", {"print"})
    f = str(tmp_path / "p.pdf")
    doc.save(f)
    with pytest.raises(PasswordNeeded):
        Document.open(f)
    with pytest.raises(PasswordNeeded):
        Document.open(f, "wrong")
    d = Document.open(f, "سر123")
    assert d.readonly
    with pytest.raises(Restricted):
        d.insert_blank(0)
    d = Document.open(f, "owner")
    assert not d.readonly
    d.unprotect()
    d.save(f)
    assert len(Document.open(f)) == 3


def test_forms_with_arabic(doc, tmp_path):
    doc.add_field(1, (50, 50, 300, 75), "text", "name")
    doc.add_field(1, (50, 90, 65, 105), "checkbox", "ok")
    doc.add_field(1, (50, 120, 200, 140), "combo", "city", ["القاهرة", "الجيزة"])
    ws = {w["name"]: w for w in doc.widgets(1)}
    assert set(ws) == {"name", "ok", "city"}
    blank = doc.pdf[1].get_pixmap(clip=(52, 52, 298, 73)).samples
    doc.fill(1, ws["name"]["xref"], "أحمد محمد")
    doc.fill(1, ws["ok"]["xref"], True)
    assert doc.pdf[1].get_pixmap(clip=(52, 52, 298, 73)).samples != blank
    d = reopen(doc, tmp_path)
    assert {w["name"]: w["value"] for w in d.widgets(1)}["name"] == "أحمد محمد"
    assert len(d) == 3
    d.flatten()
    assert not d.widgets(1) and "أحمد محمد" in "".join(texts(d, 1))


def test_decoration_links_outline(doc, tmp_path):
    doc.watermark([0, 1], "سري للغاية")
    doc.watermark([2], image=png(), opacity=0.3)
    doc.header_footer([0, 1, 2], {"bottom-center": "صفحة {n} من {total}", "top-left": "{date}"}, TextStyle(size=9))
    assert "صفحة 2 من 3" in texts(doc, 1)
    doc.add_link(0, (40, 40, 200, 60), "example.com")
    doc.add_link(0, (40, 80, 200, 90), target=2)
    assert [x.get("uri") for x in doc.links(0)] == ["https://example.com", None]
    doc.delete_link(0, doc.links(0)[0]["xref"])
    assert len(doc.links(0)) == 1
    doc.set_toc([[1, "الأول", 1], [3, "فرعي", 2]])
    d = reopen(doc, tmp_path)
    assert d.toc() == [[1, "الأول", 1], [2, "فرعي", 2]]


def test_attach_metadata_compress_export(doc, tmp_path):
    f = tmp_path / "ملف.txt"
    f.write_text("x")
    doc.attach(str(f))
    (key, name), = doc.attachments()
    assert name == "ملف.txt" and doc.attachment_data(key) == b"x"
    doc.set_metadata(title="عنوان")
    assert doc.pdf.metadata["title"] == "عنوان"
    doc.compress()
    assert texts(doc)[0] == AR
    doc.export_text([0], str(tmp_path / "t.txt"))
    assert AR in (tmp_path / "t.txt").read_text("utf-8-sig")
    doc.export_docx([0, 1], str(tmp_path / "t.docx"))
    import docx
    w = docx.Document(str(tmp_path / "t.docx"))
    assert any(AR in p.text for p in w.paragraphs) and len(w.inline_shapes) == 1
    doc.export_images([0], str(tmp_path), "im", 72, "jpg")
    assert (tmp_path / "im_001.jpg").stat().st_size > 1000
    doc.sanitize()
    assert not doc.attachments() and texts(doc)[0] == AR


def test_unit_follows_its_number_inside_arabic():
    d = Document.blank(1)
    t = "سرعة التحميل 86 Mbps والقدرة 40 Watt والجهاز Huawei 5 جديد"
    d.add_text(0, (60, 70, 535, 200), t, TextStyle("Tajawal", 12))
    assert d.lines(0)[0].text == t
