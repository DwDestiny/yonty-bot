"""GitHub 适配器：远端地址、gh CLI 形状、pull_request 事件和云端克隆地址。

Input:  GitHub 远端 URL、合并请求参数、webhook 的 pull_request payload；进程执行器由调用方注入
Output: RepoRef、MergeRequest、MRInfo（合并请求此刻的样子）、ReviewEvent、动作模板和只读 CI 命令能力
Pos:    app/platforms/ 的平台适配器。建合并请求、查合并状态由 tasks_finish 走这里（MR-C2）；评审、云端克隆的调用处还没换。
        查合并请求的实时样子（mr_info）和合并（merge_mr：头提交、目标分支双重校验，草稿先转正）由受控合并通道走这里（6.14.0）。
        这里不自己按 PATH 找 gh：命令由这里拼，进程由调用方给的执行器起
"""

import hashlib
import hmac
import json
import re
import urllib.parse

from .base import Caps, DEFAULT_CI_CHECK, LOOKUP_TO_MERGE, MRInfo, MRLink, MergeRequest, MrLookupError, MrMergeError, Platform, RepoRef, ReviewEvent, is_local, tr

# GitHub 远端地址的三种写法：https（可带 user:token@ 和端口）、git@ 的 scp 写法、ssh://
REMOTE = re.compile(r"^(?:https://(?:[^/@\s]+@)?github\.com(?::\d+)?/|git@github\.com:|ssh://git@github\.com/)(.+?)/?$", re.I)
# 本地裸仓库的路径（可带 file://），目录是 …/github.com/<owner>/<repo>：不联网的环境拿它当 GitHub 的替身，查合并请求照旧问 gh
# （迁移前 merged_why 写的是 "github.com" in 地址，这种远端一直在查）。github.com 要占满一整段目录名，和 host 一样不按子串认
MIRROR = re.compile(r"^(?:file://)?(?:.*/)?github\.com/([^/\s]+/[^/\s]+?)(?:\.git)?/?$", re.I)

# gh 查不到合并请求时回话里的字样 → 原因码。先判登录和权限（没登录的 gh 回 401，应用装了但读不了私有仓库回 403），
# 再判编号（私有的仓库对读不了它的账号也回 404，所以 404 只能说“找不到或者读不了”），最后判网络
_GH_WHY = ((r"\b40[13]\b|auth login|not logged in|authentication|bad credentials|GH_TOKEN|not accessible|forbidden", "no_access"),
           (r"\b404\b|not found|could not resolve to (?:an? )?pull ?request|no pull requests? found|does not exist", "missing"),
           (r"no such host|could not resolve host|dial tcp|connection refused|network is unreachable|i/o timeout|timed? ?out|tls handshake|error connecting|unexpected eof|\bEOF\b", "offline"))

# gh 合并失败时回话里的字样 → 合并的原因码，先说中的先算：头提交变了（--match-head-commit 对不上；409 也是它）、有冲突、
# 被审查/状态检查/分支保护拦下、还是草稿、没登录没权限、等超时、网络不通。认不出的归 unknown：回执照实说合不了，不猜
_GH_MERGE_WHY = ((r"head branch was modified|does not match", "head_changed"),
                 (r"merge conflict|not mergeable|\bdirty\b|conflicting", "conflict"),
                 (r"\b409\b", "head_changed"),
                 (r"\breview\b|required status|branch protection|protected branch|\bchecks?\b|\bpolicy\b", "gate_blocked"),
                 (r"\bdraft\b", "draft_locked"),
                 (r"i/o timeout|timed? ?out", "timeout"))


BODY_ARG_MAX = 100 * 1024   # 正文不超过这么多字节时还给 gh 的 --body 参数；过了改走 --body-file -


def gh_why(text):
    """gh 的回话是哪一种原因；认不出是 unknown。"""
    text = str(text or "")
    return next((why for pattern, why in _GH_WHY if re.search(pattern, text, re.I)), "unknown")


