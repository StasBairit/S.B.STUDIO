"""Самопроверка установленной программы: SBStudio --selftest

Работает без показа окна. Системные окна «Открыть/Сохранить» подменяются — возвращают заранее
заданные пути во временной папке. Печать не запускает внешнюю программу. Пользовательские файлы
не трогаются. Результат — в консоли и в журнале; код выхода 0 = всё в порядке.
"""
import logging
import os
import shutil
import sys
import tempfile
import time
import html
import zipfile
from pathlib import Path

import pdfcore as pymupdf

import desktop
import server

results = []


def check(name, ok, extra=""):
    results.append((name, bool(ok)))
    line = ("OK   " if ok else "FAIL ") + name + (f"  [{extra}]" if extra not in ("", None) else "")
    print(line, flush=True)
    (logging.info if ok else logging.error)("selftest: %s", line)


def make_files(tmp):
    font = str(server.BASE / "fonts" / "LiberationSerif-Regular.ttf")
    src = tmp / "исходный договор.pdf"
    d = pymupdf.open()
    for k in range(2):
        p = d.new_page()
        p.insert_font(fontname="F", fontfile=font)
        p.insert_text((72, 100), f"Договор поставки № {k + 1}", fontsize=16, fontname="F")
    d.save(src)
    # «скан»: та же страница, но картинкой
    scan = tmp / "скан.pdf"
    t = pymupdf.open()
    tp = t.new_page()
    tp.insert_font(fontname="F", fontfile=font)
    tp.insert_font(fontname="B", fontfile=str(server.BASE / "fonts" / "LiberationSerif-Bold.ttf"))
    # шапка как в настоящем КП: мелкие реквизиты по краям, крупное жирное название по центру
    tp.insert_text((62, 55), "КЫРГЫЗСКАЯ РЕСПУБЛИКА", fontsize=10, fontname="F")
    tp.insert_text((440, 55), "КЫРГЫЗ РЕСПУБЛИКАСЫ", fontsize=10, fontname="F")
    for x, cap in ((70, "Наименование организации:"), (450, "Мекемени аталышы:")):
        tp.insert_text((x, 70), cap, fontsize=10, fontname="F")
        tp.insert_text((x + 16, 85), "ОсОО", fontsize=10, fontname="F")
        tp.insert_text((x + 43, 85), "«Компсервис»", fontsize=10, fontname="B")
    tp.insert_text((268, 72), "ОсОО", fontsize=21, fontname="B")
    tp.insert_text((244, 98), "«Компсервис»", fontsize=21, fontname="B")
    tp.draw_rect(pymupdf.Rect(90, 111, 530, 113), color=(0, 0, 0), fill=(0, 0, 0))
    tp.insert_text((72, 160), "Договор поставки 360 SFF", fontsize=20, fontname="F")
    s = pymupdf.open()
    sp = s.new_page()
    sp.insert_image(sp.rect, stream=tp.get_pixmap(dpi=200).tobytes("png"))
    s.save(scan)
    return src, scan


