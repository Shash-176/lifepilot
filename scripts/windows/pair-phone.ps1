# Shows a QR code that opens LifePilot's chat on your phone with the server token filled in.
# Scan it with the phone's camera while Tailscale is on. The page is deleted when you press Enter.
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repo
& (Join-Path $repo ".venv\Scripts\python.exe") -m lifepilot pair @args
