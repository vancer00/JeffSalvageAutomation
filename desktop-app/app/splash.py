"""Zero-dependency pure Win32 (ctypes) startup splash modal for JeffAutomation (#73).

Uses only Python stdlib + built-in Windows DLLs (user32, gdi32, comctl32, shell32, kernel32)
so the modal appears before any third-party package (httpx, uvicorn, webview, PIL, numpy) is
imported and adds 0 KB of extra DLLs to the PyInstaller bundle.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from pathlib import Path
from typing import Any

SPLASH_WINDOW_CLASS = "JeffAutomationSplashClass"
SPLASH_WINDOW_TITLE = "JeffAutomation"

# Win32 constants
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
CS_DROPSHADOW = 0x00020000

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_USER = 0x0400
WM_APP = 0x8000

WM_SPLASH_DUPLICATE_LAUNCH = WM_APP + 101
WM_SPLASH_UPDATE_STATUS = WM_APP + 102
WM_SPLASH_CLOSE = WM_APP + 103

SW_SHOW = 5
DI_NORMAL = 0x0003
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
IDI_APPLICATION = 32512

ICC_PROGRESS_CLASS = 0x00000020
PBS_MARQUEE = 0x08
PBM_SETMARQUEE = WM_USER + 10

DT_LEFT = 0x0000
DT_SINGLELINE = 0x0020
DT_VCENTER = 0x0004
DT_END_ELLIPSIS = 0x8000
TRANSPARENT_BK = 1
PS_SOLID = 0
NULL_BRUSH = 5

DEFAULT_CHARSET = 1
FW_NORMAL = 400
FW_SEMIBOLD = 600
CLEARTYPE_QUALITY = 5
LOGPIXELSY = 90
MONITOR_DEFAULTTONEAREST = 2
SM_CXSCREEN = 0
SM_CYSCREEN = 1

SPLASH_TIMER_FAILSAFE_ID = 1
DEFAULT_FAILSAFE_MS = 120_000

# Palette matching React UI (#f8fafc surface, #173776 navy brand, #cbd5e1 border)
COLOR_BG = 0x00FCFAF8        # BGR for #f8fafc
COLOR_ACCENT = 0x00763717    # BGR for #173776
COLOR_BORDER = 0x00E1D5CB    # BGR for #cbd5e1
COLOR_TITLE = 0x003B291E     # BGR for #1e293b
COLOR_STATUS = 0x00695547    # BGR for #475569


def _resolve_splash_icon_path() -> Path | None:
    """Locate bundled app-icon.ico without importing PIL or app.tray."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "app-icon.ico")
    candidates.append(Path(__file__).resolve().parent.parent.parent / "assets" / "app-icon.ico")
    for path in candidates:
        if path.is_file():
            return path
    return None


def allow_set_foreground_window() -> bool:
    """Allow the existing instance to bring its window to front on Windows."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.AllowSetForegroundWindow.argtypes = [ctypes.c_uint32]
        user32.AllowSetForegroundWindow.restype = ctypes.c_bool
        return bool(user32.AllowSetForegroundWindow(0xFFFFFFFF))  # ASFW_ANY
    except Exception:
        return False


def notify_existing_splash(class_name: str = SPLASH_WINDOW_CLASS) -> bool:
    """Surface an in-progress primary splash modal and update its duplicate-click subtitle."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        user32.PostMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        user32.PostMessageW.restype = ctypes.c_bool

        hwnd = user32.FindWindowW(class_name, None)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, SW_SHOW)
        user32.SetForegroundWindow(hwnd)
        user32.PostMessageW(hwnd, WM_SPLASH_DUPLICATE_LAUNCH, 0, 0)
        return True
    except Exception:
        return False


