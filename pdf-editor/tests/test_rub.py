"""The eraser: exactly the pixels under it go, and nothing around them, least of all a whole background."""
import numpy as np
import pymupdf
import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qalam import rub
from qalam.document import Document
from qalam.scan import to_png
from test_ui import LEFT, NONE, app, spin, win  # noqa: F401

W, H = 1654, 2339           # A4 at 200 dpi
K = 72 / 200


def paper(seed=0, grain=4.0, colour=(232, 228, 220)):
    a = np.broadcast_to(np.array(colour, float), (H, W, 3)) + np.random.default_rng(seed).normal(0, grain, (H, W, 1))
    a = a.copy()
    a[400:470, 200:1400] += np.array((60, 90, 140)) - np.array(colour)        # a blue band with white blocks
    for i in range(8):
        a[415:455, 300 + 60 * i:330 + 60 * i] = 250
    for i in range(20):                 # "letters" on paper
        a[600:640, 300 + 40 * i:312 + 40 * i] = 35
        a[628:640, 300 + 40 * i:330 + 40 * i] = 35
    a[700:703, 200:1400] = 40
    return np.clip(a, 0, 255).astype(np.uint8)


def scan(a=None, rect=None, size=(W * K, H * K), fmt="PNG"):
    d = pymupdf.open()
    p = d.new_page(width=size[0], height=size[1])
    p.insert_image(rect or p.rect, stream=to_png(paper() if a is None else a, fmt, 90 if fmt == "JPEG" else -1), keep_proportion=False)
    return Document(d)


def look(d, n=0, dpi=72, annots=True):
    px = d.pdf[n].get_pixmap(dpi=dpi, alpha=False, annots=annots, colorspace=pymupdf.csRGB)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3).astype(int)


def grid(d, p=(100, 100), n=0):
    return rub.grid_at(rub.placed(d.pdf[n]), p)


def stroke(g, cells, size=1, round_=False):
    s = rub.Stroke(g, size, round_)
    for i, j in cells:
        s.add((g.x + (i + 0.5) * g.sx, g.y + (j + 0.5) * g.sy))
    return s


def elsewhere(before, after, box, slack=3):
    """How much of the page outside a box changed."""
    m = np.abs(before - after).max(-1) > 12
    x0, y0, x1, y1 = (int(v) for v in box)
    m[max(0, y0 - slack):y1 + slack, max(0, x0 - slack):x1 + slack] = False
    return m.mean()


# ---------------------------------------------------------------- backgrounds stay

def coloured():
    d = pymupdf.open()
    p = d.new_page()
    p.draw_rect(p.rect, fill=(.93, .96, 1), color=None)
    p.draw_rect((60, 60, 530, 200), fill=(.2, .4, .7), color=None)
    p.draw_rect((60, 250, 530, 400), color=(0, 0, 0))
    for i in range(1, 5):
        p.draw_line((60, 250 + i * 30), (530, 250 + i * 30))
    p.insert_text((80, 120), "HEADER QX1W40721", color=(1, 1, 1), fontsize=20)
    p.insert_text((80, 270), "part 0 101", fontsize=12)
    return Document(d)


@pytest.mark.parametrize("box", [(100, 100, 180, 130), (70, 240, 120, 275)])
def test_hiding_leaves_the_background(box):
    d = coloured()
    before = look(d)
    d.redact(0, [pymupdf.Rect(box)])
    after = look(d)
    assert elsewhere(before, after, box, 14) == 0       # a letter goes as a whole
    x0, y0, x1, y1 = box
    assert after[y0 + 2:y1 - 2, x0 + 2:x1 - 2].max() == 0


def test_hiding_takes_drawn_letters_along():
    d = pymupdf.open()
    p = d.new_page()
    sh = p.new_shape()
    sh.draw_bezier((100, 100), (130, 60), (160, 160), (190, 100))        # inside the box
    sh.finish(color=(0, 0, 0))
    sh.draw_polyline([(50, 300), (120, 330), (150, 310), (180, 340), (260, 300)])     # goes through it
    sh.finish(color=(0, 0, 0), closePath=False)
    sh.commit()
    d = Document(d)
    before = look(d)
    d.redact(0, [pymupdf.Rect(90, 50, 200, 170), pymupdf.Rect(100, 290, 200, 350)])
    assert elsewhere(before[:260], look(d)[:260], (90, 50, 200, 170)) == 0
    assert elsewhere(before[260:], look(d)[260:], (100, 30, 200, 90)) < 0.0005
    points = [tuple(map(round, p)) for x in d.pdf[0].get_drawings() if not x.get("fill") for i in x["items"] for p in i[1:] if isinstance(p, pymupdf.Point)]
    assert (150, 310) not in points and all(not (105 < x < 195 and 295 < y < 345) for x, y in points)      # not even under the black


