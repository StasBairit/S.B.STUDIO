"""Версия программы — одна на все сборки: файл VERSION в корне проекта.

  python packaging/set_version.py            вывести текущую версию
  python packaging/set_version.py v1.2.0     записать версию (из тега: «v» в начале убирается)

Из VERSION версию берут: окно «О программе» (server.py), свойства SBStudio.exe и Info.plist
(packaging/sb-studio.spec), установщики Windows, macOS, Linux и ISO (скрипты в packaging/).
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "VERSION"
PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


def read():
    v = FILE.read_text(encoding="utf-8").strip() if FILE.exists() else ""
    if not PATTERN.match(v):
        sys.exit(f"set_version: в {FILE.name} не версия вида 1.2.3: {v!r}")
    return v


def write(raw):
    v = raw.strip()
    v = v[1:] if v[:1] in "vV" else v
    if not PATTERN.match(v):
        sys.exit(f"set_version: версия должна быть вида 1.2.3 (или тег v1.2.3), получено {raw!r}")
    FILE.write_text(v + "\n", encoding="utf-8")
    return v


if __name__ == "__main__":
    print(write(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].strip() else read())
