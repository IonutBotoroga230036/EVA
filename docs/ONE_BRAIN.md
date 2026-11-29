# One brain (v1.0)

Until v0.9 a sentence went through regex reflexes, five understanding modes, a local decision step, guards,
canned confirmations and then maybe the mind. Each layer could swallow or misroute it. On 27 Nov, "Stop the task."
was taken as an answer to a waiting task four times, a failed search fell back to a 3B model that made up a price,
and "Just to confirm, sir" came before everything. v1.0 replaces that with one loop.

```
his sentence
  |- reflex (lights, volume, "stop the task", timers)        -> runs at once, journaled
  '- the brain (core/one/loop.py)
        thinks (local: thinking steps; cloud: Claude's adaptive thinking)
        calls tools  -> the risk judge (core/one/risk.py)
                          free  reading, looking up             -> runs
                          tell  changes he can undo             -> runs, the journal keeps how to undo it
                          ask   sending as him, deleting,       -> not run; she asks in her own words,
                                installing, > 2 euros at once      his yes runs it
        no tool fits -> make_skill (a small sandboxed function), dry run, run_skill
        answers: each sentence is spoken as it comes; a sentence that claims an action nobody ran, promises one
        without a tool call, states a live fact nobody checked, or uses a number no tool gave is held back and
        she fixes it once before he hears it
```

## Backends (`one.backend`, or Settings > Her brain > Who thinks)

| | What | Cost | Notes |
|---|---|---|---|
| `local` | Ollama on the PC, `one.local_model` (qwen3.5:4b: tools, thinking, images, 3.4 GB) | free | Nothing leaves the PC. Slower; a small model gets more wrong. |
| `local_first` (default) | local first; Claude takes the turn when the local model fails a check twice, breaks, takes over `one.local_timeout_s`, or calls `hand_to_cloud` | usually free, a fraction of a cent when Claude steps in | What already ran is carried over, nothing runs twice. |
| `cloud` | Claude Haiku 5.5 with every tool; `think_harder` switches to Sonnet for the rest of the turn | about 0.3 cents a turn | Fastest and best. |

"Eva, local only" and "Eva, use auto" set the same switch. Until `ollama pull qwen3.5:4b` has run she uses
`inference.local.decision_model` and says so once in the log (`BRAIN: qwen3.5:4b isn't on this PC`).

The local model sees about 22 tools a turn (picked by embeddings and words, plus the core set); `find_tools` gives
it more. Claude sees all of them (prompt-cached).

## The journal (`core/one/journal.py`, Settings > What she did)

Every turn: what he said, which brain, her thinking, every step (tool, risk, why, decision, what it changed before
and after, how to undo it), her answer, cost, time. `data/journal/<date>.jsonl`, kept 30 days (`one.journal_days`).
Undo per step in the window, "Eva, undo that" by voice, `what_i_did` for "what did you change today?".
Undo exists for calendar add/move/shift/delete, shopping add/remove, reminders, settings, things planned for later,
and every action inside a skill she made. Tasks keep their own trail (plan, what they asked you, each step):
Settings > Tasks > Decisions.

## Skills she makes (`core/one/made.py`)

`make_skill(name, purpose, code, parameters, example_args)`: one `def run(eva, ...)` function; `eva.call(tool,
**args)` reaches her tools. Checked (allowed imports only, no files, no processes, no `_` attributes), saved to
`data/skills_made/<name>/`, then dry-run: reads are real, actions are only planned. The risk of a skill is the
worst risk of what its dry run planned. `run_skill` runs it for real, each action through the judge and into the
journal. A ready skill is a tool next time: `skill_<name>`. Each run is its own `python -I` process, 30 s, at most
60 tool calls.

## The JARVIS test, automatic (`core/jarvis_test.py`, `core/jarvis_scenarios.yaml`)

