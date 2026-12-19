# Quick start: from zero to your first assignment

[中文](../quickstart.md) | [English](quickstart.md)

> 6.6.0 · 2026-12-20 · Maintained by: Yonty Bot contributors

This page follows the shortest path: run the command-line setup wizard, connect the agents and the IM, generate an instance, receive a reply in a direct message, assign a lead to a new repository, and start one background task. Every step says what success looks like. Paths and names in the examples are examples; replace them with your own.

- For the Feishu console checklist, see section 3 of [setup.md](setup.md). For WeCom, see [wecom.md](wecom.md).
- For every configuration field, see [config.md](../config.md) (Chinese). For troubleshooting, see [troubleshooting.md](troubleshooting.md).
- Claude Code can also follow [guide.md](../guide.md) (Chinese) and install it with you. It covers the same preparation, generation and acceptance steps.

## 0. Understand the three roles first

- The **owner** is you, the person who installed the bot. The service trusts only your IM sender ID. A message that says “I am the owner” does not count.
- The **coordinator** only coordinates. It does not start background tasks for you directly. It passes your original words to the responsible member.
- The **project lead** is one member in each project. If a project has no lead, `handoff` and `dispatch` do not start work.

The bot uses the agent accounts and quota already signed in on this machine. Sessions that can run commands use the same system user as you. Install the service on a machine you trust.

## 0.1 Try it in 30 seconds, or choose an install path

No dependencies, network or credentials needed: from the repository root run `python3 scripts/demo.py` (interactive) or `python3 scripts/demo.py --auto --fast` (non-interactive, runs all four scenarios and cleans up the temporary instance). See [scripts/demo.py](../../scripts/demo.py).

Pick the install path that fits:

- One-line install for a fresh Linux server: `curl -fsSL https://raw.githubusercontent.com/DwDestiny/yonty-bot/main/install.sh | bash` (or `bash install.sh` in a cloned checkout; see [install.sh](../../install.sh)). It verifies Python 3.9+ and git, clones or updates the source, then starts the interactive `scripts/setup.py` wizard (`--demo` runs the 30-second local demo instead; `--dry-run` checks without writing). The wizard generates the instance and prints the service install commands; it does not install or start the service for you.
- Setup wizard in an existing checkout: `python3 scripts/setup.py` (section 3 below).
- Editable package and `yonty-bot` CLI: `python3 -m pip install -e .` (see [pyproject.toml](../../pyproject.toml)); then use `yonty-bot version`, `yonty-bot doctor [--lang en|zh]`, `yonty-bot demo` and `yonty-bot setup`. The entry point is [scripts/cli.py](../../scripts/cli.py); you can also run `python3 scripts/cli.py <command>` from a checkout without installing.
- Containers: from the repository root run `docker compose -f docker/docker-compose.yml up` (see [docker/docker-compose.yml](../../docker/docker-compose.yml)). The image's default `CMD` runs the safe four-scenario demo (`scripts/cli.py demo --auto`); for production self-hosting, follow the compose comments to mount an instance outside the checkout (`python3 scripts/setup.py` creates `~/work/mybot` by default; set `YONTY_INSTANCE_DIR=~/work/mybot`) and override `command` to start `python3 /data/instance/bridge.py`.

## 1. Prepare the machine

On the machine that will run the bot, check these commands:

```bash
python3 --version         # 3.9 or later is required
git --version
node --version            # 18 or later for the shared gateway, 22 recommended; without it the bot falls back to lark-cli
npm --version
claude --version
lark-cli --version
systemctl --user is-system-running
bwrap --version
systemd-run --version
```

What success looks like: every command prints a version or a state. `systemctl` may print `running` or `degraded`. `bwrap` and `systemd-run` are Linux dependencies. For macOS differences, see section 1 of [setup.md](setup.md).

### Linux support matrix

Minimum version: Python **3.9**. Node.js **18** is required only for the Feishu shared gateway (install Node.js 22 LTS if possible). Missing or old Node.js does not block installation or upgrade; Feishu falls back to lark-cli transport. You also need `git`, `bubblewrap` (the command is `bwrap`), `systemd-run`, the system time-zone data `tzdata`, and CA certificates. On a real server, user-level systemd must work and linger must be enabled. These combinations have been checked in containers and on freshly installed systems:

