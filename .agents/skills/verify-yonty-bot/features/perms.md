# 权限请求三选项

> 1.5.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: perms, permission-requests, perm-timeout-late-click, public-post-guard, mr-public-scan, push-scan, scrub, scrub-appid-email, credential-guard, claude-readable-notes, guard-replay, permission-denial-text, allow-extra, command-guard, rules-language, actor-visibility, act, reg, psecret, mergepr -->

## 子功能

- 危险的事（花钱、对外、读私密、不可逆、改配置、同事请求、项目外权限）要主人点头，统一记成权限请求，编号 pN
- 发起人与可见性唯一入口 `app/actor.py`：次要飞书应用认主人（`owner_ids_of` / `apps[].owner_open_id` 及缓存 TTL 与配置指纹），`always_key` 按不可变用户 ID 归属（不按可改显示名），`/tasks` 与飞书菜单共用 `can_show` / `can_steer`，同事经主负责人拆派的子任务对其可见可管，同群不同成员按发起人隔离
- `/allow`、`/always`、`/deny`：三个统一选项。`/allow pN` 允许一次；`/always pN` 总是允许并绑在主体上成规则；`/deny pN` 拒绝
- `/approve`、`/reject`：兼容老编号的批准、拒绝入口；pN 统一走权限请求账本，gN、mN、动作编号能找到对应请求时进同一个决定入口
- `/perms`：看等你定的请求、总是允许的规则、成员已批的项目外权限；收回用 `/perms revoke 成员 序号`。任务取项目外仓库的“总是允许”绑在项目上（主体写“项目 短名”），收回写 `/perms revoke 项目短名 序号`，和成员同名的项目写 `项目:短名`，见 [fetchrepo.md](fetchrepo.md)
- `mergepr`（受控合并审批执行器）：`tasks.py merge` 的审批入口走 `app/merge_pr.py`；在岗项目负责人或开线成员在主人私聊发起的任务里申请，同成员同仓可 `/always` 成规则（以后同成员同仓主人私聊任务里的合并自动执行）；同一 PR 有新提交时顶替灰旧卡并广播已解决；批准可在任务结束后跨轮进行，合并结果进任务收件箱
- 同事派的活、同事建的定时任务都是「同事请求」：主人批了才算数（不批的话活停在 pending、定时任务停在 proposed）。同事在自己私聊里叫名字直达负责人，负责人顺着这话派活也按同事发起先请主人批准。群友经主控转交给负责人后，负责人再 `[派活]`、`dispatch` 或拆出的后续任务继承同一个非主人发起人，也走这条批准
- 同事/群友派活的权限请求正文只留批准要看的：谁、派给谁、做什么、仓库或范围、花费上限一行、怎么批怎么拒；预算依据和过长的任务书明细不进请求正文，在 `/task`、`/task info` 详情里看；危险提示和范围一项不丢
- 英文实例的“已请主人批准”等等批回执句首大写、写成自然英文（“The owner has been asked for approval”）
- 超时自动拒绝并挂起，7 天内还能补批
- 权限判定按中立能力表：角色档案写能力名，五家智能体各自翻成它的工具名判定；禁用工具写错能力名会当场说清，同类请求在同一主体上按同一套规则合并、总是允许和收回
- 凭据护栏：家目录下的凭据目录和文件只有一份清单（`wfpath.CREDENTIAL_HOME_NAMES`：`.ssh`、`.aws`、`.azure`、`.aliyun`、`.tccli`、`.config/gcloud` 等云厂商的目录和 `.config`、`.netrc`、`.git-credentials`，名字不分大小写）。读文件、搜内容、找文件、写、改的结构化工具碰到清单路径，任何轮次都硬拦（主人私聊也没有例外）；搜索拿家目录或它的上级当根也拒。Bash 分两层判：第一层原样用主线粗规则 `shell_reads_credentials`（读文件程序和清单路径同时在一条命令里就碰了凭据，切不开失败关闭）；说没碰凭据时再用第二层新分析器查 `..` 绕回、变量、通配、软链、代码里的字面路径（按命令顺序跟踪可能的当前目录、展开字面赋值/`for` 列表、解开软链、通配先按段比清单再有限展开，`find -exec` 和管道进 `xargs` 的读文件程序按读算，`xargs -I{}` 填进 `sh -c`/`bash -c`/解释器也按读算），查到真读就拦。第一层说碰了凭据时默认拦，只有命令里每一处凭据路径都被新分析器认出来并归进集中的例外表 `CRED_EXCEPTIONS` 才放行：登录选项（`ssh`/`scp`/`sftp` 的 `-i`/`-F`/`-o`、`rsync -e`/`--rsh` 里的 `ssh -i`，`ProxyCommand` 这类要起的程序按嵌套命令判）；只看名字和元数据（`ls`/`stat`/`du`/`readlink`/`test`/`[ -e -f ]`、`find` 只列名字，`cd`/赋值这类不看内容的命令）；引号或反斜杠保护且没交给 shell/`expanduser` 再展开的 `~`；自己会话目录的 `subagents/`、`tool-results/` 只读（`cd` 进去或按绝对路径的 `sed -i`、`perl -pi`、`truncate`、`rm`、`python` 改写都拦）；按真实当前目录算落点不在凭据里（含 `~/.claude` 可读说明）；提交说明、heredoc 正文、`echo`/`printf` 和解释器里未展开的字面文字这类纯文字。有一处没认出来（切不开、没走到、不确定）就拦；4 万字以上超长命令只走第一层粗规则。写操作只管读凭据：`rm`/`mv`/`chmod`/`chown`/`truncate`/`sed -i`/`perl -pi`/`mkdir`/`touch`/重定向写入主线放行的一律照旧放行（含 `~/.claude/skills`、`commands`、`_tmp`、`projects/…/memory/`、`~/.config`、`~/.ssh`），主线本来就拦的照拦；唯一多拦的写是自己会话的 `subagents/`、`tool-results/` 和 `/tmp/claude-<uid>/…/tasks/` 输出（只读），别的会话记录读照拦、写按主线；`~/.claude/projects` 下作为 Bash 写目标的路径不再被隐私钩子按读拦。通配模式不把盖住父目录当盖住更深文件（`cd 不存在 && … wc -c *` 不再误撞实例配置）。写脚本再跑、外部环境变量、数组、复杂 `${…}`、管道接非 xargs 消费者、编码拼接的拦不住。没带范围的任务和成员不进沙箱，这两层就是它们对凭据的全部边界；带范围的成员在箱里，箱里看不到家目录下的凭据目录。申请读凭据永远退回（名单见 docs/boundary.md 的 5.1）。测试：`tests/test_scope_guard.py` 的 `CredentialGuardTest`（含两层判定对照矩阵、写操作 12×10 主线对照、自己会话目录只读、字面赋值/循环/find/xargs、非读取放行和长命令性能）、8 份 `tests/test_acc_credpath61*_replay.py`（`credpath61`、`61b`、`61c`、`61e`、`61f`、`61g`、`61h`、`61i`） 回放、`tests/test_acc_secfix2_replay.py` 的 `test_e_*`
- Claude 后台子任务输出：轮询 `/tmp/claude-<uid>/…/tasks/*.output` 或读钩子输入认出的同一工作目录 `~/.claude/projects/<名>/<会话>/subagents/`、`tool-results/` 的落点，只读放行；先 `cd` 进自己这次会话目录（或这两个子目录）再读相对路径同判。主会话 `.jsonl`、会话目录本身、别的项目、绕出的软链和写入照拦
- `~/.claude` 里给智能体读的说明不算凭据（`wfpath.CLAUDE_READABLE`：`skills`、`commands`、`agents`、插件的 `cache` 和 `marketplaces`、`CLAUDE.md`）：任何轮次都能读，不能写；登录态、设置、会话记录照拦，`..`（含先 `cd` 进技能目录再往上爬）和软链接绕过去的也拦；软链的技能能读，经 `~/.claude/skills` 写照拦；`~/.claude` 自己是软链时判法一样。带范围的成员和定时任务要先批过那个目录才读得到
- 升级前护栏重放：`scripts/guard_replay.py` 用实例最近真实执行成功的 Claude 工具调用，在实例当前护栏和新代码目录的护栏上各判一次，只报告新护栏新增的拦截和新增放行；重放只调护栏判定、不执行工具，实例状态、任务收件箱和设备租约都落在临时影子实例。身份按会话状态或任务工作树原样还原，还原不了不猜、单列；非 Claude 原生会话记录本版不接入，在未覆盖项写清。行为测试：`tests/test_guard_replay.py`。操作步：升级前在仓库根跑 `python3 scripts/guard_replay.py <实例目录> <新代码目录>`（`--days` 回看天数，默认 7；`--limit` 去重后最多重放多少条，默认 120；`--json` 出机器可读 JSON）。退出码 0 是没有新增拦截；1 是有新增拦截，先看输出里“新增拦截”按原因分组的条目和脱敏例子，定了再升；2 是输入不对或护栏装配失败，原因在标准错误一行 `guard_replay: …` 里。输出第一行是“护栏重放：最近 N 天，Claude 成功调用 X 条，去重后重放 Y 条，身份不明 Z 条”；“未覆盖 / 注意：”一节写明没判到的：有“N 个会话文件超过读取上限，只取尾部，截掉前面 M 行记录，可能漏掉窗口内较早的调用”就是被截断了，用 `--max-file-mb`（默认 32）、`--max-rows`（默认 200000）调大再跑；“去重后的调用超过限量，少回放 N 条；可用 --limit 调整”同理。`--json` 时这些都在 `uncovered` 数组里
- 公开发帖护栏：往公开仓库发帖（`gh issue create`、发评论、建合并请求、改 issue、写接口）只认看得清正文的写法——标题、正文是字面文字，定界符加引号的 heredoc 直接交给 gh，这条命令开始前就在的正文文件（`--body-file`、`--input`、`-F 键=@文件`，而且命令里只有 `cd` 和 `gh`）；看得清的正文不许带实例的私人信息（主人真名、同事的名字、飞书 ID、私人路径），拦下时提示换成“主人”“同事”；其余写法（命令替换、变量展开、管道、重定向、正文文件陪着别的命令）一律拒并提示分两步；只对公开仓库拦，可见性看服务缓存的 `gh repo view` 结果，判不出按公开算。防手滑，不是安全边界：`bash -c`、`eval` 包着整条 gh 的不追，群名目前没有写入来源
- 建合并请求命令的同一道检查：成员平时用 tasks.py mr 建草稿合并请求，命令里没有 gh，钩子看不到，由服务在发请求之前用同一份判法扫标题、源分支名、目标分支名和正文（`--body`、`--body-file` 都一样）。命中就不建，回一句说清是哪一类、在标题、分支名还是正文第几行、怎么改，原话不回显；分支和已推的代码没动，改完重跑就能建。只对公开仓库拦，私有仓库、云效照旧；主人私聊让主控建的那条路一样查。行为测试：tests/test_platforms.py 的 `MrPublicPostGuardTest`
- 推送前的提交说明扫描：`git push` 的 pre-push 钩子（成员自己推、主控推、服务替成员推都走这里）扫这次新推上去的提交（远端还没有的）的整段说明——标题、正文、署名行，连代码块、行内代码、网址——用同一份判法（wfpath.post_private_hits）；命中就不推，回执说清哪个提交、第几行、哪一类，并给不开编辑器的改法（分支头 `git commit --amend -F`，更早的提交用 `GIT_SEQUENCE_EDITOR` 换成 sed 的 `git rebase -i`）。先扫、后问可见性：没命中不问；命中了才判，私有、internal 仓库和云效不拦，可见性缓存没有或过期现查一次，查不到按公开算。沙箱里经发件箱 `push_scan` 请服务扫，没回话、装不下按没推成拦；服务代推被拦时不改历史。云端任务自己推的提交不经过本机钩子（只在任务书里要求不带），见 [repo-visibility.md](repo-visibility.md) 和 docs/boundary.md。
- 护栏的拦截文案按实例语言出：五家（Claude Code 直接起钩子，agy、Devin、Pi、ZCode 经 `agent_hook.py`）跑的是实例里同一套护栏，英文实例里每种拦截回给智能体的话都不含汉字。文案有两个来路：走 i18n 词表的主体，和走 `tr.py` 查 `texts/en.json` 的那部分；`tr.py` 读同目录的实例配置，同目录没有（按真实路径落在 releases/ 下）才按环境变量 `FCB_CONFIG` 认，沙箱里把 `texts` 按白名单放回箱里

