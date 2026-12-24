# M22 · Napuketto 上线前核验

本次核验针对 [milestone-1.0](https://github.com/NapukettoDev/Napuketto/releases/tag/milestone-1.0) 的提交 `f923d19a078b7f2a66e1cbb3c7b9bffc90bd7e0f`。目前不启用个人号接入。

| 核验项 | 结论与依据 |
|---|---|
| 项目代码 | [MIT 许可](https://github.com/NapukettoDev/Napuketto/blob/milestone-1.0/LICENSE)允许免费商用许可覆盖的代码，复制或分发时保留版权和许可声明。[项目说明](https://github.com/NapukettoDev/Napuketto/tree/milestone-1.0)强调学习研究以及遵守平台条款。 |
| 个人号商业客服 | 没有核实腾讯对该接入方式或原生组件的商用授权。[腾讯服务协议](https://edu.tencent.com/agreement.html)第 4.1、4.4、4.5 条涉及商业使用、第三方登录及信息获取。上线前应核对具体适用协议和授权范围。 |
| 同一账号双端在线 | [运行时设计](https://github.com/NapukettoDev/Napuketto/blob/milestone-1.0/docs/architecture/runtime.md)包含独立登录流程。[运维手册第 116 行](https://github.com/NapukettoDev/Napuketto/blob/milestone-1.0/docs/guides/operations.md#L116)列出同号另一端可能顶掉连接。未用生产账号实测，不能承诺共存。 |
| 本机环境 | 检查时 Windows x64、QQNT 9.9.29.47354、默认 Node.js 22.21.0。发布版要求 Node.js 24.11.0 或更高。未替换工作台依赖。 |
| 历史消息 | [协议文档](https://github.com/NapukettoDev/Napuketto/blob/milestone-1.0/docs/protocols/onebot11.md#L111)明确过滤历史积压，收到新事件不能证明有完整历史。 |

在工作区根目录执行 `.\.venv\Scripts\python.exe scripts/check_napuketto.py` 查看运行环境和草稿开关。执行 `.\.venv\Scripts\python.exe -m pytest tests/test_napuketto_check.py` 测试。检查工具不登录账号，不访问消息，不输出密钥，也不能自动验证授权或双端兼容性。

后续验收应在平台许可范围内使用独立测试账号和非客户数据，确认桌面及后台同时收取测试私聊和普通群消息、桌面能手动回复、断线重连不互踢。若账号被挤下线则停止。禁止以两个不同账号分别在线代替同号验证。历史提取应验证可取时间范围、内部身份排除、去重、脱敏和审核门槛。历史内容不进回复队列。任何接入都应验证无发送回执、无鼠标和焦点操作。
