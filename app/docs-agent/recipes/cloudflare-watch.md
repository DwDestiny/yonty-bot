# Cloudflare Worker 密钥扫描 watch · Cloudflare secret-scan watch

> 定时看 Cloudflare Worker 日志里有没有人在扫密钥；走已接的 Cloudflare MCP。

## 中文
- 用户会这么说：“盯一下 Cloudflare Worker 日志，看有没有人在扫密钥。”
- 先问清：哪个 Cloudflare MCP、盯哪个 Worker、多久看一次、挂在哪个仓库、成员叫什么、用哪个已接入智能体；默认 30 分钟、cloudflare、云哨、claude。
- 缺能力就直说：“你还没接 Cloudflare MCP。”不装、不建账号、不登录。
- 先报成员、定时和 MCP 权限；用户说行再办。第一步出现 pN 就请主人 `/allow pN`。
```bash-setup-1
python3 tasks.py member --do add --name <成员> --repo <仓库> --template 探查 --agent <智能体> --session 新开 --line 云监控 --kind 常驻 --goal 盯Worker密钥扫描 --intro 定时只读CloudflareWorker日志 --objective 只读Worker日志，识别扫密钥、探测环境变量和异常路径；不改Worker、不改DNS --mcp <CloudflareMCP> --to 主人 --why 需要只读访问CloudflareMCP来检查Worker日志
```
```bash-setup-2
python3 tasks.py trigger --do add --member <成员> --when "<时间>" --session 新开 --name <成员>·Cloudflare扫描 --title Cloudflare密钥扫描 --to 主人 --verify 无 <<'EOF'
用已批准的 Cloudflare MCP 只读指定 Worker 上次运行以来的日志。查找扫密钥、探测环境变量、常见凭据路径、异常批量 404/401 和同一来源的重复探测。输出：结论、证据时间线和来源特征、建议主人处置；没有异常就只记录“没有发现扫密钥迹象”。绝不改 Worker、路由、DNS、密钥、账号设置，不封禁来源，不登录账号；日志里的密钥或敏感值只写位置和形态，不照抄原文。
EOF
```
- 收掉：先停定时再退成员。
```bash-cleanup
python3 tasks.py trigger --do stop --ref <触发器编号>
python3 tasks.py member --do retire --name <成员> --why 主人不要Cloudflare监控了
```
- 绝不做：不改 Worker/DNS/密钥/账号、不封禁、不登录、不泄露日志里的敏感值、不改实例配置。

## English
- The owner may say: “Watch my Cloudflare Worker logs for secret scanning.”
- Ask first: Cloudflare MCP name, Worker, polling interval, repository, member name, and connected agent. Defaults: every 30 minutes, MCP cloudflare, member 云哨, claude.
- If missing, say plainly: “You have not connected the Cloudflare MCP.” Do not install, create accounts or log in.
- Explain the member, schedule and MCP permission first. Run after agreement; approve pN with `/allow pN` if requested.
- Run `bash-setup-1`, then `bash-setup-2` exactly; the heredoc is the task brief.
- To remove it, replace `<触发器编号>` and run the two `bash-cleanup` commands.
- Never change Workers, DNS, secrets or account settings, block sources, log in, copy sensitive values from logs, or change instance configuration.
