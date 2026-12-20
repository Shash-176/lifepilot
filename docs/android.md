# The LifePilot Android app

The app is how LifePilot reaches you: it rings like a phone call when something needs you,
and you answer and just talk. You can also tap **Talk to LifePilot** to call it yourself.
It is a thin client. Everything it knows comes from your own LifePilot server.

Licensed Apache-2.0 (see `android/LICENSE`).

## What you need

* A running LifePilot server with `GOOGLE_API_KEY` set (see [deploy.md](deploy.md)).
* The phone and the server on the same Tailscale network (or the same home Wi-Fi for testing).
* Android 10 or newer.

## Build and install

With Android Studio: open the `android/` folder, wait for Gradle to sync, plug in your phone
with USB debugging on, and press Run.

From a terminal (JDK 17 or newer and the Android SDK installed):

```bash
cd android
./gradlew assembleDebug          # Windows: gradlew.bat assembleDebug
adb install app/build/outputs/apk/debug/app-debug.apk
```

## First run

1. Allow the microphone and notifications when asked.
2. Enter the server address, for example `https://lifepilot.<tailnet>.ts.net`, and your
   `LIFEPILOT_API_TOKEN`, then **Save and connect**. The token stays on the phone.
   Plain `http://` is accepted only for home-network and Tailscale addresses.
3. Under *So calls always get through*: allow full-screen calls, allow exact backup alarms,
   and set battery use to **Unrestricted**. Phones from Xiaomi, Oppo, Vivo, Realme and Samsung
   also have their own "auto-start" or "sleeping apps" lists; keep LifePilot out of them.
4. Tap **Talk to LifePilot** and say something like "what should I do now?".
5. **Open chat, memory and routines** shows the same conversation as the chat page on your laptop,
   with your memories, routines and saved outputs. Its Call button and its ring banner open the call screen.
6. Optional: under *Money from bank alerts*, tap **Read bank payment alerts** so spending counts without
   typing it.

## Letting the server ring the phone (Firebase)

Without Firebase the app still works, but LifePilot can only ring when you open the app
(it checks for a waiting call each time) and through backup alarms. To get real rings:

1. Create a free project at <https://console.firebase.google.com>, add an Android app with
   package name `org.lifepilot.app`, download `google-services.json` and put it in `android/app/`.
   It is git-ignored. Rebuild the app.
2. In the Firebase console, *Project settings → Service accounts → Generate new private key*.
   Put that JSON on the server, outside the repository, and set `FCM_SERVICE_ACCOUNT` to its path.
   Restart the server and reopen the app: it should say "LifePilot can ring this phone."

Firebase Cloud Messaging is free. The push carries only a call id and a short reason; the
conversation itself goes straight between your phone and your server.

## How a call works

1. Something needs you (a follow-up you agreed to, or the chief deciding it's worth a call).
   The server records `call.offered` and sends a high-priority push.
2. The phone shows a CallStyle notification, full screen when locked, and rings for up to 60 seconds.
3. **Answer** opens the call screen, which starts a foreground service holding the microphone and
   registers the call with Android (Core-Telecom), so Bluetooth headsets and other calls behave.
4. The app sends a WebRTC offer to `/v1/calls/{id}/webrtc`; the server's voice concierge
   (Pipecat + Gemini Live) joins, opens with why it called, and can change your plan through
   the same commands as everything else. Each change is recorded with what you said.
5. After the call you are asked whether it was worth it. That rating is the main alpha metric.

## Backup alarms

Each time the app connects it fetches your agreed follow-ups for the next two days and sets a
local alarm two minutes after each. When an alarm fires, the app asks the server first; if the
server is reachable it stays quiet (the server rings you itself), and if not it shows a
reminder with what you agreed. Alarms are set again after the phone restarts.

## Permissions, and why

| Permission | Why |
| --- | --- |
| Microphone, foreground service (microphone, phone call), manage own calls | Talking on a call |
| Notifications, full-screen intent | Ringing like a call, including over the lock screen |
| Exact alarms, run at startup | Backup alarms for times you agreed |
| Internet | Reaching your server |
| Bluetooth connect | Using a headset on calls |
| SMS (receive, read), only if you turn on bank alerts | Payment alerts from your bank, for the money page |

Bank alerts are off until you turn them on. Then only messages that look like a payment alert leave the
phone; one-time codes and personal texts never do. See [money.md](money.md#bank-alerts-from-your-phone).
