"""Codeup 适配器：远端地址、个人令牌文件和云效 OpenAPI 的 changeRequests 形状。

Input:  Codeup 远端 URL、实例配置 platforms.codeup / 旧键 tasks.codeup_token、合并请求参数
Output: RepoRef、MergeRequest、MRInfo（合并请求此刻的样子，含源分支的实时头提交）、凭据路径声明、按编号取合并请求代码的引用（review_ref）、
        取仓库时带本机令牌的声明（#313：只给 https://codeup.aliyun.com 带，用户名 platforms.codeup.git_user 缺省 oauth2，令牌读 token_path）；评审事件、CI 和云端克隆能力按现状为无
Pos:    app/platforms/ 的平台适配器。建合并请求、查合并请求分支由 tasks_finish / fetch 走这里（MR-C2）：先 GET repository，再 POST changeRequests，只建草稿
        查合并请求此刻的样子（mr_info：GetChangeRequest + GetBranch）和合并（merge_mr：头提交、目标分支双重校验，草稿先转正）由受控合并通道走这里（6.14.0）
"""

import http.client
import inspect
import json
import logging
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .base import Caps, LOOKUP_TO_MERGE, MRInfo, MRLink, MergeRequest, MrLookupError, MrMergeError, Platform, RepoRef, is_local, tr

DEFAULT_TOKEN = "~/.config/codeup/token"
DEFAULT_API = "https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations"
# 本地裸仓库的路径（可带 file://），目录是 …/codeup.aliyun.com/<org>/<repo>：测试和离线替身按 GitHub 镜像同一套认法
MIRROR = re.compile(r"^(?:file://)?(?:.*/)?codeup\.aliyun\.com/([^/\s]+/[^/\s]+?)(?:\.git)?/?$", re.I)
TIMEOUT = 30   # 接口和代理的等回话时间；测试把它调小，测真超时，不测写死的等待

# 按域代理（platforms.codeup.proxy）的人话诊断：文案在 app/texts/core_ops.json，按实例语言经 tr() 取；
# 只说原因和配置项：代理地址里可能有账号密码，令牌也不能跟着出去。
PROXY_KEYS = {
    "invalid": "platform.codeup.proxy_invalid",
    "unreachable": "platform.codeup.proxy_unreachable",
    "target_unreachable": "platform.codeup.proxy_target_unreachable",
    "timeout": "platform.codeup.proxy_timeout",
    "auth": "platform.codeup.proxy_auth",
    "auth_too_long": "platform.codeup.proxy_auth_too_long",
}
# 查合并请求分支时代理这一层的错（CodeupProxyError.kind）→ 专用的原因码：不再混成 offline / timeout / auth（那是平台没答、令牌坏了的说法）；
# 认不出的 kind（含“连上了代理但到不了目标”的 unreachable）归代理连不上
PROXY_WHY = {"invalid": "proxy_invalid", "unreachable": "proxy_unreachable", "timeout": "proxy_timeout", "auth": "proxy_auth"}


def _mentions_proxy_auth(*values):
    """HTTP 代理回 407（含 HTTPS CONNECT 隧道里的 Tunnel connection failed: 407）认成认证失败。"""
    text = " ".join(str(v) for v in values if v is not None)
    return "proxy authentication required" in text.lower() or re.search(r"\b407\b", text) is not None


class CodeupProxyError(OSError):
    """按域代理这一层出的错。kind 是 unreachable / timeout / auth / invalid：调用方按它认原因说人话。
    它还是 OSError（原来接 OSError 的调用方照旧接得住）；消息只说原因和配置项 platforms.codeup.proxy，
    不带代理地址（里头可能有密码），也不带令牌。key 是文案键，调用方换语言重说时还能用同一条原因。"""
    def __init__(self, kind, message, key=""):
        super().__init__(message)
        self.kind = str(kind or "")
        self.key = str(key or "")


class CodeupApiError(SystemExit):
    """云效接口回了 HTTP 错误。它还是原来的那个 SystemExit（消息、code 都不变，建合并请求等调用方的行为不变），
    多带状态码 status 和接口回的正文 detail：取合并请求分支这条路据此说人话。"""
    def __init__(self, status, detail=""):
        super().__init__(tr("zh", "platform.codeup.api_error", code=status, detail=detail))
        self.status, self.detail = str(status or ""), str(detail or "")


