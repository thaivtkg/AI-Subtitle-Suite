from PySide6.QtCore import QEvent, QMetaMethod, QObject, Qt, Signal

from core.timeline.timeline_commands import (
    DeleteSegmentCommand,
    MergeSegmentsCommand,
    MoveSegmentCommand,
    ResizeEndCommand,
    ResizeStartCommand,
    SplitSegmentCommand,
)
from core.timeline.timeline_state import TimelineState, TimelineStateManager
from core.timeline.timeline_undo_manager import UndoRedoManager
from core.subtitle.timeline_adapter import TimelineCommandAdapter
from core.subtitle.selection_controller import SelectionSource
from ui.player.subtitle_track import EditMode
from ui.toast import Toast


class TimelineController(QObject):
    """Điều phối Tương tác UI -> Cập nhật State Machine -> Đẩy lệnh vào Artifact Store"""

    delete_selected_requested = Signal(set)

    def __init__(self, project_service, ui_widget, data_provider, undo_manager=None, selection_controller=None):
        super().__init__()
        self.project = project_service
        self.ui = ui_widget
        self.data_provider = data_provider 
        self.state_manager = TimelineStateManager()
        self.undo_manager = undo_manager or UndoRedoManager()
        self.selection_controller = selection_controller
        self._range_drag_start_ms = None

        self.ui.setFocusPolicy(Qt.StrongFocus)
        if hasattr(self.ui.container, 'waveform'):
            self.ui.container.waveform.setFocusPolicy(Qt.StrongFocus)
        if hasattr(self.ui.container, 'ruler'):
            self.ui.container.ruler.setFocusPolicy(Qt.StrongFocus)
            
        self.ui.container.track.edit_committed.connect(self.handle_edit_commit)
        self.ui.container.track.segment_clicked.connect(self._on_track_selection_changed)
        self.ui.container.track.selection_cleared.connect(self._clear_selection)
        if hasattr(self.ui.container.track, "action_delete_requested"):
            self.ui.container.track.action_delete_requested.connect(self._on_track_action_delete_requested)
        if hasattr(self.ui, "snap_overlap_requested"):
            self.ui.snap_overlap_requested.connect(self.snap_overlap)
        if hasattr(self.ui, "snap_edge_to_playhead_requested"):
            self.ui.snap_edge_to_playhead_requested.connect(self.snap_edge_to_playhead)
        self.ui.generation_range_selected.connect(self._clear_selection)
        if hasattr(self.ui, "gap_selected"):
            self.ui.gap_selected.connect(self._on_gap_selected)
        
        self.ui.installEventFilter(self)
        if hasattr(self.ui.container, 'ruler'):
            self.ui.container.ruler.installEventFilter(self)
        if hasattr(self.ui.container, 'waveform'):
            self.ui.container.waveform.installEventFilter(self)
        self.ui.container.track.installEventFilter(self)

        if self.selection_controller:
            self.selection_controller.selection_changed.connect(self.sync_selection)
            if hasattr(self.selection_controller, "multi_selection_changed"):
                self.selection_controller.multi_selection_changed.connect(self.sync_multi_selection)
            activation_signal = getattr(
                self.selection_controller, "editor_activation_requested", None
            )
            if activation_signal is not None:
                activation_signal.connect(self.sync_editor_activation)

    def sync_from_editor_segments(self, editor_segments):
        """Refresh timeline wrappers when editor data arrives after timeline setup."""
        duration_ms = max(
            0,
            int(
                getattr(self.ui, "duration_ms", 0)
                or self.data_provider.get_duration_ms()
            ),
        )
        if duration_ms <= 0:
            return

        waveform_data = self.ui.container.waveform.waveform_data
        self.data_provider.load_runtime_data(editor_segments or [], duration_ms)
        self.ui.load_project_data(
            duration_ms,
            self.data_provider.get_all_segments(),
            waveform_data,
        )

        if getattr(self, "selection_controller", None):
            self.sync_selection(
                self.selection_controller.selected_index,
                self.selection_controller.selected_segment_id,
                SelectionSource.PROGRAMMATIC,
            )

    def sync_editor_activation(self, index, segment_id):
        track = self.ui.container.track
        segment = None
        if segment_id:
            segment = next(
                (candidate for candidate in track.segments if candidate.segment_id == segment_id),
                None,
            )
        if segment is None and 0 <= index < len(track.segments):
            segment = track.segments[index]
        if segment is None:
            return

        track.set_selection({segment.segment_id})
        self.ui.container.waveform.set_selected_range(segment.start_ms, segment.end_ms)
        if hasattr(self.ui, "center_on_time"):
            self.ui.center_on_time((segment.start_ms + segment.end_ms) // 2)

    def sync_multi_selection(self, indices, segment_ids, source=None):
        if getattr(self, "_syncing_track_selection", False):
            return
        if source == SelectionSource.TIMELINE:
            return
        if not segment_ids or len(segment_ids) <= 1:
            return
        if hasattr(self.ui, "clear_gap_selection"):
            self.ui.clear_gap_selection()

        track = self.ui.container.track
        track.set_selection(set(segment_ids))
        track.update()
        if hasattr(self.ui, "refresh_segment_focus"):
            self.ui.refresh_segment_focus()

    def sync_selection(self, index, segment_id, source=None):
        if getattr(self, "_syncing_track_selection", False):
            return
        if hasattr(self.ui, "clear_gap_selection"):
            self.ui.clear_gap_selection()
        track = self.ui.container.track
        segment = None
        if segment_id:
            segment = next(
                (candidate for candidate in track.segments if candidate.segment_id == segment_id),
                None,
            )
        if (
            segment is None
            and (source in (SelectionSource.EDITOR, SelectionSource.PLAYBACK, SelectionSource.PROGRAMMATIC) or not segment_id)
            and 0 <= index < len(track.segments)
        ):
            segment = track.segments[index]

        if segment is None:
            track.set_selection(set())
            self.ui.container.waveform.clear_selected_range()
            return

        track.set_selection({segment.segment_id})
        self.ui.container.waveform.set_selected_range(segment.start_ms, segment.end_ms)
        if hasattr(self.ui, "refresh_segment_focus"):
            self.ui.refresh_segment_focus()

        if source == SelectionSource.EDITOR and hasattr(self.ui, "center_on_time"):
            midpoint_ms = (segment.start_ms + segment.end_ms) // 2
            self.ui.center_on_time(midpoint_ms)

    def _on_gap_selected(self, gap):
        self._clear_selection()

    def _clear_selection(self):
        if self.selection_controller:
            self.selection_controller.clear_selection(SelectionSource.TIMELINE)

    def _on_track_selection_changed(self, *_):
        track = self.ui.container.track
        selected_ids = set(track.selected_ids)
        same_selection = (
            self.selection_controller
            and len(selected_ids) == 1
            and self.selection_controller.selected_segment_id in selected_ids
            and self.ui.generation_range is None
        )
        if not same_selection:
            self.ui.clear_gap_selection()
        if self.selection_controller:
            if len(selected_ids) == 1:
                segment_id = next(iter(selected_ids))
                index = next((i for i, s in enumerate(track.segments) if s.segment_id == segment_id), -1)
                self._syncing_track_selection = True
                try:
                    self.selection_controller.select(index, segment_id, SelectionSource.TIMELINE)
                finally:
                    self._syncing_track_selection = False
            elif len(selected_ids) > 1:
                indices = [i for i, s in enumerate(track.segments) if s.segment_id in selected_ids]
                self._syncing_track_selection = True
                try:
                    if hasattr(self.selection_controller, "select_multiple"):
                        self.selection_controller.select_multiple(indices, selected_ids, SelectionSource.TIMELINE)
                    else:
                        self.selection_controller.clear_selection(SelectionSource.TIMELINE)
                finally:
                    self._syncing_track_selection = False
            else:
                self._syncing_track_selection = True
                try:
                    self.selection_controller.clear_selection(SelectionSource.TIMELINE)
                finally:
                    self._syncing_track_selection = False
        track.set_selection(selected_ids)
        self.ui.refresh_segment_focus()

    # --- TÍNH NĂNG MỚI: ĐỒNG BỘ TỪ BẢNG CHỮ LÊN TIMELINE ---
    def sync_from_editor(self, ms: int):
        """Đồng bộ từ Bảng chữ lên Timeline: Bôi đen khối phụ đề và tự động cuộn Timeline tới đó"""
        track = self.ui.container.track
        found_id = None
        for seg in track.segments:
            if seg.start_ms - 50 <= ms <= seg.end_ms + 50:
                found_id = seg.segment_id
                break
        
        if found_id:
            track.selected_ids = {found_id}
        else:
            track.selected_ids.clear()
            
        track.update()
        self._on_track_selection_changed()

        # Tự động cuộn thanh Scroll của Timeline
        from PySide6.QtWidgets import QScrollArea
        scroll_area = self.ui if isinstance(self.ui, QScrollArea) else self.ui.findChild(QScrollArea)
        if scroll_area:
            x = track._ms_to_x(ms)
            scrollbar = scroll_area.horizontalScrollBar()
            viewport_width = scroll_area.viewport().width()
            target_scroll = x - (viewport_width // 2) # Tính toán đưa khối ra giữa màn hình
            target_scroll = max(0, min(target_scroll, scrollbar.maximum()))
            scrollbar.setValue(target_scroll)
    # -------------------------------------------------------

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress:
            if event.button() == Qt.LeftButton:
                obj.setFocus() 
                if obj is self.ui.container.track:
                    segment, mode = obj.get_hit_target(event.position().x())
                    if segment and mode != EditMode.NONE:
                        self.ui.timing_edit_started.emit()
                if obj in (self.ui.container.ruler, self.ui.container.waveform):
                    self.ui.setFocus()
                    self.ui.auto_scroll_enabled = False
                    if (
                        obj is self.ui.container.waveform
                        and event.modifiers() & Qt.ShiftModifier
                    ):
                        self.ui.clear_gap_selection()
                        self._range_drag_start_ms = self._x_to_ms(event.pos().x())
                        self._update_visual_range(event.pos().x())
                        return True
                    if event.modifiers() & Qt.AltModifier:
                        target_ms = self._x_to_ms(event.pos().x())
                        if hasattr(self.ui, "jog_engine") and self.ui.jog_engine:
                            import time
                            self._last_jog_play_time = time.monotonic()
                            self.ui.jog_engine.play_slice(target_ms, 60)
                    self._do_seek(event.pos().x(), event.modifiers())
                    return True 
        elif event.type() == QEvent.MouseMove and (event.buttons() & Qt.LeftButton):
            if obj in (self.ui.container.ruler, self.ui.container.waveform):
                if obj is self.ui.container.waveform and self._range_drag_start_ms is not None:
                    self._update_visual_range(event.pos().x())
                    return True
                if event.modifiers() & Qt.AltModifier:
                    target_ms = self._x_to_ms(event.pos().x())
                    if hasattr(self.ui, "jog_engine") and self.ui.jog_engine:
                        import time
                        now_mono = time.monotonic()
                        if now_mono - getattr(self, "_last_jog_play_time", 0.0) >= 0.04:
                            self._last_jog_play_time = now_mono
                            self.ui.jog_engine.play_slice(target_ms, 60)
                import time
                now = time.time()
                if hasattr(self, "_last_scrub_seek_time") and (now - self._last_scrub_seek_time) < 0.05:
                    pixels_per_sec = self.ui.container.track.pixels_per_second
                    target_ms = max(0, int((event.pos().x() / pixels_per_sec) * 1000.0))
                    if hasattr(self.ui, 'update_playhead'):
                        self.ui.update_playhead(target_ms)
                    return True
                self._last_scrub_seek_time = now
                self._do_seek(event.pos().x(), event.modifiers())
                return True
        elif event.type() == QEvent.MouseButtonRelease:
            if hasattr(self.ui, "jog_engine") and self.ui.jog_engine:
                self.ui.jog_engine.stop()
            if obj is self.ui.container.waveform and self._range_drag_start_ms is not None:
                self._update_visual_range(event.pos().x())
                self._range_drag_start_ms = None
                return True
            if obj in (self.ui.container.ruler, self.ui.container.waveform):
                self._do_seek(event.pos().x(), event.modifiers())
                return True
        elif event.type() == QEvent.KeyRelease:
            if event.key() == Qt.Key_Alt:
                if hasattr(self.ui, "jog_engine") and self.ui.jog_engine:
                    self.ui.jog_engine.stop()
        elif event.type() == QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if key in (Qt.Key_T, Qt.Key_X) or (modifiers == Qt.ControlModifier and key == Qt.Key_K):
                self._trigger_split()
                return True
            elif key == Qt.Key_M:
                self._trigger_merge()
                return True
            elif key == Qt.Key_Delete:
                self._trigger_delete()
                return True
            elif key == Qt.Key_R and modifiers == Qt.NoModifier:
                if hasattr(self.ui, "play_segment_requested"):
                    self.ui.play_segment_requested.emit()
                return True
        return super().eventFilter(obj, event)

    def _x_to_ms(self, x):
        scale = self.ui.container.waveform.pixels_per_second
        return max(0, min(self.ui.duration_ms, int(x * 1000.0 / scale)))

    def _update_visual_range(self, x):
        end_ms = self._x_to_ms(x)
        start_ms = min(self._range_drag_start_ms, end_ms)
        end_ms = max(self._range_drag_start_ms, end_ms)
        if end_ms > start_ms:
            self.ui.set_generation_range(start_ms, end_ms)

    def _do_seek(self, x, modifiers=Qt.NoModifier):
        pixels_per_sec = self.ui.container.track.pixels_per_second
        target_ms = int((x / pixels_per_sec) * 1000.0)
        target_ms = max(0, target_ms) 
        
        if hasattr(self.ui, 'seek_requested'):
            self.ui.seek_requested.emit(target_ms)
        if hasattr(self.ui, 'update_playhead'):
            self.ui.update_playhead(target_ms)

        if modifiers != Qt.ControlModifier:
            track = self.ui.container.track
            found_seg = None
            for seg in track.segments:
                if seg.start_ms <= target_ms <= seg.end_ms:
                    found_seg = seg
                    break
            
            if found_seg:
                track.selected_ids = {found_seg.segment_id}
            else:
                track.selected_ids.clear()
            track.update()
            self._on_track_selection_changed()

    def _trigger_split(self):
        track = self.ui.container.track
        target_id = track.hovered_id if track.hovered_id != "" else next(iter(track.selected_ids), "")
        playhead = track.playhead_ms
        
        if not target_id:
            for seg in track.segments:
                if getattr(seg, 'start_ms', 0) <= playhead <= getattr(seg, 'end_ms', 0):
                    target_id = seg.segment_id
                    break
                    
        if target_id: 
            cmd = SplitSegmentCommand(self.project, self.data_provider, target_id, playhead)
            if cmd.can_execute(None):
                self._execute_safe(cmd)
            else:
                Toast.show_info(self.ui.window(), "Không thể cắt quá sát 2 mép của khối phụ đề (Cần cách lề 50ms)!")
        else:
            Toast.show_info(self.ui.window(), "Chưa chọn khối phụ đề hoặc kim không nằm trên phụ đề nào để cắt.")

    def _trigger_merge(self):
        track = self.ui.container.track
        if len(track.selected_ids) >= 2: 
            cmd = MergeSegmentsCommand(self.project, self.data_provider, track.selected_ids)
            if cmd.can_execute(None):
                self._execute_safe(cmd)
                if hasattr(cmd, 'target_segment') and cmd.target_segment:
                    self.ui.container.track.selected_ids = {cmd.target_segment.segment_id}
                    self._on_track_selection_changed()
            else:
                Toast.show_info(self.ui.window(), "Chỉ có thể gộp các khối phụ đề đứng cạnh nhau!")
        else:
            Toast.show_info(self.ui.window(), "Hãy giữ Ctrl và Click chuột chọn ít nhất 2 khối để gộp.")

    def _on_track_action_delete_requested(self, segment_ids=None):
        self._trigger_delete(explicit_ids=segment_ids)

    def _trigger_delete(self, explicit_ids=None):
        track = self.ui.container.track
        target_ids = (
            set(explicit_ids)
            if explicit_ids
            else set(getattr(track, "selected_ids", set()) or set())
        )
        if not target_ids:
            Toast.show_info(self.ui.window(), "Chưa chọn khối phụ đề nào để xóa.")
            return
        if self.isSignalConnected(QMetaMethod.fromSignal(self.delete_selected_requested)):
            self.delete_selected_requested.emit(target_ids)
            return
        cmd = DeleteSegmentCommand(self.project, self.data_provider, target_ids)
        if cmd.can_execute(None):
            self._execute_safe(cmd)
            self.ui.container.track.selected_ids.clear()
            self._clear_selection()

    def handle_edit_commit(self, segment_id: str, mode: EditMode, delta_ms: int):
        self.ui.timing_edit_started.emit()
        if not self.state_manager.can_transition(TimelineState.COMMITTING):
            self.ui.container.track.update()
            return
        self.state_manager.transition_to(TimelineState.COMMITTING)
        try:
            command = None
            if mode == EditMode.MOVE: command = MoveSegmentCommand(self.project, self.data_provider, segment_id, delta_ms)
            elif mode == EditMode.RESIZE_LEFT: command = ResizeStartCommand(self.project, self.data_provider, segment_id, delta_ms)
            elif mode == EditMode.RESIZE_RIGHT: command = ResizeEndCommand(self.project, self.data_provider, segment_id, delta_ms)

            if command and command.can_execute(None):
                if self._push_command(command):
                    self._refresh_ui()
                else:
                    self.ui.container.track.update()
            else:
                self.ui.container.track.update()
        finally:
            self.state_manager.transition_to(TimelineState.IDLE)

    def snap_overlap(self, segment_id: str = None) -> bool:
        """FR-02: Co end_ms của segment trước lại cách segment sau 20ms qua ResizeEndCommand (hỗ trợ Undo)."""
        segs = self.data_provider.get_all_segments()
        if not segs:
            return False

        target_idx = -1
        if segment_id:
            target_idx = next((i for i, s in enumerate(segs) if s.segment_id == segment_id), -1)
            if target_idx < len(segs) - 1 and segs[target_idx].end_ms > segs[target_idx + 1].start_ms:
                pass
            elif target_idx > 0 and segs[target_idx - 1].end_ms > segs[target_idx].start_ms:
                target_idx = target_idx - 1
            else:
                target_idx = -1

        if target_idx == -1 and self.selection_controller:
            sel_id = getattr(self.selection_controller, "selected_segment_id", None)
            if sel_id:
                s_idx = next((i for i, s in enumerate(segs) if s.segment_id == sel_id), -1)
                if s_idx < len(segs) - 1 and segs[s_idx].end_ms > segs[s_idx + 1].start_ms:
                    target_idx = s_idx
                elif s_idx > 0 and segs[s_idx - 1].end_ms > segs[s_idx].start_ms:
                    target_idx = s_idx - 1

        if target_idx == -1:
            for i in range(len(segs) - 1):
                if segs[i].end_ms > segs[i + 1].start_ms:
                    target_idx = i
                    break

        if target_idx == -1:
            return False

        seg = segs[target_idx]
        next_seg = segs[target_idx + 1]
        target_end_ms = max(seg.start_ms + 100, next_seg.start_ms - 20)
        delta_ms = target_end_ms - seg.end_ms
        if delta_ms == 0:
            return False

        self.ui.timing_edit_started.emit()
        if not self.state_manager.can_transition(TimelineState.COMMITTING):
            return False
        self.state_manager.transition_to(TimelineState.COMMITTING)
        try:
            command = ResizeEndCommand(self.project, self.data_provider, seg.segment_id, delta_ms)
            if command.can_execute(None):
                if self._push_command(command):
                    self._refresh_ui()
                    return True
            return False
        finally:
            self.state_manager.transition_to(TimelineState.IDLE)

    def snap_edge_to_playhead(self, segment_id: str, edge: str, playhead_ms: int) -> bool:
        """Kéo mép trái (start) hoặc mép phải (end) của câu đang chọn tới đúng mốc playhead_ms (hỗ trợ Undo/Redo)."""
        seg = self.data_provider.get_segment(segment_id)
        if seg is None:
            return False
        target_ms = max(0, int(playhead_ms))
        if edge == "start":
            delta_ms = target_ms - int(seg.start_ms)
            mode = EditMode.RESIZE_LEFT
        elif edge == "end":
            delta_ms = target_ms - int(seg.end_ms)
            mode = EditMode.RESIZE_RIGHT
        else:
            return False
        if delta_ms == 0:
            return False
        self.handle_edit_commit(segment_id, mode, delta_ms)
        if hasattr(self.ui, "refresh_segment_focus"):
            self.ui.refresh_segment_focus()
        return True

    def handle_undo(self):
        if not self.state_manager.can_transition(TimelineState.COMMITTING):
            return
            
        self.state_manager.transition_to(TimelineState.COMMITTING)
        try:
            if self.undo_manager.undo():
                self._refresh_ui()
        except Exception as e:
            import traceback
            print(f"[TIMELINE-UNDO-ERROR] Lỗi khi thực hiện Undo: {e}")
            traceback.print_exc()
            Toast.show_error(self.ui.window(), f"Lỗi Undo: {str(e)}")
        finally:
            self.state_manager.transition_to(TimelineState.IDLE)

    def handle_redo(self):
        if not self.state_manager.can_transition(TimelineState.COMMITTING):
            return
            
        self.state_manager.transition_to(TimelineState.COMMITTING)
        try:
            if self.undo_manager.redo():
                self._refresh_ui()
        except Exception as e:
            import traceback
            print(f"[TIMELINE-REDO-ERROR] Lỗi khi thực hiện Redo: {e}")
            traceback.print_exc()
            Toast.show_error(self.ui.window(), f"Lỗi Redo: {str(e)}")
        finally:
            self.state_manager.transition_to(TimelineState.IDLE)

    def _execute_safe(self, command):
        if not self.state_manager.can_transition(TimelineState.COMMITTING): return
        self.state_manager.transition_to(TimelineState.COMMITTING)
        try:
            if self._push_command(command):
                self._refresh_ui()
        finally:
            self.state_manager.transition_to(TimelineState.IDLE)

    def _push_command(self, command):
        if not command.can_execute(None):
            return False
        if hasattr(self.undo_manager, "push"):
            self.undo_manager.push(
                TimelineCommandAdapter(command, after_mutate=self.data_provider.sync_back_to_editor)
            )
            return True
        return self.undo_manager.execute_command(command, self.state_manager)

    def _refresh_ui(self):
        # 1. ĐỒNG BỘ DATA & SẮP XẾP TRƯỚC
        self.data_provider.sync_back_to_editor()
        prev_track_ids = set(getattr(self.ui.container.track, "selected_ids", set()) or set())

        # 2. ĐẨY LÊN TIMELINE VIEW SAU (Lúc này danh sách đã được sắp xếp chuẩn 100%)
        self.ui.load_project_data(self.data_provider.get_duration_ms(), self.data_provider.get_all_segments())
        if self.selection_controller:
            segment_id = self.selection_controller.selected_segment_id
            if segment_id and self.data_provider.get_segment(segment_id) is None:
                self.selection_controller.clear_selection()
            else:
                self.sync_selection(self.selection_controller.selected_index, segment_id)
        elif prev_track_ids:
            surviving = {sid for sid in prev_track_ids if self.data_provider.get_segment(sid) is not None}
            if surviving:
                self.ui.container.track.set_selection(surviving)
                if hasattr(self.ui, "refresh_segment_focus"):
                    self.ui.refresh_segment_focus()
        
        # 3. VẼ LẠI TABLE BÊN DƯỚI
        main_window = self.ui.window()
        if hasattr(main_window, 'sub_editor'):
            main_window.sub_editor.render_page()
