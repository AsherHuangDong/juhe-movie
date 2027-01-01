"""目录服务：对上提供“多源聚合”，对下只依赖适配器。"""

from __future__ import annotations

import concurrent.futures
import copy
import math
import re
import threading
import time
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

from .categories import ALL, normalize_category
from .config import TRANSLATION_FILE, Settings
from .content import ContentStore, normalize_title, product_code, product_code_aliases
from .domain import (CatalogItem, CatalogPage, Episode, PlaySpec, PreviewAsset, Section, Source,
                     TitleDetail)
from .sites import adapter_for
from .translate import GoogleTranslator, needs_translation


def _episode_count(item: CatalogItem) -> int:
    """从适配器显式字段或“全80集/更新至12集”里拿集数；拿不到就是 0。"""
    raw = str((item.extra or {}).get("episode_count") or "")
    if raw.isdigit():
        return int(raw)
    m = re.search(r"(\d+)\s*集", item.sub or "")
    return int(m.group(1)) if m else 0


class CatalogCancelled(Exception):
    """用户切 tab / 重新翻页后，旧请求在页边界主动退出。"""


class CatalogScanTooSlow(Exception):
    """聚合流深页需要顺序扫描，超过时间预算不再无限等待。"""


def _item_code(item: CatalogItem) -> str:
    return str(getattr(item, "product_code", "") or "") or product_code(item.title)


def _preview_from_item(item: CatalogItem) -> PreviewAsset:
    return PreviewAsset(
        title=str(item.title or ""), url=str(item.url or ""),
        source_id=str(item.source_id or ""), source_name=str(item.source_name or ""),
        kind=str(item.kind or ""), cover=str(item.cover or ""),
        duration_ms=0, desc="", product_code=_item_code(item),
    )


def _apply_preview_cover(card: CatalogItem) -> None:
    """有预告竖版海报时优先用它；正片封面（常见 16:9 横图）只做兜底。"""
    for asset in list(card.previews or []):
        if str(asset.cover or "").strip():
            card.cover = str(asset.cover)
            card.cover_source_id = str(asset.source_id or "")
            return


def _attach_preview(card: CatalogItem, item: CatalogItem) -> None:
    asset = _preview_from_item(item)
    if not asset.url or not asset.source_id:
        return
    if not any(a.url == asset.url and a.source_id == asset.source_id
               for a in (card.previews or [])):
        card.previews = list(card.previews or []) + [asset]
    if card.asset_role != "preview":
        card.preview_only = False
    _apply_preview_cover(card)


def _same_code(a: str, b: str) -> bool:
    left = set(product_code_aliases(a)) or ({a} if a else set())
    right = set(product_code_aliases(b)) or ({b} if b else set())
    return bool(left & right)


def _merge_variants(card: CatalogItem, incoming: CatalogItem) -> None:
    """把同作品的另一个正片入口/预告并入已有卡片。

    预告不是播放源：合并时先从 variants 中剔除 preview，避免一张卡把
    预告误算成“第 2 源”；如果原先只有“仅预告”卡，收到正片后要提升为
    正片卡，而不是继续显示“暂无正片”。
    """
    seen = {(v.source_id, v.url) for v in card.variants}
    if (incoming.source_id, incoming.url) not in seen:
        card.variants.append(incoming)
    # 预告是作品附属资产，不能混进“播放源”变体。
    for preview in list(incoming.previews or []):
        if not any(a.url == preview.url and a.source_id == preview.source_id
                   for a in (card.previews or [])):
            card.previews = list(card.previews or []) + [preview]
    variants = [v for v in (list(card.variants) or [card])
                if str(getattr(v, "asset_role", "feature") or "feature") != "preview"]
    if not variants:
        variants = [card]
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
    card.cover_source_id = str(best.source_id or "")
    card.sub, card.source_id, card.source_name = best.sub, best.source_id, best.source_name
    card.kind, card.work_id = best.kind, best.work_id
    card.asset_role = str(getattr(best, "asset_role", "feature") or "feature")
    card.preview_only = False if card.asset_role == "feature" else bool(card.preview_only)
    card.extra = dict(best.extra)
    _apply_preview_cover(card)


