# Licensing

LifePilot is free software.

| Part | Where | License |
| --- | --- | --- |
| Server, agents, ledger, Telegram door, CLI | `lifepilot/`, `tests/`, everything else in this repository unless marked otherwise | [GNU AGPL-3.0-or-later](LICENSE) |
| Android app | `android/` | Apache-2.0, with its own `LICENSE` file in that folder |

What the app is built from, with its licences, is listed in the app itself and in `android/app/src/main/assets/licences.txt`.
The recordings in `exam/voices/` were made with SVOX Pico (Apache-2.0).

Why two licenses:

* **AGPL for the server** means anyone may use, change and self-host LifePilot, but if they run a
  modified copy as a service for other people, they must share their changes. That keeps a
  hosted, closed fork of this project from appearing.
* **Apache-2.0 for the app** keeps the Android client easy to reuse and contribute to, and it
  only talks to the server over the documented HTTP API.

Contributions are accepted under the license of the folder they land in.

Copyright (C) 2026 the LifePilot authors.
