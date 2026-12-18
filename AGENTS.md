# Yonty Bot · Agent Guide（L1）

> 6.2.1 · 2026-12-18 · 维护：Yonty Bot contributors

## 目的

把用户自己登录好的编程智能体 CLI 接进 IM，做成一个有协调人、项目里每件事有一个负责人、能后台干活的团队。负责人是“事 + 档案”，会话可以换。目标是成为 Yonty 的一个子应用，也能单独用。架构和路线见 [docs/architecture.md](docs/architecture.md)。

## 目录地图

| 路径 | 放什么 | 进 Git |
| --- | --- | --- |
| `AGENTS.md` / `CLAUDE.md` / `README.md` / `README.en.md` | L1：目的、目录地图、规则；接手入口；对外介绍（中文、英文） | 是 |
| `VERSION` / `LICENSE` | 版本号（唯一来源）；MIT | 是 |
| `app/` | 运行代码和实例模板。两个主模块 `bridge`（配置、状态和入口）和 `tasks`（任务的数据、状态机、存储和命令行）；按功能拆出去的 `bridge_*.py`、`tasks_*.py` 只放代码，全局名字经 `br.`/`tk.` 现取，原模块按 `__all__` 绑回，别处照旧用 `bridge.名字`、`tasks.名字`。子目录：`channels/`（渠道登记表、中立模型、能力表和各渠道对象，含假 IM）、`platforms/`（代码平台登记表、能力表和适配器；建合并请求、查状态、webhook 验签、评审事件、动作样例和云端克隆都走它）、`docs-agent/`（给智能体读的产品说明）、`hooks/`（护栏钩子）、`roles/`（角色模板，不含项目经理：5.0 起项目由主负责人成员带）、`rules/`（守则模板）、`workflows/`（内置的项目工作流“版本负责人”，可用 `team.workflow` 换成用户自己的 skill，见 [docs/workflow.md](docs/workflow.md)，其下 `en/` 放英文版）；`docs-agent/`、`rules/`、`roles/`、`workflows/` 下的 `en/` 放同名文件的英文版，英文实例读它、缺了退回中文原件。模块文件名不写在这里：每个模块管什么见 [app/AGENTS.md](app/AGENTS.md)（L2，加模块只改它）；分层见 [docs/architecture.md](docs/architecture.md) 第 1 节 | 是 |
| `UPGRADE.json` | 发布说明：低于哪版升级要等任务跑完、哪些版本有人工步骤 | 是 |
| `scripts/` | `setup.py` 上手向导；`scaffold.py` 生成/升级实例；`scaffold_manifest.py` 实例软链清单；`recover_install.py` 启动前按换入日志回滚；`export_event_shapes.py` 导出渠道事件形状；`guard_replay.py` 升级前重放成功调用、对新旧护栏列新增拦截（标准库）；`ids.sh` 查飞书 ID；`device-wrapper.sh` 设备命令入口，拒绝运行 claude | 是 |
| `scripts/ci/` | CI 的测试分法和 Linux 容器矩阵：`test-durations.txt`（测试文件历史耗时）、`split_tests.py`（按耗时切成几片、核对分法、跑一片）、`linux_matrix*.py/sh`（六个发行版容器里装、升、起服务自检）。每次触发都跑全量；容器矩阵的跑法和说明见 [docs/ci.md](docs/ci.md) | 是 |
| `docs/` | 文档，入口 [docs/README.md](docs/README.md) 按上手、场景、原理、参考、排障分类：上手（`quickstart.md`、`setup.md`、`guide.md`）、场景（`usage.md`、`members.md`、`tasks.md`、`schedules.md`、`workflow.md`、`wecom.md`、`feishu-menu.md`、`webhook.md`）、原理（`architecture.md`、`boundary.md`、`cache.md`）、参考（`config.md`、`releasing.md`、`ci.md`）、排障（`troubleshooting.md`）。`archive/` 放已实现的方案（`plan-2.0.md`、`plan-protocol.md` 原路径是跳转页）；`en/` 放 8 篇用户文档英文版（文件名同中文原文）。成员见 [docs/AGENTS.md](docs/AGENTS.md) | 是 |
| `docs/assets/` | README 和文档的图片：主视觉和示意图（生成的插画，`hero/`、`diagrams/`）、截图（`screenshots/`）、群聊场景（摆拍，`scenes/`），以及生成图和场景图的记录（`source/generated/`、`source/scenes/`）。单个不超过 5 MB，合计不超过 15 MB，更大走 Release 附件。见 [docs/assets/README.md](docs/assets/README.md) | 是 |
| `CHANGELOG.md` / `CONTRIBUTING.md` / `SECURITY.md` / `CODE_OF_CONDUCT.md` | 更新日志；协作指南；安全问题怎么报；行为准则 | 是 |
| `.github/` | `workflows/ci.yml`（唯一的 CI 工作流）、议题和合并请求模板 | 是 |
| `tests/` | 行为测试，不连 IM、不调真 Claude。按功能一个文件（`test_<功能>.py`），新测试写进对应功能的文件，不按评审轮次建文件；几组共用的基类和小工具在 `bases.py`。验收测试只看约定写、不看实现，负责人不要改，5.0 起文件名用 `test_acc_*.py`。静态棘轮不是行为测试，登记表和基线只许减，新写的文件名用 `test_*_ratchet.py`。不写具体测试文件：某个测试干什么看它自己的文件头，加测试不改这里 | 是 |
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
- 写实例状态只经 `fsio.write_json` / `fsio.write` / `fsio.patch_json`（要逐级确认父目录的用 `wfpath.write_atomic`；实例 `config.json` 的局部改动只走 `patch_json`）。入口之外自己开写句柄、自己起临时名、自己起 `threading.Lock()`、带 `timeout` 的 `subprocess.run`，都要在状态原子性棘轮（`tests/` 下名字带 `atomic` 的 `test_*_ratchet.py`）的登记表里写明为什么，条数只许减；固定的和只带 pid 的临时名登记不了，直接红。
- 起外部程序只认绝对真实路径，不按 PATH 名字找：`app/` 里引用 `shutil.which`、起子进程的函数被提到、读写 PATH，只许在登记过的位置；新代码的智能体程序走 `agents._exe()`。存量在找程序的棘轮（`tests/` 下名字带 `exec_path` 的 `test_*_ratchet.py`）里逐处登记并写明为什么，只许减。
- 写进提示词的规矩，能改成代码或钩子硬拦的就不要只写在提示词里。这条只管 bot 自己的规矩（身份、权限、任务状态、投递）。每个人干活的办法（怎么定版本、怎么拆、怎么验收）不写进 bot 的提示词和代码，放进可替换的工作流 skill，见 [docs/workflow.md](docs/workflow.md)。
- 新增、移动、改名文件后，按 L3 → L2 → L1 更新目录地图（L2 是 `app/AGENTS.md`、`docs/AGENTS.md`）。L1 只在层次或规矩变了时才改：加一个测试文件或 `app/` 模块，写好它自己的文件头、改 L2 就够。L2 单个不超过 8KB，只写目录职责和成员清单（每个文件一行：放什么），不按任务累积说明；做法、来历和细节写进文件头（L3）或 docs/，测试卡着。
- 前身 skill 停在 3.2.2，只修 bug；新功能只进本仓库。
