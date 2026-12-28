"""目录服务：对上提供“多源聚合”，对下只依赖适配器。"""

from __future__ import annotations

import concurrent.futures
import threading
from typing import Dict, List, Tuple

from .config import Settings
from .domain import CatalogPage, Episode, PlaySpec, Source, TitleDetail
from .sites import adapter_for


class CatalogService:
    """片源适配器缓存在这里；片源增删后调用 refresh() 重建。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._sources: List[Source] = []
        self._adapters: Dict[str, object] = {}
        self._resolve_locks: Dict[str, threading.Lock] = {}
        self.refresh()

    def refresh(self) -> None:
        with self._lock:
            self._sources = self._settings.load_sources()
            self._adapters = {s.id: adapter_for(s) for s in self._sources}

    # ---- 片源 ----
    def sources(self, include_disabled: bool = False) -> List[Source]:
        with self._lock:
            return [s for s in self._sources if include_disabled or s.enabled]

    def active(self) -> List[Source]:
        return self.sources()

    def adapters(self) -> Dict[str, object]:
        with self._lock:
            return dict(self._adapters)

    # ---- 聚合 ----
    def discover_all(self, sort: str = "updated", page: int = 1
                     ) -> List[Tuple[Source, CatalogPage, str]]:
        return self._fan_out(lambda ad: ad.discover(sort, page))

    def search_all(self, keyword: str, page: int = 1,
                   only: List[str] | None = None,
                   exclude: List[str] | None = None) -> List[Tuple[Source, CatalogPage, str]]:
        def run(ad):
            if only and ad.source.id not in only:
                return CatalogPage(sections=[], pages=1, page=page)
            if exclude and ad.source.id in exclude:
                return CatalogPage(sections=[], pages=1, page=page)
            return ad.search(keyword, page)
        return self._fan_out(run)

    def _fan_out(self, fn) -> List[Tuple[Source, CatalogPage, str]]:
        sources = self.active()
        out: List[Tuple[Source, CatalogPage, str]] = []
        if not sources:
            return out
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(sources))) as pool:
            futures = {}
            for src in sources:
                ad = self._adapter(src.id)
                futures[pool.submit(fn, ad)] = src
            for fut, src in futures.items():
                try:
                    out.append((src, fut.result(timeout=45), ""))
                except Exception as exc:  # noqa: BLE001
                    out.append((src, CatalogPage(sections=[], pages=1, page=1),
                                str(exc)[:500]))
        out.sort(key=lambda x: 0 if x[0].id == "yeguo" else 1)
        return out

    # ---- 单点 ----
    def _adapter(self, source_id: str, include_disabled: bool = False):
        with self._lock:
            ad = self._adapters.get(source_id)
            if ad is None and include_disabled:
                for src in self._sources:
                    if src.id == source_id:
                        ad = adapter_for(src)
                        self._adapters[source_id] = ad
                        break
        if ad is None:
            raise KeyError(f"未知片源：{source_id}")
        return ad

    def detail(self, source_id: str, url: str) -> TitleDetail:
        return self._adapter(source_id).detail(url)

    def resolve(self, source_id: str, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        # 同一片源串行解析：下一集预解析和用户手动切集可能同时发生，
        # 而部分站点适配器共用 requests.Session，不能并发读写登录态。
        with self._lock:
            source_lock = self._resolve_locks.setdefault(source_id, threading.Lock())
        with source_lock:
            return self._adapter(source_id).resolve(episode, line, quality)

    def cover_bytes(self, source_id: str, url: str) -> bytes:
        """封面字节；站点若对图片整体加密，由适配器负责还原。"""
        try:
            return self._adapter(source_id, True).fetch_cover(url)
        except Exception:  # noqa: BLE001
            import requests

            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            r.raise_for_status()
            return r.content
