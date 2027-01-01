"""文件定位：在系统文件管理器里选中具体文件，而不是只打开目录。"""

from __future__ import annotations

import os
import sys


def reveal_in_explorer(path: str) -> bool:
    """打开文件管理器并选中 ``path``；文件不存在时返回 False。

    Windows 用 ShellExecuteW 的 ``/select,``，路径不需要拼 shell 命令；
    其他平台退化为打开所在目录。只读操作，不移动、不删除文件。
    """
    target = os.path.abspath(os.path.normpath(str(path or "")))
    if not target or not os.path.exists(target):
        return False
    if sys.platform.startswith("win"):
        try:
            import ctypes

            args = f'/select,"{target}"'
            result = ctypes.windll.shell32.ShellExecuteW(
                None, "open", "explorer.exe", args, None, 1)
            return bool(result)
        except Exception:  # noqa: BLE001 文件管理器打不开时退回目录
            pass
    folder = target if os.path.isdir(target) else os.path.dirname(target)
    opener = getattr(os, "startfile", None)
    if opener is None:
        return False
    try:
        opener(folder)
        return True
    except OSError:
        return False
