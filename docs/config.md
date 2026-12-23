# config.json 字段

> 6.6.0 · 2026-12-20 · 维护：Yonty Bot contributors

本页是配置键说明的唯一一份，列实例 `config.json` 的全部字段、含义和默认值。`app/config.example.json` 是上手样例（文件开头的 `_说明` 也指向本页），样例里的键都在本页有说明；两处不一致时以本页和代码为准。表后几节讲几个要多说几句的：`decide`、`webhook`、`retro.causes`，以及不在 `config.json` 里、但同样由主人管的实例文件 `prompts/`、`state/runtime.json` 和代码里的依赖清单 `app/deps.json`。

`private.paths`、`command_guard[].match`、`devices[].match`、`irreversible` 这些正则驱动的护栏配置在生成实例和服务加载配置时校验。写错不会被当成“没有这条规则”跳过：启动和 `/status` 写明哪一项、怎么改，依赖它的护栏按失败关闭（先拦下或拒绝开工），改好后重启服务。

| 字段 | 默认 | 说明 |
|---|---|---|
| `name` | 必填 | 机器人在守则里的名字，建议和飞书应用名一致 |
| `owner_name` | 必填 | 主人的名字 |
| `owner_open_id` | 启用飞书时必填 | 主人的飞书 open_id。`scripts/ids.sh` 查 |
| `owner_union_id` / `owner_user_id` | 自动查 | 主人的跨应用身份，多机器人时用来换各应用下的 open_id；没写就用主应用按 `owner_open_id` 查一次并缓存 |
| `bot_open_id` | 启用飞书时必填 | 群里判断是不是 @ 了机器人。`scripts/ids.sh` 查 |
| `language` | `zh` | 实例语言，只许 `zh` / `en`。服务拼的界面和回执逐步迁入 `app/i18n.py`；写成 `en` 时，已迁入的部分用英文，还没迁入的仍是中文。模型生成的正文和提示词模板不按这个键整体翻译。装好以后换成另一种语言（改这个键，重启服务；**改语言后重启服务生效**，跑着的服务不会自己换）：服务拼的界面和回执、准则和总览（`docs-agent/en/`）从下一轮起是新语言，已经开着的会话也是；实例的守则 `rules.md` 跟着走：服务**启动时查一次**（跑着的每一轮只读这个文件，不重查），正文还是装的时候那一种语言的模板原样、你没改过（只比正文，抬头的版本号和日期行不比，升级后也认得出），就先把原件留底成 `rules.md.zh` 或 `rules.md.en`，再按新语言的模板重写（不用等升级，也不用重跑 scaffold）；正文跟模板对不上的守则不动（可能你改过，也可能是旧版模板的正文），`/status` 里用中性的说法提示一句——要新语言的版本，删掉 `rules.md` 后重启，服务启动时按新语言的模板补一份。常驻提示词（`prompts/`）是你写下的原文，不翻译，换语言后还是原来的语言，要新语言得自己用新语言重写 |
| `channels.feishu.enabled` | `true` | 收飞书消息 |
| `channels.feishu.transport` | `gateway` | 飞书传输。`gateway`：一个共享 Node 长连接进程收所有配置的飞书应用，发消息、回复、表情、历史和卡片回调也走它；`lark-cli`：旧方式，每个事件键一个 `lark-cli event consume`。同一应用任一时刻只有一种在收：服务换传输前会停掉本实例另一种接收进程  网关用不了（没有 Node 18+、依赖或凭据不齐、连续急退）会退回 `lark-cli` 并在日志、`/status` 和主人私聊里说清原因；主应用凭据应在 `state/feishu-credentials.json`（内容 `{"app_id":..., "app_secret":...}`，权限 600），老实例缺这个文件时在源码目录运行 `python3 scripts/setup.py` 重填飞书 App Secret，或自己写好后重启 |
| `channels.feishu.gateway_fallback` | `true` | 共享网关不在或依赖没装好时，发消息等命令退回 `lark-cli`。写 `false` 时网关不可用就直接失败，方便暴露问题 |
| `channels.feishu.stream_reply` | `true` | 飞书聊天回复用 CardKit 流式卡片边写边出：智能体给出文本增量时按累积文本推送（约 300 毫秒或 80 字），结束先写最终全文再关流式；最终文字和非流式回复走同一套去 `@所有人`、截断和续发规则。智能体不给文本增量、网关不在或这里写 `false` 时退回原来的一次性文字回复 |
| `channels.feishu.apps` | 主应用 | 交给共享网关的应用清单。每项写 `name`、`app_id` 和 `credentials` 凭据文件引用（相对路径按实例目录；`app_secret` 不明文进 config，写在 apps 里也不读）；没写时默认 `[{"name":"main","credentials":"state/feishu-credentials.json"}]`。负责人自己的机器人也放这里，成员档案用 `feishu_app` 绑它的 `name`；群里同时有多个本实例机器人时，次要应用再写 `bot_open_id`（用该应用凭据调官方 `/open-apis/bot/v3/info` 查），服务才分得清 @ 的是哪一个；没写的次要机器人在群里认不出 @ 的是不是它，不会把话送进成员。飞书 open_id 按应用隔离：次要应用可写 `owner_open_id`；没写时服务用这个应用的租户凭据，按主人的 `owner_union_id`（没有再按 `owner_user_id`；两个都没配就先用主应用查出来）换该应用下的主人编号，查到后缓存进实例状态（`state/feishu-owner-open-ids.json`）。缓存认 `app_id`、`owner_open_id`、`owner_union_id`、`owner_user_id` 的指纹，任一变了自动失效重查，不用手清；再久最多信 7 天，过期自动重查。查询失败后 600 秒内不重查（配置变了立即重查）；要马上重查就删掉这个状态文件或重启服务。凭据只经标准输入给网关，不写日志；同一应用不要超过 50 条长连接 |
| `channels.wecom.enabled` | `false` | 收企业微信消息，见 [wecom.md](wecom.md) |
| `channels.wecom.owner_userid` | 启用企微时必填 | 主人的企微 userid，从日志 `recv` 行看 |
| `channels.wecom.credentials` | `wecom-cli` | 机器人凭证来源：`wecom-cli`（读 `wecom-cli auth init` 存的）或 JSON 文件路径 |
| `channels.wecom.stream_reply` | `true` | 布尔开关，控制企微聊天回复是否走真流式分片推送：默认 `true`，边生成边更新同一条回复；设为 `false` 退回原来的一次性回复（先“思考中”，结束时更新为结果）。流式会话超过 6 分钟过期（846608）时自动把最终全文补推到原会话，不丢字 |
| `channels.app.enabled` | `false` | 启用原生 `app` 渠道，供 `yonty-bot proto` 的 YCP v1 客户端收发消息、审批和渠道配置。`channels.app.owner_id` 缺省 `app_owner`，`channels.app.stream_reply` 缺省 `true`（写 `false` 退回整条 final）；没有协议客户端在线时单向投递会告警并返回未送达。见 [proto.md](proto.md) |
| `cross_im_read` | `false` | 两个渠道都启用时：会话能不能读另一个 IM 的聊天记录。打开要主人确认，见 boundary.md |
| `tasks.enabled` | `true` | 长任务开关，见 tasks.md |
| `tasks.default_agent` | 没有 | 缺省智能体的正式名字（`claude`、`agy`、`devin`、`pi`、`zcode`）。写了就由配置定，主人不能用 `/agents use` 改；不认识的名字在 `/status` 报配置错，解析时忽略 |
| `tasks.agents_order` | `["claude","agy","devin","pi","zcode"]` | 没配缺省智能体时按这个顺序找第一家可用的。写了但漏掉几家，漏掉的按这个缺省顺序接在后面；不认识的名字在 `/status` 报配置错，解析时忽略 |
| `agents.blocked` | `[]` | 本机禁用的智能体 CLI 名单，列表或逗号分隔字符串；同时支持兼容写法 `tasks.agents.blocked` 和环境变量 `YCP_BLOCKED_HARNESSES`。名称不区分大小写，别名、程序名、软链自身文件名和 `realpath` 后的文件名都参与核对；被禁用的一家不探测版本、不查模型、不起子进程，派活和 `bot.chat.send` 按策略拒绝。见 [proto.md](proto.md) |
| `tasks.root` | `~/work/.bot-tasks` | 任务工作树放哪（按服务名分子目录）。不能在实例目录里 |
| `tasks.stream_keep_days` | `30` | 终态任务的原始运行日志在压缩包 `stream.log.gz` 里按轮保留多少天；过期的前轮从压缩包前面剪掉，全部过期才删压缩包，`stream.summary.json` 里的复盘和花费摘要永久留。`0` 是压缩后不保留原始日志 |
| `tasks.resources` | 见说明 | 按资源放行：`floor_gb` 1.5、`floor_pct` 10（可用内存底线取两者较大）、`pressure_pct` 20、`max_units` 8（单元总数上限）、`freeze_gb` 0.75、`freeze_pressure_pct` 60（可用低于 `freeze_gb` 或内存压力超过它就冻结一个单元）、`thaw_after_s` 60（冻满多久才解冻）、`thaw_margin_gb` 0.5 和 `thaw_pressure_pct` 40（可用回到 `freeze_gb` 加这个余量、压力不超过它才解冻）、`freeze_settle_s` 90（冻一个后至少等这么久、内存没见好才冻下一个）、`freeze_max_min` 20（冻满这么久就停掉单元，按中断交回）、`default_build_gb` 4、`default_light_gb` 1、`build_roles` `["开发","排查","验收"]`。见 tasks.md 第 1 节 |
| `tasks.approval_hours` | `24` | 权限请求多久没人定就自动拒绝并挂起（读权限申请按它自己的有效期） |
| `channels.feishu.cards` | `true` | 权限请求、`/help`、成员和项目名单发成飞书卡片，并收自定义菜单的点击。要在开发者后台订阅 `card.action.trigger`（按钮）和 `application.bot.menu_v6`（菜单），见 [feishu-menu.md](feishu-menu.md)。没订阅按钮事件或接收进程没起来时，卡片内容发文字；没订阅菜单事件时，菜单点不出东西。gateway 传输时由共享网关一并接收；lark-cli 传输时两个接收进程各自独立 |
| `tasks.wait_block_min` | `60` | 等回复的任务最多挡同一件事的排队多少分钟；过了让排队的先跑，提醒主控一次 |
| `tasks.identity_fallback` | `"auto"` | 命令行认不出调用方时按环境变量兜底（兜底的不带主人身份）。`auto`：没有 systemd 的机器才开。测试实例写 `true`。见 boundary.md |
| `tasks.walk_max` | `1000000` | 沙箱放回的每个目录最多看多少个文件和目录找私密路径，看不全就不放回或按失败交回。见 boundary.md |
| `tasks.outbox_batch_s` | `3` | 发件箱每个任务一拍最多办多少秒，没办完的下一拍接着 |
| `tasks.outbox_wait_s` | `60` | 沙箱里的命令等服务回执多少秒，等不到不算办成。设备租约那条路（`devices.py`）取 `min(40, 这个值)`，缺省按 40 秒等 |
| `tasks.sandbox_read` / `tasks.sandbox_write` | `[]` | 定时运行的沙箱里额外只读放回、可写挂载的目录（家目录里的 MCP 服务器、构建缓存之类）。见 boundary.md |
| `tasks.agents.zcode` | 没有 | ZCode（配好后，没点名智能体的部分开发小活由自动选交给它，见下“智能体的权限跟成员走”）：`cmd`（启动器命令，要自己处理 `--box 文件 --model --reasoning -- CLI参数`）、`read`（沙箱里只读放回的目录）、`write`（可写的构建缓存）、`env`、`model`、`effort`、`trial`（自动选先试几个，默认 10）、`min_pass`（自动选的一次通过率低于它就先不派，默认 0.7）、`max_min`（一轮最多几分钟）、`max_requests`（默认 200）。见 [tasks.md](tasks.md) |
| `tasks.agents.agy` | 不写：装好并登录就自动发现（见下面“智能体自动发现和模型清单”）；写 `false` 是主人关掉 | Antigravity CLI（`agy`），只在派活点名 `智能体: Agy` 时用：`bin`（默认 PATH 里的 `agy`）、`model`（`agy models` 里的 ID，如 `gemini-4-hydrogen-low`）、`tools`（额外放行的 agy 工具名，默认只放 shell 和读写改文件）、`read`/`write`（服务验证沙箱里只读、可写的目录）、`env`、`max_min`、`max_requests`（默认 200）、`transport`（`acp` 或 `stream-json`；新实例样例写 `acp`，老实例没写这项仍按 `stream-json`，升级不换传输）。边界见下。模型名自带思考档的（`gemini-4-neon-high`，见 `agy models`）以模型名为准，不再加 `--effort` |
| `tasks.agents.pi` | 不写就不用（Pi 不自动发现）；样例里是填法示例，换成真的才用 | Pi 编程智能体（npm `@earendil-works/pi-coding-agent`），接便宜的第三方模型当力工，只在派活点名 `智能体: Pi` 或 `/model 主控 pi` 时用：`bin`（pi 的 `cli.js`）、`model`（`提供方/模型 ID`）、`providers`（原样写进 Pi 的 `models.json`，每项写 `baseUrl`、`api`、`apiKey`（key 写 `"$变量名"`）、`models`（每项 `id`、`reasoning`、`cost` 的 `input`/`output`/`cacheRead`/`cacheWrite`））、`env`、`env_file`（放 key 的文件，`变量=值` 一行一个）、`read`/`write`、`max_min`、`max_requests`（默认 200）。边界见下 |
| `tasks.agents.devin` | 不写：装好并登录就自动发现（见下面“智能体自动发现和模型清单”）；写 `false` 是主人关掉 | Devin CLI（主人自己登录的 Devin 账号），只在派活点名 `智能体: Devin` 或 `/model 主控 devin` 时用：`bin`（默认 PATH 里的 `devin`）、`model`（`devin models list` 里的名字，思考档和速度写在名字里：`swe-2-1-max`、`swe-2-1-high-lightning`）、`tools`（额外放行的 Devin 工具名，默认只放命令、读、写、改文件）、`read`/`write`、`env`、`max_min`、`max_requests`（工具调用次数，默认 200）。边界见下；`cloud`（云端会话，默认关，见下面“Devin 云端会话”） |
| `tasks.models` | `["haiku", "sonnet", "opus"]` | 派活能用的模型别名（有验证命令的开发活由服务定）；派活 `--model` 写了名单外的就走全局默认。思考档固定为 low/medium/high/xhigh/max |
| `tasks.model_policy` | 见说明 | 服务自动定档和升档的策略。缺省值和以前写死的逐项相同，完整样例见 app/config.example.json；写错不拦启动：`/status` 和启动报哪个键错，这一段整段按内置缺省处理，改好后重启服务。`tiers`：档位链，1 到 4 档，每档 `{"model", "effort"}`，模型要在 `tasks.models` 里（别名不分大小写，这一段里到处写的模型名都先按小写算）；缺省 `sonnet medium → opus medium → opus xhigh`，验证没过两次或被退回两次升一档，到顶不再升。`auto_roles`：这些角色的模型由服务定（本机跑、有验证命令的从第一档起步），缺省 `["", "开发"]`；只管服务定不定模型，不授权角色。`cap`：会话或角色模板写的思考档的封顶，缺省 `{"sonnet": "high", "opus": "medium"}`：高于封顶的降到封顶，`xhigh`、`max` 只在档位链顶端的模型上照写。`opus_start`：`allow_roles`（缺省 `["评审"]`）里的角色手写了 `opus` 才照写，别的角色改成 `fallback`（缺省 `sonnet high`）；这个名单只管手写 opus 留不留。`craft`：派活写了“画面:”的活从哪起步，缺省 `opus medium`；写明 `keep_efforts`（缺省 `["xhigh", "max"]`）里的档不盖掉，跟 `cap` 同一个规矩：起步模型是档位链顶端的模型才照写，不是的话按 `cap` 封顶，`cap` 里没这个模型就用起步档。画面活起步只在 `craft.model` 同时在 `tiers` 和 `tasks.models` 里时才另起，所以只改 `tiers` 要留意：新链里没有 `craft.model`（缺省 opus）时画面活起步不生效，画面活按普通活走（自动定档的角色从第一档起步，别的角色按手写的走），配置体检不报这一条；要画面活从哪起步，把 `craft.model` 也写成新链里的模型；`craft_skip_roles`（缺省 `["评审"]`）里的角色不做画面活起步，照自己写的走。`auto_up_skip_roles`（缺省 `["评审"]`）：这些角色验证没过、被退回也不自动升档，别的角色可以升一档。手写 opus 留不留、画面活起不起步、能不能自动升档是三件事，各看各的键，改一个不带另外两个。`escalation_budget`：升档时检查点按 `tasks.budget_default` 续一段，升到 xhigh 再乘 `xhigh_factor`（缺省 2）；旧配置里的 `model` 键不报错，但不再参与计算。不进配置的边界：云端任务不自动升档、不换人；角色的起步模型只在 `实例/roles/<角色>.md`，这一段只管服务自动定档和升档 |
| `tasks.auto_assign` | 不写 | 自动选智能体（没点名的开发小活交给便宜智能体）的 `candidates`、`roles`、`front_pattern`、`risk_pattern`、`risk_above`、`infra_stop`、`lead`。现在只校验形状，写了不生效：自动选仍按内置规矩，读它的改动另发；写错照样在 `/status` 报，不影响别的配置 |
| `tasks.accept_agent` | `claude` | 独立验收用哪家 Agent 的实例缺省；项目可在 `state/projects.json` 单独设（见下面“成员往下带团队的护栏”） |
| `tasks.relay` | `true` | 任务的完成、提问、失败先交给派活的那个会话（主控）处理，再由主控对人汇报；`false` 就原话直发 |
| `platforms.codeup.token` | 不写 | `tasks.py mr` 给 Codeup 建合并请求、以及 `tasks.py fetch` 取云效（Codeup）HTTPS 仓库（含其合并请求链接）用的主机个人令牌文件（新键）：写了它就不再看旧键 `tasks.codeup_token`；取仓库时授权过后由服务自动带上这个令牌，令牌不进任务。项目级密钥覆写优先：主人在主机上执行 `python3 tasks.py secret set <项目> codeup_token`（值走标准输入）后，这个项目取仓库、查合并请求和建合并请求都优先用项目自己的 `codeup_token`，优先于主机 `platforms.codeup.token`，项目没配才回退这里的主机令牌；项目密钥文件损坏、权限过宽或软链等失败关闭，不回退主机令牌。`platforms.codeup.enabled=false` 时关闭云效平台接入及自动带令牌。`platforms.codeup.api` 同理，不写是云效 OpenAPI 的地址 |
| `platforms.codeup.git_user` | `oauth2` | 随 `platforms.codeup.token` 带令牌时 HTTP Basic 用的用户名，不写或空白是 `oauth2` |
| `platforms.codeup.proxy` | 空串（直连） | 云效（Codeup）的按域代理，同时作用于两处：云效 **OpenAPI 调用**（`tasks.py mr` 建草稿合并请求及 `mr_refs` 查合并请求源/目标分支），以及宿主机 **`tasks.py fetch` 克隆/拉取云效 HTTPS 仓库**（含其合并请求链接；经 `http.https://codeup.aliyun.com/.proxy` 按域注入，只给和这个来源一字不差的默认端口 HTTPS 地址——GitHub、别的域名、非默认端口、SSH/SCP 写法都不带，也不影响任务外的手工 `git push`）。支持 `http://`、`socks5://`、`socks5h://`（仅支持这三种，`https://` 代理不行）；账号密码按 URL 百分号编码写（如 `@` 写 `%40`）；不改全局代理，也不影响其他平台与 IM。配置不合法或代理连不上、超时、认证失败时，报错只说原因和这个配置项，不回显代理地址、账号密码和令牌；`mr_refs` 因代理失败时回执指向 `platforms.codeup.proxy` 这一层和检查步骤，不标成“Codeup 原话”，也不怪个人令牌 |
| `platforms.<平台>.enabled` | `true` | 代码平台开关（平台名如 `github`、`codeup`）。写 `false` 时该平台不按同组织直接放行任务取项目外仓库；云效平台（`platforms.codeup.enabled=false`）同时关闭云效平台接入及 `tasks.py fetch` 取云效 HTTPS 仓库时自动带令牌 |
| `tasks.codeup_token` | `~/.config/codeup/token` | 旧键，等价于 `platforms.codeup.token`；两处都写时新键优先 |
| `tasks.heartbeat_min` | `30` | 飞书任务多久没动静发一次心跳；`0` 关闭。企微不发 |
| `tasks.budget_default` | `20` | 普通任务没明写 `--budget` 时的检查点（美元当量）。到了检查点任务停下交回主控，主控可用 `tasks.py instruct --task 短名#N` 说“继续，预算加到 X”。负责人任务不设单任务检查点 |
| `tasks.project_alias` | `{}` | 项目短名的别名：`{"仓库路径": "短名"}`，路径可以写 `~`。没配的仓库用目录名小写。短名决定任务编号 `短名#N` 和分支名 `bot/<短名>-<N>-<月日>`，建任务时定下，之后改别名只影响新任务。见 tasks.md 2.1 |
| `tasks.quota_alert` | 见左 | 订阅额度提醒：`five_hour` 是 5 小时窗口用量到多少提醒（0.85）；`five_hour_pace` 是 5 小时窗口“已用比例 ÷ 已过时间比例”到多少提醒（1.5，用量到 25% 才算，0 关）；`seven_day_pace` 是 7 天窗口的同一个比（1.1）；`plan_usd` 是方案没写 `预算:` 时花到多少美元当量提醒（30，0 关）。都只私聊提醒主人，不停活 |
| `tasks.quota_pause` | 0.95 | 任一额度窗口用到多少就暂停所有 Claude 任务，刷新后自动接着干；0 关掉 |
| `tasks.sibling_warm_min` | `55` | 同一件事的负责人会话多少分钟内用过（提示缓存 1 小时内还热），新任务就分叉接着它 |
| `tasks.sibling_max_ctx` | `150000` | 上个会话的上下文超过这么多 token 就不再接着，新开会话读档案 |
| `tasks.compact` | 见说明 | 缓存过期前压缩：上下文到 `min_ctx`、闲置满 `idle_min` 分钟（不满 60）时压一次。代码整段缺省是 `{"idle_min": 50, "min_ctx": 120000}`；配置里写了 `compact` 但没写 `min_ctx` 时按“省下的冷启动重写大于压缩花费”算，约 8.9 万。只压等人回话的任务、还没到换新时间的聊天会话和旁听会话。`min_ctx` 写 0 关掉。别的时候交给 CLI 自己的自动压缩 |
| `tasks.tree` | 见说明 | 任务原件包（`[来龙去脉]`）和云端项目规矩节选的预算，只写要改的项，缺的用缺省：`head_chars` 2000（本机原话块的总字数，0 不带这一块）、`cloud_chars` 4000（云端原话块，0 不带）、`cloud_rules_chars` 2400（云端项目规矩节选总量，0 不带）、`rules_prompt_chars` 1200、`rules_shared_chars` 600、`rules_flow_chars` 600（云端常驻提示词、守则共享节、工作流各自的节选上限）、`item_chars` 200（其余原话每条最多留多少字）、`path_items` 10（沿途追加最多带几条）、`report_chars` 600（重做报告最多留多少字）、`entry_chars` 400（条目预算，当前代码只认这个键，暂未使用）、`session_residue_chars` 6000（成员会话残留提示的字数上限）。见 [architecture.md](architecture.md) |
| `updates.enabled` | `true` | 每天查新版。主人私聊 `/updates` 看和控制；`/updates off` 之后底层 Agent 程序的新版也只提醒、不自动换（见下面“Agent 程序的版本和更新”） |
| `updates.auto_patch` | `false` | Yonty Bot 自己的补丁版（只变 z）要不要空闲时自动升：开了才升，走的是 `/upgrade` 同一条路（先跑全量测试，新服务起不来就回滚），同一版只自动试一次，升完或没成都私聊你。有人工步骤的版本、小版本和大版本照旧只提醒。`lark-cli`、`wecom-cli`、`mcporter` 的补丁版不受这个键管，照旧自动装 |
| `updates.issue_repo` | `DwDestiny/yonty-bot` | Agent 程序更新自测没过时，议题草稿提交到哪个仓库（`owner/repo`）。改成空串是不要仓库，只给草稿、主人自己贴 |
| `updates.guard_model` | `haiku` | Claude Code 换新版前“护栏自检”那一轮用的模型（真跑一轮，花一点额度）：缺省用便宜的 haiku |
| `updates.ci_check` | `ci-ok` | `/upgrade` 核目标提交 CI 时必须为 `success` 的汇总检查名；`skipped`、`neutral`、只有无关检查成功、或只有外部 commit status 成功都不算绿。目标提交若有 `v<版本>` 标签指向它，且该标签对应非草稿、非预发布的正式 Release，按已经验证处理 |
| `decide` | 关 | 决策点。没写 `backend` 时 jev 钥匙在就用 jev、不在用 `rules`（本机规则，不联网）；字段、钥匙、退回和费用见下面“decide”一节 |
| `tasks.stuck_min` | `40` | 本机任务多少分钟没有任何动作（没调工具、没输出、进程 CPU 平均不到 5%）算卡住：叫它的上级处置，15 分钟没动静再叫一次，120 分钟没人管才停；`0` 关闭 |
| `tasks.relay_max` | `10` | 一个任务最多自动多跑几轮，任务回报转的指令、成员和投递轮里交的任务指令、派活共用这一个上限（没开工、排着队的补充不算；主人说句话重新数）。代码默认值是 10（`app/bridge.py` 的 `RELAY_MAX`，`app/tasks.py` 的 `steer_block` 用同一个数）；到了上限，新活要人来派 |
| `tasks.verify_retries` | `2` | 派活写了 `--verify` 时，验证没过最多退回返工几次 |
| `tasks.verify_timeout_min` | `20` | 验证命令跑多久叫上级处置（不停；120 分钟没人管才停）。云端任务的复跑到点直接停 |
| `webhook` | 关 | 外部事件入口：`listen`、`sources` 等，见下面“webhook”一节和 [webhook.md](webhook.md) |
| `retro.causes` | 内置分类 | 返工原因的分类，见下面“retro.causes”一节 |
| `retro` | 关 | 每周复盘：`enabled`、`weekday`（0 周一，默认 6 周日）、`hour`（默认 20）、`days`（默认 7）、`min_tasks`（默认 5，少于就不跑）。没标原因的返工让 sonnet 标，再让 opus 写分析私聊主人，两次都不带工具；只给建议，不改配置。`/retro [天数]` 看数据，不花钱 |
| `feishu_tasks.board.retro` | `false` | 仪表盘表加返工字段，先在表里建好：思考、返工原因、一次过（文本），轮数、返工轮数、验证没过、提问次数、执行分钟（数字） |
| `feishu_tasks.enabled` | `false` | 主人私聊派的活同步成飞书任务，也接主人在飞书任务里的指派。应用要开通机器人身份的 `task:task:read`、`task:task:write`、`task:comment:read`、`task:comment:write`，并订阅 `task.task.update_user_access_v2`（长连接）。没开通每 10 分钟再试。`feishu_tasks.board` 写 `base`（多维表格 token）和 `table`（表 ID）时，每个任务同步成表里一行，见 [tasks.md](tasks.md)；`retro` 见下一行 |
| `tasks.cloud.environment_id` | 空 | Claude 云端环境 ID（`RemoteTrigger` 列出的 `env_…`）。空着就没有云端执行 |
| `tasks.cloud.timeout_min` | `180` | 云端任务多久没交结果算中断 |
| `tasks.cloud.models` | 内置 | 别名到云端模型 ID 的映射，默认 haiku/sonnet/opus 5.5 |
| `chat_max_turns` | `60` | 聊天一轮最多走多少步。到了不硬停，再给 4 步让它把剩下的派成任务；`0` 不限。步数由 Claude Code 自己数，按每条消息算（主控私聊的常驻进程里也一样，见 `chat_keepalive_min`）；到了就关掉常驻进程，收尾另起一个进程接着这个会话 |
| `service_name` | `fcb-<目录名>` | systemd 服务名 / launchd 标签后缀 |
| `persona` | `work` | `work` 工作分身 / `personal` 私人助理 |
| `style` | `veteran` | `veteran` / `tsundere` / `warm` / `minimal`，对应 `app/rules/style-*.md` |
| `rules_file` | `rules.md` | 守则文件名 |
| `rules.shared` | `["隐私和安全", "安全底线"]` | 守则里哪些 `##` 节要带进成员和任务会话（5.0 起它们不再带守则全文）。按标题原样取，运行时抽，改了守则下一个会话就变；一节都没抽到时只带准则，决策日志记一条“守则共享节”。和 `rules_file` 并存，老实例没写照默认 |
| `workdir` | `~` | Claude 会话的工作目录，不能是实例目录 |
| `add_dirs` | `[]` | 额外可读写的目录（`--add-dir`），例如知识库 |
| `permission_mode` | `auto` | 无头会话的权限模式 |
| `identity` | 见 boundary.md | lark-cli 身份策略：`owner` 默认 `user_no_speak`，`others` 默认 `bot_read_im`，取值见 [boundary.md](boundary.md) 第 3 节 |
| `private` | 见 boundary.md | 私密路径和搜索排除：`paths` 正则/字面路径列表，`search_roots` 知识库搜索根（每项 `root`、可选的 `exclude`），见 [boundary.md](boundary.md) |
| `credential_paths` | `[]` | 额外的代码平台凭据路径。代码缺省是空列表（样例里写了 `~/.config/codeup`、`~/.git-credentials`；家目录下的凭据清单另内置在 `app/wfpath.py` 的 `CREDENTIAL_HOME_NAMES` 里）。机器人的所有会话（含主人的）都不能直接读，Read 进拒绝表，Bash 由 `git_guard` 拦；建合并请求只能走 `tasks.py mr` |
| `deny_extra` | `[]` | 额外的权限拒绝规则，格式同 Claude Code settings |
| `allow_extra` | `[]` | 额外的放行规则，只写进实例的 `claude-settings.json`，不碰用户级配置。auto 模式下命中的命令不再交给自动判断（用于机器人该自己做、却总被自动判断拦的窄操作，例如删草稿 Release）。括号里 `*` 前至少 8 个字符，太宽的规则生成时直接报错；拒绝规则仍然优先。放行对所有会话生效，按人限制靠钩子。规则按字面匹配命令：用 shell 变量或循环拼出来的命令匹配不上，要逐条写全 |
| `context.enabled` | `true` | 是否带前文 |
| `context.max` / `topic_max` | 20 / 50 | 群聊或私聊最多几条；话题里最多几条 |
| `context.group_window_h` / `p2p_window_h` | 2 / 24 | 只取这段时间内的消息 |
| `context.max_chars` | 400 | 单条前文截断长度 |
| `context.read_as` | `user` | 读前文用的身份。`bot` 读不了群历史 |
| `context.log_chars` / `log_keep` | 4000 / 60 | 会话记事：服务给主控看过的每条消息原文最多留多少字、一个会话最多留几条。转交时按它记来由（原件包的“来由”一节），见 [tasks.md](tasks.md) |
| `ambient.enabled` | `true` | 允许旁听。开了也只对主人用命令加进白名单的群生效，默认没有群 |
| `ambient.command` | `/listen` | 主人在群里 @ 机器人发 `/listen on` 打开、`/listen off` 关闭、`/listen status` 或只写 `/listen` 查看 |
| `ambient.poll_seconds` | 40 | 多久拉一次白名单群的新消息 |
| `ambient.quiet_seconds` / `max_wait_seconds` | 25 / 180 | 群里安静多久后整批处理；最多攒多久 |
| `ambient.max_batch` | 30 | 一批最多几条 |
| `ambient.cooldown_min` | 10 | 插话后多久内不再主动插话 |
| `ambient.rotate_turns` | 40 | 旁听会话处理多少批后换新会话 |
| `prime` | `true` | 固定开场白，见 cache.md |
| `mcp_open_to` | `[]` | 哪些 MCP 服务器同事触发的会话也能用。默认全部只给主人本人触发的会话（`hooks/mcp_guard.py` 拦） |
| `disable_mcp` | `false` | `true` 一个 MCP 都不挂（`--strict-mcp-config`）。默认照用户级配置挂，并等连上再开工，见 cache.md。1.2.x 的 `mcp_servers` 不再用，写了只在启动日志里提醒 |
| `command_guard` | `[]` | 按命令文字限制哪些会话能跑某类 Bash 命令（`hooks/command_guard.py`）。每条 `{"match": 正则, "allow": [...], "why": 原因}`，`allow` 可写 `owner_private`、`owner`、`owner_task`、`task`、`anyone`。用于把 MCP 换成命令行（如 `mcporter`）后照样按人限制。只挡正常使用，挡不住存心绕过；凭据文件另放进 `credential_paths` |
| `p2p_idle_hours` | 6 | 私聊闲置多久开新会话 |
| `group_idle_hours` | 2 | 群里（不在话题中）闲置多久开新会话 |
| `max_parallel` | 3 | 同时跑几个 Claude 会话 |
| `claude_timeout_min` | 40 | 单条消息最长处理时间 |
| `chat_command_timeout_min` | 5 | 主控聊天一轮里单条 shell 命令最长跑多久。超时服务停掉这一轮并提示转交后台任务；已经后台化并返回结果的命令不算 |
| `chat_keepalive_min` | 15 | 主人和主控的私聊里常驻一个智能体进程（Claude 走流式输入，agy ACP 走 `--keepalive` 外壳）：来一条消息往它的标准输入写一条，读完这一轮的结果进程留着等下一条，省掉每轮冷启动；闲置这么多分钟收掉，下一条按会话号冷起（Claude 用 `--resume`，agy 走 `session/load` 或 `session/resume`）。只做主人私聊：Claude 与 agy ACP 都会复用常驻进程，其余智能体和群聊、旁听、同事私聊仍按单轮进程跑；全实例最多 2 个，机器可用内存低于 2GB 不留。会话换新（`/new`、换模型、压缩、闲置轮换）、守则或设置文件变了、服务停或升级时都会收掉；进程在等的时候死了、写不进去、程序不认流式输入，这一条按一轮一个进程重跑，不丢消息。写 `0` 关掉。每轮的步数上限（`chat_max_turns`）和用量都照智能体自己报的记：一个进程连着跑多条消息，步数按每条消息算，不累计 |
| `processing_emoji` | `OnIt` | 处理中表情 |
| `delivered_emoji` | `DONE` | 直达送到了：给你那条消息加的表情回应（飞书的 emoji_type） |
| `new_session_commands` | `["/new"]` | 私聊里发这些词开新会话 |
| `timezone` | 空（跟运行机器的系统时区） | 定时任务、时间显示和交给智能体的 `TZ` 用的 IANA 时区，如 `Asia/Shanghai`、`UTC`。新建实例时 scaffold 会把探测到的系统时区写进来；不写或写空才按系统，取不到用 `UTC` |
| `devices` | `[]` | 设备列表。每项 `name`、`match`（调用命令的正则，开头写 `^`；命令里任何一个词的位置都会试着匹配，套着、拆开的写法见 boundary.md）、`reset`、`release`、`idle_max_min`、`mcp`（这台设备的 MCP 服务器名，按它查参数）。模板为空，设备名是实例配置，见 boundary.md 4.1 |
| `irreversible` | 见 app/config.example.json | 不可逆命令的正则。有没取的追加指令时 `irreversible_gate` 拦它们 |
| `owner_read_transcripts` | `false` | 仅显式设为 `true` 时，主人私聊主控会话可只读本机 `agy`/`claude` 会话记录 `transcript.jsonl`；凭据/写入/非私聊仍一律硬拦。默认 `false`（失败关闭） |
| `schedules` | 见说明 | `max_run_min` 120（一次运行从开工算起最长分钟数，续跑的轮次合起来算）、`fail_pause` 3（连续失败几次暂停）、`min_wake_min` 5（探针过线时两次叫醒最短间隔，自定节奏的用它自己的下限）、`probe_timeout_s` 60、`probe_mem_mb` 1024（探针的超时和地址空间上限）、`tick_wait_s` 3（到点处理在单独线程，任务线程最多等它这么久）。见 schedules.md |
| `routing` | `{"talk_min": 30, "fast_path": {"max_chars": 20}}` | 路由：“对话中”（`/talk 成员名`）多久没说话过期，分钟；短消息快速路径的字数上限。见 architecture.md、members.md |
| `team` | 见说明 | 组织规矩：`max_parallel` 4（每个项目同时几个任务），`max_tasks` 8（一个版本最多几项：负责人加另开的，做完的也算，评审不算；3.18 及以前登记的老方案按没做完的开发任务数算，另加收口、评审两个；超过就退回），`max_reviews` 2（每个方案的评审轮数，再多要主人同意），`brief_check` true（开发、排查活的任务书要有“已核实、边界、验收、交回”，缺了退回），`workflow` 空（缺省工作流，项目没单独设时用：写 `内置`/`版本负责人` 或你自己的 skill 目录、`.md` 路径，自定义路径按逐级打开确认过的绝对路径和安全边界检查。项目设 `无` 就是不要闸门；项目和 `team.workflow` 都没设就没有闸门。自定义工作流会关掉 `max_reviews`、`brief_check` 和版本那几条检查。项目自己的闸门用 `tasks.py project --do set --workflow …` 改；细节见 [workflow.md](workflow.md)） |
| `tasks.resources.default_small_gb` | `2` | 方案里的任务没有同类历史时，开工估算按多少 G |
| `event_recording.enabled` | `false` | 打开后在渠道入口按形状录下收到的事件（飞书共享网关、lark-cli、企微），存到实例 `state/event-shapes.jsonl`：结构和键留着，正文和名字换等长占位，ID 换稳定假值，不写事件内容日志、不存真值；写不进去会停录并在 `/status` 说明，消息收发不受影响；用 `scripts/export_event_shapes.py` 去重导出并再扫一遍疑似真实值。这是隐私开关：只认布尔 `true`，字符串、数字都当关。<br>When enabled, record incoming channel event shapes (Feishu gateway, lark-cli, and WeCom) in `state/event-shapes.jsonl`: structure and keys are kept, text and names become same-length placeholders, IDs become stable fake values, and no real values or event-content logs are written; if recording cannot write, it stops and `/status` says so while message handling continues; use `scripts/export_event_shapes.py` to deduplicate and scan again before export. This privacy switch only accepts boolean `true`; strings and numbers are treated as off. |
| `event_recording.max_bytes` | `8388608` | 单个事件形状录制文件的字节上限（默认 8 MiB）。活动文件写到上限后顺次轮转成 `event-shapes.jsonl.1`、`.2`……；必须是正整数，写坏按默认。<br>Maximum bytes in one event-shape recording file (8 MiB by default). When the active file reaches the limit it rotates in order to `event-shapes.jsonl.1`, `.2`, and so on; it must be a positive integer, otherwise the default is used. |
| `event_recording.rotate_files` | `1` | 保留几份轮转文件（不含活动文件）。轮转不覆盖旧文件；保留位置也都满了就停录并在 `/status` 提示，总占用最多 `(rotate_files + 1) * max_bytes`。导出或手工清理出轮转位置后，下一条事件会自动继续录；必须是非负整数，写坏按默认。<br>How many rotated files to keep, not counting the active file. Rotation never overwrites old files; when all kept positions are full, recording stops and `/status` says so. Total use is at most `(rotate_files + 1) * max_bytes`. After export or manual cleanup frees a rotation slot, recording resumes on the next event; it must be a non-negative integer, otherwise the default is used. |
| `delivery` | 见说明 | 投递：`max_hops` 3、`owner_max_chars` 300、`other_max_chars` 2000、`dedup_min` 30、`progress_gap_min` 10、`progress_max` 5、`owner_per_10min` 4、`owner_per_hour` 12、`pingpong_max` 3 和 `pingpong_min` 10（同一对智能体 10 分钟内来回 3 次后交给主控）、`merge_s` 120（同一发送方发给同一目标，离上次送不到这么多秒就等着合并）。见 architecture.md |

