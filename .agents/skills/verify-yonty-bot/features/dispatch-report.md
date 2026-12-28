# 私聊派活到任务回报（主线）

> 1.2.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: dispatch-report, dispatch-title, handback-commit, unverified-note, heredoc-handback, write-private-target, zero-request-failure, agy-handback-cwd, lead-direct -->

## 子功能

- 主人私聊派活，主控转交给项目主负责人（[转交]）
- 主负责人拆活派下去（[派活] 块），任务在后台跑，主人收到「开工」通知
- 派活标题拒收：标题照抄主人原话、带问号、以编号结尾、空标题或过长的，派活当场退回并写明怎么改，不建任务
- 任务做完（成员交回），回报往上交：下级的汇报进上级成员（主负责人）的收件箱，并叫醒它起一轮
- 交回时服务代交：成员交回时工作树里还有没提交的改动，服务自动提交进任务分支再验收合并（不再静默丢失），并在交回回报里注明；带权限范围成员的独立 clone 也一样，git 只在沙箱里跑，提交后拉回主仓库的任务分支。给上级/主人的服务注写「成员没提交的改动服务已代为提交（提交 X）」，锁着的验收测试文件不进代交。代交、拉回任一步失败时说明改动还在哪个 clone、人话原因加一句 git 原话和怎么取；服务不跳过仓库自己的提交钩子或签名要求
- 「未经服务复跑」标注：成员交回写「测试/验证通过」，但这一轮没有测试或验证命令记录、服务也没有验证命令可复跑时，这句话在回报里标成「（未经服务复跑：这一轮没有对应的验证命令记录）」
- 派活中途出错不留空需求根：建了需求根、建活中途失败（成员档案渲染不出、规则文件装不下等）时，空需求根立即关闭，不留开着却永远没人跟的空需求
- 转交失败（`tasks.py handoff`）等服务括号注按拼接处统一标点：原因本身已经句号收尾时不重复补句号，不出现“负责人。。）”
- 主人以“名字：…”指向没有在岗的成员时，`tasks.py handoff` 不许主控没问清就改交负责人或按普通派活办：退回主控，让它先问主人改派负责人还是建成员；主人确认开头那段不是人名后，主控用 `tasks.py handoff … --not-name` 原样重交，服务不再按人名猜
- 英文实例按实例语言回报：英文实例成员的开工提示明确用英文回报（system 提示、用法串、交回模板都不带汉字）；主控/成员的界面文字按 `language` 配置走
- 用 heredoc 交回不撞护栏：行末带 `<<'EOF'`、`<<EOF`、`<<"EOF"`、`<<-` 时，结束标记之前的正文是交给程序的话，不当命令判。隐私护栏（通道命令 `tasks.py handback`、send、grant 等，别的命令也一样，里面写到私密路径不当读）、设备命令红线（正文里的代码块、`claude` 字样）、agy 配置目录、不可逆闸门、git、企微、lark-cli、命令规则、范围护栏共用一份判法（`wfpath.cut_heredocs`），五家一致；heredoc 之前那部分、结束标记之后接的命令照拦。不算文字、照旧整条判的：没有结束标记、不加引号的正文里有 `$` 或反引号、操作符那一行引号没闭合、正文交给 shell 这类拿标准输入当程序跑的命令。任务编号不加引号写成 `短名#N` 也认
- 写入只按目标判私密：成员用 Write、Edit 写文件时，隐私护栏只看写到哪——目标路径是私密路径（含相对路径、软链绕过去的）照拦；正文里提到私密路径的字面量是文字，放行。Bash 命令行照旧按命令里的路径判。
- 零请求判没起来：智能体一次模型请求都没发出去就退了，失败回报说“没起来”并带标准错误最后一句；发过请求、重试用尽才说模型拥堵。
- 英文回执的标点：英文实例里失败回执的权限服务注、建成员回执、护栏拦截原因都按英文拼标点（半角括号、句末句号后空一格），线类型显示 resident / versioned；中文句号后不加空格。
- agy 成员交回不被误拦：交回命令的 heredoc 正文带英文撇号（don't）、贴了含配置目录的 ls 输出，都不当成要改 agy 的配置目录（配置目录写在命令行上、结束标记之后的命令里照旧拒）；agy 报的 cwd 是这一轮工作区的另一种写法（`file://` 地址、软链、尾斜杠，或设备号和 inode 相同的同一个目录）时算一致，报成子目录、上级目录照旧拒
- 主负责人的话原样直达主人（【负责人】开头），主控只收抄送

