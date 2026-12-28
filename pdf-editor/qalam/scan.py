"""Picture clean-up for scans, photographed pages and signatures."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, Qt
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


def for_ocr(a: np.ndarray) -> tuple:
    """Level the light and the lines for recognition: (png, angle, original size)."""
    g = luminance(a.astype(np.float32))
    h, w = g.shape
    ang = skew_angle(g)
    if abs(ang) < 0.3:
        ang = 0.0
    dark = uneven(g)
    if dark:
        g = np.clip(g * (255.0 / np.clip(_paper(g), 40, 255)), 0, 255)
    img = QImage.fromData(to_png(g))
    if ang:
        turned = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied).transformed(
            QTransform().rotate(-ang), Qt.TransformationMode.SmoothTransformation)
        from PySide6.QtGui import QPainter
        img = QImage(turned.size(), QImage.Format.Format_RGB32)
        img.fill(0xFFFFFFFF if dark else int(0xFF000000 | int(np.percentile(g, 90)) * 0x010101))
        p = QPainter(img)
        p.drawImage(0, 0, turned)
        p.end()
    return image_bytes(img, "PNG", 90), ang, (w, h)      # 90: barely compressed, much faster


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
    result.width, result.height, result.angle = w, h, ang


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


def lift_ink(data: bytes, core: tuple, ang: float = 0.0) -> tuple | None:
    """Separate a line of scanned words from its paper.

    `core` is the box of the line in pixels, tilted by `ang` around its centre.
    Returns (cover, ink, colour): `cover` is clean paper to put over the words,
    `ink` the words alone on a transparent ground, `colour` their colour.
    """
    a = to_array(data)[..., :3].astype(np.float32)
    h, w = a.shape[:2]
    g = luminance(a)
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
    rows = np.bincount(np.clip((v + h).astype(int), 0, 2 * h)[ink & across], minlength=2 * h + 1)
    top, bottom = int(h - half * 0.55), int(h + half * 0.55)
    while top > h - half * 1.5 and rows[top - 1] > 0:
        top -= 1
    while bottom < h + half * 1.5 and rows[bottom + 1] > 0:
        bottom += 1
    zone = across & (v + h >= top - 1) & (v + h <= bottom + 2)
    words = ink & zone
    if words.sum() < 8:
        return None
    clean = ~_spread(ink, 4)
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
    rng = np.random.default_rng(0)
    fill = ground + _soften(rng.normal(0, min(grain, 12) * 1.6, (h, w)))[..., None]
    soft = _soften(_soften(_spread(words, 6))) * 255
    cover = np.dstack([np.clip(fill, 0, 255), soft])
    colour = np.median(a[words & (g < np.percentile(g[words], 35))], axis=0)
    depth = np.clip((ground.mean(-1) - a.mean(-1)) / max(20.0, float(np.mean(ground.mean(-1)[words])) - float(colour.mean())), 0, 1)
    only = np.dstack([np.broadcast_to(colour, a.shape), depth * _soften(_spread(words, 2)) * 255])
    return to_png(cover), to_png(only), tuple(float(c) / 255 for c in colour)
