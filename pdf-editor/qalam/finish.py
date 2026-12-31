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

from .rub import OWN, is_apart, lay
from .scan import blur
from .textengine import Overlay, TextStyle, layout

DPI, FINE = 250, 3      # pixels of the lifted ink; how much finer letters are drawn before they are softened


class Finish(namedtuple("Finish", "soft weight strength paper glow ragged", defaults=(0.0, 0.0))):
    """soft: blur of the edges (sigma, in pixels at 250 dpi); weight: extra thickness on each side
    (pixels); strength: 1 is the colour of the letters as measured, more is darker ink in strokes too thin to show it; paper: the lifted words, whose `grain` is what is left
    of the paper without its colour, an array (height, width, 3), or None; glow: how much of the ink
    is a wide faint shine around the letters, as lenses and screens make it, or less than nothing: the
    rim that a camera draws when it sharpens; ragged: how much the edges are eaten by printing dots."""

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
    """Three measures of ink: how solid it is, even more so, and how steep its edges are.

    The plain amount is no good: a faint shine around the letters adds up to a lot of it."""
    dd = d * d
    return (float(dd.sum()), float((dd * d).sum()),
            float((np.diff(d, axis=0) ** 2).sum() + (np.diff(d, axis=1) ** 2).sum()))


def _wobble(d: np.ndarray) -> tuple:
    """Along the edges of letters: how much ink changes from pixel to pixel (nothing, on a smooth one),
    how much it does across them, and how many pixels that is."""
    s = blur(d, 1.2)
    ny, nx = np.gradient(s)
    steep = np.hypot(ny, nx)
    edge = (s > 0.25) & (s < 0.75) & (steep > 0.04)
    if edge.sum() < 30:
        return 0.0, 1.0, 0
    dy, dx = np.gradient(d)
    ny, nx = ny / np.maximum(steep, 1e-6), nx / np.maximum(steep, 1e-6)
    return float(((dx * ny - dy * nx)[edge] ** 2).sum()), float(((dy * ny + dx * nx)[edge] ** 2).sum()), int(edge.sum())


def _dots(d: np.ndarray) -> np.ndarray:
    """What eats into the edges of these letters, or grows out of them."""
    n = blur(np.random.default_rng(d.size).normal(size=d.shape).astype(np.float32), 0.9)
    return n / max(1e-6, float(n.std())) * 4 * np.clip(d * (1 - d), 0, 1)


