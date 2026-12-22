# 主控聊天回复的排版、更正和命令限时

> 1.1.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: ctrl-chat, markdown-plain, chat-command-timeout, chat-board-followup -->

## 子功能

- 主控回复里的 @所有人、Markdown 表格和小标题在投递时改成纯文字列表，回复末尾带一句「回复里的 @所有人、表格和小标题已由服务改成纯文字。」；代码块里的内容不改
- 别家智能体当主控时，能拿到增量文字的经同一条流式卡片开、改、关；拿不到增量的也在收尾一次写满同种卡片；纯文字投递去掉加粗、斜体、行内代码记号
- agy 当主控走 ACP 时被护栏拒了一步以后不再动：被拒以后 60 秒没有新的工具调用，服务先发 `session/cancel` 取消这一条提示再续发一句“上一步被拒：原因…，换个做法或交回”，一轮只推一次；推完又停、取消不理就按没跑完收尾，回执写明被拒的是哪一步、为什么（成员任务轮同一条，见 members）
- 看板更正：主控把当前看板没有的任务编号说成“在做”（`proj#N` 在做 一类写法），服务在回复后附一句「更正：proj#N 不在当前看板上，不能按“在做”说。」；只说进度的编号写法才算，提及不算
- 主控注记不外泄：主控当场敲的服务命令没办成时，服务给主控的注记（用法、为什么没办成）只回给主控自己，不附进给主人的回话；主人只看到主控自己写的话。验：回放测试 `tests.test_members` 里名字带 controller note 的几条（`python3 -m unittest -k note tests.test_members`）。
- 主控每轮带成员花名册：主人私聊这一轮的提示末尾有 `[成员]` 段，列在岗成员的名字、主人加的别名、头衔、项目，名单变了才带（跟看板共用一个记号）；主人叫别名时主控知道是谁
- 聊天轮命令限时：主控聊天一轮里单条 shell 命令超过 `chat_command_timeout_min`（默认 5 分钟）仍无结果，服务停掉这一轮并提示把长活转交后台任务；已经后台化并返回结果的命令不算
- 真人对话轮硬禁静音：真人消息叫起的这一轮跑 `tasks.py quiet` 被当场拒收（已交 `tasks.py reply` 的轮次同样拒）；空回复退回一次问清，回执指明跑 `tasks.py reply` 交正文。验：行为测试 `tests/test_reply_channel.py`（21 条）
- 显式发话锁定最终回复：主控跑 `tasks.py reply`（`--text` 单行、标准输入多行）后，这一轮收尾按它发，之后模型再吐的尾音不覆盖也不重复发；多步流式里显著短尾段落不顶掉已推的长文。验：`tests/test_reply_channel.py`，真流式假 CLI 链路照本文件「别家主控的流式卡片」一节
- 内部机轮默认静默：任务回报、投递这类轮次没交 `tasks.py reply` 就一个字不发——不用跑 `tasks.py quiet`，也不用把回复留空；静音轮流式卡片全程不推字（含 flush 和空推），要对人说话只有 `tasks.py reply` 一条通道

- `owner_read_transcripts`：实例 `config.json` 里的显式开关（默认 `false`）；只有主人私聊主控且设为 `true` 时才只读本机 `agy`/`claude` 会话记录 `transcript.jsonl`，凭据、写入、非私聊仍硬拦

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

### 别家主控的流式卡片：看开、改、关

`--stream real` 只把主控 CLI 的进程和增量读取换成真实现；HOME、PATH 和 IM 仍是夹具。要验流式卡片，再用 `--cfg` 做两件事：启用假 IM 渠道并打开 `stream_reply`，把 `devin` 指到下面这个会说 ACP 的假程序。假 IM 的发送记录不进普通 `messages`，在 `say`/`out` 回包的 `fake_outbox` 里看。

先造一个假 Devin CLI。它只够回答 `auth status`、`models list` 和 ACP 初始化，并在每次 prompt 时分五块吐增量文字：

