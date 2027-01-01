# 聚合影库发布单元定义（v1）

适用版本：**4.4.6**（章程生效前遗留基线，已由总经办接收）
Git 基线：tag `v4.4.6` → commit `02510186df9ab8d64dc44ae904f1378b9605dd78`

## 1. 版本来源（唯一权威）

- 权威版本号：`juhe/version.py:6`，内容为 `VERSION = "4.4.6"`。
- `scripts/version_info.txt` 中的 `filevers/prodvers`（第 3–4 行）以及 `FileVersion/ProductVersion`（第 18、22 行）是构建资源，必须与权威版本一致，**不作为版本源**。
- README、诊断文本、Release 标题都从权威版本派生或人工同步，均不是版本源。

## 2. 发布物路径

| 资产 | 路径 | 字节数 | SHA-256 |
| --- | --- | ---: | --- |
| 单文件主资产 | `release\juhe-movie-4.4.6-win64.exe` | 68,411,058 | `5c2fda9c04a71a5f618ac4f069987a541ed68800464c317175916b46f079fa6e` |
| 主资产校验文件 | `release\juhe-movie-4.4.6-win64.exe.sha256` | 94 | — |
| 便携目录版（可选） | `release\juhe-movie-4.4.6-win64.zip` | 70,444,282 | `f296d0dc59665d2fcf809c4c4cbf77d3f05a82fc541e65ba23608c8844d25c93` |
| 目录版校验文件 | `release\juhe-movie-4.4.6-win64.zip.sha256` | 94 | — |

发布单元以 **exe + 同名 `.sha256`** 为主；zip 是便携目录版的补充资产，不替代单文件版验收。

## 3. 数据目录

- 发布态（PyInstaller frozen）：默认数据目录为 **exe 所在目录**；可用环境变量 `JUHE_DATA_DIR` 覆盖。
- 源码态：默认数据目录为仓库根目录；可用 `JUHE_DATA_DIR` 覆盖。
- 单文件版解包出的临时目录只承载运行时资源，设置、历史、内容库、片源状态和下载任务不写入该临时目录。
- 代码依据：`juhe/config.py:16-19` 的 `DATA_DIR` 选择逻辑。

## 4. 构建与发布边界

- 构建入口：`scripts\build.ps1`；构建产物写入 `release\`。
- 本文件只定义“发布单元”，不代表发版动作。
- 版本号与 Release 由董事长拍板；打包、发布物料和发布门禁由 TM-05 执行；TM-01 只提供源码、构建入口说明与验收证据。
