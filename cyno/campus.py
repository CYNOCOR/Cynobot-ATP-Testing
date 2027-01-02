"""What changes at the campus and how to walk around it: events with dates, and rooms with directions.

- data/events.json   events; each one disappears by itself when it ends
- data/rooms.json    rooms, the steps to them, and the way drawn on a floor plan
- data/media/places/ the floor plan pictures

All are kept on this robot and edited in Cyno Control. Cynobot treats each current event and each
room like a campus fact, so it can talk about them and show their card.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from cyno.files import save_json

DATA = Path(__file__).resolve().parent.parent / "data"
EVENTS_PATH = DATA / "events.json"
ROOMS_PATH = DATA / "rooms.json"
PLANS_DIR = DATA / "media" / "places"
HERE = ZoneInfo("Asia/Colombo")
AHEAD_DAYS = 30  # later events are kept, but not talked about yet
_lock = threading.Lock()
_cache: dict[Path, tuple[int, list[dict]]] = {}


def now() -> datetime:
    return datetime.now(HERE).replace(tzinfo=None)


def _read(path: Path, key: str) -> list[dict]:
    try:
        stamp = path.stat().st_mtime_ns
        if path not in _cache or _cache[path][0] != stamp:
            _cache[path] = (stamp, [x for x in json.loads(path.read_text(encoding="utf-8")).get(key, []) if isinstance(x, dict)])
        return _cache[path][1]
    except (OSError, ValueError, AttributeError):
        return []


def _write(path: Path, key: str, items: list[dict]) -> None:
    save_json(path, {key: items})
    _cache.pop(path, None)


def _slug(text: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "item"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    return name


def _clean(value, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _keywords(value, title: str) -> list[str]:
    from cyno import knowledge

    words = value.split(",") if isinstance(value, str) else (value or [])
    return [w.strip().lower() for w in words if w.strip()] or knowledge.suggest_keywords(title)


# ---- events ----


def _time(text: str, what: str) -> datetime:
    try:
        return datetime.fromisoformat(str(text).strip())
    except ValueError:
        raise ValueError(f"Choose the {what} date and time.") from None


def events() -> list[dict]:
    """Events that are on or still to come, soonest first."""
    t = now().isoformat(timespec="minutes")
    return sorted((e for e in _read(EVENTS_PATH, "events") if e.get("end", "") > t), key=lambda e: e["start"])


def save_event(e: dict) -> dict:
    title, start, end = _clean(e.get("title"), 90), _time(e.get("start"), "start"), _time(e.get("end"), "end")
    if not title:
        raise ValueError("Give the event a name.")
    if end <= start:
        raise ValueError("The event must end after it starts.")
    if end <= now():
        raise ValueError("That event is already over.")
    link = _clean(e.get("link"))
    if link and not re.match(r"https?://", link):
        raise ValueError("The link must start with http:// or https://")
    with _lock:
        # Saving is also when finished events are cleared out of the file.
        kept = [x for x in events() if x["id"] != e.get("id")]
        saved = {
            "id": e.get("id") or _slug(title, {x["id"] for x in kept}), "title": title,
            "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"),
            "place": _clean(e.get("place"), 120), "about": _clean(e.get("about")), "link": link,
        }
        _write(EVENTS_PATH, "events", [*kept, saved])
    return saved


def delete_event(event_id: str) -> None:
    with _lock:
        _write(EVENTS_PATH, "events", [x for x in events() if x["id"] != event_id])


def _clock(t: datetime) -> str:
    return f"{t.hour % 12 or 12}{f':{t.minute:02d}' if t.minute else ''} {'AM' if t.hour < 12 else 'PM'}"


def _day(t: datetime) -> str:
    gap = (t.date() - now().date()).days
    return "today" if gap == 0 else "tomorrow" if gap == 1 else f"{t:%A} {t.day} {t:%B}"


def when(e: dict) -> str:
    """'today, 9 AM to 4:30 PM', or 'Friday 5 February, 9 AM, to Saturday 6 February, 5 PM'."""
    a, b = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
    if a.date() == b.date():
        return f"{_day(a)}, {_clock(a)} to {_clock(b)}"
    return f"{_day(a)}, {_clock(a)}, to {_day(b)}, {_clock(b)}"


def coming() -> list[dict]:
    limit = (now() + timedelta(days=AHEAD_DAYS)).isoformat()
    return [e for e in events() if e["start"] <= limit]


def _first_up(text: str) -> str:
    return text[:1].upper() + text[1:]


def _event_fact(e: dict) -> dict:
    where = f", at {e['place']}" if e.get("place") else ""
    rows = [["When", _first_up(when(e))]] + ([["Where", e["place"]]] if e.get("place") else []) + ([["About", e["about"]]] if e.get("about") else [])
    about = f" {e['about'].rstrip('.')}." if e.get("about") else ""
    return {
        "id": f"event_{e['id']}", "title": e["title"], "icon": "people", "verified": True, "source": "Events in Cyno Control",
        "keywords": [*_keywords("", e["title"]), "event", "events", "happening", "today", "what's on"],
        "answer": f"{e['title']} is {when(e)}{where}.{about}",
        "view": {"rows": rows, **({"qr": {"data": e["link"], "label": "Scan for details"}} if e.get("link") else {})},
    }


def today_card() -> dict | None:
    """The 'Today at IIT' card: what is on today, or else what is next."""
    up = coming()
    if not up:
        return None
    day = now().date().isoformat()
    on = [e for e in up if e["start"][:10] <= day]
    shown = on or up[:4]
    return {
        "id": "today", "title": "Today at IIT" if on else "Coming up at IIT", "icon": "people",
        "body": " ".join(_event_fact(e)["answer"] for e in shown),
        "view": {"events": [{"title": e["title"], "when": _first_up(when(e)), "place": e.get("place", ""), "on": e["start"] <= now().isoformat()} for e in shown[:6]]},
    }


# ---- rooms ----


def rooms() -> list[dict]:
    return sorted(_read(ROOMS_PATH, "rooms"), key=lambda r: r["name"].lower())


def save_room(r: dict) -> dict:
    name = _clean(r.get("name"), 80)
    if not name:
        raise ValueError("Give the room a name.")
    steps = r.get("steps") or []
    steps = [s for s in (_clean(x, 140) for x in (steps.splitlines() if isinstance(steps, str) else steps)) if s][:8]
    building, floor = _clean(r.get("building"), 80), _clean(r.get("floor"), 40)
    plan = Path(str(r.get("plan") or "")).name
    if not (steps or building or floor or plan):
        raise ValueError("Add the floor, the building, the steps or a floor plan, so there is something to show.")
    way = []
    for p in (r.get("way") or []) if plan else []:
        x, y = float(p[0]), float(p[1])
        if 0 <= x <= 1 and 0 <= y <= 1:
            way.append([round(x, 4), round(y, 4)])
    with _lock:
        kept = [x for x in rooms() if x["id"] != r.get("id")]
        saved = {
            "id": r.get("id") or _slug(name, {x["id"] for x in kept}), "name": name, "building": building, "floor": floor,
            "steps": steps, "keywords": _keywords(r.get("keywords"), name), "plan": plan, "way": way[:30],
        }
        _write(ROOMS_PATH, "rooms", [*kept, saved])
    return saved


def delete_room(room_id: str) -> None:
    with _lock:
        _write(ROOMS_PATH, "rooms", [x for x in rooms() if x["id"] != room_id])


def plans() -> list[str]:
    return sorted(p.name for p in PLANS_DIR.glob("*") if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}) if PLANS_DIR.is_dir() else []


def add_plan(source: Path) -> str:
    """Keep a copy of a floor plan, no bigger than the screen needs."""
    from PIL import Image

    if source.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Use a PNG, JPG or WebP picture of the floor plan.")
    PLANS_DIR.mkdir(parents=True, exist_ok=True)
    name = (re.sub(r"[^A-Za-z0-9_-]+", "-", source.stem).strip("-") or "plan") + ".webp"
    with Image.open(source) as im:
        im = im.convert("RGB")
        im.thumbnail((1600, 1600))
        im.save(PLANS_DIR / name, quality=88)
    return name


def floor_sign(floor: str) -> str:
    """'5th Floor' -> '5', 'Ground Floor' -> 'G'. Empty if there is nothing short to show."""
    number = re.search(r"\d+", floor)
    if number:
        return number.group(0)
    first = re.match(r"(ground|basement|mezzanine|roof)", floor.strip(), re.I)
    return first.group(1)[0].upper() if first else ""


def _room_fact(r: dict) -> dict:
    floor, building = r.get("floor", ""), r.get("building", "")
    on = f"on the {floor}" if floor else ""
    spot = " of ".join(x for x in (on, building) if x) if on else (f"in {building}" if building else "")
    answer = f"{r['name']} is {spot}." if spot else f"Here is the way to {r['name']}."
    answer += "".join(f" {s.rstrip('.')}." for s in r.get("steps", []))
    view: dict = {}
    if floor or building:
        view["sign"] = {"floor": floor_sign(floor), "where": floor or building, "building": building if floor else ""}
    if r.get("steps"):
        view["steps"] = r["steps"]
    if r.get("plan") and (PLANS_DIR / r["plan"]).is_file():
        view["plan"] = {"image": f"places/{r['plan']}", "way": r.get("way", [])}
    return {
        "id": f"room_{r['id']}", "title": r["name"], "icon": "pin", "verified": True, "source": "Rooms in Cyno Control",
        "keywords": r["keywords"], "answer": answer, "view": view,
    }


def room_list() -> list[dict]:
    """For the chest screen's 'Rooms' list."""
    return [{"id": f"room_{r['id']}", "name": r["name"], "where": ", ".join(x for x in (r.get("floor"), r.get("building")) if x)} for r in rooms()]


def facts() -> list[dict]:
    """Current events and all rooms, as campus facts."""
    return [*map(_event_fact, coming()), *map(_room_fact, rooms())]
