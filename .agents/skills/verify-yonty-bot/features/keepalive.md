# 主控私聊的常驻进程

> 1.1.0 · 2026-12-19 · 维护：Yonty Bot contributors
<!-- covers: keepalive, prime, turn-ms, chat-session-cache, warm-compact, prime-failure, upgrade-label -->

## 子功能

- 主控私聊的模型进程是常驻的：同一个会话接着用同一个进程，不用每轮冷起（省掉每次几秒的起进程时间）
- 主人私聊的 `agy` ACP 也接入常驻进程复用（`reuse=1`）：`agy-acp --keepalive` 多轮循环、每轮状态/配置复查，`bridge_keep` 扩展支持 `cwd`/`term_first`/`extra_sig`/`feed` 与按程序禁用期；`/new`、`/model`、超时、异常与工作区篡改即时收掉旧进程，群聊或只读 `/status`、`/model` 等跨会话绝不误关主人粘性私聊的常驻进程；`CHAT_KEEPALIVE_MIN=0`（`chat_keepalive_min` 写 0）关闭常驻，回落一次性冷起并以会话号续接；`bridge_keep._under()` 过滤已退出僵尸/死亡子进程（`Z`/`X` 状态），修复真实 `agy acp` 留下僵尸子进程导致常驻进程被误判有残留而每轮关闭的问题（真机验证连续轮次 `reuse=1`、`init=0ms`）。行为锚：`tests.test_perf65_keep.AgyKeepaliveTest.test_reuses_warm_acp_process`、`tests.test_perf65_keep.AgyKeepaliveTest.test_keepalive_zero_disables_agy_pool_and_uses_cold_resume`
- 每轮结束实例日志写一行 `turn-ms`，最后一列 `reuse=1` 是接着用了常驻进程，`reuse=0` 是这一轮新起的
- 程序不认流式输入（读到标准输入末尾才开工的那种）时退回一轮一个进程，不丢消息；日志写一行 `chat keepalive`
- 设置、规则、会话变了冷起；到上限、闲置超时（`chat_keepalive_min`，缺省 15 分钟）、内存超线、服务停，都收掉
- 新会话先发固定开场白（`prime`）。它没发成时这条消息照样回：额度用完走额度暂停的回执；别的原因换新会话号再开，日志有 `prime failed`、没有 “already in use”。行为测试 tests/test_prime.py

- 版本显示：升级完成/失败/排队/已是最新的回执、`/status`、启动日志、自动更新提醒、`/updates` 都走同一个显示函数，`yonty-bot.json` 记的 `builds` 大于 0 写“6.0.0 之后第 N 次更新（短提交）”（英文单复数），0 次只写版本号，老记录带短提交；升级回执统一写“从 … 升到 …”
## 怎么到这里（用户的角度）

- 主人在飞书私聊里连续跟 bot 说话：第二条起的回复明显比第一条快，背后就是接着用常驻进程
- 不需要任何操作；想确认就看实例日志 `logs/bridge.log` 里的 `turn-ms` 行

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/keep-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '好的' --out _tmp/verify/evidence/keep-1-script.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '帮我写一页文档' --out _tmp/verify/evidence/keep-2-say.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '再写一页' --out _tmp/verify/evidence/keep-3-say.json
# 实例日志在运行目录里：tmp/*/home/bots/demo/logs/bridge.log
grep turn-ms "$R"/tmp/*/home/bots/demo/logs/bridge.log | tail -3
```

看到这些才算好的：

- 每句需要模型的话（不是斜杠命令）都在日志里留下一行 `turn-ms p2p:oc_p ...`；`grep` 找得到
- ctl 夹具把 `stream_claude` 整个换成假的（常驻进程机制在真的 stream_claude 里面），所以 ctl 实例里 reuse 恒为 0、也没有 `chat keepalive` 行——这里核到的是「日志有这一列、轮次计时在写」
- 常驻机制本身（接着用同一进程 `reuse=1`、身份每轮登记结束撤销、设置/规则/会话变了冷起、闲置收掉、不认流式输入退回一轮一个且不丢消息）的行为测试在 tests/test_chat_keep.py，用认流式输入的假程序端到端跑

```bash
python3 -m unittest tests.test_chat_keep -v
```



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `chat_max_turns`：聊天一轮最多走多少步。到了不硬停，再给 4 步让它把剩下的派成任务；`0` 不限。步数由 Claude Code 自己数，按每条消息算（主控私聊的常驻进程里也一样，见 `chat_keepalive_min`）；到了就关掉常驻进程，收尾另起一个进程接着这个会话
- `claude_timeout_min`：单条消息最长处理时间
- `cold_ctx`：缓存凉了，上下文不超过它的照样接着
- `compact_window`：传给 Claude Code 的 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`，最小 `100000`
- `max_ctx`：上下文超过它就不接，带着档案新开
- `warm_compact`：线空闲快到缓存过期、上下文大于 `cold_ctx` 时，服务趁热压一次
- `warm_min`：上次用过多少分钟以内算缓存还热，接着用
- `cache_ttl`：传给 Claude Code 的 `CLAUDE_CODE_PROMPT_CACHE_TTL`：`5m` 或 `1h`
- `prime`：固定开场白，见 cache.md
- `new_session_commands`：私聊里发这些词开新会话
- `p2p_idle_hours`：私聊闲置多久开新会话
- `p2p_window_h`：只取这段时间内的消息
- `group_idle_hours`：群里（不在话题中）闲置多久开新会话
- `topic_max`：群聊或私聊最多几条；话题里最多几条
- `tasks.sibling_max_ctx`：上个会话的上下文超过这么多 token 就不再接着，新开会话读档案
- `tasks.sibling_warm_min`：同一件事的负责人会话多少分钟内用过（提示缓存 1 小时内还热），新任务就分叉接着它

## 容易看错的地方

- `turn-ms` 只在需要模型的轮次写：斜杠命令由服务直接答，日志里不会有行。验的时候先发一句普通的话再找。
- `reuse=0` 不是毛病：第一条消息本来就冷起；夹具里每条都是 0 是退回形态，不是常驻功能坏了。
