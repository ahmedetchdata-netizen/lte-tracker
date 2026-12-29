"""Reads the text of a page as people see it: whole lines, in logical order.

PDF files store Arabic in all sorts of orders and fragments. Only the position of
each character can be trusted, so lines are rebuilt from geometry.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace

import pymupdf

from .tables import page_rules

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
    lean: float = 0.0       # an upright font pushed over: how far to the right per unit of height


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
    src: list = field(default_factory=list)     # the Char behind every character of text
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


def _whole(letters: list) -> list:
    """A glyph for a letter with a hamza or a madda may come as two characters at one point: they are one."""
    out: list = []
    for d, s, ch in letters:
        both = unicodedata.normalize("NFC", out[-1][2]["c"] + ch["c"]) if out and "\u0653" <= ch["c"] <= "\u0655" else ""
        if len(both) == 1 and max(abs(a - b) for a, b in zip(ch["origin"], out[-1][2]["origin"])) < 0.05:
            out[-1][2]["c"] = both
        else:
            out.append((d, s, ch))
    return out


def _letters(page) -> list:
    """[(direction, span, character)] with nothing lost.

    A file may name the text of a few glyphs (ActualText). MuPDF gives that text to the first
    of them and drops the rest, so with fonts that draw the dots apart a letter ends up on its
    dots, away from its line, or disappears. The glyphs themselves are asked too.
    """
    def read(flags):
        return [(ln["dir"], s, ch) for b in page.get_text("rawdict", flags=flags)["blocks"]
                for ln in b.get("lines", ()) for s in ln["spans"] for ch in s["chars"]]

    def key(ch):
        return round(ch["origin"][0], 1), round(ch["origin"][1], 1)
    named = read(pymupdf.TEXT_PRESERVE_WHITESPACE)
    drawn = read(pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT)
    if len(named) == len(drawn) and all(a[2]["c"] == b[2]["c"] for a, b in zip(named, drawn)):
        return _whole(named)
    # Of two unnamed glyphs in a row MuPDF drops the second, taking it for a shadow of the first.
    have, nameless = {key(ch) for _, _, ch in drawn}, [t for t in drawn if t[2]["c"] == "\ufffd"]
    for t in page.get_texttrace() if nameless else ():
        for c, _, origin, box in t["chars"]:
            ch = {"c": "\ufffd", "origin": tuple(origin), "bbox": tuple(box)}
            if c == 0xFFFD and box[2] - box[0] > 0.01 and key(ch) not in have:
                d, s, _ = min(nameless, key=lambda q: abs(q[2]["origin"][0] - origin[0]) + abs(q[2]["origin"][1] - origin[1]))
                drawn.append((d, s, ch))
    names: dict = {}
    for _, _, ch in named:
        if not ch["c"].isspace():
            names.setdefault(key(ch), []).append(ch["c"])
    wide = [ch for _, _, ch in drawn if ch["bbox"][2] - ch["bbox"][0] > 0.01 and not ch["c"].isspace()]
    out, dots, sure = [], [], set()
    for d, s, ch in drawn:
        got = names.get(key(ch))
        if ch["bbox"][2] - ch["bbox"][0] <= 0.01 and (ch["c"] == "\ufffd" or got and got[0] != ch["c"]):
            if got:
                c = got.pop(0)
                if MARK.fullmatch(c):
                    out.append((d, s, {**ch, "c": c}))
                else:
                    dots.append((s, ch, c))
            continue
        if got and not ch["c"].isspace():
            ch["c"] = got.pop(0)
            sure.add(id(ch))
        out.append((d, s, ch))
    for s, dot, c in dots:      # the letter belongs to the glyph that carries the dots
        x, y = dot["origin"]
        near = [(id(ch) in sure, abs((ch["bbox"][0] + ch["bbox"][2]) / 2 - x), i) for i, ch in enumerate(wide)
                if abs(ch["origin"][1] - y) < 0.7 * s["size"]
                and ch["bbox"][0] - 0.05 * s["size"] <= x <= ch["bbox"][2] + 0.05 * s["size"]]
        if near:
            wide[min(near)[2]]["c"] = c
    return _whole([t for t in out if t[2]["c"] != "\ufffd"])


def extract_lines(page: pymupdf.Page) -> list:
    slopes: dict = {0.0: []}       # characters by slope, in coordinates where their line is level
    for way, s, ch in _letters(page):
        tilt = round(math.degrees(math.atan2(way[1], way[0])), 1)
        if abs(tilt) < 0.15:
            tilt = 0.0
        x0, y0, x1, y1 = ch["bbox"]
        c = ch["c"]
        if "\ufb50" <= c <= "\ufefc":
            c = unicodedata.normalize("NFKC", c).strip() or c
        if c in "\u200b\u200e\u200f\ufeff":
            continue
        base, lean = ch["origin"][1], 0.0
        down = y1 - base
        if not tilt and down > 0.05 * s["size"] and 0.05 < abs(ch["origin"][0] - x0) / down < 0.6 and x1 - x0 > 0.01:
            lean = (ch["origin"][0] - x0) / down        # the box of a leaning letter covers half its neighbours
            x0, x1 = ch["origin"][0], ch["origin"][0] + max(0.02, x1 - x0 - abs(lean) * (y1 - y0))
        if tilt:
            ox, base = _spin(*ch["origin"], -tilt)
            mx, my = _spin((x0 + x1) / 2, (y0 + y1) / 2, -tilt)
            half = max(0.6 * s["size"], 1)
            x0, x1, y0, y1 = ox, 2 * mx - ox, my - half, my + half
            if x1 < x0:
                x0, x1 = x1, x0
        slopes.setdefault(tilt, []).append(Char(c, x0, x1, y0, y1, s["font"], s["size"], s["color"], s["flags"], base, lean))
    hidden = _hidden_boxes(page)
    walls = page_rules(page)[1]
    lines = []
    for tilt, cs in slopes.items():
        lines += _group(cs, hidden, tilt, [] if tilt else walls)
    return reading_order([x for x in lines if x and x.text.strip()])


def _apart(gaps: list, size: float) -> set:
    """Which gaps in a row separate two phrases: [(width, spaces typed)] -> indices.

    "Name: Ahmed      Date: 5/3" is two phrases, however the producer made the gap. In a justified
    row every gap is wide, so a gap must also stand out from the others."""
    out = set()
    for i, (w, typed) in enumerate(gaps):
        rest = sorted(g for j, (g, _) in enumerate(gaps) if j != i)
        usual = rest[len(rest) // 2] if rest else 0
        if w > max(1.6 * size, 9) or typed > 2 and w > 0.55 * size or w > max(0.9 * size, 2.2 * usual):
            out.add(i)
    return out


def _group(rows: list, hidden: list, tilt: float, walls: list) -> list:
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
        mid = g[0].base - 0.3 * g[0].size
        rules = [x for x, y0, y1 in walls if y0 <= mid <= y1]       # of a table: its cells do not share words

        def ruled(left, right):
            return any(left - 1 <= x <= right + 1 for x in rules) if left <= right + 1 else False
        words: list = []       # [characters, spaces before it]
        right, free = 0.0, []
        for c in solid:
            if c.c.isspace():
                if words and (c.x0 + c.x1) / 2 > right:      # not one under the letters themselves
                    free.append(c)
                continue
            gap = c.x0 - right
            free = [f for f in free if (f.x0 + f.x1) / 2 < c.x0 + 0.01]
            if not words or free or gap > 0.18 * c.size or gap < -max(4 * c.size, 20) or ruled(right, c.x0):
                words.append([[c], free, gap])
            else:
                words[-1][0].append(c)
            right, free = max(x.x1 for x in words[-1][0][-3:]), []
        size = max((c.size for w in words for c in w[0]), default=0)
        cuts = _apart([(w[2], len(w[1])) for w in words[1:]], size)
        part: list = []
        for i, (cs, spaces, gap) in enumerate(words):
            if part and (i - 1 in cuts or gap < -max(4 * size, 20) or ruled(max(x.x1 for x in part[-3:]), cs[0].x0)):
                lines.append(_build(part, hidden, tilt))
                part = []
            if part:
                p, c = part[-1], cs[0]
                part.append(Char(" ", min(p.x1, c.x0), max(p.x1, c.x0), c.y0, c.y1, c.font, c.size, c.color, c.flags, c.base))
            part += cs
        if part:
            lines.append(_build(part, hidden, tilt))
    return lines


def _look(ink: list) -> dict:
    """The type of most of these characters."""
    font, size, color, flags = Counter((c.font, round(c.size, 2), c.color, c.flags) for c in ink).most_common(1)[0][0]
    low = font.lower()
    return {"font": font, "size": size, "color": ((color >> 16 & 255) / 255, (color >> 8 & 255) / 255, (color & 255) / 255),
            "bold": bool(flags & 16) or "bold" in low, "italic": bool(flags & 2) or "italic" in low or "oblique" in low,
            "serif": bool(flags & 4), "mono": bool(flags & 8)}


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
    rect = pymupdf.Rect(min(c.x0 for c in vis), min(c.y0 for c in vis), max(c.x1 for c in vis), max(c.y1 for c in vis))
    probe = ink[len(ink) // 2]
    mid = pymupdf.Point(*_spin((probe.x0 + probe.x1) / 2, probe.base - 0.25 * probe.size, tilt))
    out = TextLine(chars, rect, Counter(round(c.base, 2) for c in ink).most_common(1)[0][0], rtl,
                   hidden=any(mid in h for h in hidden), **_look(ink))
    text, prev = [], ""
    for c in chars:
        if c.c.isspace():
            if prev == " ":
                continue
            c.c = " "
        for x in c.c:
            text.append(x)
            out.src.append(c)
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


def word_at(ln: TextLine, i: int) -> tuple:
    """The word around a character: (start, end)."""
    t = ln.text
    i = max(0, min(i, len(t) - 1))
    while i > 0 and t[i].isspace():
        i -= 1
    a = b = i
    while a > 0 and not t[a - 1].isspace():
        a -= 1
    while b < len(t) and not t[b].isspace():
        b += 1
    return a, b


def words(ln: TextLine) -> list:
    return [m.span() for m in re.finditer(r"\S+", ln.text)]


def area(ln: TextLine, a: int, b: int) -> pymupdf.Rect:
    sp = [r for r, c in zip(ln.spots[a:b], ln.text[a:b]) if not c.isspace()] or ln.spots[a:b]
    return pymupdf.Rect(min(r.x0 for r in sp), min(r.y0 for r in sp), max(r.x1 for r in sp), max(r.y1 for r in sp))


def cut(ln: TextLine, a: int, b: int) -> TextLine:
    """Part of a line, as a line of its own."""
    while a < b and ln.text[a].isspace():
        a += 1
    while b > a and ln.text[b - 1].isspace():
        b -= 1
    if (a, b) == (0, len(ln.text)):
        return ln
    src, r = ln.src[a:b], area(ln, a, b)
    seen = {id(c): c for c in src}
    out = replace(ln, chars=list(seen.values()), rect=r, text=ln.text[a:b], spots=ln.spots[a:b], src=src, flat=None)
    ink = [c for c in seen.values() if not c.c.isspace()]
    if ink:
        out = replace(out, **_look(ink))
    if ln.tilt:       # its level box lies on the slope of the whole line
        t, lv = math.radians(ln.tilt), ln.level
        mid = (r.x0 + r.x1) / 2
        rise = math.tan(t) * (mid - (lv.x0 + lv.x1) / 2)
        wide = max(1.0, (r.width - (lv.height * abs(math.sin(t)) if ln.src else 0)) / math.cos(t))
        out.flat = pymupdf.Rect(mid - wide / 2, lv.y0 + rise, mid + wide / 2, lv.y1 + rise)
        out.baseline = ln.baseline + rise
    return out


def same_words(ln: TextLine, a: int, b: int, real: TextLine) -> tuple:
    """Where a part of `ln` is in `real`, another reading of the same line."""
    if ln.text == real.text:
        return a, b
    r = area(ln, a, b)
    hit = [i for i, s in enumerate(real.spots) if r.x0 <= (s.x0 + s.x1) / 2 <= r.x1 and not real.text[i].isspace()]
    return (word_at(real, hit[0])[0], word_at(real, hit[-1])[1]) if hit else (0, len(real.text))


def changed(old: str, new: str) -> tuple | None:
    """The words that differ: (start in old, end in old, new words), or None. An added word
    takes a neighbour along, so that there is always something to replace."""
    p, q = ([m.span() for m in re.finditer(r"\S+", t)] for t in (old, new))
    a = 0
    while a < min(len(p), len(q)) and old[slice(*p[a])] == new[slice(*q[a])]:
        a += 1
    z = 0
    while z < min(len(p), len(q)) - a and old[slice(*p[-1 - z])] == new[slice(*q[-1 - z])]:
        z += 1
    if a == len(p) == len(q) or not p:
        return None
    if a == len(p) - z:
        if a:
            a -= 1
        else:
            z -= 1
    m = q[a:len(q) - z]
    return p[a][0], p[len(p) - z - 1][1], new[m[0][0]:m[-1][1]] if m else ""


def same_row(p: TextLine, q: TextLine) -> bool:
    return abs(p.row - q.row) < 0.45 * min(p.size, q.size)


def reading_order(lines: list) -> list:
    """Row by row; within a row from the side where its text starts."""
    rows: list = []
    for ln in sorted(lines, key=lambda x: x.row):
        if rows and same_row(rows[-1][-1], ln):
            rows[-1].append(ln)
        else:
            rows.append([ln])
    return [ln for r in rows for ln in sorted(r, key=lambda x: x.rect.x0, reverse=sum(x.rtl for x in r) * 2 >= len(r))]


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
        box = pymupdf.Rect(min(s.x0 for s in spots), min(s.y0 for s in spots),
                           max(s.x1 for s in spots), max(s.y1 for s in spots))
        mid = (ln.box[0] + ln.box[2] / 2) * kx, (ln.box[1] + ln.box[3] / 2) * ky
        flat = pymupdf.Rect(mid[0] - ln.box[2] * kx / 2, mid[1] - ln.box[3] * ky / 2, mid[0] + ln.box[2] * kx / 2, mid[1] + ln.box[3] * ky / 2)
        out += _phrases(TextLine([], box, (ln.box[1] + ln.box[3]) * ky - 0.22 * size, ln.rtl, "Noto Naskh Arabic" if ln.rtl
                                 else "Tinos", size, (0.08, 0.08, 0.08), False, False, True, False, True, text=text, spots=spots,
                                 tilt=result.angle, flat=flat if result.angle else None))
    return out


def _phrases(ln: TextLine) -> list:
    """Split a recognised line where the paper has a wide gap."""
    spans = words(ln)
    boxes = [area(ln, *w) for w in spans]
    order = sorted(range(len(spans)), key=lambda i: boxes[i].x0)
    cuts = _apart([(boxes[j].x0 - boxes[i].x1, 1) for i, j in zip(order, order[1:])], ln.size)
    group, k = {}, 0
    for i, w in enumerate(order):
        group[w] = k
        k += i in cuts
    out, a = [], 0
    for i in range(1, len(spans) + 1):
        if i == len(spans) or group[i] != group[i - 1]:
            out.append(cut(ln, spans[a][0], spans[i - 1][1]))
            a = i
    return out
