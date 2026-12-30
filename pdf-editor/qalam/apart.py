"""A scan taken apart: its paper as one picture, and over it every word as a picture of its own.

Whatever is done to a word then leaves the paper alone, and what is erased is really gone from the file."""
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import numpy as np
import pymupdf

from . import pagetext, rub
from .scan import _spread, lift_ink, to_png

MOST = 40_000_000       # pixels of one page


def words_in(page, ln) -> list:
    """The pictures of these words, or none: if they are not apart, or if only a part of one of them is meant."""
    all_of = [i for i in rub.placed(page) if i["word"]]
    if not all_of:
        return []
    out, slack = [], 0.4 * ln.size
    for r in (pagetext.area(ln, *w) for w in pagetext.words(ln)):
        for i in all_of:
            q = i["rect"]
            inside = min(q.x1, r.x1) - max(q.x0, r.x0)
            if inside <= 0.3 * min(q.width, r.width) or min(q.y1, r.y1) - max(q.y0, r.y0) <= 0.3 * min(q.height, r.height) or i in out:
                continue
            if q.x0 < r.x0 - slack and q.x0 < ln.rect.x0 - slack or q.x1 > r.x1 + slack and q.x1 > ln.rect.x1 + slack or \
                    q.height > max(r.height, ln.rect.height) + 1.5 * ln.size:
                return []
            out.append(i)
    return out


def the_scan(page) -> list:
    """The pictures that make up a scanned page, from the lowest, with what was changed in them. Empty: it is no scan."""
    all_of = [i for i in rub.placed(page) if i["xref"]]
    layers = rub.scan_layers(page, all_of)
    wide = [i for i in all_of if not i["own"] and (i["xref"] in layers or abs(i["rect"] & page.rect) > 0.45 * abs(page.rect))]
    if not wide:        # one that comes in strips
        wide = [i for i in all_of if not i["own"] and i["rect"].width > 0.85 * page.rect.width]
        if sum(abs(i["rect"] & page.rect) for i in wide) < 0.45 * abs(page.rect):
            return []
    r = pymupdf.Rect(wide[0]["rect"])
    for i in wide:
        r |= i["rect"]
    return wide + [i for i in all_of if i["own"] and i["rect"] in r + (-1, -1, 1, 1)]


def take_apart(doc, page, tick=None) -> int:
    """-> how many words there are now, each on its own."""
    n, scan = page.number, the_scan(page)
    lines = [ln for ln in doc.lines(n) if ln.hidden and ln.text.strip()]
    if not scan or not lines:
        return 0
    grids = [g for g in (rub.grid_of(i) for i in scan if not i["own"]) if g]
    g = min(grids, key=lambda g: g.sx * g.sy) if grids else rub.Grid(0.0, 0.0, 0.24, 0.24)
    area = pymupdf.Rect(scan[0]["rect"])
    for i in scan:
        area |= i["rect"]
    area &= page.rect
    while abs(area) / (g.sx * g.sy) > MOST:
        g = rub.Grid(g.x, g.y, g.sx * 2, g.sy * 2)
    window = g.cells(area)
    tmp = rub.only(page, scan)
    before = rub.seen(tmp[0], g, window).astype(np.int16)
    found, cover = _lifted(doc, page, lines, tick)
    if not found:
        return 0
    rub.show(tmp[0], page.rect, cover)
    paper = rub.seen(tmp[0], g, window).astype(np.int16)
    tmp.close()
    taken, pieces, sizes = np.zeros(paper.shape[:2], bool), [], set()
    for ln, clip, lifted in found:
        i0, j0, i1, j1 = _cells(g, clip, window)
        if i1 <= i0 or j1 <= j0:
            continue
        cut = np.s_[j0:j1, i0:i1]
        zone = _sized(_spread(lifted.zone, 1), (j1 - j0, i1 - i0)) & ~taken[cut]
        alpha, colour = _ink_of(before[cut].astype(np.float32), paper[cut].astype(np.float32), zone, lifted.colour)
        taken[cut] |= zone
        for x0, x1 in _parts(ln, alpha, g, i0 + window[0]):
            a = alpha[:, x0:x1]
            ys, xs = np.nonzero(a.max(1) > 12)[0], np.nonzero(a.max(0) > 12)[0]
            if not len(ys):
                continue
            y, x = int(ys[0]), int(xs[0])
            a = a[y:ys[-1] + 1, x:xs[-1] + 1]
            c = colour if colour.ndim == 1 else colour[y:y + a.shape[0], x0 + x:x0 + x + a.shape[1]]
            while a.shape in sizes:     # no two of one size: that is how they are told from each other
                a = np.pad(a, ((0, 0), (0, 1)))
                c = c if c.ndim == 1 else np.pad(c, ((0, 0), (0, 1), (0, 0)), "edge")
            sizes.add(a.shape)
            at = i0 + x0 + x + window[0], j0 + y + window[1]
            pieces.append((tuple(g.rect(at[0], at[1], at[0] + a.shape[1], at[1] + a.shape[0])), a, c))
    # what the paper lost that is part of no word: it is given back
    lost = ~taken & (np.abs(before - paper).max(-1) > 40)
    paper[lost] = before[lost]
    pdf = page.parent
    lossless = all("DCT" not in pdf.xref_get_key(i["xref"], "Filter")[1] and "JPX" not in pdf.xref_get_key(i["xref"], "Filter")[1] for i in scan if not i["own"])
    data = to_png(np.clip(paper, 0, 255).astype(np.uint8), *(() if lossless else ("JPEG", 93)))
    ground = rub.show(page, g.rect(*window), data)
    new = rub.placed(page)[-1]
    doc._settle(page, [(scan[0], [(tuple(new["rect"]), ground)] + [(r, rub.word(pdf, a, c)) for r, a, c in pieces]),
                       *((i, []) for i in scan[1:]), (new, [])])
    return len(pieces)


