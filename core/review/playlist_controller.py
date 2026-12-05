"""Review Playlist Controller — async-seek-safe state machine for Virtual Preview Playlist.

Implements Subtitle Final Review V1.1 Section 4:
- States: IDLE / SEEKING / READY / PLAYING / PAUSED / FINISHED / ERROR.
- Owns block boundary transitions in REVIEW mode (never calls video_player.play_segment()).
- Listens ONLY to real backend player position signals (never synthetic UI set_position callbacks).
- Serializes & coalesces seeks (50ms drag debounce), checks generation + mode + source identity +
  tolerance, latches block completion once, handles seek timeout without skipping blocks.
- Emits played_span_recorded ONLY for actual contiguous playback (never for jumped seeks).
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QMediaPlayer

from core.review.preview_playlist import PreviewBlock, VirtualPreviewPlaylist


class PlaylistState(Enum):
    IDLE = "IDLE"
    SEEKING = "SEEKING"
    READY = "READY"
    PLAYING = "PLAYING"
    PAUSED = "PAUSED"
    FINISHED = "FINISHED"
    ERROR = "ERROR"


class ReviewPlaylistController(QObject):
    """State-machine orchestrator driving the shared VideoPlayerWidget in REVIEW mode."""

    state_changed = Signal(str)  # PlaylistState.value
    preview_position_changed = Signal(int, int, int)  # (preview_ms, source_ms, block_index)
    block_entered = Signal(int, object)  # (block_index, PreviewBlock)
    block_completed = Signal(int, object)  # (block_index, PreviewBlock)
    block_end_latched = Signal(int, int)  # (block_index, source_end_ms)
    playlist_finished = Signal()
    seek_timeout = Signal(int, int)  # (block_index, expected_source_ms)
    played_span_recorded = Signal(int, int)  # (source_start_ms, source_end_ms)

    SEEK_TOLERANCE_MS = 220
    SEEK_TIMEOUT_MS = 2500
    SCRUB_DEBOUNCE_MS = 50
    MAX_CONTIGUOUS_STEP_MS = 1500
    END_BOUNDARY_EPSILON_MS = 40

    def __init__(
        self,
        video_player,
        coordinator=None,
        *,
        seek_timeout_ms: int = SEEK_TIMEOUT_MS,
        scrub_debounce_ms: int = SCRUB_DEBOUNCE_MS,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.video_player = video_player
        self.coordinator = coordinator
        self._seek_timeout_ms = max(100, int(seek_timeout_ms))
        self._scrub_debounce_ms = max(0, int(scrub_debounce_ms))

        self._playlist: Optional[VirtualPreviewPlaylist] = None
        self._state: PlaylistState = PlaylistState.IDLE
        self._generation: int = 0
        self._active_mode_epoch: int = -1
        self._source_identity: str = ""

        self._block_index: int = 0
        self._current_preview_ms: int = 0
        self._current_source_ms: int = 0

        # Async seek tracking
        self._pending_seek: bool = False
        self._expected_source_ms: int = 0
        self._play_intent: bool = False
        self._block_completed_latched: bool = False

        # Contiguous playback tracking (for played_ranges, never counts seek jumps)
        self._last_playing_source_ms: Optional[int] = None
        self._stop_at_block_end: bool = False
        self._range_stop_end_ms: Optional[int] = None

        # Coalesced scrub debounce timer
        self._pending_scrub_preview_ms: Optional[int] = None
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.timeout.connect(self._flush_debounced_scrub)

        # Seek timeout guard timer
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.timeout.connect(self._on_seek_timeout)

        # Wire real backend signals ONLY (never synthetic UI position_changed)
        self._connect_backend_signals()

    def _connect_backend_signals(self) -> None:
        vp = self.video_player
        if vp is None:
            return
        if hasattr(vp, "backend_position_changed"):
            vp.backend_position_changed.connect(self._on_backend_position_changed)
        elif hasattr(vp, "player") and hasattr(vp.player, "positionChanged"):
            vp.player.positionChanged.connect(self._on_backend_position_changed)

        player = getattr(vp, "player", None)
        if player is not None:
            if hasattr(player, "mediaStatusChanged"):
                player.mediaStatusChanged.connect(self._on_backend_media_status_changed)
            if hasattr(player, "errorOccurred"):
                player.errorOccurred.connect(self._on_backend_error)

    @property
    def state(self) -> PlaylistState:
        return self._state

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def playlist(self) -> Optional[VirtualPreviewPlaylist]:
        return self._playlist

    @property
    def current_block_index(self) -> int:
        return self._block_index

    @property
    def current_block(self) -> Optional[PreviewBlock]:
        if self._playlist is None:
            return None
        return self._playlist.get_block(self._block_index)

    @property
    def current_preview_ms(self) -> int:
        return self._current_preview_ms

    @property
    def current_source_ms(self) -> int:
        return self._current_source_ms

    def set_stop_at_block_end(self, enabled: bool) -> None:
        """Pause and latch at block end instead of auto-advancing (used by Mode C Mark & Lock)."""
        self._stop_at_block_end = bool(enabled)

    def get_confirmed_source_ms(self) -> Optional[int]:
        """Return confirmed backend source timestamp, or None while SEEKING/ERROR/IDLE (T20)."""
        if self._playlist is None or self._playlist.is_empty:
            return None
        if self._pending_seek or self._state not in (PlaylistState.PAUSED, PlaylistState.PLAYING):
            return None
        return int(self._current_source_ms)

    def play_source_range(self, start_ms: int, end_ms: int) -> bool:
        """Play exact `[start_ms, end_ms)` within a block and auto-pause at `end_ms` (T25)."""
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return False
        s = int(start_ms)
        e = int(end_ms)
        if e <= s:
            return False
        mapped = self._playlist.source_to_preview(s, preferred_block_index=self._block_index, include_end=True)
        if mapped is None:
            return False
        _prev, blk = mapped
        target_end = min(blk.source_end_ms, e)
        if target_end <= s:
            return False
        self._range_stop_end_ms = target_end
        ok = self.seek_to_source(s, auto_play=True, _preserve_range_stop=True)
        if not ok:
            self._range_stop_end_ms = None
        return ok

    def _set_state(self, new_state: PlaylistState) -> None:
        if self._state != new_state:
            self._state = new_state
            self.state_changed.emit(new_state.value)

    def _is_review_active(self) -> bool:
        if self.coordinator is not None:
            if not self.coordinator.is_review_mode():
                return False
            if self._active_mode_epoch >= 0 and self.coordinator.mode_epoch != self._active_mode_epoch:
                return False
            return True
        if self.video_player is not None and hasattr(self.video_player, "get_playback_mode"):
            return self.video_player.get_playback_mode() == "review"
        return True

    def _current_source_id(self) -> str:
        vp = self.video_player
        if vp is None:
            return ""
        orig = str(getattr(vp, "_original_video_path", "") or "")
        if orig:
            return orig
        player = getattr(vp, "player", None)
        if player is not None and hasattr(player, "source"):
            try:
                return player.source().toString()
            except Exception:
                return ""
        return ""

    def load_playlist(
        self,
        playlist: Optional[VirtualPreviewPlaylist],
        *,
        initial_block_index: int = 0,
        initial_source_ms: Optional[int] = None,
        seek_now: bool = False,
    ) -> None:
        """Load a new VirtualPreviewPlaylist in paused state (never auto-plays)."""
        self._range_stop_end_ms = None
        self.cancel(pause=True)
        self._playlist = playlist
        self._source_identity = self._current_source_id()
        if self.coordinator is not None:
            self._active_mode_epoch = self.coordinator.mode_epoch
        if playlist is None or playlist.is_empty:
            self._block_index = 0
            self._current_preview_ms = 0
            self._current_source_ms = 0
            vp = self.video_player
            if vp is not None:
                overlay = getattr(vp, "subtitle_overlay", None)
                if overlay is not None and hasattr(overlay, "clear_subtitle"):
                    try:
                        overlay.clear_subtitle()
                    except Exception:
                        pass
            if self.coordinator is not None and hasattr(self.coordinator, "review_ctx"):
                self.coordinator.review_ctx.position_ms = 0
                self.coordinator.review_ctx.block_index = 0
            self._set_state(PlaylistState.IDLE)
            return

        idx = max(0, min(int(initial_block_index), len(playlist.blocks) - 1))
        blk = playlist.blocks[idx]
        self._block_index = idx
        if initial_source_ms is not None:
            src_ms = max(blk.source_start_ms, min(blk.source_end_ms, int(initial_source_ms)))
            self._current_source_ms = src_ms
            self._current_preview_ms = blk.preview_start_ms + (src_ms - blk.source_start_ms)
        else:
            self._current_preview_ms = blk.preview_start_ms
            self._current_source_ms = blk.source_start_ms
        self._block_completed_latched = False
        if self.coordinator is not None and hasattr(self.coordinator, "review_ctx"):
            self.coordinator.review_ctx.position_ms = self._current_source_ms
            self.coordinator.review_ctx.block_index = idx
            if seek_now or initial_source_ms is not None:
                self.coordinator._review_context_initialized = True
        self._set_state(PlaylistState.PAUSED)
        self.block_entered.emit(idx, blk)
        self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, idx)

        if seek_now and self._is_review_active() and self._source_identity:
            self._issue_seek(self._current_source_ms, block_index=idx, play_intent=False)

    def _issue_seek(self, target_source_ms: int, *, block_index: int, play_intent: bool) -> None:
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        blk = self._playlist.get_block(block_index)
        if blk is None:
            return

        self._generation += 1
        self._block_index = block_index
        self._expected_source_ms = int(target_source_ms)
        self._pending_seek = True
        self._play_intent = bool(play_intent)
        self._block_completed_latched = False
        self._last_playing_source_ms = None
        self._source_identity = self._current_source_id()
        if self.coordinator is not None:
            self._active_mode_epoch = self.coordinator.mode_epoch

        self._set_state(PlaylistState.SEEKING)
        self._seek_timer.start(self._seek_timeout_ms)

        vp = self.video_player
        if vp is not None:
            player = getattr(vp, "player", None)
            # Sample backend position BEFORE issuing setPosition() because Qt6 QMediaPlayer
            # updates player.position() synchronously on setPosition() before async seek settles.
            pre_seek_pos: Optional[int] = None
            if player is not None and hasattr(player, "position"):
                try:
                    pre_seek_pos = int(player.position())
                except Exception:
                    pre_seek_pos = None

            if player is not None:
                try:
                    player.pause()
                except Exception:
                    pass
            if hasattr(vp, "seek_for_review"):
                vp.seek_for_review(self._expected_source_ms)
            elif player is not None:
                player.setPosition(self._expected_source_ms)

            # Only if backend was ALREADY positioned at target BEFORE setPosition() (0-delta seek
            # where Qt6 QMediaPlayer may emit zero positionChanged signals) schedule a guarded check.
            if (
                self._pending_seek
                and bool(self._source_identity)
                and pre_seek_pos is not None
                and abs(pre_seek_pos - self._expected_source_ms) <= 10
            ):
                gen_snapshot = self._generation
                QTimer.singleShot(
                    0,
                    lambda g=gen_snapshot, pos=pre_seek_pos: self._confirm_if_still_matching(g, pos),
                )

    def _confirm_if_still_matching(self, expected_gen: int, pos_ms: int) -> None:
        if expected_gen != self._generation or not self._pending_seek:
            return
        if not self._is_review_active():
            return
        vp = self.video_player
        player = getattr(vp, "player", None) if vp is not None else None
        if player is None:
            return
        actual = int(player.position())
        if abs(actual - self._expected_source_ms) <= self.SEEK_TOLERANCE_MS:
            self._complete_pending_seek(actual)

    def _complete_pending_seek(self, confirmed_source_ms: int) -> None:
        self._pending_seek = False
        self._seek_timer.stop()
        blk = self.current_block
        if blk is None or self._playlist is None:
            self._set_state(PlaylistState.IDLE)
            return

        clamped_src = max(blk.source_start_ms, min(blk.source_end_ms, int(confirmed_source_ms)))
        self._current_source_ms = clamped_src
        self._current_preview_ms = blk.preview_start_ms + (clamped_src - blk.source_start_ms)
        self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, self._block_index)

        if self._play_intent and self._is_review_active():
            self._set_state(PlaylistState.READY)
            self._last_playing_source_ms = clamped_src
            vp = self.video_player
            if vp is not None and hasattr(vp, "play_for_review"):
                vp.play_for_review()
            elif vp is not None and hasattr(vp, "player") and vp.player is not None:
                vp.player.play()
            self._set_state(PlaylistState.PLAYING)
        else:
            self._set_state(PlaylistState.PAUSED)

    def play(self) -> None:
        """Start or resume playlist playback from current position (requires active REVIEW mode)."""
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        if self.coordinator is not None:
            self._active_mode_epoch = self.coordinator.mode_epoch

        # If finished, restart from block 0
        if self._state == PlaylistState.FINISHED:
            blk0 = self._playlist.blocks[0]
            self.block_entered.emit(0, blk0)
            self._issue_seek(blk0.source_start_ms, block_index=0, play_intent=True)
            return

        if self._pending_seek:
            self._play_intent = True
            return

        blk = self.current_block
        if blk is None:
            return

        # If at/past block end, jump to start of current block (or next if available)
        target_src = self._current_source_ms
        if target_src < blk.source_start_ms or target_src >= blk.source_end_ms - self.END_BOUNDARY_EPSILON_MS:
            target_src = blk.source_start_ms
        self._issue_seek(target_src, block_index=self._block_index, play_intent=True)

    def pause(self) -> None:
        """Pause playback and cancel any pending play intent."""
        self._generation += 1
        self._play_intent = False
        self._pending_seek = False
        self._range_stop_end_ms = None
        self._seek_timer.stop()
        self._scrub_timer.stop()
        self._pending_scrub_preview_ms = None
        self._last_playing_source_ms = None
        vp = self.video_player
        if vp is not None and hasattr(vp, "player") and vp.player is not None:
            try:
                vp.player.pause()
            except Exception:
                pass
        if self._playlist is not None and not self._playlist.is_empty:
            self._set_state(PlaylistState.PAUSED)
        else:
            self._set_state(PlaylistState.IDLE)

    def toggle_play_pause(self) -> None:
        if not self._is_review_active():
            return
        if self._state == PlaylistState.PLAYING or (self._state == PlaylistState.SEEKING and self._play_intent):
            self.pause()
        else:
            self.play()

    def seek_preview(self, preview_ms: int, *, debounce: bool = False, resume_if_playing: bool = False) -> None:
        """Seek using Preview Time [0, total_preview_ms]. Debounces slider drags by 50ms."""
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        self._range_stop_end_ms = None
        if debounce and self._scrub_debounce_ms > 0:
            self._pending_scrub_preview_ms = int(preview_ms)
            self._scrub_resume_intent = bool(resume_if_playing)
            self._scrub_timer.start(self._scrub_debounce_ms)
            # Immediate non-playing preview readout update without triggering backend spam
            mapped = self._playlist.preview_to_source(preview_ms)
            if mapped is not None:
                src_ms, blk = mapped
                self._current_preview_ms = max(0, min(int(preview_ms), self._playlist.total_preview_ms))
                self._current_source_ms = src_ms
                self.preview_position_changed.emit(self._current_preview_ms, src_ms, blk.block_index)
            return

        self._scrub_timer.stop()
        self._pending_scrub_preview_ms = None
        mapped = self._playlist.preview_to_source(preview_ms)
        if mapped is None:
            return
        src_ms, blk = mapped
        play_after = bool(resume_if_playing)
        if blk.block_index != self._block_index:
            self.block_entered.emit(blk.block_index, blk)
        self._issue_seek(src_ms, block_index=blk.block_index, play_intent=play_after)

    def _flush_debounced_scrub(self) -> None:
        if self._pending_scrub_preview_ms is None:
            return
        target = self._pending_scrub_preview_ms
        resume = bool(getattr(self, "_scrub_resume_intent", False))
        self._pending_scrub_preview_ms = None
        self.seek_preview(target, debounce=False, resume_if_playing=resume)

    def seek_to_source(
        self,
        source_ms: int,
        *,
        auto_play: bool = False,
        _preserve_range_stop: bool = False,
    ) -> bool:
        """Seek to a Source Time ONLY if it belongs to a block in the current playlist.

        Returns False if source_ms is outside the playlist (never auto-jumps!).
        """
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return False
        if not _preserve_range_stop:
            self._range_stop_end_ms = None
        mapped = self._playlist.source_to_preview(
            source_ms, preferred_block_index=self._block_index, include_end=True
        )
        if mapped is None:
            return False
        _prev_ms, blk = mapped
        if blk.block_index != self._block_index:
            self.block_entered.emit(blk.block_index, blk)
        self._issue_seek(int(source_ms), block_index=blk.block_index, play_intent=auto_play)
        return True

    def replay_current_block(self) -> None:
        """Replay current block from its source_start_ms."""
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        blk = self.current_block
        if blk is None:
            return
        self._issue_seek(blk.source_start_ms, block_index=blk.block_index, play_intent=True)

    def retry_last_seek(self) -> None:
        """Retry after a SEEK_TIMEOUT / ERROR state without skipping the block."""
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        blk = self.current_block
        if blk is None:
            return
        self._issue_seek(self._expected_source_ms, block_index=blk.block_index, play_intent=self._play_intent)

    def cancel(self, *, pause: bool = True) -> None:
        """Invalidate all pending seeks/timers immediately (used on mode switch / teardown)."""
        self._generation += 1
        self._pending_seek = False
        self._play_intent = False
        self._block_completed_latched = False
        self._last_playing_source_ms = None
        self._pending_scrub_preview_ms = None
        self._range_stop_end_ms = None
        self._seek_timer.stop()
        self._scrub_timer.stop()
        if pause and self.video_player is not None and hasattr(self.video_player, "player"):
            try:
                self.video_player.player.pause()
            except Exception:
                pass
        if self._state in (PlaylistState.SEEKING, PlaylistState.PLAYING, PlaylistState.READY):
            self._set_state(PlaylistState.PAUSED if (self._playlist and not self._playlist.is_empty) else PlaylistState.IDLE)

    def _on_seek_timeout(self) -> None:
        if not self._pending_seek:
            return
        self._pending_seek = False
        self._last_playing_source_ms = None
        vp = self.video_player
        if vp is not None and hasattr(vp, "player") and vp.player is not None:
            try:
                vp.player.pause()
            except Exception:
                pass
        # Transition to ERROR and notify UI for retry — NEVER silently skip block!
        self._set_state(PlaylistState.ERROR)
        self.seek_timeout.emit(self._block_index, self._expected_source_ms)

    def _on_backend_error(self, error, _error_str: str = "") -> None:
        if error == QMediaPlayer.NoError or not self._is_review_active():
            return
        self._pending_seek = False
        self._play_intent = False
        self._seek_timer.stop()
        self._set_state(PlaylistState.ERROR)

    def _on_backend_media_status_changed(self, status) -> None:
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        if status == QMediaPlayer.EndOfMedia and self._state == PlaylistState.PLAYING:
            blk = self.current_block
            if blk is not None:
                self._handle_block_end_reached(blk)

    def _on_backend_position_changed(self, raw_pos_ms: int) -> None:
        if not self._is_review_active() or self._playlist is None or self._playlist.is_empty:
            return
        # Guard against source mismatch (stale event after project/video change)
        cur_src_id = self._current_source_id()
        if self._source_identity and cur_src_id and cur_src_id != self._source_identity:
            return

        pos = int(raw_pos_ms)
        blk = self.current_block
        if blk is None:
            return

        # 1. Waiting for async seek confirmation
        if self._pending_seek:
            if abs(pos - self._expected_source_ms) <= self.SEEK_TOLERANCE_MS:
                self._complete_pending_seek(pos)
            # Otherwise ignore stale backend position from before the seek took effect
            return

        # 2. Active playback inside current block
        if self._state != PlaylistState.PLAYING:
            return

        # Reject out-of-block stale spikes before block start
        if pos < blk.source_start_ms - self.SEEK_TOLERANCE_MS:
            return

        # Record contiguous played span (only forward smooth ticks, never jumps)
        if self._last_playing_source_ms is not None:
            delta = pos - self._last_playing_source_ms
            if 0 < delta <= self.MAX_CONTIGUOUS_STEP_MS:
                span_s = max(blk.source_start_ms, self._last_playing_source_ms)
                span_e = min(blk.source_end_ms, pos)
                if span_e > span_s:
                    self.played_span_recorded.emit(span_s, span_e)
        self._last_playing_source_ms = max(blk.source_start_ms, min(blk.source_end_ms, pos))

        # Emit preview time progress
        clamped = max(blk.source_start_ms, min(blk.source_end_ms, pos))
        self._current_source_ms = clamped
        self._current_preview_ms = blk.preview_start_ms + (clamped - blk.source_start_ms)
        self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, self._block_index)

        # 2b. Optional marker/clip preview range auto-stop (T25: never switches gap)
        if self._range_stop_end_ms is not None and pos >= self._range_stop_end_ms - self.END_BOUNDARY_EPSILON_MS:
            stop_ms = max(blk.source_start_ms, min(blk.source_end_ms, int(self._range_stop_end_ms)))
            self._range_stop_end_ms = None
            self._play_intent = False
            self._last_playing_source_ms = None
            vp = self.video_player
            if vp is not None and hasattr(vp, "player") and vp.player is not None:
                try:
                    vp.player.pause()
                except Exception:
                    pass
            self._current_source_ms = stop_ms
            self._current_preview_ms = blk.preview_start_ms + (stop_ms - blk.source_start_ms)
            self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, self._block_index)
            self._set_state(PlaylistState.PAUSED)
            return

        # 3. Block end boundary detection (latched ONCE per block)
        if pos >= blk.source_end_ms - self.END_BOUNDARY_EPSILON_MS:
            self._handle_block_end_reached(blk)

    def _handle_block_end_reached(self, blk: PreviewBlock) -> None:
        if self._block_completed_latched:
            return
        self._block_completed_latched = True
        self._last_playing_source_ms = None
        self._range_stop_end_ms = None

        vp = self.video_player
        if vp is not None and hasattr(vp, "player") and vp.player is not None:
            try:
                vp.player.pause()
            except Exception:
                pass

        self.block_completed.emit(blk.block_index, blk)

        if self._playlist is None:
            self._set_state(PlaylistState.IDLE)
            return

        if self._stop_at_block_end:
            self._play_intent = False
            self._current_source_ms = blk.source_end_ms
            self._current_preview_ms = blk.preview_end_ms
            self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, blk.block_index)
            self._set_state(PlaylistState.PAUSED)
            self.block_end_latched.emit(blk.block_index, blk.source_end_ms)
            return

        next_idx = blk.block_index + 1
        if next_idx >= len(self._playlist.blocks):
            self._play_intent = False
            self._current_source_ms = blk.source_end_ms
            self._current_preview_ms = blk.preview_end_ms
            self.preview_position_changed.emit(self._current_preview_ms, self._current_source_ms, blk.block_index)
            self._set_state(PlaylistState.FINISHED)
            self.playlist_finished.emit()
            return

        next_blk = self._playlist.blocks[next_idx]
        self.block_entered.emit(next_idx, next_blk)
        # Transition to next block: pause -> seek -> await confirmation -> resume ONLY if intent still valid
        self._issue_seek(next_blk.source_start_ms, block_index=next_idx, play_intent=True)
