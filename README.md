# 聚合影库 4.5.4 · Windows 原生桌面客户端

聚合影库是一个把多个短剧片源收敛成“一部剧一张卡”的 Windows 桌面客户端。界面用
PySide6/Qt6 原生控件，播放器是 `QMediaPlayer + QVideoSink + QPainter` 自绘画布，
不套网页容器，不依赖 Electron、pywebview 或本地网页服务。

当前版本：**4.5.4**（2027-01-03）。本轮把系统 FFmpeg CLI / ffprobe 从 8.0.1 切到 **9.1**，与视频无损合并、追更管家统一；应用显式优先 `D:\ffmpeg-9.1-full_build`，即使 `PATH` 仍指向 8.0.1 也不会用错，`JUHE_FFMPEG` 可覆盖，8.0.1 目录保留作回退。4.5.3 的依赖升级（requests 2.34.2、urllib3 2.8.1、certifi 2026.11.20、charset-normalizer 3.5.3、idna 3.22、pycryptodome 4.8.1、PyInstaller 6.22.3）以及 4.5.2 的帧预览精确 seek、无「横屏 / 竖屏」角标继续保留。逐项清单与真实取证见 [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md)。

> 维护者文档：[docs/SKILL.md](docs/SKILL.md) —— `juhe-movie` 本地技能文档的仓库同步副本，包含片源适配、播放/下载链路、新源接入闭环、排障与发版约束。
>
> 发布单元定义：[docs/RELEASE_UNIT.md](docs/RELEASE_UNIT.md) —— 发布物路径、数据目录与权威版本号来源，供 TM-05 打包/发布使用。

---

## 一、下载与校验

普通用户只需要 Release 里的单文件 exe，不需要安装 Python。

```powershell
$Version = "4.5.4"
$Base = "https://github.com/AsherHuangDong/juhe-movie/releases/download/v$Version"
$Exe = "juhe-movie-$Version-win64.exe"

Invoke-WebRequest "$Base/$Exe" -OutFile $Exe
Invoke-WebRequest "$Base/$Exe.sha256" -OutFile "$Exe.sha256"

$expected = (Get-Content "$Exe.sha256" -Raw).Split()[0].ToLower()
$actual = (Get-FileHash $Exe -Algorithm SHA256).Hash.ToLower()
if ($actual -ne $expected) { throw "SHA256 不匹配，请重新下载" }
"校验通过：$actual"
```

Release 同时提供：

| 资产 | 用途 |
| --- | --- |
| `juhe-movie-4.5.4-win64.exe` | 单文件版，下载后双击即用 |
| `juhe-movie-4.5.4-win64.exe.sha256` | 单文件版 SHA256 |
| `juhe-movie-4.5.4-win64.zip` | 便携目录版，解压后双击 `聚合影库.exe` |
| `juhe-movie-4.5.4-win64.zip.sha256` | 便携目录版 SHA256 |

> 单文件版首次启动会先解包到系统临时目录，可能比目录版慢几秒；设置、历史、
> 内容库、片源体检和下载任务仍写在 **exe 所在目录**，不会写进临时解包目录。

---

## 二、环境要求

| 项目 | 要求 |
| --- | --- |
| 系统 | Windows 10/11 x64 |
| 运行版 | 不需要 Python；下载 Release 的 exe 即可 |
| 源码运行 | Python **3.12.x**（本机以 3.12.10 验证；3.12.16 仅有源码包，无 Windows 安装器） |
| 运行依赖 | `PySide6==6.12.1`、`requests==2.34.2`、`urllib3==2.8.1`、`certifi==2026.11.20`、`charset-normalizer==3.5.3`、`idna==3.22`、`pycryptodome==4.8.1` |
| 构建依赖 | `pyinstaller==6.22.3`、`pyinstaller-hooks-contrib==2026.11`，见 `requirements-dev.txt` |
| 下载/转封装 | FFmpeg 与 ffprobe **9.1**；应用显式优先 `D:\ffmpeg-9.1-full_build`，`JUHE_FFMPEG` 可覆盖，8.0.1 保留回退；播放 HLS 由 QtMultimedia 的 FFmpeg 后端负责 |
| 磁盘 | 单文件版约 70 MB；下载剧集另计 |

FFmpeg 安装后请确认：

```powershell
ffmpeg -version
ffprobe -version
```

