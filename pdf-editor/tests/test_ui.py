"""Drives the real window: mouse, keyboard, and every command in the palette."""
import sys
import time
from pathlib import Path

import pymupdf
import pytest
from PySide6.QtCore import QMimeData, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QLineEdit, QToolButton

from qalam import ui
from qalam.dialogs import MergeDialog, PrivacyDialog, SignatureDialog, TextDialog, stamp_png
from qalam.document import Document
from qalam.live import Recognizer
from qalam.textengine import TextStyle

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
BODY = ("اجتمع مجلس الإدارة يوم الأحد الموافق 15/03/2024 لمناقشة الميزانية\nرقم التليفون 01012345678 والبريد owner@example.com\n"
        "The next meeting is on 10 December 2024")


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance()
    a.setStyle("Fusion")
    ui.setup_app(a)
    return a


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    monkeypatch.setenv("QALAM_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(ui, "_settings", None)      # each test starts with fresh settings
    from qalam.app import Window
    problems = []
    monkeypatch.setattr(Window, "report", lambda self, e: problems.append(e))
    monkeypatch.setattr(sys, "excepthook", lambda kind, e, tb: problems.append(e))      # slots and timers
    monkeypatch.setattr(Window, "_ask_save", lambda self, v: "drop", raising=False)
    r = Recognizer()
    w = Window(r)
    w.problems = problems
    w.resize(1280, 820)
    w.show()
    yield w
    r.stop()
    w.hide()
    w.deleteLater()
    app.processEvents()


def spin(until=None, limit=0.25):
    end = time.time() + limit
    while time.time() < end:
        QApplication.processEvents()
        if until and until():
            return True
        time.sleep(0.004)
    return not until


def sample(folder, name="ملف.pdf", pages=2):
    d = Document.blank(pages)
    d.add_text(0, (60, 80, 535, 300), BODY, TextStyle("Noto Naskh Arabic", 14, line_height=2))
    d.add_image(0, (80, 420, 230, 500), stamp_png("OK", "#2f7d46", False))
    if pages > 1:
        d.add_text(1, (60, 80, 535, 300), "الصفحة الثانية", TextStyle("Cairo", 20))
    f = str(folder / name)
    d.save(f)
    d.close()
    return f


def scan(folder, name="scan.png"):
    d = pymupdf.open(sample(folder, "_src.pdf", 1))
    f = folder / name
    f.write_bytes(d[0].get_pixmap(dpi=200, alpha=False).tobytes("png"))
    return str(f)


def pt(c, n, x, y):
    return c.to_view(n, (x, y, x + 1, y + 1)).topLeft().toPoint()


def drag(c, a, b):
    vp = c.viewport()
    QTest.mousePress(vp, LEFT, NONE, a)
    for i in range(1, 7):
        QTest.mouseMove(vp, a + (b - a) * i / 6)
        QApplication.processEvents()
    QTest.mouseRelease(vp, LEFT, NONE, b)
    spin(limit=0.05)


def click(c, p, double=False):
    (QTest.mouseDClick if double else QTest.mouseClick)(c.viewport(), LEFT, NONE, p)
    spin(limit=0.05)


def opened(win, f):
    assert win.open_files([f])
    spin(limit=0.15)
    c = win.view.canvas
    c.set_fit("page")
    spin(limit=0.1)
    return c


def test_select_copy_and_mark(win, tmp_path):
    c = opened(win, sample(tmp_path))
    ln = c.lines(0)[0]
    drag(c, pt(c, 0, ln.rect.x1 - 1, ln.baseline - 4), pt(c, 0, ln.rect.x0 + 1, ln.baseline - 4))
    assert c.selected_text().split() == ln.text.split()
    c.copy()
    assert QGuiApplication.clipboard().text().split() == ln.text.split()
    c._mark(c.sel, "highlight", (1, 0.9, 0.2))
    assert len(c.annots(0)) == 1
    win.undo()
    assert not c.annots(0)
    win.redo()
    assert len(c.annots(0)) == 1
    assert not win.problems


def test_edit_in_place_and_escape(win, tmp_path):
    c = opened(win, sample(tmp_path))
    ln = c.lines(0)[2]
    click(c, pt(c, 0, ln.rect.x0 + 40, ln.baseline - 4), True)
    assert c.editor and c.editor.toPlainText() in ln.text.split()       # the word, not the line
    c.cancel_editor()
    c.edit_lines(0, [ln])
    assert c.editor.toPlainText() == ln.text
    QTest.keyClick(c.editor, Qt.Key.Key_Escape)
    assert not c.editor and not c.doc.dirty
    c.edit_lines(0, [ln])
    c.editor.setPlainText("The meeting moved to 5 January 2025")
    click(c, pt(c, 0, 300, 700))
    assert not c.editor
    assert "The meeting moved to 5 January 2025" in [x.text for x in c.lines(0)]


def test_picture_move_resize_delete(win, tmp_path):
    c = opened(win, sample(tmp_path))
    r = c.images(0)[0]["rect"]
    mid = pt(c, 0, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
    click(c, mid)
    assert c.sel["kind"] == "image"
    drag(c, mid, mid + QPoint(40, 60))
    s = c.images(0)[0]["rect"]
    assert abs(s.width - r.width) < 1 and s.y0 > r.y0 + 20
    corner = c.to_view(0, c.sel["rect"]).bottomRight().toPoint()
    drag(c, corner, corner + QPoint(50, 40))
    assert c.images(0)[0]["rect"].width > s.width + 10
    QTest.keyClick(c, Qt.Key.Key_Delete)
    assert not c.images(0)
    assert not win.problems


@pytest.mark.parametrize("tool", ["pen", "rect", "ellipse", "line", "arrow", "highlight", "whiteout", "redact"])
def test_drawing_tools(win, tmp_path, tool):
    c = opened(win, sample(tmp_path))
    win.use_tool(tool)
    before = c.doc.version
    drag(c, pt(c, 0, 90, 100), pt(c, 0, 400, 180))
    assert c.doc.version > before
    assert not win.problems


def test_new_text_box(win, tmp_path):
    c = opened(win, sample(tmp_path))
    win.use_tool("text")
    click(c, pt(c, 0, 200, 600))
    assert c.editor
    c.editor.setPlainText("كلام جديد 123")
    c.commit_editor()
    assert "كلام جديد 123" in [x.text for x in c.lines(0)]


def test_form_field(win, tmp_path, monkeypatch):
    c = opened(win, sample(tmp_path))
    c.doc.add_field(0, (100, 600, 300, 625), "text", "name")
    c.refresh()
    click(c, pt(c, 0, 150, 612))
    box = QApplication.focusWidget() if isinstance(QApplication.focusWidget(), QLineEdit) else c.viewport().findChild(QLineEdit)
    assert box is not None
    box.setText("أحمد محمود")
    QTest.keyClick(box, Qt.Key.Key_Return)
    spin(limit=0.1)
    assert c.widgets(0)[0]["value"] == "أحمد محمود"


def test_search_replace(win, tmp_path):
    c = opened(win, sample(tmp_path))
    v = win.view
    v.find_edit.setText("الاداره")       # no hamza, no dots: still found
    v.search()
    assert spin(lambda: len(c.hits) == 1, 3)
    assert not win.problems


def test_live_text_on_a_scan(win, tmp_path):
    c = opened(win, scan(tmp_path))
    assert spin(lambda: c.live, 30), "the scan was not read by itself"
    texts = [x.text for x in c.lines(0)]
    assert BODY.split("\n")[2] in texts
    ln = next(x for x in c.lines(0) if x.text == BODY.split("\n")[2])
    c.edit_lines(0, [ln])
    c.editor.setPlainText("The next meeting is on 25 May 2025")
    c.commit_editor()
    assert "The next meeting is on 25 May 2025" in [x.text for x in c.lines(0)]
    assert not win.problems


def test_paste_and_drop(win, tmp_path):
    c = opened(win, sample(tmp_path))
    n = len(c.images(0))
    from PySide6.QtGui import QImage
    img = QImage(80, 60, QImage.Format.Format_RGB32)
    img.fill(0xFF3366CC)
    QGuiApplication.clipboard().setImage(img)
    c.paste()
    if c.tool == "place":
        click(c, pt(c, 0, 300, 650))
    assert len(c.images(0)) == n + 1
    m = QMimeData()
    m.setUrls([QUrl.fromLocalFile(sample(tmp_path, "b.pdf"))])
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QDropEvent
    win.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, m, LEFT, NONE))
    assert len(win.views()) == 2


