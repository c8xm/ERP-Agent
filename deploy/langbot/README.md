# LangBot + NapCatQQ Dumb Channel Proxy

In ERP-Agent v3, **LangBot (Apache-2.0)** and **NapCatQQ** act strictly as a **dumb transport proxy**:

1. All business logic, tenant routing, customer identity mapping, debounce/human-takeover guards, and LLM/MCP orchestration live inside `erp-agent` (never inside LangBot prompts or plugins).
2. Enable the optional QQ proxy stack:
   ```bash
   docker compose --profile qq up -d
   ```
3. Configure NapCatQQ to expose OneBot v11 WebSocket to LangBot (`ws://napcat:3001`), and configure LangBot to forward normalized inbound webhook payloads to `http://api:8000/api/v1/channels/langbot/webhook` with header `X-Webhook-Secret: $LANGBOT_WEBHOOK_SECRET`.
4. Future platforms (WeCom, WeChat, Feishu, DingTalk, Taobao/Douyin/JD) plug into the exact same `BaseChannelAdapter` port without modifying core ERP or agent logic.
