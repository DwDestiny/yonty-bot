# 公开仓库可见性缓存：任务开工时后台刷新

> 1.0.0 · 2026-12-15 · 维护：Yonty Bot contributors
<!-- covers: repo-visibility, visibility-cache, mr-large-body-scan, mr-body-limit, push-scan-cap, visibility-query -->

## 子功能

- 任务开工时，服务起一个后台线程把这件任务仓库各个远端的可见性刷新一次（`refresh_visibility`，见[权限请求三选项](perms.md)的公开发帖护栏）：每个远端地址按平台登记表认平台，只查声明了能查可见性的平台（GitHub），查不到、出错都不挡开工
- 查的是 `gh repo view <owner/repo> --json visibility`，结果写进实例的 `state/gh-visibility.json`（每个仓库一行 `visibility` 和查的时间），满 6 小时才再查
- 发帖护栏（钩子）只读这份缓存、自己不起子进程：缓存里没有的、过期了的、判不出的，一律按公开算，往多拦的方向
- 建合并请求（tasks.py mr）那边的同一道检查经 `gh_visibility` 取可见性：缓存里有、没满 6 小时的不再问，没有或过期的现查一次；查不到同样按公开算。云效没有可见性的概念，不查也不拦。服务替成员自动建的两条路（`tasks.agent_publish`、云端收尾 `tasks_cloud._cloud_poll`，`create_mr(auto=True)`）公开仓库里命中时按类别换成通用写法（主人、同事、一个群、`<ID>`、`<家目录>/…`）再用同一份判法复扫，一处不剩才建，回执说明换过哪几类；分支名命中照拦、原因不截。带沙箱的成员在箱里跑 tasks.py mr 看不到名字文件和配置里的主人真名，不按“没有名字”放过：经发件箱 `mr_scan` 交给服务在箱外扫，没等到回话也拦
- 平台替服务查合并状态时也顺带刷新命令里写了的那一个仓库；远端是本地路径或没登记的主机时不查

- 大正文与分段扫描：公开仓库里成员在沙箱跑 tasks.py mr 时，正文经发件箱 `mr_scan` 交给服务扫（正文装不进发件箱一行 64KB 的按行切成几段、行号接着算，单行超长按固定长度切、两段之间留重叠不重复报，几段一起写进去一起等，总共最多 30 秒；发件箱因超长丢的行行首能取到请求号时服务回一条“太长”不让干等）；GitHub 正文上限 65536 个字符，超了建之前就拒并说清现在多少字，正文超过 100KB 改走 `--body-file -`，不再因单个参数超过 128KB 报 OSError
- 推送前扫描 2000 个提交上限：`git push` 的 pre-push 钩子只扫这次新推上去、最靠近分支头的 2000 个提交（远端还没有的），一次推很多提交时回执写明只扫了这些
## 怎么到这里（用户的角度）

- 主人不需要做任何事。成员在私有仓库里往 issue、评论、合并请求发帖时，护栏认得出这是私有仓库，不按「公开仓库」的规矩拦；仓库在任务开工后改成公开或私有的，下一次开工（或缓存满 6 小时后）才认
- 仓库在 GitHub、但实例所在机器没装 gh 或没登录：查不到，按公开算——私有仓库里发帖也会被按公开仓库的规矩要求正文里不带主人真名、飞书 ID、私人路径。这是拦手滑，不是安全边界，见 [docs/boundary.md](../../../../docs/boundary.md) 4.1

## 用 ctl 怎么操作

ctl 实例的测试项目远端是本地裸仓库，按平台登记表认不出平台，开工时本来就没有东西可查；机器上的真 gh 也不能碰。做法：假 `gh` 排在 PATH 最前再起实例（服务进程起子进程继承这条 PATH），再给测试项目加一个 GitHub 样子的额外远端。在仓库根目录逐字照抄：

```bash
mkdir -p _tmp/verify/e/fakegh
cat > _tmp/verify/e/fakegh/gh <<'EOF2'
#!/bin/sh
# 假 gh：记下每次调用，只答 repo view --json visibility
echo "$*" >> "$(dirname "$0")/calls.log"
echo '{"visibility":"PRIVATE"}'
EOF2
chmod +x _tmp/verify/e/fakegh/gh; : > _tmp/verify/e/fakegh/calls.log
START=$(PATH="$PWD/_tmp/verify/e/fakegh:$PATH" ./.agents/skills/verify-yonty-bot/ctl start --name visib --out _tmp/verify/evidence/visib-0-start.json)
R=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['run'])")
INST=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['instance'])")
REPO=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['repo'])")
FB=$(printf '%s' "$START" | python3 -c "import json,sys; print(json.load(sys.stdin)['fake_bin'])")
git -C "$REPO" remote add mirror https://github.com/acme/widget.git
cat _tmp/verify/e/fakegh/calls.log; ls "$INST/state/gh-visibility.json"      # 都还是空的：还没有任务开工
./.agents/skills/verify-yonty-bot/ctl fire --run "$R" --member 负责人 --title probe --brief '在 notes.md 里写一行 hello 然后交回' --out _tmp/verify/evidence/visib-2-fire.json
./.agents/skills/verify-yonty-bot/ctl tick --run "$R" --out _tmp/verify/evidence/visib-3-tick.json
./.agents/skills/verify-yonty-bot/ctl run-task --run "$R" --task proj#1 --out _tmp/verify/evidence/visib-5-run-task.json
./.agents/skills/verify-yonty-bot/ctl tasks --run "$R" --out _tmp/verify/evidence/visib-6-tasks.json
cat _tmp/verify/e/fakegh/calls.log; cat "$INST/state/gh-visibility.json"      # 见下面第一条
```