def test_original_language_and_theme(win, tmp_path):
    c = opened(win, sample(tmp_path))
    c.run(c.doc.delete_pages, [1])
    c.show_original(True)
    spin(limit=0.1)
    c.show_original(False)
    for turn in (win.toggle_dark, win.switch_language, win.toggle_night, win.toggle_dark, win.switch_language):
        turn()
        spin(limit=0.1)
        assert len(win.views()) == 1 and len(win.view.doc) == 1
    assert not win.problems


def test_recovery(win, tmp_path, monkeypatch):
    c = opened(win, sample(tmp_path))
    c.run(c.doc.add_text, 0, (60, 600, 500, 700), "شغل متحفظش", TextStyle("Cairo", 14))
    win.autosave()
    monkeypatch.setattr("qalam.app.confirm", lambda *a, **k: True)
    n = len(win.views())
    f = next(win._recovery().glob("*.pdf"))
    (f.parent / "gone.pdf").write_bytes(f.read_bytes())      # as left behind by a crash
    win.offer_recovery()
    assert len(win.views()) > n
    assert any("شغل متحفظش" in x.text for x in win.views()[-1].canvas.lines(0))


def _accept(seen):
    """Answers whatever dialog is open the way a person would."""
    menu = QApplication.activePopupWidget()
    if menu:
        menu.close()
    d = QApplication.activeModalWidget()
    if not isinstance(d, QDialog):
        return
    seen.append(type(d).__name__)
    if isinstance(d, ui.Form):
        for k, x in d.widgets.items():
            if isinstance(x, QLineEdit) and not x.text() and k != "pages":
                x.setText("1234")
            if isinstance(x, QComboBox) and x.isEditable() and not x.currentText():
                x.setEditText("1234")
        d.accept()
        if d.isVisible():
            d.reject()
    elif isinstance(d, SignatureDialog):
        d._use(stamp_png("إمضاء", "#203a8f", False))
    elif isinstance(d, (MergeDialog, PrivacyDialog, TextDialog)):
        d.accept()
    else:
        d.accept()


