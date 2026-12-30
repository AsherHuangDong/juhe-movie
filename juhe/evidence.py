"""体检证据：错误分类、脱敏与离线样本回放。

体检环节失败时，除了原始错误文本，还要落一个互斥的 `errorClass`，把故障归到
下面四类之一，不允许含糊归为“未知”：

- ``network``：DNS / 连接 / 超时 / TLS 握手等本机到站点之间连不通的问题；
- ``http``：请求到达了站点，但返回非 2xx 状态码（4xx / 5xx）；
- ``parse``：页面或接口结构、正则 / 选择器 / 字段对不上，内容为空或缺字段；
- ``dependency``：缺可选第三方库或缺外部工具（ffmpeg 等），不是站点的问题。

本模块只做离线可复核的分类与样本回放，不参与片源适配器的抓取链路。
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ERROR_CLASSES = ("network", "http", "parse", "dependency")

# 明确属于“页面 / 接口结构对不上”的异常类型名。
_PARSE_EXC_NAMES = {
    "KeyError", "IndexError", "AttributeError", "TypeError", "ValueError",
    "JSONDecodeError", "json.decoder.JSONDecodeError",
}

_PARSE_KEYWORDS = (
    "不是 json", "decode", "格式异常", "结构可能变了", "结构变了", "字段",
    "为空", "返回为空", "空数据", "没有选集", "没有可播放", "播放地址",
    "播放列表", "没有可用子列表", "缺少分片", "播放列表没有分片",
    "不是图片", "video_id", "videourl", "标题", "作品 id", "短剧 id", "剧集 id",
)

# 隐私 / 签名类查询参数：落盘样本前整体去掉，不写进仓库。
_PRIVACY_QUERY_KEYS = {
    "token", "sign", "signature", "cookie", "session", "sid", "uid", "auth",
    "secret", "nonce", "expires", "key", "t", "access_token",
}

# 异常类型名 → 直接归 network（连接 / 超时 / DNS / 代理 / TLS）。
_NETWORK_EXC_NAMES = {
    "ConnectionError", "Timeout", "TimeoutError", "SSLError", "ProxyError",
    "NameResolutionError", "DNSLookupError", "ConnectTimeout", "ReadTimeout",
    "ChunkedEncodingError", "ConnectionResetError", "BrokenPipeError",
}

_NETWORK_KEYWORDS = (
    "timed out", "timeout", "connection refused", "connection reset",
    "connection aborted", "connection reset by peer", "max retries exceeded",
    "could not resolve host", "getaddrinfo", "name or service not known",
    "unexpected_eof", "eof while reading", "ssl", "handshake", "proxyerror",
    "network is down", "no route to host", "unreachable", "10054", "10061",
    "10060", "11001", "11004",
)

_HTTP_KEYWORDS = (
    "forbidden", "unauthorized", "too many requests", "bad gateway",
    "service unavailable", "gateway timeout", "upstream denied", "status code",
)

_DEP_KEYWORDS = (
    "no module named", "cannot import name", "modulenotfound", "importerror",
    "ffmpeg", "ffprobe", "不是内部或外部命令", "找不到指定的程序",
)

_HTTP_STATUS_RE = re.compile(r"http\s+(\d{3})", re.IGNORECASE)


def _network_exception_types() -> tuple:
    """延迟取 requests 异常类型，避免本模块导入期强依赖 requests。"""
    try:
        import requests
        return (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                requests.exceptions.SSLError, requests.exceptions.ProxyError)
    except Exception:  # noqa: BLE001
        return ()


def classify_error(exc: BaseException) -> str:
    """把一个异常归到 ``network / http / parse / dependency`` 之一。

    判定顺序固定为 dependency → network → http → parse → dependency 兜底：
    先看异常类型与消息关键词；任何无法识别的异常一律落 ``dependency``，
    不会返回“未知”。同一异常只命中首个匹配分类，四类互斥。
    """
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        return "dependency"

    name = type(exc).__name__
    qualname = f"{type(exc).__module__}.{name}"
    text = str(exc) or ""
    low = text.lower()

    # dependency：缺可选库 / 缺外部工具。
    if name in {"FileNotFoundError", "MissingExecutableError", "OSError"} and \
            any(k in low for k in ("ffmpeg", "ffprobe")):
        return "dependency"
    if any(k in low for k in _DEP_KEYWORDS):
        return "dependency"

    # network：连接层问题（类型优先，其次消息关键词）。
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "network"
    if isinstance(exc, _network_exception_types()):
        return "network"
    if name in _NETWORK_EXC_NAMES:
        return "network"
    if any(k in low for k in _NETWORK_KEYWORDS):
        return "network"

    # http：非 2xx 状态码（requests 抛出的 HTTPError，或消息里带 HTTP 三位状态码）。
    try:
        import requests
        if isinstance(exc, requests.exceptions.HTTPError):
            return "http"
    except Exception:  # noqa: BLE001
        pass
    if _HTTP_STATUS_RE.search(low) or any(k in low for k in _HTTP_KEYWORDS):
        return "http"

    # parse：页面 / 接口结构、字段、JSON 解码对不上。
    if name in _PARSE_EXC_NAMES or qualname in _PARSE_EXC_NAMES:
        return "parse"
    if any(k in low for k in _PARSE_KEYWORDS):
        return "parse"

    # 兜底：识别不出来的一律判 dependency，不留“未知”。
    return "dependency"


def ensure_classified(exc: BaseException) -> BaseException:
    """给异常挂上 ``errorClass`` 分类；已有分类不覆盖。返回原异常对象。"""
    if not hasattr(exc, "errorClass"):
        try:
            exc.errorClass = classify_error(exc)
        except Exception:  # noqa: BLE001 分类本身出错也不能再抛
            exc.errorClass = "dependency"
    return exc


def summarize_error_classes(failures: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总失败环节：四类计数 + 每条失败落在哪个环节。

    ``failures`` 的每一项至少要有 ``stage`` 和 ``errorClass``；``source_id`` /
    ``source_name`` 可选。分类不在四类枚举内的项直接忽略，保证汇总与环节行
    使用同一套互斥分类。
    """
    counts = {name: 0 for name in ERROR_CLASSES}
    rows: List[Dict[str, str]] = []
    for item in failures or []:
        if not isinstance(item, dict):
            continue
        error_class = str(item.get("errorClass") or "")
        if error_class not in ERROR_CLASSES:
            continue
        counts[error_class] += 1
        rows.append({
            "source_id": str(item.get("source_id") or ""),
            "source_name": str(item.get("source_name") or ""),
            "stage": str(item.get("stage") or ""),
            "errorClass": error_class,
        })
    return {"counts": counts, "failures": rows}


