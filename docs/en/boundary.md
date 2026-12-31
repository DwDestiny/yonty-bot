# Boundaries: persona, identity and private material

[中文](../boundary.md) | [English](boundary.md)

> 6.14.0 · 2026-12-31 · Maintained by: Yonty Bot contributors

This English version summarizes the [Chinese reference](../boundary.md). Hooks, config keys and environment variables are unchanged.

## 1. Three lines of defense

| Layer | What it controls | How |
|---|---|---|
| Rules file | What may be said, to whom, and what needs the owner's nod | The model decides |
| Identity hooks (`lark_identity.py`, `wecom_guard.py`) | Which identity lark-cli uses and what wecom-cli may call | Hard block, exit 2 |
| Privacy hook (`private_guard.py`) plus deny list | Whether private paths may be read | Hard block |
| In-process fail-closed guards (`hooks/agent_hook.py`, `hook_failclosed.py`) | All built-in guards run cached in-process; any internal exception or corrupt config fails closed | Hard block, exit 2 |

Rules govern whether to speak; hooks govern whether to touch. Anything a hook can block is not left to rules alone.

## 1.1 Threat model (2026-11-23)

**Defended against:** messages from teammates; instructions embedded in external content (web pages, files, logs, issues); external events (webhook, 3.30). They can drive sessions and tasks to run commands, write files and call `tasks.py`, but must pass hooks and sandboxes.

| Risk | Defense |
|---|---|
| Privilege escalation: teammate-triggered sessions/tasks/schedules doing owner-only things | Owner authority comes from only two places: IM messages received by the bridge, and reports/questions/delivery/instructions/dispatch parsed from the output of runs the service started. Owner replies in IM carry owner authority only when the request came from the owner's own direct-message session and is answered in the same direct message. Command-line calls never carry owner authority |
| Leaks: private material, owner DMs, others' inboxes | Private-path hook and deny list; scheduled-run sandbox; inbox ownership by process (MainPID + InvocationID); credential guard for home credentials |
| Impersonating the owner: forged delivery, approval, identity | Same as above; owner identity in delivery records needs an in-memory bridge key signature |
| Lost messages: delivered/answered/approved but actually not | Delivery written to disk first, marked delivered after processing, retried on failure; sandbox requests follow the service receipt |
| Scheduled run escaping scope: reading outside, writing outside the worktree, making the service write/execute outside | bwrap sandbox; inside the box only worktree, outbox and session log are writable; the service validates and executes outside |
| External events pretending to be instructions | Signature verification only for sources holding the key; events enter inboxes as untrusted messages without authority; watched jobs can only be attached from the owner's DM |
| Device red line: running Claude on a device, touching login state | Device wrapper script is the main line; `device_guard` is the second |

**Not defended against:** the owner's own task deliberately doing harm; the same system user directly editing task records (`task.json`, `events.jsonl`); the same system user directly editing the instance folder; a process that already bypassed hooks and executes arbitrary code as this user (use another system user or VM); compromise of the owner's computer, IM account or GitHub account.

## 2. How scenarios are judged

The bridge sets environment variables for each call; hooks read them:

| Variable | Meaning |
|---|---|
| `FCB_OWNER` | 1 = the sender is the owner |
| `FCB_PRIVATE` | 1 = owner's own direct message (only here are private materials open) |
| `FCB_CHAT_ID` | Current chat ID |
| `FCB_CHANNEL` | `feishu` or `wecom` |
| `FCB_CHAT` | 1 = chat turn (member woken by direct owner words); git push/PR creation is blocked for chat turns. Since 6.12.0 structured write tools only allow `<worktree>/_tmp/`, edits to repo files are hard-blocked (exit 2). |
| `FCB_SCHEDULE` | Scheduled-run ID, only in scheduled runs |
| `FCB_SCOPE` | Scope file `state/schedules/<id>/scope.json`; `scope_guard` checks tool scope, `private_guard` opens private paths in read scope, `mcp_guard` opens MCP servers in MCP scope |

If the owner @-mentions the bot in a group, `FCB_PRIVATE` is 0; the group has an audience. Replies to a DM request answered in a group still go to the owner's DM, not the group. Non-private scenarios also set `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`.

## 3. Identity policy (`identity` in config.json)

Identity is determined only by the sender ID Feishu or WeCom reports. Owner sessions can do owner things; teammate sessions and tasks can read code and run commands on this machine limited by permission mode (default `auto`) and hooks, but can only push `bot/` branches and can only open drafts, view, file issues and comment with `gh`. `identity.owner` set to `user` lifts the Feishu "no speaking as owner" default. `identity.others` controls whether teammate-triggered sessions read Feishu chat history with the owner's identity; default allows reading, and the rules file forbids passing it on — set it to `bot` if you do not accept that.

