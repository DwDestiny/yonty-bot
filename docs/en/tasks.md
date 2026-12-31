# Long-running tasks

[中文](../tasks.md) | [English](tasks.md)

> 6.14.0 · 2026-12-31 · Maintained by: Yonty Bot contributors

When work is big (more than ten minutes, many files), the coordinator does not do it in the chat session. The coordinator talks with the user and hands work off to the project lead via `tasks.py handoff`; it does not dispatch worker tasks itself. The project lead breaks down the work and dispatches background tasks: the task runs in its own worktree and branch, and start, progress, questions and results go back to the owning chat. This English version summarizes the [Chinese reference](../tasks.md); commands, flags and config keys are unchanged.

## 1. Flow

1. Agree on goal, scope, repository and acceptance criteria in chat.
2. The project lead runs `tasks.py dispatch`, passing the task brief on stdin and other fields as flags (since 3.25; field/flag mapping is in section 2.4 of the Chinese reference). The bridge validates flags, checks the repository and creates the task. The service picks model and effort according to `tasks.model_policy`.
3. Approval:
   - Owner-dispatched tasks queue directly.
   - Teammate-dispatched tasks (group or direct message) send the owner a permission request with a brief snapshot. The owner replies `/allow pN` or `/approve short#N` to start, `/deny pN` or `/reject short#N` to drop; "always allow" lets future tasks from that teammate to the same member start directly. Only the owner's sender ID counts. Unanswered requests expire after 24 hours by default (`tasks.approval_hours`); the owner can still approve within 7 days.
