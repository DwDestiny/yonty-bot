# site/ · 目录说明（L2）

> 6.10.0 · 2026-12-24 · 维护：Yonty Bot contributors

官网：零构建的静态 GitHub Pages 站点，提交的文件原样发布。改到 `site/**` 的提交推到 `main` 后由 `.github/workflows/pages.yml` 部署。仓库总规矩见根目录 AGENTS.md。

## 成员地图

| 路径 | 放什么 |
| --- | --- |
| `AGENTS.md` | 本说明 |
| `index.html` | 英文默认首页（`lang="en"`） |
| `zh/index.html` | 中文首页（`lang="zh-CN"`）：板块同英文首页，文案和分镜秒数取 `js/data.js` 的 `zh` 块 |
| `docs/index.html` | 英文文档与架构中心：收录 `docs/en/` 全部指南，另有 RPC 方法和 Linux 矩阵表 |
| `css/` | 五份样式表。先加载 `tokens`（设计令牌，唯一允许写字面色值的地方），再按页加载 `base`（重置、布局、顶栏和抽屉、页脚）、`docs`（文档中心）、`sections-top`（Hero、指标条、编辑式分栏、场景画板）、`sections-bottom`（Verify-Gate、演示片、引擎与边界、YCP 与 Quickstart、FAQ） |
| `js/` | `data`（`window.YONTY_DATA`，按语言分 `en`、`zh` 两块，各章跳转秒数写在 `seekSec`）、`app`（唯一的交互脚本，经典脚本，零 ES 模块） |
| `assets/` | `SOURCES.tsv` 来源表（表头加 12 行素材）；图标 `favicon.svg`；4 张场景图 `hero-loft`、`plate-{coordinator-lead,workers-branches,verify-gate}`（`.webp`）；2 张社交预览图 `social-preview.png`、`github-social-preview.png`；`media/` 下 60fps 演示视频 `walkthrough.{mp4,webm}`、封面 `walkthrough-poster.webp`、中英字幕 `walkthrough.{zh,en}.vtt` |
| `sitemap.xml` | canonical 地址和 hreflang；地址变了就来改 |
| `robots.txt` | 放行全站，声明 sitemap 地址 |

## 素材留痕

- 新素材必登 `assets/SOURCES.tsv`：它是 `assets/` 唯一的机检来源和留痕账本，不另设重复目录。5 列制表符 `file`、`source`、`model_or_url`、`license`、`hash`，逐文件记模型或制作工具、许可口径和 `sha256:` 摘要；`file` 写相对 `site/` 的路径，改图必重算哈希。
- 来源表覆盖 `assets/` 下除 `SOURCES.tsv` 外的全部文件。CI 里的 `tests/test_site_static.py` 逐文件强校验：少登、多登、哈希实算对不上、许可口径和来源对不上都红。
- 4 张 S1 场景画板（主画板 `hero-loft` 和 3 张一致编辑的分镜 `plate-*`）都由 `gpt-image-2.6` 在暖光橡木极简工作室（S1）风格下生成；两张社交预览图和 1080p60 的 HyperFrames 演示片（含封面帧）都由上述画板合成衍生。
- AI 生成图，以及用它们合成、渲染出的视觉素材，不在本仓库 MIT 许可的范围内：上面两处的画板、预览图、演示片和封面，`license` 栏都标 `Outside repo MIT`，口径同 [docs/assets/README.md](../docs/assets/README.md) 的“来源与许可”。

## 硬规矩

- 零构建：不引入打包器、`node_modules/` 和生成步骤，提交的就是发布的。
- 零野生色值：HTML、CSS、JS 里的颜色只取设计令牌，不写令牌以外的色值。
- 英文页零中文字符：`index.html`、`docs/index.html` 整份文件里不出现汉字，注释和 meta 也算。
- 不写入任何私人实例信息：真实的用户名、群和用户 ID、应用凭证、云端环境 ID、私人路径都不进 `site/`。