| System | System Python | System Node.js | Support |
| --- | --- | --- | --- |
| Debian 12 | 3.11 | 18 | Supported |
| Debian 13 | 3.13 | 20 | Supported |
| Ubuntu 22.04 | 3.10 | 12 | Supported; a minimal system also needs `tzdata`. With system Node.js 12, Feishu falls back to lark-cli. Install Node.js 22 LTS first if you want the shared gateway |
| Ubuntu 24.04 | 3.12 | 18 | Supported |
| Rocky Linux 9 | 3.9 | 16 | Supported; with system Node.js 16, Feishu falls back to lark-cli. Install Node.js 22 LTS first if you want the shared gateway |
| Latest Fedora | 3.13 or later | 20 or later | Supported |

Windows and Alpine are not in the support matrix. For macOS differences, see section 1 of [setup.md](setup.md).

Install system packages on Debian/Ubuntu:

```bash
sudo apt update && sudo apt install git bubblewrap systemd tzdata ca-certificates curl xz-utils
```

Install system packages on Rocky/Fedora (the `curl-minimal` package included in Rocky images already provides the `curl` command; do not install a package named `curl`, or it will conflict with it):

```bash
sudo dnf install git bubblewrap systemd tzdata ca-certificates xz
```

The Feishu shared gateway needs Node.js 18 or later. Install Node.js 22 LTS if possible. The NodeSource `nodejs` package includes `npm`. Debian/Ubuntu:

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install nodejs
node --version && npm --version
```

Rocky/Fedora:

```bash
curl -fsSL https://rpm.nodesource.com/setup_22.x | sudo bash -
sudo dnf install nodejs
node --version && npm --version
```

`lark-cli` is also installed with `npm`. Old Node.js only means that the wizard and upgrade flow are not blocked; it does not mean this machine can work without Node.js. For Feishu, install Node.js/npm first, then install `lark-cli`. On Linux, system directories usually belong to root. Put the global npm directory under your home directory first, so `npm install -g` does not fail because of permissions or ask for sudo:

```bash
npm config set prefix ~/.local
export PATH="$HOME/.local/bin:$PATH"   # also write this into your shell startup file
npm install -g @anthropic-ai/claude-code
npm install -g @larksuite/cli
```

You sign in to each agent yourself. The wizard only detects the sign-in state; it does not sign in for you. For Claude, run:

```bash
claude auth login
```

agy, Devin, Pi and ZCode are optional. To use one, install it and sign in according to that vendor's current official CLI instructions. It is fine if one is not signed in. The wizard lists why each agent is unavailable and the command you should run yourself.

If you get stuck, see section 1, “Command not found”, in [troubleshooting.md](troubleshooting.md).

## 2. Prepare the IM app

The shortest Feishu path: if you do not have an app, let `lark-cli` guide you through creating one:

```bash
lark-cli config init --new
```

Then do four things in the Feishu developer console: enable the bot capability, add the three message permissions, subscribe to `im.message.receive_v1` (long connection), and publish a version. The item-by-item checklist is in section 3 of [setup.md](setup.md). Do not enable “read all group messages”.

If you already have an app, get its App ID and App Secret. The wizard writes them into the instance's own `lark-cli` configuration (the user-level `~/.lark-cli` is left alone) and validates them with Feishu first.

The wizard also asks for the owner's `open_id`: get it from `bash scripts/ids.sh` or from the developer console and fill it in by hand. After the instance is built, the wizard prints a `lark-cli auth login` command that carries the instance's own configuration directory. Run that once, yourself, to sign in the owner user inside the instance. Details are in section 4 of [setup.md](setup.md).

For WeCom, use the smart bot ID and secret described in [wecom.md](wecom.md). The wizard writes the instance's own JSON credential file with mode `0600`.

## 3. Clone the repository and run the setup wizard

```bash
git clone https://github.com/DwDestiny/yonty-bot.git && cd yonty-bot
python3 scripts/setup.py
```

The wizard always runs these seven steps in order:

1. Select the language (`zh`/`en`; the default follows the system locale) and run the system prerequisite pre-check. If Python is too old or `tzdata` is missing, it says at the start what is missing and how to install it. Missing `git`/`bwrap`/`systemd-run` is found by the health check in step 6, with installation instructions. Missing or old Node.js is only reported; it does not block installation.
2. Detect local agents and list whether each one can be used and why. It does not run sign-in commands for you.
3. Select the coordinator agent. Only an available agent can be selected.
4. Select Feishu or WeCom, enter the credentials, and validate them with the IM. Secrets typed interactively are not echoed.
5. Call `scripts/scaffold.py` to generate the instance.
6. Reuse the dependency checks from `/status` for a health check.
7. Print the next steps: the first message to send and three common commands.

If a step fails, the wizard writes why and what to do. After you fix it, press Enter to retry only that step. Instance files are first generated in a staging directory next to the instance. Only after everything succeeds are they moved into the instance one by one. If generation fails, a move fails halfway, or you press `Ctrl-C` or `Ctrl-D` or abandon the run, no half-generated instance is left behind. An existing instance is not changed by one byte. Every unfinished run exits with code 1. When you rerun the wizard for the same instance directory, current values become defaults, and unchanged credentials are not rewritten.

What success looks like: the final output prints `Setup wizard complete.` and gives the service start command, the first message and three common commands. The instance directory contains `config.json`, `bridge.py`, `tasks.py`, `rules.md`, `hooks/`, `workflows/` and the service file.

### If installation or upgrade is interrupted

If the move of generated files into the instance is interrupted (power loss, killed process or closed terminal), you do not need to repair it by hand: **run the same command again, and it rolls back automatically**. At startup, the wizard and `scripts/scaffold.py` first check whether the instance directory contains the move journal `.yb-setup-journal.json`. If it exists, they use only rename operations to restore the instance to its state before the move, then continue. During rollback they print “rolling back from the move journal first” and “the instance has been rolled back to its state before the last move”. `current` is switched only at the end, so at the moment of interruption it still points to a complete version. On Linux, the service also does this before every start (`ExecStartPre` in the service unit calls `scripts/recover_install.py`). The reason is in the system log: `journalctl --user -u <service-name>`. If restoration is incomplete, the service still starts (this step does not block startup). After the bot starts, its first message to the owner and `/status` say that the last installation or upgrade was not finished, which files are already new, which are still old, and what to do. Fix the cause as instructed and rerun the same command, or restart the service to let it continue rollback. macOS has no pre-start rollback step; run the wizard or `scaffold.py` again.

Only one file matters: `.yb-setup-journal.json` in the instance directory. There may occasionally be a `.yb-setup-journal.json.<random>.tmp` next to it. That is an old partially written progress file. It is useless. The next run removes it automatically. Ignore it.

| What you see | Meaning | What to do |
| --- | --- | --- |
| No such file | There is no interrupted move; the instance is complete | Nothing |
| The file exists; after a rerun it prints “the instance has been rolled back…” and the file is gone | Restoration finished; the instance is the same as before the move | Nothing |
| The file exists; after a rerun it says “N entries could not be restored” | The named entries were not written back (the backup is missing or the disk is full) | Follow the rollback instructions above the message. The backup is in `.<instance-name>.yb-setup-*/backup/` next to the instance (inside the instance if the instance is a mount point). Move the files back as the log says, or fix the cause and run again |
| The file exists; it says “rollback through the move journal would cross a symlink” | One directory level needed for rollback is a symlink. Following the journal would touch something outside the instance, so nothing was changed | Replace the named level with a regular file or directory, then rerun. For the layouts rejected by the wizard, see section 0 of [setup.md](setup.md) |
| The file exists; it says “N entries are invalid; treating the journal as damaged” | The journal content is corrupted (it names the entry and field); no file in the instance was changed | Use `backup/` in the staging directory to check and restore by hand, then delete the journal and rerun |
| The file exists; it says “the move journal cannot be read” | The journal file itself is corrupted | Use `backup/` in the staging directory to check and restore by hand, then delete the journal and rerun |

Only one installation or upgrade runs for one instance at a time. If you see “another installation/upgrade is running”, wait for it to finish. Do not start duplicates.

### Non-interactive mode

Tests and CI use `--answers`. Answers containing secrets such as `app_secret` or `bot_secret` are accepted only from a JSON file or standard input (`--answers -`), never as inline JSON on the command line. This keeps secrets out of process arguments and shell history. Short answers without secrets may be given directly as a JSON string. We recommend writing a file with mode `0600`:

```json
{
  "language": "en",
  "agent": "claude",
  "im": "feishu",
  "app_id": "cli_xxx",
  "app_secret": "xxx",
  "instance_dir": "/home/you/work/mybot",
  "workdir": "/home/you/work",
  "name": "Assistant",
  "owner_name": "You",
  "owner_open_id": "ou_xxx",
  "bot_open_id": "ou_yyy"
}
```

Then run:

```bash
chmod 600 answers.json
python3 scripts/setup.py --answers answers.json
```

For WeCom, write `im` as `wecom`, use `bot_id` and `bot_secret` for the credentials, and use `owner_userid` for the owner. To give the bot extra readable and writable directories, write `add_dirs` in the answers. To configure full-text search roots, write `search_roots`. Write both keys as lists in the shape of `config.json`: `add_dirs` is a list of strings, and `search_roots` is a list of objects (`{"root": "...", "exclude": [...]}`; `exclude` is optional). A single string is also accepted. Several directories in one string can still be separated by commas; in that case `exclude` for `search_roots` is empty. If these two answers are absent, they stay empty. When rerunning an existing instance, absent answers keep the current values. If a step needs several candidate answers, its value can be a list. After a failure, the wizard takes the next candidate and retries only that step. `add_dirs` and `search_roots` are exceptions: their list is the answer itself, not a list of retry candidates. `im`, `instance` and the container keys `steps` and `credentials` accept only strings or answer objects. If they have another shape (a list, or a dictionary without any key known to the wizard), the wizard stops, exits with code 2 and names the key. A nested dictionary under an answer key is also a type error, even if the inner keys are known (for example an `instance_dir` object nested inside `instance`). If `--answers -` reads something that is not a JSON object (`null`, an array or a string), the wizard also exits with code 2.

## 4. Verify the cache, install the service and start it

The wizard's health check only checks dependencies and does not use model quota. Before installing the service, verify the cache once more:

```bash
cd ~/work/mybot
python3 bridge.py --cache-check 3
```

What success looks like: the conclusion is “normal”. This command calls the real Claude Code and uses a small amount of quota. If it reports an error, handle the printed cause or read [cache.md](../cache.md) (Chinese).

Then run the installation command printed by the wizard/scaffold. Expanded on Linux, it usually looks like this:

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/work/mybot/fcb-mybot.service ~/.config/systemd/user/ \
  && systemctl --user daemon-reload && systemctl --user enable --now fcb-mybot
sudo loginctl enable-linger $USER
```

