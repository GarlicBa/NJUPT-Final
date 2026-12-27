# 邮你复习 · Phase 3 下载部署与验收

GitHub Pages 托管静态网页，Cloudflare R2 Standard 托管已获授权的资料。本文中的域名和桶名均为示例。创建计费资源、登录账号、改 DNS 或推送 GitHub 前，须由 GarlicBa 确认。以下是操作指南，尚无家庭宽带或校园网实测数据。

## 1. 每月预算

按项目于 2026-12-27 核实的 [R2 定价](https://developers.cloudflare.com/r2/pricing/) 计算，Standard 的每月免费额度长期有效。上线前复核账号内其他桶的用量、计费规则和价格生效日期。

| 项目 | 每月免费额度 | 超额单价（美元） |
| --- | ---: | ---: |
| Standard 存储 | 10 GB-月 | $0.015/GB-月，调价后 $0.0185/GB-月 |
| Class A，含写入、列举 | 100 万次 | $4.50/百万次 |
| Class B，含读取、下载、HEAD | 1,000 万次 | $0.36/百万次 |
| 出站流量 Egress | 永久免费 | $0.00 |

存储调价自 2027-01-01 对新用户生效，2027-03-15 对存量用户生效。3–4 GB 资料保存整月占 3–4 GB-月，剩余 6–7 GB-月。若同账号公开桶、历史版本、私有暂存等合计不超额度，且 A、B 操作各自未超限，**R2 预计约 $0/月**。例如 10 万次完整 GET 加 10 万次 Range GET，全部回源时约占 B 类免费额度的 2%。出站免费仍需统计请求，尤其是分段预览、重试和发布回读。域名、外部镜像和其他付费产品单独计费。建议设置预算提醒并定期清理不再需要的私有暂存。

## 2. 分桶、域名与密钥

1. 在 Cloudflare 控制台进入 R2 Object Storage，创建两个 **Standard** 桶，例如 `njupt-final-public` 和 `njupt-final-private`。公开桶只容纳已批准发布的 `materials/<课程 slug>/<sha256>.<扩展名>`。私有桶只用 `staging/`，关闭其自定义域名和 `r2.dev` 公开访问。自定义域名会公开整个桶，前缀本身不是访问控制。
2. 将下载域名所在的区域托管在同一 Cloudflare 账号。进入公开桶的 **Settings → Custom Domains → Add**，输入 `dl.example.com`，核对 DNS 记录后连接。等待状态为 Active、证书可用，再用 HTTPS 访问一个已授权的具体对象。保留 Pages 的站点域名，关闭公开桶的 `r2.dev` 测试入口。参见 [R2 公开桶与自定义域名](https://developers.cloudflare.com/r2/buckets/public-buckets/)。
3. 分别创建仅限对应桶的对象读写凭证。公开发布进程仅注入公开桶凭证。私有暂存进程使用另一组凭证，设置相同的公开桶名供隔离检查，另设 `R2_PRIVATE_BUCKET_NAME`，以 `CloudflareR2Storage(private=True)` 访问。私有实例拒绝生成下载地址。现有发布 CLI 只使用公开实例。
4. 在本地管理进程的环境中注入下列配置。CLI 不会自动读取 `.env`。从本地秘密管理器提供 `R2_ACCESS_KEY_ID` 和 `R2_SECRET_ACCESS_KEY`，不要在命令历史、仓库、前端或 Pages 构建环境中保存密钥。

```sh
export NJUPT_STORAGE_BACKEND=r2
export R2_BUCKET_NAME=njupt-final-public
export R2_PRIVATE_BUCKET_NAME=njupt-final-private
export R2_PUBLIC_BASE_URL=https://dl.example.com
# 另设 R2_ACCOUNT_ID，或使用控制台提供的完整 HTTPS S3 端点 R2_ENDPOINT_URL
# 可选，在备用源已同步后设置
export MIRROR_PUBLIC_BASE_URL=https://mirror.example.com
```

`R2_ENDPOINT_URL` 用于签名 API，优先于 `R2_ACCOUNT_ID`。下载地址使用 `R2_PUBLIC_BASE_URL`，不要填 S3 端点或桶名。直连 R2 时使用域名根路径。已有同站代理也可沿用以单个斜杠开头的站内路径。若有代理路径前缀，须由代理剥离该前缀。传入原始对象键，代码按路径分段转义，切勿预编码。为兼容旧调用，单段简单对象名自动归入 `materials/`。新代码应始终显式传前缀。

在 `automation/` 下，用已审批的批次 ID 替换 shell 变量 `BATCH_ID`。先离线预演，确认授权与清单后再运行最后一行。

```sh
uv run --python 3.12 njupt-final publish "$BATCH_ID" --dry-run
uv sync --python 3.12 --extra r2
uv run --python 3.12 --extra r2 njupt-final publish "$BATCH_ID"
```

预演无需凭证，不会验证 DNS、权限或线上对象。发布按本地 SHA-256 核对审批清单，条件写入禁止覆盖，随后回读内容校验。瞬时错误默认额外重试两次，等待 0.1 和 0.2 秒，SDK 可能另有重试。遇到 412 时先核对远端内容，再重试发布，避免误删其他发布者的对象。回滚需保留原桶、端点和私有备份，执行 `uv run --extra r2 njupt-final rollback "$BATCH_ID"`。按批次倒序处理，额外手改公开文件会阻止回滚。

## 3. CORS、预览与缓存

在公开桶 **Settings → CORS Policy** 按实际站点调整以下[规则](https://developers.cloudflare.com/r2/buckets/cors/)。Origin 只写协议、主机和非默认端口，不带 `/NJUPT-Final/`。普通链接下载无需 CORS，跨域脚本读取响应及其头部时需要。CORS 不限制直接下载，私有桶保持关闭。

```json
[
  {
    "AllowedOrigins": ["https://garlicba.github.io"],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["Range", "If-Range"],
    "ExposeHeaders": ["Accept-Ranges", "Content-Range", "Content-Length", "ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

- 对哈希命名的不可变对象，建议通过对象 HTTP 元数据或边缘规则设置 `Cache-Control: public, max-age=31536000, immutable`，保留正确的 `Content-Type`、`Content-Length` 和 Range 响应。PDF、图片可内联预览，其他类型建议 `Content-Disposition: attachment`，并设置 `X-Content-Type-Options: nosniff`。当前上传器只写 SHA-256 自定义元数据，需单独配置并实测 HTTP 头。
- 仅对下载域名的公开不可变路径启用缓存。可变索引需重新验证，私有内容禁止公共缓存。更新 CORS 后清除旧缓存。收到下架请求时同步撤下源文件、镜像、公开索引和 CDN 缓存，已下载的客户端副本无法远程收回。

```sh
# URL 为一个非空、已批准的完整公开对象地址
curl -fsSI -H 'Origin: https://garlicba.github.io' "$URL"
curl -fsS -D - -o /dev/null -H 'Range: bytes=0-0' "$URL"
```

检查允许的 Origin、MIME、缓存头，第二次应返回 HTTP 206 和 `Content-Range: bytes 0-0/总字节数`。不得在私有桶上传真实资料来测试公开访问。

## 4. 家庭宽带和南邮校园网对照测试

从审批清单选同一份已授权、非空的公开文件，在主源与镜像核对对象键及哈希。建议各取一份小文件和一份较大文件分开测。以下命令在 `automation/` 运行，先用 `export` 设置实际的 `KEY` 和 64 位十六进制 `SHA256`，必要时通过 `public_urls()` 取得已转义地址。不要输入含密钥或签名参数的 URL，报告会保留原地址。

```sh
PRIMARY_URL="${R2_PUBLIC_BASE_URL%/}/$KEY"
MIRROR_URL="${MIRROR_PUBLIC_BASE_URL%/}/$KEY"
uv run --python 3.12 python -m njupt_final.probe \
  "$PRIMARY_URL" "$MIRROR_URL" --sha256 "$SHA256" --timeout 15
# 交换顺序，单独留存这一轮结果
uv run --python 3.12 python -m njupt_final.probe \
  "$MIRROR_URL" "$PRIMARY_URL" --sha256 "$SHA256" --json
```

在两种网络分别于高峰、非高峰各测至少 3 轮，交替访问顺序，记录日期时段、运营商、文件大小、是否经代理和缓存命中情况。保持设备及网络条件一致，按网络和时段比较成功率、DNS、TTFB、总耗时与速度中位数。保留失败样本，勿把本机或其他地区的结果当作校园网实测。

| 网络 / 时段 | 源 | 成功 / 总轮数 | DNS / TTFB / 总耗时 (ms) | KB/s | HTTP / 续传 / SHA-256 |
| --- | --- | --- | --- | --- | --- |
| 家庭宽带 | 主源、镜像分行记录 | 待测 | — | — | — |
| 南邮校园网 | 主源、镜像分行记录 | 待测 | — | — | — |

- DNS 单独测系统解析，可能命中本机缓存，也会预热后续解析。TTFB 从发起完整 GET 到读到首个正文字节。总耗时覆盖该次 GET，含连接、重定向和流式哈希计算，不含独立 DNS 预检或额外 Range 请求。速度按十进制 KB/s 计算。超时为单次网络阻塞超时，系统 DNS 和整批任务不受该总时限约束。
- 顺序下载，不落盘。除非加 `--no-range`，完整下载成功后会另取一个字节，核验 206、Content-Range 和内容，分别报告服务端声明与实际续传能力。空文件跳过续传。下载失败或预期哈希不符返回退出码 1，续传失败单独报告。检查 JSON 的 `ok`、`sha256_ok` 和 `range_supported`，无预期哈希时不视为已验证。
- 若网络出现认证页、超时、内容错误或持续低速，先排查校园网登录、DNS、证书和缓存。哈希异常的源停止使用。不要只凭一次耗时切换。

## 5. 备用源与切换

镜像必须独立同步已批准的公开对象，保持相同键、内容和授权范围。包装器只向主源写入、校验和删除，不会复制文件或自动清除镜像。管理员需另行同步下架。可在 `automation/` 的 Python 进程中按单个对象验证候选地址，无需 S3 凭证。

```python
import os
from njupt_final.probe import probe_urls
from njupt_final.storage import CloudflareR2Storage, MirrorStorage

key = os.environ["KEY"]
sources = MirrorStorage(CloudflareR2Storage(dry_run=True))
primary, backup = probe_urls(sources.public_urls(key), os.environ["SHA256"])
sources.set_health(primary=primary.ok, mirror=backup.ok)
print(sources.public_url(key))
```

默认优先主源，仅在主源不可用且镜像健康时回退。两者均失败会阻止生成链接。上例按下载与哈希判断单个文件，若业务要求续传，另检查 `range_supported`。切换全站前须核对镜像完整清单及两网结果。

同一进程每次生成链接都读取当前 `R2_PUBLIC_BASE_URL`，修改外部 shell 环境后须重启对应进程。**已有静态页面不会自动切换**。优先在受控的固定下载域名切换已验证的上游并复测 TLS、CORS 和 Range。若必须更换域名，更新环境变量，由维护者按 `storageKey` 重新生成相关公开数据的 `downloadPath`，保留本地示例路径，同步前端、重新构建并发布。仅设置 `MIRROR_PUBLIC_BASE_URL` 不会启用 CLI 自动切换。恢复时按同一流程切回主源并保留旧地址过渡。

## 6. GitHub Pages 发布前检查

- [ ] 仓库为独立的 `GarlicBa/NJUPT-Final`。检查 Git 待提交内容，无凭证、群号、私有清单或未经授权的资料。已获得发布确认，未修改个人主页。
- [ ] 首次扫描前核对 `data/public/` 是否包含要保留的前端索引。发布后审查差异并将公开数据合并到 `web/src/data/`，避免用空白基线覆盖既有课程和示例。确认四份 JSON 符合 Schema，示例保留 `[示例]` 及站内 `sample-files/`，已授权资料使用 HTTPS。自动化 CLI 不会自动同步前端或推送 Git。
- [ ] 在 `automation/` 执行 `uv run --python 3.12 pytest -v`，在 `web/` 执行 `npm ci && npm run check && npm run build && npm run verify`。内部链接检查不覆盖外部下载源，单独完成两网抽测。
- [ ] Pages Source 选 GitHub Actions，核对 `.github/workflows/deploy.yml` 发布 `web/dist/`。默认 `SITE_URL=https://garlicba.github.io`、`BASE_PATH=/NJUPT-Final`。核对 canonical、站点地图、404、课程页和资料页。
- [ ] 检查 `og:image` 与 `twitter:image` 均为带站点前缀的绝对 HTTPS 地址，`og-cover.svg` 为 1200×630，`twitter:card` 为 `summary_large_image`。部分平台（包括 X）不支持 SVG 分享图，需另行导出 PNG 或 JPEG 并更新元数据后再验收这些平台的实际预览。
