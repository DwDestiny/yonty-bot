# 斜杠命令

> 1.5.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: slash-commands, help, task-clean-archive, task-detail, status-errors, upgrade-receipt, group-private-ops, structured-output, private-origin-detail, untitled-node-title -->

## 子功能

- `/help`：首屏按想做的事分七组（派活、看进度、管成员、定时和外部事件、权限、智能体和模型、系统），每组一句话和一个例子，每行不超过 48 个字符；`/help 组名` 展开这一组，`/help all` 看全部
- `/tasks`、`/task`（含 `/task info`）、`/tree`、`/undo`、`/why`：看任务、单个任务或需求树、撤回最近一次归属、这条任务在等什么。非主人只看得到服务认定由自己最初发起的任务；别人的任务和看不到的编号一样回「没有这个任务」，不露出标题、状态、分支、成员或预算。群友的 `/tasks` 只列他自己发起的任务：没有任务时回“你还没有任务、这里只列你自己的”，有任务时抬头也写明只列自己的。主人看全部。`/tasks` 的「最近结束」只列真正结束的交付任务：还开着的需求根（哪怕名下已有做完的子活）不列，成员对话轮按对话区列、不混进交付任务；`/task 短名#N` 详情固定有「交付结果：」和「没达成的项：」两段（在跑的也写占位），最后回报写出的合并请求没建成原因原样进这两段，不只放在通知里；`/tasks` 与飞书菜单操作共用 `actor.can_show` / `can_steer` 判定可见与可管，次要飞书应用按 `owner_ids_of` 与缓存认主人
- `/team`：看角色和各项目的长期工作；成员名下的事写成员现在的名字，改名后不留在旧名，退场成员名下已收的事不再列，临时成员按它正在做的事显示
- `/task clean 短名#N 存档后清`：删工作树。工作区里有没提交的改动时 `/task clean 短名#N` 不删，回执列头几个文件、给两条路（让负责人提交，或加“存档后清”，英文实例写 `archive`），不带 git 原话；存档后清只有主人能用，先把改动（含没跟踪的文件，软链按软链自己存）提交成任务分支上的一个存档提交再删，分支留着、回执写短哈希，存档没成就不删，回执带人话原因、一句 git 原话和按原因给的下一步；存档提交不跳过仓库自己的提交钩子或签名要求；还没开工、没有分支和工作区的任务（需求根这类）不报内部错误，直接回「这件还没开工，没有工作区可存档」；`/help 看进度` 和 `/help all` 里列了这一条
- `/task 短名#N`：看单个任务。换过人的任务带一行「换人前的改动在 wip 提交 <短哈希>（分支 …）」：换人前没提交的改动存在哪个提交里，记在任务记录上（`handover_wip`），不只写给新负责人
- `/todo`：要主人处理的事，一条一行
- `/status`：要主人处理的、在干的、额度；判断后端缺钥匙或缺 Claude Code 时，说明现在用本机规则和怎么修；事件形状录制打开、写不下或轮转满了也在这里明说；`project-secrets/` 根目录或项目密钥文件损坏时列出健康告警（坏项目、原因和修法，不带密钥值）；根目录是软链接、不是目录、权限过宽或属主不符时明确列出，并给出 `chmod 700` / `chown` 修法
- `/approve`、`/reject`：后接空格、Tab、换行、全角空格等任意空白分隔且参数非法时，当场回用法提示、不回落主控；后接字母的其他写法（如 /approved、/rejected）不误拦，合法审批与权限边界不变
- `/members`、`/member`：成员名单和给成员改名；改名后档案、会话、任务、触发器和已批权限跟着走
- `/talk`、`/back`：进入和退出成员直达，见 [talk.md](talk.md)
- `/bind`、`/unbind`：把群绑到一个项目或解绑；绑了以后这个群的消息直接交给项目主负责人
- `/schedules`、`/schedule`：定时任务清单和开关，见 [schedules.md](schedules.md)
- `/perms`、`/allow`、`/always`、`/deny`：权限请求，见 [perms.md](perms.md)。`/allow` 不带编号由服务直接回用法（「写法：/allow pN（权限请求的编号）。」，`model_calls_added` 是 0），不当普通话交给主控；主人在群里发 `/perms`、`/allow` 被请移步私聊，`/allow pN` 照办、群里只回「已批准」
- `/model`、`/agents`：看或换智能体、模型、思考档；看各家 Agent 程序版本；查版本时建的探针工作区（`yb-guard-*`）用完即删，普通仓库根不碰。`tasks.agents.agy` 只配程序没配模型时，显式写出的模型参与可用性判断：`/model 主控 agy <模型>`、成员 `--agent agy --model <模型>` 和后续派活能按这个模型用；都没给时回「要先指定模型」，写清 `/agents default agy <模型>` 或 member `--model <模型>`，不再误报“装了但用不了”
- `/usage`、`/quota`：看花费和额度；额度暂停时按回执换后端或继续
- `/cancel`：中止这个会话里正在跑的那一轮
- `/new`：结束当前话题，下一条开新会话。只有私聊里算命令：主人、同事都能在自己和 bot 的私聊里用，各管自己那个会话，回「好，翻篇了，新话题请讲。」（服务直接答，不起模型）。群友在群里发回「/new 只有主人能改。」；主人在群里发不当命令，照常交给主控（`tests/test_ambient.py` 的 `SlashRefusalTest`）
- `/stop 短名#N`、`/resume 短名#N`：停一个任务和复工一个任务；项目级停工已取消。仅主人可用，严格按群隔离（群里只能操作本群可见任务）。不带编号、写 `全部`/`all` 或项目名都只回用法和最多 10 条可见候选，不停任何任务。在跑的停在原地，排队的不开，复工接着干；终态任务拒停/复工并清陈旧 `held`；旧 `state/team3.json["held"]` 启动自动迁为任务级 `held` 与 `held_migrated`（保留旧键支持回滚、未迁完失败关闭）
- `/upgrade`：主人私聊发起升级；`升级回执` 不写异常类名，要写清现在跑的版本、有没有回滚、下一步做什么。版本显示走唯一的显示函数：生成/升级实例时 `yonty-bot.json` 记 `builds`（当前提交离最后一次改 `VERSION` 的提交隔了几次主线合并，不依赖标签；浅克隆、没有 git、源码不是仓库就不写），中文写“6.0.0 之后第 20 次更新（a66f72b）”、英文写 “6.0.0 + 20 updates (a66f72b)”（1 次用单数），`builds` 0 次只写版本号，没有 `builds` 的老记录带短提交号“6.0.0（a66f72b）”；完成/失败/排队回执、`/status`、启动日志、自动更新提醒、`/updates` 都这样显示，升级回执写清从哪到哪（没有旧值只写新的）；守则抬头和写进提示词的地方不改，`diag --errors --versions` 仍按版本归类
- 升级回执的旧提交号：升级记录没写时认 `prev`（升级前在用的 release 名），跟新的一样或取不到就只写版本号；“已批项目外权限现在跨 harness 有效”（`perms_cross_harness`）只发给从 5.4.1 以前升上来的实例
- `/updates`：看版本更新和升级入口；`/retro`：看复盘汇总或触发复盘分析；`/decide`：看决策点模式和退回统计；`/persona`：看常驻提示词清单
- `/listen`：旁听开关的默认命令写法（实例可配置）；只有主人能改，而且只在群里算命令：主人在群里发 `/listen`、`/listen status` 看这个群开没开，`/listen on`、`/listen off` 开关，都由服务直接答（不起模型）。群友在群里发这几种写法回「/listen 只有主人能改。」；私聊里发不当命令。旁听判断问后端时带的守则“群聊旁听”一节按实例语言认（标题词登记在 `app/i18n.py`，中英两种节都认；`tests/test_ambient.py` 的 `AmbientJudgeLanguage`）。旁听判断选有 `structured_output` 的一家：agy 走 stream-json 时有（零工具单轮带官方 `--json-schema`，只认交回的 `structured_output`；只回一段话的老版本不插话），`tasks.agents.agy.transport` 写 `acp` 时没有、自动关旁听（`tests/test_noclaude_chat.py` 的 `AgyOnlyChatTest`）
- 英文界面按英文语法落地：带数量的词按单复数（`/retro`、定时、项目、权限等），引号统一；打断通知的抬头带原因；开工、完成、卡住这些回报的标题用真正对应节点的标题（对话轮代收了下级回报时写下级那件的标题），空标题记录进「最近结束」不留逗号前空格
- 共同规矩：斜杠命令由服务直接回答，不调模型（不花额度）；多数主人命令只在主人私聊里算数

