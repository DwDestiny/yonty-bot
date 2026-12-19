# Installation: setup wizard, where to run, Feishu app and background service

[中文](../setup.md) | [English](setup.md)

> 6.4.0 · 2026-12-19 · Maintained by: Yonty Bot contributors

## 0. Run the command-line setup wizard first

A new instance starts with this command:

```bash
python3 scripts/setup.py
```

The wizard selects the language, detects agents, selects the coordinator, validates the Feishu or WeCom credentials, calls `scripts/scaffold.py` to generate the instance, checks runtime dependencies, and prints the first message to send plus three common commands. Secrets typed interactively are not echoed. The WeCom credential file has mode `0600`. The wizard only detects agent sign-in state; it does not run any sign-in command for you. If a step fails, it writes the cause and the fix. After you fix it, only that step is retried.

For tests, CI or unattended installation, use `python3 scripts/setup.py --answers <json-file>`. Answers containing secrets are accepted only from a file or standard input, never as inline JSON on the command line. For answer keys and examples, see section 3 of [quickstart.md](quickstart.md). The sections below explain the preparation behind the wizard and the basis for troubleshooting. When the wizard reports a Feishu, dependency or generation error, return to the matching section.

### Layouts the wizard rejects, and what it does not protect against

The wizard protects against two things: accidents in the owner's own instance layout, and data loss when a move into the instance crashes halfway. When you rerun the wizard to upgrade an existing instance, the following layouts stop it before it touches any file. It lists each file, the blocking directory level and the link target. The instance is not changed by one byte. Fix the layout and rerun the same command.

- **Symlinks:** except for links created by scaffold itself (`current`, and code or hooks that point to `current/…`) and the exceptions listed under “not checked” below, any symlink in the instance is rejected. This includes `config.json`, the rules file (`rules.md`), files and subdirectories under `prompts/`, `actions/` and `roles/`, entries under `logs/` and `inbox/`, credential files, the four files under `state/` that the wizard reads and writes (`projects.json`, `runtime.json`, `cross_im_confirmed` and `agents-models.json`), and links inside each release under `releases/`. It also counts if `current` itself or a hook link points somewhere else.
- **Extra entries in `releases/`:** a name that is not a scaffold release name (`<number>-<commit>`; an unfinished temporary one is `.<number>-<commit>.<pid>`), or something that looks like a release name but is not a directory, such as `.0009-attacker` or `notes.txt`.
- **Hard-linked credentials:** another name points to the same credential file. If the wizard changed its mode to `0600`, the copy outside the instance would change too.
- **A parent directory of a credential path is a symlink:** writing through it would land outside the instance. For credentials inside the instance, every level is checked from the instance root. For a custom absolute path outside the instance, every level is checked from `/`.
- **A credential path contains `..` or `.`:** the credential path must be absolute, and no segment may be `..` or `.` inside or outside the instance, for example `missing/../credlink/wecom-credentials.json`. The wizard checks the written path level by level. With `..`, the checked path and the written path are not the same. Change `config.json` to a path that points to the same place without `..` or `.`, then rerun.

**Not checked:** symlinks in places the wizard neither copies nor writes do not block installation and are left as they are: entries under `state/` other than the four files and credentials above, and entries inside `_tmp/`, `node_modules/` and `chat-ws/` (if one of these directories itself is a symlink, it is still rejected).

If the move is interrupted (power loss, killed process or closed terminal), you do not need to repair it by hand: **run the same command again, and it rolls back automatically**. For the messages printed during rollback, see “If installation or upgrade is interrupted” in [quickstart.md](quickstart.md). Before rollback or deletion, every path in the move journal is checked level by level from the instance root. If any level is a symlink, nothing is changed, the journal is kept, and the blocking level is reported. No file or directory outside the instance is deleted or changed. Replace that level with a regular file or directory and rerun.

**Not protected:** the same system user changes the instance directory while the wizard is running. For example, they replace a level with a symlink after the check, put something into `releases/`, or rewrite the move journal. The wizard checks the layout before work starts and again before it writes; it does not lock the directory until the end. In section 1.1 of [boundary.md](../boundary.md) (Chinese), this is “the same system user changes the instance directory directly”. To protect against it, use a different system user. Also, `scripts/scaffold.py` itself does not yet check every level when it writes files into the instance (that work is tracked separately). The wizard path is safe because it first generates into a staging directory, checks it and then moves it in. Running `scripts/scaffold.py` directly (as `/upgrade` inside the bot does) does not use that check. If the instance has one of the layouts above, do not upgrade yet. Fix it first.

## 1. Where to run it

