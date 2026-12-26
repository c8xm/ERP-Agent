# 小号本机试跑

## M46 私聊故障登记

在 M45 四条回执齐全、授权同一好友继续测试后，运行 `uv run python scripts/arm_smart_test.py --memory`。只对原测试好友有效。第一条发送“测试”紧跟新口令、空格和“我的掌机是KTR1”。每次等上一条收到回复后，再依次发“开机后黑屏”“我已经重启过了”“还是不行，怎么办？”。本轮 30 分钟内最多三次登记或知识回复和一次转人工，每次成功回复后的连续追问窗口为 5 分钟。转人工后结束。脚本不发送邀请。

每次按租户、小号、客户及私聊会话查询最近 30 天内最多 100 条会话轮次和 100 条未过期的原始消息。只读取客户发言，原始记录保留期不变。工作台在对应草稿和人工待办显示当时的机型、现象和已试步骤。窗口外、未采集或已删除的数据无法恢复。明确换机、换故障或已解决时清除相应旧记录。当前仅支持已列出的产品和常见故障表达，复杂、冲突或无依据的问题交人工。

机型与故障片段可形成待补充的产品问题。排查记录不代表已解决，不能直接作为通用答案。既有后台任务继续整理聊天中的问答，由人工审核后才能发布。群聊不写入个人记忆。其他私聊仅草稿。

本地启动命令为 `uv run python scripts/nap_trial.py --doubao --friend-test`，同一数据库只启动一个监听实例。测试使用下方 M44 的三组回归命令。

## M45 单好友连续追问

确认 M44 的三次知识回复和一次转人工都有回执，且用户授权同一好友继续测试后，运行 `uv run python scripts/arm_smart_test.py --context`。本轮有效期 30 分钟，不主动发送邀请。首条使用“测试”紧跟新口令、空格和问题，收到回复后再逐条追问。每次成功知识回答后 5 分钟内，该好友的普通私聊也会参与本轮，其他好友仍只生成草稿。超时后普通消息回到草稿流程。

示例首问为“KTR 掌机有问题，怎样找真人客服？”。接着问“那在这里说就行吗？”和“那要提供什么？”，最后用“那你们几点下班？”验证人工待办。只在同账号、同会话、本轮有发送回执且知识仍有效时承接上一问。豆包只接收脱敏的上一问、当前追问、审核标题和必要事实，不生成可直接发送的自由文本。当前支持客服流程中的说明渠道与所需信息。首条介绍身份，后续省略。最多三条知识回复，无法确认时转人工一次并停止本轮自动回复。回执异常不重发。

## M44 单好友同义问法测试

在 M43 测试结束、核实账号与收件人且获得授权后，运行 `uv run python scripts/arm_smart_test.py --variants`。该命令只开启限时测试，不主动发送邀请。受邀好友按说明逐条发送带本轮口令的私聊。最多回复三条知识答案和一条人工转接。邀请单独授权且仅一次。回执未知时先人工核对，不补发。

系统只使用当前有效且已审核的问答。规范化后完全相同的问题在本地匹配。相近问法先在本地筛选，再由豆包根据脱敏问题和一条候选标题判断意图是否相同。输出仅接受 0 或 1，最多 8 个输出 Token。命中后使用审核原文。无可靠依据或模型异常时转人工。其他私聊只生成草稿，群消息仅学习。

在工作台核对每次发送的消息编号、人工待办及豆包调用状态。模型直测与真实私聊回执分别统计。

回归命令为 `uv run pytest`、`node --test tests/nap_friend.test.cjs` 和 `npm.cmd --prefix web run typecheck`。

## M43 单好友知识回答与人工转接

测试仅对已明确获准的原测试好友开放。先完成 M41 并核对原发送回执，在工作台审核问答。授权过期后，使用相同的本机容器与 `uv run python scripts/nap_trial.py --doubao --friend-test`。取得新一轮授权后在项目目录运行 `uv run python scripts/arm_smart_test.py`，原好友和账号不变。脚本拒绝覆盖已开启过的智能测试。只在本地保存此次允许发送的审核答案和口令。撤销本地授权或去掉 `--friend-test` 重启服务即可停止测试。

