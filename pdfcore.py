"""Ядро работы с PDF на свободных библиотеках (без PyMuPDF).

  * pikepdf (MPL-2.0, на основе qpdf — Apache-2.0) — структура файла: страницы, содержимое,
    шрифты, комментарии, формы, пароль, сохранение;
  * PDFium через pypdfium2 (Apache-2.0 / BSD-3) — отрисовка страниц, извлечение текста, ссылки,
    оглавление;
  * fontTools (MIT) — метрики и урезание шрифтов; Pillow (MIT-CMU) — картинки.

Программный интерфейс повторяет ту часть PyMuPDF, которой пользуется редактор (server.py),
поэтому логика редактора не меняется. Координаты — как в PyMuPDF: точка (0, 0) в левом верхнем
углу видимой области страницы (CropBox), ось y вниз, без учёта поворота страницы.
"""
from __future__ import annotations

import ctypes
import datetime
import io
import math
import re
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as R
from pikepdf import Array, Dictionary, Name, String
from PIL import Image

# ---------------------------------------------------------------- константы (как в PyMuPDF)
TEXT_PRESERVE_IMAGES = 4
TEXTFLAGS_DICT = 0
PDF_REDACT_IMAGE_NONE = 0
PDF_REDACT_IMAGE_REMOVE = 1
PDF_REDACT_IMAGE_PIXELS = 2
PDF_REDACT_LINE_ART_NONE = 0
PDF_REDACT_LINE_ART_REMOVE_IF_COVERED = 1
PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED = 2
PDF_ENCRYPT_KEEP = 0
PDF_ENCRYPT_NONE = 1
PDF_ENCRYPT_AES_256 = 6
PDF_ANNOT_LE_NONE = 0
PDF_ANNOT_LE_CLOSED_ARROW = 5
LE_NAMES = {0: "None", 1: "Square", 2: "Circle", 3: "Diamond", 4: "OpenArrow", 5: "ClosedArrow"}
csGRAY = "gray"
csRGB = "rgb"


# ---------------------------------------------------------------- геометрия
class Matrix:
    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, *v):
        if len(v) == 1 and isinstance(v[0], (int, float)):  # поворот на угол (градусы)
            t = math.radians(v[0])
            c, s = round(math.cos(t), 12), round(math.sin(t), 12)
            v = (c, s, -s, c, 0, 0)
        elif len(v) == 1:
            v = tuple(v[0])
        elif len(v) == 2:  # масштаб
            v = (v[0], 0, 0, v[1], 0, 0)
        elif not v:
            v = (1, 0, 0, 1, 0, 0)
        self.a, self.b, self.c, self.d, self.e, self.f = (float(x) for x in v)

    def __iter__(self):
        return iter((self.a, self.b, self.c, self.d, self.e, self.f))

    def __mul__(self, m):  # self, затем m
        m = m if isinstance(m, Matrix) else Matrix(m)
        return Matrix(self.a * m.a + self.b * m.c, self.a * m.b + self.b * m.d,
                      self.c * m.a + self.d * m.c, self.c * m.b + self.d * m.d,
                      self.e * m.a + self.f * m.c + m.e, self.e * m.b + self.f * m.d + m.f)

    def inverted(self):
        det = self.a * self.d - self.b * self.c
        if abs(det) < 1e-12:
            return Matrix()
        a, b, c, d = self.d / det, -self.b / det, -self.c / det, self.a / det
        return Matrix(a, b, c, d, -(self.e * a + self.f * c), -(self.e * b + self.f * d))

    def __repr__(self):
        return f"Matrix{tuple(round(x, 4) for x in self)}"


class Point:
    __slots__ = ("x", "y")

    def __init__(self, *v):
        if len(v) == 1:
            v = tuple(v[0])
        self.x, self.y = float(v[0]), float(v[1])

    def __iter__(self):
        return iter((self.x, self.y))

    def __getitem__(self, i):
        return (self.x, self.y)[i]

    def __len__(self):
        return 2

    def __add__(self, o):
        o = tuple(o)
        return Point(self.x + o[0], self.y + o[1])

    def __sub__(self, o):
        o = tuple(o)
        return Point(self.x - o[0], self.y - o[1])

    def __mul__(self, m):
        m = m if isinstance(m, Matrix) else Matrix(m)
        return Point(self.x * m.a + self.y * m.c + m.e, self.x * m.b + self.y * m.d + m.f)

    def __repr__(self):
        return f"Point({self.x:.2f}, {self.y:.2f})"


class Rect:
    __slots__ = ("x0", "y0", "x1", "y1")

    def __init__(self, *v):
        if len(v) == 1:
            v = tuple(v[0])
        if len(v) == 2:  # две точки
            v = (*v[0], *v[1])
        if not v:
            v = (0, 0, 0, 0)
        self.x0, self.y0, self.x1, self.y1 = (float(x) for x in v)

    width = property(lambda s: max(s.x1 - s.x0, 0))
    height = property(lambda s: max(s.y1 - s.y0, 0))
    is_empty = property(lambda s: s.x1 <= s.x0 or s.y1 <= s.y0)
    tl = property(lambda s: Point(s.x0, s.y0))
    br = property(lambda s: Point(s.x1, s.y1))

    def __iter__(self):
        return iter((self.x0, self.y0, self.x1, self.y1))

    def __getitem__(self, i):
        return (self.x0, self.y0, self.x1, self.y1)[i]

    def __len__(self):
        return 4

    def __eq__(self, o):
        try:
            return all(abs(a - b) < 1e-6 for a, b in zip(self, Rect(o)))
        except Exception:
            return False

    def __ne__(self, o):
        return not self.__eq__(o)

    def __abs__(self):
        return self.width * self.height

    def __add__(self, o):
        o = tuple(o)
        return Rect(self.x0 + o[0], self.y0 + o[1], self.x1 + o[2], self.y1 + o[3])

    def __and__(self, o):
        o = Rect(o)
        r = Rect(max(self.x0, o.x0), max(self.y0, o.y0), min(self.x1, o.x1), min(self.y1, o.y1))
        return r if not r.is_empty else Rect(r.x0, r.y0, r.x0, r.y0)

    def __or__(self, o):
        o = Rect(o)
        if self.is_empty:
            return o
        if o.is_empty:
            return Rect(self)
        return Rect(min(self.x0, o.x0), min(self.y0, o.y0), max(self.x1, o.x1), max(self.y1, o.y1))

    def __mul__(self, m):
        m = m if isinstance(m, Matrix) else Matrix(m)
        pts = [Point(x, y) * m for x, y in ((self.x0, self.y0), (self.x1, self.y0), (self.x0, self.y1), (self.x1, self.y1))]
        return Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))

    def intersects(self, o):
        o = Rect(o)
        return not self.is_empty and not o.is_empty and self.x0 < o.x1 and o.x0 < self.x1 and self.y0 < o.y1 and o.y0 < self.y1

    def contains(self, p):
        p = tuple(p)
        if len(p) == 4:
            return self.x0 <= p[0] and self.y0 <= p[1] and p[2] <= self.x1 and p[3] <= self.y1
        return self.x0 <= p[0] <= self.x1 and self.y0 <= p[1] <= self.y1

    def normalize(self):
        self.x0, self.x1 = min(self.x0, self.x1), max(self.x0, self.x1)
        self.y0, self.y1 = min(self.y0, self.y1), max(self.y0, self.y1)
        return self

    def __repr__(self):
        return f"Rect({self.x0:.2f}, {self.y0:.2f}, {self.x1:.2f}, {self.y1:.2f})"


def _setd(obj, **kw):
    for k, v in kw.items():
        obj[Name("/" + k)] = v
    return obj


def _num(v, d=0.0):
    try:
        return float(v)
    except Exception:
        return d


# ---------------------------------------------------------------- шрифты
class Font:
    """Метрики TrueType-шрифта (ширина текста) — fontTools."""
    _cache = {}

    def __init__(self, fontname=None, fontfile=None):
        from fontTools.ttLib import TTFont
        if not fontfile:
            raise ValueError("Нужен файл шрифта")
        self.file = str(fontfile)
        if self.file not in Font._cache:
            tt = TTFont(self.file, lazy=True)
            upm = tt["head"].unitsPerEm
            cmap = tt.getBestCmap() or {}
            order = tt.getGlyphOrder()
            gid = {g: i for i, g in enumerate(order)}
            hmtx = tt["hmtx"].metrics
            os2 = tt["OS/2"] if "OS/2" in tt else None
            hhea = tt["hhea"]
            Font._cache[self.file] = {
                "upm": upm, "cmap": {u: gid.get(n, 0) for u, n in cmap.items()},
                "adv": [hmtx[n][0] for n in order],
                "asc": (os2.sTypoAscender if os2 else hhea.ascent) / upm,
                "desc": (os2.sTypoDescender if os2 else hhea.descent) / upm,
                "cap": (getattr(os2, "sCapHeight", 0) or 700) / upm if os2 else 0.7,
                "bbox": [v * 1000 / upm for v in (tt["head"].xMin, tt["head"].yMin, tt["head"].xMax, tt["head"].yMax)],
                "ps": re.sub(r"[^A-Za-z0-9-]", "", tt["name"].getDebugName(6) or Path(self.file).stem),
                "fixed": bool(tt["post"].isFixedPitch),
                "serif": "serif" in Path(self.file).stem.lower() or "times" in Path(self.file).stem.lower(),
            }
        self.m = Font._cache[self.file]
        self.ascender, self.descender = self.m["asc"], self.m["desc"]

    def gid(self, ch):
        return self.m["cmap"].get(ord(ch), 0)

    def glyph_advance_units(self, gid):
        adv = self.m["adv"]
        return adv[gid] if gid < len(adv) else adv[0]

    def text_length(self, text, fontsize=11):
        upm = self.m["upm"]
        return sum(self.glyph_advance_units(self.gid(ch)) for ch in text) / upm * fontsize


def _tounicode_cmap(pairs):
    out = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
           "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
           "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
           "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
    items = sorted(pairs.items())
    for k in range(0, len(items), 100):
        chunk = items[k:k + 100]
        out.append(f"{len(chunk)} beginbfchar")
        for g, u in chunk:
            hexu = "".join(f"{ord(c):04X}" if ord(c) < 0x10000 else
                           "{:04X}{:04X}".format(0xD800 + ((ord(c) - 0x10000) >> 10), 0xDC00 + ((ord(c) - 0x10000) & 0x3FF))
                           for c in u)
            out.append(f"<{g:04X}> <{hexu}>")
        out.append("endbfchar")
    out += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return "\n".join(out).encode()


# ---------------------------------------------------------------- картинки страницы
class Pixmap:
    def __init__(self, img: Image.Image):
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        self.img = img
        self.width, self.height = img.size
        self.n = 1 if img.mode == "L" else 3
        self.samples = img.tobytes()
        self.w, self.h = self.width, self.height

    def pixel(self, x, y):
        i = (y * self.width + x) * self.n
        return tuple(self.samples[i:i + self.n])

    def tobytes(self, output="png", jpg_quality=90):
        buf = io.BytesIO()
        if output in ("jpg", "jpeg"):
            self.img.save(buf, "JPEG", quality=jpg_quality)
        else:
            self.img.save(buf, "PNG", compress_level=1)
        return buf.getvalue()

    def save(self, path):
        self.img.save(path)


