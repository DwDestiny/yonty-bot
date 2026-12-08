# 模式包格式 yonty.pack/v1

> 0.1.0 · 2026-12-07 · 维护：Yonty Bot contributors

一个模式包是一个目录，里面有一份 `pack.json` 清单和若干文本文件。包装进实例后，可以建成员、挂触发器、写提示词、登记 skill 和动作、设项目开关。本规范是校验器和验收测试的唯一依据。

这一版只有两个命令：

- `tasks.py pack --do validate --dir <目录>`：校验，回执一行 JSON。
- `tasks.py pack --do plan --dir <目录> [--answers-file <文件>]`：生成启用计划，回执一行 JSON。不写 `--answers-file` 就从标准输入读 JSON；两者都没有就全用默认值。

| 规则 | 编号 |
| --- | --- |
| 这两条命令只读：不改实例状态，不执行智能体、动作或 healthcheck 里的命令。 | P-282 |
| 只有主人私聊链上的主控能调这两条命令，权限判法与 `project --do set` 完全相同。 | P-283 |
| `--dir` 用与自定义工作流、SkillHub 登记来源同一个入口函数 `wfpath.open_secure_dir`：从根目录逐级 `dir_fd` 打开，路径任何一级不许是软链接。非最后一级只核对句柄的真实路径（要和它的 inode 对得上）；最后一级先按句柄身份（inode）查禁区，判不出再拿句柄的真实路径、核对后按它判落点。哪一级不存在，按规范化后的路径前缀和已存在的最近一级祖先目录的真实身份判。`/`、家目录本身、实例目录及其实例运行态和配置、私密路径、凭据路径（含相对写法）、系统目录都拒绝：落在这些禁区里的路径不管存不存在，都先报禁区，只有不在禁区才报不存在；拒绝发生在遍历目录内容之前。拒绝原因的优先级：按句柄身份判得出在禁区里的，先报禁区原因（私密、凭据、系统目录这些）；判不出禁区而真实路径又拿不到的（读不了 `/proc`、对象已被删除、路径和句柄对不上），报确认不了身份并拒绝，合规的目录也拒，没有“读不到就放行”。家目录下面的普通项目目录可以用。 | P-284 |

启用、停用、升级、向导、签名是后续步骤，见文末「还没有的」。

## 1. 术语

| 词 | 意思 |
| --- | --- |
| 包 | 一个含 `pack.json` 的目录 |
| 清单 | `pack.json` 本身 |
| 语言对象 | `{"zh-CN": "…", "en-US": "…"}` 形状的字符串对象，本文写作 ltext |
| 文件引用 | 包内相对路径，或按语言各给一条路径的对象 |
| 答案 | 启用向导里主人对 `setup_questions` 的回答 |
| 计划 | `pack --do plan` 的输出，启用前的预演 |

## 2. 包的目录

| 规则 | 编号 |
| --- | --- |
| 包内必须有 `pack.json`，UTF-8 编码，大小不超过 64 KB。 | P-001 |
| 包内只许普通文件和目录。软链接、硬链接、套接字、设备文件一律报错。 | P-002 |
| 单个文件不超过 256 KB。 | P-003 |
| 文件总数不超过 200（含 `pack.json`）、目录总数不超过 200、目录深度不超过 16 层。遍历时边读边计数，超限立刻停止，不再读后面的文件。文件名必须能无损编码成 UTF-8。 | P-004 |
| 文件引用用 POSIX 相对路径。不许以 `/` 开头，不许含 `..`、`.git`，不许为空。 | P-005 |
| 长文（提示词、任务书、persona）放包内文件，清单里只写引用。 | P-006 |
| 文件引用按语言给路径时形状是 `{"zh-CN": "…", "en-US": "…"}`，`zh-CN` 必填；实例语言没有对应路径时回退 `zh-CN`。 | P-007 |

## 3. 清单的通用规则

| 规则 | 编号 |
| --- | --- |
| 清单是严格 JSON：不许重复键、NaN、Infinity、注释、尾随逗号。 | P-010 |
| 严格模式：本文没写的字段，出现在任何层级都报错 `E_UNKNOWN_FIELD`。 | P-011 |
| 语言只有 `zh-CN` 和 `en-US` 两个标签。`zh-CN` 必填。缺 `en-US` 时回退 `zh-CN`。其他标签报错。 | P-012 |
| ltext 的每个值是非空字符串，最长 2000 字符。 | P-013 |
| 字符串里的 `{{键}}` 是变量占位符，规则见第 12 节。 | P-014 |
| 数组元素的顺序就是语义顺序（例如 fallback 顺序、healthcheck 顺序），校验和计划不得重排。 | P-015 |

## 4. 顶层字段

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `schema` | string | 是 | 固定值 `yonty.pack/v1`，其他值报错 `E_SCHEMA` | P-020 |
| `id` | string | 是 | 小写字母、数字、短横线，1–40 字符，首字符是字母或数字：`^[a-z0-9][a-z0-9-]{0,39}$` | P-021 |
| `version` | string | 是 | 语义版本 `主.次.补丁`，每段是不带前导零的数字 | P-022 |
| `source` | object | 是 | 见 4.1 | P-023 |
| `i18n` | object | 是 | 见 4.2 | P-024 |
| `requires` | object | 否 | 见 4.3 | P-025 |
| `setup_questions` | array | 否 | 见第 5 节，默认 `[]` | P-026 |
| `vars` | object | 否 | 包内常量。键 `^[a-z][a-z0-9_]{0,31}$`，值是字符串，最长 500 字符。默认 `{}` | P-027 |
| `agent_policy` | object | 否 | 见第 6 节，默认 `{}` | P-028 |
| `members` | array | 否 | 见第 7 节，默认 `[]` | P-029 |
| `triggers` | array | 否 | 见第 8 节，默认 `[]` | P-030 |
| `webhook_sources` | array | 否 | 见第 9 节，默认 `[]` | P-031 |
| `skills` | array | 否 | 见第 10 节，默认 `[]` | P-032 |
| `project` | object | 否 | 见第 11 节 | P-033 |
| `prompts` | array | 否 | 常驻提示词，见 11.1 | P-034 |
| `actions` | array | 否 | 见 11.2 | P-035 |
| `files` | array | 否 | 见 11.3 | P-036 |
| `policy` | object | 否 | 默认运行策略，见 8.2 | P-037 |
| `healthcheck` | array | 否 | 见第 13 节，默认 `[]` | P-038 |
| `uninstall` | object | 否 | 见 11.4 | P-039 |
| `upstream` | object | 否 | 这个包改写自哪个上游项目，见 4.4 | P-305 |