测试有效期为 30 分钟。指定好友私聊发送“测试”紧接六位新口令、一个半角空格和完整问题，每次只发一条纯文本。知识回答和人工转接各最多一次。等待工作台显示回执后再测试另一类。群聊仅学习，其他好友或没有测试前缀的普通私聊只生成草稿。工作台和测试结果不等同于好友已读。

系统先检索已审核且仍有效的问答，按机型规格、文字相似度和分数差筛选，再将脱敏问题和至多两条知识交给豆包。角色提示词在 `src/erp_agent/channels/smart_friend.py`。豆包只可选择知识编号，发送端使用审核原文和固定问候语。模型不可用时，仅允许唯一精确匹配直接回答。未命中、不确定或敏感问题先创建工作台人工待办，再发送固定接待话术。客服可查看昵称、号码、原因和处理状态。人工接管请在工作台操作，手机发言未必回传。

排查时核对工作台的“已审核原文精确命中 · 豆包不可用”或“豆包复核 · 已审核知识”、人工待办及两个独立回执。若接口欠费，结清账单并等待 M39 恢复探测。离线验证使用 `uv run pytest tests/test_smart_friend.py tests/test_friend_test.py` 和 `node --test tests/nap_friend.test.cjs`。

此模式只验证独立小号，扫码可能使同号 Windows QQ 下线。使用已授权的测试会话。默认没有自动发送，消息仅在中转和读取进程都连接时处理。小号群聊只学习，即使 @ 也不建草稿。好友私聊可创建草稿。手机手动回复不会触发人工接管或自动形成问答，请在工作台记录最终答复。群友回答进入待审核队列。

## M41 单好友收发测试

只有明确授权的单次测试可启用此选项。测试不启用通用自动回复。保持全局草稿模式。在本地忽略目录 `data/nap-lab` 使用 `compose.yaml`、`history.yaml` 和 `friend.yaml` 三个模板。仅将 `friend-test/` 目录只读挂载给测试小号。该目录的 `grant.json` 由操作员在本地创建，含字符串 account、peer、随机六位大写英文字母 code，以及整数 Unix 秒 start、until。每次使用新口令，有效期最多 1800 秒。不得上传本地文件。启动命令如下。

```powershell
docker.exe --context desktop-linux compose --project-directory "data/nap-lab" -f "data/nap-lab/compose.yaml" -f "data/nap-lab/history.yaml" -f "data/nap-lab/friend.yaml" up -d
docker.exe --context desktop-linux compose --project-directory "data/nap-lab" exec -T --user node nap node /friend.cjs verify
uv run python scripts/nap_trial.py --doubao --friend-test
```

登录小号后确认 verify 返回 verified。仅接受指定好友实时私聊的单一文本段，内容为“测试”紧接口令。验证在线账号、好友关系、排除清单、消息新鲜度和静默状态后，最多发送一条固定测试确认。不会转发用户输入或模型输出。工作台仅显示好友尾号和状态。收到接口回执不代表对方已读。发送结果未知也不自动重试。需要停用时撤销本地授权文件并以不带 `--friend-test` 的命令重启试用进程。

离线验证运行 `uv run pytest tests/test_friend_test.py` 与 `node --test tests/nap_friend.test.cjs`。这两项测试都不会访问真实好友。

### M42 防重复目录与回执

小号容器初始化时单独创建 `/run/nap-study/friend-locks`，权限为 0700，属主为 node 用户。父目录仍归 root 所有。已运行的旧容器可在本地试用目录执行一次 `docker compose exec -T --user root nap node -e "require('/history.cjs').initLocks()"`，仅适用于该子目录不存在的情况。执行 `docker compose exec -T --user node nap node /friend.cjs probe` 验证实际写入和清理临时标记，返回 writable 表示通过，不会向 QQ 发送消息。

工作台区分发送前失败、接口拒绝、回执未知和已确认。新测试只有收到有效的消息编号才算接口确认，不表示好友已读。任何结果都保留本机防重复文件，重启后也不会自动重试。请勿删除旧标记或复用口令。更换口令时仅替换本地授权文件，保留原账号和好友范围。

