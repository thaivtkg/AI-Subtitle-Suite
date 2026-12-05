from dataclasses import asdict, is_dataclass
from core.project.project_service import ProjectService
from PySide6.QtCore import QTimer

class WorkspaceService:
    """Service chịu trách nhiệm đồng bộ giữa Giao diện (Qt UI) và Trạng thái Dự án (Project State)"""

    NAV_TO_PAGE_MAP = {
        0: "dashboard",
        1: "workspace",
        2: "queue",
        3: "queue",
        4: "draft",
        5: "export",
        6: "settings",
        8: "translation",
        10: "subtitle_review",
    }

    PAGE_TO_NAV_MAP = {
        "dashboard": 1,  # Dự án đang mở không hiển thị dashboard, mở Workspace
        "workspace": 1,
        "editor": 1,     # Hỗ trợ backward compatibility dữ liệu cũ
        "queue": 3,
        "draft": 4,
        "export": 5,
        "settings": 6,
        "audio_review": 1,  # Dự án cũ từng lưu tab Kiểm âm đã gỡ -> về Workspace
        "help": 1,       # Dự án cũ từng lưu tab Help đã gỡ -> về Workspace
        "translation": 8,
        "subtitle_review": 10,
    }
    
    def __init__(self, main_window, project_service: ProjectService):
        self.ui = main_window  # Tham chiếu đến class MainWindow (Gui.py)
        self.project_service = project_service

    def capture_workspace(self) -> None:
        """Thu thập (chụp) trạng thái hiện tại của UI và đẩy vào ProjectState"""
        project = self.project_service.current_project
        if not project:
            return

        workspace = project.state.workspace

        # 1. Chụp trang hiện tại trên Sidebar (Dashboard, Workspace, Export...)
        try:
            # [FIX SPRINT 7.1] Tránh dùng .currentIndex() của AnimatedStack 
            original_idx = getattr(self.ui, '_active_nav_index', 0)
            workspace.active_page = self.NAV_TO_PAGE_MAP.get(original_idx, "workspace")
        except Exception as e:
            print(f"Lỗi capture trang: {e}")

        # 2. Chụp vị trí thanh thời gian của Video Player (bảo toàn context Workspace khi Review giữ lease hoặc đang ngoài Workspace)
        coord = getattr(self.ui, 'playback_coordinator', None)
        if coord is not None and (
            (hasattr(coord, "is_review_owner") and coord.is_review_owner())
            or not coord.is_workspace_mode()
        ):
            try:
                workspace.playback_position_ms = int(coord.workspace_ctx.position_ms)
                workspace.subtitle_preview_enabled = bool(coord.workspace_ctx.preview_enabled)
            except Exception as e:
                print(f"Lỗi capture workspace context từ coordinator: {e}")
        else:
            try:
                if hasattr(self.ui, 'video_player') and self.ui.video_player.player:
                    workspace.playback_position_ms = self.ui.video_player.player.position()
            except Exception as e:
                print(f"Lỗi capture thời gian: {e}")

            # 4. Chụp trạng thái Bật/Tắt hiển thị Phụ đề (Preview)
            try:
                if hasattr(self.ui, 'video_player') and hasattr(self.ui.video_player, 'sub_controller'):
                    workspace.subtitle_preview_enabled = getattr(self.ui.video_player.sub_controller, 'is_enabled', True)
            except Exception as e:
                print(f"Lỗi capture subtitle toggle: {e}")
        if is_dataclass(workspace) and not isinstance(workspace, type):
            return asdict(workspace)
        return {}

    def apply_workspace(self, workspace_data: dict) -> None:
        project = self.project_service.current_project
        if not project:
            return
        for key in ("active_page", "active_tab", "selected_segment_id", "playback_position_ms", "subtitle_preview_enabled", "splitter_sizes"):
            if key in workspace_data:
                setattr(project.state.workspace, key, workspace_data[key])
        self.restore_workspace()


    _MEDIA_EXTS = (
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".ts",
        ".m2ts", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a",
    )
    _SUBTITLE_EXTS = (".ai-subtitle-draft", ".srt", ".sub.json")

    @classmethod
    def _is_editable_subtitle_artifact(cls, artifact) -> bool:
        if not artifact or not getattr(artifact, "path", None):
            return False
        path_lower = str(artifact.path).lower()
        if path_lower.endswith(cls._MEDIA_EXTS):
            return False
        art_type = getattr(artifact, "artifact_type", None)
        from core.project.artifact_types import ArtifactType
        if not isinstance(art_type, ArtifactType):
            return True
        if art_type in (ArtifactType.SUBTITLE, ArtifactType.DRAFT, ArtifactType.TIMING):
            return True
        # Legacy projects saved drafts onto an active HARDSUB artifact id; accept only real subtitle/draft files.
        return art_type == ArtifactType.HARDSUB and path_lower.endswith(cls._SUBTITLE_EXTS)

    def _resolve_subtitle_artifact_path(self, project) -> str | None:
        import os
        store = getattr(self.project_service, "artifact_store", None)
        if store is None:
            return None

        timing_obj = getattr(project.state, "timing", None)
        candidate_ids = [
            getattr(project.state, "active_artifact_id", None),
            getattr(project.state, "subtitle_artifact_id", None),
            getattr(timing_obj, "timing_artifact_id", None) if timing_obj else None,
        ]
        for art_id in candidate_ids:
            if not art_id:
                continue
            artifact = store.get(art_id)
            if self._is_editable_subtitle_artifact(artifact) and os.path.exists(artifact.path):
                return os.path.normpath(artifact.path)

        # Fallback: recover latest editable subtitle/draft/timing artifact if active_artifact_id
        # was previously overwritten by a non-subtitle artifact (e.g. HARDSUB .mp4)
        get_all = getattr(store, "get_all", None)
        if callable(get_all):
            from core.project.artifact_types import ArtifactType
            all_arts = list(get_all() or [])
            for target_type in (ArtifactType.SUBTITLE, ArtifactType.DRAFT, ArtifactType.TIMING):
                matches = [
                    a for a in all_arts
                    if getattr(a, "artifact_type", None) == target_type
                    and getattr(a, "source_project_id", project.project_id) == project.project_id
                    and getattr(a, "path", None)
                    and not str(a.path).lower().endswith(self._MEDIA_EXTS)
                    and os.path.exists(a.path)
                ]
                if matches:
                    matches.sort(key=lambda a: str(getattr(a, "updated_at", "") or ""), reverse=True)
                    return os.path.normpath(matches[0].path)
        return None

    def restore_workspace(self) -> None:
        """Phục hồi giao diện (UI) dựa trên dữ liệu từ ProjectState"""
        project = self.project_service.current_project
        if not project:
            return

        workspace = project.state.workspace

        # 1. Phục hồi trang trên Sidebar (Sử dụng đúng hàm switch_page của Gui.py)
        try:
            target_idx = self.PAGE_TO_NAV_MAP.get(workspace.active_page, 1)
            if getattr(self.ui, "_active_nav_index", None) != target_idx:
                self.ui.switch_page(target_idx)
        except Exception as e:
            print(f"Lỗi khi khôi phục trang: {e}")

        # 2. Phục hồi trạng thái hiển thị phụ đề (Chỉ can thiệp logic Core)
        try:
            if hasattr(self.ui, 'video_player') and hasattr(self.ui.video_player, 'sub_controller'):
                is_preview_enabled = bool(workspace.subtitle_preview_enabled)
                self.ui.set_subtitle_preview_enabled(is_preview_enabled)
        except Exception as e:
            print(f"Lỗi khi khôi phục Preview Subtitle: {e}")

        # 4. Phục hồi Video và nạp Artifact qua ID (Tích hợp thông qua QueueManager)
        try:
            import os
            video_path = os.path.normpath(project.source.path)

            if os.path.exists(video_path):
                ensure_binding = getattr(
                    self.ui.queue_mgr, "ensure_project_binding", None
                )
                if ensure_binding:
                    item_key = ensure_binding(
                        video_path,
                        project_id=project.project_id,
                        project_root=self.project_service.project_dir,
                    )
                else:
                    item_key = video_path
                    if video_path not in self.ui.queue_mgr.get_items():
                        self.ui.queue_mgr.add_video(video_path)
                if item_key is None:
                    raise RuntimeError("Không thể bind video vào project đang mở.")
                
                # --- [S7-FIX-03] TRUY VẤN ARTIFACT PHỤ ĐỀ HỢP LỆ (CHẶN HARDSUB .MP4) ---
                target_artifact_path = self._resolve_subtitle_artifact_path(project)
                if target_artifact_path:
                    self.ui.queue_mgr.set_srt_for_video(item_key, target_artifact_path)
                    print(f"[DEBUG] Đã resolve Artifact -> {target_artifact_path}")
                # ------------------------------------------------------------------

                # Kích hoạt UI qua Queue Manager
                self.ui.on_queue_item_clicked(
                    item_key,
                    project_id=project.project_id,
                    project_root=self.project_service.project_dir,
                )
                
                # Ép nạp thẳng vào Editor
                if target_artifact_path:
                    self.ui._load_context_subtitles(target_artifact_path)
                    print("[DEBUG] Đã ÉP nạp Artifact trực tiếp vào Inline Editor thành công!")
                
                # Seek video mượt mà (có guard project/source/owner/epoch)
                from PySide6.QtCore import QTimer
                coord = getattr(self.ui, "playback_coordinator", None)
                expected_epoch = int(coord.mode_epoch) if coord is not None else None
                expected_pid = getattr(project, "project_id", None)
                QTimer.singleShot(
                    500,
                    lambda pos=workspace.playback_position_ms, pid=expected_pid, vp_path=video_path, ep=expected_epoch: self._apply_video_position(
                        pos, expected_project_id=pid, expected_source_path=vp_path, expected_epoch=ep
                    ),
                )
            else:
                print(f"Không tìm thấy file video gốc: {video_path}")
                target_artifact_path = self._resolve_subtitle_artifact_path(project)
                if target_artifact_path:
                    if target_artifact_path.endswith(".sub.json"):
                        shadow_path = target_artifact_path.replace(".sub.json", "_shadow.srt")
                        if os.path.exists(shadow_path):
                            target_artifact_path = shadow_path
                    self.ui._load_context_subtitles(target_artifact_path)
                    print(f"[DEBUG] Đã nạp Artifact khi không có video: {target_artifact_path}")
        except Exception as e:
            print(f"Lỗi khi khôi phục Video: {e}")

    def _apply_video_position(
        self,
        position_ms: int,
        *,
        expected_project_id: str | None = None,
        expected_source_path: str | None = None,
        expected_epoch: int | None = None,
    ):
        """Hàm phụ trợ để Seek video mượt mà sau khi load (chỉ seek khi Workspace vẫn đang giữ quyền & khớp source)."""
        import os

        cur_proj = getattr(self.project_service, "current_project", None)
        if expected_project_id is not None and getattr(cur_proj, "project_id", None) != expected_project_id:
            return
        if expected_source_path is not None and cur_proj is not None:
            cur_src = getattr(getattr(cur_proj, "source", None), "path", None)
            if cur_src and os.path.normpath(str(cur_src)) != os.path.normpath(str(expected_source_path)):
                return
        coord = getattr(self.ui, "playback_coordinator", None)
        if coord is not None:
            if not coord.is_workspace_mode():
                return
            if not getattr(coord, "is_owner_visible", False):
                return
            if hasattr(coord, "is_review_owner") and coord.is_review_owner():
                return
            if expected_epoch is not None and int(coord.mode_epoch) != int(expected_epoch):
                return
        if bool(getattr(self.ui, "_pending_review_restore", None)):
            return
        if hasattr(self.ui, 'video_player') and self.ui.video_player.player:
            self.ui.video_player.set_position(position_ms)
            self.ui.video_player.position_changed(position_ms) # Ép update frame
