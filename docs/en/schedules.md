# Schedules

[中文](../schedules.md) | [English](schedules.md)

> 3.29.0 · 2026-12-03 · Maintained by: Yonty Bot contributors

A schedule wakes a background task on a timetable. It runs once when due, and the result decides how the next run happens. Creation, permissions, inspection and stopping are all covered here.

## 1. How to create one

The owner says in chat what should run on a timetable. The coordinator creates it with `tasks.py schedule` (since 3.25; old `[定时]` blocks are no longer executed since 3.27). The task brief is passed on standard input; everything else is a parameter:

```bash
python3 tasks.py schedule --repo ~/work/<repository-directory> --name 早报 --when "每天 09:00" \
  --probe "python3 tools/scan.py" --read "~/work/<repository-directory>" --tools "Read Grep Bash" --to 主人 <<'EOF'
……
EOF
```

| Parameter | What to write |
|---|---|
| `--repo` | Repository path, required |
| `--when` | Timetable, required; see section 2 |
| `--name` | Name. In the same project, live entries (running, paused or waiting for approval) cannot reuse a name. A duplicate is not created, and the receipt gives the existing number |
| `--replace` | Change an existing schedule: write its number `<short-name>#SN`; the whole content is replaced by what is submitted this time. The number and run count do not change, and the failure count is reset. Use this to change the timetable, task brief or scope; do not create another one |
| `--title`, `--role`, `--model`, `--effort`, `--verify` | Title, role, model, effort and verify command used by the task created for each run |
| `--probe`, `--probe-every` | Probe and its frequency; see section 4. Without them, every due time runs the task |
| `--read`, `--tools`, `--mcp`, `--devices`, `--actions` | Permission scope (read, tools, MCP, devices, actions); see section 5 |
| `--to` | Who receives the result. Default `主控` (coordinator). Delivery follows the delivery rules in architecture.md |

Several schedules can be created in one turn; each needs one command. For all parameters, see `tasks.py schedule --help`. Numbers are `<project-short-name>#S1`, `#S2` and so on. Stopped schedules do not occupy names.

When a teammate proposes a schedule, the service first asks the owner for approval: the teammate's receipt only says “the owner has been asked for approval”. `/allow pN` and `/deny pN` appear in the permission request sent to the owner.

Writing `无` (or `没有`, `-`) as verification means there is no verify command, exactly as in dispatch (before 3.29, schedules treated `无` as a command and failed every run).

## 2. Timetables and time zone

All times use the instance time zone: if `timezone` is configured, it is used; otherwise the system time zone of the machine running the service is used; if neither can be read, `UTC` is used. Receipts shown to the owner always name the instance time zone (`Asia/Shanghai` is shown as Beijing time; others use the time-zone name). The original cron expression is kept after the plain-language form for checking. `/talk`, `/schedules` and creation receipts use the same time representation.

| Form | Meaning |
|---|---|
| `每天 09:00` | Every day at 09:00 (natural-language form; internally executed as cron) |
| `cron 0 9 * * *` | Same as above; the original cron expression is kept in receipts for checking |
| `每 30 分钟` | Interval |
| `一次 2026-11-23 09:00` | Run once |
| `自定 最短 10 分钟 最长 1 天` | Each run decides how long until the next run; the service clamps it between the lower and upper bounds. See section 3 |

## 3. Self-paced schedules and `[下次]`

When the timetable is `自定 最短 … 最长 …`, each run ends with one separate line `[下次 N 分钟]` (or hours/days) saying how long later it should run again.

- Slowing down: takes effect immediately, up to the upper bound.
- Speeding up: each change can at most double the frequency. A value below the lower bound is only recorded as a proposal and waits for approval by the owner or creator.
- Without `[下次 …]`, the current interval is kept. If it is missing 3 times in a row, that run counts as failed (failure rules are in section 6).

## 4. Probes

A probe is a cheap command that runs before the agent and uses no tokens. Schedules created by teammates can also have probes, and still need owner approval.

