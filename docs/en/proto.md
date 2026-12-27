# Open control protocol `yonty-bot proto` (YCP v1)

[中文](../proto.md) | English

> 6.11.0 · 2026-12-27 · Maintained by: Yonty Bot contributors

`yonty-bot proto` attaches an instance to a local Unix-socket protocol: external clients speak YCP v1 (line-delimited JSON-RPC 2.0 over NDJSON) to inspect status, members, approvals and channel configuration, send and receive chat messages, and subscribe to live events. The instance also gains a native `app` channel. The implementation uses only the Python standard library and calls no model or external IM. See [config.md](../config.md) for configuration, [app/AGENTS.md](../../app/AGENTS.md) for the module map, and [architecture.md](../architecture.md) for layering.

## 1. Process model and attachment

- **Resident service**: the main instance service listens on `<instance>/state/proto.sock` with mode `0600` and requires the socket to belong to the current user. The instance directory and `state/` must be real directories owned by the current user and not writable by others (a `0777` `state/` or world-writable parent refuses startup; the main service keeps running and logs it). Linux checks the peer uid via `SO_PEERCRED` (macOS uses `LOCAL_PEERCRED`). At most 32 clients are served at once (extra connections are closed), each connection has its own reader/writer threads and an 8-thread request pool, and long paths (>=96 bytes) use `/proc/self/fd/<dir_fd>/proto.sock` on Linux to stay under the 108-byte limit. A live `proto.sock` blocks starting a second service; only a stale socket owned by this user is removed.
- **Attach mode**: `yonty-bot proto [--instance <dir>]` proxies the current stdin/stdout to a live `state/proto.sock`. Stdout carries protocol bytes only; all diagnostics go to stderr. Local stdin EOF closes only this connection's write half; it never signals the service and never disturbs other clients. The instance directory defaults to `--instance`, then `YONTY_BOT_INSTANCE`, then the current directory.
- **`--standalone` mode**: with no live `proto.sock`, load the instance `bridge.py` (`run_standalone_proto`) in-process to serve and attach stdio; the service stops and unlinks its socket when the session ends. If `state/ident.sock` is live (the service is already running), or directory/socket safety checks fail, it exits with an error and never falls back to `--standalone` (anti split-brain). A pure `app` instance (Feishu and WeCom both off) gets the in-memory `app` channel enabled by standalone.
- **Remote attachment example**: because the protocol runs over stdio, SSH works directly:
  ```bash
  ssh -T -o BatchMode=yes bot-host 'yonty-bot proto --instance /srv/yonty-bot'
  ```
  The reference client's `--cmd` also accepts this command (split with `shlex`, no shell). Stdout must contain protocol frames only; remote diagnostics stay on stderr.
- **Native `app` channel**: `channels.app.enabled` defaults to `false`; when enabled, local protocol clients act as its chat endpoint. `owner_id` defaults to `app_owner`; `stream_reply` defaults to `true` (write `false` to fall back to one final). With no protocol client online (no emitter bound), one-way sends return `False`, permission questions return `{"how":"failed","mid":null,"channel":"app"}`, and a warning is logged; undelivered content is never reported as delivered.

## 2. YCP v1 lifecycle and lossless resync

Frames are one line of UTF-8 JSON-RPC 2.0 each, hard-limited to 8 MiB per line (without newline). After connecting, the server sends a `ycp/ready` notification, then the session proceeds as follows:

