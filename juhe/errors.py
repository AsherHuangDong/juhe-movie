"""把适配器和网络层抛出的技术异常翻译成用户能行动的话。

界面只负责展示 `title/hint`，原始异常留在 `detail` 里，由用户按需展开。
文案不再单独维护一套 tls/timeout/auth 分类，而是直接由体检证据使用的
`errorClass`（network/http/parse/dependency）派生，保证界面和报告说法一致。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Tuple

from .evidence import ERROR_CLASSES, classify_error


# 四类错误各一句人话；标题先说“是哪一类”，提示只给下一步动作。
ERROR_COPY: Dict[str, Tuple[str, str]] = {
    "network": (
        "网络连接失败",
        "检查本机网络、DNS 或代理，再重试一次；多次失败可跳过这个源或换源。",
    ),
    "http": (
        "站点拒绝了请求",
        "请求已到达站点但返回 4xx/5xx；401/403 先查登录或会话，429/5xx 等限流或站点恢复后再试。",
    ),
    "parse": (
        "站点可能改版",
        "先重试一次；持续出现说明页面或接口结构变了，到片源页做体检，必要时更新适配器。",
    ),
    "dependency": (
        "本机缺少运行组件",
        "缺少可选依赖或外部工具（例如 ffmpeg），不是站点的问题；补齐依赖后再试。",
    ),
}


@dataclass(frozen=True)
class ErrorInfo:
    errorClass: str
    title: str
    hint: str
    detail: str


def _error_class(error: object) -> str:
    """优先采用异常上已挂的 errorClass，否则走同一套分类器。"""
    attached = str(getattr(error, "errorClass", "") or "")
    if attached in ERROR_CLASSES:
        return attached
    exc = error if isinstance(error, BaseException) else RuntimeError(str(error or ""))
    return classify_error(exc)


def humanize_error(error: object) -> ErrorInfo:
    raw = str(error or "").strip()
    error_class = _error_class(error)
    title, hint = ERROR_COPY[error_class]
    low = raw.lower()
    # HTTP 这一类里，权限/限流/站点故障的下一步动作不同，先按状态码拆开；
    # errorClass 仍保持 http，体检报告与界面分类口径不变。
    if error_class == "http":
        if re.search(r"\b(401|403)\b", low) or any(
                k in low for k in ("forbidden", "unauthorized", "permission denied",
                                   "access is denied", "登录", "会话过期", "无权限")):
            title = "权限不足或登录失效"
            hint = "站点拒绝访问：先检查登录态、Cookie 或会话是否过期，更新后重试；仍失败就换源。"
        elif re.search(r"\b429\b", low) or "too many requests" in low or "rate limit" in low:
            title = "站点限流"
            hint = "请求太频繁：等限流窗口过去再重试，或先换一个源。"
        elif re.search(r"\b5\d\d\b", low) or any(
                k in low for k in ("bad gateway", "service unavailable", "gateway timeout")):
            title = "站点暂时故障"
            hint = "站点自身返回 5xx：稍后重试或换源；连续出现可到片源页做体检。"
    # 目标目录不可写 / 磁盘满不是站点问题，但也不能只说“缺组件”；
    # 保留 evidence 的四类 errorClass，界面额外给可执行的本地处置话术。
    if isinstance(error, PermissionError) or "permission denied" in low or \
            "access is denied" in low or "拒绝访问" in raw or "errno 13" in low:
        title = "目标目录不可写"
        hint = "当前下载/片库目录没有写权限；换到可写目录，或给该目录授予写权限后重试。"
    elif "no space left" in low or "磁盘空间不足" in raw or "not enough space" in low:
        title = "磁盘空间不足"
        hint = "目标磁盘剩余空间不够；清理空间或换一个剩余空间更大的目录后重试。"
    elif "目标文件不存在" in raw or "文件缺失" in raw:
        title = "下载文件没有生成"
        hint = "下载线程报告完成，但目标文件不存在或为空；点重试重新下载，仍失败请换一个下载目录。"
    detail = re.sub(r"\s+", " ", raw).strip()
    return ErrorInfo(errorClass=error_class, title=title, hint=hint,
                     detail=detail[:800])
