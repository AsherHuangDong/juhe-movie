#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
柚子短剧（youzidj.com）站内目录接口 —— 搜索 / 浏览 / 剧集详情 / 季集列表。

对应站点前端自己用的三个接口（都返回 HTML 片段，不是 JSON）：
    GET /api/catalogue/browse?sort=updated|popular&page=N[&category=xxx][&tag=xxx]
    GET /api/catalogue/search?q=关键词
    GET /dramas/<slug>/            系列页（多季列表）
    GET /dramas/<slug>/season-N/   季页（该季全部集数 + 集名 + 是否付费）

数据只在本机解析使用，不向任何第三方服务器发送请求（图片封面同样直连站点）。
"""

from __future__ import annotations

import html as _html
import os
import re

import youzi_dl as core

BASE = core.BASE

# 站点“AI短剧”频道的分类（取自 /dramas/ 页面上的筛选链接）
CATEGORIES = [
    ("", "全部"),
    ("cultivation", "修仙"),
    ("wealthy-family", "豪门"),
    ("urban", "都市"),
    ("costume", "古装"),
    ("family-ethics", "家庭伦理"),
    ("martial-arts", "武侠"),
    ("campus", "校园"),
]

SORTS = [("updated", "最新"), ("popular", "最热")]


def _unesc(s: str) -> str:
    return _html.unescape(s or "").strip()


# ---------------------------------------------------------------------------
# 卡片解析
# ---------------------------------------------------------------------------
_CARD_RE = re.compile(r'<article class="drama-card[^>]*>.*?</article>', re.S)


def _parse_card(block: str) -> dict | None:
    m = re.search(r'aria-label="查看详情：([^"]+)"\s+href="([^"]+)"', block)
    if not m:
        return None
    title, url = _unesc(m.group(1)), m.group(2)
    cover = ""
    cm = re.search(r'(?:data-image-src|src)="(/catalogue-art/[^"]+)"', block)
    if cm:
        cover = BASE + cm.group(1)
    eps = ""
    em = re.search(r'home-card-episodes-long">([^<]+)<', block)
    if em:
        eps = _unesc(em.group(1))
    upd = ""
    um = re.search(r'<time datetime="[^"]+">([^<]+)</time>', block)
    if um:
        upd = _unesc(um.group(1))
    badge = ""
    bm = re.search(r'data-badge="(\w+)"', block)
    if bm:
        badge = {"new": "新", "updated": "更新"}.get(bm.group(1), "")
    tags = []
    for tm in re.finditer(
            r'href="(?:https://youzidj\.com)?/tags/([^"/]+)/"[^>]*>\s*(?:<span>)?([^<]{1,20})<', block):
        tags.append({"slug": tm.group(1), "name": _unesc(tm.group(2)).strip()})
    return {"title": title, "url": BASE + url, "cover": cover, "episodes": eps,
            "updated": upd, "badge": badge, "tags": tags}


def parse_cards(page_html: str) -> list[dict]:
    out = []
    for block in _CARD_RE.finditer(page_html):
        card = _parse_card(block.group(0))
        if card:
            out.append(card)
    return out


def _paging(page_html: str) -> dict:
    info = {"pages": 1, "page": 1, "total": None}
    m = re.search(r'data-pages="(\d+)"', page_html)
    if m:
        info["pages"] = int(m.group(1))
    m = re.search(r'data-page="(\d+)"', page_html)
    if m:
        info["page"] = int(m.group(1))
    m = re.search(r'data-total="(\d+)"', page_html)
    if m:
        info["total"] = int(m.group(1))
    return info


# ---------------------------------------------------------------------------
# 浏览 / 搜索
# ---------------------------------------------------------------------------
def browse(http: core.Http, sort: str = "updated", page: int = 1,
           category: str | None = None, tag: str | None = None) -> dict:
    q = [f"sort={sort}", f"page={max(1, int(page))}"]
    if category:
        q.append("category=" + category)
    if tag:
        q.append("tag=" + tag)
    url = f"{BASE}/api/catalogue/browse?{'&'.join(q)}"
    frag = http.get_text(url, referer=BASE + "/dramas/")
    info = _paging(frag)
    info.update({"items": parse_cards(frag), "url": url})
    return info


def search(http: core.Http, keyword: str, page: int = 1) -> dict:
    keyword = (keyword or "").strip()
    if not keyword:
        return {"items": [], "pages": 1, "page": 1, "total": 0, "url": ""}
    from urllib.parse import quote
    url = f"{BASE}/api/catalogue/search?q={quote(keyword)}&page={max(1, int(page))}"
    frag = http.get_text(url, referer=BASE + "/search/")
    info = _paging(frag)
    info.update({"items": parse_cards(frag), "url": url, "keyword": keyword})
    return info


def tag_page(http: core.Http, slug: str, page: int = 1) -> dict:
    """标签页：/tags/<slug>/ 走的是同一套 browse 接口（tag 参数）。"""
    return browse(http, "updated", page, tag=slug)


# ---------------------------------------------------------------------------
# 系列 / 季 / 集
# ---------------------------------------------------------------------------
_SEASON_ROW_RE = re.compile(r'<article class="drama-season-row">(.*?)</article>', re.S)


def series_info(http: core.Http, series_url: str) -> dict:
    """系列页：标题、封面、简介、季列表；单季剧会顺带把集数一起解析出来。"""
    html = http.get_text(series_url)
    title = ""
    tm = re.search(r'<h1 class="series-title">([^<]+)</h1>', html)
    if tm:
        title = _unesc(tm.group(1))
    if not title:
        om = re.search(r'<meta property="og:title" content="([^"]*)"', html)
        title = _unesc(om.group(1)) if om else series_url.rstrip("/").rsplit("/", 1)[-1]

    cover = ""
    cm = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    if cm:
        cover = _unesc(cm.group(1))

    desc = ""
    dm = re.search(r'<meta property="og:description" content="([^"]*)"', html)
    if dm:
        desc = _unesc(dm.group(1))

    tags = []
    tag_scope = ""
    tm0 = re.search(r'aria-label="内容标签"[^>]*>', html)
    if tm0:
        rest = html[tm0.end():]
        end = rest.find("</div>")
        tag_scope = rest[:end] if end != -1 else rest[:4000]
    for m in re.finditer(
            r'href="(?:https://youzidj\.com)?/tags/([^"/]+)/"[^>]*>\s*(?:<span>)?([^<]{1,20})<',
            tag_scope):
        tags.append({"slug": m.group(1), "name": _unesc(m.group(2)).strip()})
    # 去重
    seen, uniq = set(), []
    for t in tags:
        if t["slug"] not in seen:
            seen.add(t["slug"])
            uniq.append(t)
    tags = uniq

    seasons = []
    for row in _SEASON_ROW_RE.finditer(html):
        block = row.group(1)
        sm = re.search(r'href="(?:https://youzidj\.com)?(/dramas/[^"/]+/season-(\d+)/)"', block)
        if not sm:
            continue
        num = int(sm.group(2))
        state = ""
        st = re.search(r'class="drama-season-state">([^<]+)<', block)
        if st:
            state = _unesc(st.group(1))
        seasons.append({"season": num, "url": BASE + sm.group(1), "state": state})
    if seasons:
        seasons.sort(key=lambda s: s["season"])

    episodes = []
    sm = re.search(r"/dramas/([^/]+)/?$", series_url)
    slug = sm.group(1) if sm else ""
    episodes = parse_episodes(html)
    if not seasons:
        # 单季剧：系列页本身就是选集页
        seasons = [{"season": 1, "url": BASE + f"/dramas/{slug}/season-1/", "state": ""}]

    return {"title": title, "cover": cover, "description": desc, "tags": tags,
            "seasons": seasons, "episodes": episodes, "url": series_url, "slug": slug}


_EP_RE = re.compile(
    r'<a class="series-episode-link"[^>]*?data-episode-number="(\d+)"[^>]*?'
    r'title="([^"]*)"[^>]*?href="([^"]+)"(?:[^>]*?data-paid="(\w+)")?', re.S)


def parse_episodes(page_html: str) -> list[dict]:
    """季页里的选集列表：集号、集名、链接、是否需要付费。"""
    out = []
    for m in _EP_RE.finditer(page_html):
        num = int(m.group(1))
        name = _unesc(m.group(2))
        url = m.group(3)
        if url.startswith("/"):
            url = BASE + url
        paid = (m.group(4) or "false").lower() == "true"
        out.append({"num": num, "name": name, "url": url, "paid": paid})
    # 兼容属性顺序不同的情况：再兜一遍 href 可能在 title 前面
    if not out:
        for block in re.finditer(r'<a class="series-episode-link".*?</a>', page_html, re.S):
            b = block.group(0)
            nm = re.search(r'data-episode-number="(\d+)"', b)
            hm = re.search(r'href="([^"]+)"', b)
            tm = re.search(r'title="([^"]*)"', b)
            if not (nm and hm):
                continue
            url = hm.group(1)
            if url.startswith("/"):
                url = BASE + url
            out.append({"num": int(nm.group(1)), "name": _unesc(tm.group(1)) if tm else "",
                        "url": url, "paid": 'data-paid="true"' in b})
    out.sort(key=lambda e: e["num"])
    return out


def season_episodes(http: core.Http, season_url: str) -> list[dict]:
    return parse_episodes(http.get_text(season_url))


# ---------------------------------------------------------------------------
# 封面图片（本地缓存，不经过任何第三方图床/代理）
# ---------------------------------------------------------------------------
class CoverCache:
    def __init__(self, cache_dir: str):
        self.dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)

    def path_for(self, url: str) -> str:
        name = re.sub(r"[^a-zA-Z0-9]+", "_", url.rsplit("/", 1)[-1])[-80:]
        return os.path.join(self.dir, name.lstrip("_") or "cover.webp")

    def get(self, http: core.Http, url: str) -> str | None:
        """返回本地图片路径；已缓存则直接返回。"""
        if not url:
            return None
        p = self.path_for(url)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            return p
        try:
            st, body, _ = http.request(url)
        except Exception:
            return None
        if st != 200 or not body:
            return None
        tmp = p + ".part"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, p)
        return p


# ---------------------------------------------------------------------------
# 本地片库
# ---------------------------------------------------------------------------
_SERIES_FILE_RE = re.compile(r"^(.*?)-S(\d+)E(\d+)\.mp4$", re.I)


def scan_library(out_dir: str) -> list[dict]:
    """把下载目录里的 mp4 解析成 [{series, season, episode, path, size}]。"""
    items = []
    if not os.path.isdir(out_dir):
        return items
    for name in os.listdir(out_dir):
        if not name.lower().endswith(".mp4"):
            continue
        path = os.path.join(out_dir, name)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        m = _SERIES_FILE_RE.match(name)
        if m:
            items.append({"series": m.group(1), "season": int(m.group(2)),
                          "episode": int(m.group(3)), "path": path, "size": size,
                          "name": name})
        else:
            items.append({"series": os.path.splitext(name)[0], "season": 0,
                          "episode": 0, "path": path, "size": size, "name": name})
    items.sort(key=lambda x: (x["series"], x["season"], x["episode"]))
    return items