- 范围文件损坏（fail-closed）与缺少 git-lfs：带范围的任务开工前范围文件删了/坏了/读不了就拒，不发开工、不建工作树，回执说明是谁的、哪个文件、下一步重派；仓库用 git-lfs 而本机没装时建工作树失败回执前面先说人话（装上再重派），git 原话留在后面
- 审计与对人通信解耦（6.11.0 起）：`tasks.py handback` 留内部审计（摘要见 `/task <编号>`、全文见 `/task info <编号>`、下级→上级收件箱完整保留）；显式 `send --to 主人 --kind 完成` 后收尾不重复补发，未显式发话时服务只发 1–2 行精简服务回执（含可选合并请求链接与 `/task <编号>`）；webhook 发起的自动化任务正常 `done` 默认静默，定时任务与其他非对话交付发精简回执；主控兜底与 `RELAY_ON=False` 统一走同一外发裁决；失败/中断永不跳过（保留权限/隐私拦截与跨智能体交接失败服务注）；失败/中断的对话轮 `/task <编号>` 与 `/task info <编号>` 也展示审计详情。
- 6.12.0 成员全链路显式发话与沙箱边界：主控与全部成员任务（`chat=True`/`chat=False`）统一用 `tasks.py reply` 发结论、建议与待拍板项（直属主人直达、下级送上级收件箱），模型最后回复与 `handback` 只留内部审计（`done` 对话轮也开放 `/task <编号>` 与 `/task info <编号>` 审计详情）；下级已通过 `reply` 发过（`reply_sent`）的收尾不再重复投递；单源 `ACK_MARK_RE` 剥离反引号包裹的收件标记（`[收到 iN]` 等）不混进对人结论；`outbox_drain` 严守 `bridge` `dl.KEY` 签名边界，沙箱 `outbox` 写出的投递不带也不能伪造主人身份签名。
- 同根对话续接（6.13.0 起）：主控 `tasks.py handoff --need <已有根>` 在同根无活跃节点、30 分钟内存在未清理同桶对话任务时直接复用该对话任务，同根追问只记一次 `oN`；`--need new` 仍明确新开对话任务，`/talk` 与不带 `--need` 的直达保持原 30 分钟复用语义；复用受同工作区 `running` 互斥、在岗成员共享工作区保护与已清理任务不复用约束。

## 怎么到这里（用户的角度）

