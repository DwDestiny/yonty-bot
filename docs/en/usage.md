# How to use it, by scenario

[中文](../usage.md) | [English](usage.md)

> 6.3.0 · 2026-12-19 · Maintained by: Yonty Bot contributors

After installation, this page shows how to talk to the bot, what it does, and when it stops and waits for you. Each scenario has one line you can copy. Repository and person names in the examples are made up. If it is not installed yet, read [quickstart.md](quickstart.md) first.

Notes:

- “You” means the owner, the person who installed the bot. “Teammate” means someone else.
- The full command table and the complete forms of internal markers are in [tasks.md](../tasks.md) (Chinese). This page explains how to use them.
- If something goes wrong, look it up by symptom in [troubleshooting.md](troubleshooting.md).
- These scenarios have been checked against the code and the docs. Scenarios that have not run for a long time on real projects are listed in “Limits”.

## 1. Ask a question

Send a direct message to the bot, or @-mention it in a group. When a teammate @-mentions it with a question, no approval from you is needed. It starts a session and answers directly, and it can read code on this machine.

```text
@assistant In the order module, where is cancel_order defined? After cancellation, at which step is stock added back?
```

- In a direct message it receives every message. In a group it receives only messages that @-mention it.
- It carries recent chat context: by default, up to 20 messages from the last 2 hours in a Feishu group, and 24 hours in a direct message. WeCom has no context, so the message itself must say enough.
- When you reply by quoting a message, the quoted message is always included. This also applies when you quote something the bot itself said (#93, 3.30).
- After 6 idle hours in a direct message, or when you send `/new`, a new session starts. In a group, a new session starts after 2 idle hours.
- A small change that takes only a few minutes is done directly in chat. It is not sent to a background task, so the verify gate in the next section does not apply.

## 2. Assign work

For work that takes more than ten minutes or changes a lot of code, the bot does not force it into the chat. It first clarifies the goal, the scope and what counts as done, then starts a background task.

For your work, the coordinator passes your original words unchanged to the project lead (a standing member). The lead reads the code, decides the version, assigns one lead and accepts the result. Work from a teammate is different: the coordinator writes a task brief, and work starts only after you approve it.

```text
Add a “20 off when the total reaches 200” promotion to demo-shop. The rules are in docs/promo.md, and the checkout page must show how much was deducted.
Use python3 -m unittest as the verify command. When it is done, open a pull request and I will merge it.
```

Important points:

- **Write the verify command clearly.** It is the prerequisite for the verify gate below. Without one, the bot asks you, or the task comes back with the result “no verify command set”.
- The task runs in its own worktree on a `bot/` branch. It does not touch the directory you are using. Several tasks do not fight over the same files.
- The branch is named `bot/<short-name>-<N>-<month-day>`. The task ID is `<short-name>#N`, for example `demo-shop#3`. The short name defaults to the repository directory name. Each project numbers its tasks from 1.
- Pull requests are created only as drafts and are never merged by the bot. GitHub (requires `gh`) and Alibaba Cloud Codeup are supported. On other platforms, the bot gives you the branch name. A task triggered by a teammate can push only `bot/` branches.
- A background task stops when it reaches its estimated cost and hands back. The coordinator decides whether to continue it.

## 3. Approve work from a teammate

Work assigned by a teammate starts only after you approve it. If it was assigned in a group, the bot @-mentions you in the same group and attaches a snapshot of the task brief. If it was assigned in a direct message, the bot sends you a direct message.

```text
@assistant /approve demo-shop#4
@assistant /reject demo-shop#4
```

- Only your sender ID counts. If the teammate sends `/approve`, it is rejected.
- If nobody approves within 24 hours, the task expires.
- Use `/task brief demo-shop#4` to read the complete task brief. Approval messages are truncated after 3000 characters.

## 4. Add information, cancel and check progress

```text
demo-shop#3 One more rule: the promotion cannot be combined with the member discount
/task demo-shop#3
/tasks
/task cancel demo-shop#3
```

- `<short-name>#N <content>` adds words to a running task. If the task is waiting for an answer, finished, failed or interrupted, the same session continues. Your words are passed directly. Words from a teammate first go to the coordinator, which decides whether to pass them on.
- In a group, @-mention the bot. If `#3` alone is ambiguous (two projects both have a task 3), it lists the candidates and does nothing. Include the project name.
- `/task cancel` stops the task and keeps the branch. `/task clean` removes the worktree and keeps the branch.
- When a task asks you a question (`tasks.py ask`), it stops and the task enters “waiting for an answer”. Answer directly, or use `<short-name>#N <your answer>`.
- To learn why work has not started, use `/why demo-shop#3` and read the admission or reassignment reason. Before starting a new task, the service checks free memory and starts it only when there is room.
- To stop a message you sent by mistake, use `/cancel` (or send the exact text `算了`) to stop your own running chat turn. The reply is “stopped”. Background tasks and member tasks are unaffected; use `/stop` or `/task cancel` for them. If `算了` is sent when no turn is running, it is treated as an ordinary message (it may be an answer to a question). Only `/cancel` replies “nothing is running”. Some things cannot be recalled: commands already completed in that turn (`cleanup`, `diag`, `act`, `mr`) and messages already sent. Recalling a message does not stop the turn (Feishu recall listening was removed in 3.30 because lark-cli does not receive recall events). To stop it, send `/cancel` or `算了`.
- To pause one task, use `/stop demo-shop#3`; `/resume demo-shop#3` resumes it. A project is never paused as a whole. Sending `/stop` without a task reference replies with usage and candidate task references.
- The first line of a task completion message is the result: `PASS`, “no verify command set”, `BLOCKED`, or “checkpoint reached”. The coordinator retells it in its own words instead of forwarding it verbatim, so you may not always see the word `PASS` on the first line. To check it, use `/task <short-name>#N`.

## 5. The verify gate: saying “done” does not count

When a task has a verify command, the service runs that command itself after the agent says the work is done:

1. If the command passes, the result is `PASS` (the service re-ran the verify command and it passed).
2. If it fails, the end of the output is sent back to the same session for rework. By default this happens at most 2 times (`tasks.verify_retries`).
3. If it still fails after rework, the task is handed back as failed. The result is `BLOCKED`, with the reason and output.

The guarantee is narrow: “the command you set passed when the service ran it”. It cannot guarantee anything the command does not test. Write a verify command that distinguishes success from failure.

Notes:

- By default, a Claude task pushes its branch and creates a draft pull request before saying it is done; only then does the service re-run verification. If verification fails, the draft may already exist. Only `PASS` means verification passed. Whether to merge the pull request is your decision. ZCode tasks and cloud tasks work the other way around: the service creates the pull request only after the re-run passes.
- Logs are in `<tasks.root>/gates/<task-id>/gate-<n>.log` (by default under `~/work/.bot-tasks/`).

### 5.1 What happens without a verify command

The result says “no verify command set, not re-checked by the service”. The task is still counted as finished, and the pull request is still created. If an acceptance command was written when the work was assigned, the service uses it as the verify command. Otherwise the service does not invent one.

For read-only roles (review, product and requirements), verification is also not run when there is no commit on the branch.

Therefore, for important work, state the verify command before assigning it. If the task has already come back and you want another check, ask for a new task with a command.

### 5.2 Changing the verify command halfway

If the command was wrong and the task is already running, tell it the new command. After the coordinator runs `tasks.py task --do 改验证 --task <short-name>#N --arg <new-command> --why <reason>`, the gate uses the new command. The completion report says “the verify command was changed halfway; the original was …”, so the change remains visible.

```text
demo-shop#3 Change the verify command to python3 -m unittest tests.test_promo
```

### 5.3 Exceptions

Not every failure is sent back twice:

- **Work for which the service selects the model automatically** (local development work with a verify command): it starts at sonnet. If verification fails a second time, the service switches to a stronger model and continues on the same branch. If needed, it escalates up to the highest opus level (xhigh). If you named a model in chat (for example “use opus”), the task is marked “owner-specified” and is not escalated automatically.
- **The same tests fail twice:** it is not sent back again. The result is `BLOCKED` directly. Another rework round would waste the run.
- **Verification did not finish** (timeout, missing dependency or a broken test environment): the result is `BLOCKED (verification did not finish; it did not fail; no rework)`. There is no rework and no model switch. The upper level handles it. If the verify command runs longer than 20 minutes (`tasks.verify_timeout_min`), the upper level is also asked to look.
- **A task automatically assigned to ZCode:** it gets only one chance. If it fails, Claude takes over. ZCode is off by default; see “Agent adapter layer” in [tasks.md](../tasks.md) (Chinese).
- If the hand-back content says “hand back as failed”, the service finishes it that way and does not re-run verification.
- Cloud task: verification is re-run on this machine. If it fails, the task comes back as `BLOCKED`. There is no chance to switch agents.

## 6. Independent acceptance: the person who writes code cannot change the acceptance tests

Use this when the acceptance criteria can be written as tests and a mistake would be expensive: a new feature, a behavior change or a user-visible bug. Say this when assigning the work:

```text
Add shipping-cost calculation to demo-shop: free shipping when the total reaches 99. Use independent acceptance: someone else writes the tests first, then work starts.
```

The instruction is `验收: 独立` (independent acceptance). The service then:

1. Starts a new session with the acceptance role. It reads the task brief and existing code, writes tests and commits them.
2. Records the newly added test files and locks them.
3. Starts the lead's session to write code. If the lead changes those files, the verify gate sends the task back.
4. If the verify command and the acceptance command differ, each runs once.

When using it, know these limits:

- Only files newly added by acceptance are locked. If acceptance changed existing files, the lead is told, but those files are not locked.
- There must be a verify command or an acceptance command for the gate to block changes. Without a command, the result only lists what changed.
- If acceptance produced no tests, or the role template is missing, work starts as usual and the result line says “no independent acceptance”. Cloud tasks do not run independent acceptance; they run locally instead.
- Claude writes the acceptance tests. If the acceptance agent named by the project does not declare `no_tools` (it has no zero-tool mode), it is not assigned and is not replaced by another vendor. The result line says “independent acceptance was not done (reason)”. That is not an acceptance pass.
- If a test itself is wrong, the lead explains it with `tasks.py ask`. After you or the coordinator answer “unlock the acceptance tests”, the files are no longer locked. A teammate's answer does not count.
- Do not use it for small changes, pure documentation or mechanical work. It wastes one session of quota.
- This flow has automated tests (with a fake CLI). Data from real projects is still being accumulated.

## 7. Work by version: one plan, one lead, one pull request

This section applies when a project uses the built-in workflow “version lead”. `team.workflow` is the default workflow for projects that do not set one. If a project sets `无`, it explicitly disables the gate. If neither the project nor `team.workflow` sets one, there is no gate and no plan is required first. If the project uses your own skill, that skill decides how versions are set, split and accepted. For the switches, see [workflow.md](../workflow.md) (Chinese).

Project work proceeds by version: one version has one plan, one lead and one pull request. Tests, review and release happen once per version.

You state the need. The project lead writes the plan: it sets the version number, writes what this version covers and assigns one lead. Then:

- The lead does the version from start to finish: research, classification, writing, self-testing, the full test run and the draft pull request. When it must read a lot, it starts subagents inside its own session. Several stages or directions of the same job are still done by that one lead.
- Only two kinds of separate tasks may be opened, and the task sheet must state why: independent checks (secret and privacy scans, a clean installation that follows the docs, independent acceptance tests), and truly unrelated blocks (another machine or a completely different toolset, such as making a video with another set of tools). A separate task only pushes a branch; the lead merges it in.
- When the lead finishes, the upper level assigns review. Review starts only after the lead and all separate tasks have come back. It only reads the diff. Required fixes go back to the same lead. After review passes, you decide whether to merge. A release also needs your explicit approval: you say it yourself (your original words go directly to the lead, for example `<short-name>#N release beta`); a member's `instruct` cannot carry `--release`.
- Questions that need your decision are collected and asked once, not one by one.
- New requirement points go to the lead of the version already in progress; they do not start a separate track. If they arrive after review has started, they go into the next version. Only an urgent production fix or an unrelated repository starts separately.
- For a small job that one task can finish, the plan uses `--version 临时`. The same task tests itself and creates the pull request. A project can have at most 3 such jobs per day.
- For work whose quality must be seen, such as interfaces, graphics, motion and video, write one line `画面: <what visual>` when assigning it. These start at opus. Other work starts at sonnet and escalates if it cannot be done.
- When a plan's cost reaches 1×, 1.5×, 2× and so on of its warning line (`预算: N`, or `tasks.quota_alert.plan_usd` if absent), you receive a direct message. Work does not stop.
- One job has one lead. Long-term work in the same area (for example “login” or “payment reconciliation”) always goes to the same lead. If the session is still warm, it continues. If it is cold, the lead reads its record first (current state, open items and decisions). Only one task for the same job runs at a time; later ones queue.

```text
For login, I want third-party sign-in. Start with WeChat and GitHub. Write a plan and give me one pull request when it is done.
```

Task starts and progress inside a plan are recorded on the board. They are not sent as individual messages. When a separate task finishes, the service sends you one line directly. When the lead finishes, it first reports to its upper level; after acceptance, the upper level tells you. Use `/tasks` or `/team` to inspect progress.

## 8. Listen mode: it also reads messages that do not @-mention it

This exists only in Feishu groups, and you enable it group by group. Every group is off by default.

```text
@assistant /listen on
@assistant /listen off
@assistant /listen status
```

- After it is enabled, the service pulls new group messages about every 40 seconds. After 25 quiet seconds, the batch is handed to Claude, which decides whether to speak. Silence is the default.
- It answers in a fixed format: whether to speak, which message to answer, and what to say (since 3.27). If the format is wrong, it is treated as “do not speak”; its raw words never leak into the group.
- It may speak when someone mentions it or you, when someone is stuck on a question it can clearly answer and nobody answers, or when there is a good opening for a joke. After speaking, it does not speak proactively again for 10 minutes.
- Listen-mode sessions run with “not the owner” permissions, even if a batch contains your messages.
- WeCom has no listen mode: the platform pushes only direct messages and group messages that @-mention the bot.

> **Note**: the optional “decision point” (`decide`) is off by default. If you change `decide.enabled` to `true`, listen-mode judgment starts running. The template backend is `rules`, which judges locally and sends nothing out. Only an external backend (`jev`, `openai` or `haiku`) sends listen-mode group messages out: sender names, user IDs and text, plus the bot's and your names and the “group listen mode” section of the rules. Phone numbers, email addresses and IP addresses are not removed. The `haiku` backend sends this content to Anthropic. `jev` and `openai` send it to their configured addresses. To turn it off, set `decide.enabled` to `false` and restart the service. See the fields in [config.md](../config.md) (Chinese).

## 9. Schedules

Ask it to do something on a timetable, for example a morning check:

```text
Every morning at 9, check whether demo-shop has a red CI run. Tell me if it does. Read-only; do not change code.
```

- All times use the instance time zone (the configured `timezone`; if absent, the system time zone). You can say “every day at 09:00” directly. Cron expressions, intervals and one-shot runs are also supported.
- Each schedule has its own permission scope (which directories it can read, and which tools and commands it can use), never wider than its creator. A run with a read scope needs `bwrap`; without it, it does not run.
- After 3 consecutive failures, it pauses automatically.
- `/schedules` shows the list. Sending `/schedule` alone also shows usage. The coordinator can list (`tasks.py sched --do list`), pause, resume and stop schedules created by this chat without asking you to send a command. For creation, timetables, probes, permission scopes and stopping, see [schedules.md](schedules.md).

## 10. Feishu Tasks sync

This is off by default. After `feishu_tasks.enabled` is enabled, work you assign in a direct message is synchronized into Feishu Tasks: the bot is the assignee, you are a follower, and the service writes status and results from the task state. Assigning a Feishu task to the bot inside Feishu Tasks also counts as assigning work in a direct message. The app needs extra task permissions first. For the list, see `feishu_tasks.enabled` in [config.md](../config.md) (Chinese). For the principle, see “Feishu Tasks sync” in [tasks.md](../tasks.md) (Chinese).

## 11. Cloud execution

Large jobs can run in the official Claude cloud instead of using memory on this machine:

```text
Run this job in the cloud.
```

Requirements: `tasks.cloud.environment_id` is configured; you personally assign the work; the repository remote is GitHub. If any requirement is missing, the job runs locally instead. The cloud does not save subscription quota and does not have this machine's hooks. Do not send a private company repository to the cloud. When it finishes, the branch is pulled back to this machine and the verify command is re-run. If it fails, the task comes back as `BLOCKED`. See section 6.4 of [tasks.md](../tasks.md) (Chinese).

## 12. Quota and budget

- Cost: Yonty Bot is free (MIT). A member or task uses the account and quota you signed in to on this machine for whichever agent runs it, no matter who @-mentions the bot; Claude tasks use the Claude account and quota. Anthropic currently counts `claude -p` against subscription quota. The rule may change; the official wording is “For now”. See the [official note](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan).
- The “dollar equivalent” in a Claude task is calculated by the command line at API list prices. It is only for comparing task sizes, and subscription billing does not use it. Usage reported by other agents is recorded in `agent_usage`, and cloud usage in `cloud_usage`; these are not the same price scale.
- A Claude task stops at its estimated cost and hands back. The coordinator or you decide whether to continue it (`<short-name>#N continue; raise the budget to X`). Other agents are not stopped by cost; their own time and tool-call limits apply. Chat has no such cap.
- If subscription quota is being used faster than time, it sends you a private warning. It only warns.
- When quota reaches 95% (`tasks.quota_pause`) or a limit is hit, the service returns running Claude tasks to the queue, sends you one direct message, and continues automatically after the quota refreshes. You can answer “switch to ZCode” to change the worker, send `/quota go` to use the remaining quota, or send `/quota` to inspect the state.
- Patch versions of lark-cli, wecom-cli and mcporter are installed automatically by default (`updates.enabled: true`). When Claude Code, agy, Devin or Pi has an isolated-installer entry, a new version is also installed into its own directory automatically while that agent has no running tasks, and the service switches only after the self-tests pass. Other new versions only remind you first. Set it to `false` to turn this off.
- When Yonty Bot itself has a new version (the source repository is checked once a day), the default is one private reminder: from which version to which version, the first few highlights, whether upgrading waits for running tasks, and whether there are manual steps. Send `/upgrade` to upgrade. `/status` also shows one line. On the machine that hosts the instance, the instance owner's Unix user can also run `python3 <instance-directory>/tasks.py upgrade`. It uses the same upgrade unit as `/upgrade`; progress and the result are reported to your direct message and marked “local command line”. Sandboxes of members and tasks cannot use this command to upgrade the service, and it is refused if an upgrade is already running. Before upgrading, the target commit is checked: `updates.ci_check` (default `ci-ok`) must be `success` before only the smoke tests run. If the `v<version>` tag points exactly to the target commit, and the tag corresponds to a non-draft, non-prerelease formal Release, it is treated as already verified. To let it upgrade patch versions itself, enable `updates.auto_patch`: it uses the same `/upgrade` path automatically only for a patch version, only when there are no manual steps, only when `UPGRADE.json` does not require waiting for tasks (or no tasks are running), and only when no conversation is in use. Each version is tried automatically only once.

## 13. Limits

- Small changes are done directly in chat and do not pass through the verify gate. If you want the gate, say clearly “run it as a background task” and write a verify command.
- A task without a verify command is not re-checked. `PASS` appears only on a task that has a command and passes it.
- Hooks block by command text. They stop direct actions, but cannot stop evasions such as writing a script first and then executing it. Use GitHub branch protection as the backstop for main branches: require pull requests and forbid force pushes, and do not give the bot's account bypass permission. See [boundary.md](../boundary.md) (Chinese).
- There is no sender allow-list. Who can find the bot is determined by the Feishu app's availability scope. Do not put people you do not trust in the group.
- By default, chats and tasks do not run in a sandbox. They use the same system user as you and can read sign-in credentials on this machine.
- Claude Code is the main line. agy, Devin and Pi can be agents for members and tasks (see [config.md](../config.md) (Chinese)). ZCode is off by default, and Codex is not implemented yet.
- WeCom has no context and no listen mode. Sending and receiving passed a live test on 2026-11-20 and has not been re-tested in this period.
- macOS can be tried, but a closed lid means missed messages. The watchdog and `/upgrade` depend on systemd, which macOS does not have. It has not been tested live.
- There is no web console. The docs are mostly in Chinese; eight user docs already have English versions under `docs/en/`. Service-composed text is Chinese by default, and with `language: en` the parts already moved into `app/i18n.py` are in English.
- “Read the record and take over” and “independent acceptance” have automated tests. Data from real projects is still being accumulated. There is no performance data for cloud execution and automatic selection.

## 14. Command table

Send `/help` to see what is currently available. The first screen groups commands under “assign work, progress, members, schedules and external events, permissions, agents and models, system”, with one sentence and one example per group. Send `/help <group>` to expand one group, or `/help all` to see everything. Common commands:

| Command | Who can use it | Effect |
|---|---|---|
| `/tasks`, `/task <short-name>#N` | Everyone | List tasks, or show one task's progress |
| `/task brief <short-name>#N` | People who can see it | Complete task brief |
| `/task cancel <short-name>#N` | You, the requester | Cancel; keep the branch |
| `<short-name>#N <content>` | You, the requester | Add information or answer |
| `/approve`, `/reject <short-name>#N` | You | Approve or reject work from a teammate |
| `/approve`, `/reject gN` | You | Approve or reject an agent's request to read blocked material. If approved, the service reads it for the agent and gives the content to the requesting session |
| `/allow`, `/always`, `/deny pN` | You | Decide a permission request: allow once, always allow (bound to the requesting member), or deny. See section 4.3 of [boundary.md](../boundary.md) (Chinese) |
| `/perms` | You | Permission requests waiting for you and “always allow” rules. `/perms revoke <subject> <number>` revokes one |
| `/why <short-name>#N` | You | Why it is queued or reassigned |
| `/cancel`, `算了` | The sender | Stop the sender's own running chat turn; background tasks are not touched |
| `/stop short-name#N`, `/resume short-name#N` | You | Pause one task and resume one task (project-level pauses are gone) |
| `/listen on｜off｜status` | You (@-mention it in a Feishu group) | Listen-mode switch |
| `/quota` | You (direct message) | Quota and choices after a pause |
| `/status` | You (direct message) | Quota, running tasks and recent errors; one extra line when Yonty Bot has a new version |
| `/new` | Direct message | Start a new session |
| `/members`, `/projects`, `/todo` | You (direct message) | Member roster (one “Talk” button per person on Feishu), projects and project leads, and items waiting for you. Tapping the Feishu bottom menu does the same; see [feishu-menu.md](feishu-menu.md) |
| `/projects init <repository-path> [member-name]` | You (direct message) | Create a member for a repository and assign it as project lead in one step. Without a member name, the default name is used |
| `/talk <member-name>`, `/back` | You (direct message) | Enter a direct conversation with this member: later messages go directly to that member, which replies when free. It exits after 30 minutes without messages. `/back` returns to the coordinator. Not available in groups; see [members.md](members.md) |
| `/team`, `/schedules`, `/updates`, `/upgrade`, `/retro` | You | Roles, schedules, updates, upgrade and retrospective data |
| `/agents`, `/agents check`, `/agents update <name>`, `/agents resume <name>`, `/agents drill <name>`, `/agents skip <name>`, `/agents issue <name> [send]` | You (direct message) | Installed and latest versions of the underlying agent programs (Claude Code, agy, Devin, Pi and ZCode). When a new version exists and that agent has no running task, it is installed into its own directory automatically and switched only after self-tests pass (if a task is running at the switch moment, the installed copy is kept and switched after the task finishes). Running tasks keep the program they started with; new tasks use the new version. If self-tests fail, nothing is switched and you get the `skip` and `issue` options. `drill` exercises the version in use. See the end of [config.md](../config.md) (Chinese) |
| `/agents models [name]`, `/agents default <name> <model> [effort]`, `/agents refresh` | You (direct message) | Model lists and effort levels for each agent; set a model for one agent (stored in instance state, not in config.json); re-check the lists. See “Agent auto-discovery and model lists” in [config.md](../config.md) (Chinese) |
| `/model`, `/model <who> <replacement>` | You | Show or change the agent, model and effort for the coordinator or one task. See section 15 |
| `/persona` | You | Show the standing prompts. See section 15 |

For the full table and explanation, see section 2 of [tasks.md](../tasks.md) (Chinese).

## 15. Models, standing prompts and watched work (3.30)

### 15.1 Changing models: `/model`

The service answers itself and uses no quota. Only you can use it.

```text
/model
/model controller opus xhigh
/model demo-shop#3 opus high
/model demo-shop#3 zcode
/model controller agy
/model controller agy gemini-4-hydrogen-low high
/model controller claude
/model controller default
```

- `/model` alone lists what the coordinator uses now and what each running task uses.
- Then write “who” and “replacement”. Who: `controller`, or a task's `<short-name>#N`. Replacement: agent (`claude`, `zcode`, `agy`, `pi`, `devin`), model name and effort (`low`, `medium`, `high`, `xhigh`, `max`). Several can be written together. `default` returns to the default.
- For a task, `default` is treated as switching back to Claude with a new session. It is refused while the task is running. If you only want to change the model, write the model name.
- Claude models use the aliases in `tasks.models` (default haiku, sonnet and opus), or a complete name starting with `claude-`.
- Coordinator: the change takes effect on the next turn. The setting is stored in `state/runtime.json`. Without a setting, the default agent for the `ctrl_chat` purpose is used. You can explicitly switch to Claude, agy (3.31), Pi or Devin (3.33). agy and Devin are discovered automatically after they are installed and signed in, and can be selected after a model is set with `/agents default` (Pi and ZCode must be configured in `tasks.agents`). If one cannot be used, the service says why and how to fix it. Explicitly switching agents starts a new session; previous conversation is not carried over. `/agents use` affects only new sessions; a default session already in progress continues with its original agent. `default` returns to the current default, and the receipt names the actual agent.
- When the coordinator uses agy: the service creates an empty workspace under `chat-ws/` in the instance directory for each session and writes it into the guard hooks and rules (including standing prompts). Every tool step must pass the hook. If one step does not, the turn stops and tells you which agent can actually be selected now. If none can, it asks you to read `/agents`. On Linux, agy's `--sandbox` restricts nothing. Guards rely entirely on hooks, as with locally running Claude; see “agy's boundary” in [config.md](../config.md) (Chinese). When Pi or Devin is the coordinator, the same hook-only boundary applies and every step is checked; see “Pi's boundary” and “Devin's boundary”. Listen mode requires an agent with the `structured_output` capability. If no such agent is available, listen mode stops automatically and `/status` says why. agy on stream-json has this capability: listen mode hands a zero-tool turn to it and follows the structure returned through `--json-schema`; if it only returns prose (`rc=0` but no `structured_output`), the bot stays silent and the prose does not go into the group; when an older version exits non-zero because it does not recognize `--json-schema`, `zero_turn` reports the reason and the turn is treated as not run. agy on ACP does not have this capability. If the coordinator's agent has no `compact` capability, session compaction is skipped when due. Uses such as retrospectives, which hand untrusted material to a model for one-shot judgment, require the `no_tools` capability. An agent without it is not selected. When such work is handed to another vendor, it uses only a zero-tool single turn (no tools are available and the working directory is outside the instance directory). A coordinator conversation already in progress keeps the agent it started with. This is known behavior: if that agent later becomes unavailable, the service reports an error and suggests `/new` for a new session; only the new session uses the current default agent. The service does not switch a half-finished conversation automatically. If the agent explicitly selected with `/model controller` is unavailable, `/new` cannot switch away; the error lists only the agents that can be selected.
- Before switching, the service checks immediately whether the agent can be used: not installed, not signed in, no model selected, or its rules file does not fit (agy truncates at 24 KB). In these cases it does not switch. The receipt says why and what to do, and the old setting remains. If the receipt says “switched”, the next turn can start. If it is not installed, the receipt gives installation instructions. If it is not signed in, it gives the sign-in command for you to run in a terminal (`devin auth login` for Devin). After installing or signing in, send `/agents refresh` to re-check. `/agents`, `/status`, startup health checks, assignment and member switching all use the same sentence. If the coordinator already in use no longer fits because you later made the rules or standing prompts longer, that turn's reply lists the size of each section and how to trim it. It does not silently switch back to Claude. After trimming, it continues. Switching a member (`/model <member-name> …`) or the default coordinator (`/agents use`) is checked in the same way first.
- Task: model and effort take effect on the next turn in the same session. Switching agents starts a new session, which takes over in the same worktree and branch and first reads `git log` and `git diff`. An agent cannot be switched while the task is running; wait for the current turn to end. The new agent must be usable: agy and Devin rely on automatic discovery and a configured default model; Pi and ZCode must be configured in `tasks.agents`.
- The coordinator can also change it for you: `tasks.py task --do 换模型 --task <short-name>#N --arg "opus xhigh" --why <reason>`.

### 15.2 Standing prompts: `/persona`

Set long-term requirements for a role or a project, for example “people in this project are concise and give the conclusion first”. The service attaches them automatically when starting a session. The agent does not need to read them itself.

- `/persona`: list what exists and how long each one is.
- To write or change one, tell the coordinator in a direct message, for example “the standing prompt for project demo-shop: write tests before every change”. The coordinator runs `tasks.py persona --target "项目 demo-shop"` and passes the body on standard input; the service writes it. `--target` is `角色 <name>` or `项目 <short-name>`. An empty body deletes it.
- You can also edit files under the instance's `prompts/` directory directly. For paths, see the “prompts/” section of [config.md](../config.md) (Chinese).
- Only newly started sessions carry them. Open sessions do not change. The coordinator (and listen mode, which shares `base_cmd`) loads the instance's `prompts/角色/主控.md` if it exists (behaving as before when it does not), but does not carry project standing prompts.
- Agents cannot change these files themselves. A command handed in by the coordinator is valid only in that direct-message turn.

### 15.3 Watched work

When an external service (GitHub, X or your forwarder) pushes an event, hand it to a task for follow-up. First configure `webhook` in `config.json`, then explain it in a direct message:

```text
When GitHub has a new issue for demo-shop, hand it to demo-shop#12: first decide whether it is a bug, and reproduce it if it is.
```

- The coordinator runs `tasks.py watch --do add` to attach it. The ID is `<short-name>#W<number>`. To see all of them, say “show watched work”. To stop one, say “stop demo-shop#W1”.
- Events enter the task inbox as notes. The task handles them with its original permissions. The event itself carries no permissions.
- For configuration, the three verification methods, public addresses and security boundaries, see [webhook.md](../webhook.md) (Chinese).
