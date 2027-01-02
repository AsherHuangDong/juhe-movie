# 聚合影库依赖与底层能力清单（2027-01-03）

口径：本文件记录 `D:\tools\youzi-dl` 全部外部依赖与解析底座的当前版本、最新可用版本、状态和取证。
“最新可用版本”以 2027-01-03 查询 PyPI / python.org / ffmpeg.org / gyan.dev 的实际返回为准。
所有升级都在仓库内 `.venv` 完成，**不改开发机全局 site-packages**，也不改其他工具仓库。

## 1 运行时与构建依赖

| 依赖 | 当前版本 | 最新可用版本 | 状态 | 说明 |
| --- | --- | --- | --- | --- |
| Python | 3.12.10 | 3.12.16（仅源码）/ 3.13.18 | 保持 3.12.10 | 3.12.16 官方目录只有源码包，无 Windows 安装器；3.13 属 minor 切换，需产品批准后单独排期。回退：本机 `py -3.12` 即 3.12.10，无需操作。 |
| PySide6 | 6.12.1 | 6.12.1 | 已最新 | PyPI `PySide6` / `PySide6-Essentials` / `PySide6-Addons` 均为 6.12.1。 |
| Qt | 6.12.1 | 6.12.1 | 已最新 | `Qt6Core.dll` FileVersion 6.12.1.0，随 PySide6 分发。 |
| Qt Multimedia 解码后端 | FFmpeg libavcodec 63.1.102（FFmpeg 9.x） | FFmpeg 9.1 | 已最新（随 Qt） | `PySide6\avcodec-63.dll` / `avformat-63.dll`；播放与帧预览用的是这一路，不是系统 ffmpeg.exe。 |
| requests | 2.32.4 → **2.34.2** | 2.34.2 | 已升级 | HTTP/会话层；六个启用片源真实目录、搜索、详情、播放解析全部通过。 |
| urllib3 | 2.2.3 → **2.8.1** | 2.8.1 | 已升级 | requests 的传输层；真实 HTTPS 站点 200。 |
| certifi | 2024.8.30 → **2026.11.20** | 2026.11.20 | 已升级 | CA 根证书包，影响所有站点 TLS；升级后用真实站点复核。 |
| charset-normalizer | 3.3.2 → **3.5.3** | 3.5.3 | 已升级 | 响应编码识别；中英文页面解析正常。 |
| idna | 3.10 → **3.22** | 3.22 | 已升级 | 国际化域名；真实站点请求正常。 |
| pycryptodome | 3.23.0 → **4.8.1** | 4.8.1 | 已升级 | 荔枝封面 AES-CBC 解密真实样本通过（解出 JPEG 181,262 B）。 |
| PyInstaller | 6.18.0 → **6.22.3** | 6.22.3 | 已升级 | 打包链；4.5.4 目录版/单文件版均自检通过。 |
| pyinstaller-hooks-contrib | 2025.10 → **2026.11** | 2026.11 | 已升级 | PyInstaller 钩子包；与 6.22.3 配套。 |
| FFmpeg CLI / ffprobe | 8.0.1 → **9.1** full build | 9.1 | 已升级 | 下载封装与片库体检用。应用显式优先 `D:\ffmpeg-9.1-full_build`，即使 `PATH` 仍指向 8.0.1 也不会用错；`JUHE_FFMPEG` 可覆盖。9.1 目录保留，8.0.1 目录保留作回退。真实 HLS 取证：98 段可读，`-ss 12` 退出码 0，首帧 1920×1080。 |

## 2 内封装底座（无独立版本号，按真实站点行为对齐）

