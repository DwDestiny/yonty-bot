# 开放控制协议 yonty-bot proto

> 1.6.0 · 2026-12-28 · 维护：Yonty Bot contributors
<!-- covers: proto, ycp, app_channel, blocked_harnesses -->

## 子功能

- `yonty-bot proto`：把终端/stdio 接到实例常驻的 YCP v1 控制协议（`state/proto.sock`，权限 `0600`、Linux 核对对端 uid）；有活着的套接字时只做协议字节双向透传（Attach，stdin EOF 只断本条连接、不停服务），没有时加 `--standalone` 在当前进程加载实例 `bridge.py` 起服务（`state/ident.sock` 活着时拒绝，防双开）；stdout 只走协议，诊断走 stderr
- `channels.app.enabled`：原生 `app` 渠道开关（缺省 `false`，`owner_id` 缺省 `app_owner`、`stream_reply` 缺省 `true`）；纯 app 实例由 `--standalone` 的内存渠道兜底启用，未绑定协议发布器时单向投递返回未送达并告警，不误报已送达
- `agents.blocked`、兼容写法 `tasks.agents.blocked` 和环境变量 `YCP_BLOCKED_HARNESSES`：本机 CLI 策略护栏名单（列表或逗号分隔字符串，不区分大小写，别名/程序名/软链自身名/realpath 名都核对）；命中后不探测版本、不查模型、不读登录态、不起子进程。`yonty-bot doctor` 不绑定具体实例，只读取环境变量 `YCP_BLOCKED_HARNESSES` 并标 blocked/policy（已禁用（策略））；实例内命令与接口（`bot.agents.discover`、`bot.chat.send`、`/agents`、`/agents use` 与任务派发）合并生效 `YCP_BLOCKED_HARNESSES`、`agents.blocked` 与 `tasks.agents.blocked`：`bot.agents.discover` 标 `policy_blocked`，`bot.chat.send` 回 `-32004 POLICY_BLOCKED`（`exitCode:126`）
- 生命周期与无损切流：`ycp/ready` → `initialize`（只收 `1.x`）→ `ycp/subscribe`（`bootId`/`sinceSeq`/`types`，支持尾缀 `*`）→ `bot.snapshot`（记 `bootId`/`seq`）→ 丢弃 `seq <= snapshot.seq` 的事件 → `ycp/ping` → `ycp/shutdown` 或 `ycp/exit`；`$/cancelRequest` 取消在飞请求；重放与实时无空窗，`resyncRequired`/`ycp.stream.resync_required` 时重取快照再订阅
- 13 个 `bot.*` 方法：`bot.snapshot`（原子快照）、`bot.status`（实例状态）、`bot.members.list`（成员/主控）、`bot.chat.send`（`coordinator`/`member:<id>`/`project:<id>` 路由，`clientMsgId` 幂等与冲突 `-32003`，`externalRef` 白名单 `source`/`turnId`/`botTaskId`/`chatId`）、`bot.chat.history`（`hid` 单调分页、64 KiB 截断、4 MiB 压缩、游标过期 `-32002`）、`bot.chat.cancel`（撤排队/在跑轮次）、`bot.approvals.list`（`pending`/`all` 脱敏）、`bot.approvals.decide`（`allow_once`/`allow_always`/`deny`）、`bot.channels.list`（脱敏配置）、`bot.channels.configure`（原子写配置与密钥、零明文回显）、`bot.agents.discover`（可选 `refresh`）、`bot.board.snapshot`（任务看板原子快照，按项目与状态汇总，空项目也列出、无 lead 时 `leadMemberId` 为 `null`）、`bot.tasks.list`（按项目/状态筛选分页的任务列表，返回 `{tasks, total}`）
- 8 类事件：`bot.message.delta`、`bot.message.final`、`bot.approval.requested`、`bot.approval.resolved`、`bot.task.progress`、`bot.member.updated`、`bot.channel.status_changed`、`ycp.stream.resync_required`；公共信封 `{bootId, seq, ts, type, data}`，用户入站固定 `msgSeq:0`、助手从 `1` 起，按 `(role, turnId, msgSeq)` 去重
- 流式 `append`/`replace` 增量：助手文本只变长时 `mode:"append"` 只发新增 `delta`，改写整段时 `mode:"replace"` 发完整 `text`；空串、重复文本和静默标记不发射；6.8.0 静默轮没推过就零事件，推过再撤回则发 `replace` 空文本增量 + `aborted:true` 的 final 清屏；队列背压先合并增量再转 `resync_required`
- 审批双通道同步：一份权限请求同时出现在 IM 私聊卡片/文字与 `bot.approval.requested`，无论在 IM 回 `/allow`/`/always`/`/deny` 还是调 `bot.approvals.decide`，都走同一个 `perm_decide_structured`，落定后更新 IM 卡片/回执并广播 `bot.approval.resolved`；超时拒绝、过期补批同样广播；记录和事件不含卡片 nonce
- 脱敏配置与 `psecrets` 零回显：`bot.channels.list` 只给安全标量和布尔，密钥键、凭据路径键和容器值不返回；`bot.channels.configure` 校验后非密钥写 `config.json`、密钥存 `psecrets`（`_channel_<渠道名>`），只回 `secretsConfigured` 与指纹，失败回滚凭据文件和密钥，明文不进回执、事件和日志
- 参考客户端 `scripts/proto_client_example.py`：纯标准库（<=80 行），支持 `--socket` 或 `--cmd`（`shlex` 拆参数，不经过 shell，可接 `ssh -T -o BatchMode=yes`），走完 ready/initialize/subscribe/snapshot/status/ping/shutdown 并输出一行脱敏 JSON 摘要，握手失败退出 1
- 6.9.1 `--standalone` 的 EOF 回帧排空：stdin 是普通文件（如 `< 请求.jsonl`）、在途请求还没处理完就提前 EOF 时，先等已提交的在途 `bot.*` 请求把回帧按序排完再结束会话，零丢帧；EOF 后不按空闲超时提前退出，等所有回帧和服务端关闭才返回 0
- 6.9.1 `AppChannel._next_seq` 并发安全：序号的查找、计数、淘汰和高水位记录在一把条件锁内原子完成（不依赖 host 锁，host 是空桩也安全）；普通轮从 1 递增（同轮再来一条接着数，计数器超 512 淘汰最老的键并记下高水位，老轮再来一条不会重发 `msgSeq 1`）；`send:` / `user:` 这类跨轮复用的会话键每键独立单调计数、永不淘汰
- 6.9.1 `agents.blocked` 认包入口：软链自身文件名和 `realpath` 文件名逐个对名单之外，`realpath` 指向某一家 npm 包的通用脚本入口（如 `cli.js`）时按包目录特征认，指向它的任意别名软链同样拦截；独立命名的可执行文件（父目录里碰巧带 devin/zcode/antigravity）不按包目录特征拦，未禁的家不误拦

