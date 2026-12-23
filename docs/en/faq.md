# FAQ

[中文](../faq.md) | [English](faq.md)

> 6.6.0 · 2026-12-20 · Maintained by: Yonty Bot contributors

## Getting started

**What can I see in 30 seconds without installing anything?** Run `python3 scripts/demo.py --auto --fast` from the repository root. It creates a temporary instance and drives the real router, task store, approval gate and verify gate with a fake IM and a deterministic agent stub. It needs no API key, IM credentials or network, and cleans up on exit. Drop `--auto --fast` for the interactive walkthrough.

**How do I install it?** Start with `python3 scripts/setup.py`, which generates the instance and prints the service install commands. On a fresh Linux server you can run `curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash` (or `bash install.sh` in a cloned checkout): it verifies Python 3.9+ and git, clones or updates the source, and starts the interactive `scripts/setup.py` wizard (`--demo` runs the 30-second local demo instead). You can also use `pip install -e .` for the `yonty-bot` CLI, or run `docker compose -f docker/docker-compose.yml up` from the repository root (see [docker/docker-compose.yml](../../docker/docker-compose.yml)): the image's default `CMD` runs the safe four-scenario demo (`cli.py demo --auto`), and for production self-hosting mount an instance created outside the checkout (default `~/work/mybot`; set `YONTY_INSTANCE_DIR=~/work/mybot`) and override `command` to start `bridge.py` as the compose comments describe (see [README](../../README.md)). Full steps and acceptance checks are in [quickstart.md](quickstart.md).

**Which chat platforms are supported?** Feishu/Lark and WeCom, at the same time if you want. They share one rules file and member roster. Slack and Telegram are not supported.

**Which coding agents are supported?** Claude Code, Antigravity (agy), Devin, Pi and ZCode. Claude Code is the main line; ZCode is off by default and needs a launcher you provide. Codex is not implemented yet. See [config.md](../config.md) (Chinese).

**How do I talk to one member directly?** Use `/talk <member>` and `/back` to return to the coordinator. In a direct message you can also start with `Member:` or `@member`. See [usage.md](usage.md).

## Verification and tasks

**What does "done doesn't count" mean?** For a task with a verify command, the service re-runs that command in the worktree when the task says it is done. A failure goes back to the same task as the next prompt, up to twice by default; a task that still fails switches to a stronger model, or comes back as BLOCKED. A task without a verify command reports that the service did not re-check it. See [tasks.md](tasks.md) and the [gate diagram](../assets/diagrams/gate.en.webp).

**Why is there already a draft pull request before the result?** A default Claude task pushes its branch and opens a draft PR first, and the service re-runs verification afterwards. Claude cloud tasks and ZCode tasks work the other way around: the service opens the draft only after the re-run passes. A draft does not mean verified; read the result. Drafts work on GitHub and Alibaba Cloud Codeup; elsewhere you get the branch name.

**Why one pull request per version?** The project lead sets the version, splits the work and accepts the result. One version gets one plan, one lead and one draft PR. Only independent checks, blocks that need another machine or toolset, and the review run as separate tasks. See section 1 of [tasks.md](tasks.md).

**How do tasks relate to members?** A member is a standing agent with a dossier, permissions and a superior; the first member of a project is the project lead. Sessions can rotate; the member and dossier stay. `/talk` addresses a member, not a particular session. See [members.md](members.md).

## Cost and data

**Do I need my own subscription?** Yes. Yonty Bot is free under MIT, but it drives agent CLIs already signed in on your machine and uses your Claude or other vendor account and quota. The optional decision API defaults to the local `rules` backend, with no network and no cost. See [config.md](../config.md) and "Cost and subscription" in the [README](../../README.md).

**Where are config and chat history stored?** In the instance folder, outside the repository and out of Git. The repository contains no real user names, group/user IDs, credentials or private paths, and tests scan for them. See [boundary.md](boundary.md).

**What are the security boundaries?** Identity comes only from the sender ID Feishu or WeCom provides; teammates' code changes wait for the owner's approval; hooks enforce rules on command text and fail closed. Ordinary chats and tasks run outside a sandbox; scoped tasks and ZCode tasks run inside one, without network isolation. Both what is blocked and what is not are in [boundary.md](boundary.md) and the [boundary diagram](../assets/diagrams/boundary.en.webp).

**Can it run on macOS or Windows?** A Linux server with systemd is recommended (Debian 12/13, Ubuntu 22.04/24.04, Rocky Linux 9, latest Fedora are supported). macOS may work but is not tested; service alerts and `/upgrade` need systemd. Windows and Alpine are not supported.

## Docs and contributing

**Which docs have English versions?** Under `docs/en/`: quickstart, setup, usage, troubleshooting, members, schedules, wecom, feishu-menu, architecture, tasks, boundary, faq, comparison and proto. The remaining reference is mostly Chinese. Start from [README](../../README.md) and the [docs index](../README.md).

**How do I report a security issue?** Follow [SECURITY.md](../../SECURITY.md) and report it privately; do not open a public issue.

**How can I contribute?** See [CONTRIBUTING.md](../../CONTRIBUTING.md), [AGENTS.md](../../AGENTS.md) and the verification skill before changing code.
