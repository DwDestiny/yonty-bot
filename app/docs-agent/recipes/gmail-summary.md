# Gmail 摘要 · Gmail summary

> 定时只读 Gmail，整理重要邮件、待回复和可忽略项；不发送、不改邮件。

## 中文
- 用户会这么说：“每天早上给我一份 Gmail 摘要。”
- 先问清：几点跑、挂在哪个仓库、成员叫什么、用哪个已接入智能体、Gmail MCP 叫什么；没答的用默认值：每天 08:20、邮差、claude、gmail、回看 24 小时、最多 20 封。
- 缺能力就直说：“你还没接 Gmail MCP。”不装、不建账号、不登录；接上以后再来。
- 先把要建的成员、定时和要批的 MCP 报给用户；用户说行再敲命令。
- 第一步建成员。出现权限请求 pN 时，请主人在私聊批 `/allow pN`；也可以先挂定时，批完后的下一次运行会带上 Gmail MCP。
```bash-setup-1
python3 tasks.py member --do add --name <成员> --repo <仓库> --template 探查 --agent <智能体> --session 新开 --line 邮件 --kind 常驻 --goal 按时整理Gmail摘要 --intro 定时只读Gmail并整理摘要 --objective 只读指定时间范围内的邮件，分清重要、待回复和可忽略；不发送、不归档、不删除 --mcp <GmailMCP> --to 主人 --why 需要只读访问GmailMCP来整理邮件摘要
```
- 第二步挂定时；任务书正文就在命令里，不要改写它的边界。
```bash-setup-2
python3 tasks.py trigger --do add --member <成员> --when "<时间>" --session 新开 --name <成员>·Gmail摘要 --title Gmail摘要 --to 主人 --verify 无 <<'EOF'
用已批准的 Gmail MCP 只读过去 24 小时的邮件，最多看 20 封。输出：一、重要邮件；二、待主人回复；三、可忽略项。每项写发件人、主题、时间和一句原因；引用正文最多一句。没有重要邮件就只回“没有重要邮件”。结果发给主人。绝不发送、回复、归档、删除、改标签，不登录账号，不把邮件正文整段转述出来。
EOF
```
- 收掉：用回执里的触发器编号替换 `<触发器编号>`，先停定时再退成员。
```bash-cleanup
python3 tasks.py trigger --do stop --ref <触发器编号>
python3 tasks.py member --do retire --name <成员> --why 主人不要Gmail摘要了
```
- 绝不做：不发邮件、不代回、不改 Gmail 状态、不碰账号登录态、不改实例配置。

## English
- The owner may say: “Give me a Gmail digest every morning.”
- Ask first: when, which repository, member name, which connected agent, and the Gmail MCP name. Defaults: 08:20 daily, member 邮差, claude, MCP gmail, 24 hours back, at most 20 messages.
- If the capability is missing, say plainly: “You have not connected the Gmail MCP.” Do not install anything, create accounts or log in.
- Explain the member, schedule and MCP approval first. Run the commands only after the owner agrees.
- Run `bash-setup-1`. If permission request pN appears, ask the owner to approve it with `/allow pN` in private chat. The schedule may also be added first; after approval the next run picks up the Gmail MCP.
- Run `bash-setup-2` exactly as above; the heredoc is the task brief and its boundaries must not be rewritten.
- To remove it, run the two `bash-cleanup` commands after replacing `<触发器编号>` with the trigger ref.
- Never send or reply to mail, archive, delete, relabel, touch login state, or change instance configuration.
