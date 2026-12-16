# Сборка S.B.STUDIO для Windows 10/11 (x64): папка приложения + установщик (Inno Setup).
# Нужны: Python 3.12 x64, Inno Setup 6 (iscc в PATH), интернет для скачивания Tesseract.
# Запуск из корня проекта:  powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")

# Подпись кода (Authenticode). Включается, если заданы WIN_SIGN_PFX_B64 (сертификат .pfx в base64)
# и WIN_SIGN_PASSWORD. Подписанный файл Windows не принимает за неизвестный, а подмену видно:
# у изменённого .exe подпись перестаёт сходиться. Без сертификата сборка идёт как раньше.
$SignPfx = $null
function Find-SignTool {
  $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
  $t = Get-ChildItem $kits -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -match "\\x64\\" } | Sort-Object FullName -Descending | Select-Object -First 1
  if (-not $t) { throw "signtool.exe не найден (нужен Windows SDK)" }
  return $t.FullName
}
function Sign-File($path) {
  if (-not $SignPfx) { return }
  Write-Host "   подпись: $path"
  & $script:SignTool sign /fd SHA256 /td SHA256 /tr "http://timestamp.digicert.com" /f $SignPfx /p $env:WIN_SIGN_PASSWORD $path
  if ($LASTEXITCODE -ne 0) { throw "Не удалось подписать $path" }
  & $script:SignTool verify /pa $path | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Подпись не проходит проверку: $path" }
}
if ($env:WIN_SIGN_PFX_B64) {
  if (-not $env:WIN_SIGN_PASSWORD) { throw "Задан WIN_SIGN_PFX_B64, но нет WIN_SIGN_PASSWORD" }
  $script:SignTool = Find-SignTool
  $tmpDir = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [IO.Path]::GetTempPath() }
  $SignPfx = Join-Path $tmpDir "k-studio-sign.pfx"
  [IO.File]::WriteAllBytes($SignPfx, [Convert]::FromBase64String($env:WIN_SIGN_PFX_B64))
  $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($SignPfx, $env:WIN_SIGN_PASSWORD)
  Write-Host "== Подпись кода включена: $($cert.Subject), до $($cert.NotAfter.ToString('yyyy-MM-dd')) ($script:SignTool)"
  # публичная часть сертификата — для пользователей и GPO (не секрет)
  New-Item -ItemType Directory -Force release | Out-Null
  [IO.File]::WriteAllBytes("release\KStudio-codesign.cer", $cert.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert))
  if ($cert.Subject -eq $cert.Issuer) {
    # свой (бесплатный) сертификат: доверяем ему на машине сборки так же, как GPO сделает на компьютерах
    # организации, иначе «signtool verify» не пройдёт. На чужих компьютерах SmartScreen предупредит.
    Write-Host "   свой сертификат: добавляю в доверенные на машине сборки"
    foreach ($store in "Root", "TrustedPublisher") {
      $s = New-Object System.Security.Cryptography.X509Certificates.X509Store($store, "LocalMachine")
      $s.Open("ReadWrite"); $s.Add($cert); $s.Close()
    }
  }
} else {
  Write-Host "== Подпись кода выключена: нет WIN_SIGN_PFX_B64"
}

Write-Host "== Окружение Python"
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python -m pip install -q --upgrade pip
.\.venv\Scripts\python -m pip install -q -r requirements-desktop.txt
# версия: из тега (VERSION=v1.2.3), иначе из файла VERSION
$Version = (& .\.venv\Scripts\python packaging\set_version.py $env:VERSION).Trim()
if ($LASTEXITCODE -ne 0) { throw "Неверная версия: $env:VERSION" }
Write-Host "== Версия $Version"

Write-Host "== Tesseract (сборка UB Mannheim, Apache 2.0)"
$tess = "build\tesseract"
if (-not (Test-Path "$tess\tesseract.exe")) {
  New-Item -ItemType Directory -Force build | Out-Null
  # уже установленный Tesseract (например, choco install tesseract) или тихая установка во временную папку
  $src = @("$env:ProgramFiles\Tesseract-OCR", "${env:ProgramFiles(x86)}\Tesseract-OCR") | Where-Object { Test-Path "$_\tesseract.exe" } | Select-Object -First 1
  if (-not $src) {
    $url = $env:TESSERACT_URL
    if (-not $url) { $url = "https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe" }
    Invoke-WebRequest $url -OutFile build\tesseract-setup.exe
    $src = "$PWD\build\tess-full"
    Start-Process build\tesseract-setup.exe -ArgumentList "/S /D=$src" -Wait
  }
  if (-not (Test-Path "$src\tesseract.exe")) { throw "Tesseract не найден после установки" }
  New-Item -ItemType Directory -Force "$tess\tessdata" | Out-Null
  Copy-Item "$src\*.exe", "$src\*.dll" $tess
  foreach ($l in "eng", "osd") { Copy-Item "$src\tessdata\$l.traineddata" "$tess\tessdata\" }
  Invoke-WebRequest "https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata" -OutFile "$tess\tessdata\rus.traineddata"
}

Write-Host "== Microsoft Edge WebView2 (загрузчик для установщика)"
# маленький онлайн-загрузчик Microsoft; установщик запускает его, только если WebView2 нет
if (-not (Test-Path build\MicrosoftEdgeWebview2Setup.exe)) {
  $wv2 = if ($env:WEBVIEW2_URL) { $env:WEBVIEW2_URL } else { "https://go.microsoft.com/fwlink/p/?LinkId=2124703" }
  Invoke-WebRequest $wv2 -OutFile build\MicrosoftEdgeWebview2Setup.exe
}
$sig = Get-AuthenticodeSignature build\MicrosoftEdgeWebview2Setup.exe
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "O=Microsoft Corporation") {
  throw "Загрузчик WebView2 без действительной подписи Microsoft: $($sig.Status)"
}

Write-Host "== PyInstaller"
.\.venv\Scripts\python -m PyInstaller packaging\k-studio.spec --distpath dist --workpath build\pyi --noconfirm --log-level WARN

try {
  # программу подписываем до упаковки: в установщик попадает уже подписанный KStudio.exe
  Sign-File "dist\KStudio\KStudio.exe"

  Write-Host "== Установщик"
  New-Item -ItemType Directory -Force release | Out-Null
  $isccArgs = @("/DAppVersion=$Version")
  if ($SignPfx) {
    # Inno подписывает и установщик, и деинсталлятор (unins000.exe) — сам он вызовет эту команду
    $isccArgs += "/DSignCmd"
    # $q и $f подставляет сам Inno (кавычка и путь к файлу): кавычки внутри аргумента PowerShell 5 теряет
    $isccArgs += '/Skstudio=$q' + $script:SignTool + '$q sign /fd SHA256 /td SHA256 /tr http://timestamp.digicert.com /f $q' + $SignPfx + '$q /p $q' + $env:WIN_SIGN_PASSWORD + '$q $f'
  }
  iscc @isccArgs packaging\windows\k-studio.iss
  if ($LASTEXITCODE -ne 0) { throw "Inno Setup завершился с ошибкой" }
  if ($SignPfx) {
    Get-ChildItem release\*Setup.exe | ForEach-Object {
      & $script:SignTool verify /pa $_.FullName | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "Подпись установщика не проходит проверку: $($_.Name)" }
    }
  }
  Get-ChildItem release
} finally {
  if ($SignPfx -and (Test-Path $SignPfx)) { Remove-Item $SignPfx -Force }  # ключ не остаётся на диске
}
