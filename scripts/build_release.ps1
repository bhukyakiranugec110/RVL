param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent $PSScriptRoot
$py = Join-Path $proj ".venv\Scripts\python.exe"
$distRoot = Join-Path $proj "dist"
$distApp = Join-Path $distRoot "RVL"
$exePath = Join-Path $distApp "RVL.exe"
$downloadsUpdater = Join-Path $env:USERPROFILE "Downloads\update.exe"

Write-Output "0. Cleaning stale .zip archives in dist\..."
if (Test-Path $distRoot) {
    Get-ChildItem -Path $distRoot -Filter "*.zip" -File -ErrorAction SilentlyContinue | Remove-Item -Force
}

Write-Output "1. Running unit/UI pytest suite..."
$installerTest = Join-Path $proj "tests\test_installer_package.py"
if ($SkipTests) {
    Write-Output "   (skipped: -SkipTests)"
} else {
    & $py -m pytest -p no:faulthandler -v (Join-Path $proj "tests") "--ignore=$installerTest"
    if ($LASTEXITCODE -ne 0) { throw "Tests failed!" }
}

Write-Output "2. Checking for running RVL processes under dist\RVL\..."
$distPrefix = ([System.IO.Path]::GetFullPath($distApp)).TrimEnd('\', '/') + '\'
foreach ($procName in @("RVL", "ffmpeg", "ffprobe")) {
    Get-Process -Name $procName -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            $modPath = [System.IO.Path]::GetFullPath($_.MainModule.FileName)
            if ($modPath.StartsWith($distPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                Write-Output "Terminating locked process $($_.ProcessName) (PID $($_.Id)) at $modPath"
                $_.Kill()
                [void]$_.WaitForExit(3000)
            }
        } catch {
            # Ignore access-denied or already-exited processes
        }
    }
}

Write-Output "3. Building PyInstaller onedir dist..."
Set-Location $proj
& $py -m PyInstaller --noconfirm --clean (Join-Path $proj "RVL.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed!" }

if (-not (Test-Path $exePath)) { throw "Missing $exePath" }

Write-Output "4. Packing dist\RVL\* into GZip binary payload (build\rvl_payload.pak)..."
$buildDir = Join-Path $proj "build"
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
$pakPath = Join-Path $buildDir "rvl_payload.pak"
if (Test-Path $pakPath) { Remove-Item $pakPath -Force }

