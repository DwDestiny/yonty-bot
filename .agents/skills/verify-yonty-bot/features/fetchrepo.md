# 任务取项目外仓库

> 1.2.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: fetchrepo, fetch-always, fetch-mr-ref, fetch-credential-boundary, psecret-fetch -->

## 子功能

- `tasks.py fetch <仓库地址|MR链接> [--ref 分支]`：把项目以外的仓库取到本任务工作树 `_ext/<仓库名>/` 只读副本
- 合并请求链接认网页地址栏里的写法：GitHub 的 `/pull/6`，云效的 `…/change/6`（接口返回的 `change_requests`、`changeRequests` 也认）。地址被转到登录页时回“这个地址被转到了网页，不是仓库本身”
- 已登记平台且与本项目已登记仓库同一组织/命名空间的仓库直接取；跨组织、未登记主机或认不出的来源先请主人批准，批准后服务再取并把结果写进任务收件箱
- 已登记平台、路径里认得出组织的请求带“总是允许”：绑项目和“平台://host/组织路径”，这个项目以后取这个组织路径下的仓库不再问；不放宽到别的项目、别的 host、上级或兄弟路径、前缀相似的路径，项目改名、合并后按归属跟着走。路径只有一层的只能批一次，平台 `enabled=false` 时不放行
- `/perms` 按项目列出这些规则，`/perms revoke 项目短名 序号` 收回（写法同 [perms.md](perms.md) 的 `/perms revoke 主体 序号`：和成员同名的项目写 `项目:短名`），收回后下一次又问
- GitHub、Codeup 的 MR 链接经平台登记表解析，源分支和目标分支都取下来，回执写 `git -C _ext/<仓库名> diff 目标...源`
- MR 链接的代码按编号取：GitHub 取 `refs/pull/<编号>/head`，云效取 `refs/changes/<编号>/head`（平台登记表的 `review_ref`），不再拿源分支名去取 `refs/heads/<源分支>`。源分支合并后删了、或者在别人 fork 里（名字和本仓库另一个分支同名）也取得到，取到的一定是这个合并请求的最后一版；落进副本还叫源分支名（本地分支和 `refs/remotes/origin/<源分支>`），回执照旧写 `git -C _ext/<仓库名> diff 目标...源`
- 源分支和目标分支同名（fork 的 main 合到 main）：目标落在本地的 `main`，合并请求的代码落在本地分支 `mr-<编号>`（撞上仓库里已有的分支就往后加序号，如 `mr-7-1`），远端同名分支不被盖掉，回执写明是哪个。平台没有按编号的引用时退回按源分支名取
- 取不到时说人话：哪个合并请求、哪条分支在远端已经没有了（删了、改名了、在别人 fork 里）、或者账号没有读权限、下一步怎么办；git 原话脱敏后放在最后，地址里的用户名和令牌照旧不出现
- 再取同一仓库是更新：服务在 `state/fetch-stage` 重新克隆，整份换进 `_ext/<仓库名>/`，不在旧副本里跑 git（任务改得动它的 git 配置）；同一个合并请求期间有新提交或强推也取到最新；取失败时旧副本原样留着
- `_ext/` 副本落盘后去掉写权限，Write/Edit 被护栏拒；地址里的用户名和令牌不使用、不进回执和权限状态，凭据也不进任务
- 包含只读 `_ext/<仓库名>/` 副本的沙箱任务在换人交接（`agent_unbox`）与清理工作区时，经钉住的 `O_NOFOLLOW` 目录句柄恢复写位后安全删除，不跟随软链接；若删除失败则中止重建并明示原因
- 云效（Codeup）HTTPS 取仓库与合并请求链接的令牌注入：项目密钥 `codeup_token` 优先、主机兜底（单一真源 `resolve_codeup_token`），项目没配才回退主机 `platforms.codeup.token`；只有平台声明的 HTTPS 来源和默认端口才注入，其它来源、SSH、SCP、非默认端口、带用户名密码的地址不注入；带令牌的 git 子进程清掉 `GIT_CONFIG*`、`GIT_TRACE*`、`GIT_CURL_VERBOSE`、`GIT_ASKPASS` 再只放回本次注入，令牌不进任务、回执和决策日志；项目密钥坏文件失败关闭，报 `fetch.secrets_broken`，不回退主机令牌；项目令牌认证失败明确点名项目自己的令牌并指引 `tasks.py secret set <项目> <密钥名>`，不误报成主机账号没登录

