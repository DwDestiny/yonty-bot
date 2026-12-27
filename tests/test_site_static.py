"""官网 site/ 的静态回归：页面落盘且不带预览脚手架、英文页零汉字、相对资源都解析得到、跳章秒数不压字幕块边界、文档中心收全英文指南、
样式只用设计令牌且不超行数、SEO 结构化数据和站点地图对得上、素材来源表覆盖全且哈希实算一致、site/ 里没有真实 ID、实例词和私人路径。

Input:  git 文件清单里的 site/ 全部文件、docs/en/*.md；实例词（test_accept_static.instance_words：家目录、tests/.instance-words、YB_INSTANCE_WORDS）
Output: unittest 结果
Pos:    tests/ 下按功能放的静态测试：纯标准库，不联网、不启浏览器。site/AGENTS.md 里官网硬规矩的机检；
        页面文案、样式、布局本身看截图和量数，不在这里断言。扫仓库文件只走 tests/bases.py 的 repo_files（git ls-files），新文件先 git add 才会被扫到。
"""
import hashlib
import json
import os
import posixpath
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bases import ROOT, repo_files  # noqa: E402
from test_accept_static import instance_words  # noqa: E402
from test_repo_docs import REAL_ID  # noqa: E402

MAX_LINES = 600            # 新源码的行数上限
L2_MAX = 8192              # site/AGENTS.md（L2）的字节数上限，同 test_repo_docs
SEEK_MARGIN = 0.05         # 跳章秒数离字幕块起止边界至少这么远：正好跳到边界上，新旧两行字幕会叠在一起
PAGES = ('site/index.html', 'site/zh/index.html', 'site/docs/index.html')   # 官网三页，缺任何一页测试就红
MEDIA_SUFFIXES = ('.webp', '.png', '.svg', '.mp4', '.webm', '.vtt')
HOME_PAGES = ('site/index.html', 'site/zh/index.html')   # 带首屏视频位和 60fps 影片的页面
ENGLISH_PAGES = ('site/index.html', 'site/docs/index.html')
TOKEN_FREE_CSS = ('site/css/base.css', 'site/css/sections-top.css', 'site/css/sections-bottom.css', 'site/css/docs.css')

# 预览脚手架和占位文字：模式都写成小写，对整份页面转小写以后查
SCAFFOLDING = (
    ('type="module"', re.compile(r'\btype\s*=\s*["\']module["\']')),
    ('.golden-switcher / .golden-state-banner', re.compile(r'\.golden-(?:switcher|state-banner)')),
    ('data-gate-edge="missing"', re.compile(r'\bdata-gate-edge\s*=\s*["\']missing["\']')),
    ('lorem ipsum', re.compile(r'lorem\s+ipsum')),
    ('TODO: / FIXME:', re.compile(r'\b(?:todo|fixme)\s*:')),
    ('[object Object]', re.compile(r'\[object\s+object\]')),
)
CJK = re.compile(r'[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef\U00020000-\U000323af]')   # 汉字各扩展区、假名、谚文、中日韩标点和全角
HEX = re.compile(r'#[0-9a-fA-F]{3,8}\b')
COLOR_FN = re.compile(r'\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(')
BARE_TRACK = re.compile(r'[\d.]*fr\b')   # 没包进 minmax(0, …) 的 fr 轨道：最小宽度是内容宽度，窄屏下长命令会把网格撑出去
VTT_TIME = r'(?:(\d{2,}):)?(\d{2}):(\d{2})[.,](\d{3})'
VTT_CUE = re.compile('^' + VTT_TIME + r'\s*-->\s*' + VTT_TIME + r'(?:[ \t]+[^\r\n]*)?$', re.M)
OUTSIDE = 'Outside repo MIT'   # 生成图和用它们合成、渲染出的素材不在仓库 MIT 许可里，见 docs/assets/README.md
ORIGINAL_SUFFIXES = ('.svg', '.vtt')   # 原创矢量图和手写字幕


