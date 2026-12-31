# 更新日志

> 6.14.0 · 2026-12-31 · 维护：Yonty Bot contributors

本页按 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的分组写，新版在上。每条面向装了 Yonty Bot 的人：这版多了什么、行为变了什么、修了什么。

- 版本号只写在根目录 `VERSION`；每版对应一个 `v<版本>` 标签和一条 GitHub Release。
- 日期是标签所在提交的北京时间（UTC+8）日期。GitHub Release 页显示的是 UTC，晚上 8 点以后的版本，Release 页的日期可能差一天。
- “主人”指装这套机器人、拥有最高权限的那个人；“主控”是接主人话的那个智能体；“主负责人”是每个项目里管整个项目的那个成员（5.0 起；4.x 及以前的条目里叫“项目经理”，是固定的一个 Claude 会话）。
- 升级用 `/upgrade`；实例属主在实例所在机器上也可以用 `python3 <实例目录>/tasks.py upgrade`。有人工步骤的版本在标题后标 **需要人工步骤**，等任务跑完才升的版本标 **升级会等任务跑完**。升级要求的机器可读版本在根目录 `UPGRADE.json`：`wait_below` 是 `5.4.0`，意思是从 5.4.0 以前的版本升上来要等在跑的任务结束（任务树改了任务记录格式，跑到一半的任务不能带着旧代码继续）；`notes` 按版本登记要人手工做的步骤，3.1.0 以后标了 **需要人工步骤** 的版本都有一条。2.0.0 的人工步骤发生在 `UPGRADE.json` 出现之前（3.1.0 才加），所以只写在本页。
- 更细的实现说明和旧版（skill 时期）记录在 [docs/guide.md](docs/guide.md) 的“变更记录”。

## [未发布]

## [6.14.0] - 2026-12-31

这一版新增受控的沙箱外 PR 合并通道：在岗项目主负责人与开线成员在自己的任务里就能对本项目主仓的 GitHub/Codeup 合并请求发起合并，由服务在宿主机执行、主人用标“不可逆”的 `pN` 审批卡把关，代码平台凭据始终不进沙箱；同时收紧未读收件箱下的合并类命令，并修复升级 CI 判定把“已跳过”的非必需检查误判为未知。升级不用等任务跑完，没有人工步骤。

### 新增
- 受控沙箱外 PR 合并通道 `tasks.py merge`（PR `#440`、`#441`、`#444`、`#445`，`app/merge_pr.py`、`app/texts/merge_pr.json`、`app/platforms/{base,github,codeup}.py`、`app/ops.py`、`app/tasks_cli.py`、`app/tasks_box.py`、`app/bridge_marks.py`）：在岗项目主负责人与有效开线成员在纯主人人类链任务（含对话轮与交付轮）内可对本项目已登记主仓的 PR 发起合并，支持 GitHub 与云效（Codeup），可选合并方式与合并后删源分支；主人私聊收到标“不可逆”的 `pN` 审批卡（仓库、PR 编号、标题、分支、commit 短 SHA、合并方式），`/allow pN` 单次批准（对话轮结束后仍在宿主机执行），`/always pN` 按单成员×单仓库授权、覆盖该仓任意 PR；主人私聊人类轮里主控也可直接调用合并（同轮同一 PR 只合一次）；
- `mergepr` 审批账本与合并命令护栏（PR `#442`，`app/perms.py`、`app/hooks/irreversible_gate.py`、`app/bridge_perms.py`）：`/always` 自动合并纯只读判定，`executing` 崩溃恢复为 `uncertain` 不自动重放，提交变化自动作废旧卡并改灰；任务有未读收件箱指令时，拉取前先拦 `gh pr merge`、`gh api` 合并端点（REST `pulls/<N>/merge` 与 GraphQL `mergePullRequest`）和本实例 `tasks.py merge`，`tasks.py reply/send/ask/handback/progress/instruct` 的发言正文不误拦；

### 变更
- 合并前复核与超时保护（PR `#441`、`#444`，`app/platforms/{github,codeup}.py`、`app/merge_pr.py`）：合并前复核成员在岗、线未关与远端 head SHA（防合并期漂移，head 变化退回重新审批）；写阶段超时跑只读自检；群聊、同事私聊、`[任务回报]`/`[投递]`、定时、webhook、跨仓与未登记主仓调用一律硬拒，代码平台凭据永不进 `bwrap` 沙箱；
- 双语规则、智能体文档与边界/成员文档同步 `tasks.py merge` 口径（PR `#446`）。

### 修复
- GitHub `commit_ci` 把非必需 check-run 的 `completed/skipped` 按通过计算，不再误判为 `unknown`；必需汇总项 `ci-ok` 仍严格要求 `success`（PR `#443`，`app/platforms/github.py`）；
- `scripts/proto_client_example.py` 连不上或缺失 socket 时以简洁错误与退出码 1 退出，不再打印 Traceback（PR `#446`）。

### 升级说明
升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。回滚：没有状态格式破坏性变更，想撤回已批准的合并授权先用 `/perms revoke` 撤掉 `merge:*` 规则，再直接回退 `6.13.0`。

## [6.13.0] - 2026-12-28

这一版解决常驻成员（含项目负责人）多轮对话失忆与 `_tmp/` 草稿丢失问题——引入按安全桶物理隔离的持久对话工作区、同根对话 30 分钟复用与单次记 `oN`、会话头三分支分桶隔离与私聊 `/new` 按桶持锁翻篇、持久工作区换家/额度切家保护，并修复 GitHub `commit_ci` 超 100 分片分页漏查；升级不用等任务跑完，没有人工步骤。

### 新增
- 常驻成员分桶持久对话工作区与全生命周期保护（PR `#433`，`app/tasks_box.py`、`app/tasks_lifecycle.py`、`app/tasks_cloud.py`、`app/tasks_finish.py`、`app/tasks_run.py`、`app/tasks_sandbox.py`、`app/agents_agy_cls.py`、`app/texts/en.json`、`tests/test_fix692_agy_cwd.py`）：按安全桶（`owner-p2p`/`p2p-<h12>`/`grp-<h12>`/`sys`，空桶 fail-closed）分配深度=1 持久目录 `chat-<repo>-<member>-<bucket>`（detached `HEAD`），新对话轮自动复用目录并保留 `_tmp/` 草稿，使 `agy` 等同 `cwd` 约束智能体可跨任务续接；`make_worktree` 全程持文件锁且零新增 `spawn`，按盘上形态强制 clone 走无凭据最小探针 `bwrap` 沙箱（不挂 `~/.claude` 与 `~/.claude.json`），形态切换保护 `_tmp/` 外未跟踪文件；`agy__manifest` 仅持久工作区用共享清单；`tasks_run` 续轮缺目录自愈并跳过持久 clone 收尾空 `clone_fetch`；`cleanup`/`agent_unbox`/`archive_wip`/`remove_worktree` 保护活跃共享任务、仅回拉登记的 `bot/` 存档分支且回拉失败完整回滚。
- 会话头三分支分桶隔离与私聊 `/new` 按发送者安全桶翻篇（PR `#435`，`app/tasks_team.py`、`app/tasks_cost.py`、`app/members_mailbox.py`、`app/bridge_turns.py`、`tests/test_tasktree.py`、`tests/test_members.py`、`tests/test_direct.py`、`tests/test_handback.py`）：新增 `_head_loc(t)` 与 `_member_sib_ref(m)`（覆盖无 `line` 常驻成员），对齐 `sibling_head`/`sibling_save`/`sibling_fork`/`sibling_drop`/`heads_due`/`after_compact`/`reset_chat_head*` 共 7 处入口；对话头落 `chat_heads[bucket][model]`，非 `owner-p2p` 工作头落 `heads[model@bucket]`，空桶与跨引擎 fail-closed；私聊 `/new` 按发送者清对应桶并持同一 `.lock` 记 `chat_reset_at`，防止运行中旧任务收尾复活旧头；`member_busy` 对共享同一持久工作区的 `running` 任务不论先后互斥、不阻断 `waiting`。

### 变更
- 常驻成员同根对话复用与单次记 `oN`（PR `#435`，`app/members_mailbox.py`）：`deliver` 处理 `handoff --need <已有根>` 且该根无活节点时，30 分钟内复用同根同桶且未清理/未停工/未重做的最近对话轮（`resumed`），`append_need_origin` 统一只写一次不重复记 `oN`；保留主人私聊插话在办群任务的既有约定（同桶 `owner-p2p` 优先，已结束群任务严禁跨桶复用），`--need new` 仍强制新开。
- 持久对话工作区跨智能体交接与额度切家保护（PR `#434`，`app/tasks_quota.py`、`app/tasks_tree_ops.py`、`app/tasks_cloud.py`、`tests/test_fix692_agy_cwd.py`）：`to_agent` 与 `hand_over` 原位保留持久共享目录与 `_tmp/`（不 `worktree move`、不拆工作区、保持真实盘上 `clone` 标记），回退读 git 摘要按盘上形态强制 clone 走探针沙箱；发生非 clone ↔ clone 形态切换且 `_tmp/` 外有改动时先存档到主仓，存档或沙箱失败拒绝切换；`archive_wip(t, locked=True)` 在 `hand_over` 任务锁内改走 `tk._update_now` 消除 Linux `flock` 自死锁。

### 修复
- GitHub `commit_ci` 超 100 分片分页漏查（PR `#431`，`app/platforms/github.py`、`tests/test_platforms.py`）：`/check-runs` 按需翻页合并（`page=2..10`）、`total = max(total, page_total)`、`id` 去重、命中失败即短路，异常/空页/未满最新总数一律 fail-closed 返 `unknown`，避免超过 100 片 CI 时误退回本机全量单测。
- 遗留缺 `chat_type` 群来源任务分桶隔离与防跨桶复用（PR `#438`，`app/tasks_box.py`、`tests/test_fix692_agy_cwd.py`）：`chat_bucket_of` 对 6.13.0 之前写入、缺少或异常 `chat_type` 的群来源任务做零副作用归一化并归入 `grp-<h12>`（兼容 `wecom:grp:...` 与旧群键，缺群号时 fail-closed 返回空串），不再误归入 `owner-p2p`，防止主人私聊跨桶复用已结束历史群任务。
- 双语架构/成员/任务文档与功能地图同步 6.13.0 口径（PR `#432`，`docs/{,en/}{architecture,members,tasks}.md`、`.agents/skills/verify-yonty-bot/features/{talk,members,dispatch-report}.md`）。

### 升级说明
升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.12.0] - 2026-12-28

这一版统一成员显式对人发话与对话轮边界，并新增 YCP v1 看板/任务列表接口、MR 落盘与对话自配置回执；升级不用等任务跑完，没有人工步骤。

### 新增
- 统一成员显式对人发话（PR `#424`、`#426`、`#427`、`#428`，`app/tasks_run.py`、`app/delivery.py`、`app/bridge_relay.py`、`app/bridge_commands.py`、`app/ops.py`、`app/tasks_box.py`、`app/tasks_cli.py`、`app/hooks/private_guard.py`、`app/hooks/scope_guard.py`、`app/wfpath.py`、`app/wfpath_writes.py`、`app/i18n.py`、`app/texts/core_tasks.json`、`app/texts/en.json`）：成员所有轮次（`chat=True` 与 `chat=False`）统一经 `tasks.py reply` 显式对人发话，模型 stdout 与 `handback` 永久留在内部审计，`/task` 与 `/task info` 同步向 `done` 对话轮开放；
- `outbox_drain` 严守 `dl.KEY` 边界（PR `#427`，`app/delivery.py`、`app/bridge_relay.py`、`app/bridge_marks.py`、`app/tasks_box.py`）：runner 不越界消费 `reply`/`send`，bridge 确认投递成功后再写 `reply_sent`；`member_say` 先判上级仍在位再做 `reply_sent` 去重；离线无服务与非成员/已退场成员调用 `reply`/`send --to 上级` 明确拒收、不写死记录；
- 轻量对话轮提示词与同轮退回提醒（PR `#428`，`app/tasks_run.py`、`app/texts/core_tasks.json`、`app/texts/en.json`）：新增轻量 `chat_first_prompt`（保留 `[长任务 ref]` 与 `这是后台任务` 契约头，剥离工作树路径/分支/四段式汇报外壳）；成员轮未调用 `tasks.py reply` 时自动发 1 次同轮 `reply_nudge`，仍未发话则置 `unspoken=True` 降级为 1–2 行 `brief_receipt` + `/task <编号>`；对话轮非 `_tmp/` 脏文件提示仅写内部 `events.jsonl`，不混入 `add_note()` 与私聊正文；
- 对话轮结构化写仓护栏（PR `#426`，`app/hooks/private_guard.py`、`app/hooks/scope_guard.py`、`app/tasks_run.py`、`app/wfpath.py`、`app/wfpath_writes.py`、`app/i18n.py`）：对话轮（`FCB_CHAT=1`）结构化写工具只放行 `<工作树>/_tmp/`，改仓库文件直接硬拦（exit 2，指引改走 `tasks.py dispatch` 与 `tasks.py reply`，不附 `grant --read`）；`tasks.py reply` 入沙箱放行白名单；`tasks.py act` 纳入 `SERVICE_OPS` 安全拆箱（拒绝 `--file`/`--spec`/`--register` 与 heredoc，保留 `grant --file` 且不混入 `CTRL_OPS`/`TASK_CMDS`/`HOOK_CTRL`）。
- YCP v1 看板与任务列表（PR `#425`，`app/proto.py`、`app/proto_board.py`、`app/proto_handlers.py`、`app/tasks_finish.py`、`app/tasks_tree_ops.py`、`docs/proto.md`、`docs/en/proto.md`、`scripts/scaffold_manifest.py`）：YCP v1 `bot.*` RPC 由 11 个扩至 13 个，新增只读 `bot.board.snapshot`（脱敏看板汇总、项目分组、四列状态与待审批关联）与 `bot.tasks.list`（按项目/状态筛选与分页）；
- 合并请求结果自动落盘（PR `#425`，`app/tasks_finish.py`、`app/tasks_tree_ops.py`）：建合并请求结果自动写入 `task.json` 的结构化 `mr` 字段（支持从 URL 回填编号）；
- 主控兜底路由与自配置回执（PR `#425`，`app/proto_handlers.py`）：`bot.chat.send` 指向无主负责人的空项目时平滑兜底路由至主控（`routedVia:"coordinator_fallback"`）；`bot.message.final` 支持脱敏透传对话自配置回执 `appliedOps` 与 `uiPrompt`；`proto_board.py` 登记进 `scripts/scaffold_manifest.py`。

### 升级说明
升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.11.0] - 2026-12-27

这一版把内部任务审计（`tasks.py handback`、`events.jsonl`、`/task`、`/task info`、收件箱）与对人通信面解耦：webhook 发起的自动化任务正常 `done` 默认静默、定时任务与其他非对话交付发 1–2 行精简服务回执、失败/中断永不跳过；并补齐 Wave 1 底层数据与通道解耦（系统起源判定、信箱隔离、显式直达与防伪校验）。升级不用等任务跑完，没有人工步骤。

### 新增
- 审计与对人通信解耦（PR `#421`，`app/bridge_relay.py`、`app/bridge_commands.py`、`tests/test_audit_channel.py`）：新增 `audit_summary` / `_extract_mr_url` / `_actionable_note` / `brief_receipt` / `human_event_action` 并接入 `member_say` 与 `task_relay`；`bridge_commands.py` 补齐 `delivery_detail_lines(t, full=...)` 使 `/task info` 返回全文且对 failed/lost 对话轮展示审计详情；webhook 触发自动化任务 `done` 默认对主人私聊静默（`decisions.jsonl` 记 `系统任务静默`、抄送记静默注、`/task <编号>` 查摘要、`/task info <编号>` 查未截断全文），显式 `tasks.py send`/`ask` 原样送达，失败/中断发 1–3 行精简告警；定时任务（`schedule`）不静默（直接投递完成发 1–2 行精简回执，下级定时汇报进空闲负责人收件箱照旧唤醒负责人对话轮原样汇报）；人工异步交付（`chat=False`）与被 webhook 唤醒的人工任务已显式 `send --kind 完成` 不重复补发，未显式回报或主控未接管（含 `bridge_watch.py` `not RELAY_ON` 路径）统一发 1–2 行精简回执 并附 `任务回报 · 详情：/task <编号>`（有 MR 时带合并请求链接），下级交直属上级成员收件箱保留完整审计；
- 显式直达与防伪（PR `#420`，`app/delivery.py`、`app/tasks_run.py`、`app/bridge_routing.py`、`app/tasks_tree_ops.py`）：新增显式直达 `via="direct_send"` + `from.turn` + `_mac_ok` 防伪校验与 `has_explicit_direct`，对话轮剥离 `handover_note` 并在拉收件箱前清除 `ext_owner_turn`，`tasks_run.py` 保留 `verify` 字段；
- 精简回执/系统静默双语键（PR `#420`，`app/i18n.py`、`app/texts/core_tasks.json`）。

### 变更
- 底层数据与通道解耦（PR `#420`，`app/tasks_tree_ops.py`、`app/members_mailbox.py`）：拆分 `is_system_origin`（webhook/定时等自动化起源）与 `is_system_task`（含被 webhook 唤醒的人工任务临时降权）；`members_mailbox.py` 30 分钟复用隔离改按 `is_system_origin` 判定并锁显式 `task=Y`、放行下级留言；
- 未知版本提示（PR `#419`，`app/agent_updates.py`、`app/texts/core_agents.json`）：`/agents drill` 与 `/agents issue` 未知版本改用双语「版本未知 / version unknown」（不再显示裸 `?`）；
- `site/js/app.js` `videoRecovered()` 在减少动效开启时恢复 `ui.still` 暂停提示并解除播放/字幕按钮禁用（PR `#419`）。

### 修复
- 6.10.1 巡园尾账（PR `#419`）：补齐 `docs/guide.md` 6.10.1 记录与 `features/{README,ctl-tooling}.md` 终态描述；
- 同步 6 份 `app/docs-agent/` 中英文参考、`docs/{,en/}architecture.md` 与 4 份功能地图新口径，并在 `tests/test_members.py` 的 `DocsTest` 补齐 `tasks.py send --to/--kind` i18n 词表防回退测试（PR `#422`）。

### 升级说明
升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。老实例升级后：webhook 自动任务正常完成改为默认静默、人工异步未显式汇报改为 1–2 行精简回执，`/task info <编号>` 可查全文。

## [6.10.1] - 2026-12-25

这一版紧急修复成员对话轮（`chat=True`）完整回复被交回摘要覆盖吞掉、误贴代码交付结论头与服务注附虚拟分支三处线上交互问题；升级不用等任务跑完，没有人工步骤。

### 修复
- 对话轮免强制 `handback`、不吞实质答复且不误套交付外壳（PR `#417`，`app/tasks_run.py`、`app/tasks_team.py`、`app/texts/core_tasks.json`、`app/docs-agent/项目负责人参考.md`、`app/docs-agent/en/项目负责人参考.md`、`.agents/skills/verify-yonty-bot/features/talk.md`、`tests/test_handback.py`）：对话轮（`is_chat_task`）不再注入交付验证命令提示、不触发 `hb_nudge` 退回、不贴「结论：没定验证命令，服务没复核」、不拉空克隆分支；`handback_text` 对 `done` 的对话轮改按整段去重（去 `[收到 iN]`/`[ack iN]` 标记与空白后，非整段重复一律答复在前、摘要在后，短答复即使字样巧合出现在摘要中也不被误吞，且不误贴「未经服务复跑」），非对话交付轮若最后回复写了长报告（≥80 字且长于交回摘要）同样保留不丢弃，短回执与 `ask`/`blocked`/`failed` 行为保持不变；
- 纯对话轮的服务注隐藏虚拟分支名（PR `#417`，`app/bridge_relay.py`）：`member_say` 仅对非对话轮任务附加 `，分支 ...`，纯对话轮不再展示空虚拟分支，对话轮代收下级真实交付任务时仍保留下级分支；
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.10.0] - 2026-12-24

这一版新增零构建的双语 GitHub Pages 官网和交互文档中心（`https://dwdestiny.github.io/yonty-bot/`）：英文首页、简体中文首页和覆盖 `docs/en/` 全部 14 篇英文指南的文档中心，暖光橡木 S1 极简工作室视觉，1080p 60fps 演示短片配中英双语字幕，由钉 40 位 commit SHA 的 `pages.yml` 自动部署。只加官网、部署流和它的静态回归测试，不改运行代码。升级不用等任务跑完，没有人工步骤。

### 新增
- 零构建双语官网三页（PR `#409`、`#410`、`#414`，`site/index.html`、`site/zh/index.html`、`site/docs/index.html`、`site/css/tokens.css`、`site/css/base.css`、`site/css/docs.css`、`site/css/sections-top.css`、`site/css/sections-bottom.css`、`site/js/data.js`、`site/js/app.js`）：不用 ES 模块和构建步骤，相对路径在 `file://` 和 GitHub Pages 子路径下表现一致；浅色与 `data-theme="dark"` 深色主题、移动抽屉、一键复制，双档对话（Dual-Gear）和验证闸（Verify-Gate，含 `no-verify`/`blocked` 边界态）交互、5 家智能体卡片、YCP v1 协议抽屉、Quickstart 标签和 FAQ 折叠；文档中心按分类筛选加关键词搜索，`bot.*` 方法表和支持矩阵表在窄屏自动卡片化；英文页不含中日韩文字，色值全部取自 `tokens.css` 变量；
- 演示短片、素材和搜索索引（`site/assets/`、`site/sitemap.xml`、`site/robots.txt`、`site/AGENTS.md`）：14 秒 `1920×1080` 60fps 的 `walkthrough.mp4`（H.264）、`walkthrough.webm`（VP9）与海报，中英 WebVTT 字幕，章节跳转；场景画板、站点图标和社交预览图，来源和许可见 `site/assets/SOURCES.tsv`；两个首页带 `SoftwareApplication` 与 `FAQPage` JSON-LD，三页都有 `canonical` 和 `hreflang`；
- GitHub Pages 部署流（PR `#414`，`.github/workflows/pages.yml`）：把 `site/` 自动部署到 GitHub Pages，全部 Actions 钉 40 位 commit SHA，权限只给 `contents: read`、`pages: write`、`id-token: write`；测试门禁仍只有 `ci.yml`，`pages.yml` 不跑测试；
- 官网静态回归测试（`tests/test_site_static.py`、`scripts/ci/test-durations.txt`）：8 条纯标准库测试进 CI，三页缺一即红；另查资源路径、章节秒数、14 篇指南全覆盖、零硬编码色值、SEO 与 JSON-LD、素材 SHA-256 与许可口径、隐私红线；
- 官网入口和目录地图（PR `#414`，`README.md`、`README.zh-CN.md`、`README.en.md`、`AGENTS.md`、`docs/ci.md`、`.agents/skills/ci-yonty-bot/SKILL.md`）：三份 README 顶部加官网和在线文档中心徽章；根 `AGENTS.md` 目录地图补 `site/` 和 `pages.yml`，写明两份工作流各管什么。

### 修复
- 窄屏下长命令撑宽页面（`a8d3ac2`，`site/css/sections-top.css`、`site/css/sections-bottom.css`、`site/css/docs.css`）：窄屏断点的单列网格统一用 `minmax(0, 1fr)`，代码框和网格子项补 `min-width: 0`，`390px` 下 Quickstart 长命令不再横向溢出；
- `test_site_static` 认不出中文页的语言键（`b5974fd`，`tests/test_site_static.py`）：校对章节秒数时把 `zh-CN` 归一到 `site/js/data.js` 的 `zh` 键；
- 官网终审的视觉和无障碍问题（`0b512f2`，`site/index.html`、`site/zh/index.html`、`site/css/tokens.css`、`site/css/sections-top.css`、`site/css/sections-bottom.css`、`site/js/app.js`）：演示短片默认关闭原生字幕，只留一键开关的单轨字幕，新增字幕遮罩令牌；协议目录右卡展开时锁定收起态高度，不再回缩跳动；标题换行不留孤词；补齐英文页引擎面板的 `aria-label`、`aria-controls`；
- `pages.yml` 的上传步骤被钉 SHA 策略拒绝（`8155a5a`，`.github/workflows/pages.yml`）：`upload-pages-artifact` 升到 v5.0.1，内嵌的 `upload-artifact` 也钉了 40 位 SHA；
- 更正 6.9.2 节三条修复的文件清单（PR `#407`，`CHANGELOG.md`）；
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.9.2] - 2026-12-24

这一版紧急修复三处线上可用性阻断：`agy` 全传输跨工作树复用旧会话导致后续自动/续跑任务全工具被拦截、直达/`/talk` 与交接把新指令静默塞进旧停工（`held`）任务、以及 `tasks.py fetch` 落盘的只读 `_ext/` 目录在换人交接或清理工作树时删除失败导致 `already exists`。升级不用等任务跑完，没有人工步骤。

### 修复
- `agy` 跨工作树禁止复用旧会话，覆盖全部传输模式（PR `#405`，`app/tasks_team.py`、`app/texts/core_agents.json`、`.agents/skills/verify-yonty-bot/features/members.md`）：`sibling_fork` 对 `agy` 任意传输（同时覆盖 `stream-json` 与 `acp`）在换工作树时不再沿用兄弟任务旧会话，消除后续/自动任务所有工具调用被 `agy_cwd_mismatch` 拦截的问题；同工作树续跑与会话残留检测保持不变，保留 `acp` 路径既有提示口径。
- 跳过已停工（`held`）任务的隐式路由，对显式指向返回复工提示（PR `#404`，`app/bridge_commands.py`、`app/bridge_routing.py`、`app/members_mailbox.py`、`app/tasks_team_ops.py`、`app/texts/core_members.json`、`.agents/skills/verify-yonty-bot/features/talk.md`）：`/talk`、成员直达、主负责人 `handoff`（含 `--need` 与需求根挂载）、收件箱兜底及待决检查自动跳过 `held=True` 停工任务，不再把新指令静默吞进旧停工任务；对显式指定（`prefer`、`task_follow`、`answer`）停工任务的调用返回带 `/resume <短名#N>` 的明确提示而不篡改任务状态。
- 只读目录删除前经 `O_NOFOLLOW` 目录句柄恢复写位并校验解箱删除结果（PR `#404`，`app/wfpath.py`、`app/tasks_sandbox.py`、`app/texts/core_tasks.json`、`.agents/skills/verify-yonty-bot/features/fetchrepo.md`）：`wfpath.remove_tree_at` 递归删除前通过 `O_DIRECTORY | O_NOFOLLOW` 句柄调用 `os.fchmod` 恢复只读子目录（如 `tasks.py fetch` 落盘的 `0555` `_ext/<repo>`）写位，防止删除静默残留；`agent_unbox` 检查 `fsio.rmdir_tree_under` 返回值并在删除失败时立即中止，消除超时换人交接与工作树清理报 `already exists`。
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.9.1] - 2026-12-23

这一版新增云效（Codeup）按域代理 `platforms.codeup.proxy`（同时覆盖 OpenAPI 与 `tasks.py fetch` 宿主机 git 拉码），修复带范围任务在群聊/同事私聊泄露其他智能体私密目录提醒、PTY 下 `git` 挂等凭据、协议模块拆分与 EOF 排空、以及 6.9.0 试跑与全量验证发现的边界问题。升级不用等任务跑完，没有人工步骤。

