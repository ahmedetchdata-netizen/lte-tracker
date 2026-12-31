"""Builds Qalam for Windows.

    python packaging/build.py --tesseract "C:/Program Files/Tesseract-OCR"

1. downloads the Arabic and English recognition models (checked by SHA-256)
2. takes tesseract.exe and only the DLLs it needs
3. runs PyInstaller  ->  dist/Qalam/Qalam.exe
4. runs NSIS, when makensis is there  ->  dist/Qalam-Setup.exe
"""
import argparse
import hashlib
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = {
    "ara": "ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896",
    "eng": "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
}
SOURCE = "https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/{}.traineddata"


def models():
    folder = ROOT / "assets" / "tessdata"
    folder.mkdir(exist_ok=True)
    for lang, digest in MODELS.items():
        f = folder / f"{lang}.traineddata"
        if not f.exists():
            print("downloading", f.name)
            with urllib.request.urlopen(SOURCE.format(lang)) as r:
                f.write_bytes(r.read())
        if hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            f.unlink()
            sys.exit(f"{f.name} is not the expected file; deleted it")


def tesseract(source: Path):
    import pefile
    have = {p.name.lower(): p for p in source.iterdir() if p.is_file()}
    need, todo = set(), ["tesseract.exe"]
    while todo:
        name = todo.pop()
        if name in need:
            continue
        need.add(name)
        pe = pefile.PE(str(have[name]), fast_load=True)
        pe.parse_data_directories([1, 13])       # imports, delayed imports
        for table in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            todo += [e.dll.decode().lower() for e in getattr(pe, table, []) if e.dll.decode().lower() in have]
        pe.close()
    target = ROOT / "build" / "tesseract"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    strip = shutil.which("x86_64-w64-mingw32-strip") or shutil.which("strip") or shutil.which("llvm-strip")
    for name in sorted(need):
        shutil.copy2(have[name], target / have[name].name)
        if strip:        # the library ships with 97 MB of debugging symbols
            subprocess.run([strip, "--strip-debug", str(target / have[name].name)], check=False, stderr=subprocess.DEVNULL)
    print("tesseract:", len(need), "files,", round(sum(f.stat().st_size for f in target.iterdir()) / 1e6), "MB")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--tesseract", type=Path, help="folder with tesseract.exe")
    a.add_argument("--only-models", action="store_true", help="download the models and stop")
    a = a.parse_args()
    models()
    if a.only_models:
        return
    if a.tesseract:
        tesseract(a.tesseract)
    if not (ROOT / "build" / "tesseract" / "tesseract.exe").exists():
        sys.exit("say where Tesseract is with --tesseract")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(ROOT / "dist"),
                    "--workpath", str(ROOT / "build" / "pyinstaller"), str(ROOT / "packaging" / "qalam.spec")], check=True, cwd=ROOT)
    nsis = shutil.which("makensis") or next((str(p) for p in [Path("C:/Program Files (x86)/NSIS/makensis.exe")] if p.exists()), None)
    if nsis:
        subprocess.run([nsis, "-INPUTCHARSET", "UTF8", str(ROOT / "packaging" / "installer.nsi")], check=True)


if __name__ == "__main__":
    main()
