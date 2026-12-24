# KTR 客服工作台

## M21 草稿验收

执行 `pytest tests/test_draft_journey.py`，使用虚构群友问答和临时数据库验证审核、私聊检索、草稿、敏感投诉转人工以及零发件回执。若需真实豆包调用，单独在临时测试进程设置 ERP_TEST_ARK_SYNTHETIC=1，先确保 TEST_DATABASE_URL 未设置，调用会消耗少量额度。该测试不访问 QQ 桌面，也不能替代实际客户会话验证。

实机验收时，在工作台分别确认学习会话和私聊草稿绑定。只有已审核知识可被回答引用。核实新消息显示在正确客户名下，确认草稿没有发送回执。复制后请自行核对并发送。旧聊天不会触发回复。

## M20 持续学习

工作台连接后，在“QQ 持续学习”核对当前会话，填写本人以及客户或群的号码。群聊还需填入内部成员所有群名片，用逗号分隔。请在名片变动时停止并重新确认。客户端未提供可核验的号码，不能凭昵称保证排除所有内部人员。不要绑定没有把握的会话。

约每 4 秒检查一次当前窗口。仅在确认后读取新页面，按页提取脱敏候选。支持自己翻阅历史私聊，旧消息不生成草稿。切换会话、窗口无法识别、长时间失去心跳或重启会解除学习授权。关闭网页不会主动停止，使用“停止持续学习”。看不到未打开的会话，快速滚动可能漏掉页面。测试运行 pytest tests/test_continuous.py。

## M19 Windows 登录常驻

在项目根目录运行 `.\.venv\Scripts\python.exe scripts/service_host.py install`。当前用户登录后由 HKCU 的 Run 项 ERPAgentDraftHost 启动隐藏进程。它只在草稿配置下启动，检查本机 API、前端和只读监听子进程，退出后自动重启。已占用的端口不会被接管。运行状态见 data/host-status.json。注销期间不运行，不能替你登录 QQ。

移除自启并停止本宿主创建的服务用 `.\.venv\Scripts\python.exe scripts/service_host.py remove`。测试用 pytest tests/test_service_host.py。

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
| M15 | test_qq_watch.py、test_qq_inspector.py 和 npm.cmd --prefix web run typecheck -- --incremental false |
| M16 | test_history.py、test_ingestion.py、test_learning_rag_pipeline.py |
| M17 | test_specialist_queue.py、test_delivery.py、test_qq_watch.py |
| M18 | test_desktop_learning.py、test_qq_inspector.py 和工作台类型检查 |

## 从 QQ 当前页直接学习

本机 .env 中将 QQ_DESKTOP_NICKNAME 设置为本人的 QQ 昵称，并配置 QQ_INTERNAL_IDS、QQ_SYSTEM_IDS 和非默认 INTERNAL_API_KEY。使用可运行 pwsh.exe 的 Windows 环境和项目本地 .venv。启动后端及工作台后，连接默认租户。

1. 在 QQ 主窗口打开已读客户群或客户私聊，将完整的一问一答留在同一页。核对这页没有内部人员或系统账号消息。头像标签无法可靠反查 QQ 号，不能保证凭昵称识别内部人员。
2. 在工作台“知识审核”选择“学习当前群聊”或“学习当前私聊”。核对选择并确认后，保持窗口可见、不要切换会话。工作台显示行数和新增待审核数。需要历史内容时自行翻页后再次提取。
3. 仅处理当页普通文字，跳过图片、系统提示和无法判断说话人的内容。私聊只取对方问题与本人的回答，群友答案以低置信度待审。关联使用可见顺序、时间分隔和可核对的引用，不保证每条问答都能配对。没有可靠配对时允许零新增。

本机进程通过管道传递当前页，不生成聊天原文文件，不调用模型或消息接入接口，不发送回复。复用问答会在本机数据库留下脱敏候选，审核通过后才能检索。原始文本及昵称不应写入审核备注。

## 人工待办

在客服工作台选择“人工待办”，按时间先后处理知识不足、专业技术问题、敏感咨询或模型无法可靠回答的问题。待办显示客户的 QQ 昵称或备注、可用号码、来源会话及原因。QQNT 的号码来自本人手工绑定，群成员号码来自结构化消息。无号码时显示未提供，不把开放平台 OpenID 当成 QQ 号。个人标识只供本机跟进，不能作为知识答案。

