"""What a page draws, changed where it stands: words carried elsewhere, lines and fills stretched.

Showing a page inside itself would be simpler, but everything on it is then there twice, four times
after the next change, and after ten the page no longer opens.
"""
from __future__ import annotations

import re

import pymupdf
from pymupdf import mupdf

_TOKEN = re.compile(rb"[\s\0]+|%[^\r\n]*|(?P<text>\()|(?P<open><<|\[)|(?P<shut>>>|\])|(?P<item><[0-9A-Fa-f\s\0]*>|/[^\s\0()<>\[\]{}/%]*"
                    rb"|[+-]?(?:\d+\.?\d*|\.\d+)(?=[\s\0()<>\[\]{}/%]|$))|(?P<word>[^\s\0()<>\[\]{}/%]+)|.", re.S)
_PAREN = re.compile(rb"[^()\\]+|\\.|(\()|(\))", re.S)
_PICTURE = re.compile(rb"[\s\0]ID[\s\0].*?[\s\0]EI(?=[\s\0]|$)", re.S)

PATH = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
STATE = {b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"gs", b"cm", b"CS", b"cs", b"SC", b"SCN", b"sc", b"scn", b"G", b"g", b"RG", b"rg", b"K", b"k",
         b"Tc", b"Tw", b"Tz", b"TL", b"Tf", b"Tr", b"Ts"}
SHOW = {b"Tj", b"TJ", b"'", b'"'}
# operators whose operand is the name of a resource
NAMED = {b"Tf": "Font", b"gs": "ExtGState", b"cs": "ColorSpace", b"CS": "ColorSpace", b"scn": "Pattern", b"SCN": "Pattern",
         b"sh": "Shading", b"Do": "XObject", b"BDC": "Properties", b"DP": "Properties"}


def statements(data: bytes):
    """(operator, operands, the bytes they came from) one after another; together the bytes are all of `data`."""
    at, start, deep, args, inner = 0, 0, 0, [], 0
    while at < len(data):
        m = _TOKEN.match(data, at)
        kind, end = m.lastgroup, m.end()
        if kind == "text":
            level = 1
            while level and end < len(data):
                p = _PAREN.match(data, end)
                if not p:
                    end += 1
                    continue
                level += bool(p[1]) - bool(p[2])
                end = p.end()
            if not deep:
                args.append(data[at:end])
        elif kind == "open":
            inner = at if not deep else inner
            deep += 1
        elif kind == "shut":
            deep = max(0, deep - 1)
            if not deep:
                args.append(data[inner:end])
        elif kind == "item" and not deep:
            args.append(m[0])
        elif kind == "word" and not deep:
            if m[0] in (b"true", b"false", b"null"):
                args.append(m[0])
            else:
                if m[0] == b"BI":
                    p = _PICTURE.search(data, end - 1)
                    end = p.end() if p else len(data)
                yield m[0], args, data[start:end]
                start, args = end, []
        at = end
    if start < len(data):
        yield b"", [], data[start:]


def _num(v: float) -> bytes:
    s = f"{v:.5f}".rstrip("0").rstrip(".")
    return (s if s not in ("-0", "") else "0").encode()


def _name(raw: bytes) -> str:
    """/A#20B as it is called in a dictionary: A B."""
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), raw[1:]).decode("utf-8", "surrogateescape")


# ---------------------------------------------------------------- the names a page draws with

