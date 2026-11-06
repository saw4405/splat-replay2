[CmdletBinding()]
param(
    [string]$SdkRoot,
    [string]$JavaHome,
    [string]$BuildToolsVersion = '35.0.0',
    [int]$Platform = 35,
    [int]$VersionCode = 7,
    [string]$VersionName = '1.6',
    [string]$KeyStore,
    [string]$ReferenceApk,
    [string]$Output
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo 'backend/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction Stop).Source
}
# ビルド手順は共通のPython実装へ集約する。引数と終了コードをそのまま引き継ぐ。
$arguments = @((Join-Path $PSScriptRoot 'build-android.py'),
    '--build-tools-version', $BuildToolsVersion, '--platform', "$Platform",
    '--version-code', "$VersionCode", '--version-name', $VersionName)
foreach ($entry in @(
    @('--sdk-root', $SdkRoot), @('--java-home', $JavaHome),
    @('--keystore', $KeyStore), @('--reference-apk', $ReferenceApk), @('--output', $Output)
)) {
    if ($entry[1]) { $arguments += $entry }
}
& $python @arguments
exit $LASTEXITCODE