def run(window, tmp, src, scan):
    plan = {"open": [str(src), str(scan)], "save": [str(tmp / "копия.pdf"), str(tmp / "экспорт.docx"), str(tmp / "экспорт.xlsx"),
                                                str(tmp / "экспорт.pptx")]}
    calls = []
    desktop.Api.open_dialog = lambda self: (calls.append("open"), plan["open"].pop(0))[1]
    desktop.Api.save_dialog = lambda self, name, t: (calls.append("save"), plan["save"].pop(0))[1]
    real_popen = server.subprocess.Popen
    real_startfile = getattr(server.os, "startfile", None)

    def js(code, wait=0.0):
        r = window.evaluate_js(code)
        if wait:
            time.sleep(wait)
        return r

    def wait_for(code, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            v = js(code)
            if v:
                return v
            time.sleep(0.3)
        return js(code)

    def edit_text(find, new, timeout=90):
        """Правка текста так же, как это делает человек: режим «Правка текста» (E), двойной щелчок
        по строке, новый текст, Enter. Результат проверяется по тексту страницы на сервере."""
        t0 = time.time()
        js("window.__lines=null; cancelEdit(); setTool('edittext');"
           "getLines(0).then(r => { window.__lines = r.items.map(i => i.text); })")
        lines = wait_for("window.__lines", timeout) or []
        t_lines = time.time() - t0
        exact = find.startswith("=")
        k = next((n for n, t in enumerate(lines) if (t.strip() == find[1:] if exact else find in t)), None)
        if k is None:
            return False, "строка не найдена: " + " | ".join(lines)[:120]
        sel = f'.page-wrap[data-page="0"] .span[data-k="{k}"]'
        js("loadPage(0)")  # окно самопроверки скрыто — страницы сами не подгружаются
        if not wait_for(f"Boolean(document.querySelector({sel!r}))", 20):
            return False, "строки нет на странице: " + str(js("JSON.stringify([state.tool, state.doc && state.doc.name, "
                                                             "document.querySelectorAll('.span').length, "
                                                             "document.querySelectorAll('.page-wrap').length, "
                                                             "[...document.querySelectorAll('.page-wrap')].map(w => w.dataset.page + ':' + w.dataset.ver).join(',')])"))
        js(f"document.querySelector({sel!r}).dispatchEvent(new MouseEvent('dblclick', {{bubbles: true, cancelable: true, view: window}}))")
        if not wait_for("Boolean(document.querySelector('textarea.editor'))", 20):
            return False, "поле правки не открылось"
        js(f"(() => {{ const ta = document.querySelector('textarea.editor'); ta.value = {new!r};"
           "ta.dispatchEvent(new Event('input', {bubbles: true}));"
           "ta.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true})); })()")
        t1 = time.time()
        wait_for("!document.querySelector('.page.busy') && !document.querySelector('textarea.editor')", timeout)
        t_edit = time.time() - t1
        js("window.__w=null; fetch(`/api/${state.doc.id}/words/0`).then(r=>r.json()).then(v=>window.__w=v)")
        w = wait_for("window.__w", timeout) or {}
        text = " | ".join(i.get("text", "") for i in w.get("items", []))
        js("setTool('select'); window.__w=null; window.__lines=null")
        return new in text, f"строки {t_lines:.1f} с, правка {t_edit:.1f} с · " + text[:100]

    try:
        window.events.loaded.wait(60)
        wait_for("Boolean(window.pywebview && window.pywebview.api && window.pywebview.api.open_dialog)", 30)
        check("окно и мост к программе", js("Boolean(window.pywebview && window.pywebview.api)"))
        js("fetch('/api/env').then(r=>r.json()).then(v=>window.__env=v)")
        env = wait_for("window.__env") or {}
        check("распознавание текста (Tesseract)", env.get("ocr"), env.get("ocrLang"))
        check("Word, Excel, PowerPoint → PDF", env.get("office"), env.get("officeVia"))
        try:  # сам конвертер на этой системе: Word-файл с русским текстом и таблицей
            import io as _io
            import office2pdf
            from docx import Document
            dd = Document()
            dd.add_paragraph("Коммерческое предложение")
            dd.add_table(rows=1, cols=2).cell(0, 1).text = "9400"
            bb = _io.BytesIO()
            dd.save(bb)
            t0 = time.time()
            pdf, via = office2pdf.convert(bb.getvalue(), ".docx", server.find_soffice(), server.find_font)
            txt = " ".join(pymupdf.open(stream=pdf, filetype="pdf")[0].get_text().split())
            check("Word → PDF конвертируется", "Коммерческое предложение" in txt and "9400" in txt,
                  f"{via}, {time.time() - t0:.1f} с")
        except Exception as e:
            check("Word → PDF конвертируется", False, repr(e)[:200])
        if sys.platform.startswith("win"):  # скрипт для Microsoft Office: PowerShell его разбирает без ошибок
            try:
                import subprocess as sp
                ps = tmp / "conv.ps1"
                ps.write_text(office2pdf.PS, encoding="utf-8-sig")
                r = sp.run(["powershell", "-NoProfile", "-Command",
                            f"$e=$null; [System.Management.Automation.Language.Parser]::ParseFile('{ps}',[ref]$null,[ref]$e)"
                            " | Out-Null; $e.Count"], capture_output=True, timeout=60, **office2pdf.NO_WINDOW)
                check("скрипт Microsoft Office (Word/Excel/PowerPoint)", r.stdout.decode(errors="ignore").strip() == "0",
                      ("Office установлен" if any(office2pdf.ms_office(k) for k in office2pdf.PROGID) else "Office не установлен")
                      + " · " + r.stdout.decode(errors="ignore").strip()[:80])
            except Exception as e:
                check("скрипт Microsoft Office (Word/Excel/PowerPoint)", False, repr(e)[:200])

        js("openDialog()")
        check("Открыть файл", wait_for(f"state.doc && state.doc.name === {src.name!r}"), js("state.doc && state.doc.name"))
        check("отрисовка страницы", wait_for("document.querySelectorAll('.page img, .page canvas').length > 0"))
        ok, info = edit_text("Договор поставки", "Договор поставки № 77 изменён")
        check("правка текста в обычном PDF", ok, info)
        # выделение текста → системное «копировать»: событие copy должно забрать выделенный текст
        js("window.__cp=null; document.addEventListener('copy', e => { window.__cp = e.defaultPrevented ? 'ok' : 'no'; }, {once: true});"
           "selectAllText().then(() => { syncDomSel(); window.__cpx = document.execCommand('copy'); })")
        cp = wait_for("window.__cp", 10)
        check("копирование выделенного текста", cp == "ok" or bool(js("selText().length > 0 && String(window.getSelection()).length > 0")),
              f"событие copy: {cp}, execCommand: {js('window.__cpx')}")
        js("clearSel()")
        js("api(`/api/${state.doc.id}/annot`, {json:{page:0,type:'rect',bbox:[300,300,400,350]}}).then(apply)")
        check("правка отмечена как несохранённая", wait_for("state.dirty === true") and desktop.DIRTY["v"])

        js("fetch('/api/autosave',{method:'POST'}).then(r=>r.json()).then(v=>window.__as=v)")
        wait_for("window.__as")
        drafts = list(server.REC_DIR.glob("*.pdf")) if server.REC_DIR else []
        check("автосохранение черновика", len(drafts) == 1)

        before = src.stat().st_mtime_ns
        js("save()")
        wait_for("state.dirty === false")
        check("Сохранить в тот же файл", src.stat().st_mtime_ns != before and len(list(pymupdf.open(src)[0].annots())) == 1)
        check("черновик удалён после сохранения", not list(server.REC_DIR.glob("*.pdf")))

        js("saveAs()")
        check("Сохранить как", wait_for("state.doc.name === 'копия.pdf'") and (tmp / "копия.pdf").exists())
        for fmt, label, part in (("docx", "Word", "word/document.xml"), ("xlsx", "Excel", "xl/worksheets/sheet1.xml"),
                                 ("pptx", "PowerPoint", "ppt/slides/slide1.xml")):
            js(f"exportOffice('{fmt}')")
            dx = tmp / f"экспорт.{fmt}"
            end = time.time() + 60
            while time.time() < end and not dx.exists():
                time.sleep(0.5)
            time.sleep(0.5)
            ok = False
            try:
                ok = zipfile.is_zipfile(dx) and "Договор" in html.unescape(zipfile.ZipFile(dx).read(part).decode())
            except Exception:
                pass
            check(f"Экспорт в {label}", ok)

        class FakePopen:
            def __init__(self, args, *a, **k):
                calls.append("print")
        server.subprocess.Popen = FakePopen
        if real_startfile:
            server.os.startfile = lambda p: calls.append("print")
        js("printDoc()")
        check("окно печати открывается", wait_for(
            "document.querySelector('#dlg').open && (document.querySelector('#dlg h3') || {}).textContent === 'Печать'", 20))
        js("document.querySelector('#dlg').close()")
        js("api(`/api/${state.doc.id}/print`, {json: {}})")  # «Системная печать…»
        end = time.time() + 15
        while time.time() < end and "print" not in calls:
            time.sleep(0.3)
        check("системная печать", "print" in calls)
        server.subprocess.Popen = real_popen
        if real_startfile:
            server.os.startfile = real_startfile

        js("openDialog()")
        check("Открыть скан", wait_for(f"state.doc && state.doc.name === {scan.name!r}"))
        check("второй документ — во вкладке, первый не закрыт", wait_for("state.tabs.length === 2"), js("state.tabs.length"))
        js("switchTab(state.tabs[0].id)")
        check("переключение вкладок", wait_for(f"state.doc.name === 'копия.pdf' || state.doc.name === {src.name!r}")
              and wait_for("document.querySelectorAll('.page-wrap').length === state.doc.pages.length"), js("state.doc.name"))
        js("switchTab(state.tabs[1].id)")
        wait_for(f"state.doc.name === {scan.name!r}")
        if env.get("ocr"):
            js("window.__w=null; fetch(`/api/${state.doc.id}/words/0`).then(r=>r.json()).then(v=>window.__w=v)")
            w = wait_for("window.__w", 90) or {}
            text = " ".join(i.get("text", "") for i in w.get("items", []))
            ok = "Договор" in text and "360" in text
            diag = ""
            if not ok:
                try:
                    import subprocess as sp
                    d = pymupdf.open(scan)
                    src = server._tess_input(d[0].get_pixmap(dpi=300, ocr=True).tobytes("png"))
                    r = sp.run([server.TESSERACT, src, "stdout", "-l", server.OCR_LANG, "--psm", "3"],
                               capture_output=True, env=server._tess_env(server.TESSERACT), timeout=120)
                    diag = f"rc={r.returncode} out={r.stdout[:120]!r} err={r.stderr[-400:]!r}"
                except Exception as e:
                    diag = repr(e)
            check("распознан текст скана", ok, text[:80] or (str(w)[:200] + " " + diag))
            ok, info = edit_text("Договор", "Договор поставки 999 ПРАВКА")
            check("правка текста на скане", ok, info)
            # крупное название по центру шапки, между двумя мелкими строками на той же высоте
            ok, info = edit_text("=«Компсервис»", "«Компсервис ПРАВКА»")
            check("правка крупного текста по центру шапки скана", ok, info)
            # строка, которую распознавание страницы пропустило: двойной щелчок распознаёт её по месту
            js("window.__r=null; fetch(`/api/${state.doc.id}/ocr-at`, {method:'POST', headers:{'Content-Type':'application/json'},"
               "body: JSON.stringify({page:0, x:290, y:64})}).then(r=>r.json()).then(v=>window.__r=v)")
            r = wait_for("window.__r", 60) or {}
            got = (r.get("item") or {}).get("text", "")
            check("распознавание строки по щелчку (пропущенный текст)", got.replace(" ", "").upper() == "ОСОО", got or str(r)[:120])

        # файл Word открывается обычным «Открыть» (как двойной щелчок по .docx) — сразу во вкладке как PDF
        try:
            from docx import Document
            wd = Document()
            wd.add_paragraph("Отчёт из Word для вкладки")
            wpath = tmp / "отчёт.docx"
            wd.save(wpath)
            js(f"openPath({str(wpath)!r})")
            ok = wait_for("state.doc && state.doc.name === 'отчёт.pdf'", 90)
            js("window.__w=null; fetch(`/api/${state.doc.id}/words/0`).then(r=>r.json()).then(v=>window.__w=v)")
            w = wait_for("window.__w", 30) or {}
            txt = " ".join(i.get("text", "") for i in w.get("items", []))
            check("Word (.docx) открывается через «Открыть»", ok and "Отчёт" in txt and "вкладки" in txt, txt[:60] or js("document.querySelector('#toast').textContent"))
        except Exception as e:
            check("Word (.docx) открывается через «Открыть»", False, repr(e)[:200])

        # восстановление после сбоя: подкладываем черновик «упавшего» запуска
        fake = tmp / "crash"
        fake.mkdir()
        shutil.copy(src, fake / "x.pdf")
        server.RECOVERED[:] = [{"key": "crash/x", "name": "договор после сбоя.pdf", "path": None,
                                "time": time.time(), "file": fake / "x.pdf"}]
        js("api('/api/recover', {json:{key:'crash/x'}}).then(loadDoc).then(()=>setDirty(true))")
        check("восстановление черновика", wait_for("state.doc && state.doc.name === 'договор после сбоя.pdf'")
              and not (fake / "x.pdf").exists())

        # печать: список принтеров системы и отправка задания
        import printing
        try:
            prs = printing.list_printers()
            check("список принтеров системы", isinstance(prs, list), f"{len(prs)} шт.")
        except Exception as e:
            check("список принтеров системы", False, repr(e))
        if sys.platform.startswith("win"):
            vp = next((p["name"] for p in prs if p["name"] == "Microsoft Print to PDF"), None)
            if vp:
                out = tmp / "printed.pdf"
                try:
                    r = printing.print_pdf(Path(src).read_bytes(), vp, copies=1, title="selftest", output=str(out))
                    deadline = time.time() + 60
                    while time.time() < deadline and not (out.exists() and out.stat().st_size > 1000):
                        time.sleep(0.5)
                    ok = out.exists() and out.read_bytes()[:5] == b"%PDF-"
                    check("печать на принтер (Microsoft Print to PDF)", ok, f"{r} {out.stat().st_size if out.exists() else 0} байт")
                except Exception as e:
                    check("печать на принтер (Microsoft Print to PDF)", False, repr(e))
        else:
            # подменяем команду lp: проверяем, что задание уходит с нужными параметрами, не печатая на настоящий принтер
            fake = tmp / "fakebin"
            fake.mkdir(exist_ok=True)
            (fake / "lp").write_text('#!/bin/sh\necho "$@" > "$(dirname "$0")/args.txt"\necho "request id is test-1"\n')
            (fake / "lp").chmod(0o755)
            old = os.environ.get("PATH", "")
            os.environ["PATH"] = f"{fake}{os.pathsep}{old}"
            try:
                printing.print_pdf(Path(src).read_bytes(), "Тестовый_принтер", pages=[0, 2], copies=2)
                a = (fake / "args.txt").read_text()
                check("печать на принтер (задание CUPS)", "-d Тестовый_принтер" in a and "-n 2" in a and "-P 1,3" in a, a.strip())
            except Exception as e:
                check("печать на принтер (задание CUPS)", False, repr(e))
            finally:
                os.environ["PATH"] = old

        n0 = len(desktop.ASKED_CLOSE)
        t0 = time.time()
        closed = desktop.on_closing()
        check("закрытие с изменениями спрашивает (без зависания)",
              closed is False and len(desktop.ASKED_CLOSE) > n0 and time.time() - t0 < 1
              and wait_for("document.querySelector('#dlg') && document.querySelector('#dlg').open", 10),
              f"{time.time() - t0:.2f} с")
        js("document.querySelector('#dlg').close()")

        import urllib.error
        import urllib.request
        port = int(js("location.port"))
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/env", timeout=5)
            check("чужие запросы без ключа отклоняются", False)
        except urllib.error.HTTPError as e:
            check("чужие запросы без ключа отклоняются", e.code == 403, e.code)
        errs = js("JSON.stringify(window.__errs || [])")
        check("нет ошибок в интерфейсе", errs in ("[]", None), errs)
    except Exception as e:  # noqa
        logging.exception("selftest")
        check("исключение в самопроверке", False, repr(e))
    finally:
        # закрытие так же, как после «Закрыть без сохранения»: окно должно закрыться, программа — завершиться
        desktop.DIRTY["v"] = True
        desktop.Api().close_app()


def run_all():
    tmp = Path(tempfile.mkdtemp(prefix="sb-studio-selftest-"))
    print(f"S.B.STUDIO {server.VERSION} — самопроверка", flush=True)
    try:
        src, scan = make_files(tmp)
        desktop.main(on_start=lambda: run(desktop.window, tmp, src, scan))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    fails = [n for n, ok in results if not ok]
    print(("ГОТОВО: все проверки пройдены" if results and not fails else f"ОШИБКИ: {fails}"), flush=True)
    print(f"Журнал: {desktop.LOG_FILE}", flush=True)
    return 1 if fails or not results else 0
