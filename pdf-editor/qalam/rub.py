"""Rubbing out: single pixels of a scan or a picture, and of a page that has none.

What a stroke covers goes and nothing else does. A picture that lies on the page loses the pixels
themselves. On a scan, or on written pages, the same pixels get the colour, light and grain of the
paper around them, so that the place does not show.
"""
from __future__ import annotations

import math
import re
import zlib
from collections import namedtuple

import numpy as np
import pymupdf

from . import content
from .scan import _soften, _spread, _weave, blur, luminance, to_array, to_png

FINE = 72 / 600         # points: the pixels of a page that has no picture
COARSE = 3.0            # a picture with larger pixels than this is a coloured ground, not something to work on in pixels
NEAR = 12.0             # points: how far around a place its paper is looked for
FAR, TILE = 0.9, 128   # points: the pixels of a look from further away, and how many of them are looked at together
THICK = 9.0             # points: lines and letters are thinner than that, rows of a table are not
PALE = {"apart": 16, "most": 12}       # without much grain also a pale row of a table can be told from white paper
OWN = "QalamPatch"


# ---------------------------------------------------------------- pictures on a page

def show(page, rect, data, keep_proportion=False, **how) -> int:
    """Put a picture on a page. data: a file, or pixels (rows x columns x 3 or 4).

    Colours and transparency go in apart. Together, whatever is transparent would turn black on the way,
    and where a picture is shown smaller than it is, that comes out as a dark rim around it."""
    a = data if isinstance(data, np.ndarray) else None
    if a is None and data[:4] == b"\x89PNG" and (data[25] in (4, 6) or b"tRNS" in data[:4096]):
        a = _bled(to_array(data))
    if a is not None:
        if a.shape[2] == 4 and a[..., 3].min() < 255:
            how["mask"] = to_png(a[..., 3])
        data = to_png(a[..., :3])
    pdf, xref = page.parent, page.insert_image(rect, stream=data, keep_proportion=keep_proportion, **how)
    mask = pdf.xref_get_key(xref, "SMask")
    for x in (xref, *([int(mask[1].split()[0])] if mask[0] == "xref" else ())):
        if pdf.xref_get_key(x, "Filter")[0] == "null":      # MuPDF puts it in as it is, a hundred times larger than need be
            pdf.update_stream(x, zlib.compress(pdf.xref_stream_raw(x), 4), compress=False)
            pdf.xref_set_key(x, "Filter", "/FlateDecode")
    return xref


def _bled(a: np.ndarray) -> np.ndarray:
    """What is fully transparent gets the colour next to it: it shows a little where the picture is made smaller."""
    clear = a[..., 3] == 0
    if not clear.any() or clear.all():
        return a
    much = a[..., 3].astype(np.float32) / 255
    out = a.copy()
    out[clear, :3] = (a[..., :3] * much[..., None]).sum((0, 1)) / much.sum()
    if a.size < 16_000_000:
        n = blur(much, 1.5)
        near = clear & (n > 1e-4)
        for c in range(3):
            out[..., c][near] = np.clip(blur(a[..., c] * much, 1.5)[near] / n[near], 0, 255)
    return out


def lay(page, rect, data, **how) -> int:
    """Put a patch on a page: it belongs to the paper, so nobody takes hold of it as a picture."""
    xref = show(page, rect, data, **how)
    page.parent.xref_set_key(xref, OWN, "true")
    return xref


def word(pdf, alpha: np.ndarray, colour: np.ndarray) -> int:
    """A picture of a word. It belongs to the page like a patch does, but can be taken off it by itself."""
    h, w = alpha.shape
    rgb = np.empty((h, w, 3), np.uint8)
    rgb[:] = np.clip(colour, 0, 255)
    xrefs = []
    for data, space, more in ((alpha, "DeviceGray", ""), (rgb, "DeviceRGB", "/%s/Word" % OWN)):
        x = pdf.get_new_xref()
        pdf.update_object(x, f"<</Type/XObject/Subtype/Image/Width {w}/Height {h}/BitsPerComponent 8/ColorSpace/{space}{more}>>")
        pdf.update_stream(x, data.tobytes(), new=True, compress=True)
        xrefs.append(x)
    pdf.xref_set_key(xrefs[1], "SMask", f"{xrefs[0]} 0 R")
    return xrefs[1]


def is_word(pdf, xref: int) -> bool:
    return pdf.xref_get_key(xref, OWN)[1] == "/Word"


def is_apart(page) -> bool:
    """Are the words of this scan apart from their paper?"""
    return any(is_word(page.parent, x[0]) for x in page.get_images(full=True))


def placed(page) -> list:
    """All pictures of a page from the lowest to the topmost. own: patches made here. word: those that are words of a scan taken apart."""
    page.__dict__.pop("_image_info", None)      # PyMuPDF would give the pictures from before a change
    pdf, info = page.parent, page.get_image_info()
    sizes: dict = {}
    for im in page.get_images(full=True) if info else ():
        sizes.setdefault((im[2], im[3]), set()).add(im[0])
    marks = {x: pdf.xref_get_key(x, OWN)[1] for xs in sizes.values() for x in xs}
    ours = {x for x, m in marks.items() if m != "null"}
    order = _patches(page, sizes, info, ours) if any(len(xs) > 1 and xs <= ours for xs in sizes.values()) else {}
    # which picture is which is worked out from its pixels only where sizes do not tell: that takes long
    if any(len(xs) > 1 and not xs <= ours for xs in (sizes.get((i["width"], i["height"]), ()) for i in info)):
        info = page.get_image_info(xrefs=True)
    out, turn = [], page.rotation_matrix        # MuPDF tells where they are before the page is turned
    for k, i in enumerate(info):
        xs = sizes.get((i["width"], i["height"]), ())
        xref = order.get(k, 0) or i.get("xref", 0) or (min(xs) if xs and (len(xs) == 1 or xs <= ours) else 0)
        out.append({"xref": xref, "rect": pymupdf.Rect(i["bbox"]) * turn, "transform": tuple(pymupdf.Matrix(i["transform"]) * turn), "number": i["number"],
                    "width": i["width"], "height": i["height"], "own": xref in ours, "word": marks.get(xref) == "/Word"})
    return out


def _patches(page, sizes: dict, info: list, ours: set) -> dict:
    """Which patch is which, {place in the order of drawing: xref}: many are of one size and one colour."""
    names = {im[7].encode(): im[0] for im in page.get_images(full=True) if im[0] in ours}
    drawn = [names[m] for m in re.findall(rb"/([^\s/\[\]()<>{}%]+)\s+Do\b", page.read_contents()) if m in names]
    at = [k for k, i in enumerate(info) if sizes.get((i["width"], i["height"]), {0}) <= ours]
    if len(at) != len(drawn) or any(x not in sizes[info[k]["width"], info[k]["height"]] for k, x in zip(at, drawn)):
        return {}
    return dict(zip(at, drawn))


def own(pdf, those: dict | None = None) -> dict:
    """Which pictures of a file are patches, as {page: {place in the order of drawing: is it a word}}; or mark those as such."""
    if those is None:
        return {p.number: {k: i["word"] for k, i in enumerate(placed(p)) if i["own"]} for p in pdf
                if any(pdf.xref_get_key(x[0], OWN)[0] != "null" for x in p.get_images(full=True))}
    for n, ks in those.items():
        now = placed(pdf[n])
        for k, is_one in ks.items():
            if k < len(now) and now[k]["xref"]:
                pdf.xref_set_key(now[k]["xref"], OWN, "/Word" if is_one else "true")
    return those


class Place(content.Job):
    """Takes placements of pictures off a page, moves them, or puts other pictures there."""

    def __init__(self, wanted: list):
        self.wanted = wanted        # [box, how many of the same place come before it, what it becomes]
        self.found, self.reach = 0, None

    def picture(self, box):
        hit = None
        for w in self.wanted:
            if w[1] < 0 or max(abs(a - b) for a, b in zip(box, w[0])) > 0.5:
                continue
            w[1] -= 1
            if w[1] < 0:
                hit = w[2]
                self.found += 1
                for to in hit:
                    r = pymupdf.Rect(to[0] if len(to) == 2 else to)
                    self.reach = self.reach | r if self.reach else r
        return hit

    def frame(self, box):
        return tuple(pymupdf.Rect(box) | self.reach) if self.reach else box


def put(page, what: list, job=Place) -> bool:
    """what: [(picture, [where it goes: a box, or (box, xref) for another picture there])]. Everything stays over and under what it was."""
    def box(i):
        return pymupdf.Rect(0, 0, 1, 1) * pymupdf.Matrix(i["transform"])
    all_of, wanted = [(i["number"], box(i)) for i in placed(page)], []
    for image, to in what:
        mine = box(image)
        wanted.append([tuple(mine), sum(k < image["number"] and max(abs(a - b) for a, b in zip(r, mine)) <= 0.5 for k, r in all_of), to])
    job = job(wanted)
    content.apply(page, job)
    return job.found == len(what)


def take_off(page, image: dict) -> bool:
    """Remove a picture from a page. What lies under it or over it stays."""
    return put(page, [(image, [])])


class Alone(Place):
    """Takes everything off a page but some of its pictures."""
    text = False

    def shape(self, shape, paint, clip):
        return None if clip else []


