"""A photograph of a screen with tables on it: each leans its own way, the lines are faint and bend, the
heads are light letters on a grey made of dots, and the light falls off to one side."""
import sys

import numpy as np
import pymupdf
import pytest
from PySide6.QtGui import QTransform

from qalam import ocr, ocrtable, pagetext, scan
from qalam.document import Document
from qalam.textengine import TextStyle

sys.path.insert(0, __file__.rsplit("test_hard", 1)[0])
from test_ui import app  # noqa: E402,F401

DPI = 250
FIRST = [["م", "الاسم", "الكود"], ["1", "محطة النخيل", "QX1W40721"], ["2", "محطة الشروق", "QX1N58936"], ["3", "محطة الوادي", "QX1N20153"]]
SECOND = [["الصنف", "العدد"], ["كابل", "4"], ["مفتاح كبير", "12"], ["لوحة تحكم", "3"], ["بطارية", "250"]]
HEADING = "الاجهزة المطلوب تركيبها في الموقع"


def drawn(rows, xs, y0, high):
    """A table, its first column at the right, in shades of grey."""
    d = Document.blank(1)
    p = d.pdf[0]
    r = pymupdf.Rect(xs[0], y0, xs[-1], y0 + high * len(rows))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            x0, x1 = xs[-2 - j], xs[-1 - j]
            style = TextStyle("Tinos" if text.isascii() else "Noto Naskh Arabic", 13, color=(1, 1, 1) if not i else (0.15, 0.15, 0.15), align="center")
            d.add_text(0, (x0 + 4, y0 + i * high + 4, x1 - 4, y0 + (i + 1) * high), text, style)
    page = Document.blank(1).pdf
    sh = page[0].new_shape()
    sh.draw_rect((r.x0, r.y0, r.x1, r.y0 + high))
    sh.finish(fill=(0.5, 0.5, 0.5), color=None)
    for i in range(len(rows) + 1):
        sh.draw_line((r.x0, y0 + i * high), (r.x1, y0 + i * high))
    for x in xs:
        sh.draw_line((x, r.y0), (x, r.y1))
    sh.finish(color=(0.45, 0.45, 0.45), width=0.7)
    sh.commit()
    page[0].show_pdf_page(p.rect, d.pdf, 0)
    px = page[0].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32)
    head = np.zeros(a.shape, bool)
    k = DPI / 72
    head[round(r.y0 * k):round((r.y0 + high) * k), round(r.x0 * k):round(r.x1 * k)] = True
    dots = (np.indices(a.shape).sum(axis=0) % 4 < 2) * 44.0 - 22
    return np.where(head & (a < 200), a + dots, a), r


def leaning(a, degrees, r):
    k, mid = DPI / 72, pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    t = QTransform().translate(mid.x * k, mid.y * k).rotate(degrees).translate(-mid.x * k, -mid.y * k)
    return scan.turned(np.repeat(a.astype(np.uint8)[..., None], 3, 2), t, a.shape[1], a.shape[0])[..., 0].astype(np.float32)


@pytest.fixture(scope="module")
def picture(tmp_path_factory, app):  # noqa: F811
    one, r1 = drawn(FIRST, (90, 230, 400, 450), 200, 30)
    two, r2 = drawn(SECOND, (120, 280, 470), 480, 28)
    d = Document.blank(1)
    d.add_text(0, (100, 400, 480, 440), HEADING, TextStyle("Cairo", 16, color=(0.2, 0.2, 0.2), underline=True, align="center"))
    px = d.pdf[0].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
    words = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32)
    a = np.minimum(np.minimum(leaning(one, 1.0, r1), leaning(two, -1.4, r2)), words)
    h, w = a.shape
    # everything bends a little
    y = np.arange(h)[:, None] + np.round(3 * np.sin(np.linspace(0, np.pi, w)))[None].astype(int)
    a = a[np.clip(y, 0, h - 1), np.arange(w)[None]]
    a = scan.blur(a, 1.3)
    light = 0.86 - 0.3 * (np.linspace(0, 1, h)[:, None] ** 2 + np.linspace(-0.4, 1, w)[None] ** 2) / 2
    a = (70 + a * 0.72) * light
    a += 2.5 * np.sin(np.arange(w) * 2.1)[None] + np.random.default_rng(3).normal(0, 2.2, a.shape)
    a = np.clip(a, 0, 255)
    f = tmp_path_factory.mktemp("hard") / "photo.png"
    f.write_bytes(scan.to_png(a))
    return f, a