def signature():
    a = np.zeros((60, 160, 4), np.uint8)
    a[20:40, 10:150] = 20, 40, 160, 255
    return a


@pytest.mark.parametrize("act", ["move", "delete", "rotate", "crop", "swap"])
def test_a_picture_on_a_scan_leaves_the_scan(act):
    d = scan()
    bare, r = look(d), pymupdf.Rect(200, 300, 300, 340)
    d.add_image(0, r, to_png(signature()))
    im = next(i for i in d.images(0) if i["rect"].width < 200)
    if act == "move":
        d.move_image(0, im, r + (100, 100, 100, 100))
    elif act == "delete":
        d.delete_image(0, im)
        assert np.abs(look(d) - bare).max() == 0
    elif act == "rotate":
        d.rotate_image(0, im)
    elif act == "crop":
        d.crop_image(0, im, (210, 305, 280, 330))
    else:
        d.swap_image(0, im, to_png(signature()))
    assert elsewhere(bare, look(d), r + ((0, 0, 100, 100) if act == "move" else (-40, -40, 40, 40))) == 0
    if act == "move":
        assert np.abs(look(d)[300:340, 200:299] - bare[300:340, 200:299]).max() == 0       # nor a trace where it was


def test_the_same_picture_twice_in_one_place():
    d = scan()
    r = pymupdf.Rect(200, 300, 300, 340)
    d.add_image(0, r, to_png(signature()))
    red = signature()
    red[..., :3] = red[..., :3][..., ::-1]
    d.add_image(0, r, to_png(red))
    low, top = [i for i in d.images(0) if i["rect"].width < 200]
    d.delete_image(0, low)
    assert look(d)[320, 250, 0] > 100 > look(d)[320, 250, 2]        # the red one on top is still there


# ---------------------------------------------------------------- single pixels

@pytest.mark.parametrize("rect", [None, (31.7, 22.3, 580.1, 800.9)])
@pytest.mark.parametrize("size, round_", [(1, False), (2, False), (7, True), (20, False)])
def test_only_what_is_under_it(rect, size, round_):
    a = paper()
    d = scan(a, pymupdf.Rect(rect) if rect else None)
    g = grid(d, (300, 300))
    assert (g.w, g.h) == (W, H)
    s = stroke(g, [(500, 630), (560, 612), (540, 660)], size, round_)
    w = (450, 560, 620, 720)
    under = s.mask(w)
    d.rub(0, s)
    after = rub.seen(d.pdf[0], g, w).astype(int)
    old = a[w[1]:w[3], w[0]:w[2]].astype(int)
    assert (after[~under] == old[~under]).all()
    assert after[under].min() > 195 and np.abs(after[under].mean(0) - (232, 228, 220)).max() < 3       # the colour of the paper
    if size > 2:
        assert 2 < after[under].std(0).max() < 7        # and its grain


def test_one_click_is_one_pixel():
    a = paper(grain=0)
    d = scan(a)
    g = grid(d)
    d.rub(0, stroke(g, [(305, 610)]))
    got = rub.seen(d.pdf[0], g, (0, 0, W, H)).astype(int)
    changed = np.argwhere(np.abs(got - a).max(-1) > 0)
    assert changed.tolist() == [[610, 305]] and (got[610, 305] == (232, 228, 220)).all()


def test_a_coloured_band_keeps_its_colour():
    a = paper()
    d = scan(a)
    g = grid(d)
    d.rub(0, stroke(g, [(300, 435), (400, 435)], 60))
    got = rub.seen(d.pdf[0], g, (280, 410, 420, 460)).astype(float)
    assert np.abs(got.mean((0, 1)) - (60, 90, 140)).max() < 3
    d.rub(0, stroke(g, [(300, 435), (400, 435)], 50))       # once more over the clean place: still blue
    got = rub.seen(d.pdf[0], g, (280, 410, 420, 460)).astype(float)
    assert np.abs(got.mean((0, 1)) - (60, 90, 140)).max() < 3