- 飞书私聊里对 bot 说一句要干的活，如「帮我把文档写一页」
- bot 回「开工」通知后，活就在后台跑；做完了 bot 再发消息回来

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/dispatch-0-doctor.json
# 模型是假的，先排好主控和主负责人这一轮要说的话（真服务里这是模型自己想的）
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做' --out _tmp/verify/evidence/dispatch-1-script.json
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - --out _tmp/verify/evidence/dispatch-2-lead.json <<'EOF2'
[派活]
仓库: {repo}
标题: 写一页文档
角色: 开发
验证: true
任务书:
写一页文档，验证用 true 跑过就算成。
[/派活]
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '开工' --out _tmp/verify/evidence/dispatch-3-say.json
./.agents/skills/verify-yonty-bot/ctl tasks --run "$R" --out _tmp/verify/evidence/dispatch-4-tasks.json
./.agents/skills/verify-yonty-bot/ctl run-task --run "$R" --task proj#3 --out _tmp/verify/evidence/dispatch-5-run.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/dispatch-6-tick.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/dispatch-7-state.json
```

看到这些才算好的：

- `dispatch-3-say.json` 里没有「proj#3 开工」通知，只有服务收消息的动作用（飞书表情回应、取前文）和 `model_calls_added: 1`。任务编号照实测：proj#1 是主控的处理事项，proj#2 是主负责人被叫醒的那一轮（chat 为 true），proj#3 才是派出去的活
- `dispatch-4-tasks.json` 里 proj#3 状态 running，挂在临时成员（临时-proj-1）名下
- `dispatch-5-run.json` 里 proj#3 变 done（假成员真的干活交回）
- `dispatch-6-tick.json` 里主人收到「proj#3 开工：写一页文档」通知（成员、角色、模型一行）
- `dispatch-7-state.json` 里（收件箱在 `tasks` 里各任务的 `inbox` 字段，proj#2 那一行）：主负责人（负责人）的收件箱多了一条「留言」，署名 临时-proj-1（proj#3 完成），正文是成员的交回（结论行 + 服务注 proj#3 完成）；主负责人被叫醒起了新一轮（chat 为 true 的任务在跑）


### handoff 未识别成员和 `--not-name`

ctl 的假主控不能真的执行 Bash，但能把“第一遍被退回、主控改成先问主人”这条用户可见链走出来。干净实例里逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/notname-0-welcome.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做' --out _tmp/verify/evidence/notname-1-first.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '现在还没有成员小李。要我改派负责人，还是先建成员小李？' --out _tmp/verify/evidence/notname-2-question.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '小李：帮我看下登录问题' --out _tmp/verify/evidence/notname-3-say.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/notname-4-state.json
```

看到这些才算好的：

- `notname-3-say.json` 里 `model_calls_added` 是 2：第一句 `[转交]` 没直接发给主人，服务退回给主控后它改问「现在还没有成员小李。要我改派负责人，还是先建成员小李？」
- `notname-4-state.json` 没有新任务、负责人收件箱也没有「帮我看下登录问题」：没问清之前不能静默改交负责人或按普通派活办
- 第二轮提示里必须带「没有在岗的成员叫 小李」、`--not-name` 和「先问主人」；这段提示发生在主控会话内部，ctl 的表面回执看不到，行为测试 `tests/test_ops_cmds.py` 的 `test_unknown_member_prefix_is_returned_before_reassigning_to_the_lead` 逐字守
- 确认不是人名后的真正重交（`handoff … --not-name`，原话进负责人收件箱）也由行为测试守：`test_not_name_resubmission_after_unknown_prefix_goes_through`；`test_not_name_flag_is_accepted_for_handoff_and_dispatch` 钉住 handoff/dispatch 都认这个旗标。要人工走全链，用 `ctl start --agents real` 起真主控实例，确认后明确让它“重交时加 --not-name”；真模型的措辞不固定，不要把逐字措辞当验收点

### 标题拒收、代交和其余交回质量

标题拒收能走 ctl：让主负责人的派活块写一个照抄主人原话的标题。其余几条是成员在任务里的真实行为（写没写文件、提没提交、用什么语言），假成员的动作是夹具固定的，ctl 排不出来；各条写清用什么替。

```bash
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '[转交] proj 做' --out _tmp/verify/evidence/title-1-script.json
./.agents/skills/verify-yonty-bot/ctl lead --run "$R" --file - --out _tmp/verify/evidence/title-2-lead.json <<'EOF2'
[派活]
仓库: {repo}
标题: 把文档写一页
角色: 开发
验证: true
任务书:
写一页文档。
[/派活]
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '把文档写一页' --out _tmp/verify/evidence/title-3-say.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/title-4-tick.json
```

看到这些才算好的：

- 标题照抄了主人原话「把文档写一页」，派活被退回：回执或负责人收件箱里有拒收原因（照抄原话一类的措辞），`tasks` 里没有这件新任务

其余几条的替身和真环境验法：