### 新增
- 云效（Codeup）按域代理 `platforms.codeup.proxy`（`#389`，PR `#401`、`#402`，`app/platforms/codeup.py`、`app/platforms/base.py`、`app/tasks_box.py`、`app/texts/core_ops.json`、`docs/config.md`、`app/config.example.json`）：纯 Python 标准库实现 `http://`、`socks5://`、`socks5h://`（明确拒绝不完整的 `https://` 代理写法），覆盖 OpenAPI（`tasks.py mr` 与 `mr_refs`）及 `tasks.py fetch` 精确匹配 `https://codeup.aliyun.com` 的网络 `clone`/`fetch`（经 `GIT_CONFIG_COUNT` 注入 `http.https://codeup.aliyun.com/.proxy`，不影响其他域名与 IM）；新增 4 个 `proxy_*` 专用 `LOOKUP_WHY` 原因码与中英双语脱敏诊断（不回显代理地址、密码与令牌，不误标“Codeup 原话”或令牌失效）。

### 修复
- 抑制非当前智能体私密目录提醒与群聊/同事私聊泄露（`#387`，PR `#401`，`app/tasks_box.py`、`app/members_perms.py`）：带范围任务搭箱时不再将宿主 PATH 中其他智能体 CLI（如 `devin`）的私密目录提醒作为 `progress` 广播，仅记决策日志；对当前智能体提醒统一按 `origin_place` 判别来源（含定时任务与子任务），群聊与同事私聊一律压掉 `progress`，仅主人私聊保留一次去重提醒；成员退场 `revoke_scopes` 跳过磁盘上本就不存在的 `scope-forced.json`。
- 补齐 `GIT_ENV_PIN["GIT_TERMINAL_PROMPT"] = "0"`（PR `#401`，`app/tasks_mcp.py`）：防止宿主机任务环境与沙箱内 PTY 下 `git ls-remote` / `fetch` / `push` 访问需凭据 HTTPS 远端时死等 `/dev/tty` 直至心跳超时。
- 开放控制协议与渠道层收口（PR `#400`，`app/proto_handlers.py` → `app/proto_channels.py`、`app/proto_wire.py`、`app/channels/proto_app.py`、`app/bridge_watch.py`、`scripts/proto_proxy.py`、`scripts/scaffold_manifest.py`）：拆出渠道方法层；`AppChannel._next_seq` 改用条件变量消除并发字典竞争且 `send:/user:` 持久键独立单调不淘汰；`ClientSession._read_loop` 在 EOF 前先等待在途请求回帧排空，修复 `--standalone < 请求.jsonl` 普通文件 stdin 丢帧；严格拒绝 `NaN`/`Infinity` 并统一 `1.x` 版本提示；`_proto_member_sync` 增加重入保护，`_proto_task_sync` 去除多余全局锁。
- 启动竞态、断管异常与权限/拦截边界修复（PR `#400`、`#402`，`app/bridge.py`、`app/bridge_marks.py`、`app/perms.py`、`app/tasks_lifecycle.py`、`app/agents_discover.py`、`tests/test_agent_updates.py`）：提前 `ident_start()` 占位防止双开竞态、`ident_serve` 捕获客户端早断 `BrokenPipeError`/`ConnectionResetError`、`/perms revoke` 不存在成员改走官方入口给出清晰提示、负责人在活跃对话轮派子任务抄主人原话直接拒收、按规范包名与通用入口脚本（如 `cli.js`）收紧禁用名单防任意软链绕过且零误拦、修复 ARM64 测试平台断言，并同步修正 4 份功能地图的 6.9.0/6.9.1 实测口径。
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.9.0] - 2026-12-23

这一版新增开放控制协议 `yonty-bot proto`（YCP v1 `bot.*` 能力域）与原生 `app` 渠道，支持外部桌面/Web/IDE 客户端安全接入运行中实例或按需独立启动；同时提供本机 CLI 策略护栏（`YCP_BLOCKED_HARNESSES` / `agents.blocked`）与显式开启的主人私聊会话记录只读开关（`owner_read_transcripts`）。升级不用等任务跑完，没有人工步骤。

### 新增
- `yonty-bot proto` 双模代理与纯标准库参考客户端（PR `#390`，`scripts/proto_proxy.py`、`scripts/cli.py`、`scripts/proto_client_example.py`）：Attach / `--standalone` 双模接入、`fd 1` 隔离、Attach 断连不停服、`ident.sock` 防双开、<=80 行参考客户端支持 `--socket`/`--cmd`（含 SSH 透传）并自动脱敏；
- YCP v1 传输与无损切流事件中枢、常驻 `state/proto.sock`（`0600`、`SO_PEERCRED`/`LOCAL_PEERCRED`、最多 32 并发客户端、长路径兼容）与 11 个 `bot.*` 方法 / 8 类事件（PR `#390`、`#393`、`#394`、`#395`、`#397`、`#398`）：`ycp/ready` → `initialize` → `ycp/subscribe` → `bot.snapshot` 无损切流与背压合并（`bot.message.delta` 同轮合并、超载推 `ycp.stream.resync_required`）、`clientMsgId` 幂等与白名单 `externalRef`、`bot.chat.history` 单调 `hid` 分页与 4 MiB 自动压缩、`bot.approvals.decide` 与飞书/企微卡片及斜杠命令共用 `perm_decide_structured` 双通道同步且零 `nonce` 泄露、`bot.channels.configure` 走 `psecrets` 零回显与失败原子回滚、任务巡检与出站回复同步广播 `bot.task.progress` / `bot.member.updated` / `bot.message.final` / `bot.channel.status_changed`；
- 原生 `app` 渠道（PR `#391`，`app/channels/proto_app.py`、`scripts/scaffold.py`）：默认关闭、`stream_reply` 默认 `true`，支持流式 `append`/`replace` 与 6.8.0 静默/撤稿规则，无客户端在线时失败关闭返回 `False` / `{"how":"failed"}` 并告警；纯 `app` 实例免 IM 凭据由 `scaffold.py` 生成；
- 本机 CLI 策略护栏（PR `#392`、`#393`）：`YCP_BLOCKED_HARNESSES`、`agents.blocked` 与兼容别名 `tasks.agents.blocked`（含软链自身文件名与 `realpath`）全链路前置短路，被禁 CLI 零探测、零起子进程、不读登录目录，`bot.agents.discover` 标 `policy_blocked`，`bot.chat.send` 回 `-32004 POLICY_BLOCKED`（`exitCode: 126`）；
- 双语协议文档与功能地图（PR `#396`）：新增 `docs/proto.md`、`docs/en/proto.md` 与 `.agents/skills/verify-yonty-bot/features/proto.md`，同步 `app/config.example.json`、`docs/config.md`、`docs/architecture.md`、`docs/README.md` 与 `app/AGENTS.md`。

### 变更与修复
- 显式失败关闭的主人私聊会话记录只读开关（PR `#388`）：新增 `config.json` 顶层 `owner_read_transcripts`（默认 `false`，严格只认布尔 `true`），仅主人私聊主控只读查阅本机 `agy`/`claude` 会话记录，其余身份/场景、凭据与写操作继续拦截；
- 发版前并发与边界收口（PR `#398`）：修复 `ProtoServer` `MAX_CLIENTS` 占位竞态与停服空会话防护、`EventHub` 外部退订后 `_pump` 退出防忙等、`_on_channel_history` 渠道名一致性、`_EXT_REFS` 加锁读取、`AppChannel._next_seq` 原子递增、非有限数值与 `allow_nan=False` 拦截，以及 `bot.channels.configure` `OSError` 隐藏宿主机路径；
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.8.1] - 2026-12-21

这一版放行经校验的仓库 Agent Skills 并强化防篡改守卫，支持显式禁用内置 `claude` 与失败交接说明，修正 `handoff` 挂已有需求根与 `--need` 误指节点的行为，并补齐仓库级 CI 技能与相对软链。升级不用等任务跑完，没有人工步骤。

### 变更
- 放行经校验的仓库 Agent Skills 并强化防篡改守卫（PR #383，`app/agents_agy_core.py`、`app/agents_agy_cls.py`）：任务工作树（不含 `chat-ws` 和零工具工作区）现放行合法 `.agents/skills/<name>/SKILL.md` 与 `.agent/skills/<name>/SKILL.md`，以及指向工作树真实非软链技能目录的相对软链，将其内容与软链目标全部纳入 `agy-agents.json` manifest 与 `YB_AGY_CONFIG_SHA256`（跨轮及 ACP 轮内任何篡改立即拦截）；禁止名（`hooks.json`/`plugin.json`/`mcp_config.json`/`rules.json`/`skills.json`/`hooks`/`rules`/`plugins` 等）、`_agents`/`_agent`、松散文件、绝对/仓外/断链/循环软链及 `chat-ws`/零工具工作区继续严格拒收；`.git/info/exclude` 收窄为精确 `/.agents/hooks.json` 与 `/.agents/rules/yonty-bot.md`。
- 支持显式禁用内置 `claude` 与失败交接说明（`app/agents_avail.py`、`app/tasks_run.py`、`app/texts/core_tasks.json`）：`config.json` 中 `"claude": false`（以及配置语法错）在内置特判之前生效，避免被显式禁用的内置 `claude` 在交接或默认选型时仍被选中；经历跨智能体交接后仍以失败收场的任务在失败事件与主人直达回报附带一行交接轨迹与原因说明（`done`/`question` 及未交接任务不变）。
- `handoff` 挂已有需求根自动继承标题、`--need` 误指节点改走主控内部重写（`app/members_mailbox.py`、`app/bridge_routing.py`）：挂到已有带标题需求根且未显式给 `--title` 时自动继承根标题，避免产出空白标题卡片；`--need` 误指工作节点或无效编号改经内部重写提示附所属需求根编号，不再把“不是需求根”泄露到面向主人的回复，运行态真实失败（成员不在岗、无主负责人、群越权引私聊根）照旧对主人可见。
- 补齐仓库级 CI 技能与相对软链（`.agents/skills/ci-yonty-bot/SKILL.md`、`.claude/skills/ci-yonty-bot`、`.agent/skills/ci-yonty-bot`、`AGENTS.md`）。
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.8.0] - 2026-12-21

这一版把对人发话和对服务办事两条通道分开：新增显式 `tasks.py reply` 通道与轮次边界治理，内部机轮和任务回报轮默认静默，并同步双语守则、主控说明、架构文档与功能地图。升级不用等任务跑完，没有人工步骤。

### 变更
- 显式对人发话通道与轮次边界治理（PR #379 `reply68-box`）：新增主代理独占的显式 `tasks.py reply`（`--text` 单行 / 标准输入多行）对人发话通道，与现有 `tasks.py <op>` 对服务指令正交分离；真人对话轮硬禁 `tasks.py quiet`（已交 `reply` 同拒），空回复提示改为引导 `tasks.py reply`，消除模型把自由文本与服务静音指令混为一谈导致的吞回复与假回执。收尾按 `显式 reply > 让路 > 交互自由文本 > 显式机轮默认静默 > quiet` 裁决；显式 `reply` 锁定最终正文并自动静音后续尾音，静音轮全程不推流式卡片（含 flush 和空推）；多步流式新增显著短尾不顶掉已推长文保护（已推 ≥80 字后，不到 40 字且不足峰值四分之一的短尾不覆盖，对齐 `app/bridge_turns.py` 与 `docs/architecture.md`），并把线程局部流句柄清理由 `try/finally` 收口防取消后串流。
- 内部机轮默认静默与逐轮提示同步（PR #380 `reply68-turns`）：内部投递轮（`_delivery_turn` 对无 `im`/`src_im` 轮次）与任务回报轮（`task_relay`）全面切为 `explicit_only=True` 默认静默，移除回报轮中途 `more()` 自由文本旁路，保留 `done`/`failed`/`lost` 必达事件的 `task_event_text` 兜底，`task_say` 经 `team.visible()` 过滤防止 `[不回]` 外泄；重写四段逐轮提示与 `relay_prompt` 及对应 6 条英文翻译，不再要求“回复留空”；补齐中文实例路径下 `TASKS_CMD` 与内部机轮端到端回归测试（`tests/test_reply_channel.py` 等）。
- 双语守则、主控说明、架构文档与功能地图同步（PR #381 `reply68-docs`）：同步更新中英 `app/rules/base.md` 并重渲染 6 份渲染快照（英文守则净减 35 字符，8428 → 8393，满足提示大小棘轮），更新中英主控手册、`docs/tasks.md`、中英 `docs/architecture.md`“显式发话（6.8.0）”契约说明，并在 `features/ctrl-chat.md` 补齐对应验收点。
- 升级说明：升级不用等任务跑完，没有人工步骤（`UPGRADE.json` 的 `wait_below` 保持 `5.4.0` 不变）。

## [6.7.0] - 2026-12-20

这一版把六个超大热点文件原生扁平拆分，并让内置护栏走全链路进程内字节码缓存，同时修正热升级软链顺序。升级不用等任务跑完，没有人工步骤。

### 变更
- 六大超大热点原生扁平拆分（全部单文件 `<= 600` 行、0 循环依赖、对外接口与静态棘轮基线零回归）：`scripts/setup.py`（1,933 行 → 6 文件，最大 513 行，PR #371）、`app/hooks/scope_guard.py`（3,723 行 → 9 文件，最大 561 行，PR #371）、`app/wfpath.py`（3,510 行 → 9 文件，最大 582 行，PR #373）、`app/agents.py`（4,584 行 → 12 文件，最大 590 行，PR #375）、`app/members.py`（4,099 行 → 11 文件，最大 481 行，PR #376）、`app/tasks.py`（5,267 行 → 门面 + 12 新部件，最大 584 行，PR #377；既有 7 个 `tasks_*.py` 不动）。
- 全链路进程内字节码缓存：`sys._yb_load_code` 贯通 `agent_hook.py`、`scope_guard`、`wfpath`、`agents`、`members`、`tasks` 部件加载；实测内置护栏热执行从 ~301.7ms 降至 ~4.82ms（提速 ~62.6×），7 天 11,417 条真实调用重放 0 新增拦截。
- 热升级软链安全顺序修复与日常打磨：`scripts/scaffold.py` 先建 `CODE` 顶层软链再原子切换 `current`（PR #371）；`/task clean` 未开工缺 worktree 给出友好提示、`scripts/cli.py doctor/version --help` 退出 0、`docs/boundary.md` 路径同步（PR #372）。
- 升级说明：升级不用等任务跑完，没有人工步骤。

## [6.6.0] - 2026-12-20

这一版集中降低上手门槛、补齐对外文档：30 秒零配置本机交互试玩，一行安装脚本、标准打包、统一 `yonty-bot` CLI 与仓库外挂载的 Docker/Compose 部署，英文优先双语开源首页、6.x 新架构图与流式动画、FAQ/对比和英文核心文档。升级不用等任务跑完，没有人工步骤。

### 新增
- 30 秒零配置本机交互试玩（PR #367）：新增 `scripts/demo.py`，建临时实例并用假 IM 和确定性智能体桩驱动真实路由、审批闸门、任务记录和复跑验证；中英双语四场景完整闭环（日常对话与战斗脸、派活后复跑验证失败自动返工并 PASS、同事审批闸门、`/status` 与 `/tasks`），支持 `--auto --fast` 非交互输出结构化摘要。零外部依赖，退出自动清理，不读写用户家目录或真实实例，不联网、不需要 API Key 或 IM 凭据。
- 一键安装、标准打包、统一 CLI 与容器部署（PR #368）：新增 `install.sh`（检查 Python `>= 3.9`、git、可选 Node.js 与编程智能体 CLI，克隆/更新仓库后进入上手向导或 `--demo` 直接演示，`--dry-run` 只检查不写盘）；新增 `pyproject.toml` 标准打包（动态读取 `VERSION`，打包 `app/` 与 `scripts/` 并含 `app/` 全部运行时资源）；新增 `yonty-bot` CLI（`version`/`demo`/`doctor`/`setup`/`help`，`doctor --lang en|zh` 只读体检且不泄露家目录或凭据）；新增仓库外挂载的 `docker/Dockerfile`、`docker/docker-compose.yml` 与 `.dockerignore`（镜像默认跑安全演示，生产按宿主机生成的实例挂载运行）。
- 英文优先双语开源首页与文档体系（PR #369）：`README.md` 改为英文优先首页，新增 `README.zh-CN.md` 中文首页，`README.en.md` 保留为旧英文链接兼容页；更新 8 张 6.x 新架构 WebP 图与 2 个 13 关键帧流式动画 GIF；新增 `CITATION.cff`、`docs/faq.md`、`docs/comparison.md` 与 `docs/en/{architecture,tasks,boundary,faq,comparison}.md`；把 `1.x–4.x` 变更日志归档到 `docs/archive/CHANGELOG-1x-4x.md`。

## [6.5.0] - 2026-12-20

这一版集中给回复链路提速：主人私聊的 `agy` ACP 接入常驻进程复用，内置护栏改为进程内缓存执行，飞书共享网关按流并发并低延迟推流，企微接入真实流式分片回复。升级不用等任务跑完，没有人工步骤。

### 新增
- 主人私聊 `agy` ACP 常驻进程复用（PR #364 `perf65-keep`）：`agy-acp` 新增 `--keepalive` 多轮循环与每轮状态/配置复查，`bridge_keep` 扩展支持 `cwd`/`term_first`/`extra_sig`/`feed` 与按程序禁用期；主人私聊 `agy` ACP 连续对话复用同一常驻进程（`reuse=1`），消除每轮冷起握手与 `initialize` 开销。`/new`、`/model`、超时、异常与工作区篡改即时收掉旧进程，跨会话（群聊或只读 `/status`、`/model`）绝不误关主人粘性私聊的常驻进程；`chat_keepalive_min: 0` 时回落一次性冷起续接。
- 企微真实流式分片回复（PR #363 `perf65-wecom`）：`wecom_gateway.mjs` 与 `app/channels/wecom.py` 接入 `stream_reply` 真流式分片推送（默认开启，可经 `channels.wecom.stream_reply: false` 退回一次性回复），超 6 分钟流式会话过期（846608）自动补推最终全文至原会话不丢字。
- 飞书共享网关恢复通知：主应用 `ws_ready` 后异步线程发送一次“飞书共享网关已恢复”私聊（发送成功再清记事，避免读线程自死锁）。

### 变更
- 内置护栏统一进程内缓存执行（PR #363 `perf65-hook`）：`app/hooks/agent_hook.py` 对全部内置白名单护栏脚本采用 stat 缓存 `compile()` + 干净命名空间 `exec()`，提供 `run_inproc(..., lock=None)` 入口与 `YB_HOOK_INPROC=0` 强制子进程回退开关；实测整条护栏链从 ~281ms 降至 ~6.9ms（提速 ~41×），7 天 11,418 条真实调用重放 0 新增拦截。`device_guard.py` 改为 `sys.exit(2)` 且非主线程跳过 `SIGALRM`、主线程恢复外层定时。
- 飞书并发按流网关与低延迟推流（PR #363 `perf65-feishu`）：`feishu_gateway` 按 `stream_id` 串行、跨命令并发（慢 `stream_push` 不阻塞其他命令），私聊 `history` 支持 `since_ids`/`since_ts` 内存连续性判断；首块文本合并进 `stream_start` 一次开卡（省 1 次开卡 RTT）、增量改为单后台线程最新优先合并推送；`sender_name` 优先经网关 `contact_get` 获取（失败无损回落 `lark-cli`）。
- 非 Claude 主控 `/status` 改为温和正面的“会话整理：{label} 由引擎自动管理上下文，定时压缩会自动跳过，无需手动压缩。”
- 同步验收口径（PR #361 / #362）：冷起 `agy` ACP 验收夹具按既有惯例显式关闭常驻以继续检验冷起 `session/resume` 与逐轮模式。

### 修复
- 修复真实 `agy acp` 留下僵尸子进程导致主人私聊常驻进程被误判有残留而每轮关闭的问题（PR #365 `trial650-fix`，a138e30c）：`app/bridge_keep.py` 的 `_under()` 过滤已退出僵尸/死亡子进程（`Z`/`X` 状态），不再把遗留的已退出子进程当成仍在运行的残留；真机验证连续轮次 `reuse=1`、`init=0ms`。

## [6.4.0] - 2026-12-19

这一版集中做安全纵深加固、主控人格与文案整理：五家智能体的护栏和任务内权限全面收紧，损坏配置一律失败关闭；主控有了专属角色提示词，傲娇风格升级为日常与战斗脸双档，并新增可控的日常互动文案层；中英文词表拆成多份按主题的文件，启动更快。升级不用等任务跑完，没有人工步骤。

### 新增
- 主控专属角色提示词：在实例的 `prompts/角色/主控.md` 写下常驻要求后，主控聊天、旁听、零工具判断、规则文件大小核对和常驻进程换新都会带上它；不写这份文件时和以前完全一样。
- 守则支持单行 `<!-- voice-anchor: ... -->`：写了会自动置顶到准则之后、总览和硬规则之前，开头先立住人设基调。
- 风格化日常互动文案层：仅非默认风格且模板可用时启用（内置仅 `tsundere`），默认风格与缺省回执保持原样；`/new`、`/cancel` 的白名单日常回应会轮换使用中英文模板池，可用实例里的 `prompts/voice-copy.json` 覆盖；坏 JSON 或读不了记日志并回退内置模板，内置模板不可用再回退默认文案；不碰安全、审批、报错等关键回执。
- 老实例升级自动补齐缺失的 `MultiEdit` 隐私钩子匹配和新的按主题词表目录，不用手工拷文件。

### 变更
- 中英文傲娇守则升级为双档：日常轻度傲娇护短，遇到故障、报错、权限审批、边界拒绝或对方明确着急时自动切“战斗脸”，收起玩笑，事实和下一步逐字准确；不再绑定某一家模型。
- 内置中英文词表从大文件拆成多份按主题的 JSON 文件（拆分核心 8 文件 `core_*.json` + `voice_styles.json`），载入时合并、键重复仍报错；启动不再在导入期全量校验，合并后的 `TEXT` 共 2243 个键（核心 8 文件与旧版逐键一致，`voice_styles.json` 新增 18 键）。
- 任务内 `tasks.py tree`、`tasks.py need` 的读写按当前本机可信身份和可见性收紧，不再允许无参 `need` 借环境变量绕路；`tasks.py cleanup` 的权限核对跟着后台任务子进程走，主人和同事在群聊里的正常清理由照旧。
- 外部事件唤醒任务时只在当次运行压掉主人身份，不再改写任务记录的发起人归属；定时任务只带 shell、没写读范围时自动把项目仓库补成读边界；沙箱遮罩任务目录下全部 `.lock` 文件。
- 任务投递签名等所有字段（含回复编号）定稿后再签，只在送达、已答、丢弃等终态记入防重放，等待主人回复期间的合法签名不再误失效。
- 企业微信主人私聊附件跨区移动失败时改为重试删源文件，删不掉就失败关闭；飞书共享网关动态密钥只留最近 64 条，初始应用密钥永不淘汰。
- 脱敏规则支持 `glpat-` 令牌里的下划线；英文实例的 `/stop`、`/resume` 空候选文案改成自然英文；渠道名硬编码上限从 40 收到 26。

### 修复
- 五家智能体适配层补漏：agy 的批量编辑、笔记本编辑、搜索、列目录和自定义工作目录统一受凭据与技能白名单护栏保护，流式判断按钩子决定核验；Devin 补上笔记本读写，并强制用白名单清洗环境变量，清掉 `PATH`、`FCB_*`、`YB_*`、`GIT_EDITOR` 等高危键；ZCode、Pi 的钩子记录分开核验，不再混用。
- 成员任务的命令记录和身份服务在删盘、写盘失败时不再静默吞掉，会记日志；身份服务把探针透传到底、在锁外写盘，每个请求的状态互不串。
- 长命令和日常开发脚本不再被误拦：`chat-ws/` 下的普通写入、`git push -u origin HEAD`、`git ls-files | xargs wc -l` 和纯字面量的 `echo/printf | bash` 照常放行。

### 安全
- 外部事件入口按整条请求的总截止时间限制收头和读正文，防慢速滴流；中和外部内容里的边界分隔符；没有验签实现的平台一律回 401 `rejected`，不再回退到别的签名验法。
- 投递签名改为恒定时间比对，只在终态防重放；企业微信、飞书网关、沙箱锁文件和定时任务读边界同时收紧；脱敏不漏 `glpat-` 下划线令牌。
- 四大护栏和配置读取在配置损坏、不是对象或输入异常时一律失败关闭；钩子日志改单行 JSON，防控制字符注入；隐私钩子补上 `MultiEdit` 匹配。
- 命令解析递归拆开 shell 包装、变量和命令替换命令头、进程替换、shell 函数、续行折叠、内联解释器和 `| xargs` 动态命令头，认不清时统一失败关闭；钩子已知可绕过写法从 79 处降到 11 处。
- 统一 `xargs`（含 GNU 长选项前缀缩写、非管道输入、变量壳与内联解释器）及 Bash ANSI-C 引号 `$'…'` 的护栏词法归一（#359）。

## [6.3.0] - 2026-12-19

这一版集中修三处：智能体更新、演练和升级后自测里“没测成”不再被当成适配失败；停工、复工全部落到单个任务，项目不再能整体停，老实例盘上的“项目停工”启动时自动转成对应活跃任务的任务级停工，迁移未完成前不会放行，不会意外放跑原本停工的任务；群聊里转交任务的回执漏写归属或状态会自动补齐，群聊不带编号也能直接看本群可见的任务树。升级不用等任务跑完，没有人工步骤。

### 新增
- 群聊里不带编号调用 `tasks.py tree` 时，直接列出本群当前说话人看得到的任务树（按最近更新排序，最多 20 棵、约 1800 字；没有可见任务时回空状态）；私聊里不带编号仍只回用法。共享群会话不再被动塞未请求的本群看板。
- `/stop`、`/resume` 不带任务编号、写 `全部`/`all` 或项目名时，回用法并列出最多 10 条当前可见候选任务，不再全局停复工。

### 变更
- 项目级停工取消：`/stop`、`/resume` 和 `tasks.py stop/resume --task 短名#N` 只按单个任务编号停/复工；命令仅主人可用，群里只能操作本群可见的任务，严格隔离私聊和他群，不露其他会话的编号、标题或原话。
- 已经结束的任务不能再停或复工，回执会说明已经结束；旧版本留下的停工标记会清掉。
- 老实例的“项目停工”在服务启动时自动转成对应活跃任务的任务级停工（跳过定时任务、需求根和云端运行中的任务），迁移未完成前不会放行这些任务；旧记录保留，支持回退 `6.2.1`，之后再升回 `6.3.0` 会按新时间戳补迁。
- 群聊可见性统一：群里的任务列表、详情、操作、需求树和成员任务读取都先看发起人能不能看、再看任务和所在需求根是否同群；群 A 看不到群 B 和私聊里的任务，私聊里派的活在群里只指回私聊且不显示编号、标题或原话。混合来源的需求根保留原编号，隐藏条目拒绝操作；私聊撞号仍只报件数。
- 撤项目会同步清理残留的旧停工记录，项目合并预览也不再提示项目级停工。

### 修复
- 智能体程序更新自测、`/agents drill` 和升级后自测统一“没测成”口径：账号停用、额度用完、网络或环境缺失等没测成时，不再写成失败、不再算试过、不推 `/agents skip`/`/agents issue`、不算适配失败；只有确认真失败才记为失败并给出跳过或提交议题的选项。混合步骤里真失败优先于没测成；同一版本全部通过时清掉残留的失败记录。
- 群聊里把活交给成员后，如果回复没说清交给谁、同群任务编号或当前状态（如停工中、待批、等待原因），服务会自动补一行“已交给 <成员>（短名#N，状态）”；同分句的问句、否定句和其他任务的提及不会被误当成已经写清，同一轮最多补一次。

## [6.2.1] - 2026-12-18

这一版集中修三处小问题：生成脚本的 `--help`、审批命令带非法参数时的用法回执、独立 clone 交回时的提交钩子提醒；同时补齐成员密钥命令帮助。升级不用等任务跑完，没有人工步骤。