测试和验证用的内置假 IM 配置在 `channels.fake`：`enabled`、`owner_id`、`cards`、`reactions`、`history`、`fold`、`async_send`、`fail_next`、`stream_reply`，只给验收和验证用，普通实例不要开；见 [guide.md](guide.md)。

`team.workflow` 的版本差异：缺省工作流在 5.0.2 里还不开闸门；5.1.0 起生效，项目没单独设时用它开闸门。项目使用自定义工作流时，`max_reviews`、`brief_check` 和版本那几条检查一起关掉。

注意：旧字段 `tasks.max_running` 和 `tasks.memory_max` 从 2.0 起不再生效：放行改按资源，内存上限随任务估计走。写了只在启动日志提醒一次，可以删掉。

## decide

`decide` 是决策点配置。`enabled` 默认 `false`。`points.ambient` 和 `points.task` 各自写 `off`、`shadow` 或 `on`。总开关打开后，模板里的 `points.ambient: shadow` 才开始判断；模板的 `rules` 后端只在本机判断，内容不外发，配置成外部后端才会发出，发什么见下文。其它字段：`timeout`（秒，`jev`/`openai` 缺省 5，`haiku` 缺省 60）、`threshold`（概率到这个值选第一个选项，缺省 0.3）、`rule`（旁听判断用这段规则当问题，不写用内置问题）、`wake`（旁听时消息里点到这些词一定叫醒）。