def test_closed_while_a_page_is_due(win, tmp_path):
    """A page that was to be drawn when its file was closed is let go."""
    opened(win, sample(tmp_path, pages=3))
    v = win.view
    v.canvas.pix.clear()
    v.canvas.timer.start()
    v.thumbs.done.clear()
    v.thumbs.timer.start()
    v.doc.dirty = False
    win.close_tab(0)
    spin(limit=0.2)
    assert not win.problems


@pytest.mark.parametrize("part", range(4))
def test_every_command(win, tmp_path, monkeypatch, part):
    """No command in the palette may fail on an ordinary file."""
    f = sample(tmp_path, pages=3)
    out = tmp_path / "out"
    out.mkdir()
    count = iter(range(10**6))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *a, **k: (str(out / f"{next(count)}{Path(a[2] if len(a) > 2 else 'x.pdf').suffix or '.pdf'}"), "")))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *a, **k: (f if ".pdf" in " ".join(map(str, a[1:])).lower() else scan(tmp_path), "")))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([scan(tmp_path)], "")))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(out)))
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda *a: True))
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter

    def printed(self):
        self.printer().setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        self.printer().setOutputFileName(str(out / "printed.pdf"))
        return True
    monkeypatch.setattr(QPrintDialog, "exec", printed)
    seen, ran = [], []
    t = QTimer()
    t.timeout.connect(lambda: _accept(seen))
    t.start(15)
    opened(win, f)
    names = [x["en"] for x in win.commands()]
    for i, name in enumerate(names):
        if i % 4 != part:
            continue
        while win.tabs.count() > 1:
            win.tabs.widget(1).doc.dirty = False
            win.close_tab(1)
        if not win.view or len(win.view.doc) < 3:
            if win.view:
                win.view.doc.dirty = False
                win.close_tab(0)
            opened(win, f)
        cmd = next((x for x in win.commands() if x["en"] == name), None)
        if not cmd:
            continue
        cmd["do"]()
        spin(lambda: not win.job, 40)
        spin(limit=0.03)
        ran.append(name)
        assert not win.problems, (name, win.problems)
        if win.view and win.view.canvas.tool != "smart":
            win.use_tool("smart")
    t.stop()
    assert len(ran) > 5
    print(part, ran, seen)


@pytest.mark.parametrize("width", [860, 1024, 1093, 1280])
@pytest.mark.parametrize("lang", ["ar", "en"])
def test_narrow_window(win, tmp_path, width, lang):
    """The page opens as wide as the window, and every tool is in reach without scrolling."""
    ui.settings().setValue("lang", lang)
    try:
        win.rebuild()
        win.resize(width, 600)
        win.open_files([sample(tmp_path)])
        for _ in range(20):
            QApplication.processEvents()
        c = win.view.canvas
        assert win.width() == width
        assert c.pages[0][2] == pytest.approx(c.viewport().width(), abs=60)
        area = win.tool_area
        for b in area.widget().findChildren(QToolButton, "tool"):
            x = b.mapTo(area, QPoint(0, 0)).x()
            assert 0 <= x and x + b.width() <= area.width(), b.accessibleName()
            assert b.width() >= b.sizeHint().width(), b.accessibleName()
    finally:
        ui.settings().setValue("lang", "ar")
