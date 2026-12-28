# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件发布入口。

构建：
    python -m PyInstaller --noconfirm --clean juhe_onefile.spec

产物是一个可直接双击的 Windows 单文件 exe；设置/历史/片源等数据写在
exe 所在目录（不是 PyInstaller 的临时解包目录）。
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
    a.binaries,
    a.datas,
    [],
    exclude_binaries=False,
    name="juhe-movie",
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