## 本机部署

在 Windows 项目根目录运行。需要已安装依赖、已启动的 Docker Desktop Linux 引擎、已配置内部密钥和内部账号排除清单。主服务保持草稿模式，关闭自动发送。本次试跑没有开机自启。

1. 将 `docs/nap-trial/` 中的两个模板复制到忽略的 `data/nap-lab/`，分别命名为 `compose.yaml` 和 `napuketto.toml`，把两个文件中的 `TEST_ACCOUNT` 换成同一测试小号。只挂载组件缓存和扫码目录。运行日志及登录态使用临时内存。首次下载预留足够内存和磁盘，现有缓存可复用。
2. 在该目录创建 `scope.toml`。默认建议写入 `mode="test"`，仅处理以“测试”开头的消息。可用 `mode="allowlist"` 并分别在两行设置 `groups` 与 `peers`，值为英文逗号分隔的号码字符串。已授权整个测试账号时可用 `mode="all"`。切换范围后重启读取进程。
3. 从根目录执行以下 PowerShell 命令。若中转容器重建，需重新启动读取进程和扫码容器。

```powershell
Set-Location -LiteralPath 'E:\ERP Agent'
docker.exe --context desktop-linux compose -f data/nap-lab/compose.yaml up -d counter
Start-Process -WindowStyle Hidden -FilePath '.\.venv\Scripts\pythonw.exe' -ArgumentList 'scripts/nap_trial.py' -WorkingDirectory (Get-Location).Path
Start-Sleep -Seconds 8
Get-Content data/nap-lab/trial-status.json
```

确认文件中当前进程的 stage 为 connected。它仅表示本地中转就绪。再运行以下命令，手动打开本地 `state/<测试小号>/cache/qr/qrcode.png` 扫码。

```powershell
docker.exe --context desktop-linux compose -f data/nap-lab/compose.yaml up -d --no-deps --force-recreate nap
```

## 验收与停止

### 群聊学习与日报（M27 至 M29）

使用下方豆包模式启动后，已授权范围内的新群文字在本地排除内部、系统和自身账号，先脱敏，再按同群最多 5 条新消息和 8 个已有问题提交主题判断。敏感和明显的订单信息在本地过滤。旧版只给群友回答打了群聊标记，因此只自动重分析能从群友回答确认会话类型的历史记录，无法归类的记录保留原状。不会把私聊送入群聊分类器。来源角色缺失时按普通群友处理。

未引用的回答要求在配对时间窗内，引用可回看同群 30 天内的问题。豆包给出关联建议，本地再核对来源、时间、引用、发言人和型号。多位回答者可以对应同一个问题，分别审核。官方、群管理、群友的来源权重为 0.95、0.75、0.55，权重仅用于审核参考。传闻不生成候选。原始消息仍按一天清理。脱敏问题摘要、来源标记、不可逆关联标识和审核资料在独立试跑库保留。

在试跑工作台连接后查看“群聊学习日报”。日报按北京时间的消息日期动态统计，每 15 秒刷新，可选择历史日期。未解答列表跨日期，显示最近 50 个还没有待审或已通过答案的问题。只在知识审核队列明确通过后发布。日报不会发送到 QQ。验证命令为 `uv run pytest tests/test_group_triage.py tests/test_group_study.py tests/test_group_report.py`。

### M26 可选豆包模式

默认启动仍为本地模式。获得脱敏数据调用授权后，可将上面的启动参数改成 `-ArgumentList 'scripts/nap_trial.py --doubao'`。只运行一个读取进程。工作台连接后显示“豆包已启用”。恢复本地模式时移除这一参数并重启小号工作台。两种模式都不提供发送接口。

使用根目录 .env 的 LLM_PROVIDER、LLM_BASE_URL、LLM_API_KEY、LLM_MODEL，限定 doubao 和方舟北京官方地址。群聊先在本地筛选、配对，模型只整理脱敏问题和答案，仍需审核。私聊知识不足时仅向模型提供预定义的追问主题。已有可靠知识时仅提交脱敏问题和最多两条知识片段。敏感问题直接转人工。昵称、账号字段和 ERP 用户资料不拼入提示词。自由文本规则可能漏掉没有明显标记的姓名等信息。仅在授权会话中使用。

