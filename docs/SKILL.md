---
name: juhe-movie
description: 操作、启动、排障或继续开发“聚合影库（youzi-dl）”原生 Windows 桌面短剧客户端。用于用户要求打开客户端、按片源搜索、读取剧集详情、无界面下载剧集、查看下载队列、修复下载/播放/UI 问题或在该项目中继续迭代时。
---

> **同步副本说明**：本文件是本地技能 `juhe-movie/SKILL.md` 的仓库同步副本，供新机器克隆后直接查阅；修改后请同步回本地技能目录。

# 聚合影库

原生 PySide6 桌面客户端。**路径约定**：仓库默认放在 `D:\tools\youzi-dl`，这只是默认值；克隆到任意目录都可用，下文出现该路径时按“本机实际仓库根目录”替换即可。数据目录默认跟随 exe/仓库根目录，可用环境变量 `JUHE_DATA_DIR` 覆盖。当前版本 `4.5.4`（2027-01-03 发布）。4.5.4 把系统 FFmpeg CLI / ffprobe 切到 9.1（显式优先 `D:\ffmpeg-9.1-full_build`，`JUHE_FFMPEG` 可覆盖，8.0.1 保留回退）。4.5.3 把底层依赖对齐最新（requests 2.34.2、urllib3 2.8.1、certifi 2026.11.20、charset-normalizer 3.5.3、idna 3.22、pycryptodome 4.8.1、PyInstaller 6.22.3），六个真实片源与真实 HLS 播放已复核，清单见 docs/DEPENDENCIES.md。4.5.2 播放器进度条支持鼠标悬停当前帧预览：后台读取目标分片的 init 与媒体字节，写成临时 mp4 后从分片内 seek 到鼠标时间点，预览卡显示时间标签，横屏最大 240×135、竖屏最大 112×200，不改变正片播放位置、不出声；取帧超过 6 秒显示「预览不可用」。4.4.13 把尾页恢复成普通分页：底部只显示 `分类 · 第 N / M 页`、加载文案统一为 `正在加载…`，尾页加载完「上一页」可用；自定义第 100 页和尾页改为 `_WorkStream.jump_page()` 按页码比例并发直达各源对应页，实测第 100 / 412 / 413 页均在 8~10 秒返回 24 张不重复的卡，不再顺序扫前 N 页。4.4.12 修复发现页尾页/切分类卡死：`CatalogService` 全局聚合锁改为每个作品流独立锁，切「短剧/其他/全部」不再排队；切分类或重新翻页会取消旧请求，失败分支恢复分页按钮。4.4.11 修复发现页翻页被页码框抢回：页码框只在按回车或点「跳转」时生效，翻页按钮点击后同步页码框。4.4.10 收口发现页分页：底部增加首页/尾页/自定义跳转、加载时保留总页数、首次补齐三个分类页数、本页数量移到页头、同一详情 URL 重复推荐只出一张卡并补满 24 张，详情页加载提示改为内容区垂直水平居中。4.4.9 收口「其他」分类首页取最后一个启用片源、作品卡严格两行、其他页与详情 Google 标准中文化、滚动条深槽浅色滑块，并接入 `javtrailers.com` 新版 Nuxt 详情页的官方预告直链（mp4），不再因首屏无 m3u8 误判“暂无公开预告”。4.4.8 新增“上一片源的预告/视频简介”作为正片附属资产：`javtrailers.com` 预告源吸附到正片，不产生第二张作品卡，详情页二级入口，播放页独立预告模式与独立缓存/进度。4.2.x 的错误出口、真实分页、片库状态、播放失败换源与片源六阶段体检继续保留；4.3.0 修复发现页作品卡点击链与详情页播放入口；4.4.0 详情页去掉播放源列表，只按全部源的最大集数展示，播放和下载逐集自动选最高清晰度源，换源只在播放页；4.4.1 修复播放页换源后进度从头开始；4.4.2 片库播放返回回到片库列表；4.4.3 去掉片库“操作”列，`打开所在文件夹`留在每行右键菜单；4.4.4 新增片源契约命令行体检 `scripts\adapter_contract.py`，荔枝接口瞬时 TLS 断连自动重试 3 次；4.4.5 界面错误文案改由 `errorClass` 派生，体检报告新增四类汇总；4.4.6 发布回归；4.4.7 修复同源同标题不同 URL 被合并、HLS 主列表缓存进度恒 0，并把播放缓存列为新源接入闭环固定阶段；4.4.8 长标题不再把详情页撑宽。

**没有 `scripts/juhe_cli.py`，也没有 `juhe` 命令行入口。** 不要再调用不存在的 CLI；需要无界面验证时，用固定 Python 直接跑下面的 API 片段，GUI 用现有快捷方式或 `pythonw juhe_app.py`。

优先用绝对路径的 Python。默认开发机是 `C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe`；换机器时用 `py -3.12`、`python` 或仓库 `.venv\Scripts\python.exe` 覆盖即可，不要写死。

## 无界面 API 速查

```python
import sys
sys.path.insert(0, r"D:\tools\youzi-dl")  # 默认仓库；换机器改成实际克隆目录
from juhe.config import settings
from juhe.catalog import CatalogService

c = CatalogService(settings)
sources = c.sources()                 # 启用中的片源
feeds = c.discover_all("updated", 1)  # [(Source, CatalogPage, err), ...]
hits = c.search_all("关键词", 1)       # [(Source, CatalogPage, err), ...]
detail = c.detail("youzi", "详情页 URL")  # TitleDetail，含 seasons/episodes
spec = c.resolve("youzi", detail.seasons[0].episodes[0])  # m3u8/mp4 直链
```

