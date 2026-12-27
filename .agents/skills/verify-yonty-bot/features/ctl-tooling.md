# ctl 验证工具：子命令一览

> 1.0.0 · 2026-12-13 · 维护：Yonty Bot contributors
<!-- covers: ctl-tooling, ctl-start, ctl-say, ctl-tick, ctl-doctor, ctl-stop, ctl-hook, ctl-task-cmd, ctl-prime, ctl-matched-zero -->

## 子功能

每个子命令的输出都是 JSON，都能加 `--out 文件路径` 原样存成证据；回执 `ok` 是 `true` 退出码才是 0。失败回执有两种写法：带 `error`（和写下一步的 `hint`）的，和产品层只回 `ok: false` 加 `msg` 的（如 `ctl member` 被拒）——判成败看 `ok`，不要只找 `error`。

- `ctl start`：起一个一次性临时实例（默认假模型、假 IM，不连任何真服务），每次验证的开头；`--cfg` 合配置补丁，`--name` 起运行目录名；`--prime` 按真实例缺省开启固定开场白（默认关掉，避免假模型多一轮；`config_off.prime_off` 标明，`--cfg '{"prime":true}'` 也生效）。回执看 `ok`、`run`（后面每条命令的 `--run`）、`pid`、`instance`、`port`、`agents.roles`（假模式三个角色都是 `fake`）、`config_off`；起好后往实例 `logs/bridge.log` 写一行真实格式的 `bridge started:`，`tasks.py diag --errors` 认得出 1 次启动
- `ctl start --agents real`：IM 仍假、消息照样拦下，但主控、负责人、成员用本机真的智能体 CLI；验「模型真实行为」用它，不必等真实例。回执 `agents.roles` 全是 `real`；默认 `disable_mcp: true`，不连任何真服务
- `ctl doctor`：只读体检——进程在、端口应答、实例目录在、假命令在 PATH 最前、不连真服务、版本；操作前、实例跑飞或回包奇怪时用。回执看 `ok` 和 `checks[]` 每项的 `ok`、`detail`，任何一项红就不要操作它
- `ctl say`：以主人（默认）或同事（`--as mate`）的身份发一条文字或斜杠命令，`--chat`、`--chat-type group` 进群；群聊必须显式传 `--chat <群ID>`，只写 `--chat-type group` 会明确报错拒收，不会悄悄发到默认私聊 `oc_p`。群聊发起的任务（成员直达、主控转交、负责人派活）都保留 `origin.chat_type=group` 和对应 `chat_id`；主控转交只送原话，来源按原消息传递，不改成私聊。验业务对话用。回执看实际使用的 `chat`、`chat_type`，以及 `messages`（这一轮 bot 发回的全部消息）、`model_calls_added`（斜杠命令是 0）、`lead_script_queued`
- `ctl event`：走真渠道入口注入一条事件（先录 `event_recording` 形状再分发）；`--kind message` 是私聊或群 @ 消息，`card` 是按钮回调（`--text` 是按钮 value 里的 cmd），`menu` 是菜单事件（`--text` 是 event_key）；群聊事件同样必须传 `--chat <群ID>`；验渠道层用。回执看 `chat`、`chat_type`、`entry_result`（`status`、`reason`）和 `messages`
- `ctl hook-add`：建一个外部事件监听（webhook 来源）——走主人私聊那条路：`tasks.py hook --do add` 生权限请求，主人 `/allow pN` 后服务当场起真 HTTP 监听，只绑 127.0.0.1 随机端口；`--member` 或 `--task` 顺手写事件来了交给谁，`--match` 只交正文含这段文字的事件；验外部事件入口时用。回执看 `ok`、`permission_request`（等主人批的请求号，`allow_reply` 是照抄的批准命令）、`listen`/`port`（实际分到的回环端口）、`url`、`next`（接着照抄的 hook-send）
- `ctl hook-send`：向 `ctl hook-add` 建好的监听投一次真事件——真 HTTP POST 打到本机回环地址的随机端口，带真签名；`--body` 写正文（`--body-file -` 读标准输入），`--bad-signature` 故意签错。回执看 `status`（200 才算收下、401 是签名不对）、`fired`（触发的 watch）、`matched`（命中条数，过滤条件下 0 条时 `ok: false` 且 `matched: 0`，不把空结果当验证通过）、`new_tasks`（新起的活）
- `ctl task-cmd`：以某个在跑任务的身份真跑 `tasks.py` 子命令（申请权限 `grant`、交活 `handback` 这些）——服务起子进程并按 pid 登记成那个任务，走真身份套接字和任务记录；`--task` 写任务编号或短名，命令写在 `--` 后面，`--out` 写在 `--` 前面；假模型不执行 Bash，验“任务里的命令服务认不认”时用。回执看 `exit`、`stdout`、`stderr`、`receipt`（命令最后一行 JSON）和 `task`
- `ctl script`：给主控的假模型排一条回复（`--text`，或 `--file -` 配 here-doc；`--clear` 清空），先发话的先用掉；要主控按指定的话回时用，real 模式报错。回执看 `queued`
- `ctl lead`：给项目主负责人的假模型排一条回复，`[派活]` 块写在这里；要真拆活时用，real 模式报错。回执看 `queued`
- `ctl member`：搭场景——走产品自己的建成员命令建一个成员，不花主控的模型回合；`--tools "Read Write"` 就是带范围的成员（没有 shell，会套沙箱），`--tools "Bash(git:*) Read"` 是带限定的 shell，`--lead` 同时设为项目主负责人，`--parent` 写上级（`owner` 换成主人）。回执：成了看 `ok`、`msg`（带 `--lead` 再看 `lead_msg`）；被产品层当场拒（重名、上级不在岗、点名的智能体没装）时 `ok` 是 `false`、原因在 `msg`、退出码非 0
- `ctl fire`：给成员起一件非对话的后台任务（`--member`、`--title`、`--brief`），不经过主控、负责人拆活；要成员任务上下文时用。回执看 `ok` 和 `task`（`ref`、`status`、`member`）；成员不在岗时 `ok: false` 加 `error`
- `ctl run-task`：同步真跑一个任务（`--task` 写编号或短名），跑完返回。回执看 `task.status` 和 `messages`
- `ctl tick`：推一拍后台节拍——任务收尾、投递、定时任务、权限超时、升级回执（`upgrade_tick`，异常保护同其他节拍），和真实服务每拍一样；假 IM 实例没有后台线程，靠它和 `wait` 推。回执看 `messages`
- `ctl wait`：反复推拍子直到没有 approved/running 的任务（或超时）；real 模式的后台任务在 runner 进程里跑，用它等结果。回执看 `settled`（`true` 才算落定）、`active`（超时时是谁卡着）、`tasks`、`messages`
- `ctl ambient`：手动拨一拍旁听拉取（假 IM 实例不起后台旁听线程；real 模式由真智能体判插不插话）。回执看 `chats`（登记着旁听的聊天）和 `messages`（这一拍 bot 插的话），没登记聊天时两个都是空
- `ctl out`：bot 从启动到现在发回的全部消息（`--since N` 只看第 N 条之后）；核副作用时用。回执看 `count`、`messages`
- `ctl state`：实例状态总览——任务、定时任务、权限请求、对话中、消息总数；副作用在这里核。回执看 `tasks`、`schedules`、`perms`、`talking`、`sent_count`、`config_off`（含 `prime_off`、`wecom_off`、`ambient_off`）
- `ctl tasks`：全部任务和收件箱；找任务短名、看谁卡着时用。回执看 `tasks[]` 的 `ref`、`status`、`member`、`inbox`
- `ctl restart`：同一运行目录、同一实例停再起，配置按新进程重读；改了实例 `config.json` 的语言、开关后用。回执看 `ok`、`old_pid` 和 `new_pid`（要不同）、`pid_exited`、`same_instance`、`restart_count`、`port`（会变）
- `ctl stop`：收尾——只关自己起的这个实例，等进程真的退出；默认删运行目录，`--keep` 才保留运行目录和 `server.log`。回执看 `ok`、`pid_exited`、`instance_dir_deleted`、`run_dir_deleted`（带 `--keep` 时是 `run_dir_kept: true`）
- `ctl --do list`：不启实例，列出功能地图里可走的场景（文件、标题、每份几条 ctl 操作）；全面回归按 `scenarios[]` 的 `n` 从上到下走。回执看 `matched`（匹配到的场景数，0 条时 `ok: false` 并非零退出，不把空结果当验证通过）

