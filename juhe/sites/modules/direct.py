"""本机直链：粘贴 m3u8/mp4 即播即下，不参与发现/搜索。"""

from __future__ import annotations

from ...domain import CatalogPage, Episode, PlaySpec, Season, TitleDetail
from ..base import Adapter, register


@register
class DirectAdapter(Adapter):
    kind = "direct"
    supports_discover = False
    supports_search = False

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        return CatalogPage(sections=[], pages=1, page=1)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        return CatalogPage(sections=[], pages=1, page=1)

    def detail(self, url: str) -> TitleDetail:
        name = url.rsplit("/", 1)[-1].split("?")[0] or "在线视频"
        return TitleDetail(title=name, url=url, kind="direct",
                           source_id="direct", source_name="本机直链",
                           seasons=[Season("全部剧集", [Episode(index=1, name=name, url=url)])])

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        kind = "hls" if ".m3u8" in episode.url or ".m3u" in episode.url else "direct"
        return PlaySpec(kind=kind, url=episode.url, headers=self.headers())