def gh_merge_why(text):
    """gh 合并失败的回话是哪一种原因；认不出是 unknown。没列入的按查合并请求的认法（gh_why）换算。"""
    text = str(text or "")
    hit = next((why for pattern, why in _GH_MERGE_WHY if re.search(pattern, text, re.I)), "")
    return hit or LOOKUP_TO_MERGE.get(gh_why(text), gh_why(text))


class GitHubPlatform(Platform):
    name = "github"
    host = "github.com"
    label = "GitHub"
    caps = Caps(merge_request_create=True, merge_request_status=True, review_events=True,
                review_comment=True, ci_status=True, cloud_clone=True, draft_mr=True,
                parse_mr_url=True, mr_refs=True, repo_visibility=True, mr_body_max_chars=65536,
                merge_request_merge=True)

    def parse_remote(self, url):
        text = str(url or "").strip()
        m = REMOTE.match(text) or (MIRROR.match(text) if is_local(text) else None)
        if not m: return None
        path = re.sub(r"/{2,}", "/", m.group(1).strip("/"))   # 多余斜杠归一：组织路径按它比，交给 git 的也是它
        if path.endswith(".git"): path = path[:-4]
        if not path or any(x.isspace() for x in path): return None
        web = "https://github.com/" + path
        return RepoRef(platform=self.name, host="github.com", path=path, slug=path,
                       web_url=web, clone_url=web + ".git")

    def credential_paths(self, cfg):
        return ["~/.config/gh", "~/.git-credentials"]

    def parse_mr_url(self, url):
        """GitHub 合并请求链接：https://github.com/<owner>/<repo>/pull/<n>（后面带 /files、查询串也认）。"""
        text = str(url or "").strip()
        m = re.match(r"^https://github\.com/([^/\s]+/[^/\s]+?)/pull/(\d{1,10})(?:[/?#].*)?$", text, re.I)
        if not m: return None
        ref = self.parse_remote("https://github.com/" + m.group(1))
        return MRLink(repo=ref, number=m.group(2), url=text.split("?", 1)[0].split("#", 1)[0]) if ref else None

    def mr_refs(self, link, run=None, cfg=None, api=None):
        """经 gh pr view 取源分支和目标分支；gh 的执行器由服务注入，平台层不按 PATH 找程序。
        查不到时抛 MrLookupError：按 gh 的回话认原因（编号不存在、没登录或没权限、网络不通、回的不是 JSON），gh 原话带上，调用方脱敏后给人看。"""
        if isinstance(link, str): link = self.parse_mr_url(link)
        if not isinstance(link, MRLink) or link.repo.platform != self.name: raise ValueError("not a GitHub merge-request link")
        if run is None: raise MrLookupError("bad_reply", "GitHub merge-request lookup needs an injected process runner")
        r = run(["gh", "pr", "view", str(link.number), "--repo", link.repo.slug, "--json", "headRefName,baseRefName"], capture_output=True, text=True)
        out = ((getattr(r, "stderr", "") or "") + (getattr(r, "stdout", "") or "")).strip()
        if getattr(r, "returncode", 1): raise MrLookupError(gh_why(out), out)
        try: data = json.loads(getattr(r, "stdout", "") or "{}")
        except ValueError as e: raise MrLookupError("bad_reply", out) from e
        source, target = str(data.get("headRefName") or ""), str(data.get("baseRefName") or "")
        if not source or not target: raise MrLookupError("bad_reply", out)
        return source, target

    @staticmethod
    def _gh(run, cmd):
        """经注入的执行器起一次 gh（合并这条路用）。执行器没给、起不了 gh 是 no_tool；执行器报的查不了（MrLookupError：找不到 gh、等超时）
        换成合并这边的原因码；等超时是 timeout。平台层照旧不按 PATH 找程序。"""
        if run is None: raise MrMergeError("no_tool")
        try: return run(cmd, capture_output=True, text=True)
        except MrLookupError as e: raise MrMergeError(LOOKUP_TO_MERGE.get(e.why, e.why), e.detail) from None
        except TimeoutError as e: raise MrMergeError("timeout") from None
        except OSError as e: raise MrMergeError("no_tool") from None

    @staticmethod
    def _gh_out(r):
        return ((getattr(r, "stderr", "") or "") + (getattr(r, "stdout", "") or "")).strip()

    def mr_info(self, link, run=None, cfg=None, api=None, token=None):
        """经 gh pr view 取合并请求此刻的样子（MRInfo）：状态、是不是草稿、源分支和它的实时提交、目标分支。
        查不到时抛 MrMergeError：按 gh 的回话认原因（找不到、没登录没权限、网络不通、等超时、起不了 gh），gh 原话带上，调用方脱敏后给人看。
        状态不是 open / merged / closed 之一，或者开着却缺头提交、源分支、目标分支：回话不可信，bad_reply。"""
        if isinstance(link, str): link = self.parse_mr_url(link)
        if not isinstance(link, MRLink) or link.repo.platform != self.name: raise ValueError("not a GitHub merge-request link")
        r = self._gh(run, ["gh", "pr", "view", str(link.number), "--repo", link.repo.slug, "--json", "number,title,state,isDraft,headRefName,headRefOid,baseRefName,url"])
        out = self._gh_out(r)
        if getattr(r, "returncode", 1): raise MrMergeError(LOOKUP_TO_MERGE.get(gh_why(out), gh_why(out)), out)
        try: data = json.loads(getattr(r, "stdout", "") or "")
        except ValueError as e: raise MrMergeError("bad_reply", out) from e
        if not isinstance(data, dict): raise MrMergeError("bad_reply", out)
        state = str(data.get("state") or "").strip().lower()
        if state not in ("open", "merged", "closed"): raise MrMergeError("bad_reply", out)
        source, target, head = str(data.get("headRefName") or ""), str(data.get("baseRefName") or ""), str(data.get("headRefOid") or "")
        if state == "open" and not (head and source and target): raise MrMergeError("bad_reply", out)
        return MRInfo(platform=self.name, repo=link.repo, number=str(link.number), url=str(data.get("url") or "") or link.url,
                      title=str(data.get("title") or ""), state=state, draft=bool(data.get("isDraft")),
                      source=source, target=target, head_sha=head, raw=data)

    def merge_mr(self, link, head_sha="", target="", method="merge", delete_branch=False, run=None, cfg=None, api=None, token=None):
        """合并没有变过的合并请求。调用方核对过的 head_sha（源提交）和 target（目标分支）必须给：少了、method 不是 merge / squash / rebase 都是 bad_reply。
        合以前先 mr_info 再查一遍（gh 的 --match-head-commit 只认头提交、不认目标分支，所以目标分支在这里比）：不是打开状态、头提交变了、目标分支变了
        各抛 not_open / head_changed / target_changed，一步都不合。草稿先 gh pr ready 再合；绝不带 --admin、--auto：审查、门禁、分支保护由平台把关，
        拦下了就按回话认原因（head_changed / conflict / gate_blocked / draft_locked / auth / timeout / offline），认不出是 unknown。"""
        head_sha, target = str(head_sha or "").strip(), str(target or "").strip()
        if method not in ("merge", "squash", "rebase") or not head_sha or not target:
            raise MrMergeError("bad_reply", "merging needs a head commit, a target branch and a method of merge, squash or rebase")
        cur = self.mr_info(link, run=run, cfg=cfg)
        if cur.state != "open": raise MrMergeError("not_open", state=cur.state)
        if cur.head_sha.strip().lower() != head_sha.lower(): raise MrMergeError("head_changed", f"expected {head_sha[:12]}, platform has {cur.head_sha[:12]}")
        if cur.target != target: raise MrMergeError("target_changed", f"expected {target}, platform has {cur.target}")
        if cur.draft:
            r = self._gh(run, ["gh", "pr", "ready", cur.number, "--repo", cur.repo.slug])
            out = self._gh_out(r)
            if getattr(r, "returncode", 1): raise MrMergeError("draft_locked" if re.search(r"\bdraft\b", out, re.I) else LOOKUP_TO_MERGE.get(gh_why(out), gh_why(out)), out)
        cmd = ["gh", "pr", "merge", cur.number, "--repo", cur.repo.slug, f"--{method}", "--match-head-commit", cur.head_sha]
        if delete_branch: cmd.append("--delete-branch")
        r = self._gh(run, cmd)
        out = self._gh_out(r)
        if getattr(r, "returncode", 1): raise MrMergeError(gh_merge_why(out), out)
        return {"ok": True, "url": cur.url, "number": cur.number, "head_sha": cur.head_sha, "target": target, "method": method, "delete_branch": bool(delete_branch)}

    def mr_command(self, source, target, title, body, draft=True):
        """建草稿合并请求的 gh 参数形状。执行器不在这里找，避免平台层经 PATH 起程序。
        正文的字节数不大（不超过 BODY_ARG_MAX）照旧 --body 参数；大了改走 --body-file -（标准输入），内容一字不差：一个参数超过约 128KB 时起进程就报 OSError。
        """
        cmd = ["gh", "pr", "create"]
        if draft: cmd.append("--draft")
        cmd += ["--head", source, "--title", title]
        cmd += ["--body", body or title] if len((body or title).encode("utf-8")) <= BODY_ARG_MAX else ["--body-file", "-"]
        if target: cmd += ["--base", target]
        return cmd

    def create_mr(self, repo, source, target, title, body, draft=True, run=None, cwd="", cfg=None):
        ref = self.ensure_ref(repo)
        if run is None: raise RuntimeError("GitHub merge-request creation needs an injected process runner")
        cmd = self.mr_command(source, target, title, body, draft)
        kw = {"capture_output": True, "text": True}
        if len((body or title).encode("utf-8")) > BODY_ARG_MAX: kw.update(input=body or title, encoding="utf-8")   # 正文从标准输入给，按 UTF-8 写，不看实例的语言环境
        if cwd: kw["cwd"] = cwd
        r = run(cmd, **kw)
        out = (getattr(r, "stdout", "") + getattr(r, "stderr", "")).strip()
        if getattr(r, "returncode", 1): raise SystemExit(out or getattr(r, "returncode", 1))
        url = next((x for x in out.split() if x.startswith("https://")), "")
        return MergeRequest(platform=self.name, repo=ref, source=source, target=target, title=title,
                            body=body, draft=draft, url=url, text=out, raw=out)

    def merged_list_command(self, branch):
        """问 gh 这个分支有哪些已合并的合并请求（一条只读查询）。"""
        return ["gh", "pr", "list", "--head", branch, "--state", "merged", "--json", "number,headRefOid", "--limit", "10"]

    def merged_answer(self, repo, branch, tip, run=None, cwd=""):
        self.ensure_ref(repo)
        if run is None: return None
        kw = {"capture_output": True, "text": True}
        if cwd: kw["cwd"] = cwd
        error = None
        try:
            r = run(self.merged_list_command(branch), **kw)
            prs = json.loads(getattr(r, "stdout", "") or "[]") if getattr(r, "returncode", 1) == 0 else []
        except (OSError, ValueError) as e:
            error = e
        if error is not None or not isinstance(prs, list): return None
        prs = [p for p in prs if isinstance(p, dict)]
        if any(p.get("headRefOid") == tip for p in prs): return "merged"
        return "stale" if prs else "none"

    def webhook_verify(self, headers, body, secret):
        """GitHub webhook：X-Hub-Signature-256 签正文；投递号和事件名取 X-GitHub-*。"""
        h = {str(k).lower(): v for k, v in (headers or {}).items()}
        expect = b"sha256=" + hmac.new(str(secret).encode(), body, hashlib.sha256).hexdigest().encode()
        # 两边都按字节比：字符串的 compare_digest 遇到非 ASCII 字符会抛 TypeError，请求就断了连接、不进限流
        if not hmac.compare_digest(str(h.get("x-hub-signature-256", "") or "").encode(), expect):
            return "bad", tr("zh", "webhook.bad_signature")
        did = h.get("x-github-delivery", "")
        if not did: return "bad", tr("zh", "webhook.no_delivery")
        return "ok", {"delivery": did, "event": h.get("x-github-event", "")}

    def review_event(self, kind, payload, event=None):
        if str(kind or "").lower() != self.name or not isinstance(payload, dict): return None
        if event is not None and str(event) != "pull_request": return None   # 给了 webhook 的事件名就只认 pull_request：缺失、为空都不评
        pr = payload.get("pull_request") or {}
        repo = payload.get("repository") or {}
        slug = str(repo.get("full_name") or "")
        raw_number = payload.get("number") or pr.get("number")
        if isinstance(raw_number, int): number = raw_number
        elif isinstance(raw_number, str) and raw_number.isdigit(): number = int(raw_number)
        else: return None
        user = pr.get("user") or {}
        head = pr.get("head") or {}
        base = pr.get("base") or {}
        login = str(user.get("login") or "")
        return ReviewEvent(platform=self.name, kind=self.name, event="pull_request",
                           action=str(payload.get("action") or ""), slug=slug, number=number,
                           title=str(pr.get("title") or ""),
                           url=("https://github.com/" + slug + "/pull/" + str(number)) if slug and number else "",
                           author=login, head=str(head.get("sha") or ""), head_ref=str(head.get("ref") or ""),
                           head_repo=str((head.get("repo") or {}).get("full_name") or ""),
                           base_ref=str(base.get("ref") or ""), body=str(pr.get("body") or ""),
                           draft=bool(pr.get("draft")),
                           bot=user.get("type") == "Bot" or login.endswith("[bot]"), payload=payload)

    def review_ref(self, number):
        return f"refs/pull/{int(number)}/head"

    def review_action(self, event):
        """评审评论动作的模板和参数形状；登记与否由实例 actions/ 决定。"""
        return {"script": 'gh pr review "$ACT_PR" --repo "$ACT_REPO" --comment --body-file "$ACT_FILE"',
                "params": {"repo": r"[\w.-]+/[\w.-]+", "pr": r"[0-9]{1,7}", "file": r"/[\w./ -]{1,300}\.md"},
                "values": {"repo": getattr(event, "slug", ""), "pr": str(getattr(event, "number", "") or "")}}

    def cloud_clone_url(self, ref):
        ref = self.ensure_ref(ref)
        return "https://github.com/" + ref.slug

    def ci_commands(self):
        return {"pr_checks": ["gh", "pr", "checks"], "run_view": ["gh", "run", "view"],
                "run_list": ["gh", "run", "list"], "run_watch": ["gh", "run", "watch"]}

    def commit_ci(self, repo, sha, version="", fetch=None, required_check=DEFAULT_CI_CHECK):
        """GitHub 公开 API 查提交 CI：先看 v 标签对应 Release（已发版的提交不再重复证明），再看 check runs 和 legacy commit status。
        fetch 由调用方注入；接口出错、私有仓库没令牌、分页看不全或还在跑都回 unknown，不猜。"""
        ref = self.ensure_ref(repo)
        if fetch is None: return {"state": "unknown", "detail": "no HTTP fetcher", "source": "none"}
        def api(path):
            return fetch("https://api.github.com/repos/" + ref.slug + path)
        errors = []
        if version:
            try: tags = api("/tags?per_page=100")
            except Exception as e: tags, errors = [], errors + ["tags: " + type(e).__name__]
            want_tag = "v" + version
            tag = next((x for x in tags if isinstance(x, dict) and x.get("name") == want_tag and (x.get("commit") or {}).get("sha") == sha), None) if isinstance(tags, list) else None
            if tag:
                try:
                    rel = api("/releases/tags/" + urllib.parse.quote(tag["name"], safe=""))
                    if isinstance(rel, dict) and rel.get("tag_name") == tag["name"] and not rel.get("draft") and not rel.get("prerelease"): return {"state": "green", "detail": "release " + tag["name"], "source": "release"}
                except Exception as e: errors.append("release: " + type(e).__name__)
        bad_conclusions = ("failure", "cancelled", "timed_out", "action_required", "stale")
        checks, err = None, ""
        try: checks = api("/commits/" + sha + "/check-runs?per_page=100")
        except Exception as e: err = "check-runs: " + type(e).__name__
        complete = not err
        if err: errors.append(err)
        if not err and not (isinstance(checks, dict) and isinstance(checks.get("check_runs"), list)):
            errors.append("check-runs: bad reply"); complete = False; checks = None
        page1_runs = [x for x in (checks.get("check_runs") if isinstance(checks, dict) and isinstance(checks.get("check_runs"), list) else []) if isinstance(x, dict)]
        bad = [x for x in page1_runs if x.get("conclusion") in bad_conclusions]
        if bad: return {"state": "red", "detail": "check-run " + (bad[0].get("name") or "") + " " + (bad[0].get("conclusion") or ""), "source": "ci"}
        raw_total = checks.get("total_count") if isinstance(checks, dict) else None
        if isinstance(raw_total, int) and not isinstance(raw_total, bool):
            total = raw_total
        else:
            total = len(page1_runs)
            if len(page1_runs) >= 100:
                complete = False
                errors.append("check-runs incomplete")
        seen = {}
        for idx, x in enumerate(page1_runs):
            seen[("id", x["id"]) if x.get("id") is not None else ("pos", 1, idx)] = x
        if complete and page1_runs and len(seen) < total:
            for page in range(2, 11):
                more, err = None, ""
                try: more = api("/commits/" + sha + "/check-runs?per_page=100&page=" + str(page))
                except Exception as e: err = "check-runs page " + str(page) + ": " + type(e).__name__
                if err:
                    errors.append(err); complete = False; break
                if not isinstance(more, dict) or not isinstance(more.get("check_runs"), list):
                    errors.append("check-runs page " + str(page) + ": bad reply"); complete = False; break
                more_runs = [x for x in more.get("check_runs") if isinstance(x, dict)]
                if not more_runs:
                    errors.append("check-runs page " + str(page) + ": empty"); complete = False; break
                page_total = more.get("total_count")
                if isinstance(page_total, int) and not isinstance(page_total, bool):
                    total = max(total, page_total)
                page_bad = []
                for idx, x in enumerate(more_runs):
                    seen[("id", x["id"]) if x.get("id") is not None else ("pos", page, idx)] = x
                    if x.get("conclusion") in bad_conclusions: page_bad.append(x)
                if page_bad: return {"state": "red", "detail": "check-run " + (page_bad[0].get("name") or "") + " " + (page_bad[0].get("conclusion") or ""), "source": "ci"}
                if len(seen) >= total: break
            else:
                complete = False
                errors.append("check-runs incomplete")
        runs = list(seen.values())
        try: combined = api("/commits/" + sha + "/status")
        except Exception as e: combined, errors = None, errors + ["status: " + type(e).__name__]
        state = (combined or {}).get("state") if isinstance(combined, dict) else ""
        if state in ("failure", "error"): return {"state": "red", "detail": "commit status " + state, "source": "ci"}
        statuses = (combined or {}).get("statuses") if isinstance(combined, dict) else []
        legacy_done = not statuses or state == "success"
        required = str(required_check or DEFAULT_CI_CHECK)
        required_ok = any(x.get("name") == required and x.get("status") == "completed" and x.get("conclusion") == "success" for x in runs)
        # 非必选检查项的条件跳过（Actions 的 skipped）不算失败；必选汇总 ci-ok 只认 success，由 required_ok 单独把关
        all_success = bool(runs) and all(x.get("status") == "completed" and x.get("conclusion") in ("success", "skipped") for x in runs)
        if complete and total > 0 and runs and len(runs) >= total and legacy_done and all_success and required_ok:
            return {"state": "green", "detail": required + " success", "source": "ci"}
        why = "; ".join(errors) or (required + " not successful" if runs else required + " check run missing")
        return {"state": "unknown", "detail": why, "source": "none"}
