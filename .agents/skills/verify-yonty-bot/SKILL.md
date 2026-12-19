---
name: verify-yonty-bot
description: Yonty Bot（飞书 IM 机器人）的验证 skill：起一个一次性临时实例（默认假 Claude、假 IM，不连任何真服务；--agents real 时 IM 仍假但主控/负责人/成员用本机真智能体 CLI），像用户一样在 IM 里发文字或斜杠命令，看 bot 回了什么，留下证据。改 app/ 下任何代码后用它自证主链路；功能地图在 features/ 下。
---

> 1.4.0 · 2026-12-12 · 维护：Yonty Bot contributors

# verify-yonty-bot

Yonty Bot 是住在飞书里的 IM 机器人：用户在飞书私聊或群里发文字和斜杠命令，bot 回消息。验证它不需要真飞书——仓库 tests/ 的夹具能在临时目录搭一个实例，Claude、systemd、lark-cli、wecom-cli 全是假的，bot 发出去的消息全部拦下。本 skill 的 `ctl` 把这套夹具包成一个随手能用的命令行。

企业微信是第二种界面，走的代码大部分相同；本工具只模拟飞书（主要界面），企微通道在实例配置里关着。

## 启动

在仓库根目录跑。下面每条命令都写完整路径，能从仓库根目录逐字照抄；`--out` 按你 shell 的当前目录算。

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --out _tmp/verify/evidence/start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
PID=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['pid'])")
```

输出 JSON 里有 `run`（这次运行的目录，后面每条命令都用 `"$R"` 传给 `--run`）、`pid` 和 `instance`（实例目录）。运行目录在 `_tmp/verify/` 下；实例目录在系统临时目录下的短路径里（`state/ident.sock` 的路径长度放得下），`start` 的 `instance` 字段就是它，收尾时删；运行目录的 `tmp/instance-base` 是指过去的软链，旧写法里的 `$R/tmp/*/home/bots/demo` 仍能用。实例从空的数据目录 scaffold 生成，带一个测试项目 `proj`（真 git 仓库，本机 bare 远端）和它的主负责人成员「负责人」，按第一次上手算：主人的第一句私聊会先收到一条固定欢迎（只发一次），要验别的功能时先随便发一句把它用掉。

要验主控 CLI 的流式输出但不碰真智能体，`start` 加 `--stream real`：只有主控 CLI 真起进程、真读流，HOME/PATH/IM 仍是夹具；配合 `--cfg` 把对应智能体的 `bin` 指到假 CLI。`say`/`out` 回包里的 `fake_outbox` 是假 IM 的中立发送记录，流式卡片的开、改、关看这里。

**能用了的判断**（不是进程起来就算）：下面这条全部 `ok: true`。

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/doctor-initial.json
```

**怎么关**：用 `stop`，见「收尾」。不连任何真服务，不用 systemctl、不用杀进程名。

## 体检

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R"
```

只读。回答「这一份值不值得操作」：进程在不在、端口应不应答、实例目录在不在、假命令有没有排在 PATH 最前（不在就会去调真 claude）、wecom/ambient 是否关闭（不连真服务）、版本号。任何一项 `ok: false` 就不要操作它，重新 `start` 一个。实例跑飞、回包奇怪时也先跑它。

## 操作

所有命令的输出都是 JSON，都能加 `--out 文件路径` 原样存成证据。

```bash
# 以主人身份在私聊发话（斜杠命令原样写）。回包的 messages 是 bot 这次发回的全部消息，
# model_calls_added 是这一轮主控模型被调了几次（斜杠命令是 0，服务直接答）
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/help'
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '帮我写一页文档'
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate '你好'                        # 同事身份
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --chat oc_g --chat-type group '大家好'  # 群里

./.agents/skills/verify-yonty-bot/ctl out --run "$R"          # bot 从启动到现在发回的全部消息（--since N 只看第 N 条之后）
./.agents/skills/verify-yonty-bot/ctl state --run "$R"        # 任务、定时任务、权限请求、对话中、消息总数（副作用在这核）
./.agents/skills/verify-yonty-bot/ctl tasks --run "$R"        # 全部任务和收件箱
./.agents/skills/verify-yonty-bot/ctl tick --run "$R"         # 推一拍后台节拍：任务收尾、投递、定时任务、权限超时，和真实服务每拍一样
./.agents/skills/verify-yonty-bot/ctl run-task --run "$R" --task proj#2    # 真的跑一个任务（假成员会干活并交回）

# event：走真渠道入口注入一条事件——先经 event_recording 录形状、再分发。
# say 是假 IM 直投的捷径；验渠道层（形状录制、卡片按钮回调、群 @ 判定、菜单事件）要用 event
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --text '在吗'
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --as mate --chat oc_g --chat-type group --text '大家好'
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind card --text '/status'        # 卡片按钮回调，--text 是按钮 value 里的 cmd
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind menu --text 'status'          # 菜单事件，--text 是 event_key；加 --as mate 可设置 operator_id 验证非主人/主人菜单权限
# 外部事件（webhook）：hook-add 走主人私聊建监听那条路（hook --do add 生权限请求，主人 /allow pN 后服务当场起真 HTTP 监听，
# 只绑 127.0.0.1 的随机端口）；--member 或 --task 顺手挂上事件来了交给谁。hook-send 用真签名打真 HTTP POST 到那个端口；
# --bad-signature 故意签错。回执里 status 200 才算收下、401 是签名不对；fired 是触发的 watch，new_tasks 是新起的活。
./.agents/skills/verify-yonty-bot/ctl hook-add --run "$R" --name fwd --member 负责人 --match hello
./.agents/skills/verify-yonty-bot/ctl hook-send --run "$R" --name fwd --body '{"text":"hello world"}'
./.agents/skills/verify-yonty-bot/ctl hook-send --run "$R" --name fwd --body '{"text":"hello world"}' --bad-signature
# 以某个在跑任务的身份执行 tasks.py 命令：实例起真身份套接字，服务起子进程按 pid 登记成那个任务（和产品 popen 起 runner 同一条认人路），
# 所以成员命令里申请权限（grant）、交活（handback）这些不再回“服务没在跑”。--task 写任务编号或短名；approved 的会先推一拍开工；
# 回执有 exit、stdout、stderr、receipt（命令最后一行 JSON）和跑完后的 task。
./.agents/skills/verify-yonty-bot/ctl task-cmd --run "$R" --task proj#1 -- handback --verdict done --evidence log.txt
printf '周报素材\n' > "$R/notes.txt"    # 下面 grant 要读的文件先建出来，不然申请读的是一个不存在的路径
./.agents/skills/verify-yonty-bot/ctl task-cmd --run "$R" --task proj#1 -- grant --read "$R/notes.txt" --why '写周报要看'
./.agents/skills/verify-yonty-bot/ctl wait --run "$R" --timeout 600    # 反复推拍子直到没有 approved/running 的任务，settled: true 才算落定
./.agents/skills/verify-yonty-bot/ctl ambient --run "$R" --timeout 180  # 手动拨一拍旁听拉取（假 IM 实例不起后台旁听线程；real 模式由真智能体判插不插话）
./.agents/skills/verify-yonty-bot/ctl restart --run "$R"                # 同一实例停再起（改 config.json 的语言、开关后用），回执写新旧 pid
# 搭场景（不花主控、负责人的模型回合）：
./.agents/skills/verify-yonty-bot/ctl member --run "$R" --name 宁宁 --agent claude --tools "Read Write"   # 写了 --tools 就是带范围的成员（会套沙箱）；--lead 同时设为项目主负责人
./.agents/skills/verify-yonty-bot/ctl fire --run "$R" --member 宁宁 --title probe --brief '在 notes.md 里写一行 hello 然后交回'
```

模型是假的，要它说什么得先排好（这是操作的一部分，不是内部接口——真服务里这些话是模型想的）：

```bash
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做'     # 主控下一轮要回的话；{repo} 会换成临时仓库路径
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - <<'EOF2'             # 项目主负责人下一轮交的话（[派活] 块写这里）
[派活]
仓库: {repo}
标题: 写一页文档
角色: 开发
验证: true
任务书:
写一页文档，验证用 true 跑过就算成。
[/派活]
EOF2
```

长文本用 `--file -` 从标准输入读，配合 here-doc，不落临时文件。真要落文件时放在 `_tmp/verify/` 下，不放系统临时目录。

抓手是稳定的：斜杠命令按字面发，成员按名字（如 `/talk 负责人`），任务按短名（`proj#2`），权限请求按编号（`/allow p1`）。没有坐标、没有序号位置。

## 证据

留什么：`--out` 存每一次 say 的回执 JSON（动作）和 `out`/`state` 的全量（结果）。放 `_tmp/verify/evidence/` 下，按功能起名，如 `help-reply.json`。`_tmp/` 已被 Git 忽略。

证据文件不进仓库，不 `git add`。合并请求正文里贴关键证据（跑了哪条链、结论、关键字段），不提交证据文件。

标准：

- 走真实用户路径：`say` 就是用户在 IM 发话，`tick`/`run-task` 是后台节拍和任务进程本来就会发生的事。不用 ctl 里没有的内部函数。
- 既留动作也留结果：say 的回执（动作）之外，用 `out` 或 `state` 核对副作用（任务状态、收件箱、投递出去的消息）。
- 看得见的和副作用都核：bot 回了什么话要看，`state` 里任务状态、权限请求状态也要看。
- 假的只有生产里本来就隔开的外部系统：飞书/企微（lark-cli、wecom-cli）、模型 CLI、systemd。git、任务状态机、投递、权限全是真代码。

## 收尾

```bash
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/stop.json
```

只关自己 start 出来的这一个实例（按运行目录里的 pid，核对其启动时间和命令行，绝不按进程名杀，也不误杀占了这个 pid 的别的进程）。`stop` 会等进程真的退出再返回，并在回执里给核对结果：`pid_exited: true`、`instance_dir_deleted: true`、`run_dir_deleted: true`。实例被 `kill -9` 后 `stop` 会核对 pid 已经不在了，直接按目录收掉临时实例目录和运行目录（回执 `note` 写「服务已经不在，按目录收的」）；进程还在但 ping 超时（如 `kill -STOP` 卡住）时先 SIGTERM、等 5 秒、再 SIGKILL，然后走同一条目录收尾。默认删掉整个运行目录；加 `--keep` 才保留运行目录和里面的 `server.log`，这时 `run_dir_kept: true`、`run_dir_deleted: false`。核对没过时 `stop` 返回非 0，并在 `left` 里列出剩了什么、保留现场。

收尾不删证据：`_tmp/verify/evidence/` 下的文件还在原处。要独立复核（默认不带 `--keep` 时）：

```bash
if kill -0 "$PID" 2>/dev/null; then echo '进程还在（不正常）'; else echo '进程已退出'; fi
if [ -d "$R" ]; then echo '运行目录还在（不正常）'; else echo '运行目录已删'; fi
```

每次失败后也要收尾。

## 替身盖不住的

ctl 起的实例里这些是假的：IM（飞书、企微都只是拦下发出的消息）、主控和成员的模型（按脚本回话，不真跑命令）、systemd、lark-cli、wecom-cli、gh 和网络、云端。它们盖不住下面这些，改到对应的文件或功能时，要在真实例上再验（默认由维护者在作者自己的实例上做；只能由主人做的写明交给主人）。

**`--agents real` 盖住一半：IM 仍是假的、消息照样拦下，但主控、负责人、成员用本机真的智能体 CLI。** 上表里「主控重写和改口」「智能体在任务里跑的命令」「各家智能体的钩子和权限」这三行，凡是要点在模型真实行为而不在 IM 渲染的，先用它验，不必等真实例：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --agents real --out _tmp/verify/evidence/start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --timeout 600 '…'   # 真模型慢，超时调大
./.agents/skills/verify-yonty-bot/ctl wait --run "$R" --timeout 600     # 后台任务在 runner 进程里真跑，用它等任务落定
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/stop.json
```

口径和边界：

- 谁真谁假：主控、负责人、成员全是真 CLI（回执 `agents.roles` 全是 `real`）；IM、systemd、gh、网络、云端仍是假的。默认 `tasks.default_agent=claude`；成员级指定（agy、devin、pi、zcode）走产品自己的成员档案和派活点名，验证前用 `--cfg` 把对应配置补齐（如 pi 不在 PATH 时给 `tasks.agents.pi` 写 `cmd`/`bin`）。real 模式默认 `disable_mcp: true`——真 CLI 会读用户级 MCP 配置，验证实例不连任何真服务；要验 MCP 用 `--cfg '{"disable_mcp":false}'` 显式打开。
- `script`/`lead` 在 real 模式报错：真模型排不了回复，要它做什么就在 `say` 的话里写清楚，像对真人提需求。
- 登录态用本机真 HOME 下的已登录 CLI，不在别的机器上登录；这会真花模型额度，省着用，每条验证把话说到点子上。
- PATH 上解析不到真 claude（没装 Claude Code，或沙箱里没放回登录态和程序）时 `start --agents real` 直接回 `ok: false` 并把这个实例收掉，回执的 `resolved` 写明解析到了哪几家、`error` 里列缺哪几家——不要为过这一关去装或登录智能体，把这条写进报告。
- 任务开工强制走 popen（runner 是服务进程的子进程），`stop` 按 pid 加启动时间核对后整树收掉真智能体子进程，不按名字杀；`stop` 回执的 `real_cleanup` 里 `left` 必须是空。
- `wait` 反复推拍子直到没有 approved/running 的任务（或超时）。`settled: true` 才算落定；成员对话轮也算任务。
- 实例、运行目录照旧一次性；doctor 在 real 模式改核「真 claude 在实例外、假 IM 命令在 PATH 最前」。

| 改到哪里 | 替身为什么验不出 | 到真环境怎么验 |
| --- | --- | --- |
| 卡片（`app/channels/` 的卡片渲染、按钮回调、`/members`、`/help` 卡片） | 假 IM 没有卡片能力，只回文字版 | 真飞书实例发命令看卡片，点按钮看回调 |
| 主控、负责人重写和改口的说法（重写提示、必须给主人看的失败） | 假模型只能排固定几句 | 真实例上让主控越权或失败一次，看主人最后收到的话 |
| 智能体在任务里跑的命令（`tasks.py` 的 `--do` 动词、通道命令、钩子） | 假模型不执行 Bash；ctl 的 `task-cmd` 能按某个在跑任务的身份真跑 `tasks.py`（走真身份套接字，`grant`、`handback` 等服务和任务记录的链路能验），但模型自己会不会发这些命令、带范围的成员在真沙箱里的钩子仍未验 | 真实例里让成员在任务中跑，看服务认没认；`--agents real` 可补上智能体真执行命令这一层 |
| 各家智能体的钩子和权限（`app/hooks/`、`agents.py`、权限判定） | 假模型不走真 CLI 的钩子 | 本机已登录的 Claude Code、agy、Devin、Pi、ZCode 各跑一轮 |
| 安装、升级、重启（`scripts/setup.py`、`scaffold.py`、`upgrade.py`、systemd 单元） | systemd 是假的，不真重启 | CI 的 Linux 容器矩阵；真实例上 `/upgrade` |
| 磁盘写满、文件被锁这类系统故障 | 替身只能换目录、改权限模拟 | 真实例上用 `chattr +i` 或小分区复现 |
| 合并请求、评审、云端（`app/platforms/`、`tasks_cloud.py`） | gh、网络、云端都是假的 | 测试仓库上真开一次合并请求 |

## 验收必检

- 先看 `git diff` 本分支改过的 `features/` 行，逐行核对不得跳过；收紧定义或安全类改动必须双头核验：负向拦截（该拦的拦住、失败回执可执行下一步）与 S1–S6 正常可用性（常规 `Read`/`Edit`/`MultiEdit`/`Bash`/`git`/`tasks.py`/读技能/读工作区外已批路径不误拦），两头都要有证据。
- 测试命令按 `tests.模块.类.方法` 点名（纯静态棘轮和 `test_acc_*` 整文件除外）；跑 `test_prompt_size_ratchet` 时带短路径 `TMPDIR=/tmp`。
- 改到功能地图或 `CHANGELOG` 对账时，发版后未发布段为空也要对照最近发版节、代码登记表和 `## 子功能` 位置守卫（`test_subfeature_items_not_appended_after_pitfalls`）。

## 小工具

`ctl` 在 `.agents/skills/verify-yonty-bot/` 下，可执行。`./.agents/skills/verify-yonty-bot/ctl --help` 和 `./.agents/skills/verify-yonty-bot/ctl say --help` 这类子命令帮助写全了参数。报错里带下一步该做什么（hint 字段）。常用序列：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --out _tmp/verify/evidence/start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R"
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/help' --out _tmp/verify/evidence/help.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/stop.json
```

同时跑多份可以：每份端口、数据目录都分开（端口随机分配），但各用各的运行目录，不要两个成员操作同一份。

功能地图在 [features/README.md](features/README.md)，全面回归时从上到下走。改到 tasks.py 的 `--do` 动词或服务直接答的斜杠命令时，先跑 `python3 -m unittest tests.test_featmap_ratchet`；它缺哪条、该补进哪个 features/ 文件会直接红出来，先补地图再验。
