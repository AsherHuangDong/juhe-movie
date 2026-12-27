# 声明式片源（specs/）

把一个 JSON 放进本目录，重启客户端就会自动多出一个片源；不需要改 `catalog`、`ui` 或 `config`。

## 最小步骤

1. 复制 `_example.json` 为 `<站点id>.json`（文件名不要以 `_` 开头，否则不会加载）。
2. 改 `id / name / base / kind`；`kind` 一般与 `id` 相同。
3. 填 `discover / search / detail / resolve` 四段的接口地址与字段路径。
4. 接口返回 JSON 时，字段路径用点号：`data.list`、`data.0.name`。
5. 接口整体加密时加 `crypto`；封面也加密时 `"cover_crypto": true`。
6. 重启客户端 → 「片源」页出现该源（`Settings.load_sources()` 会自动合并 spec）。

## 路径速查

| 字段 | 含义 | 可用占位符 |
| --- | --- | --- |
| `discover.url` | 目录接口 | `{page}` `{sort}` `{base}` |
| `search.url` | 搜索接口 | `{q}` `{page}` `{base}`（`{q}` 自动 URL 编码） |
| `detail.url` | 详情接口 | `{id}` `{url}` `{base}` |
| `detail.id_pattern` | 从详情页 URL 抠 id 的正则，第 1 组作为 `{id}` | |
| `resolve.url` | 播放接口 | `{id}` `{url}` `{base}` |
| `*.items` / `*.pages` / `*.playlist` | 响应里的点路径 | |
| `detail.map` | 把站点字段映射为 `index/name/url/locked` | |

## 不适合 spec 的站点

- 页面是 HTML，需要正则/选择器：用 `modules/template.py`；
- 需要登录、Cookie、动态签名、验证码：用模块方式，自己管会话；
- 接口是 protobuf / 多层二进制：用模块方式。
