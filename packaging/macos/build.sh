#!/usr/bin/env bash
# Сборка Kul.PDF.STUDIO для macOS (Apple Silicon и Intel — собирать на каждой архитектуре отдельно
# или на Apple Silicon с universal2-Python). Результат: «Kul.PDF.STUDIO.app» и установщик .pkg.
# Нужны: Xcode Command Line Tools, Homebrew (tesseract, tesseract-lang, dylibbundler), Python 3.12.
# Подпись и нотаризация (обязательны, иначе Gatekeeper не даст запустить):
#   SIGN_ID="Developer ID Application: …"  PKG_SIGN_ID="Developer ID Installer: …"
#   NOTARY_PROFILE=имя профиля из `xcrun notarytool store-credentials`
set -euo pipefail
cd "$(dirname "$0")/../.."
VERSION="${VERSION:-1.0.0}"; VERSION="${VERSION#v}"
[ -d .venv ] || python3.12 -m venv .venv
.venv/bin/pip install -q -r requirements-desktop.txt

echo "== Tesseract с библиотеками внутрь приложения"
brew list tesseract >/dev/null 2>&1 || brew install tesseract dylibbundler
rm -rf build/tesseract && mkdir -p build/tesseract/lib build/tesseract/tessdata
cp "$(brew --prefix tesseract)/bin/tesseract" build/tesseract/
dylibbundler -od -b -x build/tesseract/tesseract -d build/tesseract/lib -p @executable_path/lib/ >/dev/null
TD="$(brew --prefix)/share/tessdata"
cp "$TD"/{eng,osd}.traineddata build/tesseract/tessdata/
if [ -f "$TD/rus.traineddata" ]; then cp "$TD/rus.traineddata" build/tesseract/tessdata/
else curl -fsSL -o build/tesseract/tessdata/rus.traineddata https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata; fi

echo "== Иконка .icns"
mkdir -p build/icon.iconset
for s in 16 32 128 256 512; do
  sips -z $s $s assets/icon.png --out build/icon.iconset/icon_${s}x${s}.png >/dev/null
  sips -z $((s*2)) $((s*2)) assets/icon.png --out build/icon.iconset/icon_${s}x${s}@2x.png >/dev/null
done
iconutil -c icns build/icon.iconset -o assets/icon.icns

echo "== PyInstaller"
.venv/bin/python -m PyInstaller packaging/kul-pdf-studio.spec --distpath dist --workpath build/pyi --noconfirm --log-level WARN
APP="dist/Kul.PDF.STUDIO.app"

if [ -n "${SIGN_ID:-}" ]; then
  echo "== Подпись"
  codesign --force --deep --options runtime --timestamp --sign "$SIGN_ID" "$APP"
fi

echo "== Установщик .pkg (в /Applications)"
mkdir -p release
PKG="release/KulPDFStudio-${VERSION}.pkg"
pkgbuild --component "$APP" --install-location /Applications --identifier app.kulpdfstudio.editor --version "$VERSION" \
  ${PKG_SIGN_ID:+--sign "$PKG_SIGN_ID"} "$PKG"
if [ -n "${NOTARY_PROFILE:-}" ]; then
  xcrun notarytool submit "$PKG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$PKG"
fi
ls -lh release/
