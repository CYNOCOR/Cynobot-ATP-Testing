# Cynobot (`cyno-brain`)

[![CI Tests](https://github.com/CYNOCOR/Cynobot-ATP-Testing/actions/workflows/ci.yml/badge.svg)](https://github.com/CYNOCOR/Cynobot-ATP-Testing/actions/workflows/ci.yml)
[![Build & Release Desktop Apps](https://github.com/CYNOCOR/Cynobot-ATP-Testing/actions/workflows/release.yml/badge.svg)](https://github.com/CYNOCOR/Cynobot-ATP-Testing/actions/workflows/release.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![Pipecat 1.15](https://img.shields.io/badge/Pipecat-1.15.0-purple)
![Gemini Live](https://img.shields.io/badge/Voice-Gemini%20Live%20HD-orange)

**Cynobot** (built by **Cynocor**) is the interactive receptionist robot brain for the **Informatics Institute of Technology (IIT)**. A single Python server powers real-time bidirectional voice conversations via **Google Gemini Live**, local hands-free wake-word detection and crowd noise filtering, a deterministic **Word Chain** engine, interactive touchscreen games, a **Cyno Control** desktop operator app, and synchronized dual displays (Chest Touchscreen + Head/Face Display).

---

## Interface & App Screenshots

### Robot Displays (Chest Touchscreen & Head/Face Screen)
| Chest Display — Hands-Free Standby (`/chest/`) | Head / Face Display (`/face/`) |
|---|---|
| ![Chest Display Standby](docs/screenshots/chest-home.png) | ![Face Display](docs/screenshots/face-display.png) |

### Cyno Control Desktop App (`pywebview`)
| Overview Dashboard & Live Telemetry | Live Wake-Word & Crowd Filter Calibration |
|---|---|
| ![Cyno Control Overview](docs/screenshots/control-overview.png) | ![Cyno Control Crowd Filter](docs/screenshots/control-crowd.png) |

| Settings — Unlimited Backup API Keys (Auto-Failover) & 30 Google HD Voices |
|---|
| ![Cyno Control Settings](docs/screenshots/control-settings.png) |

---

## System Architecture

```mermaid
flowchart LR
    subgraph Chest["Chest Touchscreen (Chrome / Kiosk)"]
        MIC["Browser Mic<br/>(WebRTC AEC + NS)"]
        SPK["Speaker + Glass UI<br/>(Cards, QR, Games)"]
    end

    subgraph Standby["Standby Wake-Word Engine (cyno/wake.py)"]
        WSW["/ws/wake<br/>16 kHz PCM"]
        VAD["RMS Proximity Gate<br/>+ Silero VAD"]
        WSP["faster-whisper tiny.en<br/>(~75 MB · 'Cynox' / 'Cynobot')"]
        RING["3.2 s Ring Buffer<br/>+ Handoff Buffer"]
    end

    subgraph Active["Active Voice Pipeline (cyno/voice.py)"]
        RNN["RNNoiseFilter<br/>(Neural Noise Suppression)"]
        GATE["CrowdGateProcessor<br/>(Proximity Gate + Half-Duplex)"]
        WC["WordChainSession<br/>(204k Dict · Zero Hallucination)"]
        GEM["EnglishGeminiLive<br/>(30 HD Voices · Crowd VAD)"]
        KEYS["Key Failover Pool (cyno/keys.py)<br/>429 Auto-Switch + Token Tracker"]
    end

    subgraph Sync["State & Action Verification"]
        OBS["DisplayObserver<br/>+ Action Verifier (1.2 s Ack)"]
        BUS["StateBus (/ws)"]
        KB["data/knowledge.json<br/>+ data/media/ + QR SVG"]
    end

    MIC -->|"Standby"| WSW --> VAD --> WSP --> RING
    RING -->|"Zero-delay flush"| GATE
    MIC -->|"Active WebRTC (/api/offer)"| RNN --> GATE
    GATE -->|"Normal Chat"| GEM
    GATE -->|"Word Chain Active"| WC -->|"Exact verified line"| GEM
    KEYS <--> GEM
    KB --> GEM
    KB --> OBS
    GEM --> OBS --> BUS
    GEM -->|"24 kHz Audio"| SPK
    BUS --> SPK
    BUS --> FACE["Head / Face Display (/face/)"]
    BUS --> CTRL["Cyno Control App (pywebview)"]
```

---

## Key Features

### 1. Hands-Free Wake Word & Zero-Delay Handoff (`cyno/wake.py`)
- Listens continuously in standby for **`Cynox` / `Hey Cynox`** (pronounced *"Sainox"*) and **`Cynobot` / `Hey Cynobot`** (pronounced *"Sainobot"*), with phonetic matching tailored for local accents and strict negative filtering against false positives.
- Runs locally on CPU using **`faster-whisper tiny.en`** (~75 MB RAM, ~150 ms inference) gated by **Silero VAD** and a **proximity RMS loudness floor** — zero audio is sent to Gemini until a wake word is spoken (or a visitor taps **Tap to talk**).
- Uses a **3.2-second rolling PCM ring buffer + handoff buffer** so single-breath requests (*"Hey Cynox, where is the library?"*) flush seamlessly into Gemini Live with zero clipped syllables. Wake-only triggers (*"Hey Cynox"*) play an instant cached Gemini-voice greeting.

### 2. Multi-Layer Crowd Noise Filtering (`cyno/voice.py`, `cyno/control/ui.html`)
- **Browser WebRTC AEC + Noise Suppression** (prevents speaker feedback).
- **Server-Side Neural Noise Suppression (`RNNoiseFilter`)** via `pipecat-ai[rnnoise]`.
- **Proximity RMS Noise Gate** with a **live Mic Level vs. Gate calibration meter** in Cyno Control.
- **Crowd-Tuned Gemini Live VAD** (`START_SENSITIVITY_LOW`, `END_SENSITIVITY_HIGH`) and an optional **Half-Duplex (Block Interruptions While Speaking)** toggle for loud/echoey venues.
- Configurable **Follow-up vs. Strict Single-Turn Mode** and live-tunable **Standby Idle Timeout** (`idle_secs`, default `25 s`) without restarting the server.

### 3. Unlimited Gemini API Key Failover & Daily Usage Tracking (`cyno/keys.py`)
- Store a primary key (`GOOGLE_API_KEY`) plus **unlimited backup keys** (`GOOGLE_API_KEYS`) in `.env` (gitignored).
- Automatically detects `429 RESOURCE_EXHAUSTED` / quota or invalid-key errors, puts the exhausted key on cooldown, switches to the next healthy key, and reconnects cleanly.
- Add, remove, or reset keys **live from Cyno Control → Settings** with zero server restart.
- Tracks daily sessions, turns, and exact Gemini `usage_metadata` tokens per key in `data/usage.json` (gitignored, stored only by masked hint).

### 4. 30 Google HD Native Audio Voices + Custom Voice Hook
- All **30 Google Gemini Live HD Native Audio voices** (with style/gender descriptions) are selectable in **Cyno Control → Settings → Voice** (`Aoede`, `Sulafat`, `Zephyr`, `Puck`, `Achird`, `Kore`, `Charon`, `Fenrir`, etc.).
- Future-ready `ReplicatedVoiceConfig` hook (`CUSTOM_VOICE_SAMPLE` + `CUSTOM_VOICE_CONSENT` 24 kHz WAV clips) wired into `EnglishGeminiLive`.

### 5. Deterministic Word Chain & Interactive Chest Games (`cyno/wordchain.py`, `cyno/games.py`, `cyno/web/chest/games.js`)
- **Zero-Hallucination Word Chain**: Server-side Python engine backed by a bundled 204k kid-safe English dictionary (`data/words_en.txt.gz`) and curated A–Z everyday bot word bank. Captures visitor moves locally via Silero VAD + `tiny.en`, validates starting letter, duplicates, and real English words, updates `state.wordchain`, and drives Gemini Live to speak the exact verified reply. Supports `"hint"`, `"repeat"`, `"stop"`, game switching, and mid-game campus questions.
- **5 Touch Games**: Brain Riddles, Memory Match, Picture Puzzle, Find Your Degree quiz, and **Cyno Run** (`run3d/`, a 3D run along Colombo's coast railway with hidden Sri Lanka, IIT and Cynocor secrets; `runner.js` is the flat fallback for screens without WebGL).
- **Action Verifier & Live Chest UI Tracker**: `POST /api/chest-ui` acknowledges every `game_request` (with a 1.2 s retry watchdog), full-turn `games.voice_request()` handles split transcripts, and `games.bot_action()` + `SCREEN_PROMISE_RE` guarantee that whenever Cynobot says it opened/resumed/closed a game or showed a map/QR card, the chest screen executes it.

### 6. Dual Displays, Zero-Browser Wrapped Windows & Knowledge Base
- **Native Wrapped Display Host (`cyno/window.py`)**: Across **Windows, macOS, and Debian/Linux**, Cynobot runs both **Chest** and **Face** inside a **single shared low-RAM native window process** — zero external Chrome/Edge/Firefox required, sharing one GPU/network engine, capping JS heap & RAM HTTP cache, auto-granting localhost mic/camera permissions, supporting per-app speaker selection (`setSinkId`), multi-monitor placement, and true locked fullscreen kiosk mode (blocking Alt+F4 / close until unlocked by staff PIN or Cyno Control).
- **Chest Screen (`/chest/`)**: 3D firing-neuron idle brain (`brain.js`), WebGL audio-reactive particles (`particles.js`), floating glass info cards with local SVG QR codes (`/api/qr`) and campus media (`/media/`), plus kiosk mode locked behind a salted-hash staff PIN (`cyno/kiosk.py`).
- **Face Screen (`/face/`)**: Glowing animated eyes (Sparkle Rings or Pills), mouth synced to live voice level, contextual emotion moments (hearts, wink, laugh, sparkle, thumbs-up, dizzy, confused, grumpy), and automatic dozing/waking.
- **Editable Knowledge Base (`data/knowledge.json`) & Cloud Sync (`cyno/sync.py`, `web-admin/`)**: Manage confirmed IIT facts, pictures, QR links, persona guardrails, games, live controls, and write-only backup API keys either locally in **Cyno Control** or from anywhere on the web via **Cyno Cloud Control** (`web-admin/`, backed by Supabase Postgres + Storage + Realtime with `master` / `client_admin` / `editor` / `operator` roles and multi-robot fleet support).

---

## Project Structure

```text
cyno-brain/
├── .github/workflows/
│   ├── ci.yml                  # Automated Python, Word Chain, Wake-Word, Key-Pool & JS tests
│   └── release.yml             # Automated Windows (.exe) & macOS (.app) PyInstaller Releases
├── packaging/
│   └── cyno.spec               # Cross-platform PyInstaller standalone app spec
├── docs/screenshots/           # Live UI & app screenshots embedded in README
├── cyno/
│   ├── server.py               # FastAPI server, WebRTC /api/offer, /ws, /ws/wake, REST APIs
│   ├── voice.py                # Pipecat + Gemini Live pipeline, RNNoise, CrowdGate, Action Verifier
│   ├── wake.py                 # Local wake-word engine (tiny.en + Silero VAD + RMS gate + ring buffer)
│   ├── wordchain.py            # Deterministic Word Chain engine + A-Z bot word bank + validator
│   ├── keys.py                 # Unlimited Gemini API key failover pool + daily token tracker
│   ├── games.py                # Games config, voice/bot action matchers, scores & prompts
│   ├── knowledge.py            # Editable IIT knowledge base, card/QR picker & overlap checker
│   ├── assistant.py            # Greeting, custom instructions, strict/social rules & temperature
│   ├── greeting.py             # Cached Gemini-voice greeting recorder (uses key failover pool)
│   ├── bus.py                  # Shared WebSocket StateBus for Chest, Face & Control displays
│   ├── campus.py               # Events that expire, rooms and floor plans (edited in Cyno Control)
│   ├── questions.py            # Questions Cynobot could not answer, for the team
│   ├── early.py                # Opens the Gemini line at the wake word
│   ├── cards.py                # What each fact's chest card shows (data/cards.json)
│   ├── supervise.py            # Restarts the server after a crash or freeze (used by start-linux.sh / start-mac.sh)
│   ├── display.py              # Face alignment frame, calm/sleep life & chest 3D scene settings
│   ├── devices.py              # Per-browser mic / speaker / camera selection
│   ├── kiosk.py                # Locked Chrome/Edge kiosk launcher with salted-hash PIN
│   ├── stats.py                # Runtime session, turn, wake-trigger & latency telemetry
│   ├── setup_env.py            # Interactive .env bootstrap helper
│   ├── control/
│   │   ├── __main__.py         # Cyno Control entry point (+ frozen --server mode)
│   │   ├── app.py              # PyWebView desktop backend (server lifecycle, live controls, keys)
│   │   ├── ui.html             # Cyno Control desktop UI (Overview, Knowledge, Games, Controls, Settings, Activity)
│   │   ├── envfile.py          # Comment-preserving .env reader/writer
│   │   ├── install_icons.py    # Desktop shortcut & icon installer (macOS / Windows)
│   │   └── assets/             # Cynocor icons & wordmarks
│   └── web/
│       ├── chest/              # Chest touchscreen UI (index.html, games.js, run3d/, runner.js, brain.js, particles.js, devices.js, kiosk.js)
│       ├── face/               # Head display UI (index.html, expressions-test.html)
│       └── shared/theme.css    # Unified Red / Blue neon theme shared by both screens
├── data/
│   ├── knowledge.json          # IIT facts, keywords, pictures & QR links
│   ├── cards.json              # Card layouts: maps, people, lists. After changing a fact: python -m cyno.cards
│   ├── assistant.json          # Greeting, team instructions & answer rules
│   ├── game_content.json       # Brain Riddles & Find Your Degree quiz content
│   ├── words_en.txt.gz         # Bundled 204k kid-safe English dictionary for Word Chain
│   └── media/                  # Campus photos, maps & puzzle pictures
├── requirements.txt            # Python 3.12 dependencies (Pipecat, RNNoise, Whisper, FastAPI, PyWebView)
├── setup-mac.sh / setup-windows.bat & .ps1
├── start-mac.sh / start-windows.bat & .ps1
├── update-mac.sh / update-windows.bat
└── Cyno Control.command / Cyno Control.bat
```

---

## Quick Start

### Option 1: Download Prebuilt Desktop App (GitHub Releases)
1. Go to the repository's **Releases** tab and download **`CynoControl-Windows.zip`** (Windows) or **`CynoControl-macOS.zip`** (macOS).
2. Extract and open **`Cyno Control.exe`** (Windows) or **`Cyno Control.app`** (macOS).
3. Go to **Settings → Online · Gemini**, paste your Gemini API key (and any backup keys), click **Save**, then click **Start Cyno** on the Overview page.

### Option 2: Run from Source (Recommended for Development)

| Platform | First-Time Setup | Start Cyno | After `git pull` |
|---|---|---|---|
| **Debian / Linux** | `bash setup-linux.sh` | Open **Cyno Control** from Desktop/App Menu (or `bash start-linux.sh` / `bash start-linux.sh --kiosk`) | `bash update-linux.sh` |
| **macOS** | `bash setup-mac.sh` | Double-click `Cyno Control.command` (or `bash start-mac.sh`) | `bash update-mac.sh` |
| **Windows** | Double-click `setup-windows.bat` | Double-click `Cyno Control.bat` (or `start-windows.bat`) | Double-click `update-windows.bat` |

For unattended Debian XFCE robot laptops (8 GB RAM `zram` swap, disabled screen sleep, auto-start on login), run `bash packaging/install-linux-appliance.sh` once after `setup-linux.sh`.

Get a free Gemini API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). Never commit `.env`.

---

## API & WebSocket Endpoints

| Endpoint | Type | Purpose |
|---|---|---|
| `/chest/` · `/face/` | Static HTML | Chest touchscreen display & Head/Face display |
| `/ws` | WebSocket | Shared `StateBus` pushing live expressions, captions, cards, wake & game state |
| `/ws/wake` | WebSocket | Standby 16 kHz Int16 PCM audio stream for local wake-word detection |
| `/api/offer` | `POST` / `PATCH` | WebRTC SDP & ICE signalling for the active Pipecat voice pipeline |
| `/api/wake` · `/api/wake/mic` | `GET` / `POST` | Live wake-word, crowd noise gate, idle timeout & real-time mic RMS meter |
| `/api/keys` · `/api/keys/reload` · `/api/keys/reset` | `GET` / `POST` | Multi-key pool status, daily token usage, hot-reload from `.env` & cooldown reset |
| `/api/chest-ui` | `POST` | Live chest screen state reporting & `game_request` acknowledgement |
| `/api/wordchain/{start,pause,resume,stop}` | `POST` | Authoritative server-side Word Chain lifecycle controls |
| `/api/games` · `/api/games/score` | `GET` / `POST` | Games configuration, puzzle images & daily high scores |
| `/api/qr?data=...` | `GET` | Local SVG QR code generator (works offline) |
| `/api/kiosk/{open,close,unlock}` | `POST` | Staff-PIN locked Chrome/Edge kiosk window management |

---

## Environment Variables (`.env`)

| Variable | Default | Description |
|---|---|---|
| `GOOGLE_API_KEY` | *(required)* | Primary Gemini API key (Key #1) |
| `GOOGLE_API_KEYS` | *(optional)* | Comma-separated backup Gemini API keys for automatic `429` failover |
| `GEMINI_VOICE` | `Aoede` | Any of Google's 30 HD Native Audio prebuilt voices |
| `GEMINI_MODEL` | `models/gemini-3.1-flash-live-preview` | Gemini Live speech-to-speech model |
| `CYNO_LANGUAGES` | `en-US` | Speech transcription language hints (e.g. `en-US,si-LK`) |
| `WAKE_WHISPER_MODEL` | `tiny.en` | Local standby wake-word model (`tiny.en` ~75 MB RAM or `base.en`) |
| `CYNO_IDLE_SECS` | `25` | Default silence timeout before returning to standby (also live-tunable in Cyno Control) |
| `PORT` | `7860` | Local HTTP/WebSocket server port |
| `CUSTOM_VOICE_SAMPLE` / `CUSTOM_VOICE_CONSENT` | *(optional)* | Paths to 24 kHz WAV clips for future `ReplicatedVoiceConfig` custom voice |

---

## Demo-Day Crowd Calibration Checklist
1. Open **Cyno Control → Controls → Wake word & crowd filter** with the chest screen open.
2. Watch the **live mic level bar** while the room has normal background chatter, then drag **Crowd noise gate (proximity)** just above the ambient room noise level so only someone standing in front of Cynobot turns the bar blue.
3. Keep **Neural noise suppression (RNNoise)** and **Crowd-tuned Gemini VAD** enabled; if the hall is very echoey or loud, turn on **Block interruptions while speaking**.
4. Add 2–3 backup keys in **Settings → Backup API keys** so Cynobot runs uninterrupted all day.

---

## Branches & CI/CD Automation
- **`main`**: Production Gemini Live-only brain with wake word, crowd filtering, deterministic Word Chain, action verifier, 30 HD voices, and multi-key failover.
- **`archive/ollama-offline`**: Preserved snapshot of the earlier Whisper + Ollama (`llama3.2:3b`) + Kokoro local offline fallback.
- **GitHub Actions**:
  - **CI Tests** (`.github/workflows/ci.yml`) runs automatically on every push/PR to `main`.
  - **Build & Release Desktop Apps** (`.github/workflows/release.yml`) runs on version tags (`git tag v1.0.0 && git push origin v1.0.0`) or manually from the **Actions** tab to build and publish standalone **Windows (`CynoControl-Windows.zip`)** and **macOS (`CynoControl-macOS.zip`)** apps to **GitHub Releases**.
