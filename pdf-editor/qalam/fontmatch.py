"""Finds the font of scanned words by drawing them in every likely one and comparing."""
from __future__ import annotations

from collections import namedtuple

import numpy as np
import pymupdf
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter

from .scan import blur, gray, to_png
from .textengine import Overlay, TextStyle, fonts, layout

Look = namedtuple("Look", "family bold size baseline likeness")      # size in ink pixels, baseline from the top of the ink picture
Match = namedtuple("Match", "score likeness size middle rise")       # rise: from the middle of the letters down to the baseline, in sizes

LATIN = ("Arimo", "Tinos", "Cousine", "Cairo", "Tajawal", "Almarai", "Arial", "Times New Roman", "Calibri", "Carlito", "Segoe UI",
         "Tahoma", "Verdana", "Cambria", "Courier New", "Trebuchet MS", "Georgia", "Aptos")
ARABIC = ("Noto Naskh Arabic", "Amiri", "Noto Sans Arabic", "Cairo", "Tajawal", "Almarai", "Arial", "Times New Roman",
          "Calibri", "Segoe UI", "Tahoma", "Simplified Arabic", "Traditional Arabic", "Sakkal Majalla", "Dubai")
RARE = {"Cairo", "Tajawal", "Almarai"}      # made for Arabic: English set in them is the exception
HIGH = 36


def _bounds(a):
    ys, xs = np.flatnonzero((a > 0.4).any(axis=1)), np.flatnonzero((a > 0.4).any(axis=0))
    return (int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1) if len(ys) else None


def _fitted(a, box, wide):
    img = QImage.fromData(to_png(a[box[1]:box[3], box[0]:box[2]] * 255))
    b = gray(img.scaled(wide, HIGH, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)) / 255
    return np.pad(b, 6)


def _steep(a) -> float:
    return float((np.diff(a, axis=0) ** 2).sum() + (np.diff(a, axis=1) ** 2).sum()) / max(1e-6, float((a * a).sum()))


def _spot(a) -> float:
    """The area that ink covers, however pale it is and whatever faint shine surrounds it."""
    aa = a * a
    return max(1e-6, float(aa.sum())) ** 3 / max(1e-9, float((aa * a).sum())) ** 2


def level(a, angle: float, cx: float, cy: float):
    """Turn a picture (0 to 1) about a point until lines that slope by `angle` are level."""
    if abs(angle) < 0.1:
        return a
    img = QImage.fromData(to_png(a * 255))
    out = QImage(img.size(), QImage.Format.Format_Grayscale8)
    out.fill(0)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.translate(cx, cy)
    p.rotate(-angle)
    p.translate(-cx, -cy)
    p.drawImage(QRect(0, 0, img.width(), img.height()), img)
    p.end()
    return gray(out) / 255


def compare(ink, text: str, rtl: bool, among=None) -> dict:
    """`ink` is a level picture of the words, 0 to 1. -> {(family, bold): Match}
    `among`: only these (family, bold)."""
    box = _bounds(ink)
    if box is None or not text.strip():
        return {}
    w, h = box[2] - box[0], box[3] - box[1]
    book, styles = fonts(), []
    for family in ARABIC if rtl else LATIN:
        slot = book.families.get(family)
        if not slot or not all(book.face(family)[0].has(c) for c in set(text) if c.isalpha()):
            continue
        styles += [(family, False)] + ([(family, True)] if (True, False) in slot else [])
    if among:
        styles = [x for x in styles if x in among]
    if not styles or min(w, h) < 5:
        return {}
    size = min(48.0, 48 * 900 / max(1.0, layout(text, TextStyle(styles[0][0], 48)).width))
    pitch = round(size * 2.4)
    lays = [layout(text, TextStyle(f, size, bold=b), None, rtl).lines[0] for f, b in styles]
    doc = pymupdf.open()
    page = doc.new_page(width=max(x.width for x in lays) + 3 * size, height=pitch * len(styles))
    o = Overlay(page)
    for i, (ln, (f, b)) in enumerate(zip(lays, styles)):
        o.line(ln, TextStyle(f, size, bold=b), size, i * pitch + 1.5 * size)
    o.commit()
    px = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
    drawn = 1 - np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32) / 255
    doc.close()
    wide = max(12, min(900, round(HIGH * w / h)))
    mine = blur(_fitted(ink, box, wide), 1.0)
    m, covers = mine - mine.mean(), _spot(mine)
    soft = None
    found = {}
    for i, (f, b) in enumerate(styles):
        row = drawn[i * pitch:(i + 1) * pitch]
        r = _bounds(row)
        if r is None:
            continue
        other = _fitted(row, r, wide)
        if soft is None:        # compare soft letters with soft ones
            soft = min((1.0, 1.4, 1.9, 2.5, 3.2, 4.0), key=lambda s: abs(np.log(_steep(blur(other, s)) / max(1e-6, _steep(mine)))))
        other = blur(other, soft)
        t = other - other.mean()
        like = float((m * t).sum() / max(1e-6, float(np.sqrt((m * m).sum() * (t * t).sum()))))
        kw, kh = w / (r[2] - r[0]), h / (r[3] - r[1])
        score = like - 0.05 * b - 0.04 * (not rtl and f in RARE) - 0.5 * abs(np.log(kw / kh)) - 0.25 * abs(np.log(covers / _spot(other)))
        part = 0.75 if w > 2 * h else 0.5
        k = kw ** part * kh ** (1 - part)
        found[f, b] = Match(score, like, size * k, (box[1] + box[3]) / 2, (1.5 * size - (r[1] + r[3]) / 2) / size)
    return found


def choose(found: dict, others=(), sure=1.0):
    """The best of these matches. `others` are [(matches, weight)] of words that should share the font: a
    short word looks like many. None if nothing looks like the words."""
    def total(key):
        votes = [(m[key].score, w) for m, w in ((found, sure), *others) if key in m]
        return sum(s * w for s, w in votes) / sum(w for _, w in votes)
    if not found:
        return None
    shared = set(found).intersection(*(m for m, _ in others if m)) or set(found)
    top = max(shared, key=total)
    own = max(found, key=lambda k: found[k].score)
    if found[own].likeness > 0.75 and found[own].score > found[top].score + (0.12 if sure >= 4 else 0.3):     # clearly set in something else
        top = own
    m = found[top]
    if (m.likeness < 0.45 or m.score < 0.2) and not any(x[top].likeness > 0.6 for x, w in others if top in x and w > 2):
        return None
    size = m.size
    if m.likeness < 0.86:       # not the very font: every word gives another size, so all of them are asked
        near = sorted([size, *(x[top].size for x, w in others if top in x and abs(x[top].size / size - 1) < 0.12)])
        size = (near[(len(near) - 1) // 2] + near[len(near) // 2]) / 2
    elif top != own or sure < 5:       # the size of longer words is measured better
        near = sorted(x[top].size for x, w in others if top in x and w > sure and abs(x[top].size / size - 1) < 0.2)
        if near:
            size = near[len(near) // 2]
    return Look(*top, size, m.middle + m.rise * size, m.likeness)


def best(ink, text: str, rtl: bool):
    return choose(compare(ink, text, rtl), sure=9)