- `/status --errors` 与 `tasks.py diag --errors`：读 `logs/bridge.log`（含轮转文件），默认 7 天最多 60 天，按日期和异常类型/最后产品代码位置归类，最多 15 类；默认只给类型和位置，`--detail` 才给脱敏原文，`--versions` 才列全版本和启动时间；这次启动以后又出现的排最前并标次数，窗口内写经过几个版本、几次启动和最近一次启动；成员任务里不给用，主人 `/status --errors` 同权限，服务所在机器的命令行也能用；`--days` 越界、日志缺失/读不了/轮转缺号/时间戳不连续会明说
- `/upgrade` 的版本展示标签与“已是最新”口径：完成、失败、排队、已是最新、回滚回执都用同一显示函数写版本（含 `builds` 与短提交：正式版只写版本号，之后第 N 次更新写“6.0.0 之后第 N 次更新（短提交）”，老记录带短提交），升级回执统一写“从 … 升到 …”，没有旧值只写新的；“已是最新”照实写版本号，不再出现两个一样的提交号
- 主人群里对私聊起源任务发带编号的操作命令（`/task cancel|redo|clean|close|reassign|void|move 短名#N`、`/approve 短名#N`、`/reject 短名#N`，`/approve` 只写号也算）和看明细同口径：只回一句“这件是私聊里派的，到私聊里看。”，不执行、不回显私聊编号；群里发起的照常
- 无标题节点的兜底名：`/task`、`/task info` 首行与 `/tree`、`/tasks` 用同一个名字（中文“没起标题的需求 / 没起标题的工作”，英文 `Untitled need` / `Untitled work`），不留尾空格；`/tasks` 的「最近结束」不留逗号前空格
- `/updates` 更新历史只记一条准确步骤：Claude Code 换新版自测阶段没测成（`NotTested`）时，自测已启动记安装通过、下载阶段失败记未装成并带原因，不再出现一成一败两条矛盾记录
- 智能体更新自测、`/agents drill` 与升级后自测统一没测成口径（`ok is None`）：账号停用、额度用完、网络或环境缺失等没测成不写 `fail`、不写 `tried`、不推 `/agents skip`/`/agents issue`、不算适配失败；只有确认真失败才写 `fail` 并给选项；混合步骤真失败优先于没测成；同一版本全部通过清掉残留 `fail`
## 怎么到这里（用户的角度）

