# Runs the LifePilot server and restarts it if it stops. Started at boot by the
# "LifePilot Server" scheduled task (see install-server.ps1). Logs go to data\logs.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual env at $python. Run install-server.ps1 first." }
$logs = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$log = Join-Path $logs "server.log"
$env:PYTHONUTF8 = "1"

while ($true) {
    # keep the log under ~5 MB
    if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -Force $log "$log.1" }
    Add-Content -Encoding ascii $log "$(Get-Date -Format s) starting LifePilot"
    # cmd's redirection keeps Python's UTF-8 output as is (PowerShell 5's *>> would write UTF-16)
    cmd /c "`"$python`" -m lifepilot serve >> `"$log`" 2>&1"
    Add-Content -Encoding ascii $log "$(Get-Date -Format s) server exited with code $LASTEXITCODE; restarting in 10 s"
    Start-Sleep -Seconds 10
}
