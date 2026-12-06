# CI

> 5.0.2 · 2026-12-06 · 维护：Yonty Bot contributors

工作流只有一个：`.github/workflows/ci.yml`。它先判断这次改动要不要跑全量，再把全量测试切成 7 片，同时在 GitHub 自带的 `ubuntu-24.04` 机器上跑。CI 不部署，不带外部凭证，不使用专用机。

## 怎么触发

| 触发 | 什么时候用 | 对比基准 |
| --- | --- | --- |
| 推送到 `main` | 合并后自动跑 | 推送前的提交 |
| 推送到 `ci/<名字>` 分支 | 合并前验一个提交 | `main` 的分叉点 |
| 手动（Actions 页面或 `gh workflow run ci.yml --ref <分支>`） | 重跑一次 | `main` 的分叉点 |

合并请求本身不触发。平时的开发分支也不触发。要验某个提交：

```bash
git push origin <提交号>:refs/heads/ci/<名字>
gh run list --branch ci/<名字>
git push origin --delete ci/<名字>    # 验完删掉
```

检查结果挂在提交上。`ci-ok` 是汇总检查；它绿色，表示文档检查过了，需要全量时 7 片测试也都过了。`ci-ok` 绿色但测试片显示 skipped 时，说明本次按规则没有跑全量。合并请求的头是同一个提交，页面上就能看到；又加了提交就要重新验。

强制跑全量：手动触发时把输入 `full` 设为 `true`：

```bash
gh workflow run ci.yml --ref <分支> -f full=true
```

## 什么时候跳过全量

`changes` 作业先算改了哪些文件。比不出差异时，一律按“不是纯文档”处理，跑全量。

### 纯文档改动

改动文件全部属于下面几类时，跳过全部测试片，只跑 `docs` 作业里的文档检查、隐私扫描和必要的页面检查：

- `docs/` 下的文件（包括 `docs/assets/`）
- 仓库根目录的 `*.md`
- `.github/ISSUE_TEMPLATE.md` 或 `.github/ISSUE_TEMPLATE/` 下的文件
- `.github/PULL_REQUEST_TEMPLATE.md` 或 `.github/PULL_REQUEST_TEMPLATE/` 下的文件

反例：`app/x.py` 和 `docs/y.md` 一起改不算；改 `tests/` 不算；改 `.github/workflows/` 不算；`app/docs-agent/`、`app/rules/`、`.agents/skills/` 里的 Markdown 是智能体行为文件，也不算。没有改动文件的手动重跑不算纯文档。

### main 上同一份代码已经通过

推送到 `main` 时，`changes` 作业取当前提交的 tree 哈希，用只读的 GitHub API 查最近成功的 CI 运行。满足下面两条才跳过全量：

1. 某次运行的提交有同一个 tree 哈希。
2. 那次运行里的全量作业真的跑过且成功。新运行要求每一个 `tests-<片号>` 都是 success；老运行认 `tests`、`sandbox` 和后来加过的 `hosted`。显示 skipped 不算。

跳过时，运行摘要写明“同一份代码已在某次运行里通过”和对应运行。查 API 失败、查不到记录、记录不全，都照常跑全量。比较的是 tree，不是提交号，所以 squash merge 和 merge commit 只要内容相同都能命中。

## 外部贡献者的合并请求

1. 外部合并请求不会自动跑 CI。仓库设置要求所有外部贡献者的工作流先由维护者批准。
2. 维护者先看完代码，重点看 `.github/`、`scripts/ci/`、`tests/`、`package.json` 和锁文件、`docs/assets/source/` 里的脚本。
3. 看过没问题，维护者把那个提交推到 `ci/<名字>` 分支跑，跑完删分支。
4. 不要在合并请求页面点“批准并运行”。外部提交可以自带工作流文件，批准了就会按它写的跑；它也可以点名用仓库里登记过的自托管机。拦住它的只有这一步批准。

## 机器

| 作业 | 机器 | 跑什么 |
| --- | --- | --- |
| `changes` | GitHub 自带的 `ubuntu-24.04` | 算改动文件、判断纯文档、查 main 重复、算测试分片、写运行摘要 |
| `docs` | GitHub 自带的 `ubuntu-24.04` | `tests/test_repo_docs.py`、`tests/test_secret_scan.py`、页面检查 |
| `tests-1` 到 `tests-7` | GitHub 自带的 `ubuntu-24.04` | 全量测试的 7 片，一个 matrix 作业并行跑 |
| `ci-ok` | GitHub 自带的 `ubuntu-24.04` | 汇总 `changes`、`docs` 和全部测试片的结果 |

- 每个作业一台新的 Ubuntu 24.04 虚拟机，作业结束即删。不用缓存，不传产物。
- 仓库是公开仓库，GitHub 自带的标准规格机器不计费。专用机 `instabox-medium` 不再用于 CI。
- `GITHUB_TOKEN` 只有 `contents: read` 和 `actions: read`，用于检出和查历史运行，检出后不留在仓库配置里。
- `PATH` 最前面放一个假的 `claude`，被调用就以 97 退出。不装、不登录 Claude、飞书、企业微信。
- 第三方 action 一律钉完整提交号，仓库设置也强制这一条。

## 测试片怎么分