## 怎么到这里（用户的角度）

- 主人照旧只派活；成员或任务里的智能体发现要看项目外仓库时自己跑这条命令。同组织的直接有回执，跨组织的先看到“要主人批准”，主人在权限请求卡片里允许一次后服务继续取
- 主人要确认的是“这个任务能不能看这个项目外仓库”，不需要把令牌、SSH 私钥或 git 凭据交给智能体。自己组里的仓库每次都要批的，选“总是允许”：请求正文写明项目、组织路径和只读，范围由服务算，成员带不进范围字段

## 用 ctl 怎么操作

ctl 的假模型不真执行 Bash，不能靠它真触发这条命令；这条链路由 `tests/test_fetchrepo.py` 用本地裸仓当远端验收。仍可照 [../SKILL.md](../SKILL.md) 起实例后核对命令面已经在服务里：

```bash
./.agents/skills/verify-yonty-bot/ctl doctor --run "$R" --out _tmp/verify/evidence/fetchrepo-0-doctor.json
```

看到这些才算好的：

- 实例 doctor 全 ok；行为测试里同组织直接取、跨组织先批、MR 源目标分支、只读副本、凭据不进回执、沙箱发件箱链路都有覆盖；“总是允许”从假 IM 走：问 → 总是允许 → 同项目下一个任务直接取，别的组织、像但不相同的路径、别的项目仍问，`/perms` 收回后又问

## 容易看错的地方

- `_ext/<仓库名>/` 是服务管的只读副本，不是让任务在里面改代码；就算放开权限改了，也只是这份副本，不会同步回远端。要改先复制到工作树别处。
- MR 链接先按平台解析；批准前不联网问分支，批准后才取源分支和目标分支。
- 取合并请求失败时的话（`app/i18n.py` 的 `fetch.mr_source_failed`、`fetch.mr_target_failed`，例子里源分支 feature 已删、目标分支 main 没了；英文实例是它们的英文版），任务收到的是它前面带“项目外仓库 … 没取成：”或“… 的项目外仓库没取成：”的整句，没取到就不落盘：

```
没取成合并请求 https://github.com/other/lib/pull/7：源分支 feature 在远端已经没有了（多半是合并后删了，或者它在别人 fork 里），或者账号没有读权限；取 refs/heads/feature 失败。下一步：核对链接里的仓库和编号，确认这台机器的账号读得到这个仓库，再取一次；仍然不行，请作者把源分支推回这个仓库，或者用 --ref 取一个还在的分支。git 原话：fatal: couldn't find remote ref refs/heads/feature
Merge request https://github.com/other/lib/pull/7 was not fetched: source branch feature is gone from the remote (usually deleted after the merge, or it lives in someone's fork), or the account has no read access; fetching refs/heads/feature failed. Next: check the repository and number in the link, make sure this machine's account can read the repository, and fetch again; if it still fails, ask the author to push the source branch back to this repository, or fetch a branch that still exists with --ref. git said: fatal: couldn't find remote ref refs/heads/feature
没取成合并请求 https://github.com/other/lib/pull/7：目标分支 main 在远端已经没有了（删了或者改名了），或者账号没有读权限；取 refs/heads/main 失败。下一步：核对合并请求的目标分支名；改名了就让作者把合并请求改到新的分支，再取一次。git 原话：fatal: couldn't find remote ref refs/heads/main
Merge request https://github.com/other/lib/pull/7 was not fetched: target branch main is gone from the remote (deleted or renamed), or the account has no read access; fetching refs/heads/main failed. Next: check the merge request's target branch; if it was renamed, have the author retarget the merge request to the new branch, then fetch again. git said: fatal: couldn't find remote ref refs/heads/main
```

- 源和目标同名时回执里 diff 那一句换成（`fetch.diff_detail_same`）：

```
源分支和目标分支都叫 main，合并请求的代码放在本地分支 mr-7，远端的 main 没动。diff 用 git -C _ext/lib diff main...mr-7
The source and target branches are both named main, so the merge request's code is on local branch mr-7; the remote branch main is untouched. For the diff use git -C _ext/lib diff main...mr-7
```
- “同一组织/命名空间”按已登记平台的 host 和仓库路径判断；本地路径或未登记主机不会因为长得像 GitHub 地址就直接放行。
- “总是允许”的主体是项目，不是任务也不是单个仓库；规则精确匹配“平台://host/组织路径”，`acme/tools` 不盖住 `acme/tools2`、`acme` 或 `acme/tools/inner`。
