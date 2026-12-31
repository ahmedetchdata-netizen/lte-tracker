"""The letters a PDF carries with it, borrowed for new words.

A file holds its fonts cut down to the glyphs it uses, and with no table that says which glyph is
which letter. The words already on the page say it: every glyph is remembered with the letter it
drew and with how that letter was joined to its neighbours. A new word made of known letters then
comes out exactly like the words around it.
"""
from __future__ import annotations

import io
import re
import time
from statistics import median

import numpy as np
import pymupdf
from fontTools.cffLib import CFFFontSet
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

from . import pagetext

RIGHT = set("آأؤإاةدذرزوٱڈڑژۀەۆۇۋ")          # joined to the letter before, never to the one after
DOTTED = set("أإآؤئبتثجخذزشضظغفقنيةكپچژگکڤ")
ALEF = set("اأإآ")
LONE = set("ء\u200c")


def _type(c: str) -> str:
    if pagetext.MARK.match(c):
        return "T"
    if c in LONE or not ("\u0620" <= c <= "\u06d3") or not c.isalpha() and c != "ـ":
        return "U"
    return "R" if c in RIGHT else "D"


def _joined(text: str, a: int, b: int) -> tuple:
    """Is text[a:b] joined to what is before it, and to what is after it? Lam and alef take shapes of
    their own with each other: "la"."""
    solid = [i for i in range(a, b) if _type(text[i]) != "T"]
    if not solid:
        return False, False
    first, last = text[solid[0]], text[solid[-1]]
    before = next((text[i] for i in range(solid[0] - 1, -1, -1) if _type(text[i]) != "T"), " ")
    after = next((text[i] for i in range(solid[-1] + 1, len(text)) if _type(text[i]) != "T"), " ")
    left = "la" if before == "ل" and first in ALEF else _type(before) == "D" and _type(first) in "DR"
    right = "la" if last == "ل" and after in ALEF else _type(last) == "D" and _type(after) in "DR"
    return left, right


class _CFF:
    """A bare CFF font, as PDF files hold them."""

    def __init__(self, data: bytes):
        fs = CFFFontSet()
        fs.decompile(io.BytesIO(data), None)
        top = fs.topDictIndex[0]
        self.order, self.glyphs = top.getGlyphOrder(), top.CharStrings
        scale = getattr(top, "FontMatrix", None) or [0.001]
        self.upem = round(1 / scale[0]) if scale[0] else 1000