- 片源体检/同步：`juhe.health.probe_source()` 与 `juhe.catalog` 的目录/详情结果。
- 片库联动：`juhe.library.scan_series(out_dir, updater_dir, content=None)`。
- 下载队列：用 GUI 的「下载」页；无界面下载用 `_probe/regression_download.py` 作为调用样例，不要自己拼 `juhe_jobs.json`。
- 搜索、详情、下载都涉及站点会话；`juhe/data/youzi_session.json` 含敏感 Cookie，禁止打印、上传或写入报告。
- 文件名固定为“剧名-集数”（例如 `修仙-1.mp4`）；下载目录不创建 `.juhe_parts`；分片缓存只在系统临时目录。
- 下载状态以 `done + pct=100 + dest 文件存在` 三者同时成立为准，不能只信状态标签。
- GUI「片源」页支持启用/添加/编辑选中/删除选中；编辑时底部按钮变「保存修改」，删除有确认框。换源后点「重新抓取数据」清缓存并重抓，不需要重启进程。片源页有分类列与分类下拉，分类是源级字段 `category`（内部值 `drama` / `other`，界面「短剧」/「其他」）；旧 `jy_sources.json` 没写分类时按 `drama` 读，不做迁移。发现页顶部三个 chip 是「全部 / 短剧 / 其他」，默认「全部」；切类目标分类回到第 1 页并清空跳过集合，发现缓存按分类保留；**搜索严格跟随当前分类**：选「短剧」只搜短剧源，选「其他」只搜其他源，只有「全部」才搜全部启用片源。关键词按分类保留，切分类时必须用 `SearchEdit.set_text_silently()` 同步输入框，否则同一关键词再次输入会被 `_last` 防抖状态吞掉。某分类无源时只给占位提示，不伪造空搜索结果。站点内栏目级拆分不在本轮范围。**外部直接改 `jy_sources.json` 时，`CatalogService.revision()` 变化会让 `DiscoverPage` 自动清发现缓存**，不能继续回放旧片源卡片。**非「全部」分类的最后一个启用片源若 `asset_role=preview`，该分类首页推荐按这个源的 `discover(page)` 直出**（`feed_source`），预告卡显示「仅预告」；搜索仍走多源聚合。`javtrailers` 的「其他」首页因此是它自己的真实 22,241 个站点页，聚合页数按 24 部/页折算，不能拿站点页数直接当聚合页数。
- 本机已加本地片源「荔枝短剧」（`lizhidj-com`，`https://lizhidj.com`，`kind=litchi`）。适配器在 `juhe/sites/modules/litchi.py`，按域名匹配 `lizhidj.com` / `liz01.com`。它走站点 `/api/v1`：目录、搜索、详情、公开集 HLS 播放地址都可用；封面是外部图床的 AES-CBC 密文，密钥在首页 `window.__NUXT__.config.public.imageAesKeyHex / imageAesIvHex`，适配器内解密。第 3 集起站点返回「App 专享」，不绕过；只能播放/下载站点公开的集。
- 本机已加本地片源「2048ai」（`2048ai-vip`，`https://2048ai.vip/media`，`kind=madou`）。适配器在 `juhe/sites/modules/madou.py`。**`/media` 是 AI 短剧入口，不是普通视频流**：目录走 `GET https://mdaiapi.2346dv1m.work/api/v1/short-dramas?productId=1&sortBy=latest|heat&page=&size=`（全站约 371 部），搜索走 `/api/v1/search?...&contentType=drama`，详情走 `/api/v1/short-dramas/{id}?productId=1`，详情里的 `episodes[]` 直接给每集 `videoId / episodeNo / videoUrl / durationSec`。公开页是 `/media/short-dramas/{id}`，具体集是 `/media/short-dramas/{id}/episodes/{episodeNo}`。不要再用 `/api/v1/videos` 的普通视频列表冒充 AI 短剧。封面只混淆前 100 字节（与 `2020-zq3-888` 循环 XOR）；`videoUrl` 的 m3u8 要先拼 `https://gwbe.jw5cqzrc.work/api/resource-pool/m3u8/decode/by/path?path=<urlencode(path)>` 才能播放/下载。片源 base 可以带 `/media`，请求头 `Origin` 必须只取 `scheme://host`，带路径会被接口判 `Invalid CORS request`。接口域名若变更，优先从浏览器网络面板的 `/short-dramas` 请求重新确认。
- 片源只需在「片源」页添加/编辑一次，保存后写入 `jy_sources.json`；同一数据目录重启或同目录替换 exe 都不会丢。只有换 exe 目录、换机器或删除该 JSON 时才需要重新添加。添加/保存后会自动跑六项体检；「测试解析」也跑六项，不再只测目录。本机 `missav-ws`（`https://missav.ws/dm247/cn`，`kind=missav`，`category=other`，`enabled=true`）使用爬虫适配器 `juhe/sites/modules/missav.py`：`.ws` 的列表/详情/搜索仍受 Cloudflare 挑战，适配器改用公开镜像 `missav.live` 做请求入口，普通 `requests` 抓卡片；详情页的 Dean Edwards packer 在本地解码出 `c.surrit.com` 的 HLS 主列表与 720p/1080p 变体，不登录、不绕付费墙、不把广告跳转地址当播放源。目录 `/dm247/cn` 有 2 个真实页（第 2 页有独立内容，第 3 页起重复第 1 页），搜索按站点 `?page=N` 翻页、页数取自页码输入框右侧的 `/ N`；搜索结果的详情链接会带 `/dm18`、`/dm13` 等镜像分区前缀（例如 `/dm18/cn/abp-532`），`_is_detail_url` 必须接受 `(?:/dm\d+)?/cn/<slug>`，否则 200 页面会解析成 0 条。适配器只请求站点真实页，不伪造下一页；镜像失效或解析失败会上抛为片源错误，不伪装成 0 部。
- 新站接入先判断平台：同一平台（同域名族/同 API 结构）只写一个适配器，所有镜像站共用；不要为每个镜像复制代码。通用 HTML 站走 `GenericAdapter`，只能覆盖 `<img>/<video>` 直出；Nuxt/React 等前端站如果数据在 `__NUXT_DATA__` 或站内 API，必须写专用适配器或 spec。接入后必须过六项：首页、搜索、封面、详情、播放解析、下载链路。
- 片源契约在 `Adapter.contract()`：目录/搜索/详情/播放/分页/是否需要会话；`juhe/health.py` 的 `probe_source(deep=True)` 分六项跑首页目录/搜索接口/封面/详情/播放解析/下载链路，逐项记录 `stages[name]={ok,ms,error,errorClass,items,episodes,bytes}`。下载链路只取首个 HLS 分片或直链前 64KB 验证可达，不整集下载。任一项失败整体标“部分不可用”（`partial=True`），`health_text()` 显示失败阶段，`health_tip()` 列出每项耗时与错误；结果落 `juhe_source_health.json`，片源页支持「体检片源」。不要再把“目录能打开”等同于整站正常。**预告源（`asset_role=preview`）详情阶段不要求 `all_episodes`**：抽查首页前 6 条，任意一条能拿到 `previews` 即算详情正常，同时记录 `previews` 和 `without_preview`；深检用第一条预告资产做 `resolve`，不把“没有选集”误判成详情失败。部分作品本身没有 free preview 时，状态仍是正常，tooltip 里如实写“N 条无公开预告”。
- 新片源接入闭环固定 8 段，缺一段不得算接入完成：①来源登记（用户手动提交/已加入频道，经候选池验证，禁自动加入）；②可达性与平台判定（真实浏览器看站点，不绕 Cloudflare、不复制 Cookie）；③目录/搜索解析（真实分页、真实服务端搜索、详情 URL 形态）；④详情与版本身份（集号、时长、同标题不同 URL 的版本区分；先判定 `asset_role=feature/preview`，预告不得当第二部作品）；⑤播放解析（master playlist 必落到子列表，线路/清晰度可切换）；⑥播放缓存进度（真实 HLS 播放、暂停预取、切集/切源命中恢复、拖动缓存区间；主列表必须经 alias 找到子列表，进度条不得恒 0）；⑦下载/回填（真实分片、命名、失败重试、不可访问不得标成功；预告下载名 `剧名-预告`，不占集号）；⑧聚合与分类回归（跨源同剧一卡、同源不同版本各一卡、预告只吸附不单独成卡、「全部/短剧/其他」严格隔离）＋全量测试/静态门禁/真机三档 DPI。完成后再交 TM-05 打包与装机取证，版本号与 Release 由董事长拍板。
- 体检报告新增 `errorClass_summary`：`counts` 固定给 `network/http/parse/dependency` 四类计数，`failures` 逐条列 `source_id/source_name/stage/errorClass`；在线报告、`--offline` 与 `--replay` 共用同一结构，四类计数之和必须等于失败清单条数。
- 设置页「导出诊断」写 `juhe_diagnostics.json`：应用路径、数据文件大小、history/content 计数、任务状态、片源体检、磁盘空间；**不得导出 Cookie、token、播放地址或完整标题列表**。排障优先让用户提供这个 JSON，而不是截图。
- 新增/修改片源不只验目录：先 `discover`，再 `detail`，最后确认真实首集/末集能拿到 m3u8/mp4；通用 `/video/<id>/` 详情页的选集必须按同一详情路径归集，不能把推荐作品当集。
- 通用站封面如果来自外部图床且是加密二进制，优先用站内 `/share/video/<id>/cover`；发现页封面加载有 3 次重试，失败缓存 90 秒后允许再试。