| | Server (Linux VPS) | Local machine (Mac laptop) |
|---|---|---|
| Online | Always on. Runs as a systemd user service; after `loginctl enable-linger`, it runs even when you are not logged in | Cannot receive messages while the lid is closed or the machine is asleep; messages older than 10 minutes after wake-up are skipped |
| What it can read | Code repositories and knowledge bases on the server | All files on the local machine. The private surface is larger, so fill in `private.paths` more completely |
| Service | scaffold generates `fcb-<directory-name>.service` | scaffold generates launchd `com.fcb-<directory-name>.plist` |
| Linux dependencies | `systemd-run`, `bwrap` | Not present, and not in the dependency list |
| Feature differences | All features available | `/upgrade` depends on `systemd-run` and is unavailable on macOS. Scheduled tasks with a read scope need `bwrap` and cannot run on macOS |

A server is recommended. A local machine is suitable for a first try. Supported Linux systems are Debian 12/13, Ubuntu 22.04/24.04, Rocky Linux 9 and the latest Fedora (CI really installs, upgrades and starts the service in these six official container images); Windows and Alpine are not supported. For the Python, bundled Node.js and system-package matrix for each distribution, see section 1 of [quickstart.md](quickstart.md).

Terms: Yonty Bot is a connection tool that drives the official CLIs installed on this machine (Claude Code, lark-cli and wecom-cli). It does not extract or forward sign-in tokens. Users must follow the terms of the services they use. Anthropic's terms are at <https://www.anthropic.com/legal/consumer-terms> and <https://code.claude.com/docs/en/legal-and-compliance>.

> **Warning**: both setups use this machine's Claude sign-in state and quota for a long time. If you have a rule about which machines may use that sign-in state, check the rule first. If this machine does not comply, stop.

## 2. Feishu app: reuse or create

One bot service uses one Feishu custom app. For a second instance, create another app. Do not share one app between two instances.

To reuse an existing app, confirm two things:

1. You are still a developer of this app and can enter the developer console to change configuration and publish versions.
2. No other program uses this app to receive `im.message.receive_v1` (OpenClaw, Hermes or another bot service). Events for one app are pushed to only one receiver. The winner receives them, and the other side silently loses messages.

If you do not have one, create one. Let `lark-cli` guide you step by step:

```bash
lark-cli config init --new
```

Sign in after creating it. Every time you change permissions, events or the bot name in the developer console, publish a new version.

```bash
lark-cli auth login
```

This signs in to lark-cli's user-level configuration (used for creating the app and looking up IDs). The instance uses a configuration of its own: after the wizard builds the instance it prints the sign-in command for the instance, see section 4.

Before sending the bot to colleagues, narrow its availability scope in the developer console. The bot receives every direct message and every group message that @-mentions it. There is no sender allow-list.

## 3. Developer console checklist

