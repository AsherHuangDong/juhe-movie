# 体检证据规范（Evidence Schema）

本文件约束片源适配器契约体检（`scripts/adapter_contract.py`、`juhe/health.py`、
`juhe/evidence.py`）落盘的机器可读证据：环节状态、错误分类、运行元数据与
JSON Schema。只规定证据形态与分类口径，**不改变片源适配器的抓取链路行为**；
本文档不引入共享运行时，实现以代码为准。

适用产物：

- 在线深检报告：`scripts/contract-reports/contract-<时间戳>.json` / `latest.json`
- 离线注册表体检：`--offline` 标准输出
- 离线样本回放：`--replay` 标准输出，样本位于 `tests/adapter_contract/fixtures/`

---

## 1. 统一状态码映射

### 1.1 环节状态（stage status）

每个体检环节（`homepage / search / cover / detail / resolve / download`）的结果
只能落在三种状态之一：

| 状态 | 判定 | 环节行字段 |
| --- | --- | --- |
| `ok` | 环节执行成功，拿到预期数据 | `ok=true`，`error=""`，`errorClass=""` |
| `skipped` | 该源不具备此能力，或前置环节失败导致未验证 | `ok=true`，`skipped=true`，`note` 说明原因 |
| `failed` | 环节抛错或结果不满足预期 | `ok=false`，`error` 为异常文本，`errorClass` 为四类之一 |

### 1.2 错误分类 `errorClass`（互斥枚举）

失败环节必须落且仅落一个分类，**不允许归为“未知”**。判定优先级固定为
`dependency → network → http → parse → dependency 兜底`，先匹配异常类型，
再匹配消息关键词；任何无法识别的异常一律落 `dependency`：

| `errorClass` | 含义 | 判定口径（可复核） | 典型异常 / 消息特征 |
| --- | --- | --- | --- |
| `network` | 本机到站点连不通：DNS / 连接 / 超时 / 代理 / TLS 握手 | `ConnectionError`、`Timeout`、`SSLError`、`ProxyError`、`NameResolutionError`、`TimeoutError`、`socket.timeout`；或消息含 timeout / connection refused / connection reset / max retries exceeded / could not resolve host / getaddrinfo / EOF while reading / handshake 等 | `requests.exceptions.ConnectionError: Could not resolve host: …`；`[WinError 10054] 远程主机强迫关闭连接` |
| `http` | 请求到达站点，返回非 2xx 状态码 | `requests.exceptions.HTTPError`；或消息含 `HTTP 4xx/5xx`、`status code`、forbidden、unauthorized、too many requests、bad gateway、service unavailable、upstream denied | `接口 HTTP 403：forbidden`；`媒体地址 HTTP 502：bad gateway` |
| `parse` | 页面 / 接口结构对不上：选择器、正则、字段、JSON 解码失败，或内容为空 / 缺字段 | 异常类型为 `KeyError`、`IndexError`、`AttributeError`、`TypeError`、`JSONDecodeError`、`ValueError`，或消息含结构 / 字段 / 为空 / 选集 / 播放地址 / 图片等结构类特征 | `KeyError: 'videoUrl'`；`Expecting value: line 1 column 1` |
| `dependency` | 缺可选第三方库或缺外部工具，不是站点问题；同时是所有无法识别异常的兜底分类 | `ImportError` / `ModuleNotFoundError`；或消息含 no module named / cannot import name / ffmpeg / ffprobe / 可执行文件未找到；其余识别不出的异常一律落这里 | `ModuleNotFoundError: No module named 'Crypto'` |

边界规则：

- 同一异常只命中首个匹配分类；`http` 状态码优先于消息里的连接类关键词。
- 404 / 410 等由站点响应返回的非 2xx 归 `http`；“页面里找不到条目”这类
  解析失败归 `parse`。
- 限流（429）、5xx 网关错误归 `http`；网络层重试耗尽后抛出的连接错误归 `network`。

### 1.3 片源行级状态

| 字段 | 取值 | 说明 |
| --- | --- | --- |
| `ok` | `true / false` | 所有未跳过环节全部成功才为 `true` |
| `partial` | `true / false` | 既有成功环节又有失败环节时为 `true` |
| `stage` | `ok / skipped / contract / probe / 环节名` | 首个失败环节；契约或整体探测失败时为 `contract` / `probe` |
| `errorClass` | 四类之一或空串 | 行级失败分类，与首个失败环节一致；成功行为空串 |

---

## 2. Run metadata 字段