- 权限请求超时后再点拒绝：超时自动拒绝（`expired`）后 7 天内请求还能补批；这时主人再点拒绝也走同一个决定入口，按 `expired` 已自动拒绝结算（`/deny` 回执说清状态，不重复执行或改回待批；超过 7 天作废），补批允许的照旧叫醒挂起的请求方
- 脱敏边界只认 ASCII 英文边界、内容照旧认中文：`scrub.py` 的飞书 ID（含 `cli_` 应用 ID，6 位起不误伤 `cli_args`）、常见令牌、`Bearer`/`Basic`、`@用户名`、实例/家目录/`~` 路径和 `replay.py` 的飞书 ID、邮箱、国际电话，左右边界只看英文字母数字下划线，紧挨汉字也认得出、不吞旁边中文；邮箱整段遮成 `<邮箱>`（含中文前缀如 `张三@qq.com`），普通中文、代码、网址照旧不误伤；十万字长串与 `scrub` 兜底在短时内线性扫完，未写完的私钥块遮到末尾；本轮 `scrub` 护栏行为由 `tests/test_acc_scrubcjk61_replay.py` 等守住
- 沙箱软链链条与工具链运行根：只读放回清单里的 PATH 目录、包根、安装根、软链落点及中间链，任何一项等于或落在私密路径（实例 `private.paths`、内置凭据目录清单、`credential_paths`、实例 state）之内的一律不放回，这个工具在箱里用不了；任务沙箱、钩子改写 shell 的箱、探针箱三条路一样，搭好后给主人一句人话说明工具装在私密目录下、要用请装到别处（同一任务只说一次）；放回目录里已有软链时不再往箱里的软链上二次挂载，改挂真实落点，真实落点已被放回目录覆盖就省略，落点在放回目录外则挂真实落点并重建沿途软链
- 议题草稿兜底脱敏的补充：飞书应用 ID（`cli_…`）和邮箱（含中文前缀）整段换记号，`cli_args` 这类名字不当 ID，十万字长串照旧线性扫过；`tests/test_acc_scrubcjk61_replay.py` 守边界
## 怎么到这里（用户的角度）

