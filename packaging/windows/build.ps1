# Сборка Kul.PDF.STUDIO для Windows 10/11 (x64): папка приложения + установщик (Inno Setup).
# Нужны: Python 3.12 x64, Inno Setup 6 (iscc в PATH), интернет для скачивания Tesseract.
# Запуск из корня проекта:  powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
$Version = if ($env:VERSION) { $env:VERSION } else { "1.0.0" }

Write-Host "== Окружение Python"
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python -m pip install -q --upgrade pip
.\.venv\Scripts\python -m pip install -q -r requirements-desktop.txt

Write-Host "== Tesseract (сборка UB Mannheim, Apache 2.0)"
$tess = "build\tesseract"
if (-not (Test-Path "$tess\tesseract.exe")) {
  New-Item -ItemType Directory -Force build | Out-Null
  $url = $env:TESSERACT_URL
  if (-not $url) { $url = "https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe" }
  Invoke-WebRequest $url -OutFile build\tesseract-setup.exe
  # тихая установка во временную папку, затем берём только нужное
  Start-Process build\tesseract-setup.exe -ArgumentList "/S", "/D=$PWD\build\tess-full" -Wait
  New-Item -ItemType Directory -Force "$tess\tessdata" | Out-Null
  Copy-Item build\tess-full\*.exe, build\tess-full\*.dll $tess
  foreach ($l in "eng", "osd") { Copy-Item "build\tess-full\tessdata\$l.traineddata" "$tess\tessdata\" }
  Invoke-WebRequest "https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata" -OutFile "$tess\tessdata\rus.traineddata"
}

Write-Host "== PyInstaller"
.\.venv\Scripts\python -m PyInstaller packaging\kul-pdf-studio.spec --distpath dist --workpath build\pyi --noconfirm --log-level WARN

Write-Host "== Установщик"
New-Item -ItemType Directory -Force release | Out-Null
iscc /DAppVersion=$Version packaging\windows\kul-pdf-studio.iss
Get-ChildItem release
