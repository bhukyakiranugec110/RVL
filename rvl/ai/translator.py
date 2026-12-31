"""Offline subtitle translation using NLLB-200 via CTranslate2 + SentencePiece (zero cloud APIs)."""

from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

from rvl.ai.model_manager import is_model_installed
from rvl.engine.subtitle_utils import SubtitleSegment, segments_to_srt

# Common NLLB-200 Flores language codes
NLLB_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("eng_Latn", "English"),
    ("spa_Latn", "Spanish"),
    ("fra_Latn", "French"),
    ("deu_Latn", "German"),
    ("ita_Latn", "Italian"),
    ("por_Latn", "Portuguese"),
    ("jpn_Jpan", "Japanese"),
    ("kor_Hang", "Korean"),
    ("zho_Hans", "Chinese (Simplified)"),
    ("hin_Deva", "Hindi"),
    ("tel_Telu", "Telugu"),
    ("tam_Taml", "Tamil"),
    ("ara_Arab", "Arabic"),
    ("rus_Cyrl", "Russian"),
)


def is_nllb_pack_available() -> bool:
    try:
        import ctranslate2  # noqa: F401
        import sentencepiece  # noqa: F401
        return True
    except ImportError:
        return False


class TranslateSignals(QObject):
    progress = Signal(int, str)
    finished = Signal(bool, str)  # ok, output_srt_path_or_error


class OfflineTranslateWorker(QRunnable):
    """Translates SubtitleSegments offline using local NLLB-200 CTranslate2 model."""

    def __init__(
        self,
        segments: list[SubtitleSegment],
        out_srt_path: str,
        models_dir: Path,
        nllb_model_id: str = "nllb-200-distilled-600M",
        src_lang: str = "eng_Latn",
        tgt_lang: str = "spa_Latn",
        device: str = "cpu",
    ) -> None:
        super().__init__()
        self.segments = segments
        self.out_srt_path = out_srt_path
        self.models_dir = models_dir
        self.nllb_model_id = nllb_model_id
        self.src_lang = src_lang
        self.tgt_lang = tgt_lang
        self.device = device
        self.signals = TranslateSignals()
        self.cancel_event = threading.Event()

    def run(self) -> None:
        if not is_nllb_pack_available():
            self.signals.finished.emit(False, "CTranslate2 / SentencePiece not installed.")
            return
        model_dir = self.models_dir / self.nllb_model_id
        if not is_model_installed(self.models_dir, self.nllb_model_id):
            self.signals.finished.emit(
                False,
                f"Offline translation model '{self.nllb_model_id}' not found in {self.models_dir}. Download or import it in Preferences -> AI Pack.",
            )
            return

        try:
            import ctranslate2
            import sentencepiece as spm

            self.signals.progress.emit(10, "Loading NLLB-200 model...")
            sp = spm.SentencePieceProcessor()
            sp_model = model_dir / "sentencepiece.bpe.model"
            if not sp_model.is_file():
                self.signals.finished.emit(False, "Missing sentencepiece.bpe.model in NLLB directory.")
                return
            sp.Load(str(sp_model))
            translator = ctranslate2.Translator(str(model_dir), device=self.device)

            total = max(1, len(self.segments))
            translated_segs: list[SubtitleSegment] = []
            batch_size = 16
            for i in range(0, len(self.segments), batch_size):
                if self.cancel_event.is_set():
                    self.signals.finished.emit(False, "Cancelled")
                    return
                batch = self.segments[i : i + batch_size]
                tokenized = [[self.src_lang, *sp.EncodeAsPieces(s.text), "</s>"] for s in batch]
                results = translator.translate_batch(
                    tokenized,
                    target_prefix=[[self.tgt_lang] for _ in batch],
                    beam_size=2,
                )
                for seg, res in zip(batch, results):
                    hyp = res.hypotheses[0] if res.hypotheses else []
                    if hyp and hyp[0] == self.tgt_lang:
                        hyp = hyp[1:]
                    out_txt = sp.DecodePieces(hyp).strip()
                    translated_segs.append(SubtitleSegment(seg.index, seg.start, seg.end, out_txt or seg.text))
                pct = min(98, 15 + int(((i + len(batch)) / total) * 83))
                self.signals.progress.emit(pct, f"Translated {min(i + len(batch), total)}/{total} cues...")

            Path(self.out_srt_path).write_text(segments_to_srt(translated_segs), encoding="utf-8")
            self.signals.progress.emit(100, "Translation saved")
            self.signals.finished.emit(True, self.out_srt_path)
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))
