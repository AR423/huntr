# Creates (once) the Windows task "huntr scan": a hidden job scan at 8 AM and 8 PM.
# If the PC is off or asleep at that time, it runs as soon as it is back on.
# Remove it with:  Unregister-ScheduledTask -TaskName "huntr scan" -Confirm:$false
$name = "huntr scan"
$script = Join-Path $PSScriptRoot "scheduled_scan.py"
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions[0].Arguments -like "*$script*")) { exit 0 }

$pyw = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source
$arg = "-3 `"$script`""
if (-not $pyw) {
  $pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
  $arg = "`"$script`""
}
if (-not $pyw) { Write-Host "Could not find pyw.exe or pythonw.exe, so the twice-daily scan was not scheduled."; exit 1 }

$action = New-ScheduledTaskAction -Execute $pyw -Argument $arg -WorkingDirectory $PSScriptRoot
$triggers = @((New-ScheduledTaskTrigger -Daily -At 8am), (New-ScheduledTaskTrigger -Daily -At 8pm))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings `
  -Description "huntr: scan for new cyber job postings (scheduled_scan.py)" -Force | Out-Null
Write-Host "Scheduled huntr scans at 8 AM and 8 PM (task '$name')."
