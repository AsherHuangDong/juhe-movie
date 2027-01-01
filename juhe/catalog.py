"""目录服务：对上提供“多源聚合”，对下只依赖适配器。"""

from __future__ import annotations

import concurrent.futures
import math
import re
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

from .categories import ALL, normalize_category
from .config import Settings
from .content import ContentStore, normalize_title
from .domain import CatalogItem, CatalogPage, Episode, PlaySpec, Section, Source, TitleDetail
from .sites import adapter_for


def _episode_count(item: CatalogItem) -> int:
    """从适配器显式字段或“全80集/更新至12集”里拿集数；拿不到就是 0。"""
    raw = str((item.extra or {}).get("episode_count") or "")
    if raw.isdigit():
        return int(raw)
    m = re.search(r"(\d+)\s*集", item.sub or "")
    return int(m.group(1)) if m else 0


def _merge_variants(card: CatalogItem, incoming: CatalogItem) -> None:
    """把同作品的另一个片源入口并进已有卡片，保留最完整的源作为默认。"""
    seen = {(v.source_id, v.url) for v in card.variants}
    if (incoming.source_id, incoming.url) not in seen:
        card.variants.append(incoming)
    variants = list(card.variants) or [card]
    # 集数多的更完整；同集数按片源配置顺序稳定排序。
    variants.sort(key=lambda v: (-_episode_count(v), str(v.source_id)))
    best = variants[0]
    base_sub = str((best.extra or {}).get("_base_sub") or best.sub or "")
    for v in variants:
        v.extra.setdefault("_base_sub", str(v.sub or ""))
    if len(variants) > 1:
        best.sub = f"{len(variants)} 源 · {base_sub}" if base_sub else f"{len(variants)} 源"
    else:
        best.sub = base_sub
    best.variants = variants
    # 让卡片对象本身变成“默认源”的内容，但 variants 保留全部入口。
    card.title, card.url, card.cover = best.title, best.url, best.cover
    card.sub, card.source_id, card.source_name = best.sub, best.source_id, best.source_name
    card.kind, card.work_id = best.kind, best.work_id
    card.extra = dict(best.extra)


