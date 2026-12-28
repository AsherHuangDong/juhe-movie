"""数据模型：所有适配器与界面之间唯一的交换结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Source:
    id: str
    name: str
    base: str
    kind: str = "generic"
    search_url: str = ""
    enabled: bool = True

    @property
    def host(self) -> str:
        from urllib.parse import urlsplit

        return urlsplit(self.base).netloc


@dataclass
class CatalogItem:
    title: str
    url: str
    cover: str = ""
    sub: str = ""
    source_id: str = ""
    source_name: str = ""
    kind: str = ""
    extra: Dict[str, str] = field(default_factory=dict)


@dataclass
class Section:
    title: str
    items: List["CatalogItem"] = field(default_factory=list)
    note: str = ""


@dataclass
class CatalogPage:
    sections: List[Section] = field(default_factory=list)
    pages: int = 1
    page: int = 1
    note: str = ""
    # 站点声明的总条数；None 表示适配器没有提供，只能退回当前页条数。
    total_count: Optional[int] = None

    @property
    def total(self) -> int:
        return sum(len(s.items) for s in self.sections)

    @property
    def total_actual(self) -> int:
        """用于界面展示的真实总数；没有站点总数时退回当前页条数。"""
        if self.total_count is None:
            return self.total
        return max(0, int(self.total_count))


@dataclass
class Episode:
    index: int
    name: str
    url: str
    episode_id: int = 0
    locked: bool = False
    duration: int = 0


@dataclass
class Season:
    name: str
    episodes: List[Episode]
    url: str = ""


@dataclass
class TitleDetail:
    title: str
    cover: str = ""
    desc: str = ""
    tags: List[str] = field(default_factory=list)
    meta: str = ""
    source_id: str = ""
    source_name: str = ""
    kind: str = ""
    url: str = ""
    seasons: List[Season] = field(default_factory=list)
    page_url: str = ""
    note: str = ""

    @property
    def all_episodes(self) -> List[Episode]:
        return [ep for s in self.seasons for ep in s.episodes]


@dataclass
class PlaySpec:
    """一条可播放/可下载的媒体。kind: hls | direct | page"""

    kind: str
    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    quality: str = ""
    note: str = ""
    lines: List[Dict[str, str]] = field(default_factory=list)
    title: str = ""
