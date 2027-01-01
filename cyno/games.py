"""Chest-screen games: settings, content and today's best scores.

- data/games.json         on/off switches and time limit (set in Cyno Control)
- data/game_content.json  riddles and the Find Your Degree quiz (team-editable)
- data/game_scores.json   today's best per game; no names, cleared each day
- data/media/puzzles/     pictures for the picture puzzle (managed in Cyno Control)

Tap games run entirely in the chest page, so they work offline. Word Chain is played
by voice with the online brain and is hidden when Cynobot is offline.
"""

import json
import re
import time
from datetime import date
from pathlib import Path

from cyno.files import save_json

DATA = Path(__file__).resolve().parent.parent / "data"
SETTINGS_PATH = DATA / "games.json"
CONTENT_PATH = DATA / "game_content.json"
SCORES_PATH = DATA / "game_scores.json"
PUZZLE_DIR = DATA / "media" / "puzzles"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

# id -> (title, one-line description, needs the online voice brain)
GAMES = {
    "riddles": ("Brain Riddles", "Five quick riddles. How many can you crack?", False),
    "memory": ("Memory Match", "Remember where each picture is and find every pair.", False),
    "puzzle": ("Picture Puzzle", "Drag the jigsaw pieces back into place.", False),
    "degree": ("Find Your Degree", "Answer a few questions and meet your IIT match.", False),
    "runner": ("Cyno Run", "Run Colombo's coast railway, dodge the trains and find the hidden secrets.", False),
    "wordchain": ("Word Chain", "Play by voice: each word starts with the last letter.", True),
}
# Lower is better for these (moves or seconds); higher is better for the rest.
LOWER_IS_BETTER = {"memory", "puzzle"}

DEFAULT_SETTINGS = {
    "enabled": True,  # master switch
    "games": {g: True for g in GAMES},
    "time_limit_secs": 120,  # one game, then back to receptionist mode
    "idle_secs": 30,  # no touch for this long closes a tap game
    "sound": True,  # little game sound effects (Cyno Run); Cynobot's voice is not affected
}


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_settings() -> dict:
    data = _read(SETTINGS_PATH, {})
    out = {
        "enabled": bool(data.get("enabled", DEFAULT_SETTINGS["enabled"])),
        "games": {g: bool((data.get("games") or {}).get(g, True)) for g in GAMES},
        "sound": bool(data.get("sound", DEFAULT_SETTINGS["sound"])),
    }
    for key, lo, hi in (("time_limit_secs", 30, 900), ("idle_secs", 10, 300)):
        try:
            out[key] = max(lo, min(hi, int(data.get(key, DEFAULT_SETTINGS[key]))))
        except (TypeError, ValueError):
            out[key] = DEFAULT_SETTINGS[key]
    return out


def save_settings(changes: dict) -> dict:
    current = load_settings()
    if "enabled" in changes:
        current["enabled"] = bool(changes["enabled"])
    if "sound" in changes:
        current["sound"] = bool(changes["sound"])
    for g, on in (changes.get("games") or {}).items():
        if g in GAMES:
            current["games"][g] = bool(on)
    for key in ("time_limit_secs", "idle_secs"):
        if key in changes:
            current[key] = changes[key]
    save_json(SETTINGS_PATH, current)
    return load_settings()  # re-read so limits are applied


def enabled_games(online: bool = True) -> list[str]:
    cfg = load_settings()
    if not cfg["enabled"]:
        return []
    return [g for g, (_, _, needs_online) in GAMES.items() if cfg["games"][g] and (online or not needs_online)]


def content() -> dict:
    return _read(CONTENT_PATH, {"riddles": [], "degree": {}})


# ---- picture puzzle images ----


def puzzle_images() -> list[str]:
    """URLs of the puzzle pictures; falls back to the campus photos until some are added."""
    own = sorted(p.name for p in PUZZLE_DIR.glob("*") if p.suffix.lower() in IMAGE_EXTS) if PUZZLE_DIR.is_dir() else []
    if own:
        return [f"/media/puzzles/{n}" for n in own]
    media = PUZZLE_DIR.parent
    photos = sorted(p.name for p in media.glob("*.jpg")) if media.is_dir() else []
    return [f"/media/{n}" for n in photos if "logo" not in n.lower()]


def puzzle_files() -> list[str]:
    return sorted(p.name for p in PUZZLE_DIR.glob("*") if p.suffix.lower() in IMAGE_EXTS) if PUZZLE_DIR.is_dir() else []


def add_puzzle_image(source: Path) -> str:
    import shutil

    if source.suffix.lower() not in IMAGE_EXTS:
        raise ValueError("Use a PNG, JPG or WebP picture.")
    PUZZLE_DIR.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", source.name).strip("-") or "picture" + source.suffix.lower()
    shutil.copyfile(source, PUZZLE_DIR / name)
    return name


