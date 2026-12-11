# 邮件提醒 · Mail alert

> 定时轮询邮件，只把真正要紧的新邮件马上提醒主人；不发送、不改邮件。

## 中文
- 用户会这么说：“有重要邮件马上提醒我。”
- 先问清：多久看一次、哪个邮箱 MCP、挂在哪个仓库、成员叫什么、用哪个已接入智能体、什么算重要；默认 15 分钟、mail、邮哨、claude。
- 缺能力就直说：“你还没接邮件 MCP。”不装、不建账号、不登录。
- 先报要建的成员、定时和 MCP 权限；用户说行再办。第一步出现 pN 就请主人 `/allow pN`。
```bash-setup-1
python3 tasks.py member --do add --name <成员> --repo <仓库> --template 探查 --agent <智能体> --session 新开 --line 邮件 --kind 常驻 --goal 盯重要新邮件 --intro 定时只读邮件并提醒 --objective 只读新邮件，识别真正需要主人马上看的；不发送、不归档、不删除 --mcp <邮件MCP> --to 主人 --why 需要只读访问邮件MCP来识别重要邮件
```
```bash-setup-2
python3 tasks.py trigger --do add --member <成员> --when "<时间>" --session 新开 --name <成员>·邮件提醒 --title 邮件提醒 --to 主人 --verify 无 <<'EOF'
用已批准的邮件 MCP 只读上次运行以来的新邮件，最多看 30 封。只提醒真正需要主人马上看或回复的：写发件人、主题、时间、为什么重要、建议动作。没有重要新邮件就保持安静，只记录“没有重要新邮件”。绝不发送、回复、归档、删除、改标签，不登录账号，不因为营销、通知、抄送类邮件打扰主人。
EOF
```
- 收掉：先停定时再退成员。
```bash-cleanup
python3 tasks.py trigger --do stop --ref <触发器编号>
python3 tasks.py member --do retire --name <成员> --why 主人不要邮件提醒了
```
- 绝不做：不发信、不代回、不改邮箱状态、不碰登录态、不改实例配置。

## English
- The owner may say: “Alert me immediately when important mail arrives.”
- Ask first: polling interval, mail MCP name, repository, member name, connected agent, and what counts as important. Defaults: every 15 minutes, MCP mail, member 邮哨, claude.
- If the capability is missing, say plainly: “You have not connected a mail MCP.” Do not install, create accounts or log in.
- Explain the member, schedule and MCP permission first. Run only after approval in principle; if pN appears, the owner approves it with `/allow pN` in private chat.
- Run `bash-setup-1`, then `bash-setup-2` exactly; the heredoc is the task brief.
- To remove it, replace `<触发器编号>` and run the two `bash-cleanup` commands.
- Never send or reply to mail, change mailbox state, touch login state, or change instance configuration.
