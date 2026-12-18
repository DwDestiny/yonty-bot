# 项目、多仓库和主负责人

> 1.0.0 · 2026-12-12 · 维护：Yonty Bot contributors
<!-- covers: projects, project-alias, project-merge-split, project-secrets-lifecycle -->

## 子功能

- `/projects`：项目清单；一个项目能挂多个仓库，写主负责人、成员数和仓库数。`/projects init <仓库路径> [成员名]` 一步建成员并指定项目主负责人，重复发不再建第二个
- `tasks.py project --do list`：智能体看项目清单
- `tasks.py project --do show`：看一个项目的仓库、别名、主负责人和开关
- `tasks.py project --do set`：指定或更换主负责人；原来的下级跟过去
- `tasks.py project --do merge`：把几个项目合并成一个；不带 `--confirm` 只预演，盘面上不变，带了才执行
- `tasks.py project --do move-repo`：把一个仓库挪到别的项目；源项目只剩它时按合并处理
- `tasks.py project --do withdraw`：撤掉一个项目；还有没做完的活先拒，空的才撤干净
- `tasks.py project --do split`：合并错了把某个来源仓库和旧短名拆回去；预演和确认分开
- 合并、挪仓库、撤销、拆回只在主人私聊这条链上办；执行中断后服务重启要补完，补完后再重启不重复改
- 项目全生命周期密钥钩子：`merge` 目标键赢，冲突键改名为 `<源>/<名>` 并记录 `clear_origin`，失败记 `drop_failed`/`secrets_stuck` 不静默吞；`move-repo` 单仓迁出按合并走密钥迁移；`split` 密钥保留在容器项目并清掉来源项目的“总是允许”继承；`withdraw` 预演列出将清理的密钥元信息，确认后连同项目密钥文件清理
- 项目级停工已取消：合并预览不再提示项目级停工，撤销项目会同步清理残留旧停工键（`held`/`held_migrated`/看板笔记）；老实例 `state/team3.json["held"]` 启动自动迁为任务级 `held` 与 `held_migrated`（保留旧键支持回滚、未迁完失败关闭）

## 怎么到这里（用户的角度）

- 主人在私聊里说「scrm 和两个插件合成一个项目」「把插件仓库挪出去」「这个项目不要了」；主控核对人、仓库和没做完的活，先给预演，主人确认后执行
- 主人随时发 `/projects` 看现在有几个项目、每个项目挂哪些仓库

## 用 ctl 怎么操作

先按 [../SKILL.md](../SKILL.md) 起实例，把运行目录放进 `$R`。在仓库根目录逐字照抄：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/projects-0-doctor.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/projects' --out _tmp/verify/evidence/projects-1-list.json
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/tasks' --out _tmp/verify/evidence/projects-2-tasks.json
```

看到这些才算好的：

- `/projects` 是服务直接答（`model_calls_added` 是 0），初始实例能看到 proj 和它的主负责人
- 合并、挪仓库、撤销、拆回的完整链是智能体在那一轮真跑 `tasks.py project`；ctl 的假模型只会说写好的话，不替它执行 Bash，所以这条链用 tests/test_projects.py 的行为测试核，不在 ctl 表面假装跑通
- 验中断补完用测试夹具按真实写序杀在执行进程，不靠手编一个写序走不到的盘面



### 用户可改的配置键

以下键在 `config.json` 里用户可改，属本文件功能的调参；改它们影响上面链路的期待（超时、重试、上限）。说明照 [docs/config.md](../../../../docs/config.md)：

- `repos`：见 docs/config.md
- `platform`：见 docs/config.md
- `platforms.codeup.token`：`tasks.py mr` 给 Codeup 建合并请求用的个人令牌文件（新键）：写了它就不再看旧键 `tasks.codeup_token`。`platforms.codeup.api` 同理，不写是云效 OpenAPI 的地址
- `tasks.codeup_token`：旧键，等价于 `platforms.codeup.token`；两处都写时新键优先

## 容易看错的地方

- 预演的回执写会动什么，但 `state/projects.json` 一个字节不应变；只有带 `--confirm` 的那次才执行。
- 源短名合并后进 aliases：老任务编号还能查、能停（按任务编号停单个任务，项目本身没有停工）；合并预览不再提示项目级停工，撤销项目会同步清理残留旧停工键；老实例旧项目停工启动自动迁为任务级 `held` 并记 `held_migrated`（保留旧键支持回滚、未迁完失败关闭）；新任务用新容器短名编号。
- 撤掉再同名重建是新项目：`/tasks`、`/team` 不该带老项目的事。
- 主仓库挪走后成员按容器归属算，不按单个仓库名猜；`/projects` 的成员数不能因为主仓库挪走变 0。
