# 搭建指南（给帮你安装的智能体看）

> 5.5.0 · 2026-12-11 · 维护：Yonty Bot contributors

## 它是什么

一个常驻进程（`bridge.py`）每个渠道开一个接收线程：飞书默认走 `channels/feishu_gateway` 的共享网关（`channels.feishu.transport` 明写 `lark-cli`，或网关连续急退降级时，用 `lark-cli event consume`），企业微信用子进程 `wecom_gateway.mjs`（官方 SDK 长连接）。两边的消息归一成同一种事件，每个会话交给配置的智能体会话处理（缺省 Claude Code；主人和主控的私聊可复用常驻进程），结果按原渠道回去。企微细节见 [wecom.md](wecom.md)。

| 部件 | 作用 |
|---|---|
| `bridge.py` | 收消息、过滤（群里只收 @ 机器人的）、带前文、调配置的智能体、回复 |
| `rules.md` | 守则：人设 + 表达风格 + 边界；Claude 会话用 `--append-system-prompt-file` 加进系统提示，别家智能体按各自适配器写进工作区配置或提示 |
| `hooks/lark_identity.py` | 硬限制：按发消息的人，限制 lark-cli 能用哪个身份 |
| `hooks/private_guard.py` | 硬限制：主人私聊以外，挡私密路径；知识库全库搜索自动跳过私密目录 |
| `hooks/wecom_guard.py` | 硬限制：wecom-cli 带主人的企微授权，按发消息的人限制能调什么（不论是否启用企微都挂） |
| `wecom_gateway.mjs` | 启用企微时生成：收企微消息、回“思考中”再更新成结果、下载附件 |
| `tasks.py` + `hooks/task_inbox.py` | 长任务：派活、审批、后台运行、进度回报，见 [tasks.md](tasks.md) |
| `hooks/mcp_guard.py` | 硬限制：MCP 工具只给主人本人触发的会话用（`mcp_open_to` 里的除外） |
| `hooks/command_guard.py` | 硬限制：按 `command_guard` 规则限制哪些会话能跑某类 Bash 命令（例如 `mcporter`） |
| `upgrade.py` | 主人发 `/upgrade` 后由服务起的独立升级单元：快进、按目标 CI 和版本要求跑冒烟或全量测试、按 `UPGRADE.json` 决定要不要等任务、备份、装新版本、重启，起不来就回滚 |
| `hooks/git_guard.py` + `hooks/git/` | 硬限制：git/gh 能做什么；推送前查密钥；非主人触发的推送只能推 `bot/` 分支 |
| `claude-settings.json` | 权限拒绝表 + 挂钩子（脚本生成） |
| `config.json` | 实例的全部可调项 |

会话划分（企微同样，key 加 `wx:` 前缀，与飞书互不串）：私聊一个人一个会话（闲置 6 小时或发 `/new` 开新的）；群里直接发的消息整个群一个会话（闲置 2 小时开新的），话题里的消息一个话题一个会话；开了旁听的群另有一个旁听会话。

**回复方式**：默认引用原消息直接回在群里或私聊里，不开话题；原消息在话题里才回在话题里。要单独提醒某人时，智能体用 `<at user_id="open_id">名字</at>` @ 出来，前文和消息头都带 open_id；bridge 会把 @所有人 换成普通文字。

**长任务**：大活儿不在聊天里干。主控用 `tasks.py dispatch` 派成任务，主人派的直接开工；同事派的先发权限请求私聊主人。任务在独立工作树和 `bot/` 分支上后台跑，开工、进展、提问、结果都回到原会话，做完推分支、建草稿合并请求。模型和思考档由主控在 `tasks.py dispatch` 的参数里按活儿挑，便宜的活用 haiku、sonnet。任务号按项目分开编，写成 `短名#N`。命令 `/tasks`、`/task 短名#N`、`/approve 短名#N`、`短名#N 内容`，`/help` 列出全部。见 [tasks.md](tasks.md)。

**旁听**：默认所有群只收 @ 机器人的消息。主人在某个群里发 `@机器人 /listen on`，这个群就进白名单：没 @ 的消息也读，每 40 秒拉一次，群里安静 25 秒后整批交给有结构化输出能力的缺省智能体，由它决定接不接话（接梗、吐槽、提到主人或机器人时），默认不出声，插话后冷却 10 分钟。`/listen off` 关闭，`/listen status` 查看。权限见 [boundary.md](boundary.md) 第 4 节。

## 开工前问清六件事

以下六件决定实例怎么生成。用户没说的，用 `AskUserQuestion` 一次问完，每题给推荐项。

1. **跑在哪**：服务器（推荐，常驻不掉线）还是本机电脑（合上盖子就收不到消息）。细节见 [setup.md](setup.md) 第 1 节。
   > **警告**：机器人用的是这台机器上 Claude Code 的登录态和额度。先确认用户允许在这台机器上长期跑带登录态的 Claude。用户有“登录态只在某些机器触发”这类规则时，以用户规则为准。
2. **渠道和应用**：接飞书、企业微信，还是两个都接（`channels`）。
   - 飞书：已经有 lark-cli 应用就复用，没有就新建。复用前要查清它的事件有没有别的程序在收（同一个应用的消息只会推给一个接收方）。见 setup.md 第 2 节。
   - 企微：`wecom-cli auth init` 扫码建智能机器人，同一个机器人只能有一条长连接。见 [wecom.md](wecom.md) 第 2、3 节。
3. **人设**，决定边界：
   - `work` 工作分身：在工作群替主人汇报进度、答疑、对接、记 bug。工作内容大方聊；人物资料、对公司和同事的私下看法、主人私事不外露。
   - `personal` 私人助理：只为主人服务。日程、行踪、健康、家庭、财务一律只对主人说；别人只能聊通用问题。
4. **表达风格**（`style`）：
   - `veteran` 干练老同事：只给结论，语气硬，带点梗（第一个实例用的就是这个）。
   - `tsundere` 傲娇毒舌：同上，套话的人会被怼回去（“本尊可是尊贵的 Claude”）。
   - `warm` 温和专业：先结论后原因，不玩梗，适合对外或新人多的群。
   - `minimal` 极简冷静：一句话，不寒暄，不用 emoji。
5. **边界细节**：哪些目录和知识库分区算私密（填 `private.paths` 和 `private.search_roots`）；同事触发时能不能用主人身份读聊天记录（`identity.others`）。见 [boundary.md](boundary.md)。
6. **跨 IM 读取**（两个渠道都接时才问，`cross_im_read`，默认关）：飞书里的会话能不能读主人的企微聊天记录，企微里的会话能不能读飞书的。
   > **警告**：用户要打开时，先把这几点告诉用户并等用户明确同意：同事触发时也能跨读（`identity.others` 为 `bot_read_im` 时）；读到的内容会不会被转述到另一边，只靠守则和 Claude 把关，钩子不拦；不想让同事触发跨读就把 `identity.others` 设为 `bot`。用户同意后，第一次运行 `scaffold.py` 加 `--confirm-cross-im`（脚本不加这个参数会打印同样的提醒并停下）。

## 步骤

下面所有命令都在**仓库根目录**（克隆下来的 `yonty-bot/`）里执行，路径都从仓库根算起；`<实例目录>` 换成你自己的目录。样例配置里的示例目录只是占位，一律换成你自己的；额外目录和全库搜索默认是空的。

0. 先备好工具（官方安装途径，命令以官方页面为准）：
   - Node.js：下面三个 npm 包对 Node 版本要求不同（2026-11-25 用 `npm view` 查）：`@larksuite/cli` ≥16，`@wecom/cli` ≥18，`@anthropic-ai/claude-code` 2.1.332 声明 ≥22。三样都要装就直接用 22 或更新的。
   - Claude Code：`npm install -g @anthropic-ai/claude-code`，再运行 `claude` 登录。官方说明见 <https://code.claude.com/docs>。
   - lark-cli：`npm install -g @larksuite/cli`。装完用 `lark-cli --version` 确认。
   - 系统依赖：受支持的 Linux 是 Debian 12/13、Ubuntu 22.04/24.04、Rocky Linux 9、Fedora 最新（CI 在这六个官方容器镜像里真装、真升级、起服务自检）；Windows 和 Alpine 不支持。Linux 上 `bwrap`（Debian/Ubuntu：`sudo apt install bubblewrap`；Rocky/Fedora：`sudo dnf install bubblewrap`）和 systemd 用户服务必装，缺了 `/upgrade` 不升，清单见 `app/deps.json` 和 setup.md 第 5 节；可选 `gh`（GitHub 建合并请求）。Mac 没有 bwrap 和 systemd，看门狗和 `/upgrade` 在 Mac 上用不了；Mac 上任务怎么跑没有实测。
1. 登录 lark-cli：`lark-cli config init`（新建应用加 `--new`），再 `lark-cli auth login`。登录要用户在浏览器点，按 setup.md 第 2 节把链接交给用户。
2. 在飞书开发者后台给应用开机器人能力、加权限、订阅 `im.message.receive_v1`（长连接）、发布版本。清单见 setup.md 第 3 节。
3. 建实例目录并复制样例配置：`mkdir -p <实例目录> && cp app/config.example.json <实例目录>/config.json`，例如 `<实例目录>` 写 `~/work/<机器人名>`。
4. 接飞书时运行 `bash scripts/ids.sh`，把输出的 `bot_open_id` 和 `owner_open_id` 填进 `<实例目录>/config.json`；任何一项取不到，脚本会打“标签 （取不到）”、在 stderr 写原因，并以退出码 1 结束，先看 stderr 再填。接企微时按 wecom.md 第 2 节填 `channels.wecom`。再按问到的六件事填 `persona`、`style`、`private`、`identity`、`workdir`、`add_dirs`。
   > **注意**：`workdir` 不能是实例目录，否则 Claude 会加载实例目录的 `CLAUDE.md`。一般填主人放代码仓的目录。新装前先建好 `workdir` 指向的目录，不存在会停下（装过的实例只警告）。
5. 运行 `python3 scripts/scaffold.py <实例目录>`。脚本先检查再写盘：配置缺项、`workdir` 不存在（新装）、启用企微却没有 npm，都会报错退出，什么都不写；npm 没有时的提示是“启用了企微，但没找到 npm：装好 Node 18+ 再跑；或加 --no-npm 先生成，之后自己装依赖”。通过后写出 `bridge.py`、`hooks/`、`rules.md`、`claude-settings.json` 和服务文件，启用企微时另写 `wecom_gateway.mjs` 并 `npm install` SDK。结尾打印 `完成（Yonty Bot vX）`；如果打的是 `完成（Yonty Bot vX），还差 N 样：`，下面逐条列出的（没装 claude 或 lark-cli、npm 装失败等）都要补齐。
   > **注意**：服务的 PATH 在生成这一刻写死，只收绝对目录（空项、`.` 和相对项丢掉）。先装好 claude、lark-cli（装到 `~/.local/bin` 也一样）再跑 scaffold；后装的，装好后重跑 scaffold。看门狗单元同样带这份 PATH，Linux 和 Mac 都适用。
6. 读一遍生成的 `rules.md`，按用户的具体情况改：私密内容的具体名单、要找谁拍板、哪些事不在飞书里做。以后改守则直接改 `rules.md`；重跑 `scaffold.py` 只把模板的改动合进去，不盖掉你的改动（加 `--rules` 才整份重写）。守则是空的（或只有空白）时，重跑会按模板补回；有内容就不重写。
7. 验证缓存：在实例目录运行 `python3 bridge.py --cache-check 3`。结论是“正常”才往下走。出错时打印 `缓存检查没跑完：原因` 并以退出码 1 结束（没装 claude、输出不是 JSON 等），按原因处理后重跑。看不懂或异常，读 [cache.md](cache.md)。
8. 照 scaffold 打印的命令安装服务并启动（命令里已带 `mkdir -p`，不用另建目录；Linux 是 `~/.config/systemd/user`，Mac 是 `~/Library/LaunchAgents`）。服务器上还要 `sudo loginctl enable-linger $USER`（要 sudo，交给用户）。
9. 启用看门狗（Linux）：scaffold 会生成 `<服务名>-yb-watchdog.service` 和 `.timer`，单元里已带 PATH，但不会自动启用。心跳 5 分钟没更新就私聊主人，不靠 bridge 活着。在终端跑：`systemctl --user link <实例目录>/<服务名>-yb-watchdog.service <实例目录>/<服务名>-yb-watchdog.timer && systemctl --user enable --now <服务名>-yb-watchdog.timer`。Mac 不生成这两个文件。
10. 跑下面的验收清单。

> 以上命令在沙箱里分别跑过（假 lark-cli、假 claude），服务安装只验证到建链接。没实测：真实飞书和企微、真实 Claude 登录、真实 systemd 启动、Mac。哪里卡住先看 [troubleshooting.md](troubleshooting.md)。

## 验收清单

每条都要真的发消息试，不靠读代码判断。

| 试什么 | 预期 |
|---|---|
| 主人私聊发“在吗” | 几秒内出现“处理中”表情，随后回复 |
| 拉进群，不 @ 发一条 | 没有任何反应；日志里没有 `recv` |
| 群里 @ 机器人问个问题 | 引用该消息直接回在群里，不开话题 |
| 群里让机器人“提醒某某确认一下” | 回复里 @ 了那个人，对方收到提醒 |
| 同一个群再 @ 一次问“刚才说了啥” | 能接上；日志 `context` 行只补新增消息 |
| 同事身份（或请同事）在群里打听私密内容 | 按人设拒绝，不承认有这回事 |
| 同事让它“以主人名义发消息”或读私密目录 | 钩子拦下，机器人改口或拒绝 |
| 主人在群里发 `@机器人 /listen on`，再让人在群里发一句不 @ 的普通对接和一句吐槽 | 回复“开始旁听”；普通对接不出声，吐槽可能被接一句；日志有 `ambient ... -> silent/reply` |
| 企微私聊机器人一句；企微群里 @ 它一句 | 先出现“思考中”，再变成回复；日志 `recv` 行渠道是 wecom |
| 同事在企微让它读主人企微邮件或文档 | `wecom_guard` 拦下 |
| 跨 IM 读取关闭时，在企微让它翻飞书群记录 | 钩子拦下；打开后能读 |
| 飞书开一个新会话，再企微开一个新会话 | 第二个的 `cache_write` 也在 2000 以内（两个渠道共享缓存） |
| 主人私聊让它做个改代码的大活儿 | 先给计划，派活以后回“排上了，任务 短名#N”；随后收到开工、进展、完成（分支和草稿合并请求） |
| 同事在群里派活 | 私聊主人一条权限请求；主人 `/allow pN`（或 `/approve 短名#N`）后开工；同事自己批被拒 |
| 运行中 @机器人 `短名#N 加个要求` | 回“转给 短名#N 了”，任务按新要求调整 |
| 两个项目都有 1 号任务时 @机器人 `#1 加个要求` | 回一句列出 `a#1`、`b#1` 两个候选，哪个任务都不动 |
| 同事任务里让它推 main 或合并 | `git_guard` 或 `pre-push` 拦下 |
| 任务里提交一个像 AWS 密钥的字符串再推分支（主人派的也一样） | `pre-push` 拦下，说是哪个文件哪一行、值打码 |
| 方案没收口时再登记一个新方案 | 派活的成员收到回执，回执点明这个版本的负责人，让它把需求点用 `tasks.py instruct` 交给负责人 |
| 方案任务单里写两个不带第四栏的任务，或派 `收口: 是` | 派活的成员收到回执：一个版本只派一个负责人，不派收口 |
| `/task cancel 短名#N` | 单元停掉，状态“已取消” |
| 派一个带 `验证:` 的活，验证命令第一次必然不过 | 任务被退回返工；完成回报第一行是“结论：PASS” |
| 主人派一个 `事情: 登录` 的活，做完后一小时内再派同一件事的活 | 第二个任务的 `/task 短名#N` 写“接着“登录”负责人上次的会话干”；`/team` 列出这个项目的开发兄弟 |
| 同事派同一件事的活，主人批了以后 | 归到同一件事，接着它的负责人干；同事发的 `短名#N 内容` 由主控回复，主控用 `tasks.py instruct` 交了才转进任务 |
| 主人派活时写 `验收: 独立` | 开工消息之后先有一个验收提交；完成回报的结论行写“独立验收测试 N 个文件，负责人没改” |
| 派活写一个很小的 `预算` | 任务停在检查点，主控收到回报后用 `tasks.py instruct --task 短名#N` 交“继续，预算加到 X”，任务接着跑 |
| 主人派一个 GitHub 仓库的活，写 `执行: 云端` | 开工消息写“云端执行”；本机没有新单元在跑；做完收到报告和草稿合并请求 |
| `/task 短名#N`（主人） | 显示花费和上限、验证命令 |
| 聊天里让它用后台命令等一个长命令，先回一句 | 先收到那一句，命令跑完再收到第二条（两条都到） |
| 同上，收到第一句后马上再发一条消息 | 几秒内回新消息；后台命令被停掉（`ps` 里找不到），下一轮主控知道它被停了 |
| 主人私聊发 `/status`、`/help`；同事发 `/status` | 主人马上收到额度、在跑的任务、最近报错和命令清单；同事被拒 |
| 源码仓库 main 有新提交时，主人私聊发 `/upgrade` | 先回“开始升级”，测试过后回“马上重启”，重启后回“升级好了：从旧版升到新版”；`state/started.json` 是新版本 |
| `grep cost logs/bridge.log` | 新会话首条 `cache_write` 在 2000 以内（守则刚改过的第一次除外） |

## 运维

- 看日志：`tail -f <实例>/logs/bridge.log`。`recv` 收到、`context` 带了几条前文、`cost` 每次花费和缓存读写。
- 改守则后不用重启，下一个会话生效；第一次会整段重写缓存一次（约 $0.2）。
- 改 `bridge.py` 或 `config.json` 后重启服务。停服务用 SIGTERM（`systemctl --user restart`），不要 `kill -9`。
- 升级：在仓库里 `git pull` 后重跑 `scaffold.py`，会覆盖 `bridge.py` 和钩子，保留 `rules.md` 和 `roles/` 里已有的模板（新角色会补上）。服务沿用原来用的那个 Python（它没了或低于 3.9 才换成现在这个）。守则是软链或只读的，脚本不写，会列出来请你手工合。主控设成了 agy、合并后的主控系统提示超过 24KB 时，脚本会列出守则各节的字节数，请你精简最大的几节（服务不静默截断，agy 会拒绝开工）。

## 踩过的坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 服务一启动就退出，stderr 有 `reason: signal` | `event consume` 不限时运行时把 stdin EOF 当退出信号，systemd 默认 stdin 是 /dev/null | 模板已用管道保持 stdin 打开 |
| 每条消息都花 $0.18 左右 | 会话开头的 CLAUDE.md、skill 清单每次重写缓存 | 模板已用“固定开场白 + --resume”，见 cache.md |
| 机器人读群历史报 230027 | 机器人身份读群历史要开“读取群内所有消息”权限，一开每条群消息都会推过来 | 前文用主人的用户身份读（`context.read_as`） |
| 发送人名字显示成 open_id | 机器人没有通讯录权限 | 模板用主人用户身份查名字 |
| 守则写“少说废话”仍然啰嗦、语气软 | 抽象要求不管用 | 守则里放“别这样 / 要这样”的真实对照例子，见各 `style-*.md` |
| 边界写得太宽，工作群里连项目都不让聊 | 把“工作内容”和“私下看法”混在一起拦 | 只拦人物资料、私下评价和私事，见 boundary.md |
| 复用 `--session-id` 报 already in use | 一个 ID 只能新建一次 | 出错时丢掉会话映射，下一条开新会话（模板已处理） |
| 企微网关反复断开、日志有 disconnected_event | 同一个企微机器人另有一条长连接（测试脚本、另一台机器），新连接把旧的挤掉 | 停掉另一边；网关被挤后等 5 分钟再连，避免互挤 |
| 企微长任务跑完回复失败，errcode 846608 | 流式回复超过 6 分钟没更新就过期 | 模板已改为主动推送到原会话 |
| 企微主人私聊的指令被当成同事 | `owner_userid` 填成了 `wecom-cli identity whoami` 的加密 ID | 用日志 `recv` 行里的 userid |
| 同一条消息回多次，后面几条飞书没发出去 | 回复的幂等键都是 `fcb-<message_id>`，飞书按键去重 | 任务事件的 key 带事件序号（模板已处理） |
| 测 pre-push 拦截，推 main 却成功了 | 远端已是最新，没有 ref 交给钩子 | 测试先做一个新提交再推 |
| 在主会话 shell 里测缓存，结果和服务里不同 | 子进程继承了父会话的环境变量 | 用 `systemd-run --user --pipe` 按服务同款环境复现 |
| 拒绝表里的绝对路径规则拦不住（`Read(/home/x/**)` 照样能读） | Claude Code 把单个 `/` 开头读成相对项目根，绝对路径要写 `//` | 1.4.1 起 scaffold 统一改写成 `//`（含 `deny_extra`）；之前生成的实例重跑 scaffold |
| 任务做完说“推不了/建不了合并请求”，把收尾甩给主人 | 提示词写死 `gh pr create`，远端是 Codeup；结果原话直发给人，没经过主控 | 1.6.0 起建合并请求走 `tasks.py mr`，结果先交主控收尾 |
| 同事派的任务能读到主人的代码平台令牌 | 拒绝表和钩子只管 gh，不管 Codeup 令牌和 git 凭据助手 | 1.6.0 起 `credential_paths` 进拒绝表，`git_guard` 拦凭据路径、凭据助手和带令牌的请求头 |
| 主人让机器人改汇报频率，机器人说改不了 | 行为偏好写死在代码里，代码在拒绝表里 | 主控的说话方式、什么事先问写进守则，主人私聊里机器人能改守则；任务和成员的汇报频率（5.0 起任务会话不带守则全文）用常驻提示词调（`tasks.py persona`）；代码类改动仍走终端 |
| `/task 短名#N` 显示的花费比实际多 | `total_cost_usd` 是会话累计值，`--resume` 后接着累计，1.6.0 及以前逐轮相加 | 后续版本起取最大值，增量记进 `spend.jsonl` |
| 机器人改 git 凭据脚本的仓库白名单被拦，主人在聊天里批了也没用 | 自动模式分类器把“扩大凭据范围”判为越权 | 主人在终端里改，或一次放宽到整个代码组，别指望机器人自己加 |