$distAppFull = ([System.IO.Path]::GetFullPath($distApp)).TrimEnd('\', '/') + '\'
$payloadFiles = Get-ChildItem -Path $distApp -Recurse -File | Sort-Object FullName
if ($payloadFiles.Count -eq 0) { throw "No files found under $distApp" }

$fsOut = [System.IO.File]::Open($pakPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
try {
    $gz = New-Object System.IO.Compression.GZipStream($fsOut, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    try {
        $bw = New-Object System.IO.BinaryWriter($gz, [System.Text.Encoding]::UTF8, $true)
        try {
            $magic = [System.Text.Encoding]::ASCII.GetBytes("RVLPAK1")
            $bw.Write($magic)
            $bw.Write([uint32]$payloadFiles.Count)

            $buf = New-Object byte[] 65536
            foreach ($f in $payloadFiles) {
                $full = [System.IO.Path]::GetFullPath($f.FullName)
                $rel = $full.Substring($distAppFull.Length)
                $relBytes = [System.Text.Encoding]::UTF8.GetBytes($rel)
                $bw.Write([int32]$relBytes.Length)
                $bw.Write($relBytes)
                $bw.Write([int64]$f.Length)

                $fsIn = [System.IO.File]::Open($full, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
                try {
                    while (($read = $fsIn.Read($buf, 0, $buf.Length)) -gt 0) {
                        $bw.Write($buf, 0, $read)
                    }
                } finally {
                    $fsIn.Dispose()
                }
            }
            $bw.Flush()
        } finally {
            $bw.Dispose()
        }
    } finally {
        $gz.Dispose()
    }
} finally {
    $fsOut.Dispose()
}
Write-Output ("Packed {0} files into {1} ({2:N0} bytes)" -f $payloadFiles.Count, $pakPath, (Get-Item $pakPath).Length)

Write-Output "5. Building standalone update.exe and native RVL-Setup.exe (zero .zip)..."
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { throw "Missing C# compiler at $csc" }

$setupIcon = Join-Path $proj "assets\icons\rvl.ico"
$updaterSource = Join-Path $proj "installer\rvl_updater.cs"
$updaterExePath = Join-Path $distRoot "update.exe"
if (Test-Path $updaterExePath) { Remove-Item $updaterExePath -Force }

& $csc /nologo /optimize+ /platform:x64 /target:winexe "/win32icon:$setupIcon" `
    "/resource:$pakPath,RVL.Payload.pak" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
    "/out:$updaterExePath" $updaterSource
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $updaterExePath)) {
    throw "Failed to compile update.exe"
}

$downloadsDir = Split-Path -Parent $downloadsUpdater
if (-not (Test-Path $downloadsDir)) { New-Item -ItemType Directory -Force -Path $downloadsDir | Out-Null }
Copy-Item -Path $updaterExePath -Destination $downloadsUpdater -Force
Write-Output "Copied standalone updater to $downloadsUpdater"

$setupSource = Join-Path $proj "installer\rvl_setup.cs"
$uninstallerStubPath = Join-Path $buildDir "RVL-Uninstaller.exe"
if (Test-Path $uninstallerStubPath) { Remove-Item $uninstallerStubPath -Force }
& $csc /nologo /optimize+ /platform:x64 /target:winexe "/win32icon:$setupIcon" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
    "/out:$uninstallerStubPath" $setupSource
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $uninstallerStubPath)) {
    throw "Failed to compile RVL-Uninstaller.exe stub"
}

$setupExePath = Join-Path $distRoot "RVL-Setup.exe"
if (Test-Path $setupExePath) { Remove-Item $setupExePath -Force }
& $csc /nologo /optimize+ /platform:x64 /target:winexe "/win32icon:$setupIcon" `
    "/resource:$pakPath,RVL.Payload.pak" `
    "/resource:$uninstallerStubPath,RVL.Uninstaller.exe" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
    "/out:$setupExePath" $setupSource
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $setupExePath)) {
    throw "Failed to compile standalone RVL-Setup.exe"
}

$downloadsSetup = Join-Path $downloadsDir "RVL-Setup.exe"
Copy-Item -Path $setupExePath -Destination $downloadsSetup -Force
Write-Output "Copied standalone installer to $downloadsSetup"

$iscc = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($iscc) {
    Write-Output "6. Compiling Inno Setup installer with $iscc..."
    & $iscc (Join-Path $proj "installer\RVL.iss")
} else {
    Write-Output "6. Inno Setup 6 (ISCC.exe) not installed; installer script ready at installer\RVL.iss"
}

$remainingZips = Get-ChildItem -Path $distRoot -Filter "*.zip" -File -ErrorAction SilentlyContinue
if ($remainingZips) {
    throw "Unexpected .zip archives found in dist\: $($remainingZips.Name -join ', ')"
}

Write-Output "7. Generating SHA256SUMS.txt (non-zip artifacts only)..."
$checksums = @()
foreach ($target in @($exePath, $updaterExePath, $setupExePath, (Join-Path $distRoot "RVL-Setup-x64.exe"))) {
    if (Test-Path $target) {
        $h = (Get-FileHash -Path $target -Algorithm SHA256).Hash.ToLowerInvariant()
        $name = Split-Path -Leaf $target
        $checksums += "$h  $name"
    }
}
$sumPath = Join-Path $distRoot "SHA256SUMS.txt"
$checksums | Set-Content -Path $sumPath -Encoding UTF8

Write-Output "8. Running standalone updater & no-zip verification tests..."
if ($SkipTests) {
    Write-Output "   (skipped: -SkipTests)"
} else {
    & $py -m pytest -p no:faulthandler -v $installerTest
    if ($LASTEXITCODE -ne 0) { throw "Installer/updater package tests failed!" }
}

Write-Output "Release artifacts in dist\:"
Get-ChildItem $distRoot | Select-Object Name, Length
Get-Content $sumPath
