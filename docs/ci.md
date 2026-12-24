# CI

> 6.6.0 · 2026-12-20 · 维护：Yonty Bot contributors

CI 工作流只有一个：`.github/workflows/ci.yml`（另有一份 `.github/workflows/pages.yml` 仅负责 `site/` 静态官网的 GitHub Pages 部署，不参与代码测试门禁）。每次触发都跑全量测试、文档检查、隐私扫描和页面检查；改到 `app/`、`scripts/`、`UPGRADE.json`、`.github/workflows/ci.yml`，在 `release/**` 分支上或手动触发时，另跑 Linux 容器矩阵。全量测试按预估时长自动切片，各片同时在 GitHub 自带的 `ubuntu-24.04` 机器上跑。CI 不部署，不带外部凭证，不使用专用机。

全量各片同时跑，最慢的一片决定总时长。公开仓库用 GitHub 标准规格机器不计费。因此 CI 不判断“纯文档”，也不查 main 上同一份代码是否已通过。没有“跳过全量”。

## 怎么触发

| 触发 | 什么时候用 |
| --- | --- |
| 推送到 `main` | 合并后自动跑 |
| 推送到 `ci/<名字>` 分支 | 合并前验一个提交 |
| 推送到 `release/<名字>` 分支 | 发版前验安装和升级矩阵 |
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

检查结果挂在提交上。`ci-ok` 是汇总检查。它绿色，表示文档检查、隐私扫描、页面检查和每一片测试都成功；Linux 容器矩阵该跑时也必须成功。除按条件不跑的 Linux 容器矩阵外，任何一项显示 skipped 都不算成功。合并请求的头是同一个提交，页面上就能看到。又加了提交就要重新验。

## 外部贡献者的合并请求

1. 外部合并请求不会自动跑 CI。仓库设置要求所有外部贡献者的工作流先由维护者批准。
2. 维护者先看完代码，重点看 `.github/`、`scripts/ci/`、`tests/`、`package.json` 和锁文件、`docs/assets/source/` 里的脚本。
3. 看过没问题，维护者把那个提交推到 `ci/<名字>` 分支跑，跑完删分支。
4. 不要在合并请求页面点“批准并运行”。外部提交可以自带工作流文件，批准了就会按它写的跑。它也可以点名用仓库里登记过的自托管机。拦住它的只有这一步批准。

## 机器

| 作业 | 机器 | 跑什么 |
| --- | --- | --- |
| `shards` | GitHub 自带的 `ubuntu-24.04` | 核对测试分法，生成测试 matrix 用的分片输出 |
| `docs` | GitHub 自带的 `ubuntu-24.04` | `tests/test_repo_docs.py`、`tests/test_secret_scan.py`、页面检查 |
| `tests-1` 到 `tests-N` | GitHub 自带的 `ubuntu-24.04` | 全量测试的 N 片，一个 matrix 作业并行跑；N 由本次分片自动算出 |
| `linux-matrix` | GitHub 自带的 `ubuntu-24.04` 里的 Docker | 六个 Linux 容器并行跑“从零装一次、从上一发布标签升级、起服务自检”；单作业上限 12 分钟；只在改到 `app/`、`scripts/`、`UPGRADE.json`、`.github/workflows/ci.yml`、在 `release/` 分支或手动触发时跑 |
| `ci-ok` | GitHub 自带的 `ubuntu-24.04` | 汇总 `shards`、`docs`、测试 matrix 和 Linux 容器矩阵的结果 |

- 每个作业一台新的 Ubuntu 24.04 虚拟机，作业结束即删。只用 `actions/cache` 缓存安装包，缓存目录都在 `~/.cache/yonty-ci`；不传产物。
- 仓库是公开仓库，GitHub 自带的标准规格机器不计费。专用机 `instabox-medium` 不再用于 CI。
- `GITHUB_TOKEN` 只有 `contents: read`，用于检出。CI 不查 GitHub API，检出后不留在仓库配置里。
- `PATH` 最前面放一个假的 `claude`，被调用就以 97 退出。不装、不登录 Claude、飞书、企业微信。
- 第三方 action 一律钉完整提交号，仓库设置也强制这一条。

## 安装包缓存和重试