`scripts/ci/split_tests.py` 按测试文件分片。现在分成 7 片；这个数只写在脚本的 `SHARD_COUNT` 里，`changes` 作业用它的 `matrix` 命令生成 GitHub Actions 的 matrix。

分片规则：

1. 读 `scripts/ci/test-durations.txt` 里的历史耗时。每行是：模块、秒、当时的条数。
2. 文件里的条数没变时，直接用历史秒数。
3. 文件里的条数变了时，按条数比例折算。
4. 新文件没有历史时，按已知文件的平均单条耗时乘条数估。
5. 把测试文件按预估秒数从慢到快贪心装箱。每次放进当前总时长最短的一片；一样快时放编号小的一片；时长一样时按文件名排序。
6. 同一份代码每次得到同一组分片。新增测试不需要登记，脚本会自动枚举并分片。

2026-12-06 的初始耗时来自 GitHub 运行 `47663290908`。当时全量按文件串行相加约 17 分钟；分 7 片后，每片预估约 147 秒。准备环境另需约 1 到 2 分钟，所以单片目标是 6 分钟以内。

以后调时长：

1. 打开一次全量运行的测试日志。
2. 读日志末尾“耗时（从慢到快）”。
3. 把各片日志里的耗时按测试文件合并，更新进 `scripts/ci/test-durations.txt`。
4. 最慢一片的预估接近 240 秒时，提高 `scripts/ci/split_tests.py` 的 `SHARD_COUNT`。

## 每片测试前做什么

每一片都做同一组准备，所以任何一片都能跑任意测试文件：

1. 检出仓库。
2. 把假的 `claude` 放在 `PATH` 最前，并核对它以 97 退出。
3. 安装 `bubblewrap`、`ripgrep`、`fonts-noto-cjk`、`python3-venv`。
4. 放开 `kernel.apparmor_restrict_unprivileged_userns`，并用和 `app/tasks.py` 相同的参数试跑一次 `bwrap`。
5. 打开 systemd 用户总线，设置 `XDG_RUNTIME_DIR` 和 `DBUS_SESSION_BUS_ADDRESS`。总线没起来就让作业失败。
6. 安装 Node 22、`fonttools` 4.46.0，并准备好 `CHROME_BIN` 指向的 Chrome。

页面检查本身只在 `docs` 作业跑，不在 7 片里重复跑。测试片仍准备同一套页面检查环境，避免测试文件因为机器环境不同而表现不一致。

## 全量测试怎么核对

三边清单已经删掉：`scripts/ci/sandbox-tests.txt` 和 `scripts/ci/hosted-tests.txt` 不再需要。原因是每一片都放开了沙箱需要的 AppArmor 设置，也做同一组 systemd、Node、浏览器准备；不再需要按“能不能起沙箱”或“能不能离开专用机”手工登记测试。

本地核对和单跑一片：

```bash
python3 scripts/ci/split_tests.py check          # 核对默认 7 片的分法
python3 scripts/ci/split_tests.py matrix         # 输出 GitHub Actions matrix 用的片号
python3 scripts/ci/split_tests.py run 1          # 跑第 1 片
```

下面任何一条对不上，作业就红：

- 各片相加等于全量，没有重复，没有遗漏，没有空片。
- 历史耗时表每行都是模块、秒、条数三列，没有重复模块。
- 跑到的编号跟该片该跑的一条不差。
- 没有跳过的测试。

每个测试文件单独跑，单个文件上限 15 分钟。日志末尾有各文件耗时（从慢到快）、跳过的测试和原因、跑到的条数。有 systemd 用户总线时，测试放在用户级 scope 里跑，跟平时登录后跑一样；在 CI 里没有用户总线时，作业在准备阶段已经失败。

## 页面检查

改到 `docs/assets/` 才跑；比不出差异就全跑。差异由 `changes` 作业算，`docs` 作业按它的输出决定装不装字体和浏览器。测试没过时页面检查也照跑。

约定：`docs/assets/source/<目录>/` 里有下面的文件就会跑，不用改工作流。

| 目录里有 | 跑什么 |
| --- | --- |
| `package.json`，且 `scripts` 里有 `check` | `npm ci --ignore-scripts`、`npm run build`（有才跑）、`npm run check` |
| `check.py` | `python3 -I check.py`，退出码不是 0 就算没过 |
| 只有 `build.py` | `python3 -I build.py` 重出，再核对 `docs/assets` 没有变化 |

- `npm` 依赖不跑安装脚本。哪个依赖非跑不可，在这里写明。
- 浏览器用 `CHROME_BIN`，镜像自带的 Chrome，没有才装。Node 22，`fonttools` 4.46.0，字体是 Ubuntu 官方源的 `fonts-noto-cjk`。
- 截图不上传。

## 汇总检查

`ci-ok` 依赖 `changes`、`docs` 和测试 matrix。它按下面的规则算结果：

- `changes` 或 `docs` 不是 success：`ci-ok` 红。
- 本次该跑全量，而测试 matrix 不是 success：`ci-ok` 红。
- 本次按规则跳过全量：测试 matrix 是 skipped 或 success 都算过。

以后设分支保护的必过检查时，只设 `ci-ok`。

## 没过怎么看

```bash
gh run list --workflow ci.yml
gh run view <运行号> --log-failed
```

没过的测试文件，完整输出在跑测试那一步的折叠块里。某一片红时，先按日志末尾的编号核对它是不是该片该跑的测试，再看测试输出。