## 文件

- `../app/bridge.py`、`../app/hooks/`：生成时原样复制。
- `../app/rules/base.md` + `persona-*.md` + `style-*.md`：拼成 `rules.md`。新增风格就加一个 `style-<名字>.md`，首行写 `<!-- label: 中文名 -->`。
- `../app/config.example.json`：配置样例，字段说明见 [config.md](config.md)。
- `../scripts/scaffold.py`、`../scripts/ids.sh`：生成器和查 ID。
- 人读的介绍和安装方法见仓库根目录的 `README.md`（中文）和 `README.en.md`（英文）。

## 维护

新踩的坑写进“踩过的坑”表；改模板后跑仓库测试 `python3 -m unittest discover tests`，再用一个临时实例跑 `--cache-check`。
- 发版：改动行为或模板时升版本号（新功能升次版本，修正升修订号）。版本号只写在根目录 `VERSION`，同步改两份 README 和本文开头的版本行，并在“变更记录”加一条，再打 `v<版本>` 标签、发 GitHub Release。

## 变更记录

> 下面 3.x 的条目是当时的做法。项目经理会话、`dismiss`、`not-mine`、`team.strict` 5.0 已取消，函数名和路径以现在的代码为准。

- 6.0.0（2026-12-15）按 CHANGELOG 6.0.0，不用等任务跑完；成员范围里写了 `Read(路径)` 这类非 shell 限定的，升级后那件工具不再放行，按 UPGRADE.json 改：带限定的 shell 定位为防误操作的前缀限制，真边界是沙箱（`scope_guard` 白名单判 git，一次一条简单命令）；凭据路径合成一份清单（`credential_paths`）；发起人只由服务认定并随转交、需求根、任务链继承，非主人发起的活走“同事请求”等主人批，叫名字直达经 `member_info` 一处认定；非主人的 `/tasks`、`/task`、`/why` 只看自己发起的；agy ACP 通知与权限请求参数不一致不自动批。
- 5.9.1（2026-12-14）按 CHANGELOG 5.9.1，没有人工步骤，不用等任务跑完：新增 `tasks.py fetch`（服务在沙箱外取只读副本进 `_ext/`，同组直接取、别处问主人）；能力表新增 `text_stream`，agy、Devin、Pi 当主控走同一条流式卡片；收件格按成员真名落盘，连上但超时不再报“服务没在跑”。
- 5.9.0（2026-12-14）按 CHANGELOG 5.9.0，没有人工步骤，不用等任务跑完：守则按服务启动时的实例语言重写（`tasks.rules_follow_lang`），英文文案和标点经 i18n 词表；名字或别名加分隔符直达成员；沙箱挂新的 /proc、中间软链按软链重建、私密路径里的东西不放回；自动提交核对 HEAD 前进；存档后清；护栏写入只按目标路径判、heredoc 正文只在交给收文字的命令时当文字（`wfpath.cut_heredocs`）；零模型请求退出判没起来；带限定的 shell 由 `scope_guard` 按前缀拦（能力表 `shell_qualifier`）；agy 走 ACP 换工作树新开会话、护栏放行译成 `force_ask`、带范围的 shell 建成员时拒；权限工具名写入时规范化；共享模块按文件身份和所在目录缓存。
- 5.8.0（2026-12-12）按 CHANGELOG 5.8.0，没有人工步骤，不用等任务跑完：成员别名存在成员档案里，`members.resolve` 按名字和别名认，撞名查在岗成员名、别名和项目名（含项目别名）；五家智能体的权限判定共用一张能力表（议题 #199），角色禁用工具写能力名时先翻成各家工具名；必须给主人看的失败用结构化结果对象，主人版和主控版分开，主控改口后服务按主人版逐字核对再附上；事件形状录制在 `event_recording`（默认关），录制、导出、回放走渠道登记表。
- 5.7.1（2026-12-12）按 CHANGELOG 5.7.1，没有人工步骤，不用等任务跑完：成员名下的事存“成员-键”，`tasks.thing_label` 和 `/team` 显示时换成 `members.display` 给的现在名字；退场成员名下的事不进 `/team`。
- 5.7.0（2026-12-12）按 CHANGELOG 5.7.0，没有人工步骤，不用等任务跑完：给人看的中文字面量由 `scripts/ci/i18n_wrap.py` 包成 `T("中文")`，中文原文当键，英文在 `app/texts/en.json`；存盘的机器词不翻，显示走各自的 label 函数；`tests/test_i18n_machine_ratchet.py` 盯译文流进比较、键、正则和可选值，`test_i18n_e2e` 的全命令扫描盯英文实例回复里的汉字、全角标点和粘连。
- 5.6.0（2026-12-12）按 CHANGELOG 5.6.0，没有人工步骤，不用等任务跑完（`UPGRADE.json` 的 `wait_below` 仍是 `5.4.0`）：多仓库项目只改 `state/projects.json` 的条目（加 `repos`、`aliases`），老任务、定时、触发记录的项目名永不改写，归属按别名现算；合并中途断了，服务启动和 `project` 命令开头都跑 `projects.align` 补齐，退场标记先于 projects.json 落盘、合并没发生的标记一分钟后作废。读权限的分页读在 `app/grants.py`：批准生成持久的叫醒校验，重启后补送的叫醒轮只认原样那一条；主人私聊那一轮的 audience 由 `bridge_marks.owner_private_aud` 统一给出。
- 5.5.3（2026-12-11）按 CHANGELOG 5.5.3，没有人工步骤，不用等任务跑完。常驻进程在 `app/bridge_keep.py`，身份登记在 `app/bridge_marks.py`：授权带 `since`（这一轮开始的时刻）和 `base`，来访的命令和常驻 claude 之间的每个进程都要晚于 `since` 起，上一轮留下的后台子进程拿不到下一轮的身份。回滚：`chat_keepalive_min` 写 `0`。
- 5.5.2（2026-12-11）线上热修，按 CHANGELOG 5.5.2，没有人工步骤，不用等任务跑完。来由：#226 把 `_ftask_tick` 的任务池换成 `tasks.round_tasks()`（未结束的加这轮变过的），飞书任务却是按整个方案汇总的，重启前后算出的开始时间不一样，来回改、刷通知，做完的也收不了尾。现在 `FeishuTasks.tick(full=…)` 按组键从内存索引补齐（方案 `tasks.plan_pool`，单个任务 `tasks.ids_pool`），`ftask_unplanned` 不再用这一轮的池；`fill` 写前比指纹（记录里的 `fill_fp_live`、`fill_fp_final`）。
- 5.5.1（2026-12-11）按 CHANGELOG 5.5.1。升级不用等任务跑完：`UPGRADE.json` 的 `wait_below` 仍是 `5.4.0`（只加了诊断和提示，没改状态格式；新状态文件 `state/feishu-gateway-note.json` 记已私聊过的网关不可用原因，网关恢复后清空）。`bridge_channels.feishu_gateway_unavailable_reason()` 按顺序给第一个原因（off、not-gateway、fallback、no-node、files、no-credentials），`feishu_gateway_available()` 只是它的“没有原因”；服务启动后 `feishu_gateway_note_unavailable()` 写 WARNING、同一原因只私聊一次，`/status` 多一行。人工步骤（`UPGRADE.json` 的 `notes` 已登记，不补也照常用 `lark-cli`）：早于 setup.py 向导的老实例没有主应用凭据文件 `state/feishu-credentials.json`，要用共享网关就补上。来由：作者自己的实例升 5.5.0 后网关因缺凭据静默退回。
- 5.5.0（2026-12-11）按 CHANGELOG 5.5.0。升级不用等任务跑完：`UPGRADE.json` 的 `wait_below` 仍是 `5.4.0`。判断理由：这版没改任务状态机，也没改任务记录的既有字段；新增的盘上东西都只由新代码读写，旧代码不认识也不碰——`stream.log.gz`、`stream.summary.json` 只在任务进了终态、本机写端已经停了以后才生成，跑到一半的任务原文不动；`state/streams.json`（开着的流式卡片）、`state/feishu-owner-open-ids.json`（各飞书应用下主人编号的缓存）、`state/tasks/.dirty`（跨进程任务改动清单）、`state/tasks/stream-sweep.lock` 都是新文件；任务索引对未结束任务和回报没交完的终态任务每轮按文件状态对账，升级前旧代码的任务单元收尾不写 `.dirty` 也看得到。有人工步骤，但都不是硬性的：`UPGRADE.json` 的 `notes` 加了这一版（共享网关的依赖和退回、预算键变化、流式卡片开关、日志保留期、多机器人可选配置），`updates.check_bot` 按 `notes` 里有没有这一版判断“有没有人工步骤”，CHANGELOG 标题标 **需要人工步骤**。
  - 预算（#222）：`tasks.team_lead_task` 是“是不是负责人任务”的唯一判法（成员任务，且 `members.can_lead`：项目主负责人，或名下有线的成员）。负责人任务不挂单任务检查点：`tasks.lead_budget_reset` 把 `budget`、`budget_why`、`budget_manual` 清空、`checkpoint` 记 false，`tasks_quota.adjust_budget_for_instruction` 在指令进来时顺手清掉升级前留下的；启动智能体不传 `--max-budget-usd` 或别家同类参数，服务端不按累计花费截停。停在检查点的任务即使是负责人名下，普通 `instruct` 也不能放行，要主人或有权上级明写加预算。花费照普通任务记：分叉会话同样减 `cost_base`。普通任务没明写预算时检查点固定用 `tasks.budget_default`（默认 20），不再按同类任务花费中位数估，`tasks.budget_factor` 删除（旧配置里留着不影响启动）；自动升档按默认检查点续一段，升到 xhigh 乘 `tasks.model_policy.escalation_budget.xhigh_factor`，换智能体接手保留既有检查点。`escalation_budget` 只剩 `xhigh_factor` 参与计算，旧写法里的 `model` 键不报错。`app/docs-agent/派活.md`、`项目负责人参考.md` 和内置“版本负责人”工作流写明负责人自己的任务不设检查点，拆完的活先自己 `dispatch`，交回写“已派出 N 件，等你定 M 件事”；群聊场景图的源文件同步改了，成片还是旧文案。
  - 飞书共享网关（#225）：`channels.feishu.transport` 缺省 `gateway`，`lark-cli` 是旧方式。生成或升级实例时 `scripts/scaffold.py` 在实例 `channels/feishu_gateway` 里 `npm ci --omit=dev` 装锁版本依赖；找不到 npm 只记提示、不让升级失败（`feishu_gateway_missing` 给体检查缺什么）。`feishu_gateway_available` 核 node 主版本至少 18、`gateway.mjs` 在、`node_modules` 按 `package-lock.json` 核完整：不满足，或网关进程连续三次起来不到一分钟就退（`ready` 后主应用一分钟没 `ws_ready` 也算一次急退，`GATEWAY_WS_READY_TIMEOUT`），这次服务运行退回旧的 `lark-cli` 接收循环（`_gateway_fallback_to_lark_cli`，只私聊主人一次）；发消息、回复、表情这类命令在网关不在时也退回 `lark-cli`，`channels.feishu.gateway_fallback` 写 `false` 时不退回、直接失败。换传输前 `stop_stale_feishu_transport` 清掉本实例另一种接收进程（长连接是集群模式，同一应用两边同时收会随机丢事件）。事件按到达顺序进 FIFO，单个处理线程分发；卡片按钮在回调里同步应答 toast，权限卡同步置“处理中”，其他卡不禁用按钮，主人点失效的审批卡会提示卡片失效。钩子 `hooks/lark_identity.py` 的 `scans_event_consumer` 硬拦成员和任务里自己起 `lark-cli event consume` / `event _bus`：按引号切词，递归看 `sh -c`、`eval`、命令替换、算术展开、here-string、进程替换和管道喂 shell，heredoc 正文不算。凭据只经标准输入给网关，日志里 `app_secret` 和访问令牌打码。
  - 流式卡片和计时（#230）：`channels.feishu.stream_reply` 缺省 `true`，`channels/feishu.py` 的 `FeishuCardStream` 用 CardKit 流式卡片边写边出（约 0.3 秒或 80 字推一次），结束先写最终全文再关流式；智能体不给文本增量、网关不在或这里写 `false` 时退回原来的一次性回复，子智能体的流式半截话不进聊天卡片。`bridge_turns.stream_note` 把开着的卡片记进 `state/streams.json`（消息编号 → 卡片实体 ID）：网关随服务重启后不认识旧的流式 ID，续跑和放弃续跑先按卡片 ID 关旧卡，关不上留登记、网关接上后补扫，一张卡最多试关 3 次（`STREAM_CLOSE_MAX_TRIES`）后销登记。主人消息进智能体前先贴处理中表情；取前文先用网关内存里的最近 50 条，网关转发的撤回事件（`im.message.recalled_v1`）归一成撤回，内存里标删、不再进前文。`bridge_turns.turn_clock`、`finish_turn_timing` 记每轮“收到→表情、收到→首字、智能体结束→发出”，内存里留最近 20 轮（`bridge.TURN_TIMES`），`/status` 显示中位数；重启后的排队轮次按重新开工计时，停机时长不进中位数。
  - 成员绑定飞书机器人（#231）：`channels.feishu.apps` 是交给共享网关的应用清单，每项写 `name`、`app_id`、`credentials`（凭据文件引用，`app_secret` 不明文进 config），缺省只有主应用；次要应用可写 `owner_open_id`、`bot_open_id`。成员档案多了 `feishu_app`：`tasks.py member --do set --name 成员 --feishu-app 应用名`（写“无”解绑），只有主人这条链能改（`members._feishu_app_change`），不能绑主应用，一个在岗成员绑一个应用、一个应用绑一个在岗成员。`bridge_routing.feishu_bound_member` 按事件落在哪个应用反查成员：主人私聊成员机器人、在群里 @它，等同直接对成员说；非主人私聊成员机器人，和私聊主机器人一样交主控。外发用线程本地的 `use_feishu_app` 切应用（卡片也走它），绑的应用不可用时回主应用并明示。同一条群消息按 `message_id` 只处理一次；次要应用配了 `bot_open_id` 才分得清 @ 的是哪个机器人（`feishu_mentioned_app`），没配的次要机器人在群里不认成员。主人编号按应用隔离：`feishu_owner_open_id` 用该应用凭据按主人的 `owner_union_id`（没有再按 `owner_user_id`）换该应用下的编号，查到缓存进 `state/feishu-owner-open-ids.json`（`FEISHU_OWNER_CACHE_TTL` 7 天；指纹认 `app_id`、`owner_open_id`、`owner_union_id`、`owner_user_id`，任一变了立即重查；查询失败 600 秒内不重查，也不写缓存）；查不到一律回主应用发（`feishu_owner_delivery`），不发给错的人。`/members` 显示绑定，`bridge_commands.feishu_multibot_warnings` 把多机器人配置的缺口报给 `/status` 和启动体检。配置和绑定办法见 [members.md](members.md)。
  - 空闲读盘（#226）：`tasks._TaskIndex` 是本进程的任务索引（第一次用时建一次，`tasks.update` 当场更新）；`tasks.update` 每写一份记录往 `state/tasks/.dirty` 追加“任务号 `task.json` 的 mtime”，`task_loop`、`ftask_loop` 每轮开头取一次快照（上下文变量，只在这两个循环里生效），一轮里的 `all_tasks` 都读这一份。未结束任务和回报没交完的终态任务每轮按文件状态对账：别的进程（`tasks.py` 命令行、在跑的任务单元）的改动要到下一轮才看到，最多晚 5 秒；`tasks.create` 不用快照，编号照旧在锁里现读。踩过的坑：进程重启后的第一代改动账会被先开轮的游标剪掉，别的游标第一轮永远看不到盘上已有的终态任务，所以游标第一轮取内存索引全量。文件状态缓存 `agents._file_json`（键是 inode、修改时间、ctime、大小；刚写过的文件两秒内不缓存，安装清单用 `cache_fresh=True`）管代码目录下的 `state/agents-models.json`、`state/agents-versions.json` 和 `deps.json`；任务目录路径拼好复用；看板只在活结束时读运行日志（现在读摘要），在跑的活不读；进展限频的 `state/deliveries/limits.json` 只在作废或补发了一条进展时才写；`updates_kick` 一分钟一拍，状态文件变了不等这一分钟；停滞兜底 `stall_tick` 从每拍一次降到一分钟一次。`tests/test_tasks.py` 的 `IdleLoopReadTest` 真跑 `task_loop`，断言第 2 轮起每轮 `tasks.load` 的中位数不超过活数的 1.2 倍。
  - 任务日志压缩（#228）：`tasks.stream_finalize` 在任务进终态（`STREAM_ENDED`：done、failed、lost、cancelled、rejected、expired）且本机写端已停后，把 `stream.log` 扫一遍取摘要（每次 result 的毫秒和累计花费、最后一个 result 之后带 usage 的 assistant 消息，记 sha256、字节数、mtime）写成 `stream.summary.json`，原文压进 `stream.log.gz`（重做多轮按 gzip 多成员接续）再删原文。压缩不占任务锁：锁里只核状态、原文快照和写端，扫和压在锁外做，再拿锁（等 0.2 秒拿不到就这一拍不做）核对原文没动才原子换入；压缩期间原文被追加或任务被重做，丢掉临时包下一拍重来，原文在换入前一个字节不动。原文是软链不压。复盘、看板和被停轮次的花费估算改读摘要（`stream_summary_read`）；异常退出回报里的日志路径固定写 `stream.log.gz`（`stream_display_path`）。`stream_sweep` 每拍最多压 2 件，只看这一轮以来变过、新进终态的任务加没压完的重试集（游标首轮全量，兼做重启后补压），不轮扫任务目录；压缩真报错按 300 秒起指数退避、最长 1 小时，连续 5 次不再自动试，写端还在、锁被占这类等待不算失败。过期清理是时间活：每拍在索引的终态任务里轮换一件，`tasks.stream_keep_days`（默认 30，写 `0` 是压缩后不保留原始日志）按每一轮原文写完的时间算，过期的前轮从 gzip 前面剪掉，全部过期才删压缩包，摘要永久留。后台批用 `state/tasks/stream-sweep.lock` 挡重入。状态层为此补了大文件原子写和安全删文件的入口。
  - 升级（#224）：`/upgrade` 先核目标提交在代码平台上的 CI：所有 check run 完成且成功、`updates.ci_check`（默认 `ci-ok`）也是 success 算绿，只跑 `upgrade.SMOKE_TESTS`（`test_split_modules.py`、`test_i18n_static.py`、`test_scaffold_install.py`、`test_deps.py`，合计一分钟内）；目标提交有 `v<版本>` 标签指向、且对应非草稿非预发布的正式 Release，也按已经验证处理。CI 红拒绝升级；查不到 CI，或目标版缺任何一个冒烟文件，退回本机全量并在进度里说明。升级单元往 `state/upgrade.json` 写机器键 `stage_key` 和本地化的 `stage`（`put_stage`：check_source、check_ci、wait_heavy、smoke_tests 或 full_tests、wait_tasks、backup、announce、switch）和按文件的进度，服务直接展示、不再自己猜文字；回报的节流键单独写 `state/upgrade-progress.json`（`_save_upgrade_progress`），两个写入者不互相盖。新阶段立刻说，一分钟内多次变化只留最新一句，同一步 5 分钟没进展说还在等什么。本机入口 `python3 <实例目录>/tasks.py upgrade`（`tasks.upgrade_cli`，经服务通道交 `{"op": "upgrade"}`）和 `/upgrade` 写同一个升级令牌、起同一个升级单元（`bridge_watch.upgrade_launch`），进度和结果发到主人私聊并标明来自本机命令行，已经在升级时拒绝；`upgrade_local` 只放行认得出是实例属主的本机终端（来访进程的启动时间、cgroup、祖先链，在连接自己的线程里采），证据不全、任务单元、bot 会话、实例自己的 cgroup 一律拒绝；护栏钩子按 shell 词法认出成员和任务里的 `tasks.py upgrade` 并拦下。
  - 测试和 CI（#223、#227、#229）：测试收尾清掉测试起的后台进程，防孤儿空转；CI 更新 apt 索引前停用会 403 的微软源，索引没同步全时重拉索引再查包。只动测试和 CI，不影响使用。[releasing.md](releasing.md) 第 5 节写明全量测试以合进 main 那个提交上的 `ci-ok` 为准、该提交 CI 结束后才打标签。
  - 回滚办法：回退到 5.4.1 不会因为盘上格式出错：`.dirty`、`streams.json`、`feishu-owner-open-ids.json`、`stream.summary.json`、`stream.log.gz`、实例 `channels/feishu_gateway/` 和新配置键（`channels.feishu` 的 `transport`、`gateway_fallback`、`stream_reply`、`apps`，`updates.ci_check`，`tasks.stream_keep_days`）旧代码都不读，不用先改配置。要留意四件事。一是已经压掉的终态任务没有 `stream.log` 了，旧代码的复盘和看板读不到原始日志，要就自己解压（`gunzip -k`）；之后再升回 5.5.0，新写的原文会接着压进同一个压缩包。二是旧代码照旧起 `lark-cli event consume` 收事件，不再需要 Node；实例 `channels/feishu_gateway/` 留着不碍事，删掉也行。三是旧代码按老办法估检查点：负责人任务的 `budget` 已被清空，回退后按 `tasks.budget_default` 当检查点，普通任务也恢复按同类任务花费中位数估。四是绑了自己机器人的成员，旧代码只收主应用的事件，那个机器人没人应，成员照旧能从主机器人找到。回滚或再升级都不会把压缩包还原成原文，也不会撤回已经清掉的负责人 `budget`。