- 同事（不是主人）在私聊里找 bot 派活或建定时任务，主人在自己私聊里收到权限请求（飞书里是带三个按钮的卡片：允许一次、总是允许、拒绝）
- 群友在群里 @ bot 提需求，主控转交给负责人，负责人再派活：服务沿转交链认定发起人还是这位群友；群里只回一句“已请主人批准”，主人批或拒后再回结果
- 主人点按钮，或者直接敲 `/allow p1`、`/always p1`、`/deny p1`

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/perms-0-doctor.json
# 同事建定时任务这条链最简单：先排好主控的回复（[定时] 块是模型写的）
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --file - --out _tmp/verify/evidence/perms-1-script.json <<'EOF2'
好，我来建。

[定时]
名字: 同事看日志
仓库: {repo}
标题: 每 30 分钟看一遍日志
时间表: 每 30 分钟
范围-读: {repo}
范围-工具: Read Grep
发给: 主控
任务书:
读日志。
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate '建个定时任务' --out _tmp/verify/evidence/perms-2-mate.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms' --out _tmp/verify/evidence/perms-3-list.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-4-before.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/allow p1' --out _tmp/verify/evidence/perms-5-allow.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-6-after.json
```

看到这些才算好的：

- 同事发话后 `/perms` 列出「p1 同事请求：同事甲 建了一个定时任务 proj#S1」
- 批准前 `perms-4-before.json` 里这条请求 status 是 pending，schedules 里 proj#S1 是 proposed（没批不跑）
- `/allow p1` 的回执是「p1 允许一次。proj#S1…现在是：在跑。」；批准后 `perms-6-after.json` 里请求变 allowed、定时任务变 active
- 拒绝走 `/deny`：请求变 denied，定时任务不跑（另起实例验这条，别跟允许混在一份里）

群友经转交链让负责人派活，按下面这条验（文件名前缀换成另一组，别覆盖上面的证据）：

```bash
# 新实例先把主人私聊的一次性欢迎用掉，别让它吃掉后面的 /allow
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '你好' --out _tmp/verify/evidence/perms-chain-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做' --out _tmp/verify/evidence/perms-chain-1-script.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_g --chat-type group '帮我改一下登录页' --out _tmp/verify/evidence/perms-chain-2-mate.json
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - --out _tmp/verify/evidence/perms-chain-3-lead.json <<'EOF2'
[派活]
仓库: {repo}
标题: 群友活
角色: 开发
验证: true
资源: 0.1G
任务书:
做。
已核实: 看过代码
边界: 空、失败照旧
验收: true
交回: 输出
[/派活]
EOF2
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/perms-chain-4-tick.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-chain-5-pending.json
./.agents/skills/verify-yonty-bot/ctl out --run "$R" --out _tmp/verify/evidence/perms-chain-6-out.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/allow p1' --out _tmp/verify/evidence/perms-chain-7-allow.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/perms-chain-8-tick.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-chain-9-allowed.json
```

- 负责人派出的任务先在 `pending`，权限请求的 key 按群友（`同事:<渠道>:<群友 ID>`；飞书是 `同事:feishu:<群友 ID>`）认，不按写 `[派活]` 的负责人认
- 群里只回「已请主人批准」，不带任务书明细；`/allow p1` 后任务放行，群里再收到批准结果。要验拒绝，另起实例用 `/deny p1`：任务变 `rejected`，群里收到没批的结果



### 成员任务里的 tasks.py 命令（申请权限、交活）

成员在任务里跑 `python3 <实例>/tasks.py …`（申请权限 `grant`、交活 `handback` 等）要经服务的身份套接字认人。ctl 起的实例现在也起真的身份套接字（`instance` 目录下 `state/ident.sock`），并用 `task-cmd` 以某个在跑任务的身份起子进程：服务把子进程按 pid 登记成那个任务（和产品 popen 起 runner 同一条路），子进程连真套接字，所以不再回“服务没在跑”。先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`：

