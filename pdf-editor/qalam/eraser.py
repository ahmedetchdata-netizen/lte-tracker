"""The eraser on the page: how large it is, what it is about to take, and the way down to single pixels."""
from __future__ import annotations

import copy
import math

import numpy as np
import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QLabel, QSlider

from . import rub, ui
from .document import Restricted
from .ui import C, FloatingBar, L

MAX_ZOOM = 1024.0
SIZES = [1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 65, 80, 100, 130, 160, 200]
PARTS = [0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.75]       # of a pixel, for the free eraser
CLEAR = 3.0         # screen pixels: from this size on a pixel of the page is shown by itself
NET = 7.0           # and from this one there are lines between them
CLOSE = 18.0        # how large they become with the button
INSIDE = 60.0       # and when the eraser goes inside them
DOT = 0.3


class Wiped:
    """The paper a stroke leaves behind, worked out while it is drawn: what shows is what will be there, and not a colour laid over it.

    a: the page as it is now, a pixel for each cell of `window` in a grid. bare: these are the words' page without its words, which
    stays as it is (True), or does unless something is still to be seen there (None)."""

    def __init__(self, page, grid: rub.Grid, window: tuple, a: np.ndarray, bare: bool | None = False):
        self.grid, self.window, self.a, self.bare, self.done = grid, window, a, bare, 0
        self.hole, self.out = np.zeros(a.shape[:2], bool), np.zeros((*a.shape[:2], 4), np.uint8)
        found = [c for c in rub._colours(a[::4, ::4].reshape(-1, 3)) if not rub._dark(c)]
        self.usual, self.lie = found[0] if found else rub.usual_paper(page), rub.Lie(page)
        end = grid.cells(page.rect)
        self.edges = window[0] <= end[0], window[1] <= end[1], window[2] >= end[2], window[3] >= end[3]

    def add(self, new: np.ndarray):
        """More cells that the stroke covers."""
        new = new & ~self.hole
        self.hole |= new
        (h, w), side, m = new.shape, 128, min(40, math.ceil(rub.NEAR / self.grid.sx))
        ys, xs = np.nonzero(new.any(1))[0], np.nonzero(new.any(0))[0]
        if not len(ys):
            return
        self.out[new, :3], self.out[new, 3] = self.a[new], 255
        if self.bare:
            return
        for y in range(int(ys[0]), int(ys[-1]) + 1, side):
            for x in range(int(xs[0]), int(xs[-1]) + 1, side):
                part = new[y:y + side, x:x + side]
                if not part.any():
                    continue
                r, c = np.nonzero(part.any(1))[0], np.nonzero(part.any(0))[0]
                y0, y1, x0, x1 = max(0, y + r[0] - m), min(h, y + r[-1] + 1 + m), max(0, x + c[0] - m), min(w, x + c[-1] + 1 + m)
                edges = tuple(e and at for e, at in zip(self.edges, (x0 == 0, y0 == 0, x1 == w, y1 == h)))
                mine = new[y0:y1, x0:x1].copy()         # those of this part
                mine[:max(0, y - y0)] = mine[y + side - y0:] = False
                mine[:, :max(0, x - x0)] = mine[:, x + side - x0:] = False
                a = self.a[y0:y1, x0:x1]
                left, top = self.window[:2]
                far = self.lie.at(self.grid, (left + x0, top + y0, left + x1, top + y1))
                ground, fill, grain = rub.paper(a, self.hole[y0:y1, x0:x1], self.grid.sx, self.usual, edges, far)
                if self.bare is None and (np.abs(a.astype(np.int16) - ground).max(-1) > max(28.0, 5 * grain))[mine].mean() <= 0.002:
                    continue
                self.out[y0:y1, x0:x1, :3][mine] = fill[mine]


