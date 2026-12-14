<#
.SYNOPSIS
    ERP-Agent v3 Windows Lite Mode (Zero-Docker Direct NapCatQQ OneBot v11 Launcher)
.DESCRIPTION
    Starts ERP-Agent using local SQLite WAL + in-memory 2.5s debounce & 30m silence guard.
    Connect NapCatQQ OneBot v11 HTTP Post directly to:
      http://127.0.0.1:8000/api/v1/channels/onebot/events
#>

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$EnvLite = Join-Path $RepoRoot ".env.lite"
if (-not (Test-Path $EnvLite)) {
    @"
# ERP-Agent v3 Zero-Docker Lite Configuration (SQLite + Direct NapCatQQ OneBot v11)
APP_ENV=lite
DEFAULT_TENANT_ID=default
INTERNAL_API_KEY=dev-internal-ops-key
DATABASE_URL=sqlite+aiosqlite:///./data/erp_agent_lite.db
MEDIA_LOCAL_DIR=./data/media
AUTO_INIT_SQLITE=true

# Direct NapCatQQ OneBot v11 HTTP API (for sending replies back to QQ)
ONEBOT_API_URL=http://127.0.0.1:3000
ONEBOT_ACCESS_TOKEN=
ONEBOT_WEBHOOK_SECRET=
ONEBOT_GROUP_REQUIRE_AT=true

# Omnichannel Guards
CHANNEL_DEBOUNCE_SECONDS=2.5
HUMAN_TAKEOVER_SILENCE_SECONDS=1800

# Optional LLM (OpenAI-Compatible: DeepSeek / OpenAI / Gemini / Ollama)
# Leave LLM_API_KEY empty to use grounded deterministic ERP reply mode
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=
LLM_MODEL=deepseek-chat
"@ | Set-Content -Path $EnvLite -Encoding UTF8
    Write-Host "[ERP-Agent Lite] Created .env.lite (you can add LLM_API_KEY anytime)." -ForegroundColor Cyan
}

# Load .env.lite into current process environment
Get-Content $EnvLite | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
        $idx = $line.IndexOf("=")
        $key = $line.Substring(0, $idx).Trim()
        $val = $line.Substring($idx + 1).Trim()
        [System.Environment]::SetEnvironmentVariable($key, $val, "Process")
    }
}

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Green
Write-Host " ERP-Agent v3 Lite Mode (Zero-Docker SQLite + Direct QQ OneBot)" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Green
Write-Host " 1. NapCatQQ HTTP Post URL : http://127.0.0.1:8000/api/v1/channels/onebot/events"
Write-Host " 2. NapCatQQ Reply API     : $env:ONEBOT_API_URL"
Write-Host " 3. Swagger API Docs       : http://127.0.0.1:8000/docs"
Write-Host " 4. Streamable HTTP MCP    : http://127.0.0.1:8000/mcp"
Write-Host "=================================================================" -ForegroundColor Green
Write-Host ""

uv run uvicorn erp_agent.api.main:app --host 127.0.0.1 --port 8000
