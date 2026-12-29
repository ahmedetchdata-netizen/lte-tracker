"""Finds ruled tables: which lines on the page make a grid, and what its cells are."""
from __future__ import annotations

from dataclasses import dataclass, field

import pymupdf

THIN = 3.0      # a filled strip up to this thick is a line
NEAR = 2.5      # lines this close to each other touch


@dataclass
class Cell:
    rect: pymupdf.Rect
    row: int
    col: int
    rows: int = 1
    cols: int = 1


@dataclass
class Table:
    xs: list
    ys: list
    cells: list = field(default_factory=list)
    lean: float = 0.0       # how much higher one end of a row is than the other, in a scan
    level: "Table | None" = None        # the same table made level and upright, and
    move: object = None                 # the transform that leads there from the page
    turn: object = None                 # the same in the pixels of the picture it was found in
    lines: tuple = ()                   # (horizontal, vertical, how near is on a line): what the cells were made of

    @property
    def rect(self):
        return pymupdf.Rect(self.xs[0], self.ys[0], self.xs[-1], self.ys[-1])

    @property
    def grid(self) -> bool:
        """More than a single box around some text."""
        return len(self.cells) > 1

    def cell_at(self, pt):
        return next((c for c in self.cells if pt in c.rect), None)

    def row_cells(self, row: int) -> list:
        return sorted((c for c in self.cells if c.row <= row < c.row + c.rows), key=lambda c: c.col)


def join(parts: list, near: float, reach: float, shortest: float) -> list:
    """Pieces of the same line, dashes included, become one: [(position, start, end)]."""
    rows: list = []
    for at, a, b in sorted(parts):
        if rows and at - rows[-1][-1][0] <= near:
            rows[-1].append((at, a, b))
        else:
            rows.append([(at, a, b)])
    out = []
    for row in rows:
        run: list = []
        for at, a, b in sorted(row, key=lambda t: t[1]):
            if run and a - run[2] <= reach:
                run[2] = max(run[2], b)
            else:
                if run and run[2] - run[1] >= shortest:
                    out.append(tuple(run))
                run = [at, a, b]
        if run and run[2] - run[1] >= shortest:
            out.append(tuple(run))
    return out


def page_rules(page: pymupdf.Page) -> tuple:
    """Straight lines drawn on the page: horizontal [(y, x0, x1)], vertical [(x, y0, y1)]."""
    flat, tall, clips = [], [], []
    paper = page.rect

    def box(r, seen):
        r = pymupdf.Rect(r).normalize()
        if r.height <= THIN < r.width:
            r.x0, r.x1 = max(r.x0, seen.x0), min(r.x1, seen.x1)
            y = (r.y0 + r.y1) / 2
            if r.x1 > r.x0 and seen.y0 - 1 <= y <= seen.y1 + 1:
                flat.append((y, r.x0, r.x1))
            return True
        if r.width <= THIN < r.height:
            r.y0, r.y1 = max(r.y0, seen.y0), min(r.y1, seen.y1)
            x = (r.x0 + r.x1) / 2
            if r.y1 > r.y0 and seen.x0 - 1 <= x <= seen.x1 + 1:
                tall.append((x, r.y0, r.y1))
            return True
        return False

    def edges(r, seen):
        for e in ((r.x0, r.y0, r.x1, r.y0), (r.x0, r.y1, r.x1, r.y1), (r.x0, r.y0, r.x0, r.y1), (r.x1, r.y0, r.x1, r.y1)):
            box(e, seen)
    for d in page.get_cdrawings(extended=True):
        level = d.get("level", 0)
        while clips and clips[-1][0] >= level:
            clips.pop()
        if d["type"] == "clip":
            r = pymupdf.Rect(d["scissor"])
            clips.append((level, r & clips[-1][1] if clips else r & paper))
            continue
        if d["type"] == "group":
            continue
        seen = clips[-1][1] if clips else paper
        if seen.is_empty:
            continue
        whole = pymupdf.Rect(d["rect"])
        drawn = "s" in d["type"]
        fill = d.get("fill")
        tinted = fill is not None and min(fill) < 0.985 and "f" in d["type"]
        if whole.height <= THIN or whole.width <= THIN:
            box(whole, seen)
            continue
        for it in d["items"]:
            if it[0] == "l" and drawn:
                (ax, ay), (bx, by) = it[1], it[2]
                if min(abs(ax - bx), abs(ay - by)) < 0.6:
                    box((ax, ay, bx, by), seen)
            elif it[0] == "re":
                r = pymupdf.Rect(it[1]).normalize()
                if not box(r, seen) and (drawn or tinted) and r.height < paper.height * 0.95:
                    edges(r, seen)
        if tinted and len(d["items"]) == 1 and d["items"][0][0] == "qu":
            edges(whole, seen)
    return join(flat, 1, 3, 6), join(tall, 1, 3, 6)


