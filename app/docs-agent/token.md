# token：压缩和缓存

> 压缩窗口和缓存时长怎么调

跟着 Agent 走。服务给默认，实例配置 `tasks.agents.<名字>.token` 可改，成员可以再覆盖（`member --do set --token "键=值 ..."`）。

| 键 | Claude 默认 | 意思 |
|---|---|---|
| warm_min | 55 | 上次用过多少分钟以内算缓存还热，接着用 |
| max_ctx | 150000 | 上下文超过它就不接，带着档案新开 |
| cold_ctx | 60000 | 缓存凉了，上下文不超过它的成员照样接着（重写便宜） |
| compact_window | 400000 | Claude 的自动压缩窗口（最小 100000） |
| cache_ttl | 1h | 缓存时长：5m 或 1h |
| warm_compact | 开 | 成员的线空闲快到缓存过期、上下文大时，服务趁热压一次 |

- 不是成员的任务照 4.0 以前的规矩：55 分钟、15 万。
- agy：用同一段对话续接（`--conversation`），它自己压缩旧对话。
- Devin：用同一段会话续接（`session/load`）。
- Pi、ZCode：只留配置口子，暂不续接。