### 4.1 source

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `type` | string | 是 | 枚举：`builtin`、`local`、`community` | P-040 |
| `publisher` | string | 是 | 1–80 字符 | P-041 |
| `uri` | string | 否 | 最长 500 字符。只写说明性地址，校验器不取它联网 | P-042 |

### 4.2 i18n

每个语言一个对象，三个字段都必填：`name`（1–80 字符）、`summary`（1–300 字符）、`audience`（1–200 字符）（P-043）。

### 4.3 requires

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `min_bot` | string | 否 | 语义版本。实例版本低于它时计划报错 `E_FEATURE` | P-044 |
| `features` | array | 否 | 受控词列表，元素唯一。本版词表：`skillhub/v1`、`webhook/v1`、`actions/v1`、`review/v1`。SkillHub 已实现；计划阶段仍只检查词表，不探测运行时状态；不在词表里的报错 `E_FEATURE` | P-045 |

### 4.4 upstream

包的内容改写自别的项目时记下出处，服务每天拿它查上游有没有新版本（见 [config.md](config.md) 的“模式包的上游”）。校验器只查写法，不取这些地址联网。

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 上游的名字，1–40 字符，提醒里用它 | P-306 |
| `repo` | string | 是 | 上游仓库地址，`http://` 或 `https://` 开头，最长 200 字符 | P-307 |
| `dir` | string | 是 | 上游仓库里这个包依据的目录，包内引用路径的写法（不以 `/` 开头、不含 `..`），最长 200 字符 | P-308 |
| `version` | string | 是 | 这个包依据的上游版本，语义版本 | P-309 |
| `version_url` | string | 否 | 只读的公开地址，取回来的必须是不超过 256 KB 的 JSON、`version` 写成 `x.y.z`，别的（错误页、纯文本、超大的响应）都当查不到；最长 500 字符 | P-310 |
| `raw_url` | string | 否 | 只读的公开地址的前缀，后面接依据文件的路径取回文件内容；最长 500 字符 | P-310 |
| `files` | object | 是 | 依据的上游文件：键是上游目录里的相对路径，值是它的哈希 `sha256:<64 位十六进制>`，或者空串（还没记）。最多 200 项 | P-311 |

写错了分别报 `E_MISSING_FIELD`、`E_TYPE`、`E_VALUE`、`E_FILE`、`E_UNKNOWN_FIELD`、`E_LIMIT`。空串的意思是“这一份依据的文件还没记哈希”：查上游时服务不说“依据的文件没变”，只提醒主人先补上。

服务每天查一次上游有没有新版本，跟上以后记在实例的状态里（源码仓库里的 `upstream.version` 不动），有变化时给主人 `/packs skip`、`/packs issue` 两个命令，见 [config.md](config.md) 的“Yonty Bot 自己的新版和模式包的上游”。

服务读清单时还认下面这些写法，给校验器不查的清单用（`pack.json` 的 `upstream` 仍按上表写，多出的键校验器会报 `E_UNKNOWN_FIELD`；比如放在包目录里 `NOTICE.md` 旁的 `upstream.json`）：仓库地址写成 `repository`、目录写成 `directory`；没有 `version_url` 时用 `version_file`（或 `version_path`）写版本号文件在仓库里的路径；`files` 也可以写成数组，每项是 `{"path": 仓库相对路径, "sha256": …}`（或 `hash`）；没写 `raw_url` 时按仓库地址加仓库相对路径，从打得开的本地仓库（`file://` 或绝对路径，带工作树）里读，别的地址要写 `raw_url`。

## 5. setup_questions 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | `^[a-z][a-z0-9_]{0,31}$`，包内唯一 | P-050 |
| `type` | string | 是 | 枚举：`string`、`path`、`choice`、`boolean`、`secret_file`、`agent` | P-051 |
| `question` | ltext | 是 | 问主人的话 | P-052 |
| `options` | array | choice 必填 | 只许 `choice` 用。元素是 `{"value": string, "label": ltext}`，value 唯一，1–20 项 | P-053 |
| `default` | string/boolean | 否 | 类型与 `type` 一致；`choice` 必须是某个 option 的 value；`agent` 必须是登记表里的名字 | P-054 |
| `required` | boolean | 否 | 默认 `true`。有 `default` 的问题视为已有答案 | P-055 |
| `target` | string | 否 | 默认等于 `key`。特殊值只许两个：`project.repo`、`secret_file.<来源key>` | P-056 |
| `when` | string | 否 | 条件，语法见第 12 节 | P-057 |

补充规则：

| 规则 | 编号 |
| --- | --- |
| `type` 为 `agent` 时，选项不写在包里，由服务端用 `agents --do list` 的登记表实时生成。 | P-058 |
| `type` 为 `secret_file` 时，`target` 必须写 `secret_file.<来源key>`，且该 key 必须在 `webhook_sources` 里存在。 | P-059 |
| `secret_file` 的答案是一个密钥文件的绝对路径。它不参与 `{{}}` 替换，不进计划明文。 | P-060 |
| `target` 为 `project.repo` 的问题，其答案推导 `{{project}}`。推导用现有 `tasks.project_of` 的同一套规则：实例别名优先，其次这个仓库已有任务的短名，否则取目录名按 `short_name` 归一（小写、非法字符换短横线），撞名加 `-2`、`-3`。没有这个问题时，`{{project}}` 由 `project.repo` 替换后的值同样推导；两者都没有又用到 `{{project}}` 则报错 `E_VAR_UNKNOWN`。 | P-061 |

## 6. agent_policy

