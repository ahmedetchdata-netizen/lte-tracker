"""Where everything goes when a row or a column of a table is added, taken away or resized.

Written for one axis, "along": x for columns, y for rows. The other one is "across".
"""
from __future__ import annotations

import numpy as np

from .content import Job
from .tables import THIN

TOL = 2.2       # this close to a border is on it


class Axis:
    """The borders along one axis, before and after.

    start[i] and end[i]: the new place of border i for what begins there and for what ends there. They
    differ only where a strip is added. new: the place of the added strip, a likeness of strip `src`.
    gone: the strip taken away."""

    def __init__(self, old, start, end, new=None, src=None, at=None, gone=None):
        self.old, self.start, self.end = list(old), list(start), list(end)
        self.new, self.src, self.at, self.gone = new, src, at, gone
        self.n = len(self.old) - 1
        self.near = min(TOL, 0.3 * min(b - a for a, b in zip(self.old, self.old[1:])))

    @staticmethod
    def _lay(old, sizes, far):
        """Borders of strips of these sizes. far: the last border stays, not the first."""
        xs = [0.0]
        for s in sizes:
            xs.append(xs[-1] + s)
        move = old[-1] - xs[-1] if far else old[0]
        return [x + move for x in xs]

    @classmethod
    def added(cls, old, sizes, src, after, size, far=False):
        b = src + 1 if after else src
        xs = cls._lay(old, [*sizes[:b], size, *sizes[b:]], far)
        return cls(old, [xs[i] if i < b else xs[i + 1] for i in range(len(old))],
                   [xs[i] if i <= b else xs[i + 1] for i in range(len(old))], (xs[b], xs[b + 1]), src, b)

    @classmethod
    def removed(cls, old, r, far=False, shares=None):
        """shares: what every other strip gets of its room; without them it goes to nobody."""
        sizes = [b - a for a, b in zip(old, old[1:])]
        if shares:
            total = sum(v for i, v in enumerate(shares) if i != r)
            sizes = [w if i == r or not total else w + sizes[r] * shares[i] / total for i, w in enumerate(sizes)]
        xs = cls._lay(old, sizes[:r] + sizes[r + 1:], far)
        go = [xs[i] if i <= r else xs[i - 1] for i in range(len(old))]
        return cls(old, go, go, gone=r)

    @classmethod
    def resized(cls, old, sizes, far=False):
        xs = cls._lay(old, sizes, far)
        return cls(old, xs, xs)

    @property
    def first(self):
        return min(self.start[0], self.end[0])

    @property
    def last(self):
        return max(self.start[-1], self.end[-1])

    def on(self, v):
        """The border at v, or None."""
        i = min(range(self.n + 1), key=lambda j: abs(self.old[j] - v))
        return i if abs(self.old[i] - v) <= self.near else None

    def strip(self, v):
        return max(0, min(self.n - 1, int(np.searchsorted(self.old, v, "right")) - 1))

    def span(self, i, j):
        """The new place of what reached from border i to border j, or None if it goes."""
        if self.gone is not None and (i, j) == (self.gone, self.gone + 1):
            return None
        if i == 0 and j == self.n and self.n > 1:
            return self.first, self.last
        return self.start[i], self.end[j]

    def follow(self, v, ends=False):
        """The new place of any point."""
        i = self.on(v)
        if i is not None:
            return (self.end if ends else self.start)[i] + v - self.old[i]
        if v < self.old[0]:
            return self.first + v - self.old[0]
        if v > self.old[-1]:
            return self.last + v - self.old[-1]
        s = self.strip(v)
        if s == self.gone:
            return self.start[s]
        return min(self.start[s] + v - self.old[s], self.end[s + 1])


