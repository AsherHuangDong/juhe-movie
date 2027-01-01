# 聚合影库 4.0 架构说明

## 1. 目标与约束

| 目标 | 落地方式 |
| --- | --- |
| 不模仿浏览器 | 无 webview / SPA / iframe；界面全部是 Qt 控件 |
| 自定义播放器 | `QVideoSink` 收帧 + `QPainter` 自绘画布 + 自绘悬浮控制条；真全屏时画面独占整屏 |
| 分层与单向依赖 | `ui → catalog → sites → net`，`domain` 无依赖 |
| 片源可扩展 | 新增 JSON API 站 = 一个 spec JSON；复杂站 = 一个适配器模块；不改核心代码 |
| 失败可见、可恢复 | 解析异常带原因；限流有冷却；当前源不可用时可自动切同名源 |

## 2. 分层与依赖

```
            ┌──────────────────────── ui ────────────────────────┐
            │ pages.py  player.py  main.py  widgets/theme/layout │
            └───────────────┬───────────────────────┬────────────┘
                            │                       │
                     catalog.py                downloads.py / library.py
                            │                       │
                    sites/{base,spec,modules} ─► net.py
                            │
                       domain.py（无依赖）
```

硬性规则：

1. `domain` 不 import 工程内模块，也不做 IO。
2. `ui` 不直接 `requests`、不直接抓站点 HTML；需要数据一律经 `catalog`。
3. `sites` 只依赖 `domain` + 标准库/requests，不依赖 `ui`。
4. `downloads` 只消费 `PlaySpec`，不知道片源是谁。
5. 跨线程只通过 Qt 信号回主线程；工作线程不触碰 QWidget。

## 3. 片源层（sites/）

```
sites/
├── browser_cookies.py  只读导入 Chromium 系浏览器 Cookie（DPAPI + AES-GCM；v20 跳过）
├── base.py      Adapter 契约 + @register（kind / domains 注册表）+ 共享 session/headers 工具
├── spec.py      声明式适配器：读 specs/*.json，支持点路径 dig、模板 tmpl、AES 解密、字段映射
├── specs/
│   ├── _example.json   可复制模板（下划线开头不加载）
│   └── <id>.json       JSON API 站点，新增站零代码
└── modules/
    ├── youzi.py     柚子：持久匿名会话 + 播放凭证 + 429 冷却
    ├── yeguo.py     野果：API 全本地解密
    ├── generic.py   HTML 嗅探兜底
    ├── direct.py    本机直链
    └── template.py  复杂站点模板（load_all 自动跳过）
```

分派顺序（`sites/__init__.py::adapter_for`）：

1. `kind == "direct"` → `DirectAdapter`；
2. 精确 `kind`（非 generic/spec）→ 对应模块；
3. 片源域名后缀 → 对应模块（域名比 generic 更具体）；
4. `spec` 的 id / kind / domains 命中 → `SpecAdapter`；
5. 兜底 → `GenericAdapter`。

`config.load_sources()` 末尾会把 `spec_sources()` 里尚未存在的片源自动合并进来（同 id 不覆盖），
所以新增 spec JSON 后重启客户端就能在片源页看到它，**不需要手改 `jy_sources.json`**。

## 4. 适配器契约

```python
class Adapter:
    def discover(sort, page) -> CatalogPage      # 目录/分区
    def search(keyword, page) -> CatalogPage     # 搜索
    def detail(url) -> TitleDetail               # 详情 + 季集
    def resolve(episode, line, quality) -> PlaySpec
    def fetch_cover(url) -> bytes                # 可选：站点加密封面在此解密
```

新增站点的三种方式：

1. **spec JSON**（推荐，JSON 接口站）：复制 `specs/_example.json`，改接口与字段映射即可；
2. **适配器模块**（签名/加密/登录态/HTML 站）：复制 `modules/template.py`，实现四个方法并 `@register`；
3. **通用嗅探**：片源页只填地址，走 `GenericAdapter`。

## 5. 关键数据流

**发现**
`DiscoverPage.reload()` → `CatalogService.discover_all()`（线程池并发调用各适配器）
→ 每个源返回 `CatalogPage{sections[]}` → UI 按源渲染区块 + `FlowLayout` 卡片。

**搜索**
`SearchEdit`（360×38 胶囊，右侧常驻放大镜、左侧清空）在停止输入 320ms 后才发一次 `searchChanged`；
清空立即发空值并退出搜索态，不会触发额外请求。`DiscoverPage` 缓存最近 8 个发现页
（排序+页码），清空时优先用缓存恢复；每次 reload 递增请求序号，迟到的旧搜索结果直接丢弃。
搜索/翻页/排序结果渲染后，滚动条回到顶部。

