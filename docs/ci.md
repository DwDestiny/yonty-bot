# CI

> 5.0.2 · 2026-12-06 · 维护：Yonty Bot contributors

工作流只有一个：`.github/workflows/ci.yml`。它先判断这次改动要不要跑全量，再把全量测试分到三台机器并行跑。CI 不部署，不带外部凭证。

## 怎么触发

| 触发 | 什么时候用 | 对比基准 |
| --- | --- | --- |
| 推送到 `main` | 合并后自动跑 | 推送前的提交 |
| 推送到 `ci/<名字>` 分支 | 合并前验一个提交 | `main` 的分叉点 |
| 手动（Actions 页面或 `gh workflow run ci.yml --ref <分支>`） | 重跑一次 | `main` 的分叉点 |

合并请求本身不触发。平时的开发分支也不触发，因为专用机同时只能跑一个作业。要验某个提交：

```bash
git push origin <提交号>:refs/heads/ci/<名字>
gh run list --branch ci/<名字>
git push origin --delete ci/<名字>    # 验完删掉
```

检查结果挂在提交上。代码改动要看到 `tests`、`hosted`、`sandbox` 三项都是绿色才算全量过；它们显示 skipped 时，说明本次按规则没有跑全量。合并请求的头是同一个提交，页面上就能看到；又加了提交就要重新验。

强制跑全量：手动触发时把输入 `full` 设为 `true`：

```bash
gh workflow run ci.yml --ref <分支> -f full=true
```

## 什么时候跳过全量

`changes` 作业先算改了哪些文件。比不出差异时，一律按“不是纯文档”处理，跑全量。

### 纯文档改动

改动文件全部属于下面几类时，跳过 `tests`、`hosted`、`sandbox`，只跑 `docs` 作业里的文档检查、隐私扫描和必要的页面检查：

- `docs/` 下的文件（包括 `docs/assets/`）
- 仓库根目录的 `*.md`
- `.github/ISSUE_TEMPLATE.md` 或 `.github/ISSUE_TEMPLATE/` 下的文件
- `.github/PULL_REQUEST_TEMPLATE.md` 或 `.github/PULL_REQUEST_TEMPLATE/` 下的文件

反例：`app/x.py` 和 `docs/y.md` 一起改不算；改 `tests/` 不算；改 `.github/workflows/` 不算；`app/docs-agent/`、`app/rules/`、`.agents/skills/` 里的 Markdown 是智能体行为文件，也不算。没有改动文件的手动重跑不算纯文档。

### main 上同一份代码已经通过

推送到 `main` 时，`changes` 作业取当前提交的 tree 哈希，用只读的 GitHub API 查最近成功的 CI 运行。满足下面两条才跳过全量：

1. 某次运行的提交有同一个 tree 哈希。
2. 那次运行里的全量作业真的跑过且成功：老运行是 `tests` 和 `sandbox`，新运行是 `tests`、`hosted`、`sandbox`。显示 skipped 不算。

跳过时，运行摘要写明“同一份代码已在某次运行里通过”和对应运行。查 API 失败、查不到记录、记录不全，都照常跑全量。比较的是 tree，不是提交号，所以 squash merge 和 merge commit 只要内容相同都能命中。

## 外部贡献者的合并请求

1. 外部合并请求不会自动跑 CI。仓库设置要求所有外部贡献者的工作流先由维护者批准。
2. 维护者先看完代码，重点看 `.github/`、`scripts/ci/`、`tests/`、`package.json` 和锁文件、`docs/assets/source/` 里的脚本。
3. 看过没问题，维护者把那个提交推到 `ci/<名字>` 分支跑，跑完删分支。
4. 不要在合并请求页面点“批准并运行”。外部提交可以自带工作流文件，批准了就会按它写的跑，它也可以点名用专用机。拦住它的只有这一步批准。

## 机器

