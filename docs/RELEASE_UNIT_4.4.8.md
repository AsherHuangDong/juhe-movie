# 聚合影库发布单元定义（4.4.8）

适用版本：**4.4.8**（2027-01-01）
Git 基线：tag `v4.4.8` → commit `0a06fdd`

## 1. 版本来源（唯一权威）

- 权威版本号：`juhe/version.py:6`，内容为 `VERSION = "4.4.8"`。
- `scripts/version_info.txt` 中的 `filevers/prodvers` 以及 `FileVersion/ProductVersion` 是构建资源，必须与权威版本一致，**不作为版本源**。
- README、诊断文本、Release 标题都从权威版本派生或人工同步，均不是版本源。

## 2. 发布物路径

| 资产 | 路径 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| 单文件主资产 | `release\juhe-movie-4.4.8-win64.exe` | 68,561,312 | `0175fb9db9c2baad8156b79b91f63bfb4a2d59f940a54e7dcf107ae7ff81ab9c` |
| 主资产校验文件 | `release\juhe-movie-4.4.8-win64.exe.sha256` | 94 | — |
| 便携目录版（可选） | `release\juhe-movie-4.4.8-win64.zip` | 68,688,244 | `da3dd62809604ce9db82552c2c0d39a10b7f8958fa4e8eaf61a2f11dc89cedb6` |
| 目录版校验文件 | `release\juhe-movie-4.4.8-win64.zip.sha256` | 94 | — |

发布单元以 **exe + 同名 `.sha256`** 为主；zip 是便携目录版的补充资产，不替代单文件版验收。
GitHub Release：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.8>

## 3. 构建复现记录（G3）

同一提交 `0a06fdd`、同一干净 worktree `C:\Users\Public\juhe-4.4.8-clean`，连续两次完整执行 `scripts\build.ps1`，结果一致：

| 轮次 | exe 字节数 | exe SHA-256 | zip 字节数 | zip SHA-256 |
| --- | ---: | --- | ---: | --- |
| 第一次 | 68,561,312 | `0175fb9db9c2baad8156b79b91f63bfb4a2d59f940a54e7dcf107ae7ff81ab9c` | 68,688,244 | `da3dd62809604ce9db82552c2c0d39a10b7f8958fa4e8eaf61a2f11dc89cedb6` |
| 第二次（已发布） | 68,561,312 | `0175fb9db9c2baad8156b79b91f63bfb4a2d59f940a54e7dcf107ae7ff81ab9c` | 68,688,244 | `da3dd62809604ce9db82552c2c0d39a10b7f8958fa4e8eaf61a2f11dc89cedb6` |

**G3 通过**。构建日志：`C:\Users\Public\juhe-4.4.8-build-a.log`、`build-b.log`；产物副本：`C:\Users\Public\juhe-r25-release\final\`。构建树 tracked 文件干净，用户片源配置 `jy_sources.json` 未提交、未进入构建。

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

## 6. Release 落库与发布后 CI 修复

- GitHub Release `v4.4.8`：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.8>，Release ID `506644698`。
- 已上传四个资产：exe（68,561,312 B）、exe `.sha256`（94 B）、zip（68,688,244 B）、zip `.sha256`（94 B）；大小与第 2 节一致。
- 发布基线仍是 tag `v4.4.8` → `0a06fdd`；发布资产由该提交的干净 worktree 构建。
- 发布后补提交 `102d8fe` 修复 CI 在 Windows cp1252 控制台下打印中文报告触发的 `UnicodeEncodeError`（仅体检脚本输出编码 + 回归用例，不进入 exe 构建输入）。因此 tag 本身不包含该修复，main 的后续 CI 使用 `102d8fe` 及以后代码。