使用 `uv run pytest tests/test_nap_ark.py` 做模拟验证。仅在需要使用真实模型处理虚构数据时给测试进程设置 `ERP_TEST_ARK_SYNTHETIC=1`。

打开 [试跑工作台](http://127.0.0.1:3000/customer-service?trial=1)，确认租户 nap-trial，使用本机管理密钥。只连接回环地址 18080，使用独立 trial.db。默认禁用云模型，始终禁用外部向量服务。每 15 秒检查候选，脱敏消息保留一天。审核、草稿、知识版本保留在测试库。接收端状态只记录分类计数，容器停止后请检查状态，避免误把工作台可访问当作 QQ 在线。

用两个不同群成员提问和引用回答掌机固件问题，检查未 @ 时只产生候选。审核通过后让好友私聊同一问题，检查草稿证据和人工待办。不要把合成知识发布到正式库。运行 `uv run pytest tests/test_nap_lab.py tests/test_trial_service.py` 验证。

停止接收使用 `docker.exe --context desktop-linux compose -f data/nap-lab/compose.yaml down`。退出工作台服务前核对 trial-status.json 的 PID 和进程命令行，仅停止对应的 nap_trial.py。旧测试产生的持久日志不会随本次容器退出清理。

## M34 产品问题与人工补答

在项目根目录运行 `uv run python scripts/nap_trial.py --doubao` 后，试跑服务每分钟检查一批未复核消息。按会话分批脱敏，群消息先完成分类，私聊仅处理客户提问。原始消息过期后无法重新分析。产品清单保留提取后的问题、来源类型和处理进度。模型超限时保留未完成批次。服务停止时可单独运行 `uv run python scripts/review_products.py` 续跑，避免两个任务同时处理同一批次。

在「待补充知识清单」优先核对明确机型的问题。标记为「已有回答待核实」的条目可先在「知识审核」检查已有候选。相同问句忽略大小写、空格及标点后合并。点击「补充回答」可修改问题、注明适用机型并补答。「提交待审核」只建立候选。驳回后问题回到清单，批准后才写入知识库。历史候选保留原审核状态。此流程不发送 QQ 消息。

运行 `uv run pytest tests/test_product_focus.py tests/test_trial_service.py` 和 `npm.cmd --prefix web run typecheck` 验证。

## M35 上下文草稿

在清单点击「核对草稿」查看缺失条件与脱敏依据，编辑机型、标准问题和回答。留空代表证据不足。群友个例不能当作官方结论。提交后仍须在知识审核中批准。草稿和选中的脱敏摘录存放在小号数据库，独立于 QQ 回复草稿。

在项目根目录执行 `uv run python scripts/review_gap_context.py`，只对仍有原始记录的开放问题调用豆包。每条只使用同会话前 12 分钟及后 15 分钟内通过过滤的上下文，最多取前 18 条、后 35 条。脚本按上下文摘要复用本地预览，文件位于已忽略的 `data/nap-lab/gap-context/`。

操作员逐条核对来源后，可在该目录创建 `checked.json`，用问题 ID 作键，值为相应预览对象并补充 `note`。保留 digest，核对 product、model_lines、answer 和 answer_lines。缺证据的字段填空字符串并清空对应行号数组。执行 `uv run python scripts/review_gap_context.py --apply-checked` 只导入未创建过的内部草稿。原始上下文变化时需重新复核。运行 `uv run pytest tests/test_gap_context.py` 验证。

## M36 自动补充与人工锁定

运行 `uv run python scripts/nap_trial.py --doubao` 即启用后台复核，无需同时运行离线脚本。每轮结束约 30 秒后检查下一批。新问题须先完成产品筛选。首次处理时可参考提问者前 12 分钟内最多 8 条脱敏消息。超过 15 分钟的回复需有明确引用或具体机型与主题依据。群聊和私聊分别取证，私聊客户的自述可补充机型，不能作为客服答复。接收器若没有采集人工答复，相关答案会留空。

对相同标准问句忽略大小写、空格和标点后合并。每个来源使用独立的匿名会话标识和进度。已有内容只补空缺，不自动改写非空字段。豆包选择证据，答案显示脱敏摘录。模型限流或失败会延后重试。服务重启后沿用本地进度。没有新证据时不重复调用。

「保存修改」会保存并锁定整条人工草稿，允许暂时留空。不同页面的旧版本无法覆盖已保存的修改。关闭页面前请先保存。提交待审核和批准入库仍分两步完成。自动补充不发送消息。运行 `uv run pytest tests/test_gap_worker.py tests/test_gap_context.py` 和 `npm.cmd --prefix web run typecheck` 验证。

## M37 小号在线检测与掉线恢复

启动方式不变。工作台连接试跑服务后，在「QQ 小号 · 连接检测」检查容器、转发器、本地监听和最近收件时间。后台每轮完成后约 60 秒复查。登录事件、QQ 进程持有的外部 TCP 连接和最近收件共同提供证据，不能替代腾讯服务端的登录认证。近五分钟没有新消息只提示空闲。连续两次未发现外部连接或日志明确报告退出时，在工作台显示掉线告警。检测失败单独显示未知。工作台关闭时不向 QQ 推送通知。

确认掉线后，点击「重新登录小号」并确认，后台复查状态后才启动或重启 nap。临时容器日志会丢失。扫描工作台显示的二维码，切勿转发。二维码由登录后的本机管理接口临时读取，禁止缓存。无需操作主号。正常在线时重登接口拒绝请求。

每次登录后对前五秒的群聊同步记录做一次只读对账。若提示遗漏，在项目目录执行 `uv run python scripts/recover_group.py --start "$start" --end "$end" --login-sync`。使用带时区的 ISO 时间，开始时间为掉线前最后一条消息之后，结束时间为登录同步结束，窗口最长 12 小时。核实预览后加 `--apply` 写入学习队列。仅在同步记录按群内时间顺序返回时使用该模式，程序会跳过已知历史锚点及之前的内容。普通实时窗口去掉 `--login-sync`。重跑检查 eligible 应为 0。

容器只保留可见的同步片段，原始发送时间和完整消息编号可能缺失。同步批次使用接收时间并分开处理，不与实时聊天按时间拼接。对账无法证明整段离线历史已覆盖。运行 `uv run pytest tests/test_nap_health.py tests/test_trial_service.py` 验证。

## M38 客户需求排行

在已配置豆包的试用环境运行 `uv run python scripts/nap_trial.py --doubao`。后台每分钟检查一批已沉淀至少 90 秒的消息，先脱敏，再由豆包提取问题和归并同义问法。离线补跑可在试用服务停止时执行 `uv run python scripts/review_demands.py`，避免两个任务同时分析。处理范围限本地仍在保留期内的可用消息，已处理记录会跳过。模型限流或预算用尽时留待后续处理。

打开工作台的「客户需求排行」，筛选产品咨询、故障反馈、功能建议或购买需求。同一会话中同一人 90 秒内分开发出的同一问题合计一次。不同用户的同义问题分别计次，咨询次数不代表独立客户数。综合分为咨询次数乘以相关性权重，明确产品为 3，通用掌机为 2，其余待核实为 1。机型、规格和检测目的等有差异时分开核对。同步记录的接收时间可能与实际发言时间不同，合并结果需人工复核。

展开条目核对问法，补充机型和答案，保存修改后可提交审核。排行不会自动发布知识或发送消息。回归测试运行 `uv run pytest tests/test_demand.py tests/test_trial_service.py` 和 `npm.cmd --prefix web run typecheck`。

## M39 豆包告警与补分析

运行 `uv run python scripts/nap_trial.py --doubao`，打开试用工作台查看「豆包 · 自动学习」。工作台每 15 秒读取一次需要内部鉴权的 `GET /api/v1/ark-health`。页面只展示汇总，不记录供应商错误正文。关闭页面后后台继续采集和检查，不发送 QQ 告警或回复。

欠费、授权或请求参数错误等待 5 分钟，限流、网络、服务端或响应异常等待 1 分钟。等待期间不重复请求。到期后由下一次业务请求或后台固定短请求检查恢复，后者不含聊天数据。所有请求均受预算限制。成功后原有任务按各阶段的完成记录继续补分析，不重新发送历史私聊回复。积压数按未完成需求提取、产品分析或群聊分类及上下文复核的消息去重，排除最近 90 秒。待归并问题单独统计。仍执行试用环境 24 小时保留期，请在最早到期前处理异常。

用量按北京时间汇总最近 7 天，含恢复检测。已明确拒绝的 400、401、403、404 和 429 请求释放本次预留。网络中断、缺少用量和旧失败记录保留未核实额度，避免超预算。每日预算在北京时间零点重新计算，预算占用包含预留。

费用优先使用 `LLM_INPUT_PER_MILLION` 和 `LLM_OUTPUT_PER_MILLION` 两项人民币单价。两者均未配置时，版本化 Doubao Seed 2.2 Turbo 文本请求按[方舟常规在线推理标价](https://docs.volcengine.com/docs/ark/model-pricing)估算，每百万 Token 输入 3 元、缓存命中 0.15 元、输出 15 元。仅有总量的旧记录按最低与最高单价展示参考范围，其他未知单价显示无法估算。优惠、套餐和实际扣款请核对平台账单。

验证命令为 `uv run pytest tests/test_ark_health.py tests/test_trial_service.py` 和 `npm.cmd --prefix web run typecheck`。自动化测试使用模拟响应。

## M40 自动回复预演与正式 OneBot 发送

在项目目录运行 `uv run python scripts/nap_trial.py --doubao` 和 `npm.cmd --prefix web run dev`。打开 [小号工作台](http://127.0.0.1:3000/customer-service?trial=1)，在「自动回复预演」选择好友私聊、群聊单独 @ 或普通群聊，输入问题。预演接口 `GET /api/v1/reply-preview` 与 `POST /api/v1/reply-preview` 需要内部鉴权，只读取试用租户的知识，不调用模型、不写对话、不发送。新草稿详情显示策略原因。试用容器只接收消息，试用服务没有发送接口。

匹配仅接受一条纯文本问题，忽略英文大小写、全半角和末尾问号等差异。必须唯一命中仍生效的知识版本，且对应候选已审核，问题和答案与审核内容一致。只使用审核原文。询价、订单、投诉、安全风险、隐私和多媒体等情况转人工。固件或刷机指导仅保留草稿。群聊未单独 @ 仅采集。历史导入和学习积压不触发发送。

实际投递由独立的正式 ERP-Agent OneBot 11 入口 `POST /api/v1/channels/onebot/events` 处理。正式租户使用自己的已审核知识，不自动共享小号数据。需要支持签名事件、人工发言回传、登录账号查询和发送回执的 OneBot 服务。部署前验证 `message_sent` 含正确的目标会话，确保人工接管能触发静默。只允许在获得真实发送授权后开启。试用脚本无法通过修改开关变成正式发送端。

正式环境需同时配置 `QQ_REPLY_MODE=auto`、`AUTO_REPLY_ENABLED=true`、`QQ_AUTO_ADAPTER=onebot_v11`、`QQ_AUTO_ACCOUNT`、内部及系统排除名单、OneBot 地址、访问令牌和 webhook 签名密钥。私聊仅限 `QQ_AUTO_PEERS` 中的好友，群聊仅限 `QQ_AUTO_GROUPS` 与 `QQ_ALLOWED_GROUP_IDS` 交集。名单均用英文逗号分隔并保存在本地。空名单禁止对应投递。使用数组类型消息段，事件需带 Unix 秒时间戳。30 秒前的消息不投递。正式自动模式强制防抖并在发送前复核知识版本、静默、冷却和账号。回执不明不自动重发。停用时恢复草稿配置并重启正式服务。

运行 `uv run pytest tests/test_approved_reply.py tests/test_trial_service.py tests/test_nap_lab.py` 验证策略与模拟回执。真实发送和同号在线需要单独实测。
