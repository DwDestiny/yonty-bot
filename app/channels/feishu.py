"""飞书渠道对象：能力表，回复、往会话发、私聊主人、表情回应，以及卡片 JSON 拼装、菜单和按钮回调。

Input:  bridge 模块（host）；底层传输是 host 上的 lark、_lark_post、react、unreact（起 lark-cli 的只有那里）；菜单和按钮事件已经归一成字典；
        给人看的文字取 host.tasks.tr
        主人在次要应用下的编号缓存（cached_owner_ids）自己读、不绑服务，认发起人经渠道登记表的 extra_owner_ids 来问
Output: FeishuChannel；cached_owner_ids（主人各次要应用编号缓存里还能用的）；回复和提问的发送、改写；菜单点击、按钮点击的处理；事件来源、回放入口和按应用的角色编号；附件下载（file_refs、_quoted、_download、save_files）
Pos:    app/channels/ 的飞书实现。host.reply、session_key、is_owner、should_handle 是一行转发，落到这里（收不收、会话键、主人身份从基类的能力表来）；
        host 上的名字全部调用时现取，测试加载后替换仍能生效。读前文的实现还在 host.fetch_context（静默兜底棘轮登记着那个位置），这里只转发。
        往任务来源会话发（to_origin）仍经 host.reply：那是测试和假 IM 替换的公开入口。卡片 JSON 的拼装只放这里；上层经渠道能力和 ask/resolve 使用，不按渠道名分支。
        按名字起 lark-cli 的只有本模块的 lark_cli 一处（实际起在 base.im_cli）：服务里的发送和不在服务里的看门狗（tell_owner_standalone）都经它
        附件：消息里的文件、图片用 im +messages-resources-download 下到实例 inbox（经 host.lark，先机器人身份、下不了换主人的用户身份）；
        调用处给了前文里的被引用消息就用它，没给（成员直达这几条路）自己 mget 一次，只追这一层。被引用的有上限（QUOTED_MAX、ATTACH_MB），超了、没下到的写进 file_notes
"""

import importlib.util, sys   # i18n 包装助手用
def T(zh, *args):
    """人可见文案的机器包装，转调同目录（hooks/、channels/ 往一层）的 tr.py，语义见 tr.T；tr.py 不在旁边（钩子沙箱只拷了单文件）退回中文原文，不崩。"""
    d = os.path.dirname(os.path.abspath(__file__)); d = d if os.path.isfile(os.path.join(d, "tr.py")) else os.path.dirname(d); k = "yb_tr:" + d; m = sys.modules.get(k)
    if m is None: p = os.path.join(d, "tr.py"); s = importlib.util.spec_from_file_location(k, p) if os.path.isfile(p) else None; m = importlib.util.module_from_spec(s) if s else False; s and s.loader.exec_module(m); sys.modules[k] = m
    return m.T(zh, *args) if m else zh.format(*args) if args else zh


import copy
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid

from .base import Caps, Channel, CONFIG_PATH_KEYS, question_text, im_cli

# “更多”卡片的按钮：只放不带参数、可撤回的命令；带参数的和不可逆的不做按钮。
# 白名单写死在代码里，按钮回调只认这里有的命令，不信按钮值。按钮名最长 6 个汉字。
MENU_GROUPS = ((T('看事情'), {"/todo": "待办", "/tasks": "任务", "/schedules": T('定时任务'), "/status": "状态"}),
               (T('看人和项目'), {"/members": "成员", "/projects": "项目", "/team": T('团队')}),
               (T('其他'), {"/perms": T('权限请求'), "/usage": T('额度'), "/model": "模型", "/agents": T('程序版本'), "/help": T('全部命令')}))
MENU = {k: v for _, g in MENU_GROUPS for k, v in g.items()}
MENU_OTHERS = ("/tasks", "/help")   # 不是主人看到的
MENU_KEYS = ("members", "projects", "todo", "tasks", "more")
BTN_MAX, BTN_PER_ROW, FLEX = 6, 3, "flow"   # 按钮名字数上限；一排最多几个；窄屏的排法
ROSTER_MAX = 40       # 一张卡片最多放几个成员（项目）；超出改发文字
ROSTER_FULL = 12      # 不超过这么多个时每人写全；再多就每人一行
CARD_BYTES = 25000    # 飞书卡片整体约 30KB 上限：拼出来超过这个数也改发文字
TEXT_MAX = 2800       # 卡片里放文字的上限
PERM_CARD_CHARS = 6000   # 权限卡片正文超过这个数发文字，主人要看得到全部


def lark_cli(args, stdin=None, timeout=60):
    """起一条真 lark-cli 命令，按名字起它的入口只有这里（实际起在 base.im_cli）：服务里的发送经 host 的 lark 转到这里，
    服务不在时的看门狗（单独的进程，没有 bridge）也用它。"""
    return im_cli("lark-cli", args, stdin, timeout)


OWNER_IDS_CACHE = []   # [缓存文件的 (inode, 修改时间, 大小) 和配置签名, 那一版解析出的 (行, 配置指纹) 列表]：认发起人每轮巡检要跑很多遍，文件和配置都没变不重读；过没过期每次按当下的时间再算


def _section(cfg, key):
    """配置的一节：写 null（或写坏成非对象）按没写算。"""
    v = (cfg or {}).get(key)
    return v if isinstance(v, dict) else {}


def _owner_app_entries(cfg, root):
    """配置里的飞书应用 (名称, 配置里写的 app_id, 凭据文件路径)。名称、缺省凭据文件的写法同 bridge_channels.feishu_gateway_apps。"""
    entries = _section(_section(cfg, "channels"), "feishu").get("apps")
    if entries is None: entries = [{"name": "main", "credentials": os.path.join("state", "feishu-credentials.json")}]
    elif isinstance(entries, dict): entries = [entries]
    out = []
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        if not isinstance(e, dict): continue
        cred = str(e.get("credentials") or e.get("credentials_file") or "")
        path = os.path.expanduser(cred) if cred else ""
        if path and not os.path.isabs(path): path = os.path.join(root, path)
        out.append((str(e.get("name") or ("main" if i == 0 else f"app{i + 1}")), str(e.get("app_id") or ""), path))
    return out


def _owner_app_id(entry):
    """这个飞书应用有效的 app_id，同 feishu_gateway_apps：配置里写了就用它，不然用凭据文件里的；凭据文件读不出、没有密钥的按空算（凭据不可用的应用）。
    只在重建缓存时读凭据文件；读不出记一条日志（不带路径和凭据）。"""
    name, app_id, path = entry
    c = {}
    try:
        with open(path, encoding="utf-8") as f: c = json.load(f)
    except Exception as x:
        logging.getLogger("bridge").warning("feishu app %s credentials unreadable, owner open_id cache rows under it not trusted: %s", name, type(x).__name__)
    c = c if isinstance(c, dict) else {}
    return app_id or str(c.get("app_id") or "") if str(c.get("app_secret") or c.get("secret") or "") else ""


