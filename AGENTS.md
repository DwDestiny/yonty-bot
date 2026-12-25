# Yonty Bot · Agent Guide（L1）

> 6.10.1 · 2026-12-25 · 维护：Yonty Bot contributors

## 目的

把用户自己登录好的编程智能体 CLI 接进 IM，做成一个有协调人、项目里每件事有一个负责人、能后台干活的团队。负责人是“事 + 档案”，会话可以换。目标是成为 Yonty 的一个子应用，也能单独用。架构和路线见 [docs/architecture.md](docs/architecture.md)。

## 目录地图

| 路径 | 放什么 | 进 Git |
| --- | --- | --- |
| `AGENTS.md` / `CLAUDE.md` / `README.md` / `README.zh-CN.md` / `README.en.md` | L1：目的、目录地图、规则；接手入口；对外介绍（英文首页、中文、旧英文链接兼容） | 是 |
| `VERSION` / `LICENSE` / `CITATION.cff` | 版本号（唯一来源）；MIT；引用元数据（CFF 1.2.0） | 是 |
| [install.sh](install.sh) / [pyproject.toml](pyproject.toml) / [docker/](docker/) | 安装入口：一行安装脚本（Python ≥3.9）、可编辑包元数据、仓库外挂载容器部署；与既有 `scripts/setup.py` 并存 | 是 |
| `app/` | 运行代码和实例模板。两个主模块 `bridge`（配置、状态和入口）和 `tasks`（任务的数据、状态机、存储和命令行）；拆出的 `bridge_*`、`tasks_*` 只放代码，全局名字经 `br.`/`tk.` 现取，原模块按 `__all__` 绑回，别处照旧用 `bridge.名字`、`tasks.名字`。子目录 `channels/`（渠道和假 IM）、`platforms/`（代码平台适配器、合并请求、评审、webhook 和云端克隆）、`docs-agent/`（给智能体读的说明）、`hooks/`（护栏钩子）、`roles/`、`rules/`、`workflows/`（内置工作流“版本负责人”，可换成用户 skill，见 [docs/workflow.md](docs/workflow.md)）；`en/` 放英文版，缺了退回中文原件。模块清单见 [app/AGENTS.md](app/AGENTS.md)（L2）；分层见 [docs/architecture.md](docs/architecture.md) 第 1 节 | 是 |
| `UPGRADE.json` | 发布说明：低于哪版升级要等任务跑完、哪些版本有人工步骤 | 是 |
| `scripts/` | 统一命令行入口 [scripts/cli.py](scripts/cli.py)（`yonty-bot`）、30 秒零配置演示 [scripts/demo.py](scripts/demo.py)、`yonty-bot proto` 双模代理 [scripts/proto_proxy.py](scripts/proto_proxy.py) 与参考客户端 [scripts/proto_client_example.py](scripts/proto_client_example.py)、安装向导、实例生成/升级、软链清单、换入回滚、事件形状导出、护栏重放、查 ID、设备命令入口（拒绝运行 claude） | 是 |
| `scripts/ci/` | CI 分法和 Linux 容器矩阵，见 [docs/ci.md](docs/ci.md)；每次触发跑全量 | 是 |
| `docs/` | 文档，入口见 [docs/README.md](docs/README.md)（上手、场景、原理、参考、排障）；定时任务见 `schedules.md`；`archive/` 放已实现方案和 1.x–4.x 更新日志归档，`en/` 放英文用户与核心文档。成员见 [docs/AGENTS.md](docs/AGENTS.md) | 是 |
| `docs/assets/` | 图片和生成记录；单个 ≤5 MB，合计 ≤15 MB，更大走 Release 附件。见 [docs/assets/README.md](docs/assets/README.md) | 是 |
| `site/` | 零构建 GitHub Pages 双语官网与交互文档中心，成员清单见 [site/AGENTS.md](site/AGENTS.md) | 是 |
| `CHANGELOG.md` / `CONTRIBUTING.md` / `SECURITY.md` / `CODE_OF_CONDUCT.md` | 更新日志；协作指南；安全问题怎么报；行为准则 | 是 |
| `.github/` | `workflows/ci.yml`（唯一 CI 工作流）、`workflows/pages.yml`（`site/` 静态官网 Pages 部署）、议题和合并请求模板 | 是 |
| `tests/` | 行为测试，不连 IM、不调真 Claude。按功能一个文件（`test_<功能>.py`），共用基类在 `bases.py`；验收测试 `test_acc_*.py` 只看约定写，负责人不要改；静态棘轮 `test_*_ratchet.py` 登记表和基线只许减。测试干什么看文件头 | 是 |
| `.agents/skills/` | 仓库级 skill：`verify-yonty-bot/`（验证 skill：SKILL.md、`ctl`、`features/` 功能地图）、`split-yonty-bot/`（拆活要点）、`ci-yonty-bot/`（CI 预检和分片核对）。改 app/ 后照验证 skill 自证 | 是 |
| `.claude/skills/` / `.agent/skills/` | 指向 `.agents/skills/` 的相对软链接，不另放内容 | 是 |
| `_tmp/verify/evidence/` | 验证证据 JSON 回执：合并请求正文贴关键证据，文件不提交 | 否 |
| `_tmp/` | 临时产物，任务结束即删 | 否 |
| 实例目录 | 配置、守则、`prompts/`（常驻提示词，见 [docs/config.md](docs/config.md)）、聊天和任务状态。在仓库外，不进 Git | 否 |

