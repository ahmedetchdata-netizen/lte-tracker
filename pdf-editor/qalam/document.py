"""The PDF being edited: every change goes through here and can be undone."""
from __future__ import annotations

import contextlib
import math
import os
import re
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pymupdf
from PySide6.QtCore import QPointF
from PySide6.QtGui import QTransform

from . import content, marks, pagetext, rub, samefont
from .cells import CellEdits
from .finish import pen
from .textengine import Exact, Overlay, TextStyle, bearings, fonts, is_rtl, layout

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

MAX_UNDO = 40
MAX_UNDO_BYTES = 1_500_000_000
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif")
PERMISSIONS = {"print": pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ, "copy": pymupdf.PDF_PERM_COPY,
               "modify": pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ASSEMBLE,
               "annotate": pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM}


class PasswordNeeded(Exception):
    pass


class Restricted(Exception):
    """The author does not allow changes; the owner password lifts that."""


def parse_pages(spec: str, count: int) -> list:
    """'1-3, 7, 10-' -> [0, 1, 2, 6, 9, ...]; raises ValueError when malformed."""
    spec = spec.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩،", "0123456789,")).strip()
    if not spec:
        return list(range(count))
    out = []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)|(\d+)", part)
        if not m:
            raise ValueError(part)
        if m[3]:
            a = b = int(m[3])
        else:
            a, b = int(m[1] or 1), int(m[2] or count)
        if not (1 <= a <= count and 1 <= b <= count):
            raise ValueError(part)
        out.extend(range(a - 1, b) if a <= b else range(a - 1, b - 2, -1))
    return out


