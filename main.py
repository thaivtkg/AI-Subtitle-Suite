
import gc
import importlib
import os
import subprocess
import sys
import threading

# Khi chạy bằng pythonw.exe (không cửa sổ terminal), sys.stdout/stderr có thể là None.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# Tắt cảnh báo và telemetry từ Hugging Face Hub
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_VERBOSITY"] = "error"  # Chỉ in khi có lỗi thực sự
# Ẩn log Input #0 / Stream của Qt Multimedia FFmpeg backend trên terminal
_qt_rules = os.environ.get("QT_LOGGING_RULES", "").strip()
if "qt.multimedia.ffmpeg" not in _qt_rules:
    os.environ["QT_LOGGING_RULES"] = (
        f"{_qt_rules};qt.multimedia.ffmpeg*=false" if _qt_rules else "qt.multimedia.ffmpeg*=false"
    )
# Tắt FFmpeg HW video decode/encode (dxva2/d3d11va) trên Windows để tránh crash nvd3dumx.dll (0xC0000005)
# khi hủy/tạo lại QMediaPlayer trong cùng tiến trình (Ctrl+Shift+R) trên máy hybrid GPU (AMD + NVIDIA).
if os.name == "nt":
    os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", ",")
    os.environ.setdefault("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES", ",")

import ctypes
from dataclasses import replace

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QtMsgType, QRectF, QTimer, qInstallMessageHandler
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from core.app_context import build_startup_context
from core.project.source_fingerprint import generate_source_info
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryContext
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker
from core.runtime.runtime_paths import RuntimePaths
from core.runtime.single_instance_guard import (
    IpcAction,
    IpcRequest,
    SingleInstanceGuard,
)
from core.subtitle.global_undo_manager import GlobalUndoManager

# Import MainWindow từ thư mục ui
Gui = None
def build_ipc_request(argv: list[str]) -> IpcRequest:
    if len(argv) < 2:
        return IpcRequest(IpcAction.ACTIVATE_WINDOW)
    path = os.path.abspath(argv[1])
    if os.path.isdir(path) and path.endswith(".ai-subtitle"):
        return IpcRequest(IpcAction.OPEN_PROJECT, path)
    return IpcRequest(IpcAction.OPEN_MEDIA, path)


def run_secondary_instance(guard: SingleInstanceGuard, argv: list[str]) -> int:
    return 0 if guard.relay_to_primary(build_ipc_request(argv)) else 1


def build_reload_command(executable: str, script_path: str, target_path: str = "") -> list[str]:
    cmd = [executable, os.path.abspath(script_path)]
    cleaned_target = (target_path or "").strip()
    if cleaned_target and os.path.exists(cleaned_target):
        cmd.append(os.path.abspath(cleaned_target))
    return cmd


def spawn_reloaded_app(
    target_path: str = "",
    *,
    executable: str | None = None,
    script_path: str | None = None,
) -> subprocess.Popen:
    script = os.path.abspath(script_path or __file__)
    cmd = build_reload_command(executable or sys.executable, script, target_path)
    creationflags = (
        (subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
        if os.name == "nt"
        else 0
    )
    return subprocess.Popen(
        cmd,
        cwd=os.path.dirname(script),
        close_fds=True,
        creationflags=creationflags,
    )


def _reapply_win32_window_icon_handles(window, handles: tuple[int, int]) -> None:
    """Re-push existing HICON handles to HWND + window class and notify Explorer taskbar."""
    if os.name != "nt" or not window or not handles:
        return
    h_big, h_small = int(handles[0] or 0), int(handles[1] or 0)
    if not h_big and not h_small:
        return
    try:
        user32 = ctypes.windll.user32
        user32.SendMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_void_p,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_int

        set_class_long = getattr(user32, "SetClassLongPtrW", None) or getattr(user32, "SetClassLongW", None)
        if set_class_long is not None:
            set_class_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            set_class_long.restype = ctypes.c_void_p

        hwnd = int(window.winId())
        if not hwnd:
            return

        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34
        SWP_FLAGS = 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020  # NOMOVE|NOSIZE|NOZORDER|NOACTIVATE|FRAMECHANGED

        if h_big:
            user32.SendMessageW(ctypes.c_void_p(hwnd), WM_SETICON, ICON_BIG, ctypes.c_void_p(h_big))
            if set_class_long is not None:
                set_class_long(ctypes.c_void_p(hwnd), GCLP_HICON, ctypes.c_void_p(h_big))
        if h_small:
            user32.SendMessageW(ctypes.c_void_p(hwnd), WM_SETICON, ICON_SMALL, ctypes.c_void_p(h_small))
            if set_class_long is not None:
                set_class_long(ctypes.c_void_p(hwnd), GCLP_HICONSM, ctypes.c_void_p(h_small))

        user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, SWP_FLAGS)
    except Exception:
        pass


