"""Offline AI model catalog, user-initiated download with SHA-256 verification, and manual disk import."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import threading
import urllib.request

from PySide6.QtCore import QObject, QRunnable, Signal


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    kind: str  # whisper | nllb
    display_name: str
    repo_id: str
    total_size_label: str
    model_bin_size: int
    model_bin_sha256: str
    files: tuple[str, ...]

    @property
    def source_url(self) -> str:
        return f"https://huggingface.co/{self.repo_id}"


MODEL_CATALOG: dict[str, ModelSpec] = {
    "tiny": ModelSpec(
        model_id="tiny",
        kind="whisper",
        display_name="Whisper Tiny (CTranslate2)",
        repo_id="Systran/faster-whisper-tiny",
        total_size_label="74.5 MB",
        model_bin_size=75_538_270,
        model_bin_sha256="dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "base": ModelSpec(
        model_id="base",
        kind="whisper",
        display_name="Whisper Base (CTranslate2)",
        repo_id="Systran/faster-whisper-base",
        total_size_label="141 MB",
        model_bin_size=145_217_532,
        model_bin_sha256="d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "base.en": ModelSpec(
        model_id="base.en",
        kind="whisper",
        display_name="Whisper Base.en (English Fast)",
        repo_id="Systran/faster-whisper-base.en",
        total_size_label="140.9 MB",
        model_bin_size=145_216_508,
        model_bin_sha256="2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "small": ModelSpec(
        model_id="small",
        kind="whisper",
        display_name="Whisper Small (CTranslate2)",
        repo_id="Systran/faster-whisper-small",
        total_size_label="464 MB",
        model_bin_size=483_546_902,
        model_bin_sha256="3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "small.en": ModelSpec(
        model_id="small.en",
        kind="whisper",
        display_name="Whisper Small.en (English Accurate)",
        repo_id="Systran/faster-whisper-small.en",
        total_size_label="463.6 MB",
        model_bin_size=483_545_366,
        model_bin_sha256="62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "medium": ModelSpec(
        model_id="medium",
        kind="whisper",
        display_name="Whisper Medium (CTranslate2)",
        repo_id="Systran/faster-whisper-medium",
        total_size_label="1.43 GB",
        model_bin_size=1_527_906_378,
        model_bin_sha256="9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.txt"),
    ),
    "large-v3-turbo": ModelSpec(
        model_id="large-v3-turbo",
        kind="whisper",
        display_name="Whisper Large-v3 Turbo (Recommended)",
        repo_id="mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        total_size_label="1.51 GB",
        model_bin_size=1_617_884_929,
        model_bin_sha256="e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
        files=("config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json"),
    ),
    "large-v3": ModelSpec(
        model_id="large-v3",
        kind="whisper",
        display_name="Whisper Large-v3 (CTranslate2)",
        repo_id="Systran/faster-whisper-large-v3",
        total_size_label="2.88 GB",
        model_bin_size=3_087_284_237,
        model_bin_sha256="69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1",
        files=("config.json", "model.bin", "tokenizer.json", "vocabulary.json"),
    ),
    "nllb-200-distilled-600M": ModelSpec(
        model_id="nllb-200-distilled-600M",
        kind="nllb",
        display_name="NLLB-200 Distilled 600M (CTranslate2 INT8)",
        repo_id="JustFrederik/nllb-200-distilled-600M-ct2-int8",
        total_size_label="615 MB",
        model_bin_size=622_595_991,
        model_bin_sha256="ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b",
        files=("config.json", "model.bin", "sentencepiece.bpe.model", "shared_vocabulary.txt", "tokenizer.json"),
    ),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_model_installed(models_dir: Path, model_id: str) -> bool:
    mdir = models_dir / model_id
    return (mdir / "model.bin").is_file() and (mdir / "config.json").is_file()


def import_local_model_folder(src_folder: str | Path, models_dir: Path, model_id: str) -> Path:
    """Import a manually downloaded CTranslate2 model directory from disk (zero network calls)."""
    src = Path(src_folder)
    if not src.is_dir() or not (src / "model.bin").is_file():
        raise ValueError("Selected folder must contain a valid CTranslate2 model.bin")
    dst = models_dir / model_id
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.is_file():
            shutil.copy2(item, dst / item.name)
    return dst


class _DownloadSignals(QObject):
    progress = Signal(int, str)  # 0..100, status
    finished = Signal(bool, str)


class ModelDownloadWorker(QRunnable):
    """User-initiated model downloader in Settings with SHA-256 verification and cancel support."""

    def __init__(self, spec: ModelSpec, models_dir: Path) -> None:
        super().__init__()
        self.spec = spec
        self.models_dir = models_dir
        self.signals = _DownloadSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        target_dir = self.models_dir / self.spec.model_id
        target_dir.mkdir(parents=True, exist_ok=True)
        total_files = len(self.spec.files)
        try:
            for idx, fname in enumerate(self.spec.files):
                if self.cancel_event.is_set():
                    self.signals.finished.emit(False, "Cancelled")
                    return
                url = f"https://huggingface.co/{self.spec.repo_id}/resolve/main/{fname}"
                dst = target_dir / fname
                tmp = dst.with_suffix(dst.suffix + ".part")
                self.signals.progress.emit(int((idx / total_files) * 100), f"Downloading {fname}...")
                req = urllib.request.Request(url, headers={"User-Agent": "RVL-ModelDownloader"})
                with urllib.request.urlopen(req, timeout=30) as resp, tmp.open("wb") as out_f:
                    total_bytes = int(resp.headers.get("Content-Length") or 0)
                    downloaded = 0
                    while True:
                        if self.cancel_event.is_set():
                            out_f.close()
                            tmp.unlink(missing_ok=True)
                            self.signals.finished.emit(False, "Cancelled")
                            return
                        buf = resp.read(256 * 1024)
                        if not buf:
                            break
                        out_f.write(buf)
                        downloaded += len(buf)
                        if fname == "model.bin" and total_bytes > 0:
                            pct = min(95, int((downloaded / total_bytes) * 90))
                            self.signals.progress.emit(pct, f"Downloading model.bin ({downloaded // (1024*1024)}/{total_bytes // (1024*1024)} MB)")
                tmp.replace(dst)

            # Verify SHA-256 of model.bin
            self.signals.progress.emit(96, "Verifying SHA-256 checksum...")
            model_bin = target_dir / "model.bin"
            actual = sha256_file(model_bin)
            if actual.lower() != self.spec.model_bin_sha256.lower():
                model_bin.unlink(missing_ok=True)
                self.signals.finished.emit(
                    False,
                    f"SHA-256 mismatch for {self.spec.model_id}: expected {self.spec.model_bin_sha256}, got {actual}",
                )
                return

            self.signals.progress.emit(100, "Installed & verified")
            self.signals.finished.emit(True, str(target_dir))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))
