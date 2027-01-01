"""通用 HTML 嗅探站：目录页抓卡片、详情页抓季集、播放页找 m3u8/mp4。

没有专门适配器、也没有 spec 的站点会落到这里；能力有限，但能覆盖大多数
「列表页 + 详情页 + 页面里藏着 m3u8」的站。
"""

from __future__ import annotations

from typing import List

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, TitleDetail
from ..base import Adapter, register


@register
class GenericAdapter(Adapter):
    kind = "generic"

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        import juhe_discover as disco

        raw = disco.one_source(self._src(), sort, page, 24)
        err = str(raw.get("error") or "").strip()
        if err:
            # 403/解析失败不能被包装成“0 部作品”；交给发现页的片源错误卡。
            raise RuntimeError(f"{self.source.name} 访问失败：{err}")
        items = [self._item(x) for x in (raw.get("items") or [])]
        return CatalogPage(
            sections=[Section(self.source.name, items, str(raw.get("note") or ""))],
            pages=max(1, int(raw.get("pages") or page)), page=page,
            note=str(raw.get("note") or ""),
        )

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        import jy_core as core

        groups = core.search_all(keyword, only=[self.source.id]) or []
        items: List[CatalogItem] = []
        for g in groups:
            for raw in g.get("items") or []:
                items.append(self._item(raw))
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, f"{len(items)} 条结果")],
            pages=1, page=page,
        )

    def detail(self, url: str) -> TitleDetail:
        import juhe_discover as disco

        raw = disco.generic_detail(url)
        seasons: List[Season] = []
        for se in raw.get("seasons") or []:
            seasons.append(Season(
                name=str(se.get("name") or f"第 {se.get('season') or 1} 季"),
                episodes=[Episode(index=int(e.get("ep") or i + 1),
                                  name=str(e.get("name") or f"第{e.get('ep') or i + 1}集"),
                                  url=str(e.get("url") or ""), locked=bool(e.get("paid")))
                          for i, e in enumerate(se.get("episodes") or [])],
                url=str(se.get("url") or ""),
            ))
        return TitleDetail(
            title=str(raw.get("title") or ""),
            cover=str(raw.get("cover") or ""),
            desc=str(raw.get("desc") or ""),
            tags=[str(t) for t in (raw.get("tags") or [])],
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, seasons=seasons, note=str(raw.get("note") or ""),
        )

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        import time

        import jy_core as core

        cache = getattr(self, "_resolve_cache", None)
        if cache is None:
            cache = {}
            self._resolve_cache = cache
        key = (episode.url, str(quality or ""))
        hit = cache.get(key)
        if hit and time.time() - hit[0] < 90:
            return hit[1]
        last = None
        for attempt in range(3):
            try:
                res = core.resolve_hls(episode.url, quality=quality or "")
                if not res.get("ok"):
                    raise RuntimeError(str(res.get("error") or "该页面未暴露可播放直链"))
                spec = PlaySpec(
                    kind="hls" if str(res.get("type")) == "hls" else "direct",
                    url=str(res["playlist"]), headers=self.headers(),
                    note=str(res.get("name") or ""),
                )
                cache[key] = (time.time(), spec)
                return spec
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < 2:
                    time.sleep(0.35 * (attempt + 1))
        raise last or RuntimeError("播放地址解析失败")

    def _src(self) -> dict:
        return {"id": self.source.id, "name": self.source.name, "base": self.source.base,
                "kind": self.source.kind, "search_url": self.source.search_url}
