# Build dupclean.exe (requires: pip install pyinstaller pillow)
# Usage: powershell -ExecutionPolicy Bypass -File .\build.ps1

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# Pick the first interpreter that actually has PyInstaller available
$PY = $null
$pyArgs = @()
$prevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'   # native stderr must not abort the probe
foreach ($cand in @(@{ Exe = 'py'; Args = @('-3') }, @{ Exe = 'python'; Args = @() })) {
    if (-not (Get-Command $cand.Exe -ErrorAction SilentlyContinue)) { continue }
    & $cand.Exe @($cand.Args) -c "import PyInstaller, PIL" *> $null
    if ($LASTEXITCODE -eq 0) { $PY = $cand.Exe; $pyArgs = $cand.Args; break }
}
$ErrorActionPreference = $prevEAP
if (-not $PY) { throw 'No Python with PyInstaller/Pillow found. Run: pip install pyinstaller pillow' }
Write-Host "Using: $PY $pyArgs"

if (-not (Test-Path -LiteralPath 'assets\dupclean.ico')) {
    Write-Host 'Generating icon...'
    & $PY @pyArgs .\tools\make_icon.py
}

Write-Host 'Running PyInstaller...'
& $PY @pyArgs -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --name dupclean `
    --icon assets\dupclean.ico `
    --version-file assets\version_info.txt `
    dupclean.py

if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

Copy-Item -LiteralPath 'dist\dupclean.exe' -Destination 'dupclean.exe' -Force
Remove-Item -LiteralPath 'build' -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath 'dist' -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath 'dupclean.spec' -Force -ErrorAction SilentlyContinue

$size = [math]::Round((Get-Item -LiteralPath 'dupclean.exe').Length / 1MB, 1)
Write-Host "Done: dupclean.exe ($size MB)"