class Document(CellEdits):
    def __init__(self, pdf: pymupdf.Document, path: str | None = None):
        self.pdf, self.path = pdf, path
        self.dirty = False
        self.security: dict | None = None    # applied when saving
        self.readonly = False
        self._dir = Path(tempfile.mkdtemp(prefix="qalam-"))
        self._undo: list = []                # [(file, label)]
        self._redo: list = []
        self._n = 0
        self._depth = 0
        self._original: str | None = None    # the file as it was opened
        self.version = 0

    # ------------------------------------------------------------ opening, saving

    @classmethod
    def open(cls, path: str, password: str = "") -> "Document":
        if path.lower().endswith(IMAGE_TYPES):
            d = cls.blank(0)
            d._append_images([path])
            d.path = None
            d.dirty = True
            return d
        data = Path(path).read_bytes()       # keeps the file itself free for saving
        pdf = pymupdf.open("pdf", data)
        locked = pdf.needs_pass
        level = pdf.authenticate(password) if (password or locked) else 0
        if locked and not level:
            raise PasswordNeeded()
        perms, encrypted = pdf.permissions, bool(pdf.metadata.get("encryption"))
        owner = bool(level & 4)
        if not pdf.is_pdf:
            pdf = pymupdf.open("pdf", pdf.convert_to_pdf())
        if encrypted:
            pdf = pymupdf.open("pdf", pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE))
        d = cls(pdf, path)
        if encrypted:
            d.readonly = not owner and not perms & pymupdf.PDF_PERM_MODIFY
            d.security = {"user": password if locked else "", "owner": password, "permissions": perms}
        return d

    @classmethod
    def blank(cls, pages: int = 1, width: float = 595.32, height: float = 841.92) -> "Document":
        pdf = pymupdf.open()
        for _ in range(pages):
            pdf.new_page(width=width, height=height)
        return cls(pdf)

    def close(self):
        self.pdf.close()
        shutil.rmtree(self._dir, ignore_errors=True)

    def save(self, path: str, compact: bool = True):
        opts = {"garbage": 3 if compact else 0, "deflate": True}
        if self.security:
            s = self.security
            opts.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=s["user"], owner_pw=s["owner"] or s["user"],
                        permissions=s["permissions"])
        else:
            opts["encryption"] = pymupdf.PDF_ENCRYPT_NONE
        data = self.pdf.tobytes(**opts)
        # Write beside the target, then swap: a crash never leaves half a file.
        target = Path(path)
        fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        self.path, self.dirty = str(path), False

    # ------------------------------------------------------------ undo

    def _snapshot(self) -> str:
        self._n += 1
        f = self._dir / f"{self._n}.pdf"
        f.write_bytes(self.pdf.tobytes(garbage=0, encryption=pymupdf.PDF_ENCRYPT_NONE)
                      if self.pdf.page_count else b"")
        return str(f)

    def _restore(self, file: str):
        self.pdf.close()
        data = Path(file).read_bytes()
        self.pdf = pymupdf.open("pdf", data) if data else pymupdf.open()

    @contextlib.contextmanager
    def edit(self, label: str = ""):
        """Wrap a change: one undo step, rolled back as a whole if it fails."""
        if self.readonly:
            raise Restricted()
        if self._depth:
            yield
            return
        snap = self._snapshot()
        self._depth = 1
        try:
            yield
        except BaseException:
            self._restore(snap)
            os.unlink(snap)
            self.version += 1
            raise
        finally:
            self._depth = 0
        if self._original is None:
            self._original = str(self._dir / "original.pdf")
            shutil.copyfile(snap, self._original)
        self._undo.append((snap, label))
        for f, _ in self._redo:
            os.unlink(f)
        self._redo.clear()
        while len(self._undo) > MAX_UNDO or \
                len(self._undo) > 1 and sum(os.path.getsize(f) for f, _ in self._undo) > MAX_UNDO_BYTES:
            os.unlink(self._undo.pop(0)[0])
        self.dirty = True
        self.version += 1

    def _step(self, src: list, dst: list) -> bool:
        if not src:
            return False
        file, label = src.pop()
        dst.append((self._snapshot(), label))
        self._restore(file)
        os.unlink(file)
        self.dirty = True
        self.version += 1
        return True

    def undo(self):
        return self._step(self._undo, self._redo)

    def redo(self):
        return self._step(self._redo, self._undo)

    def history(self) -> tuple:
        """-> (labels of all steps, how many of them are applied)"""
        return [t for _, t in self._undo] + [t for _, t in reversed(self._redo)], len(self._undo)

    def jump(self, step: int):
        while len(self._undo) > step and self.undo():
            pass
        while len(self._undo) < step and self.redo():
            pass

    def original(self) -> pymupdf.Document | None:
        if not self._original or not os.path.getsize(self._original):
            return None
        return pymupdf.open(self._original)

    @property
    def undo_label(self):
        return self._undo[-1][1] if self._undo else None

    @property
    def redo_label(self):
        return self._redo[-1][1] if self._redo else None

    # ------------------------------------------------------------ helpers

    def __len__(self):
        return self.pdf.page_count

    def _page(self, n: int) -> pymupdf.Page:
        """A page ready for changes: a rotated page becomes an upright one."""
        p = self.pdf[n]
        if p.rotation:
            p.remove_rotation()
            p = self.pdf[n]
        return p

    def size(self, n: int):
        r = self.pdf[n].rect
        return r.width, r.height

    # ------------------------------------------------------------ text

    def lines(self, n: int) -> list:
        return pagetext.extract_lines(self.pdf[n])

    def scan_look(self, n: int, ln):
        """How a recognised line looks in its scan: (family, bold, size, how far its baseline is off, colour, finish), or None."""
        known = self.__dict__.setdefault("_scan_looks", {})
        key = self._sight(n, ln)
        if key not in known:
            known[key] = None
            lifted = self._seen(n, ln)
            if lifted:
                from . import finish, fontmatch
                k = 72 / 250

                def letters(x):
                    return min(12, sum(c.isalnum() for c in x.text))

                def compare(x, among=None):
                    return fontmatch.compare(self._seen(n, x)[2], x.text, x.rtl, among)
                peers = [x for x in self._peers(n, ln) if self._seen(n, x)]
                lead = ln if letters(ln) > 3 or not peers else max(peers, key=letters)
                first = compare(lead)       # against every font there is; the others only against the likeliest of them
                likely = sorted(first, key=lambda f: first[f].score, reverse=True)[:9]
                mine = first if lead is ln else compare(ln, likely)
                votes = [(first if x is lead else compare(x, likely), min(8, letters(x)) * max(0.1, self._seen(n, x)[1].clear))
                         for x in peers]
                look = fontmatch.choose(mine, votes, letters(ln))
                clip, ink, _ = lifted
                if look and 0.5 * ln.size < look.size * k < 2.2 * ln.size:
                    style = TextStyle(look.family, look.size * k, bold=look.bold)
                    known[key] = (look.family, look.bold, look.size * k, clip.y0 + look.baseline * k - ln.baseline, ink.colour,
                                  finish.fit(ink, ln.text, style, ln.rtl))
                elif letters(ln):       # no font like it: its colour and softness at least
                    style = self._plain_style(ln)
                    known[key] = style.family, False, style.size, 0.0, ink.colour, finish.fit(ink, ln.text, style, ln.rtl)
        return known[key]

    def _sight(self, n: int, ln) -> tuple:
        return self.pdf[n].xref, ln.text, *(round(v) for v in ln.rect)

    def _seen(self, n: int, ln):
        """(clip, lifted ink, a level picture of it) of a recognised line, or None."""
        known = self.__dict__.setdefault("_sights", {})
        key = self._sight(n, ln)
        if key not in known:
            from . import fontmatch
            while len(known) > 30:
                known.pop(next(iter(known)))
            got = self._ink(self.pdf[n], ln, self._tilt(self.pdf[n], ln))
            known[key] = None
            if got:
                clip, core, lifted, slope = got
                deep = np.clip(lifted.depth, 0, 1)
                deep = np.clip(deep - deep[lifted.clean].mean(), 0, 1) * lifted.zone      # without what grain adds up to
                known[key] = clip, lifted, fontmatch.level(deep, slope,
                                                           (core[0] + core[2]) / 2, (core[1] + core[3]) / 2)
        return known[key]

    def _peers(self, n: int, ln, most=4) -> list:
        """Recognised lines nearby that are likely set in the same font. The same text again, or another code of the same make, tells nothing new."""
        me = self._sight(n, ln)

        def unlike(found):
            once: dict = {}
            for x in found:
                once.setdefault(re.sub(r"[A-Z]", "A", re.sub(r"\d", "0", x.text)), x)
            return list(once.values())[:most]
        def alike(x):
            return self._sight(n, x) != me and x.hidden and x.rtl == ln.rtl and 0.72 < x.level.height / max(1, ln.level.height) < 1.4 \
                and sum(c.isalnum() for c in x.text) > 3
        lines = [x for x in self.lines(n) if alike(x)]
        home = self.cell_of(n, ln)
        if home:        # the head of a table is often bold, its body is not
            t, c = home
            own = [(x, t.cell_at(pymupdf.Point((x.rect.x0 + x.rect.x1) / 2, x.baseline - 0.3 * x.size))) for x in lines]
            own = [(x, y) for x, y in own if y and (y.row == 0) == (c.row == 0)]
            return unlike([x for x, y in sorted(own, key=lambda p: (p[1].col != c.col, abs(p[1].row - c.row), abs(p[1].col - c.col)))])
        return unlike(sorted((x for x in lines if abs(x.row - ln.row) < 8 * ln.size), key=lambda x: abs(x.row - ln.row)))

    def _drop(self, n: int, ln) -> float:
        look = ln.hidden and any(c.isalnum() for c in ln.text) and self.scan_look(n, ln)
        return max(-0.4 * ln.size, min(0.4 * ln.size, look[3])) if look else 0.0

    def style_of(self, ln, n: int | None = None) -> TextStyle:
        """`n` is the page: with it, the look of recognised text is taken from the picture."""
        family = fonts().match(ln.font, ln.serif, ln.mono, bool(pagetext.R.search(ln.text)))
        if ln.hidden and n is not None and ln.text.strip():
            if not any(c.isalnum() for c in ln.text):       # a dash in a table says nothing about size
                home = self.cell_of(n, ln)
                if home:
                    return replace(self.cell_look(n, *home)[0], align="auto")
            look = self.scan_look(n, ln)
            if look:
                return TextStyle(look[0], round(look[2] * 4) / 4, look[4], look[1], align="auto", exact=Exact(finish=look[5]))
        if ln.hidden and ln.text.strip():
            return self._plain_style(ln)
        style = TextStyle(family, round(ln.size, 2), ln.color, ln.bold, ln.italic, align="auto")
        return self._exact(n, ln, style) if n is not None and not ln.tilt and ln.text.strip() else style

    @staticmethod
    def _plain_style(ln) -> TextStyle:
        """For recognised text that nothing else is known of: the size that fills the same width."""
        family = "Noto Naskh Arabic" if ln.rtl else "Tinos"
        wide = layout(ln.text, TextStyle(family, 10)).width
        size = min(max(10 * ln.level.width / max(wide, 1), ln.size * 0.75), ln.size * 1.7)
        return TextStyle(family, round(size * 2) / 2, (0, 0, 0), align="auto")

    def _exact(self, n: int, ln, style: TextStyle) -> TextStyle:
        """The same look with everything the file says about it, its own letters first of all."""
        page = self.pdf[n]
        spans = samefont.spans_of(page, ln)
        if not spans:
            return style
        size, stretch, spacing, slant, stroke, opacity = samefont.measure(ln, spans)
        name = max(spans, key=lambda x: len(x[1]))[0]["font"]
        style = replace(style, size=size, opacity=opacity)
        face = samefont.borrow(self.pdf, page, name, self.__dict__.setdefault("_borrowed", {}))
        ex = Exact(face, stretch, spacing, slant, stroke)
        if face:
            face.learn(page, self.lines(n))
            if not face.proven and (face.failed > 2 or not self._proves(page, ln, replace(style, exact=ex))):
                ex = replace(ex, face=None)
        if not fonts().named(ln.font, bool(pagetext.R.search(ln.text))):
            style, ex = self._alike(page, ln, style, ex)
        return replace(style, exact=ex)

    def _proves(self, page, ln, style) -> bool:
        """Write words of the page again with their own letters: is the picture the same?"""
        face, blank = style.exact.face, pymupdf.open()
        q = blank.new_page(width=page.rect.width, height=page.rect.height)
        o, box = Overlay(q), None
        for a, b in pagetext.words(ln)[:4]:
            lay = layout(ln.text[a:b], style, None, ln.rtl)
            if face.writes(ln.text[a:b]) and lay.lines:
                r = pagetext.area(ln, a, b)
                o.line(lay.lines[0], replace(style, color=(0, 0, 0), opacity=1), r.x0, ln.baseline)
                box = r if box is None else box | r
        if box is None:
            face.failed += 1
            return False
        o.commit()

        def seen(p):
            px = p.get_pixmap(dpi=200, clip=box, colorspace=pymupdf.csGRAY, alpha=False)
            return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32)
        a, b = seen(page), seen(q)
        h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        face.proven = samefont.likeness(a[:h, :w], b[:h, :w]) > 0.85
        face.failed += not face.proven
        return face.proven

    def _alike(self, page, ln, style, ex) -> tuple:
        """A font nobody here has: take the one whose letters look most like it."""
        known = self.__dict__.setdefault("_alikes", {})
        key = ln.font, ln.bold, ln.italic, bool(pagetext.R.search(ln.text))
        if key not in known:
            from . import fontmatch
            got = self._ink(page, ln, 0.0) if len(ln.text) > 3 else None
            look = got and fontmatch.best(np.clip(got[2].depth, 0, 1) * got[2].zone, ln.text, ln.rtl)
            if not look or not 0.5 < look.size * 72 / 250 / style.size < 2:
                return style, ex        # too little to go by; the next line may tell more
            known[key] = look.family, look.bold, look.size * 72 / 250 / style.size
        family, bold, ratio = known[key]
        return replace(style, family=family, bold=bold, italic=False), replace(ex, alike=ratio, slant=ex.slant or 0.2 * ln.italic)

    def _erase_text(self, page, lines: list):
        """Remove exactly these words, leaving neighbours, pictures and rules alone."""
        rows = pagetext.extract_lines(page)
        self._steady(page)
        for ln in lines:
            if ln.tilt:
                for r in ln.spots:
                    c = (r.tl + r.br) / 2
                    page.add_redact_annot(pymupdf.Rect(c, c) + (-0.3, -0.3, 0.3, 0.3), fill=False, cross_out=False)
                continue
            # Everything a rectangle touches goes, and in tight text the boxes of the lines above
            # and below reach into this one. So: a thin band at a height that is free of them.
            top, bottom = ln.rect.y0, ln.rect.y1
            for x in rows:
                if x.rect.x0 < ln.rect.x1 and x.rect.x1 > ln.rect.x0 and not pagetext.same_row(x, ln):
                    if x.row < ln.row:
                        top = max(top, x.rect.y1)
                    else:
                        bottom = min(bottom, x.rect.y0)
            y = (top + bottom) / 2 if bottom > top else ln.baseline - 0.28 * ln.size
            half = min(0.06 * ln.size, max(0.02, (bottom - top) / 5))
            page.add_redact_annot(pymupdf.Rect(ln.rect.x0 + 0.2, y - half, ln.rect.x1 - 0.2, y + half), fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)

    # strings, comments and inline pictures may hold any bytes, "BT" among them: they are matched to be skipped
    _TEXT_START = re.compile(rb"\((?:[^()\\]|\\.|\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\))*\)|%[^\r\n]*|<[0-9A-Fa-f\s]*>"
                             rb"|(?<![^\s\]>)])BI\s.*?\sID\s.*?\sEI(?=\s|$)"
                             rb"|(?<![^\s\]>)])(BT)(?=[\s/\[(<])(?!\s+0 0 Td)", re.S)

    def _steady(self, page):
        """Give every piece of text on the page an explicit start.

        When a whole piece is erased, MuPDF 1.28 adds its width to the next one, unless that one says
        where it starts. `0 0 Td` says so and changes nothing else.
        """
        for xref in dict.fromkeys(page.get_contents() + [x[0] for x in page.get_xobjects()]):
            data = page.parent.xref_stream(xref) or b""
            new = self._TEXT_START.sub(lambda m: m[0] + b" 0 0 Td " if m[1] else m[0], data)
            if new != data:
                page.parent.update_stream(xref, new)

    def background(self, page, rect) -> tuple:
        """Dominant light colour around the edge of a region."""
        r = (pymupdf.Rect(rect) + (-2, -2, 2, 2)) & page.rect
        if r.is_empty:
            return (1, 1, 1)
        px = page.get_pixmap(clip=r, dpi=100, colorspace=pymupdf.csRGB, alpha=False)
        edge = [px.pixel(x, y) for x in range(px.width) for y in (0, px.height - 1)] + \
               [px.pixel(x, y) for y in range(px.height) for x in (0, px.width - 1)]
        edge.sort(key=sum)
        c = edge[int(len(edge) * 0.6)]
        return tuple(v / 255 for v in c)

    def replace_lines(self, n: int, lines: list, text: str, style: TextStyle):
        """Rewrite existing text in place. `lines` is one line or one paragraph."""
        if len(lines) == 1:
            self.replace_words(n, lines[0], 0, len(lines[0].text), text, style)
            return
        drop = self._drop(n, lines[0])
        with self.edit("text"):
            page = self._page(n)
            box = lines[0].level
            for ln in lines[1:]:
                box |= ln.level
            tilt, ink = self._lift(page, [ln for ln in lines if ln.hidden])
            self._erase_text(page, lines)
            if ink and max(style.color) < 0.1 and not self.scan_look(n, lines[0]):      # match the ink of the scan
                style = replace(style, color=ink[0][2])
            if text.strip():
                self._place(page, lines, box, text, style, lines[0].tilt or tilt, drop)

    # -- word by word: what is not chosen keeps its exact place

    def replace_words(self, n: int, ln, a: int, b: int, text: str, style: TextStyle | None = None, hold=True,
                      edge: float | None = None, must=True) -> bool:
        """Rewrite characters a..b of a line and nothing else.

        The new words start where the old ones started. The other words do not move, except when the
        new ones have no room: then the rest of the same phrase makes way, never its neighbours.
        hold=False lets the rest of the phrase follow, closing or opening the gap.
        `edge` is a side the text may not cross. With must=False nothing happens, and the
        result is False, when the words would have to be squeezed.
        """
        part = pagetext.cut(ln, a, b)
        text = " ".join(text.split("\n")).strip()
        style = style or self.word_style(ln, a, b, n)
        if style.exact and style.exact.face and not style.exact.face.writes(text):
            samefont.learn_more(style.exact.face, self.pdf, n, text, self.__dict__.setdefault("_borrowed", {}))
        if not text:
            self.delete_words(n, [(ln, a, b)])
            return True
        lay = layout(text, style, None, is_rtl(text))
        wide = lay.lines[0].width
        if edge is None:
            home = self.cell_of(n, ln)
            if home:        # a cell is a room with walls, printed or scanned
                edge = home[1].rect.x0 + 2 if ln.rtl else home[1].rect.x1 - 2
        tail, push, scale = self._make_room(n, ln, a, b, wide, style.size, hold, edge)
        middle = self._centred(n, ln) if (a, b) == (0, len(ln.text)) else None
        if middle:      # alone in the middle of a cell: it stays in the middle
            push, scale = 0, min(1.0, middle[1] / wide)
        if scale < 0.9 and not must:
            return False
        drop, reach = self._drop(n, ln), None
        if part.hidden:
            got = self._ink(self.pdf[n], part, self._tilt(self.pdf[n], part))
            if got:
                left, right = got[2].reach(got[3])
                mid = (got[0].x0 + got[0].x1) / 2
                reach = mid + left * 72 / 250, mid + right * 72 / 250
        with self.edit("text"):
            page = self._page(n)
            tilt, ink = self._lift(page, [part] if part.hidden else [])
            self._erase_text(page, [part])      # before others move to where it was
            if tail and abs(push) > 0.05:
                self.move_words(n, [(ln, *w) for w in tail], (push, 0))
                page = self._page(n)
            if ink and max(style.color) < 0.1 and not self.scan_look(n, ln):
                style = replace(style, color=ink[0][2])
            if scale < 0.8:         # far too long: smaller letters look better than crushed ones
                style = replace(style, size=style.size * scale / 0.8)
                lay, scale = layout(text, style, None, is_rtl(text)), 0.8
            r, o, y = part.level, pen(page, style), part.baseline + drop
            if reach and not middle:        # start where the ink started: boxes of recognised words are rough
                left, right = bearings(lay.lines[0], style)
                r.x0, r.x1 = max(r.x0 - 3, min(r.x0 + 3, reach[0] - left * scale)), max(r.x1 - 3, min(r.x1 + 3, reach[1] + right * scale))
            x = r.x1 - lay.lines[0].width * scale if ln.rtl else r.x0
            if middle:
                x = middle[0] - lay.lines[0].width * scale / 2
            o.line(lay.lines[0], style, x, y, hscale=scale,
                   matrix=o.slope(part.tilt or tilt, x, y, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
            o.commit()
        return True

    def _centred(self, n, ln) -> tuple | None:
        """(middle, room) if this line stands by itself in the middle of a cell."""
        home = self.cell_of(n, ln)
        if home and len(self.lines_in(self.lines(n), home[1].rect)) == 1:
            c, r = home[1].rect, ln.level
            left, right = r.x0 - c.x0, c.x1 - r.x1
            if abs(left - right) < max(2.0, 0.07 * c.width) and min(left, right) > 3:
                return (r.x0 + r.x1) / 2, c.width - 4
        return None

    def _make_room(self, n, ln, a, b, wide, size, hold, edge) -> tuple:
        """-> (words that move, how far to the right, width scale of the new words)"""
        box = pagetext.cut(ln, a, b).level
        way = -1 if ln.rtl else 1               # the direction the text grows in
        start = box.x1 if ln.rtl else box.x0

        def far(r):                             # distances from the start, near and far side
            d = sorted(((r.x0 - start) * way, (r.x1 - start) * way))
            return d[0], d[1]
        after = []
        for w in pagetext.words(ln):
            if w[1] <= a or w[0] >= b:
                d = far(pagetext.area(ln, *w))
                if d[0] + d[1] > 0:
                    after.append((d, w))
        first = min((d[0] for d, _ in after), default=None)
        last = max((d[1] for d, _ in after), default=box.width)
        space = 0.25 * size
        if first is None and wide <= box.width or first is not None and hold and wide <= first - min(space, max(first - box.width, 0.2 * size)):
            return [], 0.0, 1.0
        limit = self._free_until(n, ln, start, way, max(last, box.width), edge)
        if first is None:
            return [], 0.0, min(1.0, limit / wide)
        room = first - space
        if hold and wide * 0.93 <= room:        # a hair narrower, and nobody has to move
            return [], 0.0, room / wide
        gap = space if hold else max(first - box.width, 0.2 * size)
        push = wide + gap - first
        push = min(push, max(0.0, limit - last))
        return [w for _, w in after], push * way, max(0.05, min(1.0, (first + push - gap) / wide))

    def _free_until(self, n, ln, start, way, last, edge) -> float:
        """How far from the start a phrase may reach: up to its neighbour, a rule, or the paper's edge."""
        page = self.pdf[n]
        limit = (page.rect.width - 5 - start) if way > 0 else start - 5
        if edge is not None:
            limit = min(limit, (edge - start) * way)
        band = pymupdf.Rect(ln.level)
        band.y0, band.y1 = ln.baseline - 0.6 * ln.size, ln.baseline
        for x in self.lines(n):
            r = x.level
            if min(r.y1, band.y1) - max(r.y0, band.y0) > 0.3 * ln.size:
                near = min((r.x0 - start) * way, (r.x1 - start) * way)
                if near > last - 1:
                    limit = min(limit, near - 0.5 * ln.size)
        for d in page.get_cdrawings():
            r = pymupdf.Rect(d["rect"])
            if r.y0 < band.y1 and r.y1 > band.y0:
                for side in (r.x0, r.x1):
                    if (side - start) * way > last - 0.5:
                        limit = min(limit, (side - start) * way - 1.5)
        return max(limit, last)

    def word_style(self, ln, a: int, b: int, n: int | None = None) -> TextStyle:
        """The look of these words. A recognised word is too short to measure, so its line is asked."""
        return self.style_of(ln if ln.hidden else pagetext.cut(ln, a, b), n)

    def delete_words(self, n: int, spans: list):
        """Take words off the page: [(line, start, end)]. Nothing else moves."""
        with self.edit("delete text"):
            page = self._page(n)
            parts = [pagetext.cut(*s) for s in spans]
            self._lift(page, [p for p in parts if p.hidden])
            self._erase_text(page, parts)

    def _lift(self, page, lines: list, shift=None) -> tuple:
        """Cover scanned words with clean paper: (their tilt, [(clip, ink png, colour)]).

        Words that are apart from their paper are only taken off it, or moved by `shift` if there is one: then without a png."""
        if not lines:
            return 0.0, []
        from . import apart
        tilt, out, gone = self._tilt(page, lines[0]), [], []
        for ln in lines:
            own = [i for i in apart.words_in(page, ln) if i not in gone]
            if own:
                r = pymupdf.Rect(own[0]["rect"])
                for i in own:
                    r |= i["rect"]
                out.append((r, None, rub.colour_of(self.pdf, own[0]["xref"])))
                gone += own
                continue
            got = self._ink(page, ln, self._tilt(page, ln))
            if got:
                clip, _, lifted, _ = got
                rub.lay(page, clip, lifted.cover)
                out.append((clip, lifted.ink, lifted.colour))
        if gone:
            dx, dy = shift or (0, 0)
            self._settle(page, [(i, [tuple(i["rect"] + (dx, dy, dx, dy))] if shift else []) for i in gone])
        return tilt, out

    def _tilt(self, page, ln) -> float:
        """How far a recognised line leans, in degrees."""
        if ln.tilt:
            return ln.tilt
        home = self.cell_of(page.number, ln)
        if home and home[0].move:
            r, t = ln.rect, home[0]
            a, b = (t.move.inverted()[0].map(t.move.map(QPointF(x, (r.y0 + r.y1) / 2)) + QPointF(d, 0)) for x, d in ((r.x0, 0), (r.x0, 50)))
            return math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x()))
        return self._slope(page)

    def _slope(self, page) -> float:
        """How far the lines of a scanned page lean, in degrees."""
        from .scan import skew_angle
        known, key = self.__dict__.setdefault("_slopes", {}), self._pictures(page)
        if key not in known:
            known[key] = skew_angle(self._gray(page, 100)[0])
        return known[key]

    def _ink(self, page, ln, slope: float):
        """(clip, the line's box in it, what lift_ink says, slope) for scanned words, at 250 dpi."""
        from .scan import lift_ink
        clip, core, px, walls = self._ink_place(page, ln, slope)
        got = lift_ink(px, core, slope, walls)
        return (clip, core, got, slope) if got else None

    def _ink_place(self, page, ln, slope: float, whole=None) -> tuple:
        """(clip, the line's box in it, its pixels, the walls around it). whole: the page at 250 dpi, if it is at hand."""
        r, k = ln.level, 250 / 72
        pad = r.height * 0.8 + abs(math.tan(math.radians(slope))) * r.width / 2
        side = max(r.height, 40)        # far enough to tell the rules of a table from letters
        clip = (r + (-side, -pad, side, pad)) & page.rect
        core = ((r.x0 - clip.x0) * k, (r.y0 - clip.y0) * k, (r.x1 - clip.x0) * k, (r.y1 - clip.y0) * k)
        if whole is None:
            px = page.get_pixmap(dpi=250, clip=clip, alpha=False, colorspace=pymupdf.csRGB)
            at = px.x, px.y
            px = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3)
        else:
            b = (clip * pymupdf.Matrix(k, k)).irect
            at = b.x0, b.y0
            px = whole[b.y0:b.y1, b.x0:b.x1]
        return clip, core, px, self._walls(page.number, ln, px, at, k)

    def _walls(self, n: int, ln, pixels, corner, k: float) -> tuple | None:
        """Two masks for a picture of a part of the page: the inside of the cell around a line, and the borders of its table."""
        from .scan import luminance, trace
        home = self.cell_of(n, ln)
        if not home:
            return None
        t, own = home
        level = t.level or t
        back = QTransform.fromScale(k, k) if not t.level else t.move.inverted()[0] * QTransform.fromScale(k, k)
        back *= QTransform.fromTranslate(-corner[0], -corner[1])
        g = luminance(pixels.astype(np.float32))
        high, wide = g.shape
        inside, walls = np.ones((high, wide), bool), np.zeros((high, wide), bool)
        r = next(c.rect for c in level.cells if (c.row, c.col) == (own.row, own.col))
        for flat in (True, False):
            sides: dict = {}
            for c in level.cells:
                q = c.rect
                for at, a, b in ((q.y0, q.x0, q.x1), (q.y1, q.x0, q.x1)) if flat else ((q.x0, q.y0, q.y1), (q.x1, q.y0, q.y1)):
                    sides.setdefault(round(at, 1), []).append((a, b))
            m, full = (g, (inside, walls)) if flat else (g.T, (inside.T, walls.T))
            along, across = np.arange(m.shape[1]), np.arange(m.shape[0])[:, None]
            for at, parts in sides.items():
                lo, hi = min(a for a, _ in parts), max(b for _, b in parts)
                p, q = (back.map(QPointF(u, at) if flat else QPointF(at, u)) for u in (lo, hi))
                (x0, y0), (x1, y1) = ((p.x(), p.y()), (q.x(), q.y())) if flat else ((p.y(), p.x()), (q.y(), q.x()))
                if x1 - x0 < 1:
                    continue
                line = y0 + (along - x0) * (y1 - y0) / (x1 - x0)
                if line.max() < -3 * k or line.min() > m.shape[0] + 3 * k:
                    continue
                here = np.zeros(m.shape[1], bool)
                for a, b in parts:
                    a, b = (int(x0 + (u - lo) / (hi - lo) * (x1 - x0)) for u in (a, b))
                    here[max(0, a - 2):max(0, b + 3)] = True
                line = line + trace(m, line, here, 2.6 * k)
                full[1][(np.abs(across + 0.5 - line) <= 0.7 * k) & here] = True
                near, far = (r.y0, r.y1) if flat else (r.x0, r.x1)
                if abs(at - near) < 0.2:
                    full[0][across + 0.5 < line + 0.25 * k] = False
                elif abs(at - far) < 0.2:
                    full[0][across + 0.5 > line - 0.25 * k] = False
        return inside, walls

    @staticmethod
    def _place(page, lines, box, text, style, tilt=0.0, drop=0.0):
        """Set a paragraph of several lines again in the same box."""
        first = lines[0]
        pitch = (lines[-1].baseline - first.baseline) / (len(lines) - 1)
        style = replace(style, line_height=max(0.8, pitch / first.size))
        lay = layout(text, style, box.width + 0.5, None)
        centred = all(abs((ln.rect.x0 + ln.rect.x1) / 2 - (box.x0 + box.x1) / 2) < 2 for ln in lines) \
            and max(ln.rect.width for ln in lines) - min(ln.rect.width for ln in lines) > 6
        al = style.align
        if al == "auto":
            al = "center" if centred else "right" if first.rtl else "left"
        o = pen(page, style)
        for i, ln in enumerate(lay.lines):
            x = {"left": box.x0, "right": box.x1 - ln.width, "center": (box.x0 + box.x1 - ln.width) / 2}[al]
            y = first.baseline + drop + i * lay.pitch
            o.line(ln, style, x, y, matrix=o.slope(tilt, x, y, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2))
        o.commit()

    def move_lines(self, n: int, lines: list, shift):
        self.move_words(n, [(ln, 0, len(ln.text)) for ln in lines], shift)

    def move_words(self, n: int, spans: list, shift):
        """Move words exactly as they look, original fonts included."""
        with self.edit("move"):
            page = self._page(n)
            parts = [pagetext.cut(*s) for s in spans]
            if any(p.hidden for p in parts):
                self._move_scanned(page, parts, shift)
                return
            # by place: once a word is gone, the rest of its line may read as two phrases
            def mine(ln, w):
                r = pagetext.area(ln, *w)
                return any(p.rect.x0 - 0.5 <= (r.x0 + r.x1) / 2 <= p.rect.x1 + 0.5 and abs(p.baseline - ln.baseline) < 1 for p in parts)
            others = []
            for ln in pagetext.extract_lines(page):
                rest = [w for w in pagetext.words(ln) if not mine(ln, w)]
                others += [ln] if len(rest) == len(pagetext.words(ln)) else [pagetext.cut(ln, *w) for w in rest]
            taken = content.lift(page, self._erase_text, others)
            page = self.pdf[n]
            self._erase_text(page, parts)
            content.apply(page, content.Job())      # drops what is empty now
            content.put(page, taken, shift)

    def _move_scanned(self, page, lines, shift):
        """The picture of the words moves, and the text behind it moves along."""
        _, ink = self._lift(page, lines, shift)
        self._erase_text(page, lines)
        for clip, png, _ in ink:
            if png:
                rub.lay(page, clip + (shift[0], shift[1], shift[0], shift[1]), png)
        o = Overlay(page, hidden=True)
        for ln in lines:
            st = TextStyle("Noto Sans Arabic", ln.size)
            lay = layout(ln.text, st, None, ln.rtl)
            if lay.lines and lay.lines[0].width > 0:
                r = ln.level
                o.line(lay.lines[0], st, r.x0 + shift[0], ln.baseline + shift[1], hscale=max(0.05, r.width / lay.lines[0].width),
                       matrix=o.slope(ln.tilt, r.x0 + shift[0], ln.baseline + shift[1],
                                      (r.x0 + r.x1) / 2 + shift[0], (r.y0 + r.y1) / 2 + shift[1]))
        o.commit()

    def delete_lines(self, n: int, lines: list):
        self.replace_lines(n, lines, "", TextStyle())

    def add_text(self, n: int, rect, text: str, style: TextStyle, angle: float = 0):
        """Text box; wraps inside rect.width. Returns the rectangle really used."""
        with self.edit("add text"):
            page = self._page(n)
            rect = pymupdf.Rect(rect)
            lay = layout(text, style, rect.width)
            o = pen(page, style) if not angle else Overlay(page)
            if angle:
                self._turned(o, lay, rect.x0 + rect.width / 2, rect.y0 + lay.height / 2, angle)
            else:
                o.block(lay, rect.x0, rect.y0)
            o.commit()
            return pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + lay.height)

    @staticmethod
    def _turned(o: Overlay, lay, cx, cy, angle):
        m = pymupdf.Matrix(angle)
        for i, ln in enumerate(lay.lines):
            dx = -lay.width / 2 + Overlay.offset(lay, ln)
            dy = lay.height / 2 - lay.ascent - i * lay.pitch
            e = cx + dx * m.a + dy * m.c
            f = o.h - cy + dx * m.b + dy * m.d
            o.line(ln, lay.style, 0, 0, matrix=(m.a, m.b, m.c, m.d, e, f))

    def replace_all(self, needle: str, new: str, pages=None, exact=False) -> int:
        """Find and replace across pages; returns how many were replaced."""
        count = 0
        with self.edit("replace"):
            for n in (range(len(self)) if pages is None else pages):
                hits: dict = {}      # `find` rebuilds the lines on every call, so group by position
                for ln, a, b, _ in pagetext.find(self.pdf[n], needle, exact):
                    if ln.editable:
                        hits.setdefault((round(ln.rect.x0, 1), round(ln.baseline, 1)), (ln, []))[1].append((a, b))
                for ln, spans in hits.values():
                    for a, b in sorted(spans, reverse=True):      # from the end, so that the others stay where they were
                        a0, b0 = pagetext.word_at(ln, a)[0], pagetext.word_at(ln, b - 1)[1]
                        self.replace_words(n, ln, a0, b0, ln.text[a0:a] + new + ln.text[b:b0])
                        count += 1
                        if len(spans) > 1:
                            ln = min((x for x in self.lines(n) if pagetext.same_row(x, ln)), default=ln,
                                     key=lambda x: abs(x.rect.x1 - ln.rect.x1) if ln.rtl else abs(x.rect.x0 - ln.rect.x0))
        return count

    # ------------------------------------------------------------ images

    def images(self, n: int) -> list:
        """The pictures on a page. ground: the page itself, or a part of it: a scan in one or several layers, a picture as large as the page."""
        page = self.pdf[n]
        out = [i for i in rub.placed(page) if i["xref"] and not i["own"] and i["rect"].width > 3 and i["rect"].height > 3]
        layers = rub.scan_layers(page, out) if len(out) > 1 else ()
        out = [{**i, "layer": self._whole_scan(page, i, layers)} for i in out]
        return [{**i, "ground": i["layer"] or abs(i["rect"] & page.rect) > 0.75 * abs(page.rect)} for i in out]

    def image_bytes(self, xref: int):
        """-> (bytes, extension), transparency included"""
        info = self.pdf.extract_image(xref)
        if info and not info.get("smask") and info["ext"] in ("png", "jpeg", "jpg") and info.get("colorspace") in (1, 3):
            return info["image"], info["ext"].replace("jpeg", "jpg")
        px = pymupdf.Pixmap(self.pdf, xref)
        if px.colorspace is None:       # a stencil mask
            px = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(px, 0) if px.alpha else px)
        elif px.colorspace.n > 3:
            px = pymupdf.Pixmap(pymupdf.csRGB, px)
        if info and info.get("smask"):
            from .scan import to_png
            mask = pymupdf.Pixmap(self.pdf, info["smask"])
            if px.alpha:
                px = pymupdf.Pixmap(px, 0)
            if (mask.width, mask.height) != (px.width, px.height):
                mask = pymupdf.Pixmap(mask, px.width, px.height, None)
            px, h, w = pymupdf.Pixmap(pymupdf.csRGB, px), px.height, px.width
            a, m = (np.frombuffer(p.samples, np.uint8).reshape(h, p.stride)[:, :w * p.n].reshape(h, w, p.n) for p in (px, mask))
            return to_png(np.dstack([a, m[..., 0]])), "png"
        return px.tobytes("png"), "png"

    @staticmethod
    def _whole_scan(page, image: dict, layers: set) -> bool:
        """Does this picture stand for a whole scan in layers? A small one of them, like a stamp, is a thing of its own."""
        r = image["rect"] & page.rect
        return image["xref"] in layers and (r.width > 0.4 * page.rect.width or abs(r) > 0.1 * abs(page.rect))

    @staticmethod
    def _goes_with(page, image: dict) -> list:
        """What goes with a picture: the other layers of a scan, and what was wiped or changed in it."""
        all_of, r = rub.placed(page), image["rect"] + (-0.5, -0.5, 0.5, 0.5)
        layers = rub.scan_layers(page, all_of)
        if Document._whole_scan(page, image, layers):
            return [i for i in all_of if i["number"] != image["number"] and (i["xref"] in layers or i["own"] and i["rect"] in r)]
        return [i for i in rub.on_top(page, image) if i["rect"] in r]

    @staticmethod
    def _settle(page, what: list):
        if not rub.put(page, what):
            raise ValueError("this picture is drawn in a way that cannot be changed")

    def move_image(self, n: int, image: dict, rect):
        """Move or resize a picture. It stays under what was over it: the letters of a page are often drawn over its paper."""
        with self.edit("image"):
            page, a, b = self._page(n), image["rect"], pymupdf.Rect(rect)
            if not (self._whole_scan(page, image, rub.scan_layers(page)) or rub.stencil(self.pdf, image["xref"]) or rub.under_something(page, image)):
                data = self.seen_image(n, image)        # nothing lies over it, and so it stays wherever it goes
                self._settle(page, [(i, []) for i in [image, *self._goes_with(page, image)]])
                rub.show(page, b, data)
                return
            kx, ky = b.width / a.width, b.height / a.height
            self._settle(page, [(i, [(b.x0 + (r.x0 - a.x0) * kx, b.y0 + (r.y0 - a.y0) * ky, b.x0 + (r.x1 - a.x0) * kx, b.y0 + (r.y1 - a.y0) * ky)])
                             for i in [image, *self._goes_with(page, image)] for r in [i["rect"]]])

    def swap_image(self, n: int, image: dict, data: bytes, rect=None, **how):
        """Put other pixels in the place of an image."""
        with self.edit("image"):
            page = self._page(n)
            gone = self._goes_with(page, image)
            xref = rub.show(page, pymupdf.Rect(rect or image["rect"]), data, **how)
            new = rub.placed(page)[-1]
            self._settle(page, [(image, [(tuple(new["rect"]), xref)]), *((i, []) for i in gone), (new, [])])

    def seen_image(self, n: int, image: dict) -> bytes:
        """The picture upright, as it appears on the page: with what was wiped or changed in it."""
        def upright(i):
            data = self.image_bytes(i["xref"])[0]
            a, b, c, d, _, _ = i["transform"]
            return data if abs(b) < 1e-3 and abs(c) < 1e-3 and a > 0 and d > 0 else _oriented(data, a, b, c, d)
        page = self.pdf[n]
        layers = rub.scan_layers(page)
        whole = self._whole_scan(page, image, layers)
        if whole or rub.stencil(self.pdf, image["xref"]):
            px = rub.seen_alone(page, image, layers if whole else ())
            return px.tobytes("jpeg", jpg_quality=95) if whole and px.width * px.height > 3_000_000 else px.tobytes("png")
        data, patches = upright(image), rub.on_top(page, image)
        if not patches:
            return data
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter
        from .scan import image_bytes
        img = QImage.fromData(data).convertToFormat(QImage.Format.Format_RGB32)
        r = image["rect"]
        kx, ky = img.width() / r.width, img.height() / r.height
        p = QPainter(img)
        for i in patches:
            q, patch = i["rect"], QImage.fromData(upright(i))
            at = [(q.x0 - r.x0) * kx, (q.y0 - r.y0) * ky, (q.x1 - r.x0) * kx, (q.y1 - r.y0) * ky]
            if abs(at[2] - at[0] - patch.width()) < 0.3 and abs(at[3] - at[1] - patch.height()) < 0.3:      # pixel on pixel
                p.drawImage(round(at[0]), round(at[1]), patch)
                continue
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF(at[0], at[1], at[2] - at[0], at[3] - at[1]), patch)
        p.end()
        return image_bytes(img, "JPEG", 95) if data[:3] == b"\xff\xd8\xff" and img.width() * img.height() > 3_000_000 else image_bytes(img)

    def rotate_image(self, n: int, image: dict, by: int = 90):
        from .scan import image_bytes
        from PySide6.QtGui import QImage, QTransform
        img = QImage.fromData(self.seen_image(n, image)).transformed(QTransform().rotate(by))
        r = image["rect"]
        if by % 180:
            m = (r.tl + r.br) / 2
            r = pymupdf.Rect(m.x - r.height / 2, m.y - r.width / 2, m.x + r.height / 2, m.y + r.width / 2)
        self.swap_image(n, image, image_bytes(img), r)

    def crop_image(self, n: int, image: dict, rect):
        from .scan import image_bytes
        from PySide6.QtGui import QImage
        img, r, keep = QImage.fromData(self.seen_image(n, image)), image["rect"], pymupdf.Rect(rect) & image["rect"]
        if keep.is_empty or keep.width < 2 or keep.height < 2:
            return
        kx, ky = img.width() / r.width, img.height() / r.height
        cut = img.copy(round((keep.x0 - r.x0) * kx), round((keep.y0 - r.y0) * ky),
                       max(1, round(keep.width * kx)), max(1, round(keep.height * ky)))
        self.swap_image(n, image, image_bytes(cut), keep)

    def cut_background(self, n: int, image: dict):
        from .scan import cut_background, to_array
        data = self.seen_image(n, image)
        before = to_array(data)
        out = cut_background(data)
        after = to_array(out)
        # the result is trimmed to the drawing, so keep its scale on the page
        r = image["rect"]
        k = min(1.0, 1800 / max(before.shape[:2]))
        w, h = r.width * after.shape[1] / (before.shape[1] * k), r.height * after.shape[0] / (before.shape[0] * k)
        m = (r.tl + r.br) / 2
        self.swap_image(n, image, out, pymupdf.Rect(m.x - w / 2, m.y - h / 2, m.x + w / 2, m.y + h / 2))

    def take_apart(self, n: int, tick=None) -> int:
        """Part the words of a scan that was read from its paper: each can then be taken away or moved by itself."""
        from . import apart
        if rub.is_apart(self.pdf[n]) and all(apart.words_in(self.pdf[n], ln) for ln in self.lines(n) if ln.hidden and ln.text.strip()):
            return 0        # nothing new, like a row that was added to a table
        with self.edit("apart"):
            return apart.take_apart(self, self._page(n), tick)

    def bare_paper(self, n: int, tick=None):
        """Take all recognised words off a scan. What is left is its paper, with its lines and pictures."""
        with self.edit("bare paper"):
            self.take_apart(n, tick)
            page = self._page(n)
            self._settle(page, [(i, []) for i in rub.placed(page) if i["word"]])
            self._erase_text(page, [ln for ln in self.lines(n) if ln.hidden])

    def clean_scan(self, pages: list, gray=False, tick=None):
        """Replace scanned pages by straightened, shadow-free pictures of themselves."""
        from .scan import clean_page
        with self.edit("clean scan"):
            for i, n in enumerate(pages):
                page = self._page(n)
                data = clean_page(page.get_pixmap(dpi=220, alpha=False).tobytes("png"), gray)
                r = page.rect
                q = self.pdf.new_page(pno=n, width=r.width, height=r.height)
                q.insert_image(q.rect, stream=data)
                self.pdf.delete_page(n + 1)
                if tick:
                    tick(i + 1)

    def delete_image(self, n: int, image: dict):
        with self.edit("image"):
            page = self._page(n)
            self._settle(page, [(i, []) for i in [image, *self._goes_with(page, image)]])

    def replace_image(self, n: int, image: dict, path: str):
        self.swap_image(n, image, _image_stream(path), keep_proportion=True)

    def add_image(self, n: int, rect, source):
        """source: a path or encoded image bytes"""
        with self.edit("image"):
            rub.show(self._page(n), pymupdf.Rect(rect), _image_stream(source))

    # ------------------------------------------------------------ annotations

    def add_markup(self, n: int, kind: str, rects: list, color, note: str = ""):
        with self.edit(kind):
            page = self._page(n)
            quads = [pymupdf.Rect(r).quad for r in rects]
            a = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                 "strikeout": page.add_strikeout_annot, "squiggly": page.add_squiggly_annot}[kind](quads)
            a.set_colors(stroke=color)
            if note:
                a.set_info(content=note)
            a.update()

    def add_shape(self, n: int, kind: str, points: list, color, width=1.5, fill=None, opacity=1.0, dash=False):
        with self.edit(kind):
            page = self._page(n)
            if kind in ("rect", "ellipse"):
                r = pymupdf.Rect(points[0], points[-1]).normalize()
                a = page.add_rect_annot(r) if kind == "rect" else page.add_circle_annot(r)
            elif kind in ("line", "arrow"):
                a = page.add_line_annot(points[0], points[-1])
                if kind == "arrow":
                    a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
            elif kind == "polygon":
                a = page.add_polygon_annot(points)
            elif kind == "ink":
                a = page.add_ink_annot([[tuple(p) for p in points]])
            else:
                raise ValueError(kind)
            a.set_border(width=width, dashes=[4, 3] if dash else None)
            if kind in ("line", "ink"):
                a.set_colors(stroke=color)
            else:
                a.set_colors(stroke=color, fill=fill if fill else (color if kind == "arrow" else None))
            a.update(opacity=opacity)

    def add_note(self, n: int, point, text: str, color=(1, 0.8, 0.1)):
        with self.edit("note"):
            a = self._page(n).add_text_annot(point, text, icon="Note")
            a.set_colors(stroke=color)
            a.update()

    def annots(self, n: int) -> list:
        page = self.pdf[n]
        out = []
        for a in page.annots() or ():
            if a.type[0] in (pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_LINK):
                continue
            out.append({"xref": a.xref, "type": a.type[1], "rect": pymupdf.Rect(a.rect), "note": a.info.get("content", ""),
                        "colors": a.colors, "width": a.border.get("width", 1), "page": n})
        return out

    @contextlib.contextmanager
    def _annot(self, n, xref, label):
        with self.edit(label):
            page = self._page(n)
            a = page.load_annot(xref)
            yield page, a

    def delete_annot(self, n: int, xref: int):
        with self._annot(n, xref, "delete") as (page, a):
            page.delete_annot(a)

    def move_annot(self, n: int, xref: int, rect):
        with self._annot(n, xref, "move") as (page, a):
            old, new = pymupdf.Rect(a.rect), pymupdf.Rect(rect)
            if a.type[0] in (pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE,
                             pymupdf.PDF_ANNOT_FREE_TEXT, pymupdf.PDF_ANNOT_STAMP, pymupdf.PDF_ANNOT_FILE_ATTACHMENT):
                a.set_rect(new)
                a.update()
                return
            # shapes defined by points: rebuild them scaled into the new box
            v = a.vertices
            if not v:
                return
            sx, sy = new.width / max(old.width, 0.1), new.height / max(old.height, 0.1)

            def mv(p):
                return pymupdf.Point(new.x0 + (p[0] - old.x0) * sx, new.y0 + (p[1] - old.y0) * sy)
            kind, info, colors, border, op = a.type[0], a.info, a.colors, a.border, a.opacity
            ends = a.line_ends
            page.delete_annot(a)
            if kind == pymupdf.PDF_ANNOT_LINE:
                b = page.add_line_annot(mv(v[0]), mv(v[1]))
                if ends:
                    b.set_line_ends(*ends)
            elif kind == pymupdf.PDF_ANNOT_INK:
                b = page.add_ink_annot([[tuple(mv(p)) for p in s] for s in v])
            elif kind == pymupdf.PDF_ANNOT_POLYGON:
                b = page.add_polygon_annot([mv(p) for p in v])
            elif kind == pymupdf.PDF_ANNOT_POLY_LINE:
                b = page.add_polyline_annot([mv(p) for p in v])
            else:   # highlight and its relatives
                add = {pymupdf.PDF_ANNOT_HIGHLIGHT: page.add_highlight_annot,
                       pymupdf.PDF_ANNOT_UNDERLINE: page.add_underline_annot,
                       pymupdf.PDF_ANNOT_STRIKE_OUT: page.add_strikeout_annot,
                       pymupdf.PDF_ANNOT_SQUIGGLY: page.add_squiggly_annot}[kind]
                b = add([pymupdf.Quad(*[mv(p) for p in v[i:i + 4]]) for i in range(0, len(v), 4)])
            b.set_info(content=info.get("content", ""), title=info.get("title", ""))
            if border and border.get("width", -1) >= 0 and kind in (
                    pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_INK, pymupdf.PDF_ANNOT_POLYGON, pymupdf.PDF_ANNOT_POLY_LINE):
                b.set_border(width=border["width"], dashes=border.get("dashes") or None)
            fill = colors.get("fill") or None
            b.set_colors(stroke=colors.get("stroke") or None, fill=fill if kind in (
                pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_POLYGON, pymupdf.PDF_ANNOT_POLY_LINE) else None)
            b.update(opacity=op if 0 <= op < 1 else None)

    def style_annot(self, n: int, xref: int, color=None, width=None, note=None):
        with self._annot(n, xref, "annotation") as (_, a):
            if note is not None:
                a.set_info(content=note)
            if width is not None:
                a.set_border(width=width)
            if color is not None:
                a.set_colors(stroke=color)
            a.update()

    def flatten(self, annots=True, widgets=True):
        with self.edit("flatten"):
            self.pdf.bake(annots=annots, widgets=widgets)

    def clear_annots(self):
        with self.edit("delete"):
            for page in self.pdf:
                for x in [a.xref for a in page.annots() or ()]:
                    page.delete_annot(page.load_annot(x))

    # ------------------------------------------------------------ covering and redaction

    def rub(self, n: int, stroke, words=False) -> "rub.Rubbed":
        """Rub out the pixels a stroke of the eraser covers, and nothing else. words: only of words that are apart from their paper."""
        with self.edit("erase"):
            page = self._page(n)
            if words:
                got = rub.rub_words(page, stroke)
                got.look = lambda window: rub.seen(page, got.grid, window)
                self._forget_words(page, got)
                got.look = lambda window: rub.seen(self.pdf[n], got.grid, window)
                return got
            marks.sink(page, stroke)
            # words that are apart first: under them the paper is whole, and only what is left then has to be covered
            first = rub.rub_words(page, stroke) if rub.is_apart(page) else None
            got = rub.rub(page, stroke, only_ink=bool(first))
            got.first = first
            marks.clear(page, stroke, got.empty)
            for x in filter(None, (first, got)):
                x.look = lambda window: rub.seen(page, got.grid, window)
            self._forget_words(page, got)
        for x in filter(None, (first, got)):
            x.look = lambda window: rub.seen(self.pdf[n], got.grid, window)
        return got

    def _forget_words(self, page, got):
        """Words that are not to be seen any more cannot be found or copied either."""
        i0, j0, i1, j1 = got.window
        area, parts = got.grid.rect(i0, j0, i1, j1), []
        for ln in pagetext.extract_lines(page):
            if (ln.rect & area).is_empty:
                continue
            if ln.hidden:       # recognised: where a letter stands is not known exactly, where a word does is
                parts += [pagetext.cut(ln, a, b) for a, b in pagetext.words(ln) if got.took(pagetext.area(ln, a, b), 0.08)]
                continue
            lost = [not c.isspace() and got.took(r, 0.004) for c, r in zip(ln.text, ln.spots)]
            a = None
            for i, gone in enumerate([*lost, False]):
                if gone and a is None:
                    a = i
                elif not gone and a is not None and not (i < len(lost) and ln.text[i].isspace() and any(lost[i:])):
                    parts.append(pagetext.cut(ln, a, i))
                    a = None
        if parts:
            self._erase_text(page, parts)

    def whiteout(self, n: int, rect, color=None):
        """Cover an area with the paper around it."""
        with self.edit("whiteout"):
            page, r = self._page(n), pymupdf.Rect(rect)
            if color is None:
                g = rub.grid_at([i for i in rub.placed(page) if abs(i["rect"]) > abs(r)], (r.tl + r.br) / 2)
                if g.sx == rub.FINE:        # nothing here has pixels: no need for more than the colour
                    g = rub.Grid(0.0, 0.0, 0.5, 0.5)
                stroke = rub.Stroke.over(g, r)
                marks.sink(page, stroke, every=True)
                got = rub.rub(page, stroke)
                marks.clear(page, stroke, True)
                self._forget_words(page, got)
                return
            sh = page.new_shape()
            sh.draw_rect(r)
            sh.finish(fill=color, color=None, width=0)
            sh.commit()

    def redact(self, n: int, rects: list, fill=(0, 0, 0)):
        """Really remove what lies under the rectangles."""
        with self.edit("redact"):
            page = self._page(n)
            for r in rects:         # marks lie above the page, and so above what hides it
                stroke = rub.Stroke.over(rub.Grid(0.0, 0.0, 0.5, 0.5), r)
                marks.sink(page, stroke, every=True)
                marks.clear(page, stroke, True)
            # a coloured ground or a border that only passes through keeps its shape: all of it would go otherwise
            content.apply(page, rub.Hidden(rects))
            for r in rects:
                page.add_redact_annot(pymupdf.Rect(r), fill=fill, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)

    # ------------------------------------------------------------ links

    def links(self, n: int) -> list:
        return [dict(x, rect=pymupdf.Rect(x["from"])) for x in self.pdf[n].get_links()]

    def add_link(self, n: int, rect, uri: str = "", target: int | None = None):
        with self.edit("link"):
            link = {"from": pymupdf.Rect(rect)}
            if target is not None:
                link.update(kind=pymupdf.LINK_GOTO, page=target, to=pymupdf.Point(0, 0))
            else:
                if not re.match(r"[a-zA-Z][\w+.-]*:", uri):
                    uri = "mailto:" + uri if re.fullmatch(r"[^/\s]+@[^/\s]+", uri) else "https://" + uri
                link.update(kind=pymupdf.LINK_URI, uri=uri)
            self._page(n).insert_link(link)

    def delete_link(self, n: int, xref: int):
        with self.edit("link"):
            page = self._page(n)
            for x in page.get_links():
                if x["xref"] == xref:
                    page.delete_link(x)
                    return

    # ------------------------------------------------------------ forms

    def widgets(self, n: int) -> list:
        out = []
        for w in self.pdf[n].widgets() or ():
            out.append({"xref": w.xref, "rect": pymupdf.Rect(w.rect), "type": w.field_type_string, "name": w.field_name,
                        "value": w.field_value, "choices": w.choice_values or [], "flags": w.field_flags or 0,
                        "page": n})
        return out

    def fill(self, n: int, xref: int, value):
        with self.edit("form"):
            page = self._page(n)
            w = next(w for w in page.widgets() if w.xref == xref)
            w.field_value = value
            w.update()
            if isinstance(value, str) and re.search(r"[^\x00-\xff]", value):
                self._appearance(n, xref, value)

    def _appearance(self, n: int, xref: int, value: str):
        """Draw a field's text ourselves: standard form fonts have no Arabic."""
        page = self.pdf[n]
        w = next(w for w in page.widgets() if w.xref == xref)
        r = pymupdf.Rect(w.rect)
        multi = bool((w.field_flags or 0) & pymupdf.PDF_TX_FIELD_IS_MULTILINE)
        size = w.text_fontsize or min(12.0, max(6.0, r.height * 0.55))
        style = TextStyle("Noto Sans Arabic", size, tuple(w.text_color or (0, 0, 0)) if len(w.text_color or ()) == 3 else (0, 0, 0))
        cell = pymupdf.open()
        q = cell.new_page(width=r.width, height=r.height)
        lay = layout(value, style, r.width - 6 if multi else None)
        if not multi and lay.width > r.width - 6:
            style = replace(style, size=size * (r.width - 6) / lay.width)
            lay = layout(value, style)
        lay.width = r.width - 6
        o = Overlay(q)
        o.block(lay, 3, 2 if multi else (r.height - lay.height) / 2)
        if w.fill_color:
            q.draw_rect(q.rect, fill=w.fill_color, color=None, width=0)
        if w.border_color and w.border_width:
            q.draw_rect(q.rect + (0.5, 0.5, -0.5, -0.5), color=w.border_color, width=w.border_width)
        o.commit()
        cell = pymupdf.open("pdf", cell.tobytes())
        scratch = self.pdf.new_page(width=r.width, height=r.height)
        form = scratch.show_pdf_page(scratch.rect, cell, 0)
        self.pdf.delete_page(len(self.pdf) - 1)
        self.pdf.xref_set_key(xref, "AP", f"<</N {form} 0 R>>")

    def add_field(self, n: int, rect, kind: str, name: str, choices=(), value="", size=11.0, multiline=False):
        with self.edit("field"):
            page = self._page(n)
            taken = {w.field_name for p in self.pdf for w in p.widgets() or ()}
            base, i = name or kind, 2
            while name in taken or not name:
                name, i = f"{base}{i}", i + 1
            w = pymupdf.Widget()
            w.rect = pymupdf.Rect(rect)
            w.field_name = name
            w.border_color, w.border_width, w.fill_color = (0.45, 0.45, 0.5), 1, (0.95, 0.97, 1)
            w.text_fontsize = size
            w.field_type = {"text": pymupdf.PDF_WIDGET_TYPE_TEXT, "checkbox": pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
                            "combo": pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "list": pymupdf.PDF_WIDGET_TYPE_LISTBOX}[kind]
            if kind == "checkbox":
                w.field_value = bool(value)
            elif kind in ("combo", "list"):
                w.choice_values = list(choices) or ["-"]
                w.field_value = value or w.choice_values[0]
            else:
                w.field_value = value
                if multiline:
                    w.field_flags = pymupdf.PDF_TX_FIELD_IS_MULTILINE
            page.add_widget(w)

    def delete_widget(self, n: int, xref: int):
        with self.edit("field"):
            page = self._page(n)
            for w in page.widgets():
                if w.xref == xref:
                    page.delete_widget(w)
                    return

    # ------------------------------------------------------------ pages

    def insert_blank(self, at: int, width=None, height=None):
        with self.edit("insert page"):
            if width is None:
                width, height = self.size(max(0, min(at, len(self)) - 1)) if len(self) else (595.32, 841.92)
            self.pdf.new_page(pno=at if at < len(self) else -1, width=width, height=height)

    def delete_pages(self, pages: list):
        if len(set(pages)) >= len(self):
            raise ValueError("a document needs at least one page")
        with self.edit("delete pages"):
            self.pdf.delete_pages(sorted(set(pages)))

    def duplicate(self, pages: list):
        with self.edit("duplicate"):
            for n in sorted(set(pages), reverse=True):
                self.pdf.fullcopy_page(n, n + 1 if n + 1 < len(self) else -1)

    def reorder(self, order: list):
        if sorted(order) != list(range(len(self))):
            raise ValueError("order")
        with self.edit("reorder"):
            self.pdf.select(order)

    def rotate(self, pages: list, by: int):
        with self.edit("rotate"):
            for n in pages:
                p = self.pdf[n]
                p.set_rotation((p.rotation + by) % 360)

    def insert_file(self, path: str, at: int, password: str = "", pages: str = ""):
        src = Document.open(path, password)
        try:
            order = parse_pages(pages, len(src))
            if order != list(range(len(src))):
                src.pdf.select(order)
            with self.edit("insert file"):
                self.pdf.insert_pdf(src.pdf, start_at=at if at < len(self) else -1)
        finally:
            src.close()

    def extract(self, pages: list, path: str):
        out = pymupdf.open("pdf", self.pdf.tobytes())
        out.select(pages)
        out.save(path, garbage=4, deflate=True)
        out.close()

    def split(self, groups: list, folder: str, stem: str) -> list:
        made = []
        for i, g in enumerate(groups, 1):
            f = Path(folder) / f"{stem}_{i:03d}.pdf"
            k = 1
            while f.exists():
                f = Path(folder) / f"{stem}_{i:03d}({k}).pdf"
                k += 1
            self.extract(g, str(f))
            made.append(str(f))
        return made

    def crop(self, pages: list, rect):
        with self.edit("crop"):
            for n in pages:
                p = self._page(n)
                r = pymupdf.Rect(rect) & p.rect
                if r.width < 10 or r.height < 10:
                    raise ValueError("crop")
                o = p.cropbox_position
                box = pymupdf.Rect(r.x0 + o.x, r.y0 + o.y, r.x1 + o.x, r.y1 + o.y)
                p.set_cropbox(box & p.mediabox if p.mediabox.tl == pymupdf.Point(0, 0) else box)

    def resize(self, pages: list, width: float, height: float):
        """Fit pages onto a new paper size, content centred."""
        with self.edit("resize"):
            self.pdf.bake()
            src = pymupdf.open("pdf", self.pdf.tobytes())
            for n in pages:
                w, h = self.size(n)
                a, b = (height, width) if (w > h) != (width > height) else (width, height)
                q = self.pdf.new_page(pno=n, width=a, height=b)
                q.show_pdf_page(q.rect, src, n)
                self.pdf.delete_page(n + 1)

    def n_up(self, per: int, path: str):
        """Several pages per sheet, right to left when the text is Arabic."""
        cols, rows = {2: (2, 1), 4: (2, 2), 6: (3, 2), 9: (3, 3)}[per]
        w, h = (841.92, 595.32) if cols > rows else (595.32, 841.92)
        src = pymupdf.open("pdf", self.pdf.tobytes())
        rtl = any(ln.rtl for ln in self.lines(0)[:20])
        out = pymupdf.open()
        for i in range(0, len(src), per):
            q = out.new_page(width=w, height=h)
            for k in range(min(per, len(src) - i)):
                c, r = k % cols, k // cols
                c = cols - 1 - c if rtl else c
                cell = pymupdf.Rect(c * w / cols, r * h / rows, (c + 1) * w / cols, (r + 1) * h / rows)
                if src[i + k].get_contents():
                    q.show_pdf_page(cell + (8, 8, -8, -8), src, i + k)
        out.save(path, garbage=4, deflate=True)

    def _append_images(self, paths: list, page_size=None, margin=0):
        for f in paths:
            data = _image_stream(f)
            im = pymupdf.open(stream=data)
            for frame in im:
                w, h = frame.rect.width, frame.rect.height
                k = min(1.0, 841.92 / max(w, h))      # photos have far more pixels than points
                w, h = w * k, h * k
                if page_size:
                    a, b = page_size if (w <= h) == (page_size[0] <= page_size[1]) else page_size[::-1]
                else:
                    a, b = w + 2 * margin, h + 2 * margin
                q = self.pdf.new_page(width=a, height=b)
                q.insert_image(q.rect + (margin, margin, -margin, -margin), stream=data)

    def append_images(self, paths: list, page_size=None, margin=0):
        with self.edit("images"):
            self._append_images(paths, page_size, margin)

    # ------------------------------------------------------------ whole-document decoration

    def watermark(self, pages: list, text: str = "", image=None, style: TextStyle | None = None, angle=45.0,
                  opacity=0.2, scale=0.6, behind=False):
        with self.edit("watermark"):
            for n in pages:
                page = self._page(n)
                w, h = page.rect.width, page.rect.height
                if image:
                    a = _faded(image, opacity)
                    k = min(w * scale / a.shape[1], h * scale / a.shape[0])
                    iw, ih = a.shape[1] * k, a.shape[0] * k
                    rub.show(page, pymupdf.Rect((w - iw) / 2, (h - ih) / 2, (w + iw) / 2, (h + ih) / 2), a, overlay=not behind)
                else:
                    st = replace(style or TextStyle(size=60, color=(.6, .6, .6)), opacity=opacity, align="center")
                    lay = layout(text, st)
                    o = Overlay(page)
                    self._turned(o, lay, w / 2, h / 2, angle)
                    o.commit(overlay=not behind)

    def header_footer(self, pages: list, texts: dict, style: TextStyle, margin=24.0, start=1):
        """texts: {'top-left'|'top-center'|...|'bottom-right': text}; {n} page, {total} count, {date}."""
        import datetime
        today = datetime.date.today().strftime("%Y/%m/%d")
        with self.edit("header"):
            total = len(pages) + start - 1
            for i, n in enumerate(pages):
                page = self._page(n)
                w, h = page.rect.width, page.rect.height
                o = Overlay(page)
                for where, t in texts.items():
                    if not t:
                        continue
                    t = t.replace("{n}", str(i + start)).replace("{total}", str(total)).replace("{date}", today)
                    v, side = where.split("-")
                    lay = layout(t, replace(style, align=side))
                    x = {"left": margin, "center": (w - lay.width) / 2, "right": w - margin - lay.width}[side]
                    o.block(lay, x, margin - 8 if v == "top" else h - margin - lay.height + 8)
                o.commit()

    def page_background(self, pages: list, color):
        with self.edit("background"):
            for n in pages:
                p = self._page(n)
                p.draw_rect(p.rect, color=None, fill=color, overlay=False, width=0)

    # ------------------------------------------------------------ outline, metadata, attachments

    def toc(self) -> list:
        return self.pdf.get_toc(simple=True)

    def set_toc(self, toc: list):
        with self.edit("bookmarks"):
            level = 0
            clean = []
            for lv, title, page in toc:
                level = max(1, min(lv, level + 1))
                clean.append([level, title, max(1, min(page, len(self)))])
            self.pdf.set_toc(clean)

    def set_metadata(self, **meta):
        with self.edit("metadata"):
            self.pdf.set_metadata({**{k: v for k, v in self.pdf.metadata.items() if k not in ("format", "encryption")}, **meta})

    def attachments(self) -> list:
        """[(key, file name)]"""
        out = []
        for k in self.pdf.embfile_names():
            info = self.pdf.embfile_info(k)
            name = info.get("ufilename") or info.get("filename") or k
            with contextlib.suppress(UnicodeError):   # PyMuPDF hands UTF-8 back as Latin-1
                name = name.encode("latin-1").decode("utf-8")
            out.append((k, name))
        return out

    def attachment_data(self, key: str) -> bytes:
        return self.pdf.embfile_get(key)

    def attach(self, path: str):
        with self.edit("attachment"):
            name = Path(path).name
            keys = set(self.pdf.embfile_names())
            i = 1
            while f"file{i}" in keys:       # keys must be plain ASCII to survive
                i += 1
            self.pdf.embfile_add(f"file{i}", Path(path).read_bytes(), filename=name, ufilename=name, desc=name)

    def detach(self, key: str):
        with self.edit("attachment"):
            self.pdf.embfile_del(key)

    def sanitize(self):
        """Remove metadata, scripts, attachments and other hidden data; keeps page text and OCR."""
        with self.edit("sanitize"):
            self.pdf.scrub(hidden_text=False, redactions=False, reset_fields=False, reset_responses=False,
                           remove_links=False, clean_pages=False)

    # ------------------------------------------------------------ security

    def protect(self, user: str, owner: str, allow: set):
        perms = pymupdf.PDF_PERM_ACCESSIBILITY
        for k in allow:
            perms |= PERMISSIONS[k]
        with self.edit("protect"):
            self.security = {"user": user, "owner": owner or user, "permissions": perms}

    def unprotect(self):
        with self.edit("protect"):
            self.security = None

    # ------------------------------------------------------------ size, export

    def compress(self, dpi=150, quality=75, gray=False):
        """-> (bytes before, bytes after)"""
        with pymupdf.open("pdf", self.pdf.tobytes()) as copy:      # cleaning renumbers the objects of an open file
            before = len(copy.tobytes(garbage=3, deflate=True))
        with self.edit("compress"):
            patches = rub.own(self.pdf)
            self.pdf.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality, set_to_gray=gray)
            rub.own(self.pdf, patches)      # written anew they have lost their mark
            with contextlib.suppress(Exception):
                self.pdf.subset_fonts()
            data = self.pdf.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
            self.pdf.close()
            self.pdf = pymupdf.open("pdf", data)
        return before, len(data)

    def export_images(self, pages: list, folder: str, stem: str, dpi=200, fmt="png", tick=None):
        for i, n in enumerate(pages):
            px = self.pdf[n].get_pixmap(dpi=dpi, alpha=False)
            f = Path(folder) / f"{stem}_{n + 1:03d}.{fmt}"
            if fmt == "jpg":
                f.write_bytes(px.tobytes("jpg", jpg_quality=92))
            else:
                px.save(str(f))
            if tick and not tick(i + 1):
                break

    def export_text(self, pages: list, path: str):
        Path(path).write_text("\n\n".join(pagetext.page_text(self.pdf[n]) for n in pages), "utf-8-sig")

    def export_docx(self, pages: list, path: str):
        from .docx_export import export
        export(self, pages, path)

    # ------------------------------------------------------------ OCR

    def has_text(self, n: int) -> bool:
        return any(not ln.hidden for ln in self.lines(n))

    def apply_ocr(self, n: int, result):
        """Put recognised words behind the picture so they can be searched and edited."""
        with self.edit("OCR"):
            page = self._page(n)
            old = [ln for ln in self.lines(n) if ln.hidden and ln.editable]
            if old:
                self._erase_text(page, old)
            kx, ky = page.rect.width / result.width, page.rect.height / result.height
            o = Overlay(page, hidden=True)
            for ln in result.lines:
                hs = sorted(w.h for w in ln.words)
                size = max(3.0, hs[len(hs) // 2] * ky * 0.82)
                base = (ln.box[1] + ln.box[3]) * ky - 0.22 * size
                st = TextStyle("Noto Sans Arabic", size)
                order = sorted(ln.words, key=lambda w: w.x)
                mid = (ln.box[0] + ln.box[2] / 2) * kx, (ln.box[1] + ln.box[3] / 2) * ky
                for i, w in enumerate(order):
                    lay = layout(w.text, st)
                    if not lay.lines or lay.lines[0].width <= 0:
                        continue
                    x0, x1 = w.x * kx, (w.x + w.w) * kx
                    o.line(lay.lines[0], st, x0, base, hscale=max(0.05, (x1 - x0) / lay.lines[0].width),
                           matrix=o.slope(ln.angle, x0, base, *mid))
                    if i + 1 < len(order):      # a real space keeps words apart everywhere
                        sp = layout("a a", st).lines[0]
                        sp.clusters = [c for c in sp.clusters if c.text == " "]
                        gap = max(0.3, order[i + 1].x * kx - x1)
                        adv = sp.clusters[0].advance / sp.clusters[0].face.upem * size
                        o.line(sp, st, x1, base, hscale=gap / adv, matrix=o.slope(ln.angle, x1, base, *mid))
            o.commit()


def _image_stream(source) -> bytes:
    """Any supported picture as bytes that a PDF can hold."""
    data = Path(source).read_bytes() if isinstance(source, (str, os.PathLike)) else bytes(source)
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    try:
        pymupdf.Pixmap(data)
        return data
    except Exception:
        from PySide6.QtCore import QBuffer, QByteArray
        from PySide6.QtGui import QImage
        img = QImage.fromData(QByteArray(data))
        if img.isNull():
            raise ValueError("unsupported image")
        buf = QBuffer()
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())


def _faded(source, opacity: float) -> np.ndarray:
    from .scan import to_array
    data = _image_stream(source)
    try:
        a = to_array(data)
    except ValueError:      # one that only MuPDF can read
        a = to_array(pymupdf.Pixmap(data).tobytes("png"))
    a[..., 3] = a[..., 3] * opacity
    return a


def _oriented(data, a, b, c, d) -> bytes:
    """Bake the rotation / mirroring of a placement matrix into the pixels."""
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QImage, QTransform
    img = QImage.fromData(data)

    def sign(v, w):
        return 0 if abs(v) < abs(w) else (1 if v > 0 else -1)
    t = QTransform(sign(a, b), sign(b, a), sign(c, d), sign(d, c), 0, 0)
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.transformed(t).save(buf, "PNG")
    return bytes(buf.data())
