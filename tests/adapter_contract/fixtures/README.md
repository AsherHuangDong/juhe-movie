# 脱敏故障样本（离线回放）

本目录存放体检环节的故障样本，供 `scripts/adapter_contract.py --replay`
离线回放使用；**不联网、不含真实站点凭证**。

## 样本格式

每个 `*.json` 一条样本：

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 样本结构版本号 |
| `id` | 样本唯一标识（与文件名一致） |
| `source_id` | 占位片源 id，统一用 `sample-placeholder` |
| `stage` | 故障发生的体检环节：homepage / search / cover / detail / resolve / download |
| `exception_type` | 重建异常用的类型名（ConnectionError / Timeout / SSLError / HTTPError / KeyError / JSONDecodeError / ModuleNotFoundError / ValueError / RuntimeError） |
| `error` | 脱敏后的异常消息（异常类型名 + 消息文本） |
| `url` | 占位 URL，只保留 scheme + host + path，不带查询串 |
| `expected.errorClass` | 期望分类：`network` / `http` / `parse` / `dependency` |
| `redaction` | 本条样本做过的脱敏说明 |

## 脱敏规则

- 域名一律替换为 RFC 2606 占位域 `example.invalid`；
- 查询参数整体不写进样本（token / sign / signature / cookie / session / sid / uid 等键一律不落盘）；
- 不保存请求头、Cookie、会话标识、防盗链签名；
- 异常消息只保留能判定分类的最小文本。

## 回放

```powershell
py -3.12 scripts\adapter_contract.py --replay
```

退出码 0 = 全部样本分类与期望一致；2 = 有样本分类不符。
分类口径见 `docs/evidence-schema.md`。