class _WorkStream:
    """把多个片源的目录/搜索流合并成“一部剧一张卡”的连续分页。

    各源按页轮流取一条，作品键去重；前一页出现过的作品不会在下一页再出现。
    这样既保持“每页 24 部”的密度，也不会出现同一个剧在每个源列表里重复。
    """

    PAGE_SIZE = 24

    def __init__(self, service: "CatalogService", mode: str, query: str,
                 exclude: Optional[List[str]] = None,
                 category: Optional[str] = None,
                 feed_source: Optional[str] = None) -> None:
        self.service = service
        self.mode = mode
        self.query = query
        self.category = normalize_category(category) if category is not None else None
        # 「全部」只是不过滤源；不能拿 "all" 去和片源 category 比较。
        self.source_category = None if self.category == ALL else self.category
        self.feed_source = str(feed_source or "")
        self.sources = [s for s in service.active()
                        if (not exclude or s.id not in set(exclude))
                        and (not self.feed_source or s.id == self.feed_source)
                        and (self.source_category is None
                             or normalize_category(getattr(s, "category", "")) == self.source_category)]
        # 预告源单独作为首页推荐流时，它的条目就是作品卡（“仅预告”），
        # 不能再等正片出现才露出来；普通多源发现仍按番号吸附到正片。
        self.preview_feed = False
        if self.feed_source and len(self.sources) == 1:
            try:
                self.preview_feed = str(
                    getattr(service._adapter(self.sources[0].id), "asset_role", "")
                ) == "preview"
            except Exception:  # noqa: BLE001
                self.preview_feed = False
        self.buffers: Dict[str, List[CatalogItem]] = {s.id: [] for s in self.sources}
        self.next_page: Dict[str, int] = {s.id: 1 for s in self.sources}
        self.pages: Dict[str, int] = {s.id: 1 for s in self.sources}
        self.first_page_size: Dict[str, int] = {s.id: 0 for s in self.sources}
        # 每个流一把锁：深页扫描只阻塞同一个流，不能把切分类/切排序也卡住。
        self._page_lock = threading.Lock()
        self._known_pages: set[str] = set()
        self.exhausted: set[str] = set()
        self.errors: List[Tuple[Source, str]] = []
        self.cards: Dict[str, CatalogItem] = {}
        self.seen: set[str] = set()
        # 同一详情 URL 在站点推荐流里可能出现两次（标题略有差异）；
        # 卡片身份必须按 URL 收敛，否则会出现“本页 24 部、实际只渲染 23 张”。
        self._shown_idents: set[Tuple[str, str]] = set()
        # 预告先于正片到达时先挂起，等正片卡出现再吸附；不能自己先占一张卡。
        # 同一番号可能来自多个预告源，所以一个 key 对应一组素材。
        self.pending_previews: Dict[str, List[CatalogItem]] = {}
        self._previews_primed = False
        # 同一片源里标题相同但 URL 不同的条目是不同版本（如正片/無修正），
        # 不能像跨源同剧那样合并成一张卡。
        self._version_keys: Dict[str, Dict[Tuple[str, str], str]] = {}
        self.cache: Dict[int, CatalogPage] = {}
        # 深页/尾页直达缓存：不进入顺序 cache，避免 len(cache) 被跳页污染。
        self._jump_cache: "OrderedDict[int, CatalogPage]" = OrderedDict()
        self._jump_seen: set[str] = set()
        self._jump_idents: set[Tuple[str, str]] = set()
        self._jump_signatures: set[frozenset] = set()
        self._jump_fetched: set[Tuple[str, int]] = set()
        self._jump_exhausted: set[str] = set()
        self._depth_lock = threading.Lock()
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
        self._known_pages.add(src.id)
        if page_no == 1:
            self.first_page_size[src.id] = len(items)
        self.next_page[src.id] = page_no + 1
        self.buffers[src.id].extend(items)
        if not items or page_no >= self.pages[src.id]:
            self.exhausted.add(src.id)

    def _prime_previews(self) -> None:
        """先把预告源首页收进待吸附池，再发正片卡。

        预告源通常只有 1 页；如果等它和正片流轮流取，第一页 24 张正片可能
        已经渲染完了预告才到，角标和竖版封面就会漏在后面的页。这里把预告
        源当作“索引源”预取，正片无论出现在第几页都能按番号吸附。
        """
        if self._previews_primed or self.preview_feed:
            return
        self._previews_primed = True
        query_code = product_code(self.query) if self.mode == "search" else ""
        for src in list(self.sources):
            try:
                ad = self.service._adapter(src.id)
                if str(getattr(ad, "asset_role", "") or "") != "preview":
                    continue
                page = (ad.search(self.query, 1) if self.mode == "search"
                        else ad.discover(self.query, 1))
                items: List[CatalogItem] = []
                for sec in list(getattr(page, "sections", []) or []):
                    items.extend(list(getattr(sec, "items", []) or []))
                self.pages[src.id] = max(1, int(getattr(page, "pages", 1) or 1))
                self._known_pages.add(src.id)
                self.exhausted.add(src.id)
                self.buffers[src.id] = []
                for item in items:
                    if item.asset_role != "preview":
                        continue
                    code = _item_code(item)
                    if self.mode == "search" and (
                            not query_code or not _same_code(code, query_code)):
                        continue
                    self._queue_preview(self._key(item), item)
            except Exception as exc:  # noqa: BLE001
                self.exhausted.add(src.id)
                self.errors.append((src, str(exc)[:500]))

    def _queue_preview(self, key: str, item: CatalogItem) -> None:
        group = self.pending_previews.setdefault(key, [])
        if not any(old.url == item.url and old.source_id == item.source_id for old in group):
            group.append(item)

    def _apply_pending_previews(self, card: CatalogItem, key: str) -> None:
        for item in self.pending_previews.pop(key, []):
            _attach_preview(card, item)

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
        code = _item_code(item)
        item.product_code = code
        prefix = f"cat:{self.category or '*'}:"
        if item.asset_role == "preview":
            # 预告不是第二部作品：它的键就是番号，正片按同一个键建卡后吸附。
            if code:
                return f"{prefix}code:{code}"
            return f"{prefix}t{normalize_title(item.title)}"
        work_id = self.service.match_title(item.title)
        if not work_id and code:
            for alias in product_code_aliases(item.title):
                work_id = self.service.match_title(alias)
                if work_id:
                    break
        item.work_id = work_id
        norm = normalize_title(item.title)
        base = (f"{prefix}code:{code}" if code else
                (f"{prefix}w{work_id}" if work_id else f"{prefix}t{norm}"))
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

    def _preview_only_card(self, item: CatalogItem) -> CatalogItem:
        code = _item_code(item)
        work_duration = str(item.extra.get("work_duration") or "")
        sub = "仅预告" + (f" · 正片 {work_duration}" if work_duration else "")
        card = CatalogItem(
            title=item.title, url=item.url, cover=item.cover, sub=sub,
            source_id=item.source_id, source_name=item.source_name, kind=item.kind,
            cover_source_id=item.source_id,
            extra=dict(item.extra or {}), asset_role="preview", product_code=code,
            preview_only=True, previews=[_preview_from_item(item)],
            variants=[item],
        )
        return card

    def _estimated_pages(self) -> int:
        """按各源真实页数和首页条数估算聚合页数。

        站点搜索每页 12 条，聚合页每页 24 部，所以 400 个站点页只能撑
        约 200 个聚合页。旧实现直接拿站点页数当聚合页数，会出现后半段
        全是空页的分页假象。
        """
        total = 0
        for src in self.sources:
            try:
                if not self.preview_feed and str(
                        getattr(self.service._adapter(src.id), "asset_role", "")) == "preview":
                    continue
            except Exception:  # noqa: BLE001
                pass
            site_pages = max(1, int(self.pages.get(src.id, 1) or 1))
            page_size = max(0, int(self.first_page_size.get(src.id, 0) or 0))
            total += site_pages * page_size
        if not total:
            return 1
        return max(1, int(math.ceil(total / float(self.PAGE_SIZE))))

    def _build_preview_feed(self) -> List[CatalogItem]:
        """预告源独立推荐流：每条预告就是一张“仅预告”卡，仍按番号去重。"""
        cards: List[CatalogItem] = []
        while len(cards) < self.PAGE_SIZE:
            raw = self._next_raw()
            if raw is None:
                self._finished = True
                break
            if raw.asset_role != "preview":
                continue
            key = self._key(raw)
            if key in self.seen:
                continue
            ident = (str(raw.source_id or ""), str(raw.url or ""))
            if ident in self._shown_idents:
                continue
            self._shown_idents.add(ident)
            self.seen.add(key)
            card = self._preview_only_card(raw)
            self.cards[key] = card
            cards.append(card)
        return cards

    def _build_page(self, page_no: int) -> CatalogPage:
        if self.preview_feed:
            cards = self._build_preview_feed()
            if self._finished:
                pages = max(1, page_no if cards else page_no - 1)
            else:
                pages = max(page_no, self._estimated_pages())
            note = f"本页 {len(cards)} 部 · 来自 1 个片源"
            if cards and self.sources:
                note = f"{self.sources[0].name} 首页 · 第 {page_no} 页 · 本页 {len(cards)} 部"
            return CatalogPage(
                sections=[Section("全部作品", cards)] if cards else [],
                pages=max(1, pages), page=page_no, note=note,
                total_count=None, aggregated=True,
                source_total=len(self.sources),
                source_ok=0 if self.errors else len(self.sources),
                errors=list(self.errors),
            )
        self._prime_previews()
        cards: List[CatalogItem] = []
        while len(cards) < self.PAGE_SIZE:
            raw = self._next_raw()
            if raw is None:
                self._finished = True
                break
            key = self._key(raw)
            if raw.asset_role == "preview":
                raw_code = _item_code(raw)
                query_code = product_code(self.query) if self.mode == "search" else ""
                # 搜索页只认与查询番号完全相同的预告；站点搜索会带回同系列其它番号，
                # 那些不能变成一排“仅预告”卡把真正的正片挤下去。
                if self.mode == "search" and (
                        not query_code or not _same_code(raw_code, query_code)):
                    continue
                old = self.cards.get(key)
                if old is not None and old.asset_role != "preview":
                    _attach_preview(old, raw)
                else:
                    self._queue_preview(key, raw)
                continue
            # 同源同详情 URL 的重复条目只出一次卡；跳过时继续取下一部，
            # 保证这一页仍然凑满 24 张不同作品的卡，而不是显示 23 部。
            ident = (str(raw.source_id or ""), str(raw.url or ""))
            if ident in self._shown_idents:
                continue
            if key in self.seen:
                self._shown_idents.add(ident)
                old = self.cards.get(key)
                if old is not None:
                    _merge_variants(old, raw)
                    self._apply_pending_previews(old, key)
                continue
            self._shown_idents.add(ident)
            self.seen.add(key)
            raw.variants = [raw]
            raw.extra.setdefault("_base_sub", str(raw.sub or ""))
            self._apply_pending_previews(raw, key)
            self.cards[key] = raw
            cards.append(raw)

        # 迟到的预告也要补到已经建好的正片卡上；不重复占卡。
        for key in list(self.pending_previews):
            old = self.cards.get(key)
            if old is not None and old.asset_role != "preview":
                self._apply_pending_previews(old, key)

        # 只有整页没有任何正片时，才把预告作为“仅预告”卡露出来；
        # 有正片时预告只做角标/二级入口，不能把发现页挤成预告列表。
        if self._finished and self.pending_previews and not cards:
            for key, group in list(self.pending_previews.items()):
                if len(cards) >= self.PAGE_SIZE:
                    break
                if key in self.seen or not group:
                    continue
                self.seen.add(key)
                card = self._preview_only_card(group[0])
                self._apply_pending_previews(card, key)
                self.cards[key] = card
                cards.append(card)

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

    def get_page(self, page_no: int, cancel: Optional[threading.Event] = None,
                 time_budget: float = 45.0) -> CatalogPage:
        page_no = max(1, int(page_no))
        deadline = time.monotonic() + max(1.0, float(time_budget))
        if page_no in self.cache:
            return self.cache[page_no]
        if page_no in self._jump_cache:
            page = self._jump_cache[page_no]
            self._jump_cache.move_to_end(page_no)
            return page
        # 跨多页跳转（自定义跳页/尾页）不再顺序扫前 N 页：按比例并发取
        # 各源对应页，几秒内返回；相邻的上一页/下一页仍走连续流。
        if page_no > len(self.cache) + 2 or (not self.cache and page_no > 1):
            page = self.jump_page(page_no, cancel)
            self._jump_cache[page_no] = page
            while len(self._jump_cache) > 8:
                self._jump_cache.popitem(last=False)
            return page
        # 同一聚合流内部必须串行推进；不同流（切分类/切排序）各用各的锁，
        # 不能被一个 418 页的深扫描一起卡死。
        while True:
            if cancel is not None and cancel.is_set():
                raise CatalogCancelled("请求已取消")
            if self._page_lock.acquire(timeout=0.1):
                break
        try:
            if page_no in self.cache:
                return self.cache[page_no]
            while len(self.cache) < page_no and not self._finished:
                if cancel is not None and cancel.is_set():
                    raise CatalogCancelled("请求已取消")
                # 已经有缓存页说明是深页跳转；超过预算就明确失败，不能无限转圈。
                if self.cache and time.monotonic() > deadline:
                    raise CatalogScanTooSlow(
                        f"第 {page_no} 页需要顺序扫描，已超过 {int(time_budget)} 秒")
                nxt = len(self.cache) + 1
                page = self._build_page(nxt)
                translate = getattr(self.service, "translate_cards", None)
                if translate is not None:
                    cards = [item for sec in page.sections for item in sec.items]
                    translate(cards)
                self.cache[nxt] = page
            return self.cache.get(page_no) or CatalogPage(
                sections=[], pages=max(1, len(self.cache)), page=page_no,
                note="没有更多作品", aggregated=True, source_total=len(self.sources),
                errors=list(self.errors))
        finally:
            self._page_lock.release()

    def _fetch_source(self, src: Source, page_no: int) -> CatalogPage:
        ad = self.service._adapter(src.id)
        if self.mode == "search":
            return ad.search(self.query, page_no)
        return ad.discover(self.query, page_no)

    @staticmethod
    def _page_items(page: CatalogPage) -> List[CatalogItem]:
        items: List[CatalogItem] = []
        for sec in list(getattr(page, "sections", []) or []):
            items.extend(list(getattr(sec, "items", []) or []))
        return items

    def _learn_depths(self, cancel: Optional[threading.Event] = None
                      ) -> List[Tuple[Source, str]]:
        """补齐各源真实页数；深页/尾页只需要每源第一页，不扫全流。"""
        missing = [s for s in self.sources if s.id not in self._known_pages]
        errors: List[Tuple[Source, str]] = []
        if not missing:
            return errors
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(6, len(missing))) as pool:
            futures = {pool.submit(self._fetch_source, s, 1): s for s in missing}
            for fut, src in futures.items():
                if cancel is not None and cancel.is_set():
                    raise CatalogCancelled("请求已取消")
                try:
                    page = fut.result(timeout=25)
                except Exception as exc:  # noqa: BLE001
                    errors.append((src, str(exc)[:500]))
                    continue
                with self._depth_lock:
                    self.pages[src.id] = max(1, int(getattr(page, "pages", 1) or 1))
                    self._known_pages.add(src.id)
                    self.first_page_size[src.id] = len(self._page_items(page))
        return errors

    def _jump_target(self, src: Source, page_no: int, total_pages: int) -> int:
        """把聚合页码按深度比例映射到片源页码，首尾页严格对齐。"""
        last = max(1, int(self.pages.get(src.id, 1) or 1))
        if page_no <= 1:
            return 1
        if page_no >= total_pages:
            return last
        return max(1, min(last, int(math.floor(
            page_no * last / float(max(1, total_pages))))))

    def _fetch_jump_batch(self, pairs: List[Tuple[Source, int]],
                          cancel: Optional[threading.Event],
                          errors: List[Tuple[Source, str]]
                          ) -> List[Tuple[Source, int, List[CatalogItem]]]:
        """并发抓一小批片源页；每个源只取一页，互不排队。"""
        todo = [(s, pg) for s, pg in pairs
                if s.id not in self._jump_exhausted
                and (s.id, pg) not in self._jump_fetched]
        if not todo:
            return []
        results: List[Tuple[Source, int, List[CatalogItem]]] = []
        pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=min(6, len(todo)))
        try:
            futures = {pool.submit(self._fetch_source, s, pg): (s, pg)
                       for s, pg in todo}
            for fut, (src, pg) in futures.items():
                if cancel is not None and cancel.is_set():
                    raise CatalogCancelled("请求已取消")
                try:
                    page = fut.result(timeout=25)
                except Exception as exc:  # noqa: BLE001
                    errors.append((src, str(exc)[:500]))
                    continue
                self._jump_fetched.add((src.id, pg))
                results.append((src, pg, self._page_items(page)))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return results

    def jump_page(self, page_no: int,
                  cancel: Optional[threading.Event] = None) -> CatalogPage:
        """深页/尾页直达：按页码比例并发取各源对应页，不再顺序扫全流。

        正常翻到相邻页仍走 ``get_page`` 的连续流；只有跨多页跳转或尾页
        才走这里。页面显示、上一页/下一页、页码框全部按普通分页处理。
        """
        page_no = max(1, int(page_no))
        errors = self._learn_depths(cancel)
        if cancel is not None and cancel.is_set():
            raise CatalogCancelled("请求已取消")
        # 每次跳页重新记录本页抓取范围；跨页去重仍靠 _jump_seen/_jump_signatures。
        self._jump_fetched = set()
        self._jump_exhausted = set()
        fetched: Dict[str, List[int]] = {}
        total_pages = max(page_no, self._estimated_pages())
        # 第一次跳页时继承已经顺序看过的作品，避免第 100 页又出现第 1 页的卡。
        if not self._jump_seen and not self._jump_idents:
            self._jump_seen.update(self.seen)
            self._jump_idents.update(self._shown_idents)
        keyer = copy.copy(self)
        keyer._version_keys = {k: dict(v) for k, v in self._version_keys.items()}

        cards: List[CatalogItem] = []
        previews: Dict[str, List[CatalogItem]] = {}

        def consume(results: List[Tuple[Source, int, List[CatalogItem]]]) -> None:
            for src, pg, items in results:
                fetched.setdefault(src.id, []).append(pg)
                if not items:
                    self._jump_exhausted.add(src.id)
                    continue
                signature = frozenset(
                    (str(x.source_id or ""), str(x.url or ""))
                    for x in items if str(x.url or ""))
                if signature and signature in self._jump_signatures:
                    # 该源这一页和之前跳过的页完全同内容（站点忽略深页码），
                    # 不再重复占卡，标识为已到头。
                    self._jump_exhausted.add(src.id)
                    continue
                if signature:
                    self._jump_signatures.add(signature)
                for raw in items:
                    if len(cards) >= self.PAGE_SIZE:
                        break
                    key = keyer._key(raw)
                    if raw.asset_role == "preview" and not self.preview_feed:
                        previews.setdefault(key, []).append(raw)
                        continue
                    if self.preview_feed and raw.asset_role != "preview":
                        continue
                    ident = (str(raw.source_id or ""), str(raw.url or ""))
                    if key in self._jump_seen or ident in self._jump_idents:
                        continue
                    self._jump_seen.add(key)
                    self._jump_idents.add(ident)
                    if self.preview_feed:
                        cards.append(self._preview_only_card(raw))
                        continue
                    raw.variants = [raw]
                    raw.extra.setdefault("_base_sub", str(raw.sub or ""))
                    for preview in previews.pop(key, []):
                        _attach_preview(raw, preview)
                    cards.append(raw)

        targets = [(s, self._jump_target(s, page_no, total_pages))
                   for s in self.sources]
        consume(self._fetch_jump_batch(targets, cancel, errors))
        # 目标页不足 24 张时，向相邻片源页补；每个源最多补 5 页。
        for delta in (1, -1, 2, -2, 3):
            if len(cards) >= self.PAGE_SIZE:
                break
            more: List[Tuple[Source, int]] = []
            for src in self.sources:
                if src.id in self._jump_exhausted:
                    continue
                last = max(1, int(self.pages.get(src.id, 1) or 1))
                base = self._jump_target(src, page_no, total_pages)
                more.append((src, max(1, min(last, base + delta))))
            consume(self._fetch_jump_batch(more, cancel, errors))

        # 记下本页实际消费到的片源页，连续翻下一页时不会重复读已看过的页。
        for src in self.sources:
            seen_pages = fetched.get(src.id) or []
            if seen_pages:
                self.next_page[src.id] = max(
                    int(self.next_page.get(src.id, 1) or 1), max(seen_pages) + 1)

        if previews:
            for card in cards:
                key = keyer._key(card)
                for preview in previews.pop(key, []):
                    _attach_preview(card, preview)

        ok = len(self.sources) - len({s.id for s, _ in errors})
        if not cards and ok <= 0:
            detail = errors[0][1] if errors else "没有可用片源"
            raise CatalogScanTooSlow(f"第 {page_no} 页加载失败：{detail[:120]}")
        translate = getattr(self.service, "translate_cards", None)
        if translate is not None:
            translate(cards)
        return CatalogPage(
            sections=[Section("全部作品", cards)] if cards else [],
            pages=total_pages, page=page_no,
            note=f"本页 {len(cards)} 部 · 来自 {max(0, ok)} 个片源",
            total_count=None, aggregated=True,
            source_total=len(self.sources), source_ok=max(0, ok),
            errors=list(errors))


