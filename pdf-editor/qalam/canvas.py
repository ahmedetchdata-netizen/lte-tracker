"""The page area: shows the document and is where all direct editing happens.

There is one everyday pointer and no "edit mode". Click a word to take it, double-click to
rewrite it, drag over several, click a picture to hold it.
"""
from __future__ import annotations

import re
from collections import OrderedDict

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QImage, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QTextBlockFormat, QTextCursor)
from PySide6.QtWidgets import (QAbstractScrollArea, QComboBox, QDoubleSpinBox, QLineEdit,
                               QTextEdit)

from . import pagetext, rub, smart, ui
from .document import Document, Restricted
from .eraser import MAX_ZOOM, Erasing
from .picking import Picking
from .textengine import TextStyle, fonts, restyle
from .ui import C, FloatingBar, L

GAP = 18
PENS = {"yellow": (1, 0.87, 0.2), "green": (0.55, 0.9, 0.45), "pink": (1, 0.6, 0.75), "blue": (0.5, 0.8, 1)}
RECT_TOOLS = {"rect", "ellipse", "whiteout", "redact", "link", "crop", "snip", "table", "new_table", "text", "crop_image",
              "field_text", "field_checkbox", "field_combo"}
LINE_TOOLS = {"line", "arrow"}
MARK_TOOLS = {"highlight", "underline", "strikeout"}
STICKY = MARK_TOOLS | {"pen", "eraser", "redact", "whiteout"}