| 作业 | 机器 | 跑什么 |
| --- | --- | --- |
| `changes` | GitHub 自带的 `ubuntu-24.04` | 算改动文件、判断纯文档、查 main 重复、写运行摘要 |
| `docs` | GitHub 自带的 `ubuntu-24.04` | `tests/test_repo_docs.py`、`tests/test_secret_scan.py`、页面检查 |
| `tests` | 专用机 `instabox-medium` | 全量测试减去两份 GitHub 机清单 |
| `hosted` | GitHub 自带的 `ubuntu-24.04` | `scripts/ci/hosted-tests.txt` 里的测试 |
| `sandbox` | GitHub 自带的 `ubuntu-24.04` | `scripts/ci/sandbox-tests.txt` 里的测试 |

- 每个作业一台新的 Ubuntu 24.04 虚拟机，作业结束即删。不用缓存，不传产物。
- `GITHUB_TOKEN` 只有 `contents: read` 和 `actions: read`，用于检出和查历史运行，检出后不留在仓库配置里。
- `PATH` 最前面放一个假的 `claude`，被调用就以 97 退出。不装、不登录 Claude、飞书、企业微信。
- 第三方 action 一律钉完整提交号，仓库设置也强制这一条。

## 全量测试

**为什么分三份。** 沙箱要用 bwrap 在新的命名空间里挂 `/proc`，专用机的内核不许普通用户这么挂，要起沙箱的测试在那里必红。GitHub 自带的机器可以，只要先放开 `kernel.apparmor_restrict_unprivileged_userns` 这一项系统设置。

`hosted` 这份拿走的是不用起沙箱、不用真的 systemd 用户总线、不用专用机资源状态的模块。它们用的是测试进程里伪造的 `claude`、`systemctl`、`systemd-run` 和任务环境。真用 `/usr/bin/systemd-run`、真用户总线、设备租约、资源记账、安装脚手架的测试留在专用机；拿不准的也留在专用机。

**怎么分。** `scripts/ci/sandbox-tests.txt` 和 `scripts/ci/hosted-tests.txt` 一行一个完整的测试编号。清单里的在 GitHub 机上跑，其余的在专用机上跑，新加的测试默认归专用机。三边用同一个脚本取编号：

```bash
python3 scripts/ci/split_tests.py check          # 只核对分法
python3 scripts/ci/split_tests.py run main       # 专用机这一份
python3 scripts/ci/split_tests.py run hosted     # GitHub 机的普通测试
python3 scripts/ci/split_tests.py run sandbox    # GitHub 机的沙箱测试
```

下面任何一条对不上，作业就红：

- 三份相加等于全量，没有重复，清单里的编号都存在。
- 两份清单头写的条数都等于实际条数。
- 跑到的编号跟该跑的一条不差。
- 没有跳过的测试。

每个测试文件单独跑，单个文件上限 15 分钟。日志末尾有各文件耗时（从慢到快）、跳过的测试和原因、跑到的条数。有 systemd 用户总线时，测试放在用户级 scope 里跑，跟平时登录后跑一样；没有用户总线就直接跑。

**改清单。** 把完整编号（`文件.类.方法`）加进对应清单，同时改清单头的条数。改名、删除测试也要一起改清单。要不要进 `sandbox` 清单，看它是不是真要起沙箱；要不要进 `hosted` 清单，看它是不是不依赖专用机。拿不准就不进清单，留在专用机。

要起沙箱但沙箱起不来也会过的测试，同样放进 `sandbox` 清单，让它们在 GitHub 机上真的起一次沙箱。判断办法：在 `PATH` 最前放一个会记录调用的 `bwrap`，看哪些测试真的调了它。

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

## 没过怎么看

```bash
gh run list --workflow ci.yml
gh run view <运行号> --log-failed
```

没过的测试文件，完整输出在跑测试那一步的折叠块里。`tests` 一直排队，是专用机正被占用，等前一个跑完。