```bash
# 起一件成员任务（建出来是 approved；task-cmd 遇到 approved 会先推一拍让它 running）
./.agents/skills/verify-yonty-bot/ctl fire --run "$R" --member 负责人 --title probe --brief '在 notes.md 写一行 hello' --out _tmp/verify/evidence/perms-cmd-0-fire.json
# 交活：回执里 exit 0、receipt.ok true、op handback、msg 写“收下了”
./.agents/skills/verify-yonty-bot/ctl task-cmd --run "$R" --task proj#1 --out _tmp/verify/evidence/perms-cmd-1-handback.json -- handback --verdict done --evidence log.txt
# 申请权限（要读的文件先存在）：回执里 receipt.ok true、msg 有 权限请求 p1；state 里出现 p1
printf 'hello\n' > "$R/notes.txt"
./.agents/skills/verify-yonty-bot/ctl task-cmd --run "$R" --task proj#1 --out _tmp/verify/evidence/perms-cmd-2-grant.json -- grant --read "$R/notes.txt" --why '写周报要看'
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-cmd-3-state.json
```

看到这些才算好的：

- `start` 后 `instance` 下有 `state/ident.sock`，能连上；`task-cmd` 回执的 `argv` 就是喂给 `tasks.py` 的参数，`task` 是跑完后的任务记录
- `handback` 的 `receipt` 是 `{"ok": true, "op": "handback", ...}`，`msg` 写“收下了，一轮只算最后一次”；不写 `--task` 对的任务、任务不在跑时命令会被拒，回执 `ok: false`、退出码非 0
- `grant` 的 `receipt` 是 `{"ok": true, "op": "grant", ...}`，`msg` 有“权限请求 p1（读申请 g1）”；`state` 的 `perms` 里 p1 是 `读私密`、`pending`，接着在主人私聊 `/allow p1` 就能批
- `stop` 后服务进程退出、`state/ident.sock` 不残留、再连连不上；`task-cmd` 的子进程等命令结束才返回，不留残留进程