class Names:
    """The resources of a page or a form, in a dictionary of its own that can be changed."""

    def __init__(self, pdf, xref: int):
        self.pdf, self.raw = pdf, pymupdf._as_pdf_document(pdf)
        self.holder = mupdf.pdf_new_indirect(self.raw, xref, 0)
        got = mupdf.pdf_dict_get_inheritable(self.holder, mupdf.pdf_new_name("Resources"))
        self.all = mupdf.pdf_copy_dict(got) if mupdf.pdf_is_dict(got) else mupdf.pdf_new_dict(self.raw, 4)
        self._own: set = set()
        mupdf.pdf_dict_puts(self.holder, "Resources", self.all)

    def group(self, kind: str, change=False):
        d = mupdf.pdf_dict_gets(self.all, kind)
        if change and kind not in self._own:
            d = mupdf.pdf_copy_dict(d) if mupdf.pdf_is_dict(d) else mupdf.pdf_new_dict(self.raw, 4)
            mupdf.pdf_dict_puts(self.all, kind, d)
            self._own.add(kind)
        return d

    def items(self, kind: str) -> dict:
        d = self.group(kind)
        if not mupdf.pdf_is_dict(d):
            return {}
        return {mupdf.pdf_to_name(mupdf.pdf_dict_get_key(d, i)): mupdf.pdf_dict_get_val(d, i) for i in range(mupdf.pdf_dict_len(d))}

    def drop(self, kind: str, name: str):
        mupdf.pdf_dict_dels(self.group(kind, True), name)

    def add(self, kind: str, obj, name: str | None = None) -> str:
        """Keep `obj` under this name, or another one if the name is taken by something else."""
        have = self.items(kind)
        if name in have and mupdf.pdf_objcmp(have[name], obj) == 0:
            return name
        if name is None or name in have:
            i = len(have)
            while f"Q{i}" in have:
                i += 1
            name = f"Q{i}"
        mupdf.pdf_dict_puts(self.group(kind, True), name, obj)
        return name

    def forms(self) -> dict:
        """The drawings this one shows: name → xref."""
        return {k: mupdf.pdf_to_num(v) for k, v in self.items("XObject").items()
                if mupdf.pdf_to_num(v) and self.pdf.xref_get_key(mupdf.pdf_to_num(v), "Subtype")[1] == "/Form"}


# ---------------------------------------------------------------- walking through a page

class Shape:
    """A piece of a path, in the coordinates of the page. box: an upright rectangle or a line along an axis."""

    def __init__(self, parts: list, raw: bytes, shut=False):
        self.parts, self.raw, self.box, self.lines = parts, raw, None, None
        ends = [p[1][-1] for p in parts if p[1]]
        self.points = [q for p in parts for q in p[1]]
        self.bounds = (min(q[0] for q in self.points), min(q[1] for q in self.points),
                       max(q[0] for q in self.points), max(q[1] for q in self.points)) if self.points else (0, 0, 0, 0)
        if any(p[0] == b"c" for p in parts) or len(ends) < 2:
            return
        shut = shut and len(ends) > 2 or parts[-1][0] == b"h"
        closed = shut or abs(ends[0][0] - ends[-1][0]) + abs(ends[0][1] - ends[-1][1]) < 0.02
        ring = ends + [ends[0]] if shut else ends
        if any(min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 0.02 for a, b in zip(ring, ring[1:])):
            return
        self.lines = list(zip(ring, ring[1:]))
        if closed and len(ring) in (5, 6) or len(ends) == 2:
            self.box = self.bounds


class Job:
    """What becomes of the things on a page. This one keeps them all as they are."""
    text = True         # False: what is written goes

    def shape(self, shape: Shape, paint: bytes, clip: bool):
        """None: stays. Otherwise what replaces it: boxes, or lists of points to put in place of its own."""

    def picture(self, box: tuple):
        """None: stays. Otherwise the boxes it goes to, or (box, xref) for another picture in its place."""

    def frame(self, box: tuple) -> tuple:
        """The window a drawing is seen through."""
        return box


class TextOnly(Job):
    def shape(self, shape, paint, clip):
        return None if clip else []

    def picture(self, box):
        return []


class Without(Job):
    """Leaves out the pictures that something new covers completely."""

    def __init__(self, rect):
        self.rect = pymupdf.Rect(rect) + (-0.1, -0.1, 0.1, 0.1)

    def picture(self, box):
        return [] if pymupdf.Rect(box) in self.rect else None