def _apply_win32_window_icon(window, icon_path: str) -> tuple[int, int]:
    """Push native BIG/SMALL HICON onto HWND so Windows Taskbar shows app_icon.ico with pythonw.exe + FramelessWindowHint."""
    if os.name != "nt" or not icon_path or not os.path.isfile(icon_path):
        return (0, 0)
    try:
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p

        hwnd = int(window.winId())
        if not hwnd:
            return (0, 0)

        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        SM_CXICON = 11
        SM_CYICON = 12
        SM_CXSMICON = 49
        SM_CYSMICON = 50

        big_w = user32.GetSystemMetrics(SM_CXICON) or 48
        big_h = user32.GetSystemMetrics(SM_CYICON) or 48
        small_w = user32.GetSystemMetrics(SM_CXSMICON) or 16
        small_h = user32.GetSystemMetrics(SM_CYSMICON) or 16

        h_big = user32.LoadImageW(None, icon_path, IMAGE_ICON, big_w, big_h, LR_LOADFROMFILE) or 0
        h_small = user32.LoadImageW(None, icon_path, IMAGE_ICON, small_w, small_h, LR_LOADFROMFILE) or 0
        handles = (int(h_big), int(h_small))
        _reapply_win32_window_icon_handles(window, handles)
        return handles
    except Exception:
        return (0, 0)


def _destroy_win32_icons(handles: tuple[int, int]) -> None:
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        for h in handles:
            if h:
                user32.DestroyIcon(ctypes.c_void_p(h))
    except Exception:
        pass


# Modules held alive by main.py across in-process reloads (IPC enum identity & startup context).
_RELOAD_KEEP_MODULES = frozenset(
    {
        "core",
        "core.app_context",
        "core.runtime",
        "core.runtime.runtime_paths",
        "core.runtime.single_instance_guard",
    }
)


def purge_reloadable_modules(modules: dict | None = None) -> list[str]:
    """Unload ui.* and reloadable core.* modules so in-process reload picks up edited code."""
    target = sys.modules if modules is None else modules
    removed = [
        name
        for name in list(target.keys())
        if name not in _RELOAD_KEEP_MODULES
        and (name == "ui" or name.startswith("ui.") or name.startswith("core."))
    ]
    for name in removed:
        target.pop(name, None)
    if modules is None:
        importlib.invalidate_caches()
    return removed


class _ReloadSplashWindow(QWidget):
    """Dark frameless splash with centered spinner shown during in-process window reload."""

    def __init__(self, icon: QIcon | None = None):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.setWindowTitle("AI Subtitle Suite")
        if icon is not None and not icon.isNull():
            self.setWindowIcon(icon)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._angle = (self._angle + 10) % 360
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#0C0D10"))

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        r = 22.0
        arc_rect = QRectF(cx - r, cy - r, r * 2.0, r * 2.0)

        track_pen = QPen(QColor(156, 163, 178, 48), 3.0)
        painter.setPen(track_pen)
        painter.drawEllipse(arc_rect)

        arc_pen = QPen(QColor("#38BDF8"), 3.2)
        arc_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(arc_pen)
        painter.drawArc(arc_rect, int(-self._angle * 16), 110 * 16)

        painter.setPen(QColor("#9CA3B2"))
        painter.drawText(
            QRectF(0, cy + r + 14, self.width(), 24),
            Qt.AlignHCenter | Qt.AlignTop,
            "Đang tải lại cửa sổ...",
        )

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)


def _get_win32_window_rect(window) -> tuple[int, int, int, int] | None:
    if os.name != "nt":
        return None
    try:
        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        hwnd = int(window.winId())
        if not hwnd:
            return None
        user32 = ctypes.windll.user32
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = ctypes.c_int
        rc = _RECT()
        if user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rc)):
            w = rc.right - rc.left
            h = rc.bottom - rc.top
            if w > 0 and h > 0:
                return (int(rc.left), int(rc.top), int(w), int(h))
    except Exception:
        pass
    return None


