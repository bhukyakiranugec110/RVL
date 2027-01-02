# Downloads the exact libmpv and FFmpeg builds RVL uses into bin\ and checks each download's SHA-256.
# Files already in bin\ are kept. Use -Force to fetch them again.
param([switch]$Force)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$proj = Split-Path -Parent $PSScriptRoot
$bin = Join-Path $proj "bin"
$work = Join-Path $proj "build\downloads"

$packages = @(
    @{  # mpv v0.42.0-248-g97f1d5071, GPL build
        Url    = "https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261204/mpv-dev-x86_64-20261204-git-97f1d50712.7z"
        Sha256 = "eab23d8f7ccdc68e09c12372338a23fee8e279e6f74ddccc5b449cf2919ad201"
        Files  = @("libmpv-2.dll")
    },
    @{  # FFmpeg 9.1 full GPL build. "bin\ffmpeg.exe -version" prints every build flag.
        Url    = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-full_build.7z"
        Sha256 = "1a86f2c8b51b4990ae9a0b0f8bd4f345f5c79389d293ac3fda128a58ec507b16"
        Files  = @("ffmpeg.exe", "ffprobe.exe")
    }
)

$sevenZip = @("$env:ProgramFiles\7-Zip\7z.exe", "${env:ProgramFiles(x86)}\7-Zip\7z.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
New-Item -ItemType Directory -Force -Path $bin, $work | Out-Null

foreach ($p in $packages) {
    $missing = @($p.Files | Where-Object { $Force -or -not (Test-Path (Join-Path $bin $_)) })
    if ($missing.Count -eq 0) { Write-Output "Already in bin\: $($p.Files -join ', ')"; continue }

    $name = Split-Path -Leaf $p.Url
    $archive = Join-Path $work $name
    Write-Output "Downloading $name..."
    Invoke-WebRequest -Uri $p.Url -OutFile $archive -UseBasicParsing
    $got = (Get-FileHash -Path $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($got -ne $p.Sha256) {
        Remove-Item $archive -Force
        throw "$name does not match its expected SHA-256 (got $got). Nothing was installed."
    }

    $out = Join-Path $work ([IO.Path]::GetFileNameWithoutExtension($name))
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    if ($sevenZip) { & $sevenZip x $archive "-o$out" -y | Out-Null } else { & "$env:SystemRoot\System32\tar.exe" -xf $archive -C $out }
    if ($LASTEXITCODE -ne 0) { throw "Could not unpack $name. Install 7-Zip and run this again." }
    foreach ($f in $missing) {
        $src = Get-ChildItem -Path $out -Recurse -File -Filter $f | Select-Object -First 1
        if (-not $src) { throw "$f is not inside $name" }
        Copy-Item $src.FullName (Join-Path $bin $f) -Force
        Write-Output "Ready: bin\$f"
    }
}
