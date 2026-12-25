# Gets the latest LifePilot code, installs any new packages, and restarts the server.
# No administrator rights needed. Run from anywhere:
#     powershell -ExecutionPolicy Bypass -File F:\lifepilot\scripts\windows\update-server.ps1
param([int]$Port = 8080)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo
$venvPy = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { throw "No .venv yet. Run install-server.ps1 first." }

$before = git rev-parse HEAD
git pull --ff-only
if ($LASTEXITCODE -ne 0) { throw "git pull failed; see the message above" }
$after = git rev-parse HEAD
if ($before -eq $after) { Write-Host "Already on the latest code." } else { git log --oneline "$before..$after" }

& $venvPy -m pip install -e ".[server,chat,google,browser,claude,apps,voice-agent,push]" --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
& (Join-Path $PSScriptRoot "restart-server.ps1") -Port $Port
& $venvPy -m lifepilot checkup
