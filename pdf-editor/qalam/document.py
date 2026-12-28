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

import pymupdf

from . import pagetext
from .textengine import Overlay, TextStyle, fonts, is_rtl, layout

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


class Document:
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

    def style_of(self, ln) -> TextStyle:
        family = fonts().match(ln.font, ln.serif, ln.mono, bool(pagetext.R.search(ln.text)))
        if ln.hidden and ln.text.strip():      # recognised text: the size that fills the same width
            family = "Noto Naskh Arabic" if ln.rtl else "Tinos"
            wide = layout(ln.text, TextStyle(family, 10)).width
            size = min(max(10 * ln.level.width / max(wide, 1), ln.size * 0.75), ln.size * 1.7)
            return TextStyle(family, round(size * 2) / 2, (0, 0, 0), align="auto")
        return TextStyle(family, round(ln.size, 2), ln.color, ln.bold, ln.italic, align="auto")

    def _erase_text(self, page, lines: list):
        """Remove exactly these lines, leaving neighbours, pictures and rules alone."""
        for ln in lines:
            if ln.tilt:
                for r in ln.spots:
                    c = (r.tl + r.br) / 2
                    page.add_redact_annot(pymupdf.Rect(c, c) + (-0.3, -0.3, 0.3, 0.3), fill=False, cross_out=False)
                continue
            # A thin band through the middle of the letters: tight lines above and
            # below overlap the full box and would be taken along.
            mid = ln.baseline - 0.28 * ln.size
            r = pymupdf.Rect(ln.rect.x0 + 0.2, mid - 0.06 * ln.size, ln.rect.x1 - 0.2, mid + 0.06 * ln.size)
            page.add_redact_annot(r, fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)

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

    def replace_lines(self, n: int, lines: list, text: str, style: TextStyle, shift=(0, 0), width=None):
        """Rewrite existing text in place. `lines` is one line or one paragraph."""
        with self.edit("text"):
            page = self._page(n)
            box = lines[0].level
            for ln in lines[1:]:
                box |= ln.level
            tilt, ink = self._lift(page, [ln for ln in lines if ln.hidden])
            self._erase_text(page, lines)
            if ink and max(style.color) < 0.1:      # match the ink of the scan
                style = replace(style, color=ink[0][2])
            if text.strip():
                self._place(page, lines, box, text, style, shift, width, lines[0].tilt or tilt)

    def _lift(self, page, lines: list) -> tuple:
        """Cover scanned words with clean paper: (tilt of the page, [(clip, ink png, colour)])."""
        from .scan import lift_ink, luminance, skew_angle, to_array
        if not lines:
            return 0.0, []
        data = page.get_pixmap(dpi=100, alpha=False).tobytes("png")
        tilt = skew_angle(luminance(to_array(data).astype("float32")))
        out, dpi = [], 250
        for ln in lines:
            r, slope = ln.level, ln.tilt or tilt
            rise = abs(math.tan(math.radians(slope))) * r.width / 2
            pad = r.height * 0.8 + rise
            clip = (r + (-r.height, -pad, r.height, pad)) & page.rect
            px = page.get_pixmap(dpi=dpi, clip=clip, alpha=False)
            k = dpi / 72
            core = ((r.x0 - clip.x0) * k, (r.y0 - clip.y0) * k, (r.x1 - clip.x0) * k, (r.y1 - clip.y0) * k)
            got = lift_ink(px.tobytes("png"), core, slope)
            if got:
                cover, ink, colour = got
                page.insert_image(clip, stream=cover, keep_proportion=False)
                out.append((clip, ink, colour))
        return tilt, out

    @staticmethod
    def _place(page, lines, box, text, style, shift, width, tilt=0.0):
        first = lines[0]
        multi = len(lines) > 1
        if multi:
            pitch = (lines[-1].baseline - first.baseline) / (len(lines) - 1)
            style = replace(style, line_height=max(0.8, pitch / first.size))
        rtl = is_rtl(text)
        lay = layout(text, style, (width or box.width + 0.5) if multi or width else None, None if multi else rtl)
        x0, x1 = box.x0 + shift[0], box.x1 + shift[0]
        y = first.baseline + shift[1]
        centred = multi and all(abs((ln.rect.x0 + ln.rect.x1) / 2 - (box.x0 + box.x1) / 2) < 2 for ln in lines) \
            and max(ln.rect.width for ln in lines) - min(ln.rect.width for ln in lines) > 6
        o = Overlay(page)
        for i, ln in enumerate(lay.lines):
            al = style.align
            if al == "auto":
                al = "center" if centred else "right" if first.rtl else "left"
            x = {"left": x0, "right": x1 - ln.width, "center": (x0 + x1 - ln.width) / 2}[al]
            if not multi and not width:   # keep a longer line on the page
                x = max(4, min(x, page.rect.width - ln.width - 4)) if ln.width < page.rect.width - 8 else 4
            yy = y + i * lay.pitch
            o.line(ln, style, x, yy, matrix=o.slope(tilt, x, yy, (box.x0 + box.x1) / 2 + shift[0], (box.y0 + box.y1) / 2 + shift[1]))
        o.commit()

    def move_lines(self, n: int, lines: list, shift):
        """Move text exactly as it looks, original fonts included."""
        with self.edit("move"):
            page = self._page(n)
            if any(ln.hidden for ln in lines):
                self._move_scanned(page, lines, shift)
                return
            keep = {(round(ln.rect.x0, 1), round(ln.baseline, 1)) for ln in lines}
            box = pymupdf.Rect(lines[0].rect)
            for ln in lines:
                box |= ln.rect
            box += (-2, -2, 2, 2)
            src = pymupdf.open("pdf", self.pdf.tobytes())
            src.select([n])
            q = src[0]
            for x in [a.xref for a in q.annots() or ()]:
                q.delete_annot(q.load_annot(x))
            others = [ln for ln in pagetext.extract_lines(q) if (round(ln.rect.x0, 1), round(ln.baseline, 1)) not in keep]
            if others:
                self._erase_text(q, others)
            q.add_redact_annot(q.rect, fill=False, cross_out=False)     # leave nothing but the text
            q.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, text=pymupdf.PDF_REDACT_TEXT_NONE,
                               graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
            self._erase_text(page, lines)
            clip = box & q.rect
            page.show_pdf_page(clip + (shift[0], shift[1], shift[0], shift[1]), src, 0, clip=clip)

    def _move_scanned(self, page, lines, shift):
        """The picture of the words moves, and the text behind it moves along."""
        _, ink = self._lift(page, lines)
        self._erase_text(page, lines)
        for clip, png, _ in ink:
            page.insert_image(clip + (shift[0], shift[1], shift[0], shift[1]), stream=png, keep_proportion=False)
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
            o = Overlay(page)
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
                hits: dict = {}
                for ln, a, b, _ in pagetext.find(self.pdf[n], needle, exact):
                    if ln.editable:
                        hits.setdefault(id(ln), (ln, []))[1].append((a, b))
                # `find` rebuilds the line objects per call, so group by position
                merged: dict = {}
                for ln, spans in hits.values():
                    merged.setdefault((round(ln.rect.x0, 1), round(ln.baseline, 1)), (ln, []))[1].extend(spans)
                for ln, spans in merged.values():
                    t = ln.text
                    for a, b in sorted(spans, reverse=True):
                        t = t[:a] + new + t[b:]
                        count += 1
                    self.replace_lines(n, [ln], t, self.style_of(ln))
        return count

    # ------------------------------------------------------------ images

    def images(self, n: int) -> list:
        out = []
        for im in self.pdf[n].get_image_info(xrefs=True):
            r = pymupdf.Rect(im["bbox"])
            if im["xref"] and r.width > 3 and r.height > 3:
                out.append({"xref": im["xref"], "rect": r, "transform": im["transform"], "number": im["number"]})
        return out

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
            mask = pymupdf.Pixmap(self.pdf, info["smask"])
            if px.alpha:
                px = pymupdf.Pixmap(px, 0)
            if (mask.width, mask.height) != (px.width, px.height):
                mask = pymupdf.Pixmap(mask, px.width, px.height, None)
            px = pymupdf.Pixmap(px, mask)
        return px.tobytes("png"), "png"

    def _erase_image(self, page, image: dict):
        """Drop one placement of an image; others that overlap it stay."""
        r, others = image["rect"], [i["rect"] for i in self.images(page.number) if i["number"] != image["number"]]
        spots = [pymupdf.Point(r.x0 + r.width * (i + 0.5) / 9, r.y0 + r.height * (j + 0.5) / 9)
                 for i in range(9) for j in range(9)]
        spots.sort(key=lambda p: sum(p in o for o in others))
        p = spots[0]
        page.add_redact_annot(pymupdf.Rect(p.x - 0.2, p.y - 0.2, p.x + 0.2, p.y + 0.2), fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)

    def move_image(self, n: int, image: dict, rect):
        with self.edit("image"):
            page = self._page(n)
            data = self.seen_image(image)
            self._erase_image(page, image)
            page.insert_image(pymupdf.Rect(rect), stream=data, keep_proportion=False)

    def swap_image(self, n: int, image: dict, data: bytes, rect=None):
        """Put other pixels in the place of an image."""
        with self.edit("image"):
            page = self._page(n)
            self._erase_image(page, image)
            page.insert_image(pymupdf.Rect(rect or image["rect"]), stream=data, keep_proportion=False)

    def seen_image(self, image: dict) -> bytes:
        """The picture upright, as it appears on the page."""
        data = self.image_bytes(image["xref"])[0]
        a, b, c, d, _, _ = image["transform"]
        if abs(b) < 1e-3 and abs(c) < 1e-3 and a > 0 and d > 0:
            return data
        return _oriented(pymupdf.Pixmap(data), a, b, c, d)

    def rotate_image(self, n: int, image: dict, by: int = 90):
        from .scan import image_bytes
        from PySide6.QtGui import QImage, QTransform
        img = QImage.fromData(self.seen_image(image)).transformed(QTransform().rotate(by))
        r = image["rect"]
        if by % 180:
            m = (r.tl + r.br) / 2
            r = pymupdf.Rect(m.x - r.height / 2, m.y - r.width / 2, m.x + r.height / 2, m.y + r.width / 2)
        self.swap_image(n, image, image_bytes(img), r)

    def crop_image(self, n: int, image: dict, rect):
        from .scan import image_bytes
        from PySide6.QtGui import QImage
        img, r, keep = QImage.fromData(self.seen_image(image)), image["rect"], pymupdf.Rect(rect) & image["rect"]
        if keep.is_empty or keep.width < 2 or keep.height < 2:
            return
        kx, ky = img.width() / r.width, img.height() / r.height
        cut = img.copy(round((keep.x0 - r.x0) * kx), round((keep.y0 - r.y0) * ky),
                       max(1, round(keep.width * kx)), max(1, round(keep.height * ky)))
        self.swap_image(n, image, image_bytes(cut), keep)

    def cut_background(self, n: int, image: dict):
        from .scan import cut_background, to_array
        data = self.seen_image(image)
        before = to_array(data)
        out = cut_background(data)
        after = to_array(out)
        # the result is trimmed to the drawing, so keep its scale on the page
        r = image["rect"]
        k = min(1.0, 1800 / max(before.shape[:2]))
        w, h = r.width * after.shape[1] / (before.shape[1] * k), r.height * after.shape[0] / (before.shape[0] * k)
        m = (r.tl + r.br) / 2
        self.swap_image(n, image, out, pymupdf.Rect(m.x - w / 2, m.y - h / 2, m.x + w / 2, m.y + h / 2))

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
            self._erase_image(self._page(n), image)

    def replace_image(self, n: int, image: dict, path: str):
        with self.edit("image"):
            page = self._page(n)
            self._erase_image(page, image)
            page.insert_image(image["rect"], stream=_image_stream(path), keep_proportion=True)

    def add_image(self, n: int, rect, source):
        """source: a path or encoded image bytes"""
        with self.edit("image"):
            self._page(n).insert_image(pymupdf.Rect(rect), stream=_image_stream(source), keep_proportion=False)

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

    def whiteout(self, n: int, rect, color=None):
        with self.edit("whiteout"):
            page = self._page(n)
            sh = page.new_shape()
            sh.draw_rect(pymupdf.Rect(rect))
            sh.finish(fill=color or self.background(page, rect), color=None, width=0)
            sh.commit()

    def redact(self, n: int, rects: list, fill=(0, 0, 0)):
        """Really remove what lies under the rectangles."""
        with self.edit("redact"):
            page = self._page(n)
            for r in rects:
                page.add_redact_annot(pymupdf.Rect(r), fill=fill, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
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
                    data = _faded(image, opacity)
                    px = pymupdf.Pixmap(data)
                    k = min(w * scale / px.width, h * scale / px.height)
                    iw, ih = px.width * k, px.height * k
                    page.insert_image(pymupdf.Rect((w - iw) / 2, (h - ih) / 2, (w + iw) / 2, (h + ih) / 2),
                                      stream=data, overlay=not behind)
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
        before = len(self.pdf.tobytes(garbage=3, deflate=True))
        with self.edit("compress"):
            self.pdf.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality, set_to_gray=gray)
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
                           matrix=o.slope(result.angle, x0, base, *mid))
                    if i + 1 < len(order):      # a real space keeps words apart everywhere
                        sp = layout("a a", st).lines[0]
                        sp.clusters = [c for c in sp.clusters if c.text == " "]
                        gap = max(0.3, order[i + 1].x * kx - x1)
                        adv = sp.clusters[0].advance / sp.clusters[0].face.upem * size
                        o.line(sp, st, x1, base, hscale=gap / adv, matrix=o.slope(result.angle, x1, base, *mid))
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


def _faded(source, opacity: float) -> bytes:
    px = pymupdf.Pixmap(_image_stream(source))
    if px.colorspace is None or px.colorspace.n != 3:
        px = pymupdf.Pixmap(pymupdf.csRGB, px)
    if not px.alpha:
        px = pymupdf.Pixmap(px, 1)
    a = px.samples_mv[3::4]
    px.set_alpha(bytes(int(v * opacity) for v in a))
    return px.tobytes("png")


def _oriented(px, a, b, c, d) -> bytes:
    """Bake the rotation / mirroring of a placement matrix into the pixels."""
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QImage, QTransform
    img = QImage.fromData(px.tobytes("png"))

    def sign(v, w):
        return 0 if abs(v) < abs(w) else (1 if v > 0 else -1)
    t = QTransform(sign(a, b), sign(b, a), sign(c, d), sign(d, c), 0, 0)
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.transformed(t).save(buf, "PNG")
    return bytes(buf.data())
