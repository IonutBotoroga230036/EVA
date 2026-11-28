# E.V.A. roadmap

Principle: **local by default, Claude by choice.** Every "heavy brain" feature (conversation, planning,
deep thinking, FORGE, research) runs on local models unless you switch that feature, or everything, to Claude.

## v0.2 (done)
Hybrid brain with fast paths and exact answers, CORTEX memory, EVA.md personalization, Kokoro voice,
weather (KNMI), calculator, currency and crypto, Obsidian notes, vision, Google Calendar and Gmail with
importance triage, Spotify on any device, ORACLE (reminders, routines, meeting and email alerts,
do-not-disturb, briefing), Telegram channel, FORGE v1, Claude Design interface, lights and moods
(waiting for strip pairing), safety guards (intent guards, confirmations, no fake claims).

## v0.2.5 "Voice and Brain" (next)
| # | Milestone | What you get |
|---|---|---|
| 1 | **Pipecat voice pipeline** (built, awaiting hardware test) | Server-side listening: your mic streams to E.V.A., local Silero VAD, local Whisper, smart turn detection that waits through a thinking pause, a rolling buffer so your first words are never lost, barge-in while she speaks. Works in any browser, and later in the phone app. Replaces the browser's speech recognition. |
| 2 | **Local network safety** (built, awaiting hardware test) | The server listens only on this PC by default, with a token for any remote device. Needed before the phone app. |
| 3 | **Multi-step commands** (built, awaiting hardware test) | Any number of commands in one sentence, run in order or in parallel, with dependent steps passing results along: "lights red, play The Weeknd, Spotify at 50 and the PC at 100" or "read Tom's last emails and draft him a warm reply saying X, Y, Z". One combined answer. |
| 4 | **Conversation lane** (built, awaiting hardware test; on/off switch) | Longer, reflective conversations ("what would make you more useful to me?") with a warmer prompt, longer answers, follow-up questions, and knowledge of her own abilities and roadmap. Tasks keep the fast lane. |
| 5 | **Routines panel** (built, awaiting hardware test) | A section in the interface for routines, reminders, and moods: create, edit, pause, delete, and a week view. Plus a shopping list ("add milk to my shopping list"), kept as an Obsidian note. |
| 6 | **FORGE background jobs** (built, awaiting hardware test) | Builds run in the background with no time limit and a Telegram push when done ("Install?" Yes / No). Default local coder: qwen2.5-coder:14b. |
| 7 | **Local-first switches** (built, awaiting hardware test) | Default brain mode `local`. Per-feature choice (conversation, planning, thinking, FORGE) in settings and in the status panel. |

