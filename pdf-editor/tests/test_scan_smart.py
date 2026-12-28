import numpy as np
import pymupdf
from PySide6.QtGui import QGuiApplication, QImage

from qalam import ocr, pagetext, scan, smart
from qalam.document import Document
from qalam.textengine import TextStyle

app = QGuiApplication.instance() or QGuiApplication([])
TEXT = "السيد المدير العام للشركة تحية طيبة وبعد\nتم توقيع العقد رقم 4587 بتاريخ 15/03/2024\nPayment is due within 30 days\nبرجاء إرسال الملف قبل نهاية الأسبوع"


def scan_doc(tmp_path, tilt=0.0, shade=False):
    d = Document.blank(1)
    d.add_text(0, (70, 80, 520, 400), TEXT, TextStyle("Noto Naskh Arabic", 17, line_height=2))
    a = scan.to_array(d.pdf[0].get_pixmap(dpi=200, alpha=False).tobytes("png"))[..., :3].astype(float)
    if tilt:
        from PySide6.QtGui import QTransform
        img = QImage.fromData(scan.to_png(a)).transformed(QTransform().rotate(tilt))
        a = scan.to_array(scan.image_bytes(img))
        a = np.where(a[..., 3:] < 255, 255, a[..., :3]).astype(float)
    if shade:
        a *= np.linspace(0.45, 1, a.shape[1])[None, :, None]
    f = tmp_path / "s.png"
    f.write_bytes(scan.to_png(a))
    return Document.open(str(f))


def test_ocr_layer_is_searchable_and_editable(tmp_path):
    d = scan_doc(tmp_path)
    assert smart.scanned(d.pdf[0]) and not d.has_text(0)
    f = tmp_path / "p.png"
    d.pdf[0].get_pixmap(dpi=250).save(str(f))
    r = ocr.recognize(str(f))
    assert "تم توقيع العقد رقم 4587 بتاريخ 15/03/2024" in r.text and "Payment is due within 30 days" in r.text
    virtual = pagetext.from_ocr(r, d.pdf[0].rect)
    d.apply_ocr(0, r)
    real = d.lines(0)
    assert [x.text for x in real] == [x.text for x in virtual] and all(x.hidden for x in real)
    assert max(abs(a.rect.x0 - b.rect.x0) + abs(a.baseline - b.baseline) for a, b in zip(real, virtual)) < 6
    ln = next(x for x in real if "4587" in x.text)
    d.replace_lines(0, [ln], "تم إلغاء العقد رقم 99", d.style_of(ln))
    assert any(x.text == "تم إلغاء العقد رقم 99" and not x.hidden for x in d.lines(0))
    d.apply_ocr(0, r)      # a second run replaces the first layer
    assert sum("Payment" in x.text for x in d.lines(0)) == 1


def test_clean_scan_straightens_and_whitens(tmp_path):
    d = scan_doc(tmp_path, tilt=2.5, shade=True)
    g = scan.luminance(scan.to_array(d.pdf[0].get_pixmap(dpi=72).tobytes("png")).astype(float))
    assert scan.uneven(g) and abs(scan.skew_angle(g) - 2.5) < 0.6
    d.clean_scan([0])
    g = scan.luminance(scan.to_array(d.pdf[0].get_pixmap(dpi=72).tobytes("png")).astype(float))
    assert abs(scan.skew_angle(g)) < 0.5 and np.percentile(g, 20) > 235


def test_signature_background_is_removed():
    a = np.full((200, 400, 3), 190.0) * np.linspace(0.7, 1, 400)[None, :, None]
    a[90:100, 100:300] = (30, 40, 140)
    out = scan.to_array(scan.cut_background(scan.to_png(a)))
    assert out.shape[1] < 240 and out[..., 3].max() == 255
    assert out[0, 0, 3] == 0 and out[out.shape[0] // 2, out.shape[1] // 2, 2] > 100


def test_sensitive_data():
    d = Document.blank(1)
    d.add_text(0, (40, 40, 560, 400), "\n".join([
        "الرقم القومي 29801011234567 والموبايل 01012345678", "email me at a.b@example.com now",
        "بطاقة 4111 1111 1111 1111 وفاتورة 4587", "IBAN EG380019000500000000263180002", "+20 100 123 4567",
        "رقم عادي 12345678901234"]), TextStyle(size=12))
    got = {(f.kind, f.text) for f in smart.sensitive(d.lines(0), 0)}
    assert got == {("id", "29801011234567"), ("phone", "01012345678"), ("email", "a.b@example.com"),
                   ("card", "4111 1111 1111 1111"), ("iban", "EG380019000500000000263180002"), ("phone", "+20 100 123 4567")}


def test_table_and_blank(tmp_path):
    d = Document.blank(2)
    rows = [["الصنف", "الكمية", "السعر"], ["قلم", "10", "25"], ["كراسة كبيرة", "3", "40"]]
    for i, r in enumerate(rows):
        for j, t in enumerate(r):
            d.add_text(0, (400 - 150 * j, 50 + 25 * i, 500 - 150 * j, 75 + 25 * i), t, TextStyle(size=12, align="right"))
    assert smart.as_table(d.lines(0), pymupdf.Rect(0, 0, 600, 200)) == rows
    assert not smart.blank(d.pdf[0]) and smart.blank(d.pdf[1])


def test_image_tools():
    d = Document.blank(1)
    a = np.full((100, 200, 3), 255)
    a[40:60, 50:150] = 0
    d.add_image(0, (100, 100, 300, 200), scan.to_png(a))
    d.rotate_image(0, d.images(0)[0])
    r = d.images(0)[0]["rect"]
    assert round(r.width) == 100 and round(r.height) == 200
    d.crop_image(0, d.images(0)[0], (150, 50, 200, 150))
    assert round(d.images(0)[0]["rect"].width) == 50
    d.cut_background(0, d.images(0)[0])
    assert len(d.images(0)) == 1
    assert d.history()[1] == 4
    d.jump(1)
    assert round(d.images(0)[0]["rect"].width) == 200
    d.jump(4)
    assert d.history()[1] == 4 and d.original() is not None