| 层 | 实现位置 | 当前能力 | 本次取证 |
| --- | --- | --- | --- |
| 旧版 HTML 列表/详情 | `juhe/sites/modules/generic.py`、`yeguo.py` | 目录、搜索、详情、选集、播放解析 | 野果真实站点：首页 79 条、第 2 页 105 条、详情 1 集、`resolve` 得到 4 条线路、HLS 媒体列表 51 段、封面 PNG 1.16 MB。 |
| Nuxt 客户端挂载 | `javtrailers.py`、`litchi.py` | `__NUXT_DATA__` 解引用、站点 `/api/v1`、封面密钥还原 | javtrailers 真实详情解析出 1 条预告；荔枝真实目录 1047 部 / 44 页、详情 20 集、HLS 98 段。 |
| 打包解码（Dean Edwards packer） | `missav.py` | 公开镜像取页面，解出 `c.surrit.com` 主列表与变体 | missav 真实详情与 `resolve` 通过，HLS 媒体列表 1209 段，封面 JPEG 53,545 B。 |
| HLS master → variant | `juhe/net.py::parse_playlist` / `pick_variant`，`StreamServer` alias | 主列表识别、按码率选子列表、代理重写与子列表绑定 | 真实公开 master：5 个 `#EXT-X-STREAM-INF` → 选中子列表 64 段；经本机代理后主列表仍 5 变体、子列表 64 段。 |
| 翻译通道 | `juhe/translate.py` | Google 标准免密钥 `translate_a/single`，批量按行、失败回退原文 | 真实请求 2 条英文，983 ms 返回中文，无 429。 |
| 封面通道 | 各适配器 `fetch_cover()` | 直出图片或 AES 解密；6 个源封面全部可取 | 柚子 WebP 189,456 B、野果 PNG 1,158,012 B、荔枝解密 JPEG 181,262 B、2048ai JPEG 200,110 B、missav JPEG 53,545 B、javtrailers WebP 60,079 B。 |
| 播放器 | `juhe/ui/player.py` + QtMultimedia | 原生 QMediaPlayer、HLS 代理、帧预览、横竖屏自适应 | 荔枝真实 HLS 经本机代理播放：首帧 1920×1080、6.29 s 内 155 帧、seek 到 12.000 s 被接受；依赖升级后无回归。 |

## 3 真实验证汇总（2027-01-03 实跑，不含标题与 Cookie）

| 片源 | 目录 | 第 2 页 | 搜索 | 详情 | 播放解析 | HLS |
| --- | --- | --- | --- | --- | --- | --- |
| 柚子短剧 | 24 条 / 73 页 | 24 条，0 重叠 | 通过 | 5 集 | HLS 720P | 93 段 |
| 野果短剧 | 79 条 / 86 页 | 105 条 | 通过 | 1 集 | HLS 720x1280，4 线路 | 51 段 |
| 荔枝短剧 | 24 条 / 44 页 | 24 条，0 重叠 | 20 条 | 20 集 | HLS | 98 段 |
| 2048ai | 24 条 / 16 页 | 24 条，0 重叠 | 24 条 | 1 集 | HLS | 221 段 |
| missav | 56 条 / 2 页 | 56 条 | 12 条 | 通过 | HLS 1080，3 线路 | 1209 段 |
| javtrailers | 23 条 / 22241 页 | 23 条，0 重叠 | 24 条 | 1 条预告 | 预告资产 | — |

> 野果第 2 页 105 条、missav 第 2 页与第 1 页有重叠，是站点自身“推荐位/置顶”行为；本轮只做依赖对齐，不改变既有分页策略。

**FFmpeg 9.1 CLI 真实 HLS 取证（4.5.4）**：荔枝《我在女子监狱当保安》第 1 集，播放列表 200 / 39,046 B / 98 段；`ffmpeg -ss 12 -i <本机代理>` 退出码 0，首帧 569,973 B，ffprobe 9.1 读回 **1920×1080**；`ffmpeg -version` 与 `ffprobe -version` 均为 `9.1-full_build-www.gyan.dev`。

## 4 升级边界与回退

- 升级只在 `.venv` 内；`requirements.txt` / `requirements-dev.txt` 固定精确版本，CI 按同一份文件安装。
- `scripts/build.ps1` 现在优先使用仓库内 `.venv` / `.venv-build`，避免构建时误用开发机全局包。
- 回退：`git revert` 本轮提交，或把两个 requirements 文件恢复到 4.5.2 的版本后重建 `.venv`：
  - `PySide6==6.12.1`、`requests==2.32.4`、`pycryptodome==3.23.0`、`pyinstaller==6.18.0`。
- 不删除用户数据；回退只换依赖与二进制，`jy_sources.json`、历史库、内容库保持原位。

## 5 未验证

- Python 3.12.16 没有 Windows 安装器，未做解释器补丁升级；3.13 未做跨 minor 验证。
- 系统 `PATH` 仍指向 `D:\ffmpeg-8.0.1-full_build`；应用已显式优先 9.1，但其他直接调用 `ffmpeg` 的脚本会走 8.0.1，需各工具自行切换。
- 柚子源在离屏探针下经本机代理首分片打开失败（`Failed to open an initialization section`），但同一代理的播放列表、init、首分片用 `requests` 均 200；真实播放取证改用荔枝源。该现象未判定为依赖回归，列入后续单独排查。
