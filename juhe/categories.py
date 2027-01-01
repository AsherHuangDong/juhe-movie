"""片源内容分类：内部 key 与界面标签分开，旧配置缺省为短剧。"""

from __future__ import annotations

from typing import Tuple

DRAMA = "drama"
OTHER = "other"

CATEGORY_ORDER: Tuple[str, ...] = (DRAMA, OTHER)
CATEGORY_LABELS = {DRAMA: "短剧", OTHER: "其他"}
DEFAULT_CATEGORY = DRAMA


def normalize_category(value: object) -> str:
    """只认已登记的两类；未知值回落默认类，避免片源从界面静默消失。"""
    key = str(value or "").strip().lower()
    return key if key in CATEGORY_LABELS else DEFAULT_CATEGORY


def category_label(value: object) -> str:
    key = normalize_category(value)
    return CATEGORY_LABELS.get(key, key)