### 修复
- `scripts/scaffold.py --help`（也认 `-h`）现在打印用法并以退出码 0 退出，不触碰实例目录和 `config.json`；不带参数仍按原有错误退出。
- `/approve`、`/reject` 后面无论用空格、Tab、换行还是全角空格分隔，只要参数不合法就当场回用法提示，不再交给主控模型；`/approved` 这类前缀词、合法审批和非主人/群聊权限边界不受影响。
- 独立 clone 交回时的提交钩子提醒改为看主仓库生效的提交钩子配置（含全局和系统 `core.hooksPath` 以及 `.git/hooks/`）：只设全局配置时不再误报成仓库内钩子，仓库外目录只报钩子名、不泄露路径，全局配成 `/dev/null` 时不再误报默认钩子。
- `tasks.py secret` 的帮助补上成员任务内 `tasks.py secret --do list`、`tasks.py secret --do ask` 和 `tasks.py help secret` 的用法。

### 变更
- 功能地图对账改为直接从代码现算权限请求执行器与验证工具 `ctl event --kind` 的选项，相关功能地图和文档同步补齐。

## [6.2.0] - 2026-12-18

这一版加上项目级密钥隔离和定时任务缺读权限主动申请：项目可以单独保存云效等平台的令牌，本机和项目主负责人各有管理入口；带范围成员和定时任务的安全边界进一步收紧，看项目外目录、读实例私密文件或解析不了时一律拦下并给出申请办法；发起人与可见性统一到同一套口径。升级不用等任务跑完，没有人工步骤。

### 新增
- 项目级密钥隔离与本机、项目主负责人管理：项目可以单独保存云效令牌等密钥，`tasks.py secret` 让主人在本机用 `set`/`list`/`remove` 管理（值只走标准输入或权限严格受限的文件，不接受命令行明文参数），项目主负责人在任务里用 `tasks.py secret --do list` 看元信息、用 `--do ask` 申请新密钥或轮换（平台保留名不能申请）。项目密钥文件损坏、权限过宽、属主不符或是软链接时失败关闭，只停坏项目，绝不回退主人主机上的令牌；`/status` 会检查并列出有问题的项目和修复命令，不显示密钥值。项目合并、挪仓库、拆分、撤回、对齐时密钥联动跟着走，冲突改名保留，拆分后新项目从零开始。
- 定时任务缺读权限时会自己申请：独立定时任务读项目外文件被拦、以 `blocked` 交回时，服务替它向主人发一条项目外读权限请求，只有一次允许 `/allow` 和一次拒绝 `/deny`，没有“总是允许”；等批期间后续触发跳过、不重复申请，批准后把新路径写进该定时任务的范围并让这一轮续跑，拒绝或超时不改范围、按失败带原因交回。挂了成员的定时任务走成员加宽审批。
- 独立 clone 交回时提醒主仓库的本地提交钩子：带范围或定时任务在独立 clone 里正常交回且有新提交、主仓库配置了本地提交钩子（`core.hooksPath` 或 `.git/hooks/`）却在 clone 内没有执行时，交回补充一条服务提醒（钩子在仓库外目录时只报钩子名）。

### 变更
- **本次护栏有意收紧**（按 `docs/releasing.md` 第 5 节第 9 条）：带范围成员用 `ls`、`find`、`tree`（含 `--color`、`--hyperlink` 等选项）查看工作树和已批准读范围之外的目录，或命令超长、待判读路径超过上限、解析失败时，现在一律按失败关闭拦下并给出申请命令，不再静默放行。经软链接读实例私密文件与执行型 heredoc 同样拦下，纯文本 heredoc 和箱内 `/tmp` 照旧放行。升级前生产护栏重放核对确认：仅新增拦截带范围成员越界 `ls` 查看项目外目录，无其他意外拦截。
- 发起人与可见性统一口径：主应用和次要飞书应用下的主人身份、“总是允许”的认人、任务查看与操控权、`/tasks` 列表与飞书菜单、同群他人隔离，都走同一套判断。同事发起、由主负责人拆派的子任务，原发起人也能看到并处理；主人专属命令不放宽。

### 修复
- `agy`、`Devin` 定时任务和带范围成员执行 `tasks.py handback`、`tasks.py member`、`tasks.py secret`、`tasks.py docs` 等服务子命令时被误放进沙箱报错；现在这些已放行的纯服务子命令不再进实例挂载沙箱。
- 旧定时任务的范围文件缺少仓库路径时，服务自动补齐。
- 英文实例拒绝或超时自动拒绝项目密钥申请时，回执混入中文；中文实例同一条拒绝原因会写两遍。现在都按实例语言只说一次，英文文档也补齐了。
- 脱敏规则会把 `中文/English` 这类普通中文斜杠一起遮掉；现在边界只看英文字母数字下划线，普通中文、网址和代码不再误伤。

## [6.1.1] - 2026-12-17

这一版补上 agy 的结构化判断和带范围成员的读边界提示：agy 走 stream-json 时能做旁听和独立验收，带范围成员往项目外读文件会在沙箱内外当场得到同一条申请命令。升级不用等任务跑完，没有人工步骤。

### 新增
- agy 走 `stream-json` 时能做旁听判断和独立验收的判断了（`/agents` 的能力表里 `structured_output` 变成有）：零工具单轮带官方的 `--json-schema`，只认它按结构交回的结果。没装 Claude、缺省智能体是 agy 的实例，`/listen on` 不再报“没有支持结构化输出的可用智能体”；agy 只回了一段散文时不插话、散文不进群；老版本 agy 因不认 `--json-schema` 非零报错退出时，回执写明原因、按这一轮没跑成处理。`tasks.agents.agy.transport` 写 `acp` 的实例不变：ACP 没有这个能力，旁听照旧自动关、独立验收照旧“未做”。

### 修复
- 真实 agy 1.5.32 上旁听不插话、独立验收交回空文本：agy 在 `--json-schema` 下用内置、无副作用的 `finish` 提交结果，零工具单轮的钩子把它也拒了，重试几轮后放弃。现在只对带 schema 的 stream-json 零工具单轮放行 `finish`；别的工具照旧拒，复盘、决策这类不带 schema 的轮和 ACP 传输下 `finish` 也照旧拒，模型不对、工作目录不一致时不放。
- 带范围成员用 shell 读项目外的文件，以前只报“没有这个文件”，成员会当成文件不存在而卡住。现在宿主上真存在、不在工作树和已批准读范围里的读路径会当场拦下，话和 Read 被拒同一口径，并给出能照抄的 `tasks.py member --do set --name ... --read ... --why ...` 申请命令（路径含空格、中文、撇号也正确加引号）；只判要读的路径，写入目标、说明文字、提交说明、安全 heredoc、系统目录、工作树和已批准范围不拦，宿主上不存在的路径照旧放行让命令自己报错；凭据和私密路径照旧按原护栏拒，不给申请命令、不透露文件在不在。批准后从新开的一轮起生效（沙箱挂载在开工时建）。靠钩子把 shell 改写进沙箱的家（agy、Devin）不提前按文本整拦，由沙箱强边界和开工提示承接。
- Claude、agy、Devin、Pi、ZCode 五家带范围成员的开工提示里写明项目外路径在箱里看不到或会被读边界护栏拦下、要扩读范围按 `tasks.py member --do set` 申请（`tasks.py grant` 批准后在 `--ttl` 时限内按页代读，不改成员读范围，扩读范围不用它；无范围成员不写）；箱内进程看不到宿主项目外文件时也照样当场拒绝并给申请命令，箱内自己的 `/tmp` 不拦。
- 带范围成员的 shell 读边界最多记 256 条要判的读路径，装了很多 `/tmp` 文件或很多不存在的路径时，名额被占满，真正越界的项目外路径会被静默放行。现在系统目录、凭据、私密路径、已批准读范围、箱内自有 `/tmp` 和宿主上不存在的路径先排除、不占名额，和真正拒的时候用同一份判法。

## [6.1.0] - 2026-12-17

这一版让升级和排障更省心：没发版的更新也看得出升到了哪，服务异常按日期和类型归类（`tasks.py diag --errors`、私聊里的 `/status --errors`），Claude Code 换新版改成几分钟的自检，不再卡在整套测试上。边界也补齐了：读凭据的写法五家同拦，往公开仓库发帖、建合并请求、推提交说明都查私人信息，私聊里派的活不进群，成员权限不够时可以自己申请加宽；升级不用等任务跑完，没有人工步骤。

### 新增
- 没发版的更新也看得出升到了哪：生成/升级实例时在 `yonty-bot.json` 多记一个 `builds`（当前提交离最后一次改 `VERSION` 的提交隔了几次主线合并，不依赖标签；浅克隆、没有 git、源码不是仓库就不写，不报错、不拦升级）。给人看的版本号统一经唯一的显示函数：`builds` 大于 0 写“6.0.0 之后第 20 次更新（a66f72b）”（英文 `6.0.0 + 20 updates (a66f72b)`，1 次用单数），0 次只写版本号，没有 `builds` 但有提交的老记录写“6.0.0（a66f72b）”。升级按 `state/upgrade.json` 新记的旧/新 `builds` 和提交写清“从 … 升到 …”（没有旧值只写新的），完成、失败、排队回执、`/status`、`/upgrade`、启动日志、自动更新提醒和 `/updates` 都跟着走；守则抬头等写进提示词的地方不改（缓存不动），`diag --errors --versions` 仍按版本归类。
- 服务异常按日期和类型归类：`tasks.py diag --errors [--days 7] [--detail 序号] [--versions]` 读 `logs/bridge.log` 和轮转出去的旧文件（从尾部往前找窗口起点，30 万行 3 秒内），按日志行时间戳算窗口（默认 7 天、最多 60 天）；归类键是异常类型加最后一个本产品代码位置（`文件名:函数名`），没有 Traceback 的 `ERROR`/`CRITICAL` 按日志文字抹平编号、哈希、时间、群号和用户号（整个换成一个占位）、会话键，冒号后外部报错原文只留前 60 个字；每类一行，只写有的日期（超过 5 天写最近 5 个和另有几天），最多 15 类，超出写还有几类共几次；这次启动以后又出现的排最前面并标次数，窗口内只写经过几个版本、几次启动和最近一次启动，`--versions` 才列全；默认只给类型和位置，`--detail` 才给最近一条原文并过 scrub、家目录写成 `~`；日志缺失/读不了/轮转缺号/时间戳不连续会明说。主人在私聊用 `/status --errors` 同权限，服务所在机器命令行也能用，成员任务里不给用。
- 升级前护栏重放工具 `scripts/guard_replay.py`：用实例最近真实执行成功的 Claude 工具调用，在新旧两份护栏上各判一次，按原因列出“以前能跑、现在会被拦”的调用和新增放行；只调护栏判定，不执行工具、不写实例，身份还原不出的调用单列。非 Claude 会话记录暂不在覆盖内，输出会写明。
- `tasks.py handoff --of` 消息号：主控晚一轮才转交时，用它指明这件活回应的是主人的哪几句（多句用逗号分开）。正文由服务按消息号取，只认这个会话里主人说、还没记到别的需求上的话；写了它，叫起这一轮的那句不再自动算主人原话。这个会话里有主人话还没被接住时（它们那一轮主控没跑成）必须写，不写会被拒收。
- `tasks.py chatlog [--limit N]`（任务里用）：读这件活来源会话最近的聊天消息原文（默认 30 条，最多 50 条）。经服务读，只读这件活所在的那个会话，没有参数能指到别的群，任务沙箱里不碰任何身份；渠道读不了前文时退回服务给主控看过的那几条，都没有就照实说读不到。

### 变更
- Claude Code 换新版不再跑整套单元测试（单进程要一个多小时，老是超时，新版一直换不上），改成几分钟的自检：装进独立目录 → 版本号和要用的参数 → 护栏自检一轮（真让新版跑一条该拦的命令，连着核输出格式和 `--resume`）→ 缓存检查。没过就记下来，同一版不再自动试；没测成（没登录、额度用完、超时、npm 取不到）不算没过，下次每日检查再试，连续 3 次才告诉主人一次。以前因为“整套测试超时”记下的版本会自动再试。
- `/agents update claude`、`/updates up claude` 和自动换版走同一套自检：没过说清是哪一步，没测成当场说原因，有任务在跑只说等它们跑完。自检用的模型缺省 haiku，`updates.guard_model` 可改。
- 公开仓库的私人信息扫描少误拦：`on_init` 这类函数名不再当飞书 ID；`~/.claude`、`~/.config` 这类每台机器都有的点目录、只写 `~/` 或 `/home/` 讲规则的、`/home/demo` 这类示例不再当私人路径（凭据目录里的具体文件和 `~/.claude/projects/` 照算）。发帖、建合并请求、推提交说明三处一起生效。
- 推到公开仓库的提交说明也扫私人信息：推送前钩子（pre-push）扫这次新推上去的提交（远端还没有的）的整段说明——标题、正文、署名行，连代码块、行内代码、网址——带主人真名、同事真名、群名、飞书 ID、私人路径的就不推，回执说清哪个提交、第几行、哪一类，并给不开编辑器的改法（只有分支头要改是 `git commit --amend -F`；有更早的要改，把 rebase 的待办表编辑器换成 sed 的 `git rebase -i`，智能体照抄能跑，只改说明、不动文件）。作者、提交人不扫；已经在远端的旧提交不翻旧账；一次推很多提交只扫最靠近分支头的 2000 个并说明。没命中不问可见性；命中了才判：私有、internal 仓库和云效不拦，可见性缓存没有或过期就现查一次，查不到按公开算并在回执里说明。沙箱里由服务代扫，服务没回话、说明装不进发件箱都按没推成拦。服务替成员推被拦时不改写提交历史，原因整句交回。边界：云端任务自己推的提交不经过本机钩子，只在任务书里要求不带，见 [docs/boundary.md](docs/boundary.md)。
- 成员权限不够时主动申请，不再直接卡住。成员在任务里用 `tasks.py member --do set --name 自己的名字 --read 路径 --why 理由` 给自己申请加宽：收窄当场生效，加宽的部分等主人批；没有线的普通成员也能给自己申请。服务私聊主人一条权限请求，这一轮收尾时挂起等批；主人在这轮还在跑时就批或拒，不硬停，收尾按结果结算。批了只加申请的那几项并接着跑，拒绝或超时带原因交回。护栏拦下读项目外的路径时，拒绝的话里直接给出这条申请命令（路径填好；凭据、实例目录这类申请不了的照旧只拒）。成员没自己申请就按卡住交回、而这一轮确实被拦过读项目外路径的，服务照护栏的记录替它申请一次（同一件任务只替一次）。非主人发起的活，申请照样只发给主人，批了不改变发起人边界。守则的“安全底线”相应加了一句怎么申请。
- 任务用 `tasks.py fetch` 取项目外仓库时，权限请求多了“总是允许”：主人选了，这个项目以后再取同平台、同 host、同一组织路径（仓库路径去掉最后一层）下的仓库不再问，当次也照常取。授权绑项目，不绑任务、不绑单个仓库，也不放宽到别的项目、别的 host、上级或兄弟路径、前缀相似的路径；项目改名、合并后按归属跟着走。规则在 `/perms` 里按项目列出，`/perms revoke 项目短名 序号` 收回，收回后下一次又问；平台的 `enabled=false` 时不放行。请求正文写明项目、组织路径和只读；范围由服务算，`fetch` 不收范围字段。路径只有一层、认不出组织的地址照旧只能批一次。

