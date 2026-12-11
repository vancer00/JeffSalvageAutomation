"""Desktop Companion lifecycle controller: System Tray minimize + End Shift wipe (Issue #13)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw


def build_tray_icon_image(size: int = 64) -> Image.Image:
    """Generate a crisp high-contrast Michigan shield badge icon strictly in RAM."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 4, size - 4, size - 4], radius=12, fill=(29, 78, 216, 255))
    draw.rounded_rectangle(
        [10, 10, size - 10, size - 10], radius=8, outline=(255, 255, 255, 220), width=3
    )
    # Stylized 'J' mark in white
    draw.rectangle([34, 18, 42, 42], fill=(255, 255, 255, 255))
    draw.rectangle([22, 36, 42, 44], fill=(255, 255, 255, 255))
    draw.rectangle([22, 30, 30, 44], fill=(255, 255, 255, 255))
    return img


class DesktopLifecycleController:
    """Coordinates WebView2 window hiding, System Tray actions, and End Shift session purge."""

    def __init__(
        self,
        purge_callback: Callable[[], int],
        shutdown_server_callback: Callable[[], None],
    ) -> None:
        self._purge_callback = purge_callback
        self._shutdown_server_callback = shutdown_server_callback
        self.allow_exit: bool = False
        self.window_hidden: bool = False
        self.purged_on_exit: bool = False
        self._window: Any = None
        self._tray_icon: Any = None

    def attach_window(self, window: Any) -> None:
        self._window = window

    def attach_tray(self, tray_icon: Any) -> None:
        self._tray_icon = tray_icon

    def handle_window_closing(self) -> bool:
        """Intercept window 'X' button: minimize to System Tray unless End Shift & Quit triggered.

        Returns False to cancel close (keep hub + browser extension alive), True to allow exit.
        """
        if self.allow_exit:
            return True
        self.window_hidden = True
        if self._window is not None and hasattr(self._window, "hide"):
            self._window.hide()
        return False

    def show_window(self) -> None:
        """Restore and focus the Desktop Companion window from the System Tray."""
        self.window_hidden = False
        if self._window is not None:
            if hasattr(self._window, "show"):
                self._window.show()
            if hasattr(self._window, "restore"):
                try:
                    self._window.restore()
                except Exception:
                    pass

    def end_shift_and_quit(self) -> int:
        """Wipe all ephemeral local shift files, stop tray, destroy window, and exit hub."""
        removed = self._purge_callback()
        self.purged_on_exit = True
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
        return removed