程序显式优先 `D:\ffmpeg-9.1-full_build\bin`，即使 `PATH` 里还是 8.0.1 也不会用错；可用环境变量 `JUHE_FFMPEG` 指向别的 `ffmpeg.exe` 或安装目录。`D:\ffmpeg-8.0.1-full_build\bin` 保留作回退，不要求放在这个路径。

---

## 三、三种跑法

### A. 直接运行 Release 的 exe（推荐）

1. 按上面的“下载与校验”拿到 `juhe-movie-4.5.4-win64.exe`。
2. 把它放进一个有写入权限的目录，例如 `D:\Apps\juhe-movie\`。
3. 双击 exe。
4. 第一次启动会在同目录生成 `juhe_settings.json`、`juhe_history.db`、
   `juhe_content.db`、`jy_sources.json` 等文件。

不要把 exe 放进 `Program Files` 等普通用户不可写的目录，否则设置和历史无法保存。
如果 Windows SmartScreen 提示未知发布者，先核对 SHA256，再选择“更多信息 → 仍要运行”。

### B. clone 源码后运行

要求已安装 Git、Python 3.12，并确保 `python`/`py` 可用。

```powershell
git clone https://github.com/AsherHuangDong/juhe-movie.git
Set-Location .\juhe-movie

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 先做无界面自检
.\.venv\Scripts\python.exe juhe_app.py --version
.\.venv\Scripts\python.exe juhe_app.py --self-test

# 启动 GUI（无控制台窗口）
.\.venv\Scripts\pythonw.exe juhe_app.py
```

源码运行时，数据默认写在仓库根目录。不要把 `juhe_history.db`、
`juhe_content.db`、`juhe_settings.json`、`jy_sources.json` 提交到 Git。

### C. 自己打包 exe

```powershell
py -3.12 -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install --upgrade pip
.\.venv-build\Scripts\python.exe -m pip install -r requirements-dev.txt