### 2.1 在线深检顶层 payload

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `checked_at` | string | 运行时间，`YYYY-MM-DD HH:MM:SS` |
| `deep` | bool | 是否深检（跑播放解析与下载链路） |
| `rows` | array | 片源行数组，结构见 2.2 |
| `load_errors` | object | 适配器模块导入失败记录（`kind -> 错误文本`）；无失败为 `{}` |
| `errorClass_summary` | object | 报告级四类计数与逐环节失败清单，结构见 2.6 |
| `diff` | object | 可选，与基线比对结果：`regressions / fixed / appeared` |

### 2.2 片源行（row）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `source_id` | string | 片源本地 id |
| `name` | string | 片源显示名 |
| `ok` | bool | 行级是否全部正常 |
| `partial` | bool | 是否部分环节不可用 |
| `stage` | string | 首个失败环节或行级状态 |
| `error` | string | 行级错误摘要（多个失败环节用 `；` 拼接，截断 300 字符） |
| `errorClass` | string | 行级错误分类，枚举见 1.2；成功为空串 |
| `items` | int | 目录条目数 |
| `episodes` | int | 详情选集数 |
| `latency_ms` | int | 整源耗时（毫秒） |
| `checked_at` | number | 探测开始时间戳 |
| `stages` | object | 环节结果字典，键为环节名，值见 2.3 |
| `contract` | object | 适配器能力契约（discover/search/detail/resolve/paging/session 等） |

### 2.3 环节行（stage row）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 环节是否成功 |
| `skipped` | bool | 是否跳过（缺省 `false`） |
| `ms` | int | 环节耗时（毫秒） |
| `error` | string | 异常类型名 + 消息，截断 300 字符；成功为空串 |
| `errorClass` | string | 失败分类枚举见 1.2；成功 / 跳过为空串 |
| `note` | string | 跳过原因（仅 `skipped=true` 时存在） |
| `items` / `episodes` / `bytes` / `kind` | int / string | 环节成功时的可选计数与媒体信息 |

### 2.4 离线回放报告（`--replay`）顶层

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `mode` | string | 固定 `"replay"` |
| `sample_count` | int | 回放样本数 |
| `results` | array | 逐条回放结果，结构见下 |
| `errorClass_distribution` | object | 四类计数键值：`network / http / parse / dependency` |
| `errorClass_summary` | object | 与在线报告同结构的四类计数与失败清单，见 2.6 |
| `ok` | bool | 全部样本分类与期望一致才为 `true` |

回放结果条目：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 样本标识（与 fixtures 文件名一致） |
| `stage` | string | 样本记录的故障环节 |
| `ok` | bool / null | 分类是否与 `expected.errorClass` 一致 |
| `error` | string | 重建后的异常文本 |
| `errorClass` | string | 实际分类（枚举见 1.2） |
| `expected` | string / null | 期望分类 |

### 2.5 离线注册表体检（`--offline`）顶层

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `mode` | string | 固定 `"offline"` |
| `kinds` | int | 已注册适配器种类数 |
| `load_errors` | object | 适配器导入失败记录，同 2.1；导入失败按 `dependency` 计入汇总 |
| `errorClass_summary` | object | 与在线报告同结构；无失败时四类计数全为 0，见 2.6 |

### 2.6 errorClass 汇总（各输出共用）

`errorClass_summary` 是三种输出（在线深检、`--offline`、`--replay`）共用的
同一结构。`counts` 固定含四类键且全为非负整数，`failures` 逐条记录失败落在
哪个片源/样本、哪个环节、属于哪一类；两者条数必须相等。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `counts` | object | 固定键 `network / http / parse / dependency`，值为该类失败环节数 |
| `failures` | array | 失败清单，每项见下表 |
| `failures[].source_id` | string | 在线报告为片源 id；回放报告为样本 id |
| `failures[].source_name` | string | 片源显示名；回放报告为 `离线样本` |
| `failures[].stage` | string | 失败环节名；整体探测失败为 `probe`，导入失败为 `import` |
| `failures[].errorClass` | string | 四类枚举之一 |

---

## 3. Evidence JSON Schema

