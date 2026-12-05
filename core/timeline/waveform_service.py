import os
import subprocess
import hashlib
import numpy as np
from pathlib import Path
from core.runtime.runtime_paths import RuntimePaths

class WaveformService:
    """[S8-T01 -> T03] Xử lý trích xuất, giảm độ phân giải và lưu Cache Sóng âm"""
    SAMPLE_RATE = 8000  # 8kHz Mono là quá đủ để vẽ biên độ âm thanh
    CHUNK_MS = 10       # Độ phân giải: 10ms mỗi bucket (100 điểm ảnh/giây)

    @staticmethod
    def get_source_fingerprint(file_path: str) -> str:
        """[S8-T11] Băm (Hash) đường dẫn, dung lượng và thời gian sửa đổi để làm Key Cache"""
        if not os.path.exists(file_path):
            raise FileNotFoundError("Không tìm thấy video nguồn.")
        stat = os.stat(file_path)
        unique_string = f"{os.path.abspath(file_path)}_{stat.st_size}_{stat.st_mtime}"
        return hashlib.md5(unique_string.encode()).hexdigest()

    @staticmethod
    def _get_pcm_cache_path(fingerprint: str) -> Path:
        cache_dir = RuntimePaths.get_user_data_dir() / "cache" / "waveforms"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / f"{fingerprint}_pcm8k.npy"

    @staticmethod
    def _extract_raw_pcm_8k(video_path: str) -> np.ndarray:
        ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
        cmd = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_path,
            "-vn", "-acodec", "pcm_s16le",
            "-ar", str(WaveformService.SAMPLE_RATE),
            "-ac", "1", "-f", "s16le", "-",
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        raw_audio, _ = process.communicate()
        if not raw_audio:
            return np.zeros(0, dtype=np.int16)
        usable = len(raw_audio) - (len(raw_audio) % 2)
        if usable <= 0:
            return np.zeros(0, dtype=np.int16)
        return np.frombuffer(raw_audio[:usable], dtype=np.int16).copy()

    @staticmethod
    def load_or_extract_jog_pcm(video_path: str, force_rebuild: bool = False) -> np.ndarray | None:
        """Trả về mảng PCM 8kHz mono int16 (mmap read-only) cho JogAudioEngine (Alt + kéo)."""
        try:
            fingerprint = WaveformService.get_source_fingerprint(video_path)
            pcm_cache = WaveformService._get_pcm_cache_path(fingerprint)
            if pcm_cache.exists() and not force_rebuild:
                arr = np.load(str(pcm_cache), mmap_mode="r")
                return arr if arr.size > 0 else None
            audio_data = WaveformService._extract_raw_pcm_8k(video_path)
            if audio_data.size == 0:
                return None
            tmp_cache = pcm_cache.with_suffix(".tmp.npy")
            np.save(str(tmp_cache), audio_data)
            os.replace(str(tmp_cache), str(pcm_cache))
            return np.load(str(pcm_cache), mmap_mode="r")
        except Exception:
            return None

    @staticmethod
    def generate_waveform_peaks(video_path: str, force_rebuild=False) -> np.ndarray:
        """
        Trích xuất PCM qua FFmpeg stdout -> Chuyển đổi thành mảng Min/Max Normalized.
        Trả về: numpy.ndarray shape (N, 2) chứa [min_peak, max_peak] dạng float32 (-1.0 đến 1.0)
        """
        fingerprint = WaveformService.get_source_fingerprint(video_path)
        
        # Lưu cache tại %LOCALAPPDATA%\AI Subtitle Studio\cache\waveforms
        cache_dir = RuntimePaths.get_user_data_dir() / "cache" / "waveforms"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"{fingerprint}.npy"

        if cache_file.exists() and not force_rebuild:
            try:
                return np.load(str(cache_file))
            except Exception as e:
                print(f"[Waveform] Cache lỗi ({e}), đang tiến hành tạo lại...")

        print("[Waveform] Đang trích xuất và tính toán biên độ âm thanh...")
        audio_data = WaveformService._extract_raw_pcm_8k(video_path)

        if audio_data.size == 0:
            # Fallback an toàn cho video câm (không có audio track) hoặc rỗng
            dummy_peaks = np.zeros((100, 2), dtype=np.float32)
            np.save(str(cache_file), dummy_peaks)
            return dummy_peaks

        # Lưu kèm cache PCM 8kHz để JogAudioEngine (Alt + kéo) dùng tức thì mà không cần chạy FFmpeg lần 2
        try:
            pcm_cache = WaveformService._get_pcm_cache_path(fingerprint)
            tmp_pcm = pcm_cache.with_suffix(".tmp.npy")
            np.save(str(tmp_pcm), audio_data)
            os.replace(str(tmp_pcm), str(pcm_cache))
        except Exception:
            pass

        # Tính toán Chunk (Số mẫu trên mỗi 10ms)
        samples_per_chunk = int(WaveformService.SAMPLE_RATE * (WaveformService.CHUNK_MS / 1000.0))
        num_chunks = len(audio_data) // samples_per_chunk

        if num_chunks == 0:
            # Fallback an toàn cho video quá ngắn
            dummy_peaks = np.zeros((100, 2), dtype=np.float32)
            np.save(str(cache_file), dummy_peaks)
            return dummy_peaks

        # Cắt gọt mảng cho vừa khít số lượng Chunk và Reshape thành ma trận 2D
        audio_data = audio_data[:num_chunks * samples_per_chunk]
        audio_chunks = audio_data.reshape(-1, samples_per_chunk)

        # Trích xuất điểm cực tiểu, cực đại trên trục 1 (Rất nhanh nhờ hàm C lõi của Numpy)
        min_peaks = np.min(audio_chunks, axis=1)
        max_peaks = np.max(audio_chunks, axis=1)

        # Gộp lại và Normalize (Chuẩn hóa) biên độ về dạng -1.0 đến 1.0
        peaks = np.column_stack((min_peaks, max_peaks))
        peaks_normalized = (peaks / 32768.0).astype(np.float32)

        # Ghi Cache Binary để tái sử dụng tức thì cho lần mở Project sau
        np.save(str(cache_file), peaks_normalized)
        return peaks_normalized

    @staticmethod
    def _parse_to_ms(val) -> int:
        if isinstance(val, (int, np.integer)):
            return int(val)
        if isinstance(val, (float, np.floating)):
            return int(val * 1000 if val < 10000 else val)
        if isinstance(val, str):
            val = val.strip()
            if ":" in val:
                parts = val.replace(",", ".").split(":")
                if len(parts) == 3:
                    h, m, s = float(parts[0]), float(parts[1]), float(parts[2])
                    return int((h * 3600 + m * 60 + s) * 1000)
                elif len(parts) == 2:
                    m, s = float(parts[0]), float(parts[1])
                    return int((m * 60 + s) * 1000)
            try:
                f = float(val)
                return int(f * 1000 if f < 10000 else f)
            except ValueError:
                return 0
        return 0

    @staticmethod
    def build_vad_density_from_intervals(duration_ms: int, speech_intervals: list, chunk_ms: int = 10) -> np.ndarray:
        """FR-04: Xây dựng mảng xác suất giọng nói VAD 10ms từ danh sách intervals"""
        num_chunks = max(1, int(duration_ms / float(chunk_ms)))
        vad_array = np.full(num_chunks, 0.1, dtype=np.float32)
        if not speech_intervals:
            return vad_array

        for interval in speech_intervals:
            if isinstance(interval, dict):
                s_raw = interval.get("start_ms", interval.get("start", 0))
                e_raw = interval.get("end_ms", interval.get("end", 0))
            else:
                s_raw = getattr(interval, "start_ms", getattr(interval, "start", 0))
                e_raw = getattr(interval, "end_ms", getattr(interval, "end", 0))

            start_ms = WaveformService._parse_to_ms(s_raw)
            end_ms = WaveformService._parse_to_ms(e_raw)

            if end_ms <= start_ms:
                continue
            trans_start = max(0, int((start_ms - 100) / chunk_ms))
            trans_end = min(num_chunks, int((end_ms + 100) / chunk_ms))
            vad_array[trans_start:trans_end] = np.maximum(vad_array[trans_start:trans_end], 0.50)
            speech_start = max(0, int(start_ms / chunk_ms))
            speech_end = min(num_chunks, int(end_ms / chunk_ms))
            vad_array[speech_start:speech_end] = 0.85
        return vad_array
