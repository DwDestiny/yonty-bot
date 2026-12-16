# 排障：看到什么、为什么、怎么办

[中文](troubleshooting.md) | [English](en/troubleshooting.md)

> 3.31.0 · 2026-12-03 · 维护：Yonty Bot contributors

按“看到什么 → 为什么 → 怎么办”排。依据是 2026-11-25 在无 systemd、无 bwrap 的干净沙箱里的安装实测，和对应的代码。没实测的：真实飞书和企微、真实 Claude 登录、真实 systemd 启动、Mac；这些地方写的是读代码得出的判断，会标明。搭建步骤见 [guide.md](guide.md)。

## 1. 命令找不到

| 看到什么 | 为什么 | 怎么办 |
|---|---|---|
| `lark-cli: command not found` | 还没装。guide 以前没写安装 | `npm install -g @larksuite/cli`（要 Node ≥16），再 `lark-cli auth login` |
| `claude: command not found`，或 `--cache-check` 报“找不到 claude 命令” | 没装，或装到的目录不在服务的 PATH 里 | `npm install -g @anthropic-ai/claude-code`（2.1.332 的 npm 包声明 Node ≥22），登录后 `which claude` 确认 |
| 装好了，服务里仍找不到 | 服务的 PATH 在 scaffold 生成时写死。先生成、后装到 `~/.local/bin`，PATH 里就没有它 | 装好后重跑 `python3 scripts/scaffold.py <实例目录>`，再重启服务（Linux 和 Mac 都一样；看门狗单元也带这份 PATH） |
| `git: command not found`（裸 Ubuntu） | 系统没装 git | Debian/Ubuntu 用 `sudo apt install git`，Rocky/Fedora 用 `sudo dnf install git` |
| 换不了某家智能体，回执说“没装（PATH 里找不到 agy）”或“装了但没登录”，先不换 | 这台机器上没装它的程序，或装了没登录。服务换之前先核对，不能用就不换，原来的照旧 | 照回执里的办法做：没装的按回执里的装法装（各家的装法登记在 `app/deps.json`），没登录的在终端里跑回执给的登录命令（Devin 是 `devin auth login`）；好了发 `/agents refresh` 重查，再发一次 `/model` |

装完 Node 后用 `node --version` 看版本：三个包要求不同，`@wecom/cli` 要 ≥18。

## 2. 路径不对

| 看到什么 | 为什么 | 怎么办 |
|---|---|---|
| `cp: cannot stat '../app/config.example.json'` 或 `can't open file '../scripts/scaffold.py'` | 旧文档的相对路径以 `docs/` 为起点，和在实例目录、仓库根执行的写法不一致 | 现在所有命令都在仓库根执行：`cp app/config.example.json <实例目录>/config.json`、`bash scripts/ids.sh`、`python3 scripts/scaffold.py <实例目录>`。先 `mkdir -p <实例目录>` |
| scaffold 报 workdir 指向的目录不存在 | 新装时 `workdir` 必须先建好；装好过的实例只警告 | 先 `mkdir -p` 那个目录，或把 `workdir` 改成存在的目录 |
| scaffold 报 workdir 不能是实例目录 | 否则 Claude 会加载实例目录的 `CLAUDE.md` | 改填放代码仓的目录 |
| 装服务时 `ln: failed to create symbolic link ... ~/.config/systemd/user/`，目录不存在 | 新用户还没有这个目录 | 用 scaffold 打印的完整命令，里面已带 `mkdir -p`；手敲时先 `mkdir -p ~/.config/systemd/user` |
| `bash scripts/ids.sh` 打出“标签 （取不到）” | 没装或没登录 lark-cli，或应用没开机器人能力。任一项取不到都会以退出码 1 结束 | 先看 stderr 里的原因：`lark-cli auth status`，用主人账号 `lark-cli auth login`，再重跑。别把空值填进 `config.json` |

## 3. 启用企微但没装 npm

- 看到：scaffold 报“启用了企微，但没找到 npm”，什么都不写（实例没动）。旧版本（实测时的 3.15.1）会抛 `Traceback ... 'npm'`，还留下缺 `rules.md`、服务文件的半成品实例。
- 为什么：企微网关要 `npm install` 官方 SDK，没有 Node 就没有 npm。
- 怎么办：装好 Node 18+ 再重跑；或加 `--no-npm` 先生成，之后在实例目录跑 `npm install --omit=dev --no-audit --no-fund`。`npm install` 本身失败时，scaffold 结尾会打印补装命令，并在“还差 N 样”里列出。旧版留下的半成品，装好 npm 后重跑 scaffold 即可补全（实测用关掉企微的方式验证过）。

