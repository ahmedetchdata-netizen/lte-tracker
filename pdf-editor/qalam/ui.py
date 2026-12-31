"""Look and language shared by every window."""
from __future__ import annotations

import contextlib
import os
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QRectF, QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPixmap, QStandardItemModel
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget)

from .paths import resource

APP = "Qalam"


def data_dir() -> Path:
    d = Path(os.environ.get("QALAM_DATA") or
             QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)) / APP
    d.mkdir(parents=True, exist_ok=True)
    return d


_settings = None


def settings() -> QSettings:
    global _settings
    if _settings is None:
        _settings = QSettings(str(data_dir() / "settings.ini"), QSettings.Format.IniFormat)
    return _settings


def lang() -> str:
    return settings().value("lang", "ar")


def L(ar: str, en: str) -> str:
    return ar if lang() == "ar" else en


def dark() -> bool:
    return settings().value("dark", "0") == "1"


LIGHT = {"bg": "#f3f1ec", "canvas": "#e4e1da", "surface": "#fffefb", "line": "#dcd7cc", "text": "#22252e",
         "soft": "#6d6a63", "accent": "#23408e", "accent_soft": "#e3e8f6", "warm": "#d98a1f", "danger": "#b3372b"}
DARK = {"bg": "#1a1c22", "canvas": "#111317", "surface": "#24272f", "line": "#373b46", "text": "#ecebe6",
        "soft": "#a3a29c", "accent": "#8fa8f0", "accent_soft": "#323b57", "warm": "#eaa94b", "danger": "#ec8277"}


def C(name: str) -> str:
    return (DARK if dark() else LIGHT)[name]