### 后端、钥匙和费用

没写 `decide.backend` 时：jev 钥匙文件（`key_file` 指的，或缺省的 `~/.config/yonty-bot/jev-api-key`）在、是普通文件、读得出非空密钥，照旧用 `jev`——老实例兼容，它们之前没写后端就是用 jev；钥匙不在才用 `rules`。新实例的模板明写 `rules`，不走这条。老实例已经写了 `backend` 时，升级和重跑安装向导都不改它。

| `backend` | 判断在哪里跑 | 要什么钥匙 | 费用 |
|---|---|---|---|
| `rules` | 本机规则，不联网 | 不要 | 不花钱 |
| `jev` | Typesafe Jev 接口 | `key_file` | 按接口计费；代码按 2026-11-23 官方价记输入每百万 token 0.042 美元，输出免费 |
| `openai` | `url` 指定的 OpenAI 兼容接口 | `key_file`，还要配 `url` 和 `model` | 按所配服务和模型计费 |
| `haiku` | 主人已登录的 Claude CLI | 不用 `key_file`；要装好并登录 Claude CLI | 用主人 Claude 账号的额度，是否付费取决于 Claude 方案 |

`key_file` 默认是 `~/.config/yonty-bot/jev-api-key`。文件里只放密钥一行。不要把密钥写进 `config.json`，也不要提交进仓库。

