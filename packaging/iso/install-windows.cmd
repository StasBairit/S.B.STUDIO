@echo off
chcp 65001 >nul
rem Установка S.B.STUDIO на Windows с этого диска — тихо, без вопросов (GPO, SCCM, Intune, образ).
rem Запуск: от имени администратора  install-windows.cmd  [доп. ключи установщика, например /TASKS="assoc"]
rem Без интернета: положите в папку windows\ автономный установщик WebView2
rem   MicrosoftEdgeWebView2RuntimeInstallerX64.exe (с сайта Microsoft) — скрипт поставит его сам.
setlocal EnableExtensions
set "DIR=%~dp0windows"
set "LOG=%TEMP%\sb-studio-install.log"
set "WV2KEY=Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

net session >nul 2>&1
if errorlevel 1 (
  echo Нужны права администратора: правой кнопкой - "Запуск от имени администратора".
  exit /b 1
)

set "SETUP="
for %%F in ("%DIR%\SBStudio-*-Setup.exe") do set "SETUP=%%~fF"
if not defined SETUP (
  echo Не найден установщик в %DIR%
  exit /b 1
)

reg query "HKLM\SOFTWARE\WOW6432Node\%WV2KEY%" /v pv >nul 2>&1
if errorlevel 1 if exist "%DIR%\MicrosoftEdgeWebView2RuntimeInstallerX64.exe" (
  echo Установка Microsoft Edge WebView2 без интернета...
  "%DIR%\MicrosoftEdgeWebView2RuntimeInstallerX64.exe" /silent /install
)

echo Установка %SETUP% ...
"%SETUP%" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS /LOG="%LOG%" %*
if errorlevel 1 (
  echo Установка не удалась, код %errorlevel%. Журнал: %LOG%
  exit /b 1
)

echo Проверка установленной программы...
start "" /wait "%ProgramFiles%\S.B.STUDIO\SBStudio.exe" --selftest
if errorlevel 1 (
  echo Установлен, но самопроверка нашла ошибки. Журнал: %LOCALAPPDATA%\SBStudio\selftest.txt
  exit /b 2
)
echo S.B.STUDIO установлен и работает.
exit /b 0