`agent_policy` 是「用途 → 推荐」的表。键由包定义，`^[a-z][a-z0-9_]{0,31}$`，bot 不内置任何用途含义（P-070）。每个值的对象：

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `prefer` | string | 是 | 智能体名字，可含变量。字面名字校验时对照登记表现查，含变量的留到计划时查 | P-071 |
| `fallback` | array | 否 | 智能体名字的数组，默认 `[]`，顺序即退回顺序 | P-072 |
| `model` | object | 否 | 键是智能体名，值是模型名。给哪个候选写都行，选中了谁就用谁的那条 | P-073 |
| `effort` | string/object | 否 | 字符串时对所有候选同一档；对象时键是智能体名。值枚举：`low`、`medium`、`high`、`xhigh`、`max` | P-074 |
| `note` | ltext | 否 | 给主人看的说明 | P-075 |

| 规则 | 编号 |
| --- | --- |
| 本版 `agent_policy` 只产生计划里 `agents` 一节的选用结果，不产生任何步骤。它改不了 `/model 主控` 这类没有服务命令的设置。 | P-076 |
| 选用走现有命令 `tasks.py agents --do choose --prefer X [--fallback a,b] [--model 名=值,…] [--effort 名=值]`，语义全部沿用：别名接受、回执写正式名、不认识的名字直接失败。 | P-077 |

## 7. members 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | `^[a-z][a-z0-9-]{0,31}$`，包内唯一 | P-080 |
| `name` | string | 是 | 替换后 1–20 字符，可含变量 | P-081 |
| `template` | string | 否 | 枚举：`探查`、`执行`、`评审`、`调研`，默认 `执行` | P-082 |
| `repo` | string | 是 | 仓库绝对路径，可含变量 | P-083 |
| `line` | string | 否 | 顺手开的线名，1–40 字符 | P-084 |
| `kind` | string | 否 | 线的类型：`版本`、`常驻`，默认 `常驻`。不写 `line` 时本字段无意义 | P-085 |
| `goal` | string | 否 | 线的目标，1–200 字符 | P-086 |
| `intro` | ltext | 是 | 一句话介绍，对应 `--intro` | P-087 |
| `objective` | ltext | 是 | 行为目标，对应 `--objective` | P-088 |
| `persona_file` | 文件引用 | 否 | persona 正文文件 | P-089 |
| `title` | string | 否 | 头衔，1–40 字符 | P-090 |
| `session` | string | 否 | `接着` 或 `新开`，默认 `接着` | P-091 |
| `token` | object | 否 | 键只许 `warm_min`、`max_ctx`、`cold_ctx`、`compact_window`（整数）、`cache_ttl`（字符串）、`warm_compact`（布尔） | P-092 |
| `agent` | object | 否 | 形状同 6 节的 policy 值（无 `note`）。不写用实例默认 claude | P-093 |
| `permissions` | object | 否 | 见 7.1 | P-094 |
| `never` | array | 否 | 字符串数组，每项 1–200 字符，最多 20 项。「不做什么」 | P-095 |
| `parent` | string | 否 | `主人` 或包内另一个 member 的 key。默认按现有规则：有主负责人是它，否则主人 | P-096 |
| `enabled_when` | string | 否 | 条件，见第 12 节。求值为假时此成员不进计划 | P-097 |

| 规则 | 编号 |
| --- | --- |
| `parent` 引用成员 key 时不许成环。 | P-098 |
| `never` 没有现有命令字段。计划把它逐条折进 persona 正文末尾的「不做」一节。能靠权限硬拦的，包作者必须同时写进 `permissions`。 | P-099 |

### 7.1 permissions

| 字段 | 类型 | 规则 | 编号 |
| --- | --- | --- | --- |
| `tools` | array | 工具名数组，元素唯一，不写按模板 | P-100 |
| `read` | array | 项目外要读的绝对路径数组 | P-101 |
| `mcp` | array | MCP 服务器名数组，可含变量 | P-102 |
| `devices` | array | 设备名数组 | P-103 |
| `actions` | array | 动作名数组。引用的动作在本包 `actions` 里登记时校验交叉引用 | P-104 |
| `to` | string | 触发结果默认投递目标，默认 `主人`，对应 `--to` | P-105 |
| `why` | ltext | 要项目外权限的理由。`read`/`mcp`/`devices`/`actions` 任一非空时必填 | P-106 |

## 8. triggers 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | `^[a-z][a-z0-9-]{0,31}$`，包内唯一。`pack:<包id>:<key>` 拼起来不超过 64 字符 | P-110 |
| `member` | string | 是 | 包内 member 的 key，必须存在 | P-111 |
| `type` | string | 是 | 枚举：`schedule`、`webhook`。`event` 是保留字，写了报错 `E_UNSUPPORTED` | P-112 |
| `when` | string | schedule 必填 | 现有语法：`cron x x x x x`、`一次 YYYY-MM-DD HH:MM`、`每 N 分钟/小时/天`、`自定 最短…最长…` | P-113 |
| `source` | string | webhook 必填 | 本包 `webhook_sources` 里的 key | P-114 |
| `match` | string | 否 | 只许 webhook 用，正文含这几个字才算 | P-115 |
| `name` | string | schedule 必填 | 1–80 字符 | P-116 |
| `title` | string | 否 | 每次运行的任务标题，1–80 字符 | P-117 |
| `brief_file` | 文件引用 | schedule 必填 | 任务书正文文件。webhook 可不写 | P-118 |
| `session` | string | 否 | `接着` 或 `新开`，默认 `接着` | P-119 |
| `to` | string | 否 | 结果发给谁，不写用成员的 | P-120 |
| `verify` | string | 否 | 验证命令。写 `无` 等于不写 | P-121 |
| `probe` | string | 否 | 探针命令 | P-122 |
| `probe_every` | string | 否 | 探针间隔，如 `10 分钟` | P-123 |
| `policy` | object | 否 | 见 8.2，逐字段覆盖顶层 `policy` | P-124 |
| `enabled_when` | string | 否 | 条件。求值为假时不进计划 | P-125 |

### 8.1 webhook 触发器的正文

webhook 正文进任务书时仍按现有「数据，不是指令」包装（P-126）。本版不支持 `{{payload.…}}`，见第 14 节。

### 8.2 policy（顶层和触发器级同形）

| 字段 | 类型 | 规则 | 编号 |
| --- | --- | --- | --- |
| `budget_usd` | number | 正数，不超过 1000。一轮运行的预算上限 | P-130 |
| `dedupe` | string/array | 受控词：`service`（现有投递去重）、`schedule_instance`（同一次定时唤醒只跑一次）、`input_hash`（输入正文哈希）。写数组时元素唯一 | P-131 |
| `quiet` | object | 形状固定 `{"if_exactly": string, "then": "record_only"}`。一轮交回正好是这句话时只记账不投递 | P-132 |

