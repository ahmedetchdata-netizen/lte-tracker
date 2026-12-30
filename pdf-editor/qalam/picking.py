"""Choosing and rewriting text on the page, word by word and cell by cell.

A click takes the word under the pointer and nothing else; the little bar widens the choice to
the line, the paragraph or the table cell. What was not chosen keeps its exact place.
"""
from __future__ import annotations

import html

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage

from . import pagetext, smart, ui
from .textengine import is_rtl
from .ui import L


class Picking:
    """Part of Canvas."""

    # ------------------------------------------------------------ what is where

    def tables(self, n) -> list:
        return self._get(n, "tables", lambda: [t for t in self.doc.tables(n) if t.grid])

    def _cell_at(self, n, pt):
        """(table, cell) at a point. The frame around a page is no cell."""
        w, h = self.doc.size(n)
        found = [(t, t.cell_at(pt)) for t in self.tables(n)]
        # a table may stand in a box, or in a cell of another
        return min(((t, c) for t, c in found if c and abs(c.rect) < 0.4 * w * h), key=lambda x: abs(x[1].rect), default=None)

    def _cell_of(self, n, ln):
        return self._cell_at(n, pymupdf.Point((ln.rect.x0 + ln.rect.x1) / 2, ln.baseline - 0.3 * ln.size))

    @staticmethod
    def _word_at(ln, x) -> tuple:
        def far(w):
            r = pagetext.area(ln, *w)
            return max(r.x0 - x, x - r.x1, 0)
        return min(pagetext.words(ln), key=far, default=(0, len(ln.text)))

    @staticmethod
    def _index_at(ln, x) -> int:
        """Caret position in a line for a horizontal position."""
        best, at = 1e9, 0
        for i, r in enumerate(ln.spots):
            c = ln.text[i]
            left_first = not (pagetext.R.search(c) or (ln.rtl and not c.isalnum()))
            for edge, k in ((r.x0, i if left_first else i + 1), (r.x1, i + 1 if left_first else i)):
                if abs(edge - x) < best:
                    best, at = abs(edge - x), k
        return at

    # ------------------------------------------------------------ dragging over words

    def _start_text(self, n, pt):
        cell = self._cell_at(n, pt) if self.tool == "smart" else None
        lines = self.lines(n)
        ln = self._line_at(n, pt)
        if not ln:      # start from the nearest line, as every reader does
            near = self.doc.lines_in(lines, cell[1].rect) if cell else lines
            ln = min(near, key=lambda x: abs((x.rect.y0 + x.rect.y1) / 2 - pt.y) * 3 +
                     max(0, x.rect.x0 - pt.x, pt.x - x.rect.x1), default=None)
        at = self._index_at(ln, pt.x) if ln else 0
        self.drag = {"kind": "text", "page": n, "from": (ln, at, at) if ln else None, "cell": cell, "start": pt}

    def _extend_text(self, n, pt, letters=False):
        """Select from where the drag began up to here, in whole words unless `letters`."""
        d = self.drag
        n, start, cell = d["page"], d.get("from"), d.get("cell")
        now = self._cell_at(n, pt) if cell else None
        if cell and now and now[0] is cell[0] and now[1] is not cell[1]:
            self._pick_cells(n, cell[0], cell[1], now[1])
            return
        if not start:
            self.sel = None
            return
        lines = self.lines(n)
        if cell and now:
            lines = self.doc.lines_in(lines, cell[1].rect) or lines
        ln = self._line_at(n, pt, 0)
        if not ln or not any(ln is x for x in lines):
            same = [x for x in lines if min(x.rect.x1, start[0].rect.x1) > max(x.rect.x0, start[0].rect.x0)] or lines
            ln = min(same, key=lambda x: abs((x.rect.y0 + x.rect.y1) / 2 - pt.y) * 3 + max(0, x.rect.x0 - pt.x, pt.x - x.rect.x1))
        first, a0, b0 = start
        at = self._index_at(ln, pt.x)
        if first is ln:
            spans = [(ln, min(a0, at), max(b0, at))]
        else:
            order = pagetext.reading_order(lines)
            i, j = (next((k for k, x in enumerate(order) if x is y), 0) for y in (first, ln))
            x0, x1 = min(first.rect.x0, ln.rect.x0), max(first.rect.x1, ln.rect.x1)
            between = [(m, 0, len(m.text)) for m in order[min(i, j) + 1:max(i, j)]
                       if min(m.rect.x1, x1) - max(m.rect.x0, x0) > 0.5 * min(m.rect.width, x1 - x0)]
            if i < j:
                spans = [(first, a0, len(first.text)), *between, (ln, 0, at)]
            else:
                spans = [(ln, at, len(ln.text)), *between, (first, 0, b0)]
        if not letters:
            spans = [self._whole(*s) for s in spans]
        spans = [s for s in spans if s[2] > s[1]]
        self.sel = {"kind": "text", "page": n, "spans": spans, "from": start, "cell": cell} if spans else None

    @staticmethod
    def _whole(ln, a, b) -> tuple:
        hit = [w for w in pagetext.words(ln) if (w[0] < b and w[1] > a if b > a else w[0] < a < w[1])]
        return (ln, hit[0][0], hit[-1][1]) if hit else (ln, 0, 0)

    def _finish_text(self, d):
        if self.tool != "smart":        # the marker pens
            s, self.sel = self.sel, None
            if s and s["kind"] == "text":
                self._mark(s, self.tool, self.mark_color if self.tool == "highlight" else (0.8, 0.15, 0.1))
            return
        if self.sel and self.sel["kind"] in ("text", "cells"):
            self._show_bar()
            return
        # a plain click
        pt, n = d.get("start"), d["page"]
        if pt is None:
            return
        for k in self.links(n):
            if pt in k["rect"]:
                self._follow(k)
                return
        ln = d.get("line")
        if ln and ln.editable:
            self._pick(n, "word", ln, self._word_at(ln, pt.x))
        elif not ln and d.get("cell"):
            self._pick(n, "cell", None, None, d["cell"])

    # ------------------------------------------------------------ a word, its line, its paragraph, its cell

    def _pick(self, n, scope, ln, word, cell=None):
        cell = cell or (self._cell_of(n, ln) if ln else None)
        lines = [ln]
        if scope == "para":
            lines = next((q for q in self.paras(n) if any(x is ln for x in q)), [ln])
        elif scope == "cell":
            lines = pagetext.reading_order(self.doc.lines_in(self.lines(n), cell[1].rect))
        spans = [(ln, *word)] if scope == "word" else [(x, 0, len(x.text)) for x in lines]
        if scope == "cell":
            r = pymupdf.Rect(cell[1].rect)
        else:
            r = pymupdf.Rect(pagetext.area(*spans[0]))
            for s in spans[1:]:
                r |= pagetext.area(*s)
        self.sel = {"kind": "block", "scope": scope, "page": n, "line": ln, "word": word, "cell": cell, "spans": spans, "rect": r,
                    "from": (ln, *word) if ln else None}
        self._show_bar()
        self.viewport().update()

    def _pick_cells(self, n, table, a, b):
        r = a.rect | b.rect
        while True:     # merged cells pull their whole extent in
            cells = [c for c in table.cells if (c.rect & (r + (1, 1, -1, -1))).get_area() > 1]
            wide = pymupdf.Rect(r)
            for c in cells:
                wide |= c.rect
            if wide == r:
                break
            r = wide
        lines = self.doc.lines_in(self.lines(n), r)
        self.sel = {"kind": "cells", "page": n, "table": table, "cells": cells, "rect": r, "cell": (table, a), "from": None,
                    "spans": [(x, 0, len(x.text)) for x in pagetext.reading_order(lines)]}

    def _movable(self, s) -> bool:
        return s["kind"] == "block" and s["scope"] != "cell" and bool(s["spans"])

    def _text_bar(self, bar, s):
        """Buttons for a word and what it is part of."""
        n, scope, ln = s["page"], s["scope"], s["line"]
        names = {"word": L("عدّل الكلمة", "Edit word"), "line": L("عدّل السطر", "Edit line"), "para": L("عدّل الفقرة", "Edit paragraph"),
                 "cell": L("عدّل الخانة", "Edit cell") if s["spans"] else L("اكتب في الخانة", "Write in this cell")}
        bar.add("file-pen-line", names[scope] + L(" (دبل كليك أو Enter)", " (double-click or Enter)"), self.edit_selection, names[scope])
        wider = []
        if ln:
            wider.append(("word", L("كلمة", "Word")))
            if len(pagetext.words(ln)) > 1:
                wider.append(("line", L("السطر", "Line")))
            if not s["cell"] and len(next((q for q in self.paras(n) if any(x is ln for x in q)), [ln])) > 1:
                wider.append(("para", L("الفقرة", "Paragraph")))
            if s["cell"]:
                wider.append(("cell", L("الخانة", "Cell")))
        if len(wider) > 1:
            bar.sep()
            for name, text in wider:
                b = bar.add("", L("حدّد: ", "Select: ") + text,
                            lambda name=name: self._pick(n, name, ln, s["word"], s["cell"]), text, checkable=True)
                b.setChecked(name == scope)
        bar.sep()
        if s["spans"]:
            bar.add("copy", L("نسخ (Ctrl+C)", "Copy (Ctrl+C)"), self.copy)
            bar.add("trash-2", L("امسح الكلام (Del)", "Delete the text (Del)"), self.delete_selection)
        if s["cell"]:
            self._table_tools(bar, n, *s["cell"])

    TABLE_EDITS = (("row-add-below", "ضيف صف تحت", "Add a row below"), ("row-delete", "احذف الصف", "Delete this row"),
                   ("column-add-right", "ضيف عمود على اليمين", "Add a column on the right"),
                   ("column-add-left", "ضيف عمود على الشمال", "Add a column on the left"),
                   ("column-delete", "احذف العمود", "Delete this column"))

    def table_edit(self, what: str):
        """One of TABLE_EDITS, at the cell that is selected."""
        s = self.sel
        if not s or not s.get("cell"):
            self.message.emit(L("دوس في خانة من الجدول الأول", "Click a cell of the table first"))
            return
        n, (table, cell) = s["page"], s["cell"]
        if what == "row-add-below":
            self.add_row(n, table, cell)
        elif what == "row-delete":
            self.run(self._on_page(n), self.doc.delete_row, n, table, cell.row)
        elif what == "column-delete":
            self.run(self._on_page(n), self.doc.delete_column, n, table, cell.col)
        else:
            self.add_column(n, table, cell, what == "column-add-right")

    def _table_tools(self, bar, n, table, cell):
        bar.sep()
        for ic, ar, en in self.TABLE_EDITS:
            if ic == "column-add-right":
                bar.sep()
            bar.add(ic, L(ar, en), lambda ic=ic: self.table_edit(ic))
        bar.sep()
        bar.add("table", L("انسخ الجدول كله لـ Excel", "Copy the whole table for Excel"), lambda: self._copy_rows(
            self.doc.table_text(self.lines(n), table)))

    def _on_page(self, n):
        """Run an edit after the recognised text of a scan has become part of the page."""
        def go(action, *a, **k):
            with ui.busy(), self.doc.edit("table"):
                self._settle(n)
                return action(*a, **k)
        return go

    def add_row(self, n, table, cell):
        at = self._table_at(n, table)
        row = cell.row + cell.rows - 1
        if self.run(self._on_page(n), self.doc.add_row, n, table, row) is not None:
            self._open_cell(n, at, row + 1, cell.col, edit=False)

    def add_column(self, n, table, cell, right):
        at = self._table_at(n, table)
        col = cell.col + cell.cols - 1 if right else cell.col
        if self.run(self._on_page(n), self.doc.add_column, n, table, col, right) is not None:
            self._open_cell(n, at, cell.row, col + 1 if right else col, edit=False)

    def _table_at(self, n, table) -> int:
        return next((i for i, t in enumerate(self.tables(n)) if t is table), 0)

    def _open_cell(self, n, at, row, col, edit=True):
        found = self.tables(n)
        if at < len(found):
            c = next((c for c in found[at].cells if c.row <= row < c.row + c.rows and c.col <= col < c.col + c.cols), None)
            if c:
                self._pick(n, "cell", None, None, (found[at], c))
                if edit:
                    self.edit_selection()

    # ------------------------------------------------------------ clipboard, delete

    def selected_text(self) -> str:
        s = self.sel
        if not s or s["kind"] not in ("text", "block", "cells"):
            return ""
        if s["kind"] == "cells":
            return "\n".join("\t".join(r) for r in self.doc.table_text(self.lines(s["page"]), s["table"], s["cells"]))
        out, last = "", None
        for ln, a, b in s["spans"]:
            if last is not None:        # side by side on the paper: side by side in Excel and Word too
                out += "\t" if pagetext.same_row(last, ln) else "\n"
            out, last = out + ln.text[a:b], ln
        return out

    def copy(self):
        s = self.sel
        if not s:
            return
        if s["kind"] == "image":
            QGuiApplication.clipboard().setImage(QImage.fromData(self.doc.seen_image(s["page"], s["image"])))
        elif s["kind"] == "cells":
            self._copy_rows(self.doc.table_text(self.lines(s["page"]), s["table"], s["cells"]))
            return
        elif self.selected_text():
            QGuiApplication.clipboard().setText(self.selected_text())
        else:
            return
        self.message.emit(L("اتنسخ", "Copied"))

    def copy_table(self, n, r):
        """What is inside a rectangle, as rows: by its ruled lines if it has some, else by the gaps."""
        lines = self.lines(n)
        best = max(self.tables(n), key=lambda t: (t.rect & r).get_area(), default=None)
        if best and (best.rect & r).get_area() > 0.5 * min(best.rect.get_area(), r.get_area()):
            inside = [c for c in best.cells if (c.rect.tl + c.rect.br) / 2 in r]
            rows = self.doc.table_text(lines, best, inside or None)
        else:
            rows = smart.as_table(lines, r)
        if not any(any(row) for row in rows):
            self.message.emit(L("مفيش كلام مقروء في المكان ده", "No readable text there"))
            return
        self._copy_rows(rows)

    def _copy_rows(self, rows):
        rtl = any(pagetext.R.search(c) for row in rows for c in row)
        ui.to_clipboard("\n".join("\t".join(c) for c in rows), f"<table dir='{'rtl' if rtl else 'ltr'}' border=1>" + "".join(
            "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>" for row in rows) + "</table>")
        self.message.emit(L(f"الجدول اتنسخ: {len(rows)} صف × {len(rows[0])} عمود. الصقه في Excel", f"Table copied: {len(rows)} × {len(rows[0])}. Paste it into Excel"))

    def delete_selection(self):
        s = self.sel
        if not s:
            return
        n = s["page"]
        if s["kind"] == "image":
            self.run(self.doc.delete_image, n, s["image"])
        elif s["kind"] == "annot":
            self.run(self.doc.delete_annot, n, s["annot"]["xref"])
        elif s.get("spans"):
            def go():
                with self.doc.edit("delete text"):
                    self.doc.delete_words(n, self._real(n, s["spans"]))
            if self.run(go) and not any(ln.hidden for ln in self.doc.lines(n)):
                self._forget_live(n, None)      # that was the last of them: what was read before is not there any more

    def select_all(self):
        n = self.current
        ls = pagetext.reading_order(self.lines(n))
        if ls:
            self.clear_selection()
            self.sel = {"kind": "text", "page": n, "spans": [(ln, 0, len(ln.text)) for ln in ls], "from": (ls[0], 0, 0), "cell": None}
            self._show_bar()
            self.viewport().update()

    def _pick_key(self, e) -> bool:
        """Keys that act on a chosen word or cell."""
        s, k = self.sel, e.key()
        if not s or s["kind"] != "block":
            return False
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2):
            self.edit_selection()
            return True
        if s["scope"] == "cell" and s["cell"]:
            t, c = s["cell"]
            r = c.rect
            to = {Qt.Key.Key_Left: (r.x0 - 3, (r.y0 + r.y1) / 2), Qt.Key.Key_Right: (r.x1 + 3, (r.y0 + r.y1) / 2),
                  Qt.Key.Key_Up: ((r.x0 + r.x1) / 2, r.y0 - 3), Qt.Key.Key_Down: ((r.x0 + r.x1) / 2, r.y1 + 3)}.get(k)
            if to:
                other = t.cell_at(pymupdf.Point(to))
                if other:
                    self._pick(s["page"], "cell", None, None, (t, other))
                return True
        t = e.text()
        plain = not e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        if t and t.isprintable() and not t.isspace() and plain:     # typing replaces what is chosen
            self.edit_selection(t)
            return True
        return False

    # ------------------------------------------------------------ typing

    def edit_selection(self, text=None):
        s = self.sel
        if not s or s["kind"] != "block":
            return
        n = s["page"]
        if s["scope"] == "cell":
            self.edit_cell(n, *s["cell"], text)
        else:
            self._edit_spans(n, s["spans"], None, text)

    def edit_lines(self, n, lines, caret=None):
        """Open one line or one paragraph for typing."""
        self._edit_spans(n, [(ln, 0, len(ln.text)) for ln in lines], caret)

    def edit_word(self, n, ln, word):
        self._edit_spans(n, [(ln, *word)])

    def _edit_spans(self, n, spans, caret=None, typed=None):
        self._drop_bar()
        self.sel = None
        ln = spans[0][0]
        home = self._cell_of(n, ln)
        if home and not any(c.isalnum() for c in ln.text):
            style = self.doc.cell_look(n, *home, self.lines(n))[0]
        else:
            style = self.doc.word_style(*spans[0], n)
        r = pymupdf.Rect(pagetext.area(*spans[0]))
        for s in spans[1:]:
            r |= pagetext.area(*s)
        text = " ".join(x.text[a:b] for x, a, b in spans)
        single = len(spans) == 1
        self._open_editor(n, r, text if typed is None else typed, style, {"spans": spans, "text": text, "style": style, "cell": None},
                          None if single else r.width, is_rtl(text), caret, ln.rtl, choose=typed is None and caret is None and single)
        self.editor.single = single

    def edit_cell(self, n, table, cell, typed=None):
        self._drop_bar()
        self.sel = None
        lines = self.doc.lines_in(self.lines(n), cell.rect)
        style, pad = self.doc.cell_look(n, table, cell, self.lines(n))
        wide = cell.rect.width - 2 * pad
        text = ""
        for i, ln in enumerate(lines):
            text += ln.text
            if i + 1 < len(lines):      # broken because it was full, or on purpose?
                k = lines[i + 1].text.split(" ")[0]
                full = pagetext.same_row(ln, lines[i + 1]) or ln.rect.width + 0.25 * ln.size + pagetext.area(lines[i + 1], 0, len(k)).width > 0.97 * wide
                text += " " if full else "\n"
        r = cell.rect + (pad, 0, -pad, 0)
        if lines:
            r.y0 = lines[0].rect.y0
        else:
            r.y0 = (r.y0 + r.y1) / 2 - 0.7 * style.size
        rtl = is_rtl(text) if text else is_rtl(" ".join(x.text for x in self.doc.lines_in(self.lines(n), table.rect)))
        self._open_editor(n, r, text if typed is None else typed, style, {"spans": None, "text": text, "style": style, "cell": (table, cell)},
                          wide, rtl, None, rtl, choose=typed is None and bool(text))
        self.editor.single = self.editor.in_cell = True
        self.editor.setToolTip(L("Enter: تم، Shift+Enter: سطر جديد، Tab: الخانة اللي بعدها", "Enter: done, Shift+Enter: new line, Tab: next cell"))

    def _step_editor(self, way: int):
        """Tab: finish here and go on with the next word, or the next cell."""
        info = self.edit_info
        n = info["page"]
        if info.get("cell"):
            t, c = info["cell"]
            at = self._table_at(n, t)
            rtl = sum(x.rtl for x in self.doc.lines_in(self.lines(n), t.rect)) * 2 >= max(1, len(self.doc.lines_in(self.lines(n), t.rect)))
            order = sorted(t.cells, key=lambda x: (x.row, -x.col if rtl else x.col))
            i = next(i for i, x in enumerate(order) if x is c) + way
            self.commit_editor()
            if i >= len(order):         # past the last cell: another row, as in Word
                self.add_row(n, *(self.tables(n)[at], max(self.tables(n)[at].cells, key=lambda x: x.row + x.rows)))
                if self.sel:
                    first = min if not rtl else max
                    table = self.tables(n)[at]
                    self._open_cell(n, at, len(table.ys) - 2, first(x.col for x in table.cells))
            elif i >= 0:
                self._open_cell(n, at, order[i].row, order[i].col)
            return
        spans = info.get("spans")
        if not spans or len(spans) != 1:
            self.commit_editor()
            return
        ln, a, b = spans[0]
        order = [(x, *w) for x in pagetext.reading_order(self.lines(n)) if x.editable for w in pagetext.words(x)]
        i = next((i for i, (x, p, _) in enumerate(order) if x is ln and p >= a), 0) + way
        if way > 0:
            while i < len(order) and order[i][0] is ln and order[i][1] < b:
                i += 1
        goal = order[i] if 0 <= i < len(order) else None
        r = pagetext.area(*goal) if goal else None
        self.commit_editor()
        if r:
            pt = (r.tl + r.br) / 2
            line = self._line_at(n, pt)
            if line:
                self.edit_word(n, line, self._word_at(line, pt.x))

    # ------------------------------------------------------------ putting it on the page

    def _settle(self, n):
        """Make the recognised text of a scan part of the page, so that it moves along."""
        got = self.result(n)
        if got and not any(x.hidden for x in self.doc.lines(n)):
            self.doc.apply_ocr(n, got)

    def _real(self, n, spans) -> list:
        """The same words after recognised-only lines became real ones."""
        real = self.realize(n, [ln for ln, _, _ in spans])
        return [(new, *((a, b) if new is ln else pagetext.same_words(ln, a, b, new))) for new, (ln, a, b) in zip(real, spans)]

    def _commit_text(self, info, text, style):
        look = None if style == info["style"] else style
        if text.split() == info["text"].split() and look is None and "\n" not in text + info["text"]:
            return
        if text == info["text"] and look is None:
            return
        n = info["page"]

        def go():
            with self.doc.edit("text"):
                if info["cell"]:
                    self._settle(n)
                    self._write_cell(n, *info["cell"], text, look)
                else:
                    self._write(n, self._real(n, info["spans"]), text, look)
        self.run(go)

    def _write(self, n, spans, text, look):
        ln, a, b = spans[0]
        if len(spans) == 1:
            if look is None:            # only the words that are different
                part = pagetext.changed(ln.text[a:b], " ".join(text.split()))
                if not part:
                    return
                a, b, text = a + part[0], a + part[1], part[2]
            home = self.doc.cell_of(n, ln)
            if self.doc.replace_words(n, ln, a, b, text, look, hold=self.hold, must=not home or look is not None):
                return
            lines = self.doc.lines_in(self.doc.lines(n), home[1].rect)
            whole = " ".join(ln.text[:a] + text + ln.text[b:] if x.text == ln.text and abs(x.baseline - ln.baseline) < 1 else x.text for x in lines)
            self.doc.set_cell(n, *home, whole)
            return
        lines = [s[0] for s in spans]
        part = pagetext.changed(" ".join(x.text for x in lines), " ".join(text.split())) if look is None else None
        if part:        # when it fits, the other lines of the paragraph need not be touched
            p, q, new = part
            for x in lines:
                if 0 <= p and q <= len(x.text):
                    side = min(y.rect.x0 for y in lines) if x.rtl else max(y.rect.x1 for y in lines)
                    if self.doc.replace_words(n, x, p, q, new, None, hold=self.hold, edge=side, must=False):
                        return
                    break
                p, q = p - len(x.text) - 1, q - len(x.text) - 1
        elif look is None:
            return
        self.doc.replace_lines(n, lines, text, look or self.doc.style_of(ln, n))

    def _write_cell(self, n, table, cell, text, look):
        lines = self.doc.lines_in(self.doc.lines(n), cell.rect)
        if look is None and len(lines) == 1 and "\n" not in text.strip():
            part = pagetext.changed(lines[0].text, " ".join(text.split()))
            if part and self.doc.replace_words(n, lines[0], *part, None, hold=True, must=False):
                return
        self.doc.set_cell(n, table, cell, text, look)

    def ask_table(self, n, r):
        v = ui.ask(self, L("جدول جديد", "New table"), [("rows", L("عدد الصفوف", "Rows"), "int", 4, (1, 60)),
                                                       ("cols", L("عدد الأعمدة", "Columns"), "int", 3, (1, 20))], L("ارسم الجدول", "Draw it"))
        if v and self.run(self.doc.add_table, n, r, v["rows"], v["cols"]) is not None:
            found = self.tables(n)
            at = next((i for i, t in enumerate(found) if abs(t.rect.x0 - r.x0) < 3 and abs(t.rect.y0 - r.y0) < 3), None)
            if at is not None:
                self._open_cell(n, at, 0, v["cols"] - 1 if ui.lang() == "ar" else 0, edit=False)
