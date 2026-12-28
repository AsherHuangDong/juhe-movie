"""站点包入口：自动发现 `modules/` 下的适配器，并把 spec 目录里的 JSON 站接上。

约定：
- `modules/*.py` 里每个适配器用 `@register` 登记 kind / domains；
- `specs/*.json` 是声明式站点，新增站零代码；
- 都没命中时回落到 `GenericAdapter`（HTML 嗅探）。
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Dict, List, Optional

from ..config import Settings
from ..domain import Source
from .base import DOMAINS, KINDS, Adapter

_MODULES = ("juhe.sites.modules",)
LOAD_ERRORS = {}
_loaded = False


def load_all(force: bool = False) -> None:
    """导入全部适配器模块；重复调用无副作用。"""
    global _loaded
    if _loaded and not force:
        return
    for pkg_name in _MODULES:
        try:
            pkg = importlib.import_module(pkg_name)
        except Exception:  # noqa: BLE001 单模块导入失败不能拖垮整个片源系统
            continue
        for info in pkgutil.iter_modules(pkg.__path__):
            if info.name.startswith("_") or info.name == "template":
                continue
            try:
                importlib.import_module(f"{pkg_name}.{info.name}")
            except Exception as exc:  # noqa: BLE001 单个站点坏了不拖垮全部，但要留下原因
                LOAD_ERRORS[info.name] = f"{type(exc).__name__}: {exc}"
                continue
    _loaded = True


def _by_domain(base: str) -> Optional[type]:
    host = ""
    try:
        from urllib.parse import urlsplit

        host = (urlsplit(base).hostname or "").lower()
    except Exception:  # noqa: BLE001
        pass
    if not host:
        return None
    best = None
    for suffix, cls in DOMAINS.items():
        if host == suffix or host.endswith("." + suffix):
            if best is None or len(suffix) > len(best[0]):
                best = (suffix, cls)
    return best[1] if best else None


def adapter_for(source: Source) -> Adapter:
    load_all()
    if source.kind == "direct":
        from .modules.direct import DirectAdapter

        return DirectAdapter(source)
    cls = KINDS.get(source.kind) if source.kind not in ("generic", "spec") else None
    cls = cls or _by_domain(source.base)
    if cls is not None:
        return cls(source)
    # 声明式 spec：按 id / 域名匹配
    from .spec import SpecAdapter

    spec = SpecAdapter.match(source)
    if spec is not None:
        return spec
    from .modules.generic import GenericAdapter

    return GenericAdapter(source)


def kind_for_url(base: str, fallback: str = "generic") -> str:
    """按已知域名给出适配器 kind，供片源页添加时落库。"""
    load_all()
    cls = _by_domain(base)
    return str(getattr(cls, "kind", "") or fallback) if cls is not None else fallback


def active_sources(settings: Settings) -> List[Source]:
    return [s for s in settings.load_sources() if s.enabled and s.kind != "direct"]


def adapter_map(settings: Settings) -> Dict[str, Adapter]:
    return {s.id: adapter_for(s) for s in settings.load_sources() if s.enabled or s.kind == "direct"}


def known_kinds() -> List[str]:
    load_all()
    return sorted(KINDS)


def describe_registry() -> List[dict]:
    """给「片源管理」页展示：kind、域名、是否 spec。"""
    load_all()
    out = [{"kind": k, "domains": [d for d, c in DOMAINS.items() if c is v]}
           for k, v in sorted(KINDS.items())]
    from .spec import list_specs

    for spec in list_specs():
        out.append({"kind": spec.get("kind") or spec.get("id"), "domains": spec.get("domains") or [],
                    "spec": True})
    return out


def load_errors() -> Dict[str, str]:
    load_all()
    return dict(LOAD_ERRORS)


__all__ = ["adapter_for", "kind_for_url", "active_sources", "adapter_map", "load_all", "known_kinds",
           "describe_registry", "load_errors", "Adapter"]
