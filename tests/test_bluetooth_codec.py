"""Codec and bitrate of the last step to the sound device."""

import sys

import pytest

from rvl.engine.bluetooth_codec import (
    CodecReading,
    _plausible_kbps,
    codec_name,
    decode_recording,
    describe_output,
    fixed_kbps,
    parse_alternative_driver,
    parse_events,
    record_codec,
    recording_command,
)

ADDR = 0xA1B2C3D4E5F6


def _codec(standard, vendor=0, vendor_codec=0, **more):
    return {"A2dpStandardCodecId": standard, "A2dpVendorId": vendor, "A2dpVendorCodecId": vendor_codec, **more}


AAC_EVENTS = [
    ("A2dpAvailableRemoteCodec", _codec(0, BTDeviceAddress=ADDR)),
    ("A2dpAvailableRemoteCodec", _codec(2, BTDeviceAddress=ADDR)),
    ("A2dpAvailableRemoteCodec", _codec(0xFF, 0x12D, 0xAA, BTDeviceAddress=ADDR)),
    ("AvdtpSetConfigInfo", _codec(2, ResultCode=0, SampleRate=48000, ChannelCount=2, BTDeviceAddressRemote=ADDR)),
    ("A2dpSetAacBitrate", {"AacBitrate": 256000, "AacSamplingFrequency": 48000, "AacNumChannels": 2}),
    ("A2dpStreaming", _codec(2, A2dpIsSink=0, BTDeviceAddress=ADDR, DurationInMilliseconds=5000)),
]


def test_names_and_bitrates():
    assert codec_name(0) == "SBC" and codec_name(2) == "AAC"
    assert codec_name(0xFF, 0x4F, 1) == "aptX" and codec_name(0xFF, 0x12D, 0xAA) == "LDAC"
    assert "Other codec" in codec_name(0xFF, 0x1234, 7)
    assert fixed_kbps("aptX", 48000) == 384 and fixed_kbps("aptX", 44100) == 353 and fixed_kbps("AAC", 48000) == 0
    assert _plausible_kbps(256000) == 256 and _plausible_kbps(328) == 328 and _plausible_kbps(3) == 0


def test_events_give_codec_bitrate_and_abilities():
    r = parse_events(AAC_EVENTS)
    assert (r.codec, r.kbps, r.sample_rate, r.supported) == ("AAC", 256, 48000, ["SBC", "AAC", "LDAC"])


def test_receiving_side_and_refused_settings_are_ignored():
    assert parse_events([("A2dpStreaming", _codec(2, A2dpIsSink=1, BTDeviceAddress=1))]).codec == ""
    assert parse_events([("AvdtpSetConfigInfo", _codec(2, ResultCode=41, BTDeviceAddressRemote=1))]).codec == ""


def test_bitrate_of_another_codec_is_not_used():
    events = [("A2dpSetAacBitrate", {"AacBitrate": 256000}), ("A2dpStreaming", _codec(0, A2dpIsSink=0, BTDeviceAddress=2))]
    r = parse_events(events)
    assert r.codec == "SBC" and r.kbps == 0


def test_alternative_driver_counts_only_when_open():
    assert parse_alternative_driver({"opened": 0, "codec": 4}) is None
    assert parse_alternative_driver({"opened": 1, "codec": 64}) is None
    r = parse_alternative_driver({"opened": 1, "codec": 4, "bitrate": 990})
    assert r.codec == "LDAC" and r.kbps == 990


def test_texts_for_every_kind_of_output():
    wired = describe_output(is_bluetooth=False, pcm_bitrate="3072 kbps", out_format="float", playing=True)
    assert wired["output_codec"].startswith("PCM") and wired["output_rate_str"] == "3072 kbps"
    assert describe_output(is_bluetooth=False, out_format="spdif-eac3")["output_codec"].startswith("Dolby Digital Plus")
    unknown = describe_output(is_bluetooth=True, enumerator="BTHENUM", pcm_bitrate="3072 kbps", playing=True)
    assert not unknown["output_codec_known"] and "3072" not in unknown["output_rate_str"]
    aac = describe_output(is_bluetooth=True, enumerator="BTHENUM", pcm_bitrate="3072 kbps", playing=True, reading=parse_events(AAC_EVENTS))
    assert aac["output_rate_str"] == "256 kbps" and "about 320" in aac["output_limit_str"] and aac["output_supports"] == "SBC, AAC, LDAC"
    ldac = describe_output(is_bluetooth=True, enumerator="BTHENUM", playing=True, reading=CodecReading("LDAC"))
    assert ldac["output_rate_str"] == "Up to 990 kbps"
    paused = describe_output(is_bluetooth=True, enumerator="BTHENUM", pcm_bitrate="0 kbps (Paused)", reading=CodecReading("AAC", 256))
    assert paused["output_rate_str"] == "0 kbps (Paused)" and paused["output_codec"] == "AAC"
    call = describe_output(is_bluetooth=True, enumerator="BTHHFENUM", mix_rate=16000, playing=True)
    assert call["output_codec"].startswith("mSBC")


