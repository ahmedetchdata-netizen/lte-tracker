"""Columns and rows of a table: added and taken away, drawn or photographed, without harm to the rest."""
import sys
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton

from qalam import pagetext, scan
from qalam.cells import NoRoom
from qalam.document import Document
from qalam.textengine import TextStyle

sys.path.insert(0, __file__.rsplit("test_columns", 1)[0])
from test_ui import app, click, opened, win  # noqa: E402,F401
from test_words import ROWS, SANS, as_scan, cells, photographed, picture, spot, table, table_page, where  # noqa: E402,F401


def text(d, at=0):
    return d.table_text(d.lines(0), d.tables(0)[at])


def with_column(rows, at, gone=None):
    """The rows with an empty column before `at`, or without the column `gone`."""
    return [[v for i, v in enumerate(r) if i != gone] if gone is not None else [*r[:at], "", *r[at:]] for r in rows]


def colour(d, r):
    """The colour a cell is mostly filled with, 0 to 255."""
    px = d.pdf[0].get_pixmap(dpi=72, clip=pymupdf.Rect(r) + (3, 3, -3, -3), alpha=False)
    return np.median(np.frombuffer(px.samples, np.uint8).reshape(-1, 3), axis=0)


def inside(d):
    """Every word of the table is in a cell, clear of its borders."""
    t = d.tables(0)[0]
    for ln in d.lines(0):
        c = t.cell_at(pymupdf.Point((ln.rect.x0 + ln.rect.x1) / 2, ln.baseline - 0.3 * ln.size))
        if c:
            assert ln.rect.x0 > c.rect.x0 + 0.5 and ln.rect.x1 < c.rect.x1 - 0.5, ln.text
    return True


@pytest.mark.parametrize("col,right,at", [(0, False, 0), (1, True, 2), (2, False, 2), (3, True, 4)])
def test_add_and_delete(app, table, col, right, at):
    d = Document.open(table)
    before, sizes = where(d), {ln.text: ln.size for ln in d.lines(0)}
    d.add_column(0, d.tables(0)[0], col, right)
    t, by = cells(d)
    assert text(d) == with_column(ROWS, at) and inside(d)
    assert {ln.text: ln.size for ln in d.lines(0)} == sizes        # nothing written smaller
    assert colour(d, by[0, at].rect) == pytest.approx(colour(d, by[0, col + (at == 0)].rect), abs=2)       # it looks like its neighbour
    assert [w for w in where(d) if w[0] in ("Below", "the")] == [w for w in before if w[0] in ("Below", "the")]
    d.set_cell(0, t, by[2, at], "Siwa")
    assert text(d)[2][at] == "Siwa"
    d.delete_column(0, d.tables(0)[0], at)
    assert text(d) == [list(r) for r in ROWS] and inside(d)
    for _ in range(3):
        d.undo()
    assert where(d) == before


def test_delete_down_to_nothing(app, table):
    d = Document.open(table)
    for gone in range(1, 4):
        d.delete_column(0, d.tables(0)[0], 0)
        assert text(d) == [list(r[gone:]) for r in ROWS]
    d.delete_column(0, d.tables(0)[0], 0)
    assert not d.tables(0) and [ln.text for ln in d.lines(0)] == ["Below the table"]


def test_a_full_page(app):
    """A table as wide as the page: the others give what they can spare, and no word leaves its cell."""
    d = Document.blank(1)
    table_page(d, x=50, wide=(150, 110, 130, 110), rows=ROWS)
    wide = d.tables(0)[0].rect
    d.add_column(0, d.tables(0)[0], 1)
    assert text(d) == with_column(ROWS, 2) and inside(d)
    now = d.tables(0)[0].rect
    assert now.x0 == pytest.approx(wide.x0, abs=0.6) and now.x1 < d.pdf[0].rect.width - 10
    d = Document.blank(1)
    full = [["Seventeen words and then a few more, up to here"] * 2] * 3
    table_page(d, x=12, wide=(285, 285), rows=full)
    seen = picture(d)
    with pytest.raises(NoRoom):
        d.add_column(0, d.tables(0)[0], 1)
    assert (picture(d) == seen).all()


