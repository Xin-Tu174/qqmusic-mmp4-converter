# build.ps1 —— 构建 QQMusicMP3 发布包
#   .\build.ps1            生成 dist\QQMusicMP3\ 与 dist\QQMusicMP3-<ver>-win64.zip
#   需要: Python 3.8+（pip 已装 pyinstaller）、.NET Framework 的 csc.exe
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$version = '1.1.0'
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { throw 'python 不在 PATH 里' }

# 1. 原生解密器
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "找不到 csc.exe: $csc" }
Write-Host '[1/3] 编译 native/qqdec.cs' -ForegroundColor Cyan
& $csc /nologo /optimize+ /target:exe /platform:x64 /out:"$root\bin\qqdec.exe" "$root\native\qqdec.cs"
if ($LASTEXITCODE -ne 0) { throw 'csc 编译失败' }

# 2. PyInstaller
Write-Host '[2/3] 打包 PyInstaller（onedir）' -ForegroundColor Cyan
& $py -m PyInstaller --noconfirm --clean --onedir --windowed --name QQMusicMP3 `
    --icon "$root\assets\app.ico" --version-file "$root\version_info.txt" `
    --add-data "vendor;vendor" --add-data "bin;bin" `
    --hidden-import plistlib --hidden-import struct --hidden-import base64 `
    --distpath "$root\dist" --workpath "$root\build" --specpath "$root" `
    "$root\app.py"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 失败' }

# 3. 发布 zip
Write-Host '[3/3] 打包 zip' -ForegroundColor Cyan
$out = Join-Path $root 'dist\QQMusicMP3'
Copy-Item "$root\README.md", "$root\LICENSE" -Destination $out -Force
New-Item -ItemType Directory -Force -Path (Join-Path $out 'work') | Out-Null
$zip = Join-Path $root "dist\qqmusic-mmp4-converter-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $out '*') -DestinationPath $zip -CompressionLevel Optimal
Write-Host ("完成: {0}  ({1:N1} MB)" -f $zip, ((Get-Item $zip).Length / 1MB)) -ForegroundColor Green