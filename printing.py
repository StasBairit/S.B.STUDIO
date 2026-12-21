"""Печать прямо на выбранный принтер (как в Acrobat): список принтеров ОС и отправка задания.

Windows — через GDI (страницы рисует PDFium в разрешении принтера, без сторонних программ).
macOS / Linux — через CUPS (команда lp понимает PDF сама).
"""
import os
import shutil
import subprocess
import sys
import tempfile

IS_WIN = sys.platform.startswith("win")
_NOWIN = {"creationflags": 0x08000000} if IS_WIN else {}  # без мигающего окна консоли


def _cups_env():
    e = dict(os.environ)
    e["LC_ALL"] = e["LANG"] = "C"
    return e


# ---------- список принтеров ----------

def list_printers():
    """[{name, default}] — все принтеры, которые видит система (локальные и сетевые)."""
    if IS_WIN:
        return _win_printers()
    if not shutil.which("lpstat"):
        return []
    try:
        names = subprocess.run(["lpstat", "-e"], capture_output=True, text=True, timeout=15,
                               env=_cups_env()).stdout.split()
        d = subprocess.run(["lpstat", "-d"], capture_output=True, text=True, timeout=15,
                           env=_cups_env()).stdout
    except Exception:
        return []
    default = d.split(":", 1)[1].strip() if ":" in d else ""
    return [{"name": n, "default": n == default} for n in names]


def _win_printers():
    import ctypes
    from ctypes import wintypes
    ws = ctypes.WinDLL("winspool.drv")

    class PRINTER_INFO_4W(ctypes.Structure):
        _fields_ = [("pPrinterName", wintypes.LPWSTR), ("pServerName", wintypes.LPWSTR),
                    ("Attributes", wintypes.DWORD)]

    ws.EnumPrintersW.argtypes = [wintypes.DWORD, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    flags = 0x2 | 0x4  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS (сетевые, подключённые пользователем)
    need, cnt = wintypes.DWORD(0), wintypes.DWORD(0)
    ws.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(need), ctypes.byref(cnt))
    names = []
    if need.value:
        buf = ctypes.create_string_buffer(need.value)
        if ws.EnumPrintersW(flags, None, 4, buf, need, ctypes.byref(need), ctypes.byref(cnt)):
            arr = ctypes.cast(buf, ctypes.POINTER(PRINTER_INFO_4W))
            names = [arr[i].pPrinterName for i in range(cnt.value)]
    size = wintypes.DWORD(0)
    ws.GetDefaultPrinterW(None, ctypes.byref(size))
    default = ""
    if size.value:
        b = ctypes.create_unicode_buffer(size.value)
        if ws.GetDefaultPrinterW(b, ctypes.byref(size)):
            default = b.value
    return [{"name": n, "default": n == default} for n in names]


def printer_properties(name):
    """Открыть системное окно настроек принтера (бумага, двусторонняя печать, цвет)."""
    if IS_WIN:
        subprocess.Popen(["rundll32", "printui.dll,PrintUIEntry", "/e", "/n", name], **_NOWIN)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.Print-Scan-Settings.extension"])
    else:
        for cmd in (["system-config-printer"], ["xdg-open", "http://localhost:631/printers/" + name]):
            if shutil.which(cmd[0]):
                subprocess.Popen(cmd)
                break


# ---------- печать ----------

def print_pdf(data, printer, pages=None, copies=1, fit=True, title="Документ", output=None):
    """Отправить PDF на принтер. pages — номера страниц с 0 (None — все).
    output — только для самопроверки на Windows: файл, в который пишет виртуальный принтер."""
    copies = max(1, min(int(copies or 1), 999))
    if IS_WIN:
        return _win_print(data, printer, pages, copies, fit, title, output)
    if not shutil.which("lp"):
        raise RuntimeError("В системе не установлена служба печати CUPS (команда lp).")
    fd, path = tempfile.mkstemp(prefix="sb-studio-print-", suffix=".pdf")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    cmd = ["lp", "-d", printer, "-n", str(copies), "-t", title]
    if pages:
        cmd += ["-P", ",".join(str(p + 1) for p in sorted(pages))]
    if fit:
        cmd += ["-o", "fit-to-page"]
    cmd.append(path)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=_cups_env())
    finally:
        try:
            os.unlink(path)  # CUPS забирает копию файла при постановке в очередь
        except OSError:
            pass
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or "принтер не принял задание")
    return {"job": r.stdout.strip()}


