"""Changes inside tables: the text of a cell, and whole rows."""
from __future__ import annotations

import contextlib
from dataclasses import replace

import numpy as np
import pymupdf

from . import pagetext, tables
from .finish import pen
from .textengine import TextStyle, layout, restyle

EDGE = 0.6      # half of a border: a cut just below it leaves the border to the row above


class NoRoom(Exception):
    """The page has no empty space left for a taller table."""


class Crooked(Exception):
    """Rows of a table that leans in its picture cannot be cut apart level."""


class CellEdits:
    """Part of Document."""

    _restacked = 0      # counts row operations, which move the pictures of a page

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
            g, k = self._gray(page, 110)
            found, move = grids(g, 110)
            put_back(found, move, k)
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
        for t in self.tables(n):
            c = t.cell_at(pymupdf.Point((r.x0 + r.x1) / 2, ln.baseline - 0.3 * ln.size))
            if c:
                return t, c
        return None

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
                        self._stretch(n, r.y1, need - r.height)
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

    # -- rows

    def add_row(self, n: int, table, row: int, below=True):
        """An empty row that looks like `row`, next to it."""
        self._level(table)
        edge = self._edge(n)
        y0, y1 = table.ys[row] + edge, table.ys[row + 1] + edge
        at, h = (y1 if below else y0), y1 - y0
        end = self._space_below(n, max(at, table.ys[-1] + edge), h)
        with self.edit("row"):
            high = self.pdf[n].rect.height
            self._restack(n, [(0, at, 0, at, True), (y0, y1, at, at + h, False), (at, end, at + h, end + h, True),
                              (end + h, high, end + h, high, True)])

    def delete_row(self, n: int, table, row: int):
        """The rows below come up; what is below the table stays where it is."""
        self._level(table)
        edge = self._edge(n)
        y0, y1, end = table.ys[row] + edge, table.ys[row + 1] + edge, table.ys[-1] + edge
        with self.edit("row"):
            high = self.pdf[n].rect.height
            back = self.background(self.pdf[n], pymupdf.Rect(table.rect.x0, end, table.rect.x1, end + 6))
            self._restack(n, [(0, y0, 0, y0, True), (y1, end, y0, end - (y1 - y0), True), (end, high, end, high, True)])
            if min(back) < 0.99:
                page = self.pdf[n]
                page.draw_rect(pymupdf.Rect(0, end - (y1 - y0), page.rect.width, end), color=None, fill=back, overlay=False)

    def _edge(self, n: int) -> float:
        """Borders are softer in a picture, and found to half a point."""
        return 2 * EDGE if self._picture(self.pdf[n]) else EDGE

    @staticmethod
    def _level(table):
        if table.lean > 1.5:
            raise Crooked()

    def _stretch(self, n: int, y: float, by: float):
        """Make the row that ends at y taller."""
        end = self._space_below(n, y + EDGE, by)
        y -= 1.4        # above the border, below the text
        high = self.pdf[n].rect.height
        self._restack(n, [(0, y, 0, y, True), (y - 0.3, y, y, y + by, False), (y, end, y + by, end + by, True),
                          (end + by, high, end + by, high, True)])

    def _space_below(self, n: int, y: float, need: float) -> float:
        """Where the first empty stretch of `need` points under y begins."""
        g, k = self._gray(self.pdf[n], 72)
        if self._picture(self.pdf[n]):
            from .scan import _paper
            g = np.where(g < _paper(g) * 0.8, 0.0, 255.0)
        same = np.concatenate([[False], (np.abs(np.diff(g, axis=0)) < 5).all(axis=1)])
        rows, run = int(np.ceil(need / k)) + 6, 0       # rows that repeat the one above can be left out unseen
        for i in range(int(y / k) + 1, len(same)):
            run = run + 1 if same[i] else 0
            if run >= rows:
                return max(y, (i - run + 3) * k)
        raise NoRoom()

    def _restack(self, n: int, strips: list):
        """Compose the page of strips of itself: [(from y0, y1, to y0, y1, with text)]."""
        page = self._page(n)
        whole = page.rect
        src = pymupdf.open("pdf", self.pdf.tobytes())
        src.select([n])
        strips = [s for s in strips if s[1] - s[0] > 0.05]
        for _ in strips[1:]:
            src.fullcopy_page(0)
        for i, (a, b, _, _, with_text) in enumerate(strips):
            src.xref_set_key(src.page_xref(i), "Annots", "null")
            q = src[i]
            gone = [x for x in pagetext.extract_lines(q) if not with_text or not a <= x.row - 0.3 * x.size <= b]
            if gone:
                if not with_text:       # in a scan the words are part of the picture
                    self._lift(q, [x for x in gone if x.hidden and a <= x.row - 0.3 * x.size <= b])
                self._erase_text(q, gone)
            boxes = [pymupdf.Rect(image["bbox"]) for image in q.get_image_info()]
            for r in boxes:
                c = (r.tl + r.br) / 2
                if (r.y1 < a or r.y0 > b) and sum(c in x for x in boxes) == 1:      # everything at that point goes
                    q.add_redact_annot(pymupdf.Rect(c, c) + (-0.2, -0.2, 0.2, 0.2), fill=False, cross_out=False)
                    q.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                       text=pymupdf.PDF_REDACT_TEXT_NONE)
            for r in (pymupdf.Rect(-9, -9, whole.x1 + 9, a), pymupdf.Rect(-9, b, whole.x1 + 9, whole.y1 + 9)):
                if r.height > 9.5:
                    q.add_redact_annot(r, fill=False, cross_out=False)
            q.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                               text=pymupdf.PDF_REDACT_TEXT_NONE)
        for keep in [a for a in page.annots() or ()] + [w for w in page.widgets() or ()]:
            mid = (keep.rect.y0 + keep.rect.y1) / 2
            for a, b, c, _, with_text in strips:
                if with_text and a <= mid < b and abs(c - a) > 0.05:
                    move = (0, c - a, 0, c - a)
                    if hasattr(keep, "field_type"):
                        keep.rect += move
                        keep.update()
                    else:
                        with contextlib.suppress(Exception):
                            keep.set_rect(keep.rect + move)
        for link in page.get_links():
            mid = (link["from"].y0 + link["from"].y1) / 2
            for a, b, c, _, with_text in strips:
                if with_text and a <= mid < b and abs(c - a) > 0.05:
                    link["from"] = link["from"] + (0, c - a, 0, c - a)
                    page.update_link(link)
                    break
        empty = self.pdf.get_new_xref()
        self.pdf.update_object(empty, "<<>>")
        self.pdf.update_stream(empty, b" ")
        page.set_contents(empty)
        self._restacked += 1
        for i, (a, b, c, d, _) in enumerate(strips):
            lap = 0.05 if abs((b - a) - (d - c)) < 0.01 else 0.0      # hides the hairline between two strips
            clip = pymupdf.Rect(0, max(0, a - lap), whole.x1, min(whole.y1, b + lap))
            page.show_pdf_page(pymupdf.Rect(0, c - (a - clip.y0), whole.x1, d + (clip.y1 - b)), src, i, clip=clip, keep_proportion=False)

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
        inside = self.lines_in(lines, table.rect)
        arabic = sum(x.rtl for x in inside)
        rtl = arabic > 0 and arabic >= sum(not x.rtl and any(c.isalpha() for c in x.text) for x in inside)
        grid = [[""] * (len(table.xs) - 1) for _ in range(len(table.ys) - 1)]
        for c in table.cells:
            if spots is None or c in spots:
                grid[c.row][c.col + c.cols - 1 if rtl else c.col] = " ".join(x.text for x in pagetext.reading_order(self.lines_in(inside, c.rect)))
        if spots is not None:
            r0, r1 = min(c.row for c in spots), max(c.row + c.rows for c in spots)
            c0, c1 = min(c.col for c in spots), max(c.col + c.cols for c in spots)
            grid = [row[c0:c1] for row in grid[r0:r1]]
        return [row[::-1] for row in grid] if rtl else grid
