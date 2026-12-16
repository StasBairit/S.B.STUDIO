# Бесплатная подпись установщиков S.B.STUDIO

Что даёт бесплатная подпись и чего не даёт:

| Система | Чем подписано | Результат |
|---|---|---|
| Windows | свой сертификат подписи кода | Подмена `Setup.exe` видна. На компьютерах, где сертификат добавлен в доверенные (GPO или вручную), нет ни SmartScreen, ни «неизвестного издателя». На остальных предупреждение остаётся: SmartScreen доверяет только платным сертификатам |
| Linux | GPG | `.rpm` с встроенной подписью, у `.deb`, `.tar.xz` и контрольных сумм подписи `.asc` рядом. Проверяется командой |
| macOS | подпись «на месте» (ad-hoc), уже в сборке | Gatekeeper предупреждает. Без предупреждений — через MDM или снятием карантина (ниже). Убрать совсем можно только Apple Developer ($99/год) |
| ISO, Windows, macOS | GPG на контрольных суммах | Подлинность всех файлов выпуска проверяется одним ключом |

## 1. Ключи (один раз, у себя на компьютере)

    bash packaging/signing/make-keys.sh

Linux, macOS или Git Bash на Windows. Нужны `openssl` и `gpg`. Получится папка `k-studio-keys/`:
`codesign.pfx` и `gpg-private.asc` — секретные, `codesign.cer` и `gpg-public.asc` — публичные, `SECRETS.txt` — значения для GitHub.
Имя и почту в ключах можно задать: `NAME="ООО Ромашка" EMAIL=it@example.com bash packaging/signing/make-keys.sh`.

## 2. Секреты GitHub

Репозиторий → Settings → Secrets and variables → Actions → New repository secret. Четыре секрета из `SECRETS.txt`:
`WIN_SIGN_PFX_B64`, `WIN_SIGN_PASSWORD`, `GPG_PRIVATE_KEY_B64`, `GPG_PASSPHRASE`.
Потом удалите `SECRETS.txt`, а папку с ключами храните офлайн. Сборки Build и DMG подписывают сами.

## 3. Доверие на компьютерах

**Windows, вся организация (GPO):** Управление групповой политикой → политика для компьютеров →
Конфигурация компьютера → Политики → Конфигурация Windows → Параметры безопасности → Политики открытого ключа →
импортировать `KStudio-codesign.cer` в «Доверенные корневые центры сертификации» **и** в «Доверенные издатели».

**Windows, один компьютер** (командная строка от администратора):

    certutil -addstore Root KStudio-codesign.cer
    certutil -addstore TrustedPublisher KStudio-codesign.cer

Проверка подписи: свойства `Setup.exe` → «Цифровые подписи», или `Get-AuthenticodeSignature .\KStudio-1.0.0-Setup.exe` (статус `Valid`).

**Linux:**

    gpg --import KStudio-signing-key.asc
    gpg --verify SHA256SUMS-linux.txt.asc SHA256SUMS-linux.txt && sha256sum -c --ignore-missing SHA256SUMS-linux.txt
    sudo rpm --import KStudio-signing-key.asc && rpm -K k-studio-*.rpm      # РЕД ОС, ALT, Fedora: «digests signatures OK»

Сверьте отпечаток ключа (`gpg --fingerprint`) с тем, что выдал `make-keys.sh`: ключ, скачанный рядом с файлами, сам по себе не доказывает подлинность.

**macOS:** через MDM (Jamf, Kandji, Intune) пакет ставится без вопросов. Вручную, после установки:

    sudo xattr -dr com.apple.quarantine "/Applications/S.B.STUDIO.app"

## Срок и замена

Сертификат и ключ GPG действуют 5 лет. Если секретный ключ утёк, создайте новые ключи, замените секреты,
разошлите новый `.cer` через GPO и удалите старый из доверенных.
