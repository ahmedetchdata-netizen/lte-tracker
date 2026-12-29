"""Changes inside tables: the text of a cell, and whole rows and columns."""
from __future__ import annotations

import contextlib
from dataclasses import replace

import numpy as np
import pymupdf
from PySide6.QtCore import QPointF
from PySide6.QtGui import QTransform

from . import content, pagetext, regrid, tables
from .finish import pen
from .textengine import TextStyle, layout, restyle

EDGE = 0.6      # half of a border


class NoRoom(Exception):
    """The page has no empty space left for one more "row" or "column"."""


class Crooked(Exception):
    """Rows and columns of a table that leans in its picture cannot be cut apart level."""


def _scaled(move, k: float):
    """A transform of points, for pixels of which there are k in a point."""
    return QTransform.fromScale(1 / k, 1 / k) * move * QTransform.fromScale(k, k)


def _spot(p, move):
    q = move.map(QPointF(p.x, p.y)) if move else None
    return pymupdf.Point(q.x(), q.y()) if move else p


def _turn(r, move, whole=False):
    """A box after a transform: through the middles of its sides, or around all of it."""
    a, b, c, d = (_spot(p, move) for p in (r.tl, r.tr, r.br, r.bl))
    if whole:
        return pymupdf.Rect(min(p.x for p in (a, b, c, d)), min(p.y for p in (a, b, c, d)), max(p.x for p in (a, b, c, d)), max(p.y for p in (a, b, c, d)))
    return pymupdf.Rect((a.x + d.x) / 2, (a.y + b.y) / 2, (b.x + c.x) / 2, (c.y + d.y) / 2)


def _sizes(borders: list) -> list:
    return [b - a for a, b in zip(borders, borders[1:])]


def _middle(g: np.ndarray, at: float, k: float) -> int:
    """The pixel between the halves of an upright border near `at`. A cut anywhere else would leave a slit."""
    reach, side = round(1.8 * k), round(3.2 * k)
    lo, hi = max(side, round(at) - reach), min(g.shape[1] - side, round(at) + reach + 1)
    if hi - lo < 3:
        return round(at)
    # how much every column differs from what is on both sides of it
    v = np.arange(lo, hi)
    odd = np.abs(g[:, v] - (g[:, v - side] + g[:, v + side]) / 2).mean(axis=0)
    odd = np.clip(odd - np.median(odd) - 0.4 * (odd.max() - np.median(odd)), 0, None)
    return round(at) if odd.sum() < 1 else int(round(float((odd * (v + 0.5)).sum() / odd.sum())))


def _wipe(px: np.ndarray, rect, k: float):
    """Take out what is still written in a cell of a scan after the words that were read are gone."""
    m = max(2, round(2.6 * k))
    a = px[round(rect.y0 * k) + m:round(rect.y1 * k) - m, round(rect.x0 * k) + m:round(rect.x1 * k) - m]
    if min(a.shape[:2]) < 6:
        return
    g = a.astype(np.float32).mean(axis=2)
    off = np.abs(g - np.median(g))
    ink = off > max(40.0, 7 * float(np.median(off)))
    if ink.sum() < 6:
        return
    from .scan import _spread
    ink = _spread(ink, max(2, round(0.7 * k)))
    rows = np.flatnonzero(~ink.any(axis=1))
    if len(rows) >= 4:      # bare rows of the same cell in place of the written ones
        out = np.flatnonzero(ink.any(axis=1))
        a[out] = a[np.resize(np.concatenate([rows, rows[::-1]]), len(out))]
    else:
        a[ink] = np.median(a[~ink], axis=0) if (~ink).any() else np.median(a.reshape(-1, 3), axis=0)


def _packed(pixels: np.ndarray) -> bytes:
    """A picture file of these pixels: without loss unless that takes far more space."""
    pixels = np.ascontiguousarray(pixels)
    h, w = pixels.shape[:2]
    if np.abs(pixels.astype(np.int16) - pixels[..., :1]).max() < 3:
        px = pymupdf.Pixmap(pymupdf.csGRAY, w, h, np.ascontiguousarray(pixels[..., 0]).tobytes(), False)
    else:
        px = pymupdf.Pixmap(pymupdf.csRGB, w, h, pixels.tobytes(), False)
    exact, small = px.tobytes("png"), px.tobytes("jpeg", jpg_quality=95)
    return exact if len(exact) < 1.5 * len(small) else small


