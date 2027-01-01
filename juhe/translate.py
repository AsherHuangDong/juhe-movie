"""中文译文：复用 OverTranslate 的 Google 标准免密钥通道。

只翻译界面展示用的标题/简介/标签，原文继续留在 ``title``/``desc`` 里，
搜索、去重、换源匹配和复制链接都不受影响。翻译失败只退回原文，
不把网络问题变成详情页错误。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Dict, Iterable, List, Sequence

import requests

GOOGLE_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
TARGET_LANGUAGE = "zh-CN"
MAX_BATCH = 12
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
# 至少一个完整英文/拉丁词才值得翻译；纯番号、数字、标点跳过。
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_CODE_ONLY_RE = re.compile(r"^[A-Za-z0-9]{2,12}[-_ ]?\d{2,6}$")
_BRACKET_RE = re.compile(r"\[[^\]]*\]")


def needs_translation(text: str) -> bool:
    """判断一段展示文本是否需要译成中文。

    含假名一律翻译；中文占比高且没有假名的不翻；纯番号/数字不翻。
    """
    value = " ".join(str(text or "").split())
    if not value:
        return False
    if _KANA_RE.search(value):
        return True
    code_only = _BRACKET_RE.sub(" ", value).strip()
    if _CODE_ONLY_RE.match(code_only):
        return False
    if not _LATIN_WORD_RE.search(value):
        return False
    cjk = len(_CJK_RE.findall(value))
    # 含两个以上汉字且没有假名，视为已经是中文标题；不要因为夹了英文番号
    # 或 4K 标记就再翻一遍。
    return cjk < 2


class GoogleTranslator:
    """带内存 + 落盘缓存的 Google 标准翻译。

    ``cache_path`` 为 None 时只在内存缓存（测试用）。任何异常都吞掉并
    返回空结果，让界面继续显示原文；不会阻断片源发现或详情加载。
    """

    def __init__(self, cache_path: str | None = None, enabled: bool = True,
                 timeout: float = 12.0) -> None:
        self.cache_path = str(cache_path or "")
        self.enabled = bool(enabled)
        self.timeout = float(timeout)
        self._cache: Dict[str, str] = {}
        self._lock = threading.RLock()
        self.last_error = ""
        self._load()

    def _load(self) -> None:
        if not self.cache_path or not os.path.isfile(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            items = raw.get("items") if isinstance(raw, dict) else None
            if isinstance(items, dict):
                self._cache = {str(k): str(v) for k, v in items.items() if v}
        except Exception:  # noqa: BLE001
            self._cache = {}

    def _save(self) -> None:
        if not self.cache_path:
            return
        try:
            parent = os.path.dirname(os.path.abspath(self.cache_path))
            os.makedirs(parent, exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"target": TARGET_LANGUAGE, "items": self._cache},
                          fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.cache_path)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _key(text: str) -> str:
        return f"{TARGET_LANGUAGE}\t{text}"

    def translate(self, text: str) -> str:
        value = " ".join(str(text or "").split())
        return self.translate_many([value]).get(value, "")

    def translate_many(self, texts: Iterable[str]) -> Dict[str, str]:
        """批量翻译；返回 {原文: 中文译文}，不需要/未成功的原文不出现。"""
        if not self.enabled:
            return {}
        wanted: List[str] = []
        for raw in texts:
            value = " ".join(str(raw or "").split())
            if value and needs_translation(value) and value not in wanted:
                wanted.append(value)
        if not wanted:
            return {}
        out: Dict[str, str] = {}
        pending: List[str] = []
        with self._lock:
            for value in wanted:
                hit = self._cache.get(self._key(value))
                if hit:
                    out[value] = hit
                else:
                    pending.append(value)
        changed = False
        for start in range(0, len(pending), MAX_BATCH):
            chunk = pending[start:start + MAX_BATCH]
            got = self._request_chunk(chunk)
            if got:
                with self._lock:
                    for src, dst in got.items():
                        if not dst:
                            continue
                        out[src] = dst
                        self._cache[self._key(src)] = dst
                        changed = True
        if changed:
            self._save()
        return out

    def _request_chunk(self, chunk: Sequence[str]) -> Dict[str, str]:
        lines = [str(x).replace("\r", " ").replace("\n", " ").strip() for x in chunk]
        query = "\n".join(lines)
        params = {"client": "gtx", "sl": "auto", "tl": TARGET_LANGUAGE,
                  "dt": "t", "q": query}
        response = None
        for attempt in range(2):
            try:
                response = requests.get(
                    GOOGLE_ENDPOINT, params=params, timeout=self.timeout,
                    headers={"User-Agent": _UA},
                )
                if response.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(0.4)
                    continue
                response.raise_for_status()
                break
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)[:200]
                response = None
                if attempt == 0:
                    time.sleep(0.25)
        if response is None:
            return {}
        try:
            body = response.json()
            segments = body[0] if isinstance(body, list) and body else []
            if not isinstance(segments, list):
                return {}
            translated = "".join(
                str(seg[0] or "") for seg in segments
                if isinstance(seg, list) and seg
            )
            lines_out = [x.strip() for x in translated.splitlines()]
            out: Dict[str, str] = {}
            if len(lines_out) == len(lines):
                for src, dst in zip(lines, lines_out):
                    if dst and dst != src:
                        out[src] = dst
                if len(out) == len(lines):
                    return out
            # 分段数量对不上时用每段自带的原文回填，避免错位。
            for seg in segments:
                if not isinstance(seg, list) or len(seg) < 2:
                    continue
                src = " ".join(str(seg[1] or "").split())
                dst = " ".join(str(seg[0] or "").split())
                if src in lines and dst and dst != src:
                    out[src] = dst
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:200]
            return {}