def under_something(page, image: dict) -> bool:
    """Is anything drawn over a picture, apart from what was wiped in it?"""
    wiped = [i["rect"] for i in placed(page) if i["own"]]
    log, seen = page.get_bboxlog(), False
    for what, box in log if not page.rotation else ():
        box = pymupdf.Rect(box)
        if what == "fill-image" and max(abs(a - b) for a, b in zip(box, image["rect"])) < 1:
            seen = True
        elif seen and what != "ignore-text" and not (box & image["rect"]).is_empty and \
                not any(max(abs(a - b) for a, b in zip(box, r)) < 1 for r in wiped):
            return True
    return False


def scan_layers(page, pictures=None) -> set:
    """The pictures that are one scan together, by xref: many scanners put the paper in one and the letters, cut out, in others over it."""
    pdf, all_of = page.parent, [i for i in pictures or placed(page) if i["xref"] and not i["own"]]
    under = next((i for i in all_of if abs(i["rect"] & page.rect) > 0.45 * abs(page.rect)), None)
    if not under:
        return set()

    def cut(i):
        """Letters: there or not, nothing between. That is also how a signature may be put on a page, but it is no wide strip of it."""
        if stencil(pdf, i["xref"]) or pdf.xref_get_key(i["xref"], "Mask")[0] == "xref":
            return True
        kind, ref = pdf.xref_get_key(i["xref"], "SMask")
        return kind == "xref" and i["rect"].width > 0.4 * page.rect.width and pdf.xref_get_key(int(ref.split()[0]), "BitsPerComponent")[1] == "1"
    found = {i["xref"] for i in all_of if i["number"] > under["number"] and cut(i)}
    return found | {under["xref"]} if found else set()


def stencil(pdf, xref: int) -> bool:
    """A picture without colours of its own: the page says in which colour it is painted."""
    return pdf.xref_get_key(xref, "ImageMask")[1] == "true"


def only(page, pictures: list) -> pymupdf.Document:
    """A copy of a page with nothing on it but these pictures."""
    tmp, keep = pymupdf.open(), {i["number"] for i in pictures}
    tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=False, widgets=False, links=False)
    put(tmp[0], [(new, []) for old, new in zip(placed(page), placed(tmp[0])) if old["number"] not in keep], Alone)
    return tmp


def seen_alone(page, image: dict, layers=()) -> pymupdf.Pixmap:
    """A picture as the page shows it, without anything else that is there. layers: those that belong to it, with what was wiped in them."""
    kept = [i for i in placed(page) if i["number"] == image["number"] or layers and (i["xref"] in layers or i["own"])]
    tmp = only(page, kept)
    fine = min(8.0, max([2.0, *(i["width"] / max(1.0, i["rect"].width) for i in kept)]))
    px = tmp[0].get_pixmap(matrix=pymupdf.Matrix(fine, fine), clip=image["rect"], alpha=not layers, colorspace=pymupdf.csRGB)
    tmp.close()
    return px


def on_top(page, image: dict) -> list:
    """The patches that belong to a picture: put on it later, with no other picture between."""
    pdf = page.parent
    if not image["xref"] or pdf.xref_get_key(image["xref"], "SMask")[0] == "xref" or pdf.xref_get_key(image["xref"], "Mask")[0] != "null":
        return []       # one that lets things through gives its own pixels away; a patch there is on what lies below
    later = [i for i in placed(page) if i["number"] > image["number"]]
    return [i for i in later if i["own"] and not (i["rect"] & image["rect"]).is_empty
            and not any(o["number"] < i["number"] and i["rect"] in o["rect"] + (-1, -1, 1, 1) for o in later if not o["own"])]


class Hidden(content.Job):
    """Takes what is drawn inside some boxes off the page. Level shapes that only reach into one stay whole:
    grounds, borders. Others - outlines of letters, a signature - lose the part that is inside."""

    def __init__(self, rects: list):
        self.rects = [pymupdf.Rect(r) + (-0.2, -0.2, 0.2, 0.2) for r in rects]

    def shape(self, shape, paint, clip):
        if clip or not shape.points:
            return None
        pts, x = shape.points, pymupdf.Rect(shape.bounds)
        for r in self.rects:
            if r.x0 <= x.x0 and r.y0 <= x.y0 and x.x1 <= r.x1 and x.y1 <= r.y1:
                return []
            if not shape.lines and x.x0 < r.x1 and x.x1 > r.x0 and x.y0 < r.y1 and x.y1 > r.y0:
                pts = self._short(pts, r)
        return None if pts is shape.points else [pts]

    @staticmethod
    def _short(pts: list, r) -> list:
        """Points inside a box go to where the way from outside meets its edge."""
        within = [r.x0 < x < r.x1 and r.y0 < y < r.y1 for x, y in pts]
        if not any(within):
            return pts

        def edge(a, b):         # from b, which is inside, towards a
            t = min([1.0] + [(e - v) / (u - v) for u, v, lo, hi in ((a[0], b[0], r.x0, r.x1), (a[1], b[1], r.y0, r.y1))
                             for e in (lo, hi) if abs(u - v) > 1e-9 and (e - v) / (u - v) > 0])
            return b[0] + (a[0] - b[0]) * t, b[1] + (a[1] - b[1]) * t
        out, i = list(pts), 0
        while i < len(pts):
            if not within[i]:
                i += 1
                continue
            j = i
            while j < len(pts) and within[j]:
                j += 1
            first = edge(pts[i - 1], pts[i]) if i else None
            last = edge(pts[j], pts[j - 1]) if j < len(pts) else first
            out[i:j] = [first or last] * (j - i)
            out[j - 1] = last or first
            i = j
        return out


# ---------------------------------------------------------------- pixels

class Grid(namedtuple("Grid", "x y sx sy w h", defaults=(9999, 9999))):
    """Where the pixels of a page are: the corner of the first one, the size of each in points, and how many there are."""

    def cell(self, p) -> tuple:
        return (p[0] - self.x) / self.sx, (p[1] - self.y) / self.sy

    def rect(self, i0, j0, i1, j1) -> pymupdf.Rect:
        return pymupdf.Rect(self.x + i0 * self.sx, self.y + j0 * self.sy, self.x + i1 * self.sx, self.y + j1 * self.sy)

    def cells(self, r) -> tuple:
        """The pixels a box touches."""
        (a, b), (c, d) = self.cell(r[:2]), self.cell(r[2:])
        return math.floor(a + 0.01), math.floor(b + 0.01), math.ceil(c - 0.01), math.ceil(d - 0.01)

    def zoomed(self, k: int) -> tuple:
        """-> (a matrix that draws every pixel with exactly k x k, how far everything is moved by it).

        MuPDF works with rounded steps, and over thousands of pixels the error adds up to whole ones.
        With steps of 1/k, and the corner of the picture on a corner of the drawing, there is none."""
        zx, zy = ((k - 0.02 / n) / s for s, n in ((self.sx, self.w), (self.sy, self.h)))
        tx, ty = 0.01 - self.x * zx % 1, 0.01 - self.y * zy % 1
        return pymupdf.Matrix(zx, 0, 0, zy, tx, ty), (round(self.x * zx + tx), round(self.y * zy + ty))


def grid_of(im: dict) -> Grid | None:
    a, b, c, d, e, f = im["transform"]
    if abs(b) + abs(c) < 1e-3 * (abs(a) + abs(d)):
        w, h = im["width"], im["height"]
        sx, sy = abs(a) / w, abs(d) / h
    elif abs(a) + abs(d) < 1e-3 * (abs(b) + abs(c)):        # on its side
        w, h = im["height"], im["width"]
        sx, sy = abs(c) / w, abs(b) / h
    else:       # slanted: a level grid as fine as its pixels
        w, h = im["width"], im["height"]
        sx = sy = math.sqrt(abs(a * d - b * c) / (w * h))
    if not 1e-3 < sx < COARSE or not 1e-3 < sy < COARSE:
        return None
    return Grid(min(e, e + a, e + c, e + a + c), min(f, f + b, f + d, f + b + d), sx, sy, w, h)


def grid_at(pictures: list, p) -> Grid:
    """The pixels at a point of the page: those of the topmost picture there, or fine ones."""
    for im in reversed(pictures):
        if not im["own"] and pymupdf.Point(p) in im["rect"]:
            g = grid_of(im)
            if g:
                return g
    return Grid(0.0, 0.0, FINE, FINE)


