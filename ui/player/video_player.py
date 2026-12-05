from collections import OrderedDict
import hashlib
import os
import subprocess
import tempfile
import time
from PySide6.QtCore import QEvent, QPointF, QSize, QThread, Signal

from PySide6.QtCore import QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QVideoFrame
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from core.subtitle_controller import SubtitleController
from core.subtitle_placement import PlacementEditSession
from ui.player.subtitle_overlay import SubtitleOverlay
from ui.theme import Theme
from ui.widgets.animation_config import SubtitleAnimationConfig
from ui.widgets.animation_types import SubtitleRenderInput
from ui.widgets.icons import get_icon
from ui.widgets.subtitle_animation_controller import SubtitleAnimationController


def build_filtered_segment_ffmpeg_cmd(
    ffmpeg_exe: str,
    video_path: str,
    start_ms: int,
    end_ms: int,
    out_wav_path: str,
    audio_filter: str,
) -> list[str]:
    """Cắt và lọc đúng 1 đoạn [start_ms, end_ms] bằng hybrid fast+accurate seek, giữ nguyên kênh & sample rate gốc."""
    start_ms = int(start_ms)
    end_ms = int(end_ms)
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError(f"Mốc thời gian không hợp lệ: {start_ms}ms -> {end_ms}ms")
    start_s = start_ms / 1000.0
    duration_s = (end_ms - start_ms) / 1000.0
    cmd: list[str] = [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y"]
    if start_s > 2.0:
        cmd.extend(["-ss", f"{start_s - 2.0:.3f}", "-i", video_path, "-ss", "2.000"])
    else:
        cmd.extend(["-i", video_path, "-ss", f"{start_s:.3f}"])
    cmd.extend(
        [
            "-t",
            f"{duration_s:.3f}",
            "-vn",
            "-sn",
            "-dn",
            "-map",
            "0:a:0",
            "-af",
            audio_filter,
            "-c:a",
            "pcm_s16le",
            out_wav_path,
        ]
    )
    return cmd


class _FilteredAudioRenderWorker(QThread):
    """Cắt và lọc tức thì 1 đoạn sub [start_ms, end_ms] ra WAV giữ nguyên kênh & sample rate gốc để nghe thử A/B."""

    finished_signal = Signal(int, str, int, int, str)  # job_id, video_path, start_ms, end_ms, wav_path
    failed_signal = Signal(int, str)  # job_id, error_msg

    def __init__(
        self,
        job_id: int,
        video_path: str,
        start_ms: int,
        end_ms: int,
        out_wav_path: str,
        audio_filter: str,
        parent=None,
    ):
        super().__init__(parent)
        self.job_id = int(job_id)
        self.video_path = video_path
        self.start_ms = int(start_ms)
        self.end_ms = int(end_ms)
        self.out_wav_path = out_wav_path
        self.audio_filter = audio_filter
        self._cancelled = False
        self._proc = None

    def cancel(self):
        self._cancelled = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def run(self):
        part_path = f"{self.out_wav_path}.part.wav"
        try:
            if self._cancelled:
                return
            os.makedirs(os.path.dirname(self.out_wav_path), exist_ok=True)
            from core.runtime.runtime_paths import RuntimePaths

            cmd = build_filtered_segment_ffmpeg_cmd(
                RuntimePaths.get_ffmpeg_exe(),
                self.video_path,
                self.start_ms,
                self.end_ms,
                part_path,
                self.audio_filter,
            )
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            _out, stderr_bytes = self._proc.communicate()
            rc = self._proc.returncode
            self._proc = None
            if self._cancelled or rc != 0 or not os.path.isfile(part_path) or os.path.getsize(part_path) <= 44:
                if os.path.exists(part_path):
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                if not self._cancelled:
                    err = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
                    self.failed_signal.emit(self.job_id, err or f"FFmpeg exit {rc}")
                return
            os.replace(part_path, self.out_wav_path)
            if self._cancelled:
                try:
                    os.remove(self.out_wav_path)
                except OSError:
                    pass
                return
            self.finished_signal.emit(
                self.job_id,
                self.video_path,
                self.start_ms,
                self.end_ms,
                self.out_wav_path,
            )
        except Exception as exc:
            for p in (part_path, self.out_wav_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            if not self._cancelled:
                self.failed_signal.emit(self.job_id, str(exc))


class CustomGraphicsView(QGraphicsView):
    def __init__(self, scene, video_item, overlay_proxy, parent=None):
        super().__init__(scene, parent)
        self.video_item = video_item
        self.overlay_proxy = overlay_proxy
        
        # Cấu hình render tối ưu, mượt mà
        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        
        # Giữ nền Đen tuyền (#000000) để tạo dải viền vô cực (Cinematic)
        self.setStyleSheet("background-color: #000000; border-radius: 8px; border: none;")

        # [FIX] Khóa căn giữa tuyệt đối cho khung nhìn
        self.setAlignment(Qt.AlignCenter)

        # Tắt Aspect Ratio mặc định của Qt để tự tính toán thủ công (chống lệch sang phải)
        self.video_item.setAspectRatioMode(Qt.IgnoreAspectRatio)
        
        # Lắng nghe sự thay đổi khung hình thực tế của Video để cập nhật
        self.video_item.nativeSizeChanged.connect(self.update_layout)
        self.setFocusPolicy(Qt.StrongFocus)

    def mousePressEvent(self, event):
        self.setFocus()
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_layout()

    def update_layout(self, *args):
        """Tự động tính toán khung hình để video và subtitle luôn nằm chính giữa, không bị méo."""
        view_w = self.viewport().width()
        view_h = self.viewport().height()

        if view_w <= 0 or view_h <= 0:
            return

        # Ép không gian diễn họa (Scene) bằng đúng kích thước Viewport
        self.scene().setSceneRect(0, 0, view_w, view_h)

        native_size = self.video_item.nativeSize()
        
        if native_size.isValid() and native_size.width() > 0 and native_size.height() > 0:
            aspect = native_size.width() / native_size.height()
            target_w = view_w
            target_h = int(target_w / aspect)

            # Nếu chiều cao tính ra lớn hơn khung nhìn, scale ngược lại theo chiều cao
            if target_h > view_h:
                target_h = view_h
                target_w = int(target_h * aspect)

            # Tọa độ căn giữa
            pos_x = (view_w - target_w) / 2
            pos_y = (view_h - target_h) / 2

            self.video_item.setSize(QSizeF(target_w, target_h))
            self.video_item.setPos(pos_x, pos_y)
            
            # Overlay phụ đề phải đè khớp chính xác lên khung hình video
            self.overlay_proxy.setGeometry(QRectF(pos_x, pos_y, target_w, target_h))
        else:
            self.video_item.setSize(QSizeF(view_w, view_h))
            self.video_item.setPos(0, 0)
            self.overlay_proxy.setGeometry(QRectF(0, 0, view_w, view_h))


def _parse_time_to_ms(val) -> int:
    """Chuyển đổi chuỗi thời gian HH:MM:SS,mmm hoặc số sang mili-giây int."""
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str):
        try:
            val = val.replace(',', '.')
            parts = val.split(':')
            if len(parts) == 3:
                return int(parts[0]) * 3600000 + int(parts[1]) * 60000 + int(float(parts[2]) * 1000)
        except Exception:
            pass
    return 0


def _extract_segment_info(item):
    """AUD-PERF-002: Trích xuất chuẩn hóa thông tin segment nhanh (tuple, dict hoặc object)."""
    style_preset = None
    if isinstance(item, tuple) and len(item) >= 4:
        start_ms, end_ms, text, stt = item[0], item[1], item[2], item[3]
        if len(item) >= 5:
            style_preset = item[4]
    elif isinstance(item, dict):
        start_ms = item.get('start_ms')
        end_ms = item.get('end_ms')
        if start_ms is None or end_ms is None or end_ms <= start_ms:
            start_ms = _parse_time_to_ms(item.get('start', 0))
            end_ms = _parse_time_to_ms(item.get('end', 0))
        else:
            start_ms = _parse_time_to_ms(start_ms)
            end_ms = _parse_time_to_ms(end_ms)
        text = item.get('text', '')
        stt = item.get('stt', 0)
        style_preset = item.get('style_preset')
    else:
        start_ms = getattr(getattr(item, 'start', None), 'ordinal', 0)
        end_ms = getattr(getattr(item, 'end', None), 'ordinal', 0)
        text = getattr(item, 'text', '')
        stt = getattr(item, 'index', 0)
        style_preset = getattr(item, 'style_preset', None)
    return start_ms, end_ms, text, stt, style_preset


class VideoPlayerWidget(QWidget):
    timeline_position_changed = Signal(int)
    backend_position_changed = Signal(int)  # Real QMediaPlayer.positionChanged only (never synthetic set_position)
    review_position_changed = Signal(int)
    subtitle_placement_preview_changed = Signal(object)
    subtitle_placement_committed = Signal(object)
    pip_requested = Signal()
    replace_video_requested = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        
        self.anim_config = SubtitleAnimationConfig()
        self.anim_controller = SubtitleAnimationController(self.anim_config)
        
        # [FIX] Thêm biến theo dõi dòng đang được Highlight để tránh spam UI
        self._last_highlighted_stt = None 
        self._current_playback_sub = None
        self._position_edit_mode = False
        self._placement_drag_session = None
        self._placement_drag_offset = QPointF()
        self._segment_range_provider = None
        # Shared player mode permission ("workspace" | "review" | "none")
        self._playback_mode = "workspace"
        self._mode_epoch = 0
        
        self.init_ui()
        self.init_player()

    def init_ui(self):
        # Layout chính của Player
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8) 

        # --- VŨ KHÍ TỐI THƯỢNG: QGRAPHICSVIEW ---
        self.scene = QGraphicsScene(self)

        # 1. Video Item (Nằm dưới cùng)
        self.video_item = QGraphicsVideoItem()
        self.scene.addItem(self.video_item)

        # 2. Subtitle Overlay (Lớp trên)
        self.subtitle_overlay = SubtitleOverlay(controller=self.anim_controller)
        self.subtitle_overlay.setStyleSheet("background: transparent;")
        self.lbl_sub = self.subtitle_overlay
        self._last_style_preset = None

        self.overlay_proxy = self.scene.addWidget(self.subtitle_overlay)
        self.overlay_proxy.setZValue(1)  

        # 3. Tạo khung nhìn tổng
        self.view = CustomGraphicsView(self.scene, self.video_item, self.overlay_proxy)
        self.view.viewport().installEventFilter(self)
        layout.addWidget(self.view, stretch=1)

        # Inline banner when playback fails (e.g. corrupted video file)
        self.corrupt_banner = QWidget(self)
        self.corrupt_banner.setObjectName("corrupt_video_banner")
        self.corrupt_banner.setStyleSheet(
            "QWidget#corrupt_video_banner { "
            "background-color: rgba(127, 29, 29, 0.85); "
            "border: 1px solid #EF4444; "
            "border-radius: 6px; "
            "}"
        )
        banner_layout = QHBoxLayout(self.corrupt_banner)
        banner_layout.setContentsMargins(10, 6, 10, 6)
        banner_layout.setSpacing(8)
        self.lbl_video_error = QLabel("⚠️ Video bị lỗi hoặc không thể phát (corrupted).")
        self.lbl_video_error.setStyleSheet("color: #FEE2E2; font-size: 12px; font-weight: 500; background: transparent; border: none;")
        banner_layout.addWidget(self.lbl_video_error, stretch=1)
        self.btn_replace_video = QPushButton("Đổi Video Dự Án...")
        self.btn_replace_video.setObjectName("btn_replace_corrupt_video")
        self.btn_replace_video.setIcon(get_icon("refresh", "#FFFFFF", 14))
        self.btn_replace_video.setIconSize(QSize(14, 14))
        self.btn_replace_video.setCursor(Qt.PointingHandCursor)
        self.btn_replace_video.setStyleSheet(
            f"QPushButton {{ background: {Theme.DANGER}; color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 0.25); "
            f"border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: #DC2626; }}"
        )
        self.btn_replace_video.clicked.connect(self.replace_video_requested.emit)
        banner_layout.addWidget(self.btn_replace_video)
        self.corrupt_banner.hide()
        layout.addWidget(self.corrupt_banner)
        
        # =============================================================
        # EMPTY STATE (Placeholder khi chưa có video)
        # =============================================================
        view_layout = QVBoxLayout(self.view)
        
        self.empty_state_lbl = QLabel(
            "<div style='text-align: center;'>"
            f"<span style='font-size: 14px; font-weight: 600; color: {Theme.TEXT_PRIMARY};'>No video loaded</span><br><br>"
            f"<span style='font-size: 12px; color: {Theme.TEXT_MUTED};'>Select a video from the Queue to start editing</span>"
            "</div>"
        )
        self.empty_state_lbl.setAlignment(Qt.AlignCenter)
        self.empty_state_lbl.setStyleSheet("background: transparent; border: none;")
        view_layout.addWidget(self.empty_state_lbl)

        # =============================================================
        # THANH ĐIỀU KHIỂN (MODERN CONTROL BAR)
        # =============================================================
        controls_layout = QHBoxLayout()
        controls_layout.setContentsMargins(10, 4, 10, 8)
        controls_layout.setSpacing(8)

        self.btn_play = QPushButton()
        self.btn_play.setIcon(get_icon("play", "#FFFFFF", 16))
        self.btn_play.setIconSize(QSize(16, 16))
        self.btn_play.setFixedSize(34, 34)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setStyleSheet(f"""
            QPushButton {{ 
                background: {Theme.PRIMARY_PURPLE}; 
                border: none; 
                border-radius: 8px;
                padding: 0px;
                min-height: 0px;
            }}
            QPushButton:hover {{ background: {Theme.PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {Theme.PRIMARY_PRESSED}; }}
        """)
        self.btn_play.clicked.connect(self.toggle_playback)
        controls_layout.addWidget(self.btn_play)    

        # Timeline Slider
        self.slider_seek = ClickableSlider(Qt.Horizontal)
        self.slider_seek.setRange(0, 0)
        self.slider_seek.setStyleSheet(f"""
            QSlider::groove:horizontal {{ 
                background: {Theme.SURFACE_SOFT}; height: 4px; border-radius: 2px; 
            }}
            QSlider::sub-page:horizontal {{ 
                background: {Theme.CYAN}; 
                border-radius: 2px; 
            }}
            QSlider::handle:horizontal {{ 
                background: {Theme.TEXT_PRIMARY}; width: 12px; margin: -4px 0; border-radius: 6px; 
            }}
            QSlider::handle:horizontal:hover {{ background: {Theme.CYAN}; }}
        """)
        self.slider_seek.setMinimumWidth(40)
        self.slider_seek.sliderPressed.connect(self._on_slider_pressed)
        self.slider_seek.sliderMoved.connect(self._on_slider_moved)
        self.slider_seek.sliderReleased.connect(self._on_slider_released)
        controls_layout.addWidget(self.slider_seek, 1)

        # Label Thời gian (Tabular Monospace) — Ignored horizontal policy prevents
        # dynamic "[Sub #N: X.Xs]" suffix from expanding/shrinking the Workspace splitter.
        self.lbl_time = QLabel("00:00 / 00:00")
        self.lbl_time.setFont(Theme.mono_font(9))
        self.lbl_time.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_time.setMinimumWidth(100)
        self.lbl_time.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-family: {Theme.FONT_MONO}; font-size: 11px; font-weight: 500;")
        controls_layout.addWidget(self.lbl_time, 2)

        # Icon Loa (Monochrome SVG)
        self.lbl_vol_icon = QLabel()
        self.lbl_vol_icon.setPixmap(get_icon("volume", Theme.TEXT_SECONDARY, 15).pixmap(15, 15))
        self.lbl_vol_icon.setStyleSheet("margin-left: 4px; background: transparent; border: none;")
        controls_layout.addWidget(self.lbl_vol_icon)

        # Volume Slider
        self.slider_volume = QSlider(Qt.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(80)
        self.slider_volume.setMaximumWidth(70)
        self.slider_volume.setToolTip("Volume: 80%")
        self.slider_volume.setStyleSheet(f"""
            QSlider::groove:horizontal {{ background: {Theme.SURFACE_SOFT}; height: 4px; border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: {Theme.CYAN}; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {Theme.TEXT_PRIMARY}; width: 10px; margin: -3px 0; border-radius: 5px; }}
            QSlider::handle:horizontal:hover {{ background: {Theme.CYAN}; }}
        """)
        self.slider_volume.valueChanged.connect(self.set_volume)
        controls_layout.addWidget(self.slider_volume)

        # Nút PiP / Tách Video (FR-07)
        self.btn_pip = QPushButton("Tách Video")
        self.btn_pip.setIcon(get_icon("pip", Theme.TEXT_SECONDARY, 14))
        self.btn_pip.setIconSize(QSize(14, 14))
        self.btn_pip.setToolTip("Tách cửa sổ video (Ctrl + P) để chia đôi màn hình hoặc kéo sang màn hình phụ")
        self.btn_pip.setStyleSheet(f"""
            QPushButton {{
                background: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_SECONDARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                font-size: 11px;
                font-weight: 500;
                padding: 3px 8px;
                margin-left: 6px;
            }}
            QPushButton:hover {{ background: {Theme.SURFACE_SOFT}; color: {Theme.CYAN}; border-color: {Theme.CYAN}; }}
            QPushButton:pressed {{ background: {Theme.CYAN}; color: {Theme.BG_APP}; }}
        """)
        self.btn_pip.clicked.connect(self.pip_requested.emit)
        controls_layout.addWidget(self.btn_pip)

        layout.addLayout(controls_layout)

    def set_position_edit_mode(self, enabled: bool):
        self._position_edit_mode = bool(enabled)
        if not self._position_edit_mode:
            self._placement_drag_session = None

    def _overlay_local_point(self, viewport_point):
        scene_point = self.view.mapToScene(viewport_point)
        return scene_point - self.overlay_proxy.geometry().topLeft()

    def eventFilter(self, obj, event):
        if obj is self.view.viewport() and self._position_edit_mode:
            event_type = event.type()
            if event_type == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                local_point = self._overlay_local_point(event.position().toPoint())
                layout = self.subtitle_overlay.calculate_layout()
                if layout and self.subtitle_overlay.hit_test(local_point):
                    self._placement_drag_offset = layout.base_anchor - local_point
                    self._placement_drag_session = PlacementEditSession(
                        self.subtitle_placement_committed.emit,
                        self.subtitle_overlay.placement_state,
                    )
                    return True
            elif event_type == QEvent.MouseMove and self._placement_drag_session:
                local_point = self._overlay_local_point(event.position().toPoint())
                anchor = local_point + self._placement_drag_offset
                width = max(1, self.subtitle_overlay.width())
                height = max(1, self.subtitle_overlay.height())
                placement = self._placement_drag_session.move(anchor.x() / width, anchor.y() / height)
                self.subtitle_overlay.set_placement_state(placement.mode, placement.x, placement.y)
                self.subtitle_placement_preview_changed.emit(placement)
                return True
            elif event_type == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._placement_drag_session:
                self._placement_drag_session.release()
                self._placement_drag_session = None
                return True
        return super().eventFilter(obj, event)

    _AUX_RESYNC_THRESHOLD_MS = 135
    _AUX_RESYNC_COOLDOWN_S = 0.5
    _FILTERED_SEGMENT_CACHE_MAX = 8
    _SEGMENT_START_SEEK_TOLERANCE_MS = 150
    _PENDING_SEEK_WINDOW_S = 0.40
    _PENDING_SEEK_TOLERANCE_MS = 150

    def init_player(self):
        self.player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_item)

        # Theo dõi đổi thiết bị âm thanh mặc định của hệ điều hành (vd: cắm/kết nối tai nghe Bluetooth khi app đang chạy)
        self._media_devices = None
        try:
            self._media_devices = QMediaDevices(self)
            self._media_devices.audioOutputsChanged.connect(self._sync_default_audio_output)
        except Exception:
            self._media_devices = None

        # Lazy-init Dual-Player Audio Sync state (không tạo QMediaPlayer thứ 2 cho đến khi bật Lọc tiếng rên)
        self._segment_bounds = None
        self._segment_playback_active = False
        self._moan_filter_enabled = False
        self._activating_filtered_audio = False
        self._pending_seek_target_ms = None
        self._pending_seek_ts = 0.0
        self._in_set_position = False
        self._filtered_audio_job_id = 0
        self._filtered_audio_worker = None
        self._filtered_audio_cache_path = None
        self._filtered_audio_video_path = None
        self._filtered_audio_bounds = None
        self._filtered_audio_ready = False
        self._filtered_audio_active = False
        self._pre_filter_main_muted = False
        self._pending_segment_play = None
        self._filtered_segment_cache = OrderedDict()
        self._aux_player = None
        self._aux_audio_output = None
        self._last_aux_resync_ts = 0.0

        self.sub_controller = SubtitleController()
        self.sub_controller.video_player = self
        self.player.positionChanged.connect(self._sync_subtitle_position)
        
        # [FIX CRITICAL] Đã xóa bỏ kết nối subtitle_cleared tại đây.
        # Giao quyền quản lý hiển thị/ẩn hoàn toàn cho position_changed.

        self.audio_output.setVolume(0.8)

        self.player.positionChanged.connect(self._on_backend_position_signal)
        self.player.positionChanged.connect(self.position_changed)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.playingChanged.connect(self.update_play_button)
        self.player.playingChanged.connect(self._on_playing_changed)
        if hasattr(self.player, "playbackRateChanged"):
            self.player.playbackRateChanged.connect(self._on_playback_rate_changed)
        if hasattr(self.player, "errorOccurred"):
            self.player.errorOccurred.connect(self._on_player_error)
        if hasattr(self.player, "mediaStatusChanged"):
            self.player.mediaStatusChanged.connect(self._on_media_status_changed)

        self.update_play_button()

    def _on_backend_position_signal(self, position):
        self.backend_position_changed.emit(int(position))

    def get_playback_mode(self) -> str:
        return str(getattr(self, "_playback_mode", "workspace") or "workspace")

    def set_playback_mode(self, mode_name: str, epoch: int = 0) -> None:
        """Minimal shared-player mode/permission adapter ('workspace' | 'review' | 'none')."""
        mode = str(mode_name or "workspace").lower().strip()
        if mode not in ("workspace", "review", "none"):
            mode = "none"
        self._playback_mode = mode
        self._mode_epoch = int(epoch)
        if mode != "workspace":
            self._segment_bounds = None
            self._segment_playback_active = False
            self._pending_segment_play = None
            self._was_playing_before_scrub = False
            self._deactivate_filtered_audio(clear_pending=True)
        # In REVIEW mode hide native source-time controls & PiP button so Review's Preview Time bar owns transport
        show_ws_transport = (mode == "workspace")
        for attr in ("btn_play", "slider_seek", "lbl_time", "btn_pip"):
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, "setVisible"):
                w.setVisible(show_ws_transport)

    def seek_for_review(self, source_ms: int) -> None:
        """Guarded source-time seek issued by ReviewPlaylistController (never touches Workspace bounds/timeline)."""
        if self.get_playback_mode() != "review":
            return
        pos_int = max(0, int(source_ms))
        self._current_pos_ms = pos_int
        self._pending_seek_target_ms = pos_int
        self._pending_seek_ts = time.monotonic()
        self._segment_bounds = None
        self._segment_playback_active = False
        self.player.setPosition(pos_int)
        # Refresh overlay only (does NOT emit backend_position_changed)
        self._in_set_position = True
        try:
            self.position_changed(pos_int)
        finally:
            self._in_set_position = False

    def play_for_review(self) -> None:
        """Guarded play issued ONLY by ReviewPlaylistController after seek confirmation."""
        if self.get_playback_mode() != "review":
            return
        self._segment_bounds = None
        self._segment_playback_active = False
        self._deactivate_filtered_audio(clear_pending=True)
        self._sync_default_audio_output()
        self.player.play()

    def _on_player_error(self, error, error_string=""):
        if error != QMediaPlayer.NoError and getattr(self, "_original_video_path", None):
            if hasattr(self, "lbl_video_error"):
                self.lbl_video_error.setText("⚠️ Video bị lỗi hoặc không thể phát (corrupted).")
                if error_string:
                    self.lbl_video_error.setToolTip(str(error_string))
            if hasattr(self, "corrupt_banner"):
                self.corrupt_banner.show()

    def _on_media_status_changed(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            if hasattr(self, "corrupt_banner"):
                self.corrupt_banner.hide()

    def _is_legacy_wmv_format(self, file_path: str) -> bool:
        if not file_path:
            return False
        lower = str(file_path).lower()
        if lower.endswith((".wmv", ".asf")):
            return True
        if os.path.isfile(file_path):
            try:
                with open(file_path, "rb") as f:
                    header = f.read(16)
                    if header == b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c":
                        return True
            except Exception:
                pass
        return False

    def load_video(self, file_path):
        self.cancel_segment_playback(pause=True)
        if not file_path or not os.path.exists(file_path):
            return

        from core.media.transcode_service import (
            is_transcode_needed,
            get_cached_transcode,
        )

        cached_path = get_cached_transcode(file_path)
        target_playback_path = cached_path or file_path
        target_url = QUrl.fromLocalFile(target_playback_path)
        if (
            getattr(self, "_original_video_path", None) == file_path
            and getattr(self, "_playback_video_path", None) == target_playback_path
            and self.player.source() == target_url
        ):
            self.empty_state_lbl.hide()
            if hasattr(self, "corrupt_banner"):
                self.corrupt_banner.hide()
            return

        self.cleanup_filtered_audio()
        self._original_video_path = file_path
        self._playback_video_path = file_path
        self.empty_state_lbl.hide()
        if hasattr(self, "corrupt_banner"):
            self.corrupt_banner.hide()

        if cached_path:
            # Cache Hit (< 50ms): Nạp ngay bản Fast-Seek MP4 tối ưu
            self._playback_video_path = cached_path
            self.player.setSource(target_url)
            self.player.pause()
            return

        # Nạp video gốc ngay lập tức để người dùng phát mà không chờ đợi
        self.player.setSource(target_url)
        self.player.pause()

        # Nếu video thuộc định dạng cần tối ưu Fast-Seek, khởi động background transcode
        if is_transcode_needed(file_path):
            self._start_background_transcode(file_path)

    def _start_background_transcode(self, file_path):
        if hasattr(self, "_transcode_worker") and self._transcode_worker and self._transcode_worker.isRunning():
            self._transcode_worker.cancel()
            self._transcode_worker.wait(1000)

        from core.media.transcode_service import TranscodeWorker
        self._transcode_worker = TranscodeWorker(file_path, parent=self)
        self._transcode_worker.transcode_finished.connect(self._on_transcode_finished)
        self._transcode_worker.start()

    def _on_transcode_finished(self, original_path, transcoded_path):
        if getattr(self, "_original_video_path", None) == original_path:
            mode = self.get_playback_mode()
            was_playing = bool(self.player.isPlaying()) and (mode == "workspace")
            current_pos = self.player.position()
            self._playback_video_path = transcoded_path
            self.player.setSource(QUrl.fromLocalFile(transcoded_path))
            self.player.setPosition(current_pos)
            if was_playing:
                self.player.play()
            else:
                self.player.pause()
            if mode == "workspace" and getattr(self, "_filtered_audio_active", False) and self._aux_player is not None:
                bounds = getattr(self, "_segment_bounds", None)
                clip_bounds = getattr(self, "_filtered_audio_bounds", None)
                if bounds is not None and bounds == clip_bounds:
                    if hasattr(self.audio_output, "setMuted"):
                        self.audio_output.setMuted(True)
                    expected_aux_pos = max(0, int(current_pos) - int(bounds[0]))
                    self._aux_player.setPosition(expected_aux_pos)
                    self._last_aux_resync_ts = time.monotonic()
                    if was_playing:
                        self._aux_player.play()
                    else:
                        self._aux_player.pause()
                else:
                    self._deactivate_filtered_audio()
            try:
                from ui.toast import Toast
                parent_widget = self.window() if hasattr(self, 'window') and self.window() else self
                Toast.show_toast(
                    parent_widget,
                    "⚡ Đã tối ưu hóa video Fast-Seek (<50ms). Sẵn sàng tua mượt mà!",
                    duration_ms=2500,
                )
            except Exception:
                pass

    def _sync_default_audio_output(self) -> bool:
        """Đồng bộ QAudioOutput chính & phụ sang thiết bị âm thanh mặc định mới nhất của hệ điều hành."""
        try:
            default_device = QMediaDevices.defaultAudioOutput()
            if default_device is None or default_device.isNull():
                return False
            target_id = bytes(default_device.id())
        except Exception:
            return False

        switched = False
        for out in (getattr(self, "audio_output", None), getattr(self, "_aux_audio_output", None)):
            if out is None or not hasattr(out, "device") or not hasattr(out, "setDevice"):
                continue
            try:
                cur_dev = out.device()
                cur_id = bytes(cur_dev.id()) if cur_dev is not None and not cur_dev.isNull() else b""
                if cur_id != target_id:
                    out.setDevice(default_device)
                    switched = True
            except Exception:
                pass
        return switched

    def toggle_playback(self):
        if self.get_playback_mode() != "workspace":
            return
        self.cancel_segment_playback()
        self.clear_segment_focus()
        if self.player.isPlaying():
            self.player.pause()
        else:
            self._sync_default_audio_output()
            self._last_highlighted_stt = None
            self.player.play()

    def play_segment(self, start_ms, end_ms=None):
        """Play a specific segment from start_ms to end_ms and pause automatically."""
        if self.get_playback_mode() != "workspace":
            return
        if end_ms is None and isinstance(start_ms, (tuple, list)):
            start_ms, end_ms = start_ms[0], start_ms[1]
        if start_ms is None or end_ms is None or not (0 <= start_ms < end_ms):
            return
        start_ms, end_ms = int(start_ms), int(end_ms)
        self.cancel_segment_playback(pause=True)
        self._sync_default_audio_output()
        self._pending_segment_play = None
        self._last_highlighted_stt = None
        self.set_position(start_ms)
        self._segment_bounds = (start_ms, end_ms)
        self._segment_playback_active = True
        if getattr(self, "_moan_filter_enabled", False):
            if self._request_segment_filtered_audio(start_ms, end_ms, auto_play=True):
                return
        self._deactivate_filtered_audio()
        self.player.play()

    def focus_segment(self, start_ms, end_ms=None):
        """Định vị đến đầu câu và hiển thị dải thời gian câu mà KHÔNG tự động phát âm thanh."""
        if self.get_playback_mode() != "workspace":
            return
        if end_ms is None and isinstance(start_ms, (tuple, list)):
            start_ms, end_ms = start_ms[0], start_ms[1]
        if start_ms is None or end_ms is None or not (0 <= start_ms < end_ms):
            return
        start_ms, end_ms = int(start_ms), int(end_ms)
        self.cancel_segment_playback(pause=True)
        self._pending_segment_play = None
        self.set_position(start_ms)
        self._segment_bounds = (start_ms, end_ms)
        self._segment_playback_active = False
        if hasattr(self, "sub_controller"):
            self.sub_controller.sync_position(start_ms)
        self.update_time_label(start_ms)
        if getattr(self, "_moan_filter_enabled", False):
            self._request_segment_filtered_audio(start_ms, end_ms, auto_play=False)

    def prepare_segment_bounds(self, start_ms, end_ms=None):
        """Cập nhật _segment_bounds khi chọn đoạn từ track Timeline và pre-render sẵn trước khi bấm Play Segment."""
        if self.get_playback_mode() != "workspace":
            return
        if end_ms is None and isinstance(start_ms, (tuple, list)):
            start_ms, end_ms = start_ms[0], start_ms[1]
        if start_ms is None or end_ms is None or not (0 <= start_ms < end_ms):
            return
        start_ms, end_ms = int(start_ms), int(end_ms)
        self._segment_bounds = (start_ms, end_ms)
        self._segment_playback_active = False
        self._pending_segment_play = None
        if getattr(self, "_moan_filter_enabled", False):
            self._request_segment_filtered_audio(start_ms, end_ms, auto_play=False)

    def cancel_segment_playback(self, *, pause=False):
        active = getattr(self, "_segment_bounds", None) is not None
        # Do not clear bounds here so that the time label stays local until explicitly cleared
        self._segment_playback_active = False
        self._pending_segment_play = None
        if active and pause:
            self.player.pause()
            if getattr(self, "_aux_player", None) is not None and getattr(self, "_filtered_audio_active", False):
                self._aux_player.pause()

    def clear_segment_focus(self):
        self._segment_bounds = None
        self._segment_playback_active = False
        self._deactivate_filtered_audio()
        self.update_time_label()

    def _on_playing_changed(self, playing):
        if not playing:
            self.cancel_segment_playback()
        if getattr(self, "_filtered_audio_active", False) and getattr(self, "_aux_player", None) is not None:
            bounds = getattr(self, "_segment_bounds", None)
            clip_bounds = getattr(self, "_filtered_audio_bounds", None)
            if bounds is None or bounds != clip_bounds:
                self._deactivate_filtered_audio()
                return
            if playing:
                if getattr(self, "_activating_filtered_audio", False):
                    return
                expected_aux_pos = max(0, int(self.get_current_time_ms()) - int(bounds[0]))
                if abs(int(self._aux_player.position()) - expected_aux_pos) > self._AUX_RESYNC_THRESHOLD_MS:
                    self._aux_player.setPosition(expected_aux_pos)
                    self._last_aux_resync_ts = time.monotonic()
                if hasattr(self._aux_player, "setPlaybackRate") and hasattr(self.player, "playbackRate"):
                    self._aux_player.setPlaybackRate(self.player.playbackRate())
                self._aux_player.play()
            else:
                self._aux_player.pause()

    def _on_playback_rate_changed(self, rate):
        if getattr(self, "_aux_player", None) is not None and hasattr(self._aux_player, "setPlaybackRate"):
            self._aux_player.setPlaybackRate(rate)

    def _apply_style_preset(self, preset: str):
        self.lbl_sub.setStyleSheet("background: transparent;")

    def set_subtitle_text(self, text: str, style_preset: str = "normal"):
        preset = (style_preset or "normal").lower().strip()
        if self._last_style_preset != preset:
            self._last_style_preset = preset
            self._apply_style_preset(preset)
        if text:
            render_input = SubtitleRenderInput(
                segment_id=0,
                start_ms=0,
                end_ms=999999,
                text=text,
                style_preset=preset,
            )
            self.subtitle_overlay.update_subtitle(render_input, 0)
        else:
            if self._last_style_preset is not None:
                self._last_style_preset = None
                self._apply_style_preset("normal")
            self.subtitle_overlay.clear_subtitle()

    def _sync_subtitle_position(self, position):
        # Explicit segment playback keeps user selection stable, including at
        # a touching next-subtitle boundary, before position_changed pauses.
        if self.get_playback_mode() != "workspace":
            return
        if getattr(self, "_segment_bounds", None) is None:
            self.sub_controller.sync_position(position)

    def get_current_time_ms(self):
        pos = self.player.position()
        pending_target = getattr(self, "_pending_seek_target_ms", None)
        if pending_target is not None:
            if (time.monotonic() - getattr(self, "_pending_seek_ts", 0.0)) < self._PENDING_SEEK_WINDOW_S:
                if abs(int(pos) - int(pending_target)) > self._PENDING_SEEK_TOLERANCE_MS:
                    return int(pending_target)
                self._pending_seek_target_ms = None
            else:
                self._pending_seek_target_ms = None
        if pos == 0 and getattr(self, "_current_pos_ms", 0) > 0:
            return self._current_pos_ms
        return pos

    def refresh_current_subtitle(self):
        """Ép làm mới lại lớp phủ phụ đề tại vị trí kim thời gian hiện tại."""
        cur_pos = self.get_current_time_ms()
        # Xóa cache preset cũ và sub hiện tại để đảm bảo nhận diện sự thay đổi style và text
        self._last_style_preset = None
        self._current_playback_sub = None
        self.position_changed(cur_pos)

    def isPlaying(self) -> bool:
        """Kiểm tra video có đang thực sự phát hay không."""
        if hasattr(self, 'player') and hasattr(self.player, 'isPlaying'):
            return bool(self.player.isPlaying())
        return False

    def get_video_duration_ms(self):
        return self.player.duration()

    def update_play_button(self):
        if self.player.isPlaying():
            self.btn_play.setIcon(get_icon("pause", "#FFFFFF", 16))
        else:
            self.btn_play.setIcon(get_icon("play", "#FFFFFF", 16))

    def position_changed(self, position):
        mode = self.get_playback_mode()
        pos_int = int(position)
        self._current_pos_ms = pos_int
        bounds = getattr(self, "_segment_bounds", None) if mode == "workspace" else None

        # Chống stale position từ seek bất đồng bộ của Qt6 (< 0.40s sau set_position)
        is_stale_seek = False
        pending_target = getattr(self, "_pending_seek_target_ms", None)
        if pending_target is not None:
            if (time.monotonic() - getattr(self, "_pending_seek_ts", 0.0)) < self._PENDING_SEEK_WINDOW_S:
                if abs(pos_int - int(pending_target)) > self._PENDING_SEEK_TOLERANCE_MS:
                    is_stale_seek = True
                elif not getattr(self, "_in_set_position", False):
                    self._pending_seek_target_ms = None
            else:
                self._pending_seek_target_ms = None

        if (
            not is_stale_seek
            and getattr(self, "_filtered_audio_active", False)
            and getattr(self, "_aux_player", None) is not None
            and self.isPlaying()
        ):
            clip_bounds = getattr(self, "_filtered_audio_bounds", None)
            if bounds is not None and bounds == clip_bounds:
                seg_dur_ms = max(0, int(bounds[1]) - int(bounds[0]))
                expected_aux_pos = max(0, pos_int - int(bounds[0]))
                aux_pos = int(self._aux_player.position())
                aux_is_playing = (
                    bool(self._aux_player.isPlaying())
                    if hasattr(self._aux_player, "isPlaying")
                    else True
                )
                now = time.monotonic()
                cooldown_ok = (now - getattr(self, "_last_aux_resync_ts", 0.0)) >= self._AUX_RESYNC_COOLDOWN_S
                within_playable_tail = expected_aux_pos < max(0, seg_dur_ms - 80)
                need_resync = abs(aux_pos - expected_aux_pos) > self._AUX_RESYNC_THRESHOLD_MS
                need_recover = (not aux_is_playing) and within_playable_tail
                if cooldown_ok and (need_resync or need_recover):
                    self._aux_player.setPosition(expected_aux_pos)
                    self._last_aux_resync_ts = now
                    if not aux_is_playing and within_playable_tail:
                        self._aux_player.play()
            else:
                self._deactivate_filtered_audio()
        playback_active = getattr(self, "_segment_playback_active", False)
        seek_tol_ms = int(getattr(self, "_SEGMENT_START_SEEK_TOLERANCE_MS", 150))
        if not is_stale_seek:
            if bounds and playback_active:
                if pos_int >= bounds[1]:
                    self.cancel_segment_playback(pause=True)
                elif pos_int < bounds[0] - seek_tol_ms:
                    self.cancel_segment_playback()
            elif bounds and not playback_active:
                if pos_int < bounds[0] - seek_tol_ms or pos_int >= bounds[1]:
                    self._segment_bounds = None
                    self._deactivate_filtered_audio()
        if not self.slider_seek.isSliderDown():
            self.slider_seek.setValue(position)

        # [FIX BLOCKER] Đồng nhất tên cờ 'is_enabled' với SubtitleController
        is_preview_enabled = getattr(self.sub_controller, 'is_enabled', True)
        if not is_preview_enabled:
            self._current_playback_sub = None
            self.subtitle_overlay.clear_subtitle()
            self.update_time_label(position)
            if mode == "workspace":
                self.timeline_position_changed.emit(position)
            elif mode == "review":
                self.review_position_changed.emit(position)
            return

        # 1. LẤY DỮ LIỆU TRỰC TIẾP TỪ EDITOR BẢNG BÊN DƯỚI
        main_window = self.window()
        if hasattr(main_window, 'sub_editor') and hasattr(main_window.sub_editor, 'all_segments'):
            subs = main_window.sub_editor.all_segments
        else:
            subs = getattr(self.sub_controller, 'subs', []) or getattr(self.sub_controller, 'live_data', []) or getattr(self.sub_controller, 'subtitles', [])

        # Review Mode A has its own QC queue projection. Never mutate the
        # shared Workspace track or use the Workspace cache after a scope change.
        review_projection = None
        if mode == "review":
            page = getattr(main_window, "page_subtitle_review", None)
            provider = getattr(page, "review_overlay_segments", None)
            if callable(provider):
                review_projection = provider()
                if review_projection is not None:
                    subs = review_projection
                    self._current_playback_sub = None

        current_seg = None

        # AUD-PERF-002: Fast Path (Temporal Locality O(1))
        # Khi phát tuần tự, hầu hết frame nằm trọn trong câu đang phát
        prev_sub = getattr(self, "_current_playback_sub", None)
        if prev_sub and prev_sub.get('start_ms', 0) <= position < prev_sub.get('end_ms', 0):
            prev_idx = prev_sub.get('idx')
            if isinstance(prev_idx, int) and 0 <= prev_idx < len(subs):
                s_ms, e_ms, txt, st, pr = _extract_segment_info(subs[prev_idx])
                if s_ms <= position < e_ms:
                    prev_sub['start_ms'] = s_ms
                    prev_sub['end_ms'] = e_ms
                    prev_sub['text'] = txt
                    prev_sub['stt'] = st or (prev_idx + 1)
                    prev_sub['style_preset'] = pr
                    current_seg = prev_sub
            else:
                current_seg = prev_sub
        if current_seg is None and subs:
            # Thuật toán tìm kiếm nhị phân Bisect O(log N) cho danh sách lớn thay vì quét tuyến tính O(N) ở 60 FPS
            if len(subs) > 30:
                import bisect
                idx = bisect.bisect_right(subs, position, key=lambda it: _extract_segment_info(it)[0])
                for c_idx in (idx - 1, idx - 2, idx):
                    if 0 <= c_idx < len(subs):
                        s_ms, e_ms, txt, st, pr = _extract_segment_info(subs[c_idx])
                        if s_ms <= position < e_ms:
                            current_seg = {
                                'idx': c_idx,
                                'stt': st or (c_idx + 1),
                                'start_ms': s_ms,
                                'end_ms': e_ms,
                                'text': txt,
                                'style_preset': pr,
                            }
                            break
            else:
                for c_idx, item in enumerate(subs):
                    try:
                        s_ms, e_ms, txt, st, pr = _extract_segment_info(item)
                        if s_ms <= position < e_ms:
                            current_seg = {
                                'idx': c_idx,
                                'stt': st or (c_idx + 1),
                                'start_ms': s_ms,
                                'end_ms': e_ms,
                                'text': txt,
                                'style_preset': pr,
                            }
                            break
                    except Exception:
                        continue

        # 3. Đẩy lên Overlay để Render Animation và Đồng bộ Table Highlight / Ô nhập sub
        if current_seg:
            self._current_playback_sub = current_seg
            try:
                stt_val = int(current_seg.get('stt', 0))
            except (TypeError, ValueError):
                stt_val = 0
            seg_text = str(current_seg.get('text', '') or '')
            if seg_text.strip() and seg_text.strip() != "[ Chưa có nội dung ]":
                preset = str(current_seg.get('style_preset') or 'normal').lower().strip()
                if self._last_style_preset != preset:
                    self._last_style_preset = preset
                    self._apply_style_preset(preset)
                render_input = SubtitleRenderInput(
                    segment_id=stt_val,
                    start_ms=int(current_seg.get('start_ms', 0)),
                    end_ms=int(current_seg.get('end_ms', 0)),
                    text=seg_text,
                    style_preset=preset,
                )

                visual_time = position
                effective_playing = bool(self.player.isPlaying()) and mode != "none"
                if not effective_playing and (visual_time - render_input.start_ms < 300):
                    visual_time = render_input.start_ms + 300

                self.subtitle_overlay.update_subtitle(render_input, visual_time, is_playing=effective_playing)
            else:
                self.subtitle_overlay.clear_subtitle()

            # [FIX] Kích hoạt thanh Highlight của bảng Editor & ô nhập sub (CHẶN trong REVIEW mode)
            if mode != "review":
                active_idx = current_seg.get('idx')
                editor = getattr(main_window, 'sub_editor', None)
                editor_desynced = (
                    self.player.isPlaying()
                    and editor is not None
                    and isinstance(active_idx, int)
                    and getattr(editor, 'current_index', None) != active_idx
                )
                if self._last_highlighted_stt != stt_val or editor_desynced:
                    self._last_highlighted_stt = stt_val
                    if editor is not None:
                        if stt_val > 0 and hasattr(editor, 'highlight_row_by_stt'):
                            editor.highlight_row_by_stt(stt_val)
                        elif isinstance(active_idx, int) and hasattr(editor, 'sync_playback_highlight'):
                            editor.sync_playback_highlight(active_idx)
        else:
            self._current_playback_sub = None
            self.subtitle_overlay.clear_subtitle()
            
            # [FIX] Xóa Highlight khi kim thời gian rơi vào khoảng nghỉ (CHẶN trong REVIEW mode)
            if mode != "review" and self._last_highlighted_stt is not None:
                self._last_highlighted_stt = None
                if hasattr(main_window, 'sub_editor'):
                    main_window.sub_editor.clear_highlight()
        self.update_time_label(position)
        if mode == "workspace":
            self.timeline_position_changed.emit(position)
        elif mode == "review":
            self.review_position_changed.emit(position)

    def duration_changed(self, duration):
        self.slider_seek.setRange(0, duration)
        self.update_time_label()

    def _on_slider_pressed(self):
        if self.get_playback_mode() != "workspace":
            return
        self._was_playing_before_scrub = bool(self.player.isPlaying())
        if self._was_playing_before_scrub:
            self.player.pause()

    def _on_slider_moved(self, value):
        if self.get_playback_mode() != "workspace":
            return
        self.update_time_label(value)
        import time
        now = time.time()
        if not hasattr(self, "_last_slider_seek_time"):
            self._last_slider_seek_time = 0.0
        if now - self._last_slider_seek_time >= 0.05:
            self._last_slider_seek_time = now
            self.set_position(value)

    def _on_slider_released(self):
        if self.get_playback_mode() != "workspace":
            self._was_playing_before_scrub = False
            return
        final_pos = self.slider_seek.value()
        self.set_position(final_pos)
        if getattr(self, "_was_playing_before_scrub", False):
            self._was_playing_before_scrub = False
            self.player.play()

    def set_position(self, position):
        mode = self.get_playback_mode()
        # In REVIEW mode, Workspace set_position calls are blocked so hidden Workspace never seeks Review player.
        if mode == "review":
            return
        pos_int = int(position)
        self._current_pos_ms = pos_int
        self._pending_seek_target_ms = pos_int
        self._pending_seek_ts = time.monotonic()
        bounds = getattr(self, "_segment_bounds", None)
        seek_tol_ms = int(getattr(self, "_SEGMENT_START_SEEK_TOLERANCE_MS", 150))
        if bounds and (pos_int < bounds[0] - seek_tol_ms or pos_int >= bounds[1]):
            self._segment_bounds = None
            self._segment_playback_active = False
            self._deactivate_filtered_audio()
        if hasattr(self, 'sub_controller'):
            if not hasattr(self, 'player') or not getattr(self.player, 'isPlaying', lambda: False)():
                self._sync_subtitle_position(pos_int)
        self.player.setPosition(pos_int)
        if getattr(self, "_filtered_audio_active", False) and getattr(self, "_aux_player", None) is not None:
            bounds = getattr(self, "_segment_bounds", None)
            clip_bounds = getattr(self, "_filtered_audio_bounds", None)
            if bounds is not None and bounds == clip_bounds:
                expected_aux_pos = max(0, pos_int - int(bounds[0]))
                self._aux_player.setPosition(expected_aux_pos)
                self._last_aux_resync_ts = time.monotonic()
            else:
                self._deactivate_filtered_audio()
        self._in_set_position = True
        try:
            self.position_changed(pos_int)
        finally:
            self._in_set_position = False
        # ÉP CẬP NHẬT LABEL NGAY LẬP TỨC ĐỂ HIỂN THỊ REALTIME KHI SCRUBBING
        self.update_time_label(pos_int)

    def set_volume(self, volume):
        vol = max(0.0, min(1.0, volume / 100.0))
        self.audio_output.setVolume(vol)
        if getattr(self, "_aux_audio_output", None) is not None:
            self._aux_audio_output.setVolume(vol)
        self.slider_volume.setToolTip(f"Volume: {volume}%")

    def update_time_label(self, position=None):
        if not hasattr(self, 'lbl_time'):
            return
        if position is None:
            pos = self.player.position()
            position = pos if isinstance(pos, (int, float)) else 0
        else:
            position = position if isinstance(position, (int, float)) else 0
        bounds = getattr(self, "_segment_bounds", None)
        playback_active = getattr(self, "_segment_playback_active", False)
        
        # Chỉ hiển thị Local Time khi đang Focus
        if bounds:
            start_ms, end_ms = bounds
            
            # Tính thời gian tương đối
            local_position = max(0, position - start_ms)
            local_duration = max(0, end_ms - start_ms)
            
            # Đảm bảo local_position không vượt quá local_duration
            local_position = min(local_position, local_duration)
            
            pos_str = self.format_time(local_position)
            dur_str = self.format_time(local_duration)
            self.lbl_time.setText(f"{pos_str} / {dur_str}")
            from ui.theme import Theme
            self.lbl_time.setStyleSheet(f"color: {Theme.CYAN};")
        else:
            # Global Time
            pos_str = self.format_time(position)
            dur_str = self.format_time(self.player.duration())
            sub_info = ""
            current_sub = getattr(self, "_current_playback_sub", None)
            if current_sub:
                stt_val = current_sub.get("stt", "")
                start_ms = current_sub.get("start_ms", 0)
                end_ms = current_sub.get("end_ms", 0)
                sub_len_s = max(0, (end_ms - start_ms) / 1000.0)
                if sub_len_s > 0:
                    sub_info = f"  •  [Sub #{stt_val}: {sub_len_s:.1f}s]"
            full_time_txt = f"{pos_str} / {dur_str}{sub_info}"
            self.lbl_time.setText(full_time_txt)
            self.lbl_time.setToolTip(full_time_txt)
            if sub_info:
                from ui.theme import Theme
                self.lbl_time.setStyleSheet(f"color: {Theme.CYAN};")
            else:
                self.lbl_time.setStyleSheet("")
    def format_time(self, ms):
        try:
            ms = int(ms)
        except (TypeError, ValueError):
            ms = 0
        s = ms // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    # ------------------------------------------------------------------
    # Dual-Player Audio Sync (Nghe thử từng đoạn sub đã Lọc tiếng rên)
    # ------------------------------------------------------------------
    def is_moan_filter_enabled(self) -> bool:
        return bool(getattr(self, "_moan_filter_enabled", False))

    def _ensure_aux_player(self):
        if self._aux_player is None:
            self._aux_player = QMediaPlayer(self)
            self._aux_audio_output = QAudioOutput(self)
            self._aux_player.setAudioOutput(self._aux_audio_output)
            self._sync_default_audio_output()
            if hasattr(self.audio_output, "volume"):
                self._aux_audio_output.setVolume(self.audio_output.volume())
            if hasattr(self._aux_audio_output, "setMuted"):
                self._aux_audio_output.setMuted(True)
            if hasattr(self._aux_player, "mediaStatusChanged"):
                self._aux_player.mediaStatusChanged.connect(self._on_aux_media_status_changed)
            if hasattr(self._aux_player, "errorOccurred"):
                self._aux_player.errorOccurred.connect(self._on_aux_player_error)

    @staticmethod
    def _get_filtered_audio_filter_str() -> str:
        from core.media.segment_audio_exporter import build_preview_moan_suppress_filter

        return build_preview_moan_suppress_filter()

    @staticmethod
    def _build_filtered_segment_cache_key(
        video_path: str, start_ms: int, end_ms: int, audio_filter: str
    ) -> tuple:
        abs_path = os.path.abspath(video_path)
        try:
            st = os.stat(abs_path)
            mtime_ns, size = int(st.st_mtime_ns), int(st.st_size)
        except OSError:
            mtime_ns, size = 0, 0
        return (abs_path, mtime_ns, size, int(start_ms), int(end_ms), str(audio_filter))

    @staticmethod
    def _build_filtered_segment_cache_path(cache_key: tuple) -> str:
        abs_path, mtime_ns, size, start_ms, end_ms, audio_filter = cache_key
        sig = f"{abs_path}|{mtime_ns}|{size}|{start_ms}|{end_ms}|{audio_filter}"
        digest = hashlib.sha1(sig.encode("utf-8", errors="ignore")).hexdigest()[:16]
        cache_dir = os.path.join(tempfile.gettempdir(), "ai_subtitle_filtered_audio")
        return os.path.join(cache_dir, f"moan_seg_{digest}_{start_ms}_{end_ms}.wav")

    def _remember_filtered_segment_cache(self, cache_key: tuple, wav_path: str):
        cache = getattr(self, "_filtered_segment_cache", None)
        if cache is None:
            cache = OrderedDict()
            self._filtered_segment_cache = cache
        cache[cache_key] = wav_path
        cache.move_to_end(cache_key)
        max_items = int(getattr(self, "_FILTERED_SEGMENT_CACHE_MAX", 8))
        while len(cache) > max_items:
            _old_key, old_path = cache.popitem(last=False)
            if (
                old_path
                and old_path != getattr(self, "_filtered_audio_cache_path", None)
                and os.path.exists(old_path)
            ):
                try:
                    os.remove(old_path)
                except OSError:
                    pass

    def _is_filtered_clip_loaded_for(
        self, video_path: str, start_ms: int, end_ms: int, wav_path: str | None = None
    ) -> bool:
        aux = getattr(self, "_aux_player", None)
        if aux is None or not getattr(self, "_filtered_audio_ready", False):
            return False
        if getattr(self, "_filtered_audio_video_path", None) != video_path:
            return False
        if getattr(self, "_filtered_audio_bounds", None) != (int(start_ms), int(end_ms)):
            return False
        cur_wav = getattr(self, "_filtered_audio_cache_path", None)
        if not cur_wav or not os.path.exists(cur_wav):
            return False
        if wav_path is not None and cur_wav != wav_path:
            return False
        if hasattr(aux, "mediaStatus"):
            status = aux.mediaStatus()
            if status not in (
                QMediaPlayer.LoadedMedia,
                QMediaPlayer.BufferedMedia,
                QMediaPlayer.EndOfMedia,
            ):
                return False
        return True

    def _cancel_filtered_audio_worker(self):
        worker = getattr(self, "_filtered_audio_worker", None)
        if worker is not None:
            try:
                worker.cancel()
                if worker.isRunning():
                    worker.wait(1000)
            except Exception:
                pass
            self._filtered_audio_worker = None

    def _activate_filtered_audio(self, *, aux_pos: int | None = None, start_playback: bool = False):
        if self.get_playback_mode() != "workspace":
            return
        if (
            not getattr(self, "_moan_filter_enabled", False)
            or not getattr(self, "_filtered_audio_ready", False)
            or getattr(self, "_aux_player", None) is None
            or getattr(self, "_aux_audio_output", None) is None
        ):
            return
        bounds = getattr(self, "_segment_bounds", None)
        clip_bounds = getattr(self, "_filtered_audio_bounds", None)
        if bounds is None or bounds != clip_bounds:
            return
        self._activating_filtered_audio = True
        try:
            if hasattr(self.audio_output, "volume"):
                self._aux_audio_output.setVolume(self.audio_output.volume())
            if hasattr(self._aux_player, "setPlaybackRate") and hasattr(self.player, "playbackRate"):
                self._aux_player.setPlaybackRate(self.player.playbackRate())
            if aux_pos is None:
                aux_pos = max(0, int(self.get_current_time_ms()) - int(bounds[0]))
            target_aux_pos = max(0, int(aux_pos))
            # An toàn chống câm: nếu _aux_player đang ở EndOfMedia trước khi phát lại cùng đoạn
            if (
                start_playback
                and hasattr(self._aux_player, "mediaStatus")
                and self._aux_player.mediaStatus() == QMediaPlayer.EndOfMedia
            ):
                if hasattr(self._aux_player, "stop"):
                    self._aux_player.stop()
            self._aux_player.setPosition(target_aux_pos)
            self._last_aux_resync_ts = time.monotonic()
            if not getattr(self, "_filtered_audio_active", False):
                self._pre_filter_main_muted = bool(
                    self.audio_output.isMuted()
                    if getattr(self, "audio_output", None) is not None and hasattr(self.audio_output, "isMuted")
                    else False
                )
            if hasattr(self.audio_output, "setMuted"):
                self.audio_output.setMuted(True)
            if hasattr(self._aux_audio_output, "setMuted"):
                self._aux_audio_output.setMuted(bool(self._pre_filter_main_muted))
            self._filtered_audio_active = True
            if start_playback:
                self._aux_player.play()
                if (
                    hasattr(self._aux_player, "playbackState")
                    and self._aux_player.playbackState() != QMediaPlayer.PlayingState
                    and getattr(self, "_filtered_audio_cache_path", None)
                    and os.path.exists(self._filtered_audio_cache_path)
                ):
                    self._filtered_audio_active = False
                    self._filtered_audio_ready = False
                    if hasattr(self.audio_output, "setMuted"):
                        self.audio_output.setMuted(bool(getattr(self, "_pre_filter_main_muted", False)))
                    self._pending_segment_play = (
                        int(getattr(self, "_filtered_audio_job_id", 0)),
                        int(bounds[0]),
                        int(bounds[1]),
                    )
                    self._activating_filtered_audio = False
                    self._aux_player.setSource(QUrl.fromLocalFile(self._filtered_audio_cache_path))
                    return
                self.player.play()
            elif self.isPlaying():
                self._aux_player.play()
            else:
                self._aux_player.pause()
        finally:
            self._activating_filtered_audio = False

    def _deactivate_filtered_audio(self, *, clear_pending: bool = True):
        was_active = bool(getattr(self, "_filtered_audio_active", False))
        self._filtered_audio_active = False
        if clear_pending:
            self._pending_segment_play = None
        # Only restore main audio mute state if filtered audio had temporarily muted it; NEVER force unmute user mute!
        if was_active and getattr(self, "audio_output", None) is not None and hasattr(self.audio_output, "setMuted"):
            self.audio_output.setMuted(bool(getattr(self, "_pre_filter_main_muted", False)))
        if getattr(self, "_aux_audio_output", None) is not None and hasattr(self._aux_audio_output, "setMuted"):
            self._aux_audio_output.setMuted(True)
        if getattr(self, "_aux_player", None) is not None:
            self._aux_player.pause()

    def _request_segment_filtered_audio(
        self, start_ms: int, end_ms: int, *, auto_play: bool = False
    ) -> bool:
        start_ms, end_ms = int(start_ms), int(end_ms)
        video_path = getattr(self, "_original_video_path", None)
        if (
            not getattr(self, "_moan_filter_enabled", False)
            or not video_path
            or not os.path.exists(video_path)
            or not (0 <= start_ms < end_ms)
        ):
            return False
        audio_filter = self._get_filtered_audio_filter_str()
        if not audio_filter:
            return False

        cache_key = self._build_filtered_segment_cache_key(video_path, start_ms, end_ms, audio_filter)
        cached_wav = getattr(self, "_filtered_segment_cache", {}).get(cache_key)
        out_wav = cached_wav or self._build_filtered_segment_cache_path(cache_key)

        if self._is_filtered_clip_loaded_for(video_path, start_ms, end_ms, out_wav):
            self._remember_filtered_segment_cache(cache_key, out_wav)
            if auto_play:
                self._pending_segment_play = None
                self._activate_filtered_audio(aux_pos=0, start_playback=True)
            elif self.isPlaying() and getattr(self, "_segment_playback_active", False):
                expected_aux = max(0, int(self.get_current_time_ms()) - start_ms)
                self._activate_filtered_audio(aux_pos=expected_aux, start_playback=False)
            return True

        existing_worker = getattr(self, "_filtered_audio_worker", None)
        if (
            not auto_play
            and existing_worker is not None
            and existing_worker.isRunning()
            and getattr(existing_worker, "video_path", None) == video_path
            and getattr(existing_worker, "start_ms", None) == start_ms
            and getattr(existing_worker, "end_ms", None) == end_ms
            and getattr(existing_worker, "audio_filter", None) == audio_filter
        ):
            return True

        self._filtered_audio_job_id = int(getattr(self, "_filtered_audio_job_id", 0)) + 1
        job_id = self._filtered_audio_job_id
        self._cancel_filtered_audio_worker()
        self._pending_segment_play = (job_id, start_ms, end_ms) if auto_play else None

        if os.path.exists(out_wav) and os.path.getsize(out_wav) > 44:
            self._remember_filtered_segment_cache(cache_key, out_wav)
            self._on_filtered_audio_ready(job_id, video_path, start_ms, end_ms, out_wav)
            return True

        # Giữ nguyên tiếng gốc trong lúc cắt-lọc đoạn (~80-150ms)
        self._deactivate_filtered_audio(clear_pending=False)
        worker = _FilteredAudioRenderWorker(
            job_id, video_path, start_ms, end_ms, out_wav, audio_filter, parent=self
        )
        worker.finished_signal.connect(self._on_filtered_audio_ready)
        worker.failed_signal.connect(self._on_filtered_audio_failed)
        self._filtered_audio_worker = worker
        worker.start()
        return True

    def _on_filtered_audio_ready(
        self, job_id: int, video_path: str, start_ms: int, end_ms: int, wav_path: str
    ):
        start_ms, end_ms = int(start_ms), int(end_ms)
        bounds = getattr(self, "_segment_bounds", None)
        if (
            self.get_playback_mode() != "workspace"
            or int(job_id) != int(getattr(self, "_filtered_audio_job_id", 0))
            or not getattr(self, "_moan_filter_enabled", False)
            or getattr(self, "_original_video_path", None) != video_path
            or bounds != (start_ms, end_ms)
        ):
            cached_paths = set(getattr(self, "_filtered_segment_cache", {}).values())
            if (
                wav_path
                and wav_path != getattr(self, "_filtered_audio_cache_path", None)
                and wav_path not in cached_paths
                and os.path.exists(wav_path)
            ):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass
            return

        audio_filter = self._get_filtered_audio_filter_str()
        if audio_filter:
            cache_key = self._build_filtered_segment_cache_key(
                video_path, start_ms, end_ms, audio_filter
            )
            self._remember_filtered_segment_cache(cache_key, wav_path)

        self._filtered_audio_cache_path = wav_path
        self._filtered_audio_video_path = video_path
        self._filtered_audio_bounds = (start_ms, end_ms)
        self._filtered_audio_ready = False
        self._ensure_aux_player()
        self._aux_player.setSource(QUrl.fromLocalFile(wav_path))
        if hasattr(self._aux_player, "mediaStatus"):
            status = self._aux_player.mediaStatus()
            if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
                self._on_aux_media_status_changed(status)

    def _on_filtered_audio_failed(self, job_id: int, _error_msg: str):
        if int(job_id) != int(getattr(self, "_filtered_audio_job_id", 0)):
            return
        pending = getattr(self, "_pending_segment_play", None)
        self._deactivate_filtered_audio(clear_pending=True)
        if (
            self.get_playback_mode() == "workspace"
            and pending is not None
            and pending[0] == int(job_id)
            and getattr(self, "_segment_bounds", None) == (pending[1], pending[2])
        ):
            # Fallback phát ngay bằng âm gốc trên player chính, không bao giờ treo nút Play
            self._segment_playback_active = True
            self.player.play()

    def _on_aux_player_error(self, error, _error_string=""):
        if error == QMediaPlayer.NoError:
            return
        pending = getattr(self, "_pending_segment_play", None)
        self._deactivate_filtered_audio(clear_pending=True)
        if (
            self.get_playback_mode() == "workspace"
            and pending is not None
            and getattr(self, "_segment_bounds", None) == (pending[1], pending[2])
        ):
            self._segment_playback_active = True
            self.player.play()

    def _on_aux_media_status_changed(self, status):
        if status not in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            return
        self._filtered_audio_ready = True
        if self.get_playback_mode() != "workspace":
            return
        if getattr(self, "_activating_filtered_audio", False) or getattr(self, "_filtered_audio_active", False):
            return
        if not getattr(self, "_moan_filter_enabled", False):
            return
        bounds = getattr(self, "_segment_bounds", None)
        clip_bounds = getattr(self, "_filtered_audio_bounds", None)
        if bounds is None or bounds != clip_bounds:
            return
        pending = getattr(self, "_pending_segment_play", None)
        if pending is not None and pending == (
            int(getattr(self, "_filtered_audio_job_id", 0)),
            int(bounds[0]),
            int(bounds[1]),
        ):
            self._pending_segment_play = None
            self._segment_playback_active = True
            self._activate_filtered_audio(aux_pos=0, start_playback=True)
        elif self.isPlaying() and getattr(self, "_segment_playback_active", False):
            expected_aux_pos = max(0, int(self.get_current_time_ms()) - int(bounds[0]))
            self._activate_filtered_audio(aux_pos=expected_aux_pos, start_playback=False)

    def set_moan_filter_enabled(self, enabled: bool):
        enabled = bool(enabled)
        self._moan_filter_enabled = enabled
        if not enabled:
            self._filtered_audio_job_id = int(getattr(self, "_filtered_audio_job_id", 0)) + 1
            self._cancel_filtered_audio_worker()
            self._deactivate_filtered_audio(clear_pending=True)
            return

        bounds = getattr(self, "_segment_bounds", None)
        if bounds is None:
            return
        self._request_segment_filtered_audio(int(bounds[0]), int(bounds[1]), auto_play=False)

    def cleanup_filtered_audio(self):
        """Hủy render nền, nhả file handle trên player phụ và xóa toàn bộ cache WAV tạm."""
        self._filtered_audio_job_id = int(getattr(self, "_filtered_audio_job_id", 0)) + 1
        self._cancel_filtered_audio_worker()
        self._deactivate_filtered_audio(clear_pending=True)
        if getattr(self, "_aux_player", None) is not None:
            try:
                self._aux_player.stop()
                self._aux_player.setSource(QUrl())
            except Exception:
                pass
        paths_to_remove = set()
        cache = getattr(self, "_filtered_segment_cache", None)
        if cache:
            paths_to_remove.update(p for p in cache.values() if p)
            cache.clear()
        cache_path = getattr(self, "_filtered_audio_cache_path", None)
        if cache_path:
            paths_to_remove.add(cache_path)
        self._filtered_audio_cache_path = None
        self._filtered_audio_video_path = None
        self._filtered_audio_bounds = None
        self._filtered_audio_ready = False
        for path in paths_to_remove:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def cleanup(self):
        self.cancel_segment_playback()
        self.cleanup_filtered_audio()
        self.player.stop()
        self.player.setSource(QUrl())
        self.empty_state_lbl.show()
        self.slider_seek.setValue(0)
        self._current_playback_sub = None
        self.lbl_time.setText("00:00 / 00:00")
        self.lbl_time.setStyleSheet("")
        
        # [FIX] Dọn dẹp "bóng ma" phụ đề kẹt trên màn hình
        if hasattr(self, 'subtitle_overlay') and self.subtitle_overlay:
            self.subtitle_overlay.clear_subtitle()
        if hasattr(self, 'sub_controller') and self.sub_controller:
            self.sub_controller.load_srt(None)

    def shutdown(self):
        """Giải phóng hoàn toàn QMediaPlayer/QAudioOutput & tách QVideoSink trước khi hủy cửa sổ (tránh crash nvd3dumx.dll)."""
        if getattr(self, "_media_shutdown_done", False):
            return
        self._media_shutdown_done = True
        tw_worker = getattr(self, "_transcode_worker", None)
        if tw_worker is not None:
            try:
                if callable(getattr(tw_worker, "cancel", None)):
                    tw_worker.cancel()
                if callable(getattr(tw_worker, "isRunning", None)) and tw_worker.isRunning():
                    tw_worker.wait(1000)
            except Exception:
                pass
        try:
            self.cancel_segment_playback()
        except Exception:
            pass
        try:
            self.cleanup_filtered_audio()
        except Exception:
            pass

        aux_player = getattr(self, "_aux_player", None)
        if aux_player is not None:
            try:
                aux_player.blockSignals(True)
                aux_player.stop()
                aux_player.setSource(QUrl())
                aux_player.setAudioOutput(None)
                aux_player.deleteLater()
            except Exception:
                pass
            self._aux_player = None
        aux_audio = getattr(self, "_aux_audio_output", None)
        if aux_audio is not None:
            try:
                aux_audio.deleteLater()
            except Exception:
                pass
            self._aux_audio_output = None

        # Ẩn khung vẽ video trước khi tháo sink/player để tránh repaint đồng thời vào frame đang hủy
        video_view = getattr(self, "video_view", None)
        if video_view is not None:
            try:
                video_view.hide()
            except Exception:
                pass

        player = getattr(self, "player", None)
        if player is not None:
            try:
                player.blockSignals(True)
            except Exception:
                pass
            try:
                player.stop()
            except Exception:
                pass
            try:
                player.setSource(QUrl())
            except Exception:
                pass
            try:
                player.setVideoOutput(None)
            except Exception:
                pass
            try:
                player.setAudioOutput(None)
            except Exception:
                pass
            try:
                player.deleteLater()
            except Exception:
                pass
            self.player = None

        # Xóa QVideoFrame cuối cùng khỏi QVideoSink và gỡ video_item khỏi scene trước khi hủy cửa sổ
        video_item = getattr(self, "video_item", None)
        if video_item is not None:
            try:
                sink = video_item.videoSink() if callable(getattr(video_item, "videoSink", None)) else None
                if sink is not None:
                    sink.setVideoFrame(QVideoFrame())
            except Exception:
                pass
            try:
                scene = getattr(self, "scene", None)
                if scene is not None and video_item.scene() is scene:
                    scene.removeItem(video_item)
            except Exception:
                pass

        audio_out = getattr(self, "audio_output", None)
        if audio_out is not None:
            try:
                audio_out.deleteLater()
            except Exception:
                pass
            self.audio_output = None


class ClickableSlider(QSlider):
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            w = max(1, self.width())
            ratio = max(0.0, min(1.0, event.position().x() / w))
            val = self.minimum() + int((self.maximum() - self.minimum()) * ratio)
            self.setValue(val)
            self.sliderMoved.emit(self.value())
        super().mousePressEvent(event)