def rewrite(pdf, data: bytes, names: Names, ctm, job: Job, deep=0) -> tuple:
    """-> (the drawing after the job, does it still show anything)."""
    out, seen = [], False
    stack, clips, path, raws, clip = [], [None], [], [], b""
    point = (0.0, 0.0)
    forms = names.forms()
    state, view = [[]], [None]      # for each open q: what was set in it, and the box through which one sees

    def to_page(x, y):
        return (ctm.a * x + ctm.c * y + ctm.e, ctm.b * x + ctm.d * y + ctm.f)

    def emit(shape: Shape, new) -> list:
        """Shapes of the page back in the coordinates in force here."""
        back, res = ~ctm, []

        def put(op, *pts):
            res.append(b" ".join(_num(v) for x, y in pts for v in (back.a * x + back.c * y + back.e, back.b * x + back.d * y + back.f)) + b" " + op)
        for item in new:
            if isinstance(item, list):      # its own form with other points
                i = 0
                for op, pts in shape.parts:
                    if pts:
                        put(op, *item[i:i + len(pts)])
                    else:
                        res.append(op)
                    i += len(pts)
                continue
            x0, y0, x1, y1 = item
            if shape.box and len(shape.points) <= 2:        # a line keeps its direction
                (ax, ay), (bx, by) = shape.points[0], shape.points[-1]
                put(b"m", (x0 if ax <= bx else x1, y0 if ay <= by else y1))
                put(b"l", (x1 if ax <= bx else x0, y1 if ay <= by else y0))
            elif abs(ctm.b) + abs(ctm.c) < 1e-9:
                (ax, ay), (bx, by) = ((back.a * x + back.e, back.d * y + back.f) for x, y in ((x0, y0), (x1, y1)))
                res.append(b" ".join(map(_num, (min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)))) + b" re")
            else:
                put(b"m", (x0, y0)), put(b"l", (x1, y0)), put(b"l", (x1, y1)), put(b"l", (x0, y1))
                res.append(b"h")
        return res

    def shapes(shut: bool) -> list:
        groups: list = []
        for (op, pts), raw in zip(path, raws):
            if op in (b"m", b"re") or not groups:
                groups.append(([], []))
            if op == b"re":
                a, b, c, d = pts
                groups[-1][0].extend([(b"m", [a]), (b"l", [b]), (b"l", [c]), (b"l", [d]), (b"h", [])])
            else:
                groups[-1][0].append((op, pts))
            groups[-1][1].append(raw)
        return [Shape(p, b"".join(r), shut) for p, r in groups]

    def placed(old: tuple, new: list, raw: bytes):
        """A picture drawn at other places, or another one: still over and under the same things as before."""
        for box in new:
            if len(box) == 2:
                box, xref = box
                x0, y0, x1, y1 = box
                m = pymupdf.Matrix(x1 - x0, 0, 0, y0 - y1, x0, y1) * ~ctm
                raw = b" /" + names.add("XObject", mupdf.pdf_new_indirect(names.raw, xref, 0)).encode() + b" Do"
            else:
                x0, y0, x1, y1 = box
                sx, sy = (x1 - x0) / max(1e-6, old[2] - old[0]), (y1 - y0) / max(1e-6, old[3] - old[1])
                m = ctm * pymupdf.Matrix(sx, 0, 0, sy, x0 - sx * old[0], y0 - sy * old[1]) * ~ctm
            what = b" ".join(f"{v:.8f}".encode() for v in m) + b" cm" + raw.rstrip() + b" Q\n"
            v = view[-1]
            if v and any(a > 0.5 for a in (v[0] - x0, v[1] - y0, x1 - v[2], y1 - v[3])) and len(state) > 1:
                # it would be cut off by the window that is open here: draw it outside and open the window again
                out.append(b"\n" + b"Q " * (len(state) - 1) + b"q\n")
                out.extend(r for level in state[1:] for r, cuts in level if not cuts)
                out.append(b"\n" + what)
                for level in state[1:]:
                    out.append(b"\nq\n")
                    out.extend(r for r, _ in level)
                    out.append(b"\n")
            else:
                out.append(b"\nq " + what)

    def square() -> tuple:
        pts = [to_page(*p) for p in ((0, 0), (1, 0), (0, 1), (1, 1))]
        return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

    for op, args, raw in statements(data):
        if op in PATH:
            try:
                v = [float(a) for a in args]
            except ValueError:
                v = []
            here = to_page(*point)
            if op == b"re" and len(v) >= 4:
                x, y, w, h = v[-4:]
                path.append((op, [to_page(x, y), to_page(x + w, y), to_page(x + w, y + h), to_page(x, y + h)]))
                point = (x, y)
            elif op == b"h":
                path.append((op, []))
            elif len(v) >= (6 if op == b"c" else 4 if op in b"vy" else 2):
                pts = [to_page(*v[i:i + 2]) for i in range(0, len(v), 2)]
                path.append((b"c", [here, *pts]) if op == b"v" else (b"c", [*pts, pts[-1]]) if op == b"y" else (op, pts))
                point = tuple(v[-2:])
            else:
                continue        # not a path that can be drawn
            raws.append(raw)
            continue
        if op in (b"W", b"W*"):
            clip = raw
            continue
        if op in PAINT:
            got = shapes(op != b"S")        # a fill closes its shapes by itself
            new = [job.shape(s, op, bool(clip)) for s in got]
            if clip:
                state[-1].append((b"".join(raws) + clip + b" n ", True))
                all_ = [s.bounds for s in got]
                if all_:
                    now = min(b[0] for b in all_), min(b[1] for b in all_), max(b[2] for b in all_), max(b[3] for b in all_)
                    v = view[-1]
                    view[-1] = (max(v[0], now[0]), max(v[1], now[1]), min(v[2], now[2]), min(v[3], now[3])) if v else now
                boxes = [b for s, n in zip(got, new) for b in ([s.bounds] if n is None else [x if isinstance(x, tuple) else s.bounds for x in n])]
                box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None
                # as it was before the job: what is drawn next is still in its old place
                old = [s.bounds for s in got]
                clips[-1] = (min(b[0] for b in old), min(b[1] for b in old), max(b[2] for b in old), max(b[3] for b in old)) if box else clips[-1]
            if all(n is None for n in new):
                out += [*raws, clip, raw]
            else:
                body, copies = [], []
                for s, n in zip(got, new):
                    if n is None:
                        body.append(s.raw)
                    elif s.lines and not s.box and op in (b"S", b"s") and n and isinstance(n[0], tuple):       # a run of lines, one by one
                        for x0, y0, x1, y1 in n:
                            body += emit(Shape([(b"m", [(x0, y0)]), (b"l", [(x1, y1)])], b""), [(x0, y0, x1, y1)])
                    else:       # a copy apart from the first one: together they would no longer read as one straight border
                        body += emit(s, n if clip else n[:1])
                        copies += [] if clip else emit(s, n[1:])
                if copies:
                    out.append(b"\n" + b"\n".join(copies) + b"\n" + raw.strip() + b"\n")
                if body or clip:
                    out.append(b"\n" + b"\n".join(body or [b"0 0 0 0 re"]) + b"\n")
                    out += [clip, raw]
            seen |= op != b"n" and any(n is None or n for n in new)
            path, raws, clip = [], [], b""
            continue
        if op == b"q":
            stack.append(ctm)
            clips.append(clips[-1])
            state.append([])
            view.append(view[-1])
        elif op == b"Q":
            if stack:
                ctm = stack.pop()
                clips.pop()
                state.pop()
                view.pop()
        elif op in STATE and len(state) > 1:
            state[-1].append((raw, False))
        if op == b"cm" and len(args) >= 6:
            ctm = pymupdf.Matrix(*[float(a) for a in args[-6:]]) * ctm
        elif op in SHOW:
            if not job.text:
                continue
            seen = True
        elif op == b"Do" and args and _name(args[-1]) in forms and deep < 60:
            name = _name(args[-1])
            xref, new = _form(pdf, forms[name], ctm, job, deep)
            if xref == 0:
                if data.count(args[-1]) == 1:
                    names.drop("XObject", name)
                continue
            seen = True
            if new:
                obj = mupdf.pdf_new_indirect(names.raw, xref, 0)
                if data.count(args[-1]) == 1:
                    mupdf.pdf_dict_puts(names.group("XObject", True), name, obj)
                else:
                    raw = b" /" + names.add("XObject", obj).encode() + b" Do"
        elif op in (b"Do", b"BI", b"sh"):
            box = square() if op != b"sh" else clips[-1]
            to = job.picture(box) if box else None
            if to is not None:
                placed(box, to, raw)
                seen |= bool(to)
                if not to and op == b"Do" and data.count(args[-1]) == 1:
                    names.drop("XObject", _name(args[-1]))
                continue
            seen = True
        out.append(raw)
    return b"".join(out), seen