### 修复
- 主控新会话的固定开场白（`prime`）预热失败时（退出码非 0、超时或起不来），正式那一轮以前还拿同一个会话号再开，Claude 报“Session ID … is already in use”，这条消息就回不出来；现在换成新会话号再跑，下一条也接着新会话，私聊常驻进程同样按新会话号冷起。预热输出能认出是额度用完时不再起正式轮，按现有额度用完处理、恢复后自动回；超时和异常不再漏成服务错误。缓存检查、验收、压缩等其它开新会话的地方核过，没有同样的复用。
- 没标题的任务开工时写成“没起标题的没起标题的工作”（`/tasks` 的任务树里也是），现在只说一遍
- 升级回执把旧提交号写成了新的：源码仓库先被手动 `git pull` 过再升级时，回执成了“从 6.0.0（新提交号）升到 6.0.0 之后第 N 次更新（新提交号）”。升级记录里没有旧提交号时，现在先认升级前实例在用的那一版（`current` 指向的 release 名里的提交号）；拿到的提交号跟新提交是同一个时只写版本号，不再出现两个一样的提交号。
- “已批项目外权限现在跨 harness 有效”（`perms_cross_harness`）每次升级成功都再发一遍：它本是 5.4.1 那一次的一次性说明。现在只发给从 5.4.1 以前升上来的实例（照旧列出相关成员，成员表读不出来说列不全），之后每次升级不再重复，也不再去读成员表。
- 换个写法读凭据也会拦：先进别的目录再用 `../../.ssh/id_rsa`、把路径放进变量或循环、通配、软链、`python3 -c`/`node -e` 里写路径、`find … | xargs cat`、`curl -F f=@…`，五家智能体判得一样。写在 heredoc、`<<<`、`echo … |` 里的文字，交给 `sh`、`python3` 执行的按程序判，写进文件或提交说明的按普通文字放行。
- 不读内容的操作不再误拦：`ls`、`stat` 看名字和大小，`ssh -i`、`scp -i`、`rsync -e` 用私钥登录，说明文字里提到凭据路径，以及主线本来就放行的 `rm`、`chmod`、`mkdir`、`sed -i` 这些写操作。
- Claude 成员开后台子任务后，读自己这次会话的后台输出（`/tmp/claude-<uid>/…/tasks/*.output`、会话目录下的 `subagents/`、`tool-results/`）不再被当成偷看会话记录，只读；别的会话、别的项目照拦。
- 用 Bash 读实例的 `config.json` 跟用 Read 读一样会拦，换目录、软链也算；项目自己的 `config.json` 不受影响。还有哪些写法拦不住，见 [docs/boundary.md](docs/boundary.md)。
- 工具装在带软链的目录下（比如 `~/.local/lib/nodejs/current` 指向版本目录）时，带范围的成员和定时任务的沙箱 `bwrap` 一开工就退：父目录已经整份只读放回时，不再往箱里的软链上再挂一次，改挂它真正的落点；落点已经在放回目录里就不重复挂，落在 `~/.ssh` 这类私密目录里的照旧不放回。没有父目录挂载的默认配置不动，启动参数和以前一样。
- 脱敏规则紧挨汉字时漏遮、后又把汉字一起吞掉：`scrub.py` 的飞书 ID、常见令牌、`Bearer`/`Basic`、`@用户名`、实例/家目录/`~` 路径和 `replay.py` 的飞书 ID、邮箱、国际电话，边界改成只看英文字母数字下划线（照 `post_private_hits` 的口径）；`decide.py` 的密钥脱敏、`agents.py` 的云端邮箱和姓名脱敏、`tasks_diag.py` 和 `tasks.py` 的本机路径遮罩同样不再把汉字当单词字符。普通中文（含“主人/同事/主控”这类斜杠分隔词）、代码、网址照旧不误伤。
- 普通仓库带了 husky、git-lfs 这类配置时 bot 一个任务都开不了（BLOCKED：仓库的 git 配置可能让 git 执行外部程序）：仓库 config 预检现在只管范围里只给了带限定的 shell（`Bash(git:*)`）、没有整个 Bash 的任务，普通任务、默认成员、定时任务、带整个 Bash 的成员、只读成员遇到 core.hooksPath、filter.lfs.*、credential.helper、alias、include、receive.denyCurrentBranch=updateInstead 都照常开工；表里 receive.*、uploadpack.* 只留会起程序的 uploadpack.packObjectsHook。带限定 shell 的成员遇到会起程序的键照拒，话说全：是哪几个键、为什么只有这个成员不行、两条出路（给这个成员整个 Bash，或者换一个有完整命令权限的成员来做），不叫人改自己仓库的 husky、LFS 配置。同一处还有两句话说对了：带范围的任务遇到范围文件删了、坏了、没权限读，现在开工前就拒（不再先报开工、到搭沙箱才失败），回执按任务类型说是谁的（成员、定时任务、这个任务）、哪个文件、什么原因、下一步重新派一次（服务会重新生成范围），沙箱没搭成时也不再把成员任务说成“定时任务要在沙箱里跑”；仓库用了 git-lfs 而运行服务的机器上没装时，建工作树失败的回执前面先说人话（装上再重派），git 的原话留在后面。
- 主人在群里对私聊里发起的任务发带编号的操作命令（`/task cancel|redo|clean|close|reassign|void|move 短名#N`、`/approve 短名#N`、`/reject 短名#N`，`/approve` 只写号也算）以前照常执行，还把私聊任务的编号回显进群；现在和看明细一个口径，只回一句“这件是私聊里派的，到私聊里看。”，不执行。群里发起的任务照常。
- `tasks.py diag --errors` 归类时，十六进制哈希、UUID 紧挨汉字（如“负责人是abc12345已处理”）认不出：字母留在归类键里，换了个哈希就分成两类。现在边界只看英文字母数字下划线，归一成 `<hash>`；普通英文单词不受影响。
- 议题草稿的兜底脱敏（`scrub.py`）漏两类：飞书应用 ID（`cli_…`，如“令牌cli_a1b2c3d4e5f6g7h8调用接口失败”原样漏出）和邮箱（`foo@bar.com` 原样漏出，`张三@qq.com` 被当成 `@用户名`、留下“张三”）。现在应用 ID、邮箱整段换成 `<ID>`、`<邮箱>`；网址、普通 `@用户名` 不受影响，`cli_args` 这类名字不当应用 ID，10 万字长串照旧线性扫过。
- 要套沙箱的智能体（agy、devin 这些）的范围文件坏了时，仓库带着 husky、git-lfs 这类配置就错报成“仓库的 git 配置可能让 git 执行外部程序”（范围里只有带限定的 shell（），规则列成空的）。现在范围文件读不了就判不出范围里有没有带限定的 shell，不拿仓库配置拒，照旧交给搭沙箱、交接那一步说范围文件的原因；范围完好、里面真有 `Bash(git:*)` 的照旧拒。
- 经 `/updates`（`/updates up claude`）、`/agents update claude` 或自动换版给 Claude Code 换新版，没测成（没下好、护栏自检没登录、超时）时，更新历史里记了两条互相矛盾的安装步骤（一条没成、一条成的）。现在只记一条：自测阶段没测成的记成安装是过的，装之前就没下好的记成没装成、带着原因。
- 没起标题的节点在 `/task`、`/task info` 里首行只有编号、带一个尾空格（`proj#1 `）；现在和 `/tree`、`/tasks` 用同一个名字（没起标题的需求 / 没起标题的工作）。英文实例这两个名字大小写统一成 `Untitled need`、`Untitled work`。
- 任务用 `tasks.py fetch` 取合并请求链接时不再拿源分支名去取 `refs/heads/<源分支>`：GitHub 按 `refs/pull/<编号>/head`、云效按 `refs/changes/<编号>/head` 取合并请求自己的代码。合并请求合并后源分支删了，不再报 “couldn't find remote ref”；从别人 fork 来的合并请求取到的是合并请求那份，不会取成本仓库里同名的别的分支；同一个合并请求再取一次，期间有新提交或强推也取到最新。源分支和目标分支同名（fork 的 main 合到 main）以前直接说“认不出源分支和目标分支”，现在目标落在本地的 main、合并请求的代码落在本地分支 `mr-<编号>`（撞上已有分支就往后加序号），回执写明是哪个。源分支或目标分支在远端没了、或者账号没有读权限时，说清是哪个合并请求、哪条分支、下一步怎么办，git 原话脱敏后放在最后。批准、“总是允许”和地址判定不变。
- 外部事件入口：签名对但正文是空或不是 JSON 的推送不再回 200 装成收下，改成回 400 `rejected`，原因记进 decisions（类别“外部事件拒收”，不带正文）；GitHub 用表单 `payload=...` 推来的按 JSON 解出来照常用，hmac 纯文本照旧允许，签名不对仍先按签名拒。`tasks.py watch` 的触发、去重和限流照旧。
- 权限请求超时挂起以后主人再点拒绝（`/deny pN`）：和没超时的拒绝同一个结果，任务收尾为未批准并告诉派活的人，不再一直挂起；再点拒绝或补批都不报错。
- `/task info` 中文界面里的状态词和字段名全部换成现有中文叫法（含收件箱的署名、类别和回执词），英文界面反过来不夹中文。
- 需求根上的补话按说话人本人记；同事对没有活节点的需求根补话、要重开一轮时，和同事新派一件活一样先请主人批准。
- 主人在群里点编号看明细（`/task info`、`/task brief`、`/why`、`/tree`）：任务是私聊里发起的，只回一句“这件是私聊里派的，到私聊里看”，标题、任务书和原话不进群；群里发起的照旧能看。
- `/schedule` 的 pause、resume、stop、approve 漏写编号时回用法，不再把全部定时任务的清单贴出来（群里也不会带出主人私聊里建的标题）；单发 `/schedule` 回清单照旧。
- 主控代跑的 `tasks.py need`、`tasks.py tree` 读操作按这一轮说话人认能不能看：同事查别人发起的需求根只回“没有这件或不归你看”；成员、项目、外部事件、定时任务的内部清单读法也和本人发斜杠命令一致。成员任务里读自己这棵树的用法不变。
- 主控代跑的读操作再补两处，和本人发斜杠命令一个口径：主人在群里经主控跑 `tasks.py tree`、`tasks.py need` 看私聊里发起的（这件，或它所在的需求根），只回“这件是私聊里派的，到私聊里看”（以前主人这一关只认是不是主人，群里也读得到）；`tasks.py line --do list`、`tasks.py trigger --do list` 补进“同事不能看、主人在群里请回私聊”（以前这两条漏了）。飞书私聊、飞书群、企微私聊三种渠道、主人、派活的同事、别的同事三种说话人逐格核过。
- 企业微信主人私聊里，投递叫起来的那一轮现在按私聊算（`FCB_PRIVATE` 以前是 0，只认了飞书的会话键写法）；任务的来源里没记会话键的老记录，投递、回报按它自己渠道的前缀找会话（企微 `wx:p2p:`、假 IM `fake:p2p:`），不再当成飞书的会话。
- 成员自己挂的 webhook 触发器记下创建者（`tasks.py trigger`）：它触发出来的任务里，动作按成员这条链走，和成员自己挂的定时触发器同一个规矩，不再一律按主人链免批。主人自己挂的、升级前没记创建者的照旧。
- 动作审批的结果进提它的任务的收件箱时，不再当成主人亲手说的：允许了的照旧是指令（解挂起、动作输出看得到），但输出是外来文字，里面夹的“发版”“预算加到 N”“放开验收”不算主人的话——不动预算、不放开验收，负责人也不凭它认主人叫它发版；没允许、超时两种结果同一个规矩。
- 主人在群里只写 `/team` 不带别的，改为请回私聊（它列的是各项目的事，事名和现状可能是私聊里起的）；群里只写 `/model` 不再列在干的任务（可能是私聊里派的），能换什么照旧。主人私聊里两条照旧列全。
- 主人在群里只写 `/undo`：只撤群里发起的需求根上最近那句原话，不再撤私聊里发起的（撤了会把那句私聊原话交给群里的主控）；主人私聊里照旧。
- 主人在群里发 `/stop`、`/resume`（带不带项目都一样）：私聊里派的任务照样停、照样复工，回执只写“私聊里派的 N 件”，不再列出它们的编号；主人私聊里照旧列编号。
- 堵上读技能说明时带出来的几个口子：先进技能目录、再用 `..` 爬回 `~/.claude` 读登录态、设置、会话记录的命令会拦；技能目录是软链接时，经 `~/.claude/skills` 改技能也拦；整个 `~/.claude` 是软链接时，里面的登录态照样拦。日常读技能不受影响。
- 技能说明又读得了：6.0.0 把整个 `~/.claude` 当成凭据目录，机器人读不到 `~/.claude/skills` 里的技能（日报这类照技能写的活就卡住），申请也被拒。现在技能、命令、子智能体、插件带的说明和总则可以读，不能改；登录态、设置、会话记录照拦，经 `..` 或软链接绕过去的也拦。
- 云效网页地址栏里的合并请求链接（`…/change/6`）现在能直接取：以前只认接口返回的写法，会把它当成仓库地址去克隆而失败。地址被转到登录页或别的网页时，说清“这不是仓库，或没有读它的权限”，不再贴一串转义过的网址。
- 群友在群里叫起主控的话转交时没写 `--need` 被拒，退回主控的提示和决策记录按服务记下的发话人写，不再写死主人名字；同一类“这句”提示（转交、补派、兜底、没接住的话）都按实际发话人认，不看正文自称。
- 群友发 `/tasks` 只列他自己发起的任务；没有任务时说“你还没有任务、这里只列你自己的”，有任务时抬头也写明只列自己的，不透露主人或别人的任务。
- 英文实例原件包 `need.txt` 的 `shared rules` 行显示英文节名；快照里记的值和哈希校验不变，只改显示。
- 英文实例的“已请主人批准”和 `/task` 里的等批回执句首大写、写成自然英文，不再是小写开头的 `owner has been asked for approval`。
- 权限请求正文只留批准要看的：谁、派给谁、做什么、仓库或范围、花费上限和怎么改一行、怎么批怎么拒；预算依据移到 `/task` 和 `/task info` 详情里；任务书给前 600 字，更长的写明还剩多少、发 `/task brief` 看全；范围和危险提示照旧保留。
- 带范围的成员在真 bwrap 沙箱里经发件箱办事时，`rid` 等传输字段不再被当成成员写的命令字段；`need`、`tree` 在沙箱通道和身份套接字通道都能用，`instruct` 同一请求号仍只转一次。
- 直接运行 `bridge.py` 时带错参数（含多给的 `--cache-check` 参数）不再被当成启动服务：打印用法并非零退出；`--help` 只打印用法。同实例服务已在跑（`state/ident.sock` 能连上）时，第二份拒绝启动并保留原套接字，不再先删掉正在运行服务的身份套接字。
- 群友派的活等主人批准时不再提前建临时成员、占负责人的下级名额：先在任务上预约 `临时-<项目>-N` 成员键，主人批准时再核名额并补建；名额满了任务留在队列等空位并告诉主人和发起人，空位出来后自动补建开工。免批链名额真满时，发起人看到“没派出去、为什么、下一步”，主人也收到通知；没开工就被拒绝或取消的临时成员当场退场。升级前已经待批且已建临时成员的任务照旧批准、拒绝，不重复建人。
- `tasks.py upgrade` 的环境判定更准：继承来的 `FCB_SCOPE` 只有指到本实例 `state/` 里的范围文件才按任务环境拒绝；systemd 兜底不再把 `<服务>-upgrade-<时间>` 临时升级单元当成服务自己的单元名。服务自己的运行单元里发起升级仍按失败关闭拒绝，提示现在明说这一点。
- agy 走 ACP 时被护栏拒了一步以后就不再动（线上记录：第 11 步的 Read 被拒，之后 5 分钟没有任何新步骤，直到整轮超时被停掉）。现在被拒以后 60 秒没有新的工具调用，服务先发 `session/cancel` 取消这一条提示，agy 答了取消就续发一句“上一步被拒：原因…，换个做法或交回”，一轮只推一次；推完又停、或者取消它也不理，这一轮按没跑完收尾。两种结果的回执都写明被拒的是哪一步、为什么，不再只是一句超时。主控聊天轮和成员任务轮都走这一条；没被拒只是慢的照旧等整轮超时，零工具单轮不推。ACP 的权限应答里没有带原因的字段，所以原因由服务从这一轮的护栏账里取、经续发的提示带给 agy。
- 主控替主人往公开仓库发帖（`gh issue create`、发评论、建合并请求、改 issue、写接口）时，只认看得清正文的写法：标题、正文写成字面文字，或者定界符加引号的 heredoc 直接交给 gh，或者这条命令开始前就在的正文文件（`--body-file`、`--input`、`-F 键=@文件`，而且这一条命令里只有 `cd` 和 `gh`）。看得清的，正文里不许带实例的私人信息：主人真名、同事的名字、飞书 ID、私人路径，拦下时告诉它换成“主人”“同事”，守则里“提 issue”那句也改成了同样的话。其余写法一律拒、不去猜里面是什么——命令替换、反引号、变量展开、进程替换（base64、拆变量拼接不再放行），标准输入接着管道、重定向、`/dev/stdin`，正文文件陪着别的命令，`--fill`——拒的时候说清怎么做：先单独一条命令把正文写进文件，再单独一条 `gh … --body-file 文件`。只对公开仓库拦：仓库可见性由服务在任务开工时查 `gh repo view` 后缓存在实例里，钩子只读缓存、不起子进程，过期和判不出的按公开算；同事的名字是服务从通讯录查到时记下的，群名目前没有写入来源，不承诺拦。拦的是手滑，不是安全边界（主幕僚 12-15 裁定）：`bash -c`、`eval` 包着整条 gh 的不追，见 [docs/boundary.md](docs/boundary.md) 4.1“公开发帖隐私拦截”。
- `tasks.py mr` 往公开仓库建草稿合并请求时也查私人信息了。以前只有主控直接用 `gh` 发帖时护栏才查标题和正文，成员平时用的 `python3 tasks.py mr --title … --body-file …` 里没有 `gh`，护栏看不到，带着主人真名、同事和群的名字、飞书 ID、私人路径照建。现在发请求之前先扫标题（连源分支、目标分支名）和正文（`--body`、`--body-file` 都一样）：命中就不建，回一句说清是哪一类、在标题、分支名还是正文第几行、怎么改，命中的原话不回显；分支和已推的代码不动，改完重跑就能建。只对公开仓库拦，可见性看服务缓存的 `gh repo view`，查不到按公开算；私有仓库、云效照旧。主人私聊让主控建的那条路一样查。判法和词表跟 `gh` 那条路的护栏是同一份函数，那边的判定没有变。沙箱里跑的 `tasks.py mr` 先自己判仓库可见性（服务的可见性缓存只读放进箱，看不到就现查 `gh repo view`）：私有、internal 仓库直接建，不扫不等；公开或查不到才写 `mr_scan` 请服务扫，正文装不进发件箱一行（64KB，上限没放宽）时按行切成几段各发一条、行号接着算，单行超长的按固定长度切、两段之间留重叠不重复报，几段一起写进去再一起等，总共最多 30 秒。发件箱里超长被丢的行，行首取得到请求号时服务回一条“太长”，箱里不用干等到超时。GitHub 正文上限 65536 个字符：超了建之前就拒、说清现在多少字；正文字节大的（超过 100KB）改走 `--body-file -`，不再因为一个参数超过 128KB 报 OSError。服务自动建、拦的是源分支名时，回执不带原分支名。
- 服务替成员自动建合并请求的两条路（沙箱成员收尾时服务拿任务总结当正文建的那条、云端收尾那条），标题和正文是服务从总结里拿来的，成员没机会改，带私人信息时以前直接“合并请求没建成”。现在公开仓库里按类别换成通用写法再建：主人真名→主人，同事真名→同事，群名→一个群，飞书 ID、群 ID→`<ID>`，私人路径的家目录部分→`<家目录>`（后面的相对路径留着）；换完用同一份判法再扫一遍，一处不剩才建，回执里说明换过哪几类。分支名里的改不了，照拦，回执整句说原因，不再截到 200 字。成员自己跑 `python3 tasks.py mr`、主人私聊让主控建的照旧拦下让他改；私有仓库不扫也不换。顺带修掉带沙箱的成员在箱里跑 `tasks.py mr` 时名字漏扫：沙箱把实例 `state/` 盖掉、配置进箱的是副本，同事、群的名字和主人真名在箱里“看不见”，以前按“没有名字”扫，只剩 ID 和私人路径拦得住。现在在箱里交给服务经发件箱扫，服务没回话也拦，不说成没有。
- agy 当主控或成员时，命令输出太长，agy 会把输出存进自己这个会话的目录（`~/.gemini/antigravity-cli/brain/<会话号>/.system_generated/steps/`）再读回来。这一读以前被护栏当成“碰 agy 自己的目录”拦掉，agy 读不到自己刚跑的输出，一轮卡到服务按“命令超过 5 分钟”停掉。现在只读当前会话这个目录里的落盘文件放行；别的会话、agy 的登录凭据和 `~/.gemini` 下的其他文件照旧拦，写和改照旧拦，目录里放着软链指到外面的也不放（#296）。
- 实例目录或被拦的路径带空格时，护栏拒绝读项目外路径的话里那条申请命令照抄跑不了：其中的 `tasks.py` 路径没加引号，被 shell 拆成几个词；被拦的路径本身带空格时命令跑得起来，`--read` 却按空格把它拆成几条错的路径。现在这条申请命令里的路径都加了引号，被拦的路径带空白或引号时引号套两层（外层给 shell，里层给 `--read` 的名单）。路径名单（`--read`、定时任务的范围-读）有了一处共用的拆法和拼法：值里有引号或反斜杠时按 shell 规则拆，撇号没配对拆不动、或者没有引号时照旧按空白拆，老档案、老命令的结果不变；带空格的路径写的时候用引号括起来，帮助文字补了这半句（中英文都有），成员触发器把成员的读范围拼进定时任务时也走这一套。只用在路径名单上，工具、MCP、设备、动作的名单不动。同一类毛病一并改掉——提示里让智能体或主人照抄的命令（交回、进展、提问、交接、取收件箱、发合并请求、在终端 `cd` 接手和看 diff）拼进实例 `tasks.py`、仓库、工作树的路径时也加引号。普通路径的输出逐字不变；英文实例申请命令里的 `<reason>` 占位自带引号，不再被 shell 当成重定向，中文实例照旧是 `--why 理由`。
- agy 走 ACP 时续上一个会话（`session/resume`），agy 回“这个会话已经不在了”（上一轮被服务停掉的会话续不回来）不再直接报没跑成：服务另开一个新会话把这一轮跑完，提示开头告诉它换了新会话，之后续的就是新会话；回执里不露 404 原话。新会话也开不了时，回一句说得清的“上一段会话已经不在，换新会话也没开成”（#296）。
- 群里派出去的活带得上来由了。以前主控转交时只把“叫起主控这一轮的那条消息”记成主人原话：群里主人先说了正事、后面又 @ 了一句无关的话，主控后一轮才转交，无关那句就成了主人原话，真正要它干的那句和被审的那条长消息都没进原件包。现在转交（`tasks.py handoff`）那一刻服务把它给主控看过的消息原文（前文、被引用的那条、主人那句）记到来由，原件包里多一节“来由”，写明谁说的、什么时候，开工第一条提示的头部指一下这一节；转交之后才说的话进不来。主人的话没 @ 机器人、只出现在下一轮前文里时，服务把它连同消息号列给主控，主控用 `tasks.py handoff --of` 指明。
- 主人那句叫起的一轮没跑成（主控报错、超时、被服务停掉；主人自己 `/cancel` 的不算），下一轮主人说的是无关的一句、主控在里面补派上一轮的活时，主人原话不再记成无关那句。这样的句子服务留在会话里（换会话也带着），下一轮开工的提示里连同消息号告诉主控；这一轮转交必须写 `--of` 点明办的是哪一句（办的是叫起这一轮的这一条就写它的消息号），不写拒收、回执列出这几句的编号和开头让它挑，这一轮重试。主人撤回的那句不算；主人照提示把同一句重发了的，旧的那句让位。
- 主控转交写了 `--of`、没写 `--need`，被拒两次后服务兜底建需求根时，主人原话同样记成 `--of` 指的那一句（消息号也对得上），不再记成叫起这一轮的无关那句；成员收到的也是那一句
- 群里转交被拒两次后的服务兜底以前不建新根（只有私聊建）：话写进了成员在办的那一轮。现在群里也一样建新根，话不进那一轮；兜底建的需求根（写了 `--of` 的和没写的都一样）也记来由，原件包带“来由”一节
- `tasks.py handoff --of` 点了好几句时，第二句起以前在记来由时被盖掉，只剩第一句；现在几句都留成主人原话
- 撤回的消息以前还会进来由（`need.source` 和原件包的“来由”一节）；现在取来由时就剔掉，`tasks.py chatlog` 退回服务记下的那几条时也不带它
- 更新已取过的项目外仓库时，服务不再在任务手里的副本里跑 git：每次在服务自己的目录重新取干净的，再整份换进 `_ext/`。以前任务改了副本里的 git 配置，服务更新时会照着去取别的仓库，甚至执行配置里写的命令。取失败时，上一份只读副本原样留着。地址也只解析一次：请求里写给主人看的、批准后取的是同一个；`ssh://git@…` 的用户名以前会被去掉、取不到，现在保留；地址里手滑带了密码的会去掉或当场退回；写了非默认端口的不认作平台上的仓库，每次都问。
- `tasks.py chatlog` 的 `--limit` 写 0、负数、超过 50 以前悄悄按边界值读；现在拒收并写明范围（1 到 50）
- `tasks.py grant --do read --grep` 的灾难性正则不再卡死服务：正则编译和匹配放进带内存上限、10 秒时限的独立子进程，超时整组杀掉并提示换简单写法或先用 `--since`、`--view` 缩小范围；发件箱里的慢读走慢命令通道，其他任务命令和主人消息照常应答。动作参数的规则校验同样进子进程。
- 状态校验拒写时回执带原因。主控处理任务回报时写的管任务命令（取消、挂起、恢复、改依赖这些），任务状态校验不过、拒写以前只回“服务内部出错”，原因只进日志；现在回执里写明是哪件、状态从什么变成什么。收件格（`turn_marks`）收到字段不是文字的记录（命令名、正文、请求号在 JSON 里写成了对象或数字），或者套接字上交来的请求不是 JSON 对象，以前掉进兜底、只回 Python 的报错原文；现在当场退回，说清第几条、哪个字段、为什么，整批都没收。别的异常照旧只进日志，回执不带路径、密钥和别的内容
- 等主人批的活不占名额（核过，不改用户可见行为，只补了回归测试）：单元总数、项目同时上限、同一件事、同一成员这四处名额都只数在跑的任务，等批的和因为等批挂起的不占；批了变回排队，照常受名额管

## [6.0.0] - 2026-12-15

这一版收口 6.0 发版前体验找到的问题：安全边界写成实话并补口子、同事和群友发起的活一律等主人批、非主人只看得到自己发起的任务，加上英文文案、上手向导和几处交互修复。有一处行为变化要留意，见 UPGRADE.json 6.0.0。

### 安全
- **带限定的 shell（`Bash(git:*)` 这类）定位为防误操作的前缀限制，不是安全边界**。三轮对抗验收每轮都从 git 里挖出新的起外部程序的写法，靠解析命令文字堵不全（Claude Code 自己的文档也说 Bash 前缀规则只是方便、能被绕过）；安全边界是沙箱——带范围的成员都进箱，箱里没有凭据目录，只能写本任务工作树。下面几条“拒”是护栏认得出的明显写法，不是“只跑得了 git”的承诺，定位见 [docs/boundary.md](docs/boundary.md) 4.1。
- 带范围的成员只给 `Bash(git:*)` 时，git 判定改成白名单：只放一条简单命令里第一个词正好是 `git`、子命令在护栏内置名单内的写法；任何 `-c`、`--config-env`、`--exec*`、`--upload-pack`、`--receive-pack`、`ext::` 地址、分页器/编辑器/外部差异合并工具、`config` 写操作和不认识的子命令（含仓库别名）都拒。带范围成员的结构化写和 Bash 也不许直接碰 `.git` 元数据；任务开工前压住 git 的系统/全局配置、分页器、编辑器和凭据提问，并核对仓库 config 里没有别名、include、hooksPath、sshCommand、fsmonitor、credential.helper 这类能换成外部程序的键，有就不开工并说清。
- 第三轮验收（secfix4）列出的口子照样堵：git 长选项的缩写两个字母起就按危险表比（`--ex=` 就是 `--exec`），只写一个字母的缩写（`push --e=`、`ls-remote --u=`）一律拒；`git grep` 的 `-O` 连在别的短选项后面（`-nO…`）拒；git 参数里没加引号的 `*`、`?`、`[` 拒（shell 展开能拼出 `.git/`）；`-C` 只许指向本任务工作树里；仓库 config 预检按 git 自己的读法规范化（去引号、反斜杠转义、续行、子节里的转义、节头和键同一行）再比 `ext::` 和 `filter` 这些会起程序的键，读不了的行报出来、不再跳过；`Bash(git :*)` 这类名字和冒号之间有空格的写法建成员、建定时任务当场拒，升级前档案里已有的运行时也照样过白名单。
- 带限定的 shell 一次只放一条简单命令：剥掉安全 heredoc 正文后，换行、`;`、`&&`、`||`、管道、重定向、后台符、`$(` 和反引号都拒；`#` 只在词首是注释，正文里的 `fix #123` 和行尾注释照 shell 语义处理。heredoc 剥不动的整条不放，`EOF` 之后另接命令也按第二条命令拒。
- 非 shell 的工具限定（`Read(路径)` 这类）执行不了，以前会静默放宽成整个工具；现在建成员、建定时任务时当场拒并说明只支持 shell 限定；定时任务写不认识的工具名也当场拒。
- 实例护栏的凭据路径合成一份清单（home 下的 `.ssh`、`.aws`、`.gnupg`、`.netrc`、`.git-credentials` 等）：以前带范围的成员能读到其中一部分，现在所有护栏从同一份取，全拦。清单再加上云厂商的目录（`.azure`、`.aliyun`、`.tccli`、`.huaweicloud`、`.google`、`.boto`、`.config/gcloud`、`.oci`、`.terraform.d`），名字不分大小写（家目录在不分大小写的文件系统上时 `~/.SSH` 就是 `~/.ssh`），申请读权限的“永远不能申请”名单同步。
- 凭据护栏对没带范围的任务和成员说清边界在哪。以前没带范围的任务里，Bash 能直接 `cat ~/.ssh/id_rsa`，`Grep` 拿家目录当根能把凭据内容搜出来。现在：读文件、搜内容、找文件、写、改的结构化工具碰到清单路径，任何轮次都硬拦（主人私聊也没有例外），`Grep`、`Glob` 拿家目录或它的上级当根也拒；Bash 只能尽力拦——会读文件内容的命令（`cat`、`less`、`head`、`cp`、`scp`、`rsync`、`tar`、`zip`、`base64`、`xxd`、`grep`、`sed`、`awk`、`python -c` 等）和清单路径（`~`、`$HOME`、绝对路径、相对路径、软链落点、大小写变体）同时出现在一条命令里就拒，写脚本再执行、变量拼出来的路径拦不住。没带范围的任务和成员本来就不进沙箱，这两层就是它们对凭据的全部边界；带范围的成员在箱里，箱里看不到家目录下的凭据目录。只在文字里提到凭据路径的不算读：提交说明、进度、交给服务的话、heredoc 正文照常。
- agy 走 ACP 时，同一调用号下通知里的参数和 `session/request_permission` 权限请求里的参数不一致（顶替）不再自动放行：号、工具、被判对象三样都对上才按护栏结果答。
- 群友、同事经主控转交给负责人后，负责人再 `[派活]`、`dispatch` 或拆出的后续任务不再按“成员派活免批”直接开工：服务把原始发起人随转交、需求根和任务链记下并继承，非主人真人发起的活先走“同事请求”等主人批准，批准后才开工；拒绝后任务关掉并回发起人所在会话。发起人只由服务认定，智能体自填字段不认，挂到主人需求根也不能洗掉非主人链；主人自己在私聊或群里发起的照旧免批，定时任务、webhook、服务轮次的批准严格度不变。等批时群里只回“已请主人批准”，不带任务明细。
- 私聊里叫成员名字直达的入口和经主控转交走同一套发起人认定：发话人是谁就记谁；负责人顺着这条话再派活时，非主人发起的先等主人批准，并给发话人所在私聊回一句“已请主人批准”。叫名字、别名、绑定的群里 @ 成员和成员绑定飞书应用的主人私聊都经 `member_info` 这一处认定。
- 非主人发 `/tasks`、`/task`、`/task info`、`/why` 只看得到按服务认定由自己发起的任务；别人的任务统一按“没有这个任务”回，不再按同群或同会话露出标题、状态、分支、成员和预算。中途混进别人发起的成员轮不算发起这件任务。主人照旧看全部。
- 凭据护栏补上两类读法：没带范围任务里，`git grep --no-index`、`git diff --no-index` 和 `source` / `.` 指向家目录凭据清单路径时拒绝；只给 `Bash(git:*)` 的成员，`grep`/`diff --no-index` 的文件操作数、`--output` 和 `checkout-index --prefix` 指向本任务工作树外时拒绝。其余靠 shell 变形、变量展开、短选项粘连和程序自身行为的绕法仍属尽力拦截之外，已登记在 [docs/boundary.md](docs/boundary.md)。

### 修复
- `Bash(git:*)` 的只读无害形式不再误拦：`git --no-pager …`、`git -P …`、`git for-each-ref`、`git -h` 放行。
- 主人在群里发 `/perms` 时不再把权限清单发进群：和 `/status`、`/members` 一样挡回私聊。主人在群里发 `/schedules`、`/tasks`、`/task`、`/why`、`/allow`（不带参数或只写 `list`）也一样挡回私聊；`/allow pN` 这类带编号的照办，群里只回一句“已批准”（拒绝回“已拒绝”），不带请求和结果的明细，私聊里照旧回明细。
- 群友在群里发 `/listen on|off|status` 或 `/new` 时明确拒绝“只有主人能改”，不再当普通话送进模型。
- 群友对别人私聊派下的任务发 `/why` 时，不再用“还没有决策记录”或决策记录承认任务存在：和 `/task` 一样回“没有这个任务”。`/why` 写了不存在的编号也一样回“没有这个任务”，两种情况只差编号。
- 非主人发 `/schedules`（或单发 `/schedule` 带出清单）不再能看到主人私人定时任务的标题：按现有约定作为主人命令拒绝。
- `/tasks` 不再把仍 open 的需求根列进“最近结束”；`/task` 详情固定写“交付结果”和“没达成的项”，最后回报里的合并请求失败等原因直接列出。
- 转交失败（`tasks.py handoff`）、管任务回执这类括号注统一去掉内层句末标点再补外层句号，不再拼出“负责人。。）”这类重复标点。
- `tasks.agents.agy` 只配程序没配模型时，`/model 主控 agy <模型>`、成员 `--agent agy --model <模型>` 和后续派活按这次给的模型判断可用性；都没给时说明要先指定模型及怎么指定，不再误报“装了但用不了”。
- 主人以“名字：…”把活指向不存在成员时，主控没问清就交给别人会被 `tasks.py handoff` 执行层退回，提示先问主人改派负责人还是建成员，不再静默换人；主控确认开头那段不是人名时，按退回提示给 `handoff`/`dispatch` 加 `--not-name` 重交可照常执行。
- 英文实例的几处任务和权限文案修好：带数量的名词按数量落单复数（数量和名词中间隔修饰词的也算），弯引号统一成直引号；`/tasks` 最近结束里的空标题记录不再留出逗号前空格；`/allow` 不带权限编号时给出用法；权限拒绝回执的括号和正文之间有分隔；无标题任务的完成回报不再落出空标题。完成回报经上级对话轮转述时，抬头写真正完成的那件工作编号和标题，不再写中转轮编号、留空标题。
- 英文实例还有几处文案修好：任务中断后转给上级的回报抬头不再留“Interrupted: ”后面空着换行，抬头写上原因（事件没记原因就用默认的一句），完成、失败的抬头行末也不留空格；`/perms` 首行去掉行尾空格；`/decide` 的说明句号后面那句改成大写开头；命令行和斜杠命令直接回给人的十几句整句回执句首改成大写（“The service is not running, so nothing was accepted.”“Everything is up to date.”“Schedule not changed: …”这类）。
- 上手向导更适合第一次安装的人：没装的智能体直接列出安装命令或说明；输出逐行冲，重定向时顺序不乱；`--answers` 文件权限宽于 `0600` 时提醒收紧；重复运行后旧 release 装完自动清掉（每次生成都建新 release；scaffold 建成的只留最近 5 个，`current` 指着的和回滚要用的那个永远不删，删不掉不影响生成结果、只在输出里说一句），服务还在跑时提示要重启才生效。

## [5.9.1] - 2026-12-14

这一版修主人在实例上碰到的三件事：任务能取项目以外的仓库，别家智能体当主控也出流式卡片，按改过的名字转交不再误报“服务没在跑”。

### 新增
- 任务里要项目以外的仓库代码时可用 `tasks.py fetch <仓库地址|MR链接> [--ref 分支]`：服务在沙箱外取到本任务工作树 `_ext/<仓库名>/` 只读副本，已登记平台且与本项目仓库同一组织/命名空间的直接取，跨组织或未登记主机先请主人批准；MR 链接同时取源分支和目标分支并在回执里写明 diff 命令。凭据不进任务，地址里的用户名和令牌不使用也不记录（#284）。

### 修复
- 别家智能体当主控时回复不再退成普通文字：agy、Devin、Pi 能拿到的增量文字走同一条 `流式卡片`，拿不到增量的也在收尾一次写满；卡片不可用时的纯文字投递不再露出加粗、斜体、行内代码的 Markdown 记号。
- 主控按 `/members` 里显示的名字转交改过名的成员（`handoff --to 名字`，`dispatch --member`、`schedule --to` 同理）：以前收件格把名字原样落盘，被“成员引用只存内部标识”的核对拒了，服务又不回话，命令行报的是“服务没在跑，没收下。”（#283）。现在收下之前先按名字、别名换成内部标识；认不出的成员当场退回，话里写没有叫 X 的成员和可选的名字。这一批先落盘、写成了才算收下，落盘失败整批没收并说清。服务办命令出了异常回“服务办这条时出错：原因”，命令行分得清服务没在跑、服务回了错、连上了没回话。服务在跑却一直不回话（等到超时）也单独说一句“服务在跑但这条没回话（等了 30 秒），可能还在办，先别重交；用 tasks.py diag 看看”，不再说成服务没在跑；现在只有套接字不在、拒绝连接才说服务没在跑（`handoff`、`stop`、`batch`、`diag`、`do`、`upgrade`、`act`、`mr` 都一样）。

## [5.9.0] - 2026-12-14

这一版补齐英文实例（守则、拦截文案、回执标点跟着实例语言），叫名字直达成员，带范围的成员沙箱修好并堵了凭据目录的口子，带限定的 shell 真按前缀拦，交回正文不再被护栏当命令，agy 走 ACP 能正常干活。升级不用等任务跑完，没有人工步骤。

### 新增
- `/task clean 短名#N` 碰上工作区里没提交的改动时，以前回的是 git 原话（`…use --force`），可这个入口没有 `--force`，主人卡死。现在拒删时列出是哪些文件，给两条路：让负责人提交，或者用新加的“存档后清”（`/task clean 短名#N 存档后清`，英文实例写 `archive`，只有主人能用）。存档后清先把改动（含没跟踪的文件，软链按软链自己存）提交成任务分支上的一个存档提交，再删工作树；分支留着，回执写存档提交的短哈希，存档没成就不删并说原因。

