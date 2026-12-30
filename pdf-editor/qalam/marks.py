"""Drawings, highlights and notes that lie on a page, when something is rubbed out or covered there."""
from __future__ import annotations

import re

import numpy as np
import pymupdf
from pymupdf import mupdf

from . import content

LEAVE = ("Popup", "Link", "Widget", "Redact")


def _numbers(pdf, xref: int, key: str) -> list:
    kind, v = pdf.xref_get_key(xref, key)
    return [float(x) for x in re.findall(r"[-+.\dEe]+", v)] if kind == "array" else []


def shown(annot, grid, window: tuple) -> np.ndarray:
    """Which pixels of a window a mark covers."""
    i0, j0, i1, j1 = window
    out = np.zeros((max(0, j1 - j0), max(0, i1 - i0)), bool)
    m, (ox, oy) = grid.zoomed(1)
    big = annot.rect * m
    if big.width * big.height > 60_000_000 or big.is_empty:
        return out
    px = annot.get_pixmap(matrix=m, colorspace=pymupdf.csGRAY, alpha=True)
    a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, 1:px.width * 2:2] > 40
    x, y = px.x - ox - i0, px.y - oy - j0
    a = a[max(0, -y):, max(0, -x):][:max(0, out.shape[0] - max(0, y)), :max(0, out.shape[1] - max(0, x))]
    out[max(0, y):max(0, y) + a.shape[0], max(0, x):max(0, x) + a.shape[1]] = a
    return out


def _under(page, stroke) -> list:
    """The marks that show where a stroke goes: [(annotation, the part of the stroke that is on it)]."""
    window = stroke.bounds
    area, gone, out = stroke.grid.rect(*window), None, []
    for a in page.annots() or ():
        if a.type[1] in LEAVE or (a.rect & area).is_empty:
            continue
        if gone is None:
            gone = stroke.mask(window)
        on = shown(a, stroke.grid, window) & gone
        if on.any():
            out.append((a, float(on.sum()) / max(1, int(gone.sum()))))
    return out


def draw_in(page, annot) -> bool:
    """Make a mark a part of the page, with the look it has."""
    pdf, xref = page.parent, annot.xref
    kind, ref = pdf.xref_get_key(xref, "AP/N")
    if kind != "xref":
        return False
    form = int(ref.split()[0])
    box, rect = _numbers(pdf, form, "BBox"), _numbers(pdf, xref, "Rect")
    if len(box) != 4 or len(rect) != 4 or not pdf.xref_is_stream(form):
        return False
    m = _numbers(pdf, form, "Matrix")
    turned = pymupdf.Rect(box).normalize() * pymupdf.Matrix(*(m if len(m) == 6 else (1, 0, 0, 1, 0, 0)))
    rect = pymupdf.Rect(rect).normalize()
    sx, sy = rect.width / max(1e-6, turned.width), rect.height / max(1e-6, turned.height)
    to = sx, 0, 0, sy, rect.x0 - sx * turned.x0, rect.y0 - sy * turned.y0
    pdf.xref_set_key(form, "Type", "/XObject")
    pdf.xref_set_key(form, "Subtype", "/Form")
    names = content.Names(pdf, page.xref)
    name = names.add("XObject", mupdf.pdf_new_indirect(names.raw, form, 0))
    before = page.read_contents()
    content._write(page, b"q\n" + before + b"\nQ\nq " + b" ".join(map(content._num, to)) + b" cm /" + name.encode() + b" Do Q\n")
    page.delete_annot(annot)
    return True


def sink(page, stroke, every=False):
    """Draw the marks under a stroke into the page, so that a part of them can go. A highlight stays above, unless `every`."""
    while True:     # a page forgets its marks when one of them goes
        for a, _ in _under(page, stroke):
            if a.type[1] == "Text" or a.type[1] == "Highlight" and not every:
                continue
            if draw_in(page, a):
                break
        else:
            return


def clear(page, stroke, nothing: bool):
    """Remove the notes a stroke hit, and a highlight if there was nothing else to rub out."""
    while True:
        for a, much in _under(page, stroke):
            if a.type[1] == "Text" or a.type[1] == "Highlight" and nothing and much > 0.6:
                page.delete_annot(a)
                break
        else:
            return
