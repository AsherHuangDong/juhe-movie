"""下载队列：HLS（AES-128 解密 + FFmpeg 合成）/ 直链两套执行器。

设计要点：
- 每个任务一个线程，信号量控制并发；
- HLS 按分片并行下载，逐片 AES-CBC 解密后顺序写盘，最后由 FFmpeg 无损封装成 mp4；
- 所有状态变更都落到 juhe_jobs.json，重启后未完成任务可继续（分片级断点）。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

import requests
from Crypto.Cipher import AES
from PySide6.QtCore import QObject, Signal

from . import applog
from .config import JOBS_FILE, Settings
from .domain import Episode, PlaySpec
from .errors import humanize_error
from .net import UA, human_eta, human_speed, parse_playlist, pick_variant

# 分片缓存放在系统临时目录，绝不落到用户的下载目录里。
PARTS_ROOT = os.path.join(tempfile.gettempdir(), "juhe_dl_parts")

_stop = threading.Event()


def sanitize(name: str, limit: int = 90) -> str:
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", str(name or "")).strip(" ._")
    return (name[:limit] or "未命名")


def episode_job_title(series_title: str, episode: Episode) -> str:
    """统一下载文件名：剧名-集数，例如 修仙-1。"""
    number = int(getattr(episode, "index", 0) or 0)
    if number <= 0:
        number = 1
    return sanitize(f"{sanitize(series_title, 70)}-{number}")


def ffmpeg_path() -> str:
    """优先 9.1，缺失才回退 8.0.1 / PATH；JUHE_FFMPEG 可覆盖。"""
    override = os.environ.get("JUHE_FFMPEG") or ""
    if override:
        cand = override if override.lower().endswith(".exe") else os.path.join(override, "bin", "ffmpeg.exe")
        if os.path.isfile(cand):
            return cand
    for home in (r"D:\ffmpeg-9.1-full_build", r"D:\ffmpeg-8.0.1-full_build"):
        cand = os.path.join(home, "bin", "ffmpeg.exe")
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffmpeg") or ""


@dataclass
class Job:
    id: int
    title: str
    kind: str                 # pending | hls | direct
    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    source_id: str = ""
    episode_index: int = 0
    episode_name: str = ""
    episode_url: str = ""
    episode_id: int = 0
    episode_locked: bool = False
    episode_duration: int = 0
    out_dir: str = ""
    filename: str = ""
    state: str = "wait"       # wait | run | pause | done | fail | cancel
    pct: float = 0.0
    speed: float = 0.0
    eta: float = 0.0
    detail: str = ""
    total: int = 0
    done: int = 0
    bytes_: int = 0
    dest: str = ""
    error_class: str = ""
    error_title: str = ""
    error_hint: str = ""
    error_text: str = ""
    log_path: str = ""
    created: float = 0.0

    def public(self) -> dict:
        d = asdict(self)
        d["speed_text"] = human_speed(self.speed) if self.speed else ""
        d["eta_text"] = human_eta(self.eta)
        return d


class DownloadManager(QObject):
    jobsChanged = Signal(list)
    jobProgress = Signal(int, float, str, str)      # id, pct, speed, detail
    jobFinished = Signal(int, str, str)             # id, dest, state
    toast = Signal(str)

    def __init__(self, settings: Settings, catalog=None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._catalog = catalog
        self._jobs: List[Job] = []
        self._lock = threading.RLock()
        self._seq = 0
        self._threads: Dict[int, threading.Thread] = {}
        self._load()
        self._clean_legacy_parts()

    # ------------------------------------------------------------- 持久化
    def _load(self) -> None:
        try:
            with open(JOBS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            return
        for item in raw.get("jobs", []):
            try:
                job = Job(**{k: v for k, v in item.items() if k in Job.__dataclass_fields__})
            except Exception:
                continue
            if job.state == "run":
                job.state = "wait"
            job.speed = 0
            self._jobs.append(job)
            self._seq = max(self._seq, job.id)
        with self._lock:
            self._jobs.sort(key=lambda j: j.created, reverse=True)

    def _save(self) -> None:
        with self._lock:
            data = {"seq": self._seq, "jobs": [asdict(j) for j in self._jobs]}
        try:
            tmp = JOBS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, JOBS_FILE)
        except Exception:
            pass

    # ------------------------------------------------------------- 对外
    def snapshot(self) -> List[dict]:
        with self._lock:
            return [j.public() for j in self._jobs]

    def add(self, spec: PlaySpec, title: str, out_dir: str = "", filename: str = "") -> int:
        with self._lock:
            self._seq += 1
            job = Job(
                id=self._seq, title=sanitize(title), kind=spec.kind, url=spec.url,
                headers=dict(spec.headers), out_dir=out_dir or self._settings.out_dir,
                filename=sanitize(filename or title), state="wait", created=time.time(),
                detail="排队中",
            )
            self._jobs.insert(0, job)
            jid = job.id
        self._after_change()
        return jid

    def add_episode(self, source_id: str, episode: Episode, series_title: str,
                    out_dir: str = "", filename: str = "") -> int:
        """先入队，解析地址留给下载线程，避免点下载后卡在“正在解析”。"""
        name = episode_job_title(series_title, episode)
        with self._lock:
            self._seq += 1
            job = Job(
                id=self._seq, title=name, kind="pending", url="",
                source_id=str(source_id or ""), episode_index=int(episode.index or 0),
                episode_name=str(episode.name or ""), episode_url=str(episode.url or ""),
                episode_id=int(episode.episode_id or 0),
                episode_locked=bool(episode.locked), episode_duration=int(episode.duration or 0),
                out_dir=out_dir or self._settings.out_dir,
                filename=sanitize(filename or name), state="wait", created=time.time(),
                detail="排队中",
            )
            self._jobs.insert(0, job)
            jid = job.id
        self._after_change()
        return jid

    def start(self) -> None:
        """只领取当前空闲槽位；标记 run 后再起线程，避免同一任务被重复启动。"""
        chosen: List[Job] = []
        with self._lock:
            me = threading.current_thread()
            running = sum(1 for t in self._threads.values()
                          if t.is_alive() and t is not me)
            slots = max(0, self._settings.max_tasks - running)
            for job in self._jobs:
                if slots <= 0:
                    break
                if job.state not in ("wait", "pause"):
                    continue
                # 关键：在锁内先把状态置为 run，外层 start() 再并发调用也不会
                # 把同一个任务重复塞进线程池，否则两个线程会同时改同一任务。
                job.state = "run"
                job.detail = "准备中"
                chosen.append(job)
                slots -= 1
            snapshot = self.snapshot() if chosen else []
        if not chosen:
            return
        self._save()
        self.jobsChanged.emit(snapshot)
        for job in chosen:
            t = threading.Thread(target=self._run_job, args=(job,), daemon=True)
            self._threads[job.id] = t
            t.start()

    def cancel(self, jid: int) -> None:
        cleanup_now = False
        with self._lock:
            job = self._find(jid)
            if not job:
                return
            if job.state == "run":
                job.detail = "正在取消…"
                job.state = "cancel"
            elif job.state in ("wait", "pause"):
                job.state = "cancel"
                job.detail = "已取消"
                cleanup_now = True
        if cleanup_now:
            self._cleanup_cancel(job)
        self._after_change()

    def cancel_all(self) -> None:
        with self._lock:
            ids = [j.id for j in self._jobs if j.state in ("wait", "run", "pause")]
        for jid in ids:
            self.cancel(jid)

    def active_count(self) -> int:
        """仍在运行的任务线程数；取消验收用它确认线程真的回落。"""
        with self._lock:
            return sum(1 for t in self._threads.values() if t.is_alive())

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """等待任务线程退出；返回 True 表示已全部回落。"""
        deadline = time.time() + max(0.0, float(timeout))
        while time.time() < deadline:
            with self._lock:
                alive = [t for t in self._threads.values() if t.is_alive()]
            if not alive:
                return True
            for t in alive:
                t.join(timeout=min(0.2, max(0.0, deadline - time.time())))
        return self.active_count() == 0

    def shutdown(self, timeout: float = 3.0) -> None:
        """关闭窗口时取消队列并给线程一个落盘/清理窗口，避免用户看到半截文件。"""
        self.cancel_all()
        self.wait_idle(timeout)

    def retry(self, jid: Optional[int] = None) -> None:
        with self._lock:
            for job in self._jobs:
                if jid is not None and job.id != jid:
                    continue
                if jid is None and job.state not in ("fail", "cancel"):
                    continue
                if job.state in ("fail", "cancel"):
                    # 重试不回退进度：失败点之前的真实进度保留，避免 99% 跳回 0%。
                    old_pct = float(job.pct or 0.0)
                    job.state = "wait"
                    job.pct = min(99.0, max(0.0, old_pct))
                    job.done = 0
                    job.bytes_ = 0
                    job.detail = "重新排队"
        self._after_change()
        self.start()

    def clear_finished(self) -> None:
        with self._lock:
            self._jobs = [j for j in self._jobs if j.state not in ("done", "fail", "cancel")]
        self._after_change()

    def remove(self, jid: int) -> None:
        with self._lock:
            self._jobs = [j for j in self._jobs if j.id != jid]
        self._after_change()

    def open_dir(self) -> None:
        d = self._settings.out_dir
        os.makedirs(d, exist_ok=True)
        os.startfile(d)  # noqa: S606

    # ------------------------------------------------------------- 内部
    def _clean_legacy_parts(self, out_dir: str = "") -> None:
        """清掉旧版本在下载目录里留下的 .juhe_parts；新缓存只在系统临时目录。"""
        target = os.path.join(out_dir or self._settings.out_dir, ".juhe_parts")
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)

    def _cache_dir(self, job: Job) -> str:
        return os.path.join(PARTS_ROOT, f"job{job.id}")

    def _part_candidates(self, job: Job) -> List[str]:
        out_dir = job.out_dir or self._settings.out_dir
        name = job.filename or job.title
        out: List[str] = []
        for ext in (".mp4", ".ts", ".mkv", ".m4v"):
            base = name[:-len(ext)] if name.lower().endswith(ext) else name
            out.append(os.path.join(out_dir, f"{base}{ext}.part"))
        return out

    def _cleanup_cancel(self, job: Job) -> None:
        """显式取消后不留半截文件/分片缓存；下次重试从队列重新开始。"""
        for path in self._part_candidates(job):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
        if job.dest:
            try:
                part = job.dest + ".part"
                if os.path.isfile(part):
                    os.remove(part)
            except OSError:
                pass
        try:
            shutil.rmtree(self._cache_dir(job), ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    def _find(self, jid: int) -> Optional[Job]:
        for j in self._jobs:
            if j.id == jid:
                return j
        return None

    def _after_change(self) -> None:
        self._save()
        self.jobsChanged.emit(self.snapshot())

    def _emit_progress(self, job: Job) -> None:
        self.jobProgress.emit(job.id, job.pct, job.public()["speed_text"], job.detail)

    def _target_path(self, job: Job, ext: str) -> str:
        out_dir = job.out_dir or self._settings.out_dir
        os.makedirs(out_dir, exist_ok=True)
        name = job.filename or job.title
        if name.lower().endswith(ext):
            name = name[: -len(ext)]
        return os.path.join(out_dir, f"{name}{ext}")

    def _finish(self, job: Job, state: str, detail: str, dest: str = "",
                error: Optional[BaseException] = None) -> None:
        # 完成态必须对应一个真实、非空的文件。下载线程可能因 ffmpeg 返回 0、
        # 磁盘写入异常或目标被外部删除而“报告完成”，这里统一兜底成失败，
        # 避免界面显示 100% 但文件根本不存在。
        if state == "done":
            real = False
            try:
                real = bool(dest) and os.path.isfile(dest) and os.path.getsize(dest) > 0
            except OSError:
                real = False
            if not real:
                state = "fail"
                detail = "下载完成但文件缺失"
                error = RuntimeError("下载完成，但目标文件不存在或为空")
        if state == "cancel":
            self._cleanup_cancel(job)
        if state == "fail":
            info = humanize_error(error or RuntimeError(detail))
            job.error_class = info.errorClass
            job.error_title = info.title
            job.error_hint = info.hint
            job.error_text = info.detail
            job.log_path = applog.record_exception(
                "download", error or RuntimeError(detail),
                context=f"{job.title} · {job.url}")
        with self._lock:
            job.state = state
            job.detail = detail
            job.speed = 0
            job.eta = 0
            if state == "done":
                job.pct = 100
                job.dest = dest
            elif state == "cancel":
                job.detail = detail or "已取消"
        self._save()
        self.jobsChanged.emit(self.snapshot())
        self.jobFinished.emit(job.id, dest, state)
        self.start()

    def _prepare_job(self, job: Job) -> None:
        if job.kind != "pending":
            return
        if self._catalog is None:
            raise RuntimeError("未配置片源解析服务")
        ep = Episode(
            index=job.episode_index, name=job.episode_name, url=job.episode_url,
            episode_id=job.episode_id, locked=job.episode_locked,
            duration=job.episode_duration,
        )
        spec = self._catalog.resolve(job.source_id, ep, 0, self._settings.quality)
        if not getattr(spec, "url", ""):
            raise RuntimeError("解析结果没有播放地址")
        with self._lock:
            job.kind = str(spec.kind or "direct")
            job.url = str(spec.url)
            job.headers = dict(spec.headers)
            job.detail = "地址已解析"
        self._after_change()

    def _run_job(self, job: Job) -> None:
        attempts = 4
        for attempt in range(attempts):
            try:
                if job.kind == "pending":
                    self._prepare_job(job)
                if job.kind == "hls":
                    self._run_hls(job)
                else:
                    self._run_direct(job)
                return
            except Exception as exc:  # noqa: BLE001
                if job.state == "cancel" or _stop.is_set():
                    self._finish(job, "cancel", "已取消")
                    return
                if attempt + 1 < attempts:
                    with self._lock:
                        job.detail = f"自动重试 {attempt + 2}/{attempts}：{str(exc)[:80]}"
                        job.speed = 0
                        job.eta = 0
                    self._after_change()
                    # 退避时也要能响应取消；逐次加长，给站点限流恢复的时间。
                    deadline = time.time() + min(8.0, 1.2 * (2 ** attempt))
                    while time.time() < deadline:
                        if job.state == "cancel" or _stop.is_set():
                            self._finish(job, "cancel", "已取消")
                            return
                        time.sleep(0.15)
                    continue
                self._finish(job, "fail", f"失败：{str(exc)[:120]}", error=exc)
                return

    # ---- 直链
    def _run_direct(self, job: Job) -> None:
        dest = self._target_path(job, ".mp4" if ".m3u8" not in job.url else ".ts")
        part = dest + ".part"
        hdrs = dict(job.headers)
        hdrs.setdefault("User-Agent", UA)
        offset = os.path.getsize(part) if os.path.exists(part) else 0
        if offset:
            hdrs["Range"] = f"bytes={offset}-"
        with requests.get(job.url, headers=hdrs, stream=True, timeout=(15, 45)) as r:
            if offset and r.status_code == 416:
                # 续传位置已经到文件末尾，说明 .part 完整，直接进入收尾。
                os.replace(part, dest)
                self._finish(job, "done", "已完成", dest)
                return
            r.raise_for_status()
            append = bool(offset and r.status_code == 206)
            if not append:
                offset = 0
            total = 0
            content_range = str(r.headers.get("Content-Range") or "")
            if "/" in content_range:
                try:
                    total = int(content_range.rsplit("/", 1)[1])
                except Exception:
                    total = 0
            if not total:
                length = int(r.headers.get("Content-Length") or 0)
                total = offset + length if length else 0
            got = offset
            t0 = time.time()
            mode = "ab" if append else "wb"
            with open(part, mode) as f:
                for chunk in r.iter_content(256 * 1024):
                    if job.state == "cancel" or _stop.is_set():
                        raise RuntimeError("已取消")
                    if not chunk:
                        continue
                    f.write(chunk)
                    got += len(chunk)
                    job.bytes_ = got
                    job.total = total
                    if total:
                        pct = min(99.0, got * 100.0 / total)
                        elapsed = max(0.01, time.time() - t0)
                        job.speed = max(0, got - offset) / elapsed
                        job.eta = (total - got) / job.speed if job.speed else 0
                        job.detail = f"{got // 1024} KB / {total // 1024} KB"
                        with self._lock:
                            job.pct = pct
                        self._emit_progress(job)
                    else:
                        with self._lock:
                            job.detail = f"已下载 {got // 1024} KB"
                        self._emit_progress(job)
        os.replace(part, dest)
        self._finish(job, "done", "已完成", dest)

    # ---- HLS
    def _run_hls(self, job: Job) -> None:
        hdrs = dict(job.headers)
        hdrs.setdefault("User-Agent", UA)
        playlist_url = job.url
        text = self._fetch_text(playlist_url, hdrs)
        pl = parse_playlist(text, playlist_url)
        if pl.is_master:
            sub = pick_variant(pl.variants, self._settings.quality)
            if not sub:
                raise RuntimeError("主播放列表里没有可用子列表")
            playlist_url = sub
            text = self._fetch_text(sub, hdrs)
            pl = parse_playlist(text, sub)
        segs = pl.segments
        if not segs:
            raise RuntimeError("播放列表没有分片")
        total_est = sum(s.duration for s in segs)
        # fMP4 HLS（柚子等）需要在所有分片前先写 EXT-X-MAP 的 init 段，否则 m4s 无法解码
        init_data = self._fetch_bytes(pl.map_uri, hdrs, job) if pl.map_uri else b""
        total_units = len(segs) + (1 if init_data else 0)
        with self._lock:
            # 自动重试时保留上一轮已经下载到的最高进度，避免 99% 突然回到 15%。
            pct_floor = max(0.0, min(99.0, float(job.pct or 0.0)))
            job.total = total_units
            job.done = 1 if init_data else 0
            job.pct = pct_floor
        self._clean_legacy_parts(job.out_dir)
        cache = self._cache_dir(job)
        os.makedirs(cache, exist_ok=True)

        key_cache: Dict[str, bytes] = {}
        key_lock = threading.Lock()

        def get_key(uri: str) -> bytes:
            with key_lock:
                if uri in key_cache:
                    return key_cache[uri]
            data = self._fetch_bytes(uri, hdrs, job)
            with key_lock:
                key_cache[uri] = data
            return data

        def fetch_one(idx_seg):
            if job.state == "cancel" or _stop.is_set():
                raise RuntimeError("已取消")
            idx, seg = idx_seg
            part_path = os.path.join(cache, f"{idx:05d}.ts")
            if os.path.exists(part_path) and os.path.getsize(part_path) > 0:
                return part_path, 0, float(seg.duration)
            data = self._fetch_bytes(seg.url, hdrs, job)
            if seg.key and seg.key.method.upper() == "AES-128" and seg.key.uri:
                key = get_key(seg.key.uri)
                iv = seg.key.iv or seg.key.seq.to_bytes(16, "big")
                data = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
                data = _unpad_ts(data)
            tmp_path = part_path + ".part"
            with open(tmp_path, "wb") as f:
                f.write(data)
            os.replace(tmp_path, part_path)
            return part_path, len(data), float(seg.duration)

        workers = self._settings.jobs
        done_units = 1 if init_data else 0
        done_duration = 0.0
        got_bytes = len(init_data)
        with self._lock:
            job.bytes_ = got_bytes
        t0 = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch_one, (i, s)) for i, s in enumerate(segs)]
            for fut in concurrent.futures.as_completed(futures):
                if job.state == "cancel" or _stop.is_set():
                    for f in futures:
                        f.cancel()
                    raise RuntimeError("已取消")
                path, size, duration = fut.result()
                done_units += 1
                done_duration += duration
                got_bytes += size
                if total_est > 0:
                    pct = done_duration * 100.0 / total_est
                else:
                    pct = done_units * 100.0 / max(1, total_units)
                # 分片下载完还要 FFmpeg 封装，最后阶段最多显示 99%。
                pct = max(pct_floor, min(99.0, max(0.0, pct)))
                with self._lock:
                    job.done = done_units
                    job.pct = pct
                    job.bytes_ = got_bytes
                    elapsed = max(0.01, time.time() - t0)
                    job.speed = got_bytes / elapsed
                    if total_est > 0 and done_duration > 0:
                        job.eta = (total_est - done_duration) / max(
                            0.001, done_duration / elapsed)
                    else:
                        job.eta = (total_units - done_units) / max(
                            1.0, done_units / elapsed)
                    mb = got_bytes / (1024 * 1024)
                    job.detail = (f"分片 {done_units}/{total_units} · 已下载 {mb:.1f} MB")
                self._emit_progress(job)

        # 顺序拼接
        concat_ts = os.path.join(cache, "all.ts")
        with open(concat_ts, "wb") as out:
            if init_data:
                out.write(init_data)
            for i in range(len(segs)):
                part = os.path.join(cache, f"{i:05d}.ts")
                if not os.path.exists(part):
                    raise RuntimeError(f"缺少分片 {i}")
                with open(part, "rb") as f:
                    shutil.copyfileobj(f, out, 1024 * 1024)

        dest = self._target_path(job, ".mp4")
        with self._lock:
            job.pct = max(pct_floor, 99.0)
            job.detail = "合并封装中"
        self._emit_progress(job)
        exe = ffmpeg_path()
        if exe:
            cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-i", concat_ts,
                   "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", dest]
            rc, err = self._run_ffmpeg(job, cmd)
            if rc != 0:
                # 音频非 AAC 时退回纯 copy
                rc2, err2 = self._run_ffmpeg(job, [exe, "-y", "-hide_banner", "-loglevel", "error",
                                                  "-i", concat_ts, "-c", "copy", dest])
                if rc2 != 0:
                    tail = (err2 or err)[-200:].decode("utf-8", "ignore")
                    raise RuntimeError(f"ffmpeg 封装失败：{tail}")
        else:
            raise RuntimeError("未找到 ffmpeg，无法封装为 mp4")
        try:
            shutil.rmtree(cache, ignore_errors=True)
        except Exception:
            pass
        self._finish(job, "done", "已完成", dest)

    def _run_ffmpeg(self, job: Job, cmd: List[str]) -> tuple[int, bytes]:
        """封装可取消：用户点取消后终止 ffmpeg，避免“已取消”却继续生成文件。"""
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=0x08000000)  # noqa: S603
        while proc.poll() is None:
            if job.state == "cancel" or _stop.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
                raise RuntimeError("已取消")
            time.sleep(0.2)
        out, err = proc.communicate()
        return int(proc.returncode or 0), err or b""

    # ---- HTTP 小工具
    _RETRY_STATUS = {403, 408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524}

    def _http_get(self, url: str, headers: Dict[str, str], timeout=(12, 30),
                  tries: int = 4, stream: bool = False):
        last: Optional[Exception] = None
        for attempt in range(tries):
            resp = None
            try:
                resp = requests.get(url, headers=headers, timeout=timeout, stream=stream)
                if resp.status_code in self._RETRY_STATUS:
                    status = resp.status_code
                    retry_after = resp.headers.get("Retry-After")
                    resp.close()
                    resp = None
                    try:
                        hint = float(retry_after) if retry_after else 0.0
                    except Exception:
                        hint = 0.0
                    err = requests.HTTPError(f"HTTP {status}")
                    err.retry_after = hint  # type: ignore[attr-defined]
                    raise err
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last = exc
                if resp is not None:
                    resp.close()
                if attempt + 1 >= tries:
                    break
                wait = min(4.0, 0.7 * (2 ** attempt))
                hint = getattr(exc, "retry_after", None)
                if hint:
                    wait = min(4.0, max(wait, float(hint)))
                time.sleep(wait)
        err = RuntimeError(f"网络请求失败：{str(last)[:90]}")
        err.errorClass = str(getattr(last, "errorClass", "") or "")  # type: ignore[attr-defined]
        if not err.errorClass:  # type: ignore[attr-defined]
            from .evidence import classify_error
            err.errorClass = classify_error(last or RuntimeError("网络请求失败"))  # type: ignore[attr-defined]
        raise err from last

    def _fetch_text(self, url: str, headers: Dict[str, str]) -> str:
        with self._http_get(url, headers) as r:
            if not r.encoding:
                r.encoding = "utf-8"
            return r.text

    def _fetch_bytes(self, url: str, headers: Dict[str, str],
                     job: Optional[Job] = None) -> bytes:
        with self._http_get(url, headers, stream=True) as r:
            chunks: List[bytes] = []
            for chunk in r.iter_content(256 * 1024):
                if job is not None and (job.state == "cancel" or _stop.is_set()):
                    raise RuntimeError("已取消")
                if chunk:
                    chunks.append(chunk)
            return b"".join(chunks)


def _unpad_ts(data: bytes) -> bytes:
    """TS 分片按 16 字节整块加密，末尾 padding 需去掉（通常是 PKCS#7）。"""
    if len(data) < 16:
        return data
    n = data[-1]
    if 1 <= n <= 16 and len(data) % 16 == 0:
        return data[:-n]
    return data[: len(data) - (len(data) % 16)]
