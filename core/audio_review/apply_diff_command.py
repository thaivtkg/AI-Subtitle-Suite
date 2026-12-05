"""Single atomic GlobalUndoManager command for applying AudioReviewPage diffs."""

from __future__ import annotations

import copy

from core.subtitle.base_command import SubtitleCommand


class ApplyAudioReviewDiffCommand(SubtitleCommand):
    """Apply batch timing/text refinements in one atomic Ctrl+Z / Ctrl+Y undo step."""

    def __init__(self, before_segments: list[dict], after_segments: list[dict], data_provider: list[dict]):
        super().__init__("Áp dụng tinh chỉnh Kiểm âm", data_provider)
        self.before_state = copy.deepcopy(before_segments)
        self.after_state = copy.deepcopy(after_segments)

    def undo(self):
        if self.data_provider is not None:
            self.data_provider.clear()
            self.data_provider.extend(copy.deepcopy(self.before_state))

    def redo(self):
        if self.data_provider is not None:
            self.data_provider.clear()
            self.data_provider.extend(copy.deepcopy(self.after_state))
