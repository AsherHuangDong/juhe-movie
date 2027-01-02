# 聚合影库发布单元定义（v2）

适用版本：**4.5.4**（2027-01-03）
Git 基线：tag `v4.5.4`（源码提交 `38864cc`）

## 1. 版本来源（唯一权威）

- 权威版本号：`juhe/version.py:6`，内容为 `VERSION = "4.5.4"`。
- `scripts/version_info.txt` 中的 `filevers/prodvers` 以及 `FileVersion/ProductVersion` 是构建资源，必须与权威版本一致，**不作为版本源**。
- README、诊断文本、Release 标题都从权威版本派生或人工同步，均不是版本源。

## 2. 发布物路径

| 资产 | 路径 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| 单文件主资产 | `juhe-movie-4.5.4-win64.exe` | 66,153,660 | `01952f06c7029d043085efe4cb87bfddf2bf47312cb792e5a0509aaf188d4178` |
| 主资产校验文件 | `juhe-movie-4.5.4-win64.exe.sha256` | 94 | — |
| 便携目录版（可选） | `juhe-movie-4.5.4-win64.zip` | 66,294,702 | `0e0943efa01a8550ff5b31ec78612278900a434de92e3b83aa77fd3c9a0d826d` |
| 目录版校验文件 | `juhe-movie-4.5.4-win64.zip.sha256` | 94 | — |

以上字节数与 SHA-256 以 GitHub Release 实际资产为准；本地 `release\` 同名文件只作构建留档（本次本地 exe 63,500,321 B、zip 63,623,069 B），字节数与哈希不同，不作为发布物。

发布单元以 **exe + 同名 `.sha256`** 为主；zip 是便携目录版的补充资产，不替代单文件版验收。
GitHub Release：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.5.4>

## 3. 数据目录

- 发布态（PyInstaller frozen）：默认数据目录为 **exe 所在目录**；可用环境变量 `JUHE_DATA_DIR` 覆盖。
- 源码态：默认数据目录为仓库根目录；可用 `JUHE_DATA_DIR` 覆盖。
- 单文件版解包出的临时目录只承载运行时资源，设置、历史、内容库、片源状态和下载任务不写入该临时目录。
- 预览帧的临时 mp4 写在系统临时目录 `juhe_preview`，切集或重置时删除，不写入数据目录。
- 代码依据：`juhe/config.py` 的 `DATA_DIR` 选择逻辑。

## 4. 构建与发布边界

- 构建入口：`scripts\build.ps1`；构建产物写入 `release\`。
- 4.5.4 由 tag `v4.5.4` 触发 `.github/workflows/release.yml`，在干净 Windows runner 上执行同一构建脚本、双自检并上传资产；本地脏工作区的 `jy_sources.json` 不进入提交、不进入构建。
- 本地构建优先使用仓库内 `.venv`（Python 3.12.10），构建开头打印 PySide6 / requests / urllib3 / certifi / pycryptodome 实际版本，避免误用开发机全局包。
- FFmpeg CLI / ffprobe 选择顺序：`JUHE_FFMPEG` → `D:\ffmpeg-9.1-full_build` → `D:\ffmpeg-8.0.1-full_build` → `PATH`；`--self-test` 会打印实际使用的 FFmpeg 版本。
- 版本号、打包、SHA256、字节数、构建时间、Release 与发版说明由技术方负责；产品与项目负责人只做版本策略与发布批准。

## 5. 回滚方式

- FFmpeg 回退：设 `JUHE_FFMPEG=D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe`，或移除/改名 9.1 目录，应用即回 8.0.1。
- 代码回滚到 tag `v4.5.3`（`bca98d1`）或更稳的 `v4.4.13`（`865a2bd`）；用户数据文件（`juhe_settings.json`、`juhe_history.db`、`juhe_content.db`、`jy_sources.json`、下载任务）保持原位置，不随回滚删除或迁移。
- 若 4.5.4 出现阻断问题，撤回 tag/Release 前先保留 4.5.4 资产与 SHA256；用户可直接换回旧版单文件 exe。
- 4.5.3 资产仍在 <https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.5.3>；4.4.13 资产在 <https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.13>。

## 6. Release 记录

- 构建来源：tag `v4.5.4`（`38864cc`）触发的 Release workflow，在 Windows runner 上完成构建与发布。
- 构建时间：本地构建 2027-01-03 01:23:45 ~ 01:24:00（UTC+8，文件落盘时间）；CI Release 发布时间 01:29:43（UTC+8）。
- Release URL：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.5.4>
- 资产：`juhe-movie-4.5.4-win64.exe`（66,153,660 B，SHA-256 `01952f06c7029d043085efe4cb87bfddf2bf47312cb792e5a0509aaf188d4178`）、`juhe-movie-4.5.4-win64.zip`（66,294,702 B，SHA-256 `0e0943efa01a8550ff5b31ec78612278900a434de92e3b83aa77fd3c9a0d826d`），两个 `.sha256` 均为 94 B。
- 下载复核：exe 与 zip 已重新下载并实算 SHA-256，与 `.sha256` 逐字匹配；exe `--self-test` 输出 `聚合影库 4.5.4`、`PySide6 6.12.1`、`requests 2.34.2`、`pycryptodome 4.8.1`、`ffmpeg ffmpeg version 9.1-full_build-www.gyan.dev`、`self-test ok`，退出码 0。
- 真实播放：荔枝《我在女子监狱当保安》第 1 集，HLS 播放列表 98 段；FFmpeg 9.1 `-ss 12` 取帧退出码 0，首帧 1920×1080；Qt 播放 6.29 s 内 155 帧，seek 到 12.000 s 被接受，`error=""`。
- 发版说明：Release 正文已补变更、验证、资产表、构建、回滚与未验证项。
- 4.5.4 为维护型补丁（FFmpeg 9.1 对齐），不改变业务功能；4.5.3 的依赖升级与 4.5.2 的帧预览能力保持。