1. **`ycp/ready`** (server notification): `{"method":"ycp/ready","params":{"bootId":"..."}}`, identifying this server boot.
2. **`initialize`** (request): `{"protocolVersion":"1.0","clientInfo":{"name":"...","version":"..."}}`. The major version must be `1` (`1.x` is backward compatible); anything else returns `-32001 UNSUPPORTED_VERSION`. The result carries `protocolVersion:"1.0"`, `bootId`, `domains:["bot"]`, `serverInfo:{name,version}`, `capabilities:{"bot":true,"board":true,"subscriptions":"ycp/subscribe"}` and `deprecations:[]`. Ordinary requests before `initialize` return `-32007 NOT_INITIALIZED`.
3. **`ycp/subscribe`** (request): `{"bootId":"...","sinceSeq":N,"types":["bot.*"]}` with all fields optional. Empty/omitted `types` means everything; exact names and trailing `*` wildcards (such as `bot.*`) are supported. The result is `{"subscribed":true,"bootId":"...","currentSeq":N,"resyncRequired":false}`, followed by ordered replay of events with `seq > sinceSeq` and then live events with no gap (subscription registration and the replay anchor happen under one lock). A mismatched `bootId`, a `sinceSeq` that is not a non-negative integer, exceeds the current `seq`, or predates the oldest buffered event sets `resyncRequired:true` with no replay; the client should take a fresh snapshot and subscribe again.
4. **`bot.snapshot`**: returns an anchor snapshot with `bootId`, `seq`, status, channels, members and pending approvals. The client records `snapshot.seq` (and `snapshot.bootId`), **drops subscribed events with `seq <= snapshot.seq`**, and applies only events with `seq > snapshot.seq` and the same `bootId`. If `bootId` changes or `resyncRequired`/`ycp.stream.resync_required` arrives, take a fresh snapshot and resubscribe. This is the lossless handoff: replay and live delivery have no gap, and sequence filtering prevents double-applying old events.
5. **`ycp/ping`** (request): `{}` → `{"pong":true,"bootId":"...","seq":N,"ts":"2026-12-22T08:00:00.123Z"}`.
6. **`ycp/shutdown`** (request): replies `{"ok":true}` then closes this connection. `ycp/exit` (notification) also closes it with no response. `$/cancelRequest` with `params.id` sets the cancel event of an in-flight request. Unknown notifications are silently ignored per JSON-RPC 2.0.

The event ring keeps at most 2048 events or 16 MiB (oldest evicted first); each subscriber has an independent bounded queue (2048 events or 4 MiB). On overflow the hub first merges consecutive `bot.message.delta` events for the same `(turnId, msgSeq)` (append concatenates, replace overrides); if still full it clears the backlog and pushes one `ycp.stream.resync_required`, and `publish` never blocks. Oversized input: a request frame over the limit returns `-32600` (`data.code=FRAME_TOO_LARGE`) and drains through the newline; an oversized response degrades to `-32603 RESPONSE_TOO_LARGE`; an oversized error frame truncates to a minimal safe error with `data.truncated=true`; an oversized event becomes a resync frame.

## 3. Standard error codes

Error objects are `{"code":-32xxx,"message":"...","data":{"code":"ASCII_REASON",...}}`; `data.code` is the machine-readable reason.

| Number | Name | Meaning |
|---|---|---|
| `-32700` | `PARSE_ERROR` / `INVALID_UTF8` | Invalid JSON or non-UTF-8 frame |
| `-32600` | `INVALID_REQUEST` / `FRAME_TOO_LARGE` | Frame is not a JSON object, method is not a string, or frame exceeds 8 MiB |
| `-32601` | `METHOD_NOT_FOUND` | Unknown `bot.*` method |
| `-32602` | `INVALID_PARAMS` | Missing/invalid parameter, unknown channel, unsupported config key, or channel config validation failure |
| `-32603` | `INTERNAL_ERROR` / `RESPONSE_TOO_LARGE` / `SERIALIZATION_ERROR` | Internal failure, unserializable or oversized response |
| `-32000` | `AUTH_REQUIRED` / `DISPATCH_FAILED` | Unauthorized entry; `bot.chat.send` uses `-32000` with `data.code=DISPATCH_FAILED` when routing rejects or dispatch throws |
| `-32001` | `UNSUPPORTED_VERSION` | `initialize` `protocolVersion` is not `1.x` |
| `-32002` | `NOT_FOUND` | Missing target member/project/approval/channel or history cursor; `data.resourceType` names the kind, expired cursors add `expired:true` |
| `-32003` | `CONFLICT` | Idempotency key reused with different parameters, approval no longer decidable, etc. |
| `-32004` | `POLICY_BLOCKED` | Target agent disabled by local policy; `data` carries `policy:"blocked_harness"`, `exitCode:126`, `harness` |
| `-32005` | `QUOTA_OR_RATE_LIMITED` | Quota or rate limit rejection |
| `-32006` | `EXECUTION_TIMEOUT` | Execution timed out |
| `-32007` | `NOT_INITIALIZED` | Business or subscribe method called before `initialize` |
| `-32800` | `CANCELLED` | Request cancelled |