class Plan:
    """Everything on the page, not only borders.

    ink: cell index → the part of the cell that is written on, along. hold: nothing inside the cells moves.
    below: (from, until, by, low, high): what lies outside the table between `from` and `until`, and between
    `low` and `high` across, moves by `by`."""

    def __init__(self, table, along: Axis, x: bool, ink: dict, hold=False, below=None, complete=()):
        self.table, self.along, self.x, self.ink, self.below = table, along, x, ink, below
        self.across = list(table.ys if x else table.xs)
        self.spans = [(c.col, c.col + c.cols) if x else (c.row, c.row + c.rows) for c in table.cells]
        self.sides = ["left" if hold else s for s in self._sides()]
        self.places = [along.span(*s) for s in self.spans]
        # Beside an outer border a new one looks like those inside, if there is one all the way across.
        self.inner = None
        if along.at in (0, along.n):
            i = along.src + 1 if along.at == along.src else along.src
            if 0 < i < along.n and i in complete:
                self.inner = i
        # Taking a strip away brings its two borders together: one is enough, the outer one if there is one.
        self.spare = None
        r = along.gone
        if r is not None and along.n > 1 and r in complete and r + 1 in complete:
            self.spare = r if r + 1 == along.n else r + 1

    def _sides(self) -> list:
        """Which side of its cell each text keeps to: that of its column, unless its place says otherwise."""
        out: list = ["left"] * len(self.spans)
        gaps = {i: (a - self.along.old[self.spans[i][0]], self.along.old[self.spans[i][1]] - b) for i, (a, b) in self.ink.items()}
        for span in set(self.spans):
            mine = [i for i in gaps if self.spans[i] == span]
            body = [i for i in mine if (self.table.cells[i].row if self.x else self.table.cells[i].col) > 0]
            common = None
            if len(body) > 1:
                kinds = {"left": [gaps[i][0] for i in body], "right": [gaps[i][1] for i in body],
                         "center": [(gaps[i][0] - gaps[i][1]) / 2 for i in body]}
                full = np.array([sum(gaps[i]) for i in body])
                best = (0, 0.0)
                for kind, v in kinds.items():
                    same = np.abs(np.array(v) - np.median(v)) < 1.5
                    # cells filled alike say nothing: whichever side they keep to, they look the same
                    score = int(same.sum()), float(np.ptp(full[same])) if same.any() else 0.0
                    if score > best and score[0] > 1 and score[1] > 3:
                        best, common, level = score, kind, float(np.median(v))
            for i in mine:
                a, b = gaps[i]
                if common and abs({"left": a, "right": b, "center": (a - b) / 2}[common] - level) < 1.5:
                    out[i] = common
                elif abs(a - b) < max(2.0, 0.06 * (self.along.old[span[1]] - self.along.old[span[0]])) and (min(a, b) > 5 or not self.x):
                    out[i] = "center"
                else:
                    out[i] = "left" if a <= b + 1 else "right"
        return out

    def shift(self, i: int):
        """How far the contents of cell i move, or None if they go."""
        if self.places[i] is None:
            return None
        a, b = (new - self.along.old[j] for new, j in zip(self.places[i], self.spans[i]))
        return {"left": a, "right": b, "center": (a + b) / 2}[self.sides[i]]

    def cell(self, a, c):
        """Index of the cell at a point, or None."""
        for i, x in enumerate(self.table.cells):
            r = x.rect
            if (r.x0 <= a <= r.x1 and r.y0 <= c <= r.y1) if self.x else (r.y0 <= a <= r.y1 and r.x0 <= c <= r.x1):
                return i
        return None

    def _under(self, v):
        if self.below and self.below[0] < v < self.below[1]:
            return v + self.below[2]
        return v

    def move(self, a, c):
        """How far something small at this point moves; None if it goes."""
        o = self.along.old
        if self.across[0] - 1 <= c <= self.across[-1] + 1 and o[0] - 1 <= a <= o[-1] + 1:
            i = self.cell(a, c)
            return self.along.follow(a) - a if i is None else self.shift(i)
        if self.below and self.below[3] <= c <= self.below[4]:
            return self._under(a) - a
        return 0.0

    def boxes(self, box: tuple):
        """The new places of a line, a fill or a picture; None if it stays as it is."""
        a0, c0, a1, c1 = box if self.x else (box[1], box[0], box[3], box[2])
        new = self._boxes(a0, a1, c0, c1)
        if new is None or len(new) == 1 and abs(new[0][0] - a0) + abs(new[0][1] - a1) < 0.005:
            return None
        out = []
        for p, q, *part in new:
            lo, hi = part or (c0, c1)
            out.append((p, lo, q, hi) if self.x else (lo, p, hi, q))
        return out

    def window(self, box: tuple) -> tuple:
        """A window that shows the whole table now shows all of it afterwards."""
        a0, c0, a1, c1 = box if self.x else (box[1], box[0], box[3], box[2])
        ax = self.along
        if a0 <= ax.old[0] + 1 and a1 >= ax.old[-1] - 1 and c0 <= self.across[0] + 1 and c1 >= self.across[-1] - 1:
            last = max(ax.last, self.below[1] + self.below[2]) if self.below and a1 >= self.below[1] - 1 else ax.last
            a0, a1 = min(a0, ax.first - 3), max(a1, last + 3)
            return (a0, c0, a1, c1) if self.x else (c0, a0, c1, a1)
        return box

    def _boxes(self, a0, a1, c0, c1):
        ax, o = self.along, self.along.old
        if c0 < self.across[0] - 3 or c1 > self.across[-1] + 3 or a0 < o[0] - 3 or a1 > o[-1] + 3:
            if self.below and c0 >= self.below[3] - 3 and c1 <= self.below[4] + 3 and a1 > self.below[0]:
                return [(self._under(a0), self._under(a1))]
            return None
        i, j = ax.on(a0), ax.on(a1)
        mid, level = (a0 + a1) / 2, (c0 + c1) / 2
        along = c1 - c0 <= THIN and min(abs(level - c) for c in self.across) <= TOL       # on a border of the other axis
        if i is not None and i == j and not (along and a1 - a0 > c1 - c0):        # a border that runs across
            if i == self.spare or ax.gone == 0 == ax.n - 1:
                return []
            d0, d1 = a0 - o[i], a1 - o[i]
            spots = [ax.start[i]]
            if ax.new:
                if i == ax.at:
                    spots = list(ax.new)
                    if i in (0, ax.n):
                        inside, spots = spots.pop(1 if i == 0 else 0), spots
                        if self.inner is None:
                            return [(spots[0] + d0, spots[0] + d1)] + [(inside + d0, inside + d1, *part) for part in self._split(c0, c1)]
                elif i == self.inner:
                    spots.append(ax.new[1] if ax.at == 0 else ax.new[0])
            return [(s + d0, s + d1) for s in spots]
        if i is not None and j is not None:
            d0, d1 = a0 - o[i], a1 - o[j]
            to = ax.span(i, j)
            out = [] if to is None else [(to[0] + d0, to[1] + d1)]
            if ax.new and i <= ax.src < j and not (out[0][0] <= ax.new[0] + TOL and out[0][1] >= ax.new[1] - TOL):
                # what began beside its border begins on the new one: that may be thinner, and a slit would show
                out.append((ax.new[0] + (d0 if i == ax.src and not 0 < d0 < 1.4 else 0),
                            ax.new[1] + (d1 if j == ax.src + 1 and not -1.4 < d1 < 0 else 0)))
            return out
        s = ax.strip(mid)
        if along:       # a dash of that border, or a part of it
            if ax.strip(a0 + 0.1) != ax.strip(a1 - 0.1):
                out = [(ax.follow(a0), ax.follow(a1, True))]
                if ax.new and a0 < o[ax.src] + TOL and a1 > o[ax.src + 1] - TOL and out[0][1] < ax.new[1] - TOL:
                    out.append(ax.new)
                return out
            lows = ([] if s == ax.gone else [(ax.start[s], ax.end[s + 1])]) + ([ax.new] if ax.new and s == ax.src else [])
            # the last dash of a narrower strip reaches its border
            return [(lo + a0 - o[s], hi if lo + a1 - o[s] > hi - TOL else lo + a1 - o[s]) for lo, hi in lows if lo + a0 - o[s] < hi]
        k = self.cell(mid, level)
        if k is None:
            return [(ax.follow(a0), ax.follow(a1, True))]
        if self.places[k] is None:
            return []
        b0, b1 = (o[v] for v in self.spans[k])
        r = self.table.cells[k].rect
        tall = r.height if self.x else r.width
        if a1 - a0 > 0.75 * (b1 - b0) and c1 - c0 > 0.6 * tall and k not in self.ink:       # a fill that leaves a gap at the border
            p, q = self.places[k]
            out = [(p + a0 - b0, q + a1 - b1)]
            if ax.new and self.spans[k] == (ax.src, ax.src + 1):
                out.append((ax.new[0] + a0 - b0, ax.new[1] + a1 - b1))
            return out
        d = self.shift(k)
        return [(a0 + d, a1 + d)]

    def _split(self, c0, c1) -> list:
        """The parts of c0..c1 where the added strip has cells of its own: a heading over the whole table grows over it."""
        ax, out = self.along, []
        for lo, hi in zip(self.across, self.across[1:]):
            k = self.cell((ax.old[ax.src] + ax.old[ax.src + 1]) / 2, (lo + hi) / 2)
            to = self.places[k] if k is not None else None
            if to and to[0] <= ax.new[0] + TOL and to[1] >= ax.new[1] - TOL:
                continue
            a, b = c0 if lo == self.across[0] else max(c0, lo), c1 if hi == self.across[-1] else min(c1, hi)
            if b - a <= min(TOL, 0.4 * (c1 - c0)):
                continue
            if out and out[-1][1] >= a - 0.01:
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
        return out

    def points(self, pts: list, box: tuple):
        """The same for a curved or slanting shape: None, [] or its points."""
        a0, c0, a1, c1 = box if self.x else (box[1], box[0], box[3], box[2])
        o, k = self.along.old, None
        inside = c0 >= self.across[0] - 3 and c1 <= self.across[-1] + 3 and a0 >= o[0] - 3 and a1 <= o[-1] + 3
        if inside:
            k = self.cell((a0 + a1) / 2, (c0 + c1) / 2)
            if k is not None and a0 >= o[self.spans[k][0]] - TOL and a1 <= o[self.spans[k][1]] + TOL:
                d = self.shift(k)
                if d is None:
                    return []

                def go(v):
                    return v + d
            else:
                def go(v):
                    return self.along.follow(v, v > (a0 + a1) / 2)
        elif self.below and c0 >= self.below[3] - 3 and c1 <= self.below[4] + 3:
            go = self._under
        else:
            return None
        return [(go(x), y) if self.x else (x, go(y)) for x, y in pts]


