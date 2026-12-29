"""Writes shaped Arabic / English text into PDF pages.

MuPDF can draw Arabic, but the text it stores cannot be searched, copied or edited
again. Here each shaped cluster (a letter in its joined form, with its marks) becomes
one glyph of a small embedded font, mapped back to its original characters.
"""
from __future__ import annotations

import functools
import io
import json
import os
import re
import threading
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf
import uharfbuzz as hb
from bidi import algorithm as bidi
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont

from .paths import resource

ARABIC = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc]")
_LETTER = re.compile(r"[^\W\d_]")


def is_rtl(text: str) -> bool:
    """Direction of a paragraph: that of its first letter."""
    m = _LETTER.search(text)
    return bool(m and ARABIC.match(m.group()))


# ---------------------------------------------------------------- fonts

class Face:
    """One font file, loaded for shaping and for copying outlines."""

    def __init__(self, path: str, index: int = 0):
        self.path, self.index = path, index
        blob = hb.Blob.from_file_path(path)
        self.hb = hb.Font(hb.Face(blob, index))
        self.tt = TTFont(path, fontNumber=index, lazy=True)
        self.cmap = self.tt.getBestCmap() or {}
        self.upem = self.tt["head"].unitsPerEm
        hhea = self.tt["hhea"]
        self.ascent = hhea.ascent / self.upem
        self.descent = -hhea.descent / self.upem
        self.order = self.tt.getGlyphOrder()
        self.glyphs = self.tt.getGlyphSet()

    def has(self, ch: str) -> bool:
        return ord(ch) in self.cmap


@functools.lru_cache(maxsize=48)
def _face(path: str, index: int) -> Face:
    return Face(path, index)


class FontBook:
    """Families available to the user: the bundled ones, then those of the system."""

    def __init__(self):
        self.lock = threading.Lock()
        self.families: dict = {}  # family -> {(bold, italic): (path, index)}
        self.bundled: list = []
        for f in sorted(resource("fonts").glob("*.ttf")):
            self._add(str(f))
        self.bundled = sorted(self.families)

    def _names(self, path: str):
        n = 1
        if path.lower().endswith(".ttc"):
            n = len(TTCollection(path, lazy=True).fonts)
        for i in range(n):
            tt = TTFont(path, fontNumber=i, lazy=True)
            name = tt["name"]
            family = name.getDebugName(16) or name.getDebugName(1)
            style = (name.getDebugName(17) or name.getDebugName(2) or "").lower()
            if family and "cmap" in tt and ("glyf" in tt or "CFF " in tt):
                heavy = 650 <= tt["OS/2"].usWeightClass < 850 if "OS/2" in tt else False      # not every bold file says so in its name
                yield family, "bold" in style or heavy, "italic" in style or "oblique" in style, i, style
            tt.close()

    def _add(self, path: str, entries=None):
        entries = list(self._names(path)) if entries is None else entries
        with self.lock:
            for family, b, i, idx, style in entries:
                slot = self.families.setdefault(family, {})
                plain = style in ("regular", "bold", "italic", "bold italic", "normal", "")
                if (b, i) not in slot or (plain and family not in self.bundled):
                    slot[(b, i)] = (path, idx)
        return entries

    def scan_system(self, cache: Path | None = None):
        """Slow the first time, so it is meant for a background thread."""
        dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts"] if os.name == "nt" \
            else [Path("/usr/share/fonts")]
        known, fresh = {}, {}
        try:
            known = json.loads(cache.read_text("utf-8")) if cache else {}
        except (OSError, ValueError):
            pass
        for d in dirs:
            for f in (d.rglob("*") if d.is_dir() else ()):
                if f.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                    continue
                try:
                    key = f"{f}|{f.stat().st_mtime_ns}"
                    fresh[key] = self._add(str(f), known.get(key))
                except Exception:  # damaged or unusual font files are simply not offered
                    fresh[key] = []
        if cache and fresh != known:
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(fresh), "utf-8")
            except OSError:
                pass

    def names(self) -> list:
        with self.lock:
            rest = sorted((f for f in self.families if f not in self.bundled), key=str.lower)
        return self.bundled + rest

    def face(self, family: str, bold=False, italic=False):
        """-> (Face, fake_bold, fake_italic)"""
        with self.lock:
            slot = dict(self.families.get(family) or self.families["Noto Sans Arabic"])
        for key in ((bold, italic), (bold, False), (False, italic), (False, False), *slot):
            if key in slot:
                return _face(*slot[key]), bold and not key[0], italic and not key[1]

    def match(self, pdf_name: str, serif=False, mono=False, arabic=False) -> str:
        """Closest available family for a font name found inside a PDF."""
        found = self.named(pdf_name, arabic)
        if found:
            return found
        if arabic:
            return "Noto Naskh Arabic" if serif else "Noto Sans Arabic"
        return "Cousine" if mono else "Tinos" if serif or "times" in pdf_name.lower() else "Arimo"

    def named(self, pdf_name: str, arabic=False) -> str | None:
        """The family that goes by this name, if it is here."""
        def flat(s):
            return re.sub(r"[^a-z0-9]", "", s.lower())
        raw = pdf_name.split("+")[-1]
        base = flat(re.split(r"[,-]", raw)[0])
        base = re.sub(r"(regular|bold|italic|oblique|psmt|mt|ps)+$", "", base) or base
        with self.lock:
            table = {flat(f): f for f in self.families}
        for name in (flat(raw), base):
            if name in table and self._ok(table[name], arabic):
                return table[name]
        alias = {"helvetica": "arial", "timesroman": "timesnewroman", "times": "timesnewroman",
                 "courier": "couriernew"}.get(base)
        if alias in table and self._ok(table[alias], arabic):
            return table[alias]
        near = [f for k, f in table.items() if len(base) > 3 and (k.startswith(base) or base.startswith(k) and len(k) > 4)]
        for f in sorted(near, key=len):
            if self._ok(f, arabic):
                return f
        return None

    def _ok(self, family: str, arabic: bool) -> bool:
        try:
            return self.face(family)[0].has("ب" if arabic else "a")
        except Exception:
            return False


