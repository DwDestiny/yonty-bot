# 定时任务

> 1.2.2 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: schedules, schedule-block, schedule-switch, keyed-schedule, clone-hooks-note, schedread, schedupd -->

## 子功能

- 主控回复里的 [定时] 块建定时任务：名字、仓库、时间表（每 30 分钟 / cron / 一次 / 自定）、范围、发给、任务书
- `/schedules` 看全部；`/schedule 短名#SN` 加 pause、resume、stop、approve 开关或批准
- `tasks.py schedule`：主控建定时任务；同一个项目里同名不另建，要改用 `--replace 短名#SN` 整份重交
- `tasks.py sched --do list`：智能体列定时任务
- `tasks.py sched --do pause`：暂停
- `tasks.py sched --do resume`：恢复
- `tasks.py sched --do stop`：停用
- `tasks.py sched --do approve`：批准（有权限请求时转进同一个 pN 决定入口）
- `tasks.py trigger --do add`：把定时或外部事件触发器挂到成员身上
- `tasks.py trigger --do stop`：停掉触发器
- `tasks.py trigger --do list`：列触发器
- 建好后 state/schedules/ 下有记录和 scope.json；同一个项目里同名不另建，要改用 --replace
- 同事建的定时任务是「同事请求」权限请求，主人批了才跑；触发器每次开火按成员当下权限现算，收回的权限下一轮就没有
- 独立/无归属定时任务（`scope.json` 带 `repo`、不带 `member`）被读边界拦下后，护栏记 `guard_denied`，卡住交回时服务替它发 `schedread` 权限请求给主人（无“总是允许”）、挂起等批（等批期间定时跳拍不重开）；主人 `/allow pN` 仅更新 `state/schedules/<id>/scope.json` 的 `read` 并续跑，不改主负责人权限；主人 `/deny pN` 不改 `scope.json` 并按失败交回带 `pN`；挂在成员身上的定时任务照旧走成员 `member --do set` 加宽并同步下次触发范围；老 `scope.json` 缺 `repo` 在 `fire` 时补齐
- `/schedules` 清单能带主人私聊里建的任务标题：非主人在群里发由服务拒（「只有主人能看」），不露出任何标题或任务书；主人在群里发清单也被请移步私聊
- 定时和带权限范围的成员任务在独立 clone 加 bwrap 沙箱里跑：箱里 `--proc /proc` 是新 pid 名字空间里新挂的一份（只看得到自己的进程，Node 程序靠 `/proc/self` 找工作目录），`/proc/version`、`/proc/cpuinfo` 两个整机指纹被盖住
- 独立 clone 任务正常交回且有新提交时，若主仓库生效的提交钩子配置（含本地/全局/系统 `core.hooksPath` 与 `.git/hooks/`）没有在 clone 中运行，服务注会提醒合并前复核或手工执行；钩子目录在仓库外只报钩子名、不泄露宿主路径，全局 `core.hooksPath` 配成 `/dev/null` 时不提醒
- 沙箱不放回落在私密路径里的工具链：PATH 上的工具（PATH 目录、包根、安装根、软链落点、中间链）装在私密目录下（`~/.ssh`、`~/.config` 这些内置凭据目录、实例 `private.paths`、实例 state）时一律不放回，箱里读不到它旁边的文件、工具也起不来；任务回报里给主人一句「<工具> 装在私密目录 <目录> 下，带范围的成员在沙箱里用不了它；要用请装到别处」，同一个任务只说一次。任务的沙箱、钩子改写 shell 的箱、探针的箱同一条规矩；装在普通目录的工具照常能用
- 定时任务正常 `done` 不静默（6.11.0 起）：直属交付轮发 1–2 行精简服务回执（附 `/task <编号>`，不倒出多屏原始审计；显式 `send --kind 完成` 后不重复）；下级定时汇报仍完整进上级收件箱，并由唤醒的负责人对话轮原样汇报主人；显式 `send`/`ask` 按范围照常投递；失败/中断发 1–3 行精简告警，连续失败按既有规则暂停提醒。

## 怎么到这里（用户的角度）

- 主人在私聊里说「每 30 分钟看一遍日志」这类话，主控（模型）决定建定时任务
- 主人随时发 `/schedules` 看清单，发 `/schedule stop proj#S1` 停掉

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/sched-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl script --run "$R" --file - --out _tmp/verify/evidence/sched-1-script.json <<'EOF2'
好，我来建。

[定时]
名字: 看日志
仓库: {repo}
标题: 每 30 分钟看一遍日志
时间表: 每 30 分钟
范围-读: {repo}
范围-工具: Read Grep
发给: 主控
任务书:
读范围里的日志，有异常就投递给主控。
EOF2
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '建个定时任务' --out _tmp/verify/evidence/sched-2-create.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/schedules' --out _tmp/verify/evidence/sched-3-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/schedule pause proj#S1' --out _tmp/verify/evidence/sched-4-pause.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/sched-5-paused.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/schedule resume proj#S1' --out _tmp/verify/evidence/sched-6-resume.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" --as mate --chat oc_g --chat-type group '/schedules' --out _tmp/verify/evidence/sched-6b-mate-list.json
./.agents/skills/verify-yonty-bot/ctl state --run "$R" --out _tmp/verify/evidence/sched-7-active.json
```

看到这些才算好的：

- 建的那一轮回执里有「定时任务 proj#S1「看日志」建好了」和下次时间
- `/schedules` 列出 proj#S1；`state` 的 schedules 里 status active
- `/schedule pause proj#S1` 之后 state 里变 paused，`/schedule resume proj#S1` 变回 active
- 同事在群里发 `/schedules` 由服务直接拒，`model_calls_added` 是 0；回执有「只有主人能看」，没有「看日志」这个定时任务标题
- 定时任务的范围-工具写不认识的工具名、非 shell 的限定（`Read(路径)` 这类）都当场拒，和成员入口同一个判法
- 实例目录 state/schedules/ 下有 1.json 和 1/scope.json（范围-读、范围-工具写进去了；收尾前才看得到，默认收尾会删运行目录）



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `timezone`：定时任务、时间显示和交给智能体的 `TZ` 用的 IANA 时区，如 `Asia/Shanghai`、`UTC`。新建实例时 scaffold 会把探测到的系统时区写进来；不写或写空才按系统，取不到用 `UTC`

## 容易看错的地方

- 工具装在私密目录下时箱里用不了是设计，不是沙箱没搭成：任务回报里有「装在私密目录 … 下」那一句就是它。测试：`tests/test_sandbox.py` 的 `PrivateToolDirTest`（`~/.ssh`、`~/.config` 下的凭据目录、实例 state 三种落点都不放回、回报有那句话；落点在普通目录的照常能用）
- [定时] 块是主控（模型）写的，不是用户写的——所以先 `script` 排好再 say。直接发「[定时]…」当用户消息不算数。
- 同一个项目同名的第二个会被退回并提示 `--replace`；这不是失败，是设计（要验就照原样再建一次，回执里有「要改它，加 --replace」）。
- `/schedule` 单发（不带动词）回清单加用法，不交给主控；写错动词同样。
- 同事建的定时任务状态是 proposed 不是 active。验这条时发话用 `say --as mate`，批准用权限请求统一入口 `/allow pN`，见 [perms.md](perms.md)。
- `/schedule pause`、`resume`、`stop`、`approve` 漏写编号：回用法，不把定时任务清单贴出来（群里尤其不能带出主人私聊里建的标题）；单发 `/schedule` 回清单照旧。行为在 `tests/test_schedules.py` 的 `Commands.test_schedule_action_without_ref_returns_usage_not_the_list`。
