# 邮你复习 · 本地资料管理

在仓库的 `automation/` 下运行，支持 macOS / Linux。默认使用仓库里的 `data/inbox`、`data/private`、`data/public`、`data/storage`、`README.md` 和 `CHANGELOG.md`。默认使用本地存储。选择远程后端会上传审核通过的原文件，只有显式开启自动推送的 `qq-serve` 才会推送网站仓库。

## 一次审批和发布

将待审文件放入收件目录，也可以按课程建子目录。文件名宜含课程、资料类型、年份和主题，例如 `[示例]线代_矩阵_笔记_v2.md`。使用 `[示例]` 前缀标记演示资料。

```sh
uv sync --python 3.12
uv run njupt-final scan --inbox ../data/inbox
uv run njupt-final batch list
uv run njupt-final batch show <batch_id>
uv run njupt-final batch modify <batch_id> --exclude-format zip
uv run njupt-final batch modify <batch_id> --only-course linear-algebra
uv run njupt-final batch modify <batch_id> --exclude-item <item_id>
uv run njupt-final batch modify <batch_id> --reclassify <item_id> --course linear-algebra --type 课程笔记 --title 线性代数矩阵笔记
uv run njupt-final batch approve <batch_id> --admin GarlicBa
uv run njupt-final publish <batch_id> --dry-run
uv run njupt-final publish <batch_id>
uv run njupt-final rollback <batch_id>
```

- 修改命令按需使用，排除条件累积生效。每次修改都撤销审批。要重新选择已排除文件，先用 `batch cancel <batch_id>` 取消未发布批次再扫描。
- 批次与 QQ 命令末尾可传同一个 `--state-dir <目录>`。`scan` 和 `publish` 支持 `--public-dir`。`publish` 默认沿用扫描时的公开目录，独立测试时还应指定 `--storage-dir`、`--readme` 和 `--changelog`。回滚使用私有备份里的原始绝对路径。
- 中断扫描后重复原命令即可复用已完成文件的检查点。每次完整扫描会创建独立批次。尚未取消的待审、已批准批次会占用可发布文件的哈希，防止重复提交。
- 阈值默认 0.7，可用 `scan --threshold` 调整。课程不明、匹配冲突、疑似指令和 XLSX 文件须人工复核。课程明确时，未标注类型的 PPT/PPTX 默认归入课程课件，无法推断类型的资料归入其他资料。程序、检测到危险条目的压缩包、解析失败等受限文件须先换成安全格式。`needs_review` 不会进入发布清单。
- 优先从课程文件夹和文件名识别课程，其次匹配 PDF 前五页、TXT/MD、DOCX 正文、PPTX 幻灯片或 ZIP 内文件名。Office 正文 XML 每份文件累计最多解压 8 MiB，禁止宏项目和 DTD。DOC、PPT、XLS、RAR、7z、MP3 和图片只核对文件头，无法据此判断内部内容是否安全，审批前须另行检查。
- 同课程、类型、年份和规范化主题的修订版共用资料 ID。历史版本保留哈希、大小、日期及版本号。不同主题请在文件名中区分，审批前核查 `version_update`。同批次按相对路径排序处理。
- 仅在本地可信账户下操作并限制私有目录权限。`--admin GarlicBa` 只校验管理员声明，依赖本机权限控制身份。批准即确认具备贡献者公开授权且文件经过隐私及安全检查。程序从白名单生成元数据，上传文件保留原始字节，管理员须检查正文、附件名称和文档属性。扫描器无法替代恶意软件检测或版权审核。
- 正式发布前检查原文件哈希、清单和 Schema，备份六个目标文件，再上传并校验对象。失败时尝试恢复。强制中断后，若批次停留在 `publishing` 或 `rolling_back`，执行 `rollback`。应按发布逆序回滚，目标文件的额外改动会阻止覆盖。

## 本地存储及扩展

本地对象位于 `data/storage/materials/`。可通过 `NJUPT_LOCAL_STORAGE_DIR` 调整存储目录，`NJUPT_PUBLIC_BASE_URL` 指定站内路径（默认 `/files`）或 HTTPS 下载域名。前端会自行补上 `/NJUPT-Final/`。本地存储不会启动 HTTP 服务，需要另行配置静态文件映射才能从网页下载。

`publish --storage-backend` 优先于 `NJUPT_STORAGE_BACKEND`，可选 `local`、`github-releases`、`hf-dataset` 或 `r2`。免绑卡方案与下载测速参见[部署指引](../DEPLOYMENT.md)。`--dry-run` 完全离线。R2 连接需另外安装 `uv sync --extra r2` 并在环境中注入 `R2_BUCKET_NAME`、`R2_ACCESS_KEY_ID`、`R2_SECRET_ACCESS_KEY`、`R2_PUBLIC_BASE_URL` 和 `R2_ACCOUNT_ID` 或 `R2_ENDPOINT_URL`。除 `qq-serve` 外，其他命令不加载 `.env`。真实部署前须单独确认凭证、授权和下载域名。

`qq-sync` 仅在 `QQ_COLLECTOR_ENABLED=true` 时运行。私聊通知与审批使用 `qq-notify` 和 `qq-reply`，仅限受信任的本机身份或已验签事件。配置见[环境模板](../.env.example)。

## 本机 QQ 对话

在仓库根目录的 `.env` 中填写 `ONEBOT_BASE_URL`、`ONEBOT_TOKEN`、`ADMIN_QQ_ID` 和独立随机密钥 `ONEBOT_WEBHOOK_SECRET`。进程环境优先。获准采集后再填写 `QQ_GROUP_ID` 并设置 `QQ_COLLECTOR_ENABLED=true`。在 OneBot 端将 HTTP 反向上报地址设为 `http://127.0.0.1:8765/`，签名密钥与 Webhook 密钥相同。请勿公开此端口。

```sh
uv run --python 3.12 njupt-final qq-serve --repo-root ..
```

- 端口依次取 `--port`、`ONEBOT_WEBHOOK_PORT` 或 8765。服务核验原始请求的 HMAC-SHA1 签名，只接受管理员私聊。签名失败返回 403，安全日志位于 `data/private/qq_security.jsonl`。HTTP 200 表示接收或忽略事件，实际结果由小号私聊回发。任务按接收顺序串行执行，正常退出会处理完队列，进程意外中断后请先核对批次状态。
- 发送“状态”查看待审批数量和指令。发送“扫描群文件 通原”只递归扫描名为“通原”的一级目录，局部扫描不标记远端删除。省略目录名可全量扫描。收到清单后发送“查看详细清单”，核实后发送“批次号 确认发布”。多个批次时必须带批次号。
- 发布会同时更新 `data/public/` 和 `web/src/data/` 的四份公开索引。首次没有公开索引时沿用网站现有数据。两处都有索引时以 `data/public/` 为准，启用前请核对两处差异。两份索引都参与本地备份与回滚。
- 默认 `AUTO_GIT_PUSH=false`。只有项目所有者批准后才可设为 `true` 并显式传入 `--repo-root`。先确认下载源可公开访问，Pages 不会托管本地 `data/storage/`。在与 `origin/main` 同步的本地 `main` 上，服务只提交两套索引和根目录的 README、CHANGELOG。推送成功会触发 Pages 工作流，实际部署结果见 Actions。推送失败后本地发布仍有效，请检查 Git 暂存区、提交与远端状态，无需再次审批。回滚不会自动推送。

## 验证

使用 `uv run --python 3.12 pytest -v` 和 `uv run ruff check`。文件测试在 pytest 临时目录中运行，R2 测试使用内存模拟。
