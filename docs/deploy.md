# Run LifePilot on an always-on server

On a server, LifePilot keeps working when your laptop is off. Your phone, browser and Telegram talk to it over HTTPS.

What you need:

* Any always-on Linux machine with about 1 GB of RAM: a free-tier cloud VM, a small VPS,
  or a Raspberry Pi at home. The server is light; the heavy lifting (speech, models) happens
  in cloud APIs or is optional.
* Docker with the compose plugin.
* A Tailscale account (free for personal use) so your phone can reach the server privately.

## 1. Get the code and settings onto the server

```bash
git clone https://github.com/Shash-176/lifepilot.git
cd lifepilot
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # copy the output
nano .env
```

In `.env`, set at least:

* `LIFEPILOT_API_TOKEN` to the random string you just printed. Every client must send it.
* `TELEGRAM_BOT_TOKEN` and `TELEGRAM_USER_ID` if you want the Telegram door on the server.
  Stop the bot on your PC first: one bot token can only be polled by one process.
* `LIFEPILOT_TZ` if you aren't in India.

LifePilot speaks up by itself when a deadline gets tight, at most `INTERRUPTION_BUDGET` times a day. If you'd rather see
first what it would say, set `SHADOW_MODE=true`: its suggestions are then only written down, and you grade them.

## 2. Start it

```bash
docker compose up -d --build
docker compose logs -f          # Ctrl+C to stop watching
curl -s localhost:8080/health   # {"ok": true, ...}
```

The ledger lives in the `lifepilot-data` Docker volume, so rebuilding or upgrading the
container keeps your data. `restart: unless-stopped` brings it back after a reboot.

## 3. Reach it from your phone, privately

The compose file only listens on `127.0.0.1`, so nothing is exposed to the internet.
Install Tailscale on the server and on your phone, sign both into the same account, then on
the server:

```bash
sudo tailscale serve --bg 8080
```

Tailscale prints an `https://<server>.<tailnet>.ts.net` address that works from your phone,
with a real certificate. A Cloudflare Tunnel is an alternative if you prefer it.
Avoid opening port 8080 on the firewall.

## 4. Try the API

```bash
TOKEN=...   # your LIFEPILOT_API_TOKEN
URL=http://localhost:8080
curl -s -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"text":"submit DBMS assignment by 5pm, paid 240 at Sharma Kirana"}' $URL/v1/capture
curl -s -H "Authorization: Bearer $TOKEN" $URL/v1/now
curl -s -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"args":{"minutes":20},"utterance":"give me 20 more minutes"}' $URL/v1/commands/extend_timebox
```

`$URL/openapi.json` describes every request, for tools that read OpenAPI. The most useful ones are in
[how-it-works.md](how-it-works.md#the-api).

## 5. Talking

1. Get a Gemini API key at <https://aistudio.google.com/apikey> and set `GOOGLE_API_KEY` in `.env`.
   The free tier is enough to try it; paid use is about ₹6 for a three-minute call.
   Set `LIFEPILOT_USER_NAME` to what you'd like to be called.
2. Restart: `docker compose up -d --build`.
3. Open `https://<server>.<tailnet>.ts.net` in any browser on your tailnet, give it your token once, tap the ring and
   speak.
4. Install the Android app and, for real rings, set up Firebase: see [android.md](android.md).
   Mount the service-account JSON into the container (the commented line in
   `docker-compose.yml`) and set `FCM_SERVICE_ACCOUNT=/secrets/firebase.json`.

Call audio is WebRTC over UDP. The compose file uses host networking so the phone can reach the
server's Tailscale address directly; the API itself still listens on `127.0.0.1` only. If you
don't use Tailscale you will need a TURN server in `ICE_SERVERS`.

## 6. Back up

LifePilot copies its ledger to `/data/backups` every night and keeps the last seven copies. Take them off the server now and
then:

```bash
docker compose cp lifepilot:/data/backups ./backups
```

For a copy right now, also while the server runs:

```bash
docker compose exec lifepilot python -m lifepilot backup /data/backups/before-the-update.db
```

To go back to one:

```bash
docker compose stop
docker compose run --rm lifepilot sh -c 'cd /data && rm -f lifepilot.db-wal lifepilot.db-shm && cp backups/lifepilot-2026-12-24.db lifepilot.db'
docker compose up -d
```

## 7. Is everything working?

```bash
docker compose exec lifepilot python -m lifepilot checkup
```

It tries everything it depends on, from Google's voice to your phone and your apps, and says what helps with whatever
doesn't work. You can also just ask it.

## Upgrading

```bash
git pull
docker compose up -d --build
```

If a new version changes the views, they are rebuilt from the ledger on start. Nothing in
the ledger is ever rewritten.

## Without Docker

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[server,chat,google,browser,claude,apps,voice-agent,push]"
python -m lifepilot serve        # listens on 127.0.0.1:8080 by default
```
