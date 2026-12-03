"""State bus: one shared robot state, pushed to every display over WebSocket.

The face display (cyno/web/face/index.html) and the chest display both
connect to /ws and receive the same CYNO_STATE_UPDATE messages.
"""

import asyncio
import json
import time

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


class StateBus:
    def __init__(self):
        self.state = dict(DEFAULT_STATE)
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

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
        self._clients.add(ws)
        await ws.send_text(self._payload(sticky=True))

    def disconnect(self, ws: WebSocket):
        self._clients.discard(ws)

    async def _broadcast(self, payload: str, exclude: WebSocket | None = None):
        async with self._lock:
            targets = [ws for ws in self._clients if ws is not exclude]
            if not targets:
                return
            if len(targets) == 1:
                try:
                    await targets[0].send_text(payload)
                except Exception:
                    self._clients.discard(targets[0])
                return
            results = await asyncio.gather(*(ws.send_text(payload) for ws in targets), return_exceptions=True)
            for ws, res in zip(targets, results):
                if isinstance(res, Exception):
                    self._clients.discard(ws)

    async def update(self, sticky: bool = True, **changes):
        """Merge changes into the state and broadcast if anything changed."""
        if all(self.state.get(k) == v for k, v in changes.items()):
            return
        self.state.update(changes)
        if self._clients:
            await self._broadcast(self._payload(sticky))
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
        await self._broadcast(payload, exclude=sender)