## 作品聚合与选源

- 发现页和搜索按“作品”收敛：`CatalogService.discover_works()/search_works()` 用 `_WorkStream` 把多个源的目录流交叉合并，同一部剧只出一张卡，卡片右上角标 `N 源`。旧 `discover_all()/search_all()` 仍保留给详情跨源、播放器备用源和体检使用。
- 作品身份优先用内容图谱 `ContentStore.match_title()` 得到 `w{work_id}`，没有图谱时退回规范标题 `t{normalize_title}`；不做低置信度强行合并，不把不同季/不同版本并成一部。
- 卡片默认源按集数降序选最完整的一个，`CatalogItem.variants` 携带全部源；详情页不渲染「播放源」列表，打开时后台汇总同剧全部源，只按最大集数展示「共 N 集」；播放/下载逐集自动选“包含该集且画质最高”的源，换源只在播放页的源下拉里做；播放页源下拉常驻，切源保留播放进度，开播 15 秒内失败会自动尝试下一个未试过的源。
- 聚合页每页 24 部；站点每页条数可能不同（missav 搜索每页 12 条），页脚按 `ceil(各源站点页数 × 首页条数 / 24)` 估算聚合总页数，不能把站点 400 页直接显示成 400 个聚合页。前一页出现过的作品不会在下一页重复；真实数量仍以每页渲染出的卡片为准。预告源作为单源首页推荐流时同样按这个折算，`javtrailers` 首页显示 `其他 · 第 1 / 21315 页`，不是 22,241 页。
- 发现页作品区高度必须按列数显式计算（`_fit_work_flow()`，卡片高约 245），不能依赖 `FlowLayout.heightForWidth` 在真实卡片 `sizeHint` 下的返回值，否则只会渲染第一行。
- 作品卡 `PosterCard` 必须是 `QAbstractButton`：`setText`/`setAccessibleName` 用作品名，AX 角色才是带名称的 Button；封面、标题、副标题全部 `WA_TransparentForMouseEvents`，整卡任意位置单击都发 `activated`。不要退回 `QFrame + QLabel`，否则 QLabel 会抢走点击、AX 里也不是 Button。Tab 聚焦后 Enter 由 `keyPressEvent` 显式触发 `click()`。
- 跨语言内容默认走 Android/OverTranslate 同款 Google 标准免密钥通道（`translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=zh-CN`）：卡片标题显示 `CatalogItem.display_title`，详情/播放页标题、简介、标签显示 `TitleDetail.display_title/display_desc/display_tags`。译文只写 `title_zh/desc_zh/tags_zh`，原文 `title/desc/tags` 保持不变，搜索、去重、换源匹配和复制链接仍用原文；tooltip 给译文 + 原文。翻译失败或限流只回退原文，不把网络错误显示成详情加载失败。`juhe/translate.py` 批量按行翻译，缓存落 `juhe_translations.json`（运行时文件，已 gitignore），不为每张卡单独发请求；「其他」首页 24 条标题通常 2 个请求完成，第二次起走缓存。

