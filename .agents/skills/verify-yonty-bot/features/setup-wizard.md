# 上手向导

> 1.5.0 · 2026-12-19 · 维护：Yonty Bot contributors
<!-- covers: setup-wizard, wizard-answers, wizard-release-cleanup, wizard-lark-config -->

## 子功能

- `scripts/setup.py`：交互一问一答，或 `--answers` 无人值守（JSON 文件、JSON 文本，`-` 读标准输入）。按步走：系统前提、语言、主控和模型、IM 凭据、生成实例、换进实例；哪一步没过就停在哪一步，修好重跑，已有的值当缺省
- `scripts/scaffold.py --help` / `-h`：打印用法并以退出码 0 退出，不触碰实例目录和 `config.json`（无参数仍按原有错误退出）
- 登录判定五家一个口径，都看 `auth status`：JSON 优先、文本兜底。认不出说“看不出登录状态”，不说“没登录”；向导不替人执行登录命令，只把命令列出来
- 没装的 Agent 程序也逐行列装法：`app/deps.json` 登记的安装命令或文档链接随这一行输出（例如 Devin 的安装脚本地址 `https://cli.devin.ai/install.sh`、Pi 的 `npm install -g @earendil-works/pi-coding-agent`）；程序找不到和登录态认不出是两回事
- 问登录状态的程序起不来（找不到、没有执行权限、一起就报错退出）：说“<程序> 起不来：原因”，不并成“看不出登录状态”（那是程序好好答了、只是读不出登录不登录才说的）
- 智能体更新自测、`/agents drill` 与升级后自测统一没测成口径：账号停用、额度用完、网络或环境缺失等没测成（`ok is None`）不写 `fail`、不写 `tried`、不推 `/agents skip`/`/agents issue`、不算适配失败；只有确认真失败才写 `fail` 并给选项；混合步骤真失败优先于没测成；同一版本全部通过清掉残留 `fail`
- 飞书的应用配置写在实例自己的 lark-cli 目录里（实例的 `state/lark-cli/` 下分 config、data 两层，起 lark-cli 时用两个环境变量指过去），用户级的 `~/.lark-cli` 不读不写。服务里起 lark-cli（发消息、调接口、收事件的三类接收）也带这两个变量：实例里有这份配置才带，老实例不带、照旧
- 机器人凭据存好了、实例自己的 lark-cli 配置里还没有主人的用户登录态：向导给出在实例这一份里登一次的命令。老实例迁过来也要再登一次
- 生成的文件先放实例旁的暂存目录，全部成功才逐个换进：先写换入日志，`current` 留到最后才原子地切。中途失败、被杀都按日志还原，服务每次启动前也按它回滚；已有的实例在换入之前一个字节不动
- 每次生成都建新 release（同一提交、同一内容也一样），`current` 最后切到新的。装完后清旧：scaffold 建成的 release 只留最近 5 个，`current` 指着的和回滚要用的那个（这次之前 `current` 指的）永远不删；不是 scaffold 建成的条目不碰；删不掉不影响生成结果，只在输出里说一句
- 带 secret 的答案只收文件或标准输入，不收命令行里的行内 JSON；报错输出把 secret 的各种写法都打码
- `--answers` 答案文件权限宽于 0600 时，stderr 提醒 `chmod 600` 并写出当前八进制权限；只提醒不阻断，0600 不提醒
- 系统前提的预检见[安装和升级前的系统前提预检](sysreq.md)

## 怎么到这里（用户的角度）

- 第一次装：仓库根目录敲 `python3 scripts/setup.py`，跟着提示答。机器上先装好并登录自己的编程智能体命令行，装好 lark-cli
- 测试、CI、无人值守：写好答案文件再 `--answers`。答案键见 docs/quickstart.md 第 3 节

## 用 ctl 怎么操作

向导不在运行中的实例里，ctl 的子命令管不到它，直接跑向导。它要连真 IM、读真智能体命令行的登录态，所以在用户自己的机器上验，不在沙箱里验。

