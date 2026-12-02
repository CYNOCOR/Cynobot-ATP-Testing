"""Deterministic Word Chain engine.

Replaces error-prone LLM rule tracking with exact Python validation:
  - Curated kid-friendly A-Z bot word bank (~500 real everyday English words).
  - Bundled 204k-word English dictionary (data/words_en.txt.gz) for visitor validation
    with safe inflection handling (works identically on macOS and Windows).
  - Never invents words, never hallucinates visitor words, never breaks the
    last-letter -> first-letter rule, never repeats a used word.
  - Cleanly distinguishes a Word Chain move from a mid-game IIT question, hint,
    repeat, game switch, or stop command.
"""

from __future__ import annotations

import gzip
import random
import re
from pathlib import Path

from cyno import games, knowledge

DATA = Path(__file__).resolve().parent.parent / "data"
DICT_PATH = DATA / "words_en.txt.gz"

# Kid-friendly, unmistakable everyday words for Cynobot to pick from (every letter A-Z).
BOT_WORDS: dict[str, list[str]] = {
    "a": ["apple", "anchor", "artist", "autumn", "arrow", "acorn", "animal", "apron", "atlas", "avocado", "astronaut", "almond", "airport", "antler", "amber"],
    "b": ["banana", "bridge", "balloon", "basket", "beacon", "beetle", "blanket", "blossom", "branch", "bread", "bubble", "bucket", "button", "butter", "bicycle"],
    "c": ["castle", "candle", "camera", "carpet", "carrot", "cactus", "canyon", "captain", "circle", "cloud", "clover", "compass", "cookie", "copper", "crystal"],
    "d": ["dragon", "dolphin", "diamond", "desert", "donkey", "drum", "daisy", "dancer", "dinner", "doctor", "drawer", "dream", "droplet", "duck", "dusk"],
    "e": ["eagle", "earth", "echo", "eclipse", "elbow", "elephant", "emerald", "engine", "envelope", "eraser", "evening", "ember", "energy", "elbow", "elm"],
    "f": ["falcon", "feather", "festival", "fiddle", "finger", "firefly", "flower", "flute", "forest", "fountain", "friend", "frog", "fruit", "funnel", "fern"],
    "g": ["garden", "galaxy", "garlic", "gazelle", "gentle", "geyser", "giraffe", "glacier", "glider", "globe", "gloves", "goblin", "gold", "grape", "guitar"],
    "h": ["harbor", "hammer", "hamster", "handle", "harvest", "hat", "hawk", "hazel", "heart", "helmet", "heron", "hill", "honey", "horizon", "house"],
    "i": ["island", "iceberg", "icicle", "idea", "igloo", "iguana", "image", "inch", "indigo", "ink", "insect", "iron", "ivory", "ivy", "iris"],
    "j": ["jacket", "jaguar", "jam", "jar", "jasmine", "jelly", "jester", "jet", "jewel", "jigsaw", "joker", "journey", "jug", "jungle", "juniper"],
    "k": ["kettle", "kangaroo", "kayak", "kernel", "key", "keyboard", "kind", "king", "kitchen", "kite", "kitten", "kiwi", "knight", "knot", "koala"],
    "l": ["lantern", "ladder", "lagoon", "lake", "lamp", "laptop", "laser", "laurel", "leaf", "lemon", "leopard", "letter", "library", "light", "lion", "lotus"],
    "m": ["mango", "magnet", "map", "marble", "market", "meadow", "medal", "melon", "meteor", "mirror", "mitten", "monkey", "moon", "morning", "mountain", "music"],
    "n": ["needle", "napkin", "narwhal", "nature", "nebula", "nectar", "nest", "net", "newt", "nickel", "night", "noodle", "north", "notebook", "nutmeg"],
    "o": ["ocean", "oak", "oar", "oasis", "oatmeal", "octopus", "olive", "onion", "opal", "orange", "orbit", "orchard", "orchid", "origami", "otter", "owl"],
    "p": ["planet", "paddle", "painter", "palace", "panda", "paper", "parrot", "peach", "peacock", "peanut", "pearl", "pebble", "pelican", "pencil", "penguin", "piano"],
    "q": ["queen", "quail", "quartz", "quest", "quiet", "quill", "quilt", "quince", "quiver", "quota", "quote"],
    "r": ["robot", "rabbit", "radar", "radio", "radish", "rainbow", "raisin", "ranger", "raven", "ribbon", "riddle", "ring", "river", "robin", "rocket", "rose"],
    "s": ["silver", "saddle", "safari", "sailor", "salad", "salmon", "sandal", "sapphire", "saturn", "scarf", "school", "scroll", "seal", "shadow", "shell", "star"],
    "t": ["tiger", "table", "tablet", "tadpole", "tailor", "tangerine", "teapot", "temple", "tennis", "thistle", "thunder", "ticket", "timber", "toaster", "tomato", "turtle"],
    "u": ["umbrella", "ukulele", "umpire", "uncle", "unicorn", "uniform", "union", "unit", "universe", "uphill", "urchin", "utensil"],
    "v": ["valley", "vacuum", "valentine", "van", "vanilla", "vase", "vault", "velvet", "velvet", "venture", "veranda", "vessel", "village", "vine", "violet", "violin", "volcano"],
    "w": ["window", "wagon", "walnut", "walrus", "wand", "wasp", "watch", "water", "wave", "weather", "web", "whale", "wheat", "wheel", "whistle", "willow", "winter", "wizard"],
    "x": ["xylophone", "xenon", "xylem"],
    "y": ["yellow", "yacht", "yak", "yam", "yard", "yarn", "yawn", "year", "yeast", "yodel", "yogurt", "yoke", "yolk", "young", "yucca"],
    "z": ["zebra", "zephyr", "zero", "zest", "zigzag", "zinc", "zinnia", "zipper", "zodiac", "zone", "zoo", "zucchini"],
}

