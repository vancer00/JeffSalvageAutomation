"""Unit tests for Desktop Companion System Tray & End-Shift lifecycle (Issue #13)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DESKTOP_DIR = REPO_ROOT / "desktop-app"


def _load_tray_module() -> Any:
    pkg_name = "desktop_app_pkg"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            DESKTOP_DIR / "app" / "__init__.py",
            submodule_search_locations=[str(DESKTOP_DIR / "app")],
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)
    return importlib.import_module(f"{pkg_name}.tray")


class FakeWindow:
    def __init__(self) -> None:
        self.hidden = False
        self.destroyed = False
        self.minimized = False
        self.maximized = False
        self.shown_count = 0

    def hide(self) -> None:
        self.hidden = True

    def show(self) -> None:
        self.hidden = False
        self.shown_count += 1

    def minimize(self) -> None:
        self.minimized = True

    def maximize(self) -> None:
        self.maximized = True

    def restore(self) -> None:
        self.maximized = False
        self.minimized = False

    def destroy(self) -> None:
        self.destroyed = True


class FakeTray:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


def test_close_x_minimizes_to_tray_and_end_shift_wipes_and_exits() -> None:
    tray_mod = _load_tray_module()
    purged = []
    shutdowns = []

    ctrl = tray_mod.DesktopLifecycleController(
        purge_callback=lambda: (purged.append(True), 3)[1],
        shutdown_server_callback=lambda: shutdowns.append(True),
    )
    win = FakeWindow()
    tray = FakeTray()
    ctrl.attach_window(win)
    ctrl.attach_tray(tray)

    # Clicking 'X' hides window to system tray and keeps Local Hub alive!
    should_close = ctrl.handle_window_closing()
    assert should_close is False
    assert win.hidden is True
    assert ctrl.window_hidden is True
    assert purged == []
    assert shutdowns == []

    # Clicking "Open JeffAutomation" in tray restores window
    ctrl.show_window()
    assert win.hidden is False
    assert win.shown_count == 1

    # Custom titlebar minimize & maximize/restore toggles (#27)
    ctrl.minimize_window()
    assert win.minimized is True
    assert ctrl.toggle_maximize_window() is True
    assert win.maximized is True
    assert ctrl.is_maximized is True
    assert ctrl.toggle_maximize_window() is False
    assert win.maximized is False
    assert ctrl.is_maximized is False

    # Clicking "End Shift & Quit" purges local session, stops tray, destroys window, exits hub
    removed = ctrl.end_shift_and_quit()
    assert removed == 3
    assert purged == [True]
    assert shutdowns == [True]
    assert tray.stopped is True
    assert win.destroyed is True
    assert ctrl.handle_window_closing() is True


def test_tray_icon_generated_in_ram() -> None:
    tray_mod = _load_tray_module()
    img = tray_mod.build_tray_icon_image(64)
    assert img.size == (64, 64)
    assert img.mode == "RGBA"
    assert tray_mod.resolve_app_asset("app-icon.ico") is not None
    assert tray_mod.resolve_app_asset("app-icon.png") is not None


def test_desktop_main_loads_as_toplevel_script_like_pyinstaller() -> None:
    """Ensure desktop-app/app/main.py has no top-level relative import error under PyInstaller."""
    desktop_str = str(DESKTOP_DIR)
    added = False
    if desktop_str not in sys.path:
        sys.path.insert(0, desktop_str)
        added = True
    try:
        spec = importlib.util.spec_from_file_location(
            "jeff_desktop_main_frozen_check",
            DESKTOP_DIR / "app" / "main.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert callable(mod.main)
        assert callable(mod.DesktopLifecycleController)
        assert callable(mod.unblock_windows_zone_identifiers)
    finally:
        if added:
            sys.path.remove(desktop_str)


def test_unblock_windows_zone_identifiers_strips_mark_of_the_web(tmp_path: Path) -> None:
    """Verify bundled DLLs downloaded via browser zip have :Zone.Identifier stripped cleanly."""
    if sys.platform != "win32":
        return
    desktop_str = str(DESKTOP_DIR)
    added = False
    if desktop_str not in sys.path:
        sys.path.insert(0, desktop_str)
        added = True
    try:
        spec = importlib.util.spec_from_file_location(
            "jeff_desktop_main_unblock_check",
            DESKTOP_DIR / "app" / "main.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        dll_path = tmp_path / "Python.Runtime.dll"
        dll_path.write_bytes(b"MZ")
        ads = f"{dll_path}:Zone.Identifier"
        with open(ads, "w", encoding="ascii") as fh:
            fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")

        count = mod.unblock_windows_zone_identifiers(tmp_path)
        assert count == 1
        assert not Path(ads).exists()
        assert mod.unblock_windows_zone_identifiers(tmp_path) == 0
    finally:
        if added:
            sys.path.remove(desktop_str)


def test_desktop_window_js_api_exposes_direct_controls_without_http() -> None:
    """Verify pywebview js_api exposes non-blocking chrome controls (#43)."""
    tray_mod = _load_tray_module()
    ctrl = tray_mod.DesktopLifecycleController(
        purge_callback=lambda: 0,
        shutdown_server_callback=lambda: None,
    )
    win = FakeWindow()
    ctrl.attach_window(win)
    js_api = tray_mod.DesktopWindowJsApi(ctrl)

    public_names = {name for name in dir(js_api) if not name.startswith("_")}
    assert public_names == {
        "close",
        "get_state",
        "minimize",
        "start_drag",
        "start_resize",
        "toggle_maximize",
    }

    assert js_api.get_state() == {"desktop_controls": True, "maximized": False}
    assert js_api.minimize() is True
    assert win.minimized is True
    assert js_api.toggle_maximize() == {"ok": True, "maximized": True}
    assert win.maximized is True
    assert js_api.start_resize("invalid-edge") is False
    assert js_api.close() is True
    assert win.hidden is True


def test_exit_for_update_preserves_session_without_purging() -> None:
    """Verify exit_for_update() closes tray/window/server without wiping session files (#48)."""
    tray_mod = _load_tray_module()
    purged: list[bool] = []
    shutdowns: list[bool] = []

    ctrl = tray_mod.DesktopLifecycleController(
        purge_callback=lambda: (purged.append(True), 5)[1],
        shutdown_server_callback=lambda: shutdowns.append(True),
    )
    win = FakeWindow()
    tray = FakeTray()
    ctrl.attach_window(win)
    ctrl.attach_tray(tray)

    ctrl.exit_for_update()
    assert purged == []
    assert ctrl.purged_on_exit is False
    assert ctrl.allow_exit is True
    assert tray.stopped is True
    assert win.destroyed is True
    assert shutdowns == [True]
