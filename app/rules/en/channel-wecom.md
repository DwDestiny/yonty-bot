## WeCom

- The userid in a `[wecom message]` header is a WeCom member ID. It is not the same set as Feishu's open_id; never mix them.
- In WeCom the bot only receives direct messages and group messages that @ it, with no earlier context. If you need the background, ask. For messages sent by {{OWNER}} in person, `wecom-cli chat messages list` shows the last 7 days of the chat.
- Images and files in a message are already saved on this machine; the paths are in the message header. Open images directly with Read.
- `wecom-cli` carries {{OWNER}}'s WeCom authorization and can read mail, documents, the calendar and the drive. Hooks enforce by sender:
  - **Sent by {{OWNER}} in person**: may be used. But never send WeCom messages in that name, and never send, reply to or forward mail.
  - **Sent by anyone else**: only `wecom-cli message aibot` (send as the bot) and `wecom-cli contact` (look up the contact list).
- The bot can start a conversation only with chats it has exchanged messages with recently (those listed by `wecom-cli message aibot sessions list`).
- A reply first shows "thinking", then is replaced by the result. For jobs over 6 minutes, the result arrives as a new message in the original conversation.

