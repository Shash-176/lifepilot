# Your Windows laptop as LifePilot's server

LifePilot can run on the laptop you already have, so there's no cloud server to pay for.
The phone reaches it privately through Tailscale. While the laptop is off or away, the phone
covers the gap with backup alarms.

## Set up (about 15 minutes)

1. Install [Python 3.12](https://www.python.org/downloads/windows/) and
   [Tailscale](https://tailscale.com/download/windows). Sign in to Tailscale, and install it
   on your phone with the same account.
2. Open PowerShell **as administrator** in the LifePilot folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\install-server.ps1
   ```

   The script installs LifePilot, keeps the laptop awake while plugged in (the lid can stay
   closed), starts the server at boot and publishes it on your tailnet. At the end it prints
   the `https://…ts.net` address to enter in the phone app. The app also asks for the
   API token, which is `LIFEPILOT_API_TOKEN` in `.env`.
3. In Tailscale's settings, turn on **Run unattended**, so the link works before you sign in to Windows.
4. Turn on your laptop maker's battery charge limit (Lenovo Vantage *Conservation mode*,
   MyASUS *Battery health charging*, Dell Power Manager, HP *Adaptive battery optimizer*).
   Staying at 100% on the charger wears the battery fastest.
5. Turn on BitLocker or Device Encryption (Settings → Privacy & security → Device encryption).

## Check that it stays up

```powershell
.venv\Scripts\python -m lifepilot uptime 7
```

The command shows how much of the last 7 days the server was up, how much of that was on
mains power, and every gap with its times. The v0.5 gate is 95% of plugged-in time over 7 days.
The phone app and `/v1/uptime` show the same numbers.

## Logs, restart, undo

* Logs: `data\logs\server.log`.
* After `git pull`, load the new code with `scripts\windows\restart-server.ps1` (no administrator
  rights needed). `scripts\windows\stop-server.ps1` stops it until the next boot.
* Undo: `scripts\windows\uninstall-server.ps1` (as administrator). It removes the task,
  stops serving on Tailscale and restores your previous power settings. Your data stays.

## What happens when the laptop isn't available

| Situation | What happens |
| --- | --- |
| Lid closed on battery, or carried in a bag | Windows sleeps, and so does LifePilot. Backup alarms on the phone still ring. |
| Power cut | The laptop keeps running on battery, but the Wi-Fi router goes down. A small router UPS fixes this. |
| Windows Update restart | The task starts the server again at boot. |