## 预告 / 视频简介（附属资产）

- 预告不是第二部作品。`CatalogItem` / `TitleDetail` 用 `asset_role=feature|preview` 区分；`PreviewAsset` 只挂在正片上，`episode_no=null`，不占集号。只有两条都是正片、只是 URL/版本不同，才继续各出一张卡；角色无法判断时不自动合并，先各出一张并标“未知角色”。
- 预告源要先于正片卡预取（`_WorkStream._prime_previews()`）：预告源（`asset_role=preview`）首页先收进待吸附池，再发正片卡；这样第 1 页、后续页都按番号吸附，不会出现预告先占一张、正片另占一张。待吸附池按番号可存多个预告源素材，`_attach_preview()` 只挂资产，不把预告算进 `variants`/“N 源”。只有当该分类最后一个源就是预告源、走 `feed_source` 时，预告才直出为「仅预告」卡；普通聚合流仍不占卡。
- 已在 `juhe/sites/modules/javtrailers.py` 接入 `javtrailers.com`：它是上一片源的公开预告，页面标题带番号（如 `SNOS-377`）。新版站点把播放器改成 Nuxt 客户端挂载，首屏 HTML 不再有 m3u8，视频信息在 `<script id="__NUXT_DATA__">` 里：主视频对象同时带 `contentId`/`dvdId` 与 `trailer`/`trailerG`，值是 devalue 数组下标，必须先解引用；用详情 URL 的 slug 匹配 `contentId`，只认本作，不能把相关推荐或广告的 mp4 当预告。`trailerG` 通常就是 `media.javtrailers.com/.../*vrlite.mp4`，`trailer` 是 `cc3001.dmm.co.jp` 备用直链；优先 media 域名，`PlaySpec.kind="direct"`。旧版 `freepv/.../playlist.m3u8` 仍保留为第一优先级，找到时继续落到清晰度子列表。站点详情页的正片时长只是元数据，旧版预告真实时长从子列表 `#EXTINF` 求和；直链 mp4 不在解析阶段猜时长。`discover(page)` 必须真请求 `/videos?page=N`，页数从分页条 `Go to last page` 读取（当前 22,241 页），不能固定第 1 页。真实样本 `URVRSP-674`（`/video/urvrsp00674`）官网可播，预告 2:18.69、1920×960、H.264/AAC，不能再用“VR/8K 没有预告”当固定预期。
- 跨源吸附按番号：`product_code()` 只认“字母数字前缀-数字”的明确形态，并规范掉 `1DLDSS-670` 的前导数字；`_WorkStream` 先挂起预告，正片卡出现后吸附，不能反过来让预告先占一张卡。搜索页只接受与查询番号完全相同的预告，站点带回的同系列其它番号不能变成一排“仅预告”卡。
- 发现卡默认只出一张主卡：有预告时左上角 `预告` 角标；没有正片、只有预告时副标题 `仅预告 · 正片 H:MM:SS`，详情明确“暂无正片”，不承诺全集下载。有预告竖版海报（`ps.w360.webp`）时卡片/详情封面优先用它，`cover_source_id` 指向预告源，封面请求必须走预告源会话；没有才回退正片封面（常见 16:9 横图）。卡片标题固定最多两行，第二行超宽时由 `fit_two_lines()` 在行尾省略，不能靠 QLabel 自动换行溢出到第三行；完整标题保留在 tooltip/copyText。
- 滚动条是深色槽 + 浅色滑块：`QScrollBar` 轨道 `#333c4d`、handle 用 `C['text']`，并且必须显式给 `add-page/sub-page` 上色；只写 `QScrollBar { background: transparent; }` 时 Qt 会用 palette 的白色填槽，出现白底滚动条。
- 预告目录里并非每条都有公开预告，但判定必须走完两条路：先旧版 HLS free preview，再新版 `__NUXT_DATA__.trailer/trailerG` 直链；两条都为空才允许返回 `previews=[]`、`preview_only=True`。此时详情页按钮显示「暂无公开预告」并禁用，正文明确“该作品没有公开预告，可返回换一部”。只有网络/HTTP/解析改版才走错误出口，不能拿“页面里没有 m3u8”直接判无预告。
- 详情页：正片主按钮仍是「播放」；预告作为次级入口 `▶ 预告 01:59`，与播放、继续观看、全选/清空/下载选中同排，预告紧跟在播放后面，不再单独占一行。点击后进入播放页的预告模式，顶部显示 `预告 · 来自 <源>`，提供「播放正片」切回。预告不自动播放，返回详情保留滚动位置。
- 详情页加载态与内容区同层（`QStackedWidget`），「正在汇总片源与画质…」在内容区垂直水平居中，不贴底；成功后切回滚动内容，失败文案也居中显示。
- 播放页：`PlayerPage.play_preview()` 构造单集 `role=preview` 的临时详情；`_preview_mode` 下隐藏选集、不读/不写正片进度、不进入“继续观看”，缓存键追加 `|preview`，与正片完全隔离。
- 下载/追更：预告不进入批量下载与追更；用户手动下载时命名 `<正片名>-预告`，不占集号。文字简介与视频预告走同一 `previews` 入口，但文字简介只显示文字、不建播放资产。

