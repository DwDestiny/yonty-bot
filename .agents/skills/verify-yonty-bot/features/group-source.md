# 群里的活带来由

> 1.0.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: group-source, handoff-of, chatlog, group-source-origin, group-visible -->

## 子功能

- 转交没写 `--need` 被拒时，退回主控的提示和决策记录按服务记下的发话人写：群友的话就写群友，不写主人名字；同一类“这句”提示（转交、补派、兜底、没接住的话）都按实际发话人认，只看服务记下的发话人，不看正文自称
- 英文实例原件包 `need.txt` 的 `shared rules` 行显示英文节名；`rules-snap.json` 里记的值和哈希校验不变，只改显示
- 服务给主控看过的每条聊天消息（前文、被引用的那条、叫起这一轮的这一条）原文记进会话记事（跟 ctx_ids 同一处记，每条最多留 `context.log_chars` 字、一个会话留 `context.log_keep` 条）
- 主控转交（`tasks.py handoff`）办成那一刻，服务按会话记事把这一轮的来由记到需求根（need.source）：原件包多一节“来由”，按时间先后写明谁说的、什么时候；记号挪到这一条，同一个会话后面才说的话进不了前面派出去的活
- 群聊这一轮的前文里有主人说的话（没 @ 机器人、只在前文里出现）：提示末尾一行 `[服务]` 把它们连同消息号列给主控，说明要拿它派活就写 `tasks.py handoff --of`
- `tasks.py handoff --of 消息号[,消息号]`：主控晚一轮才转交时指明这件活回应主人的哪几句；正文由服务按消息号取，只认这个会话里主人说、还没记到别的需求上的话；写了它，叫起这一轮的那句主人话不再自动算主人原话，也不进来由。点了好几句的，第一句是 o1，第二句起逐条接着记成主人原话
- 撤回了的消息不进来由：会话记事取出来时就剔掉，`need.source`、原件包的“来由”一节、`chatlog` 退回的那几条、前文里列给主控的主人话都不带它
- 主人那句叫起的一轮没跑成（主控报错、超时、被服务停掉；主人自己 `/cancel` 的不算）：这句留在会话里算“还没被接住”（换会话也带着；撤回了的不算，主人把同一句重发了的旧那条让位）。下一轮开工的提示里把它连同消息号告诉主控；这一轮转交必须写 `--of` 点明办的是哪一句（办的是叫起这一轮的这一条就写它的消息号），不写拒收，回执列出这几句的编号和开头让它挑，这一轮重试；这一轮跑成、命令都办完以后清掉。没有这种句子时照旧
- 转交写了 `--of`、没写 `--need`，被拒两次后服务兜底建的需求根：主人原话同样是 `--of` 指的那一句（消息号也对得上），不是叫起这一轮的这一条；那一句已经记到别的需求上的不兜底
- 转交没写 `--need`、成员名下有根、被拒两次后的服务兜底（群里和私聊一样）：建一件新根，话不进成员在办的那一轮；兜底建的根也记来由（写了 `--of` 的和没写的都记）
- 原件包 `[来龙去脉]` 和云端项目规矩节选的预算在 `tasks.tree`（`head_chars`、`cloud_chars`、`cloud_rules_chars`、`rules_prompt_chars`、`rules_shared_chars`、`rules_flow_chars`、`item_chars`、`path_items`、`report_chars`、`entry_chars`、`session_residue_chars`，缺省和含义见 [docs/config.md](../../../../docs/config.md)）
- `tasks.py chatlog [--limit N]`（任务里用，默认 30 条、最多 50 条；`--limit` 越界——0、负数、超过 50——拒收并写明范围，不按边界值读）：读这件活来源会话最近的聊天消息原文。会话只认任务记录里的来源，请求里没有能指到别的群的参数；经服务读、服务回文字，任务沙箱里不碰任何身份。渠道读不了前文时退回会话记事，都没有就回“读不到”
- 群聊可见性统一口径（grpboard63）：群聊列表、明细、操作、need/tree 读口都按 `group_visible_task`（先按发起人 `actor.can_show`，再按 `same_group_task` 要求任务与需求根同群）过滤；私聊非主人不越权看主人/他人任务，群 A 主人回报能管同群同事任务、不能管群 B/私聊任务。
- 群聊 `handoff` 办成后核对回复：同分句有归属词和该成员名/别名、非空同群编号用 ASCII 边界精确命中、非空状态词（停工中/等待批准/等待原因等）在正文里；缺的补 `group_handed_line` 一行“已交给 …”。
- 群聊无参 `tasks.py tree` 列本群可见树（最多 20 棵 / 1800 字，按根及可见子节点最大 updated 倒序），空回 `tree.group.empty`；私聊无参仍回用法。
- 群 A 无根、成员在群 B 或私聊有活跃/近期任务时，群 A `handoff` 不带 `--need` 必建群 A 新根，绝不注入群 B/私聊任务；`--need` 跨群/私聊或无权走 `group_ref_denied`。
- 成员任务 `need`/`tree` 群聊限 `same_group_pool(t)` 并传 `node_filter`/`entry_filter`（`group_entry_visible`）：本群发起人/同群来源/历史老根首条才显示，混合来源不泄露私聊/他群原话与追加。