- 飞书里打开和 bot 的私聊，输入框敲 `/help` 发出去；其他命令同理
- 同事在群里发 `/help` 也能得到回答（看进度类）；主人专属命令（如 `/model` 换模型、`/stop`、`/resume`）只有主人能用，其中 `/model` 只在主人私聊里算命令，主人可在群里对本群可见任务用 `/stop 短名#N`、`/resume 短名#N`，且严格隔离私聊与他群

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/slash-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/help'   --out _tmp/verify/evidence/help.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/model'  --out _tmp/verify/evidence/model.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/status' --out _tmp/verify/evidence/status-say.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/agents' --out _tmp/verify/evidence/agents.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/tasks' --out _tmp/verify/evidence/tasks.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/team' --out _tmp/verify/evidence/team.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/todo' --out _tmp/verify/evidence/todo.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms' --out _tmp/verify/evidence/perms-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/why proj#1' --out _tmp/verify/evidence/why.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/allow p1' --out _tmp/verify/evidence/allow-none.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/stop proj#1' --out _tmp/verify/evidence/stop.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/resume proj#1' --out _tmp/verify/evidence/resume.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/stop' --out _tmp/verify/evidence/stop-all.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/resume' --out _tmp/verify/evidence/resume-all.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/stop 全部' --out _tmp/verify/evidence/stop-all-word.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/resume 全部' --out _tmp/verify/evidence/resume-all-word.json
```

看到这些才算好的：

- 每条命令的回执 `messages` 里都有一条 `回消息`，`model_calls_added` 是 0（服务直接答，没调模型）
- `/help` 的回执里有「派活」「看进度」「管成员」「定时和外部事件」「权限」「智能体和模型」「系统」七个组名，有 `/projects init <仓库路径> [成员名]`、`/tasks`、`/schedules` 这些例子；每行不超过 48 个字符（`python3 -c "import json;print(all(len(l)<=48 for m in json.load(open('_tmp/verify/evidence/help.json'))['messages'] if m.get('text') for l in m['text'].splitlines()))"` 是 True）。`/talk 成员名`、`/back` 在首屏看不到，发 `/help 管成员` 才有
- `/model` 的回执第一行以「主控：」开头（没固定模型时是「主控：Claude Code · 模型和思考档未固定，由 Claude Code 当场决定」），后面有换法（`/model 主控 opus xhigh`）
- `/status` 的回执里有「服务正常。」；没有待办时写「没有要你处理的事。」
- `/members` 的回执里有主负责人「负责人」；`/tasks` 在没有任务时说没任务；`/team` 服务直接答（`model_calls_added` 是 0）；初始实例还没有长期工作，回“还没有…可显示”的空状态，任务跑完后列出正在做事的成员（含临时成员）
- 这六条也都是服务直接答（`model_calls_added` 是 0）：`/todo` 没有待办时回「没有要你处理的事。」；`/perms` 回「没有等你定的权限请求。」；`/why proj#1` 没有这个编号时回「没有这个任务：找的是“proj#1”。」（和看不到的任务回得一样，不拿决策记录承认它）；`/allow p1` 没有这条请求时回「没有 p1 这条请求。」（不是报错出去给模型）；`/stop proj#1`、`/resume proj#1` 按任务编号停/复工；不带编号、写项目名或 `全部` 的 `/stop`、`/resume` 只回用法和候选任务编号，不停任何任务