def _form(pdf, xref: int, ctm, job: Job, deep: int) -> tuple:
    """-> (xref of a drawing after the job or 0 if nothing is left of it, is it a new one)."""
    m = pdf.xref_get_key(xref, "Matrix")
    inner = (pymupdf.Matrix(*[float(v) for v in re.findall(r"[-+.\dEe]+", m[1])[:6]]) if m[0] == "array" else pymupdf.Matrix(1, 0, 0, 1, 0, 0)) * ctm
    copy = pdf.get_new_xref()
    pdf.update_object(copy, pdf.xref_object(xref, compressed=True))
    data = pdf.xref_stream(xref) or b""
    names = Names(pdf, copy)
    new, seen = rewrite(pdf, data, names, inner, job, deep + 1)
    if not seen:
        pdf.update_object(copy, "<<>>")
        return 0, False
    box = pdf.xref_get_key(xref, "BBox")
    if box[0] == "array":
        old = pymupdf.Rect([float(v) for v in re.findall(r"[-+.\dEe]+", box[1])[:4]]).normalize() * inner
        now = pymupdf.Rect(job.frame(tuple(old)))
        if any(abs(a - b) > 0.01 for a, b in zip(old, now)):
            pdf.xref_set_key(copy, "BBox", "[%f %f %f %f]" % tuple(now * ~inner))
    pdf.update_stream(copy, new, new=True, compress=True)
    return copy, True