pwsh -File .\scripts\build.ps1 -Python .\.venv-build\Scripts\python.exe
```

构建脚本会依次执行：

1. `compileall` + 全量单元测试；
2. PyInstaller 目录版，并运行 `聚合影库.exe --self-test`；
3. PyInstaller 单文件版，并在临时目录运行 `juhe-movie.exe --self-test`；
4. 产出 `release\juhe-movie-4.5.4-win64.exe`、`.exe.sha256`、
   `release\juhe-movie-4.5.4-win64.zip`、`.zip.sha256`。

单文件构建配置在 `juhe_onefile.spec`，目录版配置在 `juhe.spec`。

---

## 四、首次启动与数据目录

- 单文件版：数据写在 **exe 所在目录**。
- 目录版：数据写在 `聚合影库.exe` 所在目录。
- 源码版：数据写在仓库根目录，可用环境变量 `JUHE_DATA_DIR` 改到别处。
- 下载目录在“设置”里修改，默认是数据目录下的 `downloads`。
- 迁移到新电脑：退出程序后，连同 exe/目录一起复制上述数据文件即可。

常用文件：

| 文件 | 内容 |
| --- | --- |
| `juhe_settings.json` | 下载目录、清晰度、并发等设置 |
| `jy_sources.json` | 片源启用状态、源级分类（`drama` / `other`）与自定义片源 |
| `juhe_history.db` | 播放进度与继续观看 |
| `juhe_content.db` | 作品/季/集身份图谱与别名 |
| `juhe_source_health.json` | 片源六阶段体检结果 |
| `juhe_library_health.json` | 本地片库体检缓存 |
| `juhe_playback.json` | 每部作品上次成功的播放源 |

直接编辑 `jy_sources.json` 后不必重启：发现页下一次加载或搜索前会按文件内容版本热加载新片源；编辑器写到一半的坏 JSON 不会把现有片源表替换成默认源。

---

## 五、功能摘要

| 模块 | 能力 |
| --- | --- |
| 发现 | 多片源按作品聚合，一部剧只出现一张卡；跨源同剧合并，但同一片源里标题相同、URL 不同的条目（正片/無修正、不同时长）按独立版本各出一张卡，不把两版硬合成一张。封面右上角标 `N 源`；分页按作品去重、跨页不重复。顶部「全部 / 短剧 / 其他」三个分类 chip，默认「全部」；搜索严格跟随当前分类：选「短剧」只搜短剧源，选「其他」只搜其他源，只有「全部」才搜全部启用片源，分页/缓存/关键词按分类独立保留。聚合页每页 24 部，站点若每页 12 条会按真实页数折算聚合页数，不再把 400 个站点页直接显示成 400 个聚合页。片源失败只显示人话卡片和“重试 / 跳过该源 / 详情”，技术原文默认折叠。无源分类给占位提示，不伪造空搜索结果。作品卡整卡是一个带作品名的原生 Button：海报、标题、标签任意位置单击进入详情，Tab 可聚焦、Enter 进入 |
| 历史记录 | SQLite 记录进度，统一挂到作品/季/集；顶部“历史记录”与搜索、排序同一行，独立成页展示未看完卡片；发现页首屏只放作品；详情页标记已看/未看完；每 5 秒、暂停、切集、退出时落盘；≥95% 视为看完 |
| 详情 | 封面、简介、标签、播放量、季与集；操作行在简介之前，「▶ 播放」是主按钮，未选集时从第 1 集开始，有进度时另给「继续观看」；单击播放、Ctrl+单击多选；全选/清空/下载选中；详情页不展示片源列表，只显示全部片源里的最大集数，播放和下载都逐集自动选最高清晰度的可用源；只有播放页支持换源 |
| 片库 | 合并追更管家成片与本地下载；显示本地最新、源最新、文件大小、来源、状态；本地多于源显示“本地领先 N 集”，少于源显示“落后 N 集”，同集数但有缺口显示“缺集”，只有连续且源不少于本地才显示“已最新”。选中作品可打开「剧集总览」：按最大集数把每一集集中成网格，已有集高亮、缺集红色虚线，点已有集直接播放 |
| 片库健康 | 只读 ffprobe 体检；检查缺失、无法读取、无时长、无音轨、低分辨率、伪高清、低码率、集数不一致、同剧时长异常、重复版本、集数不连续；问题表直接显示具体文件，双击或点「定位文件」在资源管理器中选中该文件；支持内容护照、按级别筛选，以及把当前筛选的问题导出为 CSV（UTF-8 BOM）或 JSON 清单 |
| 播放 | 自绘控制条；暂停/±10 秒/上下集/进度跳转/音量/倍速/全屏/下载本集；鼠标悬停进度条显示当前帧缩略图与时间标签，横竖屏自动识别，拖动时预览跟随；HLS 预加载区间，暂停时仍增长，切集/换线再回来按已缓存分片恢复、不归零；主列表源自动落到具体清晰度子列表再播，避免缓存键挂空；85% 预解析下一集；多线路；播放失败只显示一个 `PlayerNotice` 卡片，列真实线路与同剧片源，点击即换源；记住上次成功源 |
| 下载 | 队列 + 并发；详情页立即入队，解析在线程内完成；统一“剧名-集数”命名；HLS AES-128 解密、FFmpeg 无损封装；直链 Range 续传；真实进度/速度/剩余时间；请求级与任务级重试；取消、重试、清理、打开目录；队列持久化 |
| 片源 | 启用/停用、添加、编辑、删除；分类列与分类下拉（`短剧` / `其他`，旧配置缺省短剧）；能力契约；六阶段体检（首页目录/搜索接口/封面/详情/播放解析/下载链路），逐项记录耗时与错误；任一项失败整体标“部分不可用” |
| 设置 | 下载目录、清晰度、分片并发、同时任务数；导出诊断快照，不包含 Cookie、token 或播放地址 |

---

## 六、常见问题

### 1. 双击 exe 没反应或被杀软拦截

先核对 SHA256，再把 exe 放到有写入权限的目录。PyInstaller 打包的程序偶尔会被
杀软误报，可加入信任；不要从第三方网盘下载来路不明的“修改版”。

### 2. 提示缺少 DLL、Qt 插件或 `_internal`

说明拿到的是目录版的 exe，却被单独复制了出来。目录版必须保留整个文件夹；
想只拿一个文件，请下载 `juhe-movie-4.5.4-win64.exe` 单文件版。

### 3. 搜索或播放失败，界面只显示一句话

这是 4.2.0 起统一的错误出口：第一行是人话，技术原文在“详情”里。先点“重试”；
仍失败就点“换到 X 源”或“跳过该源”。片源页的“体检片源”会分别检查首页目录、
搜索接口、封面、详情、播放解析和下载链路，能看出是哪一段坏了。

### 4. 柚子短剧一直 429

这是站点按出口 IP 限流，客户端无法绕过。换网络、等限流窗口过去，或先看野果源。
播放器会记住每部作品上次成功的源。

### 5. 下载完成但文件打不开，或没有声音

先确认 `ffmpeg` 和 `ffprobe` 在 `PATH` 中；再检查设置里的下载目录是否可写。
音频不是 AAC 时程序会退回纯封装，仍失败就查看“下载”页的错误提示并用“重试”。

### 6. 片库状态为什么不是“已最新”

“已最新”要求本地集数从第 1 集开始连续，且源集数不少于本地。只有零散几集、
中间缺集，或本地比源多，都不会显示“已最新”。

### 7. 单文件版第一次启动很慢

单文件版每次启动都要把 Qt 运行库解包到临时目录，首次或杀软扫描时会更慢。
追求启动速度就用目录版 zip。

### 8. 数据能不能换机

可以。退出程序后复制 exe/目录和 `juhe_*.json`、`juhe_*.db`、`jy_sources.json` 即可。
不要复制 `downloads` 里不需要的临时文件。

### 9. 新增一个片源，是不是每次都要重新抓一遍

不用按“每个地址”重抓。同一个平台（同一套接口/页面结构）只写一个适配器，镜像站共用；
在片源页添加地址后会自动识别已知平台并跑六阶段体检。只有遇到全新平台时，才需要一次性
接入它的接口或页面结构；接入完成后，以后添加同平台地址都直接复用。通用 HTML 兜底只适合
封面和播放地址直接写在 `<img>/<video>` 里的简单站，Nuxt/React 等前端站通常要专用适配器。
例如 `2048ai.vip/media` 是 AI 短剧入口，不是普通视频流：剧集目录走
`/api/v1/short-dramas`，搜索固定 `contentType=drama`，详情接口直接返回每集
`videoUrl`；封面前 100 字节做了 XOR 混淆，m3u8 还要经过站内解码网关。这类站必须走
`juhe/sites/modules/madou.py` 专用适配器，不能靠通用 HTML 抓取，也不能拿
`/api/v1/videos` 的普通视频列表冒充 AI 短剧。另一个例子是 `missav-ws`：`.ws`
的列表/详情/搜索会被 Cloudflare challenge 拦截，适配器 `juhe/sites/modules/missav.py`
改用公开镜像 `missav.live` 作请求入口，普通 `requests` 抓卡片，详情页的 Dean
Edwards packer 在本地解码出 `c.surrit.com` 的 HLS 地址；不登录、不绕付费墙。
目录 `/dm247/cn` 有 2 个真实页，搜索按站点 `?page=N` 翻页；搜索结果详情链接带
`/dm18`、`/dm13` 等镜像分区前缀（如 `/dm18/cn/abp-532`），适配器按
`(?:/dm\d+)?/cn/<slug>` 识别，不请求超过站点页数的页，也不把重复页伪装成新页。

---

## 七、开发与架构

依赖方向：

```
ui ──► catalog ──► sources（适配器）──► net（HTTP / HLS / 本机流代理）
 │                       │
 └──► downloads / library / content ──► domain（纯数据模型）