@pytest.mark.parametrize(
    ("codec", "kbps", "rate", "shown", "limit"),
    [
        ("SBC", 328, 44100, "328 kbps", "328"),
        ("SBC", 0, 48000, "Up to 345 kbps", "345"),
        ("SBC", 357, 48000, "357 kbps", "357"),  # never a limit below the real value
        ("AAC", 256, 44100, "256 kbps", "about 320"),
        ("AAC", 0, 48000, "Up to 320 kbps", "about 320"),
        ("aptX", 0, 44100, "353 kbps", "353"),
        ("aptX", 0, 48000, "384 kbps", "384"),
        ("aptX LL", 0, 48000, "384 kbps", "384"),
        ("aptX HD", 0, 44100, "529 kbps", "529"),
        ("aptX HD", 0, 48000, "576 kbps", "576"),
        ("LDAC", 660, 96000, "660 kbps", "990"),
        ("LDAC", 0, 44100, "Up to 909 kbps", "909"),
        ("LDAC", 990, 48000, "990 kbps", "990"),
        ("aptX Adaptive", 0, 48000, "Not shared by Windows", ""),
        ("LHDC", 0, 48000, "Not shared by Windows", ""),
    ],
)
def test_bitrate_and_limit_of_every_bluetooth_codec(codec, kbps, rate, shown, limit):
    d = describe_output(is_bluetooth=True, enumerator="BTHENUM", playing=True, mix_rate=48000, reading=CodecReading(codec, kbps, rate))
    assert d["output_rate_str"] == shown and limit in d["output_limit_str"] and bool(limit) == bool(d["output_limit_str"])


@pytest.mark.parametrize(
    ("out_format", "pcm", "hw", "rate", "codec"),
    [
        ("float", "3072 kbps", (48000, 2, 24), "2304 kbps", "PCM, 48 kHz, 2 ch, 24-bit"),  # shared
        ("float", "3072 kbps", (44100, 2, 16), "1411 kbps", "PCM, 44.1 kHz, 2 ch, 16-bit"),
        ("float", "12288 kbps", (48000, 8, 24), "9216 kbps", "PCM, 48 kHz, 8 ch"),  # 7.1 over HDMI
        ("s24", "4608 kbps", (0, 0, 0), "4608 kbps", "PCM (not"),  # exclusive: RVL's own format reaches the device
        ("spdif-ac3", "448 kbps (Bitstream)", (48000, 2, 24), "448 kbps (Bitstream)", "Dolby Digital (sent"),
        ("spdif-truehd", "4200 kbps (Bitstream)", (48000, 2, 24), "4200 kbps (Bitstream)", "Dolby TrueHD"),
        ("spdif-dtshd", "3900 kbps (Bitstream)", (48000, 2, 24), "3900 kbps (Bitstream)", "DTS-HD"),
        ("spdif-dsd", "5645 kbps (Bitstream)", (0, 0, 0), "5645 kbps (Bitstream)", "DSD"),
    ],
)
def test_bitrate_of_every_wired_mode(out_format, pcm, hw, rate, codec):
    d = describe_output(is_bluetooth=False, out_format=out_format, pcm_bitrate=pcm, hw_format=hw, playing=True)
    assert d["output_rate_str"] == rate and d["output_codec"].startswith(codec)
    paused = describe_output(is_bluetooth=False, out_format=out_format, pcm_bitrate="0 kbps (Paused)", hw_format=hw)
    assert paused["output_rate_str"] == "0 kbps (Paused)"


def test_sbc_bitrate_comes_from_the_frames():
    events = [
        ("AvdtpSetConfigInfo", _codec(0, ResultCode=0, SampleRate=44100, BTDeviceAddressRemote=ADDR)),
        ("A2dpSetSbcBitrate", {"A2dpSbcBitRate": 41, "A2dpSbcFrameSize": 119, "A2dpSbcBlocks": 16, "BTDeviceAddress": ADDR}),
    ]
    assert parse_events(events).kbps == 328


def test_saved_reading_survives_and_bad_data_does_not_crash():
    r = parse_events(AAC_EVENTS)
    assert CodecReading.from_dict(r.as_dict()) == r
    for bad in (None, 5, {"kbps": "x"}, {"read_at": []}):
        assert CodecReading.from_dict(bad).codec == ""


