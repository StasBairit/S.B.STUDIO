#!/usr/bin/env bash
# Бесплатные ключи подписи S.B.STUDIO. Запускать У СЕБЯ (Linux, macOS или Git Bash на Windows),
# не в облаке: секретные ключи не должны покидать ваш компьютер, кроме как в секреты GitHub.
#   bash packaging/signing/make-keys.sh            ключи в папку ./k-studio-keys
# Создаёт:
#   codesign.pfx  + codesign.cer   свой сертификат подписи кода Windows (на 5 лет)
#   gpg-private.asc + gpg-public.asc  ключ GPG для пакетов Linux и контрольных сумм
#   SECRETS.txt   что положить в секреты GitHub (Settings → Secrets and variables → Actions)
set -euo pipefail
NAME="${NAME:-S.B.STUDIO}"
EMAIL="${EMAIL:-support@localhost}"
OUT="${OUT:-k-studio-keys}"
command -v openssl >/dev/null || { echo "Нужен openssl"; exit 1; }
command -v gpg >/dev/null || { echo "Нужен gpg (Linux: пакет gnupg; macOS: brew install gnupg; Windows: Git Bash)"; exit 1; }
[ -e "$OUT" ] && { echo "Папка $OUT уже есть — не перезаписываю"; exit 1; }
umask 077; mkdir -p "$OUT"
PFX_PASS=$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)
GPG_PASS=$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)
b64() { base64 < "$1" | tr -d '\n'; }   # одна строка: и GNU, и macOS

echo "== Сертификат подписи кода Windows"
cat > "$OUT/cs.cnf" <<CNF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = $NAME
O = $NAME
[ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
CNF
openssl req -x509 -newkey rsa:3072 -sha256 -days 1825 -nodes -config "$OUT/cs.cnf" \
  -keyout "$OUT/codesign.key" -out "$OUT/codesign.pem" 2>/dev/null
# 3DES/SHA1 внутри .pfx — его понимает signtool в любой Windows
openssl pkcs12 -export -inkey "$OUT/codesign.key" -in "$OUT/codesign.pem" -name "$NAME" \
  -certpbe PBE-SHA1-3DES -keypbe PBE-SHA1-3DES -macalg sha1 -passout "pass:$PFX_PASS" -out "$OUT/codesign.pfx"
openssl x509 -in "$OUT/codesign.pem" -outform der -out "$OUT/codesign.cer"
rm -f "$OUT/codesign.key" "$OUT/cs.cnf"

echo "== Ключ GPG"
export GNUPGHOME="$OUT/.gnupg"; mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
gpg --batch --pinentry-mode loopback --passphrase "$GPG_PASS" \
  --quick-generate-key "$NAME <$EMAIL>" rsa4096 sign 5y 2>/dev/null
FPR=$(gpg --list-secret-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')
gpg --batch --pinentry-mode loopback --passphrase "$GPG_PASS" --armor --export-secret-keys "$FPR" > "$OUT/gpg-private.asc" 2>/dev/null
gpg --armor --export "$FPR" > "$OUT/gpg-public.asc"
rm -rf "$GNUPGHOME"

cat > "$OUT/SECRETS.txt" <<TXT
Секреты GitHub: репозиторий → Settings → Secrets and variables → Actions → New repository secret.
Имя слева, значение — всё, что после « = » (одна строка).

WIN_SIGN_PFX_B64 = $(b64 "$OUT/codesign.pfx")
WIN_SIGN_PASSWORD = $PFX_PASS
GPG_PRIVATE_KEY_B64 = $(b64 "$OUT/gpg-private.asc")
GPG_PASSPHRASE = $GPG_PASS

Отпечаток GPG: $FPR
Сертификат Windows: $(openssl x509 -in "$OUT/codesign.pem" -noout -fingerprint -sha256 | cut -d= -f2), до $(openssl x509 -in "$OUT/codesign.pem" -noout -enddate | cut -d= -f2)

После этого: удалите SECRETS.txt; храните папку с ключами в надёжном месте (офлайн-копия).
Публичные части (codesign.cer, gpg-public.asc) не секретны — их раздают пользователям и в GPO.
TXT
rm -f "$OUT/codesign.pem"
echo
echo "Готово: $OUT/"
ls -1 "$OUT"
echo "Дальше: откройте $OUT/SECRETS.txt и добавьте 4 секрета в GitHub."