def test_the_black_edge_of_a_copy():
    a = paper()
    a[:, :50] = 15
    d = scan(a)
    g = grid(d)
    d.rub(0, stroke(g, [(20, 1000), (20, 1300)], 60))
    got = rub.seen(d.pdf[0], g, (0, 1000, 50, 1300)).astype(float)
    assert np.abs(got.mean((0, 1)) - (232, 228, 220)).max() < 5


def test_across_a_border_of_two_colours():
    a = paper(grain=2)
    d = scan(a)
    g = grid(d)
    d.rub(0, stroke(g, [(900, 350), (1100, 530)], 30))      # slanted, through the whole band
    got = rub.seen(d.pdf[0], g, (850, 340, 1150, 540)).astype(int)
    want = a[340:540, 850:1150].astype(int)
    assert (np.abs(got - want).max(-1) > 40).mean() < 0.004


def test_light_that_falls_off():
    y, x = np.mgrid[:H, :W]
    light = 0.55 + 0.45 * np.exp(-((x - 500) ** 2 + (y - 700) ** 2) / 900 ** 2)
    a = np.clip(np.array((235, 230, 222)) * light[..., None] + np.random.default_rng(1).normal(0, 4, (H, W, 1)), 0, 255)
    clean = a.copy()
    a[900:940, 700:1300] = 50
    d = scan(a, fmt="JPEG")
    g = grid(d)
    d.rub(0, stroke(g, [(690, 920), (1310, 920)], 56, True))
    got = rub.seen(d.pdf[0], g, (680, 890, 1320, 950)).astype(float)
    off = got - clean[890:950, 680:1320]
    bands = off[:, :600].reshape(60, 10, 60, 3).mean((0, 2))
    assert np.abs(bands).max() < 3.5        # everywhere as light as the paper was


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_turned_page(turn):
    a = paper()
    d = scan(a)
    d.pdf[0].set_rotation(turn)
    before = look(d, dpi=200)
    g = grid(d)
    ink = before.max(-1) < 60
    j, i = np.argwhere(ink & np.roll(ink, 3, 0) & np.roll(ink, 3, 1) & np.roll(ink, -3, 0) & np.roll(ink, -3, 1))[500]
    s = stroke(g, [(i, j)], 3)
    d.rub(0, s)
    after = look(d, dpi=200)
    changed = np.argwhere(np.abs(after - before).max(-1) > 20)
    assert 6 <= len(changed) <= 16 and np.abs(changed - (j, i)).max() <= 2 and after[j, i].min() > 200


def test_wiping_leaves_no_dark_rim():
    d = scan(paper(grain=1))
    g = grid(d)
    d.rub(0, stroke(g, [(280, 620), (700, 610), (1100, 640)], 90))
    for dpi in (60, 97, 126):
        got = look(d, dpi=dpi)
        k = dpi / 200
        assert got[round(560 * k):round(690 * k), round(260 * k):round(1130 * k)].min() > 212


def test_a_long_stroke_does_not_take_long():
    import time
    d = scan(fmt="JPEG")
    t = time.time()
    d.rub(0, stroke(grid(d), [(100, 200), (1500, 2100)], 40))
    assert time.time() - t < 12


def test_undo_brings_it_all_back():
    d = scan()
    before = look(d)
    d.rub(0, stroke(grid(d), [(300, 620), (900, 620)], 50))
    assert np.abs(look(d) - before).max() > 100
    assert d.undo_label == "erase" and d.undo() and np.abs(look(d) - before).max() == 0


# ---------------------------------------------------------------- pictures lying on a page

def test_pixels_of_a_signature():
    d = scan()
    bare = look(d)
    r = pymupdf.Rect(105, 200, 265, 260)        # over the letters
    a = signature()
    d.add_image(0, r, to_png(a))
    g = grid(d, (110, 230))
    assert (g.w, g.h) == (160, 60)
    d.rub(0, stroke(g, [(40, 30), (60, 30)], 10))
    got = look(d)
    hole = got[226:234, 146:164]
    assert np.abs(hole - bare[226:234, 146:164]).max() == 0          # what was under it is there again
    assert len(d.images(0)) == 2
    im = d.images(0)[-1]
    d.move_image(0, im, r + (0, 200, 0, 200))
    assert np.abs(look(d)[:380] - bare[:380]).max() == 0        # the hole went along, nothing stayed
    assert np.abs(look(d)[426:434, 146:164] - bare[426:434, 146:164]).max() == 0
    # where the signature is transparent, what lies below is meant
    d.rub(0, stroke(grid(d, (110, 402)), [(2, 2), (6, 2)], 3))
    assert len(rub.placed(d.pdf[0])) == 3