def _steps(values: list, near: float) -> list:
    out: list = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= near:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def find(flat: list, tall: list, near: float = NEAR, short: float | None = None) -> list:
    """Tables made of these lines. Lines this near each other touch; `short`: this much may be
    missing at the ends of the horizontal ones."""
    short = short or near
    if not flat or not tall or len(flat) * len(tall) > 400_000:
        return []
    boss = list(range(len(flat) + len(tall)))

    def top(i):
        while boss[i] != i:
            boss[i] = boss[boss[i]]
            i = boss[i]
        return i
    for i, (y, x0, x1) in enumerate(flat):
        for j, (x, y0, y1) in enumerate(tall, len(flat)):
            if x0 - short <= x <= x1 + short and y0 - near <= y <= y1 + near:
                boss[top(i)] = top(j)
    sets: dict = {}
    for i in range(len(boss)):
        sets.setdefault(top(i), ([], []))[i >= len(flat)].append((flat + tall)[i])
    out = []
    for hs, vs in sets.values():
        hs, vs = _tied(hs, vs + (_open_sides(hs, vs, near) if len(hs) > 1 and vs else []), near, short)
        if not hs or not vs:
            continue
        ys, xs = _frame(hs, vs, near)
        more = _open_sides(hs, [v for v in vs if xs[0] - near <= v[0] <= xs[-1] + near], near)
        if more:
            vs = vs + more
            ys, xs = _frame(hs, vs, near)
        if len(xs) < 2 or len(ys) < 2 or len(xs) * len(ys) > 40_000:
            continue
        t = Table(xs, ys)
        t.lines = hs, vs, near
        t.cells = _cells(xs, ys, hs, vs, near)
        if t.cells:
            out.append(t)
    return sorted(out, key=lambda t: (t.ys[0], t.xs[0]))


def divide(table: Table, there) -> None:
    """Look again for borders inside merged cells: `there(upright, at, from, to)` tells if one is to be seen."""
    hs, vs, near = table.lines
    more: tuple = ([], [])
    for c in table.cells:
        for r in range(c.row, c.row + c.rows):
            for i in range(c.col, c.col + c.cols):
                y0, y1, x0, x1 = table.ys[r], table.ys[r + 1], table.xs[i], table.xs[i + 1]
                if r > c.row and there(False, y0, x0, x1):
                    more[0].append((y0, x0, x1))
                if i > c.col and there(True, x0, y0, y1):
                    more[1].append((x0, y0, y1))
    if more[0] or more[1]:
        table.lines = hs + more[0], vs + more[1], near
        table.cells = _cells(table.xs, table.ys, *table.lines)


def _frame(hs: list, vs: list, near: float) -> tuple:
    """Where the rows and columns meet: (ys, xs)."""
    ys, xs = _steps([h[0] for h in hs], near), _steps([v[0] for v in vs], near)
    # a frame runs along most of the table; a stray line beside it does not
    for lines, at, across in ((vs, xs, ys), (hs, ys, xs)):
        for end in (0, -1):
            while len(at) > 2 and (_along(lines, at[end], across[0], across[-1], near) < 0.4
                                   or abs(at[end] - at[1 if end == 0 else -2]) < 2 * near):
                at.pop(end)
    return ys, xs


