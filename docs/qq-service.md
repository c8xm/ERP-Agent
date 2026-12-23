# KTR 客服工作台

## Windows 本机启动

在 PowerShell 中执行以下命令。首次启动会在根目录生成仅本机使用的 .env 与随机管理密钥。已有 .env 不会覆盖。保持单进程运行。

```powershell
Set-Location -LiteralPath "E:\ERP Agent"
uv sync --frozen --python 3.12
.\scripts\start_customer_service.ps1
```

另开一个 PowerShell 窗口运行前端。

```powershell
Set-Location -LiteralPath "E:\ERP Agent"
.\scripts\start_customer_service.ps1 -Web
```

打开 [客服工作台](http://127.0.0.1:3000/customer-service)，租户默认 default。将本机 .env 的 INTERNAL_API_KEY 填入管理密钥栏。关闭服务使用 Ctrl+C。服务和旧 ERP 路由只限受信任本机访问，勿将整个端口映射到公网。修改 .env 后重启服务。

SQLite 首次启动自动建表。已有 PostgreSQL 请备份后设置 DATABASE_URL，使用 uv run alembic upgrade head。已有知识切换编码器后用内部接口 POST /api/v1/knowledge/reindex 重建。历史自动生成的条目不参与检索，审核后可重新录入。内部接口用 X-Internal-API-Key 和 X-Tenant-ID 请求头，可通过 [本机 API 文档](http://127.0.0.1:8000/docs) 操作。

## 渠道

- 使用逗号分隔稳定 ID。QQ_ALLOWED_GROUP_IDS 是获准采集的群，空值禁用群。QQ_SELF_IDS 是本人人工身份，QQ_STAFF_IDS 为授权回答者。QQ_INTERNAL_IDS 和 QQ_SYSTEM_IDS 优先排除。管理员需单独授权或开启 QQ_TRUST_GROUP_ADMINS。个人聊天学习默认关闭，有授权再开启 QQ_LEARN_PRIVATE。聊天内容在候选生成前脱敏，raw_messages 默认保留 30 天，草稿、反馈和审核历史单独保留。禁止将数据库、日志或审核文件提交 Git。
- 官方 Bot 在 [开放平台](https://q.qq.com/) 配置 QQ_APP_ID、QQ_APP_SECRET、QQ_OFFICIAL_ENABLED=true。每个目标群均需核对全量消息开关。必须先将员工、内部账号和系统号在官方渠道实际对应的 OpenID 加入各自名单，个人 QQ 号码不能直接代替 OpenID。只有 @ 事件权限时采集内容有限，官方 Bot 无法读取个人账号会话。
- OneBot 使用 POST /api/v1/channels/onebot/events，设置发送端与本机相同的 ONEBOT_WEBHOOK_SECRET。需要回执时配置 ONEBOT_API_URL 和 ONEBOT_ACCESS_TOKEN。避免多个通道重复采集同一群。
- Windows 桌面助手使用系统自带 .NET UIAutomation。复制 scripts/uia.example.json 为 data/uia.json，填入 QQNT 可访问的会话标题控件 AutomationId、消息列表名称、输入框 AutomationId 和 self_id。sessions 每项包含 title、kind（private 或 group）、id 字符串。row_regex 必须从可见行解析稳定消息 id、数字 sender 和 text，样例仅表示格式。缺少可靠标识则停用。只观察前台授权会话的最后一条可见消息，快速连发可能漏采。群内无结构化 @ 证据时只采集。默认不写输入框。

```powershell
.\scripts\start_qq_uia.ps1
# 确认控件及会话映射无误后，按需改用以下命令
.\scripts\start_qq_uia.ps1 -FillDraft
```

QQ_REPLY_MODE 可用 observe、draft、auto。默认 draft 仅生成草稿。正式启用自动回复前先完成测试群真机验收、确认授权和名单。自动发送要求语义编码器，离线哈希禁用自动发送。自动发送只使用已审核答案原文，每名客户同会话有 15 秒冷却。只有设置 AUTO_REPLY_ENABLED=true、QQ_REPLY_MODE=auto、QQ_AUTO_ADAPTER 与实际通道一致，且通过敏感词、知识证据及静默检查才允许自动发送。UIA 不发送。遇到异常立即停止服务，恢复 draft 后再启动。人工回复静默 1800 秒。unknown 和 sending 先人工核对平台记录，避免重复发送。

## 模型和审核

- 默认无外部调用。配置 LLM_API_KEY 后启用 DeepSeek。豆包使用 LLM_PROVIDER=doubao、LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3 和接入点 LLM_MODEL。按供应商账单填写每百万输入和输出的单价。模型调用失败且用量未知时保留预算预占。每日按北京时间结算。外部向量服务用量单独计费。
- 离线哈希只用于测试。使用本地 BGE-M3 时，在本机执行 uv pip install sentence-transformers，准备完整本地权重后设置 EMBEDDING_PROVIDER=local_bge、EMBEDDING_MODEL 为本地路径、EMBEDDING_DIM=1024。向量服务可选 openai 或 doubao，另配 EMBEDDING_BASE_URL、EMBEDDING_API_KEY、模型、维度。切换后重新索引并校准 RAG_AUTO_THRESHOLD。
- 默认每 120 秒整理默认租户一次，LEARNING_INTERVAL_SECONDS=0 关闭定时任务。也可在知识审核页手动提取。先核实来源与适用型号，再批准。相同标准问题的不同答案按版本管理。知识版本页支持恢复。Excel 使用 GET /api/v1/reviews/excel 导出至 data/exports，填写 action 列 approve、reject、edit，留空跳过，再经同路径 POST 上传 file。审核文件仅本地使用。
- 客服工作台的复制操作不向外发送。人工在 QQ 发出后记录最终文字。后台自动收到人工事件时会按引用和指定对象关联，不确定时不改写最近会话。

## 模块测试

在项目根目录运行 uv run --frozen pytest tests/文件名。测试默认使用临时 SQLite，切勿把 TEST_DATABASE_URL 指向业务数据库。各模块共用上面的启动命令。

| 模块 | 测试文件或命令 |
|---|---|
| M0 | test_gitignore.py |
| M1 | test_ingestion.py、test_onebot_v11_lite.py |
| M2 | test_delivery.py、test_channel_guards_and_autoreply.py |
| M3 | test_llm.py |
| M4 | test_embeddings.py |
| M5 | test_learning_rag_pipeline.py |
| M6 | test_reviews.py |
| M7 | test_feedback.py |
| M8 | test_uia.py，另需人工核对 QQNT 控件 |
| M9 | test_qq_official.py，另需开放平台测试应用 |
| M10 | test_metrics.py，npm.cmd --prefix web run build |
| M11 | test_service_start.py |
| M12 | uv run --frozen pytest |
| M13 | test_uia.py |
| M14 | test_qq_inspector.py，另按下方说明单次校准 |

## 豆包私聊草稿

在本机 .env 中设置 LLM_PROVIDER=doubao、LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3、LLM_MODEL=doubao-seed-2-2-turbo-261215 和 LLM_API_KEY。使用已开通的模型版本。保持 QQ_REPLY_MODE=draft 和 AUTO_REPLY_ENABLED=false，重启后端。

QQ 桌面私聊无可靠知识时，仅把本地选出的追问主题发给模型，例如“设备型号和当前系统版本”。无结果时使用本地问句。订单和报价走 ERP，投诉退款交给人工。草稿不作为发件回执。

## QQNT 只读校准

自行打开已读私聊，保持 QQ 主窗口可见。在 PowerShell 7 运行以下命令，把示例昵称换成本机登录昵称。

```powershell
Set-Location -LiteralPath "E:\ERP Agent"
.\scripts\inspect_qq_uia.ps1 -AccountNickname "示例昵称"
```

脚本只检查一次，输出状态和控件能力后退出。仅核对自己的头像名称和私聊工具栏固定按钮名，不提取消息正文、客户昵称、输入框内容或标识值。无需后台、密钥或模型，不改变焦点，不写入 QQ 或磁盘。

- `private_layout_observed` 表示界面符合私聊特征，检测到双方气泡和对方文本控件。昵称和工具栏不能验证真实账号、客户身份或已读状态。
- `partial_layout` 表示可见控件中未找到完整气泡结构。`missing_or_ambiguous` 表示指定控件不可见、缺失或重复。其他状态请核对账号、窗口和 QQ 版本后重试。
- 实测 QQNT 9.9.29.47354 使用嵌套的 message、msg-content-container 和 container--self / container--others。标题、选中项、消息行、编辑器未暴露 AutomationId。ProseMirror 编辑器有 TextPattern，无 ValuePattern。现有 start_qq_uia.ps1 的标识与回填条件不满足。请勿据此启用采集或回填，也不要用昵称、行号或气泡方向推断 QQ 号。
