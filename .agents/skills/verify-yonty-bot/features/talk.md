# 成员直达（/talk）

> 1.3.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: talk, back-command, member-direct-talk -->

## 子功能

- `/talk 成员名`：进入「对话中」，之后主人在私聊里说的话原样送给这个成员，不经主控
- `/back`：退出对话中，回到主控；30 分钟没说话自动退出
- `/talk` 单发：看现在在不在对话中
- 叫名字直达：主人的消息（私聊，或群里发给机器人的）、同事在自己私聊里的消息，以成员的名字或别名开头、后面跟空格、逗号或冒号（中英文）的（`成员名：…`、`成员名，…`、`成员名 …`、`@成员名 …`），这句话原样送给这个成员，不经主控；大小写不敏感。只有名字没有正文的不算，名字粘在正文的词上的也不算（成员叫“小明”，“小明天来吗”照旧给主控）
- 直达入口的发起人只由服务认定：叫名字、别名、绑定的群里 @ 成员和成员绑定飞书应用的主人私聊，都经 `member_info` 记下真正发话人。同事私聊叫名字直达后，负责人顺着这话派活仍按同事发起先请主人批准，并给同事私聊回「已请主人批准」；智能体自填的发起人字段不认
- 群里不开对话中；同事不能用 /talk
- 对话轮直达完整答复：成员的对话轮（任务上 `chat=True`）不必跑 `handback`，最后一条回复就是给派活人的答复，服务原样转交；提示词教的是“对话轮不用跑 handback”，不贴「结论：没定验证命令，服务没复核」，不跑验证闸门，不拉空的克隆分支，服务注也不附虚拟的 `，分支 bot/…`。跑了 `handback --verdict done` 又在最后回复写了实质答复的，两段都留（对话轮答复在前），不吞正文；只有卡住、做不成（`blocked`/`failed`）或要对方回答（`ask`）才交回结局
- 直达、`/talk`、叫名字与 `handoff`（含 `--need` 挂根派发、对需求根再说话）自动跳过已停工（`held`）任务，另起活跃任务；显式点名停工任务（`短名#N …`、句中点名、主控 `[任务指令]`、引用回复它的话或提问）才写进它的收件箱：不改它的状态、不叫醒，并且一定发可见文字提示发 `/resume <ref>` 复工（表情加上了也不省这句）
- 对话轮（`chat=True`）跨智能体交接后不再将内部交接链拼进对人答复正文（6.11.0 起）；系统触发轮与真人对话轮在 30 分钟复用窗口双向隔离（显式引用回复系统 `ask` 放行）；对话轮处于 `failed`/`lost` 时 `/task <编号>` 与 `/task info <编号>` 同样展示审计详情。

## 怎么到这里（用户的角度）

- 私聊里发 `/members` 点成员按钮，或直接敲 `/talk 负责人`
- 说完发 `/back` 回到主控

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/talk-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/talk 负责人' --out _tmp/verify/evidence/talk-1-enter.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '你手头都有什么活' --out _tmp/verify/evidence/talk-2-direct.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate '负责人：帮我加一个导出 PDF' --out _tmp/verify/evidence/talk-2b-mate-direct.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/talk-3-state.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/back' --out _tmp/verify/evidence/talk-4-back.json
```

看到这些才算好的：

- `/talk 负责人` 回执里有「已进入和 负责人 的直接对话。你接下来的消息会直接给他；他空下来后回复。发 `/back` 结束。」，`model_calls_added` 是 0（斜杠命令不起主控的模型）
- state 里 `talking` 的 `p2p:oc_p` 是 负责人
- 对话中发的那句话进了负责人任务的收件箱（`tasks` 里 inbox 有它，kind 指令、署小王、owner true），主控模型没被调（`model_calls_added` 是 0）
- 同事叫名字直达也送进负责人；state 里那条 inbox 的 `who` 是同事甲，剥掉名字前缀后只剩正文。负责人顺着它派活要先请主人批准，全链按 [perms.md](perms.md) 的「同事私聊叫名字直达后派活」一节验
- `/back` 回执里有「回到主控」，state 里 talking 变 null；之后再发话走主控

## 容易看错的地方

- 「对话中」只认字面成员名：`/talk 没这个人` 回「没有这个在岗成员。发 `/members` 看现在能对话的成员；如果你刚改过名字，用新名字再试。」，不进入。
- 负向路径也是功能的一部分：`/talk 负责人` 在群里发回「群里不开」、同事发回「/talk 只有主人能用。」——要验就换 `--chat-type group` 或 `--as mate` 各发一次。
- 对话中的话是直达成员的，bot 不会立刻有成员的回话——成员回话要等它那一轮跑起来（`run-task`），别当作没送到。