def test_pixels_of_a_photograph():
    a = np.full((200, 300, 3), (90, 140, 90), np.uint8)
    a[80:120, 100:200] = 240, 60, 60
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page()
    d = Document(doc)
    r = pymupdf.Rect(100, 100, 400, 300)
    d.add_image(0, r, to_png(a))
    d.rub(0, stroke(grid(d, (150, 150)), [(110, 100), (190, 100)], 50))
    assert np.abs(look(d)[110:290, 110:390] - (90, 140, 90)).max() < 3
    d.move_image(0, d.images(0)[0], r + (0, 300, 0, 300))
    assert look(d)[100:300].min() == 255
    # shown on two pages: only the one in front changes
    d = Document(pymupdf.open())
    d.insert_blank(0), d.insert_blank(1)
    x = d.pdf[0].insert_image(r, stream=to_png(a))
    d.pdf[1].insert_image(r, xref=x)
    other = look(d, 1)
    d.rub(0, stroke(grid(d, (150, 150)), [(110, 100), (190, 100)], 50))
    assert np.abs(look(d, 1) - other).max() == 0 and look(d)[200, 250, 0] < 100


def test_what_was_wiped_stays_wiped(tmp_path):
    """Not only on the page: in Word, in a copy of the picture, when it is moved, in a smaller file."""
    import zipfile
    a = paper()
    d = scan(a, fmt="JPEG")
    d.rub(0, stroke(grid(d), [(300, 620), (1115, 620)], 56))
    wiped = look(d)

    def shows(data):
        from qalam.scan import to_array
        got = to_array(data)[..., :3].astype(int)
        assert got.shape == a.shape and got[594:646, 296:1118].min() > 190 and np.abs(got[405:465, 210:1390] - a[405:465, 210:1390].astype(int)).mean() < 6
    shows(d.seen_image(0, d.images(0)[0]))
    d.export_docx([0], str(tmp_path / "x.docx"))
    with zipfile.ZipFile(tmp_path / "x.docx") as z:
        shows(z.read(next(x for x in z.namelist() if "media/" in x)))
    d.compress(dpi=100, quality=70)
    assert len(d.images(0)) == 1 and look(d)[215:230, 107:400].min() > 185      # still one picture and its patches
    d.undo()
    r = d.pdf[0].rect
    d.move_image(0, d.images(0)[0], (0, 0, r.width / 2, r.height / 2))
    got = look(d)
    assert len(rub.placed(d.pdf[0])) == 1 and got[430:, 300:].min() == 255 and got[108:115, 54:200].min() > 190
    d.undo()
    assert np.abs(look(d) - wiped).max() == 0
    d.delete_image(0, d.images(0)[0])
    assert look(d).min() == 255 and not rub.placed(d.pdf[0])        # no patches left hanging in the air


# ---------------------------------------------------------------- parts of a pixel

def free(g, cells, size):
    """cells: places in pixels, 3.5 is the middle of the fourth"""
    s = rub.Free(g, size)
    for u, v in cells:
        s.add((g.x + u * g.sx, g.y + v * g.sy))
    return s


def close(d, g, cells, k=64, n=0):
    """Some pixels of the page, each drawn with k x k."""
    m, (ox, oy) = g.zoomed(k)
    px = d.pdf[n].get_pixmap(matrix=m, clip=g.rect(*cells), alpha=False, colorspace=pymupdf.csRGB)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3).astype(int)
    x, y = ox + cells[0] * k - px.x, oy + cells[1] * k - px.y
    return a[y:y + (cells[3] - cells[1]) * k, x:x + (cells[2] - cells[0]) * k]


def test_a_dot_inside_a_pixel():
    d = scan(paper(grain=0))
    g = grid(d)
    before = close(d, g, (302, 608, 308, 614))
    d.rub(0, free(g, [(305.7, 610.3)], 0.4))
    after = close(d, g, (302, 608, 308, 614))
    y, x = np.mgrid[:384, :384] / 64 + 0.5 / 64
    far = np.hypot(x - 3.7, y - 2.3)
    assert np.abs(after - before)[far > 0.2 + 0.05].max() < 8             # the rest of this very pixel stays black
    assert after[far < 0.2 - 0.05].min() > 215 and before.max() < 60


