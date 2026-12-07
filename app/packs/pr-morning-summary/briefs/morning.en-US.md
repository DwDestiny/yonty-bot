Produce today's pull-request review digest.

Scope: only open pull requests in this repository and review activity updated since yesterday. Use read-only `gh` commands such as `gh pr list` and `gh pr view`; never use write commands.

Output, at most 25 lines:
1. The 1–3 items to review first: title, author, link, and why.
2. Blocked or under-specified items: what is missing and whom to ask.
3. Items that can wait.

Mark each claim as observed or inferred. If there are no open pull requests or no change since yesterday, return only “nothing new”.