class Redraw(Job):
    """Carries out a plan on what a page draws."""

    def __init__(self, plan: Plan):
        self.plan = plan

    def shape(self, shape, paint, clip):
        if shape.box:
            new = self.plan.boxes(shape.box)
            if clip and new is None:
                wide = self.plan.window(shape.box)
                return None if wide == shape.box else [wide]
            return new
        if shape.lines and paint in (b"S", b"s"):
            new, out = [], []
            for (ax, ay), (bx, by) in shape.lines:
                box = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
                got = self.plan.boxes(box)
                new.append(got)
                out += [box] if got is None else got
            return None if all(g is None for g in new) else out
        if not shape.points:
            return None
        pts = self.plan.points(shape.points, shape.bounds)
        return None if pts is None else [pts] if pts else []

    def picture(self, box):
        return self.plan.boxes(box)

    def frame(self, box):
        new = [self.plan.window(box), *(self.plan.boxes(box) or [])]
        return min(b[0] for b in new), min(b[1] for b in new), max(b[2] for b in new), max(b[3] for b in new)


# ---------------------------------------------------------------- the same in a picture

def _swing(a: int, b: int, n: int) -> np.ndarray:
    """n columns taken from a..b, there and back again."""
    if b <= a:
        a, b = min(a, b), min(a, b) + 1
    way = np.concatenate([np.arange(a, b), np.arange(b - 1, a - 1, -1)])
    return np.resize(way, n)