def remove_puzzle_image(name: str):
    target = PUZZLE_DIR / Path(name).name  # never outside the puzzles folder
    if target.is_file():
        target.unlink()


# ---- today's best (no names) ----


def best_today() -> dict:
    data = _read(SCORES_PATH, {})
    return data.get("best", {}) if data.get("date") == date.today().isoformat() else {}


def submit_score(game: str, level: str, score: float) -> dict:
    """Record a finished game. Returns {"best": today's best for this game+level, "is_best": bool}."""
    if game not in GAMES:
        raise ValueError("Unknown game")
    score = float(score)
    if not (0 <= score <= 100000):
        raise ValueError("Score out of range")
    key = f"{game}:{re.sub(r'[^a-z0-9]', '', str(level).lower())[:12] or 'any'}"
    best = best_today()
    old = best.get(key)
    better = old is None or (score < old if game in LOWER_IS_BETTER else score > old)
    if better:
        best[key] = score
        save_json(SCORES_PATH, {"date": date.today().isoformat(), "best": best})
    return {"best": best[key], "is_best": better}


# ---- what the chest page needs ----


def _admissions_link() -> str:
    """The QR shown with a Find Your Degree result: the link on the 'How to apply' fact."""
    from cyno import knowledge

    for entry in knowledge._load():
        if entry.get("id") == "admission_process":
            return entry.get("link", "")
    return ""


def _memory_pictures(items: list) -> list[dict]:
    """Memory Match picture cards whose file is really there."""
    media = PUZZLE_DIR.parent
    return [
        {"src": f"/media/{i['image']}", "slice": i.get("slice"), "name": i.get("name", ""), "fact": i.get("fact", "")}
        for i in items
        if isinstance(i, dict) and i.get("image") and ".." not in i["image"] and (media / i["image"]).is_file()
    ]


def public_config(online: bool) -> dict:
    cfg = load_settings()
    live = enabled_games(online)
    data = content()
    return {
        "enabled": bool(live),
        "games": [{"id": g, "title": GAMES[g][0], "about": GAMES[g][1], "voice": GAMES[g][2]} for g in live],
        "time_limit_secs": cfg["time_limit_secs"],
        "idle_secs": cfg["idle_secs"],
        "sound": cfg["sound"],
        "riddles": data.get("riddles", []),
        "degree": data.get("degree", {}),
        "quiz": data.get("quiz", []),
        "memory": _memory_pictures(data.get("memory", [])),
        "puzzle_images": puzzle_images(),
        "admissions_link": _admissions_link(),
        "best": best_today(),
        "lower_is_better": sorted(LOWER_IS_BETTER),
        "ts": int(time.time() * 1000),
    }


# ---- voice: opening, resuming, closing games and playing Word Chain ----

# What a visitor might say -> which screen action to perform ("menu", "resume", "close", or a game id).
_VOICE = [
    # Close / exit the current game back to home/conversation.
    ("close", r"\b(close|exit|quit|leave|end|stop) (the |this |my |our )?(game|games|menu|quiz|puzzle|riddles?|word ?chain|cyno ?run)\b|\b(stop playing|close games|back to home)\b"),
    # Back to a game that was moved aside to answer a question.
    ("resume", r"\b((go |get |bring (it )?|take me )?back to (the |my |our )?(game|riddles?|memory( match)?|puzzle|degree( quiz)?|word ?chain|(cyno|sino|saino) ?run(ner)?)|bring (it|the game) back|bring back (the |my |our )?game|continue (the |my |our )?game|resume( the game)?|unpause|keep playing|carry on playing|let'?s continue)\b"),
    ("wordchain", r"\bword\s?chain\b|\bword game\b"),
    ("degree", r"\b(find (my|your|a) degree|degree (quiz|match|finder|game)|which (degree|course|programme|program) (suits|fits|is (right|best) for)|what should i study)\b"),
    ("riddles", r"\b(riddles?|brain (puzzle|teaser|game)s?)\b"),
    ("memory", r"\b(memory (match|game|cards?)|matching (game|cards?)|flip(ping)? cards?)\b"),
    ("puzzle", r"\b((picture|jigsaw) puzzle|\bpuzzle\b)"),
    # "Cyno" is often heard as Sino, Saino, Psycho, Cyber, Signo, or Cynox.
    ("runner", r"\b((cyno|sino|saino|psycho|cyber|signo|sign o|cynox|sainox)[\s-]?run(ner)?|robot (run|dash|runner|race)|running game|runner game|dino(saur)? game|jump(ing)? game)\b"),
    # Any general request for games opens the games menu.
    ("menu", r"\b(show|open|all|more|other) games\b|\bgames\b|\bpuzzles\b|\b(play|open|show|start|have|any|about|want|a|the|another)\b.{0,25}\bgame\b(?! plan)|\bgame (menu|please|time)\b|\bplay (something|with (me|you))\b"),
]