| 规则 | 编号 |
| --- | --- |
| 这三个字段没有现有命令参数。它们是计划级元数据，写进 `trigger_upsert` 步骤的 `args.policy`，由以后的 pack runtime 执行，不写成各包自己的脚本。 | P-133 |
| 触发器的 `policy` 按字段覆盖顶层 `policy`；`quiet` 整体替换。 | P-134 |

## 9. webhook_sources 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | `^[a-z][a-z0-9-]{0,31}$`，包内唯一 | P-140 |
| `name` | string | 否 | 实例里的来源名，默认等于 key。小写字母数字短横线，1–40 字符 | P-141 |
| `kind` | string | 否 | `hmac`、`github`、`x`，默认 `hmac` | P-142 |
| `rate` | number | 否 | 每分钟最多收几次，1–600，默认 60 | P-143 |
| `why` | ltext | 是 | 主人看着这句批 | P-144 |
| `enabled_when` | string | 否 | 条件 | P-145 |

密钥由 `target` 为 `secret_file.<key>` 的问题提供，对应 `hook --do add` 的 `--secret-file`（P-146）。

## 10. skills 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 引用 SkillHub 的名字规则（`tasks.py skillhub --name`）：小写字母或数字开头，后接小写字母、数字、短横线，1–40 字符，包内唯一 | P-150 |
| `source` | string | 否 | 包内 skill 目录，里面必须有 `SKILL.md`，目录内同样禁软链接。写了就登记进 Hub；不写表示用 Hub 里已有的同名 skill | P-151 |
| `mount` | boolean | 否 | 默认 `true`。挂载到项目：项目和任务工作树里出现 `.claude/skills/<name>`，位置由 SkillHub 定，包不能自选 | P-152 |
| `enabled_when` | string | 否 | 条件 | P-153 |

| 规则 | 编号 |
| --- | --- |
| skill 目录文件计入 P-003、P-004 的大小和数量限制，并遵守 SkillHub 的限制：单文件 ≤ 256 KB、总数 ≤ 200、禁软链接。 | P-154 |
| skill 目录里的文件内容不做 `{{}}` 替换。skill 是跨实例复用的制品，不带实例答案。 | P-155 |

## 11. project

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `repo` | string | 是 | 仓库绝对路径，可含变量 | P-160 |
| `lead` | string | 否 | 包内 member 的 key，必须存在，对应 `project --do set --member` | P-161 |
| `workflow` | string | 否 | `内置`、`无`、`默认`、替换后的绝对路径，或 `skillhub:<skill名>`。skill 名必须在本包 `skills` 里声明；SkillHub 已经实现，但计划阶段仍只把逻辑引用原样写进 `project_set`，不查 Hub、不解析路径；真实路径由以后的启用 runtime 在登记后解析 | P-162 |
| `accept_agent` | string | 否 | 智能体名字，可含变量，对应 `--accept-agent` | P-163 |

### 11.1 prompts 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | `^[a-z][a-z0-9-]{0,31}$`，包内唯一 | P-165 |
| `target` | object | 是 | `{"kind": "project", "project": string}` 或 `{"kind": "role", "name": string}`。kind 只许这两个值。映射到 `persona --target '项目 <短名>'` 或 `'角色 <名>'` | P-166 |
| `file` | 文件引用 | 是 | 正文文件，写入时覆写，天然幂等 | P-167 |
| `enabled_when` | string | 否 | 条件 | P-168 |

### 11.2 actions 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | 包内唯一，规则同 member key | P-170 |
| `name` | string | 是 | 动作名，`^[a-z0-9][\w.-]{0,40}$` 且不以 `_` 开头，与 `act --register` 一致 | P-171 |
| `file` | string | 是 | 包内动作规格 JSON，不超过 20 KB，形状按 `act --register` 的要求。规格内容本版不做 `{{}}` 替换 | P-172 |
| `enabled_when` | string | 否 | 条件 | P-173 |

| 规则 | 编号 |
| --- | --- |
| 动作只许声明式 JSON。包里出现任何形式的安装命令字段（`install`、`setup`、`postinstall`、`run_install` 等）都报错 `E_UNSUPPORTED`。 | P-174 |

### 11.3 files 项

| 字段 | 类型 | 必填 | 规则 | 编号 |
| --- | --- | --- | --- | --- |
| `key` | string | 是 | 包内唯一，规则同 member key | P-175 |
| `path` | string | 是 | 项目内相对路径。不许以 `/` 开头，不许含 `..`、`.git`。只许文本文件 | P-176 |
| `content_file` | string | 是 | 包内文件，内容做 `{{}}` 替换 | P-177 |
| `if_missing` | boolean | 否 | 默认 `true`：已存在就不覆盖 | P-178 |
| `enabled_when` | string | 否 | 条件 | P-179 |

### 11.4 uninstall

停用语义的声明。本版只校验形状，不产生任何步骤（P-180）。

| 字段 | 类型 | 规则 | 编号 |
| --- | --- | --- | --- |
| `mode` | string | 枚举 `disable`，默认 `disable` | P-181 |
| `members` | string | `retire` 或 `keep`，默认 `retire` | P-182 |
| `triggers` | string | `stop` 或 `keep`，默认 `stop` | P-183 |
| `prompts` | string | `remove` 或 `keep`，默认 `remove` | P-184 |
| `files` | string | `keep` 或 `remove`，默认 `keep` | P-185 |
| `project` | object | 只许一个键 `clear`：数组，元素枚举 `workflow`、`lead`、`accept_agent` | P-186 |
| `keep` | array | 受控词：`member_archive`、`task_history`、`skillhub`、`seed_files`、`mcp_auth`、`webhook_sources` | P-187 |
| `note` | ltext | 给主人看的说明 | P-188 |

## 12. 变量和条件

### 12.1 变量替换