## 飞书共享网关没启用（/status 和私聊说在用 lark-cli）

- 现象：升级 5.5 后日志、`/status` 或主人私聊说“共享网关没启用……现在用 lark-cli”。消息收发照旧，但流式卡片和按钮即时应答没开。
- 按提示里的原因补：
  - 没有能用的 node：装 Node 18 以上后重启服务。
  - 网关文件或依赖不完整：在实例 `channels/feishu_gateway` 里 `npm ci --omit=dev --no-audit --no-fund` 后重启。
  - 主应用没有可用凭据：早于 setup.py 向导的老实例常见——lark-cli 把 secret 放在它自己的密钥存储里，实例没有 `state/feishu-credentials.json`。在源码目录运行 `python3 scripts/setup.py` 重填飞书 App Secret，或自己写这个文件（内容 `{"app_id": "cli_xxx", "app_secret": "..."}`，权限 600），然后重启服务。
  - 连续急退降级：看日志里网关的报错，修好重启服务会再试。
- 不想用共享网关：在 `channels.feishu.transport` 明写 `lark-cli`，服务不再提示。

## 4. 服务没起来

| 看到什么 | 为什么 | 怎么办 |
|---|---|---|
| `systemctl --user status fcb-<目录名>` 不是 active | 看日志找原因 | `journalctl --user -u fcb-<目录名> -n 50`，和 `tail <实例目录>/logs/bridge.log` |
| 退出后日志里是 `FileNotFoundError: 'lark-cli'` 一类 Traceback | 服务的 PATH 里没有 lark-cli（见第 1 节）。实测：没装 lark-cli 时 bridge 不退出，日志里反复是 Traceback | 装好 lark-cli、登录，重跑 scaffold，重启服务 |
| 一启动就退出，stderr 有 `reason: signal` | systemd 的 stdin 是 /dev/null，`event consume` 当成退出信号 | 模板已处理；用的是旧生成的服务文件就重跑 scaffold |
| 退出登录后服务就停了 | 没开 linger，退出登录后用户服务被停 | `sudo loginctl enable-linger $USER`（要 sudo，交给用户） |
| 看门狗不报警 | 看门狗单元只生成不启用 | 见 guide 步骤 9 |
| 服务是 Mac | launchd 路径和 PATH 不同；Mac 没实测 | 看 `launchctl list | grep fcb`，PATH 问题同第 1 节 |

## 5. 机器人不回

按顺序查，前一项没问题再往下。

1. 服务在跑吗？见第 4 节。
2. 日志里有 `recv` 吗？没有，是消息没到：
   - 事件 `im.message.receive_v1` 订阅了吗，应用发布了吗（权限、事件、名字每次改动都要重新发布）。
   - 有别的程序在用同一个飞书应用收事件吗：`ps aux | grep -E "event consume|feishu_gateway/gateway.mjs"`。同一应用的事件只推给一个接收方，另一方静悄悄丢消息。
   - 群里没 @ 机器人：默认只收 @ 它的消息。
   - 机器人不在应用的可用范围内。
   - 用 setup.md 第 4 节的 `lark-cli event consume ... --max-events 1` 单独试。
3. 有 `recv` 但没回复：先跑 `python3 bridge.py --cache-check 1`，看 claude 能不能起来、有没有登录。出错会打印 `缓存检查没跑完：原因` 并以退出码 1 结束。
4. 回复被当成了同事的：`owner_open_id` 填错。用 `bash scripts/ids.sh` 重新取，不要手抄。
5. 企微：同一个机器人只能有一条长连接，被另一处挤掉会反复断开，停掉另一边；`owner_userid` 要用日志 `recv` 行里的值，不是 `wecom-cli identity whoami` 的。
6. 机器上的 Claude 额度用完了：用 `/status` 看，额度见 tasks.md 第 5 节。

## 6. 配置文件错误

