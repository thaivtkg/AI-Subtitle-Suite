"""Unit & integration tests cho cơ chế Gộp thông minh (Smart Merge) khi nạp file .srt.

Kiểm thử 4 kịch bản trọng yếu sau khi patch `Gui.py` và `ui/dialogs/timing_sync_dialog.py`:
1. Cắt gọn Start > 500 ms (1,0–1,5 s) vẫn khớp mốc qua Pass 1A theo chồng phủ (IoU / overlap).
2. Dời câu sang vị trí khác (#623 từ 00:58:46 về 00:58:37) báo rõ 1 lệch/mới, liệt kê
   `#623 (00:58:46)` trong mục xóa thừa; áp dụng sẽ xóa câu cũ và tạo câu mới đúng vị trí.
3. Chèn nhiều câu mới giữa đợt khi đã có đợt sau: không bị Pass 2 ghi đè hay kéo đợt sau
   vào danh sách xóa thừa (kể cả khi tên file mở rộng STT như `602-607.srt`).
4. Hoàn tác bằng Ctrl+Z (`undo_manager.undo()`): khôi phục nguyên trạng danh sách `all_segments`,
   bảng Editor (`render_page`) và Timeline (`timeline_controller.sync_from_editor_segments`).

Cách chạy:
    pytest test_srt_smart_merge.py -v
"""

from __future__ import annotations

import copy
import os
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

import Gui
from Gui import MainWindow
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.dialogs.timing_sync_dialog import SrtDropModeDialog


# ---------------------------------------------------------------------------
# Helpers & Test Harness
# ---------------------------------------------------------------------------

def _ms_to_srt(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h = ms // 3_600_000
    ms %= 3_600_000
    m = ms // 60_000
    ms %= 60_000
    s = ms // 1_000
    rem = ms % 1_000
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


def _srt_to_ms(ts: str) -> int:
    h, m, s, ms = map(int, re.split(r"[:,.]", str(ts).strip()))
    return ((h * 3600 + m * 60 + s) * 1000) + ms


def _make_seg(stt: int, start: str, end: str, text: str, *, original_text: str = "") -> dict:
    s_ms = _srt_to_ms(start)
    e_ms = _srt_to_ms(end)
    return {
        "id": f"seg-{stt}",
        "stt": str(stt),
        "start": start,
        "end": end,
        "start_ms": s_ms,
        "end_ms": e_ms,
        "text": text,
        "original_text": original_text,
        "status": "draft",
        "metadata": {"type": "normal"},
    }


def _write_srt(path, cues: list[tuple[int, str, str, str]]) -> str:
    blocks = [f"{idx}\n{start} --> {end}\n{text}\n" for idx, start, end, text in cues]
    path.write_text("\n".join(blocks), encoding="utf-8")
    return str(path)


class _DummySignal:
    def __init__(self):
        self._callbacks = []

    def connect(self, fn):
        self._callbacks.append(fn)

    def emit(self, *args, **kwargs):
        for fn in list(self._callbacks):
            fn(*args, **kwargs)


class _DummyCheckBox:
    def __init__(self, checked: bool = True):
        self._checked = bool(checked)
        self._blocked = False

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool) -> None:
        self._checked = bool(val)

    def blockSignals(self, flag: bool) -> bool:
        prev = self._blocked
        self._blocked = bool(flag)
        return prev


class _FakeSubEditor:
    def __init__(self, initial_segments: list[dict]):
        self.all_segments = copy.deepcopy(initial_segments)
        self.current_index = 0 if self.all_segments else -1
        self.live_edit_applied = _DummySignal()
        self.rendered_snapshots: list[list[tuple[str, str, str, str]]] = []
        self.draft_progress_updates = 0

    @staticmethod
    def time_str_to_ms(ts) -> int:
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            return int(ts)
        return _srt_to_ms(str(ts))

    def render_page(self) -> None:
        self.rendered_snapshots.append(
            [(str(s.get("stt")), s["start"], s["end"], s["text"]) for s in self.all_segments]
        )

    def update_draft_progress(self) -> None:
        self.draft_progress_updates += 1

    def _load_current_editor(self) -> None:
        pass

    def update_empty_state(self) -> None:
        pass


class _FakeTimelineController:
    def __init__(self):
        self.synced_segments: list[dict] = []
        self.sync_calls = 0

    def sync_from_editor_segments(self, segments: list[dict]) -> None:
        self.sync_calls += 1
        self.synced_segments = copy.deepcopy(segments)


