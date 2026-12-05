import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from core.Backend import _build_multistyle_ass
from core.subtitle.audio_energy_analyzer import AudioEnergyAnalyzer
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.style_preset_resolver import StylePresetResolver
from core.subtitle_placement import SubtitlePlacementState
from ui.SubEditor import SubtitleEditorWidget
from ui.dialogs.preset_config_dialog import PresetConfigDialog
from ui.pages.settings_page import SettingsCenterPage
from ui.player.subtitle_overlay import SubtitleOverlay
from ui.subtitle_inspector_panel import SubtitleInspectorPanel
from ui.widgets.animation_config import SubtitleAnimationConfig
from ui.widgets.animation_types import (
    SubtitleAnimationState,
    SubtitleAppearMode,
    SubtitleDisappearMode,
    SubtitleRenderInput,
    SubtitleTextEffect,
)
from ui.widgets.subtitle_animation_controller import SubtitleAnimationController


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_audio_energy_analyzer_classifies_loud_whisper_normal_and_preserves_custom():
    # 10 segments x 1000ms = 1000 frames (10ms per frame)
    peaks = np.zeros((1000, 2), dtype=np.float32)
    levels = [0.05, 0.40, 0.42, 0.38, 0.92, 0.41, 0.39, 0.06, 0.90, 0.40]
    for i, amp in enumerate(levels):
        peaks[i * 100 : (i + 1) * 100, 0] = -amp
        peaks[i * 100 : (i + 1) * 100, 1] = amp

    segments = [
        {"id": f"s{i}", "stt": str(i + 1), "start_ms": i * 1000, "end_ms": (i + 1) * 1000, "text": f"Line {i + 1}"}
        for i in range(10)
    ]
    segments[3]["style_preset"] = "custom"

    AudioEnergyAnalyzer.analyze_segments(peaks, segments)
    assert segments[0]["style_preset"] == "whisper"
    assert segments[4]["style_preset"] == "loud"
    assert segments[7]["style_preset"] == "whisper"
    assert segments[8]["style_preset"] == "loud"
    assert segments[1]["style_preset"] == "normal"
    # Manual custom preset must be preserved during auto bulk run
    assert segments[3]["style_preset"] == "custom"

    # Flat audio trap -> all normal
    flat_peaks = np.full((500, 2), 0.35, dtype=np.float32)
    flat_peaks[:, 0] = -0.35
    flat_segs = [
        {"id": f"f{i}", "start_ms": i * 1000, "end_ms": (i + 1) * 1000, "text": f"Flat {i}"}
        for i in range(5)
    ]
    AudioEnergyAnalyzer.analyze_segments(flat_peaks, flat_segs)
    assert all(s["style_preset"] == "normal" for s in flat_segs)


def test_style_preset_resolver_dialog_and_multistyle_ass(qapp):
    global_style = {"font_name": "Segoe UI", "font_size": 20, "font_color": "#FFFFFF", "outline_width": 2.0}
    custom_cfg = {
        "loud": {"scale": 1.4, "font_color": "#FF3300", "bold": True, "italic": False, "outline_width": 4.0},
        "custom": {"scale": 1.1, "font_color": "#00FFAA", "bold": True, "italic": True, "outline_width": 2.5},
    }
    loud_s = StylePresetResolver.resolve_style("loud", global_style, custom_presets=custom_cfg)
    whisper_s = StylePresetResolver.resolve_style("whisper", global_style, custom_presets=custom_cfg)
    custom_s = StylePresetResolver.resolve_style("custom", global_style, custom_presets=custom_cfg)
    assert loud_s["font_size"] == 28
    assert loud_s["font_color"] == "#FF3300"
    assert whisper_s["font_size"] == 17
    assert whisper_s["italic"] is True
    assert custom_s["font_size"] == 22
    assert custom_s["font_color"] == "#00FFAA"

    dlg = PresetConfigDialog(current_presets=custom_cfg)
    try:
        assert dlg.tabs.count() == 3
        assert dlg.get_presets()["custom"]["font_color"] == "#00FFAA"
        dlg.reset_preset("custom")
        assert dlg.get_presets()["custom"]["font_color"] == "#38BDF8"
    finally:
        dlg.close()
        dlg.deleteLater()

    segs = [
        {"start_ms": 0, "end_ms": 1000, "text": "Normal", "style_preset": "normal"},
        {"start_ms": 1000, "end_ms": 2000, "text": "Shout!", "style_preset": "loud"},
        {"start_ms": 2000, "end_ms": 3000, "text": "Shh...", "style_preset": "whisper"},
        {"start_ms": 3000, "end_ms": 4000, "text": "Special", "style_preset": "custom"},
    ]
    ass_text = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(), global_style, custom_presets=custom_cfg)
    for token in ("Style: Style_Normal,", "Style: Style_Loud,", "Style: Style_Whisper,", "Style: Style_Custom,"):
        assert token in ass_text
    assert ",Style_Loud,,0,0,0,," in ass_text
    assert ",Style_Whisper,,0,0,0,," in ass_text
    assert ",Style_Custom,,0,0,0,," in ass_text