| 规则 | 编号 |
| --- | --- |
| `{{键}}` 的键来自三处：`vars` 的键、`setup_questions` 的 key（取答案）、固定变量 `{{project}}`。引用不存在的键报错 `E_VAR_UNKNOWN`。 | P-190 |
| 替换作用于：清单里所有字符串值（`secret_file` 相关字段除外）、`persona_file`、`brief_file`、`prompts` 的 `file`、`files` 的 `content_file` 的正文。 | P-191 |
| 替换不作用于：skill 目录内文件、actions 规格文件、`secret_file` 问题的答案。 | P-192 |
| 答案优先级：`--answers-file` / 标准输入的答案 > `default`。`required` 为真又没答案的，计划报错 `E_ANSWER_MISSING`。 | P-193 |
| `secret_file` 的答案不参与替换，不进计划。计划的 answers 回显里它只显示 `已提供` 或 `未提供`。 | P-194 |
| 替换是纯文本替换，不做转义。替换后的结果不再二次扫描 `{{`。 | P-195 |
| 答案类型必须与问题 `type` 匹配：string/path/agent 是字符串，boolean 是布尔，choice 必须等于某个 option 的 value，secret_file 是绝对路径字符串。不匹配报错 `E_ANSWER_TYPE`。 | P-196 |
| 答案文件里出现没声明的 key，报错 `E_ANSWER_UNKNOWN`。 | P-197 |
| 答案文件必须是严格 JSON 对象，否则报错 `E_ANSWERS`。 | P-198 |
| 答案输入（文件或标准输入的原始字节）不超过 64 KB，解析前先限量；超限报 `E_ANSWERS`。 | P-300 |
| 每次替换生成的一个字符串值不超过 256 KB；替换过程中边生成边限量，超限是 `E_LIMIT`，不继续放大。path 见 P-304。 | P-301 |

### 12.2 条件

只有三种写法（P-200）：

1. `键`：答案（或 vars 值）为布尔 `true`，或非空字符串时为真。
2. `键 == 值`：字符串相等为真。值是不含空白的裸词，或双引号引起来的串。
3. `键 != 值`：不相等为真。键无答案时也按不相等。

| 规则 | 编号 |
| --- | --- |
| 其他写法（`and`、`or`、括号、`<`、`contains` 等）报错 `E_COND`。 | P-201 |
| 条件里的键必须是 vars 键或问题 key，否则报错 `E_COND`。 | P-202 |
| 求值顺序：先求问题的 `when` 决定问题是否出现；不可见的问题按无答案处理。再求各对象的 `enabled_when`。 | P-203 |

## 13. healthcheck 项

公共字段：`type` 必填（P-210），`enabled_when` 可选（P-211）。六种 type：

| type | 其他字段 | 规则 | 编号 |
| --- | --- | --- | --- |
| `member` | `key`、`expect` | key 必须存在于 members。expect 键只许 `status`（枚举 `active`、`retired`）、`agent_connected`（boolean） | P-212 |
| `trigger` | `key`、`expect` | key 必须存在于 triggers。expect 键只许 `status`（枚举 `active`、`stopped`） | P-213 |
| `project` | `expect` | expect 键只许 `workflow`（string）、`lead`（member key，必须存在） | P-214 |
| `skill` | `name`、`expect` | name 必须在本包 skills 里声明。expect 键只许 `mounted`（boolean） | P-215 |
| `mcp` | `name`、`expect` | expect 键只许 `allowed_to_member`（member key）。只查权限登记，不调用真实外部服务 | P-216 |
| `command` | `run`、`expect` | run 1–500 字符。expect 键只许 `exit`（整数）、`contains`（string） | P-217 |

| 规则 | 编号 |
| --- | --- |
| `command` 只许放幂等、只读命令。这是包作者的承诺，校验器不能机器证明，因此启用向导必须向主人标明这些命令来自包作者。 | P-218 |
| 本版计划只列出 healthcheck，不执行。 | P-219 |

## 14. 本版不支持，写了就报错（`E_UNSUPPORTED`）

| 写法 | 编号 |
| --- | --- |
| 触发器 `type` 为 `event`（保留给内部生命周期事件，还没有总线） | P-220 |
| 任何形式的包内安装命令或安装字段 | P-221 |
| brief、persona、prompt、种子文件正文里的 `{{payload.…}}` | P-222 |
| 信任级别自称字段：`trust_level`、`trusted`、`signed`、`signature`。信任级别以后由 loader 按签名和来源重算 | P-223 |
| skill 的挂载位置自选（`mounts` 之类的字段） | P-224 |

## 15. 交叉引用

| 规则 | 编号 | 违反时的码 |
| --- | --- | --- |
| member、trigger、skill、webhook_source、prompt、action、file 的 key 各自在包内唯一 | P-230 | `E_DUP` |
| `triggers[].member`、`healthcheck` 的 member/trigger key、`project.lead`、`parent` 必须引用存在的 key。引用被 `enabled_when` 裁掉的对象也是包错误：校验或计划时报 `E_REF`，不悄悄跳过引用方。`project.lead` 的成员仓库必须和 `project.repo` 归一后相同。 | P-231 | `E_REF` |
| 文件引用必须在包目录内且存在，引用的必须是普通文本文件 | P-232 | `E_FILE` |
| 字面智能体名字必须在 `agents` 登记表里，校验时现查，不写死在本规范 | P-233 | `E_AGENT` |
| `project.workflow` 的 `skillhub:<名>`、`healthcheck` 的 skill 名必须在本包 skills 里声明 | P-234 | `E_REF` |
| 触发器的 `source` 必须引用本包 `webhook_sources` 的 key | P-235 | `E_REF` |

## 16. 校验

| 规则 | 编号 |
| --- | --- |
| 校验一次报出全部错误，不因第一个错误停下。错误按 `path` 字典序排序，同 path 按 `code` 排序。 | P-240 |
| 每个错误的形状固定：`{"path": "members[0].agent.prefer", "code": "…", "msg": "…"}`。path 用点号加下标，指到出错字段；msg 是人类可读的一句话。 | P-241 |
| 校验成功回执：`{"ok": true, "id": "…", "version": "…"}`。失败回执：`{"ok": false, "errors": […]}`。都是一行 JSON。 | P-242 |
| validate 不读答案、不选智能体、不看实例里有没有同名成员。这些留给 plan。 | P-243 |
| 任何输入都只能得到一行合法 JSON 回执；实现层异常也必须收口成 `errors`，不让未捕获异常漏到调用方。 | P-303 |