class Erasing:
    """Part of Canvas."""
    strip = None            # the bar with the size
    rub_free = False        # goes anywhere, also through a part of a pixel; otherwise it takes whole ones
    aiming = False          # the next click goes down to the pixels
    came_from = None        # (zoom, size) before that
    gliding = False         # the space bar is held: drag to move the page

    # ------------------------------------------------------------ pixels

    def pictures(self, n) -> list:
        return self._get(n, "pictures", lambda: rub.placed(self.doc.pdf[n]))

    def pixels_at(self, n, pt) -> rub.Grid:
        return rub.grid_at(self.pictures(n), pt)

    def _main_grid(self, n, clip) -> rub.Grid | None:
        """The pixels of the picture that takes most of a part of the page."""
        best = max((im for im in self.pictures(n) if not im["own"]), key=lambda im: abs(im["rect"] & clip), default=None)
        return rub.grid_of(best) if best and abs(best["rect"] & clip) > 0 else None

    def _exact(self, n, scale, clip):
        """(grid, k) when every pixel of a picture is to be seen by itself: k x k pixels of the screen for each."""
        grid = self._main_grid(n, clip) if scale > 1 else None
        if not grid or min(grid.sx, grid.sy) * scale < CLEAR:
            return None
        return grid, 1 << max(2, round(math.log2(max(grid.sx, grid.sy) * scale)))

    # ------------------------------------------------------------ the bar

    def _eraser_bar(self, on: bool):
        if not on:
            self.aiming = self.gliding = False
            if self.strip:
                self.came_from = None
                self._pixel_state()
                self.strip.hide()
            return
        if self.strip is None:
            s = ui.settings()
            self.rub_free = s.value("rub_free", "0") == "1"
            self.rub_size = float(s.value("rub_size", 8))
            self.rub_round = s.value("rub_round", "0") == "1"
            bar = self.strip = FloatingBar(self.viewport())
            self.b_squares = bar.add("grid-2x2", L("بيمسح بيكسلز كاملة، مربع مربع  (F للتبديل)", "Whole pixels, square by square  (F to switch)"),
                                     lambda: self.set_free(False), L("مربعات", "Squares"), checkable=True, size=16)
            self.b_free = bar.add("spline", L("بيمسح أي حتة، حتى نقطة جوه البيكسل  (F للتبديل)", "Anywhere, even a dot inside a pixel  (F to switch)"),
                                  lambda: self.set_free(True), L("حر", "Free"), checkable=True, size=16)
            bar.sep()
            size = bar.add_widget(QLabel(L("الحجم", "Size")))
            size.setContentsMargins(8, 0, 8, 0)
            bar.add("minus", L("أصغر  [", "Smaller  ["), lambda: self.resize_eraser(-1), size=16)
            slide = self.size_slider = QSlider(Qt.Orientation.Horizontal)
            slide.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            slide.setFixedWidth(130)
            slide.setAccessibleName(L("حجم الممحاة", "Eraser size"))
            slide.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            slide.valueChanged.connect(lambda i: self.set_eraser(self.sizes[i]))
            bar.add_widget(slide)
            bar.add("plus", L("أكبر  ]", "Larger  ]"), lambda: self.resize_eraser(1), size=16)
            self.size_label = QLabel()
            self.size_label.setMinimumWidth(76)
            self.size_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            bar.add_widget(self.size_label)
            bar.sep()
            self.b_round = bar.add("circle", L("ممحاة مدورة", "Round eraser"), None, checkable=True, size=16)
            self.b_round.setChecked(self.rub_round)
            self.b_round.toggled.connect(self._set_round)
            bar.sep()
            self.b_words = bar.add("type", L("بيمسح الكلام بس، والورقة والجداول اللي تحته بتفضل زي ما هي", "Takes letters only: the paper and the lines under them stay"),
                                   None, L("الكلام بس", "Letters only"), checkable=True, size=16)
            self.b_pixels = bar.add("zoom-in", L("ادخل على البيكسلز: دوس هنا وبعدين دوس على المكان", "Down to the pixels: click here, then click the place"),
                                    self.to_pixels, L("البيكسلز", "Pixels"), size=16)
            bar.add("check", L("خلصت (Esc)", "Done (Esc)"), lambda: self.set_tool("smart"), color=C("accent"))
        self._show_mode()
        self._place_strip()

    @property
    def sizes(self) -> list:
        return PARTS + SIZES if self.rub_free else SIZES

    def set_free(self, on: bool):
        """Whole pixels, or any part of the page. The size stays, but one pixel becomes a dot inside it."""
        if on != self.rub_free and not self.drag:
            self.rub_free = on
            ui.settings().setValue("rub_free", "1" if on else "0")
            if on and self.rub_size <= 1:
                self.rub_size = DOT
        self._show_mode()

    def _show_mode(self):
        self.b_squares.setChecked(not self.rub_free)
        self.b_free.setChecked(self.rub_free)
        self.b_round.setEnabled(not self.rub_free)      # a free one is always round
        self.size_slider.blockSignals(True)
        self.size_slider.setRange(0, len(self.sizes) - 1)
        self.size_slider.blockSignals(False)
        self.set_eraser(self.rub_size)

    def _place_strip(self):
        if self.strip and self.tool == "eraser":
            self.b_words.setVisible(self.is_apart(self.current))
            self.strip.adjustSize()
            self.strip.move(max(6, (self.viewport().width() - self.strip.width()) // 2), 10)
            self.strip.show()
            self.strip.raise_()

    def set_eraser(self, size: float):
        size = max(self.sizes[0], min(self.sizes[-1], size))
        self.rub_size = size if self.rub_free and size % 1 else max(1, int(size))
        ui.settings().setValue("rub_size", self.rub_size)
        at = min(range(len(self.sizes)), key=lambda i: abs(self.sizes[i] - self.rub_size))
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(at)
        self.size_slider.blockSignals(False)
        self.size_label.setText(L("بيكسل واحد", "1 pixel") if self.rub_size == 1 else L(f"{self.rub_size:g} بيكسل", f"{self.rub_size:g} pixel" + "s" * (self.rub_size > 1)))
        self.viewport().update()

    def resize_eraser(self, way: int):
        larger = [s for s in self.sizes if s > self.rub_size]
        smaller = [s for s in self.sizes if s < self.rub_size]
        self.set_eraser((larger or self.sizes[-1:])[0] if way > 0 else (smaller or self.sizes[:1])[-1])

    def _set_round(self, on):
        self.rub_round = on
        ui.settings().setValue("rub_round", "1" if on else "0")
        self.viewport().update()

    def to_pixels(self):
        """Down to the pixels of the place that is clicked next, or back up again."""
        if self.came_from:
            (z, size), self.came_from = self.came_from, None
            self.set_eraser(size)
            self.set_zoom(z)
        else:
            self.aiming = not self.aiming
            if self.aiming:
                self.message.emit(L("دوس على المكان اللي عايز تدخل على البيكسلز بتاعته", "Click the place whose pixels you want to see"))
        self._pixel_state()

    def _pixel_state(self):
        up = bool(self.came_from)
        self.b_pixels.setIcon(ui.icon("zoom-out" if up else "zoom-in", C("accent") if self.aiming else None))
        self.b_pixels.setText(L("ارجع", "Back") if up else L("البيكسلز", "Pixels"))
        self.b_pixels.setToolTip(L("ارجع للحجم اللي كنت عليه", "Back to where you were") if up else
                                 L("ادخل على البيكسلز: دوس هنا وبعدين دوس على المكان", "Down to the pixels: click here, then click the place"))
        self._eraser_cursor()
        self._place_strip()

    def go_down(self, n, pt, pos):
        """Make the pixels at a point large enough to choose one."""
        g = self.pixels_at(n, pt)
        self.came_from = self.zoom, self.rub_size
        self.aiming = False
        self.set_eraser(DOT if self.rub_free else 1)
        self.set_zoom(max(self.zoom, (INSIDE if self.rub_free else CLOSE) / g.sx), pos)
        self._pixel_state()

    def _eraser_cursor(self):
        if self.tool == "eraser":
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self.gliding else Qt.CursorShape.PointingHandCursor if self.aiming
                                      else Qt.CursorShape.CrossCursor)

    def _eraser_key(self, e) -> bool:
        """The keys next to P, whatever they write in Arabic, and + and -; the space bar takes hold of the page."""
        if e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return False
        if e.key() == Qt.Key.Key_Space:
            if not e.isAutoRepeat() and not self.drag:
                self.gliding = True
                self._eraser_cursor()
                self.viewport().update()
            return True
        if e.text() in ("[", "-", "ج", "{"):
            self.resize_eraser(-1)
        elif e.text() in ("]", "+", "=", "د", "}"):
            self.resize_eraser(1)
        elif e.text() in ("f", "F", "ب"):
            self.set_free(not self.rub_free)
        else:
            return False
        return True

    # ------------------------------------------------------------ a stroke

    def _point(self, n, pos) -> pymupdf.Point:
        """A place on the screen in the coordinates of a page, also beyond its edge."""
        r = self.page_rect(n)
        return pymupdf.Point((pos.x() - r.x()) / self.zoom, (pos.y() - r.y()) / self.zoom)

    def _start_rub(self, n, pt, pos, straight=False):
        if self.aiming:
            self.go_down(n, pt, pos)
            return
        if self.doc.readonly:
            self.failed.emit(Restricted())
            return
        stroke = self._stroke(self.pixels_at(n, pt))
        last = getattr(self, "_rubbed_to", None)
        if straight and last and last[0] == n:      # Shift: a straight line from where the last stroke ended
            stroke.add(last[1])
        stroke.add(pt)
        self.drag = {"kind": "rub", "page": n, "stroke": stroke, "from": pt}

    def _stroke(self, grid):
        return rub.Free(grid, self.rub_size) if self.rub_free else rub.Stroke(grid, self.rub_size, self.rub_round)

    def _more_rub(self, d, pos, level=False):
        pt = self._point(d["page"], pos)
        if level:       # Shift while drawing: along or across
            a = d["from"]
            pt = pymupdf.Point(pt.x, a.y) if abs(pt.x - a.x) > abs(pt.y - a.y) else pymupdf.Point(a.x, pt.y)
        d["stroke"].add(pt)

    def _finish_rub(self, d):
        n, stroke = d["page"], d["stroke"]
        self._rubbed_to = n, self._last_point(stroke)
        letters = self._letters_only(n)
        got = self.run(self.doc.rub, n, stroke, letters)
        if not got:
            return
        if letters and not (got.ink & got.gone).any():
            self.message.emit(L("مفيش حروف هنا. علشان تمسح أي حاجة تانية، اقفل «الكلام بس» من فوق",
                                "No letters here. To rub out anything else, turn off “Letters only” above"))
        self._forget_live(n, got)
        if n in self.visible():
            self._render(n)         # at once: what was wiped must not flash up again
        self.viewport().update()

    @staticmethod
    def _last_point(stroke):
        u, v = stroke.points[-1]
        g = stroke.grid
        return pymupdf.Point(g.x + u * g.sx, g.y + v * g.sy)

    def _letters_only(self, n) -> bool:
        return self.is_apart(n) and self.b_words.isChecked()

    # ------------------------------------------------------------ what shows of it

    def _cell_view(self, n, g, i0, j0, i1, j1) -> QRectF:
        return self.to_view(n, g.rect(i0, j0, i1, j1))

    def _window(self, n, g) -> tuple:
        """The pixels that are on the screen now."""
        r = self.page_rect(n).intersected(QRectF(self.viewport().rect()))
        o = self.page_rect(n)
        return g.cells(((r.x() - o.x()) / self.zoom, (r.y() - o.y()) / self.zoom, (r.right() - o.x()) / self.zoom, (r.bottom() - o.y()) / self.zoom))

    def _draw_net(self, p, n):
        """Lines between the pixels."""
        r = self.page_rect(n)
        mid = r.intersected(QRectF(self.viewport().rect())).center() if self._mouse.x() < 0 or not r.contains(self._mouse) else self._mouse
        g = self.pixels_at(n, self._point(n, mid))
        if min(g.sx, g.sy) * self.zoom < NET:
            return
        i0, j0, i1, j1 = self._window(n, g)
        path = QPainterPath()
        box = self._cell_view(n, g, i0, j0, i1, j1)
        for i in range(i0, i1 + 1):
            x = r.x() + (g.x + i * g.sx) * self.zoom
            path.moveTo(x, box.top())
            path.lineTo(x, box.bottom())
        for j in range(j0, j1 + 1):
            y = r.y() + (g.y + j * g.sy) * self.zoom
            path.moveTo(box.left(), y)
            path.lineTo(box.right(), y)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(120, 130, 150, 70), 0))
        p.drawPath(path)

    def _wiped(self, d, exact: bool) -> Wiped:
        """The paper under the stroke that is being drawn, as far as it goes now."""
        n, s = d["page"], d["stroke"]
        page, r, near = self.doc.pdf[n], self.page_rect(n), rub.NEAR
        v = r.intersected(QRectF(self.viewport().rect())).translated(-r.topLeft())
        v = pymupdf.Rect(v.left(), v.top(), v.right(), v.bottom()) / self.zoom
        if d.get("view") != v:
            d["view"], d["wiped"] = v, None
        got = d["wiped"]
        if not got:
            area, it, apart = (v + (-near, -near, near, near)) & page.rect, self.pix.get(n), self.is_apart(n)
            step = max(1 / 3, 1 / (self.zoom * self.dpr))
            if exact or apart or not it:
                g = s.grid if exact else rub.Grid(0.0, 0.0, step, step)
                w, look = g.cells(area), rub.without_words(page) if apart else None
                a = rub.seen(look[0] if look else page, g, w)
                if look:
                    look.close()
            else:       # what is on the screen already
                c, img = it["clip"], it["pix"]
                kx, ky = img.width() / c.width, img.height() / c.height
                box = QRectF((area.x0 - c.x0) * kx, (area.y0 - c.y0) * ky, area.width * kx, area.height * ky).toAlignedRect().intersected(img.rect())
                part = img.copy(box).toImage().convertToFormat(QImage.Format.Format_RGB888)
                x, y, wide, high = c.x0 + box.x() / kx, c.y0 + box.y() / ky, box.width() / kx, box.height() / ky
                part = part.scaled(max(1, round(wide / step)), max(1, round(high / step)), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                a = np.frombuffer(part.constBits(), np.uint8).reshape(part.height(), part.bytesPerLine())[:, :part.width() * 3].reshape(part.height(), part.width(), 3)
                a = 255 - a if it["night"] else a.copy()
                g, w = rub.Grid(x, y, wide / part.width(), high / part.height()), (0, 0, part.width(), part.height())
            got = d["wiped"] = Wiped(page, g, w, a, self._letters_only(n) or None if apart else False)
            got.lie = s.lie = s.lie or got.lie
        if got.done < len(s.points):
            if exact:
                part = copy.copy(s)
                part.points = s.points[max(0, got.done - 1):]
                got.add(part.mask(got.window))
            else:       # the shape is drawn: with less than three pixels of the screen for one of the page it need not be counted out
                x, y, _, _ = got.window
                g, on = got.grid, QImage(got.hole.shape[1], got.hole.shape[0], QImage.Format.Format_Grayscale8)
                on.fill(0)
                p = QPainter(on)
                k = s.grid.sx / g.sx, s.grid.sy / g.sy
                self._sweep(p, QColor("white"), s, got.done, (s.grid.x - g.x) / g.sx - x, (s.grid.y - g.y) / g.sy - y, *k, 1.5)
                p.end()
                got.add(np.frombuffer(on.constBits(), np.uint8).reshape(on.height(), on.bytesPerLine())[:, :on.width()] > 0)
            got.done = len(s.points)
        return got

    @staticmethod
    def _sweep(p, brush, s, since, x, y, kx, ky, more=0.0):
        """Paint the way of the eraser from a point on. x, y, kx, ky: where the pixels of the page are for the painter, more: at its edges."""
        for i in range(since, len(s.points)):
            ends = [s.points[max(0, i - 1)], s.points[i]]
            if not s.free:
                ends = [s.corner(*q) for q in ends]
            if s.free or not s.tip.all():
                mid = 0 if s.free else s.size / 2
                a, b = (QPointF(x + (u + mid) * kx, y + (v + mid) * ky) for u, v in ends)
                p.setPen(QPen(QBrush(brush), max(0.5, s.size * min(kx, ky)) + 2 * more, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(a, b + QPointF(0.01, 0))
                continue
            (l0, t0), (l1, t1) = sorted(ends)       # a square that is moved: all it goes over
            boxes = [(x + u * kx - more, y + v * ky - more, x + (u + s.size) * kx + more, y + (v + s.size) * ky + more) for u, v in ((l0, t0), (l1, t1))]
            a, b = boxes
            shape = ((a[0], a[1]), (a[2], a[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3]), (a[0], a[3])) if t1 >= t0 else \
                ((a[0], a[1]), (b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (a[2], a[3]), (a[0], a[3]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(brush))
            p.drawPolygon([QPointF(*q) for q in shape])

    def _draw_rub(self, p, d):
        """A stroke that is not finished yet."""
        n, s = d["page"], d["stroke"]
        g = s.grid
        exact = min(g.sx, g.sy) * self.zoom * self.dpr >= CLEAR        # its pixels are seen one by one
        got = self._wiped(d, exact)
        a = got.out
        if self.night:
            a = np.dstack([255 - a[..., :3], a[..., 3]])
        a = np.ascontiguousarray(a)
        img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 4, QImage.Format.Format_RGBA8888)
        at = self._cell_view(n, got.grid, *got.window)
        p.save()
        p.setRenderHint(p.RenderHint.SmoothPixmapTransform, not exact)
        if exact and not s.free:
            p.drawImage(at, img, QRectF(img.rect()))
        else:
            brush = QBrush(img)
            brush.setTransform(QTransform(at.width() / a.shape[1], 0, 0, at.height() / a.shape[0], at.x(), at.y()))
            p.setRenderHint(p.RenderHint.Antialiasing, s.free or not s.tip.all())
            r = self.page_rect(n)
            self._sweep(p, brush, s, 0, r.x() + g.x * self.zoom, r.y() + g.y * self.zoom, g.sx * self.zoom, g.sy * self.zoom)
        p.restore()

    def _draw_tip(self, p):
        """The outline of what a click would take."""
        if self._mouse.x() < 0 or self.aiming or self.gliding or self.drag and self.drag["kind"] != "rub":
            return
        d = self.drag
        hit = (d["page"], self._point(d["page"], self._mouse)) if d else self.at(self._mouse)
        if not hit:
            return
        n, pt = hit
        g = d["stroke"].grid if d else self.pixels_at(n, pt)
        s = d["stroke"] if d else self._stroke(g)
        i, j = s.corner(*g.cell(pt))
        k, cell = s.size, min(g.sx, g.sy) * self.zoom
        path = QPainterPath()
        if s.free:
            path.addEllipse(self.to_view(n, (pt.x, pt.y, pt.x, pt.y)).topLeft(), max(1.0, s.reach * self.zoom), max(1.0, s.reach * self.zoom))
        elif cell >= 2 and not s.tip.all():       # along the edges of its pixels
            for y in range(k):
                xs = np.nonzero(s.tip[y])[0]
                path.addRect(int(xs[0]), y, len(xs), 1)
            o = self._cell_view(n, g, i, j, i + 1, j + 1)
            path = QTransform(o.width(), 0, 0, o.height(), o.x(), o.y()).map(path.simplified())
        elif not s.tip.all():
            path.addEllipse(self._cell_view(n, g, i, j, i + k, j + k))
        else:
            path.addRect(self._cell_view(n, g, i, j, i + k, j + k))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 230), 3))
        p.drawPath(path)
        p.setPen(QPen(QColor(ui.LIGHT["accent"]), 1.4))
        p.drawPath(path)

    # ------------------------------------------------------------ recognised words that are gone

    def _forget_live(self, n, got):
        """A word that was read from the picture and then rubbed out is not offered any more, until that is undone. got: None for all."""
        result = self.live.get(self.key(n))
        if not result:
            return
        w, h = self.doc.size(n)
        kx, ky = w / result.width, h / result.height
        gone = {id(x) for ln in result.lines for x in ln.words
                if got is None or got.took(pymupdf.Rect(x.x * kx, x.y * ky, (x.x + x.w) * kx, (x.y + x.h) * ky), 0.08)}
        if gone:
            self.lost.append((self.doc.history()[1], self.key(n), gone))
            self.cache = {k: v for k, v in self.cache.items() if k[1] not in ("lines", "paras")}

    def result(self, n):
        """What was recognised on a page, without the words that were rubbed out."""
        got = self.live.get(self.key(n))
        gone = set().union(*(ids for _, key, ids in self.lost if key == self.key(n))) if got else ()
        if not gone:
            return got
        from dataclasses import replace
        lines = [replace(ln, words=[x for x in ln.words if id(x) not in gone]) for ln in got.lines]
        return replace(got, lines=[ln for ln in lines if ln.words])
