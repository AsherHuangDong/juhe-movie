"""片源内容分类：内部 key 与界面标签分开，旧配置缺省为短剧。

``ALL`` 是发现页的虚拟分类，不是片源分类：它表示不过滤片源。片源的
分类仍只有 ``DRAMA`` 与 ``OTHER``，旧配置缺省仍回落短剧；这样新增
「全部」不会把没有写 category 的旧片源从短剧里挪走。
"""
from __future__ import annotations

from typing import Tuple

DRAMA = "drama"
OTHER = "other"
ALL = "all"

# 片源页下拉只允许真实分类；「全部」不能写进片源配置。
CATEGORY_ORDER: Tuple[str, ...] = (DRAMA, OTHER)
# 发现页分类 chip 的顺序：全部、短剧、其他。
VIEW_CATEGORY_ORDER: Tuple[str, ...] = (ALL, DRAMA, OTHER)
CATEGORY_LABELS = {ALL: "全部", DRAMA: "短剧", OTHER: "其他"}
DEFAULT_CATEGORY = DRAMA
# 发现页默认展示「全部」：搜索时不会因为停在「短剧」而看不到其他分类。
DEFAULT_VIEW_CATEGORY = ALL


def normalize_category(value: object) -> str:
    """只认已登记的分类；未知值回落默认类，避免片源从界面静默消失。

    这里接受 ``ALL`` 是为了让聚合流与发现页共用同一个 key；片源配置
    不会产生 ``all``，片源页也不会提供该选项。
    """
    key = str(value or "").strip().lower()
    return key if key in CATEGORY_LABELS else DEFAULT_CATEGORY


def category_label(value: object) -> str:
    key = normalize_category(value)
    return CATEGORY_LABELS.get(key, key)
