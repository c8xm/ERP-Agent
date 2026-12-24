#Requires -Version 7.0
# Read-only UIA. No input, focus, clipboard, screenshots or persistent chat files.
param(
    [Parameter(Mandatory)][string]$AccountNickname,
    [string]$Exe = 'D:\Softs\QQNT\QQ.exe',
    [switch]$FunctionsOnly
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\inspect_qq_uia.ps1" -AccountNickname $AccountNickname -Exe $Exe -Library
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$scope = [System.Windows.Automation.TreeScope]::Descendants
$any = [System.Windows.Automation.Condition]::TrueCondition

function New-Token { [Guid]::NewGuid().ToString('N') }

function Get-ViewKey($layout) {
    $title = $layout.title[0]
    $name = $title.Current.Name.Trim()
    if (!$name -or $name -match 'QQ游戏中心|QQ安全中心|QQ团队|系统通知|服务通知|腾讯客服|我的手机|文件传输助手') { return }
    # QQ virtualizes history. A visible last row alone is not proof of a live tail.
    $nodes = $layout.list[0].FindAll($scope, $any)
    $panes = @(Find-QQClass $nodes 'ml-container')
    if ($panes.Count -ne 1) { return }
    $scroll = $null
    if (!$panes[0].TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern, [ref]$scroll)) { return }
    if ($scroll.Current.VerticallyScrollable -and $scroll.Current.VerticalScrollPercent -ne 100) { return }
    $rows = @(Find-QQClass $nodes 'message')
    if (!$rows.Count -or $rows[-1].Current.IsOffscreen) { return }
    # Compare only in process. Never send the name or transient UIA runtime IDs.
    return @($title.Current.ProcessId, ($layout.selected[0].GetRuntimeId() -join '.'),
        ($title.GetRuntimeId() -join '.'), ($layout.list[0].GetRuntimeId() -join '.'), $name) -join '|'
}

function Read-NewBubble($row) {
    if ($row.Current.IsOffscreen) { return }
    $nodes = $row.FindAll($scope, $any)
    $containers = @(Find-QQClass $nodes 'message-container')
    if ($containers.Count -ne 1) { return }
    $classes = $containers[0].Current.ClassName -split ' '
    if ($classes -ccontains 'message-container--self') { return @{own=$true; text=''} }
    if ($classes -ccontains 'message-container--align-right') { return }
    $bubbles = @(Find-QQClass $nodes 'msg-content-container')
    if ($bubbles.Count -ne 1 -or $bubbles[0].Current.IsOffscreen) { return }
    $bubble = $bubbles[0]
    $style = $bubble.Current.ClassName -split ' '
    if ($style -cnotcontains 'container--others' -or $style -ccontains 'container--self' -or
        $style -ccontains 'mix-message__container--pic') { return }
    $items = @($bubble.FindAll($scope, $any))
    if (!$items.Count) { return }
    $parts = foreach ($node in $items) {
        if ($node.Current.ControlType -ne [System.Windows.Automation.ControlType]::Text) { return }
        $node.Current.Name
    }
    $body = ($parts -join '').Trim()
    if ($body.Length -gt 0 -and $body.Length -le 8000) { return @{own=$false; text=$body} }
}

function Get-Delta($rows, $cursor) {
    # Only consume append operations. Scrolling away from the previous tail is ambiguous.
    $keys = @(foreach ($row in $rows) { $row.GetRuntimeId() -join '.' })
    if (!$keys.Count) { return @{reset=$true} }
    $index = [Array]::LastIndexOf($keys, $cursor)
    if ($index -lt 0 -or $keys[-1] -eq '' -or $rows[-1].Current.IsOffscreen) { return @{reset=$true} }
    $changes = @()
    for ($i = $index+1; $i -lt $keys.Count; $i++) {
        $change = Read-NewBubble $rows[$i]
        if (!$change) { $change = @{unsupported=$true} }
        $changes += $change
    }
    return @{cursor=$keys[-1]; changes=$changes}
}

function Send-LocalEvent($path, $data) {
    $payload = [Text.Encoding]::UTF8.GetBytes(($data | ConvertTo-Json -Compress))
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/channels/uia/watch/$path" -Headers $headers -NoProxy -MaximumRedirection 0 -ContentType 'application/json' -Body $payload -TimeoutSec 40
}

