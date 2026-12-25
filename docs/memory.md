# Memory

LifePilot remembers lasting things about you in short sentences you can read, change and delete:
preferences ("Is vegetarian"), people ("Ravi is their roommate"), goals, places, health facts you want
it to know, work. Every chat reply and call starts with them (the newest 60 in chat, 30 on calls).

* **How it learns:** when you tell it something lasting in the chat or on a call, it saves it with
  `remember` and says so. Passing moods and one-off plans become tasks or reminders instead.
* **See and edit:** `/chat` → Memory lists everything, with Edit and Forget. You can add your own there.
* **In words:** "what do you remember about me?", "forget that I'm vegetarian", "Ravi moved out".
* **Forgetting** removes it from everything the assistant sees. The ledger is append-only, so the
  original event, and the chat where you said it, stay in your own database on your computer.

Commands: `remember`, `update_memory`, `forget`, `list_memories`.
API: `GET /v1/memories[?kind=]`, `POST /v1/memories`, `PUT /v1/memories/{id}`, `DELETE /v1/memories/{id}`.
