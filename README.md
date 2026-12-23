# DSH Lua

DeepSeek Harness 的 Lua 移植版。Lua 5.4 插件提供轮次、模型和工具，Python 只负责嵌入与平台原语。CLI、TUI 和工作台共用这一套后端，彼此不调用。

设计取舍、交付水位和全部设计目录见[设计索引](docs/designs/index.md)。

## 本地安装与运行

用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 管理 Python 3.12 及以上的环境。同步后激活，就可以直接使用 `python`、`dsh-lua` 和 `dsh-lua-tui`。模型网关须提供 OpenAI Responses SSE。令牌只通过环境注入，不写进命令行。

```sh
uv sync --extra tui
source .venv/bin/activate

export DSH_BASE_URL=http://localhost:11434
export MODEL='gpt-6.1-terra[1m]'
export EFFORT=high
# 在当前环境设置 DSH_API_KEY。网关不需要认证时省略
mkdir -p /tmp/dsh-lua-workspace
dsh-lua run --workspace /tmp/dsh-lua-workspace --format jsonl \
  --permission-mode workspace-write -- '用工具创建一个离线待办网页 todo.html' > run.jsonl
jq 'select(.kind == "result") | .trace' run.jsonl
```

默认权限是 `read-only + ask`。`[1m]` 只声明本地上下文上限。开发安装读取当前源码，改代码不用反复装包；依赖变化再执行 `uv sync`。只跑 CLI 时把 extra 换成 `cli`。浏览器验收再加 `--group e2e`。

四条入口：

```sh
dsh-lua run --workspace "$PWD" -- '你好'
dsh-lua-workbench --workspace "$PWD"
dsh-lua-web --workspace "$PWD"
tools/launch_tui.sh
```

`dsh-lua-web` 打开本机聊天页，默认只读、只听 `127.0.0.1`。`--permission-mode` 可选 `read-only`、`workspace-write`、`danger-full-access`。`workspace-write` 可用 `--extra-writable-dir` 重复点名额外可写目录。`--disable-team-mode` 关闭团队模式，已存开启的会话也关掉。需要局域网访问时加 `--listen 0.0.0.0`。自签 HTTPS 网关把额外 CA 文件交给 `DSH_TLS_TRUST` 或 `--tls-trust`，在默认信任库上追加，不替换。工作台仍用于逐步检查运行与上下文，同样可传 `--extra-writable-dir`、`--disable-team-mode` 和 `--tls-trust`。

`tools/launch_tui.sh` 用本仓库的 `uv run --extra tui` 启动。工作区默认是仓库根。数据目录是 `DSH_LUA_HOME`，未设置时为 `~/.dsh-lua`。已设置 `DSH_BASE_URL` 且没有自带 `--models-file` 时，只在 `tui-models.json` 还没有或端点变了时请求一次 `/api/tags`。选择页最后一行是 `refresh`，Enter 才再请求。额外参数原样传给 `dsh-lua-tui`。

只读查看已有项目时不需要模型：

```sh
dsh-lua-tui --project <project_id> --session <session_id>
```

权限、压缩、工具并发、终端命令和后台任务的边界都写在[设计索引](docs/designs/index.md)。

## 独立安装包验收

日常开发不需要这一步。产品验收才使用独立环境安装非可编辑 wheel，不用开发环境代替。

<details>
<summary>构建并准备独立验收环境</summary>

在项目根执行，重跑时选择新的临时目录：

```sh
uv build --out-dir /tmp/dsh-lua-dist
uv export --locked --all-extras --group e2e --no-emit-project \
  --output-file /tmp/dsh-lua-test-requirements.txt
uv venv /tmp/dsh-lua-verify
uv pip install --python /tmp/dsh-lua-verify/bin/python \
  '/tmp/dsh-lua-dist/dsh_lua-0.1.0-py3-none-any.whl[tui]' \
  --requirements /tmp/dsh-lua-test-requirements.txt
source /tmp/dsh-lua-verify/bin/activate

export DSH_LUA_EXECUTABLE="$VIRTUAL_ENV/bin/dsh-lua"
export DSH_LUA_TUI_EXECUTABLE="$VIRTUAL_ENV/bin/dsh-lua-tui"
python -m pytest tests/unit --import-mode=importlib -q
```

构建默认经 sdist 生成干净 wheel。导出锁定依赖时排除源码项目。验收环境激活后直接使用 `python` 和已安装入口，不在其中执行项目同步。仅需 CLI 时选择 `[cli]` 及对应依赖。维护依赖使用 `uv lock`，检查锁文件使用 `uv lock --check`。

</details>

手动网页验收见[调试说明](tests/e2e/README.md)。

## 在项目中嵌入侧栏

```sh
python -m dsh_lua.channels.sidebar --assets ./static/sidebar
```

托管导出的 JS/CSS，调用 `Sidebar.mount(container, actions)`，再用 `view.update(snapshot)` 推送数据；无需示例服务器、Python 后端或前端框架。网络订阅和截图由宿主提供，`view.unmount()` 释放组件资源。完整字段与示例见[侧栏接入](docs/features/sidebar.md)；[打字示例](examples/sidebar/)展示 HTTP 适配。

## 目录

```text
lua/plugins/     轮次、模型、工具、权限、会话
src/dsh_lua/     Python 嵌入、宿主原语、CLI、TUI、工作台
examples/sidebar/ 左侧打字、右侧侧栏的最小宿主，不打进安装包
docs/designs/    设计取舍，从 index.md 进入
docs/features/   用户能观察到的结果
tests/contracts/ 验收锚点
```

## 致谢

架构与插件语义来自 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)

## 开源许可

本项目以 [MIT](LICENSE) 许可开源