def test_half_a_pixel():
    d = scan(paper(grain=0))
    g = grid(d)
    for v in np.arange(610.05, 610.96, 0.05):       # row by row over its left half
        d.rub(0, free(g, [(305.05, v), (305.45, v)], 0.1))
    got = close(d, g, (304, 609, 307, 612)).mean(-1)
    assert got[70:122, 68:92].min() > 190 and got[70:122, 100:190].max() < 60 and got[70:122, :60].max() < 60


def test_a_free_line_over_many_pixels():
    a = paper()
    d = scan(a)
    g = grid(d)
    d.rub(0, free(g, [(290, 590), (700, 655), (1120, 600)], 24.5))
    s = free(g, [(290, 590), (700, 655), (1120, 600)], 24.5)
    w = (260, 560, 1150, 690)
    cover = s.cover(w, 8).reshape(130, 8, 890, 8).mean((1, 3)) / 255
    got = close(d, g, w, 8)[4::8, 4::8]
    old = a[w[1]:w[3], w[0]:w[2]].astype(int)
    assert np.abs(got - old)[cover == 0].max() <= 2
    got = rub.seen(d.pdf[0], g, w).astype(int)
    assert got[cover == 1].min() > 195 and np.abs(got[cover == 1].mean(0) - (232, 228, 220)).max() < 3
    assert np.abs(got - look(d, dpi=200)[w[1]:w[3], w[0]:w[2]]).mean() < 3


def test_a_free_stroke_across_the_page_has_no_gaps():
    import time
    d = scan(np.full((H, W, 3), 60, np.uint8))
    g = grid(d)
    a = np.full((H, W, 3), 60, np.uint8)
    a[100:200, 100:1500] = 230
    d = scan(a)
    t = time.time()
    d.rub(0, free(g, [(100, 150), (1500, 150)], 40))
    d.rub(0, free(g, [(50, 1000), (1600, 1900)], 7.5))
    assert time.time() - t < 12
    far = look(d, dpi=300)
    line = [far[round((1000 + 900 * t) * 1.5), round((50 + 1550 * t) * 1.5)] for t in np.linspace(0.01, 0.99, 900)]
    assert np.ptp(np.array(line), 0).max() < 12


def test_dots_in_a_signature():
    d = scan()
    r = pymupdf.Rect(105, 200, 265, 260)
    d.add_image(0, r, to_png(signature()))
    g = grid(d, (110, 230))
    old, below = close(d, g, (40, 28, 44, 32)), close(scan(), g, (40, 28, 44, 32))
    d.rub(0, free(g, [(42.5, 30.5)], 0.5))
    got = close(d, g, (40, 28, 44, 32))
    y, x = np.mgrid[:256, :256] / 64 + 0.5 / 64
    far = np.hypot(x - 2.5, y - 2.5)
    assert np.abs(got - old)[far > 0.32].max() < 12 and np.abs(got - below)[far < 0.2].max() < 6        # the scan below looks through
    assert len(rub.placed(d.pdf[0])) == 2
    im = d.images(0)[-1]
    d.move_image(0, im, r + (0, 200, 0, 200))
    assert np.abs(look(d)[200:260, 105:265] - look(scan())[200:260, 105:265]).max() == 0


def test_a_letter_goes_bit_by_bit():
    d = coloured()
    r = d.pdf[0].search_for("part")[0]
    g = grid(d)
    before = close(d, g, tuple(int(v) for v in (*g.cell(r.tl), *g.cell(r.br))), 4)
    (u0, v0), (u1, v1) = g.cell(r.tl), g.cell(r.br)
    d.rub(0, free(g, [(u0 + 6.2, v0), (u0 + 6.2, v1)], 0.6))
    assert "part" in d.pdf[0].get_text()
    after = close(d, g, tuple(int(v) for v in (u0, v0, u1, v1)), 4)
    assert 0 < (np.abs(after - before).max(-1) > 30).mean() < 0.03
    for v in np.arange(v0 + 4, v1, 9.5):
        d.rub(0, free(g, [(u0 - 4, v), (u1 - 4, v)], 10))
    assert "part" not in d.pdf[0].get_text() and "101" in d.pdf[0].get_text()