def test_inspector_panel_and_sub_editor_style_undo_redo(qapp):
    panel = SubtitleInspectorPanel()
    editor = SubtitleEditorWidget()
    undo_mgr = GlobalUndoManager()
    editor.undo_manager = undo_mgr
    try:
        assert [panel.cmb_preset.itemData(i) for i in range(panel.cmb_preset.count())] == [
            "normal",
            "loud",
            "whisper",
            "custom",
        ]
        emitted = []
        panel.preset_changed.connect(emitted.append)
        panel.set_current_preset("custom")
        assert panel.cmb_preset.currentData() == "custom"
        assert emitted == []  # programmatic sync does not re-emit

        editor.all_segments = [
            {"id": "1", "stt": "1", "start": "00:00:01,000", "end": "00:00:03,000", "text": "Câu một"},
            {"id": "2", "stt": "2", "start": "00:00:04,000", "end": "00:00:06,000", "text": "Câu hai"},
            {"id": "3", "stt": "3", "start": "00:00:07,000", "end": "00:00:09,000", "text": "Câu ba"},
        ]
        editor._set_style_preset_for_indices([0], "loud")
        editor._set_style_preset_for_indices([1], "whisper")
        editor._set_style_preset_for_indices([2], "custom")

        assert editor.all_segments[0]["style_preset"] == "loud"
        assert editor.all_segments[1]["style_preset"] == "whisper"
        assert editor.all_segments[2]["style_preset"] == "custom"
        assert "⚡" in editor.table.item(0, editor.COL_STT).text()
        assert "🤫" in editor.table.item(1, editor.COL_STT).text()
        assert "🎨" in editor.table.item(2, editor.COL_STT).text()

        # Single undo reverts custom -> normal
        undo_mgr.undo()
        assert editor.all_segments[2]["style_preset"] == "normal"
        undo_mgr.redo()
        assert editor.all_segments[2]["style_preset"] == "custom"
    finally:
        panel.close()
        panel.deleteLater()
        editor.close()
        editor.deleteLater()