其它不是以成员任务身份跑的命令（比如直接拿宿主机 shell 跑 `tasks.py hook --do list`）不需要身份套接字；需要认人、带权限的成员命令用 `task-cmd`，等价于服务真起成员进程去跑。

### 同事私聊叫名字直达后派活

按下面这条验。关键是先把负责人的 `[派活]` 块排好，再发直达话；服务叫醒负责人时就会用掉它：

```bash
# 新实例先把主人私聊的一次性欢迎用掉，别让它混进后面的 /allow 回执
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/perms-direct-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - --out _tmp/verify/evidence/perms-direct-1-lead.json <<'EOF2'
[派活]
仓库: {repo}
标题: 导出 PDF
角色: 开发
验证: true
资源: 0.1G
任务书:
做。
已核实: 看过代码
边界: 空、失败照旧
验收: true
交回: 输出
[/派活]
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '负责人：帮我加一个导出 PDF' --out _tmp/verify/evidence/perms-direct-2-mate.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-direct-3-pending.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '/tasks' --out _tmp/verify/evidence/perms-direct-4-mate-tasks.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/allow p1' --out _tmp/verify/evidence/perms-direct-5-allow.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/perms-direct-6-tick.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_mate '/tasks' --out _tmp/verify/evidence/perms-direct-7-running.json
```