class _WorkStream:
    """把多个片源的目录/搜索流合并成“一部剧一张卡”的连续分页。

    各源按页轮流取一条，作品键去重；前一页出现过的作品不会在下一页再出现。
    这样既保持“每页 24 部”的密度，也不会出现同一个剧在每个源列表里重复。
    """

    PAGE_SIZE = 24

    def __init__(self, service: "CatalogService", mode: str, query: str,
                 exclude: Optional[List[str]] = None,
                 category: Optional[str] = None) -> None:
        self.service = service
        self.mode = mode
        self.query = query
        self.category = normalize_category(category) if category is not None else None
        # 「全部」只是不过滤源；不能拿 "all" 去和片源 category 比较。
        self.source_category = None if self.category == ALL else self.category
        self.sources = [s for s in service.active()
                        if (not exclude or s.id not in set(exclude))
                        and (self.source_category is None
                             or normalize_category(getattr(s, "category", "")) == self.source_category)]
        self.buffers: Dict[str, List[CatalogItem]] = {s.id: [] for s in self.sources}
        self.next_page: Dict[str, int] = {s.id: 1 for s in self.sources}
        self.pages: Dict[str, int] = {s.id: 1 for s in self.sources}
        self.first_page_size: Dict[str, int] = {s.id: 0 for s in self.sources}
        self.exhausted: set[str] = set()
        self.errors: List[Tuple[Source, str]] = []
        self.cards: Dict[str, CatalogItem] = {}
        self.seen: set[str] = set()
        # 同一片源里标题相同但 URL 不同的条目是不同版本（如正片/無修正），
        # 不能像跨源同剧那样合并成一张卡。
        self._version_keys: Dict[str, Dict[Tuple[str, str], str]] = {}
        self.cache: Dict[int, CatalogPage] = {}
        self._rr = 0
        self._finished = False

    def _pull(self, src: Source) -> None:
        if self.buffers[src.id] or src.id in self.exhausted:
            return
        page_no = self.next_page[src.id]
        try:
            ad = self.service._adapter(src.id)
            if self.mode == "search":
                page = ad.search(self.query, page_no)
            else:
                page = ad.discover(self.query, page_no)
        except Exception as exc:  # noqa: BLE001
            self.exhausted.add(src.id)
            self.errors.append((src, str(exc)[:500]))
            return
        items: List[CatalogItem] = []
        for sec in list(getattr(page, "sections", []) or []):
            items.extend(list(getattr(sec, "items", []) or []))
        self.pages[src.id] = max(1, int(getattr(page, "pages", 1) or 1))
        if page_no == 1:
            self.first_page_size[src.id] = len(items)
        self.next_page[src.id] = page_no + 1
        self.buffers[src.id].extend(items)
        if not items or page_no >= self.pages[src.id]:
            self.exhausted.add(src.id)

    def _next_raw(self) -> Optional[CatalogItem]:
        while self.sources:
            progressed = False
            n = len(self.sources)
            for step in range(n):
                src = self.sources[(self._rr + step) % n]
                self._pull(src)
                if self.buffers[src.id]:
                    self._rr = (self._rr + step + 1) % n
                    return self.buffers[src.id].pop(0)
                if src.id not in self.exhausted:
                    progressed = True
            if not progressed:
                return None
        return None

    def _key(self, item: CatalogItem) -> str:
        if not str(item.title or "").strip():
            return f"cat:{self.category or '*'}:url:{item.source_id}:{item.url}"
        work_id = self.service.match_title(item.title)
        item.work_id = work_id
        norm = normalize_title(item.title)
        prefix = f"cat:{self.category or '*'}:"
        base = f"{prefix}w{work_id}" if work_id else f"{prefix}t{norm}"
        # 跨源同剧合并成一张卡；同一片源里标题相同但 URL 不同的条目
        # 是不同版本（例如正片与無修正），必须保留成两张卡。
        ident = (str(item.source_id or ""), str(item.url or ""))
        mapping = self._version_keys.setdefault(base, {})
        if ident in mapping:
            return mapping[ident]
        same_source = any(sid == ident[0] for sid, _ in mapping)
        key = f"{base}|u:{item.url}" if (ident[0] and same_source) else base
        mapping[ident] = key
        return key

    def _estimated_pages(self) -> int:
        """按各源真实页数和首页条数估算聚合页数。

        站点搜索每页 12 条，聚合页每页 24 部，所以 400 个站点页只能撑
        约 200 个聚合页。旧实现直接拿站点页数当聚合页数，会出现后半段
        全是空页的分页假象。
        """
        total = 0
        for src in self.sources:
            site_pages = max(1, int(self.pages.get(src.id, 1) or 1))
            page_size = max(0, int(self.first_page_size.get(src.id, 0) or 0))
            total += site_pages * page_size
        if not total:
            return 1
        return max(1, int(math.ceil(total / float(self.PAGE_SIZE))))

    def _build_page(self, page_no: int) -> CatalogPage:
        cards: List[CatalogItem] = []
        while len(cards) < self.PAGE_SIZE:
            raw = self._next_raw()
            if raw is None:
                self._finished = True
                break
            key = self._key(raw)
            if key in self.seen:
                old = self.cards.get(key)
                if old is not None:
                    _merge_variants(old, raw)
                continue
            self.seen.add(key)
            raw.variants = [raw]
            raw.extra.setdefault("_base_sub", str(raw.sub or ""))
            self.cards[key] = raw
            cards.append(raw)

        if self._finished:
            pages = max(1, page_no if cards else page_no - 1)
        else:
            pages = max(page_no, self._estimated_pages())
        errors = list(self.errors)
        ok = len(self.sources) - len({s.id for s, _ in errors})
        note = f"本页 {len(cards)} 部 · 来自 {max(0, ok)} 个片源"
        if not cards and page_no == 1:
            note = "没有拿到作品"
        return CatalogPage(
            sections=[Section("全部作品", cards)] if cards else [],
            pages=max(1, pages), page=page_no, note=note,
            total_count=None, aggregated=True,
            source_total=len(self.sources), source_ok=max(0, ok), errors=errors,
        )

    def get_page(self, page_no: int) -> CatalogPage:
        page_no = max(1, int(page_no))
        if page_no in self.cache:
            return self.cache[page_no]
        while len(self.cache) < page_no and not self._finished:
            nxt = len(self.cache) + 1
            self.cache[nxt] = self._build_page(nxt)
        return self.cache.get(page_no) or CatalogPage(
            sections=[], pages=max(1, len(self.cache)), page=page_no,
            note="没有更多作品", aggregated=True, source_total=len(self.sources),
            errors=list(self.errors))


