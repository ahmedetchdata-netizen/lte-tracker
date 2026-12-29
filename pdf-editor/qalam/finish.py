"""How ink sits in a scan or a photo, measured on the old words and given to the new ones.

A word written with a clean font over a photographed page shouts: its edges are too sharp, its
colour too even. Here the softness of the edges, the thickness and the strength of the ink and the
grain of the picture are measured, and new words are printed into the picture the same way. The
text itself goes behind it, unseen, so that it can still be selected, searched and edited.
"""
from __future__ import annotations

from collections import namedtuple
from dataclasses import replace

import numpy as np
import pymupdf

from .scan import blur, to_png
from .textengine import Overlay, TextStyle, layout

DPI, FINE = 250, 3      # pixels of the lifted ink; how much finer letters are drawn before they are softened


class Finish(namedtuple("Finish", "soft weight strength paper")):
    """soft: blur of the edges (sigma, in pixels at 250 dpi); weight: extra thickness on each side
    (pixels); strength: 1 is the full colour; paper: the lifted words, whose `grain` is what is left
    of the paper without its colour, an array (height, width, 3), or None."""

    def plain(self):
        """For another font: the measured thickness belonged to the old one."""
        return self._replace(weight=0.0)


def _thicker(a: np.ndarray, by: float) -> np.ndarray:
    """Letters `by` pixels thicker on every side, or thinner. Works between pixels."""
    if abs(by) < 0.02:
        return a
    s = max(1.0, abs(by) * 1.2)
    b = blur(a, s)
    # where a straight edge blurred this way stands `by` pixels further out
    t = by / s
    at = 0.5 * (1 - np.sign(t) * np.sqrt(1 - np.exp(-2 * t * t / np.pi)))
    return np.clip((b - at) * 2.2 * s + 0.5, 0, 1)


