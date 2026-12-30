# Yonty Bot 功能地图

> 6.13.0 · 2026-12-28 · 维护：Yonty Bot contributors

索引，也是全面回归时从上到下走的顺序。每份功能文件四节：子功能、怎么到这里、用 ctl 怎么操作、容易看错的地方。每份功能文件（除本索引）标题下有一行 `<!-- covers: 主题, … -->`，声明这份地图负责的命令、配置键和子系统主题锚点；主题跨文件不重复，`tests/test_featmap_ratchet.py` 按它和“## 子功能”对账 CHANGELOG 未发布条目。操作工具 `ctl` 在 skill 目录里，用法见 [../SKILL.md](../SKILL.md)；所有命令都在仓库根目录跑，写完整路径，证据放 `_tmp/verify/evidence/`（不进仓库）。

1. [斜杠命令](slash-commands.md)：/help、任务和需求树、停工复工、权限入口、升级回执、/status 的 `project-secrets` 健康告警、/tasks 与菜单共用发起人可见性
2. [私聊派活到任务回报](dispatch-report.md)：主线，主人私聊派活 → 主负责人拆活 → 任务后台跑 → 回报往上交
3. [成员直达 /talk](talk.md)：主人直接跟成员说话，/back 回主控
4. [权限请求三选项](perms.md)：允许一次、总是允许、拒绝；发起人与可见性唯一入口 `app/actor.py`（次要飞书应用认主人、`always_key` 按用户 ID）；6.14.0 `mergepr` 审批执行器与 `/always` 单成员单仓自动合并
5. [定时任务](schedules.md)：[定时] 块建任务、/schedules、开关、独立定时任务 `schedread` 读权限申请与等批
6. [主控私聊的常驻进程](keepalive.md)：同一个会话接着用同一个模型进程，turn-ms 日志的 reuse=1；不认流式输入退回一轮一个；6.5.0 主人私聊 agy ACP 常驻复用（reuse=1）、跨会话粘性保护与 CHAT_KEEPALIVE_MIN=0 冷起回退
7. [任务来源缺字段时的回报去处](origin.md)：origin 漏斗补齐、认不出按群补、渠道没登记按主人私聊并记决策
8. [安装和升级前的系统前提预检](sysreq.md)：缺 tzdata/bwrap 一开始就拦，Node 只警告
9. [菜谱（个人场景）](recipes.md)：主控照 recipes/ 建成员挂定时；收回权限下一轮生效
10. [项目、多仓库和主负责人](projects.md)：/projects，合并、挪仓库、撤销、拆回与项目密钥全生命周期钩子（含失败印记与预演清理）
11. [申请读文件和分页读](grants.md)：申请、批准、分页读、收回和安全复核
12. [成员和线](members.md)：建改退成员、开收改线、改名后的归属、单文件项目密钥存储与 `/status` 体检、`secret` 命令权限边界
13. [外部事件和盯着的工作](webhook.md)：hook 来源、watch 登记、验签和权限边界；6.4.0 总截止时间、边界分隔符中和、无 `webhook_verify` 平台一律 401 不 fallthrough、外部事件唤醒仅压当轮主人身份
14. [渠道事件形状录制和回放](event-recording.md)：脱敏录制、大小上限和轮转、/status 提示、去重导出和离线回放
15. [智能体办事命令](agent-ops.md)：tasks.py 无 --do 子命令的命令面、防代码和地图漂移；6.4.0 任务内 need/tree/cleanup 可见性收口、五家适配层护栏与严格白名单 env 清洗、全护栏失败关闭与主控角色提示词/voice.py；6.5.0 内置护栏进程内缓存执行（YB_HOOK_INPROC=0 回退）、飞书并发推流/恢复通知与企微真流式分片回复摘要；6.14.0 受控箱外 PR 合并 `tasks.py merge`（成员任务里申请、主控私聊直办，发件箱 `outbox.claim` 认领、迟到回执进收件箱）
16. [主控私聊改写、纯文字投递和聊天轮限时](ctrl-chat.md)：markdown 转纯文字、看板更正、chat_command_timeout_min
17. [ctl 验证工具](ctl-tooling.md)：子命令一览，每个一行（干什么、什么时候用、回执看哪个字段）——start、doctor、say、event、script、lead、member、fire、run-task、tick、wait、ambient、out、state、tasks、restart、stop、hook-add、hook-send、task-cmd
18. [上手向导](setup-wizard.md)：`scripts/setup.py` 交互或 `--answers` 生成实例；飞书应用配置进实例自己的 lark-cli 目录、服务起 lark-cli 带上它；登录判定、换入和回滚
19. [任务取项目外仓库](fetchrepo.md)：tasks.py fetch、同组织直取、跨组织主人批准、MR 源目标分支（GitHub、云效按编号取，源分支删了或在别人 fork 里也取得到）、只读副本和凭据边界、云效项目令牌注入（项目密钥优先、主机兜底）
20. [群里的活带来由](group-source.md)：转交时记来由（服务给主控看过的消息原文）、handoff --of 指明主人那一句、tasks.py chatlog 读来源会话
21. [服务入口：bridge.py 的命令行](bridge-cli.md)：带错参数打印用法并非零退出；同实例服务在跑时第二份拒绝启动、不动身份套接字
22. [公开仓库可见性缓存](repo-visibility.md)：任务开工时后台刷新（refresh_visibility），发帖护栏只读缓存，判不出的按公开算
23. [开放控制协议 yonty-bot proto](proto.md)：YCP v1 的 `state/proto.sock`、Attach/`--standalone`、13 个 `bot.*` 方法、8 类事件、原生 `app` 渠道、`agents.blocked`/`YCP_BLOCKED_HARNESSES` 与参考客户端

