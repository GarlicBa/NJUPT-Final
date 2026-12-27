# ROADMAP.md — 开发路线图

- [x] **Phase 0：调研与规划**
  - 读取 GarlicBa 本地个人学术主页源码并提取真实视觉规范（`DESIGN.md`）
  - 确定技术栈、共享 JSON Schema 与文件隔离边界（`ARCHITECTURE.md`、`AGENTS.md`）
  - 初始化独立仓库并注册至 Orca，分配双 Codex CLI Worker 并行开发
- [ ] **Phase 1：网站核心功能**（Codex Worker 1）
  - Astro + TypeScript 静态站、简约学术设计系统、`/NJUPT-Final/` 子路径兼容
  - 15+ 课程、50+ `[示例]` 资料与真实可打开 PDF/图片/Markdown/ZIP 示例文件
  - 本地检索（中文/别名/拼音/首字母/组合查询/筛选）、资料按需预览、LocalStorage 收藏
  - 5 视口（1440/1280/768/390/360）真实浏览器截图验收
- [ ] **Phase 2：本地自动化系统**（Codex Worker 2）
  - Python 3.12+ 流水线：`LocalInboxAdapter`、SHA-256 去重、安全内容提取、规则/别名分类与置信度门控
  - 批次审批 CLI（查看/修改重审/确认/取消/幂等防重）、`dry-run`、本地存储上传、公开 JSON 脱敏导出、README 区块同步、备份回滚与全套 pytest
- [ ] **Phase 3：云端存储与部署准备**（需维护者确认后实施）
  - Cloudflare R2 Standard 凭证配置、国内与校园网下载实测、GitHub 远程仓库创建与 Pages 首次部署
- [ ] **Phase 4：Hermes 与 QQ 群文件自动采集**（需维护者确认账号与合规风险后实施）
  - Hermes Agent 接入本地 CLI 审批、QQ 群文件采集适配器评估与验证、每日 22:00 定时扫描（默认关闭）
- [ ] **Phase 5：正式上线与长期维护**
  - 导入真实已审核资料、替换示例数据、隐私与版权最终审查、正式发布