## 怎么到这里（用户的角度）

这不是产品功能，是验证工具本身。全面回归从 [README.md](README.md) 第 1 条走到最后，每份功能文件「用 ctl 怎么操作」一节的命令都能在仓库根目录逐字照抄，`ctl --do list` 列得出全部场景和顺序。挑命令的口诀：验「模型真实行为」用 `ctl start --agents real`，不用等真实例；验后台任务结果用 `ctl wait` 收齐；验渠道层（录制、卡片回调、群 @ 判定）用 `ctl event` 注入；要一个现成的成员、一件现成的活，用 `ctl member`、`ctl fire` 搭，不花主控的模型回合。

## 用 ctl 怎么操作

`--agents real` 和 `wait` 的照抄链就在 [../SKILL.md](../SKILL.md)「替身盖不住的」一节。下面三段都先按 SKILL.md 起实例，把运行目录放进 `$R`。

搭场景：带范围的成员，派一件后台小活，等它落定（第二条故意重名，退出码是 1）：

```bash
./.agents/skills/verify-yonty-bot/ctl member --run "$R" --name 宁宁 --tools "Read Write" --out _tmp/verify/evidence/ctlscene-1-member.json
./.agents/skills/verify-yonty-bot/ctl member --run "$R" --name 宁宁 --out _tmp/verify/evidence/ctlscene-2-member-refused.json
./.agents/skills/verify-yonty-bot/ctl fire --run "$R" --member 宁宁 --title probe --brief '在 notes.md 里写一行 hello 然后交回' --out _tmp/verify/evidence/ctlscene-3-fire.json
./.agents/skills/verify-yonty-bot/ctl wait --run "$R" --timeout 120 --out _tmp/verify/evidence/ctlscene-4-wait.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/ctlscene-5-state.json
```

