"""PDF-редактор: локальный веб-сервер на Flask + свободное ядро pdfcore (PDFium + pikepdf).

Запуск: ./run.sh  (или .venv/bin/python server.py), затем открыть http://127.0.0.1:8765
"""
import base64
import copy
import hmac
import io
import logging
import math
import os
import re
import shutil
import sys
import subprocess
import tempfile
import zipfile
import statistics
import uuid
from collections import Counter
from pathlib import Path

import pdfcore as pymupdf  # свободное ядро с интерфейсом, как у PyMuPDF
from flask import Flask, abort, jsonify, request, send_file, send_from_directory

# В собранном приложении (PyInstaller) ресурсы лежат во временной папке пакета
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
# окна консоли для tesseract/LibreOffice на Windows не показываем
NO_WINDOW = {"creationflags": 0x08000000} if IS_WIN else {}
# Настольный режим: сервер принимает запросы только от своего окна (секретный токен)
TOKEN = os.environ.get("PDFSTUDIO_TOKEN")
def _read_version():
    """Версия из файла VERSION (один источник для всех сборок: packaging/set_version.py)."""
    try:
        return (BASE / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


VERSION = _read_version()
OUR = "PEd"  # префикс имён шрифтов, которые вставляет редактор
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024

# Свои шрифты (Liberation) идут первыми — так результат одинаков на Windows, macOS и Linux
FONT_DIRS = [str(BASE / "fonts"), "/usr/share/fonts/truetype/liberation2", "/usr/share/fonts/truetype/liberation",
             "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "C:/Windows/Fonts",
             "/Library/Fonts", "/System/Library/Fonts/Supplemental"]
FONT_FILES = {
    # Liberation — те же размеры букв, что у Arial / Times New Roman / Courier New
    "sans": ["LiberationSans-Regular.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "sans-bold": ["LiberationSans-Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
    "serif": ["LiberationSerif-Regular.ttf", "times.ttf", "DejaVuSerif.ttf"],
    "serif-bold": ["LiberationSerif-Bold.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf"],
    "mono": ["LiberationMono-Regular.ttf", "cour.ttf", "DejaVuSansMono.ttf"],
}
pymupdf.FONT_SEARCH[:] = FONT_DIRS
MAX_UNDO = 30
DOCS = {}  # id -> {"doc": Document, "name": str, "undo": [bytes], "redo": [bytes], "ocr": {page: words}}


def find_font(kind):
    for f in FONT_FILES[kind]:
        for d in FONT_DIRS:
            p = Path(d) / f
            if p.exists():
                return str(p)
    return None


_FONTS = {}


def font_obj(kind):
    if kind not in _FONTS:
        ff = find_font(kind)
        _FONTS[kind] = pymupdf.Font(fontfile=ff or find_font("sans"))
    return _FONTS[kind]


def font_kind(fontname, flags, bold=None):
    name = (fontname or "").lower()
    if "mono" in name or "courier" in name or flags & 8:
        base = "mono"
    elif "times" in name or "serif" in name and "sans" not in name or flags & 4:
        base = "serif"
    else:
        base = "sans"
    is_bold = bold if bold is not None else ("bold" in name or bool(flags & 16))
    if is_bold and base != "mono":
        base += "-bold"
    return base


def _tess_env(exe):
    env = dict(os.environ)
    # Без ограничения каждый процесс Tesseract запускает OpenMP-потоки на все ядра; параллельные
    # процессы (рус+англ и англ, несколько страниц, ячейки таблиц) забивают процессор, и распознавание
    # замедляется в десятки раз вплоть до таймаута. Один поток на процесс быстрее и стабильнее.
    env["OMP_THREAD_LIMIT"] = "1"
    own = BASE / "tesseract"
    if str(exe).startswith(str(own)):
        if (own / "tessdata").exists():
            env["TESSDATA_PREFIX"] = str(own / "tessdata")
        if (own / "lib").exists():
            env["LD_LIBRARY_PATH"] = str(own / "lib") + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    return env


def _tesseract():
    """Tesseract: сначала встроенный в приложение, потом установленный в системе.
    Каждый кандидат проверяем запуском: битая или несовместимая программа пропускается."""
    exe = "tesseract.exe" if IS_WIN else "tesseract"
    cands = [BASE / "tesseract" / exe, shutil.which("tesseract"),
             r"C:\Program Files\Tesseract-OCR\tesseract.exe", "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"]
    for c in cands:
        if not c or not Path(c).exists():
            continue
        try:
            r = subprocess.run([str(c), "--list-langs"], capture_output=True, text=True, timeout=20,
                               env=_tess_env(c), **NO_WINDOW)
        except Exception:
            continue
        langs = set((r.stdout + r.stderr).split())
        if r.returncode == 0 and "eng" in langs:
            return str(c), ("rus+eng" if "rus" in langs else "eng")
    return None, None


TESSERACT, OCR_LANG = _tesseract()


def tesseract_ok():
    return TESSERACT is not None


def find_soffice():
    """LibreOffice для Office → PDF (в приложение не встраиваем — он большой)."""
    for n in ("soffice", "libreoffice"):
        if shutil.which(n):
            return shutil.which(n)
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice", "/opt/libreoffice/program/soffice",
              "/snap/bin/libreoffice"):
        if Path(p).exists():
            return p
    return None


def get(doc_id):
    st = DOCS.get(doc_id)
    if not st:
        abort(404, "Документ не открыт")
    return st


def snapshot(st, keep_ocr=False):
    """Сохранить состояние для отмены. Распознанный текст сканов храним вместе с ним,
    чтобы после правки и отмены не распознавать страницу заново."""
    st["undo"].append((st["doc"].tobytes(), copy.deepcopy(st["ocr"])))
    st["undo"] = st["undo"][-MAX_UNDO:]
    st["redo"].clear()
    st["rev"] = st.get("rev", 0) + 1
    if not keep_ocr:
        ocr_cancel(st)  # страница меняется — фоновое распознавание устарело
        st["ocr"].clear()
        st.pop("skew", None)


def reload(st, data):
    st["doc"].close()
    st["doc"] = pymupdf.open(stream=data, filetype="pdf")
    ocr_cancel(st)
    st["ocr"].clear()
    st.pop("skew", None)


def info(doc_id):
    st = DOCS[doc_id]
    doc = st["doc"]
    return {
        "id": doc_id,
        "name": st["name"],
        "pages": [{"w": p.rect.width, "h": p.rect.height, "scan": is_scan(p)} for p in doc],
        "path": st.get("path"),
        "canUndo": bool(st["undo"]),
        "canRedo": bool(st["redo"]),
        "ocr": tesseract_ok(),
    }


def is_scan(page):
    """Скан = страница, большую часть которой занимает картинка.
    (После правок на скане появляется текст, но страница остаётся сканом.)"""
    if not page.get_images():
        return False
    area = abs(page.rect)
    big = any(abs(pymupdf.Rect(i["bbox"]) & page.rect) >= 0.6 * area for i in page.get_image_info())
    if not big:
        return False
    # Текст, который вписал сам редактор (шрифты с префиксом OUR), не считаем «родным».
    def norm(n):
        n = n.split("+", 1)[-1].lower()
        for t in (" ", "-", ",", "regular"):
            n = n.replace(t, "")
        return n

    ours = {}
    for f in page.get_fonts():
        ours.setdefault(norm(f[3]), set()).add(f[4].startswith(OUR))
    native = 0
    for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in b.get("lines", []):
            for sp in line["spans"]:
                mine = ours.get(norm(sp["font"]))
                if not (mine and all(mine)):
                    native += len(sp["text"].strip())
    return native < 20


def hex_to_rgb(h):
    h = (h or "#000000").lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def int_to_hex(c):
    return "#%06x" % (c or 0)


def bg_color(page, rect):
    """Цвет фона под прямоугольником: самый частый цвет внутри него и по краю.
    Раньше брался только край — в ячейке таблицы он попадал на линии рамки, и под исправленным
    текстом появлялась серая или чёрная плашка. Цвета группируются (на сканах фон с шумом)."""
    r = pymupdf.Rect(rect) + (-1, -1, 1, 1)
    r &= page.rect
    if r.is_empty:
        return (1, 1, 1)
    pix = page.get_pixmap(clip=r, dpi=96, alpha=False)
    w, h = pix.width, pix.height
    groups = {}
    for y in range(h):
        for x in range(w):
            c = pix.pixel(x, y)[:3]
            key = (c[0] >> 4, c[1] >> 4, c[2] >> 4)
            g = groups.setdefault(key, [0, 0, 0, 0])
            g[0] += 1; g[1] += c[0]; g[2] += c[1]; g[3] += c[2]
    if not groups:
        return (1, 1, 1)
    n, rs, gs, bs = max(groups.values(), key=lambda g: g[0])
    return (rs / n / 255, gs / n / 255, bs / n / 255)


def text_color_in(page, rect, bg):
    """Для сканов: цвет букв — среднее по самым «контрастным» к фону пикселям
    (края букв сглажены и бледнее, их отбрасываем)."""
    pix = page.get_pixmap(clip=rect, dpi=150, alpha=False)
    bgi = tuple(int(v * 255) for v in bg)
    px = []
    for y in range(pix.height):
        for x in range(pix.width):
            p = pix.pixel(x, y)[:3]
            d = sum(abs(a - b) for a, b in zip(p, bgi))
            if d > 120:
                px.append((d, p))
    if not px:
        return "#000000"
    px.sort(reverse=True)
    top = [p for _, p in px[: max(1, len(px) // 20)]]
    return "#%02x%02x%02x" % tuple(sum(c[i] for c in top) // len(top) for i in range(3))


DESCENDERS = set("gjpqyрудфщцзДЦЩ")


def ocr_size(text, h):
    """Высота рамки распознанной строки -> кегль шрифта и смещение базовой линии от низа."""
    if any(ch in DESCENDERS for ch in text):
        size = h / 0.95
        return size, size * 0.22
    return h / 0.73, 0.0


OCR_DPI = 300
JUNK = set("|!:;.,'\"`°~_-—=+*«»()[]{}<>/\\")


def stroke_width(pix, x0, y0, x1, y1):
    """Средняя толщина вертикальных штрихов букв (в пикселях): медиана длин
    горизонтальных серий тёмных пикселей. У жирного шрифта она заметно больше."""
    x0, y0 = max(int(x0), 0), max(int(y0), 0)
    x1, y1 = min(int(x1), pix.width - 1), min(int(y1), pix.height - 1)
    runs = []
    for y in range(y0 + (y1 - y0) // 4, y1 - (y1 - y0) // 4, 2):  # средняя часть строки
        run = 0
        for x in range(x0, x1):
            r, g, b = pix.pixel(x, y)[:3]
            if r + g + b < 330:
                run += 1
            elif run:
                runs.append(run); run = 0
        if run:
            runs.append(run)
    return statistics.median(runs) if len(runs) >= 6 else 0


def dark_mask(img):
    import numpy as np
    return np.asarray(img.convert("L")) < 110


def ink_baseline(dark, x0, y0, x1, y1):
    """Базовая линия строки по самим буквам (в пикселях картинки) или None.
    Рамка распознавания захватывает соринки и точки под строкой — тогда её низ ниже букв,
    и новый текст при правке съезжал вниз. Низ плотной полосы строки — это низ букв без выносных."""
    import numpy as np
    H, W = dark.shape
    x0, x1 = max(int(x0), 0), min(int(x1), W)
    y0, y1 = max(int(y0), 0), min(int(y1) + 1, H)
    if x1 - x0 < 4 or y1 - y0 < 6:
        return None
    rows = dark[y0:y1, x0:x1].sum(axis=1)
    if rows.max() <= 0:
        return None
    dense = np.flatnonzero(rows >= rows.max() * 0.3)
    return y0 + int(dense[-1]) + 1


def word_inks(img, boxes, dark=None):
    """Толщина штрихов для каждого прямоугольника (в пикселях картинки): среднее по средней
    половине длин горизонтальных серий тёмных пикселей в средней полосе строки.
    Точнее медианы по целой строке: отличает жирные слова от обычных в одной строке."""
    import numpy as np
    if dark is None:
        dark = dark_mask(img)
    H, W = dark.shape
    out = []
    for x0, y0, x1, y1 in boxes:
        x0, x1 = max(int(x0), 0), min(int(x1), W)
        y0, y1 = max(int(y0), 0), min(int(y1), H)
        h = y1 - y0
        sub = dark[y0 + h // 4: y1 - h // 4, x0:x1]
        if sub.size == 0:
            out.append(0.0)
            continue
        pad = np.zeros((sub.shape[0], 1), dtype=np.int8)
        d = np.diff(np.hstack([pad, sub.astype(np.int8), pad]), axis=1)
        runs = np.sort(np.flatnonzero(d.ravel() == -1) - np.flatnonzero(d.ravel() == 1))
        if len(runs) < 6:
            out.append(0.0)
            continue
        q = len(runs) // 4
        out.append(float(runs[q:len(runs) - q].mean()))
    return out


def _tsv_words(stdout):
    out = []
    for row in stdout.decode("utf-8", errors="ignore").splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        out.append({"key": (c[1], c[2], c[3], c[4]), "box": tuple(int(v) for v in c[6:10]),
                    "conf": float(c[10]), "text": c[11].strip()})
    return out


def _gray(pix, x0, y0, x1, y1):
    """Кусок картинки как матрица яркостей 0..255."""
    n, w, s = pix.n, pix.width, pix.samples
    rows = []
    for y in range(max(y0, 0), min(y1, pix.height)):
        base = y * w * n
        rows.append([sum(s[base + x * n: base + x * n + min(n, 3)]) // min(n, 3)
                     for x in range(max(x0, 0), min(x1, w))])
    return rows


def _shape(rows, gw=48, gh=12):
    """Обрезать по чернилам и уменьшить до сетки gw x gh (доля тёмных пикселей в клетке)."""
    dark = [[v < 140 for v in r] for r in rows]
    ys = [y for y, r in enumerate(dark) if any(r)]
    xs = [x for x in range(len(dark[0]) if dark else 0) if any(r[x] for r in dark)]
    if not ys or not xs:
        return None
    y0, y1, x0, x1 = ys[0], ys[-1] + 1, xs[0], xs[-1] + 1
    g = []
    for gy in range(gh):
        a, b = y0 + (y1 - y0) * gy // gh, max(y0 + (y1 - y0) * (gy + 1) // gh, y0 + (y1 - y0) * gy // gh + 1)
        for gx in range(gw):
            c, d = x0 + (x1 - x0) * gx // gw, max(x0 + (x1 - x0) * (gx + 1) // gw, x0 + (x1 - x0) * gx // gw + 1)
            cells = [dark[y][x] for y in range(a, b) for x in range(c, d)]
            g.append(sum(cells) / len(cells))
    return g


def _render_shape(text, kind):
    d = pymupdf.open()
    f = font_obj(kind)
    size = 60
    w = f.text_length(text, fontsize=size) + 20
    p = d.new_page(width=w, height=size * 1.6)
    ff = find_font(kind)
    p.insert_font(fontname="F", fontfile=ff) if ff else None
    p.insert_text((10, size * 1.15), text, fontsize=size, fontname="F" if ff else "tiro")
    pix = p.get_pixmap(dpi=72, alpha=False)
    return _shape(_gray(pix, 0, 0, pix.width, pix.height))


def _similar(a, b):
    if not a or not b:
        return 0
    return sum(min(x, y) for x, y in zip(a, b)) / max(sum(max(x, y) for x, y in zip(a, b)), 1e-6)


CYR = set("абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")


def _pick_word(pix, w, eng, kind):
    """Tesseract с русским словарём читает латиницу как кириллицу (SFF -> ЗЕЕ).
    Если английское прочтение уверенное и отличается — сравниваем оба варианта
    с картинкой слова и берём тот, что больше похож."""
    if not eng or eng["text"] == w["text"] or eng["conf"] < 55:
        return w["text"]
    if not any(ch in CYR for ch in w["text"]) or any(ch in CYR for ch in eng["text"]):
        return w["text"]
    if any(ch in CYR and ch.islower() for ch in w["text"]):
        return w["text"]  # строчные русские буквы (2026г.) — это точно русский
    if not all(ch.isascii() and (ch.isalnum() or ch in "-./+") for ch in eng["text"]):
        return w["text"]
    x, y, ww, hh = w["box"]
    img = _shape(_gray(pix, x - 1, y - 1, x + ww + 1, y + hh + 1))
    s_rus = _similar(img, _render_shape(w["text"], kind))
    s_eng = _similar(img, _render_shape(eng["text"], kind))
    return eng["text"] if s_eng > s_rus + 0.02 else w["text"]


LOOKALIKE = str.maketrans("ABCEHKMOPTXaceopxy", "АВСЕНКМОРТХасеорху")


def _cyr_fix(words):
    """Обратная ошибка: русское слово из «похожих» букв прочитано латиницей (OcOO, Ha).
    Если в строке есть русские слова — переводим такие слова в кириллицу."""
    if not any(any(ch in CYR for ch in w[4]) for w in words):
        return words
    out = []
    for w in words:
        t = w[4]
        letters = [ch for ch in t if ch.isalpha()]
        if letters and all(ch.isascii() for ch in letters) and all(ch in "ABCEHKMOPTXaceopxy" for ch in letters):
            t = t.translate(LOOKALIKE)
        out.append(w[:4] + (t,))
    return out


# Метки реквизитов, которые Tesseract читает латиницей целиком (ИНН -> HHH, Тел. -> Ten.).
# В такой строке нет русских букв, и _cyr_fix её не трогает.
LABELS = ("ИНН", "КПП", "БИК", "ОКПО", "ОКАТО", "ОКТМО", "ОГРН", "ОГРНИП", "Тел", "Тел/факс", "Факс", "Моб")
# какие латинские буквы и цифры на скане выглядят как русские
LOOK = {"A": "А", "B": "ВБ", "C": "С", "E": "Е", "H": "НИ", "K": "К", "M": "М", "N": "ИН", "O": "О0", "P": "Р",
        "T": "Т", "X": "Х", "Y": "У", "a": "а", "b": "бв", "c": "с", "e": "е", "k": "к", "l": "л", "m": "м", "n": "лпи",
        "o": "о", "p": "р", "r": "г", "u": "и", "x": "х", "y": "у", "0": "О", "6": "б", "3": "З", "/": "/"}


def _label_fix(words, cyr_page):
    """На русской странице латинское слово перед числом, похожее по буквам на метку реквизита
    (HHH 00903201610033, Ten. +996 ...), заменить на метку. Только если за ним идут цифры —
    обычные английские слова (Gen, SFF) не трогаем."""
    if not cyr_page:
        return words
    out = list(words)
    for i, w in enumerate(words[:-1]):
        t = w[4]
        core = t.rstrip(".:")
        if not core or core in LABELS or not all(ch.isascii() or ch in CYR for ch in core) \
                or all(ch in CYR for ch in core if ch.isalpha()):
            continue
        nxt = words[i + 1][4]
        if sum(ch.isdigit() for ch in nxt) < 3:
            continue
        for lab in LABELS:
            if len(lab) == len(core) and all(a == b or b.upper() in LOOK.get(a, "") or b in LOOK.get(a, "")
                                              for a, b in zip(core, lab)):
                out[i] = w[:4] + (lab + t[len(core):],)
                break
    return out


def ocr_page(page):
    """Распознать скан через Tesseract (TSV). Возвращает фрагменты строк:
    слова одной строки склеиваются, а большой разрыв (колонка таблицы) — новый фрагмент.
    Координаты — как на экране (с учётом поворота страницы)."""
    return ocr_finish(*ocr_start(page))


def _tess_input(png):
    """Картинка для Tesseract во временном файле: чтение из stdin есть не во всех сборках (macOS)."""
    fd, path = tempfile.mkstemp(suffix=".png", prefix="kulpdf-ocr-")
    with os.fdopen(fd, "wb") as f:
        f.write(png)
    return path


SPECK_MAX = 0.0005  # доля пикселей в мелких пятнах, выше которой скан считаем «в точку» (5 на 10 000)
SPECK_MIN_PIXELS = 30  # и не меньше стольких пикселей: пара пылинок в ячейке таблицы — не шум


def _box_sum(a, r):
    """Сумма по окну (2r+1)×(2r+1) вокруг каждого пикселя для маски 0/1. Окно раскладываем
    на строки и столбцы и складываем сдвиги в uint8 (максимум 25 помещается) — это в разы
    быстрее интегрального изображения в int32 на странице 300 dpi."""
    import numpy as np
    h, w = a.shape
    p = np.pad(a.astype(np.uint8), r)
    k = 2 * r + 1
    rows = p[0:h, :].copy()
    for i in range(1, k):
        rows += p[i:i + h, :]
    out = rows[:, 0:w].copy()
    for j in range(1, k):
        out += rows[:, j:j + w]
    return out


def speck_share(g):
    """Точечный шум: доля пикселей в пятнах до 2×2 с пустым кольцом 5×5 вокруг
    (тёмные точки на бумаге и светлые в буквах). Точки, запятые и точки над «i» крупнее —
    их не считаем. Пятна до 2×2 ловят шум и у сканов 150–200 dpi, которые для распознавания
    увеличиваются до 300 dpi без сглаживания (точка становится пятном 1–2 пикселя).
    Возвращает (доля, число пикселей)."""
    import numpy as np
    a = np.asarray(g) < 128
    n = 0
    for m in (a, ~a):
        n3, n5 = _box_sum(m, 1), _box_sum(m, 2)
        n += int((m & (n3 <= 4) & (n5 == n3)).sum())
    return n / max(a.size, 1), n


def ocr_prep(img):
    """Подготовить скан для Tesseract. Возвращает серую картинку или None, если картинку
    лучше отдать как есть (так на обычных сканах точнее).
    1. Неровный фон. Оцениваем по уменьшенной копии: максимум по окрестности и размытие убирают
       буквы. Тень от телефона, виньетка, засветка дают перепад фона в десятки уровней — тогда
       делим картинку на фон и растягиваем контраст, иначе текст пропадает в тёмных краях.
    2. Точечный шум. Если мелких пятен много — медианный фильтр 3×3, при сильном шуме два раза.
       Без шума фильтр не применяется: на чистых сканах он слегка размывает тонкие штрихи."""
    from PIL import Image, ImageFilter, ImageOps
    import numpy as np
    g = img.convert("L")
    if g.width < 64 or g.height < 64:
        return None
    out = None
    small = g.resize((max(1, g.width // 8), max(1, g.height // 8)), Image.BILINEAR)
    bg_small = small.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(6))
    b = np.asarray(bg_small, dtype=np.float32)
    if np.percentile(b, 98) - np.percentile(b, 2) >= 30:
        bg = bg_small.resize(g.size, Image.BILINEAR)
        a = np.asarray(g, dtype=np.float32) / np.maximum(np.asarray(bg, dtype=np.float32), 1.0) * 255.0
        out = ImageOps.autocontrast(Image.fromarray(a.clip(0, 255).astype(np.uint8)), cutoff=1)
    cur = out or g
    for _ in range(2):  # третий проход на тестах уже ничего не добавляет
        share, n = speck_share(cur)
        if share <= SPECK_MAX or n < SPECK_MIN_PIXELS:
            break
        cur = cur.filter(ImageFilter.MedianFilter(3))
        out = cur
    return out


def ocr_start(page, threads=None):
    """Запустить Tesseract (рус+англ и англ) в фоне; результат забирает ocr_finish."""
    pix = page.get_pixmap(dpi=OCR_DPI, alpha=False, ocr=True)
    prep = ocr_prep(pix.img)
    if prep is None:
        src = _tess_input(pix.tobytes("png"))
    else:
        buf = io.BytesIO()
        prep.save(buf, "PNG", compress_level=1)
        src = _tess_input(buf.getvalue())
    env = _tess_env(TESSERACT)
    if threads:
        env["OMP_THREAD_LIMIT"] = str(threads)
    procs = []
    for lang in (OCR_LANG, "eng"):
        p = subprocess.Popen([TESSERACT, src, "stdout", "-l", lang, "--psm", "3", "-c", "tessedit_create_tsv=1"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **NO_WINDOW)
        p._kul_src = src
        procs.append(p)
    return pix, procs


def _join_spaced(ws):
    """Крупный жирный заголовок Tesseract иногда режет на отдельные буквы: «О С О О».
    Три и больше одиночных заглавных букв подряд с небольшими промежутками — одно слово."""
    out, run = [], []

    def flush():
        if len(run) >= 3:
            out.append((run[0][0], min(w[1] for w in run), run[-1][2], max(w[3] for w in run), "".join(w[4] for w in run)))
        else:
            out.extend(run)
        run.clear()

    for w in ws:
        single = len(w[4]) == 1 and w[4].isalpha() and w[4].isupper()
        if single and run and w[0] - run[-1][2] > (w[3] - w[1]) * 0.8:
            flush()
        if single:
            run.append(w)
        else:
            flush()
            out.append(w)
    flush()
    return out


def ocr_finish(pix, procs):
    try:
        outs = [p.communicate(timeout=180) for p in procs]
    finally:
        for p in procs:
            try:
                os.remove(p._kul_src)
            except OSError:
                pass
    if procs[0].returncode != 0:
        raise RuntimeError("Tesseract: " + outs[0][1].decode(errors="ignore")[:300])
    main = _tsv_words(outs[0][0])
    if not main and outs[0][1].strip():
        logging.warning("Tesseract ничего не нашёл: %s", outs[0][1].decode(errors="ignore")[:500])
    eng = _tsv_words(outs[1][0]) if procs[1].returncode == 0 else []

    def match(w):
        x, y, ww, hh = w["box"]
        best, bo = None, 0
        for e in eng:
            ex, ey, ew, eh = e["box"]
            ix = max(0, min(x + ww, ex + ew) - max(x, ex))
            iy = max(0, min(y + hh, ey + eh) - max(y, ey))
            o = ix * iy / max(ww * hh + ew * eh - ix * iy, 1)
            if o > bo:
                best, bo = e, o
        return best if bo > 0.6 else None

    k = 72 / OCR_DPI
    dark = dark_mask(pix.img)
    letters = [ch for w in main for ch in w["text"] if ch.isalpha()]
    cyr_page = bool(letters) and sum(ch in CYR for ch in letters) > len(letters) * 0.5
    lines = {}
    for w in main:
        txt = w["text"]
        if w["conf"] < 30 or all(ch in JUNK for ch in txt):
            continue
        txt = _pick_word(pix, w, match(w), "serif")
        x, y, ww, hh = (v * k for v in w["box"])
        lines.setdefault(w["key"], []).append((x, y, x + ww, y + hh, txt))
    items = []
    for ws in lines.values():
        ws = _join_spaced(_label_fix(_cyr_fix(sorted(ws)), cyr_page))
        hmed = statistics.median(w[3] - w[1] for w in ws)
        segs, cur = [], [ws[0]]
        for w in ws[1:]:
            if w[0] - cur[-1][2] > max(hmed * 2.5, 6):
                segs.append(cur); cur = [w]
            else:
                cur.append(w)
        segs.append(cur)
        for seg in segs:
            x0 = min(w[0] for w in seg); y0 = min(w[1] for w in seg)
            x1 = max(w[2] for w in seg); y1 = max(w[3] for w in seg)
            text = " ".join(w[4] for w in seg)
            size, desc = ocr_size(text, y1 - y0)
            base = y1 - desc
            bl = ink_baseline(dark, x0 / k, y0 / k, x1 / k, y1 / k)
            if bl is not None and y0 + (y1 - y0) * 0.45 <= bl * k < base - 0.3:
                # под строкой соринка: базовая линия выше низа рамки, и кегль по высоте завышен
                if not desc:
                    size = min(size, (bl * k - y0) / 0.73)
                base = bl * k
            if len(text) >= 4:  # по ширине строки точнее, чем по высоте
                tl = font_obj("serif").text_length(text, fontsize=1)
                if tl > 0:
                    size = min(size, (x1 - x0) / tl)
            items.append({
                "bbox": [x0, y0, x1, y1], "text": text, "size": round(size, 1), "color": None, "font": "ocr",
                "bold": False, "origin": [x0, base], "kind": "serif", "view": True,
                "words": [[round(v, 2) for v in w[:4]] + [w[4]] for w in seg],
                "_ink": stroke_width(pix, x0 / k, y0 / k, x1 / k, y1 / k) / max(size, 1),
            })
    # обрывки печатей/подписей: короткие и без нормальных штрихов букв
    items = [it for it in items if not (it["_ink"] == 0 and len(it["text"]) <= 3)]
    # жирность — по каждому слову: толщина штрихов на кегль заметно больше, чем у обычного текста страницы.
    # В строке бывают и обычные, и жирные слова («ОсОО «Компсервис»»): шестой элемент слова (1 — жирное)
    # нужен при правке, чтобы изменённое слово писалось тем же начертанием.
    allw = [(it, w) for it in items for w in it["words"]]
    inks = word_inks(pix.img, [(w[0] / k, w[1] / k, w[2] / k, w[3] / k) for _, w in allw], dark)
    norm = [ink / max(it["size"], 1) for (it, _), ink in zip(allw, inks)]
    base = [n for (it, w), n in zip(allw, norm) if n > 0 and len(w[4]) >= 3]
    med = statistics.median(base) if base else 0
    for (it, w), n in zip(allw, norm):
        w.append(1 if med and n > med * 1.38 and len(w[4]) >= 2 else 0)
    for it in items:
        it.pop("_ink")
        chars = sum(len(w[4]) for w in it["words"])
        bold_chars = sum(len(w[4]) for w in it["words"] if w[5])
        if chars and bold_chars * 2 > chars:
            it["bold"] = True
            it["kind"] = "serif-bold"
            tl = font_obj("serif-bold").text_length(it["text"], fontsize=1)
            if tl > 0 and len(it["text"]) >= 4:
                w = it["bbox"][2] - it["bbox"][0]
                it["size"] = round(min(it["size"] * 1.1, w / tl), 1)
    items.sort(key=lambda it: (round(it["bbox"][1] / 4), it["bbox"][0]))
    return items


def to_view(page, rect=None, point=None):
    """Координаты PDF (без поворота) -> координаты отображаемой страницы."""
    m = page.rotation_matrix
    if rect is not None:
        return list(pymupdf.Rect(rect) * m)
    return list(pymupdf.Point(point) * m)


def from_view_rect(page, r):
    return pymupdf.Rect(r) * page.derotation_matrix


def from_view_point(page, p):
    return pymupdf.Point(p) * page.derotation_matrix


def page_words(st, pno):
    page = st["doc"][pno]
    res = _page_words(st, pno)
    if page.rotation and not res["scan"]:
        res = dict(res, items=[dict(it, bbox=to_view(page, rect=it["bbox"]), origin=to_view(page, point=it["origin"]),
                                    pdfOrigin=it["origin"]) for it in res["items"]])
    return res


PREFETCH_PAGES = 2


def ocr_prefetch(st):
    """Сразу после открытия запускаем Tesseract на первых сканах в фоне (отдельные процессы).
    Сервер тем временем отдаёт картинки страниц, а к первой правке текст уже распознан."""
    if not tesseract_ok():
        return
    jobs = st.setdefault("ocr_jobs", {})
    for pno, page in enumerate(st["doc"]):
        if len(jobs) >= PREFETCH_PAGES:
            break
        if pno in st["ocr"] or pno in jobs or not is_scan(page):
            continue
        try:
            jobs[pno] = ocr_start(page, threads=1)
            scan_skew(st, pno)  # пока Tesseract работает — наклон скана, он нужен при первой правке
        except Exception as e:  # распознаем позже, по запросу
            logging.warning("фоновое распознавание: %s", e)
            break


def ocr_take(st, pno):
    """Результат фонового распознавания страницы, если он ещё годится (страницу не меняли)."""
    job = st.get("ocr_jobs", {}).pop(pno, None)
    return None if job is None else ocr_finish(*job)


def ocr_drop(job):
    pix, procs = job
    for p in procs:
        try:
            p.kill()
            p.communicate(timeout=5)
        except Exception:
            pass
        try:
            os.remove(p._kul_src)
        except OSError:
            pass


def ocr_cancel(st):
    for job in st.pop("ocr_jobs", {}).values():
        ocr_drop(job)


def _ocr_cancel_all():
    for st in list(DOCS.values()):
        ocr_cancel(st)


import atexit  # noqa: E402
atexit.register(_ocr_cancel_all)  # не оставлять временные картинки фонового распознавания


def ocr_many(st, pnos):
    """Распознать несколько сканов сразу: по 4 страницы параллельно."""
    for p in pnos:
        if p not in st["ocr"]:
            items = ocr_take(st, p)
            if items is not None:
                st["ocr"][p] = fill_table_cells(st["doc"][p], items)
    todo = [p for p in pnos if p not in st["ocr"]]
    batch = max(1, min(4, (os.cpu_count() or 2) // 2))
    for k in range(0, len(todo), batch):
        part = todo[k:k + batch]
        started = [(p, ocr_start(st["doc"][p], threads=1 if len(part) > 1 else None)) for p in part]
        for p, job in started:
            st["ocr"][p] = fill_table_cells(st["doc"][p], ocr_finish(*job))


def _page_words(st, pno):
    page = st["doc"][pno]
    items = []
    if not is_scan(page):
        d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
        for b in d["blocks"]:
            for li, line in enumerate(b.get("lines", [])):
                if line["dir"] != (1.0, 0.0):
                    continue  # повёрнутый текст пока не правим
                for sp in line["spans"]:
                    if not sp["text"].strip():
                        continue
                    it = {
                        "bbox": list(sp["bbox"]), "text": sp["text"], "size": round(sp["size"], 2),
                        "color": int_to_hex(sp["color"]), "font": sp["font"],
                        "bold": "bold" in sp["font"].lower() or bool(sp["flags"] & 16),
                        "origin": list(sp["origin"]), "kind": font_kind(sp["font"], sp["flags"]),
                    }
                    # слова фрагмента: при правке перерисовываются только изменённые слова,
                    # остальные остаются как были (свой шрифт, отступы, табуляция в списках)
                    ws = [[round(v, 2) for v in w[:4]] + [w[4]] for w in sp.get("words", [])] if page.rotation == 0 else []
                    if ws and " ".join(w[4] for w in ws) == " ".join(sp["text"].split()):
                        it["words"] = ws
                    items.append(it)
        return {"scan": False, "items": items}
    if not tesseract_ok():
        return {"scan": True, "items": [], "ocrMissing": True}
    if pno not in st["ocr"]:
        raw = ocr_take(st, pno)
        items = fill_table_cells(page, raw if raw is not None else ocr_page(page))
        st["ocr"][pno] = items
        ocr_prefetch(st)  # следующий скан — заранее
    return {"scan": True, "items": st["ocr"][pno]}


def scan_skew(st, pno):
    """Наклон текста на скане, в градусах: >0 — строки опускаются вправо (скан повёрнут по часовой).
    Ищем угол, при котором строки становятся строго горизонтальными (резче всего профиль строк)."""
    cache = st.setdefault("skew", {})
    if pno in cache:
        return cache[pno]
    ang = 0.0
    try:
        import numpy as np
        from PIL import Image
        pix = st["doc"][pno].get_pixmap(dpi=100)
        im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
        ink = im.point(lambda v: 255 if v < 150 else 0)
        if np.asarray(ink).mean() > 0.3:  # почти пустая страница — наклон не определить
            def score(a):
                r = np.asarray(ink.rotate(a, resample=Image.NEAREST, fillcolor=0), dtype=np.float32).sum(axis=1)
                return float(np.square(np.diff(r)).sum())
            best = max((score(a), a) for a in [x * 0.5 for x in range(-12, 13)])[1]
            best = max((score(a), a) for a in [best + x * 0.1 for x in range(-5, 6)])[1]
            best = max((score(a), a) for a in [best + x * 0.02 for x in range(-5, 6)])[1]
            # поворот картинки против часовой на best выпрямляет строки → текст наклонён по часовой на best
            ang = round(best, 2) if abs(best) >= 0.25 else 0.0
    except Exception:
        logging.getLogger("k-studio").exception("наклон скана")
    cache[pno] = ang
    return ang


def write_text(page, origin, text, size, color, kind, upright=False, skew=0.0):
    """origin — точка базовой линии в координатах PDF (без поворота).
    upright=True: текст ровно по экрану даже на повёрнутой странице (для вставки).
    upright=False: в том же направлении, что и исходный текст страницы (для правки)."""
    ff = find_font(kind) or find_font("sans")
    fname = OUR + kind.replace("-", "")
    if ff:
        page.insert_font(fontname=fname, fontfile=ff)
    else:
        fname = "helv"
    rot = page.rotation if upright else 0
    disp = pymupdf.Point(origin) * page.rotation_matrix
    for i, ln in enumerate(text.split("\n")):
        if rot:
            pt = (disp + (0, i * size * 1.2)) * page.derotation_matrix
        else:
            pt = pymupdf.Point(origin) + (0, i * size * 1.2)
        page.insert_text(pt, ln, fontsize=size, fontname=fname, color=hex_to_rgb(color), rotate=rot - skew)


@app.get("/")
def index():
    return send_from_directory(BASE / "static", "index.html")


@app.get("/static/<path:p>")
def static_files(p):
    return send_from_directory(BASE / "static", p)


@app.post("/api/open")
def api_open():
    f = request.files.get("file")
    if not f:
        abort(400, "Нет файла")
    return open_bytes(f.read(), f.filename or "document.pdf", request.form.get("password"))


def open_bytes(data, name, pw=None, path=None):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:
        abort(400, f"Не удалось открыть PDF: {e}")
    if doc.needs_pass:
        if not pw:
            return jsonify({"error": "PDF защищён паролем", "needPassword": True}), 401
        if not doc.authenticate(pw):
            return jsonify({"error": "Неверный пароль", "needPassword": True}), 401
        # дальше работаем с расшифрованной копией (при сохранении пароль можно поставить заново)
        doc = pymupdf.open(stream=doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE), filetype="pdf")
    doc_id = uuid.uuid4().hex[:12]
    DOCS[doc_id] = {"doc": doc, "name": name, "undo": [], "redo": [], "ocr": {}, "path": path}
    res = info(doc_id)
    ocr_prefetch(DOCS[doc_id])
    res["path"] = path
    return jsonify(res)


# ---------- настольный режим (окно приложения) ----------

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def _same_token(v):
    """Сравнение токена за постоянное время: по времени ответа токен не подобрать."""
    return bool(TOKEN) and isinstance(v, str) and hmac.compare_digest(v.encode(), TOKEN.encode())


@app.before_request
def _check_token():
    """В настольном режиме сервер слушает только 127.0.0.1 и отвечает лишь своему окну:
    другие программы и сайты не знают токена и не могут читать или писать файлы через него."""
    # DNS rebinding: чужой сайт направляет своё имя на 127.0.0.1 и ходит к нам как к «себе».
    # Настоящие запросы окна и браузера приходят только на локальное имя.
    host = (request.host or "").rsplit(":", 1)[0] if not (request.host or "").startswith("[") \
        else (request.host or "").split("]")[0] + "]"
    if host not in LOCAL_HOSTS:
        abort(403, "Нет доступа")
    # CSRF: запрос, отправленный со страницы другого сайта, браузер помечает его Origin.
    origin = request.headers.get("Origin")
    if origin is not None and origin != request.host_url.rstrip("/"):
        abort(403, "Нет доступа")
    if not TOKEN:
        return None
    if request.path == "/" and _same_token(request.args.get("t")):
        return None
    if _same_token(request.cookies.get("pst")):
        return None
    abort(403, "Нет доступа")


# Окно показывает только свой код: даже если в PDF найдут способ подсунуть разметку,
# браузер не выполнит чужой скрипт, не загрузит ничего извне и не отправит данные наружу.
# 'unsafe-eval' нужен мосту pywebview (собирает window.pywebview.api через new Function) на всех ОС.
# 'unsafe-inline' для скриптов НЕ разрешён: вставленные <script> и onerror= не выполнятся.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; frame-src 'self' blob:")


@app.after_request
def _set_token_cookie(resp):
    if TOKEN and request.path == "/" and _same_token(request.args.get("t")):
        resp.set_cookie("pst", TOKEN, httponly=True, samesite="Strict")
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    # COOP/CORP не ставим: в Windows (WebView2) COOP переводит страницу в новый процесс,
    # и окно теряет мост chrome.webview — «Открыть» и «Сохранить» перестают работать
    if request.path == "/" or request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"  # токен и документы не оседают в кеше
    return resp


def _desktop_only():
    if not TOKEN:
        abort(404)


@app.get("/api/env")
def api_env():
    return jsonify({"desktop": bool(TOKEN), "office": find_soffice() is not None, "ocr": tesseract_ok(),
                    "ocrLang": OCR_LANG, "platform": "win" if IS_WIN else "mac" if IS_MAC else "linux",
                    "version": VERSION,
                    "recovery": [{"key": r["key"], "name": r["name"], "time": r["time"]} for r in RECOVERED]})


@app.post("/api/open-path")
def api_open_path():
    _desktop_only()
    j = request.get_json()
    p = Path(j["path"])
    if p.suffix.lower() != ".pdf" or not p.is_file():
        abort(400, "Это не PDF-файл")
    return open_bytes(p.read_bytes(), p.name, j.get("password"), str(p))


def _write_atomic(path, data):
    """Записать файл через временный — если что-то пойдёт не так, старый файл останется целым."""
    path = Path(path)
    tmp = path.with_name(path.name + ".pdfstudio-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


@app.post("/api/<doc_id>/save-path")
def api_save_path(doc_id):
    _desktop_only()
    st = get(doc_id)
    j = request.get_json()
    path = Path(j["path"])
    if path.suffix.lower() != ".pdf":
        path = path.with_suffix(".pdf")
    try:
        _write_atomic(path, pdf_bytes(st["doc"], j.get("password")))
    except PermissionError:
        abort(400, f"Нет прав на запись: {path}. Файл открыт в другой программе или папка защищена.")
    if not j.get("password"):
        st["path"], st["name"] = str(path), path.name
    st["saved_rev"] = st.get("rev", 0)
    _drop_recovery(doc_id)
    return jsonify({"path": str(path), "name": path.name})


# ---------- автосохранение и восстановление после сбоя ----------
# Каждую минуту окно присылает /api/autosave: изменённые и не сохранённые документы пишутся
# в папку восстановления этого запуска. При нормальном закрытии папка удаляется; если программа
# упала или компьютер выключился — при следующем запуске предлагаем восстановить.
REC_DIR = Path(os.environ["PDFSTUDIO_RECOVERY"]) if os.environ.get("PDFSTUDIO_RECOVERY") else None
RECOVERED = []  # найденное при запуске: [{"key", "name", "path", "time", "file"}]


def _drop_recovery(doc_id):
    if REC_DIR:
        for ext in (".pdf", ".json"):
            (REC_DIR / (doc_id + ext)).unlink(missing_ok=True)


@app.post("/api/autosave")
def api_autosave():
    _desktop_only()
    if not REC_DIR:
        return jsonify({"saved": 0})
    import json, time
    REC_DIR.mkdir(parents=True, exist_ok=True)
    n = 0
    for doc_id, st in list(DOCS.items()):
        rev = st.get("rev", 0)
        if rev == st.get("saved_rev", 0):
            _drop_recovery(doc_id)
            continue
        if rev == st.get("autosaved_rev"):
            continue
        _write_atomic(REC_DIR / (doc_id + ".pdf"), st["doc"].tobytes(garbage=1))
        (REC_DIR / (doc_id + ".json")).write_text(json.dumps(
            {"name": st["name"], "path": st.get("path"), "time": time.time()}, ensure_ascii=False), encoding="utf-8")
        st["autosaved_rev"] = rev
        n += 1
    return jsonify({"saved": n})


@app.post("/api/<doc_id>/close")
def api_close(doc_id):
    """Документ закрыт (открыт другой или окно закрывается) — освобождаем память и черновик."""
    st = DOCS.pop(doc_id, None)
    if st:
        ocr_cancel(st)
    _drop_recovery(doc_id)
    return jsonify({"ok": True})


@app.post("/api/recover")
def api_recover():
    _desktop_only()
    j = request.get_json()
    item = next((r for r in RECOVERED if r["key"] == j.get("key")), None)
    if not item:
        abort(404, "Черновик не найден")
    if j.get("discard"):
        RECOVERED.remove(item)
        for f in (item["file"], item["file"].with_suffix(".json")):
            f.unlink(missing_ok=True)
        return jsonify({"ok": True})
    data = item["file"].read_bytes()
    resp = open_bytes(data, item["name"], None, item.get("path"))
    res = resp.get_json() if hasattr(resp, "get_json") else None
    if res and res.get("id"):
        DOCS[res["id"]]["rev"] = 1  # восстановленное считается несохранённым
        RECOVERED.remove(item)
        for f in (item["file"], item["file"].with_suffix(".json")):
            f.unlink(missing_ok=True)
        res["recovered"] = True
    return jsonify(res)


@app.post("/api/log")
def api_log():
    """Ошибки страницы — в журнал приложения (для поддержки)."""
    j = request.get_json(silent=True) or {}
    app.logger.warning("JS: %s", str(j.get("msg", ""))[:2000])
    return jsonify({"ok": True})


@app.post("/api/write-file")
def api_write_file():
    """Сохранить готовый файл (Word, TXT, ZIP, PNG…) туда, куда пользователь выбрал в окне «Сохранить»."""
    _desktop_only()
    path = request.args.get("path", "")
    if not path:
        abort(400, "Не указан путь")
    try:
        _write_atomic(path, request.get_data())
    except PermissionError:
        abort(400, f"Нет прав на запись: {path}")
    return jsonify({"path": path, "name": Path(path).name})


SELFTEST_PRINT = os.environ.get("KSTUDIO_SELFTEST") == "1"  # вывод в файл — только для самопроверки


@app.get("/api/printers")
def api_printers():
    _desktop_only()
    import printing
    return jsonify({"printers": printing.list_printers()})


@app.post("/api/printer-props")
def api_printer_props():
    _desktop_only()
    import printing
    printing.printer_properties((request.get_json(silent=True) or {}).get("name", ""))
    return jsonify({"ok": True})


@app.post("/api/<doc_id>/print")
def api_print(doc_id):
    """Печать на выбранный принтер; без принтера — открыть PDF в системной программе просмотра."""
    _desktop_only()
    st = get(doc_id)
    j = request.get_json(silent=True) or {}
    if j.get("printer"):
        import printing
        n = len(st["doc"])
        pages = [int(p) for p in (j.get("pages") or []) if 0 <= int(p) < n] or None
        try:
            r = printing.print_pdf(pdf_bytes(st["doc"]), j["printer"], pages=pages, copies=j.get("copies", 1),
                                   fit=bool(j.get("fit", True)), title=st.get("name") or "Документ",
                                   output=j.get("output") if SELFTEST_PRINT else None)
        except Exception as e:
            logging.getLogger("k-studio").exception("печать")
            return jsonify({"error": f"Печать не удалась: {e}"}), 500
        return jsonify({"ok": True, **r})
    out = Path(tempfile.gettempdir()) / f"k-studio-print-{doc_id}.pdf"
    out.write_bytes(pdf_bytes(st["doc"]))
    # открываем в системной программе просмотра — там обычное окно печати с выбором принтера
    if IS_WIN:
        os.startfile(str(out))  # noqa — только Windows
    elif IS_MAC:
        subprocess.Popen(["open", str(out)])
    else:
        subprocess.Popen(["xdg-open", str(out)])
    return jsonify({"ok": True})


@app.get("/api/<doc_id>/info")
def api_info(doc_id):
    get(doc_id)
    return jsonify(info(doc_id))


@app.get("/api/<doc_id>/page/<int:pno>.png")
def api_page(doc_id, pno):
    st = get(doc_id)
    zoom = min(max(float(request.args.get("zoom", 1.5)), 0.2), 4)
    pix = st["doc"][pno].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    resp = send_file(io.BytesIO(pix.tobytes("png")), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/<doc_id>/words/<int:pno>")
def api_words(doc_id, pno):
    st = get(doc_id)
    return jsonify(page_words(st, pno))


def word_kind(words, cover, kind):
    """Начертание для нового текста по заменяемым словам скана: жирные слова остаются жирными,
    обычные — обычными, даже если вся строка распознана с другим начертанием.
    Вставка (пустой прямоугольник) берёт начертание слова перед ней."""
    flags = [w for w in words if len(w) > 5]
    if not flags:
        return kind
    if cover.width > 0:
        hit = [w[5] for w in flags if w[0] >= cover.x0 - 0.5 and w[2] <= cover.x1 + 0.5]
    else:
        before = [w for w in flags if w[2] <= cover.x0 + 0.5]
        hit = [before[-1][5]] if before else [flags[0][5]]
    if not hit:
        return kind
    base = kind.replace("-bold", "")
    if base == "mono":
        return kind
    return base + "-bold" if sum(hit) * 2 > len(hit) else base


def scan_changes(words, text, size, kind, exact=False):
    """Что перерисовать на скане: только изменившиеся слова.
    Совпадающие слова в начале и в конце строки остаются картинкой скана.
    Возвращает (прямоугольник для закраски, x начала нового текста, новый текст) или None."""
    old = [w[4] for w in words]
    new = text.split(" ") if text else []
    p = 0
    while p < min(len(old), len(new)) and old[p] == new[p]:
        p += 1
    sfx = 0
    while sfx < min(len(old), len(new)) - p and old[-1 - sfx] == new[-1 - sfx]:
        sfx += 1
    if p == len(old) == len(new):
        return None  # ничего не изменилось
    mid_new = " ".join(new[p:len(new) - sfx])
    font = font_obj(kind)
    if p < len(old) - sfx:  # заменяются слова p..len(old)-sfx-1
        x0 = words[p][0]
        x1 = words[len(old) - sfx - 1][2]
        # кегль по самим заменяемым словам точнее, чем по всей строке
        old_mid = " ".join(old[p:len(old) - sfx])
        tl = font.text_length(old_mid, fontsize=1)
        # по коротким словам (цифры, «619») оценка шумная и делала новое слово мельче соседних
        if not exact and len(old_mid.replace(" ", "")) >= 6 and tl > 0:
            size = min(max((x1 - x0) / tl, size * 0.92), size * 1.12)
    else:  # слова только добавляются: вставка после слова p-1
        x0 = words[p - 1][2] + font.text_length(" ", fontsize=size) if p else words[0][0]
        x1 = x0
    space = font.text_length(" ", fontsize=size)
    if sfx:
        nxt = words[len(old) - sfx][0]
        if x0 + font.text_length(mid_new, fontsize=size) + space > nxt + 0.5 or p >= len(old) - sfx:
            # новый текст не помещается перед хвостом — перерисовываем строку до конца
            x1 = words[-1][2]
            mid_new = " ".join(new[p:])
    y0 = min(w[1] for w in words)
    y1 = max(w[3] for w in words)
    return pymupdf.Rect(x0, y0, x1, y1), x0, mid_new, size


def vertical_lines(page, vrect):
    """Вертикальные линии (границы ячеек таблицы) в полосе строки — по картинке страницы.
    Полосу берём выше и ниже строки: линия таблицы тёмная по всей высоте, а буквы — нет."""
    h = vrect.height
    band = pymupdf.Rect(page.rect.x0, vrect.y0 - h * 0.35, page.rect.x1, vrect.y1 + h * 0.35) & page.rect
    if band.is_empty:
        return []
    zoom = 2
    pix = page.get_pixmap(clip=band, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    W, H, sm = pix.width, pix.height, pix.samples
    # тёмные пиксели по строкам; линия скана бывает чуть наклонной или рваной —
    # считаем строку «тёмной» для x, если тёмный пиксель есть в окне x-1..x+1
    dark = [[sm[y * W + x] < 215 for x in range(W)] for y in range(H)]  # линии скана бывают светло-серыми
    xs = []
    for x in range(W):
        lo, hi = max(0, x - 1), min(W, x + 2)
        n = sum(1 for y in range(H) if any(dark[y][lo:hi]))
        if n >= 0.8 * H:
            xs.append(band.x0 + (x + 0.5) / zoom)
    # соседние столбцы пикселей одной линии — в одну
    lines = []
    for x in xs:
        if lines and x - lines[-1][1] <= 1.5:
            lines[-1][1] = x
        else:
            lines.append([x, x])
    return [(a + b) / 2 for a, b in lines]


def text_room(page, vrect, others):
    """Свободное место для строки: от ближайшей границы слева до ближайшей справа.
    Граница — линия таблицы или соседний текст на той же высоте.
    Возвращает (L, R, в_ячейке)."""
    lines = vertical_lines(page, vrect)
    left = [x for x in lines if x < vrect.x0 + 1]
    right = [x for x in lines if x > vrect.x1 - 1]
    in_cell = bool(left and right)
    L = max(left) + 2 if left else None
    R = min(right) - 2 if right else None
    for o in others:
        o = pymupdf.Rect(o)
        ov = min(o.y1, vrect.y1) - max(o.y0, vrect.y0)
        if ov < 0.5 * min(o.height, vrect.height):
            continue
        if o.x0 >= vrect.x1 - 1:
            R = min(R, o.x0 - 6) if R is not None else o.x0 - 6
        elif o.x1 <= vrect.x0 + 1:
            L = max(L, o.x1 + 6) if L is not None else o.x1 + 6
    if R is None:  # правый край текста на странице (не уходим за поля)
        R = max([pymupdf.Rect(o).x1 for o in others] + [vrect.x1, page.rect.width - 36])
        R = min(R, page.rect.width - 18)
    if L is None:
        L = min(vrect.x0, 18)
    return L, R, in_cell


def horizontal_lines(page, vrect, L, R):
    """Верх и низ ячейки: горизонтальные линии таблицы над строкой и под ней (или None)."""
    h = max(vrect.height, 4)
    band = pymupdf.Rect(L, vrect.y0 - 4 * h, R, vrect.y1 + 4 * h) & page.rect
    if band.is_empty or band.width < 8:
        return None, None
    zoom = 2
    pix = page.get_pixmap(clip=band, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    W, H, sm = pix.width, pix.height, pix.samples
    ys = []
    for y in range(H):
        rows = [sm[yy * W:(yy + 1) * W] for yy in (max(0, y - 1), y, min(H - 1, y + 1))]
        n = sum(1 for x in range(W) if min(r[x] for r in rows) < 215)
        if n >= 0.8 * W:
            ys.append(band.y0 + (y + 0.5) / zoom)
    top = max((y for y in ys if y < vrect.y0 + 1), default=None)
    bottom = min((y for y in ys if y > vrect.y1 - 1), default=None)
    return top, bottom


def wrap_words(text, font, size, width):
    """Разбить текст на строки шириной до width; слово длиннее строки режем по буквам."""
    lines, cur = [], ""
    for word in text.split():
        cand = (cur + " " + word) if cur else word
        if font.text_length(cand, fontsize=size) <= width:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        while font.text_length(word, fontsize=size) > width and len(word) > 1:
            k = len(word)
            while k > 1 and font.text_length(word[:k], fontsize=size) > width:
                k -= 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    if cur:
        lines.append(cur)
    return lines


def layout_text(page, text, size, kind, vrect, baseline, L, R, in_cell):
    """Разместить текст в [L, R] (в ячейке — ещё и между её верхом и низом).
    Сначала пробуем одной строкой; если не помещается и это ячейка — переносим на несколько строк,
    выбирая самый крупный шрифт, при котором всё влезает. Выравнивание — как у исходного текста.
    Возвращает ([(x, baseline, строка)], size, cover) — cover: что закрасить."""
    font = font_obj(kind)
    avail = R - L
    align = "left"
    if in_cell:
        gl, gr = vrect.x0 - L, R - vrect.x1
        if abs(gl - gr) < 0.2 * avail:
            align = "center"
        elif gr < gl * 0.5:
            align = "right"

    def xpos(tw):
        if align == "center":
            return L + (avail - tw) / 2
        if align == "right":
            return R - tw
        return max(L, min(vrect.x0, R - tw))

    tw = font.text_length(text, fontsize=size)
    if not in_cell:
        # строка абзаца: начало остаётся на месте (раньше текст уезжал влево, на соседний),
        # ужимаем не больше чем до 3/4 кегля — дальше пусть лучше выйдет за край, чем станет нечитаемым
        room = max(R - vrect.x0, 1)
        s2 = size if tw <= room else max(size * room / tw, size * 0.75)
        return [(vrect.x0, baseline, text)], s2, pymupdf.Rect(vrect)
    if tw <= avail:
        return [(xpos(tw), baseline, text)], size, pymupdf.Rect(vrect)
    one = size * avail / tw if tw else size  # кегль, если ужать в одну строку
    top = bottom = None
    if in_cell:
        top, bottom = horizontal_lines(page, vrect, L + 2, R - 2)
    if top is None or bottom is None:
        return [(xpos(avail), baseline - (size - one) * 0.3, text)], one, pymupdf.Rect(vrect)
    room = bottom - top - 3  # высота ячейки с отступами
    best = (one, [text])
    for n in range(2, 7):
        s = min(size, room / (n * 1.15))
        if s <= best[0]:
            break
        while s > best[0]:
            ls = wrap_words(text, font, s, avail)
            if len(ls) <= n:
                best = (s, ls)
                break
            s *= 0.96
    s, ls = best
    if len(ls) == 1:
        return [(xpos(font.text_length(ls[0], fontsize=s)), baseline - (size - s) * 0.3, ls[0])], s, pymupdf.Rect(vrect)
    lh = s * 1.15
    block = lh * len(ls)
    y0 = top + 1.5 + (room - block) / 2
    out = [(xpos(font.text_length(t, fontsize=s)), y0 + lh * k + s * 0.88, t) for k, t in enumerate(ls)]
    cover = pymupdf.Rect(L, top + 1.2, R, bottom - 1.2) if False else pymupdf.Rect(vrect)
    return out, s, cover


def replace_ocr_lines(st, pno, j, text, lines, size, kind, color, nominal=None):
    """После переписывания строки (в т.ч. с переносом) обновить распознанный текст:
    одна запись на весь фрагмент — при повторной правке он переписывается целиком."""
    items = st["ocr"].get(pno)
    if not items:
        return
    it = next((it for it in items if all(abs(a - b) < 0.01 for a, b in zip(it["bbox"], j["bbox"]))), None)
    if not it:
        st["ocr"].pop(pno, None)
        return
    font = font_obj(kind)
    words = []
    for lx, ly, lt in lines:
        x = lx
        for t in lt.split(" "):
            wl = font.text_length(t, fontsize=size)
            words.append([x, ly - size * 0.8, x + wl, ly + size * 0.2, t])
            x += wl + font.text_length(" ", fontsize=size)
    it["text"] = text
    it["bbox"] = [min(w[0] for w in words), min(w[1] for w in words), max(w[2] for w in words), max(w[3] for w in words)]
    it["words"] = words  # слова нужны для выделения и поиска; перенесённый текст при правке переписывается целиком
    it["origin"] = [lines[0][0], lines[0][1]]
    # запоминаем обычный кегль строки: если текст сократят, он снова станет прежнего размера
    it["size"], it["kind"], it["bold"], it["color"] = max(size, nominal or size), kind, "bold" in kind, color
    it["wrapped"] = len(lines) > 1 or size < (nominal or size) * 0.95


def update_ocr_item(st, pno, j, text, cover, x0, mid, size, kind, color):
    """Обновить распознанную строку после правки, чтобы её можно было править снова."""
    items = st["ocr"].get(pno)
    if not items:
        return
    it = next((it for it in items if all(abs(a - b) < 0.01 for a, b in zip(it["bbox"], j["bbox"]))), None)
    if not it:
        st["ocr"].pop(pno, None)
        return
    font = font_obj(kind)
    space = font.text_length(" ", fontsize=size)
    y0, y1 = it["bbox"][1], it["bbox"][3]
    keep_l = [w for w in it["words"] if w[2] <= cover.x0 + 0.01]
    keep_r = [w for w in it["words"] if w[0] >= cover.x1 - 0.01 and cover.width > 0]
    new_w, x = [], x0
    for t in mid.split(" ") if mid.strip() else []:
        wl = font.text_length(t, fontsize=size)
        new_w.append([x, y0, x + wl, y1, t])
        x += wl + space
    words = keep_l + new_w + keep_r
    if not words:
        items.remove(it)
        return
    it["words"] = words
    it["text"] = " ".join(w[4] for w in words)
    it["bbox"] = [min(w[0] for w in words), y0, max(w[2] for w in words), y1]
    it["size"], it["kind"], it["bold"], it["color"] = size, kind, "bold" in kind, color


def native_minimal_edit(st, doc_id, pno, j, text, size, kind, color, vrect):
    """Правка строки обычного PDF: перерисовать только изменившиеся слова.
    Если новый текст длиннее места до следующего фрагмента строки, фрагменты справа сдвигаются
    (раньше новый текст сжимался до нечитаемого). В ячейке таблицы — прежняя логика (вписать в ячейку).
    Возвращает ответ или None, если этот способ не подходит."""
    page = st["doc"][pno]
    words = j["words"]
    ch = scan_changes(words, text, size, kind, exact=True)
    if ch is None:
        return jsonify(info(doc_id))
    cover, x0, mid, _ = ch
    items = _page_words(st, pno)["items"]
    same = lambda o: all(abs(a - b) < 0.01 for a, b in zip(o["bbox"], j["bbox"]))  # noqa: E731
    others = [o["bbox"] for o in items if not same(o)]
    L, R, in_cell = text_room(page, vrect, [o for o in others if not pymupdf.Rect(o).intersects(vrect)])
    if in_cell:
        return None
    font = font_obj(kind)
    space = font.text_length(" ", fontsize=size)
    end = x0 + font.text_length(mid, fontsize=size)
    line_h = vrect.height
    nxt = sorted((o for o in items if not same(o) and o["bbox"][0] >= vrect.x1 - 1
                  and min(o["bbox"][3], vrect.y1) - max(o["bbox"][1], vrect.y0) > 0.5 * min(line_h, o["bbox"][3] - o["bbox"][1])),
                 key=lambda o: o["bbox"][0])
    margin = max([pymupdf.Rect(o).x1 for o in others] + [vrect.x1, page.rect.width - 36])
    margin = min(margin, page.rect.width - 18)
    # конец строки после правки: новый текст или оставшиеся справа слова фрагмента
    tail = [w[2] for w in words if cover.width > 0 and w[0] >= cover.x1 - 0.01]
    line_end = max([end] + tail)
    shift = 0.0
    if nxt:
        # на сколько сдвинулся конец последнего слова — на столько сдвигаем всё справа
        # (промежуток и пробел в конце фрагмента сохраняются)
        if line_end > words[-1][2] + 0.1:
            shift = line_end - words[-1][2]
            if nxt[-1]["bbox"][2] + shift > margin + 1:
                return None  # строка уходит за поля — пусть отработает перенос/вписывание
    elif end > margin + 1:
        return None
    snapshot(st)
    page = st["doc"][pno]
    bg = bg_color(page, cover if cover.width > 0 else vrect)
    rects = [cover + (-0.2, 0.3, 0.2, -0.3)] if cover.width > 0 else []
    if shift:
        rects += [pymupdf.Rect(o["bbox"]) + (0, 0.3, 0, -0.3) for o in nxt]
    for r in rects:
        page.add_redact_annot(r, fill=bg)
    if rects:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    baseline = j["origin"][1]
    if mid.strip():
        write_text(page, pymupdf.Point(x0, baseline), mid, size, color, kind)
    for o in nxt if shift else []:
        write_text(page, pymupdf.Point(o["origin"][0] + shift, o["origin"][1]), o["text"].strip(), o["size"],
                   o.get("color") or "#000000", o["kind"])
    return jsonify(info(doc_id))


def ocr_at(page, x, y, others=()):
    """Строка скана под точкой (x, y), которую распознавание страницы пропустило:
    находим полосу чернил вокруг точки и распознаём только её. None — там нет текста."""
    import numpy as np
    k = 72 / OCR_DPI
    pix = page.get_pixmap(dpi=OCR_DPI, alpha=False, ocr=True)
    dark = dark_mask(pix.img)
    H, W = dark.shape
    px, py = int(x / k), int(y / k)
    if not (0 <= px < W and 0 <= py < H):
        return None
    win = dark[:, max(0, px - 200):min(W, px + 200)]
    rows = win.sum(axis=1) > 0
    near = [r for r in range(max(0, py - 12), min(H, py + 13)) if rows[r]]
    if not near:
        return None
    r0 = r1 = min(near, key=lambda r: abs(r - py))
    gap = 0
    while r0 > 0 and gap < 3:
        r0 -= 1; gap = 0 if rows[r0] else gap + 1
    r0 += gap
    gap = 0
    while r1 < H - 1 and gap < 3:
        r1 += 1; gap = 0 if rows[r1] else gap + 1
    r1 -= gap
    bh = r1 - r0 + 1
    if bh < 5 or bh > 220:
        return None
    cols = dark[r0:r1 + 1].sum(axis=0) > 0
    c0 = c1 = px
    lim = max(bh * 1.5, 25)
    gap = 0
    while c0 > 0 and gap < lim:
        c0 -= 1; gap = 0 if cols[c0] else gap + 1
    c0 += int(gap)
    gap = 0
    while c1 < W - 1 and gap < lim:
        c1 += 1; gap = 0 if cols[c1] else gap + 1
    c1 -= int(gap)
    if c1 - c0 < 4:
        return None
    pad = 3
    r = ocr_cell(page, [(c0 - pad) * k, (r0 - pad) * k, (c1 + pad) * k, (r1 + pad) * k])
    if not r:
        return None
    x0, y0, x1, y1 = r["bbox"]
    letters = [ch for it in others for ch in it.get("text", "") if ch.isalpha()]
    cyr_page = not letters or sum(ch in CYR for ch in letters) > len(letters) * 0.5
    ws = _join_spaced([(0, 0, 1, 1, w) for w in r["text"].split()])
    if cyr_page:  # на русской странице слово из «похожих» латинских букв — русское (OcOO -> ОсОО)
        ws = [w[:4] + ((w[4].translate(LOOKALIKE),) if all(ch in "ABCEHKMOPTXaceopxy" for ch in w[4] if ch.isalpha())
                         and any(ch.isalpha() for ch in w[4]) else (w[4],)) for w in ws]
    t = " ".join(w[4] for w in _label_fix(_cyr_fix(ws), cyr_page))
    size, desc = ocr_size(t, y1 - y0)
    base = y1 - desc
    bl = ink_baseline(dark, x0 / k, y0 / k, x1 / k, y1 / k)
    if bl is not None and y0 + (y1 - y0) * 0.45 <= bl * k < base - 0.3:
        base = bl * k
    if len(t) >= 4:
        tl = font_obj("serif").text_length(t, fontsize=1)
        if tl > 0:
            size = min(size, (x1 - x0) / tl)
    # жирность — как при распознавании страницы: штрихи толще, чем у обычного текста этой страницы
    ref = [(w, it["size"]) for it in others for w in it.get("words", []) if len(w[4]) >= 3][:80]
    boxes = [(x0 / k, y0 / k, x1 / k, y1 / k)] + [(w[0] / k, w[1] / k, w[2] / k, w[3] / k) for w, _ in ref]
    inks = word_inks(pix.img, boxes, dark)
    norm = [v / max(sz, 1) for v, sz in zip(inks, [size] + [sz for _, sz in ref])]
    base_n = [v for v in norm[1:] if v > 0]
    bold = bool(base_n) and norm[0] > statistics.median(base_n) * 1.38
    return {"bbox": [x0, y0, x1, y1], "text": t, "size": round(size, 1), "color": None, "font": "ocr", "bold": bold,
            "origin": [x0, base], "kind": "serif-bold" if bold else "serif", "view": True,
            "words": [[round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2), t]]}


@app.post("/api/<doc_id>/ocr-at")
def api_ocr_at(doc_id):
    """Двойной щелчок по строке скана, которую распознавание не нашло: распознать её отдельно."""
    st = get(doc_id)
    j = request.get_json()
    pno = int(j["page"])
    page = st["doc"][pno]
    if not is_scan(page) or not tesseract_ok():
        return jsonify({"item": None})
    it = ocr_at(page, float(j["x"]), float(j["y"]), st["ocr"].get(pno) or [])
    if it:
        items = st["ocr"].setdefault(pno, [])
        items[:] = [o for o in items if not pymupdf.Rect(o["bbox"]).intersects(pymupdf.Rect(it["bbox"]))] + [it]
        items.sort(key=lambda o: (round(o["bbox"][1]), o["bbox"][0]))
    return jsonify({"item": it})


@app.post("/api/<doc_id>/edit")
def api_edit(doc_id):
    """Заменить фрагмент текста: стереть старый и написать новый в том же месте."""
    st = get(doc_id)
    j = request.get_json()
    pno = j["page"]
    page = st["doc"][pno]
    scan = is_scan(page)
    text = j.get("text", "")
    kind = font_kind(j.get("font"), 0, j.get("bold"))
    size = float(j["size"])
    vrect = pymupdf.Rect(j["bbox"])  # координаты как на экране
    bg = bg_color(page, vrect)
    color = j.get("color") or (text_color_in(page, vrect, bg) if scan else "#000000")
    if scan and "\n" not in text and st["ocr"].get(pno) is not None:
        if j.get("words") and not j.get("wrapped"):
            ch = scan_changes(j["words"], text.strip(), size, kind)
            if ch is None:
                return jsonify(info(doc_id))
            wk = word_kind(j["words"], ch[0], kind)
            if wk != kind:
                kind = wk
                ch = scan_changes(j["words"], text.strip(), size, kind)
        else:  # стиль поменяли или фрагмент уже перенесён на несколько строк — переписываем целиком
            ch = (pymupdf.Rect(vrect), vrect.x0, text.strip(), size)
        cover, x0, mid, size = ch
        j["words"] = j.get("words") or []
        # не налезть на соседнюю ячейку / соседний текст
        others = [it["bbox"] for it in st["ocr"].get(pno, []) if not all(abs(a - b) < 0.01 for a, b in zip(it["bbox"], j["bbox"]))]
        L, R, in_cell = text_room(page, vrect, others)
        font = font_obj(kind)
        right_edge = max([x0 + font.text_length(mid, fontsize=size)] +
                         [w[2] for w in j["words"] if w[0] >= cover.x1 - 0.01 and cover.width > 0])
        whole = cover.x0 <= vrect.x0 + 0.5 and cover.x1 >= vrect.x1 - 0.5
        warning = None
        base_size = float(j["size"])
        baseline = j["origin"][1]
        if j.get("wrapped"):  # бывший многострочный фрагмент: одну строку ставим по центру его высоты
            baseline = (vrect.y0 + vrect.y1) / 2 + size * 0.33
        lines = None
        if right_edge > R or (whole and in_cell):
            # переписываем всю строку целиком и вписываем её в место (с переносом в ячейке)
            full = text.strip()
            cover = pymupdf.Rect(vrect)
            lines, size, cover = layout_text(page, full, max(size, base_size * 0.85) if whole else size,
                                             kind, vrect, baseline, L, R, in_cell)
            mid = full
            if size < base_size * 0.7:
                warning = f"Текст не помещался — шрифт уменьшен до {size:.1f} pt"
        skew = scan_skew(st, pno)
        tg = math.tan(math.radians(skew))
        cx = (vrect.x0 + vrect.x1) / 2
        # рамка наклонной строки выше на ширину × tg: базовая линия в середине строки выше нижнего края
        base_mid = baseline - abs(vrect.width * tg) / 2 if skew and not j.get("wrapped") else baseline
        on_line = lambda x, y: y + (x - cx) * tg  # noqa: E731 — базовая линия идёт под тем же углом, что текст
        snapshot(st, keep_ocr=True)
        page = st["doc"][pno]
        if cover.width > 0:
            page.draw_rect(from_view_rect(page, cover + (-1, -2, 1, 2)), color=None, fill=bg, overlay=True)
        if lines:
            for lx, ly, lt in lines:
                ly2 = on_line(lx, ly - (baseline - base_mid)) if skew else ly
                write_text(page, from_view_point(page, (lx, ly2)), lt, size, color, kind, upright=True, skew=skew)
            replace_ocr_lines(st, pno, j, full, lines, size, kind, color, nominal=base_size)
        else:
            if mid.strip():
                y = on_line(x0, base_mid) if skew else baseline
                write_text(page, from_view_point(page, (x0, y)), mid, size, color, kind, upright=True, skew=skew)
            update_ocr_item(st, pno, j, text.strip(), cover, x0, mid, size, kind, color)
        res = info(doc_id)
        if warning:
            res["warning"] = warning
        return jsonify(res)
    if (not scan and page.rotation == 0 and "\n" not in text and j.get("words") and text.strip()
            and not j.get("wrapped")):
        res = native_minimal_edit(st, doc_id, pno, j, text.strip(), size, kind, color, vrect)
        if res is not None:
            return res
    rect = from_view_rect(page, vrect)
    origin = j.get("pdfOrigin") or from_view_point(page, j["origin"])
    snapshot(st)
    page = st["doc"][pno]
    if scan:
        page.draw_rect(rect + (-2, -2, 2, 2), color=None, fill=bg, overlay=True)
    else:
        page.add_redact_annot(rect + (0, 0.3, 0, -0.3), fill=bg)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    warning = None
    if text.strip() and not scan and page.rotation == 0 and "\n" not in text:
        others = [it["bbox"] for it in _page_words(st, pno)["items"] if pymupdf.Rect(it["bbox"]) != vrect]
        tw = font_obj(kind).text_length(text, fontsize=size)
        L, R, in_cell = text_room(page, vrect, [o for o in others if not pymupdf.Rect(o).intersects(vrect)])
        if vrect.x0 + tw > R or in_cell:
            lines, new_size, _ = layout_text(page, text, size, kind, vrect, origin[1], L, R, in_cell)
            if new_size < size * 0.7:
                warning = f"Текст не помещался — шрифт уменьшен до {new_size:.1f} pt"
            for lx, ly, lt in lines:
                write_text(page, pymupdf.Point(lx, ly), lt, new_size, color, kind)
            text = ""
    if text.strip():
        write_text(page, origin, text, size, color, kind, upright=scan)
    res = info(doc_id)
    if warning:
        res["warning"] = warning
    return jsonify(res)


@app.post("/api/<doc_id>/insert")
def api_insert(doc_id):
    st = get(doc_id)
    j = request.get_json()
    if not j.get("text", "").strip():
        abort(400, "Пустой текст")
    snapshot(st, keep_ocr=True)
    st["ocr"].pop(j["page"], None)  # на скане появился новый текст — страницу распознаем заново
    page = st["doc"][j["page"]]
    size = float(j.get("size", 12))
    kind = font_kind(j.get("font", "sans"), 0, j.get("bold", False))
    origin = from_view_point(page, (j["x"], j["y"] + size * 0.8))
    write_text(page, origin, j["text"], size, j.get("color", "#000000"), kind, upright=True)
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/erase")
def api_erase(doc_id):
    """Закрасить область цветом фона (убрать текст, печать, пятно)."""
    st = get(doc_id)
    j = request.get_json()
    page = st["doc"][j["page"]]
    rect = from_view_rect(page, j["bbox"])
    fill = hex_to_rgb(j["color"]) if j.get("color") else bg_color(page, pymupdf.Rect(j["bbox"]))
    snapshot(st, keep_ocr=True)
    vr = pymupdf.Rect(j["bbox"])
    if j["page"] in st["ocr"]:  # стёртые строки убираем из распознанного текста
        st["ocr"][j["page"]] = [it for it in st["ocr"][j["page"]] if not pymupdf.Rect(it["bbox"]).intersects(vr)]
    page = st["doc"][j["page"]]
    if not is_scan(page):
        page.add_redact_annot(rect, fill=fill)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    page.draw_rect(rect, color=None, fill=fill, overlay=True)
    return jsonify(info(doc_id))


def _pages_arg(st, j):
    n = len(st["doc"])
    pages = j.get("pages")
    return sorted({int(p) for p in pages if 0 <= int(p) < n}) if pages else list(range(n))


@app.post("/api/<doc_id>/headerfooter")
def api_headerfooter(doc_id):
    """Колонтитулы и номера страниц. Поля: header/footer = {left, center, right};
    подстановки {n} — номер, {total} — всего, {date} — дата, {file} — имя файла."""
    import datetime
    st = get(doc_id)
    j = request.get_json()
    slots = {(k, pos): (j.get(k) or {}).get(pos, "") for k in ("header", "footer") for pos in ("left", "center", "right")}
    if not any(v.strip() for v in slots.values()):
        abort(400, "Колонтитулы пустые")
    size = float(j.get("size") or 10)
    margin = float(j.get("margin") or 28)
    color = j.get("color") or "#000000"
    start = int(j.get("start") or 1)
    pages = _pages_arg(st, j)
    snapshot(st)
    font = font_obj("sans")
    total = len(st["doc"])
    date = datetime.date.today().strftime("%d.%m.%Y")
    for k, pno in enumerate(pages):
        page = st["doc"][pno]
        W, H = page.rect.width, page.rect.height  # как на экране
        for (where, pos), tpl in slots.items():
            if not tpl.strip():
                continue
            text = (tpl.replace("{n}", str(start + k)).replace("{total}", str(start + len(pages) - 1 if j.get("countSelected") else total))
                       .replace("{date}", date).replace("{file}", st["name"]))
            tw = font.text_length(text, fontsize=size)
            x = margin if pos == "left" else (W - tw) / 2 if pos == "center" else W - margin - tw
            y = margin + size * 0.8 if where == "header" else H - margin
            write_text(page, from_view_point(page, (x, y)), text, size, color, "sans", upright=True)
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/crop")
def api_crop(doc_id):
    """Обрезка: поля (pt, как на экране) top/right/bottom/left или прямоугольник bbox — для выбранных страниц."""
    st = get(doc_id)
    j = request.get_json()
    pages = _pages_arg(st, j)
    snapshot(st)
    for pno in pages:
        page = st["doc"][pno]
        W, H = page.rect.width, page.rect.height
        if j.get("bbox"):
            vr = pymupdf.Rect(j["bbox"])
        else:
            m = {k: max(0.0, float(j.get(k) or 0)) for k in ("top", "right", "bottom", "left")}
            vr = pymupdf.Rect(m["left"], m["top"], W - m["right"], H - m["bottom"])
        vr &= page.rect
        if vr.width < 36 or vr.height < 36:
            abort(400, "Слишком маленькая область — страница почти исчезнет")
        r = vr * page.derotation_matrix
        r.normalize()
        cb = page.cropbox
        page.set_cropbox(r + (cb.x0, cb.y0, cb.x0, cb.y0))
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/redact")
def api_redact(doc_id):
    """Скрытие (как «Редактирование» в Acrobat): текст и картинка под областью удаляются из файла навсегда."""
    st = get(doc_id)
    j = request.get_json()
    pno = int(j["page"])
    rects = j.get("rects") or [j["bbox"]]
    fill = hex_to_rgb(j.get("color") or "#000000")
    snapshot(st, keep_ocr=True)
    page = st["doc"][pno]
    for vr in rects:
        page.add_redact_annot(from_view_rect(page, vr), fill=fill)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
    if pno in st["ocr"]:
        vrs = [pymupdf.Rect(v) for v in rects]
        st["ocr"][pno] = [it for it in st["ocr"][pno] if not any(pymupdf.Rect(it["bbox"]).intersects(v) for v in vrs)]
    return jsonify(info(doc_id))


@app.get("/api/<doc_id>/text.txt")
def api_text_export(doc_id):
    """Весь текст документа (на сканах — распознанный)."""
    st = get(doc_id)
    out = []
    scans = [i for i, p in enumerate(st["doc"]) if is_scan(p)]
    if scans and tesseract_ok():
        ocr_many(st, scans)
    for pno, page in enumerate(st["doc"]):
        if pno in scans:
            items = sorted(st["ocr"].get(pno, []), key=lambda it: (round(it["bbox"][1] / 4), it["bbox"][0]))
            out.append("\n".join(it["text"] for it in items))
        else:
            out.append(page.get_text(sort=True).rstrip())
    data = ("\n\n\f".join(out)).encode("utf-8")
    return send_file(io.BytesIO(data), mimetype="text/plain; charset=utf-8", as_attachment=True,
                     download_name=Path(st["name"]).stem + ".txt")


def ocr_cell(page, bbox, numeric=False):
    """Распознать одну ячейку таблицы скана (одна строка текста). numeric — в столбце числа."""
    from PIL import Image, ImageOps
    img = page.get_pixmap(dpi=OCR_DPI, clip=pymupdf.Rect(bbox), alpha=False, ocr=True).img
    img = ocr_prep(img) or img.convert("L")
    from PIL import ImageFilter
    inv = ImageOps.invert(img).point(lambda v: 255 if v > 90 else 0)
    # пылинки и точки скана не считаем текстом: сужаем чернила на 1 пиксель и возвращаем обратно
    solid = inv.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    box = solid.getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < 30:
        return None  # пустая ячейка
    pad = 12
    img = img.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(img.width, box[2] + pad), min(img.height, box[3] + pad)))
    if img.height < 60:
        k = 60 / img.height
        img = img.resize((round(img.width * k), 60), Image.LANCZOS)
    canvas = Image.new("L", (img.width + 40, img.height + 40), 255)
    canvas.paste(img, (20, 20))
    buf = io.BytesIO()
    canvas.save(buf, "PNG")
    png = buf.getvalue()
    env = _tess_env(TESSERACT)

    def run(lang, psm, extra=()):
        src = _tess_input(png)
        try:
            r = subprocess.run([TESSERACT, src, "stdout", "-l", lang, "--psm", str(psm), *extra, "-c", "tessedit_create_tsv=1"],
                               stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=60, **NO_WINDOW)
        finally:
            os.remove(src)
        words, confs = [], []
        for row in r.stdout.decode("utf-8", "ignore").splitlines()[1:]:
            f = row.split("\t")
            if len(f) >= 12 and f[11].strip() and float(f[10]) >= 0:
                words.append(f[11].strip())
                confs.append(float(f[10]))
        t = re.sub(r"^[|\[\]_—–-]+|[|\[\]_—–-]+$", "", " ".join(words)).strip()
        return t, (sum(confs) / len(confs) if confs else 0)

    if numeric:
        wl = ("-c", "tessedit_char_whitelist=0123456789.,-%")
        text, conf = run("eng", 7, wl)
        if not text:
            text, conf = run("eng", 10, wl)
        if not re.fullmatch(r"[-\d][\d.,%-]*", text or "") or conf < 40:
            return None
    else:
        text, conf = run(OCR_LANG, 7)
        if conf < 55 or not re.search(r"\w\w|\d", text or ""):
            return None
    k = 72 / OCR_DPI  # где на странице чернила — для правки ячейки в редакторе
    ink = [bbox[0] + box[0] * k, bbox[1] + box[1] * k, bbox[0] + box[2] * k, bbox[1] + box[3] * k]
    return {"text": text, "bbox": ink}


def fill_table_cells(page, items):
    """Распознавание всей страницы пропускает короткие числа в ячейках таблиц («1», «5», «9000»).
    Находим таблицу по линиям и дочитываем пустые ячейки по одной — чтобы их можно было править."""
    import convert
    found = []

    def cell(pg, bbox, numeric=False):
        r = ocr_cell(pg, bbox, numeric)
        if r and r.get("text", "").strip() and r.get("bbox"):
            found.append(r)
        return r

    try:
        convert.page_layout(page, items, cell)
    except Exception:
        logging.exception("дочитывание ячеек")
        return items
    if not found:
        return items
    sizes = sorted(it["size"] for it in items if re.fullmatch(r"[\d.,%-]+", it["text"])) or sorted(it["size"] for it in items)
    size = sizes[len(sizes) // 2] if sizes else 10
    extra = []
    for r in found:
        x0, y0, x1, y1 = r["bbox"]
        t = r["text"].strip()
        extra.append({"bbox": [x0, y0, x1, y1], "text": t, "size": size, "color": None, "font": "ocr", "bold": False,
                      "origin": [x0, y1], "kind": "serif", "view": True, "words": [[x0, y0, x1, y1, t]], "cell": True})
    return sorted(items + extra, key=lambda it: (round(it["bbox"][1]), it["bbox"][0]))


EXPORT_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


@app.get("/api/<doc_id>/docx")
@app.get("/api/<doc_id>/export/<fmt>")
def api_export_office(doc_id, fmt="docx"):
    """PDF → Word / Excel / PowerPoint. Сканы распознаются, чтобы в файл попал текст, а не картинки."""
    if fmt not in EXPORT_MIME:
        abort(404, "Неизвестный формат")
    st = get(doc_id)
    import convert
    scans = [i for i, p in enumerate(st["doc"]) if is_scan(p)]
    if scans and tesseract_ok():
        ocr_many(st, scans)
    ocr = {i: st["ocr"].get(i, []) for i in scans}
    try:
        data = convert.build(st["doc"], fmt, ocr, ocr_cell if tesseract_ok() else None)
    except ValueError as e:
        abort(400, str(e))
    return send_file(io.BytesIO(data), as_attachment=True, download_name=Path(st["name"]).stem + "." + fmt,
                     mimetype=EXPORT_MIME[fmt])


@app.post("/api/images")
def api_images():
    """Картинки → один PDF (каждая на своей странице A4, по центру, с полями)."""
    files = request.files.getlist("file")
    if not files:
        abort(400, "Нет файлов")
    fit = request.form.get("fit", "a4")
    doc = pymupdf.open()
    for f in files:
        data = f.read()
        try:
            from PIL import Image, ImageOps
            im = Image.open(io.BytesIO(data))
            im = ImageOps.exif_transpose(im)  # фото с телефона — по ориентации из EXIF
            dpi = im.info.get("dpi", (72, 72))[0] or 72
            rect = pymupdf.Rect(0, 0, im.width * 72 / dpi, im.height * 72 / dpi)
            buf = io.BytesIO()
            (im.convert("RGB") if im.mode not in ("RGB", "L", "RGBA", "LA") else im).save(buf, "PNG")
            data = buf.getvalue() if im.format != "JPEG" or im.mode not in ("RGB", "L") else data
        except Exception:
            abort(400, f"Не удалось прочитать картинку: {f.filename}")
        if fit == "image":
            page = doc.new_page(width=rect.width, height=rect.height)
            page.insert_image(page.rect, stream=data)
        else:
            w, h = (595.3, 841.9) if rect.height >= rect.width else (841.9, 595.3)
            page = doc.new_page(width=w, height=h)
            page.insert_image(page.rect + (28, 28, -28, -28), stream=data, keep_proportion=True)
    doc_id = uuid.uuid4().hex[:12]
    name = Path(files[0].filename).stem + ".pdf"
    DOCS[doc_id] = {"doc": pymupdf.open(stream=doc.tobytes(garbage=3, deflate=True), filetype="pdf"),
                    "name": name, "undo": [], "redo": [], "ocr": {}}
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/watermark")
def api_watermark(doc_id):
    st = get(doc_id)
    j = request.get_json()
    text = j.get("text", "").strip()
    if not text:
        abort(400, "Пустой текст водяного знака")
    opacity = min(max(float(j.get("opacity", 0.15)), 0.02), 1)
    color = hex_to_rgb(j.get("color", "#888888"))
    pages = j.get("pages") or list(range(len(st["doc"])))
    snapshot(st)
    ff = find_font("sans-bold") or find_font("sans")
    font = pymupdf.Font(fontfile=ff) if ff else pymupdf.Font("helv")
    angle = float(j.get("angle", 45))
    for pno in pages:
        page = st["doc"][pno]
        if ff:
            page.insert_font(fontname=OUR + "wm", fontfile=ff)
        ur = page.cropbox  # координаты без поворота
        size = float(j.get("size") or 0) or min(ur.width, ur.height) / max(len(text), 4) * 1.6
        tw = font.text_length(text, fontsize=size)
        c = pymupdf.Point(page.cropbox.width / 2, page.cropbox.height / 2)
        page.insert_text((c.x - tw / 2, c.y + size * 0.35), text, fontsize=size, fontname=OUR + "wm" if ff else "helv",
                         color=color, fill_opacity=opacity, morph=(c, pymupdf.Matrix(angle + page.rotation)),
                         overlay=True)
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/page-op")
def api_page_op(doc_id):
    st = get(doc_id)
    j = request.get_json()
    op = j["op"]
    doc = st["doc"]
    pages = sorted(set(int(p) for p in (j.get("pages") or [j["page"]])))
    if op == "delete" and len(pages) >= len(doc):
        abort(400, "Нельзя удалить все страницы")
    snapshot(st)
    doc = st["doc"]
    if op == "delete":
        doc.delete_pages(pages)
    elif op == "rotate":
        for p in pages:
            doc[p].set_rotation((doc[p].rotation + int(j.get("angle", 90))) % 360)
    elif op == "up" and pages[0] > 0:
        doc.move_page(pages[0], pages[0] - 1)
    elif op == "down" and pages[0] < len(doc) - 1:
        doc.move_page(pages[0], pages[0] + 2)
    elif op == "blank":
        r = doc[pages[-1]].rect
        doc.new_page(pages[-1] + 1, width=r.width, height=r.height)
    # move_page портит кеш страниц у PyMuPDF — переоткрываем из байтов
    reload(st, doc.tobytes())
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/merge")
def api_merge(doc_id):
    st = get(doc_id)
    f = request.files.get("file")
    if not f:
        abort(400, "Нет файла")
    other = pymupdf.open(stream=f.read(), filetype="pdf")
    if other.needs_pass:
        abort(400, "Добавляемый PDF защищён паролем")
    after = request.form.get("after")
    snapshot(st)
    st["doc"].insert_pdf(other, start_at=int(after) + 1 if after not in (None, "") else -1)
    reload(st, st["doc"].tobytes())
    return jsonify(info(doc_id))


def _pt(page, p):
    return from_view_point(page, p)


def _style_css(size, color, font):
    fam = {"serif": "serif", "sans": "sans-serif", "mono": "monospace"}.get(font, "sans-serif")
    return f"font-size:{size}pt; color:{color}; font-family:{fam};"


@app.post("/api/<doc_id>/annot")
def api_annot(doc_id):
    """Комментарии как в Acrobat — настоящие аннотации PDF (их видно и можно менять в любой программе)."""
    st = get(doc_id)
    j = request.get_json()
    t = j["type"]
    snapshot(st, keep_ocr=True)
    page = st["doc"][j["page"]]
    color = hex_to_rgb(j.get("color") or "#ffd400")
    width = float(j.get("width") or 2)
    opacity = float(j.get("opacity") or 1)
    if t == "note":
        if not j.get("text", "").strip():
            abort(400, "Пустой комментарий")
        a = page.add_text_annot(_pt(page, (j["x"], j["y"])), j["text"], icon="Comment")
        a.set_colors(stroke=color)
    elif t in ("highlight", "underline", "strike", "squiggly"):
        rects = [from_view_rect(page, r) for r in (j.get("rects") or [j["bbox"]])]
        fn = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
              "strike": page.add_strikeout_annot, "squiggly": page.add_squiggly_annot}[t]
        a = fn(rects)
        a.set_colors(stroke=color)
        if j.get("text"):
            a.set_info(content=j["text"])
    elif t == "freetext":
        text = j.get("text", "").strip()
        if not text:
            abort(400, "Пустой текст")
        html = "<p>" + "</p><p>".join(esc_html(l) or "&nbsp;" for l in text.split("\n")) + "</p>"
        a = page.add_freetext_annot(from_view_rect(page, j["bbox"]), html, richtext=True,
                                    style=_style_css(float(j.get("size") or 12), j.get("color") or "#000000",
                                                     j.get("font")),
                                    border_width=1 if j.get("border") else 0, rotate=page.rotation,
                                    fill_color=hex_to_rgb(j["fill"]) if j.get("fill") else None)
        a.set_info(content=text)
    elif t == "ink":
        paths = [[tuple(_pt(page, p)) for p in path] for path in j["paths"] if len(path) > 1]
        if not paths:
            abort(400, "Пустой рисунок")
        a = page.add_ink_annot(paths)
        a.set_border(width=width)
        a.set_colors(stroke=color)
    elif t in ("rect", "ellipse"):
        r = from_view_rect(page, j["bbox"])
        a = page.add_rect_annot(r) if t == "rect" else page.add_circle_annot(r)
        a.set_border(width=width)
        a.set_colors(stroke=color, fill=hex_to_rgb(j["fill"]) if j.get("fill") else None)
    elif t in ("line", "arrow"):
        a = page.add_line_annot(_pt(page, j["p1"]), _pt(page, j["p2"]))
        a.set_border(width=width)
        a.set_colors(stroke=color, fill=color)
        if t == "arrow":
            a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
    elif t == "stamp":
        data = base64.b64decode(j["png"].split(",", 1)[-1])
        a = page.add_stamp_annot(from_view_rect(page, j["bbox"]), stamp=data)
    else:
        abort(400, "Неизвестный тип")
    if opacity < 1:
        a.set_opacity(opacity)
    a.set_info(title=j.get("author") or "S.B.STUDIO")
    a.update()
    return jsonify(info(doc_id))


def esc_html(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


ANNOT_RU = {"Text": "Заметка", "Highlight": "Выделение", "Underline": "Подчёркивание", "StrikeOut": "Зачёркивание",
            "Squiggly": "Волнистая линия", "FreeText": "Текстовое поле", "Ink": "Рисунок", "Square": "Прямоугольник",
            "Circle": "Овал", "Line": "Линия", "Stamp": "Штамп", "Polygon": "Многоугольник", "PolyLine": "Ломаная"}


def annots_of(page):
    out = []
    for a in page.annots() or []:
        if a.type[1] in ("Link", "Widget", "Popup"):
            continue
        txt = a.info.get("content", "")
        if not txt and a.type[1] in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
            try:
                txt = page.get_textbox(a.rect).strip()[:200]
            except Exception:
                txt = ""
        c = a.colors.get("stroke") or a.colors.get("fill") or (1, 0.83, 0)
        out.append({"xref": a.xref, "type": a.type[1], "label": ANNOT_RU.get(a.type[1], a.type[1]),
                    "bbox": to_view(page, rect=a.rect), "text": txt, "author": a.info.get("title", ""),
                    "date": a.info.get("modDate") or a.info.get("creationDate") or "",
                    "color": "#%02x%02x%02x" % tuple(int(v * 255) for v in c[:3])})
    return out


@app.get("/api/<doc_id>/annots/<int:pno>")
def api_annots(doc_id, pno):
    st = get(doc_id)
    return jsonify(annots_of(st["doc"][pno]))


@app.get("/api/<doc_id>/annots")
def api_annots_all(doc_id):
    st = get(doc_id)
    return jsonify([dict(a, page=i) for i, p in enumerate(st["doc"]) for a in annots_of(p)])


@app.post("/api/<doc_id>/annot-update")
def api_annot_update(doc_id):
    """Сдвинуть комментарий (dx, dy) или поменять его текст."""
    st = get(doc_id)
    j = request.get_json()
    snapshot(st, keep_ocr=True)
    page = st["doc"][j["page"]]
    for a in page.annots() or []:
        if a.xref != j["xref"]:
            continue
        if "text" in j:
            a.set_info(content=j["text"])
            if a.type[1] == "FreeText":
                c = a.rect
                ds = st["doc"].xref_get_key(a.xref, "DS")  # стиль текста (размер, цвет, шрифт)
                old_style = ds[1].strip("()") if ds[0] == "string" else None
                bw = a.border.get("width", 0) if a.border else 0
                page.delete_annot(a)
                new_text = j["text"].strip()
                if new_text:
                    html = "<p>" + "</p><p>".join(esc_html(l) or "&nbsp;" for l in new_text.split("\n")) + "</p>"
                    n = page.add_freetext_annot(c, html, richtext=True,
                                                style=old_style or _style_css(12, "#000000", "sans"),
                                                border_width=bw or 0, rotate=page.rotation)
                    n.set_info(content=new_text, title="S.B.STUDIO")
                    n.update()
                break
        if "dx" in j:
            d = pymupdf.Point(j["dx"], j["dy"]) * page.derotation_matrix - pymupdf.Point(0, 0) * page.derotation_matrix
            if a.type[1] == "Ink":
                paths = [[tuple(pymupdf.Point(p) + d) for p in path] for path in (a.vertices or [])]
                cols, bw, inf = a.colors, a.border.get("width", 2), a.info
                page.delete_annot(a)
                if paths:
                    n = page.add_ink_annot(paths)
                    n.set_colors(stroke=cols.get("stroke"))
                    n.set_border(width=bw)
                    n.set_info(title=inf.get("title", ""))
                    n.update()
                break
            if a.type[1] in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
                break  # разметка текста привязана к тексту — не двигаем
            if a.type[1] == "Line" and a.vertices:
                p1, p2 = (pymupdf.Point(p) + d for p in a.vertices[:2])
                ends = a.line_ends
                cols, bw, inf = a.colors, a.border.get("width", 2), a.info
                page.delete_annot(a)
                n = page.add_line_annot(p1, p2)
                n.set_colors(stroke=cols.get("stroke"), fill=cols.get("fill"))
                n.set_border(width=bw)
                if ends:
                    n.set_line_ends(*ends)
                n.set_info(title=inf.get("title", ""))
                n.update()
                break
            r = a.rect
            a.set_rect(r + (d.x, d.y, d.x, d.y))
        a.update()
        break
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/annot-delete")
def api_annot_delete(doc_id):
    st = get(doc_id)
    j = request.get_json()
    snapshot(st, keep_ocr=True)
    page = st["doc"][j["page"]]
    for a in page.annots() or []:
        if a.xref == j["xref"]:
            page.delete_annot(a)
            break
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/image")
def api_image(doc_id):
    """Вставить картинку (подпись) в прямоугольник bbox (координаты экрана)."""
    st = get(doc_id)
    j = request.get_json()
    data = base64.b64decode(j["png"].split(",", 1)[-1])
    snapshot(st, keep_ocr=True)
    page = st["doc"][j["page"]]
    page.insert_image(from_view_rect(page, j["bbox"]), stream=data, rotate=-page.rotation % 360, overlay=True)
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/reorder")
def api_reorder(doc_id):
    st = get(doc_id)
    order = [int(v) for v in request.get_json()["order"]]
    if sorted(order) != list(range(len(st["doc"]))):
        abort(400, "Неверный порядок страниц")
    snapshot(st)
    st["doc"].select(order)
    reload(st, st["doc"].tobytes())
    return jsonify(info(doc_id))


def pdf_bytes(doc, password=None):
    out = pymupdf.open(stream=doc.tobytes(), filetype="pdf")
    try:
        out.subset_fonts()  # оставить в шрифтах только нужные символы — файл намного меньше
    except Exception:
        pass
    kw = {}
    if password:
        kw = dict(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password,
                  permissions=-1)
    data = out.tobytes(garbage=3, deflate=True, **kw)
    out.close()
    return data


@app.post("/api/<doc_id>/compress")
def api_compress(doc_id):
    """Сжать: пережать большие картинки и убрать мусор из файла."""
    st = get(doc_id)
    level = request.get_json().get("level", "medium")
    dpi, q = {"low": (200, 85), "medium": (150, 70), "high": (100, 55)}.get(level, (150, 70))
    before = len(pdf_bytes(st["doc"]))
    snapshot(st, keep_ocr=True)
    doc = st["doc"]
    doc.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=q)
    ocr = dict(st["ocr"])
    reload(st, doc.tobytes(garbage=3, deflate=True, deflate_images=True, deflate_fonts=True))
    st["ocr"] = ocr
    after = len(pdf_bytes(st["doc"]))
    return jsonify(dict(info(doc_id), before=before, after=after))


@app.post("/api/<doc_id>/export")
def api_export(doc_id):
    """Готовый PDF для сохранения (по желанию — с паролем)."""
    st = get(doc_id)
    j = request.get_json(silent=True) or {}
    data = pdf_bytes(st["doc"], j.get("password") or None)
    return send_file(io.BytesIO(data), mimetype="application/pdf")


@app.get("/api/<doc_id>/png.zip")
def api_png_zip(doc_id):
    st = get(doc_id)
    dpi = min(max(int(request.args.get("dpi", 150)), 50), 400)
    buf = io.BytesIO()
    stem = Path(st["name"]).stem
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, page in enumerate(st["doc"]):
            z.writestr(f"{stem}-{i + 1:03d}.png", page.get_pixmap(dpi=dpi, alpha=False).tobytes("png"))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=stem + "-png.zip")


OFFICE_EXT = {".doc", ".docx", ".odt", ".rtf", ".txt", ".xls", ".xlsx", ".ods", ".csv", ".ppt", ".pptx", ".odp"}


@app.post("/api/office")
def api_office():
    """Office / LibreOffice -> PDF через LibreOffice без окна."""
    f = request.files.get("file")
    if not f:
        abort(400, "Нет файла")
    ext = Path(f.filename or "").suffix.lower()
    if ext not in OFFICE_EXT:
        abort(400, "Поддерживаются: " + ", ".join(sorted(OFFICE_EXT)))
    soffice = find_soffice()
    if not soffice:
        abort(400, "Для Office → PDF нужен LibreOffice (бесплатно: libreoffice.org). Установите его и повторите.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("input" + ext)
        f.save(src)
        # отдельный профиль, чтобы не мешал уже открытый LibreOffice
        prof = Path(tmp) / "profile"
        r = subprocess.run([soffice, f"-env:UserInstallation={prof.as_uri()}", "--headless", "--convert-to", "pdf",
                            "--outdir", tmp, str(src)], capture_output=True, timeout=180, **NO_WINDOW)
        out = Path(tmp) / "input.pdf"
        if not out.exists():
            abort(400, "LibreOffice не смог сконвертировать: " + r.stderr.decode(errors="ignore")[:300])
        data = out.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    doc_id = uuid.uuid4().hex[:12]
    DOCS[doc_id] = {"doc": doc, "name": Path(f.filename).stem + ".pdf", "undo": [], "redo": [], "ocr": {}}
    return jsonify(info(doc_id))


def text_words(st, pno):
    """Слова страницы для выделения/поиска (координаты экрана) и номер строки каждого слова."""
    page = st["doc"][pno]
    if is_scan(page):
        # фрагменты одной строки (ячейки таблицы, колонки) — в одну визуальную строку, слева направо;
        # 7-е поле — номер фрагмента: при копировании между ячейками ставится табуляция (удобно для Excel)
        items = sorted(_page_words(st, pno)["items"], key=lambda it: ((it["bbox"][1] + it["bbox"][3]) / 2, it["bbox"][0]))
        rows = []
        for it in items:
            y0, y1 = it["bbox"][1], it["bbox"][3]
            row = next((r for r in rows if min(y1, r[1]) - max(y0, r[0]) >= 0.5 * min(y1 - y0, r[1] - r[0])), None)
            if row:
                row[0], row[1] = min(row[0], y0), max(row[1], y1)
                row[2].append(it)
            else:
                rows.append([y0, y1, [it]])
        rows.sort(key=lambda r: r[0])
        out, frag = [], 0
        for lid, r in enumerate(rows):
            for it in sorted(r[2], key=lambda it: it["bbox"][0]):
                for w in it.get("words") or []:
                    out.append([*w[:4], w[4], lid, frag])
                frag += 1
        return out
    out = []
    lines = {}
    for w in page.get_text("words", sort=True):
        r = to_view(page, rect=w[:4]) if page.rotation else list(w[:4])
        lid = lines.setdefault((w[5], w[6]), len(lines))
        out.append([*r, w[4], lid])
    return out


@app.get("/api/<doc_id>/text/<int:pno>")
def api_text(doc_id, pno):
    st = get(doc_id)
    page = st["doc"][pno]
    if is_scan(page) and not tesseract_ok():
        return jsonify({"words": [], "ocrMissing": True})
    return jsonify({"words": text_words(st, pno)})


@app.get("/api/<doc_id>/search")
def api_search(doc_id):
    """Поиск по всему документу (на сканах — по распознанному тексту)."""
    st = get(doc_id)
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify([])
    ql = q.lower()
    hits = []
    scans = [i for i, p in enumerate(st["doc"]) if is_scan(p)]
    if scans and tesseract_ok():
        ocr_many(st, scans)
    for pno, page in enumerate(st["doc"]):
        if is_scan(page) and not tesseract_ok():
            continue
        lines = {}
        for w in text_words(st, pno):
            lines.setdefault(tuple(w[5:7]), []).append(w)  # на сканах — по ячейкам
        for ws in lines.values():
            text, spans = "", []
            for w in ws:
                if text:
                    text += " "
                spans.append((len(text), len(text) + len(w[4]), w))
                text += w[4]
            low, i0 = text.lower(), 0
            while (i := low.find(ql, i0)) >= 0:
                sel = [w for a_, b_, w in spans if a_ < i + len(ql) and b_ > i]
                if sel:
                    hits.append({"page": pno, "rect": [min(w[0] for w in sel), min(w[1] for w in sel),
                                                       max(w[2] for w in sel), max(w[3] for w in sel)],
                                 "context": text[max(0, i - 40): i + len(ql) + 40]})
                i0 = i + 1
        if len(hits) > 500:
            break
    return jsonify(hits)


@app.get("/api/<doc_id>/fields/<int:pno>")
def api_fields(doc_id, pno):
    st = get(doc_id)
    page = st["doc"][pno]
    out = []
    for w in page.widgets() or []:
        t = w.field_type_string
        d = {"xref": w.xref, "type": t, "name": w.field_name, "label": w.field_label or w.field_name,
             "value": w.field_value, "rect": to_view(page, rect=w.rect), "readonly": bool(w.field_flags & 1),
             "size": w.text_fontsize or 0}
        if t in ("CheckBox", "RadioButton"):
            d["on"] = w.on_state()
            d["checked"] = w.field_value not in (False, "Off", "", None)
        if t in ("ComboBox", "ListBox"):
            d["options"] = [o if isinstance(o, str) else o[1] for o in (w.choice_values or [])]
        if t == "Text":
            d["multiline"] = bool(w.field_flags & 4096)
        out.append(d)
    return jsonify(out)


@app.post("/api/<doc_id>/field")
def api_field(doc_id):
    st = get(doc_id)
    j = request.get_json()
    snapshot(st, keep_ocr=True)
    page = st["doc"][j["page"]]
    for w in page.widgets() or []:
        if w.xref == j["xref"]:
            if w.field_type_string in ("CheckBox", "RadioButton"):
                w.field_value = w.on_state() if j["value"] else "Off"
            else:
                w.field_value = j["value"]
            w.update()
            break
    return jsonify(info(doc_id))


@app.get("/api/<doc_id>/links/<int:pno>")
def api_links(doc_id, pno):
    st = get(doc_id)
    page = st["doc"][pno]
    out = []
    for l in page.get_links():
        d = {"rect": to_view(page, rect=l["from"])}
        if l.get("uri"):
            d["uri"] = l["uri"]
        elif l.get("page", -1) >= 0:
            d["page"] = l["page"]
        else:
            continue
        out.append(d)
    return jsonify(out)


@app.get("/api/<doc_id>/toc")
def api_toc(doc_id):
    st = get(doc_id)
    return jsonify(st["doc"].get_toc(simple=True))


@app.post("/api/<doc_id>/toc")
def api_toc_set(doc_id):
    st = get(doc_id)
    toc = request.get_json()["toc"]
    snapshot(st, keep_ocr=True)
    st["doc"].set_toc([[int(l), str(t), int(p)] for l, t, p in toc])
    return jsonify(info(doc_id))


@app.get("/api/<doc_id>/meta")
def api_meta(doc_id):
    st = get(doc_id)
    doc = st["doc"]
    m = doc.metadata or {}
    p0 = doc[0].rect
    return jsonify({**{k: m.get(k) or "" for k in ("title", "author", "subject", "keywords", "creator", "producer",
                                                  "creationDate", "modDate", "format")},
                    "pages": len(doc), "size": len(pdf_bytes(doc)), "name": st["name"],
                    "pageSize": f"{p0.width / 72 * 25.4:.0f} × {p0.height / 72 * 25.4:.0f} мм",
                    "scans": sum(is_scan(p) for p in doc), "fields": sum(1 for p in doc for _ in (p.widgets() or [])),
                    "annots": sum(len(annots_of(p)) for p in doc)})


@app.post("/api/<doc_id>/meta")
def api_meta_set(doc_id):
    st = get(doc_id)
    j = request.get_json()
    snapshot(st, keep_ocr=True)
    m = dict(st["doc"].metadata or {})
    for k in ("title", "author", "subject", "keywords"):
        if k in j:
            m[k] = j[k]
    st["doc"].set_metadata({k: v for k, v in m.items() if k not in ("format", "encryption")})
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/ocr-layer")
def api_ocr_layer(doc_id):
    """«Распознать текст»: добавить на сканы невидимый слой текста —
    после сохранения в файле работают поиск и копирование в любой программе."""
    st = get(doc_id)
    if not tesseract_ok():
        abort(400, "Нужен Tesseract")
    todo = [i for i, p in enumerate(st["doc"])
            if is_scan(p) and not any(f[4] == OUR + "ocr" for f in p.get_fonts())]
    for i in todo:
        _page_words(st, i)  # распознать до snapshot — результат сохранится
    snapshot(st, keep_ocr=True)
    ff = find_font("serif")
    n = 0
    for i in todo:
        page = st["doc"][i]
        fname = OUR + "ocr"
        page.insert_font(fontname=fname, fontfile=ff)
        font = font_obj("serif")
        for it in st["ocr"][i]:
            for w in (it.get("words") or []):
                tl = font.text_length(w[4], fontsize=1)
                if tl <= 0:
                    continue
                size = max(min((w[2] - w[0]) / tl, (w[3] - w[1]) * 1.6), 2)
                pt = from_view_point(page, (w[0], w[3] - (w[3] - w[1]) * 0.12))
                page.insert_text(pt, w[4], fontsize=size, fontname=fname, render_mode=3, rotate=page.rotation)
                n += 1
    return jsonify(dict(info(doc_id), words=n, pagesDone=len(todo)))


@app.post("/api/<doc_id>/extract")
def api_extract(doc_id):
    """Выбранные страницы — в отдельный PDF."""
    st = get(doc_id)
    pages = [int(p) for p in request.get_json()["pages"]]
    src = pymupdf.open(stream=st["doc"].tobytes(), filetype="pdf")
    src.select(pages)
    return send_file(io.BytesIO(pdf_bytes(src)), mimetype="application/pdf")


@app.post("/api/<doc_id>/split")
def api_split(doc_id):
    """Разделить на файлы по N страниц (zip)."""
    st = get(doc_id)
    every = max(int(request.get_json().get("every", 1)), 1)
    stem = Path(st["name"]).stem
    data = st["doc"].tobytes()
    n = len(st["doc"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for a in range(0, n, every):
            part = pymupdf.open(stream=data, filetype="pdf")
            part.select(list(range(a, min(a + every, n))))
            b = min(a + every, n)
            z.writestr(f"{stem}_{a + 1:03d}" + (f"-{b:03d}" if b - a > 1 else "") + ".pdf", pdf_bytes(part))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=stem + "-части.zip")


@app.post("/api/<doc_id>/undo")
def api_undo(doc_id):
    st = get(doc_id)
    if st["undo"]:
        st["redo"].append((st["doc"].tobytes(), copy.deepcopy(st["ocr"])))
        data, ocr = st["undo"].pop()
        reload(st, data)
        st["ocr"] = ocr
    st["rev"] = st.get("rev", 0) + 1
    return jsonify(info(doc_id))


@app.post("/api/<doc_id>/redo")
def api_redo(doc_id):
    st = get(doc_id)
    if st["redo"]:
        st["undo"].append((st["doc"].tobytes(), copy.deepcopy(st["ocr"])))
        data, ocr = st["redo"].pop()
        reload(st, data)
        st["ocr"] = ocr
    st["rev"] = st.get("rev", 0) + 1
    return jsonify(info(doc_id))


@app.get("/api/<doc_id>/download")
def api_download(doc_id):
    st = get(doc_id)
    return send_file(io.BytesIO(pdf_bytes(st["doc"])), mimetype="application/pdf", as_attachment=True,
                     download_name=Path(st["name"]).stem + ".pdf")


@app.errorhandler(400)
@app.errorhandler(404)
def err(e):
    return jsonify({"error": e.description}), e.code


@app.errorhandler(Exception)
def err500(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):  # 401/403/413 и т. п. — отдаём как есть
        return jsonify({"error": e.description}), e.code
    if isinstance(e, IndexError):  # запрос к странице, которой нет (документ уже другой)
        return jsonify({"error": "Страницы нет"}), 404
    app.logger.exception(e)
    return jsonify({"error": f"Ошибка: {e}"}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8765))
    print(f"PDF-редактор: http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=False)
