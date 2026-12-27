# ARCHITECTURE.md — 系统架构与数据流

## 1. 架构原则

当前总资料规模约 3–4GB，遵循**极简、低成本、零常驻后端、公私分离**原则：

- **公开静态网站（`web/`）**：Astro 5 + TypeScript + 原生 CSS + 轻量客户端检索模块，部署于 GitHub Pages（兼容子路径 `/NJUPT-Final/`）。用户无需登录，且在维护者电脑关机时 7×24 正常访问。
- **公开结构化数据（`data/public/` + `web/src/data/`）**：统一 JSON Schema 约束 `courses.json`、`materials.json`、`updates.json`、`aliases.json`。
- **对象存储层（`automation/src/njupt_final/storage/`）**：统一 `StorageBackend` 接口，Phase 1–2 使用 `LocalFileStorage`，Phase 3 切换 `CloudflareR2Storage`（R2 Standard），并预留 `MirrorStorage` 国内备用下载源接口。原始大文件永不进入 Git。
- **本地自动化流水线（`automation/`）**：Python 3.12+（`uv` 管理），实现扫描 → SHA-256 去重 → 安全文本提取 → 规则/AI 分类 → 生成带批次号审批清单 → 管理员显式确认 → 幂等发布/更新 README/备份与回滚。
- **数据源适配器（`automation/src/njupt_final/sources/`）**：统一 `SourceAdapter` 接口，当前实现 `LocalInboxAdapter`（扫描 `data/inbox/`），Phase 4 接入 `QQGroupFileAdapter`（经评估与确认后）和 Hermes Agent 远程自然语言审批。

## 2. 目录结构

```text
NJUPT-Final/
├── web/                        # [Codex Worker 1 负责] Astro 静态前端网站
│   ├── src/
│   │   ├── layouts/            # BaseLayout（顶部导航、页脚、SEO/OG/Canonical）
│   │   ├── components/         # SearchBox, CourseList, MaterialTable, FavoriteButton 等
│   │   ├── pages/              # 首页、课程详情、资料详情、最近更新、收藏、贡献、关于、404
│   │   ├── lib/                # 搜索索引、拼音/别名匹配、base-path 工具、LocalStorage 收藏
│   │   ├── styles/             # global.css（严格实现 DESIGN.md 变量）
│   │   └── data/               # 构建时读取的公开 JSON 数据（与 data/public/ 同步）
│   ├── public/
│   │   ├── sample-files/       # 少量真实可打开的示例 PDF / 图片 / Markdown / ZIP
│   │   └── robots.txt
│   └── astro.config.mjs        # site + base: '/NJUPT-Final'
├── automation/                 # [Codex Worker 2 负责] Python 3.12+ 本地自动化流水线
│   ├── pyproject.toml
│   ├── src/njupt_final/
│   │   ├── models.py           # 数据模型与公开/私有字段隔离
│   │   ├── storage/            # StorageBackend, LocalFileStorage, CloudflareR2Storage, MirrorStorage
│   │   ├── sources/            # SourceAdapter, LocalInboxAdapter, QQGroupFileAdapter(接口预留)
│   │   ├── pipeline/           # scanner, extractor, classifier, manifest, batch, publisher, rollback
│   │   ├── readme_sync.py      # 仅更新 README 标记区块，不覆盖手工内容
│   │   └── cli.py              # CLI 入口（scan / batch / publish / rollback）
│   └── tests/                  # pytest 全链路单元测试与端到端模拟测试
├── schemas/                    # 共享 JSON Schema（由主控统一维护）
├── data/
│   ├── public/                 # 公开数据快照（可被自动化更新并同步至 web/src/data/）
│   ├── inbox/                  # 本地待导入目录（不提交真实资料）
│   └── private/                # 私有暂存、审批日志、备份（.gitignore 严格忽略）
├── docs/                       # 设计验收截图与补充文档
└── .github/workflows/          # GitHub Pages 自动构建部署
```

## 3. 安全与隐私边界

- 公开 JSON 严格通过白名单字段导出，绝不包含：`qq_group_id`、`qq_user_id`、`chat_log`、`local_path`、`api_token`、`approval_log`、`review_status != approved`、`publish_status != published` 或未脱敏原始文件名。
- 文档提取严格只读：不执行任何宏、脚本、可执行文件，不将文档正文作为系统指令执行（防 Prompt Injection）。
- 审批门禁：未显式 `approve` 的批次无法 `publish`；任何清单修改（排除文件、改分类）自动撤销旧审批状态并要求重新确认；重复审批幂等不重复上传。
