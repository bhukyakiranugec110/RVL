$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$distDir = Join-Path $proj "dist\RVL"
$stage = Join-Path $proj "build\msix_stage"
if (-not (Test-Path (Join-Path $distDir "RVL.exe"))) {
    throw "Build dist\RVL\RVL.exe first via scripts\build_release.ps1"
}

New-Item -ItemType Directory -Force -Path $stage, (Join-Path $stage "Assets") | Out-Null
Copy-Item "$distDir\*" $stage -Recurse -Force
Copy-Item (Join-Path $PSScriptRoot "AppxManifest.xml") (Join-Path $stage "AppxManifest.xml") -Force

# Generate required Store visual assets from assets\icons\rvl_256.png
& (Join-Path $proj ".venv\Scripts\python.exe") -c "
from PIL import Image
from pathlib import Path
src = Image.open(r'$proj\assets\icons\rvl_256.png').convert('RGBA')
assets = Path(r'$stage\Assets')
src.resize((44, 44)).save(assets / 'Square44x44Logo.png')
src.resize((50, 50)).save(assets / 'StoreLogo.png')
src.resize((150, 150)).save(assets / 'Square150x150Logo.png')
wide = Image.new('RGBA', (310, 150), (0, 0, 0, 255))
icon = src.resize((110, 110))
wide.paste(icon, (100, 20), icon)
wide.save(assets / 'Wide310x150Logo.png')
"

$makeappx = Get-Command makeappx.exe -ErrorAction SilentlyContinue
if ($makeappx) {
    $outMsix = Join-Path $proj "dist\RVL-x64.msix"
    & $makeappx.Source pack /d $stage /p $outMsix /o
    Write-Output "Built MSIX: $outMsix"
} else {
    Write-Output "MSIX staging ready at $stage (install Windows SDK makeappx.exe to pack .msix)"
}