def cached_owner_ids(root, cfg, actor):
    """主人在各个飞书应用下的编号缓存（bridge_channels.feishu_owner_open_id 查到后写的 state/feishu-owner-open-ids.json）里还能用的：
    按这个应用现在的配置指纹（actor.feishu_owner_fp，和写缓存的那边同一个算）对得上、没满 7 天的。
    读不到、写坏了当没有——只影响“认不认得出主人”，认不出按非主人走。缓存键带上配置签名：改了主人的编号、换了应用或凭据文件，缓存立刻作废。
    内存缓存只省解析、不省过期判断：每次调用都按当下的时间把解析好的行再过一遍 7 天，文件一直没动、进程跑过了 7 天也不再认过期的编号。
    不绑服务：认发起人（tasks._requester_initiator 经渠道登记表的 extra_owner_ids）在命令行进程里也调。"""
    path = os.path.join(root, "state", "feishu-owner-open-ids.json")
    if not os.path.isfile(path): return []   # 还没有缓存：主人在次要应用下的编号还没查过
    sig = []
    for n, a, p in _owner_app_entries(cfg, root):
        cs = os.stat(p) if p and os.path.isfile(p) else None   # 凭据文件的身份：换了文件签名就变；没有凭据文件的应用记 None
        sig.append((n, a, cs and (cs.st_ino, cs.st_mtime_ns, cs.st_size)))
    cfg_sig = (actor.feishu_owner_fp(cfg, ""), tuple(sig))
    entries, d, err = None, None, ""
    try:
        st = os.stat(path)
        if OWNER_IDS_CACHE and OWNER_IDS_CACHE[0] == (st.st_ino, st.st_mtime_ns, st.st_size, cfg_sig): entries = OWNER_IDS_CACHE[1]
        else:
            with open(path, encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError) as e: err = type(e).__name__
    if err:
        logging.getLogger("bridge").warning("owner open_id cache unreadable, owner under secondary apps not recognized: %s", err)
        OWNER_IDS_CACHE[:] = []
        return []   # 认不出主人按非主人走：多问一次，不放行
    if entries is None:
        fp = {n: actor.feishu_owner_fp(cfg, _owner_app_id(x)) for x in _owner_app_entries(cfg, root) for n in [x[0]]}
        none = actor.feishu_owner_fp(cfg, "")
        rows = (d.get("apps") if isinstance(d, dict) and isinstance(d.get("apps"), dict) else {}) or {}
        entries = [(r, fp.get(str(app), none)) for app, r in rows.items()]
        OWNER_IDS_CACHE[:] = [(st.st_ino, st.st_mtime_ns, st.st_size, cfg_sig), entries]
    now = time.time()
    return sorted({str(r["open_id"]) for r, f in entries if actor.feishu_owner_cache_hit(r, f, now)})


class FeishuCardStream:
    """一条飞书 CardKit 流式回复：推着写累积文本，结束时先写最终全文再关流式。
    只在共享网关开着时用；任何一步不成，调用方退回原来的整条文字回复。
    首块随 stream_start 直接发出；之后的增量由单后台线程按最新优先合并推送，主控读流线程不被 HTTP 往返阻塞。"""

    THROTTLE_SECONDS, THROTTLE_CHARS, PART_BYTES = 0.3, 80, 22000
    DRAIN_TIMEOUT, WORKER_JOIN = 5.0, 1.0

    def __init__(self, channel, msg, in_thread=False):
        self.channel, self.msg, self.in_thread = channel, msg, in_thread
        self.host = channel.host
        self.stream_id = self.message_id = self.card_id = ""
        self.started = self.closed = self.failed = self.final_complete = False
        self.text, self.last_push, self.raw_len = "", 0.0, 0
        self._cv = threading.Condition()
        self._pending, self._worker = None, None   # 合并槽里最新的待推文本；单后台推送线程
        self._inflight, self._stop, self._epoch = 0, False, 0

    def _call(self, cmd, timeout=15):
        try:
            cmd = dict(cmd)
            cmd.setdefault("app", self.msg.get("feishu_app") or self.host.feishu_app_current())
            ok, data, err = self.host.feishu_gateway_call(cmd, timeout=timeout)
        except Exception as e:
            ok, data, err = False, None, str(e)
        if not ok:
            self.failed = True
            self.host.log.warning("feishu stream %s failed: %s", cmd.get("op"), (err or "")[:200])
        return ok, data or {}

    def _start(self, initial=""):
        if self.started or self.failed: return not self.failed
        cmd = {"op": "stream_start", "message_id": self.msg.get("message_id"), "chat_id": self.msg.get("chat_id"),
               "reply_in_thread": bool(self.in_thread), "text": initial or "", "uuid": ("fcbs-" + (self.msg.get("message_id") or "") + "-" + uuid.uuid4().hex[:6])[:50]}
        ok, data = self._call(cmd, timeout=10)
        if not ok: return False
        self.started = True
        self.stream_id = data.get("stream_id") or ""
        self.message_id = data.get("message_id") or ""
        self.card_id = data.get("card_id") or ""
        if initial:
            with self._cv:
                self.text, self.last_push = initial, time.monotonic()
        note = getattr(self.host, "stream_note", None)   # 登记开着的卡：服务重启后续跑能找到旧卡先关掉；card_id 给重启后的网关按实体关
        if callable(note) and self.stream_id: note(self.msg.get("message_id"), self.stream_id, self.msg.get("feishu_app") or "", card_id=self.card_id)
        return bool(self.stream_id)

    def _push_loop(self):
        """只有这一个后台线程：合并槽里永远只留最新一份待推文本，推流期间的新增量覆盖旧的，跳过过时中间帧。"""
        try:
            while True:
                with self._cv:
                    while not self._stop and self._pending is None:
                        self._cv.wait()
                    if self._pending is None:
                        return
                    if self.failed or self.closed:
                        self._pending = None
                        continue
                    visible = self._pending
                    self._pending = None
                    if visible == self.text:
                        continue
                    self._inflight += 1
                    epoch = self._epoch
                ok, _ = self._call({"op": "stream_push", "stream_id": self.stream_id, "content": visible}, timeout=10)
                now = time.monotonic()
                with self._cv:
                    self._inflight -= 1
                    if ok and epoch == self._epoch: self.text, self.last_push = visible, now
                    if not ok: self._pending = None
                    self._cv.notify_all()
        except Exception as e:
            self.host.log.warning("feishu stream push worker stopped: %s", e)
        finally:
            with self._cv:
                if self._worker is threading.current_thread(): self._worker = None
                self._inflight = 0
                self._cv.notify_all()

    def _queue_push(self, visible):
        with self._cv:
            self._pending = visible
            self._stop = False
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._push_loop, name="feishu-stream-push", daemon=True)
                self._worker.start()
            self._cv.notify_all()

    def _drain(self, flush_pending=True):
        """等后台推送收尾：默认先把合并槽里最新一帧推完再停，abort 传 False 丢掉没推的中间帧。
        超时仍在路上的旧推送回来时用 epoch 拦住它覆盖 self.text，后续同步推最终全文照样按同流顺序走。"""
        with self._cv:
            if not flush_pending: self._pending = None
            self._stop = True
            self._cv.notify_all()
            end = time.monotonic() + self.DRAIN_TIMEOUT
            while (self._inflight > 0 or (flush_pending and self._pending is not None and self._worker is not None and self._worker.is_alive())) and time.monotonic() < end:
                left = end - time.monotonic()
                if left <= 0: break
                self._cv.wait(left)
            self._epoch += 1
            self._pending = None
            worker = self._worker
            self._worker = None
        if worker is not None and worker is not threading.current_thread() and worker.is_alive():
            worker.join(timeout=self.WORKER_JOIN)

    def push(self, text, force=False):
        """推一段累积文本。第一次 push 直接把首块放进 stream_start 的 text（省一次 HTTP 往返）。
        之后的增量节流：距上次不到 300ms 且新增不到 80 字就先不推；非 force 只更新合并槽，由后台线程异步推最新快照；force 先等后台收尾并同步推。
        累积文本超过单张卡片的保守上限时，卡片里先停在上限前；剩余部分收尾时按原回复路径续发。"""
        text = self.channel.limit(text or "")
        if self.failed or self.closed or not text: return not self.failed
        if not self.started:
            visible = self.parts(text)[0]
            if not self._start(visible): return False
            self.raw_len = len(text)
            return True
        now = time.monotonic()
        if force: self._drain()
        if self.failed or self.closed: return False
        if not force and now - self.last_push < self.THROTTLE_SECONDS and len(text) - self.raw_len < self.THROTTLE_CHARS:
            return True
        visible = self.parts(text)[0]
        self.raw_len = len(text)
        if visible == self.text: return True
        if force:
            ok, _ = self._call({"op": "stream_push", "stream_id": self.stream_id, "content": visible}, timeout=10)
            if not ok: return False
            with self._cv:
                self._epoch += 1
                self.text, self.last_push = visible, now
            return True
        self._queue_push(visible)
        return True

    @classmethod
    def parts(cls, text):
        """按 UTF-8 字节数拆续发卡片，不切开一个字符。22000 字节给卡片外壳和转义留余量（飞书卡片约 30KB）。"""
        out, cur, size = [], [], 0
        for ch in text:
            n = len(ch.encode("utf-8"))
            if cur and size + n > cls.PART_BYTES:
                out.append("".join(cur)); cur, size = [], 0
            cur.append(ch); size += n
        out.append("".join(cur))
        return [x for x in out if x] or [""]

    def finish(self, result):
        """收尾成最终全文：文字规范化、@所有人和长度截断都走原来的 _text；超长按字节拆，后续部分按原回复路径续发。
        先等后台增量推送收尾，再同步把最终全文推进卡片并关流式。
        全文已推进卡片但关流式超时：重试关一次，关上了就算发出——卡片里已是全文，不能再整发一条。"""
        if self.failed or self.closed: return False   # 没拿过增量也在这里第一次开卡：收尾一次写满，不退成纯文字
        final = self.channel._text(result or "")
        parts = self.parts(final)
        if not self.push(parts[0], force=True): return False
        self._drain()
        self.final_complete = len(parts) == 1   # 只有单张卡片放得下全文时，关上以后才不用再按原路径补发
        ok, _ = self._call({"op": "stream_end", "stream_id": self.stream_id}, timeout=10)
        if not ok:
            self.failed = False   # 关流式超时不代表没关上：重试一次，成了照样算收尾
            ok, _ = self._call({"op": "stream_end", "stream_id": self.stream_id}, timeout=5)
            if not ok: return False
        self.closed = True
        self._unnote()
        plain_inline = getattr(getattr(self.host, "team", None), "plain_inline", None)
        for n, part in enumerate(parts[1:], 1):
            if plain_inline: part = plain_inline(part)   # 续发部分按原回复路径走，是纯文字投递
            if self.host.reply(self.msg, part, self.in_thread, key=f"stream{n}") is False: return False
        return self.message_id or True

    def abort(self):
        """这一轮中止或出错：先停后台增量推送（没推的中间帧直接丢掉），已经开了流式卡片就试着关掉，不让它一直转。
        刚才推失败不代表关流式也失败。返回最后是不是关上了。"""
        if self.started and not self.closed:
            self._drain(flush_pending=False)
            ok, _ = self._call({"op": "stream_end", "stream_id": self.stream_id}, timeout=5)
            self.closed = bool(ok)
            if self.closed: self._unnote()
        return bool(self.closed)

    def _unnote(self):
        note = getattr(self.host, "stream_unnote", None)
        if callable(note): note(self.msg.get("message_id"), self.stream_id)


