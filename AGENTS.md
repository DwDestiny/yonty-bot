# Yonty Bot · Agent Guide（L1）

> 5.0.3 · 2026-12-07 · 维护：Yonty Bot contributors

## 目的

把用户自己登录好的编程智能体 CLI 接进 IM，做成一个有协调人、项目里每件事有一个负责人、能后台干活的团队。负责人是“事 + 档案”，会话可以换。目标是成为 Yonty 的一个子应用，也能单独用。架构和路线见 [docs/architecture.md](docs/architecture.md)。

## 目录地图

| 路径 | 放什么 | 进 Git |
| --- | --- | --- |
| `AGENTS.md` / `CLAUDE.md` / `README.md` / `README.en.md` | L1：目的、目录地图、规则；接手入口；对外介绍（中文、英文） | 是 |
| `VERSION` / `LICENSE` | 版本号（唯一来源）；MIT | 是 |
| `app/` | 运行代码和实例模板：`bridge.py`（配置、状态和入口；按功能拆出 `bridge_channels.py` 飞书企微收发、`bridge_turns.py` 聊天一轮、`bridge_marks.py` 命令记录和身份套接字、`bridge_commands.py` 人发的命令和派活、`bridge_watch.py` 后台定时看的事、`bridge_routing.py` 路由和成员直达、`bridge_relay.py` 任务回报交成员的上级（送不到才交主控）、`bridge_ambient.py` 旁听、`bridge_perms.py` 权限请求的执行器、飞书卡片的发和收、统一排按钮 `btn_rows`、`bridge_menu.py` 飞书自定义菜单点击回的卡片和“对话”按钮）、`tasks.py`（任务的数据、状态机、存储和命令行；拆出 `tasks_quota.py` 花费额度、`tasks_team.py` 负责人和档案、`tasks_run.py` 后台运行、`tasks_box.py` 沙箱、`tasks_finish.py` 闸门和收尾、`tasks_cloud.py` 云端执行。拆出去的只放代码，全局名字经 `br.`/`tk.` 现取，原模块按 `__all__` 绑回，别处照旧用 `bridge.名字`、`tasks.名字`）、`delivery.py`（投递）、`scheduler.py`（定时任务）、`resources.py`（按资源放行）、`devices.py`（设备租约）、`actions.py`（动作）、`grants.py`（读权限申请：主人批了服务替智能体读）、`perms.py`（权限请求：允许一次、总是允许、拒绝，超时自动拒绝并挂起，4.1）、`keyed.py`（稳定键内容的规范化代次登记）、`review.py`（PR 自动评审：挑 GitHub 合并请求事件、起评审成员的一轮、评完用登记过的动作贴评论，5.0）、`members.py`（成员、线、触发器、成员权限审批和 token 策略，4.0；成员档案、项目主负责人和 `state/projects.json`、临时成员、5.0 迁移 `migrate5`）、`docs-agent/`（给智能体读的产品说明：`准则.md` 是系统准则，每个会话都带（主控聊天放在最前，S9）；`总览.md` 只有聊天会话带；`主控.md` 是主控守则瘦身后挪出来的细则（命令写法、任务回报收尾、同事派活），不进成员的主题清单；其余（含 `版本负责人.md`、`项目.md`、可选读的 `项目负责人参考.md`）用 `tasks.py docs 主题` 读，成员和任务会话的提示里带主题清单，每篇首部的 `> 一句话` 就是清单上的说明）、`webhook.py`（外部事件入口和盯着的工作）、`deps.json`（系统依赖清单，启动、`/status`、`/upgrade` 按它查）、`fsio.py`（实例状态原子写的唯一入口：随机临时名加 O_EXCL，不跟软链接；`write` 的 `mode` 给密钥文件 0600；`create` 独占新建、`read` 读也都不跟软链接）、`i18n.py`（中英双语文案、协议词别名和实例语言的地基，智能体自动发现与模型清单文案、成员权限生效回执、动作和设备的范围拒绝提示已接入）、`present.py`（给人看的回执展示地基：状态词、实例时区时间、时长、路径短写、详情折叠）、`outbox.py`（沙箱的发件箱）、`team.py`（方案、看板、停工、派活闸门：一个版本一个负责人）、`updates.py`（查更新、装更新）、`rules_size.py`（主控系统提示的拼法、agy 超 24KB 时各节字节数，`tasks.py` 和 `scaffold.py` 共用，5.0）、`wfpath.py`（工作流正文的安全读取入口、workflow 形状归一、软链接/硬链接和私密/凭据/系统目录判断，以及逐级 dir_fd 打开、原子写和安全删除助手，`members.py`、`team.py`、`tasks_box.py`、`scaffold.py`、`private_guard`、`skillhub.py`、`pack.py` 共用）、`skillhub.py`（SkillHub 的登记、哈希、挂载、完整性和提示清单）、`agent_updates.py`（底层 Agent 程序的版本检测、`/agents update` 一键更新、更新后自检、自检不过暂停派活，记在 `state/agents-versions.json`，5.0）、`upgrade.py`（`/upgrade` 起的升级单元，新服务起不来就回滚）、`decide.py`（决策点和影子记录）、`agents.py`（智能体适配层）、`gate.py`（验证闸门怎么跑）、`ops.py`（操作表：智能体请服务办事的命令，字段、帮助和 JSON 回执都从它出）、`pack.py`（模式包 yonty.pack/v1 的安全读取、校验、答案解析和只读启用计划）、`feishu_tasks.py`（飞书任务同步）、`retro.py`（复盘数据）、`hooks/`（含 `device_guard.py`、`irreversible_gate.py`、`scope_guard.py`，别家智能体的总钩子 `agent_hook.py`、agy/Devin 钩子的兜底外壳、监管进程和外壳校验（`agy_hook.sh`、`devin_hook.sh`、`hook_supervisor.py`、`wire_check.py`）、Pi 的护栏扩展 `pi_guard.mjs`）、`roles/`（角色模板，不含项目经理：5.0 起项目由主负责人成员带）、`workflows/`（内置的项目工作流“版本负责人”，可用 `team.workflow` 换成用户自己的 skill，见 [docs/workflow.md](docs/workflow.md)）、`rules/`、`wecom_gateway.mjs`、`config.example.json`。第 1 步按层拆成包 | 是 |
| `UPGRADE.json` | 发布说明：低于哪版升级要等任务跑完、哪些版本有人工步骤 | 是 |
| `app/packs/` | 模式包样例：`default-division`、`pr-morning-summary`、`software-factory`、`gmail-summary`，格式规范见 [docs/packs.md](docs/packs.md)。不进实例（scaffold 只带显式清单里的文件） | 是 |
| `scripts/` | `scaffold.py` 生成或升级实例；`ids.sh` 查飞书 ID；`device-wrapper.sh` 装在设备上的命令入口，拒绝运行 claude | 是 |
| `scripts/ci/` | CI 的测试分法：`test-durations.txt`（测试文件历史耗时）、`split_tests.py`（按耗时切成几片、核对分法、跑一片）。每次触发都跑全量。说明见 [docs/ci.md](docs/ci.md) | 是 |
| `docs/` | 文档，入口 [docs/README.md](docs/README.md) 按上手、场景、原理、参考、排障分类：上手（`quickstart.md`、`setup.md`、`guide.md`）、场景（`usage.md`、`members.md`、`tasks.md`、`schedules.md`、`workflow.md`、`wecom.md`、`feishu-menu.md`、`webhook.md`）、原理（`architecture.md`、`boundary.md`、`cache.md`）、参考（`config.md`、`releasing.md`、`ci.md`）、排障（`troubleshooting.md`）。`archive/` 放已实现的方案（`plan-2.0.md`、`plan-protocol.md` 原路径是跳转页）。成员见 [docs/AGENTS.md](docs/AGENTS.md) | 是 |
| `docs/assets/` | README 和文档的图片：主视觉和示意图（生成的插画，`hero/`、`diagrams/`）、截图（`screenshots/`）、群聊场景（摆拍，`scenes/`），以及生成图和场景图的记录（`source/generated/`、`source/scenes/`）。单个不超过 5 MB，合计不超过 15 MB，更大走 Release 附件。见 [docs/assets/README.md](docs/assets/README.md) | 是 |
| `CHANGELOG.md` / `CONTRIBUTING.md` / `SECURITY.md` / `CODE_OF_CONDUCT.md` | 更新日志；协作指南；安全问题怎么报；行为准则 | 是 |
| `.github/` | `workflows/ci.yml`（唯一的 CI 工作流）、议题和合并请求模板 | 是 |
| `tests/` | 行为测试，不连 IM、不调真 Claude。按功能一个文件（`test_<功能>.py`），新测试写进对应功能的文件，不按评审轮次建文件；几组共用的基类和小工具在 `bases.py`。`test_i18n_static.py` 和 `i18n_baseline.json` 是中文字面量迁移期的静态棘轮（只许减不许增，不是行为测试）。`test_direct.py` 是 5.0 直达通道的主线和负向测试（成员名前缀、对话中、handoff、引用回复、回话原样直达）。`test_upward_relay.py` 是回程往上交（下级汇报只到上级成员，主负责人的话直达主人，送不到才交主控）。`test_direct_back.py` 是直达的回程和去程细节（10 分钟 10 条合成、回话回来源聊天、兜底、抄送账只记真送到的、留言不叫醒、deliver 的幂等和附件、引用识别、非 Claude 对话轮硬拦）。`legacy_marks.py` 把假模型照老写法写的脚本翻成命令记录（3.27 删了服务里的文字解析）；`test_stateguard.py` 是状态防护的攻击矩阵和会话进箱登记表；`test_agent_choice.py` 是智能体可用清单和按顺序选用；`test_default_agent.py` 是缺省智能体解析、能力登记和写死 Claude 棘轮；`test_pack.py` 是模式包校验、答案、条件和只读启用计划；`test_noclaude_chat.py` 是没装 Claude 时主控聊天、旁听、压缩和复盘的干净 PATH 夹具；`test_state_atomic_ratchet.py` 是状态原子性的 AST 棘轮（入口之外写句柄、自己起临时名、`threading.Lock`、带超时的 `subprocess.run` 逐处登记只许减）；`test_exec_path_ratchet.py` 是按 PATH 名字找程序的存量登记（`app/` 里引用 `shutil.which`、起子进程的函数被提到、读写 PATH 只许在登记处，没有 `.py` 的 Python 脚本按 shebang 也扫，只许减；新代码的智能体程序走 `agents._exe()`）和钩子外壳不从 PATH 取程序的行为测试（PATH 上什么都没有时追踪外壳） | 是 |
| `.agents/skills/` | 仓库级 skill：`verify-yonty-bot/`（验证 skill：SKILL.md、可执行的 `ctl` 小工具、`features/` 功能地图）。改 app/ 后照它自证 | 是 |
| `.claude/skills/` | 指向 `.agents/skills/` 的相对软链接（兼容 Claude 系工具），不另放内容 | 是 |
| `_tmp/verify/evidence/` | 验证证据：照验证 skill 自证留下的 JSON 回执。合并请求正文贴关键证据，证据文件不提交 | 否 |
| `_tmp/` | 临时产物，任务结束即删 | 否 |
| 实例目录 | 配置、守则、`prompts/`（常驻提示词，见 [docs/config.md](docs/config.md)）、聊天和任务状态。在仓库外，不进 Git | 否 |

