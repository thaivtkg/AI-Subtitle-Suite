from dataclasses import dataclass
from typing import Optional


@dataclass
class TimingRunRequest:
    """Gói dữ liệu cấu hình để ném cho TimingBatchWorker thực thi"""
    video_path: str
    start_ms: int
    target_segment_count: int
    
    # Cấu hình an toàn cho Whisper Chunking
    overlap_ms: int = 800  # Lùi lại 800ms để bắt câu nói bị cắt ngang
    max_window_ms: int = 120000  # Tối đa 2 phút mỗi lần quét để tránh treo vô hạn nếu video im lặng
    
    # AI Config
    model_size: str = "base"
    compute_type: str = "float16"
    use_vad: bool = True
    min_silence_ms: int = 500
    fix_overlap: bool = True
    overlap_gap_ms: int = 50
    music_mode: bool = False
    language: Optional[str] = None
    vad_preset: Optional[str] = None
    vad_threshold: Optional[float] = None
    vad_speech_pad_ms: Optional[int] = None
    vad_max_speech_duration_s: Optional[float] = None
    min_speech_duration_ms: Optional[int] = None
    start_segment_index: int = 1
    speech_filter: bool = False
    moan_filter: bool = False
    initial_prompt: str = ""
    hotwords: str = ""
    patience: Optional[float] = None
    hallucination_silence_threshold: Optional[float] = None
    tail_pad_ms: int = 0
    condition_on_previous_text: bool = True
    include_text: bool = False
