# Register a daily Windows scheduled task that wakes the PC and runs guide sync.

param(
	[string]$Time = "11:00",
	[switch]$Hibernate,
	[string]$TaskName = "PoB-GuideSync"
)

$ErrorActionPreference = "Stop"
$runSync = Join-Path $PSScriptRoot "run_sync.ps1"
if (-not (Test-Path $runSync)) {
	throw "Missing $runSync"
}

$hour, $minute = $Time.Split(":")
$at = Get-Date -Hour ([int]$hour) -Minute ([int]$minute) -Second 0
$arg = "-NoProfile -ExecutionPolicy Bypass -File `"$runSync`""
if ($Hibernate) {
	$arg += " -Hibernate"
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $at
$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
$task = Get-ScheduledTask -TaskName $TaskName
$task.Settings.WakeToRun = $true
Set-ScheduledTask -InputObject $task | Out-Null

Write-Host "Scheduled task '$TaskName' at $Time (WakeToRun, runs whether the user is logged on or not)."
