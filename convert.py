"""Преобразование PDF → Word / Excel / PowerPoint на свободных библиотеках.

Сначала по каждой странице строится «макет» в координатах экрана (pt, y вниз):
  * строки текста (из самого PDF или из распознанного скана) с шрифтом, размером, жирностью, цветом;
  * таблицы — по линиям, найденным на отрисовке страницы (работает и для сканов), с объединёнными ячейками;
  * картинки — области «чернил», не занятые текстом и таблицами (фото, логотипы, печати, подписи).
Потом макет записывается в DOCX (python-docx), XLSX (openpyxl) или PPTX (python-pptx).
"""
from __future__ import annotations

import io
import re
from copy import deepcopy

import numpy as np
from PIL import Image

RULE_DPI = 100          # отрисовка для поиска линий таблиц
INK_DPI = 25            # грубая сетка для поиска картинок
IMG_DPI = 150           # качество вырезанных картинок


# ---------------------------------------------------------------- макет страницы

class _View:
    """Страница в координатах, в которых строится макет: как на экране или «развёрнутая» (без /Rotate)."""

    def __init__(self, page, unrot=False):
        self.page, self.unrot = page, unrot and page.rotation
        r = page.rect
        if self.unrot and page.rotation in (90, 270):
            self.w, self.h = r.height, r.width
        else:
            self.w, self.h = r.width, r.height
        self._cache = {}

    def image(self, dpi, annots=True):
        key = (dpi, annots)
        if key not in self._cache:
            im = self.page.get_pixmap(dpi=dpi, annots=annots).img
            if self.unrot:
                im = im.rotate(self.page.rotation, expand=True)
            self._cache[key] = im
        return self._cache[key]

    def crop(self, dpi, r):
        im = self.image(dpi)
        k = dpi / 72
        return im.crop((int(r[0] * k), int(r[1] * k), int(r[2] * k + 0.999), int(r[3] * k + 0.999)))


def _font_family(name: str, kind: str | None = None) -> str:
    n = re.sub(r"^[A-Z]{6}\+", "", name or "")
    n = re.sub(r"^PEd-", "", n)
    low = n.lower()
    kind = kind or ""
    if kind.startswith("sans"):
        return "Arial"
    if kind.startswith("serif") or any(k in low for k in ("times", "serif", "roman", "georgia", "cambria", "garamond")) \
            and "sans" not in low:
        return "Times New Roman"
    if any(k in low for k in ("courier", "mono", "consol")):
        return "Courier New"
    if any(k in low for k in ("arial", "helvet", "sans", "verdana", "tahoma", "calibri", "segoe", "dejavu")):
        return "Arial"
    base = re.split(r"[-,]", n)[0].strip()
    return base or "Times New Roman"


def _rgb(c):
    if c is None:
        return (0, 0, 0)
    if isinstance(c, (tuple, list)):
        return tuple(int(max(0, min(1, v)) * 255) if isinstance(v, float) and v <= 1 else int(v) for v in c[:3])
    c = int(c)
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


def _native_lines(page, unrot=False):
    """Строки текста страницы в координатах экрана; повёрнутый внутри страницы текст пропускается."""
    import pdfcore
    m = pdfcore.Matrix(1, 0, 0, 1, 0, 0) if unrot else page.rotation_matrix
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            dx, dy = ln.get("dir", (1, 0))
            vx, vy = dx * m.a + dy * m.c, dx * m.b + dy * m.d
            if abs(vy) > 0.05 or vx <= 0:
                continue
            spans = []
            for sp in ln["spans"]:
                t = sp["text"]
                if not t:
                    continue
                font = sp.get("font", "")
                fl = sp.get("flags", 0)
                spans.append(dict(
                    text=t, size=float(sp["size"]), family=_font_family(font),
                    bold=bool(fl & 16) or bool(re.search(r"bold|black|heavy|semibold", font, re.I)),
                    italic=bool(fl & 2) or bool(re.search(r"italic|oblique", font, re.I)),
                    color=_rgb(sp.get("color", 0))))
            if not spans or not "".join(s["text"] for s in spans).strip():
                continue
            bb = pdfcore.Rect(ln["bbox"]) * m
            out.append(dict(bbox=[bb.x0, bb.y0, bb.x1, bb.y1], spans=spans))
    return out


def _ocr_lines(items):
    out = []
    for it in items or []:
        t = (it.get("text") or "").strip()
        if not t:
            continue
        out.append(dict(bbox=list(it["bbox"]), spans=[dict(
            text=t, size=float(it.get("size") or 11), family=_font_family(it.get("font", ""), it.get("kind") or "serif"),
            bold=bool(it.get("bold")), italic=False, color=_rgb(it.get("color")) if it.get("color") else (0, 0, 0))]))
    return out


def _line_text(ln):
    return "".join(s["text"] for s in ln["spans"])


def _size(ln):
    return max((s["size"] for s in ln["spans"]), default=11)


# ---------------------------------------------------------------- линии и таблицы

def _runs(mask, min_len):
    """Отрезки подряд идущих True по строкам: (row, x0, x1)."""
    p = np.zeros((mask.shape[0], mask.shape[1] + 2), np.int8)
    p[:, 1:-1] = mask
    d = np.diff(p, axis=1)
    rs, cs = np.nonzero(d == 1)
    re_, ce = np.nonzero(d == -1)
    keep = (ce - cs) >= min_len
    return list(zip(rs[keep].tolist(), cs[keep].tolist(), ce[keep].tolist()))


def _chain(runs, ytol=2, xgap=6):
    """Склеивает отрезки одной (возможно, чуть наклонной) линии."""
    runs = sorted(runs, key=lambda r: (r[1], r[0]))
    lines = []
    for y, x0, x1 in runs:
        for L in lines:
            if abs(L["ye"] - y) <= ytol and x0 <= L["x1"] + xgap and x1 >= L["x0"] - xgap:
                L["x0"], L["x1"] = min(L["x0"], x0), max(L["x1"], x1)
                L["ys"].append(y)
                L["ye"] = y
                break
        else:
            lines.append(dict(x0=x0, x1=x1, ys=[y], ye=y))
    return [(sum(L["ys"]) / len(L["ys"]), L["x0"], L["x1"]) for L in lines]