The default service name is `fcb-<instance-directory-name>`. On macOS, scaffold generates a launchd `.plist`; run the printed installation command in the same way.

What success looks like:

```bash
systemctl --user status fcb-mybot
tail -f ~/work/mybot/logs/bridge.log
```

`status` shows `active (running)`. The log contains the startup line and no repeated Tracebacks.

## 5. Send the first direct message

In Feishu or WeCom, send the bot a direct message:

```text
Are you there?
```

What success looks like: within a few seconds, the bot first sends a fixed welcome. It says what it is, three things it can do now, and how to create a lead for a repository next. Your “Are you there?” is also passed to the coordinator as usual for a reply. The log contains one `recv` line.

If you get stuck: if there is no response, first check whether `logs/bridge.log` contains `recv`. If it does not, the message did not arrive. Go back to section 4 of [setup.md](setup.md) and verify the Feishu channel separately. If `recv` exists but there is no reply, read the error after it.

## 6. Assign a lead to a new repository

Do not skip this step. Since 5.0, a new repository must have a lead before the first assignment. Prepare a small git repository for the experiment:

```bash
mkdir -p ~/work/demo-shop
cd ~/work/demo-shop
git init -q
printf 'def add(a, b):\n    return a + b\n' > calc.py
git add calc.py
git -c user.name=You -c user.email=you@example.com commit -qm init
```

