# 一个项目挂多个仓库：合并项目、挪仓库、撤项目（5.6 方案）

> 状态：设计稿，读侧骨架已实现一半（见第 9 节 MR-1），写侧命令未实现。
> 本文举例一律用 shop、shop-admin、shop-plugin 三个假想仓库。

## 1. 问题和方向

现状一个项目只能挂一个仓库：仓库目录名就是项目短名，一个仓库被切成几个项目就各有一个主负责人，
没有命令能把它们并成一个项目，多余的负责人因为 `retire` 拒绝主负责人而退不掉。

方向只有一句话：**仓库仍然是干活的单位，项目变成“仓库的集合 + 归属容器”**。
任务、分支、工作树、线档案、定时、webhook 全部继续锚定具体仓库；
合并和挪仓库只改“这个仓库归哪个项目管”，不改任何在跑工作的执行现场。

## 2. 数据形状

### 2.1 新形状

`state/projects.json` 每项目一条，活跃项目：

```json
{
  "shop": {
    "lead": "=成员键",
    "repo": "/abs/shop",
    "repos": ["/abs/shop", "/abs/shop-admin"],
    "workflow": "可选", "accept_agent": "可选",
    "by": "主人", "at": 1730000000
  }
}
```

- `repos`：非空字符串列表，项目挂的仓库，**顺序即主次，第一个是本仓库**。
  全局唯一：一个仓库同一时间只能出现在一个项目的 `repos`/`repo` 里（按 realpath 判重）。
- `repo`：**旧读者兼容镜像**，永远等于 `repos[0]`。5.5.x 只读这个字段，
  新版本以 `repos` 为准、不用 `repo` 参与唯一性判断——因为旧版本换负责人会重写 `repo`（见 2.3），
  镜像可能和 `repos[0]` 短暂不一致，这不算损坏。
- 被合并/撤销的项目留**墓碑**，不写 `lead`/`repo`/`repos`：

```json
{
  "shop-admin": {"status": "merged", "into": "shop", "closed_at": 1730000000, "closed_by": "主人", "op": "po-a1b2c3d4"},
  "shop-plugin": {"status": "withdrawn", "closed_at": 1730000000, "closed_by": "主人", "op": "po-e5f6a7b8"}
}
```

### 2.2 为什么这样选，没选别的

| 候选 | 结论 | 理由 |
|---|---|---|
| `repo` 单值 + `repos` 列表镜像（选定） | 选用 | 旧版本零改动读懂；墓碑没有 `lead`/`repo`，旧版本对它天然“没有主负责人”而拒绝派活，等于自动失效 |
| 只把 `repo` 改成列表 | 否 | 5.5.x 所有 `.get("repo")` 读到 list，`realpath`、`path_text` 直接类型错误，降级不可读 |
| 另开 `repos.json` 新文件 | 否 | 两份事实要同步，写侧崩溃恢复多一个文件；旧版本完全看不见新归属，等于静默丢信息 |
| `repos` 里放对象 `{path, alias}` | 否 | 现在没有 per-repo 别名的需求，先留字符串；将来要加字段时列表元素升级成对象再扩 |
| 合并后删掉源项目条目 | 否 | 删掉后 `all_projects` 仍会从任务、成员记录里把旧短名推回来，且无法表达“已并入 shop”这个状态；墓碑自带去向和审计（op 号、时间、操作者） |

### 2.3 降级证明：退回 5.5.x 能不能读

结论：**能读，语义退化为“只认主仓库的一仓库项目”**。证据（5.5.x 行为，本 MR 未改这些性质）：

1. `members.pload` 只 `json.load` 后过滤非对象条目，不剥未知键；`repos`、`status`、`into`、`closed_*` 原样保留。
2. `wfpath.projects_error`（5.5.x 在 `app/wfpath.py:234` 附近）只检查外层是对象、条目是对象、`workflow` 形状，
   不看 `repo`/`repos` 类型，也不拒未知键——新形状不会被判“形状不对”。
