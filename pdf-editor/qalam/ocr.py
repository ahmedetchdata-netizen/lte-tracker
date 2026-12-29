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

    @property
    def text(self):
        out, prev = [], None
        for ln in self.lines:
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


def recognize(image_path: str, lang: str = "ara+eng", psm: int = 3, dpi: int = 250,
              cancel: threading.Event | None = None) -> OcrResult:
    """Read one image. 250 dpi scored best in tests/ocr_benchmark.py."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(str(image_path))
    if image.isNull():
        raise OcrError("cannot read image")
    if lang == "ara+eng":
        # The second pass sees a smaller copy, so it stumbles over different words.
        k = 0.8
        fd, small = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            image.scaledToWidth(max(1, round(image.width() * k)),
                                Qt.TransformationMode.SmoothTransformation).save(small)
            with ThreadPoolExecutor(2) as ex:
                f1 = ex.submit(_run, str(image_path), "ara+eng", psm, dpi, cancel)
                f2 = ex.submit(_run, small, "ara", 11 if psm == 3 else psm, round(dpi * k), cancel)
                second = _parse(f2.result())
                first = _parse(f1.result())
        finally:
            os.unlink(small)
        for ln in second:
            ln.box = tuple(v / k for v in ln.box)
            for w in ln.words:
                w.x, w.y, w.w, w.h = w.x / k, w.y / k, w.w / k, w.h / k
        lines = _merge(first, second)
    else:
        lines = _parse(_run(str(image_path), lang, psm, dpi, cancel))
    if lang != "eng":
        _check_numbers(lines, image, dpi, cancel)
    for ln in lines:
        _tidy(ln)
    return OcrResult(lines, image.width(), image.height())
