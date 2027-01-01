# 聚合影库发布单元定义（v2）

适用版本：**4.4.10**（2027-01-02）
Git 基线：tag `v4.4.10`（源码提交 `f697801`）

## 1. 版本来源（唯一权威）

- 权威版本号：`juhe/version.py:6`，内容为 `VERSION = "4.4.10"`。
- `scripts/version_info.txt` 中的 `filevers/prodvers` 以及 `FileVersion/ProductVersion` 是构建资源，必须与权威版本一致，**不作为版本源**。
- README、诊断文本、Release 标题都从权威版本派生或人工同步，均不是版本源。

## 2. 发布物路径

| 资产 | 路径 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| 单文件主资产 | `release\juhe-movie-4.4.10-win64.exe` | 65,994,282 | `e25f97b4bef7884629919ddb194650a41b4b2b09146b3153c6f211cc4a93f0af` |
| 主资产校验文件 | `release\juhe-movie-4.4.10-win64.exe.sha256` | 95 | — |
| 便携目录版（可选） | `release\juhe-movie-4.4.10-win64.zip` | 66,142,597 | `1514219c25b1f0f505180ce34650a122cfcca0ba61ae995d9dfea5cfaf551d2c` |
| 目录版校验文件 | `release\juhe-movie-4.4.10-win64.zip.sha256` | 95 | — |

发布单元以 **exe + 同名 `.sha256`** 为主；zip 是便携目录版的补充资产，不替代单文件版验收。
GitHub Release：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.10>

## 3. 数据目录

- 发布态（PyInstaller frozen）：默认数据目录为 **exe 所在目录**；可用环境变量 `JUHE_DATA_DIR` 覆盖。
- 源码态：默认数据目录为仓库根目录；可用 `JUHE_DATA_DIR` 覆盖。
- 单文件版解包出的临时目录只承载运行时资源，设置、历史、内容库、片源状态和下载任务不写入该临时目录。
- 代码依据：`juhe/config.py` 的 `DATA_DIR` 选择逻辑。

## 4. 构建与发布边界

- 构建入口：`scripts\build.ps1`；构建产物写入 `release\`。
- 4.4.10 由 tag `v4.4.10` 触发 `.github/workflows/release.yml`，在干净 Windows runner 上执行同一构建脚本、双自检并上传资产；本地脏工作区的 `jy_sources.json` 不进入提交、不进入构建。
- 版本号、打包、SHA256、字节数、构建时间、Release 与发版说明由技术方负责；产品与项目负责人只做版本策略与发布批准。

## 5. 回滚方式

- 代码回滚到 tag `v4.4.9`（`408c679`）；用户数据文件（`juhe_settings.json`、`juhe_history.db`、`juhe_content.db`、`jy_sources.json`、下载任务）保持原位置，不随回滚删除或迁移。
- 若 4.4.10 出现阻断问题，撤回 tag/Release 前先保留 4.4.10 资产与 SHA256；用户可直接换回 4.4.9 单文件 exe。
- 4.4.9 资产仍保留在 <https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.9>。

## 6. Release 记录

- 构建来源：tag `v4.4.10`（`f697801`）的 Release workflow（run 53193472421）。
- 构建时间：2027-01-02 04:14:34 ~ 04:17:59（UTC+8，耗时 3 分 25 秒）；发布时间 04:17:54（UTC+8）。
- Release URL：<https://github.com/AsherHuangDong/juhe-movie/releases/tag/v4.4.10>
- 资产：`juhe-movie-4.4.10-win64.exe`（65,994,282 B，SHA-256 `e25f97b4bef7884629919ddb194650a41b4b2b09146b3153c6f211cc4a93f0af`）、`juhe-movie-4.4.10-win64.zip`（66,142,597 B，SHA-256 `1514219c25b1f0f505180ce34650a122cfcca0ba61ae995d9dfea5cfaf551d2c`），两个 `.sha256` 均为 95 B。
- 下载复核：exe 与 zip 均按同名 `.sha256` 计算并逐字匹配；exe `--self-test` 退出码 0。
