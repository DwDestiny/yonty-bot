# Yonty Bot

> 6.13.0 · 2026-12-28 · MIT · English is now the default in [README.md](README.md) · [简体中文](README.zh-CN.md)

**This file is kept for compatibility with old links.** The full English-first homepage, screenshots, comparison table and installation paths moved to [README.md](README.md). The Chinese homepage is [README.zh-CN.md](README.zh-CN.md).

**Give coding agents work from a Feishu/Lark or WeCom group chat.** A coordinator only coordinates; each project has one standing project lead member; each job goes to one worker that finishes on its own branch in the background. The service re-runs your verify command and reports PASS only when it passes. It works with Claude Code, Antigravity (agy), Devin, Pi and ZCode. Standing members keep a persistent, bucket-isolated chat workspace, so multi-turn conversations continue across turns and `_tmp/` drafts survive.

[![CI](https://img.shields.io/github/actions/workflow/status/DwDestiny/yonty-bot/ci.yml?branch=main&label=CI)](https://github.com/DwDestiny/yonty-bot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/DwDestiny/yonty-bot?label=release)](https://github.com/DwDestiny/yonty-bot/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Live Homepage](https://img.shields.io/badge/Live%20Homepage-dwdestiny.github.io%2Fyonty--bot-blue)](https://dwdestiny.github.io/yonty-bot/)

<p align="center">
<img src="docs/assets/hero/hero.en.webp" alt="“Done” doesn't count. The service re-runs the check itself. Fail, and it goes back. Signs along a road read Chat request, Start and Says done. A red barrier stops the task, a receipt reads npm test · 1 failed, 11 passed, and PASS and You merge wait beyond the barrier." width="100%">
</p>

- **Verify-Gate:** when a task says it is done, the service re-runs the verify command, sends failures back to the same worker (twice by default), and reports PASS or BLOCKED.
- **Bring ANY coding agent:** Claude Code, Antigravity (agy), Devin, Pi and ZCode share one adapter layer and the same in-process, fail-closed guard chain.
- **Dual-gear personality and sub-2s warm replies:** daily playful `tsundere` voice, battle face on failures or approvals, warm process reuse and in-process cached guards.
- **30-second local demo and 1-line install:** [`python3 scripts/demo.py --auto --fast`](scripts/demo.py) needs no credentials or network; install paths include [`bash install.sh`](install.sh), [`python3 scripts/setup.py`](scripts/setup.py), [`pip install -e .`](pyproject.toml) and [`docker compose -f docker/docker-compose.yml up`](docker/docker-compose.yml). The unified CLI entry is [scripts/cli.py](scripts/cli.py) (`yonty-bot version|demo|doctor|setup|proto|help`). The container's default `CMD` runs the safe four-scenario demo (`cli.py demo --auto`); for production self-hosting, mount an instance created outside the checkout (`python3 scripts/setup.py` defaults to `~/work/mybot`; set `YONTY_INSTANCE_DIR=~/work/mybot`) and override `command` to start `bridge.py` per the comments in [docker/docker-compose.yml](docker/docker-compose.yml) (image: [docker/Dockerfile](docker/Dockerfile)).

<p align="center">
<img src="docs/assets/demo/demo.en.gif" alt="13-keyframe animated walkthrough: streaming coordinator reply with the tsundere/battle-face switch, a background worker says done, the service re-runs the verify command, a failed test is sent back for rework, PASS returns and a draft pull request is ready." width="100%">
</p>

<p align="center">
<img src="docs/assets/diagrams/flow.en.webp" alt="From one message to a pull request (6.x diagram): coordinator, project lead, workers, approval, draft PR, verify re-run, review and PASS." width="640">
<img src="docs/assets/diagrams/layers.en.webp" alt="Coordinator, Project Lead, Background Workers (6.x diagram): member roster, multi-engine branches, in-process guards and service." width="640">
<img src="docs/assets/diagrams/gate.en.webp" alt="Re-run check: done doesn't count (6.x diagram): PASS, BLOCKED, rework up to twice, stronger model or BLOCKED." width="640">
<img src="docs/assets/diagrams/boundary.en.webp" alt="What is blocked and what isn't (6.x diagram): identity, in-process fail-closed hooks, approvals, leftovers and the shared multi-engine sandbox." width="640">
</p>

Talk to a member directly with `/talk <member>` and return to the coordinator with `/back`. A teammate's code change waits for your approval; a teammate's question is answered on the spot. If a task has no verify command, the service does not re-check it, and the result says so.

## Docs

- Full English homepage: [README.md](README.md) · 中文首页：[README.zh-CN.md](README.zh-CN.md)
- Quick start: [docs/en/quickstart.md](docs/en/quickstart.md) · Setup: [docs/en/setup.md](docs/en/setup.md)
- Architecture: [docs/en/architecture.md](docs/en/architecture.md) · Tasks: [docs/en/tasks.md](docs/en/tasks.md) · Boundaries: [docs/en/boundary.md](docs/en/boundary.md)
- FAQ: [docs/en/faq.md](docs/en/faq.md) · Comparison: [docs/en/comparison.md](docs/en/comparison.md)
- Usage: [docs/en/usage.md](docs/en/usage.md) · Troubleshooting: [docs/en/troubleshooting.md](docs/en/troubleshooting.md)
- Members: [docs/en/members.md](docs/en/members.md) · Schedules: [docs/en/schedules.md](docs/en/schedules.md) · WeCom: [docs/en/wecom.md](docs/en/wecom.md)
- Proto: [docs/en/proto.md](docs/en/proto.md)
- All docs: [docs/README.md](docs/README.md)

For contributing, see [CONTRIBUTING.md](CONTRIBUTING.md). For security problems, see [SECURITY.md](SECURITY.md). For changes between versions, see [CHANGELOG.md](CHANGELOG.md). License: [MIT](LICENSE). The hero image and diagrams are AI-generated and are not covered by the MIT license; see [docs/assets/README.md](docs/assets/README.md#来源与许可).
