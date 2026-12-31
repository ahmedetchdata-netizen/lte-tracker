"""Draws the two words that qalam/ocrtable.py puts beside a cell that is hard to read: python packaging/make_words.py

The program ships the pictures (assets/words.npz): it reads in the background, where nothing may be drawn on a PDF."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

import numpy as np  # noqa: E402
import pymupdf  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from qalam.textengine import Overlay, TextStyle, layout  # noqa: E402

app = QGuiApplication([])
out = {}
for name, text, style in (("ara", "رقم", TextStyle("Noto Naskh Arabic", 12)), ("eng", "No", TextStyle("Tinos", 13))):
    line = layout(text, style).lines[0]
    page = pymupdf.open().new_page(width=line.width + 2, height=22)
    o = Overlay(page)
    o.line(line, style, 1, 15)
    o.commit()
    k = 80 / page.rect.height
    px = page.get_pixmap(matrix=pymupdf.Matrix(k, k), colorspace=pymupdf.csGRAY, alpha=False)
    out[name] = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width]
np.savez_compressed(root / "assets" / "words.npz", **out)
print({k: v.shape for k, v in out.items()})