class Borrowed:
    """One font of one file. Takes the place of textengine.Face."""

    def __init__(self, name: str, data: bytes):
        self.name, self.cmap = name, {}
        if data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            tt = TTFont(io.BytesIO(data), lazy=True)
            self.order, self.glyphs, self.upem = tt.getGlyphOrder(), tt.getGlyphSet(), tt["head"].unitsPerEm
        else:
            cff = _CFF(data)
            self.order, self.glyphs, self.upem = cff.order, cff.glyphs, cff.upem
        self.known: dict = {}       # (letters, joined before, joined after) -> [glyphs, advance]
        self.kin: list = []         # other parts of the same font in this file
        self.votes: dict = {}
        self.pairs: dict = {}       # two letters in a row -> how much closer they stand than they would by themselves
        self.seen: set = set()      # pages already read
        self.proven, self.failed = False, 0     # does it draw the words as the page shows them?

    def learn(self, page, lines=None):
        """Remember every letter this font draws on a page."""
        if page.number in self.seen:
            return
        self.seen.add(page.number)
        drawn: dict = {}
        for s in trace(page):
            if s["font"] == self.name and s["type"] in (0, 1) and abs(s["dir"][1]) < 1e-3 and s["dir"][0] > 0:
                for _, gid, at, box in s["chars"]:
                    if 0 < gid < len(self.order):
                        drawn.setdefault(round(at[1]), []).append((gid, at[0], at[1], box[2] - box[0], s["size"]))
        for ln in extract(page) if lines is None else lines:
            if ln.tilt or ln.hidden:
                continue
            near = [g for y in range(int(ln.baseline - ln.size), int(ln.baseline + 0.6 * ln.size) + 1) for g in drawn.get(y, ())]
            if near:
                self._read(ln, near)

    def _read(self, ln, near):
        units, i = [], 0
        while i < len(ln.text):
            j = i + 1
            while j < len(ln.text) and ln.src[j] is ln.src[i]:
                j += 1
            units.append((i, j, ln.src[i]))
            i = j
        found = []
        for a, b, ch in units:
            t = ln.text[a:b]
            if ch.font != bare(self.name) and ch.font != self.name or t.isspace():
                continue
            main = min((g for g in near if g[3] > 0.01 and abs(g[2] - ch.base) < 0.05 * ch.size),
                       key=lambda g: abs(g[1] - ch.x0), default=None)
            if main and abs(main[1] - ch.x0) < 0.35 * ch.size and abs(main[3] - (ch.x1 - ch.x0)) < 0.5 * ch.size:
                found.append((a, b, t, main, ch.size, []))
        for g in near:      # dots drawn apart belong to one letter, and only to one that has dots
            if g[3] <= 0.01:
                home = max((f for f in found if any(c in DOTTED or pagetext.MARK.match(c) for c in f[2])),
                           key=lambda f: min(g[1] - f[3][1], f[3][1] + f[3][3] - g[1]), default=None)
                if home and home[3][1] - 0.05 * home[4] <= g[1] <= home[3][1] + home[3][3] + 0.05 * home[4]:
                    home[5].append(g)
        for a, b, t, (gid, x, y, adv, size), tall, dots in found:
            k = self.upem / size
            parts = (gid, 0, 0), *((g[0], round((g[1] - x) * k), round((y - g[2]) * self.upem / tall)) for g in dots)
            key = t, *_joined(ln.text, a, b)
            votes = self.votes.setdefault(key, {})
            votes.setdefault(tuple(sorted(q[0] for q in parts)), []).append((parts, adv * k))
            self.known[key] = max(votes.values(), key=len)[0]
        gaps = []
        for one, two in zip(found, found[1:]):
            if one[1] == two[0]:
                left, right = (two, one) if pagetext.R.match(one[2]) and pagetext.R.match(two[2]) else (one, two)
                gap = (right[3][1] - left[3][1] - left[3][3]) / left[3][4]
                if abs(gap) < 0.4:
                    gaps.append((one[2], two[2], gap))
        usual = median(g for a, _, g in gaps if not pagetext.R.match(a)) if sum(not pagetext.R.match(a) for a, _, _ in gaps) > 2 else 0.0
        for a, b, gap in gaps:      # letter spacing is not a matter of the two letters
            self.pairs.setdefault((a, b), []).append(gap if pagetext.R.match(a) else gap - usual)

    def spell(self, text: str, a: int = 0, b: int | None = None):
        """[(start, end, glyphs, advance)] in reading order, or None if a letter is unknown."""
        b, out, i = len(text) if b is None else b, [], a
        while i < b:
            for n in range(min(4, b - i), 0, -1):
                got = self.known.get((text[i:i + n], *_joined(text, i, i + n)))
                if got:
                    out.append((i, i + n, *got))
                    i += n
                    break
            else:
                return None
        for k in range(len(out) - 1):       # the one on the left makes the difference
            one, two = text[out[k][0]:out[k][1]], text[out[k + 1][0]:out[k + 1][1]]
            gap = self.pairs.get((one, two))
            if gap and abs(median(gap)) > 0.0004:
                at = k + 1 if pagetext.R.match(one) and pagetext.R.match(two) else k
                out[at] = *out[at][:3], out[at][3] + median(gap) * self.upem
        return out

    def writer(self, word: str):
        """The font that can write this word: this one, or another part of the same."""
        return next((f for f in (self, *self.kin) if f.spell(word) is not None), None)

    def writes(self, text: str) -> bool:
        return all(self.writer(w) for w in text.split())

    def same_as(self, other) -> bool:
        """Two sets of letters cut from one font? Names lie (a bold may go by the name of the regular), shapes do not."""
        both = [k for k in self.known if k in other.known and not k[0].isspace()]
        shapes = [(self._shape(k), other._shape(k)) for k in both[:20]]
        same = sum(len(a) == len(b) and all(abs(x - y) < 0.012 for x, y in zip(a, b)) for a, b in shapes)
        return same > 1 and same >= 0.75 * len(shapes)      # a font may have several shapes for one letter

    def _shape(self, key) -> tuple:
        pen = BoundsPen(self.glyphs)
        self.glyphs[self.order[self.known[key][0][0][0]]].draw(pen)
        return tuple(v / self.upem for v in pen.bounds or ())

    def has(self, ch: str) -> bool:
        return False


