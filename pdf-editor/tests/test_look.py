"""New words must pass for old ones: same letters, thickness, colour, strength and softness."""
import sys

import numpy as np
import pymupdf
import pytest

from qalam import ocr, pagetext, samefont, scan
from qalam.document import Document
from qalam.textengine import TextStyle, fonts, restyle

sys.path.insert(0, __file__.rsplit("test_look", 1)[0])
from test_ui import app  # noqa: E402,F401


def look(d, r, dpi=250):
    px = d.pdf[0].get_pixmap(dpi=dpi, clip=r, alpha=False, colorspace=pymupdf.csGRAY)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32)


def find(d, word):
    return next((ln, *w) for ln in d.lines(0) for w in pagetext.words(ln) if ln.text[w[0]:w[1]] == word)


def rewritten(d, word, new=None):
    """How alike the page looks after a word was written again."""
    ln, a, b = find(d, word)
    r = pagetext.area(ln, a, b) + (-3, -3, 3, 3)
    before = look(d, r)
    d.replace_words(0, ln, a, b, new or word)
    # glyphs are drawn at quarters of a pixel: a hair's difference in place may show as one
    return samefont.likeness(scan.blur(before, 0.8), scan.blur(look(d, r), 0.8))


STREAM = b"""BT /F 20 Tf 1 0 0 1 50 700 Tm 2 Tr 0.7 w 0 0 1 rg 0 0 1 RG (Heavy) Tj ET q
BT /F 20 Tf 1 0 0 1 50 650 Tm 0 Tr 1.6 Tc (Spaced) Tj ET Q
q BT /F 20 Tf 1 0 0 1 50 600 Tm 0 Tr 70 Tz (Narrow) Tj ET Q
q BT /F 20 Tf 1 0 0.3 1 50 550 Tm 0 Tr (Slanted) Tj ET Q
q 0.62 g BT /F 20 Tf 1 0 0 1 50 500 Tm 0 Tr (Pale) Tj ET Q
q 0.2 0.1 0.4 rg 40 440 200 30 re f 1 g BT /F 20 Tf 1 0 0 1 50 450 Tm 0 Tr (White) Tj ET Q
q /G gs 0 g BT /F 20 Tf 1 0 0 1 50 400 Tm 0 Tr (Faint) Tj ET Q
BT 0 Tr 0 g /F 20 Tf 1 0 0 1 50 300 Tm (abcdefghijklmnopqrstuvwxyzHSNPWF) Tj ET"""


@pytest.fixture
def odd(tmp_path):
    """Words set in every unusual way, in a font by a name nobody has."""
    d = pymupdf.open()
    p = d.new_page()
    p.insert_font("F", fontfile=fonts().families["Tajawal"][False, False][0])
    p.insert_text((50, 50), "x", fontname="F")
    text = STREAM
    font = pymupdf.Font(fontfile=fonts().families["Tajawal"][False, False][0])
    import re
    text = re.sub(rb"\((\w+)\)", lambda m: b"<" + b"".join(b"%04x" % font.has_glyph(c) for c in m[1]) + b">", text)
    d.update_stream(p.get_contents()[0], text)
    kind, at = d.xref_get_key(p.xref, "Resources")
    d.xref_set_key(int(at.split()[0]) if kind == "xref" else p.xref, "ExtGState" if kind == "xref" else "Resources/ExtGState", "<</G<</ca 0.35>>>>")
    for x in range(1, d.xref_length()):
        if d.xref_get_key(x, "BaseFont")[0] == "name":
            d.xref_set_key(x, "BaseFont", "/QQQQQQ+Zorkon")
        if d.xref_get_key(x, "FontName")[0] == "name":
            d.xref_set_key(x, "FontName", "/QQQQQQ+Zorkon")
    f = str(tmp_path / "odd.pdf")
    d.save(f)
    return f


@pytest.mark.parametrize("word", ["Heavy", "Spaced", "Narrow", "Slanted", "Pale", "White", "Faint"])
def test_odd_type(app, odd, word):
    d = Document.open(odd)
    ln, a, b = find(d, word)
    st = d.word_style(ln, a, b, 0)
    assert st.exact.face and st.size == pytest.approx(20, abs=0.3)
    assert rewritten(d, word) > 0.95
    ln, a, b = find(d, word)
    d.replace_words(0, ln, a, b, word[::-1].lower())       # and with other letters, the same manner
    ln, a, b = find(d, word[::-1].lower())
    now = d.word_style(ln, a, b, 0)
    assert ln.font == "Zorkon"      # and the next change finds the same letters again
    for key in ("stretch", "spacing", "slant", "stroke"):
        assert getattr(now.exact, key) == pytest.approx(getattr(st.exact, key), abs=0.02), key
    assert now.color == pytest.approx(st.color, abs=0.01) and now.opacity == pytest.approx(st.opacity, abs=0.02)


def test_letters_the_file_does_not_have(app, odd):
    """Then the most similar font writes them, in the same size."""
    d = Document.open(odd)
    ln, a, b = find(d, "Pale")
    d.replace_words(0, ln, a, b, "KRUGQ")
    ln, a, b = find(d, "KRUGQ")
    assert "Tajawal" in ln.font and ln.size == pytest.approx(20, abs=1.2)