class _FakeMainWindowHost:
    """Harness nhẹ mô phỏng MainWindow để chạy thẳng logic thật trong Gui.py."""

    def __init__(self, initial_segments: list[dict], *, apply_timing: bool = True):
        self.sub_editor = _FakeSubEditor(initial_segments)
        self.timeline_controller = _FakeTimelineController()
        self.undo_manager = GlobalUndoManager()
        self.project_service = SimpleNamespace(
            current_project=SimpleNamespace(state=SimpleNamespace(dirty=False)),
            mark_dirty=MagicMock(),
        )
        self.queue_mgr = SimpleNamespace(active_vid="dummy.mp4")
        self.page_export = SimpleNamespace(
            chk_batch_import_apply_timing=_DummyCheckBox(apply_timing),
            spin_batch_start=SimpleNamespace(value=lambda: 1),
        )
        self.video_player = SimpleNamespace(
            sub_controller=SimpleNamespace(update_live_data=MagicMock()),
            refresh_current_subtitle=MagicMock(),
        )
        self.selection_controller = None
        self.quality_inspector_panel = None
        self._last_generated_segment_ids: list[str] = []
        self.dialog_calls: list[dict] = []
        self._next_dialog_choice = ("merge", 0, True, apply_timing)
        self.batch_ui_calls: list[int | None] = []

        # Nối signal y như MainWindow.__init__
        self.sub_editor.live_edit_applied.connect(
            lambda segs: self.timeline_controller.sync_from_editor_segments(segs)
        )
        self.undo_manager.state_changed.connect(self.sub_editor.render_page)
        self.undo_manager.state_changed.connect(self.sub_editor.update_draft_progress)
        self.undo_manager.state_changed.connect(self._sync_live_subtitle_on_undo_redo)

        # Đồng bộ trạng thái ban đầu cho Editor & Timeline
        self.sub_editor.render_page()
        self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)

    def _choose_srt_drop_mode(self, **kwargs):
        self.dialog_calls.append(kwargs)
        return self._next_dialog_choice

    def _sync_translation_batch_ui(self, suggested_start=None):
        self.batch_ui_calls.append(suggested_start)

    def _update_timeline_batch_scan_button(self):
        pass

    def _resolve_post_import_batch_start(self, *args, **kwargs):
        return MainWindow._resolve_post_import_batch_start(self, *args, **kwargs)

    def _sync_live_subtitle_on_undo_redo(self):
        return MainWindow._sync_live_subtitle_on_undo_redo(self)

    def import_srt(self, file_paths: list[str], **kwargs) -> int:
        return MainWindow._import_batch_translation_from_paths(self, file_paths, **kwargs)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(autouse=True)
def silence_toast(monkeypatch):
    captured = {"success": [], "warning": [], "error": []}
    monkeypatch.setattr(Gui.Toast, "show_success", lambda _p, msg: captured["success"].append(msg))
    monkeypatch.setattr(Gui.Toast, "show_warning", lambda _p, msg: captured["warning"].append(msg))
    monkeypatch.setattr(Gui.Toast, "show_error", lambda _p, msg: captured["error"].append(msg))
    return captured


# ---------------------------------------------------------------------------
# Case 1: Test cắt Start > 500 ms (1,0–1,5 s) → Khớp mốc qua Pass 1A chồng phủ
# ---------------------------------------------------------------------------

def test_1_trim_start_over_500ms_matches_via_overlap_pass1a(tmp_path):
    """Kéo .srt có câu bị cắt gọn Start vào 1,2 s -> khớp mốc qua Pass 1A, không đếm lệch/mới."""
    initial = [
        _make_seg(598, "00:56:53,463", "00:56:56,333", "大きくなってきたでしょ"),  # dài 2.87 s
        _make_seg(599, "00:57:00,000", "00:57:03,000", "いやー…"),                   # dài 3.00 s
    ]
    host = _FakeMainWindowHost(initial, apply_timing=True)

    # Cắt Start câu 1 vào +1200 ms (00:56:54,663) và câu 2 vào +1500 ms (00:57:01,500)
    srt_path = _write_srt(
        tmp_path / "trim_start.srt",
        [
            (1, "00:56:54,663", "00:56:56,333", "Bắt đầu to lên rồi nhỉ?"),
            (2, "00:57:01,500", "00:57:03,000", "Không…"),
        ],
    )

    applied = host.import_srt([srt_path], create_missing_timings=True)

    assert applied == 2
    # Cả 2 câu đều khớp Pass 1A nên unmatched_count = 0 và missing_count = 0 -> không bật dialog báo lệch
    assert host.dialog_calls == []
    assert len(host.sub_editor.all_segments) == 2

    seg0, seg1 = host.sub_editor.all_segments
    assert seg0["start"] == "00:56:54,663"
    assert seg0["end"] == "00:56:56,333"
    assert seg0["text"] == "Bắt đầu to lên rồi nhỉ?"
    assert seg0["original_text"] == "大きくなってきたでしょ"

    assert seg1["start"] == "00:57:01,500"
    assert seg1["end"] == "00:57:03,000"
    assert seg1["text"] == "Không…"


