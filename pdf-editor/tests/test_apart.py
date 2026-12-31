"""A scan taken apart: every word can be erased, moved and written anew, and the paper under it stays as it is."""
import numpy as np
import pymupdf
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qalam import ocr, rub
from qalam.document import Document
from qalam.scan import to_png
from test_layers import dark, look, page_of
from test_ui import LEFT, NONE, app, spin, win  # noqa: F401


def a_scan():
    """A page as one JPEG: yellowish grainy paper, a table with a coloured head, words over a line."""
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.draw_rect(p.rect, fill=(0.93, 0.9, 0.82), color=None)
    p.draw_rect((90, 200, 490, 240), fill=(0.2, 0.3, 0.6), color=None)
    for y in (200, 240, 280, 320):
        p.draw_line((90, y), (490, y), width=1.2)
    for x in (90, 290, 490):
        p.draw_line((x, 200), (x, 320), width=1.2)
    for x, y, t, c in ((110, 226, "Station", 1), (320, 226, "Code", 1), (110, 266, "Palm road", 0), (320, 266, "QX1W40721", 0),
                       (110, 306, "Valley gate", 0), (320, 306, "QX1N58936", 0), (90, 110, "Delivery of spare parts to the new site", 0),
                       (90, 420, "Please confirm the date of the visit", 0)):
        p.insert_text((x, y), t, fontsize=16, fontname="tiro", color=(c, c, c) if c else (0.12, 0.1, 0.2))
    px = p.get_pixmap(dpi=200)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3).astype(float) + np.random.default_rng(1).normal(0, 2.5, (px.height, px.width, 1))
    q = pymupdf.open()
    q.new_page(width=595, height=842).insert_image((0, 0, 595, 842), stream=to_png(np.clip(a, 0, 255).astype(np.uint8), "JPEG", 92))
    return Document(q)


@pytest.fixture(scope="module")
def pages(tmp_path_factory, app):  # noqa: F811
    """The same pages, read."""
    folder, out = tmp_path_factory.mktemp("apart"), {}
    for kind in ("scan", "stencil"):
        d = a_scan() if kind == "scan" else page_of(kind)
        f = folder / f"{kind}.png"
        d.pdf[0].get_pixmap(dpi=250, alpha=False).save(str(f))
        d.apply_ocr(0, ocr.recognize(str(f)))
        out[kind] = d.pdf.tobytes()
    return out


def opened(pages, kind="scan") -> Document:
    return Document(pymupdf.open("pdf", pages[kind]))


def words(d) -> list:
    return [i for i in rub.placed(d.pdf[0]) if i["word"]]


def find(d, word):
    ln = next(x for x in d.lines(0) if word in x.text)
    a = ln.text.index(word)
    r = pymupdf.Rect(ln.spots[a])
    for q in ln.spots[a:a + len(word)]:
        r |= q
    return ln, a, a + len(word), r


def changed(a, b, *where, by=40):
    """(how many pixels are different in these places, how many elsewhere)"""
    e, m = np.abs(a - b).max(-1) > by, np.zeros(a.shape[:2], bool)
    for r in where:
        m[max(0, int(r.y0 * 2) - 8):int(r.y1 * 2) + 8, max(0, int(r.x0 * 2) - 8):int(r.x1 * 2) + 8] = True
    return int((e & m).sum()), int((e & ~m).sum())