命令面的对账由 `python3 -m unittest tests.test_featmap_ratchet` 管：tasks.py 的 --do 动词、无 --do 子命令、命令登记面和实现里直接答的斜杠命令、权限请求执行器（从 `perm_execs()` 现算）、`ctl event --kind` 选项、docs/config.md 列的用户可改配置键、CHANGELOG 未发布段每一条、ctl 子命令，缺地图条目（或登记的例外）会直接红，照着报错补到对应文件。还没写进地图的整块功能：旁听、企微通道接入（流式回复已入 agent-ops.md）、飞书任务同步、云端执行、PR 自动评审、设备租约、复盘；完整升级流程（升级回执已写在[斜杠命令](slash-commands.md)）。6.3.0 的智能体自测/演练口径、任务级停复工和群聊可见性已补进现有地图（[斜杠命令](slash-commands.md)、[上手向导](setup-wizard.md)、[智能体办事命令](agent-ops.md)、[项目](projects.md)、[群里的活带来由](group-source.md)），不另列未映射条目。6.4.0 的护栏与适配层加固、任务内 `need`/`tree`/`cleanup` 可见性、Webhook 加固、主控角色提示词与 `voice.py` 文案层也已补进现有地图（[智能体办事命令](agent-ops.md)、[外部事件和盯着的工作](webhook.md)），不另列未映射条目；同批只是同步校准了 [上手向导](setup-wizard.md)、[系统前提预检](sysreq.md) 里的测试命令类名（`tests.test_setup_wizard.SetupWizardTest`、`tests.test_sysreq.SysreqTest`），不是新增 6.4.0 功能条目。6.5.0 的主控私聊 agy ACP 常驻复用、内置护栏进程内缓存执行（`YB_HOOK_INPROC=0` 回退）与跨会话粘性保护已补进 [主控私聊的常驻进程](keepalive.md) 和 [智能体办事命令](agent-ops.md)；飞书共享网关并发按流串行、首块合卡、恢复通知与企微真流式分片回复（`channels.wecom.stream_reply`）摘要补进 [智能体办事命令](agent-ops.md)，6.6.0 的 30 秒零配置演示、安装脚本/统一 CLI/容器部署与双语参考文档，6.7.0 的六大热点拆分、进程内护栏缓存与软链切换修复，6.8.0 的显式 `reply` 发话通道与内部机轮静默，6.8.1 的仓库 Agent Skills 放行与失败交接说明，以及 6.9.0 新增的开放控制协议 `yonty-bot proto`（YCP v1、原生 `app` 渠道与 `agents.blocked`/`YCP_BLOCKED_HARNESSES` 策略护栏，见 [开放控制协议 yonty-bot proto](proto.md)）均已同步进上述功能地图或单独成图。6.9.1 的云效按域代理（`platforms.codeup.proxy`，[智能体办事命令](agent-ops.md)），6.9.2 的 agy 跨工作树不复用旧会话（[成员和线](members.md)）、跳过已停工任务的隐式路由（[成员直达 /talk](talk.md)）与只读 `_ext/` 副本的安全删除（[任务取项目外仓库](fetchrepo.md)），以及 6.10.1 的成员对话轮完整答复（[成员直达 /talk](talk.md)），均已同步进现有地图，不另列未映射条目；6.9.1 的 `GIT_TERMINAL_PROMPT` 和 6.10.1 的服务注隐藏虚拟分支名没有单独的地图条目，6.10.0 的零构建双语官网是纯静态站点、不进这张 bot 功能地图（由 `tests/test_site_static.py` 守护）。

