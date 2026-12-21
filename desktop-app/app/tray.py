"""Desktop lifecycle controller: frameless chrome, System Tray & End Shift (#13, #27, #31)."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
SM_SWAPBUTTON = 23
RESIZE_HIT_CODES: dict[str, int] = {
    "w": 10,   # HTLEFT
    "e": 11,   # HTRIGHT
    "n": 12,   # HTTOP
    "nw": 13,  # HTTOPLEFT
    "ne": 14,  # HTTOPRIGHT
    "s": 15,   # HTBOTTOM
    "sw": 16,  # HTBOTTOMLEFT
    "se": 17,  # HTBOTTOMRIGHT
}


def resolve_app_asset(filename: str) -> Path | None:
    """Locate bundled assets/ files in both source checkouts and PyInstaller frozen builds."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / filename)
    candidates.append(Path(__file__).resolve().parent.parent.parent / "assets" / filename)
    for path in candidates:
        if path.exists():
            return path
    return None


def build_tray_icon_image(size: int = 64) -> Image.Image:
    """Load the custom document-inspection app icon (or draw it cleanly in RAM as fallback)."""
    png_path = resolve_app_asset("app-icon.png")
    if png_path is not None:
        try:
            with Image.open(png_path) as loaded:
                return loaded.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            pass

    # In-RAM fallback matching assets/app-icon.png (folded inspection doc + green check badge)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(2, size // 16)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=max(6, size // 5),
        fill=(23, 55, 118, 255),
        outline=(59, 130, 246, 255),
        width=max(1, size // 32),
    )
    draw.rectangle(
        [int(size * 0.22), int(size * 0.16), int(size * 0.72), int(size * 0.84)],
        fill=(248, 250, 252, 255),
    )
    draw.rectangle(
        [int(size * 0.28), int(size * 0.26), int(size * 0.56), int(size * 0.32)],
        fill=(37, 99, 235, 255),
    )
    cx, cy, br = int(size * 0.72), int(size * 0.72), max(6, int(size * 0.19))
    draw.ellipse([cx - br, cy - br, cx + br, cy + br], fill=(22, 163, 74, 255))
    return img