## 怎么到这里（用户的角度）

- 主人在群里 @ 主控派活、或群友 @ 主控请主人定：主控转交以后，成员开工读 `tasks.py need`，除了主人原话，还看得到带出这件活的那几条消息原文（比如被审的那条长消息）
- 任务里的智能体要再看群里的后文（转交之后群友新发的），自己跑 `tasks.py chatlog`，不用再因为读不到群消息交回 BLOCKED；它读不到别的群

## 用 ctl 怎么操作

ctl 的假模型不真跑 lark-cli，群里的多轮对话由 `tests/test_group_source.py` 用假 IM 验收（假 IM 开 `history`，lark 换成假的按群回消息列表）。照 [../SKILL.md](../SKILL.md) 起实例后仍可核对命令面已经在服务里：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/group-source-0-doctor.json
python3 -m unittest tests.test_group_source.GroupSourceTest.test_handoff_names_the_owner_sentence_it_answers tests.test_group_source.Grpboard63CommandRegressionTest.test_f2_group_handoff_need_candidates_use_visible_pool -v
```

看到这些才算好的：

- 实例 doctor 全 ok；上述点名用例通过，其余同类行为按方法点名补跑（`tests.test_group_source` 的期望，条数以当前用例数为准）：原件包有长消息、群友那句、主人那句，没有转交之后那句无关的；`--of` 指的那句是 o1，无关那句不进来由，`--of` 点两句两句都留；`--of` 指群友的、别的群的、认不出的消息号都拒收不建根；写了 `--of` 没写 `--need` 被拒两次后兜底建的根，原话是 `--of` 指的那句；群聊里被拒两次后的兜底建新根、话不进成员在办的那一轮、根上记来由（写了 `--of` 的和没写的都记）；撤回的消息不进来由、不进 `chatlog` 退回的那几条；`chatlog` 读得到来源群（含转交之后新发的）、读不到别的群、`--chat` 被拒、`--limit` 不是整数或越界（0、负数、超过 50）被拒并写明范围；主人那句叫起的一轮没跑成（报错、被 `/cancel` 停掉、超时）以后，下一轮转交不带 `--of` 被拒、回执列出消息号和开头，带了 `--of` 办成且 o1 是那一句，连着两轮没跑成两句都列，撤回的不算、重发的顶掉旧的，私聊里也一样

## 容易看错的地方

- 没有还没被接住的主人话时，不写 `--of` 主人原话照旧是叫起主控这一轮的那条消息（私聊和群里都一样，老用法不变）；有的时候服务不替主控猜这一轮回应的是哪一句，转交必须写 `--of`
- 来由是转交那一刻拍的，不是开工时的“最近消息”：转交之后群里说什么都不改已经派出去的活；要后文用 `tasks.py chatlog`
- `chatlog` 读的是任务记录里的来源会话，定时、触发的运行没有来源会话，直接回“没有来源会话可读”