class CatalogService:
    """片源适配器缓存在这里；片源增删后调用 refresh() 重建。"""

    def __init__(self, settings: Settings, content: Optional[ContentStore] = None) -> None:
        self._settings = settings
        self.content = content
        self._lock = threading.RLock()
        self._agg_lock = threading.RLock()
        self._sources: List[Source] = []
        self._adapters: Dict[str, object] = {}
        self._sources_revision: Optional[Tuple[int, int, str]] = None
        self._resolve_locks: Dict[str, threading.Lock] = {}
        self._streams: "OrderedDict[Tuple[str, str, Tuple[str, ...], Optional[str]], _WorkStream]" = OrderedDict()
        self.refresh()

    def refresh(self) -> None:
        with self._lock:
            self._sources = self._settings.load_sources()
            self._adapters = {s.id: adapter_for(s) for s in self._sources}
            self._streams.clear()
            self._sources_revision = self._settings.sources_revision()

    def refresh_if_changed(self) -> bool:
        """外部直接改 ``jy_sources.json`` 后，在下次搜索前无重启热加载。

        只在内容版本变化且文件仍可解析时刷新；编辑到一半的坏 JSON 不刷新，
        避免把现有片源表临时替换成默认源。返回值仅用于测试/诊断。
        """
        revision = self._settings.sources_revision()
        if revision is None:
            return False
        with self._lock:
            if revision == self._sources_revision:
                return False
        self.refresh()
        return True

    # ---- 片源 ----
    def sources(self, include_disabled: bool = False) -> List[Source]:
        self.refresh_if_changed()
        with self._lock:
            return [s for s in self._sources if include_disabled or s.enabled]

    def active(self) -> List[Source]:
        return self.sources()

    def category_sources(self, category: str) -> List[Source]:
        key = normalize_category(category)
        if key == ALL:
            return self.sources()
        return [s for s in self.sources()
                if normalize_category(getattr(s, "category", "")) == key]

    def categories_present(self) -> List[str]:
        seen = []
        for s in self.sources():
            key = normalize_category(getattr(s, "category", ""))
            if key not in seen:
                seen.append(key)
        return seen

    def category_searchable(self, category: str) -> bool:
        """该分类是否至少有一个真实搜索入口；generic 且没有模板的不算。"""
        for s in self.category_sources(category):
            if getattr(s, "kind", "") != "generic" or str(getattr(s, "search_url", "") or "").strip():
                return True
        return False

    def adapters(self) -> Dict[str, object]:
        self.refresh_if_changed()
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

    # ---- 作品级聚合：一部剧一张卡 ----
    def match_title(self, title: str) -> int:
        """已有内容图谱里的确定身份；没有图谱时返回 0，只用规范标题兜底。"""
        if self.content is None:
            return 0
        try:
            return int(self.content.match_title(title) or 0)
        except Exception:  # noqa: BLE001
            return 0

    def _stream_for(self, mode: str, query: str, exclude: Optional[List[str]],
                    category: Optional[str] = None) -> _WorkStream:
        category = normalize_category(category) if category is not None else None
        key = (mode, str(query), tuple(sorted(exclude or [])), category)
        with self._agg_lock:
            stream = self._streams.get(key)
            if stream is None:
                stream = _WorkStream(self, mode, str(query), exclude, category)
                self._streams[key] = stream
                while len(self._streams) > 12:
                    self._streams.popitem(last=False)
            else:
                self._streams.move_to_end(key)
            return stream

    def discover_works(self, sort: str = "updated", page: int = 1,
                       exclude: Optional[List[str]] = None,
                       category: Optional[str] = None) -> CatalogPage:
        """发现页：按作品聚合，一页最多 24 部，不按片源拆成多份片单。"""
        self.refresh_if_changed()
        stream = self._stream_for("discover", sort, exclude, category)
        with self._agg_lock:
            return stream.get_page(page)

    def search_works(self, keyword: str, page: int = 1,
                     exclude: Optional[List[str]] = None,
                     category: Optional[str] = None) -> CatalogPage:
        """搜索页：同样按作品聚合，多个源命中同一部剧只出一张卡。"""
        self.refresh_if_changed()
        stream = self._stream_for("search", keyword, exclude, category)
        with self._agg_lock:
            return stream.get_page(page)

    def invalidate_works(self) -> None:
        with self._agg_lock:
            self._streams.clear()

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
        self.refresh_if_changed()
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