def _win_print(data, printer, pages, copies, fit, title, output):
    import ctypes
    from ctypes import wintypes
    import pypdfium2 as pdfium

    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateDCW.restype = wintypes.HDC
    gdi.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    gdi.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    for fn in ("StartPage", "EndPage", "EndDoc", "DeleteDC", "AbortDoc"):
        getattr(gdi, fn).argtypes = [wintypes.HDC]

    class DOCINFOW(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_int), ("lpszDocName", wintypes.LPCWSTR), ("lpszOutput", wintypes.LPCWSTR),
                    ("lpszDatatype", wintypes.LPCWSTR), ("fwType", wintypes.DWORD)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    gdi.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(DOCINFOW)]
    gdi.StretchDIBits.argtypes = [wintypes.HDC] + [ctypes.c_int] * 8 + [ctypes.c_void_p, ctypes.c_void_p,
                                                                          wintypes.UINT, wintypes.DWORD]

    hdc = gdi.CreateDCW("WINSPOOL", printer, None, None)
    if not hdc:
        raise RuntimeError(f"Не удалось подключиться к принтеру «{printer}»")
    pdf = pdfium.PdfDocument(data)
    try:
        cap = lambda i: gdi.GetDeviceCaps(hdc, i)  # noqa: E731
        pw, ph = cap(8), cap(10)            # печатная область, точки принтера
        dpx, dpy = cap(88) or 300, cap(90) or 300
        di = DOCINFOW(ctypes.sizeof(DOCINFOW), title, output, None, 0)
        if gdi.StartDocW(hdc, ctypes.byref(di)) <= 0:
            raise RuntimeError("Принтер не принял задание (StartDoc)")
        idx = list(pages) if pages else list(range(len(pdf)))
        sent = 0
        try:
            for _ in range(copies):
                for i in idx:
                    page = pdf[i]
                    w, h = page.get_size()                      # пункты, с учётом поворота страницы
                    rot = 90 if (w > h) != (pw > ph) else 0     # альбомная страница на книжной бумаге — повернуть
                    W, H = (h, w) if rot else (w, h)
                    k = min(pw / (W * dpx / 72), ph / (H * dpy / 72))
                    if not fit:
                        k = min(k, 1.0)                         # «как есть», но не больше листа
                    ow, oh = int(W * dpx / 72 * k), int(H * dpy / 72 * k)
                    rs = min(dpx, 300) / 72 * k                 # растр не больше 300 dpi — быстро и чётко
                    img = page.render(scale=rs, rotation=rot, may_draw_forms=True).to_pil().convert("RGB")
                    bw, bh = img.size
                    stride = (bw * 3 + 3) & ~3
                    bits = img.tobytes("raw", "BGR", stride, -1)  # DIB: снизу вверх, BGR, строки по 4 байта
                    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), bw, bh, 1, 24, 0, len(bits), 0, 0, 0, 0)
                    if gdi.StartPage(hdc) <= 0:
                        raise RuntimeError("Принтер не принял страницу")
                    gdi.StretchDIBits(hdc, (pw - ow) // 2, (ph - oh) // 2, ow, oh, 0, 0, bw, bh,
                                      bits, ctypes.byref(bmi), 0, 0x00CC0020)
                    gdi.EndPage(hdc)
                    sent += 1
        except Exception:
            gdi.AbortDoc(hdc)
            raise
        gdi.EndDoc(hdc)
        return {"pages": sent}
    finally:
        pdf.close()
        gdi.DeleteDC(hdc)