- 看到：scaffold 报“找不到 …/config.json”“是空的”“第 N 行第 M 列不是合法 JSON”“name 还没填”“owner_open_id 还没填”。当前版本会指出是哪个文件、哪里错，并且什么都不写。实测时的旧版本（3.15.1）这些情况抛 `Traceback`（FileNotFoundError、JSONDecodeError），不说是哪个文件。
- 为什么：`config.json` 没建、复制错了地方、少了逗号，或样例里的占位值没改。
- 怎么办：照 `app/config.example.json` 补；改完用 `python3 -m json.tool <实例目录>/config.json` 查语法。字段说明见 [config.md](config.md)。样例里的示例目录只是占位，要换成你自己的；额外目录和全库搜索默认是空的。样例里的 `小助理`、`张三` 这类占位名字不会被拦，自己别漏改。
- `workdir` 写了不存在的目录：新装会停下；`--cache-check` 报找不到那个目录。

## 7. 没有 bwrap

- 看到：带读范围的定时任务不跑，按失败交回，不降级（schedules.md）；跑 `tests/test_sandbox.py`、`tests/test_outbox.py`、`tests/test_agents.py` 一类用例时，一片失败，输出写“本机没有 bwrap”。
- 为什么：读范围由 bwrap 沙箱落实。
- 怎么办：Debian/Ubuntu 用 `sudo apt install bubblewrap`，Rocky/Fedora 用 `sudo dnf install bubblewrap`。Mac 没有 bwrap。
- 3.30 起 Linux 上没有 bwrap 时，启动和 `/status` 会报缺依赖，`/upgrade` 在跑测试之前就停下、不升，见第 11 节。先装好 bwrap 再发 `/upgrade`。
- 另：没有 systemd、journalctl 的环境里，`test_tasks` 有 3 条测试会报错（找不到 systemctl、journalctl），不是代码问题；有 systemd 的机器上会不会过，没验证。

## 8. 改错 persona 后 rules.md 是空的

- 看到：机器人回复没有边界，守则里的限制全没了（钩子还在）；`rules.md` 是 0 字节。老版本里，`config.json` 的 `persona` 写成不存在的值（例如 `boss`），scaffold 会先清空 `rules.md` 再报错；改回 `work` 重跑，只打印“取不到上次的守则模板”和“完成”，文件仍是空的。
- 为什么：老版本先写盘、后检查。
- 怎么办：
  1. 检查：`wc -c <实例目录>/rules.md`，是 0 就是空的。
  2. 把 `persona` 改成 `work` 或 `personal`，`style` 改成 `veteran`、`tsundere`、`warm`、`minimal` 之一。
  3. 更新到当前版本后重跑 `python3 scripts/scaffold.py <实例目录>`：当前版本先检查再写盘，守则是空的（或只有空白）会按模板补回，输出“守则是空的，已按模板补回”；有内容就不重写。
  4. 守则是软链或只读时脚本不写，会列出来：换成普通文件，或 `chmod u+w` 后再跑。
  5. 手工自救：`python3 scripts/scaffold.py <实例目录> --rules` 整份重写（会盖掉你手改的内容；有改动先备份）。
- 补回后读一遍 `rules.md`，把私密名单等自己的改动加回去。

## 9. 缓存检查出错

`python3 bridge.py --cache-check 3` 出错会打印 `缓存检查没跑完：原因` 并以退出码 1 结束，原因分四种：没装或找不到 claude（第 1 节）、超过 300 秒没返回（单独跑一次 claude，看是不是卡在登录或网络）、claude 退出码非 0、输出不是 JSON（检查 claude 版本和 `base_cmd` 参数）。结论异常再读 [cache.md](cache.md)。

## 10. 外部事件推不进来（webhook）

先确认服务在收：日志里有 `webhook listening on <地址> (<来源名>)`。没有这一行，看 `webhook.listen` 有没有写、`webhook.sources` 是不是空的；有 `webhook listen failed`，多半是端口被占了，换一个端口。

拒收的原因不回给对方，记在决策日志里：

```bash
grep 外部事件 <实例目录>/state/decisions.jsonl | tail
```

