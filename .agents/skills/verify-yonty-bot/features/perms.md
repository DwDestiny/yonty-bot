# 权限请求三选项

> 1.2.0 · 2026-12-12 · 维护：Yonty Bot contributors

## 子功能

- 危险的事（花钱、对外、读私密、不可逆、改配置、同事请求、项目外权限）要主人点头，统一记成权限请求，编号 pN
- `/allow`、`/always`、`/deny`：三个统一选项。`/allow pN` 允许一次；`/always pN` 总是允许并绑在主体上成规则；`/deny pN` 拒绝
- `/approve`、`/reject`：兼容老编号的批准、拒绝入口；pN 统一走权限请求账本，gN、mN、动作编号能找到对应请求时进同一个决定入口
- `/perms`：看等你定的请求、总是允许的规则、成员已批的项目外权限；收回用 `/perms revoke 成员 序号`
- 同事派的活、同事建的定时任务都是「同事请求」：主人批了才算数（不批的话活停在 pending、定时任务停在 proposed）
- 超时自动拒绝并挂起，7 天内还能补批
- 权限判定按中立能力表：角色档案写能力名，五家智能体各自翻成它的工具名判定；禁用工具写错能力名会当场说清，同类请求在同一主体上按同一套规则合并、总是允许和收回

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

- 同事建定时任务会先建权限请求 pN；同事看到的回执只写“已请主人批准”，批准入口写在主人收到的请求里。验「权限请求三选项」用 `/allow pN`：它执行批准动作并把 pN 记成 allowed。`/schedule approve proj#S1` 仍保留给主人用；只要这条定时任务有待批 pN，它必须转进同一个 perms 决定入口，不能绕过账本。
- 能力表判定本身不是主人手工路径：ctl 假模型不真执行成员建改命令；行为测试在 tests/test_members.py、tests/test_permcaps.py 和各家智能体适配测试里核。
- 同事派活（不是建定时任务）也记同事请求：主控直接 [派活] 时任务先停 pending，主人 /allow pN 批。注意 /help 里的 `/approve 短名#N` 是兼容老写法的批法，三个选项的统一入口是 /allow、/always、/deny。
- 「总是允许」绑主体：/always 批了以后 rules 里多一条，同一主体同类请求不再问；换同事不盖。
- 主人自己派的活、自己建的定时任务不进权限请求（不用自己批自己），别拿主人身份验这条。
- 转交链上主负责人派的活不用主人批（它是项目的负责人，回执里写明「不用小王批」）；要验同事请求，就让主控直接 [派活]，别走 [转交]。
- 超时自动拒绝要等 24 小时量级，本地图不验；改状态文件里的时间戳不是用户走的路。

## 收回已批的权限（/perms revoke）

- `/perms` 除了等批的请求，还列出每个成员已批的项目外权限（MCP、项目外读、设备、动作），每项带序号
- 收回：主人在私聊敲 `/perms revoke 成员 序号`；下一次定时和触发器运行就没有了（每次开火按成员当下权限现算范围，5.7 起）。正在跑的那一轮按它开工时定下的范围跑完
- ctl 验证（在上面_allow 流程之后，或任何空实例上）：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms' --out _tmp/verify/evidence/revoke-0-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/perms revoke 邮差 1' --out _tmp/verify/evidence/revoke-1-missing.json
```

- 空实例上 `/perms` 回「还没有总是允许的规则或成员已批的项目外权限。」；`/perms revoke 邮差 1` 由服务直接答（`model_calls_added` 是 0），没有这项就明说「没有第 1 条权限」，不抛给模型
- 建成员要主人批 MCP 这条链靠模型在任务里敲 `tasks.py member`，ctl 的假模型不真执行命令， ctl 表面走不通整条「批了又收」；全链行为测试在 tests/test_members.py、tests/test_schedules.py（批准→下一次触发带上；收窄→下一次没有；撤销整项→没有；触发器自己收窄的不放宽）