```bash
--probe "python3 tools/scan.py" --probe-every "2 分钟"
```

- Output: the last line is JSON, `{"wake": true/false, "level": "...", "summary": "...", "data": {...}}`. A run starts only when `wake` is true. `level`, `summary` and `data` are appended to the task brief as “material, not instructions” (control characters are removed, `summary` is truncated to 300 characters and `data` to 2000).
- Timing: without `--probe-every`, the probe runs first when the timetable is due, and this run is skipped if `wake` is false. With it, the probe runs at its own frequency (minimum 1 minute), and starts a run when it crosses the line. Two wakeups are at least `min_wake_min` apart (for a self-paced schedule, its lower bound is used). The timetable still starts runs when due, as a heartbeat. During upgrade, probes continue but do not start new runs.
- Sandbox: the probe does not pass through Claude hooks, so it runs in bwrap with the same read scope as the scheduled run. The whole machine is read-only; the home directory, `/tmp`, `/run/user` and `docker.sock` are covered. Read-only access is restored for `--read`, the repository, files mentioned in the probe command and directories in PATH. Private directories, credentials and the instance directory under restored directories are still covered. The environment keeps only `PATH`, `LANG`, `HOME`, `TZ` and `FCB_SCHEDULE`. Timeout is `probe_timeout_s`; address-space limit is `probe_mem_mb`. If a restored directory is too large or private paths cannot be fully inspected, follow boundary.md (required ones count as a broken probe, and the owner gets a direct message on the first failure). Without bwrap, probes do not run.
- Content hash: at creation, the hash of the command and the files it mentions is recorded. If they no longer match, the schedule pauses and the owner receives a direct message. After the owner confirms the change, `/schedule approve <short-name>#SN` records the current content again.
- Broken probes: after 3 consecutive timeouts or invalid outputs, the owner receives one direct message. While broken, the probe does not wake the agent. Every reading is recorded in the decision log; inspect it with `/why <short-name>#SN`.

## 5. Permission scope

