"""Virtual Preview Playlist model & bidirectional Preview <-> Source time mapping.

Pure Python (no Qt dependency). Uses half-open intervals [start, end).
Never renders intermediate MP4/audio files or mutates subtitle timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class PreviewBlock:
    """One contiguous source-time slice inside a virtual preview playlist."""

    block_index: int
    source_start_ms: int
    source_end_ms: int
    preview_start_ms: int
    selected_ids: tuple[str, ...] = ()
    context_ids: tuple[str, ...] = ()
    core_start_ms: Optional[int] = None
    core_end_ms: Optional[int] = None
    boundary_warning_ids: tuple[str, ...] = ()

    @property
    def duration_ms(self) -> int:
        return max(0, int(self.source_end_ms) - int(self.source_start_ms))

    @property
    def preview_end_ms(self) -> int:
        return int(self.preview_start_ms) + self.duration_ms

    def contains_source(self, source_ms: int, *, include_end: bool = False) -> bool:
        s = int(source_ms)
        if include_end:
            return self.source_start_ms <= s <= self.source_end_ms
        return self.source_start_ms <= s < self.source_end_ms

    def contains_preview(self, preview_ms: int, *, include_end: bool = False) -> bool:
        p = int(preview_ms)
        if include_end:
            return self.preview_start_ms <= p <= self.preview_end_ms
        return self.preview_start_ms <= p < self.preview_end_ms


@dataclass(frozen=True)
class VirtualPreviewPlaylist:
    """Ordered sequence of PreviewBlocks defining a virtual preview timeline."""

    blocks: tuple[PreviewBlock, ...]
    mode: str = "selected"  # "selected" (Mode A) | "timeline_audit" (Mode B)
    source_duration_ms: int = 0
    turn_index: int = 0
    total_turns: int = 1
    core_start_ms: Optional[int] = None
    core_end_ms: Optional[int] = None

    @property
    def total_preview_ms(self) -> int:
        if not self.blocks:
            return 0
        return self.blocks[-1].preview_end_ms

    @property
    def is_empty(self) -> bool:
        return len(self.blocks) == 0 or self.total_preview_ms <= 0

    def get_block(self, block_index: int) -> Optional[PreviewBlock]:
        if 0 <= int(block_index) < len(self.blocks):
            return self.blocks[int(block_index)]
        return None

    def preview_to_source(self, preview_ms: int) -> Optional[tuple[int, PreviewBlock]]:
        """Map Preview Time -> (Source Time, PreviewBlock).

        Half-open [preview_start, preview_end) for non-last blocks so a shared
        boundary belongs to the NEXT block. The terminal total_preview_ms maps
        cleanly to the end of the last block without IndexError.
        """
        if not self.blocks:
            return None
        p = int(preview_ms)
        if p < 0:
            p = 0
        total = self.total_preview_ms
        if p >= total:
            last = self.blocks[-1]
            return (last.source_end_ms, last)

        # Binary search over monotonically increasing preview_start_ms
        lo, hi = 0, len(self.blocks) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            blk = self.blocks[mid]
            if p < blk.preview_start_ms:
                hi = mid - 1
            elif p >= blk.preview_end_ms:
                lo = mid + 1
            else:
                src = blk.source_start_ms + (p - blk.preview_start_ms)
                return (src, blk)
        last = self.blocks[-1]
        return (last.source_end_ms, last)

    def source_to_preview(
        self,
        source_ms: int,
        *,
        preferred_block_index: Optional[int] = None,
        include_end: bool = True,
    ) -> Optional[tuple[int, PreviewBlock]]:
        """Map Source Time -> (Preview Time, PreviewBlock) ONLY when inside a block.

        Outside all blocks returns None (never auto-jumps to another block).
        """
        if not self.blocks:
            return None
        s = int(source_ms)
        if preferred_block_index is not None:
            pref = self.get_block(preferred_block_index)
            if pref is not None:
                if pref.contains_source(s, include_end=False):
                    return (pref.preview_start_ms + (s - pref.source_start_ms), pref)
                if include_end and s == pref.source_end_ms:
                    nxt = self.get_block(pref.block_index + 1)
                    # Shared boundary between contiguous blocks belongs to the NEXT block
                    if nxt is None or nxt.source_start_ms != pref.source_end_ms:
                        return (pref.preview_end_ms, pref)

        # First pass: strict half-open [source_start, source_end)
        for blk in self.blocks:
            if blk.contains_source(s, include_end=False):
                return (blk.preview_start_ms + (s - blk.source_start_ms), blk)

        # Second pass: terminal / exact end boundary if requested
        if include_end:
            for blk in self.blocks:
                if s == blk.source_end_ms:
                    return (blk.preview_end_ms, blk)
        return None

    def discontinuity_points_ms(self) -> list[int]:
        """Preview timestamps where a non-contiguous source jump occurs."""
        jumps: list[int] = []
        for idx in range(len(self.blocks) - 1):
            cur = self.blocks[idx]
            nxt = self.blocks[idx + 1]
            if cur.source_end_ms != nxt.source_start_ms:
                jumps.append(cur.preview_end_ms)
        return jumps

    def has_discontinuity_between_preview(self, preview_a: int, preview_b: int) -> bool:
        """Return True if [min(a,b), max(a,b)] crosses any source jump point."""
        lo, hi = (int(preview_a), int(preview_b)) if preview_a <= preview_b else (int(preview_b), int(preview_a))
        for jump_ms in self.discontinuity_points_ms():
            if lo < jump_ms < hi:
                return True
        return False

    def validate_source_range_single_block(self, source_start_ms: int, source_end_ms: int) -> bool:
        """Return True iff [source_start_ms, source_end_ms] lies inside one contiguous block
        (or across contiguous adjacent blocks with no jump) and is valid (start < end).
        """
        s, e = int(source_start_ms), int(source_end_ms)
        if s < 0 or e <= s or not self.blocks:
            return False
        span_s = self.blocks[0].source_start_ms
        span_e = self.blocks[0].source_end_ms
        for blk in self.blocks[1:]:
            if blk.source_start_ms == span_e:
                span_e = blk.source_end_ms
            else:
                if span_s <= s and e <= span_e:
                    return True
                span_s, span_e = blk.source_start_ms, blk.source_end_ms
        return span_s <= s and e <= span_e

    def find_nearest_block_for_source(self, source_ms: int) -> Optional[PreviewBlock]:
        """Find nearest block (for paused recovery suggestion, never auto-jump)."""
        if not self.blocks:
            return None
        s = int(source_ms)
        best_blk = self.blocks[0]
        best_dist = min(abs(s - best_blk.source_start_ms), abs(s - best_blk.source_end_ms))
        if best_blk.source_start_ms <= s <= best_blk.source_end_ms:
            return best_blk
        for blk in self.blocks[1:]:
            if blk.source_start_ms <= s <= blk.source_end_ms:
                return blk
            dist = min(abs(s - blk.source_start_ms), abs(s - blk.source_end_ms))
            if dist < best_dist:
                best_dist = dist
                best_blk = blk
        return best_blk


def build_playlist_from_blocks(
    raw_blocks: Iterable[dict],
    *,
    mode: str = "selected",
    source_duration_ms: int = 0,
    turn_index: int = 0,
    total_turns: int = 1,
    core_start_ms: Optional[int] = None,
    core_end_ms: Optional[int] = None,
) -> VirtualPreviewPlaylist:
    """Construct an immutable VirtualPreviewPlaylist with cumulative preview offsets."""
    blocks: list[PreviewBlock] = []
    preview_cursor = 0
    for item in raw_blocks:
        s = max(0, int(item["source_start_ms"]))
        e = max(s, int(item["source_end_ms"]))
        if e <= s:
            continue
        blk = PreviewBlock(
            block_index=len(blocks),
            source_start_ms=s,
            source_end_ms=e,
            preview_start_ms=preview_cursor,
            selected_ids=tuple(str(x) for x in item.get("selected_ids", ())),
            context_ids=tuple(str(x) for x in item.get("context_ids", ())),
            core_start_ms=item.get("core_start_ms"),
            core_end_ms=item.get("core_end_ms"),
            boundary_warning_ids=tuple(str(x) for x in item.get("boundary_warning_ids", ())),
        )
        blocks.append(blk)
        preview_cursor += blk.duration_ms
    return VirtualPreviewPlaylist(
        blocks=tuple(blocks),
        mode=mode,
        source_duration_ms=max(0, int(source_duration_ms or 0)),
        turn_index=int(turn_index),
        total_turns=max(1, int(total_turns)),
        core_start_ms=core_start_ms,
        core_end_ms=core_end_ms,
    )
