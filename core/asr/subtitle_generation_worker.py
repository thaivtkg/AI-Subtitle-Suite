from typing import Callable

from PySide6.QtCore import QThread, Signal

from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.subtitle_generation_request import SubtitleGenerationRequest


class SubtitleGenerationWorker(QThread):
    """Runs one batch only and returns data to the owner thread for validation/commit."""

    batch_success_signal = Signal(object, object)
    batch_progress_signal = Signal(int, int)
    segment_streamed_signal = Signal(object, dict)
    error_signal = Signal(str)

    def __init__(
        self,
        request: SubtitleGenerationRequest,
        batch: SubtitleGenerationBatch,
        whisper_service: FasterWhisperService,
    ):
        super().__init__()
        self.request = request
        self.batch = batch
        self.whisper_service = whisper_service
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    def run(self) -> None:
        try:
            if self._is_cancelled:
                return
            if hasattr(self.whisper_service, "is_loaded"):
                if not self.whisper_service.is_loaded(self.request.model_size, self.request.compute_type):
                    self.whisper_service.load_model(self.request.model_size, self.request.compute_type)
            elif hasattr(self.whisper_service, "load_model"):
                self.whisper_service.load_model(self.request.model_size, self.request.compute_type)
            if self._is_cancelled:
                return
            register_cb = getattr(
                self.whisper_service, "set_batch_progress_callback", None
            )
            register_seg_cb = getattr(
                self.whisper_service, "set_segment_stream_callback", None
            )
            if callable(register_cb):
                register_cb(self.batch_progress_signal.emit)
            if callable(register_seg_cb):
                register_seg_cb(lambda seg: self.segment_streamed_signal.emit(self.batch, seg))
            try:
                result = self.whisper_service.transcribe_batch(
                    self.request, self.batch, lambda: self._is_cancelled
                )
            finally:
                if callable(register_cb):
                    register_cb(None)
                if callable(register_seg_cb):
                    register_seg_cb(None)
            if self._is_cancelled:
                return
            if result.error:
                self.error_signal.emit(
                    f"Batch {self.batch.batch_id} failed: {result.error}"
                )
                return
            self.batch_success_signal.emit(self.batch, result)
        except Exception as exc:
            self.error_signal.emit(f"Batch {self.batch.batch_id} failed: {exc}")