OPENING_WORDS = ["robot", "planet", "tiger", "castle", "rocket", "mango", "guitar", "dragon", "lantern", "ocean", "silver", "forest"]

# Letters that are hard for visitors to answer with; prefer bot words not ending in these when possible.
HARD_ENDINGS = set("qxz")

# Never accept rude/unsafe words.
BLOCKLIST = {
    "ass", "arse", "bastard", "bitch", "boob", "boobs", "cock", "crap", "cunt", "damn", "dick",
    "dildo", "douche", "fag", "fuck", "fucker", "fucking", "hell", "horny", "nazi", "nigger",
    "nigga", "nipple", "nude", "orgasm", "penis", "piss", "porn", "prick", "pussy", "rape",
    "retard", "scrotum", "sex", "sexual", "sexy", "shit", "slut", "sperm", "stripper", "suck",
    "suicide", "tit", "tits", "turd", "twat", "vagina", "vulva", "whore", "wank",
}

_DICTIONARY: frozenset[str] | None = None


def _load_dictionary() -> frozenset[str]:
    global _DICTIONARY
    if _DICTIONARY is not None:
        return _DICTIONARY
    words = set()
    if DICT_PATH.is_file():
        with gzip.open(DICT_PATH, "rt", encoding="utf-8") as f:
            for line in f:
                w = line.strip()
                if w:
                    words.add(w)
    for bucket in BOT_WORDS.values():
        words.update(bucket)
    words -= BLOCKLIST
    _DICTIONARY = frozenset(words)
    return _DICTIONARY


def is_valid_word(word: str) -> bool:
    """True if `word` is a clean, real English word."""
    w = word.lower().strip()
    if len(w) < 2 or not w.isalpha() or not w.isascii() or w in BLOCKLIST:
        return False
    d = _load_dictionary()
    if w in d:
        return True
    # Safe regular English inflections so everyday plurals/past/gerunds always pass.
    if len(w) >= 4 and w.endswith("s") and w[:-1] in d:
        return True
    if len(w) >= 5 and w.endswith("es") and w[:-2] in d:
        return True
    if len(w) >= 5 and w.endswith("ies") and (w[:-3] + "y") in d:
        return True
    if len(w) >= 5 and w.endswith("ed") and (w[:-2] in d or w[:-1] in d):
        return True
    if len(w) >= 6 and w.endswith("ing") and (w[:-3] in d or (w[:-3] + "e") in d):
        return True
    if len(w) >= 5 and w.endswith("er") and (w[:-2] in d or w[:-1] in d):
        return True
    if len(w) >= 6 and w.endswith("est") and (w[:-3] in d or w[:-2] in d):
        return True
    return False


