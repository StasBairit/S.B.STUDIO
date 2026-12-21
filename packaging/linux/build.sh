#!/usr/bin/env bash
# Сборка S.B.STUDIO для Linux x86_64: пакет .deb, пакет .rpm (если есть rpmbuild) и архив .tar.gz.
#
# Переносимость: Python — переносимая сборка (python-build-standalone), Qt/PyMuPDF/OpenCV — колёса
# manylinux; системные библиотеки (glib, X11, nss, шрифты…) в пакет НЕ кладутся, их ставит менеджер
# пакетов по списку зависимостей. Итог требует glibc 2.34+ (Ubuntu 22.04+, Debian 12+, Astra 1.8,
# РЕД ОС 8, ALT p11, RHEL/Rocky 9+). Распознавание — системный tesseract-ocr.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-.venv-build/bin/python}"
# версия: из тега (VERSION=v1.2.3), иначе из файла VERSION
VERSION=$("$PY" packaging/set_version.py ${VERSION:-})

echo "== PyInstaller"
rm -rf build/pyi dist/SBStudio
"$PY" -m PyInstaller packaging/sb-studio.spec --distpath dist --workpath build/pyi --noconfirm --log-level WARN

echo "== Проверка переносимости"
MAXG=$(find dist/SBStudio -type f \( -name '*.so*' -o -name SBStudio \) -exec objdump -T {} \; 2>/dev/null \
  | grep -o 'GLIBC_2\.[0-9]*' | sort -Vu | tail -1)
echo "Требуется не новее: $MAXG"
case "$MAXG" in GLIBC_2.3[5-9]|GLIBC_2.[4-9]*) echo "ОШИБКА: пакет требует слишком новый glibc ($MAXG)"; exit 1;; esac

echo "== Значки"
# все стандартные размеры: иначе в XFCE, MATE и старых KDE значок в меню мутный или пустой
rm -rf build/icons && "$PY" - <<'PYEOF'
from pathlib import Path
from PIL import Image
src = Image.open("assets/icon.png").convert("RGBA")
for n in (16, 24, 32, 48, 64, 128, 256, 512):
    d = Path(f"build/icons/hicolor/{n}x{n}/apps"); d.mkdir(parents=True, exist_ok=True)
    src.resize((n, n), Image.LANCZOS).save(d / "sb-studio.png", optimize=True)
PYEOF

# контакт в «apt show sb-studio» / «rpm -qi sb-studio»: MAINTAINER="Имя <почта>"
MAINTAINER="${MAINTAINER:-S.B.STUDIO <support@localhost>}"

echo "== Пакет .deb"
PKG=build/deb/sb-studio_${VERSION}_amd64
rm -rf "$PKG" && mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/share/applications" "$PKG/usr/share/icons"
cp -r dist/SBStudio "$PKG/opt/sb-studio"
ln -s /opt/sb-studio/SBStudio "$PKG/usr/bin/sb-studio"
cp -r build/icons/hicolor "$PKG/usr/share/icons/"
cp packaging/linux/sb-studio.desktop "$PKG/usr/share/applications/"
SIZE=$(du -sk "$PKG/opt" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" -e "s|@MAINTAINER@|$MAINTAINER|" packaging/linux/control > "$PKG/DEBIAN/control"
install -m 755 packaging/linux/postinst "$PKG/DEBIAN/postinst"
install -m 755 packaging/linux/postinst "$PKG/DEBIAN/postrm"
mkdir -p release
dpkg-deb -Zxz --root-owner-group --build "$PKG" "release/sb-studio_${VERSION}_amd64.deb" >/dev/null

if command -v rpmbuild >/dev/null; then
  echo "== Пакет .rpm"
  sed -e "s/@VERSION@/$VERSION/" -e "s|@MAINTAINER@|$MAINTAINER|" packaging/linux/sb-studio.spec.rpm > build/sb-studio.spec
  rpmbuild -bb --define "_topdir $PWD/build/rpm" --define "_srcroot $PWD" build/sb-studio.spec >/dev/null
  cp build/rpm/RPMS/x86_64/*.rpm release/
fi

echo "== Архив"
tar -C dist -cJf "release/sb-studio-${VERSION}-linux-x86_64.tar.xz" SBStudio

echo "== Контрольные суммы"
# пользователь сверяет: sha256sum -c SHA256SUMS-linux.txt
(cd release && sha256sum sb-studio_*_amd64.deb sb-studio-*-linux-x86_64.tar.xz $(ls *.rpm 2>/dev/null) > SHA256SUMS-linux.txt)
cat release/SHA256SUMS-linux.txt
ls -lh release/