apt 索引每次现更新，不缓存索引。缓存的是下载后的 `.deb`。缓存没命中就按原路下载。缓存命中时也走同一个安装命令，把包装进系统位置。缓存只改下载来源，不改装出来的环境。字体装进系统字体目录，沙箱里的测试照样看得到。

| 缓存 | 键 | 路径 | 内容 |
| --- | --- | --- | --- |
| apt `.deb` | `ci-v1-apt-debs-ubuntu-24.04-<架构>-<ISO 年和周>-<候选版本摘要>` | `~/.cache/yonty-ci/apt-archives` | `docs` 作业的 `python3-venv`；测试片的 `bubblewrap`、`ripgrep`、`python3-venv` 和依赖。摘要是直接包名加候选版本的 sha256 前 16 位；年周让键定期换名，实际安装哪个版本由每次新更新的索引决定 |
| 字体 | `ci-v1-fonts-noto-cjk-ubuntu-24.04-<架构>-<候选版本摘要>` | `~/.cache/yonty-ci/fonts-noto-cjk` | Ubuntu 官方源的 `fonts-noto-cjk` `.deb` |
| 浏览器 | `ci-v1-chrome-stable-deb-ubuntu-24.04-<架构>-<ISO 年和周>` | `~/.cache/yonty-ci/chrome-stable` | 机器镜像没有 Chrome 或 Chromium 时用的 Google Chrome `.deb`；下载地址是滚动版本，键按周换名 |

每个缓存都写 `restore-keys`。apt 和浏览器用 ISO 年周前面的前缀，字体用候选版本摘要前面的前缀。精确键没命中时，`actions/cache` 恢复同前缀最近的一份缓存。需要保存时，作业结束仍按本周的精确键另存。这样每周头一趟能用上周的 `.deb`。apt 索引每次现更新，版本变了的包仍按新版本补下。

apt 命中时先把 `.deb` 复制回 `/var/cache/apt/archives`，再跑安装。没命中时先 `--download-only` 下载，把新 `.deb` 复制进用户缓存，再跑同一个安装命令。字体和浏览器直接用 `dpkg -i` 装缓存里的 `.deb`，不走网络。

字体 `.deb` 的版本和键对不上，或包头坏了，先删掉重下。浏览器 `.deb` 的包头坏了，也先删掉重下。包头能读但安装或解包失败时，apt、字体和浏览器都删掉缓存里的包，重下一次再装。第二次安装仍失败，作业红。安装是超时的就不重下：包没问题，重下没用，直接让作业红。

apt 索引更新、apt 安装、pip 安装和 Chrome 下载第一次失败后等 5 秒自动重试一次。第二次失败照样让作业红。现在的上限是：更新索引 4 分钟，测试片装系统包 6 分钟，装字体和浏览器 10 分钟，测试步骤 8 分钟，测试片整个作业 30 分钟。三个准备步骤的上限相加 20 分钟。即使全部用满，测试步骤仍有 8 分钟，余下 2 分钟给检出和小步骤。它们是兜底线，不是预期时长。缓存命中时，准备应远低于这些上限。每条装包命令另有自己的时限，见下面的“装包步骤挂住过”。

`actions/cache` 按 GitHub 的分支隔离规则共享：`main` 写出的缓存能被 `ci/<名字>` 分支恢复，不同的 `ci/<名字>` 分支之间不共享。第一次在新分支上没命中不是错误，装完会按同一分支保存。

### 装包步骤挂住过：原因和现在怎么留证据

2026-12-06 到 12-07，多条分支的多片在“装系统包和页面检查依赖的系统部分”和“装页面检查要的字体和浏览器”两步上没有任何输出，挂满 6 分钟和 10 分钟的步骤上限；同一次运行的其它片几秒就过。缓存命中时也挂，加缓存之前的几次运行，同样这两步 6 分钟超时。

已核实的。前三条来自实跑 47927776998 的 `tests-20` 片，日志里有下面第 4 条留下的计时和现场；其余是读文件、读脚本和本机实验。