## 4. The 13 `bot.*` methods

| Method | Parameters | Result and notes |
|---|---|---|
| `bot.snapshot` | `{}` | `{bootId, seq, status, channels, coordinator, members, pendingApprovals, resources}`; `bootId/seq` are the atomic snapshot anchor |
| `bot.status` | `{}` | `{instanceId, version, channels, memberCount, activeTaskCount, resources}`; `instanceId` is the instance directory basename only, never a path |
| `bot.members.list` | `{project?}` | `{coordinator, members:[{id, displayName, role, project, line, harness, model, status, pendingCount}]}`; `project` filters by project |
| `bot.chat.send` | `{target, text, clientMsgId, mentions?, externalRef?}` | Returns `{turnId, accepted:true, routedTo}`. `target` is `coordinator`, `member:<id>` or `project:<id>` (the latter resolves to the project lead); text must be non-empty; `clientMsgId` is required and idempotent: same key + same params returns the cached result, same key + different params returns `-32003`, dispatch failures are not cached and write no accepted history, so the same key can be retried. `mentions` is optional; `externalRef` keeps only whitelisted scalar keys `source`, `turnId`, `botTaskId`, `chatId` (each string <=200 chars, other keys dropped) and propagates into user history, delta/final events and `bot.chat.history`. A registered project `project:<id>` with no active `lead` routes smoothly to the coordinator: the receipt keeps canonical `routedTo:"project:<id>"` and adds `routedVia:"coordinator_fallback"`, the event carries `proto_target:"coordinator"` and `proto_project`, and history still uses `project:<id>`; unknown projects still return `-32002 NOT_FOUND`; `member:<id>` still requires an existing active member |
| `bot.chat.history` | `{target, limit?, cursor?}` | `limit` defaults to 50, range 1..200; `cursor` is the previous `nextCursor`. Returns `{messages, nextCursor, hasMore}` paginated by monotonic `hid`; a single text is capped at 64 KiB (`truncated:true`); disk history over 4 MiB is atomically compacted; a cursor older than the earliest retained row returns `-32002` (`resourceType:"cursor", expired:true`) |
| `bot.chat.cancel` | `{turnId}` | Returns `{cancelled:bool}`; removes a queued turn or marks a running one recalled, calling cancellation outside the bridge lock |
| `bot.approvals.list` | `{status?}` | `status` is `pending` (default; includes pending and expired) or `all` (also superseded rows); returns `{approvals:[sanitized rows]}`, without card nonces and with `decision` normalized to `allow_once`/`allow_always`/`deny` |
| `bot.approvals.decide` | `{approvalId, decision}` | `decision` is `allow_once`/`allow_always`/`deny`; uses the same `perm_decide_structured` path as IM cards/slash commands; returns `{ok, error, approval, message}`; missing returns `-32002`, already decided/conflicting returns `-32003` |
| `bot.channels.list` | `{}` | `{channels:[{name, status, config, ...}]}`; `status` includes `connected`/`transport`, `config` comes from channel `public_config()` and strips secret keys, path keys and container values |
| `bot.channels.configure` | `{channel, patch}` | Returns `{ok:true, channel, status, config, secretsConfigured, fingerprints, secretFingerprints, restartRequired}`. Non-secret config is atomically written to `config.json`; secret keys go to `psecrets` (scope `_channel_<channel>`) with names and fingerprints returned only. Invalid patches fail before any write; failures roll back credential files and secrets; success broadcasts `bot.channel.status_changed` |
| `bot.agents.discover` | `{refresh?}` | `{agents:[{id, displayName, harness, harnessId, model, loginState, available, status, models, blockReason?}]}`; `loginState` is `logged_in`/`not_logged_in`/`blocked`/`unknown`; a policy-blocked agent is always `status:"blocked"`, `blockReason:"policy_blocked"`, `loginState:"blocked"`, `available:false`, `models:[]`; `refresh:true` synchronously requeries model catalogs |
| `bot.board.snapshot` | `{project?, range?}` | `range` is `24h`/`7d`/`30d` (default `7d`); invalid params return `-32602`. Returns `{bootId, seq, generatedAt, range, summary, projects, columns, mergedDeliveries}`: `summary` has `runningCount`, `openPrCount`, `waitingHumanCount`, `mergedInRangeCount`, `mergedPrsCount`, `doneTasksCount`; `projects` groups registered projects and task containers (empty projects are listed too), each with `projectId`, `name`, `leadMemberId`, `leadDisplayName`, `leadHarness`, `leadModel`, `runningCount`, `openPrCount`, `waitingHumanCount`, `totalCount`; `columns` splits `queued` (pending/approved), `running`, `waiting_human`, `done_recent` (terminal tasks inside the range, ignoring `superseded_by`, `cancelled_from` and cleaned old attempts). Each `BoardTaskItem` has `taskId`, `ref`, `projectId`, `projectName`, `title`, `status`, `column`, `stageLabel`, `memberId`, `assigneeName`, `harness`, `model`, `branch`, `waitWhy`, `updatedAt`, `elapsedSec`, `mr`, `pendingApprovalId` (the matching pending approval ID or `null`); no subtask fields are invented. `mr` is `{url, number, platform, state, branch, target}` or `null`; old tasks without `mr` get a read-only lazy URL parse from their last `done` event and are never rewritten. The response is fully sanitized (no private paths or secrets) and read-only |
| `bot.tasks.list` | `{project?, status?, limit?}` | Returns `{tasks:[BoardTaskItem, ...], total}`; `project` filters by project container, `status` filters by task status (unknown status returns `-32602`), `limit` is 1..200 (default 50) and invalid params return `-32602 INVALID_PARAMS`; sorted newest task ID first and truncated to `limit`, with `total` counted before truncation |

