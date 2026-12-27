# 开放控制协议 `yonty-bot proto`（YCP v1）

[English](en/proto.md) | 中文

> 6.11.0 · 2026-12-27 · 维护：Yonty Bot contributors

`yonty-bot proto` 把实例接到一条本机 Unix 套接字协议上：外部客户端经 YCP v1（基于 JSON-RPC 2.0 的按行 NDJSON）查询状态、成员、审批和渠道配置，收发聊天消息，并订阅实时事件；实例同时获得原生 `app` 渠道。协议实现只用 Python 标准库，不调模型、不连外部 IM。相关配置见 [config.md](config.md)，实例各模块见 [app/AGENTS.md](../app/AGENTS.md)，分层见 [architecture.md](architecture.md)。

## 1. 进程模型与接入

- **常驻服务**：实例主服务启动时在 `<实例目录>/state/proto.sock` 监听，权限 `0600`，属主必须是当前用户；实例目录和 `state/` 不能是软链、必须是目录、属主为当前用户且不能被其他人写（`state/` 为 `0777` 或父目录全局可写时拒绝启动，只记日志不打断主服务）。Linux 上还核对对端 uid（`SO_PEERCRED`，macOS 用 `LOCAL_PEERCRED`）；同一时刻最多 32 个客户端（超了直接关新连接），每条连接有独立读、写线程和 8 线程请求池；长路径（>=96 字节）在 Linux 上经 `/proc/self/fd/<dir_fd>/proto.sock` 绕开 108 字节上限。已有活着的 `proto.sock` 时不会起第二份服务；陈旧套接字只删自己的。
- **Attach 模式（双模之一）**：`yonty-bot proto [--instance <目录>]` 把当前标准输入/输出接到已有 `state/proto.sock`。stdout 只走协议字节，诊断全部走 stderr；本地 stdin EOF 只关闭本条连接的写半边，不会给服务发停止信号，也不影响其他客户端和常驻服务。缺省实例目录依次取 `--instance`、环境变量 `YONTY_BOT_INSTANCE`、当前目录。
- **`--standalone` 模式**：没有活着的 `proto.sock` 时，在当前进程加载实例 `bridge.py`（`run_standalone_proto`）起协议服务并挂上 stdio；会话断开后停服并删掉自己创建的套接字。若 `state/ident.sock` 还活着（服务已在跑），或目录/套接字安全校验不通过，直接拒绝退出，绝不回退到 `--standalone` 造成双开。纯 `app` 实例（飞书、企微都关）由 standalone 的内存渠道兜底启用 `app` 渠道。
- **远端接入示例**：协议走 stdio，可直接经 SSH 透传，例如：
  ```bash
  ssh -T -o BatchMode=yes bot-host 'yonty-bot proto --instance /srv/yonty-bot'
  ```
  或经参考客户端的 `--cmd`（按 `shlex` 拆参数，不经过 shell）连接。stdout 只允许出现协议帧，远端诊断日志留在 stderr。
- **原生 `app` 渠道**：`channels.app.enabled` 默认 `false`，打开后本机协议客户端作为该渠道的对话端；`owner_id` 缺省 `app_owner`，`stream_reply` 默认 `true`（写 `false` 退回整条 final）。没有协议客户端在线（发布器未绑定）时，单向投递返回 `False`、权限提问返回 `{"how":"failed","mid":null,"channel":"app"}` 并打告警，不会把没送到的内容报成已送达。

## 2. YCP v1 生命周期与无损切流

传输是每条一行 UTF-8 JSON-RPC 2.0 帧，单帧硬上限 8 MiB（不含换行）。连接建立后服务先发 `ycp/ready` 通知，再按以下顺序建会话：

