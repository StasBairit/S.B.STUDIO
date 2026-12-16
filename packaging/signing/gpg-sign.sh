#!/usr/bin/env bash
# Подпись GPG (бесплатно): пакеты .rpm — встроенной подписью, остальные файлы — отдельной
# подписью рядом (файл.asc). Без секрета GPG_PRIVATE_KEY_B64 ничего не делает.
#   gpg-sign.sh ФАЙЛ...      GPG_PRIVATE_KEY_B64, GPG_PASSPHRASE — из секретов
# Рядом с первым файлом кладёт KStudio-signing-key.asc — публичный ключ для проверки.
set -euo pipefail
if [ -z "${GPG_PRIVATE_KEY_B64:-}" ]; then echo "Подпись GPG выключена: нет GPG_PRIVATE_KEY_B64"; exit 0; fi
[ $# -gt 0 ] || { echo "gpg-sign.sh: не указаны файлы"; exit 1; }
export GNUPGHOME; GNUPGHOME=$(mktemp -d); chmod 700 "$GNUPGHOME"
trap 'gpgconf --kill gpg-agent 2>/dev/null || true; rm -rf "$GNUPGHOME"' EXIT   # ключ не остаётся на диске
printf '%s' "$GPG_PRIVATE_KEY_B64" | base64 --decode > "$GNUPGHOME/k.asc"
gpg --batch --quiet --pinentry-mode loopback --passphrase "${GPG_PASSPHRASE:-}" --import "$GNUPGHOME/k.asc" 2>/dev/null
rm -f "$GNUPGHOME/k.asc"
FPR=$(gpg --list-secret-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')
[ -n "$FPR" ] || { echo "В GPG_PRIVATE_KEY_B64 нет секретного ключа"; exit 1; }
UID_=$(gpg --list-keys --with-colons "$FPR" | awk -F: '/^uid/{print $10; exit}')
echo "== Подпись GPG: $UID_ ($FPR)"
PASSF="$GNUPGHOME/pass"; printf '%s' "${GPG_PASSPHRASE:-}" > "$PASSF"
GPGARGS=(--batch --yes --pinentry-mode loopback --passphrase-file "$PASSF" --local-user "$FPR")
for f in "$@"; do
  case "$f" in
    *.rpm)
      rpmsign --addsign --define "_gpg_name $FPR" \
        --define "__gpg_sign_cmd %{__gpg} gpg ${GPGARGS[*]} --no-armor --detach-sign --digest-algo sha256 --output %{__signature_filename} %{__plaintext_filename}" \
        "$f" >/dev/null
      # проверка: rpm с одним нашим ключом во временной базе
      gpg --armor --export "$FPR" > "$GNUPGHOME/pub.asc"
      rpmkeys --dbpath "$GNUPGHOME/rpmdb" --initdb 2>/dev/null || true
      rpmkeys --dbpath "$GNUPGHOME/rpmdb" --import "$GNUPGHOME/pub.asc"
      out=$(rpmkeys --dbpath "$GNUPGHOME/rpmdb" --checksig "$f")
      echo "   $out"
      echo "$out" | grep -qi "signatures OK" || { echo "Подпись rpm не сходится: $f"; exit 1; }
      ;;
  esac
  gpg "${GPGARGS[@]}" --armor --detach-sign --output "$f.asc" "$f"
  gpg --batch --verify "$f.asc" "$f" 2>/dev/null || { echo "Подпись не сходится: $f"; exit 1; }
  echo "   подписан: $f"
done
gpg --armor --export "$FPR" > "$(dirname "$1")/KStudio-signing-key.asc"
