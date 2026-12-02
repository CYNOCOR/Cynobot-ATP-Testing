# Cyno Brain — voice demo

The laptop is the robot's brain. One Python server runs the voice pipeline and drives both displays.

```
Chest page (laptop touchscreen, Chrome)
  standby mic ──/ws/wake──► local WakeListener (Silero VAD + RMS gate + tiny.en)
                             └─ hears "Hey Cynox" / "Hey Cynobot" + buffers trailing speech
  active mic  ──WebRTC────► RNNoise + CrowdGate ──► Gemini Live (speech-to-speech)
                                  │  observer: THINKING / SPEAKING / captions / cards
                                  ▼
                        StateBus  /ws  ──► Face page (2nd screen)  +  Chest page
                                  ▲
                   data/knowledge.json (IIT facts)
```

**Wake word & crowd filtering:** In standby, a tiny local listener (`faster-whisper tiny.en`, ~75 MB RAM,
gated by Silero VAD and a proximity volume floor) listens for **"Cynox" / "Hey Cynox"** (pronounced *"Sainox"*)
or **"Cynobot" / "Hey Cynobot"** (pronounced *"Sainobot"*). Zero audio goes to Gemini until a wake word is
heard (or someone taps **Tap to talk**). If a visitor asks a question in one breath (*"Hey Cynox, where is the
library?"*), the audio right after the wake word is buffered during handshake and flushed straight into Gemini
Live with no clipped words. During active conversations, RNNoise, a proximity noise gate, crowd-tuned Gemini
VAD, and an optional half-duplex (no-interruptions) toggle keep background chatter from interrupting answers.
The previous Ollama offline fallback is preserved on branch `archive/ollama-offline`.

**All-day sessions:** Gemini context window compression is on, so a session isn't cut off at Google's
15-minute audio limit. Google also closes each connection after ~10 minutes; Pipecat resumes it with a saved handle
(you'll see `Gemini GoAway` in the log).

**Language:** speech is locked to English (`CYNO_LANGUAGES=en-US`). To try Sinhala later, set `CYNO_LANGUAGES=en-US,si-LK`
and relax the "Always reply in English" rule in `cyno/voice.py`.

## Quick install (teammates start here)

Copy the **`cyno-brain` folder** (or clone it). It holds everything, including both screens' pages. Then, with internet on:

| | Install (once, ~15–30 min) | Start the robot |
|---|---|---|
| **Windows** | double-click `setup-windows.bat` | double-click `start-windows.bat` |
| **Mac** | in Terminal: `bash setup-mac.sh` | in Terminal: `bash start-mac.sh` |

The installer handles everything: uv, Python 3.12, all packages (including RNNoise), your Gemini API key
(typed hidden, saved only to `.env`), and the ~75 MB local wake-word listener. It is safe to re-run.
The start script launches the server, then opens the chest and face pages in Chrome.
On the chest page allow the mic once (automatic in kiosk mode), then say **"Hey Cynox"** or tap **Tap to talk**; on the face page press **F** for fullscreen.

**After pulling new code**, double-click `update-windows.bat` (Windows) or run `bash update-mac.sh` (Mac). It installs
any new Python packages in a minute or two; the full `setup-*` is only needed the first time.

**If Start Cyno doesn't bring Cyno up,** the Overview page now says why in one sentence (a missing package, a busy port, a
missing folder); the full output is on the Activity page.

**If Cyno Control won't open:** it now says why. On Windows a message box names the problem (usually a missing
package: run `update-windows.bat`), and the full details are saved in `cyno-control-error.log` in the Cyno folder.

### Cyno Control (the app)

After setup, open **Cyno Control**: double-click `Cyno Control.command` (Mac) or `Cyno Control.bat` (Windows).
It runs everything without a terminal:

- **Overview:** start/stop/restart Cyno; live stats (mode, reply delay, questions heard, sessions & wake-word
  triggers, reconnects, uptime, CPU, memory); the live conversation; and Gemini Live + wake-word status.
- **Knowledge:** teach Cyno without code. **Instructions** are free text added to Cyno's brief (e.g. "Today is
  Open Day…"), plus an editable greeting; they're stored in `data/assistant.json`. **Campus facts** can be added,
  edited, marked confirmed or deleted (stored in `data/knowledge.json`). **Try a question** shows which fact Cyno
  would answer from. All of this applies from the next conversation, with no restart.
  **Answer rules:** *Strict answers* (on by default) makes Cyno use only confirmed facts, never guess
  names, numbers or directions, and say "I'm not sure, please check with the front desk" when facts are missing
  or disagree; it also lowers the model's temperature. *Stay on topic* makes it decline non-IIT questions.
  *Social chat* (on by default) lets Cyno do friendly small talk and clean jokes. It keeps safety limits: no
  politics, religion, romance, insults or personal details, no made-up time, weather or news, and help for upset
  visitors. Campus facts still follow the strict rules. Turn it off for receptionist-only answers.
  The fact editor warns when a new fact overlaps existing ones, which is where contradictions start.
