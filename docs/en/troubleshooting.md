# Troubleshooting: what you see, why, and what to do

[中文](../troubleshooting.md) | [English](troubleshooting.md)

> 3.31.0 · 2026-12-03 · Maintained by: Yonty Bot contributors

This page is organized as “what you see → why → what to do”. It is based on an installation test run on 2026-11-25 in a clean sandbox without systemd or bwrap, and on the corresponding code. Not tested live: real Feishu and WeCom, a real Claude sign-in, a real systemd start, and macOS. Those parts are judgments from reading the code and are marked as such. For installation steps, see [guide.md](../guide.md) (Chinese).

## 1. Command not found

| What you see | Why | What to do |
|---|---|---|
| `lark-cli: command not found` | It is not installed. Older versions of the guide did not mention installation | `npm install -g @larksuite/cli` (requires Node ≥16), then `lark-cli auth login` |
| `claude: command not found`, or `--cache-check` reports “claude command not found” | It is not installed, or it was installed into a directory outside the service's PATH | `npm install -g @anthropic-ai/claude-code` (npm package 2.1.332 declares Node ≥22). After signing in, confirm it with `which claude` |
| It is installed, but the service still cannot find it | The service PATH was fixed when scaffold generated the instance. If the instance was generated first and the CLI was later installed into `~/.local/bin`, the PATH does not contain it | After installation, rerun `python3 scripts/scaffold.py <instance-directory>`, then restart the service (the same on Linux and macOS; the watchdog unit also carries this PATH) |
| `git: command not found` (bare Ubuntu) | The system does not have git | `sudo apt install git` on Debian/Ubuntu, or `sudo dnf install git` on Rocky/Fedora |
| An agent cannot be selected. The receipt says “not installed (agy not found in PATH)” or “installed but not signed in”, and the switch is refused | The program is not installed on this machine, or it is installed but not signed in. The service checks before switching. If it cannot be used, the switch does not happen and the old setting remains | Follow the receipt: if it is not installed, install it with the method in the receipt (each agent's installation method is registered in `app/deps.json`). If it is not signed in, run the sign-in command in a terminal (`devin auth login` for Devin). Then send `/agents refresh` to re-check, and send `/model` again |

After installing Node, check the version with `node --version`: the three packages differ, and `@wecom/cli` requires ≥18.

## 2. Wrong path

| What you see | Why | What to do |
|---|---|---|
| `cp: cannot stat '../app/config.example.json'` or `can't open file '../scripts/scaffold.py'` | Relative paths in old docs started from `docs/`, which did not match commands run in the instance directory or repository root | All commands now run from the repository root: `cp app/config.example.json <instance-directory>/config.json`, `bash scripts/ids.sh`, `python3 scripts/scaffold.py <instance-directory>`. Run `mkdir -p <instance-directory>` first |
| scaffold reports that the directory pointed to by workdir does not exist | For a new installation, `workdir` must exist first. An already installed instance only gets a warning | Run `mkdir -p` for that directory, or change `workdir` to an existing directory |
| scaffold reports that workdir cannot be the instance directory | Otherwise Claude would load the instance directory's `CLAUDE.md` | Use the directory that holds your code repositories |
| While installing the service: `ln: failed to create symbolic link ... ~/.config/systemd/user/`; the directory does not exist | A new user does not have this directory yet | Use the complete command printed by scaffold; it already contains `mkdir -p`. If typing by hand, first run `mkdir -p ~/.config/systemd/user` |
| `bash scripts/ids.sh` prints “label (unavailable)” | lark-cli is not installed or not signed in, or the app does not have the bot capability. If any item cannot be read, the script exits with code 1 | First read the reason on stderr: `lark-cli auth status`, sign in as the owner with `lark-cli auth login`, then rerun. Do not fill empty values into `config.json` |

## 3. WeCom is enabled but npm is not installed

- What you see: scaffold reports “WeCom is enabled, but npm was not found” and writes nothing (the instance is unchanged). An old version (3.15.1 in the test) raised `Traceback ... 'npm'` and left a half-generated instance missing `rules.md` and the service file.
- Why: the WeCom gateway installs the official SDK with `npm install`. Without Node, there is no npm.
- What to do: install Node 18+ and rerun. Or generate first with `--no-npm`, then run `npm install --omit=dev --no-audit --no-fund` in the instance directory. If `npm install` itself fails, the end of scaffold prints the repair command and lists it under “N items still missing”. For a half-generated instance left by an old version, install npm and rerun scaffold to complete it (the test verified this with WeCom turned off).

## The shared Feishu gateway is not enabled (`/status` and direct messages say lark-cli is in use)

- Symptom: after upgrading to 5.5, the log, `/status` or an owner direct message says “the shared gateway is not enabled … falling back to lark-cli”. Messages still work, but streaming cards and synchronous card replies are off.
- Fix the cause in the message:
  - No usable node: install Node 18 or later and restart the service.
  - Gateway files or dependencies incomplete: run `npm ci --omit=dev --no-audit --no-fund` in the instance's `channels/feishu_gateway` directory, then restart.
  - The main app has no usable credentials: common in old instances created before the setup.py wizard. lark-cli keeps the secret in its own key store, and the instance has no `state/feishu-credentials.json`. Run `python3 scripts/setup.py` in the source directory and re-enter the Feishu App Secret, or write this file yourself (`{"app_id": "cli_xxx", "app_secret": "..."}`, mode 600), then restart the service.
  - Downgraded after repeated immediate exits: read the gateway error in the log, fix it, and restart the service to try again.
- If you do not want the shared gateway: write `lark-cli` explicitly in `channels.feishu.transport`; the service stops reminding you.

## 4. The service did not start

| What you see | Why | What to do |
|---|---|---|
| `systemctl --user status fcb-<directory-name>` is not active | Read the log for the cause | `journalctl --user -u fcb-<directory-name> -n 50`, and `tail <instance-directory>/logs/bridge.log` |
| After exit, the log contains a Traceback such as `FileNotFoundError: 'lark-cli'` | The service PATH does not contain lark-cli (see section 1). In the test, without lark-cli bridge did not exit; the log filled with repeated Tracebacks | Install lark-cli, sign in, rerun scaffold and restart the service |
| It exits immediately after starting, and stderr contains `reason: signal` | systemd's stdin is /dev/null, and `event consume` treats it as an exit signal | The template already handles this. If the service file was generated by an old version, rerun scaffold |
| The service stops after you log out | linger is not enabled, so the user service stops at logout | `sudo loginctl enable-linger $USER` (requires sudo; ask the user to do it) |
| The watchdog does not report problems | The watchdog unit is generated but not enabled | See step 9 of the guide |
| The service is on macOS | launchd paths and PATH differ; macOS has not been tested live | Inspect `launchctl list | grep fcb`. PATH problems are the same as in section 1 |

## 5. The bot does not reply

Check in this order. Continue only after the previous item is fine.

1. Is the service running? See section 4.
2. Does the log contain `recv`? If not, the message did not arrive:
   - Is the event `im.message.receive_v1` subscribed, and is the app version published? Permissions, events and the bot name all require a new version after every change.
   - Is another program using the same Feishu app to receive events? Check `ps aux | grep -E "event consume|feishu_gateway/gateway.mjs"`. Events for one app are pushed to only one receiver; the other side silently loses messages.
   - In a group, did you @-mention the bot? By default it receives only messages that mention it.
   - Is the bot inside the app's availability scope?
   - Test separately with `lark-cli event consume ... --max-events 1` from section 4 of setup.md.
3. `recv` exists but there is no reply: run `python3 bridge.py --cache-check 1` to see whether claude starts and is signed in. On error it prints `cache check did not finish: <reason>` and exits with code 1.
4. The reply was treated as a teammate's: `owner_open_id` is wrong. Use `bash scripts/ids.sh` to read it again. Do not copy it by hand.
5. WeCom: one bot can have only one long connection. If another place takes over the connection, this side disconnects repeatedly. Stop the other side. `owner_userid` must use the value in the log's `recv` line, not the value from `wecom-cli identity whoami`.
6. Claude quota on the machine is exhausted: inspect it with `/status`. See section 5 of [tasks.md](../tasks.md) (Chinese) for quota.

## 6. Configuration file errors

- What you see: scaffold reports “cannot find …/config.json”, “it is empty”, “line N column M is not valid JSON”, “name is not set” or “owner_open_id is not set”. The current version names the file and the error, and writes nothing. The old version in the test (3.15.1) raised `Traceback` (FileNotFoundError or JSONDecodeError) in these cases and did not name the file.
- Why: `config.json` was not created, was copied to the wrong place, has a missing comma, or still contains placeholder values from the example.
- What to do: fill it in according to `app/config.example.json`. After editing, check syntax with `python3 -m json.tool <instance-directory>/config.json`. For fields, see [config.md](../config.md) (Chinese). The example directories are placeholders; replace them with your own. Extra directories and full-text search are empty by default. Placeholder names such as `小助理` and `张三` in the example are not blocked, so do not forget to replace them.
- If `workdir` points to a directory that does not exist: a new installation stops; `--cache-check` reports that the directory cannot be found.

## 7. No bwrap

- What you see: scheduled tasks with a read scope do not run and are handed back as failures without fallback (schedules.md). When running test cases such as `tests/test_sandbox.py`, `tests/test_outbox.py` and `tests/test_agents.py`, many fail with “this machine has no bwrap”.
- Why: read scopes are enforced by the bwrap sandbox.
- What to do: `sudo apt install bubblewrap` on Debian/Ubuntu, or `sudo dnf install bubblewrap` on Rocky/Fedora. macOS does not have bwrap.
- Since 3.30, when Linux has no bwrap, startup and `/status` report a missing dependency, and `/upgrade` stops before running tests. See section 11. Install bwrap before sending `/upgrade`.
- Also: in an environment without systemd and journalctl, 3 tests in `test_tasks` report errors (systemctl and journalctl cannot be found). That is not a code problem. Whether they pass on a machine with systemd has not been verified.

## 8. After a wrong persona, rules.md is empty

- What you see: the bot replies without boundaries, and all limits in the rules are gone (hooks still work); `rules.md` is 0 bytes. In old versions, if `persona` in `config.json` was set to a nonexistent value (for example `boss`), scaffold emptied `rules.md` before reporting the error. After changing it back to `work` and rerunning, it printed only “cannot read the previous rules template” and “complete”, and the file remained empty.
- Why: the old version wrote to disk before checking.
- What to do:
  1. Check with `wc -c <instance-directory>/rules.md`. Zero means empty.
  2. Change `persona` to `work` or `personal`, and `style` to one of `veteran`, `tsundere`, `warm` or `minimal`.
  3. Update to the current version and rerun `python3 scripts/scaffold.py <instance-directory>`: the current version checks before writing. If the rules file is empty (or contains only whitespace), it is restored from the template and the output says “the rules were empty and have been restored from the template”. If it has content, it is not rewritten.
  4. If the rules file is a symlink or read-only, the script does not write it and lists it. Replace it with a regular file, or run `chmod u+w` and try again.
  5. Manual recovery: `python3 scripts/scaffold.py <instance-directory> --rules` rewrites the whole file (it overwrites your manual changes; back them up first).
- After restoration, read `rules.md` and add your own changes back, such as the private list.

## 9. Cache check errors

When `python3 bridge.py --cache-check 3` fails, it prints `cache check did not finish: <reason>` and exits with code 1. There are four causes: claude is not installed or cannot be found (section 1); it did not return within 300 seconds (run claude once separately to see whether it is stuck at sign-in or the network); claude exits with a non-zero code; or the output is not JSON (check the claude version and the `base_cmd` parameter). If the conclusion is abnormal, read [cache.md](../cache.md) (Chinese).

## 10. External events do not arrive (webhook)

First confirm that the service is receiving: the log contains `webhook listening on <address> (<source-name>)`. If this line is absent, check whether `webhook.listen` is set and whether `webhook.sources` is empty. If `webhook listen failed` appears, the port is usually occupied; use another port.

Rejection reasons are not returned to the sender. They are recorded in the decision log:

```bash
grep 外部事件 <instance-directory>/state/decisions.jsonl | tail
```

| What the sender sees | Why | What to do |
|---|---|---|
| 404 | The path is not exactly `/hook/<source-name>` (one segment too many or too few); or the source is not configured; or the source is ignored because it lacks `secret`, or `kind` is not `hmac`, `github` or `x` | Check the address configured on the sender side and the name in `webhook.sources`; add `secret`, correct `kind`, and restart the service |
| 413 | The body exceeds `webhook.max_bytes` (default 256 KB) | Increase `max_bytes`, or ask the sender to push fewer fields. The limit of a reverse proxy or tunnel must also be increased |
| 429 | This source exceeded `rate_per_min` within one minute | Increase `rate_per_min` for this source; the sender usually retries |
| 401 | Signature verification failed. The decision log entry “external event rejected” says which kind: wrong signature, missing or excessive timestamp difference, missing delivery ID, only POST accepted, or no `crc_token` | Wrong signature: the secrets differ, or the signed body is not the same (parsing and serializing again changes it). For an `hmac` time difference, compare the clocks on both sides; the difference cannot exceed `window_s`. Missing delivery ID: `hmac` must carry `X-Yonty-Delivery`; `github` must carry `X-GitHub-Delivery` |
| 200 `duplicate` | This delivery ID was received before | Normal; the sender retried. In your own tests, use a different delivery ID every time |
| 200 `ok`, but the task does nothing | No watched-work entry matched: wrong source name, the `match` text is absent from the body, or that entry is stopped. The decision log records “no watched work for external event” | Ask the coordinator to run `tasks.py watch --do list`. A match is recorded as “external event handed to task” |

Use the `curl` command in section 3 of [webhook.md](../webhook.md) (Chinese) on this machine. It distinguishes a service problem from a proxy or tunnel problem.

## 11. Missing system dependencies

- What you see: after startup, a private message says “this machine is missing system dependencies, and related features will fail: …”; the first “needs your action” item in `/status` is “missing system dependencies: …”; `/upgrade` replies “new version x.y.z requires system dependencies that this machine does not have; not upgrading this time, current version unchanged: …”.
- Why: the service checks PATH for the commands in `app/deps.json`. `/upgrade` checks the new version's list. If the new version requires one more command, the old version keeps running but is not upgraded.
- What to do: install the commands shown after “install: …”. For the list, see section 5 of [setup.md](setup.md). If a command is installed into a later-added directory such as `~/.local/bin`, rerun `python3 scripts/scaffold.py <instance-directory>` to update the service PATH, then restart the service. When this item disappears from `/status`, send `/upgrade` again.

## 12. Classifying service errors by date and type

Service log `logs/bridge.log` (together with rotated `bridge.log.1`, `.2`, …) `ERROR`/`CRITICAL` lines and the Tracebacks after them no longer need to be read by hand:

- The owner sends `/status --errors` in a direct message, or runs `python3 tasks.py diag --errors [--days 7] [--detail number] [--versions]` on the service machine; the coordinator can also run the same command during the owner's direct-message turn. The default window is 7 days and the maximum is 60 days, counted by the timestamp on each log line.
- The first output line is the summary: the window in days, how many types and times of service error, how many versions and startups the window saw, and whether anything appeared after the latest startup (and how many types and times); if no startup record is found it says “Could not find the latest startup time.” The second line says the time viewed up to, how many lines were read in the window, and the earliest day the log goes back to; missing or unreadable logs, a missing rotation, discontinuous timestamps, or the last log line being more than a day old follow as a “note”, written as “the last log line is from …, nothing since”. Startup times by version are not listed by default; add `--versions` to list them before the table.
- Then comes the “type × date” count table, ordered by most recent occurrence: each row gives the number, type and location, total count, which days and how many times on each, the last time, and the version at that last time; if it also appeared after this startup it adds “, N time|times since this startup”. When there are more than 5 days it lists only the most recent 5 and says how many more days there are. At most 15 types are listed; if there are more it says how many types and occurrences remain.
- The classification key is the exception type plus the last location in this product's code (`file:function`, without line number or release directory prefix); an `ERROR`/`CRITICAL` without a Traceback is classified by its log text, with numbers, hashes and times normalized.
- By default only the type and location are shown, not the exception text. To see the latest traceback for one type, add `--detail number` (the row number in the table); the output goes through `scrub` redaction and the home directory is written as `~`. It is not available to member tasks; like the existing `diag`, it is only given in the owner's direct message.
- Missing or unreadable logs, a missing rotation, or a break in timestamps are written in the second line's “note” and are not treated as “no errors in the window”.

## 13. “Old turn discarded” and “startup interrupted; requeued” in the log

- What you see: `/why <short-name>#N` or `state/decisions.jsonl` contains “old turn discarded”, with a reason such as “this is turn N, but this process is running turn M”, or “the closing marker for cloud branch head … is …, while this turn is turn=N”.
- Why: an old turn of the same task is still running or arrived late (service restart, an unclean stopped unit, or a cloud routine handed back late), and the service has already started a new turn. The old turn's result and report are discarded and cannot overwrite the new turn. See section 3.2 of [tasks.md](../tasks.md) (Chinese).
- What to do: usually nothing; watch the new turn's result. If it happens repeatedly for the same task, inspect `systemctl --user list-units '<service-name>-task-*'` for old units that cannot stop.
- “Startup interrupted; requeued”: when a turn is being started, the service restarts halfway or the unit does not start. The service requeues it, at most 2 times. If it still cannot start on the third try, the task is marked interrupted. Troubleshoot the service and systemd as in section 4.

## 14. Cannot switch to agy, or agy reports “rules file is N bytes, over agy's 24 KB limit” and does not start

- What you see: `/model controller agy` replies “not switching yet: Antigravity cannot hold the coordinator's rules file…”, and the switch does not happen. Or agy is already the coordinator, and one turn replies “the coordinator's agy did not start this turn: rules file is N bytes, over agy's 24 KB limit…”. Or a task assigned to agy reports the same sentence. At startup, the service may also send you one private message: “startup health check: some rules files do not fit”.
- Why: agy truncates the rules file at 24 KB by byte count (tested on 2026-12-05), so the rules after that point cannot be read. The service does not let it work with truncated rules. It refuses before switching. If agy is already in use, that turn does not start, and the service does not silently switch to another agent. The default instance (with unchanged rules) is under 22 KB and does not hit this. If you hit it, the rules or standing prompts have grown.
- What to do:
  1. Coordinator using agy: the receipt lists the largest rules sections and their byte counts (`/status` and upgrade notes also show them). The new template keeps only rules needed in every turn; how-to content is in `tasks.py docs 主控`. In an old instance, sections you changed may keep old content when they have not been merged into the new template. Delete old how-to content from the largest sections, or delete standing prompts you do not need, then send `/model controller agy` again. If you do not want to trim, switch to an agent that can hold it (the receipt lists which one can currently be selected), or inspect `/agents`.
  2. Task using agy: the task version contains only the principles, sections selected by `rules.shared`, the member profile, standing prompts and the product-docs list. Check whether the sections selected by `rules.shared` are too long, or whether a standing prompt is too long.
  3. A task version over 12 KB but below 24 KB is not rejected. It only leaves a “rules too long” entry in `/why` and `state/decisions.jsonl`.

## 15. Assignment or handoff is rejected with “project X has no lead yet; work cannot start”

- What you see: `dispatch` or `handoff` replies “ask the owner to assign a lead first”, and no task is created.
- Why: since 5.0, every project needs one lead (a member). Without one, work does not start. During upgrade, one is selected or created by rule. A new repository does not have one before its first assignment.
- What to do:
  1. Run `tasks.py project --do list` to see which projects have no lead.
  2. If there is no member yet, create one first: `tasks.py member --do add --name <name> --repo <repository> --intro <one-sentence> --objective <goal>`.
  3. Assign it in the owner's direct message: `tasks.py project --do set --project <short-name> --member <name>` (for a new repository, write the path as `--project`).
- Another rejection: X in `handoff --project X` is not an existing project. The reply is “there is no project X; available: …; write a project short name or repository path”. Rewrite it as a project short name (inspect `tasks.py project --do list`) or a repository path and hand it off again.
- After upgrade, members marked “goal missing” in the member list need `tasks.py member --do set --name <name> --objective <goal>`.

## 16. Feishu menu taps do nothing, or cards have no buttons

- Menu taps do nothing: the developer console has not subscribed to `application.bot.menu_v6`, or the menu item's response action is not “push event”, or the event_key is wrong (it must be `members`, `projects`, `todo`, `tasks` or `more`). Publish a new version after every change. In `logs/bridge.log`, search `[lark-menu]` to see whether the receiving process started, and `menu key ignored` to see which key arrived.
- The menu replies with text instead of a card: the receiving process for card buttons is not running (`card.action.trigger` is not subscribed). In this case the service does not send buttons because nobody would receive the tap. Search `[lark-card]` in the log.
- The two processes reconnect independently. One exiting does not affect the other. If a process exits less than one minute after starting, the reconnect interval doubles from 30 seconds up to 5 minutes. For setup, see [feishu-menu.md](feishu-menu.md).