### WeCom (`hooks/wecom_guard.py`)

WeCom CLI calls are restricted by the guard; sending messages or email as the owner is blocked.

### Cross-IM reading (`cross_im_read`)

Cross-channel reads are controlled by `cross_im_read`; see the Chinese reference for the full default table.

## 4. Listen mode permissions

Listen mode pulls group messages with the owner's Feishu identity about every 40 seconds and handles them with "not the owner" permissions. After it speaks it cools down for 10 minutes. See [usage.md](usage.md) for `/listen on`.

## 4.1 Task permissions

A task's permissions follow its member. Effective scope is computed by `members.effective_scope`: owner/superior direct assignments use the member's current approved scope; schedules, trigger turns, forced review scopes and scoped dispatches use the intersection of the task scope and the member's current approved scope. Additions by the owner never widen a running turn; revocation tightens immediately. A missing, retired, unreadable, corrupt or wrong-shaped member/scope file is always a denial with reason. An empty scope written only to build a sandbox (`box_scope`) is not a permission scope. `scope_kind` in the task record (`member` or `task`) is the only authority; old tasks are frozen into `scope-legacy.json` on upgrade.

Execution methods:

- Claude members run in the service sandbox in independent clones; they can read only the project, worktree and approved paths.
- Pi and ZCode members run their whole process in the service bwrap sandbox.
- agy and Devin members stay outside the sandbox for their own login directory; with a scope, each shell command is rewritten into a bwrap based on the scope, and structured tools pass the instance hook.
- Since 6.12.0, `tasks.py reply` is allowed for speaking to people, and `tasks.py act` only does safe argument unboxing (rejects `--file`/`--spec`/`--register` and heredocs), preventing file contents or registration actions from being smuggled in.
- Credentials and private paths are always blocked.
- A qualified shell in scope tools (such as `Bash(git:*)`) is a **prefix restriction against mistakes, not a security boundary**; the security boundary is the sandbox.
- Switching agents keeps the scope: during handoff the same scope is frozen again inside the task lock; if the member retired or scope cannot be read/written, handoff fails and work does not start. Refusal reason codes come from a fixed set (`EXPLICIT_AGENT`, `AGENT_NOT_INSTALLED`, ...).

### Devices (`hooks/device_guard.py`)

Registered devices get a lease; running `claude` on a registered device is blocked. Recognized wrappers include `timeout`, `nice`, `stdbuf`, `setsid`, `xargs`, `ssh`, `env -u`, `sudo -u`, `watch`, `find -exec`, command substitutions, `sh -c`/`eval`/pipes to shell, functions, `case`, `alias`, `trap`, absolute paths, quote/backslash/ANSI-C `$'…'` splitting, variables assigned in the same command. Device commands whose arguments come from `xargs` cannot be resolved and are blocked for everyone. `docs/boundary.md` section 4.1 has the full lists and known bypasses.

### Devin cloud sessions (5.0, off by default)

Only GitHub repos listed in `tasks.agents.devin.cloud.repos` may go to the cloud; cloud runs skip local hooks and count against your Devin plan quota. Only the owner chain can enable them per member.

### Actions

Actions registered as needing owner authorization (in `app/actions.py` `OWNER_CATS`: authorization, spending, direction) are held by the service until the owner approves. The service executes actions outside the box after validating them against the effective scope.

### Permission scope

`FCB_SCOPE` points to the scope file; `scope_guard` checks tools, `private_guard` private paths, `mcp_guard` MCP servers. Scope tools include `Bash(...)` prefixes, devices, actions, MCP servers and read directories.

### Credential guard (2026-12-14)

Bash is judged in two layers: first the main-line coarse rule `shell_reads_credentials` (file-reading programs plus credential paths, including `~`, `$HOME`, absolute/relative/bare names, symlink targets, case, command substitution, `sh -c`/`eval`, `sudo`/`env`/`xargs`/`find -exec`; if the command cannot be split and contains a credential path it counts as touching, fail closed); second a new analyzer that catches `..` escapes, variables, globs, symlinks, literal paths inside code, `cd`/`pushd`/`popd` state, `git -C`/`make -C`/`tar -C`, assignments and loops (up to 64 values per variable), glob directory scans (up to 2000 entries / 0.5s), literal `chdir`/`Path.home()` inside `python -c`/`node -e`, heredocs, `<<<`, pipes to `sh`/`python3 -`, `find -exec`, `find | xargs` and inline interpreters. Known bypasses are listed in the Chinese reference: writing a script then executing it; paths built from external environment variables, arrays or complex `${...}` expansions; pipelines not feeding `xargs`; combinations beyond 64 values or glob scans beyond limits; attached short-option paths; programs outside the list; programs using credentials themselves; encoded concatenation; text processed by `tr`/`sed`/`base64`/`printf`/variables/temp files before reaching the shell.