def test_new_animation_modes_overlay_paint_and_settings_options(qapp):
    sample = SubtitleRenderInput(segment_id=1, start_ms=0, end_ms=2000, text="Xin chào thế giới!", style_preset="loud")

    # Appear modes during ENTERING
    for appear_mode, check in (
        (SubtitleAppearMode.WIPE_RIGHT, lambda st: st.clip_x_range[0] == 0.0 and 0.0 < st.clip_x_range[1] < 1.0),
        (SubtitleAppearMode.CURTAIN_OPEN, lambda st: st.clip_x_range[0] > 0.0 and st.clip_x_range[1] < 1.0),
        (SubtitleAppearMode.SHUTTER_IN, lambda st: st.clip_y_range[0] > 0.0 and st.clip_y_range[1] < 1.0),
        (SubtitleAppearMode.GLITCH_SNAP, lambda st: st.x_offset != 0.0),
        (SubtitleAppearMode.SLIDE_LEFT, lambda st: st.x_offset > 0.0),
        (SubtitleAppearMode.DROP_IN, lambda st: st.y_offset < 0.0),
    ):
        cfg = SubtitleAnimationConfig(appear_mode=appear_mode, fade_in_ms=200, fade_out_ms=200)
        ctrl = SubtitleAnimationController(cfg)
        st = ctrl.calculate_state(60, sample)
        assert st.animation_state == SubtitleAnimationState.ENTERING
        assert check(st), f"Unexpected entering state for {appear_mode}: {st}"

    # Disappear modes during EXITING
    for dis_mode, check in (
        (SubtitleDisappearMode.WIPE_OUT, lambda st: st.clip_x_range[0] > 0.0 and st.clip_x_range[1] == 1.0),
        (SubtitleDisappearMode.CURTAIN_CLOSE, lambda st: st.clip_x_range[0] > 0.0 and st.clip_x_range[1] < 1.0),
        (SubtitleDisappearMode.SHUTTER_OUT, lambda st: st.clip_y_range[0] > 0.0 and st.clip_y_range[1] < 1.0),
        (SubtitleDisappearMode.GLITCH_CUT, lambda st: st.x_offset != 0.0),
        (SubtitleDisappearMode.RISE_OUT, lambda st: st.y_offset < 0.0),
        (SubtitleDisappearMode.SLIDE_RIGHT, lambda st: st.x_offset > 0.0),
    ):
        cfg = SubtitleAnimationConfig(disappear_mode=dis_mode, fade_in_ms=200, fade_out_ms=200)
        ctrl = SubtitleAnimationController(cfg)
        st = ctrl.calculate_state(1900, sample)
        assert st.animation_state == SubtitleAnimationState.EXITING
        assert check(st), f"Unexpected exiting state for {dis_mode}: {st}"

    # New text effects during VISIBLE + offscreen QImage render smoke test + 60fps timer lifecycle
    for effect, check in (
        (SubtitleTextEffect.SHIMMER, lambda st: 0.0 <= st.shimmer_pos <= 1.0),
        (SubtitleTextEffect.SMOOTH_WORD_FADE, lambda st: 0.0 < st.word_fade_progress <= 1.0),
        (SubtitleTextEffect.LEAD_SPARK, lambda st: st.lead_spark_strength > 0.0),
        (SubtitleTextEffect.RIBBON_SWEEP, lambda st: 0.0 <= st.ribbon_progress <= 1.0),
        (SubtitleTextEffect.TYPEWRITER, lambda st: st.visible_chars >= 0),
    ):
        cfg = SubtitleAnimationConfig(
            appear_mode=SubtitleAppearMode.SHUTTER_IN,
            disappear_mode=SubtitleDisappearMode.SHUTTER_OUT,
            text_effect=effect,
            fade_in_ms=100,
            fade_out_ms=100,
        )
        ctrl = SubtitleAnimationController(cfg)
        st = ctrl.calculate_state(780, sample)
        assert st.animation_state == SubtitleAnimationState.VISIBLE
        assert check(st), f"Unexpected visible state for {effect}: {st}"

        overlay = SubtitleOverlay(controller=ctrl)
        try:
            overlay.resize(640, 360)
            for ts in (40, 780, 1940):
                overlay.update_subtitle(sample, ts, is_playing=True)
                assert overlay._anim_timer.isActive()
                img = QImage(640, 360, QImage.Format_ARGB32)
                img.fill(0)
                overlay.render(img)
            overlay.clear_subtitle()
            assert not overlay._anim_timer.isActive()
            overlay.update_subtitle(sample, 780, is_playing=False)
            assert overlay.get_active_resolved_style()["font_size"] > overlay.font_size
        finally:
            overlay.clear_subtitle()
            overlay.deleteLater()

    # SettingsCenterPage exposes ONLY kept + replacement options, NONE of the removed ones,
    # and sizes QComboBox popups with ElideNone so item text is never truncated.
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QFontMetrics
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from ui.theme import Theme

    qapp.setStyleSheet(Theme.get_global_stylesheet())
    host = QWidget()
    host.resize(1135, 620)
    lay = QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    page = SettingsCenterPage()
    lay.addWidget(page)
    host.show()
    qapp.processEvents()
    try:
        motion_vals = {page.motion_preset_combo.itemData(i) for i in range(page.motion_preset_combo.count())}
        appear_vals = {page.appear_combo.itemData(i) for i in range(page.appear_combo.count())}
        disappear_vals = {page.disappear_combo.itemData(i) for i in range(page.disappear_combo.count())}
        effect_vals = {page.text_effect_combo.itemData(i) for i in range(page.text_effect_combo.count())}

        assert motion_vals == {
            "silk_shimmer", "smooth_reader", "lead_focus", "shutter_ribbon",
            "glitch_snap_preset", "visual_novel", "slide_breeze", "off",
        }
        assert appear_vals == {
            "wipe_right", "curtain_open", "shutter_in", "glitch_snap",
            "slide_left", "drop_in", "instant",
        }
        assert disappear_vals == {
            "wipe_out", "curtain_close", "shutter_out", "glitch_cut",
            "rise_out", "slide_right", "instant",
        }
        assert effect_vals == {
            "normal", "shimmer", "smooth_word_fade", "lead_spark",
            "ribbon_sweep", "typewriter",
        }

        assert not (motion_vals & {"standard", "minimal", "dynamic", "pop_karaoke", "cinema_glow", "flip_ribbon"})
        assert not (appear_vals & {"fade", "rise", "pop", "expand", "reveal", "flip_in"})
        assert not (disappear_vals & {"fade", "drop", "shrink", "flip_out"})
        assert not (effect_vals & {"word_pop", "glow", "reveal", "highlight", "wave"})
        assert hasattr(page, "chk_auto_audio_style")

        for combo in (
            page.motion_preset_combo,
            page.appear_combo,
            page.disappear_combo,
            page.text_effect_combo,
        ):
            assert combo.view().textElideMode() == Qt.TextElideMode.ElideNone
            bold_font = QFont(combo.font())
            bold_font.setBold(True)
            fm = QFontMetrics(bold_font)
            max_item_w = max(fm.horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            assert combo.view().minimumWidth() >= max_item_w + 54
    finally:
        host.close()
        host.deleteLater()


def test_hardsub_ass_exports_motion_and_text_effects(tmp_path):
    from pathlib import Path
    from unittest.mock import MagicMock, patch
    from core import subtitle_ass
    from core.Backend import burn_hardsub
    from core.media.TaskQueue import HardsubWorker

    segs = [{"start_ms": 1000, "end_ms": 3000, "text": "Xin chào {bạn}\nthế giới", "style_preset": "normal"}]
    global_style = {"font_name": "Segoe UI", "font_size": 28, "font_color": "#FFFFFF", "outline_width": 2.0}

    # 1. Disabled / reduced_motion / None -> plain static \pos without animation tags
    for disabled_cfg in (
        None,
        SubtitleAnimationConfig(enabled=False),
        SubtitleAnimationConfig(enabled=True, reduced_motion=True),
        SubtitleAnimationConfig(
            enabled=True,
            appear_mode=SubtitleAppearMode.INSTANT,
            disappear_mode=SubtitleDisappearMode.INSTANT,
            text_effect=SubtitleTextEffect.NORMAL,
        ),
    ):
        ass_plain = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(), global_style, animation_config=disabled_cfg)
        assert "\\an5\\pos(" in ass_plain
        assert "\\clip(" not in ass_plain
        assert "\\move(" not in ass_plain
        assert "\\fad(" not in ass_plain
        assert r"\{bạn\}\Nthế giới" in ass_plain

    # 2. Wipe + Shimmer -> \clip enter/exit + color shimmer
    cfg_wipe = SubtitleAnimationConfig(
        enabled=True,
        appear_mode=SubtitleAppearMode.WIPE_RIGHT,
        disappear_mode=SubtitleDisappearMode.WIPE_OUT,
        fade_in_ms=170,
        fade_out_ms=150,
        text_effect=SubtitleTextEffect.SHIMMER,
    )
    ass_wipe = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(), global_style, animation_config=cfg_wipe)
    assert "\\clip(" in ass_wipe
    assert "\\t(0,170,0.5,\\clip(" in ass_wipe
    assert "\\t(1850,2000,\\clip(" in ass_wipe
    assert "\\1c&H00FFF7E0&" in ass_wipe
    assert "\\1c&H00FFFFFF&" in ass_wipe

    # 3. Both enter & exit use \move (Slide Left + Slide Right) -> cleanly splits into 2 Dialogue lines
    cfg_slide = SubtitleAnimationConfig(
        enabled=True,
        appear_mode=SubtitleAppearMode.SLIDE_LEFT,
        disappear_mode=SubtitleDisappearMode.SLIDE_RIGHT,
        fade_in_ms=180,
        fade_out_ms=160,
        text_effect=SubtitleTextEffect.NORMAL,
    )
    ass_slide = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(), global_style, animation_config=cfg_slide)
    dialogue_lines = [ln for ln in ass_slide.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2
    assert "\\move(" in dialogue_lines[0] and "\\fad(180,0)" in dialogue_lines[0]
    assert "\\move(" in dialogue_lines[1] and "\\fad(0,160)" in dialogue_lines[1]

    # 4. Typewriter, Smooth Word Fade, Lead Spark, Shutter/Curtain/Glitch all emit valid ASS tags
    for appear, disappear, effect, expected_token in (
        (SubtitleAppearMode.CURTAIN_OPEN, SubtitleDisappearMode.CURTAIN_CLOSE, SubtitleTextEffect.SMOOTH_WORD_FADE, "\\alpha&HFF&\\t("),
        (SubtitleAppearMode.SHUTTER_IN, SubtitleDisappearMode.SHUTTER_OUT, SubtitleTextEffect.RIBBON_SWEEP, "\\clip("),
        (SubtitleAppearMode.DROP_IN, SubtitleDisappearMode.INSTANT, SubtitleTextEffect.LEAD_SPARK, "\\blur1.2"),
        (SubtitleAppearMode.GLITCH_SNAP, SubtitleDisappearMode.GLITCH_CUT, SubtitleTextEffect.TYPEWRITER, "\\alpha&H59&"),
    ):
        cfg = SubtitleAnimationConfig(
            enabled=True, appear_mode=appear, disappear_mode=disappear,
            fade_in_ms=160, fade_out_ms=140, text_effect=effect,
        )
        ass_out = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(), global_style, animation_config=cfg)
        assert expected_token in ass_out

    # 5. burn_hardsub with bottom placement + active animation_config uses temp .ass with animation tags
    video = tmp_path / "demo.mp4"
    srt = tmp_path / "demo.srt"
    out_mp4 = tmp_path / "demo_sub.mp4"
    video.write_bytes(b"0")
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nXin chào!\n", encoding="utf-8")

    captured_ass = []
    real_tmp_ass = subtitle_ass.temporary_ass_file

    def _capture(content):
        holder = real_tmp_ass(content)
        captured_ass.append(Path(holder.path).read_text(encoding="utf-8"))
        return holder

    import io
    fake_proc = MagicMock(returncode=0, stdout=io.StringIO(""))
    fake_proc.poll.return_value = 0
    with patch("core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe", return_value="ffmpeg"), \
         patch("core.Backend.detect_video_encoder", return_value=("libx264", "CPU")), \
         patch("subprocess.Popen", return_value=fake_proc) as mock_popen, \
         patch("core.subtitle_ass.temporary_ass_file", side_effect=_capture):
        burn_hardsub(
            str(video), str(srt), str(out_mp4),
            placement_state=SubtitlePlacementState(mode="bottom"),
            video_resolution=(1920, 1080),
            animation_config=cfg_wipe,
        )
    cmd = mock_popen.call_args.args[0]
    vf = cmd[cmd.index("-vf") + 1]
    assert ".ass" in vf
    assert captured_ass and "\\clip(" in captured_ass[0]

    # 6. HardsubWorker forwards animation_config to burn_hardsub
    worker = HardsubWorker(
        str(video), str(srt), str(tmp_path), 28, "#FFFFFF", "Segoe UI",
        animation_config=cfg_slide,
    )
    with patch("core.Backend.burn_hardsub") as mock_burn, \
         patch("core.media.TaskQueue.psutil.cpu_percent", return_value=0.0), \
         patch("core.media.TaskQueue.get_video_duration", return_value=2.0), \
         patch("core.media.TaskQueue.OutputPathService.build_hardsub_path", return_value=str(out_mp4)):
        worker.run()
    assert mock_burn.called
    assert mock_burn.call_args.kwargs["animation_config"] is cfg_slide
