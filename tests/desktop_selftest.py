"""Запуск самопроверки из исходников: python tests/desktop_selftest.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.argv.append("--selftest")
import desktop  # noqa: E402,F401  (настраивает журнал и offscreen)
import selftest  # noqa: E402

sys.exit(selftest.run_all())