class Stroke:
    """The way of the eraser over the pixels of a grid. size: in pixels."""

    lie = None      # the grounds of the page when they were looked for already

    def __init__(self, grid: Grid, size: int = 1, round_: bool = False):
        self.grid, self.size, self.points = grid, max(1, int(size)), []
        c = (np.arange(self.size) - (self.size - 1) / 2) ** 2
        self.tip = c[:, None] + c[None, :] <= (self.size / 2) ** 2 if round_ and self.size > 2 else np.ones((self.size, self.size), bool)

    def corner(self, u: float, v: float) -> tuple:
        """The first pixel under the eraser when the pointer is here."""
        return math.floor(u - self.size / 2 + 0.5), math.floor(v - self.size / 2 + 0.5)

    def add(self, p):
        self.points.append(self.grid.cell(p))

    @classmethod
    def over(cls, grid: Grid, r) -> "Stroke":
        """Everything in a box."""
        s = cls(grid)
        s.box = grid.cells(r)
        return s

    box: tuple | None = None
    free = False

    @property
    def bounds(self) -> tuple:
        if self.box:
            return self.box
        at = [self.corner(*p) for p in self.points]
        return min(i for i, _ in at), min(j for _, j in at), max(i for i, _ in at) + self.size, max(j for _, j in at) + self.size

    def corners(self, since=0):
        """Every place the eraser was at, without gaps."""
        pts = self.points[max(0, since - 1):]
        last = None
        for (u0, v0), (u1, v1) in zip(pts, pts[1:] or pts[:1]):
            n = max(1, math.ceil(max(abs(u1 - u0), abs(v1 - v0))))
            for t in range(n + 1):
                at = self.corner(u0 + (u1 - u0) * t / n, v0 + (v1 - v0) * t / n)
                if at != last:
                    last = at
                    yield at

    def mask(self, window: tuple, since=0) -> np.ndarray:
        """Which pixels of a window (first column, first row, last ones + 1) it covers."""
        i0, j0, i1, j1 = window
        m, k = np.zeros((max(0, j1 - j0), max(0, i1 - i0)), bool), self.size
        if self.box:
            a, b, c, d = self.box
            m[max(0, b - j0):max(0, d - j0), max(0, a - i0):max(0, c - i0)] = True
            return m
        for i, j in self.corners(since):
            x0, y0, x1, y1 = max(i, i0), max(j, j0), min(i + k, i1), min(j + k, j1)
            if x1 > x0 and y1 > y0:
                m[y0 - j0:y1 - j0, x0 - i0:x1 - i0] |= self.tip[y0 - j:y1 - j, x0 - i:x1 - i]
        return m


class Free(Stroke):
    """A stroke with a round tip that goes anywhere, also through a part of a pixel. size: in pixels, also less than one."""
    free = True

    def __init__(self, grid: Grid, size: float = 1.0):
        super().__init__(grid)
        self.size = max(0.01, float(size))

    @property
    def reach(self) -> float:
        """Half the width of the tip, in points."""
        return self.size * min(self.grid.sx, self.grid.sy) / 2

    @property
    def bounds(self) -> tuple:
        (us, vs), rx, ry = zip(*self.points), self.reach / self.grid.sx, self.reach / self.grid.sy
        return math.floor(min(us) - rx), math.floor(min(vs) - ry), math.ceil(max(us) + rx), math.ceil(max(vs) + ry)

    @property
    def fine(self) -> int:
        """Into how many parts the side of a pixel is cut, so that the edge of the stroke is smooth."""
        b = self.bounds
        most = min(256.0, 160 / self.size, 8192 / max(1, b[2] - b[0], b[3] - b[1]))
        return 1 << max(1 if self.size > 40 else 2, int(math.log2(max(1.0, most))))

    def _drawn(self, window: tuple, k: int, reach: float, soft: float) -> np.ndarray:
        """How much of each point is covered, 0 to 1, with k x k points for a pixel. soft: the width of the edge, in points."""
        g, (i0, j0, i1, j1) = self.grid, window
        xs, ys = (np.arange(max(0, i1 - i0) * k) + 0.5) * g.sx / k, (np.arange(max(0, j1 - j0) * k) + 0.5) * g.sy / k
        out = np.zeros((len(ys), len(xs)), np.float32)
        way = [((u - i0) * g.sx, (v - j0) * g.sy) for u, v in self.points]
        kept = way[:1]
        for i, p in enumerate(way[1:], 2):      # steps far smaller than the tip only take time
            if math.dist(p, kept[-1]) > 0.03 * self.reach or i == len(way):
                kept.append(p)
        r = reach + soft
        for (ax, ay), (bx, by) in zip(kept, kept[1:] or kept[:1]):
            c0, c1 = np.searchsorted(xs, (min(ax, bx) - r, max(ax, bx) + r))
            r0, r1 = np.searchsorted(ys, (min(ay, by) - r, max(ay, by) + r))
            if c0 >= c1 or r0 >= r1:
                continue
            x, y, dx, dy = xs[None, c0:c1] - ax, ys[r0:r1, None] - ay, bx - ax, by - ay
            much = dx * dx + dy * dy
            t = np.clip((x * dx + y * dy) / much, 0, 1) if much else 0.0
            part = out[r0:r1, c0:c1]
            np.maximum(part, np.clip((reach - np.hypot(x - t * dx, y - t * dy)) / soft + 0.5, 0, 1), out=part)
        return out

    def cover(self, window: tuple, k: int) -> np.ndarray:
        """How much is wiped, 0 to 255, with k x k points for each pixel of the window."""
        return np.round(self._drawn(window, k, self.reach, min(self.grid.sx, self.grid.sy) / k) * 255).astype(np.uint8)

    def mask(self, window: tuple, since=0) -> np.ndarray:
        """The pixels it touches, if only at a corner."""
        side = max(self.grid.sx, self.grid.sy)
        return self._drawn(window, 1, self.reach + 0.71 * side, 0.01 * side) > 0


def seen(page, grid: Grid, window: tuple, annots=False) -> np.ndarray:
    """A part of the page, one pixel for each of the grid. What is outside the page is white."""
    m, (ox, oy) = grid.zoomed(1)
    i0, j0, i1, j1 = window
    out = np.full((j1 - j0, i1 - i0, 3), 255, np.uint8)
    r = grid.rect(i0 + 0.3, j0 + 0.3, i1 - 0.3, j1 - 0.3) & page.rect
    if r.is_empty:
        return out
    px = page.get_pixmap(matrix=m, clip=r, colorspace=pymupdf.csRGB, alpha=False, annots=annots)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3)
    x, y = px.x - ox - i0, px.y - oy - j0
    a = a[max(0, -y):, max(0, -x):][:out.shape[0] - max(0, y), :out.shape[1] - max(0, x)]
    out[max(0, y):max(0, y) + a.shape[0], max(0, x):max(0, x) + a.shape[1]] = a
    return out


# ---------------------------------------------------------------- paper

def _colours(a: np.ndarray, most=8, exact=False, apart=32, least=0.02) -> list:
    """The colours that fill larger parts of a picture: the most frequent ones that differ clearly. exact: it has no grain,
    apart: how much they differ at least, least: how much of it each of them fills."""
    if exact:
        c, n = np.unique(a[:, 0].astype(np.int32) << 16 | a[:, 1].astype(np.int32) << 8 | a[:, 2], return_counts=True)
        out = []
        for i in np.argsort(-n)[:40]:
            one = np.array([c[i] >> 16, c[i] >> 8 & 255, c[i] & 255], np.float32)
            if n[i] >= max(3, 0.02 * len(a)) and len(out) < most and all(np.abs(one - o).max() > 5 for o in out):
                out.append(one)
        return out
    q = (a >> 3).astype(np.int32)
    n = np.bincount(q[:, 0] << 10 | q[:, 1] << 5 | q[:, 2], minlength=1 << 15).reshape(32, 32, 32).astype(np.float32)
    for ax in range(3):         # a colour with some grain is spread over its neighbours
        n = np.pad(n, [(1, 1) if x == ax else (0, 0) for x in range(3)])
        n = sum(np.take(n, range(s, s + 32), axis=ax) for s in range(3))
    grid = np.stack(np.meshgrid(*[np.arange(32) * 8 + 4] * 3, indexing="ij"), -1)
    out = []
    for _ in range(most):
        at = np.unravel_index(int(np.argmax(n)), n.shape)
        if n[at] < max(3, least * len(a)):
            break
        c = grid[at].astype(np.float32)
        near = a[np.abs(a - c).max(-1) <= apart / 2]
        out.append(near.mean(axis=0) if len(near) else c)
        n[np.abs(grid - c).max(-1) <= apart] = 0
    return out


