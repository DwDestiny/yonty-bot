# 权限请求三选项

> 1.1.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- 危险的事（花钱、对外、读私密、不可逆、改配置、同事请求、项目外权限）要主人点头，统一记成权限请求，编号 pN
- 三个选项：允许一次（/allow pN）、总是允许（/always pN，绑在主体上成规则）、拒绝（/deny pN）
- 同事派的活、同事建的定时任务都是「同事请求」：主人批了才算数（不批的话活停在 pending、定时任务停在 proposed）
- /perms 看等你定的请求和已有规则；超时自动拒绝并挂起，7 天内还能补批

## 怎么到这里（用户的角度）

- 同事（不是主人）在私聊里找 bot 派活或建定时任务，主人在自己私聊里收到权限请求（飞书里是带三个按钮的卡片：允许一次、总是允许、拒绝）
- 主人点按钮，或者直接敲 `/allow p1`、`/always p1`、`/deny p1`

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/perms-0-doctor.json
# 同事建定时任务这条链最简单：先排好主控的回复（[定时] 块是模型写的）
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --file - --out _tmp/verify/evidence/perms-1-script.json <<'EOF2'
好，我来建。

[定时]
名字: 同事看日志
仓库: {repo}
标题: 每 30 分钟看一遍日志
时间表: 每 30 分钟
范围-读: {repo}
范围-工具: Read Grep
发给: 主控
任务书:
读日志。
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate '建个定时任务' --out _tmp/verify/evidence/perms-2-mate.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms' --out _tmp/verify/evidence/perms-3-list.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-4-before.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/allow p1' --out _tmp/verify/evidence/perms-5-allow.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/perms-6-after.json
```

看到这些才算好的：

- 同事发话后 `/perms` 列出「p1 同事请求：同事甲 建了一个定时任务 proj#S1」
- 批准前 `perms-4-before.json` 里这条请求 status 是 pending，schedules 里 proj#S1 是 proposed（没批不跑）
- `/allow p1` 的回执是「p1 允许一次。proj#S1…现在是：在跑。」；批准后 `perms-6-after.json` 里请求变 allowed、定时任务变 active
- 拒绝走 `/deny`：请求变 denied，定时任务不跑（另起实例验这条，别跟允许混在一份里）

## 容易看错的地方

- 建定时任务的回执里会写「主人发 `/schedule approve proj#S1` 批了才跑」。这句话是定时任务模块写的，它不知道服务随后会把这件事包成权限请求 p1。`/schedule approve` 是绕过权限请求账本的旁路：它只把定时任务改成 active，不把 p1 记成已定。验「权限请求三选项」必须用 `/allow p1`：它执行同一个批准动作，同时把 p1 记成 allowed。不要把回执里的 `/schedule approve` 当这条链的验收命令。
- 同事派活（不是建定时任务）也记同事请求：主控直接 [派活] 时任务先停 pending，主人 /allow pN 批。注意 /help 里的 `/approve 短名#N` 是兼容老写法的批法，三个选项的统一入口是 /allow、/always、/deny。
- 「总是允许」绑主体：/always 批了以后 rules 里多一条，同一主体同类请求不再问；换同事不盖。
- 主人自己派的活、自己建的定时任务不进权限请求（不用自己批自己），别拿主人身份验这条。
- 转交链上主负责人派的活不用主人批（它是项目的负责人，回执里写明「不用小王批」）；要验同事请求，就让主控直接 [派活]，别走 [转交]。
- 超时自动拒绝要等 24 小时量级，本地图不验；改状态文件里的时间戳不是用户走的路。
