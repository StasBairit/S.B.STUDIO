"""Значки программы S.B.STUDIO: нейтральный логотип «S.B», рисуется из шрифта проекта.

Ничего внешнего не нужно (ни секретов, ни картинок): шрифт fonts/LiberationSans-Bold.ttf лежит в репозитории.
Создаёт assets/icon.png (1024), assets/icon.ico, static/logo.png (128), static/favicon.png (64).
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT = ROOT / "fonts" / "LiberationSans-Bold.ttf"
BG_TOP, BG_BOTTOM = (62, 68, 78), (36, 40, 47)   # графит, без фирменных цветов
FG = (236, 239, 243)
TEXT = "S.B"


def draw_logo(size=1024):
    s = size * 4  # рисуем крупнее и уменьшаем — ровные края
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / (s - 1)
        gd.line([(0, y), (s, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)) + (255,))
    mask = Image.new("L", (s, s), 0)
    pad = round(s * 0.06)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, s - pad, s - pad), radius=round(s * 0.2), fill=255)
    im.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(im)
    fs = round(s * 0.42)
    while True:
        font = ImageFont.truetype(str(FONT), fs)
        x0, y0, x1, y1 = d.textbbox((0, 0), TEXT, font=font)
        if x1 - x0 <= s * 0.7:
            break
        fs -= 8
    d.text(((s - (x1 - x0)) / 2 - x0, (s - (y1 - y0)) / 2 - y0), TEXT, font=font, fill=FG + (255,))
    # тонкая полоса под буквами — чтобы значок не был просто текстом
    bw, bh = round(s * 0.34), round(s * 0.022)
    by = round((s + (y1 - y0)) / 2 + s * 0.07)
    d.rounded_rectangle(((s - bw) // 2, by, (s + bw) // 2, by + bh), radius=bh // 2, fill=(120, 170, 230, 255))
    return im.resize((size, size), Image.LANCZOS)


def main():
    # консоль Windows в CI — cp1252: русский текст ронял скрипт
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    big = draw_logo(1024)
    (ROOT / "assets").mkdir(exist_ok=True)
    big.save(ROOT / "assets" / "icon.png")
    big.save(ROOT / "assets" / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    big.resize((128, 128), Image.LANCZOS).save(ROOT / "static" / "logo.png")
    big.resize((64, 64), Image.LANCZOS).save(ROOT / "static" / "favicon.png")
    print("Значки созданы: нейтральный логотип S.B")


if __name__ == "__main__":
    main()