# ---------------------------------------------------------------- документ
def open(filename=None, stream=None, filetype=None):  # noqa: A001 — как pymupdf.open
    if stream is None and filename is None:
        return Document(None)
    data = stream if stream is not None else Path(filename).read_bytes()
    return Document(bytes(data))


class Document:
    def __init__(self, data):
        self._data = data
        self.needs_pass = False
        self.is_encrypted = False
        self._ver = 0
        self._pdfium = None
        self._pdfium_ver = -1
        self._fonts = {}
        self._pages = {}
        if data is None:
            self.pdf = pikepdf.new()
        else:
            try:
                self.pdf = pikepdf.open(io.BytesIO(data))
                self.is_encrypted = self.pdf.is_encrypted
            except pikepdf.PasswordError:
                self.pdf = None
                self.needs_pass = True
                self.is_encrypted = True

    # --- служебное
    def _changed(self):
        self._ver += 1
        self._pages = {}

    def _pdfium_doc(self):
        if self._pdfium is None or self._pdfium_ver != self._ver:
            buf = io.BytesIO()
            self.pdf.save(buf, compress_streams=False, object_stream_mode=pikepdf.ObjectStreamMode.disable)
            if self._pdfium is not None:
                try:
                    self._pdfium.close()
                except Exception:
                    pass
            self._pdfium = pdfium.PdfDocument(buf.getvalue())
            try:
                self._pdfium.init_forms()
            except Exception:
                pass
            self._pdfium_ver = self._ver
            self._pdfium_pages = {}
        return self._pdfium

    def _pdfium_page(self, i):
        d = self._pdfium_doc()
        if i not in self._pdfium_pages:
            self._pdfium_pages[i] = d[i]
        return self._pdfium_pages[i]

    # --- как в PyMuPDF
    def authenticate(self, pw):
        try:
            self.pdf = pikepdf.open(io.BytesIO(self._data), password=pw)
        except pikepdf.PasswordError:
            return False
        self.needs_pass = False
        self._changed()
        return True

    def close(self):
        if self._pdfium is not None:
            try:
                self._pdfium.close()
            except Exception:
                pass
            self._pdfium = None
        if self.pdf is not None:
            try:
                self.pdf.close()
            except Exception:
                pass

    def __len__(self):
        return len(self.pdf.pages)

    page_count = property(__len__)

    def __getitem__(self, i):
        n = len(self)
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("страницы нет")
        if i not in self._pages:
            self._pages[i] = Page(self, i)
        return self._pages[i]

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def load_page(self, i):
        return self[i]

    def tobytes(self, garbage=0, deflate=False, encryption=None, user_pw=None, owner_pw=None, permissions=-1, **kw):
        buf = io.BytesIO()
        enc = False
        if encryption == PDF_ENCRYPT_AES_256 and (user_pw or owner_pw):
            enc = pikepdf.Encryption(owner=owner_pw or user_pw, user=user_pw or "", R=6, aes=True)
        self.pdf.save(buf, encryption=enc, compress_streams=True,
                      object_stream_mode=pikepdf.ObjectStreamMode.generate if garbage else pikepdf.ObjectStreamMode.preserve,
                      recompress_flate=bool(deflate and garbage >= 3))
        return buf.getvalue()

    def save(self, path, **kw):
        Path(path).write_bytes(self.tobytes(**kw))

    # --- страницы
    def new_page(self, pno=-1, width=595, height=842):
        page = Dictionary(Type=Name.Page, MediaBox=Array([0, 0, width, height]),
                          Resources=Dictionary(), Contents=self.pdf.make_stream(b""))
        pg = pikepdf.Page(self.pdf.make_indirect(page))
        if pno < 0 or pno >= len(self):
            self.pdf.pages.append(pg)
            idx = len(self) - 1
        else:
            self.pdf.pages.insert(pno, pg)
            idx = pno
        self._changed()
        return self[idx]

    def delete_page(self, pno):
        self.delete_pages([pno])

    def delete_pages(self, pages):
        for p in sorted(set(pages), reverse=True):
            del self.pdf.pages[p]
        self._changed()

    def select(self, order):
        order = [int(i) for i in order]
        pages = [self.pdf.pages[i] for i in order]
        seen, plan = set(), []
        for p in pages:
            key = p.obj.objgen
            plan.append((p, key in seen))
            seen.add(key)
        for i in range(len(self.pdf.pages) - 1, -1, -1):
            del self.pdf.pages[i]
        for p, dup in plan:
            if dup:  # повтор страницы — копия словаря
                d = Dictionary({k: v for k, v in p.obj.items() if k != "/Parent"})
                self.pdf.pages.append(pikepdf.Page(self.pdf.make_indirect(d)))
            else:
                self.pdf.pages.append(p)
        self._changed()

    def move_page(self, pno, to=-1):
        n = len(self)
        order = list(range(n))
        order.remove(pno)
        if to < 0 or to >= n:
            order.append(pno)
        else:
            order.insert(order.index(to) if to != pno else pno, pno)
        self.select(order)

    def insert_pdf(self, other, from_page=0, to_page=-1, start_at=-1):
        to_page = len(other) - 1 if to_page < 0 else to_page
        pos = len(self) if start_at < 0 else start_at
        for k, i in enumerate(range(from_page, to_page + 1)):
            self.pdf.pages.insert(pos + k, other.pdf.pages[i])
        self._changed()

    # --- метаданные и оглавление
    @property
    def metadata(self):
        di = self.pdf.docinfo if "/Info" in self.pdf.trailer else {}
        g = lambda k: str(di.get(k, "")) if di else ""  # noqa: E731
        return {"title": g("/Title"), "author": g("/Author"), "subject": g("/Subject"), "keywords": g("/Keywords"),
                "creator": g("/Creator"), "producer": g("/Producer"), "creationDate": g("/CreationDate"),
                "modDate": g("/ModDate"), "format": f"PDF {self.pdf.pdf_version}", "encryption": None}

    def set_metadata(self, m):
        keys = {"title": "/Title", "author": "/Author", "subject": "/Subject", "keywords": "/Keywords",
                "creator": "/Creator", "producer": "/Producer", "creationDate": "/CreationDate", "modDate": "/ModDate"}
        di = self.pdf.docinfo
        for k, v in m.items():
            if k in keys:
                if v:
                    di[keys[k]] = String(str(v))
                elif keys[k] in di:
                    del di[keys[k]]
        self._changed()

    def get_toc(self, simple=True):
        out = []
        try:
            for b in self._pdfium_doc().get_toc():
                pi = b.get_dest().get_index() if b.get_dest() else None
                out.append([b.level + 1, b.get_title(), (pi + 1) if pi is not None else -1])
        except Exception:
            pass
        return out

    def set_toc(self, toc):
        with self.pdf.open_outline() as ol:
            ol.root.clear()
            stack = [(0, ol.root)]
            for lvl, title, page in toc:
                item = pikepdf.OutlineItem(str(title), max(0, min(int(page) - 1, len(self) - 1)))
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                parent = stack[-1][1] if stack else ol.root
                (parent if isinstance(parent, list) else parent.children).append(item)
                stack.append((lvl, item))
        self._changed()

    def xref_get_key(self, xref, key):
        try:
            obj = self.pdf.get_object(xref, 0)
            v = obj.get("/" + key)
        except Exception:
            v = None
        if v is None:
            return ("null", "null")
        if isinstance(v, String):
            return ("string", "(" + str(v) + ")")
        return ("other", str(v))

    # --- шрифты редактора (Type0 / Identity-H, полные; урезаются при сохранении)
    def _embed_font(self, fontfile):
        f = Font(fontfile=fontfile)
        key = f.m["ps"]
        obj = self._fonts.get(key)
        if obj is not None:
            return obj, f
        base = "PEd-" + key
        for pg in self.pdf.pages:  # уже вставляли раньше (после отмены/открытия документа)
            fonts = pg.obj.get("/Resources", {}).get("/Font", {})
            for _, fo in fonts.items():
                if fo.get("/BaseFont") == Name("/" + base) and "/PEdUsed" in fo:
                    self._fonts[key] = fo
                    return fo, f
        m = f.m
        data = Path(fontfile).read_bytes()
        ff = self.pdf.make_stream(data)
        ff["/Length1"] = len(data)
        flags = 32 | (2 if m["serif"] else 0) | (1 if m["fixed"] else 0)
        desc = self.pdf.make_indirect(Dictionary(
            Type=Name.FontDescriptor, FontName=Name("/" + base), Flags=flags,
            FontBBox=Array([int(v) for v in m["bbox"]]), ItalicAngle=0,
            Ascent=int(m["asc"] * 1000), Descent=int(m["desc"] * 1000), CapHeight=int(m["cap"] * 1000),
            StemV=80, FontFile2=ff))
        cid = self.pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.CIDFontType2, BaseFont=Name("/" + base),
            CIDSystemInfo=Dictionary(Registry=String("Adobe"), Ordering=String("Identity"), Supplement=0),
            FontDescriptor=desc, DW=1000, W=Array([]), CIDToGIDMap=Name.Identity))
        font = self.pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.Type0, BaseFont=Name("/" + base), Encoding=Name("/Identity-H"),
            DescendantFonts=Array([cid]), ToUnicode=self.pdf.make_stream(_tounicode_cmap({})),
            PEdUsed=Array([]), PEdFile=String(Path(fontfile).name)))
        self._fonts[key] = font
        return font, f

    def _font_use(self, font, f, text):
        """Отметить использованные глифы: ширины (W) и ToUnicode обновляются."""
        used = {int(g): None for g in font.PEdUsed}
        uni = {}
        try:
            for g, u in re.findall(rb"<([0-9A-F]{4})> <([0-9A-F]+)>", font.ToUnicode.read_bytes()):
                uni[int(g, 16)] = bytes.fromhex(u.decode()).decode("utf-16-be")
        except Exception:
            pass
        new = False
        for ch in text:
            g = f.gid(ch)
            if g not in used:
                used[g] = None
                new = True
            if g not in uni and g:
                uni[g] = ch
                new = True
        if not new:
            return
        gids = sorted(used)
        upm = f.m["upm"]
        w = Array()
        for g in gids:
            w.append(g)
            w.append(Array([round(f.glyph_advance_units(g) * 1000 / upm)]))
        font.DescendantFonts[0].W = w
        font.PEdUsed = Array(gids)
        font.ToUnicode = self.pdf.make_stream(_tounicode_cmap(uni))

    def subset_fonts(self):
        """Оставить в шрифтах редактора только использованные глифы (файл намного меньше)."""
        from fontTools import subset
        from fontTools.ttLib import TTFont
        seen = set()
        for pg in self.pdf.pages:
            for fo in _all_fonts(pg.obj):
                if "/PEdUsed" not in fo or fo.objgen in seen:
                    continue
                seen.add(fo.objgen)
                gids = [int(g) for g in fo.PEdUsed] or [0]
                desc = fo.DescendantFonts[0].FontDescriptor
                try:
                    tt = TTFont(io.BytesIO(desc.FontFile2.read_bytes()))
                    opts = subset.Options()
                    opts.retain_gids = True
                    opts.notdef_outline = True
                    opts.name_IDs = ["*"]
                    opts.drop_tables += ["GSUB", "GPOS", "GDEF", "kern", "DSIG"]
                    sub = subset.Subsetter(opts)
                    sub.populate(gids=gids)
                    sub.subset(tt)
                    out = io.BytesIO()
                    tt.save(out)
                    data = out.getvalue()
                    st = self.pdf.make_stream(data)
                    st["/Length1"] = len(data)
                    desc.FontFile2 = st
                    tag = "".join(chr(65 + (hash((fo.objgen, i)) % 26)) for i in range(6))
                    name = Name("/" + tag + "+" + str(fo.BaseFont)[1:].split("+")[-1])
                    for o in (fo, fo.DescendantFonts[0]):
                        o.BaseFont = name
                    desc.FontName = name
                    del fo["/PEdUsed"]
                except Exception:
                    pass
        self._changed()

    # --- сжатие картинок
    def rewrite_images(self, dpi_threshold=170, dpi_target=150, quality=70, **kw):
        best = {}  # objgen -> (наибольшее разрешение размещения, объект)
        for page in self:
            for info in page._image_placements():
                obj = info["obj"]
                w_pt = max(info["w_pt"], 1e-3)
                dpi = info["px"][0] / (w_pt / 72)
                k = obj.objgen
                if k not in best or dpi < best[k][0]:
                    best[k] = (dpi, obj)
        for dpi, obj in best.values():
            if dpi <= dpi_threshold:
                continue
            try:
                if obj.get("/ImageMask") or obj.get("/BitsPerComponent", 8) != 8:
                    continue
                img = pikepdf.PdfImage(obj).as_pil_image()
                if img.mode not in ("RGB", "L"):
                    if img.mode in ("CMYK", "P", "LA", "RGBA"):
                        img = img.convert("RGB")
                    else:
                        continue
                k = dpi_target / dpi
                nw, nh = max(1, int(img.width * k)), max(1, int(img.height * k))
                img = img.resize((nw, nh), Image.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=quality, optimize=True)
                data = buf.getvalue()
                if len(data) >= len(obj.read_raw_bytes()):
                    continue
                obj.write(data, filter=Name.DCTDecode)
                obj.Width, obj.Height, obj.BitsPerComponent = nw, nh, 8
                obj.ColorSpace = Name.DeviceRGB if img.mode == "RGB" else Name.DeviceGray
                for key in ("/DecodeParms", "/Decode", "/SMask"):
                    if key in obj and key != "/SMask":
                        del obj[key]
                if "/SMask" in obj:  # маску уменьшаем так же
                    sm = obj.SMask
                    mi = pikepdf.PdfImage(sm).as_pil_image().convert("L").resize((nw, nh), Image.LANCZOS)
                    sm.write(__import__("zlib").compress(mi.tobytes()), filter=Name.FlateDecode)
                    sm.Width, sm.Height, sm.BitsPerComponent, sm.ColorSpace = nw, nh, 8, Name.DeviceGray
                    if "/DecodeParms" in sm:
                        del sm["/DecodeParms"]
            except Exception:
                continue
        self._changed()


