"""Проверка распознавания сканов: python tests/ocr_test.py

Строит «плохие» сканы с известным текстом (шум, JPEG, перекос, тень от телефона, виньетка,
жёлтая бумага, выцветший тонер, точечный шум 150–300 dpi, факс 100 dpi …), распознаёт их как программа и сравнивает
с исходным текстом по символам. Падает, если:
  - точность любого скана ниже MIN_CASE или средняя ниже MIN_AVG;
  - страница распознаётся дольше MAX_SEC (так проявлялось зависание Tesseract из-за потоков);
  - сломались исправления меток реквизитов (HHH → ИНН, Ten. → Тел.).
Нужен Tesseract с русским языком. Код выхода 0 — всё в порядке.
"""
import difflib
import io
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

import pdfcore as pm  # noqa: E402
import server  # noqa: E402

MIN_CASE = 95.0  # %, худший скан
MIN_AVG = 98.5   # %, в среднем (на Tesseract 5.3 получается ~99)
MAX_SEC = 30     # секунд на страницу

LINES = ["ДОГОВОР ПОСТАВКИ № 47/2026", "г. Екатеринбург «15» декабря 2026 г.",
         "Общество с ограниченной ответственностью «Технопром», именуемое в дальнейшем",
         "«Поставщик», в лице генерального директора Смирнова Алексея Викторовича,",
         "действующего на основании Устава, с одной стороны, и ООО «Уралмаш-Сервис»,",
         "именуемое в дальнейшем «Покупатель», заключили настоящий договор о нижеследующем:",
         "1. ПРЕДМЕТ ДОГОВОРА", "1.1. Поставщик обязуется передать в собственность Покупателя оборудование:",
         "сервер Dell PowerEdge R760 — 2 шт., коммутатор Cisco C9300-48P — 4 шт.",
         "1.2. Общая стоимость товара составляет 3 487 250,00 руб. (три миллиона четыреста",
         "восемьдесят семь тысяч двести пятьдесят рублей 00 копеек), в т.ч. НДС 20%.",
         "2. СРОКИ И ПОРЯДОК ПОСТАВКИ", "2.1. Срок поставки — не позднее 30 (тридцати) рабочих дней",
         "с момента поступления предоплаты на расчётный счёт Поставщика.",
         "ИНН 6658123456 КПП 665801001 р/с 40702810916540012345 БИК 046577674",
         "Тел.: +7 (343) 210-45-67, e-mail: sales@technoprom.ru"]
GT = "\n".join(LINES)


def render(dpi=300, size_pt=11):
    w, h = int(8.27 * dpi), int(11.69 * dpi)
    im = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(str(ROOT / "fonts" / "LiberationSerif-Regular.ttf"), int(size_pt * dpi / 72))
    y = int(dpi * 1.0)
    for ln in LINES:
        d.text((int(dpi * 0.9), y), ln, fill=0, font=f)
        y += int(size_pt * 1.6 * dpi / 72)
    return im


def noise(im, amt):
    a = np.asarray(im).astype(np.int16) + np.random.RandomState(1).normal(0, amt, im.size[::-1])
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def jpeg(im, q):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q)
    return Image.open(b).convert(im.mode)


