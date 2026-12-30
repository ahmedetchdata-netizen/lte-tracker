"""The eraser on the page: how large it is, what it is about to take, and the way down to single pixels."""
from __future__ import annotations

import math

import numpy as np
import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath, QPen, QTransform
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
            self.b_words.setChecked(True)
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
        self.drag = {"kind": "rub", "page": n, "stroke": stroke, "colours": [self._paper_here(pos)] * len(stroke.points), "from": pt}

    def _stroke(self, grid):
        return rub.Free(grid, self.rub_size) if self.rub_free else rub.Stroke(grid, self.rub_size, self.rub_round)

    def _more_rub(self, d, pos, level=False):
        pt = self._point(d["page"], pos)
        if level:       # Shift while drawing: along or across
            a = d["from"]
            pt = pymupdf.Point(pt.x, a.y) if abs(pt.x - a.x) > abs(pt.y - a.y) else pymupdf.Point(a.x, pt.y)
        d["stroke"].add(pt)
        d["colours"].append(self._paper_here(pos))

    def _finish_rub(self, d):
        n, stroke = d["page"], d["stroke"]
        self._rubbed_to = n, self._last_point(stroke)
        got = self.run(self.doc.rub, n, stroke, self.is_apart(n) and self.b_words.isChecked())
        if not got:
            return
        self._forget_live(n, got)
        if n in self.visible():
            self._render(n)         # at once: what was wiped must not flash up again
        self.viewport().update()

    @staticmethod
    def _last_point(stroke):
        u, v = stroke.points[-1]
        g = stroke.grid
        return pymupdf.Point(g.x + u * g.sx, g.y + v * g.sy)

    def _paper_here(self, pos) -> QColor:
        """What the paper around a place on the screen looks like: a stroke shows this until it is done."""
        it = self.pix.get(self.current)
        for n in self.visible():
            if self.page_rect(n).contains(QPointF(pos)):
                it = self.pix.get(n)
                break
        else:
            return QColor("white")
        if not it:
            return QColor("white")
        r = self.page_rect(n)
        c, kx, ky = it["clip"], it["pix"].width() / max(1e-9, it["clip"].width), it["pix"].height() / max(1e-9, it["clip"].height)
        x, y = ((pos.x() - r.x()) / self.zoom - c.x0) * kx, ((pos.y() - r.y()) / self.zoom - c.y0) * ky
        half = max(24, int(rub.NEAR * kx))
        img = it["pix"].copy(int(x - half), int(y - half), 2 * half, 2 * half).toImage()
        if half > 60:
            img = img.scaled(120, 120, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        img = img.convertToFormat(QImage.Format.Format_RGB888)
        if img.isNull():
            return QColor("white")
        a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3].reshape(-1, 3)
        found = rub._colours(a)
        light = [f for f in found if not rub._dark(f)] if not self.night else found
        return QColor(*(int(v) for v in (light or found or [(255, 255, 255)])[0]))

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

    def _draw_rub(self, p, d):
        """A stroke that is not finished yet."""
        n, s = d["page"], d["stroke"]
        g = s.grid
        cell = min(g.sx, g.sy) * self.zoom
        if cell * self.dpr >= CLEAR and not s.free:        # exactly the pixels it has
            w = self._window(n, g)
            if d.get("window") != w:
                d["window"], d["shown"], d["done"] = w, np.zeros((max(1, w[3] - w[1]), max(1, w[2] - w[0]), 4), np.uint8), 0
            for i in range(d["done"], len(s.points)):
                part = rub.Stroke(g, s.size)
                part.tip, part.points = s.tip, s.points[max(0, i - 1):i + 1]
                c = d["colours"][i]
                d["shown"][part.mask(w)] = c.red(), c.green(), c.blue(), 255
            d["done"] = len(s.points)
            a = d["shown"]
            img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 4, QImage.Format.Format_RGBA8888)
            p.setRenderHint(p.RenderHint.SmoothPixmapTransform, False)
            p.drawImage(self._cell_view(n, g, *w), img, QRectF(img.rect()))
            p.setRenderHint(p.RenderHint.SmoothPixmapTransform, True)
            return
        r = self.page_rect(n)
        at = [QPointF(r.x() + (g.x + u * g.sx) * self.zoom, r.y() + (g.y + v * g.sy) * self.zoom) for u, v in s.points]
        round_ = s.free or self.rub_round
        for i, q in enumerate(at):
            p.setPen(QPen(d["colours"][i], max(0.5 if s.free else 1.0, s.size * cell), Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap if round_ else Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.RoundJoin if round_ else Qt.PenJoinStyle.BevelJoin))
            p.drawLine(at[i - 1] if i else q, q + QPointF(0.01, 0))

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