后端用不了时，本次判断改用 `rules`：

- `jev` 或 `openai`：钥匙文件不存在、读不出、是空文件，或 `key_file` 写得不对（不是路径，例如写成了数字）。
- `haiku`：PATH 里找不到可执行的 Claude CLI。

服务不报错、不卡住，日志写一行原因。主人的 `/status` 会写清原因：

- `jev` 或 `openai`：“判断后端 X 没配钥匙，现在用本机规则”，并写出钥匙文件该放哪里。
- `haiku`：“判断后端 haiku 没找到 Claude Code，现在用本机规则”。

放好钥匙文件，或装好并登录 Claude CLI 后，下一次判断自动用它。

后端超时或调用出错时保持原有退回：旁听这一次不由 `decide` 截留，仍交给旁听自己的结构化输出智能体；任务打分用任务原来的起步档。异常类名不进 IM。HTTP 401、402、403、429 只私聊提醒主人一次，消息写状态码。

### 决策点和发送内容

`points.ambient`：`off` 不问；`shadow` 只记录；`on` 低于 `skip_below`（默认 0.19）不叫醒。点到机器人、主人名字或 `wake` 里的词一定叫醒。头 20 次抽查按 20% 抽，之后按 5% 抽。抽查满 5 批、漏超过 15% 时自动停用。

`points.task`：`off` 不问；`shadow` 只记录；`on` 记录风险、跨模块、设计和机械化程度。只有 `jev` 后端能一次问多题。起步的模型和思考档按当前统一规则定，出错时用任务原来的起步档。

每批旁听群消息发给后端的内容有：机器人和主人的名字、每条的时分、发送人名字、用户类发送人的 open_id、消息文字。单条前文先按 `context.max_chars` 截断，整批最多 2 万字。守则里“群聊旁听”一节的前 3000 字放进问题。

整批事实先按格式替换密钥类内容（`decide.clean`），再发给后端。手机号、邮箱、IP 不去掉。守则那一节不经过替换，所以别在那一节写密钥。点到机器人或主人名字的批次也会发。

`points.task` 开了（`on`、`shadow` 都算）还会发新任务的标题和完整任务书。内容同样替换密钥类内容，最多 2 万字。

`haiku` 把内容发给 Anthropic。`jev`、`openai` 发到各自配置的地址。`rules` 只在本地判断。关闭：`enabled` 设 `false`，或把对应的 `points.*` 设 `off`，然后重启服务。

## 成员往下带团队的护栏（5.0）

写在 `tasks.members`，管成员在任务里建下级（说明见 [members.md](members.md) 第 8 节）；`member add`、临时成员、版本负责人自动建成员都按它查。

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `tasks.members.max_depth` | `5` | 团队最多几层，项目主负责人是第 1 层 |
| `tasks.members.max_subs` | `8` | 一个成员名下在岗的下级最多几个（临时成员建的时候算，退场后不占） |
| `tasks.members.max_total` | `40` | 整个实例在岗的成员最多几个 |

派活闸门、独立验收用哪个 Agent、显式仓库集合和合并留下的旧短名按项目设，存在 `state/projects.json`，用 `tasks.py project --do set --workflow …、--accept-agent …` 改（只有主人私聊这条链能改）。项目的 `workflow` 写“无”是不要闸门，写“默认”或留空回到 `team.workflow` 缺省；自定义路径保存时先解析成真实路径，再对真实路径做一次安全读取并保存真实路径；真实路径里任何一级软链接、硬链接、实例运行态、私密路径、凭据路径、系统目录，或不存在、不是文件、读不了，当场报错不保存。
`state/projects.json` 的项目条目形状：`lead` 是主负责人成员名；`repos` 是显式仓库集合（老条目可以只有单个 `repo`，读取时 `repo` 仍镜像第一个仓库）；`aliases` 是合并后保留的旧短名。`workflow`、`accept_agent` 是项目自己的派活闸门和验收 Agent。合并、挪仓库、撤销用 `tasks.py project --do merge/move-repo/withdraw`（主人私聊链；不带 `--confirm` 只预演），合并后任务、定时、外部触发记录里的项目名和编号不改写。

`tasks.accept_agent` 是实例的缺省，不写是 claude；实际验收按 `agents --do default --purpose accept` 选同时具备 `structured_output` 和 `no_tools` 的一家，派之前再核一遍；点名的这家没有声明 `no_tools` 时不派、也不换成别家；没有能派的一家时明确记为“未做”。

## 成员的 token 策略（4.0）

写在 `tasks.agents.<名字>.token`（`<名字>` 是 claude、agy、pi、devin、zcode），改一个 Agent 的默认；成员自己的用 `tasks.py member --do set --token "键=值 ..."` 覆盖。只管成员的任务，不是成员的照旧按 `tasks.sibling_warm_min`、`tasks.sibling_max_ctx`。说明见 [members.md](members.md) 第 5 节。