def test_1b_trim_start_counted_as_matched_when_dialog_opens(tmp_path):
    """Khi hộp thoại mở ra do có thêm 1 câu mới, câu cắt Start +1,2 s vẫn được đếm vào matched_count."""
    initial = [
        _make_seg(598, "00:56:53,463", "00:56:56,333", "大きくなってきたでしょ"),
    ]
    host = _FakeMainWindowHost(initial, apply_timing=True)
    host._next_dialog_choice = ("merge", 0, False, True)

    srt_path = _write_srt(
        tmp_path / "trim_plus_new.srt",
        [
            (1, "00:56:54,663", "00:56:56,333", "Bắt đầu to lên rồi nhỉ?"),  # cắt Start +1200ms
            (2, "00:57:00,333", "00:57:01,833", "Không…"),                   # câu mới hoàn toàn
        ],
    )

    host.import_srt([srt_path], create_missing_timings=True)

    assert len(host.dialog_calls) == 1
    dlg_info = host.dialog_calls[0]
    assert dlg_info["total_cues"] == 2
    assert dlg_info["matched_count"] == 1
    assert dlg_info["unmatched_count"] == 1
    assert dlg_info["missing_in_range_count"] == 0


# ---------------------------------------------------------------------------
# Case 2: Test dời câu #623 từ 00:58:46 về 00:58:37
# ---------------------------------------------------------------------------

def test_2_move_segment_623_from_58_46_to_58_37_prunes_old_and_inserts_new(tmp_path):
    """Dời #623 từ 58:46 về 58:37 -> báo 1 lệch/mới, liệt kê `#623 (00:58:46)` xóa thừa, áp dụng chuẩn."""
    initial = [
        _make_seg(622, "00:58:33,673", "00:58:34,592", "Đẹp quá…"),
        _make_seg(623, "00:58:46,941", "00:58:48,441", "Em lớn thế này rồi cơ à"),
        _make_seg(624, "00:58:49,941", "00:58:51,591", "Đừng mà! Không!"),
        _make_seg(625, "00:58:54,663", "00:58:55,563", "Đẹp lắm đấy"),
        _make_seg(626, "00:59:04,037", "00:59:05,337", "Đẹp thật đấy…"),
    ]
    host = _FakeMainWindowHost(initial, apply_timing=True)
    host._next_dialog_choice = ("merge", 0, True, True)

    srt_path = _write_srt(
        tmp_path / "fix_622-626.srt",
        [
            (622, "00:58:33,673", "00:58:34,592", "Đẹp quá…"),
            (623, "00:58:37,592", "00:58:39,342", "Em đã lớn thế này rồi cơ à"),
            (624, "00:58:49,941", "00:58:51,591", "Đừng mà! Không!"),
            (625, "00:58:54,663", "00:58:55,563", "Đẹp lắm đấy"),
            (626, "00:59:04,037", "00:59:05,337", "Đẹp thật đấy…"),
        ],
    )

    host.import_srt([srt_path], create_missing_timings=True)

    assert len(host.dialog_calls) == 1
    dlg = host.dialog_calls[0]
    assert dlg["matched_count"] == 4
    assert dlg["unmatched_count"] == 1
    assert dlg["missing_in_range_count"] == 1
    assert dlg["missing_labels"] == ["#623 (00:58:46)"]

    result_segs = host.sub_editor.all_segments
    assert len(result_segs) == 5
    # Câu cũ ở 58:46 đã bị xóa, câu mới ở 58:37 đứng đúng vị trí thứ 2 sau 58:33
    assert [s["start"] for s in result_segs] == [
        "00:58:33,673",
        "00:58:37,592",
        "00:58:49,941",
        "00:58:54,663",
        "00:59:04,037",
    ]
    assert result_segs[1]["end"] == "00:58:39,342"
    assert result_segs[1]["text"] == "Em đã lớn thế này rồi cơ à"
    assert [s["stt"] for s in result_segs] == ["1", "2", "3", "4", "5"]