## 发现页分页与错误出口

- 分页语义分开：`CatalogPage.total` 是当前页条目数，`CatalogPage.total_count` 是站点声明的全站/搜索结果总数，`total_actual` 在缺失时回退当前页。发现页必须用 `total_actual` 汇总，不能拿当前页条数当总数；新适配器要在 `discover()`/`search()` 回填真实总数。
- 搜索输入变化先把页码重置为 1，页码标签直接显示目标页并保留已知总页数（`分类 · 第 N / M 页`）；加载时保留总页数、显示普通 `正在加载…`，只禁用分页按钮。首次成功加载后在后台补齐「全部/短剧/其他」三个分类的总页数，切 tab 时沿用已知 M，避免先显示 `1/1` 再跳。
- 分页栏固定包含「首页 / 上一页 / 第 N / M 页 / 下一页 / 尾页 / 页码输入 / 跳转」；页码输入范围跟随当前分类总页数，回车或点「跳转」都走同一越界校验。当前页作品数量「本页 N 部」只在页头显示，不再塞进底部分页文案。
- 尾页和自定义深页统一走 `_WorkStream.jump_page()`：按「目标页 / 总页数」比例并发取各片源对应页，首尾严格对齐（尾页就是各源最后一页）；页面仍显示普通 `分类 · 第 N / M 页`，加载文案也是 `正在加载…`，上一页/下一页/页码框/跳转全部可用，不再有「各片源末页」特殊视图。
- 相邻页仍走连续流 `get_page()`；只有跨多页跳转/尾页才直达。直达页会继承已顺序看过的作品并跨跳页去重；某源忽略深页码、反复返回同一批内容时自动跳过并标识到头，不再把重复内容算成新页。直达页每源 25 秒超时，失败会显式报错并恢复分页按钮，不无限 loading。
- 每个作品流有独立 `_page_lock`，`CatalogService` 不再用全局 `_agg_lock` 包住整次 `get_page`；切分类/切排序时旧请求由 `threading.Event` 取消，并在页边界抛 `CatalogCancelled`，回调按 `_req_seq` 丢弃。连续流的深页仍有 45 秒预算，超时抛 `CatalogScanTooSlow`。
- 同一源同一详情 URL 在推荐流里重复出现（常见是标题略有差异）时，只出一张卡并继续取下一部补满 24 张，不能让页头报 24 部、实际只渲染 23 张；页头数量始终以实际渲染卡片数为准。
- 片源错误统一走 `juhe/errors.py` 的 `humanize_error()`：文案只从 `errorClass`（network/http/parse/dependency）派生，并按“网络 / 权限 / 站点改版 / 本机组件”给不同下一步动作（`http` 内再分 401/403、429、5xx；本地目录权限与磁盘满单独覆盖），不再维护 tls/timeout/auth 旧分类；技术原文只进 `detail`，默认折叠。发现页错误卡片按钮固定为「重试 / 跳过该源 / 详情 / 日志」；跳过只对本次运行生效，排序/搜索/刷新后清空。generic 适配器的 `discover` 现在把 `one_source()` 的 `error` 上抛为片源错误，不再把 403/解析失败算成“可用但 0 部作品”；无真实分页证据的源不显示“下一页”。
- 不允许把 `HTTPConnectionPool(...)`、`SSLError(...)`、堆栈或异常类型直接当正文显示；技术原文只能出现在可展开的详情里。
- 错误出口必须同时给「人话标题 + 处置建议 + 技术原文 + 本机日志路径」：发现页错误卡、播放器 `PlayerNotice`、下载页失败横幅共用 `juhe/ui/error_view.py`；下载页横幅按钮「详情 / 日志」打开 `ErrorDialog`，播放器按钮为「详情 / 日志」（展开后含 `file:///` 链接）。日志文件在 `<JUHE_DATA_DIR>\juhe_app.log`，2MB 轮转，写入前会脱敏 `token/sign/cookie/session` 等查询参数。
- 下载页失败任务顶部必须有失败摘要横幅（任务名 · 人话标题、处置建议、`详情 / 日志` 按钮），状态列只显示人话标题，完整路径与技术原文走 tooltip/对话框，不能只给被截断的单元格。

## 复制链接

- 全站文案可选中复制；所有“复制链接”必须给浏览器可打开的公开 URL，不能暴露适配器内部 scheme（如 `yeguo://`）、接口地址或纯剧集 ID。
- 详情页复制按钮按当前上下文取链接：有选中集优先本集，否则当前季，最后才是作品详情页；季标签、集按钮、卡片和片源表格都支持右键复制链接。
- 播放页顶部链环按钮复制当前正在播放的集；换源 fallback 后也要更新为切换后来源的集链接。
- `Season.url` 存季的公开页；`Episode.url` 存集的公开播放页，内部 ID 只放 `episode_id`，不要拿 `url` 当内部主键。
- 野果（yeguo）的公开链接规则：详情 `https://yeguodj.com/drama/detail/{作品id}/`；第 1 集 `https://yeguodj.com/drama/video/{作品id}/`；第 N（N>1）集 `https://yeguodj.com/drama/video/{作品id}/ep-{N}/`。`resolve()` 从公开 URL 反解作品 id，仍使用 `episode_id` 调播放接口。

## 播放进度与继续观看