| 对方看到 | 为什么 | 怎么办 |
|---|---|---|
| 404 | 路径不是 `/hook/<来源名>` 这一种（多了一段、少了一段）；或者来源没配；或者来源被忽略了：缺 `secret`、`kind` 不是 `hmac`、`github`、`x` | 核对对方填的地址和 `webhook.sources` 的名字；补上 `secret`、改对 `kind`，重启服务 |
| 413 | 正文超过 `webhook.max_bytes`（默认 256 KB） | 调大 `max_bytes`，或让对方少推一些字段。反向代理、隧道自己的上限也要一起调 |
| 429 | 这个来源一分钟内超过 `rate_per_min` 次 | 调大这个来源的 `rate_per_min`；对方一般会重试 |
| 401 | 验签没过。决策日志“外部事件拒收”写了是哪一种：签名不对、时间戳缺了或差太多、没有投递号、只收 POST、没有 `crc_token` | 签名不对：两边的密钥不一样，或签的不是同一份正文（先解析再序列化会变）。`hmac` 的时间差：对一下两边的时钟，差不能超过 `window_s`。没有投递号：`hmac` 要带 `X-Yonty-Delivery`，`github` 要带 `X-GitHub-Delivery` |
| 200 `duplicate` | 这个投递号收过了 | 正常，是对方重发。自己测试时每次换一个投递号 |
| 200 `ok`，任务没动静 | 没有一条盯着的工作命中：来源名不对、`match` 的字不在正文里，或那一条停了。决策日志记“外部事件没人盯” | 让主控跑 `tasks.py watch --do list` 看；命中了会记“外部事件交给任务” |

用 [webhook.md](webhook.md) 第 3 节的 `curl` 在本机发一条，能分清是服务的问题还是代理、隧道的问题。

## 11. 缺系统依赖

- 看到：启动后私聊收到“这台机器缺系统依赖，相关功能会失败：…”；`/status` 的“要你处理”第一条是“缺系统依赖：…”；`/upgrade` 回“新版本 x.y.z 要的系统依赖这台机器上没有，这次不升，当前版本不动：…”。
- 为什么：服务按 `app/deps.json` 查 PATH 里有没有这些命令。`/upgrade` 查的是新版本的清单，新版本多要了一样，旧版本照跑，但不升。
- 怎么办：照提示里的“装：…”装上，清单见 [setup.md](setup.md) 第 5 节。装到后装的目录（如 `~/.local/bin`）的，重跑 `python3 scripts/scaffold.py <实例目录>` 更新服务的 PATH，再重启服务。`/status` 里这一条消失就好了，再发 `/upgrade`。

## 12. 服务异常按日期和类型归类

服务日志 `logs/bridge.log`（连同轮转出去的 `bridge.log.1`、`.2`……）里的 `ERROR`/`CRITICAL` 和后面的 Traceback 不用再人工翻：

- 主人在私聊发 `/status --errors`，或在服务所在机器上跑 `python3 tasks.py diag --errors [--days 7] [--detail 序号] [--versions]`；主控在主人私聊那一轮也可以跑同一条。默认窗口 7 天，最多 60 天，按日志行自己的时间戳算。
- 输出第一行是总览：窗口天数、服务异常几类几次、窗口内经过几个版本和几次启动，以及最近一次启动以后有没有再出现、又出现了几类几次；找不到启动记录会写“找不到最近一次启动的时间”。第二行写看到什么时间为止、窗口内读了多少行、日志最早从哪天起；日志缺失、读不了、轮转缺号、时间戳不连续，或最后一行日志到现在超过一天，会跟在后面写“注意”，超过一天时写“最后一行日志是 …，之后一直没有新的”。各版本启动时间默认不列，加 `--versions` 才在表前列出“各版本启动时间：…”。
- 然后是按最近出现排序的“类型 × 日期”次数表：每行写序号、类型和位置、总次数、出现在哪几天各几次、最后一次的时间和最后一次时的版本；这次启动以后还出现过时加“这次启动后 N 次”。日期超过 5 天时只列最近 5 天，前面写另有几天。最多列 15 类，多的会说还有几类、共几次。
- 归类键是异常类型加最后一个落在本产品代码里的位置（`文件名:函数名`，不带行号和发布目录前缀）；没有 Traceback 的 `ERROR`/`CRITICAL` 按日志文字归类，编号、哈希和时间抹平。
- 默认只给类型和位置，不给异常正文。要看某一类最近一条的 traceback，加 `--detail 序号`（序号是表里的行号）；输出会过 `scrub` 脱敏，家目录写成 `~`。成员任务里不能用，和现有 `diag` 一样只在主人私聊里给。
- 日志缺失、读不了、轮转缺号或时间戳中间断了会写在第二行的“注意”里，不会被当成“窗口内没有异常”。

## 13. 日志里的“旧轮次丢弃”“启动中断重排”

