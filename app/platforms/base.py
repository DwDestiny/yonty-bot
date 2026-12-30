"""代码平台登记表的中立模型、能力表和 Platform 基类。

Input:  平台适配器解析出来的远端地址、实例配置、合并请求和评审事件参数
Output: RepoRef / MergeRequest / MRInfo / ReviewEvent / Caps 数据模型，Platform 的默认接口，判一个地址是不是本地路径的 is_local；
        查不到、合不了合并请求的原因码（LOOKUP_WHY / MERGE_WHY）和 MrLookupError / MrMergeError
Pos:    app/platforms/ 的地基。模型是数据，不带凭据；平台适配器各自实现真正的 API 或 CLI 细节
        取仓库带不带本机存的令牌由平台声明（git_origin、git_user、git_token、git_auth）：没声明的平台永远不带，判法只看整理过的地址
"""

from dataclasses import dataclass
import logging
import re
import urllib.parse


DEFAULT_CI_CHECK = "ci-ok"   # 升级只认这个汇总检查 success；项目可以在实例配置 updates.ci_check 改名


def is_local(text):
    """是本地路径：没带 scheme，也不是 user@host: 的 scp 写法（file:// 也算本地）。网络地址只按 host 认，路径里带不带 github.com 都不算数。"""
    return text[:7].lower() == "file://" or not ("://" in text or re.match(r"^[^/@\s]+@[^:/\s]+:", text))


@dataclass(frozen=True)
class Caps:
    """一个代码平台能替服务做什么。上层只问这张表，不按平台名分支。"""

    merge_request_create: bool = False
    merge_request_status: bool = False
    review_events: bool = False
    review_comment: bool = False
    ci_status: bool = False
    cloud_clone: bool = False
    draft_mr: bool = False
    parse_mr_url: bool = False
    mr_refs: bool = False
    repo_visibility: bool = False   # 查得到仓库对不对外公开（gh repo view），发帖护栏用
    mr_body_max_chars: int = 0   # 合并请求正文的字符上限，有出处才写（GitHub 65536）；0 是没有依据，不拦
    merge_request_merge: bool = False   # 查得到合并请求的实时状态并能合并（mr_info / merge_mr），受控合并通道用


@dataclass(frozen=True)
class RepoRef:
    """一个仓库在一个代码平台上的地址。它是数据，不带凭据。"""

    platform: str
    host: str
    path: str
    slug: str
    web_url: str
    clone_url: str


@dataclass(frozen=True)
class MergeRequest:
    """平台建出来的合并请求。text 是沿用命令行回执的人读文本，raw 是平台原始返回。"""

    platform: str
    repo: RepoRef
    source: str
    target: str
    title: str
    body: str
    draft: bool = True
    number: str = ""
    url: str = ""
    text: str = ""
    raw: object = None


MRResult = MergeRequest


LOOKUP_WHY = ("missing", "no_access", "auth", "no_token", "offline", "bad_reply", "same_name", "timeout", "no_tool", "unknown",
              "proxy_invalid", "proxy_unreachable", "proxy_timeout", "proxy_auth")   # 各平台通用的原因码；proxy_*（#389）是实例配置 platforms.codeup.proxy 这一层出的错，平台没答话，不是平台原话


class MrLookupError(ValueError):
    """平台查不到合并请求的源分支和目标分支。why 是 LOOKUP_WHY 里的原因码（各平台通用，回执按它说可能的原因和下一步）；detail 是平台原话，
    调用方脱敏后放回执最后；code 是平台回的状态码。why 是 proxy_* 时 detail 是服务自己对代理的诊断（按实例语言，只有原因和配置项），不是平台原话，
    回执不把它写成“平台说”。令牌、令牌文件路径不许放进 detail。它是 ValueError：原来接 ValueError 的调用方照旧接得住。"""
    def __init__(self, why="unknown", detail="", code=""):
        super().__init__(detail or why)
        self.why = why if why in LOOKUP_WHY else "unknown"
        self.detail, self.code = str(detail or "")[-300:], str(code or "")


@dataclass(frozen=True)
class MRInfo:
    """合并请求此刻的样子（mr_info 查回来的）。state 是规范小写：open / merged / closed；head_sha 是源分支的实时提交，
    target 是目标分支。受控合并靠它和调用方核对过的 head_sha、target 做双重校验：谁变了都不合。raw 是平台原始返回，不带凭据。"""

    platform: str
    repo: RepoRef
    number: str
    url: str
    title: str
    state: str
    draft: bool
    source: str
    target: str
    head_sha: str
    raw: object = None


MERGE_WHY = ("not_found", "not_open", "head_changed", "target_changed", "draft_locked", "conflict", "gate_blocked", "auth", "no_token", "no_tool",
             "timeout", "offline", "bad_reply", "proxy_invalid", "proxy_unreachable", "proxy_timeout", "proxy_auth", "unsupported", "unknown")   # 查不到、合不了合并请求的原因码（受控合并回执按它说）；proxy_* 是实例配置那一层出的错，不是平台原话