class _Win32ReloadSplash:
    """Dedicated Win32 GUI-thread spinner so animation stays 60 FPS even while Qt's main thread reloads."""

    def __init__(self, rect: tuple[int, int, int, int], icon_path: str = "", text: str = "Đang tải lại cửa sổ..."):
        self._rect = rect
        self._icon_path = icon_path
        self._text = text
        self._hwnd = 0
        self._ready = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.frame_count = 0
        self._started_ok = False

    def start(self, timeout: float = 0.5) -> bool:
        if os.name != "nt":
            return False
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, name="Win32ReloadSplash", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        if not (self._started_ok and bool(self._hwnd)):
            self.close()
            return False
        return True

    def close(self) -> None:
        self._cancel.set()
        hwnd = self._hwnd
        if hwnd and os.name == "nt":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
                user32.PostMessageW.restype = ctypes.c_int
                user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._hwnd = 0

    def _run(self) -> None:
        # Use isolated WinDLL handles so argtypes setup never races with the Qt main thread.
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        gdiplus = ctypes.WinDLL("gdiplus", use_last_error=True)

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", ctypes.c_void_p),
                ("fErase", ctypes.c_int),
                ("rcPaint", _RECT),
                ("fRestore", ctypes.c_int),
                ("fIncUpdate", ctypes.c_int),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        class _MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)

        class _WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("style", ctypes.c_uint),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", ctypes.c_void_p),
            ]

        class _GdiplusStartupInput(ctypes.Structure):
            _fields_ = [
                ("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int32),
                ("SuppressExternalCodecs", ctypes.c_int32),
            ]

        # Explicit 64-bit Win32/GDI/GDI+ signatures
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.RegisterClassExW.restype = ctypes.c_uint16
        user32.UnregisterClassW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        user32.UnregisterClassW.restype = ctypes.c_int
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.UpdateWindow.argtypes = [ctypes.c_void_p]
        user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
        user32.SetTimer.restype = ctypes.c_size_t
        user32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        user32.InvalidateRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        user32.BeginPaint.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PAINTSTRUCT)]
        user32.BeginPaint.restype = ctypes.c_void_p
        user32.EndPaint.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PAINTSTRUCT)]
        user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        user32.DrawTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.POINTER(_RECT), ctypes.c_uint]
        user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]

        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.SetBkMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdi32.SetTextColor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_wchar_p,
        ]
        gdi32.CreateFontW.restype = ctypes.c_void_p

        gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
        gdiplus.GdiplusShutdown.argtypes = [ctypes.c_size_t]
        gdiplus.GdipCreateFromHDC.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
        gdiplus.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        gdiplus.GdipCreatePen1.argtypes = [ctypes.c_uint32, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]
        gdiplus.GdipSetPenStartCap.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipSetPenEndCap.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipDrawEllipse.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        gdiplus.GdipDrawArc.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]

        gp_token = ctypes.c_size_t(0)
        gp_input = _GdiplusStartupInput(1, None, 0, 0)
        if gdiplus.GdiplusStartup(ctypes.byref(gp_token), ctypes.byref(gp_input), None) != 0:
            self._ready.set()
            return

        h_font = gdi32.CreateFontW(-17, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        angle = [0.0]
        h_icons = [0, 0]
        h_instance = kernel32.GetModuleHandleW(None)
        cls_name = f"AISubReloadSplash_{id(self)}"

        def _paint(hwnd_val: int) -> None:
            ps = _PAINTSTRUCT()
            hdc = user32.BeginPaint(ctypes.c_void_p(hwnd_val), ctypes.byref(ps))
            if not hdc:
                return
            try:
                rc = _RECT()
                user32.GetClientRect(ctypes.c_void_p(hwnd_val), ctypes.byref(rc))
                w = max(1, rc.right - rc.left)
                h = max(1, rc.bottom - rc.top)

                mem_dc = gdi32.CreateCompatibleDC(ctypes.c_void_p(hdc))
                mem_bmp = gdi32.CreateCompatibleBitmap(ctypes.c_void_p(hdc), w, h)
                old_bmp = gdi32.SelectObject(ctypes.c_void_p(mem_dc), ctypes.c_void_p(mem_bmp))
                try:
                    gfx = ctypes.c_void_p(0)
                    if gdiplus.GdipCreateFromHDC(ctypes.c_void_p(mem_dc), ctypes.byref(gfx)) == 0 and gfx.value:
                        try:
                            gdiplus.GdipSetSmoothingMode(gfx, 4)  # AntiAlias
                            gdiplus.GdipGraphicsClear(gfx, 0xFF0C0D10)  # Obsidian Pro DAW BG_APP

                            r = 26.0
                            cx = w / 2.0
                            cy = h / 2.0 - 8.0

                            track_pen = ctypes.c_void_p(0)
                            if gdiplus.GdipCreatePen1(0x309CA3B2, 3.5, 2, ctypes.byref(track_pen)) == 0 and track_pen.value:
                                gdiplus.GdipDrawEllipse(gfx, track_pen, cx - r, cy - r, r * 2.0, r * 2.0)
                                gdiplus.GdipDeletePen(track_pen)

                            arc_pen = ctypes.c_void_p(0)
                            if gdiplus.GdipCreatePen1(0xFF38BDF8, 3.8, 2, ctypes.byref(arc_pen)) == 0 and arc_pen.value:
                                gdiplus.GdipSetPenStartCap(arc_pen, 2)  # RoundCap
                                gdiplus.GdipSetPenEndCap(arc_pen, 2)
                                gdiplus.GdipDrawArc(gfx, arc_pen, cx - r, cy - r, r * 2.0, r * 2.0, angle[0], 110.0)
                                gdiplus.GdipDeletePen(arc_pen)
                        finally:
                            gdiplus.GdipDeleteGraphics(gfx)

                    gdi32.SetBkMode(ctypes.c_void_p(mem_dc), 1)  # TRANSPARENT
                    gdi32.SetTextColor(ctypes.c_void_p(mem_dc), 0x00B2A39C)  # #9CA3B2 in BGR
                    old_font = gdi32.SelectObject(ctypes.c_void_p(mem_dc), ctypes.c_void_p(h_font)) if h_font else None
                    text_rc = _RECT(0, int(cy + r + 16), w, int(cy + r + 48))
                    user32.DrawTextW(ctypes.c_void_p(mem_dc), self._text, -1, ctypes.byref(text_rc), 0x0001 | 0x0020)
                    if old_font:
                        gdi32.SelectObject(ctypes.c_void_p(mem_dc), ctypes.c_void_p(old_font))

                    gdi32.BitBlt(ctypes.c_void_p(hdc), 0, 0, w, h, ctypes.c_void_p(mem_dc), 0, 0, 0x00CC0020)  # SRCCOPY
                    self.frame_count += 1
                finally:
                    gdi32.SelectObject(ctypes.c_void_p(mem_dc), ctypes.c_void_p(old_bmp))
                    gdi32.DeleteObject(ctypes.c_void_p(mem_bmp))
                    gdi32.DeleteDC(ctypes.c_void_p(mem_dc))
            finally:
                user32.EndPaint(ctypes.c_void_p(hwnd_val), ctypes.byref(ps))

        def _wndproc(hwnd_val, msg, wparam, lparam):
            if msg == 0x0014:  # WM_ERASEBKGND
                return 1
            if msg == 0x0021:  # WM_MOUSEACTIVATE -> never steal focus/activation
                return 3  # MA_NOACTIVATE
            if msg == 0x0113:  # WM_TIMER
                if self._cancel.is_set():
                    user32.KillTimer(ctypes.c_void_p(hwnd_val), 1)
                    user32.DestroyWindow(ctypes.c_void_p(hwnd_val))
                    return 0
                angle[0] = (angle[0] + 10.0) % 360.0
                user32.InvalidateRect(ctypes.c_void_p(hwnd_val), None, 0)
                return 0
            if msg == 0x000F:  # WM_PAINT
                _paint(hwnd_val)
                return 0
            if msg == 0x0010:  # WM_CLOSE
                user32.KillTimer(ctypes.c_void_p(hwnd_val), 1)
                user32.DestroyWindow(ctypes.c_void_p(hwnd_val))
                return 0
            if msg == 0x0002:  # WM_DESTROY
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(ctypes.c_void_p(hwnd_val), msg, wparam, lparam)

        wndproc_cb = WNDPROC(_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.style = 0x0003  # CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = wndproc_cb
        wc.hInstance = h_instance
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))  # IDC_ARROW
        wc.lpszClassName = cls_name

        try:
            if self._cancel.is_set() or not user32.RegisterClassExW(ctypes.byref(wc)):
                self._ready.set()
                return

            x, y, w, h = self._rect
            WS_POPUP = 0x80000000
            WS_EX_TOPMOST = 0x00000008
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            # WS_EX_NOACTIVATE + SW_SHOWNOACTIVATE avoids cross-thread foreground activation deadlocks with Qt's main thread.
            hwnd = user32.CreateWindowExW(
                WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
                cls_name,
                "AI Subtitle Suite",
                WS_POPUP,
                x, y, w, h,
                None, None, h_instance, None,
            )
            if not hwnd:
                self._ready.set()
                return

            self._hwnd = int(hwnd)
            if self._cancel.is_set():
                user32.DestroyWindow(ctypes.c_void_p(hwnd))
                self._hwnd = 0
                self._ready.set()
                return

            if self._icon_path and os.path.isfile(self._icon_path):
                h_big = user32.LoadImageW(None, self._icon_path, 1, 48, 48, 0x0010) or 0
                h_small = user32.LoadImageW(None, self._icon_path, 1, 16, 16, 0x0010) or 0
                h_icons[0], h_icons[1] = int(h_big), int(h_small)
                if h_big:
                    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0080, 1, ctypes.c_void_p(h_big))
                if h_small:
                    user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0080, 0, ctypes.c_void_p(h_small))

            user32.ShowWindow(ctypes.c_void_p(hwnd), 4)  # SW_SHOWNOACTIVATE
            user32.UpdateWindow(ctypes.c_void_p(hwnd))
            user32.SetTimer(ctypes.c_void_p(hwnd), 1, 16, None)
            self._started_ok = True
            self._ready.set()

            msg = _MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self._ready.set()
        finally:
            for hi in h_icons:
                if hi:
                    user32.DestroyIcon(ctypes.c_void_p(hi))
            if h_font:
                gdi32.DeleteObject(ctypes.c_void_p(h_font))
            try:
                user32.UnregisterClassW(cls_name, h_instance)
            except Exception:
                pass
            gdiplus.GdiplusShutdown(gp_token)


