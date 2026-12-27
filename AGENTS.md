# AGENTS.md — 多 Agent 协作与开发规范

## 1. 团队角色与文件所有权（防冲突边界）

- **主控负责人（Antigravity / personal-assistant）**：
  - 负责架构设计、共享 Schema、项目文档、任务分配、代码审查、分支合并、端到端验证及 5 视口真实浏览器视觉验收。
  - 独占修改：根目录文档（`DESIGN.md`、`ARCHITECTURE.md`、`AGENTS.md`、`ROADMAP.md`、`PROGRESS.md`、`DECISIONS.md`、`README.md` 等）与 `schemas/`。
- **Codex Worker 1（`web-frontend`）**：
  - 在独立 Git Worktree 中工作，独占修改 `web/` 与 `.github/workflows/deploy.yml`。
  - 禁止修改 `automation/` 与根目录文档（除非主控明确要求）。
- **Codex Worker 2（`automation-pipeline`）**：
  - 在独立 Git Worktree 中工作，独占修改 `automation/`（含测试夹具）。
  - 禁止修改 `web/` 与根目录文档（测试中对 README/data 的更新一律使用 pytest `tmp_path` 隔离）。

## 2. 开发与验证红线

1. 所有公开数据必须符合 `schemas/*.schema.json`。
2. 禁止提交任何真实私密信息、凭证、QQ 群号或未授权的真实内部资料。
3. 示例资料必须清晰标注为示例（如 `[示例]`），不得伪造真实校内保密试卷。
4. 每个 Worker 在提交前必须自行运行本模块构建/测试并汇报真实命令输出，不得虚报通过。
5. 未经项目所有者 GarlicBa 明确确认，禁止推送到远程 GitHub、购买付费服务、登录个人账号或修改其现有个人主页。
