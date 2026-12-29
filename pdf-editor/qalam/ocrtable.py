"""Reads ruled tables in scans and photos cell by cell.

Tesseract reads a page as running text: in a table it drops single digits, joins cells and takes
rules for letters. Here every cell is cut out, cleaned, turned to dark on white and put on a
line of its own, and such sheets are read. What gets lost or is doubtful is read once more
between two words that are known.
"""
from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from . import digits
from .paths import resource
from .scan import _box, _long, _paper, blobs, grids, home, put_back, slope, to_png, upright_gray

TALL = 42       # pixels from the top of the capitals to the bottom of the tails; reads best


def read_tables(even, plain, lang: str, dpi: int, cancel, folder: str) -> tuple:
    """-> (tables, lines, the page without what was read)"""
    found = [t for t in grids(plain, dpi) if len(t.cells) > 2]
    if not found:
        return [], [], even
    flat = {id(t): upright_gray(plain, t.turn) for t in found}
    crops = []
    for t in found:
        for c in t.cells:
            got = _clean(flat[id(t)], c.rect, dpi, 1)
            if got:
                crops.append((t, c, *got))
    lines = _read_cells(crops, flat, lang, dpi, cancel, folder) if crops else []
    for ln in lines:
        place = home(ln.at[0])      # a box in the level picture -> its place on the page
        for w in ln.words:
            r = place(w.x, w.y, w.x + w.w, w.y + w.h)
            w.x, w.y, w.w, w.h = r.x0, r.y0, r.width, r.height
        r = place(ln.box[0], ln.box[1], ln.box[0] + ln.box[2], ln.box[1] + ln.box[3])
        ln.box = (r.x0, r.y0, r.width, r.height)
        ln.angle = round(slope(ln.at[0], ln.box[0] + ln.box[2] / 2, ln.box[1] + ln.box[3] / 2), 1)
    put_back(found)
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
    c = g[y:int(rect.y1) - i, x:int(rect.x1) - i].astype(np.float32)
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
    c = np.where(_from_edges(c < ground - 0.3 * dark, max(4, int(dpi * 0.036)), int(dpi * 0.25)), ground, c)      # what is left of the rules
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
    keep, doubt = [], []
    for x0, y0, x1, y1, n in blobs(c < 128):
        flat, slim = y1 - y0 <= 0.02 * dpi, x1 - x0 <= 0.02 * dpi
        side = (flat and (y0 < near or y1 > h - near)) or (slim and (x0 < near or x1 > w - near) and y1 - y0 > 0.02 * dpi)
        if n >= least:
            (doubt if side else keep).append((x0, y0, x1, y1))
    if not keep:
        return None
    # the dots under a letter lie as low as a rule, but close to it, and are not as wide
    reach = 0.045 * dpi
    keep += [d for d in doubt if d[2] - d[0] < 0.08 * dpi and any(
        k[0] - 2 < (d[0] + d[2]) / 2 < k[2] + 2 and k[1] - reach < (d[1] + d[3]) / 2 < k[3] + reach and k[3] - k[1] > 0.03 * dpi for k in keep)]
    m = max(3, round(dpi * 0.02))
    x0, y0 = max(0, min(k[0] for k in keep) - m), max(0, min(k[1] for k in keep) - m)
    x1, y1 = min(w, max(k[2] for k in keep) + m), min(h, max(k[3] for k in keep) + m)
    mask = np.zeros(c.shape, bool)
    for k in keep:
        mask[max(0, k[1] - 2):k[3] + 2, max(0, k[0] - 2):k[2] + 2] = True
    c = np.where(mask, c, 255)[y0:y1, x0:x1]
    return c, x + x0, y + y0, max(k[3] - k[1] for k in keep)


def _from_edges(ink, deep: int, long: int):
    """What is left of the rules along the sides of a cell: runs of ink that no letter has. Tails of letters stay."""
    out = np.zeros_like(ink)
    for a, o, share in ((ink, out, 0.6), (ink[::-1], out[::-1], 0.6), (ink.T, out.T, 0.75), (ink[:, ::-1].T, out[:, ::-1].T, 0.75)):
        zone = np.pad(a[:deep], ((1, 1), (0, 0)))
        zone = zone[1:-1] | zone[2:] | zone[:-2]
        o[:deep] |= _long(zone.T, max(8, min(long, int(share * a.shape[1])))).T
    return out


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
            new = _clean(flat[id(t)], c.rect, dpi, 2, (0.8, 0.3))
            if new:
                again.append((t, c, *new))
                back.append(i)
        tries = [(i, crop, pair) for i, crop, pair in zip(back, again, _sheet(again, 0.75 * TALL / usual, langs, cancel, folder) if again else [])]
        # a short word alone in its line often gets lost, and is read well next to others
        tries += [(i, todo[i], pair) for i, pair in zip(weak, _sheet([todo[i] for i in weak], TALL / usual, langs, cancel, folder, True))]
        for i, crop, pair in tries:
            rows = pick(crop, *pair)
            if _sure(rows) > max(50, _sure(got[i]) + (15 if _sure(got[i]) > 50 else 3)):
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


@lru_cache
def _known(latin: bool) -> QImage:
    """A word that reads well, to stand next to one that does not. (No PDF may be touched here: this runs in the background.)"""
    with np.load(resource("words.npz")) as f:
        return QImage.fromData(to_png(f["eng" if latin else "ara"]))