3. `members.set_lead`（5.5.x `app/members.py:1890` 附近）写 `dict(旧条目, lead=..., repo=...)`，
   未知键全部保留；它只会把 `repo` 镜像重写成新负责人自己的仓库。这正是“镜像可能偏离 `repos[0]`、
   新版本不得以镜像为准”的原因，降级期最坏后果是镜像偏离，**`repos` 本身不丢**。
4. `set_switches`、`project_command list/show`、`lead_of` 只读 `repo` 单值，得到主仓库，行为等同降级前的单仓库项目。
5. 墓碑条目没有 `lead`/`repo`：旧版本 `lead_of` 找不到人，派活、handoff 被“没有主负责人”拦住，
   不会在已撤销的项目里开工；`all_projects` 里它还在名单里但不可用，可以接受（降级本来就不支持合并语义）。
6. `upgrade.py` 说明版本间回滚不删 `projects.json`（只有回滚到 5.0 之前才删），所以上面的读取路径真的会走到。

第 9 节 MR-1 附带了用 5.5.2 基线代码跑新形状文件的实证脚本结论（见“验证”一节）：
`pload`、`projects_file_error`、`project list/show`、`lead_of`、模拟 `set_lead` 后 `repos` 键仍在。

### 2.4 旧文件怎么读

没有 `repos` 的条目就是 5.5 旧形状：`entry_repos` 退回 `[repo]`，行为与 5.5.x 完全一致。
读侧统一入口（MR-1 已实现）：

- `members.entry_repos(e)`：一条记录的仓库清单，形状不对不猜，交给 `projects_file_error` 失败关闭。
- `members.repos_of_project(tk, proj)`：projects.json 写了以它为准；没写（升级前、手工登记不全）照旧从成员、任务反推。
- `members.repo_of_project(tk, proj)`：主仓库（`repos[0]`），只取一个仓库的旧调用方不变。
- `wfpath.projects_error` 新增校验：`repos` 必须是非空路径字符串列表；跨项目、项目内重复（按 realpath、展开 `~`）失败关闭。

## 3. 核心模型：编号命名空间 ≠ 归属容器

这是全篇最关键的一条，写侧所有规矩都从它推出来：

- 任务（以及定时 `#S`、webhook `#W` 编号）记录里的 `project` 字段是**编号命名空间**：它回答“`shop-admin#7` 这个编号指谁”，
  一旦写下**永不改写**。`num`、分支名、工作树、会话 likewise。
- “这个仓库现在归哪个项目管”是**归属容器**，唯一事实是 projects.json 的 `repos` 映射。
  新引入读侧helper（写侧 MR 实现）：`container_of_repo(tk, repo)` → 显式归属或按旧规则推导；
  `container_of_task(t)` = `container_of_repo(t.repo)`，查不到显式归属时退回 `t.project`。
- 由此得到两条推论：
  1. **合并/挪仓库不需要重写任何任务记录**，在跑的活字节不动，天然不中断；
  2. **旧编号天然能查能回**——`resolve("shop-admin#7")` 照旧按 `(project, num)` 命中，
     因为根本没人改它。`项目` 分组、闸门、看板、路由一律改用 `container_of_task`，不用 `t.project`。
- 新任务编号：`project_of(repo)` 现在以 projects.json 显式归属优先于“同仓库旧任务的短名”（MR-1 已实现），
  `next_num` 仍按目标项目全部历史任务的最大 num 递增。因为 `project` 字段不改写，
  `shop-admin#N` 和 `shop#N` 两个序列永远各走各的，**不存在重号问题**，也不需要“别名解析”这层设计。
- 成员、线的 `project` 字段不是编号，是**组织归属**，合并时直接改写成目标项目（见第 5 节）。

## 4. 命令设计

三条都挂在 `tasks.py project` 下，ops 表加 `do` 取值和 `--source/--repo/--confirm/--why` 参数。
**只允许“主人私聊主控”这条链**（与 `project --do set` 同一道校验：`project_command` 现已在 `app/members.py:1978` 验 write 链）。

### 4.1 预演 + 确认两段式（强制）

任何一条不带 `--confirm` 执行时**只预演不落任何变更**：