```

关键文件：

- `juhe/errors.py`：统一错误翻译，技术原文只进 `detail`。
- `juhe/health.py`：六阶段片源体检。
- `juhe/catalog.py`：多源聚合、搜索、详情、播放解析、跨源兜底。
- `juhe/library.py`：片库聚合与连续覆盖判定。
- `juhe/ui/player.py`：自绘播放器与 `PlayerNotice`。
- `juhe/ui/pages.py`：发现、详情、下载、片库、片源、设置。
- `juhe/sites/modules/`：柚子、野果、荔枝、2048ai、missav、通用站、直链适配器。
- `scripts/build.ps1`：测试、目录版、单文件版、自检、哈希和 Release 资产。

更细的分层与约束见 `ARCHITECTURE.md` 和 `juhe-movie` Skill。

### 测试与静态门禁

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v      # 全量用例，含 tests\adapter_contract
.\.venv\Scripts\python.exe scripts\static_gate.py
.\.venv\Scripts\python.exe juhe_app.py --self-test
```

静态门禁会检查运行时代码可编译、`subprocess` 调用带无窗口参数、运行时代码不写死
本机绝对路径，以及 Git 不跟踪 exe/zip/db/构建目录。

### 片源契约体检（4.4.5）

改完适配器、或怀疑"某个片源坏了"时，用命令行把四个环节逐一打一遍，失败会落到
具体环节，而不是笼统的"搜索失败"：