看到这些才算好的：

- `perms-direct-2-mate.json` 同时有直达回执（「已送到 负责人」）、主人收到的「【权限请求 p1 · 同事请求】」和给同事的「已请主人批准」；任务书明细只进主人的请求，不回给同事
- `perms-direct-3-pending.json`：负责人派出的交付任务是 `pending`，`perms` 里 p1 的 kind 是「同事请求」、status 是 `pending`；批准前同事的 `/tasks` 也只看到这件自己的待批活
- `/allow p1` 后回执写「p1 允许一次」，tick 后同事的 `/tasks` 里它变 `进行中`；要验拒绝，另起实例用 `/deny p1`，任务变 `rejected`
- 直达那一轮自己的 `who` 是同事甲；主人直达和同事直达会不会被混进同一轮，按 [slash-commands.md](slash-commands.md) 的「一轮一个发起人和非主人可见性」一节验

### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `permission_mode`：无头会话的权限模式
- `private`：私密路径和搜索排除
- `credential_paths`：代码平台凭据。机器人的所有会话（含主人的）都不能直接读，Read 进拒绝表，Bash 由 `git_guard` 拦；建合并请求只能走 `tasks.py mr`
- `add_dirs`：额外可读写的目录（`--add-dir`），例如知识库
- `allow_extra`：额外的放行规则，只写进实例的 `claude-settings.json`，不碰用户级配置。auto 模式下命中的命令不再交给自动判断（用于机器人该自己做、却总被自动判断拦的窄操作，例如删草稿 Release）。括号里 `*` 前至少 8 个字符，太宽的规则生成时直接报错；拒绝规则仍然优先。放行对所有会话生效，按人限制靠钩子。规则按字面匹配命令：用 shell 变量或循环拼出来的命令匹配不上，要逐条写全
- `deny_extra`：额外的权限拒绝规则，格式同 Claude Code settings
- `irreversible`：不可逆命令的正则。有没取的追加指令时 `irreversible_gate` 拦它们
- `cross_im_read`：两个渠道都启用时：会话能不能读另一个 IM 的聊天记录。打开要主人确认，见 boundary.md
- `command_guard`：按命令文字限制哪些会话能跑某类 Bash 命令（`hooks/command_guard.py`）。每条 `{"match": 正则, "allow": [...], "why": 原因}`，`allow` 可写 `owner_private`、`owner`、`owner_task`、`task`、`anyone`。用于把 MCP 换成命令行（如 `mcporter`）后照样按人限制。只挡正常使用，挡不住存心绕过；凭据文件另放进 `credential_paths`
- `rules.shared`：守则里哪些 `##` 节要带进成员和任务会话（5.0 起它们不再带守则全文）。按标题原样取，运行时抽，改了守则下一个会话就变；一节都没抽到时只带准则，决策日志记一条“守则共享节”。和 `rules_file` 并存，老实例没写照默认
- `rules_file`：守则文件名
- 实例换语言后守则跟着走，重启服务后生效：服务启动时查一次（之后每轮读守则只读文件、不重查），文件还是另一种语言的模板原样、主人没改过，就留底成 `<守则文件>.<原语言>` 再按当前语言的模板重写。没改过只比正文，抬头的版本号和日期行不比（升级后那一行跟模板对不上也认得出）。正文跟模板对不上的（主人改过，或是旧版模板的正文）不动，`/status` 用中性的说法提示删掉后重启补一份新语言。验证：`tests/test_rules_layers.py` 的 `RulesFollowLanguage`（中英两个方向、改过的、旧抬头的、旧版正文的、文件不在的、只在重启时查、每轮只读文件）
- `workdir`：Claude 会话的工作目录，不能是实例目录
- `openai`：`key_file`，还要配 `url` 和 `model`
- `jev`：`key_file`
- `mcp_open_to`：哪些 MCP 服务器同事触发的会话也能用。默认全部只给主人本人触发的会话（`hooks/mcp_guard.py` 拦）

