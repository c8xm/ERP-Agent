# 小号本机试跑

此模式只验证独立小号，扫码可能使同号 Windows QQ 下线。使用已授权的测试会话。没有历史回补或自动发送，消息仅在中转和读取进程都连接时处理。群聊按主题和引用筛选，必须 @ 小号才创建草稿。好友私聊可创建草稿。只接收传入消息，因此手机手动回复不会触发人工接管或自动形成问答。请在工作台记录最终答复。群友回答进入待审核队列。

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

打开 [试跑工作台](http://127.0.0.1:3000/customer-service?trial=1)，确认租户 nap-trial，使用本机管理密钥。只连接回环地址 18080，使用独立 trial.db。禁用云模型和外部向量服务。每 15 秒检查候选，脱敏消息保留一天。审核、草稿、知识版本保留在测试库。接收端状态只记录分类计数，容器停止后请检查状态，避免误把工作台可访问当作 QQ 在线。

用两个不同群成员提问和引用回答掌机固件问题，检查未 @ 时只产生候选。审核通过后让好友私聊同一问题，检查草稿证据和人工待办。不要把合成知识发布到正式库。运行 `uv run pytest tests/test_nap_lab.py tests/test_trial_service.py` 验证。

停止接收使用 `docker.exe --context desktop-linux compose -f data/nap-lab/compose.yaml down`。退出工作台服务前核对 trial-status.json 的 PID 和进程命令行，仅停止对应的 nap_trial.py。旧测试产生的持久日志不会随本次容器退出清理。
