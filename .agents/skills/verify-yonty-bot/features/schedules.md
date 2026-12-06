# 定时任务

> 1.0.0 · 2026-12-06 · 维护：Yonty Bot contributors

## 子功能

- 主控回复里的 [定时] 块建定时任务：名字、仓库、时间表（每 30 分钟 / cron / 一次 / 自定）、范围、发给、任务书
- `/schedules` 看全部；`/schedule pause|resume|stop|approve 短名#SN` 开关
- 建好后 state/schedules/ 下有记录和 scope.json；同一个项目里同名不另建，要改用 --replace
- 同事建的定时任务是「同事请求」权限请求，主人批了才跑

## 怎么到这里（用户的角度）

- 主人在私聊里说「每 30 分钟看一遍日志」这类话，主控（模型）决定建定时任务
- 主人随时发 `/schedules` 看清单，发 `/schedule stop proj#S1` 停掉

## 用 ctl 怎么操作

```bash
./ctl doctor --run "$R"
cat > /tmp/sched.txt <<'EOF2'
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
./ctl script --run "$R" --file /tmp/sched.txt
./ctl say --run "$R" '建个定时任务' --out .factory/evidence/sched-1-create.json
./ctl say --run "$R" '/schedules' --out .factory/evidence/sched-2-list.json
./ctl say --run "$R" '/schedule pause proj#S1' --out .factory/evidence/sched-3-pause.json
./ctl state --run "$R" --out .factory/evidence/sched-4-state.json
```

看到这些才算好的：

- 建的那一轮回执里有「定时任务 proj#S1「看日志」建好了」和下次时间
- `/schedules` 列出 proj#S1；`state` 的 schedules 里 status active
- `/schedule pause proj#S1` 之后 state 里变 paused，`/schedule resume proj#S1` 变回 active
- 实例目录 state/schedules/ 下有 1.json 和 1/scope.json（范围-读、范围-工具写进去了）

## 容易看错的地方

- [定时] 块是主控（模型）写的，不是用户写的——所以先 `script` 排好再 say。直接发「[定时]…」当用户消息不算数。
- 同一个项目同名的第二个会被退回并提示 `--replace`；这不是失败，是设计（要验就照原样再建一次，回执里有「要改它，加 --replace」）。
- `/schedule` 单发（不带动词）回清单加用法，不交给主控；写错动词同样。
- 同事建的定时任务状态是 proposed 不是 active，主人 `/schedule approve proj#SN` 批了才跑——验这条把 script 的发话人换成 `--as mate`。