# ---------------------------------------------------------------- 脱敏工具

def redact_url(url: str) -> str:
    """去掉 URL 里的隐私 / 签名查询参数；样本里只保留 scheme + host + path。"""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

    parts = urlsplit(url or "")
    if not parts.scheme:
        return url or ""
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in _PRIVACY_QUERY_KEYS]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(kept), ""))


def redact_text(text: str) -> str:
    """把文本里的 token / 签名类键值替换成占位，避免写进仓库样本。"""
    if not text:
        return ""
    pattern = re.compile(
        r"(?i)(token|signature|sign|secret|cookie|sessionid|access_token)"
        r"=([^\s&\"']+)")
    return pattern.sub(r"\1=<redacted>", text)


# ---------------------------------------------------------------- 样本回放

def _reconstruct_exception(sample: Dict[str, Any]) -> BaseException:
    """按样本里保存的异常类型名 + 脱敏消息重建异常，交给分类器判定。"""
    etype = str(sample.get("exception_type") or "RuntimeError")
    msg = str(sample.get("error") or "")
    try:
        import requests
        if etype in ("ConnectionError",):
            return requests.exceptions.ConnectionError(msg)
        if etype in ("Timeout", "ReadTimeout", "ConnectTimeout"):
            return requests.exceptions.Timeout(msg)
        if etype == "SSLError":
            return requests.exceptions.SSLError(msg)
        if etype == "HTTPError":
            return requests.exceptions.HTTPError(msg)
    except Exception:  # noqa: BLE001
        pass
    if etype == "ModuleNotFoundError":
        return ModuleNotFoundError(msg)
    if etype == "KeyError":
        return KeyError(msg)
    if etype == "JSONDecodeError":
        return json.JSONDecodeError(msg, "", 0)
    if etype == "ValueError":
        return ValueError(msg)
    return RuntimeError(msg)


def replay_sample(sample: Dict[str, Any]) -> Dict[str, Any]:
    """回放单条脱敏故障样本，返回与体检环节行同构的证据记录。"""
    exc = _reconstruct_exception(sample)
    error_class = classify_error(exc)
    expected = (sample.get("expected") or {}).get("errorClass")
    message = str(exc)
    prefix = f"{type(exc).__name__}: "
    if message.startswith(prefix):  # 样本消息里已带类型名，避免重复拼接
        message = message[len(prefix):]
    return {
        "id": sample.get("id", ""),
        "stage": sample.get("stage", ""),
        "ok": error_class == expected if expected else None,
        "error": f"{type(exc).__name__}: {message}"[:300],
        "errorClass": error_class,
        "expected": expected,
    }


def load_fixtures(fixture_dir: Path) -> List[Dict[str, Any]]:
    """读取目录下全部 ``*.json`` 故障样本（不含子目录）。"""
    samples: List[Dict[str, Any]] = []
    for path in sorted(Path(fixture_dir).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("_file", path.name)
            samples.append(data)
    return samples


def replay_fixtures(fixture_dir: Path) -> Dict[str, Any]:
    """回放目录下全部样本，汇总成可落盘的报告（不出网）。"""
    samples = load_fixtures(fixture_dir)
    results = [replay_sample(s) for s in samples]
    by_class: Dict[str, int] = {}
    for r in results:
        by_class[r["errorClass"]] = by_class.get(r["errorClass"], 0) + 1
    summary = summarize_error_classes([
        {"source_id": r["id"], "source_name": "离线样本",
         "stage": r["stage"], "errorClass": r["errorClass"]}
        for r in results
    ])
    return {
        "mode": "replay",
        "sample_count": len(results),
        "results": results,
        "errorClass_distribution": {k: by_class.get(k, 0) for k in ERROR_CLASSES},
        "errorClass_summary": summary,
        "ok": all(r["ok"] for r in results),
    }