def test_an_arabic_table(app):
    """It begins at the right: it grows and closes up at the left."""
    rows = [("العدد", "المدينة", "الاسم"), ("12", "طنطا", "أحمد"), ("7", "أسوان", "سالم")]
    d = Document.blank(1)
    table_page(d, x=250, wide=(80, 100, 120), rows=rows)
    right = d.tables(0)[0].rect.x1
    read = [list(r[::-1]) for r in rows]
    assert text(d) == read
    d.add_column(0, d.tables(0)[0], 1, right=False)
    assert text(d) == with_column(read, 2) and inside(d)
    assert d.tables(0)[0].rect.x1 == pytest.approx(right, abs=0.6)
    d.delete_column(0, d.tables(0)[0], 3)
    assert text(d) == with_column(with_column(read, 2), 0, gone=0)
    assert d.tables(0)[0].rect.x1 == pytest.approx(right, abs=0.6)


def titled(d, title="All stations"):
    """A table under a title that spans it."""
    page = d.pdf[0]
    xs, ys = (60, 180, 260, 340), (100, 126, 152, 178)
    page.draw_rect(pymupdf.Rect(60, 100, 340, 126), color=None, fill=(0.9, 0.9, 0.7))
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y), width=0.8)
    for i, x in enumerate(xs):
        page.draw_line((x, ys[0] if i in (0, 3) else ys[1]), (x, ys[-1]), width=0.8)
    d.version += 1
    d.add_text(0, (60, 104, 340, 126), title, TextStyle("Arimo", 12, align="center"))
    for r, row in enumerate((("Code", "City", "Units"), ("QX1W40721", "Tanta", "3"))):
        for c, t in enumerate(row):
            d.add_text(0, (xs[c] + 6, ys[r + 1] + 4, xs[c + 1], ys[r + 2]), t, SANS)


def test_a_title_across_the_table(app):
    d = Document.blank(1)
    titled(d)
    for col, right in ((1, True), (0, False)):
        d.add_column(0, d.tables(0)[0], col, right)
        t, by = cells(d)
        assert by[0, 0].cols == len(t.xs) - 1       # it still spans all of it
        ln = next(x for x in d.lines(0) if x.text == "All stations")
        assert (ln.rect.x0 + ln.rect.x1) / 2 == pytest.approx((t.xs[0] + t.xs[-1]) / 2, abs=1.5)
    assert text(d)[1:] == [["", "Code", "City", "", "Units"], ["", "QX1W40721", "Tanta", "", "3"]]
    d = Document.blank(1)
    titled(d, "Every station in the northern part")
    for _ in range(2):      # too narrow for the title now: it takes more than one line, inside its cell
        d.delete_column(0, d.tables(0)[0], 0)
    t, by = cells(d)
    title = [ln for ln in d.lines(0) if by[0, 0].rect.y0 < ln.baseline < by[0, 0].rect.y1]
    assert " ".join(ln.text for ln in title) == "Every station in the northern part" and len(title) > 1 and inside(d)


def test_beyond_a_window(app, table):
    """Browsers put a page into a window; a table that grows past it must not be cut off."""
    d = Document.open(table)
    page = d.pdf[0]
    r = d.tables(0)[0].rect
    data = b"q %g 0 %g 842 re W n\n" % (r.x0 - 3, r.width + 6) + page.read_contents() + b"\nQ\n"
    page.clean_contents()
    d.pdf.update_stream(page.get_contents()[0], data)
    d.version += 1
    d.add_column(0, d.tables(0)[0], 3)
    assert text(d) == with_column(ROWS, 4)
    d.delete_column(0, d.tables(0)[0], 0)
    assert text(d) == with_column([r[1:] for r in ROWS], 3)