**详情**
`DiscoverPage.openItem(source, url)` → `DetailPage.open()` → `CatalogService.detail()`
→ `TitleDetail{seasons[].episodes[]}` → 渲染信息区与选集按钮。
每次 open 递增 `_load_gen`，迟到的旧详情结果直接丢弃；渲染前递归清理 body 里的
嵌套布局（选集区是 `QVBoxLayout`，只删外层 widget 会残留旧集按钮）。简介 QLabel
不设固定高度，按可用宽度自动撑开，页面整体放进滚动区域。

**播放**
点击集 → `PlayerPage._load(index)` → `CatalogService.resolve(source, episode, line)`
→ `PlaySpec{kind,url,headers,lines}` → 远端地址注册到本机流代理（`/m/<id>.<ext>`，带上 UA/Referer/Cookie）
→ `QMediaPlayer.setSource()` → `QVideoSink` 收帧 → `VideoCanvas.paintEvent` 按比例居中绘制。
播放列表里的子列表/分片/密钥/`EXT-X-MAP` 地址由代理重写（fMP4 的 init 段也能取到），
FFmpeg 自己完成 AES-128 解密与 fMP4 解复用；本地文件转成 `file://`。

**跨源兜底**
当前源 `resolve` 抛错（限流、改版、下架）→ 按 `TitleDetail.title` 到其它启用源 `search_all(exclude=[当前源])`
→ 标题归一化后相等/包含 → 拉该源详情，取同序号集 → `resolve` → 替换 `detail/source_id/选集` 并续播，
同时提示「已自动切换到「X」同名剧集」。切换后选集栏与线路下拉都以新源为准。

**下载**
`PlaySpec` → `DownloadManager.add()`（写 `juhe_jobs.json`）→ 信号量控制并发
→ HLS：解析 m3u8（主列表选最高码率）→ 若有 `EXT-X-MAP` 先取 init 段 → 分片并行下载
→ 有 `EXT-X-KEY` 就取 key 按 IV 解密、去 PKCS#7 填充 → 按「init + 分片」顺序拼接
→ `ffmpeg -c copy` 封装 mp4 → 更新状态并清理分片缓存。

## 6. 播放器 UI

- **画布**：`VideoCanvas(QWidget)` 持有 `QVideoSink`，每帧 `toImage()` 后自绘；
  不用 `QVideoWidget` / `QGraphicsView` —— 它们在 Windows 上会占独立原生表面，
  悬浮控制条会被视频盖住（旧版「控制条看不见、样式丑」的根因）。
- **悬浮层**：顶部信息条（返回/来源/标题/集名）、底部控制条（进度、播放/±10s/上下集、
  线路、倍速、音量、下载、选集、全屏）、居中提示/重试层。播放中 2.6s 自动隐藏，鼠标移动恢复；
  鼠标停在控制条、线路/倍速菜单展开或拖动进度/音量时不自动隐藏，操作结束后重新计时；暂停时常驻。
- **预加载进度**：HLS 代理在返回播放列表时登记分片时长，后台 3 个线程按顺序预取分片并缓存；`SeekBar` 只画
  真实连续缓存到的时长，命中缓存的分片按 206 Range 响应，点击已加载区间不会再走外网。分片缓存淘汰会同步
  从进度条撤回。只有本地文件才用 `bufferProgress` 兜底；远端流不再用固定百分比伪造加载区间。
  换集/切线路时清空旧区间并停掉旧预取线程，避免旧进度或旧缓冲残留；新会话命中旧分片缓存时，
  会把命中位补标回当前 `_HlsState`，切回同一集时缓存进度不归零。主列表（master playlist）本身
  没有分片，播放页按子列表地址查缓存；缓存层保留主列表到子列表的 alias 兜底，新适配器直接返回
  一条子列表，避免三路清晰度各自预取。
- **解析缓存与预解析**：`juhe/playback.py::ResolveCache` 只在内存保存 `PlaySpec`，
  键含片源/作品详情页/集/线路/集地址，TTL 15 分钟、LRU 32 条；播到 85% 时后台解析
  下一集，切集命中后不再等网络。预解析失败静默，不影响当前集。播放出错时丢弃当前集
  缓存，避免复用过期签名地址。同一片源的 `CatalogService.resolve()` 按 source_id 串行，
  防止预解析和手动切集并发读写共享的 `requests.Session`。