JSON Schema Draft 2020-12。在线报告、回放报告均可按本文件校验；
`errorClass` 枚举与 1.2 节一致。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://youzi-dl.local/evidence-schema.json",
  "title": "聚合影库体检证据",
  "definitions": {
    "errorClass": {
      "type": "string",
      "enum": ["network", "http", "parse", "dependency"],
      "description": "失败环节的互斥错误分类，不允许为空以外的其它取值"
    },
    "errorClassSummary": {
      "type": "object",
      "required": ["counts", "failures"],
      "properties": {
        "counts": {
          "type": "object",
          "required": ["network", "http", "parse", "dependency"],
          "properties": {
            "network": { "type": "integer", "minimum": 0 },
            "http": { "type": "integer", "minimum": 0 },
            "parse": { "type": "integer", "minimum": 0 },
            "dependency": { "type": "integer", "minimum": 0 }
          }
        },
        "failures": {
          "type": "array",
          "items": {
            "type": "object",
            "required": ["source_id", "source_name", "stage", "errorClass"],
            "properties": {
              "source_id": { "type": "string" },
              "source_name": { "type": "string" },
              "stage": { "type": "string" },
              "errorClass": { "$ref": "#/definitions/errorClass" }
            }
          }
        }
      }
    },
    "stageRow": {
      "type": "object",
      "required": ["ok", "ms", "error", "errorClass"],
      "properties": {
        "ok": { "type": "boolean" },
        "skipped": { "type": "boolean", "default": false },
        "ms": { "type": "integer", "minimum": 0 },
        "error": { "type": "string" },
        "errorClass": {
          "type": "string",
          "enum": ["", "network", "http", "parse", "dependency"]
        },
        "note": { "type": "string" },
        "items": { "type": "integer", "minimum": 0 },
        "episodes": { "type": "integer", "minimum": 0 },
        "bytes": { "type": "integer", "minimum": 0 },
        "kind": { "type": "string" }
      },
      "additionalProperties": true
    },
    "sourceRow": {
      "type": "object",
      "required": ["source_id", "name", "ok", "partial", "stage",
                   "error", "errorClass", "stages", "contract"],
      "properties": {
        "source_id": { "type": "string" },
        "name": { "type": "string" },
        "ok": { "type": "boolean" },
        "partial": { "type": "boolean" },
        "stage": { "type": "string" },
        "error": { "type": "string" },
        "errorClass": {
          "type": "string",
          "enum": ["", "network", "http", "parse", "dependency"]
        },
        "items": { "type": "integer", "minimum": 0 },
        "episodes": { "type": "integer", "minimum": 0 },
        "latency_ms": { "type": "integer", "minimum": 0 },
        "checked_at": { "type": "number" },
        "stages": {
          "type": "object",
          "additionalProperties": { "$ref": "#/definitions/stageRow" }
        },
        "contract": { "type": "object" }
      },
      "additionalProperties": true
    },
    "replayResult": {
      "type": "object",
      "required": ["id", "stage", "ok", "error", "errorClass", "expected"],
      "properties": {
        "id": { "type": "string" },
        "stage": { "type": "string" },
        "ok": { "type": ["boolean", "null"] },
        "error": { "type": "string" },
        "errorClass": { "$ref": "#/definitions/errorClass" },
        "expected": { "type": ["string", "null"], "enum":
          ["network", "http", "parse", "dependency", null] }
      },
      "additionalProperties": true
    }
  },
  "oneOf": [
    {
      "title": "在线深检报告",
      "type": "object",
      "required": ["checked_at", "deep", "rows", "load_errors",
                   "errorClass_summary"],
      "properties": {
        "checked_at": { "type": "string" },
        "deep": { "type": "boolean" },
        "rows": {
          "type": "array",
          "items": { "$ref": "#/definitions/sourceRow" }
        },
        "load_errors": { "type": "object", "additionalProperties": { "type": "string" } },
        "errorClass_summary": { "$ref": "#/definitions/errorClassSummary" },
        "diff": {
          "type": "object",
          "properties": {
            "regressions": { "type": "array", "items": { "type": "object" } },
            "fixed": { "type": "array", "items": { "type": "object" } },
            "appeared": { "type": "array", "items": { "type": "string" } }
          }
        }
      },
      "additionalProperties": true
    },
    {
      "title": "离线回放报告",
      "type": "object",
      "required": ["mode", "sample_count", "results",
                   "errorClass_distribution", "errorClass_summary", "ok"],
      "properties": {
        "mode": { "const": "replay" },
        "sample_count": { "type": "integer", "minimum": 0 },
        "results": {
          "type": "array",
          "items": { "$ref": "#/definitions/replayResult" }
        },
        "errorClass_distribution": {
          "type": "object",
          "required": ["network", "http", "parse", "dependency"],
          "properties": {
            "network": { "type": "integer", "minimum": 0 },
            "http": { "type": "integer", "minimum": 0 },
            "parse": { "type": "integer", "minimum": 0 },
            "dependency": { "type": "integer", "minimum": 0 }
          }
        },
        "errorClass_summary": { "$ref": "#/definitions/errorClassSummary" },
        "ok": { "type": "boolean" }
      },
      "additionalProperties": true
    }
  ]
}
```

## 4. 样本脱敏要求

落盘到 `tests/adapter_contract/fixtures/` 的故障样本必须脱敏，规则见该目录
`README.md`：占位域 `example.invalid`、不写查询串、不保存 Cookie / token /
签名 / 会话标识；测试 `test_offline_replay.py` 会扫描样本原文拦截凭证类键值与
真实站点域名。