## 退出标准（第一阶段）

- 作者自己的实例完全跑在本仓库上，连续两周没有退回旧的 skill 模板。
- 至少一个真实任务由 Codex 运行时跑完。
- 新用户照 README 半小时内搭起一个实例。

## 主线

私聊派活（经主控分发，或直接对成员说）→ 项目主负责人拆活 → 任务（交给线上的成员）在后台跑 → 回报给上级（主负责人的话直达主人）→ 合并请求。每个 PR 都要保证这条主线的测试通过。

## 规则

- 不提交任何实例数据：真实的用户名、群和用户 ID、应用凭证、云端环境 ID、私人路径。`tests/` 里有扫描，提交前跑 `python3 -m unittest discover tests`。
- 改任务状态只能经过 `tasks.update`，它按 `TRANSITIONS` 表校验，不在表里的转换报错。`_force` 只给测试造场景用。
- 写实例状态只经 `fsio.write_json` / `fsio.write`（要逐级确认父目录的用 `wfpath.write_atomic`）。入口之外自己开写句柄、自己起临时名、自己起 `threading.Lock()`、带 `timeout` 的 `subprocess.run`，都要在 `tests/test_state_atomic_ratchet.py` 的登记表里写明为什么，条数只许减；固定的和只带 pid 的临时名登记不了，直接红。
- 写进提示词的规矩，能改成代码或钩子硬拦的就不要只写在提示词里。这条只管 bot 自己的规矩（身份、权限、任务状态、投递）。每个人干活的办法（怎么定版本、怎么拆、怎么验收）不写进 bot 的提示词和代码，放进可替换的工作流 skill，见 [docs/workflow.md](docs/workflow.md)。
- 新增、移动、改名文件后，按 L3 → L2 → L1 更新目录地图。
- 旧的 feishu-claude-bot skill 停在 3.2.2，只修 bug；新功能只进本仓库。
