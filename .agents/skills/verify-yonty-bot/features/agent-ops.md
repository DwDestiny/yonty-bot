# 智能体办事命令

> 1.3.0 · 2026-12-19 · 维护：Yonty Bot contributors
<!-- covers: agent-ops, agent-commands, agent-diag, diag-hash-boundary, identity, batch, need, tree, cleanup, outbox-envelope, handover-wip, agy-stream-json, zero-tool-turn, agy-finish-guard, schema-env-clean -->

## 子功能

- 诊断和接手：`tasks.py diag` 看额度、在跑任务、单个任务和最近报错；`tasks.py diag --errors [--days 7] [--detail 序号] [--versions]` 按日期和类型归类服务日志里的异常（默认 7 天最多 60 天，每类一行只写有的日期，默认只给类型和位置，`--detail` 才给脱敏原文，`--versions` 才列全版本和启动时间，成员任务里不给用，主人 `/status --errors` 同权限，服务所在机器的命令行也能用）；`tasks.py attach` 让主人进任务工作树接手
- 说明、历史和树：`tasks.py docs` 按主题读产品说明；`tasks.py history` 查自己名下的任务历史；`tasks.py need` 读原件包；`tasks.py tree` 看需求树
- 方案和派活：`tasks.py plan` 登记或更新方案；`tasks.py drop-plan` 撤方案；`tasks.py dispatch` 派后台任务；`tasks.py batch` 一次交一批命令；`tasks.py board` 更新项目看板；`tasks.py instruct` 给运行中的任务补指令
- 转交和投递：`tasks.py handoff` 把主人这条消息原样交给成员；`tasks.py send` 把一条消息投给聊天、主人或任务收件箱
- 受控合并：`tasks.py merge` 是受控箱外 PR 合并通道：成员在任务里申请（服务核资格、任务链、仓库和平台后发主人审批卡，主人 `/allow pN` 批准后由服务代为合并，结果进任务收件箱），主人在私聊里由主控当场直调（同一轮同 PR 幂等，写决策日志）；群聊、同事、非主人口径与定时/遗留任务一律硬拒
- 一轮的收尾：`tasks.py ask` 提问后等答；`tasks.py handback` 交回这一轮结局；`tasks.py progress` 在重大节点报进展；`tasks.py quiet` 明确这一轮不回话；`tasks.py reply` 显式提交本轮对人回复正文（6.12.0 起覆盖主控与全部成员任务：`chat=True`/`chat=False`，直属主人直达、下级送上级收件箱，只写结论、建议与待拍板项；模型最后回复与 `handback` 只留内部审计）
- 跨会话连续：`tasks.py handover` 写下一段会话要看的交接（英文实例的交接栏名与用法、解析表同一套写法）；`tasks.py persona` 写主人定的常驻提示词
- 停工、复工和清理：`tasks.py stop --task 短名#N` 停一个任务；`tasks.py resume --task 短名#N` 复工一个任务；`tasks.py cleanup` 清理已合并任务的工作树和分支
- 收件格命令的成员引用和成批落盘：`handoff --to`、`dispatch --member`、`schedule --to` 可以写 `/members` 当前显示的新名字，收下时服务换成成员键；改名前的旧名字按「没有在岗的成员」拒。一批里有一条认不出或校验不过，整批都没收；落盘失败（盘满、写不进）也一条都不进内存和盘，回执说清，下一次写盘好了照旧收；收件格（`turn_marks`）收到字段不是文字的记录（命令名、正文、请求号在 JSON 里写成了对象或数字）和不是 JSON 对象的请求也当场退回，回执说清第几条、哪个字段，不带 Python 报错原文；校验不过拒写的原因带回执（管任务命令里状态转换被拒写明是哪件、从什么变成什么），别的异常只进日志
- 6.12.0 显式发话兜底与 `act` 严边界放行：面向人的对话轮未显式调用 `reply`/`send`/`ask` 时同轮退回提醒 1 次，二次降级为 1–2 行精简回执（不倒出多屏过程日志）；下级 `reply_sent` 防重复投递，单源 `ACK_MARK_RE` 剥离反引号收件标记。tasks.py 的 `act` 6.12.0 起在 `scope_guard.SERVICE_OPS` 按严边界放行（保留前置权限链，支持带 `Bash` 的 `agy`/`Devin` 成员经 `SERVICE_MARK` 在箱外执行单条纯参数动作，禁 heredoc 与 `--file`/`--spec`/`--register`，不进 `CTRL_OPS`/`TASK_CMDS`）；`grant --file` 不受影响。
- 命令行身份只按服务认出的链路算：任务单元按 cgroup、MainPID、InvocationID 和当前轮次一起核对（同名单元、写 cgroup.procs、单元退出后再起同名都冒充不了）；macOS 或没有 systemd 的 Linux 回退到独立进程组，由 bridge 登记 runner 后沿父进程认。`tasks.identity_fallback` 的 auto 只在非 systemd 机器和测试里按环境变量兜底，兜底也不带主人身份；服务在线但 `whoami` 没回话就是认不出，不落回按本进程猜。测试：`tests/test_identity.py` 的 `IdentityTest`、`UnitIdentityTest`，`tests/test_tasks.py` 的 `AskBridgeTimeoutTest.test_whoami_timeout`

