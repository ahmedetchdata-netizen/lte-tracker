"""Picture clean-up for scans, photographed pages and signatures."""
from __future__ import annotations

from functools import cached_property

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QPointF, Qt
from PySide6.QtGui import QImage, QTransform


def to_array(data: bytes) -> np.ndarray:
    """Encoded picture -> height x width x 4 (RGBA)."""
    img = QImage.fromData(QByteArray(data)).convertToFormat(QImage.Format.Format_RGBA8888)
    if img.isNull():
        raise ValueError("unsupported image")
    a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())
    return a[:, :img.width() * 4].reshape(img.height(), img.width(), 4).copy()


def to_png(a: np.ndarray, fmt="PNG", quality=-1) -> bytes:
    a = np.ascontiguousarray(a.astype(np.uint8))
    if a.ndim == 2:
        img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1], QImage.Format.Format_Grayscale8)
    else:
        f = QImage.Format.Format_RGBA8888 if a.shape[2] == 4 else QImage.Format.Format_RGB888
        img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * a.shape[2], f)
    return image_bytes(img, fmt, quality)


def image_bytes(img: QImage, fmt="PNG", quality=-1) -> bytes:
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, fmt, quality)
    return bytes(buf.data())


def luminance(a: np.ndarray) -> np.ndarray:
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def _paper(g: np.ndarray, cell: int = 24) -> np.ndarray:
    """Brightness of the bare paper everywhere, shadows included."""
    h, w = g.shape
    ch, cw = max(2, h // cell), max(2, w // cell)
    # sample every cell at 10 x 10 points
    ys = (np.arange(ch)[:, None] + np.linspace(0.02, 0.98, 10)) * h / ch
    xs = (np.arange(cw)[:, None] + np.linspace(0.02, 0.98, 10)) * w / cw
    cells = g[np.minimum(ys, h - 1).astype(int).reshape(-1)][:, np.minimum(xs, w - 1).astype(int).reshape(-1)]
    small = np.percentile(cells.reshape(ch, 10, cw, 10), 90, axis=(1, 3)).astype(np.float32)
    pad = np.pad(small, 2, mode="edge")
    # a local maximum bridges cells that are all ink; the mean then smooths it
    grid = np.stack([pad[i:i + ch, j:j + cw] for i in range(5) for j in range(5)])
    small = np.maximum(small, np.percentile(grid, 75, axis=0)).astype(np.float32)
    yy, xx = np.linspace(0, ch - 1, h, dtype=np.float32), np.linspace(0, cw - 1, w, dtype=np.float32)
    y0, x0 = np.minimum(yy.astype(int), ch - 2), np.minimum(xx.astype(int), cw - 2)
    fy, fx = (yy - y0).astype(np.float32)[:, None], (xx - x0).astype(np.float32)[None, :]
    rows = small[y0] * (1 - fy) + small[y0 + 1] * fy
    return rows[:, x0] * (1 - fx) + rows[:, x0 + 1] * fx


def skew_angle(g: np.ndarray, limit: float = 8.0) -> float:
    """Degrees by which text lines are tilted (positive: clockwise fix needed is negative)."""
    step = max(1, max(g.shape) // 700)
    s = g[::step, ::step]
    ink = s < _paper(s, 16) * 0.7
    ys, xs = np.nonzero(ink)
    if len(ys) < 200:
        return 0.0
    if len(ys) > 40000:
        pick = np.random.default_rng(0).choice(len(ys), 40000, replace=False)
        ys, xs = ys[pick], xs[pick]

    def score(deg):
        r = ys - xs * np.tan(np.radians(deg))
        hist = np.bincount((r - r.min()).astype(int))
        return float((np.diff(hist.astype(float)) ** 2).sum())
    best = max(np.arange(-limit, limit + 0.01, 0.5), key=score)
    fine = max(np.arange(best - 0.5, best + 0.51, 0.1), key=score)
    return float(fine) if score(fine) > 1.15 * score(0) else 0.0


def clean_page(data: bytes, gray: bool = False) -> bytes:
    """Straighten a scan, whiten the paper and remove shadows."""
    a = to_array(data)[..., :3].astype(np.float32)
    ang = skew_angle(luminance(a))
    a *= (250.0 / np.clip(_paper(luminance(a)), 40, 250))[..., None]
    if abs(ang) >= 0.2:
        h, w = a.shape[:2]
        img = QImage.fromData(to_png(np.clip(a, 0, 255))).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        turned = img.transformed(QTransform().rotate(-ang), Qt.TransformationMode.SmoothTransformation)
        out = QImage(w, h, QImage.Format.Format_RGB32)
        out.fill(0xFFFFFFFF)
        from PySide6.QtGui import QPainter
        p = QPainter(out)
        p.drawImage((w - turned.width()) // 2, (h - turned.height()) // 2, turned)
        p.end()
        a = to_array(image_bytes(out))[..., :3].astype(np.float32)
    lo, hi = 35.0, 228.0
    a = np.clip((a - lo) * 255.0 / (hi - lo), 0, 255)
    if gray:
        return to_png(luminance(a), "JPG", 82)
    return to_png(a, "JPG", 85)


def uneven(g: np.ndarray) -> bool:
    """Does the paper have shadows that would disturb recognition?"""
    p = _paper(g[::3, ::3])
    return float(np.percentile(p, 95) - np.percentile(p, 5)) > 10


def cut_background(data: bytes, ink_only: bool = False) -> bytes:
    """Make the paper around a signature, stamp or logo transparent."""
    a = to_array(data)
    if max(a.shape[:2]) > 1800:
        img = QImage.fromData(QByteArray(data))
        img = img.scaled(1800, 1800, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        a = to_array(image_bytes(img))
    rgb = a[..., :3].astype(np.float32)
    paper = _paper(luminance(rgb), 40)
    flat = np.clip(rgb * (255.0 / np.clip(paper, 40, 255))[..., None], 0, 255)
    # how far a pixel is from white, colour included (a blue pen is not grey)
    far = 255.0 - flat.min(axis=2)
    alpha = np.clip((far - 38.0) / (110.0 - 38.0), 0, 1)
    if ink_only:
        ink = alpha > 0.8
        if ink.any():
            rgb = np.broadcast_to(np.median(rgb[ink], axis=0) * 0.85, rgb.shape)
    out = np.dstack([rgb, alpha * a[..., 3]])
    on = np.argwhere(out[..., 3] > 60)
    if len(on) > 20:      # trim to the drawing, ignoring lone specks
        (y0, x0), (y1, x1) = np.percentile(on, 0.2, axis=0).astype(int), np.percentile(on, 99.8, axis=0).astype(int)
        m = 6
        out = out[max(0, y0 - m):y1 + m, max(0, x0 - m):x1 + m]
    return to_png(out)


def _turned(g: np.ndarray, ang: float, ground: int) -> np.ndarray:
    from PySide6.QtGui import QPainter
    img = QImage.fromData(to_png(g)).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied).transformed(
        QTransform().rotate(-ang), Qt.TransformationMode.SmoothTransformation)
    out = QImage(img.size(), QImage.Format.Format_RGB32)
    out.fill(0xFF000000 | ground * 0x010101)
    p = QPainter(out)
    p.drawImage(0, 0, img)
    p.end()
    return gray(out)


def gray(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width()].astype(np.float32)


def level(a: np.ndarray) -> tuple:
    """Prepare a page for recognition: (even light, as it was, angle, original size); both pictures have level lines."""
    g = luminance(a.astype(np.float32))
    h, w = g.shape
    ang = skew_angle(g)
    if abs(ang) < 0.3:
        ang = 0.0
    even = np.clip(g * (255.0 / np.clip(_paper(g), 40, 255)), 0, 255) if uneven(g) else None
    if ang:
        g, even = _turned(g, ang, int(np.percentile(g, 90))), _turned(even, ang, 255) if even is not None else None
    return g if even is None else even, g, ang, (w, h)


def turn_back(result, ang: float, size: tuple) -> None:
    """Move recognised boxes from the levelled picture to where the words are on the page."""
    if not ang:
        return
    w, h = size
    c, s = np.cos(np.radians(ang)), np.sin(np.radians(ang))

    def back(x, y):
        x, y = x - result.width / 2, y - result.height / 2
        return float(x * c - y * s + w / 2), float(x * s + y * c + h / 2)
    for ln in result.lines:
        for k in ln.words:
            x, y = back(k.x + k.w / 2, k.y + k.h / 2)
            k.x, k.y = x - k.w / 2, y - k.h / 2
        x, y, bw, bh = ln.box
        x, y = back(x + bw / 2, y + bh / 2)
        ln.box = (x - bw / 2, y - bh / 2, bw, bh)
        ln.angle = round(ln.angle + ang, 1)
    result.width, result.height, result.angle = w, h, ang


def blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian, `sigma` in pixels."""
    if sigma < 0.15:
        return a
    n = max(1, int(np.ceil(3 * sigma)))
    k = np.exp(-0.5 * (np.arange(-n, n + 1) / sigma) ** 2)
    k /= k.sum()
    for ax in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[ax] = (n, n)
        b, m = np.pad(a, pad), a.shape[ax]
        a = sum(v * (b[i:i + m] if ax == 0 else b[:, i:i + m]) for i, v in enumerate(k)).astype(np.float32)
    return a


def _spread(m: np.ndarray, by: int) -> np.ndarray:
    out = m.copy()
    for ax in (0, 1):
        src = out.copy()
        for d in range(1, by + 1):
            out |= np.roll(src, d, ax) | np.roll(src, -d, ax)
    return out


def _soften(m: np.ndarray) -> np.ndarray:
    m = m.astype(np.float32)
    for ax in (0, 1):
        m = (np.roll(m, 1, ax) + 2 * m + np.roll(m, -1, ax)) / 4
    return m


class Lifted:
    """Words separated from their paper.

    colour: theirs, 0 to 1. depth: how much ink every pixel has. zone: where the words are.
    clean: the paper around them. What takes time is worked out when it is asked for."""

    def __init__(self, a, ground, words, rule, clean, colour, grain, light):
        self._a, self._ground, self._words, self._rule, self._light = a, ground, words, rule, light
        self.clean, self._colour, self._grain = clean, colour, grain
        self.zone = _spread(words, 3) & ~rule
        self.colour = tuple(float(np.clip(c, 0, 255)) / 255 for c in (255 - colour if light else colour))
        # along the direction from paper to ink, and not cut at 0: grain goes both ways
        way = colour - ground[clean].mean(axis=0)
        self.depth = ((a - ground) @ way / max(400.0, float(way @ way))).astype(np.float32)

    def reach(self, ang: float) -> tuple:
        """Where the words begin and end along a line that slopes by `ang`: pixels left of the middle, right of it."""
        ys, xs = np.nonzero(self._words & (self.depth > 0.5))
        if not len(xs):
            return 0.0, 0.0
        h, w = self.depth.shape
        r = np.radians(ang)
        u = (xs + 0.5 - w / 2) * np.cos(r) + (ys + 0.5 - h / 2) * np.sin(r)
        return float(u.min()) - 0.5, float(u.max()) + 0.5

    @property
    def clear(self) -> float:
        """How much this ink says about its letters, 0 to 1: pale words are read less surely."""
        return min(1.0, abs(float(self._ground.mean()) - float(self._colour.mean())) / 80) ** 2

    @property
    def reserve(self) -> float:
        """How much further from the paper than `colour` ink could be (the logarithm of a factor)."""
        way = float((self._ground.mean(axis=(0, 1)) - self._colour).mean())
        return float(np.log(np.clip(1 + (float(self._colour.mean()) - 12) / max(20.0, way), 1.0, 1.8)))

    @cached_property
    def _paper(self):
        return np.clip(_weave(self._a - self._ground, self.clean, ~self.clean), -45, 45) if self._grain > 1.2 else None

    @property
    def grain(self):
        """The texture of the paper without its colour, or None."""
        return None if self._paper is None else -self._paper if self._light else self._paper

    @cached_property
    def clean_paper(self) -> np.ndarray:
        """Clean paper to put over the words, with how much it covers."""
        fill = np.clip(self._ground + (0 if self._paper is None else self._paper), 0, 255)
        soft = _soften(_soften(_spread(self._words, 6))) * 255 * (1 - _soften(_spread(self._rule, 2)))
        return np.dstack([255 - fill if self._light else fill, soft])

    @cached_property
    def cover(self) -> bytes:
        return to_png(self.clean_paper)

    @cached_property
    def ink(self) -> bytes:
        """The words alone on a transparent ground."""
        g, a, words, colour = self._ground.mean(-1), self._a.mean(-1), self._words, self._colour
        depth = np.clip((g - a) / max(20.0, float(np.mean(g[words])) - float(colour.mean())), 0, 1)
        flat = np.broadcast_to(255 - colour if self._light else colour, self._a.shape)
        return to_png(np.dstack([np.clip(flat, 0, 255), depth * _soften(_spread(words, 2)) * 255]))


def _weave(rest: np.ndarray, clean: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Fill a hole in the texture of a paper with pieces of the texture next to it.

    A piece fits when its edges run on into what is around the hole, stripes and dots included."""
    h, w = hole.shape
    out, left = rest * clean[..., None], hole.copy()
    size = tuple(1 << int(np.ceil(np.log2(2 * n))) for n in (h, w))
    g = rest.mean(axis=-1) * clean

    def at(a):
        return np.fft.rfft2(a.astype(np.float32), size)
    fc, fg, fgg = at(clean), at(g), at(g * g)

    def slide(a, fb):       # sum over x of a(x) b(x + shift)
        return np.fft.irfft2(np.conj(at(a)) * fb, size)
    for _ in range(8):
        todo = int(left.sum())
        if not todo:
            break
        ring = _spread(left, 4) & clean
        cover = slide(left, fc)
        both = slide(ring, fc)
        off = slide(ring * g * g, fc) - 2 * slide(ring * g, fg) + slide(ring, fgg)
        cost = off / np.maximum(both, 1) / max(1e-3, float((g * g)[clean].mean())) + 1.5 * (1 - cover / todo)
        cost[both < 0.3 * max(1, int(ring.sum()))] += 9
        cost[cover < 0.02 * todo] += 99
        dy, dx = np.unravel_index(int(np.argmin(cost)), cost.shape)
        dy, dx = (int(d) if d < n else int(d) - s for d, n, s in ((dy, h, size[0]), (dx, w, size[1])))
        yy, xx = np.nonzero(left)
        ok = (yy + dy >= 0) & (yy + dy < h) & (xx + dx >= 0) & (xx + dx < w)
        yy, xx = yy[ok], xx[ok]
        ok = clean[yy + dy, xx + dx]
        yy, xx = yy[ok], xx[ok]
        if not len(yy):
            break
        out[yy, xx] = rest[yy + dy, xx + dx]
        left[yy, xx] = False
    if left.any():
        rng = np.random.default_rng(0)
        out[left] = _soften(rng.normal(0, float(rest[clean].std()) * 1.6, (h, w)))[left][:, None]
    return out


def lift_ink(pixels: np.ndarray, core: tuple, ang: float = 0.0, cell: tuple | None = None) -> Lifted | None:
    """Separate a line of scanned words from its paper.

    `pixels` is a picture (height, width, 3 or 4) and `core` is the box of the line in pixels, tilted by `ang` around its centre.
    `cell`, if it is known: masks of the inside of the cell around the words and of all borders of the table.
    """
    a = pixels[..., :3].astype(np.float32)
    h, w = a.shape[:2]
    g = luminance(a)
    mid = g[max(0, int(core[1])):int(core[3]) + 1, max(0, int(core[0])):int(core[2]) + 1]
    light = mid.size > 0 and np.percentile(mid, 99) - np.median(mid) > 1.3 * (np.median(mid) - np.percentile(mid, 1))
    if light:       # light letters on a dark fill: work on the negative
        a, g = 255 - a, 255 - g
    if np.median(np.abs(np.diff(g, axis=1))) > 3.5:      # a coarse grain, or the dots of a photographed screen
        g = _box(_box(g, 2, 0), 2, 1)
    paper = _paper(g, 10)
    ink = g < paper * 0.8
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    x0, y0, x1, y1 = core
    cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, np.radians(ang)
    u = (xx - cx) * np.cos(r) + (yy - cy) * np.sin(r)
    v = -(xx - cx) * np.sin(r) + (yy - cy) * np.cos(r)
    across = np.abs(u) <= (x1 - x0) / 2 + 3
    # grow up and down until the letters end, never into the neighbouring lines
    half = (y1 - y0) / 2
    rule = _borders(ink, core, ang)
    if cell:
        rule |= cell[1]
        across &= cell[0]
    ink &= ~rule
    rows = np.bincount(np.clip((v + h).astype(int), 0, 2 * h)[ink & across], minlength=2 * h + 1)
    top, bottom = int(h - half * 0.55), int(h + half * 0.55)
    while top > h - half * 1.5 and rows[top - 1] > 0:
        top -= 1
    while bottom < h + half * 1.5 and rows[bottom + 1] > 0:
        bottom += 1
    zone = across & (v + h >= top - 1) & (v + h <= bottom + 2)
    # a hamza or dots standing apart: small, whole, and closer to this line than to the next one
    for bx0, by0, bx1, by1, _ in blobs(ink & across):
        r0, r1 = (v[y, (bx0 + bx1) // 2] + h for y in (by0, by1 - 1))
        up, down = r1 < top - 1, r0 > bottom + 2
        gap = top - r1 if up else r0 - bottom
        if (up or down) and by1 - by0 < 0.6 * half and gap < 0.4 * half:
            beyond = ink[max(0, by0 - int(gap) - 1):by0, bx0:bx1] if up else ink[by1:by1 + int(gap) + 1, bx0:bx1]
            if not beyond.any():
                zone[max(0, by0 - 1):by1 + 1, max(0, bx0 - 1):bx1 + 1] = True
    words = ink & zone
    if words.sum() < 8:
        return None
    clean = ~_spread(ink | rule, 4)
    # the fill of the cell, not that of its neighbours
    inside = clean & across & (np.abs(v) <= half + 2)
    if inside.sum() > 50:
        same = clean & (np.abs(a - np.median(a[inside], axis=0)).max(axis=-1) < 40)
        if (same & across).sum() > 0.5 * inside.sum():
            clean = same
    if clean.sum() < 50:
        return None
    fx, fy = xx / w - 0.5, yy / h - 0.5
    base = np.stack([np.ones_like(fx), fx, fy, fx * fy, fx * fx, fy * fy], -1)
    pick = np.flatnonzero(clean)
    pick = pick[:: max(1, len(pick) // 20000)]
    A = base.reshape(-1, 6)[pick]
    k, *_ = np.linalg.lstsq(A, a.reshape(-1, 3)[pick], rcond=None)
    ground = base @ k
    grain = float((a.reshape(-1, 3)[pick] - A @ k).std())
    colour = np.median(a[words & (g <= np.percentile(g[words], 35))], axis=0)
    return Lifted(a, ground, words, rule, clean, colour, grain, light)


def blobs(ink: np.ndarray) -> list:
    """Connected patches of ink: (x0, y0, x1, y1, pixels)."""
    boxes, last = [], []

    def root(i):
        while boxes[i][5] != i:
            i = boxes[i][5]
        return i
    for y in range(len(ink)):
        d = np.diff(np.concatenate([[0], ink[y].astype(np.int8), [0]]))
        now = []
        for a, b in zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()):
            mine = None
            for s, e, i in last:
                if s <= b and e >= a:
                    i = root(i)
                    if mine is None:
                        mine = i
                    elif i != mine:
                        p, q = boxes[mine], boxes[i]
                        boxes[mine] = [min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3]), p[4] + q[4], mine]
                        q[5] = mine
            if mine is None:
                mine = len(boxes)
                boxes.append([a, y, b, y + 1, b - a, mine])
            else:
                p = boxes[mine]
                boxes[mine] = [min(p[0], a), p[1], max(p[2], b), y + 1, p[4] + b - a, mine]
            now.append((a, b, mine))
        last = now
    return [tuple(b[:5]) for i, b in enumerate(boxes) if b[5] == i]


def _borders(ink: np.ndarray, core: tuple, ang: float = 0.0) -> np.ndarray:
    """Rules of a table around some words: long lines that go on well past them."""
    if abs(ang) > 0.4:      # look for level lines in a picture whose columns are shifted
        at = np.arange(ink.shape[0])[:, None] + np.round(np.tan(np.radians(ang)) * (np.arange(ink.shape[1]) - ink.shape[1] / 2)).astype(int)
        there = (at >= 0) & (at < ink.shape[0])
        at = np.clip(at, 0, ink.shape[0] - 1)
        found, out = _borders(np.take_along_axis(ink, at, 0) & there, core) & there, np.zeros_like(ink)
        y, x = np.nonzero(found)
        out[at[y, x], x] = True
        return out
    x0, y0, x1, y1 = core
    high = max(8.0, y1 - y0)
    flat = _long(ink.T, int(3 * high)).T
    past = int(0.6 * high)
    over = flat[:, :max(0, int(x0) - past)].any(axis=1) | flat[:, int(x1) + past:].any(axis=1)
    # leaning rules step from row to row
    near = np.convolve(over, np.ones(7), "same") > 0
    return (flat & near[:, None]) | _long(ink, int(1.7 * high))


def without_underlines(g: np.ndarray, dpi: int) -> np.ndarray:
    """A page (0 to 255) without its long thin level lines. Letters that stand on one or cross it stay whole."""
    ink = g < _paper(g) * 0.8
    ink |= np.roll(ink, 1, 0) | np.roll(ink, -1, 0)
    # no word is joined for this long: these runs go on under several words
    runs = _long(ink.T, int(1.2 * dpi)).T
    out, h = g.copy(), len(g)
    thin, reach = max(3, round(0.024 * dpi)), round(0.03 * dpi)
    for x0, y0, x1, y1, _ in blobs(runs):
        if y1 - y0 > 0.06 * dpi + 0.03 * (x1 - x0):
            continue
        at, x = np.nonzero(runs[y0:y1, x0:x1])
        slant, a = np.polyfit(x, at + y0, 1)
        a, b, s, e = a, a + slant * (x1 - x0), x0, x1
        x = np.arange(max(0, int(s) - 4), min(g.shape[1], int(e) + 5))
        line = a + (b - a) * (x - s) / max(1, e - s)
        y = np.round(line).astype(int)[None] + np.arange(-2 * reach, 2 * reach + 1)[:, None]
        x = x[(y[0] >= 0) & (y[-1] < h)]
        y = y[:, (y[0] >= 0) & (y[-1] < h)]
        if not len(x):
            continue
        part = g[y, x[None]]
        paper = np.percentile(part, 85, axis=0)
        ink = part < paper - max(12.0, 0.35 * float(np.median(paper - part[reach:-reach].min(axis=0))))
        # the run of ink through the line in every column: a thin one is the line, a longer one has a letter in it
        mid = np.where(ink, part, 999)[reach:-reach].argmin(axis=0) + reach
        at = np.arange(len(x))
        up, down = mid.copy(), mid.copy()
        for _ in range(thin + 1):
            up = np.where(ink[np.maximum(up - 1, 0), at], np.maximum(up - 1, 0), up)
            down = np.where(ink[np.minimum(down + 1, len(part) - 1), at], np.minimum(down + 1, len(part) - 1), down)
        gone = ink[mid, at] & (down - up + 1 <= thin)
        rows = np.arange(len(part))[:, None]
        wipe = gone & (rows >= up - 1) & (rows <= down + 1)
        out[y[wipe], np.broadcast_to(x, y.shape)[wipe]] = np.broadcast_to(paper, part.shape)[wipe]
    return out


def trace(g: np.ndarray, line: np.ndarray, here: np.ndarray, reach: float) -> np.ndarray:
    """How far below `line` (a height for every column) a border really runs. In a photograph borders bend a little."""
    x = np.flatnonzero(here & (line > 2) & (line < len(g) - 3))
    if len(x) < 12:
        return np.zeros(len(line))
    x = x[:: max(1, len(x) // 400)]
    n, side = int(np.ceil(reach)), max(3, round(reach / 2))
    by = np.arange(-n - side, n + side + 1)
    y = np.clip(np.round(line[x]).astype(int)[None] + by[:, None], 0, len(g) - 1)
    a = g[y, x[None]]
    wide = min(len(x), 25)
    a = np.stack([np.convolve(v, np.ones(wide) / wide, "same") for v in np.pad(a, ((0, 0), (wide, wide)), "edge")])[:, wide:-wide]
    a = (a + np.roll(a, 1, 0) + np.roll(a, -1, 0)) / 3
    # darker than what is on both sides of it
    dark = (np.minimum(a[:-2 * side], a[2 * side:]) - a[side:-side])
    best, sure = dark.argmax(axis=0) - n, dark.max(axis=0)
    ok = sure > max(4.0, 0.4 * float(np.median(sure)))
    if ok.sum() < 8:
        return np.zeros(len(line))
    u, off = (x - x.mean()) / max(1.0, float(np.ptp(x))), best + np.round(line[x]) - line[x] + 0.5
    for _ in range(4):
        fit = np.polyfit(u[ok], off[ok], 2 if ok.sum() > 30 and np.ptp(u[ok]) > 0.6 else 0)
        rest = np.abs(np.polyval(fit, u) - off)
        now = (sure > 4) & (rest < max(1.2, 2.5 * float(np.median(rest[ok]))))
        if now.sum() < 8 or (now == ok).all():
            break
        ok = now
    # not beyond where it was seen
    return np.clip(np.polyval(fit, np.clip((np.arange(len(line)) - x.mean()) / max(1.0, float(np.ptp(x))), u[ok].min(), u[ok].max())), -reach, reach)


def _long(m: np.ndarray, n: int) -> np.ndarray:
    """Keep only what is part of an unbroken run of n pixels down a column."""
    if m.shape[0] < n:
        return np.zeros_like(m)
    c = np.concatenate([np.zeros((1, m.shape[1]), np.int32), np.cumsum(m, axis=0, dtype=np.int32)])
    start = np.concatenate([(c[n:] - c[:-n]) == n, np.zeros((n - 1, m.shape[1]), bool)])
    s = np.concatenate([np.zeros((n, m.shape[1]), np.int32), np.cumsum(start, axis=0, dtype=np.int32)])
    return (s[n:] - s[:-n]) > 0


def _strokes(m: np.ndarray, thick: float) -> list:
    """Upright strokes in a mask of long runs: [(x at the top, x at the bottom, y0, y1)]. They may lean a little."""
    out: list = []
    live: list = []
    for x in np.flatnonzero(m.any(axis=0)):
        d = np.diff(np.concatenate([[0], m[:, x].astype(np.int8), [0]]))
        now = []
        for a, b in zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()):
            near = next((s for s in live if s["x"] >= x - 2 and s["a"] < b and a < s["b"]), None)
            if not near:
                near = {"y0": a, "y1": b, "sums": np.zeros(5)}
                out.append(near)
            n, y = b - a, (a + b - 1) / 2
            near["sums"] += (n, n * y, n * (y * y + (n * n - 1) / 12), n * x, n * x * y)
            near.update(x=x, a=a, b=b, y0=min(near["y0"], a), y1=max(near["y1"], b))
            now.append(near)
        live = now + [s for s in live if s["x"] >= x - 1 and not any(s is k for k in now)]
    lines = []
    for s in out:
        n, sy, syy, sx, sxy = s["sums"]
        if n / (s["y1"] - s["y0"]) > thick:
            continue
        spread = syy - sy * sy / n
        lean = (sxy - sx * sy / n) / spread if spread > 0 else 0.0
        at = sx / n - lean * sy / n
        lines.append((at + lean * s["y0"], at + lean * s["y1"], s["y0"], s["y1"]))
    return lines


def _box(g: np.ndarray, n: int, axis: int) -> np.ndarray:
    """Mean over 2n + 1 pixels along one axis."""
    pad = [(0, 0), (0, 0)]
    pad[axis] = (n + 1, n)
    c = np.cumsum(np.pad(g, pad, mode="edge"), axis=axis, dtype=np.float64)
    k = 2 * n + 1
    hi = c[k:] if axis == 0 else c[:, k:]
    lo = c[:-k] if axis == 0 else c[:, :-k]
    return ((hi - lo) / k).astype(np.float32)


def rules(g: np.ndarray, dpi: float) -> tuple:
    """Printed lines on a scan or photo: (horizontal [(y left, y right, x0, x1)], vertical [(x top, x bottom, y0, y1)]).

    A line is a thin strip that differs from both of its sides, so coloured cells do not
    matter; where a colour ends without a line, its edge counts. Letters are never that long
    and straight: 5 mm down, 10 mm across."""
    f = max(1, round(dpi / 125))        # 125 dpi is plenty, and blurs the pattern of a photographed screen
    h, w = g.shape[0] // f * f, g.shape[1] // f * f
    s = g[:h, :w].reshape(h // f, f, w // f, f).mean((1, 3)).astype(np.float32) if f > 1 else g.astype(np.float32)
    dpi /= f
    floor = np.maximum(9.0, _paper(s) * 0.055)
    away = max(3, round(dpi * 0.045))

    def upright(m, level, least):
        m = _box(_box(m, max(1, round(dpi / 60)), 0), 1, 1)
        left, right = np.roll(m, away, 1), np.roll(m, -away, 1)
        left[:, :away], right[:, -away:] = m[:, :1], m[:, -1:]
        found, line = [], np.zeros(m.shape, bool)
        for on in (np.minimum(left, right) - m > level, m - np.maximum(left, right) > level):
            on = _long(on | np.roll(on, 1, 1) | np.roll(on, -1, 1), int(dpi * least))
            line |= on
            found += _strokes(on, 2 * away + 2)
        edge = (np.abs(left - right) > np.maximum(28.0, 3 * level)) & (_box(line.astype(np.float32), 2 * away, 1) < 0.01)
        found += _strokes(_long(edge, int(dpi * least)), 2 * away + 2)
        return [tuple((v + 0.5) * f for v in x) for x in found]
    return upright(s.T, floor.T, 0.4), upright(s, floor, 0.2)


def _lean(lines: list) -> tuple:
    """How the slope of these lines changes across the picture: slope = a + b * position.

    Long lines count most, and those that do not go along with the rest, such as strokes of
    letters, not at all."""
    at = np.array([(p + q) / 2 for p, q, _, _ in lines])
    slope = np.array([(q - p) / (e - s) for p, q, s, e in lines])
    w = np.array([e - s for _, _, s, e in lines], float) ** 2
    order = np.argsort(slope)
    a, b, mid = float(slope[order][np.searchsorted(np.cumsum(w[order]), w.sum() / 2)]), 0.0, float(at.mean())
    for limit in (0.05, 0.02, 0.01, 0.006):
        ok = np.abs(slope - a - b * (at - mid)) < limit
        if not ok.any():
            break
        v = w * ok
        here = float((at * v).sum() / v.sum())
        a = float((slope * v).sum() / v.sum())
        spread = float((v * (at - here) ** 2).sum())
        b = float((v * (at - here) * (slope - a)).sum() / spread) if ok.sum() > 2 and np.ptp(at[ok]) > 200 else 0.0
        mid = here
    return a - b * mid, b


def unbend(flat: list, tall: list, w: int, h: int):
    """The transform that makes the lines of a photographed table level and upright, or None."""
    from PySide6.QtGui import QPolygonF
    if len(flat) < 2 or len(tall) < 2:
        return None
    x0, x1 = min(min(v[:2]) for v in tall), max(max(v[:2]) for v in tall)
    y0, y1 = min(min(v[:2]) for v in flat), max(max(v[:2]) for v in flat)
    if x1 - x0 < 40 or y1 - y0 < 20:
        return None
    (va, vb), (ha, hb) = _lean(tall), _lean(flat)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def corner(x, y):       # where the upright line through (x, cy) meets the level one through (cx, y)
        m, k = va + vb * x, ha + hb * y
        py = (y + k * (x - m * cy - cx)) / (1 - k * m)
        return QPointF(x + m * (py - cy), py)
    quad = [corner(x0, y0), corner(x1, y0), corner(x1, y1), corner(x0, y1)]
    rect = [QPointF(x0, y0), QPointF(x1, y0), QPointF(x1, y1), QPointF(x0, y1)]
    if max(abs(a.x() - b.x()) + abs(a.y() - b.y()) for a, b in zip(quad, rect)) < 1.5:
        return None
    t = QTransform.quadToQuad(QPolygonF(quad), QPolygonF(rect))
    return t if isinstance(t, QTransform) else t[1] if t and t[0] else None


def home(t, k: float = 1.0):
    """The function that gives a box in the level picture of a table its place in the real one, times k."""
    import pymupdf
    back = t.turn.inverted()[0] if t.turn else None

    def place(x0, y0, x1, y1):
        if not back:
            return pymupdf.Rect(x0 * k, y0 * k, x1 * k, y1 * k)
        a, b, c, d = (back.map(QPointF(x, y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        return pymupdf.Rect((a.x() + d.x()) / 2 * k, (a.y() + b.y()) / 2 * k, (b.x() + c.x()) / 2 * k, (c.y() + d.y()) / 2 * k)
    return place


def slope(t, x: float, y: float) -> float:
    """By how many degrees a row of the table leans at this place of the picture."""
    if not t.turn:
        return 0.0
    p = t.turn.map(QPointF(x, y))
    back = t.turn.inverted()[0]
    a, b = back.map(QPointF(p.x() - 50, p.y())), back.map(QPointF(p.x() + 50, p.y()))
    return float(np.degrees(np.arctan2(b.y() - a.y(), b.x() - a.x())))


def put_back(found: list, k: float = 1.0):
    """Give tables from `grids` the places they have in the picture, times k."""
    import pymupdf

    from . import tables
    for t in found:
        place = home(t, k)
        x0, y0, x1, y1 = t.xs[0], t.ys[0], t.xs[-1], t.ys[-1]
        if t.turn:
            back = t.turn.inverted()[0]
            t.lean = max(abs(back.map(QPointF(x0, y)).y() - back.map(QPointF(x1, y)).y()) for y in (y0, y1)) * k
            t.level = tables.Table([x * k for x in t.xs], [y * k for y in t.ys], [
                tables.Cell(pymupdf.Rect(c.rect) * k, c.row, c.col, c.rows, c.cols) for c in t.cells])
            t.move = QTransform.fromScale(1 / k, 1 / k) * t.turn * QTransform.fromScale(k, k)
        for c in t.cells:
            c.rect = place(*c.rect)
        t.xs, t.ys = [place(x, y0, x, y1).x0 for x in t.xs], [place(x0, y, x1, y).y0 for y in t.ys]


def turned(a: np.ndarray, move, wide: int, high: int) -> np.ndarray:
    """A picture (height, width, 3 or 4) seen through a transform of its pixels. Nothing is left empty."""
    from PySide6.QtGui import QColor, QPainter
    h, w, deep = a.shape
    a = np.ascontiguousarray(a)
    kind = QImage.Format.Format_RGB888 if deep == 3 else QImage.Format.Format_RGBA8888
    out = QImage(wide, high, kind)
    out.fill(QColor(*(int(v) for v in np.median(a[::29, ::29].reshape(-1, deep), axis=0))) if deep == 3 else Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setTransform(move)
    p.drawImage(0, 0, QImage(a.data, w, h, w * deep, kind))
    p.end()
    return np.frombuffer(out.constBits(), np.uint8).reshape(high, out.bytesPerLine())[:, :wide * deep].reshape(high, wide, deep).copy()


def upright_gray(g: np.ndarray, move) -> np.ndarray:
    """A picture in shades of grey seen through a transform."""
    if not move:
        return g
    rgb = np.repeat(np.clip(g, 0, 255).astype(np.uint8)[..., None], 3, 2)
    return turned(rgb, move, g.shape[1], g.shape[0])[..., 0]


def _faint(g: np.ndarray, dpi: float):
    """For `tables.divide`: tells a thin line that goes all the way, however faint, from nothing."""
    def there(upright, at, a, b):
        m = g if upright else g.T
        side, reach, inset = max(3, round(dpi * 0.02)), max(3, round(dpi * 0.03)), (b - a) * 0.08
        x0, a, b = int(at) - reach - side, int(a + inset), int(b - inset)
        strip = m[max(0, a):b, max(0, x0):int(at) + reach + side + 1].astype(np.float32)
        if x0 < 0 or strip.shape[0] < 16 or strip.shape[1] < 2 * side + 5:
            return False
        rows = np.stack([p.mean(axis=0) for p in np.array_split(strip, 8)])
        rows = np.pad(rows, ((0, 0), (1, 1)), mode="edge")
        rows = (rows[:, :-2] + rows[:, 1:-1] + rows[:, 2:]) / 3
        off = rows[:, side:-side] - (rows[:, :-2 * side] + rows[:, 2 * side:]) / 2
        # it may lean by a pixel or two, so every part looks one pixel to each side
        wide = np.pad(off, ((0, 0), (1, 1)), mode="edge")
        for sign in (-1, 1):
            near = np.maximum(np.maximum(wide[:, :-2] * sign, wide[:, 1:-1] * sign), wide[:, 2:] * sign)
            best = int(near.mean(axis=0).argmax())
            deep = near[:, best]
            level = float(np.median(deep))
            if level > max(3.0, 0.02 * float(np.median(strip))) and (deep > 0.35 * level).sum() >= 7:
                return True
        return False
    return there


def _settle(t, g: np.ndarray, reach: float) -> bool:
    """Make a table lie better on its borders, measured where they cross. -> did it move?"""
    from PySide6.QtGui import QPolygonF
    up = upright_gray(g, t.turn).astype(np.float32)
    h, w = up.shape
    if len(t.xs) < 2 or len(t.ys) < 2 or t.xs[0] < -reach or t.ys[0] < -reach or t.xs[-1] > w + reach or t.ys[-1] > h + reach:
        return False

    def seen(a, at, there, others):
        """For every line: how far off it is where the others cross it, or None."""
        out = []
        for i, v in enumerate(at):
            here = np.zeros(a.shape[1], bool)
            for s, e in there(i):
                here[max(0, int(s + reach)):max(0, int(e - reach))] = True
            off = trace(a, np.full(a.shape[1], float(v)), here, reach) if here.sum() > 60 else np.zeros(1)
            out.append(off[np.clip(np.asarray(others).astype(int), 0, a.shape[1] - 1)] if off.any() else None)
        return out
    rows = seen(up, t.ys, lambda i: [(t.xs[c.col], t.xs[c.col + c.cols]) for c in t.cells if i in (c.row, c.row + c.rows)], t.xs)
    cols = seen(up.T, t.xs, lambda i: [(t.ys[c.row], t.ys[c.row + c.rows]) for c in t.cells if i in (c.col, c.col + c.cols)], t.ys)
    if sum(r is not None for r in rows) < 2 or sum(c is not None for c in cols) < 2:
        return False
    ys = [y + (float(r.mean()) if r is not None else 0.0) for y, r in zip(t.ys, rows)]
    xs = [x + (float(c.mean()) if c is not None else 0.0) for x, c in zip(t.xs, cols)]
    if min(np.diff(xs).min(), np.diff(ys).min()) < reach / 2:
        return False
    # the transform that brings the crossings, where they are, to where they should be
    mid, size = np.array([(xs[0] + xs[-1]) / 2, (ys[0] + ys[-1]) / 2]), max(xs[-1] - xs[0], ys[-1] - ys[0]) / 2
    lines, want = [], []
    for i, y in enumerate(t.ys):
        for j, x in enumerate(t.xs):
            u, v = (x + (cols[j][i] if cols[j] is not None else 0) - mid[0]) / size, (y + (rows[i][j] if rows[i] is not None else 0) - mid[1]) / size
            for known, to, k in ((cols[j] is not None, (xs[j] - mid[0]) / size, 0), (rows[i] is not None, (ys[i] - mid[1]) / size, 3)):
                row = np.zeros(8)
                row[k:k + 3], row[6:] = (u, v, 1), (-u * to, -v * to)
                lines.append(row * (1.0 if known else 0.05))
                want.append(to * (1.0 if known else 0.05))
    m = np.append(np.linalg.lstsq(np.array(lines), np.array(want), rcond=None)[0], 1).reshape(3, 3)
    corners = np.array([(-1.0, -1), (1, -1), (1, 1), (-1, 1)]) * (np.array([xs[-1] - xs[0], ys[-1] - ys[0]]) / 2 / size)
    to = np.concatenate([corners, np.ones((4, 1))], 1) @ m.T
    to = to[:, :2] / to[:, 2:]
    moved = float(np.abs(to - corners).max()) * size
    if moved > 3 * reach:
        return False
    if moved > (0.4 if t.turn else 1.5):
        quads = [QPolygonF([QPointF(*(q * size + mid)) for q in quad]) for quad in (corners, to)]
        more = QTransform.quadToQuad(*quads)
        more = more if isinstance(more, QTransform) else more[1]
        t.turn = t.turn * more if t.turn else more
    t.xs, t.ys = xs, ys
    for c in t.cells:
        c.rect = type(c.rect)(xs[c.col], ys[c.row], xs[c.col + c.cols], ys[c.row + c.rows])
    return moved > 0.4


def grids(g: np.ndarray, dpi: float) -> list:
    """Ruled tables in a picture. Each of them is level and upright: its `turn` is the transform that
    leads there from the picture, or None when nothing had to move."""
    from . import tables
    flat, tall = rules(g, dpi)
    near = max(2.5, dpi * 0.025)

    def search(turn, flat, tall):
        lines = [[], []]
        for side, group in enumerate((flat, tall)):
            for p, q, s, e in group:
                a, b = (QPointF(s, p), QPointF(e, q)) if side == 0 else (QPointF(p, s), QPointF(q, e))
                if turn:
                    a, b = turn.map(a), turn.map(b)
                a, b = (a.x(), a.y()), (b.x(), b.y())
                lines[side].append(((a[1] + b[1]) / 2, a[0], b[0]) if side == 0 else ((a[0] + b[0]) / 2, a[1], b[1]))
        hs, vs = tables.join(lines[0], near, 9 * near, 3 * near), tables.join(lines[1], near, 5 * near, 3 * near)
        found = tables.find(hs, vs, near * 1.4, near * 3)
        for t in found:
            t.turn = turn
        return found
    def size(t):
        """How many cells it has. A line that leans can pass for two, with a sliver between them."""
        return sum(min(c.rect.width, c.rect.height) > 3 * near for c in t.cells) if t else 0
    every = search(None, flat, tall)
    turn = unbend(flat, tall, g.shape[1], g.shape[0])
    if turn:
        every += search(turn, flat, tall)
    # Every table leans in its own way in a photograph: its own lines tell how.
    out = []
    for t in sorted(every, key=lambda t: -size(t)):
        def around(t, x, y):
            return home(t)(t.xs[0] - x, t.ys[0] - y, t.xs[-1] + x, t.ys[-1] + y)
        r = around(t, 3 * near, 3 * near)
        if any(abs(r & around(o, 0, 0)) > 0.3 * abs(r) for o in out):
            continue
        for more in (0, 1.3):       # once it is level, rows that were missed at its ends fall into place
            wide, high = (3 * near + more * max(b - a for a, b in zip(v, v[1:])) for v in (t.xs, t.ys))
            r = around(t, min(wide, 0.3 * (t.xs[-1] - t.xs[0])), high)
            mine = ([x for x in flat if r.y0 < (x[0] + x[1]) / 2 < r.y1 and r.x0 < (x[2] + x[3]) / 2 < r.x1],
                    [x for x in tall if r.x0 < (x[0] + x[1]) / 2 < r.x1 and r.y0 < (x[2] + x[3]) / 2 < r.y1])
            turn = t.turn if more else unbend(*mine, g.shape[1], g.shape[0])
            if turn or t.turn:
                new = max(search(turn, *mine), key=size, default=None)
                if new and size(new) >= size(t):
                    t = new
        if any(c.rows * c.cols > 1 for c in t.cells):
            tables.divide(t, _faint(upright_gray(g, t.turn), dpi))
        for reach in (0.045, 0.025):
            if not _settle(t, g, reach * dpi):
                break
        out.append(t)
    return sorted(out, key=lambda t: (home(t)(*t.rect).y0, t.xs[0]))