## 退出标准（第一阶段）

- 作者自己的实例完全跑在本仓库上，连续两周没有退回旧的 skill 模板。
- 至少一个真实任务由 Codex 运行时跑完。
- 新用户照 README 半小时内搭起一个实例。

## 主线

私聊派活（经主控分发，或直接对成员说）→ 项目主负责人拆活 → 任务（交给线上的成员）在后台跑 → 回报给上级（主负责人的话直达主人）→ 合并请求。每个 PR 都要保证这条主线的测试通过。

## 规则

- 不提交任何实例数据：真实的用户名、群和用户 ID、应用凭证、云端环境 ID、私人路径。`tests/` 里有扫描；提交前跑 `python3 -m unittest discover tests`。
- 改任务状态只能经过 `tasks.update`，它按 `TRANSITIONS` 表校验，不在表里的转换报错。`_force` 只给测试造场景用。
- 写实例状态只经 `fsio.write_json` / `fsio.write` / `fsio.patch_json`（逐级确认父目录用 `wfpath.write_atomic`；`config.json` 局部改只走 `patch_json`）。入口外自己开写句柄、起临时名、起 `threading.Lock()`、带 `timeout` 的 `subprocess.run`，都要在状态原子性棘轮（`tests/` 下名字带 `atomic` 的 `test_*_ratchet.py`）登记并写明为什么，条数只许减。
- 起外部程序只认绝对真实路径，不按 PATH 名字找：`app/` 里引用 `shutil.which`、起子进程、读写 PATH 只许在登记位置；新代码的智能体程序走 `agents._exe()`。存量登记在 `exec_path` 棘轮（`test_*_ratchet.py`）并写明为什么，只许减。
- 写进提示词的规矩，能改成代码或钩子硬拦的就不要只写在提示词里。这条只管 bot 自己的规矩（身份、权限、任务状态、投递）。每个人干活的办法（怎么定版本、怎么拆、怎么验收）不写进 bot 的提示词和代码，放进可替换的工作流 skill，见 [docs/workflow.md](docs/workflow.md)。
- 新增、移动、改名文件后按 L3 → L2 → L1 更新目录地图；L1 只在层次或规矩变了时改，加测试或 `app/` 模块写好文件头、改 L2 就够。L2 单个不超过 8KB，只写目录职责和每文件一行说明，不按任务累积；细节写文件头（L3）或 docs/。
- 前身 skill 停在 3.2.2，只修 bug；新功能只进本仓库。
