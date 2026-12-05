"""Shared Playback Coordinator — Single VideoPlayerWidget across 3 modes (WORKSPACE / REVIEW / NONE).

Implements Subtitle Final Review V1.1 Sections 2 & 3:
- Never creates a second VideoPlayerWidget or QMediaPlayer for Review.
- Moves the existing `video_stack` container between persistent host widgets on the GUI thread.
- Preserves object identity of video_player, main QMediaPlayer, and QVideoSink.
- Stores two logical contexts (workspace vs review) and restores volume/mute/rate/position
  without auto-resuming playback or forcing unmute.
- Guards re-entrancy & rapid tab switches via a monotonic mode_epoch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QApplication, QWidget


class PlaybackMode(Enum):
    WORKSPACE = "workspace"
    REVIEW = "review"
    NONE = "none"


@dataclass
class WorkspacePlaybackContext:
    position_ms: int = 0
    playback_rate: float = 1.0
    volume_pct: int = 80
    muted: bool = False
    preview_enabled: bool = True
    moan_filter_enabled: bool = False
    selected_index: int = -1
    selected_ids: list[str] = field(default_factory=list)


@dataclass
class ReviewPlaybackContext:
    position_ms: int = 0
    block_index: int = 0
    turn_index: int = 0
    mode: str = "selected"
    page: int = 0
    selected_ids: list[str] = field(default_factory=list)


class SharedPlaybackCoordinator(QObject):
    """Coordinates host ownership, permissions, and context switching for the single VideoPlayerWidget."""

    mode_changed = Signal(str, int)  # (mode.value, mode_epoch)

    def __init__(
        self,
        *,
        video_player,
        video_stack: QWidget,
        workspace_host: QWidget,
        review_host: QWidget,
        parking_host: QWidget,
        dock_pip_callback: Optional[Callable[[], None]] = None,
        stop_jog_callback: Optional[Callable[[], None]] = None,
        lock_timeline_input_callback: Optional[Callable[[bool], None]] = None,
        cancel_review_playback_callback: Optional[Callable[[], None]] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.video_player = video_player
        self.video_stack = video_stack
        self.workspace_host = workspace_host
        self.review_host = review_host
        self.parking_host = parking_host

        self._dock_pip_cb = dock_pip_callback
        self._stop_jog_cb = stop_jog_callback
        self._lock_timeline_cb = lock_timeline_input_callback
        self._cancel_review_cb = cancel_review_playback_callback

        self._owner: PlaybackMode = PlaybackMode.WORKSPACE
        self._owner_visible: bool = False
        self._mode_epoch: int = 0
        self._current_host: Optional[QWidget] = workspace_host
        self._in_transition: bool = False

        self.workspace_ctx = WorkspacePlaybackContext()
        self.review_ctx = ReviewPlaybackContext()
        self._review_context_initialized: bool = False

        # Ensure initial player mode matches NONE until owner tab becomes visible
        if hasattr(self.video_player, "set_playback_mode"):
            self.video_player.set_playback_mode(self.mode.value, epoch=self._mode_epoch)

    @property
    def owner(self) -> PlaybackMode:
        return self._owner

    @property
    def is_owner_visible(self) -> bool:
        return self._owner_visible

    @property
    def mode(self) -> PlaybackMode:
        if not self._owner_visible:
            return PlaybackMode.NONE
        return self._owner

    def is_review_owner(self) -> bool:
        return self._owner == PlaybackMode.REVIEW

    def is_workspace_owner(self) -> bool:
        return self._owner == PlaybackMode.WORKSPACE

    @property
    def mode_epoch(self) -> int:
        return self._mode_epoch

    @property
    def current_host(self) -> Optional[QWidget]:
        return self._current_host

    def is_workspace_mode(self) -> bool:
        return self.mode == PlaybackMode.WORKSPACE

    def is_review_mode(self) -> bool:
        return self.mode == PlaybackMode.REVIEW

    def is_none_mode(self) -> bool:
        return self.mode == PlaybackMode.NONE

    def _assert_gui_thread(self) -> None:
        app = QApplication.instance()
        if app is not None and QThread.currentThread() is not app.thread():
            raise RuntimeError("SharedPlaybackCoordinator must run on the Qt GUI thread.")

    def _host_for_mode(self, mode: PlaybackMode) -> QWidget:
        if mode == PlaybackMode.WORKSPACE:
            return self.workspace_host
        if mode == PlaybackMode.REVIEW:
            return self.review_host
        return self.parking_host

    def _capture_current_context(self) -> None:
        vp = self.video_player
        if vp is None:
            return
        player = getattr(vp, "player", None)
        audio_out = getattr(vp, "audio_output", None)

        cur_pos = 0
        try:
            cur_pos = int(vp.get_current_time_ms()) if hasattr(vp, "get_current_time_ms") else int(player.position())
        except Exception:
            cur_pos = 0

        cur_mode = self.mode
        if cur_mode == PlaybackMode.WORKSPACE:
            self.workspace_ctx.position_ms = max(0, cur_pos)
            try:
                if player is not None and hasattr(player, "playbackRate"):
                    self.workspace_ctx.playback_rate = float(player.playbackRate() or 1.0)
            except Exception:
                pass
            try:
                if hasattr(vp, "slider_volume"):
                    self.workspace_ctx.volume_pct = int(vp.slider_volume.value())
                elif audio_out is not None and hasattr(audio_out, "volume"):
                    self.workspace_ctx.volume_pct = int(round(float(audio_out.volume()) * 100))
            except Exception:
                pass
            try:
                if audio_out is not None and hasattr(audio_out, "isMuted"):
                    # Do not capture temporary main-audio mute caused by active filtered aux playback
                    if not getattr(vp, "_filtered_audio_active", False):
                        self.workspace_ctx.muted = bool(audio_out.isMuted())
            except Exception:
                pass
            try:
                if hasattr(vp, "sub_controller"):
                    self.workspace_ctx.preview_enabled = bool(getattr(vp.sub_controller, "is_enabled", True))
            except Exception:
                pass
            try:
                self.workspace_ctx.moan_filter_enabled = bool(getattr(vp, "_moan_filter_enabled", False))
            except Exception:
                pass
        elif cur_mode == PlaybackMode.REVIEW:
            self.review_ctx.position_ms = max(0, cur_pos)
            self._review_context_initialized = True
            # Persist user volume/mute changes made during Review so returning doesn't force unmute
            try:
                if hasattr(vp, "slider_volume"):
                    self.workspace_ctx.volume_pct = int(vp.slider_volume.value())
            except Exception:
                pass
            try:
                if audio_out is not None and hasattr(audio_out, "isMuted"):
                    self.workspace_ctx.muted = bool(audio_out.isMuted())
            except Exception:
                pass

    def _stop_all_active_playback_and_side_engines(self) -> None:
        vp = self.video_player
        # 1. Cancel review playlist controller first (stops seek timers / play_intent)
        if callable(self._cancel_review_cb):
            try:
                self._cancel_review_cb()
            except Exception:
                pass

        # 2. Stop JogAudioEngine & lock timeline input while transitioning
        if callable(self._stop_jog_cb):
            try:
                self._stop_jog_cb()
            except Exception:
                pass

        # 3. Pause main player, cancel segment playback, deactivate aux filtered audio
        if vp is not None:
            try:
                vp._was_playing_before_scrub = False
                vp._pending_segment_play = None
            except Exception:
                pass
            if hasattr(vp, "cancel_segment_playback"):
                try:
                    vp.cancel_segment_playback(pause=True)
                except Exception:
                    pass
            if hasattr(vp, "player") and vp.player is not None:
                try:
                    vp.player.pause()
                except Exception:
                    pass
            if hasattr(vp, "_deactivate_filtered_audio"):
                try:
                    vp._deactivate_filtered_audio(clear_pending=True)
                except Exception:
                    pass
            if hasattr(vp, "_cancel_filtered_audio_worker"):
                try:
                    vp._cancel_filtered_audio_worker()
                except Exception:
                    pass
            # Pause overlay animation timer so no hidden 16ms timer ticks in NONE
            overlay = getattr(vp, "subtitle_overlay", None)
            if overlay is not None:
                anim_timer = getattr(overlay, "_anim_timer", None) or getattr(overlay, "anim_timer", None)
                if anim_timer is not None and hasattr(anim_timer, "stop"):
                    try:
                        anim_timer.stop()
                    except Exception:
                        pass

        # 4. Always dock/close PiP before moving host (keeps stack index 0)
        if callable(self._dock_pip_cb):
            try:
                self._dock_pip_cb()
            except Exception:
                pass
        if self.video_stack is not None and hasattr(self.video_stack, "setCurrentIndex"):
            try:
                self.video_stack.setCurrentIndex(0)
            except Exception:
                pass

    def move_shared_player(self, target_host: QWidget) -> None:
        """Reparent the single `video_stack` into `target_host` without recreating media decoder."""
        self._assert_gui_thread()
        stack = self.video_stack
        if stack is None or target_host is None:
            return
        if self._current_host is target_host and stack.parentWidget() is target_host:
            if hasattr(stack, "setCurrentIndex"):
                stack.setCurrentIndex(0)
            if target_host is self.parking_host:
                stack.hide()
            else:
                stack.show()
            return

        stack.hide()
        if self._current_host is not None and self._current_host.layout() is not None:
            self._current_host.layout().removeWidget(stack)
        if target_host.layout() is not None:
            target_host.layout().addWidget(stack)
        self._current_host = target_host
        if hasattr(stack, "setCurrentIndex"):
            stack.setCurrentIndex(0)
        if target_host is not self.parking_host:
            stack.show()
            if hasattr(self.video_player, "view") and hasattr(self.video_player.view, "fit_video"):
                try:
                    self.video_player.view.fit_video()
                except Exception:
                    pass

    def _apply_mode_settings(self, target_mode: PlaybackMode) -> None:
        vp = self.video_player
        if vp is None:
            return
        player = getattr(vp, "player", None)
        audio_out = getattr(vp, "audio_output", None)

        # Grant new mode permission first
        if hasattr(vp, "set_playback_mode"):
            vp.set_playback_mode(target_mode.value, epoch=self._mode_epoch)

        if callable(self._lock_timeline_cb):
            try:
                self._lock_timeline_cb(target_mode != PlaybackMode.WORKSPACE)
            except Exception:
                pass

        if target_mode == PlaybackMode.WORKSPACE:
            # Restore saved workspace playback preferences (never auto-play, never force unmute)
            try:
                if player is not None and hasattr(player, "setPlaybackRate"):
                    player.setPlaybackRate(float(self.workspace_ctx.playback_rate or 1.0))
            except Exception:
                pass
            try:
                if hasattr(vp, "slider_volume"):
                    vp.slider_volume.blockSignals(True)
                    vp.slider_volume.setValue(int(self.workspace_ctx.volume_pct))
                    vp.slider_volume.blockSignals(False)
                if hasattr(vp, "set_volume"):
                    vp.set_volume(int(self.workspace_ctx.volume_pct))
            except Exception:
                pass
            try:
                if audio_out is not None and hasattr(audio_out, "setMuted"):
                    audio_out.setMuted(bool(self.workspace_ctx.muted))
            except Exception:
                pass
            try:
                if hasattr(vp, "sub_controller"):
                    vp.sub_controller.is_enabled = bool(self.workspace_ctx.preview_enabled)
            except Exception:
                pass
            try:
                vp._moan_filter_enabled = bool(self.workspace_ctx.moan_filter_enabled)
            except Exception:
                pass
            # Restore workspace position (guarded, paused)
            if self.workspace_ctx.position_ms >= 0 and getattr(vp, "_original_video_path", None):
                try:
                    vp.set_position(int(self.workspace_ctx.position_ms))
                except Exception:
                    pass
            if hasattr(vp, "refresh_current_subtitle"):
                try:
                    vp.refresh_current_subtitle()
                except Exception:
                    pass

        elif target_mode == PlaybackMode.REVIEW:
            # Review defaults: 1x rate, original audio (moan filter disabled), overlay enabled, preserve mute/volume
            try:
                if hasattr(vp, "_deactivate_filtered_audio"):
                    vp._deactivate_filtered_audio(clear_pending=True)
            except Exception:
                pass
            try:
                if player is not None and hasattr(player, "setPlaybackRate"):
                    player.setPlaybackRate(1.0)
            except Exception:
                pass
            try:
                if hasattr(vp, "set_volume"):
                    vp.set_volume(int(self.workspace_ctx.volume_pct))
            except Exception:
                pass
            try:
                if audio_out is not None and hasattr(audio_out, "setMuted"):
                    audio_out.setMuted(bool(self.workspace_ctx.muted))
            except Exception:
                pass
            try:
                if hasattr(vp, "sub_controller"):
                    vp.sub_controller.is_enabled = True
            except Exception:
                pass
            if self._review_context_initialized and getattr(vp, "_original_video_path", None):
                try:
                    vp.seek_for_review(int(self.review_ctx.position_ms))
                except Exception:
                    pass
            if hasattr(vp, "refresh_current_subtitle"):
                try:
                    vp.refresh_current_subtitle()
                except Exception:
                    pass

        else:  # PlaybackMode.NONE
            # Strictly paused & silent
            try:
                if player is not None:
                    player.pause()
            except Exception:
                pass
            try:
                if hasattr(vp, "subtitle_overlay") and vp.subtitle_overlay is not None:
                    vp.subtitle_overlay.clear_subtitle()
            except Exception:
                pass

    def set_owner_visible(self, visible: bool) -> int:
        """Grant or revoke active transport permission for the CURRENT lease owner without changing lease."""
        self._assert_gui_thread()
        want_visible = bool(visible) and (self._owner != PlaybackMode.NONE)
        if self._in_transition:
            return self._mode_epoch
        target_host = self._host_for_mode(self._owner)
        if want_visible == self._owner_visible and self._current_host is target_host:
            if not want_visible:
                self._stop_all_active_playback_and_side_engines()
                if callable(self._lock_timeline_cb):
                    try:
                        self._lock_timeline_cb(True)
                    except Exception:
                        pass
            return self._mode_epoch

        self._in_transition = True
        try:
            self._capture_current_context()
            self._mode_epoch += 1
            if hasattr(self.video_player, "set_playback_mode"):
                self.video_player.set_playback_mode(PlaybackMode.NONE.value, epoch=self._mode_epoch)
            self._stop_all_active_playback_and_side_engines()
            self.move_shared_player(target_host)
            self._owner_visible = want_visible
            eff_mode = self.mode
            self._apply_mode_settings(eff_mode)
            self.mode_changed.emit(eff_mode.value, self._mode_epoch)
        finally:
            self._in_transition = False
        return self._mode_epoch

    def acquire_review_lease(self, *, visible: bool = True) -> int:
        """Transfer exclusive shared-player lease from Workspace to Subtitle Review."""
        self._assert_gui_thread()
        if self._in_transition:
            return self._mode_epoch
        self._in_transition = True
        try:
            if self._owner == PlaybackMode.WORKSPACE and self._owner_visible:
                self._capture_current_context()
            self._mode_epoch += 1
            if hasattr(self.video_player, "set_playback_mode"):
                self.video_player.set_playback_mode(PlaybackMode.NONE.value, epoch=self._mode_epoch)
            self._stop_all_active_playback_and_side_engines()
            self.move_shared_player(self.review_host)
            self._owner = PlaybackMode.REVIEW
            self._owner_visible = bool(visible)
            eff_mode = self.mode
            self._apply_mode_settings(eff_mode)
            self.mode_changed.emit(eff_mode.value, self._mode_epoch)
        finally:
            self._in_transition = False
        return self._mode_epoch

    def release_review_lease(self, *, workspace_visible: bool = False) -> int:
        """Explicitly release Review lease and return host/control back to Studio Workspace."""
        self._assert_gui_thread()
        if self._in_transition:
            return self._mode_epoch
        self._in_transition = True
        try:
            if self._owner == PlaybackMode.REVIEW and self._owner_visible:
                self._capture_current_context()
            self.reset_review_context()
            self._mode_epoch += 1
            if hasattr(self.video_player, "set_playback_mode"):
                self.video_player.set_playback_mode(PlaybackMode.NONE.value, epoch=self._mode_epoch)
            self._stop_all_active_playback_and_side_engines()
            self.move_shared_player(self.workspace_host)
            self._owner = PlaybackMode.WORKSPACE
            self._owner_visible = bool(workspace_visible)
            eff_mode = self.mode
            self._apply_mode_settings(eff_mode)
            self.mode_changed.emit(eff_mode.value, self._mode_epoch)
        finally:
            self._in_transition = False
        return self._mode_epoch

    def transition_to(self, target_mode: PlaybackMode) -> int:
        """Backward-compatible mode transition built cleanly on explicit lease + visibility."""
        if target_mode == PlaybackMode.REVIEW:
            return self.acquire_review_lease(visible=True)
        if target_mode == PlaybackMode.WORKSPACE:
            if self._owner == PlaybackMode.REVIEW:
                return self.release_review_lease(workspace_visible=True)
            self._owner = PlaybackMode.WORKSPACE
            return self.set_owner_visible(True)
        return self.set_owner_visible(False)

    def reset_review_context(self) -> None:
        """Reset cached Review playback context without touching Studio Workspace context or media."""
        self.review_ctx = ReviewPlaybackContext()
        self._review_context_initialized = False

    def reset_for_project_switch(self) -> None:
        """Reset cached logical contexts & release any Review lease on project/source switch."""
        self._mode_epoch += 1
        self._stop_all_active_playback_and_side_engines()
        self.workspace_ctx = WorkspacePlaybackContext()
        self.review_ctx = ReviewPlaybackContext()
        self._review_context_initialized = False
        self._owner = PlaybackMode.WORKSPACE
        self._owner_visible = False
        self.move_shared_player(self.workspace_host)
        if hasattr(self.video_player, "set_playback_mode"):
            self.video_player.set_playback_mode(self.mode.value, epoch=self._mode_epoch)

    def shutdown(self) -> None:
        """Cancel all coordinator callbacks & park player cleanly before app shutdown/reload."""
        self._mode_epoch += 1
        self._stop_all_active_playback_and_side_engines()
        self._owner = PlaybackMode.NONE
        self._owner_visible = False
        self.move_shared_player(self.parking_host)
        if hasattr(self.video_player, "set_playback_mode"):
            self.video_player.set_playback_mode(PlaybackMode.NONE.value, epoch=self._mode_epoch)
