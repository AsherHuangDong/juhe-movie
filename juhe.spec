# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包入口（one-dir，便携发布）。

构建：
    python -m PyInstaller --noconfirm --clean juhe.spec
"""

from pathlib import Path

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "juhe.ico"), "."),
    (str(ROOT / "juhe_icon.png"), "."),
    (str(ROOT / "juhe_icon256.png"), "."),
    (str(ROOT / "juhe" / "sites" / "specs"), "juhe/sites/specs"),
]

hiddenimports = [
    "youzi_dl",
    "youzi_api",
    "jy_core",
    "juhe_discover",
    "Crypto.Cipher.AES",
    "Crypto.Util.Padding",
]

a = Analysis(
    [str(ROOT / "juhe_app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="聚合影库",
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
    icon=str(ROOT / "juhe.ico"),
    version=str(ROOT / "scripts" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="聚合影库",
)