1. 主控算出完整 diff，写入 `state/project-ops/po-<id>.json`（`fsio.create` 独占新建，`status: prepared`，10 分钟过期）；
2. 回给主人一份人读预演单，**必须列出**：
   - 目标/源项目、合并前后各自的仓库清单和主仓库；
   - 会动的成员：谁的项目归属改写、谁是多余主负责人要当场退场、谁的下级要转挂、谁保持不动；
   - 会动的线：哪些在开的线改归属、线的负责人换成谁；
   - 会动的触发器：定时、webhook 各多少条，哪些继续、哪些因权限收窄规则被暂停（见 5.4）；
   - 在跑的活：`短名#N`、状态、所在仓库、归属变化（执行现场不动的确认）；
   - 项目级设置冲突：`workflow`、`accept_agent`、skillhub 挂载，目标项一律保留，源项目设置丢弃的警告；
   - 权限核对结论：逐成员“合并前后 read/mcp/devices/actions 不变或变窄”的核验结果；
   - 阻断项（如有）：层级超限、在跑任务在撤项目时存在等。
3. 主人在 IM 里点头，主控用**同一条命令加 `--confirm po-<id>`** 重跑；
   服务端校验 op 存在、未过期、请求指纹与预演时一致、调用链仍是主人私聊，才执行。
   没有匹配的 prepared op 而直接 `--confirm` 一律报错——保证“先看清单再动手”无法被跳过。

### 4.2 三条命令

```
tasks.py project --do merge     --project shop --source shop-admin
tasks.py project --do move-repo --project shop --repo /abs/shop-plugin
tasks.py project --do withdraw  --project shop-plugin [--why 一句话]
```

- **merge**：源项目的全部仓库并进目标项目（目标仓库在前、源仓库按序追加，主仓库不变）。
  源项目留墓碑 `status: merged, into: 目标`。一次并一个源；要并两个就跑两次（第二次预演反映第一次的结果）。
  目标项目的 `workflow`/`accept_agent`/skill 挂载保留，源项目这些设置不合并、在预演里明示丢弃。
- **move-repo**：把一个仓库从现属项目挪进目标项目仓库列表末尾。源项目剩多个仓库时只更新列表
  （主仓库被挪走时列表内下一个顶上并刷新 `repo` 镜像）；源项目被挪空时自动留墓碑（预演必须明说）。
  仓库本来就在目标项目 → 幂等返回“没有变化”。仓库不属于任何项目 → 视为挂入（预演措辞不同，规则相同）。
- **withdraw**：项目留墓碑 `status: withdrawn`，全体在岗成员退场、在开线关闭、触发器停止。
  **有未完结任务（含等回复、排队、open 的需求根）就拒绝执行**，预演列出来让人先收尾或取消；
  撤项目不打断在跑的活，所以宁可不撤。墓碑项目的仓库归属同时清空，仓库回到“无项目”状态，
  以后派活按目录名重新推导短名——旧编号仍然能查，因为它们在任务记录里没动过。

### 4.3 幂等

- op 文件记 `request_fingerprint`（动作+参数+相关状态摘要的哈希）和逐步骤状态。
  同一参数在预演有效期内重跑 → 复用同一个 prepared op，不新建。
- 已执行完的重跑：merge 时源已是目标墓碑、move-repo 时仓库已在目标、withdraw 时已是墓碑
  → 返回“没有变化”+ 上次 op 号，**不重复执行**。
- `--confirm` 同一个 op 号重跑：已 done 直接返回上次结果；applying 状态进恢复流程（第 6 节）。

## 5. 迁移规矩

### 5.1 编号和引用

- 任务、定时、webhook 的 `project`/`num`/`ref` 一律不改写；`shop-admin#7` 合并后永远能查、能回复、能 `[派活]` 引用。
- 新派到 shop-admin 仓库的活从合并那一刻起归 shop，编号走 shop 序列（`project_of` 显式归属优先，MR-1 已实现）。
- 回复、追加指令、batch 操作按 ref 命中任务本身，与归属无关，不受影响。