```bash
mkdir -p _tmp/verify/stream-fake
cat > _tmp/verify/stream-fake/devin <<'EOF2'
#!/usr/bin/env python3
import json, sys, time
CHUNKS = ['**先说结论**：这次改动*整体*没大问题，`plain_inline` 只在纯文字投递时生效。\n\n', '第二段讲细节，要够长才能看到卡片改了好几次。流式卡片按累积文本推送，大约 300 毫秒或 80 字一次。', '详见[文档](https://example.com/doc)。\n\n', '```python\nprint("**代码块里的星号不动**")\n```\n\n', '最后一句收尾。']
a = sys.argv[1:]
if a[:2] == ['auth', 'status']:
    print('Logged in as someone@example.com'); sys.exit(0)
if a[:2] == ['models', 'list']:
    print('Available models (1 families)\n\nSWE-2 (swe-2)\n  swe-2-high  SWE-2 High  [262K context, Free]'); sys.exit(0)
if a[:1] in (['--version'], ['--help']):
    print('devin 1.0.0'); sys.exit(0)
w = lambda o: (sys.stdout.write(json.dumps(o, ensure_ascii=False) + '\n'), sys.stdout.flush())
note = lambda u: w({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 'sid-1', 'update': u}})
st = {'model': 'swe-2-high', 'thought_level': 'high', 'speed': 'standard'}
def options():
    return [
        {'id': 'model', 'name': 'model', 'type': 'select', 'currentValue': st['model'], 'options': [{'value': 'swe-2-high', 'name': 'swe-2-high'}]},
        {'id': 'thought_level', 'name': 'thought_level', 'type': 'select', 'currentValue': st['thought_level'], 'options': [{'value': x, 'name': x} for x in ('low', 'medium', 'high')]},
        {'id': 'speed', 'name': 'speed', 'type': 'select', 'currentValue': st['speed'], 'options': [{'value': 'standard', 'name': 'Standard'}]},
    ]
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    i, meth, p = m.get('id'), m.get('method'), m.get('params') or {}
    if meth == 'initialize':
        w({'jsonrpc': '2.0', 'id': i, 'result': {'protocolVersion': 1}})
    elif meth in ('session/new', 'session/load'):
        w({'jsonrpc': '2.0', 'id': i, 'result': dict({'sessionId': 'sid-1'} if meth == 'session/new' else {}, configOptions=options())})
    elif meth == 'session/set_config_option':
        k, v = p.get('configId'), p.get('value')
        if k in st: st[k] = v
        w({'jsonrpc': '2.0', 'id': i, 'result': {'configOptions': options()}})
    elif meth == 'session/prompt':
        for x in CHUNKS:
            time.sleep(0.2)
            note({'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': x}})
        w({'jsonrpc': '2.0', 'id': i, 'result': {'stopReason': 'end_turn', 'usage': {'inputTokens': 2, 'outputTokens': 1}}})
EOF2
chmod 755 _tmp/verify/stream-fake/devin
```

再启动专用验证实例、切主控、发一句话。`owner_id` 用零拼出来只是假 IM 要求的形状，不是真实 ID：

```bash
DEVIN=$(pwd)/_tmp/verify/stream-fake/devin
OWNER=$(python3 -c "print('ou_' + '0' * 32)")
CFG=$(python3 -c 'import json,sys; print(json.dumps({"channels":{"fake":{"enabled":True,"owner_id":sys.argv[1],"stream_reply":True}},"tasks":{"agents":{"devin":{"bin":sys.argv[2],"model":"swe-2-high"}}},"chat_keepalive_min":0}, ensure_ascii=False))' "$OWNER" "$DEVIN")
START=$(./.agents/skills/verify-yonty-bot/ctl start --name stream-card --stream real --cfg "$CFG" --out _tmp/verify/evidence/streamcard-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/streamcard-1-welcome.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/model 主控 devin' --out _tmp/verify/evidence/streamcard-2-model.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --timeout 60 '帮我写一页很长的文档，讲讲流式卡片' --out _tmp/verify/evidence/streamcard-3-say.json
python3 - <<'PYEOF'
import json
rows = json.load(open('_tmp/verify/evidence/streamcard-3-say.json', encoding='utf-8')).get('fake_outbox') or []
print([(r.get('op'), len(r.get('text') or ''), r.get('message_id'), r.get('stream_id')) for r in rows])
PYEOF
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/streamcard-4-stop.json
```

看到这些才算好的：

- `/model 主控 devin` 回「主控换成 Devin · swe-2-high」；这句由服务直接答，`model_calls_added` 是 0
- `streamcard-3-say.json` 的 `fake_outbox` 形状是：第一条 `stream_start`（开卡），中间至少两条 `stream_push`（改卡），最后一条 `stream_end`（关卡）；全程同一个 `message_id` 和 `stream_id`，没有第二个 `stream_start`
- 每次 `stream_push` 的 `text` 都是截至那时的累计全文，后一条以前一条为前缀；`stream_end` 带最终全文。卡片正文是富文本，Markdown 记号可以留着；“纯文字投递去掉行内记号”说的是没有卡片能力时的纯文字退路
- 普通 `messages` 里那句回执可以是空串：内容已经进了卡片，不再额外复制一条纯文字。拿不到增量、开卡失败或渠道没有卡片能力时的退路由 `tests/test_acc_ctrl_stream_card.py` 守（收尾一次写满或退成纯文字，且不残留开着的卡）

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
