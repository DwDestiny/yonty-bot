# 安装和升级前的系统前提预检

> 1.1.0 · 2026-12-19 · 维护：Yonty Bot contributors
<!-- covers: sysreq, tzdata-bwrap, node-warning -->

## 子功能

- `scripts/setup.py`、`scripts/scaffold.py` 和 `/upgrade` 开工前先查系统前提（app/sysreq.py）：Python 不低于 3.9；Linux 上 `git`、`bwrap`、`systemd-run` 在 PATH（只认绝对路径项）；系统 tzdata 可用
- 缺了或太旧：一开始就用一句话说清缺什么、按 Debian/Ubuntu 或 Rocky/Fedora 怎么装，不生成到一半或升级后才坏
- Node 不挡：缺了或低于 18 只警告（退回 lark-cli），不拦安装和升级

## 怎么到这里（用户的角度）

- 新装一台机器跑 `python3 scripts/setup.py` 或升级时 `/upgrade`：缺前提会在最开始看到一行说明和装法，而不是半天之后服务起不来

## 用 ctl 怎么操作

预检在安装/升级路径上，不在运行中的实例里；ctl 实例本身能生成出来就说明这台机器前提齐全。直接验预检：

```bash
# 机器前提齐全时，给空实例目录生成能走完（不连 npm）。样例配置先填两个占位的 open_id（scaffold 对没填的另有一条拒）
mkdir -p _tmp/verify/sysreq-inst && cp app/config.example.json _tmp/verify/sysreq-inst/config.json
python3 -c "import json; p='_tmp/verify/sysreq-inst/config.json'; c=json.load(open(p)); c.update(owner_open_id='ou_demo', bot_open_id='ou_bot'); json.dump(c, open(p,'w'), ensure_ascii=False)"
python3 scripts/scaffold.py _tmp/verify/sysreq-inst --no-npm && echo scaffold-ok

# 预检本身的注入测试（缺 tzdata/bwrap/低版本 Python 的判定）：
python3 -m unittest -v \
  tests.test_sysreq.SysreqTest.test_missing_bwrap_health_hint_follows_the_distro \
  tests.test_sysreq.SysreqTest.test_setup_first_step_missing_tzdata_blocks_immediately \
  tests.test_sysreq.SysreqTest.test_python_too_old_sentence_says_minimum_and_how_to_install \
  tests.test_sysreq.SysreqTest.test_old_node_is_only_a_warning_when_node_is_present
```

看到这些才算好的：

- 前提齐全的机器上 scaffold 走完（打印 `scaffold-ok`），实例目录里生成 bridge.py、tasks.py、hooks/
- 上述点名用例全绿：缺 tzdata、缺 bwrap、Python 3.8 都被拦且说明里带装法；Node 缺失只警告不挡

## 容易看错的地方

- Node 不在拦截列表：它只影响飞书共享网关这类可选件，缺了退回 lark-cli。看到 node 警告不等于装不上。
- scaffold 生成前 config.json 里写错的时区名也在生成时被拦（对照系统 tzdata），这条和预检是两处，别混。
