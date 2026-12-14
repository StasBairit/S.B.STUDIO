#!/bin/sh
# Собирает установочный диск release/KulPDFStudio-<версия>.iso из готовых установщиков в release/.
set -e
cd "$(dirname "$0")/../.."
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' server.py)
S=build/iso
rm -rf "$S" && mkdir -p "$S/linux" "$S/windows" "$S/macos"
cp packaging/iso/ИНСТРУКЦИЯ.txt packaging/iso/install-linux.sh "$S/"
cp release/kul-pdf-studio_*_amd64.deb release/kul-pdf-studio-*-linux-x86_64.tar.xz "$S/linux/"
cp release/*.rpm "$S/linux/" 2>/dev/null || true
cp release/*Setup.exe "$S/windows/" 2>/dev/null || echo "Установщик Windows появится после сборки на Windows." > "$S/windows/ПРОЧТИТЕ.txt"
cp release/*.pkg "$S/macos/" 2>/dev/null || echo "Установщик macOS появится после сборки на Mac." > "$S/macos/ПРОЧТИТЕ.txt"
cp assets/icon.ico "$S/icon.ico"
printf '[autorun]\r\nicon=icon.ico\r\nlabel=Kul.PDF.STUDIO %s\r\n' "$VERSION" > "$S/autorun.inf"
(cd "$S" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
rm -f release/*.iso
xorriso -as mkisofs -quiet -r -J -joliet-long -V "KULPDFSTUDIO_$(echo $VERSION | tr . _)" -o "release/KulPDFStudio-$VERSION.iso" "$S"
echo "Готово: release/KulPDFStudio-$VERSION.iso"