def _rulings(view, lines, pictures=()):
    """Горизонтальные и вертикальные линии страницы (pt). pictures — области вставленных картинок:
    контуры внутри картинки — не таблица."""
    g = np.asarray(view.image(RULE_DPI, annots=False).convert("L")).astype(np.int16)
    k = RULE_DPI / 72
    # тонкая линия скана часто «размазана» на два ряда пикселей — учитываем пару соседних рядов/столбцов
    pair_v = np.full_like(g, 255)
    pair_v[:-1, :] = (g[:-1, :] + g[1:, :]) // 2
    pair_h = np.full_like(g, 255)
    pair_h[:, :-1] = (g[:, :-1] + g[:, 1:]) // 2
    dh = (g < 165) | (pair_v < 205)
    dv = (g < 165) | (pair_h < 205)
    for ln in lines:  # буквы не должны давать «вертикальных линий»
        x0, y0, x1, y1 = ln["bbox"]
        sl = (slice(max(0, int(y0 * k) + 1), max(0, int(y1 * k) - 1)), slice(max(0, int(x0 * k) + 1), max(0, int(x1 * k) - 1)))
        dh[sl] = False
        dv[sl] = False
    for x0, y0, x1, y1 in pictures:
        sl = (slice(max(0, int(y0 * k) - 1), max(0, int(y1 * k) + 2)), slice(max(0, int(x0 * k) - 1), max(0, int(x1 * k) + 2)))
        dh[sl] = False
        dv[sl] = False
    # закрыть разрывы в 1-2 пикселя
    a = dh.copy()
    dh[:, 1:] |= a[:, :-1]
    dh[:, 2:] |= a[:, :-2]
    a = dv.copy()
    dv[1:, :] |= a[:-1, :]
    dv[2:, :] |= a[:-2, :]
    H = [(y / k, x0 / k, x1 / k) for y, x0, x1 in _chain(_runs(dh, int(24 * k)))]
    V = [(x / k, y0 / k, y1 / k) for x, y0, y1 in _chain(_runs(dv.T, int(9 * k)))]
    H = [h for h in H if h[2] - h[1] >= 24]
    V = [v for v in V if v[2] - v[1] >= 9]
    return H, V, g.shape


def _cluster(vals, tol):
    vals = sorted(vals)
    out = []
    for v in vals:
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def _tables(H, V, page_w, page_h):
    T = 3.0
    n_h = len(H)
    nodes = list(range(n_h + len(V)))
    parent = nodes[:]

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, (y, hx0, hx1) in enumerate(H):
        for j, (x, vy0, vy1) in enumerate(V):
            if hx0 - T <= x <= hx1 + T and vy0 - T <= y <= vy1 + T:
                parent[find(i)] = find(n_h + j)
    groups = {}
    for n in nodes:
        groups.setdefault(find(n), []).append(n)
    tables = []
    for g in groups.values():
        hs = [H[n] for n in g if n < n_h]
        vs = [V[n - n_h] for n in g if n >= n_h]
        if len(hs) < 2 or len(vs) < 2:
            continue
        ys = _cluster([h[0] for h in hs], 4)
        xs = _cluster([v[0] for v in vs], 4)
        if len(ys) < 2 or len(xs) < 2:
            continue
        x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
        if (x1 - x0) * (y1 - y0) > 0.6 * page_w * page_h and (len(xs) == 2 and len(ys) == 2):
            continue  # рамка вокруг всей страницы
        nr, nc = len(ys) - 1, len(xs) - 1

        def vborder(c, r):  # есть ли линия между столбцами c-1 и c в строке r
            x, ym = xs[c], (ys[r] + ys[r + 1]) / 2
            return any(abs(v[0] - x) <= T and v[1] - T <= ym <= v[2] + T for v in vs)

        def hborder(r, c):
            y, xm = ys[r], (xs[c] + xs[c + 1]) / 2
            return any(abs(h[0] - y) <= T and h[1] - T <= xm <= h[2] + T for h in hs)

        cid = list(range(nr * nc))

        def f(a):
            while cid[a] != a:
                cid[a] = cid[cid[a]]
                a = cid[a]
            return a

        for r in range(nr):
            for c in range(nc):
                if c + 1 < nc and not vborder(c + 1, r):
                    cid[f(r * nc + c)] = f(r * nc + c + 1)
                if r + 1 < nr and not hborder(r + 1, c):
                    cid[f(r * nc + c)] = f((r + 1) * nc + c)
        regs = {}
        for r in range(nr):
            for c in range(nc):
                regs.setdefault(f(r * nc + c), []).append((r, c))
        cells = []
        for rc in regs.values():
            r0, r1 = min(r for r, _ in rc), max(r for r, _ in rc)
            c0, c1 = min(c for _, c in rc), max(c for _, c in rc)
            cells.append(dict(r0=r0, r1=r1, c0=c0, c1=c1, bbox=[xs[c0], ys[r0], xs[c1 + 1], ys[r1 + 1]], lines=[]))
        if nr * nc == 1 and False:
            continue
        tables.append(dict(xs=xs, ys=ys, bbox=[x0, y0, x1, y1], cells=cells))
    return tables


# ---------------------------------------------------------------- картинки

