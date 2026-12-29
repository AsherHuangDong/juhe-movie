"""多片源选择：详情展示最全集数，播放/下载优先最高清晰度。

详情页不再让人手动挑源：同剧的每个源都拉一次详情和首集画质，按下面的规则
做一次决定，播放器里仍可随时换源。

- 展示：集数最多的源；集数相同再比画质。
- 播放/下载：在确实包含该季/集的源里，选画质最高的那个；画质相同再选集数多的。
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

from .domain import Episode, TitleDetail

_RES_RE = re.compile(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", re.I)
_P_RE = re.compile(r"(\d{3,4})\s*[pP]\b")
_K_RE = re.compile(r"\b4\s*[kK]\b")


def quality_height(text: str) -> int:
    """从“1080x1920 / 1080P / 4K”里取短边像素；拿不到返回 0。

    竖屏短剧常见 1080x1920，横屏是 1920x1080，两种都用短边做统一比较。
    """
    raw = str(text or "")
    best = 0
    for m in _RES_RE.finditer(raw):
        try:
            short = min(int(m.group(1)), int(m.group(2)))
        except Exception:  # noqa: BLE001
            continue
        best = max(best, short)
    if best:
        return best
    if _K_RE.search(raw):
        return 2160
    for m in _P_RE.finditer(raw):
        try:
            best = max(best, int(m.group(1)))
        except Exception:  # noqa: BLE001
            continue
    return best


def detail_quality(detail: TitleDetail) -> int:
    """详情页自带的画质线索；没有就返回 0，由调用方决定是否实际探测。"""
    bits = [detail.meta, detail.note, " ".join(detail.tags or [])]
    return quality_height(" ".join(str(x or "") for x in bits))


def _sid(detail: TitleDetail) -> str:
    return str(detail.source_id or "")


def _rank_quality(detail: TitleDetail, quality: Dict[str, int]) -> int:
    return int(quality.get(_sid(detail), 0) or 0) or detail_quality(detail)


def episode_at(detail: TitleDetail, season_no: int, episode_no: int
               ) -> Optional[Tuple[Episode, int]]:
    """按 1-based 季/集号取集和它在 `all_episodes` 里的扁平索引。"""
    if season_no < 1 or episode_no < 1:
        return None
    flat = 0
    for si, season in enumerate(detail.seasons, 1):
        for ei, ep in enumerate(season.episodes, 1):
            if si == season_no and ei == episode_no:
                return ep, flat
            flat += 1
    return None


def pick_primary(details: Iterable[TitleDetail],
                 quality: Optional[Dict[str, int]] = None) -> Optional[TitleDetail]:
    """详情页展示源：集数最多优先，其次画质；再保持传入顺序稳定。"""
    rows = [d for d in details if d.all_episodes]
    if not rows:
        return None
    q = quality or {}
    best = None
    best_key = None
    for i, detail in enumerate(rows):
        key = (len(detail.all_episodes), _rank_quality(detail, q), -i)
        if best_key is None or key > best_key:
            best, best_key = detail, key
    return best


def pick_episode_source(details: Iterable[TitleDetail], season_no: int, episode_no: int,
                        quality: Optional[Dict[str, int]] = None
                        ) -> Optional[Tuple[TitleDetail, int]]:
    """播放/下载某集时的源：包含该集、未锁、画质最高，其次集数多。"""
    q = quality or {}
    best = None
    best_key = None
    for i, detail in enumerate(details):
        hit = episode_at(detail, season_no, episode_no)
        if hit is None:
            continue
        ep, flat = hit
        key = (0 if ep.locked else 1,
               _rank_quality(detail, q),
               len(detail.all_episodes),
               -i)
        if best_key is None or key > best_key:
            best, best_key = (detail, flat), key
    return best


def group_by_source(details: Iterable[TitleDetail],
                    targets: Iterable[Tuple[int, int]],
                    quality: Optional[Dict[str, int]] = None
                    ) -> Dict[str, List[Episode]]:
    """把若干 (季,集) 目标按最终会用的源分组，便于一次下载只传一个 source_id。"""
    rows = list(details)
    out: Dict[str, List[Episode]] = {}
    for season_no, episode_no in targets:
        hit = pick_episode_source(rows, season_no, episode_no, quality)
        if hit is None:
            continue
        detail, flat = hit
        sid = _sid(detail)
        if not sid:
            continue
        out.setdefault(sid, []).append(detail.all_episodes[flat])
    return out