## v0.3 "Mobile and Autonomy"
| # | Milestone | What you get |
|---|---|---|
| 8 | **Private remote access** (built, awaiting hardware test) | Tailscale: your phone reaches E.V.A. at home securely from anywhere, no open ports. |
| 9 | **E.V.A. for Android** (Flutter shell around the real interface: same orb and panels, mic, voice, optional long-press) | Talks to the v0.2.5 voice pipeline. Set as your default assistant (long-press power), an on-device "Hey Eva" wake word in a background service, push notifications, cards, and location for store reminders. Runs alongside "Hey Google". |
| 10 | **ORACLE v2: proposals** | She plans with you: "Sir, you have a free evening tomorrow and haven't worked on ZippZapp this week. Plan a session, or relax since it's the weekend?" Project tracking, weekly review. |
| 11 | **Deep research** | Research across your notes and the web in the background, with a cited report written to Obsidian and a notification when it's ready. |
| 12 | **Voice identity** | A custom "Hey Eva" wake word trained on your voice, and speaker verification so she only takes commands from you. |
| 9b | **Android, hands-free** (built v0.3.1, awaiting phone test: on-device wake service, Core overlay over apps and the lock screen, locked-phone tiers, "Eva" interrupts her in media mode) | On-device "Hey Eva" in a foreground service (screen off), a VoiceInteractionService overlay above the current app, push notifications. |
| 9c | **Your phone as E.V.A.'s hands** (alarms, timers, WhatsApp and Instagram messages built in v0.3.2; SMS, calls, navigation next) | While the app is connected, the phone offers E.V.A. tools she can call: set alarms and timers, open apps, navigate, and (with your one-time permission) read incoming WhatsApp, Instagram and SMS notifications so she can tell you which new messages matter. Replies and calls only after your yes. Uses Android's own intents and the notification listener, never screen-scraping. |
| 9e+ | **Places, meetings, new messages, FORGE facts, her PRs** (Nov 23) | Arrive/leave reminders and actions, "where did I park", opt-in location history; meeting recording (phone, PC, shared files) with Whisper large-v3-turbo and Claude notes; new WhatsApp messages; FORGE checks real-world facts in its tests against the web; installed skills open a GitHub pull request with you as co-author. |
| 9f | **Commute, focus, find my phone, cheaper testing** (Nov 23 afternoon) | NS trains Breda-Nijmegen with delays and "leave in 10 minutes" from your calendar; focus mode holds announcements during events (Mom and urgent still come); find my phone rings it at full volume from the PC; meeting to-dos into reminders or the calendar; speaker labels; the understanding cache and test mode so testing costs cents. |
| 9d | **Romanian mode** (built in v0.3.2: Romanian voice per sentence, Whisper hears Romanian, Romanian answers, Mom's replies in Romanian) | Piper's Romanian voice next to Kokoro (chosen per sentence), Whisper in Romanian when you switch ("Eva, hai să vorbim în română") or when you dictate to a contact marked Romanian (Mom). |
| 10b | **Actions later** (built, awaiting hardware test) | "Turn the lights off in 5 minutes, stop the music in 10": ORACLE runs the tool at that time, with the same confirmation rules at the moment it runs. |
| 13a | **FORGE Code: E.V.A. edits her own projects** | "Eva, make the orb bigger in the phone app": she reads apps/eva_android, proposes a diff, runs `flutter analyze` and the tests, shows you the change, and applies it on a git branch only after your yes. Never on main, never unattended. |
| 13b | **FORGE crew** (built, awaiting hardware test) | Separate roles instead of one model grading its own homework: a planner, a coder, an independent test writer, and a reviewer. Sequential on the local GPU; parallel only with Claude. |
| 9e | **Understanding what you mean** (built, measure first: docs/UNDERSTANDING.md) | Jev picks which skill a sentence wants (fast, with a real confidence), the local model fills in the details, Claude Haiku decides when Jev isn't sure, local when offline or private. Sure decisions skip the word guards; "nothing fits" leads to the offer to build the skill. Scored on your own sentences before switching. |
| 13 | **FORGE v1.1** | Skills delivered as pull requests from her own GitHub account, a Docker sandbox, and a Hermes skill importer through the same safety review. You approve every merge. |

## v0.4 "Presence"
| # | Milestone | What you get |
|---|---|---|
| 14 | **HERALD phone calls** (Twilio) | She can call you, and take or make calls on your behalf. |
| 15 | **Native desktop app** (Tauri) | Tray icon, global hotkey, starts with Windows. |
| 16 | **Location automations** | Arriving home sets your "home" mood; at the store she texts your shopping list. Uses Android geofencing (the phone wakes only when you cross a boundary), not constant GPS, so the battery lasts. |
| 17 | **Smart home expansion** | More devices, and a Home Assistant bridge. |

v0.4 "Agent" (built Nov 25, docs/AGENT.md): a task lane for long jobs with a plan, steps and files (the guitar
stand test), consent tiers with standing permissions, the PC as a device like the phone (so the brain can move to
the cloud later), a process sandbox before she installs anything, tool retrieval for when skills pass 150.
Next in v0.4: a Docker sandbox for approved programs, a task view in the UI, vision to check rendered models,
tasks that use the phone. Later: the brain in the cloud, a body (a cube with camera, mic and speaker as another
device), her own processes like face recognition (only for people who agreed).

## Toward EDITH (agreed 25 Nov, after the first finished guitar stand)

Goal: an assistant that thinks along with you, shows her work while she does it, remembers across chats, and can
take on a real project with you (the desk screen) from "what do you mean?" to a parts list and wiring.

| Version | Milestone | What you get |
|---|---|---|
| v0.5 | **One mind** | Clear commands stay reflexes (Jev or Haiku picks the tool, it runs, same speed and cost). Sentences that need thinking ("how can I see the files?", "what would you do?", vague or several steps) go to a reasoning loop with all her tools: she looks things up, checks your PC, offers options ("open it in this viewer, or I'll install one, or I show it here"), asks, and phrases the answer herself. Actions still ask first; big jobs still become tasks. She knows her own abilities and what's on the PC. Haiku for most turns, Sonnet when it's hard. |
| v0.5 | **The workbench** | A live stage in the window while she works: her plan ticking off, what she's doing now, the code as she writes it, each version of the model turning in 3D. Full screen for a second monitor (later the desk screen). Spoken updates at milestones only. |
| v0.6 (built 25 Nov) | **Showing instead of guessing** | When she isn't sure what you mean, she finds pictures and videos and asks "something like this?"; you point, she goes on from your pick. |
| v0.6 (built 25 Nov) | **Projects** | Longer than tasks: research, decisions, a parts list with prices and links, wiring and steps, open questions, all kept per project ("how do I connect the display to the Pi?" answered with everything decided before). First project: the transparent desk screen. |
| v0.7 (built 26 Nov) | **Chats like Gemini** | Named conversations in the Chats drawer, searchable, renamable, one memory across all of them; she can look through earlier chats. |
| v0.7 (built 26 Nov) | **Her browser, your computer, settings** | Her own Chromium for pages that need clicking (never pays or types passwords); computer use as a task you said yes to, with the Screen tab and the mouse-in-a-corner stop; Windows settings pages; a settings panel in the window. |
| v0.8 (built 27 Nov) | **She speaks while she thinks** | Streaming everywhere (the 15-second line drops are retries now, tasks wait instead of crashing), the first sentence spoken while the rest is written, long answers read to the end, acks only when something takes long, Kokoro on the GPU, "Eva, stop"; computer use without asking; the 27 Nov fixes. |
| v0.9 (built 27 Nov) | **The glance and self-review** | The idle glance in the window and on /stage, her nightly notes on her own day (only the review is saved), memory you can see and edit, the morning heads-up, stories told in full, the 27 Nov morning fixes. |
| v1.0 | **Hands-free and aware** | Talk over her without the wake word, automatic JARVIS test runs, a latency meter, welcome home, local understanding where it's good enough. |
| later | **Local models, body** | Local models take over turn by turn where they're good enough; the cube with camera, mic and speaker as another device. |

The checklist with every item's status, the JARVIS test (scored per version) and new proposals are kept as an
Excel file outside the repo (it's his to fill in); the test scenarios are also in docs/JARVIS_TEST.md.

## What the phone app needs first
The voice pipeline (1) so the app just streams audio to E.V.A., network safety (2) and private remote access (8)
so the phone can reach her securely, and a stable API for cards and push. With 1 and 2 done in v0.2.5,
the app can start right at the beginning of v0.3.

## v1.0 "One brain" (27 Nov, done)

One loop decides every turn (local first, Claude when stuck), the risk judge instead of "just to confirm", the
journal with undo, skills she makes herself, the automatic JARVIS test, chats in a sidebar. docs/ONE_BRAIN.md.

## v1.1 (28 Nov, done)

Patient listening, her files and scripts (adopt a script as a skill), tasks that download and ask less, the
biography, patterns offered once, skill review, the HUD and the latency meter. docs/ONE_BRAIN.md, v1.1 section.

## v1.2 (28 Nov, night, done)

Whole stories (long speech read in pieces), his answers go into the chapter, her own environment for packages,
her own code (read, workshop, tests, apply with his yes) and console, her folder on D next to the code, places from
the map with actions on arrival, skills never retired. docs/ONE_BRAIN.md, v1.2 section.

## v1.3 (28 Nov, late, done)

Speed (Ollama over IPv4, one embedding per turn, Haiku retried after ~5 s, short lines for slow tools, short
commands end sooner), cost (restart_me, code_import, copy_my_file, tasks only for big jobs, smaller task requests),
only what he said (yes after her offer, no nagging, ask when unsure, offers aren't promises), places from where he
is, Spotify on the device he asked from, phone battery and beeps. docs/ONE_BRAIN.md, v1.3 section.

## Later (v1.5)

- Recognising his voice (a voice print; gentle mode first: only clearly-other voices ignored, follow-ups only).
- Presence with his face model: greets him at the desk, quiet when someone else is there.
- Android geofencing for his places (the OS wakes the app on arrival instead of a fix every 3 minutes).
- A shortcut to the phone's hotspot settings (Android doesn't let apps switch the hotspot on).

## Next, toward JARVIS (proposed 27 Nov)

1. Her own voice in real time: a duplex speech model (talk over each other naturally, hums and "mm-hm") once one
   runs on 6 GB; until then, faster first words with the local model streaming its first sentence while it thinks.
2. Initiative from the journal (started in v1.1): she notices patterns ("you move standup every Monday; shall I make it 9:15 for
   good?") and offers once.
3. Skills she made, reviewed (v1.2 keeps them all; next: she fixes the failing ones in her workshop).
4. A HUD on the second monitor: started in v1.1 (Lately, Speed today); next: her live thinking on it.
5. Presence: knowing you're at the desk. Now possible with the face skill you built: once adopted, she can check
   who is there before speaking up (next version).
6. Local model upgrades without code: pull a bigger model when there's a better GPU, flip one setting; the JARVIS
   score shows whether it's better.