def _dark(c) -> bool:
    return float(luminance(c)) < 95 and float(max(c) - min(c)) < 40


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Sums over (2r+1) x (2r+1) of the first two axes."""
    for ax in (0, 1):
        n, pad = a.shape[ax], [(0, 0)] * a.ndim
        pad[ax] = (1, 0)
        s = np.cumsum(np.pad(a, pad), axis=ax, dtype=np.float64)
        at = np.arange(n)
        a = np.take(s, np.minimum(at + r + 1, n), ax) - np.take(s, np.maximum(at - r, 0), ax)
    return a


def _wide(small: np.ndarray, h: int, w: int, b: int) -> np.ndarray:
    """One value for every b x b pixels, spread smoothly over all of them."""
    def along(n, m):
        at = np.clip((np.arange(n) + 0.5) / b - 0.5, 0, max(0, m - 1))
        lo = np.minimum(at.astype(int), max(0, m - 2))
        return lo, np.minimum(lo + 1, m - 1), (at - lo).astype(np.float32)
    y0, y1, fy = along(h, small.shape[0])
    x0, x1, fx = along(w, small.shape[1])
    small, fy, fx = small.astype(np.float32), fy[:, None, None], fx[None, :, None]
    rows = small[y0] * (1 - fy) + small[y1] * fy
    return rows[:, x0] * (1 - fx) + rows[:, x1] * fx


class Lie:
    """What is paper and what stands on it, looked at from further away than a stroke: a letter as thick as a finger fills all that is
    to be seen near a small eraser, and a coloured row of a table does the same. Only their shapes tell which of them is a ground."""

    def __init__(self, page):
        self.page, self.tiles = page, {}
        r = page.rect
        self.grid = Grid(r.x0, r.y0, FAR, FAR, math.ceil(r.width / FAR), math.ceil(r.height / FAR))

    def at(self, grid: Grid, window: tuple) -> np.ndarray:
        """The colour of the ground for every pixel of a window. NaN: cannot be told."""
        x0, y0 = grid.x + (window[0] + 0.5) * grid.sx, grid.y + (window[1] + 0.5) * grid.sy
        g = self.grid
        xs = np.clip(((x0 + np.arange(window[2] - window[0]) * grid.sx - g.x) / g.sx).astype(int), 0, g.w - 1)
        ys = np.clip(((y0 + np.arange(window[3] - window[1]) * grid.sy - g.y) / g.sy).astype(int), 0, g.h - 1)
        out = np.empty((len(ys), len(xs), 3), np.float32)
        for ty in range(int(ys[0]) // TILE, int(ys[-1]) // TILE + 1):
            for tx in range(int(xs[0]) // TILE, int(xs[-1]) // TILE + 1):
                r, c = np.nonzero(ys // TILE == ty)[0], np.nonzero(xs // TILE == tx)[0]
                if len(r) and len(c):
                    out[r[0]:r[-1] + 1, c[0]:c[-1] + 1] = self._tile(tx, ty)[(ys[r] % TILE)[:, None], (xs[c] % TILE)[None]]
        return out

    def _tile(self, tx: int, ty: int) -> np.ndarray:
        if (tx, ty) not in self.tiles:
            g, m = self.grid, round(48 / FAR)
            x, y = tx * TILE, ty * TILE
            w = max(0, x - m), max(0, y - m), min(g.w, x + TILE + m), min(g.h, y + TILE + m)
            got = _standing(seen(self.page, g, w).astype(np.float32), FAR, (w[0] == 0, w[1] == 0, w[2] == g.w, w[3] == g.h))
            self.tiles[tx, ty] = got[y - w[1]:y - w[1] + TILE, x - w[0]:x - w[0] + TILE]
        return self.tiles[tx, ty]


def _standing(a: np.ndarray, step: float, ends=(False,) * 4) -> np.ndarray:
    """The colour of the ground at every pixel: what is thick and goes on for long, letters on it and all. Letters, lines and blots do not.
    ends: which sides (left, top, right, bottom) are the end of the page."""
    size, b = a.shape[:2], 4
    a = np.pad(a, ((0, -a.shape[0] % b), (0, -a.shape[1] % b), (0, 0)), mode="edge")
    h, w = a.shape[:2]

    def per_block(v):
        v = v.astype(np.float32, copy=False)
        v = sum(v[i::b] for i in range(b))
        return sum(v[:, i::b] for i in range(b))

    def every(v):
        return v.repeat(b, 0).repeat(b, 1)

    def between(v, length, most):       # what lies on unbroken lines of a colour or between two of them, and how far apart those are
        run = _runs(v)
        line = v & (np.bincount(run.ravel(), v.ravel()) >= length / step)[run]
        rows = np.arange(len(v), dtype=np.int32)[:, None]
        up = np.maximum.accumulate(np.where(line, rows, -(1 << 20)), axis=0)
        down = np.minimum.accumulate(np.where(line, rows, 1 << 20)[::-1], axis=0)[::-1]
        return line | (down - up <= most / step), down - up

    def thick(m, least=THICK):
        run = _runs(m.T)
        return m & (np.bincount(run.ravel(), m.T.ravel()) >= least / step)[run].T

    def full(m, v):     # how much of a shape has the colour
        r = round(15 / step / b)
        return every((_box(per_block(v & m), r) / np.maximum(1, _box(per_block(m), r))).astype(np.float32))
    none = np.full((*size, 3), np.nan, np.float32)
    rough = float(np.median(np.abs(a[:, 1:] - a[:, :-1]).max(-1)))
    found = _colours(a[::2, ::2].astype(np.uint8).reshape(-1, 3), least=0.01, **PALE if rough <= 3 else {})
    if len(found) < 2:
        return np.broadcast_to(np.asarray(found[0], np.float32), none.shape) if found else none
    far = np.stack([np.max(np.abs(a - c).transpose(2, 0, 1), axis=0) for c in found])
    nearest = far.argmin(0)
    found, label, nearest = _shades(a, found, np.where(far.min(0) <= 30, nearest, -1), nearest, np.ones((h, w), bool), per_block, b)
    inside, least, on = np.full((h, w), -1), np.full((h, w), 1 << 30), []
    for k in range(len(found)):
        m = label == k
        on.append(per_block(m))
        if not on[k].max():
            continue
        (rows, gap), (cols, wide) = between(m, 50, 20), between(m.T, 50, 20)
        rows, cols = thick(rows), thick(cols).T
        rows, cols = (v & (full(v, m) >= 0.5) for v in (rows, cols))
        cell, small = between(m, 20, 20)
        cell = thick(cell & between(m.T, THICK, 45)[0].T)       # a small one has a frame around what is written in it
        if cell.any():
            many, sides = full(cell, m), np.ones((h, w), bool)
            for turn in (False, True):          # with four straight sides: the rows of it are equally long, and so are its columns
                v = cell.T if turn else cell
                run, across = _runs(v), _runs(v.T)
                long = np.bincount(run.ravel(), v.ravel())[run].T
                first = np.nonzero(np.diff(across.ravel(), prepend=-1))[0]
                even = np.minimum.reduceat(long.ravel(), first) >= 0.85 * np.maximum.reduceat(long.ravel(), first)
                even = np.repeat(even, np.diff(np.append(first, across.size))).reshape(across.shape)
                sides &= even if turn else even.T
            cell &= sides & (many >= 0.62) & ((many < 0.97) | (not _dark(found[k])) & thick(cell, 12))      # and a small black thing without letters is a blot
            cell = thick(cell & thick(cell.T, 20).T)
        if float(max(found[k])) < 45:           # nor does the shadow at the edge of a copy: narrow, black, and nothing is written in it
            shadow, body = np.zeros((h, w), bool), rows | cols | cell
            for side, turn in zip(ends, (lambda v: v.T, lambda v: v, lambda v: v.T[::-1], lambda v: v[::-1])):
                v = turn(body)[2:]
                deep = np.where(v.all(0), len(v), v.argmin(0))
                strip = (np.arange(len(v))[:, None] < deep) & (deep <= 30 / step)
                if side and (turn(m)[2:] & strip).sum() >= 0.985 * strip.sum():
                    turn(shadow)[2:] |= strip
                    turn(shadow)[:2] |= strip[0]
            rows, cols, cell = rows & ~shadow, cols & ~shadow, cell & ~shadow
        for body, apart in ((rows, gap), (cols, wide.T), (cell, small)):
            mine = body & (apart < least)
            inside[mine], least[mine] = k, apart[mine]
        on[k] = per_block(m & (rows | cols | cell))
    on = np.stack(on)
    if not on.any():
        return none
    r = round(6 / step / b)
    near = np.stack([_box(_box(s, r), r) + 1e-6 * _box(_box(s, 4 * r), 4 * r) for s in on])
    which = np.where(inside >= 0, inside, every(np.where(near.max(0) > 0, near.argmax(0), -1)))
    out, r = np.full((h, w, 3), np.nan, np.float32), round(8 / step / b)
    for k in range(len(found)):
        m = which == k
        if m.any():
            bare = (label == k) & (inside == k)
            n = _box(per_block(bare), r)[..., None]
            mean = np.where(n > 0, _box(per_block(a * bare[..., None]), r) / np.maximum(1, n), np.asarray(found[k], np.float32))
            out[m] = every(mean)[m]
    return out[:size[0], :size[1]]


def paper(a: np.ndarray, hole: np.ndarray, step: float, usual, edges=(False,) * 4, lie=None) -> tuple:
    """What a piece of a page looks like without its ink: -> (the ground everywhere, the same with its grain, how much grain).

    a: the piece, hole: what is to be filled, step: the size of a pixel in points, usual: the colour of the page's paper,
    edges: which sides of the piece (left, top, right, bottom) are the end of the page,
    lie: what the ground is here when looked at from further away (see Lie)."""
    h, w = hole.shape
    a, known = a.astype(np.float32), ~hole
    b = max(2, round(1.5 / step))
    bh, bw = -(-h // b), -(-w // b)
    block = (np.arange(h)[:, None] // b * bw + np.arange(w)[None, :] // b).ravel()

    def per_block(v):
        return np.bincount(block, v.ravel(), bh * bw).reshape(bh, bw)
    flat = a.astype(np.uint8).reshape(-1, 3)
    plain = known[:, 1:] & known[:, :-1]
    steps = np.abs(a[:, 1:] - a[:, :-1]).max(-1)[plain]
    rough = float(np.median(steps)) if steps.size else 0.0
    exact = steps.size and rough < 0.5        # not a photograph and not a noisy scan
    if exact:       # nor smooth paper with light and shadow on it: there no colour stays the same over an area
        few = _colours(flat[known.ravel()], exact=True)
        lost = np.min([np.abs(a - c).max(-1) for c in few], axis=0) > 1 if few else np.ones((h, w), bool)
        level = known.copy()
        for m, v in ((level, a), (level.T, a.transpose(1, 0, 2))):
            m[:, 1:] &= np.abs(v[:, 1:] - v[:, :-1]).max(-1) <= 2
            m[:, 0] = False
        exact = (lost & level).sum() <= 0.02 * known.sum()
    soft = a
    if rough > 5:       # the dots of a photographed screen are of many colours, and all of them one paper
        for m in (known, hole):
            much = _box(_box(m[..., None].astype(np.float32), 1), 1)
            soft = np.where(m[..., None], _box(_box(a * m[..., None], 1), 1) / np.maximum(much, 1), soft)
        flat = np.clip(np.round(soft), 0, 255).astype(np.uint8).reshape(-1, 3)
    found = _colours(flat[known.ravel()], exact=exact, **PALE if rough <= 3 else {}) if known.any() else []
    found = found or [np.array(usual, np.float32)]
    if all(np.abs(c - usual).max() > 40 for c in found) and all(map(_dark, found)):
        found.append(np.array(usual, np.float32))       # nothing but ink all around
    stands, around = None, ()
    if lie is not None:         # letters so large that there is nothing else near them, and their paper that is not to be seen from here
        around, beneath = (v[::max(1, len(v) // 4000)] for v in (lie[known], lie[hole]))
        around, beneath = (v[~np.isnan(v[:, 0])] for v in (around, beneath))

        def standing(c):        # a ground of which nothing is left is none
            return (np.abs(around - c).max(-1) <= 45).mean() > 0.02
        if len(around):
            for _ in range(2):
                off = np.min([np.abs(beneath - c).max(-1) for c in found if standing(c)] or [np.full(len(beneath), 255.0)], axis=0) > 45
                if not off.any() or not standing(c := np.median(beneath[off], axis=0).astype(np.float32)):
                    break
                found.append(c)
    far = np.stack([np.abs(soft - c).max(-1) for c in found])
    nearest = far.argmin(0)
    label = np.where(far.min(0) <= (5 if exact else 30), nearest, -1)
    if not exact and len(found) > 1:
        found, label, nearest = _shades(soft, found, label, nearest, known, per_block, b)
    if len(around):
        stands = [standing(c) for c in found]
        stands = stands if any(stands) else None
    # what most of the paper near every place is like
    r = max(1, round(NEAR / step / b))
    near = np.stack([_box(per_block(known & (label == k)), r) for k in range(len(found))])
    under = np.stack([_box(per_block(hole & (label == k)), r) for k in range(len(found))])
    every, holes = _box(per_block(known), r), _box(per_block(hole), r)
    fills = (near + under) / np.maximum(1, every + holes)       # with what is wiped: a stroke as wide as a coloured row leaves little of it to be seen
    near /= np.maximum(1, every)
    under /= np.maximum(1, holes)
    dark = np.array([_dark(c) for c in found])[:, None, None]
    score = fills * np.where(dark, 0.3, 1.0) * (near > 0.01) + 1e-6 * near
    for k in np.nonzero(dark.ravel())[0]:       # letters are dark as well, but thin: a ground is not
        if not dark.all():
            score[k] *= (fills[k] > 0.5) | (_box(per_block(_open(label == k, 1.3 / step)), r) > 0)
    away = np.zeros(score.shape, bool)
    if dark.any() and not dark.all():       # rubbing over nothing but black means the black itself: the shadow at the edge of a copy, a punched hole
        end = np.zeros((bh, bw), bool)
        for side, cut in zip(edges, (np.s_[:, :r + 1], np.s_[:r + 1], np.s_[:, -r - 1:], np.s_[-r - 1:])):
            if side:
                end[cut] = True
        most = np.array([(hole & (label == k)).sum() > 0.5 * (label == k).sum() for k in range(len(found))])[:, None, None]
        away = dark & most & (under > 0.9) & ((near < 0.6) | end)
        score = np.where(away, 0, score)
    if stands is not None:
        score = score * np.array(stands)[:, None, None]
        there = lie[np.minimum(np.arange(bh) * b + b // 2, h - 1)][:, np.minimum(np.arange(bw) * b + b // 2, w - 1)]
        off = np.stack([np.where(np.isnan(there[..., 0]), 254, np.abs(there - c).max(-1)) if on else np.full((bh, bw), 255.0) for c, on in zip(found, stands)])
        score = np.where(score.max(0) > 1e-5, score, np.where(away, 0, (255 - off) * 1e-6))
    pick = score.argmax(0)
    at = np.minimum(np.arange(h) // b, bh - 1)[:, None], np.minimum(np.arange(w) // b, bw - 1)[None, :]
    # the row of a table, or the paper between two lines of a text: its colour goes on without a gap above the letters and below them
    row, first = np.full((h, w), -1), None
    if len(found) > 1:
        far = np.stack([np.abs(soft - c).max(-1) for c in found])
        plain, first = far.min(0) <= (5 if exact else 40), far.argmin(0)
        many = {k: m for k in range(len(found)) if (stands is None or stands[k]) and (m := plain & (first == k)).mean() >= 0.02}
        row = _lined(many, known, step)
        for k, m in many.items():       # not what is too thick for a letter: a cell of its own, a stamp, a picture
            row[_open(m, 2.6 / step) & (row != k) | (row == k) & hole & away[k][at]] = -1
        much = np.stack([per_block(row == k) for k in range(len(found))])
        pick = np.where(much.max(0) > 0.5 * b * b, much.argmax(0), pick)
    # the light on each of them, from pixels that are clearly bare
    grounds, bare = [], []
    for k in range(len(found)):
        if not (pick == k).any():
            grounds.append(None), bare.append(None)
            continue
        ok, g, shade = known & (label == k), None, np.float32(1)
        for more in (2, 1, 0):
            much = _inner(ok, known) * shade
            n = per_block(much)
            if n.sum() < 1e-3:
                g = np.broadcast_to(np.asarray(found[k], np.float32), a.shape)
                break
            sums = np.dstack([per_block(a[..., c] * much) for c in range(3)] + [n])
            slope = _slope(sums, b * b)         # light that falls off goes on under a large hole
            sums[..., :3] -= slope * sums[..., 3:]
            total = 1e-5 * sums.sum((0, 1))
            for s, much in ((6, 0.01), (2, 1.0)):
                total = total + much * np.dstack([blur(sums[..., c].astype(np.float32), s) for c in range(4)])
                if more and s == 6:         # what is darker or lighter here than all around: the blurred edge of something
                    off = _box((a - _wide(slope + total[..., :3] / total[..., 3:], h, w, b)) * ok[..., None], 2) / np.maximum(1, _box(ok[..., None].astype(np.float32), 2))
                    off = np.abs(off).max(-1)
                    shade = np.where(off > max(2.5, 3 * float(np.median(off[ok]))), np.float32(0.002), np.float32(1))
            g = _wide(slope + total[..., :3] / total[..., 3:], h, w, b)
            if more:        # all of its grain, the light and the dark of it alike: only a part would make it another colour
                off = np.abs(a - g).max(-1)
                noise = float(np.median(off[ok]))
                ok = known & (off <= np.clip(4 * noise, 4, 60)) & ((off <= 30) | (nearest == k))
        grounds.append(g), bare.append(ok)
    used = [k for k in range(len(found)) if grounds[k] is not None]
    if len(used) == 1:
        which = np.zeros((h, w), int)
    else:       # where two grounds meet, each pixel belongs to the one it is closer to
        close = []
        for k in used:
            n = per_block(bare[k]).astype(np.float32) / (b * b)
            far_off = _wide(sum(much * blur(n, s) for s, much in ((3, 0.02), (8, 0.0005)))[..., None], h, w, b)[..., 0]
            much = np.where(_box((pick == k).astype(np.float32), 3) > 0, near[k], 0)[..., None]
            close.append((blur(bare[k].astype(np.float32), min(8.0, 1.5 * b)) + far_off) * _wide(much, h, w, b)[..., 0] + 1e-9 * (pick == k)[at])
        which = np.stack(close).argmax(0)
        # and an edge between them goes straight on: what is the same on both sides of a hole is so in it
        lies = np.full((h, w), -1)
        for n, k in enumerate(used):
            lies[bare[k] & (_box((pick == k).astype(np.float32), 1) > 0)[at]] = n
        # what was bare ground before stays what it was. A ground is wide and goes on where that colour is the ground: letters do neither
        e = 1.3 / step
        for n, k in enumerate(used):
            m, here = plain & (first == k), (pick == k)[at]
            own = _open(m, e)
            own = hole & (own & here if dark[k] else _reached(own | m & here, m & here))
            lies[own], which[own] = n, n
        for n, k in enumerate(used):
            own = hole & (row == k)
            lies[own], which[own] = n, n
        hole = hole & (lies < 0)
        across, down = _between(lies, hole), _between(lies.T, hole.T)
        for (one, long), (_, other) in ((across, tuple(v.T for v in down)), (tuple(v.T for v in down), across)):
            m = hole & (one >= 0) & (long <= other)
            which[m], lies[m] = one[m], one[m]
        # the rest, like a line between two of them, goes to the one beside it
        (one, long), (two, other) = _beside(lies), (v.T for v in _beside(lies.T))
        one, long = np.where(long <= other, one, two), np.minimum(long, other)
        m = hole & (lies < 0) & (long * step <= 4)
        which[m] = one[m]
    ground = np.zeros_like(a)
    clean = np.zeros((h, w), bool)
    for n, k in enumerate(used):
        m = which == n
        ground[m] = grounds[k][m]
        clean |= m & bare[k]
    rest = a - ground
    grain = float(rest[clean].std()) if clean.any() else 0.0
    if grain < 1.0 or clean.sum() < 40:
        return ground, np.round(ground), grain
    hole, out = ~known, ground.copy()
    clean &= _inner(clean, known) == 1      # no edges of letters in it, and no traces of anything faint
    low = np.abs(_box(rest.mean(-1) * clean, 1) / np.maximum(1, _box(clean.astype(np.float32), 1)))
    clean &= low <= 1 + 4 * float(np.median(low[clean])) if clean.any() else True
    most = max(45.0, 4 * grain)
    for n in range(len(used)):      # each ground has a grain of its own
        there, m = clean & (which == n), hole & (which == n)
        if m.any():
            there = there if there.sum() >= 40 else clean
            out[m] += np.clip(_grain(rest, there, m), -most, most)[m] if there.any() else 0
    return ground, np.round(np.clip(out, 0, 255)), grain


def _slope(sums: np.ndarray, full: int) -> np.ndarray:
    """The plane that lies closest to the colours of blocks, whose last value is how much there is of each."""
    bh, bw, _ = sums.shape
    much = sums[..., 3].ravel()
    x = np.stack([np.ones(bh * bw), np.tile(np.linspace(-1, 1, bw), bh), np.repeat(np.linspace(-1, 1, bh), bw)], -1)
    out = x @ np.linalg.solve((x * much[:, None]).T @ x + np.diag([1e-9, 2e-3, 2e-3]) * much.sum(), x.T @ sums[..., :3].reshape(-1, 3))
    solid = much > 0.5 * full
    if solid.any():         # but never beyond the colours there are
        there = sums[..., :3].reshape(-1, 3)[solid] / much[solid, None]
        out = np.clip(out, there.min(0), there.max(0))
    return out.reshape(bh, bw, 3).astype(np.float32)


def _lined(colours: dict, known: np.ndarray, step: float) -> np.ndarray:
    """Which colour each pixel lies in: the one that goes on beyond what is wiped in long unbroken stretches on both sides of it. Or -1."""
    wide = {k: _open(m, 1.3 / step) for k, m in colours.items()}
    out, least, reach = np.full(known.shape, -1), np.full(known.shape, 1 << 30), 20 / step
    for turn in (False, True):
        got, near, know = (out.T, least.T, known.T) if turn else (out, least, known)
        lines = np.full(got.shape, -1)
        for k, a in wide.items():
            a = a.T if turn else a
            run = _runs(a)
            lines[a & ((np.bincount(run.ravel(), a.ravel()) >= 20 / step) & (np.bincount(run.ravel(), (a & know).ravel()) >= 3 / step))[run]] = k
        rows, cols = np.arange(len(got))[:, None], np.arange(got.shape[1])
        up = np.maximum.accumulate(np.where(lines >= 0, rows, -(1 << 20)), axis=0)
        down = np.minimum.accumulate(np.where(lines >= 0, rows, 1 << 20)[::-1], axis=0)[::-1]
        ok = (rows - up <= reach) & (down - rows <= reach) & (down - up < near)
        k = lines[np.maximum(up, 0), cols]
        ok &= k == lines[np.minimum(down, len(got) - 1), cols]
        got[ok], near[ok] = k[ok], (down - up)[ok]
    return out


def _runs(a: np.ndarray) -> np.ndarray:
    """A number for every piece of every row."""
    return np.cumsum(np.diff(a, axis=1, prepend=False).ravel()).reshape(a.shape) + np.arange(len(a))[:, None]


def _open(m: np.ndarray, r: float) -> np.ndarray:
    """The parts of a shape that are wider than 2 r."""
    r = max(1, round(r))
    return m & (_box((_box(m.astype(np.float32), r) > 0.85 * (2 * r + 1) ** 2).astype(np.float32), r + 1) > 0)


def _reached(m: np.ndarray, start: np.ndarray) -> np.ndarray:
    """What of a shape hangs together with a part of it, going along rows and columns a few times."""
    got = start & m
    for _ in range(4):
        for turn in (False, True):
            a, on = (m.T, got.T) if turn else (m, got)
            run = _runs(a)
            hit = np.bincount(run.ravel(), on.ravel()) > 0
            on = a & hit[run]
            got = on.T if turn else on
    return got


def _inner(ok: np.ndarray, known: np.ndarray) -> np.ndarray:
    """How much each pixel of a ground tells about its colour: little where something else begins, whose edge is still in it."""
    other = _box((known & ~ok).astype(np.float32), 1) >= 5     # not the grain: something that is there
    return ok * np.where(_spread(other, 2), np.float32(0.002), np.float32(1))


def _shades(a, found: list, label: np.ndarray, nearest: np.ndarray, known: np.ndarray, per_block, b: int) -> tuple:
    """One paper in light and in shadow is one: colours that pass into each other without an edge become the same."""
    full = np.stack([per_block(known & (label == k)) for k in range(len(found))])
    mean = [np.dstack([per_block(np.where(known & (label == k), a[..., c], 0)) for c in range(3)]) / np.maximum(1, full[k])[..., None] for k in range(len(found))]
    pure = full > 0.7 * b * b
    to = list(range(len(found)))
    for i in range(len(found)):
        for j in range(i):
            if np.abs(found[i] - found[j]).max() > 60:
                continue
            steps = []
            for one, other in ((i, j), (j, i)):
                for p, q in ((np.s_[:, 1:], np.s_[:, :-1]), (np.s_[1:], np.s_[:-1])):
                    m = pure[one][p] & pure[other][q]
                    steps.append(np.abs(mean[one][p] - mean[other][q]).max(-1)[m])
            steps = np.concatenate(steps)
            if len(steps) >= 3 and np.median(steps) < 14:
                old, new = to[i], to[j]
                to = [new if t == old else t for t in to]
    keep = sorted(set(to))
    if len(keep) == len(found):
        return found, label, nearest
    size = full.sum((1, 2)) + 1e-3
    found = [np.sum([found[i] * size[i] for i in range(len(to)) if to[i] == k], axis=0) / sum(size[i] for i in range(len(to)) if to[i] == k) for k in keep]
    turn = np.array([keep.index(t) for t in to] + [-1])
    return [np.asarray(c, np.float32) for c in found], turn[label], turn[nearest]


def _between(lies: np.ndarray, hole: np.ndarray) -> tuple:
    """For every pixel: what is on the left and on the right of it if that is the same (or -1), and how far apart they are."""
    h, w = lies.shape
    at, rows = np.arange(w), np.arange(h)[:, None]
    left = np.maximum.accumulate(np.where(lies >= 0, at, -1), axis=1)
    right = np.minimum.accumulate(np.where(lies >= 0, at, w)[:, ::-1], axis=1)[:, ::-1]
    ok = (left >= 0) & (right < w)
    a, b = lies[rows, np.maximum(left, 0)], lies[rows, np.minimum(right, w - 1)]
    ok &= a == b
    return np.where(ok, a, -1), np.where(ok, right - left, 1 << 30)


def _beside(lies: np.ndarray) -> tuple:
    """For every pixel: what is next to it in its row, and how far away that is."""
    h, w = lies.shape
    at, rows = np.arange(w), np.arange(h)[:, None]
    left = np.maximum.accumulate(np.where(lies >= 0, at, -w), axis=1)
    right = np.minimum.accumulate(np.where(lies >= 0, at, 2 * w)[:, ::-1], axis=1)[:, ::-1]
    long = np.minimum(at - left, right - at)
    return lies[rows, np.clip(np.where(at - left <= right - at, left, right), 0, w - 1)], long


def _grain(rest: np.ndarray, clean: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Texture of the paper for a hole in it, taken from next to it."""
    h, w = hole.shape
    if h * w <= 40_000:
        return _weave(rest, clean, hole)
    # a long stroke: piece by piece, each from the place that goes on best with what is around the piece
    out, rng, side, rim = rest * clean[..., None], np.random.default_rng(0), 48, 4
    have, g = clean.copy(), rest.mean(-1)
    level = out.mean(-1)
    for y in range(0, h, side):
        for x in range(0, w, side):
            left = hole[y:y + side, x:x + side].copy()
            if not left.any():
                continue
            y0, x0, y1, x1 = max(0, y - rim), max(0, x - rim), min(h, y + side + rim), min(w, x + side + rim)
            need = hole[y0:y1, x0:x1] & ~have[y0:y1, x0:x1]
            ring, at = have[y0:y1, x0:x1], level[y0:y1, x0:x1]
            ph, pw = need.shape
            usual = float(np.square(at * ring).sum()) / max(1, np.count_nonzero(ring)) + 1e-3
            for _ in range(3):
                best, wanted = None, max(1, np.count_nonzero(need))
                for q, p in zip(rng.integers(max(0, y0 - 5 * side), min(h - ph, y0 + 5 * side) + 1, 60),
                                rng.integers(max(0, x0 - 5 * side), min(w - pw, x0 + 5 * side) + 1, 60)):
                    c = clean[q:q + ph, p:p + pw]
                    miss = 1 - np.count_nonzero(c & need) / wanted
                    if best and 3 * miss >= best[0]:
                        continue
                    both = ring & c
                    n = np.count_nonzero(both)
                    cost = 3 * miss + (float((np.square(g[q:q + ph, p:p + pw] - at) * both).sum()) / n / usual if n else 2)
                    if best is None or cost < best[0]:
                        best = cost, q, p
                _, q, p = best
                ok = clean[q:q + ph, p:p + pw] & need
                out[y0:y1, x0:x1][ok] = rest[q:q + ph, p:p + pw][ok]
                level[y0:y1, x0:x1][ok] = g[q:q + ph, p:p + pw][ok]
                need &= ~ok
                if not need.any():
                    break
            if need.any():
                noise = _soften(rng.normal(0, float(rest[clean].std()) * 1.6, need.shape))
                out[y0:y1, x0:x1][need] = noise[need][:, None]
            have[y0:y1, x0:x1] |= hole[y0:y1, x0:x1]
    return out