- 内容身份统一由 `juhe/content.py` 的 `ContentStore` 管理，库是 `juhe_content.db`（SQLite，已加入 `.gitignore`）：`work / season / episode / alias / source_ref` 五张表。跨源、别名、下载文件名都先落到同一个 `work_id`，不要再靠标题字符串当主键。
- `normalize_title()` 做 NFKC 后只保留汉字/字母/数字并转小写；它只用于生成 key 和候选，不是最终身份。标题别名必须写 `alias` 表并带 `source_id/source_url/confidence`。
- 进度存在 `juhe_history.db`（SQLite，已加入 `.gitignore`），数据层在 `juhe/history.py`。`progress` 同时保留旧 `key` 兼容列，并新增 `work_id/season_id/episode_id`；新记录 key 是 `w<work>|s<season>|e<episode>`。
- 旧库启动时自动迁移：按旧标题/季/集建图谱、补 `work_id`、把 key 改成新格式；同一集若已有新记录，保留 `updated_at` 更新的那条。迁移失败不能丢旧记录，不能把异常吞成空进度。
- 播放器每 5 秒、暂停、切集、换线路、返回、关闭和播完时落盘；`EndOfMedia` 用 duration 明确写完成，避免部分后端把 position 归零。
- 进度 ≥95% 记为看完，不进入“继续观看”；小于 3 秒的记录也不展示。
- “继续观看”按 `work_id` 去重，同一部剧只取最近一条未看完记录；详情页的“上次看到”也优先未看完记录，而不是最新一条已看完记录。
- 续播必须在 `LoadedMedia`/首帧之后 seek：只靠 `durationChanged` 时 QMediaPlayer 可能忽略 setPosition。`Home/End/进度条/±10s` 手动跳转要清空 `_pending_seek`，防止旧续播位置把用户跳回去。
- 历史记录独立成页：发现页顶部“历史记录”按钮与排序、搜索同一行；发现页首屏不再放“继续观看”。历史页用 `HistoryStore.recent(60)` 渲染 `ContinueCard`，卡片点击发 `DiscoverPage.resumeItem(source_id, detail_url, episode_index, position_ms)`；主窗口加载详情后 `play_series(..., resume_ms=...)`。历史卡片固定 336×118，按列数显式算高。
- 详情页集按钮用 `watched`/`inprogress` 属性标记：看完的弱化，未看完的描边；顶部“继续观看”按钮跳到该集。
- 卡片内文字仍可拖选复制；单击文字（没有拖选）必须等同于点整张卡。

## 播放器帧预览（4.5.0）

- 进度条 `SeekBar` 通过 `hoverAt(value, x)` / `hoverEnded()` 把鼠标时间点交给 `PlayerPage`；拖动时也发 `hoverAt`，离开进度条的 `leaveEvent` 只有非拖动状态才收起预览，避免拖动中被误收。
- 预览帧由独立 `QMediaPlayer` + `QVideoSink` 解码，不接管主播放器、不设音频输出；正片首帧后延迟 260ms 预热。鼠标移动先 90ms 防抖，再 seek 到目标时间；`LoadedMedia` 前记录目标，加载完成后 seek，冷启动的第 0 秒帧按 `|position - target| > 1500ms` 丢弃。
- 预览卡 `SeekPreview` 是 `WA_TransparentForMouseEvents` 的独立子控件，放在 `stage` 上层、进度条上方 2px；横屏预览最大 240×135、竖屏最大 112×200，按实际帧宽高比缩放，不绘制方向角标，左下角显示 `MM:SS`。正片画布仍按原片比例居中留黑，横竖屏都不拉伸。
- 预览只是辅助能力：解码失败/超时 6 秒显示「预览不可用」，不弹正片错误、不写播放进度、不阻塞切集换源；`_prepare_new_media()` / `stop()` / 页面隐藏时停止预览解码器并清空帧。
- 新增 `tests/test_player_preview.py`：覆盖横竖屏尺寸、方向判定、`SeekBar` hover/leave/拖动信号、`LoadedMedia`/`BufferedMedia`/`InvalidMedia` 状态机。真机验证必须同时看横向与纵向样例，不能只测横屏。

## 播放解析与预加载

- 解析缓存统一用 `juhe/playback.py` 的 `ResolveCache`：键必须包含片源、作品详情页、集序号、线路和集地址，TTL 默认 15 分钟，内存 LRU 最多 32 条，不落盘。
- 播到当前集 85% 时后台预解析下一集，命中缓存后 `_load()` 直接播放，不必等网络；预解析失败保持静默，不能打断当前集。
- 同一片源的 `CatalogService.resolve()` 必须串行（按 source_id 加锁），因为部分适配器共用 `requests.Session`，预解析和手动切集并发会破坏登录态。
- 播放出错时先丢弃当前集缓存（签名地址可能过期），只显示一个 `PlayerNotice` 人话卡片：技术原文折叠，提供「重新解析」、当前 `spec.lines` 的真实线路按钮，以及异步找到的同剧片源「换到 X」；不要同时显示中央播放图标、旧提示和错误文字。找到同剧源后按“上次成功源优先、集数降序”排序，最多展示 4 个；成功出首帧后用 `normalize_title()` 记到 `juhe_playback.json`。换作品、直链播放时必须清空解析缓存和预解析标记，缓存键不能跨作品串用。
- HLS 缓存进度必须来自真实分片缓存：暂停时预取继续推进；切集/换线路会重建 `_HlsState`，新会话命中旧分片缓存时必须把命中位补标回当前状态，切回同一集缓存进度不能归零。缓存淘汰要同步撤回区间；HLS 时长未知时不得把整条进度条画成已缓存。
- 新源若返回 HLS 主列表（master playlist，含 `#EXT-X-STREAM-INF`），播放 `PlaySpec.url` 必须落到一条真实子列表（如 `1280x720/video.m3u8`），不能把主列表直接交给播放器当缓存键：主列表没有分片，预取状态挂在子列表上，进度条会永远显示 0；同时避免 FFmpeg 为每个清晰度各起一路预取。缓存层仍保留主列表到子列表的 alias 兜底，但新适配器优先返回子列表。
- 换源真机验收样例：野果与柚子都有《爱情公寓》；把野果当前集 `episode_id` 置 0 做故障注入，卡片出现「换到 柚子短剧」，点击后真实播放柚子第 1 集并出画。截图在 `_probe/alt_source_error.png`、`_probe/alt_source_playing.png`。不要为了测试改用户片库或成片文件。

