# Your Windows laptop as LifePilot's server

LifePilot can run on the laptop you already have, so there's no cloud server to pay for.
The phone reaches it privately through Tailscale. While the laptop is asleep or away, the phone
still brings your reminders and calls for the next two days by itself.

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
   the `https://…ts.net` address to enter in the phone app.
3. In Tailscale's settings, turn on **Run unattended**, so the link works before you sign in to Windows.
4. Turn on your laptop maker's battery charge limit (Lenovo Vantage *Conservation mode*,
   MyASUS *Battery health charging*, Dell Power Manager, HP *Adaptive battery optimizer*).
   Staying at 100% on the charger wears the battery fastest.
5. Turn on BitLocker or Device Encryption (Settings → Privacy & security → Device encryption).

## Who gets in

Every request needs `LIFEPILOT_API_TOKEN`, a long random string in `.env`. You rarely have to type it, because LifePilot
hands it to the devices that are plainly yours:

* a browser on the laptop itself, opened at `http://localhost:8080`;
* a device signed in to **your own Tailscale account**. Tailscale tells the server who is asking, and strips any claim a
  visitor adds.

Someone you share the laptop with on Tailscale has another account, and still needs the token. So does any device once
you set `LIFEPILOT_TRUST_MY_DEVICES=false`. For those, `scripts\windows\pair-phone.ps1` shows a QR code that opens
LifePilot with the token filled in. Show it only to your own phone.

The `data` folder holds your days, your money and your sign-ins, and `.env` your keys. At every start LifePilot sees to
it that other Windows accounts on the laptop can't open them. Administrators still can.

## Is everything working?

Ask LifePilot just that, by voice or in the chat, or run:

```powershell
.venv\Scripts\python -m lifepilot checkup
```

It tries everything it depends on: Google's voice, the AI model, the web search, the weather, your phone, your apps, and
the room on the laptop's disk. Whatever doesn't work comes with what helps. `update-server.ps1` ends with the same check.

## A copy every night

LifePilot copies all it knows to `data\backups` every night, or as soon as the laptop is awake again, and keeps the last
seven copies. They help when the file breaks. They don't when the disk does, so put one somewhere else now and then.

To go back to one:

1. Run `scripts\windows\stop-server.ps1`.
2. In `data`, delete `lifepilot.db-wal` and `lifepilot.db-shm` if they're there. Replace `lifepilot.db` with the copy, under
   the name `lifepilot.db`.
3. Run `scripts\windows\restart-server.ps1`.

## Check that it stays up

```powershell
.venv\Scripts\python -m lifepilot uptime 7
```

The command shows how much of the last 7 days the server was up, how much of that was on
mains power, and every gap with its times. The v0.5 gate is 95% of plugged-in time over 7 days.
`/v1/uptime` has the same numbers.

## Logs, restart, undo

* Logs: `data\logs\server.log`.
* To update: `scripts\windows\update-server.ps1` gets the latest version, installs what's new and restarts the server
  (no administrator rights needed). `restart-server.ps1` only restarts it, and `stop-server.ps1` stops it until the next
  boot.
* Undo: `scripts\windows\uninstall-server.ps1` (as administrator). It removes the task,
  stops serving on Tailscale and restores your previous power settings. Your data stays.

## What happens when the laptop isn't available

| Situation | What happens |
| --- | --- |
| Lid closed on battery, or carried in a bag | Windows sleeps, and so does LifePilot. Reminders and calls for the next two days still come: the phone keeps them itself. Talking and the chat need the laptop. |
| Power cut | The laptop keeps running on battery, but the Wi-Fi router goes down. A small router UPS fixes this. |
| Windows Update restart | The task starts the server again at boot. |
