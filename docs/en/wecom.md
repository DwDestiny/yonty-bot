# WeCom channel

[中文](../wecom.md) | [English](wecom.md)

> Tested on a Linux server on 2026-11-20 with wecom-cli 1.3.4 and @wecom/aibot-node-sdk 1.0.7.

## 1. Why a gateway subprocess is needed

- `wecom-cli` can only query and send. It has no event subscription command, so it cannot receive messages.
- Messages are received through the WeCom smart bot's **long connection**: `wss://openws.work.weixin.qq.com`, authenticated with the Bot ID and Secret. No public callback URL is needed. The official SDK is the Node package `@wecom/aibot-node-sdk`.
- A reply must use the `req_id` of the received message and travel on the same connection. Therefore receiving and replying are both inside `wecom_gateway.mjs`. `bridge.py` sends commands to its stdin and reads events from its stdout, in the same pattern as `lark-cli event consume`.

```text
WeCom  ──long connection── wecom_gateway.mjs ──NDJSON──┐
Feishu ──shared gateway / lark-cli ──NDJSON────────────┤
                                                        ▼
                              bridge.py (unified events → session queues → agent sessions)
                                                        │
              replies follow ev["channel"] back to the original channel ◄┘
```

## 2. Setup

1. Install the CLI and authorize it by scanning a QR code: `npm i -g @wecom/cli`, then `wecom-cli auth init`. On a server without a browser, add `--noninteractive --no-browser --output-qrcode <png-path>` and give the printed link to the owner, who opens it in WeCom and scans the code. The QR code expires after 5 minutes (`QrTimeout`); run the command again after expiry. If the file passed to `--output-qrcode` already exists, the command reports an error; delete the old file first.
2. Scanning creates a smart bot. Its Bot ID and Secret are stored encrypted in `~/.config/wecom/`. By default the gateway reads them directly (`channels.wecom.credentials = "wecom-cli"`).
   - This is wecom-cli's internal format and may change after an upgrade. If reading fails, the gateway reports an error and exits. Use a JSON credential file instead: `{"bot_id": "...", "secret": "..."}`, mode 0600, and put its path in `credentials`.
   - If the key exists only in the system keyring (not in the `.encryption_key` file), it cannot be read either. Use a JSON file in the same way.
3. Enable `channels.wecom.enabled` in `config.json`. First fill `owner_userid` with any placeholder, run `scaffold.py` (which installs the SDK), and start the service. If the machine has no npm, scaffold stops and writes nothing. Install Node 18+ and run again, or generate first with `--no-npm`. If `npm install` fails, scaffold prints a repair command (`cd <instance-directory> && npm install --omit=dev --no-audit --no-fund`); run it as instructed.
4. The owner sends one direct message to the bot in WeCom. The sender in the log's `recv` line is the owner's userid. Fill it into `owner_userid` and restart the service.
   > **Note**: the ID shown by `wecom-cli identity whoami` is encrypted. It is not the userid in long-connection messages and cannot be used here.

## 3. Platform limits (they shape the design)

| Limit | Consequence |
|---|---|
| One bot can have only one long connection at a time. A new connection displaces the old one (the server first pushes `disconnected_event`) | Stop the service before testing. When the gateway is displaced, it exits with code 3, and bridge waits 5 minutes before reconnecting so the two sides do not keep displacing each other |
| Groups push only messages that @-mention the bot | WeCom has no listen mode. Groups also have no context; quoted messages arrive with the message itself |
| A streaming reply expires if it is not updated for more than 6 minutes (errcode 846608) | Replies use true streaming by default (the same reply is updated as text arrives, cutting first-word latency). If a streaming reply expires after 6 minutes, the gateway pushes the final full text to the original conversation so no text is lost (the official OpenClaw plugin does the same) |
| Markdown is limited to 20480 bytes (UTF-8) | bridge truncates by byte count |
| Actively pushed messages have no message ID, and quotes do not have one either | A request that needs a reply says to send “<number> <your answer>”. Quoting the beginning of the request in the owner's direct message is also recognized. Deliveries reported by the gateway as unsent are retried (a sent `ref` is the recorded `sent_key` and is recognized by it) |
| Download URLs for images and files are valid for 5 minutes, and the content is AES-encrypted | The gateway downloads and decrypts them when they arrive, stores them in the instance's `inbox/`, and deletes them after 3 days. Files received in the owner's direct message go to `inbox/private/`, which other sessions cannot read |
| A bot can actively send messages only to conversations with recent activity | The rules state this. Before sending a direct message to the owner, run `wecom-cli message aibot sessions list`. The watchdog does the same: when the service has no heartbeat, it first checks whether the direct conversation with the owner exists, and only then sends the alert through wecom-cli |
| The SDK gives up after 10 reconnects by default | The gateway sets unlimited reconnects |

`channels.wecom.stream_reply` controls WeCom streaming replies. It defaults to `true` (true streaming fragments, updating the same reply as text arrives). Set it to `false` to fall back to a one-shot reply: the gateway first replies “thinking”, then updates it with the result.

## 4. wecom-cli permissions

wecom-cli calls APIs with “bot acting for the owner” authorization. It can read the owner's mail, docs, calendar and cloud drive. Once it is installed on this machine, **Feishu-channel sessions can also call it**, so `hooks/wecom_guard.py` is installed whether WeCom is enabled or not:

- Everyone: cannot change authorization (`auth`), cannot send WeCom messages as the owner (`message send`), cannot send, reply to or forward mail, and cannot read `~/.config/wecom`.
- Sent by the owner personally: all other commands are allowed.
- Sent by anyone else: only `wecom-cli message aibot` (the bot sends messages) and `wecom-cli contact` are allowed. If `identity.others` is `bot_read_im`, they can also read WeCom chat history (`wecom-cli chat`).
- When cross-IM reading is off, sessions from Feishu cannot use `wecom-cli chat`; see boundary.md. Any other way of invoking wecom in a command (`$(which wecom-cli)`, the full binary path) is blocked.

## 5. Cache

WeCom sessions and Feishu sessions use the same `claude` parameters, the same rules file and the same opening words, so they share the cache prefix. Channel differences appear only in the message header at the start of each message (`[企微消息]`), after the cache prefix. Do not write a separate rules file for WeCom: different rules would make the two channels write separate caches.
