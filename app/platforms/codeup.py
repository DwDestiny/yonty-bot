"""Codeup 适配器：远端地址、个人令牌文件和云效 OpenAPI 的 changeRequests 形状。

Input:  Codeup 远端 URL、实例配置 platforms.codeup / 旧键 tasks.codeup_token、合并请求参数
Output: RepoRef、MergeRequest、凭据路径声明、按编号取合并请求代码的引用（review_ref）、取仓库时带本机令牌的声明（#313：只给 https://codeup.aliyun.com 带，
        用户名 platforms.codeup.git_user 缺省 oauth2，令牌读 token_path）；评审事件、CI、合并状态和云端克隆能力按现状为无
Pos:    app/platforms/ 的平台适配器。建合并请求由 tasks_finish 走这里（MR-C2）：先 GET repository，再 POST changeRequests，只建草稿
"""

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .base import Caps, MRLink, MergeRequest, MrLookupError, Platform, RepoRef, is_local, tr

DEFAULT_TOKEN = "~/.config/codeup/token"
DEFAULT_API = "https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations"
# 本地裸仓库的路径（可带 file://），目录是 …/codeup.aliyun.com/<org>/<repo>：测试和离线替身按 GitHub 镜像同一套认法
MIRROR = re.compile(r"^(?:file://)?(?:.*/)?codeup\.aliyun\.com/([^/\s]+/[^/\s]+?)(?:\.git)?/?$", re.I)


class CodeupApiError(SystemExit):
    """云效接口回了 HTTP 错误。它还是原来的那个 SystemExit（消息、code 都不变，建合并请求等调用方的行为不变），
    多带状态码 status 和接口回的正文 detail：取合并请求分支这条路据此说人话。"""
    def __init__(self, status, detail=""):
        super().__init__(tr("zh", "platform.codeup.api_error", code=status, detail=detail))
        self.status, self.detail = str(status or ""), str(detail or "")


def _http_why(status):
    """接口的状态码 → 原因码。404：仓库或合并请求不存在（读不了它的令牌也回 404）；401、403：令牌无效或没权限；其余认不出。"""
    return {"404": "missing", "401": "no_access", "403": "no_access"}.get(str(status or ""), "unknown")


class CodeupPlatform(Platform):
    name = "codeup"
    label = "Codeup"
    caps = Caps(merge_request_create=True, merge_request_status=False, review_events=False,
                review_comment=False, ci_status=False, cloud_clone=False, draft_mr=True,
                parse_mr_url=True, mr_refs=True)
    git_origin = "https://codeup.aliyun.com"   # 只给这个来源带上令牌：https、默认端口、host 一字不差（别的写法、别的站点、带用户名密码的都不带）
    secret_name = "codeup_token"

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
        平台原话只带接口回的正文，不带异常原文（令牌文件的路径在里头）。接口的 SystemExit 到这里为止，不往取仓库的路上漏。"""
        if isinstance(link, str): link = self.parse_mr_url(link)
        if not isinstance(link, MRLink) or link.repo.platform != self.name: raise ValueError("not a Codeup merge-request link")
        call = api or self.api
        base = self.api_base(cfg)
        token_path = self.token_path(cfg)
        org = link.repo.path.split("/", 1)[0]

        def get(path):
            """一次接口调用。接口的 SystemExit（HTTP 错误）到这里为止：按状态码认原因、只带接口回的正文；不往取仓库的路上漏。
            别的错不带异常原文（令牌文件的路径在里头）：网络不通、回的不是 JSON 各认各的，认不出的归 unknown。"""
            kw = {"token": token} if token else {"token_path": token_path}
            try: return call("GET", path, **kw)
            except SystemExit as e:
                why, detail = _http_why(getattr(e, "status", "")), getattr(e, "detail", "")
                if token and (why == "no_access" or re.search(r"invalid[ _-]?token", str(detail), re.I)):
                    raise MrLookupError("auth", detail) from None
                raise MrLookupError(why, detail) from None
            except OSError as e:   # 令牌文件没有或读不了是 no_token；其余（URLError、超时、连接断开）是网络不通。都不带异常原文
                if token: raise MrLookupError("offline") from e
                tok_path = os.path.expanduser(token_path)
                raise MrLookupError("offline" if os.path.isfile(tok_path) and os.access(tok_path, os.R_OK) else "no_token") from e
            except ValueError as e: raise MrLookupError("bad_reply") from e
            except Exception: raise MrLookupError("unknown") from None

        data = get(base + "/" + org + "/repositories/" + urllib.parse.quote(link.repo.path, safe=""))
        rid = data.get("id") if isinstance(data, dict) else None
        if not rid: raise MrLookupError("missing")
        data = get(base + "/" + org + "/repositories/" + str(rid) + "/changeRequests/" + str(link.number))
        source = str(data.get("sourceBranch") or (data.get("source") or {}).get("branch") or "")
        target = str(data.get("targetBranch") or (data.get("target") or {}).get("branch") or "")
        if not source or not target: raise MrLookupError("bad_reply")
        return source, target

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

    def api(self, method, url, body=None, token_path="", token=""):
        """调云效 OpenAPI。token 非空时直接用它（项目令牌）；否则才打开 token_path（主机令牌文件）。"""
        tok = token.strip() if token else open(os.path.expanduser(token_path or DEFAULT_TOKEN), encoding="utf-8").read().strip()
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"x-yunxiao-token": tok, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise CodeupApiError(e.code, detail)

    def create_mr(self, repo, source, target, title, body, draft=True, run=None, cwd="", cfg=None, api=None, token=None):
        """建草稿合并请求：先 GET repository（拿仓库编号和默认分支），再 POST changeRequests。run、cwd 是调用方给所有平台的，这里用不着。
        token 非空时两次请求都用它（项目令牌），否则按 token_path 读主机令牌。"""
        ref = self.ensure_ref(repo)
        org = ref.path.split("/", 1)[0]
        call = api or self.api
        base = self.api_base(cfg)
        token_path = self.token_path(cfg)
        kw = {"token": token} if token else {"token_path": token_path}
        data = call("GET", base + "/" + org + "/repositories/" + urllib.parse.quote(ref.path, safe=""), **kw)
        rid = data.get("id")
        if not rid: raise SystemExit(tr("zh", "platform.codeup.repo_not_found"))
        target = target or data.get("defaultBranch") or "main"
        if target == source: raise SystemExit(tr("zh", "platform.same_branch"))
        result = call("POST", base + "/" + org + "/repositories/" + str(rid) + "/changeRequests",
                      {"title": title, "description": body or title, "sourceBranch": source, "targetBranch": target,
                       "sourceProjectId": rid, "targetProjectId": rid, "workInProgress": bool(draft)},
                      **kw)
        local, url = result.get("localId"), result.get("detailUrl") or ""   # 回执照命令行原来的印法：缺号印 None、缺地址印空行
        text = tr("zh", "platform.codeup.mr_created", number=local, source=source, target=target, url=url)
        return MergeRequest(platform=self.name, repo=ref, source=source, target=target, title=title,
                            body=body, draft=draft, number=str(local or ""), url=str(url), text=text, raw=result)
