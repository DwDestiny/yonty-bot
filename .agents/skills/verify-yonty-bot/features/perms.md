# 权限请求三选项

> 1.0.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- 危险的事（花钱、对外、读私密、不可逆、改配置、同事请求、项目外权限）要主人点头，统一记成权限请求，编号 pN
- 三个选项：允许一次（/allow pN）、总是允许（/always pN，绑在主体上成规则）、拒绝（/deny pN）
- 同事派的活、同事建的定时任务都是「同事请求」：主人批了才算数（不批的话活停在 pending、定时任务停在 proposed）
- /perms 看等你定的请求和已有规则；超时自动拒绝并挂起，7 天内还能补批

## 怎么到这里（用户的角度）

- 同事（不是主人）在私聊里找 bot 派活或建定时任务，主人在自己私聊里收到权限请求（飞书里是带三个按钮的卡片：允许一次、总是允许、拒绝）
- 主人点按钮，或者直接敲 `/allow p1`、`/always p1`、`/deny p1`

## 用 ctl 怎么操作

```bash
./ctl doctor --run "$R"
# 同事建定时任务这条链最简单：先排好主控的回复（[定时] 块是模型写的）
printf '好，我来建。\n\n[定时]\n名字: 同事看日志\n仓库: {repo}\n标题: 每 30 分钟看一遍日志\n时间表: 每 30 分钟\n范围-读: {repo}\n范围-工具: Read Grep\n发给: 主控\n任务书:\n读日志。\n' | ./ctl script --run "$R" --file /dev/stdin
./ctl say --run "$R" --as mate '建个定时任务' --out .factory/evidence/perms-1-mate.json
./ctl say --run "$R" '/perms' --out .factory/evidence/perms-2-list.json
./ctl say --run "$R" '/allow p1' --out .factory/evidence/perms-3-allow.json
./ctl state --run "$R" --out .factory/evidence/perms-4-state.json
```

看到这些才算好的：

- 同事发话后 `/perms` 列出「p1 同事请求：同事甲 建了一个定时任务 proj#S1」；`state` 的 perms 里这条 status 是 pending，schedules 里 proj#S1 是 proposed（没批不跑）
- `/allow p1` 的回执是「p1 允许一次。proj#S1…现在是：在跑。」；`state` 里请求变 allowed、定时任务变 active
- 拒绝走 `/deny`：请求变 denied，定时任务不跑（另起实例验这条，别跟允许混在一份里）

## 容易看错的地方

- 同事派活（不是建定时任务）也记同事请求：主控直接 [派活] 时任务先停 pending，主人 /allow pN 批。注意 /help 里的 `/approve 短名#N` 是兼容老写法的批法，三个选项的统一入口是 /allow、/always、/deny。
- 「总是允许」绑主体：/always 批了以后 rules 里多一条，同一主体同类请求不再问；换同事不盖。
- 主人自己派的活、自己建的定时任务不进权限请求（不用自己批自己），别拿主人身份验这条。
- 转交链上主负责人派的活不用主人批（它是项目的负责人，回执里写明「不用小王批」）；要验同事请求，就让主控直接 [派活]，别走 [转交]。
- 超时自动拒绝要等 24 小时量级，本地图不验；改状态文件里的时间戳不是用户走的路。