class CellEdits:
    """Part of Document."""

    _restacked = 0      # counts changes to rows and columns, which move the pictures of a page

    def tables(self, n: int) -> list:
        """The ruled tables of a page, drawn or scanned."""
        page = self.pdf[n]
        found = tables.find(*tables.page_rules(page))
        if any(t.grid for t in found) or not self._picture(page):
            return found
        # Finding them in a picture takes a moment, and typing on a scan does not move them.
        key = self._pictures(page)
        known = self.__dict__.setdefault("_scanned_tables", {})
        if key not in known:
            from .scan import grids, put_back
            g, k = self._gray(page, 250)       # as for reading it: faint lines are lost in less
            found = grids(g, 250)
            put_back(found, k)
            while len(known) > 7:
                known.pop(next(iter(known)))
            known[key] = [t for t in found if len(t.cells) > 2]
        return known[key]

    def _pictures(self, page) -> tuple:
        """Stays the same as long as the large pictures of a page do."""
        return (page.parent is self.pdf or id(page.parent), page.xref, page.rotation, tuple(page.rect), self._restacked,
                tuple(tuple(round(v) for v in i["bbox"]) for i in page.get_image_info() if abs(pymupdf.Rect(i["bbox"])) > 0.1 * abs(page.rect)))

    @staticmethod
    def _picture(page) -> bool:
        big = abs(page.rect) * 0.45
        return any(abs(pymupdf.Rect(i["bbox"]) & page.rect) > big for i in page.get_image_info())

    @staticmethod
    def _gray(page, dpi: int) -> tuple:
        px = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32), 72 / dpi

    def _fill(self, n: int, r) -> np.ndarray:
        """Brightness inside a cell, 0 to 1."""
        px = self.pdf[n].get_pixmap(dpi=72, clip=r + (2, 2, -2, -2), colorspace=pymupdf.csGRAY, alpha=False)
        return np.frombuffer(px.samples, np.uint8).astype(np.float32) / 255 if px.width and px.height else np.ones(1)

    def cell_of(self, n: int, ln):
        """(table, cell) around a line of text, or None."""
        r = ln.rect
        found = [(t, t.cell_at(pymupdf.Point((r.x0 + r.x1) / 2, ln.baseline - 0.3 * ln.size))) for t in self.tables(n)]
        return min(((t, c) for t, c in found if c), key=lambda x: abs(x[1].rect), default=None)

    @staticmethod
    def lines_in(lines: list, rect) -> list:
        return sorted((x for x in lines if pymupdf.Point((x.rect.x0 + x.rect.x1) / 2, x.baseline - 0.3 * x.size) in rect),
                      key=lambda x: x.row)

    def cell_look(self, n: int, table, cell, lines=None) -> tuple:
        """-> (style, pad): how text in this cell looks. An empty one takes after its neighbours."""
        lines = self.lines(n) if lines is None else lines
        own = self.lines_in(lines, cell.rect)
        like, at = own, cell
        if not any(c.isalnum() for x in own for c in x.text):       # empty, or only a dash
            others = [c for c in table.cells if c is not cell]
            # the head of a table has colours of its own
            for c in sorted(others, key=lambda c: ((c.row == 0) != (cell.row == 0), c.col != cell.col,
                                                   abs(c.row - cell.row), abs(c.col - cell.col))):
                like, at = [x for x in self.lines_in(lines, c.rect) if any(i.isalnum() for i in x.text)], c
                if like:
                    break
        if not like:
            return TextStyle(size=max(6.0, min(12.0, cell.rect.height * 0.55)), align="center"), 4.0
        style = self.style_of(max(like, key=lambda x: len(x.text)), n)
        if at.row == 0 and cell.row:
            style = restyle(style, bold=False)
        if at is not cell:      # white on a dark fill there may be white on white here
            back = np.median(self._fill(n, cell.rect))
            if abs(back - np.dot(style.color, (0.299, 0.587, 0.114))) < 0.25:
                style = replace(style, color=(0.1, 0.1, 0.1) if back > 0.45 else (0.96, 0.96, 0.96))
        if own and at is not cell:
            like, at = own, cell
        side = [(x.rect.x0 - at.rect.x0, at.rect.x1 - x.rect.x1) for x in like]
        if all(abs(a - b) < max(2.0, 0.06 * at.rect.width) for a, b in side) and (len(like) > 1 or min(side[0]) > 7):
            al = "center"
        elif max(min(p) for p in side) > 2 and len(side) == 1 and max(side[0]) < 9:
            al = "right" if like[0].rtl else "left"
        else:
            al = "left" if min(p[0] for p in side) < min(p[1] for p in side) else "right"
        pad = max(2.0, min(6.0, min(min(p) for p in side)))
        return replace(style, align=al), pad

    def set_cell(self, n: int, table, cell, text: str, style: TextStyle | None = None):
        """Write a cell anew. The text wraps inside it; a row that gets too low grows if the page has room."""
        look, pad = self.cell_look(n, table, cell)
        old = self.lines_in(self.lines(n), cell.rect)
        style = look if style is None else replace(style, align=look.align if style.align == "auto" else style.align)
        if len(old) > 1:
            style = replace(style, line_height=max(0.9, (old[-1].baseline - old[0].baseline) / (len(old) - 1) / old[0].size))
        r, wide = pymupdf.Rect(cell.rect), cell.rect.width - 2 * pad
        text = text.strip()
        lay = layout(text, style, wide, None)
        scanned, tilt, drop = any(x.hidden for x in old), 0.0, self._drop(n, old[0]) if old else 0.0
        margin = 1.5
        if old:         # as far from the borders as before
            above, below = old[0].baseline - 0.75 * old[0].size - r.y0, r.y1 - old[-1].baseline - 0.2 * old[0].size
            margin = max(1.5, min(above, below, 6))

        def height():
            return (len(lay.lines) - 1) * lay.pitch + 0.95 * style.size + 2 * margin
        with self.edit("cell"):
            need = height()
            if text and need > r.height + 0.5:
                grown = False
                if cell.rows == 1 and not self._picture(self.pdf[n]):
                    with contextlib.suppress(NoRoom):
                        self._stretch(n, table, cell.row, need - r.height)
                        r.y1, grown = r.y1 + need - r.height, True
                while not grown and need > r.height + 0.5 and style.size > 4:
                    style = replace(style, size=style.size * 0.95)
                    lay = layout(text, style, wide, None)
                    margin = min(margin, 1.5)
                    need = height()
            page = self._page(n)
            if old:
                tilt, ink = self._lift(page, [x for x in old if x.hidden])
                tilt = old[0].tilt or tilt
                self._erase_text(page, old)
                if ink and max(style.color) < 0.1 and not self.scan_look(n, old[0]):
                    style = replace(style, color=ink[0][2])
            if not text:
                return
            tall = (len(lay.lines) - 1) * lay.pitch
            if old:
                first, last = old[0].baseline, old[-1].baseline
                if len(old) == len(lay.lines) or above + 3 < below or r.y1 > cell.rect.y1:
                    y = first
                elif below + 3 < above:
                    y = r.y1 - (cell.rect.y1 - last) - tall
                else:
                    y = (first + last) / 2 - tall / 2
            else:
                y = (r.y0 + r.y1) / 2 - tall / 2 + 0.28 * style.size
                level = [x.baseline for x in self.lines(n) if not scanned and r.y0 < x.baseline < r.y1
                         and table.rect.x0 < x.rect.x0 < table.rect.x1]
                if level and len(lay.lines) == 1:       # on one line with the rest of its row
                    y = min(level, key=lambda v: abs(v - y))
            y = max(r.y0 + 0.9 * style.size, min(y + drop, r.y1 - tall - 0.25 * style.size))
            o = pen(page, style)
            for i, ln in enumerate(lay.lines):
                x = {"left": r.x0 + pad, "right": r.x1 - pad - ln.width, "center": (r.x0 + r.x1 - ln.width) / 2}.get(
                    style.align, r.x1 - pad - ln.width if ln.rtl else r.x0 + pad)
                o.line(ln, style, x, y + i * lay.pitch, matrix=o.slope(tilt, x, y + i * lay.pitch, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            o.commit()

    # -- rows and columns

    def add_row(self, n: int, table, row: int, below=True):
        """An empty row that looks like `row`, next to it. What is under the table goes down."""
        table, k = self._snapped(n, table)
        h = table.ys[row + 1] - table.ys[row]
        low, up = self._corridor(n, table)
        foot = table.ys[-1] + EDGE + (0.6 if k else 0)
        end = self._space_below(n, foot, h, low, up, table.move)
        with self.edit("row"):
            along = regrid.Axis.added(table.ys, _sizes(table.ys), row, below, h)
            self._regrid(n, table, k, along, False, below=(foot, end, h, low, up))

    def delete_row(self, n: int, table, row: int):
        """The rows below come up; what is below the table stays where it is."""
        table, k = self._snapped(n, table)
        with self.edit("row"):
            self._regrid(n, table, k, regrid.Axis.removed(table.ys, row), False)

    def add_column(self, n: int, table, col: int, right=True):
        """An empty column that looks like `col`, next to it.

        The table grows into the free space beside it, up to the margin. When that is not enough the
        columns give what they have to spare; their words keep their size and their looks."""
        table, k = self._snapped(n, table)
        sizes = _sizes(table.xs)
        far = self._arabic(self._flat(self.lines(n), table.move), table)
        ink = self._ink_in(n, table, True)
        want = min(sizes[col], max(40.0, sum(sizes) / len(sizes)))
        room = self._space_beside(n, table, far)
        spare = self._spare(table, sizes, ink)
        take = min(max(0.0, want - room), sum(spare))
        size = min(want, room + take)
        if size < min(want, 30):        # past the margin, but still on the paper
            size = min(want, self._space_beside(n, table, far, 12) + take)
        if size < min(want, 24):
            raise NoRoom("column")
        if take:
            sizes = [w - take * s / sum(spare) for w, s in zip(sizes, spare)]
        if k:       # whole pixels
            sizes, size = [round(w * k) / k for w in sizes], round(size * k) / k
        with self.edit("column"):
            self._regrid(n, table, k, regrid.Axis.added(table.xs, sizes, col, right, size, far), True, ink)

    def delete_column(self, n: int, table, col: int):
        """The other columns close up towards the side where the table starts, as wide as they were."""
        table, k = self._snapped(n, table)
        far = self._arabic(self._flat(self.lines(n), table.move), table)
        # one that runs out of the picture goes on doing so
        cut = k and (table.xs[0] < 4 if far else table.xs[-1] > self.pdf[n].rect.width - 4)
        ink = self._ink_in(n, table, True)
        with self.edit("column"):
            self._regrid(n, table, k, regrid.Axis.removed(table.xs, col, far, cut and self._spare(table, _sizes(table.xs), ink)), True, ink)

    def _stretch(self, n: int, table, row: int, by: float):
        """Make a row taller. Its words stay at the top."""
        low, up = self._corridor(n, table)
        end = self._space_below(n, table.ys[-1] + EDGE, by, low, up)
        sizes = _sizes(table.ys)
        sizes[row] += by
        self._regrid(n, table, 0, regrid.Axis.resized(table.ys, sizes), False, below=(table.ys[-1] + EDGE, end, by, low, up), hold=True)

    def _snapped(self, n: int, table) -> tuple:
        """-> (the table, 0), or for one in a scan (the table with its borders on whole pixels, pixels a point).

        One that leans in its picture is taken as if the page were turned until it is level: its `move` leads there."""
        if any(t.grid for t in tables.find(*tables.page_rules(self.pdf[n]))) or not self._picture(self.pdf[n]):
            return table, 0
        move, flat = (table.move, table.level) if table.lean > 1.5 else (None, table)
        if table.lean > 1.5 and not flat:
            raise Crooked()
        big = max(self.pdf[n].get_image_info(), key=lambda i: abs(pymupdf.Rect(i["bbox"])))
        k = max(150 / 72, min(300 / 72, big["width"] / max(1.0, pymupdf.Rect(big["bbox"]).width)))
        if move:        # turned there and back: finer, or it would get blurred
            size = self.pdf[n].rect
            k = max(k, min(2 * k, (2e7 / (size.width * size.height)) ** 0.5))
        g = self._view(self.pdf[n], k, move).astype(np.float32).mean(axis=2)
        x0, y0, x1, y1 = (round(v * k) for v in flat.rect)
        xs = [_middle(g[max(0, y0):y1], v * k, k) / k for v in flat.xs]
        ys = [_middle(g[:, max(0, x0):x1].T, v * k, k) / k for v in flat.ys]
        return tables.Table(xs, ys, [replace(c, rect=pymupdf.Rect(xs[c.col], ys[c.row], xs[c.col + c.cols], ys[c.row + c.rows]))
                                     for c in flat.cells], 0.0, None, move), k

    @staticmethod
    def _view(page, k: float, move=None) -> np.ndarray:
        """The page as a picture of k pixels a point, turned by `move`."""
        px = page.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False, annots=False, colorspace=pymupdf.csRGB)
        a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3)
        if move:
            from .scan import turned
            a = turned(a, _scaled(move, k), px.width, px.height)
        return a

    def _bright(self, page, dpi: int, move=None) -> tuple:
        """-> (brightness of the page, points a pixel)."""
        if not move:
            return self._gray(page, dpi)
        return self._view(page, dpi / 72, move).astype(np.float32) @ np.float32([0.299, 0.587, 0.114]), 72 / dpi

    def _flat(self, lines: list, move) -> list:
        """Lines with their boxes where they are on the turned page."""
        return lines if not move else [replace(x, rect=_turn(x.level, move), baseline=_turn(pymupdf.Rect(
            x.level.x0, x.baseline, x.level.x1, x.baseline), move).y0) for x in lines]

    def _arabic(self, lines: list, table) -> bool:
        """Does the table begin at the right?"""
        inside = self.lines_in(lines, table.rect)
        arabic = sum(x.rtl for x in inside)
        return arabic > 0 and arabic >= sum(not x.rtl and any(c.isalpha() for c in x.text) for x in inside)

    def _ink_in(self, n: int, table, x: bool) -> dict:
        """Index of a cell → where in it, along, something is written or drawn. Empty cells are left out."""
        page, lines, out = self.pdf[n], self._flat(self.lines(n), table.move), {}
        scanned = self._picture(page)
        g, k = self._bright(page, 144, table.move)
        for i, c in enumerate(table.cells):
            r = c.rect + ((3.5, 3.5, -3.5, -3.5) if scanned else (2.2, 2.2, -2.2, -2.2))
            a = g[max(0, int(r.y0 / k)):max(0, int(r.y1 / k)), max(0, int(r.x0 / k)):max(0, int(r.x1 / k))]
            spots = [(q.x0, q.x1) if x else (q.y0, q.y1) for ln in self.lines_in(lines, c.rect) for q in [ln.rect]]
            if min(a.shape) > 2:
                off = np.abs(a - np.median(a))
                ink = off > max(45.0 if scanned else 22.0, 7 * float(np.median(off)))
                some = np.flatnonzero(ink.sum(axis=0 if x else 1) >= (2 if scanned else 1))
                if len(some) and (not scanned or spots or ink.sum() > 12):
                    base = r.x0 if x else r.y0
                    spots.append((base + some[0] * k, base + (some[-1] + 1) * k))
            if spots:
                lo, hi = (c.rect.x0, c.rect.x1) if x else (c.rect.y0, c.rect.y1)
                out[i] = max(lo, min(s[0] for s in spots)), min(hi, max(s[1] for s in spots))
        return out

    @staticmethod
    def _spare(table, sizes: list, ink: dict) -> list:
        """How much narrower every column could be."""
        used = {table.cells[i].col for i in ink if table.cells[i].cols == 1}
        spare = [max(0.0, w - (16 if c in used else 40)) for c, w in enumerate(sizes)]
        merged = []
        for i, (a, b) in ink.items():
            c = table.cells[i]
            left = c.rect.width - (b - a) - 2 * max(2.5, min(5.0, a - c.rect.x0, c.rect.x1 - b))
            if c.cols == 1:
                spare[c.col] = max(0.0, min(spare[c.col], left))
            else:
                merged.append((c, left))
        for c, left in merged:
            total = sum(spare[c.col:c.col + c.cols])
            if total > max(0.0, left):
                for j in range(c.col, c.col + c.cols):
                    spare[j] *= max(0.0, left) / total
        return spare

    def _space_beside(self, n: int, table, far: bool, edge: float | None = None) -> float:
        """How far the table can grow to the right, or to the left if `far`: over bare paper, up to the margin of the page."""
        page = self.pdf[n]
        g, k = self._bright(page, 144, table.move)
        r, wide = table.rect, page.rect.width
        if self._picture(page):
            from .scan import _paper
            g = np.where(g < _paper(g) * 0.8, 0.0, 255.0)
        if edge is None:
            seen = [x.rect for x in self._flat(self.lines(n), table.move)] + [t.rect for t in self.tables(n)]
            other = min(q.x0 for q in seen + [r]) if not far else wide - max(q.x1 for q in seen + [r])      # the margin across the page
            mine = wide - max(q.x1 for q in seen + [r]) if not far else min(q.x0 for q in seen + [r])
            edge = max(14.0, min(other, mine))
        band = g[max(0, int((r.y0 - 1) / k)):int((r.y1 + 1) / k) + 1]
        same = (np.abs(np.diff(band, axis=1)) < 5).all(axis=0)
        at, step = (int((r.x0 - 2.5) / k), -1) if far else (int((r.x1 + 2.5) / k), 1)
        stop = int(edge / k) if far else int((wide - edge) / k)
        run = 0
        while 0 < at < len(same) and (at - stop) * step < 0 and same[at]:
            run, at = run + 1, at + step
        blocked = (at - stop) * step < 0        # something stands there: keep a distance
        return max(0.0, run * k + 2.5 - (8 if blocked else 0)) if run else 0.0

    def _corridor(self, n: int, table) -> tuple:
        """How far to the left and right things under the table go down with it: not into a table beside it that is longer."""
        low, up, r = 0.0, self.pdf[n].rect.width, table.rect
        for t in self.tables(n):
            q = t.rect
            if q.y0 < r.y1 - 1 and q.y1 > r.y1 + 1:
                if q.x0 >= r.x1 - 1:
                    up = min(up, (r.x1 + q.x0) / 2)
                elif q.x1 <= r.x0 + 1:
                    low = max(low, (q.x1 + r.x0) / 2)
        return low, up

    def _space_below(self, n: int, y: float, need: float, low=0.0, up=1e9, move=None) -> float:
        """Where the first empty stretch of `need` points under y begins."""
        g, k = self._bright(self.pdf[n], 72, move)
        if self._picture(self.pdf[n]):
            from .scan import _paper
            g = np.where(g < _paper(g) * 0.8, 0.0, 255.0)
        g = g[:, int(low / k):max(int(low / k) + 2, int(up / k))]
        new = np.abs(np.diff(g, axis=0)) >= 5
        same = ~new.any(axis=1)
        if self._picture(self.pdf[n]):      # the shadow along the edge of a photograph is nothing written
            rim = max(2, int(0.03 * g.shape[1]))
            same = ~new[:, rim:-rim].any(axis=1) & (new.sum(axis=1) <= 3)
        same = np.concatenate([[False], same])
        rows, run = int(np.ceil(need / k)) + 6, 0       # rows that repeat the one above can be left out unseen
        for i in range(int(y / k) + 1, len(same)):
            run = run + 1 if same[i] else 0
            if run >= rows:
                return max(y, (i - run + 3) * k)
        raise NoRoom("row")

    def _regrid(self, n: int, table, k: float, along, x: bool, ink: dict | None = None, hold=False, below=None):
        """Carry out a change to the rows or columns of a table; everything else on the page stays or makes way."""
        page = self._page(n)
        move, back = table.move, table.move.inverted()[0] if table.move else None
        scan = k
        ink = self._ink_in(n, table, x) if ink is None else ink
        plan = regrid.Plan(table, along, x, ink, hold, below, () if scan else self._whole(page, table, x))
        lines = self.lines(n)
        flat = self._flat(lines, move)
        real = {id(f): ln for f, ln in zip(flat, lines)}

        def inside(cell):
            return [real[id(f)] for f in self.lines_in(flat, cell.rect)]
        # words merged over several columns that the rest of them cannot hold are written anew
        tight = []
        for i, (a, b) in ink.items():
            to = plan.places[i]
            if to and to[1] - to[0] < b - a + 4 and to[1] - to[0] < plan.table.cells[i].rect[2 if x else 3] - plan.table.cells[i].rect[0 if x else 1] - 0.5:
                own = inside(table.cells[i])
                if own and x:
                    tight.append((table.cells[i], " ".join(q.text for q in pagetext.reading_order(own)), self.cell_look(n, table, table.cells[i], flat)[0]))
        # every word goes with its cell
        groups: dict = {}
        for ln in lines:
            for a, b in pagetext.words(ln):
                q = pagetext.area(ln, a, b)
                p = _spot(pymupdf.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2 if ln.tilt else ln.baseline - 0.3 * ln.size), move)
                by = plan.move(*(p if x else (p.y, p.x)))
                if by is not None and any(p in c.rect for c, _, _ in tight):
                    by = None
                if by is not None and abs(by) < 0.005:
                    if not (scan and not ln.hidden and p in table.rect):      # typed over the scan: it stays on top
                        continue
                    by = 0.0
                parts = groups.setdefault(None if by is None else round(by, 2), [])
                if parts and parts[-1][0] is ln and not ln.text[parts[-1][2]:a].strip():
                    parts[-1] = (ln, parts[-1][1], b)
                else:
                    parts.append((ln, a, b))
        ways, moving, mine = [], [], {}
        for by, parts in groups.items():
            if by is None:
                continue
            for ln, a, b in parts:
                mine.setdefault(id(ln), []).append((a, b))
            way = pymupdf.Point((by, 0) if x else (0, by))
            if back:        # along the slope of the table
                q = pagetext.area(*parts[len(parts) // 2])
                p = pymupdf.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2)
                way = _spot(_spot(p, move) + way, back) - p
            ways.append(way)
            moving.append([pagetext.cut(*p) for p in parts])
        still = [ln if id(ln) not in mine else pagetext.cut(ln, *w) for ln in lines
                 for w in ([(0, 0)] if id(ln) not in mine else
                           [w for w in pagetext.words(ln) if not any(a <= w[0] < b for a, b in mine[id(ln)])])]
        taken = list(zip(ways, content.lift_all(self.pdf[n], self._erase_text, still, moving))) if moving else []
        page = self.pdf[n]
        if scan and tight:
            self._lift(page, [q for c, _, _ in tight for q in inside(c) if q.hidden])
        gone = [pagetext.cut(*p) for parts in groups.values() for p in parts]
        if gone:
            self._erase_text(page, gone)
        if scan:
            self._repaint(page, plan, scan, inside)
        else:
            content.apply(page, regrid.Redraw(plan))
        for way, drawing in taken:
            content.put(page, drawing, way)
        self._follow(n, plan)
        self._restacked += 1
        for c, text, style in tight:
            i = table.cells.index(c)
            to = plan.places[i]
            spot = _spot(pymupdf.Point((to[0] + to[1]) / 2, (c.rect.y0 + c.rect.y1) / 2), back)
            for t in self.tables(n):
                if t.cell_at(spot):
                    self.set_cell(n, t, t.cell_at(spot), text, style)
                    break

    @staticmethod
    def _whole(page, table, x: bool) -> list:
        """The borders inside a table that go all the way across it."""
        rules = tables.page_rules(page)[1 if x else 0]
        lo, hi = (table.ys[0], table.ys[-1]) if x else (table.xs[0], table.xs[-1])
        return [i for i, v in enumerate(table.xs if x else table.ys)
                if any(abs(at - v) < 1.5 and a <= lo + 3 and b >= hi - 3 for at, a, b in rules)]

    def _repaint(self, page, plan, k: float, inside):
        """A table in a picture: its pixels are put together anew, cell by cell."""
        move = plan.table.move
        now = bare = under = self._view(page, k, move)
        if plan.along.new:
            like = [c for c, s in zip(plan.table.cells, plan.spans) if s[0] <= plan.along.src < s[1]]
            self._lift(page, [q for c in like for q in inside(c) if q.hidden])
            under = self._view(page, k, move)
            bare = under.copy()
            for c in like:
                _wipe(bare, c.rect, k)
                m = max(2, round(2.6 * k))
                part = np.s_[round(c.rect.y0 * k) + m:round(c.rect.y1 * k) - m, max(0, round(c.rect.x0 * k)) + m:round(c.rect.x1 * k) - m]
                regrid.refill(now[part], bare[part], round(k))
        x, y, pixels, fresh = regrid.compose(now, bare, plan, k)
        if under is not now:        # the row that is copied has to get its words back
            part = np.s_[y:y + pixels.shape[0], x:x + pixels.shape[1]]
            fresh = fresh | (under[part] != now[part]).any(axis=2)
        if move:        # only what is new is turned back: the rest is still the original picture
            from .scan import turned
            size = page.rect
            r = pymupdf.Rect(x / k, y / k, (x + pixels.shape[1]) / k, (y + pixels.shape[0]) / k)
            r = (_turn(r, move.inverted()[0], True) + (-1, -1, 1, 1)) & size
            r = pymupdf.Rect(*(round(v * k) / k for v in r))
            wide, high = round(r.width * k), round(r.height * k)
            way = QTransform.fromTranslate(x - 4, y - 4) * _scaled(move.inverted()[0], k) * QTransform.fromTranslate(-r.x0 * k, -r.y0 * k)
            # the pixels go on a little past the edge of what shows: no seam
            a = turned(np.pad(pixels, ((4, 4), (4, 4), (0, 0)), mode="edge"), way, wide, high)
            show = np.pad(np.where(fresh, 255, 0).astype(np.uint8), 4)
            show = turned(np.dstack([show] * 4), way, wide, high)[..., 3]
            page.insert_image(r, stream=_packed(a), keep_proportion=False,
                              mask=pymupdf.Pixmap(pymupdf.csGRAY, wide, high, np.ascontiguousarray(show).tobytes(), False).tobytes("png"))
            return
        r = pymupdf.Rect(x / k, y / k, (x + pixels.shape[1]) / k, (y + pixels.shape[0]) / k)
        content.apply(page, content.Without(r))
        page.insert_image(r, stream=_packed(pixels), keep_proportion=False)

    def _follow(self, n: int, plan):
        """Comments, form fields and links go with what they are on."""
        def by(r):
            mid = _spot(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2), plan.table.move)
            return plan.move(*(mid if plan.x else (mid.y, mid.x)))

        def moved(r, d):
            return r + ((d, 0, d, 0) if plan.x else (0, d, 0, d))
        page = self.pdf[n]
        for xref, r in [(a.xref, pymupdf.Rect(a.rect)) for a in page.annots() or () if a.type[0] != pymupdf.PDF_ANNOT_POPUP]:
            d = by(r)
            if d is None:
                self.delete_annot(n, xref)
            elif abs(d) > 0.005:
                with contextlib.suppress(Exception):        # a kind that cannot be moved
                    self.move_annot(n, xref, moved(r, d))
        page = self.pdf[n]
        for w in list(page.widgets() or ()):
            d = by(w.rect)
            if d is None:
                page.delete_widget(w)
            elif abs(d) > 0.005:
                w.rect = moved(w.rect, d)
                w.update()
        for link in page.get_links():
            d = by(link["from"])
            if d is None:
                page.delete_link(link)
            elif abs(d) > 0.005:
                link["from"] = moved(link["from"], d)
                page.update_link(link)

    def add_table(self, n: int, rect, rows: int, cols: int, color=(0.25, 0.25, 0.28), width=0.75):
        """Draw an empty table."""
        with self.edit("table"):
            page = self._page(n)
            r = pymupdf.Rect(rect)
            sh = page.new_shape()
            for i in range(rows + 1):
                y = r.y0 + r.height * i / rows
                sh.draw_line((r.x0, y), (r.x1, y))
            for i in range(cols + 1):
                x = r.x0 + r.width * i / cols
                sh.draw_line((x, r.y0), (x, r.y1))
            sh.finish(color=color, width=width, lineCap=2)
            sh.commit()

    def table_text(self, lines: list, table, spots=None) -> list:
        """Rows of cell texts, the first column on the side where the text starts."""
        inside, rtl = self.lines_in(lines, table.rect), self._arabic(lines, table)
        grid = [[""] * (len(table.xs) - 1) for _ in range(len(table.ys) - 1)]
        for c in table.cells:
            if spots is None or c in spots:
                grid[c.row][c.col + c.cols - 1 if rtl else c.col] = " ".join(x.text for x in pagetext.reading_order(self.lines_in(inside, c.rect)))
        if spots is not None:
            r0, r1 = min(c.row for c in spots), max(c.row + c.rows for c in spots)
            c0, c1 = min(c.col for c in spots), max(c.col + c.cols for c in spots)
            grid = [row[c0:c1] for row in grid[r0:r1]]
        return [row[::-1] for row in grid] if rtl else grid
