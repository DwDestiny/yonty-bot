# 菜谱（个人场景）

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors
<!-- covers: recipes, recipe-schedules, recipe-revoke -->

## 子功能

- 个人场景是给主控看的菜谱，在 `app/docs-agent/recipes/`：默认分工、Gmail 摘要、邮件提醒、X 提及、Cloudflare 扫密钥、PR 摘要
- 主人跟主控说一句要什么（「每天早上给我一份 Gmail 摘要」），主控读菜谱、报一遍要建什么缺什么，说行就照菜谱建成员、挂定时
- 缺能力直说还没接什么：不装、不建账号、不登录
- 说「不要了」照菜谱的「怎么收掉」停定时、退成员
- 主控用 `tasks.py docs recipes/<菜谱名>` 读一页；成员收回权限后定时和触发器的下一轮按当下权限现算，收回的不再带（5.7 起）

## 怎么到这里（用户的角度）

- 飞书私聊里对 bot 说「每天早上给我一份 Gmail 摘要」；主控回一段要建什么的说明，主人说行就建好；之后每天到点收到摘要

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/recipes-0-doctor.json
# 菜谱正文在实例里读得到（实例目录在运行目录 tmp/ 下）：
python3 "$R"/tmp/*/home/bots/demo/tasks.py docs recipes/gmail-summary | head -8
python3 "$R"/tmp/*/home/bots/demo/tasks.py docs recipes/default-division | head -8
# 主控链：排好主控的回复，主人说一句要菜谱里的事
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --text '你还没接 Gmail MCP，接上以后再来。要建的是：成员 邮差（探查模板）+ 每天 08:20 的定时。' --out _tmp/verify/evidence/recipes-1-script.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '每天早上给我一份 Gmail 摘要' --out _tmp/verify/evidence/recipes-2-say.json
```

看到这些才算好的：

- `docs recipes/gmail-summary` 读得出菜谱正文：先问清几条、缺能力直说「你还没接 Gmail MCP」、第一步建成员的命令形状、怎么收掉
- 主人的话交到主控（`recipes-2-say.json` 有模型调用）；菜谱本身只是主控的读本，服务没有「菜谱命令」，别在斜杠命令里找

## 容易看错的地方

- 菜谱不是模式包（那套 5.7 删掉了）：没有安装、没有启用计划，只是主控照着办的说明页。
- 权限批下来之后才建的定时，下一轮运行就带新权限；收回（`/perms revoke`）的下一轮就没有了——不用重建定时。
