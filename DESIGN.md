# DESIGN.md — 邮你复习 · NJUPT Final 视觉与交互设计规范

## 1. 视觉溯源（提取自 GarlicBa 个人学术主页）

已通过本地已授权源码 `/Users/garlicba/Desktop/garlicba/garlicba.github.io-projectpage/`（只读查看，未做任何修改）提取 GarlicBa 个人主页的真实设计语言（`assets/css/homepage.css` 与 `_sass/_variables.scss`）：

| 设计维度 | 个人主页原值 | 本项目沿用与中文适配 |
| --- | --- | --- |
| 页面背景 | `#ffffff` 纯白 | `#ffffff` 纯白背景，极浅表头/辅助底色 `#f8faf9` |
| 主标题与强调墨色 (`--ink`) | `#192b30` | `#192b30`（深青炭色，沉稳克制） |
| 正文墨色 (`--body`) | `#354247` | `#354247`（深灰偏青，长文耐看） |
| 次要信息色 (`--muted`) | `#536369` | `#536369`（年份、大小、元数据、页脚） |
| 主题强调/链接色 (`--accent`) | `#165b59` | `#165b59`（标志性学术深青绿，悬停 `#0f4442`） |
| 强调浅底色 (`--accent-soft`) | `#e7f1ee` | `#e7f1ee`（仅少量用于分类/格式微标签或高亮提示） |
| 强调下划线 (`--accent-underline`) | `#578c83` | `#578c83`（链接与重点下划线） |
| 细分割线 (`--rule`) | `#dce3e2` | `#dce3e2`（1px 轻量分割线、表头底边、页眉页脚边线） |
| 标题字体 | `Georgia, "Times New Roman", serif` | `Georgia, "Times New Roman", "Songti SC", "Noto Serif SC", serif` |
| 正文字体 | 系统无衬线字体 | `-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif` |
| 等宽/数字对齐 | `tabular-nums` | 日期、文件大小、年份统一使用 `font-variant-numeric: tabular-nums` |
| 正文行高 | `1.65` | `1.68`（中文字号 `15px–16px`） |
| 内容最大宽度 | `925px–1280px` | 主容器 `max-width: 1020px`，居中，正文左对齐 |
| 顶部导航 | 吸顶白底 + `1px solid var(--rule)` + 底部 `2px` `--accent` 悬停线 | 严格沿用同一吸顶白底极简导航栏 |
| 章节标题 | `h1` 带 `1px solid var(--rule)` 下边框、`letter-spacing: -0.025em` | 严格沿用 |
| 最近更新 | News 列表：`[YYYY-MM-DD]` 粗体等宽数字日期 + 单行条目 | 严格沿用 |

> 说明：公开 URL `https://garlicba.github.io/` 在 2026-12-27 探测返回 HTTP 404，因此本次设计规范直接提取自本地个人主页源码 `garlicba.github.io-projectpage`。

## 2. CSS 变量契约

```css
:root {
  --bg: #ffffff;
  --surface-subtle: #f8faf9;
  --ink: #192b30;
  --body: #354247;
  --muted: #536369;
  --accent: #165b59;
  --accent-hover: #0f4442;
  --accent-soft: #e7f1ee;
  --accent-underline: #578c83;
  --rule: #dce3e2;
  --danger: #b42318;
  --max-width: 1020px;
  --radius: 4px;
  --font-serif: Georgia, "Times New Roman", "Songti SC", "Noto Serif SC", serif;
  --font-sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
  --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
```

## 3. 核心布局与首屏原则

- **首屏直达内容**：1440px / 1280px 桌面端打开首页，第一屏内必须完整呈现：
  1. 简洁标题行（`邮你复习 · NJUPT Final` + 一句话简介 + `由 GarlicBa 创建并持续维护` + `GitHub · 个人主页 · 贡献资料`）
  2. 全局搜索框（支持课程名、别名、拼音、文件名、组合关键词）
  3. 一行紧凑概况（`收录 XX 门课程 · XX 份资料 · 最近更新 YYYY-MM-DD`）
  4. 课程目录核心分类（桌面端 2–3 列纯文字链接列表，点击直达课程页）
- **课程详情页**：面包屑 → 课程标题与简介 → 按资料类型分组的清爽桌面表格（移动端自动转为无横向滚动的紧凑纵向列表）。
- **资料详情与预览页**：独立可分享 URL，PDF 与图片通过显式按钮或懒加载内嵌预览，默认不批量预加载大文件；Office/压缩包提供直接下载。

## 4. 明确禁止的设计风格（验收红线）

- 禁止大面积渐变、巨型 Hero Banner、玻璃拟态、霓虹发光、粒子/开场动画。
- 禁止悬浮卡片墙、夸张圆角与重阴影、四个巨大统计数字卡片、后台仪表盘布局。
- 禁止彩色胶囊标签泛滥、过多 Emoji、营销宣传话术、强制 Star/关注弹窗。
- 禁止未经授权使用南京邮电大学官方校徽；明确标注“由 GarlicBa 维护的非官方公益项目”。
- 移动端（390px、360px）严格零横向溢出（`document.documentElement.scrollWidth <= window.innerWidth`）。
