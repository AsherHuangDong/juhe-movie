# 聚合影库 4.2 · 原生桌面客户端

多片源短剧聚合客户端，**纯原生实现**：界面是 Qt6 控件，播放器是自绘控制条的
`QMediaPlayer + QVideoSink + QPainter` 画布，工程里没有任何网页容器（无 pywebview / Electron / iframe / SPA）。

浏览器只在开发阶段用来观察站点真实播放链路；产品运行时不依赖浏览器、不启动本地网页服务来渲染界面。

---

## 运行

### 便携版（推荐给普通使用）

从 [GitHub Releases](https://github.com/AsherHuangDong/juhe-movie/releases/latest) 下载 `juhe-movie-4.2.0-win64.zip`，解压到**可写目录**（不要放
`Program Files`），双击 `聚合影库.exe`。设置、历史、内容库、片源体检和下载任务都保存在
exe 同目录；换机时连同这些文件一起复制即可。

### 源码运行

```powershell
# Python 3.12
python -m pip install -r requirements.txt

# 启动（无控制台窗口）
pythonw juhe_app.py

# 版本 / 打包自检
python juhe_app.py --version
python juhe_app.py --self-test
```

桌面 / 任务栏快捷方式「聚合影库」已指向 `juhe_app.py`；`启动界面.bat` 同样走新入口。两条快捷方式均写入 `JuheMovie.Native.Qt` AppUserModelID 和 `juhe.ico`，代码更新时不重建快捷方式，任务栏固定项继续使用客户端图标。

依赖：
- Python 3.12
- PySide6 6.12.1（QtMultimedia 的 FFmpeg 后端，HLS + AES-128 由 FFmpeg 负责）
- requests 2.32.4、pycryptodome 3.23.0（野果接口解密）
- FFmpeg 可执行文件（下载后封装 mp4；工程默认使用 `D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe`，也支持 PATH）

### 构建便携包

```powershell
python -m pip install -r requirements-dev.txt
pwsh -File scripts\build.ps1
```

脚本会先跑单元测试，再用 `juhe.spec` 打 one-dir 包，执行 `聚合影库.exe --self-test`，
最后生成 `release\juhe-movie-4.2.0-win64.zip` 和 `.sha256`。GitHub Actions 在推送
`v*` 标签时自动构建并发布 Release。

---

## 功能

| 模块 | 能力 |
| --- | --- |
| 发现 | 多片源聚合、每个片源合并为一份片单（不再按站内分类拆标题，卡片按 URL 去重）、自适应卡片网格（宽度变化自动换行，无横向溢出）、真实总数分页（第 N/M 页 · 全站总数）、排序（最新/最热/全部）、搜索框输入即搜（360×38 胶囊、右侧放大镜/左侧清空、320ms 防抖、清空不重复取数）、搜索开始即清空旧页码；片源失败只显示一句人话和“重试/跳过该源/详情”，技术原文折叠进详情、直链播放入口 |
| 继续观看 | 本地 SQLite 记录播放进度，进度统一挂到内容图谱的 `work/season/episode`，换源、别名、下载成片都命中同一条记录；发现页顶部显示未看完的续播卡片（封面/第几集/真实进度/来源），点击直接续播；详情页显示“上次看到第 N 集 · 已看 xx%”，已看完集弱化、未看完集高亮；播放器每 5 秒、暂停、切集、退出和播完时落盘，进度 ≥95% 视为看完 |
| 详情 | 封面 / 简介 / 标签 / 播放量 / 集数；简介按内容自动撑开高度；季与集切换；`单击=播放`、`Ctrl+单击=多选`；全选 / 清空 / 下载选中 |
| 同剧片源 | 详情页按内容图谱统一作品身份，在全片源搜索同剧；标题别名按来源记录并带置信度，标点/全半角/“第二季”等差异可归并；列出其他片源的季/集数与观看进度；点击切换并保持当前季/集，只选中不自动播放；结果按作品缓存，片源变更时失效 |
| 片库 | 读取追更管家 `watchlist.json`/`check_cache.json` 与本地下载目录，按内容图谱的“作品 + 季”聚合成剧集：显示本地最新集、源最新集、落后/本地领先集数、来源、文件与大小；只有本地 1..N 连续且源集数不少于本地时才显示“已最新”，本地比源多显示“本地领先 N 集”并可点状态列直接播放本地最新；支持搜索、状态筛选、播放成片、打开文件夹、复制剧集链接、一键打开追更管家；追更管家成片不直接从片库删除 |
| 片库健康 / 内容护照 | 片库页常驻“健康”摘要和“片库健康”入口：只读 ffprobe 体检本地文件，缓存按“路径 + mtime + size”复用；检查缺失/无法读取/无时长/无音轨/低分辨率/伪高清/低码率/集数与记录不一致/同剧时长异常/重复版本/集数不连续。问题表可按级别筛选、双击打开所在文件夹、复制路径；右键“内容护照”查看单部剧每个文件的集数/角色/分辨率/时长/码率/大小/路径。所有检查不修改、不删除媒体文件 |
| 复制链接 | 全站文案可选中；详情页按“选中集 → 当前季 → 作品详情”复制公开链接；季标签、集按钮、卡片、片源表格右键复制；播放页顶部链环按钮复制当前集；所有链接均为浏览器可打开的站点 URL，不暴露内部 scheme |
| 播放（自定义） | 自绘控制条：播放暂停、−10s/+10s、上一集/下一集、进度点哪跳哪、音量、倍速（0.5–2x）、全屏（F11 / F / 双击画面）、下载本集；进度条播放进度前方显示浅蓝灰色预加载/已缓存区间（B 站式缓冲条：HLS 走代理层真实分片缓存，支持本地 206 Range，点击已缓存区间直接命中内存）；单击画面暂停/播放、滚轮调音量、右键菜单；`Space` 暂停/播放、`←/→` ±10s、`↑/↓` 音量、`M` 静音、`Esc` 退出全屏、`Home/End` 片头/片尾；播放中移动鼠标只唤出底部控制条，不显示中央暂停图标；暂停时中央显示播放图标，换集解析时显示 loading 并自动播放；顶部集标题会折叠换行并去掉重复的作品名/集号；线路/清晰度与倍速菜单向上展开且点击展开、再次点击收起；鼠标停在控制条、菜单展开或拖动音量/进度时不自动隐藏；右侧选集列表随播放高亮；多线路切换；播放结束自动下一集；播到 85% 时后台预解析下一集，切集命中内存缓存时不再等网络。播放失败只显示一个人话错误卡片，技术原文折叠进“详情”，列出真实可切换线路和同剧片源，点击即换源；成功出首帧后记住该作品上次可用的源 |
| 下载 | 队列 + 并发（默认同时 2 个任务、单任务 8 分片并发）；详情页点“下载选中”立即入队（pending），解析地址在下载线程内完成；统一文件名为“剧名-集数”（如 `修仙-1`）；HLS AES-128 逐片解密、FFmpeg 无损封装 mp4；直链下载与 Range 续传；进度/速度/剩余时间按真实数据计算，合并完成才到 100%；分片缓存只落系统临时目录，不在下载目录创建 `.juhe_parts`；请求级 4 次 + 任务级 4 次自动重试；取消、重试、清理已结束、打开目录；队列持久化，重启后未完成任务可重新开始 |
| 片源 | 启用/停用、添加站点（自动识别类型）、`测试解析` 探测目录与播放地址；片源能力契约（目录/搜索/详情/播放/会话）与自动分项体检（首页目录/搜索接口/详情/播放解析分别记录耗时与错误，任一项失败整体标“部分不可用”），结果落 `juhe_source_health.json`，片源页显示正常/部分不可用/异常并可手动复查 |
| 设置 | 下载目录、清晰度偏好、分片并发、同时任务数；导出诊断快照（数据文件大小、历史/内容图谱计数、任务状态、片源体检、磁盘空间），不包含 Cookie/播放地址 |

---

## 架构

依赖方向单向向下，界面不直接碰站点：

```
ui  ──►  catalog  ──►  sources（适配器） ──►  net（HTTP / HLS / 本机流代理）
 │                        │
 └──► downloads / library / content  └──► domain（纯数据模型）
```

```
juhe/
├── domain.py       数据模型：Source / CatalogItem / CatalogPage / Episode / Season / TitleDetail / PlaySpec
├── config.py       设置与片源持久化（juhe_settings.json / jy_sources.json / juhe_jobs.json / juhe_history.db / juhe_content.db）
├── content.py      内容图谱：work / season / episode / alias / source_ref，统一作品身份与别名置信度
├── health.py       片源契约与体检：能力清单、目录+详情探测、健康结果持久化
├── diagnostics.py  本地诊断快照：计数、文件大小、任务状态、体检、磁盘；不含 Cookie
├── history.py      播放进度与继续观看（SQLite，按内容图谱 work_id 记录，旧库自动迁移）
├── playback.py     播放解析缓存：下一集预解析、按片源/作品/集/线路做内存 LRU，不落盘
├── net.py          HTTP 会话、m3u8 解析（EXT-X-KEY / BYTERANGE / MAP）、本机流代理 /m/<id>.ts
├── catalog.py      目录服务：多源聚合（线程池）、搜索、详情、播放地址解析、跨源兜底
├── downloads.py    下载队列（QObject 信号）+ HLS 解密下载器 + 直链下载器
├── library.py      片库：本地下载 + 追更管家成片按 content work/season 聚合
├── sites/          片源层（新增站点只动这里）
│   ├── browser_cookies.py 只读导入 Brave/Chrome/Edge 的站点 Cookie（DPAPI+AES-GCM）
│   ├── base.py     Adapter 基类 + @register 注册表（kind / 域名）
│   ├── spec.py     声明式站点：读 specs/*.json，零代码接 JSON API
│   ├── specs/      <id>.json 站点头；_example.json 是可直接复制的模板
│   └── modules/
│       ├── youzi.py   柚子短剧：浏览器/保存会话优先 + 播放凭证 + 429 冷却
│       ├── yeguo.py   野果短剧：API 全本地解密（发现/搜索/详情/选集/线路）
│       ├── generic.py 通用站点：HTML 嗅探；direct.py 本机直链
│       └── template.py 复杂站点适配器模板（加载时自动跳过）
└── ui/
    ├── theme.py    深色主题 QSS
    ├── layout.py   FlowLayout 自适应网格
    ├── widgets.py  封面卡、分区标题、chip
    ├── images.py   封面缓存（后台下载 + 内存 LRU）
    ├── async_task.py 阻塞任务 → 后台线程 → GUI 线程回调
    ├── player.py   自定义播放器（自绘画布 / 悬浮控制条 / 选集栏 / 真全屏）
    ├── pages.py    发现 / 详情 / 下载 / 片库 / 片源 / 设置
    └── main.py     主窗口、导航与全局信号编排
```

设计约定：

1. **一层一件事**：`ui` 只做渲染与交互，所有网络与解析都在 `catalog`/`sites`/`net`；`domain` 不含逻辑，便于替换界面。
2. **适配器隔离站点差异**：新增 JSON API 站只需放一个 spec JSON；HTML/签名站复制 `modules/template.py`，界面与核心代码无需改动。
3. **播放与下载共用同一条 `PlaySpec`**：解析一次，播放走本机流代理，下载走解密器，行为一致。
4. **线程纪律**：网络/磁盘全部在工作线程，跨线程只用 Qt 信号；界面控件不跨线程访问。
5. **预解析不打扰播放**：下一集解析失败不弹错、不打断当前集；缓存只在内存，按片源/作品/集/线路隔离，15 分钟过期。同一片源的解析串行执行，避免预解析和手动切集同时读写站点会话。
6. **失败可见**：解析失败、付费墙、页面无直链都返回具体原因，不静默降级。
7. **不绕过付费墙/DRM**：仅使用站点公开接口与直链，遇会员限制直接提示。

详见 `ARCHITECTURE.md`。

---

## 新增一个站点（尽量少改代码）

按站点复杂度选一种，核心代码与界面都不用动：

| 站点形态 | 做法 | 改动量 |
| --- | --- | --- |
| JSON API，字段固定 | 复制 `juhe/sites/specs/_example.json` 为 `<id>.json`，改 base、接口路径、字段映射；启动时 `config.load_sources()` 会自动把它加成片源 | 1 个 JSON，0 行代码 |
| HTML 页面 / 需要签名、Cookie、多步请求 | 复制 `juhe/sites/modules/template.py` 为 `<站点>.py`，实现 `discover/search/detail/resolve`，类上加 `@register` | 1 个模块 |
| 临时站点，只要能嗅探播放页 | 「片源」页填站点地址，走 `GenericAdapter` | 0 个文件 |

spec 的关键是「点路径 + 模板」：

```json
{
  "id": "demo", "name": "示例站", "base": "https://demo.com", "kind": "demo",
  "discover": {"url": "/api/list?page={page}", "items": "data.list", "pages": "data.pages"},
  "search":   {"url": "/api/search?q={q}&page={page}", "items": "data.list", "pages": "data.pages"},
  "detail":   {"url": "/api/detail?id={id}", "id_pattern": "(\\d+)",
               "title": "data.title", "episodes": "data.episodes",
               "map": {"index": "n", "name": "name", "url": "url"}},
  "resolve":  {"url": "/api/play?id={id}", "playlist": "data.url"}
}
```

接口整体 AES 加密时加 `crypto`（`aes-cbc` / `aes-ecb`、`key`/`iv`、`unwrap`）；封面也加密时加
`"cover_crypto": true`。完整字段说明见 `_example.json` 的 `_字段说明`。

模块方式只需四个方法，`Adapter` 已提供共享 `session()`、`headers()`、`_item()`、`_episode()` 工具：

```python
@register
class DemoAdapter(Adapter):
    kind = "demo"
    domains = ("demo.com",)

    def discover(self, sort="updated", page=1) -> CatalogPage: ...
    def search(self, keyword, page=1) -> CatalogPage: ...
    def detail(self, url) -> TitleDetail: ...
    def resolve(self, episode, line=0, quality="") -> PlaySpec: ...
```

新增后不用改 `catalog` 或 `ui`：`juhe/sites/__init__.py::load_all()` 自动导入模块，
`adapter_for()` 按 kind → 域名 → spec → generic 的顺序分派。

---

## 站点链路（野果 / 柚子）

野果（`yeguodj.com`）整套链路在前端 chunk 里可读完，无需浏览器运行：

- 接口：`POST https://www.yeguodj.com/api.php/api/...`，公共参数
  `bundleId/version/oauth_type/language/via/token/oauth_id/trace_id`；
  响应 `data` 是 `base64(AES-128-CBC(...))`，空格需还原成 `+`，PKCS#7 去填充后才得到 JSON。
- 用到的方法：`/api/home/homePage`（首页分区）、`/api/page/recommendList`（分区分页）、
  `/api/theater/exploreList`（全部）、`/api/search/result`（搜索）、
  `/api/playlet/detail`（详情+集列表）、`/api/playlet/play`（播放地址+全部集的 `video_lines`）。
- 播放：`video_url` 为 m3u8，CDN 多线路；分片是 AES-128 加密 `.ts`，密钥地址在 `EXT-X-KEY`。
  QtMultimedia 的 FFmpeg 后端可直接播；下载侧自己取 key、按 IV 解密后拼 TS、再无损封装 mp4。
- 封面：CDN 图片整体用 `media_key/media_iv` 做 AES-128-CBC 加密（`Content-Type` 仍写 image/png），
  必须解出真正 PNG/JPEG；`yeguo.py::decrypt_media` 负责还原，界面只拿解密后的字节。

柚子（`youzidj.com`）2026-12 起把播放改成「匿名会话 + 播放凭证」：

- 集页 `ld+json` 的 `contentUrl` 只是未签名地址，裸 GET 返回 403；
- 必须先 `POST /api/account/bootstrap` 建匿名会话，再 `POST /api/playback/<video_id>` 换签名 m3u8；
- 建号接口按出口 IP 限流，触发后返回 429「操作过于频繁」。旧实现每集新建会话、401 就重建号，
  会把限流拖得更久，于是表现为「所有集都播放失败」。

登录/会话优先顺序：

1. **浏览器登录态**：只读取本机 Brave / Chrome / Edge 中 `youzidj.com` 的 Cookie（不写回浏览器、不结束浏览器进程），验证有效就直接用；
2. **已保存会话**：`juhe/data/youzi_session.json` 落盘复用；
3. **匿名建号**：浏览器读不到、也没有保存会话时才调 `/api/account/bootstrap`，并做单飞退避与 429 后 150 秒冷却。

播放格式：站点已从 TS 改为 **fMP4 HLS**（`EXT-X-MAP: URI="init.mp4"` + `.m4s` 分片）。
本机流代理会重写 `EXT-X-MAP`，下载器会先写入 init 段再拼接 m4s，最后 ffmpeg 无损封装 mp4。

若当前源仍不可用，播放器会按作品标题到其它已启用片源找同名剧，续播同一集并提示「已自动切换」。

---

## 实测（本机，2026-12-25）

| 项目 | 结果 |
| --- | --- |
| 发现页首次加载 | 8 个分区 / 78 部，1.4s（野果接口） |
| 搜索 | 关键词命中 34 部（两源合并），分 4 页；输入 `a`→`ab` 只发 1 次请求，清空回到缓存发现页且不发请求，结果渲染后滚动条归零 |
| 解析播放地址 | 1.2s，返回 4 条线路 |
| 原生播放器播放 | `position` 4512ms / `duration` 30042ms，状态 Playing，无 errorOccurred |
| HLS 下载 | 7 分片 → 26.4 MB mp4，0.9s；`ffprobe` 720×1280、h264+aac、30.1s |
| 界面网格 | 1300×840 窗口、视口 1058px，102 张卡片，最大右边界 971px，溢出 0 |
| 封面 | 102/102 张全部解密并渲染（野果 CDN 图片 AES 解密） |
| 端到端 | 搜索 → 详情 → 选集播放 → 下载 → 下载页 1 行 → 片库 1 行，全链路通过 |
| 柚子直连播放 | 使用已保存登录会话解析 1.17s → 柚子自身的 fMP4 HLS → Playing，7s 时 2159ms、14s 时 9156ms，无 errorOccurred |
| 柚子下载 | 369s 集 → 99.6 MB mp4；`ffprobe` 608×1080、h264+aac、30fps、369.03s |
| 柚子 429 兜底 | 无有效会话时解析 0.75s 判 429 → 自动切野果同名短剧第 1 集 → Playing，6s 时 917ms、12s 时 6912ms |
| 真全屏 | 1920×1080 全屏，侧栏/状态栏/选集栏/顶部条全部隐藏，画面铺满整屏；控制条悬浮在画面底部 |
| 控制条中央图标 | 播放中中央图标隐藏；暂停显示播放图标；换集加载显示 loading |
| 控制条菜单 | 线路/清晰度菜单与倍速菜单均向上展开：按钮顶 y=773，菜单底边 y=769；再次点击均收起；菜单设置 `WA_NoMouseReplay` + 0.3s 关闭时间窗，避免关闭点击被重放后又展开 |
| 控制条自动隐藏 | 鼠标进入控制条 3s 仍显示；离开 2.8s 后隐藏；线路菜单展开 2.8s 仍显示，收起后恢复计时 |
| 进度条预加载 | 底轨先画已缓存区间（浅蓝灰），再叠播放进度（蓝色渐变）；HLS 只显示代理层真实连续预取到的分片时长，分片命中内存后按 206 Range 返回；分片缓存淘汰会同步从进度条撤回；换集/切线路时停掉旧预取并清空旧区间。只有本地文件才用 `bufferProgress` 兜底，不再用远端百分比伪造整条已加载 |
| 顶部集标题去重 | 输入 `第 17 集 · 作品名 第17集`，显示为 `第 17 集`；普通集标题 `第17集 真相` 保留为 `第 17 集 · 真相` |

---

## 测试

```bash
python -m unittest discover -s tests -v
```

`tests/test_content_graph.py` 覆盖：标题别名归并、`work/season/episode` 身份、旧版
`juhe_history.db` 迁移、按 work_id 续播、追更管家成片与本地下载按作品聚合。
`tests/test_playback.py` 覆盖解析缓存 TTL/LRU；`tests/test_health.py` 覆盖片源契约与跳过；
`tests/test_diagnostics.py` 覆盖诊断快照不含密钥。

---

## 已知限制

- 仅支持 HLS（AES-128 / 无加密）与直链 mp4；DRM（Widevine 等）不做。
- 付费/会员集只提示，不尝试绕过。
- 无账号体系、无收藏同步、无弹幕。
- 批量下载逐集解析，选集很多时入队需要一点时间（每集一次接口）。
- 站点接口随时可能改版；`yeguo.py` 顶部的密钥/路径是当前版本的事实来源，改版时只需改这一个文件。
- 柚子若持续 429，属于站点对该出口 IP 的限流，客户端无法绕过；此时依赖跨源同名兜底，或换网络/等限流窗口过去。

## 目录里的历史文件

`_legacy/` 保存 3.x 的网页版（`juhe_web.py`、`index.html`、`ui/`）与 Tk 版，仅作回溯，不再作为入口。
`jy_core.py` / `juhe_discover.py` / `youzi_api.py` / `youzi_dl.py` 仍在被适配器复用。