if ($FunctionsOnly) { return }
. "$PSScriptRoot\learn_qq_page.ps1" -AccountNickname $AccountNickname -Kind private -FunctionsOnly
$study = @{}
function Update-Study {
    $snapshot = Get-QQStructure -IncludeControls -History
    $Kind = if ($snapshot.status -eq 'group') { 'group' } else { 'private' }
    $page = Get-HistoryView $snapshot
    if (!$page) {
        $study.Clear()
        $null = Send-LocalEvent study/pulse @{}
        return
    }
    if ($study.identity -cne $page.identity) {
        $study.Clear()
        $study.identity = $page.identity
        $study.view = New-Token
    }
    $permit = Send-LocalEvent study/pulse @{view=$study.view; kind=$Kind}
    if (!$permit.grant) { $study.last=$null; return }
    if ($study.last -ceq $page.anchor -and $study.grant -ceq $permit.grant) { return }
    $rows = @(foreach ($row in $page.rows) { Read-HistoryRow $row })
    $check = Get-HistoryView
    if (!$check -or $check.anchor -cne $page.anchor) { return }
    $null = Send-LocalEvent study/page @{view=$study.view;grant=$permit.grant;kind=$Kind;
        title=$page.title;rows=$rows;confirmed=$true}
    $study.last=$page.anchor
    $study.grant=$permit.grant
}
$line = Get-Content -LiteralPath "$PSScriptRoot\..\.env" -Encoding UTF8 |
    Where-Object { $_ -match '^INTERNAL_API_KEY=' } | Select-Object -First 1
if (!$line) { throw 'Local API not configured' }
$headers = @{'X-Internal-API-Key'=$line.Substring(17).Trim().Trim('"').Trim("'")}
$mutex = [Threading.Mutex]::new($false, 'Local\ERPAgentQQPrivateDraft')
try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
if (!$owned) { throw 'A desktop watcher is already running' }
$previous = $null
$clock = [Diagnostics.Stopwatch]::StartNew()
while ($true) {
    Start-Sleep -Milliseconds 900
    if ($clock.ElapsedMilliseconds -ge $nextStudy) {
        try { Update-Study } catch { $study.Clear() }
        $nextStudy = $clock.ElapsedMilliseconds + 3500
    }
    try {
        $snapshot = Get-QQStructure -IncludeControls
        $key = if ($snapshot.status -eq 'ready') { Get-ViewKey $snapshot.layout }
        if (!$key) {
            $previous = $pending = $null
            $state = switch ($snapshot.status) {
                'no_qq' { 'no_qq' }
                'account_missing_or_ambiguous' { 'no_account' }
                default { 'no_private' }
            }
            $null = Send-LocalEvent heartbeat @{state=$state}
            continue
        }
        if ($key -cne $previous) {
            $previous = $key
            $view = New-Token
            $grant = $pending = $null
            $state = 'ready'
        }
        $pulse = Send-LocalEvent heartbeat @{state=$state; view=$view}
        if (!$pulse.grant) { $grant = $pending = $null; continue }
        $list = $snapshot.layout.list[0]
        $rows = @(Find-QQClass ($list.FindAll($scope, $any)) 'message')
        if (!$rows.Count -or $rows[-1].Current.IsOffscreen) { throw 'Missing tail' }
        if ($pulse.grant -cne $grant) {
            $grant = $pulse.grant
            $cursor = $rows[-1].GetRuntimeId() -join '.'
            $pending = $null
            $state = 'ready'
            continue
        }
        $delta = Get-Delta $rows $cursor
        if ($delta.reset) { throw 'Lost anchor' }
        $cursor = $delta.cursor
        foreach ($item in $delta.changes) {
            if ($item.unsupported) {
                if (!$pending.own) { $pending = $null }
                $state = 'unsupported'
                continue
            }
            $state = 'ready'
            if ($item.own -or !$pending) {
                $pending = @{view=$view; grant=$grant; own=$item.own; message_id=(New-Token); text=$item.text}
            } elseif (!$pending.own) {
                $pending.text += [Environment]::NewLine + $item.text
            }
            $since = $clock.ElapsedMilliseconds
        }
        $delta = $item = $null
        if (!$pending -or (!$pending.own -and ($clock.ElapsedMilliseconds - $since) -lt 2500)) { continue }
        if ($pending.text.Length -gt 8000) { $pending = $null; $state='unsupported'; continue }
        $verify = Get-QQStructure -IncludeControls
        if ($verify.status -ne 'ready' -or (Get-ViewKey $verify.layout) -cne $key) { throw 'View changed' }
        $latest = @(Find-QQClass ($verify.layout.list[0].FindAll($scope,$any)) 'message')
        if (!$latest.Count -or ($latest[-1].GetRuntimeId() -join '.') -cne $cursor) { continue }
        if (!$pending.own) {
            $name = $verify.layout.title[0].Current.Name.Trim()
            if ($name.Length -le 80) { $pending.display_name = $name }
        }
        $null = Send-LocalEvent change $pending
        $pending = $null
    } catch {
        $previous = $pending = $null
        try { $null = Send-LocalEvent heartbeat @{state='unavailable'} } catch {}
        Start-Sleep -Seconds 1
    }
}