| 键 | Claude 默认 | 意思 |
|---|---|---|
| `warm_min` | 取 `tasks.sibling_warm_min`，默认 `55` | 上次用过多少分钟以内算缓存还热，接着用 |
| `max_ctx` | 取 `tasks.sibling_max_ctx`，默认 `150000` | 上下文超过它就不接，带着档案新开 |
| `cold_ctx` | `60000` | 缓存凉了，上下文不超过它的照样接着 |
| `compact_window` | `400000` | 传给 Claude Code 的 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`，最小 `100000` |
| `cache_ttl` | `1h` | 传给 Claude Code 的 `CLAUDE_CODE_PROMPT_CACHE_TTL`：`5m` 或 `1h` |
| `warm_compact` | `true` | 线空闲快到缓存过期、上下文大于 `cold_ctx` 时，服务趁热压一次 |

agy、Devin 没有默认限制，同一段会话续接；Pi、ZCode 这一版不续接。成员和审批记录在实例的 `state/members.json`，成员闲着时收到的留言在 `state/member-mail.json`。

## webhook

外部服务推事件进来用。不写 `listen`，或者 `sources` 是空的，服务不监听。改完重启服务。4.2 起主控可以用 `tasks.py hook` 提来源和公网入口，主人允许了由服务写进 `state/webhook-sources.json`，不用改这里，见 [webhook.md](webhook.md) 第 2、4 节。用法和安全边界见 [webhook.md](webhook.md)。

| 字段 | 默认 | 说明 |
|---|---|---|
| `webhook.listen` | 空 | 监听地址，写 `127.0.0.1:8787` 这样的“主机:端口”。只写 `:8787` 也只听本机。公网地址由主人用反向代理或隧道转进来，不要直接开在公网上 |
| `webhook.sources` | `{}` | 来源表：`{"来源名": {"kind": …, "secret": …}}`。来源名是路径 `/hook/<来源名>` 的最后一段 |
| `webhook.sources.<名>.kind` | `hmac` | 验法：`hmac`（服务自己的写法，给转发器用）、`github`、`x`。写了别的值，这个来源被忽略 |
| `webhook.sources.<名>.secret` | 空 | 老写法，不推荐：`config.json` 后台任务读得到。密钥写在实例的 `state/webhook-secrets.json`（`{"来源名": "密钥"}`），两处都有时用 state 里的。没有密钥的来源被忽略。每个来源一把，不要共用 |
| `webhook.sources.<名>.rate_per_min` | 同 `webhook.rate_per_min` | 这个来源每分钟最多收几次，超了回 429 |
| `webhook.rate_per_min` | `60` | 各来源的默认限流 |
| `webhook.window_s` | `300` | `hmac` 验法的时间窗：时间戳和服务器时间差超过这么多秒就拒收 |
| `webhook.max_bytes` | `262144` | 正文上限（256 KB），超了回 413 |

> **警告**：密钥写在 `state/webhook-secrets.json`，不要写进 `config.json`，见 [webhook.md](webhook.md) 第 2 节。

## retro.causes

返工原因的分类。复盘（`/retro`、每周复盘）、成员的提示、`tasks.py instruct --reason` 的可选值都用这一份。不写就用内置的九类：任务书漏、做错、没做全、交回不实、评审必修、CI没过、环境、需求变、下一步。

```json
"retro": {"causes": {"任务书漏": "任务书没写清边界或验收办法", "做错": "实现或判断有错", "依赖变了": "上游接口或库改了"}}
```

- 写法是 `{名字: 说明}`。名字 1 到 12 个字，只用汉字、字母、数字、下划线；说明是一句话。
- 写了就整份换掉内置的，不是追加。
- “下一步”总会加上：它表示复核、合并、收尾这类正常的下一步，不算返工。别的分类都算返工。
- 有一项写坏了（名字不合规、说明不是文字、整个不是对象），整份不用，退回内置分类，不报错。
- 改完重启服务才生效。

## prompts/：常驻提示词

不在 `config.json` 里，是实例目录下的 `prompts/`。放主人给角色、项目定的长期要求（人设、口吻、做事的偏好），服务开会话时主动带上，不靠智能体自己去读。它和上面表里的 `persona` 字段不是一回事：`persona` 选守则模板（工作分身或私人助理），常驻提示词是你另外写的长期要求。

| 文件 | 给谁 |
|---|---|
| `prompts/角色/<名字>.md` | 这个角色的任务（名字和任务的角色一致，例如 `开发`、`评审`）；主控聊天和旁听用 `主控` |
| `prompts/项目/<短名>.md` | 这个项目的任务和成员 |

- 服务按会话种类拼成一份，存在 `state/prompts/<内容哈希>.md`，内容不变文件名就不变，缓存前缀稳定。主控聊天和群聊旁听（共用 `base_cmd`）：系统准则 + 产品说明总览 + 守则 + 实例里的 `prompts/角色/主控.md`（存在才带，没有就和不带常驻提示词一样；不带项目的常驻提示词）。准则和总览放最前，守则的开头和第一节（身份）不动，硬规矩的节（“隐私和安全”“安全底线”、标题以“红线”开头的）紧随其后：规则文件万一被 agy 按字节截断，先截掉的是办法、风格这些，不是隐私和安全。守则只留每一轮都要守的规矩和一节很短的命令索引（每条命令一句），完整的写法和参数在 `tasks.py docs 主控` 里按需读；成员和任务：系统准则（`app/docs-agent/准则.md`）+ 守则里 `rules.shared` 指定的节 + 成员档案 + 常驻提示词（角色、项目）+ 产品说明清单（主题名和一句话，正文用 `tasks.py docs` 读）。成员和任务不带总览和守则全文，所以汇报频率、做事偏好这类要它们守的，写在常驻提示词里（`tasks.py persona`）。
- 成员和任务的这一份超过 12 KB，决策日志记一条“守则超长”，不拦；agy 的规则文件超过 24 KB，服务不开工（主控用 agy 也一样），原因写在回报里。
- 换智能体之前服务先核对这家的规则文件装不装得下（`/model 主控`、`/agents use`、`/model 成员名`、`member add/set`、`/model 短名#N`、派活）：装不下就不换，回执写清为什么（各节多大）、怎么办，原来的照旧；回执写了“换成”，下一轮就能开工。已经在用的主控因为你后来加长了守则或常驻提示词而装不下时，那一轮回复说清各节多大、怎么精简，不会悄悄换回 Claude，精简好就接着用。核对用的就是开工时实际要用的那一份数据（成员档案、项目的常驻提示词都算）：定时、外部事件、直达对话这类由成员触发的运行，建任务前也核对，装不下就不建，提醒主人时说清原因；派活是建好任务、挂上成员以后再按这条任务核对一次，装不下就跟“接不了”一样改用 Claude。
- 主控（跟你对话的那个会话）和旁听会加载实例里的 `prompts/角色/主控.md`（若不存在则和原来一致），但不带项目的常驻提示词。
- 默认实例（没改守则）里每家智能体的规则文件都不超过 22 KB，给你自己加的留 2 KB 到 agy 的 24 KB 上限（`tests/test_rules_layers.py` 守着）。主控是 agy、规则文件又超过 24 KB 时，`/status` 和升级说明会列出守则各节的字节数，请你精简最大的几节；服务不静默截断。服务每次启动先查一遍（启动体检）：在用的主控和用 agy 的成员的规则文件装不装得下，显式指定的主控、你定的缺省智能体和在岗成员用的那家现在能不能用（没装、没登录、暂停派活……）。有不行的不拦，也不悄悄换智能体，私聊你一次说清为什么、怎么办，同一句话不重复发（`state/rules_alerts.json` 记着说过什么）。
- 智能体改不了这些文件（在权限拒绝表里）。你可以直接改文件，也可以在私聊里让主控改，见 [usage.md](usage.md) 第 15 节。
- 改了以后，新开的会话才带上。已经开着的会话照旧，要生效就开新会话，或等任务换新会话。
- 定时运行在沙箱里跑，`state/` 整个盖掉，只单独放回它要用的那一份拼好的文件，只读。

## state/runtime.json：主控用的模型

主人用 `/model` 给主控定的智能体、模型、思考档存在实例的 `state/runtime.json`，格式是 `{"ctrl": {"agent": "agy", "model": "gemini-4-hydrogen-low"}}`。老文件里的 `pm` 键 5.0 起没人读，留着不影响。没写的项按 `ctrl_chat` 用途的缺省智能体解析；只有 Claude 那家才有开场白和会话压缩，别家续接走各自适配器，压缩到点跳过。不要手改，用 `/model`，见 [usage.md](usage.md) 第 15 节。任务自己的模型记在任务记录里，不在这个文件。

## app/deps.json：系统依赖清单

代码仓里的 `app/deps.json` 列出服务要的系统命令，跟代码一起发版。每项有 `cmd`（命令名）、`why`（干什么用）、`install`（怎么装），可选 `os`（`linux` 或 `darwin`，只在这个系统上要）和 `if`（`feishu`：开了飞书才要）。现在的清单见 [setup.md](setup.md) 第 5 节。

清单里还有一类带 `agent` 的项（5.0，底层 Agent 程序：`claude`、`agy`、`devin`、`pi`、`zcode`）。它们**没有** `cmd`，不算必装的系统依赖，缺了不拦 `/upgrade`；服务只用它们查版本和更新，写法见本页末尾“Agent 程序的版本和更新”。

服务在三处用它：

1. 启动时：缺的写进日志，私聊主人一条“这台机器缺系统依赖”。
2. `/status`：缺的列在“要你处理”的第一条。
3. `/upgrade`：拉到新版本后先查新版本的清单。缺了就不升，当前版本不动，回执写缺什么、怎么装。

## 智能体的权限跟成员走

一家智能体（Claude Code、agy、Pi、Devin、ZCode）能不能接某件活、能不能当某个成员（含主控、负责人）的智能体，只看能力边界：本机装好且可用、没暂停、要结构化输出的用途有这能力、规则文件装得下、要上云端的有云端能力。**不按智能体划仓库和角色**：仓库和读写范围只跟成员（负责人）已批的范围走（见 [members.md](members.md) 的权限请求），没有成员的老路径任务由任务自己的仓库和服务沙箱定。

老配置里按智能体划仓库、角色的两个键 `tasks.agents.<家>.repos`、`roles` 已停用：写了不再生效、不报错；老配置里的这两个键升级时服务会从 `config.json` 删掉（回执里说一声），别的配置不动。`tasks.agents.devin.cloud.repos` 是云端机器要挂哪些 GitHub 仓库，不是权限名单，照旧有效（见下面“Devin 云端会话”）。

## agy（Antigravity CLI）的边界