def test_equal_patches_are_told_apart():
    a = paper(grain=0)
    d = scan(a)
    g = grid(d)
    for p in ((305.5, 610.5), (345.53, 612.5), (250.5, 435.5)):       # two on paper, one on blue: all of them one pixel
        d.rub(0, free(g, [p], 0.9))
    assert len({i["xref"] for i in rub.placed(d.pdf[0]) if i["own"]}) == 3
    from qalam.scan import to_array
    d.rub(0, stroke(g, [(425, 615)]))
    got = to_array(d.seen_image(0, d.images(0)[0]))[..., :3].astype(int)
    assert got[610, 305].min() > 150 and got[612, 345].min() > 140 and got[615, 425].min() > 215
    assert np.abs(got[435, 250] - a[435, 250]).max() < 4 and (np.abs(got - a).max(-1) > 3).sum() == 3


# ---------------------------------------------------------------- pages without pixels

def test_a_written_page():
    d = coloured()
    before = look(d, dpi=288)
    g = grid(d)
    assert g.sx == rub.FINE
    r = d.pdf[0].search_for("part")[0]
    s = rub.Stroke(g, 110)
    s.add((r.x0 + 2, (r.y0 + r.y1) / 2)), s.add((r.x1 - 6, (r.y0 + r.y1) / 2))
    d.rub(0, s)
    after = look(d, dpi=288)
    assert "part" not in d.pdf[0].get_text() and "0 101" in d.pdf[0].get_text() and "HEADER" in d.pdf[0].get_text()
    box = [v * 4 for v in (r.x0 - 5, r.y0 - 2, r.x1 + 1, r.y1 + 2)]
    assert elsewhere(before, after, box) == 0
    assert np.abs(after[int(r.y0 + 4) * 4:int(r.y1 - 4) * 4, int(r.x0) * 4:int(r.x1 - 1) * 4] - before[900, 100]).max() < 3     # the pale blue of the page
    h = d.pdf[0].search_for("QX1W40721")[0]
    d.whiteout(0, h)
    x0, y0, x1, y1 = (int(v * 4) for v in h)
    assert np.abs(look(d, dpi=288)[y0:y1, x0:x1] - (51, 102, 178)).max() < 4 and "QX1W" not in d.pdf[0].get_text()


def test_half_a_letter():
    d = coloured()
    r = d.pdf[0].search_for("HEADER")[0]
    g = grid(d)
    s = rub.Stroke(g, 20)
    s.add((r.x0 + 1, r.y0)), s.add((r.x0 + 1, r.y1))
    d.rub(0, s)
    assert "HEADER" in d.pdf[0].get_text()      # still to be seen, so still to be found


# ---------------------------------------------------------------- marks

def test_part_of_a_drawing():
    d = scan()
    d.add_shape(0, "ink", [(100, 500), (400, 500)], (1, 0, 0), 4)
    d.add_shape(0, "rect", [(300, 450), (500, 550)], (0, 0, 1), 3)
    bare = scan()
    g = grid(d)
    d.rub(0, stroke(g, [(int(200 / K), int(480 / K)), (int(200 / K), int(520 / K))], 40))
    got = look(d)
    assert np.abs(got[495:505, 196:204] - look(bare)[495:505, 196:204]).max() < 30
    assert got[500, 150, 0] > 200 > 60 > got[500, 150, 1] and got[500, 350, 0] > 200     # the rest of the line
    assert [a["type"] for a in d.annots(0)] == ["Square"]


def test_letters_go_and_the_highlight_stays():
    d = scan()
    d.add_markup(0, "highlight", [(100, 210, 400, 235)], (1, 0.87, 0.2))
    g = grid(d)
    d.rub(0, stroke(g, [(300, 620), (500, 620)], 50))
    got = look(d)
    assert len(d.annots(0)) == 1 and got[220, 120, 2] < 90 < 180 < got[220, 120, 0]     # yellow, without letters
    assert np.ptp(got[218:228, 112:170, 0]) < 30
    d.rub(0, stroke(g, [(340, 588), (420, 588)], 6))        # nothing there but yellow
    assert not d.annots(0)
    d.add_note(0, (300, 400), "x")
    r = d.annots(0)[0]["rect"]
    d.rub(0, stroke(g, [(int((r.x0 + r.x1) / 2 / K), int((r.y0 + r.y1) / 2 / K))], 20))
    assert not d.annots(0)