22 scenarios in a fake world (calendar, messages, tasks, web, weather: nothing real is touched), checked for: the
right tools, asking only when it should, the calendar afterwards, numbers that come from tools, no stock phrases,
time. `python -m core.jarvis_test [--backend local|cloud|local_first] [--only id,id]`, or Settings > JARVIS test.
With `jarvis_test.nightly` it runs every night at `jarvis_test.hour` (3:00) when he's been quiet for 30 minutes,
with the local brain (free). Results: `data/jarvis_runs/<time>.json`.

## The classic routing

`one.mode: classic` (Settings > Her brain > How she decides) brings back v0.9 exactly, for this version. The test
suite still covers it (tests not marked `one_brain`).

## Log lines

`BRAIN: step N: tool, tool (model)`, `BRAIN: answered after N steps (model, s)`, `BRAIN: check failed (...)`,
`BRAIN: the local model handed over (...)`, `REFLEX: tool`, `JOURNAL: undid ...`, `SKILLS: made ...`,
`JARVIS TEST: n/m (score%)`.

## v1.1 (28 Nov): after his first evening with v1.0

- **She trusts her journal.** The situation lists what she did lately ("22:29 open_file: opened the preview"),
  so she no longer "corrects" herself about things she really did. A claim is only checked when nothing changed
  in the last 15 minutes; an offer ("say so and I'll open it") is never an empty promise; a fix that talks about
  the check ("nothing needs fixing") is dropped for her first answer; the check's note tells her never to mention it.
- **Reflexes are for short, plain commands.** More than 9 words, two sentences, a question about what she knows, or
  media words next to "task / project / setup": the brain decides ("can you locate my phone? do you know my
  location?" no longer rings it; "resume the task for the face recognition camera" no longer resumes the music).
- **Her files** (`core/one/files.py`): `my_files`, `read_my_file`, `run_my_script` (her own Python in
  data/agent/venv, network allowed; the first run of a script asks once, a changed file asks again),
  `adopt_skill` (a script becomes `skill_<name>` for good, after his yes once). Code files open in VS Code.
- **Tasks ask less**: installing into her own environment and delivering to his E.V.A. folder are logged, not
  asked (`agent.quiet`, [] brings the questions back). New hands: `download_file` (models, weights, data: the
  sandbox has no network), `find_my_files`, `import_file`. Only the newest 3 screenshots stay in a task's request.
- **Listening**: `voice.pipeline.patience_secs` (0.7): after Smart Turn says he's done she waits a little; if he goes
  on it's the same sentence. "uh", "um", "you know", "so like" at the end wait for the rest (`carry_secs`), and a
  half sentence that gets no rest still reaches her. Settings > Listening changes it live.
- **The biography** (`core/memoir.py`, Settings > Biography): "I want to tell you a story" starts it; she listens
  quietly (a soft tone per part, a recording pill with "That's the end"), with longer pauses and turns; "that's the
  end" writes a chapter in his own voice (Claude Sonnet when allowed, else local), keeps his exact words in
  sessions/, rebuilds Biography.md in the order things happened, and keeps the questions she'd ask next.
- **What she notices** (`core/one/patterns.py`): the same change on 3 different days in two weeks is offered once
  as something to automate. Skills she made that nobody used for 30 days are retired.
- **The HUD and the latency meter**: /stage shows "Lately" (her latest decisions) and "Speed today"; under the orb,
  "first sound 1.8 s" after each answer.
- Fixes: browser results keep their own blocks (the 22:37 API error), Windows file locks are retried (the 23:07
  task crash), the first-byte wait grows with the request (up to 14 s), the JARVIS run really uses the brain it
  names, free_slots uses the time it's given. The JARVIS test has 28 scenarios.

## v1.2 (28 Nov, night): whole stories, her own code, her folder on D, places

- **Whole stories.** A 2 to 3 minute stretch of speech went to Whisper as one block; past its 30 s window most
  words were lost (00:53: three minutes came back as about forty seconds of text). Long speech is now cut at its
  quietest moment every 10 to 24 s (`voice/stt.py: split_long`) and read piece by piece, so nothing is skipped.
- **His words aren't her echo.** "That's the end" three seconds after she said "say that's the end" was dropped
  as her own voice. While a story records she stays quiet, so nothing is checked for echo then. (v1.2 first did
  this with timing rules; they let her hear herself and were removed in v1.3.2.)
- **The biography takes his answers.** `memoir_add` puts his answer to her follow-up question (or "oh, and...")
  into the latest chapter and rewrites it; his exact words stay in sessions/. He is never listed under People.
- **The checks:** an offer ("just say when you want the reminder set") is not a claim; "everyone else is busy"
  isn't his calendar; a correction round only fixes words (the 00:31 "fix" moved Train To Dordrecht to 12:09: any
  action in a correction is refused and journaled as `refused`). After his yes she gets the tool's full result,
  not its one-line "it stopped with an error".
