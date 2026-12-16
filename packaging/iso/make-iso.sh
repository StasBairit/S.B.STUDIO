#!/bin/sh
# Собирает установочный диск release/KStudio-<версия>.iso из готовых установщиков в release/.
set -e
cd "$(dirname "$0")/../.."
VERSION=$(python3 packaging/set_version.py)
S=build/iso
rm -rf "$S" && mkdir -p "$S/linux" "$S/windows" "$S/macos"
sed "s/@VERSION@/$VERSION/g" packaging/iso/ИНСТРУКЦИЯ.txt > "$S/ИНСТРУКЦИЯ.txt"
cp packaging/iso/install-linux.sh packaging/iso/install-windows.cmd "$S/"
cp release/k-studio_*_amd64.deb release/k-studio-*-linux-x86_64.tar.xz "$S/linux/"
cp release/*.rpm "$S/linux/" 2>/dev/null || true
cp release/*Setup.exe "$S/windows/" 2>/dev/null || echo "Установщик Windows появится после сборки на Windows." > "$S/windows/ПРОЧТИТЕ.txt"
# автономный WebView2 для компьютеров без интернета (если положили в release/)
cp release/MicrosoftEdgeWebView2RuntimeInstallerX64.exe "$S/windows/" 2>/dev/null || true
# подписи: сертификат Windows для GPO, ключ GPG и подписи .asc
cp release/KStudio-codesign.cer "$S/windows/" 2>/dev/null || true
cp release/KStudio-signing-key.asc "$S/" 2>/dev/null || true
cp release/k-studio*.asc "$S/linux/" 2>/dev/null || true
# для Mac — один общий установщик (сам выбирает Intel или Apple Silicon)
if ls release/*-macOS.pkg >/dev/null 2>&1; then
  cp release/*-macOS.pkg "$S/macos/Установить S.B.STUDIO.pkg"
  cp packaging/macos/ПРОЧТИТЕ.txt "$S/macos/"
else
  echo "Установщик macOS появится после сборки на Mac." > "$S/macos/ПРОЧТИТЕ.txt"
fi
cp assets/icon.ico "$S/icon.ico"
printf '[autorun]\r\nicon=icon.ico\r\nlabel=S.B.STUDIO %s\r\n' "$VERSION" > "$S/autorun.inf"
(cd "$S" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
rm -f release/*.iso
xorriso -as mkisofs -quiet -r -J -joliet-long -V "KSTUDIO_$(echo $VERSION | tr . _)" -o "release/KStudio-$VERSION.iso" "$S"
(cd release && sha256sum "KStudio-$VERSION.iso" > "KStudio-$VERSION.iso.sha256")
echo "Готово: release/KStudio-$VERSION.iso"
cat "release/KStudio-$VERSION.iso.sha256"
