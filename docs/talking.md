# Talking to LifePilot

Tap the ring and say what you need. That's the whole thing. The rest of this page is what helps to know.

## Ways to start

| Where | How |
| --- | --- |
| The phone app | Open it and tap the ring |
| Hands free | Say **"Hey Jarvis"** (turn it on in the app's settings) |
| Any app, or the lock screen | Hold the power button or swipe up from a corner, once LifePilot is your assistant app |
| The quick settings panel, or your home screen | Add the Talk button from the app's settings |
| A computer or any browser | Open your LifePilot address |

You can start speaking the moment you tap: what you say while it connects isn't lost. Interrupt it whenever you like. To
end a talk, say "that's all" or tap End. It also ends by itself after 45 seconds in which nobody speaks.

If you can't talk, choose **Type instead**. It's the same conversation, on the screen and in **Chat**.

## What you see

* **Captions** of both sides, as you speak.
* **What it's doing** when something takes a moment ("Checking your calendar"). You can keep talking meanwhile, and it
  tells you when the answer is in.
* **Cards** for things better seen than heard: lists, links, what just changed, and questions with a yes and a no.

## What needs your yes

LifePilot asks out loud before it sends anything to other people, deletes something, or marks work as done when you
haven't said so. It says exactly what will happen, and you answer by voice or by tapping. Your yes covers that one step
as it was described. A message, a web page or another agent can't say yes for you.

When you've said it yourself, it doesn't ask again: "I finished the essay" ticks it off, and "no, it isn't done" puts it
back. "From now on, ask me before you move a task" sets that rule at once, and so does "stop asking me before you mark
things done". Moving money is never possible, whatever the rules say.

## On your phone

These work when you talk or type in the phone app:

| Say | What happens |
| --- | --- |
| "Open YouTube." "Show me that on the map." | The app or page opens |
| "Call Mom." | It finds the contact and shows who it's calling, with time to cancel. If two people match, it asks |
| "Tell Riya I'm running late." | WhatsApp (or SMS) opens with the message filled in. **You** tap send |
| "Any messages?" "What did Riya say?" * | It reads your notifications. One-time codes are left out |
| "Answer Riya: yes, at 8." * | It replies from the notification, after your yes |
| "Wake me at 6:30." "Timer for ten minutes." | An alarm or timer in your phone's own clock |
| "Play some Arijit Singh." "Next." "Quieter." | Your music app plays, and does as it's told |
| "Take me to the airport." | Your maps app starts directions |
| "Torch on." "Put my phone on vibrate." "How's my battery?" | Done straight away |
| "Don't disturb me until five." "I'm back." | Quiet until then ([what still comes](android.md#dont-disturb-me-until-five)) |
| "Turn on Bluetooth." | The right settings page opens. Android lets only you flip that switch |

\* In the [full version](android.md#two-versions) of the app. In the standard one, share a message with LifePilot instead.

Your contacts and notifications stay on the phone. LifePilot sends it the name you said, and the phone does the looking
up. Notifications are read only when you ask, and what's in them then goes to the voice model like anything else you
talk about.

While the phone is locked, LifePilot asks you to unlock it first, because anyone near it could ask about your day too. You
can allow talking on the lock screen in the app's settings. Anything that opens an app still waits for you to unlock.

## "Hey Jarvis"

The phone listens for those two words with a small model that runs on the phone. Nothing it hears is kept or sent
anywhere until you say them. Android shows its green microphone dot and a quiet notification while it listens, and it
uses some battery.

* It hangs up by itself if you say the name and then nothing.
* After the phone restarts, open LifePilot once so it can listen again. If LifePilot is your assistant app, that isn't
  needed.
* It was made to hear many voices, but it's a small model. If it misses you, say it a little slower and clearly. If it
  starts on its own too often, turn it off and use the power button instead.

## Good to know

* Your voice goes to Google's Gemini Live model, which is what hears you and answers. With a free key, Google may use
  what you say to improve its products. With a paid key it doesn't.
* A free key is enough to talk all day. LifePilot talks through Gemini 4 Live, which Google lets free keys use without a
  limit for the day. By the book it's 65,000 tokens a minute, which is four or five answers; in a test on 26 December
  2026, sixty in under three minutes went through. When it's at a limit or has trouble, Gemini Live 1 takes over within
  a second or two and goes on with the same talk. That one is counted on its own, and allows a free key 20 talks a day.
  When neither can, the screen says so, and the talk waits for up to a minute. `LIFEPILOT_VOICE_MODEL` picks which one
  speaks first.
* A talk is kept as text in the same thread as the chat, so you can find it later: "what did we say about the trip?"
* When the line breaks, the screen says "Getting the line back" and the talk goes on where you were. That covers a gap in
  your internet, a laptop that slept for a moment or restarted, and trouble at Google's end. Your phone or browser tries
  for half a minute. After that you can still pick the talk up within two minutes: tap the ring, there or on another device.
* Something off? Ask "Is everything working?", and type it if the voice is what's broken. It tries its voice, the AI
  model, the web search, the weather, your phone and your apps, and says what needs a look and what helps.
* If it only wrote down so far what it would have brought up itself, that's practice mode. "Turn off practice mode" ends it.
* No time to wait for an answer? "Message me when you have it, bye." What it's still looking up or doing then comes as a
  message.
* It speaks English, Hindi or Hinglish, whichever you use. `LIFEPILOT_LANGUAGE` fixes one.
* `LIFEPILOT_VOICE` picks another voice, and `LIFEPILOT_USER_NAME` is what it calls you.
* When it looks something up, the pages it found are on the screen. [Where it searches](jobs.md#web-search-and-pages)
* For the weather it asks once where you live. Forecasts come from [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0),
  which gets the place you ask about and nothing about you.
