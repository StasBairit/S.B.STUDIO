#!/bin/sh
# Установка S.B.STUDIO на Linux с этого диска. Запуск:  sudo sh install-linux.sh
# Тихо, без вопросов — подходит для массовой установки (Ansible, Salt, скрипты образа).
set -e
DIR=$(cd "$(dirname "$0")" && pwd)/linux
if [ "$(id -u)" != 0 ]; then echo "Нужны права администратора: sudo sh $0"; exit 1; fi
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get install -y "$DIR"/sb-studio_*_amd64.deb
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y "$DIR"/sb-studio-*.x86_64.rpm
elif command -v zypper >/dev/null 2>&1; then
  zypper --non-interactive install --allow-unsigned-rpm "$DIR"/sb-studio-*.x86_64.rpm
else
  echo "Неизвестный менеджер пакетов. Распакуйте linux/sb-studio-*-linux-x86_64.tar.xz в /opt"
  echo "и установите tesseract с русским языком средствами системы."; exit 1
fi
echo "Проверка установленной программы..."
if /opt/sb-studio/SBStudio --selftest >/tmp/sb-studio-selftest.log 2>&1; then
  echo "S.B.STUDIO установлен и работает."
else
  echo "Установлен, но самопроверка нашла ошибки — см. /tmp/sb-studio-selftest.log"; exit 2
fi