## 容易看错的地方

- 同事建定时任务会先建权限请求 pN；同事看到的回执只写“已请主人批准”，批准入口写在主人收到的请求里。验「权限请求三选项」用 `/allow pN`：它执行批准动作并把 pN 记成 allowed。`/schedule approve proj#S1` 仍保留给主人用；只要这条定时任务有待批 pN，它必须转进同一个 perms 决定入口，不能绕过账本。
- 能力表判定本身不是主人手工路径：ctl 假模型不真执行成员建改命令；行为测试在 tests/test_members.py、tests/test_permcaps.py 和各家智能体适配测试里核。
- 拦截文案的语言不是主人手工路径：`tests/test_i18n_e2e.py` 的 `EnHookDenialTextTest`（五家各把每种拦截触发一次，回的话不含汉字和全角标点；真 bwrap 箱里再跑两条；agy、Devin、Pi 的钩子入口自己回的拒绝话）。以前英文实例在沙箱里整句是中文（ZCode 的 Read、Write 拦截），别只在沙箱外验。真环境：`language: en` 的实例里让成员读一个 `private` 路径、写一个范围外的文件，看它拿到的拦截话是不是英文
- 同事派活（不是建定时任务）也记同事请求：主控直接 [派活] 时任务先停 pending，主人 /allow pN 批。注意 /help 里的 `/approve 短名#N` 是兼容老写法的批法，三个选项的统一入口是 /allow、/always、/deny。
- 「总是允许」绑主体：/always 批了以后 rules 里多一条，同一主体同类请求不再问；换同事不盖。
- 主人自己派的活、自己建的定时任务不进权限请求（不用自己批自己），别拿主人身份验这条。
- 转交链上主负责人派的活看原始发起人：主人自己（私聊或群里）发起的免批；群友、同事发起的照样请主人批。要验“同事直接派活”的同事请求，让主控直接 [派活]；要验“发起人随链走”，必须走 [转交] 后让负责人 [派活]。
- 发起人字段只由服务写进任务、需求根原话和收件箱；智能体在 dispatch 请求里伪造 `initiator` 会被操作表拒掉。明写 `--need` 挂到主人建的需求根，也不能把群友发起的链洗成免批；主人原话和群友原话混进同一负责人轮次时从严按非主人报批。
- 需求根上的补话按这一轮说话人本人记：同事自己补话不再带主人身份，主控代转的内容按指令送到但不算主人亲手；同事对没有活节点的根补话重开一轮时先请主人批准。行为矩阵在 `tests/test_tasktree.py` 的 `WhoSaidTest`。
- 定时任务、webhook、服务合成轮次的发起人记成 schedule/webhook/service，批准严格度沿用它们原来的规则，不由这条变严或变松。
- 超时自动拒绝要等 24 小时量级，本地图不验；改状态文件里的时间戳不是用户走的路。

