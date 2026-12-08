"""代码平台登记表的中立模型、能力表和 Platform 基类。

Input:  平台适配器解析出来的远端地址、实例配置、合并请求和评审事件参数
Output: RepoRef / MergeRequest / ReviewEvent / Caps 数据模型，Platform 的默认接口
Pos:    app/platforms/ 的地基。模型是数据，不带凭据；平台适配器各自实现真正的 API 或 CLI 细节
"""

from dataclasses import dataclass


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
    base_ref: str = ""
    draft: bool = False
    bot: bool = False
    payload: object = None


def tr(lang, key, **params):
    """取实例文案。platforms 被 scaffold 拷到实例根旁的 platforms/ 里，i18n.py 总在同一级。"""
    import i18n
    return i18n.tr(lang, key, **params)


class Platform:
    """代码平台接口的默认实现。子类只写这个平台真正不同的部分。"""

    name = ""
    label = ""
    caps = Caps()

    def parse_remote(self, url):
        return None

    def config(self, cfg):
        return dict(((cfg or {}).get("platforms") or {}).get(self.name) or {})

    def enabled(self, cfg):
        return bool(self.config(cfg).get("enabled", True))

    def credential_paths(self, cfg):
        return []

    def create_mr(self, repo, source, target, title, body, draft=True):
        raise NotImplementedError(self.name or self.__class__.__name__)

    def merged_by_mr(self, repo, branch, tip):
        return None

    def review_event(self, kind, payload):
        return None

    def review_action(self, event):
        return {}

    def cloud_clone_url(self, ref):
        return None

    def ci_commands(self):
        return {}

    def ensure_ref(self, repo):
        """repo 已是 RepoRef 就直接用；是远端地址就按本平台的解析器归一。"""
        if isinstance(repo, RepoRef): return repo
        ref = self.parse_remote(str(repo or ""))
        if ref is None: raise ValueError("not a repository remote for platform " + (self.name or "?"))
        return ref