def site_files(*suffixes):
    """site/ 下 git 管着的文件，后缀在 suffixes 里（不给就全要）：[(相对仓库根的路径, 绝对 Path)]，按路径排序。"""
    return sorted((p.relative_to(ROOT).as_posix(), p) for p in repo_files('site') if p.is_file() and (not suffixes or p.suffix in suffixes))


def read_text(path):
    return path.read_text(encoding='utf-8')


def attr(tag, name):
    """一个 HTML 标签里某个属性的值（单双引号都认）；没有返回 None。"""
    m = re.search(r'\b' + name + r'\s*=\s*["\']([^"\']*)["\']', tag, re.I)
    return m.group(1) if m else None


def page_lang(text):
    """页面 <html lang> 归一成 site/js/data.js 的语言键（en / zh），同 site/js/app.js：zh-CN、zh-Hant-TW 都算 zh，没写算 en。"""
    return (attr(re.search(r'<html\b[^>]*>', text).group(), 'lang') or 'en').lower().split('-')[0]


def tag_attrs(text, *names):
    """整份 HTML 里 names 这些属性的出现：[(属性名小写, 值)]，按出现顺序。"""
    return [(m.group(1).lower(), m.group(2)) for m in re.finditer(r'\b(' + '|'.join(names) + r')\s*=\s*["\']([^"\']*)["\']', text, re.I)]


def local_targets(rel, values):
    """页面 rel 里 values 这些相对引用解析到仓库里的路径；绝对地址、协议相对地址、纯锚点、空值不要。目录引用按 index.html 算。"""
    base, out = posixpath.dirname(rel), []
    for v in values:
        v = v.strip()
        if not v or v.startswith(('#', '//')) or re.match(r'[A-Za-z][A-Za-z0-9+.-]*:', v):
            continue
        path = v.split('#', 1)[0].split('?', 1)[0]
        if path:
            out.append(posixpath.normpath(posixpath.join(base, path)) + ('/index.html' if path.endswith('/') else ''))
    return out


def vtt_seconds(hour, minute, second, milli):
    return int(hour or 0) * 3600 + int(minute) * 60 + int(second) + int(milli) / 1000


def vtt_cues(text):
    """WebVTT 里每条字幕的起止秒：[(起, 止)]。只认“时间戳 --> 时间戳”的行，行尾的 cue 设置不理。"""
    return [(vtt_seconds(*m.group(1, 2, 3, 4)), vtt_seconds(*m.group(5, 6, 7, 8))) for m in VTT_CUE.finditer(text)]


def js_seeks(text):
    """site/js/data.js 里各语言章节的 seekSec，按出现顺序：{语言: [秒, ...]}。语言块按缩进最浅的“键: {”行分开。"""
    keys = [(m.start(), m.group(2), len(m.group(1))) for m in re.finditer(r'(?m)^([ \t]*)(\w+)\s*:\s*\{\s*$', text)]
    if not keys:
        return {}
    depth = min(indent for _pos, _lang, indent in keys)
    blocks = sorted((pos, lang) for pos, lang, indent in keys if indent == depth)
    out = {}
    for i, (pos, lang) in enumerate(blocks):
        end = blocks[i + 1][0] if i + 1 < len(blocks) else len(text)
        out[lang] = [float(x) for x in re.findall(r'\bseekSec\s*:\s*(\d+(?:\.\d+)?)', text[pos:end])]
    return out


def declarations(css):
    """样式表里每条声明（属性, 值）。注释先去掉，只取最内层花括号里的内容：选择器、@media 条件里的冒号都不算。"""
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    for block in re.finditer(r'\{([^{}]*)\}', css):
        for decl in block.group(1).split(';'):
            if ':' in decl:
                prop, value = decl.split(':', 1)
                yield prop.strip().lower(), value


def jsonld_types(text):
    """页面里每段 JSON-LD 解析后的 @type（@graph 里的也算）。写坏了直接抛 JSONDecodeError。"""
    types = []
    for block in re.findall(r'<script\b[^>]*\btype\s*=\s*["\']application/ld\+json["\'][^>]*>(.*?)</script>', text, re.I | re.S):
        data = json.loads(block)
        for node in data if isinstance(data, list) else data.get('@graph', [data]):
            if isinstance(node, dict):
                types.append(node.get('@type'))
    return types