- **Games** (own page in Cyno Control): short games on the chest screen, opened with the Games button or by
  saying "play a game". Brain Riddles, Memory Match, Picture Puzzle and Find Your Degree are tap games and work
  offline; Word Chain is played by voice and is hidden when Cynobot is offline. Each game has an on/off switch,
  plus a master switch. A game ends at the time limit (default 2 minutes) and a tap game closes after 30 seconds
  with no touch. Today's best per game is kept with no names (`data/game_scores.json`). Riddles and the degree
  quiz live in `data/game_content.json`; puzzle pictures are added on the Games page (`data/media/puzzles/`).
  **Cyno Run** (`runner.js`): an endless runner like the browser's dino game. Cynobot rolls along a neon circuit floor;
  tap to jump (hold for higher), swipe down or tap low to duck under drones, and grab batteries (10 points each, plus
  1 point a metre). Easy has 3 lives and starts slow; Normal is one crash and out. While it runs the particle background
  rests and the head screen watches the game, gasps at a crash and shows hearts for a new best today. *Game sounds*
  (on the Games page) switches its little bleeps on or off.
  **A question mid-game:** when a visitor asks Cynobot something during a game, the game steps aside with its clock
  paused, so the answer, card and QR code show. A *Back to …* button brings it back; it also returns by itself 20 seconds
  after the answer, or when the visitor says "back to the game". In Word Chain a single word is a move, not a question.
- **Devices** (Controls page): choose the microphone, speaker and camera Cynobot uses. Press *Find devices* with
  the chest screen open and allow the mic and camera once. Only Cynobot is affected, not the computer's sound
  settings, and it works the same on macOS and Windows (choosing a speaker needs Chrome or Edge).
- **Locked chest screen** (Controls page): set a 4 to 8 digit staff PIN, then *Open locked* opens the chest
  screen in Chrome or Edge kiosk mode: full screen, no close button, tabs or address bar. Staff tap the CYNOBOT
  logo three times, then hold it for 10 seconds (a countdown shows), and enter the PIN to close it (five wrong tries lock the pad for a minute), or use *Unlock and close* in
  Cyno Control. The PIN is stored only as a salted hash in `data/kiosk.json`. A keyboard can still quit a kiosk
  browser (Alt+F4 / Cmd+Q), so don't leave one attached to the robot.
- **Chest screen design:** a particle scene (`particles.js`, plain WebGL, no downloads) sits behind minimal glass:
  a slowly turning 3D brain of about 500 firing neurons when idle (`brain.js`: spikes cascade between neighbours like a live
  brain scan, with a bigger wave every few seconds; it cross-fades with the particles, and the particles rest while it shows),
  a ring that ripples with the visitor's voice, a swirl while thinking, a wave while answering,
  and a line drawing for the topic before its card. Facts pick their drawing automatically, or in the fact editor.
  The home screen has tap shortcuts (Find us, Courses, Apply, Games) that show a fact's card with no conversation.
  *Controls > Displays > Chest background* sets how much it draws (Automatic, Full, Light, Off) and shows the
  frame rate the chest screen reports. Light draws about 300 neurons in the idle brain, Off shows no brain. The other idle
  designs that were considered are kept at `/chest/idle-lab.html`. With no 3D in the browser the page uses a plain background by itself (the idle brain still shows, as it needs no 3D).
  The previous design is kept at `/chest/classic.html`.
- **Face (head screen):** big sparkly eyes with blush, random blinks and glances, and a slow "breath". It listens
  with a head tilt, looks up with "..." while thinking, and its mouth follows Cynobot's voice (the chest page sends
  the loudness as it plays). Moments: heart eyes when a visitor says thank you or pays a compliment, a wink for
  goodbye, surprised-then-happy when a game finishes, a glance down when a card appears, and it dozes off ("z z z")
  when nobody has talked to it for a while, waking with a stretch.
  **Expressions** are glowing shapes swapped in with a quick blink: hearts (thank you), shy arcs with blush (a
  compliment), > < (the visitor laughs), stars ("wow"), a thumbs-up ("good job"), a wink (goodbye), spirals (a crash
  in Cyno Run), "— — ?" (Cynobot isn't sure), sweat drops (Cynobot can't help), drooping eyes (the visitor is sad or
  stressed), a pout (rude words), and ‿ ‿ when dozing. Each moment also pops small shapes in the theme colour (floating hearts, a star burst,
  confetti, "ha", circling stars, a tear, steam puffs), the eyes bounce into the new look, and the frame flashes and glows
  with Cynobot's voice. *Calm face* turns these off. Now and then, with nobody talking, it plays a small idle mood.
  *Eye style* in Cyno Control picks Sparkle rings or Pills. Try every expression at `/face/expressions-test.html`. *Controls > Displays* has a *Calm face* switch
  (no glances, breathing or hops) and *Face dozes off after* (1 to 10 minutes, or never), stored in `data/display.json`.