- 看到：`/why 短名#N` 或 `state/decisions.jsonl` 里有“旧轮次丢弃”，原因写“现在是第 N 轮，这个进程跑的是第 M 轮”，或“云端分支头 … 的收尾标记是 …，这一轮是 turn=N”。
- 为什么：一个任务的旧一轮还在跑或迟到了（服务重启、单元没停干净、云端例程交得晚），服务已经开了新一轮。旧一轮的结果和回报被丢掉，不盖掉新一轮。见 [tasks.md](tasks.md) 3.2 节。
- 怎么办：一般不用管，看新一轮的结果。同一个任务反复出现，看 `systemctl --user list-units '<服务名>-task-*'` 有没有停不掉的旧单元。
- “启动中断重排”：开一轮时服务半路重启、单元没起来，服务重新排队，最多 2 次。第 3 次还起不来，任务记中断，按第 4 节查服务和 systemd。

## 14. 换不了 agy，或 agy 报“规则文件 N 字节，超过 agy 的 24KB 上限”，不开工

- 看到：`/model 主控 agy` 回“先不换：Antigravity 装不下主控的规则文件……”，没换成；或者已经在用 agy 当主控，某一轮回“主控的 agy 这一轮没开工：规则文件 N 字节，超过 agy 的 24KB 上限……”；或者任务交给 agy 时回报里写着同样的话。服务启动时也可能私聊你一条“启动体检：规则文件有装不下的”。
- 原因：agy 按字节在 24 KB 处截断规则文件（2026-12-05 实测），后面的守则读不到。服务不让它带着被截的守则干活，所以换之前就拒；已经在用的，那一轮不开工，也不悄悄换回别的智能体。默认实例（没改守则）的规则文件不到 22KB，不会碰到；碰到了说明守则或常驻提示词里加长了。
- 处理：
  1. 主控用 agy：回执里列着守则最大的几节和字节数（`/status` 和升级说明里也有）。新模板守则只留每一轮都要守的规矩，办法类的内容在 `tasks.py docs 主控` 里；老实例里你改过的几节没合进新模板时会留着旧内容，删最大的几节里办法类的旧内容，或删用不上的常驻提示词，再发一次 `/model 主控 agy`。不想精简就换一家装得下的（回执里写了现在能换谁），或 `/agents` 看各家状态。
  2. 任务用 agy：任务版只有准则、`rules.shared` 指定的节、成员档案、常驻提示词和产品说明清单。检查 `rules.shared` 指的节是不是太长，或常驻提示词是不是太长。
  3. 任务版超过 12 KB 但没到 24 KB 不会拒绝，只在 `/why` 和 `state/decisions.jsonl` 里有“守则超长”一条。

## 15. 派活或转交被退回“项目 X 还没有主负责人，不开工”

- 看到：`dispatch` 或 `handoff` 回“先让主人指定负责人”，没有建任务。
- 原因：5.0 起每个项目要有一个主负责人（成员），没有就不开工。升级时按规则选定或新建，新仓库第一次派活前还没有。
- 处理：
  1. `tasks.py project --do list` 看哪些项目没有主负责人。
  2. 没有成员就先建：`tasks.py member --do add --name 名字 --repo 仓库 --intro 一句话 --objective 目标`。
  3. 在主人私聊里指定：`tasks.py project --do set --project 短名 --member 名字`（新仓库 `--project` 写路径）。
- 另一种退回：`handoff --project X` 里的 X 不是已有项目，回“没有项目 X，有：…；写项目短名，或仓库路径”，改写项目短名（`tasks.py project --do list` 看）或仓库路径再转交。
- 升级后成员列表里标“目标待补”的，用 `tasks.py member --do set --name 名字 --objective 目标` 补上。

## 16. 飞书菜单点了没反应，或卡片没有按钮

- 菜单点了没反应：开发者后台没订阅 `application.bot.menu_v6`，或菜单项的响应动作不是“推送事件”，或 event_key 写错（要写 `members`、`projects`、`todo`、`tasks`、`more`）。改完要重新发布版本。`logs/bridge.log` 里搜 `[lark-menu]` 看接收进程有没有起来、搜 `menu key ignored` 看收到的是什么键。
- 菜单回的是文字不是卡片：卡片按钮的接收进程没起来（没订阅 `card.action.trigger`）。服务这时不发按钮，因为按了没人收。日志里搜 `[lark-card]`。
- 两个进程各自重连，一个退出不影响另一个。起来不到一分钟就退出的，重连间隔从 30 秒加倍到最长 5 分钟。配法见 [feishu-menu.md](feishu-menu.md)。
