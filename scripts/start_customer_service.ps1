param([switch]$Web,[switch]$SetupOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if ($Web) {
    $env:NEXT_TELEMETRY_DISABLED = '1'
    if (-not (Test-Path -LiteralPath 'web\node_modules\.bin\next.cmd')) {
        npm.cmd ci --prefix web --ignore-scripts --no-audit
        if ($LASTEXITCODE) { throw 'npm ci failed' }
    }
    npm.cmd --prefix web run dev -- --hostname 127.0.0.1
    exit $LASTEXITCODE
}
if (-not (Test-Path -LiteralPath '.env')) {
    $lines = @(
        'APP_ENV=lite','API_HOST=127.0.0.1','DATABASE_URL=sqlite+aiosqlite:///./data/service.db',
        'QQ_REPLY_MODE=draft','AUTO_REPLY_ENABLED=false','QQ_OFFICIAL_ENABLED=false',
        'QQ_APP_ID=','QQ_APP_SECRET=','QQ_ALLOWED_GROUP_IDS=','QQ_INTERNAL_IDS=',
        'QQ_SELF_IDS=','QQ_STAFF_IDS=','QQ_SYSTEM_IDS=','QQ_LEARN_PRIVATE=false',
        'LLM_PROVIDER=deepseek','LLM_API_KEY=','LLM_MODEL=deepseek-flash',
        'LLM_BASE_URL=https://api.deepseek.com','EMBEDDING_PROVIDER=deterministic'
    )
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    foreach ($name in 'INTERNAL_API_KEY','ONEBOT_WEBHOOK_SECRET','LANGBOT_WEBHOOK_SECRET','WECOM_TOKEN') {
        $bytes = New-Object byte[] 32
        $rng.GetBytes($bytes)
        $lines += "$name=$([Convert]::ToBase64String($bytes))"
    }
    $rng.Dispose()
    Set-Content -LiteralPath '.env' -Value $lines -Encoding ascii
}
if ($SetupOnly) { return }
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    uv sync --frozen --python 3.12
    if ($LASTEXITCODE) { throw 'uv sync failed' }
}
& '.\.venv\Scripts\python.exe' -m uvicorn erp_agent.api.main:app --host 127.0.0.1 --port 8000 --no-access-log
