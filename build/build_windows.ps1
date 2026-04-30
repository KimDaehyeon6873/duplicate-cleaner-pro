# Windows 빌드 — PyInstaller + signtool
#
# 사용법:
#   $env:FRONTEND="qt"; .\build\build_windows.ps1
#   $env:FRONTEND="tk"; .\build\build_windows.ps1
#   $env:SIGN_THUMBPRINT="ABCD1234..."; $env:FRONTEND="qt"; .\build\build_windows.ps1
#
# 사전요건:
#   - PyInstaller (pip install pyinstaller)
#   - 사이닝 시: 인증서가 인증서 저장소에 설치되어 있어야 함
#     · 권장: Azure Trusted Signing (월 ~$10, HSM 불필요)
#     · 대안: Sectigo/DigiCert OV 인증서 (USB 토큰 또는 Azure Key Vault)
#   - SmartScreen: 신규 인증서는 즉시 우회 안 됨. 평판 누적 필요 (수 주~수 개월).

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$frontend = if ($env:FRONTEND) { $env:FRONTEND } else { "qt" }
$signThumbprint = $env:SIGN_THUMBPRINT
$signTimestampUrl = if ($env:SIGN_TIMESTAMP_URL) { $env:SIGN_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }

switch ($frontend) {
    "qt" { $spec = "build/dcp_qt.spec"; $appName = "DuplicateCleanerProQt" }
    "tk" { $spec = "build/dcp_tk.spec"; $appName = "DuplicateCleanerPro" }
    default { Write-Error "FRONTEND must be 'qt' or 'tk'"; exit 1 }
}

if (Test-Path "translations") {
    Write-Host "==> compiling .qm files (skipping if Linguist tools missing)"
    try { bash scripts/lrelease.sh } catch { Write-Host "  skipped: $_" }
}

Write-Host "==> running PyInstaller ($spec)"
$buildDir = "build/build_${frontend}"
if (Test-Path $buildDir) { Remove-Item -Recurse -Force $buildDir }
$distAppDir = "dist/$appName"
if (Test-Path $distAppDir) { Remove-Item -Recurse -Force $distAppDir }

& pyinstaller --clean $spec
if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller failed"; exit $LASTEXITCODE }

$exePath = "dist/$appName/$appName.exe"
if (-not (Test-Path $exePath)) { Write-Error "EXE not produced: $exePath"; exit 1 }

if ($signThumbprint) {
    Write-Host "==> signtool (SHA256, timestamped)"
    $signtool = "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.0.22621.0\x64\signtool.exe"
    if (-not (Test-Path $signtool)) {
        $signtool = "signtool.exe"
    }
    & $signtool sign /sha1 $signThumbprint /fd SHA256 /tr $signTimestampUrl /td SHA256 $exePath
    if ($LASTEXITCODE -ne 0) { Write-Error "signtool failed"; exit $LASTEXITCODE }
    & $signtool verify /pa /v $exePath
}

Write-Host ""
Write-Host "==> Done. Artifacts in dist/$appName/"
Write-Host "다음 단계 (선택):"
Write-Host "  - Inno Setup 또는 WiX로 인스톨러 .exe/.msi 빌드"
Write-Host "  - winget 매니페스트 등록 (다운로드 평판 ↑)"