_book = None
_book_lock = threading.Lock()


def fonts() -> FontBook:
    global _book
    with _book_lock:
        if _book is None:
            _book = FontBook()
        return _book


# ---------------------------------------------------------------- layout

@dataclass(frozen=True, eq=False)
class Exact:
    """What it takes for new words to pass for old ones, beyond font, size and colour."""
    face: object = None         # the font of the file itself (samefont.Borrowed)
    stretch: float = 1.0        # width of the letters
    spacing: float = 0.0        # between letters, in sizes
    slant: float = 0.0          # letters pushed over, where a font has no italic
    stroke: float = 0.0         # an outline that makes them bolder, in sizes
    alike: float = 1.0          # how much larger a look-alike font must be set to look as large
    finish: object = None       # how ink sits in a scan or a photo (finish.Finish)


@dataclass(frozen=True)
class TextStyle:
    family: str = "Noto Sans Arabic"
    size: float = 14.0
    color: tuple = (0, 0, 0)
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    align: str = "auto"      # auto | left | center | right
    line_height: float = 1.35
    opacity: float = 1.0
    exact: Exact | None = None


@dataclass
class Cluster:
    face: Face
    glyphs: tuple     # ((glyph id, dx, dy), ...) in font units
    advance: float    # font units, after kerning
    text: str
    fake_bold: bool = False
    fake_italic: bool = False
    scale: float = 1.0


@dataclass
class TextLine:
    clusters: list    # visual order, left to right
    width: float      # points
    rtl: bool
    text: str


@dataclass
class Layout:
    lines: list
    style: TextStyle
    width: float
    ascent: float     # points, first baseline below the top
    pitch: float
    descent: float

    @property
    def height(self):
        return self.ascent + self.descent + self.pitch * (len(self.lines) - 1)