def _image_regions(view, lines, tables, ruling_h, ruling_v, pictures=()):
    rgb = np.asarray(view.image(INK_DPI * 2).convert("RGB")).astype(np.int16)
    k = INK_DPI * 2 / 72
    gray = rgb.mean(axis=2)
    sat = rgb.max(axis=2) - rgb.min(axis=2)
    ink = (gray < 170) | (sat > 50)
    H, W = ink.shape

    def clear(x0, y0, x1, y1, pad):
        ink[max(0, int((y0 - pad) * k)):max(0, int((y1 + pad) * k) + 1),
            max(0, int((x0 - pad) * k)):max(0, int((x1 + pad) * k) + 1)] = False

    for ln in lines:
        clear(*ln["bbox"], pad=1.5)
    for t in tables:
        clear(*t["bbox"], pad=2)
    # линии вне таблиц не стираем: тонкая линия сама по себе отсеется по размеру,
    # а залитая плашка (например, «Скрыть») должна попасть в документ рисунком
    for b in pictures:  # вставленная картинка — отдельный рисунок, не сливаем её с соседними пятнами
        clear(*b, pad=1)
    # сетка 2×2 пикселя = 1 клетка ~ 2.9 pt; связность с допуском в 2 клетки
    cs = 2
    gh, gw = (H + cs - 1) // cs, (W + cs - 1) // cs
    grid = np.zeros((gh, gw), bool)
    for dy in range(cs):
        for dx in range(cs):
            sub = ink[dy::cs, dx::cs]
            grid[:sub.shape[0], :sub.shape[1]] |= sub
    seen = np.zeros_like(grid)
    regs = []
    ys, xs = np.nonzero(grid)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if seen[sy, sx]:
            continue
        stack = [(sy, sx)]
        seen[sy, sx] = True
        y0 = y1 = sy
        x0 = x1 = sx
        n = 0
        while stack:
            y, x = stack.pop()
            n += 1
            y0, y1, x0, x1 = min(y0, y), max(y1, y), min(x0, x), max(x1, x)
            for ny in range(max(0, y - 2), min(gh, y + 3)):
                for nx in range(max(0, x - 2), min(gw, x + 3)):
                    if grid[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        s = cs / k
        r = [x0 * s, y0 * s, (x1 + 1) * s, (y1 + 1) * s]
        if r[2] - r[0] >= 20 and r[3] - r[1] >= 14 and n >= 12:
            regs.append(r)
    regs = [list(b) for b in pictures] + regs
    out = []
    for r in regs:
        r = [max(0, r[0] - 2), max(0, r[1] - 2), min(view.w, r[2] + 2), min(view.h, r[3] + 2)]
        im = view.crop(IMG_DPI, r).convert("RGB")
        from PIL import ImageDraw
        dr = ImageDraw.Draw(im)
        kk = IMG_DPI / 72
        for ln in lines:  # текст уже есть в документе — на картинке его быть не должно
            b = ln["bbox"]
            if b[2] > r[0] and b[0] < r[2] and b[3] > r[1] and b[1] < r[3]:
                dr.rectangle([(b[0] - r[0] - 1) * kk, (b[1] - r[1] - 1) * kk, (b[2] - r[0] + 1) * kk, (b[3] - r[1] + 1) * kk],
                             fill=(255, 255, 255))
        # белый фон прозрачный: рисунок не закрывает текст, который лежит под ним или рядом
        a = np.asarray(im).astype(np.int16)
        alpha = np.where(a.min(axis=2) >= 248, 0, 255).astype(np.uint8)
        im = im.convert("RGBA")
        im.putalpha(Image.fromarray(alpha))
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        out.append(dict(bbox=r, png=buf.getvalue()))
    return out


# ---------------------------------------------------------------- сборка страницы

def _y_overlap(a, b):
    return min(a[3], b[3]) - max(a[1], b[1])


def _blocks(lines):
    """Строки, стоящие друг под другом, собираются в блоки (колонки шапки, подписи, абзацы)."""
    blocks = []
    for ln in sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0])):
        sz = _size(ln)
        best, bg = None, None
        for b in blocks:
            last = b["lines"][-1]
            g = ln["bbox"][1] - last["bbox"][3]
            lo, hi = max(b["bbox"][0], ln["bbox"][0]), min(b["bbox"][2], ln["bbox"][2])
            if -0.4 * sz < g < 1.3 * min(sz, _size(last)) and hi - lo > 0:
                if bg is None or g < bg:
                    best, bg = b, g
        if best:
            best["lines"].append(ln)
            bb = best["bbox"]
            best["bbox"] = [min(bb[0], ln["bbox"][0]), bb[1], max(bb[2], ln["bbox"][2]), max(bb[3], ln["bbox"][3])]
        else:
            blocks.append(dict(bbox=list(ln["bbox"]), lines=[ln]))
    return blocks


def _block_align(b):
    ls = b["lines"]
    if len(ls) < 2:
        return None
    x0s = [l["bbox"][0] for l in ls]
    x1s = [l["bbox"][2] for l in ls]
    cs = [(l["bbox"][0] + l["bbox"][2]) / 2 for l in ls]
    spread = lambda v: max(v) - min(v)  # noqa: E731
    if spread(x0s) < 3:
        return "left"
    if spread(cs) < 4:
        return "center"
    if spread(x1s) < 3:
        return "right"
    return None


LIST_RE = re.compile(r"^\s*(\d{1,3}[.)]|[a-zа-я][.)]|[-–—•●▪]\s)\s*\S", re.I)


def _paragraphs(lines, left, right, forced=None):
    """Строки одного блока — в абзацы с выравниванием."""
    out = []
    width = max(1.0, right - left)
    for ln in sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0])):
        p = out[-1] if out else None
        if p:
            last = p["lines"][-1]
            sz, psz = _size(ln), _size(last)
            gap = ln["bbox"][1] - last["bbox"][3]
            same_font = abs(sz - psz) < 0.6 and ln["spans"][0]["bold"] == last["spans"][0]["bold"]
            full = last["bbox"][2] > left + 0.8 * width
            aligned = abs(ln["bbox"][0] - p["lines"][0]["bbox"][0]) < 2.5 * sz or \
                (len(p["lines"]) > 1 and abs(ln["bbox"][0] - p["lines"][1]["bbox"][0]) < 2)
            item = LIST_RE.match(_line_text(ln)) is not None  # «2. …», «— …»: новый пункт списка
            if same_font and full and aligned and not item and -0.3 * sz < gap < 0.8 * sz and forced is None:
                p["lines"].append(ln)
                p["bbox"] = [min(p["bbox"][0], ln["bbox"][0]), p["bbox"][1], max(p["bbox"][2], ln["bbox"][2]), ln["bbox"][3]]
                continue
        out.append(dict(kind="para", bbox=list(ln["bbox"]), lines=[ln]))
    for p in out:
        x0, x1 = p["bbox"][0], p["bbox"][2]
        lm, rm = x0 - left, right - x1
        if forced:
            p["align"] = forced
        elif len(p["lines"]) == 1 and lm > 0.12 * width and rm > 0.12 * width and abs(lm - rm) < 0.08 * width:
            p["align"] = "center"
        elif len(p["lines"]) == 1 and rm < 0.03 * width and lm > 0.25 * width:
            p["align"] = "right"
        elif len(p["lines"]) > 2 and all(abs(l["bbox"][2] - x1) < 3 for l in p["lines"][:-1]) and \
                all(abs(l["bbox"][0] - p["lines"][1]["bbox"][0]) < 3 for l in p["lines"][1:]):
            p["align"] = "justify"
        else:
            p["align"] = "left"
    return out