@pytest.mark.parametrize("kind", ["scan", "stencil"])
def test_it_looks_the_same_and_the_paper_is_bare(pages, kind):
    d = opened(pages, kind)
    before, lines = look(d), [x.text for x in d.lines(0)]
    n = d.take_apart(0)
    now = look(d)
    assert n == len(words(d)) >= 15 and [x.text for x in d.lines(0)] == lines
    # letters of hard edges come out a little softer
    assert np.abs(now - before).mean() < 1.5 and (np.abs(now - before).max(-1) > 90).mean() < 0.0015
    assert d.take_apart(0) == 0 and len(words(d)) == n      # once is enough
    d.bare_paper(0)
    bare = look(d)
    assert not words(d) and not d.lines(0)
    if kind == "stencil":
        assert dark(bare) == 0 and bare.min() > 200
    else:
        assert np.abs(np.median(bare[180:232], (0, 1)) - np.median(before[20:120], (0, 1))).max() < 4       # where the first line was
        assert bare[180:232, 170:800].min() > 170
        rule, head = bare[2 * 280 - 2:2 * 280 + 3, 300:900].min(0), np.median(bare[2 * 210:2 * 230, 200:560], (0, 1))
        assert (rule.max(-1) < 120).mean() > 0.95 and np.abs(head - (51, 76, 153)).max() < 12      # lines and colours are of the paper
    d.undo(), d.undo()
    assert np.abs(look(d) - before).max() == 0


def test_a_word_goes_moves_and_is_written_anew(pages):
    d = opened(pages)
    d.take_apart(0)
    base, n = look(d), len(words(d))
    ln, a, b, r = find(d, "spare")
    d.delete_words(0, [(ln, a, b)])
    here, else_ = changed(base, look(d), r)
    assert here > 150 and else_ == 0 and len(words(d)) == n - 1 and not any("spare" in x.text for x in d.lines(0))
    assert look(d)[int(r.y0 * 2):int(r.y1 * 2), int(r.x0 * 2):int(r.x1 * 2)].min() > 170      # no shadow of it
    d.undo()
    d.move_words(0, [(ln, a, b)], (0, 40))
    here, else_ = changed(base, look(d), r, r + (0, 40, 0, 40))
    assert here > 300 and else_ == 0 and len(words(d)) == n and any(abs(x.baseline - ln.baseline - 40) < 1 and "spare" in x.text for x in d.lines(0))
    d.undo()
    # in a table: its lines stay
    ln, a, b, r = find(d, "QX1W40721")
    d.replace_words(0, ln, a, b, "QX1N55555", d.style_of(ln, 0))
    here, else_ = changed(base, look(d), r + (-4, 0, 8, 0))
    assert here > 150 and else_ == 0 and len(words(d)) == n
    ln, a, b, r = find(d, "QX1N55555")
    d.delete_words(0, [(ln, a, b)])         # what was written is a word like the others
    assert len(words(d)) == n - 1 and look(d)[int(r.y0 * 2):int(r.y1 * 2), int(r.x0 * 2):int(r.x1 * 2)].min() > 165


@pytest.mark.parametrize("free", [False, True])
def test_the_eraser_takes_letters_only(pages, free):
    d = opened(pages)
    d.take_apart(0)
    base = look(d)
    _, _, _, r = find(d, "QX1W40721")
    g = rub.grid_at(rub.placed(d.pdf[0]), r.tl)
    size = 26 / g.sx
    s = rub.Free(g, size) if free else rub.Stroke(g, int(size))
    s.add((r.x0 - 60, 262)), s.add((r.x1 + 60, 262))        # over both borders of the cell
    got = d.rub(0, s, words=True)
    here, else_ = changed(base, look(d), r)
    assert here > 150 and else_ == 0 and not got.empty
    assert not any("40721" in x.text for x in d.lines(0)) and any("58936" in x.text for x in d.lines(0))
    x = look(d)[500:540, 575:585].min((1, 2))
    assert x.max() < 130        # the line in the middle of the table
    d.undo()
    d.rub(0, s)     # the plain eraser takes that too
    assert look(d)[510:530, 575:585].min() > 150