def stylesheet() -> str:
    return f"""
    * {{ font-family: Tajawal; font-size: 11pt; color: {C('text')}; }}
    QMainWindow, QDialog, #page {{ background: {C('bg')}; }}
    QToolTip {{ background: {C('text')}; color: {C('surface')}; border: 0; padding: 5px 8px; }}
    #bar, #toolrow {{ background: {C('surface')}; border: 0; border-bottom: 1px solid {C('line')}; }}
    QToolButton {{ border: 0; border-radius: 8px; padding: 5px 7px; background: transparent; }}
    QToolButton:hover {{ background: {C('accent_soft')}; }}
    QToolButton:checked {{ background: {C('accent_soft')}; color: {C('accent')}; }}
    QToolButton:focus, QPushButton:focus {{ outline: 0; border: 1px solid {C('accent')}; }}
    QToolButton:disabled {{ color: {C('line')}; }}
    QToolButton::menu-indicator {{ image: none; }}
    #tool {{ font-size: 9.5pt; padding: 5px 6px 3px 6px; min-width: 54px; }}
    #tool[tight="true"] {{ padding: 5px 2px 3px 2px; min-width: 30px; }}
    #floating {{ background: {C('surface')}; border: 1px solid {C('line')}; border-radius: 12px; }}
    QPushButton {{ background: {C('surface')}; border: 1px solid {C('line')}; border-radius: 9px; padding: 7px 16px; }}
    QPushButton:hover {{ border-color: {C('accent')}; }}
    QPushButton#primary {{ background: {C('accent')}; color: {'#14171f' if dark() else '#ffffff'}; border-color: {C('accent')}; font-weight: bold; }}
    QPushButton#card {{ text-align: center; border-radius: 16px; padding: 14px; }}
    QPushButton#link {{ border: 0; background: transparent; color: {C('accent')}; padding: 3px 8px; }}
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{ background: {C('surface')};
        border: 1px solid {C('line')}; border-radius: 8px; padding: 5px 8px; selection-background-color: {C('accent')}; selection-color: {C('surface')}; }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {C('accent')}; }}
    QComboBox::drop-down {{ border: 0; width: 22px; }}
    QComboBox::down-arrow {{ image: url("{resource('icons', 'chevron-down-grey.svg').as_posix()}"); width: 14px; height: 14px; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator, QListWidget::indicator {{ width: 17px; height: 17px; border: 1.5px solid {C('soft')}; border-radius: 5px; background: {C('surface')}; }}
    QCheckBox::indicator:checked, QListWidget::indicator:checked {{ background: {C('accent')}; border-color: {C('accent')}; image: url("{resource('icons', 'tick.svg').as_posix()}"); }}
    QComboBox QAbstractItemView {{ background: {C('surface')}; border: 1px solid {C('line')}; selection-background-color: {C('accent_soft')}; selection-color: {C('text')}; }}
    #command {{ border-radius: 17px; padding: 6px 16px; background: {C('bg')}; color: {C('soft')}; text-align: center; }}
    QListWidget, QTreeWidget {{ background: transparent; border: 0; outline: 0; }}
    QListWidget::item, QTreeWidget::item {{ border-radius: 8px; padding: 5px; }}
    QListWidget::item:selected, QTreeWidget::item:selected {{ background: {C('accent_soft')}; color: {C('text')}; }}
    QMenu {{ background: {C('surface')}; border: 1px solid {C('line')}; border-radius: 10px; padding: 6px; }}
    QMenu::item {{ padding: 7px 26px 7px 26px; border-radius: 7px; }}
    QMenu::item:selected {{ background: {C('accent_soft')}; }}
    QMenu::item:disabled {{ color: {C('soft')}; }}
    QMenu::separator {{ height: 1px; background: {C('line')}; margin: 5px 10px; }}
    #side {{ background: {C('surface')}; border: 0; }}
    #banner {{ background: {C('accent_soft')}; border-radius: 12px; }}
    #soft {{ color: {C('soft')}; }}
    #h1 {{ font-size: 25pt; font-weight: bold; }}
    #h2 {{ font-size: 13pt; font-weight: bold; }}
    QTabBar::tab {{ background: transparent; padding: 7px 14px; border-bottom: 2px solid transparent; color: {C('soft')}; }}
    QTabBar::tab:selected {{ color: {C('text')}; border-bottom: 2px solid {C('accent')}; }}
    #side QTabBar::tab {{ padding: 7px 9px; }}
    QToolBar {{ border: 0; }}
    QTabBar::close-button {{ image: url("{resource('icons', 'x-grey.svg').as_posix()}"); subcontrol-position: right; margin: 2px; border-radius: 5px; }}
    QTabBar::close-button:hover {{ background: {C('accent_soft')}; }}
    QTabWidget::pane {{ border: 0; }}
    QScrollBar:vertical {{ width: 12px; background: transparent; }} QScrollBar:horizontal {{ height: 12px; background: transparent; }}
    QScrollBar::handle {{ background: {C('soft')}; border-radius: 4px; margin: 2px; min-height: 36px; min-width: 36px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; width: 0; height: 0; }}
    QProgressBar {{ border: 0; border-radius: 4px; background: {C('line')}; height: 8px; text-align: center; font-size: 1pt; color: transparent; }}
    QProgressBar::chunk {{ background: {C('accent')}; border-radius: 4px; }}
    """


def load_fonts():
    for f in resource("fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(f))


_icons: dict = {}


def icon(name: str, color: str | None = None) -> QIcon:
    color = color or C("text")
    key = (name, color)
    if key not in _icons:
        svg = resource("icons", name + ".svg").read_text("utf-8")

        def draw(col):
            r = QSvgRenderer(QByteArray(svg.replace("currentColor", col).replace('stroke-width="2"', 'stroke-width="1.8"').encode()))
            px = QPixmap(72, 72)
            px.fill(Qt.GlobalColor.transparent)
            p = QPainter(px)
            r.render(p, QRectF(0, 0, 72, 72))
            p.end()
            return px
        ic = QIcon(draw(color))
        ic.addPixmap(draw(C("line")), QIcon.Mode.Disabled)
        ic.addPixmap(draw(C("accent")), QIcon.Mode.Normal, QIcon.State.On)
        _icons[key] = ic
    return _icons[key]


def forget_icons():
    _icons.clear()


def app_icon() -> QIcon:
    return QIcon(str(resource("app.png")))


def button(ic: str, tip: str, slot=None, text: str = "", checkable=False, size=20, color=None) -> QToolButton:
    b = QToolButton()
    if ic:
        b.setIcon(icon(ic, color))
        b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if ic else Qt.ToolButtonStyle.ToolButtonTextOnly)
    if slot:
        b.clicked.connect(lambda *_: slot())
    return b


