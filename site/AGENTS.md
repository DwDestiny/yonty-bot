# site/ · 目录说明（L2）

> 6.9.2 · 2026-12-24 · 维护：Yonty Bot contributors

官网：零构建的静态 GitHub Pages 站点，提交的文件原样发布。仓库总规矩见根目录 AGENTS.md。

## 成员地图

只列盘上现有的成员；还没落盘的见下节“波次装配说明”。

| 路径 | 放什么 |
| --- | --- |
| `AGENTS.md` | 本说明 |
| `assets/` | `SOURCES.tsv` 来源表；图标 `favicon.svg`；4 张场景图 `hero-loft`、`plate-{coordinator-lead,workers-branches,verify-gate}`（`.webp`）；2 张社交预览图 `social-preview.png`、`github-social-preview.png`；`media/` 下 60fps 演示视频 `walkthrough.{mp4,webm}`、封面 `walkthrough-poster.webp`、中英字幕 `walkthrough.{zh,en}.vtt` |
| `sitemap.xml` | canonical 地址和 hreflang；地址变了就来改 |
| `robots.txt` | 放行全站，声明 sitemap 地址 |

## 波次装配说明

- Wave 1 的并行切片 `site610-css-*`、`site610-js-*` 落盘 `css/`、`js/`；Wave 2 的 `site610-page-*` 落盘 `index.html`、`zh/index.html`、`docs/index.html`；页面齐备后 `site610-ops-seo` 一并落盘 `.github/workflows/pages.yml`，并在根 `AGENTS.md`（L1）登记。落盘一项，成员地图补一项。
- `sitemap.xml` 声明的 `/yonty-bot/`、`/yonty-bot/zh/`、`/yonty-bot/docs/` 在 `pages.yml` 与 Wave 2 页面合入前不触发公网部署；两者合入并开启 GitHub Pages 后，实测三个地址都返回 `200`。
- 整批合并前以工作树 `HEAD` 为准：远端分支由 `fac land` 在整批合并时统一推送，推送前远端分支上没有这些提交。

## 素材留痕

- 新素材必登 `assets/SOURCES.tsv`：它是 `assets/` 唯一的机检来源和留痕账本，不另设重复目录。5 列制表符 `file`、`source`、`model_or_url`、`license`、`hash`，逐文件记模型或制作工具、许可口径和 `sha256:` 摘要；`file` 写相对 `site/` 的路径，改图必重算哈希。
- 来源表覆盖 `assets/` 下除 `SOURCES.tsv` 外的全部文件。
- AI 生成图，以及用它们合成、渲染出的视觉素材，不在本仓库 MIT 许可的范围内，`license` 栏写明 `Outside repo MIT`；口径同 [docs/assets/README.md](../docs/assets/README.md) 的“来源与许可”。

## 硬规矩

- 零构建：不引入打包器、`node_modules/` 和生成步骤，提交的就是发布的。
- 零野生色值：HTML、CSS、JS 里的颜色只取设计令牌，不写令牌以外的色值。
- 英文页零中文字符：`index.html`、`docs/index.html` 整份文件里不出现汉字，注释和 meta 也算。
- 不写入任何私人实例信息：真实的用户名、群和用户 ID、应用凭证、云端环境 ID、私人路径都不进 `site/`。
