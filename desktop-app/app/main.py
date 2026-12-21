"""Single-process Windows Desktop Companion launcher (Local Hub + WebView2 + System Tray)."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pystray
import uvicorn
import webview

try:
    from .tray import DesktopLifecycleController, DesktopWindowJsApi, build_tray_icon_image
except ImportError:
    from app.tray import DesktopLifecycleController, DesktopWindowJsApi, build_tray_icon_image

SINGLE_INSTANCE_MUTEX = "Global\\JeffAutomation_SingleInstance_Mutex"
HUB_HOST = "127.0.0.1"
HUB_PORT = 47821
HUB_URL = f"http://{HUB_HOST}:{HUB_PORT}"


def unblock_windows_zone_identifiers(root_dir: Path | None = None) -> int:
    """Strip Windows Mark-of-the-Web (Zone.Identifier) from bundled DLLs before .NET loads.

    When a --onedir release zip is downloaded from GitHub and extracted with Windows Explorer,
    Windows stamps Zone.Identifier (Internet Zone) onto extracted DLLs. .NET Framework blocks
    loading Python.Runtime.dll / WebView2 assemblies until that alternate data stream is removed.
    """
    if sys.platform != "win32":
        return 0
    targets: list[Path] = []
    if root_dir is not None:
        targets.append(root_dir)
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            targets.append(Path(meipass))
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            if exe_dir not in targets:
                targets.append(exe_dir)

    removed = 0
    seen: set[Path] = set()
    for base in targets:
        if not base.exists():
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            for fname in filenames:
                if not fname.lower().endswith((".dll", ".pyd", ".exe")):
                    continue
                fpath = Path(dirpath) / fname
                if fpath in seen:
                    continue
                seen.add(fpath)
                ads_path = f"{fpath}:Zone.Identifier"
                try:
                    os.remove(ads_path)
                    removed += 1
                except OSError:
                    pass
    return removed


def _load_local_hub_factory() -> Any:
    """Import local-hub/app/main.py cleanly in both source and PyInstaller frozen builds."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        hub_app_dir = Path(meipass) / "local-hub" / "app"
    else:
        hub_app_dir = Path(__file__).resolve().parent.parent.parent / "local-hub" / "app"

    pkg_name = "jeff_local_hub_runtime"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            hub_app_dir / "__init__.py",
            submodule_search_locations=[str(hub_app_dir)],
        )
        if not spec or not spec.loader:
            raise RuntimeError(f"Could not load local-hub from {hub_app_dir}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)
    main_mod = importlib.import_module(f"{pkg_name}.main")
    return main_mod.create_hub_app


def acquire_single_instance_lock(mutex_name: str = SINGLE_INSTANCE_MUTEX) -> tuple[bool, Any]:
    """Ensure only one JeffAutomation instance runs on Windows; return (is_primary, handle)."""
    if sys.platform != "win32":
        return True, None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    error_already_exists = 183
    if ctypes.get_last_error() == error_already_exists:
        return False, handle
    return True, handle


def _show_native_error(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.MessageBoxW(None, message, title, 0x10)
        except Exception:
            pass


def signal_existing_instance_to_focus() -> bool:
    """Ask the running tray instance on 127.0.0.1:47821 to restore its Desktop Companion window."""
    try:
        with httpx.Client(trust_env=False, timeout=2.0) as client:
            resp = client.post(f"{HUB_URL}/api/window/focus")
            return resp.status_code == 200
    except httpx.HTTPError:
        return False


def wait_for_hub_ready(timeout_seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    with httpx.Client(trust_env=False, timeout=0.5) as client:
        while time.monotonic() < deadline:
            try:
                resp = client.get(f"{HUB_URL}/api/health")
                if resp.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.15)
    return False


def main() -> int:
    unblock_windows_zone_identifiers()
    is_primary, _mutex_handle = acquire_single_instance_lock()
    if not is_primary:
        signal_existing_instance_to_focus()
        return 0

    create_hub_app = _load_local_hub_factory()
    hub_app = create_hub_app()
    store = hub_app.state.store

    uvicorn_cfg = uvicorn.Config(
        hub_app,
        host=HUB_HOST,
        port=HUB_PORT,
        log_level="warning",
        access_log=False,
        log_config=None,
    )
    server = uvicorn.Server(uvicorn_cfg)

    def _shutdown_server() -> None:
        server.should_exit = True

    controller = DesktopLifecycleController(
        purge_callback=store.purge_all_session,
        shutdown_server_callback=_shutdown_server,
        stop_jobs_callback=getattr(hub_app.state, "cancel_active_jobs", None),
    )
    hub_app.state.on_focus_window = controller.show_window
    hub_app.state.window_controller = controller
    hub_app.state.on_update_exit = controller.exit_for_update
    updater = hub_app.state.updater

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    if not wait_for_hub_ready():
        _show_native_error(
            "JeffAutomation Startup Error",
            f"Local Hub failed to start on {HUB_URL}. "
            f"Check if another process is using port {HUB_PORT}.",
        )
        return 1

    def _tray_check_updates(_icon: Any, _item: Any) -> None:
        def _worker() -> None:
            try:
                with httpx.Client(trust_env=False, timeout=5.0) as client:
                    client.post(f"{HUB_URL}/api/updates/check")
            except httpx.HTTPError:
                pass
            controller.show_window()

        threading.Thread(target=_worker, daemon=True).start()

    def _tray_update_label(_item: Any) -> str:
        st = updater.status
        if st.state == "available" and st.latest_version:
            return f"Update Available (v{st.latest_version})..."
        return "Check for Updates"

    tray_menu = pystray.Menu(
        pystray.MenuItem(
            "Open JeffAutomation", lambda _icon, _item: controller.show_window(), default=True
        ),
        pystray.MenuItem(_tray_update_label, _tray_check_updates),
        pystray.MenuItem(
            "End Shift & Quit (Wipe Local Files)",
            lambda _icon, _item: controller.end_shift_and_quit(),
        ),
    )
    tray_icon = pystray.Icon(
        "JeffAutomation",
        build_tray_icon_image(),
        "JeffAutomation (127.0.0.1:47821)",
        tray_menu,
    )
    controller.attach_tray(tray_icon)
    updater.set_menu_refresh_callback(tray_icon.update_menu)
    tray_thread = threading.Thread(target=tray_icon.run, daemon=True)
    tray_thread.start()

    js_api = DesktopWindowJsApi(controller)
    window = webview.create_window(
        "JeffAutomation",
        url=f"{HUB_URL}/?mode=desktop",
        width=1360,
        height=860,
        min_size=(960, 620),
        frameless=True,
        easy_drag=False,
        shadow=True,
        background_color="#f1f5f9",
        js_api=js_api,
    )
    controller.attach_window(window)
    window.events.closing += controller.handle_window_closing
    window.events.shown += controller.configure_native_window
    window.events.maximized += controller.handle_window_maximized
    window.events.restored += controller.handle_window_restored

    webview.start(gui="edgechromium")
    server.should_exit = True
    try:
        tray_icon.stop()
    except Exception:
        pass
    tray_thread.join(timeout=2.0)
    server_thread.join(timeout=3.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