改配置后重启，再体检：

```bash
./.agents/skills/verify-yonty-bot/ctl restart --run "$R" --out _tmp/verify/evidence/ctlrestart-1-restart.json
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/ctlrestart-2-doctor.json
```

`event` 走一遍（配合录制开着，能核到形状落盘），最后手动拨一拍旁听：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name ctl-event --cfg '{"event_recording":{"enabled":true}}' --out _tmp/verify/evidence/ctlevent-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --text '在吗' --out _tmp/verify/evidence/ctlevent-1-message.json
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --as mate --chat oc_g --chat-type group --text '大家好' --out _tmp/verify/evidence/ctlevent-2-group.json
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind card --text '/status' --out _tmp/verify/evidence/ctlevent-3-card.json
./.agents/skills/verify-yonty-bot/ctl ambient --run "$R" --timeout 30 --out _tmp/verify/evidence/ctlambient-1-ambient.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/ctlevent-9-stop.json
```

看到这些才算好的：

- `ctlscene-1-member.json`：`ok: true`，`msg` 以「成员 宁宁 建好了」开头
- `ctlscene-2-member-refused.json`：`ok: false`、`msg` 写「已经有叫 宁宁 的在岗成员」；回执里没有 `error` 键，照样算失败
- `ctlscene-3-fire.json`：`ok: true`，`task.member` 是 宁宁、`task.status` 是 `approved`
- `ctlscene-4-wait.json`：`settled: true`、`active` 是空；`tasks` 里这件活最后的状态和 `ctlscene-5-state.json` 的 `tasks[]` 对得上。假模式下 `fire → wait` 落定的终态是 `lost`（假成员只回一句「收到」不交回，也没有 `run-task` 推进，巡检按进程退出、没写结果记为 `lost`，这是假模式的正常结果，不是工具坏了）；要看真交回的 `done` 得用 `--agents real`
- `ctlrestart-1-restart.json`：`old_pid` 和 `new_pid` 不同，`pid_exited`、`same_instance` 都是 `true`，`restart_count` 加一；`ctlrestart-2-doctor.json` 里「进程在」写的是新 pid
- `ctlevent-1-message.json` 的回执和 `say` 一样带 `messages`（私聊文字会被主控应答），`entry_result.status` 是 `queued`，但事件先过了渠道入口：开录制时实例 `state/event-shapes.jsonl` 里多一条对应形状（脱敏后的占位，不是原文；`ctlevent-2-group.json` 是同事在群里 @ 的形状）
- `ctlevent-3-card.json`：`entry_result.status` 是 `handled`（卡片回调在入口当场办完）
- `ctlambient-1-ambient.json`：默认实例没登记旁听的聊天，`chats`、`messages` 都是空数组
- real 模式的边界照 SKILL.md：stop 回执的 `real_cleanup` 里 `left` 必须是空

real 模式起不来的样子：PATH 上解析不到真 claude（没装 Claude Code，或沙箱里没放回登录态和程序）时，`start --agents real` 自己就回 `ok: false`、退出码非 0，并把这个实例收掉——回执的 `resolved` 写解析到了哪几家、`error` 里列缺哪几家、`stop` 里是收尾核对（`pid_exited`、`instance_dir_deleted`、`run_dir_deleted` 都要是 `true`）。这是没装真智能体的机器上的正常结果，不是工具坏了；不要为过这一关去装或登录智能体，把这条写进报告。real 链的完整走法由维护者在装了真 CLI 的机器上做。

## 容易看错的地方

- `say` 和 `event` 都能让 bot 回话，但 `say` 走假 IM 直投，不录形状、不过渠道入口的 @ 判定和卡片协议；验渠道层必须用 `event`，验业务对话用 `say` 就够。
- 判成败看 `ok`：`ctl member` 被产品层拒了，回执是 `ok: false` 加 `msg`，没有 `error` 键，退出码是 1。
- `wait` 超时返回 `settled: false` 不是工具坏了：是有任务没跑完，`active` 里是谁卡着，再用 `tasks`、`state` 看。反过来 `settled: true` 也只说明没有 approved/running 的任务了，不是任务成了：假模式下 `fire` 起的活经拍子跑完是 `lost`（假成员只回一句「收到」，不交回，也没有 `run-task` 推进，巡检按进程退出、没写结果记为 `lost`），要看真交回得用 `--agents real`。
- `restart` 不重读 `--cfg`：`--cfg` 只在 `start` 时合进实例的 `config.json`；要换配置，改实例目录（start 回执的 `instance`）里的 `config.json` 再 `restart`。
- 对已经收掉的运行目录再 `stop`，回的是 `ok: false` 加「已经收过尾，不用再 stop」：实例已经收了，不用再收。
- 实例被强杀（`kill -9`）后 `stop` 按 `server.json` 里的 pid 核对身份（启动时间和命令行，pid 被别的进程占了就当已退出、不误杀），收掉临时实例目录和运行目录，回执 `note` 写「服务已经不在，按目录收的」，收干净退出码 0；服务被 `kill -STOP` 卡住（ping 超时）时先 SIGTERM 等 5 秒再 SIGKILL，然后按同一路径收。
- real 模式的 doctor 和假模式不是同一张单：核的是「假 IM/系统命令在 PATH 最前」和「主控用真智能体（实例外的 claude）」。用 `--cfg` 开了旁听去验 `ambient`，doctor 的「不连真服务」一项会红——验证实例默认不连真服务，这一项是按实例配置里旁听关没关判的。