def dot(color: str, tip: str, slot) -> QToolButton:
    px = QPixmap(48, 48)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(QColor(0, 0, 0, 60))
    p.drawEllipse(5, 5, 38, 38)
    p.end()
    b = QToolButton()
    b.setIcon(QIcon(px))
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda *_: slot())
    return b


class FloatingBar(QFrame):
    """The little toolbar that appears next to whatever is selected."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("floating")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if lang() == "ar" else Qt.LayoutDirection.LeftToRight)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(6, 4, 6, 4)
        self.row.setSpacing(1)
        sh = QGraphicsDropShadowEffect(self)
        sh.setBlurRadius(22)
        sh.setOffset(0, 4)
        sh.setColor(QColor(0, 0, 0, 70))
        self.setGraphicsEffect(sh)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def add(self, *a, **k):
        b = button(*a, **k)
        self.row.addWidget(b)
        return b

    def add_dot(self, *a):
        self.row.addWidget(dot(*a))

    def add_widget(self, w):
        self.row.addWidget(w)
        return w

    def sep(self):
        f = QFrame()
        f.setFixedWidth(1)
        f.setStyleSheet(f"background:{C('line')};")
        self.row.addWidget(f)

    def place(self, target: QRectF, avoid_top=False):
        """Above the target when there is room, otherwise below; always on screen."""
        self.adjustSize()
        area = self.parentWidget().rect()
        x = target.center().x() - self.width() / 2
        y = target.top() - self.height() - 10
        if y < 6 or avoid_top:
            y = target.bottom() + 10
        if y + self.height() > area.height() - 6:
            y = max(6, min(area.height() - self.height() - 6, target.top() + 10))
        self.move(QPoint(int(max(6, min(x, area.width() - self.width() - 6))), int(y)))
        self.show()
        self.raise_()


class Toast(QLabel):
    """Short message that needs no click."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setStyleSheet(f"background:{C('text')}; color:{C('surface')}; border-radius:12px; padding:10px 18px;")
        self.hide()
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)

    def say(self, text: str, ms=2800):
        self.setText(text)
        self.adjustSize()
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 60)
        self.show()
        self.raise_()
        self.timer.start(ms)


class ColorButton(QPushButton):
    def __init__(self, color="#000000"):
        super().__init__()
        self.setFixedSize(46, 32)
        self.set(color)
        self.clicked.connect(self.pick)

    def set(self, color):
        self.color = QColor(color)
        self.setStyleSheet(f"background:{self.color.name()}; border:1px solid {C('line')}; border-radius:8px;")

    def pick(self):
        c = QColorDialog.getColor(self.color, self)
        if c.isValid():
            self.set(c)

    def value(self):
        return self.color.redF(), self.color.greenF(), self.color.blueF()


class FileField(QWidget):
    def __init__(self, filt):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        b = QPushButton(L("اختيار…", "Browse…"))
        b.clicked.connect(lambda: self.edit.setText(QFileDialog.getOpenFileName(self, "", "", filt)[0] or self.edit.text()))
        row.addWidget(self.edit, 1)
        row.addWidget(b)


