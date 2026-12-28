"""Background recognition, so that text in scans is simply selectable."""
from __future__ import annotations

import contextlib
import os
import tempfile
import threading

import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

from . import ocr
from .scan import for_ocr, turn_back


class _Worker(QThread):
    done = Signal(object, object, str)    # key, result, error

    def __init__(self):
        super().__init__()
        self.jobs: list = []
        self.cond = threading.Condition()
        self.cancel = threading.Event()
        self.stopping = False

    def run(self):
        while True:
            with self.cond:
                while not self.jobs and not self.stopping:
                    self.cond.wait()
                if self.stopping:
                    return
                key, pixels, lang = self.jobs.pop(0)
                self.cancel.clear()
            result, error, path = None, "", ""
            try:
                data, angle, size = for_ocr(pixels)
                fd, path = tempfile.mkstemp(suffix=".png", prefix="qalam-")
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                result = ocr.recognize(path, lang, cancel=self.cancel)
                turn_back(result, angle, size)
            except ocr.OcrCancelled:
                error = "cancelled"
            except Exception as e:
                error = str(e) or type(e).__name__
            finally:
                if path:
                    with contextlib.suppress(OSError):
                        os.unlink(path)
            self.done.emit(key, result, error)


class Recognizer(QObject):
    """One queue for the whole application. PDF rendering stays in the main thread."""
    finished = Signal(object, object, str)

    def __init__(self):
        super().__init__()
        self.worker = _Worker()
        self.worker.done.connect(self.finished)
        self.worker.start(QThread.Priority.LowPriority)

    def submit(self, key, page, lang="ara+eng", clip=None, front=False):
        r = clip or page.rect
        dpi = min(250, int(5200 * 72 / max(r.width, r.height, 1)))     # huge sheets: keep it reasonable
        px = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace="RGB")
        pixels = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, :px.width * 3].reshape(px.height, px.width, 3)
        w = self.worker
        with w.cond:
            w.jobs.insert(0 if front else len(w.jobs), (key, pixels, lang))
            w.cond.notify()

    def drop(self, match):
        """Forget queued jobs."""
        w = self.worker
        with w.cond:
            w.jobs = [j for j in w.jobs if not match(j[0])]

    def cancel_all(self):
        self.drop(lambda k: True)
        self.worker.cancel.set()

    def stop(self):
        self.cancel_all()
        with self.worker.cond:
            self.worker.stopping = True
            self.worker.cond.notify()
        self.worker.wait(5000)

