"""Tells digits apart by their shape.

Tesseract guesses from context, and a code such as QX1W40721 has none: on a photo it takes
3 for 2 and 8 for E. Comparing each digit with drawings of 0 to 9 settles those.
"""
from __future__ import annotations

import re
from functools import lru_cache

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .paths import resource
from .scan import _box, gray, to_png

W, H = 20, 28
LOOKALIKE = "OoQDCcIil|!SsZzBEeGgbqAaTt€&?$"


def fit(a: np.ndarray):
    """Ink (0 to 1) of one character -> (the same in a standard box, its width to height ratio)."""
    ys, xs = np.flatnonzero(a.max(axis=1) > 0.35), np.flatnonzero(a.max(axis=0) > 0.35)
    if not len(ys) or not len(xs):
        return None
    a = a[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    img = QImage.fromData(to_png((1 - a) * 255)).scaled(W, H, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    b = np.pad(1 - gray(img) / 255, 2)
    return _box(_box(b, 1, 0), 1, 1), a.shape[1] / a.shape[0]


@lru_cache(1)
def _known():
    f = np.load(resource("digits.npz"))
    s = f["shapes"].astype(np.float32).reshape(len(f["names"]), -1)
    s -= s.mean(axis=1, keepdims=True)
    return s / np.linalg.norm(s, axis=1, keepdims=True), f["ratios"], f["names"]


def likeness(a: np.ndarray) -> np.ndarray:
    """How much one character looks like each of 0 to 9; 1 is the same."""
    got = fit(a)
    if not got:
        return np.zeros(10)
    shapes, ratios, names = _known()
    b = got[0].reshape(-1).astype(np.float32)
    b = b - b.mean()
    score = shapes @ b / max(1e-6, float(np.linalg.norm(b))) - 0.35 * np.abs(np.log(got[1] / ratios))
    return np.array([score[names == d].max() for d in range(10)])


def _letters(ink: np.ndarray) -> list:
    """Characters of one line, left to right, without dots and commas."""
    on = np.concatenate([[0], ((ink > 0.45).sum(axis=0) > 0).astype(np.int8), [0]])
    d = np.diff(on)
    parts = [ink[:, a:b] for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1))]
    high = [np.ptp(np.flatnonzero((p > 0.45).any(axis=1))) + 1 for p in parts]
    return [p for p, h in zip(parts, high) if h > 0.6 * max(high)] if parts else []


def tail(views: list, n: int) -> str | None:
    """The last n characters of a code that is known to end with n digits, or None if they do not look it."""
    votes = [[likeness(p) for p in parts[-n:]] for parts in map(_letters, views) if len(parts) > n]
    if not votes:
        return None
    mean = np.mean(votes, axis=0)
    return "".join(str(int(m.argmax())) for m in mean) if mean.max(axis=1).min() > 0.6 else None


def check(text: str, views: list, sure: float) -> str:
    """Correct the digits at the end of a code or number. `views` are pictures (ink 0 to 1) of
    the same cell, prepared in different ways; `sure` is Tesseract's confidence, 0 to 100."""
    if re.search(r"[^\x21-\x7e€]", text) or not re.search(r"\d", text):
        return text
    # how much of the end can be digits
    k = len(text)
    while k and (text[k - 1].isdigit() or text[k - 1] in LOOKALIKE or text[k - 1] in ".,:/%()+-"):
        k -= 1
    head, tail = text[:k], text[k:]
    first = re.search(r"\d", tail)
    if head and first is None:
        return text
    votes: list = []
    for v in views:
        parts = _letters(v)
        run = []
        for p in reversed(parts):
            like = likeness(p)
            if like.max() < 0.63:
                break
            run.append(like)
        votes.append(run)
    votes = [r for r in votes if r]
    if not votes:
        return text
    n = max(set(map(len, votes)), key=list(map(len, votes)).count)
    votes = [r for r in votes if len(r) == n]
    mean = [np.mean([r[i] for r in votes], axis=0) for i in reversed(range(n))]
    out = "".join(str(int(m.argmax())) for m in mean)
    lead = [float(m.max() - np.partition(m, -2)[-2]) for m in mean]
    if min(m.max() for m in mean) < 0.66 or sure > 90 and min(m.max() + x for m, x in zip(mean, lead)) < 0.95:
        return text
    slots = [i for i, c in enumerate(tail) if c.isdigit() or c in LOOKALIKE]
    if head or re.search("[A-Za-z]", tail):
        if n < 2 or not n - 1 <= sum(c.isdigit() or c in LOOKALIKE for c in tail) <= n + 2 or re.search(r"[.,:/%()+-]", tail):
            return text
        # letters that look like digits belong to the word before them: QXB|40721
        extra = tail[:max(0, len(slots) - n)]
        return head + "".join(c for c in extra if c.isalpha()) + out
    if len(slots) != n:
        return text
    t = list(tail)
    for i, d in zip(slots, out):
        t[i] = d
    return "".join(t)
