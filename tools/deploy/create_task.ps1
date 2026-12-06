# Run on the server as ADMIN after the owner's approval. The task starts the app in this user's desktop session.
#   powershell -NoProfile -ExecutionPolicy Bypass -File D:\code\behind-the-image\tools\deploy\create_task.ps1
# Add -OnDemandOnly to restore the manual-only task, or -WhatIf to preview the registration.
[CmdletBinding(SupportsShouldProcess)]
param([switch]$OnDemandOnly)

$ErrorActionPreference = 'Stop'
$home_ = 'D:\code\behind-the-image'
# Resolve the account with its machine name in both SSH and desktop sessions.
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$description = 'Starts the behind-the-image app on 127.0.0.1:8560 in the desktop session; no trigger, run on demand only.'
$schedule = 'on demand only'
if (-not $OnDemandOnly) {
  $description = 'Starts the behind-the-image app on 127.0.0.1:8560 in the desktop session 30 seconds after logon or on demand.'
  $schedule = 'at logon + 30 seconds, and on demand'
}
if (-not $PSCmdlet.ShouldProcess('bti-editor', "Register for $user ($schedule; interactive, limited, ignore new instances)")) { return }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
  -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File $home_\tools\deploy\task_app.ps1"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$task = @{
  TaskName = 'bti-editor'
  Action = $action
  Principal = $principal
  Settings = $settings
  Description = $description
}
if (-not $OnDemandOnly) {
  $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
  $trigger.Delay = 'PT30S'
  $task.Trigger = $trigger
}
Register-ScheduledTask @task -Force | Out-Null
schtasks /query /tn bti-editor /fo list
