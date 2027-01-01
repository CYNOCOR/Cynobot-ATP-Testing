"""State bus: one shared robot state, pushed to every display over WebSocket.

The face display (cyno/web/face/index.html) and the chest display both
connect to /ws and receive the same CYNO_STATE_UPDATE messages.
"""

import asyncio
import json
import time
from collections import deque

from fastapi import WebSocket
from loguru import logger

DEFAULT_STATE = {
    "theme": "RED",
    "flow_step": "IDLE",
    "expression": "IDLE",
    "eye_x": 0.0,
    "eye_y": 0.0,
    "last_spoken_text": "Say \"Hey Cynox\" or tap the screen to talk.",
    "user_text": "",
    "card": None,  # {"title": str, "body": str} shown on the chest display
    "voice_status": "OFFLINE",  # OFFLINE | CONNECTING | LIVE  (is a Gemini Live session running?)
    "voice_mode": None,  # ONLINE (Gemini Live)
    "session_end": None,  # "idle" | "single_turn" when Cyno returns to standby
    "wake_status": "OFF",  # OFF | LOADING | LISTENING | TRIGGERED
    "wake_last": None,  # {"phrase": str, "ts": int}
    "internet_online": None,  # True | False | None (checking)
    "chest_ui": {"screen": "home", "game_id": None, "minimised": False, "card_title": None, "ack_ts": 0},
    "wordchain": {"active": False, "paused": False, "bot_word": "", "expected_letter": "", "chain": [], "score": 0, "last_feedback": "", "last_heard": "", "status": "idle"},
}


class _Screen:
    """One connected display with its own queue, so a slow or frozen screen can't hold up the others."""

    MAX_WAITING = 40  # every message is the whole state, so an old one can be skipped
    SEND_SECS = 10

    def __init__(self, ws: WebSocket, gone):
        self.ws = ws
        self._waiting: deque[str] = deque(maxlen=self.MAX_WAITING)
        self._more = asyncio.Event()
        self._gone = gone
        self.task = asyncio.create_task(self._send())

    def push(self, payload: str):
        self._waiting.append(payload)
        self._more.set()

    async def _send(self):
        try:
            while True:
                await self._more.wait()
                self._more.clear()
                while self._waiting:
                    await asyncio.wait_for(self.ws.send_text(self._waiting.popleft()), self.SEND_SECS)
        except Exception:
            self._gone(self.ws)
            try:
                await asyncio.wait_for(self.ws.close(), 2)  # the page connects again by itself
            except Exception:
                pass


class StateBus:
    def __init__(self):
        self.state = dict(DEFAULT_STATE)
        self._clients: dict[WebSocket, _Screen] = {}

    def _payload(self, sticky: bool) -> str:
        return json.dumps(
            {
                "type": "CYNO_STATE_UPDATE",
                "state": self.state,
                "speak": False,  # audio comes from the voice pipeline, not browser TTS
                "sticky": sticky,
                "action": None,
                "ts": int(time.time() * 1000),
            }
        )

    async def connect(self, ws: WebSocket):
        await ws.accept()
        screen = self._clients[ws] = _Screen(ws, lambda w: self._clients.pop(w, None))
        screen.push(self._payload(sticky=True))

    def disconnect(self, ws: WebSocket):
        screen = self._clients.pop(ws, None)
        if screen:
            screen.task.cancel()

    def _broadcast(self, payload: str, exclude: WebSocket | None = None):
        for ws, screen in list(self._clients.items()):
            if ws is not exclude:
                screen.push(payload)

    async def update(self, sticky: bool = True, **changes):
        """Merge changes into the state and broadcast if anything changed."""
        if all(self.state.get(k) == v for k, v in changes.items()):
            return
        self.state.update(changes)
        if self._clients:
            self._broadcast(self._payload(sticky))
        logger.debug(f"state -> {changes}")

    # Face moments (hearts, a wink, a laugh...): a one-off expression the head screen shows
    # for a couple of seconds, then it goes back to whatever it was doing.
    MOMENTS = ("love", "surprised", "wink", "shy", "laugh", "sparkle", "dizzy", "confused", "awkward", "sad", "grumpy", "thumbs")

    async def moment(self, name: str):
        if name in self.MOMENTS:
            await self.update(face_moment={"name": name, "id": int(time.time() * 1000)})

    async def relay_level(self, sender: WebSocket, level: float):
        """Cynobot's voice loudness, measured by the chest page as it plays: passed straight to
        the other displays (the face's mouth follows it). Not stored in the state."""
        if len(self._clients) <= 1:
            return
        payload = json.dumps({"type": "CYNO_LEVEL", "v": round(max(0.0, min(1.0, level)), 3)})
        self._broadcast(payload, exclude=sender)