@pytest.fixture(scope="module")
def read(picture):
    """The photograph, with its words."""
    f, _ = picture
    pdf = pymupdf.open()
    p = pdf.new_page(width=595, height=842)
    p.insert_image(p.rect, filename=str(f))
    g = f.with_name("photo.pdf")
    pdf.save(g)
    d = Document.open(str(g))
    d.apply_ocr(0, ocr.read_page(scan.to_array(d.pdf[0].get_pixmap(dpi=DPI, alpha=False).tobytes("png"))))
    return d


def test_every_table_leans_its_own_way(picture):
    _, a = picture
    one, two = scan.grids(a, DPI)
    assert (len(one.xs), len(one.ys), len(one.cells)) == (4, 5, 12)
    assert (len(two.xs), len(two.ys), len(two.cells)) == (3, 6, 10)
    for t, lean in ((one, 1.0), (two, -1.4)):
        assert abs(scan.slope(t, sum(t.xs) / len(t.xs), sum(t.ys) / len(t.ys)) - lean) < 0.25
        # its rows are level where it was turned to
        up = scan.upright_gray(a, t.turn).astype(np.float32)
        for y in t.ys[2:-1]:
            here = np.zeros(up.shape[1], bool)
            here[int(t.xs[0]) + 8:int(t.xs[-1]) - 8] = True
            assert np.abs(scan.trace(up, np.full(up.shape[1], y), here, 10)[here]).max() < 4


def test_what_the_cells_say(read):
    one, two = read.tables(0)
    assert read.table_text(read.lines(0), one) == FIRST
    assert read.table_text(read.lines(0), two) == SECOND


def test_an_underlined_heading(read):
    assert any(ln.text == HEADING for ln in read.lines(0))


def test_blank_and_doubtful_cells_get_nothing_added(tmp_path, monkeypatch):
    def never(*_, **__):
        raise AssertionError("reading runs in the background, where no PDF may be touched")
    monkeypatch.setattr(pymupdf.Document, "__init__", never)
    ocrtable._known.cache_clear()
    blank = np.full((60, 120), 255.0)
    speck = blank.copy()
    speck[28:32, 50:54] = 0
    one = blank.copy()
    one[10:50, 58:62] = 0
    crops = [(0, 0, x) for x in (blank, speck, one)]
    for rows, other in ocrtable._sheet(crops, 1.0, ["ara+eng", "eng", "ara"], None, str(tmp_path), True):
        assert not {"No", "رقم"} & {w.text for r in [*rows, *other] for w in r}


def shades(d, r):
    px = d.pdf[0].get_pixmap(dpi=DPI, clip=r, alpha=False, colorspace=pymupdf.csGRAY)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32)


@pytest.fixture
def copy(read, tmp_path):
    f = tmp_path / "copy.pdf"
    read.save(str(f))
    return Document.open(str(f))


def spot(d, word):
    return next((ln, *w) for ln in d.lines(0) for w in pagetext.words(ln) if ln.text[w[0]:w[1]] == word)


@pytest.mark.parametrize("old, new, light", [("الشروق", "الغروب", False), ("QX1N20153", "QX1W63084", False), ("بطارية", "سماعات", False),
                                             ("250", "315", False), ("الاسم", "النوع", True), ("العدد", "الكمية", True)])
