"""把阻塞调用（网络解析、图片下载）丢到后台线程，回调回到 GUI 线程。"""

from __future__ import annotations

import itertools
import threading
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal


class _Bridge(QObject):
    done = Signal(int, object, str)

    def __init__(self) -> None:
        super().__init__()
        self._hooks: dict[int, tuple[Callable, Optional[Callable]]] = {}
        self._ids = itertools.count(1)

    def run(self, fn: Callable, on_ok: Callable, on_err: Optional[Callable] = None) -> int:
        token = next(self._ids)
        self._hooks[token] = (on_ok, on_err)

        def emit(payload, error: str) -> None:
            try:
                self.done.emit(token, payload, error)
            except RuntimeError:
                # 应用已退出、Bridge 已销毁，后台线程不能再往已删除的 QObject 发信号。
                return

        def worker() -> None:
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                emit(None, f"{exc}")
                return
            emit(result, "")

        threading.Thread(target=worker, daemon=True).start()
        return token

    def _dispatch(self, token: int, result: object, error: str) -> None:
        hooks = self._hooks.pop(token, None)
        if not hooks:
            return
        on_ok, on_err = hooks
        if error:
            if on_err:
                on_err(error)
            return
        on_ok(result)


bridge = _Bridge()


def _on_done(token: int, result: object, error: str) -> None:
    bridge._dispatch(token, result, error)


bridge.done.connect(_on_done)


def run_async(fn: Callable, on_ok: Callable, on_err: Optional[Callable] = None) -> None:
    bridge.run(fn, on_ok, on_err)
