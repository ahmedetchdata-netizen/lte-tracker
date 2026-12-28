"""Editable Word export: text, style and direction, page by page."""
from __future__ import annotations

import io
import re

from docx import Document as Docx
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


def export(doc, pages: list, path: str):
    out = Docx()
    sec = out.sections[0]
    w, h = doc.size(pages[0])
    sec.page_width, sec.page_height = Pt(w), Pt(h)
    sec.left_margin = sec.right_margin = Pt(min(50, w / 8))
    sec.top_margin = sec.bottom_margin = Pt(min(50, h / 8))
    room = w - 2 * min(50, w / 8)
    for k, n in enumerate(pages):
        items = [(p[0].rect.y0, "text", p) for p in pagetext.paragraphs(doc.lines(n))]
        scanned = any(ln.hidden for _, _, p in items for ln in p)
        if not scanned:      # with OCR text the picture of the page is not wanted
            items += [(im["rect"].y0, "image", im) for im in doc.images(n)]
        items.sort(key=lambda t: t[0])
        for _, kind, it in items:
            par = out.add_paragraph()
            par.paragraph_format.space_after = Pt(4)
            if kind == "image":
                try:
                    data = doc.image_bytes(it["xref"])[0]
                    par.add_run().add_picture(io.BytesIO(data), width=Pt(min(room, it["rect"].width)))
                except Exception:   # an exotic picture must not stop the export
                    par._element.getparent().remove(par._element)
                continue
            first = it[0]
            if first.rtl:
                _flag(par._element.get_or_add_pPr(), "w:bidi")
            mid = sum((ln.rect.x0 + ln.rect.x1) / 2 for ln in it) / len(it)
            wide = max(ln.rect.width for ln in it)
            if abs(mid - doc.size(n)[0] / 2) < 6 and wide < 0.6 * doc.size(n)[0]:
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _run(par, " ".join(ln.text for ln in it), first, doc.style_of(first))
        if k + 1 < len(pages):
            out.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    out.save(path)