## 跨源同剧

- 详情页不再把同剧片源渲染成卡片或列表。打开时先用 `ContentStore.bind_detail()` 把当前详情挂到 `work_id`，预加载 `CatalogItem.variants` 里的全部源，再按 `match_title`/别名/0.94 以上近似候选在后台补齐全片源；拉取目标详情后 `bind_detail(..., work_id, confidence)` 记录别名和来源，最多 8 个源。所有源只参与集数与画质决策，不出现在详情页 UI。
- 详情页集数以全部已知源的最大值为准（`pick_primary()`）：集数多的源做展示源，集数相同再比画质，保证一进详情就是“共 N 集”，不会先显示 2 集、切源后才变 3 集。页面不提供切源入口，避免同一部剧按源重复出现。
- 作品级聚合要区分“跨源同剧”和“同源不同版本”：跨源同剧按 `work_id`/规范标题合并成一张卡；同一片源里标题相同但 URL 不同的条目（例如正片与無修正剪辑、2:12:18 与 2:13:46）是不同版本，必须各出一张卡，不能为了“一剧一卡”把两版合成一张。`_WorkStream._key` 用 `(source_id, url)` 维护同源版本索引，跨源仍落到同一 base key。
- 播放和下载都按“集”选源（`pick_episode_source()`）：在确实包含该季/该集的源里，优先未锁定、画质最高；画质相同再选集数多的。某集只存在于低画质源时自动回退到有该集的源，所以“详情显示最大集数”和“默认最高清晰度”可以同时成立。
- 画质优先用 `CatalogService.resolve()` 返回的 `PlaySpec.quality`（`1080P`、`1080x1920`、`4K` 等按短边像素比较），`PlaySpec.quality` 为空时退回详情 `meta` 里的分辨率标记，仍未知按 0 处理，不假装知道清晰度。按 `(normalize_title, source_id)` 缓存，避免每集重复解析。
- 下载选中多集时用 `group_by_source()` 按最终源分组，再按 `source_id` 分别发 `downloadEpisodes`；每一集走它自己的最高画质源，但仍然是“点下载立即入队，解析在线程内完成”。
- 换源只保留在播放页：详情页用 `_rebuild_variants()` 把全部已加载源重建为 `CatalogItem` 交给播放器，播放页顶部源下拉可手动换源并保持进度。详情页不再有 `prefer=(season_no, episode_no)` 的切源路径。
- 标题别名按来源记录，标点/全半角/“第二季”等差异可归并；近似候选只用于同一部剧的确认，不能把 0.8 左右的相似标题直接合并。需要合并/拆分时调用 `ContentStore.merge_works()`，并按 work_id 迁移 `progress`。
- 结果按 `work_id` 缓存在 `_same_cache`，`_same_gen` 丢弃过期回调；片源启停/增删必须调 `DetailPage.invalidate_same_cache()`。缓存命中时也要在后台补一次画质探测。
- 部分适配器的 `TitleDetail.source_id` 为空，搜索结果的 `src.id/src.name` 必须回填后再放进 `_known`，否则播放/下载会传空 id。
- 详情页不再显示同剧源卡片，因此也不存在“卡片文字拖选复制/单击切换”的交互；复制链接仍按当前选中集 → 当前季 → 作品详情页的优先级取公开 URL。

## 片库剧集化与追更管家联动

- `juhe.library.scan_series(out_dir, updater_dir, content=None)` 把追更管家 `watchlist.json` 里的成片和本地下载目录合并成“一部剧一行”，按 `work_id + season` 聚合，不再按标题字符串。
- 追更管家目录优先用 `JUHE_UPDATER_DIR` 覆盖；未设置时依次找 `%USERPROFILE%\Doubao\chats\*\视频追更管家`、`D:\tools\video-updater`（后者只是开发机默认值）。只读 `watchlist.json`、`check_cache.json`，绝不写对方目录。
- 本地最新集：追更管家条目用 `have_upto`；普通下载文件按文件名解析集数；`剧名-1-20` 这种区间文件要取结束集 20。
- 源最新集取 `check_cache` 的 `latest`；`latest_source > latest_local` 显示“落后 N 集”，不要拿 `have_upto` 当源最新。`latest_local > latest_source` 必须显示“本地领先 N 集”，不能显示“已最新”；只有本地 1..N 连续且源集数不少于本地时才显示“已最新”，同集数但有缺口显示“缺集”。状态列点击“本地领先”播放本地最新；点击“缺集/落后/已最新”打开剧集总览。
- 片库页表格 8 列：作品/季/本地最新/源最新/文件大小/来源/更新时间/状态；支持搜索、状态筛选、双击播放；不再有“操作”列，`打开所在文件夹`只在每行右键菜单里，右键按鼠标所在行生效。
- 剧集总览（`juhe/ui/library_episodes.py`）：选中一行后点工具栏“剧集总览”或右键同名菜单，按 `max(latest_local, latest_source)` 展示 1..N 集网格；已有集高亮、点击即播（成片覆盖的集会播同一成片），缺集为红色虚线方块并在底部列出集号区间。数据口径在 `juhe.library.episode_inventory()`，不要另写一套集号解析。
- 从片库打开的本地视频，播放器“返回”回到片库列表（不是上一次在线详情页）；从详情页或发现页起的播放仍回各自来源页。
- 追更管家成片禁止从片库直接删除；只允许删 `origin=下载` 的本地文件。片库刷新每 15 秒一次，不要 6 秒全盘扫。

## 片库健康与内容护照

