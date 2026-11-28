# -*- mode: python ; coding: utf-8 -*-
"""Windows 固定底座 PyInstaller onedir 配置。
外置业务包 app_bundle/ 不打进冻结目录，而是放在可执行文件同级目录，
后续界面和业务模块迭代只需替换 app_bundle/ 文件夹，无需重新打包 EXE。
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project_root = Path(SPEC).resolve().parents[1]

datas, binaries, hiddenimports = [], [], []
for pkg in ("DrissionPage", "uvicorn", "fastapi", "starlette", "pydantic", "openpyxl", "multipart"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

hiddenimports += [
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
    "python_multipart",
    "email.mime.multipart",
    "email.mime.text",
]

a = Analysis(
    [str(project_root / "apps" / "local_hub" / "__main__.py")],
    pathex=[str(project_root), str(project_root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "tkinter", "matplotlib", "pandas"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ECPLocalHub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ECPLocalHub_Windows",
)