class DesktopLifecycleController:
    """Coordinates frameless WebView2 window controls, System Tray, and End Shift purge."""

    def __init__(
        self,
        purge_callback: Callable[[], int],
        shutdown_server_callback: Callable[[], None],
        stop_jobs_callback: Callable[[], None] | None = None,
    ) -> None:
        self._purge_callback = purge_callback
        self._shutdown_server_callback = shutdown_server_callback
        self._stop_jobs_callback = stop_jobs_callback
        self.allow_exit: bool = False
        self.window_hidden: bool = False
        self.is_maximized: bool = False
        self.purged_on_exit: bool = False
        self._window: Any = None
        self._tray_icon: Any = None

    def attach_window(self, window: Any) -> None:
        self._window = window

    def attach_tray(self, tray_icon: Any) -> None:
        self._tray_icon = tray_icon

    def _get_winforms_form(self) -> Any:
        """Retrieve the underlying pywebview WinForms BrowserForm if running on Windows."""
        if sys.platform != "win32" or self._window is None:
            return None
        try:
            from webview.platforms.winforms import BrowserView

            uid = getattr(self._window, "uid", None)
            if uid and uid in BrowserView.instances:
                return BrowserView.instances[uid]
        except Exception:
            return None
        return None

    def configure_native_window(self) -> None:
        """Apply custom taskbar icon and taskbar-safe MaximizedBounds on Windows (#27, #31)."""
        form = self._get_winforms_form()
        if form is None:
            return
        try:
            import System.Drawing as Drawing  # type: ignore[import-not-found]
            import System.Windows.Forms as WinForms  # type: ignore[import-not-found]
            from System import Action  # type: ignore[import-not-found]

            ico_path = resolve_app_asset("app-icon.ico")

            def _apply() -> None:
                if ico_path is not None:
                    try:
                        form.Icon = Drawing.Icon(str(ico_path))
                    except Exception:
                        pass
                try:
                    screen = WinForms.Screen.FromHandle(form.Handle)
                    wa = screen.WorkingArea
                    bounds = screen.Bounds
                    form.MaximizedBounds = Drawing.Rectangle(
                        wa.X - bounds.X,
                        wa.Y - bounds.Y,
                        wa.Width,
                        wa.Height,
                    )
                except Exception:
                    pass

            if getattr(form, "InvokeRequired", False):
                form.Invoke(Action(_apply))
            else:
                _apply()
        except Exception:
            pass

    def _refresh_maximized_bounds(self) -> None:
        """Keep MaximizedBounds synced with the current monitor's WorkingArea before maximize."""
        form = self._get_winforms_form()
        if form is None:
            return
        try:
            import System.Drawing as Drawing  # type: ignore[import-not-found]
            import System.Windows.Forms as WinForms  # type: ignore[import-not-found]
            from System import Action  # type: ignore[import-not-found]

            def _update() -> None:
                screen = WinForms.Screen.FromHandle(form.Handle)
                wa = screen.WorkingArea
                bounds = screen.Bounds
                form.MaximizedBounds = Drawing.Rectangle(
                    wa.X - bounds.X,
                    wa.Y - bounds.Y,
                    wa.Width,
                    wa.Height,
                )

            if getattr(form, "InvokeRequired", False):
                form.Invoke(Action(_update))
            else:
                _update()
        except Exception:
            pass

    def _begin_native_hit_action(self, hit_code: int) -> bool:
        """Hand off mouse drag or edge resize cleanly to Windows Win32 DWM."""
        if sys.platform != "win32":
            return False
        form = self._get_winforms_form()
        if form is None:
            return False
        try:
            from System import Action  # type: ignore[import-not-found]

            def _run() -> None:
                hwnd = int(form.Handle.ToInt64())
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.GetSystemMetrics.argtypes = [ctypes.c_int]
                user32.GetSystemMetrics.restype = ctypes.c_int
                user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
                user32.GetAsyncKeyState.restype = ctypes.c_short
                user32.ReleaseCapture.argtypes = []
                user32.ReleaseCapture.restype = ctypes.c_bool
                user32.SendMessageW.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                ]
                user32.SendMessageW.restype = ctypes.c_ssize_t
                primary_btn = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
                # Only enter Win32 modal move/resize loop if primary mouse button is STILL held
                if (user32.GetAsyncKeyState(primary_btn) & 0x8000) == 0:
                    return
                user32.ReleaseCapture()
                user32.SendMessageW(ctypes.c_void_p(hwnd), WM_NCLBUTTONDOWN, hit_code, 0)

            form.BeginInvoke(Action(_run))
            return True
        except Exception:
            return False

    def start_native_drag(self) -> bool:
        return self._begin_native_hit_action(HTCAPTION)

    def start_native_resize(self, edge: str) -> bool:
        hit_code = RESIZE_HIT_CODES.get(edge.lower())
        if hit_code is None:
            return False
        return self._begin_native_hit_action(hit_code)

    def handle_window_maximized(self) -> None:
        self.is_maximized = True

    def handle_window_restored(self) -> None:
        self.is_maximized = False

    def minimize_window(self) -> None:
        if self._window is not None and hasattr(self._window, "minimize"):
            try:
                self._window.minimize()
            except Exception:
                pass

    def toggle_maximize_window(self) -> bool:
        if self._window is None:
            return False
        if self.is_maximized:
            if hasattr(self._window, "restore"):
                try:
                    self._window.restore()
                except Exception:
                    pass
            self.is_maximized = False
        else:
            self._refresh_maximized_bounds()
            if hasattr(self._window, "maximize"):
                try:
                    self._window.maximize()
                except Exception:
                    pass
            self.is_maximized = True
        return self.is_maximized

    def handle_window_closing(self) -> bool:
        """Intercept window 'X' button: minimize to System Tray unless End Shift & Quit triggered.

        Returns False to cancel close (keep hub + browser extension alive), True to allow exit.
        """
        if self.allow_exit:
            return True
        self.window_hidden = True
        if self._window is not None and hasattr(self._window, "hide"):
            try:
                self._window.hide()
            except Exception:
                pass
        return False

    def show_window(self) -> None:
        """Restore and focus the Desktop Companion window from the System Tray."""
        self.window_hidden = False
        if self._window is not None:
            if hasattr(self._window, "show"):
                try:
                    self._window.show()
                except Exception:
                    pass
            form = self._get_winforms_form()
            if form is not None:
                try:
                    import System.Windows.Forms as WinForms  # type: ignore[import-not-found]
                    from System import Action  # type: ignore[import-not-found]

                    def _restore() -> None:
                        if form.WindowState == WinForms.FormWindowState.Minimized:
                            form.WindowState = (
                                WinForms.FormWindowState.Maximized
                                if self.is_maximized
                                else WinForms.FormWindowState.Normal
                            )
                        form.Activate()

                    if getattr(form, "InvokeRequired", False):
                        form.Invoke(Action(_restore))
                    else:
                        _restore()
                    return
                except Exception:
                    pass
            if hasattr(self._window, "restore") and not self.is_maximized:
                try:
                    self._window.restore()
                except Exception:
                    pass

    def exit_for_update(self) -> None:
        """Stop tray, window, and hub cleanly WITHOUT purging ephemeral session/ files (#48)."""
        self.allow_exit = True
        if self._tray_icon is not None and hasattr(self._tray_icon, "stop"):
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        if self._window is not None and hasattr(self._window, "destroy"):
            try:
                self._window.destroy()
            except Exception:
                pass
        self._shutdown_server_callback()

    def end_shift_and_quit(self) -> int:
        """Stop server/active jobs, wipe ephemeral local shift files, stop tray, and destroy."""
        self.allow_exit = True
        if self._stop_jobs_callback is not None:
            try:
                self._stop_jobs_callback()
            except Exception:
                pass
        self._shutdown_server_callback()
        if self._tray_icon is not None and hasattr(self._tray_icon, "stop"):
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        if self._window is not None and hasattr(self._window, "destroy"):
            try:
                self._window.destroy()
            except Exception:
                pass
        removed = self._purge_callback()
        self.purged_on_exit = True
        return removed


class DesktopWindowJsApi:
    """In-process pywebview JS API so drag/resize/chrome never block on Local Hub HTTP (#43).

    Only public methods without leading underscores are exposed by pywebview on
    `window.pywebview.api`.
    """

    def __init__(self, controller: DesktopLifecycleController) -> None:
        self._controller = controller

    def get_state(self) -> dict[str, Any]:
        return {
            "desktop_controls": True,
            "maximized": bool(self._controller.is_maximized),
        }

    def start_drag(self) -> bool:
        return bool(self._controller.start_native_drag())

    def start_resize(self, edge: str = "se") -> bool:
        return bool(self._controller.start_native_resize(edge))

    def minimize(self) -> bool:
        self._controller.minimize_window()
        return True

    def toggle_maximize(self) -> dict[str, Any]:
        maximized = bool(self._controller.toggle_maximize_window())
        return {"ok": True, "maximized": maximized}

    def close(self) -> bool:
        self._controller.handle_window_closing()
        return True