错误码表：

| 码 | 含义 | 例子 |
| --- | --- | --- |
| `E_PACK_DIR` | `--dir` 不是目录、在禁区、路径含链接 | 目录指到 `~/.ssh` |
| `E_PACK_JSON` | pack.json 缺失、超 64 KB、非法 JSON、重复键、不是对象 | 尾随逗号 |
| `E_PACK_LAYOUT` | 包内有软链接/特殊文件、单文件超 256 KB、文件超 200 个 | `x` 是软链接 |
| `E_SCHEMA` | schema 值不对 | `yonty.pack/v2` |
| `E_UNKNOWN_FIELD` | 未定义的字段 | `memebers`（拼错） |
| `E_MISSING_FIELD` | 必填字段没写 | member 没写 `objective` |
| `E_TYPE` | JSON 类型不对 | `fallback` 写成字符串 |
| `E_VALUE` | 取值越界、不合枚举、不合正则 | `rate` 写 0 |
| `E_LOCALE` | 语言标签不对、缺 `zh-CN` | 只有 `en-US` |
| `E_UNSUPPORTED` | 第 14 节的写法 | `type: "event"` |
| `E_VAR_UNKNOWN` | `{{键}}` 没有来源 | `{{repos}}` |
| `E_VAR_SECRET` | secret_file 的键被用于替换 | brief 里写 `{{token_secret}}` |
| `E_COND` | 条件语法错或键未知 | `a and b` |
| `E_REF` | 交叉引用不存在 | trigger.member 写错 key |
| `E_DUP` | key 重复 | 两个 member 同 key |
| `E_AGENT` | 智能体名不在登记表 | `prefer: "gpt"` |
| `E_FILE` | 文件引用缺失、越出包、非文本 | `../x.md` |
| `E_KEY_LEN` | `pack:<id>:<key>` 超 64 字符 | id 和 key 都写满 |
| `E_FEATURE` | requires 的词不在词表，或实例版本低于 `min_bot` | `features: ["time-travel"]` |
| `E_ANSWERS` | 答案输入不是严格 JSON 对象，或原始输入超 64 KB | 答案文件里是数组 |
| `E_ANSWER_UNKNOWN` | 答案键没声明 | 多写了 `proxy` |
| `E_ANSWER_MISSING` | 缺必填答案 | `repo` 没答 |
| `E_ANSWER_TYPE` | 答案类型或取值不合 | boolean 答成字符串 |
| `E_AGENT_UNAVAILABLE` | prefer 加 fallback 全不可用 | 实例只装了 agy |
| `E_LIMIT` | 替换后的单个值超 256 KB、整份计划超 2 MB，或实现层受控失败；path 见 P-304 | 正文替换放大 |

### 16.1 path 取法和易混情形

| 规则 | 编号 |
| --- | --- |
| `E_PACK_DIR` 的 path 固定是 `--dir`；`E_PACK_JSON` 固定是 `pack.json`；`E_PACK_LAYOUT` 是出错的包内相对路径，文件总数超限用 `.`；`E_ANSWERS` 固定是 `answers`，单个答案的错误用 `answers.<问题key>`。 | P-285 |
| 正文文件里的错（未知变量、secret 变量、不支持的 `{{payload.}}`）path 指向引用该文件的字段，不指向包内文件名；按语言引用的文件，path 落到具体语言键，例如 `triggers[0].brief_file.en-US`。 | P-286 |
| 数组元素类错误的 path 精确到下标，例如 `agent_policy.coding.fallback[1]`；重复 key 的 `E_DUP` 落在后一次出现的 key 字段；`E_LOCALE` 落在写错或缺省的语言标签字段。 | P-287 |
| 包内引用路径写法不合法、越出包目录、不存在、是目录或非普通文本，一律报 `E_FILE`。 | P-288 |
| 动作规格文件超过 20 KB 报 `E_FILE`，path 是 `actions[<下标>].file`。 | P-289 |
| `secret_file` 问题没写 `target` 报 `E_MISSING_FIELD`；`target` 写法不对报 `E_VALUE`；指向不存在的 webhook source 报 `E_REF`。 | P-290 |
| `agent` 类型问题的默认值不认识报 `E_AGENT`；答案里填了不认识的智能体报 `E_ANSWER_TYPE`。 | P-291 |
| 缺 `schema` 字段报 `E_MISSING_FIELD`；写了但值不是 `yonty.pack/v1` 报 `E_SCHEMA`。 | P-292 |
| `parent` 成环报 `E_REF`，path 落在环里某个成员的 `parent` 字段。 | P-293 |
| `E_LIMIT` 的 path：清单里的字符串替换后超限（P-301）是被替换的那个清单字段，例如 `members[0].name`；正文文件替换后超限是引用它的字段那一组，不带下标和语言键：`members.persona`、`triggers.brief`、`prompts.file`、`files.content`；拼进计划后单个值超限是 `plan.steps[<下标>].args.<键>`；整份计划超 2 MB（P-302）和计划阶段的实现层受控失败是 `plan`；校验阶段的实现层受控失败是 `pack.json`；命令最外层的实现层受控失败和回执编码失败是 `pack`。 | P-304 |

## 17. 启用计划（plan）

### 17.1 输出形状

成功回执 `{"ok": true, "plan": {…}}`，plan 的字段（P-250）：

