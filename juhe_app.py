"""聚合影库 4.0 启动入口。

用法：
    pythonw juhe_app.py        # 无控制台窗口运行
    python  juhe_app.py        # 调试
"""

from __future__ import annotations

import ctypes
import os
import sys

# QtMultimedia 的 HLS/AES 支持来自 FFmpeg 后端，显式指定避免走系统私有后端
os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def main() -> int:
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
    app.setApplicationName("聚合影库")
    app.setApplicationDisplayName("聚合影库")
    app.setOrganizationName("juhe")
    icon_path = os.path.join(HERE, "juhe.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    from juhe.ui.main import MainWindow
    from juhe.ui.copytext import install_text_copy

    install_text_copy(app)

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
