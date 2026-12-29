"""当前用户登录启动；仅在用户保存开关变化时修改计划任务。"""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path
import subprocess


def read_preferences(root):
    try:
        result = json.loads((Path(root)/'runtime'/'preferences.json').read_text(encoding='utf-8-sig'))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def silent_at_logon(preferences):
    return preferences.get('silent_at_logon', True) is True


def startup_mode(preferences):
    mode = preferences.get('last_mode', 'stable')
    return mode if mode in ('stable', 'quick', 'fast') else 'stable'


def task_name(root):
    identity = str(Path(root).resolve()).casefold() + '|' + os.environ.get('USERDOMAIN', '') + '\\' + os.environ.get('USERNAME', '')
    return 'WiFiGuard-Logon-' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]


SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$marker = 'WiFiGuard login startup v1 | ' + $p.root
# 枚举成功后再判断不存在，权限/服务故障不能伪装成关闭。
$existing = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $p.name
$existingSid = if ($existing) { $existing.Principal.UserId } else { '' }
if ($existingSid -and $existingSid -notlike 'S-1-*') {
    $account = [System.Security.Principal.NTAccount]::new($existingSid)
    $existingSid = $account.Translate([System.Security.Principal.SecurityIdentifier]).Value
}
if ($existing -and ($existing.Description -ne $marker -or $existingSid -ne $sid)) {
    throw '同名计划任务不属于当前程序或用户，未作修改。'
}
if ($p.action -eq 'enable') {
    if (-not (Test-Path -LiteralPath $p.exe -PathType Leaf)) { throw '找不到 WiFiGuard.exe，请先完成打包。' }
    $action = New-ScheduledTaskAction -Execute $p.exe -Argument '--autostart' -WorkingDirectory $p.root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $sid
    $trigger.Delay = 'PT15S'
    $principal = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $p.name -TaskPath '\' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description $marker -Force | Out-Null
} elseif ($p.action -eq 'disable' -and $existing) {
    Unregister-ScheduledTask -TaskName $p.name -TaskPath '\' -Confirm:$false
}
$task = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $p.name
$enabled = [bool]($task -and $task.Settings.Enabled -and @($task.Triggers | Where-Object Enabled).Count -gt 0)
if ($p.action -eq 'enable' -and -not $enabled) { throw '自启任务没有成功启用。' }
if ($p.action -eq 'disable' -and $task) { throw '自启任务没有成功移除。' }
@{ enabled=$enabled; exists=[bool]$task; name=$p.name } | ConvertTo-Json -Compress
'''


def task_command(root, action='status'):
    if action not in ('status', 'enable', 'disable'):
        raise ValueError('未知自启操作')
    root = Path(root).resolve()
    exe = Path(sys.executable).resolve() if getattr(sys, 'frozen', False) else root / 'WiFiGuard.exe'
    payload = dict(action=action, root=str(root), exe=str(exe), name=task_name(root))
    encoded = base64.b64encode(json.dumps(payload).encode('utf-8')).decode('ascii')
    prefix = "$p = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"+encoded+"')) | ConvertFrom-Json\n"
    script = prefix + SCRIPT
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    return [str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', base64.b64encode(script.encode('utf-16-le')).decode('ascii')]


def startup_task(root, enabled=None):
    action = 'status' if enabled is None else 'enable' if enabled else 'disable'
    result = subprocess.run(task_command(root, action), capture_output=True, encoding='utf-8', errors='replace',
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    if result.returncode:
        raise RuntimeError('无法读取或保存开机自启设置：' + (result.stderr or result.stdout).strip()[-1600:])
    try:
        state = json.loads(result.stdout.strip())
        if type(state.get('enabled')) is not bool:
            raise ValueError('缺少状态')
        return state['enabled']
    except (ValueError, AttributeError) as exc:
        raise RuntimeError('计划任务返回了无法识别的结果，请重新打开设置检查。') from exc
