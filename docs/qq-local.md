# 小号私聊本地检索与草稿

在仓库根目录使用 PowerShell。先安装可选依赖，再下载固定版本的模型。已有本地服务时请勿重复启动。

```powershell
uv sync --locked --extra qq-local
.\.venv\Scripts\python.exe scripts/fetch_qq_encoder.py
.\.venv\Scripts\python.exe scripts/nap_trial.py --doubao
```

需要已有试用账号配置、草稿模式和 Docker 的小号采集容器。豆包参数沿用本地环境。此启动方式不启用好友发送测试。群聊只学习。工作台入口为 [客服工作台](http://127.0.0.1:3000/customer-service?trial=1)。

模型为 [Xenova/bge-small-zh-v1.5](https://huggingface.co/Xenova/bge-small-zh-v1.5)，使用 CPU、量化 ONNX 和归一化首向量。下载脚本校验固定文件摘要。检索阶段不联网，只缓存问题标题和同义问法向量。模型文件保存在被忽略的 data 目录。缺少模型时保留精确匹配、窄范围规则和人工处理。原有豆包学习任务仍按试用配置独立运行。

私聊先核对当前租户已发布且仍有效的问答。机型、意图、阈值与前两名分差限制语义草稿，采用唯一审核原文。草稿分支没有发送资格。部分条件不足的提问会生成澄清草稿并标记人工。后台每轮检查最近一小时内最多 500 条可学习消息，对已定义的缺失主题仅暂存标准问题，答案留空。人工编辑、驳回和批准后不会被同一模板覆盖。

## 本地验证

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_qq_semantic.py tests/test_approved_reply.py
.\.venv\Scripts\python.exe scripts/qq_replay.py
```

回放使用本机 data/nap-lab/reanalysis/m50-sample.json。每行样本是分组、脱敏问题和目标标题组成的三元数组，所有样本置于同一 JSON 数组。目标标题为空表示无可靠答案。文件不会随仓库分发。结果写入同目录的 m51-replay.md。添加 `--stage-gaps` 可把命中的空答案模板写入试用审核队列。运行时不调用豆包或 QQ。模拟加入草稿仅用于观察检索结果，无发布操作。群聊样本按私聊假设回放。首位相关与可用答案分别统计，开发样本不能估算线上准确率。
