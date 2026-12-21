# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for standalone portable JeffAutomation.exe (Issue #17)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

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
    "webview",
    "webview.platforms.edgechromium",
    "clr",
    "pythonnet",
]
hiddenimports += collect_submodules("webview")

a = Analysis(
    [str(ROOT / "desktop-app" / "app" / "main.py")],
    pathex=[str(ROOT), str(ROOT / "desktop-app")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "cv2"],
    noarchive=False,
)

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
