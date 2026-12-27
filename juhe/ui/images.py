"""封面图缓存：内存 LRU + 限流后台加载，避免列表滚动时反复请求。"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Callable

import requests
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPixmap

from .async_task import run_async

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_cache: "OrderedDict[str, QImage]" = OrderedDict()
_failed: dict[str, float] = {}
_loading: set[str] = set()
_LIMIT = 400
_FAIL_TTL = 90.0
_sem = threading.BoundedSemaphore(6)   # CDN 并发上限，避免首屏上百张图同时请求被限速


def _read_scaled(data: bytes) -> QImage:
    """按目标尺寸解码，避免把 1MB 级原图整幅留在内存里。"""
    ba = QByteArray(data)
    buf = QBuffer(ba)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and size.width() > 320:
        ratio = 320.0 / size.width()
        reader.setScaledSize(QSize(320, max(1, int(size.height() * ratio))))
    img = reader.read()
    return img if not img.isNull() else QImage.fromData(data)


def _store(url: str, image: QImage) -> None:
    _cache[url] = image
    _cache.move_to_end(url)
    while len(_cache) > _LIMIT:
        _cache.popitem(last=False)


def fetch(url: str, cb: Callable[[str, QImage | None], None],
          loader: Callable[[str], bytes] | None = None, referer: str = "") -> None:
    if not url:
        cb(url, None)
        return
    hit = _cache.get(url)
    if hit is not None:
        _cache.move_to_end(url)
        cb(url, hit)
        return
    failed_at = _failed.get(url)
    if failed_at is not None and time.time() - failed_at < _FAIL_TTL:
        cb(url, None)
        return
    if url in _loading:
        cb(url, None)
        return
    _loading.add(url)

    def work() -> QImage:
        last = None
        with _sem:
            for attempt in range(3):
                try:
                    if loader is not None:
                        data = loader(url)
                    else:
                        headers = {"User-Agent": _UA}
                        if referer:
                            headers["Referer"] = referer
                        r = requests.get(url, headers=headers, timeout=20)
                        r.raise_for_status()
                        data = r.content
                    image = _read_scaled(data)
                    if image is not None and not image.isNull():
                        return image
                    raise ValueError("图片解码为空")
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    if attempt < 2:
                        time.sleep(0.35 * (attempt + 1))
        raise last or RuntimeError("图片加载失败")

    def ok(img: object) -> None:
        _loading.discard(url)
        image = img if isinstance(img, QImage) else None
        if image is None or image.isNull():
            _failed[url] = time.time()
            cb(url, None)
            return
        _failed.pop(url, None)
        _store(url, image)
        cb(url, image)

    def err(_msg: str) -> None:
        _loading.discard(url)
        _failed[url] = time.time()
        cb(url, None)

    run_async(work, ok, err)


def pixmap(img: QImage | None, w: int, h: int) -> QPixmap:
    if img is None or img.isNull():
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        return pm
    scaled = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - w) // 2)
    y = max(0, (scaled.height() - h) // 2)
    return QPixmap.fromImage(scaled.copy(x, y, w, h))
