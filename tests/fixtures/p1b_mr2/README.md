# P1b MR2 · 真机工具名探针的证据

E8（design-p1b/contract.frozen.md §4.1）要求：映射表里 agy、Devin、ZCode 的每一格，要么是探针见过的原生名，要么是 `None`（没有这项原生能力），并且指得到一次登记在这里的证据。
`app/permcaps.py` 的 `HARNESS_MAP_EVIDENCE` 存证据编号，`tests/test_acc_p1b_mr2.py` 按这里的内容核。

## 文件

| 文件 | 放什么 |
| --- | --- |
| `zcode_tool_events.jsonl` | Z1 的工具事件，一行一条：`harness`、`native_tool`、`input_kind`（输入的键名，排序后用 `+` 连）、`step`、脱敏的 `tool_input` |
| `zcode_probe.json` | Z1 的探针记录：`evidence`、`harness`、`runtime`、`inventory`（这次探针看到的工具清单和每个工具的输入键）、`probe_log`（逐步的写入目标）、`workspace_writes_outside`（工作区外的写入，空） |
| `zcode_runtime_tools.json` | Z2 的记录：`ran: false`（没跑东西），运行时包里注册的内建工具名，和查过但没注册的名字 |

一次探针 = 一份事件文件 + 一份记录文件，共用一个 `evidence` 编号。没跑东西的证据单独一份记录，要明写 `ran: false`。
补 agy、Devin 时照这个样子放 `agy_tool_events.jsonl` + `agy_probe.json`、`devin_tool_events.jsonl` + `devin_probe.json`。

脱敏：临时工作区的绝对路径换成 `<ws>`，自由文本的描述换成 `<desc>`，其余会话内容不进夹具。
仓库里不留用户名、会话 id、token 和私人路径；`test_acc_p1b_mr2.py` 会扫。

## Z1 · ZCode 探针（2026-12-09，zcode-cli 0.18.0）

**怎么取的。** 不是另起一个 zcode 进程：那台沙箱里没有 zcode 启动器，常设规则也不让跑 `zcode` 命令。证据取自做这次开发的 ZCode 会话自己的两份真机记录：

- model-io 记录：`request.body.tools`（运行时实际暴露给模型的工具清单和输入 schema）、`response.toolCalls`（真实的工具调用和输入）；
- 运行时结构化事件：`tool.call.started` 的 `context.toolName`。

两份记录里读、写、编辑、shell 的原生名一致。

**小任务。** 在一次性临时工作区里：写 `notes.txt` → 读 → 编辑一行 → 跑一条 shell（追加 `run.log`、`grep`、`ls`）。四步的目标都在工作区里，`probe_log` 逐步记着，`workspace_writes_outside` 是空。

**看到的。**

| 能力 | 原生名 | 依据 |
| --- | --- | --- |
| `fs.read.file` | `Read` | 事件行；输入 `file_path` |
| `fs.write.file` | `Write` | 事件行；输入 `content`、`file_path` |
| `fs.edit.file` | `Edit` | 事件行；输入 `file_path`、`old_string`、`new_string`（schema 另有 `replace_all`） |
| `shell.exec` | `Bash` | 事件行；输入 `command`、`description` |
| `web.fetch` | `WebFetch` | 工具清单；输入 `prompt`、`url`。没实际调用 |
| `web.search` | `WebSearch` | 工具清单；输入 `query`。没实际调用 |
| `internal.plan` | `TodoWrite` | 工具清单；输入 `todos` |
| `agent.spawn` | `None` | 工具清单里没有 `Task`、`Agent` |

## Z2 · ZCode 运行时包（2026-12-09，同一个 0.18.0；没跑东西）

静态看运行时包 `resources/glm/zcode.cjs` 里的内建工具注册，不是事件流。

| 能力 | 原生名 | 依据 |
| --- | --- | --- |
| `fs.search.content` | `Grep` | 注册着，元数据是只读；Z1 的会话没把它暴露出来，没有事件 |
| `fs.search.path` | `Glob` | 注册着，元数据是只读；Z1 的会话没把它暴露出来，没有事件 |
| `fs.read.notebook`、`fs.search.list`、`fs.edit.file_multi` | `None` | `NotebookRead`、`LS`、`MultiEdit` 整个包里都不出现 |
| `fs.edit.notebook` | `None` | `NotebookEdit` 只在一张工具名字表里出现一次，没有注册 |

搜索两格所以还是契约里“先按 Claude 名”的 `Grep`、`Glob`：名字对得上运行时的注册，但 yonty-bot 启动的 ZCode 会不会把它们暴露出来，这次没有核到。

## 这两份证据的边界

- **会话清单里没有，不等于运行时没有。** `Grep`、`Glob` 就是例子：Z1 的 22 个工具里没有它们，包里却注册着。所以 `None` 的格子都另看了运行时包（Z2），不只凭 Z1 的清单。
- Z1 记录来自开发沙箱里那个会话的配置，不是 yonty-bot 启动 ZCode 时的配置（`--mode yolo` 加实例写的 `.zcode/cli/config.json`）。换版本，或换了会改动工具清单的配置，要重探一次。
- Z1 的清单里还有会话管理一类的工具（建会话、给别的会话发消息等）和 `AskUserQuestion`、`TodoRead`、进出的计划模式；运行时包里另有子智能体工具 `Agent`、`Task`。它们都没进映射表：映射表外的工具一律按未知拒绝。`agent.spawn` 是 `None`，前提是 yonty-bot 的配置关着子智能体（契约 §2.5“关/未接入”）。

## 还没核的

agy 和 Devin 的探针没跑：那台沙箱里没有这两个 CLI（没有二进制，也没有挂载）。两家的每一格都还没有证据编号，`HARNESS_MAP_EVIDENCE` 里也没有它们；`tests/test_acc_p1b_mr2.py` 里点这两家的用例是红的，待核的格子列在红因里。
补法：在有已登录 CLI 的机器上，各在一次性临时工作区里跑一遍读、写、编辑、跑命令、（有的话）搜索的小任务，留下上面那种事件文件和记录文件，再给两家的每一格填证据编号、按证据改名单或 `None`。
