# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for standalone portable JeffAutomation.exe (Issue #17, #74)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "forms" / "tr13a_0826.json"), "forms"),
    (str(ROOT / "forms" / "tr13b_0417.json"), "forms"),
    (str(ROOT / "assets" / "app-icon.ico"), "assets"),
    (str(ROOT / "assets" / "app-icon.png"), "assets"),
    (str(ROOT / "ui" / "dist"), "ui/dist"),
]
# Bundle only Python sources from local-hub/app (exclude __pycache__/*.pyc bloat) (#62)
for _py in (ROOT / "local-hub" / "app").glob("*.py"):
    datas.append((str(_py), "local-hub/app"))
datas += collect_data_files("webview")
datas += collect_data_files("certifi")

hiddenimports = [
    "app.splash",
    "app.tray",
    "shared",
    "shared.schemas",
    "shared.vin",
    "shared.parsers",
    "shared.dates",
    "shared.crops",
    "shared.receipts",
    "shared.version",
    "dotenv",
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "websockets",
    "fastapi",
    "fastapi.middleware.cors",
    "fastapi.staticfiles",
    "starlette",
    "starlette.staticfiles",
    "python_multipart",
    "multipart",
    "httpx",
    "httpcore",
    "anyio",
    "anyio._backends._asyncio",
    "pydantic",
    "pydantic_core",
    "pymupdf",
    "PIL",
    "numpy",
    "pystray",
    "pystray._win32",
    # Explicit Windows-only webview modules (avoids webview.__pyinstaller pulling
    # PyInstaller -> setuptools/pkg_resources startup hooks) (#74)
    "webview",
    "webview._version",
    "webview.dom",
    "webview.dom.classlist",
    "webview.dom.dom",
    "webview.dom.element",
    "webview.dom.event",
    "webview.dom.propsdict",
    "webview.errors",
    "webview.event",
    "webview.guilib",
    "webview.http",
    "webview.localization",
    "webview.menu",
    "webview.models",
    "webview.platforms",
    "webview.platforms.edgechromium",
    "webview.platforms.win32",
    "webview.platforms.winforms",
    "webview.screen",
    "webview.state",
    "webview.util",
    "webview.window",
    "clr",
    "pythonnet",
]

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "cv2",
    # Packaging/dev bloat that triggers heavy startup runtime hooks (#74)
    "PyInstaller",
    "setuptools",
    "pkg_resources",
    "distutils",
    "pygments",
    "unittest",
    "pydoc_data",
    "watchfiles",
    "yaml",
    # Unused cross-platform webview backends
    "webview.__pyinstaller",
    "webview.platforms.android",
    "webview.platforms.cef",
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.mshtml",
    "webview.platforms.qt",
]

a = Analysis(
    [str(ROOT / "desktop-app" / "app" / "main.py")],
    pathex=[str(ROOT), str(ROOT / "desktop-app")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)


def _keep_toc_entry(entry) -> bool:
    """Drop unused large model/header/codec artifacts from COLLECT (#74).

    Note: pywebview's edgechromium.py unconditionally calls interop_dll_path() for
    'win-arm64', 'win-x64', and 'win-x86' at import time, so those tiny runtime folders
    (~262 KB total) must remain present.
    """
    dest = str(entry[0]).replace("\\", "/").lower()
    src = str(entry[1]).replace("\\", "/").lower() if len(entry) > 1 else ""
    dropped_prefixes = (
        "pymupdf/layout/",
        "pymupdf/mupdf-devel/",
    )
    if any(dest.startswith(p) for p in dropped_prefixes):
        return False
    dropped_names = (
        "pywebview-android.jar",
    )
    if any(dest.endswith(n) for n in dropped_names):
        return False
    if "pil/_avif" in dest or "pil/_avif" in src:
        return False
    return True


a.datas = [entry for entry in a.datas if _keep_toc_entry(entry)]
a.binaries = [entry for entry in a.binaries if _keep_toc_entry(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JeffAutomation",
    icon=str(ROOT / "assets" / "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="JeffAutomation",
)
