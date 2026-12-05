from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.asr.SegmentScanWorker import _format_empty_scan_error, _transcribe_segment_with_fallback
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.generation_validator import SubtitleGenerationValidator
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult


def _make_request(**overrides) -> SubtitleGenerationRequest:
    defaults = dict(
        request_id="req_moan_1",
        project_id="proj_1",
        source_fingerprint="fp_1",
        video_path="dummy.mp4",
        model_size="large-v3",
        compute_type="int8_float16",
        language="ja",
        use_vad=True,
        min_silence_ms=300,
        word_timestamps=False,
        speech_filter=True,
        moan_filter=True,
    )
    defaults.update(overrides)
    return SubtitleGenerationRequest(**defaults)


def _make_batch(start_ms: int = 0, end_ms: int = 3000) -> SubtitleGenerationBatch:
    return SubtitleGenerationBatch(
        batch_id="batch_1",
        start_ms=start_ms,
        end_ms=end_ms,
        status="RUNNING",
        revision=1,
        created_at="2026-01-01T00:00:00",
        updated_at="2026-01-01T00:00:00",
    )


@pytest.mark.parametrize(
    "text",
    [
        "はぁっ!",
        "ん",
        "あっ!",
        "うぅ…",
        "あぁっ！",
        "ふぅ…",
        "ひっ！",
        "ハァッ!",
        "アッ！",
        "ンッ…",
        "ウゥー",
        "あっ、あぁ…はぁっ！",
    ],
)
def test_is_pure_moan_or_breath_detects_hiragana_and_katakana(text):
    assert SubtitleGenerationValidator.is_pure_moan_or_breath(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "はい",
        "はい。",
        "はい、はい",
        "ハイ！",
        "いい",
        "いいえ",
        "おい",
        "あい",
        "いえ",
        "うえ",
        "おう",
        "はは",
        "うん",
        "ううん",
        "ダメ",
        "やめて",
        "痛い",
        "気持ちいい",
        "あっ、やめて！",
        "はぁ…ダメ",
        "",
        "...",
    ],
)
def test_is_pure_moan_or_breath_protects_whitelist_and_real_dialogue(text):
    assert SubtitleGenerationValidator.is_pure_moan_or_breath(text) is False


def test_build_ffmpeg_audio_filter_moan_filter_variants():
    f_speech = FasterWhisperService.build_ffmpeg_audio_filter(
        speech_filter=True, audio_boost=False, moan_filter=True
    )
    assert f_speech is not None
    assert "acompressor=" in f_speech
    assert "makeup=1" in f_speech
    assert "highshelf" not in f_speech
    assert f_speech.index("acompressor=") < f_speech.index("dynaudnorm=")
    assert "alimiter=" in f_speech

    f_no_speech = FasterWhisperService.build_ffmpeg_audio_filter(
        speech_filter=False, audio_boost=False, moan_filter=True
    )
    assert f_no_speech is not None
    assert "acompressor=" in f_no_speech
    assert "makeup=1" in f_no_speech
    assert "highshelf" not in f_no_speech
    assert f_no_speech.index("acompressor=") < f_no_speech.index("dynaudnorm=")

    f_boost = FasterWhisperService.build_ffmpeg_audio_filter(
        speech_filter=True, audio_boost=True, moan_filter=True
    )
    assert f_boost is not None
    assert "acompressor=" in f_boost and "makeup=1" in f_boost and "highshelf" not in f_boost

    # Default behavior unchanged when moan_filter=False
    assert FasterWhisperService.build_ffmpeg_audio_filter(
        speech_filter=False, audio_boost=False, moan_filter=False
    ) is None


def test_faster_whisper_service_sets_moan_filtered_only_when_all_segments_are_moans(monkeypatch, tmp_path):
    dummy_wav = tmp_path / "audio.wav"
    dummy_wav.write_bytes(b"RIFF" + b"\x00" * 64)

    svc = FasterWhisperService(device="cpu")
    svc.current_model_size = "large-v3"
    svc.current_compute_type = "int8"

    monkeypatch.setattr(
        FasterWhisperService,
        "_extract_batch_audio",
        staticmethod(lambda req, batch: (str(dummy_wav), None)),
    )

    # Case 1: Only pure moan segments -> results empty & moan_filtered=True
    fake_model = MagicMock()
    fake_model.transcribe.return_value = (
        [SimpleNamespace(start=0.2, end=1.2, text="はぁっ！", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=1.1, words=None)],
        SimpleNamespace(language="ja", duration_after_vad=1.0),
    )
    svc.model = fake_model
    res_only_moan = svc.transcribe_batch(_make_request(moan_filter=True), _make_batch(), lambda: False)
    assert res_only_moan.error is None
    assert res_only_moan.segments == []
    assert res_only_moan.moan_filtered is True

    # Case 2: Mixed moan + real dialogue -> moan dropped, real dialogue kept, moan_filtered=False
    fake_model.transcribe.return_value = (
        [
            SimpleNamespace(start=0.2, end=1.0, text="あぁっ！", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=1.1, words=None),
            SimpleNamespace(start=1.1, end=2.5, text="やめて！", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=1.1, words=None),
        ],
        SimpleNamespace(language="ja", duration_after_vad=2.3),
    )
    res_mixed = svc.transcribe_batch(_make_request(moan_filter=True), _make_batch(), lambda: False)
    assert len(res_mixed.segments) == 1
    assert res_mixed.segments[0].text == "やめて！"
    assert res_mixed.moan_filtered is False

    # Case 3: moan_filter=False -> moan segment preserved, moan_filtered=False
    fake_model.transcribe.return_value = (
        [SimpleNamespace(start=0.2, end=1.2, text="はぁっ！", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=1.1, words=None)],
        SimpleNamespace(language="ja", duration_after_vad=1.0),
    )
    res_off = svc.transcribe_batch(_make_request(moan_filter=False), _make_batch(), lambda: False)
    assert len(res_off.segments) == 1
    assert res_off.segments[0].text == "はぁっ！"
    assert res_off.moan_filtered is False


def test_segment_scan_worker_stops_at_tier1_on_moan_filtered_and_bypasses_when_force_no_vad():
    calls = []

    class FakeService:
        def transcribe_batch(self, req, batch, is_cancelled):
            calls.append((req.use_vad, req.moan_filter))
            if req.moan_filter:
                return SubtitleGenerationResult(batch.batch_id, [], moan_filtered=True)
            return SubtitleGenerationResult(
                batch.batch_id,
                [WhisperSegmentResult(start_ms=batch.start_ms, end_ms=batch.end_ms, text="はぁっ！")],
                moan_filtered=False,
            )

    req = _make_request(moan_filter=True)
    text, diag = _transcribe_segment_with_fallback(
        FakeService(),
        req,
        "seg_1",
        1000,
        2500,
        lambda: False,
        force_no_vad=False,
    )
    assert text == ""
    assert diag == "MOAN_FILTERED"
    assert len(calls) == 1  # Stopped at Tier 1; never fell through to Tier 2/3
    assert "tiếng rên/thở" in _format_empty_scan_error(diag, "ja")

    # force_no_vad=True must bypass moan_filter
    calls.clear()
    text_forced, diag_forced = _transcribe_segment_with_fallback(
        FakeService(),
        req,
        "seg_1",
        1000,
        2500,
        lambda: False,
        force_no_vad=True,
    )
    assert diag_forced == "OK"
    assert text_forced == "はぁっ！"
    assert calls == [(False, False)]
