"""Reads ruled tables in scans and photos cell by cell.

Tesseract reads a page as running text: in a table it drops single digits, joins cells and takes
rules for letters. Here every cell is cut out, cleaned, turned to dark on white and put on a
line of its own; that sheet is read in one go.
"""
from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from . import digits
from .scan import _box, _paper, blobs, gray, grids, put_back, to_png

TALL = 42       # pixels from the top of the capitals to the bottom of the tails; reads best


def read_tables(even, plain, lang: str, dpi: int, cancel, folder: str) -> tuple:
    """-> (tables, lines, the page without what was read)"""
    found, move = grids(plain, dpi)
    found = [t for t in found if len(t.cells) > 2]
    if not found:
        return [], [], even
    flat = plain
    if move:
        img = QImage.fromData(to_png(plain))
        out = QImage(img.size(), QImage.Format.Format_RGB32)
        out.fill(0xFFFFFFFF)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setTransform(move)
        p.drawImage(0, 0, img)
        p.end()
        flat = gray(out)
    crops = []
    for t in found:
        for c in t.cells:
            got = _clean(flat, c.rect, dpi, 1)
            if got:
                crops.append((t, c, *got))
    lines = _read_cells(crops, flat, lang, dpi, cancel, folder) if crops else []
    home = put_back(found, move)        # a box in the level picture -> its place on the page
    for ln in lines:
        for w in ln.words:
            r = home(w.x, w.y, w.x + w.w, w.y + w.h)
            w.x, w.y, w.w, w.h = r.x0, r.y0, r.width, r.height
        r = home(ln.box[0], ln.box[1], ln.box[0] + ln.box[2], ln.box[1] + ln.box[3])
        ln.box = (r.x0, r.y0, r.width, r.height)
    rest = even.copy()
    for t in found:
        r, pad = t.rect, int(dpi * 0.03)
        for c in t.cells:
            r = r | c.rect
        y0, y1, x0, x1 = max(0, int(r.y0) - pad), int(r.y1) + pad, max(0, int(r.x0) - pad), int(r.x1) + pad
        rest[y0:y1, x0:x1] = np.percentile(rest, 92)
    return found, lines, rest


def _clean(g, rect, dpi, blur=1, ink=(0.85, 0.15)):
    """One cell as black on white: (picture, x and y of its corner, height of its letters), or None when empty."""
    i = max(2, round(dpi * 0.014))
    x, y = max(0, int(rect.x0) + i), max(0, int(rect.y0) + i)
    c = g[y:int(rect.y1) - i, x:int(rect.x1) - i]
    if min(c.shape) < 10:
        return None
    grainy = float(np.abs(np.diff(c, axis=1)).mean()) > 3       # paper grain, or the dots of a photographed screen
    if grainy and blur:
        c = _box(_box(c, blur, 0), blur, 1)

    def span(a):
        ground = float(np.median(a))
        return ground, ground - float(np.percentile(a, 0.15)), float(np.percentile(a, 99.85)) - ground
    ground, dark, light = span(c)
    if light > 1.3 * dark:      # light letters on a dark cell
        c = 255 - c
        ground, dark, _ = span(c)
    if dark < 18:
        return None
    c = np.where(_from_edges(c < ground - 0.3 * dark, max(3, int(dpi * 0.028))), ground, c)      # what is left of the rules
    if min(c.shape) > 60:
        c = c * (ground / np.clip(_paper(c, 40), 30, 255))
    ground, dark, _ = span(c)
    if dark < 18:
        return None
    full, none = ink
    c = np.clip((c - (ground - full * dark)) / ((full - none) * dark), 0, 1) * 255
    # keep what can be writing: no specks, no slivers of rules along the sides
    h, w = c.shape
    near, least = max(4, dpi * 0.045), max(4.0, (dpi * 0.012) ** 2)
    keep = []
    for x0, y0, x1, y1, n in blobs(c < 128):
        flat, slim = y1 - y0 <= 0.02 * dpi, x1 - x0 <= 0.02 * dpi
        side = (flat and (y0 < near or y1 > h - near)) or (slim and (x0 < near or x1 > w - near) and y1 - y0 > 0.02 * dpi)
        if n >= least and not side:
            keep.append((x0, y0, x1, y1))
    if not keep:
        return None
    m = max(3, round(dpi * 0.02))
    x0, y0 = max(0, min(k[0] for k in keep) - m), max(0, min(k[1] for k in keep) - m)
    x1, y1 = min(w, max(k[2] for k in keep) + m), min(h, max(k[3] for k in keep) + m)
    mask = np.zeros(c.shape, bool)
    for k in keep:
        mask[max(0, k[1] - 2):k[3] + 2, max(0, k[0] - 2):k[2] + 2] = True
    c = np.where(mask, c, 255)[y0:y1, x0:x1]
    return c, x + x0, y + y0, max(k[3] - k[1] for k in keep)


