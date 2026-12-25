# Stops the LifePilot server until the next boot (or Start-ScheduledTask "LifePilot Server").
# No administrator rights needed.
param([int]$TimeoutSeconds = 30)
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Content -Encoding ascii (Join-Path $repo "data\control") "stop"
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    $t = Get-ScheduledTask -TaskName "LifePilot Server" -ErrorAction SilentlyContinue
    if (-not $t -or $t.State -ne "Running") { Write-Host "Stopped."; exit 0 }
    Start-Sleep -Seconds 2
}
Write-Host "Still running after $TimeoutSeconds s; see data\logs\server.log"
exit 1
