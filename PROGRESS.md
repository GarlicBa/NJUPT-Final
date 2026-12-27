# PROGRESS.md — 实时项目进度

> 更新时间：2026-12-27

## 已完成里程碑

- **Phase 0（已完成）**：
  - 只读提取本地个人学术主页（`garlicba.github.io-projectpage`）真实设计规范，写入 `DESIGN.md`。
  - 初始化独立仓库 `/Users/garlicba/orca/projects/NJUPT-Final` 并注册至 Orca，完成全部文档与 4 份共享 JSON Schema。
- **Phase 1（已完成并合入 `main` — Codex Worker 1: `codex-web`）**：
  - Astro 5 + TypeScript + 原生 CSS 简约学术静态站，严格遵循 `DESIGN.md` 配色与排版。
  - 20 门课程、64 条清晰标注 `[示例]` 的测试资料与 5 个真实可打开示例文件（PDF / SVG / Markdown / ZIP）。
  - 支持首页即时搜索（中文/别名/拼音/首字母/多词组合/年份与类型筛选）、课程详情页、资料按需预览与下载、LocalStorage 收藏与浏览记录、`/NJUPT-Final/` 子路径、Sitemap 与 GitHub Pages 工作流。
  - 验证：`npm run check`（0 errors / 0 warnings）、`npm run build`（90 pages in 336ms）、`npm run verify`（4 schemas + 1831 内部链接/资源 + 89 sitemap URLs + SHA-256 全部通过）。
  - 视觉验收：已通过真实 Chrome CDP 截取并人工核验 `1440 / 1280 / 768 / 390 / 360px` 五个视口截图（全部 `scrollWidth === innerWidth`，零横向溢出），截图归档于 `docs/screenshots/`。
- **Phase 2（已完成并合入 `main` — Codex Worker 2: `codex-automation`）**：
  - Python 3.12+（`uv` 管理）本地自动化流水线：`LocalInboxAdapter`、SHA-256 去重与版本更新检测、安全只读提取（防 Zip Slip / 宏脚本 / Prompt Injection）、规则+别名分类与低置信度人工拦截、批次审批 CLI（修改重审、幂等防重）、`dry-run`、本地存储上传与校验、公开 JSON 严格白名单脱敏导出、README 标记区块同步、备份与回滚。
  - 验证：`uv run --python 3.12 pytest -v` 全部 **51/51 通过**，并完成真实 `scan -> approve -> publish --dry-run -> publish -> rollback` 端到端命令行实测。

- **Phase 3 / 4（本地实现与离线验证）**
  - 保留本地存储、R2 和备用镜像，新增 GitHub Releases 与 Hugging Face Dataset 两种免绑卡后端。发布、校验、回滚共用存储工厂，下载可选 GitHub 加速前缀或 hf-mirror。
  - 从 `njupt-final` 使用 `probe-download`、`qq-sync`、`qq-notify` 和 `qq-reply`。群文件采集默认关闭，审批沿用私聊身份检查、批次签名和消息去重。
  - 在 `automation/` 运行 `uv run --python 3.12 pytest -v`，**145/145 通过**（新增 45 项）。`ruff check` 和 `ruff format --check` 均通过。远程存储和新增 CLI 测试使用模拟 HTTP，未连接真实账号或上传资料。

## 待维护者确认后推进

- **Phase 3（云端存储与部署）**：按 [部署指引](DEPLOYMENT.md) 创建公开 Release 或 Dataset，配置本地写令牌，完成真实上传、国内宽带与校园网测速并启用 GitHub Pages。R2 为可选备选。
- **Phase 4（Hermes 与 QQ 接入）**：评估 QQ 群文件接入账号风险并决定采集通道（小号 NapCat / 本地 `data/inbox/`）、接入 Hermes 远程审批与每日 22:00（默认关闭）定时任务。
