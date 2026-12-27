"""播放解析缓存。

只缓存内存中的 `PlaySpec`，不落盘、不记录 URL。预解析下一集和手动重进同一集
都走这里；缓存过期或条目过多时自动淘汰，避免把签名地址长期留在内存里。
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional

from .domain import PlaySpec


@dataclass
class _Entry:
    spec: PlaySpec
    created: float


class ResolveCache:
    """按 (片源, 作品, 集, 线路) 缓存播放地址。"""

    def __init__(self, ttl: float = 900.0, max_entries: int = 32,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl = max(1.0, float(ttl))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._rows: "OrderedDict[str, _Entry]" = OrderedDict()

    def get(self, key: str) -> Optional[PlaySpec]:
        if not key:
            return None
        row = self._rows.get(key)
        if row is None:
            return None
        if self._clock() - row.created > self.ttl:
            self._rows.pop(key, None)
            return None
        self._rows.move_to_end(key)
        return row.spec

    def put(self, key: str, spec: PlaySpec) -> None:
        if not key or spec is None:
            return
        self._rows[key] = _Entry(spec=spec, created=self._clock())
        self._rows.move_to_end(key)
        while len(self._rows) > self.max_entries:
            self._rows.popitem(last=False)

    def pop(self, key: str) -> Optional[PlaySpec]:
        row = self._rows.pop(key, None)
        return row.spec if row else None

    def clear(self) -> None:
        self._rows.clear()

    def __len__(self) -> int:
        return len(self._rows)