## 收回已批的权限（/perms revoke）

- `/perms` 除了等批的请求，还列出每个成员已批的项目外权限（MCP、项目外读、设备、动作）和“总是允许”的规则（取项目外仓库的按项目列），每项带序号
- 收回：主人在私聊敲 `/perms revoke 主体 序号`，主体写成员名、主控或项目短名；退场的、改过名的成员写 `=键`（如 `/perms revoke =Bo 1`）；和成员同名的项目写 `项目:短名`（英文实例写 `project:短名`）。下一次定时和触发器运行就没有了（每次开火按成员当下权限现算范围，5.7 起）。正在跑的那一轮按它开工时定下的范围跑完
- ctl 验证（在上面_allow 流程之后，或任何空实例上）：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms' --out _tmp/verify/evidence/revoke-0-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms revoke 邮差 1' --out _tmp/verify/evidence/revoke-1-missing.json
```

- 空实例上 `/perms` 回「还没有总是允许的规则或成员已批的项目外权限。」；`/perms revoke 邮差 1` 由服务直接答（`model_calls_added` 是 0），按 `perms.revoke_usage` 回找不到在岗成员（「没有在岗的成员叫 邮差。在岗的成员有：负责人。」）与 `/perms revoke 主体 序号` 的写法（有可收回项时附可收回清单，没写主体且没有可收回项时写「现在没有能收回的。」），不抛给模型
- 建成员要主人批 MCP 这条链靠模型在任务里敲 `tasks.py member`，ctl 的假模型不真执行命令， ctl 表面走不通整条「批了又收」；全链行为测试在 tests/test_members.py、tests/test_schedules.py（批准→下一次触发带上；收窄→下一次没有；撤销整项→没有；触发器自己收窄的不放宽）
- 动作审批的结果进提它的任务的收件箱是服务替主人转的：允许了的仍是指令（解挂起、输出看得到），但 `personal()` 为假；动作输出放 notes，里面夹的“预算加到 N”“放开验收”不动预算、不解验收锁。行为在 `tests/test_perms.py` 的 `ActionResultSpeakerTest`。
