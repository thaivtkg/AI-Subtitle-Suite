"""Helpers for identifying and safely recycling dropped batch SRT companion files."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import sys
from typing import Iterable, Sequence

_FO_DELETE = 0x0003
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400

_AUDIO_EXTS = (".wav", ".mp3")


def _norm_canonical(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _is_within_dir(target_real: str, dir_real: str) -> bool:
    if not dir_real:
        return False
    try:
        return os.path.commonpath([target_real, dir_real]) == dir_real
    except ValueError:
        return False


def _has_protected_ancestor(path: Path) -> bool:
    return any(part.lower() == ".ai-subtitle" for part in path.parts)


def collect_batch_companion_files(
    srt_path: str | Path,
    *,
    include_map: bool = True,
    protected_dirs: Iterable[str | Path] = (),
    protected_files: Iterable[str | Path] = (),
) -> list[Path]:
    """Return strict same-stem batch files in the same folder as *srt_path*.

    Matches only direct children of *srt_path*'s folder sharing the exact stem ``<base>``:
    - ``<base>.srt``
    - ``<base>.wav`` / ``<base>.mp3``
    - ``gap_<base>.wav`` / ``gap_<base>.mp3``
    - ``gap_<base>_@HH-MM-SS-mmm.wav`` / ``.mp3``
    - ``gap_<base>_map.txt`` (when *include_map* is True)

    Never recurses into subdirectories, ignores symlinks, and returns ``[]`` if
    *srt_path* resides in a protected directory (or ``.ai-subtitle``) or shares
    its canonical path / same-folder stem with a protected file.
    """
    if not srt_path:
        return []

    srt = Path(srt_path)
    if srt.suffix.lower() != ".srt":
        return []
    try:
        if srt.is_symlink() or not srt.is_file():
            return []
    except OSError:
        return []

    base = srt.stem
    if not base:
        return []

    parent_dir = srt.parent
    real_srt = _norm_canonical(srt)

    norm_protected_dirs = [
        _norm_canonical(d) for d in protected_dirs if isinstance(d, (str, os.PathLike)) and d
    ]
    if _has_protected_ancestor(srt) or _has_protected_ancestor(Path(real_srt)):
        return []
    if any(_is_within_dir(real_srt, pdir) for pdir in norm_protected_dirs):
        return []

    norm_protected_files: set[str] = set()
    protected_same_dir_stems: set[str] = set()
    norm_parent_dir = _norm_canonical(parent_dir)
    for pf in protected_files:
        if not isinstance(pf, (str, os.PathLike)) or not pf:
            continue
        pf_path = Path(pf)
        norm_pf = _norm_canonical(pf_path)
        norm_protected_files.add(norm_pf)
        if _norm_canonical(pf_path.parent) == norm_parent_dir and pf_path.stem:
            protected_same_dir_stems.add(pf_path.stem.casefold())

    if real_srt in norm_protected_files or base.casefold() in protected_same_dir_stems:
        return []

    exact_names_lower = {
        f"{base}.srt".casefold(),
        *(f"{base}{ext}".casefold() for ext in _AUDIO_EXTS),
        *(f"gap_{base}{ext}".casefold() for ext in _AUDIO_EXTS),
    }
    if include_map:
        exact_names_lower.add(f"gap_{base}_map.txt".casefold())

    single_block_gap_re = re.compile(
        rf"^gap_{re.escape(base)}_@\d{{2}}-\d{{2}}-\d{{2}}-\d{{3}}\.(wav|mp3)$",
        re.IGNORECASE,
    )

    matches: list[Path] = []
    seen_canonical: set[str] = set()

    try:
        entries = list(parent_dir.iterdir())
    except OSError:
        return []

    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
        except OSError:
            continue

        name_lower = entry.name.casefold()
        if name_lower not in exact_names_lower and not single_block_gap_re.match(entry.name):
            continue

        real_entry = _norm_canonical(entry)
        if real_entry in norm_protected_files or real_entry in seen_canonical:
            continue
        if any(_is_within_dir(real_entry, pdir) for pdir in norm_protected_dirs):
            continue

        seen_canonical.add(real_entry)
        matches.append(entry)

    matches.sort(key=lambda p: (0 if p.suffix.lower() == ".srt" else 1, p.name.casefold()))
    return matches


def _build_shfileopstructw_type():
    class _SHFILEOPSTRUCTW(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    return _SHFILEOPSTRUCTW


def _recycle_single_file_windows(path: Path) -> str | None:
    """Move a single file to the Windows Recycle Bin. Returns error string or None."""
    abs_path = os.path.abspath(os.fspath(path))
    shfileop_cls = _build_shfileopstructw_type()
    op = shfileop_cls()
    op.hwnd = None
    op.wFunc = _FO_DELETE
    op.pFrom = abs_path + "\0\0"
    op.pTo = None
    op.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0:
        return f"SHFileOperationW error code {res}"
    if op.fAnyOperationsAborted:
        return "Recycle operation aborted"
    if path.exists():
        return "File still exists after Recycle Bin operation"
    return None


def move_files_to_recycle_bin(
    paths: Sequence[str | Path],
) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Safely move *paths* one-by-one into the Windows Recycle Bin.

    Returns ``(deleted_paths, failed_items)`` where *failed_items* is a list of
    ``(path, reason)`` tuples. Non-existent paths are skipped silently.
    """
    deleted: list[Path] = []
    failed: list[tuple[Path, str]] = []
    seen_canonical: set[str] = set()

    for raw_path in paths:
        if not raw_path:
            continue
        path = Path(raw_path)
        canonical = _norm_canonical(path)
        if canonical in seen_canonical:
            continue
        seen_canonical.add(canonical)

        try:
            if not path.exists():
                continue
        except OSError as exc:
            failed.append((path, str(exc)))
            continue

        if sys.platform != "win32":
            failed.append((path, "Recycle Bin is only supported on Windows"))
            continue

        try:
            err = _recycle_single_file_windows(path)
        except Exception as exc:  # pragma: no cover - defensive guard around Win32 FFI
            err = str(exc)

        if err is None:
            deleted.append(path)
        else:
            failed.append((path, err))

    return deleted, failed
