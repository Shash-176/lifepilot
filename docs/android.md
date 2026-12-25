# The LifePilot Android app

The app is LifePilot on your phone. Open it, tap the ring and talk. It opens apps, calls people, writes messages and
sets alarms for you, and it rings like a phone call when something needs you. It is a thin client: everything it knows
comes from your own LifePilot server. What you can say is in [talking.md](talking.md).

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
adb install app/build/outputs/apk/debug/app-arm64-v8a-debug.apk
```

`app-x86_64-debug.apk` is the same app for an emulator on a PC. You don't need a cable to install it: send the APK file
to the phone, open it there, and allow installing from that app when Android asks. A newer APK installs over the old one
and keeps your settings, as long as both were built on the same computer.

## First run

1. Turn Tailscale on, open the app and enter your laptop's address, for example `https://my-pc.<tailnet>.ts.net`. If the
   phone and the laptop use the same Tailscale account, that's all. Otherwise the app asks for your
   `LIFEPILOT_API_TOKEN` too. It stays on the phone. Plain `http://` is accepted only for home-network and Tailscale
   addresses.
2. Tap the ring, allow the microphone, and say something like "what should I do now?".
3. Open **Settings** (the gear) for the rest. Each has one button, and each is optional:

| Setting | What it's for |
| --- | --- |
| Ring like a phone call | LifePilot can call you, on the lock screen too |
| Stay awake in the background | Without this, battery saving can hold a call back for hours |
| Your assistant app | Hold the power button, or swipe up from a corner, and talk. It also lets LifePilot open apps while you're in another one |
| Contacts and calls | "Call Mom." Names are looked up on the phone and stay there |
| Notifications | "Any messages?" Read only when you ask. One-time codes are left out |
| Listen for "Hey Jarvis" | Hands free. See [talking.md](talking.md#hey-jarvis) |
| Talk while the phone is locked | Off by default, because anyone near the phone could ask |
| Quick settings, home screen | A Talk button in either |
| Read bank payment texts | Spending counts without typing it. See [money.md](money.md#bank-alerts-from-your-phone) |

If Android says a setting is **restricted**, that's because the app didn't come from the Play Store: open App info, tap
⋮ at the top, then **Allow restricted settings**, and try again.

Phones from Xiaomi, Oppo, Vivo, Realme and Samsung also have their own "auto-start" or "sleeping apps" lists. Keep
LifePilot out of them, or calls may not come through.

**Chat**, **Apps** and **Money** at the top are the same pages as on your laptop.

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

1. Something needs you: a time you agreed on, a routine, or a deadline that's slipping. The server records
   `call.offered` and sends a high-priority push.
2. The phone shows an incoming call, full screen when locked, and rings for up to 60 seconds.
3. **Answer** starts a foreground service that holds the microphone and registers the call with Android (Core-Telecom),
   so headsets and other calls behave as usual. A talk you start yourself isn't a phone call: it only quiets your music
   and gives it back afterwards.
4. The sound goes straight between the phone and your server (WebRTC). There the voice (Pipecat and Gemini Live) opens
   with why it called, and changes your plan through the same commands as everything else.
5. Afterwards the app asks whether the call was worth it. That's how you can tell if it calls too often.

## Backup alarms

Each time the app connects it fetches your agreed follow-ups for the next two days and sets a
local alarm two minutes after each. When an alarm fires, the app asks the server first; if the
server is reachable it stays quiet (the server rings you itself), and if not it shows a
reminder with what you agreed. Alarms are set again after the phone restarts.

## Permissions, and why

| Permission | Why |
| --- | --- |
| Microphone, foreground service (microphone, phone call), manage own calls, wake lock | Talking, and listening for "Hey Jarvis" if you turn that on |
| Notifications, full-screen intent | Ringing like a call, including over the lock screen |
| Exact alarms, run at startup | Backup alarms for times you agreed |
| Ignore battery optimisation (asked once) | Ringing on time |
| Internet, network state | Reaching your server |
| Bluetooth connect | Using a headset |
| Contacts, phone calls | "Call Mom", "Tell Riya…" |
| Set alarms | Alarms and timers in your phone's clock |
| Notification access, only if you allow it in Android's settings | "Any messages?", and answering them |
| SMS (receive, read), only if you turn on bank texts | Payment alerts from your bank, for the money page |

With bank texts on, only messages that look like a payment alert leave the phone; one-time codes and personal texts
never do. The app's settings are never backed up, so the token isn't copied to Google or to a new phone.

## Trying it without a phone

An Android emulator needs a CPU with virtualisation turned on. Without that, it still runs, slowly (three to six minutes
to start):

```bash
export ANDROID_I_WANT_MY_TCG=yes
emulator -avd <name> -accel off -no-window -no-snapshot -gpu swiftshader_indirect
adb install app/build/outputs/apk/debug/app-x86_64-debug.apk
```

`http://10.0.2.2:<port>` is the PC's own localhost, as the emulator sees it. The checks that need a phone are in
`app/src/androidTest` (`./gradlew connectedDebugAndroidTest`); everything else is covered by
`./gradlew testDebugUnitTest`.

## What it's built from

Settings → **What it's built from** lists the open-source work inside the app, with its licences
(`app/src/main/assets/licences.txt`). "Hey Jarvis" is a model from
[microWakeWord](https://github.com/kahrendt/microWakeWord) by Kevin Ahrendt, under the Apache License 2.0.