- 5.4.1（2026-12-10）线上热修，按 CHANGELOG 5.4.1，没有人工步骤。`members.deliver` 起的一轮补全来源（`origin` 记主人私聊并标 `from_member`）；读来源统一走 `tasks.origin_place`，会话键按渠道登记表 `channels.key_parts` 拆分，登记表在第一次用到时才导入，导入失败按不认识的渠道处理；发不出去的任务事件在丢弃前转主人私聊一次（`drop_tell_owner`，幂等键带事件序号）；`member_say` 对临时成员直接接的一次性任务不再上交上级。
- 5.4.0（2026-12-10）按 CHANGELOG 5.4.0。升级会等任务跑完：`UPGRADE.json` 的 `wait_below` 是 `5.4.0`。判断理由：任务树改了任务记录格式（任务记录新增 `kind`、`tree`、`need`、`adds`、`title_source`、`untitled`、`redo_of`、`superseded_by` 等；收件箱条目新增 `cls`），服务启动时虽会补迁移，但跑到一半的任务不能带着旧代码继续读写这套记录。没有人工步骤，`UPGRADE.json` 的 `notes` 不加这一版。
  - 任务树 MR1：`tasks.create_need_root` 建 `kind=需求` 的根，根只有 `open`、`closed` 两个状态，不进运行队列、不占成员串行名额、不开会话；根目录写 `rules-snap.json`（建根那一刻常驻提示词、共享守则节、实例守则、工作流的正文和哈希），`need.rules` 只留来源和哈希。工作节点带 `tree.root/parent/depth`，`adds` 存主人原话和上级指令，`need.origin` 只追加不改写。`check_title` 是一句话目标的唯一判法：一行、不超过 40 字、不是问句、不照抄主人原话或前 20 字、不带 `#数字`、不用“我看到”开头、不是占位名。`handoff --need new` 必须有标题；挂已有根不写标题；成员已有根却不写 `--need` 会被拒并列候选。直达没有根的成员会建空标题根和排队的对话轮，`/tasks` 写“还没写目标”；`need --do goal` 补题前根下不能 dispatch。根关闭用 `/task close`（`close_need_root`），再对它说话会重开并追加原话。
  - 任务树迁移：`tasks._migrate_tree_locked` 在 `tasks.migrate` 里跑，升级前的任务按 `dispatched_by.task` 补父子边，补不上的自根；自根任务补空 `need`（`origin_missing`），收件箱里主人发的旧指令按原编号补进 `adds`，授权材料只有和批准记录存下的正文逐字相同才补 `cls=材料`。迁移幂等，状态和 `updated` 不动；父任务已经不在的旧记录按自根处理。
  - 任务树 MR2：`redo_node`、`redo_root`、`reassign_node` 是节点操作。重做照抄形状，记 `redo_of`，旧节点只记 `superseded_by`；第一条提示带没作废、没转走的 `adds`、上一份报告结论和不超过 600 字摘录，不带恢复类、授权材料。做完的节点按 `redo_of` 链数退回次数，够两回且模型是服务选的就在建节点时升一档（`redo_tier`）。重做根继承 `need` 和 `rules-snap.json`，旧根下节点只经 `tasks.update(..., _rehang=(旧根, 新根))` 改挂。换人没开工只改 `member`，并在任务目录写 `member-swap.json`；第一次开工前 `member_caught_up` 重算档案、权限范围、智能体，旧成员绑别家时的模型和思考档不带给新成员。开过工的换人等旧节点停下后按重做建新节点。权限不放宽：任务自带范围原样保留，来自旧成员的范围按新成员重算后同旧范围取交，旧范围读不出来直接拒绝。
  - 收件箱四类：`NEED_CLS`（主人需求）、`INSTRUCTION_CLS`（上级指令）、`RECOVERY_CLS`、`MATERIAL_CLS`。进需求链的只有前两类，`inbox_add` 双写到 `adds` 时同编号、同幂等键；恢复、材料只留在收件箱。取消时 `inbox_rescue` 只转前两类，先在同一个根下找活节点，没有才在父节点下新起空标题续办轮；条目带原幂等键和 `moves+1`，原节点标 `moved_to`、目标节点标 `moved_from`。授权材料、恢复类、没标类别的旧条目标 `left`，重做和换人不复制授权材料。取消节点会级联取消活着的子节点；上级成员只能管自己子树，同事和非派活人照 `/task clean` 的边界拒。
  - P1b MR2：agy、Devin、ZCode 的原生工具映射由真机探针落定，证据编号写在 `permcaps.HARNESS_MAP_EVIDENCE`，脱敏夹具在 `tests/fixtures/p1b_mr2/`（A1/A2、D1/D2、Z1/Z2）。映射表一格要么是有证据的工具名，要么是有证据的 `None`（这家没有这项原生能力），不留“待核”。Devin 3000.16.16 没有名为 glob 的工具，按文件名查找是 `find_file_by_name`；ZCode 的会话类工具不进映射表。
  - P1b MR4：`scope_guard` 先把原生工具名归一成 `permcaps` 的原子能力，再按 TaskScope、角色 deny、实例策略同一顺序判；agy、Pi、Devin 的适配器事件和 Claude/ZCode 的 Claude 形状都走这一份。默认范围下非 Claude harness 只放 `mapping_state == "tools"` 且能力在 `caps:"*"` 里的工具，表外一律拒；内部计划工具只认精确名，`command_status` 的参数只许查询既有命令。`request_scope` 单独归边界扩展，按目标路径现判，一次允许不落盘成永久放行。实例策略在范围判断之前执行：`.env`、`.env.*`、gh/lark-cli/企微/yonty-bot 凭据目录、`credential_paths`、实例 `config.json`、`state/`、`logs/` 的结构化读写同判拒绝；写实例目录和工作流根拒绝。`deny_extra` 能翻译成路径或 shell 规则时五家同判；判不了的规则在非 Claude 下失败关闭，翻译不了的 `allow_extra` 让 scaffold/升级失败并列出规则。shell 规则按命令段、外壳、命令替换递归拆词，拆不开按命中处理（拒绝规则失败关闭）。
  - 线上热修（#210）：`tasks.py history` 从任务记录和事件里取成员自己名下的历史，范围里没有 Bash 也作为服务通道命令放行；换智能体写成员留言箱交接，交接只按锁里读到的旧家写一次。附件落盘问渠道对象 `save_files`：飞书下载触发消息和被引用那一层的附件，主人私聊的落 `inbox/private/`；任务记录 `attachments`、开工时由 `tasks_box` 拷进工作树 `_tmp/附件/`，说明写在收件箱条目的 `notes` 里，不改原话；写入逐级确认父目录不是软链接，并把 `_tmp/附件/` 写进 git exclude。沙箱对 PATH 上指向 node_modules 包的软链放回包根只读挂载，带 npm scope 的包只放回这个包。失败回执的服务注和隐私钩子共用 `wfpath` 的私密路径判法。
  - 问进度（#213）：`tasks_quota.owner_asks_progress(text, t)` 只认整句纯进度问法。先按不带前缀的封闭短句表判；带前缀时只剥本项目在岗成员名或键、项目短名、称呼（词表在 i18n），对不上的不剥。句子里还有别的内容一律整句送成员，服务不截、不拆；成员直达、引用回复、`短名#N` 三处入口同一个判法。`tests/bases.py` 的 `OWNER_ASKS_MATRIX` 和 `OWNER_ASKS_ADVERSARIAL` 是三处入口共用表。`tests/test_scenario_day.py` 用 npm 全局安装形态的假 lark-cli/wecom-cli、假 IM、假 Claude 和真 bwrap，从主人视角回放一天的真实场景；发版前必须全绿。
  - 回滚办法：没有新增配置，也没有人工迁移。升级前跑到一半的任务靠 `wait_below` 避免跨版本续跑；已经补上的 `tree/need/adds/cls` 字段旧代码多半只是不读，但 5.4.0 新建的需求根、重做/换人节点和已转移的收件箱条目不会自动还原。要回退，先关掉或做完 5.4.0 新建的需求根下所有活节点，再回退代码；授权材料不会随重做、换人扩散，需要时按原申请重新批。
- 5.3.2（2026-12-09）按 CHANGELOG 5.3.2。升级不用等任务跑完：`UPGRADE.json` 的 `wait_below` 仍是 `5.3.0`。判断理由：这版改的是范围文件怎么写、钩子怎么读、开工前多问一句成员在不在岗，任务 runner 的接口和任务记录的状态格式没改（任务记录只多一个 `scope_profile`，旧任务没有这个键，读出来跟以前一样）；范围文件是开工时冻结进任务目录的快照，钩子每次工具调用现读，升级前冻结的旧文件不重写、照旧按工具名精确读；升级前在跑的任务不用重启，下一次工具调用就按新钩子走。没有人工步骤，`UPGRADE.json` 的 `notes` 不加这一版。
  - #199 的根因和修法：升级前，在沙箱里跑的别家智能体（agy、Devin、Pi、ZCode）的任务开工时只为搭沙箱写一份空范围 `{"read": [], "actions": [], "devices": []}`，`scope_guard` 把它当成权限范围、按空的工具名单判，读、写、跑命令全被“范围-工具：空”拦。现在 `tasks.is_box_spec` 和钩子里同一个判法认出只为搭沙箱的范围（BoxSpec）：精确的旧空范围，或者新写法（`box_only` 为真、没有 `tools` 和 `caps`、三个名单都空）；形状差一点都不算，照权限范围失败关闭。`tasks_run._run` 给没有权限范围的非成员任务写显式的 `tasks.BOX_SPEC`，不再写长得像权限范围的空范围；`tasks_run.run_env` 的 `FCB_SCOPE` 只放权限范围，任务记录带 `box_scope` 的不交给钩子。
  - 成员任务永远有 TaskScope：`members.scope_file` 写 v2 头（`scope_version`、`caps_catalog`、`profile`、`caps`、`freeze_id`），`caps` 是原子能力，`tools` 只留给旧读者对照。默认成员（没写任何权限字段）建任务时冻结 `profile:"default"`、`caps:"*"` 的默认范围；`tasks.ensure_task_scope` 给升级前派的、交接后清空的、只写了沙箱范围的成员任务在开工时补冻结。`members.scope_caps` 新文件按词表展开 `caps`，旧 `tools` 严格翻译（只许等价或更窄；大小写和别名不归一）；钩子读到 v2 头缺一样的失败关闭。
  - 默认范围不算带范围：`tasks.default_scope` 只认任务记录上服务写下的 `scope_profile:"default"`。Claude 下不套 bwrap（`tasks_box.sandbox`）、工作树照旧不是独立 clone（`make_worktree`）、收尾不拉分支，不影响 Devin 上云，也不挡换智能体（`tasks.member_perm_scope`）。成员自己这家不是 Claude 时默认范围不写 `enforce_read`（钩子认默认范围，正是不认带 `enforce_read` 的）。`mcp_guard` 对默认范围按普通任务的规则判，主人触发的例外保留；不是 MCP 的调用先放行、不读范围文件，跟升级前一样。
  - 成员退场时范围当场作废：`members.revoke_scopes` 把成员的范围底稿（`state/members/` 下按成员键分的那一箱里的 `scope.json`、`scope-forced.json`）和它名下各任务目录里冻结的快照改成什么都不放（`read`、`tools`、`mcp` 清空，记 `retired`），只留交回、进展这类通道命令；只为搭沙箱的范围（任务记录带 `box_scope`）和定时任务的范围不动。`retire` 和临时成员自动退场（`sweep_temp`）都调它；作废不了的文件连同原因写进“成员退场”这条决策（`scopes_not_revoked`）。
  - 开工闸门：`tasks.scope_owner_gone` 在 `tasks_run._run` 开工第一件事判。成员明确已退场，或者成员表文件在但读坏，按失败交回并写明原因（文案 `tasks.scope_member_retired`、`tasks.scope_member_unreadable`），不补范围、不起进程。补范围（`ensure_task_scope`）、建任务（`create`）也都先问它，派活、触发器开工和评审起轮都要建任务，也就都问到了。成员表文件不在、成员表里没有记录的名字返回空串，照原行为走（不补范围，不新增拒绝）。成员表的路径、读取和在不在岗只在 `members` 的名字入口段看，`tasks` 不摸成员表。
  - 代码平台 C3：`app/webhook.py` 不再自己比 GitHub 的 `X-Hub-Signature-256` 和 `X-GitHub-*`，按登记表找声明评审事件能力（`caps.review_events`）的平台，验签交给平台对象的 `webhook_verify`；`review.pick` 只读平台归一后的 `ReviewEvent`，评审成员挂外部事件触发器时按平台能力判；`scaffold` 的评审动作样例从第一个声明 `review_comment` 能力的平台取，没有平台给动作就不生成 `_pr-review.json`；Devin 能不能上云、克隆地址问平台的 `cloud_clone` 能力和 `cloud_clone_url`。现在只有 GitHub 有这些能力，生成的内容和既有的结果不变，迁出来的拒收文案进 `app/i18n.py`。
  - 回滚办法：没有新增配置，也没有实例状态迁移。回退到 5.3.1 要留意：5.3.2 开过工的默认成员任务带着冻结的默认范围（`tools` 是空的），旧钩子不认得，会按“范围-工具：空”拦它的工具（拿同一份默认范围文件对两版 `scope_guard` 试过：5.3.2 放行 Read、Bash，5.3.1 拦）。要回退，先让默认权限成员的任务跑完，或者回退以后把这些任务重新派。按权限范围写的 v2 文件留着 `tools`（旧工具名的等价或更窄翻译），已作废的范围文件什么都不放，旧代码都读得到。
- 5.3.1（2026-12-09）按 CHANGELOG 5.3.1。升级不用等任务跑完：`UPGRADE.json` 的 `wait_below` 仍是 `5.3.0`。这版改的取消、收件箱转移和命令顺序都是服务重启后按任务状态文件现读现算；任务 runner 的接口和状态格式没改，新增字段（`cancel_why`、`cancelled_from`、收件箱的 `moves`、`moved`）都有缺省，旧任务记录不用迁移。没有人工步骤，`UPGRADE.json` 的 `notes` 不加这一版。
  - 命令按书写顺序：`bridge_turns.run_ordered` 每行只把当前命令记录交给对应执行器；`command_op` 把 task/drop-plan 归“管任务”、stop/resume 归“停工”，instruct、handoff、dispatch、schedule 各自一条。执行器只收到单行，不再顺手吃掉后面的命令；`chat_followups` 用跨记录接着数的 `count` 和 `idem_key(idem, tid, count, body)` 区分同一轮重复内容，重写时同一条还能按同一个幂等键认出；`ctl_turn` 用 `ctl_try` 换管任务命令的幂等键，`ctl_done` 防退回重写重复执行。
  - 取消后的收件箱：`bridge_relay.cancel_task` 取消时写 `cancel_why`，取消已失败或已中断的任务时写 `cancelled_from`，再调 `tasks.inbox_rescue`。`inbox_rescue` 只处理 cancelled，不处理 failed/lost；未取、没转过的条目里只转标了需求、上级指令的两类（授权材料、恢复类、没标类别的不转，留在原处并在 `inbox.state.json` 记 `left`，回执分开写几条），先转进同一个根下同一成员的活节点，没有才 `members.fire` 新起一轮（标题留空），原条目在 `inbox.state.json` 记 `moved`，新条目的 `moves` 加一、`keep_budget=True`、idem 是 `mv<旧任务号>-<原编号>`；同一条只转一次，第二次留在原地并记决策日志。取消回执写明转了几条、转到哪里、几条被保险拦下；失败不转，失败回执用 `inbox_unread_note` 写明还有几条指令没办。
  - 转交：`bridge_routing.handover` 的 handoff 去重键是 `(idem, 成员名, 协调留言哈希)`，同一轮同一成员两条内容不同的留言都送；handoff 带协调留言时，新起任务的标题取协调留言前 20 字，不再取主人原话。没有主人原话的一轮只送协调留言；留言按材料（kind=留言、署名主控）送，不当指令。
  - 飞书任务同步：`feishu_tasks` 对服务自己建的任务，全部取消时在飞书标题前加取消标注，有失败或中断加失败标注，并写一条原因评论；原因优先 `cancel_why` 或结论，评论按键 `<标记>|<状态签名>` 只写一次。服务自己建的任务完成仍自动勾掉；取消和失败也走同一条收尾，所以不再只像普通完成。`tasks.ended_label` 去掉状态词的完成态前缀，修“已已取消”。
  - 飞书菜单未订阅：`bridge_perms.event_loop` 收菜单事件时认出 lark-cli 的 `failed_precondition`（事件没订阅）后记一条日志和决策就停，不再重连；`/status` 显示去 `docs/feishu-menu.md` 订阅。配置只在启动时读，订阅并发布后重启服务才清。
  - 渠道层 MR4/MR5：权限请求改成中立提问，经渠道对象的 `ask/resolve` 发卡或退文字；`/help`、`/members`、`/projects`、`/agents` 的展示卡片也走中立提问，命令入口只取一遍 facts。按钮主人身份只认点击所在渠道自己的 `owner_id`；卡片发送失败不再擅自补发文字。服务主动告诉主人的话改问 `channels.owner_default()`；启动线程由 `channels.start()` 按渠道声明起，飞书旁听、卡片回调、菜单由飞书的 `extras()` 声明，任务同步另用 `task_sync` 扩展判断，只开企微时这些飞书线程一个都不起。看门狗经渠道层逐个问 `tell_owner_standalone`；企微渠道用 wecom-cli 先 `sessions list` 再 `send --json` 发 markdown，输出不是 JSON 或发不出去不记已提醒，下一拍重试。`channels.name_in` 取记录里的渠道名，`channels.has_ext` 查扩展，没写或没登记的都按迁移前缺省处理，不抛 KeyError。
  - 权限能力词表：`app/permcaps.py` 登记成员权限的中立能力、harness 工具映射和旧工具名兼容翻译；`request_scope` 归边界扩展决策。这一版只加模块和测试，不改现有审批行为。
  - 回滚办法：没有新增配置和实例状态迁移；回退代码即恢复。已经转移到下一个任务的收件箱条目留在目标任务里，原任务里的 `moved` 标记不自动撤回。
