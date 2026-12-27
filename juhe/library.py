"""本地片库：扫描下载目录里的视频文件。"""

from __future__ import annotations

import datetime
import os
from typing import Dict, List

VIDEO_EXT = (".mp4", ".mkv", ".ts", ".mov", ".m4v", ".webm", ".avi")


def scan(out_dir: str) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    if not os.path.isdir(out_dir):
        return rows
    for root, _dirs, files in os.walk(out_dir):
        if ".juhe_parts" in root:
            continue
        for name in files:
            if not name.lower().endswith(VIDEO_EXT):
                continue
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            rows.append({
                "name": name,
                "path": path,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "time_text": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "folder": os.path.basename(root) if root != out_dir else "",
            })
    rows.sort(key=lambda r: float(r["mtime"] or 0), reverse=True)
    return rows