class CatalogService:
    """片源适配器缓存在这里；片源增删后调用 refresh() 重建。"""

    def __init__(self, settings: Settings, content: Optional[ContentStore] = None,
                 translator: Optional[GoogleTranslator] = None) -> None:
        self._settings = settings
        self.content = content
        self.translator = translator if translator is not None else GoogleTranslator(
            TRANSLATION_FILE)
        self._lock = threading.RLock()
        self._agg_lock = threading.RLock()
        self._sources: List[Source] = []
        self._adapters: Dict[str, object] = {}
        self._sources_revision: Optional[Tuple[int, int, str]] = None
        self._resolve_locks: Dict[str, threading.Lock] = {}
        self._streams: "OrderedDict[Tuple[str, str, Tuple[str, ...], Optional[str], str], _WorkStream]" = OrderedDict()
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

    def previews_for(self, title: str, limit: int = 3) -> List[PreviewAsset]:
        """按番号补齐正片的预告；结果短缓存，详情页反复打开不重复抓。"""
        code = product_code(title)
        if not code:
            return []
        now = time.time()
        cached = getattr(self, "_preview_cache", None)
        if cached is None:
            cached = {}
            self._preview_cache = cached
        hit = cached.get(code)
        if hit and now - hit[0] < 120:
            return list(hit[1])
        assets: List[PreviewAsset] = []
        try:
            groups = self.search_all(code, 1)
        except Exception:  # noqa: BLE001
            groups = []
        for src, page, _err in groups:
            if len(assets) >= limit:
                break
            for sec in getattr(page, "sections", []) or []:
                for item in list(getattr(sec, "items", []) or []):
                    if item.asset_role != "preview" or len(assets) >= limit:
                        continue
                    if not _same_code(code, _item_code(item)):
                        continue
                    try:
                        detail = self.detail(src.id, item.url)
                    except Exception:  # noqa: BLE001
                        continue
                    if detail.product_code and not _same_code(code, detail.product_code):
                        continue
                    for asset in list(getattr(detail, "previews", []) or []):
                        if asset.url and not any(a.url == asset.url and a.source_id == asset.source_id
                                                 for a in assets):
                            assets.append(asset)
        cached[code] = (now, list(assets))
        return assets

    def _stream_for(self, mode: str, query: str, exclude: Optional[List[str]],
                    category: Optional[str] = None,
                    feed_source: Optional[str] = None) -> _WorkStream:
        category = normalize_category(category) if category is not None else None
        key = (mode, str(query), tuple(sorted(exclude or [])), category,
               str(feed_source or ""))
        with self._agg_lock:
            stream = self._streams.get(key)
            if stream is None:
                stream = _WorkStream(self, mode, str(query), exclude, category,
                                     feed_source=feed_source)
                self._streams[key] = stream
                while len(self._streams) > 12:
                    self._streams.popitem(last=False)
            else:
                self._streams.move_to_end(key)
            return stream

    def discover_works(self, sort: str = "updated", page: int = 1,
                       exclude: Optional[List[str]] = None,
                       category: Optional[str] = None,
                       feed_source: Optional[str] = None,
                       cancel: Optional[threading.Event] = None) -> CatalogPage:
        """发现页：按作品聚合，一页最多 24 部，不按片源拆成多份片单。

        ``feed_source`` 用于「其他」这类以最后一个片源为准的首页推荐流；
        传入后只读该源，并支持它自己的真实页码。
        """
        self.refresh_if_changed()
        stream = self._stream_for("discover", sort, exclude, category,
                                  feed_source=feed_source)
        return stream.get_page(page, cancel=cancel)

    def source_asset_role(self, source_id: str) -> str:
        """片源适配器的资产角色：feature=正片源，preview=预告源。"""
        try:
            return str(getattr(self._adapter(source_id), "asset_role", "") or "")
        except Exception:  # noqa: BLE001
            return ""

    def revision(self) -> str:
        """当前片源配置内容版本；供界面在外部改 jy_sources.json 后清缓存。"""
        self.refresh_if_changed()
        with self._lock:
            raw = self._sources_revision or ()
        return ":".join(str(x) for x in raw)

    def search_works(self, keyword: str, page: int = 1,
                     exclude: Optional[List[str]] = None,
                     category: Optional[str] = None,
                     cancel: Optional[threading.Event] = None) -> CatalogPage:
        """搜索页：同样按作品聚合，多个源命中同一部剧只出一张卡。"""
        self.refresh_if_changed()
        stream = self._stream_for("search", keyword, exclude, category)
        return stream.get_page(page, cancel=cancel)

    def invalidate_works(self) -> None:
        with self._agg_lock:
            self._streams.clear()

    # ---- 中文展示 ----
    def translate_cards(self, cards: List[CatalogItem]) -> None:
        """给跨语言作品的卡片补中文标题；失败就保留原文，不阻断列表。"""
        translator = getattr(self, "translator", None)
        if translator is None or not cards:
            return
        texts = [c.title for c in cards if needs_translation(c.title)]
        for card in cards:
            for asset in list(getattr(card, "previews", []) or []):
                if needs_translation(getattr(asset, "title", "")):
                    texts.append(asset.title)
        if not texts:
            return
        try:
            got = translator.translate_many(texts)
        except Exception:  # noqa: BLE001
            return
        if not got:
            return
        for card in cards:
            title_key = " ".join(str(card.title or "").split())
            card.title_zh = got.get(title_key, "") or ""
            for asset in list(getattr(card, "previews", []) or []):
                asset_key = " ".join(str(asset.title or "").split())
                asset.title_zh = got.get(asset_key, "") or ""

    def _translate_detail(self, detail: TitleDetail) -> None:
        translator = getattr(self, "translator", None)
        if translator is None or detail is None:
            return
        texts = [detail.title, detail.desc]
        texts.extend(list(detail.tags[:10] or []))
        for asset in list(getattr(detail, "previews", []) or []):
            texts.append(asset.title)
        try:
            got = translator.translate_many(texts)
        except Exception:  # noqa: BLE001
            return
        if not got:
            return
        detail.title_zh = got.get(" ".join(str(detail.title or "").split()), "") or ""
        detail.desc_zh = got.get(" ".join(str(detail.desc or "").split()), "") or ""
        detail.tags_zh = [got.get(" ".join(str(t or "").split()), "") or t
                          for t in detail.tags]
        for asset in list(getattr(detail, "previews", []) or []):
            asset.title_zh = got.get(" ".join(str(asset.title or "").split()), "") or ""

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
        detail = self._adapter(source_id).detail(url)
        self._translate_detail(detail)
        return detail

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
