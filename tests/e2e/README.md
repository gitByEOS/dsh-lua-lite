# Agent工作台使用与浏览器验收

## 启动

先按[README](../../README.md#本地安装与运行)同步并激活项目环境，再在项目根运行；模型环境与CLI相同，令牌不写进页面或命令参数：

```bash
export DSH_BASE_URL=http://127.0.0.1:11434
export MODEL='你的模型名'
# 需要鉴权时，使用已有的DSH_API_KEY环境
dsh-lua-workbench --workspace "$PWD"
```

打开终端打印的`http://127.0.0.1:<端口>/`。填提示词、点击“播放”才调用模型；默认只读，需要创建或编辑文件时明确选择“工作区可写”。可选`--config /path/assembly.json`固定装配文件，不从网页提供任意命令行。

默认使用工作台同一解释器目录的`dsh-lua`及当前工作区，显式`--cli /path/to/dsh-lua`可固定其他安装版本。实现位于`src/dsh_lua/channels/agent_workbench`，HTML随wheel安装，不依赖当前目录的`.venv`或tests。它是本机工作入口，保留CLI桥接，不是独立Agent后端或远程Web服务，不需要Node构建。正式验收按[独立安装包流程](../../README.md#独立安装包验收)准备并激活wheel环境，不用开发环境代替包验收。

## 两栏怎么看

| 左侧：运行记录 | 右侧：上下文 |
|---|---|
| 按真实采集到达顺序，时间只作诊断 | 按某一步实际模型输入数组顺序 |
| 每条消息或工具一行，子代理缩进 | 工具调用与工具结果分别一行 |
| 排队／启动／结果原位关联 | 每个模型步骤独立快照，不累计重复 |
| 点击行定位相应模型步骤 | 选择框切换会话／轮次／步骤 |
| 箭头展开公开输出及生命周期事件 | 点击行展开参数、正文、来源及公开JSON |

“工具定义”查看该次输入的工具定义；“原始事件”是公开model_input／output，不是私有HTTP请求。元信息行的`入1k 出80 缓750·75%`表示本次输入、输出、缓存命中token及输入token命中率，悬停查看精确数值；`缓—`为缓存未返回，`用量—`为用量不可用，不当成零。缓存已含在输入中，不重复相加或跨步骤累计，不用字符数估算token；私有思考、图片原始载荷、未公开参数均不补造。点击左侧旧步骤后取消自动切换，重新勾选“跟随最新步骤”才继续跟随。

## 团队任务状态

新安装包Team默认开启；无已存模式的根（包括旧根执行续聊）初始化一次，历史明确选择不覆盖。默认可用不等于模型必须建任务；独立调查仍可只用subagent。显式关闭可在`--config`文件使用`{"caller_overlay":[{"op":"replace","id":"agent-team","plugin":"agent-team","config":{"defaultEnabled":false}}]}`。

“团队任务”页签独立于模型上下文，读取当前根最新公开team/task快照，显示已完成、已认领、可认领、等待依赖及负责人／更新时间。相同任务只接受更高revision，deleted移出当前列表；缺前驱明确未就绪，日志导入回放一致。

`in_progress`只证明认领／分配，不证明已经启动；更新时间不是心跳，任务revision不是全图gen。当前没有任务失败、心跳或attempt事实，因此不显示self-failed／in-flight／root cause／rerun／stale／进度／ETA，不把Agent失败当任务失败。此页仅读，不修改任务、不唤醒成员、不增加模型工具。

## 停止与回放

“停止”向本次CLI发SIGINT等待正常树收尾；必要时有界强制回收并标记。页面展示真实进程退出码，不能只凭模型结果判断成功。退出启动器也会停止它创建的运行，不干预其他CLI或TUI。

公开流保存到`.claude/agent-workbench/<运行ID>.jsonl`，数据目录隔离在同目录`home/`，不默认复用用户活项目写锁。点击“导出日志”下载，再“导入日志”重放；也可直接导入原生CLI JSONL。网页文件直接打开时只能离线导入回放，无法启动本机CLI。

日志上限32MiB、单帧8MiB；超限明确停止并报告记录不完整，不静默截断后声称完整。已知环境凭据与敏感键过滤后才写盘，仍应自行检查工具输出的业务敏感数据，不向外发布调试日志。

## 验证

先准备并激活独立wheel验收环境；浏览器可复用本机Chromium：

```bash
export -f rg  # 仅在rg由当前shell函数提供时需要
bash "$HOME/.claude/skills/feat-verify/scripts/feat_check.sh" . AW
export DSH_LUA_EXECUTABLE="$VIRTUAL_ENV/bin/dsh-lua"
export AGENT_WORKBENCH_CHROMIUM=/path/to/chrome-headless-shell
python -m pytest tests/e2e/test_agent_workbench.py --import-mode=importlib -v
```

节点使用回环假模型、真实安装CLI、真实Bash／读写／子代理及Chromium，不访问真实外部模型，不在默认`tests/integration`／`tests/unit`中收集。上游只读参考了稳定调用身份、结果原位更新和历史回放，未移植其框架，也未宣称动态等价。
