# setup_cm_history_task.ps1 - register the Hermes Interpolated history lane
# (deploy\cm_history_worker.py --forever) as a Windows Scheduled Task on Hermes.
#
# The lane is ALWAYS ON (v4.281): once a minute it looks at the tickers members study
# (the option baskets and every watchlist) and computes, for every converted session of
# the last ~400 days that a ticker's file lacks, the Interpolated surface's every cell -
# one Parquet file per ticker under <option history root>\cm. A hover on the Interpolated
# surface then reads the stored history at once, and the tiles colour against their own
# past. It reads only the day files the screener collector converted (TST-Options-Screener,
# unchanged) and the stock closes in screener.db - NO Massive call, no API key, no IBKR.
# It writes its status to state\cm_history.json (the Hermes tray and Settings -> Data
# Ingest -> Interpolated history read it).
#
# Triggers: at startup (1 min delay) and every 15 min from the moment this script runs -
# the 15-min one only revives a lane that died (MultipleInstances IgnoreNew makes it a
# no-op while it runs), so a dead lane is back within 15 min. Restart on failure 3 times,
# 5 min apart. No execution time limit.
#
# Run ONCE on Hermes, from an elevated PowerShell (after pip install -r app\requirements.txt):
#   cd C:\trading-skills\TradeHunter\dashboard_tst
#   powershell -ExecutionPolicy Bypass -File deploy\setup_cm_history_task.ps1 -StartNow
#
# Re-run with -StartNow after a git pull that changes the lane (app\services\cm_history_worker.py,
# app\services\vol_cm_store.py, app\services\vol_cm*.py, app\services\vol_surface.py,
# deploy\cm_history_worker.py): it stops the running copy (and any orphaned python child)
# and starts the new code. Re-running also replaces an older registration of the same task.
# The log is logs\cm_history_worker.log, written by the lane itself (--log-file):
# rotated at 5 MB, 5 old files kept (cm_history_worker.log.1 ... .5).
# PS 5.1 compatible, ASCII only.

[CmdletBinding()]
param(
    [string] $TaskName = "TST-CM-History",
    [string] $User     = "Administrator",
    [switch] $StartNow
)

$ErrorActionPreference = "Stop"

$DeployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DashRoot  = Split-Path -Parent $DeployDir
$Python = Join-Path $DashRoot ".venv\Scripts\python.exe"
$Script = Join-Path $DeployDir "cm_history_worker.py"
$LogDir = Join-Path $DashRoot "logs"

if (-not (Test-Path $Python)) {
    Write-Error "venv python not found at $Python. Run deploy\run_app.ps1 first to build the venv."
}
if (-not (Test-Path $Script)) {
    Write-Error "lane script not found at $Script"
}
if (-not (Test-Path $LogDir)) { $null = New-Item -ItemType Directory -Path $LogDir }
$LogFile = Join-Path $LogDir "cm_history_worker.log"

# python runs directly (no cmd.exe wrapper, no shell redirect): the lane writes and
# rotates its own log file.
$WorkerArgs = "`"$Script`" --forever --log-file `"$LogFile`""
$action = New-ScheduledTaskAction -Execute $Python -Argument $WorkerArgs -WorkingDirectory $DashRoot

$atStartup = New-ScheduledTaskTrigger -AtStartup
$atStartup.Delay = "PT1M"          # let the network and the databases come up first
# Every 15 min, for good (9999 days: [TimeSpan]::MaxValue is refused on Server 2016+).
# A run BY HAND must Disable the task first - this trigger restarts it otherwise (the
# lane's lock, state\cm_history_worker.lock, then makes the second copy wait or exit).
$revive = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 9999)

$principal = New-ScheduledTaskPrincipal -UserId $User -LogonType S4U -RunLevel Highest
# ExecutionTimeLimit zero = no limit: the lane runs until the box stops.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) `
    -MultipleInstances IgnoreNew

$null = Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atStartup, $revive) `
    -Principal $principal -Settings $settings -Force

$verify = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -eq $verify) { Write-Error "Task '$TaskName' did not register."; exit 1 }
Write-Host "Task registered: $TaskName at startup + every 15 min if it died  (State: $($verify.State))" -ForegroundColor Green

if ($StartNow) {
    # Stop a running copy first: IgnoreNew would otherwise keep the old code running.
    # Ending the task can leave the python child running - kill any interpolated history
    # lane process too (the options collectors and the calculator lane are left alone).
    # schtasks writes to stderr when nothing is running; under "Stop" PS 5.1 would turn
    # that into a terminating error, so relax the preference for this one call.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & schtasks.exe /End /TN $TaskName 2>&1 | Out-Null } catch { }
    $ErrorActionPreference = $prevEap
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match 'cm_history_worker\.py' }
    foreach ($p in $procs) {
        Write-Host "Stopping running interpolated history lane PID $($p.ProcessId)"
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep 3
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep 2
    $state = (Get-ScheduledTask -TaskName $TaskName).State
    Write-Host "Started: $TaskName (State: $state)" -ForegroundColor Green
}

Write-Host "Log:     $LogFile  (rotated at 5 MB: .1 ... .5 are the older ones)"
Write-Host "Status:  Get-Content `"$DashRoot\state\cm_history.json`""
Write-Host "Tail:    Get-Content `"$LogFile`" -Tail 40 -Wait"
Write-Host "Run now: Start-ScheduledTask -TaskName $TaskName"
Write-Host "By hand: Disable-ScheduledTask -TaskName $TaskName; schtasks /End /TN $TaskName first (the 15-min trigger restarts it otherwise)"
Write-Host "         .\.venv\Scripts\python.exe deploy\cm_history_worker.py --once --symbols AAPL,NVDA -v"
Write-Host "         then Enable-ScheduledTask -TaskName $TaskName; Start-ScheduledTask -TaskName $TaskName"
Write-Host "Tray:    a pull that changed dashboard_intraday\tray_status.py needs the IntradayBot-Tray task restarted in the RDP session (DEPLOY.md section I)" -ForegroundColor Yellow
Write-Host "Remove:  Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
