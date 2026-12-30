"""假适配器：每个环节都能单独弄坏，用来验证体检的环节归因。"""

from __future__ import annotations

from juhe.domain import CatalogItem, CatalogPage, Episode, PlaySpec, Section, Season, Source, TitleDetail
from juhe.sites.base import Adapter


def make_source(source_id: str = "fake", kind: str = "fake") -> Source:
    return Source(source_id, "假源", "https://fake.local", kind)


class FakeAdapter(Adapter):
    """默认全链路正常；构造参数里的 `broken` 指定哪一步抛错。"""

    kind = "fake"
    domains = ("fake.local",)

    def __init__(self, source: Source, broken: str = "", discover_empty: bool = False) -> None:
        super().__init__(source)
        self.broken = broken
        self.discover_empty = discover_empty

    def _maybe_fail(self, stage: str) -> None:
        if self.broken == stage:
            raise RuntimeError(f"{stage} 环节故意失败")

    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        self._maybe_fail("homepage")
        if self.discover_empty:
            return CatalogPage(sections=[Section("最新", [])])
        item = CatalogItem(title="示例剧", url="https://fake.local/d/1", cover="https://fake.local/c.jpg",
                           source_id=self.source.id, kind=self.kind)
        return CatalogPage(sections=[Section("最新", [item])], total_count=1)

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        self._maybe_fail("search")
        item = CatalogItem(title="示例剧", url="https://fake.local/d/1", source_id=self.source.id)
        return CatalogPage(sections=[Section("搜索", [item])])

    def detail(self, url: str) -> TitleDetail:
        self._maybe_fail("detail")
        eps = [] if self.broken == "no_episodes" else [
            Episode(index=1, name="第1集", url=url + "/ep-1"),
            Episode(index=2, name="第2集", url=url + "/ep-2"),
        ]
        return TitleDetail(title="示例剧", url=url, seasons=[Season("第1季", eps)])

    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        self._maybe_fail("resolve")
        return PlaySpec(kind="direct", url="https://fake.local/v/1.mp4", headers={})

    def fetch_cover(self, url: str) -> bytes:
        self._maybe_fail("cover")
        return b"\xff\xd8\xff" + b"0" * 32
