"""数据模型：所有适配器与界面之间唯一的交换结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class Source:
    id: str
    name: str
    base: str
    kind: str = "generic"
    search_url: str = ""
    enabled: bool = True
    category: str = "drama"

    @property
    def host(self) -> str:
        from urllib.parse import urlsplit

        return urlsplit(self.base).netloc


@dataclass
class PreviewAsset:
    """一部作品的附属预告/视频简介；不是第二部作品，也不占集号。"""

    title: str
    url: str
    source_id: str = ""
    source_name: str = ""
    kind: str = ""
    cover: str = ""
    duration_ms: int = 0
    desc: str = ""
    product_code: str = ""
    text_only: bool = False
    note: str = ""
    asset_role: str = "preview"
    title_zh: str = ""


@dataclass
class CatalogItem:
    title: str
    url: str
    cover: str = ""
    sub: str = ""
    source_id: str = ""
    source_name: str = ""
    kind: str = ""
    # 封面可能来自附属预告源（竖版海报），封面请求必须走它自己的会话。
    cover_source_id: str = ""
    extra: Dict[str, str] = field(default_factory=dict)
    # 作品级收敛：同一部剧在发现/搜索里只出一张卡，variants 保存各片源入口。
    work_id: int = 0
    variants: List["CatalogItem"] = field(default_factory=list)
    # 预告源：feature 是正片，preview 是附属资产；preview 不单独成卡。
    asset_role: str = "feature"
    product_code: str = ""
    previews: List[PreviewAsset] = field(default_factory=list)
    preview_only: bool = False
    # 原文保持不变（搜索、去重、复制链接都用原文）；界面优先显示中文译文。
    title_zh: str = ""

    @property
    def display_title(self) -> str:
        return self.title_zh or self.title

    @property
    def source_count(self) -> int:
        return len(self.variants) if self.variants else 1

    @property
    def has_preview(self) -> bool:
        return bool(self.previews)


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
    # 作品级聚合页的附加信息：一部剧一张卡，同一部剧不再按源重复。
    aggregated: bool = False
    source_total: int = 0
    source_ok: int = 0
    errors: List[Tuple["Source", str]] = field(default_factory=list)
    # 多源聚合流的“末尾页”：不是顺序扫描出来的第 N 页，而是各片源最后一页
    # 合并后的只读视图，避免为了看末尾把上万部作品全部扫一遍。
    tail: bool = False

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
    role: str = "feature"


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
    # 作品身份与附属资产：feature=正片，preview=预告；预告不参与集号/继续观看。
    asset_role: str = "feature"
    product_code: str = ""
    previews: List[PreviewAsset] = field(default_factory=list)
    preview_only: bool = False
    # 标题/简介/标签保留原文，界面优先显示中文译文；原文用于换源匹配与复制。
    title_zh: str = ""
    desc_zh: str = ""
    tags_zh: List[str] = field(default_factory=list)

    @property
    def display_title(self) -> str:
        return self.title_zh or self.title

    @property
    def display_desc(self) -> str:
        return self.desc_zh or self.desc

    @property
    def display_tags(self) -> List[str]:
        return self.tags_zh or self.tags

    @property
    def all_episodes(self) -> List[Episode]:
        return [ep for s in self.seasons for ep in s.episodes]

    @property
    def is_preview(self) -> bool:
        return self.asset_role == "preview"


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
