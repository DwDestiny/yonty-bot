# CI

> 5.0.3 · 2026-12-07 · 维护：Yonty Bot contributors

工作流只有一个：`.github/workflows/ci.yml`。每次触发都跑全量测试、文档检查、隐私扫描和页面检查。全量测试切成 16 片，同时在 GitHub 自带的 `ubuntu-24.04` 机器上跑。CI 不部署，不带外部凭证，不使用专用机。

全量 16 片同时跑，最慢的一片决定总时长。公开仓库用 GitHub 标准规格机器不计费。因此 CI 不判断“纯文档”，也不查 main 上同一份代码是否已通过。没有“跳过全量”。

## 怎么触发

| 触发 | 什么时候用 |
| --- | --- |
| 推送到 `main` | 合并后自动跑 |
| 推送到 `ci/<名字>` 分支 | 合并前验一个提交 |
| 手动触发 | 重跑一个分支 |

合并请求本身不触发。平时的开发分支也不触发。要验某个提交：

```bash
git push origin <提交号>:refs/heads/ci/<名字>
gh run list --branch ci/<名字>
git push origin --delete ci/<名字>    # 验完删掉
```

手动触发：

```bash
gh workflow run ci --ref <分支>
```

检查结果挂在提交上。`ci-ok` 是汇总检查。它绿色，表示文档检查、隐私扫描、页面检查和 16 片测试全部成功。任何一项显示 skipped 都不算成功。合并请求的头是同一个提交，页面上就能看到。又加了提交就要重新验。

## 外部贡献者的合并请求

1. 外部合并请求不会自动跑 CI。仓库设置要求所有外部贡献者的工作流先由维护者批准。
2. 维护者先看完代码，重点看 `.github/`、`scripts/ci/`、`tests/`、`package.json` 和锁文件、`docs/assets/source/` 里的脚本。
3. 看过没问题，维护者把那个提交推到 `ci/<名字>` 分支跑，跑完删分支。
4. 不要在合并请求页面点“批准并运行”。外部提交可以自带工作流文件，批准了就会按它写的跑。它也可以点名用仓库里登记过的自托管机。拦住它的只有这一步批准。

## 机器

| 作业 | 机器 | 跑什么 |
| --- | --- | --- |
| `shards` | GitHub 自带的 `ubuntu-24.04` | 核对测试分法，生成 matrix 和固定片数 |
| `docs` | GitHub 自带的 `ubuntu-24.04` | `tests/test_repo_docs.py`、`tests/test_secret_scan.py`、页面检查 |
| `tests-1` 到 `tests-16` | GitHub 自带的 `ubuntu-24.04` | 全量测试的 16 片，一个 matrix 作业并行跑 |
| `ci-ok` | GitHub 自带的 `ubuntu-24.04` | 汇总 `shards`、`docs` 和测试 matrix 的结果 |

- 每个作业一台新的 Ubuntu 24.04 虚拟机，作业结束即删。不用缓存，不传产物。
- 仓库是公开仓库，GitHub 自带的标准规格机器不计费。专用机 `instabox-medium` 不再用于 CI。
- `GITHUB_TOKEN` 只有 `contents: read`，用于检出。CI 不查 GitHub API，检出后不留在仓库配置里。
- `PATH` 最前面放一个假的 `claude`，被调用就以 97 退出。不装、不登录 Claude、飞书、企业微信。
- 第三方 action 一律钉完整提交号，仓库设置也强制这一条。

## 测试片怎么分

`scripts/ci/split_tests.py` 按测试文件分片。现在分成 16 片。这个数只写在脚本的 `SHARD_COUNT` 里。`shards` 作业用它的 `matrix` 命令生成 GitHub Actions 的 matrix，用 `count` 命令读出固定片数。

分片规则：

1. 读 `scripts/ci/test-durations.txt` 里的历史耗时。每行是：模块、秒、当时的条数。
2. 文件里的条数没变时，直接用历史秒数。
3. 文件里的条数变了时，按条数比例折算。
4. 新文件没有历史时，按已知文件的平均单条耗时乘条数估。
5. 把测试文件按预估秒数从慢到快贪心装箱。每次放进当前总时长最短的一片。一样快时放编号小的一片。时长一样时按文件名排序。
6. 同一份代码每次得到同一组分片。新增测试不需要登记，脚本会自动枚举并分片。

2026-12-06 的初始耗时来自 GitHub 运行 `47663290908`。当时全量按文件串行相加约 17 分钟。分 7 片后，每片预估约 147 秒。

2026-12-07 先改成 14 片；补上权限生效验收的耗时后，普通片再次超过 150 秒，当天改成 15 片。缺少历史的验收文件按本机实测填入；15 片是让普通片回到 150 秒以内的最小片数。单片预估上限是 150 秒；准备环境另需约 1 到 2 分钟。

2026-12-07 模式包的测试加进来后改成 15 片。14 片下普通片各约 157–158 秒，超过上限；15 片是让普通片回到 150 秒以内的最小片数（各约 143–144 秒）。

