# PyInstaller: одна папка с приложением S.B.STUDIO (Windows / macOS / Linux).
# Перед сборкой скрипт ОС кладёт Tesseract в build/tesseract/ (программа + tessdata rus, eng, osd).
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")

VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
assert re.match(r"^\d+\.\d+\.\d+$", VERSION), f"VERSION: {VERSION!r}"
datas = [
    (str(ROOT / "VERSION"), "."),
    (str(ROOT / "static"), "static"),
    (str(ROOT / "fonts"), "fonts"),
    (str(ROOT / "assets"), "assets"),
]
# шаблоны Word/PowerPoint и библиотека PDFium
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs
for pkg in ("docx", "pptx", "openpyxl", "xlrd", "olefile"):
    datas += collect_data_files(pkg)
datas += collect_data_files("pypdfium2_raw") + collect_data_files("pypdfium2")
pdfium_bins = collect_dynamic_libs("pypdfium2_raw")
tess = ROOT / "build" / "tesseract"
if tess.exists() and not sys.platform.startswith("linux"):  # на Linux — системный tesseract-ocr (зависимость пакета)
    datas.append((str(tess), "tesseract"))

hidden = ["webview", "selftest", "pdfcore", "convert", "office2pdf", "printing", "docx", "openpyxl", "pptx", "xlrd", "olefile"]
if sys.platform.startswith("linux"):
    hidden += ["webview.platforms.qt", "qtpy", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtWebChannel"]
elif IS_WIN:
    hidden += ["webview.platforms.edgechromium", "webview.platforms.winforms", "clr_loader", "pythonnet"]
else:
    hidden += ["webview.platforms.cocoa"]

excludes = ["tkinter", "matplotlib", "IPython", "pytest", "pymupdf", "fitz", "pdf2docx", "cv2"]  # AGPL/лишнее — не брать
if not sys.platform.startswith("linux"):
    excludes += ["PySide6", "shiboken6", "qtpy"]  # на Windows/macOS окно на системном движке, Qt не нужен
else:
    excludes += ["PyQt5", "PyQt6"]

a = Analysis([str(ROOT / "packaging" / "launcher.py")], pathex=[str(ROOT)], datas=datas, binaries=pdfium_bins,
             hiddenimports=hidden, excludes=excludes)

if sys.platform.startswith("linux"):
    # Переносимость между дистрибутивами:
    #  * системные библиотеки (glib, X11, nss, fontconfig…) НЕ кладём — берутся из системы клиента
    #    (иначе пакет требует glibc сборочной машины и ломается на других дистрибутивах);
    #  * из Qt оставляем только то, что нужно окну с WebEngine (без 3D, графиков, мультимедиа…).
    import os, subprocess, re as _re
    SP = [str(Path(p).resolve()) for p in sys.path if "site-packages" in p] + [str(Path(sys.base_prefix).resolve())]
    def _ours(src):
        s = str(Path(src).resolve())
        return any(s.startswith(p) for p in SP) or s.startswith(str(ROOT))
    QT_KEEP_PLUGINS = ("platforms/", "xcbglintegrations/", "imageformats/", "tls/", "wayland-", "platforminputcontexts/",
                       "egldeviceintegrations/", "iconengines/", "generic/")
    def _keep_qt(dest):
        d = dest.replace("\\", "/")
        if "/Qt/qml/" in d or d.endswith("/Qt/qml"):
            return False
        if "/Qt/plugins/" in d:
            return any(k in d for k in QT_KEEP_PLUGINS)
        return True
    a.binaries = [b for b in a.binaries if _ours(b[1]) and _keep_qt(b[0])]
    a.datas = [d for d in a.datas if _keep_qt(d[0])]
    # Qt-библиотеки: только замыкание зависимостей того, что реально используется
    def _needed(path):
        try:
            out = subprocess.run(["readelf", "-d", path], capture_output=True, text=True,
                                 env=dict(os.environ, LC_ALL="C", LANG="C")).stdout
        except Exception:
            return []
        return _re.findall(r"\(NEEDED\)\s+Shared library: \[(.+?)\]", out)
    by_name = {}
    for b in a.binaries:
        by_name.setdefault(Path(b[0]).name, b)
    roots = [b for b in a.binaries if not Path(b[0]).name.startswith("libQt6")]
    keep, stack = set(), [b[1] for b in roots]
    seen = set()
    while stack:
        src = stack.pop()
        if src in seen:
            continue
        seen.add(src)
        for n in _needed(src):
            if n.startswith("libQt6") and n in by_name and n not in keep:
                keep.add(n)
                stack.append(by_name[n][1])
    keep |= {"libQt6WebEngineCore.so.6", "libQt6XcbQpa.so.6", "libQt6WaylandClient.so.6", "libQt6DBus.so.6"}
    a.binaries = [b for b in a.binaries if not Path(b[0]).name.startswith("libQt6") or Path(b[0]).name in keep]

pyz = PYZ(a.pure)
icon = str(ROOT / "assets" / ("icon.ico" if IS_WIN else "icon.icns" if IS_MAC else "icon.png"))
win_version = None
if IS_WIN:  # свойства KStudio.exe («Подробно»): версия из VERSION
    nums = ", ".join(VERSION.split(".") + ["0"])
    win_version = ROOT / "build" / "version-win.txt"
    win_version.parent.mkdir(exist_ok=True)
    win_version.write_text((ROOT / "packaging" / "windows" / "version.txt").read_text(encoding="utf-8")
                           .replace("@VERSION_TUPLE@", nums).replace("@VERSION@", VERSION), encoding="utf-8")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="KStudio", console=False, icon=icon,
          version=str(win_version) if win_version else None)
coll = COLLECT(exe, a.binaries, a.datas, name="KStudio")
if IS_MAC:
    app = BUNDLE(coll, name="S.B.STUDIO.app", icon=icon, bundle_identifier="app.kulpdfstudio.editor",
                 info_plist={
                     "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION, "NSHighResolutionCapable": True,
                     "CFBundleDocumentTypes": [{"CFBundleTypeName": "PDF", "CFBundleTypeRole": "Editor",
                                                "LSItemContentTypes": ["com.adobe.pdf"], "LSHandlerRank": "Alternate"},
                                               {"CFBundleTypeName": "Office", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
                                                "LSItemContentTypes": ["org.openxmlformats.wordprocessingml.document", "com.microsoft.word.doc",
                                                                       "org.openxmlformats.spreadsheetml.sheet", "com.microsoft.excel.xls",
                                                                       "org.openxmlformats.presentationml.presentation",
                                                                       "com.microsoft.powerpoint.ppt", "public.rtf",
                                                                       "org.oasis-open.opendocument.text"]}],
                 })

if sys.platform.startswith("linux"):
    _qt = sorted(Path(b[0]).name for b in a.binaries if Path(b[0]).name.startswith("libQt6"))
    print("Qt-библиотек в пакете:", len(_qt))
    assert "libQt6Core.so.6" in _qt and "libQt6WebEngineCore.so.6" in _qt, "Qt не попал в пакет"