class Form(QDialog):
    """A dialog described by a list of fields: (key, label, type, default[, extra])."""

    def __init__(self, parent, title: str, fields: list, ok: str = "", note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(430)
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 20, 22, 18)
        col.setSpacing(12)
        head = QLabel(title)
        head.setObjectName("h2")
        col.addWidget(head)
        if note:
            n = QLabel(note)
            n.setObjectName("soft")
            n.setWordWrap(True)
            col.addWidget(n)
        form = QFormLayout()
        form.setSpacing(10)
        col.addLayout(form)
        self.get: dict = {}
        self.widgets: dict = {}
        for key, label, kind, default, *extra in fields:
            w, get = self._make(kind, default, extra[0] if extra else None)
            self.get[key], self.widgets[key] = get, w
            if kind == "check":
                w.setText(label)
                form.addRow(w)
            else:
                form.addRow(label, w)
        self.error = QLabel()
        self.error.setStyleSheet(f"color:{C('danger')}")
        self.error.setWordWrap(True)
        self.error.hide()
        col.addWidget(self.error)
        box = QDialogButtonBox()
        go = box.addButton(ok or L("تمام", "OK"), QDialogButtonBox.ButtonRole.AcceptRole)
        go.setObjectName("primary")
        go.setDefault(True)
        box.addButton(L("إلغاء", "Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        box.accepted.connect(self._check)
        box.rejected.connect(self.reject)
        col.addWidget(box)
        self.validate = None

    def _make(self, kind, default, extra):
        if kind in ("text", "password", "pages"):
            w = QLineEdit(str(default or ""))
            if kind == "password":
                w.setEchoMode(QLineEdit.EchoMode.Password)
            if kind == "pages":
                w.setPlaceholderText(L("كل الصفحات، أو مثلًا: 1-3, 7", "All pages, or e.g. 1-3, 7"))
            return w, w.text
        if kind == "multiline":
            w = QPlainTextEdit(str(default or ""))
            w.setMaximumHeight(110)
            return w, w.toPlainText
        if kind == "int":
            w = QSpinBox()
            w.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            w.setRange(*(extra or (0, 9999)))
            w.setValue(default)
            return w, w.value
        if kind == "float":
            w = QDoubleSpinBox()
            w.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            w.setRange(*(extra or (0, 9999)))
            w.setValue(default)
            return w, w.value
        if kind == "choice":
            w = QComboBox()
            for value, label in extra:
                w.addItem(label, value)
            w.setCurrentIndex(max(0, w.findData(default)))
            return w, w.currentData
        if kind == "check":
            w = QCheckBox()
            w.setChecked(bool(default))
            return w, w.isChecked
        if kind == "color":
            w = ColorButton(default)
            return w, w.value
        if kind == "file":
            w = FileField(extra or "")
            return w, w.edit.text
        raise ValueError(kind)

    def values(self) -> dict:
        return {k: g() for k, g in self.get.items()}

    def _check(self):
        if self.validate:
            msg = self.validate(self.values())
            if msg:
                self.error.setText(msg)
                self.error.show()
                return
        self.accept()


def ask(parent, title, fields, ok="", note="", validate=None) -> dict | None:
    f = Form(parent, title, fields, ok, note)
    f.validate = validate
    return f.values() if f.exec() else None


def confirm(parent, title: str, text: str, yes: str, danger=False) -> bool:
    return ask(parent, title, [], yes, text) is not None


def to_clipboard(text: str, html: str):
    """Text with a formatted twin. The object comes from Qt: one made in Python is still on the clipboard
    when the program closes, and freeing it after Python has ended is a crash."""
    model = QStandardItemModel(1, 1)
    data = model.mimeData([model.index(0, 0)])
    data.clear()
    data.setText(text)
    data.setHtml(html)
    QGuiApplication.clipboard().setMimeData(data)


def tell(parent, title: str, text: str):
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.setMinimumWidth(380)
    col = QVBoxLayout(d)
    col.setContentsMargins(22, 20, 22, 18)
    head = QLabel(title)
    head.setObjectName("h2")
    body = QLabel(text)
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    b = QPushButton(L("تمام", "OK"))
    b.setObjectName("primary")
    b.clicked.connect(d.accept)
    col.addWidget(head)
    col.addWidget(body)
    col.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
    d.exec()


def setup_app(app: QApplication):
    load_fonts()
    apply_theme(app)


def apply_theme(app: QApplication):
    forget_icons()
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft if lang() == "ar" else Qt.LayoutDirection.LeftToRight)
    app.setFont(QFont("Tajawal", 11))
    app.setStyleSheet(stylesheet())


@contextlib.contextmanager
def busy():
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()
