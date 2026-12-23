#Requires -Version 5.1
# One local snapshot. Do not load the live assistant, clipboard or .env.
param(
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$AccountNickname,
    [string]$Exe = 'D:\Softs\QQNT\QQ.exe',
    [switch]$Library
)
$ErrorActionPreference = 'Stop'

function Find-QQClass($Nodes, [string]$Token) {
    foreach ($node in $Nodes) {
        if (($node.Current.ClassName -split ' ') -ccontains $Token) { $node }
    }
}

function Get-QQStructure([switch]$IncludeControls, [switch]$History) {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $scope = [System.Windows.Automation.TreeScope]::Descendants
    $any = [System.Windows.Automation.Condition]::TrueCondition
    $button = [System.Windows.Automation.ControlType]::Button
    $processes = @(Get-Process -Name QQ -ErrorAction SilentlyContinue)
    if ($IncludeControls -and !$processes.Count) { return @{ status = 'no_qq' } }
    $windows = @(
        foreach ($p in $processes) {
            if ($p.Path -ne $Exe -or $p.MainWindowHandle -eq 0) { continue }
            $root = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle)
            if ($root.Current.IsOffscreen) { continue }
            $nodes = $root.FindAll($scope, $any)
            $avatars = @(Find-QQClass $nodes 'user-avatar' | Where-Object {
                $_.Current.ControlType -eq $button -and $_.Current.Name -ceq ($AccountNickname + '的头像')
            })
            if ($avatars.Count -eq 1) { [pscustomobject]@{ Nodes = $nodes } }
        }
    )
    if ($windows.Count -ne 1) { return @{ status = 'account_missing_or_ambiguous' } }
    Measure-QQLayout $windows[0].Nodes -IncludeControls:$IncludeControls -History:$History
}

function Measure-QQLayout($nodes, [switch]$IncludeControls, [switch]$History) {
    $scope = [System.Windows.Automation.TreeScope]::Descendants
    $any = [System.Windows.Automation.Condition]::TrueCondition
    $button = [System.Windows.Automation.ControlType]::Button
    $layout = [ordered]@{
        sessions = @(Find-QQClass $nodes 'recent-contact-list')
        selected = @(Find-QQClass $nodes 'recent-contact-item--selected')
        title = @(Find-QQClass $nodes 'chat-header__contact-name')
        list = @(Find-QQClass $nodes 'chat-msg-area__vlist')
        bar = @(Find-QQClass $nodes 'func-bar-top')
        inputBox = @(Find-QQClass $nodes 'msg-input')
    }
    foreach ($part in $layout.Keys) {
        $matchesForPart = $layout[$part]
        if ($matchesForPart.Count -ne 1 -or $matchesForPart[0].Current.IsOffscreen) {
            return @{ status = 'missing_or_ambiguous'; control = $part }
        }
    }
    # The two toolbar labels are a local layout hint, never proof of peer identity.
    $controls = $layout.bar[0].FindAll($scope, $any)
    $labels = @($controls | Where-Object { $_.Current.ControlType -eq $button } |
        ForEach-Object { $_.Current.Name })
    if ($History -and $IncludeControls) {
        $groupTools = @($labels | Where-Object { $_ -in @('群文件','群设置','群聊设置','群公告','群应用') })
        if ($groupTools.Count) { return @{status='group'; layout=$layout} }
        # A non-friend DM has no call controls. This hint is only for the confirmed page.
        if ($labels -contains '添加好友' -and $labels -notcontains '邀请加群' -and
            !@(Find-QQClass $nodes 'group-member-list').Count) {
            return @{status='ready'; layout=$layout}
        }
    }
    foreach ($label in '发起群聊','远程协助') {
        $found = @($labels | Where-Object { $_ -ceq $label })
        if ($found.Count -ne 1) { return @{ status = 'private_layout_unconfirmed' } }
    }
    $editors = @(Find-QQClass ($layout.inputBox[0].FindAll($scope, $any)) 'ExEditor-qq-msg-editor')
    if ($editors.Count -ne 1 -or $editors[0].Current.IsOffscreen) {
        return @{ status = 'missing_or_ambiguous'; control = 'editor' }
    }
    $editor = $editors[0]
    if ($IncludeControls) { return @{ status = 'ready'; layout = $layout } }
    $parts = $layout.list[0].FindAll($scope, $any)
    $rows = @(Find-QQClass $parts 'message')
    $bubbles = @(Find-QQClass $parts 'msg-content-container')
    $own = @(Find-QQClass $bubbles 'container--self')
    $peer = @(Find-QQClass $bubbles 'container--others')
    $textNodes = $false
    foreach ($bubble in $peer) {
        $condition = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Text)
        if ($bubble.FindFirst($scope, $condition)) { $textNodes = $true; break }
    }
    $status = 'partial_layout'
    if ($rows.Count -and $own.Count -and $peer.Count -and $textNodes) { $status = 'private_layout_observed' }
    return [ordered]@{
        status = $status
        own_bubble = [bool]$own.Count
        peer_bubble = [bool]$peer.Count
        peer_text_control = $textNodes
        title_has_automation_id = [bool]$layout.title[0].Current.AutomationId
        selected_has_automation_id = [bool]$layout.selected[0].Current.AutomationId
        row_has_automation_id = [bool]@($rows | Where-Object { $_.Current.AutomationId }).Count
        editor_has_automation_id = [bool]$editor.Current.AutomationId
        editor_empty_marker = ($editor.Current.ClassName -split ' ') -ccontains 'is-empty'
        editor_text_pattern = $editor.GetCurrentPropertyValue(
            [System.Windows.Automation.AutomationElement]::IsTextPatternAvailableProperty)
        editor_value_pattern = $editor.GetCurrentPropertyValue(
            [System.Windows.Automation.AutomationElement]::IsValuePatternAvailableProperty)
    }
}

if ($Library) { return }
try {
    Get-QQStructure | ConvertTo-Json -Compress
} catch {
    # Never include provider exceptions, window titles or control values in diagnostics.
    '{"status":"snapshot_unavailable"}'
    exit 1
}
