<#
Undoes install-server.ps1: removes the startup task, stops serving on Tailscale and restores
the plugged-in power settings saved in data\power-before.json. Your data and .env stay.
Run in an elevated PowerShell.
#>
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

if (Get-ScheduledTask -TaskName "LifePilot Server" -ErrorAction SilentlyContinue) {
    # ask the server to exit cleanly first; stopping the task alone leaves Python running
    Set-Content -Encoding ascii (Join-Path $repo "data\control") "stop"
    Start-Sleep -Seconds 5
    Stop-ScheduledTask -TaskName "LifePilot Server"
    Unregister-ScheduledTask -TaskName "LifePilot Server" -Confirm:$false
    Write-Host "Removed the 'LifePilot Server' task."
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*lifepilot serve*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Stopped server process $($_.ProcessId)" }

if (Get-Command tailscale -ErrorAction SilentlyContinue) { tailscale serve reset | Out-Null; Write-Host "Stopped tailscale serve." }

$before = Join-Path $repo "data\power-before.json"
if (Test-Path $before) {
    $p = Get-Content $before | ConvertFrom-Json
    if ($null -ne $p.standby)   { powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP STANDBYIDLE $p.standby }
    if ($null -ne $p.hibernate) { powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE $p.hibernate }
    if ($null -ne $p.lid)       { powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION $p.lid }
    if ($null -ne $p.monitor)   { powercfg /setacvalueindex SCHEME_CURRENT SUB_VIDEO VIDEOIDLE $p.monitor }
    powercfg /setactive SCHEME_CURRENT
    Remove-Item $before
    Write-Host "Restored the previous plugged-in power settings."
}