- 交回时服务代交：`tests/test_tasks.py` 的 `test_uncommitted_work_is_committed_by_service_at_handback`（普通工作树）和 `test_clone_task_uncommitted_work_is_committed_and_fetched`（带范围的独立 clone：沙箱里代交、拉回主仓库分支、回报里注明）。真环境：真实例里派一件活，盯成员的工作树——它没提交就交回时，`/tasks` 里这件任务的分支顶上应多一个「服务代交」提交，回报里带服务注
- 未经服务复跑标注：`tests/test_tasks.py` 同文件 1530 行前后的用例（交回写「测试通过」但没跑过验证命令，回报带标注；真跑过的不标）。真环境：真实例成员交回声称测试通过时，看主人收到的回报里这句话带不带「未经服务复跑」标注
- 空需求根关闭：`tests/test_members.py` 的 `EmptyNeedRootTest`（建活中途抛错，需求根立即 closed）。真环境：派一件成员档案渲染不出的活（如成员已退场边缘），`/tasks` 里不留 open 的空需求根
- 英文实例语言回报：`tests/test_i18n_e2e.py` 的 `EnMemberPromptTest`（英文实例成员 system+首轮提示+五条用法串无汉字）和 `EnPrivateDispatchDay` 全程英文链。真环境：`language: en` 的实例里派活，看成员的回报正文是英文
- heredoc 交回不撞护栏：`tests/test_private_guard.py` 的 `test_heredoc_body_is_text_on_both_sides`、`test_heredoc_body_is_text_for_any_command_on_both_sides`（真钩子和服务的判法逐条核对：四种 heredoc 写法的正文是文字；heredoc 之前、结束标记之后接的命令里读私密路径、不加引号的正文里带 `$` 或反引号、操作符那行引号没闭合、正文交给 bash 跑都照拦）和 `test_every_guard_strips_heredoc_body_the_same_way`（设备、隐私、git、命令规则、企微、不可逆闸门、lark-cli、范围八种护栏逐个跑同一组命令），`tests/test_device_guard.py` 的 `test_heredoc_body_is_text_command_line_judged`（正文里有代码块、`$(…)`、`claude` 放行）。真环境：真实例的 `private` 路径里配一个目录，让成员交回时正文里引用这个目录下的文件、贴一个代码块，交应当办成；让它 `cat` 这个文件仍被拦，用不带引号的 `<<EOF` 贴带反引号的代码块仍被拦
- agy 成员交回不被误拦：`tests/test_agents.py` 的 `AgyTest` 里 heredoc 撇号和 cwd 写法的用例（`_agy_bash_refs_config` 先用共用的 `wfpath.cut_heredocs` 剥掉正文再切词；`_agy_same_workspace` 先比真实路径，再比设备号和 inode）。真环境：成员点名 `智能体: Agy`，交回正文里写一句带 don't 的话、贴一段含 `.agents` 的 ls 输出，交回应办成；`.agents` 写在命令行上时照旧拒



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `tasks.enabled`：长任务开关，见 tasks.md
- `tasks.root`：任务工作树放哪（按服务名分子目录）。不能在实例目录里
- `tasks.default_agent`：缺省智能体的正式名字（`claude`、`agy`、`devin`、`pi`、`zcode`）。写了就由配置定，主人不能用 `/agents use` 改；不认识的名字在 `/status` 报配置错，解析时忽略
- `tasks.agents_order`：没配缺省智能体时按这个顺序找第一家可用的。写了但漏掉几家，漏掉的按这个缺省顺序接在后面；不认识的名字在 `/status` 报配置错，解析时忽略
- `tasks.agents.agy`：Antigravity CLI（`agy`），只在派活点名 `智能体: Agy` 时用：`bin`（默认 PATH 里的 `agy`）、`model`（`agy models` 里的 ID，如 `gemini-4-hydrogen-low`）、`tools`（额外放行的 agy 工具名，默认只放 shell 和读写改文件）、`read`/`write`（服务验证沙箱里只读、可写的目录）、`env`、`max_min`、`max_requests`（默认 200）、`transport`（`acp` 或 `stream-json`；新实例样例写 `acp`，老实例没写这项仍按 `stream-json`，升级不换传输）。边界见下。模型名自带思考档的（`gemini-4-neon-high`，见 `agy models`）以模型名为准，不再加 `--effort`
- `tasks.agents.devin`：Devin CLI（主人自己登录的 Devin 账号），只在派活点名 `智能体: Devin` 或 `/model 主控 devin` 时用：`bin`（默认 PATH 里的 `devin`）、`model`（`devin models list` 里的名字，思考档和速度写在名字里：`swe-2-1-max`、`swe-2-1-high-lightning`）、`tools`（额外放行的 Devin 工具名，默认只放命令、读、写、改文件）、`read`/`write`、`env`、`max_min`、`max_requests`（工具调用次数，默认 200）。边界见下；`cloud`（云端会话，默认关，见下面“Devin 云端会话”）
- `tasks.agents.pi`：Pi 编程智能体（npm `@earendil-works/pi-coding-agent`），接便宜的第三方模型当力工，只在派活点名 `智能体: Pi` 或 `/model 主控 pi` 时用：`bin`（pi 的 `cli.js`）、`model`（`提供方/模型 ID`）、`providers`（原样写进 Pi 的 `models.json`，key 写 `"$变量名"`）、`env`、`env_file`（放 key 的文件，`变量=值` 一行一个）、`read`/`write`、`max_min`、`max_requests`（默认 200）。边界见下
- `tasks.agents.zcode`：ZCode（配好后，没点名智能体的部分开发小活由自动选交给它，见下“智能体的权限跟成员走”）：`cmd`（启动器命令，要自己处理 `--box 文件 --model --reasoning -- CLI参数`）、`read`（沙箱里只读放回的目录）、`write`（可写的构建缓存）、`env`、`model`、`effort`、`trial`（自动选先试几个，默认 10）、`min_pass`（自动选的一次通过率低于它就先不派，默认 0.7）、`max_min`（一轮最多几分钟）、`max_requests`（默认 200）。见 [tasks.md](../../../../docs/tasks.md)
- `tasks.models`：派活能用的模型别名（有验证命令的开发活由服务定）；派活 `--model` 写了名单外的就走全局默认。思考档固定为 low/medium/high/xhigh/max
- `tasks.model_policy`：服务自动定档和升档的策略。缺省值和以前写死的逐项相同，完整样例见 app/config.example.json；写错不拦启动：`/status` 和启动报哪个键错，这一段整段按内置缺省处理，改好后重启服务。`tiers`：档位链，1 到 4 档，每档 `{"model", "effort"}`，模型要在 `tasks.models` 里（别名不分大小写，这一段里到处写的模型名都先按小写算）；缺省 `sonnet medium → opus medium → opus xhigh`，验证没过两次或被退回两次升一档，到顶不再升。`auto_roles`：这些角色的模型由服务定（本机跑、有验证命令的从第一档起步），缺省 `["", "开发"]`；只管服务定不定模型，不授权角色。`cap`：会话或角色模板写的思考档的封顶，缺省 `{"sonnet": "high", "opus": "medium"}`：高于封顶的降到封顶，`xhigh`、`max` 只在档位链顶端的模型上照写。`opus_start`：`allow_roles`（缺省 `["评审"]`）里的角色手写了 `opus` 才照写，别的角色改成 `fallback`（缺省 `sonnet high`）；这个名单只管手写 opus 留不留。`craft`：派活写了“画面:”的活从哪起步，缺省 `opus medium`；写明 `keep_efforts`（缺省 `["xhigh", "max"]`）里的档不盖掉，跟 `cap` 同一个规矩：起步模型是档位链顶端的模型才照写，不是的话按 `cap` 封顶，`cap` 里没这个模型就用起步档。画面活起步只在 `craft.model` 同时在 `tiers` 和 `tasks.models` 里时才另起，所以只改 `tiers` 要留意：新链里没有 `craft.model`（缺省 opus）时画面活起步不生效，画面活按普通活走（自动定档的角色从第一档起步，别的角色按手写的走），配置体检不报这一条；要画面活从哪起步，把 `craft.model` 也写成新链里的模型；`craft_skip_roles`（缺省 `["评审"]`）里的角色不做画面活起步，照自己写的走。`auto_up_skip_roles`（缺省 `["评审"]`）：这些角色验证没过、被退回也不自动升档，别的角色可以升一档。手写 opus 留不留、画面活起不起步、能不能自动升档是三件事，各看各的键，改一个不带另外两个。`escalation_budget`：升档时检查点按 `tasks.budget_default` 续一段，升到 xhigh 再乘 `xhigh_factor`（缺省 2）；旧配置里的 `model` 键不报错，但不再参与计算。不进配置的边界：云端任务不自动升档、不换人；角色的起步模型只在 `实例/roles/<角色>.md`，这一段只管服务自动定档和升档
- `tasks.heartbeat_min`：飞书任务多久没动静发一次心跳；`0` 关闭。企微不发
- `tasks.stuck_min`：本机任务多少分钟没有任何动作（没调工具、没输出、进程 CPU 平均不到 5%）算卡住：叫它的上级处置，15 分钟没动静再叫一次，120 分钟没人管才停；`0` 关闭
- `tasks.verify_timeout_min`：验证命令跑多久叫上级处置（不停；120 分钟没人管才停）。云端任务的复跑到点直接停
- `tasks.verify_retries`：派活写了 `--verify` 时，验证没过最多退回返工几次
- `tasks.wait_block_min`：等回复的任务最多挡同一件事的排队多少分钟；过了让排队的先跑，提醒主控一次
- `tasks.walk_max`：沙箱放回的每个目录最多看多少个文件和目录找私密路径，看不全就不放回或按失败交回。见 boundary.md
- `tasks.relay`：任务的完成、提问、失败先交给派活的那个会话（主控）处理，再由主控对人汇报；`false` 就原话直发
- `tasks.relay_max`：一个任务最多自动多跑几轮，任务回报转的指令、成员和投递轮里交的任务指令、派活共用这一个上限（没开工、排着队的补充不算；主人说句话重新数）。代码默认值是 10（`app/bridge.py` 的 `RELAY_MAX`，`app/tasks.py` 的 `steer_block` 用同一个数）；到了上限，新活要人来派
- `tasks.outbox_batch_s`：发件箱每个任务一拍最多办多少秒，没办完的下一拍接着
- `tasks.outbox_wait_s`：沙箱里的命令等服务回执多少秒，等不到不算办成
- `tasks.budget_default`：普通任务没明写 `--budget` 时的检查点（美元当量）。到了检查点任务停下交回主控，主控可用 `tasks.py instruct --task 短名#N` 说“继续，预算加到 X”。负责人任务不设单任务检查点
- `tasks.approval_hours`：权限请求多久没人定就自动拒绝并挂起（读权限申请按它自己的有效期）
- `tasks.auto_assign`：自动选智能体（没点名的开发小活交给便宜智能体）的 `candidates`、`roles`、`front_pattern`、`risk_pattern`、`risk_above`、`infra_stop`、`lead`。现在只校验形状，写了不生效：自动选仍按内置规矩，读它的改动另发；写错照样在 `/status` 报，不影响别的配置
- `tasks.compact`：缓存过期前压缩：上下文到 `min_ctx`（不写就按“省下的冷启动重写大于压缩花费”算，约 8.9 万）、闲置满 `idle_min` 分钟（不满 60）时压一次。只压等人回话的任务、还没到换新时间的聊天会话和旁听会话。`min_ctx` 写 0 关掉。别的时候交给 CLI 自己的自动压缩
- `tasks.identity_fallback`：命令行认不出调用方时按环境变量兜底（兜底的不带主人身份）。`auto`：没有 systemd 的机器才开。测试实例写 `true`。见 boundary.md
- `tasks.project_alias`：项目短名的别名：`{"仓库路径": "短名"}`，路径可以写 `~`。没配的仓库用目录名小写。短名决定任务编号 `短名#N` 和分支名 `bot/<短名>-<N>-<月日>`，建任务时定下，之后改别名只影响新任务。见 tasks.md 2.1
- `tasks.quota_alert`：订阅额度提醒：`five_hour` 是 5 小时窗口用量到多少提醒（0.85）；`five_hour_pace` 是 5 小时窗口“已用比例 ÷ 已过时间比例”到多少提醒（1.5，用量到 25% 才算，0 关）；`seven_day_pace` 是 7 天窗口的同一个比（1.1）；`plan_usd` 是方案没写 `预算:` 时花到多少美元当量提醒（30，0 关）。都只私聊提醒主人，不停活
- `tasks.quota_pause`：任一额度窗口用到多少就暂停所有 Claude 任务，刷新后自动接着干；0 关掉
- `tasks.resources`：按资源放行：`floor_gb` 1.5、`floor_pct` 10（可用内存底线取两者较大）、`pressure_pct` 20、`max_units` 8（单元总数上限）、`freeze_gb` 0.75、`freeze_pressure_pct` 60（可用低于 `freeze_gb` 或内存压力超过它就冻结一个单元）、`thaw_after_s` 60（冻满多久才解冻）、`thaw_margin_gb` 0.5 和 `thaw_pressure_pct` 40（可用回到 `freeze_gb` 加这个余量、压力不超过它才解冻）、`freeze_settle_s` 90（冻一个后至少等这么久、内存没见好才冻下一个）、`freeze_max_min` 20（冻满这么久就停掉单元，按中断交回）、`default_build_gb` 4、`default_light_gb` 1、`build_roles` `["开发","排查","验收"]`。见 tasks.md 第 1 节
- `tasks.resources.default_small_gb`：方案里的任务没有同类历史时，开工估算按多少 G
- `tasks.sandbox_read`：定时运行的沙箱里额外只读放回、可写挂载的目录（家目录里的 MCP 服务器、构建缓存之类）。见 boundary.md
- `tasks.sandbox_write`：定时运行的沙箱里额外只读放回、可写挂载的目录（家目录里的 MCP 服务器、构建缓存之类）。见 boundary.md
- `tasks.stream_keep_days`：终态任务的原始运行日志在压缩包 `stream.log.gz` 里按轮保留多少天；过期的前轮从压缩包前面剪掉，全部过期才删压缩包，`stream.summary.json` 里的复盘和花费摘要永久留。`0` 是压缩后不保留原始日志
- `max_parallel`：同时跑几个 Claude 会话
- `max_wait_seconds`：群里安静多久后整批处理；最多攒多久

