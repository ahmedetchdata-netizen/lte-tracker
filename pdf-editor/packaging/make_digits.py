"""Draws the digit shapes that qalam/digits.py compares with: python packaging/make_digits.py font.ttf ...

The fonts are only needed here; the program ships the small pictures (assets/digits.npz)."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

import numpy as np  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QImage, QPainter  # noqa: E402

from qalam.digits import fit  # noqa: E402
from qalam.scan import gray  # noqa: E402

app = QGuiApplication([])
shapes, ratios, names = [], [], []
for file in sys.argv[1:]:
    family = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(file))[0]
    for bold in (False, True):
        font = QFont(family)
        font.setPixelSize(80)
        font.setBold(bold)
        for d in "0123456789":
            img = QImage(120, 140, QImage.Format.Format_Grayscale8)
            img.fill(255)
            p = QPainter(img)
            p.setFont(font)
            p.drawText(30, 100, d)
            p.end()
            a, ratio = fit(1 - gray(img) / 255)
            shapes.append(np.round(a * 255))
            ratios.append(ratio)
            names.append(int(d))
np.savez_compressed(root / "assets" / "digits.npz", shapes=np.array(shapes, np.uint8), ratios=np.array(ratios, np.float32),
                    names=np.array(names, np.uint8))
print(len(names), "shapes")