def test_a_table_in_a_box(app):
    d = Document.blank(1)
    d.pdf[0].draw_rect(pymupdf.Rect(40, 60, 560, 400), color=(0.5, 0.5, 0.5), fill=(0.98, 0.98, 0.95))
    table_page(d, wide=(120, 80, 80, 60), rows=ROWS)
    t, c = d.cell_of(0, next(ln for ln in d.lines(0) if ln.text == "Aswan"))
    assert (len(t.xs) - 1, c.row, c.col) == (4, 2, 1)
    d.add_column(0, t, c.col)
    t, _ = d.cell_of(0, next(ln for ln in d.lines(0) if ln.text == "Aswan"))
    assert d.table_text(d.lines(0), t) == with_column(ROWS, 2)


def test_the_page_does_not_swell(app, table):
    """Every row and every moved word used to put the page inside itself once more."""
    d = Document.open(table)
    first = len(d.pdf[0].read_contents())
    for _ in range(10):
        d.add_row(0, d.tables(0)[0], 2)
    assert len(d.tables(0)[0].ys) == 16
    for i in range(10):
        ln = next(x for x in d.lines(0) if x.text.startswith("Below"))
        d.move_words(0, [(ln, 0, len(ln.text))], (1, 1))
    assert len(d.pdf[0].read_contents()) < 6 * first and len(d.pdf[0].get_xobjects()) < 100
    d.undo()


# ------------------------------------------------------------ in a picture