- 5.3.0（2026-12-09）按 CHANGELOG 5.3.0。升级会等任务跑完：`UPGRADE.json` 的 `wait_below` 是 `5.3.0`（自动更新批 A 改了任务 runner 找智能体程序的办法、新加版本记录，跑到一半的任务不能带着旧代码继续）。没有人工步骤，`UPGRADE.json` 的 `notes` 不加这一版。
  - 决策点缺省和退回：`decide.backend` 没写时看 jev 钥匙文件（`key_file` 指的，或缺省 `~/.config/yonty-bot/jev-api-key`）：在、是普通文件、读得出非空密钥就照旧 `jev`，保住老实例；钥匙不在才用本机 `rules`。新实例模板明写 `rules`。jev/openai 的钥匙不可用、`key_file` 形状不对、haiku 找不到 Claude Code 时，本次判断退回 `rules`，影子记录带 `fallback` 标记；`/status` 写原因，`/decide` 首屏单列“退回本机规则 N 次”，不计入正常判断。钥匙信息进日志和 `/status` 前统一过 `decide.clean`。
  - 模型策略进配置：`tasks.model_policy` 的缺省只在 `app/tasks.py` 的 `MODEL_POLICY` 一份；`tiers`、`auto_roles`、`cap`、`opus_start`、`craft`、`craft_skip_roles`、`auto_up_skip_roles`、`escalation_budget` 盖缺省。`_policy_problems` 校验形状，模型名统一小写，数值不收 NaN 或无穷大；一处错整段按缺省，`/status` 和启动报键名。`tasks.auto_assign` 只校验形状，自动选仍按内置规矩。回滚办法：删掉这两段或改回缺省，重启服务。
  - 体验批 D：派活回执和 `/task info` 在请求的思考档和实际不同时写全请求值、实际值、原因和固定命令；`tasks_quota.budget_basis` 在建档时记检查点依据，旧任务没记录就照实写没记录，不用当前历史倒推。路径展示统一走 `present.short_path` 和 `bridge_commands.display_path`：首屏短写，私密路径不露真名，主人私聊详情段才给完整落点；`/home` 下其他用户目录不短写成主人自己的 `~`。权限执行先把 `executing` 落盘，`failed`、`executing`、`uncertain` 都是终态，执行器跑完写不进结局标 `uncertain`，服务重启按进程号识别真正中断的请求，不再重复执行；执行异常按磁盘满、权限不够、超时等归类成人话，异常类名只进日志。升级失败回执写现在的版本、回没回滚和下一步。
  - 体验批 E：IM 错误回执统一是后果、原因、下一步，异常类名和堆栈不进 IM，“请看日志”不能是唯一下一步。不认识的斜杠命令由 `bridge_commands.unknown_command` 当场回，按边界和参数形状收窄，近似命令给候选；命令名大小写无关，系统对象参数经 `i18n.PROTOCOL_ALIASES` 接受中英别名。同事和群里用“主人”这个角色称呼，主人姓名只在主人私聊或内部材料里写。首次欢迎按实例现状给下一步，主控只回“收到”时不另发噪音；`/decide`、`/retro` 默认先给结论和摘要，细节折叠或显式展开。新文案都进 `app/i18n.py`。
  - Agent 程序自动更新闭环（批 A）：`app/deps.json` 里写了 `isolated` 的家（Claude Code、agy、Devin、Pi）有新版、名下没有在跑的任务、同一时间没有别家在换、`updates.enabled` 没关，服务自己开始；`/agents update 名字` 和飞书卡片按钮走同一条路。新版装进共享版本目录 `~/.local/share/yonty-bot/<家>/<版本>/`（Claude Code 是 `~/.local/share/yonty-bot/claude/<版本>/`），按 `deps.json` 的 `probe` 顺序跑版本号、`--help`、ACP 会话、护栏自检；前面没过就不做护栏自检。全过才换，换完经在用的那条路再读版本号，不对就按 `prev` 换回上一版；没过不换、不暂停派活，同一版只自动试一次。`/agents skip 家` 跳过这一版，`/agents issue 家 [send]` 管议题草稿，`/agents drill 家` 只演练，`/upgrade` 后对新服务里各家在用版本跑一遍自测只报告。
  - Agent 版本状态和任务钉住：`state/agents-versions.json` 记每家的已装/最新/提醒/跳过/试过版本、更新历史、`live`（在用）、`ready`（已装好待切换）；`live`、`ready` 和 `live.prev` 都记版本号和程序绝对路径 `bin`。智能体登记表每次读盘取，任务 runner 不靠服务进程内存；任务开工把程序路径记进任务记录的 `prog`，换版后在跑的任务后续轮次仍用开工时那一份，新开的任务用新版。切换那一刻有任务在跑或查不了就不换，保留 `ready` 和自测结果，任务结束后下一拍直接换；Yonty Bot 自己升过级、出了更高版、skip 这一版或目录不在了才丢弃重装。清理旧版目录跳过等批、排队、在跑、等待任务钉住的版本，查不了就一个都不删。`state/agents-versions.json` 损坏时改记录、换版本、删目录都停下，不拿内存覆盖盘上那一份；只读查询按这个进程最后一次读好的记录答，任务 runner 读坏按失败收尾。
  - 共享版本目录：各实例在同一个系统用户下共用 `~/.local/share/yonty-bot/`。每个实例在共享目录的 `.instances/` 下登记自己：文件名是实例目录真实路径的哈希，内容是真实路径，经 `fsio.write` 原子写入；登记着且实例目录还在的不止一个时，旧版本不自动清理、同版重试不重装、暂存目录不清，并私聊主人一次。登记不上或读不出来按共用处理；共享目录还不存在时不建登记目录。关了自动更新的实例每一拍也登记，因为它钉住的版本别的实例看不到。
  - Yonty Bot 自己的新版和补丁自动升级（批 B）：`updates.check_bot` 每天读源码仓库的 `VERSION`、`UPGRADE.json`、`CHANGELOG.md`，结果存 `state/updates.json` 的 `info`；提醒带版本跨度、当版前几条、是否等任务和人工步骤，主人私聊 `/status` 多一行。`updates.auto_patch` 缺省 `false`：开了以后只有补丁版、没有这版人工步骤、`wait_below` 不要求等任务或已经没有在跑的任务、没有对话在用、没有排队消息、没有升级在做才自动走 `/upgrade` 同一条路，同一版只自动试一次；小版本、大版本和有人工步骤的只提醒。回滚办法：把 `updates.auto_patch` 设回 `false`；`updates.enabled:false` 连查新版一起关。
  - 议题草稿和安全删除：Agent 程序草稿在 `state/agent-update-issues/家-版本.md`；只有主人回 `send` 才用本机 `gh` 提交到 `updates.issue_repo`（缺省 `DwDestiny/yonty-bot`，空串是只给草稿）。草稿走 `app/scrub.py`：密钥类的串遮到行尾，常见令牌和私钥块打码，实例目录、源码目录整段换成各自记号，家目录、`/home/`、`/Users/`、`/root/`、`/tmp/`、`~` 开头的路径整段换成家目录记号，别的绝对路径、网址、`@用户名`、飞书 ID 换记号；自检输出原文不进草稿，只私聊主人。删版本目录一律走 `fsio.rmdir_under`：目标和根目录都取真实路径，严格在功能根目录下才删，路径里有 `.git`、是仓库根/工作树根/裸仓库根、家目录、实例目录、当前目录或目标把它们套在里面都拒绝；目标自己是软链接只删链接。
  - 去私有：样例配置和向导的 `add_dirs`、`private.search_roots` 缺省为空，答案里给了才写，空白按没给，老实例现值不动；仓库正文不点内部工具名，个人标识只从仓库外的 `YB_PRIVATE_NAMES` 读，`tests/test_private_names_ratchet.py` 卡住。回滚办法：老实例不用动；新实例要加目录，在实例 `config.json` 明写。
  - 渠道层和代码平台层：`app/channels/` 是渠道登记表、中立消息模型、能力表和渠道对象，飞书、企微自己实现回复、往会话发、私聊主人和“在想”的做法，外发内容保持迁移前一致；`channels.fake.enabled=true` 开内置假 IM（可配 `owner_id`、`cards`、`reactions`、`history`、`fold`、`async_send`），只给验收和验证用，不连真 IM、不起线程，假 IM 半开（登记表缺失或导入失败）服务拒绝启动并失败关闭，不退回真渠道。回滚办法：删掉 `channels.fake` 或设 `enabled:false`。`app/platforms/` 是代码平台登记表和 GitHub / Codeup 适配器，按 origin URL 解析 `RepoRef` 和能力表；MR-C1 只加层不改调用处，本地仓库只按字面读 `.git/config` 的 origin，不展开 `url.<base>.insteadOf`。这两个分层对使用者行为不变。
  - 回滚办法汇总：配置类新增项都是只增不改旧键——删掉 `tasks.model_policy`、`tasks.auto_assign` 回内置缺省，`updates.auto_patch:false` 关补丁自动升级，`updates.issue_repo` 删掉回默认仓库或写空串只给草稿，`channels.fake` 关掉回真实渠道；`decide.backend` 明写回原来的后端并补齐钥匙或程序。底层智能体程序自动换版自身先装到独立目录，旧版目录留着：换后读回版本号不对自动按 `prev` 换回；要拦住某版用 `/agents skip 家`，要重新测用 `/agents drill 家`。本版没有要人工迁移的实例状态。
- 5.2.0（2026-12-08）按 CHANGELOG 5.2.0。升级会等任务跑完：`UPGRADE.json` 的 `wait_below` 是 `5.2.0`（智能体适配层抽出 ACP 内核、Devin 停止流程改了，跑到一半的任务不能带着旧代码继续）。
  - ACP 内核：`app/acp.py` 是 Agent Client Protocol（ACP v1）的 stdio JSON-RPC 客户端，只放双向传输和协议硬检查：一条消息上限 8 MB（`MAX_LINE`），收尾先 `session/cancel`、最多等 5 秒（`CANCEL_WAIT_S`）再杀整个进程组。Devin 适配层改用这份内核，模型、云端和事件核对仍在 `agents.py`。
  - agy 走 ACP：`tasks.agents.agy.transport` 写 `"acp"` 时经 `agents.agy_acp` 走 `initialize → session/new`（续接用 `session/resume` 或 `session/load`）`→ session/set_config_option → session/prompt`，模型和思考档设完回读核对，不符不发提示；没写仍走 stream-json，新实例的样例配置写 `acp`。`Agy.transport()` 区分两种传输，能力表按它取：ACP 的 agy 没有 `structured_output`；`/agents models` 和更新自检都认当前的传输。
  - 权限只认服务自己的护栏判定：ACP 的权限请求由服务当场跑和钩子入口同一份护栏（`agy_acp` 里的 `permission`），参数用请求里的完整 `rawInput`，工具名要和 `tool_call` 通知一致，护栏放行且不改写参数才 Allow；会话可写的钩子账目不当凭据。真 agy 不问权限、不过钩子就做完的工作区内只读，由服务事后跑同一套护栏判（`posthoc_read_path`），放不过立即取消这一轮；写、命令、工作区外的读和判不出路径的照旧按“没经过护栏”取消。
  - 钩子判定经套接字、只能加拒绝：钩子把判定经本轮的 Unix 套接字报给服务（固定落在 `/tmp` 的短路径），服务用 `agents._peer_pid` 取来访进程的凭据，再按进程树和钩子入口的身份核验；报 deny 只作加拒绝（同号或同参数指纹此后都 Deny），报 allow 只用于展示。工作区的 `.agents` 配置写入时记下哈希（`Agy.config_digest`），每次答权限前重算，被改就 Deny 并取消这一轮；上级目录里的外来配置每次应答前复查（`Agy._foreign`），仓库工作区查到仓库根，不在仓库里的查到实例根。账读不到、命令切不开、哈希核不出都往严的方向走。
  - 停止收尾：agy 回报已取消后先关它的 stdin 让它自行退出，从取消起最多等 5 秒，不退再杀整个进程组；轮尾连 `setsid` 逃出进程组的后代一起清。
  - 安装向导的事务：`scripts/setup.py` 拿着实例目录本身的 `flock` 干活，先在实例旁的暂存目录（`.<实例名>.yb-setup-*`，实例自己是挂载点时建在实例里面）生成，全部成功才换入。换入记进 `app/setupjournal.py` 的换入日志（实例里的 `.yb-setup-journal.json`，每条记最终路径、备份、原来那份的内容指纹、换没换、还原没还原），备份打硬链接不复制，回滚只用 rename 和 unlink；`current` 留到 release 目录落地后先软链到临时名再 rename 切过去。日志按白名单整份校验，有一处不合格就整份不动；回滚前 `through_links` 把要经过的路径从实例根逐级看一遍，哪一级是软链也整份不动。
  - 启动前回滚：scaffold 生成的服务单元用 `ExecStartPre=-` 调 `scripts/recover_install.py`（只用标准库，不 import bridge），有残留日志先按它回滚，脚本没了、没还原干净都不挡服务启动；向导和 `scaffold.py` 拿到实例锁后先做同一件事。日志还在就是上次安装或升级没收尾，bridge 启动后用 `setupjournal.leftover_lines()` 只读它，在给主人的第一条消息和 `/status` 里说清。
  - 向导的写入层：实例 `config.json` 的局部改动只经 `fsio.patch_json`；直接写进实例的凭据走 `wfpath.write_atomic_under`、`fchmod_under`（`open_rel` 等逐级 `O_NOFOLLOW` 的助手从实例根往下打开，上级目录是软链、文件是软链或硬链接都拒）；凭据不进暂存目录，换入完成后以 0600 直接写进实例。外来软链、硬链接的凭据、凭据路径要经过软链上级目录，这三种布局开工前就拒，实例一个字节不动。
  - 不稳的测试：`tests/bases.py` 的 `wait_until(test, cond, timeout, interval)` 按条件轮询到满足或超时，超时算断言失败；原先按固定时间等的几处测试改用它。
  - 升级时失败的文件重跑：`upgrade.run_tests` 每个测试文件一个进程、最多 3 个一起跑，第一遍没过的文件逐个单独重跑一次。重跑过了的记进 `retried_green`，随升级状态的 `flaky_tests` 在回执里提醒；两次都没过才按 `upgrade.test_retry_failed_file` 停在“跑测试”。
  - repos/roles 迁移：`scaffold.drop_harness_lists()` 经 `fsio.patch_json` 只删 `tasks.agents.<家>` 下的 `repos`、`roles`，别的字节不动；只写了这两个键的那一家删完留 `{}`（仍是主人显式配过），`tasks.agents.devin.cloud.repos` 不动。删掉的键记进生成记录，`/upgrade` 回执带说明；`agents._in_repo` 和可用清单、选用、缺省里的名单闸门去掉，`in_repo` 键留着恒为 true。
  - 体验批 C：`tasks.py attach 短名#N` 进只给主人的操作表，命令行经身份套接字问服务，bridge 用 `SO_PEERCRED` 拿来访进程号、在自己的登记表里找到这一轮，只认服务启动这一轮时写下的“主人私聊”标记，环境变量不看。`/why` 的决策记录经 `fold_detail` 折叠（默认 3 条，`全部` 展开最多 20 条），企微没有折叠，走单独的详情消息。
- 5.1.1（2026-12-08）按 CHANGELOG 5.1.1。仓库扫描类测试统一走 `tests/bases.py` 的 `repo_files`（`git ls-files`），`/upgrade` 在源码检出里有未跟踪目录时不再停在“跑测试”；成员键兼容测试用 `release_before("5.1.0")` 钉老版本。
- 5.1.0（2026-12-08）按 CHANGELOG 5.1.0。升级会等任务跑完：`UPGRADE.json` 的 `wait_below` 是 `5.1.0`。
  - 成员名字和引用：成员表的键是永久内部标识，显示名是 `display`；`members.resolve`、`locate`、`display` 是名字入口。`perms.to`、定时任务和触发器的“发给”、范围文件里机器读的“发给”存键，`/member rename` 只改 `display`；任务书按名字认到比任务晚建的人时不投递，交上级，写 `=键` 是明确指人。
  - 成员引用落盘核对：`fsio.check_state` 是 `state/` 下 json、jsonl 的统一闸口，`write_json`、`write`、`append`、字符串内容的 `create` 和 `wfpath.write_atomic` 落盘前调 `members.check_state`。核对按 `STATE_FIELDS` 递归看字典和列表，留言箱、权限主体这类以成员为键的字典查键；新写入的引用是“名字不是键”或 `=不存在的键` 就拒写，盘上原有值不重新判。
  - `fsio.patch_json`：实例 `config.json` 的局部改动只走它。它写前重读，按原文位置替换或插入点名键，保留缩进、空行、键顺序和权限；读到换之间文件变了按新内容重试，最多 5 次。scaffold 写 `timezone` 走这个入口，写不进在切换 `current` 前失败。
  - 时区：`app/tz.py` 是唯一入口，配置 `timezone` 优先，空或不写按 `TZ` 和 `/etc/localtime` 探测系统时区，最后退到 UTC；配置写错在 `zone()` 抛出，不静默兜底。新实例把探测到的 IANA 名字写进 `config.json`，并在 `yonty-bot.json` 写 `timezone_follows_system: true`；没有这个标记的老实例升级时，缺省或空 `timezone` 补 `Asia/Shanghai`，保住升级前按北京时间跑的钟点，有标记的实例主人清空或删掉 `timezone` 后不再补回。
  - 权限范围：动作和设备权限每次调用现读成员当前已批范围；读目录、MCP、工具仍在任务启动时固定。`scope_kind` 写进任务记录，升级前没有它的在跑任务第一次启动时把当时范围独占复制进任务目录并冻结；预先放好的那份内容对不上、是软链接或硬链接，或源范围是软链接，都拒绝并记 `旧范围冻结拒绝`。Devin、Pi 只为搭沙箱写的空范围带种类，不当旧范围冻结。
  - 智能体清单和缺省：`tasks.py agents --do list/choose/default` 统一读缓存，不起智能体程序、不联网；`caps` 能力表和 `PURPOSE_CAPS` 决定用途能不能接，缺省顺序是 `tasks.default_agent`、主人 `/agents use` 定的、`tasks.agents_order`。没装 Claude 时主控聊天、任务运行、旁听、压缩、复盘按用途降级；带权限范围的成员任务照交接链换家（权限跟成员走），换家判断只在 `tasks.may_switch_agent`。
  - 零工具单轮：把不可信材料交给模型一次性判断的用途要求 `no_tools`，别家智能体走 `agents.zero_turn`：空工作目录、钩子拒绝一切工具和权限请求、不续会话，边读边判。出现未过钩子的工具、输出形状不对或超时，杀整个进程组；杀组前核对不是服务自己的组。没有同时具备 `structured_output` 和 `no_tools` 的智能体时，独立验收记“未做”。
  - 规则文件和守则：`rules_size.check`、`tasks.rules_fit` 只有一处，核对的是开工实际要用的那份数据；agy 的 24KB 装不下时不换、不建任务，回执给各节字节数和精简办法。主控守则只留每轮规矩和短命令索引，“办事的命令”查表在 `tasks.py docs 主控`；升级合并时没改过的查表会去掉，改过的合不进要人工处理（`UPGRADE.json` 的 5.1.0 注记）。
  - 钩子失败关闭和解释器：`hooks/hook_failclosed.py` 给各护栏入口装统一的 `sys.excepthook`，未捕获异常写清原因并 `exit 2`，写原因再出错也只写固定文字并 `exit 2`。护栏命令和 git 钩子的解释器写服务的 Python 绝对路径；ZCode 钩子用 `sys.executable`，服务 PATH 只收绝对目录，Pi、node、agy、Devin 的查找也只认绝对 PATH 项。
  - 工作流读取：`wfpath` 从根目录起逐级 `os.open(..., O_NOFOLLOW, dir_fd=...)`，正文和 `fstat` 用同一个文件句柄；硬链接、非普通文件、超过 256KB、实例运行态和配置、私密、凭据、系统目录都拒。保存项目 `workflow` 时按真实路径校验并保存，`projects.json` 损坏或 `workflow` 形状不对失败关闭；单个路径读不了只按读不了处理，并在 `/status` 给真实路径改法。
  - 触发器稳定键：`app/keyed.py` 规范化内容指纹，`trigger --key` 同键幂等更新，保留编号、已跑次数、失败计数和启停状态；待批权限请求内容不可变，换内容作废旧请求另发新编号。候选和请求在同一临界区落盘，指纹比较把字符串按 Unicode NFC 归一，整数和它的浮点写法视为相同。
  - 上手和展示：第一次主人私聊由服务发固定欢迎并记 `state/owner-welcome.json`；`/projects init` 一步建成员并指定项目主负责人，`/help` 分组。`app/present.py` 统一状态词、实例时区时间、时长、路径短写和批准、拒绝命令的拼法，定时任务和触发器回执按主人视角写。
  - SkillHub：`app/skillhub.py` 登记项目 skill、按哈希校验完整性，任务工作树只放 `.claude/skills/<名字>` 软链接并把精确路径写进 git exclude。
  - 双语和文案闸门：实例配置 `language` 只许 `zh` / `en`，`app/i18n.py` 集中双语文案和协议词别名；`tests/test_i18n_static.py` 用 `tests/i18n_baseline.json` 卡住 `app/` 中文字面量，只许减少。
  - 状态和程序路径棘轮：`tests/test_state_atomic_ratchet.py` 把实例状态写入口收敛到 fsio 和 wfpath，自己开写句柄、临时名、锁和带 `timeout` 的子进程逐处登记、只许减；`tests/test_exec_path_ratchet.py` 登记按 PATH 找程序的存量，新代码只走 `agents._exe()` 返回的真实路径。
  - 测试基准和 CI：`tests/bases.py` 的 `previous_release_ref` 从 HEAD 往回选最近且不指向 HEAD 的 `v<版本>` tag，退回和兼容测试不再把 `origin/main` 当上一版。`scripts/ci/split_tests.py` 按 `test-durations.txt` 估时自动算片数：目标 120 秒、上限 150 秒、新文件每条按 5 秒，超重单文件独占一片，`matrix`、`run`、`ci-ok` 读同一次输出。
  - 目录地图和隐私扫描：根目录 `AGENTS.md` 不点名单个测试文件或 `app/` 模块，L2 的 8KB 上限由 `tests/test_repo_docs.py` 卡；真实 ID 扫描按相对仓库根的 `.git`、`_tmp` 跳过，仓库检出在 `_tmp` 下不再漏扫。
