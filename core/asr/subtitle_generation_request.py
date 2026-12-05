from dataclasses import dataclass
from typing import Optional


@dataclass
class SubtitleGenerationRequest:
    """Input contract for one subtitle generation run.

    ``batch_duration_ms`` is retained as a deprecated input-only compatibility
    field so checkpoints and integrations created before the batching-mode
    migration can still be resumed safely.
    """

    request_id: str
    project_id: str
    source_fingerprint: str
    video_path: str
    model_size: str
    compute_type: str
    language: Optional[str]  # None means auto-detect.
    use_vad: bool
    min_silence_ms: int
    word_timestamps: bool
    batch_mode: str = "time"
    batch_size_value: int = 5
    overlap_ms: int = 2000
    batch_duration_ms: Optional[int] = None
    prompt_context: str = ""
    range_start_ms: Optional[int] = None
    range_end_ms: Optional[int] = None
    audio_boost: bool = False
    condition_on_previous_text: bool = True
    vad_threshold: Optional[float] = None
    vad_speech_pad_ms: Optional[int] = None
    vad_max_speech_duration_s: Optional[float] = None
    min_speech_duration_ms: Optional[int] = None
    no_speech_threshold: Optional[float] = None
    log_prob_threshold: Optional[float] = None
    speech_filter: bool = False
    moan_filter: bool = False
    hotwords: str = ""
    reference_context: str = ""
    patience: Optional[float] = None
    hallucination_silence_threshold: Optional[float] = None
    direct_segment_asr: bool = False

    def __post_init__(self) -> None:
        if self.batch_mode not in {"time", "segments"}:
            raise ValueError("batch_mode must be 'time' or 'segments'")
        if self.batch_size_value <= 0:
            raise ValueError("batch_size_value must be positive")
        if (self.range_start_ms is None) != (self.range_end_ms is None):
            raise ValueError("range_start_ms and range_end_ms must be provided together")

        # Migrate the former ``batch_duration_ms`` contract when an old
        # request/checkpoint is loaded without explicit batching fields.
        if self.batch_duration_ms is not None and self.batch_mode == "time":
            if self.batch_size_value == 5:
                self.batch_size_value = max(
                    1, (int(self.batch_duration_ms) + 59999) // 60000
                )
