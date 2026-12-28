"""Fixed UI Automation operations. All variable input is JSON data on stdin."""

import json
import os

from .actions import Kind, Review
from .transport import ProviderError

NAVIGATE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$q = [Console]::ReadLine() | ConvertFrom-Json
$ui = [System.Windows.Automation.AutomationElement]
$window = $ui::FromHandle([IntPtr]$q.hwnd)
function Confirm-Window {
    if ($window.Current.ProcessId -ne $q.owner -or $window.Current.IsOffscreen -or
        $window.Current.Name -cne $q.title -or
        [System.Windows.Forms.Screen]::FromHandle([IntPtr]$q.hwnd).DeviceName -ne $q.display) { exit 2 }
}
function Wait-Permission {
    [Console]::WriteLine('ready')
    if ([Console]::ReadLine() -ne 'next') { exit 3 }
    Confirm-Window
}
Confirm-Window
$scope = [System.Windows.Automation.TreeScope]::Descendants
$condition = [System.Windows.Automation.PropertyCondition]
if ($q.mode -eq 'inspect') {
    $result = @()
    $roles = @{
        Button = [System.Windows.Automation.ControlType]::Button
        TabItem = [System.Windows.Automation.ControlType]::TabItem
        ListItem = [System.Windows.Automation.ControlType]::ListItem
        TreeItem = [System.Windows.Automation.ControlType]::TreeItem
        MenuItem = [System.Windows.Automation.ControlType]::MenuItem
        ComboBox = [System.Windows.Automation.ControlType]::ComboBox
        Edit = [System.Windows.Automation.ControlType]::Edit
    }
    foreach ($role in @('TabItem','MenuItem','Button','TreeItem','ListItem','ComboBox','Edit')) {
        $cond = $condition::new($ui::ControlTypeProperty, $roles[$role])
        $count = 0
        foreach ($item in $window.FindAll($scope, $cond)) {
            try {
                $c = $item.Current
                if ($c.IsOffscreen -or $c.IsPassword -or -not $c.IsEnabled -or
                    $c.Name.Length -eq 0 -or $c.Name.Length -gt 100) { continue }
                $r = $c.BoundingRectangle
                if ($r.Width -le 0 -or $r.Height -le 0) { continue }
                $center = [System.Drawing.Point]::new([int]($r.Left + $r.Width/2),[int]($r.Top + $r.Height/2))
                if ([System.Windows.Forms.Screen]::FromPoint($center).DeviceName -ne $q.display) { continue }
                $result += @{role = $role; name = $c.Name}
                if (++$count -ge 7) { break }
            } catch [System.Windows.Automation.ElementNotAvailableException] { continue }
        }
    }
    Confirm-Window
    [Console]::WriteLine((ConvertTo-Json -InputObject $result -Compress))
    exit 0
}
if ($q.mode -eq 'switch_window') {
    Wait-Permission
    $window.SetFocus()
    Start-Sleep -Milliseconds 160
    Confirm-Window
    [Console]::WriteLine('focused')
    exit 0
}
if ($q.mode -eq 'scroll') {
    $cond = $condition::new($ui::IsScrollPatternAvailableProperty, $true)
    $items = @($window)
    foreach ($item in $window.FindAll($scope, $cond)) { $items += $item }
    $area = 0
    foreach ($item in $items) {
        if ($item.Current.IsOffscreen -or -not $item.Current.IsEnabled) { continue }
        $pat = $null
        if (-not $item.TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern,[ref]$pat)) { continue }
        $b = $item.Current.BoundingRectangle
        if ($pat.Current.VerticallyScrollable -and $b.Width*$b.Height -gt $area) {
            $area = $b.Width*$b.Height
            $scroll = $pat
        }
    }
    if ($null -eq $scroll) { exit 4 }
    $before = $scroll.Current.VerticalScrollPercent
    $amount = [System.Windows.Automation.ScrollAmount]::LargeIncrement
    if ($q.value -eq 'up') { $amount = [System.Windows.Automation.ScrollAmount]::LargeDecrement }
    Wait-Permission
    $scroll.Scroll([System.Windows.Automation.ScrollAmount]::NoAmount, $amount)
    Start-Sleep -Milliseconds 240
    $after = $scroll.Current.VerticalScrollPercent
    if (($q.value -eq 'up' -and $after -ge $before) -or ($q.value -eq 'down' -and $after -le $before)) { exit 5 }
    [Console]::WriteLine('scrolled')
    exit 0
}
$match = $condition::new($ui::NameProperty, $q.value)
$types = @{
  'select_tab' = @('ControlType.TabItem')
  'select_item' = @('ControlType.ListItem','ControlType.TreeItem')
  'expand' = @('ControlType.MenuItem','ControlType.TreeItem','ControlType.ComboBox')
  'press_button' = @('ControlType.Button')
  'fill_empty' = @('ControlType.Edit')
}
$found = @()
foreach ($item in $window.FindAll($scope, $match)) {
    $c = $item.Current
    if (-not $c.IsOffscreen -and $c.IsEnabled -and -not $c.IsPassword -and
        $c.ControlType.ProgrammaticName -in $types[$q.mode]) { $found += $item }
}
if ($found.Count -ne 1) { exit 6 }
$item = $found[0]
function Get-Identity {
    $c = $item.Current
    $b = $c.BoundingRectangle
    if ($c.IsOffscreen -or $c.IsPassword -or -not $c.IsEnabled -or $c.Name -cne $q.value -or
        $b.Width -le 0 -or $b.Height -le 0) { exit 7 }
    $center = [System.Drawing.Point]::new([int]($b.Left + $b.Width/2),[int]($b.Top + $b.Height/2))
    if ([System.Windows.Forms.Screen]::FromPoint($center).DeviceName -ne $q.display) { exit 8 }
    return (($item.GetRuntimeId() -join '.') + ':' + $c.ProcessId + ':' + $b.ToString())
}
$identity = Get-Identity
if ($q.mode -eq 'fill_empty') {
    $edit = $item.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    if ($edit.Current.IsReadOnly -or $edit.Current.Value.Length -ne 0) { exit 13 }
}
if ($q.probe) {
    [Console]::WriteLine($identity)
    exit 0
}
Wait-Permission
if ((Get-Identity) -cne $identity) { exit 9 }
if ($q.mode -in @('select_tab','select_item')) {
    $tab = $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
    $tab.Select()
    Start-Sleep -Milliseconds 180
    if (-not $tab.Current.IsSelected) { exit 10 }
    [Console]::WriteLine('selected')
} elseif ($q.mode -eq 'expand') {
    $menu = $item.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $menu.Expand()
    Start-Sleep -Milliseconds 180
    if ($menu.Current.ExpandCollapseState -ne [System.Windows.Automation.ExpandCollapseState]::Expanded) { exit 11 }
    [Console]::WriteLine('expanded')
} elseif ($q.mode -eq 'fill_empty' -and ($q.ordinary -or $q.identity -ceq $identity)) {
    if ($edit.Current.IsReadOnly -or $edit.Current.Value.Length -ne 0) { exit 14 }
    $edit.SetValue($q.literal)
    Start-Sleep -Milliseconds 140
    if ($edit.Current.Value -cne $q.literal) { exit 15 }
    [Console]::WriteLine('filled')
} elseif ($q.mode -eq 'press_button' -and ($q.ordinary -or $q.identity -ceq $identity)) {
    $item.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    [Console]::WriteLine('invoked')
} else { exit 12 }
"""


def target(desktop, step, display):
    if display.upper().startswith("DISPLAY"):
        display = "\\\\.\\" + display
    candidates = []
    for hwnd in desktop._windows():
        pid = desktop._pid(hwnd)
        if not pid or pid == os.getpid() or desktop._class(hwnd) in (
                "shell_traywnd", "shell_secondarytraywnd", "workerw", "progman", "tooltips_class32"):
            continue
        if desktop._api.IsIconic(hwnd) or desktop._api.GetWindow(hwnd, 4):
            continue
        title = desktop.title(hwnd)
        if not title or desktop._display(hwnd).casefold() != display.casefold():
            continue
        if step.kind == Kind.SWITCH and step.value.casefold() not in title.casefold():
            continue
        candidates.append(dict(mode=step.kind.value, value=step.value, display=display,
                               owner=pid, hwnd=hwnd, title=title))
        if step.kind != Kind.SWITCH:
            break
    if len(candidates) != 1:
        raise ProviderError("선택한 모니터에서 대상 창 하나를 확인할 수 없습니다.")
    if step.kind == Kind.FILL:
        label, _, literal = step.value.partition("\n")
        candidates[0].update(value=label, literal=literal)
    return candidates[0]


def window_key(request):
    return request["hwnd"], request["owner"], request["title"]


def button_review(request, identity):
    if not identity or len(identity) > 500:
        raise ProviderError("버튼을 식별할 수 없습니다.")
    binding = json.dumps([request, identity], sort_keys=True)
    if "literal" in request:
        return Review("빈 입력란에 한 번 입력", request["title"] + " · " + request["value"],
                      request["literal"] + "\n앱에서 입력 중 내용을 외부로 보낼 수 있습니다.", binding=binding)
    return Review("버튼 한 번 누르기", request["title"], request["value"] +
                  "\n이 동작이 적용될 창과 버튼을 확인하세요.",
                  binding=binding)