def usual_paper(page) -> np.ndarray:
    """The colour of most of the paper of a page."""
    px = page.get_pixmap(dpi=40, colorspace=pymupdf.csRGB, alpha=False, annots=False)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(-1, 3)
    for c in _colours(a):
        if not _dark(c):
            return c
    return np.array([255.0] * 3, np.float32)


# ---------------------------------------------------------------- rubbing out

class Rubbed:
    """What a stroke took. ink: where there was ink before, gone: the pixels that are clean now, touched: all it went over."""

    def __init__(self, grid, window, ink, gone, touched=None):
        self.grid, self.window, self.ink, self.gone = grid, window, ink, gone
        self.touched = gone if touched is None else touched
        self.look = None        # draws a part of the page as it is now
        self.first: Rubbed | None = None        # what the same stroke took before that

    @property
    def empty(self) -> bool:
        """There was nothing but bare paper under it."""
        return int((self.ink & self.touched).sum()) <= 0.01 * int(self.touched.sum()) and (not self.first or self.first.empty)

    def took(self, r, left: float) -> bool:
        """Is nothing of what stood in this box to be seen any more? left: the part of it that may remain."""
        if self.first and self.first.took(r, left):
            return True
        i0, j0, i1, j1 = self.grid.cells(r)
        x, y = self.window[:2]
        if i1 <= i0 or j1 <= j0:
            return False
        if i0 < x or j0 < y or i1 > self.window[2] or j1 > self.window[3]:
            return self._last(i0, j0, i1, j1, left)
        cut = np.s_[j0 - y:j1 - y, i0 - x:i1 - x]
        ink, gone = self.ink[cut], self.gone[cut]
        if not gone.any():
            return False
        n = int(ink.sum())
        return int((ink & ~gone).sum()) <= left * n if n else float(gone.mean()) > 0.6

    def _last(self, i0, j0, i1, j1, left: float) -> bool:
        """The same for something larger than the surroundings of the stroke: it took the last of it if nothing is there now."""
        x, y = self.window[:2]
        cut = np.s_[max(0, j0 - y):max(0, j1 - y), max(0, i0 - x):max(0, i1 - x)]
        if not self.look or not (self.ink[cut] & self.touched[cut]).any() or (i1 - i0) * (j1 - j0) > 20_000_000:
            return False
        m = math.ceil(NEAR / 2 / self.grid.sx)
        a = self.look((i0 - m, j0 - m, i1 + m, j1 + m))
        ground, _, grain = paper(a, np.zeros(a.shape[:2], bool), self.grid.sx, (255.0, 255.0, 255.0))
        rest = np.abs(a - ground).max(-1)[m:-m, m:-m] > max(28.0, 5 * grain)
        return float(rest.mean()) <= left / 5


