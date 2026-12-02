# Starts Claude Project Bridge every time you sign in to Windows, with no window,
# and restarts it if it stops. Run once from the repository folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install-windows-task.ps1
# To remove it:  Unregister-ScheduledTask -TaskName "Claude Project Bridge" -Confirm:$false

param(
    [string]$TaskName = "Claude Project Bridge",
    [string]$Config = ""
)

$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $repo "project_bridge.py"
$python = (Get-Command python -ErrorAction Stop).Source
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }

$arguments = "`"$script`""
if ($Config) { $arguments += " --config `"$Config`"" }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Claude Project Bridge MCP server" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Task '$TaskName' installed and started."