def test_the_plain_eraser_takes_everything_and_spares_the_paper(pages):
    """Letters come off their paper, which stays as it is; what is no letter goes like on any other scan."""
    d = opened(pages)
    d.take_apart(0)
    _, _, _, r = find(d, "Please")
    g = rub.grid_at(rub.placed(d.pdf[0]), r.tl)
    under = rub.seen(rub.without_words(d.pdf[0])[0], g, g.cells(r)).astype(int)

    def rubbed(a, b, size):
        s = rub.Stroke(g, int(size / g.sx))
        s.add(a), s.add(b)
        return d.rub(0, s)
    n = len(rub.placed(d.pdf[0]))
    got = rubbed((r.x0, (r.y0 + r.y1) / 2), (r.x1, (r.y0 + r.y1) / 2), 24)
    assert not got.empty and not any("Please" in x.text for x in d.lines(0))
    assert np.abs(rub.seen(d.pdf[0], g, g.cells(r)).astype(int) - under).max() == 0 and len(rub.placed(d.pdf[0])) <= n       # no patch
    before = look(d)
    assert before[555:565, 300:380].min() < 130          # the line between two rows is no letter
    rubbed((150, 280), (190, 280), 8)
    after = look(d)
    assert after[550:570, 300:380].min() > 170
    assert changed(before, after, pymupdf.Rect(146, 274, 196, 286))[1] == 0


def test_a_page_stored_sideways():
    s, q = a_scan(), pymupdf.open()
    im = s.pdf.extract_image(s.pdf[0].get_images()[0][0])["image"]
    p = q.new_page(width=842, height=595)
    p.insert_image(p.rect, stream=im, rotate=90)
    p.set_rotation(90)
    d = Document(pymupdf.open("pdf", q.tobytes()))
    d.pdf[0].insert_text(pymupdf.Point(90, 110) * d.pdf[0].derotation_matrix, "Delivery of spare parts to the new site", fontsize=16, fontname="tiro", render_mode=3, rotate=90)
    before = look(d)
    assert d.take_apart(0) >= 8
    base = look(d)
    assert np.abs(base - before).mean() < 1.5
    ln, a, b, r = find(d, "spare")
    d.delete_words(0, [(ln, a, b)])
    here, else_ = changed(base, look(d), r)
    assert here > 150 and else_ == 0


def test_a_new_row_can_be_taken_apart_too(pages):
    d = opened(pages)
    n = d.take_apart(0)
    d.add_row(0, d.tables(0)[0], 1)         # this draws the table anew
    assert len(words(d)) < n and [x.text for x in d.lines(0)] == [x.text for x in opened(pages).lines(0)]
    assert d.take_apart(0) == n == len(words(d))
    base, (ln, a, b, r) = look(d), find(d, "Palm")
    d.delete_words(0, [(ln, a, b)])
    here, else_ = changed(base, look(d), r)
    assert here > 100 and else_ == 0 and len(words(d)) == n - 1


def test_what_is_erased_is_gone_from_the_file(pages, tmp_path):
    d = opened(pages)
    d.take_apart(0)
    ln, a, b, r = find(d, "QX1W40721")
    d.delete_words(0, [(ln, a, b)])
    d.save(str(tmp_path / "x.pdf"))
    e = Document.open(str(tmp_path / "x.pdf"))
    assert len(words(e)) == len(words(d)) and "40721" not in e.pdf[0].get_text()
    # every picture that is left in the file, drawn over the whole of a page: none shows it
    seen = []
    for x in range(1, e.pdf.xref_length()):
        if e.pdf.xref_get_key(x, "Subtype")[1] == "/Image" and e.pdf.xref_get_key(x, "ColorSpace")[1] != "/DeviceGray" and int(e.pdf.xref_get_key(x, "Width")[1]) > 1000:
            px = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(e.pdf, x))
            p = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3)
            k = px.width / 595
            seen.append(int(p[int((r.y0 + 2) * k):int((r.y1 - 2) * k), int(r.x0 * k):int(r.x1 * k)].min()))
    assert len(seen) == 1 and seen[0] > 160
    e.compress(dpi=120, quality=60)
    assert len(words(e)) == len(words(d))       # they are words still


