"""Проверка функций редактора через API сервера (без окна): python tests/api_test.py

Каждая функция вызывается так же, как это делает интерфейс, и проверяется результат в самом PDF.
Код выхода 0 — всё работает.
"""
import base64
import io
import os
import shutil
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.pop("PDFSTUDIO_TOKEN", None)  # браузерный режим: без токена

import pdfcore as pm  # noqa: E402
import server  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

FX = ROOT / "tests" / "fixtures"
FONT = str(ROOT / "fonts" / "LiberationSans-Regular.ttf")
TMP = Path(tempfile.mkdtemp(prefix="sb-studio-api-"))
c = server.app.test_client()
results = []


def check(name, fn):
    try:
        r = fn()
        ok = r is None or r is True
        results.append((name, ok, "" if ok else str(r)))
    except Exception as e:  # noqa: BLE001
        results.append((name, False, f"{type(e).__name__}: {e}"[:300]))
        traceback.print_exc()


def ok(r):
    assert r.status_code == 200, f"HTTP {r.status_code}: {r.get_data(as_text=True)[:200]}"
    return r


def open_pdf(path, pw=None):
    data = {"file": (open(path, "rb"), Path(path).name)}
    if pw:
        data["password"] = pw
    return c.post("/api/open", data=data, content_type="multipart/form-data")


def doc_id(r):
    j = ok(r).get_json()
    return j.get("id") or j.get("docId")


def make_doc():
    d = pm.open()
    for k in range(3):
        p = d.new_page()
        p.insert_font(fontname="F", fontfile=FONT)
        p.insert_text((72, 100), f"Страница {k + 1} тестовый текст", fontsize=14, fontname="F")
    path = TMP / "t3.pdf"
    d.save(path)
    return path


def make_scan():
    img = Image.new("RGB", (1240, 1754), "white")
    ImageDraw.Draw(img).text((150, 200), "Договор поставки оборудования", fill="black",
                             font=ImageFont.truetype(str(ROOT / "fonts" / "LiberationSerif-Regular.ttf"), 48))
    b = io.BytesIO()
    img.save(b, "PDF", resolution=150)
    path = TMP / "scan.pdf"
    path.write_bytes(b.getvalue())
    return path