def test_a_changed_word_looks_like_the_rest(copy, old, new, light):
    """As dark, as soft and as much ink as what stood there, along its own row, and no border is harmed."""
    d = copy
    ln, a, b = spot(d, old)
    t, c = d.cell_of(0, ln)
    r = pagetext.area(ln, a, b) + (-1, -1, 1, 1)
    was, cell = shades(d, r), c.rect + (-4, -4, 4, 4)
    around = shades(d, cell)
    d.replace_words(0, ln, a, b, new)
    ln, a, b = spot(d, new)
    now = shades(d, pagetext.area(ln, a, b) + (-1, -1, 1, 1))
    assert ln.tilt == pytest.approx(1.0 if t.ys[0] < 300 else -1.4, abs=0.35)
    sign = -1 if light else 1

    def deep(v):
        v = sign * (np.median(v) - scan.blur(v, 1))
        return float(np.percentile(v, 98)), float(np.clip(v - 6, 0, None).mean())
    (d0, m0), (d1, m1) = deep(was), deep(now)
    assert d1 == pytest.approx(d0, rel=0.22)
    assert m1 == pytest.approx(m0, rel=0.45)
    after = shades(d, cell)
    k = DPI / 72
    edge = round(6 * k)
    frame = np.ones(after.shape, bool)
    frame[edge:-edge, edge:-edge] = False
    q = (pagetext.area(ln, a, b) + (-1, 0, 1, 0)) - (cell.x0, cell.y0, cell.x0, cell.y0)
    frame[max(0, int(q.y0 * k)):int(q.y1 * k) + 1, max(0, int(q.x0 * k)):int(q.x1 * k) + 1] = False
    assert np.abs(after - around)[frame].max() < 25


def paper(d, r):
    return float(np.median(shades(d, r)))


def test_rows_and_columns_in_uneven_light(copy):
    d = copy
    t = d.tables(0)[1]
    d.delete_row(0, t, 1)
    want = [SECOND[0], *SECOND[2:]]
    t = d.tables(0)[1]
    assert d.table_text(d.lines(0), t) == want
    d.add_row(0, t, 2)
    want.insert(3, ["", ""])
    t = d.tables(0)[1]
    assert d.table_text(d.lines(0), t) == want
    d.add_column(0, t, 1)
    t = d.tables(0)[1]
    assert sorted(map(sorted, d.table_text(d.lines(0), t))) == sorted(sorted([*r, ""]) for r in want)
    # the light goes on evenly down the table: nothing brought its own along
    by = {(c.row, c.col): c.rect for c in t.cells}
    for col in range(3):
        v = [paper(d, (by[r, col].x0 + 5, by[r, col].y0 + 4, by[r, col].x0 + 14, by[r, col].y1 - 4)) for r in range(1, 5)]
        assert np.abs(np.diff(v)).max() < 9, v
    v = [paper(d, by[2, col] + (4, 4, -4, -4)) for col in range(3)]
    assert np.abs(np.diff(v)).max() < 12, v


def test_a_table_seen_twice():
    """One upright line that leans can pass for two: the table with the sliver is not the better one."""
    a = np.full((1000, 1200), 220.0)
    for i in range(5):
        a[200 + 100 * i:203 + 100 * i, 150:1053] = 40
    for x in (150, 450, 750, 1050):
        a[200:603, x:x + 3] = 40
    t = QTransform().translate(600, 400).rotate(1.7).translate(-600, -400)
    a = scan.blur(scan.turned(np.repeat(np.uint8(a)[..., None], 3, 2), t, 1200, 1000)[..., 0].astype(np.float32), 1)
    found = scan.grids(a, DPI)
    assert [(len(t.xs), len(t.ys)) for t in found] == [(4, 5)]
    assert np.diff(found[0].xs) == pytest.approx([300] * 3, abs=2)
    assert np.diff(found[0].ys) == pytest.approx([100] * 4, abs=2)