- **Her scripts fix themselves.** A missing module (`No module named 'cv2'`) is installed into HER environment
  (data/agent/venv) and the script runs again; `install_package` for anything else. A failing script's result
  starts with the real error line. Never his Python: on 28 Nov a task typed `pip install` into his terminal.
- **adopt_skill** takes the path or, if she passes the code itself (she did, four times), matches it to the file
  that has it or saves it as a file first.
- **Skills are kept.** Nothing is retired or deleted; skills v1.1 retired are tools again.
- **Her own code** (`core/one/selfcode.py`): `code_find`, `code_read` (read-only; settings.local.yaml, secrets.env,
  EVA.local.md, .env/key files, data/, .git and the venvs are never shown), `my_console` (her log lines, in memory,
  keys blanked; Settings > Console shows them too). To change herself: `code_change` in her workshop (a git
  worktree at `D:/Project E.V.A/eva-workshop`, branch `eva/workshop`; the running E.V.A. is untouched),
  `code_test`, `code_diff`, then `code_apply` (asks him) puts the change into the real code as uncommitted changes;
  he restarts her, and commits and pushes it himself. `code_reset` throws the workshop away. No Docker: she needs
  the PC (camera, files, apps), and the workshop plus his yes keeps the real code safe.
- **Her folder on D.** `agent.output_dir: ""` means "E.V.A. Files" next to her code (`D:/Project E.V.A/E.V.A.
  Files`). At start, everything in the old Documents/E.V.A. moves there once (nothing is overwritten; a name that
  exists in both stays in the old folder), and the old paths written in her scripts, notes, the biography index,
  script approvals and pc skills are pointed at the new folder. `agent.move_old_folder: false` stops that.
- **Places.** `place_save` finds a place on the map ("the nearest Albert Heijn is my shop"), `place_action` runs a
  tool when he arrives or leaves (at the shop `shopping_list`, at home `set_mood`; tools that need his yes can't
  be used), every time unless he says once. "house" is home. Her situation lists his places and rules; Settings >
  Places shows them.
- **The window:** the settings tabs wrap, so all of them are visible; the hint under the orb says "Hearing you",
  "Still listening, take your time", "Got it. Thinking..." or "Recording your story".
- **No em-dashes** in anything she says. `TIMING:` in the log when getting ready to think takes over 0.6 s.
- The JARVIS test: 33 scenarios; each starts with its own journal and places and none of his real projects in
  the situation (the small-talk answer mentioned his desk screen).