## 5. The 8 event types

Events are delivered as `ycp/event` notifications; each `params` envelope is `{"bootId","seq","ts","type","data"}` with UTC ISO-8601 millisecond `ts` and strictly increasing `seq`.

| Event `type` | `data` fields | Notes |
|---|---|---|
| `bot.message.delta` | `turnId`, `msgSeq`, `target`, `sourceChannel`, `mode`, optional `delta`/`text`/`externalRef` | Assistant streaming delta. `mode:"append"` carries `delta` (only the new suffix when text only grows); `mode:"replace"` carries `text` (rewrite replaces the whole segment, no stacking). Empty pushes, duplicate text and silent markers emit nothing |
| `bot.message.final` | `turnId`, `msgSeq`, `messageId`, `target`, `sourceChannel`, `role`, `text`, optional `aborted`/`inReplyToTurnId`/`externalRef`/`appliedOps`/`uiPrompt` | A complete message. User inbound always uses `msgSeq:0`; assistant replies start at `msgSeq:1`; `messageId` is `<channel>_<turnId>_<msgSeq>`. Idempotent per `(role, turnId, msgSeq)`; history goes through the single `append_history` write path. 6.8.0 silent-turn rule: a turn that never pushed anything emits zero events; if it already pushed and then goes silent/withdraws, it first emits a `mode:"replace", text:""` delta and then an `aborted:true, text:""` final so clients clear partial text. `appliedOps` is `[{op, summary, reversible, undoHint?}]` (whitelisted fields only) and `uiPrompt` is e.g. `{kind:"secret_form", channel, title, fields}`; both are sanitized and passed through with no plaintext secrets |
| `bot.approval.requested` | `approval` | Sanitized snapshot of a new permission request (no nonce); same source as IM card/text requests, broadcast once per request |
| `bot.approval.resolved` | `approval` | Sanitized record after a decision (allow once, always allow, deny, timeout expiry or late approval); the decision also updates IM cards/receipts and broadcasts this event |
| `bot.task.progress` | `taskId`, `ref`, `project`, `status`, optional `eventKind`/`summary`/`externalRef`/`title`/`memberId`/`waitWhy`/`mr` | Task state advance or phase summary; `mr` is the sanitized `{url, number, platform, state, branch, target}` |
| `bot.member.updated` | `memberId`, `action`, optional `member` | Member added, changed or retired |
| `bot.channel.status_changed` | `channel`, `enabled`, `connected`, optional `restartRequired` | Channel configuration or connection state changed; clients should prompt for a restart when required |
| `ycp.stream.resync_required` | `reason`, `bootId`, `currentSeq` | Subscriber backlog overflow (`backpressure`) or an oversized/unencodable event forces resync; resubscribe and take a snapshot per section 2 |