def cases():
    """(название, картинка, dpi)"""
    c = [("чистый 300 dpi", render(300), 300),
         ("200 dpi, шум, JPEG", jpeg(noise(render(200), 25), 40), 200),
         ("перекос 2°", render(300).rotate(2, fillcolor=255, resample=Image.BICUBIC), 300),
         ("150 dpi, шрифт 9 pt", render(150, 9), 150),
         ("600 dpi", render(600), 600),
         ("размытое фото 200 dpi", jpeg(render(200).filter(ImageFilter.GaussianBlur(1.3)), 50), 200)]
    im = render(300).convert("RGB")
    bg = Image.new("RGB", im.size, (225, 215, 180))
    c.append(("жёлтая бумага, слабый контраст", Image.blend(Image.composite(im, bg, im.convert("L")), bg, 0.45), 300))
    im = render(300).convert("RGB")
    ImageDraw.Draw(im).ellipse((1700, 2300, 2300, 2900), outline=(40, 60, 200), width=14)
    c.append(("синяя печать поверх текста", jpeg(im, 60), 300))
    r = render(200)
    c.append(("тень сбоку (фото телефоном)",
              Image.fromarray((np.asarray(r, float) * np.linspace(0.45, 1, r.width)[None, :]).astype(np.uint8)), 200))
    c.append(("выцветший тонер", Image.fromarray(np.where(np.asarray(render(200)) < 128, 150, 255).astype(np.uint8)), 200))
    a = np.asarray(render(300)).copy()
    m = np.random.RandomState(2).rand(*a.shape)
    a[m < 0.01] = 0
    a[m > 0.995] = 255
    c.append(("точечный шум", Image.fromarray(a), 300))
    for dark, light, dpi, name in [(0.004, 0.002, 200, "точечный шум 200 dpi"),
                                   (0.03, 0.01, 150, "сильный точечный шум 150 dpi")]:
        a = np.asarray(render(dpi)).copy()
        m = np.random.RandomState(3).rand(*a.shape)
        a[m < dark] = 0
        a[m > 1 - light] = 255
        c.append((name, Image.fromarray(a), dpi))
    yy, xx = np.mgrid[0:r.height, 0:r.width]
    g = 0.55 + 0.45 * np.exp(-(((xx - 900) / 900) ** 2 + ((yy - 1000) / 1300) ** 2))
    c.append(("фото: виньетка, JPEG", jpeg(Image.fromarray((np.asarray(r, float) * g).clip(0, 255).astype(np.uint8))
                                         .filter(ImageFilter.GaussianBlur(0.8)), 45), 200))
    c.append(("факс 100 dpi", render(100).point(lambda v: 255 if v > 160 else 0), 100))
    c.append(("серый фон", Image.fromarray((np.asarray(render(200), float) * 0.55 + 70).astype(np.uint8)), 200))
    return c


def score(txt):
    norm = lambda s: " ".join(s.split())  # noqa: E731
    return difflib.SequenceMatcher(None, norm(GT), norm(txt), autojunk=False).ratio() * 100


def label_checks():
    w = lambda *t: [(0, 0, 0, 0, x) for x in t]  # noqa: E731
    fix = lambda ws, cyr=True: [x[4] for x in server._label_fix(ws, cyr)]  # noqa: E731
    cases_ = [(w("HHH", "00903201610033"), ["ИНН", "00903201610033"]),
              (w("Ten.", "+996", "706"), ["Тел.", "+996", "706"]),
              (w("KПП", "665801001"), ["КПП", "665801001"]),
              (w("OKПO", "12345678"), ["ОКПО", "12345678"]),
              (w("Gen", "10", "800W"), ["Gen", "10", "800W"]),  # английское слово — не трогаем
              (w("SFF", "360"), ["SFF", "360"]),
              (w("HHH", "abc"), ["HHH", "abc"])]  # без числа после — не трогаем
    bad = [(a, b, fix(a)) for a, b in cases_ if fix(a) != b]
    bad += [("англ. страница", "Tel.", fix(w("Tel.", "+996 706"), False))] if fix(w("Tel.", "+996 706"), False)[0] != "Tel." else []
    return bad


def main():
    if not server.tesseract_ok():
        print("FAIL Tesseract не найден")
        return 1
    print(f"Tesseract: {server.TESSERACT}, языки {server.OCR_LANG}")
    fails = []
    bad = label_checks()
    print(("OK   " if not bad else "FAIL ") + "метки реквизитов (ИНН, Тел. …)" + (f"  {bad}" if bad else ""))
    if bad:
        fails.append("метки реквизитов")
    scores = []
    for name, im, dpi in cases():
        b = io.BytesIO()
        im.save(b, "PDF", resolution=dpi)
        page = pm.open(stream=b.getvalue(), filetype="pdf")[0]
        t = time.time()
        try:
            items = server.ocr_page(page)
        except Exception as e:  # noqa: BLE001  таймаут Tesseract и прочее
            print(f"FAIL {name}: {type(e).__name__}: {str(e)[:150]}")
            fails.append(name)
            continue
        sec = time.time() - t
        s = score("\n".join(it["text"] for it in items))
        scores.append(s)
        ok = s >= MIN_CASE and sec <= MAX_SEC
        print(("OK   " if ok else "FAIL ") + f"{name:34s} {s:5.1f}%  {sec:4.1f} с")
        if not ok:
            fails.append(name)
    avg = sum(scores) / len(scores) if scores else 0
    ok = avg >= MIN_AVG
    print(("OK   " if ok else "FAIL ") + f"в среднем {avg:.1f}% (порог {MIN_AVG}%)")
    if not ok:
        fails.append("средняя точность")
    print("ГОТОВО: всё в порядке" if not fails else f"ОШИБКИ: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
