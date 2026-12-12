# token: compaction and cache

> Compaction window and cache

It follows the agent. The service gives defaults, the instance config `tasks.agents.<name>.token` can change them, and a member can override again (`member --do set --token "<key>=<value> ..."`).

| Key | Claude default | Meaning |
|---|---|---|
| warm_min | 55 | Within this many minutes of the last use the cache still counts as warm, and the session continues |
| max_ctx | 150000 | Above this the context is not continued; start fresh carrying the member's record |
| cold_ctx | 60000 | When the cache has gone cold, members whose context is under this still continue (rewriting is cheap) |
| compact_window | 400000 | Claude's automatic compaction window (minimum 100000) |
| cache_ttl | 1h | Cache duration: 5m or 1h |
| warm_compact | `true` | When a member's line is idle and close to cache expiry and the context is large, the service compacts once while it is still warm |

- Tasks that are not members follow the pre-4.0 rules: 55 minutes, 150000.
- agy: resumes the same conversation (`--conversation`) and compacts the old conversation itself.
- Devin: resumes the same session (`session/load`).
- Pi, ZCode: only the config hook exists; no resuming for now.