def _fit(a0: int, a1: int, size: int, ink, side: str, m: int) -> np.ndarray:
    """Which column of a cell a0..a1 to show at each place of a cell `size` wide: only bare paper is cut or repeated."""
    idx, d = np.arange(a0, a1), size - (a1 - a0)
    if not d:
        return idx
    lo, hi = a0 + m, max(a0 + m + 1, a1 - m)
    gaps = [(lo, hi)] if ink is None else [(lo, max(lo, int(ink[0]) - 1)), (min(hi, int(np.ceil(ink[1])) + 2), hi)]
    share = [d] if ink is None else {"left": [0, d], "right": [d, 0]}.get(side, [d // 2, d - d // 2])
    if d < 0 and len(gaps) == 2:        # what one gap cannot give comes from the other
        over = [max(0, -s - (g[1] - g[0])) for s, g in zip(share, gaps)]
        share = [share[0] + over[0] - over[1], share[1] + over[1] - over[0]]
    for (g0, g1), s in reversed(list(zip(gaps, share))):
        mid = (g0 + g1) // 2 - a0
        if s < 0:
            at = max(0, mid + s // 2)
            idx = np.delete(idx, slice(at, at - s))
        elif s:
            idx = np.insert(idx, mid, _swing(g0, g1, s))
    return idx if len(idx) == size else np.resize(idx, size)


def _even(grain: np.ndarray) -> np.ndarray:
    """Grain without its wide patches of colour: repeated, they would show."""
    h, w = (max(1, v // 24) for v in grain.shape[:2])
    ys, xs = np.array_split(np.arange(grain.shape[0]), h), np.array_split(np.arange(grain.shape[1]), w)
    mean = np.stack([np.stack([np.median(grain[y[0]:y[-1] + 1, x[0]:x[-1] + 1], axis=(0, 1)) for x in xs]) for y in ys])
    at = [np.array([(v[0] + v[-1]) / 2 for v in vs]) for vs in (ys, xs)]
    wide = np.empty(grain.shape, np.float32)
    for c in range(grain.shape[2]):
        rows = np.stack([np.interp(np.arange(grain.shape[1]), at[1], r) for r in mean[..., c]])
        wide[..., c] = np.stack([np.interp(np.arange(grain.shape[0]), at[0], v) for v in rows.T], 1)
    return grain - wide


def refill(seen: np.ndarray, bare: np.ndarray, m: int):
    """A cell with its words taken out (`bare`; `seen` is it before): in a photograph their shadow stays behind.
    The paper beside them takes their place, in the light that belongs there."""
    high, wide = bare.shape[:2]
    was = np.flatnonzero((np.abs(bare.astype(np.int16) - seen) > 2).any(axis=(0, 2)))
    if not len(was) or high < 6:
        return
    lo, hi = max(0, was[0] - m), min(wide, was[-1] + 1 + m)
    a, b = (0, lo) if lo >= wide - hi else (hi, wide)
    if b - a < 8 * m:       # too little to take after: it would show as a pattern
        return
    light, rest = _light([x for x in ((0, 0, bare[:, :lo]), (0, hi, bare[:, hi:])) if x[2].shape[1] >= 3], (0, lo, high, hi - lo), (0, a, high, b - a))
    grain = _even(bare[:, a:b].astype(np.float32) - rest)
    fill = light + grain[:, _swing(0, b - a, hi - lo)]
    # both ends join on to what is there
    ends, near = [], 3 * m
    for part, own in ((bare[:, max(0, lo - near):lo], fill[:, :near]), (bare[:, hi:hi + near], fill[:, -near:])):
        ends.append(np.clip(np.median(part, axis=(0, 1)) - np.median(own, axis=(0, 1)), -12, 12) if part.shape[1] > m else None)
    if ends[0] is None or ends[1] is None:
        ends = [e if e is not None else next((x for x in ends if x is not None), np.zeros(3)) for e in ends]
    way = np.linspace(0, 1, hi - lo, dtype=np.float32)[None, :, None]
    bare[:, lo:hi] = np.clip(fill + ends[0] * (1 - way) + ends[1] * way, 0, 255).astype(np.uint8)


class Shade:
    """The light on a photographed table: how bright bare paper is anywhere on it."""

    def __init__(self, coef, mid, size):
        self.coef, self.mid, self.size = coef, mid, size

    @staticmethod
    def _powers(v, mid, size):
        u = (np.asarray(v, np.float32) - mid) / size
        return np.stack([np.ones_like(u), u, u * u, u * u * u])

    @classmethod
    def of(cls, seen, down: tuple, right: tuple):
        """None where the light is even, as in a scan. `down`, `right`: where the table begins and ends."""
        n, far = 8, 60
        y0, y1 = max(0, down[0] - far), min(seen.shape[0], down[1] + far)
        x0, x1 = max(0, right[0] - far), min(seen.shape[1], right[1] + far)
        h, w = (y1 - y0) // n, (x1 - x0) // n
        if min(h, w) < 6:
            return None
        v = np.median(seen[y0:y0 + h * n, x0:x0 + w * n].reshape(h, n, w, n, 3).transpose(0, 2, 1, 3, 4).reshape(h, w, n * n, 3), axis=2)
        v = np.log(np.maximum(v, 4.0)).reshape(-1, 3).astype(np.float32)
        g = v.mean(axis=1)
        yy, xx = (a.ravel() for a in np.mgrid[0:h, 0:w])
        mid, size = ((y0 + y1) / 2, (x0 + x1) / 2), ((y1 - y0) / 2, (x1 - x0) / 2)
        a, b = cls._powers(y0 + (yy + 0.5) * n, mid[0], size[0]), cls._powers(x0 + (xx + 0.5) * n, mid[1], size[1])
        good, coef = g > np.median(g) - 0.05, np.zeros((4, 4, 3), np.float32)
        for most in (1, 1, 2, 2, 3, 3):
            pairs = [(i, j) for i in range(4) for j in range(4) if i + j <= most]
            t = np.stack([a[i] * b[j] for i, j in pairs], 1)
            if good.sum() < 4 * len(pairs):
                return None
            k = np.linalg.lstsq(t[good], v[good], rcond=None)[0]
            off = np.abs(v - t @ k).max(axis=1)
            good = off < np.clip(3 * float(np.median(off[good])), 0.02, 0.08)
        for (i, j), row in zip(pairs, k):
            coef[i, j] = row
        light = (t @ k)[good].mean(axis=1)
        if good.mean() < 0.25 or np.percentile(light, 98) - np.percentile(light, 2) < 0.04:
            return None
        return cls(coef, mid, size)

    def at(self, c, a) -> np.ndarray:
        p, q = self._powers(c, self.mid[0], self.size[0]), self._powers(a, self.mid[1], self.size[1])
        return np.exp(np.einsum("ic,ijk,ja->cak", p, self.coef, q, optimize=True)).astype(np.float32)

    def moved(self, px, c, was, now) -> np.ndarray:
        if (was == now).all():
            return px
        return np.clip(px * np.clip(self.at(c, now) / self.at(c, was), 0.5, 2.0) + 0.5, 0, 255).astype(np.uint8)

    def paper(self, seen, c, a, old, across) -> np.ndarray:
        """Bare paper for these rows and columns, with the grain of the cleanest piece there is around the table."""
        m, best = 6, None
        places = [(across[i] + m, across[i + 1] - m, old[j] + m, old[j + 1] - m) for i in range(len(across) - 1) for j in range(len(old) - 1)]
        places += [(across[0], across[-1], old[-1] + m, old[-1] + 60), (across[0], across[-1], old[0] - 60, old[0] - m),
                   (across[0] - 60, across[0] - m, old[0], old[-1]), (across[-1] + m, across[-1] + 60, old[0], old[-1])]
        for c0, c1, a0, a1 in places:
            c0, a0, c1, a1 = max(0, c0), max(0, a0), min(seen.shape[0], c1), min(seen.shape[1], a1)
            step = max(24, (a1 - a0) // 3)      # a cell has its words in the middle: look at parts of it
            for s in range(a0, a1 - 23, step):
                e = min(a1, s + step)
                if c1 - c0 < 16 or e - s < 16:
                    continue
                rest = seen[c0:c1, s:e] / self.at(np.arange(c0, c1), np.arange(s, e)) - 1
                bad = float(np.percentile(np.abs(rest).max(axis=2), 99.7)) + abs(float(np.median(rest)))
                bad += 3 * float(np.abs(rest.mean(axis=1) - np.median(rest, axis=(0, 1))).max())        # a line in it
                # small pieces repeat visibly
                bad *= 1 + 40 / min(rest.shape[:2])
                if best is None or bad < best[0]:
                    best = bad, rest - np.median(rest, axis=(0, 1))
        light = self.at(c, a)
        if best is None or best[0] > 0.5:
            return np.clip(light, 0, 255).astype(np.uint8)
        grain = _even(best[1])
        grain[(np.abs(grain) > max(0.04, 4 * float(np.median(np.abs(grain))))).any(axis=2)] = 0      # not what is written there
        grain = grain[_swing(0, len(grain), len(c))][:, _swing(0, grain.shape[1], len(a))]
        return np.clip(light * (1 + grain), 0, 255).astype(np.uint8)


def compose(seen: np.ndarray, bare: np.ndarray, plan: Plan, k: float) -> tuple:
    """-> (x, y, pixels, which of them are new) to lay over a scan. seen: the page at k pixels a point; bare: with the row or column
    that is copied wiped clean. The borders of the plan lie on whole pixels."""
    if not plan.x:
        seen, bare = seen.transpose(1, 0, 2), bare.transpose(1, 0, 2)
    ax, m = plan.along, max(2, round(2.6 * k))
    high, wide = seen.shape[:2]

    def px(v):
        return int(round(v * k))
    old, across = [px(v) for v in ax.old], [px(v) for v in plan.across]
    first, last = px(ax.first), px(ax.last)
    a_lo, a_hi = min(first, old[0]) - m, max(last, old[-1]) + m
    c_lo, c_hi = across[0] - m, across[-1] + m
    if plan.below:
        _, until, by, low, up = plan.below
        until, by = px(until), px(by)
        a_hi, c_lo, c_hi = max(a_hi, until + by), min(c_lo, px(low)), max(c_hi, px(up))
    a_lo, a_hi, c_lo, c_hi = max(0, a_lo), min(wide, a_hi), max(0, c_lo), min(high, c_hi)
    out = seen[c_lo:c_hi, a_lo:a_hi].copy()
    fresh = np.zeros(out.shape[:2], bool)
    shade = Shade.of(seen, (across[0], across[-1]), (min(first, old[0]), max(last, old[-1])))

    def lay(c0, c1, at, idx, src=seen):
        c0, c1 = max(c0, c_lo), min(c1, c_hi)
        keep = (at + np.arange(len(idx)) >= a_lo) & (at + np.arange(len(idx)) < a_hi)
        if c1 > c0 and keep.any():
            at0 = at + int(np.argmax(keep)) - a_lo
            put = src[c0:c1][:, np.clip(idx[keep], 0, wide - 1)]
            if shade:       # what moves in a photograph comes into another light
                put = shade.moved(put, np.arange(c0, c1), np.clip(idx[keep], 0, wide - 1), at0 + a_lo + np.arange(int(keep.sum())))
            out[c0 - c_lo:c1 - c_lo, at0:at0 + int(keep.sum())] = put
            fresh[c0 - c_lo:c1 - c_lo, at0:at0 + int(keep.sum())] = src is not seen or idx[keep] != at0 + a_lo + np.arange(int(keep.sum()))

    def clear(a0, a1):
        """Bare paper where the table was: the grain beside it, and its light."""
        c0, c1, m2 = max(c_lo, across[0] - m), min(c_hi, across[-1] + m), 6 * m
        a0, a1 = max(a_lo, a0), min(a_hi, a1)
        if a1 - a0 < 1:
            return
        if shade:
            out[c0 - c_lo:c1 - c_lo, a0 - a_lo:a1 - a_lo] = shade.paper(seen, np.arange(c0, c1), np.arange(a0, a1), old, across)
            fresh[c0 - c_lo:c1 - c_lo, a0 - a_lo:a1 - a_lo] = True
            return
        beside = seen[c0:c1, a1:min(wide, a1 + max(m2, a1 - a0))] if a1 >= old[-1] else seen[c0:c1, max(0, a0 - max(m2, a1 - a0)):a0]
        base = a1 if a1 >= old[-1] else max(0, a0 - max(m2, a1 - a0))
        around = [(c0, base, beside), (max(0, c0 - m2), a0, seen[max(0, c0 - m2):c0, a0:a1]), (c1, a0, seen[c1:c1 + m2, a0:a1])]
        light, rest = _light([x for x in around if x[2].size], (c0, a0, c1 - c0, a1 - a0), (c0, base, *beside.shape[:2]))
        if beside.shape[1] < m:
            fill = light
        else:
            grain = beside.astype(np.float32) - rest
            grain[(np.abs(grain) > max(12.0, 4 * float(np.median(np.abs(grain))))).any(axis=2)] = 0      # not what is written there
            fill = light + grain[:, _swing(0, grain.shape[1], a1 - a0)]
        out[c0 - c_lo:c1 - c_lo, a0 - a_lo:a1 - a_lo] = np.clip(fill, 0, 255).astype(np.uint8)
        fresh[c0 - c_lo:c1 - c_lo, a0 - a_lo:a1 - a_lo] = True
    if plan.below:      # what stands under the table goes down, and bare paper takes its place
        top = old[-1] + m
        lay(c_lo, c_hi, top + by, np.arange(top, until))
        lay(c_lo, c_hi, top, _swing(until, until + by, by))
    if last < old[-1]:
        clear(last + m, old[-1] + m)
    if first > old[0]:
        clear(old[0] - m, first - m)
    if last <= first:
        clear(old[0] - m, old[-1] + m)
        return _patch(out, fresh, a_lo, c_lo, plan.x)
    for r in range(len(across) - 1):
        c0, c1 = across[r] - (m if r == 0 else 0), across[r + 1] + (m if r == len(across) - 2 else 0)
        mid = (plan.across[r] + plan.across[r + 1]) / 2
        lay(c0, c1, first - m, np.arange(old[0] - m, old[0]))
        lay(c0, c1, last, np.arange(old[-1], old[-1] + m))
        i = 0
        while i < ax.n:
            n = plan.cell((ax.old[i] + ax.old[i + 1]) / 2, mid)
            span, to = (plan.spans[n], plan.places[n]) if n is not None else ((i, i + 1), ax.span(i, i + 1))
            if to:
                ink = [v * k for v in plan.ink[n]] if n in plan.ink else None
                lay(c0, c1, px(to[0]), _fit(old[span[0]], old[span[1]], px(to[1]) - px(to[0]), ink, plan.sides[n] if n is not None else "left", m))
            if ax.new and span[0] <= ax.src < span[1] and not (to[0] <= ax.new[0] + 0.1 and to[1] >= ax.new[1] - 0.1):
                a, b = old[ax.src], old[ax.src + 1]
                lay(c0, c1, px(ax.new[0]), _fit(a, b, px(ax.new[1]) - px(ax.new[0]), None, "left", m), bare)
            i = max(i + 1, span[1])
    return _patch(out, fresh, a_lo, c_lo, plan.x)


def _patch(out, fresh, a, c, x: bool) -> tuple:
    return (a, c, out, fresh) if x else (c, a, out.transpose(1, 0, 2), fresh.T)


def _light(around: list, *wanted) -> list:
    """The brightness of the paper in the boxes `wanted` (row, column, height, width), judged by the pictures around
    them: [(row, column, pixels)]. It changes evenly, and what is written there does not count."""
    at, v = [], []
    for y, x, px in around:
        yy, xx = np.mgrid[0:px.shape[0]:3, 0:px.shape[1]:3]
        at.append(np.stack([yy.ravel() + y, xx.ravel() + x], 1))
        v.append(px[::3, ::3].reshape(-1, 3).astype(np.float32))
    at, v = np.concatenate(at).astype(np.float32), np.concatenate(v)
    mid = at.mean(axis=0)

    def terms(p):
        q = (p - mid) / 1000
        return np.concatenate([np.ones((len(q), 1), np.float32), q], 1)
    good = np.abs(v - np.median(v, axis=0)).max(axis=1) < 40
    k = np.zeros((3, 3), np.float32)
    for _ in range(3):
        if good.sum() < 30:
            break
        k = np.linalg.lstsq(terms(at[good]), v[good], rcond=None)[0]
        off = np.abs(v - terms(at) @ k).max(axis=1)
        good = off < max(4.0, 3 * float(np.median(off[good])))
    out = []
    for y, x, h, w in wanted:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        out.append((terms(np.stack([yy.ravel() + y, xx.ravel() + x], 1)) @ k).reshape(h, w, 3))
    return out