## 怎么到这里（用户的角度）

- 主人要在本机或经 SSH 接自己的实例：运行 `yonty-bot proto --instance <实例目录>`（或 `--standalone` 冷起），外部客户端即可读状态/成员/审批、收发消息、订阅增量事件和改渠道配置
- 本机不想开飞书或企微、只用协议客户端对话：打开 `channels.app.enabled`，把 `channels.app.owner_id` 配成主人的 app 编号；权限审批仍会同时走 IM 和协议事件
- 机器上要禁用某个编程智能体 CLI：在实例内合并生效的是环境变量 `YCP_BLOCKED_HARNESSES`、`config.json` 的 `agents.blocked` 与兼容别名 `tasks.agents.blocked`，`/agents`、`/agents use`、模型发现和任务派发都会把它当禁用；`yonty-bot doctor` 不绑定具体实例，只读环境变量 `YCP_BLOCKED_HARNESSES`，不读实例 `config.json`

## 用 ctl 怎么操作

`ctl start` 默认运行假 IM 模式（`fake.py`，不跑 `bridge.main()`），因此不会创建 `state/proto.sock`，但会起 `state/ident.sock`；不要在 `ctl` 临时实例里找 `state/proto.sock`。真服务 `state/proto.sock`（权限 `0600`）的 Attach 链路与“客户端连接断开不停服”由 `tests/test_proto_e2e.py` 及真进程实例验证覆盖。完整生命周期、并发、背压、安全边界和脱敏由 `tests/test_proto_wire.py`、`tests/test_proto_handlers.py`、`tests/test_proto_cli.py`、`tests/test_proto_app_channel.py`、`tests/test_proto_e2e.py` 等行为测试覆盖，不连真 IM、不调真模型。

