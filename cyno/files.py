"""Saving settings safely. The robot can lose power at any moment: a file is written beside the old
one and then swapped in, so there is always a whole file, never half of one."""

import json
import os
from pathlib import Path


def save_text(path: Path, text: str, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # Private files (keys, tokens, the PIN) are readable only by the robot's own user, from the start.
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644), "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save_json(path: Path, data, private: bool = False) -> None:
    save_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", private)