### 5.2 在跑的活不中断

任务进程、工作树路径、分支名、session_id、冻结的权限范围文件一个字节不动。
归属切换只影响：回报找谁（`container_of_task` → 目标项目主负责人）、闸门和看板归组、下一棒的规则快照。
正在跑的那一棒的提示词和规则快照不重算。

### 5.3 多余主负责人当场退场

- 目标项目主负责人留任；**源项目主负责人在合并事务内直接退场**，不走普通 `retire` 的
  “先换负责人”拦截（`app/members.py:1748` 的拦截是给手工操作用的；合并是整体事务，新归属同事务生效）。
- 源项目其他在岗成员：`project` 改写为目标项目，`repo`、权限、会话、token 一律不动。
- 源主负责人的直属下级转挂目标主负责人，更深的层级不动；转挂后超出层级深度限制的，
  **合并拒绝执行**并在预演里列出（不自动拆散别人的汇报线）。
- 退场成员的退场原因记 `项目并入 shop（op po-xxx）`，审计可查。

### 5.4 权限只许不变或变窄

- 成员的 `repo`（家仓库）、`perms`、`approved` 一字不动；`members.outside/effective`（`app/members.py:964/988`）
  以成员自己的 `repo` 算项目内外，`scope_file`（`app/members.py:1240`）冻结单个仓库——**保持这个语义**：
  项目有多个仓库绝不意味着成员自动能读写项目的所有仓库。
- 跨仓协调需要的目标仓库访问，合并后由主人走既有审批链单独批（预演单列出“哪些人缺哪些仓库的权限”提示，但不代批）。
- 挂在退场主负责人名下的定时/webhook：逐条比对迁移前后有效权限范围，
  能证明“转移到目标主负责人后不宽于原范围”（范围文件已冻结读边界时可证）的随成员转挂；
  证明不了的一律**暂停**并在预演列出，主人事后显式重挂。暂停是变窄，允许。
- 由此导出一条硬规矩：写侧实现里禁止出现“把目标项目仓库列表并进成员 perms/approved”的代码，
  评审时按这条查。

### 5.5 各状态对象怎么动

| 对象 | 规矩 |
|---|---|
| 任务记录 | 不改写（见第 3 节）；在读侧改用 `container_of_task` 归组 |
| 成员档案 | `project` 改写；`repo`/权限/会话不动；多余负责人退场 |
| 线（sibling） | 档案文件按仓库哈希存（`app/tasks_team.py:43`）天然不用搬；在开线的 `project` 字段改写，退场负责人名下的线转给目标主负责人 |
| 定时任务 | `ref`/`project`（编号命名空间）不改；挂退场人的按 5.4 转挂或暂停；fire 时按 `container_of_repo` 找主负责人 |
| webhook 盯梢 | 同定时；`#W` 编号不改 |
| team3 方案/held/handoff/note | 键是项目短名：源项目的在途方案整体改键到目标项目（无冲突时）；目标已有同版本方案冲突时合并失败、预演列出 |
| 需求树 | 任务不改写，`need` 引用天然不失效；`need_root_ref` 等读侧按 container 归组 |
| 群绑定 bindings | 值是项目短名的，合并时改成目标项目（主人可在预演里看到）；墓碑项目的绑定失了主负责人自然回到主控 |
| skillhub 挂载 | 记录键 `项目/技能`：源项目的挂载改键到目标；同名冲突保留目标的。实际链接落哪些仓库见影响面表 skillhub 行 |
| 飞书任务镜像 | 只读 `t.project` 分组，下次同步按新归属自然重排；历史 mirroring 不动 |
| 预算/历史/retro | 按任务走，不改写；聚合展示改用 container 归组 |

## 6. 崩溃恢复：要么全做完，要么像没做过

多个状态文件无法一次原子写，用**写前日志 + 恢复重放**，而不是回滚（回滚本身也会崩）：

