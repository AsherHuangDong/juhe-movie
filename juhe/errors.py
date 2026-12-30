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


# 四类错误各一句人话；标题只描述“哪里坏了”，提示只给下一步动作。
ERROR_COPY: Dict[str, Tuple[str, str]] = {
    "network": (
        "连不上片源",
        "本机到站点的网络、DNS 或安全连接没有建立，重试一次；多次失败可先跳过这个源。",
    ),
    "http": (
        "片源返回了错误状态",
        "请求已经到达站点，但站点返回 4xx/5xx；可能需要登录、被限流或站点自身故障，稍后重试或换源。",
    ),
    "parse": (
        "片源内容解析失败",
        "页面或接口结构和预期对不上，可能站点改版或缺字段；重试一次，持续出现请检查片源。",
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