class FeishuChannel(Channel):
    name = "feishu"
    id_kind = "open_id"
    caps = Caps(cards=True, card_update=True, reactions=True, typing="reaction", history=True,
                quote_by_id=True, topics=True, key_prefix="", addressed_only=False, fold=True,
                async_send=False, max_chars=18000, max_bytes=None, id_kind="open_id")

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self.caps.max_chars = getattr(host, "MAX_REPLY_CHARS", self.caps.max_chars)

    @classmethod
    def rules_bits(cls, tr, owner="", owner_id=""):
        return {"name": tr("channel.feishu"), "head": tr("head.feishu"),
                "dm": f"`lark-cli im +messages-send --as bot --user-id {owner_id} --text ...`"}   # 给主人发私信的一条命令，写进守则给主控看

    @property
    def owner_id(self):
        return getattr(self.host, "OWNER_OPEN_ID", "")

    def owner_id_for_app(self, app=""):
        """飞书 open_id 按应用隔离：主应用用顶层配置，次要应用用这项的 owner_open_id 或自动查到的缓存；查不到返回空。"""
        fn = getattr(self.host, "feishu_owner_open_id", None)
        return fn(app) if fn else self.owner_id

    def owner_ref(self, app=""):
        """@ 主人用的编号和实际投递同一条规则：次要应用下主人编号查不到时回主应用编号，不在文本里写空编号或错编号。"""
        fn = getattr(self.host, "feishu_owner_delivery", None)
        if fn:
            _app, open_id = fn(app or self.host.feishu_app_current())
        else:
            open_id = self.owner_id
        return self.mention(open_id, getattr(self.host, "OWNER_NAME", open_id))

    # 对外状态和配置：凭据文件路径与 app_secret 只留在服务里
    FEISHU_SAFE_KEYS = ("enabled", "cards", "stream_reply", "app_id", "credentials", "credentials_file", "domain", "transport", "gateway_fallback")

    def secret_keys(self):
        return tuple(dict.fromkeys(super().secret_keys() + ("app_secret", "encrypt_key", "verification_token")))

    def status_info(self):
        return {"connected": bool(getattr(self.host, "FEISHU_ON", False)),
                "transport": "gateway" if self.using_gateway() else "client"}

    def public_config(self):
        """对外只给开关、卡片、流式、传输和主人配没配；apps 里的凭据路径和 app_secret 一律不给。"""
        return {"enabled": bool(getattr(self.host, "FEISHU_ON", False)), "cards": bool(self.cfg.get("cards", True)),
                "stream_reply": bool(self.cfg.get("stream_reply", True)), "usingGateway": self.using_gateway(),
                "ownerConfigured": bool(self.owner_id)}

    def apply_configure(self, patch):
        """校验补丁；改了密钥就同步落盘到凭据文件（0600，保留文件里原有的别的键），密钥绝不写进 config.json。
        enabled 或密钥变了要重启服务才生效，restart_required 为真。"""
        cfg, secrets, _ = super().apply_configure(patch)
        extra = [k for k in cfg if k not in self.FEISHU_SAFE_KEYS]
        if extra: raise ValueError("unsupported feishu config key: " + ", ".join(sorted(extra)))
        if secrets: self._write_credentials(cfg, secrets)
        return cfg, secrets, bool(secrets) or "enabled" in cfg

    def _credentials_path(self, cfg):
        """这次要写的凭据文件（实例内相对路径）：补丁点名的 > 第一个应用的 > 网关缺省。"""
        rel = str(cfg.get("credentials") or cfg.get("credentials_file") or "")
        if not rel:
            apps = self.cfg.get("apps")
            first = apps[0] if isinstance(apps, list) and apps else (apps if isinstance(apps, dict) else {})
            rel = str((first or {}).get("credentials") or (first or {}).get("credentials_file") or "")
        return rel or os.path.join("state", "feishu-credentials.json")

    def _write_credentials(self, cfg, secrets):
        """合并写凭据文件：老文件里的 app_id、domain 和别的字段留下，只改补丁点名的密钥；写权限 0600。"""
        raw_root = str(getattr(self.host, "ROOT", "") or "")
        if not raw_root or not os.path.isdir(raw_root): raise ValueError("instance root is not available")
        root = os.path.realpath(raw_root)
        path = os.path.join(root, self._credentials_path(cfg))
        real = os.path.realpath(path)
        if real != root and not real.startswith(root + os.sep): raise ValueError("credentials path escapes the instance")
        fsio = getattr(getattr(self.host, "tasks", None), "fsio", None)
        if fsio is None: raise ValueError("state writer is not available")
        body = {}
        if os.path.isfile(real):
            body = json.loads(fsio.read(real))
            if not isinstance(body, dict): raise ValueError("credentials file is not an object")
        body.update({k: v for k, v in secrets.items()
                     if v is not None and str(k).lower() not in CONFIG_PATH_KEYS})
        for k in ("app_id", "domain"):
            if cfg.get(k): body[k] = cfg[k]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fsio.write(path, json.dumps(body, ensure_ascii=False, indent=1), mode=0o600)

    def loops(self):
        if not getattr(self.host, "FEISHU_ON", False): return []
        return [self.host.feishu_gateway_loop] if self.using_gateway() else [self.host.feishu_loop]

    def using_gateway(self):
        """本实例这次启动用不用共享网关。依赖或凭据不齐时退回旧的 lark-cli consume。"""
        fn = getattr(self.host, "feishu_gateway_available", None)
        return bool(fn and fn())

    @classmethod
    def event_sources(cls):
        """飞书事件形状的稳定来源名。网关和 lark-cli 的几个事件种类虽然进服务的路径不同，回放时都走对应公开入口。"""
        prefix = cls.name + "-"
        return {prefix + "gateway": "gateway", prefix + "lark-message": "message", prefix + "lark-card": "card",
                prefix + "lark-menu": "menu", prefix + "lark-task": "task"}

    def replay_entry(self, source):
        kind = type(self).event_sources().get(source)
        if kind == "gateway": return self.host.feishu_gateway_receive
        if kind == "message": return self.host.feishu_lark_message_event
        if kind in ("card", "menu", "task"):
            return lambda raw, kind=kind: self.host.feishu_lark_kind_event(raw, kind)
        return None

    def recording_roles(self, source, raw):
        """主人和机器人都按这条事件所属的飞书应用取；lookup=False 只在配置和已缓存结果里认，录制不联网补查。"""
        app = str((raw or {}).get("app") or (raw or {}).get("feishu_app") or "")
        return {"owner": self.host.feishu_owner_open_id(app, lookup=False), "bot": self.host.feishu_app_bot_id(app)}

    def replay_role_targets(self, raw):
        """回放实例里这条事件所属应用的主人、机器人编号。次要应用查不到主人时不能拿主应用的编号顶替；查询失败继续抛出。"""
        app = str((raw or {}).get("app") or (raw or {}).get("feishu_app") or "")
        main = str(self.host.feishu_gateway_default_app())
        owner = str(self.host.feishu_owner_open_id(app, lookup=False) or "")
        bot = str(self.host.feishu_app_bot_id(app) or "")
        if not owner and (not app or app == main): owner = str(getattr(self.host, "OWNER_OPEN_ID", "") or "")
        if not bot and (not app or app == main): bot = str(getattr(self.host, "BOT_OPEN_ID", "") or "")
        return {"owner": owner, "bot": bot}


    def addressed_to_bot(self, msg):
        """主应用照旧认实例的 bot_open_id；绑给成员的次要应用只按它自己的 bot_open_id 认 @。次要应用没配 bot_open_id 就认不出 @ 的是不是它，群里不进成员。"""
        if super().addressed_to_bot(msg): return True
        app = msg.get("feishu_app") or ""
        if msg.get("chat_type") == "p2p" or not app or not self.host.tasks.members.feishu_app_member(self.host.tasks._me(), app): return False
        bot = self.host.feishu_app_bot_id(app)
        return bool(bot) and any((m or {}).get("id") == bot for m in (msg.get("mentions") or []))

    def more_loops(self):
        """开了飞书任务（feishu_tasks）再收任务事件；排在各渠道的收消息线程之后。"""
        host = self.host
        if not getattr(host, "FEISHU_ON", False) or not getattr(host, "TASKS_ON", False): return []
        return [host.feishu_task_loop] if ((getattr(host, "CFG", {}) or {}).get("feishu_tasks") or {}).get("enabled") else []

    def extras(self):
        """只飞书有的功能的常驻线程：旁听（不带停止事件）、卡片按钮回调、菜单点击。"""
        host = self.host
        if not getattr(host, "FEISHU_ON", False): return []
        out = [(host.ambient_loop, False)] if host.AMB["enabled"] else []
        if self.cfg.get("cards", True) and not self.using_gateway(): out += [(host.card_loop, True), (host.menu_loop, True)]
        return out

    def normalize(self, raw):
        if raw is None: return None
        return dict(raw, channel=self.name)

    def session_key(self, msg):
        chat = msg.get("chat_id") or ""
        if msg.get("chat_type") == "p2p": return "p2p:" + chat
        if msg.get("thread_id") and msg.get("root_id"):
            return "grp:" + chat + ":" + str(msg.get("thread_id") or "")
        return "grp:" + chat

    def is_owner(self, msg):
        return bool(msg.get("sender_id")) and msg.get("sender_id") == self.owner_id_for_app(msg.get("feishu_app") or "")

    def fetch_context(self, msg, session):
        return self.host.fetch_context(msg, session)

    def user_name(self, user_id):
        return self.host.sender_name(user_id)

    # ---------- 附件 ----------
    FILE_KEYS = {"file": ("file_key", "file"), "image": ("image_key", "image")}   # 消息类型 →（正文里的资源键，下载时的类型）
    QUOTED_MAX, ATTACH_MB = 4, 30     # 被引用消息的附件最多几个；其中一个最多多大（MB），超过的不留

    def file_refs(self, m):
        """一条飞书消息带的附件：文件、图片两种消息各带一个资源，键和文件名在正文（JSON）里。返回 ([(资源键, 文件名, 下载类型)], 正文读不出来的原因)；没有附件是 ([], "")。"""
        hit = self.FILE_KEYS.get(m.get("message_type") or "")
        if not hit: return [], ""
        try: c = json.loads(m.get("content") or "")
        except ValueError as e: return [], f"content is not JSON ({e})"
        if not isinstance(c, dict) or not c.get(hit[0]): return [], "content has no " + hit[0]
        return [(str(c[hit[0]]), str(c.get("file_name") or hit[0]), hit[1])], ""

    def _quoted(self, msg):
        """这条消息回复/引用的那一条：成员直达这几条路没有前文可取，这里单独取一次。返回 (被引用的消息或 None, 取不到的原因)；没回复别人是 (None, "")。"""
        qid = msg.get("reply_to") or msg.get("parent_id")
        if not qid: return None, ""
        try:
            with self.host.use_feishu_app(msg.get("feishu_app")):
                r = self.host.lark(["im", "+messages-mget", "--message-ids", qid, "--as", self.host.CTX["read_as"], "--no-reactions"], timeout=30)
            got = json.loads(r.stdout)["data"].get("messages") or []
            return (got[0] if got else None), ("" if got else "message not found: " + str(qid))
        except Exception as e: return None, str(e)[:200]

    def _drop(self, path, rmdir=False):
        """删掉不该留下的东西（超过上限的附件、下载用的子目录），返回删不掉的原因，删掉了返回空串。"""
        try: (os.rmdir if rmdir else os.remove)(path); return ""
        except OSError as e: return str(e)

    def _download(self, mid, ref, private, n, tag, app=""):
        """起 lark-cli 把一个资源下到实例 inbox（主人私聊里的下到 inbox/private/，钩子会挡住别的会话去读），文件名前带上消息 ID，3 天后随 inbox 一起清。
        下到自己的子目录里再挪出来：同一条消息被两个人同时回复时不互相盖。机器人身份下不了换主人的用户身份再试一次。
        返回 (落盘路径, 没下到的原因)。"""
        host = self.host
        d = os.path.join(host.MEDIA_DIR, "private") if private else host.MEDIA_DIR
        try:
            os.makedirs(d, exist_ok=True)
            old = [x for x in os.listdir(d) if x.startswith(f"{mid}-{n}-")]   # 这个附件已经下过、还在 inbox 里：不重下
            if old: return os.path.join(d, old[0]), ""
            box = os.path.join(d, f".dl-{tag}-{n}"); os.makedirs(box)
        except OSError as e: return "", str(e)
        args = ["im", "+messages-resources-download", "--message-id", mid, "--file-key", ref[0], "--type", ref[2], "--output", box]
        with host.use_feishu_app(app):
            r = host.lark(args + ["--as", "bot"], timeout=180)
            if getattr(r, "returncode", 0) != 0 and (host.CTX or {}).get("read_as") not in ("", "bot"):
                r = host.lark(args + ["--as", host.CTX["read_as"]], timeout=180)
        try: new = [p for p in os.listdir(box) if os.path.isfile(os.path.join(box, p))]
        except OSError as e: return "", str(e)
        if getattr(r, "returncode", 0) != 0 or not new:
            return "", ((getattr(r, "stdout", "") + getattr(r, "stderr", ""))[-200:].strip() or host.tasks.tr("files.no_file"))
        src, name = os.path.join(box, new[0]), re.sub(r"[^\w.\u4e00-\u9fa5-]", "_", ref[1])[:80] or ref[0]   # 文件名里只留安全字符，跟企微网关一样
        dst = os.path.join(d, f"{mid}-{n}-{name}")
        try: os.replace(src, dst)
        except OSError: dst = src
        if left := self._drop(box, rmdir=True): self.host.log.warning("attachment download dir left in inbox: %s", left)
        return dst, ""

    def save_files(self, msg, quoted=None):
        """触发消息自己的附件、它回复/引用的那一条的附件（只这一层）都下到实例 inbox，和触发消息自己的一样登记进 msg["files"]。
        被引用的那条有上限：最多 QUOTED_MAX 个、其中一个不超过 ATTACH_MB MB；超了的、没下到的在 msg["file_notes"] 里写明，不悄悄少。"""
        tr, notes = self.host.tasks.tr, msg.setdefault("file_notes", [])
        files_app = msg.get("feishu_app") or ""
        q, why = (quoted, "") if quoted is not None else (msg.get("quoted"), "") if msg.get("quoted") else self._quoted(msg)
        own, why_own = self.file_refs(msg)
        refs, why_q = self.file_refs(q) if q else ([], "")
        files = list(msg.get("files") or [])
        for note in ([tr("files.quoted_unread", why=why)] if why else []) + ([tr("files.bad_content", why=why_own)] if why_own else []) \
                + ([tr("files.bad_content", why=why_q)] if why_q else []):
            notes.append(note)
        if len(refs) > self.QUOTED_MAX:
            notes.append(tr("files.quoted_over", n=len(refs), max=self.QUOTED_MAX)); refs = refs[:self.QUOTED_MAX]
        private = msg.get("chat_type") == "p2p" and self.is_owner(msg)   # 主人私聊里的附件和触发消息落在同一个地方：都在 inbox/private/
        limit = self.ATTACH_MB * 1024 * 1024
        own_mid = msg.get("message_id", "")
        for i, (mid, ref, mine) in enumerate([(own_mid, r, True) for r in own] + [(q.get("message_id", ""), r, False) for r in refs]):
            path, why = self._download(mid, ref, private, i, own_mid, app=files_app)
            if not path: notes.append(tr("files.own_failed" if mine else "files.quoted_failed", name=ref[1], why=why)); continue
            size = os.path.getsize(path)
            if not mine and size > limit:
                notes.append(tr("files.too_big", name=ref[1], mb=round(size / 1048576, 1), max=self.ATTACH_MB)
                             + (tr("files.not_removed", why=left) if (left := self._drop(path)) else "")); continue
            files.append(path)
        if files: msg["files"] = files
        return files

    def mention(self, user_id, name):
        return f'<at user_id="{user_id}">{name}</at>'

    def chat_is_private(self, chat_id):
        """这个聊天是不是私聊（按钮在群里被点，不能当成主人私聊里的操作）。"""
        try: info = json.loads(self.host.lark(["im", "chats", "get", "--as", "bot", "--params", json.dumps({"chat_id": chat_id})]).stdout or "{}").get("data") or {}
        except Exception: info = {}
        return info.get("chat_mode") == "p2p"

    def _text(self, text):
        """飞书回复的正文：空回复换一句提示、不许 @所有人、超长截断（提示接在截断处后面）。"""
        host = self.host
        text = text.strip() or host.tasks.tr("send.empty")
        text = host.no_at_all(text)
        if len(text) > host.MAX_REPLY_CHARS: text = text[:host.MAX_REPLY_CHARS] + "\n\n" + host.tasks.tr("send.too_long")
        return text

    def stream_reply(self, msg, in_thread=False):
        """这条消息能不能用 CardKit 流式回复。网关不在、配置关掉、依赖不齐都返回 None，调用方走原路径。"""
        host = self.host
        enabled = self.cfg.get("stream_reply", True)
        running = getattr(host, "feishu_gateway_running", None)
        if not enabled or not self.using_gateway() or not (running and running()): return None
        return FeishuCardStream(self, msg, in_thread)

    def reply(self, msg, text, in_thread=False, key=None):
        host, text = self.host, self._text(text)
        mid = msg.get("message_id") or ""
        if msg.get("reply_chat"):   # 5.0：卡片按钮合成的事件没有真消息 ID（card-xxx），回不了“回复”，按聊天 ID 发
            with host.use_feishu_app(msg.get("feishu_app")):
                return host._lark_post(["im", "+messages-send", "--as", "bot", "--chat-id", msg.get("reply_chat", ""), "--markdown", "-",
                                        "--idempotency-key", ("fcb-" + (key or "") + mid)[:50]], text)
        if not mid: return False   # 没有原消息号时不能走“回复”接口；往会话发由 to_origin 选 reply_chat
        args = ["im", "+messages-reply", "--as", "bot", "--message-id", mid, "--markdown", "-",
                "--idempotency-key", ("fcb-" + (key or "") + mid)[:50]]
        if in_thread: args.append("--reply-in-thread")
        with host.use_feishu_app(msg.get("feishu_app")):
            return host._lark_post(args, text)

    def to_origin(self, o, chat, text, key):
        """任务来源会话：有原消息引用回复它（原消息在话题里就回在话题里）；没有原消息按聊天发，连聊天都没有就私聊主人。"""
        if o.get("message_id"):
            return self.host.reply({"channel": self.name, "message_id": o.get("message_id", ""), "chat_id": chat, "feishu_app": o.get("feishu_app") or ""}, text, o.get("thread", False), key=key)
        if not chat: return self.to_owner(text, key)
        return self.host.reply({"channel": self.name, "message_id": "", "reply_chat": chat, "chat_id": chat, "feishu_app": o.get("feishu_app") or ""}, text, False, key=key)

    def send(self, chat_id, text, key=None):
        args = ["im", "+messages-send", "--as", "bot", "--chat-id", chat_id, "--markdown", "-"]
        if key: args += ["--idempotency-key", ("fcb-" + key)[:50]]
        return self.host._lark_post(args, text)

    def send_user(self, user_id, text, key=None):
        """私聊一个人（主人）：--user-id 发；key 是重发不重复的幂等键。返回值约定同 host.owner_post 的第二个值。"""
        args = ["im", "+messages-send", "--as", "bot", "--user-id", user_id, "--markdown", "-"] + (["--idempotency-key", ("fcb-" + key)[:50]] if key else [])
        return self.host._lark_post(args, text)

    def thinking_on(self, msg):
        with self.host.use_feishu_app(msg.get("feishu_app")):
            return self.host.react(msg.get("message_id", ""))

    def thinking_off(self, msg, handle):
        with self.host.use_feishu_app(msg.get("feishu_app")):
            return self.host.unreact(msg.get("message_id", ""), handle)

    def limit(self, text):
        return self.host.no_at_all(text)

    # ---------- 卡片的基础件 ----------
    def cards_on(self):
        """开了卡片（channels.feishu.cards，默认开）、飞书通着、回调的消费进程起来了。"""
        return bool(self.host.FEISHU_ON and self.host.CHANNELS.get("feishu", {}).get("cards", True) and self.host.CARD_READY["at"])

    def menu_off_line(self):
        """菜单事件没在开发者后台订阅：/status 里的一行提示，也是停止重连那条决策日志的理由。"""
        return self.host.tasks.tr("status.menu_unsubscribed", doc="docs/feishu-menu.md")

    def card_btn(self, text, value, kind="default"):
        """一个回调按钮。名字最长 6 个汉字：窄屏上再长也会被截。按钮值就是业务值，不夹带同步应答文案或规则键。"""
        return {"tag": "button", "text": {"tag": "plain_text", "content": text}, "type": kind,
                "behaviors": [{"type": "callback", "value": dict(value or {})}]}

    def btn_rows(self, btns, per=None):
        """把按钮排成行。所有带按钮的卡片都走它；flow 是窄屏一行放不下时整列换到下一行。"""
        per = per or BTN_PER_ROW
        return [{"tag": "column_set", "flex_mode": FLEX, "horizontal_spacing": "small",
                 "columns": [{"tag": "column", "width": "auto", "elements": [b]} for b in btns[i:i + per]]} for i in range(0, len(btns), per)]

    def _frame(self, title, els, template="blue"):
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": title}, "template": template}, "body": {"elements": els}}

    def _fits(self, card):
        return card if card is not None and len(json.dumps(card, ensure_ascii=False).encode()) <= CARD_BYTES else None

    def _md(self, text, small=False):
        return dict({"tag": "markdown", "content": text}, **({"text_size": "notation"} if small else {}))

    def _clip(self, text, n=TEXT_MAX):
        return text if len(text) <= n else text[:n] + T('\n……（太长了，用文字命令看全部）')

    def _processing_card(self, card):
        """同步应答里的“处理中”卡片：内容和原件一样，只把所有按钮禁用并标明处理中；不预先写成批准或拒绝。"""
        tip = self.host.tasks.tr("cardtoast.processing")
        def repl(x):
            if isinstance(x, list): return [repl(y) for y in x]
            if isinstance(x, dict):
                if x.get("tag") == "button":
                    y = copy.deepcopy(x)
                    y["disabled"] = True
                    y["disabled_tips"] = tip
                    return y
                return {k: repl(v) for k, v in x.items()}
            return x
        return repl(copy.deepcopy(card))

    def _has_perm_button(self, x):
        """这张卡片里有没有权限按钮。只有权限卡的同步应答把按钮置成处理中：菜单、对话和 Agent 更新卡没有后续延时更新，禁用了就恢复不回来。"""
        if isinstance(x, list): return any(self._has_perm_button(y) for y in x)
        if isinstance(x, dict):
            v = x.get("value")
            if isinstance(v, dict) and v.get("perm"): return True
            return any(self._has_perm_button(y) for y in x.values())
        return False

    def _gateway_card_rules(self, mid, card):
        """这张卡片在网关里的同步应答，按消息 ID 另存：中性 toast；权限卡再把按钮置成处理中。按钮值里不夹带规则键。"""
        if not mid or not self.host.feishu_gateway_running(): return
        toast = self.host.tasks.tr("cardtoast.processing")
        cmd = {"op": "card_rule", "key": mid, "toast": toast}
        if self._has_perm_button(card): cmd["card"] = self._processing_card(card)
        self.host.feishu_gateway_call(cmd, timeout=5)

    def card_send(self, card, open_id=None, chat_id=None, app=None):
        """发一张卡片，返回消息 ID；没发出去返回空。拿到消息 ID 后把原件留在内存里，并给网关登记这张卡片的同步应答。"""
        send_app = app
        if not chat_id and not open_id:
            send_app, open_id = self.host.feishu_owner_delivery(app or self.host.feishu_app_current())
            if not open_id: return ""
        to = ["--chat-id", chat_id] if chat_id else ["--user-id", open_id]
        with self.host.use_feishu_app(send_app):
            r = self.host.lark(["im", "+messages-send", "--as", "bot", *to, "--msg-type", "interactive", "--content", json.dumps(card, ensure_ascii=False)])
        try: mid = json.loads(r.stdout)["data"]["message_id"]
        except Exception:
            self.host.log.warning("card not sent: %s", (getattr(r, "stdout", "") + getattr(r, "stderr", ""))[-300:]); return ""
        if mid:
            cards = getattr(self.host, "FEISHU_CARDS", None)
            if cards is not None:
                cards[mid] = copy.deepcopy(card)
                while len(cards) > 500: cards.pop(next(iter(cards)))
            self._gateway_card_rules(mid, card)
        return mid

    def card_update(self, mid, card):
        token = (self.host.FEISHU_CARD_TOKENS or {}).get(mid) if getattr(self.host, "FEISHU_CARD_TOKENS", None) is not None else ""
        app = ((self.host.FEISHU_CARD_TOKEN_APPS or {}).get(mid) if getattr(self.host, "FEISHU_CARD_TOKEN_APPS", None) is not None else "")
        if token and self.host.feishu_gateway_running() and self.host.feishu_gateway_card_update(token, card, **({"app": app} if app else {})):
            ok = True
        else:
            with self.host.use_feishu_app(app):
                r = self.host.lark(["api", "PATCH", f"/open-apis/im/v1/messages/{mid}", "--as", "bot", "--data", json.dumps({"content": json.dumps(card, ensure_ascii=False)}, ensure_ascii=False)])
            ok = getattr(r, "returncode", 1) == 0
            if not ok: self.host.log.warning("card not updated: %s", (getattr(r, "stdout", "") + getattr(r, "stderr", ""))[-300:])
        if ok and getattr(self.host, "FEISHU_CARDS", None) is not None: self.host.FEISHU_CARDS[mid] = copy.deepcopy(card)   # “原样”跟着最近一次成功更新走：定完以后再被误点，恢复的是结果卡，不退回待批卡
        return ok

    # ---------- 提问 ----------
    def perm_card(self, x, state=""):
        """权限请求的卡片。state：空是等你定；不然是定了以后的结果一行（按钮去掉；超时的留着按钮能补批）。"""
        tmpl = {"": "orange", "expired": "grey", "allowed": "green", "denied": "red"}.get(x["status"] if state else "", "blue")
        body = [{"tag": "markdown", "content": "\n".join(x["lines"]) or " "}]   # 不截：长的 perm_send 改发文字
        if state: body.append({"tag": "markdown", "content": f"**{state}**"})
        if not state or x["status"] == "expired":
            v = lambda c: {"perm": x["id"], "c": c, "n": x.get("nonce", "")}
            P, tk = self.host.tasks._mod('perms'), self.host.tasks._me()
            btns = [self.card_btn(P.choice_label(tk, "once"), v("once"), "primary")] + ([self.card_btn(P.choice_label(tk, "always"), v("always"))] if x["can_always"] else []) + [self.card_btn(P.choice_label(tk, "deny"), v("deny"), "danger")]
            body.extend(self.btn_rows(btns))
            tip = self.host.tasks.tr("perms.card_always_tip", subject=P.subject_label(tk, x['subject'])) if x["can_always"] else ""
            cmd = lambda verb: self.host.tasks.present.approval_cmd(verb, x["id"])
            tip += self.host.tasks.tr("perms.card_button_fallback", allow=cmd('allow'), always=(self.host.tasks.tr("perms.card_always_cmd", always=cmd('always')) if x["can_always"] else ""), deny=cmd('deny'))
            body.append({"tag": "markdown", "content": tip, "text_size": "notation"})
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": self.host.tasks.tr("perms.card_title", id=x["id"], kind=self.host.tasks._mod('perms').kind_label(self.host.tasks._me(), x["kind"]))}, "subtitle": {"tag": "plain_text", "content": x["title"][:60]},
                           "template": tmpl},
                "body": {"elements": body}}

    def _card(self, q, state_line=""):
        """一个提问的卡片。权限请求按迁移前的权限卡片逐字节拼；其余提问用中立字段拼。"""
        if q.get("kind") == "perm" and isinstance(q.get("data"), dict):
            return self.perm_card(q["data"], state_line)
        rows = (q.get("data") or {}).get("rows")
        if q.get("kind") == "members": return self.members_card(rows)
        if q.get("kind") == "projects": return self.projects_card(rows)
        if q.get("kind") == "agents_update": return self.agents_view_card(rows)
        if q.get("kind") == "more": return self.more_card(bool((q.get("data") or {}).get("owner")))
        body = [{"tag": "markdown", "content": "\n".join(q.get("body") or []) or " "}]
        if state_line: body.append({"tag": "markdown", "content": "**" + state_line + "**"})
        if not state_line:
            body += self.btn_rows([self.card_btn(x.get("label", ""), x.get("value") or {}, x.get("kind") or "default")
                                   for x in q.get("options") or []])
        if q.get("hint"): body.append({"tag": "markdown", "content": q["hint"], "text_size": "notation"})
        template = {"info": "blue", "warn": "orange", "ok": "green", "danger": "red", "neutral": "grey"}.get(q.get("tone"), "blue")
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": q.get("title", "")}, "template": template},
                "body": {"elements": body}}

    def question_card(self, q, state_line=""):
        return self._fits(self._card(q, state_line))

    def can_card(self, q):
        """这条提问现在能不能发卡片：渠道支持、回调进程在、权限正文和整卡都不超限。"""
        if not self.caps.cards or not self.cards_on(): return False
        if q.get("kind") == "perm" and len("\n".join(q.get("body") or [])) > PERM_CARD_CHARS: return False
        return self.question_card(q) is not None

    def roster_card_companion(self):
        return True

    def ask(self, q, to, key=None):
        if (to or {}).get("owner"):
            app, open_id = self.host.feishu_owner_delivery(self.host.feishu_app_current())
            if not open_id: return {"how": "failed", "mid": None, "channel": self.name}
            with self.host.use_feishu_app(app):
                return self.ask(q, dict(to or {}, owner=False, user_id=open_id), key=key)
        to = self._question_target(to)
        if self.can_card(q):
            mid = self.card_send(self._card(q), open_id=to.get("user_id"), chat_id=to.get("chat_id"))
            if mid: return {"how": "card", "mid": mid, "channel": self.name}
        if q.get("fallback") is False: return {"how": "failed", "mid": None, "channel": self.name}
        mid = self._send_text(question_text(q), to, key=key)
        return {"how": "text" if mid is not False else "failed", "mid": mid if isinstance(mid, str) else None, "channel": self.name}

    def resolve(self, q, mid, state_line):
        if not self.caps.card_update: return False
        return bool(self.card_update(mid, self._card(q, state_line)))

    # ---------- 菜单和纯展示卡片 ----------
    def question_options(self, kind, data=None):
        """一种展示提问的中立按钮。飞书卡片仍按迁移前的 JSON 拼；fake 这类中立渠道直接把同一份按钮记进提问。"""
        if kind == "more":
            owner = bool((data or {}).get("owner"))
            return [{"label": v, "kind": "default", "value": {"cmd": k}}
                    for _, g in MENU_GROUPS for k, v in g.items() if owner or k in MENU_OTHERS]
        rows = (data or {}).get("rows")
        if kind == "agents_update":
            rows = self.host.agents_card() if rows is None else rows
            return [{"label": r["button"], "kind": "primary", "value": {"agent_update": r["name"]}}
                    for r in rows if r["button"]]
        if kind == "members":
            rows = self.host.members_facts() if rows is None else rows
            return [{"label": T('对话'), "kind": "primary", "value": {"talk": f["name"]}} for f in rows]
        if kind == "projects":
            rows = self.host.projects_facts() if rows is None else rows
            return [{"label": T('找负责人'), "kind": "default", "value": {"talk": p["lead_name"]}}
                    for p in rows if p["lead_name"]]
        return []

    def more_card(self, owner):
        """“更多”卡片：现有的无参命令做成按钮，分组排；非主人只有 /tasks 和 /help。"""
        els = []
        for name, g in MENU_GROUPS:
            btns = [self.card_btn(v, {"cmd": k}) for k, v in g.items() if owner or k in MENU_OTHERS]
            if btns: els += [{"tag": "markdown", "content": f"**{name}**"}] + self.btn_rows(btns)
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": T('常用命令')}, "template": "blue"},
                "body": {"elements": els + [{"tag": "markdown", "content": T('也可以直接打字发命令，/help 看全部。'), "text_size": "notation"}]}}

    def agents_view_card(self, rows=None):
        """“Agent 程序”卡片：有新版、能更新的那家下面带一个“更新”按钮。没有哪家能更新就返回 None。rows 是调用处已经取好的程序清单。"""
        rows = self.host.agents_card() if rows is None else rows
        if not any(r["button"] for r in rows): return None
        opts = {o["value"]["agent_update"]: o for o in self.question_options("agents_update", {"rows": rows})}
        els = []
        for r in rows:
            els.append({"tag": "markdown", "content": r["text"]})
            if r["button"]:
                o = opts[r["name"]]
                els += self.btn_rows([self.card_btn(o["label"], o["value"], o["kind"])])
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": T('Agent 程序有新版')}, "template": "blue"},
                "body": {"elements": els + [{"tag": "markdown", "content": T('点“更新”就装，装完自动自检；也可以发 /agents update 名字。'), "text_size": "notation"}]}}

    def members_card(self, fs=None):
        """成员卡片：按项目分组，每人一块和一个“对话”按钮。没有成员、超过上限或卡片太大返回 None。fs 是调用处已经取好的名单。"""
        fs = self.host.members_facts() if fs is None else fs
        if not fs or len(fs) > ROSTER_MAX: return None
        els, proj, full = [], None, len(fs) <= ROSTER_FULL
        opts = {o["value"]["talk"]: o for o in self.question_options("members", {"rows": fs})}
        for f in fs:
            if f["project"] != proj: proj = f["project"]; els.append(self._md(T('**项目 {0}**', proj or T('（没挂项目）'))))
            head = f"**{f['name']}**" + (f"「{f['title']}」" if f["title"] else "")
            hint = (f["hint_card"] or "") if full and f.get("hint_card") else ("\n" + f["hint_card"].strip() if f.get("hint_card") else "")
            bot = ("\n" + self.host.tasks.tr("members.bot_line" if f.get("feishu_app_available") else "members.bot_line_unavailable", app=f["feishu_app"])) if f.get("feishu_app") and full else ""
            jn = T('、').join(f["aliases"]) if f.get("aliases") else ""
            al = (self.host.tasks.tr("members.aliases_detail", aliases=jn) if full else self.host.tasks.tr("members.aliases_row", aliases=jn)) if jn else ""
            al = al if full or not al else (" · " + al.strip("；; ").strip())   # 紧凑行别名跟在“ · ”后：去掉行首的分号和空格
            els.append(self._md(head + (T('\n{0}\n{1}\n现在：{2}', f['intro'], f['scope'], f['now']) if full else f" · {f['now']}") + bot + (("\n" if full else " · ") + T('目标待补') if f["goal_todo"] else "") + hint + al))
            o = opts[f["name"]]
            els += self.btn_rows([self.card_btn(o["label"], o["value"], o["kind"])])
        els.append(self._md(self.host.tasks.tr("menu.members_footer") + ("" if full else self.host.tasks.tr("menu.members_full")), True))
        return self._fits(self._frame(T('成员（{0}）', len(fs)), els))

    def projects_card(self, ps=None):
        """项目卡片：每个项目的主负责人、成员数、在跑几个；有主负责人的带“找负责人”按钮。ps 是调用处已经取好的项目清单。"""
        ps = self.host.projects_facts() if ps is None else ps
        if not ps or len(ps) > ROSTER_MAX: return None
        els = []
        opts = {o["value"]["talk"]: o for o in self.question_options("projects", {"rows": ps})}
        for p in ps:
            els.append(self._md(f"**{p['name']}**\n" + (T('主负责人：{0}', p['lead_name']) if p["lead_name"] else T('还没有主负责人')) + T('；成员 {0} 个；在跑 {1} 个', p['member_count'], p['running'])))
            if p["lead_name"]:
                o = opts[p["lead_name"]]
                els += self.btn_rows([self.card_btn(o["label"], o["value"], o["kind"])])
        return self._fits(self._frame(T('项目（{0}）', len(ps)), els))

    def todo_card(self):
        """等我处理的事，带 /perms、/tasks 两个跳转按钮。"""
        need = self.host.need_list()
        return self._frame(T('待办（{0}）', len(need)) if need else "待办", [self._md(self._clip(self.host.need_text(need)))] + self.btn_rows([self.card_btn(T('权限请求'), {"cmd": "/perms"}), self.card_btn("任务", {"cmd": "/tasks"})]),
                           "orange" if need else "green")

    def _menu_actor(self, who, app=""):
        """点菜单的人在服务眼里的身份（app/actor.py）：是不是主人按他点的那个飞书应用问，不拿主应用的编号当别的应用下的主人。"""
        return self.host.actor.actor_of({"channel": self.name, "chat_id": "", "sender_id": who, "feishu_app": app}, channel_of_fn=lambda _ev: self)

    def menu_tasks(self, who, app=""):
        """这个人能看的任务：和 /tasks 同一个口径（host.can_see → actor.can_show）——主人看全部；别人看自己最初发起的，含成员转手、拆派出去的子任务。"""
        ev = {"channel": self.name, "chat_id": "", "sender_id": who, "feishu_app": app}
        seen, _pool, _by = self.host.visible_pool(ev)
        return seen

    def tasks_card(self, who, app=""):
        owner = self._menu_actor(who, app)["owner"]
        btns = ([self.card_btn("待办", {"cmd": "/todo"}), self.card_btn(T('定时任务'), {"cmd": "/schedules"})] if owner else []) + [self.card_btn(T('全部命令'), {"cmd": "/help"})]
        return self._frame("任务", [self._md(self._clip(self.host.tasks_text(self.menu_tasks(who, app))))] + self.btn_rows(btns))

    def talk_card(self, name, until=None, title=""):
        """点了“对话”以后的确认卡片：对话对象、几点前不说话就过期、“回到主控”按钮。"""
        t = f"{name}" + (T('（{0}）', title) if title else "")
        tail = self.host.tasks.tr("menu.talk_until", until=self.host.tasks.present.fmt_time(until, self.host.tasks.LANG, cfg=self.host.tasks.CFG)) if until else ""
        return self._frame(T('对话中'), [self._md(self.host.tasks.tr("menu.talk_card", name=t, until=tail))]
                           + self.btn_rows([self.card_btn(T('回到主控'), {"back": 1}, "primary")]), "green")

    def talk_done_card(self, line):
        return self._frame(T('对话中'), [self._md(line)], "grey")

    def _say_chat(self, chat, text):
        return self.host._lark_post(["im", "+messages-send", "--as", "bot", "--chat-id", chat, "--markdown", "-"], text)

    def menu_send(self, who, card, text):
        """发给点菜单的人：卡片的按钮要回调进程在才有用，不在就发同内容的文字。菜单事件没有聊天 ID，按 open_id 发。"""
        if card and self.cards_on() and self.card_send(card, open_id=who): return True
        return bool(self.host._lark_post(["im", "+messages-send", "--as", "bot", "--user-id", who, "--markdown", "-"], self.host.no_at_all(text)))

    def menu_handle(self, ev):
        """一次菜单点击。同一个 event_id 只办一次；不认识的 event_key 记日志不回；别人只回他自己能看的任务。"""
        self.host.TL.feishu_app = ev.get("feishu_app") or ""
        key, who, eid = ev.get("event_key") or "", ev.get("operator_id") or ev.get("operator_open_id") or "", ev.get("event_id") or ""
        if not key or not who: return
        if eid:
            if eid in self.host.MENU_SEEN: return
            self.host.MENU_SEEN.append(eid); del self.host.MENU_SEEN[:-200]
        if key not in MENU_KEYS: self.host.log.warning("menu key ignored: %r", key); return
        app = ev.get("feishu_app") or ""
        owner = self._menu_actor(who, app)["owner"]
        if key == "more": return self.menu_send(who, self.more_card(owner), self.host.help_text({"channel": self.name, "chat_type": "p2p", "sender_id": who, "feishu_app": app}, owner))
        if not owner or key == "tasks":
            return self.menu_send(who, self.tasks_card(who, app), self.host.tasks_text(self.menu_tasks(who, app)))
        if key == "members":
            fs = self.host.members_facts()
            return self.menu_send(who, self.members_card(fs), self.host.members_text(fs))
        if key == "projects":
            ps = self.host.projects_facts()
            return self.menu_send(who, self.projects_card(ps), self.host.projects_text(ps))
        return self.menu_send(who, self.todo_card(), self.host.need_text(self.host.need_list()))

    def talk_click(self, v, chat, ev):
        """卡片按钮：{"talk": 成员名} 设“对话中”并回确认卡片；{"back": 1} 回主控。调用方已核过是主人在私聊里点的。"""
        key = self.host.session_key({"channel": self.name, "chat_type": "p2p", "chat_id": chat})
        if v.get("back"):
            was = self.host.talk_get(key); self.host.talk_clear(key)
            line = self.host.tasks.tr("talk.back", name=self.host.tasks.members.name_of(self.host.tasks._me(), was)) if was else self.host.tasks.tr("talk.back_none")
            if ev.get("message_id") and self.cards_on() and self.card_update(ev.get("message_id", ""), self.talk_done_card(line)): return
            self._say_chat(chat, line)
            return
        name = str(v.get("talk") or "")
        err = self.host.talk_set(key, name)
        if err: self._say_chat(chat, T('没设成：{0}。', err)); return
        who = self.host.talk_get(key)
        self.host.tasks.decide(T('对话中'), member=who, why=T('卡片按钮'))
        m = self.host.tasks.members.get(self.host.tasks._me(), who) or {}
        shown = self.host.tasks.members.name_of(self.host.tasks._me(), who)
        if self.cards_on() and self.card_send(self.talk_card(shown, self.host.talk_until(key), m.get("title") or ""), chat_id=chat): return
        self._say_chat(chat, self.host.tasks.tr("talk.enter", name=shown))

    # ---------- 按钮回调 ----------
    def _restore_perm_click(self, ev, x, who, stale=False):
        """没通过主人/随机码核对的权限点击：有回调 token 就把卡片延时更新回原样。延时更新接口不能带 toast，改用私聊文字告诉点的人。"""
        if ev.get("channel") != self.name or not ev.get("callback_token"): return
        mid = ev.get("message_id") or ""
        original = ((getattr(self.host, "FEISHU_CARDS", None) or {}).get(mid))
        if original is None and x: original = self.perm_card(x)
        if original is not None and self.host.feishu_gateway_running():
            self.host.feishu_gateway_card_update(ev["callback_token"], copy.deepcopy(original))
        try: self.send_user(who, self.host.tasks.tr("cardtoast.perm_stale" if stale else "cardtoast.owner_only"))
        except Exception: self.host.log.exception("permission click notice failed")

    def card_handle(self, ev):
        """一次按钮点击。权限按钮只认主人本人按的、随机码对得上的；菜单按钮按点的人的身份、在卡片所在的聊天里当作他发了那条命令。"""
        self.host.TL.feishu_app = ev.get("feishu_app") or ""
        try: v = json.loads(ev.get("action_value") or "{}")
        except ValueError: return
        who, chat = ev.get("operator_id") or "", ev.get("chat_id") or ""
        if not isinstance(v, dict) or not who: return
        if ev.get("message_id") and ev.get("callback_token") and getattr(self.host, "FEISHU_CARD_TOKENS", None) is not None:
            self.host.FEISHU_CARD_TOKENS[ev.get("message_id", "")] = ev["callback_token"]
            while len(self.host.FEISHU_CARD_TOKENS) > 500: self.host.FEISHU_CARD_TOKENS.pop(next(iter(self.host.FEISHU_CARD_TOKENS)))
        ch = self.host.channels.of(ev) if getattr(self.host, "channels", None) is not None else self
        owner_id = ch.owner_id_for_app(ev.get("feishu_app") or "")
        if v.get("perm"):
            tk = self.host.tasks._me()
            x = self.host.tasks._mod("perms").get(tk, str(v["perm"]))
            if who != owner_id or not x or not x.get("nonce") or v.get("n") != x["nonce"] or v.get("c") not in self.host.tasks._mod("perms").CHOICES:
                self.host.log.warning("card click ignored: %s by %s", v.get("perm"), who[-6:])
                self._restore_perm_click(ev, x, who, stale=who == owner_id)
                return
            msg = self.host.perm_decide(x["id"], v["c"], self.host.OWNER_NAME)
            self.host.owner_post(ch.name, msg, "perm-c-" + x["id"] + v["c"] + "-" + str(ev.get("event_id") or secrets.token_hex(6))[-12:], **({"app": ev.get("feishu_app")} if ev.get("feishu_app") else {}))
            return
        if v.get("talk") or v.get("back"):
            if who != owner_id or not chat or not ch.chat_is_private(chat): self.host.log.warning("talk click ignored by %s", who[-6:]); return
            return self.talk_click(v, chat, ev)
        if v.get("agent_update"):
            if who != owner_id or not chat or not ch.chat_is_private(chat): self.host.log.warning("agent update click ignored by %s", who[-6:]); return
            _, msg = self.host.agents_update(str(v["agent_update"]))
            self.host.owner_post(ch.name, msg, "agents-c-" + str(ev.get("event_id") or secrets.token_hex(6))[-12:], **({"app": ev.get("feishu_app")} if ev.get("feishu_app") else {}))
            return
        cmd = v.get("cmd")
        if cmd in MENU and chat:
            if not ch.chat_is_private(chat): return   # 菜单卡片只发在私聊里；群里照旧 @我 打字
            self.host.dispatch({"channel": ch.name, "feishu_app": ev.get("feishu_app") or "", "chat_id": chat, "chat_type": "p2p", "message_id": "card-" + (ev.get("event_id") or secrets.token_hex(6)),
                                "reply_chat": chat,
                                "message_type": "text", "content": cmd, "create_time": str(int(time.time() * 1000)), "sender_id": who, "sender_type": "user"})

    def ext_ambient(self):
        return True

    def ext_task_sync(self):
        return True

    def ext_menu(self):
        return True

    @staticmethod
    def tell_owner_standalone(cfg, msg):
        """服务进程不在时提醒主人（定时器起的看门狗）：飞书能在服务外单独发，按主人的 open_id 发一条文字。没配主人返回 False；
        发出去了（lark-cli 退出码 0）才返回 True：发不成返回 False，看门狗不记“提醒过”，去试另一个启用的渠道，都不成下一拍再试。"""
        uid = (cfg or {}).get("owner_open_id")
        if not uid: return False
        return lark_cli(["im", "+messages-send", "--as", "bot", "--user-id", uid, "--text", msg]).returncode == 0