def _all_fonts(page_obj):
    res = page_obj.get("/Resources") or {}
    for _, fo in (res.get("/Font") or {}).items():
        yield fo


# ---------------------------------------------------------------- разбор содержимого страницы
def _mat(v):
    return Matrix(*[float(x) for x in v])


def _decode_codes(font, raw: bytes):
    """Байты строки -> коды символов (для Type0 — по 2 байта)."""
    if font is not None and font.get("/Subtype") == Name.Type0:
        return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw) - 1, 2)]
    return list(raw)


_STD_WIDTH = 0.5


def _font_widths(font):
    """Функция: код -> ширина глифа (в долях кегля)."""
    if font is None:
        return lambda c: _STD_WIDTH
    sub = font.get("/Subtype")
    if sub == Name.Type0:
        d = font.DescendantFonts[0]
        dw = _num(d.get("/DW", 1000), 1000) / 1000
        table = {}
        w = d.get("/W") or []
        i = 0
        while i < len(w):
            first = int(w[i])
            nxt = w[i + 1]
            if isinstance(nxt, Array):
                for k, v in enumerate(nxt):
                    table[first + k] = _num(v) / 1000
                i += 2
            else:
                last, v = int(nxt), _num(w[i + 2]) / 1000
                for c in range(first, last + 1):
                    table[c] = v
                i += 3
        return lambda c: table.get(c, dw)
    scale = 1 / 1000
    if sub == Name.Type3:
        fm = font.get("/FontMatrix")
        scale = _num(fm[0], 0.001) if fm else 0.001
    widths = font.get("/Widths")
    fc = int(font.get("/FirstChar", 0))
    missing = _num((font.get("/FontDescriptor") or {}).get("/MissingWidth", 0)) * scale
    if widths is None:
        return lambda c: _STD_WIDTH
    ws = [_num(v) * scale for v in widths]
    return lambda c: ws[c - fc] if 0 <= c - fc < len(ws) else (missing or _STD_WIDTH)


def _font_vmetrics(font):
    try:
        d = font.get("/FontDescriptor") or font.DescendantFonts[0].get("/FontDescriptor")
        a, dsc = _num(d.get("/Ascent", 800)) / 1000, _num(d.get("/Descent", -200)) / 1000
        if a <= 0:
            a = 0.8
        if dsc >= 0:
            dsc = -0.2
        return a, dsc
    except Exception:
        return 0.8, -0.2


class _Walker:
    """Мини-интерпретатор содержимого страницы: положение глифов, картинок и линий."""

    def __init__(self, page, resources=None):
        self.page = page
        self.res = resources if resources is not None else (page._inh("/Resources") or Dictionary())

    def run(self, ops, on_text=None, on_image=None, on_path=None, base=None):
        ctm = base or Matrix()
        stack = []
        ts = {"Tc": 0.0, "Tw": 0.0, "Th": 1.0, "TL": 0.0, "font": None, "size": 0.0, "rise": 0.0}
        tm = tlm = Matrix()
        path_bbox = None
        out = []
        fonts = self.res.get("/Font") or {}
        xobjs = self.res.get("/XObject") or {}
        cur_font = None
        widths = vm = None
        for idx, item in enumerate(ops):
            operands, op = item.operands, str(item.operator)
            keep = True
            if op == "q":
                stack.append((ctm, dict(ts), cur_font, widths, vm))
            elif op == "Q":
                if stack:
                    ctm, ts, cur_font, widths, vm = stack.pop()
            elif op == "cm":
                ctm = _mat(operands) * ctm
            elif op == "BT":
                tm = tlm = Matrix()
            elif op == "Tf":
                cur_font = fonts.get(operands[0]) if operands else None
                ts["size"] = _num(operands[1]) if len(operands) > 1 else ts["size"]
                widths = _font_widths(cur_font)
                vm = _font_vmetrics(cur_font) if cur_font is not None else (0.8, -0.2)
            elif op == "Tc":
                ts["Tc"] = _num(operands[0])
            elif op == "Tw":
                ts["Tw"] = _num(operands[0])
            elif op == "Tz":
                ts["Th"] = _num(operands[0]) / 100
            elif op == "TL":
                ts["TL"] = _num(operands[0])
            elif op == "Ts":
                ts["rise"] = _num(operands[0])
            elif op in ("Td", "TD"):
                tx, ty = _num(operands[0]), _num(operands[1])
                if op == "TD":
                    ts["TL"] = -ty
                tlm = Matrix(1, 0, 0, 1, tx, ty) * tlm
                tm = tlm
            elif op == "Tm":
                tlm = tm = _mat(operands)
            elif op == "T*":
                tlm = Matrix(1, 0, 0, 1, 0, -ts["TL"]) * tlm
                tm = tlm
            elif op in ("Tj", "TJ", "'", '"'):
                pre = []
                if op in ("'", '"'):
                    if op == '"':
                        ts["Tw"], ts["Tc"] = _num(operands[0]), _num(operands[1])
                        pre += [pikepdf.ContentStreamInstruction([operands[0]], pikepdf.Operator("Tw")),
                                pikepdf.ContentStreamInstruction([operands[1]], pikepdf.Operator("Tc"))]
                    tlm = Matrix(1, 0, 0, 1, 0, -ts["TL"]) * tlm
                    tm = tlm
                    pre.append(pikepdf.ContentStreamInstruction([], pikepdf.Operator("T*")))
                    arr = [operands[-1]]
                elif op == "Tj":
                    arr = [operands[0]]
                else:
                    arr = list(operands[0])
                if widths is None:
                    widths, vm = _font_widths(cur_font), _font_vmetrics(cur_font) if cur_font is not None else (0.8, -0.2)
                glyphs = []  # (позиция в arr, код, ширина в тексте, прямоугольник страницы)
                size, th = ts["size"], ts["Th"]
                one_byte = cur_font is None or cur_font.get("/Subtype") != Name.Type0
                for ai, el in enumerate(arr):
                    if isinstance(el, (String, bytes)):
                        raw = bytes(el)
                        for code in _decode_codes(cur_font, raw):
                            w0 = widths(code)
                            trm = Matrix(size * th, 0, 0, size, 0, ts["rise"]) * tm * ctm
                            box = Rect(0, vm[1], w0, vm[0]) * trm
                            tx = (w0 * size + ts["Tc"] + (ts["Tw"] if one_byte and code == 32 else 0)) * th
                            glyphs.append((ai, code, box, tx))
                            tm = Matrix(1, 0, 0, 1, tx, 0) * tm
                    else:
                        tx = -_num(el) / 1000 * size * th
                        tm = Matrix(1, 0, 0, 1, tx, 0) * tm
                if on_text:
                    new = on_text(arr, glyphs, cur_font, size, th)
                    if new is not None:
                        out += pre + new
                        keep = False
                elif pre:
                    out += pre
                    if op in ("'", '"'):
                        out.append(pikepdf.ContentStreamInstruction([Array(arr)], pikepdf.Operator("TJ")))
                        keep = False
            elif op in ("m", "l", "c", "v", "y", "re"):
                vals = [_num(v) for v in operands]
                pts = []
                if op == "re":
                    x, y, w, h = vals
                    pts = [(x, y), (x + w, y + h)]
                else:
                    pts = list(zip(vals[0::2], vals[1::2]))
                for x, y in pts:
                    p = self.page._pdf_to_page(Point(x, y) * ctm)
                    r = Rect(p.x, p.y, p.x, p.y)
                    path_bbox = r if path_bbox is None else Rect(min(path_bbox.x0, r.x0), min(path_bbox.y0, r.y0),
                                                                  max(path_bbox.x1, r.x1), max(path_bbox.y1, r.y1))
            elif op in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"):
                if on_path and path_bbox is not None and op != "n":
                    if on_path(path_bbox):
                        out.append(pikepdf.ContentStreamInstruction([], pikepdf.Operator("n")))
                        keep = False
                path_bbox = None
            elif op == "Do":
                name = operands[0]
                xo = xobjs.get(name)
                if xo is not None and xo.get("/Subtype") == Name.Image:
                    bbox = Rect(0, 0, 1, 1) * ctm
                    if on_image:
                        new = on_image(name, xo, ctm)
                        if new is not None:
                            out += new
                            keep = False
                elif xo is not None and xo.get("/Subtype") == Name.Form and on_image:
                    fm = _mat(xo.get("/Matrix", [1, 0, 0, 1, 0, 0]))
                    sub = _Walker(self.page, xo.get("/Resources") or self.res)
                    try:
                        sub.run(pikepdf.parse_content_stream(xo), on_image=lambda n, x, m: (on_image(n, x, m), None)[1],
                                base=fm * ctm)
                    except Exception:
                        pass
            if keep:
                out.append(item)
        return out