class StartupSplashModal:
    """Lightweight topmost Win32 splash card with icon, live status, and marquee bar."""

    def __init__(
        self,
        title: str = SPLASH_WINDOW_TITLE,
        initial_status: str = "Starting up…",
        failsafe_ms: int = DEFAULT_FAILSAFE_MS,
        class_name: str = SPLASH_WINDOW_CLASS,
    ) -> None:
        self._title = title
        self._status = initial_status
        self._failsafe_ms = failsafe_ms
        self._class_name = class_name
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._closed = False
        self._hwnd: int | None = None
        self._thread: threading.Thread | None = None
        self._wndproc_ref: Any = None

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def start(self, wait_timeout: float = 0.6) -> bool:
        """Spawn the splash UI thread and wait briefly until the window handle is shown."""
        if sys.platform != "win32":
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._ready.clear()
        with self._lock:
            self._closed = False
        self._thread = threading.Thread(target=self._run_loop, name="jeff-splash", daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=wait_timeout)

    def set_status(self, text: str) -> None:
        """Thread-safely update the displayed startup stage message."""
        if not text:
            return
        with self._lock:
            self._status = text
            hwnd = self._hwnd
            closed = self._closed
        if closed or not hwnd or sys.platform != "win32":
            return
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostMessageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint,
                ctypes.c_size_t,
                ctypes.c_ssize_t,
            ]
            user32.PostMessageW.restype = ctypes.c_bool
            user32.PostMessageW(ctypes.c_void_p(hwnd), WM_SPLASH_UPDATE_STATUS, 0, 0)
        except Exception:
            pass

    def close(self, join_timeout: float = 1.0) -> None:
        """Idempotently destroy the splash window and wait briefly for thread exit."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            hwnd = self._hwnd
            thread = self._thread
        if hwnd and sys.platform == "win32":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostMessageW.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                ]
                user32.PostMessageW.restype = ctypes.c_bool
                user32.PostMessageW(ctypes.c_void_p(hwnd), WM_SPLASH_CLOSE, 0, 0)
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=join_timeout)

    def _run_loop(self) -> None:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        lresult_t = ctypes.c_ssize_t
        wndproc_t = ctypes.WINFUNCTYPE(
            lresult_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        )

        class INITCOMMONCONTROLSEX(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("dwICC", wintypes.DWORD)]

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        # Explicit prototypes for 64-bit pointer safety
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        comctl32.InitCommonControlsEx.argtypes = [ctypes.POINTER(INITCOMMONCONTROLSEX)]
        comctl32.InitCommonControlsEx.restype = wintypes.BOOL
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = lresult_t
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.UpdateWindow.argtypes = [wintypes.HWND]
        user32.UpdateWindow.restype = wintypes.BOOL
        user32.InvalidateRect.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.RECT),
            wintypes.BOOL,
        ]
        user32.InvalidateRect.restype = wintypes.BOOL
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        user32.SetTimer.restype = ctypes.c_size_t
        user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        user32.KillTimer.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = lresult_t
        user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.BeginPaint.restype = wintypes.HDC
        user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.EndPaint.restype = wintypes.BOOL
        user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.FillRect.restype = ctypes.c_int
        user32.DrawTextW.argtypes = [
            wintypes.HDC,
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.RECT),
            wintypes.UINT,
        ]
        user32.DrawTextW.restype = ctypes.c_int
        user32.DrawIconEx.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HICON,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.HBRUSH,
            wintypes.UINT,
        ]
        user32.DrawIconEx.restype = wintypes.BOOL
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.SendMessageW.restype = lresult_t
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        shell32.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
        shell32.ExtractIconW.restype = wintypes.HICON
        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
        gdi32.CreatePen.restype = wintypes.HPEN
        gdi32.GetStockObject.argtypes = [ctypes.c_int]
        gdi32.GetStockObject.restype = wintypes.HGDIOBJ
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.Rectangle.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        gdi32.Rectangle.restype = wintypes.BOOL
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetBkMode.restype = ctypes.c_int
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        gdi32.SetTextColor.restype = wintypes.COLORREF
        gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.GetDeviceCaps.restype = ctypes.c_int
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
        ]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL

        icc = INITCOMMONCONTROLSEX(
            dwSize=ctypes.sizeof(INITCOMMONCONTROLSEX),
            dwICC=ICC_PROGRESS_CLASS,
        )
        comctl32.InitCommonControlsEx(ctypes.byref(icc))

        hinstance = kernel32.GetModuleHandleW(None)
        screen_dc = user32.GetDC(None)
        dpi = gdi32.GetDeviceCaps(screen_dc, LOGPIXELSY) if screen_dc else 96
        if screen_dc:
            user32.ReleaseDC(None, screen_dc)
        scale = max(1.0, float(dpi) / 96.0)

        def _px(logical: int) -> int:
            return max(1, int(round(logical * scale)))

        width = _px(400)
        height = _px(148)
        icon_size = _px(44)
        accent_h = _px(4)
        pad = _px(22)

        # Load app icon cleanly (prefer bundled app-icon.ico, fall back to exe icon)
        hicon = None
        ico_path = _resolve_splash_icon_path()
        if ico_path is not None:
            hicon = user32.LoadImageW(
                None,
                str(ico_path),
                IMAGE_ICON,
                icon_size,
                icon_size,
                LR_LOADFROMFILE,
            )
        if not hicon and getattr(sys, "frozen", False):
            extracted = shell32.ExtractIconW(hinstance, sys.executable, 0)
            if extracted and int(extracted) not in (0, 1):
                hicon = extracted

        bg_brush = gdi32.CreateSolidBrush(COLOR_BG)
        accent_brush = gdi32.CreateSolidBrush(COLOR_ACCENT)
        border_pen = gdi32.CreatePen(PS_SOLID, 1, COLOR_BORDER)
        title_font = gdi32.CreateFontW(
            -_px(19),
            0,
            0,
            0,
            FW_SEMIBOLD,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            0,
            0,
            CLEARTYPE_QUALITY,
            0,
            "Segoe UI",
        )
        status_font = gdi32.CreateFontW(
            -_px(12),
            0,
            0,
            0,
            FW_NORMAL,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            0,
            0,
            CLEARTYPE_QUALITY,
            0,
            "Segoe UI",
        )
        hint_font = gdi32.CreateFontW(
            -_px(11),
            0,
            0,
            0,
            FW_NORMAL,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            0,
            0,
            CLEARTYPE_QUALITY,
            0,
            "Segoe UI",
        )

        duplicate_notice_until = 0.0

        def _paint(hwnd_p: int) -> None:
            nonlocal duplicate_notice_until
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd_p, ctypes.byref(ps))
            if not hdc:
                return
            try:
                rect = wintypes.RECT(0, 0, width, height)
                user32.FillRect(hdc, ctypes.byref(rect), bg_brush)

                # Top brand accent stripe
                stripe = wintypes.RECT(0, 0, width, accent_h)
                user32.FillRect(hdc, ctypes.byref(stripe), accent_brush)

                # Crisp outer 1px border
                old_pen = gdi32.SelectObject(hdc, border_pen)
                old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_BRUSH))
                gdi32.Rectangle(hdc, 0, 0, width, height)
                gdi32.SelectObject(hdc, old_brush)
                gdi32.SelectObject(hdc, old_pen)

                # App icon
                text_left = pad
                if hicon:
                    user32.DrawIconEx(
                        hdc,
                        pad,
                        accent_h + _px(20),
                        hicon,
                        icon_size,
                        icon_size,
                        0,
                        None,
                        DI_NORMAL,
                    )
                    text_left = pad + icon_size + _px(16)

                gdi32.SetBkMode(hdc, TRANSPARENT_BK)

                # Title text
                old_font = gdi32.SelectObject(hdc, title_font)
                gdi32.SetTextColor(hdc, COLOR_TITLE)
                title_rect = wintypes.RECT(
                    text_left,
                    accent_h + _px(18),
                    width - pad,
                    accent_h + _px(46),
                )
                user32.DrawTextW(
                    hdc,
                    self._title,
                    -1,
                    ctypes.byref(title_rect),
                    DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS,
                )

                # Status line
                gdi32.SelectObject(hdc, status_font)
                gdi32.SetTextColor(hdc, COLOR_STATUS)
                with self._lock:
                    cur_status = self._status
                if time.monotonic() < duplicate_notice_until:
                    cur_status = "Already starting up — please wait…"
                status_rect = wintypes.RECT(
                    text_left,
                    accent_h + _px(46),
                    width - pad,
                    accent_h + _px(68),
                )
                user32.DrawTextW(
                    hdc,
                    cur_status,
                    -1,
                    ctypes.byref(status_rect),
                    DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS,
                )

                # Quiet footer caption
                gdi32.SelectObject(hdc, hint_font)
                gdi32.SetTextColor(hdc, COLOR_STATUS)
                hint_rect = wintypes.RECT(
                    pad,
                    height - _px(30),
                    width - pad,
                    height - _px(12),
                )
                user32.DrawTextW(
                    hdc,
                    "Please wait — opening your local workspace.",
                    -1,
                    ctypes.byref(hint_rect),
                    DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS,
                )
                gdi32.SelectObject(hdc, old_font)
            finally:
                user32.EndPaint(hwnd_p, ctypes.byref(ps))

        def _wndproc(hwnd_p: int, msg: int, wparam: int, lparam: int) -> int:
            nonlocal duplicate_notice_until
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_PAINT:
                _paint(hwnd_p)
                return 0
            if msg == WM_SPLASH_UPDATE_STATUS:
                user32.InvalidateRect(hwnd_p, None, False)
                return 0
            if msg == WM_SPLASH_DUPLICATE_LAUNCH:
                duplicate_notice_until = time.monotonic() + 4.0
                user32.SetForegroundWindow(hwnd_p)
                user32.InvalidateRect(hwnd_p, None, False)
                return 0
            if msg in (WM_SPLASH_CLOSE, WM_CLOSE):
                user32.KillTimer(hwnd_p, SPLASH_TIMER_FAILSAFE_ID)
                user32.DestroyWindow(hwnd_p)
                return 0
            if msg == WM_TIMER and wparam == SPLASH_TIMER_FAILSAFE_ID:
                user32.KillTimer(hwnd_p, SPLASH_TIMER_FAILSAFE_ID)
                user32.DestroyWindow(hwnd_p)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd_p, msg, wparam, lparam)

        self._wndproc_ref = wndproc_t(_wndproc)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = CS_HREDRAW | CS_VREDRAW | CS_DROPSHADOW
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.hbrBackground = bg_brush
        wc.lpszClassName = self._class_name

        atom = user32.RegisterClassExW(ctypes.byref(wc))
        class_registered = bool(atom)

        hwnd = None
        try:
            # Center on the monitor containing the mouse cursor
            pos_x = max(0, (user32.GetSystemMetrics(SM_CXSCREEN) - width) // 2)
            pos_y = max(0, (user32.GetSystemMetrics(SM_CYSCREEN) - height) // 2)
            pt = wintypes.POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                mon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
                if mon:
                    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
                    if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                        wa = mi.rcWork
                        pos_x = wa.left + ((wa.right - wa.left) - width) // 2
                        pos_y = wa.top + ((wa.bottom - wa.top) - height) // 2

            hwnd = user32.CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
                self._class_name,
                self._title,
                WS_POPUP | WS_VISIBLE,
                pos_x,
                pos_y,
                width,
                height,
                None,
                None,
                hinstance,
                None,
            )
            if not hwnd:
                return

            with self._lock:
                self._hwnd = int(hwnd)
                already_closed = self._closed

            # Create indeterminate marquee progress bar
            bar = user32.CreateWindowExW(
                0,
                "msctls_progress32",
                None,
                WS_CHILD | WS_VISIBLE | PBS_MARQUEE,
                pad,
                height - _px(54),
                width - (2 * pad),
                _px(14),
                hwnd,
                None,
                hinstance,
                None,
            )
            if bar:
                user32.SendMessageW(bar, PBM_SETMARQUEE, 1, 30)

            user32.SetTimer(hwnd, SPLASH_TIMER_FAILSAFE_ID, self._failsafe_ms, None)
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.UpdateWindow(hwnd)
            self._ready.set()

            if already_closed:
                user32.DestroyWindow(hwnd)
                return

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._ready.set()
            with self._lock:
                self._hwnd = None
                self._closed = True
            if class_registered:
                user32.UnregisterClassW(self._class_name, hinstance)
            if hicon:
                user32.DestroyIcon(hicon)
            for obj in (bg_brush, accent_brush, border_pen, title_font, status_font, hint_font):
                if obj:
                    gdi32.DeleteObject(obj)