def _http_why(status):
    """接口的状态码 → 原因码。404：仓库或合并请求不存在（读不了它的令牌也回 404）；401、403：令牌无效或没权限；其余认不出。"""
    return {"404": "missing", "401": "no_access", "403": "no_access"}.get(str(status or ""), "unknown")


def _cr_branch(cr, key):
    """合并请求回话里的源分支、目标分支：sourceBranch / targetBranch，旧写法 source.branch / target.branch。"""
    value = cr.get(key + "Branch") or (cr.get(key).get("branch") if isinstance(cr.get(key), dict) else None)
    return str(value or "")


CR_STATE = {"UNDER_DEV": "open", "UNDER_REVIEW": "open", "TO_BE_MERGED": "open", "OPEN": "open", "OPENED": "open", "MERGED": "merged", "CLOSED": "closed"}   # 接口的 status → 规范小写；表里没有的不信
MERGE_TYPES = {"merge": "no-fast-forward", "squash": "squash", "rebase": "rebase"}   # 受控合并的 method → 接口的 mergeType
# 合并接口回 403 / 405 / 409 时正文里的字样 → 原因码（草稿另看合并请求原来的状态），先说中的先算
# 中文词是云效回话里的说法，写成 re 的 \u 转义：它们是比对词不是文案，不进给人看的字面量
_MERGE_TEXT_WHY = ((r"work ?in ?progress|\bwip\b|draft|\u8349\u7a3f", "draft_locked"),
                   (r"conflict|\u51b2\u7a81", "conflict"),
                   (r"\breview\b|\u5ba1\u6279|protected|\u4fdd\u62a4\u5206\u652f|\bgates?\b|\u95e8\u7981|\bchecks?\b|\u68c0\u67e5", "gate_blocked"))


def _merge_why(e, status_u):
    """合并接口报错的原因码。403 / 405 / 409 看正文：说草稿（或合并请求还是 UNDER_DEV、转正没办成）是 draft_locked，说冲突是 conflict，
    说审查、保护分支、门禁、检查是 gate_blocked；401 是 auth；别的照接口调用认的原因码（404 是 not_found、5xx 是 unknown、代理、网络）。"""
    if e.code in ("403", "405", "409"):
        if status_u == "UNDER_DEV": return "draft_locked"
        hit = next((why for pattern, why in _MERGE_TEXT_WHY if re.search(pattern, str(e.detail or ""), re.I)), "")
        if hit: return hit
    return "auth" if e.code == "401" else e.why


