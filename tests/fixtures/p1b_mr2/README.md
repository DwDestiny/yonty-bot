# P1b MR2 · 真机工具名探针的证据

E8（design-p1b/contract.frozen.md §4.1）要求：映射表里 agy、Devin、ZCode 的每一格，要么是探针见过的原生名，要么是 `None`（没有这项原生能力），并且指得到一次登记在这里的证据。
`app/permcaps.py` 的 `HARNESS_MAP_EVIDENCE` 存证据编号，`tests/test_acc_p1b_mr2.py` 按这里的内容核。

## 文件

| 文件 | 放什么 |
| --- | --- |
| `zcode_tool_events.jsonl` | Z1 的工具事件，一行一条：`harness`、`native_tool`、`input_kind`（输入的键名，排序后用 `+` 连）、`step`、脱敏的 `tool_input` |
| `zcode_probe.json` | Z1 的探针记录：`evidence`、`harness`、`runtime`、`inventory`（这次探针看到的工具清单和每个工具的输入键）、`probe_log`（逐步的写入目标）、`workspace_writes_outside`（工作区外的写入，空） |
| `zcode_runtime_tools.json` | Z2 的记录：`ran: false`（没跑东西），运行时包里注册的内建工具名，和查过但没注册的名字
| `agy_runtime_tools.json` | A2 的记录：`ran: false`（没跑东西），本机 agy 二进制里看到的工具名线索，和查过但没出现的名字 |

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
| `web.fetch` | `WebFetch` | inventory_only：工具清单登记；输入 `prompt`、`url`。离线探针没实际调用 |
| `web.search` | `WebSearch` | inventory_only：工具清单登记；输入 `query`。离线探针没实际调用 |
| `internal.plan` | `TodoWrite` | inventory_only：工具清单登记；输入 `todos`。探针小任务没用计划工具 |
| `agent.spawn` | `None` | 工具清单里没有 `Task`、`Agent` |

## Z2 · ZCode 运行时包（2026-12-09，同一个 0.18.0；没跑东西）

静态看运行时包 `resources/glm/zcode.cjs` 里的内建工具注册，不是事件流。

| 能力 | 原生名 | 依据 |
| --- | --- | --- |
| `fs.search.content` | `Grep` | inventory_only：运行时包里注册着，元数据是只读；Z1 的会话没把它暴露出来，没有事件 |
| `fs.search.path` | `Glob` | inventory_only：运行时包里注册着，元数据是只读；Z1 的会话没把它暴露出来，没有事件 |
| `fs.read.notebook`、`fs.search.list`、`fs.edit.file_multi` | `None` | `NotebookRead`、`LS`、`MultiEdit` 整个包里都不出现 |
| `fs.edit.notebook` | `None` | `NotebookEdit` 只在一张工具名字表里出现一次，没有注册 |

搜索两格所以还是契约里“先按 Claude 名”的 `Grep`、`Glob`：名字对得上运行时的注册，但 yonty-bot 启动的 ZCode 会不会把它们暴露出来，这次没有核到。

## Z1/Z2 证据的边界

- **会话清单里没有，不等于运行时没有。** `Grep`、`Glob` 就是例子：Z1 的 22 个工具里没有它们，包里却注册着。所以 `None` 的格子都另看了运行时包（Z2），不只凭 Z1 的清单。
- Z1 记录来自开发沙箱里那个会话的配置，不是 yonty-bot 启动 ZCode 时的配置（`--mode yolo` 加实例写的 `.zcode/cli/config.json`）。换版本，或换了会改动工具清单的配置，要重探一次。
- Z1 的清单里还有会话管理一类的工具（建会话、给别的会话发消息等）和 `AskUserQuestion`、`TodoRead`、进出的计划模式；运行时包里另有子智能体工具 `Agent`、`Task`。它们都没进映射表：按契约，非 Claude harness 的默认范围和显式范围都把表外工具按未知拒绝；Claude 默认成员保持原行为，不由这条规则收窄。`agent.spawn` 是 `None`，前提是 yonty-bot 的配置关着子智能体（契约 §2.5“关/未接入”）。