def test_two_weights_by_one_name(app, tmp_path):
    """Variable fonts are often cut into parts that all go by the name of the regular."""
    d = Document.blank(1)
    d.add_text(0, (60, 80, 540, 110), "Payment total", TextStyle("Cairo", 14))
    d.add_text(0, (60, 120, 540, 150), "Payment notes", TextStyle("Cairo", 14, bold=True))
    for x in range(1, d.pdf.xref_length()):
        for key in ("BaseFont", "FontName"):
            got = d.pdf.xref_get_key(x, key)
            if "Bold" in got[1]:
                d.pdf.xref_set_key(x, key, got[1].replace("-Bold", ""))
    d.version += 1
    ln, a, b = find(d, "notes")
    d.replace_words(0, ln, a, b, "meal")        # its l is only in the regular part
    faces = d.__dict__["_borrowed"].values()
    assert len(faces) == 2 and not any(f.kin for f in faces)


def test_arabic_letters_of_the_file(app, tmp_path):
    d = Document.blank(1)
    d.add_text(0, (60, 80, 540, 110), "يلتزم الطرف الأول بالسداد خلال سنة ميلادية", TextStyle("Noto Naskh Arabic", 14))
    d.add_text(0, (60, 120, 540, 150), "تسليم المبلغ للطرف الثاني قبل الاستلام", TextStyle("Noto Naskh Arabic", 14))
    for word in ("الأول", "ميلادية", "المبلغ", "الاستلام"):
        assert rewritten(d, word) > 0.95
    ln, a, b = find(d, "سنة")
    st = d.word_style(ln, a, b, 0)
    samefont.learn_more(st.exact.face, d.pdf, 0, "الثاني", d.__dict__["_borrowed"])      # from the other line
    assert st.exact.face.writes("الثاني") and not st.exact.face.writes("ظلام")
    assert not st.exact.face.writes("نلا") or ("ل", True, "la") in st.exact.face.known      # never a lam and an alef side by side


def test_another_font_drops_the_borrowed_one(app, odd):
    d = Document.open(odd)
    st = d.word_style(*find(d, "Pale"), 0)
    assert restyle(st, size=30).exact is st.exact and restyle(st, family="Cairo").exact is None


# ------------------------------------------------------------ scans


def steep(a):
    return float(np.percentile(np.abs(np.diff(a, axis=1)), 99))


def printed(folder, soft, ink, grain):
    """A scan with edges this soft, ink this dark (0 to 255) and paper this grainy."""
    src = Document.blank(1)
    text = "The payment for March was received late", "Total amount 4870 pounds", "Second notice before the final date"
    for i, t in enumerate(text):
        src.add_text(0, (60, 80 + 40 * i, 540, 115 + 40 * i), t, TextStyle("Arimo", 14))
    px = src.pdf[0].get_pixmap(dpi=200, alpha=False, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32) / 255
    a = scan.blur(np.pad(a, 9, constant_values=1), soft)[9:-9, 9:-9]
    a = ink + a * (236 - ink) + scan.blur(np.random.default_rng(1).normal(0, grain * 1.7, a.shape).astype(np.float32), 0.5)
    f = folder / "s.png"
    f.write_bytes(scan.to_png(np.dstack([np.clip(a, 0, 255).astype(np.uint8)] * 3)))
    d = Document.blank(0)
    d._append_images([str(f)])
    d.apply_ocr(0, ocr.read_page(scan.to_array(d.pdf[0].get_pixmap(dpi=250, alpha=False).tobytes("png"))))
    return d


@pytest.mark.parametrize("soft,ink,grain", [(0.4, 20, 2), (1.6, 95, 5), (2.4, 60, 9)])
def test_scan_keeps_its_ink(app, tmp_path, soft, ink, grain):
    d = printed(tmp_path, soft, ink, grain)
    words = [w for w in ("received", "4870", "notice") if any(w in ln.text.split() for ln in d.lines(0))]
    assert len(words) > (1 if grain > 6 else 2)       # reading is tested elsewhere
    for word in words:
        ln, p, q = find(d, word)
        r = pagetext.area(ln, p, q) + (-3, -2, 3, 2)
        was = look(d, r)
        d.replace_words(0, ln, p, q, word)
        now = look(d, r)
        assert samefont.likeness(scan.blur(was, 1), scan.blur(now, 1)) > 0.85, word
        assert 0.7 < steep(now) / steep(was) < 1.4, (word, steep(was), steep(now))          # as sharp as before
        assert abs(np.percentile(now, 2) - np.percentile(was, 2)) < 22, word                # as dark
        assert 0.8 < (240 - now).clip(0).sum() / (240 - was).clip(0).sum() < 1.25, word     # as much ink
        edge = [x[:3].std() for x in (was, now)]
        assert 0.5 < (edge[1] + 1) / (edge[0] + 1) < 1.8, word                              # the same paper
    assert find(d, words[0])[0].hidden        # part of the picture, and still text
