# 渠道事件形状录制和回放

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors
<!-- covers: event-recording, recording-rotation, shape-export, shape-replay -->

## 子功能

- `event_recording.enabled` 写成布尔 `true` 后，飞书共享网关、lark-cli 和企微进来的事件在渠道入口按形状录到实例 `state/event-shapes.jsonl`：结构和键留着，正文和名字换等长占位，ID 换稳定假值
- 录制有大小上限和轮转：`event_recording.max_bytes`、`event_recording.rotate_files`；不覆盖旧文件，写不下或轮转位置满了就停录，消息收发不受影响
- `/status` 明说录制状态：打开中有一行提示；写不下、轮转满或导出清理后能不能继续，主人不用翻 state 文件
- `scripts/export_event_shapes.py` 把录制形状去重导出，并再扫一遍疑似真实值和键名；测试可用导出的 fixtures 离线回放缺字段、引用附件、卡片点击和群里多人 @ 的形状

## 怎么到这里（用户的角度）

- 主人要留一份真实渠道事件形状给修复或测试用时，在实例 `config.json` 打开 `event_recording.enabled`；拿到足够形状后先导出，再清 state 里的录制文件
- 主人随时发 `/status` 看录制是不是还开着、有没有因为写不下停录

## 用 ctl 怎么操作

`ctl say` 的假 IM 直投不经过渠道入口，但 `ctl event` 走真渠道入口注入——先经 `event_recording` 录形状、再分发，所以形状落盘这条链上能验到；脱敏细节、大小上限轮转、导出和回放由 `tests/test_acc_replay_shapes.py` 离线验收（注入的形状是ctl 自己构造的，真实渠道形状的采集仍在真环境做）。不连真飞书或企微。先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`：

```bash
START=$(./.agents/skills/verify-yonty-bot/ctl start --name event-recording --cfg '{"event_recording":{"enabled":true,"max_bytes":1048576}}' --out _tmp/verify/evidence/event-recording-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/event-recording-1-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '在吗' --out _tmp/verify/evidence/event-recording-2-say.json
./.agents/skills/verify-yonty-bot/ctl event --run "$R" --kind message --text '再发一句' --out _tmp/verify/evidence/event-recording-2b-event.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/status' --out _tmp/verify/evidence/event-recording-3-status.json
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/event-recording-4-stop.json
```

看到这些才算好的：

- `/status` 回执里有事件形状录制打开中的提示；录制写不下或轮转满时改成停录原因，消息收发仍正常
- `ctl event` 注入的那句（event-recording-2b-event.json 的 '再发一句'）过了渠道入口：实例 `state/event-shapes.jsonl` 里应多出一条 message 形状（正文是等长占位不是原文）。`ctl say` 的那句不在里面是对的——say 是假 IM 直投捷径，不经过渠道入口
- 形状文件里只有结构、键、等长占位和稳定假 ID；没有正文真值、真用户 ID、真群 ID。导出脚本去重后再次扫疑似真实值；回放 fixtures 的测试不联网、不连真渠道

## 容易看错的地方

- 这是隐私开关：只认布尔 `true`，字符串、数字都当关；打开不代表可以导出原事件内容，正文和名字本来就是占位。
- 轮转不覆盖旧文件：保留位置满了会停录，这不是消息收发故障；看 `/status` 的提示，导出或清理后下一条事件会继续录。