2026-12-07 两条线的测试合到一起后（#129 的权限生效验收 `test_acc_perm_live`，加上模式包的测试），15 片下普通片各约 157–158 秒，又超过上限；改成 16 片，是让普通片回到 150 秒以内的最小片数（各约 144 秒）。

以后调时长：

1. 打开一次全量运行的测试日志。
2. 读日志末尾“耗时（从慢到快）”。
3. 把各片日志里的耗时按测试文件合并，更新进 `scripts/ci/test-durations.txt`。
4. 剔除单个测试文件自己超过 150 秒的片后，最慢一片预估超过 150 秒就加片；单文件超过 150 秒只列出来，不拆文件。

## 分片完整性怎么核对

生成 matrix 时，`split_tests.py` 先核对下面几项。任何一项不对，`shards` 作业失败，测试不会开始：

- `tests/` 下所有匹配 `test_*.py` 的文件都被 `unittest discover` 收进来，子目录也算。
- 各片并集等于 `unittest discover` 找出的全量测试。
- 任意两片没有同一条测试。
- 片数等于 `SHARD_COUNT`。
- 没有空片。
- 历史耗时表每行都是模块、秒、条数三列，没有重复模块。

`ci-ok` 再核对一次 matrix 输出正好是 `1` 到 `SHARD_COUNT`。测试 matrix 的汇总结果必须是 success。这个 success 表示 matrix 生成的每一片都是 success，因此实际成功的测试作业数等于 `SHARD_COUNT`。

## 每片测试前做什么

每一片都做同一组准备，所以任何一片都能跑任意测试文件：

1. 检出仓库。
2. 把假的 `claude` 放在 `PATH` 最前，并核对它以 97 退出。
3. 安装 `bubblewrap`、`ripgrep`、`fonts-noto-cjk`、`python3-venv`。
4. 放开 `kernel.apparmor_restrict_unprivileged_userns`，并用和 `app/tasks.py` 相同的参数试跑一次 `bwrap`。
5. 打开 systemd 用户总线，设置 `XDG_RUNTIME_DIR` 和 `DBUS_SESSION_BUS_ADDRESS`。总线没起来就让作业失败。
6. 安装 Node 22、`fonttools` 4.46.0，并准备好 `CHROME_BIN` 指向的 Chrome。

页面检查本身只在 `docs` 作业跑，不在 16 片里重复跑。测试片仍准备同一套页面检查环境，避免测试文件因为机器环境不同而表现不一致。

## 全量测试怎么核对

三边清单已经删掉：`scripts/ci/sandbox-tests.txt` 和 `scripts/ci/hosted-tests.txt` 不再需要。原因是每一片都放开了沙箱需要的 AppArmor 设置，也做同一组 systemd、Node、浏览器准备。不再需要按“能不能起沙箱”或“能不能离开专用机”手工登记测试。

本地核对和单跑一片：

```bash
python3 scripts/ci/split_tests.py check          # 核对默认 16 片的分法
python3 scripts/ci/split_tests.py matrix         # 输出 GitHub Actions matrix 用的片号
python3 scripts/ci/split_tests.py count          # 输出固定片数
python3 scripts/ci/split_tests.py run 1          # 跑第 1 片
```

下面任何一条对不上，作业就红：

- 各片并集等于全量，两两不相交，片数等于 `SHARD_COUNT`，没有空片。
- `tests/` 下没有 `unittest discover` 收不进来的 `test_*.py` 文件。
- 历史耗时表格式正确。
- 跑到的编号跟该片该跑的一条不差。
- 没有跳过的测试。

每个测试文件单独跑，单个文件上限 15 分钟。日志末尾有各文件耗时（从慢到快）、跳过的测试和原因、跑到的条数。有 systemd 用户总线时，测试放在用户级 scope 里跑，跟平时登录后跑一样。在 CI 里没有用户总线时，作业在准备阶段已经失败。

## 页面检查

页面检查每次都跑，不看这次改了哪些文件。README、文档和 `docs/assets/source/` 里的生成脚本都可能影响检查结果。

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

`ci-ok` 依赖 `shards`、`docs` 和测试 matrix。它按下面的规则算结果：

- `shards` 不是 success：`ci-ok` 红。
- `docs` 不是 success：`ci-ok` 红。
- 测试 matrix 不是 success：`ci-ok` 红。
- matrix 输出不等于 `1` 到 `SHARD_COUNT`：`ci-ok` 红。
- skipped、cancelled、failure 都不是 success，没有例外。

分支保护的必过检查只认 `ci-ok`。不要把单独的测试片或 `docs` 设成必过检查。

## 没过怎么看

```bash
gh run list --workflow ci.yml
gh run view <运行号> --log-failed
```

没过的测试文件，完整输出在跑测试那一步的折叠块里。某一片红时，先按日志末尾的编号核对它是不是该片该跑的测试，再看测试输出。
