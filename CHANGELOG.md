# Changelog

LifePilot is built phase by phase. Each phase is a minor version, tagged in git (`v0.1.0`, `v0.2.0`, …),
and each ships something usable on its own. Version 1.0 is the first one you'd use every day for all four problems.

## v0.2.0 — Phase 2: Focus Pilot
- Timeboxes: start, pause, resume, extend; time worked adds up across sessions.
- Focus tether: soft chime → banner → voice note → call-style ring, tight when a deadline waits, patient when not, capped in quiet hours.
- Breadcrumbs asked on every pause or switch, read back when you return.
- Day planner (`/plan`) and overflow negotiation: proposes what to move to tomorrow, you choose.
- ActivityWatch feed and the deep-work shield (low-stakes pings wait for your next break).
- Estimate multiplier learned per kind of task.
- Optional spoken voice notes with Piper.
- Debrief shows focused minutes and median overrun.
- Views are rebuilt from the ledger automatically when their shape changes.

## v0.1.0 — Phase 1: Foundations
- Telegram capture door for text and voice notes (local speech-to-text).
- Capture router: rules (offline), Claude, or a local Ollama model, with fallback to rules.
- Append-only life ledger in SQLite with rebuildable views.
- Focus Pilot ranking, Money Agent with UPI-reference dedupe and merchant memory, Idea Muse, Chief of staff, Coach.
- Night debrief, money minute, shadow mode with grading and trust scores.

## Planned
- v0.3.0 — Money Agent: Android SMS listener, Paytm / PhonePe / bank statement import, limits, days-left budgets.
- v0.4.0 — Idea Muse: embeddings, context resurfacing, weekly idea collisions, idea heat.
- v0.5.0 — Voice and learning: Android call-style ring, real calls for critical items, trust dial, Sunday newsletter.
