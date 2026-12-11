# PR 摘要 · Pull-request digest

> 每天定时只读仓库和合并请求队列，告诉主人今天先评什么；不改代码、不写评论。

## 中文
- 用户会这么说：“每天早上给我一份 PR 评审摘要。”
- 先问清：几点跑、盯哪个仓库、成员叫什么、用哪个已接入智能体、平台入口是什么；默认每天 09:00、PR早报、devin。可以用仓库里已登录的 gh；没有 gh 或对应 MCP 就直说缺能力。
- 缺能力就直说：“你还没有能读这个仓库合并请求的 gh 登录态或 MCP。”不装、不建账号、不登录。
- 先报要建的成员和定时；用户说行再办。这个菜谱一般不需要项目外 MCP 权限。
```bash-setup-1
python3 tasks.py member --do add --name <成员> --repo <仓库> --template 评审 --agent <智能体> --session 新开 --line 评审 --kind 常驻 --goal 每天整理PR评审队列 --intro 每天早上整理待评审合并请求 --objective 只读仓库和合并请求信息，输出今天该先评什么、为什么；没有新内容就保持安静 --to 主人
```
```bash-setup-2
python3 tasks.py trigger --do add --member <成员> --when "<时间>" --session 新开 --name <成员>·PR摘要 --title PR摘要 --to 主人 --verify 无 <<'EOF'
只读当前仓库和它的合并请求队列；能读远端评审信息时用现有的 gh 登录态或已批准 MCP。输出：今天建议先评的顺序、每条的原因、风险点、阻塞项；没有新内容就只记录“没有新内容”。绝不改代码、不开合并请求、不写评论、不合并、不批准、不关闭，不登录账号，不改实例配置。
EOF
```
- 收掉：先停定时再退成员。
```bash-cleanup
python3 tasks.py trigger --do stop --ref <触发器编号>
python3 tasks.py member --do retire --name <成员> --why 主人不要PR摘要了
```
- 绝不做：不改代码、不开/合 PR、不写评论、不审批、不碰登录态、不改实例配置。

## English
- The owner may say: “Give me a digest of pending PR reviews every morning.”
- Ask first: time, repository, member name, connected agent, and platform access. Defaults: 09:00 daily, member PR早报, devin. Use existing gh login or an approved MCP; if neither exists, say that capability is missing.
- Do not install anything, create accounts or log in.
- Explain the member and schedule first, then run `bash-setup-1` and `bash-setup-2` exactly; the heredoc is the task brief.
- To remove it, replace `<触发器编号>` and run the two `bash-cleanup` commands.
- Never change code, open or merge pull requests, comment, approve, close, touch login state, or change instance configuration.
