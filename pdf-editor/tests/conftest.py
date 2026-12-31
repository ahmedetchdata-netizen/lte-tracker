import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Never the settings of the person who runs the tests, nor those another run left behind.
os.environ["QALAM_DATA"] = tempfile.mkdtemp(prefix="qalam-tests-")
atexit.register(shutil.rmtree, os.environ["QALAM_DATA"], True)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])     # one for all tests: Qt allows no second