Open your app in the [Feishu developer console](https://open.feishu.cn/app):

1. **Add app capability → Bot**: enable it.
2. **Permission management**: add these three permissions:
   - `im:message.p2p_msg:readonly`: receive direct messages.
   - `im:message.group_at_msg:readonly`: receive only group messages that @-mention the bot.
   - `im:message:send_as_bot`: send messages as the bot.
   > **Note**: do not enable `im:message.group_msg` (read all group messages). With it enabled, every group message is pushed to the bot. “No trigger without an @-mention” then depends only on code filtering, and many extra messages are received for no benefit.
3. **Events and callbacks → Event configuration**: select “long connection” as the subscription method and add the event `im.message.receive_v1`.
4. **Version management and release**: create a version and publish it. An enterprise-internal app usually takes effect directly. If administrator review is required, wait for approval.

`channels.feishu.cards` is on by default. To use card buttons and the bot custom menu, subscribe to two more events:

- `card.action.trigger`: if this is not subscribed, or the receiving process is not running, card content falls back to plain text and no buttons are sent.
- `application.bot.menu_v6`: without it, the service does not receive menu taps and menu items produce nothing.

For the item-by-item menu setup, see [feishu-menu.md](feishu-menu.md).

## 4. Verify the message channel

Before starting the service, verify the channel once separately. This separates “lark-cli cannot receive” from “the bot does not reply”.

```bash
lark-cli event consume im.message.receive_v1 --as bot
```

What success looks like: send one direct message to the bot in Feishu, and the terminal prints one line of JSON. If you do not see it, troubleshoot in the order below. If you do see it, press `Ctrl+C` to stop.

Check in this order:

| What to check | How |
|---|---|
| Sign-in state | Run `lark-cli auth login` again |
| App configuration | Bot capability enabled, three permissions added, subscription method is long connection, event is `im.message.receive_v1` |
| Publication state | After changing configuration, a version was created and published, and review has passed |
| Occupation | No other program is using the same app to receive events |
| Network | This machine can reach Feishu. If a proxy is used, `lark-cli` uses the same proxy |

### The instance's own lark-cli configuration

The setup wizard writes the Feishu app configuration into the instance directory (`<instance>/state/lark-cli/`, readable only by this user), and when the service starts `lark-cli` it points there with the `LARKSUITE_CLI_CONFIG_DIR` and `LARKSUITE_CLI_DATA_DIR` environment variables. The wizard does not read or write the user-level `~/.lark-cli`, and neither does the service: `lark-cli` on this machine can keep serving other programs as before.

- New instance: after the wizard builds the instance, if the instance does not yet have the owner's user sign-in, it says so once with a command that already carries the instance's two variables. Run it as printed:

  ```bash
  LARKSUITE_CLI_CONFIG_DIR=<instance>/state/lark-cli/config LARKSUITE_CLI_DATA_DIR=<instance>/state/lark-cli/data lark-cli auth login
  ```

- Existing instance (the app configuration lives in the user-level `~/.lark-cli` from before the upgrade): `/upgrade` leaves it alone. When the instance has no configuration of its own, the service starts `lark-cli` with nothing extra, so it keeps using the lark-cli default and nothing changes. To move it into the instance: run `python3 scripts/setup.py` again (answer with the existing instance directory and leave the app secret empty to reuse it); the wizard writes the app configuration into the instance and does not change a character of the user-level files. Then sign in the owner user inside the instance with the command above and restart the service. Once sending and receiving work, leave the user-level `~/.lark-cli` to the other programs; there is no need to delete it.

## 5. System dependencies

The dependency list is in `app/deps.json`. Missing dependencies are written to the log at startup, listed by `/status`, and `/upgrade` refuses to upgrade while any are missing.

### Required

| Dependency | When needed | Installation |
|---|---|---|
| Python 3.9 or later | Always | System package manager or python.org |
| `git` | Background tasks work on separate branches | Debian/Ubuntu: `sudo apt install git`; Rocky/Fedora: `sudo dnf install git`; macOS: `brew install git` |
| `claude` | Used by coordinator, member and task sessions | `npm install -g @anthropic-ai/claude-code`; run `claude` after installation to sign in |
| `lark-cli` | When the Feishu channel is enabled | `npm install -g @larksuite/cli`; sign in as in section 2 |
| `bwrap` | Linux; sandboxes and read scopes for scheduled tasks | Debian/Ubuntu: `sudo apt install bubblewrap`; Rocky/Fedora: `sudo dnf install bubblewrap` |
| `systemd-run` | Linux; background tasks and `/upgrade` | Included with systemd. If a container or minimal image does not have it, use a full system environment |

`node` and `npm` are not in the service dependency list, but `claude`, `lark-cli` and the WeCom gateway are installed or run through them. If you install all three, use Node 22 or newer. For Node.js 22/npm commands on each distribution, see the support matrix in [quickstart.md](quickstart.md).

### Optional

| Dependency | When needed |
|---|---|
| `gh` | Open a GitHub draft pull request after a task finishes, and review pull requests automatically |
| `agy` | Let members or tasks use Antigravity |
| `devin` | Use Devin members |
| `pi` | Use Pi members |
| `zcode` | Use ZCode members |

agy and Devin only need to be installed and signed in; no configuration is needed. The service discovers them automatically. After you inspect model lists with `/agents models` in a direct message and set a model with `/agents default <name> <model>`, they can be used. To pin a model or change other fields, see the configuration keys in [config.md](../config.md) (Chinese). Pi and ZCode do not support automatic discovery and must be configured. Use each vendor's current official CLI instructions for installation. Missing optional agents do not affect Claude members.

## 6. Checks after generating the instance

1. Fill each item in the “still missing” list printed by the wizard or scaffold. Then rerun `python3 scripts/setup.py` (the same instance directory keeps its current values), or rerun only `python3 scripts/scaffold.py <instance-directory>` as instructed.
2. Run `python3 bridge.py --cache-check 3` successfully before installing the service. It calls the real Claude Code and uses a small amount of quota.
3. Install the service file with the commands printed by scaffold. `loginctl enable-linger` on Linux needs sudo. If you do not have sudo, skip it and run `systemctl --user start <service-name>` manually after the machine restarts.
4. After startup, read `logs/bridge.log`. Handle missing dependencies and configuration problems listed by `/status` first.

For the shortest installation path, see [quickstart.md](quickstart.md). Call `scripts/scaffold.py` directly only when you troubleshoot by hand.