def test_in_the_window(win, pages, tmp_path):  # noqa: F811
    f = tmp_path / "x.pdf"
    f.write_bytes(pages["scan"])
    assert win.open_files([str(f)])
    spin(limit=0.3)
    v, c = win.view, win.view.canvas
    before = look(c.doc)
    win.take_apart()
    spin(lambda: c.is_apart(0), 20)
    assert c.is_apart(0) and c.doc.history()[1] == 1 and v.tips[0][0] == "apart"
    n, (ln, a, b, r) = len(words(c.doc)), find(c.doc, "Valley")
    m = c.to_view(0, r).center().toPoint()
    QTest.mouseClick(c.viewport(), LEFT, NONE, m)
    spin(limit=0.05)
    assert c.selected_text() == "Valley"
    # it is dragged as it is: no handle needed
    QTest.mousePress(c.viewport(), LEFT, NONE, m)
    for k in range(1, 5):
        QTest.mouseMove(c.viewport(), m + QPoint(0, 30 * k))
        spin(limit=0.02)
    QTest.mouseRelease(c.viewport(), LEFT, NONE, m + QPoint(0, 120))
    spin(limit=0.1)
    now, *_, q = find(c.doc, "Valley")
    assert abs(now.baseline - ln.baseline - 120 / c.zoom) < 0.6 and abs(q.x0 - r.x0) < 0.6 and len(words(c.doc)) == n
    win.undo()
    spin(limit=0.1)
    QTest.mouseClick(c.viewport(), LEFT, NONE, m)
    QTest.keyClick(c, Qt.Key.Key_Delete)
    assert len(words(c.doc)) == n - 1
    # new words look like those around them
    c.edit_text_box(0, pymupdf.Rect(90, 520, 400, 545))
    assert c.editor.ts.exact and 13 < c.editor.ts.size < 19
    QTest.keyClicks(c.editor, "Received")
    c.commit_editor()
    spin(limit=0.05)
    assert len(words(c.doc)) == n and find(c.doc, "Received")[0].hidden and c.text_style.exact is None
    c.set_tool("eraser")
    assert c.b_words.isVisibleTo(c.strip) and not c.b_words.isChecked()       # an eraser erases, whatever there is
    c.b_words.click()
    said, line = [], c.to_view(0, pymupdf.Rect(150, 280, 170, 280))
    c.message.connect(said.append)
    n = look(c.doc)
    QTest.mousePress(c.viewport(), LEFT, NONE, line.topLeft().toPoint())
    QTest.mouseMove(c.viewport(), line.topRight().toPoint())
    QTest.mouseRelease(c.viewport(), LEFT, NONE, line.topRight().toPoint())
    assert len(said) == 1 and ("Letters only" in said[0] or "الكلام بس" in said[0]) and np.abs(look(c.doc) - n).max() == 0
    c.b_words.click()
    c.set_tool("smart")
    win._bare(v, [0])
    assert not words(c.doc) and not c.lines(0)
    while c.doc.undo_label:
        win.undo()
    assert np.abs(look(c.doc) - before).max() == 0 and c.lines(0) and not c.is_apart(0)
    assert not win.problems


def test_from_the_ocr_dialog(win, tmp_path):  # noqa: F811
    """Read, and taken apart in the same step."""
    a_scan().pdf.save(str(tmp_path / "s.pdf"))
    assert win.open_files([str(tmp_path / "s.pdf")])
    spin(limit=0.2)
    c, seen = win.view.canvas, []

    def answer():
        x = QApplication.activeModalWidget()
        if x and x not in seen:
            seen.append(x)
            (x.accept if len(seen) == 1 else x.reject)()        # the dialog, and the text that was read
    t = QTimer()
    t.timeout.connect(answer)
    t.start(50)
    win.ocr_document()
    spin(lambda: len(seen) > 1 and c.is_apart(0), 30)
    t.stop()
    assert c.is_apart(0) and c.doc.history()[1] == 1 and len(words(c.doc)) >= 15 and not win.problems
    win.undo()
    assert not c.is_apart(0) and not words(c.doc)


def test_a_page_that_is_no_scan_is_left_alone(win, tmp_path):  # noqa: F811
    d = Document.blank(1)
    d.pdf[0].insert_text((90, 140), "Plain text", fontsize=14)
    d.pdf.save(str(tmp_path / "p.pdf"))
    assert win.open_files([str(tmp_path / "p.pdf")])
    spin(limit=0.1)
    win.take_apart()
    win.take_apart(bare=True)
    assert win.view.doc.version == 0 and not win.job and not win.problems