def _raggedness(old: np.ndarray, bare: np.ndarray, new: np.ndarray) -> float:
    """How strongly `_dots` have to work on the clean letters to make their edges as rough as the old ones."""
    along, across, count = _wobble(old)
    grain = sum(float((x[bare] ** 2).mean()) for x in np.gradient(old)) / 2 if bare.any() else 0.0
    along, across = along - grain * count, across - grain * count
    a, c, _ = _wobble(new)
    if count < 30 or across <= 0 or along <= 0:
        return 0.0
    more = along / across - a / c
    if more < 0.05:
        return 0.0
    best = min(np.arange(0.0, 0.41, 0.04), key=lambda r: abs(np.divide(*_wobble(new + r * _dots(new))[:2]) - along / across))
    return float(min(best, 0.26))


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
    # grain has steep edges of its own, and less of it shows in ink than on paper: both words are compared
    # a little out of focus, and what empty paper still shows is taken off
    d, zone, bare = lifted.depth, lifted.zone, lifted.clean
    spots = max(1, int(bare.sum()))
    dim = min(1.5, 15 * float(np.sqrt((np.where(bare, d, 0) ** 2).sum() / spots)))
    paper, ink = blur(np.where(bare, d, 0), dim), blur(np.where(zone, d, 0), dim)
    noise, _, rough = (v / spots * int(zone.sum()) for v in _marks(paper))
    solid, core, steep = _marks(ink)
    mass = float(ink.sum())
    solid, core, steep = solid - noise, core - 3 * noise / max(1, int(zone.sum())) * mass, steep - rough
    if mass <= 0 or solid <= 0 or core <= 0 or steep <= 0:
        return Finish(0.6, 0.0, 1.0, lifted)
    best = None
    most = lifted.reserve
    thin = max(0.3, 0.05 * style.size * DPI / 72)       # half a stroke, about
    for weight in np.linspace(-0.45, 0.6, 8) * min(1.6, thin):
        shape = _coarser(_thicker(fine, weight * FINE))
        for soft in (0, 0.4, 0.6, 0.8, 1.0, 1.25, 1.5, 1.8, 2.2, 2.7, 3.3, 4.0):
            m1, m2, m3 = _marks(blur(shape, float(np.hypot(soft, dim))))
            if min(m1, m2, m3) <= 0:
                continue
            e1, e2, e3 = np.log(solid / m1) / 2, np.log(core / m2) / 3, np.log(steep / m3) / 2
            g = float(np.clip((e1 + e2 + e3) / 3.01, -0.7, most))
            off = (e1 - g) ** 2 + (e2 - g) ** 2 + (e3 - g) ** 2 + 0.01 * g * g + 0.03 * (weight / thin) ** 2
            if best is None or off < best[0]:
                best = off, soft, float(weight), float(np.exp(g)), mass / max(1e-6, float(shape.sum()) * float(np.exp(g))) - 1
    soft, weight, strength, glow = best[1:]
    ragged = _raggedness(np.where(zone, d, 0), bare, _print(fine, soft, weight) * min(1.0, strength))
    return Finish(soft, weight, strength, lifted, float(np.clip(glow, -0.3, 0.4)) if glow > 0.05 or glow < -0.08 else 0.0, ragged)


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
        depth = np.clip(_print(_drawn(blank, box), fin.soft, fin.weight) * min(1.0, fin.strength), 0, 1)
        if fin.ragged:
            depth = np.clip(depth + fin.ragged * _dots(depth), 0, 1)
        if fin.glow:
            depth = 1 - (1 - depth) * (1 - fin.glow * blur(depth, 3 if fin.glow > 0 else 2))
        doc.close()
        h, w = depth.shape
        colour = np.broadcast_to(np.array(self.calls[0][1].color, np.float32) * 255, (h, w, 3))
        if fin.strength > 1 or fin.glow < 0 or fin.paper is not None and fin.paper.grain is not None:
            px = page.get_pixmap(dpi=DPI, clip=box, colorspace=pymupdf.csRGB, alpha=False)
            under = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3).astype(np.float32)
            under = np.pad(under, ((0, max(0, h - px.height)), (0, max(0, w - px.width)), (0, 0)), "edge")[:h, :w]
            ground = np.dstack([blur(under[..., i], 6) for i in range(3)])
            colour = ground + (colour - ground) * max(1.0, fin.strength)
            if fin.paper is not None and fin.paper.grain is not None:       # the texture of the paper goes on through the ink
                colour = colour + np.clip(under - ground, -45, 45)
            rim = depth < 0
            colour, depth = np.where(rim[..., None], 2 * ground - colour, colour), np.abs(depth)
        out = np.dstack([np.clip(colour, 0, 255), depth * 255]).astype(np.uint8)
        apart = is_apart(page)
        if apart and out[..., 3].any():     # one more word that can be taken off again: no larger than its letters
            ys, xs = np.nonzero(out[..., 3].any(1))[0], np.nonzero(out[..., 3].any(0))[0]
            box = pymupdf.Rect(box.x0 + xs[0] * k, box.y0 + ys[0] * k, box.x1, box.y1)
            out = out[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
            h, w = out.shape[:2]
        xref = lay(page, pymupdf.Rect(box.x0, box.y0, box.x0 + w * k, box.y0 + h * k), out, overlay=overlay)
        if apart:
            page.parent.xref_set_key(xref, OWN, "/Word")
        unseen.commit()


def pen(page, style: TextStyle) -> Overlay:
    """What to write with: ink for a page, or print for a picture."""
    fin = style.exact and style.exact.finish
    return Printed(page, fin) if fin else Overlay(page)
