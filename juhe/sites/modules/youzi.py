"""柚子短剧（youzidj.com）适配器 —— 播放改用「持久匿名会话 + 播放凭证」。

站点链路（2026-12 实测）：
    GET  /dramas/<slug>/season-N/episode-M/   页面 ld+json 里有 video_id 与未签名 master.m3u8
    POST /api/account/bootstrap               建立匿名访客（HttpOnly cookie）
    GET  /api/account                         校验会话（null = 没有）
    POST /api/playback/<video_id>?mode=mse&startup=1
                                              返回 {url, directDelivery.variants}
    GET  <url>                                签名 m3u8（缺会话时 403「播放凭证已过期」）

历史故障：旧实现每次解析都新建 `Http()`，401 时无脑重新 bootstrap；同一 IP
反复创建匿名账户后 `/api/account/bootstrap` 返回 429「操作过于频繁」，
于是「401 → bootstrap 429」直接把播放解析打断。修复要点：
    1. 会话 cookie 落盘复用，不再每集重建账号；
    2. bootstrap 单飞 + 退避，遇 429 明确报「站点限流」而不是笼统失败；
    3. 先把页面 ld+json 的 contentUrl 作为最后兜底（有会话时可直接播）。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import urljoin

import requests

from ...domain import CatalogItem, CatalogPage, Episode, PlaySpec, Season, Section, TitleDetail
from ..base import UA, Adapter, register
from ..browser_cookies import load_cookies

BASE = "https://youzidj.com"
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))), "juhe", "data")
COOKIE_FILE = os.path.join(DATA_DIR, "youzi_session.json")


class SiteRateLimited(RuntimeError):
    """站点限流：限流是可恢复的，界面应提示稍后重试而不是「解析失败」。"""


@register
class YouziAdapter(Adapter):
    kind = "youzi"
    aliases = ("youzi",)
    domains = ("youzidj.com",)
    session_hint = "可导入 Brave/Chrome/Edge 或已保存会话，降低 429 概率"

    def __init__(self, source) -> None:
        super().__init__(source)
        self._lock = threading.RLock()
        self._session: Optional[requests.Session] = None
        self._account_ok = False
        self._rate_until = 0.0  # 429 冷却截止时间（秒），避免连续重试把限流越拖越久
        self._browser_tried = False
        self.login_source = ""  # saved / brave / chrome / edge / guest

    # ---------------------------------------------------------------- 会话
    def session(self) -> requests.Session:
        with self._lock:
            if self._session is not None:
                return self._session
            s = requests.Session()
            s.headers.update({
                "User-Agent": UA,
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Origin": BASE,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty",
            })
            self._restore_cookies(s)
            self._session = s
            return s

    def _restore_cookies(self, s: requests.Session) -> None:
        try:
            with open(COOKIE_FILE, "r", encoding="utf-8") as f:
                rows = json.load(f)
            for c in rows if isinstance(rows, list) else []:
                if c.get("name") and c.get("value"):
                    s.cookies.set(str(c["name"]), str(c["value"]),
                                  domain=c.get("domain") or ".youzidj.com", path=c.get("path") or "/")
        except Exception:  # noqa: BLE001
            pass

    def _save_cookies(self, s: requests.Session) -> None:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            rows = [{"name": c.name, "value": c.value, "domain": c.domain,
                     "path": c.path, "expires": c.expires}
                    for c in s.cookies]
            tmp = COOKIE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, indent=2)
            os.replace(tmp, COOKIE_FILE)
        except Exception:  # noqa: BLE001
            pass

    def cookie_header(self) -> str:
        try:
            return "; ".join(f"{c.name}={c.value}" for c in self.session().cookies)
        except Exception:  # noqa: BLE001
            return ""

    def _get(self, url: str, referer: str = "", timeout: int = 25) -> requests.Response:
        return self.session().get(url, headers={"Referer": referer or BASE + "/"},
                                  timeout=timeout)

    def _text(self, url: str, referer: str = "") -> str:
        r = self._get(url, referer)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}：{url}")
        return r.text

    # ---------------------------------------------------------------- 账户
    def ensure_account(self, force: bool = False) -> None:
        """有会话就复用；没有才创建，并且把 cookie 落盘。"""
        with self._lock:
            if self._account_ok and not force:
                return
            if time.time() < self._rate_until:
                left = int(self._rate_until - time.time()) + 1
                raise SiteRateLimited(
                    f"站点仍在限制匿名会话创建（HTTP 429），约 {left} 秒后再试。"
                    "本次已跳过重复建号，避免把限流时间越拖越长。")
            s = self.session()
            try:
                r = s.get(BASE + "/api/account", headers={"Referer": BASE + "/"}, timeout=20)
                if r.status_code == 200 and r.text.strip() not in ("", "null"):
                    # 保存的是匿名访客会话时，若浏览器里有真实登录态就升级过去；
                    # 浏览器运行中 Cookie 库被锁住时这里会安全地返回 False。
                    if self.login_source == "guest" and self._import_browser_session():
                        return
                    self._account_ok = True
                    self.login_source = "saved"
                    self._save_cookies(s)
                    return
            except Exception:  # noqa: BLE001
                pass
            # 已保存会话无效时，先尝试复用浏览器里已登录的 Cookie（Brave/Chrome/Edge），
            # 只有浏览器也读不到/未登录时才去调站点的匿名建号接口。
            if self._import_browser_session():
                return
            if force:
                for c in list(s.cookies):
                    if "eden" in c.name.lower() or "account" in c.name.lower():
                        try:
                            s.cookies.clear(c.domain, c.path, c.name)
                        except Exception:  # noqa: BLE001
                            pass
            last = ""
            for delay in (0, 2, 6):
                if delay:
                    time.sleep(delay)
                try:
                    r = s.post(BASE + "/api/account/bootstrap", json={},
                               headers={"Referer": BASE + "/", "Content-Type": "application/json"},
                               timeout=25)
                except Exception as exc:  # noqa: BLE001
                    last = f"网络错误 {exc}"
                    continue
                if r.status_code == 200:
                    self.login_source = "guest"
                    self._save_cookies(s)
                    try:
                        a = s.get(BASE + "/api/account", headers={"Referer": BASE + "/"}, timeout=20)
                        self._account_ok = a.status_code == 200 and a.text.strip() not in ("", "null")
                    except Exception:  # noqa: BLE001
                        self._account_ok = False
                    if self._account_ok:
                        return
                    last = "创建后账户仍为空"
                    continue
                if r.status_code == 429:
                    # 429 是 IP/站点级限流：继续重试只会延长封禁窗口，立即停止。
                    self._rate_until = time.time() + 150
                    last = "429 操作过于频繁"
                    break
                last = f"HTTP {r.status_code} {r.text[:120]}"
            if "429" in last:
                raise SiteRateLimited(
                    "站点限制匿名会话创建（HTTP 429 操作过于频繁）。已复用上次保存的会话；"
                    "若仍失败，请等 2–3 分钟再点播放（不要连续重试）。")
            raise RuntimeError(f"建立站点会话失败：{last}")

    def _import_browser_session(self) -> bool:
        """从本机浏览器导入 youzidj.com 的登录 Cookie；读不到就返回 False。"""
        if self._browser_tried:
            return False
        self._browser_tried = True
        try:
            rows = load_cookies("youzidj.com")
        except Exception:  # noqa: BLE001
            return False
        if not rows:
            return False
        # 先用临时会话验证浏览器 Cookie，避免把当前有效的保存会话覆盖成过期值
        probe = requests.Session()
        probe.headers.update(self.session().headers)
        for row in rows:
            try:
                probe.cookies.set(str(row["name"]), str(row["value"]),
                                  domain=str(row.get("domain") or "youzidj.com"),
                                  path=str(row.get("path") or "/"))
            except Exception:  # noqa: BLE001
                continue
        try:
            r = probe.get(BASE + "/api/account", headers={"Referer": BASE + "/"}, timeout=20)
            if r.status_code == 200 and r.text.strip() not in ("", "null"):
                s = self.session()
                for c in probe.cookies:
                    try:
                        s.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
                    except Exception:  # noqa: BLE001
                        pass
                self._account_ok = True
                self.login_source = str(rows[0].get("browser") or "browser")
                self._save_cookies(s)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    # ---------------------------------------------------------------- 目录
    def discover(self, sort: str = "updated", page: int = 1) -> CatalogPage:
        import youzi_api as api

        # 站内 API 只接受 updated / popular；“最热”在界面里叫 hot，“全部”没有单独
        # 排序（用 updated 兜底）。直接透传 hot/all 会被站点以 HTTP 400 拒绝。
        api_sort = {"updated": "updated", "hot": "popular", "all": "updated"}.get(
            str(sort or "").lower(), "updated")
        frag = self._text(f"{BASE}/api/catalogue/browse?sort={api_sort}&page={page}",
                          referer=BASE + "/dramas/")
        info = api._paging(frag)
        items = [self._item(x) for x in api.parse_cards(frag)]
        total = info.get("total")
        return CatalogPage(
            sections=[Section(self.source.name, items, "站内目录")],
            pages=max(1, int(info.get("pages") or page)),
            page=page, note="",
            total_count=int(total) if total is not None else None,
        )

    def search(self, keyword: str, page: int = 1) -> CatalogPage:
        import youzi_api as api

        keyword = (keyword or "").strip()
        if not keyword:
            return CatalogPage(sections=[], pages=1, page=page, total_count=0)
        frag = self._text(f"{BASE}/api/catalogue/search?q={requests.utils.quote(keyword)}&page={page}",
                          referer=BASE + "/search/")
        info = api._paging(frag)
        items = [self._item(x) for x in api.parse_cards(frag)]
        total = info.get("total")
        return CatalogPage(
            sections=[Section(f"搜索“{keyword}”", items, "站内搜索")],
            pages=max(1, int(info.get("pages") or page)), page=page,
            total_count=int(total) if total is not None else None,
        )

    def detail(self, url: str) -> TitleDetail:
        import youzi_api as api

        info = api.series_info(self, url)
        seasons: List[Season] = []
        for se in info.get("seasons") or []:
            try:
                eps = api.season_episodes(self, se["url"])
            except Exception:  # noqa: BLE001
                eps = []
            seasons.append(Season(
                name=f"第 {se.get('season') or 1} 季",
                episodes=[Episode(index=int(e["num"]),
                                  name=str(e.get("name") or f"第{e['num']}集"),
                                  url=str(e["url"]), locked=bool(e.get("paid")))
                          for e in eps],
                url=str(se.get("url") or ""),
            ))
        if sum(len(s.episodes) for s in seasons) == 0 and info.get("episodes"):
            seasons = [Season("全部剧集", [
                Episode(index=int(e["num"]), name=str(e.get("name") or f"第{e['num']}集"),
                        url=str(e["url"]), locked=bool(e.get("paid")))
                for e in info["episodes"]])]
        tags = [str(t.get("name") if isinstance(t, dict) else t) for t in (info.get("tags") or [])]
        return TitleDetail(
            title=str(info.get("title") or ""),
            cover=str(info.get("cover") or ""),
            desc=str(info.get("description") or ""),
            tags=tags,
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
            url=url, seasons=seasons,
        )

    # ---------------------------------------------------------------- 播放
    def resolve(self, episode: Episode, line: int = 0, quality: str = "") -> PlaySpec:
        import youzi_dl as legacy

        page_url = episode.url
        html = self._text(page_url, referer=BASE + "/")
        meta = legacy.parse_episode(html, page_url)
        video_id = meta.get("video_id") or ""
        if not video_id:
            raise RuntimeError("集页里没有 video_id，站点结构可能变了")

        self.ensure_account()
        data = self._playback(video_id, page_url)
        variants = legacy.variant_list(data)
        master = str(data.get("url") or "")
        header = self.headers()
        header["Cookie"] = self.cookie_header()

        # 线路 = 分辨率档位（站点没有多 CDN 线路概念）
        lines = [{"name": self._quality_name(v[2]), "url": ""} for v in variants] if variants else []
        chosen = None
        if variants:
            idx = max(0, min(int(line or 0), len(variants) - 1))
            chosen = variants[idx]
        if chosen is not None:
            mdir = legacy.media_dir_of(data) if master else ""
            playlist = urljoin(BASE + "/", f"{mdir}{chosen[0]}playlist.m3u8")
            if master and "?" in master:
                playlist += "?" + master.split("?", 1)[1]
        else:
            playlist = urljoin(BASE + "/", master) if master else ""
        if not playlist:
            playlist = str(meta.get("content_url") or "")
            if not playlist:
                raise RuntimeError("站点没有返回播放地址")
        return PlaySpec(
            kind="hls", url=playlist, headers=header,
            quality=self._quality_name(chosen[2]) if chosen else str(data.get("quality") or ""),
            note=str(meta.get("series_name") or ""),
            title=episode.name, lines=lines,
        )

    def _playback(self, video_id: str, page_url: str, retry: bool = True) -> dict:
        url = f"{BASE}/api/playback/{video_id}?mode=mse&startup=1"
        r = self.session().post(url, json={}, headers={
            "Content-Type": "application/json", "Referer": page_url}, timeout=30)
        if r.status_code == 200:
            try:
                return r.json()
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"播放凭证不是 JSON：{exc}") from exc
        if r.status_code in (401, 403) and retry:
            self.ensure_account(force=True)
            return self._playback(video_id, page_url, retry=False)
        if r.status_code == 429:
            raise SiteRateLimited("站点对播放接口限流（HTTP 429），请 1–2 分钟后重试。")
        err = ""
        try:
            err = str((r.json() or {}).get("error") or "")
        except Exception:  # noqa: BLE001
            err = r.text[:160]
        raise RuntimeError(f"获取播放凭证失败 HTTP {r.status_code}：{err or '未知错误'}")

    # ---------------------------------------------------------------- 内部
    def get_text(self, url: str, referer: str = ""):  # 供 youzi_api 复用
        return self._text(url, referer=referer or BASE + "/")

    def headers(self) -> Dict[str, str]:
        return {"User-Agent": UA, "Referer": BASE + "/"}

    def _item(self, raw: dict) -> CatalogItem:
        return CatalogItem(
            title=str(raw.get("title") or ""),
            url=str(raw.get("url") or ""),
            cover=str(raw.get("cover") or ""),
            sub=str(raw.get("episodes") or raw.get("sub") or ""),
            source_id=self.source.id, source_name=self.source.name, kind=self.kind,
        )

    @staticmethod
    def _quality_name(res: str) -> str:
        try:
            width = int(res)
        except Exception:  # noqa: BLE001
            return str(res or "自动")
        if width >= 2000:
            return "4K"
        if width >= 1400:
            return "1080P"
        if width >= 1000:
            return "720P"
        return f"{width}P"
