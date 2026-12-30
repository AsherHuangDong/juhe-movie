"""本地应用日志：只落本机，供错误卡片和排障入口直接打开。

日志不包含 Cookie / token / 播放签名；写入前统一脱敏查询参数。
"""

from __future__ import annotations

import os
import re
import threading
import time

from .config import DATA_DIR
from .evidence import classify_error

LOG_FILE = os.path.join(DATA_DIR, "juhe_app.log")
_MAX_BYTES = 2 * 1024 * 1024
_LOCK = threading.RLock()

_PRIVATE_RE = re.compile(
    r"(?i)\b(token|sign|signature|cookie|session|sid|uid|auth|secret|nonce|expires|key)=([^&\s]+)"
)


def log_path() -> str:
    return LOG_FILE


def _scrub(text: str, limit: int = 4000) -> str:
    value = _PRIVATE_RE.sub(r"\1=***", str(text or ""))
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _rotate_locked() -> None:
    try:
        if os.path.getsize(LOG_FILE) <= _MAX_BYTES:
            return
    except OSError:
        return
    try:
        os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass


def ensure_log() -> str:
    """保证日志文件存在；启动时调用一次，错误卡片永远有可打开的路径。"""
    with _LOCK:
        try:
            os.makedirs(os.path.dirname(LOG_FILE) or ".", exist_ok=True)
            if not os.path.exists(LOG_FILE):
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] INFO app 启动\n")
        except OSError:
            # 数据目录本身不可写时，日志不能反过来阻断启动或下载错误收口。
            pass
    return LOG_FILE


def record(level: str, scope: str, message: object, error_class: str = "",
           context: str = "") -> str:
    """追加一条日志并返回路径；重启/切换日志时调用方总能拿到可打开的路径。"""
    with _LOCK:
        ensure_log()
        _rotate_locked()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        head = f"[{stamp}] {str(level or 'INFO').upper()} {scope or 'app'}"
        if error_class:
            head += f" errorClass={error_class}"
        line = f"{head}\n  {_scrub(message)}"
        if context:
            line += f"\n  context: {_scrub(context, 1000)}"
        line += "\n"
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            # 日志写不进去不能反过来打断业务；路径仍然返回给界面展示。
            pass
    return LOG_FILE


def record_exception(scope: str, error: object, context: str = "") -> str:
    """记录一次可行动错误，自动补 errorClass，界面与体检证据用同一分类。"""
    exc = error if isinstance(error, BaseException) else RuntimeError(str(error or ""))
    error_class = str(getattr(exc, "errorClass", "") or "") or classify_error(exc)
    return record("ERROR", scope, exc, error_class=error_class, context=context)
