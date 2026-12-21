"""Single-process Windows Desktop Companion launcher (Local Hub + WebView2 + System Tray)."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    from .splash import (
        StartupSplashModal,
        allow_set_foreground_window,
        notify_existing_splash,
    )
except ImportError:
    from app.splash import (
        StartupSplashModal,
        allow_set_foreground_window,
        notify_existing_splash,
    )

SINGLE_INSTANCE_MUTEX = "Global\\JeffAutomation_SingleInstance_Mutex"
HUB_HOST = "127.0.0.1"
HUB_PORT = 47821
HUB_URL = f"http://{HUB_HOST}:{HUB_PORT}"
_STARTUP_LOG_MAX_BYTES = 131_072  # 128 KB cap for PII-free startup-timings.log


def __getattr__(name: str) -> Any:
    """Lazily expose tray symbols without triggering heavy PIL imports on module load (#73)."""
    if name in {"DesktopLifecycleController", "DesktopWindowJsApi", "build_tray_icon_image"}:
        try:
            from . import tray as tray_mod
        except ImportError:
            from app import tray as tray_mod
        return getattr(tray_mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _import_tray_symbols() -> tuple[Any, Any, Any]:
    try:
        from .tray import DesktopLifecycleController, DesktopWindowJsApi, build_tray_icon_image
    except ImportError:
        from app.tray import DesktopLifecycleController, DesktopWindowJsApi, build_tray_icon_image
    return DesktopLifecycleController, DesktopWindowJsApi, build_tray_icon_image


def _resolve_launcher_data_dir() -> Path:
    """Resolve %LOCALAPPDATA%\\JeffAutomation without importing local-hub/pydantic."""
    env_override = os.getenv("JEFF_AUTOMATION_DATA_DIR")
    if env_override:
        return Path(env_override)
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "JeffAutomation"
    return Path.home() / ".jeff_automation"


def _get_process_age_ms() -> float | None:
    """Return ms elapsed since OS CreateProcess via Win32 GetProcessTimes (PII-free)."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.GetSystemTimeAsFileTime.argtypes = [ctypes.POINTER(wintypes.FILETIME)]
        kernel32.GetSystemTimeAsFileTime.restype = None

        c_time = wintypes.FILETIME()
        e_time = wintypes.FILETIME()
        k_time = wintypes.FILETIME()
        u_time = wintypes.FILETIME()
        now_ft = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(
            kernel32.GetCurrentProcess(),
            ctypes.byref(c_time),
            ctypes.byref(e_time),
            ctypes.byref(k_time),
            ctypes.byref(u_time),
        ):
            return None
        kernel32.GetSystemTimeAsFileTime(ctypes.byref(now_ft))

        created = (c_time.dwHighDateTime << 32) | c_time.dwLowDateTime
        now = (now_ft.dwHighDateTime << 32) | now_ft.dwLowDateTime
        if now < created:
            return None
        return round((now - created) / 10_000.0, 1)
    except Exception:
        return None


class StartupTimer:
    """Records PII-free startup phase timings to %LOCALAPPDATA%\\JeffAutomation\\logs."""

    def __init__(self, log_path: Path | None = None) -> None:
        self._t0 = time.perf_counter()
        self._kernel_ms = _get_process_age_ms()
        self._marks: list[tuple[str, float]] = []
        self._lock = threading.Lock()
        self._flushed = False
        self._log_path = (
            log_path
            if log_path is not None
            else (_resolve_launcher_data_dir() / "logs" / "startup-timings.log")
        )

    def mark(self, phase: str) -> float:
        elapsed_ms = round((time.perf_counter() - self._t0) * 1000.0, 1)
        with self._lock:
            self._marks.append((phase, elapsed_ms))
        return elapsed_ms

    def format_line(self, app_version: str = "") -> str:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        parts = [ts]
        if app_version:
            parts.append(f"v={app_version}")
        if self._kernel_ms is not None:
            parts.append(f"kernel_to_main={self._kernel_ms:.1f}ms")
        with self._lock:
            for name, ms in self._marks:
                parts.append(f"{name}={ms:.1f}ms")
        return " ".join(parts)

    def flush(self, app_version: str = "") -> Path | None:
        with self._lock:
            if self._flushed:
                return self._log_path
            self._flushed = True
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            if (
                self._log_path.exists()
                and self._log_path.stat().st_size > _STARTUP_LOG_MAX_BYTES
            ):
                backup = self._log_path.with_suffix(".log.1")
                os.replace(self._log_path, backup)
            line = self.format_line(app_version=app_version) + "\n"
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
            return self._log_path
        except OSError:
            return None


def _build_unblock_marker() -> str | None:
    if not getattr(sys, "frozen", False):
        return None
    try:
        exe_path = Path(sys.executable).resolve()
        st = exe_path.stat()
        return f"{exe_path}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        return None


def _remove_zone_identifier(fpath: Path) -> bool:
    ads_path = f"{fpath}:Zone.Identifier"
    try:
        os.remove(ads_path)
        return True
    except OSError:
        return False


def unblock_windows_zone_identifiers(
    root_dir: Path | None = None,
    *,
    marker_path: Path | None = None,
) -> int:
    """Strip Windows Mark-of-the-Web (Zone.Identifier) from bundled DLLs before .NET loads.

    When a --onedir release zip is downloaded from GitHub and extracted with Windows Explorer,
    Windows stamps Zone.Identifier (Internet Zone) onto extracted DLLs. .NET Framework blocks
    loading Python.Runtime.dll / WebView2 assemblies until that alternate data stream is removed.

    Hardened (#75):
    - Walks ONLY ``sys._MEIPASS`` (``_internal/``) plus ``sys.executable`` directly (never walks
      parent directories like Downloads/Desktop/OneDrive and never double-walks ``_internal/``).
    - Uses a lightweight version/exe-mtime marker so repeat launches skip the filesystem walk.
    """
    if sys.platform != "win32":
        return 0

    explicit_root = root_dir is not None
    effective_marker: Path | None = None
    current_marker: str | None = None

    if not explicit_root:
        current_marker = _build_unblock_marker()
        if current_marker is not None:
            effective_marker = (
                marker_path
                if marker_path is not None
                else (_resolve_launcher_data_dir() / "config" / "unblock-marker.txt")
            )
            try:
                if (
                    effective_marker.is_file()
                    and effective_marker.read_text(encoding="utf-8").strip() == current_marker
                ):
                    return 0
            except OSError:
                pass

    removed = 0
    seen: set[Path] = set()
    walk_dirs: list[Path] = []
    single_files: list[Path] = []

    if explicit_root and root_dir is not None:
        walk_dirs.append(root_dir)
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            walk_dirs.append(Path(meipass))
        if getattr(sys, "frozen", False):
            single_files.append(Path(sys.executable).resolve())

    for fpath in single_files:
        if fpath in seen or not fpath.is_file():
            continue
        seen.add(fpath)
        if _remove_zone_identifier(fpath):
            removed += 1

    for base in walk_dirs:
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
                if _remove_zone_identifier(fpath):
                    removed += 1

    if effective_marker is not None and current_marker is not None:
        try:
            effective_marker.parent.mkdir(parents=True, exist_ok=True)
            effective_marker.write_text(current_marker, encoding="utf-8")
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


def _local_http_request(url: str, method: str = "GET", timeout: float = 0.8) -> int:
    """Loopback HTTP helper using stdlib urllib (bypasses system proxy, zero httpx import)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    with opener.open(req, timeout=timeout) as resp:
        return int(resp.getcode())


def signal_existing_instance_to_focus(timeout: float = 0.8) -> bool:
    """Surface an in-flight splash modal or ask the running tray instance to restore its window."""
    if notify_existing_splash():
        return True
    allow_set_foreground_window()
    try:
        code = _local_http_request(
            f"{HUB_URL}/api/window/focus", method="POST", timeout=timeout
        )
        return code == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def wait_for_hub_ready(
    timeout_seconds: float = 10.0,
    *,
    server: Any = None,
    server_thread: threading.Thread | None = None,
) -> bool:
    """Wait for Local Hub startup via in-process Uvicorn signal (avoids loopback SYN stall)."""
    deadline = time.monotonic() + timeout_seconds
    if server is not None:
        while time.monotonic() < deadline:
            if getattr(server, "started", False):
                return True
            if server_thread is not None and not server_thread.is_alive():
                return False
            time.sleep(0.015)
        return False

    while time.monotonic() < deadline:
        try:
            if _local_http_request(f"{HUB_URL}/api/health", method="GET", timeout=0.5) == 200:
                return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.15)
    return False


def main() -> int:
    timer = StartupTimer()
    app_version = ""

    # 1. Check single-instance lock FIRST before any heavy imports or disk walks (#73)
    is_primary, _mutex_handle = acquire_single_instance_lock()
    timer.mark("mutex")
    if not is_primary:
        signal_existing_instance_to_focus()
        return 0

    # 2. Show zero-dependency native Win32 splash modal immediately
    splash = StartupSplashModal(initial_status="Starting up…")
    splash.start()
    timer.mark("splash_shown")
    try:
        splash.set_status("Preparing runtime…")
        unblock_windows_zone_identifiers()
        timer.mark("unblock")

        # Defer all heavy imports until the splash modal is visible on screen
        import pystray
        import uvicorn
        import webview

        desktop_ctrl_cls, js_api_cls, build_tray_icon_image = _import_tray_symbols()
        timer.mark("imports_done")

        splash.set_status("Starting Local Hub…")
        create_hub_app = _load_local_hub_factory()
        timer.mark("hub_factory")
        hub_app = create_hub_app()
        app_version = str(getattr(hub_app, "version", "") or "")
        store = hub_app.state.store
        timer.mark("hub_created")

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

        controller = desktop_ctrl_cls(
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
        if not wait_for_hub_ready(server=server, server_thread=server_thread):
            timer.mark("hub_failed")
            timer.flush(app_version=app_version)
            splash.close()
            _show_native_error(
                "JeffAutomation Startup Error",
                f"Local Hub failed to start on {HUB_URL}. "
                f"Check if another process is using port {HUB_PORT}.",
            )
            return 1
        timer.mark("hub_ready")

        splash.set_status("Initializing System Tray…")

        def _tray_check_updates(_icon: Any, _item: Any) -> None:
            def _worker() -> None:
                try:
                    _local_http_request(f"{HUB_URL}/api/updates/check", method="POST", timeout=5.0)
                except (urllib.error.URLError, TimeoutError, OSError):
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
        timer.mark("tray_started")

        splash.set_status("Loading Desktop UI…")
        js_api = js_api_cls(controller)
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

        def _on_window_shown() -> None:
            controller.configure_native_window()
            timer.mark("window_shown")
            splash.set_status("Almost ready…")

        def _on_window_loaded() -> None:
            timer.mark("window_loaded")
            timer.flush(app_version=app_version)
            splash.close()

        window.events.closing += controller.handle_window_closing
        window.events.shown += _on_window_shown
        window.events.loaded += _on_window_loaded
        window.events.maximized += controller.handle_window_maximized
        window.events.restored += controller.handle_window_restored

        # Reuse persistent WebView2 profile for faster warm boots; all /api/* routes send no-store
        webview_cache_dir = store.data_dir / "webview-cache"
        webview_cache_dir.mkdir(parents=True, exist_ok=True)
        timer.mark("webview_start")
        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(webview_cache_dir),
        )
        splash.close()
        timer.flush(app_version=app_version)
        server.should_exit = True
        try:
            tray_icon.stop()
        except Exception:
            pass
        tray_thread.join(timeout=2.0)
        server_thread.join(timeout=3.0)
        return 0
    finally:
        splash.close()
        timer.flush(app_version=app_version)


if __name__ == "__main__":
    raise SystemExit(main())
