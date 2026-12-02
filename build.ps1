# Builds dist\HD Upgrader\HD Upgrader.exe (with adb inside) and dist\HD-Upgrader.zip.
# Needs: Python with pillow, pywebview, pyinstaller; Android platform-tools (winget install Google.PlatformTools).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$pt = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter 'Google.PlatformTools*' -ErrorAction SilentlyContinue |
      ForEach-Object { Join-Path $_.FullName 'platform-tools' } | Where-Object { Test-Path "$_\adb.exe" } | Select-Object -First 1
if (-not $pt) {
  $adb = (Get-Command adb -ErrorAction SilentlyContinue).Source
  if ($adb) { $pt = Split-Path $adb }
}
if (-not $pt) { throw 'Android platform-tools not found. Run: winget install Google.PlatformTools' }
Write-Host "Using platform-tools from $pt"

python -m PyInstaller --noconfirm --clean --windowed `
  --name 'HD Upgrader' `
  --icon 'app\assets\icon.ico' `
  --add-data 'app\ui;app\ui' `
  --add-binary "$pt\adb.exe;platform-tools" `
  --add-binary "$pt\AdbWinApi.dll;platform-tools" `
  --add-binary "$pt\AdbWinUsbApi.dll;platform-tools" `
  'app\main.py'
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

$zip = 'dist\HD-Upgrader.zip'
if (Test-Path $zip) { Remove-Item $zip }
# Compress-Archive trips over files antivirus is still scanning; Python's zip reads shared.
python -c "import shutil; shutil.make_archive(r'dist\HD-Upgrader', 'zip', 'dist', 'HD Upgrader')"
if ($LASTEXITCODE -ne 0) { throw 'Zipping failed' }
Write-Host "Built: dist\HD Upgrader\HD Upgrader.exe  and  $zip"
