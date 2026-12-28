# 成员和线

> 1.1.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: members, tool-scope, scope-unreadable, git-lfs, sandbox-symlink, sandbox-runroot-private, self-widen, temp-member-reservation, alias, member-retire, line-open, agy-acp-member, member-credential-boundary, box-read-boundary, read-path-budget, grant-vs-member-scope, project-secrets -->

## 子功能

- 对话持久工作区与共享保护（6.13.0 起）：对话轮（`chat=True`）按安全桶（`owner-p2p`、`p2p-<h12>`、`grp-<h12>`、`sys`）使用 `TASK_ROOT` 直接子目录 `chat-<repo>-<member>-<bucket>`（detached `HEAD`）并保留 `_tmp/`，普通交付任务（`chat=False`）与临时成员仍走独立 `TASK_ROOT/<tid>` 和 `bot/` 分支，`agy__manifest` 按工作区分流；`_head_loc` 把会话头分到 `chat_heads[bucket][model]` 与 `heads[model@bucket]` 跨桶隔离，空桶 fail-closed，同工作区只对 `running` 互斥、不阻断 `waiting`；`cleanup` / `archive_wip` / `remove_worktree` / `hand_over` / `to_agent` 守共享保护：在岗成员持久工作区拒绝自动 `cleanup`，`/task clean 短名#N 存档后清`（`archive`）在持久工作区（含 clone 沙箱）先安全建 `bot/` 归档分支并拉回主仓，删 clone 只核对显式记录的 `bot/` 归档分支、不碰主仓默认分支，换智能体保留共享目录与 `_tmp/`
- `tasks.py member --do add`：建成员，写名字、介绍、行为目标、项目、Agent、模型、权限和上级
- 单文件项目密钥存储 `state/project-secrets/<项目短名>/secrets.json`（目录 `0700`、文件 `0600`、脱敏指纹 `sha256`、坏文件失败关闭；更新持 `projects.json` 跨进程锁原子换入，`psecrets.py` 纳进实例锁定代码清单、`claude-settings.json` 等实例文件写保护）；`state/project-secrets` 根目录是软链接、非目录、权限过宽或属主不符时全入口失败关闭（只停坏项目、不回退主机令牌），`/status` 的 `project-secrets` 健康体检列出根目录或项目密钥文件损坏的项目、原因和修法（含 `chmod 700` / `chown`，零明文值）
- 读边界失败关闭与沙箱放行：带范围成员的 shell 命令超过 40000 字节、解析异常、待判读路径超过 256 条溢出时一律按拒绝处理并给申请指引；`ls` / `find` / `tree` 的路径参数（含 `--color`、`--hyperlink` 等吞词选项和 shell `$PWD` 展开）纳入读边界判定；经软链接读实例私密路径拦下；纯文本 `$(cat <<'EOF')` 放行，执行型 `$(python3 <<'EOF')` 拦下；`agy` / `Devin` 定时任务与已放行的纯 `tasks.py` 服务子命令免入 `--tmpfs <inst>` 沙箱
- `tasks.py secret --do list`：在岗成员查自己所属项目的密钥元信息（名字、指纹、更新时间、说明；零明文值）
- `tasks.py secret --do ask --name 密钥名 --why 用途`：项目主负责人申请新密钥或更换已有密钥，发主人“改配置”权限请求（不带值、不给“总是允许”）；保留名（`codeup_token`、`api_secret` 等）当场退回，不请主人批；批准后回主机上 `secret set` 的命令，值只由主人在主机终端设
- `tasks.py secret set/remove/list`：主人本机终端设、删、列项目密钥（`set` 值走标准输入或 0600 `--from-file`，禁止命令行传值；任务或聊天回合里 `set` / `remove` 一律拒；值不经 IM 和任务通道）
- `tasks.py member --do set`：改成员档案和权限；普通成员自己直接改只能收窄，主控这条链能清空一类权限。带范围的成员在任务里给自己加宽是申请：收窄当场生效，加宽的部分等主人批
- 权限不够主动申请：成员在任务里用 `tasks.py member --do set --name 自己的名字 --read 路径 --why 理由` 申请加宽后，服务私聊主人一条权限请求；没有线的普通成员也能给自己申请，这个口子只认改自己、只带权限字段和理由。任务这一轮收尾时挂起等批；批了只加申请项并续跑，拒绝或超时带原因交回；主人在这一轮还在跑时就批或拒，不硬停，收尾按结果结算。护栏拦下读项目外的路径时，拒绝的话里直接给出这条申请命令（凭据、实例目录这类申请不了的照旧只拒，不给命令）。带范围的成员用 shell 读宿主上真存在、不在工作树和已批准读范围里的路径：不进改写箱的家（Claude、Pi、ZCode）当场拒绝，话和 Read 同口径、带这条申请命令（路径含空格、中文、撇号也照现有加引号入口正确加引号），靠钩子把 shell 改写进沙箱的 agy、Devin 不提前按文本整拦，放行交给改写层由沙箱强边界挡；只判解析器认出的读目标，写入目标、说明文字、提交说明、安全 heredoc、系统目录、工作树和已批准范围不拦，宿主上不存在的放行；凭据、私密路径照旧按原护栏拒，不给申请命令、不透露文件在不在。批了从新开的一轮起生效（沙箱挂载在开工时建）。箱内进程（`YB_IN_BOX=1`）看不到宿主项目外文件时不再按宿主存在性跳过，照样当场拒绝并给申请命令；箱内自有 /tmp 不拦。系统目录、凭据、私密路径、已批准读范围、箱内自有 /tmp 和宿主上不存在的路径先排除、不占 256 个读路径判定位名额（和真正拒的时候用同一份判法）。Claude、agy、Devin、Pi、ZCode 五家带范围成员的开工提示里写明项目外路径在箱里看不到或会被读边界护栏拦下、真需要读按 `tasks.py member --do set` 申请（扩成员永久读范围用这条；`tasks.py grant` 批准后在 `--ttl` 时限内按页代读，只做一次性代读、不改成员读范围；无范围成员不写）。成员没申请就按卡住交回、而这一轮确实被拦过的，服务照护栏的记录替它申请一次（每件任务只替一次）。非主人发起的活申请照样只发主人，批了不改发起人边界
- agy 的成员（无论 `stream-json` 还是 `acp`）：换工作树不续旧会话（新开，档案笔记记一笔：ACP 写 'agy 走 ACP 续会话不能换工作目录'，stream-json 写 'agy 续会话不能换工作目录'，都带 `yb-acp-cwd-note:v1` 去重标记），同一工作树照续；走 ACP 时护栏放行在 ACP 下译成 `force_ask`，工具调用都回到 `session/request_permission` 由服务当场判，同一调用号下通知和权限请求的参数不一致（顶替）不自动放行，开工前把会话模式钉回 default；带范围又有 shell 建不成、改范围加上 shell 也当场拒（去掉 Bash 或把 `tasks.agents.agy.transport` 配成 `stream-json` 才行；改完重启服务才生效）；agy 读当前会话自己落盘的长输出（`~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps/`）放行，别的会话、登录凭据、写和改照旧拒；续会话（`session/resume`）对端回 404 时另开新会话把这一轮跑完，回执不露原话
- agy 走 ACP 的成员被护栏拒了一步以后不再动：被拒以后 60 秒没有新的工具调用，服务先发 `session/cancel` 取消这一条提示再续发一句“上一步被拒：原因…，换个做法或交回”，一轮只推一次；推完又停、取消不理就按没跑完收尾，回报写明被拒的是哪一步、为什么
- 范围-工具写 `Bash(git:*)` 这类带限定的 shell 是防误操作的前缀限制，不是安全边界：不承诺“只跑得了 git”，git 起外部程序的写法靠看命令文字堵不全，安全边界是沙箱（带范围的成员都进箱：箱里没有凭据目录，只能写本任务工作树；见 docs/boundary.md 4.1）。五家都按限定逐条判（Claude Code 原生认这条规则；agy、ZCode、Devin、Pi 由实例护栏拦）。只放一条简单命令：第一个词正好是限定程序、没有换行、分号、`&&`、管道、重定向、后台符或命令替换；`Bash(git:*)` 还要求 git 子命令在护栏内置白名单里，`ls -la`、`git status && ls -la`、管道和第二条 git 都拦下并说明是哪条限定。不能执行的家建成员、改范围当场拒（“<家> 不支持只给部分命令；要么给整个 Bash，要么不给”），已存档案派活当没给 shell、回报里说一句
- 范围-工具里执行不了、写错的限定：非 shell 的工具限定（`Read(路径)` 这类）和空限定 `Bash()` 执行不了，建成员、改范围当场拒并说明；名字和冒号之间有空格的 `Bash(git :*)` 也当场拒（它按前缀等于 `Bash(git:*)`，升级前档案里已有的运行时照样过 git 白名单）；升级前档案里已有的按认不出拒，不静默放宽，`/members` 提醒主人改。`Bash(git:*)` 下护栏认得出的明显写法照拦（防误操作，不是安全边界）：任何 `-c`、`--config*`、`--exec*`、上传/接收包命令（缩写两个字母起按前缀比，一个字母的缩写一律拒）、`ext::`、模板、分页器打开文件（含 `-nO…` 合并写法）、`config` 写操作、仓库别名、参数里没加引号的 `*` `?` `[`、指向本任务工作树以外的 `-C` 都拒；仓库 config 预检按 git 自己的读法规范化（去引号、反斜杠转义、续行、子节转义、节头和键同一行）再比；带范围成员的结构化写和 Bash 不许直接碰 `.git` 元数据。任务开工时压住系统/全局 git 配置、分页器、编辑器和凭据提问；仓库 config 预检只对范围里只给了带限定 shell、没有整个 Bash 的任务生效（判法和护栏同一份，范围文件读不了、形状不对按这类任务处理，中途换成员、换范围后按新的算）：仓库 config 里有别名、include、hooksPath、sshCommand、fsmonitor、credential.helper 等执行口子就不开工，话说全哪几个键、为什么只有这个成员不行、两条出路（给整个 Bash，或者换有完整命令权限的成员）；有整个 Bash 的任务、没有 shell 的任务不受这道闸影响，普通仓库带 husky、git-lfs、receive.denyCurrentBranch 照常开工；heredoc 正文按 `wfpath.cut_heredocs` 剥掉再判，剥不动整条不放；home 下凭据（`.ssh`、`.aws`、`.azure`、`.tccli`、`.config/gcloud` 等，唯一清单 `wfpath.CREDENTIAL_HOME_NAMES`，名字不分大小写）：结构化工具（Read、Grep、Glob、Write、Edit，五家各自的等价工具）任何轮次碰了硬拦，Grep、Glob 拿家目录或它的上级当根也拒；Bash 分两层判（主线的粗规则 `shell_reads_credentials` + 新分析器查主线漏的 `..`/变量/通配/软链/内嵌代码，粗规则说碰了凭据时只有每处凭据路径都落进集中例外表 `CRED_EXCEPTIONS` 才放行）：会读文件内容的命令配上清单路径就拒，`cd ~/.ssh && cat id_rsa`、重定向输入、`$x`/`${x}` 和通配展开出来的路径、自己会话目录的原地改写/删除/`python` 改写也拦；解释器 `-c`/`-e` 和 `awk` 程序里的凭据路径不按纯文字放（唯一例外是 `python -c` 没有 `import`/`__import__`/`exec`/`eval`/`compile`，这时 `~` 真的展不开），命令前缀把凭据路径赋给变量后接内嵌程序或读文件程序也拦（后面是脚本文件照常），代码粘在开关后面的写法（`perl -e'…'`、`node -p"…"`）和不读文件的 `osascript -e` 第二层补拦；标准输入就是程序的 heredoc、`Path.home()`/`os.homedir()` 拼路径、`echo "$(<凭据)"`、`curl -F f=@凭据`/`curl -d @凭据`/`curl file://凭据`、`install`、`sqlite3`、`ssh-keygen -y` 同判（`ssh-keygen -l` 指纹放行）；例外只有登录选项、只看名字/元数据、引号或反斜杠保护且没再展开的 `~`、自己会话目录的 `subagents/`/`tool-results/` 只读、按真实当前目录算落点不在凭据里、提交说明/写文件或服务的 heredoc 这类纯文字，认不出就拦。写操作只管读凭据：rm/mv/chmod/chown/truncate/`sed -i`/`perl -pi`/mkdir/touch/重定向写入主线放行的一律照旧放行，唯一多拦的写是自己会话的 `subagents/`、`tool-results/` 和 `/tmp/claude-<uid>/…/tasks/` 输出（只读），别的会话记录读照拦、写按主线；`~/.claude/projects` 下作为 Bash 写目标的路径不被隐私钩子按读拦。还拦不住的是写脚本再跑。没带范围的任务和成员不进沙箱，这两层就是它们对凭据的全部边界；带范围的成员在箱里，箱里看不到家目录下的凭据目录（`~/.claude` 除外，智能体自己的登录态要读得到）。测试：`tests/test_scope_guard.py` 的 `CredentialGuardTest`、8 份 `tests/test_acc_credpath61*_replay.py`（`credpath61`、`61b`、`61c`、`61e`、`61f`、`61g`、`61h`、`61i`）
- 凭据和 git 白名单的补充边界：没带范围的任务里，`git grep --no-index`、`git diff --no-index` 读凭据清单路径和 `source` / `.` 读凭据都照拒（读普通文件不误拦）；带范围成员的 `Bash(git:*)` 下，`--no-index` 的文件操作数、`git diff --output`、`checkout-index --prefix` 只能落在本任务工作树里，指到树外拒；只读无害的 `git --no-pager`、`git -P`、`git for-each-ref`、`git -h` 放行。测试：`tests/test_scope_guard.py` 的 `CredentialGuardTest.test_bash_git_noindex_and_source_credentials_denied`、`ScopedShellGitBypassTest.test_git_noindex_and_output_paths_outside_worktree_denied`、`ScopedShellGitBypassTest.test_readonly_git_global_forms_and_for_each_ref_allowed`
- 权限工具名写进档案前规范化：大小写不敏感，各家的 shell 别名（`bash`、`shell`、`run_command`）都归一成 `Bash`，写 `read write bash` 落盘是 `Read Write Bash`；带空格的 `Bash(git:*)` 限定算一个工具名，认不出的整条拒。升级前档案里的旧写法读取时从严：读档案、派活定范围都按原样严格翻译（只许等价或更窄，大小写和别名不归一，拿不准就不给），改范围不涉及工具时不顺手把旧写法改写落盘
- 待批小活的临时成员：群友发起、还要等主人批准的小活只在任务上预约 `临时-<项目>-N` 的键，不落成员表、不占下级名额和总数；批准时再核 `max_subs`/`max_total` 并补建，满了留在队列等空位并通知主人和发起人，空位出来后补建开工。免批链名额真满时发起人看到失败原因和下一步，主人也知道；没开工就被拒绝或取消的临时成员当场退场，升级前已带临时成员的待批任务照旧批准、拒绝
- `tasks.py member --do retire`：让成员退场；手头有活的先降成普通成员，活完自动退
- `tasks.py member --do list`：列成员
- `tasks.py member --do show`：看一个成员的档案、权限、线和触发器
- `tasks.py member --do templates`：看建成员可用的角色模板
- `tasks.py line --do open`：开一条线，交给一个成员从头负责
- `tasks.py line --do close`：收线，负责的成员跟着退场（主负责人不退）
- `tasks.py line --do assign`：把线交给另一个成员
- `tasks.py line --do list`：列线
- `/members` 和 `/member` rename 是主人看名单、改名字的斜杠入口；成员名、线和任务归属要在改名后跟着走
- `/member alias 成员名 别名` 和 `/member unalias 成员名 别名`：主人给在岗成员加、删别名；叫名字或别名都认到它，别名跟在岗成员名字、别的别名、项目名撞了当场说清；私聊里以名字或别名开头的话按直达送它（见 [talk.md](talk.md)），主控每轮的花名册里带别名