def _levels(text: str, rtl: bool) -> list:
    st = bidi.get_empty_storage()
    st["base_level"], st["base_dir"] = (1, "R") if rtl else (0, "L")
    bidi.get_embedding_levels(text, st)
    bidi.explicit_embed_and_overrides(st)
    bidi.resolve_weak_types(st)
    bidi.resolve_neutral_types(st, False)
    bidi.resolve_implicit_levels(st, False)
    levels = [c["level"] for c in st["chars"]]
    return levels if len(levels) == len(text) else [int(rtl)] * len(text)


def _pick(ch: str, style: TextStyle, previous):
    book = fonts()
    main = book.face(style.family, style.bold, style.italic)
    if main[0].has(ch) or ch.isspace():
        return main if not (ch.isspace() and previous) else previous
    if previous and previous[0].has(ch):
        return previous
    for fam in ("Noto Sans Arabic", "Noto Naskh Arabic", "Arimo", "Amiri", "Segoe UI Symbol",
                "Segoe UI", "Arial Unicode MS", "DejaVu Sans"):
        if fam in book.families:
            f = book.face(fam, style.bold, style.italic)
            if f[0].has(ch):
                return f
    return main


def _shape(text: str, style: TextStyle, rtl: bool) -> TextLine:
    text = "".join(c for c in text if c >= " " and c not in "\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff")
    if not text:
        return TextLine([], 0.0, rtl, "")
    levels = _levels(text, rtl)
    ex = style.exact or Exact()
    own = [None] * len(text)        # whole words the font of the file can write
    if ex.face:
        for m in re.finditer(r"\S+", text):
            writer = ex.face.writer(m[0])
            if writer:
                own[m.start():m.end()] = [(writer, False, False)] * (m.end() - m.start())
    runs, prev = [], None   # [level, picked font, start, end]
    for i, ch in enumerate(text):
        f = own[i] or prev if re.match(r"[\u064b-\u0652\u0670]", ch) and prev else own[i] or _pick(ch, style, prev if prev and not hasattr(prev[0], "spell") else None)
        if runs and runs[-1][0] == levels[i] and runs[-1][1] == f:
            runs[-1][3] = i + 1
        else:
            runs.append([levels[i], f, i, i + 1])
        prev = f
    # UAX #9 rule L2: reverse nested runs, highest level first
    for lv in range(max(r[0] for r in runs), 0, -1):
        i = 0
        while i < len(runs):
            if runs[i][0] >= lv:
                j = i
                while j < len(runs) and runs[j][0] >= lv:
                    j += 1
                runs[i:j] = runs[i:j][::-1]
                i = j
            else:
                i += 1
    out, width = [], 0.0
    for level, (face, fb, fi), a, b in runs:
        if hasattr(face, "spell"):
            spelt = [Cluster(face, glyphs, adv, text[i:j]) for i, j, glyphs, adv in face.spell(text, a, b) or ()]
            out += spelt[::-1] if level % 2 else spelt
            width += sum(c.advance / face.upem + ex.spacing for c in spelt) * style.size * ex.stretch
            continue
        buf = hb.Buffer()
        buf.add_codepoints([ord(c) for c in text], a, b - a)
        buf.guess_segment_properties()
        buf.direction = "rtl" if level % 2 else "ltr"
        # joined "fi" and "ti" stand out: Word and Excel leave them apart
        hb.shape(face.hb, buf, None if level % 2 else {"liga": False, "clig": False})
        groups = []
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            if not groups or groups[-1][0] != info.cluster:
                groups.append([info.cluster, [], 0])
            g = groups[-1]
            g[1].append((info.codepoint, g[2] + pos.x_offset, pos.y_offset))
            g[2] += pos.x_advance
        starts = sorted(g[0] for g in groups) + [b]
        nxt = dict(zip(starts, starts[1:]))
        for start, glyphs, adv in groups:
            adv *= ex.alike
            out.append(Cluster(face, tuple(glyphs), adv, text[start:nxt[start]], fb, fi, ex.alike))
            width += (adv / face.upem + ex.spacing) * style.size * ex.stretch
    return TextLine(out, width, rtl, text)


