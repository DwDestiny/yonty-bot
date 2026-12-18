# 一个项目挂多个仓库（5.6 方案，已实现）

> 状态：已实现（5.6.0）：读侧和写侧命令（合并 `merge`、挪仓库 `move-repo`、撤项目 `withdraw`、拆回 `split`）均已实现。本文以任务书定稿为准重写，150 行以内。
> 举例一律用 shop、shop-admin、shop-plugin 三个假想仓库。

## 1. 问题和方向

用户原话：“把项目简化一下，怎么能单纯按照仓库分项目呢？……这应该是一个完整的项目”“解雇掉多余的负责人吧”。

方向：**仓库仍然是干活的单位，项目变成“仓库的集合 + 归属容器”**。任务、分支、工作树、线档案、定时、webhook 全部继续锚定具体仓库；合并只改“这个仓库归哪个项目管”，不改任何在跑工作的执行现场。

## 2. 数据形状（不许再加别的）

`state/projects.json` 每个活着的项目一条：

```json
{"shop": {"lead": "=成员键", "repo": "/abs/shop", "repos": ["/abs/shop", "/abs/shop-admin"], "aliases": ["shop-admin"], "workflow": "可选", "accept_agent": "可选"}}
```

- `repos` 是这个项目的全部仓库，第一个是主仓库；`repo` 是给旧版看的镜像，永远等于 `repos[0]`。没有 `repos` 就是旧形状：仓库清单读取等于 `[repo]`，但它不是显式归属，不盖任务历史和配置别名。
- `aliases` 是并进来的项目的旧短名。被并掉、撤掉的项目**直接删条目，没有墓碑、没有 status**。
- 任务、定时、盯着的工作记录里的 project 和编号**永不改写**，“shop-admin#7”永远能查能回。
- “这件活现在归哪个项目”另算：先按任务的仓库在谁的显式 `repos` 归属里，再按 project 名在谁的 `aliases` 里，都没有就是它自己的 project。

## 3. 冲突不失败关闭

- 同一个仓库出现在两条里（降级到旧版后被重新登记会这样）：**写了 repos 的那条赢**，日志和 /status 报一行。
- 两条都写了 repos 又抢同一个仓库：**文件里排前面的赢**，报一行。
- 名字既是别人的别名、又有自己的条目时：**别名赢**（那条没有 repos）。
- `wfpath.projects_error` 不再有 repo_dup 失败关闭；形状不对（repos 不是非空路径字符串列表、aliases 不是短名列表、workflow 形状）仍然失败关闭。

## 4. 读的入口（members.py，已实现）

- `container_of_repo(tk, repo)`：仓库归哪个项目（只认写了 `repos` 的显式归属），没登记空串。
- `container_of_name(tk, name)`：短名（含旧短名）归到哪个项目，别名赢，都不是是它自己。
- `container_of_task(tk, t)`：先仓库后别名再记录自身。
- `active_projects(tk)`：有条目的就是活的。
- `project_held(tk, x)`：停工核对走容器。（6.3.0 #349 起已移除项目级停工，改为单任务停工）
- `projects_conflicts(tk)`：冲突报告行。
- projects.json **按文件状态缓存**（st_ino + st_mtime_ns + st_size，和任务索引一个写法），每件任务每拍不许多读盘。

## 5. 编号和归组

- 仓库的新编号用哪个短名：条目写了 repos 时照条目；没写 repos 的一切照旧（别名配置仍优先），已有实例一个编号都不许变。
- `project_of` 已经显式归属优先：registered 把 repos 里每个仓库都登记成 fixed。
- **方案（team.json、plan_of）一律按登记时的原始 project 查**，不搬、不按归属换，所有调用处一致；**只有看板展示按归属归组**（容器组里的方案行汇总所有映射进来的原始短名）。

## 6. 读侧接线清单（MR-A 已做）

| 处 | 改法 |
|---|---|
| 停工（hold_project、/stop、/resume） | 先归别名再停容器；停的是容器全部仓库的活，held 键是容器名（6.3.0 #349 起已移除项目级停工，改为单任务停工） |
| team.held 各核对点（排队、额度、催办、停滞、/tasks、待办） | 一律 project_held / container_of_task（6.3.0 #349 起已移除项目级停工，改为单任务停工） |
| 找负责人（lead_of） | 短名先过别名；仓库对账走同一张归属表 |
| 看板 team.board | 展示按容器归组；方案、笔记按原始名汇总 |
| 复盘 retro“按项目” | report 加 cont 参数，调用处传 container_of_task |
| 飞书任务分组段 | section 按容器 |
| 成员派活 dispatch | 主负责人可以在自己项目的任何仓库派（按自己仓库的归属容器算）；普通成员照旧只能在自己的仓库派 |
| 派活一致核对 dispatch_block | proj_of 比对 proj 和 container_of_name 两个 |
| /status、/todo | 归属冲突摆一行，日志同一内容只记一次 |

权限一处不放宽：成员的仓库、范围、审批照旧按成员自己的仓库算，项目多仓库不等于成员能读写别的仓库（有测试钉住）。

## 7. 写侧（已实现）

- 命令：合并 `merge`、挪仓库 `move-repo`、撤项目 `withdraw`、拆回 `split`，挂 `tasks.py project` 下，只允许主人私聊主控这条链；预演 + `--confirm` 两段式。
- 合并改写成员、线的组织归属到容器；多余的主负责人退场（这就是“解雇掉多余的负责人”）；在跑的任务记录一个字不动。
- team 按仓库出合并请求、skillhub 逐仓库挂：同一块。

## 8. 降级证明（要点）

退回 5.5.x 能读：`repo` 镜像永远在，旧版只看到主仓库，退化为单仓库项目；`repos`、`aliases` 是未知键原样保留不丢。一个仓库被旧版重新登记会造成两条抢一个仓库——新版不失败关闭，按第 3 节的赢法算并报一行，主人手工改 projects.json。
