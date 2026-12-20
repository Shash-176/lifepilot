# Runs the LifePilot server and starts it again if it exits. Started at boot by the
# "LifePilot Server" scheduled task (see install-server.ps1). Logs go to data\logs.
# restart-server.ps1 and stop-server.ps1 ask the server to exit through data\control,
# which works without administrator rights.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual env at $python. Run install-server.ps1 first." }
$data = Join-Path $repo "data"
$logs = Join-Path $data "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$log = Join-Path $logs "server.log"
$stopped = Join-Path $data "stopped"
$env:PYTHONUTF8 = "1"

# An older run may have written UTF-16 text; set that file aside so the log stays readable.
if (Test-Path $log) {
    $head = [System.IO.File]::ReadAllBytes($log) | Select-Object -First 64
    if ($head -contains 0) { Move-Item -Force $log "$log.old" }
}
Remove-Item -Force $stopped -ErrorAction SilentlyContinue

while ($true) {
    if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -Force $log "$log.1" }
    Add-Content -Encoding ascii $log "$(Get-Date -Format s) starting LifePilot"
    # cmd's redirection keeps Python's UTF-8 output as is (PowerShell 5's *>> would write UTF-16)
    cmd /c "`"$python`" -m lifepilot serve >> `"$log`" 2>&1"
    $code = $LASTEXITCODE
    if (Test-Path $stopped) {
        Add-Content -Encoding ascii $log "$(Get-Date -Format s) stopped on request"
        break
    }
    Add-Content -Encoding ascii $log "$(Get-Date -Format s) server exited with code $code; starting again in 5 s"
    Start-Sleep -Seconds 5
}
