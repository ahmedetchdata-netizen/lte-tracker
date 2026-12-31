"""The main window: tabs, side panel, tools and every command."""
from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEventLoop, QLockFile, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QProgressBar, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import pagetext, smart, ui
from .canvas import Canvas
from .cells import Crooked, NoRoom
from .dialogs import MergeDialog, Palette, PrivacyDialog, SignatureDialog, TextDialog, plain, primary, stamp_png
from .document import IMAGE_TYPES, Document, PasswordNeeded, Restricted, parse_pages
from .live import Recognizer
from .textengine import TextStyle, fonts
from .ui import C, L, Toast, ask, button, confirm, icon, settings, tell

PAPERS = {"A4": (595.32, 841.92), "A3": (841.92, 1190.52), "A5": (419.52, 595.32), "Letter": (612, 792), "Legal": (612, 1008)}
OPENABLE = "(*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.gif *.xps *.epub)"


def size_text(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n > 1048576 else f"{max(1, n // 1024)} KB"


STEP_NAMES = {
    "text": ("تعديل نص", "Edit text"), "add text": ("كتابة نص", "Add text"), "move": ("نقل", "Move"), "image": ("صورة", "Picture"),
    "highlight": ("تظليل", "Highlight"), "underline": ("تسطير", "Underline"), "strikeout": ("شطب", "Strike out"),
    "ink": ("رسم بالقلم", "Pen"), "rect": ("مستطيل", "Rectangle"), "ellipse": ("دايرة", "Ellipse"), "line": ("خط", "Line"),
    "arrow": ("سهم", "Arrow"), "note": ("ملاحظة", "Note"), "delete": ("مسح", "Delete"), "annotation": ("تعديل علامة", "Change mark"),
    "whiteout": ("تغطية", "Cover"), "redact": ("إخفاء نهائي", "Redact"), "link": ("رابط", "Link"), "form": ("ملء خانة", "Fill field"),
    "field": ("خانة نموذج", "Form field"), "insert page": ("صفحة جديدة", "New page"), "delete pages": ("حذف صفحات", "Delete pages"),
    "duplicate": ("تكرار صفحة", "Duplicate"), "reorder": ("ترتيب الصفحات", "Reorder"), "rotate": ("تدوير", "Rotate"),
    "insert file": ("إدراج ملف", "Insert file"), "crop": ("قص الصفحة", "Crop"), "resize": ("مقاس الصفحة", "Resize"),
    "images": ("إضافة صور", "Add pictures"), "watermark": ("علامة مائية", "Watermark"), "header": ("رأس وتذييل", "Header and footer"),
    "background": ("خلفية", "Background"), "bookmarks": ("فهرس", "Bookmarks"), "metadata": ("بيانات الملف", "Properties"),
    "attachment": ("مرفق", "Attachment"), "sanitize": ("تنظيف البيانات المخفية", "Remove hidden data"), "protect": ("حماية", "Protection"),
    "compress": ("ضغط", "Compress"), "OCR": ("قراءة النص OCR", "Recognise text"), "apart": ("فك الكلام عن الورقة", "Text taken apart"), "bare paper": ("الورقة من غير كلام", "Paper without text"), "clean scan": ("تنظيف الاسكان", "Clean scan"),
    "replace": ("استبدال", "Replace"), "delete text": ("مسح نص", "Delete text"), "flatten": ("تثبيت", "Flatten"),
}


class Thumbs(QListWidget):
    """Page previews; drag to reorder."""
    reordered = Signal(list)

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setMovement(QListWidget.Movement.Snap)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setIconSize(QSize(118, 150))
        self.setGridSize(QSize(146, 186))
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.timer = QTimer(self, singleShot=True, interval=15, timeout=self._draw)
        self.verticalScrollBar().valueChanged.connect(lambda: self.timer.start())
        self.done: set = set()

    def rebuild(self):
        keep = self.currentRow()
        doc = self.view.doc
        while self.count() > len(doc):
            self.takeItem(self.count() - 1)
        blank = QPixmap(118, 150)
        blank.fill(QColor(C("line")))
        while self.count() < len(doc):
            self.addItem(QListWidgetItem(QIcon(blank), ""))
        for i in range(self.count()):
            it = self.item(i)
            it.setText(str(i + 1))
            it.setData(Qt.ItemDataRole.UserRole, i)
        self.done.clear()
        self.setCurrentRow(max(0, min(keep, self.count() - 1)), self.selectionModel().SelectionFlag.NoUpdate)
        self.timer.start()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.timer.start()

    def _draw(self):
        if not self.isVisible() or self.view.doc.pdf.is_closed:
            return
        area = self.viewport().rect().adjusted(0, -200, 0, 200)
        for i in range(self.count()):
            if i not in self.done and self.visualItemRect(self.item(i)).intersects(area):
                page = self.view.doc.pdf[i]
                k = min(118 / page.rect.width, 150 / page.rect.height) * 2
                p = page.get_pixmap(matrix=pymupdf.Matrix(k, k), alpha=False)
                px = QPixmap(236, 300)
                px.fill(Qt.GlobalColor.transparent)
                q = QPainter(px)
                img = QImage(p.samples_mv, p.width, p.height, p.stride, QImage.Format.Format_RGB888)
                x, y = (236 - p.width) // 2, (300 - p.height) // 2
                q.drawImage(x, y, img)
                q.setPen(QColor(C("line")))
                q.drawRect(x, y, p.width - 1, p.height - 1)
                q.end()
                icon = QIcon(px)
                icon.addPixmap(px, QIcon.Mode.Selected)     # or the page at hand would look blue
                self.item(i).setIcon(icon)
                self.done.add(i)
                self.timer.start()
                return

    def dropEvent(self, e):
        picked = sorted(self.row(i) for i in self.selectedItems())
        pos = e.position().toPoint()
        target = self.count()
        it = self.itemAt(pos)
        if it:
            r = self.visualItemRect(it)
            target = self.row(it)
            after = pos.x() > r.center().x()
            if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
                after = not after
            target += after
        rest = [i for i in range(self.count()) if i not in picked]
        at = sum(1 for i in rest if i < target)
        order = rest[:at] + picked + rest[at:]
        e.ignore()
        if order != list(range(self.count())):
            QTimer.singleShot(0, lambda: self.reordered.emit(order))

    def pages(self) -> list:
        return sorted(self.row(i) for i in self.selectedItems()) or [max(0, self.currentRow())]


class ToolArea(QScrollArea):
    """The tool row. In a narrow window the buttons move closer together, then drop their names."""

    level, needs = 0, None

    def _set(self, level):
        self.level = level
        for b in self.widget().findChildren(QToolButton, "tool"):
            b.setProperty("tight", level > 0)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if level == 2 else Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.style().unpolish(b)
            b.style().polish(b)
            b.updateGeometry()
        self.widget().layout().invalidate()
        return self.widget().sizeHint().width()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.needs is None:
            self.needs = [self._set(n) for n in (2, 1, 0)][::-1]
        level = next((n for n in (0, 1) if self.needs[n] <= self.width()), 2)
        if level != self.level:
            self._set(level)
        self.widget().layout().activate()
        super().resizeEvent(e)      # place the row again: it may have just become shorter


class DocView(QWidget):
    """One open document: side panel, suggestions and page area."""

    def __init__(self, win, doc: Document, name: str):
        super().__init__()
        self.win, self.doc, self.name = win, doc, name
        self.id = f"{os.getpid()}-{time.time_ns()}"
        self.canvas = Canvas(doc)
        self.ocr_wanted: set = set()
        self.asked: dict = {}
        split = QSplitter()
        split.setHandleWidth(1)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(split)
        self.side = QTabWidget()
        self.side.setObjectName("side")
        self.side.setMinimumWidth(182)
        self.side.setUsesScrollButtons(False)
        self.thumbs = Thumbs(self)
        self.thumbs.reordered.connect(lambda o: self.canvas.run(self.doc.reorder, o))
        self.thumbs.itemClicked.connect(lambda it: self.canvas.go(self.thumbs.row(it)))
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)
        self.side.addTab(self.thumbs, icon("files"), "")
        self.side.addTab(self._search_panel(), icon("search"), "")
        self.side.addTab(self._outline_panel(), icon("bookmark"), "")
        self.side.addTab(self._history_panel(), icon("history"), "")
        for i, t in enumerate((L("الصفحات: اسحب عشان ترتب", "Pages: drag to reorder"), L("بحث واستبدال", "Find and replace"),
                               L("الفهرس", "Bookmarks"), L("آلة الزمن: ارجع لأي خطوة", "Time machine: return to any step"))):
            self.side.setTabToolTip(i, t)
        self.side.currentChanged.connect(lambda: self.thumbs.timer.start())
        split.addWidget(self.side)
        right = QWidget()
        rc = QVBoxLayout(right)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(0)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        self.banner_row = QHBoxLayout(self.banner)
        self.banner_row.setContentsMargins(14, 6, 8, 6)
        hold = QHBoxLayout()
        hold.setContentsMargins(12, 8, 12, 0)
        hold.addWidget(self.banner)
        rc.addLayout(hold)
        self.banner.hide()
        self.tips: list = []
        rc.addWidget(self.canvas, 1)
        split.addWidget(right)
        split.setSizes([190, 1000])
        split.setStretchFactor(1, 1)
        c = self.canvas
        c.changed.connect(self.after_edit)
        c.message.connect(win.toast.say)
        c.failed.connect(win.report)
        c.needOcr.connect(self.auto_ocr)
        c.snipped.connect(self.read_area)
        c.dropped.connect(win.open_files)
        c.pageChanged.connect(self._page_changed)
        c.zoomChanged.connect(lambda z: win.sync())
        c.toolChanged.connect(lambda t: win.sync())
        self.refresh_side()
        QTimer.singleShot(400, self.look_around)

    # ---- side panel

    def _search_panel(self):
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(10, 10, 10, 10)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText(L("ابحث في الملف", "Find in document"))
        self.find_timer = QTimer(self, singleShot=True, interval=250, timeout=self.search)
        self.find_edit.textChanged.connect(lambda: self.find_timer.start())
        self.find_edit.returnPressed.connect(lambda: self.next_hit(1))
        self.repl_edit = QLineEdit()
        self.repl_edit.setPlaceholderText(L("استبدل بـ…", "Replace with…"))
        self.found = QLabel("")
        self.found.setObjectName("soft")
        self.found.setWordWrap(True)
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.currentRowChanged.connect(self._show_hit)
        b = plain(L("استبدل الكل", "Replace all"), self.replace_all)
        col.addWidget(self.find_edit)
        col.addWidget(self.repl_edit)
        col.addWidget(b)
        col.addWidget(self.found)
        col.addWidget(self.results, 1)
        return w

    def search(self):
        q = self.find_edit.text().strip()
        c = self.canvas
        c.hits, c.hit = [], -1
        self.results.clear()
        self.found.setText("")
        if not q:
            c.viewport().update()
            return
        key = pagetext._fold(q, True)[0]
        self._search_id = token = object()

        def step(n=0):
            if self._search_id is not token:
                return
            end = time.time() + 0.03
            while n < len(self.doc) and time.time() < end and len(c.hits) < 2000:
                for ln in c.lines(n):
                    hay, idx = pagetext._fold(ln.text, True)
                    at = hay.find(key)
                    while at >= 0:
                        a, b = idx[at], idx[at + len(key) - 1] + 1
                        c.hits.append((n, pagetext.merge_spots(ln.spots[a:b])))
                        lo = max(0, a - 24)
                        self.results.addItem(f"{n + 1}  ·  {'…' if lo else ''}{ln.text[lo:b + 30]}")
                        at = hay.find(key, at + len(key))
                n += 1
            if n < len(self.doc) and len(c.hits) < 2000:
                self.found.setText(L(f"بدوّر… صفحة {n}", f"Searching… page {n}"))
                QTimer.singleShot(0, lambda: step(n))
            else:
                k = len(c.hits)
                self.found.setText(L("مفيش نتايج. جرّب جزء من الكلمة.", "Nothing found. Try part of the word.") if not k else L(f"{k} نتيجة", f"{k} results"))
                if k:
                    near = next((i for i, h in enumerate(c.hits) if h[0] >= c.current), 0)
                    self.results.setCurrentRow(near)
            c.viewport().update()
        step()

    def _show_hit(self, i):
        c = self.canvas
        if 0 <= i < len(c.hits):
            c.hit = i
            n, rects = c.hits[i]
            v = c.to_view(n, rects[0])
            if not QRectF(c.viewport().rect()).adjusted(0, 40, 0, -40).contains(v):
                c.go(n, max(0, rects[0].y0 - 160))
            c.viewport().update()

    def next_hit(self, d):
        k = self.results.count()
        if k:
            self.results.setCurrentRow((self.results.currentRow() + d) % k)

    def replace_all(self):
        q, new = self.find_edit.text().strip(), self.repl_edit.text()
        if not q or not self.canvas.hits:
            return
        k = self.canvas.run(self.doc.replace_all, q, new)
        if k is not None and k is not True:
            self.win.toast.say(L(f"اتبدل {k} مرة", f"{k} replaced"))
        elif k:
            self.win.toast.say(L("النص ده جاي من الاسكان. اضغط OCR الأول عشان يتحفظ في الملف", "This text comes from a scan. Run OCR first to store it"))

    def _outline_panel(self):
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(8, 8, 8, 8)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(lambda it: self.canvas.go(it.data(0, Qt.ItemDataRole.UserRole) - 1))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._outline_menu)
        col.addWidget(self.tree, 1)
        col.addWidget(plain(L("ضيف الصفحة دي للفهرس", "Bookmark this page"), self.add_bookmark))
        return w

    def add_bookmark(self):
        sel = self.canvas.selected_text().split("\n")[0][:80]
        v = ask(self, L("علامة في الفهرس", "New bookmark"), [("t", L("الاسم", "Name"), "text", sel or L(f"صفحة {self.canvas.current + 1}", f"Page {self.canvas.current + 1}"))])
        if v and v["t"].strip():
            toc = self.doc.toc()
            at = next((i for i, t in enumerate(toc) if t[2] > self.canvas.current + 1), len(toc))
            toc.insert(at, [1, v["t"].strip(), self.canvas.current + 1])
            self.canvas.run(self.doc.set_toc, toc)

    def _outline_menu(self, pos):
        it = self.tree.itemAt(pos)
        if not it:
            return
        i = it.data(0, Qt.ItemDataRole.UserRole + 1)
        m = QMenu(self)

        def rename():
            toc = self.doc.toc()
            v = ask(self, L("تعديل الاسم", "Rename"), [("t", L("الاسم", "Name"), "text", toc[i][1])])
            if v and v["t"].strip():
                toc[i][1] = v["t"].strip()
                self.canvas.run(self.doc.set_toc, toc)

        def change(d):
            toc = self.doc.toc()
            toc[i][0] = max(1, toc[i][0] + d)
            self.canvas.run(self.doc.set_toc, toc)

        def drop():
            toc = self.doc.toc()
            del toc[i]
            self.canvas.run(self.doc.set_toc, toc)
        m.addAction(L("غيّر الاسم", "Rename"), rename)
        m.addAction(L("خليه فرعي", "Indent"), lambda: change(1))
        m.addAction(L("خليه رئيسي", "Outdent"), lambda: change(-1))
        m.addAction(L("احذفه", "Delete"), drop)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _history_panel(self):
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(8, 8, 8, 8)
        t = QLabel(L("دوس على أي خطوة ترجع لها", "Click any step to return to it"))
        t.setObjectName("soft")
        t.setWordWrap(True)
        self.steps = QListWidget()
        self.steps.itemClicked.connect(lambda it: self._jump(self.steps.row(it)))
        col.addWidget(t)
        col.addWidget(self.steps, 1)
        return w

    def _jump(self, i):
        self.canvas.commit_editor()
        self.doc.jump(i)
        self.canvas.refresh()
        self.after_edit()

    def refresh_side(self):
        self.thumbs.rebuild()
        self.tree.clear()
        stack = [(0, self.tree.invisibleRootItem())]
        for i, (lv, title, page) in enumerate(self.doc.toc()):
            while stack[-1][0] >= lv:
                stack.pop()
            it = QTreeWidgetItem(stack[-1][1], [title])
            it.setData(0, Qt.ItemDataRole.UserRole, page)
            it.setData(0, Qt.ItemDataRole.UserRole + 1, i)
            it.setExpanded(lv < 2)
            stack.append((lv, it))
        labels, at = self.doc.history()
        self.steps.clear()
        self.steps.addItem(QListWidgetItem(icon("file-text"), L("الملف الأصلي", "Original file")))
        for i, x in enumerate(labels, 1):
            it = QListWidgetItem(icon("check" if i <= at else "circle", C("accent") if i <= at else C("soft")), L(*STEP_NAMES.get(x, (x, x))))
            if i > at:
                it.setForeground(QColor(C("soft")))
            self.steps.addItem(it)
        self.steps.setCurrentRow(at)

    def _thumb_menu(self, pos):
        pages = self.thumbs.pages()
        w = self.win
        m = QMenu(self)
        m.addAction(icon("rotate-cw"), L("لف يمين", "Rotate right"), lambda: self.canvas.run(self.doc.rotate, pages, 90))
        m.addAction(icon("rotate-ccw"), L("لف شمال", "Rotate left"), lambda: self.canvas.run(self.doc.rotate, pages, -90))
        m.addAction(icon("copy-plus"), L("كرر", "Duplicate"), lambda: self.canvas.run(self.doc.duplicate, pages))
        m.addAction(icon("file-plus"), L("صفحة فاضية بعدها", "Blank page after"), lambda: self.canvas.run(self.doc.insert_blank, pages[-1] + 1))
        m.addAction(icon("file-up"), L("أدرج ملف بعدها…", "Insert a file after…"), lambda: w.insert_file(pages[-1] + 1))
        m.addAction(icon("file-output"), L("استخرج في ملف جديد…", "Extract to a new file…"), lambda: w.extract(pages))
        m.addSeparator()
        m.addAction(icon("trash-2", C("danger")), L(f"احذف ({len(pages)})", f"Delete ({len(pages)})"), lambda: w.delete_pages(pages))
        m.exec(self.thumbs.viewport().mapToGlobal(pos))

    def _page_changed(self, n):
        self.win.sync()
        if n < self.thumbs.count() and len(self.thumbs.selectedItems()) <= 1:
            self.thumbs.blockSignals(True)
            self.thumbs.setCurrentRow(n)
            self.thumbs.blockSignals(False)

    def after_edit(self):
        self.refresh_side()
        self.win.sync()

    # ---- the assistant: notices things and offers one step at a time

    def tip(self, key: str, text: str, action: str = "", slot=None):
        if not any(t[0] == key for t in self.tips):
            self.tips.append((key, text, action, slot))
            self._show_tip()

    def untip(self, key):
        self.tips = [t for t in self.tips if t[0] != key]
        self._show_tip()

    def _show_tip(self):
        while self.banner_row.count():
            w = self.banner_row.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.banner.setVisible(bool(self.tips))
        if not self.tips:
            return
        key, text, action, slot = self.tips[0]
        ic = QLabel()
        ic.setPixmap(icon("sparkles", C("accent")).pixmap(20, 20))
        t = QLabel(text)
        t.setWordWrap(True)
        self.banner_row.addWidget(ic)
        self.banner_row.addWidget(t, 1)
        if action:
            self.banner_row.addWidget(primary(action, lambda: (self.untip(key), slot())))
        self.banner_row.addWidget(button("x", L("تجاهل", "Dismiss"), lambda: self.untip(key)))

    def look_around(self):
        if self.doc.pdf.is_closed:
            return
        d, n = self.doc, min(len(self.doc), 60)
        blanks, scans = [], 0

        def step(i=0):
            if self.doc.pdf.is_closed:
                return
            end = time.time() + 0.04
            nonlocal scans
            while i < n and i < len(d) and time.time() < end:
                page = d.pdf[i]
                s = smart.scanned(page)
                scans += s
                if len(d) > 1 and smart.blank(page):
                    blanks.append(i)
                i += 1
            if i < n and i < len(d):
                QTimer.singleShot(0, lambda: step(i))
                return
            if scans:
                self.tip("scan", L("الملف ده اسكان، والكلام اللي فيه بيتقرا لوحده وإنت بتتصفح: حدد وانسخ وعدّل عادي. وعشان تمسح وتحرك وتكتب براحتك، فك الكلام عن الورقة.",
                                   "This is a scan. Its text is read as you browse: select, copy and edit it. To erase, move and write freely, take the text apart from the paper."),
                         L("فك الكلام", "Take the text apart"), self.win.take_apart)
                self.tip("clean", L("تحب أعدل ميل الصفحات وأشيل الضل وأبيّض الورق؟", "Straighten the pages, remove shadows and whiten the paper?"),
                         L("نضّف الاسكان", "Clean the scan"), self.win.clean_scan)
            if blanks and d.version == 0 and len(blanks) < len(d):
                self.tip("blank", L(f"فيه صفحات فاضية: {'، '.join(str(b + 1) for b in blanks[:8])}{'…' if len(blanks) > 8 else ''}",
                                    f"{len(blanks)} pages are blank ({', '.join(str(b + 1) for b in blanks[:8])})."),
                         L("احذفهم", "Delete them"), lambda: self.canvas.run(self.doc.delete_pages, blanks))
            if d.path and os.path.exists(d.path) and os.path.getsize(d.path) > 12_000_000:
                self.tip("big", L(f"الملف كبير ({size_text(os.path.getsize(d.path))}). أصغّره عشان يتبعت بسهولة؟",
                                  f"This file is large ({size_text(os.path.getsize(d.path))}). Make it easier to send?"), L("صغّر الملف", "Compress"), self.win.compress)
        step()

    # ---- recognition

    def auto_ocr(self, n):
        if settings().value("auto_ocr", "1") != "1":
            return
        key = ("live", self.id, self.canvas.key(n))
        if key not in self.ocr_wanted:
            self.ocr_wanted.add(key)
            self.win.reader.submit(key, self.doc.pdf[n], front=True)
            self.win.sync()

    def read_area(self, n, rect):
        self.win.toast.say(L("بقرا الكلام…", "Reading…"), 8000)
        self.win.reader.submit(("snip", self.id, n), self.doc.pdf[n], clip=pymupdf.Rect(rect), front=True)

    def recognised(self, key, result, error):
        if key[0] == "live":
            self.ocr_wanted.discard(key)
            if result:
                self.canvas.set_live(key[2], result)
                if self.find_edit.text().strip():
                    self.search()
            elif error != "cancelled":
                self.canvas.live[key[2]] = None      # do not try again and again
        elif key[0] == "snip":
            self.win.toast.hide()
            if error:
                self.win.report(RuntimeError(error))
            else:
                TextDialog(self, [result]).exec()


