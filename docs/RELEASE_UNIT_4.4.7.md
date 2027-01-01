# 聚合影库发布单元定义（4.4.7）

适用版本：**4.4.7**（2027-01-01）
Git 基线：tag `v4.4.7` → commit `e4ae236`

## 1. 版本来源（唯一权威）

- 权威版本号：`juhe/version.py:6`，内容为 `VERSION = "4.4.7"`。
- `scripts/version_info.txt` 中的 `filevers/prodvers` 以及 `FileVersion/ProductVersion` 是构建资源，必须与权威版本一致，**不作为版本源**。
- README、诊断文本、Release 标题都从权威版本派生或人工同步，均不是版本源。

## 2. 发布物路径

| 资产 | 路径 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| 单文件主资产 | `release\juhe-movie-4.4.7-win64.exe` | 68,547,775 | `2fcf33e9deebc572948995dfb59160f72d47d09ce9c6492a2c7bc7b81fb2a699` |
| 主资产校验文件 | `release\juhe-movie-4.4.7-win64.exe.sha256` | 94 | — |
| 便携目录版（可选） | `release\juhe-movie-4.4.7-win64.zip` | 68,674,803 | `816df986ffd52d40fb1635820ba5334349b8c1baf3d1b7022f2d4df0f2a2e680` |
| 目录版校验文件 | `release\juhe-movie-4.4.7-win64.zip.sha256` | 94 | — |

发布单元以 **exe + 同名 `.sha256`** 为主；zip 是便携目录版的补充资产，不替代单文件版验收。
GitHub Release：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.7>

## 3. 构建复现记录（G3）

同一提交 `e4ae236`、同一干净 worktree `C:\Users\Public\juhe-4.4.7-clean`，连续两次完整执行 `scripts\build.ps1`，结果一致：

| 轮次 | exe 字节数 | exe SHA-256 | zip 字节数 | zip SHA-256 |
| --- | ---: | --- | ---: | --- |
| 第一次 | 68,547,775 | `2fcf33e9deebc572948995dfb59160f72d47d09ce9c6492a2c7bc7b81fb2a699` | 68,674,803 | `816df986ffd52d40fb1635820ba5334349b8c1baf3d1b7022f2d4df0f2a2e680` |
| 第二次（已发布） | 68,547,775 | `2fcf33e9deebc572948995dfb59160f72d47d09ce9c6492a2c7bc7b81fb2a699` | 68,674,803 | `816df986ffd52d40fb1635820ba5334349b8c1baf3d1b7022f2d4df0f2a2e680` |

**G3 通过**。修复前同一提交的 exe 与 zip 哈希不稳定；本版在 `scripts\build.ps1` 固定 `PYTHONHASHSEED=0`、用 HEAD 提交时间设置 `SOURCE_DATE_EPOCH`，并把 `Compress-Archive` 换成 `scripts\make_zip.py`（条目排序、时间戳固定 1980-01-01、固定 MS-DOS 属性），两次构建全等。构建日志：`C:\Users\Public\juhe-r24-release\build-g3-a.log`、`build-g3-b.log`；产物副本：`C:\Users\Public\juhe-r24-release\final\`。

## 4. 数据目录

- 发布态（PyInstaller frozen）：默认数据目录为 **exe 所在目录**；可用环境变量 `JUHE_DATA_DIR` 覆盖。
- 源码态：默认数据目录为仓库根目录；可用 `JUHE_DATA_DIR` 覆盖。
- 单文件版解包出的临时目录只承载运行时资源，设置、历史、内容库、片源状态和下载任务不写入该临时目录。
- 代码依据：`juhe/config.py:16-19` 的 `DATA_DIR` 选择逻辑。

## 5. 构建与发布边界

- 构建入口：`scripts\build.ps1`；构建产物写入 `release\`。
- 本文件只定义“发布单元”，不代表发版动作。
- 版本号与 Release 由董事长拍板；打包、发布物料和发布门禁由 TM-05 执行；TM-01 只提供源码、构建入口说明与验收证据。
- 本版发布前已在主工作区保留用户片源配置 `jy_sources.json`，构建在干净 worktree 完成，用户配置未进入提交或构建。