- `tasks.py diag --errors` 归类边界：十六进制哈希、UUID 紧挨汉字（如“负责人是abc12345已处理”）也认得出，边界只看英文字母数字下划线、归一成 `<hash>`；普通英文单词不受影响
- 零工具单轮与 agy stream-json 口径（#330/#331）：旁听、独立验收等零工具判断只认智能体按 schema 交回的 `structured_output`（不再把散文 `result` 当 JSON 摘要；agy 只回散文（`rc=0` 但缺 `structured_output`）时不插话、散文不进群）；失败回退按 `usable` 与 `missing_caps` 分开写原因，不把可用性或可执行性问题混成“缺结构化输出”；非 schema 的零工具轮清除继承的 `YB_AGY_SCHEMA`，不把带 schema 的放行漏进普通零工具轮；`finish` 仅在 `YB_AGY_SCHEMA=1`、非 ACP 传输且模型和工作目录核对通过时放行，别的工具照旧拒，ACP 传输和不带 schema 的轮照旧拒；老版 `agy` 不认 `--json-schema` 而非零报错退出时，按该轮没跑成处理并在回执写明原因（docs/usage.md、docs/config.md 同口径）
- 智能体自测与演练的没测成口径（#346/#347）：账号停用、额度用完、网络或环境缺失等没测成（`ok is None`）不写 `fail`、不写 `tried`、不推 `/agents skip`/`/agents issue`、不算适配失败；只有确认真失败才写 `fail` 并给选项；混合步骤真失败优先于没测成；同一版本全部通过清掉残留 `fail`（`/agents drill`、更新自测和升级后自测同口径）。
- 6.4.0 任务内权限与可见性收口：`tasks.py tree`、`tasks.py need` 的跨可见性读写按本机可信身份与所属人校验，移除 `need` 无参环境变量捷径（保留服务在线/离线本机可信身份与 `ident_of(allow_done=True)`，结束任务仍可读原件包）；`tasks.py cleanup` 的鉴权收口到后台任务子进程，主控与同事群轮次的正常清理行为不变。
- 6.4.0 五家适配层护栏与严格白名单 env 清洗：agy 补 `MultiEdit`/`NotebookEdit`/`Grep`/`Glob`/`LS` 的 `.gemini` 凭据保护、技能白名单、`Cwd` 校验与 `AgyStream` `hook_decision` 校验；Devin 补 `NotebookRead`/`NotebookEdit`，全路径（含 `boxed=False`/`SERVICE_MARK`）强制经 `clean_exec_env` 严格白名单并置空 `PATH`/`FCB_*`/`YB_*`/`GIT_EDITOR`/`BASH_FUNC_*`/`PROMPT_COMMAND` 等高危键；ZCode/Pi 独立钩子账与 `_hooked` 校验。
- 6.4.0 全护栏失败关闭与递归解包：四大护栏、`scope_guard`、`agent_hook`、`fcb-githook` 配置损坏、非对象或异常 stdin 一律失败关闭，`agent_hook` 日志改单行 JSON；递归解包 shell 包装、变量/命令替换命令头、进程替换 `<(...)`、shell 函数、续行折叠、内联解释器与 `| xargs` 动态命令头统一失败关闭；`KNOWN_HOOK_BYPASSES` 79→11；保持 `chat-ws/` 普通写入、`git push -u origin HEAD`、`git ls-files | xargs wc -l`、纯字面量 `echo/printf | bash` 等日常开发放行。
- 6.4.0 主控专属角色提示词与文案层：主控聊天、`zero_turn`、`rules_fit`、`rules_oversize`、`bridge_keep._sig` 统一加载 `prompts/角色/主控.md`；守则单行 `<!-- voice-anchor: ... -->` 自动置顶到准则之后、总览与硬规则之前；`app/voice.py` 白名单双语模板池、实例 `prompts/voice-copy.json` 覆盖、确定性轮换与 `seed`、坏 JSON 记日志回退内置模板（不可用再回退 `default`），仅非默认风格启用、默认风格保持原样，已接入 `/new` 与 `/cancel` 日常回执。
- 6.5.0 内置护栏统一进程内缓存执行（perf65-hook）：`app/hooks/agent_hook.py` 对全部内置白名单护栏脚本采用 stat 缓存 `compile()` + 干净命名空间 `exec()`，提供 `run_inproc(..., lock=None)` 入口与 `YB_HOOK_INPROC=0` 强制子进程回退开关；整条护栏链实测从 ~281ms 降至 ~6.9ms（提速 ~41×），7 天 11,418 条真实调用重放 0 新增拦截；`device_guard.py` 改为 `sys.exit(2)`，非主线程跳过 `SIGALRM`、主线程恢复外层定时。
- 6.5.0 飞书并发推流、恢复通知与企微流式回复：飞书共享网关按 `stream_id` 串行、跨命令并发（慢 `stream_push` 不阻塞其他命令），私聊 `history` 支持 `since_ids`/`since_ts` 内存连续性判断；首块文本合并进 `stream_start` 一次开卡（省 1 次开卡 RTT），增量改为单后台线程最新优先合并推送；`sender_name` 优先经网关 `contact_get` 获取（失败无损回落 `lark-cli`）；主应用 `ws_ready` 后异步线程发送一次“飞书共享网关已恢复”私聊（发送成功再清记事，避免读线程自死锁）；非 Claude 主控 `/status` 改为温和正面的“会话整理：{label} 由引擎自动管理上下文，定时压缩会自动跳过，无需手动压缩。”；企微 `wecom_gateway.mjs` 与 `app/channels/wecom.py` 接入 `stream_reply` 真流式分片推送，`channels.wecom.stream_reply` 默认 `true`，写 `false` 退回一次性回复；流式会话超过 6 分钟过期（846608）自动补推最终全文至原会话不丢字。

