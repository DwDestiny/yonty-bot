# Architecture and roadmap

[中文](../architecture.md) | [English](architecture.md)

> 6.13.0 · 2026-12-28 · Maintained by: Yonty Bot contributors

This page answers four questions: how the code is layered, how the team is organized (one job, one owner), how agents report and track progress, and how prompts, hooks and decisions are split by route. This English version summarizes the [Chinese reference](../architecture.md); commands and config keys are unchanged.

## 1. Layers

| Layer | What it owns | Where it lives |
|---|---|---|
| 1 Agent adapters | Calls each agent CLI and normalizes output into events (start, text, tool, usage, quota, result). Each adapter declares capabilities so adding an agent is one adapter, not an upper-layer change | `app/agents.py`, task command builders, stream parsing |
| 2 Scheduling and optimization | Session storage, cache policy (fixed prefix, warm-up, warm fork, compact before expiry), checkpoints, quota notices, stuck detection, verify gate, cloud execution | `bridge*` session tables and compaction, `tasks*` budget/quota/verify/cloud, `platforms/` (PRs, review events, webhook signatures, cloud clones) |
| 3 Team | Job + owner, dossier, helpers, task state machine, agent-to-agent messages, task-tree origin packet (owner's original words and additions travel unchanged) | `tasks*` roles, sibling records, events/inbox, `need_*`, `rules-snap.json`, `need.txt`; `members.py` |
| 4 Channels and identity | Messages in/out, identity, per-route prompt/hook/tool selection; Feishu shared gateway and WeCom | `channels/`, `bridge*` routing, ambient listen, task commands |
| 5 Resource admission | Every 5 seconds checks free memory and pressure, admits tasks by estimate, logs `state/decisions.jsonl` | `resources.py` |
| 6 Hook guards | Device leases, irreversible gate, permission scope, actions | `devices.py`, `actions.py`, `hooks/` |
| 7 Agent roles (5.0) | Coordinator (one per chat, coordinates only), members (standing, each with dossier, permissions and superior; project lead is a project's first member), execution layer | `bridge*`, `members.py` |
| 8 Delivery | Agent-to-agent messages by target and category, deduplicated, rate-limited, length-limited | `delivery.py` |
| 9 Schedules | Wakes background tasks on a timetable with a permission scope | `scheduler.py`, see [schedules.md](schedules.md) |
| 10 Standing prompts | Owner-defined long-term requirements assembled into the system prompt. Chats get rules, overview, rules file and prompts; members/tasks get rules, shared sections, member dossier, prompts and the product-doc list | `tasks.rules_for`, `rules_for_task`, `persona_*`; instance `prompts/` |
| 11 External events | Verifies, deduplicates and rate-limits incoming events, then passes them to the selected task as untrusted messages without identity | `webhook.py`, `bridge.hook_handle`, `watch_*` |
| Decision layer | Collects judgment points, keeps default behavior, can be swapped for a user decision model | rules and code, see `decide` in [config.md](../config.md) (Chinese) |

Upper layers see capabilities, not which CLI sits below. Identity is established once in layer 4; lower layers only see the route.

The adapter rules: the adapter layer is the bottom; adding a new agent means adding one adapter and registering it in `AGENTS`; before integrating an agent, read its official terms and call it only in officially allowed ways (for example headless CLI mode), never extracting or forwarding login tokens.

Current state (6.x): subtasks select an agent through the adapter layer (Claude Code, ZCode, agy, Pi, Devin); the 5.0 coordinator/project-lead/member model still applies. On top of the existing foundation (including the 3.x verify gate and versioned releases), 6.x adds the in-process fail-closed guard chain, bilingual docs, the 30-second zero-config demo, `install.sh`, the `yonty-bot` CLI and Docker deployment. `/talk` addresses a member directly. Zero-tool single-turn judgments go through `agents.zero_turn` with hooks denying every tool call.

## 1.1 Three agent roles

Since 5.0 there is only one mode (no `team.strict` switch; code in `app/team.py`):

- **Coordinator:** one per chat, coordinates only. Owner requests that need a member go through `tasks.py handoff --to <member>` (or `--project <project>`) with the owner's original words unchanged; it does not rewrite and does not dispatch worker tasks itself. The project lead breaks down and dispatches background tasks. A member's words go straight to the owner.
- **Member (5.0):** a standing agent with a dossier, permissions and a superior. A project's first member is the **project lead**: reads code, sets the version, registers the plan (`tasks.py plan` with a task sheet), dispatches per the sheet (`tasks.py dispatch`) and accepts results. Owner words reach it unchanged and its words go straight to the owner. Projects without a lead do not start. Details in [members.md](members.md).
- **Lead / worker (3.19):** one version gets one lead task: research, decide, write, self-test, run the full check and open the PR. Large reading happens through subagents in its own session. Review fixes go back to the same lead.
- **Separate tasks (3.19):** only two kinds, with a reason in the fourth column of the task sheet: `检查：理由` for independent checks (secret/privacy scan, clean install following the docs, independent acceptance tests) and `独立：理由` for genuinely independent blocks (another machine, another toolset). Separate tasks push their own branches and the lead merges them. The service checks only that a reason exists, plus a wide cap: at most `team.max_tasks` items per version (default 8, finished ones included, review excluded). Each task has its own worktree; conflicting files or unfinished dependencies queue automatically; each project runs at most `team.max_parallel` (default 4) at once.
- **Version:** a project job gets one plan, one lead and one PR per version; tests, CI, review and release happen once per version. A project runs one version at a time (3.17); the next version can be registered only after review starts (3.19). Release after merge also belongs to the lead and is not a separate task.
- **Review (3.19):** starts only after the lead and every separate task have finished; it merges only the lead's branch; separate branches not merged into the lead's branch count as required fixes. Round two keeps "review" in its title and shares one dossier with round one.
- **Workflow (3.22):** "one version, one lead, four-part task sheet, two review rounds" is the built-in workflow "release lead", not a bot rule. The project lead's description is split into `app/docs-agent/项目负责人参考.md` plus `--help` as the fixed interface, and the workflow skill body which can be replaced by a project's own skill; bot rules still cover identity, permissions, task state, verify gate, dispatch basics and "only one person changes the same thing at a time". See [workflow.md](../workflow.md) (Chinese).
- **Task tree and origin:** the owner's original words are stored verbatim in `need.origin`, append-only; additions by superiors along the way are recorded in each node's `adds`. Tasks receive the original packet bounded in `[来龙去脉]`, and the full text in `need.txt`; cloud tasks get the packet inline with local paths replaced. Reports from each level are passed up unchanged.
- **Close-out:** plans registered before 3.19 still close out the old way; new plans since 3.19 do not create a close-out task.
- **Operations commands (3.21–3.27):** `tasks.py handoff`, `instruct`, `task`, `drop-plan`, `stop`, `resume`, `plan`, `dispatch`, `schedule`, `board`, `handover`, `send`, `batch`; diagnostics `diag` and `cleanup` run immediately. Commands are collected from the main session's own Bash call, tagged by the service with a random turn marker, validated by field and stored under `state/turn_marks/`; text markers inside replies are no longer executed (3.27).
- **Receipts:** if a command submitted in a turn fails, the reply is not sent; the same session is asked to rewrite, at most twice, then the failure reason is sent. So "handed over / dispatched" means it really happened.
- **Explicit speaking (6.8.0):** speaking to people and asking the service to do things are two separate channels. Operations still go through the turn-inbox commands; speaking to people uses `tasks.py reply` to explicitly submit this turn's final reply (`--text` for one line, standard input for multiple lines) — once submitted, later output neither overrides it nor is sent twice. Turn close-out is judged by turn kind: an explicit reply wins first, then a yield (#110); coordinator interactive person-facing turns keep free-form replies (a stray residual quiet is ignored, and an empty reply is returned once for clarification); since 6.12.0 all member turns (including chat=True) speak explicitly via tasks.py reply — see the 6.12.0 subsection below; on explicit-only machine turns free text without a reply is not sent out, only recorded; other compatible turns go silent only when `quiet` was run. `quiet` is hard-banned on interactive turns; internal machine turns (task reports, deliveries) are silent by default, and speaking requires `reply`. Streaming cards stay mute for the whole turn when muted (including flush and empty pushes); multi-step streaming is protected against regression via `msg_seq`/`stream_peak`: from the second message on, once the pushed peak reaches 80 characters, a markedly shorter new segment (under 40 characters and less than a quarter of the peak) is dropped as a tail instead of overwriting the longer text already pushed. Why not the pure fully-explicit route: interactive turns keep free-form replies to preserve the streaming first-token experience — the card starts filling as soon as the model writes, instead of appearing all at once only after a final reply command.
- **Board and stop:** the service builds the board from task state and appends it only when it changes. Owners stop/resume one task with `/stop <short>#N` and `/resume <short>#N` (or `tasks.py stop/resume --task`); there is no project-level stop.

Messages between layers use delivery: `tasks.py send --to <target> --kind <category>`, deduplicated and rate-limited, see `delivery` in [config.md](../config.md) (Chinese). Task authorization and action approvals always go from the service straight to the owner.

## 2. Team: one job, one owner

- **Job:** a long-lived area in a project (a module, a business line) or something with an end (a migration).
- **Owner:** job + its dossier. A session is only the current body: if the cache is warm, continue the previous session; if cold, start a new session and read the dossier. To the outside it is always the same owner.
- **Coordinator:** one session per chat; talks with the user, decides which job a request belongs to, hands off work to the project lead via `tasks.py handoff`, receives reports and reports to people. It writes no code and does not dispatch worker tasks itself; the project lead breaks down and dispatches background tasks.
- **Helper:** a fresh session for a fresh pair of eyes, such as review; writes no code, does not replace the owner, writes opinions into the dossier.

Why: storing state in files and reading them in a fresh context is more reliable than relying on compaction alone (Anthropic, "Effective harnesses for long-running agents"); cache expires in one hour while chats are usually spaced further apart; the same job from any chat should be the same owner while permissions differ. Dossiers live in `state/team/<project>/<job>.json` and are written only by the service, merging sections from `tasks.py handover`.

Since 4.0 the owner became a named **member** and a job became a **line** (version lines end, standing lines do not); schedules and external events became **triggers** attached to a member. 5.0 adds member dossiers (intro, goal, persona, title) rendered into the member's system prompt, and the project lead replaces the old fixed project-manager session.

## 3. Messages between agents

`from`/`to` can be a person, coordinator, owner or helper. Owners do not talk to each other directly; cross-job messages go into the other's dossier; owner-coordinator messages go through storage. Delivery supports categories, deduplication, rate limits and length limits. See `delivery` in [config.md](../config.md) (Chinese) and section 2 of [tasks.md](tasks.md).

### Separating internal task audit from user-facing messages (since 6.11.0)

The audit surface and the user-facing communication surface are kept apart:

- **Audit surface**: `tasks.py handback` → `events.jsonl`, `/task <number>` (summary), `/task info <number>` (full text), subordinate→superior inbox (kept in full), coordinator `relay_prompt`. Internal audit records retained for service replay, history and diagnostics, no longer sprayed on screen to the owner.
- **User-facing surface**: coordinator streaming/`reply`, real-person chat rounds (`chat=True`; since 6.11.0 the last reply was delivered verbatim without concatenating the cross-agent `handover_note` chain, and since 6.12.0 they go through `tasks.py reply` uniformly, see below), explicit `send`/`ask`, 1–2 line concise service receipts, silent/concise decisions for system-triggered tasks, and bidirectional 30-minute session-reuse isolation between system-triggered rounds and human chat rounds (an explicit quoted reply to a system `ask` is allowed).
- **Automated tasks initiated by a webhook** (not intervened on by a human instruction): normal `done` is silent by default (decision log and copies; summary in `/task <number>`, full text in `/task info <number>`); when the owner truly needs to know or decide, use an explicit `send`/`ask`; failure/interruption always sends a 1–3 line concise alert.
- **Scheduled tasks** (`schedule`): normal `done` is not silent: a direct delivery round sends a 1–2 line concise service receipt (after an explicit `send --kind done` it is not repeated); a subordinate's scheduled report still goes in full to the superior's inbox and the woken lead's conversation round reports it verbatim to the owner; failure/interruption always sends a 1–3 line concise alert.
- **Real-person asynchronous delivery tasks and existing tasks woken by a webhook**: without an explicit `send --kind done` the service sends only a 1–2 line concise service receipt (with optional merge-request link and `/task <number>`); an explicit `send --to owner --kind done` suppresses the duplicate closing receipt; failure/interruption is never skipped (permission/privacy blocks and the cross-agent handover failure service note are retained).
- **Coordinator fallback and `RELAY_ON=False`**: without an explicit `tasks.py reply`, both go through `human_event_action` (webhook `done` silent; other non-chat deliveries send a 1–2 line concise service receipt, no longer dumping the raw `handback` on screen).
- **Failed/interrupted chat rounds**: when `chat=True` is `failed`/`lost`, `/task <number>` and `/task info <number>` also show the audit detail; since 6.12.0 `done` chat rounds also expose the audit detail.

### Explicit user-facing speaking and turn boundaries (since 6.12.0)

- **Unified `tasks.py reply`**: covers the coordinator and all member tasks (`chat=True` and `chat=False`) and carries only conclusions, suggestions and items awaiting a decision. Direct to the owner, or to the superior's inbox for subordinates; coordinator chat uses the original streaming reply slot, while member tasks go straight to the superior and stay in internal audit. The model's final natural-language output and `handback` are always internal audit only (`/task <number>` summary, `/task info <number>` full text, including `done` chat rounds).
- **Person-facing chat-round fallback**: when `reply`/`send`/`ask` is not explicitly called, the service automatically returns a reminder once in the same turn (`reply_nudge`); if still not explicit the second time, it downgrades to a 1–2 line concise receipt (`unspoken`, no multi-screen process log). A subordinate that already sent through `reply` (`reply_sent`) is not delivered twice at wrap-up.
- **Sandbox outbox signature boundary**: `outbox_drain` strictly follows the `bridge` `dl.KEY` signature boundary; deliveries written by the sandbox outbox carry no owner-identity signature and cannot forge one.
- **Chat-round repository write guard**: chat rounds (`FCB_CHAT=1`) may not use structured write tools to modify repository files directly; only `_tmp/` temporary drafts in the worktree are allowed, and reading the repository stays allowed. Repository changes land through a `tasks.py dispatch` delivery task, then `tasks.py reply` tells the user.
- **Strict-boundary release for `tasks.py act`**: `scope_guard.SERVICE_OPS` allows `act` only on a strict boundary (the preceding permission chain stays, only a single pure-argument action is allowed, heredoc and `--file`/`--spec`/`--register` are forbidden, and it does not enter `CTRL_OPS`/`TASK_CMDS`); `agy`/`Devin` members with `Bash` can run it outside the box through `SERVICE_MARK`, and `grant --file` is unaffected.
- **No-false-block positives**: normal delivery rounds reading/writing the repository, owner direct-message coordinator streaming replies and rule edits, chat rounds reading the repository and writing `_tmp/` drafts, and `agy`/`Devin` members with `Bash` running pure-argument `tasks.py act` and `grant --file` all keep working.

### Conversation layering and worktree boundaries (since 6.13.0)

- **Bucketed persistent chat worktrees**: chat rounds (`chat=True`) of resident members (including the project lead) reuse the direct `TASK_ROOT` subdirectory `chat-<repo>-<member>-<bucket>` (detached `HEAD`) per security bucket (`owner-p2p`, `p2p-<h12>`, `grp-<h12>`, `sys`) and keep `_tmp/` drafts, so `agy` and other agents constrained to the same `cwd` continue across tasks. Ordinary delivery tasks (`chat=False`) and temporary members still use their own `TASK_ROOT/<tid>` and `bot/` branch. `owner-p2p` is physically isolated from group buckets, and persistent worktrees are protected by a shared lock (resident members' worktrees are refused by automatic `cleanup`; archive cleanup safely creates an archive branch and only checks the explicitly recorded `bot/` archive branch).
- **Session heads isolated by bucket and model**: `_head_loc` stores chat heads in `chat_heads[bucket][model]`, keeps work heads for ordinary tasks and `owner-p2p` member tasks in `heads[model]`, and stores other non-empty security-bucket member/system work heads in `heads[model@bucket]`; buckets do not read or write each other, and an empty bucket fails closed as a new session. Private `/new` clears only the sender's security bucket (in a member's bound app or inside `/talk` it clears that member's `owner-p2p`; in the main bot private chat it clears every active member's `owner-p2p`; for a non-owner it clears only their own `p2p-<h12>`), and a task still running at reset time must not write its head back into the reset bucket.
- **Same-worktree mutex invariant**: a persistent worktree excludes only `running` tasks (one at a time per bucket) and does not block a `waiting` task. `tasks.py handoff --need <existing-root>` reuses a chat task when the root has no active node and an uncleaned same-bucket chat task exists within 30 minutes; a same-root follow-up records only one `oN`, and `--need new` still opens a new chat task.

## 4. Routing: split context by identity and scenario

Routing order:

1. Commands (including `/talk`, `/back`, `/members`, `/projects`, `/todo`). Feishu menu events and card buttons bypass routing; menu events return cards, button clicks are handled by the permission card handler. See [feishu-menu.md](feishu-menu.md).
2. Quoted replies and numbered replies such as `short.q1` go back to the sender (or back to the member unchanged if the sender is a member).
3. A group bound with `/bind`: words go directly to the project's lead member, without owner identity.
4. Owner's words starting with `Member:` / `@member` or in an active `/talk` conversation go straight to the member. `Coordinator:` leaves direct talk.
5. A short reply to exactly one waiting action.
6. Everything else goes to the coordinator.

Each route selects the prompt, hooks, tool list and model policy for that context. See section 2.1 and 4.1 for the detailed table in the [Chinese reference](../architecture.md).

## 5. Decision points

Judgment points (classification, risk, ambient speaking, verification escalation and so on) are collected behind one decision layer. The default `rules` backend runs locally with no network and no cost; optional external backends (`jev`, `openai`, `haiku`) are off by default and configured under `decide` in [config.md](../config.md) (Chinese). A decision log is written from day one; external backends start in shadow mode, recording without effect, then switch point by point.

## 6. Task state machine

Allowed transitions live in the `TRANSITIONS` table in `app/tasks.py`; every state change goes through `tasks.update`, and transitions not in the table raise an error. Tests walk the table.

## 7. Runtime: Claude Code and Codex

| Capability | Claude Code (tested) | Codex (from docs, unverified) |
|---|---|---|
| Headless run and streaming events | `claude -p --output-format stream-json` | `codex exec --json` or app-server JSON-RPC |
| Resume | `--resume <id>` | `codex exec resume <id>` |
| Fork | `--fork-session` with cumulative cost | `codex fork` (interactive); no headless form found |
| Compaction | headless `/compact`, `--autocompact` | automatic compaction; headless manual compaction unknown |
| Spend cap | `--max-budget-usd` | none; cap by tokens yourself |
| Hooks | settings PreToolUse etc. | `hooks.json` or `config.toml` `[hooks]` |
| Quota | stream-json `rate_limit_event` | app-server `account/rateLimits/read` |

Cost units follow the runtime: USD equivalent for Claude, tokens for Codex. Checkpoints use "percentage of subscription quota" so both can share one unit. This is a judgment to verify when the Codex adapter is implemented.

## 8. Roadmap

Steps 0–3 (repository split, layered packages, route-based context, dossier validation/decision layer) and the 2.0 plan (three agent roles, delivery, resource admission, device leases and irreversible gate, schedules and scope) are implemented; the 2.0 plan is archived at [archive/plan-2.0.md](../archive/plan-2.0.md). Step 4 (Codex adapter) is planned and not yet shipped; Step 5 is the Yonty sub-application. See the [Chinese reference](../architecture.md) section 8 for the full table.
