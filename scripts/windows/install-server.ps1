<#
Sets this Windows laptop up as LifePilot's always-on server. Run in an elevated PowerShell:

    powershell -ExecutionPolicy Bypass -File scripts\windows\install-server.ps1

What it does (undo everything with uninstall-server.ps1):
  1. Creates .venv and installs LifePilot with server, voice calls and push.
  2. When plugged in: never sleep or hibernate, closing the lid does nothing, the screen
     still turns off after 10 minutes. Battery settings are not touched.
     The previous values are saved to data\power-before.json.
  3. Registers a "LifePilot Server" scheduled task that starts the server at boot, signed in
     or not, and restarts it if it stops.
  4. If Tailscale is installed and signed in, publishes the server to your tailnet with
     `tailscale serve` and prints the https address for the phone app.
Nothing is opened to the internet.
#>
param(
    [string]$Python = "",
    [switch]$SkipPower,
    [switch]$SkipTask,
    [switch]$SkipTailscale,
    [int]$Port = 8080
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin -and -not ($SkipPower -and $SkipTask)) {
    throw "Run this from an elevated PowerShell (Run as administrator), or pass -SkipPower -SkipTask."
}

# 1. Python environment -------------------------------------------------------------
$venvPy = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    if (-not $Python) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            foreach ($v in "3.12", "3.13", "3.11") { & py "-$v" -c "1" 2>$null; if ($LASTEXITCODE -eq 0) { $Python = "py -$v"; break } }
        }
        if (-not $Python) { $Python = "python" }
    }
    Write-Host "Creating .venv with $Python"
    Invoke-Expression "$Python -m venv .venv"
}
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -e ".[server,chat,google,browser,claude,apps,voice-agent,push]" --quiet
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created .env from .env.example" }
$envText = Get-Content ".env" -Raw
if ($envText -notmatch "(?m)^LIFEPILOT_API_TOKEN=\S+") {
    $token = & $venvPy -c "import secrets; print(secrets.token_urlsafe(32))"
    if ($envText -match "(?m)^LIFEPILOT_API_TOKEN=") {
        $envText = $envText -replace "(?m)^LIFEPILOT_API_TOKEN=.*$", "LIFEPILOT_API_TOKEN=$token"
        Set-Content ".env" $envText -NoNewline
    } else { Add-Content ".env" "`nLIFEPILOT_API_TOKEN=$token" }
    Write-Host "Generated LIFEPILOT_API_TOKEN in .env (open .env to copy it into the phone app)."
}

# 2. Power: stay awake on AC ---------------------------------------------------------
function Get-AcValue($sub, $setting) {
    # /qh also shows hidden settings (the lid action is hidden on some laptops)
    $out = powercfg /qh SCHEME_CURRENT $sub $setting | Select-String "Current AC Power Setting Index"
    if ($out) { return [Convert]::ToInt32(($out.Line -split ":")[-1].Trim(), 16) }
    return $null
}
if (-not $SkipPower) {
    New-Item -ItemType Directory -Force -Path "data" | Out-Null
    $before = Join-Path $repo "data\power-before.json"
    if (-not (Test-Path $before)) {
        @{
            standby   = Get-AcValue "SUB_SLEEP" "STANDBYIDLE"
            hibernate = Get-AcValue "SUB_SLEEP" "HIBERNATEIDLE"
            lid       = Get-AcValue "SUB_BUTTONS" "LIDACTION"
            monitor   = Get-AcValue "SUB_VIDEO" "VIDEOIDLE"
        } | ConvertTo-Json | Set-Content $before
    }
    powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_VIDEO VIDEOIDLE 600
    powercfg /setactive SCHEME_CURRENT
    Write-Host "Power (plugged in): never sleep, lid does nothing, screen off after 10 min."
}

# 3. Start at boot -------------------------------------------------------------------
if (-not $SkipTask) {
    $runner = Join-Path $PSScriptRoot "run-server.ps1"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runner`"" -WorkingDirectory $repo
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    if (Get-ScheduledTask -TaskName "LifePilot Server" -ErrorAction SilentlyContinue) {
        # already installed: ask the running server to exit so the new task starts cleanly
        Set-Content -Encoding ascii (Join-Path $repo "data\control") "stop"
        Start-Sleep -Seconds 5
        Stop-ScheduledTask -TaskName "LifePilot Server"
    }
    Register-ScheduledTask -TaskName "LifePilot Server" -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description "LifePilot always-on server (scripts\windows\run-server.ps1)" -Force | Out-Null
    Start-ScheduledTask -TaskName "LifePilot Server"
    Write-Host "Registered and started the 'LifePilot Server' task (runs at boot)."
}

# 4. Tailscale -----------------------------------------------------------------------
if (-not $SkipTailscale) {
    $ts = Get-Command tailscale -ErrorAction SilentlyContinue
    if (-not $ts) {
        Write-Host "Tailscale isn't installed. Install it from https://tailscale.com/download/windows, sign in, then run this script again with -SkipPower -SkipTask."
    } else {
        tailscale serve --bg $Port | Out-Null
        $status = tailscale status --json | ConvertFrom-Json
        $name = $status.Self.DNSName.TrimEnd(".")
        if ($name) { Write-Host "Phone app server address: https://$name" }
        else { Write-Host "Tailscale isn't signed in yet. Sign in, then run: tailscale serve --bg $Port" }
    }
}

Start-Sleep -Seconds 8
try {
    $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5
    Write-Host "Server is up: version $($h.version)"
} catch { Write-Host "Server not answering yet; see data\logs\server.log" }