### `/tasks` 的最近结束和 `/task` 的固定交付段

这条链在干净实例里编号正好是 proj#1（需求根）、proj#2（负责人对话轮）、proj#3（派出去的活）；实例不空时按 `tasks` 回包里的实际编号改。先排好主控和主负责人的话，再把假成员这次交回写成带“合并请求没建成”的正文：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/taskdetail-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做' --out _tmp/verify/evidence/taskdetail-1-script.json
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - --out _tmp/verify/evidence/taskdetail-2-lead.json <<'EOF2'
[派活]
仓库: {repo}
标题: 写一页文档
角色: 开发
验证: true
任务书:
写一页文档，验证用 true 跑过就算成。
[/派活]
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '开工' --out _tmp/verify/evidence/taskdetail-3-say.json
./.agents/skills/verify-yonty-bot/ctl tasks --run "$R" --out _tmp/verify/evidence/taskdetail-4-before.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/task proj#3' --out _tmp/verify/evidence/taskdetail-5-running.json
BASE=$(python3 -c "import json; print(json.load(open('_tmp/verify/evidence/start.json'))['base'])")
mkdir -p "$BASE/fake-state"
cat > "$BASE/fake-state/reply-3.txt" <<'EOF2'
结论：PASS（服务复跑验证命令通过）

做完了登录改造。

服务已推送分支 bot/proj-1，合并请求没建成：远端拒绝了草稿请求
EOF2
./.agents/skills/verify-yonty-bot/ctl run-task --run "$R" --task proj#3 --out _tmp/verify/evidence/taskdetail-6-run.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/taskdetail-7-tick.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/tasks' --out _tmp/verify/evidence/taskdetail-8-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/task proj#3' --out _tmp/verify/evidence/taskdetail-9-done.json
```

看到这些才算好的：

- `taskdetail-4-before.json`：proj#1 是 open 的需求根，proj#2 是 `chat: true` 的负责人对话轮，proj#3 running；它们不是一类东西
- `taskdetail-5-running.json`：活还在跑，详情也固定有「交付结果：还没有交付结果。」和「没达成的项：没有记录。」
- `taskdetail-8-list.json`：「最近结束」里有 `proj#3 完成 写一页文档`；没有 proj#1（它还开着，不能因为有子活做完就算结束），proj#2 只出现在「在对话的成员」区
- `taskdetail-9-done.json`：详情里 `交付结果：` 后有成员交回正文，`没达成的项：` 下列出 `合并请求没建成：远端拒绝了草稿请求`；服务复跑验证的注也在交付结果里，不覆盖这两段的固定格式

### 一轮一个发起人和非主人可见性