def rub(page, stroke: Stroke, only_ink=False) -> Rubbed:
    """Rub out what a stroke covers. only_ink: where there is nothing but bare paper, that stays as it is."""
    g = stroke.grid
    end = g.cells(page.rect)
    b = stroke.bounds
    b = max(b[0], end[0]), max(b[1], end[1]), min(b[2], end[2]), min(b[3], end[3])
    if b[0] >= b[2] or b[1] >= b[3]:
        return Rubbed(g, (0, 0, 0, 0), np.zeros((0, 0), bool), np.zeros((0, 0), bool))
    mx, my = math.ceil(NEAR / g.sx), math.ceil(NEAR / g.sy)
    window = max(b[0] - mx, end[0]), max(b[1] - my, end[1]), min(b[2] + mx, end[2]), min(b[3] + my, end[3])
    a, gone = seen(page, g, window), stroke.mask(window)
    ink, usual, lie = np.zeros(gone.shape, bool), usual_paper(page), stroke.lie or Lie(page)
    lie.page = page
    fill, clean, near = np.empty_like(a), np.zeros(a.shape if stroke.free else 0, np.float32), np.zeros(gone.shape if stroke.free else 0, np.float32)
    todo = gone.copy()
    side, (h, w) = 512, gone.shape
    parts = []
    for y in range(0, h, side):
        for x in range(0, w, side):
            part = gone[y:y + side, x:x + side]
            if not part.any():
                continue
            ys, xs = np.nonzero(part.any(1))[0], np.nonzero(part.any(0))[0]
            box = int(x + xs[0]), int(y + ys[0]), int(x + xs[-1] + 1), int(y + ys[-1] + 1)
            wide = max(0, box[0] - mx), max(0, box[1] - my), min(w, box[2] + mx), min(h, box[3] + my)
            cut = np.s_[wide[1]:wide[3], wide[0]:wide[2]]
            edges = (wide[0] + window[0] <= end[0], wide[1] + window[1] <= end[1], wide[2] + window[0] >= end[2], wide[3] + window[1] >= end[3])
            far = lie.at(g, (window[0] + wide[0], window[1] + wide[1], window[0] + wide[2], window[1] + wide[3]))
            ground, new, grain = paper(a[cut], gone[cut], (g.sx + g.sy) / 2, usual, edges, far)
            ink[cut] |= np.abs(a[cut] - ground).max(-1) > max(28.0, 5 * grain)
            if stroke.free:
                clean[cut], near[cut] = ground, max(28.0, 5 * grain)
            mine = np.s_[box[1]:box[3], box[0]:box[2]]
            fill[mine] = new[box[1] - wide[1]:box[3] - wide[1], box[0] - wide[0]:box[2] - wide[0]]
            parts.append((mine, box))
    if only_ink and int((ink & gone).sum()) <= 0.002 * int(gone.sum()):
        return Rubbed(g, window, ink & ~gone, gone)
    _from_picture(page, g, window, todo, fill, stroke)
    if stroke.free:
        _lay_free(page, stroke, window, todo, fill)
        # a pixel is clean when nothing is left in it, however many strokes that took
        return Rubbed(g, window, ink, gone & ~(np.abs(seen(page, g, window) - clean).max(-1) > near), gone)
    for mine, box in parts:
        if todo[mine].any():
            at = g.rect(box[0] + window[0] + 0.02, box[1] + window[1] + 0.02, box[2] + window[0] - 0.02, box[3] + window[1] - 0.02)
            lay(page, at, np.dstack([fill[mine], np.where(todo[mine], 255, 0)]).astype(np.uint8))
    return Rubbed(g, window, ink, gone)