先把答案写成文件。`app_id`、`app_secret`、`owner_open_id`、`bot_open_id` 换成自己飞书应用和主人的，其余照抄；`agent` 写自己登录好的那家（claude、devin、agy 等）：

```bash
umask 077
WORK="$HOME/yb-wizard" INST="$HOME/yb-wizard/bot"
mkdir -p "$WORK" && cat > "$WORK/answers.json" <<'EOF'
{
  "language": "zh",
  "agent": "claude",
  "im": "feishu",
  "app_id": "cli_xxx",
  "app_secret": "填飞书应用的 app secret",
  "instance_dir": "/home/you/yb-wizard/bot",
  "workdir": "/home/you/yb-wizard",
  "name": "小助手",
  "owner_name": "你",
  "owner_open_id": "ou_xxx",
  "bot_open_id": "ou_yyy"
}
EOF
```

`instance_dir`、`workdir` 要写绝对路径（把 `/home/you` 换成自己的家目录），实例不能放在源码检出里面。然后在仓库根目录跑，输出存进证据目录：

```bash
mkdir -p _tmp/verify/evidence
python3 scripts/setup.py --answers "$WORK/answers.json" > _tmp/verify/evidence/setup-wizard.out 2>&1; echo "exit=$?"
tail -n 3 _tmp/verify/evidence/setup-wizard.out
ls -la "$INST"; readlink "$INST/current"
ls -la "$INST/state/lark-cli/config"; ls -la "$HOME/.lark-cli" 2>&1 | head -n 3
```

看到这些才算好的：

- `exit=0`，输出最后一行是「上手向导完成。」，全文没有 `Traceback`，也没有 app secret 的原文（`grep -c "<app secret 的原文>" _tmp/verify/evidence/setup-wizard.out` 是 0）
- 实例目录里有 `config.json`、`yonty-bot.json`、`bridge.py`、`channels`、`hooks`，`current` 指向 `releases/` 下的一个版本目录；实例旁没有留下的暂存目录
- `state/lark-cli/config/config.json` 在，权限 0600；用户级 `~/.lark-cli` 的时间还是运行向导之前的（没被读写）
- 输出里有「机器人凭据存好了，但实例自己的 lark-cli 配置里还没有主人的用户登录态」和一条带 `LARKSUITE_CLI_CONFIG_DIR=` 的登录命令：主人照它在实例这一份里登一次，用户级的那份不动
- 原样再跑一遍：还是 `exit=0`，`config.json` 和 `state/lark-cli/config/config.json` 的时间没变（没重写）

沙箱里没有登录好的智能体、也不连 IM，这条真命令跑不到底；沙箱里验向导本身和“服务起 lark-cli 带实例配置目录”用测试：

```bash
python3 -m unittest \
  tests.test_setup_wizard.SetupWizardTest.test_feishu_happy_path_noninteractive \
  tests.test_channels.LarkInstanceConfigTest.test_launches_carry_the_instance_dirs_only_when_the_instance_has_its_own \
  tests.test_channels.LarkInstanceConfigTest.test_every_place_that_launches_lark_cli_passes_the_instance_env \
  tests.test_channels.LarkInstanceConfigTest.test_standalone_watchdog_registers_the_instance_it_was_loaded_from \
  tests.test_channels.LarkReceiveLoopsTest.test_startup_launches_the_three_consumers_with_the_instance_dirs_on_a_new_instance \
  tests.test_channels.LarkReceiveLoopsTest.test_startup_launches_the_three_consumers_with_nothing_extra_on_an_old_instance \
  tests.test_channels.LarkReceiveLoopsTest.test_gateway_fallback_launches_the_three_consumers_with_the_instance_dirs
```

看到这些才算好的：全绿。`LarkReceiveLoopsTest` 的三条是真起实例、假 lark-cli 记下收到的环境变量：新实例带实例的配置目录和数据目录，老实例什么都不带，共享网关急退回退到 lark-cli 后也一样带。


### 安装命令、答案文件权限和清旧 release

向导不在运行实例里，ctl 没有对应子命令；这三条用点名的行为测试验，不跑整份测试文件：

