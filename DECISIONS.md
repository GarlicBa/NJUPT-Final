# DECISIONS.md — 重要技术决策记录

| 日期 | 决策 | 原因 |
| --- | --- | --- |
| 2026-12-27 | 视觉规范直接提取自本地个人学术主页源码 `garlicba.github.io-projectpage` | 公开 URL `https://garlicba.github.io/` 当前返回 HTTP 404；本地已授权源码中 `assets/css/homepage.css` 包含完整的真实配色（`--ink: #192b30`、`--body: #354247`、`--muted: #536369`、`--accent: #165b59`、`--rule: #dce3e2`）与排版规则，可保证两个网站视觉一脉相承。 |
| 2026-12-27 | 前端采用 Astro + TypeScript + 原生 CSS（不引入重型 UI 框架） | 零冗余 JS、纯静态输出、原生支持 GitHub Pages 子路径 `/NJUPT-Final/`，利于 SEO 与极速首屏加载，且原生 CSS 变量可直接复用个人主页风格。 |
| 2026-12-27 | 本地检索采用轻量自研中文/别名/拼音/组合评分引擎（静态 JSON 索引） | 南邮期末资料规模在千级以内，纯前端轻量索引无后端依赖、支持课程别名字典（高数/线代/计网/模电等）、拼音与首字母匹配、多词组合和筛选，且兼容 `/NJUPT-Final/` 子路径。 |
| 2026-12-27 | 自动化流水线使用 Python 3.12（`uv` 管理）+ 规则优先、LLM 按需介入 | 本机系统 Python 为 3.9.6，`uv` 已内置 Python 3.12.16；规则+别名词典处理高频课程可零 Token 成本完成，仅低置信度文件进入人工审核或可选模型分类。 |
| 2026-12-27 | 原始大文件与公开静态站严格解耦（`StorageBackend` 抽象） | 3–4GB 资料不入 Git、不入 GitHub Pages；本地开发用 `LocalFileStorage`，上线后平滑切换 `CloudflareR2Storage` 并预留国内镜像下载源。 |
| 2026-12-27 | 多 Agent 协作采用 Orca 独立 Git Worktree 双 Codex CLI Worker 并行 | `web-frontend` 独占 `web/`，`automation-pipeline` 独占 `automation/`，零文件冲突，主控统一审查、合并、端到端实测与 5 视口截图验收。 |
