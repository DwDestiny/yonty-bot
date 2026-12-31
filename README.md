# Yonty Bot

<p align="center"><b>English</b> · <a href="README.zh-CN.md">简体中文 (README.zh-CN.md)</a></p>

> 6.14.0 · 2026-12-31 · MIT · **English** | [简体中文](README.zh-CN.md)

**Give coding agents work from a Feishu/Lark or WeCom group chat.** The coordinator only coordinates. Each project has one lead member, which gives each job to one lead agent, and the lead does the whole job on its own branch in the background. It works with Claude Code, Antigravity (agy), Devin and others. The service re-runs your verify command and reports PASS only if the command passes. Standing members keep a persistent, bucket-isolated chat workspace, so multi-turn conversations continue across turns and `_tmp/` drafts survive.

[![CI](https://img.shields.io/github/actions/workflow/status/DwDestiny/yonty-bot/ci.yml?branch=main&label=CI)](https://github.com/DwDestiny/yonty-bot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/DwDestiny/yonty-bot?label=release)](https://github.com/DwDestiny/yonty-bot/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)](docs/en/quickstart.md)
[![Live Homepage](https://img.shields.io/badge/Live%20Homepage-dwdestiny.github.io%2Fyonty--bot-blue)](https://dwdestiny.github.io/yonty-bot/)
[![Docs Hub](https://img.shields.io/badge/Docs%20Hub-dwdestiny.github.io%2Fyonty--bot%2Fdocs-blue)](https://dwdestiny.github.io/yonty-bot/docs/)

```bash
python3 scripts/demo.py --auto --fast   # 30-second zero-config local demo
curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash
```

<p align="center">
<img src="docs/assets/hero/hero.en.webp" alt="“Done” doesn't count. The service re-runs the check itself. Fail, and it goes back. Signs along a road read Chat request, Start and Says done. A red barrier stops the task, a receipt reads npm test · 1 failed, 11 passed, and PASS and You merge wait beyond the barrier." width="100%">
</p>

Self-hosted, MIT. You and your teammates share one group: a teammate's code question gets an answer on the spot, and a teammate's code change starts only after you approve. If a task has no verify command, the service does not re-check it, and the result says so.

Feishu is the Chinese workplace chat from ByteDance (its international version is Lark). WeCom is Tencent's enterprise WeChat. Yonty Bot connects to both. It has no link to either company.

## Four reasons teams pick Yonty Bot

1. **Verify-Gate: "done" doesn't count.** When a task says it is done, the service re-runs the verify command you set when assigning it. Failures go back to the same worker with the output, twice by default, and a task that still fails comes back as BLOCKED. Read the result, not the claim.
2. **Bring ANY coding agent.** Claude Code, Antigravity (agy), Devin, Pi and ZCode all sit behind one adapter layer, with the same in-process, fail-closed guard chain and sandbox boundary around each engine. Add an adapter, not a new workflow.
3. **Dual-gear personality and sub-2s warm replies.** The default `tsundere` style is playful and protective in daily chat and switches to a no-nonsense battle face on failures, approvals and boundary refusals. Warm processes reuse the owner's agy ACP session, built-in guards run cached in-process (about 281 ms to 6.9 ms), and the Feishu gateway streams the first chunk into one card update.
4. **30-second zero-config local demo and 1-line install.** [`python3 scripts/demo.py --auto --fast`](scripts/demo.py) drives a temporary instance with the real router, task store, approval gate and verify gate, with no credentials, network or API key. Then install with [`bash install.sh`](install.sh), or use [`python3 scripts/setup.py`](scripts/setup.py), [`pip install -e .`](pyproject.toml) or [`docker compose -f docker/docker-compose.yml up`](docker/docker-compose.yml).

## Demo

<p align="center">
<img src="docs/assets/demo/demo.en.gif" alt="13-keyframe animated walkthrough of a real session: the coordinator streams a reply with the tsundere and battle-face switch, a background member says it is done, the service re-runs the verify command, the failed test is sent back for rework, PASS returns, and a draft pull request is ready for the owner." width="100%">
</p>

The animation is generated from the same flow exercised by `python3 scripts/demo.py`: a streaming reply with the dual-gear voice, a background task that fails its verify re-run and is reworked, then PASS and a draft pull request. It contains no real names, company names or IDs, and no unreleased version header.

## Architecture in four diagrams (6.x)

<p align="center">
<img src="docs/assets/diagrams/flow.en.webp" alt="From one message to a pull request (6.x diagram): someone asks in chat, the coordinator picks it up, the project lead scopes and dispatches, a teammate's job waits for your approval while your own jobs queue directly, workers finish in the background on their own branch and open a draft PR, the service re-runs the check and sends failures back to the task (not to your chat), a read-only review returns fixes to the same worker, PASS comes back and merging is your call. Footnote: for a teammate's job the coordinator can also queue one task; you still approve it, and that task opens its own draft PR before the check is re-run." width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/layers.en.webp" alt="Coordinator, Project Lead, Background Workers (6.x diagram): you and your teammates chat in Feishu/Lark or WeCom; one coordinator per chat is playful in daily chat and crisp in crises, answers questions, does quick edits, remembers decisions and hands big jobs to the project lead; the project lead keeps a member roster, reads code, scopes work, dispatches online members and reviews without writing code (sessions rotate, the dossier stays); background tasks run on multi-engine branches with workers, independent checks kept separate, and read-only review; red dashes show approvals, spending and direction coming straight to you; the service is ordinary code, not an LLM, and handles identity, in-process guards, queueing, re-runs and stops." width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/gate.en.webp" alt="Re-run check: done doesn't count (6.x diagram): the task says it is done, nothing counts until the service runs the check itself; edited acceptance tests fail it too; passed is marked PASS and goes to the project lead; could not finish (stopped or blocked by a guard) is BLOCKED with no rework; failed goes back with the output, twice at most by default; still failing switches to a stronger model if there is one, otherwise BLOCKED; with no check command the report says so, and read-only roles that commit nothing skip the check." width="640">
</p>

<p align="center">
<img src="docs/assets/diagrams/boundary.en.webp" alt="What is blocked and what isn't (6.x diagram): first, who is asking, by Feishu or WeCom account, not by what they claim. Hooks block in-process and fail-closed: posting as you, reading private folders outside your DM, reading code-host tokens, editing config or skipping git hooks; quote-splitting, xargs, symlink escape or corrupt config fail closed; teammates' non-bot/ pushes, merges, releases, secrets in new commits, or running claude on registered devices are blocked. Teammates' tasks wait for your approval and lapse in 24 hours unapproved; once approved they still run with teammate rights; actions registered as needing authorization are held. Not enforced or only partly: your own tasks' no-merge/main-push/release rules, secret-scan misses, cloud runs skipping local hooks, custom scripts executed after writing, branch protection as backstop. Shared multi-engine guards and sandbox: Claude/agy/Devin/Pi/ZCode run the same in-process hook chain; sandbox writes only its worktree, outbox, session log and allowed folders, and can still read local agent logins and git history; network stays open." width="640">
</p>

<p align="center">
  <a href="#how-a-job-runs">How a job runs</a> ·
  <a href="#group-chat-examples">Group chat examples</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#security-boundaries">Security boundaries</a> ·
  <a href="#comparison">Comparison</a> ·
  <a href="#docs">Docs</a>
</p>

## How a job runs

<p align="center">
  <img src="docs/assets/screenshots/feishu-task.png" alt="Real screenshot from Feishu on the web, an excerpt with a Chinese interface. Left: a direct message. The owner asks the bot to start on the open-source launch, and the bot replies that it has started. Later the owner says to merge when it is ready. The bot reports that 3.18.0 is merged into main, with a pull request card, and then posts the Feishu task link 'yonty-bot · 开源推广一期'. Right: that Feishu task, marked done and owned by the agent. Its execution log lists the finished subtasks. Names and avatars are replaced and the watermark is removed. Unrelated messages in between, and the last two paragraphs of the merge reply, are left out." width="100%">
</p>

This is a real screenshot (an excerpt) from the author's own instance. The interface is in Chinese. On the left is a direct message: a one-line request, and the bot starts. Later you say to merge when it is ready, and it merges into main and posts a link to the Feishu task. On the right is that Feishu task: done, with one line for each finished subtask. Names and avatars are replaced and the watermark is removed. Unrelated messages in between are left out, and the merge reply keeps only its first paragraph.

The steps from start to finish:

1. You say what you want built, in a direct message or a group, with a verify command.
2. Your words go to the project lead (a standing team member) unchanged. It reads the code, decides what this version covers, and does the work or splits it among other members.
3. The lead works on its own branch in the background from start to finish: research, code, tests and a draft pull request.
4. When the lead says it is done, the service re-runs the verify command and sends the task back in the background if it fails. Then a reviewer reads the diff, and fixes go back to the same lead.
5. The re-run passes, so the result says PASS. The bot reports back in the chat where you gave the job, with a link to the draft pull request.

## Four highlights

**"Done" doesn't count.** For a task that has a verify command, the service runs that command again when the task says it is done. If it fails, the task goes back for rework, up to 2 times by default. If it still fails, the task comes back as BLOCKED. For a task without a verify command, the result says "no verify command set, not re-checked by the service".

**One job in, one draft pull request out.** The project lead sets the version, splits the work and accepts the results. A project job gets one plan, one lead and one pull request per version. When the lead must read a lot, it starts subagents in its own session instead of splitting the job into many tasks. Only independent checks, blocks that need another machine or toolset, and the review run as separate tasks. The pull request is a draft, and you decide whether to merge. See [docs/tasks.md](docs/tasks.md) (Chinese).

**Use it together in a group.** A teammate @-mentions it with a code question. It looks and answers, with no approval from you. When a teammate wants a code change, it writes a task brief and waits for your approval before it starts. An approval that nobody gives expires after 24 hours by default. Who you are comes only from the sender ID that Feishu or WeCom provides. A message that claims "I'm the owner" counts for nothing.

**Progress shows up in Feishu Tasks.** With Feishu Tasks sync on, each job you give it in a direct message becomes a Feishu task: one per plan, with the bot as the assignee and you as a follower. Each finished subtask adds a line. The service, not the model, writes the time, models, cost and pull requests into the task description, and checks the task off when the work is done. Assigning a Feishu task to the bot also counts as giving it a job. Sync is off by default, and the app needs extra task permissions. See [docs/en/usage.md](docs/en/usage.md#10-feishu-tasks-sync).

## Group chat examples

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/assets/scenes/group-banter.png" alt="Staged Feishu group chat in Chinese, named shop 项目群. Lao Chen asks who touched login last night, because login keeps timing out. Xiao Lin claims to have changed only a button color. Lao Chen @-mentions the bot (小助理), which checks the commits: #128, merged into main at 21:40 last night by Xiao Lin with the message 'tweak the button color while I'm at it', cut the login timeout from 30 seconds to 3. The two bicker. Lao Chen says 'I trusted you', and the bot, with no @-mention, adds: 'That trust timed out in 3 seconds.' Xiao Lin @-mentions it to restore 30 seconds and add a timeout test. It replies with a task brief that waits for Zhou Yu to approve. Zhou Yu sends /approve shop#31, the bot replies 'Approved, shop#31 is queued', and Zhou Yu says Lao Chen and Xiao Lin buy the bubble tea this week." width="100%"></td>
    <td width="50%" valign="top"><img src="docs/assets/scenes/group-work.png" alt="Staged Feishu group chat in Chinese, named shop 项目群. Zhou Yu @-mentions the bot (小助理): show 'only N left' on the order page when stock is 5 or fewer, and verify with npm test. The bot hands it to shop's project lead. Then a message that starts with 【shop】 says this version does only this job, and assigns shop#32. Xiao Su @-mentions the bot to ask what the order API returns when stock is too low. It answers: 409, error code STOCK_NOT_ENOUGH, in createOrder in src/order/create.ts. Later the bot reports the job done: the service re-ran npm test and it passed, the review passed too, here is the pull request link, and it suggests merging. Xiao Su: 'That fast? I haven't finished the requirements doc.' Zhou Yu: 'Keep writing. I'll merge after I read the diff.'" width="100%"></td>
  </tr>
</table>

- **Banter (left).** Login keeps timing out, and Lao Chen and Xiao Lin blame each other. The bot checks the commits and finds who changed the timeout. Listen mode is on in this group, so the bot adds a joke without being @-mentioned. Xiao Lin asks it to change the timeout back. It writes a task brief and @-mentions you in the group, and the work starts only after you approve.
- **Work (right).** You give a job in the group. The bot hands your words, unchanged, to the project lead bound to that group (a standing team member), which replies in the group (the message that starts with "【shop】" in the picture) and assigns one lead. While the lead works, a teammate asks the bot about an API, and it answers on the spot. When the lead is done, the service re-runs `npm test`, the review passes, and the bot reports under your message with the pull request link.

Both pictures are staged. The names, the group and the dialogue are made up. The interface is Feishu on the web, and everything is in Chinese because the staged example uses a Chinese instance. 周宇 (Zhou Yu, blue bubbles) is you, and 小助理 (the dark "Y" avatar) is the bot. In the bot's messages, the task brief that waits for your approval, "批了，……排上了" (approved, queued), the "【shop】" prefix and the "派了 ……" (assigned …) line are the service's fixed wording, copied from the code. The other bot lines are made-up examples. In real use, the model writes them. For each line and where it comes from in the code, see [docs/assets/source/scenes/README.md](docs/assets/source/scenes/README.md).

## Where it fits

You can copy the lines below as they are. Replace `shop` with your repo name.

**You manage several repos alone.** Give work in a private chat.

> Add a failed-attempt limit to the login API in shop: lock for 10 minutes after 5 failures. Add tests and verify with `npm test`.

**Your team group has code questions.** A teammate just @-mentions it.

> @assistant Which file holds the order API in shop? What error code does it return when stock is too low?

**You want it in a Feishu group, but quiet.** This is called listen mode: it also reads messages that don't @-mention it, and stays silent by default. It exists only for Feishu groups. No group has it by default, and you turn it on group by group.

> @assistant /listen on

**You use both Feishu and WeCom.** You can connect both at once. They share one rules file, which holds the persona, tone and boundaries.

> List the tasks running in shop today and say which step each one is on.

### When not to use it

- You want a web admin console. There is none here. Everything happens in chat.
- You have no machine that can stay on.
- You need an agent that is not among the supported ones (see [Current limits](#current-limits)).
- You need Slack or Telegram. Only Feishu and WeCom are supported.
- Your group has people you don't trust, and you cannot narrow the app's availability scope. The bot has no allow-list of senders. Anyone who can reach it can make it read code and run commands on your machine.
- You want to run it on someone else's account.

## Quick start

### Try it in 30 seconds, with no credentials

```bash
python3 scripts/demo.py              # interactive walkthrough
python3 scripts/demo.py --auto --fast   # non-interactive, fits an automated check
```

The demo creates a temporary instance, drives the real router, approval gate, task records and verify gate with a fake IM and deterministic agent stub, and cleans up on exit. It never reads your home directory or any real instance and needs no network, API key or IM credentials. See [scripts/demo.py](scripts/demo.py).

### Installation paths

| Path | Command | Best for |
|---|---|---|
| CLI setup wizard (existing) | [`python3 scripts/setup.py`](scripts/setup.py) | Detects agents, validates Feishu/WeCom credentials, generates an instance |
| One-line install | [`bash install.sh`](install.sh) | Fresh Linux server; checks Python 3.9+ and git, clones/updates the repo and starts the interactive setup wizard |
| Editable Python package | [`pip install -e .`](pyproject.toml) | Contributors and local development |
| Containers | [`docker compose -f docker/docker-compose.yml up`](docker/docker-compose.yml) | Reproducible self-hosted deployments |

One-line install: `curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash` (or `bash install.sh` in a cloned checkout) verifies Python 3.9+ and git, clones or updates the source, and starts the interactive [`scripts/setup.py`](scripts/setup.py) wizard. Pass `--demo` to run the 30-second local demo instead, `--dry-run` to check without writing, or `--no-setup` to only clone/update. The wizard generates the instance and prints the service install commands; it does not install or start the service for you.

Containers: the image's default `CMD` runs the safe four-scenario demo (`cli.py demo --auto`), with no credentials required. For production self-hosting, create the instance outside the checkout (`python3 scripts/setup.py` defaults to `~/work/mybot`; set `YONTY_INSTANCE_DIR=~/work/mybot` to mount it into the compose default `${YONTY_INSTANCE_DIR:-../../yonty-instance}:/data/instance`) and override `command` as described in the comments in [docker/docker-compose.yml](docker/docker-compose.yml) to start `python3 /data/instance/bridge.py`. Run it from the repository root with `docker compose -f docker/docker-compose.yml up`.

The unified command-line entry is [scripts/cli.py](scripts/cli.py) (`yonty-bot version|demo|doctor|setup|proto|help`); [pyproject.toml](pyproject.toml) packages `app/` and all of its runtime resources, and the container files live in [docker/](docker/) ([Dockerfile](docker/Dockerfile), [docker-compose.yml](docker/docker-compose.yml)). After `python3 -m pip install -e .`, run `yonty-bot doctor [--lang en|zh]` for a read-only check of Python, git, Node.js and the agent CLIs, or `yonty-bot --help` for the full command list. You can also run `python3 scripts/cli.py <command>` from a checkout.

You use your own Claude subscription. Before you install, read [When not to use it](#when-not-to-use-it), [Cost and subscription](#cost-and-subscription) and [Security boundaries](#security-boundaries).

Prepare an always-on machine (a Linux server is recommended), Claude Code and `lark-cli` installed and signed in, and a published Feishu custom app. The list below has the version requirements and the optional parts.

<details>
<summary><b>Prerequisites</b>: machine, command-line tools, Feishu app, Node.js versions, optional parts</summary>

- **An always-on machine:** A Linux server with systemd is recommended. Supported Linux systems are Debian 12/13, Ubuntu 22.04/24.04, Rocky Linux 9 and the latest Fedora (CI really installs, upgrades and starts the service in these six official container images); Windows and Alpine are not supported. To keep running after you log out, run `sudo loginctl enable-linger`. A Mac can work, but some features are missing, and it misses messages while the lid is closed.
- **Claude Code:** Install and sign in as described in the [official guide](https://code.claude.com/docs/en/setup). The bot uses its account and quota. npm package 2.1.332 needs Node 22 or later.
- **`lark-cli`:** The npm package [`@larksuite/cli`](https://www.npmjs.com/package/@larksuite/cli), needs Node 16 or later. Install it and sign in.
- **A Feishu custom app:** Turn on the bot capability, add permissions, subscribe to events and publish a version. A person has to do all four in the console. See [docs/en/setup.md](docs/en/setup.md). It uses a long connection, so no public callback URL is needed.
- **Node.js:** The three npm packages differ. `lark-cli` needs 16 or later, `wecom-cli` 18 or later, and the Claude Code npm package 22 or later. If you install all three, use 22 or newer.
- **Python 3.9 or later, git**
- **Other agents (optional):** Antigravity (`agy`), Devin, Pi and ZCode need to be installed and signed in by you, and set up under `tasks.agents`. See [docs/config.md](docs/config.md) (Chinese).
- **`gh` (optional):** Needed to open draft pull requests on GitHub.
- **bwrap** (required on Linux; Debian/Ubuntu: `sudo apt install bubblewrap`, Rocky/Fedora: `sudo dnf install bubblewrap`): Needed for scheduled tasks with a limited read scope, and for ZCode tasks. On Linux, `/upgrade` refuses to upgrade without it.
- **WeCom (optional):** `wecom-cli` 1.3.4 needs Node 18 or later. You scan a QR code to create a smart bot. One bot can have only one long connection. See [docs/en/wecom.md](docs/en/wecom.md).

</details>

> [!IMPORTANT]
> Before you add the bot to a group, narrow the app's availability scope in the Feishu console. The bot accepts every private message, and accepts a group message when someone @-mentions it.

When the prerequisites are ready:

1. Clone the repo and enter the folder.

   ```bash
   git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
   ```

2. Run the command-line setup wizard:

   ```bash
   python3 scripts/setup.py
   ```

   It detects installed and signed-in agents, validates Feishu or WeCom credentials, generates the instance and checks runtime dependencies. It never signs in for you; it only prints the login command you should run yourself.
3. Install the service with the commands printed by the wizard. The wizard only generates files and prints commands. It does not start the service for you.
4. Send the first message printed by the wizard, then follow [docs/en/quickstart.md](docs/en/quickstart.md) to verify the setup in a real chat.

The full steps, the non-interactive `--answers` mode and manual troubleshooting are in [docs/en/quickstart.md](docs/en/quickstart.md). Install and sign in to the agents you want first. If you change a CLI install location, generate the instance again. Claude Code can also follow [docs/guide.md](docs/guide.md) (Chinese) and install it with you.

**Patch versions install automatically by default.** `lark-cli`, `wecom-cli` and `mcporter` update on their own for patch versions. Claude Code switches to a new version on its own when it has no running tasks (installed into its own directory and switched over only if the self-tests pass); for other non-patch versions it asks you first. Set `updates.enabled` to `false` to turn this off. A new Yonty Bot version only gets a private reminder; send `/upgrade` to upgrade, or turn on `updates.auto_patch` to let it upgrade patch versions by itself.

## How it works

<p align="center">
<img src="docs/assets/diagrams/flow.en.webp" alt="From one message to a pull request (6.x diagram): someone asks in chat, the coordinator picks it up, the project lead scopes and dispatches, a teammate's job waits for your approval while your own jobs queue directly, workers finish in the background on their own branch and open a draft PR, the service re-runs the check and sends failures back to the task (not to your chat), a read-only review returns fixes to the same worker, PASS comes back and merging is your call." width="640">
</p>

You are the person who installed the bot, called the "owner" in the docs. The roles split the work like this:

- **Coordinator:** the agent that talks with you and your teammates in chat. It answers questions and makes changes that take a few minutes. For a big job, it first asks for the goal, the scope and what counts as done, then hands your original words, unchanged, to the project's member with the handoff command.
- **Member (project lead):** a standing agent that can be any supported one (Claude Code, agy, Devin and others), with its own context, permissions and file. Your words reach it unchanged. It reads the code, sets the version, splits the work, accepts the result and can assign junior members. Use `/talk <member>` to talk to it directly.
- **Lead:** works in the background in its own worktree on its own `bot/` branch, and takes one version from research to code to tests to a draft pull request.
- **Review:** started by the lead when the work is done. It only reads the diff. Fixes go back to the same lead.
- **Independent checks:** checks kept apart from the writer, such as a secret scan, or a clean install that follows the docs. Each pushes its own branch, and the lead merges them in.
- **The service:** ordinary code, not a model. It handles identity, queueing, the verify re-run and stops.

How jobs move and report back:

- **A job a teammate gives:** the coordinator writes the task brief, and work starts only after you approve.
- **Queueing:** tasks that touch the same files, or that wait on an earlier task, queue.
- **Reports:** when a task says it is done, the service re-runs the verify command. The first line of the report is the result: PASS, or where it got stuck. The coordinator tells you the result and anything you need to decide, in a few lines.
- **Pull requests:** each version gets one draft pull request, and you decide whether to merge.

> [!NOTE]
> A draft pull request does not mean the work was verified. Read the result. A default Claude task pushes its branch and opens the draft pull request first, and the service re-runs verification after that. Tasks that run in the Claude cloud and ZCode tasks work the other way around: the service opens the draft only after the re-run passes. Opening drafts works with GitHub and Alibaba Cloud Codeup. On other platforms you get the branch name.

<details>
<summary><b>Verify re-run outcomes</b>: passed, failed, still failing, couldn't finish</summary>

<p align="center">
<img src="docs/assets/diagrams/gate.en.webp" alt="Re-run check: done doesn't count (6.x diagram): the task says it is done; the service runs the check itself; edited acceptance tests fail it too; passed is marked PASS and goes to the project lead; could not finish (stopped or blocked by a guard) is BLOCKED; failed goes back with the output twice at most by default; still failing switches to a stronger model or BLOCKED; with no check command the report says so; read-only roles that commit nothing skip the check." width="640">
</p>

</details>

<details>
<summary><b>Who does what</b>: coordinator, project lead (member roster), background workers on multi-engine branches, and what the service handles</summary>

<p align="center">
<img src="docs/assets/diagrams/layers.en.webp" alt="Coordinator, Project Lead, Background Workers (6.x diagram): you and your teammates chat; the coordinator handles each chat with a dual-gear voice; the project lead keeps a member roster and does not write code; background tasks run on multi-engine branches with workers, independent checks and read-only review; approvals, spending and direction come straight to you; the service is ordinary code that handles identity, in-process guards, queueing, checks and stops." width="640">
</p>

</details>

## More features

- **Feishu menu and cards.** After you set up a custom menu in the Feishu developer console, one tap shows the member roster, the projects, what waits for you and the tasks. A member card also has a button that starts a direct conversation with that member (`/talk <member>`, and `/back` returns to the coordinator). Card buttons wrap on a phone. You set up the menu yourself in the console. See [docs/en/feishu-menu.md](docs/en/feishu-menu.md).
- **Several agents.** Members and tasks can use Claude Code, Antigravity (agy), Devin, Pi or ZCode, and the service applies the same guards to each. `/agents` shows each agent program's installed version and whether a newer one exists. Claude Code, agy, Devin and Pi switch over on their own when they have no running tasks (installed into their own directory, switched over only if every self-test passes; otherwise nothing is switched and you get the `skip` and `issue` options), and running tasks keep the program they started with. For the others you tap to update in place, and if the self-check after an update fails, the service stops giving that agent new work. See [docs/config.md](docs/config.md) (Chinese).
- **Devin cloud sessions (optional, off by default).** Jobs that need macOS, Windows or a GPU can run on a Devin cloud machine. Only the GitHub repos you list can go to the cloud, the cloud does not pass the local hooks, and it counts against your Devin plan quota. See [docs/config.md](docs/config.md) (Chinese).
- **Automatic pull request review.** When a GitHub pull request is opened or gets new pushes, a read-only review member reviews it and posts its comments on the pull request. You set up the webhook yourself. See [docs/webhook.md](docs/webhook.md) (Chinese).
- **Fixed leads and records.** A long-running area of work (for example login, or payment reconciliation) has a fixed lead. If it can continue the last session, it does. With a new session, it first reads the record: current status, open items and what was decided last time. See [docs/tasks.md](docs/tasks.md) (Chinese).
- **Acceptance tests written first.** Write `验收: 独立` (independent acceptance) when you give the task. Before work starts, another role reads the task brief and the existing code and writes tests. If a developer changes these new tests and the task has a verify command, the task is sent back, and you can lift that rule. If the tests could not be written, work starts as usual and the result says so. See [docs/tasks.md](docs/tasks.md) (Chinese).
- **Scheduled tasks.** Each scheduled task has its own permission scope, never wider than its creator's. By default it pauses after 3 failures in a row. A task with a limited read scope needs bwrap, and does not run without it. See [docs/en/schedules.md](docs/en/schedules.md).
- **Start only when memory allows.** The service looks at free memory and pressure to decide whether to start a new task. Send `/why shop#3` to see the reason (`shop#3` is a task ID). See [docs/tasks.md](docs/tasks.md) (Chinese).
- **Structured decisions with agy.** With the `stream-json` transport, agy uses native structured output, so you can use it for listen-mode speaking decisions and independent acceptance when Claude is not installed. If it replies with prose only, nothing is posted; an older agy that rejects the option reports the reason and the round counts as not run. See [docs/config.md](docs/config.md) (Chinese).
- **Scoped members reading outside the project.** When a scoped member runs a command that reads a path outside the project, the path is hidden in the sandbox or blocked by the read-boundary guard, and the receipt gives a ready-to-copy `tasks.py member --do set` command to widen the member's read scope (use this rather than `tasks.py grant`; approval takes effect from the next round). Writes, explanations and paths already in scope are not affected. See [docs/en/members.md](docs/en/members.md).
- **Listen mode.** About every 40 seconds it pulls group messages with your Feishu identity, and handles them with the permissions of "not the owner". After it speaks, it cools down for 10 minutes. See [docs/boundary.md](docs/boundary.md) (Chinese).
- **Faster replies.** Direct messages to agy over ACP reuse a warm process (`reuse=1`), built-in guards run cached in-process (the guard chain drops from about 281ms to 6.9ms), the Feishu shared gateway serializes per stream and opens the card in one first-chunk update, and WeCom streams replies in fragments (re-pushing the full text if a stream expires). See [CHANGELOG.md](CHANGELOG.md).
- **Saving tokens.** A fixed prompt prefix, continuing sessions that have not expired, compacting before the cache expires, and cheaper models for cheap jobs. See [docs/cache.md](docs/cache.md) (Chinese).

- **Open control protocol.** `yonty-bot proto` exposes YCP v1 `bot.*` for external desktop/Web/IDE clients, attaching to a running instance or starting standalone; native `app` channel included. See [docs/en/proto.md](docs/en/proto.md).

## Cost and subscription

- Yonty Bot is free, under the MIT license.
- You need your own Claude subscription. No matter who @-mentions it, it uses the Claude account and quota that is signed in on this machine. When a member or task uses another agent such as agy or Devin, it uses the account and quota you signed in to for that agent on this machine.
- Anthropic currently counts `claude -p` against your subscription quota. Its wording is "For now", so the rule may change. See the [official note](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) (checked 2026-11-25).
- A background task stops at its estimated cost and hands back, and the coordinator can decide whether to continue. Chat has no such cap.
- If subscription quota is being used fast, or a plan has gone over its estimate, it sends you a private message. It only warns. It does not stop work.
- When any quota window reaches 95%, or a limit is hit, the service pauses Claude tasks automatically, tells you in a private chat, and resumes when the quota refreshes. Tasks running in the Claude cloud cannot be paused. `tasks.quota_pause` sets this line, and 0 turns it off.
- The optional decision API is off by default. The default `rules` backend decides locally, with no network traffic and no cost. Instances upgraded from older versions that never set a backend keep using jev (an external paid API) only if its key file is already in place. ZCode tasks use your own configuration.

## Security boundaries

<p align="center">
<img src="docs/assets/diagrams/boundary.en.webp" alt="What is blocked and what isn't (6.x diagram): who is asking; hooks block in-process and fail-closed (posting as you, private folders, code-host tokens, config edits, git hooks; quote-splitting, xargs, symlink escape and corrupt config fail closed; non-bot/ pushes, merges, releases, secrets and running claude on devices); approval holds for teammates' tasks and key actions; what is not enforced; shared multi-engine guards and sandbox writes and reads." width="640">
</p>

### Who can make it do what

- Identity comes only from the sender ID that Feishu or WeCom provides. The bot has no allow-list of senders. Who can reach it depends on the app's availability scope and on whether it was added to a group.
- Teammates can ask without your approval. A session that a teammate triggers can read code and run commands on this machine, limited by the permission mode (`auto` by default) and by hooks.
- Sessions and tasks that teammates trigger can push only `bot/` branches, and `gh` can only open drafts, view, file issues and comment. For sessions you trigger, `git` commands cannot force-push or delete main/master, and a normal push is allowed on any branch. "Do not merge, do not push to the main branch" is only a prompt rule for your tasks, so **turn on branch protection for the main branch**.
- Before a local session pushes, a hook checks the new commits for secrets and blocks the push on a match. It checks your sessions too. It recognizes only fixed token formats, private keys, key files and hard-coded long secrets, so it misses some. If the scan itself fails, the push goes through. Tasks that run in the Claude cloud do not pass this hook.
- Hooks block these by default: sending, editing or recalling Feishu messages as you, and sending WeCom messages and email as you. Setting `identity.owner` to `user` lifts the Feishu one.
- Reading private paths outside your private chat is blocked by hooks and a deny list. You configure what counts as private.

> [!WARNING]
> If you do not want sessions that teammates trigger to read Feishu chat history with your identity, change `identity.others` to `bot`. With the default setting they can, and only the rules file keeps them from passing it on.

### What is blocked and what is not

- Hooks block by command text. They stop the direct way, but not workarounds such as writing a script and running it, or `python -c`.
- Default chats and ordinary tasks run outside a sandbox, as the same system user as you. Scheduled tasks with a permission scope, and ZCode tasks, run in a sandbox. The sandbox does not isolate the network.
- A Claude session that can run commands can read the login credentials on this machine, and that includes the sandbox of a scheduled task. Use a machine you trust.

### Where content goes

- Session content, code it has read, earlier messages and listen-mode messages are sent by `claude` to Anthropic. A Feishu group gets up to 20 messages from the last 2 hours by default, and a private chat gets 24 hours. WeCom has no earlier messages.
- It checks for updates once a day, which reaches the official npm registry, GitHub and the source repository.
- The optional decision API (called `decide` in the config) is off by default. As soon as `decide.enabled` is changed to `true`, the template has `points.ambient` set to `shadow`, and listen-mode decisions start running. The default `rules` backend decides locally and sends nothing out. `shadow` means the result is only recorded and has no effect; if you switch to an external backend, the content is still sent.

<details>
<summary><b>What the decision API sends, where it goes, and how to turn it off</b></summary>

- **`points.ambient` (listen mode):** The names of the bot and the owner. For each message: the time (hour and minute), sender name, user ID and text, at most 400 characters per message. The first 3,000 characters of the listen section in the rules file. At most 20,000 characters per batch.
- **`points.task` (task dispatch; not in the template, add it yourself):** The task title and the full task brief, at most 20,000 characters. Sent only by the `jev` backend, and only for development jobs where the service picks the model. For a task a teammate gave, it is sent before you approve.

- Secrets in message text and task briefs are replaced by pattern. Phone numbers, email addresses and IPs are sent as they are.
- The default `rules` backend decides locally only. `jev` sends to an external API, and `openai` sends to the address you set. With `haiku`, listen-mode content is sent to Anthropic by the local `claude`.
- To turn it off: set `decide.enabled` to `false`, or set the matching `points.*` to `off`, then restart the service.

</details>

### Sign-in and terms

Yonty Bot is an independent project and has no link to Anthropic. It is a connector that drives the official command-line tool on your machine. For the Claude part, it runs the `claude` command that you installed and signed in to on this machine. The Yonty Bot service does not extract or forward Claude login tokens.

You read and follow the terms of the services you use, for example [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance) and the [Anthropic consumer terms](https://www.anthropic.com/legal/consumer-terms).

Details are in [docs/boundary.md](docs/boundary.md) (Chinese). Config, chat state and task data live in the instance folder, not in this repo.

## Current limits

- Claude Code is the main line. Antigravity (agy), Devin and Pi can act as the agent of a member or task; see [docs/config.md](docs/config.md) (Chinese). ZCode is off by default, and you have to supply the launcher. Codex is not implemented yet.
- Devin cloud sessions (optional) count against the plan quota and do not pass the local hooks. The free cloud mode is not available to sessions that the service starts, because Devin does not allow it.
- A task with no verify command is not re-checked by the service. A read-only role that made no commit also gets no verification run.
- Data from real projects on fixed-lead records and on writing acceptance tests first is still being collected.
- The Mac is not tested in practice. The alert when the service dies and the `/upgrade` command rely on systemd, which a Mac does not have.
- There is no web console.
- Service-composed messages are Chinese by default. With `language: en`, the interface text and receipts already moved into `app/i18n.py` are in English; text not yet migrated remains Chinese. Text written by the model follows the model.
- The docs are mostly in Chinese; English versions under `docs/en/` now cover quickstart, setup, usage, troubleshooting, members, schedules, wecom, feishu-menu, architecture, tasks, boundary, faq, comparison and proto.

## Comparison

Yonty Bot is opinionated about one path: chat request to verified draft pull request. The table summarizes what each project's README said on 2026-11-25; a feature missing from a README does not mean the project lacks it. Details and caveats are in [docs/en/comparison.md](docs/en/comparison.md).

| Project | Chat surfaces | Coding agents | Verify gate (service re-runs your command) | One job -> one draft PR on its own branch | Owner approval for teammate changes | Self-hosted / license |
|---|---|---|---|---|---|---|
| **Yonty Bot** | Feishu/Lark, WeCom | Claude Code, agy, Devin, Pi, ZCode | **Yes, fail-closed, with rework and escalation** | **Yes, per version** | **Yes, with permission scope and expiry** | MIT |
| cc-connect | Multiple (README) | Multiple (README) | Not described | Not described | Not described | Self-hosted |
| lark-coding-agent-bridge | Feishu/Lark | Claude Code | Not described | Not described | Per-call approval via wardendeck | Self-hosted |
| wardendeck | Not a chat bridge | Tool-use guard/audit | n/a | n/a | Per-call approval and audit | Self-hosted |
| emdash | Desktop workbench | Multiple (README) | Not described | Not described | Not described | Desktop app |
| orcha / cc-lark | Feishu/Lark | Multi-agent / Claude | Not described | Not described | Not described | Self-hosted |

What is different in Yonty Bot:

- The **project lead** is a standing member with a dossier, and each version has one owner and one draft pull request. Sessions can rotate; the dossier stays.
- The **service, not the model**, re-runs the verify command, sends failures back to the same worker, and records PASS or BLOCKED in the result.
- A **teammate's** code change waits for the owner's approval and runs with teammate rights even after approval; identity comes from the IM sender ID, never from a claim in the message.
- The same **in-process, fail-closed guard chain** and sandbox boundary apply across all supported engines.

## Docs

Start with the [documentation index](docs/README.md). English user docs live under `docs/en/`; the full reference set is mostly Chinese and marked below.

- 30-second demo and first install: [docs/en/quickstart.md](docs/en/quickstart.md), [docs/setup.md](docs/setup.md), [docs/guide.md](docs/guide.md)
- How the layers, team and routing fit together: [docs/en/architecture.md](docs/en/architecture.md)
- Background tasks, IDs, approvals and the verify re-run: [docs/en/tasks.md](docs/en/tasks.md)
- Identity, private content, hooks and sandbox boundaries: [docs/en/boundary.md](docs/en/boundary.md)
- Scheduled tasks and permission scopes: [docs/en/schedules.md](docs/en/schedules.md)
- Daily use and the command table: [docs/en/usage.md](docs/en/usage.md)
- Feishu console and WeCom: [docs/en/setup.md](docs/en/setup.md), [docs/en/wecom.md](docs/en/wecom.md), [docs/en/feishu-menu.md](docs/en/feishu-menu.md)
- Members, lines and triggers: [docs/en/members.md](docs/en/members.md)
- FAQ: [docs/en/faq.md](docs/en/faq.md) (Chinese: [docs/faq.md](docs/faq.md))
- Comparison notes: [docs/en/comparison.md](docs/en/comparison.md) (Chinese: [docs/comparison.md](docs/comparison.md))
- Every setting: [docs/config.md](docs/config.md) (Chinese)
- Caching and tokens: [docs/cache.md](docs/cache.md) (Chinese)
- Troubleshooting by symptom: [docs/en/troubleshooting.md](docs/en/troubleshooting.md)
- Open control protocol: [docs/en/proto.md](docs/en/proto.md) (Chinese: [docs/proto.md](docs/proto.md))

For contributing, see [CONTRIBUTING.md](CONTRIBUTING.md). For security problems, see [SECURITY.md](SECURITY.md). For changes between versions, see [CHANGELOG.md](CHANGELOG.md). License: [MIT](LICENSE). The hero image and diagrams in this README are AI-generated and are not covered by the MIT license; see [docs/assets/README.md](docs/assets/README.md#来源与许可).