# ---------------------------------------------------------------------------
# Case 3: Chèn nhiều câu mới giữa đợt khi đã có đợt sau
# ---------------------------------------------------------------------------

def test_3_insert_multiple_new_cues_mid_batch_protects_next_batch(tmp_path):
    """Chèn thêm 3 câu mới vào giữa đợt 1 (tên file mở rộng `1-7.srt`) không ghi đè hay xóa đợt 2."""
    # Đợt 1 (STT 1..4: 00:57:05 -> 00:57:28) + Đợt 2 đã có sẵn phía sau (STT 5..7: 00:57:40 -> 00:57:55)
    initial = [
        _make_seg(1, "00:57:05,513", "00:57:08,363", "これを、あなたのここに…"),
        _make_seg(2, "00:57:08,813", "00:57:10,613", "入刀してもらいなさい"),
        _make_seg(3, "00:57:10,853", "00:57:12,063", "いやー！"),
        _make_seg(4, "00:57:24,303", "00:57:26,803", "しっかり入刀してもらいます"),
        # --- Đợt 2 đã dịch sẵn, cách đợt 1 hơn 13 giây ---
        _make_seg(5, "00:57:40,463", "00:57:42,713", "Câu đợt 2 - dòng A"),
        _make_seg(6, "00:57:43,753", "00:57:46,513", "Câu đợt 2 - dòng B"),
        _make_seg(7, "00:57:47,713", "00:57:49,413", "Câu đợt 2 - dòng C"),
    ]
    host = _FakeMainWindowHost(initial, apply_timing=True)
    host._next_dialog_choice = ("merge", 0, True, True)

    # Đặt tên file `1-7.srt` giống trường hợp đợt 1 tăng từ 4 -> 7 câu sau khi chèn thêm 3 câu trong gap
    srt_path = _write_srt(
        tmp_path / "1-7.srt",
        [
            (1, "00:57:05,513", "00:57:08,363", "Để thứ này vào chỗ đó của em…"),
            (2, "00:57:08,813", "00:57:10,613", "hãy để ngài ấy đâm vào đi"),
            (3, "00:57:10,853", "00:57:12,063", "Không!"),
            # 3 câu mới chèn thêm trong khoảng trống 57:12 -> 57:24
            (4, "00:57:12,513", "00:57:15,163", "Đừng mà! Không!"),
            (5, "00:57:15,813", "00:57:18,063", "Không! Không chịu đâu!"),
            (6, "00:57:19,000", "00:57:21,500", "Thả em ra đi!"),
            (7, "00:57:24,303", "00:57:26,803", "Ngài ấy sẽ đâm vào thật sâu đấy"),
        ],
    )

    host.import_srt([srt_path], create_missing_timings=True)

    assert len(host.dialog_calls) == 1
    dlg = host.dialog_calls[0]
    # Chỉ 4 câu đợt 1 khớp, 3 câu chèn mới là unmatched; KHÔNG có câu nào của đợt 2 bị kéo vào missing
    assert dlg["matched_count"] == 4
    assert dlg["unmatched_count"] == 3
    assert dlg["missing_in_range_count"] == 0
    assert dlg["missing_labels"] == []

    segs = host.sub_editor.all_segments
    assert len(segs) == 10  # 7 câu đợt 1 + 3 câu đợt 2 giữ nguyên vẹn

    # Kiểm tra toàn bộ 3 câu đợt 2 ở cuối không hề bị Pass 2 ghi đè hay đổi timing
    batch2_after = [(s["start"], s["end"], s["text"]) for s in segs[-3:]]
    assert batch2_after == [
        ("00:57:40,463", "00:57:42,713", "Câu đợt 2 - dòng A"),
        ("00:57:43,753", "00:57:46,513", "Câu đợt 2 - dòng B"),
        ("00:57:47,713", "00:57:49,413", "Câu đợt 2 - dòng C"),
    ]


# ---------------------------------------------------------------------------
# Case 4: Test Ctrl+Z (Undo / Redo) đồng bộ all_segments, Editor và Timeline
# ---------------------------------------------------------------------------