@pytest.mark.parametrize("tool", ["redact", "whiteout"])
def test_marks_are_covered_too(tool):
    d = scan()
    bare = look(d)
    d.add_shape(0, "ellipse", [(200, 500), (260, 540)], (1, 0, 0), 4)
    r = pymupdf.Rect(190, 490, 270, 550)
    d.redact(0, [r]) if tool == "redact" else d.whiteout(0, r)
    got = look(d)[492:548, 192:268]
    assert got.max() < 5 if tool == "redact" else np.abs(got - bare[492:548, 192:268]).max() < 40
    assert not d.annots(0)


# ---------------------------------------------------------------- in the window

def at(c, i, j, n=0):
    """The middle of a pixel on the screen."""
    g = c.pixels_at(n, (100, 100))
    v = c.to_view(n, g.rect(i, j, i + 1, j + 1)).center()
    return QPoint(round(v.x()), round(v.y()))


@pytest.fixture
def page(win, tmp_path):  # noqa: F811
    scan(paper(grain=0)).save(str(tmp_path / "s.pdf"))
    win.open_files([str(tmp_path / "s.pdf")])
    spin(lambda: win.view and win.view.canvas._fresh(0), 5)
    return win.view.canvas


def drag(c, *cells, mods=NONE):
    vp = c.viewport()
    QTest.mousePress(vp, LEFT, mods, at(c, *cells[0]))
    for q in cells[1:]:
        QTest.mouseMove(vp, at(c, *q))
        QApplication.processEvents()
    QTest.mouseRelease(vp, LEFT, mods, at(c, *cells[-1]))


def test_down_to_the_pixels(win, page):  # noqa: F811
    c, a = page, paper(grain=0)
    win.use_tool("eraser")
    assert c.strip.isVisible()
    c.set_eraser(12)
    c.b_pixels.click()
    QTest.mouseClick(c.viewport(), LEFT, NONE, at(c, 306, 610))
    assert not c.doc.undo_label and c.rub_size == 1 and c.zoom * c.pixels_at(0, (100, 100)).sx >= 17
    spin(lambda: c._fresh(0), 5)
    drag(c, (302, 610), (308, 610), (308, 614))
    got = rub.seen(c.doc.pdf[0], grid(c.doc), (0, 0, W, H)).astype(int)
    changed = {(int(i), int(j)) for j, i in np.argwhere(np.abs(got - a).max(-1) > 0)}
    assert changed == {(i, 610) for i in range(302, 309)} | {(308, j) for j in range(610, 615)}
    # the screen shows every pixel where it is
    spin(lambda: c._fresh(0), 5)
    shot = c.viewport().grab().toImage()
    for i, j, dark in ((303, 609, True), (303, 610, False), (307, 614, True), (308, 614, False), (309, 614, True), (300, 605, True), (299, 605, False)):
        q = at(c, i, j)
        k = shot.devicePixelRatio()
        assert (shot.pixelColor(int(q.x() * k), int(q.y() * k)).lightness() < 90) == dark, (i, j)
    c.b_pixels.click()
    assert c.rub_size == 12 and c.zoom < 3
    QTest.keyClick(c, Qt.Key.Key_Escape)
    assert c.tool == "smart" and not c.strip.isVisible()
    assert not win.problems


@pytest.mark.parametrize("zoom", [64, 256, 1024])
def test_as_close_as_it_gets(win, page, zoom):  # noqa: F811
    c = page
    win.use_tool("eraser")
    c.set_zoom(5000)
    assert c.zoom == 1024
    c.set_zoom(zoom)
    last = 300 + 40 * 19 + 29, 639     # the lower right corner of the last letter
    g = c.pixels_at(0, (100, 100))
    v = c.to_view(0, g.rect(*last, last[0] + 1, last[1] + 1))
    c.verticalScrollBar().setValue(int(c.verticalScrollBar().value() + v.center().y() - c.viewport().height() / 2))
    c.horizontalScrollBar().setValue(int(c.horizontalScrollBar().value() + v.center().x() - c.viewport().width() / 2))
    spin(lambda: c._fresh(0), 5)
    spin(limit=0.1)
    assert c.pix[0]["pix"].width() < 6000
    v = c.to_view(0, g.rect(*last, last[0] + 1, last[1] + 1))
    shot, m = c.viewport().grab().toImage(), 3

    def dark(x, y):
        k = shot.devicePixelRatio()
        return shot.pixelColor(int(x * k), int(y * k)).lightness() < 90
    assert dark(v.right() - m, v.bottom() - m) and dark(v.left() + m, v.top() + m)
    assert not dark(v.right() + m, v.bottom() - m) and not dark(v.right() - m, v.bottom() + m)