| 字段 | 内容 |
| --- | --- |
| `id` / `version` | 包的 id 和 version |
| `answers` | 可见问题的答案回显。键是问题 key，值是答案。`secret_file` 类型只显示字符串 `已提供` 或 `未提供`。不可见（`when` 为假）的问题不出现 |
| `agents` | 每个用途的选用结果。键是 `agent_policy` 的用途名，外加每个带 `agent` 的 member：`member:<member key>`。值是 `agents --do choose` 的回执字段：`agent`、`model`、`effort`、`recommended`、`fell_back`、`tried`，另加 `prefer`、`fallback` 回显 |
| `steps` | 步骤数组，见 17.2 |
| `needs_approval` | 数组，元素 `{"kind": …, "ref": …, "why": …}`。kind 枚举：`skill_content`、`file_seed`、`prompt_write`、`action_register`、`member_permission`、`persona_content`、`agent_choice`、`project_workflow`、`webhook_source`、`trigger_command`、`run_policy`、`trigger_brief`、`healthcheck_command`。凡是扩大成员能力、引入会被执行或当作指令的内容、选择执行 agent/模型/思考档，都必须有对应项；`ref` 带够主人判断的信息（命令原文、目标、字节数、SHA-256、文件数或具体权限值）。`why` 一定有，是字符串，不保证非空。包里写了理由的照抄：成员权限项抄 `members[].permissions.why`，事件来源项抄 `webhook_sources[].why`（都取实例语言的那一条），动作登记项抄动作规格里的 `why`；其余种类是校验器按种类给的固定说明，体检命令那条带着命令原文。动作规格没写 `why`，或成员没写 `permissions.why` 而它的 `tools`、`to` 仍列进批准项时，`why` 是空串 |
| `digest` | `sha256:` 加 64 位小写十六进制。对整个 plan（不含 digest 本身）按 17.4 的规范化序列化后取 SHA-256 |

### 17.2 步骤词表

| op | args | 对应服务命令 | 幂等 |
| --- | --- | --- | --- |
| `skill_register` | `name`、`source` | `tasks.py skillhub --do register --name <name> --from <source>`（计划 args 的 `source` 对应命令行参数 `--from`，不含真实 CLI 里可选的 `--replace`） | Hub 按名字加内容：同内容不变 |
| `skill_mount` | `name`、`project` | `tasks.py skillhub --do mount --name <name> --project <project>`（计划 args 与真实参数同名同义） | 按（名字，项目） |
| `file_seed` | `project`、`path`、`content`、`if_missing` | 无对应命令，是 pack runtime 的写入原语 | `pack:<id>:file:<path>`，if_missing 为真时已存在不动 |
| `prompt_write` | `target`、`content` | `tasks.py persona --target <target>`，content 走标准输入 | 覆写同内容不变 |
| `action_register` | `name`、`spec` | `tasks.py act --register <name> --file <规格>` | 按动作名；同规格重发不变 |
| `member_upsert` | `key`、`name`、`template`、`repo`、`intro`、`objective`、`persona`、`title`、`session`、`agent`、`model`、`effort`、`line`、`kind`、`goal`、`to`、`parent`、`read`、`tools`、`mcp`、`devices`、`actions`、`token`、`why` | `member --do add`（新建）或 `member --do set`（已有），`line` 对应顺手开线 | `pack:<id>:member:<key>`；同内容重放不变 |
| `project_set` | `project`、`repo`、`member`、`workflow`、`accept_agent` | `project --do set --project <短名> [--member] [--workflow] [--accept-agent]` | 覆写同值不变 |
| `hook_add` | `name`、`kind`、`rate`、`why`、`secret_question` | `hook --do add --name … --secret-file <答案>` | 按来源名 |
| `trigger_upsert` | `key`、`member`、`type`、`when`/`source`/`match`、`name`、`title`、`brief`、`session`、`to`、`verify`、`probe`、`probe_every`、`policy` | `trigger --do add --key pack:<包id>:<trigger key>`，brief 走标准输入 | `--key` 稳定键：同内容 `changed=none`，变了 `updated` |
| `healthcheck_run` | `items` | 无对应命令；只读检查 | 只读，无幂等问题 |

| 规则 | 编号 |
| --- | --- |
| 触发器的幂等键一律是 `pack:<包id>:<trigger key>`，写进步骤的 `args.key`。 | P-251 |
| brief、persona、prompt、种子文件的正文替换后完整写进对应步骤的 args。plan 是自包含的，不回头依赖包目录。 | P-252 |
| `secret_file` 答案的明文不进任何步骤。`hook_add` 只写 `secret_question`（问题 key），启用时由 runtime 当场取。 | P-253 |
| `member_upsert` 的 `persona` 是 persona_file 正文拼接 `never` 折成的「不做」一节。 | P-254 |
| `agent`、`model`、`effort` 写进 member_upsert 的是 17.1 agents 节选用的最终结果，不是候选清单。 | P-255 |
| `member_upsert.args.key`、`trigger_upsert.args.member`、`project_set.args.member` 一律写包内 member key，不写替换后的显示名；显示名只写在 `member_upsert.args.name`。 | P-294 |
| `project_set.args.workflow` 写替换后的原值：`内置`、`无`、`默认`、绝对路径，或 `skillhub:<skill名>`；包没写 `project.workflow` 时步骤里也没有这个键。 | P-295 |
| `member_upsert.args.parent` 总是写清楚上级：包内 `parent`、项目 lead 或主人；`project_set.args.repo` 总是写项目仓库。只有 `project` 没有成员的包合法，但 `project_set` 不带 `member`；启用层只按 `project` 短名和 `repo` 做归属预检。 | P-298 |
| 计划里将来会成为服务命令参数的值，替换后必须用目标命令自己的校验函数校验；pack 不另抄一份规则。以 `--` 开头、含换行/控制字符/双向或零宽格式字符的值一律拒绝。字段对应：成员名 `members.member_name_error`；触发器 `when` `scheduler.parse_when`；`probe_every` `scheduler.dur`；事件来源名 `webhook.valid_source_name`；prompt 目标 `tasks.persona_path`；skill 名 `skillhub.valid_name`；动作名 `actions.valid_name`；投递目标 `delivery.parse_target`；项目短名不是包作者直接传入的命令参数，由 `members.proj_of`/`tasks.project_of` 按仓库和既有项目派生。 | P-299 |
| 裁剪后没有任何 healthcheck 项时不出 `healthcheck_run` 步骤。 | P-296 |
| 可见、非必填、没答、无默认的问题不在 `answers` 里回显；可见的 `secret_file` 问题无论有没有必填都回显 `已提供` 或 `未提供`。 | P-297 |

### 17.3 固定顺序

计划严格按这个顺序生成步骤（P-260）：

1. 校验（同 validate 全部规则）。
2. 解析答案：求问题的 `when`，套默认值，查缺失。
3. 选智能体：agent_policy 各用途和每个 member 各调一次 choose 语义。
4. skill：`skill_register`（有 source 的）按声明顺序，再 `skill_mount`（mount 为真的）按声明顺序。
5. 种子文件：`file_seed`。
6. 提示词：`prompt_write`。
7. 动作：`action_register`（成员权限引用动作，所以先于成员）。
8. 成员和线：`member_upsert`，按声明顺序。
9. 项目设置：`project_set`。
10. 事件来源：`hook_add`。
11. 触发器：`trigger_upsert`，按声明顺序。
12. 体检：`healthcheck_run`，一项，items 按声明顺序。

