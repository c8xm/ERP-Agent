#Requires -Version 5.1
param([string]$ProfilePath = "$PSScriptRoot\..\data\uia.json", [switch]$FillDraft)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class QQDesktop {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
}
'@
$profileData = Get-Content -LiteralPath $ProfilePath -Encoding UTF8 -Raw | ConvertFrom-Json
$keyLine = Get-Content -LiteralPath "$PSScriptRoot\..\.env" -Encoding UTF8 |
    Where-Object { $_ -match '^INTERNAL_API_KEY=' } | Select-Object -First 1
if (-not $keyLine) { throw 'Missing local internal API key' }
$headers = @{'X-Internal-API-Key'=$keyLine.Substring(17).Trim()}
function Get-QQControl($Root, [string]$Property, [string]$Value) {
    if (-not $Value) { return }
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::$Property, $Value)
    $nodes = $Root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$condition)
    if ($nodes.Count -eq 1) { return $nodes[0] }
}
function Get-QQView {
    $window = [QQDesktop]::GetForegroundWindow()
    if ($window -eq [IntPtr]::Zero -or [QQDesktop]::IsIconic($window)) { return }
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($window)
    $proc = Get-Process -Id $root.Current.ProcessId
    if ($proc.Path -ne $profileData.exe) { return }
    $title = Get-QQControl $root AutomationIdProperty $profileData.title_id
    if (-not $title -or $title.Current.IsOffscreen) { return }
    $entry = @($profileData.sessions | Where-Object { $_.title -ceq $title.Current.Name })
    if ($entry.Count -ne 1) { return }
    $list = Get-QQControl $root NameProperty $profileData.list_name
    if (-not $list -or $list.Current.IsOffscreen) { return }
    $rows = $list.FindAll([System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition)
    if (-not $rows.Count) { return }
    $last = $rows[$rows.Count - 1]
    if ($last.Current.IsOffscreen) { return }
    $parsed = [regex]::Match($last.Current.Name,$profileData.row_regex)
    if (-not $parsed.Success) { return }
    $senderId = $parsed.Groups['sender'].Value
    $messageId = $parsed.Groups['id'].Value
    $text = $parsed.Groups['text'].Value
    if ($senderId -notmatch '^\d+$' -or -not $messageId -or -not $text) { return }
    [pscustomobject]@{ root=$root; window=$window; session=$entry[0]; sender=$senderId;
        id=$messageId; text=$text; self=$profileData.self_id }
}
$previous = ''
while ($true) {
    Start-Sleep -Milliseconds 800
    try {
        $view = Get-QQView
        if (-not $view) { continue }
        $identity = "$($view.session.id)/$($view.id)"
        if ($identity -eq $previous) { continue }
        $body = @{kind=$view.session.kind; peer=$view.session.id; sender=$view.sender;
            message_id=$view.id; text=$view.text; self_id=$view.self} | ConvertTo-Json -Compress
        $reply = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/channels/uia/events' -Headers $headers -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body))
        $previous = $identity
        if ($FillDraft -and $reply.status -eq 'draft' -and $reply.reply_text) {
            $check = Get-QQView
            if (-not $check -or $check.window -ne $view.window -or $check.session.id -ne $view.session.id -or $check.id -ne $view.id -or $check.sender -ne $view.sender) { continue }
            $edit = Get-QQControl $check.root AutomationIdProperty $profileData.edit_id
            if (-not $edit -or $edit.Current.IsOffscreen) { continue }
            $pattern = $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
            if (-not $pattern.Current.IsReadOnly -and $pattern.Current.Value -eq '' -and [QQDesktop]::GetForegroundWindow() -eq $view.window) {
                $pattern.SetValue($reply.reply_text)
            }
        }
    } catch {
        Write-Warning 'QQ desktop unavailable or API request failed. Paused.'
        Start-Sleep -Seconds 3
    }
}