- 数据层在 `juhe/library_health.py`：`probe_file()` 用 ffprobe 读文件头（必须带 `CREATE_NO_WINDOW`，不弹黑框）；`HealthCache` 按“路径 + mtime_ns + size”缓存，落 `juhe_library_health.json`；`inspect_row()` 只读检查一行；`scan_library_health()` 4 线程体检整库并汇总 `error/warn/info`。
- 检查项：文件缺失、无法读取、无时长、无视频流、无音轨、低分辨率、文件名标称高清但实际不够、低码率、文件名集数与片库记录不一致、同剧时长异常、同集重复/多版本、本地集数不连续。区间文件（如 `剧名-1-20`）的集数以结束集为准。
- UI 在 `juhe/ui/library_health.py`：`LibraryHealthDialog` 是整库健康中心（摘要、级别筛选、问题表、双击或「定位文件」在资源管理器中选中具体文件、打开所在文件夹、复制路径、导出当前筛选的 CSV/JSON 清单、重新体检）；`PassportDialog` 是单部剧内容护照（逐文件集数/角色/分辨率/时长/码率/大小/路径，双击或「定位文件」选中文件）。
- 片库页头部常驻可点击的 `健康：N 项待处理 / 正常 →`，工具栏有“片库健康”，选中行右键有“内容护照”。健康摘要只读最近一次报告，不因刷新页面自动全量体检。
- 健康中心只读，不得修改/删除媒体；首次体检可能较慢，必须显示“正在体检”并禁用重新体检按钮。报告 JSON 可含完整路径和标题，只本地使用，不写入诊断导出或上传。导出清单只写用户选择的 CSV（UTF-8 BOM）/JSON 文件，导出的是当前筛选的问题项，不自动上传。

## 运行 GUI

- 只通过已有入口启动：任务栏固定快捷方式或桌面 `聚合影库.lnk`。不要重建、改名、移动快捷方式，也不要改入口参数。
- 进程 AUMID 必须是 `JuheMovie.Native.Qt`，图标固定为仓库根目录的 `juhe.ico`（开发机默认 `D:\tools\youzi-dl\juhe.ico`，换目录时随仓库走）；改程序不能改变任务栏固定图标。
- GUI 进程：`pythonw.exe <仓库根目录>\juhe_app.py`，工作目录为仓库根目录（开发机默认 `D:\tools\youzi-dl`，可在任意克隆目录运行）。
- 关闭/重启时只终止窗口标题为“聚合影库”的 `pythonw`，不要误杀其他 Python 程序。
- 版本号只在 `juhe/version.py` 改；窗口、设置页、诊断和构建脚本共用这一处。

## 打包与发布

- 运行时依赖固定在 `requirements.txt`；构建依赖在 `requirements-dev.txt`（PyInstaller 6.22.3）。
- 目录版用 `juhe.spec`（one-dir，窗口程序，图标 `juhe.ico`，数据文件 `juhe/sites/specs`）；单文件版用 `juhe_onefile.spec`（onefile，下载后双击即用，首次启动解包到临时目录，数据仍写 exe 同目录）。
- 构建命令：`pwsh -File scripts\build.ps1`；它会先跑 compileall + unittest，再打目录版并执行 `聚合影库.exe --self-test`，再打单文件版并在临时目录执行 `juhe-movie.exe --self-test`，最后产出：
  - `release\juhe-movie-<version>-win64.exe` + `.exe.sha256`
  - `release\juhe-movie-<version>-win64.zip` + `.zip.sha256`
- Release 资产名用 ASCII，避免 GitHub 清洗中文文件名；`.github/workflows/release.yml` 会上传 exe、zip 和两类 `.sha256`。
- 冻结后 `juhe/config.py` 的 `APP_DIR` 是 PyInstaller 解包目录（只读资源），`DATA_DIR` 是 exe 所在目录（设置/历史/内容库/下载队列都写这里）；不要把数据写进 `_MEIPASS`。单文件版也一样。
- `juhe_app.py --self-test` 必须保持无 GUI：校验 PySide6/requests/pycryptodome、核心模块、片源适配器、数据目录可写。
- GitHub Actions：`.github/workflows/ci.yml` 每次推送跑编译+测试+self-test；`.github/workflows/release.yml` 在 `v*` 标签构建并上传 Release 资产。

## 干净环境与分发自检

新机器或临时目录必须能只靠 README 跑起来，禁止依赖开发目录、已装依赖或旧缓存：

```powershell
git clone https://github.com/AsherHuangDong/juhe-movie.git
Set-Location .\juhe-movie
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe juhe_app.py --version
.\.venv\Scripts\python.exe juhe_app.py --self-test
.\.venv\Scripts\pythonw.exe juhe_app.py
```

- 干净克隆验证要使用新的空目录和独立 venv，不要复用开发目录（默认 `D:\tools\youzi-dl`，可换成任意克隆目录）的 `__pycache__`、数据库或 `.venv`。
- Release 单文件版验收至少做三层：下载后核对 `.sha256`；在空目录运行 `juhe-movie-<version>-win64.exe --self-test`；再双击启动确认窗口出现。
- README 必须写清 A（Release exe 双击）、B（clone + venv + pip 启动）、C（`scripts\build.ps1` 打包）、下载校验命令、数据目录、常见问题和许可。
- 静态门禁：`python scripts\static_gate.py`，检查运行时代码可编译、`subprocess` 带无窗口参数、没有本机绝对路径、Git 不跟踪 exe/zip/db/构建目录。
- 发布前跑全量：`python -m unittest discover -s tests -v`、`python scripts\static_gate.py`、`python juhe_app.py --self-test`，再构建并核对 exe/zip 的 SHA256。

## 修改项目时

先读 `references/project.md` 的分层、下载队列、播放器和 UI 硬约束。改完必须：

1. `py_compile` 改动的 Python 文件；
2. 用本地 HLS/直链样例或 `_probe/test_download_new.py` 回归下载、命名、进度、并发和重试；
3. 需要真实资源时只用临时输出目录测试，完成后删除输出；不要在回复中输出成人向标题、封面或画面；
4. 重启 GUI 并确认窗口标题存在；不要因为改代码而修改入口快捷方式。