- **选集栏**：普通窗口右侧 212px 编号网格，当前集高亮，可收起；全屏强制隐藏。
- **真全屏**：`fullscreenRequested` → 主窗口隐藏 sidebar + 状态栏 + 调用 `showFullScreen()`，
  `PlayerPage.apply_fullscreen` 再隐藏顶部条、选集栏和「选集」按钮；画面铺满整屏，
  控制条仍悬浮在画面底部并可自动隐藏。`stage` 的 resize 会触发画布重排，避免全屏后
  画布仍停在旧宽度、右侧留下选集栏宽的空白。
- **播放器输入**：单击画面暂停/播放（240ms 延迟判定，避免与双击冲突）；双击进入/退出全屏；
  滚轮调音量；右键菜单（播放/暂停、全屏、静音、下载本集）。键盘 `Space`、`←/→` ±10s、
  `↑/↓` 音量、`M` 静音、`F/F11` 全屏、`Esc` 退出全屏、`Home/End` 跳到片头/片尾。
- **中央状态图标**：暂停时显示播放图标；播放中不显示中央图标（避免鼠标唤出控制条时画面中央
  突兀出现暂停按钮）；换集解析期间显示旋转 loading。图标鼠标事件透传，点击仍走画面单击逻辑。
  换集先 `stop()`、断开 `QVideoSink`、清空 `VideoCanvas` 首帧，再解析新地址；第一帧到达后才
  撤掉 loading 并自动播放，因此不会在解析期间残留上一集画面。播放/暂停不主动显隐控制条。
- **线路/倍速弹层**：线路/清晰度选择器用 `LineSelector`（按钮 + `QMenu`），倍速用同一套 toggle
  逻辑；菜单贴着按钮上沿向上展开，点击展开、再次点击收起。菜单设置 `WA_NoMouseReplay`，并记录
  `aboutToHide` 后的 0.3s 关闭时间窗，吞掉 Qt 把关闭菜单的同一次点击重放给按钮所造成的“关完又开”。
- **顶部集标题**：`episode_caption()` 统一折叠空白，去掉源数据里重复的作品名、前后重复的
  “第 N 集”和换行；顶部已显示作品名时，副标题只保留集号或真正的集标题，避免同一句话出现两次。

## 7. 线程模型

| 位置 | 线程 | 说明 |
| --- | --- | --- |
| `ui/async_task.py` | 工作线程 + 主线程回调 | 单例桥，token 映射回调；异常转成错误字符串回主线程 |
| `catalog._fan_out` | 每源一个线程 | 超时 45s，单源失败不影响其它源 |
| `downloads` | 每任务一个线程、每任务一个分片池 | `max_tasks` 与 `jobs` 两级并发 |
| 封面加载 | 后台线程 | `QImage` 在主线程构造/裁剪，内存 LRU 320 张 |

## 8. 错误与边界

- 站点业务错误：适配器抛出带原因的异常，UI 显示在详情页/播放器提示层。
- 登录态失效：先复用浏览器 Cookie（Brave/Chrome/Edge），再复用保存会话，最后才匿名建号。
- 浏览器运行时会独占锁住 Cookies 数据库：读取失败直接跳过，不结束浏览器；此时退回保存会话。
- 站点限流（429）：适配器进入本地冷却（柚子 150s），冷却期内直接给出「约 N 秒后再试」，
  不再发请求；播放器随后尝试同名跨源兜底。
- 付费集（`access.can_play == false`）：播放器直接提示，不发请求。
- 分片缺失、封装失败：任务进入 `fail`，保留已下载分片，重试时复用。
- 网络中断/取消：线程检查 `job.state`，取消后清理但不删已下载文件（用户可继续重试）。

## 9. 为什么播放要过本机代理

Qt 的 FFmpeg 后端没有“给 media 设置请求头”的 API，而部分站点分片要求 `Referer`/`UA`/`Cookie`；
代理只做三件事：补请求头、把播放列表中的相对地址重写成绝对代理地址、按扩展名暴露路径
（FFmpeg 的 HLS 解复用器按后缀判断分片类型）。不改变字节内容，不做解密，因此不影响码率与时间戳。

## 10. 目录与命名

- 模块名用业务词（`catalog`/`downloads`/`library`/`sites`），不用 `utils`/`common` 这类垃圾桶命名。
- Qt 控件内部类用 `XxxPage` / `XxxControls` / `XxxCard`，信号用动词（`openItem`/`playSeries`/`downloadBatch`）。
- 配置键保持短小且稳定（`out`/`quality`/`jobs`/`max_tasks`），与旧版本文件兼容。