def test_keys_and_straight_lines(win, page):  # noqa: F811
    c = page
    win.use_tool("eraser")
    c.set_eraser(5)
    QTest.keyClicks(c, "]]")
    assert c.rub_size == 8
    QApplication.sendEvent(c, QKeyEvent(QEvent.Type.KeyPress, 0, NONE, "ج"))     # the same key with Arabic letters
    assert c.rub_size == 6
    c.set_eraser(3)
    c.set_zoom(4)
    c.go(0, 200)
    spin(lambda: c._fresh(0), 3)
    drag(c, (320, 660))
    drag(c, (420, 660), mods=Qt.KeyboardModifier.ShiftModifier)     # from the last place to here
    assert len(c.doc.history()[0]) == 2
    y = c.verticalScrollBar().value()
    QTest.keyPress(c, Qt.Key.Key_Space)
    vp = c.viewport()
    QTest.mousePress(vp, LEFT, NONE, QPoint(300, 300))
    QTest.mouseMove(vp, QPoint(300, 200))
    QTest.mouseRelease(vp, LEFT, NONE, QPoint(300, 200))
    QTest.keyRelease(c, Qt.Key.Key_Space)
    assert c.verticalScrollBar().value() == y + 100 and len(c.doc.history()[0]) == 2 and not c.gliding
    assert not win.problems


def test_the_free_eraser(win, page):  # noqa: F811
    c = page
    win.use_tool("eraser")
    c.set_eraser(1)
    assert c.b_squares.isChecked() and not c.b_free.isChecked()
    c.b_free.click()
    assert c.rub_free and c.b_free.isChecked() and not c.b_squares.isChecked() and c.rub_size == 0.3 and "0.3" in c.size_label.text()
    c.b_free.click()
    assert c.b_free.isChecked()
    c.b_pixels.click()
    QTest.mouseClick(c.viewport(), LEFT, NONE, at(c, 306, 610))
    g = c.pixels_at(0, (100, 100))
    assert c.zoom * g.sx >= 59 and c.rub_size == 0.3
    spin(lambda: c._fresh(0), 5)
    v = c.to_view(0, g.rect(306, 610, 307, 611))
    a, b = (v.topLeft() + type(v.topLeft())(v.width() * k, v.height() / 2) for k in (0.3, 0.7))
    vp = c.viewport()
    QTest.mousePress(vp, LEFT, NONE, a.toPoint())
    QTest.mouseMove(vp, b.toPoint())
    QTest.mouseRelease(vp, LEFT, NONE, b.toPoint())
    spin(lambda: c._fresh(0), 5)
    shot = vp.grab().toImage()
    k = shot.devicePixelRatio()

    def light(x, y):
        return shot.pixelColor(int((v.x() + x * v.width()) * k), int((v.y() + y * v.height()) * k)).lightness()
    assert light(0.5, 0.5) > 200 and light(0.5, 0.15) < 70 and light(0.5, 0.85) < 70 and light(-0.3, 0.5) < 70
    assert c.doc.undo() and not c.doc.undo_label
    QTest.keyClicks(c, "f")
    assert not c.rub_free and c.rub_size == 1
    QTest.keyClicks(c, "f[[")
    assert c.rub_free and c.rub_size == 0.15
    assert not win.problems


def test_a_wiped_word_is_not_offered_any_more(win, page):  # noqa: F811
    from qalam.ocr import Line, OcrResult, Word
    c = page
    words = [Word("one", 300, 595, 110, 50, 90), Word("two", 420, 595, 110, 50, 90)]
    c.set_live(c.key(0), OcrResult([Line(words, box=(300, 595, 230, 50))], W, H))
    assert " ".join(ln.text for ln in c.lines(0)).split() == ["one", "two"]
    win.use_tool("eraser")
    c.set_eraser(65)
    drag(c, (320, 620), (385, 620))
    assert " ".join(ln.text for ln in c.lines(0)).split() == ["two"]
    win.undo()
    assert " ".join(ln.text for ln in c.lines(0)).split() == ["one", "two"]


def test_a_patch_is_not_a_picture(win, page):  # noqa: F811
    c = page
    win.use_tool("eraser")
    c.set_eraser(50)
    drag(c, (320, 620), (420, 620))
    win.use_tool("smart")
    g = c.pixels_at(0, (100, 100))
    o = c._object_at(0, pymupdf.Point(g.rect(360, 620, 361, 621).tl))
    assert not o or o["kind"] != "image"