def dark(d, r):
    """How much is written in a box."""
    px = d.pdf[0].get_pixmap(dpi=150, clip=r, alpha=False, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(px.samples, np.uint8).astype(int)
    return int((a < np.median(a) - 60).sum())


@pytest.mark.parametrize("photo", [False, True])
def test_columns_of_a_scan(app, tmp_path, table, photo):
    """Also in a photograph that leans, as it is."""
    a = picture(Document.open(table))
    d, got = as_scan(photographed(a) if photo else a, tmp_path)
    d.apply_ocr(0, got)
    assert (d.tables(0)[0].lean > 1.5) == photo
    read = text(d)

    def box(by, r, c):
        return by[r, c].rect + (5, 5, -5, -5)
    d.add_column(0, d.tables(0)[0], 1)
    t, by = cells(d)
    assert text(d) == with_column(read, 2)
    assert all(dark(d, box(by, r, 2)) == 0 for r in range(1, 5))
    assert all(dark(d, box(by, r, 1)) > 60 for r in range(1, 5))        # what was copied is still there
    assert colour(d, by[0, 2].rect) == pytest.approx(colour(d, by[0, 1].rect), abs=14)
    d.add_row(0, t, 2)
    t, by = cells(d)
    want = with_column(read, 2)
    want.insert(3, [""] * 5)
    assert text(d) == want
    assert all(dark(d, box(by, 3, c)) == 0 for c in range(5))
    assert all(dark(d, box(by, r, 1)) > 60 for r in (1, 2, 4, 5))
    d.delete_column(0, t, 0)
    assert text(d) == [r[1:] for r in want]
    t, by = cells(d)
    assert all(dark(d, box(by, r, 0)) > 60 for r in (1, 2, 4, 5))
    assert dark(d, (t.rect.x1 + 5, t.rect.y0, t.rect.x1 + 60, t.rect.y1)) == 0      # bare paper where it was


def test_out_of_the_picture(app, tmp_path):
    """A photograph shows a part of a wide table: what is left still runs off its edge."""
    d = Document.blank(1)
    table_page(d, rows=ROWS, wide=(150, 90, 120, 90))
    a = picture(d)
    d, got = as_scan(a[:, :int(470 / 72 * 200)], tmp_path)
    d.apply_ocr(0, got)
    t = d.tables(0)[0]
    assert t.rect.x1 > d.pdf[0].rect.width - 4
    n = len(t.xs) - 1
    d.delete_column(0, t, 1)
    t = d.tables(0)[0]
    assert len(t.xs) == n and t.rect.x1 > d.pdf[0].rect.width - 4


# ------------------------------------------------------------ in the window


def test_buttons(win, table):
    c = opened(win, table)
    click(c, spot(c, "Aswan"))

    def press(name):
        b = [x for x in c.findChildren(QToolButton) if x.isVisible() and x.toolTip() == name]
        assert len(b) == 1, name
        QTest.mouseClick(b[0], Qt.MouseButton.LeftButton)

    press("ضيف عمود على اليمين")
    assert text(c.doc) == with_column(ROWS, 2)
    assert (c.sel["cell"][1].row, c.sel["cell"][1].col) == (2, 2)        # the new cell is taken, ready to write in
    press("احذف العمود")
    assert text(c.doc) == [list(r) for r in ROWS]
    click(c, spot(c, "Aswan"))
    press("ضيف عمود على الشمال")
    assert text(c.doc) == with_column(ROWS, 1) and c.sel["cell"][1].col == 1
    c.sel = None
    next(x for x in win.commands() if x["en"] == "Delete this row")["do"]()       # with nothing selected it only says so
    assert text(c.doc) == with_column(ROWS, 1) and not win.problems


# ------------------------------------------------------------ files a browser made (Chrome, "Save as PDF")

DATA = Path(__file__).parent / "data"


def test_arabic_from_a_browser(app):
    """Its letters are drawn apart from their dots, some of them without a name."""
    d = Document.open(str(DATA / "browser-arabic.pdf"))
    read = [["الكود", "المدينة", "النوع", "العدد"], ["QX1W40721", "طنطا", "جديد", "٣"],
            ["QX1N58936", "أسوان", "قديم ومحتاج صيانة", "١٢"], ["QX1N20153", "الأقصر", "مؤجر", "٧"]]
    assert text(d) == read
    d.add_column(0, d.tables(0)[0], 2, right=True)      # the second one, read from the right
    assert text(d) == with_column(read, 1)
    d.delete_column(0, d.tables(0)[0], 1)
    assert text(d) == [[r[0], "", r[1], r[3]] for r in read]


def test_merged_cells_from_a_browser(app):
    d = Document.open(str(DATA / "browser-merged.pdf"))
    under = [w for w in where(d) if w[2] > d.tables(0)[0].rect.y1]
    d.add_column(0, d.tables(0)[0], 3)
    d.add_column(0, d.tables(0)[0], 0, right=False)     # grows past the window of the page
    t, by = cells(d)
    assert len(t.xs) == 7 and by[0, 0].cols == 6
    assert text(d)[1:3] == [["", "Code", "Place", "Notes", "Sum", ""],
                            ["", "QX1W40721", "Tanta", "checked twice, no faults found in the cabinet", "1,250.00", ""]]
    assert [w for w in where(d) if w[2] > t.rect.y1] == under
    d.delete_column(0, t, 3)
    t, by = cells(d)
    assert len(t.xs) == 6 and text(d)[-1] == ["", "QX1W63084", "Port Said", "980.00", ""]
    assert "no notes yet for this one" in [c for r in text(d) for c in r] and inside(d)


def test_dashed_borders_from_a_browser(app):
    d = Document.open(str(DATA / "browser-dashes.pdf"))
    read = text(d)
    assert [len(r) for r in read] == [3] * 3
    d.add_column(0, d.tables(0)[0], 2)
    d.add_column(0, d.tables(0)[0], 1, right=False)
    d.add_row(0, d.tables(0)[0], 2)
    want = with_column(with_column(read, 3), 1) + [[""] * 5]
    assert text(d) == want
    d.delete_row(0, d.tables(0)[0], 1)
    assert text(d) == want[:1] + want[2:]


def test_mark_joins_its_letter():
    s = {"size": 12}
    chars = [((1, 0), s, {"c": c, "origin": (x, 100.0), "bbox": (x, 90, x + 5, 102)}) for c, x in (("ا", 30.0), ("\u0654", 30.0), ("س", 20.0))]
    assert [q[2]["c"] for q in pagetext._whole(chars)] == ["أ", "س"]