# ---------------------------------------------------------------- страница
class Page:
    def __init__(self, doc: Document, index: int):
        self.parent = doc
        self.number = index
        self.po = doc.pdf.pages[index]
        self._redacts = []

    # --- геометрия
    def _inh(self, key):
        o = self.po.obj
        for _ in range(32):
            if o is None:
                return None
            v = o.get(key)
            if v is not None:
                return v
            o = o.get("/Parent")
        return None

    def _box(self, key):
        b = self._inh(key)
        if b is None and key == "/CropBox":
            b = self._inh("/MediaBox")
        if b is None:
            b = [0, 0, 595, 842]
        return Rect(*[float(v) for v in b]).normalize()

    @property
    def _cb(self):
        cb = self._box("/CropBox")
        mb = self._box("/MediaBox")
        r = cb & mb
        return r if not r.is_empty else mb

    @property
    def rotation(self):
        try:
            return int(self._inh("/Rotate") or 0) % 360
        except Exception:
            return 0

    def set_rotation(self, r):
        self.po.obj.Rotate = int(r) % 360
        self.parent._changed()

    @property
    def rect(self):
        cb = self._cb
        w, h = cb.width, cb.height
        return Rect(0, 0, h, w) if self.rotation in (90, 270) else Rect(0, 0, w, h)

    bound = lambda self: self.rect  # noqa: E731

    @property
    def mediabox(self):
        return self._box("/MediaBox")

    @property
    def cropbox(self):
        mb, cb = self._box("/MediaBox"), self._cb
        return Rect(cb.x0 - mb.x0, mb.y1 - cb.y1, cb.x1 - mb.x0, mb.y1 - cb.y0)

    def set_cropbox(self, r):
        mb = self._box("/MediaBox")
        r = Rect(r)
        self.po.obj.CropBox = Array([r.x0 + mb.x0, mb.y1 - r.y1, r.x1 + mb.x0, mb.y1 - r.y0])
        self.parent._changed()

    @property
    def rotation_matrix(self):
        cb = self._cb
        w, h = cb.width, cb.height
        return {0: Matrix(), 90: Matrix(0, 1, -1, 0, h, 0), 180: Matrix(-1, 0, 0, -1, w, h),
                270: Matrix(0, -1, 1, 0, 0, w)}.get(self.rotation, Matrix())

    @property
    def derotation_matrix(self):
        return self.rotation_matrix.inverted()

    def _pdf_to_page(self, p):
        cb = self._cb
        return Point(p[0] - cb.x0, cb.y1 - p[1])

    def _page_to_pdf(self, p):
        cb = self._cb
        return Point(p[0] + cb.x0, cb.y1 - p[1])

    def _rect_to_pdf(self, r):
        a, b = self._page_to_pdf((r[0], r[1])), self._page_to_pdf((r[2], r[3]))
        return Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))

    def _rect_from_pdf(self, r):
        a, b = self._pdf_to_page((r[0], r[1])), self._pdf_to_page((r[2], r[3]))
        return Rect(min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))

    # --- отрисовка
    def get_pixmap(self, matrix=None, dpi=None, clip=None, alpha=False, colorspace=None, annots=True, ocr=False):
        """ocr=True — без сглаживания картинок: для распознавания сканов так точнее."""
        scale = float(matrix.a) if matrix is not None else (dpi / 72 if dpi else 1.0)
        pg = self.parent._pdfium_page(self.number)
        W, H = self.rect.width, self.rect.height
        crop = (0, 0, 0, 0)
        if clip is not None:
            c = Rect(clip) & self.rect
            if c.is_empty:
                c = Rect(0, 0, 1, 1)
            crop = (max(c.x0, 0), max(H - c.y1, 0), max(W - c.x1, 0), max(c.y0, 0))
        img = pg.render(scale=scale, crop=crop, grayscale=colorspace == csGRAY, draw_annots=annots,
                        may_draw_forms=True, no_smoothimage=ocr).to_pil()
        if colorspace == csGRAY and img.mode != "L":
            img = img.convert("L")
        return Pixmap(img)

    # --- ресурсы
    def _resources(self):
        if "/Resources" not in self.po.obj:
            inh = self._inh("/Resources")
            self.po.obj.Resources = Dictionary(inh) if inh is not None else Dictionary()
        return self.po.obj.Resources

    def get_fonts(self, full=False):
        out = []
        res = self._inh("/Resources") or {}
        for name, fo in (res.get("/Font") or {}).items():
            base = str(fo.get("/BaseFont", ""))[1:]
            out.append((fo.objgen[0], "ttf", str(fo.get("/Subtype", ""))[1:], base, str(name)[1:], ""))
        return out

    def get_images(self, full=False):
        out = []
        res = self._inh("/Resources") or {}
        for name, xo in (res.get("/XObject") or {}).items():
            if xo.get("/Subtype") == Name.Image:
                out.append((xo.objgen[0], 0, int(xo.get("/Width", 0)), int(xo.get("/Height", 0)), 8, "", "", str(name)[1:], ""))
            elif xo.get("/Subtype") == Name.Form:
                fres = xo.get("/Resources") or {}
                for n2, x2 in (fres.get("/XObject") or {}).items():
                    if x2.get("/Subtype") == Name.Image:
                        out.append((x2.objgen[0], 0, int(x2.get("/Width", 0)), int(x2.get("/Height", 0)), 8, "", "", str(n2)[1:], ""))
        return out

    def _image_placements(self):
        found = []

        def on_image(name, xo, ctm):
            r = self._rect_from_pdf(Rect(0, 0, 1, 1) * ctm)
            w_pt = math.hypot(ctm.a, ctm.b)
            found.append({"obj": xo, "bbox": r, "w_pt": w_pt, "px": (int(xo.get("/Width", 1)), int(xo.get("/Height", 1)))})
            return None
        try:
            _Walker(self).run(pikepdf.parse_content_stream(self.po), on_image=on_image)
        except Exception:
            pass
        return found

    def get_image_info(self, **kw):
        m = self.rotation_matrix
        return [{"bbox": tuple(i["bbox"] * m), "width": i["px"][0], "height": i["px"][1]} for i in self._image_placements()]

    # --- запись содержимого
    def _wrap_contents(self):
        """Оборачиваем исходное содержимое в q … Q один раз, чтобы наши вставки
        не зависели от незакрытых преобразований исходной страницы."""
        c = self.po.obj.get("/Contents")
        if c is None:
            self.po.obj.Contents = self.parent.pdf.make_stream(b"")
            return
        first = c[0] if isinstance(c, Array) and len(c) else c
        try:
            if first.read_bytes().startswith(b"%PEd"):
                return
        except Exception:
            pass
        self.po.contents_add(self.parent.pdf.make_stream(b"%PEd\nq\n"), prepend=True)
        self.po.contents_add(self.parent.pdf.make_stream(b"\nQ\n"), prepend=False)

    def _append(self, data: bytes, prepend=False):
        self._wrap_contents()
        if prepend:
            # под содержимым — сразу после нашей обёртки
            c = self.po.obj.Contents
            st = self.parent.pdf.make_stream(data)
            if isinstance(c, Array):
                c.insert(1, st)
            else:
                self.po.obj.Contents = Array([c, st])
        else:
            self.po.contents_add(self.parent.pdf.make_stream(data), prepend=False)
        self.parent._changed()

    def _add_res(self, kind, prefix, obj):
        res = self._resources()
        if kind not in res:
            res[kind] = Dictionary()
        d = res[kind]
        for k, v in d.items():
            try:
                if v.objgen == obj.objgen and v.objgen != (0, 0):
                    return str(k)[1:]
            except Exception:
                pass
        i = 0
        while f"/{prefix}{i}" in d:
            i += 1
        d[f"/{prefix}{i}"] = obj
        return f"{prefix}{i}"

    def _gs(self, fill=None, stroke=None, blend=None):
        d = Dictionary(Type=Name.ExtGState)
        if fill is not None:
            d.ca = float(fill)
        if stroke is not None:
            d.CA = float(stroke)
        if blend:
            d.BM = Name("/" + blend)
        return self._add_res("/ExtGState", "PEdGS", self.parent.pdf.make_indirect(d))

    def insert_font(self, fontname="helv", fontfile=None, **kw):
        if not fontfile:
            return 0
        font, f = self.parent._embed_font(fontfile)
        res = self._resources()
        if "/Font" not in res:
            res.Font = Dictionary()
        res.Font["/" + fontname] = font
        self.parent._changed()
        return font.objgen[0]

    def _font_for(self, fontname):
        res = self._resources()
        fo = (res.get("/Font") or {}).get("/" + fontname)
        if fo is None or "/PEdFile" not in fo:
            raise ValueError(f"Шрифт {fontname} не вставлен на страницу")
        key = str(fo.PEdFile)
        ff = _find_font_file(key)
        return fo, Font(fontfile=ff)

    def insert_text(self, point, text, fontsize=11, fontname="helv", color=None, rotate=0, render_mode=0,
                    fill_opacity=1, morph=None, overlay=True, **kw):
        fo, f = self._font_for(fontname)
        self.parent._font_use(fo, f, text)
        hexs = "".join(f"{f.gid(ch):04X}" for ch in text)
        p = self._page_to_pdf(point)
        if morph is not None:  # поворот вокруг точки (для водяного знака): угол против часовой в PDF
            c, m = morph
            ang = math.degrees(math.atan2(m.b, m.a))
            cpdf = self._page_to_pdf(c)
            t = math.radians(ang)
            cs, sn = math.cos(t), math.sin(t)
            dx, dy = p.x - cpdf.x, p.y - cpdf.y
            tm = (cs, sn, -sn, cs, cpdf.x + dx * cs - dy * sn, cpdf.y + dx * sn + dy * cs)
        else:
            t = math.radians(rotate)
            cs, sn = round(math.cos(t), 10), round(math.sin(t), 10)
            tm = (cs, sn, -sn, cs, p.x, p.y)
        col = color if color is not None else (0, 0, 0)
        parts = ["q"]
        if fill_opacity is not None and fill_opacity < 1:
            parts.append(f"/{self._gs(fill=fill_opacity)} gs")
        parts += ["BT", f"/{fontname} {fontsize:.3f} Tf", f"{render_mode} Tr",
                  "{:.4f} {:.4f} {:.4f} rg".format(*col[:3]),
                  "{:.6f} {:.6f} {:.6f} {:.6f} {:.3f} {:.3f} Tm".format(*tm), f"<{hexs}> Tj", "ET", "Q", ""]
        self._append("\n".join(parts).encode(), prepend=not overlay)
        return 1

    def draw_rect(self, rect, color=None, fill=None, width=1, overlay=True, **kw):
        r = self._rect_to_pdf(rect)
        parts = ["q"]
        if fill is not None:
            parts.append("{:.4f} {:.4f} {:.4f} rg".format(*fill[:3]))
        if color is not None:
            parts.append("{:.4f} {:.4f} {:.4f} RG {:.3f} w".format(*color[:3], width))
        op = "B" if fill is not None and color is not None else ("f" if fill is not None else "S")
        parts += [f"{r.x0:.3f} {r.y0:.3f} {r.width:.3f} {r.height:.3f} re {op}", "Q", ""]
        self._append("\n".join(parts).encode(), prepend=not overlay)

    def _image_xobject(self, data):
        img = Image.open(io.BytesIO(data))
        img.load()
        pdf = self.parent.pdf
        if img.format == "JPEG" and img.mode in ("RGB", "L", "CMYK"):
            xo = pdf.make_stream(data)
            xo.Filter = Name.DCTDecode
            cs = {"RGB": Name.DeviceRGB, "L": Name.DeviceGray, "CMYK": Name.DeviceCMYK}[img.mode]
            if img.mode == "CMYK":
                xo.Decode = Array([1, 0, 1, 0, 1, 0, 1, 0])
        else:
            alpha = None
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                alpha = img.getchannel("A")
                if alpha.getextrema() == (255, 255):
                    alpha = None
                img = img.convert("RGB")
            elif img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            import zlib
            xo = pdf.make_stream(zlib.compress(img.tobytes(), 6))
            xo.Filter = Name.FlateDecode
            cs = Name.DeviceRGB if img.mode == "RGB" else Name.DeviceGray
            if alpha is not None:
                sm = pdf.make_stream(zlib.compress(alpha.tobytes(), 6))
                _setd(sm, Type=Name.XObject, Subtype=Name.Image, Width=img.width, Height=img.height,
                          ColorSpace=Name.DeviceGray, BitsPerComponent=8, Filter=Name.FlateDecode)
                xo.SMask = sm
        _setd(xo, Type=Name.XObject, Subtype=Name.Image, Width=img.width, Height=img.height,
                  ColorSpace=cs, BitsPerComponent=8)
        return xo, img.size

    def insert_image(self, rect, stream=None, filename=None, keep_proportion=True, rotate=0, overlay=True, **kw):
        data = stream if stream is not None else Path(filename).read_bytes()
        xo, (iw, ih) = self._image_xobject(data)
        name = self._add_res("/XObject", "PEdIm", xo)
        ccw = (-int(rotate)) % 360  # наш rotate: по часовой на экране = против часовой в PDF
        R_ = self._rect_to_pdf(rect)
        ew, eh = (ih, iw) if ccw in (90, 270) else (iw, ih)  # размер картинки после поворота
        bx, by, bw, bh = R_.x0, R_.y0, R_.width, R_.height
        if keep_proportion and ew and eh:
            k = min(bw / ew, bh / eh)
            nw, nh = ew * k, eh * k
            bx, by, bw, bh = bx + (bw - nw) / 2, by + (bh - nh) / 2, nw, nh
        cm = {0: (bw, 0, 0, bh, bx, by), 90: (0, bh, -bw, 0, bx + bw, by),
              180: (-bw, 0, 0, -bh, bx + bw, by + bh), 270: (0, -bh, bw, 0, bx, by + bh)}[ccw]
        self._append(("q {:.4f} {:.4f} {:.4f} {:.4f} {:.4f} {:.4f} cm /%s Do Q\n" % name).format(*cm).encode(),
                     prepend=not overlay)
        return xo.objgen[0]

    # --- текст
    def _textpage(self):
        pg = self.parent._pdfium_page(self.number)
        return pg.get_textpage()

    def _chars(self):
        key = ("chars", self.parent._ver)
        cache = getattr(self.parent, "_chars_cache", {})
        if cache.get(self.number, (None,))[0] == key:
            return cache[self.number][1]
        tp = self._textpage()
        raw = tp.raw
        n = R.FPDFText_CountChars(raw)
        buf = ctypes.create_string_buffer(256)
        flags = ctypes.c_int()
        l, r, b, t = (ctypes.c_double() for _ in range(4))
        lf = R.FS_RECTF()
        ox, oy = ctypes.c_double(), ctypes.c_double()
        cr, cg, cb_, ca = (ctypes.c_uint() for _ in range(4))
        chars = []
        last_font = {}
        for i in range(n):
            u = R.FPDFText_GetUnicode(raw, i)
            gen = R.FPDFText_IsGenerated(raw, i) == 1
            ch = chr(u) if u else ""
            if gen or ch in ("\r", "\n"):
                chars.append({"c": ch, "gen": True})
                continue
            R.FPDFText_GetLooseCharBox(raw, i, ctypes.byref(lf))
            R.FPDFText_GetCharOrigin(raw, i, ox, oy)
            size = R.FPDFText_GetFontSize(raw, i)
            R.FPDFText_GetFontInfo(raw, i, buf, 256, ctypes.byref(flags))
            fname = buf.value.decode("latin-1", "ignore")
            weight = R.FPDFText_GetFontWeight(raw, i)
            R.FPDFText_GetFillColor(raw, i, cr, cg, cb_, ca)
            ang = R.FPDFText_GetCharAngle(raw, i)
            box = self._rect_from_pdf((lf.left, lf.bottom, lf.right, lf.top))
            o = self._pdf_to_page((ox.value, oy.value))
            chars.append({"c": ch, "gen": False, "box": box, "o": o, "size": size, "font": fname.split("+")[-1],
                          "flags": flags.value, "weight": weight, "color": (cr.value << 16) | (cg.value << 8) | cb_.value,
                          "ang": ang})
        cache[self.number] = (key, chars)
        self.parent._chars_cache = cache
        return chars

    def _lines(self):
        """Символы -> строки -> отрезки одного шрифта/размера/цвета (как spans в PyMuPDF)."""
        chars = self._chars()
        lines, cur = [], []
        prev = None

        def flush():
            nonlocal cur
            if cur:
                lines.append(cur)
            cur = []
        for c in chars:
            if c["gen"]:
                if c["c"] in ("\r", "\n"):
                    flush()
                    prev = None
                elif c["c"] == " " and cur:
                    cur.append({"c": " ", "gen": True})
                continue
            if prev is not None:
                a = prev["ang"]
                dx, dy = c["o"].x - prev["o"].x, c["o"].y - prev["o"].y
                # направление строки в координатах страницы (y вниз) — (cos a, sin a) для угла PDFium
                along = dx * math.cos(a) + dy * math.sin(a)  # вдоль строки
                perp = -dx * math.sin(a) + dy * math.cos(a)  # поперёк строки
                sz = max(prev["size"], 1)
                same_line = abs(perp) < sz * 0.4 and abs(c["ang"] - a) < 0.01
                if abs(a) < 0.01:
                    gap = c["box"].x0 - prev["box"].x1
                else:
                    adv = max(prev["box"].width, prev["box"].height) if False else 0
                    gap = along - sz * 1.0
                if not same_line or gap > max(sz, 4) * 1.2 or gap < -max(sz, 4) * 2:
                    flush()
            cur.append(c)
            prev = c
        flush()
        out = []
        for ln in lines:
            spans, sp = [], None
            for c in ln:
                if c["gen"]:
                    if sp is not None:
                        sp["seq"].append(c)
                    continue
                key = (c["font"], round(c["size"], 2), c["color"], c["weight"] >= 600)
                if sp is None or sp["key"] != key:
                    sp = {"key": key, "seq": []}
                    spans.append(sp)
                sp["seq"].append(c)
            for sp in spans:
                sp["chars"] = [c for c in sp["seq"] if not c["gen"]]
                sp["text"] = "".join(c["c"] for c in sp["seq"])
            spans = [x for x in spans if x["chars"]]
            if spans:
                out.append(spans)
        return out

    def get_text(self, option="text", flags=None, sort=False, clip=None):
        lines = self._lines()
        if option == "dict":
            blocks = []
            for bi, ln in enumerate(lines):
                ang = ln[0]["chars"][0]["ang"]
                dir_ = (1.0, 0.0) if abs(ang) < 0.01 else (round(math.cos(ang), 3), round(-math.sin(ang), 3))
                spans = []
                for sp in ln:
                    cs = sp["chars"]
                    bb = Rect(cs[0]["box"])
                    for c in cs[1:]:
                        bb = bb | c["box"]
                    f0 = cs[0]
                    fl = 0
                    if f0["flags"] & 1:
                        fl |= 8
                    if f0["flags"] & 2:
                        fl |= 4
                    if f0["flags"] & 64:
                        fl |= 2
                    if f0["weight"] >= 600 or f0["flags"] & 262144 or "bold" in f0["font"].lower():
                        fl |= 16
                    # слова фрагмента по его собственным буквам (слово на границе жирного и обычного
                    # текста делится между фрагментами — «Трейд»,»)
                    words, cur = [], []
                    for c in sp["seq"] + [None]:
                        if c is None or c["gen"] or c["c"].isspace():
                            if cur:
                                wb = Rect(cur[0]["box"])
                                for x in cur[1:]:
                                    wb = wb | x["box"]
                                words.append((wb.x0, wb.y0, wb.x1, wb.y1, "".join(x["c"] for x in cur)))
                            cur = []
                        else:
                            cur.append(c)
                    spans.append({"bbox": tuple(bb), "text": sp["text"].rstrip(" ") if sp is ln[-1] else sp["text"],
                                  "size": f0["size"], "flags": fl, "font": f0["font"], "color": f0["color"],
                                  "origin": (f0["o"].x, f0["o"].y), "words": words})
                lb = Rect(spans[0]["bbox"])
                for s in spans[1:]:
                    lb = lb | s["bbox"]
                blocks.append({"type": 0, "bbox": tuple(lb), "number": bi,
                               "lines": [{"dir": dir_, "wmode": 0, "bbox": tuple(lb), "spans": spans}]})
            return {"width": self.rect.width, "height": self.rect.height, "blocks": blocks}
        if option == "words":
            words = []
            for li, ln in enumerate(lines):
                flat = [None if c["gen"] or c["c"].isspace() else c for sp in ln for c in sp["seq"]]
                cur = []
                wn = 0
                for c in flat + [None]:
                    if c is None:
                        if cur:
                            bb = Rect(cur[0]["box"])
                            for x in cur[1:]:
                                bb = bb | x["box"]
                            words.append((bb.x0, bb.y0, bb.x1, bb.y1, "".join(x["c"] for x in cur), li, 0, wn))
                            wn += 1
                        cur = []
                    else:
                        cur.append(c)
            if sort:
                words.sort(key=lambda w: (round(w[1] / 3), w[0]))
            return words
        if option == "blocks":
            return [(*b["bbox"], "".join(s["text"] for s in b["lines"][0]["spans"]), b["number"], 0)
                    for b in self.get_text("dict")["blocks"]]
        # обычный текст
        rows = []
        for ln in lines:
            cs = [c for sp in ln for c in sp["chars"]]
            rows.append((cs[0]["box"].y0, cs[0]["box"].x0, "".join(sp["text"] for sp in ln).rstrip()))
        if sort:
            rows.sort(key=lambda r: (round(r[0] / 3), r[1]))
        # строки на одной высоте (колонки таблицы) склеиваем через пробелы
        out, last_y = [], None
        for y, x, t in rows:
            if out and last_y is not None and sort and abs(y - last_y) < 2:
                out[-1] += "  " + t
            else:
                out.append(t)
            last_y = y
        return "\n".join(out) + ("\n" if out else "")

    def get_textbox(self, rect):
        r = Rect(rect)
        out = []
        for ln in self._lines():
            t = ""
            for sp in ln:
                for c in sp["seq"]:
                    if c["gen"] or c["c"].isspace():
                        t += " "
                        continue
                    b = c["box"]
                    if r.contains(((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)):
                        t += c["c"]
            if t.strip():
                out.append(t.strip())
        return "\n".join(out)

    def search_for(self, needle):
        hits = []
        nl = needle.lower()
        words = self.get_text("words", sort=True)
        lines = {}
        for w in words:
            lines.setdefault(w[5], []).append(w)
        for ws in lines.values():
            text, spans = "", []
            for w in ws:
                if text:
                    text += " "
                spans.append((len(text), len(text) + len(w[4]), w))
                text += w[4]
            low, i0 = text.lower(), 0
            while (i := low.find(nl, i0)) >= 0:
                sel = [w for a, b, w in spans if a < i + len(nl) and b > i]
                if sel:
                    hits.append(Rect(min(w[0] for w in sel), min(w[1] for w in sel), max(w[2] for w in sel), max(w[3] for w in sel)))
                i0 = i + 1
        return hits

    # --- скрытие (удаление содержимого под областью)
    def add_redact_annot(self, quad, text=None, fill=(0, 0, 0), **kw):
        self._redacts.append((Rect(quad), fill))
        return None

    def apply_redactions(self, images=PDF_REDACT_IMAGE_PIXELS, graphics=PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, text=0):
        if not self._redacts:
            return False
        rects = [r for r, _ in self._redacts]

        def hit(box):
            cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
            return any(r.contains((cx, cy)) for r in rects)

        def on_text(arr, glyphs, font, size, th):
            if not glyphs:
                return None
            gl = [(ai, code, self._rect_from_pdf(box), tx) for ai, code, box, tx in glyphs]
            if not any(hit(b) for _, _, b, _ in gl):
                return None
            new = Array()
            two = font is not None and font.get("/Subtype") == Name.Type0
            gi = 0
            buf = bytearray()
            k = size * th if size * th else 1
            for ai, el in enumerate(arr):
                if isinstance(el, (String, bytes)):
                    codes = _decode_codes(font, bytes(el))
                    for code in codes:
                        _, _, box, tx = gl[gi]
                        gi += 1
                        if hit(box):
                            if buf:
                                new.append(String(bytes(buf)))
                                buf = bytearray()
                            new.append(round(-tx / k * 1000, 3))
                        else:
                            buf += code.to_bytes(2, "big") if two else bytes([code & 0xFF])
                else:
                    if buf:
                        new.append(String(bytes(buf)))
                        buf = bytearray()
                    new.append(el)
            if buf:
                new.append(String(bytes(buf)))
            return [pikepdf.ContentStreamInstruction([new], pikepdf.Operator("TJ"))]

        def on_path(bbox):
            if graphics != PDF_REDACT_LINE_ART_REMOVE_IF_COVERED:
                return False
            return any(r.contains(tuple(bbox)) for r in rects) and (bbox.width > 0 or bbox.height > 0)

        def on_image(name, xo, ctm):
            if images != PDF_REDACT_IMAGE_PIXELS:
                return None
            ib = self._rect_from_pdf(Rect(0, 0, 1, 1) * ctm)
            hits = [r & ib for r in rects if r.intersects(ib)]
            if not hits:
                return None
            try:
                img = pikepdf.PdfImage(xo).as_pil_image()
            except Exception:
                return None
            if img.mode not in ("1", "L", "RGB"):
                img = img.convert("RGB")
            inv = ctm.inverted()
            W, H = img.size
            from PIL import ImageDraw
            dr = ImageDraw.Draw(img)
            for hr in hits:
                pr = self._rect_to_pdf(hr)
                u = Rect(pr.x0, pr.y0, pr.x1, pr.y1) * inv  # в квадрат картинки 0..1
                x0, x1 = int(max(0, u.x0) * W), int(math.ceil(min(1, u.x1) * W))
                y0, y1 = int((1 - min(1, u.y1)) * H), int(math.ceil((1 - max(0, u.y0)) * H))
                dr.rectangle([x0, y0, max(x0, x1 - 1), max(y0, y1 - 1)], fill=0)
            import zlib
            pdf = self.parent.pdf
            if img.mode == "1":
                data, cs, bpc = zlib.compress(img.tobytes()), Name.DeviceGray, 1
            else:
                data, cs, bpc = zlib.compress(img.tobytes()), (Name.DeviceRGB if img.mode == "RGB" else Name.DeviceGray), 8
            nx = pdf.make_stream(data)
            _setd(nx, Type=Name.XObject, Subtype=Name.Image, Width=W, Height=H, ColorSpace=cs,
                      BitsPerComponent=bpc, Filter=Name.FlateDecode)
            if "/SMask" in xo:
                nx.SMask = xo.SMask
            newname = self._add_res("/XObject", "PEdRx", nx)
            return [pikepdf.ContentStreamInstruction([Name("/" + newname)], pikepdf.Operator("Do"))]

        ops = pikepdf.parse_content_stream(self.po)
        new_ops = _Walker(self).run(ops, on_text=on_text, on_image=on_image, on_path=on_path)
        data = pikepdf.unparse_content_stream(new_ops)
        self.po.obj.Contents = self.parent.pdf.make_stream(data)
        fills = self._redacts
        self._redacts = []
        self.parent._changed()
        for r, fill in fills:
            if fill is not None:
                self.draw_rect(r, color=None, fill=fill, overlay=True)
        return True

    # --- ссылки
    def get_links(self):
        out = []
        pg = self.parent._pdfium_page(self.number)
        pos = ctypes.c_int(0)
        link = R.FPDF_LINK()
        doc = self.parent._pdfium_doc().raw
        while R.FPDFLink_Enumerate(pg.raw, ctypes.byref(pos), ctypes.byref(link)):
            rc = R.FS_RECTF()
            if not R.FPDFLink_GetAnnotRect(link, ctypes.byref(rc)):
                continue
            d = {"from": self._rect_from_pdf((rc.left, rc.bottom, rc.right, rc.top)), "kind": 0}
            dest = R.FPDFLink_GetDest(doc, link)
            action = R.FPDFLink_GetAction(link)
            if not dest and action:
                t = R.FPDFAction_GetType(action)
                if t == R.PDFACTION_URI:
                    n = R.FPDFAction_GetURIPath(doc, action, None, 0)
                    b = ctypes.create_string_buffer(n)
                    R.FPDFAction_GetURIPath(doc, action, b, n)
                    d["uri"] = b.value.decode("utf-8", "ignore")
                elif t == R.PDFACTION_GOTO:
                    dest = R.FPDFAction_GetDest(doc, action)
            if dest:
                d["page"] = R.FPDFDest_GetDestPageIndex(doc, dest)
            out.append(d)
        return out

    def insert_link(self, d):
        r = self._rect_to_pdf(d["from"])
        a = Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([r.x0, r.y0, r.x1, r.y1]), Border=Array([0, 0, 0]))
        if d.get("uri"):
            a.A = Dictionary(S=Name.URI, URI=String(d["uri"]))
        else:
            tgt = self.parent.pdf.pages[int(d["page"])].obj
            a.Dest = Array([tgt, Name.XYZ, None, None, None])
        self._annots_array().append(self.parent.pdf.make_indirect(a))
        self.parent._changed()

    # --- комментарии
    def _annots_array(self):
        if "/Annots" not in self.po.obj:
            self.po.obj.Annots = Array()
        return self.po.obj.Annots

    def annots(self, types=None):
        for a in list(self.po.obj.get("/Annots") or []):
            try:
                if a.get("/Subtype") is None:
                    continue
                yield Annot(self, a)
            except Exception:
                continue

    def first_annot(self):
        return next(self.annots(), None)

    def widgets(self):
        for a in list(self.po.obj.get("/Annots") or []):
            if a.get("/Subtype") == Name.Widget:
                yield Widget(self, a)

    def delete_annot(self, annot):
        arr = self._annots_array()
        keep = Array([a for a in arr if a.objgen != annot.obj.objgen
                      and not (annot.obj.get("/Popup") is not None and a.objgen == annot.obj.Popup.objgen)])
        self.po.obj.Annots = keep
        self.parent._changed()

    def _new_annot(self, subtype, rect_page):
        r = self._rect_to_pdf(rect_page)
        now = _pdf_date()
        a = Dictionary(Type=Name.Annot, Subtype=Name("/" + subtype), Rect=Array([r.x0, r.y0, r.x1, r.y1]),
                       F=4, M=String(now), CreationDate=String(now), P=self.po.obj, NM=String(_uid()))
        a = self.parent.pdf.make_indirect(a)
        self._annots_array().append(a)
        self.parent._changed()
        return Annot(self, a)

    def add_text_annot(self, point, text, icon="Comment"):
        p = Point(point)
        a = self._new_annot("Text", Rect(p.x, p.y, p.x + 20, p.y + 20))
        a.obj.Contents = String(text)
        a.obj.Name = Name("/" + icon)
        a.obj.Open = False
        return a

    def _markup(self, subtype, rects):
        rects = [Rect(r) for r in (rects if isinstance(rects, (list, tuple)) and rects and not isinstance(rects[0], (int, float)) else [rects])]
        bb = rects[0]
        for r in rects[1:]:
            bb = bb | r
        a = self._new_annot(subtype, bb)
        q = Array()
        for r in rects:
            pr = self._rect_to_pdf(r)
            q.extend([pr.x0, pr.y1, pr.x1, pr.y1, pr.x0, pr.y0, pr.x1, pr.y0])
        a.obj.QuadPoints = q
        return a

    def add_highlight_annot(self, rects):
        return self._markup("Highlight", rects)

    def add_underline_annot(self, rects):
        return self._markup("Underline", rects)

    def add_strikeout_annot(self, rects):
        return self._markup("StrikeOut", rects)

    def add_squiggly_annot(self, rects):
        return self._markup("Squiggly", rects)

    def add_freetext_annot(self, rect, text, fontsize=12, fontname="helv", text_color=None, fill_color=None,
                           border_width=0, rotate=0, richtext=False, style=None, **kw):
        a = self._new_annot("FreeText", rect)
        plain = re.sub(r"</p>\s*<p>", "\n", text) if richtext else text
        plain = re.sub(r"<[^>]+>", "", plain).replace("&nbsp;", "").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        a.obj.Contents = String(plain)
        st = style or f"font-size:{fontsize}pt; color:#000000; font-family:sans-serif;"
        a.obj.DS = String(st)
        size, color, fam = _parse_style(st)
        a.obj.DA = String("/Helv {:.2f} Tf {:.3f} {:.3f} {:.3f} rg".format(size, *color))
        a.obj.RC = String('<?xml version="1.0"?><body xmlns="http://www.w3.org/1999/xhtml" style="' + st + '">' +
                          (text if richtext else "<p>" + text + "</p>") + "</body>")
        a.obj.BS = Dictionary(W=float(border_width or 0), S=Name.S)
        if fill_color:
            a.obj.IC = Array(list(fill_color[:3]))
            a.obj.C = Array(list(fill_color[:3]))
        if rotate:
            a.obj.Rotate = int(rotate)
        return a

    def add_ink_annot(self, paths):
        pts = [Point(p) for path in paths for p in path]
        bb = Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
        a = self._new_annot("Ink", bb)
        ink = Array()
        for path in paths:
            arr = Array()
            for p in path:
                q = self._page_to_pdf(p)
                arr.extend([round(q.x, 3), round(q.y, 3)])
            ink.append(arr)
        a.obj.InkList = ink
        return a

    def add_rect_annot(self, rect):
        return self._new_annot("Square", rect)

    def add_circle_annot(self, rect):
        return self._new_annot("Circle", rect)

    def add_line_annot(self, p1, p2):
        p1, p2 = Point(p1), Point(p2)
        a = self._new_annot("Line", Rect(min(p1.x, p2.x), min(p1.y, p2.y), max(p1.x, p2.x), max(p1.y, p2.y)))
        q1, q2 = self._page_to_pdf(p1), self._page_to_pdf(p2)
        a.obj.L = Array([q1.x, q1.y, q2.x, q2.y])
        return a

    def add_stamp_annot(self, rect, stamp=0):
        a = self._new_annot("Stamp", rect)
        if isinstance(stamp, (bytes, bytearray)):
            xo, size = self._image_xobject(bytes(stamp))
            a._stamp_image = (xo, size)
            a.obj.PEdImage = xo
        a.obj.Name = Name("/Draft")
        return a