def main():
    D = doc_id(open_pdf(make_doc()))
    P = lambda u, j: ok(c.post(f"/api/{D}/{u}", json=j))  # noqa: E731
    G = lambda u: ok(c.get(f"/api/{D}/{u}"))  # noqa: E731
    doc = lambda: server.DOCS[D]["doc"]  # noqa: E731
    text = lambda i: doc()[i].get_text()  # noqa: E731

    check("отрисовка страницы", lambda: G("page/0.png").data[:4] == b"\x89PNG")
    check("слова страницы", lambda: len(G("words/0").get_json()["items"]) > 0)
    check("поиск", lambda: len(G("search?q=тестовый").get_json()) == 3)
    check("текст TXT", lambda: "Страница 2" in G("text.txt").get_data(as_text=True))
    check("вставка текста", lambda: P("insert", {"page": 0, "x": 100, "y": 200, "text": "Вставка", "size": 12})
          and "Вставка" in text(0))

    png = io.BytesIO()
    Image.new("RGB", (60, 30), "red").save(png, "PNG")
    b64 = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
    annots = [("note", {"x": 50, "y": 50, "text": "заметка"}), ("highlight", {"bbox": [70, 85, 200, 105]}),
              ("underline", {"bbox": [70, 85, 200, 105]}), ("strike", {"bbox": [70, 85, 200, 105]}),
              ("squiggly", {"bbox": [70, 85, 200, 105]}),
              ("freetext", {"bbox": [100, 300, 300, 340], "text": "поле"}),
              ("ink", {"paths": [[[10, 10], [50, 50], [90, 20]]]}), ("rect", {"bbox": [100, 400, 200, 450]}),
              ("ellipse", {"bbox": [220, 400, 300, 450]}), ("line", {"p1": [10, 500], "p2": [200, 520]}),
              ("arrow", {"p1": [10, 550], "p2": [200, 570]}),
              ("stamp", {"bbox": [300, 600, 400, 650], "png": b64})]
    for t, extra in annots:
        check(f"комментарий: {t}", lambda t=t, extra=extra: P("annot", dict({"type": t, "page": 0}, **extra)) and None)

    def annot_list():
        lst = G("annots/0").get_json()
        return lst.get("annots", lst) if isinstance(lst, dict) else lst

    check("список комментариев", lambda: len(annot_list()) == len(annots))

    def upd_del():
        x = annot_list()[0]["xref"]
        P("annot-update", {"page": 0, "xref": x, "text": "изменено"})
        assert any(a.get("text") == "изменено" for a in annot_list()), "текст не изменился"
        P("annot-delete", {"page": 0, "xref": x})
        assert len(annot_list()) == len(annots) - 1, "не удалился"

    check("правка и удаление комментария", upd_del)
    check("вставка картинки", lambda: P("image", {"page": 1, "bbox": [100, 100, 200, 150], "png": b64})
          and len(doc()[1].get_images()) >= 1)
    check("стереть область", lambda: P("erase", {"page": 1, "bbox": [70, 85, 120, 105]}) and None)
    check("номера страниц", lambda: P("headerfooter", {"footer": {"center": "{n} из {total}"}})
          and "1 из 3" in text(0) and "3 из 3" in text(2))
    check("водяной знак", lambda: P("watermark", {"text": "ЧЕРНОВИК"}) and "ЧЕРНОВИК" in text(0))
    check("скрыть: текст удалён из файла", lambda: P("redact", {"page": 2, "bbox": [60, 80, 400, 110]})
          and "Страница 3" not in text(2))
    check("обрезка", lambda: P("crop", {"pages": [1], "top": 20, "left": 20})
          and doc()[1].cropbox.x0 == 20 and doc()[1].cropbox.y0 == 20)
    check("поворот", lambda: P("page-op", {"op": "rotate", "pages": [0]}) and doc()[0].rotation == 90)
    check("пустая страница", lambda: P("page-op", {"op": "blank", "pages": [2]}) and len(doc()) == 4)
    check("удаление страницы", lambda: P("page-op", {"op": "delete", "pages": [3]}) and len(doc()) == 3)
    check("нельзя удалить все страницы", lambda: c.post(f"/api/{D}/page-op", json={"op": "delete", "pages": [0, 1, 2]})
          .status_code == 400)
    check("перестановка", lambda: P("reorder", {"order": [2, 0, 1]}) and len(doc()) == 3)
    check("отмена", lambda: P("undo", {}) and None)
    check("повтор", lambda: P("redo", {}) and None)
    check("объединение", lambda: ok(c.post(f"/api/{D}/merge", data={"file": (open(FX / "native2.pdf", "rb"), "n.pdf")},
                                          content_type="multipart/form-data")) and len(doc()) > 3)
    check("извлечь страницы", lambda: len(pm.open(stream=P("extract", {"pages": [0, 1]}).data, filetype="pdf")) == 2)
    check("разделить", lambda: len(zipfile.ZipFile(io.BytesIO(P("split", {"every": 2}).data)).namelist()) >= 2)
    check("PDF → PNG", lambda: len(zipfile.ZipFile(io.BytesIO(G("png.zip?dpi=72").data)).namelist()) == len(doc()))
    check("свойства документа", lambda: P("meta", {"title": "Тест", "author": "КС"})
          and G("meta").get_json().get("title") == "Тест")
    check("закладки", lambda: P("toc", {"toc": [[1, "Глава", 1]]}) and len(G("toc").get_json()) == 1)
    check("сжатие", lambda: P("compress", {"level": "high"}) and None)
    for fmt in ("docx", "xlsx", "pptx"):
        check(f"PDF → {fmt}", lambda fmt=fmt: zipfile.is_zipfile(io.BytesIO(G(f"export/{fmt}").data)))

    pw = TMP / "pw.pdf"
    pw.write_bytes(P("export", {"password": "123"}).data)
    check("пароль: без пароля не открыть", lambda: open_pdf(pw).status_code == 401)
    check("пароль: неверный пароль", lambda: open_pdf(pw, "000").status_code == 401)
    check("пароль: с паролем открывается", lambda: open_pdf(pw, "123").status_code == 200)
    check("картинки → PDF", lambda: ok(c.post("/api/images", data={"file": [(io.BytesIO(png.getvalue()), "a.png"),
                                                                            (io.BytesIO(png.getvalue()), "b.png")]},
                                              content_type="multipart/form-data")) and None)
    check("повёрнутый PDF открывается", lambda: ok(open_pdf(FX / "rot_native.pdf")) and None)
    check("битый файл — понятная ошибка", lambda: c.post("/api/open", data={"file": (io.BytesIO(b"not a pdf"), "x.pdf")},
                                                         content_type="multipart/form-data").status_code == 400)

    if server.tesseract_ok():
        S = doc_id(open_pdf(make_scan()))
        check("распознать текст (OCR-слой)", lambda: ok(c.post(f"/api/{S}/ocr-layer", json={})).get_json()["words"] > 0)
        check("после распознавания текст ищется",
              lambda: "оборудования" in pm.open(stream=server.DOCS[S]["doc"].tobytes(), filetype="pdf")[0].get_text())
    else:
        print("Tesseract не найден — проверки распознавания пропущены")
    from docx import Document
    import openpyxl
    from pptx import Presentation

    def office_file(kind):
        bb = io.BytesIO()
        if kind == "docx":
            dd = Document()
            dd.add_paragraph("Привет из Word")
            t = dd.add_table(rows=1, cols=2)
            t.cell(0, 0).text, t.cell(0, 1).text = "Ячейка", "9400"
            dd.save(bb)
        elif kind == "xlsx":
            wb = openpyxl.Workbook()
            wb.active.append(["Привет из Excel", 9400])
            wb.save(bb)
        else:
            pr = Presentation()
            pr.slides.add_slide(pr.slide_layouts[0]).shapes.title.text = "Привет из PowerPoint"
            pr.save(bb)
        bb.seek(0)
        return bb

    def office(kind, expect):
        r = c.post("/api/office", data={"file": (office_file(kind), "a." + kind)}, content_type="multipart/form-data")
        j = ok(r).get_json()
        text = server.DOCS[j["id"]]["doc"][0].get_text()
        assert expect in " ".join(text.split()), text[:200]
        return j.get("via")

    real = server.find_soffice
    server.find_soffice = lambda: None  # без LibreOffice и Microsoft Office — встроенный конвертер
    try:
        check("Word → PDF без Office и LibreOffice", lambda: office("docx", "Привет из Word") and None)
        check("Excel → PDF без Office и LibreOffice", lambda: office("xlsx", "Привет из Excel") and None)
        check("PowerPoint → PDF без Office и LibreOffice", lambda: office("pptx", "Привет из PowerPoint") and None)

        def old_doc():
            r = c.post("/api/office", data={"file": (io.BytesIO(b"x"), "a.doc")}, content_type="multipart/form-data")
            assert r.status_code == 400 and "Не удалось прочитать" in r.get_json()["error"], r.get_data()[:200]
        check("испорченный .doc — понятное сообщение, без падения", old_doc)

        def via_open(name, data, expect):
            r = c.post("/api/open", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
            j = ok(r).get_json()
            assert j.get("converted"), j
            text = " ".join(server.DOCS[j["id"]]["doc"][0].get_text().split())
            assert expect in text, text[:200]
        rtf = (r"{\rtf1\ansi\ansicpg1251{\fonttbl{\f0 Times New Roman;}}\f0 "
               r"\'cf\'f0\'e8\'e2\'e5\'f2 RTF\par \u1052?\u1080?\u1088? \par}").encode("latin-1")
        check("RTF через «Открыть»", lambda: via_open("a.rtf", rtf, "Привет RTF Мир"))
        odt_xml = ('<?xml version="1.0" encoding="UTF-8"?><office:document-content '
                   'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                   'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
                   'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">'
                   '<office:body><office:text><text:h>Заголовок ODT</text:h><text:p>Текст ODT</text:p>'
                   '</office:text></office:body></office:document-content>')
        ob = io.BytesIO()
        with zipfile.ZipFile(ob, "w") as z:
            z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
            z.writestr("content.xml", odt_xml)
        check("ODT через «Открыть»", lambda: via_open("a.odt", ob.getvalue(), "Заголовок ODT Текст ODT"))
        src = office_file("docx").getvalue()
        mb = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(src)) as zi, zipfile.ZipFile(mb, "w") as zo:
            for it in zi.infolist():
                b = zi.read(it)
                if it.filename == "[Content_Types].xml":
                    b = b.replace(b"wordprocessingml.document.main+xml", b"ms-word.document.macroEnabled.main+xml")
                zo.writestr(it, b)
        check("Word с макросами (.docm) через «Открыть»", lambda: via_open("a.docm", mb.getvalue(), "Привет из Word"))
    finally:
        server.find_soffice = real
    if server.find_soffice():
        check("Office → PDF через LibreOffice", lambda: office("docx", "Привет из Word") and None)
    else:
        print("LibreOffice не найден — проверка через LibreOffice пропущена")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    for n, o, e in results:
        print(("OK   " if o else "FAIL ") + n + (f"  [{e}]" if e else ""))
    fails = [n for n, o, _ in results if not o]
    print(f"\n{len(results) - len(fails)}/{len(results)} OK" + (f"; ОШИБКИ: {fails}" if fails else ""))
    sys.exit(1 if fails or not results else 0)