# ---- Utterance classification & word extraction --------------------------------------

_STOP_RE = re.compile(
    r"\b(stop( the game| playing)?|quit( the game| playing)?|end( the game)?|close( the game)?|"
    r"exit( the game)?|i give up|give up|i'?m done|done playing|no more|leave the game|back to home)\b",
    re.I,
)
_REPEAT_RE = re.compile(
    r"\b(what('?s| is) (my|the) letter|which letter|what word|repeat( that| please)?|say (that |it )?again|didn'?t hear|pardon)\b",
    re.I,
)
_HINT_RE = re.compile(r"\b(give me a hint|need a hint|any hint|hint please|a hint|clue please|help me)\b", re.I)
_QUESTION_START_RE = re.compile(
    r"^(?:hey\s+(?:cynox|cynobot|sainox|sainobot)[,\s]+)?"
    r"(?:where|what|who|how|when|why|which|can you|could you|do you|does iit|is there|are there|tell me|show me)\b",
    re.I,
)

# Leading/trailing phrases visitors wrap around their chosen word ("my word is tiger please").
_STRIP_PREFIX_RE = re.compile(
    r"^(?:(?:hey|hi|ok|okay|well|so|um+|uh+|hmm+|er+|ah+|oh)[,\s]+)*"
    r"(?:(?:cynox|cynobot|sainox|sainobot)[,\s]+)?"
    r"(?:(?:my word is|the word is|i choose|i pick|i say|i'?ll say|i will say|i'?ll go with|"
    r"how about|what about|let'?s say|let us say|is it|maybe|try|go with|word is|it'?s)\s+)*"
    r"(?:(?:a|an|the)\s+)?",
    re.I,
)
_STRIP_SUFFIX_RE = re.compile(r"(?:\s+(?:please|thanks|thank you|okay|ok|right|yeah|yes|now))+\s*$", re.I)

_FILLER_WORDS = {
    "um", "uh", "uhh", "umm", "hmm", "hm", "er", "ah", "oh", "ok", "okay", "yeah", "yes", "no",
    "well", "so", "like", "please", "thanks", "thank", "you", "my", "word", "is", "the", "a", "an",
    "i", "choose", "pick", "say", "maybe", "about", "how", "what", "it", "its", "this", "that",
    "cynox", "cynobot", "sainox", "sainobot", "hey", "hi", "hello",
}


def extract_candidate_word(text: str, expected_letter: str) -> str:
    """Pull the visitor's actual Word Chain word out of a spoken transcript."""
    cleaned = re.sub(r"[^A-Za-z'\s-]", " ", text or "").strip()
    cleaned = _STRIP_PREFIX_RE.sub("", cleaned).strip()
    cleaned = _STRIP_SUFFIX_RE.sub("", cleaned).strip()
    tokens = [t.strip("'-").lower() for t in cleaned.split() if t.strip("'-")]
    if not tokens:
        return ""
    if len(tokens) == 1:
        tok = tokens[0]
        return "" if tok in {"um", "uh", "uhh", "umm", "hmm", "hm", "er", "ah"} else tok

    # Remove pure filler words when multiple words were spoken ("uh tiger please" -> ["tiger"]).
    content = [t for t in tokens if t not in _FILLER_WORDS]
    pool = content or tokens
    exp = expected_letter.lower()
    # If one of the content words starts with the expected letter, pick it!
    for w in pool:
        if w.startswith(exp) and len(w) >= 2:
            return w
    return pool[0]


def _looks_like_question(text: str, expected_letter: str) -> bool:
    """True when the visitor paused Word Chain to ask an IIT or general question."""
    t = " ".join((text or "").split()).strip()
    words = re.findall(r"[A-Za-z']+", t)
    # A 1-2 word utterance ("library", "apple", "what") is a Word Chain move unless it ends with '?' AND >= 3 words.
    if len(words) < 3:
        return False
    # Phrases like "my word is elephant" or "how about tiger" are Word Chain moves, NOT questions!
    if re.match(r"^(?:my word is|the word is|i choose|i pick|i say|how about|what about|let'?s say)\b", t, re.I):
        return False
    if "?" in t or _QUESTION_START_RE.search(t):
        return True
    # Check if the utterance strongly matches an IIT knowledge fact.
    hits = knowledge.search_scored(t, limit=1)
    if hits and hits[0][0] >= 2:
        return True
    return False


