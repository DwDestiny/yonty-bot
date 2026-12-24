---
name: ci-yonty-bot
description: Yonty Bot 的项目内 CI skill：本地预检、测试分片核对、隐私与文档检查，以及推送后看 CI 结果。改代码前后、推分支前照这里做。
---

> 1.0.0 · 2026-12-21 · 维护：Yonty Bot contributors

# ci-yonty-bot

本仓库测试与门禁 CI 只有一个工作流 `.github/workflows/ci.yml`（`.github/workflows/pages.yml` 只做 `site/` 静态官网部署），分法和机器矩阵见 [docs/ci.md](../../../docs/ci.md)。它每次触发都跑全量，所以本地只做“改动涉及的”预检，全量交给 CI。

## 触发和分支

CI 只认 `main`、`ci/**`、`release/**` 的推送和手动触发，合并请求本身不触发：

```bash
git push origin <提交号>:refs/heads/ci/<名字>   # 合并前验一个提交
git push origin --delete ci/<名字>              # 验完删掉
```

## 本地预检

按顺序跑，任何一条红了先修再往下。先分清两类，别把整模块行为测试命令放进常规预检；只有第 2 条列的例外才允许整模块或整文件跑。

1. **行为测试与分片测试：一律点名到具体测试方法，不跑整文件。** 用 `python3 -m unittest <模块>.<类>.<方法>`；例如核对分片分割校验时可以照抄：

   ```bash
   python3 -m unittest tests.test_ci_split.PartitionValidationTest.test_partition_check_rejects_wrong_count_overlap_and_incomplete_union
   ```

   `tests.test_ci_split` 不是快静态豁免模块；改分片脚本时按实际受影响的方法点名，不把整个模块当预检命令。

2. **快静态/验收例外：只有这些可以整模块或整文件跑。** 纯静态文档/隐私/棘轮豁免检查：

   ```bash
   python3 -m unittest tests.test_repo_docs
   python3 -m unittest tests.test_secret_scan
   python3 -m unittest tests.test_featmap_ratchet
   python3 -m unittest tests.test_private_names_ratchet
   ```

   改动直接涉及的验收测试 `tests/test_acc_*.py` 可以整文件跑。除本条的例外外，其余测试仍按上一条点名到方法。

3. **分片核对**：分片脚本按 `scripts/ci/test-durations.txt` 的历史耗时自动切片，`check` 核对各片并集等于全量、两两不相交、片数等于自动片数。

   ```bash
   python3 scripts/ci/split_tests.py check
   python3 scripts/ci/split_tests.py matrix      # GitHub Actions 用的片号和自动片数
   python3 scripts/ci/split_tests.py count       # 自动片数
   ```

   单片预估上限 150 秒（`SHARD_LIMIT`），普通片目标 120 秒（`SHARD_TARGET`）。单个测试文件预估超过每片上限（150 秒）且有多个测试类时，按测试类拆到多片：类本身不拆，分片键是 `模块.类`；类级历史耗时有的按它折算，没有的按类内条数比例分摊文件预估。只有拆不开的单类或单文件单元仍超上限时才独占一片，并在日志里点名。

   `python3 scripts/ci/split_tests.py run <片号>` 不作为常规本地预检；仅在维护者排障或核对单分片耗时时按需执行（单片预估耗时约 2–3 分钟）。

4. **改动 app/ 后的自证**：照验证 skill 起一次性临时实例，见 [../verify-yonty-bot/SKILL.md](../verify-yonty-bot/SKILL.md)。

## 静态检查清单

推送前自己过一遍，对应 CI 里 `docs` 作业和分片核对：

- [ ] `tests.test_repo_docs`：文档链接有效、版本号一致、`AGENTS.md` 不超过 8KB 且不点名单个测试文件或 `app/` 模块文件、仓库里没有真实 ID。
- [ ] `tests.test_secret_scan`：pre-push 钩子的密钥扫描拦得住，且不误拦。
- [ ] `tests.test_featmap_ratchet`：功能地图和 `app/ops.py`、`app/slash_registry.py` 的登记表现算对得上。
- [ ] `tests.test_private_names_ratchet`：公开正文不写内部名和私有路径（个人标识从环境变量 `YB_PRIVATE_NAMES` 传入时才扫）。
- [ ] `python3 scripts/ci/split_tests.py check` 对得上。
- [ ] 没提交实例数据、真实 ID、凭据；新文件已 `git add`（仓库扫描只看 git 管的文件）。
- [ ] 没提交 `.factory/` 下的本地工厂状态（`.factory/ci-budget.json` 由主控在本地用 `fac ci init` 生成维护，不入 Git）。

## 推送后怎么看

```bash
gh run list --workflow ci.yml
gh run view <运行号> --log-failed
```

`ci-ok` 是汇总检查，分支保护只认它：它绿了表示 `shards`、`docs`、每一片测试都成功，该跑的 Linux 容器矩阵也成功。改到 `app/`、`scripts/`、`UPGRADE.json`、`.github/workflows/ci.yml`，在 `release/**` 分支上或手动触发时才会跑 Linux 容器矩阵（Debian 12、Debian 13、Ubuntu 22.04、Ubuntu 24.04、Rocky 9、Fedora）。

## 容易看错的地方

- 合并请求不触发 CI；“推上去就有”的是 `ci/<名字>` 分支。
- 外部贡献者的工作流要先由维护者批准，不要点“批准并运行”：材料可以自带工作流文件。
- 分片数不手写，由耗时表自动算；耗时表只在有全量日志时按“耗时（从慢到快）”更新。
- 本地跑整份或多片不是这里的做法：本地只跑改动涉及的，全量由 CI 跑。