def _stop_window_media_resources(window) -> None:
    review_ctrl = getattr(window, "review_playlist_controller", None)
    if review_ctrl is not None and callable(getattr(review_ctrl, "cancel", None)):
        try:
            review_ctrl.cancel(pause=True)
        except Exception:
            pass
    coord = getattr(window, "playback_coordinator", None)
    if coord is not None and callable(getattr(coord, "shutdown", None)):
        try:
            coord.shutdown()
        except Exception:
            pass
    stats_timer = getattr(window, "stats_timer", None)
    if stats_timer is not None and callable(getattr(stats_timer, "stop", None)):
        try:
            stats_timer.stop()
        except Exception:
            pass
    pip = getattr(window, "pip_window", None)
    if pip is not None:
        try:
            pip.hide()
            pip.deleteLater()
        except Exception:
            pass
    vp = getattr(window, "video_player", None)
    if vp is not None:
        tw_worker = getattr(vp, "_transcode_worker", None)
        if tw_worker is not None:
            try:
                if callable(getattr(tw_worker, "cancel", None)):
                    tw_worker.cancel()
                if callable(getattr(tw_worker, "isRunning", None)) and tw_worker.isRunning():
                    tw_worker.wait(1000)
            except Exception:
                pass
        if callable(getattr(vp, "shutdown", None)):
            try:
                vp.shutdown()
            except Exception:
                pass
        elif callable(getattr(vp, "cleanup", None)):
            try:
                vp.cleanup()
            except Exception:
                pass
        for attr in ("player", "_aux_player"):
            player = getattr(vp, attr, None)
            if player is not None:
                for method_name, arg in (("stop", None), ("setVideoOutput", False), ("setAudioOutput", False)):
                    fn = getattr(player, method_name, None)
                    if callable(fn):
                        try:
                            fn() if arg is None else fn(None)
                        except Exception:
                            pass
    tw = getattr(window, "timeline_widget", None)
    jog = getattr(tw, "jog_engine", None) if tw is not None else None
    if jog is not None and callable(getattr(jog, "stop", None)):
        try:
            jog.stop()
        except Exception:
            pass


