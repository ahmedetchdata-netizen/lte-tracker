"""Pages in layers: a picture of the paper, and over it the letters. Whatever is done to a picture, nothing may vanish under it."""
import zipfile

import numpy as np
import pymupdf
import pytest
from pymupdf import mupdf
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from qalam import content, rub
from qalam.document import Document
from qalam.scan import blur, to_png
from test_ui import LEFT, NONE, app, spin, win  # noqa: F401

LINES = ["Request no. QX1W40721", "Delivery of spare parts to site", "Item one   12   box", "Item two   7   box", "Please confirm the date"]
W, H = 595, 842


def letters(p):
    for i, t in enumerate(LINES):
        p.insert_text((90, 140 + i * 70), t, fontsize=16)


def paint(p, xref, color, box, before=b"", after=b""):
    """Draw a picture that has no colours of its own."""
    names, c, b = content.Names(p.parent, p.xref), p.get_contents()[-1], pymupdf.Rect(box)
    name = names.add("XObject", mupdf.pdf_new_indirect(names.raw, xref, 0))
    p.parent.update_stream(c, p.parent.xref_stream(c) + b"\nq " + before + f"{color} rg {b.width} 0 0 {b.height} {b.x0} {H - b.y1} cm /{name} Do".encode() + after + b" Q\n")


def stencil(d, mask):
    x = d.get_new_xref()
    d.update_object(x, f"<</Type/XObject/Subtype/Image/Width {mask.shape[1]}/Height {mask.shape[0]}/BitsPerComponent 1/ImageMask true/Decode[1 0]>>")
    d.update_stream(x, np.packbits(mask, axis=1).tobytes(), new=True)
    return x


def page_of(kind) -> Document:
    """fonts: the letters are letters. stencil, strips: they are pictures. Their shadow is left in the paper, as scanners do it."""
    q = pymupdf.open()
    letters(q.new_page(width=W, height=H))
    px = q[0].get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    ink = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width] < 128
    ghost = blur(ink[::3, ::3].astype(np.float32), 2.0)[..., None]
    d = pymupdf.open()
    p = d.new_page(width=W, height=H)
    p.insert_image(p.rect, stream=to_png(np.clip(235 - ghost * 25, 0, 255).repeat(3, 2), "JPEG", 85), keep_proportion=False)
    if kind == "fonts":
        letters(p)
    elif kind == "stencil":
        paint(p, stencil(d, ink), "0.05 0.05 0.12", p.rect)
    else:
        h = len(ink)
        for i in range(5):
            a, b = int(h * (0.12 + i * 0.0835)), int(h * (0.12 + (i + 1) * 0.0835))
            p.insert_image((0, a / h * H, W, b / h * H), stream=to_png(np.full((b - a, 60, 3), (15, 15, 30), np.uint8)),
                           mask=to_png((ink[a:b] * 255).astype(np.uint8)), keep_proportion=False)
    return Document(d)


def look(d, dpi=144):
    px = d.pdf[0].get_pixmap(dpi=dpi, alpha=False)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3).astype(int)


def dark(a) -> int:
    return int((a.max(-1) < 90).sum())


def red(a) -> int:
    return int(((a[..., 0] > 150) & (a[..., 1] < 110)).sum())


KINDS = ["fonts", "stencil", "strips"]


@pytest.mark.parametrize("kind", KINDS)
def test_moving_the_paper_does_not_cover_the_letters(kind):
    d = page_of(kind)
    before, im = look(d), d.images(0)[0]
    assert dark(before) > 5000 and im["ground"]
    d.move_image(0, im, im["rect"] + (1, 0, 1, 0))
    assert abs(dark(look(d)) - dark(before)) < 0.05 * dark(before)
    d.undo()
    assert np.abs(look(d) - before).max() == 0
    # its size
    d.move_image(0, im, (0, 0, W / 2, H / 2))
    left = dark(look(d))
    assert abs(left - dark(before)) < 0.1 * dark(before) if kind == "fonts" else 0.1 * dark(before) < left < 0.3 * dark(before)      # letters in pictures go along


@pytest.mark.parametrize("kind", KINDS)
def test_other_work_on_the_paper_does_not_cover_the_letters(kind):
    d = page_of(kind)
    d.pdf[0].insert_text((330, 700), "TYPED LATER", fontsize=16, color=(1, 0, 0))
    before, im = look(d), d.images(0)[0]
    paper = np.full((50, 40, 3), 240, np.uint8)
    for do, stays in ((lambda: d.rotate_image(0, im), True), (lambda: d.crop_image(0, im, (0, 0, W, 800)), True),
                      (lambda: d.cut_background(0, im), True), (lambda: d.swap_image(0, im, to_png(paper)), kind == "fonts"),
                      (lambda: d.delete_image(0, im), kind == "fonts")):
        do()
        now = look(d)
        assert dark(now) > 0.6 * dark(before) if stays else dark(now) == 0
        assert abs(red(now) - red(before)) < 0.05 * red(before)         # once, not twice and not covered
        d.undo()
        assert np.abs(look(d) - before).max() == 0


@pytest.mark.parametrize("kind", ["stencil", "strips"])
def test_what_was_wiped_in_a_layered_scan_stays_wiped(kind):
    d = page_of(kind)
    r = pymupdf.Rect(88, 194, 210, 216)
    g = rub.grid_at(rub.placed(d.pdf[0]), r.tl)
    s = rub.Stroke(g, int(26 / g.sx))
    s.add((r.x0, 205)), s.add((r.x1, 205))
    before = look(d)
    d.rub(0, s)

    def there(a, dx=0):
        return dark(a[int(r.y0 * 2):int(r.y1 * 2), int((r.x0 + dx) * 2):int((r.x1 + dx) * 2)])
    now = look(d)
    assert there(before) > 300 and there(now) == 0 and dark(now) > 0.7 * dark(before)
    im = d.images(0)[0]
    d.move_image(0, im, im["rect"] + (20, 0, 20, 0))
    assert there(look(d), 20) == 0 and dark(look(d)) > 0.7 * dark(before)
    d.crop_image(0, d.images(0)[0], (0, 0, W, 800))
    assert there(look(d), 20) == 0 and dark(look(d)) > 0.7 * dark(before)


