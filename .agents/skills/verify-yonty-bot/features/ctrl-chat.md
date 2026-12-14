# 主控聊天回复的排版、更正和命令限时

> 1.0.0 · 2026-12-13 · 维护：Yonty Bot contributors

## 子功能

- 主控回复里的 @所有人、Markdown 表格和小标题在投递时改成纯文字列表，回复末尾带一句「回复里的 @所有人、表格和小标题已由服务改成纯文字。」；代码块里的内容不改
- 别家智能体当主控时，能拿到增量文字的经同一条流式卡片开、改、关；拿不到增量的也在收尾一次写满同种卡片；纯文字投递去掉加粗、斜体、行内代码记号
- 看板更正：主控把当前看板没有的任务编号说成“在做”（`proj#N` 在做 一类写法），服务在回复后附一句「更正：proj#N 不在当前看板上，不能按“在做”说。」；只说进度的编号写法才算，提及不算
- 主控注记不外泄：主控当场敲的服务命令没办成时，服务给主控的注记（用法、为什么没办成）只回给主控自己，不附进给主人的回话；主人只看到主控自己写的话。验：回放测试 `tests.test_members` 里名字带 controller note 的几条（`python3 -m unittest -k note tests.test_members`）。
- 主控每轮带成员花名册：主人私聊这一轮的提示末尾有 `[成员]` 段，列在岗成员的名字、主人加的别名、头衔、项目，名单变了才带（跟看板共用一个记号）；主人叫别名时主控知道是谁
- 聊天轮命令限时：主控聊天一轮里单条 shell 命令超过 `chat_command_timeout_min`（默认 5 分钟）仍无结果，服务停掉这一轮并提示把长活转交后台任务；已经后台化并返回结果的命令不算

## 怎么到这里（用户的角度）

- 主人在私聊问主控进度，主控回话。它的回话再花哨，主人收到的也是能直接读的纯文字；它把不在看板上的编号说成在做，主人紧接着能看到一句更正
- 主控在聊天里直接跑长命令（比如跑全量测试）卡住时，主人不用自己掐：服务到点停掉并告诉主人该怎么办

## 用 ctl 怎么操作

排版和更正都是主控回话触发的：假模型的话是排出来的，正好能控制它说什么。先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`：

```bash
# 排一条带表格、小标题和进度说法的主控回复，再发一句话让它用掉
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '## 进展
proj#99 在做

| 任务 | 状态 |
| --- | --- |
| proj#99 | 在做 |' --out _tmp/verify/evidence/ctrlchat-1-script.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '进度怎么样' --out _tmp/verify/evidence/ctrlchat-2-say.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/ctrlchat-3-stop.json
```

看到这些才算好的：

- `ctrlchat-2-say.json` 主人收到的消息里：没有 `##` 小标题和 `| --- |` 表格线（改成了纯文字列表），末尾有「回复里的 @所有人、表格和小标题已由服务改成纯文字。」。代码块内的表格线不改这一条由行为测试守着（`tests/test_scenario_day.py` 的排版用例），ctl 这条链不演
- 同一回执里有「更正：proj#99 不在当前看板上，不能按“在做”说。」（实例刚起，看板上没有 proj#99）

聊天轮命令限时 ctl 走不到：假模型不真跑 shell 命令，制造不出一条真超时的命令。行为测试 `tests/test_acc_slim2_guards.py` 和 `tests/test_agents.py` 覆盖限时和提示；真环境验法：真实例里让主控在聊天里跑一条 `sleep 400` 一类的长命令，5 分钟（或实例配的 `chat_command_timeout_min`）后看主人收到停轮提示和转交后台的建议。



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `processing_emoji`：处理中表情
- `delivered_emoji`：直达送到了：给你那条消息加的表情回应（飞书的 emoji_type）
- `routing`：路由：“对话中”（`/talk 成员名`）多久没说话过期，分钟；短消息快速路径的字数上限。见 architecture.md、members.md
- `delivery`：投递：`max_hops` 3、`owner_max_chars` 300、`other_max_chars` 2000、`dedup_min` 30、`progress_gap_min` 10、`progress_max` 5、`owner_per_10min` 4、`owner_per_hour` 12、`pingpong_max` 3 和 `pingpong_min` 10（同一对智能体 10 分钟内来回 3 次后交给主控）、`merge_s` 120（同一发送方发给同一目标，离上次送不到这么多秒就等着合并）。见 architecture.md
- `context.enabled`：是否带前文
- `context.group_window_h`：只取这段时间内的消息
- `context.max`：群聊或私聊最多几条；话题里最多几条
- `context.max_chars`：单条前文截断长度
- `context.read_as`：读前文用的身份。`bot` 读不了群历史

## 容易看错的地方

- 排版改写只动投递出去给主人的那份，不改主控写进历史的原文；改没改以主人收到的文字为准，代码块内的表格线、小标题不该被动。
- 更正只认“说成在做”的写法：回复里只是提到编号（「proj#99 还没派」）不附更正；看板是按发话那一刻算的，说完之后任务上完看板不影响这一轮。