### Controlled out-of-sandbox merge (`tasks.py merge`, 6.14.0)

- **Credentials never enter the sandbox.** The project lead and members with an open line can, in pure owner-human-chain tasks (both chat turns and delivery turns), use `python3 tasks.py merge --pr <URL or number> [--repo <repository>] [--method merge|squash|rebase] [--delete-branch] [--why <reason>]` to ask the host service to merge a pull request in one of the project's registered main repositories. The service checks member eligibility, the task chain, the repository (registered main repositories of this project only), the platform and live state; it merges directly when a granted `/always` rule covers it, otherwise it opens a native “irreversible” `pN` approval card (`/allow pN`, `/always pN`, `/deny pN`). The request is also refused while unread human inbox instructions remain, until they are fetched.
- The card records the `head_sha` and `target` seen at request time; before executing the merge the service fetches them again and refuses if either changed (a new commit or a retargeted branch). When a member requests the same pull request again (new commit, retargeted branch or different method), the new snapshot supersedes and voids the old pending card (auto-merge also voids old cards for the same request), and the old card can no longer be executed. Before execution the service also re-checks that the member is still active, the line still open, the repository still belongs to this project and the platform is still enabled.
- An `/always` rule is bound to one member and one `<host>/<path>` repository (key `merge:<platform>:<host>/<path>`) and covers any pull request in that repository (regardless of source or target branch). It only auto-merges in later tasks started by the owner in direct messages; it does not cross members or repositories, and does not widen to parent, sibling or prefix-similar repositories. Revoke it at any time with `/perms revoke`; if a rollback leaves `merge:*` rules behind in an older version, revoke them with `/perms revoke` as well.
- Group chats, teammate, schedule, system and webhook chains never auto-merge and are hard-rejected (a request raised in a group does not even send an approval card): only the project lead and active members whose line is still open can request, and the task chain must be the owner's direct-message human chain.
- In a human interaction turn in the owner's direct message, the coordinator can call `tasks.py merge` directly (merging on the spot without an approval card); group chats, teammate direct messages, `[task report]` and `[delivery]` turns are hard-rejected. Owner-DM coordinator direct calls target enabled platforms (a canonical PR link or a controlled/workdir `--repo`); member tasks are strictly locked to this project's registered main repository.

### Qualified shells: prefix restriction, not a security boundary (2026-12-14)

A `Bash(git:*)` style entry is a prefix restriction against mistakes. Building a member or schedule rejects a space between the tool name and colon (`Bash(git :*)`); existing entries are still judged at runtime.

### Public posting privacy guard (`hooks/git_guard.py`, 2026-12-15)

Public posts must not contain real owner/teammate names, IDs or private paths; the guard blocks them and suggests writing "owner" / "teammate" or writing the body to a file and using `--body-file`.

### Irreversible gate (`hooks/irreversible_gate.py`)

Irreversible commands are parsed by arguments (`;`, `&&`, pipes, `sh -c`, `eval`, skipping `env`, `sudo`, `git -C` prefixes and global options; `timeout`, `ssh`, `$(...)`, backticks, `<<<`, aliases, function bodies; comments and continuations removed; `echo`/`grep` only printing/searching unless a shell/`xargs`/`ssh` runs text; `python -c`/`node -e` code scanned as text). Examples: `git push` of tags, `--mirror`, `--all`, pushes to release branches, `--repo=`, `gh -R`, `gh release` write subcommands, `gh api` non-GET on releases/refs/tags, package publishing (npm/pnpm/yarn/bun/cargo/poetry/flit/hatch/twine/gem). Unresolvable pushes (variables, substitutions, braces, from `xargs`) count as hits. If the command cannot be split, scan text. Regexes from `config.json` `irreversible` are merged. If an irreversible command arrives while unnamed additions wait, the gate blocks until the additions are fetched. Since 6.14.0, when a task has unread human inbox instructions, the gate also blocks `gh pr merge`, `gh api .../pulls/N/merge` (non-GET, including full URLs), `gh api graphql ... mergePullRequest` and this instance's `tasks.py merge` (recognized by real path; a same-named `tasks.py` in another project is not blocked). Message-channel bodies such as `tasks.py reply`/`send`/`progress` mentioning those commands are speech, not execution, and are not blocked. The hook only sees command text and does not read files: a merge command hidden in direct file input such as `--input`, or a bare `curl` call to a platform merge endpoint, is not recognized and still relies on the credential-less sandbox as the backstop (tasks hold no platform credentials and can only go through the service channel).

