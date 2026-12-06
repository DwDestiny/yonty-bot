# 私聊派活到任务回报（主线）

> 1.0.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- 主人私聊派活，主控转交给项目主负责人（[转交]）
- 主负责人拆活派下去（[派活] 块），任务在后台跑，主人马上收到「开工」通知
- 任务做完（成员交回），回报往上交：下级的汇报进上级成员（主负责人）的收件箱，并叫醒它起一轮
- 主负责人的话原样直达主人（【负责人】开头），主控只收抄送

## 怎么到这里（用户的角度）

- 飞书私聊里对 bot 说一句要干的活，如「帮我把文档写一页」
-  bot 回「开工」通知后，活就在后台跑；做完了 bot 再发消息回来

## 用 ctl 怎么操作

```bash
./ctl doctor --run "$R"
# 模型是假的，先排好主控和主负责人这一轮要说的话（真服务里这是模型自己想的）
./ctl script --run "$R" --text '[转交] proj 做'
cat > /tmp/lead.txt <<'EOF2'
[派活]
仓库: {repo}
标题: 写一页文档
角色: 开发
验证: true
任务书:
写一页文档，验证用 true 跑过就算成。
[/派活]
EOF2
./ctl lead --run "$R" --file /tmp/lead.txt
./ctl say --run "$R" '开工' --out .factory/evidence/dispatch-1-say.json
./ctl tasks --run "$R" --out .factory/evidence/dispatch-2-tasks.json
./ctl run-task --run "$R" --task proj#2 --out .factory/evidence/dispatch-3-run.json
./ctl tick --run "$R"
./ctl state --run "$R" --out .factory/evidence/dispatch-4-state.json
```

看到这些才算好的：

- say 的回执里主人收到「proj#2 开工：写一页文档」通知（成员、角色、模型一行）
- `tasks` 里 proj#2 状态 running，挂在临时成员（临时-proj-1）名下
- `run-task` 的回执里任务变 done（假成员真的干活交回）
- `tick` 之后 `state` 里：主负责人（负责人）的收件箱多了一条「留言」，署名 临时-proj-1，正文是成员的交回（结论行 + 服务注 proj#2 完成）；主负责人被叫醒起了新一轮（chat 为 true 的任务）

## 容易看错的地方

- 回报的规矩是「下级只交上级」：临时成员的完成**不会直接发主人**，是进主负责人的收件箱。在 state 的 inbox 里核，不要在主人消息里等。
- 主负责人那一轮是夹具用 `lead_step` 模拟收尾的（posted 写成 99 是夹具副作用，不是生产行为），所以「主负责人原话直达主人」最后一程在这个夹具里走不全；这一程的行为测试在 tests/test_upward_relay.py（成员 send 的 direct 记录、silent lead 的服务补发）。ctl 里能核到「回报进收件箱、上级被叫醒、抄送账记一行」，这已经覆盖服务自己写的全部中继代码。
- `[派活]` 块的仓库必须写 `{repo}`（ctl 会换成临时仓库路径），写别的路径会被服务退回（仓库不认识）。
- max_running=1：任务一个一个放，别急着连发几个派活然后奇怪为什么后面的没跑。