def _sheet(crops, k, langs, cancel, folder, beside=False) -> list:
    """Read all crops -> for each one its rows of words, placed from the crop's corner, and the same as
    English only. They are read a few at a time: Tesseract loses lines of a long sheet.
    `beside`: every crop stands between two words that are known, and nothing is taken for lines of one text."""
    from .ocr import _merge, _parse, _run
    k = max(0.3, min(3.0, k))
    gap, some, jobs, sheets = TALL // 2 if beside else TALL, 8 if len(crops) < 60 else 14, [], []
    ways = [(x, False) for x in langs]      # (language, are the known words Latin)
    if beside:      # which known word helps differs from cell to cell
        ways = [(x, y) for x in langs for y in (False, True) if x == "ara+eng" or y == (x == "eng")]
    side = _known(False).width() + 14 if beside else TALL
    for at in np.array_split(np.arange(len(crops)), -(-len(crops) // some)):
        pieces = []
        for i in at:
            img = QImage.fromData(to_png(crops[i][2]))
            pieces.append(img.scaled(max(1, round(img.width() * k)), max(1, round(img.height() * k)),
                                     Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
        show = pieces if beside else [*pieces, pieces[-1]]      # the last line is the one at risk: it stands there twice
        highs = [max(p.height(), 60 if beside else 0) for p in show]
        tops = [TALL + sum(highs[:i]) + i * gap for i in range(len(show))]
        paths = {}
        for latin in dict.fromkeys(y for _, y in ways):
            sheet = QImage(max(p.width() for p in show) + 2 * side, tops[-1] + highs[-1] + gap + TALL, QImage.Format.Format_Grayscale8)
            sheet.fill(255)
            p = QPainter(sheet)
            for img, y, high in zip(show, tops, highs):
                p.drawImage(side, y + (high - img.height()) // 2, img)
                if beside:
                    word = _known(latin)
                    for x in (side - word.width() - 10, side + img.width() + 10):
                        p.drawImage(x, y + (high - word.height()) // 2, word)
            p.end()
            paths[latin] = f"{folder}/cells{len(crops)}-{at[0]}{'b' * beside}{'l' * latin}.png"
            sheet.save(paths[latin], "PNG", 90)
        jobs += [(paths[y], x) for x, y in ways]
        sheets.append(([y + (h - p.height()) // 2 for y, h, p in zip(tops, highs, pieces)], pieces))
    with ThreadPoolExecutor(3) as ex:
        reads = list(ex.map(lambda x: _parse(_run(*x, 11 if beside else 6, 300, cancel)), jobs))
    out = []
    for i, (tops, pieces) in enumerate(sheets):
        mine = reads[i * len(ways):(i + 1) * len(ways)]
        if not beside and len(langs) > 1:
            mine[0] = _merge(mine[0], mine[2])
        for top, img in zip(tops, pieces):
            ends = (side - 8, side + img.width() + 8) if beside else (0, 1e9)
            found = [_of(x, top, top + img.height(), TALL / 4, *ends) for x in mine]
            if beside:      # one of the known words, or one grown together with it, is not what the cell says
                found = [[] if any(w.x < side - 20 or w.x + w.w > side + img.width() + 20 or w.text.strip(".:|") in ("No", "NO", "no", "رقم")
                                   for r in rows for w in r) else rows for rows in found]
                found = [max((rows for rows, (x, _) in zip(found, ways) if x == lang), key=_sure) for lang in langs]
            rows, other = _best(*found)
            for r in rows + (other if other is not rows else []):
                for w in r:
                    w.x, w.y, w.w, w.h = (w.x - side) / k, (w.y - top) / k, w.w / k, w.h / k
            out.append((rows, other))
    return out


def _of(read, top, bottom, gap, left, right) -> list:
    """The rows of words in one place of a sheet."""
    rows = []
    for ln in read:
        ws = [w for w in ln.words if top - gap <= w.y + w.h / 2 <= bottom + gap and left <= w.x + w.w / 2 <= right and not re.fullmatch(r"[|\]\[_ـ'`.\u200f]+", w.text)]
        if ws:
            rows.append(ws)
    return rows


def _best(rows, english=(), arabic=()) -> tuple:
    """Which of three readings of a cell to believe -> (that one, the English one)."""
    from .ocr import ARABIC_LETTER
    other = list(english)
    text, latin, third = ("".join(w.text for r in x for w in r) for x in (rows, other, arabic))
    letters = len(ARABIC_LETTER.findall(text))
    if other and (_sure(other) >= _sure(rows) or letters < 2 and re.fullmatch(r"[\d.,:/%()+-]+", latin) and _sure(other) > 80):
        rows, text = other, latin
    if not ARABIC_LETTER.search(text) and ARABIC_LETTER.search(third):
        # a word and a number taken for Latin as a whole, or one letter for a sign
        if len(ARABIC_LETTER.findall(third)) > 2 and re.search("[A-Za-z]", text) and _sure(arabic) > max(80, min(w.conf for r in rows for w in r) + 15):
            rows = list(arabic)
        elif not re.search(r"[0-9A-Za-z]", text) and _sure(arabic) > 60:
            rows = list(arabic)
    return rows, other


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
        got = _clean(flat[id(crop[0])], crop[1].rect, dpi, blur, ink)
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
