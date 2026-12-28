"""Small local helpers that look at a document and offer something useful."""
from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

from . import pagetext

_DIGITS = {0x0660 + i: str(i) for i in range(10)} | {0x06F0 + i: str(i) for i in range(10)}


def _luhn(s: str) -> bool:
    d = [int(c) for c in s if c.isdigit()]
    return 13 <= len(d) <= 19 and len(set(d)) > 1 and \
        sum(x if i % 2 == 0 else (x * 2 - 9 if x > 4 else x * 2) for i, x in enumerate(reversed(d))) % 10 == 0


def _egypt_id(s: str) -> bool:
    return s[0] in "23" and 1 <= int(s[3:5]) <= 12 and 1 <= int(s[5:7]) <= 31


KINDS = [   # key, pattern, extra check; earlier kinds win over later ones
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), None),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"), None),
    ("id", re.compile(r"(?<!\d)\d{14}(?!\d)"), _egypt_id),
    ("phone", re.compile(r"(?<!\d)(?:(?:\+|00)20[ -]?1|01)[0125](?:[ -]?\d){8}(?!\d)|(?<![\d+])\+\d{1,3}(?:[ -]?\d){7,12}(?!\d)"), None),
    ("card", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"), _luhn),
]


@dataclass
class Finding:
    kind: str
    page: int
    text: str
    rects: list


def sensitive(lines: list, page: int) -> list:
    out = []
    for ln in lines:
        text = ln.text.translate(_DIGITS)
        taken: list = []
        for kind, pat, check in KINDS:
            for m in pat.finditer(text):
                if any(m.start() < b and a < m.end() for a, b in taken) or check and not check(m.group()):
                    continue
                taken.append(m.span())
                out.append(Finding(kind, page, ln.text[m.start():m.end()], pagetext.merge_spots(ln.spots[m.start():m.end()])))
    return out


def scanned(page: pymupdf.Page) -> bool:
    """A page that is only a picture: no real text, one large image."""
    if any(t.get("type") != 3 and len(t["chars"]) > 3 for t in page.get_texttrace()):
        return False
    area = abs(page.rect)
    return any(abs(pymupdf.Rect(i["bbox"]) & page.rect) > 0.45 * area for i in page.get_image_info())


def blank(page: pymupdf.Page) -> bool:
    if page.get_text().strip() or page.first_annot or page.first_widget:
        return False
    px = page.get_pixmap(dpi=30, colorspace=pymupdf.csGRAY, alpha=False)
    w, s = px.width, px.samples
    # scanner edges are often dark: look at the inside only
    mx, my = max(1, w // 14), max(1, px.height // 14)
    inner = b"".join(s[y * px.stride + mx:y * px.stride + w - mx] for y in range(my, px.height - my))
    if not inner:
        return True
    top = sorted(inner)[int(len(inner) * 0.9)]
    return sum(v < top - 28 for v in inner) < len(inner) * 0.0008


def as_table(lines: list, clip: pymupdf.Rect) -> list:
    """Rows and columns of the text inside a rectangle, first column first (right for Arabic)."""
    picked = []
    for ln in lines:
        if not ln.editable or not ln.rect.intersects(clip):
            continue
        idx = [i for i, r in enumerate(ln.spots) if (r.tl + r.br) / 2 in clip]
        if idx:
            t = ln.text[idx[0]:idx[-1] + 1].strip()
            if t:
                sp = [ln.spots[i] for i in idx]
                picked.append((ln.row, min(r.x0 for r in sp), max(r.x1 for r in sp), t, ln.size, ln.rtl))
    if not picked:
        return []
    picked.sort()
    rows: list = []
    for it in picked:
        if rows and it[0] - rows[-1][-1][0] < 0.55 * it[4]:
            rows[-1].append(it)
        else:
            rows.append([it])
    # columns: merge the horizontal extents of all cells
    cols: list = []
    full = max(p[2] for p in picked) - min(p[1] for p in picked)
    for _, x0, x1, *_ in sorted(picked, key=lambda p: p[1]):
        if x1 - x0 > 0.7 * full and any(len(r) > 1 for r in rows):
            continue      # a title spanning the table
        if cols and x0 < cols[-1][1] - 1:
            cols[-1][1] = max(cols[-1][1], x1)
        else:
            cols.append([x0, x1])
    if not cols:
        cols = [[min(p[1] for p in picked), max(p[2] for p in picked)]]
    if sum(p[5] for p in picked) * 2 >= len(picked):
        cols.reverse()
    out = []
    for r in rows:
        cells = [""] * len(cols)
        for _, x0, x1, t, *_ in r:
            k = max(range(len(cols)), key=lambda i: min(x1, cols[i][1]) - max(x0, cols[i][0]))
            cells[k] = (cells[k] + " " + t).strip()
        out.append(cells)
    return out
