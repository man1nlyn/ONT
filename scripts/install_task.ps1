[CmdletBinding()]
param(
    [string]$TaskName = "ONT Wi-Fi DHCP Bot",
    [string]$PythonwPath = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $PythonwPath) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $PythonwPath = $cmd.Source
    } else {
        $py = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($py) {
            $candidate = Join-Path (Split-Path $py.Source) "pythonw.exe"
            if (Test-Path $candidate) { $PythonwPath = $candidate }
        }
    }
}

if (-not $PythonwPath -or -not (Test-Path $PythonwPath)) {
    throw "pythonw.exe was not found. Pass -PythonwPath 'C:\path\to\pythonw.exe'."
}

$envFile = Join-Path $repoRoot ".env"
if (-not (Test-Path $envFile)) {
    Write-Warning ".env was not found in $repoRoot. Copy .env.example to .env and configure it before starting the bot."
}

$action = New-ScheduledTaskAction -Execute $PythonwPath -Argument "-m ontbot run" -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -DontStopOnIdleEnd `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Notifies when a new Wi-Fi client obtains a DHCP lease from the Huawei ONT." `
    -Force | Out-Null

Write-Host "Registered scheduled task '$TaskName' (runs at logon as $env:USERDOMAIN\$env:USERNAME)."
Write-Host "Start now:  Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Check:      Get-ScheduledTask -TaskName '$TaskName' | Get-ScheduledTaskInfo"
Write-Host "Remove:     & '$PSScriptRoot\uninstall_task.ps1'"