## 容易看错的地方

- 「proj#3 开工」不在 `say` 的当轮回执里。夹具把任务启动换成「直接置成 running」，真正的 start 事件要 `run-task` 同步跑任务时才写；下一拍 `tick` 投递这个事件。所以它出现在 `dispatch-6-tick.json`。编号容易记错：主负责人自己那一轮也占一个号（proj#2），派下去的活是 proj#3。
- 回报的规矩是「下级只交上级」：临时成员的完成**不会直接发主人**，是进主负责人的收件箱。在 state 的 inbox 里核，不要在主人消息里等。
- 主负责人那一轮是夹具用 `lead_step` 模拟收尾的（posted 写成 99 是夹具副作用，不是生产行为），所以「主负责人原话直达主人」最后一程在这个夹具里走不全；这一程的行为测试在 tests/test_upward_relay.py（成员 send 的 direct 记录、silent lead 的服务补发）。ctl 里能核到「回报进收件箱、上级被叫醒、抄送账记一行」，这已经覆盖服务自己写的全部中继代码。
- `[派活]` 块的仓库必须写 `{repo}`（ctl 会换成临时仓库路径），写别的路径会被服务退回（仓库不认识）。
- max_running=1：任务一个一个放，别急着连发几个派活然后奇怪为什么后面的没跑。
- 会话键是不是私聊问渠道登记表（`session_key_private`），不认 `p2p:` 字符串前缀：企业微信的主人私聊键是 `wx:p2p:`，投递叫起来的那一轮照样按主人私聊算，`FCB_PRIVATE` 是 1。行为在 `tests/test_delivery.py` 的 `DeliveryTurnTest.test_wecom_owner_private_delivery_turn_marks_private`。
- 任务来源里没记会话键的老记录：投递用的会话键（`dl.origin_key`）按渠道登记表的前缀拼（企微 `wx:p2p:`、假 IM `fake:p2p:`），只读登记表的类和能力表、不建渠道对象（任务模块自己加载的那份登记表没绑服务）；记了会话键的照原样用。行为在 `tests/test_delivery.py` 的 `OriginKeyTest`。