1. **`ycp/ready`**（服务端通知）：`{"method":"ycp/ready","params":{"bootId":"..."}}`，给出本次启动标识。
2. **`initialize`**（请求）：`{"protocolVersion":"1.0","clientInfo":{"name":"...","version":"..."}}`。主版本必须是 `1`（`1.x` 向下兼容）；其它版本回 `-32001 UNSUPPORTED_VERSION`。成功后响应含 `protocolVersion:"1.0"`、`bootId`、`domains:["bot"]`、`serverInfo:{name,version}`、`capabilities:{"bot":true,"board":true,"subscriptions":"ycp/subscribe"}`、`deprecations:[]`。`initialize` 之前发来的普通请求回 `-32007 NOT_INITIALIZED`。
3. **`ycp/subscribe`**（请求）：`{"bootId":"...","sinceSeq":N,"types":["bot.*"]}`，三个参数都可省。`types` 为空或省略收全部；支持精确事件名和尾缀 `*` 通配（如 `bot.*`）。响应 `{"subscribed":true,"bootId":"...","currentSeq":N,"resyncRequired":false}`，随后先按序重放 `seq > sinceSeq` 的历史事件，再无缝接上实时事件（订阅登记与重放锚点在同一把锁内完成，中间没有空窗）。`bootId` 不一致、`sinceSeq` 非负整数之外的值、超过当前 `seq` 或已早于环缓最早一条时，响应标 `resyncRequired:true` 且不重放，客户端需要重新取快照再订阅。
4. **`bot.snapshot`**：取 `bootId`、`seq`、状态、渠道、成员和待定审批的锚点快照。客户端记录 `snapshot.seq`（以及 `snapshot.bootId`）：**丢弃 `seq <= snapshot.seq` 的订阅事件**，只处理 `seq > snapshot.seq` 且 `bootId` 相同的事件；`bootId` 变了或收到 `resyncRequired`/`ycp.stream.resync_required` 就重新取快照并重新订阅。这就是无损切流：重放与实时之间不丢事件，靠序号去重也不会重复应用旧事件。
5. **`ycp/ping`**（请求）：`{}` → `{"pong":true,"bootId":"...","seq":N,"ts":"2026-12-22T08:00:00.123Z"}`。
6. **`ycp/shutdown`**（请求）：回 `{"ok":true}` 后服务关闭这条连接；`ycp/exit`（通知）同样关闭连接，无响应。`$/cancelRequest` 的 `params.id` 若指向正在执行的请求，会置位取消事件。未知通知按 JSON-RPC 2.0 静默忽略。

事件环缓最多保留 2048 条或 16 MiB（先超先淘汰）；每个订阅者有独立有界队列（2048 条或 4 MiB）。队列满时先把同一 `(turnId, msgSeq)` 的 `bot.message.delta` 合并（连续 append 拼接、replace 覆盖），仍不够就清空积压并推一条 `ycp.stream.resync_required`，`publish` 永不阻塞。单帧超限：请求帧回 `-32600`（`data.code=FRAME_TOO_LARGE`）并排空剩余行直到换行；过大的响应降级为 `-32603 RESPONSE_TOO_LARGE`；错误帧自身过大时截断为最小安全错误并标 `data.truncated=true`；超大事件转成 resync 帧。

## 3. 标准错误码

错误对象统一为 `{"code":-32xxx,"message":"...","data":{"code":"ASCII_REASON",...}}`，`data.code` 是给机器读的原因词。

| 数字 | 名称 | 含义 |
|---|---|---|
| `-32700` | `PARSE_ERROR` / `INVALID_UTF8` | 非法 JSON 或非 UTF-8 帧 |
| `-32600` | `INVALID_REQUEST` / `FRAME_TOO_LARGE` | 帧不是 JSON 对象、方法名不是字符串、帧超过 8 MiB |
| `-32601` | `METHOD_NOT_FOUND` | 未知 `bot.*` 方法 |
| `-32602` | `INVALID_PARAMS` | 参数缺失、类型/取值不对、未知渠道或不允许的配置键，或渠道配置校验失败 |
| `-32603` | `INTERNAL_ERROR` / `RESPONSE_TOO_LARGE` / `SERIALIZATION_ERROR` | 服务内部错误、响应不能序列化或降级 |
| `-32000` | `AUTH_REQUIRED` / `DISPATCH_FAILED` | 未授权入口；`bot.chat.send` 未被路由接收或派发异常时也用 `-32000`，`data.code=DISPATCH_FAILED` |
| `-32001` | `UNSUPPORTED_VERSION` | `initialize` 的 `protocolVersion` 不是 `1.x` |
| `-32002` | `NOT_FOUND` | 目标成员/项目/审批/渠道或历史游标不存在；`data.resourceType` 指明类型，游标过期另带 `expired:true` |
| `-32003` | `CONFLICT` | 幂等键参数不同、审批已经不是可决定的待定状态等 |
| `-32004` | `POLICY_BLOCKED` | 目标智能体被本机策略禁用；`data` 含 `policy:"blocked_harness"`、`exitCode:126`、`harness` |
| `-32005` | `QUOTA_OR_RATE_LIMITED` | 额度或限流拒绝 |
| `-32006` | `EXECUTION_TIMEOUT` | 执行超时 |
| `-32007` | `NOT_INITIALIZED` | 未完成 `initialize` 就调用业务或订阅方法 |
| `-32800` | `CANCELLED` | 请求被取消 |

