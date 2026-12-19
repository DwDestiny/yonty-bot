# Comparison: from a chat request to a verified pull request

[中文](../comparison.md) | [English](comparison.md)

> 6.5.0 · 2026-12-20 · Maintained by: Yonty Bot contributors

This comparison only reflects READMEs and public notes read on 2026-11-25. A feature missing from a README does not mean the project lacks it. Read the other project's current docs and verify before choosing. Related projects:

- [cc-connect](https://github.com/chenhg5/cc-connect): several agents, several chat platforms, web console direction.
- [emdash](https://github.com/generalaction/emdash): desktop workbench direction.
- [lark-coding-agent-bridge](https://github.com/zarazhangrui/lark-coding-agent-bridge): one-command plus QR-scan Feishu bridge with lists of users, groups and admins.
- [wardendeck](https://github.com/bocoboho/wardendeck): per-call approval of tool use and an audit log.
- [orcha](https://github.com/Ink-dark/orcha), [cc-lark](https://github.com/yixin-1024/feishu-claude-code): multi-agent division of work or review by another vendor's model.

## Feature comparison

| Dimension | Yonty Bot | cc-connect | lark-coding-agent-bridge | wardendeck | emdash | orcha / cc-lark |
|---|---|---|---|---|---|---|
| Main goal | Chat request -> isolated branch work -> service re-runs the check -> draft PR | Several chat platforms with several agents | Fast Feishu integration with Claude Code | Tool-use approval and audit | Desktop agent workbench | Multi-agent / Feishu with Claude |
| Chat surfaces | Feishu/Lark, WeCom | Several (README) | Feishu/Lark | Not a chat bridge | Desktop | Feishu/Lark |
| Agents | Claude Code, agy, Devin, Pi, ZCode | Several (README) | Claude Code | n/a | Several (README) | Multi-agent / Claude |
| Service re-runs your verify command | Yes (fail-closed, rework, escalation, BLOCKED) | Not described | Not described | n/a | Not described | Not described |
| One job, one isolated branch and draft PR | Yes, one lead and one draft PR per version | Not described | Not described | n/a | Not described | Not described |
| Owner approval for teammate changes, then teammate rights | Yes, 24-hour default expiry, scoped permissions | Not described | Per-call approval via wardendeck | Per-call approval and audit | Not described | Not described |
| Identity only from IM sender ID | Yes | Not described | Feishu account | n/a | n/a | Not described |
| One guard chain and sandbox across engines | Yes (in-process, fail-closed) | Not described | No (Claude Code only) | Tool layer | Not described | Not described |
| Self-hosted / license | Self-hosted, MIT | Self-hosted | Self-hosted | Self-hosted | Desktop app | Self-hosted |

## Who it fits

- **Yonty Bot:** you want a closed loop from a chat request to verification: a project lead splits work, a worker runs on its own branch, the service re-runs the verify command and reports PASS only if it passes, and a draft PR comes back. Teammates can change code but only after you approve.
- **cc-connect, emdash, orcha and similar:** you care more about multiple platforms, a desktop workbench or multi-agent orchestration, and you will add your own verify gate and approval boundary.
- **wardendeck:** you only need per-call tool approval and an audit layer.
- **lark-coding-agent-bridge:** you want the lightest Feishu-to-Claude-Code bridge.

## What Yonty Bot does not cover

- No web admin console; everything happens in chat.
- Only Feishu/Lark and WeCom; no Slack or Telegram.
- Ordinary chats and tasks run outside a sandbox, and the network is not isolated; scoped tasks and ZCode tasks run in a sandbox.
- A task without a verify command is not re-checked; a read-only role that made no commit skips the check.
- macOS is untested; Windows and Alpine are unsupported; Codex is not implemented yet.
- Full boundaries are in [boundary.md](boundary.md); the diagrams are under [assets/diagrams](../assets/diagrams/).