- 装 `fonts-noto-cjk` 那条命令两次都挂满 180 秒。给它的是缓存里的本地 `.deb`，输出却是 `Need to get 61.2 MB` 和 `Get: http://azure.archive.ubuntu.com/ubuntu noble/main amd64 fonts-noto-cjk`：apt 绕开本地包去镜像下载，进程停在 `/usr/lib/apt/methods/http`，镜像连接卡住。缓存命中并没有省掉这次下载，装字体那一步一直在联网。
- 同一次运行里装系统包 7 秒就过。man-db 不是这次的原因。
- 这两步原来 `-qq` 加 `> /dev/null` 丢掉了全部输出，命令又没有自己的时限，所以一卡就等到步骤上限，日志看不出停在哪一行。它们是全仓唯一跑包安装的步骤。
- 抢 dpkg 锁在自带机器上可以排除。镜像的构建脚本 `images/ubuntu/scripts/build/configure-apt.sh` 停掉并禁用了 `apt-daily` 和 `apt-daily-upgrade` 的定时器和服务，还卸载了 `unattended-upgrades`。本仓库的 apt 命令也带了 `DPkg::Lock::Timeout=60`，真被锁住会在两分钟左右报错，不会不响。
- 镜像慢或连不上会让 apt 不响，是已知问题（[runner-images #14594](https://github.com/actions/runner-images/issues/14594)、[community #205360](https://github.com/orgs/community/discussions/205360)）。pip 带 `-q` 连不上也会打 `WARNING: Retrying` 和 `ERROR`（本机试过），不会一声不响。

没查清的：apt 为什么不用本地包。本机是 Ubuntu 24.04、apt 2.8.4，用假包试了同版本、不同版本、归档名相同、`all` 架构、没装、已装、升级几种情形，给绝对路径时 apt 都用本地文件（`file:` 地址，`Need to get 0 B`），只有依赖没装时才去镜像取依赖。runner 上差在哪没能复现：可能是以 root 运行、镜像里的 apt 版本不同，或者日志前后几行还有别的信息。所以不再让 apt 经手本地包，改用 `dpkg -i`，它不碰网络。

另外两条只是背景，这次不是原因：

- man-db 触发器在 `ubuntu-24.04` 上拖慢装包有公开记录：[actions/runner #4030](https://github.com/actions/runner/issues/4030)，日志停在 `Processing triggers for man-db`，常见 77 秒，长的超过 7 分钟。`bubblewrap`、`ripgrep` 带手册页，会触发它（`python3-venv` 和字体不带）。`man-db.postinst` 的触发器段只认标记文件：`/var/lib/man-db/auto-update` 在就跑 `mandb`，不在就直接返回，不读 debconf。顺手关掉，重复关没有副作用。
- `fontconfig` 包声明了对 `/usr/share/fonts` 的触发器，触发时跑 `fc-cache -s -v` 重建全部字体缓存。它不重：本机把四个 Noto CJK 字体文件各扫一遍，合计 0.26 秒。

判断，没有日志能核：加缓存之前装系统包那一步的 6 分钟超时，和这次是同一个原因，当时那一步也要从镜像下载。

现在的做法：

1. 缓存命中时，字体和 Chrome 的本地 `.deb` 用 `dpkg -i` 装，不走网络。dpkg 没过又没超时的，让 `apt-get -f install` 补依赖、完成配置，这一步走网络、带时限；最后核对包是装好的状态。
2. 每个装包步骤开头关掉 man-db 自动更新：删掉 `/var/lib/man-db/auto-update`，这一句起作用；debconf 同时设成 `false`，防着 man-db 之后被重新配置时把标记文件建回来。CI 不看手册页。
3. 所有走网络的 apt-get 带 `Acquire::http::Timeout=20`、`Acquire::https::Timeout=20`、`Acquire::Retries=3`：镜像卡住 20 秒算一次失败，最多重试 3 次，不再一卡到底。
4. 每条装包命令都经 `bounded` 跑：带自己的时限，超时就杀掉，退出码 124。输出写进 `$RUNNER_TEMP/ci-install/<名字>.<第几次>.log`，不再进 `/dev/null`。过了只打一行用时；没过就打退出码和输出的最后 40 行。重试不变。补救（清缓存、重下）只在安装报错时走；安装超时就直接让作业红，不重下。步骤的上限没有调大。
5. 一条命令跑满 30 秒还没完，趁它还卡着把负载和装包相关进程记进日志。慢但最后过了的也留得下现场。
| 命令 | 时限 |
| --- | --- |
| 下载系统包 | 90 秒 |
| 安装系统包 | 90 秒 |
| 下载字体 | 120 秒 |
| 用 `dpkg` 装字体、装 Chrome | 180 秒 |
| 补依赖（`apt-get -f install`） | 120 秒 |
| pip 装 `fonttools` | 90 秒 |
| 下载 Chrome | 300 秒 |

以后挂了这样看：

- 找 `--- <名字> 跑了 30 秒还没完，记下现场：`。`mandb` 在跑，说明 man-db 没关掉，查镜像是不是变了。`fc-cache` 在跑，是字体扫描慢。只剩 `apt-get`，负载也低，是在等网络或锁。负载明显高于机器核数，是那台机器当时整体就慢，重跑那一片。
- 看没过的命令打出的最后 40 行。最后一行是 `Processing triggers for …`，卡在那个触发器。停在 `Get:`，卡在下载。`fonts-install` 的输出里出现 `Get: http`，说明本地包又在联网，查这一步的命令。

## 测试片怎么分

`scripts/ci/split_tests.py` 按测试文件分片。片数不手写。`shards` 作业运行一次 `matrix`，得到同一个 JSON 输出：`shard_count` 是自动片数，`shards` 是从 1 到它的片号。测试 matrix、每一片的运行命令和 `ci-ok` 都用这份输出。

分片规则：

1. 读 `scripts/ci/test-durations.txt` 里的历史耗时。每行是：模块、秒、当时的条数。
2. 文件里的条数没变时，直接用历史秒数。
3. 文件里的条数变了时，按条数比例折算。
4. 新文件没有历史时，按单条 5 秒保守估。这样的文件不是错误；生成 matrix 时在日志里列出模块、条数和估值。
5. 单个文件估值超过 150 秒时，先各占一片。它不拆文件，只在日志里点名，不让核对失败。
6. 其余文件的总估值除以目标 120 秒/片，向上取整，得到普通片数。超重片加普通片就是起始片数。
7. 把测试文件按预估秒数从慢到快贪心装箱。每次放进当前总时长最短的一片。一样快时放编号小的一片。时长一样时按文件名排序。装箱后若仍有多文件组成的一片超过 150 秒，自动再加一片重装，直到不超限。
8. 同一份代码每次得到同一组分片。新增测试不需要登记，脚本会自动枚举并分片。

2026-12-06 的初始耗时来自 GitHub 运行 `47663290908`。当时全量按文件串行相加约 17 分钟，分 7 片后每片预估约 147 秒。

2026-12-07 新增测试连续几次让普通片超过 150 秒，各分支分别手调片数后互相冲突，当天改成自动片数。目标值 120 秒/片，给估计误差留出到 150 秒上限的余量。单片准备环境另需约 1 到 2 分钟。

以后调时长：

1. 打开一次全量运行的测试日志。
2. 读日志末尾“耗时（从慢到快）”。
3. 把各片日志里的耗时按测试文件合并，更新进 `scripts/ci/test-durations.txt`。
4. 单个测试文件自己超过 150 秒只列出来，不拆文件；普通片的片数由脚本自动增减，不手调。

## 分片完整性怎么核对

生成 matrix 时，`split_tests.py` 先核对下面几项。任何一项不对，`shards` 作业失败，测试不会开始：

- `tests/` 下所有匹配 `test_*.py` 的文件都被 `unittest discover` 收进来，子目录也算。
- 各片并集等于 `unittest discover` 找出的全量测试。
- 任意两片没有同一条测试。
- 片数等于这次自动算出的片数。
- 没有空片。
- 历史耗时表每行都是模块、秒、条数三列，没有重复模块。

`ci-ok` 再核对一次同一份分片输出：片号正好是 `1` 到自动片数。测试 matrix 的汇总结果必须是 success。这个 success 表示 matrix 生成的每一片都是 success，因此实际成功的测试作业数等于自动片数。

## 每片测试前做什么

每一片都做同一组准备，所以任何一片都能跑任意测试文件：

1. 检出仓库。
2. 把假的 `claude` 放在 `PATH` 最前，并核对它以 97 退出。
3. 更新 apt 索引，恢复 apt `.deb` 缓存，关掉 man-db 自动更新，安装 `bubblewrap`、`ripgrep`、`python3-venv`。
4. 放开 `kernel.apparmor_restrict_unprivileged_userns`，并用和 `app/tasks.py` 相同的参数试跑一次 `bwrap`。
5. 打开 systemd 用户总线，设置 `XDG_RUNTIME_DIR` 和 `DBUS_SESSION_BUS_ADDRESS`。总线没起来就让作业失败。
6. 安装 Node 22、`fonts-noto-cjk`、`fonttools` 4.46.0，并准备好 `CHROME_BIN` 指向的 Chrome。字体和浏览器的 `.deb` 走上一节的缓存。

页面检查本身只在 `docs` 作业跑，不在各测试片里重复跑。测试片仍准备同一套页面检查环境，避免测试文件因为机器环境不同而表现不一致。

## 全量测试怎么核对

三边清单已经删掉：`scripts/ci/sandbox-tests.txt` 和 `scripts/ci/hosted-tests.txt` 不再需要。原因是每一片都放开了沙箱需要的 AppArmor 设置，也做同一组 systemd、Node、浏览器准备。不再需要按“能不能起沙箱”或“能不能离开专用机”手工登记测试。

本地核对和单跑一片：

```bash
python3 scripts/ci/split_tests.py check          # 核对按自动片数分出的分法
python3 scripts/ci/split_tests.py matrix         # 输出 GitHub Actions 用的片号和自动片数
python3 scripts/ci/split_tests.py count          # 输出自动片数
python3 scripts/ci/split_tests.py run 1          # 跑第 1 片
```

下面任何一条对不上，作业就红：

- 各片并集等于全量，两两不相交，片数等于这次自动算出的片数，没有空片。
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
- 浏览器用 `CHROME_BIN`，镜像自带的 Chrome，没有才装缓存或下载的 Google Chrome。Node 22，`fonttools` 4.46.0，字体是 Ubuntu 官方源的 `fonts-noto-cjk`；字体和浏览器的 `.deb` 缓存见“安装包缓存和重试”。
- 截图不上传。

## Linux 容器矩阵

`linux-matrix` 用 Debian 12、Debian 13、Ubuntu 22.04、Ubuntu 24.04、Rocky Linux 9、Fedora 最新六个官方镜像并行跑 `scripts/ci/linux_matrix_container.sh`。每条容器先按 [quickstart.md](quickstart.md) 的支持矩阵装系统包，Node.js 低于 18 时补 Node.js 22 LTS；再用仓库里的假 Claude、假 IM 和假 npm 从上一发布标签全新安装，升级到这个提交，最后直接起实例服务核对 `state/started.json`。不登录智能体，不连真 IM。单作业上限 12 分钟，六条并行。

触发条件是：推送改到 `app/`、`scripts/`、`UPGRADE.json` 或 `.github/workflows/ci.yml`；推送 `release/**` 分支；或手动触发。非 main 分支按 `git merge-base origin/main <提交>` 到本次提交的差异判断，main 按推送前后两个提交判断；main 上前一个提交取不到时直接跑。普通 `main`/`ci/` 提交没改这些文件时整个 matrix 跳过，不占平时合并请求的时间。

## 汇总检查

`ci-ok` 依赖 `shards`、`docs`、测试 matrix 和 Linux 容器矩阵。它按下面的规则算结果：

- `shards` 不是 success：`ci-ok` 红。
- `docs` 不是 success：`ci-ok` 红。
- 测试 matrix 不是 success：`ci-ok` 红。
- matrix 输出的片号不等于 `1` 到自动片数：`ci-ok` 红。
- Linux 容器矩阵跑了但不是 success：`ci-ok` 红；按条件没跑、显示 skipped 不算失败。其他作业的 skipped、cancelled、failure 都不是 success，没有例外。

分支保护的必过检查只认 `ci-ok`。不要把单独的测试片或 `docs` 设成必过检查。

## 没过怎么看

```bash
gh run list --workflow ci.yml
gh run view <运行号> --log-failed
```

没过的测试文件，完整输出在跑测试那一步的折叠块里。某一片红时，先按日志末尾的编号核对它是不是该片该跑的测试，再看测试输出。
