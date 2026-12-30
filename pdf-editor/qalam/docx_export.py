"""Editable Word export: text, style and direction, page by page."""
from __future__ import annotations

import io
import re

from docx import Document as Docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from . import pagetext

_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _flag(parent, tag, val=None):
    e = OxmlElement(tag)
    if val is not None:
        e.set(qn("w:val"), str(val))
    parent.append(e)


def _run(par, text, ln, style):
    run = par.add_run(_BAD.sub("", text))
    run.font.size = Pt(max(1, round(style.size * 2) / 2))
    run.font.name = style.family
    run.font.color.rgb = RGBColor(*(int(c * 255) for c in style.color))
    pr = run._element.get_or_add_rPr()
    fonts = pr.find(qn("w:rFonts"))
    fonts.set(qn("w:cs"), style.family)
    if style.bold:
        run.font.bold = run.font.cs_bold = True
    if style.italic:
        run.font.italic = run.font.cs_italic = True
    _flag(pr, "w:szCs", max(2, round(style.size * 2)))
    if ln.rtl:
        run.font.rtl = True


def _table(out, doc, n: int, table, lines: list):
    """A ruled table becomes a Word table: same columns, same merged cells."""
    inside = doc.lines_in(lines, table.rect)
    rtl = sum(ln.rtl for ln in inside) * 2 > len(inside)
    rows, cols = len(table.ys) - 1, len(table.xs) - 1
    made = out.add_table(rows, cols)
    made.style, made.autofit, made.alignment = "Table Grid", False, WD_TABLE_ALIGNMENT.CENTER
    if rtl:     # the first column on the right
        _flag(made._tbl.tblPr, "w:bidiVisual")
    wide = [b - a for a, b in zip(table.xs, table.xs[1:])]
    for i, v in enumerate(wide[::-1] if rtl else wide):
        for cell in made.columns[i].cells:
            cell.width = Pt(v)
    for c in table.cells:
        first = cols - c.col - c.cols if rtl else c.col
        cell = made.cell(c.row, first)
        if c.rows > 1 or c.cols > 1:
            cell = cell.merge(made.cell(c.row + c.rows - 1, first + c.cols - 1))
        text = doc.lines_in(inside, c.rect)
        par = cell.paragraphs[0]
        if not text:
            continue
        style, _ = doc.cell_look(n, table, c, lines)
        if text[0].rtl:
            _flag(par._element.get_or_add_pPr(), "w:bidi")
        if style.align == "center":
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _run(par, " ".join(ln.text for ln in pagetext.reading_order(text)), text[0], style)


def _rows(lines: list) -> list:
    """[(lines, side by side?)]. Phrases that share a row on the paper share a paragraph, with tabs between them."""
    beside = {id(a) for i, a in enumerate(lines) for b in lines[:i] + lines[i + 1:] if pagetext.same_row(a, b)}
    out = [(p, False) for p in pagetext.paragraphs([ln for ln in lines if id(ln) not in beside])]
    row: list = []
    for ln in pagetext.reading_order([ln for ln in lines if id(ln) in beside]):
        if row and not pagetext.same_row(row[-1], ln):
            out.append((row, True))
            row = []
        row.append(ln)
    return out + ([(row, True)] if row else [])


def _pictures(all_of: list) -> list:
    """A scan in layers counts as one picture: the first of them, which is given out with the others in it."""
    layers = [im for im in all_of if im["layer"]]
    return [im for im in all_of if not im["layer"] or im is layers[0]]


def export(doc, pages: list, path: str):
    out = Docx()
    sec = out.sections[0]
    w, h = doc.size(pages[0])
    sec.page_width, sec.page_height = Pt(w), Pt(h)
    sec.left_margin = sec.right_margin = Pt(min(50, w / 8))
    sec.top_margin = sec.bottom_margin = Pt(min(50, h / 8))
    room = w - 2 * min(50, w / 8)
    for k, n in enumerate(pages):
        lines = doc.lines(n)
        w, h = doc.size(n)
        tables = [t for t in doc.tables(n) if t.grid and max(abs(c.rect) for c in t.cells) < 0.4 * w * h and doc.lines_in(lines, t.rect)]
        kept = {id(ln) for t in tables for ln in doc.lines_in(lines, t.rect)}
        items = [(p[0][0].rect.y0, "text", p) for p in _rows([ln for ln in lines if id(ln) not in kept])]
        items += [(t.rect.y0, "table", t) for t in tables]
        scanned = any(ln.hidden for ln in lines)
        if not scanned:      # with OCR text the picture of the page is not wanted
            items += [(im["rect"].y0, "image", im) for im in _pictures(doc.images(n))]
        items.sort(key=lambda t: t[0])
        for _, kind, it in items:
            if kind == "table":
                _table(out, doc, n, it, lines)
                out.add_paragraph().paragraph_format.space_after = Pt(2)
                continue
            par = out.add_paragraph()
            par.paragraph_format.space_after = Pt(4)
            if kind == "image":
                try:
                    data = doc.seen_image(n, it)
                    par.add_run().add_picture(io.BytesIO(data), width=Pt(min(room, it["rect"].width)))
                except Exception:   # an exotic picture must not stop the export
                    par._element.getparent().remove(par._element)
                continue
            it, row = it
            first = it[0]
            if first.rtl:
                _flag(par._element.get_or_add_pPr(), "w:bidi")
            mid = sum((ln.rect.x0 + ln.rect.x1) / 2 for ln in it) / len(it)
            wide = max(ln.rect.width for ln in it)
            if abs(mid - doc.size(n)[0] / 2) < 6 and wide < 0.6 * doc.size(n)[0]:
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for i, ln in enumerate(it if row else it[:1]):
                _run(par, ("\t" if i else "") + ln.text if row else " ".join(x.text for x in it), ln, doc.style_of(ln))
        if k + 1 < len(pages):
            out.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    out.save(path)