def test_4_ctrl_z_undo_restores_segments_editor_and_timeline(tmp_path):
    """Nhấn Ctrl+Z ngay sau khi nạp .srt phải hoàn nguyên toàn bộ all_segments, Editor và Timeline."""
    initial = [
        _make_seg(1, "00:58:33,673", "00:58:34,592", "綺麗…"),
        _make_seg(2, "00:58:46,941", "00:58:48,441", "Câu sai mốc cũ"),
        _make_seg(3, "00:58:49,941", "00:58:51,591", "いやっ！ いやー！"),
    ]
    host = _FakeMainWindowHost(initial, apply_timing=True)
    host._next_dialog_choice = ("merge", 0, True, True)

    before_segs = copy.deepcopy(host.sub_editor.all_segments)
    before_editor_view = host.sub_editor.rendered_snapshots[-1]
    before_timeline = copy.deepcopy(host.timeline_controller.synced_segments)

    srt_path = _write_srt(
        tmp_path / "undo_check.srt",
        [
            (1, "00:58:33,673", "00:58:34,592", "Đẹp quá…"),
            (2, "00:58:37,592", "00:58:39,342", "Em đã lớn thế này rồi cơ à"),
            (3, "00:58:49,941", "00:58:51,591", "Đừng mà! Không!"),
            (4, "00:58:54,663", "00:58:55,563", "Đẹp lắm đấy"),
        ],
    )

    host.import_srt([srt_path], create_missing_timings=True)

    # Xác nhận dữ liệu đã thay đổi sau khi nạp (3 câu -> 4 câu)
    assert len(host.sub_editor.all_segments) == 4
    assert len(host.timeline_controller.synced_segments) == 4
    after_segs = copy.deepcopy(host.sub_editor.all_segments)

    # Mô phỏng bấm Ctrl+Z (MainWindow.shortcut_undo kết nối thẳng tới undo_manager.undo)
    host.undo_manager.undo()

    assert host.sub_editor.all_segments == before_segs
    assert host.sub_editor.rendered_snapshots[-1] == before_editor_view
    assert host.timeline_controller.synced_segments == before_timeline

    # Kiểm tra thêm Ctrl+Y (Redo) khôi phục lại kết quả nạp
    host.undo_manager.redo()
    assert host.sub_editor.all_segments == after_segs
    assert host.timeline_controller.synced_segments == after_segs


# ---------------------------------------------------------------------------
# Case 5: Kiểm tra giao diện SrtDropModeDialog mới
# ---------------------------------------------------------------------------

def test_5_srt_drop_mode_dialog_displays_range_and_apply_timing(qapp):
    """Kiểm tra hộp thoại SrtDropModeDialog hiển thị vùng giờ, nhãn câu thừa có mốc giờ và checkbox Timing."""
    dlg = SrtDropModeDialog(
        total_cues=5,
        matched_count=4,
        unmatched_count=1,
        existing_count=626,
        missing_in_range_count=1,
        missing_labels=["#623 (00:58:46)"],
        range_start_ms=_srt_to_ms("00:58:33,673"),
        range_end_ms=_srt_to_ms("00:59:05,337"),
        default_start_row=622,
        apply_timing=True,
    )

    summary_labels = [lbl.text() for lbl in dlg.findChildren(QLabel)]
    joined_summary = " ".join(summary_labels)
    assert "00:58:33" in joined_summary
    assert "00:59:05" in joined_summary
    assert "#623 (00:58:46)" in joined_summary

    assert dlg.chk_apply_timing.isChecked() is True
    assert dlg.get_apply_timing() is True
    assert dlg.chk_prune_missing.isChecked() is True
    assert "#623 (00:58:46)" in dlg.chk_prune_missing.text()
    assert dlg.get_choice() == ("merge", 0, True)

    # Tắt checkbox cập nhật Timing và kiểm tra phản hồi
    dlg.chk_apply_timing.setChecked(False)
    assert dlg.get_apply_timing() is False

    # Chuyển sang chế độ chỉ nạp lời -> disable cả 2 checkbox thuộc merge
    dlg.rb_text_only.setChecked(True)
    assert dlg.chk_apply_timing.isEnabled() is False
    assert dlg.chk_prune_missing.isEnabled() is False
    assert dlg.spin_text_only_start.isEnabled() is True
    assert dlg.get_choice() == ("text_only", 621, False)

    dlg.close()
