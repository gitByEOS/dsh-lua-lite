# D-CL-007 额外 TLS 信任证书

## 背景与目标

| 字段 | 说明 |
|---|---|
| 要解决的问题 | 自签 HTTPS 网关需要额外 CA。模型客户端 `trust_env=False`，进程里的 `SSL_CERT_FILE` 进不了 httpx |
| 业务/技术背景 | 上游用进程启动时的 `NODE_EXTRA_CA_CERTS` 追加信任。本仓库客户端关闭环境信任，避免代理和证书环境改写请求 |
| 目标边界 | 只追加一张额外 CA 文件。不替换默认信任库，不把 TLS 做成 Lua 插件，不放开局域网 HTTP |

## 关联功能

[命令行](../features/cli.md)

聊天页、终端和工作台走同一宿主读取，见各模块功能清单。

## 架构设计

### 用法与接口

```sh
export DSH_TLS_TRUST=/path/to/extra-ca.pem
dsh-lua run --workspace /path/to/workspace -- '你好'
dsh-lua-web --workspace /path/to/workspace --tls-trust /path/to/extra-ca.pem
```

`DSH_TLS_TRUST` 与 `--tls-trust` 的值是额外 CA 文件路径。参数覆盖环境。省略时仍用系统默认信任。

### 核心思路

**在默认信任库上追加，而不是换成这一份文件。** 宿主用 `ssl.create_default_context()`，再 `load_verify_locations` 载入额外 CA。httpx 的 `verify` 拿到这个上下文。`/api/show` 与 `/api/tags` 的 `urlopen` 用同一上下文。`trust_env` 仍为假，不读 `SSL_CERT_FILE`。

TLS 是 Python 宿主的平台原语。Lua `llm` 只调用 `turn.model_open`，不持有证书。

### 分层与组件

```text
DSH_TLS_TRUST / --tls-trust
        │
        ▼
宿主 tls_verify → 默认 CA + 额外 CA
        ├─ CLI / TUI / 聊天页 httpx 模型请求
        ├─ 聊天页 /api/show
        └─ 工作台与 TUI /api/tags
```

### 关键设计点

| 设计点 | 是什么 | 为什么这么定 |
|---|---|---|
| 追加而不是替换 | 默认公共 CA 仍在 | 只信自签文件会让公网 HTTPS 失败 |
| 显式配置 | 不读 `SSL_CERT_FILE` | 客户端保持 `trust_env=False` |
| 启动时校验 | 路径不是可读普通文件，或证书装不进去，以 `invalid_tls_trust` 拒绝 | 避免发请求后才发现证书无效 |
| 参数覆盖环境 | `--tls-trust` 优先于 `DSH_TLS_TRUST` | 与 `--model` 覆盖 `MODEL` 同一规则 |

## 被排除方案

| 方案 | 排除原因 |
|---|---|
| 打开 `trust_env`，靠 `SSL_CERT_FILE` | 会同时放开代理环境，且要合成整份 CA 包才能保住公网证书 |
| 把额外 CA 文件直接当作 `verify=` | 替换默认库，公网 HTTPS 不再被信任 |
| Lua 插件持有证书 | TLS 发生在宿主 HTTP 客户端，插件碰不到 |
| 放开局域网 HTTP | 现行端点规则只允许回环 HTTP 或任意 HTTPS |

## 不变量与约束

| 类型 | 内容 |
|---|---|
| 不变量 | 省略配置时行为与现在相同；额外 CA 不替换默认信任库 |
| 约束 | 值必须是存在的普通文件；不接受目录、缺失路径或无法解析的证书 |
| 边界条件 | 只读历史查询不访问网关，不要求该配置。`trust_env` 保持假 |

## 变更记录

| 日期 | 修改原因 | 最终决策 |
|---|---|---|
| 2026-12-23 | 自签 HTTPS 网关无法被模型客户端信任 | 宿主配置追加额外 CA，不做成插件 |
