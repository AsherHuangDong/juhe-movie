"""把适配器和网络层抛出的技术异常翻译成用户能行动的话。

界面只负责展示 `title/hint`，原始异常留在 `detail` 里，由用户按需展开。
这样搜索失败不会再出现一整段 `HTTPConnectionPool(...) Max retries exceeded`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorInfo:
    kind: str
    title: str
    hint: str
    detail: str


def _has(text: str, *needles: str) -> bool:
    return any(n in text for n in needles)


def humanize_error(error: object) -> ErrorInfo:
    raw = str(error or "").strip()
    low = raw.lower()

    if _has(low, "ssl", "ssleo", "certificate verify", "wrong version number"):
        kind = "tls"
        title = "片源连接被中断"
        hint = "安全连接没有建立起来，通常是网络或站点证书问题。稍后重试；多次失败可先停用这个源。"
    elif _has(low, "timeout", "timed out", "read timeout"):
        kind = "timeout"
        title = "片源响应太慢"
        hint = "等待超时，可能是网络波动或站点繁忙。重试一次通常就能恢复。"
    elif _has(low, "max retries exceeded", "connectionpool", "connection refused",
              "connection aborted", "connection reset", "failed to establish"):
        kind = "network"
        title = "连不上这个片源"
        hint = "本机网络或站点暂时不可达。可以重试，或先跳过这个源用其它源。"
    elif _has(low, "http 401", "http 403", "unauthorized", "forbidden"):
        kind = "auth"
        title = "片源拒绝了请求"
        hint = "可能需要登录或站点限制了访问。重试无效时，去片源页检查会话或换源。"
    elif _has(low, "http 429", "too many requests"):
        kind = "rate"
        title = "片源请求太频繁"
        hint = "站点暂时限流。等一会儿再重试，或先跳过这个源。"
    elif _has(low, "http 5", "bad gateway", "service unavailable", "gateway timeout"):
        kind = "server"
        title = "片源服务暂时异常"
        hint = "站点自身返回了错误。稍后重试，或先用其它源。"
    elif _has(low, "json", "decode", "expecting value"):
        kind = "format"
        title = "片源返回的内容看不懂"
        hint = "接口格式可能变了。重试一次；持续出现时需要在片源页检查站点。"
    elif _has(low, "keyerror", "indexerror", "attributeerror", "typeerror"):
        kind = "format"
        title = "片源页面结构变了"
        hint = "解析不到预期字段。可以重试，或先去片源页确认站点是否改版。"
    elif _has(low, "没有找到", "为空", "not found", "404"):
        kind = "empty"
        title = "没有找到可用内容"
        hint = "换一个关键词或翻页试试，也可以切换到其它片源。"
    elif not raw:
        kind = "unknown"
        title = "片源暂时不可用"
        hint = "没有拿到具体原因。重试一次，或先跳过这个源。"
    else:
        kind = "unknown"
        title = "片源暂时不可用"
        hint = "可以重试；如果一直失败，先跳过这个源用其它源。"

    detail = re.sub(r"\s+", " ", raw).strip()
    return ErrorInfo(kind=kind, title=title, hint=hint, detail=detail[:800])
