"""从本机 Chromium 系浏览器读取指定站点的 Cookie（只读，不写回浏览器）。

用途：站点把播放改成「登录/访客会话 + 签名凭证」后，优先复用用户浏览器里已经
登录的会话，而不是每次都去调站点的匿名建号接口（那会被限流）。

实现要点：
- Chromium 的 Cookies 是 SQLite，运行中的浏览器会独占锁住文件；读不到就跳过，
  不强行结束浏览器进程。
- Windows 上 Cookie 值用 DPAPI 保护的 AES-256-GCM（`v10` 前缀）加密；密钥在
  `Local State` 的 `os_crypt.encrypted_key` 里，先用 DPAPI 解出，再逐条解密。
- `v20`（Chrome 127+ 的 App-Bound Encryption）需要浏览器提权服务配合，当前
  直接跳过，不尝试绕过。
- 只在内存里使用 Cookie 值，不打印、不落日志；是否持久化由调用方决定。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import tempfile
from typing import Dict, Iterable, List, Optional

BROWSER_ROOTS = {
    "brave": os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware", "Brave-Browser", "User Data"),
    "chrome": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data"),
    "edge": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data"),
    "chromium": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Chromium", "User Data"),
}

_CHROME_EPOCH_OFFSET = 11644473600  # 1601-01-01 → 1970-01-01 的秒数


def _decrypt_key(root: str) -> Optional[bytes]:
    """解出 Chromium 的 AES 密钥；v20 或环境不支持时返回 None。"""
    try:
        import win32crypt
    except Exception:  # noqa: BLE001
        return None
    try:
        with open(os.path.join(root, "Local State"), "r", encoding="utf-8") as f:
            state = json.load(f)
        enc = base64.b64decode(state["os_crypt"]["encrypted_key"])
        if not enc.startswith(b"DPAPI"):
            return None
        return win32crypt.CryptUnprotectData(enc[5:], None, None, None, 0)[1]
    except Exception:  # noqa: BLE001
        return None


def _decrypt_value(key: bytes, blob: bytes) -> Optional[str]:
    if not blob:
        return None
    if blob[:3] in (b"v10", b"v11"):
        try:
            from Crypto.Cipher import AES

            cipher = AES.new(key, AES.MODE_GCM, nonce=blob[3:15])
            raw = cipher.decrypt_and_verify(blob[15:-16], blob[-16:])
            return raw.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return None
    if blob[:3] == b"v20":
        return None  # App-Bound Encryption：需要浏览器提权服务，不绕过
    try:  # 少数老版本直接存明文
        return blob.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None


def _profile_dirs(root: str) -> Iterable[str]:
    if not os.path.isdir(root):
        return []
    names = ["Default"] + [f"Profile {i}" for i in range(1, 12)]
    return [os.path.join(root, n) for n in names if os.path.isdir(os.path.join(root, n))]


def _copy_db(path: str) -> Optional[str]:
    """复制到临时目录；浏览器运行中会锁库，失败就返回 None（绝不强杀浏览器）。"""
    try:
        fd, tmp = tempfile.mkstemp(prefix="juhe_cookies_", suffix=".db")
        os.close(fd)
        shutil.copy2(path, tmp)
        return tmp
    except Exception:  # noqa: BLE001
        return None


def load_cookies(host_suffix: str, browsers: Iterable[str] = ("brave", "chrome", "edge"),
                 ) -> List[Dict[str, object]]:
    """返回匹配域名后缀的 Cookie（按浏览器/配置去重后合并）。

    每项：{browser, profile, name, value, domain, path, secure, http_only, expires}
    读不到的浏览器直接跳过；不会抛出异常。
    """
    out: List[Dict[str, object]] = []
    seen = set()
    for browser in browsers:
        root = BROWSER_ROOTS.get(browser) or ""
        if not root or not os.path.isdir(root):
            continue
        key = _decrypt_key(root)
        if not key:
            continue
        for profile_dir in _profile_dirs(root):
            db = os.path.join(profile_dir, "Network", "Cookies")
            if not os.path.exists(db):
                db = os.path.join(profile_dir, "Cookies")
            if not os.path.exists(db):
                continue
            tmp = _copy_db(db)
            if not tmp:
                continue
            try:
                con = sqlite3.connect(tmp)
                con.row_factory = sqlite3.Row
                rows = con.execute(
                    "SELECT host_key,name,value,encrypted_value,path,expires_utc,is_secure,is_httponly "
                    "FROM cookies WHERE host_key LIKE ?", (f"%{host_suffix}%",)
                ).fetchall()
                for r in rows:
                    name = str(r["name"] or "")
                    if not name or (browser, name, r["host_key"], r["path"]) in seen:
                        continue
                    value = str(r["value"] or "")
                    if not value and r["encrypted_value"]:
                        value = _decrypt_value(key, bytes(r["encrypted_value"])) or ""
                    if not value:
                        continue
                    seen.add((browser, name, r["host_key"], r["path"]))
                    expires = 0
                    try:
                        expires = int(r["expires_utc"] or 0) // 1000000 - _CHROME_EPOCH_OFFSET
                    except Exception:  # noqa: BLE001
                        expires = 0
                    out.append({
                        "browser": browser,
                        "profile": os.path.basename(profile_dir),
                        "name": name,
                        "value": value,
                        "domain": str(r["host_key"] or host_suffix),
                        "path": str(r["path"] or "/"),
                        "secure": bool(r["is_secure"]),
                        "http_only": bool(r["is_httponly"]),
                        "expires": expires,
                    })
                con.close()
            except Exception:  # noqa: BLE001
                continue
            finally:
                try:
                    os.unlink(tmp)
                except Exception:  # noqa: BLE001
                    pass
    return out


def available_browsers() -> List[str]:
    return [b for b, root in BROWSER_ROOTS.items() if root and os.path.isdir(root)]