def extract(page):
    return pagetext.extract_lines(page)


def trace(page) -> list:
    """What is drawn, glyph by glyph, with the full names of the fonts."""
    pymupdf.TOOLS.set_subset_fontnames(True)
    try:
        return page.get_texttrace()
    finally:
        pymupdf.TOOLS.set_subset_fontnames(False)


def spans_of(page, ln) -> list:
    """The drawn runs of a line."""
    r = ln.rect
    out = []
    for s in trace(page):
        if s["type"] in (0, 1) and s["chars"]:
            on = [c for c in s["chars"] if abs(c[2][1] - ln.baseline) < 0.05 * ln.size and r.x0 - 0.5 <= c[2][0] <= r.x1 + 0.5]
            if on:
                out.append((s, on))
    return out


def borrow(pdf, page, name: str, known: dict):
    """The font of this full name on a page, ready to write, or None."""
    here = {f[0] for f in page.get_fonts(full=True) if f[3] == name and f[1] not in ("n/a", "")}
    if not here:
        return None
    key = name, min(here)
    if key not in known:
        known[key] = None
        try:
            data = {pdf.extract_font(x)[3] for x in here}
            if len(data) == 1:      # of two fonts by one name nobody can say which drew what
                known[key] = Borrowed(name, data.pop())
        except Exception:       # a kind of font whose outlines cannot be read: a look-alike will do
            pass
    return known[key]


def learn_more(face: Borrowed, pdf, near: int, text: str, known: dict, limit: float = 1.2):
    """Look for missing letters on other pages, the nearest first, and in other parts of the same font."""
    end = time.monotonic() + limit
    for n in sorted(range(len(pdf)), key=lambda i: abs(i - near)):
        if face.writes(text) or time.monotonic() > end:
            break
        names = {f[3] for f in pdf.get_page_fonts(n, full=True) if bare(f[3]) == bare(face.name)}
        if not names:
            continue
        page = pdf[n]
        if face.name in names and n not in face.seen:
            face.learn(page)
        for name in names - {face.name}:
            other = borrow(pdf, page, name, known)
            if other and other is not face:
                other.learn(page)
                if other not in face.kin and other.same_as(face):
                    face.kin.append(other)


def measure(ln, spans: list) -> tuple:
    """(true size, stretch, letter spacing, slant, stroke, opacity) of a line; lengths in sizes."""
    fill = [(s, cs) for s, cs in spans if s["type"] == 0] or spans
    s = max(fill, key=lambda x: len(x[1]))[0]
    size = ln.size * ln.size / s["size"] if s["size"] else ln.size
    stretch = s["size"] / size
    if abs(stretch - 1) < 0.02:
        size, stretch = ln.size, 1.0
    gaps = []
    solid = sorted((c for _, cs in fill for c in cs if c[1] > 0 and c[3][2] - c[3][0] > 0.01), key=lambda c: c[2][0])
    for a, b in zip(solid, solid[1:]):
        if not chr(a[0]).isspace() and not chr(b[0]).isspace() and not pagetext.R.match(chr(a[0])):
            gaps.append(b[2][0] - a[3][2])
    gap = median(gaps) if len(gaps) > 2 else 0.0
    if abs(gap) < 0.015 * size or abs(gap) > size or gaps and median(abs(g - gap) for g in gaps) > 0.02 * size:
        gap = 0.0
    lean = [ch.lean for ch in ln.chars if not ch.c.isspace()]
    slant = median(lean) if lean else 0.0
    if any(abs(v - slant) > 0.03 for v in lean):        # a real slant is the same for every letter
        slant = 0.0
    pen = next((q["linewidth"] for q, _ in spans if q["type"] == 1 and q.get("linewidth")), 0) or 0
    return (round(size, 2), stretch, gap / size / stretch, slant,
            pen / size if 0 < pen < 0.2 * size else 0.0, s.get("opacity", 1.0))


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """How alike two pictures of the same words are, whatever their colours."""
    a, b = a - np.median(a), b - np.median(b)
    return abs(float((a * b).sum())) / max(1e-6, float(np.sqrt((a * a).sum() * (b * b).sum())))


def bare(name: str) -> str:
    return re.sub(r"^[A-Z]{6}\+", "", name)
