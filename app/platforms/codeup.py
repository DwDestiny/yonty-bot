"""Codeup 适配器：远端地址、个人令牌文件和云效 OpenAPI 的 changeRequests 形状。

Input:  Codeup 远端 URL、实例配置 platforms.codeup / 旧键 tasks.codeup_token、合并请求参数
Output: RepoRef、MergeRequest、凭据路径声明；评审事件、CI、合并状态和云端克隆能力按现状为无
Pos:    app/platforms/ 的平台适配器。建合并请求由 tasks_finish 走这里（MR-C2）：先 GET repository，再 POST changeRequests，只建草稿
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .base import Caps, MergeRequest, Platform, RepoRef, tr

DEFAULT_TOKEN = "~/.config/codeup/token"
DEFAULT_API = "https://openapi-rdc.aliyuncs.com/oapi/v1/codeup/organizations"


class CodeupPlatform(Platform):
    name = "codeup"
    label = "Codeup"
    caps = Caps(merge_request_create=True, merge_request_status=False, review_events=False,
                review_comment=False, ci_status=False, cloud_clone=False, draft_mr=True)

    def parse_remote(self, url):
        text = str(url or "").strip()
        m = re.match(r"^(?:https://(?:[^/@\s]+@)?codeup\.aliyun\.com(?::\d+)?/|git@codeup\.aliyun\.com:|ssh://git@codeup\.aliyun\.com/)(.+?)/?$", text, re.I)
        if not m: return None
        path = m.group(1).strip("/")
        if path.endswith(".git"): path = path[:-4]
        parts = [x for x in path.split("/") if x]
        if len(parts) < 2 or any(x.isspace() for x in parts): return None
        path = "/".join(parts)
        web = "https://codeup.aliyun.com/" + path
        return RepoRef(platform=self.name, host="codeup.aliyun.com", path=path, slug=path,
                       web_url=web, clone_url=web + ".git")

    def token_path(self, cfg=None):
        own = self.config(cfg or {})
        tasks = (cfg or {}).get("tasks") if isinstance((cfg or {}).get("tasks"), dict) else {}
        return str(own.get("token") or tasks.get("codeup_token") or DEFAULT_TOKEN)

    def api_base(self, cfg=None):
        return str(self.config(cfg or {}).get("api") or DEFAULT_API).rstrip("/")

    def credential_paths(self, cfg):
        token = self.token_path(cfg)
        return [os.path.dirname(token)] if token == DEFAULT_TOKEN else [token]

    def api(self, method, url, body=None, token_path=""):
        tok = open(os.path.expanduser(token_path or DEFAULT_TOKEN), encoding="utf-8").read().strip()
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"x-yunxiao-token": tok, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise SystemExit(tr("zh", "platform.codeup.api_error", code=e.code, detail=detail))

    def create_mr(self, repo, source, target, title, body, draft=True, run=None, cwd="", cfg=None, api=None):
        """建草稿合并请求：先 GET repository（拿仓库编号和默认分支），再 POST changeRequests。run、cwd 是调用方给所有平台的，这里用不着。"""
        ref = self.ensure_ref(repo)
        org = ref.path.split("/", 1)[0]
        call = api or self.api
        base = self.api_base(cfg)
        token_path = self.token_path(cfg)
        data = call("GET", base + "/" + org + "/repositories/" + urllib.parse.quote(ref.path, safe=""),
                    token_path=token_path)
        rid = data.get("id")
        if not rid: raise SystemExit(tr("zh", "platform.codeup.repo_not_found"))
        target = target or data.get("defaultBranch") or "main"
        if target == source: raise SystemExit(tr("zh", "platform.same_branch"))
        result = call("POST", base + "/" + org + "/repositories/" + str(rid) + "/changeRequests",
                      {"title": title, "description": body or title, "sourceBranch": source, "targetBranch": target,
                       "sourceProjectId": rid, "targetProjectId": rid, "workInProgress": bool(draft)},
                      token_path=token_path)
        local, url = result.get("localId"), result.get("detailUrl") or ""   # 回执照命令行原来的印法：缺号印 None、缺地址印空行
        text = tr("zh", "platform.codeup.mr_created", number=local, source=source, target=target, url=url)
        return MergeRequest(platform=self.name, repo=ref, source=source, target=target, title=title,
                            body=body, draft=draft, number=str(local or ""), url=str(url), text=text, raw=result)
