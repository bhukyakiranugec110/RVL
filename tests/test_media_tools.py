import subprocess
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from rvl.engine import ffmpeg_tools as ft
from rvl.engine.dll_loader import find_ffmpeg_executable
from rvl.ui.dialogs.media_tools_dialog import MediaToolsDialog


class _Player:
    def __init__(self) -> None:
        self.captured: list[str] = []

    def get_prop(self, _name, default=None):
        return default

    def capture_frame_to_file(self, path) -> bool:
        self.captured.append(str(path))
        Path(path).write_bytes(b"frame")
        return True


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    out = tmp_path / "clip.mkv"
    cmd = [find_ffmpeg_executable("ffmpeg.exe"), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=321x181:r=24:d=1"]
    cmd += ["-f", "lavfi", "-i", "sine=d=1", "-af", "aformat=channel_layouts=5.1(side)", "-c:a", "ac3", "-c:v", "ffv1", "-pix_fmt", "yuv444p", str(out)]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, timeout=30)
    return out


def _run(cmd: list[str], out: Path) -> tuple[bool, str]:
    result: list[tuple[bool, str]] = []
    job = ft.FFmpegJobRunner(cmd, 1.0, str(out))
    job.signals.finished.connect(lambda ok, msg: result.append((ok, msg)))
    job.run()
    return result[0]


@pytest.mark.parametrize(
    ("preset", "audio", "name"),
    [("mp4_h264", "aac", "a.mp4"), ("mp4_h264", "opus", "b.mp4"), ("webm_vp9", "aac", "c.webm")],
)
def test_default_conversions_work_on_this_pc(clip: Path, tmp_path: Path, preset: str, audio: str, name: str) -> None:
    out = tmp_path / name
    spec = ft.ConvertSpec(str(clip), str(out), preset=preset, audio_codec=audio)
    ok, msg = _run(ft.build_convert_command(spec), out)
    assert ok, msg
    assert out.stat().st_size > 500


def test_only_encoders_that_work_are_offered() -> None:
    ffmpeg = find_ffmpeg_executable("ffmpeg.exe")
    for encoders in ft.detect_available_hw_encoders().values():
        for name in encoders[1:]:
            assert ft._encoder_works(ffmpeg, name)


def test_failed_job_leaves_an_existing_file_alone(tmp_path: Path) -> None:
    bad, out = tmp_path / "bad.mkv", tmp_path / "old.mp4"
    bad.write_bytes(b"junk" * 500)
    out.write_bytes(b"keep me")
    ok, msg = _run(ft.build_trim_command(str(bad), str(out), 0, 1), out)
    assert not ok and "damaged" in msg
    assert out.read_bytes() == b"keep me"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.mkv", "old.mp4"]


def test_frame_compare_never_writes_to_the_users_picture(app, tmp_path: Path, monkeypatch) -> None:
    mine = tmp_path / "mine.png"
    mine.write_bytes(b"my picture")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(mine), "")))
    player = _Player()
    dlg = MediaToolsDialog(player)  # type: ignore[arg-type]
    dlg._load_cmp_source("b")
    dlg._capture_cur_b()
    assert mine.read_bytes() == b"my picture"
    assert str(mine) not in player.captured
    dlg._run_trim()
    assert "source file" in dlg.lbl_status.text()
    dlg.dispose()