## 怎么到这里（用户的角度）

- 主人不直接记这些命令：主人在私聊里派活、叫停、让主控诊断或读文档；主控、成员和任务里的智能体照产品说明跑对应 `tasks.py` 命令，服务当场办或写进收件格
- 这些命令是智能体请服务办事的命令面，不是斜杠命令；它们背后主人看得见的结果分别落在派活回报、定时、成员、权限、停工复工等功能里

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/agent-ops-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/help' --out _tmp/verify/evidence/agent-ops-1-help.json
```

看到这些才算好的：

- 实例 doctor 全 ok，`/help` 由服务直接答；这说明命令面所在的服务入口起来了
- ctl 的假模型不真执行 Bash，不能用 ctl 假装逐条跑这些命令；身份、沙箱发件箱、交回、派活、诊断、清理这些协议行为由 `tests/test_ops_cmds.py`、`tests/test_handback.py`、`tests/test_tasks.py` 等行为测试核
- 这份地图的作用是挡住命令面漂移：新增、改名或删除这些子命令时，对账棘轮要这里同步，不让文档和代码各说各话

## 容易看错的地方

- 这些命令大多只能由被服务认出来的主控、成员或任务身份执行；直接在终端里跑不一定代表真实链路。
- `tasks.py batch` 只是成批提交，不是另造一套命令；批里单条仍按自己的身份和参数校验。
- 带范围任务在真 bwrap 里经发件箱办事：`rid`、`ts`、`wait` 是发件箱信封（去重、回执、慢动作计时），不是智能体写的命令字段；服务在入口剥出正文，`need`、`tree` 和别的成员命令走同一条通道。验真实链路要看箱内 `tasks.py` 的回执和 `outbox.ack.jsonl`，直接调服务内函数不算。
- `tasks.py quiet` 只用于投递、回报这类没人在等话的轮次；人发来的消息不能用它当不回答的借口。
- “服务没在跑”只表示真的连不上服务（#286）：服务在线但办这条命令时出错，回执要按“服务办这条时出错：<原因>”分类；连上了但等够时间没回话，要说“服务在跑但这条没回话（等了 N 秒），可能还在办，先别重交；用 tasks.py diag 看看”，都不能误报成服务没在跑；日志照记。验法在 `tests/test_ops_cmds.py` 的 `test_service_error_is_reported_as_error_not_as_down`、`tests/test_tasks.py` 的 `AskBridgeTimeoutTest`。成员引用、整批拒收和落盘原子性的验法在 `tests/test_ops_cmds.py` 的 `RecRefs` 一组。
- `tasks.py cleanup` 和 `/task clean` 的清理由服务按任务记录把关（#262）：工作区有没提交改动就拒删，回执说人话、列头几个文件并给“让负责人提交 / 存档后清”两条路，不带 git 原话、完整路径或 `--force`；`/task clean 短名#N 存档后清` 只有主人能用，先把改动存成任务分支上的存档提交再删，存不成什么都不删。行为测试在 `tests/test_branches.py` 的 `CleanDirty`。
- 主控代跑的 `tasks.py need`、`tasks.py tree` 读操作按这一轮说话人认能不能看（和本人发斜杠命令一个口径）：同事查别人发起的需求根只回“没有这件或不归你看”，查不到和不能看同一个说法；`member`、`project`、`hook`、`sched` 的 list 读法同样核一遍（同事不能看，主人在群里被请回私聊）。成员任务里按任务身份读自己这棵树的用法不变。主人在群里经主控看私聊里发起的和本人发 `/tree` 一样指回私聊；`line`、`trigger` 的 list 同样核。矩阵（主人、派活的同事、别的同事 × 飞书私聊、飞书群、企微私聊，逐个读操作）在 `tests/test_ops_cmds.py` 的 `ControllerReadVisibility`。
- 云效平台配置：`platforms.codeup.enabled=false` 同时关闭云效平台接入和任务取云效 HTTPS 仓库时自动带令牌；`platforms.codeup.token` 建合并请求和 `tasks.py fetch` 取云效仓库共用，`platforms.codeup.git_user` 不写时是 `oauth2`；`platforms.codeup.proxy` 是云效（Codeup）的按域代理，同时覆盖云效 **OpenAPI 调用**（`tasks.py mr` 建草稿合并请求及 `mr_refs` 查合并请求源/目标分支）和宿主机 `tasks.py fetch` 克隆/拉取云效 HTTPS 仓库（经 `http.https://codeup.aliyun.com/.proxy` 按域注入，只给这个来源一字不差的地址：GitHub、别的域名、非默认端口、SSH 写法都不带，也不影响任务外的手工 `git push`），默认空串直连。仅支持 `http://`、`socks5://`、`socks5h://`（不支持 `https://` 代理），账号密码按 URL 百分号编码写（如 `@` 写 `%40`），不改全局代理、不影响其他平台与 IM；代理配置不合法、连不上、超时或认证失败时按实例语言报原因和 `platforms.codeup.proxy` 这个配置项，`mr_refs` 因此失败走专用提示（不标“Codeup 原话”、不怪个人令牌），git 原话里的代理密码换成 `***`，不回显代理地址、账号密码和令牌；配代理后走 `python3 tasks.py mr` 建草稿合并请求（及 `mr_refs` 查合并请求源/目标分支）验一次，再在任务里 `tasks.py fetch` 一个云效 HTTPS 仓库验一次。