发版后 `CHANGELOG.md` 的 `## [未发布]` 段为空时，对账口径改为三处一起看：最近发版节（`## [x.y.z]`）里的条目关键词、代码登记表现算（`app/ops.py`、`app/slash_registry.py` 等，仍由上面的棘轮读）、以及每份功能文件 `## 子功能` 的位置守卫；`tests/test_featmap_ratchet.py` 的 `test_subfeature_items_not_appended_after_pitfalls` 会检查每份功能文件 `## 容易看错的地方`：抓空行隔开的新 bullet 块和带小写功能标记（如 `（grpboard63）`）的 bullet，全大写缩写（如 `（SHA256）`、`（HTTP2）`）不算标记；新功能条目不得写进 `## 容易看错的地方`，应写进 `## 子功能`，不能因为未发布段为空就跳过结构核对。

## 核心使用场景基线（S1–S7，发版前必模拟）

- **S1 主控私聊日常沟通**：含傲娇人味与事故/审批场景切“战斗脸”；核验入口：[ctrl-chat.md](ctrl-chat.md)、[talk.md](talk.md)、[perms.md](perms.md)，`ctl say/out` 回执
- **S2 主控转交项目负责人**：`handoff` 归属与 `短名#N` 回执；核验入口：[dispatch-report.md](dispatch-report.md)、[group-source.md](group-source.md)
- **S3 项目负责人拆活并驱动下属智能体干活**：常规 `Read`/`Edit`/`MultiEdit`/`Bash`/`git`/`tasks.py`/读技能/读工作区外已批路径零误拦；核验入口：[dispatch-report.md](dispatch-report.md)、[perms.md](perms.md)、[grants.md](grants.md)
- **S4 验收红闸与复跑通过后提交 Draft PR**：核验入口：[dispatch-report.md](dispatch-report.md)、[projects.md](projects.md)
- **S5 同事群聊看板/任务树隔离与权限审批放行/拒绝**：核验入口：[slash-commands.md](slash-commands.md)、[perms.md](perms.md)、[group-source.md](group-source.md)
- **S6 定时任务作用域与项目密钥/安全取码（能用不能看）**：核验入口：[schedules.md](schedules.md)、[members.md](members.md)、[projects.md](projects.md)
- **S7 新用户 30 秒本地试玩与向导上手**：核验入口：[setup-wizard.md](setup-wizard.md)、[quickstart](../../../../docs/quickstart.md)