裁剪在引用检查之前，顺序固定（P-261）：第 2 步和第 3 步之间，先按 P-203 求出每个对象的 `enabled_when`，定下留下来的对象；再只查留下来的对象的引用。留下来的对象引用了被裁掉的对象，按 P-231、P-234、P-235 报 `E_REF`，不悄悄跳过引用方。`enabled_when` 为假的对象整个不进计划、不产生步骤，它内部的引用也不再检查，所以被裁掉的对象引用另一个被裁掉的对象（成员的 `parent`、触发器的 `member` 和 `source`、成员权限引用的动作）不是错误。validate 不读答案、求不了条件，引用按包里声明过的全部 key 查。

### 17.4 确定性

| 规则 | 编号 |
| --- | --- |
| 同一包目录、同一份答案，输出逐字节相同。 | P-270 |
| 输出 JSON 用 UTF-8、`ensure_ascii=false`、键按字典序递归排序、紧凑分隔符，一行。数组顺序只按 17.3 和声明顺序。 | P-271 |
| 整份计划（不含 digest）规范化序列化后不超过 2 MB，超限是 `E_LIMIT`；计划失败不产生部分步骤。path 见 P-304。 | P-302 |
| 除答案回显和由答案替换进去的值以外，输出不含时间、随机数、主机名、临时路径。 | P-272 |

### 17.5 失败格式

计划失败不产生部分步骤（P-280）。回执 `{"ok": false, "errors": […]}`，错误形状和排序同校验（P-281）。两类典型：

```json
{"ok": false, "errors": [{"path": "answers.factory_goal", "code": "E_ANSWER_MISSING", "msg": "缺必填答案 factory_goal"}]}
```

```json
{"ok": false, "errors": [{"path": "agents.implementation", "code": "E_AGENT_UNAVAILABLE", "msg": "implementation：prefer devin、fallback claude 都不可用"}]}
```

## 18. 还没有的

以下都在后续步骤，本版不写细节，实现了再修订本文：

- 启用（`pack --do enable`）：照计划执行，所有权登记，失败回滚。启用这一步的硬性要求：
  1. 向主人展示并确认 `needs_approval` 中的 verify/probe 命令原文。
  2. 向主人展示并确认 skill 名字、文件数和哈希。
  3. 向主人展示并确认 persona、prompt、种子文件的目标、哈希和字节数。
  4. 向主人展示并确认绝对路径 workflow。
  5. 向主人展示并确认动作登记。
  6. 向主人展示并确认事件来源。
  7. 向主人展示并确认体检命令。
  8. 向主人展示并确认成员 tools/to/read/mcp/devices/actions。
  9. 向主人展示并确认 agent/model/effort。
  10. 向主人展示并确认预算和 quiet/dedupe 运行策略。
  11. `file_seed` 写项目时必须用 `openat`/no-follow 逐级打开，防项目内软链接逃逸，并处理硬链接、特殊文件、已存在文件类型。所有写入都必须原子完成：先写同目录临时文件，`fsync` 后原子 rename；目录内容先建临时目录再原子换入。目标路径冲突按对象类型处理：已存在且字节/登记内容一致时视为幂等成功；不一致时报错并停止，不覆盖；类型不同、是软链接/硬链接/特殊文件时一律拒绝。路径先做 Unicode NFC 归一，再按目标文件系统真实规则判断大小写冲突；同一包内两个路径 NFC 后相同、或只相差大小写而目标文件系统不区分大小写，都必须在计划前报 `E_VALUE`，启用不得靠写后结果碰巧分出先后。
  12. `prompt_write` 写任意项目/角色时，跨项目/跨角色必须单独向主人批准；写本包项目的默认位置不单独批准。这个规则没有第二种实现选项。
  13. “像密钥”的判定：`secret_file` 问题；key、label、description 或 default 路径含 `token`、`secret`、`password`、`passwd`、`credential`、`apikey`、`api_key`、`key`（大小写不敏感）的问题；以及答案值匹配常见密钥形状（连续 24 位以上字母数字/符号、已知 token 前缀）的问题。命中任一规则就按密钥处理：不明文回显答案，不写进任务书、日志、事件或审批卡片；启用时必须向主人明确警告取值文件或已提供事实。`--answers-file` 和标准输入同样适用；非交互启用没有主人当场确认时，密钥样问题只能取 `secret_file`，不得取普通 string 答案或默认值。`secret_file` 不应静默吃默认值；若使用默认值，必须让主人看到取的是哪个文件。
  14. 启用开始前重新读取并校验包和 plan：plan 必须是合法 JSON、形状与本规范一致，`digest` 必须等于按第 17 节规则重算的值；plan 里的包 id、version、文件哈希和当前包内容必须一致，任何不一致都拒绝启用。启用前把 plan 中每个对象和现有登记逐项比对：已存在且完全相同的跳过；已存在但不同的拒绝；登记缺失但磁盘目标存在的按路径冲突拒绝。比对发生在主人批准之后、第一项写入之前。失败回滚按写入逆序执行：先撤最后写入的对象，再撤前一个；已覆盖/替换的对象先恢复备份再删除新对象。回滚自己的失败不覆盖原始错误，必须逐项写进一行 JSON 回执。启用完成后登记所有权；只有完整成功的对象才登记，中途失败的计划不得留下“已启用”状态。启用层先做存在性/归属预检和参数映射：repo、member key→显示名、项目归属、`probe_every` 到现有命令字段、数组到现有命令参数的序列化；不许直接拼 CLI 命令行，否则 `--help`、换行、含空白 MCP 名都会被误解。
- 停用和卸载：按 `uninstall` 声明走。
- 升级：版本间迁移和 diff。
- 向导：交互式问答 `setup_questions`，同样遵守第 13 条的密钥警告要求。
- 签名和信任级别：loader 按签名和来源重算信任。

样例在仓库 `app/packs/` 下，按本规范校验通过。