def privacy_hits(rel, data, words):
    """一个文件里像真实 ID、实例数据、私人路径的地方：[“第几行 说明了什么”]。
    文本按 UTF-8 读；带 NUL 字节的媒体按忽略错误解码也扫一遍：元数据里同样可能带路径。"""
    text = data.decode('utf-8', 'ignore' if b'\0' in data else 'replace')
    found = [(m.start(), '含疑似真实 ID ' + m.group()) for m in REAL_ID.finditer(text)]
    found += [(m.start(), '含私人路径 /home/') for m in re.finditer('/home/', text)]
    found += [(n, f'含实例数据：{w}') for w in words for n in [text.find(w)] if n >= 0]
    return [f'第 {text.count(chr(10), 0, pos) + 1} 行 {why}' for pos, why in sorted(found)]


class SiteStaticTest(unittest.TestCase):
    def test_pages_exist_and_no_preview_scaffolding(self):
        pages = dict(site_files('.html'))
        for rel in PAGES:
            self.assertIn(rel, pages, f'缺 {rel}')
        for rel, path in pages.items():
            text, low = read_text(path), read_text(path).lower()
            for name, pattern in SCAFFOLDING:
                self.assertIsNone(pattern.search(low), f'{rel} 还留着预览脚手架或占位文字：{name}')
            self.assertLessEqual(len(text.splitlines()), MAX_LINES, f'{rel} 超过 {MAX_LINES} 行：拆文件或精简，页面文件和新源码一个上限')

    def test_video_recovered_clears_film_status(self):
        text = read_text(ROOT / 'site/js/app.js')
        m = re.search(r'function videoRecovered\(\)\s*\{.*?\n  \}', text, re.S)
        self.assertIsNotNone(m, 'site/js/app.js 找不到 videoRecovered()')
        call = re.search(r'setFilmStatus\((.*)\);', m.group(0))
        self.assertIsNotNone(call, 'videoRecovered() 恢复时必须调用 setFilmStatus 清除损坏态文字')
        # 减少动效开着时状态栏本来就是 ui.still（暂停提示）：恢复后放回去，不能一并抹掉；没开才清空
        self.assertEqual(call.group(1), 'reducedMotion ? ui.still : ""', 'videoRecovered() 要按减少动效开关还原状态栏')

    def test_english_pages_zero_cjk(self):
        for rel in ENGLISH_PAGES:
            text = read_text(ROOT / rel)
            found = [(text.count('\n', 0, m.start()) + 1, m.group()) for m in CJK.finditer(text)]
            where = '、'.join(f'第 {n} 行 {ch}' for n, ch in found[:5])
            self.assertEqual([], found, f'{rel} 出现 {len(found)} 个中文字符（注释和 meta 也算）：{where}')

    def test_local_assets_video_slots_and_non_boundary_seek(self):
        pages, js = dict(site_files('.html')), read_text(ROOT / 'site/js/data.js')
        vtts = {rel: vtt_cues(read_text(path)) for rel, path in site_files('.vtt')}
        self.assertTrue(vtts, 'site/ 下没有字幕文件')
        for rel, cues in vtts.items():
            self.assertTrue(cues, f'{rel} 没解析出字幕块')
            for (_a, end), (start, _b) in zip(cues, cues[1:]):
                self.assertLessEqual(end, start, f'{rel} 字幕块起止乱序：{end} 晚于下一块的开头 {start}')
        for plate in re.findall(r'\bplate\s*:\s*["\']([^"\']+)["\']', js):
            self.assertTrue((ROOT / 'site' / plate).is_file(), f'site/js/data.js 的章节图不在：{plate}')
        seek_lists = []
        for rel, path in pages.items():
            text = read_text(path)
            for target in local_targets(rel, [v for _n, v in tag_attrs(text, 'href', 'src', 'poster')]):
                self.assertTrue(target.startswith('site/') and '..' not in target.split('/'), f'{rel} 的引用跑出 site/：{target}')
                if not (ROOT / target).is_file():
                    self.fail(f'{rel} 引用的文件不在：{target}')
            if rel not in HOME_PAGES:
                continue
            lang = page_lang(text)
            self.assertRegex(text, r'\bdata-veo-slot\s*=\s*["\']hero["\']', f'{rel} 缺首屏视频位 data-veo-slot="hero"')
            film = re.search(r'<video\b[^>]*\bdata-demo-slot\s*=\s*["\']walkthrough["\'][^>]*>(.*?)</video>', text, re.S)
            self.assertIsNotNone(film, f'{rel} 缺 data-demo-slot="walkthrough" 的影片')
            kinds = {posixpath.splitext(v)[1] for _n, v in tag_attrs(film.group(1), 'src')}
            for kind in ('.webm', '.mp4', '.vtt'):
                self.assertIn(kind, kinds, f'{rel} 的 walkthrough 影片缺 {kind} 引用')
            seeks = [float(v) for v in re.findall(r'\bdata-seek\s*=\s*["\']([^"\']*)["\']', text)]
            self.assertTrue(seeks, f'{rel} 没有带 data-seek 的章节按钮')
            self.assertEqual(seeks, js_seeks(js).get(lang), f'{rel} 的 data-seek 和 site/js/data.js 里 {lang} 章节的 seekSec 不是同一组秒数：'
                             '按钮没写 data-seek 时回落到 seekSec，两边必须一致')
            seek_lists.append((f'{rel} data-seek', seeks))
        seek_lists += [(f'site/js/data.js {lang} seekSec', seeks) for lang, seeks in js_seeks(js).items()]
        self.assertIn('site/index.html data-seek', [name for name, _s in seek_lists], '自测：首页的 data-seek 要查得到')
        self.assertIn('site/js/data.js en seekSec', [name for name, _s in seek_lists], '自测：data.js 的 en 章节要查得到')
        self.assertEqual([0.0, 3.6, 7.6, 11.3], js_seeks(js).get('zh-CN'.lower().split('-')[0]), '自测：data.js 的 zh 章节要查得到，zh-CN 首页归一以后查的就是它')
        self.assertEqual(['en', 'zh'], [page_lang(t) for t in ('<html lang="en">', '<html lang="zh-CN">')], '自测：<html lang> 要归一成 data.js 的语言键，不归一 zh-CN 首页查不到章节')
        for name, seeks in seek_lists:
            for rel, cues in vtts.items():
                self.assertLessEqual(len(seeks), len(cues), f'{name} 有 {len(seeks)} 章，{rel} 只有 {len(cues)} 块字幕，章节对不上字幕块')
                for idx, sec in enumerate(seeks):
                    start, end = cues[idx]
                    self.assertTrue(start <= sec < end, f'{name} 第 {idx + 1} 章的 {sec} 秒不在 {rel} 对应的第 {idx + 1} 块（{start}–{end} 秒）里')
                    if sec != 0:
                        for edge in (start, end):
                            self.assertGreaterEqual(round(abs(sec - edge), 6), SEEK_MARGIN,
                                                    f'{name} 第 {idx + 1} 章跳到 {sec} 秒，压在 {rel} 的字幕块边界 {edge} 秒上：'
                                                    '正好跳到边界会叠出两行字幕，往块里挪（比如块起点 +0.1 秒）')

    def test_docs_hub_covers_all_en_guides(self):
        hub = read_text(ROOT / 'site/docs/index.html')
        guides = sorted(p.name for p in repo_files('docs/en') if p.is_file() and p.suffix == '.md' and p.parent == ROOT / 'docs' / 'en')
        self.assertTrue(guides, 'docs/en/ 下没扫到英文指南')
        for name in guides:
            self.assertRegex(hub, r'href="[^"]*/docs/en/' + re.escape(name) + r'"', f'docs/en/{name} 没有收录进 site/docs/index.html（要写成链接）')
        for name in set(re.findall(r'docs/en/([A-Za-z0-9_.-]+\.md)', hub)):
            self.assertIn(name, guides, f'site/docs/index.html 链到了不存在的 docs/en/{name}')

    def test_css_tokens_discipline_and_line_limits(self):
        for rel in TOKEN_FREE_CSS:
            for prop, value in declarations(read_text(ROOT / rel)):
                value = re.sub(r'url\([^)]*\)', '', value)   # url(#filter) 这类片段引用不是色值
                found = HEX.search(value) or COLOR_FN.search(value)
                self.assertIsNone(found, f'{rel} 写了令牌以外的色值：{prop}: {value.strip()}，改用 var(--…)，要新颜色先加进 tokens.css')
                if prop == 'grid-template-columns':
                    bare = BARE_TRACK.search(re.sub(r'minmax\([^)]*\)', '', value))
                    self.assertIsNone(bare, f'{rel} 的 {prop} 有没包 minmax(0, …) 的 {bare.group() if bare else ""} 轨道：{value.strip()}，'
                                            '窄屏下长命令会把网格撑出横向溢出')
        css, js = site_files('.css'), site_files('.js')
        self.assertLessEqual(set(TOKEN_FREE_CSS), {rel for rel, _p in css}, '自测：要卡色值的样式表都要量得到')
        self.assertLessEqual({'site/js/app.js', 'site/js/data.js'}, {rel for rel, _p in js}, '自测：要卡行数的脚本都要量得到')
        for rel, path in css + js:
            self.assertLessEqual(len(read_text(path).splitlines()), MAX_LINES, f'{rel} 超过 {MAX_LINES} 行：新源码一个文件一个功能，拆文件')
        self.assertLessEqual((ROOT / 'site/AGENTS.md').stat().st_size, L2_MAX, 'site/AGENTS.md 超过 8KB：只写目录职责和成员清单，细节放文件头或 docs/')

    def test_seo_jsonld_sitemap_robots(self):
        canonicals = {}
        for rel, path in site_files('.html'):
            text = read_text(path)
            link = re.search(r'<link\b[^>]*\brel\s*=\s*["\']canonical["\'][^>]*>', text, re.I)
            self.assertIsNotNone(link, f'{rel} 缺 canonical')
            canonicals[rel] = attr(link.group(), 'href') or ''
            self.assertRegex(canonicals[rel], r'^https://\S+', f'{rel} 的 canonical 不是绝对 HTTPS 地址：{canonicals[rel]}')
            if rel not in HOME_PAGES:
                continue
            types = jsonld_types(text)
            for kind in ('SoftwareApplication', 'FAQPage'):
                self.assertIn(kind, types, f'{rel} 的 JSON-LD 缺 {kind}')
            for key in ('og:image', 'twitter:image'):
                meta = re.search(r'<meta\b[^>]*\b(?:property|name)\s*=\s*["\']' + re.escape(key) + r'["\'][^>]*>', text, re.I)
                image = attr(meta.group(), 'content') if meta else None
                self.assertRegex(image or '', r'^https://\S+', f'{rel} 的 {key} 缺失或不是绝对 HTTPS 地址：{image}')
            alternates = [tag for tag in re.findall(r'<link\b[^>]*>', text, re.I)
                          if 'alternate' in (attr(tag, 'rel') or '').split() and attr(tag, 'hreflang')]
            self.assertTrue(alternates, f'{rel} 缺 hreflang')
            for tag in alternates:
                self.assertRegex(attr(tag, 'href') or '', r'^https://\S+', f'{rel} 的 hreflang 地址不是绝对 HTTPS：{attr(tag, "href")}')
        ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
        locs = [loc.text for loc in ET.fromstring((ROOT / 'site/sitemap.xml').read_bytes()).findall('s:url/s:loc', ns)]
        self.assertEqual(3, len(locs), f'site/sitemap.xml 要收录 3 个 canonical 地址，现在是 {locs}')
        self.assertEqual(3, len(set(locs)), f'site/sitemap.xml 的地址重复了：{locs}')
        origin = urlparse(canonicals['site/index.html']).netloc
        for loc in locs:
            self.assertEqual(origin, urlparse(loc or '').netloc, f'site/sitemap.xml 的地址和首页不在同一个域：{loc}')
        for rel, url in canonicals.items():
            self.assertIn(url, locs, f'site/sitemap.xml 没收录 {rel} 的 canonical：{url}')
        declared = re.search(r'(?m)^Sitemap:\s*(\S+)', read_text(ROOT / 'site/robots.txt'))
        self.assertIsNotNone(declared, 'site/robots.txt 没声明 Sitemap:')
        self.assertEqual(origin, urlparse(declared.group(1)).netloc, f'robots.txt 的 Sitemap 和站点不在同一个域：{declared.group(1)}')

    def test_sources_tsv_covers_all_media_with_valid_sha256(self):
        raw = (ROOT / 'site/assets/SOURCES.tsv').read_bytes()
        self.assertNotIn(b'\r', raw, 'site/assets/SOURCES.tsv 不能有 CRLF')
        lines = raw.decode('utf-8').split('\n')
        self.assertEqual(['file', 'source', 'model_or_url', 'license', 'hash'], lines[0].split('\t'), 'SOURCES.tsv 表头不对')
        rows = {}
        for line in lines[1:]:
            if not line:
                continue
            parts = line.split('\t')
            self.assertEqual(5, len(parts), f'SOURCES.tsv 不是 5 列制表符：{line[:80]}')
            self.assertTrue(all(parts), f'SOURCES.tsv 有空列：{line[:80]}')
            self.assertNotIn(parts[0], rows, f'SOURCES.tsv 重复登记：{parts[0]}')
            rows[parts[0]] = parts
        listed = {'site/' + f for f in rows}
        actual = {rel for rel, _p in site_files(*MEDIA_SUFFIXES)} | {rel for rel, _p in site_files() if rel.startswith('site/assets/')}
        actual.discard('site/assets/SOURCES.tsv')
        self.assertTrue(rows and actual, '自测：来源表和 site/ 下的素材都要扫得到')
        self.assertEqual([], sorted(actual - listed), f'这些素材没登进 SOURCES.tsv：{sorted(actual - listed)[:8]}')
        self.assertEqual([], sorted(listed - actual), f'SOURCES.tsv 登记的文件不在 site/ 里：{sorted(listed - actual)[:8]}')
        generated = {Path(f).stem for f, (_file, source, *_rest) in rows.items() if source == 'generated'}
        for file, (_f, source, made, license_line, digest) in sorted(rows.items()):
            real = 'sha256:' + hashlib.sha256((ROOT / 'site' / file).read_bytes()).hexdigest()
            self.assertEqual(digest, real, f'SOURCES.tsv 里 {file} 的哈希不对：改了素材要重算 sha256')
            if file.endswith(ORIGINAL_SUFFIXES):
                self.assertEqual('MIT', license_line, f'{file} 是原创矢量图或字幕，license 应为 MIT：{license_line}')
            elif source == 'generated' or any(stem in made for stem in generated):
                self.assertTrue(license_line.startswith(OUTSIDE), f'{file} 是 AI 生成图或它的衍生物，license 要写 {OUTSIDE}：{license_line}')
            else:
                self.assertTrue(license_line == 'MIT' or license_line.startswith(OUTSIDE + ' ('), f'{file} 的 license 写法不对：{license_line}')

    def test_site_privacy_and_no_real_ids(self):
        fake = 'ou' + '_0f1e2d3c4b5a'   # 拼出来写，免得这个文件自己被仓库的 ID 扫描扫到
        sample = f'干净的一行\nOWNER = "{fake}"\npath = "/home/someone/x"\n'
        self.assertEqual(['第 2 行 含疑似真实 ID ' + fake, '第 3 行 含实例数据：/home/someone', '第 3 行 含私人路径 /home/'],
                         privacy_hits('site/x.txt', sample.encode(), ['/home/someone']), '自测：三种泄漏都要认得出')
        words, hits = instance_words(), []
        for rel, path in site_files():
            hits += [f'{rel} {why}' for why in privacy_hits(rel, path.read_bytes(), words)]
        self.assertEqual([], hits, 'site/ 里写了私人实例信息：\n' + '\n'.join(hits))


if __name__ == '__main__':
    unittest.main()