def _flow(lines, left, right):
    """Свободный текст: блоки, стоящие рядом, — в колонки, остальное — в абзацы."""
    blocks = sorted(_blocks(lines), key=lambda b: b["bbox"][1])
    groups = []
    for b in blocks:
        for g in groups:
            if any(_y_overlap(b["bbox"], o["bbox"]) > 2 for o in g):
                g.append(b)
                break
        else:
            groups.append([b])
    # слить группы, которые после добавления блоков стали пересекаться
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if any(_y_overlap(a["bbox"], c["bbox"]) > 2 for a in groups[i] for c in groups[j]):
                    groups[i] += groups.pop(j)
                    merged = True
                    break
            if merged:
                break
    out = []
    for g in groups:
        if len(g) == 1:
            out += _paragraphs(g[0]["lines"], left, right)
            continue
        g.sort(key=lambda b: b["bbox"][0])
        cols = []
        for b in g:
            if cols and b["bbox"][0] < cols[-1]["bbox"][2] - 2:  # блоки внахлёст — в одну колонку
                c = cols[-1]
                c["lines"] += b["lines"]
                c["bbox"] = [min(c["bbox"][0], b["bbox"][0]), min(c["bbox"][1], b["bbox"][1]),
                             max(c["bbox"][2], b["bbox"][2]), max(c["bbox"][3], b["bbox"][3])]
            else:
                cols.append(dict(bbox=list(b["bbox"]), lines=list(b["lines"])))
        if len(cols) == 1:
            out += _paragraphs(cols[0]["lines"], left, right)
            continue
        for c in cols:
            c["paras"] = _paragraphs(c["lines"], c["bbox"][0], c["bbox"][2], forced=_block_align(c) or "left")
        bb = [min(c["bbox"][0] for c in cols), min(c["bbox"][1] for c in cols),
              max(c["bbox"][2] for c in cols), max(c["bbox"][3] for c in cols)]
        out.append(dict(kind="cols", bbox=bb, cols=cols))
    return out