LOOKUP_TO_MERGE = {"missing": "not_found", "no_access": "auth"}   # 查合并请求分支的原因码 → 合并这边同一件事的原因码；没列的（offline、timeout、proxy_* …）两边同名


class MrMergeError(RuntimeError):
    """查不到合并请求的实时状态，或者合并没办成。why 是 MERGE_WHY 里的原因码（认不出归 unknown）；detail 是平台原话或服务的诊断，
    调用方脱敏后放回执最后——令牌、令牌文件路径、代理地址和密码不许放进 detail；code 是平台回的 HTTP 状态码或退出码；
    state 是平台报的合并请求状态（not_open 时带上）。它是 RuntimeError：没办成就是没办成，调用方不许当成功，也不许换个办法再试。"""
    def __init__(self, why="unknown", detail="", code="", state=""):
        super().__init__(detail or why)
        self.why = why if why in MERGE_WHY else "unknown"
        self.detail, self.code, self.state = str(detail or "")[-300:], str(code or ""), str(state or "")


@dataclass(frozen=True)
class MRLink:
    """一个合并请求链接解析出来的仓库和编号。它是数据，不带凭据。"""

    repo: RepoRef
    number: str
    url: str = ""


@dataclass(frozen=True)
class ReviewEvent:
    """一个代码平台归一后的合并请求评审事件。payload 保留平台原始事件。"""

    platform: str
    kind: str
    event: str
    delivery: str = ""
    action: str = ""
    slug: str = ""
    number: int = 0
    title: str = ""
    url: str = ""
    author: str = ""
    head: str = ""
    head_ref: str = ""
    head_repo: str = ""
    base_ref: str = ""
    body: str = ""
    draft: bool = False
    bot: bool = False
    payload: object = None


_SIBLING_I18N = None

def _sibling_i18n():
    """按路径读 platforms/ 旁边的那一份 i18n.py；模块名导入走不通时每条文案都重新执行太贵，加载过一次放着。"""
    global _SIBLING_I18N
    if _SIBLING_I18N is None:
        import importlib.util, os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "i18n.py")
        spec = importlib.util.spec_from_file_location("platforms_sibling_i18n", path)
        _SIBLING_I18N = importlib.util.module_from_spec(spec); spec.loader.exec_module(_SIBLING_I18N)
    return _SIBLING_I18N


def tr(lang, key, **params):
    """取实例文案。platforms 被 scaffold 拷到实例根旁的 platforms/ 里，i18n.py 总在同一级：先按名字导入；导不进（tasks.py 被按路径加载、
    实例目录不在 sys.path）就读同级的那一份，不依赖调用方怎么摆 sys.path。"""
    try:
        import i18n
    except ImportError:
        i18n = _sibling_i18n()
    return i18n.tr(lang, key, **params)