def test_recording_uses_only_windows_tools(tmp_path):
    cmd = recording_command(tmp_path / "codec.etl")
    assert cmd.count("logman.exe") == 3 and "codec.etl" in cmd and "powershell" not in cmd.lower()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows event tracing")
def test_a_real_recording_file_is_decoded(tmp_path):
    from tests.etw_writer import write_trace

    types = {"A2dpStandardCodecId": "u8", "A2dpVendorId": "u32", "A2dpVendorCodecId": "u16", "ResultCode": "u8", "SampleRate": "i32", "ChannelCount": "i32"}
    types |= {"AacBitrate": "i32", "AacSamplingFrequency": "i32", "AacNumChannels": "i32", "A2dpIsSink": "bool32", "DurationInMilliseconds": "i64"}
    events = [(name, [(k, types.get(k, "u64"), v) for k, v in values.items()]) for name, values in AAC_EVENTS]
    started = []

    def start(etl):
        code = write_trace(str(etl), events)
        if code:
            pytest.skip(f"Windows did not allow a test recording ({code})")
        return lambda: True

    r = record_codec(lambda: started.append(1), start=start)
    assert started and (r.codec, r.kbps, r.supported) == ("AAC", 256, ["SBC", "AAC", "LDAC"])
    assert decode_recording(tmp_path / "missing.etl").codec == ""


def test_stats_show_codec_bitrate_and_the_detect_button():
    from PySide6.QtWidgets import QApplication

    from rvl.engine.track_formatter import format_expanded_status_details
    from rvl.ui.stats_overlay import StatsOverlayWidget

    _app = QApplication.instance() or QApplication([])
    panel = StatsOverlayWidget()
    base = {"idle": False, "output_active": True, "device_bitrate_str": "3072 kbps", "device_bits_per_sample": 32, "device_channels": 2}
    asked = []
    panel.codec_requested.connect(lambda: asked.append(1))
    try:
        unknown = describe_output(is_bluetooth=True, enumerator="BTHENUM", playing=True)
        panel.update_snapshot({**base, "is_bluetooth": True, **unknown})
        assert not panel.btn_codec.isHidden() and panel.btn_codec.text() == "Detect Bluetooth codec"
        assert "3072" not in panel._fields["audio_out"].text()
        panel.btn_codec.click()
        assert asked
        aac = describe_output(is_bluetooth=True, enumerator="BTHENUM", playing=True, reading=parse_events(AAC_EVENTS))
        snap = {**base, "is_bluetooth": True, **aac}
        panel.update_snapshot(snap)
        assert panel._fields["out_codec"].text() == "AAC" and "256 kbps" in panel._fields["out_rate"].text()
        popup = format_expanded_status_details(snap)["device_metrics_line"]
        assert "Audio Output Bitrate: 256 kbps" in popup and "Bluetooth Codec: AAC" in popup
        wired = describe_output(is_bluetooth=False, pcm_bitrate="3072 kbps", playing=True)
        panel.update_snapshot({**base, "is_bluetooth": False, **wired})
        assert panel.btn_codec.isHidden() and "3072 kbps" in panel._fields["out_rate"].text()
    finally:
        panel.close()


def test_cover_never_hides_the_title_when_buttons_are_taller():
    from PySide6.QtWidgets import QApplication

    from rvl.ui.audio_view import AudioOnlyView

    app = QApplication.instance() or QApplication([])
    before = app.styleSheet()
    view = AudioOnlyView()
    try:
        app.setStyleSheet("QPushButton { min-height: 50px; }")  # what Touch Mode does
        view.show()
        for w, h in ((960, 540), (1100, 700), (1280, 720), (1360, 860)):
            view.resize(w, h)
            for _ in range(4):
                app.processEvents()
            title_top = view.title_lbl.mapTo(view.hero_frame, view.title_lbl.rect().topLeft()).y()
            assert view.hero_cover.geometry().bottom() <= title_top + 2, (w, h)
    finally:
        view.close()
        app.setStyleSheet(before)


def test_call_mode_never_guesses_a_bitrate():
    for rate, codec, shown in ((8000, "CVSD", "64 kbps"), (16000, "mSBC", "64 kbps"), (32000, "Call codec", "Not shared by Windows")):
        d = describe_output(is_bluetooth=True, enumerator="BTHHFENUM", mix_rate=rate, playing=True)
        assert d["output_codec"] == f"{codec} (call mode)" and d["output_rate_str"] == shown