- 范围文件读不了（删了、坏了、没权限读、形状不对）按失败关闭：带范围的任务/成员/定时任务开工前就拒，不发开工、不建工作树，回执按任务类型说是谁的、哪个文件、什么原因、下一步重新派一次（服务会重新生成范围）；沙箱没搭成时不把成员任务说成“定时任务要在沙箱里跑”。要套沙箱的智能体（agy、Devin 等）范围文件损坏/缺失时，如果仓库带 husky、git-lfs 配置，不再错报成“仓库的 git 配置可能让 git 执行外部程序”，照 `scope_unreadable` 分工交给后面搭沙箱/交接报范围文件原因；范围完好且含 `Bash(git:*)` 的照旧按仓库 config 预检拒
- 建工作树失败时认得出仓库用了 git-lfs 而本机没装（git 报 `git-lfs: not found`、`cannot run git-lfs`、`'lfs' is not a git command` 等），回执前面先说人话“装上再重派”，git 原话留在后面；认不出照旧只给原话
- 普通仓库带 husky、git-lfs、`receive.denyCurrentBranch` 能照常开工：仓库 config 预检只管范围里只给了带限定 shell（`Bash(git:*)`）、没有整个 Bash 的任务；有整个 Bash 或没有 shell 的任务不受这道闸影响，话说全哪几个键、为什么只有这个成员不行、两条出路
- 沙箱软链链条与工具链运行根：工具链或只读放回目录经软链指到私密路径（`~/.ssh`、`~/.config`、`~/.claude`、实例 state 等）时一律不放回，任务沙箱、钩子改写 shell 的箱、探针箱都一样，搭好后告诉主人一句人话；放回目录里已有软链时改挂真实落点，不往已放回目录里的软链上再挂一次，默认配置 argv 不变
- #327 T04 范围文件损坏与 git 预检：要套沙箱的智能体碰上读不了的范围文件时不按 `git_config_unsafe` 拒，交给沙箱/交接报范围文件原因；范围完好且含 `Bash(git:*)` 照旧拒
## 怎么到这里（用户的角度）

