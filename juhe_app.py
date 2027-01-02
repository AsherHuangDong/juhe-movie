"""聚合影库 4.0 启动入口。

用法：
    pythonw juhe_app.py        # 无控制台窗口运行
    python  juhe_app.py        # 调试
    python  juhe_app.py --version
    python  juhe_app.py --self-test
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

# QtMultimedia 的 HLS/AES 支持来自 FFmpeg 后端，显式指定避免走系统私有后端
os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _use_utf8_console() -> None:
    """CI/重定向环境默认可能是 cp1252，中文版本号会直接抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _self_test() -> int:
    """打包后自检：核心模块、数据目录和片源适配器都能加载。"""
    import tempfile

    import Crypto
    import PySide6
    import requests

    from juhe.config import DATA_DIR
    from juhe.version import VERSION

    import jy_core  # noqa: F401
    import juhe_discover  # noqa: F401
    import youzi_api  # noqa: F401
    import youzi_dl  # noqa: F401
    from juhe import content, diagnostics, health, history, playback  # noqa: F401
    from juhe.sites.modules import yeguo, youzi  # noqa: F401
    from juhe.ui import player  # noqa: F401

    probe = os.path.join(DATA_DIR, ".juhe_write_test")
    with open(probe, "w", encoding="utf-8") as fh:
        fh.write("ok")
    os.remove(probe)
    print(f"聚合影库 {VERSION}")
    print(f"PySide6 {PySide6.__version__}")
    print(f"requests {requests.__version__}")
    print(f"pycryptodome {Crypto.__version__}")
    print(f"data_dir {DATA_DIR}")
    from juhe.downloads import ffmpeg_path

    ff = ffmpeg_path()
    if ff:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            ver = subprocess.run([ff, "-version"], capture_output=True, text=True,
                                 timeout=15, creationflags=flags)
            line = (ver.stdout or "").splitlines()[0] if ver.stdout else ff
        except Exception:  # noqa: BLE001
            line = ff
        print(f"ffmpeg {line}")
    else:
        print("ffmpeg not found")
    print("self-test ok")
    return 0


def main() -> int:
    _use_utf8_console()
    args = set(sys.argv[1:])
    from juhe.version import APP_NAME, VERSION

    if "--version" in args:
        print(f"{APP_NAME} {VERSION}")
        return 0
    if "--self-test" in args:
        return _self_test()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JuheMovie.Native.Qt")
    except Exception:  # noqa: BLE001
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("juhe")
    icon_path = os.path.join(HERE, "juhe.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    from juhe.ui.main import MainWindow
    from juhe.ui.copytext import install_text_copy
    from juhe.applog import ensure_log, record

    install_text_copy(app)
    ensure_log()
    record("INFO", "app", f"启动 {VERSION}", context=HERE)

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