## 4. 13 个 `bot.*` 方法

| 方法 | 参数 | 结果与要点 |
|---|---|---|
| `bot.snapshot` | `{}` | `{bootId, seq, status, channels, coordinator, members, pendingApprovals, resources}`；`bootId/seq` 是原子快照锚点 |
| `bot.status` | `{}` | `{instanceId, version, channels, memberCount, activeTaskCount, resources}`；`instanceId` 只给实例目录 basename，不含路径 |
| `bot.members.list` | `{project?}` | `{coordinator, members:[{id, displayName, role, project, line, harness, model, status, pendingCount}]}`；`project` 过滤项目 |
| `bot.chat.send` | `{target, text, clientMsgId, mentions?, externalRef?}` | 返回 `{turnId, accepted:true, routedTo}`。`target` 为 `coordinator`、`member:<id>` 或 `project:<id>`（后者解析到项目负责人）；文本不能为空；`clientMsgId` 必填且幂等：同键同参返回缓存结果，同键不同参回 `-32003`，派发失败不落幂等窗也不写“已接受”历史，同键可安全重试。`mentions` 可省；`externalRef` 只留白名单标量键 `source`、`turnId`、`botTaskId`、`chatId`（每值最多 200 字，其余键丢弃），并串到用户历史、增量/final 事件和 `bot.chat.history`。已登记项目 `project:<id>` 暂无活跃 `lead` 时平滑路由给主控：回执保留规范 `routedTo:"project:<id>"` 并加 `routedVia:"coordinator_fallback"`，事件写 `proto_target:"coordinator"` 和 `proto_project`，历史仍记 `project:<id>`；未登记项目仍回 `-32002 NOT_FOUND`；`member:<id>` 仍要求成员存在且活跃 |
| `bot.chat.history` | `{target, limit?, cursor?}` | `limit` 默认 50、范围 1..200；`cursor` 为上一页 `nextCursor`。返回 `{messages, nextCursor, hasMore}`，按 `hid` 单调分页；单条文本最多 64 KiB（超了标 `truncated:true`）；磁盘历史超 4 MiB 自动原子压缩；游标早于最早保留记录回 `-32002`（`resourceType:"cursor", expired:true`） |
| `bot.chat.cancel` | `{turnId}` | 返回 `{cancelled:bool}`；撤掉排队中或标记在跑的轮次并记撤回，取消在 bridge 锁外执行 |
| `bot.approvals.list` | `{status?}` | `status` 为 `pending`（缺省，含待定与已过期）或 `all`（再含被顶替记录）；返回 `{approvals:[脱敏记录]}`，不含卡片 nonce，`decision` 统一用 `allow_once`/`allow_always`/`deny` |
| `bot.approvals.decide` | `{approvalId, decision}` | `decision` 为 `allow_once`/`allow_always`/`deny`；走与 IM 卡片/斜杠命令相同的 `perm_decide_structured`，返回 `{ok, error, approval, message}`；不存在回 `-32002`，已决定或不一致回 `-32003` |
| `bot.channels.list` | `{}` | `{channels:[{name, status, config, ...}]}`；`status` 含 `connected`/`transport` 等，`config` 经渠道 `public_config()` 脱敏（密钥键、路径键、容器值不给） |
| `bot.channels.configure` | `{channel, patch}` | 返回 `{ok:true, channel, status, config, secretsConfigured, fingerprints, secretFingerprints, restartRequired}`。非密钥配置原子写入 `config.json`，密钥写进 `psecrets`（作用域 `_channel_<渠道名>`）并只回配置名和指纹；不合法的补丁在写盘前拒绝，失败时回滚凭据文件与密钥；成功后广播 `bot.channel.status_changed` |
| `bot.agents.discover` | `{refresh?}` | `{agents:[{id, displayName, harness, harnessId, model, loginState, available, status, models, blockReason?}]}`；`loginState` 为 `logged_in`/`not_logged_in`/`blocked`/`unknown`；被策略禁用的一家固定为 `status:"blocked"`、`blockReason:"policy_blocked"`、`loginState:"blocked"`、`available:false`、`models:[]`；`refresh:true` 会同步重查模型清单 |
| `bot.board.snapshot` | `{project?, range?}` | `range` 为 `24h`/`7d`/`30d`（默认 `7d`），非法参数回 `-32602`。返回 `{bootId, seq, generatedAt, range, summary, projects, columns, mergedDeliveries}`：`summary` 含 `runningCount`、`openPrCount`、`waitingHumanCount`、`mergedInRangeCount`、`mergedPrsCount`、`doneTasksCount`；`projects` 基于已登记项目与任务归属容器归组（空项目也列出），每项含 `projectId`、`name`、`leadMemberId`、`leadDisplayName`、`leadHarness`、`leadModel`、`runningCount`、`openPrCount`、`waitingHumanCount`、`totalCount`；`columns` 分 `queued`（pending/approved）、`running`、`waiting_human`、`done_recent`（终态且落在 range 内，忽略 `superseded_by`、`cancelled_from` 和已清理旧尝试）。每个 `BoardTaskItem` 含 `taskId`、`ref`、`projectId`、`projectName`、`title`、`status`、`column`、`stageLabel`、`memberId`、`assigneeName`、`harness`、`model`、`branch`、`waitWhy`、`updatedAt`、`elapsedSec`、`mr`、`pendingApprovalId`（匹配待审批单时填 ID，否则 `null`），无子任务时不虚构子任务字段；`mr` 是 `{url, number, platform, state, branch, target}` 或 `null`，老任务没有 `mr` 字段时只从末条 `done` 事件文本懒解析 URL 兜底、不改写任务文件；返回全脱敏（无私有路径、无密钥），只读不写状态 |
| `bot.tasks.list` | `{project?, status?, limit?}` | 返回 `{tasks:[BoardTaskItem, ...], total}`；`project` 按项目容器过滤，`status` 按任务状态过滤（未知状态回 `-32602`），`limit` 范围 1..200、默认 50，非法参数回 `-32602 INVALID_PARAMS`；按任务号从新到旧截断，`total` 是截断前匹配总数 |

