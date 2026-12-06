# Yonty Bot 功能地图

> 1.1.0 · 2026-12-06 · 维护：Yonty Bot contributors

索引，也是全面回归时从上到下走的顺序。每份功能文件四节：子功能、怎么到这里、用 ctl 怎么操作、容易看错的地方。操作工具 `ctl` 在 skill 目录里，用法见 [../SKILL.md](../SKILL.md)；所有命令都在仓库根目录跑，写完整路径，证据放 `_tmp/verify/evidence/`（不进仓库）。

1. [斜杠命令](slash-commands.md)：/help、/status、/model、/agents、/members、/tasks
2. [私聊派活到任务回报](dispatch-report.md)：主线，主人私聊派活 → 主负责人拆活 → 任务后台跑 → 回报往上交
3. [成员直达 /talk](talk.md)：主人直接跟成员说话，/back 回主控
4. [权限请求三选项](perms.md)：允许一次、总是允许、拒绝
5. [定时任务](schedules.md)：[定时] 块建任务、/schedules、开关

还没写进地图的功能（改到它们时先补地图再验）：/upgrade 升级、旁听、webhook、企微通道、飞书任务同步、云端执行、PR 自动评审、设备租约、动作、复盘。
