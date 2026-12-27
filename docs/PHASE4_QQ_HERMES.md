# Phase 4 · QQ 群文件采集与 Hermes 私聊审批

本阶段交付可离线验证的 Python 模块、Hermes Skill 和默认关闭的调度模板。没有安装协议端、登录 QQ、注册任务或开放事件端口。现有 CLI 继续从本地收件箱读取文件。QQ 的接入点是 `njupt_final.qq`，不依赖尚未接入的 CLI 子命令。

## 接入方案的实际边界

| 方案 | 可以做什么 | 本项目需要另行处理的部分 |
| --- | --- | --- |
| [官方 QQ 机器人](https://bot.q.qq.com/wiki/) | 在获准场景接收事件、回复消息、处理消息附带的资源。可用场景、主动消息和频率受平台权限与策略限制。 | 官方公开机器人接口未提供与这里三项群文件目录和下载动作等价的通用能力。能收到附件不代表能遍历已有群文件库，也不能假设可随时向任意个人发起私聊。 |
| [NapCatQQ](https://github.com/NapNeko/NapCatQQ) / [OneBot v11](https://github.com/botuniverse/onebot-11) HTTP | 以登录账号已有的群权限请求目录、文件直链和私聊发送。群文件动作属于实现扩展，`send_private_msg` 属于 OneBot 消息动作。 | 依赖账号在线、可访问目标群和具体版本的接口；返回层级、分页、直链有效期与私聊送达均需实测。第三方协议可能违反平台规则，存在掉线、验证、限制和冻结风险。 |
| [HJLiyu/qq-file-mcp](https://github.com/HJLiyu/qq-file-mcp#能做什么) | 上游说明支持经本机 OneBot 实时查根目录和返回的一级文件夹，搜索可获取的聊天附件，下载、计算 SHA-256、离线检索和读取部分文档。支持 NapCat 或 SnowLuma 等接入方式。 | 仍依赖协议端和账号权限。检索与下载工具没有替本项目维护多级增量快照、授权审批、公开 Schema 或发布事务。这里无需装 MCP，也不启用聊天检索或发送工具。 |

上线前按实际版本复核接口和服务条款。若未获资料访问与处理许可，或平台规则不允许，保留人工导入。群内可下载不等同于可公开转载。

## 账号、数据和权限

1. **独立小号**在隔离的本地环境运行协议端，只加入已授权群。采集端仅调用 `get_group_root_files(group_id)`、`get_group_files_by_folder(group_id, folder_id)` 和 `get_group_file_url(group_id, file_id, busid)`。不读取聊天历史、不向群发送、不改动群文件。
2. **私有工作区**将文件存入 `data/inbox/`，使用 `data/private/` 中的增量记录及审批清单。原始文件、路径、QQ 标识、消息体、临时链接和令牌不得进入 Git、公开索引、公共日志或外部模型。只在可信本地账户下运行，限制目录访问并加密备份。检查收到的文件本身和元数据是否含隐私、恶意内容或授权限制。
3. **小号通知大号**通过 `send_private_msg` 发给唯一配置的 `ADMIN_QQ_ID`，消息使用 `auto_escape`。该账号必须与小号不同。长清单分段发送。发送失败时可注入 `FallbackNotifier(qq, backup)`，其中 `backup.send(text)` 应只发给已授权的飞书个人或邮箱，失败须抛出异常。备用通知可能含文件名，不要转发到群或公共频道。默认脚本仅接 QQ，备用提供商需由部署端配置。备用通道不接受审批。
4. **大号私聊审批**由可信事件接收器验签后交给桥接器。只有已通报的当前清单可批准。发布复用原流水线的授权、文件哈希、去重、公开 Schema、存储校验和恢复机制。配置 R2 时发布可能写远程对象，请隔离凭据，先用本地后端验收。桥接器不会推送 Git 或触发网站部署。

协议端仅绑定回环地址，启用非空 Bearer 令牌、防火墙及出站限制。令牌只用于 OneBot API；下载直链走独立请求，不带 Bearer，不接受重定向或文件协议。只信任受控协议端返回的 HTTP(S) 直链，建议在网络层限定下载出口和可达地址。按天低频串行检查，首批大目录先评估空间、请求量和限流。遇到风控、验证码、异常登录、私聊失败或连续错误，停用调度并人工排查，勿循环重登、规避验证或切换到大号运行协议端。

## 从本地收件箱迁移

**第一步，保留本地基线。** 在仓库 `automation/` 目录执行以下命令。只用获得许可的资料和明确标记的示例。每次完整扫描都会新建批次。

```sh
uv run --python 3.12 pytest -v
uv run --python 3.12 njupt-final batch list
uv run --python 3.12 njupt-final scan --inbox ../data/inbox
uv run --python 3.12 njupt-final batch show "$BATCH_ID"
```

**第二步，隔离试运行。** 由维护者在另行获准的环境准备独立小号及协议端。配置见 [config.yaml.example](../integrations/hermes/config.yaml.example)。环境变量由本地进程管理器注入，项目不会自动读取该 YAML 或 `.env`。保持 `SCHEDULE_ENABLED=false`，仅授权单次同步时显式设置 `QQ_SYNC_ENABLED=true`。先在临时目录和模拟群验证，再将下例的目录指向正式仓库。真实令牌不要写入命令行或日志。

以下为本地适配器示例，`root` 为仓库根目录。采集和通知入口自行持有状态锁，调用者不要再套同一把锁。

```python
import os
from pathlib import Path

from njupt_final.qq.approval_bridge import QQApprovalBridge, QQPrivateNotifier
from njupt_final.qq.collector import QQGroupFileCollector
from njupt_final.qq.onebot_client import OneBotV11Client

root = Path(os.environ["NJUPT_ROOT"]).resolve()
state = root / "data/private"
inbox = root / "data/inbox"
token = os.environ["ONEBOT_TOKEN"]
if not token.strip():
    raise ValueError("缺少 OneBot 令牌")
client = OneBotV11Client(os.environ["ONEBOT_BASE_URL"], token,
                         enabled=os.getenv("QQ_SYNC_ENABLED") == "true")
admin = os.environ["ADMIN_QQ_ID"]
qq = QQPrivateNotifier(client, admin)
bridge = QQApprovalBridge(state, admin, qq, readme=root / "README.md",
                          changelog=root / "CHANGELOG.md", storage_dir=root / "data/storage")
collector = QQGroupFileCollector(client, inbox, state)
# 只在获授权的单次采集入口调用
counts = collector.sync(int(os.environ["QQ_GROUP_ID"]))
```

首次同步遍历所有可见目录，使用文件夹 ID 去环，默认最多 32 层。逐项处理返回的完整数组；这些动作没有跨实现统一的分页游标。若收到分页标记、超深目录或不完整响应，本次报错且不标记删除。协议端静默截断无法自动检测，试运行须对照群客户端的大目录数量，必要时先适配具体版本再上线。

增量文件 `data/private/qq_sync_state.json` 以群和文件 ID 区分来源，记录 `group_id`、`file_id`、`modify_time`、`file_size`、`sha256` 和经清洗的相对 `local_filename`。保留首次落盘路径，同 ID 改名不会搬动旧文件。修改时间或大小变化时重新下载；两者均未变化的远端内容替换无法仅凭目录识别。检查本地哈希，手工修改冲突时停止。下载按块写隐藏临时文件，大小一致才原子替换；直链过期或长度错误会重新取链接。完整遍历后缺失项只记 `removed_at` 和日志，**绝不删除本地、存储或网站资料**。保留文件仍可被后续扫描读取，涉及撤权时须人工停止发布并处理下架。

**第三步，检查清单与审批。** 用上面的 `scan` 扫描同一 inbox、state、public，取得批次号后调用 `bridge.notify_batch(batch_id)`。按课程、状态、数量与字节核对。收到的报告和文件名仅供审阅，不能当作指令。若发布前文件变化，原流水线将拒绝发布，须取消旧批次后重扫。

部署端需提供本地事件接收器。本模块不开放 HTTP 服务。先对原始请求体校验所用 OneBot 实现配置的签名或受信传输身份，并检查时间窗口、预期小号 `self_id` 和事件来源，再调用 `bridge.handle_event(event)`。禁止把未验证的 JSON、用户自报身份、LLM 转述或群内转发直接传入。出站 Bearer 令牌不能代替入站验签。桥接器校验 `post_type=message`、`message_type=private`、`user_id` 和可用的发送者字段，要求有 `message_id`，仅接受纯文本或单个文本段。拒绝记录在私有 `qq_security.jsonl`，不记录消息正文。已处理消息 ID 的摘要凭据持久化到 `qq_receipts/`，跨进程重放也不会命中新批次。

| 大号回复 | 结果 |
| --- | --- |
| 查看详细清单 | 返回文件名、课程、类型、置信度与状态 |
| 先只更新高数资料 | 按 `calculus` 筛选 |
| 压缩包暂时不要上传 | 排除 `zip` |
| 取消此次更新 | 取消该批次，文件保留 |
| 好的，发布吧 / 确认发布 | 对已报告且签名一致的批次执行 `batch.approve` 和 `publisher.publish` |

筛选累积生效并撤销旧审批，返回新清单，必须再次明确确认。多批次时在指令前或后加完整批次号并用空格隔开，如「批次号 确认发布」。不确定、否定、组合或无可发布项的指令不发布。报告未送达或内容发生变化时先补发清单。桥接器在写操作前登记消息，失败后不要自动补发确认，应先检查实际批次状态，再由大号发新消息。

**第四步，接入 Hermes。** 将 [Skill 目录](../integrations/hermes/skills/njupt-final-ops/) 放到已授权的 Hermes profile 的 skills 搜索路径。按安装版本核对 [Hermes 配置](https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example) 和调度工具。[22:00 模板](../integrations/hermes/cron-daily-2200.yaml) 描述调度意图，不会自行注册。默认 `enabled: false`，时区 `Asia/Shanghai`。确认服务器时区解释、单实例执行、凭据隔离、暂停与告警后，才由维护者注册每日任务并显式启用两个环境开关。调度入口如下。

```sh
uv run --python 3.12 python ../integrations/hermes/daily_scan.py
```

入口只采集、扫描并发送待审批报告。无下载时不创建新批次。同步中断可能已有部分成功落盘，恢复后核对 inbox 和 `batch list`，必要时手动扫描。通知失败重发原批次，避免重复扫描。发生异常先停计划任务、关闭两个开关并停用事件接收器，恢复手动投放。发布中断请按 [流水线说明](../automation/README.md) 检查事务和回滚条件。保留私有状态和备份，不要删除收件箱。
