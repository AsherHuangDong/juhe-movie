"""新增站点适配器模板（文件名固定为 template.py，load_all 会跳过它）。

什么时候用模板，而不是 `specs/<id>.json`？
- 站点是 JSON API、字段固定、不需要特殊签名/解密：直接写 spec JSON，零代码。
- 站点是 HTML 页面、需要登录态/Cookie、需要自己拼签名、或多步请求：复制本文件为
  `juhe/sites/modules/<站点>.py`，实现 4 个契约方法，并在类上加 `@register`。

约定：
- 只依赖 `...domain`、`..base`、标准库/requests；
- 类属性 `kind` 与 `domains` 至少给一个，否则只能在片源里手动指定 kind；
- 网络失败要抛出带原因的异常，界面会把原因显示出来；
- 解析得到的 PlaySpec 若要带 Cookie/Referer，放进 `headers`，本机流代理会原样转发。
"""

from __future__ import annotations

from typing import List

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Section, TitleDetail
from ..base import Adapter, register

BASE = "https://example.com"
# 这里放站点常量：API 路径、公共 key、固定 header 等。


# @register
class ExampleAdapter(Adapter):
    kind = "example"          # 片源 kind；同名 spec 或片源 kind 会命中这里
    aliases = ("example",)    # 兼容旧 kind 写法
    domains = ("example.com",)  # 按片源 base 自动命中，支持子域

    # ---- 可选：站点自定义请求头/会话 ----
    def headers(self) -> dict:
        h = super().headers()
        h["Referer"] = BASE + "/"
        return h

    # ---- 目录 ----
    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        data = self._api("/api/list", {"sort": sort, "page": page})
        items: List[CatalogItem] = [self._item(x) for x in data.get("list") or []]
        return CatalogPage(
            sections=[Section(self.source.name, items, "站内目录")],
            pages=max(1, int(data.get("pages") or page)), page=page,
        )

    # ---- 搜索 ----
    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        keyword = (keyword or "").strip()
        if not keyword:
            return CatalogPage(sections=[], pages=1, page=page)
        data = self._api("/api/search", {"q": keyword, "page": page})
        items = [self._item(x) for x in data.get("list") or []]
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, "站内搜索")],
            pages=max(1, int(data.get("pages") or page)), page=page,
        )

    # ---- 详情 + 季集 ----
    def detail(self, url: str) -> TitleDetail:
        data = self._api("/api/detail", {"url": url})
        episodes = [
            Episode(index=int(x.get("n") or i + 1),
                    name=str(x.get("name") or f"第{i + 1}集"),
                    url=str(x.get("url") or ""),
                    locked=bool(x.get("paid")))
            for i, x in enumerate(data.get("episodes") or [])
        ]
        return TitleDetail(
            title=str(data.get("title") or ""),
            cover=str(data.get("cover") or ""),
            desc=str(data.get("desc") or ""),
            tags=[str(t) for t in data.get("tags") or []],
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, seasons=[Season("全部剧集", episodes)] if episodes else [],
        )

    # ---- 播放 ----
    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        data = self._api("/api/play", {"id": episode.url, "line": line})
        playlist = str(data.get("url") or "")
        if not playlist:
            raise RuntimeError("接口没有返回播放地址")
        return PlaySpec(
            kind="hls" if ".m3u8" in playlist else "direct",
            url=playlist, headers=self.headers(), quality=quality, title=episode.name,
            lines=[{"name": str(x.get("name") or f"线路{i + 1}"), "url": str(x.get("url") or "")}
                   for i, x in enumerate(data.get("lines") or [])],
        )

    # ---- 内部工具 ----
    def _item(self, raw: dict) -> CatalogItem:
        return CatalogItem(
            title=str(raw.get("title") or ""), url=str(raw.get("url") or ""),
            cover=str(raw.get("cover") or ""), sub=str(raw.get("episodes") or ""),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
        )

    def _api(self, path: str, params: dict) -> dict:
        r = self.session().get(BASE + path, params=params, headers=self.headers(), timeout=25)
        r.raise_for_status()
        return r.json()