def layout(text: str, style: TextStyle, width: float | None = None, rtl: bool | None = None) -> Layout:
    """Break text into lines no wider than `width` points (None: only at newlines)."""
    lines = []
    for para in text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n"):
        d = is_rtl(para) if rtl is None else rtl
        whole = _shape(para, style, d)
        if width is None or whole.width <= width + 0.01:
            lines.append(whole)
            continue
        cur = ""
        for token in re.findall(r"\s+|\S+", para):
            if cur and _shape((cur + token).rstrip(), style, d).width > width:
                lines.append(_shape(cur.strip(), style, d))
                cur = token.lstrip()
            else:
                cur += token
            while cur and len(cur) > 1 and _shape(cur.rstrip(), style, d).width > width:
                n = len(cur) - 1      # a single word wider than the box
                while n > 1 and _shape(cur[:n], style, d).width > width:
                    n -= 1
                lines.append(_shape(cur[:n], style, d))
                cur = cur[n:]
        if cur.strip():
            lines.append(_shape(cur.strip(), style, d))
    face = fonts().face(style.family, style.bold, style.italic)[0]
    pitch = style.size * style.line_height
    natural = (face.ascent + face.descent) * style.size
    lead = max(0.0, (pitch - natural) / 2)
    return Layout(lines, style, width if width is not None else max((x.width for x in lines), default=0.0),
                  face.ascent * style.size + lead, max(pitch, natural * 0.8), face.descent * style.size + lead)


# ---------------------------------------------------------------- PDF output

