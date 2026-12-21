#!/usr/bin/env bash
# Сертификаты Apple для подписи в CI (GitHub Actions, macOS). Без секретов ничего не делает:
# сборка идёт без подписи, как раньше.
#   MAC_CERT_P12_B64   .p12 c «Developer ID Application» и «Developer ID Installer», в base64
#   MAC_CERT_PASSWORD  пароль от .p12
#   APPLE_ID, APPLE_TEAM_ID, APPLE_APP_PASSWORD — для нотаризации (пароль приложения appleid.apple.com)
# Пишет в $GITHUB_ENV: KEYCHAIN (для очистки) и NOTARY_PROFILE (для build.sh и dmg.yml).
#   ci-keychain.sh cleanup   — удалить временную связку ключей
set -euo pipefail
KC="${RUNNER_TEMP:-/tmp}/sb-studio-sign.keychain-db"
ENV_OUT="${GITHUB_ENV:-/dev/null}"

if [ "${1:-}" = "cleanup" ]; then
  [ -f "$KC" ] && security delete-keychain "$KC" || true
  exit 0
fi
if [ -z "${MAC_CERT_P12_B64:-}" ]; then
  echo "Подпись macOS выключена: нет MAC_CERT_P12_B64"
  exit 0
fi
[ -n "${MAC_CERT_PASSWORD:-}" ] || { echo "Задан MAC_CERT_P12_B64, но нет MAC_CERT_PASSWORD"; exit 1; }

KC_PASS="$(openssl rand -hex 24)"
P12="${RUNNER_TEMP:-/tmp}/sb-studio-sign.p12"
trap 'rm -f "$P12"' EXIT                       # ключ не остаётся на диске
printf '%s' "$MAC_CERT_P12_B64" | base64 --decode > "$P12"
security create-keychain -p "$KC_PASS" "$KC"
security set-keychain-settings -lut 3600 "$KC"
security unlock-keychain -p "$KC_PASS" "$KC"
security import "$P12" -k "$KC" -P "$MAC_CERT_PASSWORD" -T /usr/bin/codesign -T /usr/bin/productsign -T /usr/bin/pkgbuild -T /usr/bin/productbuild
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KC_PASS" "$KC" >/dev/null
security list-keychains -d user -s "$KC" $(security list-keychains -d user | tr -d '"')
security default-keychain -s "$KC"
echo "KEYCHAIN=$KC" >> "$ENV_OUT"
echo "== Сертификаты в связке:"; security find-identity -v "$KC" | grep -E "Developer ID (Application|Installer)" || { echo "В .p12 нет сертификатов Developer ID"; exit 1; }

if [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ]; then
  xcrun notarytool store-credentials sb-studio-notary --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" \
    --password "$APPLE_APP_PASSWORD" --keychain "$KC" >/dev/null
  echo "NOTARY_PROFILE=sb-studio-notary" >> "$ENV_OUT"
  echo "Нотаризация включена"
else
  echo "Нотаризация выключена: нет APPLE_ID / APPLE_TEAM_ID / APPLE_APP_PASSWORD"
fi