# What Cynobot ITSELF says when it promises a chest-screen action — safety net so the chest
# NEVER fails to do something Cynobot claimed it just did!
_BOT_OPEN_VERB = r"(?:is |are |'s |now )?(?:open|up|ready|shown|showing|on (?:my|the) (?:chest )?screen|launched|started)"
_BOT_GAME_NAMES = [
    ("wordchain", r"\bword\s?chain\b"),
    ("degree", r"\bfind your degree\b|\bdegree (?:quiz|match)\b"),
    ("riddles", r"\bbrain riddles?\b|\briddles?\b"),
    ("memory", r"\bmemory match\b"),
    ("puzzle", r"\bpicture puzzle\b"),
    ("runner", r"\b(?:cyno|saino|sino)\s?run\b"),
]
_BOT_PROMISED_OPEN = re.compile(
    r"\b(?:is (?:now )?open|it'?s open|open on (?:my|the) (?:chest )?screen|opened .{0,25}on (?:my|the)|"
    r"pulled up|brought up|on my (?:chest )?screen (?:for you|now|right now)|here(?:'s| is) .{0,25}on my)\b",
    re.I,
)
_BOT_PROMISED_MENU = re.compile(
    r"\b(?:games?(?: menu| list)? (?:is|are) (?:now )?(?:open|up|on (?:my|the) (?:chest )?screen)|"
    r"tap one (?:on my|to play)|opened the games|here are (?:the|my) games)\b",
    re.I,
)
_BOT_PROMISED_RESUME = re.compile(
    r"\b(?:back on (?:my|the) (?:chest )?screen|back to (?:your|the) game|resumed (?:your|the) game|brought (?:your|the) game back)\b",
    re.I,
)
_BOT_PROMISED_CLOSE = re.compile(
    r"\b(?:closed the game|exited the game|ended the game|game is closed|back to the home screen)\b",
    re.I,
)


def voice_request(text: str, online: bool = True) -> str | None:
    """'menu', 'resume', 'close', or a game id if the visitor asked for it, else None."""
    live = enabled_games(online)
    if not live:
        return None
    text = " ".join((text or "").lower().split())
    for game, pattern in _VOICE:
        if re.search(pattern, text) and (game in ("menu", "resume", "close") or game in live):
            return game
    return None


def bot_action(text: str, online: bool = True) -> str | None:
    """Detect when Cynobot announced a chest-screen game action so we can guarantee it happened."""
    live = enabled_games(online)
    if not live or not text:
        return None
    t = " ".join(text.lower().split())
    if _BOT_PROMISED_CLOSE.search(t):
        return "close"
    if _BOT_PROMISED_RESUME.search(t):
        return "resume"
    mentioned = [gid for gid, pat in _BOT_GAME_NAMES if gid in live and re.search(pat, t)]
    # If Cynobot named multiple games together ("Brain Riddles, Memory Match, Cyno Run..."), that's the menu.
    if len(mentioned) >= 2 and (_BOT_PROMISED_MENU.search(t) or _BOT_PROMISED_OPEN.search(t)):
        return "menu"
    if len(mentioned) == 1 and _BOT_PROMISED_OPEN.search(t):
        return mentioned[0]
    if _BOT_PROMISED_MENU.search(t):
        return "menu"
    return None


def prompt_block(online: bool = True) -> str:
    """Added to Cynobot's instructions while games are on."""
    live = enabled_games(online)
    if not live:
        return ""
    names = ", ".join(GAMES[g][0] for g in live)
    out = f"""
Games: visitors can play short games on your chest screen: {names}. When a visitor asks to play
a game, asks about games, or asks for one of these by name, the chest screen opens it automatically.
- If they asked about games in general, name the games in one short cheerful sentence and invite them
  to tap one (say the games are open on your chest screen).
- If they asked for one specific game, say that game's exact name is open on your chest screen.
- Tap games are played by touch, so do not try to run them by voice, and do not read out puzzle answers.
- Never claim you opened, resumed or closed a game unless the visitor actually asked for it.
- If a visitor asks a question while a game is open, answer it normally: the screen pauses and moves
  the game aside to show your answer, card and QR code, then returns afterwards. If they ask to go
  back to the game, say it is back on your screen. If they ask to close or stop a game, say you closed the game.
"""
    if "wordchain" in live:
        out += """
Word Chain (strict rules):
- A built-in Word Chain Engine tracks every word, letter and score.
- Whenever you receive a message starting with [SYSTEM - WORD CHAIN ENGINE], speak ONLY the exact
  short reply it tells you to say, warmly and naturally. NEVER change the word, NEVER change the
  letter, NEVER invent extra words, and NEVER claim the visitor said a word that is not in that message.
- If a visitor asks to play Word Chain and no engine message has arrived yet, just say warmly that
  Word Chain is opening on your chest screen.
- Never make up fake/nonsense words, never guess a word if you didn't clearly hear one, and never
  accept a word that starts with the wrong letter.
"""
    return out