## 5. 8 类事件

每条事件经 `ycp/event` 通知下发，`params` 的公共信封是 `{"bootId","seq","ts","type","data"}`，`ts` 为 UTC ISO-8601（毫秒）。`seq` 严格递增。

| 事件 `type` | `data` 字段 | 说明 |
|---|---|---|
| `bot.message.delta` | `turnId`, `msgSeq`, `target`, `sourceChannel`, `mode`, 可选 `delta`/`text`/`externalRef` | 助手流式增量。`mode:"append"` 带 `delta`（文本只变长时只发新增部分）；`mode:"replace"` 带 `text`（改写整段替换，不叠字）。`push` 空串、重复文本或静默标记不发射 |
| `bot.message.final` | `turnId`, `msgSeq`, `messageId`, `target`, `sourceChannel`, `role`, `text`, 可选 `aborted`/`inReplyToTurnId`/`externalRef`/`appliedOps`/`uiPrompt` | 一条完整消息。用户入站固定 `msgSeq:0`，助手回复从 `msgSeq:1` 起；`messageId` 形如 `<channel>_<turnId>_<msgSeq>`。按 `(role, turnId, msgSeq)` 幂等去重；历史只走同一条 `append_history` 写盘。6.8.0 静默轮规则：没推过任何内容就收尾时零事件；已经推过再静默/撤稿时先发 `mode:"replace", text:""` 的 delta，再发 `aborted:true, text:""` 的 final，客户端清掉半截话。`appliedOps` 是 `[{op, summary, reversible, undoHint?}]`（只留白名单字段），`uiPrompt` 如 `{kind:"secret_form", channel, title, fields}`，两者都脱敏透传、严禁明文密钥 |
| `bot.approval.requested` | `approval` | 新权限请求的脱敏快照（无 nonce）；与 IM 卡片/文字请求同源，同一请求只广播一次 |
| `bot.approval.resolved` | `approval` | 审批落定（允许一次、总是允许、拒绝、超时过期或补批）后的脱敏记录；决定同时更新 IM 卡片/回执并广播本事件 |
| `bot.task.progress` | `taskId`, `ref`, `project`, `status`, 可选 `eventKind`/`summary`/`externalRef`/`title`/`memberId`/`waitWhy`/`mr` | 任务状态推进或阶段摘要；`mr` 为脱敏后的 `{url, number, platform, state, branch, target}` |
| `bot.member.updated` | `memberId`, `action`, 可选 `member` | 成员新增、改属性或退场 |
| `bot.channel.status_changed` | `channel`, `enabled`, `connected`, 可选 `restartRequired` | 渠道配置或连接状态变化；`restartRequired:true` 时客户端应提示重启服务 |
| `ycp.stream.resync_required` | `reason`, `bootId`, `currentSeq` | 订阅积压溢出（`backpressure`）或事件过大/不能编码时要求重新同步；收到后按第 2 节重新订阅并取快照 |