def apply(page, job: Job):
    """Do the job on a page."""
    pdf, names = page.parent, Names(page.parent, page.xref)
    data, _ = rewrite(pdf, page.read_contents(), names, page.transformation_matrix, job)
    _write(page, data)


def _write(page, data: bytes):
    pdf, xref = page.parent, page.parent.get_new_xref()
    pdf.update_object(xref, "<<>>")
    pdf.update_stream(xref, data or b" ", new=True, compress=True)
    page.set_contents(xref)


# ---------------------------------------------------------------- words on their own

def lift(page, erase, others: list) -> tuple:
    """A drawing of everything written on the page but `others`: what `put` takes. `erase(page, lines)` removes words."""
    pdf, n = page.parent, page.number
    pdf.fullcopy_page(n, -1)
    last = pdf.page_count - 1
    pdf.xref_set_key(pdf.page_xref(last), "Annots", "null")
    q = pdf[last]
    if others:
        erase(q, others)
    apply(q, TextOnly())
    got = q.read_contents(), Names(pdf, q.xref)
    mupdf.pdf_delete_page(pymupdf._as_pdf_document(pdf), last)
    pdf._reset_page_refs()
    return got


def lift_all(page, erase, still: list, groups: list) -> list:
    """What `lift` gives for each of several groups of words. still: the words in none of them, taken out only once."""
    pdf = page.parent
    pdf.fullcopy_page(page.number, -1)
    n = pdf.page_count - 1
    pdf.xref_set_key(pdf.page_xref(n), "Annots", "null")
    if still:
        erase(pdf[n], still)
    apply(pdf[n], TextOnly())
    got = [lift(pdf[n], erase, [ln for j, g in enumerate(groups) if j != i for ln in g]) for i in range(len(groups))]
    mupdf.pdf_delete_page(pymupdf._as_pdf_document(pdf), n)
    pdf._reset_page_refs()
    return got


def put(page, drawing: tuple, shift=(0, 0)):
    """Add what `lift` returned to a page of the same file, moved by `shift`."""
    data, names = drawing
    mine, new = Names(page.parent, page.xref), {}
    for kind in ("Font", "ExtGState", "ColorSpace", "Pattern", "Shading", "XObject", "Properties"):
        for name, obj in names.items(kind).items():
            to = mine.add(kind, obj, name)
            if to != name:
                new[kind, name] = to
    out = []
    for op, args, raw in statements(data):
        if new and op in NAMED and args:
            old = args[0 if op == b"Tf" else -1]
            to = new.get((NAMED[op], _name(old))) if old[:1] == b"/" else None
            if to:
                i = raw.rindex(old) if op != b"Tf" else raw.index(old)
                raw = raw[:i] + b"/" + to.encode() + raw[i + len(old):]
        out.append(raw)
    before = page.read_contents()
    _write(page, b"q\n" + before + b"\nQ\nq 1 0 0 1 " + _num(shift[0]) + b" " + _num(-shift[1]) + b" cm\n" + b"".join(out) + b"\nQ\n")