def _parse_style(st):
    size = _num((re.search(r"font-size:\s*([\d.]+)", st or "") or [0, 12])[1], 12)
    col = (re.search(r"color:\s*#([0-9a-fA-F]{6})", st or "") or [0, "000000"])[1]
    fam = (re.search(r"font-family:\s*([\w-]+)", st or "") or [0, "sans-serif"])[1]
    return size, tuple(int(col[i:i + 2], 16) / 255 for i in (0, 2, 4)), fam


def _pdf_date():
    n = datetime.datetime.now().astimezone()
    off = n.utcoffset() or datetime.timedelta()
    m = int(off.total_seconds() // 60)
    return n.strftime("D:%Y%m%d%H%M%S") + ("+" if m >= 0 else "-") + f"{abs(m) // 60:02d}'{abs(m) % 60:02d}'"


def _uid():
    import uuid
    return uuid.uuid4().hex


FONT_SEARCH = []  # заполняет server.py (папки шрифтов)


def _find_font_file(name):
    for d in FONT_SEARCH:
        p = Path(d) / name
        if p.exists():
            return str(p)
    raise FileNotFoundError(name)


# ---------------------------------------------------------------- комментарий (аннотация)
TYPES = {"Text": 0, "Link": 1, "FreeText": 2, "Line": 3, "Square": 4, "Circle": 5, "Polygon": 6, "PolyLine": 7,
         "Highlight": 8, "Underline": 9, "Squiggly": 10, "StrikeOut": 11, "Stamp": 13, "Ink": 15, "Popup": 16,
         "Widget": 20}


class Annot:
    def __init__(self, page: Page, obj):
        self.page = page
        self.obj = obj
        self._stamp_image = None

    xref = property(lambda s: s.obj.objgen[0])

    @property
    def type(self):
        n = str(self.obj.get("/Subtype", "/Unknown"))[1:]
        return (TYPES.get(n, -1), n)

    @property
    def rect(self):
        return self.page._rect_from_pdf([float(v) for v in self.obj.Rect])

    @property
    def info(self):
        g = lambda k: str(self.obj.get(k, "")) if self.obj.get(k) is not None else ""  # noqa: E731
        return {"content": g("/Contents"), "title": g("/T"), "subject": g("/Subj"),
                "modDate": g("/M"), "creationDate": g("/CreationDate"), "name": g("/Name")}

    @property
    def colors(self):
        c = self.obj.get("/C")
        ic = self.obj.get("/IC")
        return {"stroke": tuple(float(v) for v in c) if c is not None and len(c) == 3 else None,
                "fill": tuple(float(v) for v in ic) if ic is not None and len(ic) == 3 else None}

    @property
    def border(self):
        bs = self.obj.get("/BS")
        if bs is not None and "/W" in bs:
            return {"width": float(bs.W)}
        b = self.obj.get("/Border")
        if b is not None and len(b) >= 3:
            return {"width": float(b[2])}
        return {"width": 1.0}

    @property
    def opacity(self):
        return float(self.obj.get("/CA", 1))

    @property
    def vertices(self):
        t = self.type[1]
        if t == "Ink":
            return [[tuple(self.page._pdf_to_page((float(p[k]), float(p[k + 1])))) for k in range(0, len(p) - 1, 2)]
                    for p in self.obj.get("/InkList") or []]
        if t == "Line":
            L = [float(v) for v in self.obj.L]
            return [tuple(self.page._pdf_to_page(L[:2])), tuple(self.page._pdf_to_page(L[2:]))]
        return None

    @property
    def line_ends(self):
        le = self.obj.get("/LE")
        if le is None:
            return None
        rev = {v: k for k, v in LE_NAMES.items()}
        return tuple(rev.get(str(n)[1:], 0) for n in le)

    def set_info(self, info=None, content=None, title=None, subject=None, **kw):
        if isinstance(info, dict):
            content, title = info.get("content", content), info.get("title", title)
        if content is not None:
            self.obj.Contents = String(content)
        if title is not None:
            self.obj.T = String(title)
        if subject is not None:
            self.obj.Subj = String(subject)
        self.obj.M = String(_pdf_date())
        self.page.parent._changed()

    def set_colors(self, colors=None, stroke=None, fill=None):
        if isinstance(colors, dict):
            stroke, fill = colors.get("stroke", stroke), colors.get("fill", fill)
        if stroke is not None:
            self.obj.C = Array([float(v) for v in stroke[:3]])
        if fill is not None:
            self.obj.IC = Array([float(v) for v in fill[:3]])
        elif "/IC" in self.obj and self.type[1] in ("Square", "Circle") and fill is None and colors is None:
            pass
        self.page.parent._changed()

    def set_border(self, border=None, width=None, **kw):
        if isinstance(border, dict):
            width = border.get("width", width)
        if width is not None:
            self.obj.BS = Dictionary(W=float(width), S=Name.S)
        self.page.parent._changed()

    def set_opacity(self, v):
        self.obj.CA = float(v)
        self.page.parent._changed()

    def set_line_ends(self, a, b):
        self.obj.LE = Array([Name("/" + LE_NAMES.get(a, "None")), Name("/" + LE_NAMES.get(b, "None"))])
        self.page.parent._changed()

    def set_rect(self, r):
        old = self.page._rect_to_pdf(self.rect)
        new = self.page._rect_to_pdf(r)
        self.obj.Rect = Array([new.x0, new.y0, new.x1, new.y1])
        dx, dy = new.x0 - old.x0, new.y0 - old.y0
        if "/QuadPoints" in self.obj:
            q = [float(v) for v in self.obj.QuadPoints]
            self.obj.QuadPoints = Array([v + (dx if k % 2 == 0 else dy) for k, v in enumerate(q)])
        self.page.parent._changed()

    def update(self, **kw):
        _make_ap(self)
        self.page.parent._changed()


# ---------------------------------------------------------------- внешний вид комментариев
def _c(v):
    return " ".join(f"{float(x):.4f}" for x in v[:3])


def _ellipse(x0, y0, x1, y1):
    k = 0.5523
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    return (f"{cx + rx:.3f} {cy:.3f} m "
            f"{cx + rx:.3f} {cy + ry * k:.3f} {cx + rx * k:.3f} {cy + ry:.3f} {cx:.3f} {cy + ry:.3f} c "
            f"{cx - rx * k:.3f} {cy + ry:.3f} {cx - rx:.3f} {cy + ry * k:.3f} {cx - rx:.3f} {cy:.3f} c "
            f"{cx - rx:.3f} {cy - ry * k:.3f} {cx - rx * k:.3f} {cy - ry:.3f} {cx:.3f} {cy - ry:.3f} c "
            f"{cx + rx * k:.3f} {cy - ry:.3f} {cx + rx:.3f} {cy - ry * k:.3f} {cx + rx:.3f} {cy:.3f} c h")


def _make_ap(a: Annot):
    """Внешний вид комментария (поток /AP /N) — чтобы он одинаково выглядел во всех программах."""
    page, o, pdf = a.page, a.obj, a.page.parent.pdf
    t = a.type[1]
    rect = Rect(*[float(v) for v in o.Rect]).normalize()
    res = Dictionary()
    stroke = [float(v) for v in o.C] if o.get("/C") is not None and len(o.C) == 3 else [1, 0.83, 0]
    fill = [float(v) for v in o.IC] if o.get("/IC") is not None and len(o.IC) == 3 else None
    w = a.border["width"]
    ca = float(o.get("/CA", 1))
    gs = {}
    if ca < 1:
        gs["/GSa"] = Dictionary(Type=Name.ExtGState, CA=ca, ca=ca)
    ops = []
    if t in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
        q = [float(v) for v in o.QuadPoints]
        quads = [q[k:k + 8] for k in range(0, len(q), 8)]
        xs = [v for qd in quads for v in qd[0::2]]
        ys = [v for qd in quads for v in qd[1::2]]
        pad = 2
        rect = Rect(min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
        if t == "Highlight":
            gs["/GSm"] = Dictionary(Type=Name.ExtGState, BM=Name.Multiply, ca=ca, CA=ca)
            ops.append("/GSm gs " + _c(stroke) + " rg")
            for qd in quads:
                ops.append(f"{qd[0]:.3f} {qd[1]:.3f} m {qd[2]:.3f} {qd[3]:.3f} l {qd[6]:.3f} {qd[7]:.3f} l {qd[4]:.3f} {qd[5]:.3f} l h f")
        else:
            if ca < 1:
                ops.append("/GSa gs")
            ops.append(_c(stroke) + " RG")
            for qd in quads:
                x0, x1 = min(qd[0::2]), max(qd[0::2])
                y0, y1 = min(qd[1::2]), max(qd[1::2])
                h = y1 - y0
                lw = max(h / 14, 0.6)
                if t == "Underline":
                    y = y0 + h * 0.08
                    ops.append(f"{lw:.3f} w {x0:.3f} {y:.3f} m {x1:.3f} {y:.3f} l S")
                elif t == "StrikeOut":
                    y = y0 + h * 0.45
                    ops.append(f"{lw:.3f} w {x0:.3f} {y:.3f} m {x1:.3f} {y:.3f} l S")
                else:
                    step = max(h / 6, 1.5)
                    pts, x, up = [], x0, False
                    while x <= x1:
                        pts.append(f"{x:.3f} {y0 + (step if up else 0):.3f}")
                        x += step
                        up = not up
                    ops.append(f"{lw:.3f} w " + pts[0] + " m " + " ".join(p + " l" for p in pts[1:]) + " S")
    elif t == "Text":
        x0, y0 = rect.x0, rect.y0
        rect = Rect(x0, rect.y1 - 20, x0 + 20, rect.y1)
        x0, y0 = rect.x0, rect.y0
        if ca < 1:
            ops.append("/GSa gs")
        ops.append(f"{_c(stroke)} rg 0.3 0.3 0.3 RG 0.8 w {x0 + 1:.2f} {y0 + 4:.2f} 18 15 re B")
        ops.append(f"{x0 + 4:.2f} {y0 + 4:.2f} m {x0 + 4:.2f} {y0 + 1:.2f} l {x0 + 8:.2f} {y0 + 4:.2f} l f")
        for k in range(3):
            y = y0 + 15 - k * 3.5
            ops.append(f"0.3 0.3 0.3 RG 1 w {x0 + 4:.2f} {y:.2f} m {x0 + 16:.2f} {y:.2f} l S")
        o.Rect = Array([rect.x0, rect.y0, rect.x1, rect.y1])
    elif t in ("Square", "Circle"):
        if ca < 1:
            ops.append("/GSa gs")
        h = w / 2
        x0, y0, x1, y1 = rect.x0 + h, rect.y0 + h, rect.x1 - h, rect.y1 - h
        path = f"{x0:.3f} {y0:.3f} {x1 - x0:.3f} {y1 - y0:.3f} re" if t == "Square" else _ellipse(x0, y0, x1, y1)
        op = ("B" if fill else "S") if w > 0 else ("f" if fill else "n")
        ops.append((_c(fill) + " rg " if fill else "") + _c(stroke) + f" RG {w:.3f} w " + path + " " + op)
    elif t == "Ink":
        if ca < 1:
            ops.append("/GSa gs")
        ops.append(_c(stroke) + f" RG {w:.3f} w 1 J 1 j")
        xs, ys = [], []
        for path in o.get("/InkList") or []:
            p = [float(v) for v in path]
            if len(p) < 4:
                continue
            ops.append(f"{p[0]:.3f} {p[1]:.3f} m " + " ".join(f"{p[k]:.3f} {p[k + 1]:.3f} l" for k in range(2, len(p) - 1, 2)) + " S")
            xs += p[0::2]
            ys += p[1::2]
        if xs:
            pad = w + 1
            rect = Rect(min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
    elif t == "Line":
        L = [float(v) for v in o.L]
        x1, y1, x2, y2 = L
        if ca < 1:
            ops.append("/GSa gs")
        ops.append(_c(stroke) + " RG " + _c(fill or stroke) + f" rg {w:.3f} w 1 J")
        le = [str(n)[1:] for n in (o.get("/LE") or [])]
        ln = math.hypot(x2 - x1, y2 - y1) or 1
        ux, uy = (x2 - x1) / ln, (y2 - y1) / ln
        head = max(w * 4, 8)
        ex, ey = x2, y2
        if len(le) == 2 and le[1] in ("ClosedArrow", "OpenArrow"):
            ex, ey = x2 - ux * head * 0.8, y2 - uy * head * 0.8
        ops.append(f"{x1:.3f} {y1:.3f} m {ex:.3f} {ey:.3f} l S")
        pad = w + 1
        if len(le) == 2 and le[1] in ("ClosedArrow", "OpenArrow"):
            bx, by = x2 - ux * head, y2 - uy * head
            px, py = -uy * head * 0.45, ux * head * 0.45
            ops.append(f"{x2:.3f} {y2:.3f} m {bx + px:.3f} {by + py:.3f} l {bx - px:.3f} {by - py:.3f} l h " +
                       ("b" if le[1] == "ClosedArrow" else "S"))
            pad = head
        rect = Rect(min(x1, x2) - pad, min(y1, y2) - pad, max(x1, x2) + pad, max(y1, y2) + pad)
    elif t == "FreeText":
        size, color, fam = _parse_style(str(o.get("/DS", "")))
        kind = "mono" if "mono" in fam else "serif" if fam.startswith("serif") else "sans"
        fontfile = _find_font_file({"sans": "LiberationSans-Regular.ttf", "serif": "LiberationSerif-Regular.ttf",
                                    "mono": "LiberationMono-Regular.ttf"}[kind])
        font, f = page.parent._embed_font(fontfile)
        text = str(o.get("/Contents", ""))
        page.parent._font_use(font, f, text.replace("\n", ""))
        res.Font = Dictionary(F1=font)
        if ca < 1:
            ops.append("/GSa gs")
        if fill:
            ops.append(_c(fill) + f" rg {rect.x0:.3f} {rect.y0:.3f} {rect.width:.3f} {rect.height:.3f} re f")
        if w > 0:
            ops.append(f"0 0 0 RG {w:.3f} w {rect.x0 + w / 2:.3f} {rect.y0 + w / 2:.3f} {rect.width - w:.3f} {rect.height - w:.3f} re S")
        # перенос строк по ширине поля
        rot = int(o.get("/Rotate", 0)) % 360
        boxw = rect.height if rot in (90, 270) else rect.width
        lines = []
        for para in text.split("\n"):
            cur = ""
            for word in para.split(" "):
                cand = (cur + " " + word) if cur else word
                if f.text_length(cand, size) <= boxw - 4 or not cur:
                    cur = cand
                else:
                    lines.append(cur)
                    cur = word
            lines.append(cur)
        ops.append("BT /F1 {:.2f} Tf {} rg".format(size, _c(color)))
        lh = size * 1.18
        for k, ln in enumerate(lines):
            hexs = "".join(f"{f.gid(ch):04X}" for ch in ln)
            # строка в системе поля (без поворота), затем поворот вместе с полем
            lx, ly = 2, -(size * 0.95 + k * lh) - 1
            if rot == 0:
                tm = (1, 0, 0, 1, rect.x0 + lx, rect.y1 + ly)
            elif rot == 90:
                tm = (0, 1, -1, 0, rect.x0 - ly, rect.y0 + lx)
            elif rot == 180:
                tm = (-1, 0, 0, -1, rect.x1 - lx, rect.y0 - ly)
            else:
                tm = (0, -1, 1, 0, rect.x1 + ly, rect.y1 - lx)
            ops.append("{} {} {} {} {:.3f} {:.3f} Tm <{}> Tj".format(*tm, hexs))
        ops.append("ET")
    elif t == "Stamp":
        img = o.get("/PEdImage")
        if img is not None:
            res.XObject = Dictionary(Im=img)
            if ca < 1:
                ops.append("/GSa gs")
            ops.append(f"q {rect.width:.3f} 0 0 {rect.height:.3f} {rect.x0:.3f} {rect.y0:.3f} cm /Im Do Q")
    else:
        return
    if gs:
        res.ExtGState = Dictionary(gs)
    o.Rect = Array([rect.x0, rect.y0, rect.x1, rect.y1])
    ap = pdf.make_stream(("\n".join(ops)).encode())
    _setd(ap, Type=Name.XObject, Subtype=Name.Form, BBox=Array([rect.x0, rect.y0, rect.x1, rect.y1]),
              Resources=res, Matrix=Array([1, 0, 0, 1, 0, 0]))
    o.AP = Dictionary(N=ap)


# ---------------------------------------------------------------- поля форм
class Widget:
    def __init__(self, page, obj):
        self.page = page
        self.obj = obj

    xref = property(lambda s: s.obj.objgen[0])

    def _inh(self, key):
        o = self.obj
        for _ in range(10):
            if o is None:
                return None
            if key in o:
                return o[key]
            o = o.get("/Parent")
        return None

    @property
    def field_type_string(self):
        ft = str(self._inh("/FT") or "")
        ff = int(self._inh("/Ff") or 0)
        if ft == "/Tx":
            return "Text"
        if ft == "/Btn":
            if ff & (1 << 16):
                return "Button"
            return "RadioButton" if ff & (1 << 15) else "CheckBox"
        if ft == "/Ch":
            return "ComboBox" if ff & (1 << 17) else "ListBox"
        if ft == "/Sig":
            return "Signature"
        return "Unknown"

    @property
    def field_name(self):
        parts, o = [], self.obj
        for _ in range(10):
            if o is None:
                break
            if "/T" in o:
                parts.append(str(o.T))
            o = o.get("/Parent")
        return ".".join(reversed(parts))

    @property
    def field_label(self):
        v = self._inh("/TU")
        return str(v) if v is not None else ""

    @property
    def field_flags(self):
        return int(self._inh("/Ff") or 0)

    @property
    def rect(self):
        return self.page._rect_from_pdf([float(v) for v in self.obj.Rect])

    @property
    def text_fontsize(self):
        da = str(self._inh("/DA") or "")
        m = re.search(r"([\d.]+)\s+Tf", da)
        return float(m.group(1)) if m else 0

    @property
    def choice_values(self):
        opt = self._inh("/Opt") or []
        return [str(o) if not isinstance(o, Array) else (str(o[0]), str(o[1])) for o in opt]

    def on_state(self):
        ap = self.obj.get("/AP")
        if ap is not None and "/N" in ap:
            for k in ap.N.keys():
                if k != "/Off":
                    return str(k)[1:]
        return "Yes"

    def _field(self):
        o = self.obj
        if "/T" not in o and o.get("/Parent") is not None:
            return o.Parent
        return o

    @property
    def field_value(self):
        v = self._inh("/V")
        t = self.field_type_string
        if v is None:
            return "Off" if t in ("CheckBox", "RadioButton") else ""
        if isinstance(v, Name):
            return str(v)[1:]
        if isinstance(v, Array):
            return [str(x) for x in v]
        return str(v)

    @field_value.setter
    def field_value(self, val):
        t = self.field_type_string
        f = self._field()
        if t in ("CheckBox", "RadioButton"):
            on = self.on_state()
            state = on if val not in (False, "Off", "", None) else "Off"
            f.V = Name("/" + state)
            self.obj.AS = Name("/" + state)
        else:
            f.V = String(str(val))
        self._pending = True

    def update(self):
        t = self.field_type_string
        if t in ("Text", "ComboBox", "ListBox"):
            _field_ap(self)
        self.page.parent._changed()


def _field_ap(wg: Widget):
    """Внешний вид текстового поля после заполнения (своим шрифтом — с кириллицей)."""
    page, o = wg.page, wg.obj
    rect = Rect(*[float(v) for v in o.Rect]).normalize()
    val = wg.field_value
    if isinstance(val, list):
        val = val[0] if val else ""
    size = wg.text_fontsize or max(min(rect.height * 0.7, 12), 6)
    font, f = page.parent._embed_font(_find_font_file("LiberationSans-Regular.ttf"))
    page.parent._font_use(font, f, val)
    W, H = rect.width, rect.height
    if size == 0:
        size = 10
    lines = val.split("\n") if wg.field_flags & 4096 else [val]
    ops = ["/Tx BMC q 1 1 {:.3f} {:.3f} re W n BT /F1 {:.2f} Tf 0 g".format(W - 2, H - 2, size)]
    for k, ln in enumerate(lines):
        y = (H - size) / 2 + size * 0.22 if len(lines) == 1 else H - 2 - size * (k + 1) * 1.15 + size * 0.2
        hexs = "".join(f"{f.gid(ch):04X}" for ch in ln)
        ops.append(f"1 0 0 1 2 {y:.3f} Tm <{hexs}> Tj")
    ops.append("ET Q EMC")
    ap = page.parent.pdf.make_stream("\n".join(ops).encode())
    _setd(ap, Type=Name.XObject, Subtype=Name.Form, BBox=Array([0, 0, W, H]), Resources=Dictionary(Font=Dictionary(F1=font)))
    o.AP = Dictionary(N=ap)
    root = page.parent.pdf.Root
    if "/AcroForm" in root:
        root.AcroForm.NeedAppearances = False