## 6. 本机 CLI 策略护栏

`YCP_BLOCKED_HARNESSES` 环境变量（逗号分隔）、配置 `agents.blocked` 以及兼容别名 `tasks.agents.blocked`（列表或逗号分隔字符串）都能声明本机禁用哪些智能体 CLI；名称不区分大小写，别名、`deps.json` 里的程序名、软链自身文件名和 `realpath` 后的文件名都参与核对。被禁用的一律当没装：不探测版本、不查登录态、不读模型清单、不起子进程。

- `yonty-bot doctor` 不绑定具体实例，只读取环境变量 `YCP_BLOCKED_HARNESSES`，命中时显示“已禁用（策略）”/`blocked (policy)`；它不读具体实例的 `config.json`，只在 `agents.blocked`/`tasks.agents.blocked` 里配置的名单不会改变 `doctor` 输出。
- 实例内命令与接口（`bot.agents.discover`、`bot.chat.send`、`/agents`、`/agents use` 与任务派发）合并生效 `YCP_BLOCKED_HARNESSES`、`agents.blocked` 与 `tasks.agents.blocked`：`bot.agents.discover` 标 `policy_blocked`（`status:"blocked"`、`loginState:"blocked"`、`available:false`、`models:[]`）；`bot.chat.send` 的目标若落在被禁用的智能体上，直接回 `-32004 POLICY_BLOCKED` 并带 `exitCode:126`，不派发也不占幂等窗；`/agents`、`/agents use` 与任务派发同样按合并名单拒绝该智能体。

## 7. 审批双通道、脱敏配置与参考客户端

- **审批双通道同步**：一份权限请求同时走两条展示通道——原有 IM 私聊的卡片/文字，以及协议事件 `bot.approval.requested`；无论主人在 IM 里回 `/allow`/`/always`/`/deny`，还是客户端调 `bot.approvals.decide`，都落到同一个 `perm_decide_structured`。决定后当场更新 IM 卡片或文字回执，并广播 `bot.approval.resolved`；超时自动拒绝、过期后补批也走同一条广播。批准记录与事件里都不出现卡片 nonce。
- **配置脱敏与 `psecrets` 零回显**：`bot.channels.list` 的 `config` 只给安全标量和“配没配”的布尔，容器、凭据路径和所有密钥键都不给；`bot.channels.configure` 的补丁里密钥键（以及 `secrets` 子对象）先校验、再存进 `psecrets`（`_channel_<渠道名>`），响应只回 `secretsConfigured` 与 `fingerprints`/`secretFingerprints`，明文密钥不出现在回执、事件或日志里。校验不过或写盘失败时不写任何状态并还原旧凭据/密钥；`app` 渠道只接受 `enabled`、`owner_id`、`stream_reply`（另可写密钥键走 `psecrets`），其它键回 `-32602`。
- **对话自配置回执**：对话轮可带可逆小配置的 `appliedOps`（`op`、`summary`、`reversible`、可选 `undoHint`）和涉密渠道配置的 `uiPrompt`（如 `kind:"secret_form"`、`channel`、`title`、`fields`），经 `bot.message.final` 脱敏透传；密钥明文不进入事件。
- **纯标准库参考客户端**：`scripts/proto_client_example.py`（仅 Python 标准库，<=80 行）依次走 `ycp/ready` → `initialize` → `ycp/subscribe` → `bot.snapshot` → `bot.status` → `ycp/ping` → `ycp/shutdown`，输出一行脱敏 JSON 摘要（密钥键和家目录/绝对路径片段换成 `<redacted>`，保留 `ycp/ready` 是否收到），握手失败打印错误并退出 1：
  ```bash
  python3 scripts/proto_client_example.py --socket /path/to/instance/state/proto.sock
  python3 scripts/proto_client_example.py --cmd "ssh -T -o BatchMode=yes bot-host yonty-bot proto --instance /srv/yonty-bot"
  ```
  它只作文档示例，不连真 IM、不调真模型；完整行为由行为测试覆盖。样例里的路径、主机名和账号都是虚构占位符。