待人工核实的问题使用 KTR 客服口吻草拟回复，不承诺处理结果。群内草稿引导客户私聊，不公开身份和订单。请在 QQ 手工发送并自行核实。完成后点击“标记已处理”，仅关闭本机待办，不修改 QQ 联系人备注、不产生发送回执、不自动学习。工作台一次加载最早的 200 条未处理问题。

## 导入这一个账号的历史会话

在本机 data/history 中放置已授权的客户会话文件。启动工作台，打开“知识审核”，输入导出账号的本人 QQ 号并选择“从本机导入历史问答”。每个文件最大 16 MiB。只处理本层文件，不读取客户端数据库。原文件由你在本机保管，导入不会删除或上传。

- TXT 每条消息由独占一行的时间、昵称和括号内的发送人 QQ 号开始，例如 2025-06-01 09:30:00 示例用户(200002)，下一行是正文。按 私聊_对方号码.txt 或 群聊_群号.txt 命名。编码支持 UTF-8、带 BOM 的 UTF-16 和 GB18030。
- CSV、JSON 数组、JSONL 每行记录包含 time、sender、text。会话可按上述文件名指定，或填 kind（private / group）和 peer。可选 self_id、message_id、reply_to、mentions。仅导入已确认由人撰写的记录。混合账号、格式不明或身份不符会跳过。配置群白名单时仅导入名单内的群。
- 本地按会话和时间配对，过滤内部及已知系统账号。群友回答以较低置信度进入待审，历史私聊优先保留本人措辞。导入不调用模型，不触发回复，重复导入同一问答不会创建重复候选。批准前核对机型、时效及个人信息。
- 实时群学习需要已连接的结构化消息渠道与授权的群号。普通成员的回答可成为候选，不改变群内仅被 @ 才回复的策略。桌面私聊监听器不会读取其他群。

## 当前 QQ 私聊的实时草稿

按开头的命令启动单进程后端和工作台。保持本机 .env 中 QQ_REPLY_MODE=draft、AUTO_REPLY_ENABLED=false，填好 QQ_INTERNAL_IDS 和已知的 QQ_SYSTEM_IDS。使用 PowerShell 7 单独启动监听器，不需启动旧的 start_qq_uia.ps1。

```powershell
Set-Location -LiteralPath "E:\ERP Agent"
.\scripts\watch_qq_private.ps1 -AccountNickname "替换为本人登录昵称"
```

1. 自己登录官方 QQ，在主窗口打开一条已读客户私聊，保持消息列表停在底部，窗口可见。无需将 QQ 置于最前。监听器不会唤起窗口。
2. 打开 [本机客服工作台](http://127.0.0.1:3000/customer-service)，用 default 租户和本机 .env 的 INTERNAL_API_KEY 连接。核对当前窗口，填写本人和对方 QQ 号，点击“确认并绑定当前私聊”。仅绑定已确认的客户。控件无法核实号码是否填对，内部和系统号过滤依赖正确录入与配置，内置的系统名称过滤不能覆盖所有账号。
3. 监听器在第一次收到绑定时记录列表末尾的控件编号。既有消息不处理。此后只读取该窗口追加的普通文字。相邻文字等待 2.5 秒合并。问题在本机脱敏后进入客服流程。工作台约每 2.5 秒刷新队列，保留正在编辑的内容。选中最新问题核对并复制草稿，自己回 QQ 发送。人工气泡只触发 30 分钟静默，不采集人工回复正文。要记录最终回复请手工确认。
4. 点击“停止监听当前会话”解除绑定。关闭网页不会停止监听，已提交的模型调用可能继续完成。绑定仅保存在本机后端内存中，重启、检测到会话变化、控件不明确或心跳超时后需重新绑定。以前台命令运行时可按 Ctrl+C 退出脚本。

监听器只支持一个当前私聊，无法读取未打开的会话或安全地后台切换。它用进程、标题和控件运行时编号检查窗口连续性，不以昵称推断号码。图片、卡片和复杂消息请手工处理。最小化、锁屏、滚动、重绘、短暂切换或模型调用期间大量消息可能导致暂停、漏读或重复。请在 QQ 核实原会话。绑定记录本身不持久化，但本机客服数据库会保留客户会话编号、脱敏问题及草稿。不要上传数据库或导出文件。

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