class _Subset:
    """An embedded font made of exactly the clusters that were used."""

    def __init__(self, name: str, hidden: bool):
        self.name, self.hidden = name, hidden
        self.ids: dict = {}
        self.items: list = []    # (cluster, width/1000)

    def cid(self, c: Cluster):
        key = (id(c.face), c.glyphs, c.text, c.fake_bold, c.fake_italic, c.scale)
        if key not in self.ids:
            self.ids[key] = len(self.items) + 1
            self.items.append((c, round(c.advance * 1000 / c.face.upem)))
        n = self.ids[key]
        return n, self.items[n - 1][1]

    def _outline(self, c: Cluster):
        pen = TTGlyphPen(None)
        if not self.hidden:
            k = 1000 / c.face.upem * c.scale
            quad = Cu2QuPen(pen, 0.6, reverse_direction=False)
            for shift in ((0, 14) if c.fake_bold else (0,)):
                for gid, dx, dy in c.glyphs:
                    rec = DecomposingRecordingPen(c.face.glyphs)
                    c.face.glyphs[c.face.order[gid]].draw(rec)
                    rec.replay(TransformPen(quad, (k, 0, 0.21 * k if c.fake_italic else 0, k,
                                                   dx * k + shift, dy * k)))
        return pen.glyph()

    def font_file(self) -> bytes:
        names = [".notdef"] + [f"g{i + 1}" for i in range(len(self.items))]
        glyphs = {".notdef": TTGlyphPen(None).glyph()}
        widths = {".notdef": (500, 0)}
        for n, (c, w) in zip(names[1:], self.items):
            glyphs[n] = self._outline(c)
            widths[n] = (max(0, w), 0)
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder(names)
        fb.setupCharacterMap({0xE000 + i: n for i, n in enumerate(names[1:6000])})
        fb.setupGlyf(glyphs)
        table = fb.font["glyf"]
        fb.setupHorizontalMetrics({n: (w, getattr(table[n], "xMin", 0) or 0) for n, (w, _) in widths.items()})
        fb.setupHorizontalHeader(ascent=1000, descent=-300)
        fb.setupNameTable({"familyName": self.name, "styleName": "Regular"})
        fb.setupOS2()
        fb.setupPost()
        out = io.BytesIO()
        fb.save(out)
        return out.getvalue()

    def embed(self, doc: pymupdf.Document) -> int:
        def new(obj, stream=None):
            x = doc.get_new_xref()
            doc.update_object(x, obj)
            if stream is not None:
                doc.update_stream(x, stream, new=True, compress=True)
            return x
        data = self.font_file()
        ff = new(f"<</Length1 {len(data)}>>", data)
        mark = zlib.crc32(data)         # two different sets of letters never share a name
        tag = "".join(chr(65 + mark // 26 ** i % 26) for i in range(6))
        name = tag + "+" + re.sub(r"[^A-Za-z0-9-]", "", self.name)
        fd = new(f"<</Type/FontDescriptor/FontName/{name}/Flags 4/FontBBox[-500 -500 2000 1300]/ItalicAngle 0"
                 f"/Ascent 1000/Descent -300/CapHeight 700/StemV 80/FontFile2 {ff} 0 R>>")
        w = " ".join(str(max(0, x)) for _, x in self.items)
        cid = new(f"<</Type/Font/Subtype/CIDFontType2/BaseFont/{name}/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)"
                  f"/Supplement 0>>/FontDescriptor {fd} 0 R/DW 500/W[1[{w}]]/CIDToGIDMap/Identity>>")
        rows = [f"<{i + 1:04x}> <{(c.text or ' ').encode('utf-16-be').hex()}>" for i, (c, _) in enumerate(self.items)]
        body = "".join(f"{len(rows[i:i + 100])} beginbfchar\n" + "\n".join(rows[i:i + 100]) + "\nendbfchar\n"
                       for i in range(0, len(rows), 100))
        cm = new("<<>>", ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
                          "/CIDSystemInfo <</Registry (Adobe)/Ordering (UCS)/Supplement 0>> def\n"
                          "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
                          "1 begincodespacerange <0000> <ffff> endcodespacerange\n" + body +
                          "endcmap CMapName currentdict /CMap defineresource pop end end").encode())
        return new(f"<</Type/Font/Subtype/Type0/BaseFont/{name}/Encoding/Identity-H"
                   f"/DescendantFonts[{cid} 0 R]/ToUnicode {cm} 0 R>>")


class Overlay:
    """Collects text for one page, then puts it there in a single step."""

    def __init__(self, page: pymupdf.Page, hidden: bool = False):
        self.page, self.hidden = page, hidden
        self.ops: list = []
        self.subsets: dict = {}
        self.alphas: dict = {}
        self.h = page.rect.height

    def _alpha(self, value: float) -> str:
        return self.alphas.setdefault(round(value, 3), f"A{len(self.alphas)}")

    def slope(self, tilt: float, x: float, y: float, cx: float, cy: float):
        """Matrix for a line whose level position is (x, y), turned by `tilt` about (cx, cy)."""
        if abs(tilt) < 0.15:
            return None
        m = pymupdf.Matrix(-tilt)
        dx, dy = x - cx, cy - y
        return m.a, m.b, m.c, m.d, cx + dx * m.a + dy * m.c, self.h - cy + dx * m.b + dy * m.d

    def line(self, ln: TextLine, style: TextStyle, x: float, y: float, matrix=None, hscale: float = 1.0):
        """Draw one line; (x, y) is the left end of its baseline, y measured downwards."""
        if not ln.clusters:
            return
        size = style.size
        label = next((c.face.name.split("+")[-1] for c in ln.clusters if hasattr(c.face, "spell")),
                     style.family + ("-Bold" if style.bold else "") + ("-Italic" if style.italic else ""))
        sub = self.subsets.setdefault(label, _Subset(label, self.hidden))
        arr, hexes = [], ""
        for c in ln.clusters:
            n, w = sub.cid(c)
            hexes += f"{n:04x}"
            gap = w - c.advance * 1000 / c.face.upem
            if abs(gap) > 0.4 or w < 0:
                arr.append(f"<{hexes}>{gap:.1f}")
                hexes = ""
        if hexes:
            arr.append(f"<{hexes}>")
        a, b, c_, d, e, f = matrix or (1, 0, 0, 1, x, self.h - y)
        r, g, bl = style.color
        ex = style.exact or Exact()
        c_, d = c_ + ex.slant * a, d + ex.slant * b
        self.ops.append(f"q {a:.5f} {b:.5f} {c_:.5f} {d:.5f} {e:.3f} {f:.3f} cm")
        if style.opacity < 1:
            self.ops.append(f"/{self._alpha(style.opacity)} gs")
        self.ops.append(f"{r:.4f} {g:.4f} {bl:.4f} rg")
        key = "F%d" % list(self.subsets).index(label)
        mode = 3 if self.hidden else 0
        if ex.stroke and not self.hidden:
            mode = 2
            self.ops.append(f"{r:.4f} {g:.4f} {bl:.4f} RG {ex.stroke * size:.3f} w")
        self.ops.append(f"BT /{key} {size:.3f} Tf {mode} Tr {hscale * ex.stretch * 100:.2f} Tz {ex.spacing * size:.3f} Tc [{''.join(arr)}] TJ ET")
        if not self.hidden:
            for on, dy in ((style.underline, -0.12), (style.strike, 0.28)):
                if on:
                    self.ops.append(f"0 {dy * size:.3f} {ln.width * hscale:.3f} {max(0.5, size * 0.055):.3f} re f")
        self.ops.append("Q")

    def block(self, lay: Layout, x: float, y: float):
        """Draw a layout with its top left corner at (x, y)."""
        for i, ln in enumerate(lay.lines):
            self.line(ln, lay.style, x + self.offset(lay, ln), y + lay.ascent + i * lay.pitch)

    @staticmethod
    def offset(lay: Layout, ln: TextLine) -> float:
        al = lay.style.align
        if al == "auto":
            al = "right" if ln.rtl else "left"
        return {"left": 0.0, "center": (lay.width - ln.width) / 2, "right": lay.width - ln.width}[al]

    def commit(self, overlay: bool = True):
        if not self.ops:
            return
        r = self.page.rect
        tmp = pymupdf.open()
        tp = tmp.new_page(width=r.width, height=r.height)
        fonts_ = "".join(f"/F{i} {s.embed(tmp)} 0 R" for i, s in enumerate(self.subsets.values()))
        gs = "".join(f"/{n}<</ca {a}/CA {a}>>" for a, n in self.alphas.items())
        tmp.xref_set_key(tp.xref, "Resources", f"<</Font<<{fonts_}>>/ExtGState<<{gs}>>>>")
        cx = tmp.get_new_xref()
        tmp.update_object(cx, "<<>>")
        tmp.update_stream(cx, "\n".join(self.ops).encode(), new=True, compress=True)
        tmp.xref_set_key(tp.xref, "Contents", f"{cx} 0 R")
        src = pymupdf.open("pdf", tmp.tobytes())
        self.page.show_pdf_page(r, src, 0, overlay=overlay)


def bearings(ln: TextLine, style: TextStyle) -> tuple:
    """How far the ink of a line stays inside its width on the left and on the right, in points."""
    def box(c):
        pen = BoundsPen(c.face.glyphs)
        for gid, dx, _ in c.glyphs:
            c.face.glyphs[c.face.order[gid]].draw(TransformPen(pen, (1, 0, 0, 1, dx, 0)))
        return pen.bounds
    if not ln.clusters:
        return 0.0, 0.0
    first, last = ln.clusters[0], ln.clusters[-1]
    a, b = box(first), box(last)
    k = style.size * (style.exact.stretch if style.exact else 1.0)
    return (a[0] * first.scale / first.face.upem * k if a else 0.0,
            (last.advance - b[2] * last.scale) / last.face.upem * k if b else 0.0)


def restyle(style: TextStyle, **changes) -> TextStyle:
    """Change a style. Another font, or another weight, is no longer the font of the file."""
    if style.exact and any(k in changes and changes[k] != getattr(style, k) for k in ("family", "bold", "italic")):
        fin = style.exact.finish
        changes["exact"] = Exact(finish=fin.plain()) if fin else None
    return replace(style, **changes)
