param(
    [Parameter(Mandatory = $false)]
    [ValidateSet("starter", "all", "tiny", "base", "base.en", "small", "small.en", "medium", "large-v3-turbo", "large-v3", "nllb-200-distilled-600M")]
    [string]$Model = "starter",
    [string]$ModelsDir = "",
    [switch]$Portable,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ModelsDir)) {
    if ($Portable) {
        $ModelsDir = Join-Path (Split-Path -Parent $PSScriptRoot) "data\models"
    } else {
        $ModelsDir = Join-Path $env:APPDATA "RVL\models"
    }
}

$Catalog = [ordered]@{
    "tiny" = @{
        Name   = "Whisper Tiny (CTranslate2 INT8)"
        Repo   = "Systran/faster-whisper-tiny"
        Size   = "74.5 MB"
        Sha256 = "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "base" = @{
        Name   = "Whisper Base (CTranslate2 INT8)"
        Repo   = "Systran/faster-whisper-base"
        Size   = "141 MB"
        Sha256 = "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "base.en" = @{
        Name   = "Whisper Base.en (English Fast)"
        Repo   = "Systran/faster-whisper-base.en"
        Size   = "140.9 MB"
        Sha256 = "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "small" = @{
        Name   = "Whisper Small (CTranslate2 INT8)"
        Repo   = "Systran/faster-whisper-small"
        Size   = "464 MB"
        Sha256 = "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "small.en" = @{
        Name   = "Whisper Small.en (English Accurate)"
        Repo   = "Systran/faster-whisper-small.en"
        Size   = "463.6 MB"
        Sha256 = "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "medium" = @{
        Name   = "Whisper Medium (CTranslate2 INT8)"
        Repo   = "Systran/faster-whisper-medium"
        Size   = "1.43 GB"
        Sha256 = "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    }
    "large-v3-turbo" = @{
        Name   = "Whisper Large-v3 Turbo (Recommended)"
        Repo   = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
        Size   = "1.51 GB"
        Sha256 = "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"
        Files  = @("config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json")
    }
    "large-v3" = @{
        Name   = "Whisper Large-v3 (CTranslate2)"
        Repo   = "Systran/faster-whisper-large-v3"
        Size   = "2.88 GB"
        Sha256 = "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"
        Files  = @("config.json", "model.bin", "tokenizer.json", "vocabulary.json")
    }
    "nllb-200-distilled-600M" = @{
        Name   = "NLLB-200 Distilled 600M (CTranslate2 INT8)"
        Repo   = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
        Size   = "615 MB"
        Sha256 = "ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b"
        Files  = @("config.json", "model.bin", "sentencepiece.bpe.model", "shared_vocabulary.txt", "tokenizer.json")
    }
}

$Targets = switch ($Model) {
    "starter" { @("tiny", "base", "base.en", "nllb-200-distilled-600M") }
    "all"     { @($Catalog.Keys) }
    default   { @($Model) }
}

Write-Output "RVL AI Pack Downloader -> $ModelsDir"
if (-not $DryRun) {
    New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
}

foreach ($id in $Targets) {
    $spec = $Catalog[$id]
    $targetDir = Join-Path $ModelsDir $id
    $binPath = Join-Path $targetDir "model.bin"

    if (Test-Path $binPath) {
        $existingHash = (Get-FileHash -Path $binPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($existingHash -eq $spec.Sha256) {
            Write-Output "[OK] $id ($($spec.Size)) already installed and SHA-256 verified."
            continue
        }
    }

    if ($DryRun) {
        Write-Output "[DRY-RUN] Would download $id ($($spec.Size)) from https://huggingface.co/$($spec.Repo) -> $targetDir"
        continue
    }

    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    Write-Output "[DL] Downloading $($spec.Name) [$($spec.Size)]..."
    foreach ($file in $spec.Files) {
        $url = "https://huggingface.co/$($spec.Repo)/resolve/main/$file"
        $out = Join-Path $targetDir $file
        $tmp = "$out.part"
        Write-Output "     -> $file"
        Invoke-WebRequest -Uri $url -OutFile $tmp -Headers @{ "User-Agent" = "RVL-ModelDownloader" }
        Move-Item -Path $tmp -Destination $out -Force
    }

    $actual = (Get-FileHash -Path $binPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $spec.Sha256) {
        Remove-Item -Path $binPath -Force -ErrorAction SilentlyContinue
        throw "SHA-256 mismatch for $id! Expected $($spec.Sha256), got $actual"
    }
    Write-Output "[OK] $id verified ($actual)"
}

Write-Output "Done! Open RVL -> Preferences -> AI Pack, tick 'Enable AI Subtitles & Offline Translation Pack', and click OK."