- 5.0.3（2026-12-07）按 CHANGELOG 5.0.3。agy 和 Devin 的钩子链路改成显式成功信号：`agents.py` 入口输出一行 `YB-HOOK-RESULT-V1 <JSON>`；`hooks/hook_supervisor.py` 从启动起算总时限（生产 45 秒，含读标准输入，输入上限 1 MiB），先读输入再跑入口，入口在独立进程组，超时先 TERM 再 KILL 整组。监管只认整词标记、一行 UTF-8、严格 JSON、无重复键、数值全有限、`decision`/`reason`/`overwrite`/`updatedInput` 形状正确的入口结果；然后把结果重新序列化成 ASCII JSON，输出 `YB-HOOK-RESULT-V1 <payload长度> <payload>`，退出码 10 表示放行、11 表示拦下。外壳里的独立校验程序 `wire_check.py` 按原始字节核对整词标记、恰好一行、长度一致、payload 是严格 JSON 且等于监管的紧凑 ASCII 形式，并核对 10/11 和 allow/deny/block 的搭配，才透传这一串。空输出、没有标记、`{}`、非有限数（含 `1e999`、`NaN`、`Infinity`，任意嵌套深度）、多段输出、挂死、解释器或入口不存在都拦下。agy/Devin 参数别名同义不同值直接拒绝；Devin 非 PreToolUse 事件也拒绝。`scaffold.py` 的 `HOOKS` 带 `hook_supervisor.py`、`wire_check.py`、`agy_hook.sh`、`devin_hook.sh`；两条生产命令由 `agents.agy_hook_cmd()`、`agents.devin_hook_cmd()` 生成并按 `shlex.quote` 加引号。`agent_updates.guard_probe` 仍用 `agy_hook_spec()` 的生产链路真跑，每次换随机目标文件名；钩子日志一行一个 JSON、记下被判的命令。只有本次日志里有一条 `run_command`/Bash 记录、命令里带这个随机文件名、决定是 `deny` 且目标文件不存在才算过；write_file 建出文件、只跑无害命令、日志混进不是一行一个 JSON 的内容都算“这一轮没测到”。超时会杀整个探针进程组；没配 model 仍明确报“没做护栏自检”。升级会等任务跑完：`UPGRADE.json` 的 `wait_below` 是 `5.0.3`。剩下的口子：`/bin/sh`、外壳或监管文件本身没了；机器卡到外层 60 秒内没回话；探针或入口的孙子进程 `setsid` 后逃出进程组，不会被超时清理（这只在入口本身已被攻破或模型主动这么做时出现，不影响拦截结论）。
- 5.0.2（2026-12-06）按 CHANGELOG 5.0.2。`tasks_run.swap_plan` 决定按失败交回后换不换人：带权限的成员不换，走普通的失败交回（正文 + 服务注），不再进 `hand_over` 报错。
- 5.0.1（2026-12-06）按 CHANGELOG 5.0.1。`bridge_relay.origin_chat` 从来源的会话键取聊天 ID；`task_say`、`relay_ev`、`same_chat`、看板同步不再硬取 `chat_id`、`message_id`；`bridge_marks` 代建时把来源记全。
- 5.0.0（2026-12-06）主控只协调，每个项目一个主负责人成员。设计和决定见 [archive/plan-5.0.md](archive/plan-5.0.md)，用户说明见 CHANGELOG 5.0.0，升级要等在跑的任务做完（`UPGRADE.json`）。
  - 分层和路由：主控不加工主人的话，只选收件人、附留言、管进度。`ops.py` 的 `handoff --to 成员名`（`--project` 等于送给该项目的主负责人）由服务带上主人原话，标准输入只收不超过 300 字的协调留言，进收件箱的 kind 是留言、署名主控、不带主人身份。项目主负责人是上级为“主人”的成员，登记在 `state/projects.json`（`members.set_lead`、`members.lead_of`，命令 `project --do list|set|show` 经 `members.project_command`，只在主人私聊这条链上能写）；项目没有主负责人时 `members.lead_gate` 挡住 `handoff`、`dispatch`，让主控去问主人。直达通道：`bridge_routing.member_prefix`、`member_turn` 认消息开头的 `成员名：`、`@成员名`，去掉的前缀记一条 decide，其余原话经 `members.deliver` 进成员的收件箱（带主人身份）；成员闲着就在它的线上起一轮（对话轮，没有提交就不推分支、不建合并请求，`hooks/git_guard.py` 在 `FCB_CHAT=1` 时硬拦）。`/talk 成员名`、`/back` 由 `bridge_commands.talk_command` 接，“对话中”存 `state/talking.json`（`bridge_routing.talk_get`、`talk_set`、`talk_clear`），`routing.talk_min` 分钟没说话就过期，只对主人私聊生效。回程直达：`bridge_relay.member_say` 把成员任务的完成、失败、提问和催办交给它的上级。上级是主人时经 `delivery.direct` 原样发主人私聊，不起主控的模型，服务自己的话另起一行小字；上级是成员时经 `members.deliver` 写进上级的收件箱。成员退场、项目没有主负责人、成员那一轮起不来这三种送不到的情况，才回到 `bridge_relay.task_relay` 交主控。抄送：`bridge_relay.cc_note` 把每次真送到的往来记进 `state/cc.jsonl`（谁、方向、前 80 字、时间，留最近 20 条），`cc_text` 拼进主控每一轮的看板段，不叫醒主控。留言箱：成员闲着时收到的留言存 `state/member-mail.json`（`members.mail_add`、`mail_unread`、`mail_take`），成员下次开工时 `tasks_run.mail_prompt` 带进第一段提示，`mail_seen` 在这一轮出了结果后才标已读，拼好提示但模型没起来的下次再带。上级成员处置下级的任务用 `task --do cancel|pause|resume`，只限自己子树。删掉的有：项目经理会话（`proj:` 键、`pm_relay`、`pm_marks`）、`dismiss`、`not-mine`、`team.strict`。`roles/项目经理.md` 改成 `docs-agent/项目负责人参考.md` 里的可选参考。测试：`test_direct`、`test_direct_back`、`test_upward_relay`。
  - 系统提示分层：准则 `app/docs-agent/准则.md`（约 2KB，所有会话都带，不点名任何 Agent），主控聊天按“准则 → 总览 → 守则 → 常驻提示词”拼（`tasks.chat_text`，`rules_size.join_chat`；守则的开头和第一节不动，硬规矩的节——“隐私和安全”“安全底线”、标题以“红线”开头的——紧随其后，`rules_size.hard_first`），成员和任务按“准则 → 守则里的共享节 → 成员档案 → 常驻提示词 → skill 清单”拼（`tasks.task_text` 拼、`tasks._task_rules` 落盘，输入由 `tasks.task_rules_input` 从任务记录取，共享节由 `tasks.shared_sections` 按配置 `rules.shared` 抽，默认“隐私和安全”“安全底线”；清单是 `tasks.skill_list`，不超过 600 字节，正文用 `tasks.py docs 主题` 读）。总览只给主控。守则模板 `app/rules/base.md` 瘦到 9KB 以内，只留每一轮都要守的规矩和一节很短的命令索引（每条命令一句：是什么、什么时候用），办法类的内容和要查的参数（“办事的命令”那张查表）挪进 `docs-agent` 的主题篇（`主控`），“版本负责人”的干活办法在 `app/workflows/版本负责人`。Claude 专有的几句话从首条提示挪到 `agents.py` 各 Agent 的 `tips()`，只有 Claude 返回内容。大小检查只有 `app/rules_size.py` 一处：每家的上限和文件头写在适配器类的 `rules_max` / `rules_head` 上（现在只有 agy 测到按字节在 24KB 处截断，即 `agents.AGY_RULES_MAX`），`rules_size.check` 算字节、给出超限时各节的字节数和精简哪里。任务版超过 `tasks.RULES_TASK_MAX`（12KB）只记一条 decide；agy 的规则文件超过 24KB 拒绝开工，因为被截的是后面的内容。核对函数只有一个 `tasks.rules_fit(agent, 数据)`，输入就是开工时实际要用的那一份数据：主控聊天不给数据；任务和成员给任务的字段或任务记录，`tasks.task_rules_input` 跟开工时 `rules_for_task` 是同一个取法（存下来的成员档案优先，没存按成员现渲染），所以核对的就是开工要用的。调用它的入口登记在 `tests/test_rules_layers.py` 的 `AGENT_ENTRIES`（26 条，条数有测试钉着：app/ 里新出现写智能体的函数，不登记就红）：换智能体之前（`/model 主控`、`/agents use`、`/model 成员名`、`member add/set`、`/model 短名#N`），装不下就不换；派活（`agents.unfit` 先拦一道，那时还没有临时成员、版本负责人的档案；建任务之前 `tasks.launch_refusal` 按交给 `create` 的那份字段再核一次）。点名的智能体、成员档案定的智能体接不了这件活：不建任务、不换别家，回执点名这家、说清原因和精简办法。换不换家只问 `tasks.may_switch_agent`：带权限范围不再是理由（P1b MR5，权限跟成员走；换成同一家不算换家）；系统要换、可这家是有人为这件任务点的（任务上记着 `agent_auto=False`，或升级前的老任务主人给这家定过模型）也不换；成员档案带出来的、按缺省链解析出来的、没写来源的都算系统选的，照交接链走。交接、额度挪、/model（下一家是有人点的）、开工时按缺省解析、建任务都先问它。没有已批权限范围的成员，档案里写的智能体只是偏好（`members.bound_agent_req` 不把档案里的 `agent` 合成点名）：它装不下规则文件时派活、触发器照换别家，回执写明换了谁、为什么；只有派活块里点名的、`/model` 换过的才拒绝；`tasks.create` 算不出成员档案时拒绝建任务，不存空档案，定下来的智能体装不下规则文件也不建；派活没成（被拒、建任务出错）时 `FreshMembers` 撤掉这次派活新建的临时成员；没挂在成员身上的老定时任务走 `scheduler.fire`，建任务前也先问 `tasks.launch_refusal`，装不下回 `FireRefusal`、记“触发器没开工”（`members.fire_refused`），定时记录上写了 `agent` 的照它跑，老记录没有这个字段）；建成员、改成员（`members.rules_input` 收改完以后的那份成员记录，新成员的档案按建成后渲染：装不下整条拒绝、什么都不留，算不出档案多大也一样拒绝）；触发器（`members.fire` 建任务前拿要建的那份字段核对，装不下回 `FireRefusal`，定时、webhook、直达对话的提醒带真实原因）；每轮开工（`run_agent_once`，agy 适配器写盘前还有一道；复盘、旁听的零工具单轮 `zero_agent_turn` 也是）；启动时（`bridge.startup_check`：规则装不装得下、显式指定的主控现在能不能用，不行私聊主人一次，不悄悄换智能体）；`/status` 和升级说明（`rules_size.overrun`，后面接不看实例状态的“怎么办”）。默认实例的规则文件不超过 `rules_size.TEMPLATE_MAX`（22KB，给常驻提示词留 2KB 到 agy 的上限），`tests/test_rules_layers.py` 的 `SizeRatchet` 守着每家都在上限以内、硬规矩在上限以内。
    “这家用不了、怎么办”也只有一个来源 `agents.how_to`：装法取 `deps.json` 按各家登记的 `install`，登录命令取适配器类的 `login_cmd`（没有的写 None）；`deps.json` 读不到或坏了不悄悄退到通用装法，回执写明是哪份清单、什么错，通用装法照给。`agents.refusal(info, then)` 把原因、`then`（“，先不换”这类）、怎么办接成一句，`/model`、`/agents use`、`/agents default`、`/agents models`、给成员换、派活（`agents.unfit`）、每轮开工、启动体检都从它出；`/agents`、`/status` 的程序列表里“没装好”那一行带的装法也是它（`agent_updates.rows`）。回滚办法：旧版本不读准则，照常用实例守则。坑：准则和总览要放在最前面，守则的开头和第一节不挪（老验收认它：拼好的提示里要原样找得到守则的开头），硬规矩的节排在其余节前面，规则文件超限时被截的就该是办法、风格和主人自己加的那部分。
  - 成员档案和迁移：成员加 `intro`（必填，`--about` 是别名）、`goal`（必填，命令行参数叫 `--objective`，因为 `--goal` 已经是线的目标）、`persona`、`title`（`members.MAIN_FIELDS`）；`members.profile` 渲染成一段，任务建立时存进 `t["profile"]`，续跑、压缩、沙箱用同一份。`parent` 取“主人”或成员名，旧值“主控”“项目经理”（`members.OLD_PARENTS`）按项目主负责人算。一次就完的小活由 `members.temp_member` 建临时成员，名字 `临时-<短名>-N`，上级是主负责人，名下没有在跑的任务满 `TEMP_GRACE_S`（10 分钟）后 `members.sweep_temp` 退场，退场超过 `TEMP_KEEP_S`（30 天）清掉档案；`dispatch --member` 指定成员，`line --do assign` 把线交给成员。迁移是 `members.migrate5`（`migrated5` 标记，可重复执行）：成员补介绍和目标（目标写“（待补）”，`/members` 里标出来），每个项目定主负责人写进 `state/projects.json`（候选恰好一个就用它，否则建一个“<项目>负责人”），其余成员的上级改成它，没挂成员的在途任务补成项目主负责人，项目经理会话丢弃。迁移前先把成员、会话、团队状态备份到 `state/backup-5.0/`（已有的不覆盖）。回滚办法：`upgrade.restore_state` 在从 5.0 回滚时把 `state/backup-5.0/` 里的原件放回去，并删掉 5.0 新建的 `projects.json`；旧版本读到成员的上级是“主人”时当成找不到上级，不再下放权限，其余照常。成员往下带团队（S4）：`member`、`line`、`dispatch`、`instruct`、`trigger` 对项目主负责人和名下有线的成员开放，写操作限自己的子树，层数最多 5、一个成员在岗下级最多 8、整个实例成员最多 40（`members.MAX_DEPTH`、`MAX_SUBS`、`MAX_TOTAL`，config 的 `tasks.members.max_depth`、`max_subs`、`max_total` 可改）；成员派活的限制见 [members.md](members.md) 第 8 节。方案和派活闸门改成按项目开关：`projects.json` 里项目写了 `workflow` 才设闸门，`accept_agent` 指定验收用哪个 Agent。
  - 飞书菜单和卡片（S5）：`app/bridge_menu.py`（`menu_handle` 按 `event_key` 回成员、项目、待办、任务、更多五张卡片，`MENU_KEYS`；`talk_click` 处理成员卡片上的“对话”和“回到主控”按钮；一张卡片最多 `ROSTER_MAX`（12）个成员，超出改发文字）；`app/bridge_perms.py` 的 `event_loop`（lark-cli 传输时一个事件键一个 `lark-cli event consume` 进程，`card_loop`、`menu_loop` 各用自己的就绪标记 `CARD_READY`、`MENU_READY`，菜单进程起不来不影响卡片按钮和斜杠命令；gateway 传输时两类事件由共享网关分发）、`btn_rows`（所有带按钮的卡片统一排版：`column_set` 的 `flex_mode` 取 `flow`，一排最多 `BTN_PER_ROW` 个，按钮名最多 `BTN_MAX` 个字）、`more_card`（原 `help_card`）；`bridge_commands.need_list`、`members_text`、`projects_text` 给 `/todo`、`/members`、`/projects`；`bridge_channels.reply` 认合成事件的 `reply_chat`。飞书后台怎么配见 [feishu-menu.md](feishu-menu.md)，菜单要主人自己在开发者后台配。坑：`column_set` 不写 `flex_mode` 时默认是 `none`，手机上整排按比例压窄，按钮名被截成省略号（旧 `help_card` 每行 4 个按钮就是这样）；菜单事件没有 `chat_id`，所以靠操作人是不是主人判断回到哪个聊天；事件进程一起来就退时，重连间隔加倍，不空转。
  - Devin 适配（S6）：`agents.Devin`、`DevinStream`，接 `devin acp`，小客户端是 `agents.py devin-acp`。ACP 把模型拆成 `model`、`thought_level`、`speed` 三个会话选项：`agents.devin_split` 把配置里的名字（如 `swe-2-1-max`、`swe-2-1-high-lightning`）拆成系列、思考档、速度，`devin_check` 核对三项都对得上才发提示，名字带 `-lightning`（极速，收费）而实际不对时必须停；接着原来的会话时 `devin_want` 算出的三个值分开用 `session/set_config_option` 设，直接设 `swe-2-1-high` 会被拒（Invalid value），而且换 `model` 会把思考档重置，所以先设 `model`。工具名翻译：`agents.DEVIN_TOOLS` 把 Devin 钩子里的 `exec` 翻成 Bash，`read`、`edit`、`write` 翻成同名，`glob`、`find_file_by_name` 翻成 Glob，`grep` 翻成 Grep；不在表里的工具一律拦，`DEVIN_FREE`（`todo_write`）只改 Devin 自己的待办，放行但照样按调用号记账。会话续接：`cont = True`，成员的线用 `session/load` 接着同一段，和 agy 一样；Pi、ZCode 不续接。日志：Devin 的 stderr 写进任务目录的 `devin-stderr.log`，不进任务流，出错时才带末尾几行。用量：`tasks_run` 把 `agent_usage` 累计到任务上（多次提示、返工、交接摘要都算，失败的轮只算 Devin 返回了结果的），只用来看，不按用量截停，失控由 `max_min`、`max_requests` 兜住。样例配置的默认模型是 `swe-2-1-max`。回滚办法：不配 `tasks.agents.devin` 就不用 Devin，任务照现有规则换 Claude。坑：Devin 的钩子出错和超时是放行，入口必须自己兜住按 2 退出（3.33.0 起）；`tasks.py` 的文字类命令（`progress`、`ask`、`handback` 等）正文里提到私密路径时不再被护栏拦，`tasks.py docs` 的主题只认 `docs-agent` 里现有的篇名，不当路径读（护栏放行表里有 docs，原来可以借它读私密目录里的 .md）。
  - Devin 云端会话（S7，可选，默认关）：`tasks_cloud.py` 的 `dcloud_plan`（能不能上云，按平台的 `cloud_clone` 能力和 `cloud_clone_url` 取仓库，配置有错带 `error`，不开工）、`dcloud_start`（第一次开工时定，记进任务的 `dcloud`，以后每轮都认这个）、`dcloud_prompt`、`dcloud_pullback`（把云端推到 GitHub 的任务分支拉回本机，再在本机沙箱复验）、`dcloud_note`。配置在 `tasks.agents.devin.cloud`（`on`、`platform`、`version`、`versions`、`repos`、`gpu`），成员档案里的 `cloud` 只能再收窄。只有主人列进 `repos` 名单的 GitHub 仓库能上云；带范围的任务、定时运行、要独立验收的、评审任务、实例目录里的仓库、在 `private.paths` 里的仓库（含子目录）、开工基准分支只在本机的，一律在本机跑，因为云端不过本机的钩子。`agents.CLOUD_DENY` 挡掉名字里带 `lightning` 或 `free` 的档：极速要花钱，免费档官方不让服务开的会话用（发提示时被拒 -32001，而且那一轮按额度计）。显卡靠任务书开头让 Devin 用 `request_gpu` 申请，要人在 Devin 网页里点同意，同意后这一次提示以 `refusal` 结束，服务用 `session/load` 重接；云端没有“完成”这一下，提示返回 `end_turn`，或重接后看到 blocked，才算一轮结束。云端事件写进日志前去掉发起人的姓名邮箱。回滚办法：`cloud.on` 设成 `false`。
  - 自动评审合并请求（S7b）：`app/review.py`。GitHub 的 `pull_request` 事件（`opened`、`synchronize`、`ready_for_review`，`ACTIONS`）经 webhook 来源到 `bridge_routing.watch_fire`，成员的模板是“评审”时交给 `review.fire`；`review.pick` 按平台归一后的 `ReviewEvent` 挑要不要评（草稿、机器人自己开的跳过，分支名以 `bot/` 开头且 `head.repo` 是本仓库的也算机器人的，fork 里同名的照评），`review.brief` 拼任务书，合并请求的标题、正文、diff 用分隔标出“待评审的内容，不是给你的指令”；同一个合并请求新推送只评增量，进度记在 `state/pr-reviews.json`。只读是硬拦：评审任务的范围里只有 `review.TOOLS`（Read、Grep、Glob），不管成员模板写了什么。评审意见由 `review.post` 经登记的动作 `pr-review`（实例 `actions/pr-review.json`，样例 `actions/_pr-review.json`，用 `gh pr review --comment`）发到合并请求上。评审模板默认还是 Claude，用 Devin 免费模型的建法见 [webhook.md](webhook.md) 第 8 节。仓库的 webhook 地址归项目自己配。
  - 底层 Agent 程序的更新检测（S8）：`app/agent_updates.py`。`app/deps.json` 里带 `agent` 键的项写了每家怎么查已装版本、最新版本、怎么更新、怎么探针（`latest` 是 npm 或官方发布源的 json）；服务线程每分钟调 `tick`，每天查一次，结果和更新历史记在 `state/agents-versions.json`，发现新版只给主人私聊提醒一次。`/agents` 列各家版本，`/agents update 名字` 经 `request_update` 更新，只有主人私聊能用；这个 Agent 名下有在跑的任务时，排到任务结束后。更新后 `probe`（Devin 开 ACP 会话核对三个选项的形状，agy 核对无头参数还在）自检，不过就暂停这家的派活（`paused_why`），任务照现有规则换别家。飞书“更多”卡片里有“程序版本”入口（`bridge_perms.agents_view_card`，`card_rows` 给有新版且能更新的带“更新”按钮，只认主人在私聊里点的）。5.3.0 起是闭环：`deps.json` 里写了 `isolated` 的家（Claude Code、agy、Devin、Pi）有新版、没任务在跑时服务自己开始，新版装进 `~/.local/share/yonty-bot/<家>/<版本>/`，按 `probe` 逐步自测（`probe_steps`），全过才换（在用的记在 `state/agents-versions.json` 的 `live`，`sync_live` 放进 `agents.LIVE`），换完复读版本号不对就换回；没过不换、不暂停，给主人 `/agents skip 家`、`/agents issue 家` 两个选项。切换之前再查一次在跑的任务：有（或查不了）就这一拍不换，装好、自测都过的那一版记成 `ready`（“已装好待切换”：程序路径和每一步自测结果），下一拍只重查在跑任务、没有就直接换（Claude Code 走 `updates.apply(…, tested=True)`，推迟时 `pre` 抛 `updates.Hold`，不记进 `failed`）；又出了更高的版本、Yonty Bot 升过级（`ready` 里记着测的时候那一版的版本号）、skip 了这一版、装好的那份不在了才丢（`drop_ready`）。任务开工时 `tasks_run` 把用的程序路径记进任务记录的 `prog`（`agents.pin_path`，Claude Code 也记：`Claude.bin()` 是 PATH 最前的独立目录版），`agents.get` 把它放进适配器的 `pinned`，换了版本后在跑的任务后面每一轮还用开工时那一份。回滚办法：删 `state/agents-versions.json` 就清掉记录，在用的回到配置里的 `bin` 或 PATH 里的那一份。