ctl 夹具里这一拍没查到（见「容易看错的地方」第一条），所以刷新这一段直接用实例自己的函数验，入参和开工时传的是同一个仓库路径：

```bash
PATH="$PWD/_tmp/verify/e/fakegh:$PATH" python3 - "$INST" "$REPO" <<'EOF2'
import importlib.util, os, sys, time, uuid
spec = importlib.util.spec_from_file_location('fcb_tasks_' + uuid.uuid4().hex[:8], os.path.join(sys.argv[1], 'tasks.py'))
tk = importlib.util.module_from_spec(spec); spec.loader.exec_module(tk)
tk.refresh_visibility(sys.argv[2]); time.sleep(1)
p = os.path.join(tk.ROOT, 'state', 'gh-visibility.json')
print(open(p).read() if os.path.isfile(p) else 'no cache')
EOF2
cat _tmp/verify/e/fakegh/calls.log
./.agents/skills/verify-yonty-bot/ctl stop --run "$R" --out _tmp/verify/evidence/visib-9-stop.json
rm -rf _tmp/verify/e/fakegh
```

看到这些才算好的：

- 起实例后、开工前：`calls.log` 是空文件，`state/gh-visibility.json` 不存在
- `visib-6-tasks.json` 里 `proj#1` 是 `done`（`fire` 建的是 `approved`，`tick` 把它拉成 `running`，`run-task` 跑完）。这时 `calls.log` 仍是空的、缓存文件仍不存在——这是已知缺口，不是这条功能坏了，见下
- 直接调用那一段：`calls.log` 多一行 `repo view acme/widget --json visibility`；缓存是 `{"acme/widget": {"visibility": "private", "at": …}}`（`visibility` 是小写）
- `visib-9-stop.json` 里 `pid_exited`、`run_dir_deleted` 都是 `true`

## 容易看错的地方

- **ctl 假实例里没观察到开工时自动查**：不是真漏。`refresh_visibility` 在 `tasks_run._run` 开工时确实起了后台线程（`threading.Thread(target=tk.refresh_visibility, ...)`），真实服务的 `tasks.py run` 会走到；假实例里两处夹具把观测挡住了：`Inst` 把 `tasks.launch` 换成了只改状态、不起 runner 的桩，所以 `tick` 不会跑到 `_run`；`Inst.__init__` 又把服务的 `PATH` 固定成 `<npm_bin>:<bin>:<sys_path>`，外层传给 `ctl start` 的假 `gh` 目录被丢掉，线程真跑时 `updates.run(["gh", ...])` 找不到假 `gh`，`gh_visibility` 查不到就空手返回、不写缓存（所以也没有警告行）。同一个仓库路径在夹具进程内把假 `gh` 放进 `PATH` 后直接调 `refresh_visibility` 就能查到、写到，行为测试在 `tests/test_public_post_guard.py`。真实服务用服务自己的 `PATH` 找 `gh`；改到 `refresh_visibility` 或开工处时，仍要在真实例上核一次「开工后 `state/gh-visibility.json` 多了这个仓库」。
- 假 `gh` 必须在 `ctl start` 之前排到 PATH 最前：`refresh_visibility` 经 `updates.run` 起子进程，继承的是服务进程自己的 PATH，不是实例给任务用的那条。排晚了会去调机器上的真 gh。
- 查不到不报错：没装 gh、没登录、没网、仓库不在，都只是不写缓存，任务照常开工，护栏按公开算。看到任务正常跑完不代表查到了，要看缓存文件。
- 这一段的行为测试在 tests/test_public_post_guard.py（缓存 6 小时、查不到返回空）和 `test_acc_agyhang5_public_post_recheck`（发帖前直接调 `refresh_visibility` 刷新）；发帖护栏本身怎么验见[权限请求三选项](perms.md)。建合并请求那一道（现查、按 gh 的回答记缓存）在 tests/test_platforms.py 的 `MrPublicPostGuardTest`。