def page_layout(page, ocr_items=None, ocr_cell=None):
    """Макет страницы. ocr_items — распознанный текст скана; ocr_cell(page, bbox) — дочитать пустую ячейку."""
    unrot = False
    if ocr_items is not None:
        lines = _ocr_lines(ocr_items)
    else:
        lines = _native_lines(page)
        if page.rotation:
            alt = _native_lines(page, unrot=True)
            if len(alt) > 2 * max(1, len(lines)):  # текст «лежит на боку» — страницу разворачиваем обратно
                lines, unrot = alt, True
    view = _View(page, unrot)
    W, H = view.w, view.h
    import pdfcore
    pictures = []
    if ocr_items is None and not unrot:  # у скана вся страница — картинка, там таблицы как раз ищем
        area = abs(page.rect)
        for im in page.get_image_info():
            r = pdfcore.Rect(im["bbox"]) & page.rect
            if not r.is_empty and abs(r) < 0.6 * area:
                pictures.append(tuple(r))
    hr, vr, _ = _rulings(view, lines, pictures)
    tables = _tables(hr, vr, W, H)
    free = []
    for ln in lines:
        cx, cy = (ln["bbox"][0] + ln["bbox"][2]) / 2, (ln["bbox"][1] + ln["bbox"][3]) / 2
        for t in tables:
            cell = next((c for c in t["cells"] if c["bbox"][0] <= cx <= c["bbox"][2] and c["bbox"][1] <= cy <= c["bbox"][3]), None)
            if cell:
                cell["lines"].append(ln)
                break
        else:
            free.append(ln)
    keep = []
    for t in tables:  # таблица 1×1 с абзацем внутри — это рамка, а не таблица
        if len(t["cells"]) == 1 and len(t["cells"][0]["lines"]) > 3:
            free.extend(t["cells"][0]["lines"])
        else:
            keep.append(t)
    tables = keep
    if ocr_items is not None and ocr_cell:
        # на сканах распознавание всей страницы иногда пропускает короткие числа в ячейках — дочитываем
        for t in tables:
            numcol = {}
            for c in t["cells"]:
                if c["r0"] > 0 and c["c0"] == c["c1"] and c["lines"]:
                    ok = _num(" ".join(_line_text(l) for l in c["lines"])) is not None
                    a, b = numcol.get(c["c0"], (0, 0))
                    numcol[c["c0"]] = (a + ok, b + 1)
            for c in t["cells"]:
                x0, y0, x1, y1 = c["bbox"]
                if c["lines"] or x1 - x0 < 8 or y1 - y0 < 8:
                    continue
                a, b = numcol.get(c["c0"], (0, 0))
                try:
                    res = ocr_cell(page, [x0 + 2, y0 + 2, x1 - 2, y1 - 2], numeric=b > 0 and a * 2 > b)
                except Exception:
                    res = None
                if res and res.get("text", "").strip():
                    same = [l for o in t["cells"] if o["c0"] == c["c0"] and o["r0"] > 0 for l in o["lines"]]
                    sizes = sorted(_size(l) for l in same) or sorted(_size(l) for o in t["cells"] for l in o["lines"])
                    sz = float(res.get("size") or (sizes[len(sizes) // 2] if sizes else min(11.0, (y1 - y0) * 0.6)))
                    als = [_cell_align(o) for o in t["cells"] if o["c0"] == c["c0"] and o["r0"] > 0 and o["lines"]]
                    c["align"] = max(set(als), key=als.count) if als else "center"
                    bb = res.get("bbox") or [x0 + 2, y0 + 2, x1 - 2, y1 - 2]
                    ln = dict(bbox=bb, spans=[dict(text=res["text"].strip(), size=sz, family="Times New Roman",
                                                   bold=bool(res.get("bold")), italic=False, color=(0, 0, 0))])
                    c["lines"].append(ln)
                    lines.append(ln)
    for t in tables:
        for c in t["cells"]:
            c["lines"].sort(key=lambda l: (round(l["bbox"][1]), l["bbox"][0]))
    images = _image_regions(view, lines, tables, hr, vr, pictures)
    xs = [l["bbox"][0] for l in lines] + [t["bbox"][0] for t in tables]
    xe = [l["bbox"][2] for l in lines] + [t["bbox"][2] for t in tables]
    left = min(xs) if xs else 72
    right = max(xe) if xe else W - 72
    elems = _flow(free, left, right)
    for t in tables:
        elems.append(dict(kind="table", bbox=t["bbox"], table=t))
    elems.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))
    return dict(w=W, h=H, left=left, right=right, elems=elems, images=images, lines=lines)


def _cell_align(cell):
    if cell.get("align"):
        return cell["align"]
    if not cell["lines"]:
        return "left"
    x0, _, x1, _ = cell["bbox"]
    w = x1 - x0
    lx0 = min(l["bbox"][0] for l in cell["lines"])
    lx1 = max(l["bbox"][2] for l in cell["lines"])
    lm, rm = lx0 - x0, x1 - lx1
    if lm > 0.12 * w and abs(lm - rm) < max(6, 0.15 * w):
        return "center"
    if rm < 0.1 * w and lm > 0.3 * w:
        return "right"
    return "left"


# ---------------------------------------------------------------- Word

def to_docx(layouts) -> bytes:
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    AL = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER,
          "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Times New Roman"
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    st.font.size = Pt(11)
    st.paragraph_format.space_after = Pt(0)
    st.paragraph_format.space_before = Pt(0)
    body = doc.element.body
    for el in list(body):
        if el.tag != qn("w:sectPr"):
            body.remove(el)

    def runs(par, spans):
        for s in spans:
            r = par.add_run(s["text"])
            f = r.font
            f.name = s["family"]
            r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), s["family"])
            f.size = Pt(max(1, round(s["size"] * 2) / 2))
            f.bold = s["bold"] or None
            f.italic = s["italic"] or None
            if s["color"] != (0, 0, 0):
                f.color.rgb = RGBColor(*s["color"])

    def line_spans(lines):
        out = []
        for i, ln in enumerate(lines):
            sp = [dict(s) for s in ln["spans"]]
            if i:
                prev = out[-1]["text"] if out else ""
                if prev.endswith("-") and sp[0]["text"][:1].islower():
                    out[-1]["text"] = prev[:-1]
                elif not prev.endswith(" "):
                    out.append(dict(sp[0], text=" "))
            out.extend(sp)
        return out

    def add_para(container, e, left, gap, new=True):
        par = container.add_paragraph() if new else container.paragraphs[0]
        pf = par.paragraph_format
        lines = e["lines"]
        if gap > 0.5:
            pf.space_before = Pt(min(gap, 300))
        body_x = min(e["bbox"][0], lines[1]["bbox"][0] if len(lines) > 1 else 1e9)
        if e["align"] in ("left", "justify"):
            pf.left_indent = Pt(max(0.0, body_x - left))
            if len(lines) > 1 and abs(lines[0]["bbox"][0] - lines[1]["bbox"][0]) > 1:
                pf.first_line_indent = Pt(lines[0]["bbox"][0] - lines[1]["bbox"][0])
        pf.alignment = AL[e["align"]]
        pitch = ((lines[-1]["bbox"][3] - lines[0]["bbox"][1]) / len(lines)) if len(lines) > 1 else \
            (lines[0]["bbox"][3] - lines[0]["bbox"][1])
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(max(pitch, _size(lines[0]) * 1.15))
        runs(par, line_spans(lines))
        return par

    def tab_par(par, e, left):
        from docx.enum.text import WD_TAB_ALIGNMENT
        pf = par.paragraph_format
        if e["align"] == "right":
            pos, kind = e["bbox"][2] - left, WD_TAB_ALIGNMENT.RIGHT
        else:
            pos, kind = e["bbox"][0] - left, WD_TAB_ALIGNMENT.LEFT
        pf.alignment = AL["left"]
        pf.tab_stops.add_tab_stop(Pt(max(0.0, pos)), kind)
        par.add_run("\t")
        runs(par, line_spans(e["lines"]))

    def table_props(tb, indent, width):
        tblPr = tb._tbl.tblPr
        for tag in ("w:tblW", "w:tblInd", "w:tblCellMar"):
            for x in tblPr.findall(qn(tag)):
                tblPr.remove(x)
        order = ["w:tblStyle", "w:tblpPr", "w:tblOverlap", "w:bidiVisual", "w:tblStyleRowBandSize",
                 "w:tblStyleColBandSize", "w:tblW", "w:jc", "w:tblCellSpacing", "w:tblInd", "w:tblBorders",
                 "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"]

        def put(el):
            idx = order.index(tagname(el))
            pos = 0
            for i, ch in enumerate(list(tblPr)):
                if tagname(ch) in order and order.index(tagname(ch)) < idx:
                    pos = i + 1
            tblPr.insert(pos, el)

        def tagname(el):
            return "w:" + el.tag.split("}")[1]

        w = OxmlElement("w:tblW")
        w.set(qn("w:w"), str(int(width * 20)))
        w.set(qn("w:type"), "dxa")
        put(w)
        ind = OxmlElement("w:tblInd")
        ind.set(qn("w:w"), str(int(indent * 20)))
        ind.set(qn("w:type"), "dxa")
        put(ind)
        mar = OxmlElement("w:tblCellMar")
        for side in ("left", "right"):
            m = OxmlElement(f"w:{side}")
            m.set(qn("w:w"), "40")
            m.set(qn("w:type"), "dxa")
            mar.append(m)
        put(mar)

    def no_borders(tb):
        tblPr = tb._tbl.tblPr
        bd = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            e = OxmlElement(f"w:{side}")
            e.set(qn("w:val"), "nil")
            bd.append(e)
        # перед tblLayout/tblCellMar/tblLook
        anchor = next((ch for ch in tblPr if ch.tag in (qn("w:shd"), qn("w:tblLayout"), qn("w:tblCellMar"), qn("w:tblLook"))), None)
        if anchor is not None:
            anchor.addprevious(bd)
        else:
            tblPr.append(bd)

    def set_widths(tb, widths):
        grid = tb._tbl.tblGrid
        for gc, w in zip(grid.findall(qn("w:gridCol")), widths):
            gc.set(qn("w:w"), str(int(w * 20)))
        for row in tb.rows:
            for ci, cell in enumerate(row.cells):
                if ci < len(widths):
                    cell.width = Pt(widths[ci])

    def float_picture(par, png, bbox):
        run = par.add_run()
        run.add_picture(io.BytesIO(png), width=Pt(bbox[2] - bbox[0]), height=Pt(bbox[3] - bbox[1]))
        inline = run._element.find(".//" + qn("wp:inline"))
        anchor = OxmlElement("wp:anchor")
        for k, v in dict(distT="0", distB="0", distL="0", distR="0", simplePos="0", relativeHeight="251658240",
                         behindDoc="0", locked="0", layoutInCell="1", allowOverlap="1").items():
            anchor.set(k, v)
        sp = OxmlElement("wp:simplePos")
        sp.set("x", "0")
        sp.set("y", "0")
        anchor.append(sp)
        for tag, val in (("wp:positionH", bbox[0]), ("wp:positionV", bbox[1])):
            e = OxmlElement(tag)
            e.set("relativeFrom", "page")
            o = OxmlElement("wp:posOffset")
            o.text = str(int(Pt(val)))
            e.append(o)
            anchor.append(e)
        for child in list(inline):
            if child.tag == qn("wp:docPr"):
                anchor.append(OxmlElement("wp:wrapNone"))
            anchor.append(child)
        inline.getparent().replace(inline, anchor)

    def spacer(gap):
        sp = doc.add_paragraph()
        sp.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        sp.paragraph_format.line_spacing = Pt(max(1, min(gap, 300)))
        f = sp.add_run("").font
        f.size = Pt(1)
        return sp

    first = True
    for L in layouts:
        sec = doc.sections[0] if first else doc.add_section(WD_SECTION.NEW_PAGE)
        sec.orientation = WD_ORIENT.LANDSCAPE if L["w"] > L["h"] else WD_ORIENT.PORTRAIT
        sec.page_width, sec.page_height = Pt(L["w"]), Pt(L["h"])
        lm = max(14.0, min(L["left"], 90.0))
        rm = max(14.0, min(L["w"] - L["right"], 90.0))
        tops = [e["bbox"][1] for e in L["elems"]]
        tm = max(10.0, min(min(tops) if tops else 56.0, 72.0))
        sec.left_margin, sec.right_margin = Pt(lm), Pt(rm)
        sec.top_margin, sec.bottom_margin = Pt(tm), Pt(10)
        sec.header_distance = sec.footer_distance = Pt(0)
        colw = L["w"] - lm - rm
        cursor = tm
        page_first_par = None
        prev = None
        for e in L["elems"]:
            gap = max(0.0, e["bbox"][1] - cursor)
            if e["kind"] == "para" and prev is not None and prev["kind"] == "para" and len(prev["lines"]) == 1 \
                    and len(e["lines"]) == 1 and _y_overlap(prev["bbox"], e["bbox"]) > 0.5 * (e["bbox"][3] - e["bbox"][1]) \
                    and e["bbox"][0] > prev["bbox"][2]:
                # «г. Бишкек ……… «16» декабря»: одна строка, вторая часть — по табуляции
                tab_par(prev_par, e, lm)
                cursor = max(cursor, e["bbox"][3])
                continue
            prev = e
            if e["kind"] == "para":
                par = add_para(doc, e, lm, gap)
                prev_par = par
                page_first_par = page_first_par or par
            elif e["kind"] == "cols":
                if gap > 1:
                    page_first_par = page_first_par or spacer(gap)
                cols = e["cols"]
                bounds = [cols[0]["bbox"][0]]
                for a, b in zip(cols, cols[1:]):
                    bounds.append((a["bbox"][2] + b["bbox"][0]) / 2)
                bounds.append(max(cols[-1]["bbox"][2] + 2, bounds[-1] + 10))
                bounds[-1] = max(bounds[-1], lm + colw)
                widths = [b - a for a, b in zip(bounds, bounds[1:])]
                over = (bounds[-1] - lm) - colw
                if over > 0:
                    widths[-1] = max(10, widths[-1] - over)
                tb = doc.add_table(rows=1, cols=len(cols))
                tb.autofit = False
                table_props(tb, max(0.0, bounds[0] - lm), sum(widths))
                no_borders(tb)
                set_widths(tb, widths)
                for ci, c in enumerate(cols):
                    cell = tb.cell(0, ci)
                    cur = e["bbox"][1]
                    for pi, pe in enumerate(c["paras"]):
                        add_para(cell, pe, bounds[ci] + 2, pe["bbox"][1] - cur, new=pi > 0)
                        cur = pe["bbox"][3]
                page_first_par = page_first_par or tb.cell(0, 0).paragraphs[0]
            else:
                t = e["table"]
                xs, ys = t["xs"], t["ys"]
                nr, nc = len(ys) - 1, len(xs) - 1
                if gap > 1:
                    page_first_par = page_first_par or spacer(gap)
                tb = doc.add_table(rows=nr, cols=nc)
                tb.style = doc.styles["Table Grid"]
                tb.autofit = False
                table_props(tb, max(0.0, xs[0] - lm), xs[-1] - xs[0])
                set_widths(tb, [xs[i + 1] - xs[i] for i in range(nc)])
                for r in range(nr):
                    row = tb.rows[r]
                    row.height = Pt(max(4, ys[r + 1] - ys[r]))
                    row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
                for c in t["cells"]:
                    cell = tb.cell(c["r0"], c["c0"])
                    if c["r1"] > c["r0"] or c["c1"] > c["c0"]:
                        cell = cell.merge(tb.cell(c["r1"], c["c1"]))
                    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    al = AL[_cell_align(c)]
                    par = cell.paragraphs[0]
                    for i, ln in enumerate(c["lines"]):
                        if i:
                            par = cell.add_paragraph()
                        par.paragraph_format.alignment = al
                        runs(par, ln["spans"])
                    if not c["lines"]:
                        par.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
                        par.paragraph_format.line_spacing = Pt(max(1, min(8, ys[c["r1"] + 1] - ys[c["r0"]] - 2)))
                page_first_par = page_first_par or tb.cell(0, 0).paragraphs[0]
            cursor = max(cursor, e["bbox"][3])
        if page_first_par is None:
            page_first_par = doc.add_paragraph()
        for im in L["images"]:
            float_picture(page_first_par, im["png"], im["bbox"])
        first = False
    # Word требует абзац после таблицы в конце документа
    if body[-2].tag == qn("w:tbl") if len(body) > 1 else False:
        p = doc.add_paragraph()
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        p.paragraph_format.line_spacing = Pt(1)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- Excel