# ---- Stateful Word Chain session -----------------------------------------------------


class WordChainSession:
    """Authoritative server-side Word Chain game state."""

    def __init__(self):
        self.active: bool = False
        self.paused: bool = False
        self.bot_word: str = ""
        self.expected_letter: str = ""
        self.used: set[str] = set()
        self.chain: list[dict] = []  # [{"word": str, "by": "bot"|"me"}]
        self.score: int = 0
        self.last_feedback: str = ""
        self.last_heard: str = ""
        self.status: str = "idle"  # idle | your_turn | paused | ended

    def snapshot(self) -> dict:
        return {
            "active": self.active,
            "paused": self.paused,
            "bot_word": self.bot_word,
            "expected_letter": self.expected_letter,
            "chain": self.chain[-16:],
            "score": self.score,
            "last_feedback": self.last_feedback,
            "last_heard": self.last_heard,
            "status": self.status,
        }

    def start(self) -> dict:
        _load_dictionary()
        word = random.choice(OPENING_WORDS)
        self.active = True
        self.paused = False
        self.bot_word = word
        self.expected_letter = word[-1].upper()
        self.used = {word}
        self.chain = [{"word": word, "by": "bot"}]
        self.score = 0
        self.last_feedback = "Your turn!"
        self.last_heard = ""
        self.status = "your_turn"
        say = f"Let's play Word Chain! My word is {word.capitalize()}. Your letter is {self.expected_letter}."
        return {"kind": "started", "say": say, "bot_word": word, "expected_letter": self.expected_letter, "state": self.snapshot()}

    def pause(self):
        if self.active:
            self.paused = True
            self.status = "paused"

    def resume(self) -> dict | None:
        if not self.active:
            return None
        self.paused = False
        self.status = "your_turn"
        say = f"Back to Word Chain! My last word was {self.bot_word.capitalize()}, so your letter is {self.expected_letter}."
        return {"kind": "resumed", "say": say, "state": self.snapshot()}

    def stop(self) -> dict:
        final_score = self.score
        self.active = False
        self.paused = False
        self.status = "ended"
        plural = "word" if final_score == 1 else "words"
        say = (
            f"Well played! You chained {final_score} {plural} in Word Chain."
            if final_score > 0
            else "Okay, we can play Word Chain another time!"
        )
        return {"kind": "stop", "score": final_score, "say": say, "state": self.snapshot()}

    def _pick_bot_word(self, letter: str) -> str | None:
        l = letter.lower()
        candidates = [w for w in BOT_WORDS.get(l, []) if w not in self.used]
        if candidates:
            # Prefer words that don't end in X, Q, or Z so the game stays fun.
            friendly = [w for w in candidates if w[-1] not in HARD_ENDINGS]
            return random.choice(friendly or candidates)
        # Fallback to the full dictionary if the curated bucket for this letter is exhausted.
        d = _load_dictionary()
        fallback = [w for w in d if w.startswith(l) and 3 <= len(w) <= 8 and w not in self.used and w[-1] not in HARD_ENDINGS]
        if fallback:
            return random.choice(fallback)
        return None

    def _hint_examples(self, letter: str) -> list[str]:
        l = letter.lower()
        pool = [w for w in BOT_WORDS.get(l, []) if w not in self.used]
        random.shuffle(pool)
        return pool[:2]

    def handle_text(self, text: str) -> dict:
        """Process one visitor utterance while Word Chain is active."""
        raw = " ".join((text or "").split()).strip()
        if not self.active:
            return {"kind": "empty", "say": "", "state": self.snapshot()}
        if not raw:
            self.last_feedback = f"Didn't catch that — say a word starting with {self.expected_letter}."
            return {
                "kind": "empty",
                "say": f"Sorry, I didn't catch a word. Say a word starting with {self.expected_letter}.",
                "state": self.snapshot(),
            }

        self.last_heard = raw

        # 1. Stop / quit game
        if _STOP_RE.search(raw):
            return self.stop()

        # 2. Switch to another game or menu
        wanted = games.voice_request(raw, online=True)
        if wanted and wanted not in ("wordchain", "resume"):
            final_score = self.score
            self.active = False
            self.paused = False
            self.status = "ended"
            return {"kind": "switch_game", "switch_to": wanted, "score": final_score, "state": self.snapshot()}

        # 3. Repeat letter / word
        if _REPEAT_RE.search(raw):
            say = f"My word was {self.bot_word.capitalize()}, so your letter is {self.expected_letter}."
            self.last_feedback = f"Letter is {self.expected_letter}"
            return {"kind": "repeat", "say": say, "state": self.snapshot()}

        # 4. Hint
        if _HINT_RE.search(raw):
            ex = self._hint_examples(self.expected_letter)
            if ex:
                say = f"Here's a hint for {self.expected_letter}: you could try {ex[0].capitalize()}!"
            else:
                say = f"Try any everyday English word starting with {self.expected_letter}!"
            self.last_feedback = f"Hint: starts with {self.expected_letter}"
            return {"kind": "hint", "say": say, "state": self.snapshot()}

        # 5. Campus / general question mid-game -> pause Word Chain cleanly
        if _looks_like_question(raw, self.expected_letter):
            self.pause()
            return {"kind": "question", "question": raw, "state": self.snapshot()}

        # 6. Validate candidate Word Chain move
        word = extract_candidate_word(raw, self.expected_letter)
        if not word:
            self.last_feedback = f"Say one word starting with {self.expected_letter}."
            return {
                "kind": "move_invalid",
                "reason": "no_word",
                "say": f"I didn't hear a clear word. Try saying one word starting with {self.expected_letter}.",
                "state": self.snapshot(),
            }

        if word[0].upper() != self.expected_letter:
            self.last_feedback = f"“{word}” starts with {word[0].upper()}, need {self.expected_letter}"
            return {
                "kind": "move_invalid",
                "reason": "wrong_letter",
                "word": word,
                "say": f"{word.capitalize()} starts with {word[0].upper()}, not {self.expected_letter}. Try a word starting with {self.expected_letter}!",
                "state": self.snapshot(),
            }

        if word in self.used:
            self.last_feedback = f"“{word}” was already used!"
            return {
                "kind": "move_invalid",
                "reason": "duplicate",
                "word": word,
                "say": f"We already used {word.capitalize()}! Try a different word starting with {self.expected_letter}.",
                "state": self.snapshot(),
            }

        if not is_valid_word(word):
            self.last_feedback = f"“{word}” isn't a recognised word"
            return {
                "kind": "move_invalid",
                "reason": "not_a_word",
                "word": word,
                "say": f"I didn't recognise {word} as an English word. Try another word starting with {self.expected_letter}!",
                "state": self.snapshot(),
            }

        # Valid move! Record visitor word and pick Cynobot's verified next word.
        self.used.add(word)
        self.chain.append({"word": word, "by": "me"})
        self.score += 1

        next_letter = word[-1].upper()
        bot_word = self._pick_bot_word(next_letter)
        if not bot_word:
            # Extremely rare: visitor stumped the bot!
            final_score = self.score
            self.active = False
            self.status = "ended"
            say = f"{word.capitalize()}! You actually stumped me — you win with {final_score} words!"
            self.last_feedback = "You stumped Cynobot!"
            return {"kind": "stop", "score": final_score, "say": say, "state": self.snapshot()}

        self.used.add(bot_word)
        self.bot_word = bot_word
        self.expected_letter = bot_word[-1].upper()
        self.chain.append({"word": bot_word, "by": "bot"})
        self.last_feedback = f"Accepted “{word}”!"
        say = f"{word.capitalize()}! {bot_word.capitalize()}. Your letter is {self.expected_letter}."
        return {
            "kind": "move_ok",
            "word": word,
            "bot_word": bot_word,
            "expected_letter": self.expected_letter,
            "score": self.score,
            "say": say,
            "state": self.snapshot(),
        }