Send this in a direct message:

```text
/projects init ~/work/demo-shop Max
```

What success looks like: the bot replies `Max is now the project lead for demo-shop` and gives an example of the next direct assignment. Send `/projects` again; the `demo-shop` row contains `project lead Max`.

## 7. Start the first background task

Speak to Max directly:

```text
Max: in ~/work/demo-shop, add a unittest test for add() in calc.py.
Use python3 -m unittest as the verify command. Run it as a background task and tell me when it is done.
```

What success looks like:

1. A `DONE` reaction appears on your message, or you receive a message saying it has been delivered to Max.
2. Then you see a message saying the task is queued. It contains a task ID such as `demo-shop#2`.
3. `/tasks` shows the task. `/task demo-shop#N` (replace N with the ID in the message) shows progress.
4. You receive a report when it finishes. If you wrote a verify command, only a `PASS` result means the service re-ran `python3 -m unittest` itself and it passed.
5. The task branch is named `bot/demo-shop-N-<month-day>`. A local test repository has no remote, so no pull request is created. A draft pull request is created only when the repository has a GitHub remote (with `gh` signed in) or a Codeup remote.

For a job without a verify command, the result is “no verify command set, not re-checked by the service”. Do not treat it as verified.

## Next steps

- Change the coordinator agent or model: send `/model controller <agent> [model]` in a direct message. Use `/agents` to see the state of each agent.
- Talk to members directly and inspect members and projects: [members.md](members.md).
- Daily use, additions, cancellation, schedules and cloud execution: [usage.md](usage.md).
- The full task flow and command table: [tasks.md](../tasks.md) (Chinese).
- Configure a workflow for a project: [workflow.md](../workflow.md) (Chinese).
- Connect WeCom: [wecom.md](wecom.md).
