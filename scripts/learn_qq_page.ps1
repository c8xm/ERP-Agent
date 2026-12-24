#Requires -Version 7.0
# One explicitly selected QQNT conversation. No focus, clipboard, navigation or sending.
param(
    [Parameter(Mandatory)][string]$AccountNickname,
    [Parameter(Mandatory)][ValidateSet('group','private')][string]$Kind,
    [switch]$ConfirmedCustomerPage,
    [switch]$FunctionsOnly
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\inspect_qq_uia.ps1" -AccountNickname $AccountNickname -Library
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$scope = [System.Windows.Automation.TreeScope]::Descendants
$any = [System.Windows.Automation.Condition]::TrueCondition

function Get-HistoryView($state = $null) {
    if (!$state) { $state = Get-QQStructure -IncludeControls -History }
    $wanted = if ($Kind -eq 'group') { 'group' } else { 'ready' }
    if ($state.status -ne $wanted) { return }
    $layout = $state.layout
    $label = $layout.title[0].Current.Name.Trim()
    if (!$label -or $label -match 'QQ游戏中心|QQ安全中心|QQ团队|系统通知|服务通知|腾讯客服|我的手机|文件传输助手|机器人') { return }
    $list = $layout.list[0]
    $rows = @(Find-QQClass ($list.FindAll($scope,$any)) 'message' | Where-Object { !$_.Current.IsOffscreen })
    if (!$rows.Count) { return }
    $anchor = @($label, $list.Current.ProcessId, ($layout.selected[0].GetRuntimeId() -join '.'),
        ($list.GetRuntimeId() -join '.'), ($rows[0].GetRuntimeId() -join '.'),
        ($rows[-1].GetRuntimeId() -join '.'), $rows.Count) -join '|'
    $identity = @($label, $list.Current.ProcessId, ($layout.selected[0].GetRuntimeId() -join '.'),
        ($list.GetRuntimeId() -join '.')) -join '|'
    return @{rows=$rows; anchor=$anchor; title=$label; identity=$identity}
}

function Get-HistoryText($node) {
    $items = @($node.FindAll($scope,$any))
    if (!$items.Count) { return }
    $parts = foreach ($item in $items) {
        if ($item.Current.ControlType -ne [System.Windows.Automation.ControlType]::Text) { return }
        $item.Current.Name
    }
    return ($parts -join '').Trim()
}

function Read-HistoryRow($row) {
    $gap = @{side='gap'}
    if ($row.Current.IsOffscreen) { return $gap }
    $nodes = $row.FindAll($scope,$any)
    $frames = @(Find-QQClass $nodes 'message-container')
    $bubbles = @(Find-QQClass $nodes 'msg-content-container')
    if ($frames.Count -ne 1 -or $bubbles.Count -ne 1 -or $bubbles[0].Current.IsOffscreen) { return $gap }
    $outer = $frames[0].Current.ClassName -split ' '
    $inner = $bubbles[0].Current.ClassName -split ' '
    if ($inner -ccontains 'mix-message__container--pic') { return $gap }
    $speaker = ''
    if ($outer -ccontains 'message-container--self' -and $inner -ccontains 'container--self' -and $inner -cnotcontains 'container--others') {
        $side='own'
    } elseif ($outer -cnotcontains 'message-container--self' -and $outer -cnotcontains 'message-container--align-right' -and $inner -ccontains 'container--others' -and $inner -cnotcontains 'container--self') {
        $side='peer'
        if ($Kind -eq 'group') {
            $names = @(Find-QQClass $nodes 'avatar-span')
            if ($names.Count -ne 1) { return $gap }
            $speaker=$names[0].Current.Name.Trim()
            if (!$speaker) { $speaker=Get-HistoryText $names[0] }
            if (!$speaker -or $speaker.Length -gt 160) { return $gap }
        }
    } else { return $gap }
    $quote=''
    if ($inner -ccontains 'reply-message__container') {
        $children = $bubbles[0].FindAll([System.Windows.Automation.TreeScope]::Children,$any)
        $refs = @(Find-QQClass $children 'reply-element')
        if ($refs.Count -ne 1) { return $gap }
        $quoted = @($refs[0].FindAll($scope,$any) | Where-Object {
            $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Text
        })
        if (!$quoted.Count) { return $gap }
        $quote=$quoted[-1].Current.Name.Trim()
        if (!$quote -or $quote.Length -gt 255) { return $gap }
        $parts=foreach($child in $children) {
            if ($child.Current.ClassName -match 'reply-element|text-element--at') { continue }
            if ($child.Current.ControlType -ne [System.Windows.Automation.ControlType]::Text) { return $gap }
            $child.Current.Name
        }
        $text=($parts -join '').Trim()
    } else {
        $text=Get-HistoryText $bubbles[0]
    }
    if (!$text -or $text.Length -gt 4000) { return $gap }
    $boundary=@(Find-QQClass $nodes 'message__timestamp').Count -gt 0
    return @{side=$side; text=$text; speaker=$speaker; boundary=$boundary; quote=$quote}
}

if ($FunctionsOnly) { return }
if (!$ConfirmedCustomerPage) { throw 'Confirm the selected customer page excludes staff and system messages.' }
try {
    $page=Get-HistoryView
    if (!$page) { throw 'unavailable' }
    $records=@(foreach ($row in $page.rows) { Read-HistoryRow $row })
    $check=Get-HistoryView
    if (!$check -or $page.anchor -cne $check.anchor) { throw 'changed' }
    $payload=@{kind=$Kind; confirmed=$true; title=$page.title; rows=$records}
    $OutputEncoding=[Text.UTF8Encoding]::new($false)
    Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
    try {
        $report=$payload | ConvertTo-Json -Depth 4 -Compress | & '.\.venv\Scripts\python.exe' -m erp_agent.learning.desktop 2>$null
        if ($LASTEXITCODE) { throw 'failed' }
        $report | ConvertFrom-Json | Select-Object rows,usable,paired,created,filtered | ConvertTo-Json -Compress
    } finally { Pop-Location }
} catch {
    '{"status":"page_unavailable_or_changed"}'
    exit 1
}
