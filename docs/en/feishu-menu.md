# Feishu menu and cards

[中文](../feishu-menu.md) | [English](feishu-menu.md)

> 5.0.0 · 2026-12-06 · Maintained by: Yonty Bot contributors

The shortcuts in Feishu are the custom menu at the bottom of the bot conversation. The menu has five items: Members, Projects, Todo, Tasks and More. One tap makes the bot reply with a card. Each person on the Members card has a “Talk” button.

WeCom does not have this feature; use text commands there. Both the menu and cards are optional. If the menu is not configured or events are not subscribed, text commands still work.

## 1. Configure it in the developer console

The service cannot configure it for you. You must do it yourself in the Feishu developer console. Menu item names and interface text follow the current Feishu pages; this page follows the official Feishu document “bot custom menu”.

1. Open the developer console and enter this bot's app.
2. Under “Add app capability”, confirm that “Bot” has been added.
3. On the bot page, turn on “bot custom menu”.
4. Create the five menu items below. For each item, select “push event” as the response action, and fill in the “event key” (the `event_key` received by the service) exactly as the table shows. Not one character can differ.
5. Open “Events and callbacks → Event configuration” and select “long connection” as the subscription method.
6. Add the “bot custom menu event”. Its event type is `application.bot.menu_v6`.
7. Add the event `card.action.trigger` (card button callback). Since 4.1, permission-request cards already use it.
8. Create a version and publish it. Every change to the menu or events requires a new version. Feishu says publication takes about 5 minutes to take effect.

Feishu limits: custom menus exist only in direct chats. A menu name can be at most 60 characters.

| Menu name (your choice) | Event key | What it returns |
|---|---|---|
| Members | `members` | Member card: each person's name, title, introduction, responsibility and current work, with one “Talk” button |
| Projects | `projects` | Project card: each project's lead, member count and running count, with one “Contact lead” button |
| Todo | `todo` | Items waiting for you (the same data as “needs your action” in `/status`), with “permission request” and “task” buttons |
| Tasks | `tasks` | Task list (same as `/tasks`), with “todo”, “schedules” and “all commands” buttons |
| More | `more` | Common command buttons: commands with no parameters that can be undone, in three groups |

You choose the menu names and order. The service recognizes only event keys.

## 2. What happens when someone taps

| Who taps | Result |
|---|---|
| You (`owner_open_id`) | The card from the table above, sent to your direct chat with the bot |
| Someone else taps “More” | A card with only two buttons: `/tasks` and `/help` |
| Someone else taps another item | Only the tasks they assigned. Members, projects and todo contain internal information and are shown only to you |

- The same event is handled only once.
- Unknown event keys are only logged, with no reply.
- Menu events do not contain a chat ID, so cards are sent to the direct chat by your open_id.

## 3. The “Talk” button

1. Tap “Talk” on a member card.
2. The service marks this direct chat as “in conversation”. The effect is the same as `/talk <member-name>`. The state is stored in `state/talking.json`; it expires after `routing.talk_min` minutes without speech, and every message extends it.
3. The service replies with a confirmation card. It names the member and the time after which silence ends the conversation, and includes a “Back to coordinator” button.
4. Afterward, your messages are sent verbatim to this member without the coordinator.
5. Tap “Back to coordinator” or send `/back` to exit.

The service accepts only buttons tapped by you personally in a direct chat. If the member is not active or the project has no lead, the service replies “not set” with the reason.

## 4. Behavior when it is not configured

| Situation | Result |
|---|---|
| Menu not configured, or `application.bot.menu_v6` not subscribed | Menu taps produce nothing. Text commands `/members`, `/projects`, `/todo`, `/tasks` and `/help` still work. With the lark-cli transport, once the missing subscription is recognized, `/status` shows one line saying “bot menu events are not subscribed”; with the gateway transport the event simply never arrives and there is no such error to recognize |
| `card.action.trigger` not subscribed, or nobody receives button callbacks (the gateway is not connected, or the lark-cli receiving process is not running) | Menu items still reply, but the same content is sent as text. Buttons are not sent because nobody would receive the tap |
| `channels.feishu.cards` set to `false` | No cards are sent; replies fall back to text and text commands still work. When messages are received through lark-cli, the bottom menu is off too |
| More than 12 members | Still a card, but each person gets only one line (name, title and current work). All buttons remain. Send `/members all` for the full text introductions |
| More than 40 members or projects, or a card larger than about 25 KB | One card cannot hold it, so text is sent instead |

When `channels.feishu.transport` is `gateway` (the default), the shared gateway receives messages, card buttons and menu taps in one long-connection process. The two readiness markers for cards and menus are written only after the main app's long connection is up (`ws_ready`). If the gateway falls back to lark-cli after repeated quick exits, or the transport is explicitly `lark-cli`, the service starts two `lark-cli event consume` processes, one for each event key. Each process has its own readiness marker. One exiting does not affect the other. If a process exits less than one minute after starting, the service reconnects after 30 seconds, 60 seconds, 120 seconds and so on, up to 5 minutes.

When the menu event is not subscribed, the lark-cli transport can recognize `failed_precondition`: reconnecting any number of times gives the same result, so the service stops reconnecting the menu receiving process, writes only one log entry, and `/status` says “bot menu events are not subscribed; see docs/feishu-menu.md”. The gateway transport has no such error to recognize: without the subscription the event simply never arrives, and menu taps do nothing. After you subscribe in the developer console and publish a version, restart the service and the menu works. Text commands work during this period.

## 5. How card buttons wrap on a phone

Every card with buttons uses the same `btn_rows` function: permission requests, More, Members, Projects, Todo, Tasks and the conversation confirmation card.

- At most 3 buttons per row. Each row is one column set (`column_set`).
- The column set's `flex_mode` is `flow`.
- Button names are at most 6 Chinese characters; tests enforce this.

The Feishu Cards 2.0 “column set” documentation says this about `flex_mode`: the default is `none`, which compresses column widths proportionally on narrow screens, turning button names into ellipses. `flow` means “columns flow (wrap automatically); when a row cannot show a column, it moves to the next row”. A column's `width` takes effect only when `flex_mode` is `none`; it is ignored under `flow`.

## 6. Equivalent text commands

| Command | Effect |
|---|---|
| `/members` | Member roster. On Feishu direct messages it sends a card (with “Talk” buttons); when cards are off and on WeCom it sends text |
| `/projects` | Projects and leads, same as above |
| `/todo` | Items waiting for you; shares one data function with `/status` |
| `/talk <member-name>`, `/back` | Enter and leave “in conversation”; see [members.md](members.md) |

These commands are only for you and only in direct messages. The service answers immediately and does not start a model.