另起一个干净实例（仍把运行目录放进 `$R`）。不要排主负责人的话，让两轮直达都停在待跑状态：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/visible-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '负责人：主人第一件事' --out _tmp/verify/evidence/visible-1-owner.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '负责人：同事第二件事' --out _tmp/verify/evidence/visible-2-mate.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/visible-3-state.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '/task proj#2' --out _tmp/verify/evidence/visible-4-owner-task.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '/tasks' --out _tmp/verify/evidence/visible-5-mate-tasks.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/tasks' --out _tmp/verify/evidence/visible-6-owner-tasks.json
```

看到这些才算好的（干净实例里主人那轮是 proj#2、同事那轮是 proj#3；编号不同就按 state 里的实际 ref 改）：

- `visible-3-state.json`：主人和同事的话分属两个负责人对话轮，不是同一轮里两条原话；两轮 `chat` 都是 true，inbox 正文的 `who` 分别是小王和同事甲。这就是“一轮一个发起人”的用户可见边界：服务不为了省事把两个人塞进同一轮再从严
- 同事问主人那轮 `/task proj#2` 回「没有这个任务：找的是“proj#2”。」，`model_calls_added` 是 0；不泄露标题、状态、分支、成员或预算
- 同事的 `/tasks` 只列同事甲那轮；主人的 `/tasks` 两轮都列。它俩都不是交付任务，所以出现在「在对话的成员」区，不出现在「交付任务」或「最近结束」

### agy 只配程序没配模型

这条要在启动实例时配 `tasks.agents.agy.bin`，所以另起一个实例。下面先造一个只回答 `agy models`、`--version`、`--help` 的假 agy；它不跑任务，只用于可用性判断：

```bash
mkdir -p _tmp/verify/agy-fake
cat > _tmp/verify/agy-fake/agy <<'EOF2'
#!/usr/bin/env python3
import sys
a = sys.argv[1:]
if a == ['models']:
    print('Fetching available models...')
    print('gemini-4-neon-high\tGemini 4 Neon (High)')
    print('gemini-4-neon-low\tGemini 4 Neon (Low)')
    print('gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)')
    sys.exit(0)
if a[:1] == ['--version']:
    print('agy 1.0.0')
    sys.exit(0)
if a[:1] == ['--help']:
    print('--input-format --output-format --conversation --model --effort --sandbox acp')
    sys.exit(0)
sys.exit(0)
EOF2
chmod 755 _tmp/verify/agy-fake/agy
AGY=$(pwd)/_tmp/verify/agy-fake/agy
CFG=$(python3 -c 'import json,sys; print(json.dumps({"tasks":{"agents":{"agy":{"bin":sys.argv[1]}}}}, ensure_ascii=False))' "$AGY")
START=$(./.agents/skills/verify-yonty-bot/ctl start --name agy-no-default --cfg "$CFG" --out _tmp/verify/evidence/agy-no-default-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/agy-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl member --run "$R" --name 无模 --agent agy --out _tmp/verify/evidence/agy-1-no-model.json || true
./.agents/skills/verify-yonty-bot/ctl member --run "$R" --name 有模 --agent agy --model gemini-4-neon-high --out _tmp/verify/evidence/agy-2-with-model.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/model 主控 agy' --out _tmp/verify/evidence/agy-3-model-missing.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/model 主控 agy gemini-4-neon-high' --out _tmp/verify/evidence/agy-4-model-picked.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/agy-5-stop.json
```

看到这些才算好的：

- 配了程序、没配默认模型时，不带模型的两条都被拒并说「Antigravity 要先指定模型」：给出 `/agents default agy <模型>` 和 member `--model <模型>` 两条路，并列 `agy models` 查到的可选 ID；`agy-1-no-model.json` 的 `ok` 是 false（命令退出码 1 是预期）
- 显式给的模型参与可用性判断：`agy-2-with-model.json` 的 `ok` 是 true，`/model 主控 agy gemini-4-neon-high` 回「主控换成 Antigravity · gemini-4-neon-high」；都不再说“装了但用不了”
- 这两条斜杠命令都是服务直接答（`model_calls_added` 是 0）。完整可用性矩阵由 `tests/test_agents.py` 的 `test_explicit_model_counts_for_agy_without_configured_default`、`test_missing_agy_model_says_model_must_be_chosen_not_unusable`、`test_model_ctrl_accepts_explicit_listed_agy_model_without_configured_default` 守

### `/task clean` 存档后清

先派一件活跑完（照 [dispatch-report.md](dispatch-report.md) 的链到 proj#3 done）。工作树路径从任务记录里读出来（只读，找目录用），弄脏它——成员干活本来就可能留下没提交的文件，直接从文件系统写：

