# 工作台自迭代

任务的调查、复现和续跑只从本机工作台进入。做不到的能力记在这里，在 rsi 进度写明当前状态。补完后先重启 4117，再在新进程上复验，把结果写回同一条。不把单测、改代码前已在跑的工作台或静态日志算作工作台已经跑过。

## 入口

```bash
.venv/bin/dsh-lua-workbench --workspace "$PWD" --port 4117
```

页面是 `http://127.0.0.1:4117/`。命令来自仓库可编辑安装，不用 `/tmp` 里的旧验收进程。产品默认端口仍是自动分配；代理执行任务时固定加上 `--port 4117`。

CLI、TUI 和嵌入的产品验收仍走各自真实入口。工作台不替代这些入口。

## 做不到时

1. 在下面追加一条：日期、做不到的事、卡住的入口、rsi 进度。
2. 只补这一条。不猜迁移，不改写已有会话目录，不另开旁路完成同一目标。
3. 补完后停掉当前 4117，用上面的入口命令重启。每次运行会新起 CLI，也不代替这一步。
4. 在重启后的 4117 上复验，把结果写回同一条。

## 记录

| 日期 | 做不到的事 | 卡住的入口 | rsi 进度 |
|---|---|---|---|
| 2026-12-09 | DiamondSpins 上已落盘的根会话在页面名单里出不来 | 项目目录仍是 `8d563342fd084a66a8b52ea6638abd2d`。按工作区路径算出的项目名 `Users-bole-Lotsa-DiamondSpins` 查询结果是 `project_not_found` | 已复验，不改名。重启后的 4117 查询 `/Users/bole/Lotsa/DiamondSpins`，名单有 `08bbf75b43364c37a4f34c2c1b95bc67` 和 `0ce3c53a39a1410b99fd23a463fc470b`，项目是 `Users-bole-Lotsa-DiamondSpins`。工作台 home 与 `~/.dsh-lua` 里没有那个 UUID 目录 |
| 2026-12-09 | 把启动目录误写成工作台唯一工作区 | 新会话在运行设置里提交已存在目录。`../deepseek-harness` 会解析成 `/Users/bole/dev/learn/deepseek-harness` 并传给该次 CLI。续跑沿用这条会话的目录，不能改 | 已复验。4117 运行 `248f79510a2a40568cecaed1325513b7` 提交 `../deepseek-harness`，CLI 收到 `/Users/bole/dev/learn/deepseek-harness` 并 accepted。只读。接纳后已停止 |
| 2026-12-09 | 只读会话调用 `glob` 和 `grep` 得到 `permission_denied` | 4117 会话 `de8004221ef34a19ab5521e4c4880482`。工具已出现在模型输入里，结果却是拒绝。代理循环把二者当成 compute，策略要求 read | 已补。代理循环改用宿主给出的 read。`test_ac_tl_032` 通过。4117 会话 `099f7944efee473bba98f81dab18cc92` 复验，两条工具都是 succeeded |
| 2026-12-09 | 两条新工作区同时开跑时，后一条还没执行命令就 `storage_error` | 4117 同时启动 DiamondSpins 与 lotsa_wiki。wiki 运行 `8c2249d1cc1d403981ec8f10fb18f64c` 立刻失败，stderr 是无法访问项目数据 | 已补。新库在切到 WAL 前会短暂独占，扫描零等待就把兄弟项目报成存储失败。现最多等一秒。`test_ac_ps_031` 通过。4117 在回滚日志库被独占 0.4 秒时，新工作区运行 `d22c7e87a9e64fac9635003256784f74` 仍 accepted。改完后重启了 4117，运行 `3a65831f5a914e39a47036f1f0ebe45e` 同样 accepted |
| 2026-12-09 | 历史名单和工作台名单只有会话标识，看不出这次说了什么 | 4117 会话下拉显示标识前八位。`history list` 的会话头没有标题。项目目录不能改名 | 已复验。重启后的 4117 查询 DiamondSpins，`08bbf75b43364c37a4f34c2c1b95bc67` 与 `0ce3c53a39a1410b99fd23a463fc470b` 都带出第一条输入，项目仍是 `Users-bole-Lotsa-DiamondSpins`。`test_ac_ps_032`、`test_ac_cl_043`、`test_ac_aw_019` 通过 |
| 2026-12-09 | 工作台看不出这一轮读过哪个工作区技能 | CLI 没有按工作区读取 `.claude/skills` 或 `.agents/skills`。页面时间线只有工具名 | 已复验。重启后的 4117 运行 `698d93c253b545c6800e20dfb5b63eef` 在 `/tmp/rsi-skill-ws` 读到 `demo`，正文含技能正文，退出码 0。`test_ac_tl_033`、`test_ac_aw_020` 通过 |
| 2026-12-18 | 压缩后的会话在工作台仍失败，消息页留不住被替换前的历史 | 4117 会话 `e5ec6f043e6f4c479f040c7d6810a91f`，运行 `b8fc0cac03d94994a4ca475ac0c228fb`。`grep` 的 `path` 为 `lua/plugins/session.lua` 时 1 毫秒返回 `file_not_available`。压缩 `ecba56c6e3234d6684456600f9bdf441:11` 已成功，第 12 步 `model_output` 为 `host_operation_failed`，stderr 只有「无法完成模型传输」，退出码 1。消息页只展示选中的那一份 `model_input` | 历史输入已补。席位 503 会重试两次。会话 `f85386b285914ba396d312de32029f36` 两次压缩成功。`grep` 的 path 指向普通文件已补：重启后的 4117 运行 `8978c9c7d0f748198f951b8a4f82ae01`，`path=lua/plugins/session.lua` 返回 succeeded，命中第 61 行。`tests/unit/test_workspace_files.py` 通过 |
| 2026-12-22 | 工作台不能给 CLI 传入额外可写目录 | 4117 启动命令只带 `--permission-mode`，没有 `--extra-writable-dir` | 已补。重启后的 4117 带 `--extra-writable-dir /private/tmp/rsi-aw-extra-20261223`。运行 `fdc8a216399d4b759375c5151f7f0951` 的 CLI 收到该目录，会话 `e48721b364db4637b9fe01ed2e29b859` 用 bash 写入 `probe.txt`，内容 `rsi-extra-ok`，退出码 0。`/tmp` 是符号链接，额外目录须用物理路径 |