class Home(QWidget):
    """Start page: what do you want to do?"""

    def __init__(self, win):
        super().__init__()
        self.setObjectName("page")
        self.win = win
        outer = QVBoxLayout(self)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setStyleSheet("QScrollArea, #inner { background: transparent; }")
        inner = QWidget()
        inner.setObjectName("inner")
        area.setWidget(inner)
        outer.addWidget(area)
        self.col = QVBoxLayout(inner)
        self.col.setContentsMargins(60, 40, 60, 30)
        self.col.setSpacing(16)
        head = QHBoxLayout()
        pic = QLabel()
        pic.setPixmap(ui.app_icon().pixmap(72, 72))
        words = QVBoxLayout()
        words.setSpacing(2)
        t = QLabel(L("قلم", "Qalam"))
        t.setObjectName("h1")
        s = QLabel(L("افتح أي PDF وعدّل فيه كأنه ورقة قدامك. كل حاجة بتحصل على جهازك، ومفيش ملف بيتبعت لحد.",
                     "Open any PDF and change it as if it were paper. Everything happens on this computer; nothing is uploaded."))
        s.setObjectName("soft")
        s.setWordWrap(True)
        words.addWidget(t)
        words.addWidget(s)
        words.setAlignment(Qt.AlignmentFlag.AlignTop)
        head.setSpacing(16)
        head.addWidget(pic, 0, Qt.AlignmentFlag.AlignTop)
        head.addLayout(words, 1)
        head.addWidget(plain(L("English", "العربية"), win.switch_language), 0, Qt.AlignmentFlag.AlignTop)
        top = QWidget()
        head.setContentsMargins(0, 0, 0, 10)
        top.setLayout(head)
        top.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.col.addWidget(top)
        big = primary(L("  افتح ملف، أو اسحبه هنا", "  Open a file, or drop it here"), win.open_dialog)
        big.setIcon(icon("folder-open", "#14171f" if ui.dark() else "#ffffff"))
        big.setIconSize(QSize(26, 26))
        big.setMinimumHeight(84)
        big.setStyleSheet("font-size:15pt; border-radius:16px;")
        self.col.addWidget(big)
        grid = QGridLayout()
        grid.setSpacing(12)
        cards = [("scan-text", L("اقرأ اسكان أو صورة", "Read a scan or photo"), L("عربي وإنجليزي، من غير نت", "Arabic and English, offline"), lambda: win.open_dialog(then=win.ocr_document)),
                 ("combine", L("ادمج ملفات", "Combine files"), L("PDF وصور مع بعض", "PDFs and pictures together"), win.merge),
                 ("images", L("صور إلى PDF", "Pictures to PDF"), L("كل صورة في صفحة", "One per page"), win.images_to_pdf),
                 ("signature", L("امضِ على ملف", "Sign a file"), L("ارسم أو من صورة", "Draw, or use a photo"), lambda: win.open_dialog(then=win.sign)),
                 ("shrink", L("صغّر حجم ملف", "Compress a file"), L("عشان يتبعت بسهولة", "Easier to send"), lambda: win.open_dialog(then=win.compress)),
                 ("file-output", L("حوّل لـ Word", "Convert to Word"), L("نص عربي سليم", "Proper Arabic text"), lambda: win.open_dialog(then=win.to_word)),
                 ("shield-check", L("اخفي بيانات حساسة", "Hide private data"), L("أرقام قومية وتليفونات", "IDs, phones, cards"), lambda: win.open_dialog(then=win.privacy)),
                 ("file-plus", L("ملف جديد", "New document"), L("صفحة A4 فاضية", "A blank A4 page"), win.new)]
        for i, (ic, title, sub, slot) in enumerate(cards):
            grid.addWidget(self._card(ic, title, sub, slot), i // 4, i % 4)
        self.col.addLayout(grid)
        self.recent_title = QLabel(L("آخر الملفات", "Recent files"))
        self.recent_title.setObjectName("h2")
        self.col.addWidget(self.recent_title)
        self.recent = QListWidget()
        self.recent.setMinimumHeight(170)
        self.recent.itemClicked.connect(lambda it: win.open_files([it.data(Qt.ItemDataRole.UserRole)]))
        self.col.addWidget(self.recent, 1)
        self.col.addStretch()
        self.setAcceptDrops(True)
        self.setFocusProxy(big)

    @staticmethod
    def _card(ic, title, sub, slot):
        b = QPushButton()
        b.setObjectName("card")
        b.setMinimumHeight(118)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setAccessibleName(title)
        c = QVBoxLayout(b)
        c.setSpacing(3)
        p = QLabel()
        p.setPixmap(icon(ic, C("accent")).pixmap(30, 30))
        t = QLabel(title)
        t.setStyleSheet("font-weight:bold;")
        s = QLabel(sub)
        s.setObjectName("soft")
        for w in (p, t, s):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            c.addWidget(w)
        b.clicked.connect(lambda *_: slot())
        return b

    def refresh(self):
        self.recent.clear()
        for f in self.win.recents():
            it = QListWidgetItem(icon("file-text"), f"\u2068{Path(f).name}\u2069\n\u2068{Path(f).parent}\u2069")
            it.setData(Qt.ItemDataRole.UserRole, f)
            self.recent.addItem(it)
        for w in (self.recent, self.recent_title):
            w.setVisible(self.recent.count() > 0)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.win.open_files([u.toLocalFile() for u in e.mimeData().urls()])


class Window(QMainWindow):
    rebuilt = Signal()

    def __init__(self, reader: Recognizer):
        super().__init__()
        self.reader = reader
        reader.finished.connect(self._recognised)
        self.job: dict | None = None
        self.setWindowTitle(L("قلم", "Qalam"))
        self.setWindowIcon(ui.app_icon())
        self.resize(1280, 820)
        self.toast = None
        self._build()
        self.saver = QTimer(self, interval=45_000, timeout=self.autosave)
        self.saver.start()

    # ------------------------------------------------------------ layout

    def _build(self):
        root = QWidget()
        root.setObjectName("page")
        col = QVBoxLayout(root)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.setCentralWidget(root)
        self.toast = Toast(root)
        bar = QWidget()
        bar.setObjectName("bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(3)
        row.addWidget(button("house", L("الرئيسية", "Home"), self.go_home))
        row.addWidget(button("folder-open", L("افتح (Ctrl+O)", "Open (Ctrl+O)"), self.open_dialog))
        self.b_save = button("save", L("حفظ (Ctrl+S)", "Save (Ctrl+S)"), self.save)
        self.b_undo = button("undo-2", L("تراجع (Ctrl+Z)", "Undo (Ctrl+Z)"), self.undo)
        self.b_redo = button("redo-2", L("إعادة (Ctrl+Y)", "Redo (Ctrl+Y)"), self.redo)
        self.b_print = button("printer", L("طباعة (Ctrl+P)", "Print (Ctrl+P)"), self.print)
        for b in (self.b_save, self.b_undo, self.b_redo, self.b_print):
            row.addWidget(b)
        row.addStretch(1)
        cmd = QPushButton(L("عايز تعمل إيه؟   Ctrl+K", "What would you like to do?   Ctrl+K"))
        cmd.setObjectName("command")
        cmd.setMinimumWidth(320)
        cmd.clicked.connect(self.palette_open)
        row.addWidget(cmd)
        row.addStretch(1)
        self.b_orig = button("eye", L("اضغط باستمرار عشان تشوف الأصل قبل التعديل", "Hold to see the original"), text=L("الأصل", "Original"))
        self.b_orig.pressed.connect(lambda: self.view and self.view.canvas.show_original(True))
        self.b_orig.released.connect(lambda: self.view and self.view.canvas.show_original(False))
        self.b_night = button("contrast", L("قراءة ليلية للصفحات", "Night reading"), self.toggle_night)
        row.addWidget(self.b_orig)
        row.addWidget(self.b_night)
        row.addWidget(button("moon" if not ui.dark() else "sun", L("شكل البرنامج: فاتح أو غامق", "Light or dark look"), self.toggle_dark))
        row.addWidget(button("languages", "English / العربية", self.switch_language))
        col.addWidget(bar)
        col.addWidget(self._tool_row())
        self.stack = QStackedWidget()
        self.home = Home(self)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(lambda _: self.sync())
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.tabs)
        col.addWidget(self.stack, 1)
        col.addWidget(self._status_row())
        self._shortcuts()
        self.setAcceptDrops(True)
        self.home.refresh()
        self.sync()

    def _tool(self, ic, text, tip, slot=None, tool=None, menu=None):
        b = QToolButton()
        b.setObjectName("tool")
        b.setIcon(icon(ic))
        b.setIconSize(QSize(22, 22))
        b.setText(text + (" ▾" if menu else ""))
        b.setToolTip(f"{text}: {tip}" if tip else text)
        b.setAccessibleName(text)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if tool:
            b.setCheckable(True)
            self.tool_buttons[tool] = b
            b.clicked.connect(lambda *_: self.use_tool(tool))
        elif menu:
            m = QMenu(b)
            for e in menu:
                if e is None:
                    m.addSeparator()
                else:
                    m.addAction(icon(e[0]), e[1], e[2])
            b.setMenu(m)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        else:
            b.clicked.connect(lambda *_: slot())
        return b

    def _tool_row(self):
        self.tool_buttons: dict = {}
        w = QWidget()
        w.setObjectName("toolrow")
        row = QHBoxLayout(w)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(2)
        t, u = self._tool, self.use_tool

        def sep():
            f = QFrame()
            f.setFixedSize(1, 38)
            f.setStyleSheet(f"background:{C('line')};")
            row.addSpacing(5)
            row.addWidget(f)
            row.addSpacing(5)
        row.addWidget(t("mouse-pointer-2", L("المؤشر الذكي", "Pointer"), L("دوس على كلمة تحددها، دبل كليك تعدّلها، اسحب على كذا كلمة، ودوس على صورة تمسكها",
                                                                                      "Click a word to select it, double-click to edit it, drag over several, click a picture to hold it"), tool="smart"))
        sep()
        row.addWidget(t("type", L("نص", "Text"), L("اكتب في أي مكان", "Write anywhere"), tool="text"))
        row.addWidget(t("image", L("صورة", "Picture"), L("حط صورة، أو الصقها بـ Ctrl+V", "Add a picture, or paste with Ctrl+V"), self.add_picture))
        row.addWidget(t("grid-2x2-plus", L("جدول", "Table"), "", menu=[
            ("grid-2x2-plus", L("ارسم جدول جديد…", "Draw a new table…"), lambda: u("new_table")),
            ("table", L("انسخ جدول لـ Excel", "Copy a table to Excel"), lambda: u("table"))]))
        row.addWidget(t("signature", L("توقيع", "Sign"), L("ارسم توقيعك أو خده من صورة", "Draw a signature or take it from a photo"), self.sign))
        row.addWidget(t("stamp", L("ختم", "Stamp"), "", menu=[
            ("stamp", L("معتمد", "APPROVED"), lambda: self.stamp(L("معتمد", "APPROVED"), "#2f7d46")),
            ("stamp", L("مدفوع", "PAID"), lambda: self.stamp(L("مدفوع", "PAID"), "#23408e")),
            ("stamp", L("سري", "CONFIDENTIAL"), lambda: self.stamp(L("سري", "CONFIDENTIAL"), "#b3372b")),
            ("stamp", L("مسودة", "DRAFT"), lambda: self.stamp(L("مسودة", "DRAFT"), "#6d6a63")),
            ("stamp", L("صورة طبق الأصل", "TRUE COPY"), lambda: self.stamp(L("صورة طبق الأصل", "TRUE COPY"), "#23408e")),
            ("type", L("اكتب ختمك…", "Your own…"), self.own_stamp)]))
        sep()
        row.addWidget(t("highlighter", L("تظليل", "Highlight"), L("اسحب على الكلام", "Drag over text"), tool="highlight"))
        row.addWidget(t("pencil", L("قلم", "Pen"), L("ارسم بحرية", "Draw freely"), tool="pen"))
        row.addWidget(t("square", L("أشكال", "Shapes"), "", menu=[
            ("square", L("مستطيل", "Rectangle"), lambda: u("rect")), ("circle", L("دايرة", "Ellipse"), lambda: u("ellipse")),
            ("arrow-up-right", L("سهم", "Arrow"), lambda: u("arrow")), ("minus", L("خط", "Line"), lambda: u("line")), None,
            ("droplet", L("لون القلم والأشكال وسمكها…", "Pen and shape colour, width…"), self.pen_options)]))
        row.addWidget(t("sticky-note", L("ملاحظة", "Note"), L("دوس على المكان", "Click a spot"), tool="note"))
        row.addWidget(t("eraser", L("ممحاة", "Eraser"), L("بتمسح اللي تحتها بس، ولحد نقطة جوه البيكسل: في الاسكان والصور والكلام والرسم",
                                                                          "Rubs out just what is under it, down to a dot inside a pixel: scans, pictures, text, drawings"), tool="eraser"))
        sep()
        row.addWidget(t("eye-off", L("إخفاء", "Hide"), "", menu=[
            ("shield-check", L("دوّر على بيانات حساسة واخفيها…", "Find and hide private data…"), self.privacy),
            ("square", L("إخفاء نهائي لمنطقة (أسود)", "Redact an area (black)"), lambda: u("redact")),
            ("paint-bucket", L("غطّي بلون الورقة", "Cover with the paper colour"), lambda: u("whiteout"))]))
        row.addWidget(t("scan-text", "OCR", "", menu=[
            ("scan-text", L("اقرأ الملف كله وخليه قابل للبحث…", "Read the whole document, make it searchable…"), self.ocr_document),
            ("scan", L("اقرأ منطقة وانسخها", "Read an area"), lambda: u("snip")), None,
            ("layers", L("فك الكلام عن الورقة: امسح وحرّك واكتب…", "Take the text apart: erase, move, write…"), self.take_apart),
            ("file", L("سيب الورقة بس، من غير كلام…", "Keep the paper only, without text…"), lambda: self.take_apart(bare=True)),
            ("square", L("أظهر أو اخفي مربعات الكلام", "Show or hide the frames of words"), lambda: self.go(lambda v: v.canvas.show_frames())), None,
            ("wand-sparkles", L("نضّف الاسكان: ميل وضل وورق أصفر", "Clean the scan: tilt, shadows, yellow paper"), self.clean_scan)]))
        row.addWidget(t("files", L("الصفحات", "Pages"), "", menu=[
            ("file-plus", L("صفحة فاضية", "Blank page"), lambda: self.go(lambda v: v.canvas.run(v.doc.insert_blank, v.canvas.current + 1))),
            ("file-up", L("أدرج ملف…", "Insert a file…"), lambda: self.go(lambda v: self.insert_file(v.canvas.current + 1))),
            ("rotate-cw", L("لف الصفحة", "Rotate page"), lambda: self.go(lambda v: v.canvas.run(v.doc.rotate, [v.canvas.current], 90))),
            ("trash-2", L("احذف الصفحة", "Delete page"), lambda: self.go(lambda v: self.delete_pages([v.canvas.current]))),
            ("crop", L("قص هوامش الصفحة", "Crop page"), lambda: u("crop")), None,
            ("combine", L("ادمج ملفات…", "Combine files…"), self.merge), ("scissors", L("قسّم الملف…", "Split…"), self.split),
            ("file-output", L("استخرج صفحات…", "Extract pages…"), lambda: self.extract(None)),
            ("maximize", L("غيّر مقاس الورق…", "Change paper size…"), self.resize_pages),
            ("grid-2x2", L("كذا صفحة في الورقة…", "Several pages per sheet…"), self.n_up),
            ("arrow-up-down", L("اعكس ترتيب الصفحات", "Reverse page order"), lambda: self.go(lambda v: v.canvas.run(v.doc.reorder, list(range(len(v.doc)))[::-1])))]))
        row.addWidget(t("layers", L("أدوات", "Tools"), "", menu=[
            ("hash", L("أرقام صفحات ورأس وتذييل…", "Page numbers, header, footer…"), self.header_footer),
            ("droplet", L("علامة مائية…", "Watermark…"), self.watermark), ("paint-bucket", L("لون الخلفية…", "Page background…"), self.background),
            ("link", L("رابط", "Link"), lambda: u("link")), None,
            ("text-cursor-input", L("خانة كتابة", "Text field"), lambda: u("field_text")),
            ("square-check", L("خانة اختيار ✓", "Check box"), lambda: u("field_checkbox")),
            ("list", L("قائمة اختيارات", "Drop-down list"), lambda: u("field_combo")),
            ("badge-check", L("ثبّت النماذج والعلامات في الصفحة", "Flatten forms and marks"), lambda: self.go(lambda v: v.canvas.run(v.doc.flatten))), None,
            ("lock", L("كلمة سر وصلاحيات…", "Password and permissions…"), self.protect), ("lock-open", L("شيل الحماية", "Remove protection"), self.unprotect),
            ("paperclip", L("المرفقات…", "Attachments…"), self.attachments), ("info", L("بيانات الملف…", "Properties…"), self.properties),
            ("shield", L("امسح البيانات المخفية", "Remove hidden data"), lambda: self.go(lambda v: v.canvas.run(v.doc.sanitize) and self.toast.say(L("اتمسحت", "Done")))),
            ("shrink", L("صغّر حجم الملف…", "Compress…"), self.compress)]))
        row.addWidget(t("file-down", L("تصدير", "Export"), "", menu=[
            ("file-down", L("حفظ باسم…", "Save as…"), self.save_as), ("file-output", L("Word قابل للتعديل…", "Editable Word…"), self.to_word),
            ("file-image", L("صور…", "Pictures…"), self.to_images), ("file-text", L("نص…", "Text…"), self.to_text)]))
        row.addStretch()
        area = ToolArea()
        area.setObjectName("toolrow")
        area.setWidget(w)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setFixedHeight(w.sizeHint().height() + 4)
        self.tool_area = area
        return area

    def _status_row(self):
        w = QWidget()
        w.setObjectName("bar")
        row = QHBoxLayout(w)
        row.setContentsMargins(12, 3, 12, 3)
        self.status = QLabel("")
        self.status.setObjectName("soft")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.b_stop = button("x", L("وقّف", "Stop"), self.cancel_job)
        row.addWidget(self.status)
        row.addWidget(self.progress)
        row.addWidget(self.b_stop)
        self.progress.hide()
        self.b_stop.hide()
        row.addStretch()
        self.nav = QWidget()
        n = QHBoxLayout(self.nav)
        n.setContentsMargins(0, 0, 0, 0)
        n.setSpacing(2)
        fwd, back = ("chevron-left", "chevron-right") if ui.lang() == "ar" else ("chevron-right", "chevron-left")
        n.addWidget(button(back, L("الصفحة السابقة", "Previous page"), lambda: self.go(lambda v: v.canvas.go(v.canvas.current - 1)), size=16))
        self.page_edit = QLineEdit()
        self.page_edit.setFixedWidth(54)
        self.page_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_edit.setAccessibleName(L("رقم الصفحة", "Page number"))
        self.page_edit.returnPressed.connect(self._typed_page)
        self.page_total = QLabel("")
        n.addWidget(self.page_edit)
        n.addWidget(self.page_total)
        n.addWidget(button(fwd, L("الصفحة التالية", "Next page"), lambda: self.go(lambda v: v.canvas.go(v.canvas.current + 1)), size=16))
        n.addSpacing(16)
        n.addWidget(button("zoom-out", L("تصغير (Ctrl+-)", "Zoom out (Ctrl+-)"), lambda: self.go(lambda v: v.canvas.step_zoom(-1)), size=16))
        self.zoom_label = QToolButton()
        self.zoom_label.setToolTip(L("مقاس العرض", "Zoom"))
        m = QMenu(self.zoom_label)
        m.addAction(L("بعرض الشاشة", "Fit width"), lambda: self.go(lambda v: v.canvas.set_fit("width")))
        m.addAction(L("الصفحة كلها", "Whole page"), lambda: self.go(lambda v: v.canvas.set_fit("page")))
        for z in (50, 100, 150, 200, 400, 800, 1600, 3200, 6400, 12800, 25600, 51200, 102400):
            m.addAction(f"{z}%", lambda z=z: self.go(lambda v: v.canvas.set_zoom(z / 100)))
        self.zoom_label.setMenu(m)
        self.zoom_label.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        n.addWidget(self.zoom_label)
        n.addWidget(button("zoom-in", L("تكبير (Ctrl++)", "Zoom in (Ctrl++)"), lambda: self.go(lambda v: v.canvas.step_zoom(1)), size=16))
        self.nav.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        row.addWidget(self.nav)
        w.setMinimumHeight(38)
        self.status_row = w
        return w

    def _shortcuts(self):
        def key(seq, slot):
            QShortcut(QKeySequence(seq), self.centralWidget(), activated=slot)
        for seq, slot in (("Ctrl+O", self.open_dialog), ("Ctrl+S", self.save), ("Ctrl+Shift+S", self.save_as), ("Ctrl+Z", self.undo),
                          ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo), ("Ctrl+P", self.print), ("Ctrl+K", self.palette_open),
                          ("Ctrl+F", self.find), ("Ctrl+H", self.find), ("Ctrl+N", self.new), ("Ctrl+W", lambda: self.view and self.close_tab(self.tabs.currentIndex())),
                          ("F3", lambda: self.view and self.view.next_hit(1)), ("Shift+F3", lambda: self.view and self.view.next_hit(-1)),
                          ("Ctrl+=", lambda: self.view and self.view.canvas.step_zoom(1)),
                          ("Ctrl++", lambda: self.view and self.view.canvas.step_zoom(1)),
                          ("Ctrl+-", lambda: self.view and self.view.canvas.step_zoom(-1)),
                          ("Ctrl+0", lambda: self.view and self.view.canvas.set_fit("width"))):
            key(seq, slot)

    # ------------------------------------------------------------ state

    @property
    def view(self) -> DocView | None:
        return self.tabs.currentWidget() if self.stack.currentWidget() is self.tabs else None

    def views(self) -> list:
        return [v for v in (self.tabs.widget(i) for i in range(self.tabs.count())) if v is not None]

    def go(self, f):
        """Do something with the open document, or say that there is none."""
        if self.view:
            return f(self.view)
        self.toast.say(L("افتح ملف الأول", "Open a file first"))

    def sync(self):
        if not hasattr(self, "nav"):
            return
        v = self.view
        for b in (self.b_save, self.b_undo, self.b_redo, self.b_print, self.b_orig, self.b_night):
            b.setEnabled(bool(v))
        self.nav.setVisible(bool(v))
        self.tool_area.setVisible(bool(v))
        for i, w in enumerate(self.views()):
            self.tabs.setTabText(i, ("● " if w.doc.dirty else "") + w.name)
        if v:
            c = v.canvas
            self.b_undo.setEnabled(bool(v.doc.undo_label))
            self.b_redo.setEnabled(bool(v.doc.redo_label))
            self.b_orig.setEnabled(v.doc.history()[1] > 0)
            for name, b in self.tool_buttons.items():
                b.setChecked(c.tool == name)
            if not self.page_edit.hasFocus():
                self.page_edit.setText(str(c.current + 1))
            self.page_total.setText(f"/ {len(v.doc)}")
            self.zoom_label.setText(f"{round(c.zoom * 100)}%")
            self.setWindowTitle(f"{v.name} - {L('قلم', 'Qalam')}")
            if not self.job:
                self.status.setText(L("بقرا كلام الصفحة…", "Reading this page…") if v.ocr_wanted else "")
        else:
            self.setWindowTitle(L("قلم", "Qalam"))
            if not self.job:
                self.status.setText("")

    def report(self, e: Exception):
        """Errors in words a person can act on; details go to the log."""
        if isinstance(e, Restricted):
            v = self.view
            r = ask(self, L("الملف ده محمي من التعديل", "This file is protected"), [("pw", L("كلمة سر المالك", "Owner password"), "password", "")],
                    L("افتح الحماية", "Unlock"), L("صاحب الملف قفل التعديل. اكتب كلمة سر المالك عشان تقدر تعدّل.", "Its author does not allow changes. Enter the owner password to edit it."))
            if r and v and v.doc.path:
                try:
                    d = Document.open(v.doc.path, r["pw"])
                    ok = not d.readonly
                    d.close()
                except Exception:
                    ok = False
                if ok:
                    v.doc.readonly = False
                    v.doc.security["owner"] = r["pw"]
                    self.toast.say(L("تقدر تعدّل دلوقتي", "You can edit it now"))
                else:
                    self.toast.say(L("كلمة السر مش صح", "Wrong password"))
            return
        if isinstance(e, NoRoom):
            if str(e) == "column":
                tell(self, L("مفيش مكان لعمود زيادة", "No room for another column"),
                     L("الجدول واخد عرض الصفحة، وأعمدته مليانة ومينفعش تضيق أكتر. احذف عمود، أو كبّر الصفحة من «الصفحات» ← «غيّر مقاس الورق».",
                       "The table takes the whole width of the page and its columns are full. Delete a column, or enlarge the page with Pages → Change paper size."))
            else:
                tell(self, L("مفيش مكان لصف زيادة", "No room for another row"),
                     L("الصفحة مفيهاش مساحة فاضية تحت الجدول. امسح حاجة من تحته، أو كبّر الصفحة من «الصفحات» ← «غيّر مقاس الورق».",
                       "There is no empty space left under the table. Remove something below it, or enlarge the page with Pages → Change paper size."))
            return
        if isinstance(e, Crooked):
            tell(self, L("الجدول ده مايل في الصورة", "This table leans in its picture"),
                 L("تقدر تعدّل أي خانة فيه عادي. بس عشان تضيف أو تحذف صف أو عمود لازم الصورة تتعدل الأول: من OCR اختار «نضّف الاسكان».",
                   "Any cell can be edited as it is. To add or delete rows or columns, straighten the picture first: OCR → Clean the scan."))
            return
        log("".join(traceback.format_exception(e)))
        tell(self, L("محصلش اللي طلبته", "That did not work"),
             L("الملف رجع زي ما كان ومفيش حاجة ضاعت.\n\nالتفاصيل: ", "The document is as it was before; nothing is lost.\n\nDetails: ") + (str(e) or type(e).__name__))

    # ------------------------------------------------------------ opening and saving

    def recents(self) -> list:
        r = settings().value("recent", []) or []
        r = [r] if isinstance(r, str) else r
        return [f for f in r if os.path.exists(f)][:12]

    def remember(self, path):
        r = [path] + [f for f in self.recents() if f != path]
        settings().setValue("recent", r[:12])
        self.home.refresh()

    def go_home(self):
        self.home.refresh()
        self.stack.setCurrentWidget(self.home if self.view or not self.tabs.count() else self.tabs)
        self.sync()

    def open_dialog(self, then=None):
        fs = QFileDialog.getOpenFileNames(self, L("افتح ملف", "Open"), settings().value("folder", ""), "PDF " + L("وصور", "and pictures") + " " + OPENABLE)[0]
        if fs:
            settings().setValue("folder", str(Path(fs[0]).parent))
            if self.open_files(fs) and then:
                QTimer.singleShot(200, then)

    def open_files(self, files: list) -> bool:
        opened = False
        for f in files:
            for i, v in enumerate(self.views()):
                if v.doc.path and os.path.exists(f) and os.path.samefile(v.doc.path, f):
                    self.tabs.setCurrentIndex(i)
                    self.stack.setCurrentWidget(self.tabs)
                    opened = True
                    break
            else:
                d = self._load(f)
                if d:
                    self.show_doc(d, Path(f).name if d.path else Path(f).stem + ".pdf")
                    self.remember(os.path.abspath(f))
                    opened = True
        return opened

    def _load(self, f) -> Document | None:
        pw, note = "", ""
        while True:
            try:
                return Document.open(f, pw)
            except PasswordNeeded:
                v = ask(self, L("الملف عليه كلمة سر", "Password needed"), [("pw", L("كلمة السر", "Password"), "password", "")], L("افتح", "Open"),
                        note or Path(f).name)
                if not v:
                    return None
                pw, note = v["pw"], L("كلمة السر مش صح، جرّب تاني.", "Wrong password, try again.")
            except Exception as e:
                log("".join(traceback.format_exception(e)))
                tell(self, L("مقدرتش أفتح الملف", "Could not open the file"),
                     f"{Path(f).name}\n\n" + L("ممكن يكون الملف تالف، أو نوعه مش مدعوم.", "It may be damaged or of an unsupported type."))
                return None

    def show_doc(self, d: Document, name: str) -> DocView:
        v = DocView(self, d, name)
        v.lock = QLockFile(str(self._recovery() / f"{v.id}.lock"))
        v.lock.setStaleLockTime(0)
        v.lock.tryLock(10)
        self.tabs.setCurrentIndex(self.tabs.addTab(v, name))
        self.stack.setCurrentWidget(self.tabs)
        self.sync()
        v.canvas.setFocus()
        return v

    def new(self):
        self.show_doc(Document.blank(1), L("ملف جديد.pdf", "New document.pdf"))

    def save(self) -> bool:
        v = self.view
        if not v:
            return False
        v.canvas.commit_editor()
        if not v.doc.path or not v.doc.path.lower().endswith(".pdf"):
            return self.save_as()
        return self._write(v, v.doc.path)

    def save_as(self) -> bool:
        v = self.view
        if not v:
            return bool(self.go(lambda v: None))
        v.canvas.commit_editor()
        start = v.doc.path or str(Path(settings().value("folder", "")) / v.name)
        f = QFileDialog.getSaveFileName(self, L("حفظ باسم", "Save as"), str(Path(start).with_suffix(".pdf")), "PDF (*.pdf)")[0]
        if not f:
            return False
        if not f.lower().endswith(".pdf"):
            f += ".pdf"
        if self._write(v, f):
            v.name = Path(f).name
            self.remember(os.path.abspath(f))
            self.sync()
            return True
        return False

    def _write(self, v, f) -> bool:
        try:
            with ui.busy():
                v.doc.save(f)
        except PermissionError:
            tell(self, L("مقدرتش أحفظ", "Could not save"), L("الملف مفتوح في برنامج تاني، أو الفولدر مش مسموح بالكتابة فيه. اقفله أو احفظ باسم تاني.",
                                                             "The file is open in another program, or the folder is read-only. Close it or save under another name."))
            return False
        except Exception as e:
            self.report(e)
            return False
        self._forget_recovery(v)
        self.toast.say(L("اتحفظ", "Saved"))
        self.sync()
        return True

    def close_tab(self, i) -> bool:
        v = self.tabs.widget(i)
        v.canvas.commit_editor()
        if v.doc.dirty:
            self.tabs.setCurrentIndex(i)
            self.stack.setCurrentWidget(self.tabs)
            a = self._ask_save(v)
            if a == "cancel" or a == "save" and not self.save():
                return False
        self.reader.drop(lambda k: k[1] == v.id)
        if self.job and self.job["view"] is v:
            self.cancel_job()
        self._forget_recovery(v)
        v.lock.unlock()
        self.tabs.removeTab(i)
        v.doc.close()
        v.deleteLater()
        if not self.tabs.count():
            self.stack.setCurrentWidget(self.home)
            self.home.refresh()
        self.sync()
        return True

    def _ask_save(self, v) -> str:
        f = ui.Form(self, L("تحفظ التعديلات؟", "Save your changes?"), [], L("احفظ", "Save"), v.name)
        res = {"a": "cancel"}
        drop = plain(L("اقفل من غير حفظ", "Close without saving"), lambda: (res.update(a="drop"), f.reject()))
        f.layout().insertWidget(f.layout().count() - 1, drop)
        if f.exec():
            return "save"
        return res["a"]

    def closeEvent(self, e):
        while self.tabs.count():
            if not self.close_tab(self.tabs.count() - 1):
                e.ignore()
                return
        settings().setValue("geometry", self.saveGeometry())
        self.reader.stop()
        e.accept()

    # ---- recovery after a crash or power cut

    @staticmethod
    def _recovery() -> Path:
        d = ui.data_dir() / "recovery"
        d.mkdir(exist_ok=True)
        return d

    def autosave(self):
        for v in self.views():
            if v.doc.dirty and getattr(v, "auto_version", None) != v.doc.version:
                with contextlib.suppress(Exception):
                    f = self._recovery() / f"{v.id}.pdf"
                    tmp = f.with_suffix(".part")
                    tmp.write_bytes(v.doc.pdf.tobytes())
                    os.replace(tmp, f)
                    f.with_suffix(".name").write_text(v.name, "utf-8")
                    v.auto_version = v.doc.version

    def _forget_recovery(self, v):
        for ext in (".pdf", ".name", ".part"):
            (self._recovery() / f"{v.id}{ext}").unlink(missing_ok=True)

    def offer_recovery(self):
        for f in self._recovery().glob("*.pdf"):
            lock = QLockFile(str(f.with_suffix(".lock")))
            lock.setStaleLockTime(0)
            if not lock.tryLock(10):
                continue        # still open in another window
            name = f.with_suffix(".name").read_text("utf-8") if f.with_suffix(".name").exists() else "document.pdf"
            if confirm(self, L("فيه شغل متحفظش", "Unsaved work found"),
                       L(f"البرنامج اتقفل فجأة وفيه تعديلات على «{name}». ترجّعها؟", f"The program closed unexpectedly with changes to “{name}”. Restore them?"), L("رجّعها", "Restore")):
                with contextlib.suppress(Exception):
                    d = Document(pymupdf.open("pdf", f.read_bytes()))
                    d.dirty = True
                    self.show_doc(d, name)
            lock.unlock()
            for ext in (".pdf", ".name", ".part"):
                f.with_suffix(ext).unlink(missing_ok=True)

    # ------------------------------------------------------------ look and language

    def switch_language(self):
        settings().setValue("lang", "en" if ui.lang() == "ar" else "ar")
        self.rebuild()

    def toggle_dark(self):
        settings().setValue("dark", "0" if ui.dark() else "1")
        self.rebuild()

    def rebuild(self):
        """Recreate the interface around the documents that are open."""
        old = [(v.doc, v.name, v.canvas.live, v.canvas.current, v.lock, v.id) for v in self.views()]
        at = self.tabs.currentIndex()
        home = self.view is None
        for v in self.views():
            v.canvas.commit_editor()
        ui.apply_theme(QApplication.instance())
        self._build()
        for doc, name, live, cur, lock, vid in old:
            v = DocView(self, doc, name)
            v.lock, v.id = lock, vid
            v.canvas.live = live
            self.tabs.addTab(v, name)
            QTimer.singleShot(0, lambda v=v, cur=cur: v.canvas.go(cur))
        if old:
            self.tabs.setCurrentIndex(at)
            if not home:
                self.stack.setCurrentWidget(self.tabs)
        self.sync()

    def toggle_night(self):
        def f(v):
            v.canvas.night = not v.canvas.night
            v.canvas.viewport().update()
            v.canvas.timer.start()
        self.go(f)

    # ------------------------------------------------------------ everyday commands

    def use_tool(self, name):
        self.go(lambda v: v.canvas.set_tool(name))
        hints = {"text": L("دوس أو ارسم مربع في مكان الكتابة", "Click, or drag a box, where you want to write"),
                 "redact": L("ارسم مربع على اللي عايز تخفيه. Esc للخروج", "Drag over what should disappear. Esc to finish"),
                 "whiteout": L("ارسم مربع على اللي عايز تغطيه. Esc للخروج", "Drag over what to cover. Esc to finish"),
                 "eraser": L("امسح باللي قدامك. كبّر بـ Ctrl وبكرة الماوس، أو «البيكسلز» فوق. «حر» بيمسح حتى جوه البيكسل. Esc للخروج",
                             "Rub over it. Ctrl and the wheel go closer, or “Pixels” above. “Free” goes even inside a pixel. Esc to finish"),
                 "highlight": L("اسحب على الكلام. Esc للخروج", "Drag over text. Esc to finish"), "pen": L("ارسم. Esc للخروج", "Draw. Esc to finish"),
                 "snip": L("ارسم مربع حوالين الكلام", "Drag a box around the text"), "table": L("ارسم مربع حوالين الجدول", "Drag a box around the table"),
                 "new_table": L("ارسم مكان الجدول على الصفحة", "Drag where the table goes"),
                 "crop": L("ارسم الجزء اللي هيفضل من الصفحة", "Drag over the part to keep"), "link": L("ارسم مكان الرابط", "Drag where the link goes")}
        if self.view and name in hints:
            self.toast.say(hints[name])

    def _step(self, which):
        def f(v):
            if v.canvas.editor:
                v.canvas.cancel_editor()
                return
            if getattr(v.doc, which)():
                v.canvas.refresh()
                v.after_edit()
        self.go(f)

    def undo(self):
        self._step("undo")

    def redo(self):
        self._step("redo")

    def _typed_page(self):
        with contextlib.suppress(ValueError):
            self.view.canvas.go(int(self.page_edit.text()) - 1)
        self.view.canvas.setFocus()

    def find(self):
        def f(v):
            v.side.setCurrentIndex(1)
            sel = v.canvas.selected_text()
            if sel and "\n" not in sel:
                v.find_edit.setText(sel)
            v.find_edit.setFocus()
            v.find_edit.selectAll()
        self.go(f)

    def add_picture(self):
        def f(v):
            p = QFileDialog.getOpenFileName(self, "", settings().value("folder", ""), L("صور", "Pictures") + " (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.gif)")[0]
            if p:
                from .document import _image_stream
                try:
                    v.canvas.place_picture(_image_stream(p))
                except Exception as e:
                    self.report(e)
        self.go(f)

    def sign(self):
        def f(v):
            d = SignatureDialog(self)
            if d.exec() and d.result_png:
                v.canvas.place_picture(d.result_png, 150)
        self.go(f)

    def stamp(self, text, color, dated=True):
        self.go(lambda v: v.canvas.place_picture(stamp_png(text, color, dated), 150))

    def own_stamp(self):
        v = ask(self, L("ختم", "Stamp"), [("t", L("الكلام", "Text"), "text", ""), ("c", L("اللون", "Colour"), "color", "#b3372b"), ("d", L("حط تاريخ النهاردة", "Add today's date"), "check", True)])
        if v and v["t"].strip():
            self.stamp(v["t"].strip(), "#%02x%02x%02x" % tuple(int(x * 255) for x in v["c"]), v["d"])

    def pen_options(self):
        def f(v):
            c = v.canvas
            r = ask(self, L("القلم والأشكال", "Pen and shapes"), [("c", L("اللون", "Colour"), "color", "#%02x%02x%02x" % tuple(int(x * 255) for x in c.pen_color)),
                                                                  ("w", L("السمك", "Width"), "float", c.pen_width, (0.5, 30))])
            if r:
                c.pen_color, c.pen_width = r["c"], r["w"]
        self.go(f)

    # ------------------------------------------------------------ pages

    def _bad_pages(self, v):
        def check(r):
            try:
                if not parse_pages(r["pages"], len(v.doc)):
                    raise ValueError
            except ValueError:
                return L(f"اكتب أرقام بين 1 و {len(v.doc)}، مثلًا: 1-3, 7", f"Use numbers from 1 to {len(v.doc)}, e.g. 1-3, 7")
        return check

    def _ask_pages(self, v, title, fields, ok="", note=""):
        r = ask(self, title, fields + [("pages", L("الصفحات", "Pages"), "pages", "")], ok, note, self._bad_pages(v))
        if r:
            r["pages"] = parse_pages(r["pages"], len(v.doc))
        return r

    def delete_pages(self, pages):
        def f(v):
            if len(pages) >= len(v.doc):
                self.toast.say(L("لازم تفضل صفحة واحدة على الأقل", "At least one page has to stay"))
            else:
                v.canvas.run(v.doc.delete_pages, pages)
                self.toast.say(L("اتحذفت. Ctrl+Z يرجعها", "Deleted. Ctrl+Z brings them back"))
        self.go(f)

    def insert_file(self, at):
        def f(v):
            fs = QFileDialog.getOpenFileNames(self, "", settings().value("folder", ""), "PDF " + L("وصور", "and pictures") + " " + OPENABLE)[0]

            def put():
                with v.doc.edit("insert file"):
                    k = at
                    for x in fs:
                        before = len(v.doc)
                        v.doc.insert_file(x, k)
                        k += len(v.doc) - before
            if fs:
                v.canvas.run(put)
                v.canvas.go(at)
        self.go(f)

    def extract(self, pages):
        def f(v):
            ps = pages
            if ps is None:
                r = self._ask_pages(v, L("استخراج صفحات", "Extract pages"), [])
                if not r:
                    return
                ps = r["pages"]
            out = self._target(v, "_" + L("جزء", "part"), "pdf")
            if out and self._try(v.doc.extract, ps, out):
                self._offer(out)
        self.go(f)

    def split(self):
        def f(v):
            r = ask(self, L("تقسيم الملف", "Split"), [("how", L("الطريقة", "How"), "choice", "n", [
                ("n", L("كل عدد معين من الصفحات", "Every so many pages")), ("toc", L("حسب الفهرس الرئيسي", "At main bookmarks")),
                ("ranges", L("نطاقات أحددها", "Ranges I type"))]), ("n", L("عدد الصفحات", "Pages in each"), "int", 1, (1, 9999)),
                ("ranges", L("النطاقات، مفصولة بـ ;", "Ranges, separated by ;"), "text", "")],
                validate=lambda r: self._split_groups(v, r) if isinstance(self._split_groups(v, r), str) else None)
            if r:
                folder = QFileDialog.getExistingDirectory(self, L("احفظ الملفات في", "Save files in"), settings().value("folder", ""))
                if folder:
                    made = self._try(v.doc.split, self._split_groups(v, r), folder, Path(v.name).stem)
                    if made:
                        self.toast.say(L(f"اتعمل {len(made)} ملف", f"{len(made)} files made"))
        self.go(f)

    @staticmethod
    def _split_groups(v, r):
        total = len(v.doc)
        if r["how"] == "n":
            return [list(range(i, min(total, i + r["n"]))) for i in range(0, total, r["n"])]
        if r["how"] == "toc":
            starts = sorted({p - 1 for lv, _, p in v.doc.toc() if lv == 1 and p > 0} | {0})
            if len(starts) < 2:
                return L("الملف مفيهوش فهرس كفاية للتقسيم", "There are not enough bookmarks to split at")
            return [list(range(a, b)) for a, b in zip(starts, starts[1:] + [total])]
        try:
            g = [parse_pages(x, total) for x in r["ranges"].split(";") if x.strip()]
            return g or L("اكتب نطاقات، مثلًا: 1-3; 4-10", "Type ranges, e.g. 1-3; 4-10")
        except ValueError:
            return L(f"الأرقام لازم تكون بين 1 و {total}", f"Numbers must be from 1 to {total}")

    def merge(self, files=()):
        d = MergeDialog(self, files or [])
        if not d.exec():
            return
        out = Document.blank(0)
        bad = []
        with ui.busy():
            for f in d.files():
                src = self._load(f)
                if not src:
                    bad.append(Path(f).name)
                    continue
                base = len(out.pdf)
                toc = [[lv + 1, t, p + base] for lv, t, p in src.toc()]
                out.pdf.insert_pdf(src.pdf)
                out.merged = getattr(out, "merged", []) + [[1, Path(f).stem, base + 1]] + toc
                src.close()
        if len(out.pdf):
            with contextlib.suppress(Exception):
                out.pdf.set_toc(out.merged)
            out.dirty = True
            self.show_doc(out, L("ملف مدموج.pdf", "Combined.pdf"))
            self.toast.say(L("اتدمجوا. احفظ الملف لما يعجبك", "Combined. Save it when you are happy") if not bad else L("ملفات متفتحتش: ", "Not opened: ") + ", ".join(bad), 5000)

    def images_to_pdf(self):
        fs = QFileDialog.getOpenFileNames(self, "", settings().value("folder", ""), L("صور", "Pictures") + " (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.gif)")[0]
        if not fs:
            return
        r = ask(self, L("صور إلى PDF", "Pictures to PDF"), [("size", L("مقاس الصفحة", "Page size"), "choice", "", [("", L("على قد الصورة", "Same as picture"))] + [(k, k) for k in PAPERS]),
                                                            ("m", L("هامش", "Margin"), "int", 0, (0, 150))])
        if r:
            d = Document.blank(0)
            try:
                with ui.busy():
                    d._append_images(fs, PAPERS.get(r["size"]), r["m"])
            except Exception as e:
                self.report(e)
                return
            d.dirty = True
            self.show_doc(d, L("صور.pdf", "Pictures.pdf"))

    def resize_pages(self):
        def f(v):
            r = self._ask_pages(v, L("مقاس الورق", "Paper size"), [("s", L("المقاس", "Size"), "choice", "A4", [(k, k) for k in PAPERS])])
            if r:
                v.canvas.run(v.doc.resize, r["pages"], *PAPERS[r["s"]])
        self.go(f)

    def n_up(self):
        def f(v):
            r = ask(self, L("كذا صفحة في الورقة", "Several pages per sheet"), [("n", L("العدد", "Pages per sheet"), "choice", 2, [(k, str(k)) for k in (2, 4, 6, 9)])])
            if r:
                out = self._target(v, f"_{r['n']}up", "pdf")
                if out and self._try(v.doc.n_up, r["n"], out):
                    self._offer(out)
        self.go(f)

    # ------------------------------------------------------------ document-wide tools

    def header_footer(self):
        places = [(f"{a}-{b}", L(f"{'فوق' if a == 'top' else 'تحت'} {dict(right='يمين', center='في النص', left='شمال')[b]}", f"{a} {b}")) for a in ("bottom", "top") for b in ("center", "right", "left")]

        def f(v):
            r = self._ask_pages(v, L("أرقام صفحات ورأس وتذييل", "Page numbers, header, footer"), [
                ("t", L("الكلام", "Text"), "text", L("صفحة {n} من {total}", "Page {n} of {total}")), ("w", L("المكان", "Where"), "choice", "bottom-center", places),
                ("s", L("حجم الخط", "Size"), "float", 10, (4, 60)), ("c", L("اللون", "Colour"), "color", "#444444"), ("start", L("ابدأ العد من", "Start at"), "int", 1, (0, 99999))],
                note=L("{n} رقم الصفحة، {total} العدد الكلي، {date} تاريخ النهاردة", "{n} page number, {total} page count, {date} today"))
            if r and r["t"].strip():
                v.canvas.run(v.doc.header_footer, r["pages"], {r["w"]: r["t"]}, TextStyle(size=r["s"], color=r["c"]), start=r["start"])
        self.go(f)

    def watermark(self):
        def f(v):
            r = self._ask_pages(v, L("علامة مائية", "Watermark"), [
                ("t", L("الكلام", "Text"), "text", L("سري", "CONFIDENTIAL")), ("img", L("أو صورة", "or a picture"), "file", "", L("صور", "Pictures") + " (*.png *.jpg *.jpeg)"),
                ("s", L("حجم الخط", "Size"), "float", 72, (8, 400)), ("a", L("الميل", "Angle"), "int", 45, (-180, 180)), ("o", L("الوضوح ٪", "Opacity %"), "int", 18, (3, 100)),
                ("c", L("اللون", "Colour"), "color", "#808080"), ("b", L("ورا الكلام", "Behind the text"), "check", False)])
            if r and (r["t"].strip() or r["img"]):
                v.canvas.run(v.doc.watermark, r["pages"], r["t"], r["img"] or None, TextStyle("Cairo", r["s"], r["c"], bold=True), r["a"], r["o"] / 100, 0.6, r["b"])
        self.go(f)

    def background(self):
        def f(v):
            r = self._ask_pages(v, L("لون خلفية الصفحات", "Page background"), [("c", L("اللون", "Colour"), "color", "#fdf6e3")])
            if r:
                v.canvas.run(v.doc.page_background, r["pages"], r["c"])
        self.go(f)

    def protect(self):
        def f(v):
            r = ask(self, L("كلمة سر وصلاحيات", "Password and permissions"), [
                ("u", L("كلمة سر الفتح", "Password to open"), "password", ""), ("u2", L("اكتبها تاني", "Again"), "password", ""), ("o", L("كلمة سر المالك (اختياري)", "Owner password (optional)"), "password", ""),
                ("print", L("مسموح بالطباعة", "Allow printing"), "check", True), ("copy", L("مسموح بالنسخ", "Allow copying"), "check", True),
                ("modify", L("مسموح بالتعديل", "Allow changes"), "check", True), ("annotate", L("مسموح بملء النماذج والملاحظات", "Allow forms and notes"), "check", True)],
                L("احمِ الملف", "Protect"), L("تشفير AES-256. لو نسيت كلمة السر مفيش طريقة ترجعها.", "AES-256 encryption. A forgotten password cannot be recovered."),
                lambda r: L("كلمتين السر مش زي بعض", "The two passwords differ") if r["u"] != r["u2"] else
                L("اكتب كلمة سر للفتح أو للمالك", "Enter an open or owner password") if not (r["u"] or r["o"]) else
                L("عشان تقفل صلاحيات، لازم كلمة سر مالك مختلفة", "Restrictions need a different owner password") if not all(r[k] for k in ("print", "copy", "modify", "annotate")) and (not r["o"] or r["o"] == r["u"]) else None)
            if r:
                v.canvas.run(v.doc.protect, r["u"], r["o"], {k for k in ("print", "copy", "modify", "annotate") if r[k]})
                self.toast.say(L("الحماية هتتطبق لما تحفظ الملف", "Protection takes effect when you save"))
        self.go(f)

    def unprotect(self):
        def f(v):
            if not v.doc.security:
                self.toast.say(L("الملف مش محمي", "This file is not protected"))
            elif v.canvas.run(v.doc.unprotect):
                self.toast.say(L("اتشالت. احفظ الملف", "Removed. Now save the file"))
        self.go(f)

    def attachments(self):
        def f(v):
            m = QMenu(self)
            m.addAction(icon("plus"), L("أرفق ملف…", "Attach a file…"), lambda: (p := QFileDialog.getOpenFileName(self)[0]) and v.canvas.run(v.doc.attach, p))
            for k, name in v.doc.attachments():
                s = m.addMenu(icon("paperclip"), name)
                s.addAction(L("احفظه…", "Save…"), lambda k=k, name=name: (p := QFileDialog.getSaveFileName(self, "", Path(name).name)[0]) and Path(p).write_bytes(v.doc.attachment_data(k)))
                s.addAction(L("شيله", "Remove"), lambda k=k: v.canvas.run(v.doc.detach, k))
            m.exec(self.cursor().pos())
        self.go(f)

    def properties(self):
        def f(v):
            m = v.doc.pdf.metadata
            r = ask(self, L("بيانات الملف", "Properties"), [("title", L("العنوان", "Title"), "text", m.get("title")), ("author", L("المؤلف", "Author"), "text", m.get("author")),
                                                            ("subject", L("الموضوع", "Subject"), "text", m.get("subject")), ("keywords", L("كلمات مفتاحية", "Keywords"), "text", m.get("keywords"))],
                    note=L(f"{len(v.doc)} صفحة", f"{len(v.doc)} pages") + (f"  ·  {size_text(os.path.getsize(v.doc.path))}" if v.doc.path and os.path.exists(v.doc.path) else ""))
            if r:
                v.canvas.run(lambda: v.doc.set_metadata(**r))
        self.go(f)

    def compress(self):
        def f(v):
            r = ask(self, L("تصغير الملف", "Compress"), [("q", L("المستوى", "Level"), "choice", "mid", [
                ("high", L("جودة عالية (للطباعة)", "High quality (print)")), ("mid", L("متوازن", "Balanced")), ("low", L("أصغر حجم (للإرسال)", "Smallest (sending)"))]),
                ("g", L("حوّل الصور لأبيض وأسود", "Make pictures grey"), "check", False)])
            if r:
                dpi, q = {"high": (220, 85), "mid": (150, 72), "low": (96, 55)}[r["q"]]
                with ui.busy():
                    res = v.canvas.run(v.doc.compress, dpi, q, r["g"])
                if isinstance(res, tuple):
                    a, b = res
                    tell(self, L("اتصغّر", "Done") if b < a * 0.97 else L("الملف أصلًا مضغوط", "Already compact"),
                         L(f"من {size_text(a)} إلى {size_text(b)} (أقل {max(0, round(100 - 100 * b / a))}٪). احفظه عشان يتثبت، أو Ctrl+Z يرجعه.",
                           f"{size_text(a)} became {size_text(b)} ({max(0, round(100 - 100 * b / a))}% less). Save to keep it, or Ctrl+Z to undo."))
        self.go(f)

    def privacy(self):
        def f(v):
            found, unread = [], 0
            with ui.busy():
                for n in range(len(v.doc)):
                    ls = v.canvas.lines(n)
                    unread += not ls and v.canvas.is_scan(n)
                    found += smart.sensitive(ls, n)
            extra = L(f"\n\n{unread} صفحة اسكان لسه متقرتش. شغّل OCR الأول وبعدين ابحث تاني.", f"\n\n{unread} scanned pages are not read yet. Run OCR first, then search again.") if unread else ""
            if not found:
                tell(self, L("مفيش بيانات حساسة ظاهرة", "No private data found"), L("دوّرت على أرقام قومية وتليفونات وإيميلات وكروت وحسابات بنكية. راجع بعينك برضه.",
                                                                                      "Searched for national IDs, phones, e-mails, cards and IBANs. Do check by eye as well.") + extra)
                return
            d = PrivacyDialog(self, found)
            if d.exec():
                chosen = d.chosen()

                def hide():
                    with v.doc.edit("redact"):
                        for n in {x.page for x in chosen}:
                            v.doc.redact(n, [r for x in chosen if x.page == n for r in x.rects])
                if chosen and v.canvas.run(hide):
                    self.toast.say(L(f"اتخفى {len(chosen)}. راجع الصفحات قبل ما تبعت الملف", f"{len(chosen)} removed. Look the pages over before sharing") + extra, 5000)
        self.go(f)

    # ------------------------------------------------------------ OCR

    def clean_scan(self):
        def f(v):
            scans = [n for n in range(len(v.doc)) if v.canvas.is_scan(n)]
            if not scans:
                self.toast.say(L("مفيش صفحات اسكان هنا", "There are no scanned pages here"))
                return
            r = ask(self, L("تنظيف الاسكان", "Clean the scan"), [("g", L("أبيض وأسود (حجم أصغر)", "Greyscale (smaller file)"), "check", False)], L("نضّف", "Clean"),
                    L(f"هعدل ميل {len(scans)} صفحة، وأشيل الضل، وأبيّض الورق. تقدر ترجع بـ Ctrl+Z.", f"Straightens {len(scans)} pages, removes shadows and whitens the paper. Ctrl+Z undoes it."))
            if r:
                def tick(i):
                    self._progress(i, len(scans), L(f"بنضّف صفحة {i} من {len(scans)}", f"Cleaning {i} of {len(scans)}"))
                    QApplication.processEvents(QEXCLUDE)
                with ui.busy():
                    v.canvas.run(v.doc.clean_scan, scans, r["g"], tick)
                self._progress()
        self.go(f)

    def take_apart(self, bare=False):
        """Read a scan if need be, then part its words from the paper. bare: and take them away."""
        def f(v):
            c = v.canvas
            if self.job:
                self.toast.say(L("فيه قراءة شغالة دلوقتي", "Recognition is already running"))
                return
            c.commit_editor()
            pages = [c.current]
            if len(v.doc) > 1:
                r = ask(self, L("الورقة بس", "The paper only") if bare else L("فك الكلام عن الورقة", "Take the text apart"),
                        [("pages", L("الصفحات", "Pages"), "pages", str(c.current + 1))], L("ابدأ", "Start"),
                        L("الكلام بيتقرا الأول لو لسه، وبعدين بيتشال من على الورقة. تقدر ترجع بـ Ctrl+Z.", "The text is read first if need be, then taken off the paper. Ctrl+Z undoes it.") if bare else
                        L("الكلام بيتقرا الأول لو لسه. بعدها كل كلمة تتمسح أو تتحرك لوحدها، والورقة تحتها تفضل سليمة.",
                          "The text is read first if need be. Each word can then be erased or moved by itself, and the paper under it stays whole."), self._bad_pages(v))
                if not r:
                    return
                pages = parse_pages(r["pages"], len(v.doc))
            pages = [n for n in pages if c.has_ground(n)]
            if not pages:
                self.toast.say(L("الصفحة دي مش اسكان: الكلام اللي فيها بيتعدل ويتمسح على طول", "This is no scan: its text can be edited and deleted as it is"), 4000)
                return

            go, after = self._parting(v, pages, bare)
            unread = [n for n in pages if not any(ln.hidden for ln in v.doc.lines(n))]
            if unread:
                self._read(v, unread, "ara+eng", then=go, after=after)
                return
            with ui.busy():
                ok = c.run(self._apart_step, v, go)
            self._progress()
            if ok:
                after()
        self.go(f)

    def _parting(self, v, pages: list, bare: bool) -> tuple:
        """(what parts words from their paper, what is said when that is done)"""
        c = v.canvas
        keys = {c.key(n) for n in pages}

        def now() -> list:
            """Pages may have been moved or deleted while they were read."""
            return [n for n in range(len(v.doc)) if c.key(n) in keys]

        def go():
            """Inside the same step as the reading: one Ctrl+Z takes back both."""
            for i, n in enumerate(now()):
                def tick(k, of, i=i):
                    self._progress(i * of + k, len(pages) * of, L(f"بفك الكلام في صفحة {i + 1} من {len(pages)}", f"Taking apart page {i + 1} of {len(pages)}"))
                    QApplication.processEvents(QEXCLUDE)
                (v.doc.bare_paper if bare else v.doc.take_apart)(n, tick)

        def after():
            self._progress()
            done = [n for n in now() if c.is_apart(n)]
            if bare:
                v.untip("apart")
                for n in now():
                    c._forget_live(n, None)
                self.toast.say(L("الكلام اتشال والورقة فضلت. Ctrl+Z يرجعه", "The text is off, the paper stays. Ctrl+Z brings it back"), 4000)
            elif done:
                for key in ("scan", "clean", "apart"):
                    v.untip(key)
                v.tip("apart", L("الكلام اتفك عن الورقة: دوس على كلمة وامسحها بـ Del أو اسحبها، أو دبل كليك واكتب مكانها. والممحاة بتشيل الكلام والورقة تحته بتفضل زي ما هي.",
                                 "The text is apart from its paper: click a word and press Del or drag it, or double-click to write in its place. The eraser lifts the letters off, and the paper under them stays."),
                      L("امسح كل الكلام", "Erase all the text"), lambda: self._bare(v, now()))
            else:
                self.toast.say(L("مفيش كلام اتقرا في الصفحة دي", "No text could be read on this page"), 4000)
        return go, after

    @staticmethod
    def _apart_step(v, go):
        with v.doc.edit("apart"):
            go()

    @staticmethod
    def _bare(v, pages):
        def go():
            with v.doc.edit("bare paper"):
                for n in pages:
                    v.doc.bare_paper(n)
        if v.canvas.run(go):
            for n in pages:
                v.canvas._forget_live(n, None)

    def ocr_document(self):
        def f(v):
            if self.job:
                self.toast.say(L("فيه قراءة شغالة دلوقتي", "Recognition is already running"))
                return
            scans = [n for n in range(len(v.doc)) if v.canvas.is_scan(n)]
            r = self._ask_pages(v, L("قراءة النص OCR", "Recognise text"), [
                ("lang", L("اللغة", "Language"), "choice", "ara+eng", [("ara+eng", L("عربي وإنجليزي", "Arabic and English")), ("ara", L("عربي بس", "Arabic only")), ("eng", L("إنجليزي بس", "English only"))]),
                ("only", L("صفحات الاسكان بس", "Scanned pages only"), "check", bool(scans)),
                ("apart", L("فك الكلام عن الورقة عشان تمسحه وتحركه", "Take the text apart, to erase and move it"), "check",
                 settings().value("apart", "1") == "1" and 0 < len(scans) <= 10), ("show", L("وريني النص في الآخر", "Show me the text afterwards"), "check", True)],
                L("ابدأ", "Start"), L("بعد القراءة تقدر تبحث وتنسخ وتعدّل، والنص بيتحفظ جوه الملف. كله على جهازك.",
                                     "You can then search, copy and edit, and the text is stored in the file. All on this computer."))
            if not r:
                return
            pages = [n for n in r["pages"] if not r["only"] or n in scans]
            if not pages:
                self.toast.say(L("مفيش صفحات اسكان في اللي اخترته", "No scanned pages in that range"))
                return
            v.canvas.commit_editor()
            if 0 < len(scans) <= 10:
                settings().setValue("apart", "1" if r["apart"] else "0")
            parted = [n for n in pages if v.canvas.has_ground(n)] if r["apart"] else []
            self._read(v, pages, r["lang"], r["show"], *(self._parting(v, parted, False) if parted else ()))
        self.go(f)

    def _read(self, v, pages: list, lang: str, show=False, then=None, after=None):
        """Recognise pages one after another. then: what else to do in the same step, after: when that is done."""
        v.untip("scan")
        keys = {v.canvas.key(n): n for n in pages}
        self.job = {"view": v, "keys": keys, "got": {}, "total": len(pages), "show": show, "start": time.time(), "lang": lang, "queue": list(keys.items()),
                    "failed": 0, "then": then, "after": after}
        for k in list(keys):
            if v.canvas.live.get(k) and lang == "ara+eng":
                self.job["got"][k] = v.canvas.live[k]
        self.job["queue"] = [(k, n) for k, n in self.job["queue"] if k not in self.job["got"]]
        self._feed()

    def _feed(self):
        """Hand pages over one at a time: the interface stays responsive."""
        j = self.job
        if not j:
            return
        done = len(j["got"]) + j["failed"]
        left = ""
        if j["got"] and j["queue"] and done > 1:
            sec = (time.time() - j["start"]) / done * (j["total"] - done)
            left = L(f"، فاضل حوالي {max(1, round(sec / 60))} دقيقة", f", about {max(1, round(sec / 60))} min left") if sec > 50 else ""
        self._progress(done, j["total"], L(f"بقرا {min(done + 1, j['total'])} من {j['total']}{left}", f"Reading {min(done + 1, j['total'])} of {j['total']}{left}"), True)
        if not j["queue"]:
            self._finish_ocr()
            return
        k, _ = j["queue"].pop(0)
        v = j["view"]
        n = next((i for i in range(len(v.doc)) if v.canvas.key(i) == k), None)
        if n is None:       # the page was deleted meanwhile
            j["failed"] += 1
            QTimer.singleShot(0, self._feed)
            return
        self.reader.submit(("job", v.id, k), v.doc.pdf[n], j["lang"])

    def _finish_ocr(self):
        j, self.job = self.job, None
        self._progress()
        v = j["view"]
        where = {v.canvas.key(i): i for i in range(len(v.doc))}
        got = sorted((where[k], r) for k, r in j["got"].items() if k in where)

        def put():
            with v.doc.edit("apart" if j["then"] else "OCR"):
                for n, r in got:
                    v.doc.apply_ocr(n, r)
                if j["then"]:
                    j["then"]()
        if j["then"] and got:
            with ui.busy():
                ok = v.canvas.run(put)
            self._progress()
            if ok:
                j["after"]()
                if j["failed"]:
                    self.toast.say(L(f"{j['failed']} صفحة متقرتش", f"{j['failed']} pages could not be read"), 5000)
                if j["show"]:
                    TextDialog(self, [r for _, r in got]).exec()
        elif got and v.canvas.run(put):
            text = [r for _, r in got]
            if j["failed"]:
                self.toast.say(L(f"{j['failed']} صفحة متقرتش", f"{j['failed']} pages could not be read"), 5000)
            if j["show"]:
                TextDialog(self, text).exec()
            else:
                self.toast.say(L("خلاص. الملف بقى قابل للبحث، احفظه", "Done. The file is searchable now, save it"), 4000)
        elif j["failed"]:
            tell(self, L("القراءة فشلت", "Recognition failed"), j.get("error", ""))

    def _recognised(self, key, result, error):
        if key[0] == "job":
            j = self.job
            if j and j["view"].id == key[1] and key[2] in j["keys"]:
                if result:
                    j["got"][key[2]] = result
                else:
                    j["failed"] += 1
                    j["error"] = error
                self._feed()
            return
        for v in self.views():
            if v.id == key[1]:
                v.recognised(key, result, error)
        self.sync()

    def cancel_job(self):
        if self.job:
            self.job = None
            self.reader.cancel_all()
            self._progress()
            self.toast.say(L("اتوقف", "Stopped"))

    def _progress(self, i=0, total=0, text="", stop=False):
        on = total > 0
        self.progress.setVisible(on)
        self.b_stop.setVisible(on and stop)
        self.status.setText(text)
        if on:
            self.progress.setMaximum(total)
            self.progress.setValue(i)

    # ------------------------------------------------------------ export and print

    def _target(self, v, suffix, ext) -> str:
        base = Path(v.doc.path or Path(settings().value("folder", "")) / v.name)
        return QFileDialog.getSaveFileName(self, "", str(base.with_name(base.stem + suffix + "." + ext)), f"*.{ext}")[0]

    def _try(self, action, *a, **k):
        try:
            with ui.busy():
                r = action(*a, **k)
            return True if r is None else r
        except Exception as e:
            self.report(e)

    def _offer(self, path):
        self.toast.say(L("اتعمل: ", "Created: ") + Path(path).name, 4000)

    def _needs_ocr(self, v) -> bool:
        if any(v.canvas.is_scan(n) and not v.doc.lines(n) for n in range(len(v.doc))):
            if confirm(self, L("الملف فيه صفحات اسكان", "Some pages are scans"), L("لازم الكلام يتقرا الأول عشان يطلع كنص. أبدأ القراءة؟ وبعدها صدّر تاني.",
                                                                                     "Their text must be read before it can be exported. Start reading? Then export again."), L("ابدأ القراءة", "Start reading")):
                self.ocr_document()
            return True
        return False

    def to_word(self):
        def f(v):
            if self._needs_ocr(v):
                return
            out = self._target(v, "", "docx")
            if out and self._try(v.doc.export_docx, list(range(len(v.doc))), out):
                self._offer(out)
        self.go(f)

    def to_text(self):
        def f(v):
            if self._needs_ocr(v):
                return
            out = self._target(v, "", "txt")
            if out and self._try(v.doc.export_text, list(range(len(v.doc))), out):
                self._offer(out)
        self.go(f)

    def to_images(self):
        def f(v):
            r = self._ask_pages(v, L("تصدير كصور", "Export pictures"), [("f", L("النوع", "Type"), "choice", "png", [("png", "PNG"), ("jpg", "JPG")]), ("dpi", L("الدقة DPI", "DPI"), "int", 200, (36, 600))])
            if r:
                folder = QFileDialog.getExistingDirectory(self, L("احفظ الصور في", "Save pictures in"), settings().value("folder", ""))
                if folder and self._try(v.doc.export_images, r["pages"], folder, Path(v.name).stem, r["dpi"], r["f"]):
                    self.toast.say(L(f"اتحفظ {len(r['pages'])} صورة", f"{len(r['pages'])} pictures saved"))
        self.go(f)

    def print(self):
        def f(v):
            from PySide6.QtGui import QPageLayout, QPageSize
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
            v.canvas.commit_editor()
            pr = QPrinter(QPrinter.PrinterMode.HighResolution)
            w, h = v.doc.size(v.canvas.current)
            pr.setPageOrientation(QPageLayout.Orientation.Landscape if w > h else QPageLayout.Orientation.Portrait)
            pr.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            d = QPrintDialog(pr, self)
            d.setMinMax(1, len(v.doc))
            if not d.exec():
                return
            a, b = (pr.fromPage(), pr.toPage()) if pr.fromPage() else (1, len(v.doc))
            with ui.busy():
                paint_pages(pr, v.doc.pdf, range(a - 1, min(b, len(v.doc))))
        self.go(f)

    # ------------------------------------------------------------ command palette

    def commands(self) -> list:
        out = []

        def add(ic, ar, en, do, words="", key=""):
            out.append({"icon": ic, "ar": ar, "en": en, "do": do, "words": words, "key": key})
        u = self.use_tool
        add("folder-open", "افتح ملف", "Open a file", self.open_dialog, "فتح", "Ctrl+O")
        if self.view:
            v = self.view
            add("save", "احفظ", "Save", self.save, "حفظ", "Ctrl+S")
            add("file-down", "احفظ باسم", "Save as", self.save_as, "حفظ نسخة")
            add("type", "اكتب نص", "Add text", lambda: u("text"), "كتابة اضافة كلام")
            add("image", "ضيف صورة", "Add picture", self.add_picture, "اضافة")
            add("image", "امسك صورة الصفحة نفسها", "Select the page picture", v.canvas.select_ground, "خلفية اسكان background scan")
            add("signature", "امضِ على الملف", "Sign", self.sign, "توقيع امضاء signature")
            add("stamp", "ختم خاص", "Custom stamp", self.own_stamp)
            add("scan-text", "اقرأ النص OCR", "Recognise text (OCR)", self.ocr_document, "اسكان سكان scan قراءة")
            add("scan", "اقرأ منطقة وانسخها", "Read an area", lambda: u("snip"), "ocr")
            add("layers", "فك الكلام عن الورقة", "Take the text apart", self.take_apart, "تفكيك فصل مسح كتابة ocr اسكان scan separate")
            add("file", "سيب الورقة بس من غير كلام", "Keep the paper only", lambda: self.take_apart(bare=True), "خلفية امسح كل الكلام فاضية blank erase text")
            add("square", "أظهر أو اخفي مربعات الكلام", "Show or hide the frames of words", v.canvas.show_frames, "اطار حدود")
            add("table", "انسخ جدول لـ Excel", "Copy table to Excel", lambda: u("table"), "اكسل")
            add("grid-2x2-plus", "جدول جديد", "New table", lambda: u("new_table"), "صفوف اعمدة خانات جداول")
            for ic, ar, en in v.canvas.TABLE_EDITS:
                add(ic, ar, en, lambda ic=ic: v.canvas.table_edit(ic), "جدول صفوف اعمدة اضافة مسح حذف table")
            add("wand-sparkles", "نضّف الاسكان", "Clean the scan", self.clean_scan, "تنظيف ميل ضل scan")
            add("search", "ابحث واستبدل", "Find and replace", self.find, "بحث استبدال", "Ctrl+F")
            add("shield-check", "اخفي بيانات حساسة", "Hide private data", self.privacy, "رقم قومي تليفون خصوصية redact")
            add("eye-off", "إخفاء نهائي لمنطقة", "Redact an area", lambda: u("redact"), "اسود شطب")
            add("paint-bucket", "غطّي منطقة بلون الورقة", "Cover an area", lambda: u("whiteout"), "كوريكتور ابيض whiteout")
            add("highlighter", "ظلل", "Highlight", lambda: u("highlight"), "تظليل هايلايت")
            add("pencil", "ارسم بالقلم", "Draw", lambda: u("pen"), "رسم")
            add("arrow-up-right", "سهم", "Arrow", lambda: u("arrow"))
            add("square", "مستطيل", "Rectangle", lambda: u("rect"), "مربع box")
            add("circle", "دايرة", "Ellipse", lambda: u("ellipse"), "دائرة circle")
            add("droplet", "لون القلم وسمكه", "Pen colour and width", self.pen_options)
            add("sticky-note", "ملاحظة", "Note", lambda: u("note"), "تعليق comment")
            add("rotate-cw", "لف الصفحة", "Rotate page", lambda: v.canvas.run(v.doc.rotate, [v.canvas.current], 90), "تدوير")
            add("trash-2", "احذف الصفحة", "Delete page", lambda: self.delete_pages([v.canvas.current]), "مسح حذف")
            add("file-plus", "صفحة فاضية", "Blank page", lambda: v.canvas.run(v.doc.insert_blank, v.canvas.current + 1), "جديدة اضافة")
            add("file-up", "أدرج ملف", "Insert a file", lambda: self.insert_file(v.canvas.current + 1), "اضافة")
            add("crop", "قص الصفحة", "Crop page", lambda: u("crop"), "هوامش")
            add("scissors", "قسّم الملف", "Split", self.split, "تقسيم")
            add("file-output", "استخرج صفحات", "Extract pages", lambda: self.extract(None))
            add("maximize", "غيّر مقاس الورق", "Paper size", self.resize_pages, "A4 resize")
            add("grid-2x2", "كذا صفحة في الورقة", "Pages per sheet", self.n_up)
            add("hash", "أرقام الصفحات", "Page numbers", self.header_footer, "ترقيم رأس تذييل header footer")
            add("droplet", "علامة مائية", "Watermark", self.watermark)
            add("paint-bucket", "لون الخلفية", "Page background", self.background)
            add("link", "رابط", "Link", lambda: u("link"), "لينك")
            add("bookmark", "ضيف للفهرس", "Add bookmark", v.add_bookmark, "علامة")
            add("text-cursor-input", "خانة كتابة في نموذج", "Text field", lambda: u("field_text"), "فورم form")
            add("square-check", "خانة اختيار", "Check box", lambda: u("field_checkbox"), "فورم form")
            add("list", "قائمة اختيارات", "Drop-down list", lambda: u("field_combo"), "فورم form")
            add("badge-check", "ثبّت النماذج والعلامات", "Flatten", lambda: v.canvas.run(v.doc.flatten))
            add("lock", "كلمة سر", "Password", self.protect, "حماية قفل تشفير protect encrypt")
            add("lock-open", "شيل الحماية", "Remove protection", self.unprotect, "كلمة سر unlock")
            add("shrink", "صغّر الملف", "Compress", self.compress, "ضغط حجم")
            add("shield", "امسح البيانات المخفية", "Remove hidden data", lambda: v.canvas.run(v.doc.sanitize), "sanitize metadata")
            add("paperclip", "المرفقات", "Attachments", self.attachments)
            add("info", "بيانات الملف", "Properties", self.properties, "خصائص عنوان مؤلف")
            add("file-output", "حوّل لـ Word", "Export to Word", self.to_word, "وورد docx تحويل")
            add("file-image", "صدّر كصور", "Export pictures", self.to_images, "تحويل jpg png")
            add("file-text", "صدّر كنص", "Export text", self.to_text, "txt")
            add("printer", "اطبع", "Print", self.print, "طباعة", "Ctrl+P")
            add("contrast", "قراءة ليلية", "Night reading", self.toggle_night)
        add("combine", "ادمج ملفات", "Combine files", self.merge, "دمج merge")
        add("images", "صور إلى PDF", "Pictures to PDF", self.images_to_pdf, "تحويل")
        add("file-plus", "ملف جديد", "New document", self.new, "", "Ctrl+N")
        add("moon", "الشكل الغامق أو الفاتح", "Dark or light", self.toggle_dark, "دارك dark mode")
        add("languages", "English", "العربية", self.switch_language, "language لغة")
        auto = settings().value("auto_ocr", "1") == "1"
        add("sparkles", "وقّف القراءة التلقائية للاسكان" if auto else "شغّل القراءة التلقائية للاسكان", "Turn automatic reading of scans " + ("off" if auto else "on"),
            lambda: settings().setValue("auto_ocr", "0" if auto else "1"), "ocr live")
        add("circle-question-mark", "ازاي أستخدم البرنامج؟", "How do I use this?", self.help, "مساعدة شرح")
        return out

    def palette_open(self):
        def extra(text):
            v, out = self.view, []
            if v:
                with contextlib.suppress(ValueError):
                    n = int(text)
                    if 1 <= n <= len(v.doc):
                        out.append({"icon": "arrow-up-right", "ar": f"اذهب لصفحة {n}", "en": f"Go to page {n}", "do": lambda: v.canvas.go(n - 1)})
                out.append({"icon": "search", "ar": f"دوّر على «{text}» في الملف", "en": f"Find “{text}” in the document",
                            "do": lambda: (v.side.setCurrentIndex(1), v.find_edit.setText(text))})
            return out
        p = Palette(self, self.commands(), extra)
        p.run.connect(lambda do: QTimer.singleShot(0, do))
        c = self.mapToGlobal(self.rect().topLeft())
        p.move(c.x() + (self.width() - p.width()) // 2, c.y() + 54)
        p.show()

    def help(self):
        tell(self, L("في نص دقيقة", "In half a minute"), L(
            "• دوس على كلمة: تتحدد لوحدها، ومن الشريط توسّعها للسطر أو الفقرة أو الخانة. اسحب على كذا كلمة عشان تنسخ أو تظلل.\n"
            "• دبل كليك على كلمة: تعدّلها، والباقي كله يفضل مكانه. Tab يوديك للكلمة اللي بعدها. دبل كليك في مكان فاضي: تكتب.\n"
            "• في الجداول: دوس في خانة تعدّلها، Tab للخانة اللي بعدها، ومن الشريط تضيف وتحذف صفوف وأعمدة أو تنسخ الجدول لـ Excel.\n"
            "• دوس على صورة: تمسكها، تحركها، تكبرها، تقصها، أو تشيل خلفيتها.\n• Ctrl+V: يلصق صورة أو كلام على الصفحة.\n• Ctrl+K: اكتب عايز تعمل إيه.\n"
            "• زرار «الأصل»: اضغط باستمرار تشوف الملف قبل تعديلك.\n• تبويب الساعة على الجنب: آلة زمن ترجعك لأي خطوة.",
            "• Click a word to select just that word; the small bar widens it to the line, the paragraph or the cell. Drag over several to copy or highlight.\n"
            "• Double-click a word to rewrite it: everything else stays in place. Tab goes on to the next word. Double-click empty space to write.\n"
            "• In tables, click in a cell to edit it, Tab for the next one; the bar adds and deletes rows and columns, and copies the table for Excel.\n"
            "• Click a picture to move, resize, crop it or cut out its background.\n• Ctrl+V pastes pictures or text onto the page.\n• Ctrl+K: type what you want to do.\n"
            "• Hold “Original” to see the file before your edits.\n• The clock tab on the side takes you back to any step."))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.open_files([u.toLocalFile() for u in e.mimeData().urls()])

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast:
            self.toast.hide()


QEXCLUDE = QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents


def paint_pages(printer, pdf, pages):
    p = QPainter(printer)
    area = printer.pageRect(printer.Unit.DevicePixel)
    dpi = min(300, printer.resolution())
    for i, n in enumerate(pages):
        if i:
            printer.newPage()
        px = pdf[n].get_pixmap(dpi=dpi, alpha=False, annots=True)
        img = QImage(px.samples_mv, px.width, px.height, px.stride, QImage.Format.Format_RGB888)
        k = min(area.width() / px.width, area.height() / px.height)
        w, h = px.width * k, px.height * k
        p.drawImage(QRectF((area.width() - w) / 2, (area.height() - h) / 2, w, h), img)
    p.end()


def log(text: str):
    with contextlib.suppress(OSError):
        f = ui.data_dir() / "errors.log"
        if f.exists() and f.stat().st_size > 1_000_000:
            f.unlink()
        with f.open("a", encoding="utf-8") as out:
            out.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--self-test" in argv:
        from .selftest import run
        return run(argv[argv.index("--self-test") + 1])
    app = QApplication(argv[:1])
    app.setApplicationName(ui.APP)
    app.setStyle("Fusion")
    ui.setup_app(app)
    reader = Recognizer()
    win = Window(reader)

    def crashed(kind, value, tb):
        log("".join(traceback.format_exception(kind, value, tb)))
        with contextlib.suppress(Exception):
            win.report(value if isinstance(value, Exception) else RuntimeError(str(value)))
    sys.excepthook = crashed
    geo = settings().value("geometry")
    room = app.primaryScreen().availableSize()
    if geo:
        win.restoreGeometry(geo)
    elif room.width() < 1300 or room.height() < 870:      # a small laptop: the window would not fit
        win.setWindowState(Qt.WindowState.WindowMaximized)
    win.show()
    threading.Thread(target=fonts().scan_system, args=(ui.data_dir() / "fonts.json",), daemon=True).start()
    files = [a for a in argv[1:] if not a.startswith("-") and a.lower().endswith((".pdf", ".xps", ".epub") + IMAGE_TYPES)]
    QTimer.singleShot(0, lambda: (win.open_files(files) if files else None, win.offer_recovery()))
    return app.exec()
