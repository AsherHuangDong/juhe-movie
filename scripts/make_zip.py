"""Build a deterministic zip for the portable release folder.

Usage: python scripts/make_zip.py <stage-folder> <out-zip>

The archive includes the stage folder name as its top-level directory, keeps
entries sorted, and pins every timestamp to 1980-01-01 so repeated builds of
the same bytes produce the same zip hash.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: make_zip.py <stage-folder> <out-zip>", file=sys.stderr)
        return 2
    stage = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    if not stage.is_dir():
        print(f"stage folder not found: {stage}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in stage.rglob("*") if p.is_file())
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            arcname = f"{stage.name}/{path.relative_to(stage).as_posix()}"
            info = zipfile.ZipInfo(arcname, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