def test_the_picture_alone_is_the_whole_scan_and_only_that(tmp_path):
    d = page_of("strips")
    d.pdf[0].insert_text((330, 700), "TYPED LATER", fontsize=16, color=(1, 0, 0))
    px = pymupdf.Pixmap(d.seen_image(0, d.images(0)[0]))
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3).astype(int)
    assert red(a) == 0 and dark(a) > 5000
    d.export_docx([0], str(tmp_path / "x.docx"))
    with zipfile.ZipFile(tmp_path / "x.docx") as z:
        assert sum("media/" in n for n in z.namelist()) == 1


def small(d):
    """A ring painted in red."""
    y, x = np.mgrid[:120, :160]
    far = (y - 60) ** 2 + (x - 80) ** 2
    return stencil(d, (far < 55 ** 2) & (far > 30 ** 2))


def test_a_small_picture_under_words_stays_under_them():
    pdf = pymupdf.open()
    p = pdf.new_page(width=W, height=H)
    p.insert_image((300, 100, 400, 175), stream=to_png(np.full((60, 80, 3), (90, 160, 90), np.uint8)))
    p.insert_text((310, 140), "CAPTION", fontsize=14, color=(1, 0, 0))
    p.insert_image((300, 300, 400, 375), stream=to_png(np.full((60, 80, 3), (90, 90, 200), np.uint8)))
    p.insert_text((300, 500), "OTHER WORDS", fontsize=14)
    paint(p, small(pdf), "0.8 0.1 0.1", (60, 117, 160, 192))
    d = Document(pdf)
    before = look(d)
    under, free, ring = d.images(0)
    assert not any(i["ground"] or i["layer"] for i in (under, free, ring))
    d.move_image(0, under, under["rect"] + (5, 5, 5, 5))
    assert abs(red(look(d)) - red(before)) < 0.05 * red(before)       # the caption is still over it
    d.undo()
    d.move_image(0, free, (290, 480, 420, 520))       # what lay under nothing stays in sight, also over other words
    now = look(d)
    assert np.abs(now[970:1030, 590:830] - (90, 90, 200)).max() < 4
    d.undo()
    # a picture without colours of its own keeps the one it was painted in
    d.move_image(0, ring, ring["rect"] + (100, 400, 100, 400))
    now = look(d)
    assert red(now) == red(before) and dark(now) == dark(before) and now[2 * 117:2 * 192, 2 * 60:2 * 160].min() == 255
    d.undo()
    d.rotate_image(0, ring)
    assert abs(red(look(d)) - red(before)) < 0.03 * red(before)


@pytest.mark.parametrize("turn", [0, 90])
def test_a_picture_seen_through_a_window_is_not_cut_off_when_it_moves(turn):
    pdf = pymupdf.open()
    p = pdf.new_page(width=W, height=H)
    x = small(pdf)
    p.insert_text((90, 60), "HEAD", fontsize=14)
    paint(p, x, "0.8 0.1 0.1", (60, 117, 160, 192), before=b"50 640 120 95 re W n q ", after=b" Q 0 0 1 rg 60 645 100 10 re f")
    p.insert_text((90, 160), "OVER", fontsize=14)
    p.set_rotation(turn)
    d = Document(pdf)
    ring = d.images(0)[0]
    count = red(look(d))
    r = ring["rect"]
    d.move_image(0, ring, r + (100, 200, 100, 200) if not turn else (300, 300, 300 + r.width, 300 + r.height))
    now = look(d)
    assert red(now) >= 0.97 * count and dark(now) > 100
    blue = (now[..., 2] > 200) & (now[..., 0] < 60)
    assert blue.sum() == 200 * 20       # what came after it in the same window is where it was


def test_the_page_itself_is_not_grabbed_by_a_click(win, tmp_path):  # noqa: F811
    d = page_of("fonts")
    d.pdf.save(tmp_path / "x.pdf")
    assert win.open_files([str(tmp_path / "x.pdf")])
    spin(limit=0.3)
    c = win.view.canvas
    v, before = c.viewport(), look(c.doc)
    a = c.to_view(0, pymupdf.Rect(300, 300, 300, 300)).topLeft().toPoint()
    for ways in ((), (QPoint(12, 9), QPoint(30, 20))):
        QTest.mousePress(v, LEFT, NONE, a)
        for w in ways:
            QTest.mouseMove(v, a + w)
            spin(limit=0.02)
        QTest.mouseRelease(v, LEFT, NONE, a + (ways[-1] if ways else QPoint(0, 0)))
        spin(limit=0.05)
        assert not c.sel or c.sel["kind"] != "image"
        for k in (Qt.Key.Key_Down, Qt.Key.Key_Right, Qt.Key.Key_Delete):
            QTest.keyClick(c, k)
    assert c.doc.version == 0 and np.abs(look(c.doc) - before).max() == 0
    # but it can be, on purpose
    c.select_ground()
    assert c.sel["kind"] == "image"
    QTest.keyClick(c, Qt.Key.Key_Right)
    spin(limit=0.1)
    assert c.doc.version > 0 and dark(look(c.doc)) == dark(before) and c.sel["kind"] == "image"
    assert not win.problems
