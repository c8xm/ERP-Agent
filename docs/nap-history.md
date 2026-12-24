# 小号历史问答补录

M30 仅用于已授权的独立小号。历史查询和实时接收分别工作，旧消息不会创建草稿、触发静默或发送回复。只使用 Napuketto 公开的 OneBot 历史查询，无法保证获取手机或桌面端的全部聊天记录。

## 启用

先完成 [小号试跑](nap-trial.md) 的部署和豆包模式配置。把本目录下 nap-trial/history.yaml.example 复制为 data/nap-lab/history.yaml。下列切换会结束当前小号登录，需要重新扫码。已切换的实例不必重复执行。

```powershell
Set-Location -LiteralPath 'E:\ERP Agent\data\nap-lab'
docker.exe --context desktop-linux compose -f compose.yaml -f history.yaml up -d --no-deps --force-recreate --pull never nap
```

服务只绑定共享容器网络内的 127.0.0.1，凭据每次启动随机生成，仅保存在容器临时文件系统。OneBot 本身有发送能力，不要发布端口或共享配置。读取客户端只接受身份、群列表、好友列表和两类历史查询。切回普通模式需只使用 compose.yaml 重建 nap 并重新扫码。

## 检查及分批读取

```powershell
Set-Location -LiteralPath 'E:\ERP Agent'
.\.venv\Scripts\python.exe scripts/nap_history.py
.\.venv\Scripts\python.exe scripts/nap_history.py --apply --kind both --pages 1 --conversations 10
.\.venv\Scripts\python.exe -m pytest tests/test_nap_history.py
```

默认仅列出符合 scope.toml 的会话数。test 范围不补历史。--apply 才读取聊天并学习，--kind 可选 group、private、both。--offset 跳过指定数量的会话，列表顺序可能变化。每页最多 100 条，游标可能重复一条。脚本检查分页重叠和已存在的消息。统计 read 是去重后的接口条数，usable 是通过本地过滤的条数，group_staged 是新增到群学习队列的条数，private_candidates 是新增的私聊候选数。

固定镜像对应 [a935fdd 的历史查询实现](https://github.com/NapukettoDev/Napuketto/blob/a935fdd94ea974e2d54c9cd9cf21cfebe03b3b30/packages/adapter/src/onebot11/action/message/history.ts)。该版本可能只返回最近一条消息，发送者位于 sender.user_id。首查不传游标，后续优先使用消息序号，缺失时使用消息 ID。即使返回短页也尝试继续查询；空页、重复页或达到页数上限才停止。该版本明确返回“消息不存在”的 102 表示本次查询没有可取记录，其他错误单独统计。该接口不能保证跨设备漫游，空结果也不能推断其他设备没有历史。

只处理文本，排除内部及系统账号和标记为机器人的发言。群聊由定时任务按消息日期分类，旧日期请切换日报日期。私聊在本地识别客户问题与小号本人回答，只提交经过脱敏和静态知识筛选的问答对。没有可靠回答、只剩个人信息或不满足条件时不产生候选。每次只处理当前批次中的消息，分页范围外的上下文可能缺失。脱敏规则存在漏识别风险。所有候选均需人工审核，历史查询脚本不发布知识。
