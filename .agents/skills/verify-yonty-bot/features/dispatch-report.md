# 私聊派活到任务回报（主线）

> 1.1.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- 主人私聊派活，主控转交给项目主负责人（[转交]）
- 主负责人拆活派下去（[派活] 块），任务在后台跑，主人收到「开工」通知
- 任务做完（成员交回），回报往上交：下级的汇报进上级成员（主负责人）的收件箱，并叫醒它起一轮
- 主负责人的话原样直达主人（【负责人】开头），主控只收抄送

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

## 容易看错的地方

- 「proj#3 开工」不在 `say` 的当轮回执里。夹具把任务启动换成「直接置成 running」，真正的 start 事件要 `run-task` 同步跑任务时才写；下一拍 `tick` 投递这个事件。所以它出现在 `dispatch-6-tick.json`。编号容易记错：主负责人自己那一轮也占一个号（proj#2），派下去的活是 proj#3。
- 回报的规矩是「下级只交上级」：临时成员的完成**不会直接发主人**，是进主负责人的收件箱。在 state 的 inbox 里核，不要在主人消息里等。
- 主负责人那一轮是夹具用 `lead_step` 模拟收尾的（posted 写成 99 是夹具副作用，不是生产行为），所以「主负责人原话直达主人」最后一程在这个夹具里走不全；这一程的行为测试在 tests/test_upward_relay.py（成员 send 的 direct 记录、silent lead 的服务补发）。ctl 里能核到「回报进收件箱、上级被叫醒、抄送账记一行」，这已经覆盖服务自己写的全部中继代码。
- `[派活]` 块的仓库必须写 `{repo}`（ctl 会换成临时仓库路径），写别的路径会被服务退回（仓库不认识）。
- max_running=1：任务一个一个放，别急着连发几个派活然后奇怪为什么后面的没跑。