class InlineEditor(QTextEdit):
    done = Signal(bool)
    step = Signal(int)          # Tab: +1, Shift+Tab: -1
    single = in_cell = False    # Enter finishes; Shift+Enter starts a new line only in a table cell

    def __init__(self, parent, scale: float, style: TextStyle, wrap: float | None):
        super().__init__(parent)
        self.scale, self.ts, self.wrap = scale, style, wrap
        self.setAcceptRichText(False)
        self.setFrameStyle(0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth if wrap else QTextEdit.LineWrapMode.NoWrap)
        if wrap:
            self.setLineWrapColumnOrWidth(int(wrap * scale) + 4)
        self.document().setDocumentMargin(3)
        self.textChanged.connect(self.fit)

    def restyle(self, style: TextStyle, paper=(1, 1, 1)):
        self.ts = style
        f = QFont(style.family)
        f.setPixelSize(max(4, round(style.size * self.scale)))
        f.setBold(style.bold)
        f.setItalic(style.italic)
        f.setUnderline(style.underline)
        f.setStrikeOut(style.strike)
        r, g, b = (int(v * 255) for v in style.color)
        pr, pg, pb = (int(v * 255) for v in paper)
        self.setStyleSheet(f"QTextEdit {{ background: rgb({pr},{pg},{pb}); color: rgb({r},{g},{b}); border: 2px solid "
                           f"{ui.LIGHT['accent']}; border-radius: 4px; padding: 0; font-family: '{style.family}'; "
                           f"font-size: {f.pixelSize()}px; font-weight: {'bold' if style.bold else 'normal'}; }}")
        self.document().setDefaultFont(f)
        cur = QTextCursor(self.document())
        cur.select(QTextCursor.SelectionType.Document)
        bf = QTextBlockFormat()
        al = {"left": Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute, "center": Qt.AlignmentFlag.AlignHCenter,
              "right": Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute}.get(style.align)
        if al:
            bf.setAlignment(al)
        cur.setBlockFormat(bf)
        self.fit()

    def fit(self):
        d = self.document().size()
        w = self.wrap * self.scale + 10 if self.wrap else max(36, self.document().idealWidth() + 14)
        right = self.geometry().right()
        self.resize(int(w), int(d.height()) + 6)
        if getattr(self, "anchor_right", False) and not self.wrap:
            self.move(right - self.width() + 1, self.y())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.done.emit(False)
        elif e.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and self.single:
            self.step.emit(1 if e.key() == Qt.Key.Key_Tab else -1)
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (e.modifiers() & Qt.KeyboardModifier.ControlModifier or self.single
                                                                   and not (self.in_cell and e.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            self.done.emit(True)
        else:
            super().keyPressEvent(e)


class Canvas(Picking, Erasing, QAbstractScrollArea):
    changed = Signal()               # the document was edited
    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    toolChanged = Signal(str)
    message = Signal(str)
    snipped = Signal(int, object)    # page, rect: recognise this area
    dropped = Signal(list)           # files dropped on the window
    needOcr = Signal(int)
    failed = Signal(object)

    def __init__(self, doc: Document, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setFrameStyle(0)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.zoom, self.fit = 1.2, "width"
        self.tool = "smart"
        self.pen_color, self.pen_width = (0.14, 0.25, 0.56), 2.0
        self.mark_color = PENS["yellow"]
        self.text_style = TextStyle(size=16)
        self.scan_styles: dict = {}     # how new text should look on a scan, where somebody has chosen that
        self.frames = ui.settings().value("frames", "1") == "1"     # around the words of a scan taken apart
        self.pages: list = []            # (x, y, w, h) at the current zoom
        self.pix: OrderedDict = OrderedDict()
        self.cache: dict = {}
        self.live: dict = {}             # page key -> OcrResult
        self.lost: list = []             # words of it that were rubbed out: [(steps of history then, page key, their ids)]
        self.sel: dict | None = None
        self.hover = None
        self.drag: dict | None = None
        self.hits: list = []             # search results [(page, [rects])]
        self.hit = -1
        self.pending: bytes | None = None   # picture waiting to be placed
        self.pending_size = (150, 60)
        self.editor: InlineEditor | None = None
        self.edit_info: dict = {}
        self.bar: FloatingBar | None = None
        self.night = False
        self.hold = ui.settings().value("hold", "1") == "1"      # words that were not chosen keep their place
        self.showing_original = False
        self._orig: pymupdf.Document | None = None
        self.current = 0
        self._mouse = QPointF(-1, -1)
        self._seen_version = doc.version
        self.timer = QTimer(self, singleShot=True, interval=0, timeout=self._render_one)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.horizontalScrollBar().valueChanged.connect(self._scrolled)
        self.relayout()

    # ------------------------------------------------------------ geometry

    @property
    def dpr(self):
        return self.devicePixelRatioF()

    def relayout(self, keep=None, again=False):
        """keep: (page, fraction of its height) that must stay at the top."""
        sizes = [self.doc.size(n) for n in range(len(self.doc))]
        vw, vh = self.viewport().width(), self.viewport().height()
        if self.fit and sizes:
            w = max(s[0] for s in sizes)
            z = (vw - 2 * GAP) / w
            if self.fit == "page":
                z = min(z, (vh - 2 * GAP) / sizes[min(self.current, len(sizes) - 1)][1])
            self.zoom = max(0.1, min(8.0, z))       # small pages are not blown up further by themselves
        z = self.zoom
        wide = max((s[0] for s in sizes), default=0) * z + 2 * GAP
        room = max(wide, vw)
        y, self.pages = GAP, []
        for w, h in sizes:
            self.pages.append((round((room - w * z) / 2), round(y), w * z, h * z))
            y += h * z + GAP
        self.horizontalScrollBar().setRange(0, int(max(0, wide - vw)))
        self.horizontalScrollBar().setPageStep(vw)
        self.verticalScrollBar().setRange(0, int(max(0, y - vh)))
        self.verticalScrollBar().setPageStep(vh)
        self.verticalScrollBar().setSingleStep(48)
        if keep and self.pages:
            n = min(keep[0], len(self.pages) - 1)
            self.verticalScrollBar().setValue(round(self.pages[n][1] + keep[1] * self.pages[n][3]))
        self.zoomChanged.emit(self.zoom)
        if self.fit and not again and self.viewport().width() != vw:
            return self.relayout(keep, True)     # the page area settled only now, and Qt does not say so
        self._scrolled()

    def anchor(self):
        y = self.verticalScrollBar().value()
        n = self.page_near(y)
        if not self.pages:
            return 0, 0
        return n, (y - self.pages[n][1]) / max(1, self.pages[n][3])

    def page_near(self, y) -> int:
        lo, hi = 0, len(self.pages) - 1
        while lo < hi:
            m = (lo + hi) // 2
            if self.pages[m][1] + self.pages[m][3] + GAP <= y:
                lo = m + 1
            else:
                hi = m
        return max(0, lo)

    def visible(self) -> list:
        y0 = self.verticalScrollBar().value()
        y1 = y0 + self.viewport().height()
        out, n = [], self.page_near(y0) if self.pages else 0
        while n < len(self.pages) and self.pages[n][1] < y1:
            out.append(n)
            n += 1
        return out

    def page_rect(self, n) -> QRectF:
        x, y, w, h = self.pages[n]
        return QRectF(x - self.horizontalScrollBar().value(), y - self.verticalScrollBar().value(), w, h)

    def to_view(self, n, r) -> QRectF:
        o = self.page_rect(n)
        r = pymupdf.Rect(r)
        return QRectF(o.x() + r.x0 * self.zoom, o.y() + r.y0 * self.zoom, r.width * self.zoom, r.height * self.zoom)

    def at(self, pos, clamp=None):
        """viewport position -> (page, Point) or None"""
        pages = [clamp] if clamp is not None else self.visible()
        for n in pages:
            r = self.page_rect(n)
            if clamp is not None or r.contains(QPointF(pos)):
                p = pymupdf.Point((pos.x() - r.x()) / self.zoom, (pos.y() - r.y()) / self.zoom)
                if clamp is not None:
                    w, h = r.width() / self.zoom, r.height() / self.zoom
                    p = pymupdf.Point(max(0, min(p.x, w)), max(0, min(p.y, h)))
                return n, p
        return None

    def go(self, n: int, y: float = 0.0):
        if self.pages:
            n = max(0, min(n, len(self.pages) - 1))
            self.verticalScrollBar().setValue(int(self.pages[n][1] + y * self.zoom - GAP / 2))

    def set_zoom(self, z: float, around=None):
        self.fit = None
        z = max(0.1, min(self.max_zoom(), z))
        pos = around or QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        hit = self.at(pos)
        keep = self.anchor()
        self.commit_editor()
        self.zoom = z
        self.relayout(keep)
        if hit:
            r = self.to_view(hit[0], (hit[1].x, hit[1].y, hit[1].x + 1, hit[1].y + 1))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() + r.y() - pos.y()))
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() + r.x() - pos.x()))

    def max_zoom(self) -> float:
        """So far that single pixels fill a large part of the window; less for thousands of pages, a scroll bar has an end."""
        return min(MAX_ZOOM, 2e9 / max(1.0, sum(self.doc.size(n)[1] for n in range(len(self.doc)))))

    def step_zoom(self, way: int):
        """One step in or out, larger ones far down: there is a long way to go."""
        self.set_zoom(self.zoom * (1.2 if self.zoom < 4 or way < 0 and self.zoom < 5 else 1.5) ** way)

    def set_fit(self, mode):
        keep = self.anchor()
        self.fit = mode
        self.relayout(keep)

    def resizeEvent(self, e):
        keep = self.anchor()
        super().resizeEvent(e)
        self.relayout(keep)
        self._place_strip()

    def _scrolled(self):
        vis, old = self.visible(), self.current
        if vis:
            mid = self.viewport().height() * 0.4
            cur = min(vis, key=lambda n: max(0, self.page_rect(n).top() - mid, mid - self.page_rect(n).bottom()))
            if cur != self.current:
                self.current = cur
                self.pageChanged.emit(cur)
        if self.current != old:
            self._place_strip()
        if self.editor:
            self._place_editor()
        if self.bar and self.sel:
            self._place_bar()
        self.viewport().update()
        self.timer.start()

    # ------------------------------------------------------------ content of a page

    def refresh(self):
        """After any change to the document."""
        if self._seen_version != self.doc.version:
            self._seen_version = self.doc.version
            self.lost = [x for x in self.lost if x[0] <= self.doc.history()[1]]
            self.cache.clear()
            self._place_strip()
            self.sel = None
            self.hover = None
            self.hits, self.hit = [], -1
            self._drop_bar()
        self.relayout(self.anchor())

    def _get(self, n, what, make):
        key = (n, what)
        if key not in self.cache:
            self.cache[key] = make()
        return self.cache[key]

    def key(self, n):
        w, h = self.doc.size(n)
        return self.doc.pdf.page_xref(n), round(w), round(h)

    def lines(self, n) -> list:
        def make():
            real = self.doc.lines(n)
            got = self.result(n)
            if got and not any(x.hidden for x in real):
                real = real + [v for v in pagetext.from_ocr(got, self.doc.pdf[n].rect)
                               if not any((v.rect & x.rect).get_area() > 0.4 * v.rect.get_area() for x in real)]
            return real
        return self._get(n, "lines", make)

    def paras(self, n):
        return self._get(n, "paras", lambda: pagetext.paragraphs(self.lines(n)))

    def images(self, n):
        return self._get(n, "images", lambda: self.doc.images(n))

    def annots(self, n):
        return self._get(n, "annots", lambda: self.doc.annots(n))

    def widgets(self, n):
        return self._get(n, "widgets", lambda: self.doc.widgets(n))

    def links(self, n):
        return self._get(n, "links", lambda: self.doc.links(n))

    def is_scan(self, n) -> bool:
        return self._get(n, "scan", lambda: smart.scanned(self.doc.pdf[n]))

    def is_apart(self, n) -> bool:
        """Were the words of this scan taken apart from their paper?"""
        return self._get(n, "apart", lambda: rub.is_apart(self.doc.pdf[n]))

    def show_frames(self):
        self.frames = not self.frames
        ui.settings().setValue("frames", "1" if self.frames else "0")
        self.viewport().update()

    def set_live(self, key, result):
        self.live[key] = result
        self.lost = [x for x in self.lost if x[1] != key]
        self.cache = {k: v for k, v in self.cache.items() if k[1] not in ("lines", "paras")}
        self.viewport().update()

    def realize(self, n, lines) -> list:
        """Turn recognised-only lines into real (hidden) text before changing them."""
        got = self.result(n)
        if not got or not any(not ln.chars for ln in lines):
            return lines
        self.doc.apply_ocr(n, got)
        real = self.doc.lines(n)
        out = []
        for ln in lines:
            if ln.chars:
                out.append(ln)
                continue
            best = min(real, key=lambda r: abs(r.baseline - ln.baseline) + abs(r.rect.x0 - ln.rect.x0) + 50 * (r.text != ln.text))
            out.append(best)
        return out

    def run(self, action, *a, **k):
        """Perform an edit, refresh, and report problems without crashing."""
        try:
            r = action(*a, **k)
        except Exception as e:
            self.refresh()
            self.failed.emit(e)
            return None
        self.refresh()
        self.changed.emit()
        return r if r is not None else True

    # ------------------------------------------------------------ drawing

    def _wanted(self, n):
        scale = self.zoom * self.dpr
        w, h = self.doc.size(n)
        if w * h * scale * scale <= 14_000_000:
            return scale, pymupdf.Rect(0, 0, w, h)
        # very large at this zoom: only the visible part, with some margin
        r, v = self.page_rect(n), QRectF(self.viewport().rect())
        v.adjust(-400, -400, 400, 400)
        c = r.intersected(v)
        return scale, pymupdf.Rect((c.x() - r.x()) / self.zoom, (c.y() - r.y()) / self.zoom,
                                   (c.right() - r.x()) / self.zoom, (c.bottom() - r.y()) / self.zoom)

    def _fresh(self, n) -> bool:
        it = self.pix.get(n)
        if not it or it["version"] != self.doc.version or it["orig"] != self.showing_original or it["night"] != self.night:
            return False
        scale, clip = self._wanted(n)
        if abs(it["scale"] - scale) > 1e-6:
            return False
        r, v = self.page_rect(n), QRectF(self.viewport().rect())
        c = r.intersected(v)
        slack = min(1.0, 1 / self.zoom)
        need = pymupdf.Rect((c.x() - r.x()) / self.zoom + slack, (c.y() - r.y()) / self.zoom + slack,
                            (c.right() - r.x()) / self.zoom - slack, (c.bottom() - r.y()) / self.zoom - slack)
        return need.is_empty or need in it["clip"]

    def _render_one(self):
        if self.doc.pdf.is_closed:      # the timer was set just before the file was closed
            return
        vis = self.visible()
        for n in vis + [x for x in ((vis[-1] + 1, vis[0] - 1) if vis else ()) if 0 <= x < len(self.pages)]:
            if n in vis and not self._fresh(n) or n not in vis and n not in self.pix:
                self._render(n)
                self.viewport().update()
                self.timer.start()
                return
        for n in vis:
            if self.key(n) not in self.live and self.is_scan(n):
                self.needOcr.emit(n)

    def _render(self, n):
        scale, clip = self._wanted(n)
        pdf = self.doc.pdf
        if self.showing_original and self._orig:
            pdf = self._orig
        if n >= pdf.page_count:
            px = QPixmap(1, 1)
            px.fill(QColor(C("canvas")))
        else:
            exact = self._exact(n, scale, clip) if pdf is self.doc.pdf else None
            if exact:
                g, k = exact
                m, (ox, oy) = g.zoomed(k)
                p = pdf[n].get_pixmap(matrix=m, clip=clip, alpha=False)
                clip = g.rect((p.x - ox) / k, (p.y - oy) / k, (p.x - ox + p.width) / k, (p.y - oy + p.height) / k)
            else:
                p = pdf[n].get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, alpha=False)
                clip = pymupdf.Rect(p.x, p.y, p.x + p.width, p.y + p.height) / scale
            if self.night:
                p.invert_irect()
            img = QImage(p.samples_mv, p.width, p.height, p.stride, QImage.Format.Format_RGB888)
            px = QPixmap.fromImage(img)
        self.pix[n] = {"scale": scale, "clip": clip, "version": self.doc.version, "pix": px,
                       "orig": self.showing_original, "night": self.night}
        self.pix.move_to_end(n)
        total = sum(i["pix"].width() * i["pix"].height() for i in self.pix.values())
        while total > 60_000_000 and len(self.pix) > 3:
            old = self.pix.popitem(last=False)[1]["pix"]
            total -= old.width() * old.height()

    def show_original(self, on: bool):
        if on:
            self._orig = self.doc.original()
            if not self._orig:
                return
        self.showing_original = on
        self.viewport().update()
        self.timer.start()

    def paintEvent(self, _):
        p = QPainter(self.viewport())
        p.fillRect(self.viewport().rect(), QColor(C("canvas")))
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        for n in self.visible():
            r = self.page_rect(n)
            for i in range(1, 5):
                p.fillRect(r.adjusted(-i, -i + 2, i, i + 2), QColor(0, 0, 0, 7))
            p.fillRect(r, QColor("#1b1c20" if self.night else "white"))
            it = self.pix.get(n)
            if it:
                c = it["clip"]
                t = QRectF(r.x() + c.x0 * self.zoom, r.y() + c.y0 * self.zoom, c.width * self.zoom, c.height * self.zoom)
                p.drawPixmap(t, it["pix"], QRectF(it["pix"].rect()))
            if not self.showing_original:
                if self.tool == "eraser" and self.zoom > 4:
                    self._draw_net(p, n)
                self._overlays(p, n)
        if self.showing_original:
            self._badge(p, L("الأصل قبل التعديل", "Original, before your edits"))
        self._draw_drag(p)
        if self.tool == "eraser" and not self.showing_original:
            self._draw_tip(p)
        p.end()

    def _badge(self, p, text):
        f = QFont("Tajawal", 13)
        f.setBold(True)
        p.setFont(f)
        w = p.fontMetrics().horizontalAdvance(text) + 36
        r = QRectF((self.viewport().width() - w) / 2, 14, w, 38)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C("warm")))
        p.drawRoundedRect(r, 19, 19)
        p.setPen(QColor("#1d1503"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    def _overlays(self, p, n):
        accent = QColor(ui.LIGHT["accent"])
        soft = QColor(accent)
        soft.setAlpha(70)
        for i, (pg, rects) in enumerate(self.hits):
            if pg == n:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 140, 0, 130) if i == self.hit else QColor(255, 214, 0, 95))
                for r in rects:
                    p.drawRoundedRect(self.to_view(n, r).adjusted(-1, -1, 1, 1), 3, 3)
        if self.tool.startswith("field") or self.tool == "smart":
            p.setPen(QPen(QColor(35, 64, 142, 90), 1))
            p.setBrush(QColor(35, 64, 142, 14))
            for w in self.widgets(n):
                p.drawRect(self.to_view(n, w["rect"]))
        h = self.hover
        if h and h["page"] == n and self.tool == "smart" and not self.drag and not self.editor:
            pen = QPen(QColor(35, 64, 142, 130), 1.2, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self.to_view(n, h["rect"]).adjusted(*(-3, -2, 3, 2) if h["kind"] != "cell" else (1, 1, -1, -1)), 4, 4)
        s = self.sel
        if self.tool == "smart" and self.frames and not self.editor and self.is_apart(n):
            p.setBrush(Qt.BrushStyle.NoBrush)
            words = [self.to_view(n, i["rect"]) for i in self.pictures(n) if i["word"]]
            for colour, by in ((QColor(255, 255, 255, 110), 3), (QColor(35, 64, 142, 70), 2)):     # one of them is seen on any ground
                p.setPen(QPen(colour, 1))
                for r in words:
                    p.drawRoundedRect(r.adjusted(-by, -by, by, by), by, by)
        if s and s["page"] == n:
            if s["kind"] == "cells":
                p.setPen(QPen(accent, 1.2))
                p.setBrush(soft)
                for c in s["cells"]:
                    p.drawRect(self.to_view(n, c.rect))
            elif s.get("spans") and not self.drag or s["kind"] == "text":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(soft)
                for ln, a, b in s["spans"]:
                    for r in pagetext.merge_spots(ln.spots[a:b]):
                        p.drawRect(self.to_view(n, r))
            if s["kind"] not in ("text", "cells"):
                r = self.to_view(n, s["rect"])
                if self.drag and self.drag["kind"] in ("move", "resize"):
                    r = self.to_view(n, self.drag["rect"])
                    p.setOpacity(0.55)
                    src = self.drag.get("ghost")
                    if src:
                        p.drawPixmap(r, src, QRectF(src.rect()))
                    p.setOpacity(1)
                p.setPen(QPen(accent, 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 3, 3)
                if s["kind"] in ("image", "annot") and s.get("resizable", True):
                    p.setBrush(QColor("white"))
                    for _, q in self._handles(r):
                        p.drawEllipse(q, 5, 5)
                elif self._movable(s):
                    g = self._grip(r)
                    p.setBrush(accent)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(g, 6, 6)
                    p.setBrush(QColor("white"))
                    for i in range(3):
                        for j in range(2):
                            p.drawEllipse(QPointF(g.center().x() - 6 + 6 * i, g.center().y() - 2.6 + 5.2 * j), 1.4, 1.4)

    @staticmethod
    def _handles(r: QRectF):
        cx, cy = r.center().x(), r.center().y()
        return [("tl", r.topLeft()), ("t", QPointF(cx, r.top())), ("tr", r.topRight()), ("r", QPointF(r.right(), cy)),
                ("br", r.bottomRight()), ("b", QPointF(cx, r.bottom())), ("bl", r.bottomLeft()), ("l", QPointF(r.left(), cy))]

    @staticmethod
    def _grip(r: QRectF) -> QRectF:
        return QRectF(r.center().x() - 13, r.bottom() + 4, 26, 16)      # below: beside it stands the next word

    def _draw_drag(self, p):
        d = self.drag
        if self.pending and self.tool == "place" and self._mouse.x() >= 0:
            w, h = self.pending_size[0] * self.zoom, self.pending_size[1] * self.zoom
            p.setOpacity(0.75)
            px = self._get(-1, "pending", lambda: QPixmap.fromImage(QImage.fromData(self.pending)))
            p.drawPixmap(QRectF(self._mouse.x() - w / 2, self._mouse.y() - h / 2, w, h), px, QRectF(px.rect()))
            p.setOpacity(1)
        if not d:
            return
        if d["kind"] == "rub":
            self._draw_rub(p, d)
            return
        r, g, b = (int(v * 255) for v in self.pen_color)
        pen = QPen(QColor(r, g, b), max(1.0, self.pen_width * self.zoom), Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if d["kind"] == "ink":
            path = QPainterPath()
            for i, q in enumerate(d["points"]):
                v = self.to_view(d["page"], (q.x, q.y, q.x, q.y)).topLeft()
                path.moveTo(v) if i == 0 else path.lineTo(v)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        elif d["kind"] == "rubber":
            a = self.to_view(d["page"], (d["a"].x, d["a"].y, d["a"].x, d["a"].y)).topLeft()
            z = self.to_view(d["page"], (d["b"].x, d["b"].y, d["b"].x, d["b"].y)).topLeft()
            if self.tool in LINE_TOOLS:
                p.setPen(pen)
                p.drawLine(a, z)
            elif self.tool in ("rect", "ellipse"):
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                q = QRectF(a, z).normalized()
                p.drawRect(q) if self.tool == "rect" else p.drawEllipse(q)
            else:
                q = QRectF(a, z).normalized()
                if self.tool in ("crop", "crop_image"):
                    shade = QPainterPath()
                    shade.addRect(self.page_rect(d["page"]) if self.tool == "crop" else self.to_view(d["page"], self.sel["rect"]))
                    hole = QPainterPath()
                    hole.addRect(q)
                    p.fillPath(shade.subtracted(hole), QColor(0, 0, 0, 110))
                p.setPen(QPen(QColor(ui.LIGHT["accent"]), 1.5, Qt.PenStyle.DashLine))
                p.setBrush({"redact": QColor(0, 0, 0, 190), "whiteout": QColor(255, 255, 255, 220)}.get(
                    self.tool, QColor(35, 64, 142, 28)))
                p.drawRect(q)

    # ------------------------------------------------------------ tools

    def set_tool(self, name: str):
        self.commit_editor()
        if name != "crop_image":
            self.clear_selection()
        if name != "place":
            self.pending = None
            self.cache.pop((-1, "pending"), None)
        self.tool = name
        self.drag = None
        self._eraser_bar(name == "eraser")
        if name == "eraser":
            self.setFocus()     # its keys, the space bar among them, are for the page
        self.viewport().setCursor({"smart": Qt.CursorShape.ArrowCursor, "pen": Qt.CursorShape.CrossCursor,
                                   "place": Qt.CursorShape.BlankCursor,
                                   "note": Qt.CursorShape.PointingHandCursor}.get(
            name, Qt.CursorShape.IBeamCursor if name in MARK_TOOLS else Qt.CursorShape.CrossCursor))
        self.toolChanged.emit(name)
        self.viewport().update()

    def place_picture(self, data: bytes, width: float | None = None):
        img = QImage.fromData(data)
        if img.isNull():
            self.message.emit(L("الصورة دي مش مدعومة", "This picture is not supported"))
            return
        w = width or min(img.width() * 0.5, 260)
        self.set_tool("place")
        self.pending, self.pending_size = data, (w, w * img.height() / max(1, img.width()))
        self._mouse = QPointF(self.viewport().mapFromGlobal(QCursor.pos()))
        self.message.emit(L("دوس على المكان اللي عايز الصورة فيه", "Click where the picture should go"))

    # ------------------------------------------------------------ mouse

    def _line_at(self, n, pt, slack=2.0):
        best = None
        for ln in self.lines(n):
            r = ln.rect + (-slack, 0, slack, 0)
            if pt in r:
                d = abs(pt.y - (ln.rect.y0 + ln.rect.y1) / 2)
                if best is None or d < best[0]:
                    best = (d, ln)
        return best[1] if best else None

    def _is_page(self, n, im) -> bool:
        """Is this picture the page itself? Nobody means it by a click or a drag: `select_ground` is for that."""
        page = self.doc.pdf[n].rect
        return im["ground"] or self.is_scan(n) and abs(im["rect"] & page) > 0.45 * abs(page)

    def _object_at(self, n, pt):
        """What the pointer would grab, topmost first."""
        for w in self.widgets(n):
            if pt in w["rect"]:
                return {"kind": "widget", "page": n, "rect": w["rect"], "widget": w}
        for a in reversed(self.annots(n)):
            if pt in a["rect"] + (-3, -3, 3, 3):
                return {"kind": "annot", "page": n, "rect": a["rect"], "annot": a,
                        "resizable": a["type"] not in ("Text", "Highlight", "Underline", "StrikeOut", "Squiggly")}
        ln = self._line_at(n, pt)
        if ln:
            return {"kind": "line", "page": n, "rect": ln.rect, "line": ln}
        for im in reversed(self.images(n)):
            if pt in im["rect"] and not self._is_page(n, im):
                return {"kind": "image", "page": n, "rect": im["rect"], "image": im}
        cell = self._cell_at(n, pt)
        if cell:
            return {"kind": "cell", "page": n, "rect": cell[1].rect, "cell": cell}
        return None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton or self.gliding and e.button() == Qt.MouseButton.LeftButton:
            self.drag = {"kind": "pan", "pos": e.position(), "h": self.horizontalScrollBar().value(),
                         "v": self.verticalScrollBar().value()}
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if self.editor:
            self.commit_editor()
            return
        if e.button() != Qt.MouseButton.LeftButton or self.showing_original:
            return
        self.setFocus()
        pos, hit = e.position(), self.at(e.position())
        if self.tool == "place":
            if hit:
                w, h = self.pending_size
                r = pymupdf.Rect(hit[1].x - w / 2, hit[1].y - h / 2, hit[1].x + w / 2, hit[1].y + h / 2)
                data = self.pending
                self.set_tool("smart")
                if self.run(self.doc.add_image, hit[0], r, data):
                    self._select_image_at(hit[0], r)
            return
        if self.tool == "smart" and self.sel and self.sel["kind"] not in ("text",):
            n = self.sel["page"]
            r = self.to_view(n, self.sel["rect"])
            if self.sel["kind"] in ("image", "annot") and self.sel.get("resizable", True):
                for name, q in self._handles(r):
                    if (q - pos).manhattanLength() < 14:
                        self._begin_move("resize", name, pos)
                        return
            plain = not e.modifiers() & Qt.KeyboardModifier.ShiftModifier
            if self._movable(self.sel) and (self._grip(r).adjusted(-5, -5, 5, 5).contains(pos) or plain and self.is_apart(n) and r.contains(pos)) or \
                    self.sel["kind"] in ("image", "annot") and r.contains(pos):
                self._begin_move("move", None, pos)
                return
        if not hit:
            self.clear_selection()
            return
        n, pt = hit
        if self.tool == "pen":
            self.drag = {"kind": "ink", "page": n, "points": [pt]}
        elif self.tool == "note":
            self.set_tool("smart")
            self.edit_note(n, None, pt)
        elif self.tool == "eraser":
            self._start_rub(n, pt, pos, bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        elif self.tool in RECT_TOOLS or self.tool in LINE_TOOLS:
            self.drag = {"kind": "rubber", "page": n, "a": pt, "b": pt}
        elif self.tool in MARK_TOOLS:
            self._start_text(n, pt)
        else:
            self._smart_press(n, pt, pos, e.modifiers())
        self.viewport().update()

    def has_ground(self, n) -> bool:
        """Is this page a picture, a scan for instance?"""
        return self.is_scan(n) or any(i["ground"] for i in self.images(n))

    def select_ground(self):
        """Take hold of the picture that is the page."""
        n = self.current
        im = next((i for i in self.images(n) if self._is_page(n, i)), None)
        self.set_tool("smart")
        self.clear_selection()
        if not im:
            self.message.emit(L("الصفحة دي مش صورة", "This page is not a picture"))
            return
        self.sel = {"kind": "image", "page": n, "rect": im["rect"], "image": im}
        self._show_bar()
        self.viewport().update()

    def _smart_press(self, n, pt, pos, mods):
        o = self._object_at(n, pt)
        s = self.sel
        if mods & Qt.KeyboardModifier.ShiftModifier and s and s["page"] == n and (s.get("from") or s.get("cell")):
            self._drop_bar()
            self.drag = {"kind": "text", "page": n, "from": s.get("from"), "cell": s.get("cell")}
            self._extend_text(n, pt, mods & Qt.KeyboardModifier.AltModifier)
            return
        self.clear_selection()
        if not o:
            self._start_text(n, pt)
            return
        if o["kind"] == "widget":
            self._use_widget(o)
        elif o["kind"] in ("image", "annot"):
            self.sel = o
            self._begin_move("move", None, pos)
        else:
            self._start_text(n, pt)
            self.drag["line"] = o.get("line")

    def _begin_move(self, kind, handle, pos):
        s = self.sel
        self._drop_bar()
        it = self.pix.get(s["page"])
        ghost = None
        if it:
            r, c = s["rect"], it["clip"]
            kx, ky = it["pix"].width() / max(1e-9, c.width), it["pix"].height() / max(1e-9, c.height)
            if r.width * kx * r.height * ky < 20_000_000:       # far down in the pixels its frame is enough
                ghost = it["pix"].copy(int((r.x0 - c.x0) * kx), int((r.y0 - c.y0) * ky), max(1, int(r.width * kx)), max(1, int(r.height * ky)))
        self.drag = {"kind": kind, "handle": handle, "pos": pos, "rect": pymupdf.Rect(s["rect"]), "ghost": ghost, "moved": False}

    def mouseMoveEvent(self, e):
        pos = e.position()
        self._mouse = pos
        d = self.drag
        if not d:
            if self.tool == "smart" and not self.editor:
                self._hover(pos)
            elif self.tool in ("place", "eraser"):
                self.viewport().update()
            return
        if d["kind"] == "pan":
            self.horizontalScrollBar().setValue(int(d["h"] - (pos.x() - d["pos"].x())))
            self.verticalScrollBar().setValue(int(d["v"] - (pos.y() - d["pos"].y())))
            return
        if d["kind"] in ("move", "resize"):
            dx, dy = (pos.x() - d["pos"].x()) / self.zoom, (pos.y() - d["pos"].y()) / self.zoom
            if not d["moved"] and abs(pos.x() - d["pos"].x()) + abs(pos.y() - d["pos"].y()) < 5:
                return
            d["moved"] = True
            r = pymupdf.Rect(self.sel["rect"])
            if d["kind"] == "move":
                w, h = self.doc.size(self.sel["page"])
                dx = max(-r.x0 - r.width * 0.8, min(dx, w - r.x0 - r.width * 0.2))
                dy = max(-r.y0 - r.height * 0.8, min(dy, h - r.y0 - r.height * 0.2))
                r += (dx, dy, dx, dy)
            else:
                r = self._resized(r, d["handle"], dx, dy, not e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            d["rect"] = r
        elif d["kind"] == "rub":
            self._more_rub(d, pos, bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        else:
            _, pt = self.at(pos, clamp=d["page"])
            if d["kind"] == "ink":
                if abs(pt - d["points"][-1]) * self.zoom > 1.5:
                    d["points"].append(pt)
            elif d["kind"] == "rubber":
                if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    dx, dy = pt.x - d["a"].x, pt.y - d["a"].y
                    if self.tool in LINE_TOOLS:
                        pt = pymupdf.Point(pt.x, d["a"].y) if abs(dx) > abs(dy) else pymupdf.Point(d["a"].x, pt.y)
                    else:
                        m = max(abs(dx), abs(dy))
                        pt = pymupdf.Point(d["a"].x + (m if dx > 0 else -m), d["a"].y + (m if dy > 0 else -m))
                d["b"] = pt
            elif d["kind"] == "text" and (d.get("far") or abs(pt - d.get("start", pt)) * self.zoom > 5):
                d["far"] = True         # a hand that shakes while clicking does not drag
                self._extend_text(d["page"], pt, e.modifiers() & Qt.KeyboardModifier.AltModifier)
            self._edge_scroll(pos)
        self.viewport().update()

    def _edge_scroll(self, pos):
        v = self.verticalScrollBar()
        if pos.y() > self.viewport().height() - 12:
            v.setValue(v.value() + 14)
        elif pos.y() < 12:
            v.setValue(v.value() - 14)

    @staticmethod
    def _resized(r, handle, dx, dy, keep):
        ratio = r.width / max(r.height, 0.1)
        x0, y0, x1, y1 = r
        if "l" in handle:
            x0 = min(x0 + dx, x1 - 6)
        if "r" in handle:
            x1 = max(x1 + dx, x0 + 6)
        if handle[0] == "t":
            y0 = min(y0 + dy, y1 - 6)
        if handle[0] == "b":
            y1 = max(y1 + dy, y0 + 6)
        if keep and len(handle) == 2:       # corners keep proportions unless Shift is held
            w = max(x1 - x0, (y1 - y0) * ratio)
            h = w / ratio
            x0, x1 = (x1 - w, x1) if "l" in handle else (x0, x0 + w)
            y0, y1 = (y1 - h, y1) if handle[0] == "t" else (y0, y0 + h)
        return pymupdf.Rect(x0, y0, x1, y1)

    def _hover(self, pos):
        shape, hover = Qt.CursorShape.ArrowCursor, None
        if self.sel and self.sel["kind"] not in ("text", "cells"):
            r = self.to_view(self.sel["page"], self.sel["rect"])
            if self.sel["kind"] in ("image", "annot") and self.sel.get("resizable", True):
                for name, q in self._handles(r):
                    if (q - pos).manhattanLength() < 14:
                        self.viewport().setCursor({"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                                                   "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                                                   "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor}.get(
                            name, Qt.CursorShape.SizeHorCursor))
                        return
            if self._movable(self.sel) and self._grip(r).contains(pos):
                self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
                return
        hit = self.at(pos)
        if hit and not self.showing_original:
            n, pt = hit
            if any(pt in k["rect"] for k in self.links(n)):
                shape = Qt.CursorShape.PointingHandCursor
            else:
                o = self._object_at(n, pt)
                if o:
                    shape = {"line": Qt.CursorShape.IBeamCursor, "widget": Qt.CursorShape.PointingHandCursor,
                             "cell": Qt.CursorShape.ArrowCursor}.get(o["kind"], Qt.CursorShape.SizeAllCursor)
                    if o["kind"] == "line":     # what a click would take
                        o["rect"] = pagetext.area(o["line"], *self._word_at(o["line"], pt.x))
                    if o["kind"] != "widget":
                        hover = o
        self.viewport().setCursor(shape)
        if (hover or {}).get("rect") != (self.hover or {}).get("rect"):
            self.hover = hover
            self.viewport().update()

    def leaveEvent(self, _):
        self._mouse = QPointF(-1, -1)
        if self.hover:
            self.hover = None
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        d, self.drag = self.drag, None
        if not d:
            return
        if d["kind"] == "pan":
            self.set_cursor_for_tool()
        elif d["kind"] in ("move", "resize"):
            self._finish_move(d)
        elif d["kind"] == "ink":
            if len(d["points"]) > 1:
                self.run(self.doc.add_shape, d["page"], "ink", d["points"], self.pen_color, self.pen_width)
        elif d["kind"] == "rubber":
            self._finish_rubber(d)
        elif d["kind"] == "text":
            self._finish_text(d)
        elif d["kind"] == "rub":
            self._finish_rub(d)
        self.viewport().update()

    def set_cursor_for_tool(self):
        t = self.tool
        if t == "eraser":
            self._eraser_cursor()
            return
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor if t == "smart" else Qt.CursorShape.CrossCursor)

    def _follow(self, k):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        self.sel = {"kind": "link", "page": self.current, "rect": k["rect"], "link": k}
        bar = self._new_bar()
        if k.get("kind") == pymupdf.LINK_GOTO:
            text = L(f"اذهب لصفحة {k['page'] + 1}", f"Go to page {k['page'] + 1}")
            bar.add("arrow-up-right", text, lambda: (self.clear_selection(), self.go(k["page"])), text)
        elif k.get("uri"):
            url = k["uri"]
            safe = re.match(r"(https?|mailto):", url)
            bar.add("globe", url, lambda: safe and QDesktopServices.openUrl(QUrl(url)), url[:60])
        n = self.at(self._mouse)
        page = n[0] if n else self.current
        self.sel["page"] = page
        bar.add("trash-2", L("احذف الرابط", "Remove link"), lambda: self.run(self.doc.delete_link, page, k["xref"]))
        self._place_bar()

    def _finish_move(self, d):
        s = self.sel
        if not d["moved"]:
            self._show_bar()
            return
        n, r = s["page"], d["rect"]
        if s["kind"] == "image":
            if self.run(self.doc.move_image, n, s["image"], r):
                self._select_image_at(n, r, s["image"]["xref"])
        elif s["kind"] == "annot":
            self.run(self.doc.move_annot, n, s["annot"]["xref"], r)
        elif s["kind"] == "block":
            shift = (r.x0 - s["rect"].x0, r.y0 - s["rect"].y0)

            def go():
                with self.doc.edit("move"):
                    self.doc.move_words(n, self._real(n, s["spans"]), shift)
            self.run(go)

    def _select_image_at(self, n, r, xref=0):
        same = [i for i in self.images(n) if max(abs(a - b) for a, b in zip(i["rect"], r)) < 2]
        same = [i for i in same if i["xref"] == xref] or same
        if same:
            self.sel = {"kind": "image", "page": n, "rect": same[-1]["rect"], "image": same[-1]}
            self._show_bar()
            self.viewport().update()

    def _finish_rubber(self, d):
        n, t = d["page"], self.tool
        a, b = d["a"], d["b"]
        r = pymupdf.Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))
        small = max(r.width, r.height) * self.zoom < 6
        if t == "text":
            self.set_tool("smart")
            if small:
                w = self.doc.size(n)[0]
                rtl = ui.lang() == "ar"
                r = pymupdf.Rect(max(8, a.x - 240), a.y - 8, a.x, a.y + 20) if rtl else pymupdf.Rect(a.x, a.y - 8, min(w - 8, a.x + 240), a.y + 20)
            self.edit_text_box(n, r)
            return
        if small:
            if t == "crop_image":
                self.set_tool("smart")
            return
        if t in LINE_TOOLS or t in ("rect", "ellipse"):
            self.set_tool("smart")
            self.run(self.doc.add_shape, n, t, [a, b] if t in LINE_TOOLS else [r.tl, r.br], self.pen_color, self.pen_width)
        elif t == "whiteout":
            self.run(self.doc.whiteout, n, r)
        elif t == "redact":
            self.run(self.doc.redact, n, [r])
        elif t == "crop_image":
            im, self.sel = self.sel, None
            self.set_tool("smart")
            self.run(self.doc.crop_image, n, im["image"], r)
        elif t == "crop":
            self.set_tool("smart")
            self.run(self.doc.crop, [n], r)
        elif t == "table":
            self.set_tool("smart")
            self.copy_table(n, r)
        elif t == "new_table":
            self.set_tool("smart")
            self.ask_table(n, r)
        elif t == "snip":
            self.set_tool("smart")
            self.snipped.emit(n, r)
        elif t == "link":
            self.set_tool("smart")
            v = ui.ask(self, L("رابط جديد", "New link"), [
                ("url", L("العنوان", "Address"), "text", ""),
                ("page", L("أو صفحة رقم", "or page number"), "int", 0, (0, len(self.doc)))])
            if v and (v["url"].strip() or v["page"]):
                self.run(self.doc.add_link, n, r, v["url"].strip(), v["page"] - 1 if v["page"] and not v["url"].strip() else None)
        elif t.startswith("field"):
            kind = t.split("_")[1]
            self.set_tool("smart")
            fields = [("name", L("اسم الخانة", "Field name"), "text", "")]
            if kind == "combo":
                fields.append(("choices", L("الاختيارات (كل واحد في سطر)", "Choices, one per line"), "multiline", ""))
            if kind == "text":
                fields.append(("multi", L("أكتر من سطر", "Several lines"), "check", False))
            v = ui.ask(self, L("خانة جديدة", "New field"), fields)
            if v:
                self.run(self.doc.add_field, n, r, kind, v["name"].strip(),
                         [c for c in v.get("choices", "").splitlines() if c.strip()], multiline=v.get("multi", False))

    def mouseDoubleClickEvent(self, e):
        if self.tool != "smart" or self.editor or self.showing_original:
            return self.mousePressEvent(e)
        hit = self.at(e.position())
        if not hit:
            return
        n, pt = hit
        self.drag = None
        o = self._object_at(n, pt)
        if o and o["kind"] == "line":
            if o["line"].editable:
                self.edit_word(n, o["line"], self._word_at(o["line"], pt.x))
            else:
                self.message.emit(L("النص المايل ممكن يتنسخ أو يتمسح، لكن مش بيتعدل في مكانه", "Slanted text can be copied or removed, not rewritten in place"))
        elif o and o["kind"] == "annot":
            self.edit_note(n, o["annot"])
        elif o and o["kind"] == "cell":
            self.edit_cell(n, *o["cell"])
        elif not o:
            rtl = ui.lang() == "ar"
            w = self.doc.size(n)[0]
            r = pymupdf.Rect(max(8, pt.x - 240), pt.y - 8, pt.x, pt.y + 20) if rtl else pymupdf.Rect(pt.x, pt.y - 8, min(w - 8, pt.x + 240), pt.y + 20)
            self.edit_text_box(n, r)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom * 1.0015 ** e.angleDelta().y(), e.position())
            e.accept()
        elif e.modifiers() & Qt.KeyboardModifier.AltModifier and self.tool == "eraser":
            self.resize_eraser(1 if e.angleDelta().x() + e.angleDelta().y() > 0 else -1)
            e.accept()
        elif e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            h = self.horizontalScrollBar()
            h.setValue(h.value() - e.angleDelta().y())
        else:
            super().wheelEvent(e)

    # ------------------------------------------------------------ the floating toolbar

    def clear_selection(self):
        self.sel = None
        self._drop_bar()
        self.viewport().update()

    def _drop_bar(self):
        if self.bar:
            self.bar.hide()
            self.bar.deleteLater()
            self.bar = None

    def _new_bar(self) -> FloatingBar:
        self._drop_bar()
        self.bar = FloatingBar(self.viewport())
        return self.bar

    def _place_bar(self):
        s = self.sel
        if not self.bar or not s:
            return
        if s["kind"] == "text":
            r = self.to_view(s["page"], pagetext.area(*s["spans"][0]))
            for span in s["spans"]:
                r = r.united(self.to_view(s["page"], pagetext.area(*span)))
        else:
            r = self.to_view(s["page"], s["rect"])
        if not r.intersects(QRectF(self.viewport().rect())):
            self.bar.hide()
        else:
            self.bar.place(r)

    def _show_bar(self):
        s, bar = self.sel, self._new_bar()
        n = s["page"]
        if s["kind"] == "text":
            bar.add("copy", L("نسخ (Ctrl+C)", "Copy (Ctrl+C)"), self.copy, L("نسخ", "Copy"))
            bar.sep()
            hexes = {"yellow": "#ffde33", "green": "#8ce673", "pink": "#ff99bf", "blue": "#80ccff"}
            for name, rgb in PENS.items():
                bar.add_dot(hexes[name], L("تظليل", "Highlight"), lambda rgb=rgb: self._mark(s, "highlight", rgb))
            bar.add("underline", L("تسطير", "Underline"), lambda: self._mark(s, "underline", (0.14, 0.25, 0.56)))
            bar.add("strikethrough", L("شطب", "Strike out"), lambda: self._mark(s, "strikeout", (0.8, 0.15, 0.1)))
            bar.sep()
            if len(s["spans"]) == 1 and s["spans"][0][0].editable:
                bar.add("file-pen-line", L("عدّل الكلام المحدد بس", "Edit just these words"), lambda: self._edit_spans(n, s["spans"]), L("عدّل", "Edit"))
            bar.add("link", L("حط رابط", "Add link"), self.link_selection)
            bar.add("eye-off", L("إخفاء نهائي (الكلام بيتشال من الملف)", "Redact: removes it from the file"), lambda: self.run(
                self.doc.redact, n, [r for ln, a, b in s["spans"] for r in pagetext.merge_spots(ln.spots[a:b])]))
            bar.add("trash-2", L("امسح الكلام المحدد (Del)", "Delete the selected text (Del)"), self.delete_selection)
        elif s["kind"] == "block":
            self._text_bar(bar, s)
        elif s["kind"] == "cells":
            bar.add("copy", L("نسخ لـ Excel (Ctrl+C)", "Copy for Excel (Ctrl+C)"), self.copy, L("نسخ", "Copy"))
            bar.add("trash-2", L("امسح اللي في الخانات (Del)", "Empty these cells (Del)"), self.delete_selection, L("فضّيهم", "Empty"))
            self._table_tools(bar, n, *s["cell"])
        elif s["kind"] == "image":
            im = s["image"]
            bar.add("replace", L("بدّل الصورة بصورة تانية", "Replace with another picture"), self.replace_picture, L("تبديل", "Replace"))
            bar.add("crop", L("قص الصورة", "Crop"), lambda: self.set_tool("crop_image") or self._drop_bar(), L("قص", "Crop"))
            bar.add("rotate-cw", L("لف ٩٠°", "Rotate 90°"), lambda: self.run(self.doc.rotate_image, n, im, 90))
            bar.add("wand-sparkles", L("شيل خلفية الصورة (توقيع، ختم، لوجو)", "Remove the background (signature, stamp, logo)"),
                    lambda: self.run(self.doc.cut_background, n, im), L("شيل الخلفية", "Cut out"))
            bar.add("scan-text", L("اقرأ الكلام اللي في الصورة", "Read the text in this picture"), lambda: self.snipped.emit(n, im["rect"]))
            bar.add("copy", L("نسخ الصورة", "Copy picture"), self.copy)
            bar.add("download", L("احفظ الصورة", "Save picture"), self.save_picture)
            bar.add("trash-2", L("امسح (Del)", "Delete (Del)"), self.delete_selection)
        elif s["kind"] == "annot":
            a = s["annot"]
            if a["type"] != "Stamp":
                for h, rgb in (("#b3372b", (0.7, 0.21, 0.17)), ("#23408e", (0.14, 0.25, 0.56)), ("#2f8f4e", (0.18, 0.56, 0.3)),
                               ("#ffde33", (1, 0.87, 0.2)), ("#222222", (0.13, 0.13, 0.13))):
                    bar.add_dot(h, L("اللون", "Colour"), lambda rgb=rgb: self.run(self.doc.style_annot, n, a["xref"], rgb))
            if a["type"] in ("Square", "Circle", "Line", "Ink", "Polygon", "PolyLine"):
                bar.add("minus", L("أرفع", "Thinner"), lambda: self.run(self.doc.style_annot, n, a["xref"], None, max(0.5, (a["width"] or 1) - 1)))
                bar.add("plus", L("أتخن", "Thicker"), lambda: self.run(self.doc.style_annot, n, a["xref"], None, (a["width"] or 1) + 1))
            bar.add("sticky-note", L("اكتب ملاحظة", "Write a note"), lambda: self.edit_note(n, a), L("ملاحظة", "Note"))
            bar.add("trash-2", L("امسح (Del)", "Delete (Del)"), self.delete_selection)
        self._place_bar()

    def _mark(self, s, kind, color):
        rects = [r for ln, a, b in s["spans"] for r in pagetext.merge_spots(ln.spots[a:b])]
        self.run(self.doc.add_markup, s["page"], kind, rects, color)

    def edit_note(self, n, annot=None, pt=None):
        v = ui.ask(self, L("ملاحظة", "Note"), [("t", L("النص", "Text"), "multiline", annot["note"] if annot else "")], L("حفظ", "Save"))
        if v is None:
            return
        if annot:
            self.run(self.doc.style_annot, n, annot["xref"], None, None, v["t"])
        elif v["t"].strip():
            self.run(self.doc.add_note, n, pt, v["t"])

    def replace_picture(self):
        from PySide6.QtWidgets import QFileDialog
        s = self.sel
        f = QFileDialog.getOpenFileName(self, "", "", L("صور", "Pictures") + " (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.gif)")[0]
        if f and s:
            self.run(self.doc.replace_image, s["page"], s["image"], f)

    def save_picture(self):
        from PySide6.QtWidgets import QFileDialog
        data = self.doc.seen_image(self.sel["page"], self.sel["image"])
        ext = "jpg" if data[:3] == b"\xff\xd8\xff" else "png"
        f = QFileDialog.getSaveFileName(self, "", f"picture.{ext}", f"*.{ext}")[0]
        if f:
            with open(f, "wb") as out:
                out.write(data)
            self.message.emit(L("الصورة اتحفظت", "Picture saved"))

    # ------------------------------------------------------------ clipboard and keys

    def paste(self):
        m = QGuiApplication.clipboard().mimeData()
        if m.hasImage():
            from .scan import image_bytes
            self.place_picture(image_bytes(QImage(m.imageData())))
        elif m.hasText() and m.text().strip():
            n, w = self.current, self.doc.size(self.current)[0]
            hit = self.at(self._mouse) if self._mouse.x() >= 0 else None
            if hit:
                n = hit[0]
            y = hit[1].y if hit else 80
            self.edit_text_box(n, pymupdf.Rect(w * 0.15, y, w * 0.85, y + 30), m.text())

    def link_selection(self):
        s = self.sel
        v = ui.ask(self, L("رابط جديد", "New link"), [("url", L("العنوان", "Address"), "text", "")])
        if v and v["url"].strip():
            r = pymupdf.Rect(s["spans"][0][0].spots[s["spans"][0][1]])
            for ln, a, b in s["spans"]:
                for q in ln.spots[a:b]:
                    r |= q
            self.run(self.doc.add_link, s["page"], r, v["url"].strip())

    def keyPressEvent(self, e):
        k = e.key()
        if e.matches(QKeySequence.StandardKey.Copy):
            self.copy()
        elif e.matches(QKeySequence.StandardKey.Paste):
            self.paste()
        elif e.matches(QKeySequence.StandardKey.SelectAll):
            self.select_all()
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selection()
        elif k == Qt.Key.Key_Escape:
            self.set_tool("smart")
        elif self.tool == "eraser" and self._eraser_key(e):
            pass
        elif self._pick_key(e):
            pass
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and self.sel and \
                self.sel["kind"] in ("image", "annot", "block"):
            step = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx = {Qt.Key.Key_Left: -step, Qt.Key.Key_Right: step}.get(k, 0)
            dy = {Qt.Key.Key_Up: -step, Qt.Key.Key_Down: step}.get(k, 0)
            self._finish_move({"moved": True, "rect": self.sel["rect"] + (dx, dy, dx, dy)})
        elif k in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.go(0 if k == Qt.Key.Key_Home else len(self.doc) - 1)
        elif k in (Qt.Key.Key_PageDown, Qt.Key.Key_Space):
            self.verticalScrollBar().triggerAction(self.verticalScrollBar().SliderAction.SliderPageStepAdd)
        elif k == Qt.Key.Key_PageUp:
            self.verticalScrollBar().triggerAction(self.verticalScrollBar().SliderAction.SliderPageStepSub)
        elif k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            v = self.verticalScrollBar()
            v.setValue(v.value() + (60 if k == Qt.Key.Key_Down else -60))
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and self.gliding and not e.isAutoRepeat():
            self.gliding = False
            self._eraser_cursor()
            self.viewport().update()
        super().keyReleaseEvent(e)

    # ------------------------------------------------------------ typing on the page

    def _style_here(self, n, r) -> TextStyle:
        """What to write with at a place of the page: on a scan, what the words next to it look like."""
        near = [ln for ln in self.doc.lines(n) if ln.hidden and any(c.isalnum() for c in ln.text)]
        if not near or self.key(n) in self.scan_styles:
            return self.scan_styles.get(self.key(n), self.text_style)
        ln = min(near, key=lambda x: max(0, x.rect.y0 - r.y1, r.y0 - x.rect.y1) + 0.3 * max(0, x.rect.x0 - r.x1, r.x0 - x.rect.x1))
        with ui.busy():
            return self.doc.style_of(ln, n)

    def edit_text_box(self, n, r, text=""):
        self.clear_selection()
        style = self._style_here(n, r)
        self._open_editor(n, r, text, style, {"spans": None, "cell": None, "style": style}, r.width, ui.lang() == "ar", None)

    def _open_editor(self, n, r, text, style, info, wrap, rtl, caret, right=None, choose=False):
        """right: which side of the text stays put while typing. choose: start with everything selected."""
        self.commit_editor()
        self._not_too_close(n, r)
        paper = self.doc.background(self.doc.pdf[n], r)
        ed = InlineEditor(self.viewport(), self.zoom, style, wrap)
        ed.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        ed.anchor_right = rtl if right is None else right
        self.editor = ed
        self.edit_info = {**info, "page": n, "rect": pymupdf.Rect(r), "paper": paper}
        ed.setPlainText(text)
        ed.restyle(style, paper)
        ed.done.connect(lambda ok: self.commit_editor() if ok else self.cancel_editor())
        ed.step.connect(self._step_editor)
        self._place_editor()
        ed.show()
        ed.setFocus()
        cur = ed.textCursor()
        cur.setPosition(min(caret, len(text)) if caret is not None else len(text))
        if choose:
            cur.select(QTextCursor.SelectionType.Document)
        ed.setTextCursor(cur)
        self._style_bar()

    def _not_too_close(self, n, r):
        """Letters larger than the window cannot be typed: step back first."""
        if self.zoom > 8:
            self.set_zoom(8.0, self.to_view(n, r).center())

    def _place_editor(self):
        v = self.to_view(self.edit_info["page"], self.edit_info["rect"])
        ed = self.editor
        x = v.right() - ed.width() + 5 if ed.anchor_right else v.left() - 5
        ed.move(int(x), int(v.top() - 4))
        if self.bar:
            self.bar.place(QRectF(ed.geometry()))

    def _style_bar(self):
        bar, ed = self._new_bar(), self.editor

        def put(**k):
            ed.restyle(restyle(ed.ts, **k), self.edit_info["paper"])
            self._place_editor()
        fam = QComboBox()
        fam.setFixedWidth(170)
        fam.setEditable(True)
        fam.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        fam.addItems(fonts().names())
        fam.setCurrentText(ed.ts.family)
        fam.textActivated.connect(lambda t: t in fonts().families and put(family=t))
        fam.setToolTip(L("الخط", "Font"))
        bar.add_widget(fam)
        size = QDoubleSpinBox()
        size.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        size.setRange(3, 400)
        size.setDecimals(1)
        size.setValue(ed.ts.size)
        size.setFixedWidth(60)
        size.setToolTip(L("الحجم", "Size"))
        size.valueChanged.connect(lambda v: put(size=v))
        bar.add_widget(size)
        for ic, key, tip in (("bold", "bold", L("عريض", "Bold")), ("italic", "italic", L("مائل", "Italic")),
                             ("underline", "underline", L("خط تحته", "Underline")), ("strikethrough", "strike", L("مشطوب", "Strike"))):
            b = bar.add(ic, tip, None, checkable=True)
            b.setChecked(getattr(ed.ts, key))
            b.toggled.connect(lambda on, key=key: put(**{key: on}))
        color = ui.ColorButton("#%02x%02x%02x" % tuple(int(v * 255) for v in ed.ts.color))
        color.setFixedSize(34, 28)
        color.setToolTip(L("اللون", "Colour"))
        color.clicked.connect(lambda: put(color=color.value()))
        bar.add_widget(color)
        if self.edit_info["spans"]:
            pin = bar.add("pin", L("ثبّت الباقي مكانه: مفيش كلمة تانية تتحرك. شيل العلامة لو عايز باقي الجملة ييجي ورا التعديل",
                                   "Keep the rest in place. Switch off to let the rest of the sentence follow the change"), None, checkable=True)
            pin.setChecked(self.hold)

            def keep(on):
                self.hold = on
                ui.settings().setValue("hold", "1" if on else "0")
            pin.toggled.connect(keep)
        else:
            for ic, al, tip in (("align-right", "right", L("يمين", "Right")), ("align-center", "center", L("وسط", "Centre")),
                                ("align-left", "left", L("شمال", "Left"))):
                bar.add(ic, tip, lambda al=al: put(align=al))
        bar.sep()
        bar.add("check", L("تم (دوس بره المربع أو Ctrl+Enter)", "Done (click outside, or Ctrl+Enter)"), self.commit_editor, color=ui.C("accent"))
        bar.add("x", L("إلغاء (Esc)", "Cancel (Esc)"), self.cancel_editor)
        self._place_editor()

    def cancel_editor(self):
        if self.editor:
            ed, self.editor = self.editor, None
            ed.hide()
            ed.deleteLater()
            self._drop_bar()
            self.setFocus()
            self.viewport().update()

    def commit_editor(self):
        if not self.editor:
            return
        ed, info = self.editor, self.edit_info
        text, style = ed.toPlainText(), ed.ts
        wrap = ed.wrap
        self.cancel_editor()
        n = info["page"]
        if info["spans"] or info["cell"]:
            self._commit_text(info, text, style)
        elif text.strip():
            if not style.exact and not info["style"].exact:
                self.text_style = style
            elif style != info["style"]:        # a look that belongs to this scan
                self.scan_styles[self.key(n)] = style
            r = info["rect"]
            self.run(self.doc.add_text, n, pymupdf.Rect(r.x0, r.y0, r.x0 + wrap, r.y1), text, style)

    # ------------------------------------------------------------ filling forms

    def _use_widget(self, o):
        w, n = o["widget"], o["page"]
        kind = w["type"]
        if self.doc.readonly:
            self.failed.emit(Restricted())
            return
        if kind in ("CheckBox", "RadioButton"):
            on = str(w["value"]) not in ("Off", "False", "", "None")
            self.run(self.doc.fill, n, w["xref"], not on)
            return
        if kind == "Text":
            self._not_too_close(n, w["rect"])
            v = self.to_view(n, w["rect"]).toRect()
            multi = bool(w["flags"] & pymupdf.PDF_TX_FIELD_IS_MULTILINE)
            box = QTextEdit(self.viewport()) if multi else QLineEdit(self.viewport())
            box.setText(w["value"] or "")
            box.setGeometry(v.adjusted(-2, -2, 2, 2))
            box.setStyleSheet(f"background:white; color:black; border:2px solid {ui.LIGHT['accent']}; padding:1px; border-radius:3px;"
                              f"font-size:{max(9, min(int(v.height() * (0.2 if multi else 0.5)), 30))}px;")
            box.show()
            box.setFocus()

            def leave(event, base=type(box).focusOutEvent):
                base(box, event)
                text = box.toPlainText() if multi else box.text()
                box.deleteLater()
                if text != (w["value"] or ""):
                    self.run(self.doc.fill, n, w["xref"], text)
            box.focusOutEvent = leave
            if not multi:
                box.returnPressed.connect(self.setFocus)
        elif kind in ("ComboBox", "ListBox"):
            from PySide6.QtWidgets import QMenu
            m = QMenu(self)
            for c in w["choices"]:
                name = c[1] if isinstance(c, (tuple, list)) else c
                m.addAction(name, lambda name=name: self.run(self.doc.fill, n, w["xref"], name))
            m.exec(self.viewport().mapToGlobal(self.to_view(n, w["rect"]).bottomLeft().toPoint()))

    # ------------------------------------------------------------ dropping files

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        hit = self.at(e.position())
        pics = [f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"))]
        if hit and pics and len(files) == 1:
            with open(pics[0], "rb") as f:
                data = f.read()
            img = QImage.fromData(data)
            if not img.isNull():
                w = min(img.width() * 0.5, 280)
                h = w * img.height() / max(1, img.width())
                r = pymupdf.Rect(hit[1].x - w / 2, hit[1].y - h / 2, hit[1].x + w / 2, hit[1].y + h / 2)
                self.set_tool("smart")
                if self.run(self.doc.add_image, hit[0], r, data):
                    self._select_image_at(hit[0], r)
        elif files:
            self.dropped.emit(files)
        e.acceptProposedAction()