### 变更
- agy 成员走 ACP 时，下一件任务换了工作树就新开会话，不再续上一件的会话：ACP 续的是服务端会话，工作目录换不了，续了以后 agy 还在上一件任务的目录里干活，交回被“工作目录不一致”拦下。成员档案里记一笔为什么新开；同一件活里照续，stream-json 不受影响（agy 走 ACP 的成员）。
- 权限工具名在建成员和改范围时规范化：大小写、各家的 shell 别名（shell、run_command……）认成规范名再存；认不出的整条拒并列出可用写法；显式写空的 `--tools ""` 拒（不限工具就别带 `--tools`）。已存档案的读取保持严格，没登记的名字不给权限。
- 服务和每轮新起的 `tasks.py` 少做重复初始化：共享模块一个进程只加载一份，服务起得更快（不改用户可见行为）。
- 实例换了语言（`config.json` 的 `language` 从 `zh` 改成 `en` 或反过来）后守则跟着走：服务启动时查一次（改完重启服务生效；跑着的每一轮只读文件，不再每轮渲染另一种语言的模板来比对），文件还是原来那一种语言的模板原样、你没改过，就先把原件留底成 `rules.md.zh` / `rules.md.en`，再按新语言的模板重写，不用等升级或重跑 scaffold。没改过只比正文，抬头的版本号和日期行不比（升级后那一行跟模板对不上也认得出）；正文跟模板对不上的守则不动（可能你改过，也可能是旧版模板的正文），`/status` 用中性的说法提示一句，照提示删掉 `rules.md` 后重启，服务启动时按新语言的模板补一份。常驻提示词（`prompts/`）是你写的原文，不翻译。
- 叫成员名字直达：私聊里以成员的名字或别名开头、后面跟空格、逗号或冒号（中英文都行）的（“宁宁 帮我看一下进度”，`成员名：…`、`成员名，…`、`成员名 …`、`@成员名 …`），服务直接送给这个成员，不经主控，名字和别名大小写不敏感。只有名字没有正文的不算，名字粘在正文的词上的也不算（成员叫“小明”，“小明天来吗”照旧给主控）。主控每一轮的提示带成员花名册（名字、别名、头衔、项目），主人叫别名时主控知道是谁。
- 成员交回时工作树里还有没提交的改动：服务自动提交进任务分支再验收合并，不再静默丢失，并在交回回报里说明；沙箱任务书里的措辞改清——提交照旧要，只是推送和建合并请求不用成员做。
- 派活建需求根后建活中途失败（成员档案渲染不出、规则文件装不下等）：空需求根立即关闭，不再留下开着却永远没人跟的空需求。
- 英文实例成员的开工提示明确用实例语言回报；`handover` 用法里的英文栏名与正文统一（current state / todo / decisions / conventions / notice）。
- `/webhook` 由服务直接答（不调模型、不花额度），并列进 `/help all` 和 `/help 定时和外部事件`（主人私聊）；`/help` 首屏不变。
- 主控的花名册（`tasks.py member --do list`）在成员名字后面带上主人加的别名，主人叫别名时主控知道是谁；没有别名的不多写。
- 主控当场敲的服务命令没办成时，只说给主控自己听的注记不再附给主人：以前主控回一句“收到”，主人会收到“（用法：tasks.py tree [短名#R]。）”“（没办：只收主会话自己用 Bash 跑的命令…。）”这类命令行碎片。现在按结果上的结构化标记认（参数写法错、命令不是主会话自己用 Bash 跑的或这一轮已收尾），不按文字猜；主人该看的失败（合并预演被拒这类）照旧附上。
- 上手向导不再写用户级的 `~/.lark-cli/config.json`：飞书应用配置写进实例自己的目录（`<实例>/state/lark-cli/`），服务起 lark-cli 时都带上它。本机的 lark-cli 可以照常给别的程序用，用户级的配置不读、不改。老实例升级后行为不变（仍用 lark-cli 自己的缺省配置），迁到实例里的办法见 docs/setup.md 第 4 节；新实例建完后向导会提醒在实例里登一次主人用户。
- “存档后清”列进 `/help 看进度` 和 `/help all`（主人私聊）。
- 主控回复里的 @所有人、Markdown 表格和小标题在投递时改成纯文字，并在回复末尾说明服务改过排版；代码块里的内容不改。
- 主控聊天一轮里单条 shell 命令超过 `chat_command_timeout_min`（默认 5 分钟）仍无结果时，服务停掉这一轮并提示把长活转交后台任务。
- 主控把当前看板没有的任务说成“在做”时，服务在回复后附一句更正。
- 成员交回写“测试/验证通过”，但这一轮没有测试或验证命令记录、服务也没有验证命令可复跑时，这句话标成“未经服务复跑”。

### 修复
- agy 走 ACP 时，带权限范围又给了 shell（Bash）的成员以前建得成，派活时才失败（“agy ACP 不能改写 shell…SHELL_BOUNDARY_UNSUPPORTED”）。现在建成员和改范围时当场拒，说清两条出路：去掉 Bash，或把 `tasks.agents.agy` 的 transport 配成 stream-json 并重启服务。
- agy 走 ACP 的成员第一件要写文件的活：钩子的“放行”以前被 agy 当成自动批准，工具不经 `session/request_permission` 就执行，服务只能取消整轮、换 Claude 接手。现在 ACP 下护栏放行译成 agy 认识的 `force_ask`，工具调用都回到服务按同一份护栏当场判过才执行；会话被用户级配置或旧会话带进 accept-edits/plan 模式时，开工前先钉回 default，钉不回去就不发任务。
- 成员范围-工具写 `Bash(git:*)` 这类带限定的 shell 时，限定以前不生效：护栏只判“有没有 shell”，实际给了整个 shell（agy 走 stream-json、范围写 `Read Write Bash(git:*)`，派活后 `ls -la` 照样跑）。现在真按前缀拦：Claude Code 原生认这条规则；agy、ZCode、Devin、Pi 自己不认，由实例护栏把整条命令逐段核，不在限定里的当场拦下，并说明是哪条限定、哪一段越界。适配器能力表加了“shell 限定能执行”一项（五家如实填）；不能执行的家建成员、改范围时带限定的写法当场拒（“<家> 不支持只给部分命令；要么给整个 Bash，要么不给”），已存档案派活时当没给 shell、不放宽成整个 Bash，并在决策日志和开工回报里说一句。
- 带权限范围的成员任务在 bwrap 沙箱里起不来（报工作目录不存在）：沙箱原来不挂 `/proc`，Node 系程序没法靠 `/proc/self` 找工作目录。现在箱里挂一份新 proc（`--proc /proc`，只看得到自己的进程），`/proc/version`、`/proc/cpuinfo` 两个整机指纹盖住。
- 英文实例的旁听判断（决策点 `decide`）以前带不上守则：它只认中文节标题“群聊旁听”，英文守则里的 “Group listening” 一节进不了问后端的内容，只能按笼统的问题判。现在节标题按实例语言认（标题词登记在 `app/i18n.py`，两种语言的都认），英文实例照样按守则这一节问。
- 消息只有成员名字加冒号、没有正文（`成员名：` 后面没有正文）时，以前也被当成直达前缀送给成员；现在不算，照旧交给主控。
- 成员照说明书用 heredoc 交回（`tasks.py handback --task 短名#N <<'EOF'`，正文，`EOF`）时，正文里写到私密路径（比如引用了被拦的文件名），以前被隐私护栏整条当成读私密路径拦下（“Bot red line: This path can't be read…”），交不回去。现在通道命令的 heredoc 正文按交给服务的话处理，不当路径读：`<<'EOF'`、`<<EOF`、`<<"EOF"`、`<<-` 都认，几条通道命令连着写也认；heredoc 外面真读私密路径、结束标记后面接别的命令照拦。结束标记不加引号时 bash 会展开正文里的 `$` 和反引号（是真读），这种正文照旧按路径规则判。同一处的另一件事一并修：任务编号不加引号写成 `短名#N` 以前不被隐私护栏认成通道命令。
- agy 当成员时，干净的交回被拦在两处，现在都放行。一是交回命令的 heredoc 正文里有英文撇号（don't）时，以前被误判成要改 agy 的配置目录（“agy's configuration directories must not be modified”）：现在 heredoc 的正文当文字，不按 shell 的引号切；命令行上、正文里真提到配置目录的（包括引号拼出来的写法）照拦。二是 agy 报上来的工作目录被判成和服务给这一轮的工作区不一致（“the working directory reported by agy differs…”）：同一个目录的不同写法现在算一致，包括写成 `file://` 地址、软链、尾斜杠，以及按写法解析不出同一条真实路径、但设备号和 inode 相同的目录；报成子目录、上级目录的照旧拒。
- heredoc 的正文当文字，不再只限隐私护栏认出的通道命令。成员用 heredoc 交回、写提交说明时，正文里贴代码块（三个反引号）、`$(…)`，或者提到 `claude`、`.agents`、私密路径，以前被别的护栏当成命令扫到：设备护栏拦成“命令替换、命令里有 claude”（任务判 failed/BLOCKED），agy 的配置目录护栏拦成“agy 的配置目录不能改”，不可逆闸门、git、企微、lark-cli、命令规则和范围护栏也会照正文里的字拦。现在五家（Claude Code、agy、Devin、Pi、ZCode）走的每个看 Bash 命令行的护栏都先用同一份判法把行末 heredoc 的正文剥掉，只判命令本身：heredoc 之前那部分、结束标记之后接的命令里有要拦的内容照拦。几种正文不算文字、照旧整条判：没有结束标记的；结束标记不加引号而正文里有 `$` 或反引号的（bash 会展开，是真执行；说明书教的 `<<'EOF'` 不受影响）；操作符那一行引号还没闭合的；正文交给的不是“收文字的命令”的——只有本实例 `tasks.py` 的通道命令、`git commit -F -`、`cat > 文件`、`tee 文件`（后面不接管道）的正文当文字，`$SH`、别名、`bash`、`xargs` 和别的命令整条照判。
- 英文实例里护栏的拦截文案中英混杂（ZCode 的 Read 拦截整句是中文，Write 拦截末尾带“被拦了不要绕路。”）。两个原因：任务在沙箱里起钩子时，英文词表目录 `texts` 没按白名单放回箱里，查 `texts/en.json` 的那部分文案全退回中文；沙箱外 `private_guard` 按真实路径加载 `wfpath`，`tr.py` 在 releases/ 下找不到实例配置，语言也退回中文。现在 `tr.py` 在同目录找不到实例配置时按环境变量 `FCB_CONFIG` 认实例语言，箱里放回 `texts`，五家（Claude Code、agy、Devin、Pi、ZCode）的每种拦截文案都按实例语言出；`projects.json` 形状不对那条里写死的全角括号也并进翻译。
- 定时运行、带范围的成员用的是独立 clone：`/task clean` 和 `tasks.py cleanup` 以前直接删它的目录，里面没提交的改动跟着丢了（工作树有 git 拦着，独立 clone 没有）。现在删之前在沙箱里问一遍，有没提交的改动就不删，回执里列出文件、说清怎么办。
- 带范围的成员在独立 clone 里写了文件没提交就交回时，以前服务不代交、回报也不说，改动只留在待清理的 clone 里。现在和普通工作树一样在沙箱里代交进任务分支、拉回主仓库，并在回报里注明；代交不了时说明改动还在哪个 clone、哪一步没成（人话加一句 git 原话）和下一步，可用 `/task clean 短名#N 存档后清` 取出。服务代交、存档提交和换人前的 wip 存档不再跳过仓库自己的提交钩子或签名要求；仓库要求签名而本机签不了时按失败原因说清楚。
- `tasks.py cleanup` 因为没提交的改动删不掉工作树时，回执里是 git 原话（`…use --force`），这个命令却没法带 `--force`。现在列出是哪些文件，说清两条路：先提交再清，或者请主人用“存档后清”。
- 检查智能体版本时建的探针工作区（临时目录下的 `yb-guard-*`）用完一直删不掉，越积越多：探针工作区里有它自己建的 `.git`，安全删除按“像仓库”拒删了。现在服务给自己建的探针工作区打归属标记，用完只删带标记的；普通仓库根照旧不删。升级前已经积下的没有标记，要手工清（`rm -rf /tmp/yb-guard-*`，先确认没有服务在跑探针）。
- 上手向导和 `/agents drill` 判登录：Claude Code 已登录时 `claude auth status` 给的是 JSON（`"loggedIn": true`），以前只认首行文字，已登录也被说成“装了但没登录”。现在 JSON 优先、文本兜底，五家用同一个判定；输出格式认不出时说“看不出登录状态”，不再说“没登录”，也不叫人去登录。Devin 的登录状态认不出时照样不列模型，原因里带上它输出的末尾。
- `/agents drill pi` 只回一句“在演练”就没有下文：Pi 的护栏自检在拼环境时出错（`YB_HOOK_LOG` 给了两次），后台线程崩掉，错只留在标准错误里。现在演练里任何一步出错都回主人一条“<家> 演练没做完：原因”；这个错同时打着 `/agents update pi` 和升级后的自测（Pi 一家崩，五家的报告都没了），一并修好。
- 探测登录状态的程序起不来（找不到、没有执行权限、一起就报错退出）时，上手向导和 `/agents drill` 以前只说“看不出登录状态”。现在说“<程序> 起不来：原因”，程序好好答了、只是读不出登录不登录才说“看不出登录状态”。
- 沙箱有个口子：PATH 上的工具链落点在凭据目录下（`~/.ssh/tools`、`~/.config/<凭据目录>/tools` 这类）时，带权限范围的成员和定时运行在箱里读得到同目录的 `secret.txt`、`token.txt`。原因是私密路径只在凭据目录位于放回目录之下时才盖，放回目录在凭据目录里面时不盖，底座盖掉的家目录被放回了这一截。现在放回清单（PATH 目录、包根、安装根、软链落点、中间链）里任何一项等于或落在私密路径（实例 `private.paths`、内置凭据目录清单、`credential_paths`、实例 state）之内的一律不放回，这个工具在箱里就用不了；任务的沙箱、钩子改写 shell 的箱、探针的箱三条路一样。箱搭成后给主人一句人话：“<工具> 装在私密目录 <目录> 下，带范围的成员在沙箱里用不了它；要用请装到别处”（同一个任务只说一次）。装在普通目录的工具照常能用。
- 对没开工、没有分支和工作区的任务（需求根这类）发 `/task clean 短名#N 存档后清`，以前回“服务内部出错了”。现在人话拒绝：“这件还没开工，没有工作区可存档”。
- 换人前存下的 wip 提交短哈希以前只写进给新负责人的交接提示，主人用 `/task 短名#N` 看不到旧改动在哪。现在记进任务记录，`/task 短名#N` 的详情里带一行（wip 提交的短哈希和任务分支）；额度用完自动换家时也一样。
- 成员用 Write、Edit 写文件时，正文里写到一个私密路径（比如把被拦的文件名记进笔记），以前被隐私护栏当成读私密路径拦下（“这个路径在当前场景不能读”）。现在写入类工具只看写到哪：目标路径是私密路径（含软链落点）照拦，正文是文字，里面提到不算；Bash 命令行照旧按文字判。
- 智能体没起来就退了（比如 ZCode 在沙箱里缺程序、起不来，一次模型请求都没发出去），任务的失败回报以前说“多半是模型拥堵，重试用完了”，照着模型去查查不到。现在一次模型请求都没发出去就退了的判成没起来，原因带上这一轮标准错误的最后一句；真发过模型请求、中途断了的才说拥堵。Devin 的事件里原来没有模型请求的计数，补上（出过文字、调过工具都算模型答过话），不然真跑过、中途断了的也会被说成没起来。
- 英文实例的几处回执标点不对：失败回执里权限的服务注右括号是全角（“(some operations were blocked by permissions: Write）”）；建成员的回执一句一句接起来，句子粘连（“session: continue.Permissions: …”）；护栏拦截的原因没带句末标点，直接接下一句（“…approved read boundary If you're blocked…”）。现在都按实例语言拼：括号按语言取，原因缺句末标点的补一个，两句之间留多少空看句末标点（英文句号后面加一个空格，中文句号后面不加；中文实例以前是“…读边界里。 被拦了不要绕路。”，私密路径的拦截“…不能读。 私密资料只在主人私聊里能碰”是同一类，一起改）。
- 英文实例建成员并开线时，回执里线的类型还是中文（“Now owns the 常驻 line”）。现在线的类型显示按实例语言出（resident、versioned）：建成员回执、开线回执、`tasks.py line --do list` 的线清单都改了；存盘的值不变，输入时两种语言的写法照旧都认。

## [5.8.0] - 2026-12-12

这一版加成员别名、事件形状录制和回放，五家智能体的权限判定拉齐，必须给主人看的失败不再被主控的话盖掉。升级不用等任务跑完，没有人工步骤；事件形状录制默认关。

### 新增
- 实例可把 `event_recording.enabled` 写成布尔 `true`，把真实渠道事件按脱敏形状录下、导出成 fixtures，并在测试里回放，覆盖缺字段、引用附件、卡片点击和群里多人 @ 的形状。所有 ID 整体换稳定假值，卡片动作值里用户可控的键也换假键；导出按服务处理方式去重（正文和不同斜杠命令不并掉），并再扫一遍疑似真实值和键名。
- 事件形状录制有大小上限和轮转：`event_recording.max_bytes` 默认 8 MiB，`rotate_files` 默认保留 1 份，不覆盖旧文件；保留位置满了停录并在 `/status` 提示，导出或清理后下一条自动继续。录制打开时 `/status` 也有一行提示。
- 导出的事件形状用 `roles` 标出哪个假 ID 是主人、哪个是机器人（录制时就只记散列假值）；测试回放前会换成当前实例的同角色假 ID，群消息里的 @ 能按真实入口认出来。
- 成员别名：主人在私聊里发 `/member alias 成员名 别名`、`/member unalias 成员名 别名` 给在岗成员加、删别名。叫成员的名字或别名都认到它（直达、`/talk`、命令里写成员名的地方），`/members` 和成员详情里列出别名；别名跟在岗成员名字、别的别名、项目名撞了当场说清，成员退场别名失效。

### 变更

- 带权限范围的成员（或定时任务）用改文件的工具写项目外的路径（如 `~/.bashrc`）：以前钩子层放行，Claude Code、ZCode、Pi 靠沙箱拦下，不进沙箱的 agy、Devin 就真写成了。现在五家在钩子层同拦，回执写明是权限范围没给这个路径、要写项目外的文件请创建者改范围；有沙箱的照旧进沙箱。带范围的权限只许写工作目录和项目仓库，范围-读批了的目录也只能读。默认权限（没有成员级边界）不变。
- 角色禁用了 shell（`禁用工具` 写 Bash 或 `shell.exec`）：五家一律连跟服务说话的通道命令（本实例 `tasks.py` 的 handback、progress 这类）也拦。以前 ZCode 还放行这几条命令本身，Claude Code、agy、Devin、Pi 都拦；现在 ZCode 跟它们一致（议题 #199）。内置角色都不禁 shell，出厂碰不到。
- 角色的 `禁用工具` 写成能力名或组名（`fs.write.file`、`fs.edit`、`fs.read`）：以前只有 Claude Code 不拦（原生只认工具名）。现在写进 `--disallowedTools`、`--disallowed-tools` 之前翻成工具名，五家同拦。

### 修复
- `event_recording`、`ambient` 等对象配置节整节写 `null` 不再让服务启动时报错：按没写处理，用默认值；同类的 `context`、`routing`、`tasks` 和渠道子节一起处理。
- 事件形状录制文件写不进去（路径被换成目录、没有写权限）时不再装作还在录：停录、日志记一次不带事件内容的错误，`/status` 说明消息收发不受影响；写好位置后下一条事件自动继续。
- 导出事件形状去重不再把“主人 @ 机器人”“同事 @ 机器人”“@ 别人”并成一条：形状键计入发送人角色（主人、机器人、其他人）和 @ 对象角色；假 ID 的具体值仍不算新形状。
- 录制时不止卡片动作值：消息正文或序列化内容里用户塞进去的 JSON 字典键也当场换稳定假键，不再等到导出时才拦；平台和按钮协议要读的固定键保留，回放不受影响。
- 换智能体后权限不一致的一处：私密路径（`private.paths` 里的目录、实例的状态和日志）用 agy 列目录、用 Claude Code 或 Devin 读 notebook 时，以前不被私密护栏拦，换成读文件、搜索就拦。现在几种读法都拦。
- 主控当场敲的服务命令没办成（比如项目合并预演被拒）、或这一轮里有必须给主人看的失败时，主控重写改口只回一句"收到"也不再瞒住：失败和原因照实附在给主人的话后面，中英实例都是；只有主控逐字带上服务那句主人版原因才不重复附（宁可偶尔重复，也不漏）。给主人看的失败原因不再夹着写给主控的 tasks.py 命令行，只说原因和主人能做什么；英文实例上原因不再被全角括号句号包着，成员档案、定时任务、评审范围、升级进度几处写死的全角括号同样按实例语言走。
- 排队原因两种语言都是人话：英文实例不再显示一长串内存数字（"waiting for memory"一类），数字只在 `/why` 详情里。
- 成员自己写的自定义返工原因（如"原因：方向做错了"）记成它自己一类，不再被吞成"还没标原因"。
- 英文实例几处照英文说明书写的写法服务不认、或把机器类别中文原样摆出来：`/tasks` 排队原因“等额度恢复”按英文显示；方案正文误写 `budget:` 等英文参数行会退回成对应 `--` 参数；交接写 `current state:`、`todo:`、`decision:`、`notice …:` 会正确进档案；看板终态“完成/没做成”按英文显示且不再拿显示词回比；派活或改依赖照英文提示写 `none` 会归一成“没有依赖”，不再当成一个名叫 none 的前置；状态损坏这类必须给主人看的失败原样透出时，英文实例不再包中文括号句号；自定义工作流路径经过软链接时，改法提示按结构化原因码判断，英文实例不再漏掉“改成真实路径”的补救；自定义过返工分类的实例写 `reason: <分类>` 不再被当成没写原因。

## [5.7.1] - 2026-12-12

这一版只修一处显示：主人给成员改名后，列表里不再露出旧名字。升级不用等任务跑完，没有人工步骤。

### 修复

- 主人给成员改名后，`/team` 和任务里的事名还写旧名字（如“scrm负责人”）。现在都写成员现在的名字；退场成员名下的事不再列在 `/team` 里。

## [5.7.0] - 2026-12-12

这一版实例可以整个用英文：装的时候选 English，主人从安装向导到日常收到的话都是英文，智能体照英文说明书写的英文写法程序都认；中文实例一个字不变。升级不用等任务跑完，没有人工步骤；已有的中文实例想换英文，在 config.json 写 "language": "en" 后重启，老状态照常可用。

### 新增
- 英文实例从头到尾能用英文：`setup.py` 向导（交互和 `--answers` 里的 `language: en`）、`/help`、`/status`、`/tasks`、`/why`、停工复工、主控和成员读的说明书、守则、角色模板、内置工作流都是英文，实例 `config.json` 的 `language` 写 `en` 即可。
- 智能体照英文说明书写的英文，程序都认：命令的可选值（`task --do handle`、`send --kind question`、`--template worker`、`--session continue`、`--role developer`、`--workflow builtin` 这些）、时间表（`every 30 minutes`、`once …`）、投递目标（`owner`、`coordinator`、`member 名字`）、方案第四栏（`check: <reason>`、`separate: <reason>`）和任务书小标题（`Verified:`、`Boundaries:`、`Acceptance:`、`Hand back:`），存盘还是原来的中文系统词；中文写法照旧认。
- 回复里的方括号标记中英都认：`[dispatch]`、`[instruct]`、`[withdraw plan]`、`[ack i1]`、`[doubt i1 reason]`、`[no reply]`，英文实例给智能体看的提示里写的就是这些英文写法。
- 术语统一成 coordinator / owner / lead / member / direct message / worktree；英文实例里以前夹着中文的地方（消息头、任务的成员和角色一行、`/status` 的在跑和停工两行、任务提示里的硬规矩一节）改成英文。

## [5.6.0] - 2026-12-12

这一版一个项目可以挂多个仓库，多余的负责人自动退场；主人批准读文件后，智能体能分页把整份长文档读完，不再被截成一截；个人场景改成主控照着办的菜谱，自带的模式包删掉；各种 Linux 上装和升级之前先查系统前提。升级不用等任务跑完，没有人工步骤。

### 新增
- 一个项目可以挂多个仓库。主人私聊链上的主控可用 `tasks.py project --do merge/move-repo/withdraw/split` 合并项目、挪动仓库、撤销项目、把合进来的仓库拆回去；不带 `--confirm` 先列完整预演，执行后旧编号照样能查能回，任务、定时和触发记录的项目名不改写。合并后多余主负责人自动退场或活完自动退，权限会变宽的线和触发器先停掉并告知主人。
### 变更
- 模式包这一套整个删掉：`tasks.py pack`（校验、出启用计划）、`app/packs/` 样例、`docs/packs.md` 规范和主控专用的“模式包”说明都不再有。
- 个人场景改成给主控看的菜谱，在 `app/docs-agent/recipes/`：默认分工、Gmail 摘要、邮件提醒、X 提及、Cloudflare 扫密钥、PR 摘要。跟主控说一句要什么（比如“每天早上给我一份 Gmail 摘要”），主控报一遍要建什么、缺什么，说行就照菜谱建成员、挂定时；缺能力时直说还没接什么，不装、不建账号、不登录。说“不要了”就照“怎么收掉”停定时、退成员。主控用 `tasks.py docs recipes/<菜谱名>` 读一页。

### 修复
- lark-cli 输出不是字典（比如 null、数组）时，飞书任务同步和看板不再崩：按一次失败处理，日志写清是哪个接口。
- 升级回执不再每次把同一批“守则没合进的地方”重报一遍：守则模板的改动跟你改过的地方撞了、没合进去的那几处，只在第一次出现时报，以后升级只报新出现的；全量还留在生成记录里，`/status` 里常年有一行“守则还有 N 处没合”。没有新出现的、这次模板有改动时，回执改说“能合的都合了”，不再说“已合进”。升级中途断了重跑、退回上一版再升，都不丢也不重复。
- 成员已批的项目外权限跟它当下的有效权限一个口径：成员把范围改小（批过两个 MCP、后来只要一个）以后，`/perms` 和成员档案（`member --do show`）不再把批过却不再生效的那项列成“已批”；把范围改小就是收回，以后再要得重新批。`/perms revoke` 收掉一项以后，成员档案里它还想要的那项写明是“想要但没批、不生效”，不再看着像有。
- `/members` 不再把主人自己起的名字当成服务起的占位名：以前名字只要以“负责人”“-S2”“-lead”结尾（主力负责人、销售-lead）就被提示“起个名字”。现在只认服务自动起的那几种（`<项目>负责人`、`<项目>-S<N>`、`<项目>-lead`，`<项目>`是它自己项目的短名）。
- `/perms revoke` 少写主体或序号、序号不是数或写错了编号，或者 `/perms` 后面写了别的小命令，原来这句话会漏给主控会话去答；现在服务当场回写法，并列出现在能收回的每一条和它的编号（跟 `/perms` 里一样，照着抄就能收回）。同样当场回用法的还有群里只发 `/bind`（回要写项目短名、列出现有的项目）和只发 `/why`。
- 让智能体读一份长文档不再被截断：主人批准读文件后，智能体用 `tasks.py grant --do read` 一页页读完整份（每页不超过 24KB，能按偏移、行数、关键字、时间过滤），批完服务叫醒的那一轮就能接着读，不用主人再说一句，中途服务重启也一样；过期、`/reject` 收回、别人的会话都读不到，每次读都记审计。主控自己说“我把全文再发一遍”不再被“不要让主人再发一遍”的硬拦误拦。英文实例的申请卡片和回执都是英文。
- 成员的权限收回以后，它名下定时和触发器的运行原来照旧带着旧权限（范围文件停在批准那一刻）。现在每次触发开工那一刻，按成员当下的有效权限现算这一轮的范围：批下来的新权限下一次运行就用得上，收回的、撤掉的下一次运行就没有了；正在跑的那一轮还按它开工时定下的范围跑完。投递目标不是权限，照旧不动。
- 老实例顶层退役的软链（模式包删掉后留下的 `pack.py` 断链）升级时清掉，重跑 `scripts/setup.py` 不再被当外来软链拦；同名实文件和指向别处的软链不动。
- 主人批给成员的项目外权限（MCP、项目外读、设备、动作）收得回来：`/perms` 列出每个成员已批的项，`/perms revoke 成员 序号` 一句话收回，下一次定时和触发器运行就没有了；别的成员不受影响。主控链上 `member --do set --mcp 无`（无/默认/空）把这一类清空，不再回“没写要改什么”；普通成员只能收窄自己的权限，加宽、动别的字段、改投递目标都拒绝。
- 建成员回执里“线没开成……”这句自己成句，不再和后面的“权限：”粘在一起。
- `/stop`、`/resume` 后面写 全部、所有、all 现在和不带参数一样，对全部项目生效；以前回“没有项目 全部”，停工的活复不了工。
- `state/projects.json` 写坏（不是 JSON，或 repos、aliases 的形状不对）时主人在私聊派活：当场回哪份文件坏了、怎么修、活没派出去，盘上不再留下建了又关的任务；以前只收到主控的一句“收到”。同一份文件坏着时，合并、挪仓库、撤项目的预演和确认都先拦下并点名文件。
- 撤掉项目再同名重建后，`/team` 和 `/tasks` 一样不再带老项目的事；多仓库项目把主仓库挪走后，`/projects` 里这个项目的成员数照旧。
- Linux 安装和升级先做系统前提预检：Python 低于 3.9、机器上已有的 Node.js 低于 18、缺 `git`/`bwrap`/`systemd-run`/`tzdata` 时，一开始就用一句话说清缺什么、按 Debian/Ubuntu 或 Rocky/Fedora 怎么装，不再生成到一半或升级后才坏。`docs/quickstart.md` 写明六个 Linux 系统的支持矩阵。Python 3.9 下渠道能力表不再因类型注解语法起不来；Debian 12 自带的 tarfile 没有 `filter` 参数时升级回滚也能用。生成实例执行 npm 时只认 PATH 绝对项解析出的真实路径，不再按名字落到相对目录里的程序。
- 任务来源（origin）只有一个构造入口 `tasks.origin`：渠道、私聊还是群必填，类型不对当场报错。外面来的数据（事件、老记录、命令行、webhook）先经 `origin_place` 补齐并记决策再进构造（`origin_from`），缺字段不再丢话；`tasks.create` 落盘前一律补齐，定时任务 creator、盯着的工作、需求根同。读来源只经 `origin_place`。认不出的 chat_type（不是 p2p/group 的词）又不能从会话键看出是私聊的按群补，不按私聊——私聊意味着更大权限，认不出不能往宽处猜。来源点名的渠道没登记时按主人私聊投递并记决策。`tests/test_origin_ratchet.py` 用 AST 盯绕开漏斗直读来源字段、手拼来源字典的位置，登记只许减。

## [5.5.3] - 2026-12-11

### 变更
- 主人和主控私聊回话更快：私聊里常驻一个 Claude 进程，同一个会话接着聊不用每条消息都重新启动（2026-12-11 实测启动约占 3 秒）。闲置 15 分钟收掉，`chat_keepalive_min` 可改，写 `0` 关掉；全实例最多 2 个，机器可用内存低于 2GB 不留。群聊、旁听和别家智能体照旧一轮一个进程。守则、设置、模型、会话号变了就换新进程；两轮之间这个进程没有身份；中止、超时照旧杀掉整个进程树。每轮步数上限按每条消息算，不累计。
- “在想”的表情改在后台发，不再挡住回话（飞书私聊里约省 0.6 秒）；中止、额度用完、出错都会撤掉。
- 日志每轮的 `turn-ms` 一行多五段：`reuse`（1 是接着用了常驻进程）、`ctx`（取前文）、`init`（起进程）、`model`（等模型开口）、`card`（首字到卡片可见），没有的记 -1。
- 自带的“软件工厂”模式包和“模式包跟上游”功能移除，`/packs` 命令没有了；老实例 `state/updates.json` 里残留的 `packs`、`packs_last` 下次写更新状态时自动清掉。

## [5.5.2] - 2026-12-11

### 修复
- 飞书任务的开始时间、任务数、花费等汇总不再随服务重启来回改、刷“任务时间变更”通知：还开着的飞书任务记录汇总时按整组（同方案、同任务、同来源消息）算，早就结束的成员从内存任务索引补齐，不扫盘，空闲省电不变；同一个值（时间、说明、自定义字段）和上次写的一样就不再 PATCH，别处签名算错也不会刷通知；已经结束很久的方案重启后不再重写。
- 5.5.0 起飞书任务做完后停在“正在处理”、收不了尾的也一并修好。

## [5.5.1] - 2026-12-11 **需要人工步骤**

### 修复
- 配置要用飞书共享网关但用不了时（没有 Node 18+、依赖或凭据不齐、连续急退），不再静默退回 `lark-cli`：启动日志写一行 WARNING、`/status` 多一行、同一原因私聊主人一次，都说清原因和怎么补。早于 setup.py 向导的老实例升 5.5 后缺主应用凭据文件 `state/feishu-credentials.json` 的情形，按提示在源码目录运行 `python3 scripts/setup.py` 重填飞书 App Secret 或自己写该文件即可；`channels.feishu.transport` 明写 `lark-cli` 时不提示。
- 启动日志里的渠道清单不再把飞书写两遍（飞书任务同步线程记成 `feishu_task`）。

## [5.5.0] - 2026-12-11 **需要人工步骤**

这一版飞书默认改走共享网关（一个长连接进程收发所有配置的飞书应用），聊天回复边写边出，成员可以绑定自己的飞书机器人；负责人任务不再被单任务预算中途截停，bot 空闲时不再反复读盘，已结束任务的原始日志压缩归档；`/upgrade` 的目标提交 CI 全绿时只跑冒烟，实例属主也能在本机命令行发起升级。这一版升级不用等任务跑完。要人看一眼的只有一件：想用共享网关，机器上要有 Node 18+ 并能联网装依赖；没有也不影响升级，会自动退回旧的 `lark-cli` 方式。

### 新增
- 飞书聊天回复默认用流式卡片边写边出，结束写上最终全文；主人和成员的消息进智能体前先贴一个“处理中”表情。`/status` 多一行最近 20 轮“收到→表情、收到→首字、智能体结束→发出”的中位数。不想要流式，在 `channels.feishu.stream_reply` 写 `false`。撤回的消息不再被当作前文。
- 成员可以绑定自己的飞书机器人：主人私聊这个机器人、在群里 @它，等同直接对这个成员说话；成员回话、任务回报、表情和卡片都从同一个机器人发出。这是可选配置，不配时和以前一样只有主机器人，办法见 [docs/members.md](docs/members.md)。
- 实例属主在实例所在机器上可以运行 `python3 <实例目录>/tasks.py upgrade` 发起升级：和 `/upgrade` 走同一条升级流程，进度和结果发到主人私聊并标明来自本机命令行，已经在升级时会拒绝。成员和任务的沙箱不能用这条命令。

### 变更
- 飞书传输默认改成共享网关：一个 Node 进程用官方 SDK 长连接收主应用和配置的其他应用，发消息、回复、表情、取历史和卡片更新不再每次起 `lark-cli`；点卡片按钮时同步应答“已收到”，权限审批卡的按钮同步置为“处理中”，其他卡不预先禁用按钮。生成或升级实例时在 `channels/feishu_gateway` 里 `npm ci --omit=dev` 装锁版本依赖；离线、没装 Node 18+ 或网关进程连续急退（含 `ready` 后一分钟没连上）会退回旧 `lark-cli` 传输，只私聊提醒一次（可用 `channels.feishu.gateway_fallback=false` 关掉退回）。要继续用旧方式，在 `channels.feishu.transport` 写 `lark-cli`。同一应用任一时刻只允许一种接收进程，成员和任务里自己跑 `lark-cli event consume` / `event _bus` 会被拦下。
- `/upgrade` 先核目标提交的 CI：全部通过（`updates.ci_check` 指定的汇总检查是 success，默认 `ci-ok`），或目标提交已有正式 Release 时，只跑一组一分钟内的冒烟测试，不再在本机重跑全量；CI 没过会拒绝升级，查不到 CI 或冒烟文件不全时照旧跑全量。升级进度分阶段汇报，同一步 5 分钟没进展会说明还在等什么。
- 负责人（项目主负责人，或名下有线、能带下级的成员）的任务不设单任务预算：不会花到一半被截停，花费照常记录，由账号级的额度提醒和暂停管。升级前已带检查点的负责人任务，下一次开工会清掉。
- 普通任务没明写预算时，检查点固定用 `tasks.budget_default`（默认 20），不再按同类任务的历史花费估计。`tasks.budget_factor` 删除，旧配置里留着不影响启动。`tasks.model_policy.escalation_budget` 只有 `xhigh_factor` 参与计算，旧写法里的 `model` 键不报错。
- 负责人拆完活要先自己派出去，交回时写清“已派出 N 件，等你定 M 件事”，不再把“建议开任务”当结论交回。
- 已结束的任务，原始运行日志压成 `stream.log.gz`，复盘、看板和花费估算改读永久保留的摘要 `stream.summary.json`；压缩包默认保留 30 天（`tasks.stream_keep_days`），过期只删原始日志、不删摘要。服务启动后分批补做老任务，不卡启动。

### 修复
- bot 空闲时不再反复读盘：模型清单和依赖清单按文件状态缓存，文件没变不再整读整解析（原来任务巡检一轮读清单 20 多遍、依赖清单几十遍）；看板只在活结束时读运行日志，在跑的活不读。
- 任务巡检和飞书任务同步改成一轮只读一遍任务记录（原来一轮把全部任务读 11 遍，再逐件读一次投递标记）。其他进程（`tasks.py` 命令行、在跑的任务）改了已结束的任务时，巡检要到下一轮才看到，最多晚 5 秒。

## [5.4.1] - 2026-12-10

这一版是线上热修：负责人之间交话起的任务，回报不再发不出去。`/upgrade` 直接升，不用做别的。

### 修复
- 成员之间交话（下级的定时日报、触发器的回报交给闲着的上级）起的那一轮，来源记全了：回报去处是主人私聊，并标明是成员交来的话。以前来源只有渠道，这一轮一开跑就失败（`KeyError 'chat_type'`），失败通知也发不出去，重试 20 次后丢弃，上级收不到下级的回报。读来源的地方统一走一个取值函数，升级前缺字段的来源按主人私聊处理并记一条决策；任务的话在来源会话重试到头时，丢弃前原样发到主人私聊一次。
- 临时成员直接接的一次性任务做完时，不再把无关的项目主负责人叫起来多跑一轮。
- 渠道登记表读不出来时，服务照常启动并报告问题（这版改动中途一度会让服务起不来，发版前已修好）。

## [5.4.0] - 2026-12-10 **升级会等任务跑完**

这一版把任务记录改成任务树：主人的原话进需求根，做完或做坏的节点能重做、能换人；收件箱分四类，取消时授权材料不跟着扩散。五家智能体的权限判定统一到同一份能力表，并修一处默认权限下的敏感路径读取问题。升级会等在跑的任务结束：任务树改了任务记录格式，跑到一半的任务不能带着旧代码继续。

### 新增
- 任务树：主人的原话逐字进需求根，工作节点挂在根下。成员在任务里用 `tasks.py tree` 看整棵树，用 `tasks.py need` 看原话、沿途追加和每句话的去向；主人用 `/task close 短名#R` 关一件需求根。根只存需求，不占成员名额、不开工、不进看板。
- 转交建需求根时必须写一句话目标；挂已有根写 `--need 短名#R`，成员名下已有根却不写挂哪根会被拒并列出候选。目标不能是问句、不能超过 40 字、不能照抄主人原话或它的前 20 字、不能带 `#数字`；服务不再拿主人原话当任务名。
- 直接对还没有需求根的成员说话，会先建一个未命名根，对话轮排在根下并显示“还没写目标”；补写目标（`tasks.py need --do goal`）以后才能在根下派活。
- `/task redo 短名#N [理由]` 重做已结束的任务或需求根：新节点照抄任务书、验证命令、角色、成员，带主人原话、没作废没转走的追加和上一份报告，不经过模型。做完的任务连着退回两回时，新节点自动升一档。根被重做后，旧根下已结束的子树改挂到新根，之后对旧根说话会转到新根。
- `/task reassign 短名#N --to 成员名` 换人：没开工的直接换成员，成员档案、权限范围和用的智能体在第一次开工前按新成员重算，权限不比原来宽；开过工的旧节点停下，新节点交给新成员。上级成员只能重做自己子树里的任务，不能换人。
- 取消任务时，它下面还活着的子任务一起取消并在回执里列出来；已经结束的子任务不动。
- 成员多了 `tasks.py history`：看自己名下任务的历史（编号、标题、当时用的智能体、起止时间、结局）；带 `--task 短名#N` 看那一件的主人原话、交给主人的回复、交接记录和交回总结。成员换智能体时，服务自动写一条交接，换完以后第一次开工的提示带上，范围里没有 Bash 也能查。
- 飞书消息里的文件、图片会下载到实例 `inbox/`；触发消息是回复或引用另一条消息时，被引用那条的附件也下载（只这一层，最多 4 个，其中一个不超过 30 MB）。主控转交、成员直达和派活建任务时，附件拷进任务工作树的 `_tmp/附件/`，第一条提示写明位置；附件不进 git，主人私聊里的附件只给主人私聊发起的任务。企微只能下载触发消息自己的附件，被引用那条带附件时写明取不到。

### 变更
- 收件箱条目分四类：主人需求、上级指令、授权材料、服务恢复。取消时只转主人需求和上级指令，先转给同一件需求下的活节点，没有才起一轮续办；授权材料、恢复类和升级前没分类的条目留在原任务的收件箱，回执分开写清。授权材料不随重做、换人扩散，要用得重新申请。主控的 `instruct` 和 `handoff` 协调留言标成上级指令：取消时照转，但它们是留言，不进需求全貌。
- agy、Devin、ZCode 的工具名映射按真机探针落定；默认权限的非 Claude 成员只放行映射表里有的工具，表外工具一律拒绝。
- Claude、agy、Devin、Pi、ZCode 的读、写、搜索、跑命令、内部计划工具、角色禁用和实例 `deny_extra` 按同一份中立能力判定。未登记的浏览器、联网、MCP、子智能体工具在每家都拒绝；内部计划工具只认精确名，`command_status` 不能借参数夹带新命令；Devin 的 `request_scope` 按一次性边界申请判定，不变成永久放行。

### 修复
- 任务沙箱里，PATH 上的程序是软链、落点在 node_modules 包里的（npm 全局装的命令多是这样），现在把整个包根目录只读放回，程序不再因找不到模块起不来；软链直指带范围的包（`@范围/名字`）时只放回这一个包，不再放出整个 `@范围`。
- 任务失败回执分清“被隐私规则拦下”和“被权限范围拦下”，搜索根目录写在命令末尾时不再误报成权限拦截。
- 成员并发换智能体时只写一条交接；成员闲着时收到的留言照旧进留言箱，不因附件处理报错丢掉。
- 引用回复成员时，主人原话逐字送进收件箱；附件位置、没带到、没取到这些说明写在原话下面，不再改写原话。
- 服务替成员答进度只截整句纯问进度的话（如“进展怎么样”“做到哪了”“好了没”）。问历史、问内容、要它读记录，以及“现在做到哪了？顺便把结果发我一份”这类混合句，整句原样送给成员，不再只回一句进度、吞掉后半句；成员直达、引用回复、`短名#N` 三处入口同一个判法。
- 场景回放测试（自动党的一天）进仓库：从主人视角回放私聊派活、直达负责人、换智能体查历史、引用回复、附件进任务、取消和转交顺序、拦截回执、升级进度等真实用法和线上事故。发版前要求它全绿。

### 安全
- 修复 5.3.2 起默认权限的非 Claude 成员能用结构化文件工具读 `.env`、凭据目录、实例配置和实例状态的问题：这些实例通用路径边界现在不依赖成员有没有范围，也不等默认范围放行，五家同判；写实例目录和工作流根同样拦下。
- 非 Claude 智能体的 shell 拒绝规则按整条命令拆词逐段判定，`sh -c`、`eval`、命令替换和常见外壳里的命令也递归核；拆不开时失败关闭。翻译不了的 `allow_extra` 在生成或升级实例时直接失败关闭并列出规则，不再静默跳过。

## [5.3.2] - 2026-12-09

这一版拆开沙箱和权限范围，修默认权限的成员换了智能体以后读写文件、跑命令被拦（#199）；成员退场时，它名下的权限范围当场作废。另把自动评审、webhook 验签和云端克隆并到代码平台层，日常使用行为不变。

### 变更
- 默认权限（没写任何权限字段）的成员，任务现在也带一份“默认范围”：能用的工具不因成员身份收窄，也不加读限制。在 Claude 下行为不变：不进沙箱，读的范围不变，主人触发的 MCP 例外保留。
- 新写的成员范围文件多了能力字段（`caps`、`caps_catalog`、`profile`、`freeze_id`），旧的工具名单只留作对照；升级前冻结的旧文件不重写，照旧按工具名精确读，不放大。
- 成员退场（临时成员做完活自动退场也算）时，它名下的权限范围当场作废：范围底稿和各任务目录里冻结的快照都不再放任何工具和 MCP，只留交回、进展这类跟服务说话的命令。升级前已经退场的成员，留下的旧快照不回头改。已退场的成员也不再发新范围：它名下的任务重新开工、派活、触发器和评审都不开，按失败交回并写明原因（成员表文件读坏时一样；成员表里没有记录的旧任务照常开工，只是不补范围）。
- 自动评审合并请求、webhook 验签和 Devin 云端克隆改由代码平台层按平台能力做：GitHub 的验签、评审事件、评审动作样例和克隆地址都由平台适配器给。这是分层地基，现在只有 GitHub 一个平台，日常使用行为不变。

### 修复
- 默认权限的成员在 agy、Pi、Devin、ZCode 上干活时，读写文件、跑命令不再被“范围-工具：空”拦住（#199）：开工时只为搭沙箱写的空范围被当成了权限范围。升级前已经在跑的这类任务不用重启，下一次工具调用就恢复。成员自己用的智能体就是这几家时（比如从 Claude Code 换成 agy）也一样：默认范围不加读限制，放行的工具和 Claude 下相同。

## [5.3.1] - 2026-12-09

这一版修任务指令的执行顺序和取消后的接续；只开企微的实例能收到服务主动提醒。权限能力词表这版只打底，不改权限行为。

### 新增
- 成员权限的中立能力词表进仓库：把各智能体不同的工具名折成同一类能力，并保留旧工具名翻译。这一版只加地基，不改现有权限行为。

### 变更
- 权限请求按实际投递的渠道展示：企微来源的请求，只能投到主人的飞书私聊时也能用飞书卡片审批；文字请求超时后的补批提示发回实际投递的渠道（例如企微），不再固定发飞书。
- 服务主动发给主人的话不再写死飞书：只开企微的实例，服务主动私聊主人的提醒走企微；服务没心跳时，看门狗也经企微提醒主人。飞书独有的菜单、卡片和任务同步做成飞书渠道扩展。
- 权限请求和命令卡片改走渠道层的中立提问模型，卡片拼装收进渠道对象。这是分层地基；除上一条写明的投递变化外，日常使用行为不变。

### 修复
- 同一轮写下的命令按顺序逐条执行，不再按类型分批。先写取消再写转交时，转交不会抢先进旧任务的收件箱。
- 取消任务不再吞掉还没取出的指令：这些指令转给同一成员的下一个任务，没有下一个就新起一轮，并在取消回执里写明去向。为防止来回转移，同一条指令最多转一次；被这个保险拦下的会告诉主人。失败任务的未读指令留在原任务里，回执写明还有几条没办。
- 带协调内容的转交新起的任务用协调内容摘要命名，不再把主人原话误当任务标题；取消后续办的任务在原任务名后加“（续）”，避免撞名。
- 同一轮给同一成员写两条内容不同的转交时，两条都按顺序送到；去重只挡完全相同的重送。
- 飞书任务同步能区分取消和失败：取消或失败的服务任务在飞书标题前标注，并写一条原因评论，不再只显示成普通完成。
- 状态回执不再拼出“已已取消”这类重复状态词。
- 没在飞书开发者后台订阅菜单事件 `application.bot.menu_v6` 时，菜单的接收进程不再反复重连、不再刷 `failed_precondition` 报错：日志只记一条，`/status` 里提示“飞书菜单没订阅事件，见 docs/feishu-menu.md”。订阅并发布后重启服务生效。

## [5.3.0] - 2026-12-09 **升级会等任务跑完**

这一版把底层智能体程序的自动更新做成闭环，并补齐 Yonty Bot 自己和模式包的新版跟踪；决策点默认在本机判断，一批回执和界面改说人话。升级会等在跑的任务结束：后台任务找智能体程序的方式改了，并新增版本记录。

### 新增
- 模型策略进配置：`tasks.model_policy` 管服务自动定档和升档，不用再改代码。`tiers` 是档位链（1 到 4 档），`auto_roles` 是模型由服务定的角色，`cap` 是思考档的封顶，`opus_start` 是手写 opus 对哪些角色照写、别的角色改成哪一档（只管这一件事），`craft` 是画面活的起步，`craft_skip_roles`、`auto_up_skip_roles` 是哪些角色不做画面活起步、不自动升档（三件事各看各的键，缺省都只有评审），`escalation_budget` 是升档时按哪个模型估预算、升到 xhigh 再乘几。不写时和以前逐例相同，完整样例在 `app/config.example.json`，字段见 [docs/config.md](docs/config.md)。写错不拦启动：`/status` 和启动后给主人的第一条消息报哪个键错，这一段整段按内置缺省处理。云端任务不自动升档是执行方式的边界，不进配置。
- `tasks.auto_assign`（自动选智能体的候选、角色、前端和风险词表、风险分阈值、熔断数）：现在只校验形状，写了不生效，自动选仍按内置规矩；写错照样在 `/status` 报。
- Yonty Bot 自己有新版的提醒写全了：从哪版到哪版、这一版在更新日志里的前几条、升级等不等在跑的任务、有没有人工步骤，发 `/upgrade` 升。主人私聊的 `/status` 里也多一行“有新版 X，发 /upgrade 升”。每天查一次源码仓库的 `VERSION`、`UPGRADE.json`，查不到只记一条决策日志、保留上次的结果。
- 新开关 `updates.auto_patch`（缺省关）：开了以后，Yonty Bot 自己的补丁版在没有人工步骤、`UPGRADE.json` 不要求等任务（或者已经没有在跑的任务）、没有对话在用时自动走 `/upgrade` 同一条路（先跑全量测试，新服务起不来就回滚），同一版只自动试一次，升完或没成都私聊你。
- 模式包能记上游了：`pack.json` 新增可选的 `upstream`（上游仓库、目录、依据的版本、依据的上游文件和各自的哈希，写法见 docs/packs.md 4.4）。服务每天查一次上游有没有新版（跟查 Yonty Bot 自己的新版同一拍）：先跑这个包的自检（这个包的格式校验和 `tests/test_pack.py`），再核对依据的文件，都没问题才跟上；哪一步有问题都不动，私聊你并给 `/packs skip 包`、`/packs issue 包` 两个命令。`/packs` 只有主人私聊能用。`/packs issue 包` 生成议题草稿并私聊你，要你回 `/packs issue 包 send` 才提交到 `updates.issue_repo`，回之前谁都不提交。软件工厂模式包记了 pstack 0.15.51 和依据的 8 个文件的哈希。
- 底层 Agent 程序的更新闭环：`app/deps.json` 里写了独立目录装法的家（Claude Code、agy、Devin、Pi）有新版、这家名下没有在跑的任务时，服务自己把新版装进 `~/.local/share/yonty-bot/<家>/<版本>/`，按 `probe` 里写的顺序跑适配自测（版本号、`--help`、ACP 会话、护栏自检），全过才换；换完经在用的那条路再读一次版本号，不对就换回上一版。没过不换、不暂停派活，同一版只自动试一次。主人发 `/updates off` 之后只提醒。`/agents update 名字` 走同一条路。护栏自检 agy、Devin、Pi 做（Devin 经 `devin-acp`，Pi 经服务的护栏扩展），Claude Code 的这一版还没加。
- `/agents skip 家`：自测没过的那一版先不升，不再提醒、也不再自动试。`/agents issue 家`：生成一份议题草稿（只有哪家程序、从哪版到哪版、系统和架构、哪一步没过、演练命令、Yonty Bot 的版本；脱敏和模式包的议题草稿共用同一份，不各写一套），主人回 `/agents issue 家 send` 才用本机的 `gh` 提交到 `updates.issue_repo`。这几条都只有主人能在私聊里用。
- `/agents drill 家`：对在用的版本跑一遍适配自测，每一步逐条告诉主人，不装、不换。`/upgrade` 升完以后，对新服务里各家在用的版本各跑一遍，只报告。
- 配置 `updates.issue_repo`：议题提交到哪个仓库，缺省 `DwDestiny/yonty-bot`，改成空串是只给草稿。

### 变更
- 样例配置补上 `tasks.agents_order`（没配缺省智能体时按这个顺序找第一家可用的）、`tasks.resources.default_small_gb` 和 `team` 段，和文档里一直写的默认值一致；重跑向导或升级不改已有实例的这几项。
- Yonty Bot 自己的补丁版不再默认自动升，默认只提醒；要它自己升，开 `updates.auto_patch`。`lark-cli`、`wecom-cli`、`mcporter` 的补丁版照旧默认自动装。
- 软件工厂模式包的 `NOTICE.md` 里写的目录名改成包里实际的目录（`briefs`、`members`、`prompts`、`seed`、`skills`），原来写的是改写前的 `workflow`、`kit`。
- 智能体程序自动换版本：切换的那一刻这家有任务在跑（或查不了）就先不换，装好、自测都过的新版和自测结果留着（`/agents` 里写“已装好、自测都过，等名下任务跑完就换”），任务跑完以后下一拍直接换，不重装、不重跑自测；又出了更高的版本、或 Yonty Bot 自己升过级才丢掉重装重测，推迟不算“装过没成”。任务开工时记下用的程序路径，换了版本以后在跑的任务后面每一轮还用开工时那一份，新开的任务用新版——Claude Code 也一样（它的任务命令从此写程序的绝对路径）。
- 智能体程序自动换版本（第二轮审查后）：在用的独立目录版以实例状态文件为准，智能体登记表每次读盘取（任务 runner 是另一个进程，以前看不到服务进程内存里的登记表，换版后新开的任务还钉着旧版）；清理旧版目录时跳过还没结束的任务（等批、排队、在跑、等待）钉住的那一版，等任务结束了下一次清理再删，Claude Code 和别的家同一规矩；更高版本顶替“已装好待切换”时旧的待切换目录一并删掉，不再一代代积累。
- Claude Code 在用的那一版也记在 `state/agents-versions.json` 里（跟别的家同一份记录，上一版也记），智能体登记表读盘取：任务 runner 是另一个进程，以前靠服务起它时的 PATH 里排在最前的独立目录版找 `claude`。
- Claude Code 清理旧版本目录（只留两代）时，查不了还有哪些任务钉着旧版就这一轮一个都不删，跟别的家同一规矩；以前不在服务里用 `updates.py` 时当成没有任务钉着，任务钉住的那一版第二次换版就被删掉。
- 版本记录里在用的、上一版、已装好待切换的那一版都记程序的绝对路径和版本号（`state/agents-versions.json` 里各家的 live、prev、ready 的 `bin`；Claude Code 在 `state/updates.json` 里另有 `claude_v`、`claude_prev_v`）：回滚、任务 runner、清理旧版都用记下的路径，不按版本号重拼目录。以前 Claude Code 回滚时按版本号在版本根目录下重拼，上一版的目录不在那里就拼出一个不存在的目录：回滚“成功”了，新起的任务却找不到程序。老记录只有版本号的，读到时按约定的位置补上路径、写回一次。
- 版本目录（`~/.local/share/yonty-bot/`）是同一个系统用户下的几个实例共用的一份：每个实例在它的 `.instances/` 下登记自己（实例目录的真实路径）；登记着的实例不止一个（实例目录都还在）时谁都不删版本目录：不自动清理旧版本（私聊主人一次“同一用户下有几个实例在共用 Agent 版本目录，旧版本不自动清理”），同版重试不重装，装到一半留下的暂存目录也不清。只剩一个实例时照常。
- 查“哪些旧版目录被没结束的任务钉着”不再只靠 bridge 接的那个函数：没接上（不在服务里用）就自己读任务记录，口径一样。以前没接上当成查不了、一个都不删，Claude Code 被更高版本顶替的旧待切换目录没人删。
- 手动重试同一版时，这一版的目录被还没结束的任务钉住、是在用的或上一版、查不了，就不重装（说清等任务跑完再发一次）；以前先删掉这个目录再装，钉着它的任务下一轮就不是开工时那一份了。没被钉住的照旧重装：旧的挪开、新的换上正式的版本目录以后才删旧的。
- 体验批 D：花费检查点写清金额和估算依据，旧任务没记录就照实写没记录，不用现在的历史倒推；审批里的路径按受众分级显示，首屏不外露机器里的完整路径；审批失败、执行中断和升级结果写清状态、原因和下一步，不再外露异常类名。
- 体验批 E：不认识的斜杠命令当场说明并给相近候选，命令名大小写无关；`/decide`、复盘摘要、英文实例和首次欢迎改说人话；同事和群里用“主人”这个角色称呼，不再暴露主人姓名。
- 去私有：新实例的样例配置不再预填作者自己的目录，`add_dirs` 和 `private.search_roots` 缺省为空；仓库正文去掉内部名字。老实例已有配置不变。
- 渠道层和代码平台分层：渠道登记表、假 IM、发送走渠道对象，代码平台登记表和 GitHub / Codeup 适配器进仓库；这些是分层地基，日常使用行为不变。
- 判断后端（`decide`）没写 `backend` 时：jev 钥匙文件在、是普通文件、读得出非空密钥，照旧用 jev（钥匙配好的老实例行为不变）；钥匙不在才改用本机规则 `rules` 判断，不再每次判断报错退回。新实例的模板明写 `rules`，不受影响。选了 jev/openai/haiku 但钥匙或 Claude Code 不在时，退回本机规则的判断在影子记录里带 fallback 标记，`/decide` 单列“退回本机规则 N 次”；`key_file` 写得不对（不是路径）按没配好钥匙处理，`/status` 直说，不再抛异常。
- 建草稿合并请求、清理前查合并状态改由代码平台登记表（`app/platforms/`）按远端地址的 host 认平台，不再看地址里有没有 `github.com` 字样：host 不分大小写；`https://用户:令牌@github.com/…`、`…@codeup.aliyun.com/…` 这类带凭据的地址也照建，报错和输出只写 host，不带用户名和令牌；`my-github.com` 这种只是名字里带 `github` 的 host 不再当成 GitHub；`gh` 查合并状态回了看不懂的内容时当作答不了，照旧退回比提交记录和内容。远端是本地裸仓库、目录是 `…/github.com/<owner>/<repo>` 的，查合并请求照旧问 `gh`。

### 修复
- 权限执行：执行中和结果写不进去的请求不会再被重复执行；服务重启后把中断的请求标成“结果不确定”，告诉你核对后再处理。
- 同事派活的回报恢复投递；额度、审批、体检和安装回滚等回执不再把 Python 异常类名直接发给你。
- 模式包的上游版本号要校验了：`upstream.version_url` 取回来的必须是不超过 256 KB 的 JSON、`version` 写成 `x.y.z`。以前错误页里只要出现 `x.y.z` 就当真，跟到一个假的高版本以后，真实的较低新版不再提醒；现在错误页、纯文本、带奇怪字符的版本号、超大的响应都当查不到（记一条决策日志，记录不动），不挡后面的真实新版。
- 模式包的自检不往源码仓库里写了：以前跑自检会在源码树里留下 `tests/__pycache__/*.pyc`。现在跑测试不写 `.pyc`，临时文件放实例的 `state/` 下跑完就删；跑完核对源码树的 `git status`，不干净（跑之前就不干净的也算）或源码目录不是 git 仓库、核对不了，都当自检没过并说明是哪些文件。Claude Code 换新版前在源码仓库里跑全量测试，同样不写。
- agy 走 ACP 时，更新自检的探针起的是 `agy acp acp`（子命令接了两次），现在只接一次。
- Pi 的独立目录装法装完没读版本号就报错，从来没换成过。
- 发布源查不到时，把上次查到的最新版清掉了；现在保留上次的结果。
- `/agents drill 家` 做完把回执的返回值又当成一条消息发给主人。
- `/agents issue 家` 的回复里，草稿和后面那句之间是字面的 `\n`，没有换行。
- `/updates` 对 Claude Code 的新版提醒写着“发 /updates up claude 装”，其实它会自动换；现在跟别家同一句话，`/updates off` 之后才写要主人自己发。
- 自动换版本之前查不了这家名下有没有任务在跑时（没拿到查的函数，或者查的时候出错），原来当作没有在跑的；现在当作有在跑、这次不开始，并记一条决策日志（`/why` 看得到）。`/agents update` 和卡片上的“更新”遇到同样的情况也不开始，回话说清。
- 底层 Agent 程序自动换版本（审查后修了四处）：切换在用的那一份之前再查一次这家名下有没有任务在跑，有就不换、不算试过，等任务跑完服务自己再换；任务开工时记下用的程序路径，换了版本以后在跑的任务后面每一轮还用开工时那一份，新起的任务用新版。自测的版本号拿发布源给的目标版本当期望值，装出来读到的不是目标就不换。同一家同一时间只装一个（服务自动开始和 `/agents update` 共用一把锁），第二个入口回“正在更新”；“这一版试过了”在开始安装之前就落盘。议题草稿的说明只由写死的句子和安全参数拼，程序输出的原文不进草稿（用户名、群和用户的 ID、凭据路径、实例路径、家目录、聊天和任务内容都不带）。

### 安全
- 模式包的议题草稿脱敏补齐，和底层 Agent 程序的议题草稿同一套规矩：`Authorization: Bearer …`、`token=`、`key=` 这类后面的值整段遮掉（以前只遮到 `Bearer`，真正的密钥原样进草稿）；实例目录、源码目录连同后面的段整段换成各自的记号，以家目录、`/home/`、`/Users/`、`/root/`、`/tmp/`、`~` 开头的路径整段换成家目录的记号、不留后半段（以前只换前缀，`<家目录>/.aws/credentials` 这样的后半段照留进草稿），别的绝对路径、网址、`@用户名`、飞书的 ID 换成记号（以前 HOME 外的源码路径原样进草稿）。上游仓库的公开网址和依据的上游文件的相对路径照写。
- 模式包的议题草稿不再带自检输出的原文：说明只用写死的句子和结构化字段拼（自检没过是哪一项、退出码、跑了几个测试、几个没过），和底层 Agent 程序的议题草稿同一套规矩；原文照旧只私聊给主人，本机发 `/packs check` 能重看。脱敏的兜底集中成一个，并补上：单独出现的 `sk-…`、`ghp_…`、`AKIA…` 这类令牌打码，带空格、冒号、括号的绝对路径整段换成记号。
- 删版本目录的安全入口（`fsio.rmdir_under`）以前只查传进来的路径里有没有 `.git`，版本目录下一个软链接就能把要删的目录指进 `.git`，照删不误（自测没过的待切换版本清掉时会删了 `.git/objects`）。现在目标和根目录都先取真实路径再比：真实路径里带 `.git` 的、真实路径是仓库根、工作树根、裸仓库根的都拒绝、不删；要删的目标自己是软链接时只删这一个链接，不跟进去。
- 决策点钥匙写错位置或误写进配置时，日志和 `/status` 先脱敏，不外露密钥。

## [5.2.0] - 2026-12-08 **需要人工步骤** **升级会等任务跑完**

这一版加了安装向导，agy 可以走官方的 ACP 接口，智能体的权限改成只跟成员走。人工步骤两件，都是按需才做，不做也能直接用，见本节末尾。

### 新增
- 安装向导：克隆仓库后跑 `python3 scripts/setup.py`，一条命令装好实例。它按固定顺序走七步：选语言、检测本机装了哪些智能体、选主控、选飞书或企业微信并校验凭据、生成实例、体检、打印下一步（第一句发什么、三条常用命令）。哪一步没过就写清为什么、怎么办，修好按回车只重试这一步；智能体的登录还是你自己在终端里做，向导只检测、不替你登录，没登录的会列出你该跑的命令。输入 secret 时不回显，secret 也不进它的报错和输出。步骤见 [docs/quickstart.md](docs/quickstart.md)。
- 向导中途崩了能恢复，不留半个实例：文件先生成到实例旁边的暂存目录，全部成功才逐个换进实例。生成失败、换到一半失败、`Ctrl-C`、`Ctrl-D`、主动放弃，已有的实例一个字节不动，没跑完的退出码都是 1。换进实例那一下被打断（断电、进程被杀、终端被关），再跑一次同一条命令就自动回滚，不用手工修；Linux 上服务每次启动前也会先回滚。同一个实例同一时间只跑一个安装或升级，撞上了会说“另一个安装/升级正在跑”。重跑同一个实例目录时，现值作为缺省，没改的凭据不重写。向导不处理软链接：它要读写的文件和目录（`config.json`、守则、凭据这些）是软链接的，它在动任何文件之前就停下、逐条点名，换成普通文件再重跑；`_tmp/` 这类它不碰的地方不受影响。
- 向导的非交互模式：`python3 scripts/setup.py --answers 答案.json`，答案也可以从标准输入给（`--answers -`）。带 secret 的答案只收文件或标准输入，不收直接写在命令行里的 JSON，免得 secret 进进程参数和 shell 历史；某一步要准备几组答案时，把那一步的值写成列表，失败后取下一组、只重试这一步。
- agy 可以走官方的 ACP 接口（Agent Client Protocol）：在配置的 `tasks.agents.agy` 里写 `"transport": "acp"`。新装的实例缺省走它；升级上来的老实例没写这一项，仍走原来的 stream-json，行为不变。`/agents models` 里看得到 agy 当前走哪种。走 ACP 时模型和思考档用会话选项设置，设完回读核对，对不上就不发提示。ACP 的 agy 没有结构化输出能力，旁听这类要结构化输出的用途不会选它。

### 变更
- 智能体的权限跟成员走，不按智能体划：`tasks.agents.<家>.repos`、`roles`（早期试点留下的名单）停用，写了不再生效。一家智能体能不能接活、能不能当某个成员（含主控、负责人）的智能体，只看能力边界（本机可用、没暂停、规则装得下、用途撑不撑得住）；仓库和读写范围只跟成员已批的范围走。升级时从 `config.json` 删掉这两个键（回执里说一声），别的配置不动；`tasks.agents.devin.cloud.repos` 是云端机器要挂的仓库，不是名单，照旧有效。
- 没点名智能体、由服务自己挑活时，照旧只拿开发类的活；这是自动选的保守规矩，不跟名单一起删。点名一家智能体时，它的角色不再拦。
- agy 的思考档去掉 `max`，只剩 `low`、`medium`、`high`、`xhigh`（真 agy 只有这四档）。
- `/tasks`：成员的对话轮单独列成一组，一行写哪个成员、在跟谁说话、多久前动的，不再当成交付任务（不说“在干”、不带分支），时间一律写“5 分钟前”这种相对写法。
- `/task` 找不到编号时，先说找的是哪个写法，再列这个人在这个聊天里看得到的、最近动过的 5 个任务（短名#N 和标题），最后一句给 `/tasks`。
- `/task`、`/task info`：还没开工的任务不显示分支那一行（分支是开工时才建的），“从哪切出”不知道时只说合并到哪。
- 终端接手命令（进任务工作树、接着这个任务的会话）只在主人私聊里给出；同事和群里只说主人可以在私聊里拿到，会话号和工作树路径不外露。`tasks.py attach 短名#N` 是给主控用的只读入口：服务按来访的进程认出它是主人私聊里的那一轮才给，环境变量一个都不看，在终端里直接跑一律拒。
- `/why 短名#N` 先一句结论（在等什么、预计什么时候轮到它），再列这个人现在就能发的命令；内部怎么算的决策记录折在后面，只留最近 3 条，发 `/why 短名#N 全部` 才展开（最多 20 条，超了写明共多少条）。企业微信没有折叠，发 `/why 短名#N 详情` 单独看决策记录。
- 英文实例里 `/tasks` 的分组名和 `/task`、`/task info` 的各句标签走双语文案，不再夹中文；还没迁完：收件箱那几行、`/task` 的用法句，以及别的模块产出的正文（美元当量、检查点依据的理由、提问和进展的正文）。
- `/upgrade` 跑测试时，第一遍没过的测试文件单独重跑一次，重跑过了就算过，回执里提醒哪几个文件是重跑才过的；重跑还不过才停下。以前机器忙的时候偶发一次失败，升级就停在“跑测试”这一步、实例不动。仓库里几处按固定时间等的测试也改成按条件等。

### 修复
- agy 走 ACP 时按真 agy 的实际行为修了三处误拒和停止收尾（ACP 支持和这几处修复都在这一版里，没有单独发过版）：
  - 读工作区里的文件，真 agy 不问权限、也不过钩子；只按“有一步没经过护栏”判，会把这些读当成越界、取消这一轮。现在这类读由服务当场用同一套护栏事后判一次，过得去就接着跑；写文件、跑命令、读工作区外的文件和判不出路径的，照旧取消这一轮。
  - 答权限之前会查上级目录里有没有别人放的 agy 配置：仓库里的工作区查到仓库根为止，不越出去。
  - 不在仓库里的工作区（主控的对话）查到实例目录为止，实例目录上面主人自己的全局 agy 配置不算。
  - 停止或取消时，agy 回报“已取消”以后，服务先关掉它的标准输入让它自己退出，最多再等 5 秒，不退再杀整个进程组。

### 安全
- agy 走 ACP 时，一个工具能不能做只认服务自己当场判的护栏：每次权限请求，服务拿这次请求里的完整参数和自己知道的工作区、成员、角色，跑和钩子入口同一份护栏，护栏放行且不改写参数才允许。agy 会话自己能改的钩子记录不当放行的凭据。
- agy 走 ACP 时，钩子的判定改经一个 Unix 套接字报给服务，服务按进程凭据、进程树和钩子入口的身份核验来历：报“拒绝”只会多拒（同一个调用、或参数相同的调用之后再问也是拒），报“允许”只用来展示。读不到记录、命令拆不开、配置核对不出结果，都往严的方向走。
- agy 走 ACP 时，服务写进工作区的 agy 配置（钩子和守则）记下指纹，每次答权限前重算一遍：被改过就拒绝这次请求，并取消这一轮。有一步工具没经过钩子或权限链，这一轮停下，任务按缺省顺序换下一家可用的智能体接手。
- agy 走 ACP 时，每一轮收尾连同它逃出进程组的后代一起清掉。

### 升级说明
1. 升级会等在跑的任务结束。
2. 想让 agy 走 ACP（可选）：在实例 `config.json` 的 `tasks.agents.agy` 里写 `"transport": "acp"`，改完重启服务。不写照旧走 stream-json。
3. 原来靠 `tasks.agents.<家>.repos`、`roles` 这两张名单挡住某家智能体的：这两项升级时自动删掉，改用成员的权限范围，或在 `config.json` 的 `tasks.agents` 里把那家写成 `false` 关掉。

## [5.1.1] - 2026-12-08

### 修复
- 升级时跑的测试只扫仓库里的文件：以前“每个 AGENTS.md 不超过 8KB”等扫描按磁盘目录遍历，源码检出里有不在仓库里的目录（比如本机的临时工作树）时会误报，`/upgrade` 停在“跑测试”这一步、实例不动。现在这类测试一律只看 git 管的文件，并有测试拦住直接遍历目录的写法。
- 成员名字的兼容和退回测试按功能边界取老版本（5.1.0 之前的最后一版），打了新版本的标签以后不再误报。

## [5.1.0] - 2026-12-08 **需要人工步骤** **升级会等任务跑完**

### 新增
- `/member rename 旧名字 新名字`：主人在私聊里给成员改名（#134）。档案、会话、任务历史、触发器、已批的权限和“总是允许”的规则都跟着走（它们记的是成员的内部标识，改名不动它）；之后直达前缀、引用回复、`/talk`、`/model`、`handoff` 和 `member`、`trigger`、`line`、`project`、`dispatch`、`send` 里的成员名一律认新名字，写旧名字会被拒，拒的话里列在岗的名字和可用的写法。写进 `/help` 的“管成员”组。
- 退回上一版以后它照名单上的名字又建了一个同名的成员，再升级不再卡死：服务起来时把在岗成员里的重名理开（先建的留原名，后来的名字加 `-2`），`/members` 里提示主人给它改名；按名字找人遇到重名也会先理开。找不到人时的话给出可用的写法：改过名的、退场的写 `=键`（`/perms revoke =Bo 1`、`member --do show --name =Bo`）。
- 存下来的引用一律存键，名字只用于给人看的文字：成员档案里的 `perms.to`、定时任务和触发器的“发给”、范围文件里给机器读的“发给”都记成员的内部标识。任务照任务书投的 `send --to 成员 X` 先认现在叫这个名字的在岗成员，认不到再当改名前的名字认；定时运行投给谁以范围里存下的那条引用为准，任务里写的名字只用来对上它——`--to Bo` 是写给最早的 Bo 的，Bo 退场以后又来了一个叫 Bo 的，结果交上级并在回执里说清，不落到新的 Bo 手里。老数据里存成名字的引用：按名字认到的成员建得比引用晚的不认，建立时间不知道的也不认，都交上级。
- 定时任务书里给人读的那句“结果投递给：成员 X”写成员现在的名字，范围文件里给机器读的“发给”存键（退回上一版，旧版照它认得出原来那个人）；成员名下的事默认叫“成员-键”，改名不影响档案接续。
- 企微的引用回复按发出时记下的署名和正文找那条记录：成员连着改名、名字后来给了别人，引用原来那条话还是送回发出它的那个成员。
- 任务里照任务书写的 `send --to 成员 X`：按名字认到的成员比这个任务建得晚的不投给它，交上级并在回执里说清（任务书写下时指的不是它）；写 `=键` 的明确指人，放行。
- 结构测试：`app/` 里写进成员引用字段（`to`、`dest`、`recipient`、`subject`、`member`、`parent`、`scope_member`、`to_member`）的值必须是键，写名字直接红，说不准的要登记、登记只许减；表外的新字段写了名字也红，给人看的字段要登记。
- 写盘前的核对挪到唯一的落盘口：`state/` 下的 json、jsonl 经 fsio（原子写、追加、独占新建，和 `wfpath.write_atomic`）落盘前，按“文件 → 成员引用字段表”核对，字典、列表逐层看，投递目标这类容器里面也查，以成员为键的字典（权限规则的主体、留言箱）查键；不再一个个保存函数去接（那样漏过外部事件来源、留言箱、动作记录追加的日志）。抽查记录（`state/decide/`）也改经 fsio 追加。要写进 `state/` 的 json、jsonl 不是 JSON 的拒写；定时投递里“交上级”的说明先算出来再投，算不出来这次就不投。结构测试管着 `app/` 里自己开写句柄的写法：每一处登记在案、只许减。
- 模式包校验：替换以后还带着 `{{…}}` 的成员名（答案是单遍替换，答案里的占位符原样留着）不按新名字的规矩判，真建成员时服务命令自己会拒。
- 名字入口的静态棘轮补上按语法树的检查：同一行拆开写的字面量、隔一个变量拿成员的键去比、`getattr`、常量当键、`operator.itemgetter`、`dict.get`、把键拼进字符串、`json.load` 直读 `members.json`、`.get("members")` 都拦；看不见的写法列在测试文件的文件头。
- 建成员没给名字时（`member --do add` 不写 `--name`、`/projects init <仓库>` 不写成员名、服务替方案或项目自动建负责人），服务从内置名字表里按顺序取一个没被占用的（中文实例中文名、英文实例英文名），回执里写明给了哪个；不再生成“<项目>负责人”“<项目>-S<N>”这种占位名。老实例里名字还是占位名的成员升级后不自动改名，`/members` 的文字名单和卡片里它那一行多一句“可以用 `/member rename` 起个名字”：只在名单里出现，不推送。
- 第一次私聊由服务直接发固定欢迎：说明这是什么、现在能做的三件事和 `/projects init <仓库路径> [成员名]` 的空参数写法；不替主人猜仓库路径，已有项目只列短名。每个主人只发一次（`state/owner-welcome.json`），状态损坏按已发过处理，状态写不进去就不发，原话仍照常交给主控。从旧版本升上来的实例，升级前已经有主人聊天、成员或任务的，启动时就记成已欢迎，不补发；只有同事聊过的不算。
- `/projects init <仓库路径> [成员名]`：主人私聊里一步建成员并指定项目主负责人；参数按 shell 引号解析，带换行或控制字符直接回用法错误，所有校验完成后才写入，后半步失败会撤回刚建成员；`/help` 改按“派活、看进度、管成员、定时和外部事件、权限、智能体和模型、系统”分组，`/help 组名` 展开，`/help all` 看全部；空成员、项目、任务、定时任务和团队记录都带下一步，主人私聊里单个斜杠词只差一两个字符时附加候选提示，原话仍照常交给主控；同事、群里、互为前缀或别的机器人常见命令不提示。
- SkillHub 登记和挂载：`tasks.py skillhub` 把项目 skill 登记到实例 `skillhub/<名字>/`，按项目挂载后，新建任务工作树只放 `.claude/skills/<名字>` 软链接并把精确路径写进 git exclude；任务提示带“已挂载的 skill”清单。登记校验目录内容和来源禁区，沙箱里 Hub 只读，内容被改后新任务停挂并提醒主人。
- 模式包格式规范 `docs/packs.md`（yonty.pack/v1）和它的只读实现：`tasks.py pack --do validate --dir <目录>` 安全读包并一次报全部错误，`tasks.py pack --do plan --dir <目录> [--answers-file <文件>]` 解析答案、选用智能体并生成带 digest 的自包含启用计划。包目录逐级 `O_NOFOLLOW` 打开，`fstat` 和读取用同一个文件句柄；计划不写实例状态、不启动智能体程序、不联网，只在主人私聊链上由主控调用。四个样例包收进 `app/packs/`：默认分工、PR 早报、软件工厂、Gmail 摘要。
- 智能体可用清单和按顺序选用：`tasks.py agents --do list` 按 `/agents` 的同一套判断列出各家能不能用、当前模型和思考档、计费方式及仓库边界；`--do choose` 按推荐和备选顺序选第一家可用的，支持 `--model` / `--effort` 覆盖，代办仍只放行免费模型、订阅制清单模型或主人已定的默认模型。两条命令只读缓存，不起智能体程序、不联网。
- 缺省智能体和能力登记：`tasks.py agents --do list` 的每一家带 `caps` 能力表；`--do default` 按配置 `tasks.default_agent`、主人 `/agents use` 定的、`tasks.agents_order` 的顺序查缺省智能体，并按用途检查能力和仓库边界，降级时写明原因。`/agents` 显示当前缺省智能体及来源；主人可用 `/agents use 名字` 或 `/agents use auto` 管理。能力表里的 `no_tools` 表示这家有官方办法跑一轮完全不执行工具的分析，只有确有官方办法的才登记。现有主控、任务、成员等入口还没改用这个判断点。
- 中英双语地基：实例配置顶层 `language`（缺省 `zh`，只许 `zh` / `en`）；`app/i18n.py` 集中双语文案和协议词别名，智能体自动发现、模型清单的回执先迁入。界面大部分文案还没迁移，写成 `en` 也不会全变英文。
- 中文字面量存量闸门：`tests/test_i18n_static.py` 对照 `tests/i18n_baseline.json`，`app/` 下中文字面量只许减少；确实减少后用 `--update` 收紧基线。
- 状态原子性棘轮：`tests/test_state_atomic_ratchet.py` 用 AST 扫 `app/`。实例状态只能经 `fsio.write_json` / `fsio.write`（要逐级确认父目录的用 `wfpath.write_atomic`）写；入口之外自己开写句柄、自己起临时名、自己起 `threading.Lock()`、带 `timeout` 的 `subprocess.run`，都要逐处登记并写明为什么，条数只许减；固定的和只带 pid 的临时名登记不了，直接红。`updates`、`agent_updates`、`keyed`、`webhook` 里各自手写的“临时文件再换名”改走 `fsio`（`fsio.write` 新增 `mode` 参数，密钥文件仍是 0600），`updates.py` 两处只带 pid 的临时名改成随机名。一处一登记，同一行再塞一处会单独报；`os.open` 的旗标走了变量的回溯到定义再判，看不出的按写处理。明知有缝、这次只登记没改的单独标出、条数只许减：带超时的子进程调用 15 处（会留后代进程），模型清单缓存的进程内锁 1 处（跨进程没锁）。`fsio.write` 的行为（写失败抛错且不留临时文件、不跟软链接、中文不转义）和各状态文件的缩进另有行为测试钉住。
- 按 PATH 名字找程序的存量闸门：`tests/test_exec_path_ratchet.py` 登记 `app/` 里现存的写法（按 shebang 认出的没有 `.py` 的脚本也算），只许减少：引用 `shutil.which`，起子进程的函数被提到（当值传、存进变量也算；直接调用时程序得是静态认得出的绝对路径），读写 PATH。新代码按名字找程序只走 `app/agents.py` 的 `_exe()`（PATH 只认绝对项，返回真实路径）。同一个文件里的行为测试在 PATH 上什么都没有时追踪 agy、Devin 的钩子外壳，任何一个从 PATH 取的程序都会报。
- 触发器支持 `--key <稳定键>`：模板包反复提交同一批配置时不建第二份；同内容回 `changed=none`，内容变了回 `changed=updated` 并保留触发器编号、已跑次数和失败计数。待批权限请求内容不可变，换内容会作废旧请求、另发新编号；范围、动作、验证和探针等要主人点头的部分，批准前旧内容继续生效。触发器停了或暂停着时，同键提交也只改内容、回执带当前 `status`，绝不改启停状态；恢复不藏在同键提交里，只能走原有显式命令和权限判断。触发器候选和权限请求在同一个临界区落盘，批准时按内容指纹认候选；指纹比较把字符串按 Unicode NFC 归一，整数和它的浮点写法视为相同。列表显示键。不带 `--key` 的行为不变。
- 目录地图的 L1 不随单个测试文件变：根目录 `AGENTS.md` 的 `tests/` 一行只写分法和规矩，不再逐个点名测试文件；`app/` 一行只留层次和规矩，模块清单挪到 `app/AGENTS.md`（L2）。加一个测试、加一个模块都不用再改根目录 `AGENTS.md`，并行分支变基不再撞这两行。原先写在 `tests/` 一行里的各个测试的覆盖点，补进了各自测试文件的文件头（tests/ 用文件头代替清单）。`tests/test_repo_docs.py` 加两道棘轮：`AGENTS.md` 里出现具体的测试文件名（`test_x.py`、`tests.test_x`、不带后缀的 `test_x` 都算，反斜杠转义和 HTML 实体的写法归一以后一样算），或 `app/` 下的模块文件名（`.py`、`.mjs`、`.sh`），就红；报错写明该写在哪（测试的说明写进它自己的文件头，模块写进 `app/AGENTS.md`）。
- 目录地图的 L2 不超过 8KB：`app/AGENTS.md` 从 10.5KB 精简到 8KB 以内，只留目录职责和成员清单（每个文件一行：放什么），不按任务累积说明。原先攒在表里的细节挪走、不丢信息：开工前核对规则文件、换不换智能体那一段挪进 `app/tasks.py` 的文件头（细节在 `docs/guide.md` 的 5.0 实现记录），`members.py`、`agents.py`、`rules_size.py`、`wfpath.py`、`i18n.py` 各行多出来的说明挪进各自文件的文件头（L3），`deps.json`、`docs-agent/` 的细节指向 `docs/config.md`、`docs/architecture.md`。根目录 `AGENTS.md` 去掉一句路线说明，规则里写明这条 8KB 上限。`tests/test_repo_docs.py` 加一道结构测试：仓库里每个 `AGENTS.md` 不超过 8192 字节，超了报出文件和大小、写明按 L2 规则精简、细节放 L3 头或 docs。

### 变更
- 成员的名字有了规矩，存储不变：成员表的键是永久的内部标识（任务、触发器、上级、主负责人、权限都记它），名字是记录里新增的 `display` 字段，没有这个字段时名字就是键。所以不做迁移，状态文件只多字段，退回上一个版本读得懂（改过的名字在旧版里显示回原来的名字）。
- 新起的名字（建成员、改名）限 1–12 个字，只用文字、数字和 `. _ -`，不能和在岗成员的名字或内部标识相同（大小写、全半角算同一种写法），“主人”“主控”“上级”这些另有含义的词不能当名字。升级前就有的长名字、只差大小写的名字原样可用。退场的成员不再占名字（同名前辈的内部标识还占着时，新成员的标识是 `名字-2`）；改过名的成员，原来的名字不能再给任何人用。
- 主人的话以“`成员名，帮我看下…`”开头也算直达前缀（原来只认冒号和 `@`）。按名字找不到人时一律拒绝并列出相近的名字，不回落到别的成员。
- `trigger --do list` 里带稳定键的触发器行尾多写状态标识（`active`、`paused`、`stopped`、`proposed`，跟回执的 `status` 同一套词），给模板包核对用；不带键的行不变。
- 定时任务和成员触发器的回执改按主人视角组织：支持直接写“每天 09:00”；时间表先写人话并统一标明实例时区（默认北京时间），cron 原文只留作核对；列表先写做什么，再写什么时候、状态、交给谁和下次运行；“已启用”和“正在执行”分开，`active`、`→` 等内部写法不进中文界面。空列表和写错 `/schedule` 时给可执行的自然语言或简短用法，不再把 `tasks.py sched` 写给主人；`/schedule stop` 明说之后不再运行、历史保留。成员触发器创建和列表也改成“当什么发生时交给谁”，并写清会话是沿用经验还是新开、权限不超出成员已有范围。
- 没装 Claude 时的任务运行、交接和独立验收：没指定智能体的任务按 `tasks.py agents --do default --purpose task_run` 选定；失败、超时和沙箱失败沿缺省顺序找下一家可用且没试过的智能体，没人可接时干净地按 `BLOCKED` 交回；带权限范围的成员任务不在此列（权限是按成员的智能体批的）：不换智能体，它那一家不可用时派活、触发器按“点名的那家不可用”拒绝并说清，要换先改成员的智能体并重新走权限批准；带不带权限范围只认任务记录上的 `box_scope` 标记；没有任何一家同时具备 `structured_output` 和 `no_tools` 时，独立验收明确记为“未做”，不算通过也不算验收失败；项目点名的那家没有声明 `no_tools` 时不派它、也不换成别家。写验收测试文件的入口只有 Claude 有；别家的验收判断只走零工具单轮，写不出测试文件，同样记“未做”。装了 Claude 的实例行为不变。
- 主人可见的状态词、时长和关键时间统一走新的 `app/present.py`：任务、定时任务、触发器、成员、权限请求、来源、智能体和升级阶段用同一张中英词典；时间按实例时区写成“今天/明天/12-09 09:00”，时长写成“约 24 小时 / 1 小时 30 分钟”；新增路径短写和长详情折叠助手供后续界面改动复用。
- 主控聊天、旁听、会话压缩和复盘没装 Claude 时按缺省智能体和能力降级：主控对话由 `ctrl_chat` 缺省智能体接手，`/model 主控 默认` 的回执写明实际换回的是谁；没有能对话的一家就给固定说明，不再暴露启动错误。旁听需要 `structured_output` 能力，没有就自动停住并在 `/status` 写明；压缩只交给声明 `compact` 的一家，不支持就到点跳过；复盘的数据统计照出，分析交给 `retro` 缺省智能体，没有就明确标成只有数据。主控会话原来用的那家后来不可用时，服务报错并提示发 `/new` 开新会话（新会话才改用当前缺省智能体，聊了一半的会话不会自动换家）。装了 Claude 时原有入口、命令行和回执不变。
- 本机装好并登录的 agy、Devin 不用写配置就能用：`/agents models` 看模型和思考档，`/agents default 名字 模型 [思考档]` 由主人定默认模型，`/agents refresh` 重查清单；不想用某家，在 `tasks.agents` 里把这家写成 `false`。清单缓存 24 小时，超大清单最多读 4MB，截断处不完整的一行会丢弃并标明；agy 走订阅额度、不按模型计费，段落写明用量看 `/usage`，单个模型不标价格；Devin 按模型标价，免费的排前面，付费标“付费”，看不出价格的标“价格未知”。
- 给某个成员单独换模型要主人本人在私聊发 `/model <成员名> <智能体> <模型> [思考档]`；主控代办只能选当前默认模型、订阅制清单里的模型或清单标明免费的；按模型标价的付费和价格未知会请主人亲手发这条斜杠命令。Pi、ZCode 没有列模型命令，合法模型以实例配置里写出的为准；成员档案或任务里存了别的值不会拿去开工，会在 `/status` 提醒一次。
- 挂在成员身上的定时任务和 PR 评审如果因为智能体被关掉、模型失效而开不了工，提醒主人时写真实原因（同一原因不重复刷屏），不再笼统报“项目没有主负责人”；`/agents update` 后的护栏自检也用收口后的模型，只用 `/agents default` 定过、没写配置的实例也能自检。
- 工作流正文的读取统一到一个入口：运行时从根目录起逐级打开且每一级都不跟软链接；正文和 `fstat` 用同一个文件句柄，硬链接（`st_nlink` 不是 1）、非普通文件、超过 256KB、实例运行态和配置、私密路径、凭据路径、系统目录都拒绝；禁区同时按逐级文件句柄的 `(st_dev, st_ino)` 和路径判断，FIFO 不会把读取挂住。保存项目工作流时先把写法解析成真实路径，对真实路径完整校验并保存真实路径；老数据里的相对路径读取时按实例目录解释。`state/projects.json` 存在但损坏、读不了或 `workflow` 不是字符串/`null` 时，运行时、scaffold、编辑保护都失败关闭。这个保护不是硬边界：Bash 写文件拦不住，对文件或所在目录有写权限的人仍能改。
- 升级后，老配置里经过软链接的工作流路径会停用；`/status` 会列出读不了的项目和真实路径改法，服务也会提醒主人。scaffold/升级遇到单个工作流路径读不了不再中断生成，会按读不了处理并打印同样改法；`projects.json` 损坏或形状不对仍然失败关闭。
- 实例配置里 `team.workflow` 已经写了值的，升级后没有单独设置 `workflow` 的项目都会有派活闸门；项目数据里 `null`、空串、空白串、“默认”都按未设处理并回到这个缺省。不想要闸门，把项目设成 `无`。
- `migrate5` 会给升级时还有未完成方案的项目写入 `内置`：这些项目继续用内置“版本负责人”检查，其他未单设的项目按 `team.workflow` 缺省。迁移代码不改，按这里说明的形状理解。
- 换智能体之前服务当场核对这家的规则文件装不装得下（`/model 主控`、`/agents use`、`/model 成员名`、`member add/set`、`/model 短名#N`、派活）：装不下就不换，回执写清为什么（守则最大的几节各多少字节）、怎么办（精简哪里、现在能换谁），原来的照旧；回执写了“换成”，下一轮就能开工。没装、没登录的回执也说清怎么办：没装给装法（`app/deps.json` 按各家登记的 `install`），没登录给主人自己在终端里跑的登录命令（适配器类上的 `login_cmd`，Devin 是 `devin auth login`），装好、登录以后发 `/agents refresh` 重查。这句“怎么办”只有一个来源（`agents.how_to`），`/model`、`/agents`、`/agents models`、`/status`、每轮开工、启动体检、派活和给成员换都从它出。规则文件的核对也只有一个函数，核对的就是开工时实际要用的那一份数据（成员档案、项目的常驻提示词都算）：派活点名的智能体、成员档案定的智能体装不下（接不了这件活）时不建任务、不换别家，回执点名这家、说清原因和精简办法；换不换家只问一个地方（`tasks.may_switch_agent`）：带权限范围的任务不跨智能体（只认任务记录上的标记，只为搭沙箱写的范围不算）；系统要换、可这家是有人为这件任务点的（派活时点名的、`/model` 换的，或升级前的老任务主人给这家定过模型）也不换，回执写明；成员档案带出来的、按缺省链解析出来的照交接链走；派活点名的智能体接不了这件活时不建任务、不换别家，回执点名这家、说清原因和精简办法；没有已批权限范围的成员，档案里写的智能体只是偏好：它装不下规则文件时派活和触发器照常建任务、换到别家，回执写明换了谁、为什么；建任务时算不出成员档案就不建任务并说清；派活没成（被拒、建任务出错）时撤掉这次派活新建的临时成员，成员表跟派活前一致；没挂在成员身上的老定时任务建任务前也先核对，装不下不建任务、记一笔“触发器没开工”、到点提醒主人时带原因；`member add`、`member set`（同一条命令里改智能体和设定）、`/model 成员名` 按改完以后的那份成员档案核对，装不下就整条拒绝、什么都不改（新建的回“先不建”，改的回“先不换”），算不出改完以后的档案多大也一样拒绝；复盘、旁听用的零工具单轮开工前也过同一个核对；定时、外部事件、直达对话建任务前核对，装不下不建、提醒主人时说清真实原因（不再一律说成“没有主负责人”）；启动体检也看在岗成员。这些发给自己人的提醒对主人说“你”（项目没有主负责人时的定时提醒、主人自己发派活的回执），说给智能体和同事的照旧点名让主人来定。已经在用的主控因为你后来加长了守则或常驻提示词而装不下时，那一轮回复说清各节多大、怎么精简，不再悄悄换回 Claude，精简好就接着用；服务每次启动先查一遍（启动体检）：在用的主控和成员的规则文件装不装得下，显式指定的主控、主人定的缺省智能体和在岗成员用的那家现在能不能用；有不行的不拦、不悄悄换智能体，私聊主人一次（同一句话不重复发）。
- 主控的规则文件分两层：守则只留每一轮都要守的规矩和一节很短的命令索引（每条命令一句：是什么、什么时候用），完整的写法和参数（“办事的命令”那张查表）挪进 `tasks.py docs 主控`；拼文件时守则的开头和第一节不动，硬规矩的节（“隐私和安全”“安全底线”、标题以“红线”开头的）紧随其后。默认实例里每家智能体的规则文件都不超过 22 KB，给常驻提示词留 2 KB 到 agy 的 24 KB 上限（测试守着）。升级时守则模板按现有办法合并，没改过的那张查表会从你的守则里去掉。
- 服务对你说话时用“你”，不再用你的名字称呼你：主控那一轮没跑成时“怎么换回去”的提示、`/status` 和 `/task` 里的“要你批”“等你批”、任务原会话是主人私聊时的“你批了”。这些话说给同事或群里的听众时，照旧用你的名字。
- CI 的测试片数改成按预估时长自动算，不再手写在 `scripts/ci/split_tests.py` 里。只动了 CI 和它的脚本、文档，装了 Yonty Bot 的实例不受影响；对贡献者：新加测试文件不用登记、不用调片数，CI 不会再因为固定片数红。以前片数是一个固定的数（最后是 16），新加测试让多文件的一片预估超过 150 秒，`shards` 作业就红、测试不开始，各分支各自手调片数，合并时互相冲突（2026-12-07 当天从 14 片手调到 16 片）。现在按 `scripts/ci/test-durations.txt` 里的历史耗时估每个测试文件的秒数（条数变了按比例折算），没有历史的新文件按每条 5 秒保守估、在作业日志里列出，不算错误；普通片按目标 120 秒/片算片数，给估计误差留出到 150 秒上限的余量；装箱后仍有多文件的一片超过上限，自动再加一片；单个文件自己超过 150 秒的各占一片，只在日志里点名，不让核对失败。测试 matrix、每一片的运行命令和 `ci-ok` 读的是同一次 `matrix` 输出的片号和片数。片数跟着耗时表走，耗时表照旧在全量跑过后更新，办法见 [docs/ci.md](docs/ci.md)。`tests/test_ci_split.py` 的测试同时补到具体结果：在临时的小仓库里按给定的历史耗时断言片数、每片的文件清单、`matrix` 和 `count` 的输出，以及命令行转给 `run` 的参数；把脚本改坏一处（`build` 无视手动片数、`run` 丢掉片数、目标值改成上限等 10 处）就红。

### 修复
- 成员的动作和设备权限改成服务每次调用现读成员当前的已批范围：主人批准后，正在跑的任务下一次调用即可用；收回后下一次调用即拒，不再要等新开任务。任务启动时固定的范围复制进本任务目录，项目外读目录、MCP、工具名单仍从下一个任务起生效，批准回执点名受影响的在跑任务；服务强制的评审范围不会被成员权限放开。动作已在等主人批准时，范围被拒且同动作已有待批请求时提示批后直接重试，不重复申请。
- 范围种类由服务在任务创建时写进任务记录（`scope_kind`），不靠范围文件名或有没有成员猜。升级前没有这一字段的在跑任务，升级后第一次启动（最迟第一次判定）时把当时那份范围复制进任务目录并按最窄的任务自带范围处理：旧触发器轮、旧定时任务、旧评审任务不会被后来新批的成员权限放大；代价是升级时正在跑的旧成员任务在这一轮跑完前拿不到新批的动作和设备权限。这些任务记着是升级前冻结的：主人批准新权限时，回执点名列出它们，说明这一轮用不上、等这一轮跑完或重派以后才生效；它们里面再调用被拒时也这样说，不再提示“批下来后直接重试”。复制出来的那份冻结文件只由服务独占新建：任务目录里预先放了一份内容对不上的（或者是软链接、硬链接），或者源范围本身是软链接，都按拒绝处理并记进 `state/decisions.jsonl`（`旧范围冻结拒绝`），不照用预先放的那份。
- Devin、Pi 的任务没有权限范围时，开工只为搭沙箱写一份空范围。它现在带着服务当场写明的种类，不再被当成升级前的旧权限范围冻结。没有成员的这类任务三个入口都照 origin/main：发件箱和箱外命令行按空范围拒（Devin、agy 不进 bwrap，exec 跑的命令、独立验收起的会话都在主机上带着任务身份跑，走得到命令行），设备钩子不看这份空范围、照主人链；只有服务代贴评审意见照常走审批入口（登记成危险类时照常提权限请求，主人允许后贴）。升级前派的这类旧任务升级后同样标记、不冻结，设备钩子和旧评审任务交回时代贴都回到 origin/main 的行为。
- PR 评审收尾等服务代成员执行的动作也先过同一个有效范围：成员当前范围里没有这个动作就不执行；“总是允许”只表示在范围内不用再问，不能越过范围收缩。
- 仓库扫描的一个盲区：`test_no_real_ids_in_repo` 判断跳过 `.git`、`_tmp` 时看的是绝对路径，仓库检出在名叫 `_tmp` 的目录下时（比如并行开发用的临时工作树）什么都不扫也通过。现在按相对仓库根的目录名判断，并加一条自测：在 `_tmp/` 下的临时仓库里放一个假真实 ID，扫描要报出。`test_accept_static.py` 里跳 `__pycache__` 的同一写法一并改。
- Pi 的程序和它要用的 node，以及 `/agents` 查版本、更新、更新后自检里给 Pi 起程序用的 node，改成只在 PATH 的绝对项里找：PATH 里有空项、点号或相对项时，工作目录里的假 `pi`、假 `node` 不再当真（agy、Devin 的程序在 5.0 已经这样，Pi 当时漏了）。
- `/help` 的 `/task` 示例改成实现认可的 `/task [info|diff|brief|cancel|clean] 短名#N`，并有测试把帮助登记的例子逐条发给实现，确认不会回用法错误。
- 英文实例的 `/projects init` 和 `/help` 不再夹中文：仓库和成员名错误、默认成员名后缀、项目登记文件错误和连接词都走双语词表；仓库路径统一用短写，私密路径不原文外露。
- 外部事件来源已经存在时，`tasks.py hook --do list` 不再同时写“还没有外部事件来源”。接来源的权限请求先写清要做什么、服务会做什么、会改什么、风险和用途；批准后的回复给出可以直接对主控说的下一步示例，并写明公网入口要转到哪个本机地址，不再让主人自己去跑内部命令；`/help` 也补了 webhook 入口。

### 安全
- 把不可信材料交给模型做一次性判断的用途（复盘、旁听、独立验收的判定、决策点的影子判断）一律要求 `no_tools` 能力，选不出就按约定降级。别家智能体（agy、Devin）做这类判断只走零工具单轮：不续会话，钩子拒绝一切工具调用，权限请求一律拒绝，工作目录是实例目录外新建的空目录、用完就删。以前复盘交给别家时走的是带全套工具的对话轮，复盘材料里被人塞的指令能让它去读实例的凭证。零工具单轮的起进程和读流只有一份（`agents.zero_turn`），服务进程的复盘、旁听和任务进程的验收判断共用：边读边判，有一步工具没经过钩子就杀掉整个进程组，后面的没机会；超过 `claude_timeout_min` 也一样。读不懂的输出同样当有问题停（JSON 对象之间夹着别的字符、不是 UTF-8、一个事件超过 8 MB 还没完、输出到一半就断），这一轮按没跑成交回；对象一闭合就判，不等换行。Linux 上被测程序经一个看护进程起：`setsid` 出去、进程组杀不到的后代成了孤儿就归它，由它逐个杀掉。杀进程组之前先核对那不是服务自己所在的组，是自己的组就不杀、只按进程号结束被测程序，这一轮按失败交回；判出、超时以后不等管道 EOF，最多再等 2 秒就返回。
- 护栏和 git 钩子的解释器改成绝对路径。以前 `claude-settings.json` 里的护栏命令和 ZCode 的钩子命令写的是 `python3 …`，装进实例的 git 钩子 `hooks/git/fcb-githook` 第一行是 `#!/usr/bin/env python3`，解释器都按名字从 PATH 取：排在 PATH 前面的假 `python3` 能顶掉护栏（#135 的 `timeout` 是同一回事，当时只修了 agy、Devin 的外壳）。现在 scaffold 写护栏命令用服务的 Python，给 ZCode 写钩子命令用 `sys.executable`，装进实例的 git 钩子第一行换成绝对路径；重跑 scaffold（`/upgrade` 会重跑）后生效。scaffold 拼服务的 PATH 时也只认绝对目录，空项、`.` 和相对项丢掉，生成服务单元那一刻工作目录里的假 claude、node、lark-cli 不会被写进去。

## [5.0.3] - 2026-12-07 **升级会等任务跑完**

### 安全
- Antigravity（agy）1.5.25 改了行为：工作区钩子自己出错时（程序起不来、超时、输出不对），以前拦下这一步，现在放行。现在入口、监管、外壳改成显式成功信号：入口结果要有固定标记 `YB-HOOK-RESULT-V1`、一行 UTF-8 JSON、形状和数值合法；监管把它重新序列化成 ASCII JSON，输出 `YB-HOOK-RESULT-V1 <payload长度> <payload>` 和退出码 10/11。外壳里的独立校验程序 `wire_check.py` 按原始字节核对整词标记、恰好一行、长度一致、payload 是严格 JSON 且等于监管的紧凑 ASCII 形式，并且 10 只配 allow、11 只配 deny/block，才透传这一串；空输出、没有标记、`{}`、非有限数、多段输出、挂死、标准输入不关闭或超大都拦下。
- Devin 的钩子走同一套监管：最终只会是退出码 0（确实收到显式成功信号）或退出码 2 加 block JSON，不再把空输出当放行；不是 PreToolUse 的钩子事件也明确拒绝。45 秒总时限从监管进程启动算起，包含读标准输入。agy/Devin 的工具参数同一个含义写了两种写法且值不一样时，钩子直接拒绝，不让护栏看一个、执行另一个。
- `/agents update agy` 更新后的自检用生产那条钩子命令真跑一轮，每次换随机目标文件名，钩子日志一行一个 JSON、记下被判的命令。只有本次有一条 `run_command`/Bash 记录、命令里带这个随机文件名、决定是 deny、目标文件也没建出来才算过；文件由 write_file 这类工具建出来、模型只跑无害命令、日志混进不是一行一个 JSON 的内容，都算“这一轮没测到”。自检超时会杀整个进程组。没配模型会明说“没做护栏自检”；只有护栏失效或连续两次测不出来才暂停给 agy 派活。这一步会花一点 agy 额度。
- 剩下的口子：`/bin/sh`、外壳或监管文件本身没了；机器卡到外层 60 秒内没回话；探针或入口的孙子进程 `setsid` 后逃出进程组，不会被超时清理（这只在入口本身已被攻破或模型主动这么做时出现，不影响拦截结论）。

### 变更
- `/model` 显示的是智能体和具体模型名（Claude 显示它上一轮实际用的模型），不再只写“默认模型”；`/model` 不带参数时列出各家智能体、可选模型和思考档。
- 文档：上手、安装、工作流三篇按 5.0 的现状重写。

## [5.0.2] - 2026-12-06

### 修复
- 带权限的成员（用 agy 这类智能体的）把活按“卡住”交回时，你只收到一句“不自动换 Claude 接手”，成员写的正文丢了。现在它写的原样交回，后面注一句服务没有换人接手。

## [5.0.1] - 2026-12-06

### 修复
- 主控替你建的定时任务、触发器，跑出来的任务回报发不出去，日志里每几秒报一次 `KeyError: 'chat_id'`。这类任务的来源只记了会话，没有聊天 ID 和可引用的消息。现在按会话里的聊天发；新建的也把聊天 ID 记全。4.2.3 上就有这个问题。

## [5.0.0] - 2026-12-06 **需要人工步骤** **升级会等任务跑完**

这一版重排了分工：主控只协调，每个项目交给一个主负责人成员，你可以直接跟任何成员说话。升级说明见本节末尾。

### 新增
- 每个项目有一个主负责人。主负责人是一个成员，可以是任意 Agent（Claude、agy、Devin 等），自己拆线、派活、带下级成员。项目没有主负责人不开工；不写线的小活，服务会建一个临时成员来做。
- 直接跟成员说话。在私聊里发 `成员名：话`、`@成员名 话`，或 `/talk 成员名` 进入对话，原话直接送给成员，不经主控转述；`/back` 回到主控。引用成员的消息回复，也直接回给它。
- 成员直接向你汇报。主负责人的完成、提问、进展原样发到你私聊，开头一行 `【名字 · 头衔】`。下级成员的汇报先到它的上级。主控看得到这些往来，只用来管进度，不转述、不插话。
- 成员有名字、介绍和行为目标，写在成员档案里，每一轮都带。
- 系统准则：一份很短的通用准则，所有会话都带（主控、成员、任务）。说话风格这类只给主控；成员只带准则、守则里共享的几节和自己的档案，别的说明按需用 `tasks.py docs 主题` 读。
- 飞书底部菜单：成员、项目、待办、任务、更多。成员卡片上点“对话”就开始跟它说话。新增 `/members`、`/projects`、`/todo`。菜单要在飞书开发者后台配一次，见 [docs/feishu-menu.md](docs/feishu-menu.md)；不配也能用斜杠命令。
- 支持 Devin 做成员（官方的 `devin acp`）：能接着上一轮的会话，工具调用过同一套护栏，用量记进任务。
- Devin 云端会话（可选，默认关）：你列进名单的仓库可以放到 Devin 的云端机器上做，支持 Linux、macOS、Windows，结果拉回本机复验。要显卡时成员在会话里申请，服务把会话链接发给你点同意。见 [docs/members.md](docs/members.md)。
- 自动评审合并请求：建一个“评审”成员、挂上 GitHub 的 webhook，新开和新推送的合并请求会自动评一轮，意见由服务用你登记的动作贴到合并请求上。评审只能读代码，不能跑命令、写文件。推荐用 Devin 的免费模型。见 [docs/webhook.md](docs/webhook.md)。
- 底层 Agent 程序的更新：服务每天查一次 Claude Code、agy、Devin、Pi、ZCode 有没有新版，有就告诉你。`/agents` 看各家版本，`/agents update 名字` 一键更新，更新后自检，自检不过就暂停给它派活（Claude Code 例外：主控靠它说话，不暂停，改成回退或提醒你）。ZCode 只报已装的版本，Pi、agy、Devin 的更新命令这版没有在真机上跑过。

### 变更
- 取消“项目经理”会话。原来每个项目固定一个 Claude 做项目经理，现在由主负责人成员带项目。主控不再加工你的话，转交时原话照送。
- 主控守则从 16KB 瘦到 9KB 以内，细则挪进按需读的说明（`tasks.py docs 主控`）。
- 你对成员说的话送到了，服务给你那条消息加一个表情回应，不再回一行“已送到”。起了新一轮、没送到、重复发才回文字。
- 给闲着的成员留言不再叫醒它：留言放进它的留言箱，下次开工时带上。
- 对话起的任务不能推分支、不能建合并请求（服务硬拦）。要交付改动，派一个任务。
- 钱和发版的限制对所有不是你亲口说的派活和指令都生效，不再区分是谁转的。

### 修复
- 卡片在手机上被压扁、按钮名变成省略号。所有带按钮的卡片统一排版，一排最多 3 个，放不下自动换行，按钮名不超过 6 个字。
- agy 的规则文件超过 24KB 会被截断，成员读不到后面的守则。现在成员不带整份主控守则；主控的提示超限时拒绝开工并列出各节大小，不带着被截的守则干活。
- 别家 Agent 的成员用搜索工具时，搜索路径不在读范围内的现在会被拦下。

### 移除
- `roles/项目经理.md`、`dismiss`、`not-mine`、`team.strict` 和 `follow` 标记。

### 升级说明
1. 升级会等在跑的任务结束。升级前服务把成员、会话、团队状态备份到 `state/backup-5.0/`，新服务起不来会回滚并放回去。
2. 升级时服务给每个项目定一个主负责人（按规则选现有成员，没有就新建）。升级后用 `/projects` 看一遍，不合适的用 `tasks.py project` 改。
3. 成员的行为目标升级时先写“（待补）”，在 `/members` 里标出来，请补上。
4. 主控守则里你改过的行，模板里这一节已经挪走的合不进，升级说明会列出来，请对照处理。
5. 想用飞书菜单，照 [docs/feishu-menu.md](docs/feishu-menu.md) 在开发者后台配一次。
6. 想用自动评审、Devin 云端，分别照 [docs/webhook.md](docs/webhook.md)、[docs/members.md](docs/members.md) 配；不配不影响别的。

---

5.x–6.x 的更新日志见上；1.x–4.x 的历史归档在 [docs/archive/CHANGELOG-1x-4x.md](docs/archive/CHANGELOG-1x-4x.md)。
