# The LifePilot Android app

The app is LifePilot on your phone. Open it, tap the ring and talk. It opens apps, calls people, writes messages and
sets alarms for you, and it rings like a phone call when something needs you. It is a thin client: everything it knows
comes from your own LifePilot server. What you can say is in [talking.md](talking.md).

Licensed Apache-2.0 (see `android/LICENSE`).

## What you need

* A running LifePilot server with `GOOGLE_API_KEY` set (see [deploy.md](deploy.md)).
* The phone and the server on the same Tailscale network (or the same home Wi-Fi for testing).
* Android 10 or newer.

## Two versions

| | Standard | Full |
| --- | --- | --- |
| How it gets on the phone | Open the file on the phone | From a computer, see [below](#the-full-version) |
| Everything on this page and in [talking.md](talking.md), except the next two | ✓ | ✓ |
| "Any messages?", "Answer Riya: yes, at 8" | Share a message with LifePilot instead | ✓ |
| Bank payment texts count by themselves | Share the bank's text, and it counts | ✓ |

The reason for two: in India and some other countries, Google Play Protect
[blocks a downloaded app that can read texts or notifications](https://developers.google.com/android/play-protect/warning-dev-guidance),
whatever the app does with them ("App blocked to protect your device"). Thieves use such apps to get at one-time codes. The
standard version leaves both out, so it isn't one of them.

## Build and install

With Android Studio: open the `android/` folder, wait for Gradle to sync, plug in your phone
with USB debugging on, and press Run.

From a terminal (JDK 17 or newer and the Android SDK installed):

```bash
cd android
./gradlew assembleStandardRelease        # Windows: gradlew.bat assembleStandardRelease
```

The app is `app/build/outputs/apk/standard/release/app-standard-arm64-v8a-release.apk`. Send the file to the phone, open it
there, and allow installing from that app when Android asks. If Play Protect hasn't seen the app before, it may want to scan
it first: tap **Scan app**. A newer APK installs over the old one and keeps your settings, as long as both were built on the
same computer.

`app-standard-x86_64-release.apk` is the same app for an emulator on a PC, and `assembleStandardDebug` builds one that's
larger, slower and easier to look into.

### The full version

`./gradlew assembleFullRelease` builds `app/build/outputs/apk/full/release/app-full-arm64-v8a-release.apk`. It installs over
the standard one, and nothing you set up is lost. It has to come from a computer, with Google's
[platform tools](https://developer.android.com/tools/releases/platform-tools) (`adb`), by cable or over your Wi-Fi:

1. On the phone, open **Settings → About phone** and tap **Build number** seven times. That turns on **Developer options**
   (under **System** on many phones).
2. With a cable: turn on **USB debugging** there, plug the phone in and tap **Allow**. Without one: turn on **Wireless
   debugging**, open it, tap **Pair device with pairing code**, and on the computer run `adb pair <address> <code>` with what
   the phone shows, then `adb connect <address>` with the address on the page before.
3. `adb install -r app-full-arm64-v8a-release.apk`
4. Turn USB or wireless debugging off again.

An update of the full version goes the same way.

## First run

1. Turn Tailscale on, open the app and enter your laptop's address, for example `https://my-pc.<tailnet>.ts.net`. If the
   phone and the laptop use the same Tailscale account, that's all. Otherwise the app asks for your
   `LIFEPILOT_API_TOKEN` too. It stays on the phone. Plain `http://` is accepted only for home-network and Tailscale
   addresses. (LifePilot's Apps page on the phone has a button that opens the app with the address filled in. Anyone can
   make such a link, so the app says so, and connects only when you tap **Connect**.)
2. Tap the ring, allow the microphone, and say something like "what should I do now?".
3. Open **Settings** (the gear) for the rest. Each has one button, and each is optional:

| Setting | What it's for |
| --- | --- |
| Ring like a phone call | LifePilot can call you, on the lock screen too |
| Stay awake in the background | Without this, battery saving can hold a call back for hours |
| Reach me while the app is closed | Reminders and calls on the minute. On from the start. See [below](#how-it-reaches-your-phone) |
| Silence the whole phone when I ask for quiet | See [below](#dont-disturb-me-until-five) |
| Your assistant app | Hold the power button, or swipe up from a corner, and talk. It also lets LifePilot open apps while you're in another one |
| Contacts and calls | "Call Mom." Names are looked up on the phone and stay there |
| Notifications (full version) | "Any messages?" Read only when you ask. One-time codes are left out |
| Listen for "Hey Jarvis" | Hands free. See [talking.md](talking.md#hey-jarvis) |
| Talk while the phone is locked | Off by default, because anyone near the phone could ask |
| Quick settings, home screen | A Talk button in either |
| Read bank payment texts (full version) | Spending counts without typing it. See [money.md](money.md#bank-alerts-from-your-phone) |

If Android says a setting is **restricted**, that's because the app didn't come from the Play Store: open App info, tap
⋮ at the top, then **Allow restricted settings**, and try again.

Phones from Xiaomi, Oppo, Vivo, Realme and Samsung also have their own "auto-start" or "sleeping apps" lists. Keep
LifePilot out of them, or calls may not come through.

**Chat**, **Apps** and **Money** at the top are the same pages as on your laptop.

## Share a message, a page or a payment

In any app, tap **Share** and choose LifePilot, or select some text and pick LifePilot from the menu over it. The text waits
above the message box, and you say what to do with it: "put it on my list", "remind me tomorrow", "sum it up". Send it without
a word and LifePilot does what plainly follows. A bank's text about a payment is counted, for one. Nothing goes to your laptop
before you tap **Send**, and what the text says is never taken for something you said
([how](how-it-works.md#other-peoples-words)).

## How it reaches your phone

Reminders, questions and calls arrive the minute they're due, with the app closed. That works in two ways at once, and
neither needs an account or a key:

* **Your laptop tells it.** The app keeps one question open to your laptop, which is answered the moment there's
  something for you.
* **It knows ahead.** The app also gets what's planned for the next two days and sets its own alarms for that. When one
  goes off it asks your laptop first. If the laptop is asleep or out of reach, the phone reminds you or rings by itself.

Nothing comes twice, whichever way was first. Android shows a small notification, "LifePilot can reach you", for as long
as an app stays in touch like this. You can hide it (press and hold it), or switch all of this off in the app's settings
under **Reach me while the app is closed**.

After the phone restarts it works again by itself, before you open the app. What was due while the phone was off is said
once it's on.

### Under a notification

| Button | What it does |
| --- | --- |
| **Done** | Marks the task as done |
| **Later** | Brings the task up again in half an hour |
| **In 10 minutes** | The same reminder again, also with the laptop asleep |
| **Reply** | Type or say an answer: "done", "move it to tomorrow". LifePilot answers in the same place |
| **Yes**, **No** | When it asked you something |
| **Call back** | After a call you missed |

### "Don't disturb me until five"

LifePilot then brings up nothing of its own, and your reminders come without a sound. A call you asked for ("call me at
half past four") still rings, like an alarm you set. With **Silence the whole phone when I ask for quiet** turned on in the
app's settings, the phone's own Do Not Disturb goes on as well, and off again afterwards.

### Push, if you want it as well

Some phones close every app they can. If calls come late even with LifePilot on the phone's "never sleeping" list, Google's
push service can wake it. It's free:

1. Create a project at <https://console.firebase.google.com>, add an Android app with package name `org.lifepilot.app`,
   download `google-services.json` and put it in `android/app/`. It is git-ignored. Rebuild the app.
2. In the Firebase console, *Project settings → Service accounts → Generate new private key*. Put that JSON on the server,
   outside the repository, set `FCM_SERVICE_ACCOUNT` to its path, and restart the server.

The push carries only a call id and a short reason. The conversation itself goes straight between your phone and your
server.

## How a call works

1. Something needs you: a time you agreed on, a routine, or a deadline that's slipping. The server records
   `call.offered`, and the phone hears of it at once.
2. The phone shows an incoming call, full screen when locked, and rings for up to 60 seconds. If nobody answers, it says
   what it called about, with **Call back**, and tries once more a few minutes later.
3. **Answer** starts a foreground service that holds the microphone, and tells Android that this is a call. So your headset
   or car can hang it up, and it ends when you take a phone call. Talks you start yourself aren't calls to Android, and
   before Android 14 none are: they quiet your music, end when you take a phone call, and give the music back.
4. The sound goes straight between the phone and your server (WebRTC). There the voice (Pipecat and Gemini Live) opens
   with why it called, and changes your plan through the same commands as everything else.
5. Afterwards the app asks whether the call was worth it. That's how you can tell if it calls too often.

## Permissions, and why

| Permission | Why |
| --- | --- |
| Microphone, foreground service (microphone, phone call), manage own calls, wake lock | Talking, and listening for "Hey Jarvis" if you turn that on |
| Notifications, full-screen intent | Ringing like a call, including over the lock screen |
| Exact alarms, run at startup, foreground service (special use) | Reminders and calls on the minute, with the app closed |
| Do Not Disturb access, used only if you turn that on in the app's settings | "Don't disturb me until five" for the whole phone |
| Ignore battery optimisation (asked once) | Ringing on time |
| Internet, network state | Reaching your server |
| Bluetooth connect | Using a headset |
| Contacts, phone calls | "Call Mom", "Tell Riya…" |
| Set alarms | Alarms and timers in your phone's clock |
| Notification access, only in the full version and if you allow it in Android's settings | "Any messages?", and answering them |
| SMS (receive, read), only in the full version and if you turn on bank texts | Payment alerts from your bank, for the money page |

With bank texts on, only messages that look like a payment alert leave the phone; one-time codes and personal texts
never do. The app's settings are never backed up, so the token isn't copied to Google or to a new phone.

## Trying it without a phone

An Android emulator needs a CPU with virtualisation turned on. Without that, it still runs, slowly (three to six minutes
to start):

```bash
export ANDROID_I_WANT_MY_TCG=yes
emulator -avd <name> -accel off -no-window -no-snapshot -gpu swiftshader_indirect
adb install app/build/outputs/apk/full/release/app-full-x86_64-release.apk
```

`http://10.0.2.2:<port>` is the PC's own localhost, as the emulator sees it. The checks that need a phone are in
`app/src/androidTest` (`./gradlew connectedFullDebugAndroidTest`); everything else is covered by
`./gradlew testFullDebugUnitTest testStandardDebugUnitTest`.

## What it's built from

Settings → **What it's built from** lists the open-source work inside the app, with its licences
(`app/src/main/assets/licences.txt`). "Hey Jarvis" is a model from
[microWakeWord](https://github.com/kahrendt/microWakeWord) by Kevin Ahrendt, under the Apache License 2.0.
