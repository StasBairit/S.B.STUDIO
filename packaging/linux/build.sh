#!/usr/bin/env bash
# Сборка Kul.PDF.STUDIO для Linux x86_64: пакет .deb, пакет .rpm (если есть rpmbuild) и архив .tar.gz.
#
# Переносимость: Python — переносимая сборка (python-build-standalone), Qt/PyMuPDF/OpenCV — колёса
# manylinux; системные библиотеки (glib, X11, nss, шрифты…) в пакет НЕ кладутся, их ставит менеджер
# пакетов по списку зависимостей. Итог требует glibc 2.34+ (Ubuntu 22.04+, Debian 12+, Astra 1.8,
# РЕД ОС 8, ALT p11, RHEL/Rocky 9+). Распознавание — системный tesseract-ocr.
set -euo pipefail
cd "$(dirname "$0")/../.."
VERSION="${VERSION:-1.0.0}"; VERSION="${VERSION#v}"
PY="${PY:-.venv-build/bin/python}"

echo "== PyInstaller"
rm -rf build/pyi dist/KulPDFStudio
"$PY" -m PyInstaller packaging/kul-pdf-studio.spec --distpath dist --workpath build/pyi --noconfirm --log-level WARN

echo "== Проверка переносимости"
MAXG=$(find dist/KulPDFStudio -type f \( -name '*.so*' -o -name KulPDFStudio \) -exec objdump -T {} \; 2>/dev/null \
  | grep -o 'GLIBC_2\.[0-9]*' | sort -Vu | tail -1)
echo "Требуется не новее: $MAXG"
case "$MAXG" in GLIBC_2.3[5-9]|GLIBC_2.[4-9]*) echo "ОШИБКА: пакет требует слишком новый glibc ($MAXG)"; exit 1;; esac

echo "== Пакет .deb"
PKG=build/deb/kul-pdf-studio_${VERSION}_amd64
rm -rf "$PKG" && mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/512x512/apps"
cp -r dist/KulPDFStudio "$PKG/opt/kul-pdf-studio"
ln -s /opt/kul-pdf-studio/KulPDFStudio "$PKG/usr/bin/kul-pdf-studio"
cp assets/icon.png "$PKG/usr/share/icons/hicolor/512x512/apps/kul-pdf-studio.png"
cp packaging/linux/kul-pdf-studio.desktop "$PKG/usr/share/applications/"
SIZE=$(du -sk "$PKG/opt" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" packaging/linux/control > "$PKG/DEBIAN/control"
install -m 755 packaging/linux/postinst "$PKG/DEBIAN/postinst"
install -m 755 packaging/linux/postinst "$PKG/DEBIAN/postrm"
mkdir -p release
dpkg-deb -Zxz --root-owner-group --build "$PKG" "release/kul-pdf-studio_${VERSION}_amd64.deb" >/dev/null

if command -v rpmbuild >/dev/null; then
  echo "== Пакет .rpm"
  sed -e "s/@VERSION@/$VERSION/" packaging/linux/kul-pdf-studio.spec.rpm > build/kul-pdf-studio.spec
  rpmbuild -bb --define "_topdir $PWD/build/rpm" --define "_srcroot $PWD" build/kul-pdf-studio.spec >/dev/null
  cp build/rpm/RPMS/x86_64/*.rpm release/
fi

echo "== Архив"
tar -C dist -cJf "release/kul-pdf-studio-${VERSION}-linux-x86_64.tar.xz" KulPDFStudio
ls -lh release/