v1.2.1: a correction may act when his sentence asked for an action ("move the train to 12:09" answered with "I've
moved it" and no tool call: the fix calls it). After "No, I was thinking." it still only fixes words, and if
something looks wrong (the train is at 12:09, the calendar says 12:00) she says so and offers to fix it.

v1.2.2: replaced in v1.3.2 (see there).

## v1.3 (28 Nov, late): faster, cheaper, only what he said, the phone

From his evening logs: EUR 1.80, of which EUR 1.52 went to background tasks doing jobs she could do herself
(copying eva_new.html over eva.html: EUR 0.39; a restart task that never restarted: EUR 0.55). Her own turns cost
about 0.2 cents each.

- **Speed.** Ollama is reached at 127.0.0.1, not "localhost" (Windows tried IPv6 first: about 2 s per new
  connection, twice before every answer); the embedder keeps one connection; the same sentence is embedded once
  per turn; with Claude thinking, the local model isn't loaded at start (GPU room for Whisper and memory). Haiku is
  asked again after about 5 to 7 s without a first byte (it waited 11.6 s; every retry answered in 1 to 2 s).
  Slow tools say a short line ("Checking the weather, sir.") after about 1.5 s when she hasn't spoken yet. `TIMING:`
  shows the rest.
- **Cheaper.** restart_me (a helper process waits for the ports, starts the server in a new console; every open
  window reloads when /api/status "boot" changes), code_import (a file from her folder into her workshop, then
  code_apply), copy_my_file (inside her folder). task_start says plainly it's not for any of that. Tasks send 2
  screenshots instead of 3, JPEG quality 60. Her prompt has a map of her own code (the window is
  interfaces/web/eva.html, the orb's colours are the --violet tokens).
- **Only what he said.** "Yes, go ahead" right after her offer does what she offered. Open things (the numpy clash,
  the desk screen) only when he asks or it's about what he said. Missing details (which train, which list, which
  device): worked out from what she knows and said, or one short question; train_times says when it used his usual
  route. "Tell me the time and I'll set it" is an offer; a gerund only promises at the start of a sentence
  ("checking my response time" isn't a promise); stripping never cuts "6 p.m. one" in half.
- **Places.** place_save measures from where he is, unless he says near home or gives an address ("near my
  home" in the request counts).
- **Spotify.** It plays on the device he asked from (the phone app, or the PC), unless he names one ("on my
  computer"). "Some music" with nothing to resume plays his liked songs; music paused elsewhere moves to where he
  asked. If Spotify isn't running there, she opens it (PC: the Spotify app; phone: the app's new open_uri action,
  so the app needs a rebuild) and waits up to 10 s for it.
- **The phone.** Beeps when she starts and stops listening (Settings > Listening > Beeps). Away from home the follow-up
  window is 6 s instead of 12. The hands-free service checks in every 40 s by day, 2 minutes at night, 10 s after
  something was waiting (was 20 s always). Whisper gets at most 15 hint words. A recording without "Eva" in it is
  not run as a command ("ZippZapp"). Proactive lines are spoken in one window, the one he talked to last.
- Chat titles: room for Haiku's answer, and his first words when there's none.
- The JARVIS test: 35 scenarios (restart_herself, file_into_her_code).

v1.3.1 (29 Nov, 00:30 log): the brain switch in the window (local / auto / cloud) now sets who thinks for the one
brain too (it kept the "local only" he had said by voice, so "auto" did nothing and local answers took 30 to 104 s).
local_first hands over to Claude after 25 s (was 150 s). Memory notes after a turn use her own local model with
thinking off, so only one local model sits in the GPU (qwen2.5:3b was half on the CPU next to qwen3.5:4b). A phone
recording without "Eva" in it still runs when it's a real request of three words or more (its "Hey Eva" fell
before the recording); a word or two ("ZippZapp") still only opens listening.

v1.3.2 (29 Nov, 01:00): back to simple. Her hearing herself began with v1.2, when the echo check was skipped by
timing; the rules added after it (timing windows, fuzzy matching, a muted tail, a shorter wait for short commands)
are gone. The listener is v1.1's again: what the mic hears is compared with what she said, always. Two things stay:
long stories are read in pieces, and while a story records nothing is taken for her voice (she's quiet then).
Also: local_first really hands over after 25 s now (the deadline holds during a long local step, and
config/settings.yaml no longer says 150).

## v1.3.3: fixes from the 29 Nov logs (no new rules about timing)

- **Brightness**: "turn down the brightness" matched the volume reflex ("A little quieter, sir." six times), then
  three computer tasks (0.09 to 0.13 euro each) dragged the slider while she told him to do it himself. Now
  `set_brightness` sets it in one call (screen-brightness-control), as a reflex and as a brain tool. The volume
  reflex only fires when the sentence names nothing but the sound.
- **Her voice on the phone**: the phone mic has no echo cancellation (media mode). Her reply began while she spoke,
  the follow-up window opened when she finished, and the reply counted as his. Speech that began over her voice is
  now judged by her name only, whenever it ends (the rule media mode always meant to have).
- **Long answers went silent**: after a sentence that sounded like a promise ("I'm setting ..."), everything after
  it waited for a tool call; with none, it was dropped. An answer that passes its checks is now spoken whole.
- **Google sign-in expired** (invalid_grant): she opens the sign-in page herself and says so; the dead token is set
  aside so it isn't refreshed every few seconds.
- **Home**: a vague fix (130 m off, 150 m accuracy) counts as home when home is inside the fix's circle.
- A line shown in one window and said in another is written to the chat once; "Done, sir." isn't said twice.
- Prompt: do it yourself (never tell him to do what a tool does), talk first when he wants to talk something
  through, keep answers short.

## v2.0: simpler, so she can be smart (Nov 29)

Why: on Nov 29 most of what went wrong came from layers around the model, not from the model. A 4B local model
decided first and was replaced by Claude after 25 s on almost every real turn (slow and paid). Regex checks held
back sentences, sent right answers back to be rewritten and repeated her speech. A regex shortcut turned
"brightness" into "volume". Two separate builders (make_skill and FORGE) made nine half-working calendar skills;
FORGE refused one because it didn't know she has calendar tools. Of the day's 0.99 euro, 0.81 went to computer
tasks dragging a slider that one call can set.

What changed:
- **One brain per turn, chosen up front.** auto (default) = Claude Haiku; she calls think_harder to switch to
  Sonnet before planning or building; the local model answers only when you choose local or Claude can't be
  reached (no key, budget used up, no network). "local_first" is read as auto. No local attempt, no deadline, no
  hand-over in the middle of a turn.
- **Nothing between her words and him.** No answer checks, no held-back sentences, no rewrites. Her honesty comes
  from her instructions and her journal (the situation shows what she really did). Em-dashes and markdown are
  still cleaned from speech.
- **Instant commands only for plain commands:** lights, volume, brightness, music, the time, a timer, stopping or
  pausing a task. Everything else is her decision.
- **A yes only when it matters:** sending as you, spending over your limit, things that can't be undone. Deleting
  from your calendar is a change the journal can undo, so it no longer asks.
- **One way to grow: make_skill.** A tool she makes can call any of her tools, reading and changing
  (`eva.call("calendar_move", title=..., time=...)` or with a dict). The same name replaces the old version (kept in
  data/skills_made/_archive); `replaces` archives older tools it takes over; a broken new version keeps the
  working one. You see the tool and its code as a card in the window, and "undo" takes it back. FORGE is hidden
  from her (still in the code).
- **She knows what she can do:** a map of all her tools by area is in her instructions, with a rule to find a
  way (her tools, a new tool, a package from the web, her own code, a task) before saying she can't.
- **Notes about you:** note_write / note_read keep what she worked out (how you structure and name your days, how
  long things take you); the topics are in her situation every turn. Every note change can be undone.
- **Location as facts:** where_am_i gives the nearest place, the distance and the fix's accuracy; she judges what
  a vague fix means. When you ask, the phone (new app build) gets one precise GPS fix; the regular updates stay on
  Android's battery-saving quality.

### v2.0.1 and v2.0.2 (Nov 29, afternoon)
- A background task asks once per tool, not once per call (a calendar study asked fifteen times).
- **Arrivals the phone watches itself:** places with something to do (read the list at the shop) are handed to
  the phone with every check-in; Android's own proximity alerts notice crossing the place's saved radius between
  the 3-minute location updates and tell the PC (/api/phone/place). No new thresholds: the place's own radius.
- What fires at a place is said on the phone, shown in the windows and **texted on Telegram**.
- A message with no E.V.A. window open on the phone goes through hands-free at its next check-in (like "find my
  phone"); she says she won't hear back whether it went.