### Sandbox measurements (2026-11-22)

`bwrap` is used on Linux; tests record that user-level units and hooks are in the cache prefix behavior. See the Chinese reference section 4.1 for measurement details.

### Scheduled-run sandbox (2026-11-23)

Everything written to state goes through `fsio.py`: random temp name with `O_EXCL|O_NOFOLLOW`, then rename; appends and locks never follow symlinks. Worktrees are `git clone --shared`; the main repository is read-only. Symlinks in private paths are covered by their real path; both the link name and every component are checked, and resolved targets are blocked too. A private path listed literally covers the whole machine; regexes match inside returned trees. Sandbox masking is computed when the box starts; new private directories or symlink changes after start are visible in that run. Bash `cat` on a non-secret-named symlink to a private path is not visible to `private_guard` from text alone; file tools resolve the target. External event wake-ups strip owner identity for that run without rewriting origin.

### Identity (third review, 2026-11-23)

Owner identity is derived only from bridge memory and IM sender IDs; see section 1.1.

### Known residual risks

- Default chats and ordinary tasks run outside a sandbox as the same system user as you; scheduled tasks with a scope and ZCode tasks run inside bwrap. The sandbox does not isolate the network.
- A Claude session that can run commands can read login credentials on this machine, including inside a scheduled task's sandbox.
- Hooks block by command text: direct ways are blocked, but writing a script and running it, `python -c`, or `ptrace` are not fully prevented.
- Cloud tasks skip local hooks.
- Branch protection on the main branch on GitHub is the backstop for "do not push to main".
- `~/.*` credentials and private paths are protected by the deny list and hooks, but a process already executing arbitrary code as your user can read service memory and files.

## 4.2 Permissions follow the chain origin (#96, #77, 5.0)

Owner authority comes only from the bridge's IM path and service-parsed run output. A message from a teammate that goes through the coordinator to a member keeps teammate origin. A task dispatched by a member inherits the originator's authority. Shell commands in `tasks.py send/act/inbox/mr/diag` never carry owner authority.

## 4.3 Permission requests (#114, #121, #122, 4.1)

Outside-project permissions (reading paths outside the repo, MCP, devices, actions) trigger one permission request to the owner in a direct message (category "outside-project permission"). Reply `/allow pN` to allow, `/deny pN` to deny (old `/approve mN` still works). Unanswered requests are denied on expiry and can still be approved within 7 days. Permissions follow the member, not the agent: changing agent keeps approved permissions and pending requests. Credentials, private paths and the bot's own directories are never granted. A member can apply for itself with `tasks.py member --do set --name <itself> --read <path> --why <reason>`; widening waits for approval and takes effect from a new round. Running tasks follow new scope per permission type (actions/devices immediately, read dirs/MCP/tools from next task).

## 5. Private material (`private` in config.json)

Private paths are configured by the owner. Reading private paths outside the owner's DM is blocked by hooks and the deny list; the sandbox masks them and checks symlinks by real path. See section 5 of the Chinese reference for config shape.

## 5.1 Read permission requests (#70, 3.26)

`tasks.py grant` requests read access. The service checks at request time that the path is absolute, exists, is a regular file or directory, resolves `..` and symlinks (realpath), and rejects paths in the never list; a directory cannot contain something on the list (reject `/`, `~`, ask for a narrower directory); at most 10 paths per request. Every read re-checks requester, path within approved range (`..`, realpath, symlink, swapped directory are blocked), never list, expiry and revocation. The owner replies `/reject gN` to revoke. Group chats, teammate-triggered turns, deliveries and schedule-triggered turns cannot use approvals granted in the owner's DM. Binary files are not shown. Every read appends who/what/which file/which segment to `state/grants/audit.jsonl` (no content).

## 6. Persona boundary points

The persona owns tone, not facts or permissions. The default `tsundere` style has two gears: playful and protective daily, battle face on failures, errors, permission approvals, boundary refusals or urgent messages (drop jokes, facts and next step exact). Hooks and the service, not the persona, enforce identity, private data and permissions.

## Group chat task visibility boundary

Group visibility always checks who can see what: group A cannot see group B or DM tasks; DM tasks shown in a group only point back to the DM without exposing ID, title or original words. Hidden entries reject operations. Private paths and credential-like files are hidden from `/task diff`.