## A1 · agy 探针（2026-12-09，agy 1.5.27）

**怎么取的。** 在一次性临时工作区里非交互跑本机已登录的 `agy` print 模式（`--output-format stream-json`），提示只做：列计划、写 `notes.txt`、读、编辑一行、检查结构化搜索/列目录工具、跑一条 shell。事件取 `step_update` 里 `step_type="tool"` 的 ACTIVE 步骤；工具清单取 `init.tools`。工作区外的写入是空。

**看到的。** 实际调用是 `update_steps`、`write_file`、`read_file`、`edit_file`、`run_command`；`write_file/read_file/edit_file` 这三个别名出现在真实调用里，但不在 `init.tools` 清单里。清单里对应登记者还有 `view_file`、`write_to_file`、`replace_file_content`、`multi_replace_file_content`，以及 `grep_search`、`find_by_name`、`list_dir`、`notebook_edit`、`read_url_content`、`search_web`、`invoke_subagent`、`command_status`。

**边界。** `init.tools` 只有名字，没有输入 schema；输入键只按真实调用记。登记了但本次没调用的相关工具写在 `inventory_only`，原因机器可读。两次提示都明确要求用 `grep_search/find_by_name/list_dir` 时，所选模型仍没有调用它们，并在回复里自称没有这些工具；所以搜索/列目录几格按官方 `init.tools` 和 A2 的运行时线索落定，不伪造调用事件。清单里还登记着浏览器自动化、MCP、消息/任务管理等工具，它们不在 v1 能力表里，也没进映射表；非 Claude harness 的范围判定按表外未知工具拒绝，Claude 默认成员保持原行为。

## A2 · agy 运行时查看（2026-12-09，同一个 1.5.27；没跑东西）

只读查看本机 agy 单文件二进制的字节串。里面嵌着 cortex handler 源文件名，能看到 grep/find/list_dir/read_url_content/search_web 等 handler；`notebook_read` 在整个二进制里出现 0 次，`notebook_edit` 出现。A2 只作旁证：agy 是编译后的二进制，字符串出现不等于完整注册表，事件流证据仍以 A1 为准。

## D1 · Devin 探针（2026-12-09，devin 3000.16.16）

**怎么取的。** 在一次性临时工作区里非交互跑本机已登录的 `devin` print 模式并导出 ATIF trajectory。工具清单和输入 schema 取 `agent.tool_definitions`，真实调用取 steps 里的 `tool_calls`。小任务是：列计划、写 `notes.txt`、读、编辑、用 `grep` 搜 `gamma`、按文件名查 `notes.txt`、跑一条 shell。工作区外的写入是空。

**看到的。** 实际调用是 `todo_write`、`write`、`read`、`edit`、`grep`、`find_file_by_name`、`exec`。提示里说的是“glob 查文件”，模型实际用了 `find_file_by_name`；27 个工具定义里没有名为 `glob` 的工具。清单里有 `notebook_read`、`notebook_edit`、`webfetch`、`web_search`、`run_subagent`，这次没有调用（探针不联网），按工具定义落定；没调用的相关工具写在 `inventory_only`，原因机器可读。`request_scope` 和 `add_workspace_directory` 是扩大工作区边界的入口，不是文件读写；`browser_preview` 等浏览器入口、MCP 和会话/技能辅助工具不在 v1 能力表里，也没进映射表；非 Claude harness 的范围判定按表外未知工具拒绝，Claude 默认成员保持原行为。

## A1/A2/D1 证据的边界

- 三次探针都是直接 CLI print/export 模式，不是 yonty-bot 的 ACP/钩子配置；换 CLI 版本、模型或会改工具清单的配置时要重探。
- 清单里出现不等于模型每次都会调用；事件里没有也不等于运行时没有。映射按官方清单加真实调用旁证落定，不为凑夹具伪造事件。
