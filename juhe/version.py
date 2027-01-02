"""应用版本与产品名：界面、诊断和打包脚本共用一处。"""

from __future__ import annotations

APP_NAME = "聚合影库"
VERSION = "4.5.4"
BUILD_CHANNEL = "stable"


def version_text() -> str:
    return f"{APP_NAME} {VERSION}"



