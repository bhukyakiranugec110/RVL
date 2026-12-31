$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent $PSScriptRoot
$out = Join-Path $proj "test_media"
New-Item -ItemType Directory -Force -Path $out | Out-Null

# 1. Standard H.264 720p testsrc + AAC + external SRT
ffmpeg -y -f lavfi -i "testsrc=size=1280x720:rate=30:duration=4" -f lavfi -i "sine=frequency=440:duration=4" `
  -c:v libx264 -pix_fmt yuv420p -c:a aac (Join-Path $out "sample_testsrc.mp4")

@"
1
00:00:00,200 --> 00:00:02,000
RVL Subtitle Test (Line 1)

2
00:00:02,100 --> 00:00:03,800
libass + libmpv gpu-next rendering
"@ | Set-Content -Path (Join-Path $out "sample_testsrc.srt") -Encoding UTF8

# 2. HDR10-tagged 10-bit HEVC (1080p)
ffmpeg -y -f lavfi -i "testsrc2=size=1920x1080:rate=30:duration=3" -f lavfi -i "sine=frequency=528:duration=3" `
  -c:v libx265 -pix_fmt yuv420p10le -tag:v hvc1 `
  -x265-params "hdr-opt=1:repeat-headers=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400" `
  -color_primaries bt2020 -color_trc smpte2084 -colorspace bt2020nc `
  -c:a aac (Join-Path $out "sample_hdr10_hevc.mp4")

# 3. 4K60 10-bit HEVC HDR10 stress clip (3 seconds)
ffmpeg -y -f lavfi -i "testsrc2=size=3840x2160:rate=60:duration=3" `
  -c:v libx265 -preset ultrafast -pix_fmt yuv420p10le `
  -x265-params "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:max-cll=1000,400" `
  -color_primaries bt2020 -color_trc smpte2084 -colorspace bt2020nc `
  (Join-Path $out "sample_4k60_hevc_hdr10.mkv")

# 4. Lossless FLAC 24-bit / 96 kHz stereo
ffmpeg -y -f lavfi -i "sine=frequency=432:sample_rate=96000:duration=3" `
  -ac 2 -c:a flac -sample_fmt s32 -bits_per_raw_sample 24 `
  -metadata title="RVL Reference Tone" -metadata artist="RVL Audio Lab" -metadata album="Bit-Perfect Suite" `
  (Join-Path $out "sample_lossless_24_96.flac")

# 5. Lossless FFV1 10-bit 4:4:4 + 24-bit PCM
ffmpeg -y -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=3" -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=3" `
  -c:v ffv1 -level 3 -pix_fmt yuv444p10le -c:a pcm_s24le `
  (Join-Path $out "sample_lossless_ffv1.mkv")

Write-Output "Generated all test media in $out"
Get-ChildItem $out -File | Select-Object Name, Length
