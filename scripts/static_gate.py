#!/usr/bin/env python3
"""聚合影库静态门禁。

检查：
1. 运行时代码可编译、可 AST 解析；
2. subprocess 调用必须带 creationflags/startupinfo，且禁止 shell=True；
3. 运行时代码不写死本机绝对路径；
4. Git 不跟踪数据库、exe、zip、release/dist/build 产物。

用法：
    python scripts/static_gate.py
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = [ROOT / "juhe_app.py", ROOT / "jy_core.py", ROOT / "youzi_api.py",
           ROOT / "youzi_dl.py", ROOT / "juhe_discover.py"]
RUNTIME += sorted((ROOT / "juhe").rglob("*.py"))

FORBIDDEN_PATH_MARKERS = ("C:\\Users\\", "D:\\tools\\youzi-dl")
SUBPROCESS_FUNCS = {"run", "Popen", "call", "check_call", "check_output"}
ARTIFACT_SUFFIXES = (".exe", ".zip", ".db")
ARTIFACT_DIRS = ("release/", "dist/", "build/", "_probe/")


def fail(errors: list[str], path: Path, line: int, message: str) -> None:
    errors.append(f"{path.relative_to(ROOT)}:{line}: {message}")


def main() -> int:
    errors: list[str] = []
    for path in RUNTIME:
        if not path.exists():
            errors.append(f"missing runtime file: {path}")
            continue
        source = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=str(path))
            compile(source, str(path), "exec")
        except SyntaxError as exc:
            fail(errors, path, exc.lineno or 0, f"syntax error: {exc.msg}")
            continue
        for marker in FORBIDDEN_PATH_MARKERS:
            if marker in source:
                fail(errors, path, 0, f"hard-coded local path marker: {marker}")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            owner = func.value
            if not (isinstance(owner, ast.Name) and owner.id == "subprocess"):
                continue
            if func.attr not in SUBPROCESS_FUNCS:
                continue
            kwargs = {kw.arg for kw in node.keywords if kw.arg}
            if "creationflags" not in kwargs and "startupinfo" not in kwargs:
                fail(errors, path, node.lineno,
                     f"subprocess.{func.attr} missing creationflags/startupinfo")
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    fail(errors, path, node.lineno, "shell=True is forbidden")

    # 分发门禁：仓库不应跟踪运行数据、exe、压缩包或构建目录。
    try:
        tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True,
                                          stderr=subprocess.DEVNULL)
    except Exception:
        tracked = ""
    for name in tracked.splitlines():
        lower = name.lower()
        if lower.endswith(ARTIFACT_SUFFIXES) or lower.startswith(ARTIFACT_DIRS):
            errors.append(f"{name}: build/data artifact must not be tracked")

    if errors:
        print("static gate FAILED")
        for line in errors:
            print("  " + line)
        return 1
    print(f"static gate ok: {len(RUNTIME)} runtime files, no artifacts tracked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