```bash
INST=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['instance'])" <起实例时存下的 start JSON 或回执路径>)
WT=$(python3 -c "import json; print(json.load(open('$INST/state/tasks/3/task.json'))['worktree'])")
echo 没提交的改动 > "$WT/dirty-notes.txt"
mkdir -p "$WT/scratch" && echo x > "$WT/scratch/todo.txt"
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/task clean proj#3' --out _tmp/verify/evidence/clean-1-dirty.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/task clean proj#3 存档后清' --out _tmp/verify/evidence/clean-2-archive.json
```

看到这些才算好的（本文件维护时逐条在实例上实测过）：

- `clean-1-dirty.json`：拒删回执列出 `dirty-notes.txt` 和 `scratch/`、给两条路（让负责人提交，或发存档后清），没有 git 原话（`use --force` 一类）
- `clean-2-archive.json`：回执写「proj#3 的改动存成了存档提交 <短哈希>，工作树删了，分支 bot/proj-3-… 留着。」；工作树目录不在了，任务分支还在，存档提交里 dirty-notes.txt 和没跟踪的 scratch/todo.txt 都在
- 存档后清只有主人能用：同事身份（`--as mate`）发同一条被拒

### 判断后端缺 Claude Code 时的 `/status`

主人在实例配置里选 `decide.backend: haiku`；机器上没有可执行的 Claude Code 时，本次判断退回本机规则，`/status` 要写清。判断结果本身由 `tests/test_acc_decide_default.py` 验收；这里走 `/status` 这条真实用户路径。`--cfg` 是启动验证实例前的配置补丁，和主人改完 `config.json` 再启动等价：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name decide-missing \
  --cfg '{"decide":{"enabled":true,"backend":"haiku","points":{"ambient":"shadow"}}}' \
  --out _tmp/verify/evidence/decide-missing-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
CLAUDE_DIR=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['fake_claude_dir'])")
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/decide-missing-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/decide-missing-welcome.json
chmod a-x "$CLAUDE_DIR/claude"   # 假 Claude 还在原处但不可执行：对服务来说就是 PATH 里找不到能用的 Claude Code
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/status' --out _tmp/verify/evidence/decide-missing-status.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/decide-missing-stop.json
```

看到这些才算好的：

- `/status` 的回执 `model_calls_added` 是 0，文字里有「判断后端 haiku 没找到 Claude Code，现在用本机规则」。
- 同一处不写「没配钥匙」，也不写异常类名。
- `stop` 的回执里 `pid_exited`、`instance_dir_deleted`、`run_dir_deleted` 都是 true。



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `updates.auto_patch`：Yonty Bot 自己的补丁版（只变 z）要不要空闲时自动升：开了才升，走的是 `/upgrade` 同一条路（先跑全量测试，新服务起不来就回滚），同一版只自动试一次，升完或没成都私聊你。有人工步骤的版本、小版本和大版本照旧只提醒。`lark-cli`、`wecom-cli`、`mcporter` 的补丁版不受这个键管，照旧自动装
- `updates.ci_check`：`/upgrade` 核目标提交 CI 时必须为 `success` 的汇总检查名；`skipped`、`neutral`、只有无关检查成功、或只有外部 commit status 成功都不算绿。目标提交若有 `v<版本>` 标签指向它，且该标签对应非草稿、非预发布的正式 Release，按已经验证处理
- `updates.enabled`：每天查新版。主人私聊 `/updates` 看和控制；`/updates off` 之后底层 Agent 程序的新版也只提醒、不自动换（见下面“Agent 程序的版本和更新”）
- `updates.issue_repo`：Agent 程序更新自测没过时，议题草稿提交到哪个仓库（`owner/repo`）。改成空串是不要仓库，只给草稿、主人自己贴
- Claude Code 自动换新版前的检查：装进独立目录 → 版本号、`--help` 参数（`app/deps.json` 的 claude 那一项）→ 护栏自检一轮（一次性目录和设置文件，钩子走 `hooks/agent_hook.py` 和 `command_guard.py`，连着核 stream-json 的 init、result、usage 和 `--resume`）→ `--cache-check` → 切换前看任务；不再跑整套单元测试。没过记 tried/failed、同一版不再自动试；没测成不记、下次每日检查再试、同一版连续 3 次告诉主人一次；老的“整套测试超时”记录新版起来后清掉（`tests/test_agent_updates.py` 的 `ClaudeGuardTest`、`tests/test_updates_decide.py`）。
- `updates.guard_model`：Claude Code 护栏自检用的模型，没写用 haiku。
- `version`：见 docs/config.md
- `versions`：见 docs/config.md
- `service_name`：systemd 服务名 / launchd 标签后缀

## 容易看错的地方

- 斜杠命令的回应只有一种 `回消息`；同一轮里可能先有飞书表情回应（`飞书表情回应`，OnIt），那是服务在说「收到了」，不算答案。
- 刚启动的实例按第一次上手算：主人的第一句私聊（哪怕是斜杠命令）会先多一条固定欢迎（「已就位」），只此一次，不算命令的答案。要回执干净，先发一句「在吗」把它用掉。
- 同事身份发 `/model` 会被拒（「/model 只有主人能用。」）；主人但在群里发只限私聊的命令会被要求挪到私聊（`/updates`、`/decide`、`/retro` 回「请在私聊里发。」，`/status` 回「为避免发到群里，请移步私聊。」）。这两个不算 bug，是设计。
- 主人在群里发明细清单类命令也一样被请移步私聊（回「为避免发到群里，请移步私聊。」，清单不进群）：`/perms`、`/status`、`/members`，以及不带参数或只写 `list` 的 `/schedules`、`/tasks`、`/task`、`/why`、`/allow`。带编号的动作照办：主人在群里回 `/allow pN` 回执只有一句「已批准」（拒绝回「已拒绝」），不带请求和结果的明细，私聊里才回明细；`/task 短名#N`、`/why 短名#N` 在群里照常回答（`tests/test_perms.py` 的 `SlashPrivacyTest`）。
- `/tasks` 在刚启动的实例里也可能列出主负责人的对话轮——那是成员会话不是派出去的活，看 `chat` 字段区分。
- `/allow` 不带参数由服务直接回用法（「写法：/allow pN（权限请求的编号）。」，`model_calls_added` 是 0），不当普通话发给主控；主人在群里发则被请移步私聊。`/why` 不带参数同样由服务直接回用法；验任务排队答案要带上编号：`/why proj#1`。
- 没有 p1 这条请求时 `/allow p1` 也走服务直接答（「没有 p1 这条请求。」），这不是失败：它在告诉你编号过期或没建过。

