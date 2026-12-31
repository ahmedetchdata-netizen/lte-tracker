"""Windows for the jobs that need more than a click on the page."""
from __future__ import annotations

import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap, QTextCharFormat,
                           QTextCursor)
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QTabWidget, QTextEdit, QVBoxLayout, QWidget)

from . import ui
from .pagetext import _fold
from .scan import cut_background, image_bytes
from .ui import C, L

PICTURES = "(*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.gif)"


def primary(text, slot):
    b = QPushButton(text)
    b.setObjectName("primary")
    b.clicked.connect(lambda *_: slot())
    return b


def plain(text, slot):
    b = QPushButton(text)
    b.clicked.connect(lambda *_: slot())
    return b


# ---------------------------------------------------------------- signatures

class Pad(QWidget):
    """Draw with the mouse, a finger or a pen; strokes thin out with speed, like ink."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(520, 210)
        self.strokes: list = []
        self.ink = QColor("#16307a")
        self.setCursor(Qt.CursorShape.CrossCursor)

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])

    def mouseMoveEvent(self, e):
        if self.strokes and (e.position() - self.strokes[-1][-1]).manhattanLength() > 2:
            self.strokes[-1].append(e.position())
            self.update()

    def clear(self):
        self.strokes = []
        self.update()

    def draw(self, p: QPainter, k=1.0):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for s in self.strokes:
            w = 3.0
            if len(s) == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.ink)
                p.drawEllipse(s[0] * k, 2 * k, 2 * k)
            for i in range(1, len(s)):
                a, b = s[i - 1], s[i]
                before = s[i - 2] if i > 1 else a
                speed = (b - a).manhattanLength()
                w += (max(1.5, 4.6 - speed * 0.11) - w) * 0.3
                path = QPainterPath((before + a) / 2 * k)
                path.quadTo(a * k, (a + b) / 2 * k)
                p.setPen(QPen(self.ink, w * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor("#c9c4b8"), 1, Qt.PenStyle.DashLine))
        p.drawLine(30, self.height() - 50, self.width() - 30, self.height() - 50)
        if not self.strokes:
            p.setPen(QColor("#8b877d"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, L("امضِ هنا بالماوس أو بالقلم", "Sign here with the mouse or a pen"))
        self.draw(p)

    def png(self) -> bytes | None:
        if not self.strokes:
            return None
        img = QImage(self.width() * 3, self.height() * 3, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        self.draw(p, 3)
        p.end()
        return image_bytes(trim(img))


def trim(img: QImage) -> QImage:
    from .scan import to_array
    import numpy as np
    on = np.argwhere(to_array(image_bytes(img))[..., 3] > 8)
    if not len(on):
        return img
    (y0, x0), (y1, x1) = on.min(0), on.max(0)
    return img.copy(max(0, int(x0) - 8), max(0, int(y0) - 8), int(x1 - x0) + 17, int(y1 - y0) + 17)


def written(text: str, family: str, color: str) -> bytes:
    f = QFont(family)
    f.setPixelSize(150)
    img = QImage(max(200, 110 * len(text) + 200), 420, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return image_bytes(trim(img))


def stamp_png(text: str, color: str, dated: bool) -> bytes:
    f = QFont("Cairo")
    f.setPixelSize(100)
    f.setBold(True)
    probe = QPainter(q := QImage(10, 10, QImage.Format.Format_ARGB32))
    probe.setFont(f)
    w = probe.fontMetrics().horizontalAdvance(text) + 130
    probe.end()
    del q
    h = 270 if dated else 210
    img = QImage(max(w, 420), h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    p.setPen(QPen(QColor(color), 10))
    p.drawRoundedRect(QRectF(img.rect()).adjusted(8, 8, -8, -8), 30, 30)
    p.setPen(QPen(QColor(color), 3))
    p.drawRoundedRect(QRectF(img.rect()).adjusted(22, 22, -22, -22), 20, 20)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(img.rect().adjusted(0, 0, 0, -70 if dated else 0), Qt.AlignmentFlag.AlignCenter, text)
    if dated:
        f.setPixelSize(44)
        p.setFont(f)
        p.drawText(img.rect().adjusted(0, 160, 0, -24), Qt.AlignmentFlag.AlignCenter, datetime.date.today().strftime("%Y / %m / %d"))
    p.end()
    return image_bytes(img)


class SignatureDialog(QDialog):
    """Draw, type or photograph a signature; earlier ones are one click away."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(L("التوقيع", "Signature"))
        self.result_png: bytes | None = None
        self.folder = ui.data_dir() / "signatures"
        self.folder.mkdir(exist_ok=True)
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 18, 20, 18)
        self.saved = QListWidget()
        self.saved.setViewMode(QListWidget.ViewMode.IconMode)
        self.saved.setIconSize(QSize(120, 56))
        self.saved.setFixedHeight(92)
        self.saved.setMovement(QListWidget.Movement.Static)
        self.saved.setToolTip(L("دوس على توقيع عشان تستخدمه، وكليك يمين عشان تمسحه", "Click to use, right-click to forget"))
        self.saved.itemClicked.connect(lambda it: self._use(Path(it.data(Qt.ItemDataRole.UserRole)).read_bytes(), False))
        self.saved.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.saved.customContextMenuRequested.connect(self._forget)
        self.label = QLabel(L("توقيعاتك المحفوظة", "Your saved signatures"))
        self.label.setObjectName("soft")
        col.addWidget(self.label)
        col.addWidget(self.saved)
        self._load()
        tabs = QTabWidget()
        col.addWidget(tabs)
        one = QWidget()
        c = QVBoxLayout(one)
        self.pad = Pad()
        c.addWidget(self.pad)
        row = QHBoxLayout()
        for h in ("#16307a", "#111111", "#a3271d"):
            row.addWidget(ui.dot(h, L("لون الحبر", "Ink"), lambda h=h: (setattr(self.pad, "ink", QColor(h)), self.pad.update())))
        row.addStretch()
        row.addWidget(plain(L("امسح وابدأ تاني", "Clear"), self.pad.clear))
        row.addWidget(primary(L("استخدم التوقيع", "Use signature"), lambda: self._use(self.pad.png())))
        c.addLayout(row)
        tabs.addTab(one, L("ارسم", "Draw"))
        two = QWidget()
        c = QVBoxLayout(two)
        self.photo = QLabel(L("صوّر توقيعك على ورقة بالموبايل واختار الصورة.\nالبرنامج هيشيل الورقة والضل ويسيب الحبر بس.",
                              "Photograph your signature on paper and choose the picture.\nThe paper and shadows are removed, only the ink stays."))
        self.photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.photo.setMinimumHeight(210)
        self.photo.setStyleSheet("background:white; color:#55524a; border-radius:8px;")
        c.addWidget(self.photo)
        row = QHBoxLayout()
        row.addWidget(plain(L("اختار صورة…", "Choose a photo…"), self._photo))
        row.addStretch()
        self.photo_ok = primary(L("استخدم التوقيع", "Use signature"), lambda: self._use(self.photo_png))
        self.photo_ok.setEnabled(False)
        row.addWidget(self.photo_ok)
        c.addLayout(row)
        tabs.addTab(two, L("من صورة", "From a photo"))
        three = QWidget()
        c = QVBoxLayout(three)
        self.name = QLineEdit()
        self.name.setPlaceholderText(L("اكتب اسمك", "Type your name"))
        self.styles = QListWidget()
        self.styles.setMinimumHeight(170)
        self.name.textChanged.connect(self._preview)
        c.addWidget(self.name)
        c.addWidget(self.styles)
        c.addWidget(primary(L("استخدم التوقيع", "Use signature"), self._typed), 0, Qt.AlignmentFlag.AlignLeft)
        tabs.addTab(three, L("اكتب", "Type"))

    def _load(self):
        self.saved.clear()
        for f in sorted(self.folder.glob("*.png"), reverse=True)[:12]:
            it = QListWidgetItem(QIcon(self._on_white(f)), "")
            it.setData(Qt.ItemDataRole.UserRole, str(f))
            self.saved.addItem(it)
        for w in (self.saved, self.label):
            w.setVisible(self.saved.count() > 0)

    @staticmethod
    def _on_white(f):
        px = QPixmap(240, 112)
        px.fill(QColor("white"))
        img = QImage(str(f)).scaled(220, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p = QPainter(px)
        p.drawImage((240 - img.width()) // 2, (112 - img.height()) // 2, img)
        p.end()
        return px

    def _forget(self, pos):
        it = self.saved.itemAt(pos)
        if it and ui.confirm(self, L("تمسح التوقيع ده؟", "Forget this signature?"),
                             L("هيتشال من التوقيعات المحفوظة على الجهاز.", "It is removed from the signatures saved on this computer."), L("امسحه", "Forget")):
            Path(it.data(Qt.ItemDataRole.UserRole)).unlink(missing_ok=True)
            self._load()

    def _photo(self):
        f = QFileDialog.getOpenFileName(self, "", "", L("صور", "Pictures") + " " + PICTURES)[0]
        if not f:
            return
        try:
            self.photo_png = cut_background(Path(f).read_bytes())
        except Exception:
            self.photo.setText(L("مقدرتش أفتح الصورة دي", "This picture could not be opened"))
            return
        self.photo.setPixmap(QPixmap.fromImage(QImage.fromData(self.photo_png)).scaled(
            480, 190, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.photo_ok.setEnabled(True)

    def _preview(self, text):
        self.styles.clear()
        if text.strip():
            for fam in ("Amiri", "Tajawal", "Cairo", "Tinos"):
                it = QListWidgetItem(QIcon(QPixmap.fromImage(QImage.fromData(written(text, fam, "#16307a")))), "")
                it.setData(Qt.ItemDataRole.UserRole, fam)
                self.styles.addItem(it)
            self.styles.setIconSize(QSize(420, 54))
            self.styles.setCurrentRow(0)

    def _typed(self):
        if self.styles.currentItem():
            self._use(written(self.name.text(), self.styles.currentItem().data(Qt.ItemDataRole.UserRole), "#16307a"))

    def _use(self, png, keep=True):
        if not png:
            return
        if keep:
            (self.folder / f"{datetime.datetime.now():%Y%m%d%H%M%S}.png").write_bytes(png)
        self.result_png = png
        self.accept()


# ---------------------------------------------------------------- combining files

class MergeDialog(QDialog):
    """Any mix of PDFs and pictures, put in order by dragging."""

    def __init__(self, parent, files=()):
        super().__init__(parent)
        self.setWindowTitle(L("دمج ملفات", "Combine files"))
        self.resize(560, 460)
        self.setAcceptDrops(True)
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 18, 20, 18)
        t = QLabel(L("ضيف ملفات PDF وصور، ورتبهم بالسحب", "Add PDFs and pictures, drag to put them in order"))
        t.setObjectName("h2")
        col.addWidget(t)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setStyleSheet(f"QListWidget {{ background:{C('surface')}; border:1px solid {C('line')}; border-radius:10px; padding:6px; }}")
        col.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(plain(L("ضيف ملفات…", "Add files…"), self._add))
        row.addWidget(plain(L("شيل المحدد", "Remove selected"), lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()]))
        row.addStretch()
        row.addWidget(primary(L("ادمجهم", "Combine"), lambda: self.list.count() and self.accept()))
        col.addLayout(row)
        self.put(files)

    def put(self, files):
        for f in files:
            if f.lower().endswith((".pdf",) + (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif")):
                it = QListWidgetItem(ui.icon("file-text" if f.lower().endswith(".pdf") else "image"), Path(f).name)
                it.setData(Qt.ItemDataRole.UserRole, f)
                it.setToolTip(f)
                self.list.addItem(it)

    def _add(self):
        self.put(QFileDialog.getOpenFileNames(self, "", "", "PDF " + L("وصور", "and pictures") + " (*.pdf " + PICTURES[1:])[0])

    def files(self):
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.put([u.toLocalFile() for u in e.mimeData().urls()])


# ---------------------------------------------------------------- sensitive data

class PrivacyDialog(QDialog):
    NAMES = {"email": ("إيميل", "E-mail"), "iban": ("حساب بنكي IBAN", "IBAN"), "id": ("رقم قومي", "National ID"),
             "phone": ("تليفون", "Phone"), "card": ("كارت بنكي", "Bank card")}

    def __init__(self, parent, findings):
        super().__init__(parent)
        self.setWindowTitle(L("بيانات حساسة", "Sensitive data"))
        self.resize(560, 480)
        self.findings = findings
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 18, 20, 18)
        t = QLabel(L(f"لقيت {len(findings)} معلومة حساسة", f"Found {len(findings)} sensitive items"))
        t.setObjectName("h2")
        n = QLabel(L("شيل العلامة من أي حاجة عايز تسيبها. الباقي هيتمسح من الملف نفسه، مش مجرد مربع أسود فوقه.",
                     "Untick anything you want to keep. The rest is removed from the file itself, not just covered."))
        n.setObjectName("soft")
        n.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(n)
        self.list = QListWidget()
        for f in findings:
            it = QListWidgetItem(f"{L(*self.NAMES[f.kind])}  ·  \u2068{f.text}\u2069  ·  {L('ص', 'p.')} {f.page + 1}")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(it)
        col.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(plain(L("إلغاء", "Cancel"), self.reject))
        row.addWidget(primary(L("اخفيهم نهائيًا", "Redact them"), self.accept))
        col.addLayout(row)

    def chosen(self):
        return [f for i, f in enumerate(self.findings) if self.list.item(i).checkState() == Qt.CheckState.Checked]


# ---------------------------------------------------------------- recognised text

class TextDialog(QDialog):
    """Recognised text, with the words the engine was unsure of marked for a second look."""

    def __init__(self, parent, results, title=""):
        super().__init__(parent)
        self.setWindowTitle(title or L("النص المقروء", "Recognised text"))
        self.resize(720, 620)
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 18, 20, 18)
        self.box = QTextEdit()
        self.box.setAcceptRichText(False)
        self.box.setStyleSheet("QTextEdit { font-family:'Noto Naskh Arabic'; font-size:15pt; }")
        doubt = QTextCharFormat()
        doubt.setBackground(QColor(255, 176, 66, 110))
        doubt.setToolTip(L("مش متأكد من الكلمة دي، راجعها", "Not sure about this word, please check"))
        clean = QTextCharFormat()
        cur, unsure, words = QTextCursor(self.box.document()), 0, 0
        for k, r in enumerate(results):
            if k:
                cur.insertBlock()
                cur.insertBlock()
            prev = None
            for ln in r.lines:
                if prev is not None:
                    cur.insertBlock()
                    if (ln.block, ln.par) != prev:
                        cur.insertBlock()
                bf = cur.blockFormat()
                bf.setLayoutDirection(Qt.LayoutDirection.RightToLeft if ln.rtl else Qt.LayoutDirection.LeftToRight)
                cur.setBlockFormat(bf)
                prev = (ln.block, ln.par)
                for i, w in enumerate(ln.words):
                    if i:
                        cur.insertText(" ", clean)
                    bad = w.conf < 65
                    unsure += bad
                    words += 1
                    cur.insertText(w.text, doubt if bad else clean)
        note = QLabel(L("مفيش كلام اتقرا هنا", "No text was found") if not words else
                      L(f"{words} كلمة. الكلمات البرتقالي ({unsure}) محتاجة مراجعة.", f"{words} words. The {unsure} orange ones deserve a check.")
                      if unsure else L(f"{words} كلمة، وكلها واضحة.", f"{words} words, all clear."))
        note.setObjectName("soft")
        col.addWidget(note)
        col.addWidget(self.box, 1)
        row = QHBoxLayout()
        row.addWidget(primary(L("انسخ الكل", "Copy all"), self._copy))
        row.addWidget(plain(L("احفظ كملف نصي…", "Save as text…"), self._save))
        row.addStretch()
        row.addWidget(plain(L("إغلاق", "Close"), self.accept))
        col.addLayout(row)

    def _copy(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(self.box.toPlainText())
        self.accept()

    def _save(self):
        f = QFileDialog.getSaveFileName(self, "", "text.txt", "*.txt")[0]
        if f:
            Path(f).write_text(self.box.toPlainText(), "utf-8-sig")


# ---------------------------------------------------------------- command palette

class Palette(QDialog):
    """Type what you want to do, in Arabic or English."""
    run = Signal(object)

    def __init__(self, parent, commands, extra=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.commands, self.extra = commands, extra
        self.setObjectName("floating")
        self.resize(560, 430)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 12, 12, 12)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(L("عايز تعمل إيه؟ مثلًا: دمج، توقيع، 12 (صفحة)، أو أي كلمة في الملف", "What would you like to do? e.g. merge, sign, 12 (page), or any word"))
        self.edit.setMinimumHeight(42)
        self.edit.textChanged.connect(self._filter)
        self.edit.installEventFilter(self)
        self.list = QListWidget()
        self.list.setIconSize(QSize(20, 20))
        self.list.itemClicked.connect(self._go)
        col.addWidget(self.edit)
        col.addWidget(self.list, 1)
        self._filter("")
        self.edit.setFocus()

    def _filter(self, text):
        self.list.clear()
        q = _fold(text, True)[0].strip()
        scored = []
        for i, c in enumerate(self.commands):
            hay = _fold(f"{c['ar']} {c['en']} {c.get('words', '')}", True)[0]
            parts = q.split()
            if all(p in hay for p in parts):
                first = _fold(c[ui.lang()], True)[0]
                scored.append((0 if first.startswith(q) else 1 if q in first else 2, i, c))
        items = [c for _, _, c in sorted(scored, key=lambda t: t[:2])]
        if self.extra and q:
            items = items[:7] + self.extra(text.strip()) if items else self.extra(text.strip())
        for c in items:
            it = QListWidgetItem(ui.icon(c["icon"]), c[ui.lang()] + (f"    {c['key']}" if c.get("key") else ""))
            it.setData(Qt.ItemDataRole.UserRole, c["do"])
            self.list.addItem(it)
        self.list.setCurrentRow(0)

    def _go(self, it):
        if it:
            do = it.data(Qt.ItemDataRole.UserRole)
            self.close()
            self.run.emit(do)

    def eventFilter(self, o, e):
        if e.type() == e.Type.KeyPress:
            if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.list.count():
                self.list.setCurrentRow((self.list.currentRow() + (1 if e.key() == Qt.Key.Key_Down else -1)) % self.list.count())
                return True
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._go(self.list.currentItem())
                return True
        return super().eventFilter(o, e)