以下两段命令都可从仓库根目录逐字照抄跑通。

**1. 临时纯 `app` 实例冷启动 + 参考客户端端到端握手**（`--standalone` 在当前进程加载实例 `bridge.py` 起服务）：

```bash
INST=_tmp/verify/proto-standalone
rm -rf "$INST" && mkdir -p "$INST/state" && chmod 700 "$INST/state"
printf '{"name":"ProtoDemo","owner_name":"Owner","channels":{"feishu":{"enabled":false},"wecom":{"enabled":false},"app":{"enabled":true}}}\n' > "$INST/config.json"
python3 scripts/scaffold.py "$INST" --no-npm
python3 scripts/proto_client_example.py --cmd "python3 scripts/cli.py proto --instance $INST --standalone"
rm -rf "$INST"
```

**2. `ctl` 实例验防双开、帮助与 `doctor` 策略护栏**（`ctl` 假实例里 `state/ident.sock` 活着，`--standalone` 必须被拒绝；`doctor` 只看环境变量）：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name proto --out _tmp/verify/evidence/proto-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
INST=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['instance'])")
python3 scripts/cli.py proto --instance "$INST" --standalone && echo '不应启动成功' || echo '已按预期拒绝（防双开）'
python3 scripts/cli.py proto --help
YCP_BLOCKED_HARNESSES=claude python3 scripts/cli.py doctor
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/proto-9-stop.json
```

看到这些才算好的：

- 第 1 段：参考客户端退出 0，输出 JSON 含 `"ok": true`、`"steps": 7`、`"ycp/ready": true`，`summary` 里有 `initialize`、`ycp/subscribe`、`bot.snapshot`、`bot.status`、`ycp/ping`、`ycp/shutdown`，不含任何密钥或家目录绝对路径原文；收尾后 `_tmp/verify/proto-standalone` 无残留
- 第 2 段：`ctl start` 后实例有 `state/ident.sock` 且没有 `state/proto.sock`；`proto --instance "$INST" --standalone` 非 0 退出，stderr 报 `ident.sock` 已在跑、拒绝再起一份；`python3 scripts/cli.py proto --help` 打印用法并退出 0；`YCP_BLOCKED_HARNESSES=claude python3 scripts/cli.py doctor` 把 `claude` 标成 `已禁用（策略）`/`blocked (policy)`，不显示 installed 或 missing；`ctl stop` 把进程和实例目录收干净

## 容易看错的地方

- Attach 只透传当前这一条连接，本地 stdin EOF 只关这条连接的写半边，绝不向常驻服务发停止信号；`--standalone` 才会真起一份服务并在会话结束后停服删套接字，`state/ident.sock` 活着时它一定拒绝启动
- `bot.chat.send` 的 `clientMsgId` 幂等只在派发成功确认接收后落盘；派发失败不写“已接受”历史、不占幂等窗，可同键重试；同键不同参数才回 `-32003 CONFLICT`
- `externalRef` 只留四个白名单标量键且每值最多 200 字，其它键静默丢弃；历史、增量和 final 事件都带脱敏后的同一份引用
- 8 个事件里 `ycp.stream.resync_required` 与 `ycp/ready` 都不是 `bot.*` 业务事件；收到 resync 必须重新取 `bot.snapshot` 并从新 `seq` 继续，不能把旧序号事件继续套在旧快照上
- 静默轮不是“发空 final”：没推过任何内容就收尾时零事件；已经推过再静默/撤稿才发清屏 `replace` 增量加 `aborted:true` 的 final；客户端不要自己给空文本造消息
- `bot.channels.configure` 的密钥值只去 `psecrets`（`_channel_<渠道名>`），回执和事件只带名字与指纹；不要在回执或日志里找明文密钥，那不是丢字段而是脱敏设计
- 实例内 `YCP_BLOCKED_HARNESSES`、`agents.blocked` 与 `tasks.agents.blocked` 合并生效，名字不区分大小写且会核对软链自身文件名与 `realpath` 后的文件名；`yonty-bot doctor` 不绑定具体实例，只读环境变量 `YCP_BLOCKED_HARNESSES`，不读实例 `config.json`；被禁用不是“缺程序”，回执原因是 `policy_blocked`（`exitCode:126`），不要当安装或登录问题排查
