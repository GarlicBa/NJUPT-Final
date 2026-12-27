# DEPLOYMENT.md — 部署、存储与后续接入方案

## 1. 本地开发与预览

### 前端静态网站（`web/`）

```bash
cd web
npm install
npm run dev      # 本地开发预览（自动挂载 /NJUPT-Final/）
npm run build    # 构建生产版本至 web/dist/
npm run preview  # 本地预览生产构建
```

### 本地自动化流水线（`automation/`）

```bash
cd automation
uv sync --python 3.12
uv run pytest
uv run njupt-final scan --inbox ../data/inbox
uv run njupt-final batch show <batch_id>
uv run njupt-final batch approve <batch_id> --admin GarlicBa
uv run njupt-final publish <batch_id> --dry-run
uv run njupt-final publish <batch_id>
uv run njupt-final rollback <batch_id>
```

## 2. Phase 3：Cloudflare R2 与 GitHub Pages 部署计划（待维护者确认）

1. **GitHub 仓库与 Pages**：
   - 确认创建独立公开仓库 `GarlicBa/NJUPT-Final`（不影响 `garlicba.github.io` 及其他仓库）。
   - 开启 GitHub Pages（Source: GitHub Actions），`.github/workflows/deploy.yml` 负责自动构建 `web/` 并发布至 `https://garlicba.github.io/NJUPT-Final/`。
2. **Cloudflare R2 Standard 对象存储**：
   - 核实当前 R2 免费额度（标准存储 10GB/月、免费出站流量）及限制，创建公开读桶（仅放已审核资料）与私有暂存桶。
   - 在 `.env` 中配置 `R2_*` 凭证（绝不提交至 Git、绝不暴露给前端）。
   - 建议绑定自定义下载子域名（需确认域名费用与 DNS 配置），并在正式上线前实测国内宽带与南邮校园网的下载速度与连通性；必要时启用预留的 `MirrorStorage` 备用下载源。
3. **个人主页入口（待确认）**：
   - 上线稳定后，向维护者提交最小改动方案，在个人学术主页自然增加一个项目链接，经确认后再修改。

## 3. Phase 4：Hermes Agent 与 QQ 群文件采集接入计划（待维护者确认）

1. **数据源适配与风险评估**：
   - 官方 QQ Bot API 主要面向消息收发，通常不提供完整的历史 QQ 群文件目录遍历与批量下载能力。
   - 若使用 `NapCatQQ` + `qq-file-mcp` 读取群文件目录与增量下载，属于第三方协议接入，**存在 QQ 账号风控/冻结风险**，建议仅在评估后使用独立小号或继续使用手动导出至 `data/inbox/`。未经确认绝不安装第三方 QQ 工具或登录个人账号。
2. **Hermes Agent 集成**：
   - 将本地 `njupt-final` CLI 封装为 Hermes 工具，每日 22:00（`Asia/Shanghai`，默认关闭，经测试确认后开启）执行 `scan` 并将中文审批清单发送给管理员。
   - 管理员通过自然语言回复确认/修改/取消，Hermes 调用对应 `batch modify` / `batch approve` / `publish` 命令并回传最终校验结果；若 QQ 主动私聊不稳定，优先以飞书或邮件作为可靠审批通知通道。