- 主人在群里点编号看明细（`/task info`、`/task brief`、`/why`、`/tree`）：任务是私聊里发起的（origin 是私聊，或它所在的需求根是私聊起源）只回一句“这件是私聊里派的，到私聊里看”，标题、任务书、原话不进群；群里发起的照旧能看。判私聊起源只走 `private_origin_task`（看 origin 的 chat_type）。行为在 `tests/test_tasks.py` 的 `PrivateOriginDetailTest`。
- 斜杠命令在群里只写动词不写编号：登记表里的命令逐个裸发一遍，回执不带私聊里派的标题、事名和私聊里建的定时任务（`/team` 请回私聊，`/model` 不列在干的任务，其余是回用法或请回私聊）；主人私聊里照旧。行为在 `tests/test_tasks.py` 的 `GroupBareCommandSweepTest`。
- `/undo` 在群里只撤群里发起的需求根上最近那句原话，不碰私聊里发起的需求根（撤了要把那句私聊原话交给群里的主控）；主人私聊里照旧。行为在 `tests/test_tasks.py` 的 `PrivateOriginDetailTest.test_undo_in_group_leaves_private_need_roots_alone`。`/stop`、`/resume` 在群里：只能操作本群非私聊起源的任务；对私聊起源任务只回“这件是私聊里派的，到私聊里看。”，不执行也不回显编号；不带编号的候选只列本群非私聊起源且同会话的任务。行为在 `tests/test_tasks.py` 的 `PrivateOriginDetailTest`。

- 群聊可见性与回执（grpboard63）：`/task`、`/why`、`/tree`、`/approve`、`/reject`、`/stop`、`/resume`、`/undo`、裸 `短名#N`/`#N` 在群里先按 `visible_pool` 解析同群且可见的任务；私聊起源指回私聊，他群拒收，不露编号/标题/原话。`/undo` 行级按 `group_entry_visible` 过滤来源；`/stop`、`/resume` 和群无参 `tasks.py tree` 走同一可见性口径，`tasks.py tree` 无参空回 `tree.group.empty`。
