#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发现页数据层：一个客户端里按「片源」分成多份片单。

- youzi 型源：走站内 catalogue 浏览接口，可翻页、可换排序；
- generic 型源：抓站点首页里指向详情页的静态链接（标题/封面/简介），只做目录；
- direct 型源：不参与发现（它是给「链接解析」用的）。
"""
import concurrent.futures
import json
import os
import re
import urllib.parse

import jy_core as J
import youzi_api as Y
import youzi_dl as D

HERE = os.path.dirname(os.path.abspath(__file__))
COVER_CACHE = os.path.join(HERE, "juhe_cache", "generic_covers.json")

DETAIL_RE = re.compile(r"/(?:drama|video|detail|series|play|movie|vod|show)/")
ID_RE = re.compile(r"/(?:[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)/?$")


def _http():
    h = D.Http()
    try:
        D.bootstrap_account(h)
    except Exception:  # noqa: BLE001
        pass
    return h


def youzi_section(src, sort="updated", page=1, limit=24):
    http = _http()
    res = Y.browse(http, sort=sort, page=page)
    items = []
    for c in res.get("items") or []:
        items.append({"title": c["title"], "url": c["url"], "cover": c.get("cover", ""),
                      "sub": " · ".join(x for x in [c.get("episodes"), c.get("updated")] if x),
                      "source": src["id"], "sourceName": src.get("name"),
                      "kind": "youzi"})
    return {"id": src["id"], "name": src.get("name"), "kind": "youzi",
            "items": items[:limit], "pages": res.get("pages", 1), "page": res.get("page", page),
            "note": "站内目录接口", "error": None}


_COVERS = None


def _cover_cache():
    global _COVERS
    if _COVERS is None:
        try:
            with open(COVER_CACHE, encoding="utf-8") as f:
                _COVERS = json.load(f)
        except Exception:  # noqa: BLE001
            _COVERS = {}
    return _COVERS


def _save_covers():
    try:
        os.makedirs(os.path.dirname(COVER_CACHE), exist_ok=True)
        tmp = COVER_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_cover_cache(), f, ensure_ascii=False)
        os.replace(tmp, COVER_CACHE)
    except Exception:  # noqa: BLE001
        pass


def _og_cover(url):
    """详情页 og:image 回填（通用源首页封面多是懒加载占位图）。"""
    cache = _cover_cache()
    if url in cache:
        return cache[url]
    img = ""
    try:
        html = J.NET.text(url, referer=url)
        for pat in (r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"',
                    r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"',
                    r'<link[^>]+rel="image_src"[^>]+href="([^"]+)"'):
            m = re.search(pat, html)
            if m:
                img = urllib.parse.urljoin(url, m.group(1))
                break
    except Exception:  # noqa: BLE001
        pass
    cache[url] = img
    return img


def _label_of(inner: str, raw_tag: str) -> str:
    text = re.sub(r"<[^>]+>", " ", inner)
    text = re.sub(r"\s+", " ", text).strip()
    alt = ""
    m = re.search(r'<img[^>]+(?:alt|data-alt)="([^"]*)"', inner)
    if m:
        alt = m.group(1).strip()
    al = re.search(r'aria-label="(?:查看详情：)?([^"]*)"', raw_tag)
    label = alt or (al.group(1) if al else "") or text
    label = re.sub(r"^(TOP\d+|NO\.?\d+|第\d+名)\s*", "", label)
    label = re.sub(r"^\d+(?:\.\d+)?W?播放\s*", "", label, flags=re.I)
    label = re.sub(r"^(完结|更新至\d+集|全\d+集)\s*", "", label)
    label = re.split(r"[，。！？|]", label)[0].strip()
    return label[:40]


def _site_cover_candidate(base: str, item: dict) -> str:
    """部分通用站把封面放在外部图床并返回加密响应；站内有按作品 id 的封面端点。"""
    path = urllib.parse.urlsplit(str(item.get("url") or "")).path.rstrip("/")
    m = re.search(r"/(?:video|drama|detail|series|play|movie|vod|show)/([^/]+)$", path)
    if not m:
        return ""
    vid = m.group(1)
    current = urllib.parse.urlsplit(str(item.get("cover") or ""))
    # 已经是站内封面端点就不用再探测
    if current.path.rstrip("/").endswith(f"/share/video/{vid}/cover"):
        return ""
    # 站内普通图片不强行替换；空封面和外部图床才尝试站内端点
    if current.netloc and current.netloc == urllib.parse.urlsplit(base).netloc:
        return ""
    return urllib.parse.urljoin(base, f"/share/video/{vid}/cover")


def _probe_image_url(url: str, referer: str) -> bool:
    try:
        st, body, headers = J.NET.get(url, referer=referer, retries=3)
        magic = body[:4]
        ctype = str((headers or {}).get("Content-Type") or "").lower()
        return (st == 200 and bool(body) and
                (magic.startswith(b"\xff\xd8") or magic.startswith(b"\x89PNG") or
                 magic.startswith(b"GIF8") or
                 (magic.startswith(b"RIFF") and body[8:12] == b"WEBP") or
                 ctype.startswith("image/")))
    except Exception:  # noqa: BLE001
        return False


def generic_section(src, limit=24):
    base = (src.get("base") or "").strip()
    if not base:
        raise RuntimeError("该源没有填写网站地址")
    html = J.NET.text(base, referer=base)
    seen, items = set(), []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href = urllib.parse.urljoin(base, m.group(1))
        if not DETAIL_RE.search(href) or not ID_RE.search(href):
            continue
        inner = m.group(2)
        label = _label_of(inner, html[max(0, m.start()):m.start() + 400])
        if len(label) < 2:
            continue
        cover = ""
        win = html[max(0, m.start() - 320):m.end() + 320]
        for cm in re.finditer(r'<img[^>]+(?:data-src|data-original|src)="([^"]+)"', win):
            imgsrc = cm.group(1)
            if imgsrc.startswith("data:") or imgsrc.endswith(".svg") or "logo" in imgsrc.lower():
                continue
            cover = urllib.parse.urljoin(href, imgsrc)
            break
        key = href.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        items.append({"title": label, "url": href, "cover": cover, "sub": "首页推荐",
                      "source": src["id"], "sourceName": src.get("name"), "kind": "generic"})
        if len(items) >= limit:
            break
    # 外部图床返回加密二进制时改用站内封面端点；只有实际返回图片才替换，
    # 其他通用站不会因为探测端点 404 而丢掉原本可用的封面。
    candidates = []
    for i in items:
        cand = _site_cover_candidate(base, i)
        if cand:
            candidates.append((i, cand))
    if candidates:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        futs = {pool.submit(_probe_image_url, cand, i.get("url") or cand): i
                for i, cand in candidates}
        for f in concurrent.futures.as_completed(futs):
            item = futs[f]
            try:
                if f.result():
                    item["cover"] = next(c for i, c in candidates if i is item)
            except Exception:  # noqa: BLE001
                pass
        pool.shutdown(wait=False)
    missing = [i for i in items if not i["cover"]][:12]
    if missing:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        futs = {pool.submit(_og_cover, i["url"]): i for i in missing}
        for f in concurrent.futures.as_completed(futs):
            try:
                futs[f]["cover"] = f.result() or ""
            except Exception:  # noqa: BLE001
                pass
        pool.shutdown(wait=False)
        _save_covers()
    return {"id": src["id"], "name": src.get("name"), "kind": "generic",
            "items": items, "pages": 1, "page": 1,
            "note": "首页静态链接（播放需页面能解析出直链）", "error": None}


def one_source(src, sort="updated", page=1, limit=24):
    try:
        kind = src.get("kind")
        if kind == "youzi":
            return youzi_section(src, sort=sort, page=page, limit=limit)
        if kind in ("generic", "direct"):
            return generic_section(src, limit=limit)
        return {"id": src["id"], "name": src.get("name"), "kind": kind, "items": [],
                "note": "未知源类型", "error": "未知源类型"}
    except Exception as e:  # noqa: BLE001
        return {"id": src["id"], "name": src.get("name"), "kind": src.get("kind"),
                "items": [], "pages": 1, "page": 1, "note": "", "error": str(e)[:160]}


def sections(sources=None, sort="updated", page=1, limit=24):
    """并发取每个启用源的片单，返回按源分组的区块列表。"""
    srcs = sources or [s for s in J.load_sources() if s.get("enabled") and s.get("kind") != "direct"]
    if not srcs:
        return []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(srcs)))
    futs = [pool.submit(one_source, s, sort, page, limit) for s in srcs]
    out = []
    for f in futs:
        try:
            out.append(f.result(timeout=25))
        except Exception as e:  # noqa: BLE001
            out.append({"id": "?", "name": "?", "items": [], "error": str(e)[:120]})
    pool.shutdown(wait=False)
    return out


def probe_source(url):
    """给「添加片源」用：输入一个网站地址，判断类型并试抓首批条目。"""
    url = (url or "").strip()
    if not url:
        raise RuntimeError("先填网站地址")
    if not re.match(r"^https?://", url):
        url = "https://" + url
    host = urllib.parse.urlsplit(url).netloc.lower()
    kind = "youzi" if host.endswith("youzidj.com") else "generic"
    src = {"id": host, "name": host, "base": url, "kind": kind, "enabled": True}
    sec = one_source(src, limit=12)
    return {"kind": kind, "host": host, "count": len(sec.get("items") or []),
            "sample": [i["title"] for i in (sec.get("items") or [])[:5]],
            "error": sec.get("error")}


_PLAY_PATH_RE = re.compile(r"/(?:drama|video|detail|series|play|movie|vod|show)/")
_TAG_RE = re.compile(r'href="(?:https?://[^/]+)?/tags?/([^"/]+)/"[^>]*>(?:<span>)?([^<]{1,20})<')


def generic_detail(url):
    """通用站点详情：标题/封面/简介/标签/选集（站内页链接）。"""
    base = url
    html = J.NET.text(url, referer=url)
    title = ""
    for pat in (r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"',
                r'<meta[^>]+name="og:title"[^>]+content="([^"]+)"',
                r"<h1[^>]*>([^<]{1,60})</h1>"):
        m = re.search(pat, html)
        if m:
            title = m.group(1).strip()
            break
    if not title:
        tm = re.search(r"<title>([^<]{1,80})</title>", html)
        title = tm.group(1).split("-")[0].strip() if tm else url.rstrip("/").rsplit("/", 1)[-1]
    title = re.split(r"\s*[|\-–]\s*", title)[0].strip()
    cover = ""
    for pat in (r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"',
                r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"'):
        m = re.search(pat, html)
        if m:
            cover = urllib.parse.urljoin(base, m.group(1))
            break
    # 详情页可能同样把封面放在加密外部图床；有站内封面端点时优先用端点。
    cand = _site_cover_candidate(base, {"url": base, "cover": cover})
    if cand and _probe_image_url(cand, base):
        cover = cand
    desc = ""
    for pat in (r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"',
                r'<meta[^>]+name="description"[^>]+content="([^"]+)"'):
        m = re.search(pat, html)
        if m:
            desc = m.group(1).strip()
            break
    tags = []
    for m in _TAG_RE.finditer(html):
        name = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if name and name not in tags:
            tags.append(name)

    eps, seen = [], set()
    detail_path = urllib.parse.urlsplit(base).path.rstrip("/")
    related = []
    seen_nums = set()
    # 先只收“同一详情路径下的选集”，避免把详情页里的推荐、其他作品当成
    # 同一部剧的第 1 集（通用站常见：/video/458/、/video/458/ep-2/、/video/1038/）。
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href = urllib.parse.urljoin(base, m.group(1))
        path = urllib.parse.urlsplit(href).path.rstrip("/")
        if path != detail_path and not path.startswith(detail_path + "/"):
            continue
        rel = path[len(detail_path):].strip("/") if path != detail_path else ""
        num = 1 if not rel else None
        if rel:
            em = re.search(r"ep-?([0-9]+)", rel)
            if em:
                num = int(em.group(1))
            elif re.fullmatch(r"(?:v|vod)?[0-9]+", rel):
                num = int(re.sub(r"\D", "", rel) or 0)
            else:
                continue
        inner = re.sub(r"<[^>]+>", " ", m.group(2))
        inner = re.sub(r"\s+", " ", inner).strip()
        key = path
        if not num or key in seen or num in seen_nums:
            continue
        seen.add(key)
        seen_nums.add(num)
        related.append({"num": num, "href": href, "inner": inner})

    # 只有确实存在同一详情路径的选集链接，才把详情页本身视为第 1 集；
    # 单条视频页仍走下面原来的通用嗅探，不强行造集。
    if related and any(x["num"] != 1 for x in related):
        for x in related:
            num = x["num"]
            name = f"第{num}集"
            eps.append({"ep": num, "name": name, "url": x["href"],
                        "paid": "锁" in x["inner"] or "VIP" in x["inner"]})
        eps.sort(key=lambda e: e["ep"])
        seasons = [{"season": 1, "episodes": eps}]
        return {"title": title, "cover": cover, "desc": desc, "tags": tags,
                "source": "", "url": url, "seasons": seasons, "media": None, "note": ""}

    # 兼容不按详情路径分集的通用站：保留原来的页面嗅探规则。
    eps, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href = urllib.parse.urljoin(base, m.group(1))
        if not _PLAY_PATH_RE.search(href):
            continue
        if "/tags/" in href or href.rstrip("/") == base.rstrip("/"):
            continue
        inner = re.sub(r"<[^>]+>", " ", m.group(2))
        inner = re.sub(r"\s+", " ", inner).strip()
        num = None
        em = re.search(r"/ep-?([0-9]+)/?$", href)
        if em:
            num = int(em.group(1))
        else:
            nm = re.search(r"第\s*([0-9]+)\s*集", inner) or re.search(r"([0-9]+)", inner)
            if nm and "集" in inner:
                num = int(nm.group(1))
            elif re.search(r"/video/", href):
                num = 1
        if num is None:
            continue
        key = href.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        nm2 = re.search(r"第\s*([0-9]+)\s*集", inner)
        name = f"第{num}集" if nm2 or num > 1 else "第1集"
        eps.append({"ep": num, "name": name, "url": href, "paid": "锁" in inner or "VIP" in inner})
    eps.sort(key=lambda e: e["ep"])
    seasons = [{"season": 1, "episodes": eps}] if eps else []
    note = "" if eps else "该页面未列出选集，可直接用「打开地址」播单条直链，或到站点里看完。" 
    return {"title": title, "cover": cover, "desc": desc, "tags": tags,
            "source": "", "url": url, "seasons": seasons, "media": None, "note": note}