4. Admission: since 2.0 the service checks memory every 5 seconds (free memory minus expected growth of running tasks minus the new estimate; never below max(1.5 GB, 10% of total); at most 8 units). Estimates use `--mem` or historical peaks. Admitted tasks start in their own systemd user unit (or process group on macOS); decisions are logged to `state/decisions.jsonl` and shown by `/why short#N`. A bridge restart does not stop tasks. See `tasks.resources` in [config.md](../config.md) (Chinese).
5. Running: Claude lists a plan with the todo tool; important milestones call `tasks.py progress --text ...` and the bridge forwards them. Feishu sends a heartbeat after 30 minutes of silence (`tasks.heartbeat_min`); WeCom does not.
6. Questions: call `tasks.py ask --text ...` and end the turn; the task waits for a reply.
7. Handback: before ending a turn call `tasks.py handback --verdict done|blocked|failed`; the summary comes on stdin, optionally with `--evidence`.
8. Completion: commit, push `bot/<short>-<N>-<date>`, then `python3 <instance>/tasks.py mr --title ... --body-file ... --target <branch>`. GitHub uses `gh pr create --draft`; Codeup uses its OpenAPI with `workInProgress: true`. Tokens are read only inside that process and never printed; only draft PRs are opened, never merged; non-owners can only open from `bot/` branches. The target branch comes from `--target` (worktree is cut from it), otherwise the repository default branch.
9. Coordinator close-out (`tasks.relay`, on by default): completion, questions, failures and interruptions are not sent to people directly, but queued as `[任务回报]` into the dispatching chat, where the coordinator handles what it can (create a missing PR, answer from chat history, continue with `tasks.py instruct`) and reports only results and real decisions to people. Since 5.0 there is no project-manager session: a task belongs to a member, and reports follow the member's superior chain. When the superior is the owner, the outbound layer decides: automated tasks initiated by a webhook (and not intervened on by a human instruction) finish silently by default (decision log and copies only; summary in `/task <short-name>#N`, full text in `/task info <short-name>#N`; if the owner must be told, use an explicit `send`/`ask`), a scheduled task's delivery turn sends a 1–2 line concise service receipt (a lead conversation turn woken by a subordinate's scheduled report reports verbatim), human-origin tasks (including turns woken by external events attached to the task) get a 1–2 line concise service receipt on delivery completion (summary + merge-request/`/task <short-name>#N` details; failures/interruptions likewise get a 1–2 line concise receipt, with one extra continue line when unread instructions remain), an explicit `send --kind done` suppresses the duplicate closing receipt, while failures/interruptions are never suppressed (even if a message was explicitly sent earlier in the turn, a 1–2 line failure/interruption receipt is still sent so errors are not swallowed), and human conversation turns (`chat`) speak through `tasks.py reply` (see 2.6).

## 2. Commands

User-facing chat commands (details and permission column in the [Chinese reference](../tasks.md) section 2):

| Command | Who | Purpose |
|---|---|---|
| `/tasks` | everyone | List tasks grouped by project; owner sees all, others see their chat's |
| `/task short#N` | anyone who can see it | Status, who it is stuck on, branch, plan, recent progress |
| `/task info short#N` | anyone who can see it | Adds repo, worktree, target branch, model, verify command, inbox |
| `/task diff short#N [file]` | anyone who can see it | Changed files and line counts; private paths and credential-like files are hidden |
| `/task brief short#N` | anyone who can see it | Full task brief |
| `/task cancel short#N` | owner, dispatcher | Stop, keeping the branch; cancels live child tasks too |
| `/task redo short#N [reason]` | owner, dispatcher | Re-queue a finished task/root as a replacement node with the same brief, verify command, role and member |
| `/task reassign short#N --to <member>` | owner | Change member; running old node stops, new node starts with the carried context |
| `/approve short#N` / `/reject short#N` | owner | Approve or reject a teammate-dispatched task |
| `/bind short` / `/unbind` | owner | Bind this group to a project or unbind |
| `/why short#N` | owner | Show admission/re-admission reasons |
| `/projects init <path> [member]` | owner (DM) | Create a project member and make it project lead |
| `/schedules` | owner | Scheduled tasks, see [schedules.md](schedules.md) |
| `/allow` `/always` `/deny pN`, `/perms` | owner | Permission requests, see [boundary.md](boundary.md) section 4.3 |
| `/approve gN` / `/reject gN` | owner | Approve or reject read-permission requests |
| `/stop short#N` / `/resume short#N` | owner | Stop or resume one task; no project-level stop |
| `/model` `/model <target> <model>` | owner | Show or change agent, model and effort for the coordinator or a task |
| `/status [short#N]` | owner (DM) | Quota snapshot, running tasks or why one task is stopped, recent errors |
| `short#N <text>` | owner, dispatcher | Send an instruction; non-owner messages go through the coordinator first |

Inside a task, use `python3 <instance>/tasks.py ...`: `progress`, `ask`, `handback`, `mr`, `merge`, `instruct`, `send`, `plan`, `dispatch`, `schedule`, `board`, `handover`, `stop`, `resume`, `diag`, `cleanup`, `need`, `tree`, `act`, `member`, `grant`, `docs`.

### 2.1 Task IDs

IDs are per project: `short#N`, with the branch `bot/<short>-<N>-<date>`. The short name defaults to the repository directory name in lowercase and can be changed with `tasks.project_alias`. `/tasks` groups by project; `#N` alone resolves in running and recent tasks and lists candidates on ambiguity. Upgrade migration for old global numbers is automatic and idempotent.

### 2.2 Task instructions

`tasks.py instruct --task short#N` adds an instruction (stdin); while running, a PostToolUse hook injects it into the current session; after a turn it reacts in the same session. Only the dispatcher or owner can instruct tasks they control.

### 2.3 Upgrade migration (1.0.0 -> 1.1.0)

On first start after upgrade, old global task numbers are migrated automatically; old branches and worktrees are not renamed.

Since 6.13.0, the GitHub CI check for the upgrade target commit supports on-demand `check-runs` paging (`page=2..10`) with merged and deduplicated results; with more than 100 shards it still identifies `ci-ok` on page 2. Any paging error, partial results or an incomplete fetch fails closed as `unknown` and never guesses green.

Since 6.14.0, a non-required check-run that ends as `completed/skipped` counts as passed in `commit_ci`, so conditionally skipped jobs no longer turn the verdict into `unknown`; the required summary check `ci-ok` still strictly requires `conclusion == "success"`.

### 2.4 Operations commands (3.25)

`handoff`, `instruct`, `task`, `drop-plan`, `stop`, `resume`, `plan`, `dispatch`, `schedule`, `board`, `handover`, `send`, `batch` share one operation schema validated by the service. `diag` and `cleanup` run immediately. See the Chinese reference section 2.4 for all fields and flags.

### 2.5 Cleaning merged tasks

`tasks.py cleanup` removes worktrees and merged branches of finished tasks; it refuses to delete a worktree with uncommitted changes and reports the first files. `/task clean short#N` keeps the branch; `/task clean short#N 存档后清` (`archive` in English instances) commits all worktree changes (including untracked files, symlinks stored as symlinks, ignored files skipped) to the task branch before deleting the worktree.

Since 6.13.0, persistent chat worktrees are protected by a shared lock: automatic `cleanup` refuses a resident member's persistent worktree, and `/task clean short#N` refuses to delete an active shared chat task. `/task clean short#N archive` (the English form of `存档后清`) first safely creates an archive branch and pulls it back to the main repository for a persistent worktree (including clone sandboxes); deleting the clone only checks the explicitly recorded `bot/` archive branch and never touches the main repository's default branch. Changing agents (`hand_over` / `to_agent`) keeps the shared directory and `_tmp/`.

### 2.6 Explicit user-facing replies and chat-turn write guard (6.12.0)

`tasks.py reply` is the unified explicit speak-to-people instruction for the coordinator and all member tasks (`chat=True` and `chat=False`); it carries only conclusions, suggestions and items awaiting a decision (direct to the owner, or to the superior's inbox for subordinates). The model's final natural-language output and `handback` stay internal audit only (`/task short#N` summary, `/task info short#N` full text, including `done` chat rounds). Person-facing chat rounds that do not explicitly call `reply`/`send`/`ask` get one automatic reminder in the same turn (`reply_nudge`); if still not explicit the second time, they downgrade to a 1–2 line concise receipt (`unspoken`, no multi-screen process log). Chat rounds use a lightweight prompt; with `FCB_CHAT=1`, structured write tools directly modifying repository files (outside the worktree `_tmp/`) are hard-blocked and guided to `tasks.py dispatch`, while reading the repository and writing `_tmp/` temporary drafts stay allowed. Repository changes land through a dispatched delivery task, then `tasks.py reply` tells the user.

### 2.7 Chat continuity and shared worktrees (6.13.0)

Since 6.13.0, a coordinator `tasks.py handoff --need <existing-root>` reuses the chat task directly when the root has no active node and an uncleaned chat task exists in the same bucket within 30 minutes; a follow-up on the same root records only one `oN` in the root's original-word chain. `--need new` still explicitly opens a new chat task; `/talk` and direct-address without `--need` keep the original 30-minute reuse rule. Resident member chat rounds use a bucket persistent worktree `chat-<repo>-<member>-<bucket>` that keeps `_tmp/`; see section 5 of [members.md](members.md).

## 3. Permissions

- Owner-dispatched tasks run with owner authority; teammate-dispatched tasks run with teammate authority even after approval.
- A task's effective permission scope follows its member; triggers and schedules use the intersection of the task's own scope and the member's current approved scope. See [boundary.md](boundary.md) section 4.1 and [members.md](members.md) section 4.
- Commands that read outside the project for a scoped member are blocked in the sandbox or by the read-boundary guard, with a copyable `tasks.py member --do set` application in the receipt.
- The verify command is checked by the service; it must not point at the main repository (`tasks.py` `verify_outside`).
- Since 6.14.0, `tasks.py merge` is the controlled out-of-sandbox merge channel: an active project lead or a member with an open line may request a merge for a pull request in a main repository registered to their project, only inside a task on the pure owner-human chain (chat or delivery turns) started from the owner's direct messages. The owner approves through an “irreversible” `pN` card (or a per-member, per-repository `/always` rule); groups, colleagues' direct messages, scheduled runs and system turns are always refused, and platform credentials never enter the sandbox. See [boundary.md](boundary.md) section 4.1 and [members.md](members.md).

### 3.1 Ending and queueing

Tasks touching the same files, or waiting on unfinished dependencies, queue. A task without a verify command is not re-checked, and the result says so. Read-only roles that made no commit skip verification.

### 3.2 Round isolation

Each turn is isolated; a turn's tool calls and state cannot leak into another concurrent turn.

### 3.3 Resuming stuck work

A task that gets stuck reports status and can be continued with `instruct`, redo or reassignment. Progress and heartbeat state are visible in `/task`.

### 3.4 Review dependencies

Review waits for the lead and all separate tasks; separate branches not merged into the lead's branch count as required fixes.

### 3.5 Verify command cannot point at the main repo

The verify command must run in the task worktree; pointing it at the main repository is rejected.

### 3.6 Failed task commands bounce the turn

If a management command submitted in a turn fails, the reply is bounced for a rewrite (max twice), then the failure reason is sent.

### 3.7 Questions close when the task ends

When a task ends, its open questions are closed and any waiting replies are released.

## 4. Storage

Task state lives under the instance directory `state/tasks/<id>/`: `task.json`, `events.jsonl`, inbox, stream logs, scope snapshot and worktree metadata. Instance state is written only through `fsio.write_json` / `fsio.write` / `fsio.patch_json` (atomic temp file + rename, no symlink following). The repository never stores instance data.

## 5. Subscription quota

When any quota window reaches 95%, or a limit is hit, the service pauses Claude tasks, tells the owner in a direct message, and resumes when quota refreshes. Tasks running in the Claude cloud cannot be paused. `tasks.quota_pause` changes the line; `0` turns it off.

## 6. Team and resources

### 6.1 Roles

Role templates live in `app/roles/` (`产品`, `开发`, `排查`, `杂活`, `评审`, `需求`, `验收`) with English bodies under `app/roles/en/`. Each role has model, effort, tool policy and session behavior.

#### 6.1.1 Independent acceptance

Write `验收: 独立` when dispatching. Before work starts, another role reads the brief and existing code and writes acceptance tests; the developer cannot modify those new tests, and changing them fails the verify gate while a verify command exists. If tests cannot be written, work starts as normal and the result says so. See [boundary.md](boundary.md) and `docs-agent` files.

### 6.2 Jobs and owners

Jobs are keyed by project x job; records live in `state/team/<project>/<job>.json` with sections: goal, status, open items, decisions, notes. Only the service writes them, merging `tasks.py handover` sections. Sessions rotate when cold or too large; the dossier stays. Members (4.0) and member dossiers (5.0) extend this model; see [members.md](members.md).

### 6.3 Resources: checkpoints and quota notices

Checkpoints and quota notices cost no tokens. Checkpoints estimate spend from stream logs; quota notices come from adapter quota events.

### 6.4 Cloud execution

Optional Devin cloud sessions (off by default) run on a Devin cloud machine when a job needs macOS, Windows or a GPU. Only GitHub repos on the allow-list go to the cloud; cloud runs skip local hooks and count against your Devin plan quota. See [config.md](../config.md) (Chinese).

### 6.5 Not done (judgment)

Cross-vendor orchestration and automatic model routing beyond the current policy; Codex adapter.

## Agent adapter layer

Each agent adapter declares capabilities: fork, compact, spend cap, cost unit, structured output, no-tools, resume. Zero-tool single-turn calls share `agents.zero_turn` (no session resume, hooks deny every tool, empty working directory outside the instance, process group killed on any tool call or unreadable output). See [config.md](../config.md) (Chinese) for `tasks.agents`.

## Small task changes synced to direct messages

Small edits from chat are mirrored to the owner's direct message with the result so a quick job does not get lost.

## Feishu task sync

With sync on, a direct-message job becomes a Feishu task (one per plan, the bot as assignee, you as follower). The service writes time, models, cost and PR links into the task description, checks it off when done, and treats assigning a Feishu task to the bot as dispatch. Off by default; needs extra Feishu task permissions. See [usage.md](usage.md) section 10.

## Group visibility and receipts

In a group, lists, details, operations, requirement trees and member-task reads first check whether the initiator can see them, then whether the task and its requirement root belong to the same group. Group A cannot see group B or direct-message tasks. `/stop`, `/resume` and `tasks.py stop/resume --task` operate on one task ID only, and only the owner can use them; group callers can only operate tasks visible to that group.
