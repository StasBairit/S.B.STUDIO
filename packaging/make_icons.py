"""Значки программы из логотипа.

Логотип не хранится в репозитории. Источник по порядку:
  1) переменная окружения LOGO_PNG_B64 (секрет GitHub Actions, PNG в base64);
  2) локальный файл assets/logo-source.png (не попадает в git);
  3) иначе — нейтральный значок, чтобы сборка не падала.
Создаёт assets/icon.png (1024), assets/icon.ico, static/logo.png (128), static/favicon.png (64).
"""
import base64
import io
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent


def load_logo():
    b64 = os.environ.get("LOGO_PNG_B64", "").strip()
    if b64:
        return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGBA"), "секрет LOGO_PNG_B64"
    src = ROOT / "assets" / "logo-source.png"
    if src.exists():
        return Image.open(src).convert("RGBA"), str(src.relative_to(ROOT))
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((16, 16, 496, 496), fill=(90, 90, 100, 255))
    return im, "нейтральный значок (логотипа нет)"


def main():
    # консоль Windows в CI — cp1252: русский текст ронял скрипт
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logo, origin = load_logo()
    (ROOT / "assets").mkdir(exist_ok=True)
    big = logo.resize((1024, 1024), Image.LANCZOS).filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    big.save(ROOT / "assets" / "icon.png")
    big.save(ROOT / "assets" / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    logo.resize((128, 128), Image.LANCZOS).save(ROOT / "static" / "logo.png")
    logo.resize((64, 64), Image.LANCZOS).save(ROOT / "static" / "favicon.png")
    print(f"Значки созданы, источник: {origin}")


if __name__ == "__main__":
    main()