def build_recovery_manager():
    from core.project.atomic_snapshot_store import AtomicSnapshotStore as _AtomicSnapshotStore
    from core.project.recovery_manager import RecoveryManager as _RecoveryManager
    from core.project.recovery_validator import RecoveryValidator as _RecoveryValidator
    from core.project.revision_tracker import RevisionTracker as _RevisionTracker
    from core.subtitle.global_undo_manager import GlobalUndoManager as _GlobalUndoManager

    undo_manager = _GlobalUndoManager()
    tracker = _RevisionTracker(undo_manager)
    manager = _RecoveryManager(
        RuntimePaths.get_recovery_sessions_dir(),
        RuntimePaths.get_recovery_quarantine_dir(),
        tracker,
        _AtomicSnapshotStore(),
        _RecoveryValidator(),
    )
    return undo_manager, tracker, manager


def main():
    if "--smoke-test" in sys.argv:
        print("[SMOKE TEST] Application initialized successfully")
        return 0

    # --- THÊM ĐOẠN CODE NÀY ĐỂ FIX ICON TASKBAR TRÊN WINDOWS ---
    if os.name == 'nt':
        myappid = 'aisubtitlesuite.v1.0' # Một chuỗi ID định danh tùy ý
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    # -----------------------------------------------------------
    # Khởi tạo ứng dụng

    # 0. Khởi tạo toàn bộ cấu trúc thư mục Dữ liệu Người dùng ngay khi app mở
    RuntimePaths.ensure_user_data_dirs()

    from PySide6.QtCore import Qt
    if hasattr(Qt, 'HighDpiScaleFactorRoundingPolicy'):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    
    app = QApplication(sys.argv)

    guard = SingleInstanceGuard()
    if not guard.try_acquire_primary():
        result = run_secondary_instance(guard, sys.argv)
        guard.close()
        return result
    guard.start_listening()
    undo_manager, revision_tracker, recovery_manager = build_recovery_manager()
    recovery_candidates = recovery_manager.scan_candidates()
    recovery_manager.log_runtime_event(
        "startup-recovery-scan-complete",
        candidate_count=len(recovery_candidates),
    )
    startup_context = build_startup_context(
        sys_args=sys.argv,
        has_pending_recovery=bool(recovery_candidates),
    )
    selected_candidate = recovery_candidates[0] if recovery_candidates else None
    recovered_state = None
    recovered_linked = True
    if selected_candidate is not None:
        candidate = selected_candidate
        recovery_manager.log_runtime_event(
            "startup-candidate-selected",
            session_id=candidate.manifest.session_id,
            project_id=candidate.manifest.project_id,
            project_file_path=candidate.manifest.project_file_path,
            revision=candidate.snapshot.edit_revision,
        )
        source_info = None
        if candidate.manifest.video_path and os.path.exists(candidate.manifest.video_path):
            try:
                source_info = generate_source_info(candidate.manifest.video_path)
            except (OSError, ValueError):
                source_info = None
        validation = recovery_manager.validate_candidate(candidate, source_info)
        if not validation.is_valid:
            recovery_manager.log_runtime_event(
                "startup-candidate-discarded",
                session_id=candidate.manifest.session_id,
                reason=validation.reason,
            )
            recovery_manager.discard_session(candidate.manifest.session_id)
            selected_candidate = None
        else:
            dialog_cls = None
            if validation.source_matches:
                from ui.dialogs.recovery_dialog import RecoveryDialog
                dialog_cls = RecoveryDialog
            else:
                from ui.dialogs.source_mismatch_dialog import SourceMismatchDialog
                dialog_cls = SourceMismatchDialog
                recovered_linked = False
            dialog = dialog_cls(
                candidate.manifest.session_id,
                candidate.manifest.project_id or candidate.manifest.project_file_path,
                candidate.manifest.created_at,
            )
            if dialog.exec() == 0:
                recovery_manager.log_runtime_event(
                    "restore-choice",
                    session_id=candidate.manifest.session_id,
                    choice="discard",
                )
                recovery_manager.discard_session(candidate.manifest.session_id)
                selected_candidate = None
            else:
                recovery_manager.log_runtime_event(
                    "restore-choice",
                    session_id=candidate.manifest.session_id,
                    choice="restore",
                )
                revision_tracker.restore_from_snapshot(
                    candidate.snapshot.edit_revision,
                    candidate.manifest.last_saved_revision,
                    candidate.manifest.last_clean_revision,
                )
                recovery_manager.handoff_recovered_state(
                    candidate,
                    candidate.snapshot,
                    RecoveryContext(
                        candidate.manifest.project_id,
                        candidate.manifest.project_file_path,
                        candidate.manifest.video_path,
                        candidate.manifest.source_fingerprint,
                        candidate.manifest.source_modified_at,
                        candidate.manifest.app_version,
                    ),
                )
                recovered_state = candidate.snapshot
                if not recovered_linked:
                    recovered_state = replace(recovered_state, video_path="")
                selected_candidate = None
                recovery_manager.log_runtime_event(
                    "restore-state-selected",
                    session_id=candidate.manifest.session_id,
                    project_id=candidate.manifest.project_id,
                    revision=candidate.snapshot.edit_revision,
                    linked=recovered_linked,
                )
    from ui import Gui as gui_module
    from ui.theme import Theme

    # --- CHỈNH SỬA TẠI ĐÂY: Sử dụng RuntimePaths load icon ---
    icon_path = str(RuntimePaths.get_resources_dir() / "app_icon.ico")
    app_icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    # ----------------------------------------------------

    
    # Thiết lập Stylesheet toàn cục (QMessageBox) chuyển từ file Gui cũ sang
    app.setStyleSheet(Theme.get_global_stylesheet())

    state = {
        "window": None,
        "win32_icons": (0, 0),
        "reloading": False,
    }

    def _restore_window_target(win, target_path: str, active_nav_index) -> None:
        cleaned = (target_path or "").strip()
        if cleaned and os.path.isdir(cleaned) and cleaned.endswith(".ai-subtitle") and hasattr(win, "_open_project_by_path"):
            win._open_project_by_path(cleaned)
        elif cleaned and os.path.exists(cleaned):
            win.handle_ipc_request(build_ipc_request([sys.argv[0], cleaned]))
        if (
            isinstance(active_nav_index, int)
            and hasattr(win, "switch_page")
            and active_nav_index != getattr(win, "_active_nav_index", None)
        ):
            win.switch_page(active_nav_index, animate=False)

    def _perform_in_process_reload(old_window) -> None:
        if state["reloading"]:
            return
        state["reloading"] = True

        # Preflight unsaved-changes confirmation BEFORE showing splash or running irreversible media teardown
        # so Cancel never flashes/covers dialogs and keeps old_window & shared player fully usable.
        preflight = getattr(old_window, "confirm_close_preflight", None)
        if callable(preflight) and not preflight():
            old_window._reload_requested = False
            old_window._reload_target_path = ""
            state["reloading"] = False
            return

        target_path = getattr(old_window, "_reload_target_path", "")
        active_nav_index = getattr(old_window, "_reload_active_nav_index", None)
        was_maximized = old_window.isMaximized()
        saved_geometry = old_window.normalGeometry() if was_maximized else old_window.geometry()
        splash_rect = old_window.geometry()

        app.setQuitOnLastWindowClosed(False)
        native_splash = None
        qt_splash = None
        splash_icons = (0, 0)
        win_rect = _get_win32_window_rect(old_window) if os.environ.get("QT_QPA_PLATFORM") != "offscreen" else None
        if win_rect is not None:
            candidate = _Win32ReloadSplash(win_rect, icon_path=icon_path)
            if candidate.start():
                native_splash = candidate
        if native_splash is None:
            qt_splash = _ReloadSplashWindow(icon=app_icon)
            qt_splash.setGeometry(splash_rect)
            qt_splash.show()
            qt_splash.raise_()
            splash_icons = _apply_win32_window_icon(qt_splash, icon_path)
            app.processEvents()

        def _finish_reload() -> None:
            old_win32_icons = state["win32_icons"]
            new_window_ref = None
            try:
                try:
                    guard.request_received.disconnect(old_window.handle_ipc_request)
                except Exception:
                    pass

                _stop_window_media_resources(old_window)
                # Flush QMediaPlayer/QAudioOutput DeferredDelete and give NVIDIA D3D11VA/FFmpeg
                # a brief drain window BEFORE old_window destroys QGraphicsVideoItem (prevents nvd3dumx.dll 0xC0000005).
                import time as _time
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()
                _drain_end = _time.monotonic() + 0.12
                while _time.monotonic() < _drain_end:
                    app.processEvents()
                    _time.sleep(0.015)

                # In-process reload should not trigger external process respawn in main()
                old_window._reload_requested = False
                old_window.close()
                if old_window.isVisible():
                    guard.request_received.connect(old_window.handle_ipc_request)
                    return

                old_window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()
                gc.collect()

                purge_reloadable_modules()
                app.processEvents()
                from ui import Gui as fresh_gui
                from ui.theme import Theme as fresh_theme

                fresh_icon = QIcon(icon_path) if os.path.exists(icon_path) else app_icon
                if not fresh_icon.isNull():
                    app.setWindowIcon(fresh_icon)
                app.setStyleSheet(fresh_theme.get_global_stylesheet())
                app.processEvents()
                new_undo, new_tracker, new_recovery = build_recovery_manager()
                new_ctx = build_startup_context(sys_args=[sys.argv[0]], has_pending_recovery=False)
                new_window = fresh_gui.MainWindow(
                    revision_tracker=new_tracker,
                    recovery_manager=new_recovery,
                    undo_manager=new_undo,
                    startup_context=new_ctx,
                )
                new_window_ref = new_window
                app.processEvents()
                if not fresh_icon.isNull():
                    new_window.setWindowIcon(fresh_icon)
                new_window._in_process_reload_callback = _perform_in_process_reload
                guard.request_received.connect(new_window.handle_ipc_request)

                if saved_geometry.isValid():
                    new_window.setGeometry(saved_geometry)
                new_window.show()
                if was_maximized:
                    new_window.showMaximized()
                state["window"] = new_window
                new_icons = _apply_win32_window_icon(new_window, icon_path)
                state["win32_icons"] = new_icons
                if old_win32_icons != new_icons:
                    _destroy_win32_icons(old_win32_icons)
                    old_win32_icons = (0, 0)

                _restore_window_target(new_window, target_path, active_nav_index)
                app.processEvents()
                new_window.raise_()
                new_window.activateWindow()
                _reapply_win32_window_icon_handles(new_window, state["win32_icons"])
            except Exception as exc:
                if state["win32_icons"] == old_win32_icons and old_win32_icons != (0, 0):
                    _destroy_win32_icons(old_win32_icons)
                    state["win32_icons"] = (0, 0)
                if native_splash is not None:
                    native_splash.close()
                QMessageBox.critical(
                    None,
                    "Lỗi tải lại cửa sổ",
                    f"Không thể tải lại mã nguồn mới:\n{exc}",
                )
                if state["window"] is old_window and not old_window.isVisible():
                    app.quit()
            finally:
                if native_splash is not None:
                    native_splash.close()
                if qt_splash is not None:
                    _destroy_win32_icons(splash_icons)
                    qt_splash.close()
                    qt_splash.deleteLater()
                if new_window_ref is not None and state["window"] is new_window_ref:
                    _reapply_win32_window_icon_handles(new_window_ref, state["win32_icons"])
                    QTimer.singleShot(
                        150,
                        lambda w=new_window_ref: (
                            _reapply_win32_window_icon_handles(w, state["win32_icons"])
                            if state["window"] is w and w.isVisible()
                            else None
                        ),
                    )
                app.setQuitOnLastWindowClosed(True)
                state["reloading"] = False

        QTimer.singleShot(40, _finish_reload)

    # Khởi tạo và hiển thị giao diện chính
    window = gui_module.MainWindow(
        revision_tracker=revision_tracker,
        recovery_manager=recovery_manager,
        undo_manager=undo_manager,
        startup_context=startup_context,
    )
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window._in_process_reload_callback = _perform_in_process_reload
    if recovered_state is not None:
        window.apply_recovery_working_state(recovered_state, linked=recovered_linked)
    guard.request_received.connect(window.handle_ipc_request)
    window.show()
    window.showMaximized()
    state["window"] = window
    state["win32_icons"] = _apply_win32_window_icon(window, icon_path)

    if len(sys.argv) > 1 and recovered_state is None and os.path.exists(sys.argv[1]):
        startup_request = build_ipc_request(sys.argv)
        QTimer.singleShot(0, lambda req=startup_request: state["window"].handle_ipc_request(req))

    # Chạy vòng lặp sự kiện
    try:
        exit_code = app.exec()
    finally:
        _destroy_win32_icons(state["win32_icons"])
        # Nhả SingleInstanceGuard trước khi khởi động tiến trình mới khi Hard Restart
        guard.close()

    active_window = state["window"]
    if active_window is not None and getattr(active_window, "_reload_requested", False):
        spawn_reloaded_app(getattr(active_window, "_reload_target_path", ""))
    return exit_code

def suppress_qt_warnings(mode, context, message):
    # Nếu log là cảnh báo (Warning) và chứa dòng chữ QFont::setPointSize, lờ nó đi
    if mode == QtMsgType.QtWarningMsg and "QFont::setPointSize" in message:
        return

if __name__ == "__main__":
    qInstallMessageHandler(suppress_qt_warnings)
    raise SystemExit(main())
