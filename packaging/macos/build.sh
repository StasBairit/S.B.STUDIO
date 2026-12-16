#!/usr/bin/env bash
# Сборка S.B.STUDIO для macOS (Apple Silicon и Intel — собирать на каждой архитектуре отдельно
# или на Apple Silicon с universal2-Python). Результат: «S.B.STUDIO.app» и установщик .pkg.
# Нужны: Xcode Command Line Tools, Homebrew (tesseract, tesseract-lang, dylibbundler), Python 3.12.
# Подпись и нотаризация (обязательны, иначе Gatekeeper не даст запустить):
#   SIGN_ID="Developer ID Application: …"  PKG_SIGN_ID="Developer ID Installer: …"
#   NOTARY_PROFILE=имя профиля из `xcrun notarytool store-credentials`
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -d .venv ] || python3.12 -m venv .venv
# версия: из тега (VERSION=v1.2.3), иначе из файла VERSION
VERSION=$(.venv/bin/python packaging/set_version.py ${VERSION:-})
.venv/bin/pip install -q -r requirements-desktop.txt

echo "== Tesseract с библиотеками внутрь приложения"
# TESS_PREFIX — готовый Tesseract (например, из conda-forge для Intel); иначе Homebrew
if [ -z "${TESS_PREFIX:-}" ]; then
  brew list tesseract >/dev/null 2>&1 || brew install tesseract
  TESS_PREFIX="$(brew --prefix tesseract)"
  TD="$(brew --prefix)/share/tessdata"
else
  TD="$TESS_PREFIX/share/tessdata"
fi
command -v dylibbundler >/dev/null || brew install dylibbundler
rm -rf build/tesseract && mkdir -p build/tesseract/lib build/tesseract/tessdata
cp "$TESS_PREFIX/bin/tesseract" build/tesseract/
chmod u+w build/tesseract/tesseract
dylibbundler -od -b -x build/tesseract/tesseract -d build/tesseract/lib -p @executable_path/lib/ \
  -s "$TESS_PREFIX/lib" ${TESS_PREFIX:+-s "$(dirname "$TESS_PREFIX")/lib"} >/dev/null
for f in build/tesseract/tesseract build/tesseract/lib/*.dylib; do codesign --force -s - "$f" 2>/dev/null || true; done
cp "$TD"/eng.traineddata build/tesseract/tessdata/
[ -f "$TD/osd.traineddata" ] && cp "$TD/osd.traineddata" build/tesseract/tessdata/ || true
if [ -f "$TD/rus.traineddata" ]; then cp "$TD/rus.traineddata" build/tesseract/tessdata/
else curl -fsSL -o build/tesseract/tessdata/rus.traineddata https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata; fi
build/tesseract/tesseract --list-langs

echo "== Иконка .icns"
mkdir -p build/icon.iconset
for s in 16 32 128 256 512; do
  sips -z $s $s assets/icon.png --out build/icon.iconset/icon_${s}x${s}.png >/dev/null
  sips -z $((s*2)) $((s*2)) assets/icon.png --out build/icon.iconset/icon_${s}x${s}@2x.png >/dev/null
done
iconutil -c icns build/icon.iconset -o assets/icon.icns

echo "== PyInstaller"
.venv/bin/python -m PyInstaller packaging/k-studio.spec --distpath dist --workpath build/pyi --noconfirm --log-level WARN
APP="dist/S.B.STUDIO.app"

if [ -n "${SIGN_ID:-}" ]; then
  echo "== Подпись"
  codesign --force --deep --options runtime --timestamp --entitlements packaging/macos/entitlements.plist \
    --sign "$SIGN_ID" "$APP"
  codesign --verify --deep --strict "$APP"
fi

echo "== Установщик .pkg (в /Applications)"
mkdir -p release
PKG="release/KStudio-${VERSION}.pkg"
pkgbuild --component "$APP" --install-location /Applications --identifier app.kulpdfstudio.editor --version "$VERSION" \
  ${PKG_SIGN_ID:+--sign "$PKG_SIGN_ID"} "$PKG"
if [ -n "${NOTARY_PROFILE:-}" ]; then
  xcrun notarytool submit "$PKG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$PKG"
  xcrun stapler validate "$PKG"
fi
ls -lh release/
