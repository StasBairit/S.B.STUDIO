"""Office → PDF без обязательного LibreOffice.

Порядок:
  1. Windows с установленным Microsoft Office — через сам Word / Excel / PowerPoint (точнее всего);
  2. LibreOffice, если он есть (Linux, Mac, Windows);
  3. встроенный конвертер для .docx, .xlsx, .pptx, .txt, .csv — работает всегда, без внешних программ:
     текст, жирность, размер, выравнивание, списки, таблицы и картинки.
Старые форматы (.doc, .xls, .ppt, .odt, .rtf …) без Office/LibreOffice не открыть — об этом честное сообщение.
"""
import csv
import io
import subprocess
import sys
import tempfile
from pathlib import Path

import pdfcore as pymupdf

BUILTIN = {".docx", ".xlsx", ".pptx", ".txt", ".csv"}
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform.startswith("win") else {}
EMU = 12700  # EMU в пункте


class OfficeError(Exception):
    pass


# ---------- 1. Microsoft Office (Windows) ----------
PS = r"""
$ErrorActionPreference = 'Stop'
$src = $args[0]; $dst = $args[1]; $kind = $args[2]
if ($kind -eq 'word') {
  $app = New-Object -ComObject Word.Application
  try { $app.Visible = $false; $app.DisplayAlerts = 0
        $d = $app.Documents.Open($src, $false, $true); $d.ExportAsFixedFormat($dst, 17); $d.Close(0) }
  finally { $app.Quit() }
} elseif ($kind -eq 'excel') {
  $app = New-Object -ComObject Excel.Application
  try { $app.Visible = $false; $app.DisplayAlerts = $false
        $w = $app.Workbooks.Open($src, 0, $true); $w.ExportAsFixedFormat(0, $dst); $w.Close($false) }
  finally { $app.Quit() }
} else {
  $app = New-Object -ComObject PowerPoint.Application
  try { $p = $app.Presentations.Open($src, -1, 0, 0); $p.SaveAs($dst, 32); $p.Close() }
  finally { $app.Quit() }
}
"""
KIND = {".doc": "word", ".docx": "word", ".odt": "word", ".rtf": "word", ".txt": "word",
        ".xls": "excel", ".xlsx": "excel", ".ods": "excel", ".csv": "excel",
        ".ppt": "ppt", ".pptx": "ppt", ".odp": "ppt"}
PROGID = {"word": "Word.Application", "excel": "Excel.Application", "ppt": "PowerPoint.Application"}