- **Colours (both screens):** the face and chest screens read their colours from one file,
  `cyno/web/shared/theme.css`, for the Red and the Blue theme: glow colour, text, background glow, glass tint and
  the chest's particle colours. Change a value there and both screens follow, so they always match.
- **Appearance:** Auto / Light / Dark switch at the bottom of the sidebar (remembered on this computer).
- **Controls:** open the chest/face displays, set the face expression and color, tune the **Wake word & crowd filter** live (hands-free wake word on/off, follow-up vs single-turn mode, standby timeout, proximity noise gate with live mic level bar, Silero VAD certainty, RNNoise, crowd-tuned Gemini VAD, and block interruptions while speaking), and simulate a Wi-Fi drop.
- **Settings:** `.env` values, including the Gemini API key (hidden, never shown in full) and local wake-word model (`tiny.en` / `base.en`). Save, then Restart.
- **Activity:** the live server log, with a Problems filter.

Closing the app stops the server it started.

**Never share `.env`** (it holds the API key). Each person uses their own free key from https://aistudio.google.com/apikey.

## Manual setup (what the scripts do)

1. `uv venv --python 3.12 .venv` then `uv pip install --python .venv -r requirements.txt`
2. `.venv/bin/python -m cyno.setup_env` (creates `.env`, asks for the Gemini API key)
3. Run: `.venv/bin/python -m cyno.server`, then open http://localhost:7860/chest/ and http://localhost:7860/face/

On Windows use `.venv\Scripts\python` instead of `.venv/bin/python`.

To rehearse a Wi-Fi drop **mid-conversation**, start with `CYNO_DEBUG=1`, talk to Cyno, then:
`curl -X POST localhost:7860/api/debug/outage -H 'content-type: application/json' -d '{"blocked":true}'`
(`{"blocked":false}` restores it). Within ~5 s a watchdog ends the dead Gemini session and the chest page attempts to reconnect cleanly.

## Edit what Cyno knows

`data/knowledge.json` is read when each conversation starts: both brains get every confirmed fact in
their instructions. Website facts came from iit.ac.lk (each entry has its `source`). Entries with
`"verified": false` are in-building directions copied from the old demo. Confirm them before the demo.

**Chest screen visuals.** A fact can also have a **picture** (a file in `data/media/`, shown across the
chest card) and a **link** (shown as a QR code visitors scan with their phone). Set both in Cyno Control
when editing a fact. The "IIT campuses" fact shows `data/media/main-campus-map.png` (map data
© OpenStreetMap contributors) and a QR code for directions.

**Greeting.** Online, Cyno records its greeting once in the Gemini voice (`data/greeting_cache/`) and
plays that recording to each visitor, because Gemini Live often went silent when asked to greet on its
own. Changing the greeting, voice or model records a new one.

**Visitor left.** If nobody speaks for `CYNO_IDLE_SECS` seconds after Cyno's last words, Cyno hangs up,
clears the chest screen and shows "Tap to talk" again.

## Settings (.env)

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_VOICE` | Aoede | Online voice: Puck, Charon, Kore, Fenrir, Aoede |
| `GEMINI_MODEL` | models/gemini-3.1-flash-live-preview | Online brain. In tests `gemini-3.8-live` often sent an answer's words without its sound; 3.1 Flash spoke every answer |
| `CYNO_LANGUAGES` | en-US | Languages the speech input is hinted to |
| `WAKE_WHISPER_MODEL` | tiny.en | Local wake-word model (`tiny.en` ~75 MB RAM, `base.en` slightly more accurate) |
| `CYNO_IDLE_SECS` | 25 | Default seconds of silence before Cyno returns to standby (`0` = never; also live-tunable in Cyno Control) |

## Operator override

`POST /api/state` with JSON (e.g. `{"expression":"HAPPY"}`) pushes a state to both displays.