## 6. Local CLI policy guard

`YCP_BLOCKED_HARNESSES` (comma-separated environment variable), config `agents.blocked` and its compatibility alias `tasks.agents.blocked` (list or comma-separated string) declare local agent CLIs that are disabled; matching is case-insensitive and checks aliases, program names from `deps.json`, symlink basenames and `realpath` basenames. A blocked harness is treated as not installed: no version probe, login probe, model catalog or subprocess.

- `yonty-bot doctor` is not bound to a specific instance: it reads only the `YCP_BLOCKED_HARNESSES` environment variable and prints "已禁用（策略）"/"blocked (policy)" when matched; it does not read an instance's `config.json`, so names configured only in `agents.blocked`/`tasks.agents.blocked` do not change `doctor` output.
- In-instance commands and interfaces (`bot.agents.discover`, `bot.chat.send`, `/agents`, `/agents use` and task dispatch) apply `YCP_BLOCKED_HARNESSES`, `agents.blocked` and `tasks.agents.blocked` together: `bot.agents.discover` reports `policy_blocked` (`status:"blocked"`, `loginState:"blocked"`, `available:false`, `models:[]`); `bot.chat.send` to a blocked target returns `-32004 POLICY_BLOCKED` with `exitCode:126` without dispatching or consuming the idempotency key; `/agents`, `/agents use` and task dispatch likewise reject that agent per the merged list.

## 7. Dual-channel approvals, sanitized configuration and reference client

- **Approvals stay in sync on both channels**: one permission request is shown through the existing IM private-chat card/text and the protocol event `bot.approval.requested`. Whether the owner answers `/allow`/`/always`/`/deny` in IM or the client calls `bot.approvals.decide`, both reach the same `perm_decide_structured`. Resolutions update the IM card/receipt and broadcast `bot.approval.resolved`; timeout auto-denials and late approvals broadcast the same event. Neither records nor events contain card nonces.
- **Sanitized configuration and zero-echo `psecrets`**: `bot.channels.list` `config` exposes only safe scalars and configured/not-configured booleans, never containers, credential path keys or secret keys. In `bot.channels.configure`, secret keys (and a `secrets` object) are validated and stored in `psecrets` under `_channel_<channel>`; the response returns only `secretsConfigured` plus `fingerprints`/`secretFingerprints`, and plaintext secrets never appear in responses, events or logs. Validation or write failures leave no partial state and restore old credentials/secrets. The `app` channel accepts only `enabled`, `owner_id` and `stream_reply` (plus secret keys stored via `psecrets`); other keys return `-32602`.
- **Conversational self-configuration receipts**: chat turns may carry `appliedOps` (`op`, `summary`, `reversible`, optional `undoHint`) for reversible small config changes and `uiPrompt` (e.g. `kind:"secret_form"`, `channel`, `title`, `fields`) for secret channel configuration; both pass through `bot.message.final` sanitized and plaintext secrets never enter events.
- **Stdlib-only reference client**: `scripts/proto_client_example.py` (Python standard library only, <=80 lines) walks `ycp/ready` → `initialize` → `ycp/subscribe` → `bot.snapshot` → `bot.status` → `ycp/ping` → `ycp/shutdown`, prints one redacted JSON summary (secret-like keys and home/absolute path fragments become `<redacted>`, plus whether `ycp/ready` arrived), and exits 1 on handshake failure:
  ```bash
  python3 scripts/proto_client_example.py --socket /path/to/instance/state/proto.sock
  python3 scripts/proto_client_example.py --cmd "ssh -T -o BatchMode=yes bot-host yonty-bot proto --instance /srv/yonty-bot"
  ```
  It is a documentation example only: it connects to no real IM and calls no real model. All paths, hostnames and account names in examples are fictional placeholders.