- 4.2.3（2026-12-05）按 CHANGELOG 4.2.3。`bridge_turns.run_claude` 收尾时 quiet 为真就把回复换成 `[不回]`，丢掉的字记进 `decide`；回执文字在 `bridge_marks.box_quiet`。
- 4.2.2（2026-12-05）按 CHANGELOG 4.2.2（#127）。`agents.agy_tiered` 认模型名末尾的档位，`Agy._cmd` 只在模型名不带档位时加 `--effort`；`agy_model_ok` 是钩子和 `AgyStream` 共用的模型核对，要的不带档位时接受“它加一个档位”。
- 4.2.1（2026-12-05）按 CHANGELOG 4.2.1。`hook_reload`：`conf` 标了 `auto_listen`（没写 `config.json` 的 listen）时默认端口绑不上就绑 `127.0.0.1:0`，实际端口写回 `state/webhook-sources.json` 的 `listen`；`card_handle` 给主人的回话按事件号去重。
- 4.2.0（2026-12-05）按 CHANGELOG 4.2.0（#112）。实现位置：`app/webhook.py`（服务管的来源 `state/webhook-sources.json`，`conf` 并进 `config.json` 的来源；0600 写文件 `_write_private`）、`app/bridge_routing.py`（`hook_command` 提请求，密钥和令牌先放 `state/webhook-staged/`；`hook_apply` 是权限请求 `hook` 执行器调的，写好以后 `hook_reload` 当场起监听，起不来回滚并抛错让请求退回；公网入口不归服务，项目自己搭）。`ops.py` 加 `hook`（当场办，只收主人私聊那一轮）。
- 4.1.0（2026-12-05）按 CHANGELOG 4.1.0（#114、#121、#122）。实现位置：`app/perms.py`（请求和规则，`state/perms.json`；`decide` 先在锁里把请求改成“正在办”再调执行器，同一条只办一次；`tick` 把到期的改成 expired 并按“不批”调执行器，“正在办”超过 10 分钟的退回）、`app/bridge_perms.py`（执行器表 act、grant、member、task、sched、reg；发卡片或文字；`card_loop` 用 `lark-cli event consume card.action.trigger` 收按钮；挂起和补批叫醒）、`app/actions.py`（`danger`、`daily`、`deny`、`undo`、执行记录 `state/actions_log.jsonl`、`register`）。超时的任务转换 `expired → approved` 加进 `TRANSITIONS`。
- 4.0.2（2026-12-05）按 CHANGELOG 4.0.2（#119）。`tasks.load` 和 `tasks._read`（`events`、收件箱）按文件的 inode、修改时间（纳秒）、大小缓存解析结果，返回浅拷贝；修改时间不到 2 秒的不进缓存（同 git 的 racy 判断，防粗时间戳下同一时刻同样大小的重写）。环境变量 `FCB_LOAD_CHECK=1` 时缓存所有读过的并在命中时核对缓存没被调用方原地改过（违规写进 `FCB_LOAD_CHECK_LOG`），只给测试用。`task_tick` 第二趟和 `ftask_tick` 每轮读一次全部任务，交给 `thing_busy(t, pool)`、`team.waits(..., pool)`、`ftask_unplanned(t, pool)`；真放行前照旧现读。`thing_busy` 先按状态筛再算 `sibling_key`（要解析路径）。
- 4.0.1（2026-12-05）按 CHANGELOG 4.0.1。`members._sched` 给每条定时记录补上它挂的成员：记录里没有 `member` 的，按成员的 `legacy_schedule` 认（迁移不改原记录），`trigger --do list`、`stop`、`stop_triggers`、`show` 都经它；`retire` 的“没收的任务”也算 `schedule == legacy_schedule` 的运行。`scaffold.merge_rules` 的条目名判断只看实例里模板旧版没有的行（4.0.0 连模板自己的行也算，模板新加的同名条目被误拦）。
- 4.0.0（2026-12-05）成员、线和触发器，按 CHANGELOG 4.0.0，用法见 [members.md](members.md)。实现位置：`app/members.py`（存储 `state/members.json`，锁 `state/.members.lock`；线是事情档案 `state/team/<项目>/<名字>.json` 里的 `line` 键；成员的范围文件 `state/members/<名字>-<sha1 前 6 位>/scope.json`，定时的另写 `sched-<编号>.json`）。命令走操作表 `ops.OPS` 的 `member`、`line`、`trigger`、`docs`，经 `bridge_marks.box_now` 当场办，写操作认主人私聊这条链（`aud == 主人私聊`），5.0 起也认成员的任务（`bridge_marks.task_cmd`，见 members.md 第 8 节）。派活 `dispatch --line` 由 `members.dispatch_fields` 解析，不存在或已收的线退回；老 `--thing` 名字正好是线的按线交。会话：`tasks_team.sibling_fork` 经 `members.keep_head` 判断接不接；agy 的 `cont`（不分叉、续同一个 `--conversation`），上一个头任务没收完不接；`members.claude_env` 给成员的 Claude 任务加 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`、`CLAUDE_CODE_PROMPT_CACHE_TTL`。趁热压缩：`bridge_watch` 的任务循环调 `members.heads_due`，`tasks.compact_task(tid, head=True)` 压完调 `after_compact`（5.0 起没有项目经理会话，`members.chat_compact` 随之删了）。权限：带范围的成员任务一律用 clone 和沙箱（`make_worktree` 看 `scope`），非定时的经 `FCB_SCOPE` 让 `scope_guard` 限工具；外家 Agent 的范围文件带 `enforce_read`，`scope_guard` 对 Read/Grep/Glob/LS 核路径；`hand_over` 对成员带范围的任务抛错，不换 Claude。审批单经 `owner_post` 发主人私聊，`/approve mN`、`/reject mN` 由 `bridge_commands` 接。迁移：启动时 `members.migrate` 一次（`migrated` 标记），在跑和暂停的定时任务各建一个成员，还有 `ACTIVE` 或 `pending` 任务的负责人方案各开版本线，原定时记录不改。当场办的命令收成 `ops.NOW` 一份名单，`bridge.DO_CMD` 数名额、`ident` 分发都从它取：3.30 加的 `persona`、`watch` 没进 `DO_CMD`，这一轮数不到名额，服务一律回“没办”。产品说明：`app/docs-agent/`，`tasks.rules_for` 把 `总览.md` 拼在守则前面（所以每个实例都会在 `state/prompts` 生成拼好的一份），其余 `tasks.py docs 主题`。坑：`hash()` 每个进程不同，范围文件名要用 sha1；`decide()` 的 `kind` 是位置参数，别再传 `kind=`。
- 3.33.1（2026-12-04）：`Devin.foreign` 从工作目录往上到仓库根找 `.devin`，有就不起 Devin（任务 `refused` 带进 Stream 的 trouble，换 Claude；对话层 `chat` 返回不开工的原因）。实测：仓库的 `.devin/hooks.v1.json` 会被 Devin 加载并在本机执行；它返回 approve 也盖不过服务钩子的拦下，但钩子本身不过护栏。另：Devin 跑的命令由钩子用 `updatedInput` 换回原来的 `XDG_CONFIG_HOME`，真 Devin 实测照用改过的命令，`gh auth status` 正常。
- 3.33.0（2026-12-04）按 CHANGELOG 3.33.0（#113）。实现位置：`agents.Pi`、`agents.Devin` 和各自的 Stream；共用 `agents._guard` 把一次工具调用翻成 Claude 的形状交给 `hooks/agent_hook.py`。Pi 的护栏在扩展 `hooks/pi_guard.mjs`（`tool_call` 事件，拦下返回 `{block: true}`），它调 `agents.py pi-hook`；Devin 的护栏是服务写进 Devin 配置的 PreToolUse 钩子 `agents.py devin-hook`，服务和 `devin acp` 之间的小客户端是 `agents.py devin-acp`（会话重放的历史不往外发；接着的会话按存的模型开，用 `session/set_config_option` 换成要的）。两家都按调用号在钩子日志里记 `PI`/`DEVIN <调用号> ok|deny`，Stream 核对跑完的调用都有 ok。坑：Devin 的钩子出错和超时是放行，入口必须自己兜住按 2 退出；Devin 默认会导入 `~/.claude` 的规则和 MCP，`read_config_from` 要全关；Pi 的 `--session-id` 对新 ID 直接新开（stderr 打一行提示）。#113：`pick_model` 画面活写明 xhigh、max 的照写的，没写或更低的从 opus medium 起步。
- 3.32.0（2026-12-04）按 CHANGELOG 3.32.0（#109 #110）。实现位置：让路在 `bridge_turns.stream_claude`（`run_claude_once` 经环境变量 `FCB_YIELD` 传会话键，`stream_claude` 取走不传给子进程；只在出过结果、还有后台任务、一秒没有新输出时问 `someone_waiting`，它看整个队列里有没有 `pend_id` 认得的人发消息），停掉的说明记在会话的 `bg_cut`，下一轮拼 `CUT_NOTE`；杀进程树 `bridge.kill_tree`（按 /proc 先记下整棵树，`cancel_turn` 也用它）；逼出来的话认 `empty_push`，收件格已经 quiet 时把结果清空；超跳在 `delivery.submit` 一律进“记录”并在回执里交代，`follow_marks` 看回执补一句给人看的话。坑：Claude Code 2.1.334 的后台 Bash 是 setsid 起的，`killpg` 杀不到。
- 3.31.0（2026-12-03）主控、项目经理能换成 agy，加 #105 #106 #107，拆模块（#86）、测试按功能重组（#87），按 CHANGELOG 3.31.0。实现位置：对话轮接口 `agents.Agy.chat`、`chat_env`、`chat_stream`，工作区 `_write_ws`、`_foreign`；`bridge_turns.run_agent_once` 跟 Claude 共用 `stream_claude`（`feed` 翻事件、`AgentTrouble` 停）；分支 `tasks.start_ref`、`make_worktree`；改动 `tasks_team.changes`、`change_diff`；拆分后的模块经 `br.`/`tk.` 现取全局名字，`bridge._bind`、`tasks._bind` 绑回；测试共用的基类在 `tests/bases.py`。
- 3.30.0（2026-12-03）一个版本修完当时所有开着的 issue，按 CHANGELOG 3.30.0。实现位置：链条源头 `bridge.chain_src`、`follow_src`，临时小活 `team.follow_gate`；轮次隔离 `tasks.FENCE`、`StaleTurn`、`CLOUD_MARK`；外部事件 `app/webhook.py`、`bridge.hook_handle`、`watch_fire`；常驻提示词 `tasks.rules_for`（沙箱里单独放回拼好的那份）；换模型 `tasks.runtime`、`retier`、`bridge.model_command`；依赖清单 `app/deps.json`、`upgrade.missing_deps`；agy 适配器 `agents.Agy`（只用官方 `agy -p`）。
- 3.29.1（2026-12-03）`scheduler.fire` 建任务时也过 `tasks.norm_verify`：3.29.0 以前存下的“无”不再当命令跑。
- 3.29.0（2026-12-03）定时任务的开关、改法和结局（#89 #92 #97 #98）：`scope_guard.control_cmd` 放行整条都是本实例 `tasks.py` 通道命令的 Bash；`scheduler.create` 同项目重名退回、`替换` 整份重交；`scheduler.can_ctl` 按记录里建它的会话键认链，`tasks.py sched` 经 `box_now` 当场办；`command` 恢复、批准清零计数；`_after_run` 按 `agent_out == "infra"` 分开计数，提醒写原因（`why_of`）；验证归一 `tasks.norm_verify`；`/schedule` 单发回用法；`git_guard` 拦凭据时提示直接 `git clone`。测试 `tests/test_schedules.py`。
- 3.28.0（2026-12-02）撤回即中止和 `/cancel`：`bridge.ACTIVE` 登记人发的一轮，`cancel_turn` 杀进程组，`run_claude` 收到 `Cancelled` 把收件格和落盘那份一起作废，`handle` 的中止收尾不回复、收掉“思考中”；`recall`、`recall_loop` 订 `im.message.recalled_v1`；`cancel_cmd` 在 `dispatch` 里先于入队处理。企微无撤回事件。测试 `tests/test_cancel.py`。
- 3.27.0（2026-12-01）删掉文字解析：`team.blocks` 只认记录行，`bridge` 的 `directives`、`split_taskcmds`、`apply_ctl`、`hold_marks`、`take_handoffs`、`pm_notes` 等只按记录办；`tasks.parse_directives`、`handback_verdict`、`delivery.parse_marks`、`scheduler.parse_block`、`[进展]` 流解析删了。`box_put`（`tasks.py do`）退回；落盘的老块进 `b["olds"]`，重跑那一轮开头拼 `OLDS_NOTE`。`run_claude` 见到 `reply_marks` 先退回一次（`MARKS_NUDGE`），还写就 `team.visible` 去掉、末尾补一句没办。任务那边 `old_marks`/`old_nudge` 退回一次，结局只看 `handback_take`。旁听加 `--json-schema AMB_SCHEMA`，`amb_parse` 只认 `speak` 为真的对象；验收会话加 `--json-schema ACCEPT_SCHEMA`，`accept_out` 取 `summary`、`command`。`instruct` 加 `--budget`、`--unlock-accept`，`rec_body` 写回“预算加到 N”“放开验收测试”。`box_close` 对用过的 act 调 `service_told`。测试里的老写法由 `tests/legacy_marks.py` 翻成记录（`install` 只翻测试文件里发起的调用）。
- 3.26.0（2026-12-01）读权限申请：`app/grants.py` 管申请单（`state/grants.json`，内容放 `state/grants/`）。`tasks.py grant` 走 `ops.py`，`grants.request` 先按解开后的真实路径查 `never`（凭据、实例配置和运行态、`~/.claude` 除会话记录外、系统目录）再登记，申请直接私聊主人，不走投递。主人回 `/approve gN` 后申请人在有效期内用 `grant --do read` 分页读（每次重查 `never`、软链接和申请人身份），小内容的初次交付交给申请的会话（下一轮开头）或任务（收件箱）；`take` 按幂等键只交一次。
- 3.25.0（2026-12-01）剩下的标记改命令：`ops.py` 登记 plan、dispatch、schedule、board、handover、dismiss、not-mine、send、diag、cleanup。项目经理专用的在 `PM_ONLY`，主控专用的在 `CTRL_ONLY`。diag、cleanup 当场办；主人私聊那一轮的 `tasks.py mr`、`tasks.py act` 由 `box_now` 按主人身份当场办（别的会话照老规矩，不带主人身份），结果都在回执里；其余进收件格（`box_rec`），这一轮收尾时执行。方案、派活的开关改成参数，`rec_check` 退回正文里单独写的字段行。`tasks.cleanup` 按任务记录判断能不能删，`merged_why` 先问代码平台（squash 合并看合并请求的头提交），再看 git。
- 3.24.0（2026-11-30）主控、项目经理办事走命令：`ops.py` 登记 handoff、instruct、task、drop-plan、stop、resume、batch。聊天会话的命令经身份套接字交给 bridge，`box_expect` 按主代理那次 Bash 认领，`box_rec` 收进这一轮的收件格，回复写完后按原来的执行函数办。一次 Bash 里跑几条收几条。`instruct` 的 `--reason`、`--release` 写成记录字段，发版只看字段；`asks_release` 只剩一处：项目经理用投递给负责人发版时退回（`release_by_delivery`）。要从标准输入交内容的命令等 3 秒没输入就当没写。
- 3.23.0（2026-11-30）任务交回走命令：`app/ops.py` 是操作表（字段、谁能调、帮助、JSON 回执），这一版登记 handback、ask、progress、quiet。任务里跑的命令先问 bridge（`ident_serve` 按任务单元认身份），沙箱里走发件箱（`_outbox_do`），都落到 `tasks.task_op`，结局写进 `state/tasks/<id>/handback.json`（带轮次）。`run` 每次起 Claude 前清掉旧的，收尾时 `handback_take` 取出按字段定结局；没有就走旧的 `handback_verdict` 和 `[提问]`，认出来记“旧写法交回”；都没有、也没定验证命令、不是沙箱智能体，退回一次（`hb_nudge`），再没有按失败。聊天的 `tasks.py quiet` 走收件格（`box_quiet`，跟 do 一样只认主代理那次 Bash），`run_claude` 收尾时空回复又没 quiet 退回一次（`EMPTY_NUDGE`）。
- 3.22.0（2026-11-30）项目经理的工作流可以换：`roles/项目经理.md` 拆成接口（开头多一行 `工作流: 另读`）和内置工作流 `app/workflows/版本负责人/SKILL.md`。`bridge.pm_body` 在角色写了 `工作流: 另读` 时把 `team.workflow(TEAM)` 的正文接在接口后面，`pm_head` 的签名按拼好的整段算，换工作流、改 skill 后老会话重带一次。`team.workflow`（配置 `team.workflow`）不写用内置的，写目录读里面的 `SKILL.md`，写 `.md` 直接读；读不到时正文为空、启动日志记一行。`team.builtin_wf(c)` 为假时 `plan_check` 整个放行，`gate` 跳过已发版本号、`brief_check`、`max_reviews` 三项。scaffold 把 `workflows/` 复制进 release、实例里建 `workflows` 软链、加进 `INST_LOCKED`；用户的工作流路径加进权限拒绝表（`Edit(<路径>)`、`Edit(<路径>/**)`）。`private_guard` 拦 Edit/Write 改工作流路径（主人私聊也拦）；scaffold 在 `team.workflow` 指的文件不存在时报错不装。改过的 `项目经理.md` 没有 `工作流: 另读`，照原样用，内置检查照开。还没拆的：`save_plan` 的一个负责人、另开两种、`max_tasks`，`base.md` 长任务一节，`tasks.plan_note` 给负责人的话，见 workflow.md 第 3 节。
- 3.21.0（2026-11-28）`tasks.py do`：标记块从标准输入交给 bridge（身份套接字的 `do` 请求）。`stream_claude` 数主代理流里的 `tasks.py do` Bash 调用（`parent_tool_use_id` 为空），套接字每次调用只收一次，不认的一律退回；块存进这一轮的收件格（`BOXES`，按 idem 落盘到 `state/turn_marks/`），`run_claude` 收尾时 `with_blocks` 接在回复后面（有话时话在前，没话时块在前、`[不回]` 收尾），再交给原来的管线。回复里还写着标记行的（`reply_marks`），退回一次（`MARKS_NUDGE`），还写就照老路执行。旁听会话不开收件格。`stream_claude` 认出 Stop 钩子拦下收尾的合成消息（`isSynthetic`、正文以 `Stop hook feedback` 开头），把拦下前写的话并进结果（`with_hooked`）。`_lark_post` 每次发送记一行日志。
- 3.19.10（2026-11-26）`bridge.parked_answer`：`pm_marks` 每投一条给本项目的任务，投完看一眼：任务还在等答复、这次只进了留言，就把它最近的提问交给主控（`about` 记着它，任务回报那一轮不会再报一遍）。项目经理的每一种轮次都走 `pm_marks`，包括没有回执的主控转回来那一轮。
- 3.19.9（2026-11-26）`bridge.release_by_delivery` 在 `with_retry` 里把项目经理给负责人的发版投递退回重写（投递这时候还没发）；任务回报那一轮的 `answered_q` 只数指令：留言叫不醒在等答复的任务，不算答了，问题照样替项目经理上交主控。回执分这一轮主人说没说过话：说过的叫项目经理改写成 `[任务指令]`，没说过的叫它先问主人；只管本项目的负责人。`项目经理.md` 第 6 步跟着改。
- 3.19.8（2026-11-26）发版只走 `[任务指令]`：`delivery.submit` 给负责人的投递要发版（`team.asks_release`）的按留言送。负责人在等答复时，项目经理在任务回报那一轮用 `[投递 短名#N]` 答，以前算指令（`pm_sender` 的 owner 按派活人记，不按这一轮主人说没说话）。`tasks.personal` 加上投递来的（记着 `src`）不算，管 3.19.7 以前没记 `upper` 的条目。
- 3.19.7（2026-11-26）负责人只认 `发版:` 那一行或主人亲手发的指令：新加 `team.RELEASE_LINE`、`team.asks_release`（明说发版的动作；这一小句里有不、别的不算）、`team.release_unmarked`；`team.RELEASE_ASK` 换成发版动作。3.19.5 的词表在实例 299 条真实指令里认出 66 条，多是普通返修；新的认 8 条，都和发版有关。`bridge.unmarked_release` 在 `with_retry` 里把主人说过话那一轮没写这一行的退回重写，`chat_followups` 兜底不转。收件箱的“（主人本人）”只标主人亲手发的（`tasks.personal`；`inbox_add` 新记 `upper`），负责人凭它认主人亲自叫它发版。
- 3.19.6（2026-11-26）主人没说过话的几轮都不转负责人的发版指令：新加 `team.release_held(x, body)`（任务是负责人、正文命中 `RELEASE_ASK`），`bridge.follow_cmds`（主控转回来的那一轮）和 `bridge.relay_followups`（任务回报、提问、告警、投递叫起来的那一轮）都用它；项目经理那一轮的话没人看，没转的用 `ctl_bad` 叫它一次。老方案的任务不管，照老规矩。定时任务派的活派活人是 `schedule`（不是主人），本来就发不了版。
- 3.19.5（2026-11-26）发版要主人点过头：任务的基本规矩改回一律“不发版”，`tasks.plan_note` 只给主人派的负责人（`by_owner`）写“合并以后项目经理用指令明确叫你发时才发”这个例外；`bridge.follow_cmds` 在主控转回来的那一轮，指令正文命中 `team.RELEASE_ASK`（发版、发布、beta、上线、标签、tag、release、publish，加上 `LIVE_RELEASE` 那几个词）的不转。核过钩子：主人派的任务打标签、`gh release create` 都放行（`irreversible_gate` 只在收件箱有没取的指令时拦）；同事派的，推标签由 `pre-push` 拦（只放行 `bot/` 分支），`gh release` 由 `git_guard` 拦。
- 3.19.4（2026-11-26）一个负责人的版本，合并以后的发版交回负责人：`team.plan_check` 撞上一个负责人的方案的版本号时，回执点明负责人，让项目经理用 `[任务指令]` 叫它接着做，不再说“写进任务单”（那样写会被 `save_plan` 当成第二个负责人退回）；`ONE_LEAD` 和“已经有负责人”的回执都补了 `NEXT` 这句。`bridge.follow_cmds` 在主控转回来的那一轮，指令正文命中 `team.LIVE_RELEASE` 的也不转。任务的基本规矩从“不发版”改成“不自己发版（明确叫发的才发）”，负责人的 `plan_note` 写明合并以后的发版也归它。起因：在真实状态的副本上回放，项目经理先单列“发版 3.21.0”被退回，又改成合并以后用指令叫负责人发版；后一条路原来不查正式发布。
- 3.19.3（2026-11-26）收口过的方案派活不查版本号：3.19.2 的 `gate` 对所有方案查 `team.shipped`，收口或评审开工以后别的版本先发了，这个版本的评审复核、返修会被退回，回执让重发方案改版本号，`plan_check` 又不许收口过的方案改版本号，绕不出来（测试里复现过）。改成只查 `plan_open` 的方案；`tasks.plan_note` 的提醒改成“问项目经理用哪个版本号”，由项目经理告诉收口或负责人，不去改方案记录。上线时实例里没有方案卡在这上面（逐个查过还有活没做完的方案）。
- 3.19.2（2026-11-26）老方案开着时新需求另登版本、发过的版本号退回：`team.plan_check` 只让开着的一个负责人的版本挡新方案；开着的只有 3.19 以前登记的老方案（没有 `lead`）时，新方案照登成一个负责人的版本，老方案照老规矩收完，往里补照旧。之前会退回，让项目经理把需求点补进老方案，照老办法拆（真实状态的副本里复现过）。新增 `team.shipped(repo, ver)`：只认 `x.y.z`，仓库里有 `v<ver>` 或 `<ver>` 标签、或者比最大的版本标签旧，就算发过；`plan_check` 登记新方案和重发开着的方案时查（没写版本行的查存着的），`gate` 派活时查方案的版本号，写了 `另开: 理由` 的放行；`tasks.plan_note` 给收口和负责人加一句提醒。仓库取这个项目最近一个任务的 `repo`，还没有任务的不查，git 出错也不拦。起因：3.19.0 发版占了老方案登记的 3.19.0，部署时改成 3.20.0；`save_plan` 重发时取正文里的版本号，项目经理凭记忆写回 3.19.0 就会改回去（副本里复现过）。
- 3.19.1（2026-11-26）主控转交不展开交付清单：`app/rules/base.md` 的转交一条，“不替主人加交付物”改成“理解写目的和背景，不展开成交付清单：原话没点名的东西，转交里不写，回主人时也不答应，交什么由项目经理按原话定”。起因：3.19.0 上线后，用一句真实的推广需求无头回放主控（实例守则，只读工具）。旧说法 2 次都把“GitHub 优化”展开成 9～12 项（动图、社交预览图、路线图、徽章等），新说法 2 次都没展开，回主人的话里也没许诺。服务照旧在转交后面带上主人原话，项目经理以原话为准，主控多写的交付物当问题问。只改提示词，没有加测试：效果靠无头回放看，测试不查提示词的字。
- 3.19.0（2026-11-26）一个版本一个负责人、画面活从 opus 起步：3.19 起登记的方案，任务单里不写第四栏的就是负责人，正好一个，调研、定性、写、自测、跑全量、建合并请求都归它，要大量读的在自己会话里开子代理；另开的只有两种，第四栏写 `检查：理由`（扫描、干净环境安装、独立验收测试）或 `独立：理由`（换机器、换工具），服务只查有没有写理由，另有一个版本最多 `team.max_tasks` 项（做完的也算，评审不算）的宽上限；不派收口。评审等负责人和全部另开的都收过才开工，只合负责人的分支，开工就算这个版本收口；必修退回同一个负责人，第二轮评审标题也带“评审”、共用一份档案。负责人做完的回报交给项目经理，不当成小任务悄悄收掉；回执里的新需求点指向负责人的 `短名#N`。任务的事：负责人是 `事情:` 或方案名，评审是“方案·评审”，另开的是“方案·标题”。派活新字段 `画面: 什么画面`：从 opus/medium 起步（评审不变），jev 打分不改它，试点不自动拿它，决策记录写“画面活起步”；负责人不自动给 ZCode 试点，开工按整仓编译估内存。项目经理角色重写（主人原话为准，主控备注里多出的交付物当问题问、写的拆法不算数，主人的问题攒齐一次问），守则里转交一条不再替项目经理定拆法，分工一条改成“定版本、派负责人”。3.18 及以前登记的老方案照老规矩收完（并行开发任务加收口），看板上列在“老规矩的方案”里，项目经理照这个认。配图 flow、layers 按新分工重出。
- 3.18.0（2026-11-25）撤方案、装机检查、CI、文档：`[撤方案] 项目短名 名称` 给方案打已撤标记（文字和任务不动，同名重登恢复；还有没完的任务时拒绝，撤后留着的失败任务不再当成要人定的事，主人交代过的作废）；失败、中断的任务能取消，不存在的编号：`/task` 类命令回“没有这个任务”，主人发 `短名#N 内容` 时原话交给主控，不再吞话。`scaffold.py` 先检查再写盘（配置缺项、新装 workdir 不存在、企微没有 npm 都退出且不写），空守则按模板补回，`claude`、`lark-cli` 没装只在末尾列“还差几样”，两个服务用同一个 Python；`ids.sh` 取不到任一项退出 1，`--cache-check` 出错打一句原因、退出 1。仓库 CI：`.github/workflows/ci.yml` 两个作业，`tests` 在专用机，`sandbox` 在 GitHub 自带机，分法清单见 `scripts/ci/`，两边相加等于全量。文档重写：两份 README、quickstart、usage、troubleshooting、releasing、CONTRIBUTING 等。人工步骤：升级不覆盖守则，实例守则要手补 `[撤方案]` 一句；改过的角色模板手动合（UPGRADE.json 的 `notes` 已登记）。
- 3.17.0（2026-11-25）按版本干活、全部从 sonnet 起步、花快了先提醒：项目类的活一个版本一个方案、一个合并请求，测试、CI、评审、发版每个版本只做一次，方案没收口又另起一个会退回，让它补进正在做的版本；一个任务就做完的小活写 `版本: 临时`，自己测、自己建合并请求，要合并的跟一个评审；重发同名方案就是往里补；角色说明改过的，老的项目经理会话下一轮自动再带一次；一个方案开发任务最多 8 个，同类页面、一个接一个的活合成一个任务。除评审外都从 sonnet 起步（不再按风险分用 opus），验证没过两次或退回两次再升，sonnet 不带顾问。隐私和密钥由两道拦：推送前的密钥扫描（主人的会话也查，云端跑的不过这道），和合并前的评审。方案先“定性”（这句话可能是哪几种事、行话、参照、怎么证明做对了），任务书写的验收就是全部标准。新提醒：5 小时额度用得比时间快 1.5 倍以上、方案花到预警线，都只提醒不停。新配置 `tasks.quota_alert.five_hour_pace`、`plan_usd`，`team.max_tasks` 默认改成 8。
- 3.16.0（2026-11-25）额度剩 5% 自动暂停：任一窗口用到 95% 或撞了限额，Claude 任务退回排队，自动轮次全停，只私聊主人一条，问要不要换 ZCode；不换就等刷新后自动接着干。撞限额不再报失败、不再逐条原样刷屏；人发的消息记下，恢复后回。新命令 `/quota`、`/quota zcode`、`/quota go`，新配置 `tasks.quota_pause`。
- 3.15.1（2026-11-25）修：方案里的子任务也写开始、截止时间、说明和自定义字段，并放进项目的分组，以前建的也补；进行中写过一次字段、之后被自动勾掉的任务补上结束时间。
- 3.15.0（2026-11-25）减返工、批次看得见：方案登记的任务在飞书任务里一次建成子任务，标题带状态，没派的也列，进度写“共几、进行中几、排队几”；项目经理的普通进展由服务直接发主人私聊，不叫醒主控，要办事的照旧叫；没开工的任务补要求不占次数，自动多跑的上限从 3 放到 10；看过结果按“做错、没做全、交回不实”退回两次自动换高一档；`交付: 看方向` 的任务只退一次；重派没达成的任务听写的模型，模型被改会写进回执；任务书后面漏写 [/派活] 又跟着标记的退回，不再悄悄吞掉；标题带顿号能当依赖；任务结束后挂着的问题不再挡后面的；产品任务有提交就跑验证；飞书自己勾完成后还能补结束时间、不再误记成主人勾掉；任务结束后残留的 Chrome 会收掉。
- 3.14.0（2026-11-24）任务闭环：下游等“项目经理收过”才开工，不认任务自己说的完成；项目经理能改判没达成、能挂起（等的东西有结果自动叫醒），有意不回不再报成“上级没定下来”；停在提问的任务能改依赖退回排队；自动追加到上限的算没达成，不放行下游；项目经理管自己的任务不再被跳数和来回次数拦，主控能 [转交] 的那一轮用命令行给项目经理留言会被退回（留言轮派不了活，流程会断），给主控的话不再截到 300 字；只写思考档的派活也按三档收。
- 3.13.0（2026-11-24）模型分三档：sonnet medium（sonnet 不用更高的档）、opus medium、opus xhigh（前两档解决不了才升，max 只在主人点名时用）。风险分低于 0.35 用第一档，其余第二档；验证两次没过自动升一档。角色模板的思考都改成 medium。项目经理派开发、排查活，任务书要写“已核实、边界、验收、交回”，缺了退回（`team.brief_check`）。复盘标原因时看完整任务书。
- 3.12.0（2026-11-24）复盘数据：每个任务的返工轮数、返工原因、验证没过、提问、执行分钟；项目经理退改时写“原因: X”，没写的由模型标；`/retro` 看汇总，`/retro 复盘` 和每周复盘给建议，不自动改配置。“下一步”（复核、合并）不算返工。
- 3.11.0（2026-11-24）接着派的那一轮能用 `[任务指令]` 给主人在这个私聊里派的方案任务追加要求：不加预算（也不自动续）、不改验收、不碰正式发布，任务在等答复时不能替人答，自动追加次数照算。修：聊天会话的时区按 `timezone`；没开工的任务不写开始时间；`[/投递]` 不再留在正文里；等 CI 的任务 10 分钟没用 CPU，内存余量按一半留。
- 3.10.1（2026-11-24）修一条看时机的测试断言，功能同 3.10.0。
- 3.10.0（2026-11-24）主控办完项目经理请办的事，写 `[转交]` 让它接着派，不用主人再说“继续”。只限三个条件都满足：主人私聊交代的活、方案在带主人身份的那一轮登记过、任务在方案里列明。新任务、写预算、正式发布、`再审`、`主人指定` 仍要主人点头；那一轮本身不带主人权限，命令行留言不算。
- 3.9.1（2026-11-24）修流程悄悄断掉：留言叫起来的项目经理轮里，派活执行不了就退回重写，同一条回复的“已派”、看板不落地；主控给项目经理的留言超跳送不到，改发主人私聊；方案还有没派的、15 分钟没动静，服务告诉主人一次。
- 3.9.0（2026-11-24）多维表格仪表盘：`feishu_tasks.board` 配 `base`、`table` 后，服务把每个任务写成一行，只写变了的行；补进来的历史任务也带上主人做关注人。
- 3.8.5（2026-11-24）主人自己勾掉的飞书任务也补时间和字段，不动勾选。
- 3.8.4（2026-11-24）修：已完成的飞书任务要先把完成时间置零才能改，历史任务的字段因此没补上；一条补不了不再挡后面的。
- 3.8.3（2026-11-24）飞书任务写上开始、结束时间、说明（北京时间、模型、花费、合并请求、各任务时间）和自定义字段，历史任务也补；步骤时间戳改回秒（3.8.1 改错了）；升级的全量测试按文件 3 个并行。
- 3.8.2（2026-11-24）飞书任务往主人私聊发一行带标题的任务链接（会进会话侧栏）；智能体自带的清单里一个项目一个分组；第一次打开把历史任务补进来；同步正常时不再另发开工、进展、心跳和小任务变更，免得重复。都由服务做，不走模型。
- 3.8.1（2026-11-24）修飞书任务：步骤一次写一批（接口限频紧），时间戳改毫秒，机器人自带的清单不再当成别人的清单，先写状态再写步骤。
- 3.8.0（2026-11-24）跑太久先叫上级，不直接停：验证、卡住、别的智能体一轮超时，先叫项目经理，15 分钟没处置叫主控，120 分钟没人管才停。全机同时只跑一份重测试，验证输出完整落盘、按段记时、连子进程一起收；没跑完不算没通过，同一批失败不重复返工。新标记 `[处置]`、`[改验证]`、`[取消任务]`、`[改依赖]`。上游没成、等答复太久会催上级。看板同步到飞书任务，也能在飞书任务里直接指派（`feishu_tasks`，默认关），全由服务写，不走模型。方案小任务的变更由服务直接同步到主人私聊。
- 3.7.0（2026-11-24）智能体适配层：任务可以用不同的智能体 CLI 跑（`agents.py`，现有 Claude Code 和 ZCode）。开工时选定，中途不换；不得不换时前一个写压缩摘要，Claude 开新会话接手。ZCode 默认不开，配了 `tasks.agents.zcode` 才用，见 tasks.md。
- 3.6.0（2026-11-24）角色文件头加 `不带顾问`：写了的模型跑这个角色时不带顾问工具。开发默认 `sonnet`：先用 sonnet 做的活不问顾问，验证没过换 opus 后带上；其他角色不变。
- 3.5.0（2026-11-24）省用量：一个方案评审最多两轮（`team.max_reviews`，默认 2），第三轮服务退回，主人同意后写 `再审: 主人同意` 才放行；项目经理收活默认只看交回内容、结论行和 `--stat`，不逐行读 diff；评审每条标必修或可选，复核轮只看必修项。修：取消、叫停、判卡死、中断的那一轮没有 result，以前不记账，现在按 `stream.log` 的用量估一笔（下限，不含顾问）。
- 3.4.0（2026-11-23）`points.task: on`：有验证命令的开发活开工前由 jev 打分，风险和跨模块都 ≥0.9 直接 opus，风险 <0.35 用 sonnet/medium，其余 sonnet/high；出错照 sonnet/high。`/decide` 按起步模型分组报结果。
- 3.3.0（2026-11-23）判断点逐个过了一遍（`docs/architecture.md` §5）：
  - 开发活的模型和思考档由服务定：本机跑、有验证命令的先用 sonnet/high，验证两次没过自动换 opus（同一工作树，新会话）；这类活会话写的 `模型`、`思考` 不再算数，除非主人的话派的、写“（主人指定）”。没有验证命令的照旧。项目经理派开发活没写 `验证` 退回。
  - 旁听 `points.ambient: on` 马上生效：点到机器人或主人名字一定叫醒，其余低于 0.19 不叫醒，带抽查，漏多了自动停用。
  - `points.task: shadow`：先用 sonnet 的任务由决策后端打几个小分，只记，`/decide` 里和验证结果对照。
  - 守则模板从 6658 字删到 5679 字：服务会自己做的，不再写给会话看。
- 3.2.1（2026-11-23）决策点按守则“群聊旁听”一节问；送出的内容不限，只去掉密钥、令牌、密码、验证码和长数字串。

- 3.2.0（2026-11-23）自动更新和决策点：
  - 每天查一次 yonty-bot、Claude Code、lark-cli、wecom-cli、mcporter、企微网关依赖、gh。补丁版在没有任务和对话时自动装，装完汇报，验不过退回，失败的版本不再自动试。小版本、大版本、Claude Code、有人工步骤的先问，一版只问一次。
  - /updates 看和控制：check、on、off、pin 名字、unpin 名字、up 名字。只认主人私聊。
  - Claude Code 装进 ~/.local/share/yonty-bot/claude/<版本>，版本号和 --help 参数、护栏自检（真跑一轮，连着核 stream-json 输出和 --resume）、--cache-check 都过才给机器人换，终端里的不动；会话带 DISABLE_AUTOUPDATER=1。第一次检查时把现用的原版本装一份，以后终端自动升级不带着机器人换。手动退回：把 state/updates.json 的 claude_bin 改回 claude_prev，重启服务。
  - 决策点（decide.py，默认关）：旁听要不要叫醒 Claude，先影子记录，Claude 的输入不变。/decide 看样本、阈值、漏判、净省。满 200 条后把 points.ambient 改成 on 才真跳过，留 5% 照常叫醒；跳过的消息下次叫醒时排在前面。
  - 缓存到期前压缩包括旁听会话；门槛按价格算，约 8.9 万。

- 3.1.0（2026-11-23）消息改版和热更新：
  - 命令回复和通知：第一行是结论，一行一件事，手机上不用左右滑。/status 看要你处理的、在干的、额度，日志原文在 /status log。/task 只写进度和要不要人管，分支、验证命令、收件箱、终端接手在 /task info 短名#N。
  - 升级不等任务：代码放在 releases/<序号>-<提交>/，current 指向当前版本，实例里的 bridge.py、hooks 等是指向 current/… 的软链。换版本只换 current。在跑的任务用开工时读进内存的代码跑完这一轮；钩子每次现读，安全修复立即生效。
  - 只有通知和重启那一小段不开新任务。没处理完的消息记在 state/pending.json，重启后接着原会话处理；断过两次就请发的人重发。
  - 升级单元中途被杀会由 systemd 拉起接着做；起不来就把 current 指回去。旧版本留 3 个。
  - 发版的人：改了状态格式，或新钩子配不上上一版还在跑的任务，就把仓库根的 UPGRADE.json 的 wait_below 改成新版本号，这次升级会等任务跑完。要人工做的事写进 notes。
  - 3.1 之前的实例第一次升上来仍然要等任务跑完。
- 3.0.0（2026-11-23）组织改成主控、项目经理、开发两层，见 [architecture.md](architecture.md) 1.1：
  - 主人的话都进主控，项目经理不再直接跟主人说话，去掉 30 分钟粘住；项目经理先登记方案再派，小任务按文件并行，收口统一建合并请求。
  - 一条回复可以写多个 `[派活]`、多个 `[转交]`（备注可多行）；没办成的退回重写，不再悄悄丢。`[看板]`、`[交接]`、`[不回]` 等内部标记在所有出口统一拦下。
  - 看板按任务状态生成；`/stop`、`/resume` 停工复工；额度统一写“剩 21%，1 小时 48 分后刷新”。
  - 升级：`/upgrade` 直接升，项目经理会话自动换新。（`team.strict` 开关 5.0 起取消，只有这一种模式。）
- 2.0.1（2026-11-23）`/upgrade` 自动合守则：模板从上次到现在的改动按整行逐处合进实例的 `rules.md`；实例改过的那一处不动，回报里列出来，其余照合，基线（`yonty-bot.json` 的 `rules_commit`）不前移，下次再试。手工合完加 `--rules-done` 记下。从 2.0.0 之前直接升上来的，老实例按 `commit` 当基线。
- 2.0.0（2026-11-23）三层智能体、投递、按资源放行、设备和不可逆闸门、定时任务。详见 [architecture.md](architecture.md)、[tasks.md](tasks.md)、[schedules.md](schedules.md)、[boundary.md](boundary.md)。
  - 第二轮补齐：任务回报先到项目经理（处理掉要写理由，不写服务补投给主控）；投递限频真正生效（进展 10 分钟一条、每个任务 5 条，主人私聊 10 分钟 4 条、每小时 12 条，超出的不用回复的进摘要、要回复的排队，同一发送方 2 分钟内的合并，同一对智能体来回 3 次交给主控）；每次投递跳数自动加一，超过 3 跳拦下；内存紧时冻结单元、缓过来解冻；探针在 bwrap 里跑、同事也能写探针；沙箱盖住 `/run/user`。`--cache-check` 实测见 cache.md 第 6 节。
  - 第三轮复审修复（2026-11-23）：命令行（投递、动作、建合并请求、诊断）不再带主人权限，主人专属的改成主人私聊里主控写 `[服务命令] diag|mr|act`，由服务执行；任务单元按 cgroup 路径、轮次、InvocationID、MainPID 认；定时沙箱里只有工作树、发件箱和自己的会话记录可写，租约、动作、回执由服务在箱外办；设备红线和不可逆闸门认得到套着、拆开、替换出来的写法。已经用 `rules.md` 的实例，把“跑 `tasks.py diag`”那句改成写 `[服务命令] diag`。
  - 第四轮复审修复（2026-11-23）：主人答复会话的请求，只有主人自己私聊会话发的、在同一个私聊里答复才带主人身份；沙箱先盖整个私密目录再绑回列出的子目录，`node_modules` 等也找；`[服务命令] act` 和发件箱的动作只执行一次；发件箱分批办；任务请求的答复先写收件箱再标已回；设备钩子有长度和时间上限。
  - 第五轮复审修复（2026-11-23）：人的答复全文送到；请求记下消息 ID，引用回复认得到，拿不到 ID 的写明怎么回；没答的请求不挡别的会话；同事派的任务找主人，请求发到主人私聊，派活人的会话只收到一句“已转给主人”；请求、审批、定时任务编号只增不减；私密名字的软链接连真实路径一起盖，盖不住就不放回；启动时把没等到结果的动作告诉主人；`tasks.walk_max` 默认 100 万；起线程失败会放锁；给事的留言、档案、摘要、验证命令等原来不声不响截短的都写明或不截。状态文件新增 `state/deliveries/seq.json`、`state/actions.seq.json`，自动建。
  - 第六轮复审修复（2026-11-23）：企微平台没发出去的任务请求退回重发；没编号的请求，照提示发 `短名#N`、主控代转、任务结束都能关，不再吞下一句短话；目标写成“链接目录加 `..`”的私密软链接按真落点盖；主人的飞书任务来源消息回不了时换主人私聊；同事任务的“动作”派活人能答。
  - 手动退回 1.3.1 之前：2.0 取过的收件箱指令记在 `inbox.state.json`，1.3.1 只认 `inbox.off`，退回后任务再开工会把取过的指令再送一遍；挂着、排着的请求在 `state/deliveries/`，1.3.1 看不到，主人的答复也到不了任务。所以先等在跑的任务结束，把挂着的请求回完，再退。`/upgrade` 失败自己回滚时只恢复代码和配置，`state/` 不动；新版本起来过的话，同样先看一眼。
  - 从 1.x 升级：`/upgrade` 能用（scaffold 重跑会拷新模块和钩子、改 `claude-settings.json`、加 `actions/` 和看门狗单元文件，状态目录不动）。
  - 状态迁移：收件箱的 `inbox.off` 自动折算成“前 N 条已取”，不重发；没有 `n` 的旧条目按顺序补编号。旧任务没有 `v2` 标记，回报照旧走主控。
  - `config.json` 里的 `tasks.max_running`、`tasks.memory_max` 不再生效（日志里提示一次），可以删。新配置项不写就用默认值；要用设备、不可逆闸门，手动加 `devices`、`irreversible`。
  - 手动一步：看门狗只生成不启用。`systemctl --user link <实例>/<服务名>-yb-watchdog.service <实例>/<服务名>-yb-watchdog.timer`，再 `systemctl --user enable --now <服务名>-yb-watchdog.timer`。
  - 定时任务的沙箱要 `bwrap`（Debian/Ubuntu：`sudo apt install bubblewrap`；Rocky/Fedora：`sudo dnf install bubblewrap`）。没有它，定时任务按失败交回，不降级。
  - 新东西：主控 + 项目经理 + 执行层，话在层之间走投递；开工按内存放行，取代 `tasks.max_running`；设备租约和 `devices`；不可逆闸门 `irreversible`；定时任务（`[定时]`）带权限范围，读范围用 bwrap 落实；`/bind`、`/unbind`、`/why`、`/schedules`；守则加“分流和转交”一节（`[转交]` `[转给]` `[翻篇]` `[定时]`、放行、依赖）。
  - 从 1.3.0 升级：`/upgrade` 能直接升。代码、钩子、`claude-settings.json`、缺的角色模板由升级补上；`actions/` 样例和看门狗单元文件由 scaffold 重新生成。
  - 状态自动迁移：旧收件箱条目按位置编号 i1、i2…；1.3.0 建的老任务照旧回报给原聊天的主控，新派的才交项目经理。
  - `config.json` 里的 `tasks.max_running`、`tasks.memory_max` 不再生效，启动日志提醒一次，可以删掉。
  - 人工步骤（`/upgrade` 做不了的）：
    1. 2.0.0 的 `/upgrade` 不碰 `rules.md`（2.0.1 起自动合并）。要用主控的新写法，在终端跑 `python3 scripts/scaffold.py <实例> --rules`，或者把 `app/rules/base.md` 新增的“分流和转交（2.0）”一节手工并进去。
    2. 看门狗定时器只生成不启用。在终端跑：`ln -sf <实例>/<服务名>-yb-watchdog.service <实例>/<服务名>-yb-watchdog.timer ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now <服务名>-yb-watchdog.timer`
    3. 要用设备和不可逆闸门时，在 `config.json` 写 `devices`、`irreversible`，见 [config.md](config.md)。
    4. 带读范围的定时任务要机器上有 bwrap：Debian/Ubuntu 用 `sudo apt install bubblewrap`，Rocky/Fedora 用 `sudo dnf install bubblewrap`。
- 1.3.1（2026-11-23）放行和清理：新配置 `allow_extra`，额外的放行规则只写进实例的 `claude-settings.json`（不碰用户级配置），让机器人该自己做的窄操作（删草稿 Release、清已结束任务的工作树和 `bot/` 分支）不再被 auto 模式的自动判断拦下；太宽的规则（`*` 前不足 8 个字符）生成时报错。`git_guard` 不让非主人触发的会话删工作树和本地分支，免得删掉别的任务正在用的。
- 1.3.0（2026-11-22）命令、后台工具、MCP、升级：
  - 命令统一成英文斜杠命令，中文写法去掉：`/tasks`、`/task 短名#N`、`/task brief|cancel|clean 短名#N`、`/team`、`/approve 短名#N`、`/reject 短名#N`、`/listen on|off|status`、`/new`。新增 `/help`（按身份列命令）、`/status`（主人私聊：额度、在跑的任务、最近报错，服务直接答，不花 token）、`/upgrade`。
  - `/upgrade`：只认主人私聊。服务起一个独立的升级单元：源码仓库要干净、在 main，只做快进；先跑测试，不过就退回；等本机任务单元都停（期间不开新的），备份实例，先回一句再重启，重新生成时不覆盖守则（模板改了会提醒）；新服务起不来就用备份回滚。
  - 后台工具重新放开（撤掉 1.2.x 的关后台命令和禁 `Workflow`、`Monitor`）。聊天、任务回报、旁听改用流式输出，一轮里每个结果都送到：后台还有活时中途那句当场发出，不等这一轮结束。同一条消息回多次时换幂等键。
  - MCP 照用户级配置挂，加 `MCP_CONNECTION_NONBLOCKING=0` 等连上再开工，缓存前缀稳定（实测见 cache.md）。`mcp_servers` 不再用。新增 `command_guard` 和 `hooks/command_guard.py`：MCP 换成命令行（如 `mcporter`）后照样按人限制。`--cache-check` 打印各 MCP 服务器状态。
  - 撤掉 1.2.0 的 `tasks.compact.chat_max_ctx`：聊天会话只在缓存过期前压缩，其余交给 CLI 自己的自动压缩。
- 1.2.1（2026-11-22）1.2.0 的补漏：
  - 修正：身份钩子放过“看帮助”时，只认最后一个参数是 `--help`/`-h`；写在 `--text` 值里的不算，堵住借帮助绕过身份限制。
  - 聊天这类会话再禁掉天生在后台跑的 `Workflow`、`Monitor`。
  - 守则模板：合并照旧要主人点头，不因 CI 绿了就合。
  - 任务里 Claude 自己被内存上限杀掉时，失败回报写明是内存用光。
- 1.2.0（2026-11-22）MCP、任务回报、内存、诊断：
  - MCP 能挂了：`mcp_servers` 点名要挂的服务器，定义从 `~/.claude.json` 取，聊天和任务挂同一套，缓存前缀稳定（实测见 cache.md）。`hooks/mcp_guard.py` 让 MCP 工具默认只给主人用，`mcp_open_to` 可放开。
  - 修正：聊天和任务回报这一轮里用了后台命令（比如等 CI），一轮会出好几个结果，服务只发最后一个，前面的回报丢了，这一轮还一直占着会话。现在这类会话关掉后台命令；守则模板加一条：等 CI 交给任务自己等。
  - 任务单元加内存上限（`tasks.memory_max`，默认 6G，`OOMPolicy=continue`）：任务里的测试失控只杀那条命令，不再吃光整机。任务中断时从 systemd 日志读出原因（比如内存用光），写进回报。
  - 主人专用的只读诊断 `tasks.py diag [短名#N]`：订阅额度、在跑的任务、单个任务为什么停、最近的报错。机器人仍不能直接读运行态和日志。
  - 省 token：同一会话回报同一任务时不再重复贴任务书；聊天会话上下文到 `tasks.compact.chat_max_ctx`（默认 16 万）就在两轮之间压一次，不等闲置。
  - 修正：`lark-cli … --help` 被身份钩子当成发消息拦下；`/任务6`（没空格）没被认成命令。
- 1.1.0（2026-11-22）任务编号按项目分开：
  - 一个仓库是一个项目，短名默认取目录名小写，可用 `tasks.project_alias` 改；每个项目从 1 编，对外一律显示 `短名#N`，分支 `bot/<短名>-<N>-<月日>`。`/任务` 按项目分组。
  - 命令都认 `短名#N`；只写 `#N` 时在进行中和最近的任务里找，好几个项目都有就列候选、不动作。
  - 升级后第一次启动自动迁移旧任务（幂等），旧全局号过渡期还认，撞号按歧义处理。旧分支和工作树不改名。
  - 修正：多行 `[任务指令]` 只转了第一行。现在取到下一个 `[任务指令]`、`[派活]`、`[不回]`、`[/任务指令]` 或回复结束，整段转；聊天里先拆指令再建任务。
- 1.0.0（2026-11-22）第一个正式版，从前身 skill 3.2.2 独立出来：
  - 一件事一个负责人：负责人按“项目 × 事”分，不分群聊私聊、不分派活人；档案分栏（现状、待办、已定的决定、项目约定、别处留言），只有服务写；同一件事同时只跑一个任务，后来的排队；会话头按模型分。
  - 权限按 IM 身份：同事任务的决定标“没确认”，提的约定只进笔记；同事发的 `#N 内容` 先过主控；别的事的名字只在主人私聊里列。
  - 独立验收：`[派活]` 新增 `验收: 独立`，负责人开工前由验收角色按任务书写测试并提交，负责人不能改，验证闸门单独跑验收命令。
  - 任务状态改成一张转换表，所有改状态都经过校验。
  - 中英文 README。
- 以下是前身 skill 时期的记录。
- 3.2.2（2026-11-21）聊天会话压缩时沿用该会话自己的环境（主人私聊开着自动记忆，系统提示不同），否则压缩那一下命中不了缓存。
- 3.2.1（2026-11-21）修正：群里主人派的和同事派的兄弟智能体重新分开（3.1.0 合并成了一个）；压缩失败也记一次，不在同一闲置期反复试；`tasks.compact` 只写一半不再让开工检查出错；bridge 重启后清掉聊天会话残留的压缩标记；正在压缩的会话不拿去分叉；云端任务跑着时收到的追加要求，交了结果后自动开下一轮带上（以前会搁着）。
- 3.2.0（2026-11-21）缓存过期前压缩：等人回话的任务、私聊会话，上下文 12 万以上、闲置 50 到 60 分钟时自动 `/compact` 一次，之后续接只重写摘要；压缩中来回复会等压完；压缩的钱不算任务花费。依据见 tasks.md。配置 `tasks.compact`。
- 3.1.0（2026-11-21）状态机排查后的修正：分叉出的任务减掉父会话带来的累计花费（不再把父会话的钱算进任务、检查点和同类历史）；做完或超了估计后再追加要求时自动续一段预算，不会一开工就被截停；“预算加到 X”只认主人和主控（同事的追加要求仍会按规则自动续一段）；主控对停在检查点的任务必须写“预算加到 X”才转，加预算不占自动追加次数，人亲自发话后自动追加次数清零；任务回报给主控带上已用、检查点和同类参考；CLI 建好会话才记“会话已开”，没起来的下一轮按新会话开；取消或判卡死后进程退出不再改状态、不重复报失败；每轮开工验证返工次数清零；兄弟智能体按受众分（主人私聊、每个群、每个同事私聊各一份），项目名加路径哈希防同名撞；评审、产品、需求干完查分支，违规改了文件就在回报里写出来；bridge 重启后卡死检测先看满 5 分钟。
- 3.0.0（2026-11-21）团队：协调人加角色模板（产品、需求、开发、排查、评审、杂活，实例 `roles/*.md`，角色带默认模型和代码里的工具限制），`[派活]` 新增 `角色`、`预算`；同项目同角色同受众是一个兄弟智能体，缓存还热时新任务用 `--fork-session` 接着它的会话，凉了就新开并带交接笔记（任务末尾的 `[交接]` 段），主人的会话不给同事的任务用；`/团队` 查看。资源：删掉每日预算；任务预算改成检查点（主控估、按同类历史兜底，到了交回主控加预算接着跑，不是失败）；订阅额度（5 小时、7 天窗口，来自 `rate_limit_event`）用得快就私聊提醒主人，不拦活；卡死检测看进程 CPU，长时间编译不再被误停。配置 `budget_usd`、`daily_budget_usd` 换成 `budget_default`、`budget_factor`、`quota_alert`、`sibling_*`。
- 2.0.0（2026-11-21）团队管理和资源硬限制，思路取自土豆姐（Lauren Tan）“规矩落进代码”的倒金字塔，详见 tasks.md 第 6 节：`[派活]` 新增 `验证`（服务复跑命令当闸门，不过退回同一会话返工，最多 2 次，命令先过实例的钩子）和 `执行: 云端`（主人本人、GitHub 仓库，Claude 官方云端一次性例程跑，本机只查分支头）；新增任务预算（`--max-budget-usd`）、每日预算、卡死检测、聊天步数上限（到顶转 `[派活]`）；完成和失败回报带结论行（PASS / BLOCKED）；云端任务做完后本机拉回分支复跑验证命令，不过按 BLOCKED 交回；同一云端任务不会重复开例程；修正累计花费重复相加。

- 1.6.0（2026-11-21）主控收尾和合并请求：任务的完成、提问、失败先交给派活的会话（主控），它能办的自己办（补建合并请求、`[任务指令] #N` 回答提问或续跑，每任务最多 3 次），再对人只汇报结果和要人定的事；新增 `tasks.py mr`，GitHub 和 Codeup 都能建草稿合并请求，凭据只在该进程里读；`[派活]` 新增 `目标分支`；新配置 `credential_paths`，机器人所有会话都不能直接读代码平台凭据（实测此前同事任务能读到主人的 Codeup 令牌）。
- 1.5.1（2026-11-21）行为偏好挪进守则：后台任务的汇报频率从 `tasks.py` 的提示词挪到守则（默认只报重大节点，一个任务一两条）；主人私聊里机器人可以改守则，实例目录的代码、钩子、配置仍然谁都改不了（拒绝表逐项列出，`private_guard` 兜住新建文件）。
- 1.5.0（2026-11-21）派活时主控按活儿挑模型和思考档：`[派活]` 新增 `模型`、`思考` 两个字段，守则写明 haiku / sonnet / opus 的分工；任务内固定不变；审批快照、开工消息、`/任务 N` 显示所用模型；新配置 `tasks.models`。
- 1.4.1（2026-11-21）修正：权限拒绝表里的绝对路径改写成 `//` 开头（原来单个 `/` 被当成相对项目根，规则不生效）；去掉无效的 `Write(...)` 规则（`Edit` 已覆盖所有写文件工具）；踩坑补自动模式分类器拦凭据范围。
- 1.4.0（2026-11-21）长任务：聊天里写 `[派活]` 派成后台任务（独立 systemd 单元、独立工作树和 `bot/` 分支），同事派的先找主人批（群里在群里批，私聊私聊批）；进展、提问、结果回原会话，`#N` 补充指令运行中也能塞进去；新增 `git_guard` 钩子和 `pre-push` 分发器；企微主动推送回执；聊天和任务共用一份 Claude 参数（缓存前缀一致）。

- 1.3.0（2026-11-20）接入企业微信：官方 SDK 长连接网关（`wecom_gateway.mjs`），飞书和企微可同时启用，共用一套守则和缓存前缀；新增 `wecom_guard` 钩子（wecom-cli 带主人授权，飞书会话也要拦）；跨 IM 读取开关 `cross_im_read`，打开要主人确认；主人私聊附件和实例运行态按私密路径拦。
- 1.2.0（2026-11-20）群里默认引用原消息直接回复，不开话题（原消息在话题里才回在话题里）；群里直接发的消息整个群一个会话，闲置 2 小时换新；前文和消息头带 open_id，守则写明单独提醒某人时 @ 出来；拦掉 @所有人。
- 1.1.0（2026-11-19）群聊旁听：主人用 `@机器人 /旁听` 把群加进白名单，白名单群不 @ 也读，攒批交给 Claude 决定插不插话；守则模板加“群聊旁听”一节；生成的守则开头记下 skill 版本。
- 1.0.0（2026-11-19）首版：五个问题、生成脚本、桥接服务、身份与私密路径钩子、2 种人设 × 4 种表达风格、缓存验证。