def _lay_free(page, stroke: Free, window: tuple, todo: np.ndarray, fill: np.ndarray):
    """The paper as fine as the pixels are, cut out along the stroke much finer than that."""
    if not todo.any():
        return
    k = stroke.fine
    side, (h, w) = max(1, 2048 // k), todo.shape
    ys, xs = np.nonzero(todo.any(1))[0], np.nonzero(todo.any(0))[0]
    for y in range(int(ys[0]), int(ys[-1]) + 1, side):
        for x in range(int(xs[0]), int(xs[-1]) + 1, side):
            x1, y1 = min(w, x + side + 1), min(h, y + side + 1)     # one more: no gap to the next part
            if not todo[y:y1, x:x1].any():
                continue
            show = stroke.cover((x + window[0], y + window[1], x1 + window[0], y1 + window[1]), k)
            show[~np.repeat(np.repeat(todo[y:y1, x:x1], k, 0), k, 1)] = 0
            r, c = np.nonzero(show.any(1))[0] // k, np.nonzero(show.any(0))[0] // k
            if not len(r):
                continue
            r0, r1, c0, c1 = int(r[0]), int(r[-1]) + 1, int(c[0]), int(c[-1]) + 1
            mine, part = todo[y + r0:y + r1, x + c0:x + c1], fill[y + r0:y + r1, x + c0:x + c1].astype(np.uint8)
            part[~mine] = part[mine].mean(0)
            at = stroke.grid.rect(x + c0 + window[0] + 0.012, y + r0 + window[1] + 0.012, x + c1 + window[0] - 0.012, y + r1 + window[1] - 0.012)
            lay(page, at, part, mask=to_png(show[r0 * k:r1 * k, c0 * k:c1 * k]))


def _from_picture(page, g: Grid, window: tuple, todo: np.ndarray, fill: np.ndarray, stroke: Stroke):
    """Take the pixels out of a picture that lies on the page, if one is on top there. Clears in `todo` what it did."""
    ys, xs = np.nonzero(todo)
    i, j = xs + window[0] + 0.5, ys + window[1] + 0.5
    x, y = g.x + i * g.sx, g.y + j * g.sy
    area = pymupdf.Rect(x.min(), y.min(), x.max(), y.max()) + (-g.sx / 2, -g.sy / 2, g.sx / 2, g.sy / 2)
    if stroke.free:
        r = stroke.grid.rect(*stroke.bounds)
        area = area & r if not (area & r).is_empty else area
    all_of = [im for im in placed(page) if not (im["rect"] & area).is_empty]
    if not all_of or all_of[-1]["own"] or not all_of[-1]["xref"]:
        return
    im, pdf = all_of[-1], page.parent
    if abs(im["rect"] & page.rect) > 0.45 * abs(page.rect):     # the scan itself: written again it would grow many times over
        return
    if im["xref"] in scan_layers(page):       # under the letters of such a scan their shadow is left in the paper
        return
    if sum(p["xref"] == im["xref"] for p in placed(page)) > 1 or \
            any(x[0] == im["xref"] for p in pdf if p.number != page.number for x in p.get_images(full=True)):
        return      # it is also elsewhere, and there it must stay whole
    log = page.get_bboxlog()
    mine = [k for k, (what, box) in enumerate(log) if what == "fill-image" and max(abs(p - q) for p, q in zip(box, im["rect"])) < 1]
    if not mine or any(what != "ignore-text" and not (pymupdf.Rect(box) & area).is_empty for what, box in log[mine[-1] + 1:]):
        return      # something lies over it
    done = _out_of(page, im, g, window, todo, fill, stroke, (x, y))
    if done is not None:
        todo[ys[done], xs[done]] = False


def _out_of(page, im: dict, g: Grid, window: tuple, todo: np.ndarray, fill, stroke: Stroke, at: tuple):
    """Take pixels out of one picture. at: where the pixels of `todo` lie on the page. -> which of them are done, or None."""
    pdf, (x, y) = page.parent, at
    m = ~pymupdf.Matrix(im["transform"])
    u, v = x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f
    on = (u >= 0) & (u < 1) & (v >= 0) & (v < 1)
    if not on.any():
        return
    mask = pdf.xref_get_key(im["xref"], "SMask")
    soft = mask[0] == "xref"
    if not soft and (stroke.free or pdf.xref_get_key(im["xref"], "Mask")[0] != "null" or pdf.xref_get_key(im["xref"], "ImageMask")[1] == "true"):
        return      # a stencil; or a part of a pixel would have to get another colour
    # its pixels, by where the middle of each lies on the page
    W, H, k = im["width"], im["height"], 1
    if soft:        # what lets through may be finer than the picture, and becomes so for a part of a pixel
        mask = int(mask[1].split()[0])
        alpha = pymupdf.Pixmap(pdf, mask)
        w0, W, H = W, alpha.width, alpha.height
        alpha = np.frombuffer(alpha.samples, np.uint8).reshape(H, alpha.stride)[:, :W * alpha.n:alpha.n].copy()
        while stroke.free and W * H * k * k * 4 <= 16_000_000 and W * k * 2 <= w0 * min(64, stroke.fine):
            k *= 2
        if k > 1:
            alpha, W, H = np.repeat(np.repeat(alpha, k, 0), k, 1), W * k, H * k
    pu, pv = (abs(m.a) * g.sx + abs(m.c) * g.sy) / 2 * W + 2, (abs(m.b) * g.sx + abs(m.d) * g.sy) / 2 * H + 2       # x and y are middles
    c0, c1 = max(0, math.floor(u[on].min() * W - pu)), min(W, math.ceil(u[on].max() * W + pu))
    r0, r1 = max(0, math.floor(v[on].min() * H - pv)), min(H, math.ceil(v[on].max() * H + pv))
    fu, fv = np.meshgrid((np.arange(c0, c1) + 0.5) / W, (np.arange(r0, r1) + 0.5) / H)
    a, b, c, d, e, f = im["transform"]
    ci, cj = (fu * a + fv * c + e - g.x) / g.sx + 1e-4 - window[0], (fu * b + fv * d + f - g.y) / g.sy + 1e-4 - window[1]
    fi, fj = ci, cj
    ci, cj = np.floor(ci).astype(int), np.floor(cj).astype(int)
    ok = (ci >= 0) & (cj >= 0) & (ci < todo.shape[1]) & (cj < todo.shape[0])
    ok[ok] = todo[cj[ok], ci[ok]]
    if not ok.any():
        return
    if soft:        # its transparent parts grow
        part = alpha[r0:r1, c0:c1]
        if stroke.free:
            b = stroke.bounds
            n = max(1, min(stroke.fine, int(math.sqrt(16_000_000 / ((b[2] - b[0]) * (b[3] - b[1]))))))
            cover = stroke.cover(b, n)
            x, y = np.floor((fi + window[0] - b[0]) * n).astype(int), np.floor((fj + window[1] - b[1]) * n).astype(int)
            ok &= (x >= 0) & (y >= 0) & (x < cover.shape[1]) & (y < cover.shape[0])
            ok[ok] = cover[y[ok], x[ok]] > 0
            if not (part[ok] > 8).any():
                return
            part[ok] = part[ok] * (1 - cover[y[ok], x[ok]] / 255.0)
        else:
            if not (part[ok] > 8).any():
                return      # nothing of it is to be seen there: what is meant lies below
            part[ok] = 0
        new = pdf.get_new_xref()        # one of its own: another picture may share the old one
        matte = pdf.xref_get_key(mask, "Matte")
        pdf.update_object(new, f"<</Type/XObject/Subtype/Image/Width {W}/Height {H}/BitsPerComponent 8/ColorSpace/DeviceGray"
                               f"{'/Matte' + matte[1] if matte[0] == 'array' else ''}>>")
        pdf.update_stream(new, alpha.tobytes(), new=True, compress=True)
        pdf.xref_set_key(im["xref"], "SMask", f"{new} 0 R")
    else:
        px = pymupdf.Pixmap(pdf, im["xref"])
        if px.alpha:
            px = pymupdf.Pixmap(px, 0)
        px = pymupdf.Pixmap(pymupdf.csRGB, px)
        pixels = np.frombuffer(px.samples, np.uint8).reshape(H, px.stride)[:, :W * 3].reshape(H, W, 3).copy()
        part = pixels[r0:r1, c0:c1]
        part[ok] = np.clip(fill[cj[ok], ci[ok]], 0, 255)
        photo = pdf.xref_get_key(im["xref"], "Filter")[1].find("DCT") >= 0 and W * H > 3_000_000
        page.replace_image(im["xref"], stream=to_png(pixels, "JPEG", 97) if photo else to_png(pixels))
    return on


def rub_words(page, stroke: Stroke) -> Rubbed:
    """Rub out what a stroke covers of words that are apart from their paper. The paper stays as it is."""
    g, end = stroke.grid, stroke.grid.cells(page.rect)
    b = stroke.bounds
    window = max(b[0], end[0]), max(b[1], end[1]), min(b[2], end[2]), min(b[3], end[3])
    none = np.zeros((0, 0), bool)
    if window[0] >= window[2] or window[1] >= window[3]:
        return Rubbed(g, (0, 0, 0, 0), none, none)
    area = g.rect(*window)
    hit = [i for i in placed(page) if i["word"] and not (i["rect"] & area).is_empty]
    for i in hit:       # letters may reach further than the stroke
        window = tuple(f(p, q) for f, p, q in zip((min, min, max, max), window, g.cells(i["rect"])))
    window = max(window[0], end[0]), max(window[1], end[1]), min(window[2], end[2]), min(window[3], end[3])
    before, todo = seen(page, g, window).astype(np.int16), stroke.mask(window)
    left = only_paper(page, g, window)
    ys, xs = np.nonzero(todo)
    x, y = g.x + (xs + window[0] + 0.5) * g.sx, g.y + (ys + window[1] + 0.5) * g.sy
    for i in hit:
        _out_of(page, i, g, window, todo, None, stroke, (x, y))
    after = seen(page, g, window).astype(np.int16)
    ink, rest = np.abs(before - left).max(-1) > 28, np.abs(after - left).max(-1) > 28
    return Rubbed(g, window, ink, todo & ~rest, todo)


def without_words(page) -> pymupdf.Document:
    """A copy of a page without the words that are apart from their paper; with everything else that is on it."""
    tmp = pymupdf.open()
    tmp.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=False, widgets=False, links=False)
    for x in {i[0] for i in tmp[0].get_images(full=True)}:
        if is_word(tmp, x):         # nothing is drawn in its place
            tmp.update_object(x, "<</Type/XObject/Subtype/Form/BBox[0 0 0 0]>>")
            tmp.update_stream(x, b" ", new=True, compress=False)
    return tmp


def only_paper(page, g: Grid, window: tuple) -> np.ndarray:
    """A part of a page without the words that are apart from it."""
    tmp = without_words(page)
    try:
        return seen(tmp[0], g, window).astype(np.int16)
    finally:
        tmp.close()


def colour_of(pdf, xref: int) -> tuple:
    """The colour of a word, 0 to 1."""
    px, mask = pymupdf.Pixmap(pdf, xref), pdf.xref_get_key(xref, "SMask")
    a = np.frombuffer(px.samples, np.uint8).reshape(-1, px.n)[:, :3].astype(np.float32)
    if mask[0] == "xref":
        m = np.frombuffer(pymupdf.Pixmap(pdf, int(mask[1].split()[0])).samples, np.uint8)
        a = a[m >= m.max() * 0.8] if m.size == len(a) and m.max() else a
    return tuple(float(v) / 255 for v in np.median(a, axis=0))