class Platform:
    """代码平台接口的默认实现。子类只写这个平台真正不同的部分。
    调用方（tasks_finish）给什么：run 是起程序的执行器（subprocess.run 一类，起得了 gh 的那一层才给）、cwd 是仓库目录、cfg 是实例配置
    （凭据路径、接口地址）。平台用不着的参数照收不误，调用方就不用按平台分支。"""

    name = ""
    host = ""
    label = ""
    caps = Caps()
    git_origin = ""   # 平台取仓库的 HTTPS 来源（scheme://host，默认端口）。交给 git 的地址和它一字不差才带上本机存的令牌；没声明的平台永远不带
    secret_name = ""  # 项目级密钥里的保留名，供 PR2/PR3 的 psecrets 覆写查找；不是令牌，也不进决策日志

    def parse_remote(self, url):
        return None

    def git_user(self, cfg=None):
        """带上令牌时 HTTP Basic 的用户名。空串是不带。"""
        return ""

    def git_token(self, cfg=None):
        """本机为这个平台存的个人令牌。没配、文件不存在或读不了都返回空串，不抛。"""
        return ""

    def git_auth_accepts(self, spec):
        """这次取仓库的地址在不在本平台声明带令牌的来源里。只看整理过的 spec["clone"]：https、不带用户名密码、不带查询串，
        scheme、host、端口和 git_origin 一字不差（默认端口写不写算一样）才算；没声明 git_origin 的平台不算。不读令牌，请求正文也用它。
        地址写坏了（端口不是数字或超出范围、方括号不配对、NFKC 归一后变样的字符）回答 False、不抛：记一条 warning，只带错误的种类，
        不带地址（它可能带着用户名密码，ValueError 的原文里也有 netloc）。"""
        if not self.git_origin: return False
        try:
            u, o = urllib.parse.urlsplit(str((spec or {}).get("clone") or "")), urllib.parse.urlsplit(self.git_origin)
            port = lambda x: x.port or {"https": 443, "http": 80}.get(x.scheme)
            if (u.scheme, u.hostname, port(u)) != (o.scheme, o.hostname, port(o)): return False
            return u.scheme == "https" and u.username is None and u.password is None and not u.query and not u.fragment
        except ValueError as e:   # 端口不是数字或超出范围、方括号不配对、NFKC 里变样：写坏了的地址不在声明的来源里，不带令牌
            logging.getLogger("bridge").warning("git token origin check turned away a malformed address (%s)", type(e).__name__)
        return False

    def git_auth(self, spec, cfg=None):
        """取仓库带不带本平台的令牌：地址收得下（git_auth_accepts）且本机读得到令牌，返回 (来源, 用户名, 令牌)，否则 None。"""
        if not self.git_auth_accepts(spec): return None
        token, user = self.git_token(cfg), str(self.git_user(cfg) or "").strip()
        return (self.git_origin, user, token) if token and user else None

    def config(self, cfg):
        return dict(((cfg or {}).get("platforms") or {}).get(self.name) or {})

    def enabled(self, cfg):
        return bool(self.config(cfg).get("enabled", True))

    def credential_paths(self, cfg):
        return []

    def webhook_verify(self, headers, body, secret):
        """验这个平台自己的 webhook 签名。返回 ("ok", {"delivery", "event"}) 或 ("bad", 原因)；None 是平台没有 webhook 验法。"""
        return None

    def create_mr(self, repo, source, target, title, body, draft=True, run=None, cwd="", cfg=None):
        raise NotImplementedError(self.name or self.__class__.__name__)

    def merged_answer(self, repo, branch, tip, run=None, cwd=""):
        """平台对“这个分支头是不是经合并请求合进去了”的回答，四选一：
        "merged"（有合并请求的头正是这个分支头）、"stale"（这个分支有已合并的合并请求，但头不是它：合完又提交了）、
        "none"（查到了，没有）、None（平台答不了：不查、起不了程序、回了看不懂的东西）。调用方拿到 None 就当没问过。"""
        return None

    def merged_by_mr(self, repo, branch, tip, run=None, cwd=""):
        """True=平台确认这个 tip 已被合并请求合入；False=平台答得上但没有；None=平台答不了。"""
        answer = self.merged_answer(repo, branch, tip, run=run, cwd=cwd)
        return None if answer is None else answer == "merged"

    def review_event(self, kind, payload, event=None):
        """平台原始的事件 → 归一后的评审事件；不是这个平台的合并请求事件返回 None。
        event 是 webhook 带的事件名：给了（哪怕是空串）就只认这个平台的合并请求事件，没给（None）不判类型、只看正文的形状。"""
        return None

    def review_ref(self, number):
        """按编号取这个平台合并请求代码的远端引用（评审拉合并请求头、tasks.py fetch 取合并请求都用它）；平台没有这种引用是空串，
        fetch 那时退回按源分支名取。"""
        return ""

    def parse_mr_url(self, url):
        """合并请求链接 → MRLink；不是这个平台的合并请求链接返回 None。"""
        return None

    def mr_refs(self, link, run=None, cfg=None, api=None):
        """合并请求的源分支和目标分支：(source, target)。平台答不了时抛 MrLookupError（是 ValueError），带上原因码和平台原话，调用方不给任务继续猜。"""
        raise MrLookupError("unknown", "platform cannot resolve merge-request branches")

    def mr_info(self, link, run=None, cfg=None, api=None, token=None):
        """合并请求此刻的样子（MRInfo）。平台答不了时抛 MrMergeError；没实现的平台按不支持抛，调用方不许拿 mr_refs 的旧答案凑。"""
        raise MrMergeError("unsupported", "platform does not support merge-request lookup")

    def merge_mr(self, link, head_sha="", target="", method="merge", delete_branch=False, run=None, cfg=None, api=None, token=None):
        """合并没有变过的合并请求：先查实时状态，和调用方核对过的 head_sha（源提交）、target（目标分支）一字不差才合，谁变了都抛
        MrMergeError（head_changed / target_changed / not_open），草稿先转正再合。不带 --admin / --auto，不绕平台的审查和门禁。
        成功返回 {"ok": True, url, number, head_sha, target, method, delete_branch}。"""
        raise MrMergeError("unsupported", "platform does not support merge-request merge")

    def review_action(self, event):
        return {}

    def cloud_clone_url(self, ref):
        return None

    def ci_commands(self):
        return {}

    def commit_ci(self, repo, sha, version="", fetch=None, required_check=DEFAULT_CI_CHECK):
        """目标提交的 CI 结论：green / red / unknown。平台答不了时必须是 unknown，调用方退回本机全量。"""
        return {"state": "unknown", "detail": "platform has no commit CI lookup", "source": "none"}

    def ensure_ref(self, repo):
        """repo 已是 RepoRef 就直接用；是远端地址就按本平台的解析器归一。"""
        if isinstance(repo, RepoRef): return repo
        ref = self.parse_remote(str(repo or ""))
        if ref is None: raise ValueError("not a repository remote for platform " + (self.name or "?"))
        return ref