def _open_sides(hs: list, vs: list, near: float) -> list:
    """Many tables have no outer line at the sides: there the level lines all end at the same place."""
    out = []
    if not vs:
        return out
    rows = [[h for h in hs if abs(h[0] - y) <= near] for y in _steps([h[0] for h in hs], near)]
    rows = [r for r in rows if r]
    y0, y1 = min(h[0] for h in hs), max(h[0] for h in hs)
    for ends, edge, way in (([min(h[1] for h in r) for r in rows], min(v[0] for v in vs), -1),
                            ([max(h[2] for h in r) for r in rows], max(v[0] for v in vs), 1)):
        far = sorted(e for e in ends if (e - edge) * way > 4 * near)
        if len(far) < 2 or len(far) < 0.6 * len(rows):
            continue
        at = far[len(far) // 2]
        if sum(abs(e - at) <= 3 * near for e in far) >= 0.6 * len(rows):
            out.append((at, y0, y1))
    return out


def _tied(hs: list, vs: list, near: float, short: float) -> tuple:
    """Drop lines that do not lead from one crossing to another, such as an underline or a tall letter."""
    while True:
        def ties(line, others, mine, theirs):
            p, s, e = line
            return len(_steps([o[0] for o in others if o[1] - theirs <= p <= o[2] + theirs and s - mine <= o[0] <= e + mine], near)) > 1
        h2 = [h for h in hs if ties(h, vs, short, near)]
        v2 = [v for v in vs if ties(v, h2, near, short)]
        if len(h2) == len(hs) and len(v2) == len(vs):
            return hs, vs
        hs, vs = h2, v2


def _along(lines: list, at: float, a: float, b: float, near: float) -> float:
    """How much of the way from a to b has a line at this place."""
    parts = sorted((max(a, s), min(b, e)) for p, s, e in lines if abs(p - at) <= near + 0.5 and s < b and e > a)
    got, end = 0.0, a
    for s, e in parts:
        got += max(0.0, e - max(s, end))
        end = max(end, e)
    return got / max(b - a, 0.01)


def _cells(xs, ys, hs, vs, near) -> list:
    def wall(lines, at, a, b):
        return _along(lines, at, a, b, near) >= 0.55
    nr, nc = len(ys) - 1, len(xs) - 1
    side = [[wall(vs, xs[c], ys[r], ys[r + 1]) for c in range(nc + 1)] for r in range(nr)]
    roof = [[wall(hs, ys[r], xs[c], xs[c + 1]) for c in range(nc)] for r in range(nr + 1)]
    for r in range(nr):         # the frame is whole, even where it is faint
        side[r][0] = side[r][nc] = True
    roof[0] = roof[nr] = [True] * nc
    seen, out = set(), []
    for r in range(nr):
        for c in range(nc):
            if (r, c) in seen:
                continue
            todo, part, closed = [(r, c)], {(r, c)}, True
            while todo:
                i, j = todo.pop()
                for open_, i2, j2 in ((not side[i][j], i, j - 1), (not side[i][j + 1], i, j + 1),
                                      (not roof[i][j], i - 1, j), (not roof[i + 1][j], i + 1, j)):
                    if not open_:
                        continue
                    if not (0 <= i2 < nr and 0 <= j2 < nc):
                        closed = False
                    elif (i2, j2) not in part:
                        part.add((i2, j2))
                        todo.append((i2, j2))
            seen |= part
            r0, r1 = min(i for i, _ in part), max(i for i, _ in part) + 1
            c0, c1 = min(j for _, j in part), max(j for _, j in part) + 1
            if closed and len(part) == (r1 - r0) * (c1 - c0):
                out.append(Cell(pymupdf.Rect(xs[c0], ys[r0], xs[c1], ys[r1]), r0, c0, r1 - r0, c1 - c0))
    return out