```powershell
# 全部启用片源，深检（目录→搜索→封面→详情→播放解析→下载链路），报告写 scripts\contract-reports\
.\.venv\Scripts\python.exe scripts\adapter_contract.py
# 只查某个源 / 不碰播放与下载 / 只查注册表（不出网）
.\.venv\Scripts\python.exe scripts\adapter_contract.py --source lizhidj-com
.\.venv\Scripts\python.exe scripts\adapter_contract.py --no-deep
.\.venv\Scripts\python.exe scripts\adapter_contract.py --offline
# 和上一次比对，直接列出「哪个环节新坏了」
.\.venv\Scripts\python.exe scripts\adapter_contract.py --baseline scripts\contract-reports\latest.json
```

退出码：0 = 全部正常；2 = 有环节失败（报告里写明是哪个源、哪个环节、什么错误）；
1 = 运行出错。"下载链路"只取第一段媒体（HLS 首个分片 / 直链前 64KB）验证可达，
不整集下载。

报告和 `--offline` / `--replay` 输出都带同一个 `errorClass_summary`：`counts` 给出
`network / http / parse / dependency` 四类各有多少个失败环节，`failures` 逐条列出
失败落在哪个片源/样本、哪个环节。界面错误文案也直接由同一套 `errorClass` 派生，
不会再出现“界面说超时、报告说 network”的两套说法；`http` 再按 401/403、429、5xx
拆成“权限不足或登录失效 / 站点限流 / 站点暂时故障”三种下一步动作，`parse` 明确为
“站点可能改版”，本地目录权限、磁盘满单独给可执行处置。技术原文仍只进 `detail`。

`tests\adapter_contract\` 是同一套环节判定的离线回归：用假适配器把首页、搜索、封面、
详情、播放解析、下载逐个弄坏，验证失败确实归到对应环节、且一个环节坏掉不会连累后面
的环节（用来区分"站点改版"和"网络抖了一下"）。荔枝接口的瞬时 TLS 断连（SSL EOF）在
4.4.4 起会自动重试 3 次，4xx 这种确定性失败不重试。

---

## 八、版本与许可

当前版本 **4.5.4**，发布于 2027-01-03。历史版本与资产见
[GitHub Releases](https://github.com/AsherHuangDong/juhe-movie/releases)。

本仓库未采用 OSI 开源许可证。源码公开仅供学习参考；个人可在本地安装和使用，
未经版权持有人书面许可，不得再分发、销售、托管或用于商业服务。第三方站点的
内容、商标和版权归各自权利人所有。完整条款见 `LICENSE`。

---

## 九、已知限制

- 仅支持 HLS（AES-128 / 无加密）与直链 mp4；不做 Widevine 等 DRM。
- 付费/会员集只提示，不绕过付费墙。
- 无账号体系、无收藏同步、无弹幕。
- 站点接口可能改版；野果的密钥/路径集中在 `juhe/sites/modules/yeguo.py`。
- `missav-ws` 已启用 `missav` 爬虫适配器（`juhe/sites/modules/missav.py`），归入「其他」；`missav.ws` 的列表/详情/搜索仍受 Cloudflare 挑战（`cf-mitigated=challenge`），适配器改用公开镜像 `missav.live` 作为请求入口。目录 `/dm247/cn` 有 2 个真实页（第 2 页有独立内容，第 3 页起重复第 1 页，适配器只认前两页）；搜索有站点自己的 `?page=N` 分页，页数取自页码输入框右侧的 `/ N`，列表/搜索都按站点真实页码请求，不伪造下一页。详情页从 packer 脚本本地解码出 `c.surrit.com` 的 HLS 地址（主列表 + 720p/1080p），不登录、不绕付费墙、不把广告跳转地址当播放源。镜像失效或解析失败会显示片源错误卡，不伪装成“0 部作品”。
- 柚子 429 属于站点对出口 IP 的限流，客户端无法绕过。
- 单文件版启动比目录版慢；需要最快启动就用 zip。
- 片库体检与播放依赖本机 FFmpeg/ffprobe 和 QtMultimedia 后端。
- 4.4.6 的片库兼容验收采用同卷硬链接逻辑副本（133/133 条数一致、2/2 可播），只证明逻辑完整，不代表独立物理复制；原片库约 405.9 GiB，临时盘剩余空间不足。




