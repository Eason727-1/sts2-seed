param(
    [string]$PythonExe = "python",
    [string]$OutputDir = "$env:USERPROFILE\Desktop\STS2-Roll-Tool"
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvDir = Join-Path $projectRoot ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$distDir = Join-Path $projectRoot "dist"
$buildDir = Join-Path $projectRoot "build"
$specPath = Join-Path $projectRoot "sts2-roll-tool.spec"
$entryScript = Join-Path $projectRoot "launch_gui.py"

if (-not (Test-Path $venvPython)) {
    & $PythonExe -m venv $venvDir
}

& $venvPython -m pip install --upgrade pip
& $venvPython -m pip install -e .
& $venvPython -m pip install pyinstaller

if (Test-Path $distDir) {
    Remove-Item -LiteralPath $distDir -Recurse -Force
}

if (Test-Path $buildDir) {
    Remove-Item -LiteralPath $buildDir -Recurse -Force
}

if (Test-Path $specPath) {
    Remove-Item -LiteralPath $specPath -Force
}

& $venvPython -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onefile `
    --name "STS2 Roll Tool" `
    --add-data "$projectRoot\locale-zh-messages.js;." `
    --add-data "$projectRoot\assets;assets" `
    --paths "$projectRoot\src" `
    $entryScript

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
Copy-Item -LiteralPath (Join-Path $distDir "STS2 Roll Tool.exe") -Destination (Join-Path $OutputDir "STS2 Roll Tool.exe") -Force

Write-Host "Built executable:"
Write-Host (Join-Path $OutputDir "STS2 Roll Tool.exe")