class CodeupPlatform(Platform):
    name = "codeup"
    label = "Codeup"
    caps = Caps(merge_request_create=True, merge_request_status=False, review_events=False,
                review_comment=False, ci_status=False, cloud_clone=False, draft_mr=True,
                parse_mr_url=True, mr_refs=True, merge_request_merge=True)
    git_origin = "https://codeup.aliyun.com"   # 只给这个来源带上令牌：https、默认端口、host 一字不差（别的写法、别的站点、带用户名密码的都不带）
    secret_name = "codeup_token"

    @staticmethod
    def _lang(cfg=None):
        """实例语言：cfg.get("language")，缺省 zh（和 config.json 的约定一致）。"""
        return (cfg or {}).get("language") or "zh"

    @classmethod
    def _proxy_error(cls, kind, key, lang):
        """按语言取代理诊断文案并包成 CodeupProxyError，带上文案键供上层换语言重说。"""
        name = PROXY_KEYS[key]
        return CodeupProxyError(kind, tr(lang, name), name)

    def proxy_url(self, cfg=None):
        """按域代理地址（platforms.codeup.proxy），空串表示直连。只支持 http/socks5/socks5h（https:// 代理不做 TLS 握手，明确拒绝）；
        账号密码按 URL 百分号编码（socks5h://u:p%40ss@host 发出去的是 p@ss，和 HTTP 分支、curl/git 一致）。
        不合法抛 ValueError：只说配置项和该有的形状（只列这三个 scheme），不回显地址（里头可能有密码）。"""
        own = self.config(cfg or {})
        raw = own.get("proxy", "")
        if raw is None:
            raw = ""
        text = str(raw).strip()
        if not text:
            return ""

        def bad():
            return ValueError(tr(self._lang(cfg), PROXY_KEYS["invalid"]))

        if any(ord(c) < 0x20 or ord(c) == 0x7f or c.isspace() for c in text):
            raise bad()
        try:
            u = urllib.parse.urlsplit(text)
            port = u.port   # 非数字端口在这里就抛 ValueError（原文会带端口片段，换掉）
        except ValueError:
            raise bad() from None
        if u.scheme not in ("http", "socks5", "socks5h") or not u.hostname:
            raise bad()
        if port is not None and not (1 <= int(port) <= 65535):
            raise bad()
        return text

    def git_proxy(self, cfg=None):
        """宿主机 tasks.py fetch 取云效 HTTPS 仓库时走的按域代理（tasks_box._fetch_proxy 问这里）：proxy_url 的别名，空串是直连。
        只给和 git_origin 一字不差的 https 地址带（经 GIT_CONFIG_COUNT 注入 http.https://codeup.aliyun.com/.proxy），别的域名、SSH、SCP 不带；
        任务外的手工 git 不受影响。不合法抛 ValueError：只说配置项，不回显地址和密码。"""
        return self.proxy_url(cfg)

    @staticmethod
    def _with_proxy(call, kw, proxy):
        """把按域代理交给接口调用。proxy 为空时原样返回 kw，绝不往 kw 里塞 "proxy"（没配代理时和 6.9.0 直连完全一致）。
        proxy 非空时一律看 call 的签名：收 proxy 或 **kwargs 才传，五参数老桩 / mock.patch.object 换掉的 api 都不被塞多余参数。
        不能拿 `call is self.api` 认：每次取绑定方法都是新对象，mock 换掉以后更不是。"""
        if not proxy:
            return kw
        try:
            params = inspect.signature(call).parameters
        except (TypeError, ValueError):
            return kw
        if "proxy" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            kw["proxy"] = proxy
        return kw

    def git_user(self, cfg=None):
        """带上令牌时 HTTP Basic 的用户名：配置 platforms.codeup.git_user，不写或空白是 oauth2。"""
        return str(self.config(cfg or {}).get("git_user") or "").strip() or "oauth2"

    def git_token(self, cfg=None):
        """本机为云效存的个人令牌，和建合并请求、查合并请求是同一个文件（token_path）。没配、文件不存在、读不了、内容空白都返回空串，不抛：
        取仓库那一头按“本机没有令牌”办，和原来不带令牌的取法一样。文件不存在是正常的没配，不记日志；文件在却读不了、或不是 UTF-8，
        记一条 warning：只带错误的种类，不带令牌，也不带文件路径（路径是凭据的位置，OSError 的原文里有它）。"""
        try:
            with open(os.path.expanduser(self.token_path(cfg)), encoding="utf-8") as f: return f.read().strip()
        except (OSError, UnicodeError) as e:   # 没有、读不了、编码坏：都按“本机没有令牌”
            if not isinstance(e, FileNotFoundError): logging.getLogger("bridge").warning("codeup token file cannot be read (%s): fetching without the host token", type(e).__name__)
        return ""

    def parse_remote(self, url):
        text = str(url or "").strip()
        m = re.match(r"^(?:https://(?:[^/@\s]+@)?codeup\.aliyun\.com(?::\d+)?/|git@codeup\.aliyun\.com:|ssh://git@codeup\.aliyun\.com/)(.+?)/?$", text, re.I) or (MIRROR.match(text) if is_local(text) else None)
        if not m: return None
        path = m.group(1).strip("/")
        if path.endswith(".git"): path = path[:-4]
        parts = [x for x in path.split("/") if x]
        if len(parts) < 2 or any(x.isspace() for x in parts): return None
        path = "/".join(parts)
        web = "https://codeup.aliyun.com/" + path
        return RepoRef(platform=self.name, host="codeup.aliyun.com", path=path, slug=path,
                       web_url=web, clone_url=web + ".git")

    def parse_mr_url(self, url):
        """Codeup 合并请求链接。接口的 detailUrl 有 change_requests/changeRequests 两种写法，网页地址栏里是 change，都认。"""
        text = str(url or "").strip()
        m = re.match(r"^https://codeup\.aliyun\.com/(.+?)/(?:change_requests|changeRequests|merge_requests|change)/(\d{1,10})(?:[/?#].*)?$", text)
        if not m: return None
        ref = self.parse_remote("https://codeup.aliyun.com/" + m.group(1).strip("/"))
        return MRLink(repo=ref, number=m.group(2), url=text.split("?", 1)[0].split("#", 1)[0]) if ref else None

    def mr_refs(self, link, run=None, cfg=None, api=None, token=None):
        """经云效 OpenAPI 取源分支和目标分支。先按路径查仓库号，再 GET changeRequests/<localId>。token 非空时用它（项目令牌），否则读 token_path。
        查不到时抛 MrLookupError（是 ValueError）：接口的 HTTP 错误按状态码认原因，令牌文件没有或读不了、网络不通各认各的；
        代理这一层（配置不合法、连不上、超时、认证失败）各认 proxy_* 原因码，原话是按实例语言的诊断，不说成平台的话；
        平台原话只带接口回的正文，不带异常原文（令牌文件的路径在里头）。接口的 SystemExit 到这里为止，不往取仓库的路上漏。"""
        link, base, request = self._mr_client(link, cfg, api, token)
        org = link.repo.path.split("/", 1)[0]
        data = request("GET", base + "/" + org + "/repositories/" + urllib.parse.quote(link.repo.path, safe=""))
        rid = data.get("id") if isinstance(data, dict) else None
        if not rid: raise MrLookupError("missing")
        data = request("GET", base + "/" + org + "/repositories/" + str(rid) + "/changeRequests/" + str(link.number))
        source, target = _cr_branch(data, "source"), _cr_branch(data, "target")
        if not source or not target: raise MrLookupError("bad_reply")
        return source, target

    def _mr_client(self, link, cfg, api, token):
        """查合并请求分支、查合并请求此刻的样子、合并共用的准备：link 认成 MRLink，项目令牌（token）优先、否则读 token_path，按域代理和
        mr_refs 同一套解析。返回 (link, 接口前缀, request)；request(method, path, body=None) 出错抛 MrLookupError（原因码、平台原话，状态码在 code），
        原话里不带令牌、令牌文件路径和代理地址。"""
        if isinstance(link, str): link = self.parse_mr_url(link)
        if not isinstance(link, MRLink) or link.repo.platform != self.name: raise ValueError("not a Codeup merge-request link")
        call, base = api or self.api, self.api_base(cfg)
        token_path, lang = self.token_path(cfg), self._lang(cfg)
        try:
            proxy = self.proxy_url(cfg)
        except ValueError:
            raise MrLookupError("proxy_invalid", tr(lang, PROXY_KEYS["invalid"])) from None   # 明确说是 platforms.codeup.proxy 这个配置项，不是令牌
        kw = self._with_proxy(call, {"token": token} if token else {"token_path": token_path}, proxy)
        return link, base, self._mr_request(call, kw, token, token_path, lang)

    @staticmethod
    def _mr_request(call, kw, token, token_path, lang):
        """一次接口调用。接口的 SystemExit（HTTP 错误）到这里为止：按状态码认原因、只带接口回的正文（状态码放 code）；不往取仓库的路上漏。
        代理这一层的错（CodeupProxyError）各认各的原因码 proxy_*，原话是按实例语言的诊断、只有原因和配置项，没有代理地址和密码。
        别的错不带异常原文（令牌文件的路径在里头）：网络不通、回的不是 JSON 各认各的，认不出的归 unknown。"""
        def request(method, path, body=None):
            try:
                return call(method, path, **kw) if body is None else call(method, path, body, **kw)
            except CodeupProxyError as e:
                why = PROXY_WHY.get(e.kind, "proxy_unreachable")
                key = e.key or PROXY_KEYS.get(e.kind, "")
                detail = tr(lang, key) if key else str(e)
                raise MrLookupError(why, detail) from None
            except SystemExit as e:
                why, detail, code = _http_why(getattr(e, "status", "")), getattr(e, "detail", ""), getattr(e, "status", "")
                if token and (why == "no_access" or re.search(r"invalid[ _-]?token", str(detail), re.I)):
                    raise MrLookupError("auth", detail, code) from None
                raise MrLookupError(why, detail, code) from None
            except OSError as e:   # 令牌文件没有或读不了是 no_token；其余（URLError、超时、连接断开）是网络不通。都不带异常原文
                if token: raise MrLookupError("offline") from e
                tok_path = os.path.expanduser(token_path)
                raise MrLookupError("offline" if os.path.isfile(tok_path) and os.access(tok_path, os.R_OK) else "no_token") from e
            except ValueError as e: raise MrLookupError("bad_reply") from e
            except Exception: raise MrLookupError("unknown") from None
        return request

    def _merge_client(self, link, cfg, api, token):
        """合并这条路的接口调用：_mr_client 那一套（令牌、代理、原因码），只是出错抛 MrMergeError——查不到的 missing / no_access 换成合并这边的 not_found / auth，
        状态码照带。配置的代理不合法也是这里认：proxy_invalid，原话按实例语言、只说配置项。"""
        try: link, base, request = self._mr_client(link, cfg, api, token)
        except MrLookupError as e: raise MrMergeError(LOOKUP_TO_MERGE.get(e.why, e.why), e.detail, e.code) from None
        def ask(method, path, body=None):
            try: return request(method, path, body)
            except MrLookupError as e: raise MrMergeError(LOOKUP_TO_MERGE.get(e.why, e.why), e.detail, e.code) from None
        return link, base, ask

    def _mr_lookup(self, link, base, ask):
        """合并请求此刻的样子和仓库号：(仓库号, MRInfo)。接口回的状态（UNDER_DEV、UNDER_REVIEW、TO_BE_MERGED 是开着，MERGED、CLOSED 是合了、关了）
        归成 open / merged / closed，别的一律不信：bad_reply。开着的再问一次源分支的实时头提交（GetBranch；分支名整个编码，bot/x 的斜杠也编），
        问到空的是 bad_reply——查不实头提交就不合。"""
        org = link.repo.path.split("/", 1)[0]
        data = ask("GET", base + "/" + org + "/repositories/" + urllib.parse.quote(link.repo.path, safe=""))
        rid = data.get("id") if isinstance(data, dict) else None
        if not rid: raise MrMergeError("not_found")
        cr = ask("GET", base + "/" + org + "/repositories/" + str(rid) + "/changeRequests/" + str(link.number))
        if not isinstance(cr, dict): raise MrMergeError("bad_reply")
        status_u = str(cr.get("status") or "").strip().upper()
        state = CR_STATE.get(status_u)
        if not state: raise MrMergeError("bad_reply", f"change request status {status_u[:40]}")
        source, target, head = _cr_branch(cr, "source"), _cr_branch(cr, "target"), ""
        if state == "open":
            if not source or not target: raise MrMergeError("bad_reply")
            branch = ask("GET", base + "/" + org + "/repositories/" + str(rid) + "/branches/" + urllib.parse.quote(source, safe=""))
            head = str(((branch.get("commit") or {}) if isinstance(branch, dict) else {}).get("id") or "")
            if not head: raise MrMergeError("bad_reply")
        return rid, MRInfo(platform=self.name, repo=link.repo, number=str(link.number), url=str(cr.get("detailUrl") or "") or link.url,
                           title=str(cr.get("title") or ""), state=state, draft=bool(cr.get("workInProgress")) or status_u == "UNDER_DEV",
                           source=source, target=target, head_sha=head, raw=cr)

    def mr_info(self, link, run=None, cfg=None, api=None, token=None):
        """经云效 OpenAPI 取合并请求此刻的样子（MRInfo）：先按路径查仓库号，再 GET changeRequests/<localId>；开着的再 GET branches/<源分支> 取实时头提交
        （GetChangeRequest 自己回的头提交不实时）。token 非空时用它（项目令牌），否则读 token_path。查不到时抛 MrMergeError：404 是 not_found，
        401、403 是 auth，主机令牌文件没有是 no_token，代理这一层各认 proxy_*（原话按实例语言、不含代理地址），网络不通是 offline；状态认不出是 bad_reply。"""
        link, base, ask = self._merge_client(link, cfg, api, token)
        return self._mr_lookup(link, base, ask)[1]

    def merge_mr(self, link, head_sha="", target="", method="merge", delete_branch=False, run=None, cfg=None, api=None, token=None):
        """合并没有变过的合并请求。调用方核对过的 head_sha（源提交）和 target（目标分支）必须给：少了、method 不是 merge / squash / rebase 都是 bad_reply。
        合以前先 mr_info 那一套再查一遍：不是打开状态、头提交变了、目标分支变了各抛 not_open / head_changed / target_changed，一步都不合。
        草稿先 PUT {"workInProgress": False} 转正（不改标题）：接口不支持转正（400 / 404 / 405）不拦，照往下合；没权限、服务端出错、代理和网络各认各的，直接抛。
        然后 POST /merge：{"mergeType": no-fast-forward | squash | rebase, "removeSourceBranch": 删不删源分支}。接口报错按状态码和正文认原因
        （draft_locked / conflict / gate_blocked / auth / not_found / proxy_* / offline），认不出是 unknown；原话里不带令牌、令牌文件路径和代理地址。"""
        merge_type = MERGE_TYPES.get(method)
        head_sha, target = str(head_sha or "").strip(), str(target or "").strip()
        if not merge_type or not head_sha or not target:
            raise MrMergeError("bad_reply", "merging needs a head commit, a target branch and a method of merge, squash or rebase")
        link, base, ask = self._merge_client(link, cfg, api, token)
        rid, cur = self._mr_lookup(link, base, ask)
        if cur.state != "open": raise MrMergeError("not_open", state=cur.state)
        if cur.head_sha.strip().lower() != head_sha.lower(): raise MrMergeError("head_changed", f"expected {head_sha[:12]}, platform has {cur.head_sha[:12]}")
        if cur.target != target: raise MrMergeError("target_changed", f"expected {target}, platform has {cur.target}")
        org = cur.repo.path.split("/", 1)[0]
        cr_path = base + "/" + org + "/repositories/" + str(rid) + "/changeRequests/" + cur.number
        still_draft = cur.draft   # 转正没办成时合并请求多半还是草稿：接口报 403/405/409 就按草稿说；办成了不拿旧状态猜
        if cur.draft:
            try: ask("PUT", cr_path, {"workInProgress": False}); still_draft = False
            except MrMergeError as e:
                if e.code not in ("400", "404", "405"): raise
        try: ask("POST", cr_path + "/merge", {"mergeType": merge_type, "removeSourceBranch": bool(delete_branch)})
        except MrMergeError as e: raise MrMergeError(_merge_why(e, str((cur.raw or {}).get("status") or "").strip().upper() if still_draft else ""), e.detail, e.code) from None
        return {"ok": True, "url": cur.url, "number": cur.number, "head_sha": cur.head_sha, "target": target, "method": method, "delete_branch": bool(delete_branch)}

    def review_ref(self, number):
        """按编号取这个合并请求代码的远端引用：refs/changes/<编号>/head，编号就是链接里的编号。源分支删了它也在，内容是最后一版。"""
        return f"refs/changes/{int(number)}/head"

    def token_path(self, cfg=None):
        own = self.config(cfg or {})
        tasks = (cfg or {}).get("tasks") if isinstance((cfg or {}).get("tasks"), dict) else {}
        return str(own.get("token") or tasks.get("codeup_token") or DEFAULT_TOKEN)

    def api_base(self, cfg=None):
        return str(self.config(cfg or {}).get("api") or DEFAULT_API).rstrip("/")

    def credential_paths(self, cfg):
        token = self.token_path(cfg)
        return [os.path.dirname(token)] if token == DEFAULT_TOKEN else [token]

    def api(self, method, url, body=None, token_path="", token="", cfg=None, proxy=""):
        """调云效 OpenAPI。token 非空时直接用它（项目令牌）；否则才打开 token_path（主机令牌文件）。
        proxy 为空时直连；只支持 http/socks5/socks5h 按域代理，不改全局 opener/环境变量。
        代理这一层出错抛 CodeupProxyError（OSError），kind 分开 unreachable / timeout / auth / invalid：
        消息按实例语言只说原因和配置项 platforms.codeup.proxy，不带代理地址（里头可能有密码）和令牌。"""
        lang = self._lang(cfg)
        if proxy or cfg is not None:
            try:
                proxy = self.proxy_url({"language": lang, "platforms": {self.name: {"proxy": proxy}}} if proxy else cfg)
            except ValueError:
                raise self._proxy_error("invalid", "invalid", lang) from None
        if token:
            tok = token.strip()
        else:
            with open(os.path.expanduser(token_path or DEFAULT_TOKEN), encoding="utf-8") as f:
                tok = f.read().strip()
        data_bytes = json.dumps(body).encode() if body is not None else None
        headers = {"x-yunxiao-token": tok, "Content-Type": "application/json"}
        u = urllib.parse.urlsplit(url)
        target_host = u.hostname
        target_port = u.port or (443 if u.scheme == "https" else 80)
        path = u.path or "/"
        if u.query:
            path = path + "?" + u.query
        is_https = (u.scheme == "https")

        def _parse_json(raw):
            return json.loads(raw or b"{}")

        # http 代理：仅本次 opener
        if proxy and urllib.parse.urlsplit(proxy).scheme == "http":
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            req = urllib.request.Request(url, method=method, data=data_bytes, headers=headers)
            try:
                with opener.open(req, timeout=TIMEOUT) as r:
                    return _parse_json(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 407:   # 代理要认证（或者账号密码不对）：不是云效接口答的
                    e.close()
                    raise self._proxy_error("auth", "auth", lang) from None
                detail = e.read().decode(errors="replace")[:300]
                raise CodeupApiError(e.code, detail)
            except urllib.error.URLError as e:
                if isinstance(e.reason, (socket.timeout, TimeoutError)):
                    raise self._proxy_error("timeout", "timeout", lang) from None
                if _mentions_proxy_auth(e.reason, e):   # 含 HTTPS CONNECT 的 Tunnel connection failed: 407
                    raise self._proxy_error("auth", "auth", lang) from None
                raise self._proxy_error("unreachable", "unreachable", lang) from None
            except (socket.timeout, TimeoutError):
                raise self._proxy_error("timeout", "timeout", lang) from None
            except (http.client.HTTPException, OSError) as e:
                if _mentions_proxy_auth(e):
                    raise self._proxy_error("auth", "auth", lang) from None
                raise self._proxy_error("unreachable", "unreachable", lang) from None

        # socks5/socks5h 代理
        if proxy and urllib.parse.urlsplit(proxy).scheme in ("socks5", "socks5h"):
            p = urllib.parse.urlsplit(proxy)
            proxy_host = p.hostname
            proxy_port = p.port or 1080
            socks5h = (p.scheme == "socks5h")
            need_auth = (p.username is not None or p.password is not None)
            # 账号密码是 URL 百分号编码的：unquote 之后按 UTF-8 发给代理，和 HTTP 分支、curl/git 一致
            user = urllib.parse.unquote(p.username or "").encode("utf-8")
            pwd = urllib.parse.unquote(p.password or "").encode("utf-8")
            if len(user) > 255 or len(pwd) > 255:   # RFC 1929 的一个字节长度：拒，并且不回显密码
                raise self._proxy_error("auth", "auth_too_long", lang)
            ctx = ssl.create_default_context()
            # 建立 SOCKS5 隧道 socket
            try:
                raw_sock = socket.create_connection((proxy_host, proxy_port), timeout=TIMEOUT)
            except (socket.timeout, TimeoutError):
                raise self._proxy_error("timeout", "timeout", lang) from None
            except OSError:
                raise self._proxy_error("unreachable", "unreachable", lang) from None
            conn = None
            try:
                raw_sock.settimeout(TIMEOUT)
                # greeting：严格读满 2 字节，不能假定一次 recv 拿到整条应答
                methods = b"\x00\x02" if need_auth else b"\x00"
                raw_sock.sendall(bytes([5, len(methods)]) + methods)
                resp = self._recv_exact(raw_sock, 2)
                if resp[0] != 5:
                    raise OSError("socks5 handshake failed")
                if resp[1] == 0xFF:   # 服务端不接受我们给的方法（要求认证）
                    raise self._proxy_error("auth", "auth", lang)
                if resp[1] == 2:
                    if not need_auth:   # 没给凭据却要求认证：绝不发空账号空密码
                        raise self._proxy_error("auth", "auth", lang)
                    raw_sock.sendall(bytes([1, len(user)]) + user + bytes([len(pwd)]) + pwd)
                    auth_resp = self._recv_exact(raw_sock, 2)
                    if auth_resp[0] != 1 or auth_resp[1] != 0:
                        raise self._proxy_error("auth", "auth", lang)
                elif resp[1] != 0:
                    raise OSError("socks5 handshake failed")
                # CONNECT request
                if socks5h:
                    host_bytes = target_host.encode()
                    atyp = b"\x03"
                    addr_field = bytes([len(host_bytes)]) + host_bytes
                else:
                    # 本机解析 IPv4/IPv6：解析不了是到不了目标，不是连不上代理
                    try:
                        atyp, addr_field = self._resolve_socks_addr(target_host)
                    except OSError:
                        raise self._proxy_error("unreachable", "target_unreachable", lang) from None
                port_bytes = target_port.to_bytes(2, "big")
                raw_sock.sendall(b"\x05\x01\x00" + atyp + addr_field + port_bytes)
                # read response header
                head = self._recv_exact(raw_sock, 4)
                if head[0] != 5:
                    raise OSError("socks5 connect failed")
                if head[1] != 0:   # REP != 0：代理连上了，但到不了目标
                    raise self._proxy_error("unreachable", "target_unreachable", lang)
                atyp_resp = head[3]
                if atyp_resp == 1:
                    self._recv_exact(raw_sock, 4 + 2)
                elif atyp_resp == 4:
                    self._recv_exact(raw_sock, 16 + 2)
                elif atyp_resp == 3:
                    ln = self._recv_exact(raw_sock, 1)[0]
                    self._recv_exact(raw_sock, ln + 2)
                else:
                    raise OSError("socks5 bad atyp")
                # HTTPS 的 TLS 握手和 SOCKS5 握手共用同一套异常兜底与关 socket；失败不泄漏 FD
                if is_https:
                    raw_sock = ctx.wrap_socket(raw_sock, server_hostname=target_host)
                    conn = http.client.HTTPSConnection(target_host, target_port, context=ctx, timeout=TIMEOUT)
                    conn.sock = raw_sock
                else:
                    conn = http.client.HTTPConnection(target_host, target_port, timeout=TIMEOUT)
                    conn.sock = raw_sock
                conn.request(method, path, body=data_bytes, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status >= 400:
                    detail = raw.decode(errors="replace")[:300]
                    raise CodeupApiError(resp.status, detail)
                return _parse_json(raw)
            except CodeupProxyError:
                raise
            except (socket.timeout, TimeoutError):
                raise self._proxy_error("timeout", "timeout", lang) from None
            except (ssl.SSLError, http.client.HTTPException, OSError):
                raise self._proxy_error("unreachable", "unreachable", lang) from None
            finally:
                if conn is not None:
                    conn.close()
                else:
                    raw_sock.close()

        # 直连
        req = urllib.request.Request(url, method=method, data=data_bytes, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return _parse_json(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise CodeupApiError(e.code, detail)

    @staticmethod
    def _recv_exact(sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise OSError("connection closed")
            buf += chunk
        return buf

    @staticmethod
    def _resolve_socks_addr(host):
        # 返回 (atyp_byte, addr_field_bytes)。getaddrinfo 原生同时认 IPv4/IPv6 字面量和主机名；
        # 解析不了直接抛 socket.gaierror（OSError），由调用方归为代理到不了目标
        infos = socket.getaddrinfo(host, None)
        for family, _type, _proto, _canon, sockaddr in infos:
            if family == socket.AF_INET:
                ip = sockaddr[0]
                return b"\x01", socket.inet_aton(ip)
        for family, _type, _proto, _canon, sockaddr in infos:
            if family == socket.AF_INET6:
                ip = sockaddr[0]
                return b"\x04", socket.inet_pton(socket.AF_INET6, ip)
        raise OSError("cannot resolve host")

    def create_mr(self, repo, source, target, title, body, draft=True, run=None, cwd="", cfg=None, api=None, token=None):
        """建草稿合并请求：先 GET repository（拿仓库编号和默认分支），再 POST changeRequests。run、cwd 是调用方给所有平台的，这里用不着。
        token 非空时两次请求都用它（项目令牌），否则按 token_path 读主机令牌。"""
        ref = self.ensure_ref(repo)
        org = ref.path.split("/", 1)[0]
        call = api or self.api
        base = self.api_base(cfg)
        token_path = self.token_path(cfg)
        lang = self._lang(cfg)
        try:
            proxy = self.proxy_url(cfg)
        except ValueError:
            raise SystemExit(tr(lang, PROXY_KEYS["invalid"])) from None   # 说清是哪个配置项坏了，不回显地址
        kw = self._with_proxy(call, {"token": token} if token else {"token_path": token_path}, proxy)

        def invoke(*args, **kwargs):
            try: return call(*args, **kwargs)
            except CodeupProxyError as e:
                key = e.key or PROXY_KEYS.get(e.kind, "")
                raise SystemExit(tr(lang, key) if key else str(e)) from None   # 说人话，不带代理地址和令牌

        data = invoke("GET", base + "/" + org + "/repositories/" + urllib.parse.quote(ref.path, safe=""), **kw)
        rid = data.get("id")
        if not rid: raise SystemExit(tr("zh", "platform.codeup.repo_not_found"))
        target = target or data.get("defaultBranch") or "main"
        if target == source: raise SystemExit(tr("zh", "platform.same_branch"))
        result = invoke("POST", base + "/" + org + "/repositories/" + str(rid) + "/changeRequests",
                        {"title": title, "description": body or title, "sourceBranch": source, "targetBranch": target,
                         "sourceProjectId": rid, "targetProjectId": rid, "workInProgress": bool(draft)},
                        **kw)
        local, url = result.get("localId"), result.get("detailUrl") or ""   # 回执照命令行原来的印法：缺号印 None、缺地址印空行
        text = tr("zh", "platform.codeup.mr_created", number=local, source=source, target=target, url=url)
        return MergeRequest(platform=self.name, repo=ref, source=source, target=target, title=title,
                            body=body, draft=draft, number=str(local or ""), url=str(url), text=text, raw=result)
