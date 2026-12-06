# Start the app hidden in the desktop session, or detached via WMI for the SSH fallback.
param([switch]$Detached)

$ErrorActionPreference = 'Stop'
$root = 'D:\code\behind-the-image'
$appBat = "$root\run\app.bat"
$pidFile = "$root\run\app.pid"
$busyExit = 0
if ($Detached) { $busyExit = 2 }

New-Item -ItemType Directory -Force "$root\run", "$root\logs" | Out-Null
# One exclusive handle across desktop and SSH sessions, held until the app PID is recorded.
# Windows releases the handle when the launcher exits, including after an interruption.
try {
  $startLock = [IO.File]::Open("$root\run\app.start.lock", [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch [IO.IOException] {
  if (($_.Exception.GetBaseException().HResult -band 0xffff) -ne 32) { throw }
  'APP START IN PROGRESS'
  exit $busyExit
}

try {
  $listener = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
    Where-Object { $_.Port -eq 8560 } | Select-Object -First 1
  if ($listener) {
    'PORT 8560 BUSY; not starting'
    exit $busyExit
  }

  $savedAppPid = 0
  $savedPidText = Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue
  $cmdFilter = "Name = 'cmd.exe'"
  $appCommand = '\s/c\s+"?' + [regex]::Escape($appBat) + '"?\s*$'
  $runningApp = $null
  if ([int]::TryParse($savedPidText, [ref]$savedAppPid) -and $savedAppPid -gt 0) {
    $runningApp = Get-CimInstance Win32_Process -Filter "$cmdFilter AND ProcessId = $savedAppPid" |
      Where-Object { $_.CommandLine -match $appCommand }
  }
  if (-not $runningApp) {
    # Also find a launch that was interrupted before recording its PID.
    $runningApp = Get-CimInstance Win32_Process -Filter $cmdFilter |
      Where-Object { $_.CommandLine -match $appCommand } | Select-Object -First 1
  }
  if ($runningApp) {
    "APP ALREADY RUNNING (pid $($runningApp.ProcessId)); not starting"
    exit $busyExit
  }

  Copy-Item "$root\tools\deploy\app.bat" $appBat -Force
  if ($Detached) {
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
      CommandLine = "cmd.exe /c $appBat"
      CurrentDirectory = $root
    }
    if ($result.ReturnValue -ne 0) { "LAUNCH FAILED $($result.ReturnValue)"; exit 4 }
    $appProcessId = $result.ProcessId
  } else {
    $process = Start-Process -FilePath cmd.exe -ArgumentList "/c $appBat" -WorkingDirectory $root -WindowStyle Hidden -PassThru
    $appProcessId = $process.Id
  }
  Set-Content -LiteralPath $pidFile -Value $appProcessId
  $appProcessId
} finally {
  $startLock.Dispose()
}
exit 0