_NUM = re.compile(r"^[-+]?\d{1,3}([   ]\d{3})+([.,]\d+)?$|^[-+]?\d+([.,]\d+)?$")


def _num(text):
    t = (text or "").strip()
    if not _NUM.match(t):
        return None
    digits = re.sub(r"\D", "", t)
    if len(digits) > 15 or (len(digits) > 1 and t.lstrip("+-")[0] == "0" and not re.match(r"^0[.,]", t.lstrip("+-"))):
        return None  # ИНН, счета, коды — оставить текстом
    t = re.sub(r"[   ]", "", t).replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return int(v) if v.is_integer() and "." not in t else v


def to_xlsx(layouts) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def font_of(spans):
        s = spans[0]
        return Font(name=s["family"], size=max(6, round(s["size"])), bold=s["bold"], italic=s["italic"],
                    color="%02X%02X%02X" % s["color"])

    def put(ws, row, col, text, spans, align=None):
        v = _num(text)
        c = ws.cell(row=row, column=col, value=v if v is not None else (text or None))
        if spans:
            c.font = font_of(spans)
        if align:
            c.alignment = Alignment(horizontal=align)
        return c

    for pi, L in enumerate(layouts):
        ws = wb.create_sheet(f"Стр. {pi + 1}")
        tables = [e["table"] for e in L["elems"] if e["kind"] == "table"]
        main = max(tables, key=lambda t: len(t["xs"]), default=None)
        starts = [L["left"]]
        for e in L["elems"]:
            if e["kind"] == "cols":
                starts += [c["bbox"][0] for c in e["cols"]]
        bounds = list(main["xs"][:-1]) if main else _cluster(starts, 12)
        bounds = sorted(set(round(b, 1) for b in bounds)) or [L["left"]]

        def col_of(x):
            c = 1
            for i, b in enumerate(bounds):
                if x >= b - 6:
                    c = i + 1
            return c

        ext = bounds + [main["xs"][-1] if main else L["right"]]
        widths = {i + 1: max(30, ext[i + 1] - ext[i]) for i in range(len(bounds))}
        row = 1
        prev_bottom = None
        for e in L["elems"]:
            if prev_bottom is not None and e["bbox"][1] - prev_bottom > 14:
                row += 1
            if e["kind"] == "para":
                put(ws, row, col_of(e["bbox"][0]), " ".join(_line_text(l) for l in e["lines"]), e["lines"][0]["spans"])
                row += 1
            elif e["kind"] == "cols":
                # строки колонок выравниваются по вертикали
                ys = _cluster([l["bbox"][1] for c in e["cols"] for l in c["lines"]], 4)
                used = {}
                for c in e["cols"]:
                    col = col_of(c["bbox"][0])
                    while col in used.values() and used.get(id(c)) != col:
                        col += 1
                    used[id(c)] = col
                    for ln in c["lines"]:
                        r = min(range(len(ys)), key=lambda i: abs(ys[i] - ln["bbox"][1]))
                        cell = ws.cell(row=row + r, column=col)
                        txt = _line_text(ln)
                        if cell.value not in (None, ""):
                            txt = f"{cell.value} {txt}"
                        put(ws, row + r, col, txt, ln["spans"])
                row += len(ys)
            else:
                t = e["table"]
                xs, ys = t["xs"], t["ys"]
                off = 0 if t is main else col_of(xs[0]) - 1
                nr, nc = len(ys) - 1, len(xs) - 1
                if t is not main:
                    for i in range(nc):
                        widths[off + i + 1] = max(widths.get(off + i + 1, 0), xs[i + 1] - xs[i])
                for r in range(nr):
                    ws.row_dimensions[row + r].height = max(15, ys[r + 1] - ys[r])
                    for ci in range(nc):
                        ws.cell(row=row + r, column=off + ci + 1).border = border
                for cdef in t["cells"]:
                    r0, c0 = row + cdef["r0"], off + cdef["c0"] + 1
                    r1, c1 = row + cdef["r1"], off + cdef["c1"] + 1
                    txt = "\n".join(_line_text(l) for l in cdef["lines"])
                    cell = put(ws, r0, c0, txt if "\n" in txt else txt, cdef["lines"][0]["spans"] if cdef["lines"] else None)
                    if "\n" in txt:
                        cell.value = txt
                    al = _cell_align(cdef)
                    cell.alignment = Alignment(horizontal=al, vertical="center", wrap_text=True)
                    if r1 > r0 or c1 > c0:
                        ws.merge_cells(start_row=r0, start_column=c0, end_row=r1, end_column=c1)
                row += nr
            prev_bottom = e["bbox"][3]
        for c, w in widths.items():
            ws.column_dimensions[get_column_letter(c)].width = max(4, round((w * 96 / 72 - 5) / 7, 1))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- PowerPoint

