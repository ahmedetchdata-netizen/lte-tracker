"""Reads the text of a page as people see it: whole lines, in logical order.

PDF files store Arabic in all sorts of orders and fragments. Only the position of
each character can be trusted, so lines are rebuilt from geometry.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

R = re.compile(r"[\u0590-\u05ff\u0600-\u065f\u0670-\u06ef\u06fa-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
MARK = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
DIGIT = re.compile(r"[0-9\u0660-\u0669\u06f0-\u06f9]")
MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")


@dataclass
class Char:
    c: str
    x0: float
    x1: float
    y0: float
    y1: float
    font: str = ""
    size: float = 0.0
    color: int = 0
    flags: int = 0
    base: float = 0.0


@dataclass
class TextLine:
    chars: list            # logical order; one entry may hold several characters
    rect: pymupdf.Rect
    baseline: float
    rtl: bool
    font: str
    size: float
    color: tuple
    bold: bool
    italic: bool
    serif: bool
    mono: bool
    hidden: bool = False
    text: str = ""
    spots: list = field(default_factory=list)   # rect of every character of text
    tilt: float = 0.0       # degrees; `flat` and `baseline` describe the line turned level about its centre
    flat: pymupdf.Rect | None = None

    @property
    def horizontal(self):
        return self.tilt == 0

    @property
    def editable(self):
        return abs(self.tilt) <= 15

    @property
    def level(self):
        return pymupdf.Rect(self.flat or self.rect)

    @property
    def row(self):
        """Height on the page as if the whole sheet were straight."""
        if not self.tilt or not self.editable:
            return self.baseline
        return self.baseline - math.tan(math.radians(self.tilt)) * (self.rect.x0 + self.rect.x1) / 2


def _strong(c: str) -> str:
    if R.search(c):
        return "R"
    if DIGIT.search(c):
        return "N"
    return "L" if c[:1].isalpha() else ""


def to_logical(vis: list, rtl: bool) -> list:
    """Undo the bidi algorithm: visual order (left to right) -> reading order."""
    seq = vis[::-1] if rtl else list(vis)
    kinds = [_strong(ch.c) for ch in seq]
    out, i, n = [], 0, len(seq)
    while i < n:
        k = kinds[i]
        if rtl and k in ("L", "N"):
            # an embedded left-to-right run: words, or digits with their separators
            j, end, has_l = i, i, False
            while j < n and kinds[j] != "R":
                if kinds[j] == "L":
                    has_l, end = True, j
                elif kinds[j] == "N":
                    if has_l or all(seq[m].c in ".,:/-٫٬" for m in range(end + 1, j)) or \
                            any(kinds[m] == "L" for m in range(j, _next_r(kinds, j))):
                        end = j
                    else:
                        break
                j += 1
            out.extend(_unit_last(seq[i:end + 1][::-1]))
            i = end + 1
        elif not rtl and k == "R":
            j, end = i, i
            while j < n and kinds[j] != "L":
                if kinds[j] == "R":
                    end = j
                j += 1
            out.extend(to_logical(seq[i:end + 1], True))
            i = end + 1
        else:
            out.append(seq[i])
            i += 1
    return out


UNITS = re.compile(r"(?:[KMGTkmgt]?(?:bps|B|b|Hz|W|V|A|Wh|Pa)|Watt|Volt|kVA|[cmk]?m[²³2]?|km/h|m?[gl]|kg|ml|dBm?|px|pt|°?C|USD|EGP|SAR|AED|EUR|LE|L\.E\.?)")


def _unit_last(run: list) -> list:
    """"40 Watt" and "Watt 40" look the same inside Arabic; a unit follows its number."""
    k = next((i for i, ch in enumerate(run) if ch.c.isspace()), 0)
    left, right = "".join(ch.c for ch in run[:k]), "".join(ch.c for ch in run[k + 1:])
    if k and UNITS.fullmatch(left) and re.fullmatch(r"[\d.,]+", right):
        return run[k + 1:] + [run[k]] + run[:k]
    return run


def _next_r(kinds, j):
    while j < len(kinds) and kinds[j] != "R":
        j += 1
    return j


def _fix_brackets(chars: list) -> None:
    """Some producers store the drawn bracket, others the logical one."""
    first = next((ch.c for ch in chars if ch.c in "()[]{}"), None)
    if first and first in ")]}":
        for ch in chars:
            ch.c = ch.c.translate(MIRROR)


def _attach(chars: list) -> list:
    """Glue zero-width characters (marks, second half of lam-alef) to their base."""
    solid = [c for c in chars if c.x1 - c.x0 > 0.01 and not MARK.fullmatch(c.c)]
    loose = [c for c in chars if not (c.x1 - c.x0 > 0.01 and not MARK.fullmatch(c.c))]
    extra: dict = {}
    for z in loose:
        if z.c.isspace():
            continue
        x = (z.x0 + z.x1) / 2
        near = [b for b in solid if b.x0 - 0.5 <= x <= b.x1 + 0.5 and not b.c.isspace()]
        if near:
            rb = [b for b in near if R.search(b.c)]
            if rb and R.search(z.c):
                exact = [b for b in rb if abs(b.x1 - x) < 0.3]
                base = min(exact or rb, key=lambda b: abs((b.x0 + b.x1) / 2 - x))
            else:
                base = min(near, key=lambda b: abs(b.x1 - x))
            extra.setdefault(id(base), []).append(z)
    for b in solid:
        zs = extra.get(id(b))
        if zs:
            letters = [z.c for z in zs if not MARK.fullmatch(z.c)]
            marks = [z.c for z in zs if MARK.fullmatch(z.c)]
            if R.search(b.c):
                letters.reverse()
                marks.reverse()
            b.c += "".join(letters + marks)
    return solid


def _hidden_boxes(page) -> list:
    try:
        return [pymupdf.Rect(t["bbox"]) for t in page.get_texttrace() if t.get("type") == 3]
    except Exception:
        return []


def _spin(x, y, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return x * c - y * s, x * s + y * c


def _hull(r, deg, cx=0.0, cy=0.0):
    ps = [_spin(x - cx, y - cy, deg) for x in (r[0], r[2]) for y in (r[1], r[3])]
    return pymupdf.Rect(min(p[0] for p in ps) + cx, min(p[1] for p in ps) + cy,
                        max(p[0] for p in ps) + cx, max(p[1] for p in ps) + cy)


def extract_lines(page: pymupdf.Page) -> list:
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE
    slopes: dict = {0.0: []}       # characters by slope, in coordinates where their line is level
    for b in page.get_text("rawdict", flags=flags)["blocks"]:
        for ln in b.get("lines", ()):
            tilt = round(math.degrees(math.atan2(ln["dir"][1], ln["dir"][0])), 1)
            if abs(tilt) < 0.15:
                tilt = 0.0
            cs = slopes.setdefault(tilt, [])
            for s in ln["spans"]:
                for ch in s["chars"]:
                    x0, y0, x1, y1 = ch["bbox"]
                    c = ch["c"]
                    if "\ufb50" <= c <= "\ufefc":
                        c = unicodedata.normalize("NFKC", c).strip() or c
                    if c in "\u200b\u200e\u200f\ufeff":
                        continue
                    base = ch["origin"][1]
                    if tilt:
                        ox, base = _spin(*ch["origin"], -tilt)
                        mx, my = _spin((x0 + x1) / 2, (y0 + y1) / 2, -tilt)
                        half = max(0.6 * s["size"], 1)
                        x0, x1, y0, y1 = ox, 2 * mx - ox, my - half, my + half
                        if x1 < x0:
                            x0, x1 = x1, x0
                    cs.append(Char(c, x0, x1, y0, y1, s["font"], s["size"], s["color"], s["flags"], base))
    hidden = _hidden_boxes(page)
    lines = []
    for tilt, cs in slopes.items():
        lines += _group(cs, hidden, tilt)
    lines = [x for x in lines if x and x.text.strip()]
    lines.sort(key=lambda x: (round(x.rect.y0 / 3), x.rect.x0))
    return lines


def _group(rows: list, hidden: list, tilt: float) -> list:
    # group characters that share a baseline
    groups: list = []
    rows.sort(key=lambda c: c.base)
    for c in rows:
        for g in reversed(groups[-4:]):
            if abs(g[-1].base - c.base) <= max(0.8, 0.12 * min(g[-1].size, c.size)):
                g.append(c)
                break
        else:
            groups.append([c])
    lines = []
    for g in groups:
        solid = sorted(_attach(g), key=lambda c: (c.x0 + c.x1) / 2)
        part: list = []
        for c in solid:
            if part:
                # a wide gap means another column or table cell
                right = max(p.x1 for p in part[-3:])
                gap = c.x0 - right
                if gap > max(1.6 * c.size, 9) or gap < -max(4 * c.size, 20):
                    lines.append(_build(part, hidden, tilt))
                    part = []
                elif gap > 0.18 * c.size and not c.c.isspace() and not part[-1].c.isspace():
                    part.append(Char(" ", right, c.x0, c.y0, c.y1, c.font, c.size, c.color, c.flags, c.base))
            part.append(c)
        if part:
            lines.append(_build(part, hidden, tilt))
    return lines


def _build(vis: list, hidden: list, tilt: float = 0.0):
    while vis and vis[0].c.isspace():
        vis = vis[1:]
    while vis and vis[-1].c.isspace():
        vis = vis[:-1]
    if not vis:
        return None
    nr = sum(1 for c in vis if _strong(c.c) == "R")
    nl = sum(1 for c in vis if _strong(c.c) == "L")
    rtl = nr > 0 and nr >= nl
    chars = to_logical(vis, rtl)
    if nr:
        _fix_brackets(chars)
    ink = [c for c in vis if not c.c.isspace()] or vis
    lead = Counter((c.font, round(c.size, 2), c.color, c.flags) for c in ink).most_common(1)[0][0]
    rect = pymupdf.Rect(min(c.x0 for c in vis), min(c.y0 for c in vis), max(c.x1 for c in vis), max(c.y1 for c in vis))
    font, size, color, flags = lead
    low = font.lower()
    probe = ink[len(ink) // 2]
    mid = pymupdf.Point(*_spin((probe.x0 + probe.x1) / 2, probe.base - 0.25 * probe.size, tilt))
    out = TextLine(chars, rect, Counter(round(c.base, 2) for c in ink).most_common(1)[0][0], rtl, font, size,
                   ((color >> 16 & 255) / 255, (color >> 8 & 255) / 255, (color & 255) / 255),
                   bool(flags & 16) or "bold" in low, bool(flags & 2) or "italic" in low or "oblique" in low,
                   bool(flags & 4), bool(flags & 8), any(mid in h for h in hidden))
    text, prev = [], ""
    for c in chars:
        if c.c.isspace():
            if prev == " ":
                continue
            c.c = " "
        for x in c.c:
            text.append(x)
            out.spots.append(pymupdf.Rect(c.x0, c.y0, c.x1, c.y1))
        prev = c.c
    out.text = "".join(text)
    if tilt:
        at = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
        to = pymupdf.Point(*_spin(at.x, at.y, tilt))
        out.tilt, out.flat = tilt, rect + (to.x - at.x, to.y - at.y, to.x - at.x, to.y - at.y)
        out.baseline += to.y - at.y
        out.rect = _hull(rect, tilt)
        out.spots = [_hull(r, tilt) for r in out.spots]
    return out


def paragraphs(lines: list) -> list:
    """Group consecutive lines that read as one paragraph."""
    paras: list = []
    for ln in lines:
        if not ln.horizontal:
            continue
        for p in reversed(paras[-12:]):
            last = p[-1]
            step = ln.baseline - last.baseline
            wide = min(ln.rect.x1, last.rect.x1) - max(ln.rect.x0, last.rect.x0)
            if (0 < step < 1.9 * ln.size and abs(ln.size - last.size) < 0.6 and ln.rtl == last.rtl
                    and ln.bold == last.bold and ln.color == last.color
                    and wide > 0.5 * min(ln.rect.width, last.rect.width)
                    and (len(p) < 2 or abs(step - (last.baseline - p[-2].baseline)) < 0.25 * ln.size)):
                box_l, box_r = min(x.rect.x0 for x in p), max(x.rect.x1 for x in p)
                short = (last.rect.x0 - box_l if last.rtl else box_r - last.rect.x1) > 0.22 * max(box_r - box_l, 1)
                if not short:
                    p.append(ln)
                    break
        else:
            paras.append([ln])
    return paras


def page_text(page: pymupdf.Page) -> str:
    """Plain text in reading order: paragraphs top to bottom."""
    lines, out, prev = extract_lines(page), [], None
    row: list = []

    def flush():
        if row:
            arabic = sum(x.rtl for x in row) * 2 >= len(row)
            out.append("\t".join(x.text for x in sorted(row, key=lambda x: x.rect.x0, reverse=arabic)))
            row.clear()
    for ln in sorted(lines, key=lambda x: (x.row, x.rect.x0)):
        if prev is not None and abs(ln.row - prev.row) > 0.3 * ln.size:
            flush()
            if ln.row - prev.row > 2.2 * ln.size:
                out.append("")
        row.append(ln)
        prev = ln
    flush()
    return "\n".join(out)


_FOLD = {ord(a): b for a, b in zip("أإآٱىةؤئ", "ااااي" + "ه" + "وي")}
_FOLD.update({0x0660 + i: str(i) for i in range(10)})
_FOLD.update({0x06F0 + i: str(i) for i in range(10)})
_FOLD.update({ord("ـ"): None})


def _fold(text: str, loose: bool):
    """-> (folded text, index of each folded character in the original)"""
    s, idx = [], []
    for i, ch in enumerate(text):
        if loose:
            if MARK.fullmatch(ch):
                continue
            t = _FOLD.get(ord(ch), ch.lower())
        else:
            t = ch
        for x in t or "":
            s.append(x)
            idx.append(i)
    return "".join(s), idx


def find(page: pymupdf.Page, needle: str, exact: bool = False) -> list:
    """-> [(line, start, end, rects)]; ignores tashkeel, hamza forms and case unless exact."""
    key = _fold(needle, not exact)[0]
    hits = []
    if not key.strip():
        return hits
    for ln in extract_lines(page):
        hay, idx = _fold(ln.text, not exact)
        at = hay.find(key)
        while at >= 0:
            a, b = idx[at], idx[at + len(key) - 1] + 1
            hits.append((ln, a, b, merge_spots(ln.spots[a:b])))
            at = hay.find(key, at + len(key))
    return hits


def merge_spots(spots: list) -> list:
    out: list = []
    for r in sorted(spots, key=lambda r: r.x0):
        if out and r.x0 - out[-1].x1 < 1.5:
            out[-1] |= r
        else:
            out.append(pymupdf.Rect(r))
    return out


def from_ocr(result, rect: pymupdf.Rect) -> list:
    """Recognised words as text lines, without touching the document."""
    kx, ky = rect.width / result.width, rect.height / result.height
    out = []
    for ln in result.lines:
        hs = sorted(w.h for w in ln.words)
        size = max(3.0, hs[len(hs) // 2] * ky * 0.82)
        text, spots = "", []
        for w in ln.words:
            box = pymupdf.Rect(w.x * kx, w.y * ky, (w.x + w.w) * kx, (w.y + w.h) * ky)
            if text:
                last = spots[-1]
                spots.append(pymupdf.Rect(min(last.x1, box.x1), box.y0, max(last.x0, box.x0), box.y1).normalize())
                text += " "
            k, n = box.width / len(w.text), len(w.text)
            right = bool(R.search(w.text))
            for i in range(n):
                j = n - 1 - i if right else i
                spots.append(pymupdf.Rect(box.x0 + j * k, box.y0, box.x0 + (j + 1) * k, box.y1))
            text += w.text
        area = pymupdf.Rect(min(s.x0 for s in spots), min(s.y0 for s in spots),
                            max(s.x1 for s in spots), max(s.y1 for s in spots))
        mid = (ln.box[0] + ln.box[2] / 2) * kx, (ln.box[1] + ln.box[3] / 2) * ky
        flat = pymupdf.Rect(mid[0] - ln.box[2] * kx / 2, mid[1] - ln.box[3] * ky / 2, mid[0] + ln.box[2] * kx / 2, mid[1] + ln.box[3] * ky / 2)
        out.append(TextLine([], area, (ln.box[1] + ln.box[3]) * ky - 0.22 * size, ln.rtl, "Noto Naskh Arabic" if ln.rtl
                            else "Tinos", size, (0.08, 0.08, 0.08), False, False, True, False, True, text=text, spots=spots,
                            tilt=result.angle, flat=flat if result.angle else None))
    return out
