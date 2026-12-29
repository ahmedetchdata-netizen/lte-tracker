"""Word by word and cell by cell: whatever was not chosen stays exactly where it was."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPolygonF, QTransform
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest

from qalam import ocr, pagetext, scan
from qalam.document import Document
from qalam.textengine import TextStyle

sys.path.insert(0, __file__.rsplit("test_words", 1)[0])
from test_ui import NONE, app, click, drag, opened, spin, win  # noqa: E402,F401

NASKH = TextStyle("Noto Naskh Arabic", 13)
SANS = TextStyle("Arimo", 12)


def where(d, n=0):
    """Every word and its place."""
    return sorted((ln.text[a:b], round(pagetext.area(ln, a, b).x0, 1), round(ln.baseline, 1)) for ln in d.lines(n) for a, b in pagetext.words(ln))


def others(before, after, gone, new):
    """No word but these changed, and none moved by more than half a point."""
    a, b = [w for w in before if w[0] not in gone], [w for w in after if w[0] not in new]
    assert [w[0] for w in sorted(a, key=lambda w: (w[0], w[2], w[1]))] == [w[0] for w in sorted(b, key=lambda w: (w[0], w[2], w[1]))]
    for p, q in zip(sorted(a, key=lambda w: (w[0], w[2], w[1])), sorted(b, key=lambda w: (w[0], w[2], w[1]))):
        assert abs(p[1] - q[1]) < 0.5 and abs(p[2] - q[2]) < 0.5, (p, q)


@pytest.fixture
def pair(tmp_path):
    """Two sentences side by side, more of them below, and a paragraph."""
    d = Document.blank(1)
    d.add_text(0, (320, 80, 540, 110), "الاسم: أحمد محمود سالم", NASKH)
    d.add_text(0, (60, 80, 280, 110), "التاريخ: 15/03/2024 الأحد", NASKH)
    d.add_text(0, (320, 104, 540, 130), "الوظيفة: مهندس موقع", NASKH)
    d.add_text(0, (60, 104, 280, 130), "Phone 0100 555 222 mobile", SANS)
    d.add_text(0, (60, 200, 535, 400), "يلتزم الطرف الأول بتسليم الأعمال في الموعد المحدد بالعقد ويتحمل الطرف الثاني كافة المصروفات "
               "المتعلقة بالنقل والتخزين حتى تاريخ الاستلام النهائي ولا يجوز لأي طرف التنازل عن العقد", NASKH)
    f = str(tmp_path / "pair.pdf")
    d.save(f)
    d.close()
    return f


def table_page(d, n=0, x=70, y=90, wide=(150, 90, 120, 90), high=26, rows=()):
    """A ruled table; its first row is white on purple, its first column black on green."""
    page = d.pdf[n]
    xs = [x + sum(wide[:i]) for i in range(len(wide) + 1)]
    ys = [y + high * i for i in range(len(rows) + 1)]
    page.draw_rect(pymupdf.Rect(xs[0], ys[0], xs[-1], ys[1]), color=None, fill=(0.42, 0.16, 0.6))
    page.draw_rect(pymupdf.Rect(xs[0], ys[1], xs[1], ys[-1]), color=None, fill=(0.6, 0.82, 0.35))
    for v in ys:
        page.draw_line((xs[0], v), (xs[-1], v), width=1)
    for v in xs:
        page.draw_line((v, ys[0]), (v, ys[-1]), width=1)
    d.version += 1
    for r, row in enumerate(rows):
        for c, t in enumerate(row):
            if t:
                d.add_text(n, (xs[c] + 6, ys[r] + 4, xs[c + 1] - 6, ys[r + 1]), t,
                           TextStyle("Arimo", 12, (1, 1, 1) if r == 0 else (0, 0, 0), bold=r == 0, align="center"))
    return xs, ys


ROWS = (("Code", "City", "Kind", "Units"), ("QX1W40721", "Tanta", "New", "3"), ("QX1N58936", "Aswan", "Old", "-"),
        ("QX1N20153", "Luxor", "Leased", "12"), ("QX1W63084", "Tanta", "New", "7"))


@pytest.fixture
def table(tmp_path):
    d = Document.blank(1)
    table_page(d, rows=ROWS)
    d.add_text(0, (70, 260, 500, 290), "Below the table", SANS)
    f = str(tmp_path / "table.pdf")
    d.save(f)
    d.close()
    return f


def mid(c, r, n=0):
    return c.to_view(n, r).center().toPoint()


def spot(c, word, n=0, nth=0):
    """Where a word is on the screen."""
    hits = [pagetext.area(ln, a, b) for ln in c.lines(n) for a, b in pagetext.words(ln) if ln.text[a:b] == word]
    return mid(c, hits[nth], n)


def type_over(c, text, key=Qt.Key.Key_Return, mods=NONE):
    c.editor.selectAll()
    c.editor.insertPlainText(text)
    QTest.keyClick(c.editor, key, mods)
    spin(limit=0.05)


# ------------------------------------------------------------ words


@pytest.mark.parametrize("old,new", [("أحمد", "علي"), ("أحمد", "عبدالرحمن"), ("محمود", "حسن"), ("سالم", "سليم"), ("15/03/2024", "1/4/2025"),
                                     ("الأحد", "الاثنين"), ("مهندس", "مدير"), ("555", "777"), ("0100", "0"), ("mobile", "home")])
def test_side_by_side(app, pair, old, new):
    d = Document.open(pair)
    before = where(d)
    ln = next(x for x in d.lines(0) if old in x.text.split())
    a = ln.text.index(old)
    d.replace_words(0, ln, a, a + len(old), new)
    after = where(d)
    assert new in [w[0] for w in after]
    if new == "عبدالرحمن":      # wider: only the rest of its own sentence makes way
        others(before, after, {old, "محمود", "سالم"}, {new, "محمود", "سالم"})
    else:
        others(before, after, {old}, {new})
    d.undo()
    assert where(d) == before


def test_delete_and_move_a_word(app, pair):
    d = Document.open(pair)
    before = where(d)
    ln = next(x for x in d.lines(0) if "محمود" in x.text)
    a = ln.text.index("محمود")
    d.delete_words(0, [(ln, a, a + 5)])
    others(before, where(d), {"محمود"}, set())
    d.undo()
    ln = next(x for x in d.lines(0) if "محمود" in x.text)
    d.move_words(0, [(ln, a, a + 5)], (10, 60))
    after = where(d)
    others(before, after, {"محمود"}, {"محمود"})
    was, now = (next(w for w in x if w[0] == "محمود") for x in (before, after))
    assert abs(now[1] - was[1] - 10) < 0.6 and abs(now[2] - was[2] - 60) < 0.6


def test_click_takes_one_word(win, pair):
    c = opened(win, pair)
    click(c, spot(c, "محمود"))
    s = c.sel
    assert s["kind"] == "block" and s["scope"] == "word" and c.selected_text() == "محمود"
    c._pick(0, "line", s["line"], s["word"], s["cell"])
    assert c.selected_text() == "الاسم: أحمد محمود سالم"        # this sentence, not the one beside it
    click(c, spot(c, "بتسليم"))
    s = c.sel
    c._pick(0, "para", s["line"], s["word"], s["cell"])
    assert c.selected_text().startswith("يلتزم") and c.selected_text().endswith("العقد")
    assert not win.problems


def test_every_scope_has_a_bar(win, pair, table):
    """Buttons need their icons: a missing one only shows when the bar opens."""
    c = opened(win, pair)
    click(c, spot(c, "بتسليم"))
    s = c.sel
    for scope in ("word", "line", "para"):
        c._pick(0, scope, s["line"], s["word"])
        assert c.bar and c.bar.isVisible()
    c = opened(win, table)
    click(c, spot(c, "Aswan"))
    c._pick(0, "cell", c.sel["line"], c.sel["word"], c.sel["cell"])
    assert c.bar.isVisible() and not win.problems


def test_drag_snaps_to_words(win, pair):
    c = opened(win, pair)
    a, b = spot(c, "أحمد"), spot(c, "محمود")
    drag(c, a, b)
    assert c.selected_text() == "أحمد محمود"
    a = spot(c, "0100")
    drag(c, a, spot(c, "222"))
    assert c.selected_text() == "0100 555 222"
    drag(c, spot(c, "الاسم:"), spot(c, "الأحد"))      # over to the sentence beside it
    assert c.selected_text() == "الاسم: أحمد محمود سالم\tالتاريخ: 15/03/2024 الأحد"
    drag(c, spot(c, "أحمد"), spot(c, "الوظيفة:") + QPoint(0, 0))
    assert "\t" not in c.selected_text() and "التاريخ" not in c.selected_text()     # down, not across
    assert not win.problems


def test_type_one_word(win, pair):
    c = opened(win, pair)
    before = where(c.doc)
    click(c, spot(c, "أحمد"), True)
    assert c.editor.toPlainText() == "أحمد" and c.editor.textCursor().hasSelection()
    type_over(c, "علي")
    others(before, where(c.doc), {"أحمد"}, {"علي"})
    # one word changed in a whole line: the same promise
    before = where(c.doc)
    ln = next(x for x in c.lines(0) if "555" in x.text)
    c.edit_lines(0, [ln])
    type_over(c, "Phone 0100 556 222 mobile")
    others(before, where(c.doc), {"555"}, {"556"})
    # and in a whole paragraph
    before = where(c.doc)
    para = next(p for p in c.paras(0) if "كافة" in " ".join(x.text for x in p))
    c.edit_lines(0, para)
    type_over(c, " ".join(x.text for x in para).replace("كافة", "كل"), mods=Qt.KeyboardModifier.ControlModifier)
    others(before, where(c.doc), {"كافة"}, {"كل"})
    assert not win.problems


def test_keys(win, pair):
    c = opened(win, pair)
    click(c, spot(c, "سالم"))
    QTest.keyClick(c, Qt.Key.Key_Return)
    assert c.editor.toPlainText() == "سالم"
    QTest.keyClick(c.editor, Qt.Key.Key_Escape)
    click(c, spot(c, "Phone"))
    QTest.keyClicks(c, "T")         # typing replaces the word
    assert c.editor.toPlainText() == "T"
    QTest.keyClick(c.editor, Qt.Key.Key_Tab)      # on to the next one
    spin(limit=0.05)
    assert c.editor.toPlainText() == "0100"
    QTest.keyClick(c.editor, Qt.Key.Key_Backtab)
    spin(limit=0.05)
    assert c.editor.toPlainText() == "T"
    c.cancel_editor()
    click(c, spot(c, "مهندس"))
    QTest.keyClick(c, Qt.Key.Key_Delete)
    assert "مهندس" not in [w[0] for w in where(c.doc)] and "موقع" in [w[0] for w in where(c.doc)]
    assert not win.problems


def test_pin_off_closes_the_gap(win, pair):
    c = opened(win, pair)
    c.hold = False
    click(c, spot(c, "أحمد"), True)
    type_over(c, "علي")
    ln = next(x for x in c.doc.lines(0) if "علي" in x.text)
    i = ln.text.index("علي")
    gap = pagetext.area(ln, i, i + 3).x0 - pagetext.area(ln, i + 4, i + 9).x1
    assert gap < 0.6 * ln.size
    assert ln.text == "الاسم: علي محمود سالم"       # no letter lost on the way


def test_replace_everywhere_leaves_the_rest(app, pair):
    d = Document.open(pair)
    before = where(d)
    assert d.replace_all("الطرف", "الجانب") == 2
    after = where(d)
    line = {w[2] for w in before if w[0] == "الطرف"}
    others([w for w in before if w[2] not in line], [w for w in after if w[2] not in line], set(), set())


# ------------------------------------------------------------ tables


def cells(d, n=0, at=0):
    t = d.tables(n)[at]
    return t, {(c.row, c.col): c for c in t.cells}


def test_finds_cells(app, table):
    d = Document.open(table)
    t, by = cells(d)
    assert (len(t.ys) - 1, len(t.xs) - 1, len(t.cells)) == (5, 4, 20)
    assert d.table_text(d.lines(0), t) == [list(r) for r in ROWS]


def test_cell_edit_stays_inside(app, table):
    d = Document.open(table)
    t, by = cells(d)
    before = where(d)
    d.set_cell(0, t, by[1, 1], "Port Said")

    after = [w for w in where(d) if w not in before]
    assert {w[0] for w in after} == {"Port", "Said"}
    t, by = cells(d)
    d.set_cell(0, t, by[2, 2], "A much longer remark that has to wrap in here")
    t, by = cells(d)
    r = by[2, 2].rect
    inside = [ln for ln in d.lines(0) if ln.rect.y0 > r.y0 - 1 and ln.rect.y1 < r.y1 + 3 and "remark" in ln.text or "wrap" in ln.text]
    assert inside and all(ln.rect.x0 > r.x0 and ln.rect.x1 < r.x1 for ln in inside)
    assert [row[0] for row in d.table_text(d.lines(0), t)] == [r[0] for r in ROWS]


def test_a_dash_does_not_take_the_colours_of_the_head(app, tmp_path):
    """Under a white-on-purple head with nothing but dashes, new text must be seen."""
    d = Document.blank(1)
    table_page(d, rows=[("Code", "City", "Kind", "Units"), ("QX1W40721", "Tanta", "New", "-"), ("QX1N58936", "Aswan", "Old", "")])
    for row in (1, 2):
        t, by = cells(d)
        d.set_cell(0, t, by[row, 3], "Yes")
    new = [ln for ln in d.lines(0) if ln.text == "Yes"]
    assert len(new) == 2 and all(max(ln.color) < 0.2 and not ln.bold for ln in new)
    d = Document.blank(1)       # and when there is only the head to go by
    table_page(d, rows=[("Code", "City", "Kind", "Units"), ("", "", "", "")])
    t, by = cells(d)
    d.set_cell(0, t, by[1, 2], "Yes")
    assert max(next(ln for ln in d.lines(0) if ln.text == "Yes").color) < 0.2


def test_rows(app, table):
    d = Document.open(table)
    t, _ = cells(d)
    under = next(ln.baseline for ln in d.lines(0) if ln.text.startswith("Below"))
    d.add_row(0, t, 2)
    t, by = cells(d)
    text = d.table_text(d.lines(0), t)
    assert text == [list(r) for r in ROWS[:3]] + [[""] * 4] + [list(r) for r in ROWS[3:]]
    d.set_cell(0, t, by[3, 1], "Giza")
    t, _ = cells(d)
    d.delete_row(0, t, 1)
    t, _ = cells(d)
    text = d.table_text(d.lines(0), t)
    assert text[1] == list(ROWS[2]) and text[2] == ["", "Giza", "", ""] and len(text) == 5
    d.undo(), d.undo(), d.undo()
    assert abs(next(ln.baseline for ln in d.lines(0) if ln.text.startswith("Below")) - under) < 0.1


def test_cells_in_the_window(win, table):
    c = opened(win, table)
    t = c.tables(0)[0]
    by = {(x.row, x.col): x for x in t.cells}
    r = by[2, 2].rect
    click(c, c.to_view(0, (r.x0 + 4, r.y0 + 4, r.x0 + 5, r.y0 + 5)).center().toPoint())       # white space in a cell
    assert c.sel["scope"] == "cell" and c.selected_text() == "Old"
    QTest.keyClick(c, Qt.Key.Key_Down)
    assert c.selected_text() == "Leased"
    QTest.keyClick(c, Qt.Key.Key_Return)
    type_over(c, "Sold", Qt.Key.Key_Tab)
    assert c.editor.toPlainText() == "12"       # Tab goes on to the next cell
    type_over(c, "15")
    assert c.doc.table_text(c.doc.lines(0), c.doc.tables(0)[0])[3] == ["QX1N20153", "Luxor", "Sold", "15"]
    drag(c, spot(c, "Tanta"), spot(c, "Old"))
    assert c.sel["kind"] == "cells" and c.selected_text() == "Tanta\tNew\nAswan\tOld"
    c.copy()
    assert QGuiApplication.clipboard().text() == "Tanta\tNew\nAswan\tOld" and "<td>Aswan</td>" in QGuiApplication.clipboard().mimeData().html()
    drag(c, spot(c, "Tanta", nth=0) - QPoint(6, 0), spot(c, "Tanta", nth=0) + QPoint(9, 1))
    assert c.selected_text() == "Tanta"         # inside one cell: words, as everywhere
    c.add_row(0, c.tables(0)[0], next(x for x in c.tables(0)[0].cells if (x.row, x.col) == (4, 0)))
    assert len(c.tables(0)[0].ys) == 7 and c.sel["scope"] == "cell"
    assert not win.problems


def test_closing_after_a_copy(app):
    """What was copied stays on the clipboard when the program ends, and must not bring it down."""
    code = "from PySide6.QtGui import QGuiApplication as G; from qalam import ui; a = G([]); " \
           "ui.to_clipboard('a\\tb', '<b>a</b>'); assert G.clipboard().text() == 'a\\tb' and G.clipboard().mimeData().html()"
    assert subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parent.parent).returncode == 0


def test_new_table(win, table):
    c = opened(win, table)
    c.run(c.doc.add_table, 0, pymupdf.Rect(80, 400, 480, 500), 3, 4)
    t = max(c.tables(0), key=lambda t: t.rect.y0)
    assert (len(t.ys) - 1, len(t.xs) - 1) == (3, 4)
    click(c, mid(c, t.cells[5].rect), True)
    type_over(c, "أول خانة")
    assert "أول خانة" in [ln.text for ln in c.lines(0)] and not win.problems


def test_word_export_keeps_rows_and_tables(app, tmp_path, pair, table):
    from docx import Document as Docx
    d = Document.open(pair)
    d.export_docx([0], str(tmp_path / "pair.docx"))
    assert "الاسم: أحمد محمود سالم\tالتاريخ: 15/03/2024 الأحد" in [p.text for p in Docx(str(tmp_path / "pair.docx")).paragraphs]
    d = Document.open(table)
    d.export_docx([0], str(tmp_path / "table.docx"))
    made = Docx(str(tmp_path / "table.docx"))
    assert [[c.text for c in r.cells] for r in made.tables[0].rows] == [list(r) for r in ROWS]
    assert "Below the table" in [p.text for p in made.paragraphs]


# ------------------------------------------------------------ tables in scans and photos


def picture(d, dpi=200):
    px = d.pdf[0].get_pixmap(dpi=dpi, alpha=False)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3).astype(np.float32)


def photographed(a):
    """As a phone sees a screen: slanted, in perspective, darker on one side, with a pattern of dots."""
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    a = a * (0.82 + 0.1 * xx / w)[..., None] + (7 * np.sin(xx * 2 * np.pi / 4) + 5 * np.sin(yy * 2 * np.pi / 4))[..., None]
    a = np.clip(a + np.random.default_rng(3).normal(0, 3, a.shape), 0, 255).astype(np.uint8)
    img = QImage(a.tobytes(), w, h, 3 * w, QImage.Format.Format_RGB888)
    move = QTransform()
    assert QTransform.quadToQuad(QPolygonF([QPointF(0, 0), QPointF(w, 0), QPointF(w, h), QPointF(0, h)]),
                                 QPolygonF([QPointF(20, 30), QPointF(w - 5, 8), QPointF(w - 22, h - 12), QPointF(8, h - 28)]), move)
    out = QImage(w, h, QImage.Format.Format_RGB888)
    out.fill(0xFF8A8A88)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setTransform(move)
    p.drawImage(0, 0, img)
    p.end()
    return scan.to_array(scan.image_bytes(out))[..., :3]


def as_scan(pixels, folder, name="s.png"):
    f = folder / name
    f.write_bytes(scan.to_png(np.asarray(pixels, np.uint8)))
    d = Document.blank(0)
    d._append_images([str(f)])
    got = ocr.read_page(scan.to_array(d.pdf[0].get_pixmap(dpi=250, alpha=False).tobytes("png")))
    return d, got


def grid(got):
    t = max(got.tables, key=lambda t: len(t.cells))
    return [[" ".join(ln.text for ln in got.lines if ln.cell and ln.at[1] is c) for c in t.row_cells(i)] for i in range(len(t.ys) - 1)]


@pytest.mark.parametrize("photo", [False, True])
def test_reads_a_table_in_a_picture(app, tmp_path, table, photo):
    src = Document.open(table)
    a = picture(src)
    d, got = as_scan(photographed(a) if photo else a, tmp_path)
    rows = grid(got)
    assert [len(r) for r in rows] == [4] * 5
    wrong = [(x, y) for p, q in zip(rows, ROWS) for x, y in zip(p, q) if x != y]
    assert len(wrong) <= (2 if photo else 0), wrong
    assert [r[0] for r in rows[1:]] == [r[0] for r in ROWS[1:]]      # the codes have no context to guess from
    # changing one coloured cell leaves every pixel outside it alone
    d.apply_ocr(0, got)
    t, by = cells(d)
    c = by[1, 0]
    was = picture(d, 100)
    d.set_cell(0, t, c, "QX1W99999")
    now = picture(d, 100)
    k = 100 / 72
    diff = np.abs(was - now).max(axis=-1)
    y0, y1, x0, x1 = (int(v * k) for v in (c.rect.y0, c.rect.y1, c.rect.x0, c.rect.x1))
    assert diff[y0 + 3:y1 - 3, x0 + 3:x1 - 3].max() > 40
    diff[y0 - 4:y1 + 5, x0 - 4:x1 + 5] = 0
    assert diff.max() < 25
    fill = now[y0 + 5:y1 - 5, x0 + 6:x0 + 12].reshape(-1, 3).mean(axis=0)
    assert np.abs(fill - was[y0 + 5:y1 - 5, x0 + 6:x0 + 12].reshape(-1, 3).mean(axis=0)).max() < 12        # still green


def test_rows_of_a_scan(app, tmp_path, table):
    d, got = as_scan(picture(Document.open(table)), tmp_path)
    d.apply_ocr(0, got)
    d.add_row(0, d.tables(0)[0], 2)
    t, by = cells(d)
    assert [r[0] for r in d.table_text(d.lines(0), t)] == ["Code", "QX1W40721", "QX1N58936", "", "QX1N20153", "QX1W63084"]
    r = by[3, 1].rect + (4, 4, -4, -4)
    px = d.pdf[0].get_pixmap(dpi=100, clip=r, alpha=False, colorspace=pymupdf.csGRAY)
    assert min(px.samples) > 200          # really empty, not a copy of the row above
    d.delete_row(0, t, 1)
    t, _ = cells(d)
    assert [r[0] for r in d.table_text(d.lines(0), t)] == ["Code", "QX1N58936", "", "QX1N20153", "QX1W63084"]


def test_codes_of_one_make(app):
    """A code whose digits were taken for letters is put right by the others in its column."""
    from qalam import ocrtable, tables
    from qalam.ocr import Word
    codes = "QXAWB40721", "QXANB58936", "QXALB10150"
    d = Document.blank(1)
    for i, t in enumerate(codes):
        d.add_text(0, (60, 60 + 40 * i, 300, 95 + 40 * i), t, TextStyle("Arimo", 14))
    g = scan.luminance(scan.to_array(d.pdf[0].get_pixmap(dpi=250, alpha=False).tobytes("png")).astype(np.float32))
    k, column = 250 / 72, []
    for i, t in enumerate(("QXAWB40721", "QXANB58936", "QXALBIOISO")):
        cell = tables.Cell(pymupdf.Rect(50, 58 + 40 * i, 300, 96 + 40 * i) * k, i, 0)
        got = ocrtable._clean(g, cell.rect, 250)
        column.append(([Word(t, 0, 0, 90, 20, 25.0)], (None, cell, *got)))
    ocrtable._same_make(column, {id(None): g}, 250)
    assert [ws[0].text for ws, _ in column] == list(codes)


def test_live_cell(win, tmp_path, table):
    """A scan that was only just read: edit a word and a cell at once."""
    f = tmp_path / "scan.png"
    f.write_bytes(scan.to_png(picture(Document.open(table)).astype(np.uint8)))
    c = opened(win, str(f))
    assert spin(lambda: any("Aswan" in ln.text for ln in c.lines(0)), 40)
    click(c, spot(c, "Aswan"), True)
    assert c.editor.toPlainText() == "Aswan"
    type_over(c, "Siwa")
    assert "Siwa" in [ln.text for ln in c.doc.lines(0)]
    assert not win.problems


def test_empty_page_with_grain(app):
    """Hardly any ink used to keep the reader busy for minutes."""
    a = np.clip(np.random.default_rng(1).normal(240, 6, (1100, 850)), 0, 255).astype(np.uint8)
    assert ocr.read_page(np.dstack([a] * 3)).lines == []
