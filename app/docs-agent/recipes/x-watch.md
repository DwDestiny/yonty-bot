# X 提及 watch · X mention watch

> 定时轮询 X 的提及，拟好回复给主人看；不代发，走已接的 X MCP，不走 webhook。

## 中文
- 用户会这么说：“盯一下 X 上有没有人提到我，回复先给我过目。”
- 先问清：多久看一次、X MCP 叫什么、盯哪个账号或关键词、挂在哪个仓库、成员叫什么、用哪个已接入智能体；默认 15 分钟、x、成员 X哨兵、claude。
- 缺能力就直说：“你还没接 X MCP。”不装、不建账号、不登录；不要改用 webhook。
- 先报成员、定时和 MCP 权限；用户说行再办。第一步出现 pN 就请主人 `/allow pN`。
```bash-setup-1
python3 tasks.py member --do add --name <成员> --repo <仓库> --template 探查 --agent <智能体> --session 新开 --line X运营 --kind 常驻 --goal 盯X提及并草拟回复 --intro 定时只读X提及 --objective 只读X提及，区分需要回复和可忽略，草拟回复给主人审；不发帖、不私信 --mcp <XMCP> --to 主人 --why 需要只读访问XMCP来整理提及
```
```bash-setup-2
python3 tasks.py trigger --do add --member <成员> --when "<时间>" --session 新开 --name <成员>·X提及 --title X提及 --to 主人 --verify 无 <<'EOF'
用已批准的 X MCP 只读指定账号上次运行以来的提及，最多看 30 条。输出：一、需要主人看的提及；二、建议回复草稿（每条最多两条候选，写明语气）；三、可忽略项。没有新提及就只记录“没有新提及”。绝不发帖、回复、转发、点赞、私信、关注或取关；不登录账号，不改实例配置。草稿只是给主人审，不是已经发送。
EOF
```
- 收掉：先停定时再退成员。
```bash-cleanup
python3 tasks.py trigger --do stop --ref <触发器编号>
python3 tasks.py member --do retire --name <成员> --why 主人不要X提及提醒了
```
- 绝不做：不发帖、不代回、不点赞、不私信、不碰登录态、不接 webhook、不改实例配置。

## English
- The owner may say: “Watch X for mentions and let me review replies before anything is sent.”
- Ask first: polling interval, X MCP name, account or keywords, repository, member name, and connected agent. Defaults: every 15 minutes, MCP x, member X哨兵, claude.
- If missing, say plainly: “You have not connected the X MCP.” Do not install, create accounts, log in, or switch to webhook.
- Explain the member, schedule and MCP permission first. Run after agreement; approve pN with `/allow pN` if requested.
- Run `bash-setup-1`, then `bash-setup-2` exactly; the heredoc is the task brief.
- To remove it, replace `<触发器编号>` and run the two `bash-cleanup` commands.
- Never post, reply, repost, like, send direct messages, follow or unfollow, touch login state, use webhook, or change configuration.
