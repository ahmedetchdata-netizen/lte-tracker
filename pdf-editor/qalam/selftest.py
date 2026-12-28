"""`Qalam.exe --self-test result.json`: checks that a packaged build is complete."""
from __future__ import annotations

import json
import os
import tempfile
import traceback
from pathlib import Path


def run(target: str) -> int:
    steps, ok = {}, True

    def step(name, f):
        nonlocal ok
        try:
            steps[name] = f() or "ok"
        except Exception:
            ok = False
            steps[name] = "FAILED\n" + traceback.format_exc()

    folder = Path(tempfile.mkdtemp(prefix="قلم-تجربة-"))
    os.environ["QALAM_DATA"] = str(folder)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    text = "تم توقيع العقد رقم 4587 بتاريخ 15/03/2024\nPayment is due within 30 days"

    def write():
        from .document import Document
        from .textengine import TextStyle
        d = Document.blank(1)
        d.add_text(0, (60, 80, 540, 300), text, TextStyle("Noto Naskh Arabic", 18, line_height=2))
        assert [x.text for x in d.lines(0)] == text.split("\n"), [x.text for x in d.lines(0)]
        d.save(str(folder / "محرر.pdf"))
        d = Document.open(str(folder / "محرر.pdf"))
        d.replace_lines(0, [d.lines(0)[0]], "نص جديد", d.style_of(d.lines(0)[0]))
        assert d.lines(0)[0].text == "نص جديد"
        d.export_docx([0], str(folder / "a.docx"))

    def read():
        import pymupdf

        from .ocr import recognize
        f = folder / "صفحة.png"
        f.write_bytes(pymupdf.open(str(folder / "محرر.pdf"))[0].get_pixmap(dpi=250).tobytes("png"))
        got = recognize(str(f)).text
        assert all(x in got for x in text.split("\n")), got
        return got

    def window():
        from PySide6.QtWidgets import QApplication

        from . import ui
        from .app import Window
        from .live import Recognizer
        app = QApplication.instance() or QApplication([])
        app.setStyle("Fusion")
        ui.setup_app(app)
        reader = Recognizer()
        w = Window(reader)
        w.show()
        assert w.open_files([str(folder / "محرر.pdf")])
        for _ in range(40):
            app.processEvents()
        w.grab().save(target + ".png")
        assert w.view.canvas.pix
        from PySide6.QtPrintSupport import QPrinter
        assert QPrinter.PrinterMode.HighResolution
        reader.stop()

    step("write", write)
    step("window", window)
    step("ocr", read)
    Path(target).write_text(json.dumps({"ok": ok, "steps": steps}, ensure_ascii=False, indent=1), "utf-8")
    return 0 if ok else 1
