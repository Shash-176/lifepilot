# Restarts the LifePilot server so it loads new code (after git pull). No administrator rights needed:
# it asks the running server to exit, and the startup task's runner starts it again.
param([int]$Port = 8080, [int]$TimeoutSeconds = 60)
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$control = Join-Path $repo "data\control"
$task = Get-ScheduledTask -TaskName "LifePilot Server" -ErrorAction SilentlyContinue
if (-not $task) { throw "The 'LifePilot Server' task isn't installed. Run install-server.ps1 first." }
if ($task.State -ne "Running") {
    Start-ScheduledTask -TaskName "LifePilot Server"
    Write-Host "The task wasn't running; started it."
} else {
    Set-Content -Encoding ascii $control "restart"
    Write-Host "Asked the server to restart."
    Start-Sleep -Seconds 4
}
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    try {
        $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3
        Write-Host "Server is up: version $($h.version)"
        exit 0
    } catch { Start-Sleep -Seconds 2 }
}
Write-Host "No answer after $TimeoutSeconds s; see data\logs\server.log"
exit 1
