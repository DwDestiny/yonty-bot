# ctl 验证工具：真智能体模式、wait 和渠道入口事件

> 1.0.0 · 2026-12-13 · 维护：Yonty Bot contributors

## 子功能

- `ctl start --agents real`：IM 仍假、消息照样拦下，但主控、负责人、成员用本机真的智能体 CLI（回执 `agents.roles` 全是 `real`）；`script`/`lead` 在 real 模式报错（真模型排不了回复）；real 模式默认 `disable_mcp: true`，不连任何真服务
- `ctl wait`：反复推拍子直到没有 approved/running 的任务（或超时），回执 `settled: true` 才算落定；成员对话轮也算任务
- `ctl event`：走真渠道入口注入一条事件——先经 `event_recording` 录形状、再分发，覆盖私聊/群 @ 消息、卡片动作、菜单事件；`say` 走假 IM 的直投捷径，`event` 才是渠道入口那条真路

## 怎么到这里（用户的角度）

这不是产品功能，是验证工具本身的三块：验「模型真实行为」用 `--agents real` 不用等真实例；验后台任务结果用 `wait` 收齐；验渠道层（录制、卡片回调、@ 判定）用 `event` 注入。

## 用 ctl 怎么操作

`--agents real` 和 `wait` 的照抄链就在 [../SKILL.md](../SKILL.md)「替身盖不住的」一节。`event` 走一遍（配合录制开着，能核到形状落盘）：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name ctl-event --cfg '{"event_recording":{"enabled":true}}' --out _tmp/verify/evidence/ctlevent-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --text '在吗' --out _tmp/verify/evidence/ctlevent-1-message.json
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --as mate --chat oc_g --chat-type group --text '大家好' --out _tmp/verify/evidence/ctlevent-2-group.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/ctlevent-9-stop.json
```

看到这些才算好的：

- `ctlevent-1-message.json` 的回执和 `say` 一样带 messages（私聊文字会被主控应答），但事件先过了渠道入口：开录制时实例 `state/event-shapes.jsonl` 里多一条对应形状（脱敏后的占位，不是原文；`ctlevent-2-group.json` 是同事在群里 @ 的形状）
- real 模式的边界照 SKILL.md：stop 回执的 `real_cleanup` 里 `left` 必须是空

离线、不装真智能体的机器上 `--agents real` 起不来是正常：doctor 会把原因写清。real 链的完整走法主幕僚在装了真 CLI 的机器上做。

## 容易看错的地方

- `say` 和 `event` 都能让 bot 回话，但 `say` 走假 IM 直投，不录形状、不过渠道入口的 @ 判定和卡片协议；验渠道层必须用 `event`，验业务对话用 `say` 就够。
- `wait` 超时返回 `settled: false` 不是工具坏了：是有任务没跑完，先用 `tasks`/`state` 看是谁卡着。