```bash
python3 -m unittest \
  tests.test_setup_wizard.SetupWizardTest.test_feishu_happy_path_noninteractive \
  tests.test_setup_wizard.SetupWizardTest.test_answers_file_wider_than_0600_warns_without_blocking \
  tests.test_setup_wizard.SetupWizardTest.test_old_releases_are_cleaned_after_generate
```

看到这些才算好的：

- 三条都 OK。快乐路径的输出里有各未装 Agent 的安装提示；当前清单里 Devin 是 `https://cli.devin.ai/install.sh`，Pi 是 `npm install -g @earendil-works/pi-coding-agent`（改 `app/deps.json` 的装法时这里跟着改）
- 权限用例覆盖 0644 提醒、0600 不提醒，且只是 stderr 提醒，不拦安装
- 清旧 release 用例覆盖：scaffold 建成的只留最近 5 个；当前 `current` 和回滚要用的上一版永远不删；非 scaffold 条目不碰；删不掉只提示「旧 release 没清掉」不影响生成。手工看实例时，`releases/` 里目录名不是 scaffold 形状的（例如自己放的备份）不该被向导动

## 登录判断和 `/agents drill`

向导的 agents 步骤和 `/agents drill <家>` 用同一套判登录（`agents.auth_probe`）：

- `claude auth status` 的 JSON 回答（`"loggedIn": true`）认作已登录；首行文字的老写法也认。
- 程序起不来（没有执行权限、一起就报错退出）说「<程序> 起不来：原因」；程序根本找不到说「找不到 <程序> 命令（未安装）」；程序好好答了但读不出才说「看不出登录状态」。
- `/agents drill pi`（以及 `/agents update pi`、升级后自测）任何一步出错，主人收到「<家> 演练没做完：原因」，不会只停在「在演练」。以前 Pi 拼钩子环境时 `YB_HOOK_LOG` 给了两次，后台线程无声崩掉。
- 没测成（`ok is None`，如账号停用、额度用完、网络或环境缺失）只提示这次没测完，不写 `fail`、不写 `tried`、不推 `/agents skip`/`/agents issue`、不算适配失败；确认真失败才写 `fail` 并给跳过/议题两个选项；混合步骤真失败优先于没测成；同一版本全部通过清掉残留 `fail`。

用 ctl 验（假程序，不用真登录）：

```bash
./.agents/skills/verify-yonty-bot/ctl say --run "$R" '/agents drill pi' --out _tmp/verify/evidence/drill-pi.json
```

看到这些才算好的：先有「在演练」，随后有一条最终回执（做完的结果，或「Pi 演练没做完：原因」）。把假 claude 换成 `chmod -x` 或 `exit 3` 的脚本再跑 `/agents drill claude`，回执写「claude 起不来：原因」。

## 实例自己的 lark-cli 目录

向导不再写用户级的 `~/.lark-cli/config.json`：飞书应用配置写进 `<实例>/state/lark-cli/`，服务起 lark-cli 时带上它。验：上一节的 `LarkInstanceConfigTest`、`LarkReceiveLoopsTest`；手动跑向导时用临时 HOME，跑完比对 `~/.lark-cli` 下文件的修改时间没变。

## 容易看错的地方

- 实例目录写在源码检出里面（比如仓库下的 `_tmp/`）会被拒，退出码不是 0，实例不动。换到家目录下的路径再跑。
- 带 secret 的答案写成命令行里的 JSON 字符串会被拒：secret 会进进程参数和 shell 历史。写文件（权限 0600）或用 `--answers -` 从标准输入给。
- 「看不出登录状态」不是「没登录」：是这家对 `auth status` 的回答认不出。别去重新登录，先看这家命令行的输出。
- 老实例（升级上来的、没有 `state/lark-cli/`）服务照常起，起 lark-cli 不带那两个变量；想迁到实例里就重跑向导，迁完主人在实例这一份里再登一次。
- 「上手向导完成」只说明实例生成好、换进去了：机器人收不收得到消息，另起服务后发一句 `/help` 看。