1. `state/project-ops/po-<id>.json` 是唯一事实：`prepared`（无变更）→ `applying`（含完整执行计划、每步 before/after 和幂等键）→ `done`/`failed`。
2. 确认后先把 `applying` 和全步骤落盘，再按固定顺序改：`projects.json` → 成员 → 线 → 定时 → webhook → team3 → bindings → skillhub。
   每一步本身幂等（按“如果已经是目标值就跳过”写），每完成一步更新 op 文件步骤状态。
3. **恢复入口两个**：服务启动在迁移之前扫描 `applying` 重放剩余步骤；任何 project 写命令进来先抢
   `state/.project-ops.lock` 并先重放。重放用 op 里冻结的计划，不用现场状态重算（照搬 migrate5
   “先写 projects.json 再补成员、重跑不重复建负责人”的思路，`app/members.py:2920` 一带）。
4. 重放失败的步骤把人读错误写进 op（`failed`），主控下一次预演必须先说清这个烂摊子，禁止假装没发生。
5. 读侧一致性：`members.pload` 发现存在 `applying` op 时先尝试带锁重放；抢不到锁（说明有进程正在执行）就照盘读——
   中间态按第 5 节的对象顺序设计为“归属已切、墓碑未立”这类**可安全阅读**的形状（最多多看一个项目，不会放权）。
6. 临时文件：op 目录下的 `.tmp` 残骸启动时清理（`fsio.TMP_TAIL` 约定）。

## 7. 影响面表

### 7.1 按项目取仓库/按项目归组的直接读写点

行号是本工作树（含 MR-1 读侧改动）的现状；“改成”列是写侧目标。

