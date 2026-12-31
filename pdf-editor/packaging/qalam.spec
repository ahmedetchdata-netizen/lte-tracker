# PyInstaller recipe; run through packaging/build.py
import os

root = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(root, "main.py")],
    pathex=[root],
    datas=[(os.path.join(root, "assets"), "assets"), (os.path.join(root, "build", "tesseract"), "assets/tesseract"),
           (os.path.join(root, "LICENSE"), ".")],
    hiddenimports=["PySide6.QtSvg", "PySide6.QtPrintSupport"],
    excludes=["tkinter", "unittest", "pydoc", "networkx", "onnxruntime", "pandas", "PIL", "matplotlib", "setuptools", "pip",
              "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL", "PySide6.QtSql", "PySide6.QtTest"],
)
# Qt parts that the program never loads
drop = ("qt6qml", "qt6quick", "qt6opengl", "qt6network", "qt6pdf", "qt6virtualkeyboard", "opengl32sw", "/translations/", "/tls/", "/networkinformation/",
        "/generic/", "/platforminputcontexts/", "qdirect2d", "qpdf.dll", "/qmltooling/", "pymupdf/layout/resources/", "mupdf-devel", "/icuuc.dll", "libicu")
ours = {n.lower() for n in os.listdir(os.path.join(root, "build", "tesseract"))}


def keep(t):
    name = "/" + t[0].replace("\\", "/").lower()
    # Tesseract's libraries belong beside tesseract.exe only
    return not any(d in name for d in drop) and not (name.count("/") == 1 and name[1:] in ours)


a.binaries = [t for t in a.binaries if keep(t)]
a.datas = [t for t in a.datas if keep(t)]

exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Qalam", console=False, upx=False,
          icon=os.path.join(root, "assets", "app.ico"), version=os.path.join(root, "packaging", "version.txt"))
COLLECT(exe, a.binaries, a.datas, name="Qalam", upx=False)
