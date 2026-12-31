"""Offline Arabic + English OCR built on a bundled Tesseract.

Everything runs in local child processes; nothing here touches the network.

Arabic pages are read twice: once with both languages, once with Arabic alone.
The two-language pass is better on English words and numbers, but now and then it
reads an Arabic word as Latin gibberish; the Arabic-only pass repairs those words.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .paths import resource

ARABIC = re.compile(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufefc]")
ARABIC_LETTER = re.compile(r"[\u0620-\u064a\u066e-\u06d3]")
LATIN = re.compile(r"[A-Za-z]")
MARKS = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


class OcrCancelled(Exception):
    pass


class OcrError(Exception):
    pass


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float
    conf: float


@dataclass
class Line:
    words: list = field(default_factory=list)  # logical (reading) order
    block: int = 0
    par: int = 0
    box: tuple = (0, 0, 0, 0)
    beside: bool = False        # the next cell of the same table row as the line before it
    cell: bool = False          # read out of a table
    angle: float = 0.0          # its slope in degrees: a table in a photograph can lean by itself

    @property
    def text(self):
        return " ".join(w.text for w in self.words)

    @property
    def rtl(self):
        t = self.text
        return len(ARABIC_LETTER.findall(t)) >= len(LATIN.findall(t)) and bool(ARABIC_LETTER.search(t))


@dataclass
class OcrResult:
    lines: list
    width: int
    height: int
    angle: float = 0.0      # slope of the lines on the page, in degrees
    tables: list = field(default_factory=list)      # ruled tables, in the same coordinates

    @property
    def text(self):
        out, prev = [], None
        for ln in self.lines:
            if ln.beside and out:
                out[-1] += "\t" + ln.text
                continue
            key = (ln.block, ln.par)
            if prev is not None and key != prev:
                out.append("")
            out.append(ln.text)
            prev = key
        return "\n".join(out)

    @property
    def confidence(self):
        cs = [w.conf for ln in self.lines for w in ln.words]
        return sum(cs) / len(cs) if cs else 0.0


def tesseract_exe() -> str:
    bundled = resource("tesseract", "tesseract.exe" if os.name == "nt" else "tesseract")
    if bundled.exists():
        return str(bundled)
    if os.name != "nt" or shutil.which("tesseract"):
        return shutil.which("tesseract") or "tesseract"
    raise OcrError("tesseract.exe is missing from the application folder")


def _run(image: str, lang: str, psm: int, dpi: int, cancel: threading.Event | None) -> str:
    # Tesseract on Windows cannot open paths with Arabic letters (a user called "أحمد" is enough),
    # so the picture goes in through stdin and the models are found from the working directory.
    cmd = [tesseract_exe(), "stdin", "stdout", "--tessdata-dir", "tessdata",
           "-l", lang, "--oem", "1", "--psm", str(psm), "--dpi", str(dpi),
           "-c", "tessedit_create_tsv=1"]
    # Two passes already run side by side. More threads than free cores make Tesseract crawl:
    # on 4 busy cores, 40 seconds for what one thread each does in 8. (The bundled Windows build
    # has no OpenMP, so this is for a Tesseract installed on the system.)
    env = dict(os.environ, OMP_THREAD_LIMIT="2" if (os.cpu_count() or 2) >= 8 else "1")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    # Output goes to files so that a full pipe can never block the child.
    with open(image, "rb") as picture, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdout=out, stderr=err, stdin=picture,
                             env=env, creationflags=flags, cwd=str(resource("tessdata").parent))
        while True:
            try:
                p.wait(0.1)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    p.kill()
                    p.wait()
                    raise OcrCancelled()
        out.seek(0)
        err.seek(0)
        if p.returncode:
            raise OcrError(err.read().decode("utf-8", "replace").strip() or f"tesseract failed ({p.returncode})")
        return out.read().decode("utf-8", "replace")


def _parse(tsv: str) -> list:
    lines, cur = [], None
    for row in tsv.splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 11:
            continue
        level = int(c[0])
        box = tuple(int(v) for v in c[6:10])
        if level == 4:
            cur = Line(block=int(c[2]), par=int(c[3]), box=box)
            lines.append(cur)
        elif level == 5 and cur is not None and len(c) > 11:
            t = MARKS.sub("", c[11]).strip()
            if t:
                cur.words.append(Word(t, *box, float(c[10])))
    return [ln for ln in lines if ln.words]


def _overlap(a: Word, b: Word) -> float:
    ix = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    iy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    if ix <= 0 or iy <= 0:
        return 0.0
    return ix * iy / max(1.0, min(a.w * a.h, b.w * b.h))


def _prefer_arabic(latin: Word, cands: list) -> bool:
    """Is this Latin-looking word really a misread Arabic one?"""
    letters = "".join(c for p in cands for c in p.text if ARABIC_LETTER.match(c))
    if any(re.search(r"[0-9A-Za-z©@/*\]\[]", p.text) for p in cands) or len(letters) < 2:
        return False
    conf = sum(p.conf for p in cands) / len(cands)
    core = re.sub(r"[^A-Za-z]", "", latin.text)
    if len(core) >= 4 and latin.conf >= 80 or len(core) >= 2 and core.isupper() and latin.conf >= 85:
        return False  # a real English word or acronym
    if len(core) <= 3 and core.islower() and latin.conf < 70:
        return True
    if len(letters) == 2:
        return conf >= latin.conf - 10
    return latin.conf <= 50 or conf >= 40


def _merge(both: list, arabic: list) -> list:
    """Replace Latin gibberish inside Arabic lines by what the Arabic pass saw."""
    pool = [w for ln in arabic for w in ln.words if ARABIC_LETTER.search(w.text)]
    for ln in both:
        ar = sum(1 for w in ln.words if ARABIC_LETTER.search(w.text))
        lat = sum(1 for w in ln.words if len(LATIN.findall(w.text)) >= 4 and w.conf >= 80)
        if not ar or lat > ar:
            continue
        taken = {id(p) for w in ln.words if ARABIC_LETTER.search(w.text)
                 for p in pool if _overlap(w, p) > 0.5}
        out, used = [], set()
        for w in ln.words:
            if not ARABIC_LETTER.search(w.text) and not re.fullmatch(r"[\d٠-٩.,/:%()+-]{2,}", w.text):
                hits = [p for p in pool if _overlap(w, p) > 0.5]
                if hits and _prefer_arabic(w, hits):
                    fresh = [p for p in hits if id(p) not in used and id(p) not in taken]
                    used.update(id(p) for p in fresh)
                    out.extend(fresh)
                    continue
            out.append(w)
        ln.words = out
    _recover(both, arabic)
    both = [ln for ln in both if ln.words]
    for ln in both:
        _reorder(ln)
    return both


def _recover(both: list, arabic: list) -> None:
    """Add confident words that only the second pass found (skipped by the first)."""
    seen = [w for ln in both for w in ln.words]
    for src in arabic:
        missing = [w for w in src.words if w.conf >= 60 and len(ARABIC_LETTER.findall(w.text)) >= 2
                   and not any(_overlap(w, s) > 0.2 for s in seen)]
        orphans = []
        for w in missing:
            mid = w.y + w.h / 2
            host = [ln for ln in both if ln.words and ln.rtl
                    and ln.box[1] <= mid <= ln.box[1] + ln.box[3]
                    and w.x + w.w > ln.box[0] - 3 * w.h and w.x < ln.box[0] + ln.box[2] + 3 * w.h]
            if host:
                host[0].words.append(w)
            else:
                orphans.append(w)
        if not orphans:
            continue
        # A whole line was skipped: take it as the second pass read it.
        words = [w for w in src.words if not any(_overlap(w, s) > 0.2 for s in seen)]
        if sum(w.conf for w in words) / len(words) < 50:
            continue
        y = src.box[1] + src.box[3] / 2
        at = next((i for i, ln in enumerate(both) if ln.box[1] + ln.box[3] / 2 > y
                   and ln.box[0] < src.box[0] + src.box[2] and src.box[0] < ln.box[0] + ln.box[2]), len(both))
        near = both[max(0, at - 1)] if both else src
        both.insert(at, Line(words, near.block, near.par, src.box))


def _reorder(ln: Line) -> None:
    """Reading order of an Arabic line from where its words stand on the page."""
    if not ln.rtl:
        return
    ws = sorted(ln.words, key=lambda w: -(w.x + w.w / 2))
    out, i = [], 0
    while i < len(ws):
        j = i
        while j < len(ws) and LATIN.search(ws[j].text):
            j += 1
        if j > i:
            out.extend(reversed(ws[i:j]))  # English phrases run left to right
            i = j
        else:
            out.append(ws[i])
            i += 1
    ln.words = out


def _tidy(ln: Line) -> None:
    """Arabic punctuation inside Arabic lines."""
    if not ln.rtl:
        return
    opened = False
    for w in ln.words:
        if "«" in w.text:
            opened = True
        if ARABIC_LETTER.search(w.text) or w.text in (",", "»", ";", "?"):
            t = re.sub(r"(?<![\d])[,]$", "،", w.text)
            if t.endswith("»") and not opened:
                t = t[:-1] + "،"
            t = re.sub(r";$", "؛", t)
            t = re.sub(r"\?$", "؟", t)
            w.text = t
        if "»" in w.text:
            opened = False


def _check_numbers(lines: list, image, dpi: int, cancel) -> None:
    """Read doubtful numbers again, in English alone.

    Beside Arabic, "14%" often comes out as "9614", and now and then a long number
    collapses to its last digit ("2024" to "4") with full confidence. The box still
    has the true width, so a digit far wider than it is tall gives that away.
    """
    for ln in lines:
        tall = sorted(w.h for w in ln.words)[len(ln.words) // 2]
        for w in ln.words:
            percent = ln.rtl and w.conf <= 96 and re.fullmatch(r"[%.]*[69][016]\d{1,3}0?\.?", w.text)
            wide = re.fullmatch(r"[\d.,:/-]{1,6}", w.text) and re.search(r"\d", w.text) and w.w > 1.15 * tall * len(w.text)
            latin = ln.rtl and w.conf < 88 and re.fullmatch(r"\d{4,}", w.text)      # "Huawei" as "1111810761"
            if not percent and not wide and not latin:
                continue
            m = int(w.h * 0.4)
            crop = image.copy(int(w.x) - m, int(w.y) - m, int(w.w) + 2 * m, int(w.h) + 2 * m)
            fd, name = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            try:
                crop.save(name)
                got = [x for g in _parse(_run(name, "eng", 7, dpi, cancel)) for x in g.words]
            finally:
                os.unlink(name)
            text = "".join(x.text for x in got)
            if percent:
                hit = re.fullmatch(r"\.?%(\d{1,3}(?:[.,]\d+)?)\.?|\.?(\d{1,3}(?:[.,]\d+)?)%\.?", text)
                if hit:
                    w.text = (hit[1] or hit[2]) + "%" + ("." if w.text.endswith(".") or text[0] == "." else "")
            elif latin and len(got) == 1 and re.fullmatch(r"[A-Za-z][A-Za-z.-]{2,}", text) and got[0].conf >= 80:
                w.text, w.conf = text, got[0].conf
            elif len(text) > len(w.text) and re.fullmatch(r"\(?[\d.,:/%-]+\)?", text) and min(x.conf for x in got) >= 60:
                w.text, w.conf = text, min(x.conf for x in got)


def _snug(lines: list, image, dpi: int) -> list:
    """Fit every word box to its ink, and split a line where a table rule crosses it.

    Tesseract's boxes lose the start of a word or take a piece of the next one. For reading that
    does not matter; for picking up one word off the paper it does.
    """
    import numpy as np

    from .scan import _paper, gray, rules
    if not lines:
        return lines
    a = gray(image)
    ink = a < _paper(a) * 0.72
    tall = []
    for x0, x1, y0, y1 in rules(a, dpi)[1]:
        tall.append(((x0 + x1) / 2, y0, y1))
        if y1 - y0 > 0.45 * dpi:        # surely a rule and not a letter: its ink belongs to no word
            ink[int(y0):int(y1) + 1, max(0, int(min(x0, x1)) - 4):int(max(x0, x1)) + 5] = False
    out = []
    for ln in lines:
        ws = sorted(ln.words, key=lambda w: w.x + w.w / 2)
        high = sorted(w.h for w in ws)[len(ws) // 2]
        y0, y1 = max(0, int(min(w.y for w in ws))), int(max(w.y + w.h for w in ws))
        mid = (y0 + y1) / 2
        walls = [x for x, s, e in tall if s <= mid <= e and e - s > 1.8 * high]
        cols = ink[y0:y1].any(axis=0)
        n = len(cols)
        cuts = []       # where one word ends and the next begins: the widest white strip near the gap that was reported
        for p, q in zip(ws, ws[1:]):
            lo, hi = sorted((p.x + p.w, q.x))
            lo, hi = int(max(lo - 0.25 * high, p.x + p.w * 0.5)), int(min(hi + 0.25 * high, q.x + q.w * 0.5))
            strip = np.concatenate([[1], cols[lo:hi + 1].astype(np.int8), [1]]) if hi > lo else np.ones(1)
            d = np.diff(strip)
            runs = list(zip(np.flatnonzero(d == -1), np.flatnonzero(d == 1)))
            wall = next((x for x in walls if lo - 2 <= x <= hi + 2), None)
            if wall is not None:
                cuts.append((wall, wall))
            elif runs:
                a0, b0 = max(runs, key=lambda r: r[1] - r[0])
                cuts.append((lo + a0, lo + b0))
            else:
                cuts.append((p.x + p.w, q.x))
        reach = 0.6 * high
        for i, w in enumerate(ws):
            left = cuts[i - 1][1] if i else max([x + 2 for x in walls if x < w.x + w.w / 2] + [w.x - reach])
            right = cuts[i][0] if i < len(cuts) else min([x - 2 for x in walls if x > w.x + w.w / 2] + [w.x + w.w + reach])
            left, right = int(max(0, left)), int(min(n, right))
            on = np.flatnonzero(cols[left:right])
            if not len(on):
                continue
            x0, x1 = left + int(on[0]), left + int(on[-1]) + 1
            if i == 0 or i == len(ws) - 1:      # past the ends of the line: only what touches the word
                x0, x1 = _touching(cols, w, x0, x1, 0.22 * high, i == 0, i == len(ws) - 1)
            if x1 - x0 >= 0.4 * w.w:
                w.x, w.w = float(x0), float(x1 - x0)
        groups: list = [[]]
        for i, w in enumerate(ws):
            if i and any(ws[i - 1].x + ws[i - 1].w - 3 <= x <= w.x + 3 for x in walls):
                groups.append([])
            groups[-1].append(w)
        if ln.rtl:
            groups.reverse()
        order = {id(w): i for i, w in enumerate(ln.words)}
        for k, part in enumerate(groups):
            x0, x1 = min(w.x for w in part), max(w.x + w.w for w in part)
            out.append(Line(sorted(part, key=lambda w: order[id(w)]), ln.block, ln.par,
                            (x0, ln.box[1], x1 - x0, ln.box[3]), k > 0))
    return out


def _touching(cols, w, x0, x1, gap, first, last) -> tuple:
    """Grow the outer side of an outer word over ink that is close enough to belong to it."""
    if first:
        at = int(max(x0, min(w.x + w.w * 0.3, x1 - 1)))
        far = at
        while at > x0 and far - at <= gap:
            at -= 1
            if cols[at]:
                far = at
        x0 = far if cols[far] else x0
    if last:
        at = int(min(x1 - 1, max(w.x + w.w * 0.7, x0)))
        far = at
        while at < x1 - 1 and at - far <= gap:
            at += 1
            if cols[at]:
                far = at
        x1 = far + 1 if cols[far] else x1
    return x0, x1


def _read(image, lang: str, psm: int, dpi: int, cancel, folder: str, name: str) -> list:
    """Lines of one picture."""
    from PySide6.QtCore import Qt
    path = os.path.join(folder, name + ".png")
    image.save(path, "PNG", 90)     # 90: barely compressed, much faster
    if lang == "ara+eng":
        # The second pass sees a smaller copy, so it stumbles over different words.
        k, small = 0.8, os.path.join(folder, name + "-small.png")
        image.scaledToWidth(max(1, round(image.width() * k)), Qt.TransformationMode.SmoothTransformation).save(small, "PNG", 90)
        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(_run, path, "ara+eng", psm, dpi, cancel)
            f2 = ex.submit(_run, small, "ara", 11 if psm == 3 else psm, round(dpi * k), cancel)
            second = _parse(f2.result())
            first = _parse(f1.result())
        for ln in second:
            ln.box = tuple(v / k for v in ln.box)
            for w in ln.words:
                w.x, w.y, w.w, w.h = w.x / k, w.y / k, w.w / k, w.h / k
        lines = _merge(first, second)
    else:
        lines = _parse(_run(path, lang, psm, dpi, cancel))
    if lang != "eng":
        _check_numbers(lines, image, dpi, cancel)
    for ln in lines:
        _tidy(ln)
    return lines


def recognize(image_path: str, lang: str = "ara+eng", psm: int = 3, dpi: int = 250,
              cancel: threading.Event | None = None) -> OcrResult:
    """Read one image that is already level. 250 dpi scored best in tests/ocr_benchmark.py."""
    from PySide6.QtGui import QImage

    from .scan import gray
    image = QImage(str(image_path))
    if image.isNull():
        raise OcrError("cannot read image")
    g = gray(image)
    return _recognize(g, g, lang, psm, dpi, cancel)


def read_page(pixels, lang: str = "ara+eng", dpi: int = 250, cancel: threading.Event | None = None) -> OcrResult:
    """Read the pixels of a page, however it was scanned or photographed."""
    from .scan import level, turn_back
    even, plain, ang, size = level(pixels)
    result = _recognize(even, plain, lang, 3, dpi, cancel)
    turn_back(result, ang, size)
    return result


def _quiet(g):
    """An (almost) empty page without its grain, None if there is nothing on it.

    With hardly any ink to go by, Tesseract takes the grain of the paper for ink and works on
    thousands of specks for minutes."""
    import numpy as np

    from .scan import blur
    paper = float(np.median(g))
    grain = 1.4826 * float(np.median(np.abs(g - paper)))
    if grain > 2.5:     # smoothed and faded out: a hard cut would leave specks and ragged letters
        d = blur((paper - g).astype(np.float32), 1.2)
        grain, deep = 1.4826 * float(np.median(np.abs(d - np.median(d)))), float(np.percentile(d[::2, ::2], 99.98))
        if deep < max(20, 6 * grain):
            return None
        if (d > deep / 2).mean() > 0.01:
            return g
        return 255 - 255 * np.clip((d - 4 * grain) / (0.85 * deep - 4 * grain), 0, 1)
    deep = paper - float(np.percentile(g[::2, ::2], 0.02))
    if deep < 30:
        return None
    if (g < paper - deep / 2).mean() > 0.01:
        return g
    return np.where(g > paper - max(16, 0.2 * deep), 255, g)


def _recognize(even, plain, lang, psm, dpi, cancel) -> OcrResult:
    """`even` has its light evened out, which reads best; in `plain` coloured cells keep one colour."""
    from PySide6.QtGui import QImage

    from .ocrtable import read_tables
    from .scan import to_png, without_underlines
    h, w = even.shape
    with tempfile.TemporaryDirectory(prefix="qalam-") as folder:
        tables, cells, rest = read_tables(even, plain, lang, dpi, cancel, folder)
        rest = _quiet(without_underlines(rest, dpi))
        lines = []
        if rest is not None:
            image = QImage.fromData(to_png(rest))
            lines = _snug(_read(image, lang, psm, dpi, cancel, folder, "page"), image, dpi)
    lines = [ln for ln in lines if not re.fullmatch(r"[|/\\—_~«»'\"`.,\s]+", ln.text)]     # bits of rules and frames
    for ln in cells:        # where it stands among the other lines
        y = ln.box[1] + ln.box[3] / 2
        at = next((i for i, o in enumerate(lines) if not o.cell and o.box[1] + o.box[3] / 2 > y), len(lines))
        lines.insert(at, ln)
    return OcrResult(lines, w, h, tables=tables)