def ms_office(kind):
    """Есть ли нужное приложение Microsoft Office (по регистрации COM)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, PROGID[kind] + r"\CLSID"))
        return True
    except OSError:
        return False


def via_ms_office(src, ext, tmp):
    kind = KIND[ext]
    dst = Path(tmp) / "out.pdf"
    ps = Path(tmp) / "conv.ps1"
    ps.write_text(PS, encoding="utf-8-sig")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(ps),
                        str(src), str(dst), kind], capture_output=True, timeout=240, **NO_WINDOW)
    if not dst.exists():
        raise OfficeError("Microsoft Office не смог сконвертировать: " + r.stderr.decode(errors="ignore")[-300:])
    return dst.read_bytes()


# ---------- 2. LibreOffice ----------
def via_soffice(soffice, src, tmp):
    prof = Path(tmp) / "profile"  # отдельный профиль, чтобы не мешал уже открытый LibreOffice
    r = subprocess.run([soffice, f"-env:UserInstallation={prof.as_uri()}", "--headless", "--convert-to", "pdf",
                        "--outdir", tmp, str(src)], capture_output=True, timeout=180, **NO_WINDOW)
    out = Path(tmp) / (Path(src).stem + ".pdf")
    if not out.exists():
        raise OfficeError("LibreOffice не смог сконвертировать: " + r.stderr.decode(errors="ignore")[:300])
    return out.read_bytes()


# ---------- 3. встроенный конвертер ----------
class Writer:
    """Простая вёрстка: страницы, строки с переносом, таблицы, картинки."""

    def __init__(self, find_font, size=(595, 842), margins=(56, 56, 56, 56)):
        self.doc = pymupdf.open()
        self.files = {k: find_font(k) or find_font("sans") for k in ("serif", "serif-bold", "sans", "sans-bold")}
        self.fonts = {k: pymupdf.Font(fontfile=f) for k, f in self.files.items()}
        self.W, self.H = size
        self.ml, self.mt, self.mr, self.mb = margins
        self.page = None
        self.y = 0

    def new_page(self):
        self.page = self.doc.new_page(width=self.W, height=self.H)
        for k, f in self.files.items():
            self.page.insert_font(fontname=k.replace("-", ""), fontfile=f)
        self.y = self.mt

    def ensure(self, h):
        if self.page is None or self.y + h > self.H - self.mb:
            self.new_page()

    @property
    def width(self):
        return self.W - self.ml - self.mr

    def tl(self, text, kind, size):
        return self.fonts[kind].text_length(text, fontsize=size)

    def lines(self, runs, width):
        """runs: [(текст, kind, size, color)] → строки [[(текст, kind, size, color, ширина)]] с переносом по словам."""
        out, cur, w = [], [], 0.0
        for text, kind, size, color in runs:
            parts = text.replace("\t", "    ").split("\n")
            for pi, part in enumerate(parts):
                if pi:
                    out.append(cur); cur, w = [], 0.0
                for tok in _tokens(part):
                    tw = self.tl(tok, kind, size)
                    if w + tw > width and cur and tok.strip():
                        out.append(cur); cur, w = [], 0.0
                        if not tok.strip():
                            continue
                    while tw > width and len(tok) > 1:  # слово длиннее строки — режем
                        n = max(1, int(len(tok) * width / tw) - 1)
                        cur.append((tok[:n], kind, size, color, self.tl(tok[:n], kind, size)))
                        out.append(cur); cur, w = [], 0.0
                        tok = tok[n:]; tw = self.tl(tok, kind, size)
                    cur.append((tok, kind, size, color, tw)); w += tw
        out.append(cur)
        return [ln for ln in out]

    def draw_line(self, page, x, base, line, align, width):
        while line and not line[-1][0].strip():
            line = line[:-1]
        lw = sum(p[4] for p in line)
        if align == "center":
            x += (width - lw) / 2
        elif align == "right":
            x += width - lw
        for text, kind, size, color, tw in line:
            if text.strip():
                page.insert_text((x, base), text, fontsize=size, fontname=kind.replace("-", ""), color=color)
            x += tw

    def paragraph(self, runs, align="left", before=0, after=6, indent=0, line_k=1.2):
        runs = [r for r in runs if r[0]]
        if not runs:
            self.ensure(12)
            self.y += 12 * line_k + after
            return
        self.y += before
        for ln in self.lines(runs, self.width - indent):
            size = max([p[2] for p in ln] or [runs[0][2]])
            h = size * line_k
            self.ensure(h)
            self.draw_line(self.page, self.ml + indent, self.y + size * 0.95, ln, align, self.width - indent)
            self.y += h
        self.y += after

    def image(self, data, w, h):
        k = min(1.0, self.width / w, (self.H - self.mt - self.mb) / h) if w and h else 1
        w, h = w * k, h * k
        self.ensure(h)
        try:
            self.page.insert_image(pymupdf.Rect(self.ml, self.y, self.ml + w, self.y + h), stream=data)
        except Exception:  # формат картинки, который не разобрать (emf/wmf) — пропускаем
            pass
        self.y += h + 4

    def table(self, rows, widths=None, size=9.5, bold_first=False):
        """rows: [[(runs, align)]] ; рисует сетку с переносом текста в ячейках и переносом таблицы на новую страницу."""
        if not rows:
            return
        ncol = max(len(r) for r in rows)
        total = self.width
        if not widths or len(widths) != ncol or not sum(widths):
            widths = [1] * ncol
        s = sum(widths)
        widths = [total * w / s for w in widths]
        pad = 3
        for ri, row in enumerate(rows):
            cells = []
            for ci in range(ncol):
                runs, align = row[ci] if ci < len(row) else ([], "left")
                if bold_first and ri == 0:
                    runs = [(t, k if k.endswith("-bold") else k + "-bold", sz, c) for t, k, sz, c in runs]
                lns = self.lines(runs, max(widths[ci] - 2 * pad, 8)) if runs else []
                hh = sum(max([p[2] for p in ln] or [size]) * 1.2 for ln in lns) or size * 1.2
                cells.append((lns, align, hh))
            rh = max(c[2] for c in cells) + 2 * pad
            if rh > self.H - self.mt - self.mb:
                rh = self.H - self.mt - self.mb
            self.ensure(rh)
            x = self.ml
            for ci, (lns, align, _) in enumerate(cells):
                self.page.draw_rect(pymupdf.Rect(x, self.y, x + widths[ci], self.y + rh), color=(0, 0, 0), width=0.5)
                yy = self.y + pad
                for ln in lns:
                    sz = max([p[2] for p in ln] or [size])
                    if yy + sz * 1.2 > self.y + rh:
                        break
                    self.draw_line(self.page, x + pad, yy + sz * 0.95, ln, align, widths[ci] - 2 * pad)
                    yy += sz * 1.2
                x += widths[ci]
            self.y += rh
        self.y += 6

    def result(self):
        if self.page is None:
            self.new_page()
        return self.doc.tobytes(garbage=3, deflate=True)


def _tokens(s):
    out, cur = [], ""
    for ch in s:
        if ch == " ":
            if cur:
                out.append(cur); cur = ""
            out.append(" ")
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def _rgb(c):
    try:
        if c is None:
            return (0, 0, 0)
        s = str(c)[-6:]
        return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, TypeError):
        return (0, 0, 0)


def _family(name):
    n = (name or "").lower()
    return "sans" if any(k in n for k in ("arial", "calibri", "helvet", "verdana", "tahoma", "segoe", "sans", "roboto")) else "serif"


# --- Word ---
def _docx(data, find_font):
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(io.BytesIO(data))
    sec = d.sections[0] if d.sections else None
    pt = lambda v, dflt: (v.pt if v is not None else dflt)  # noqa: E731
    size = (pt(sec.page_width, 595), pt(sec.page_height, 842)) if sec else (595, 842)
    margins = (pt(sec.left_margin, 56), pt(sec.top_margin, 56), pt(sec.right_margin, 56), pt(sec.bottom_margin, 56)) if sec else (56,) * 4
    w = Writer(find_font, size, margins)
    st_font = d.styles["Normal"].font if "Normal" in [s.name for s in d.styles] else None
    base_size = (st_font.size.pt if st_font is not None and st_font.size else 11)
    base_fam = _family(st_font.name if st_font is not None else "Times New Roman")
    num = {}

    def runs_of(p, bold_all=False, size_dflt=None):
        out = []
        style_font = p.style.font if p.style is not None else None
        for r in p.runs:
            fam = _family(r.font.name or (style_font.name if style_font is not None else None) or base_fam)
            b = bool(r.bold if r.bold is not None else (style_font.bold if style_font is not None and style_font.bold else bold_all))
            sz = r.font.size.pt if r.font.size else (style_font.size.pt if style_font is not None and style_font.size else (size_dflt or base_size))
            col = _rgb(r.font.color.rgb) if r.font.color is not None and r.font.color.type is not None and r.font.color.rgb is not None else (0, 0, 0)
            out.append((r.text, fam + ("-bold" if b else ""), sz, col))
        return out

    def pics_of(p):
        out = []
        for blip in p._p.iter(qn("a:blip")):
            rid = blip.get(qn("r:embed"))
            part = p.part.related_parts.get(rid) if rid else None
            if part is None:
                continue
            ext = blip.getparent().getparent().getparent().find(".//" + qn("a:ext"))
            ew = int(ext.get("cx")) / EMU if ext is not None else 200
            eh = int(ext.get("cy")) / EMU if ext is not None else 150
            out.append((part.blob, ew, eh))
        return out

    def para(p):
        name = (p.style.name if p.style is not None else "") or ""
        al = {0: "left", 1: "center", 2: "right", 3: "left"}.get(p.alignment if p.alignment is not None else
                                                                 (p.style.paragraph_format.alignment if p.style is not None else None), "left")
        pf = p.paragraph_format
        before = pf.space_before.pt if pf.space_before is not None else 0
        after = pf.space_after.pt if pf.space_after is not None else 6
        indent = pf.left_indent.pt if pf.left_indent is not None else 0
        head = name.lower().startswith(("heading", "заголовок", "title"))
        lvl = next((int(c) for c in name if c.isdigit()), 1)
        size = {1: 16, 2: 14, 3: 13}.get(lvl, 12) if head else None
        runs = runs_of(p, bold_all=head, size_dflt=size)
        numpr = p._p.find(".//" + qn("w:numPr"))
        if numpr is not None or "list" in name.lower():
            nid = numpr.find(qn("w:numId")).get(qn("w:val")) if numpr is not None and numpr.find(qn("w:numId")) is not None else "b"
            fmt = "decimal" if "number" in name.lower() else _num_format(d, nid)
            nid = nid if numpr is not None else name
            num[nid] = num.get(nid, 0) + 1
            mark = f"{num[nid]}. " if fmt == "decimal" else "• "
            sz = runs[0][2] if runs else base_size
            runs = [(mark, base_fam, sz, (0, 0, 0))] + runs
            indent = max(indent, 18)
        for blob, ew, eh in pics_of(p):
            w.image(blob, ew, eh)
        if p.text.strip() or not pics_of(p):
            w.paragraph(runs, al, before, after, indent)

    def table(t):
        rows = []
        for r in t.rows:
            row = []
            seen = set()
            for c in r.cells:
                if id(c._tc) in seen:  # объединённая ячейка повторяется — показываем один раз
                    row.append(([], "left")); continue
                seen.add(id(c._tc))
                runs = []
                for k, p in enumerate(c.paragraphs):
                    rr = runs_of(p, size_dflt=min(base_size, 10))
                    if k and rr:
                        rr[0] = ("\n" + rr[0][0],) + rr[0][1:]
                    runs += rr
                al = {1: "center", 2: "right"}.get(c.paragraphs[0].alignment if c.paragraphs else None, "left")
                row.append((runs, al))
            rows.append(row)
        widths = []
        try:
            widths = [col.width.pt if col.width else 0 for col in t.columns]
        except Exception:
            widths = []
        w.table(rows, widths if all(widths) else None)

    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for el in d.element.body.iterchildren():
        if el.tag == qn("w:p"):
            para(Paragraph(el, d))
        elif el.tag == qn("w:tbl"):
            table(Table(el, d))
    return w.result()


def _num_format(d, nid):
    try:
        from docx.oxml.ns import qn
        numbering = d.part.numbering_part.element
        for n in numbering.findall(qn("w:num")):
            if n.get(qn("w:numId")) == nid:
                aid = n.find(qn("w:abstractNumId")).get(qn("w:val"))
                for a in numbering.findall(qn("w:abstractNum")):
                    if a.get(qn("w:abstractNumId")) == aid:
                        f = a.find(".//" + qn("w:numFmt"))
                        return f.get(qn("w:val")) if f is not None else "bullet"
    except Exception:
        pass
    return "bullet"


# --- Excel ---
def _xlsx(data, find_font):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    w = None
    for ws in wb.worksheets:
        rows = [r for r in ws.iter_rows()]
        cells = [[c for c in r] for r in rows]
        # пустые хвосты справа и снизу не печатаем
        maxc = max((max((i for i, c in enumerate(r) if c.value not in (None, "")), default=-1) for r in cells), default=-1) + 1
        cells = [r[:maxc] for r in cells]
        while cells and all(c.value in (None, "") for c in cells[-1]):
            cells.pop()
        if not cells or not maxc:
            continue
        from openpyxl.utils import get_column_letter
        widths = [(ws.column_dimensions[get_column_letter(i + 1)].width or 10) for i in range(maxc)]
        land = sum(widths) * 5.5 > 595 - 72
        if w is None:
            w = Writer(find_font, (842, 595) if land else (595, 842), (36, 36, 36, 36))
        w.new_page()
        w.paragraph([(ws.title, "sans-bold", 12, (0, 0, 0))], after=6)
        rows_out = []
        for r in cells:
            row = []
            for c in r:
                v = c.value
                t = "" if v is None else (f"{v:,.2f}".replace(",", " ").rstrip("0").rstrip(".") if isinstance(v, float)
                                          else (v.strftime("%d.%m.%Y") if hasattr(v, "strftime") else str(v)))
                b = bool(c.font is not None and c.font.b)
                al = (c.alignment.horizontal if c.alignment is not None else None) or ("right" if isinstance(v, (int, float)) else "left")
                row.append(([(t, "sans-bold" if b else "sans", 9, (0, 0, 0))], {"center": "center", "right": "right"}.get(al, "left")))
            rows_out.append(row)
        w.table(rows_out, widths)
    if w is None:
        w = Writer(find_font)
    return w.result()


# --- PowerPoint ---
def _pptx(data, find_font):
    from pptx import Presentation
    from pptx.util import Emu
    prs = Presentation(io.BytesIO(data))
    W, H = Emu(prs.slide_width).pt, Emu(prs.slide_height).pt
    w = Writer(find_font, (W, H), (0, 0, 0, 0))
    for slide in prs.slides:
        w.new_page()
        for sh in slide.shapes:
            x, y = (Emu(sh.left).pt if sh.left is not None else 0), (Emu(sh.top).pt if sh.top is not None else 0)
            sw, shh = (Emu(sh.width).pt if sh.width is not None else W), (Emu(sh.height).pt if sh.height is not None else 40)
            if sh.shape_type == 13 and hasattr(sh, "image"):  # картинка
                try:
                    w.page.insert_image(pymupdf.Rect(x, y, x + sw, y + shh), stream=sh.image.blob)
                except Exception:
                    pass
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                sub = Writer.__new__(Writer)
                sub.__dict__.update(w.__dict__)
                sub.ml, sub.W, sub.mt, sub.y = x, x + sw, y, y
                sub.mr, sub.mb = 0, 0
                rows = [[([(c.text, "sans", 10, (0, 0, 0))], "left") for c in r.cells] for r in sh.table.rows]
                sub.table(rows)
                continue
            if not getattr(sh, "has_text_frame", False) or not sh.has_text_frame:
                continue
            yy = y + 4
            for p in sh.text_frame.paragraphs:
                runs = []
                for r in p.runs:
                    sz = r.font.size.pt if r.font.size else (28 if "title" in (sh.name or "").lower() else 18)
                    col = (0, 0, 0)
                    try:
                        if r.font.color is not None and r.font.color.type is not None:
                            col = _rgb(r.font.color.rgb)
                    except Exception:
                        pass
                    runs.append((r.text, _family(r.font.name) + ("-bold" if r.font.bold else ""), sz, col))
                if not runs:
                    yy += 12
                    continue
                al = {2: "center", 3: "right"}.get(int(p.alignment) if p.alignment is not None else 1, "left")
                for ln in w.lines(runs, max(sw - 8, 20)):
                    sz = max([q[2] for q in ln] or [18])
                    if yy + sz > y + shh + sz * 2 or yy + sz > H:
                        break
                    w.draw_line(w.page, x + 4, yy + sz * 0.95, ln, al, sw - 8)
                    yy += sz * 1.2
    return w.result()


# --- текст и CSV ---
def _txt(data, find_font):
    w = Writer(find_font)
    text = _decode(data)
    for line in text.splitlines() or [""]:
        w.paragraph([(line, "serif", 11, (0, 0, 0))], after=2)
    return w.result()


def _csv(data, find_font):
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    ncol = max((len(r) for r in rows), default=1)
    w = Writer(find_font, (842, 595) if ncol > 6 else (595, 842), (36, 36, 36, 36))
    w.table([[([(c, "sans", 9, (0, 0, 0))], "left") for c in r] for r in rows], bold_first=True)
    return w.result()


def _decode(data):
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def builtin(data, ext, find_font):
    f = {".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx, ".txt": _txt, ".csv": _csv}[ext]
    try:
        return f(data, find_font)
    except Exception as e:
        raise OfficeError(f"Не удалось прочитать файл: {e}") from e


# ---------- выбор способа ----------
def available(soffice):
    """Чем будем конвертировать — для подсказки в программе."""
    if any(ms_office(k) for k in PROGID):
        return "Microsoft Office"
    if soffice:
        return "LibreOffice"
    return "встроенный конвертер"


def convert(data, ext, soffice, find_font):
    """Байты файла Office → (байты PDF, чем сконвертировано)."""
    ext = ext.lower()
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("input" + ext)
        src.write_bytes(data)
        if ext in KIND and ms_office(KIND[ext]):
            try:
                return via_ms_office(src, ext, tmp), "Microsoft Office"
            except (OfficeError, subprocess.TimeoutExpired, OSError) as e:
                errors.append(str(e))
        if soffice:
            try:
                return via_soffice(soffice, src, tmp), "LibreOffice"
            except (OfficeError, subprocess.TimeoutExpired, OSError) as e:
                errors.append(str(e))
    if ext in BUILTIN:
        return builtin(data, ext, find_font), "встроенный конвертер"
    raise OfficeError(f"Формат {ext} без Microsoft Office или LibreOffice не открыть. "
                      "Сохраните файл как .docx / .xlsx / .pptx — их программа конвертирует сама." +
                      (" (" + "; ".join(errors)[:200] + ")" if errors else ""))