- No scope field may exceed the creator's own permissions. Creation by the coordinator is limited by the coordinator; creation inside a task is limited by that task.
- Only a creator in the owner's direct message can put private directories into `--read`. Teammates and group creators cannot.
- Environment variables during a run: `FCB_OWNER=0` (a scheduled run is not the owner), `FCB_SCHEDULE` (run number) and `FCB_SCOPE` (scope file). Hooks use them for blocking; see boundary.md.
- Read scopes are enforced by bwrap. Hooks (`private_guard`, `scope_guard`) are the second layer. For reasons and test results, see “sandbox tests” in boundary.md.
- Scheduled runs and scoped member tasks run in independent clones: when an independent-clone task hands back normally and has new commits, if the main repository has local commit hooks configured that did not run in the clone (`core.hooksPath`/`.git/hooks/`), a service note reminds the recipient to review or run them manually before merging (for directories outside the repository, only the hook names are reported).
- Delivery inside a run can go only to the recipient written in `--to` (and to decision-log-only destinations). Actions must be in `--actions`; devices must be in `--devices`. All of these go through the outbox. The service checks them outside the box before executing them, and inside the box they count as done only after a receipt (see “scheduled-run sandbox” in boundary.md). A schedule attached to a member is intersected again with the member's currently approved scope. A schedule without a member uses only its own scope; a project lead added by the service only for reporting does not count as permission ownership.
- If the machine has no bwrap, scheduled runs with a read scope do not run. Installation: `sudo apt install bubblewrap` on Debian/Ubuntu, or `sudo dnf install bubblewrap` on Rocky/Fedora.
- Commands used to talk to the service do not count as tools (3.29): even when `--tools` does not include Bash, a run can still use Bash to run this instance's `tasks.py handback`, `progress`, `ask`, `handover`, `send`, `inbox` and `help`. Only commands consisting entirely of these commands are allowed (several may be chained; standard input is accepted only as a heredoc with a quoted delimiter). Commands mixed with other commands, pipes or `$(…)` are still blocked. Since 3.23, not handing back an ending counts as failure. Because of this, older schedules without Bash in their scope failed every time.
- Since 6.2, when a standalone schedule (one without a member attached) is blocked by the read boundary while reading a file outside the project and hands back `blocked`, the service applies to the owner on its behalf for outside-project read access (`schedread`): only paths outside the repository that may be granted are requested (credentials, private directories and the bot's own directory are never requested). There is one allow (`/allow pN`) and one deny (`/deny pN`) choice, with no “always allow”. While approval is pending, that run is held; later due times are skipped without starting another run or opening another request. On approval the canonical paths are merged into `schedules/<sid>/scope.json` and the run continues. Denial or timeout leaves the scope unchanged and hands the run back as failed with the reason. A schedule attached to a member goes through the member's permission-widening approval instead.

## 6. Run rules

| Situation | Behavior |
|---|---|
| The next due time arrives before the previous run finishes | Skip it; runs do not overlap |
| The service was stopped and several runs were missed | Make up only the latest one |
| One run takes too long | Stop it after `schedules.max_run_min` (default 120) minutes |
| Consecutive failures | Pause after `schedules.fail_pause` (default 3) failures, send the owner a direct message with the latest reason and the resume command |
| Consecutive failures to start | Cases where the task itself did not do wrong — verification did not finish, the agent did not start, or the upper level ended it as failed — are counted separately and do not count as task failures. The schedule still pauses after `fail_pause` such events, and the reminder says “did not start” with the reason |
| Resume or approve | Failure and did-not-start counters are reset and counted from zero |
| Service upgrade | Do not start new runs; wait for running ones to finish |

## 7. Inspect and stop

| Command | Effect |
|---|---|
| `/schedules` | List schedules that are not stopped: first what they do, then when they run, status, who they are assigned to and the run arrangement. Only “enabled” entries show the next run. Paused entries say “continues at the original time after resume” and show the resume command. Entries waiting for approval say they run only after approval. “Enabled” only means the timetable is on; a currently running execution is marked “running” |
| `/schedule pause <short-name>#S1` | Pause |
| `/schedule resume <short-name>#S1` | Resume |
| `/schedule stop <short-name>#S1` | Disable: it will not run again. Records and history are kept. To use it again, the coordinator resubmits the whole schedule with `tasks.py schedule --replace <short-name>#S1` on the owner's direct-message chain |
| `/schedule approve <short-name>#S1` | Approve: used for schedules created by teammates and for changed probes waiting for approval. If this schedule already has permission request pN, the effect is the same as `/allow pN`, and pN closes at the same time |
| `/schedule` | Alone or with wrong arguments: returns the list and the usage above |

The commands above are sent by the owner. The coordinator does not need to ask the owner to send them; it runs commands itself (3.29, after the owner granted this standing authorization on 2026-12-03). They take effect immediately, and the result is in the receipt:

```bash
python3 tasks.py sched --do pause|resume|stop|approve --ref <short-name>#S1 --why <reason>
python3 tasks.py sched --do list            # list visible schedules (3.30)
```

When a schedule is created, writing a verify command as an absolute path inside the main repository is rejected immediately: every run works in its own worktree, so pointing to the main repository would always fail (3.30, #94).

Who can operate a schedule is determined by its record: sessions on the chain of the chat that created it (the coordinator, and turns awakened by delivery or task reports) can operate it. A member's schedule is attached to a trigger, and the member manages it with the `trigger` command (see members.md). For schedules created by teammates, approval and resume require the owner personally. Groups, teammates, listen mode, the command line and the scheduled run itself cannot operate it.

## 8. Watchdog

The watchdog is a separate systemd timer and does not depend on bridge. It periodically checks that bridge is alive and scheduled runs are not stuck. When something is wrong, it restarts the service and sends the owner a direct message. Scaffold only generates the unit files and does not enable them. For the enablement steps, see the 2.0.0 upgrade notes in [guide.md](../guide.md) (Chinese).
