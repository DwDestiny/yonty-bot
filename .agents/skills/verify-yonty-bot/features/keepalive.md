# 主控私聊的常驻进程

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors

## 子功能

- 主控私聊的模型进程是常驻的：同一个会话接着用同一个进程，不用每轮冷起（省掉每次几秒的起进程时间）
- 每轮结束实例日志写一行 `turn-ms`，最后一列 `reuse=1` 是接着用了常驻进程，`reuse=0` 是这一轮新起的
- 程序不认流式输入（读到标准输入末尾才开工的那种）时退回一轮一个进程，不丢消息；日志写一行 `chat keepalive`
- 设置、规则、会话变了冷起；到上限、闲置超时（`chat_keepalive_min`，缺省 15 分钟）、内存超线、服务停，都收掉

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

## 容易看错的地方

- `turn-ms` 只在需要模型的轮次写：斜杠命令由服务直接答，日志里不会有行。验的时候先发一句普通的话再找。
- `reuse=0` 不是毛病：第一条消息本来就冷起；夹具里每条都是 0 是退回形态，不是常驻功能坏了。
