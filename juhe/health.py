"""片源契约与分项体检。

契约回答“这个片源支持什么”，体检回答“现在还能不能用”。体检按
首页目录 / 搜索接口 / 详情 / 播放解析 四项分别记录结果：
- 任一项失败，整体不再是“正常”，而是“部分不可用”或“异常”；
- 每项的耗时、条目数、错误都写进 `stages`，片源页 tooltip 直接展示；
- 单项失败不影响其它项继续测试，方便判断是站点改版还是临时网络问题。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
from typing import Callable, Dict, List, Optional
from urllib.parse import urljoin

import requests

from .config import HEALTH_FILE
from .domain import Source
from .evidence import classify_error, summarize_error_classes
from .sites import adapter_for

STAGE_NAMES = {
    "homepage": "首页",
    "search": "搜索接口",
    "cover": "封面",
    "detail": "详情",
    "resolve": "播放解析",
    "download": "下载链路",
}


class SourceHealthStore:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or HEALTH_FILE
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)

    def load(self) -> Dict[str, dict]:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except Exception:  # noqa: BLE001
                return {}
        items = raw.get("items") if isinstance(raw, dict) else None
        return {str(k): v for k, v in (items or {}).items() if isinstance(v, dict)}

    def get(self, source_id: str) -> dict:
        return self.load().get(str(source_id), {})

    def merge(self, rows: Dict[str, dict]) -> None:
        if not rows:
            return
        with self._lock:
            data = self.load()
            data.update(rows)
            payload = {"checked_at": time.time(), "items": data}
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)


def _run_stage(stages: Dict[str, dict], name: str,
               fn: Callable[[], dict]) -> dict:
    """执行一个体检阶段并记录耗时；异常写进本阶段，不向上抛。"""
    started = time.time()
    row: Dict[str, object] = {"ok": False, "ms": 0, "error": "", "errorClass": ""}
    try:
        row.update(fn() or {})
        row["ok"] = True
    except Exception as exc:  # noqa: BLE001
        row["ok"] = False
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
        row["errorClass"] = getattr(exc, "errorClass", "") or classify_error(exc)
    row["ms"] = int((time.time() - started) * 1000)
    stages[name] = row
    return row


def _looks_like_image(data: bytes) -> bool:
    if not data or len(data) < 16:
        return False
    return (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")
            or data.startswith(b"GIF8")
            or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
            or data[4:12] in (b"ftypavif", b"ftypavis"))


def _probe_media(spec) -> dict:
    """只取第一条媒体分片的前 64KB，验证“地址可达 + 有真实数据”，不整集下载。"""
    headers = dict(getattr(spec, "headers", {}) or {})
    url = str(getattr(spec, "url", "") or "")
    kind = str(getattr(spec, "kind", "") or "")
    if not url:
        raise RuntimeError("播放地址为空")
    if kind == "hls" or ".m3u8" in url.lower():
        r = requests.get(url, headers=headers, timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(f"播放列表 HTTP {r.status_code}")
        segment = ""
        for line in r.text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                segment = urljoin(r.url, line)
                break
        if not segment:
            raise RuntimeError("播放列表没有分片")
        # 主播放列表可能先指向子播放列表；最多再下钻一层。
        if ".m3u8" in segment.lower():
            sub = requests.get(segment, headers=headers, timeout=30)
            if sub.status_code >= 400:
                raise RuntimeError(f"子播放列表 HTTP {sub.status_code}")
            for line in sub.text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    segment = urljoin(sub.url, line)
                    break
        rr = requests.get(segment, headers={**headers, "Range": "bytes=0-65535"},
                          timeout=30, stream=True)
        if rr.status_code not in (200, 206):
            raise RuntimeError(f"首个分片 HTTP {rr.status_code}")
        data = rr.raw.read(65536)
        rr.close()
        if len(data) < 1024:
            raise RuntimeError(f"首个分片只有 {len(data)} 字节")
        return {"kind": "hls", "bytes": len(data)}
    rr = requests.get(url, headers={**headers, "Range": "bytes=0-65535"},
                      timeout=30, stream=True)
    if rr.status_code not in (200, 206):
        raise RuntimeError(f"媒体地址 HTTP {rr.status_code}")
    data = rr.raw.read(65536)
    rr.close()
    if len(data) < 1024:
        raise RuntimeError(f"媒体只有 {len(data)} 字节")
    return {"kind": "direct", "bytes": len(data)}


def probe_source(source: Source, deep: bool = False) -> dict:
    """按首页/搜索/详情/播放解析四项体检；deep=True 时跑播放解析。"""
    started = time.time()
    adapter = adapter_for(source)
    stages: Dict[str, dict] = {}
    row: Dict[str, object] = {
        "source_id": source.id,
        "name": source.name,
        "ok": False,
        "partial": False,
        "checked_at": started,
        "latency_ms": 0,
        "stage": "contract",
        "error": "",
        "errorClass": "",
        "items": 0,
        "episodes": 0,
        "stages": stages,
        "contract": {},
    }

    try:
        row["contract"] = adapter.contract()
    except Exception as exc:  # noqa: BLE001
        _run_stage(stages, "homepage", lambda: (_ for _ in ()).throw(exc))
        row.update(stage="contract", error=f"{type(exc).__name__}: {exc}"[:300],
                   errorClass=classify_error(exc))
        row["latency_ms"] = int((time.time() - started) * 1000)
        return row

    # 直链这类既没有目录也没有搜索的片源，体检没有可跑的分项。
    if not getattr(adapter, "supports_discover", True) and \
            not getattr(adapter, "supports_search", True):
        for name in ("homepage", "search", "cover", "detail", "resolve", "download"):
            stages[name] = {"ok": True, "ms": 0, "error": "",
                            "skipped": True, "note": "该片源不提供发现目录"}
        row.update(ok=True, stage="skipped", error="该片源不提供发现目录")
        row["latency_ms"] = int((time.time() - started) * 1000)
        return row

    first_item = None
    home_items = []
    episodes = []
    preview_asset = None
    play_spec = None
    preview_source = str(getattr(adapter, "asset_role", "") or "") == "preview"

    if getattr(adapter, "supports_discover", True):
        def homepage() -> dict:
            page = adapter.discover("updated", 1)
            items = [item for sec in (page.sections or []) for item in (sec.items or [])]
            nonlocal first_item, home_items
            first_item = items[0] if items else None
            home_items = items
            row["items"] = len(items)
            if not items:
                raise RuntimeError("目录为空")
            return {"items": len(items)}

        _run_stage(stages, "homepage", homepage)
    else:
        stages["homepage"] = {"ok": True, "ms": 0, "error": "",
                              "skipped": True, "note": "该片源不提供发现目录"}

    if first_item is not None and getattr(first_item, "cover", ""):
        def cover() -> dict:
            data = adapter.fetch_cover(first_item.cover)
            if not data:
                raise RuntimeError("封面为空")
            if not _looks_like_image(data):
                raise RuntimeError(f"封面不是可解码图片（前 8 字节 {data[:8].hex()}）")
            return {"bytes": len(data)}

        _run_stage(stages, "cover", cover)
    else:
        stages["cover"] = {"ok": True, "ms": 0, "error": "",
                           "skipped": True, "note": "该源未提供封面地址"}

    if getattr(adapter, "supports_search", True):
        title = getattr(first_item, "title", "") or "剧"
        try:
            keyword = adapter.probe_keyword(title)
        except Exception:  # noqa: BLE001
            keyword = (title or "剧")[:6]
        keyword = str(keyword or "剧")[:12]

        def search() -> dict:
            page = adapter.search(keyword, 1)
            count = sum(len(sec.items or []) for sec in (page.sections or []))
            return {"items": count, "keyword": keyword}

        _run_stage(stages, "search", search)
    else:
        stages["search"] = {"ok": True, "ms": 0, "error": "",
                            "skipped": True, "note": "该片源不提供搜索"}

    if first_item is not None and preview_source:
        def detail() -> dict:
            """预告源没有选集，详情阶段按“能拿到公开预告”判定。

            站点头几部作品不一定有 free preview（VR/8K 常见），所以抽查
            前 6 条，命中一条就算详情能力正常；把“部分作品无预告”如实
            写进分项，而不是把整个片源标成“部分不可用”。
            """
            nonlocal episodes, preview_asset
            episodes = []
            row["episodes"] = 0
            candidates = list(home_items[:6]) or [first_item]
            seen = 0
            without_preview = 0
            last_error = None
            for item in candidates:
                try:
                    detail_obj = adapter.detail(item.url)
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    without_preview += 1
                    continue
                seen += 1
                assets = list(getattr(detail_obj, "previews", []) or [])
                if not assets:
                    without_preview += 1
                    continue
                preview_asset = assets[0]
                row["previews"] = len(assets)
                return {"previews": len(assets), "checked": len(candidates),
                        "without_preview": without_preview}
            if last_error is not None and seen == 0:
                raise last_error
            raise RuntimeError(
                f"详情没有公开预告（抽查 {len(candidates)} 条，{without_preview} 条无 free preview）")

        _run_stage(stages, "detail", detail)
    elif first_item is not None:
        def detail() -> dict:
            detail_obj = adapter.detail(first_item.url)
            eps = detail_obj.all_episodes
            nonlocal episodes
            episodes = eps
            row["episodes"] = len(eps)
            if not eps:
                raise RuntimeError("详情没有选集")
            return {"episodes": len(eps)}

        _run_stage(stages, "detail", detail)
    else:
        stages["detail"] = {"ok": True, "ms": 0, "error": "",
                            "skipped": True,
                            "note": "没有目录条目可查详情"}

    if deep and (episodes or preview_asset is not None):
        def resolve() -> dict:
            nonlocal play_spec
            if preview_asset is not None:
                from .domain import Episode
                target = Episode(index=1, name=str(preview_asset.title or "预告"),
                                 url=str(preview_asset.url or ""), role="preview")
            else:
                target = episodes[0]
            play_spec = adapter.resolve(target)
            if not getattr(play_spec, "url", ""):
                raise RuntimeError("解析结果没有播放地址")
            return {"episode": target.index, "kind": play_spec.kind,
                    "role": "preview" if preview_asset is not None else "feature"}

        _run_stage(stages, "resolve", resolve)
    elif deep:
        stages["resolve"] = {"ok": True, "ms": 0, "error": "",
                             "skipped": True, "note": "没有可解析的集"}
    else:
        stages["resolve"] = {"ok": True, "ms": 0, "error": "",
                             "skipped": True, "note": "未要求深检"}

    if deep and play_spec is not None:
        def download() -> dict:
            return _probe_media(play_spec)

        _run_stage(stages, "download", download)
    elif deep:
        reason = "播放解析失败，未验证下载" if (episodes or preview_asset is not None) else "没有可下载的集"
        stages["download"] = {"ok": True, "ms": 0, "error": "",
                              "skipped": True, "note": reason}
    else:
        stages["download"] = {"ok": True, "ms": 0, "error": "",
                              "skipped": True, "note": "未要求深检"}

    active = [v for v in stages.values() if not v.get("skipped")]
    failed = [(name, v) for name, v in stages.items()
              if not v.get("skipped") and not v.get("ok")]
    passed = [name for name, v in stages.items()
              if not v.get("skipped") and v.get("ok")]
    row["ok"] = not failed
    row["partial"] = bool(failed and passed)
    if failed:
        row["stage"] = failed[0][0]
        row["errorClass"] = str(failed[0][1].get("errorClass") or "")
        row["error"] = "；".join(
            f"{STAGE_NAMES.get(name, name)}：{str(v.get('error') or '失败')[:180]}"
            for name, v in failed)
    else:
        row["stage"] = "ok" if active else "skipped"
        row["error"] = ""
        row["errorClass"] = ""
    row["latency_ms"] = int((time.time() - started) * 1000)
    return row


def probe_sources(sources: List[Source], deep: bool = False,
                  max_workers: int = 2) -> Dict[str, dict]:
    """并行体检多个片源；单个源失败不影响其他片源。"""
    rows: Dict[str, dict] = {}
    if not sources:
        return rows
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(sources))) as pool:
        futures = {pool.submit(probe_source, src, deep): src for src in sources}
        for fut, src in futures.items():
            try:
                rows[src.id] = fut.result(timeout=120)
            except Exception as exc:  # noqa: BLE001
                rows[src.id] = {
                    "source_id": src.id, "name": src.name, "ok": False,
                    "partial": False, "checked_at": time.time(), "latency_ms": 0,
                    "stage": "probe",
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                    "errorClass": classify_error(exc),
                    "items": 0, "episodes": 0, "stages": {}, "contract": {},
                }
    return rows


def _failed_stage_names(row: dict) -> List[str]:
    stages = row.get("stages") or {}
    names = []
    for name, info in stages.items():
        if isinstance(info, dict) and not info.get("skipped") and not info.get("ok"):
            names.append(STAGE_NAMES.get(name, name))
    return names


def error_class_failures(rows: List[dict]) -> List[dict]:
    """把片源行里的失败环节摊平成 ``source_id/stage/errorClass`` 清单。"""
    failures: List[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        found_stage = False
        for stage, info in (row.get("stages") or {}).items():
            if not isinstance(info, dict) or info.get("skipped") or info.get("ok"):
                continue
            found_stage = True
            failures.append({
                "source_id": str(row.get("source_id") or ""),
                "source_name": str(row.get("name") or ""),
                "stage": str(stage),
                "errorClass": str(info.get("errorClass") or ""),
            })
        # 探测线程整体失败时没有环节行，但行级仍有 errorClass。
        if not found_stage and str(row.get("errorClass") or ""):
            failures.append({
                "source_id": str(row.get("source_id") or ""),
                "source_name": str(row.get("name") or ""),
                "stage": str(row.get("stage") or "probe"),
                "errorClass": str(row.get("errorClass") or ""),
            })
    return failures


def error_class_summary(rows: List[dict]) -> dict:
    """报告级 errorClass 汇总：四类计数 + 每条失败归属的片源与环节。"""
    return summarize_error_classes(error_class_failures(rows))


def health_text(row: dict) -> str:
    if not row:
        return "未体检"
    if str(row.get("stage") or "") == "skipped":
        stages = row.get("stages") or {}
        if not stages or all(v.get("skipped") for v in stages.values() if isinstance(v, dict)):
            return "跳过"
    failed = _failed_stage_names(row)
    if row.get("ok"):
        return f"正常 · {int(row.get('latency_ms') or 0)}ms"
    if failed:
        if row.get("partial"):
            return "部分不可用 · " + "/".join(failed)
        return "异常 · " + "/".join(failed)
    stage = str(row.get("stage") or "")
    return f"异常 · {STAGE_NAMES.get(stage, stage)}" if stage else "异常"


def health_tip(row: dict) -> str:
    if not row:
        return "还没有体检记录"
    contract = row.get("contract") or {}
    caps = []
    if contract.get("discover"):
        caps.append("目录")
    if contract.get("search"):
        caps.append("搜索")
    if contract.get("detail"):
        caps.append("详情")
    if contract.get("resolve"):
        caps.append("播放")
    stages = row.get("stages") or {}
    if isinstance(stages.get("cover"), dict) and not stages["cover"].get("skipped"):
        caps.append("封面")
    if isinstance(stages.get("download"), dict) and not stages["download"].get("skipped"):
        caps.append("下载")
    lines = [
        f"状态：{health_text(row)}",
        f"条目：{row.get('items', 0)} · 集数：{row.get('episodes', 0)}",
        f"能力：{'/'.join(caps) or '未知'}",
    ]
    if row.get("previews"):
        lines.insert(2, f"预告：{int(row.get('previews') or 0)} 条")
    if stages:
        lines.append("分项：")
        for name in ("homepage", "search", "cover", "detail", "resolve", "download"):
            info = stages.get(name)
            if not isinstance(info, dict):
                continue
            label = STAGE_NAMES.get(name, name)
            if info.get("skipped"):
                note = info.get("note") or "跳过"
                lines.append(f"- {label}：跳过（{note}）")
            elif info.get("ok"):
                bits = [f"{int(info.get('ms') or 0)}ms"]
                if info.get("items") is not None:
                    bits.append(f"{info.get('items')} 条")
                if info.get("previews") is not None:
                    bits.append(f"{info.get('previews')} 条预告")
                if info.get("episodes") is not None:
                    bits.append(f"{info.get('episodes')} 集")
                if info.get("without_preview"):
                    bits.append(f"{info.get('without_preview')} 条无公开预告")
                lines.append(f"- {label}：正常（{'，'.join(bits)}）")
            else:
                lines.append(f"- {label}：失败（{str(info.get('error') or '')[:160]}）")
    if contract.get("session_hint"):
        lines.append(f"会话：{contract['session_hint']}")
    if row.get("error"):
        lines.append(f"原因：{row['error']}")
    return "\n".join(lines)