def _lifted(doc, page, lines: list, tick) -> tuple:
    """([(line, where, its ink)], clean paper for all of them as one picture of the page)."""
    px = page.get_pixmap(dpi=250, alpha=False, colorspace=pymupdf.csRGB)
    whole = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3)

    def lift(k, core, pixels, slope, walls):        # no PDF work in here: it runs beside others
        got = lift_ink(pixels, core, slope, walls)
        return k, got, got and got.clean_paper
    found, done, cover = [], 0, np.zeros((px.height, px.width, 4), np.float32)
    with ThreadPoolExecutor(max(1, min(4, os.cpu_count() or 1))) as pool:
        places, jobs = [], []
        for k, ln in enumerate(lines):
            slope = doc._tilt(page, ln)
            clip, core, pixels, walls = doc._ink_place(page, ln, slope, whole)
            places.append(clip)
            jobs.append(pool.submit(lift, k, core, pixels, slope, walls))
        while jobs:
            ready, _ = wait(jobs, 0.05, FIRST_COMPLETED)
            for j in ready:
                k, got, paper = j.result()
                jobs.remove(j)
                done += 1
                if got:
                    found.append((k, got, paper))
            if tick:
                tick(done, len(lines))
    out = []
    for k, got, paper in sorted(found, key=lambda f: f[0]):
        b = (places[k] * pymupdf.Matrix(250 / 72, 250 / 72)).irect
        part, much = cover[b.y0:b.y1, b.x0:b.x1], paper[..., 3:] / 255
        rest = part[..., 3:] / 255 * (1 - much)
        both = much + rest
        part[..., :3] = np.where(both > 0, (paper[..., :3] * much + part[..., :3] * rest) / np.maximum(both, 1e-6), 0)
        part[..., 3:] = both * 255
        out.append((lines[k], places[k], got))
    return out, np.clip(np.round(cover), 0, 255).astype(np.uint8)


def _cells(g, r, window) -> tuple:
    i0, j0, i1, j1 = g.cells(r)
    return max(0, i0 - window[0]), max(0, j0 - window[1]), min(window[2], i1) - window[0], min(window[3], j1) - window[1]


def _sized(m: np.ndarray, shape: tuple) -> np.ndarray:
    """A mask in another size."""
    y, x = ((np.arange(n) + 0.5) * s / n for n, s in zip(shape, m.shape))
    return m[y.astype(int)[:, None], x.astype(int)]


def _ink_of(a: np.ndarray, paper: np.ndarray, zone: np.ndarray, colour: tuple) -> tuple:
    """How much ink every pixel has, 0 to 255, and of which colour: put on the paper again it is what it was."""
    diff = (a - paper) * zone[..., None]
    way = np.array(colour, np.float32) * 255 - (paper[zone].mean(0) if zone.any() else 255)
    size = max(400.0, float(way @ way))
    depth = diff @ way / size
    ink = depth > 0.5
    if not ink.any():
        return np.zeros(zone.shape, np.uint8), way
    more = float(np.clip(np.percentile(depth[ink], 97), 1.0, 1.8))       # the darkest of it, so that its own light and dark stay
    ground = paper[zone].mean(0)
    full = np.clip(ground + way * more, 0, 255)
    alpha = np.clip(depth / more, 0, 1)
    quiet = zone & (np.abs(depth) < 0.3)
    low = float(np.clip(3 * depth[quiet].std() / more, 0.05, 0.25)) if quiet.sum() > 50 else 0.1
    alpha *= np.clip((alpha - low / 2) / (low / 2), 0, 1)
    out = full.astype(np.float32)
    strong = alpha > 0.3
    if np.abs(a - paper - alpha[..., None] * (full - paper))[strong].mean() > 16:     # of more than one colour, like a stamp over words
        alpha = np.maximum(alpha, np.clip(np.abs(diff).max(-1) / 110, 0, 1) * (np.abs(diff).max(-1) > 40))
        out = np.clip(paper + (a - paper) / np.maximum(alpha, 0.12)[..., None], 0, 255)
        out[alpha == 0] = full
    return np.round(alpha * 255).astype(np.uint8), out


def _parts(ln, alpha: np.ndarray, g, first: int) -> list:
    """From where to where each word of a line goes, in columns: cut where there is the least ink between two."""
    boxes = sorted((pagetext.area(ln, *w) for w in pagetext.words(ln)), key=lambda r: r.x0 + r.x1)
    sums, ends = alpha.astype(np.float32).sum(0), [0]
    for p, q in zip(boxes, boxes[1:]):
        lo, hi = sorted((p.x1, q.x0))
        lo, hi = (int((v - g.x) / g.sx) - first for v in (lo - 0.25 * ln.size, hi + 0.25 * ln.size))
        lo, hi = max(ends[-1], lo), min(len(sums), hi)
        if hi <= lo:
            continue
        part, mid = sums[lo:hi], (hi - lo) / 2
        ends.append(lo + int(np.argmin(part + np.abs(np.arange(hi - lo) + 0.5 - mid) * 0.5)))
    return [(a, b) for a, b in zip(ends, [*ends[1:], len(sums)]) if b > a]
