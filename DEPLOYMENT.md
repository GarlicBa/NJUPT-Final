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

## 2. 免绑卡上线，两种方案任选其一

在仓库根目录复制 `.env.example` 为 `.env`，执行 `chmod 600 .env`。从 `automation/` 运行命令，在本机用 `uv run --env-file ../.env` 注入配置。不要将此文件交给前端或提交到 Git。两种方案都需要先核实资料公开授权、隐私和平台使用条款，控制在免费额度内。一次发布只写一个主源。

### GitHub Releases 与可选加速镜像

1. 在已获授权的公开仓库创建并发布可编辑的 `materials-public` Release。不要使用草稿或锁定的 Release。单个资产须小于 2 GiB，留意每个 Release 的资产数限制。
2. 设置 `NJUPT_STORAGE_BACKEND=github-releases`、`GITHUB_REPO=GarlicBa/NJUPT-Final` 和仅该仓库可写 Contents 的 `GITHUB_TOKEN`。如使用其他简单标签名，同步修改 `GITHUB_RELEASE_TAG`。可选的 `GITHUB_MIRROR_PREFIX` 应为可信 HTTPS 代理前缀，后面会拼接完整的 `https://github.com/…` 地址。留空使用官方链接。
3. 按下方流程发布一个已审核批次。资产名为 `materials-<完整 storageKey 的 SHA-256>.<扩展名>`，不同版本各自保留。对比官方链接和加速链接，确认下载字节一致再部署站点。

### Hugging Face Dataset 与 hf-mirror

1. 创建公开、无需申请访问的 Dataset，例如 `GarlicBa/njupt-final-materials`。初始化 `main` 分支（可先创建数据集说明）。使用支持普通 Git 文件和 Git LFS 的仓库。
2. 设置 `NJUPT_STORAGE_BACKEND=hf-dataset`、`HF_DATASET_REPO` 和仅该数据集可写的 `HF_TOKEN`。上传与回读使用 `HF_API_BASE_URL=https://huggingface.co`，只向可信 Hub 提供写凭据。公开地址默认使用 `HF_PUBLIC_BASE_URL=https://hf-mirror.com`。
3. 按下方流程发布。文件位于 `main` 的 `materials/`，Hub 预检会选择普通文件或 Git LFS 上传。对比主源与 `https://hf-mirror.com/datasets/<owner>/<repo>/resolve/main/<storageKey>`。镜像同步可能滞后，必要时把公开地址改回官方源。仅支持 Xet 上传的仓库需要另选兼容仓库。删除主分支文件不会清除 Git 历史。

### 发布、测速与回滚

在 `automation/` 执行。默认公开目录为 `data/public/`。若要接入现有静态站，请在扫描时指定 `--public-dir ../web/src/data`，发布会沿用该目录。先核对扫描结果，再将下例的 `BATCH_ID` 设为实际批次号。仅限维护者批准后进行真实上传。

```sh
uv run --env-file ../.env njupt-final scan --inbox ../data/inbox --public-dir ../web/src/data
uv run --env-file ../.env njupt-final batch show "$BATCH_ID"
uv run --env-file ../.env njupt-final batch approve "$BATCH_ID" --admin GarlicBa
uv run --env-file ../.env njupt-final publish "$BATCH_ID" --dry-run
uv run --env-file ../.env njupt-final publish "$BATCH_ID"
```

`publish --storage-backend` 可单次覆盖环境配置。试运行全程离线，不能验证远端权限。真实上传需要单个文件大小的本地临时空间。发布时按 SHA-256 校验源文件及主源回读结果，生成的静态索引只含公开地址。已生成的索引不会因修改环境变量自动改写。切换镜像时须更新相关 `downloadPath` 并重新构建。独立的 `MIRROR_PUBLIC_BASE_URL` 按原始对象路径拼接，要求自行同步，调用方验证后可用 `MirrorStorage.set_health(primary=False, mirror=True)` 切换，CLI 默认保留主源。

从公开索引取同一文件的哈希和两条公开链接，在校园网及国内宽带分别运行以下命令。测速会完整下载每个文件并测试分段请求。不要传入带凭证的地址。

```sh
uv run njupt-final probe-download --url "$ORIGIN_URL" --url "$MIRROR_URL" --expected-sha256 "$SHA256"
```

如需撤销，保留原仓库、标签或 API 配置及写权限，按发布逆序执行 `uv run --env-file ../.env njupt-final rollback "$BATCH_ID"`。仅删除该批次新建的对象。远端写入时断线可能留下未记入事务的对象，重试前先核对主源和私有事务日志。回滚无法撤回外部缓存或已下载的副本。

## 3. GitHub Pages 与可选 Cloudflare R2

1. 维护者确认后在独立项目仓库启用 Pages，选择 GitHub Actions。先在 `web/` 运行 `npm run check`、`npm run build` 与 `npm run verify`。现有前端校验要求示例使用站内 `sample-files/`，远端示例测试请用隔离目录。核对公开索引后再单独批准推送，工作流将部署到 `https://garlicba.github.io/NJUPT-Final/`。CLI 不会推送或修改个人主页。
2. 如后续具备开通条件，可选 `NJUPT_STORAGE_BACKEND=r2`，用 `uv sync --extra r2` 安装 SDK，运行时保留 `--extra r2`。配置 `R2_*`，公开桶和私有暂存桶必须不同。开通前重新核实免费额度、计费与域名成本。

## 4. QQ 小号采集与大号审批

仅限授权的本机环境，第三方协议存在账号限制或冻结风险。默认手动导入。获准后设置回环地址 `ONEBOT_BASE_URL`、非空 `ONEBOT_TOKEN`、大号 `ADMIN_QQ_ID`。仅采集命令还需 `QQ_COLLECTOR_ENABLED=true`。以下命令使用同一私有状态目录，可用 `--state-dir` 覆盖。

```sh
uv run --env-file ../.env njupt-final qq-sync --group-id "$GROUP_ID" --inbox ../data/inbox
uv run --env-file ../.env njupt-final scan --inbox ../data/inbox
uv run --env-file ../.env njupt-final qq-notify "$BATCH_ID"
uv run --env-file ../.env njupt-final qq-reply --sender-qq "$SENDER_QQ" --text "$REPLY" --message-id "$MESSAGE_ID"
```

`qq-notify` 仅向配置的大号私聊发送中文清单。`qq-reply` 仅供可信本机操作或已验签的管理员私聊事件使用，命令行传入的号码本身无法证明身份。自动接入时必须核对原始发送者、私聊来源及小号身份，传入原消息 ID 防重放。手工省略 ID 时每次视作新消息。可回复“查看详细清单”“压缩包暂时不要上传”或带批次号的“确认发布”。确认会按当前环境执行实际发布。可指定 `--public-dir`、`--storage-dir`、`--readme` 和 `--changelog`。

[Hermes 接入与风险说明](docs/PHASE4_QQ_HERMES.md) 中的定时脚本使用独立的 `QQ_SYNC_ENABLED` 和 `SCHEDULE_ENABLED` 开关，默认均关闭。CLI 不安装协议端、不开放事件端口、不注册定时任务。