- 主人说「加一个人专门看邮件」「这条线交给小张」「这个人不用了」；主控或项目主负责人照权限建、改、退成员和线
- 主人发 `/members` 看名单，发 `/talk 成员名` 直接找成员

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/members-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members-1-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/talk 负责人' --out _tmp/verify/evidence/members-2-talk.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/back' --out _tmp/verify/evidence/members-3-back.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/member alias 负责人 小马' --out _tmp/verify/evidence/members-4-alias.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/members' --out _tmp/verify/evidence/members-5-alias-listed.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/member unalias 负责人 小马' --out _tmp/verify/evidence/members-6-unalias.json
```

看到这些才算好的：

- `/members` 是服务直接答，初始实例有主负责人「负责人」；`/talk` / `/back` 的来回见 [talk.md](talk.md)
- `/member alias` / `/member unalias` 也是服务直接答（`model_calls_added` 是 0）：加完别名 `/members` 里列得出，删掉后不再列；撞名、成员不在岗的当场说清，完整行为在 tests/test_members.py 的别名用例
- 建、改、退成员和开线由智能体在那一轮真跑 `tasks.py member`、`tasks.py line`；ctl 的假模型不执行 Bash，完整链用 tests/test_members.py、tests/test_team.py 核
- 权限收回要看下一次定时或触发器运行不再带这项，不只看回执

### 权限不够主动申请

成员这一头（在任务里敲 `tasks.py member --do set … --why`）靠模型在那一轮真跑命令，ctl 的假模型不执行，走不通；完整链用 tests/test_member_team.py 的 SelfWiden 核（自己申请→挂起→批了续跑／拒了带原因交回／超时；没申请就卡住时服务替它申请一次；护栏没拒过的不替），OutboxSelfWiden 真进 bwrap 核发件箱→服务→ack 这条通道（普通成员申请、重复申请、运行中审批、非主人发起边界、冒名和夹带字段）。ctl 能单独看的是护栏那句话：给实例的护栏喂一次读项目外路径的调用，回的话里带着填好路径的申请命令。

```bash
# $I 是实例目录；先按 perms.md 的做法给一个带范围的成员（它在跑的任务目录里有范围文件）
# <任务号>、<范围文件>、<任务工作树> 取自 `ctl state` 里那件在跑的成员任务（cwd 算在可读范围里，别写 /）
FCB_CONFIG="$I/config.json" FCB_TASK_ID=<任务号> FCB_SCOPE=<范围文件> python3 "$I/hooks/scope_guard.py" <<'EOF2'
{"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/项目外/某个目录/文件"}, "cwd": "<任务工作树>"}
EOF2
```

看到这些才算好的：退出码 2，话里是「这个路径不在已批准的读边界里：<路径>。要读它就自己申请：python3 <实例>/tasks.py member --do set --name <成员名> --read <路径> --why 理由。申请后结束这一轮等批，批了从新开的一轮起生效，不要交回卡住。」；把工具换成 Bash、命令换成读同一个路径的 shell 命令，按家分两层：不进改写箱的家（Claude、Pi、ZCode）由钩子当场拒绝，回的话和申请命令跟 Read 一样（像上面这样直接喂钩子、进程不带 `YB_SHELL_BOX`，走的就是这一层）；靠钩子把 shell 改写进沙箱的 agy、Devin 不在钩子层按文本提前整拦，放行交给改写沙箱强边界拦截，所以这两家不会回申请命令，不要误写成五家统一回申请命令（口径同 `## 子功能` 里「权限不够主动申请」那一条）；换成凭据目录（`~/.ssh/…`）或实例目录下的文件，只回「受实例边界保护」，不带申请命令



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `identity`：lark-cli 身份策略
- `owner_name`：主人的名字
- `owner_union_id`：主人的跨应用身份，多机器人时用来换各应用下的 open_id；没写就用主应用按 `owner_open_id` 查一次并缓存
- `owner_user_id`：主人的跨应用身份，多机器人时用来换各应用下的 open_id；没写就用主应用按 `owner_open_id` 查一次并缓存
- `tasks.members.max_depth`：团队最多几层，项目主负责人是第 1 层
- `tasks.members.max_subs`：一个成员名下在岗的下级最多几个（临时成员建成后才算，待批预约和退场后都不占）
- `tasks.members.max_total`：整个实例在岗的成员最多几个
- `tasks.accept_agent`：独立验收用哪家 Agent，缺省 claude
- `style`：`veteran` / `tsundere` / `warm` / `minimal`，对应 `app/rules/style-*.md`

## 容易看错的地方

- 成员名是给人叫的，档案键不随改名变；改名后老名字不该再出现在 `/team` 和已批权限里。
- 临时成员是服务为小活补的干活壳，不等同于正式成员；收线、退场时不要把它当成主负责人。