def _coarser(a: np.ndarray) -> np.ndarray:
    h, w = a.shape[0] // FINE * FINE, a.shape[1] // FINE * FINE
    return a[:h, :w].reshape(h // FINE, FINE, w // FINE, FINE).mean(axis=(1, 3))


def _print(fine: np.ndarray, soft: float, weight: float) -> np.ndarray:
    return blur(_coarser(_thicker(fine, weight * FINE)), soft)


def _marks(d: np.ndarray) -> tuple:
    """Amount of ink, how solid it is, how steep its edges are."""
    return (float(d.sum()), float((d * d).sum()),
            float((np.diff(d, axis=0) ** 2).sum() + (np.diff(d, axis=1) ** 2).sum()))


def _drawn(page, clip) -> np.ndarray:
    px = page.get_pixmap(dpi=DPI * FINE, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
    return 1 - np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width].astype(np.float32) / 255


def fit(lifted, text: str, style: TextStyle, rtl: bool) -> Finish:
    """Compare lifted words with the same words drawn clean."""
    lay = layout(text, style, None, rtl)
    wide = lay.lines[0].width + 2 * style.size
    doc = pymupdf.open()
    page = doc.new_page(width=max(wide, 20), height=3 * style.size)
    o = Overlay(page)
    o.line(lay.lines[0], replace(style, color=(0, 0, 0), exact=None), style.size, 1.9 * style.size)
    o.commit()
    fine = _drawn(page, page.rect)
    doc.close()
    # grain has steep edges of its own: what empty paper shows is taken off
    d, zone, bare = lifted.depth, lifted.zone, lifted.clean
    spots = max(1, int(bare.sum()))
    noise = float((np.where(bare, d, 0) ** 2).sum()) / spots
    both = bare[1:] & bare[:-1], bare[:, 1:] & bare[:, :-1]
    rough = sum(float((np.diff(d, axis=ax) ** 2)[both[ax]].sum()) / max(1, int(both[ax].sum())) for ax in (0, 1))
    ink = np.where(zone, d, 0)
    mass, solid = float(ink.sum()), float((ink * ink).sum()) - noise * int(zone.sum())
    inner = zone[1:] & zone[:-1], zone[:, 1:] & zone[:, :-1]
    steep = sum(float((np.diff(d, axis=ax) ** 2)[inner[ax]].sum()) for ax in (0, 1)) - rough * int(zone.sum())
    if mass <= 0 or solid <= 0 or steep <= 0:
        return Finish(0.6, 0.0, 1.0, lifted)
    best = None
    thin = max(0.3, 0.05 * style.size * DPI / 72)       # half a stroke, about
    for weight in np.linspace(-0.45, 0.6, 8) * min(1.6, thin):
        shape = _coarser(_thicker(fine, weight * FINE))
        for soft in (0, 0.4, 0.6, 0.8, 1.0, 1.25, 1.5, 1.8, 2.2, 2.7, 3.3, 4.0):
            m1, m2, m3 = _marks(blur(shape, soft))
            if min(m1, m2, m3) <= 0:
                continue
            e1, e2, e3 = np.log(mass / m1), np.log(solid / m2) / 2, np.log(steep / m3) / 2
            g = float(np.clip((e1 + e2 + e3) / 3.1, -0.7, 0.12))
            off = (e1 - g) ** 2 + (e2 - g) ** 2 + (e3 - g) ** 2 + 0.05 * g * g + 0.03 * (weight / thin) ** 2
            if best is None or off < best[0]:
                best = off, soft, float(weight), float(np.exp(g))
    return Finish(best[1], best[2], best[3], lifted)


def _tiled(grain: np.ndarray, h: int, w: int) -> np.ndarray:
    """The grain laid out over a larger piece, mirrored at its edges so that no seam shows."""
    def along(n, size):
        i = np.arange(size) % (2 * n)
        return np.where(i < n, i, 2 * n - 1 - i)
    return grain[along(grain.shape[0], h)][:, along(grain.shape[1], w)]


class Printed(Overlay):
    """An Overlay whose words become part of the picture underneath."""

    def __init__(self, page, finish: Finish):
        super().__init__(page)
        self.finish, self.calls, self.box = finish, [], None

    def line(self, ln, style, x, y, matrix=None, hscale=1.0):
        if not ln.clusters:
            return
        self.calls.append((ln, style, x, y, matrix, hscale))
        r = pymupdf.Rect(x, y - 1.4 * style.size, x + ln.width * hscale, y + 0.8 * style.size)
        if matrix:
            a, b, c, d, e, f = matrix
            pts = [(u * a + v * c + e, self.h - (u * b + v * d + f)) for u in (0, r.width) for v in (1.4 * style.size, -0.8 * style.size)]
            r = pymupdf.Rect(min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        r += (-0.5 * style.size, 0, 0.5 * style.size, 0)
        self.box = r if self.box is None else self.box | r

    def commit(self, overlay=True):
        if not self.calls:
            return
        page, fin = self.page, self.finish
        k = 72 / DPI
        box = self.box & page.rect
        box = pymupdf.Rect(*(np.floor(v / k) * k for v in box[:2]), *(np.ceil(v / k) * k for v in box[2:]))
        doc = pymupdf.open()
        blank = doc.new_page(width=page.rect.width, height=page.rect.height)
        clean, unseen = Overlay(blank), Overlay(page, hidden=True)
        for ln, style, x, y, matrix, hscale in self.calls:
            clean.line(ln, replace(style, color=(0, 0, 0), opacity=1.0), x, y, matrix, hscale)
            unseen.line(ln, style, x, y, matrix, hscale)
        clean.commit()
        depth = np.clip(_print(_drawn(blank, box), fin.soft, fin.weight) * fin.strength, 0, 1)
        doc.close()
        h, w = depth.shape
        colour = np.broadcast_to(np.array(self.calls[0][1].color, np.float32) * 255, (h, w, 3))
        if fin.paper is not None and fin.paper.grain is not None:
            colour = colour + _tiled(fin.paper.grain, h, w) * 0.7
        page.insert_image(pymupdf.Rect(box.x0, box.y0, box.x0 + w * k, box.y0 + h * k), keep_proportion=False,
                          stream=to_png(np.dstack([np.clip(colour, 0, 255), depth * 255])), overlay=overlay)
        unseen.commit()


def pen(page, style: TextStyle) -> Overlay:
    """What to write with: ink for a page, or print for a picture."""
    fin = style.exact and style.exact.finish
    return Printed(page, fin) if fin else Overlay(page)
