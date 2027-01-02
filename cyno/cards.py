"""How each fact looks on the chest screen (data/cards.json): names, numbers, maps and lists
laid out to be read from a distance, instead of the spoken sentence.

A layout belongs to one exact fact. When staff edit its answer, picture or link, the layout no
longer counts and the screen shows their new version, so the card can never contradict what Cynobot says.

After editing data/cards.json by hand to match changed facts:  python -m cyno.cards
"""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote

from cyno.files import save_json

PATH = Path(__file__).resolve().parent.parent / "data" / "cards.json"
_cache: tuple[int, dict] | None = None

PHONE = re.compile(r"\+?\d[\d ]{7,16}\d")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def fingerprint(entry: dict) -> str:
    """Changes when staff change what the card is about: the answer, picture or link."""
    text = "\n".join([entry["answer"], entry.get("image") or "", entry.get("link") or ""])
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def _load() -> dict:
    global _cache
    try:
        stamp = PATH.stat().st_mtime_ns
        if _cache is None or _cache[0] != stamp:
            _cache = (stamp, json.loads(PATH.read_text(encoding="utf-8")).get("cards", {}))
        return _cache[1]
    except (OSError, ValueError, AttributeError):
        return {}


def directions(place: dict) -> str:
    """Google Maps' documented link for directions: opens the app on a phone."""
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote(place["find"])


def _from_fact(entry: dict) -> dict:
    """A fact with no layout: its text, picture and link, with any phone number or email made easy to copy."""
    answer, link = entry["answer"], entry.get("link")
    rows = [["Phone", m.strip()] for m in PHONE.findall(answer)] + [["Email", m] for m in EMAIL.findall(answer)]
    out = {"text": answer}
    if rows:
        out["rows"] = rows
    if entry.get("image"):
        out["image"] = entry["image"]
    if link:
        out["qr"] = {"data": link, "label": "Scan to send an email" if link.startswith("mailto:") else "Scan with your phone"}
    return out


def view(entry: dict) -> dict:
    """What to draw for this fact. Always works, with or without a layout."""
    if isinstance(entry.get("view"), dict):  # events and rooms bring their own (cyno/campus.py)
        return dict(entry["view"])
    saved = _load().get(entry["id"])
    if not saved or saved.get("for") != fingerprint(entry):
        return _from_fact(entry)
    out = {k: v for k, v in saved.items() if k != "for"}
    if out.get("places"):
        out["places"] = [{**p, "qr": {"data": directions(p), "label": "Scan for directions"}} for p in out["places"]]
    return out


def main():
    """Mark every layout as matching its fact again, listing the ones whose answer had changed."""
    from cyno import knowledge

    data = json.loads(PATH.read_text(encoding="utf-8"))
    for entry in knowledge._load():
        layout = data["cards"].get(entry["id"])
        if layout and layout.get("for") != fingerprint(entry):
            layout["for"] = fingerprint(entry)
            print(f"Updated {entry['id']}. Check the card still says: {entry['answer']}")
    save_json(PATH, data)


if __name__ == "__main__":
    main()