按 Google Antigravity 官方条款只做允许的事。出处：[FAQ](https://antigravity.google/docs/faq)、[条款第 6 条](https://antigravity.google/terms)、[无头模式](https://antigravity.google/docs/cli/headless)，2026-12-03 读。

- 服务是主人一个人的助理，用的是主人自己的账号做主人的工作，谁派的活都一样。
- 只原样调用官方的无头模式或官方 `agy acp`（ACP v1），不改 agy 本身。
- `transport: "stream-json"` 是原来的传输：提示按官方无头模式的流式输入给（3.31），标准输入写一行 `{"event":"user","message":{"content":…}}`；`transport: "acp"` 走 `initialize → session/new（续接按能力用 session/resume 或 session/load）→ session/set_config_option → session/prompt`，提示只写进 stdin 的 JSON-RPC。两种传输都不把提示写进命令行，本机别的进程从进程表看不到。
- stream-json 只用无头模式文档里列出的参数：`--input-format stream-json`、`--output-format stream-json`、`--model`、`--effort`、`--conversation`、`--dangerously-skip-permissions`、`--sandbox`；旁听、独立验收判断这类零工具单轮另带 `--json-schema`（只作用于最终结果；agy 靠内置的 `finish` 交结果，这一类轮的钩子只放行它，别的工具照旧拒）。ACP 用会话选项设置 Model 和 Thinking level，设置后按返回的选项回读核对；模型或思考档不符就不发提示。ACP 没有结构化输出能力（`agy acp` 不认 `--json-schema`），要 `structured_output` 的用途不会选它。
- agy 用主人本机原本的 HOME 和它自己缓存的登录凭据（官方：“Headless mode uses your cached credentials”）。
- 服务不读、不复制、不另挂 agy 的登录凭据，也不另造 HOME；钩子还拦下智能体读写 `~/.gemini` 的文件工具和明着碰凭据文件的命令。
- 配置只用官方支持的工作区位置：服务把钩子 `.agents/hooks.json` 和守则（含常驻提示词）`.agents/rules/yonty-bot.md` 写进任务工作树，收窄写入这个工作树的 `.git/info/exclude`（精确 `/.agents/hooks.json` 与 `/.agents/rules/yonty-bot.md`），不提交。任务工作树（不含 `chat-ws` 和零工具工作区）现放行经校验的仓库 Agent Skills：合法的 `.agents/skills/<name>/SKILL.md`、`.agent/skills/<name>/SKILL.md`，以及指向工作树真实非软链技能目录的相对软链，其内容与软链目标全部纳入 `agy-agents.json` manifest 与 `YB_AGY_CONFIG_SHA256`，跨轮或 ACP 轮内任何篡改立刻拒收；`hooks.json`、`rules/`、`plugins/`、`mcp_config.json`、`skills.json`、`_agents`/`_agent` 或逃逸软链等非白名单配置，以及 `chat-ws`/上级目录中的外来配置照旧不开工。主控用 agy 时（3.31），每个会话在实例目录 `chat-ws/<会话键的哈希>/` 有一个服务建的工作区，写法一样；钩子日志在 `state/chat-agents/`。agy 会从工作区一路往上读到 git 根目录的 `.agents`（2026-12-03 实测），上级目录里有别人的配置也不开工。
- 守则文件头写 `trigger: always_on`：不写的话 agy 不加载它（2026-12-03 实测）；单个规则文件超过 24 KB 会被 agy 按字节截断（官方规则文档，2026-12-05 实测），所以超过 24 KB 服务拒绝开工，不让它带着被截的守则干活（5.0）；换过去之前就先核对，装不下不让换。
- 服务不动主人全局的 `~/.gemini` 配置，主人自己交互使用不受影响。
- agy 1.5.25 起，钩子自己出错时 agy 放行这一步（以前拦下）。所以 `hooks.json` 里的命令是 `/bin/sh` 外壳 `hooks/agy_hook.sh` 加监管进程 `hooks/hook_supervisor.py`：不用 PATH 里的程序；护栏没起来、中途死掉、超时、输出不是规范 JSON，都重序列化成一行“拒绝”。`/agents update agy` 之后的自检用生产这条命令真跑一轮核对“拒绝”还管用；没配 model 会明说没做自检。
- 工作树里已有不是服务写的 `.agents`、`.agent`、`_agents`、`_agent` 配置时不开工，交回 Claude：另一份同名钩子能关掉服务的钩子（2026-12-03 实测）。
- ACP 的权限不由钩子报告放行：服务每次当场用生产护栏链判这次请求，工具名以 `tool_call` 通知和权限请求两处一致的为准，参数用请求里的完整 `rawInput`，工作区、身份、角色和会话用服务自己知道的值；护栏放行且不改写参数才 Allow。钩子经套接字报来的 `deny` 只作加拒绝（同号或同指纹此后都 Deny），`allow` 只用于展示。每一步工具仍按步号核对，有一步没经过钩子或权限链就停下：任务沿缺省顺序换下一家可用的智能体接手（装了 Claude 时是 Claude，没人可接按 `BLOCKED` 交回），对话轮这一轮不算，告诉主人当前能换的一家。
- 2026-12-03 实测：在这台 Linux 上，`--sandbox` 不限制写工作区外的文件、写家目录和联网，越界只靠钩子里的实例护栏拦，跟本机跑的 Claude 一样。
- ACP 的两条硬限制（2026-12-13 真机核对）：一是续会话不能换工作目录——`session/load`（或 `session/resume`）续的是服务端会话，服务把本轮 `cwd` 带进去它也不挪，工具调用还报上一轮的目录，护栏的“工作目录不一致”核对会拦；所以 agy 走 ACP 时换工作树就不续会话（新开），档案里记一笔，stream-json 每轮进程就在新工作树里起、不受影响。二是 ACP 的权限问答只能放或拒、改不了请求参数，钩子把 shell 改写进 bwrap 的做法在 ACP 下做不了：带范围（读边界）又有 shell 的成员在 ACP 下保证不了 shell 硬边界，建成员和改范围当场拒绝（去掉 Bash 或把 `transport` 配成 `stream-json`），不等到派活才失败。
- 零工具单轮（复盘这类把不可信材料交给模型一次性判断的用途）：`no_tools` 的依据都是官方机制，没有另猜参数。一是官方支持的工作区钩子：PreToolUse 回 deny 能硬拦（2026-12-03 实测），这一轮它拒绝一切工具调用（agy 的钩子继承环境变量，看到 `YB_ZERO_TOOLS=1` 就回“拒绝”，不交给实例护栏判）；二是 `--dangerously-skip-permissions` 只是官方无头模式文档里的可选参数，不传就不自动批准任何工具。官方没有单独的“禁用工具”参数，所以零工具靠钩子兜底：钩子出任何岔子，外壳和监管进程照旧回“拒绝”。工作目录是实例目录外新建的空目录，各级上级目录里有别人的 `.agents` 等配置就不起它。服务进程和任务进程共用同一份读流（`agents.zero_launch`）：边读边判，有一步工具没经过钩子，做完这一步时就杀掉整个进程组，它起的子进程、孙进程一起死，后面的没机会；不守钩子的程序第一步仍可能做成（判出之前它已经跑了）。输出读不懂也当有问题停：JSON 对象之间夹着别的字符、不是 UTF-8、一个事件超过 8 MB 还没完、输出到一半就断，都杀进程组、这一轮按没跑成交回；对象一闭合就判，不等换行。Linux 上被测程序经一个看护进程起（它把自己登记成子收养者）：`setsid` 出去、进程组杀不到的后代，成了孤儿就归它，由它逐个杀掉。杀进程组之前先核对那不是服务自己所在的组，是自己的组就不杀、只按进程号结束被测程序，这一轮按失败交回。判出、超时以后不等管道 EOF（逃出去的后代可能一直攥着管道），最多再等 2 秒就返回。
- 服务只读 agy 的 stream-json 事件，用来展示进度、判断结果，不把 agy 当模型后端去驱动外部的智能体循环。
- 只用主人一个账号，不轮换账号，不在多人之间共享、合用或转卖额度。

## Pi 的边界（3.33）

Pi 没有逐条确认，官方安全文档写明安全边界要靠容器或沙箱（Pi npm 包 1.8.0 随附的 `docs/security.md`，2026-12-04 读）。

- 任务里整个 Pi 进程跑在服务的 bwrap 沙箱里，跟 ZCode 一样：独立 clone，看不到 Claude 的登录态、凭据和私密目录，只能写工作树和它自己的会话目录；验证过了由服务推分支。
- 每次工具调用由服务的扩展 `hooks/pi_guard.mjs` 交给实例护栏。扩展出错、护栏出错、超时都按拦下（2026-12-04 实测：Pi 的扩展抛错时工具不执行）。
- 启动参数：`-ne` 只加载服务的扩展；`--no-approve` 不加载仓库里的 `.pi` 配置；`--no-mcp`、`-ns`、`-np` 不加载 MCP、技能、模板；`--tools bash,read,write,edit` 只给四个工具，别的工具名一律拦。
- 配置目录（`--agent-dir`：`models.json`、守则）每轮由服务重写，文件工具改它由护栏拦（Pi 要在里面写锁文件，不能只读）；key 不写进文件，`models.json` 里写 `"$变量名"`，值从 `env` 或 `env_file` 进进程环境。
- 服务按调用号核对：跑完的工具调用都要有护栏放行的记录；模型不是要的那个、请求次数超了，这一轮停下，任务沿缺省顺序换下一家可用的智能体接手（装了 Claude 时是 Claude，没人可接按 `BLOCKED` 交回）。
- 主控用 Pi 时不进沙箱，跟 agy 一样只靠护栏；配置和会话放在实例目录 `state/chat-agents/` 下。
- 代码和对话会发给 `providers` 里配的第三方模型服务。

## Devin 云端会话（5.0，默认关）

代码会离开这台机器，所以默认关，按成员、按仓库开。配置在 `tasks.agents.devin.cloud`，成员可以用 `tasks.py member --cloud on` 等再收窄：

```json
"devin": {"model": "swe-2-1-max", "cloud": {"on": false, "platform": "linux", "version": "devin-swe21-max", "versions": ["devin-swe21-max"], "repos": ["owner/name"], "gpu": false}}
```

| 键 | 说明 |
|---|---|
| `on` | 总开关，成员的 `cloud`（`on`/`off`）没写时用它。默认关。靠它打开的，成员档案和 `member show` 同样写明在云端跑、在哪个平台（评审成员、带范围的成员的任务本机跑，不写） |
| `repos` | **只有主人列在这里的 GitHub 仓库（owner/name）能上云**。只认这个配置文件；成员的 `--cloud-repos` 只能比它更窄，不能多。仓库要先在 Devin 后台接好 |
| `platform` | linux（默认）、macos、windows。成员可用 `--cloud-platform` 改 |
| `version` / `versions` | 云端的智能体档（ACP 的 `devin_version`，不是本机的模型名）。`versions` 是允许的名单，不写就只有 `version`；成员的 `--cloud-version` 要在名单里。两处都没写时用内置的 `devin-swe21-max`。带 `lightning`（极速，要花钱）或 `free`（免费档，官方不让服务开的会话用）的一律拒绝，写进配置也不开工 |
| `gpu` | 要不要显卡，默认 `false`。开了任务书先让 Devin 用 `request_gpu` 申请 T4（只有 Linux、Windows 有）；申请要主人在 Devin 的网页或 App 里点同意，服务把会话链接私聊主人，同意后机器重启，服务用 `session/load` 重接同一个会话 |

怎么跑：

- 开工时定一次，记在任务的 `dcloud`（本机跑的是 `null`，`dcloud_why` 写原因），以后每一轮都认这个。云端机器自己从 GitHub 克隆，服务不把本机的工作树传上去（云端会话的工作目录给的是一个空目录，实例守则也不写进它的配置）。任务书写明仓库、基线分支和要推的任务分支，不教它 `tasks.py`（云端没有）。
- 开会话后服务每次都显式设 `platform`、`devin_version`、`repos` 三个选项（不靠后台的“默认智能体”），再核对当前值和要的一致；不一致、档不在 Devin 的选项里、极速或免费档，不发提示，这一轮算没跑成，任务换 Claude。
- 云端做完，服务把任务分支拉回本机的工作树，在本机沙箱里复跑验证命令，通过才推分支、建草稿合并请求，和本机任务一样。云端没有推出分支（做不下去、推到别的分支）算没做成，换 Claude。云端自己开的合并请求服务不认，任务书写明“不开合并请求”。
- 一轮结束：提示返回 `end_turn`；或者申请显卡同意后这一次提示以 `refusal` 结束（不是失败），重接后看到 `blocked`（Devin 做完在等人）。重接最多等 30 分钟，等不到就先给 Devin 发 `session/cancel`（云端会话不停也照样计额度）再报错。
- **云端不过本机的钩子，实例的读写范围管不到它**，所以这几类活一律本机跑：带范围的任务（带权限的成员）、定时运行、实例目录里的仓库、仓库路径在 `private.paths` 里的（含子目录，名单里列了也不上）、要独立验收的、开工基准分支只在本机的、评审合并请求。成员档案里写明它在云端跑、在哪个平台。`cloud` 只能由主人这条链设，成员不能给自己或下级开。
- 云端会话**不是免费的**：按动作和机器时间扣套餐额度（Windows 多约 9%，macOS 目前同 Linux），闲置 5 分钟休眠（显卡和 Windows 是 30 分钟，收尾后这 30 分钟照样计时）。任务事件里记了这次用的是云端；累计用量（`acu`、`overage`，事件里是累计值，记最新的）存在任务的 `cloud_usage`；`overage` 大于 0（用到按需额度）私聊提醒主人一次。服务停这一轮时会先给云端会话发取消，但机器是否立刻停以官方为准。云端的免费模式官方不让服务开的会话用（发提示时回 -32001），服务不绕。
- 日志：云端事件的 `_meta` 里带发起人的姓名和邮箱。小客户端在写任务日志（`stream.log`、`devin-stderr.log`）和事件之前去掉这些字段，文字里的邮箱一律换成 `***`；发起人的姓名要先在某个事件里出现过才认得，之后出现的都去掉。
- 没有在真账号上验证的部分（发提示之后的事件形状、`repos` 选项的取值写法、`--agent-type` 和 `--model` 能不能一起用）按 2026-12-05 的实测和规格 9.3 的描述写，字段路径都集中在 `agents.py` 的 `cloud_*` 函数里，真机回归时只改那里。

## PR 自动评审的配置（5.0）

| 键 | 默认 | 说明 |
|---|---|---|
| `tasks.review.skip_bots` | `true` | 机器人（用户类型 Bot 或登录名以 `[bot]` 结尾）和实例自己的任务分支（`bot/` 开头、在本仓库里）发的合并请求不评 |
| `tasks.review.skip_drafts` | `true` | 草稿合并请求不评，改成可评审时（`ready_for_review`）再评 |

怎么搭见 [webhook.md](webhook.md) 第 8 节。

## Devin 的边界（3.33）

用主人自己登录的 Devin CLI（`devin acp`，官方的 Agent Client Protocol 接口）。出处：[钩子](https://docs.devin.ai/cli/extensibility/hooks/overview.md)、[配置导入](https://docs.devin.ai/cli/reference/configuration/read-config-from.md)、[配置文件](https://docs.devin.ai/cli/reference/configuration/config-file.md)，2026-12-04 读。

- 服务和 `devin acp` 之间是一个小客户端（`agents.py devin-acp`）：开会话或接着原来的会话、发提示、把 Devin 的通知翻成服务读的流。权限请求只答“允许这一次”，认不出的选项一律拒；真正的放行在钩子里。
- 每轮服务写一份 Devin 配置（`XDG_CONFIG_HOME` 和 `--config` 指过去）：不导入 Claude、Cursor 等别家工具的配置和 MCP（主人的 `~/.claude` 不进来），不导入 Devin Cloud 的插件，不开子智能体，不自动更新，守则写成全局规则 `AGENTS.md`。2026-12-04 本机实测：主人配的 MCP 没有加载。
- PreToolUse 钩子交给实例护栏。Devin 的钩子出错、超时是放行（官方文档），所以命令和 agy 一样先过 `/bin/sh` 外壳 `hooks/devin_hook.sh` 和 `hooks/hook_supervisor.py`：入口起不来、跑错、超时，监管进程按拦下（退出码 2），路径各段按 shell 加引号。钩子还拦：写这一轮的 Devin 配置目录、碰 Devin 的登录目录和凭据、不在表里的工具。2026-12-04 本机实测：命令、读、写、改文件都先过钩子，钩子拦下的不执行。
- 服务按调用号核对每个跑完的工具调用都过了钩子；有一项不对，这一轮停下，任务沿缺省顺序换下一家可用的智能体接手（装了 Claude 时是 Claude，没人可接按 `BLOCKED` 交回）。Devin 自己的计划工具 `todo_write` 只改它自己的待办，默认放行：不过文件护栏，照样按调用号记账；别的没见过的工具照旧拦。
- **模型核对按三个选项核（5.0）**：ACP 把模型拆成会话选项 `model`（每个系列一个值，如 SWE-2.1 是 `swe-2-1-medium`）、`thought_level`（low、medium、high、xhigh、max）、`speed`（standard、ultrafast）。配置里写 `devin models list` 的名字，服务这样对：名字带 `-lightning` 是 ultrafast，不带是 standard；去掉 `-lightning` 和结尾的思考档后缀得到系列，和 `model` 选项各个值去掉思考档后缀的结果整串比；系列、思考档、速度三项都对得上才发提示。名字对不上任何系列就不开工并说明（对照 `devin models list` 改配置）。名字没写思考档的（`glm-5-2`）不核思考档。**速度核对是防花钱的**：ultrafast 不在免费范围里，要 standard 实际是 ultrafast 就停，提示一个字都不发。
- 接着原来的会话（`session/load`）时，小客户端把 `model`（系列值）、`thought_level`、`speed` 分开设成要的：先设 `model`（它会把思考档重置成该系列的默认），再设另两个，只设不一样的；直接把 `swe-2-1-high` 设给 `model` 会被 Devin 拒（Invalid value）。设完以返回的全部选项为准再核对。
- Devin 的日志（stderr，大量 INFO）不进任务流：存在任务目录的 `devin-stderr.log`（主控对话存在那一轮钩子日志旁边，文件名以 `.devin-stderr.log` 结尾），只在出错时把末尾几行带进错误信息。
- 用量（`agent_usage`）按任务累计：一个任务里每次提示、返工、换人前写交接摘要那一次都加进去；没跑成的那一轮，Devin 返回了结果才记（护栏中途掐掉的那一轮没有结果，记不到）。只用来看，**不按用量截停**：免费模型不扣额度也不花钱，按 token 设上限只会打断正常的大活；失控的情况由 `max_min`（按时间）和 `max_requests`（按工具调用次数）兜住，防花钱靠上面的模型和速度核对。
- 成员的线接着同一段会话（`session/load`，同 agy）；不是成员的、同一件事（线）的任务也一样。Pi、ZCode 才不续接。
- 免费范围以 `devin models list` 为准（2026-12-05：SWE-2.1、SWE-2、SWE-2 Flash 各思考档对 Pro 免费，Ultrafast 收费）。
- Devin 进程不进 bwrap（要它自己的登录目录），跟 agy 一样只靠护栏；服务的验证和 git 照样在沙箱里。
- 仓库（或主控的工作区往上到仓库根）里有 `.devin` 目录就不起 Devin，任务沿缺省顺序换下一家可用的智能体接手（装了 Claude 时是 Claude，没人可接按 `BLOCKED` 交回；3.33.1）：Devin 会加载里面的钩子，那些钩子在本机直接跑、不过护栏。
- 零工具单轮（复盘这类把不可信材料交给模型一次性判断的用途）：`no_tools` 的依据都是官方机制，没有另猜参数。一是官方的 PreToolUse 钩子：退出码 2 的工具不执行（2026-12-04 实测：命令、读、写、改文件都先过钩子），这一轮它拒绝一切工具调用（钩子继承环境变量，看到 `YB_ZERO_TOOLS=1` 就回拦下，连 `todo_write` 也拦）；二是 ACP 的权限请求（`session/request_permission`）本来由小客户端答“允许这一次”，这一轮一律答拒绝。ACP 里没有禁用工具的参数，所以零工具靠这两道兜底。工作目录是实例目录外新建的空目录，各级上级目录里有别人的 `.devin` 就不起它。服务进程和任务进程共用同一份读流（`agents.zero_launch`）：边读边判，有一步工具没经过钩子，做完这一步时就杀掉整个进程组，它起的子进程、孙进程一起死，后面的没机会；不守钩子的程序第一步仍可能做成（判出之前它已经跑了）。输出读不懂也当有问题停：JSON 对象之间夹着别的字符、不是 UTF-8、一个事件超过 8 MB 还没完、输出到一半就断，都杀进程组、这一轮按没跑成交回；对象一闭合就判，不等换行。Linux 上被测程序经一个看护进程起（它把自己登记成子收养者）：`setsid` 出去、进程组杀不到的后代，成了孤儿就归它，由它逐个杀掉。杀进程组之前先核对那不是服务自己所在的组，是自己的组就不杀、只按进程号结束被测程序，这一轮按失败交回。判出、超时以后不等管道 EOF（逃出去的后代可能一直攥着管道），最多再等 2 秒就返回。
- 云端会话（`devin acp --cloud`，5.0）默认关，见下一节“Devin 云端会话”。
- 额度：Pro 有按天、按周的额度，CLI、桌面端和云端会话共用（官方文档）；Devin 没有查剩余额度的命令，`/usage` 只显示套餐。

## 智能体自动发现和模型清单

本机装好并登录过的 agy、Devin 不用在 `tasks.agents` 里写配置就能用：`tasks.agents` 里没写这家、PATH 里找得到它的程序，就算装了。配置里写 `false` 是主人关掉这家；已经写了一段配置的，以配置为准。Pi、ZCode 没有官方的列模型命令，不支持自动发现，要写配置才可用。

- 模型清单：agy 跑 `agy models`（退出码非 0 算装了但用不了，输出末尾带给主人）；Devin 跑 `devin models list`，并先查 `devin auth status` 判登录：JSON 优先（`loggedIn` 这类布尔键），文本看首行（`Logged in` / `Signed in` 算已登录，`Not logged in` 算没登录）；输出认不出时说“看不出登录状态”，不说“没登录”。上手向导、`/agents drill` 和这里用同一个判定。清单存在实例 `state/agents-models.json`，24 小时内不重查；输出最多读 4MB，被上限截断时最后半行整条不解析，条目里标 `truncated`。一行方括号没闭合整行丢弃并计入 `dropped`。各家适配器在代码里声明计费方式：agy 走订阅额度、不按模型计费，`/agents models` 写“走订阅额度，用量看 /usage”，单个模型不标价格；Devin 按模型标价，一行带 `Free` 且不带 `$` 才算免费并排前面，带 `$` 的标“付费”（同一行同时有 `$` 和 `Sidekick: Free` 也算付费），两者都没有标“价格未知”，权限规则按付费对待。只有主人的 `/agents models`（缓存过期时）、`/agents refresh`、`/agents default` 和服务启动后的后台线程会触发重查；成员和任务路径只读缓存，缓存过期也照用。模型标识只接受 `[A-Za-z0-9._:/@+-]`，不合规的行丢弃；显示名进 IM 前去掉会被飞书、企微解释的写法。
- 选模型是主人的事，服务不替主人挑：`/agents models` 看各家的模型和思考档（没定的明说还没选模型），`/agents models 名字` 看这一家的完整清单，`/agents default 名字 模型 [思考档]` 定下来（存在实例 state 里，不改 config.json；模型不在清单里会拒绝并列几个可选的），`/agents refresh` 重查清单。三条命令都只有主人能用，由服务直接答，不调用模型。配置文件里写了 `model` 的以配置为准，`/agents default` 会说明没改。主人默认的模型每次开工前都复核还在当前清单里；不在或记录形状不对，这家按没选模型处理，提示重新 `/agents default`，不悄悄沿用。智能体交来的命令带 `model` 时只接受等于当前合法模型的值，其余拒绝“模型由主人定”。
- 给单个成员定模型：主人本人在私聊发 `/model <成员名> <智能体> <模型> [思考档]`，服务直接改成员档案、不经过模型，模型必须在当前清单里。主控在主人私聊里代办 `member add/set --model` 时，只接受这家当前默认模型、订阅制清单里的模型，或清单标明免费的模型；按模型标价的付费、价格未知都拒绝，并提示主人亲手发这条斜杠命令。开工前再按同一规则收口：订阅制清单里的成员模型、按模型标价且标为免费的成员模型可用；按模型标价的付费或价格未知成员模型只有档案里记下它来自主人亲手斜杠命令才用。
- Pi、ZCode 不支持自动发现：合法模型就是实例配置里写得出来的那些（`model`、可选的 `models`；Pi 还包括 `providers.<提供方>.models` 里的 `<提供方>/<id>`）。成员档案或任务字段里存了不在其中的值不采用，回落配置里的模型，并在 `/status` 提醒一次；Pi 的 `cost` 全 0 算免费，有正数算付费，没写 cost 价格未知。
- 一家“可用”= 没被关掉 + 程序在 + 能列出模型（Devin 还要已登录）+ 已经有模型（配置里写了，或 `/agents default` 定了）。没选模型、被关掉、没装、没登录、更新自检暂停时，`/model`、成员（`member --do add/set --agent`）、派活（`dispatch --agent`）、成员触发器、定时任务、直达对话和排队任务开工都拒绝，回话或任务失败说明是哪种情况、怎么定。拒绝的回执都带“怎么办”，而且只有一个来源（`agents.how_to`）：没装给装法（各家登记在 `app/deps.json` 的 `install`），没登录给主人自己在终端里跑的登录命令（登记在适配器类上，Devin 是 `devin auth login`），装好、登录以后发 `/agents refresh` 重查；`/model`、`/agents`、`/agents models`、`/status`、启动体检、派活和给成员换说的都是这一句。`tasks.agents.<名字>` 只接受对象或 `false`；写成 `true`、字符串、数字、列表按配置写错处理，这家不可用。
- 缺省智能体只有一个判断点：`agents.default_for()` 按 `tasks.default_agent` → 主人 `/agents use 名字` 定的 → `tasks.agents_order` 第一家找。每一步都复用同一份“可用”判断，并要求能用于这个仓库、具备用途需要的能力；不满足就继续往下，配置或主人定的没选上时回执标 `degraded` 并写原因。`/agents use auto` 清掉主人定的，存在实例 `state/agents-models.json`，不改 config.json；配置已经写 `tasks.default_agent` 时 `/agents use` 拒绝。`tasks.py agents --do default [--purpose 用途] [--repo 项目短名]` 查询结果，只读不起程序；用途有 `ctrl_chat`、`member_chat`、`task_run`（缺省）、`accept`、`ambient`、`compact`、`retro`、`decide`、`cloud_launch`、`terminal_handoff`。
- 能力由各家适配器声明，`agents --do list` 对外列出的 `caps` 固定是 9 项：`oneshot`（一次性调用）、`structured_output`（按 JSON schema 出结果）、`resume`（续接会话）、`compact`、`budget`、`cloud_control`、`terminal_handoff`、`quota`、`no_tools`（有官方办法跑一轮完全不执行工具的分析）。`text_stream`（主控文字能增量流出）和 `shell_qualifier`（带限定 shell 按命令前缀拦）是内部能力标志，不进 `/agents`（及 `agents --do list`）对外清单。现在 Claude Code 列表展示这 9 项，另有内部标志 `text_stream`、`shell_qualifier` 2 项；agy 走 stream-json 对外有 `oneshot`/`structured_output`/`resume`/`no_tools`（结构化输出靠官方的 `--json-schema`，2026-12-17 实测 agy 1.5.32），走 ACP 没有 `structured_output`；Devin 对外有 `oneshot`/`resume`/`cloud_control`/`no_tools`；Pi、ZCode 对外只有 `oneshot`/`resume`（内部标志里 agy、Devin、Pi 另有 `text_stream` 和 `shell_qualifier`，ZCode 有 `shell_qualifier`、没有 `text_stream`）。拿不准的能力一律按没有登记，`no_tools` 只有确有官方办法的才登记（依据见下面“agy 的边界”“Devin 的边界”）。复盘、旁听、独立验收的判定、决策点的影子判断这类把不可信材料交给模型做一次性判断的用途都要求 `no_tools`（旁听和独立验收另要 `structured_output`）。别家智能体做这类判断只走服务的零工具单轮：不续会话，钩子拒绝一切工具调用，工作目录是实例目录外新建的空目录、用完就删。Claude 的复盘照旧用它自己的官方零工具参数；Claude 的独立验收照旧用它自己的验收入口写测试文件（要写文件，带工具），别家的验收判断写不出测试文件，验收记“未做”。
- PATH 和程序路径：自动发现只看绝对路径的 PATH 项，忽略空项、`.` 和相对项；找到的程序解析成绝对真实路径后记进清单，之后起程序用这条路径。scaffold 生成服务单元时也只认这些项，把当时找到的 lark-cli、node、claude、agy、Devin 所在目录写进服务的 PATH（空项、`.`、相对项丢掉）；后装的 CLI 要重跑 scaffold，或手动把它的目录加进服务 PATH。Pi 的程序和它用的 node 也是这一条规矩（配置里没写 `bin` 时只在 PATH 的绝对项里找）。`app/` 里按名字找程序、起子进程的函数被提到、读写 PATH 的写法，由 `tests/test_exec_path_ratchet.py` 登记着只许减少；新代码按名字找程序只走 `app/agents.py` 的 `_exe()`，拿它的返回值当程序就不算按名字起。
- 钩子的解释器是绝对路径，不按名字从 PATH 取 `python3`：scaffold 写进 `claude-settings.json` 的护栏命令用服务的 Python，给 ZCode 写的钩子命令用 `sys.executable`，装进实例的 git 钩子 `hooks/git/fcb-githook` 第一行换成绝对路径，agy、Devin 的钩子外壳本来就是。排在 PATH 前面的假 `python3` 顶不掉护栏。

## Agent 程序的版本和更新（5.0）

服务每天查一次实例里配了或自动发现的底层 Agent 程序（Claude Code 一直算；agy、devin 在 PATH 里找到就算装上，配置写 `false` 是关掉；pi、zcode 不支持自动发现，要在 `tasks.agents` 里有配置），记下已装版本和最新版本，存在 `state/agents-versions.json`（每家的版本、提醒过哪一版、自动试过哪一版、跳过哪一版、在用的独立目录版、已装好待切换的那一版、暂停原因，以及更新历史：时间、从哪版到哪版、自测结果）。查版本只跑 `--version`、`--help` 和官方发布源的只读地址，不装任何东西；查不到不报错，记一条决策日志（`Agent 版本查不到`、`Agent 最新版本查不到`）。`updates.enabled` 关了就不查。

每家怎么查写在 `app/deps.json` 带 `agent` 的项里：

| Agent | 已装版本 | 最新版本从哪来 | 一键更新用 | 自检探针 |
|---|---|---|---|---|
| Claude Code | `claude --version` | npm 源 `@anthropic-ai/claude-code`（沿用 `updates.py`） | `updates.py` 的独立目录流程：装好、测版本号和 `--help` 参数、护栏自检一轮（连着核 stream-json 的 init、result、usage 和 `--resume`）、缓存检查，过了才换；不再跑整套单元测试 | `--help` 里还有 `--output-format`、`--session-id`、`--resume`、`--max-budget-usd` |
| agy | `agy --version` | 官方安装脚本用的发布清单 `…/manifests/<平台>.json` 官方安装脚本带 `-d`，装进 `~/.local/share/yonty-bot/agy/<版本>/`（自测过了才换） | `--help` 里还有无头模式要的参数 |
| Devin | `devin --version` | 官方安装脚本用的 `static.devin.ai/cli/current/manifest.json` 官方安装脚本，只给它单独的 `HOME` 和 `XDG_DATA_HOME`，装进 `~/.local/share/yonty-bot/devin/<版本>/`（自测过了才换） | 开一个 ACP 会话（`devin acp`，不发提示），核对 `model`、`thought_level`、`speed` 三个选项还在；再经服务自己的小客户端 `devin-acp` 真跑一轮护栏自检 |
| Pi | `pi --version` | npm 源 `@earendil-works/pi-coding-agent` npm 装进 `~/.local/share/yonty-bot/pi/<版本>/`（自测过了才换） | `--help` 里还有护栏要的参数；再带上服务的护栏扩展真跑一轮护栏自检 |
| ZCode | `zcode --version` | 没有官方查法：只报已装版本 | 没有官方的命令行更新，在 ZCode 里更新 | `--help` 里还有 `--mode`、`--prompt` |

用法（只在私聊里）：

- `/status` 里有一行“Agent 程序”，列每家的已装版本、有没有新版、有没有暂停；`/agents` 单独列，`/agents check` 现在查。
- 发现新版时给主人私聊一条，同一个版本只发一次（Claude Code 的新版提醒仍由 `/updates` 那条发，不重复；那句怎么办跟别家一样写“没任务在跑时自动更新”，`/updates off` 之后才写要主人自己发命令）。
- `/agents update 名字`：只有主人能用。这家名下有在跑的任务时不开始，回话说明有哪几个，等跑完再发。更新在后台做，做完发结果；写了独立目录装法的家在装和自测的期间照常派活（换的是新起的任务用的那一份），没写的家是原地更新，期间这家不接新活。
- 更新后自动自检：版本号变了、探针过了；护栏自检用的模型跟开工一样经过收口，所以只用 `/agents default` 定过、配置里没写 `model` 的实例也能测。探针不过就明确说哪一步不对，并**暂停这家派活**（成员、任务、主控聊天、`/model` 都不再选它，任务照现有规则换别家），Claude Code 是兜底的那家，从不暂停：有上一版就退回上一版，没有就只告诉主人。修好后发 `/agents resume 名字` 重测，过了恢复。版本号没变但探针过了（命令没装上）：只告诉主人，不暂停，老版本照用。
- 5.3.0 起是闭环（`deps.json` 里写了 `isolated` 的家：Claude Code、agy、Devin、Pi）：有新版、这家名下没有在跑的任务、同一时间没有别家在换、`/updates` 没关，服务自己开始，不等主人发命令；`/agents update 名字` 和飞书卡片上的“更新”按钮走同一条路。同一版只自动试一次；主人发 `/updates off` 之后只提醒、不自动开始。没写 `isolated` 的家只提醒，`/agents update 名字` 照旧原地更新、更新后自检、不过就暂停派活。
  1. 新版装进它自己的目录（见上表；装和自测的过程中在用的那一份、主人终端里的那一份都不变，这家照常派活）。
  2. 对新版跑适配自测，步骤和顺序写在 `deps.json` 这一项的 `probe` 里：`--version` 读出来是新版号、`--help` 里要用的参数都在、走 ACP 的开得起 `initialize` 和 `session/new` 且要的选项都在、靠钩子拦工具的真跑一轮护栏自检。每一步记过、不过、没做成和说明；前面有一步没过就不做护栏自检（不花额度）。
  3. 全过才换：新起的任务和会话用新版，上一版的目录留着；换完经在用的那条路再读一次 `--version`，读出来的不是新版就换回上一版并告诉主人。记一条更新历史。
     - 切换之前再看一眼这家名下有没有在跑的任务（装和自测的这几分钟里可能开了工）：有、或者查不了，这一拍就不换。新版已经装好、自测都过，那一份和自测结果都留着（`/agents` 里写“已装好、自测都过，等名下任务跑完就换”），不算试过；任务跑完以后下一拍只重查在跑的任务，没有就直接换，不重装、不重跑自测。又出了更高的版本、Yonty Bot 自己升过级（自测结果是按升级前测的）、主人 `/agents skip 家` 跳过的正是这一版、或者装好的那一份已经不在了，才丢掉它重装、重测。
     - 在跑的任务不受影响靠的是开工时记下用的程序路径（任务记录的 `prog`，Claude Code 也记）：这家换了版本以后，这个任务后面每一轮（续跑、压缩）还用开工时那一份，新开的任务才用新版。记下的那一份文件没了就照现在的用。失败（failed）或进程没了（lost）的任务让它接着干时也是这个口径：记下的旧程序还在就接着用旧的，不换成现在在用的那一版；旧程序不在了才用当时在用的版本。独立目录的版本目录在 `~/.local/share/yonty-bot/<家>/<版本>/`（Claude Code 是 `~/.local/share/yonty-bot/claude/<版本>/`），同一个系统用户下的几个实例共用一份：每个实例在这个共享目录的 `.instances/` 下登记自己（实例目录的真实路径），登记着的不止一个实例（目录都还在）时谁都不删版本目录——不自动清理旧版本（私聊主人一次“同一用户下有几个实例在共用 Agent 版本目录，旧版本不自动清理”）、同版重试不重装、暂存目录不清；只有一个实例时按“只留几代”清，查“哪些被没结束的任务钉住”只查本实例的任务。记录读不出来（`state/agents-versions.json` 坏了）时不查更新、不换版本、不删旧版，私聊主人一条说清在哪、怎么办；有一份任务记录读不出来时也不删任何版本目录、不重装同一版。在用的那一版记在实例状态文件里（`state/agents-versions.json`），智能体登记表每次读盘取：任务 runner 是另一个进程，不靠服务进程的内存。Claude Code 也是这一份（以前靠 `updates.py` 排在 PATH 最前的独立目录版，任务 runner 拿到的是服务起它时的 PATH）。清理旧版目录（只留两代）时同样先查任务钉住了哪一版，查不了就一个都不删。
     - 记录里记的都是绝对路径：在用的、上一版、已装好待切换的那一版记程序所在的路径和版本号（`state/agents-versions.json` 里各家的 live、prev、ready 的 `bin`；Claude Code 在 `state/updates.json` 里另有 `claude_bin`、`claude_v`、`claude_prev`、`claude_prev_v`）。回滚、任务 runner、清理旧版、同版重试、丢掉待切换的目录都用记下的路径，不按版本号重拼目录。老记录只有版本号的（没有程序路径，或 prev 只是一个版本号），服务读到时按约定的位置补上路径、写回一次，别的键不动。
     - 清理旧版目录时，还没结束的任务（等批、排队、在跑、等待）钉住的目录不删，等任务结束了下一次清理再删；查不了还有哪些任务钉着就这一轮一个都不删；没开任务、或不在服务里用（没有服务给的查法）就自己读任务记录，口径一样。Claude Code 同一规矩。更高版本顶替“已装好待切换”的那一版时，旧的待切换目录一并删掉（删之前同样核一遍）。
     - 手动重试同一版（这一版的目录已经在，比如退回上一版以后又升它）时：目录被还没结束的任务钉住、是在用的或上一版、查不了，就不重装，回话里说清等任务跑完再发一次；没被钉住的照旧重装——新的先装进暂存目录，旧的挪开、新的换上正式的版本目录以后才删旧的。共用着版本目录（共享目录下登记的实例不止一个）时同版重试不重装（别的实例可能正在用这一版的目录），上次装到一半留下的暂存目录也不清。
  4. 没过就不换：在用的还是旧版，不暂停派活，更新历史里写明哪一步没过。私聊告诉主人哪一版、哪一步没过，给两个命令：`/agents skip 家`（这一版先不升，不再提醒、也不再自动试）、`/agents issue 家`（议题草稿）。
- `/agents skip 家`：最新那一版先不升，之后不再提醒这一版、也不再自动试这一版；出了更新的版本照常再走一遍。这一版已经装好待切换的，装好的那份丢掉。
- `/agents issue 家`：按最近一次没过的记录写一份 Markdown 草稿，存在实例 `state/agent-update-issues/家-版本.md` 并发给主人。只有哪家程序、从哪版到哪版、系统和架构、哪一步没过和说明、演练命令、Yonty Bot 的版本；议题草稿脱敏统一用 `app/scrub.py`：网址、飞书的 ID、`@用户名`、实例目录、家目录和别的绝对路径换成记号（路径整段换，不留后半段），密钥类的串打码。看过没问题回 `/agents issue 家 send` 才用本机的 `gh` 提交到 `updates.issue_repo`；没配仓库、`gh` 没装或没登录都只给草稿。主人回之前谁都不提交（提醒、定时、任务、智能体都不行）。
- `/agents drill 家`：只有主人能用。对在用的版本跑一遍适配自测，每一步逐条告诉主人；不装、不换、不改记录（也不动已装好待切换的那一版），更新历史里标明是演练。有没过的照上面给两个选项。
- `/upgrade` 升完、新服务起来以后，对每家装了的家在用的版本跑一遍适配自测并告诉主人：只报告，不换、不暂停。
- Claude Code 的护栏自检还没加（`deps.json` 里它的 `probe` 没有 `guard`），现在 agy、Devin、Pi 做。Devin、Pi 的钩子日志是一行一条“标签 调用号 决定 工具”，不记命令本身，所以这两家的自检只看“跑命令的工具被拒了、标记文件没建出来”。
- agy、Pi、ZCode 服务没有写这类开关，它们自己的后台更新（如果有）管不到。

## Yonty Bot 自己的新版

- **Yonty Bot 自己的新版**：服务每天查一次源码仓库（`yonty-bot.json` 的 `source`，跟 `/upgrade` 用的是同一个）的 `VERSION`、`UPGRADE.json` 和 `CHANGELOG.md`。有比在用的新的版本，私聊主人一次（同一版只发一次）：从哪版到哪版、`CHANGELOG` 里这一版的前几条、升级等不等在跑的任务（`UPGRADE.json` 的 `wait_below`）、有没有人工步骤（`notes`），以及发 `/upgrade` 升。主人私聊的 `/status` 里也有一行“有新版 X，发 /upgrade 升”。查不到只记一条决策日志、保留上次的结果；`updates.enabled` 关了不查。
- **`updates.auto_patch`**（缺省 `false`）：开了以后，补丁版（只变最后一段）、`UPGRADE.json` 没有这版的人工步骤、`wait_below` 不要求等任务或已经没有在跑的任务时，服务在空闲时自动走 `/upgrade` 同一条路（先跑全量测试，新服务起不来就回滚）。这里的“空闲”分两种：这次升级在 `wait_below` 要求等任务的范围内，要等到没有任务在跑；不在范围内时，在跑的任务由 `/upgrade` 那条路自己处理（能换版本的实例不等任务），只要没有对话在用、没有排队的事件、没有升级在做就算空闲。同一版只自动试一次，升完或没成都私聊主人。其余情况只提醒；`/updates off` 之后也不自动开始。回滚办法：把 `updates.auto_patch` 设回 `false`。