def _from_edges(ink, deep: int):
    """The ink that hangs together with the sides of the picture, down to a certain depth."""
    seen = np.zeros_like(ink)
    seen[0], seen[-1], seen[:, 0], seen[:, -1] = ink[0], ink[-1], ink[:, 0], ink[:, -1]
    zone = np.zeros_like(ink)
    zone[:deep] = zone[-deep:] = True
    zone[:, :deep] = zone[:, -deep:] = True
    room = ink & zone
    while True:
        more = seen.copy()
        more[1:] |= seen[:-1]
        more[:-1] |= seen[1:]
        more[:, 1:] |= seen[:, :-1]
        more[:, :-1] |= seen[:, 1:]
        more &= room
        if (more == seen).all():
            break
        seen = more
    # with the soft rim of a line
    wide = seen.copy()
    for ax in (0, 1):
        wide |= np.roll(seen, 1, ax) | np.roll(seen, -1, ax)
    return wide & zone


def _dash(c, usual) -> bool:
    ys, xs = np.nonzero(c < 128)
    h, w = np.ptp(ys) + 1, np.ptp(xs) + 1
    return h < 0.35 * usual and 1.2 * h < w < 1.5 * usual and len(ys) > 0.5 * h * w


def _read_cells(crops, flat, lang, dpi, cancel, folder) -> list:
    from .ocr import ARABIC_LETTER, Line, Word, _tidy
    big = [c[5] for c in crops if c[5] > 0.06 * dpi] or [c[5] for c in crops]
    usual = sorted(big)[len(big) // 2]
    out, todo = [], []
    for c in crops:
        if _dash(c[2], usual):
            ys, xs = np.nonzero(c[2] < 128)
            box = (c[3] + float(xs.min()), c[4] + float(ys.min()), float(np.ptp(xs)) + 1, float(np.ptp(ys)) + 1)
            # as tall as a letter, or the dash would count as tiny text
            word = Word("-", box[0], box[1] - 0.45 * usual, box[2], box[3] + 0.75 * usual, 95.0)
            out.append(_line(Line, [word], c))
        elif c[5] > 0.3 * usual:
            todo.append(c)
    if not todo:
        return out
    langs = ["ara+eng", "eng", "ara"] if lang == "ara+eng" else [lang]
    first = _sheet(todo, TALL / usual, langs, cancel, folder)
    # Arabic or Latin? Where a cell is hard to read, its column tells.
    script: dict = {}
    for (t, c, *_), (rows, _) in zip(todo, first):
        if _sure(rows) > 75:
            text = "".join(w.text for r in rows for w in r)
            n = script.setdefault((id(t), c.col), [0, 0])
            n[0] += len(ARABIC_LETTER.findall(text))
            n[1] += len(re.findall("[A-Za-z]", text))

    def pick(crop, rows, latin):
        n = script.get((id(crop[0]), crop[1].col), (0, 0))
        text = "".join(w.text for r in rows for w in r)
        return latin if latin and _sure(rows) < 75 and n[1] > 3 * n[0] and ARABIC_LETTER.search(text) else rows
    got = [pick(c, *pair) for c, pair in zip(todo, first)]
    weak = [i for i, rows in enumerate(got) if _sure(rows) < 70]
    if weak:        # once more, prepared differently
        again, back = [], []
        for i in weak:
            t, c = todo[i][:2]
            new = _clean(flat, c.rect, dpi, 2, (0.8, 0.3))
            if new:
                again.append((t, c, *new))
                back.append(i)
        for i, crop, pair in zip(back, again, _sheet(again, 0.75 * TALL / usual, langs, cancel, folder) if again else []):
            rows = pick(crop, *pair)
            if _sure(rows) > _sure(got[i]) + (15 if _sure(got[i]) > 50 else 3):
                got[i], todo[i] = rows, crop
    codes: dict = {}
    kept = []
    for c, rows in zip(todo, got):
        if not rows:
            continue
        best = max(w.conf for r in rows for w in r)
        rows = [[w for w in r if w.conf > min(60, best - 35) or len(w.text) > 2] for r in rows]     # specks
        rows = [r for r in rows if r]
        if len(rows) == 1:
            _settle(rows[0], c, flat, dpi)
            codes.setdefault((id(c[0]), c[1].col), []).append((rows[0], c))
        kept.append((c, rows))
    for column in codes.values():
        _same_make(column, flat, dpi)
    for c, rows in kept:
        for ws in rows:
            for w in ws:
                w.x, w.y = w.x + c[3], w.y + c[4]
            out.append(_line(Line, ws, c))
            _tidy(out[-1])
    return out


def _sure(rows) -> float:
    n = sum(len(w.text) for r in rows for w in r)
    return sum(w.conf * len(w.text) for r in rows for w in r) / n if n else -1.0


def _sheet(crops, k, langs, cancel, folder) -> list:
    """Read all crops in one go -> for each one its rows of words, placed from the crop's corner,
    and the same as English only."""
    from .ocr import ARABIC_LETTER, _merge, _parse, _run
    k = max(0.3, min(3.0, k))
    pieces = []
    for c in crops:
        img = QImage.fromData(to_png(c[2]))
        pieces.append(img.scaled(max(1, round(img.width() * k)), max(1, round(img.height() * k)),
                                 Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
    side, gap = TALL, TALL // 2
    sheet = QImage(max(p.width() for p in pieces) + 2 * side, sum(p.height() + gap for p in pieces) + 2 * side, QImage.Format.Format_Grayscale8)
    sheet.fill(255)
    p, y, tops = QPainter(sheet), side, []
    for img in pieces:
        p.drawImage(side, y, img)
        tops.append(y)
        y += img.height() + gap
    p.end()
    path = f"{folder}/cells{len(crops)}.png"
    sheet.save(path, "PNG", 90)
    with ThreadPoolExecutor(3) as ex:
        reads = [_parse(t) for t in ex.map(lambda x: _run(path, x, 6, 300, cancel), langs)]
    english = reads[1] if len(reads) > 1 else None
    main = _merge(reads[0], reads[2]) if len(reads) > 1 else reads[0]

    def of(read, top, img):
        rows = []
        for ln in read:
            ws = [w for w in ln.words if top - gap / 2 <= w.y + w.h / 2 <= top + img.height() + gap / 2
                  and not re.fullmatch(r"[|\]\[_ـ'`.\u200f]+", w.text)]
            if ws:
                rows.append(ws)
        return rows
    out = []
    for top, img in zip(tops, pieces):
        rows, other = of(main, top, img), []
        if english is not None:
            other = of(english, top, img)
            text, latin = "".join(w.text for r in rows for w in r), "".join(w.text for r in other for w in r)
            arabic = len(ARABIC_LETTER.findall(text))
            if other and (_sure(other) >= _sure(rows) or arabic < 2 and re.fullmatch(r"[\d.,:/%()+-]+", latin) and _sure(other) > 80):
                rows = other
        for r in rows + (other if other is not rows else []):
            for w in r:
                w.x, w.y, w.w, w.h = (w.x - side) / k, (w.y - top) / k, w.w / k, w.h / k
        out.append((rows, other))
    return out


def _line(kind, words, crop):
    x0, y0 = min(w.x for w in words), min(w.y for w in words)
    x1, y1 = max(w.x + w.w for w in words), max(w.y + w.h for w in words)
    ln = kind(words, box=(x0, y0, x1 - x0, y1 - y0), cell=True)
    ln.at = crop[:2]
    return ln


def _views(crop, flat, dpi) -> list:
    """The ink of a cell, prepared in different ways."""
    views = [1 - crop[2] / 255]
    for blur, ink in ((0, (0.8, 0.2)), (2, (0.8, 0.15)), (1, (0.7, 0.3))):
        got = _clean(flat, crop[1].rect, dpi, blur, ink)
        if got:
            views.append(1 - got[0] / 255)
    return views


def _become(ws, text: str):
    """One word with this text in place of these."""
    first, last = ws[0], max(ws, key=lambda w: w.x + w.w)
    right, bottom = last.x + last.w, max(w.y + w.h for w in ws)
    first.text, first.conf, first.w = text, max(min(w.conf for w in ws), 80.0), right - first.x
    first.y = min(w.y for w in ws)
    first.h = bottom - first.y
    del ws[1:]


def _same_make(column, flat, dpi):
    """Codes in a column are of one make, such as five letters and five digits. One that came out as
    something else was misread: its digits are looked at again."""
    texts = ["".join(w.text for w in ws) for ws, _ in column]
    makes = Counter((len(m[1]), len(m[2])) for m in (re.fullmatch(r"([A-Z]{2,})(\d{3,})", t) for t in texts) if m)
    if not makes:
        return
    (letters, numbers), n = makes.most_common(1)[0]
    if n < 2 or n < 0.4 * len(column):
        return
    for t, (ws, crop) in zip(texts, column):
        if len(t) != letters + numbers or not t[:letters].isalpha() or not t.isascii() or t[letters:].isdigit() or min(w.conf for w in ws) > 75:
            continue
        end = digits.tail(_views(crop, flat, dpi), numbers)
        if end:
            _become(ws, t[:letters].upper() + end)


def _settle(ws, crop, flat, dpi):
    """Let the shapes of the digits decide in codes and numbers."""
    text = "".join(w.text for w in ws)
    if re.search(r"[^\x21-\x7e€]", text) or not re.search(r"\d", text) or len(ws) > 2:
        return
    views = _views(crop, flat, dpi)
    conf = min(w.conf for w in ws)
    new = digits.check(text, views, conf)
    if new != text or len(ws) > 1 and digits.check(text, views, 0) == new and re.fullmatch(r"[A-Z_-]+\d+", new):
        _become(ws, new)