def to_pptx(layouts) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    from lxml import etree

    AL = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.LEFT}
    prs = Presentation()
    W0, H0 = layouts[0]["w"], layouts[0]["h"]
    prs.slide_width, prs.slide_height = Pt(W0), Pt(H0)
    blank = prs.slide_layouts[6]

    def fill_runs(par, spans, k):
        for s in spans:
            r = par.add_run()
            r.text = s["text"]
            f = r.font
            f.name = s["family"]
            f.size = Pt(max(1, round(s["size"] * k * 2) / 2))
            f.bold = s["bold"]
            f.italic = s["italic"]
            f.color.rgb = RGBColor(*s["color"])

    def frame(tf):
        tf.word_wrap = False
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.auto_size = None

    def cell_borders(cell):
        tcPr = cell._tc.get_or_add_tcPr()
        for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
            ln = etree.SubElement(tcPr, qn(tag), w="9525")
            sf = etree.SubElement(ln, qn("a:solidFill"))
            etree.SubElement(sf, qn("a:srgbClr"), val="000000")
        # заливку (noFill) схема требует после линий
        for nf in tcPr.findall(qn("a:noFill")):
            tcPr.remove(nf)
            tcPr.append(nf)

    for L in layouts:
        k = min(W0 / L["w"], H0 / L["h"])
        ox, oy = (W0 - L["w"] * k) / 2, (H0 - L["h"] * k) / 2
        P = lambda v: Pt(v)  # noqa: E731
        X = lambda x: Pt(ox + x * k)  # noqa: E731
        Y = lambda y: Pt(oy + y * k)  # noqa: E731
        slide = prs.slides.add_slide(blank)
        for im in L["images"]:
            b = im["bbox"]
            slide.shapes.add_picture(io.BytesIO(im["png"]), X(b[0]), Y(b[1]), P((b[2] - b[0]) * k), P((b[3] - b[1]) * k))

        def textbox(lines, align):
            x0 = min(l["bbox"][0] for l in lines)
            y0 = min(l["bbox"][1] for l in lines)
            x1 = max(l["bbox"][2] for l in lines)
            y1 = max(l["bbox"][3] for l in lines)
            tb = slide.shapes.add_textbox(X(x0), Y(y0), P((x1 - x0) * k + 4), P((y1 - y0) * k))
            tf = tb.text_frame
            frame(tf)
            for i, ln in enumerate(lines):
                par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                par.alignment = AL[align]
                fill_runs(par, ln["spans"], k)

        for e in L["elems"]:
            if e["kind"] == "para":
                if len(e["lines"]) > 1 and e["align"] == "left":
                    for ln in e["lines"]:  # каждую строку на своё место
                        textbox([ln], "left")
                else:
                    textbox(e["lines"], e["align"])
            elif e["kind"] == "cols":
                for c in e["cols"]:
                    for pe in c["paras"]:
                        textbox(pe["lines"], pe["align"])
            else:
                t = e["table"]
                xs, ys = t["xs"], t["ys"]
                nr, nc = len(ys) - 1, len(xs) - 1
                gf = slide.shapes.add_table(nr, nc, X(xs[0]), Y(ys[0]), P((xs[-1] - xs[0]) * k), P((ys[-1] - ys[0]) * k))
                tbl = gf.table
                tbl.first_row = tbl.horz_banding = False
                for ci in range(nc):
                    tbl.columns[ci].width = P((xs[ci + 1] - xs[ci]) * k)
                for r in range(nr):
                    tbl.rows[r].height = P((ys[r + 1] - ys[r]) * k)
                for r in range(nr):
                    for ci in range(nc):
                        c = tbl.cell(r, ci)
                        c.fill.background()
                        c.margin_left = c.margin_right = Pt(2)
                        c.margin_top = c.margin_bottom = Pt(0)
                        c.vertical_anchor = MSO_ANCHOR.MIDDLE
                        cell_borders(c)
                for cdef in t["cells"]:
                    c = tbl.cell(cdef["r0"], cdef["c0"])
                    if cdef["r1"] > cdef["r0"] or cdef["c1"] > cdef["c0"]:
                        c.merge(tbl.cell(cdef["r1"], cdef["c1"]))
                    al = AL.get(_cell_align(cdef), PP_ALIGN.LEFT)
                    for i, ln in enumerate(cdef["lines"]):
                        par = c.text_frame.paragraphs[0] if i == 0 else c.text_frame.add_paragraph()
                        par.alignment = al
                        fill_runs(par, ln["spans"], k)
                    if not cdef["lines"]:
                        c.text_frame.paragraphs[0].font.size = Pt(max(1, min(10, (ys[cdef["r0"] + 1] - ys[cdef["r0"]]) * k * 0.5)))
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _fix_spans(t):
    """Объединённые ячейки не должны пересекаться: Word и PowerPoint такую таблицу не построят.
    Ячейка, налезающая на уже занятые, сжимается до своей левой верхней клетки,
    а если и та занята — её текст дописывается в ячейку, которая её накрыла."""
    occ, keep = {}, []
    for c in sorted(t["cells"], key=lambda c: (c["r0"], c["c0"])):
        span = [(r, k) for r in range(c["r0"], c["r1"] + 1) for k in range(c["c0"], c["c1"] + 1)]
        if any(x in occ for x in span):
            if (c["r0"], c["c0"]) in occ:
                occ[(c["r0"], c["c0"])]["lines"].extend(c["lines"])
                continue
            c = dict(c, r1=c["r0"], c1=c["c0"])
            span = [(c["r0"], c["c0"])]
        for x in span:
            occ[x] = c
        keep.append(c)
    t["cells"] = keep


def build(doc, fmt, ocr=None, ocr_cell=None):
    """doc — документ pdfcore; ocr — {номер страницы: распознанный текст} для сканов."""
    ocr = ocr or {}
    layouts = [page_layout(p, ocr.get(i), ocr_cell) for i, p in enumerate(doc)]
    for L in layouts:
        for e in L["elems"]:
            if "table" in e:
                _fix_spans(e["table"])
    if not layouts:
        raise ValueError("В документе нет страниц")
    return {"docx": to_docx, "xlsx": to_xlsx, "pptx": to_pptx}[fmt](layouts)