| 位置 | 现在干什么 | 改成 |
|---|---|---|
| `app/members.py:672` `entry_repos` | MR-1 已加：读 `repos`/`repo` 清单 | 不变，写侧复用 |
| `app/members.py:686` `registered` | MR-1 已加：`fixed` 标记的显式归属 | 不变 |
| `app/members.py:693/698` `proj_of`/`lead_of` | MR-1 已按多仓库清单匹配 | 不变 |
| `app/members.py:821` `all_projects` | 任务+projects.json+成员三方并集 | 增加 `active_projects`（排除墓碑）给路由、展示用；`all_projects` 保留给编号解析 |
| `app/members.py:1878` `_proj_of_req` | 短名→单仓库 | 返回主仓库即可（MR-1 已改经 `repo_of_project`）；写侧 `--project` 接受墓碑并报错 |
| `app/members.py:1890` `set_lead` | 写 `repo` 单值 | MR-1 已保证多仓库条目镜像写 `repos[0]`；其余不变 |
| `app/members.py:1967` `project_text` | MR-1 已显示全部仓库 | 补墓碑状态行（已并入 X / 已撤销） |
| `app/members.py:1978` `project_command` | 只认 set/list/show | 加 merge/move-repo/withdraw 三个 do 与预演-确认链 |
| `app/members.py:2589/2601` `repos_of_project`/`repo_of_project` | MR-1 已加 | 不变 |
| `app/members.py:2920` `_projects5`/`migrate5` | 5.0 迁移写单仓库形状 | 不动；新形状不是迁移写出来的，是命令写出来的 |
| `app/tasks.py:3139` `project_of` | MR-1 已改为显式归属优先 | 不变 |
| `app/tasks.py:3154` `next_num` | 按项目最大 num 递增 | 不变（命名空间不改写所以不会撞） |
| `app/tasks.py:3179/3194` `resolve` | 按 `(project, num)` 精确命中 | 不变（这就是旧编号不失效的原因）；补一条测试锁定 |
| `app/tasks.py:426` `task_rules_input`、`:1930` `_is_project_lead_node` | 按 `t.project`/`lead_of` 取项目规则、认主负责人 | 规则快照仍按编号命名空间取项目配置即可（目标项目配置经 container 查），逐处过一遍 |
| `app/team.py:436` `repo_of` | 取“这个项目最近任务的仓库”当版本仓库 | 多仓库项目改成按 container 归组后逐仓库取；版本负责人语义见 7.2 |
| `app/team.py:468` `plan_check`、`:541` `gate`、`:657` `board`、`:317` `plan_of` | 全部按 `t.project == 项目` 过滤分组 | 统一换 `container_of_task`；team3 键迁移见 5.5 |
| `app/skillhub.py:549` `project_repo` | 项目→单个仓库 realpath | 改成 `project_repos` 列表；`:743` mount、`:778` unmount 对项目全部仓库逐个挂/摘（每仓库独立幂等），`:923` prepare_worktree、`:976` wire 按调用任务的具体仓库不变 |
| `app/bridge_routing.py:153` `projects`、`:468` `handoff_target` | 路由项目集合、按项目找主负责人 | 集合改用 `active_projects`；handoff 落到 container 的主负责人 |
| `app/bridge_marks.py:618` 一带 `task_cmd` | 成员派活校验“仓库归其项目” | 校验目标仓库的 container 与成员项目一致；跨仓仍须显式权限，不放宽 |
| `app/scheduler.py:312/456/509/542/632/791` | 定时建、改、fire、探针全用记录里的 `project`/`repo` | 记录不改写；fire 找主负责人改走 `container_of_repo`；列表展示按 container 归组 |
| `app/webhook.py:273/303` | 盯梢记录带 `project`、`#W` 编号 | 同定时，不改写；触发时按 container 找归属 |
| `app/feishu_tasks.py:455` | 镜像按 `t.project` 分 section | 改按 container 归组（bridge_channels 的展示同理，但本件不动该文件，留给写侧 MR） |
| `app/members.py:2037/2181` `trigger_add`/`fire`、`:2389` `deliver` | 触发器归属、fire、回报按成员/项目 | fire/回报找主负责人走 container；转挂和暂停逻辑在写侧命令里 |
| `app/retro.py:138` `report` | 复盘按项目聚合 | 聚合键换 container |
| `app/tasks_quota.py:262`、`app/tasks_finish.py:212`、`app/delivery.py:156/181` | 额度前缀、收尾、投递按项目 | 逐处把 `t.project` 过滤换成 container 或确认编号语义本来就对 |
| `app/pack.py:634/1285`、app/tasks_run.py:461` | 模式包条件、验收 agent 按项目取 | `accept_agent` 读目标项目条目即可（container 反查）；pack 条件值维持任务自身字段 |
| `app/hooks/scope_guard.py:863/869` | 读边界/放权钩按范围文件 | 不变：范围冻结在单仓库，多仓库不自动放宽（5.4 硬规矩） |
| `app/wfpath.py:234` `projects_error` | MR-1 已加 repos 形状校验 | 写侧补墓碑字段形状校验 |
| `app/wfpath.py:289` `project_set_command` | 拼 set 命令提示 | 不变 |
| `scripts/scaffold.py:162`、`app/hooks/private_guard.py:63` | 读 projects.json 保护工作流 | 已经过 `projects_error` 统一校验；工作流只认活跃项目条目（墓碑没有 workflow 字段，天然跳过） |

### 7.2 版本负责人工作流的专门问题

现在“一个项目一个版本一个 MR”的前提依赖一项目一仓库（`team.repo_of` 拿唯一仓库）。
多仓库项目里一个版本的活可能落在多个仓库：设计定为**一个版本 × 每个被触及的仓库各一条分支/合并请求**，
`plan_check` 按 container 分组后按任务各自仓库校验，不再假设唯一仓库。
这块改动集中在 `app/team.py` 和 docs/workflow.md，单独一个 MR（见下），不在项目命令 MR 里夹带。

## 8. 还没核实 / 风险

- `team3.json` 在途方案的键迁移：方案内部可能按项目名记了别的引用（held、handoff 的目标字段），写侧实现前要逐字段核对。
- `accept_agent` 与多仓库的交互：云端任务按仓库克隆，agent 可用性按成员不按仓库（已核），但 accept 时“哪个仓库的验收”语义要在 team MR 里定。
- skillhub 已挂载的符号链接搬家：多仓库逐个挂时，挂载记录里没有 per-repo 状态，重放要能区分“这个仓库挂没挂上”。
- 定时/webhook 转挂的权限比较算法：`effective` 的输出形状稳定，但“不宽于”对 MCP/devices/actions 的集合语义要逐类定义，写侧 MR 里给比较函数和测试。
- 群绑定里值可能是成员名或仓库路径（`handoff_target` 三种都收），合并时只改写纯项目短名的绑定，其他不动——写侧要核对 bindings 真实取值分布。
- bridge_channels.py 的展示按 `t.project`/`plan` 分组，本件按任务书不动它；写侧 MR 需要改时先和正在改那两个文件的活对齐。

## 9. 拆分（每个 MR ≤ 800 行，可独立合并）

| MR | 内容 | 判据 |
|---|---|---|
| **MR-1 读侧骨架（本件已交）** | `entry_repos`/`repos_of_project`/`repo_of_project`；`registered` 显式归属；`project_of` 显式优先；`projects_error` 校验 repos；`project list/show` 显示多仓库；降级证明 | `tests.test_projects` 多仓库 3 条新测试 + 全量 56 条绿；`test_repo_docs`/`test_split_modules`/`test_i18n_static`/`test_secret_scan` 绿；新旧形状都可读 |
| MR-2 container 读侧 | `container_of_repo/container_of_task/active_projects`；team、scheduler、webhook、retro、delivery、quota、feishu_tasks 的归组切换；墓碑在 list/show 的显示 | 合并场景的纯读取测试：不动任务记录，看板/闸门/列表按目标项目归组；既有测试全绿 |
| MR-3 事务骨架 | `state/project-ops/` op 文件、锁、预演生成、恢复重放、幂等表；只用 move-repo 单仓场景打通 | 崩溃注入测试：在每个步骤后 kill，重放后状态等于一次性执行；重复 confirm 不重复执行 |
| MR-4 merge/withdraw | 合并与撤项目两条命令、成员退场与转挂、触发器收窄规则 | 多余主负责人当场退场不卡“先换人”；权限前后逐项比对测试；拒绝场景（层级超限、在跑任务撤项目） |
| MR-5 team 工作流多仓库 | 7.2 的版本×仓库矩阵、`team.repo_of` 拆解、workflow 文档 | 跨仓版本的 plan_check/gate/board 行为测试 |
| MR-6 skillhub 多仓库 | mount/unmount 逐仓库、挂载记录 per-repo 幂等 | 挂载/卸载在双仓库项目的进出门测试 |

MR-2 到 MR-6 全部以本文为准；实现中如发现事实与本文冲突，先改本文再改代码。

## 10. 验证记录

- MR-1 红绿证据：红（实现前）`AttributeError: repos_of_project`、`shop-admin != proj`、形状校验缺失三处失败，
  红状态已单独提交（`56020ae`）；绿（实现后）三条新测试通过，`tests.test_projects` 全量 56 条通过。
- 降级实证（真的拿 5.5.2 基线代码跑过，`git archive 692f2d6` 抽 `app/` 建实例，先用手工把 projects.json
  改成新形状，再全程只用旧代码读写）12/12 通过：
  1. `pload` 完整读出 `repos` 列表和墓碑全部未知键；
  2. `projects_file_error` 为空——旧校验不把新形状当损坏；
  3. `project list`/`show` 正常，显示主仓库；墓碑项目在 list 里显示“没有主负责人”，派活链被拦住；
  4. `lead_of('shop')` 命中；按第二仓库反查负责人在旧版本查不到（退化语义，符合预期）；
  5. 用旧版本 `project --do set` 换负责人之后，`repos`、`status`、`into`、`op` 等未知键原样保留，
     `repo` 镜像被重写为新负责人仓库（这正是 2.1 说的“镜像可能偏离、新版本以 repos 为准”的现实来源）。
- IM 主链路实证（verify-yonty-bot，假 IM 假 Claude 实例）：把运行中实例的 projects.json 加成双仓库形状后发 `/projects`，
  bot 回复“仓库 <工作目录>/proj、<工作目录>/shop-plugin”两个仓库都在，证据 `_tmp/verify/evidence/projects-multirepo.json`。
