"""Opens the line to Gemini the moment someone calls Cynobot, instead of when the page's voice link is up.

The chest page needs about a second to set up its microphone link. Gemini needs about the same to
accept a conversation. Doing both at once saves the shorter of the two. An opened line that nobody
uses is closed after a few seconds; it costs nothing, because Gemini only counts what it hears and says.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from dataclasses import dataclass, field

from loguru import logger

KEEP_SECS = 12


class NotUsable(Exception):
    """The early line can't carry this conversation; open a new one."""


@dataclass
class EarlyLine:
    key_index: int
    api_key: str
    prompt: str  # the conversation must use exactly this one: it names the time it was opened
    config: str  # everything else that was agreed with Gemini
    opened_at: float = field(default_factory=time.monotonic)
    session: object | None = None
    failed: bool = False
    _done: asyncio.Event = field(default_factory=asyncio.Event)  # the conversation is over, or never came
    _up: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    expiry: asyncio.Task | None = None

    async def hold(self, client, model: str, config):
        """Keep the connection open until release(). Opened and closed by the same task, as it must be."""
        try:
            async with client.aio.live.connect(model=model, config=config) as session:
                self.session = session
                self._up.set()
                logger.info(f"Gemini line opened early ({time.monotonic() - self.opened_at:.2f}s)")
                await self._done.wait()
        except Exception as e:
            self.failed = True
            logger.info(f"Early Gemini line not available: {type(e).__name__}")
        finally:
            self.session = None
            self._up.set()

    def release(self):
        self._done.set()


_line: EarlyLine | None = None


def same(config) -> str:
    """Two configs that read the same are the same conversation setup."""
    return json.dumps(config.model_dump(mode="json", exclude_none=True), sort_keys=True, default=str)


def put(line: EarlyLine):
    """Offer a line to the next conversation. It closes by itself if none comes."""
    global _line
    drop()
    _line = line

    async def expire():
        await asyncio.sleep(KEEP_SECS)
        if _line is line:
            drop()

    line.expiry = asyncio.create_task(expire())


def waiting() -> EarlyLine | None:
    return _line


def drop():
    global _line
    line, _line = _line, None
    if line:
        line.release()


def take() -> EarlyLine | None:
    """The line for the conversation starting now, or None."""
    global _line
    line, _line = _line, None
    if line is None:
        return None
    if line.failed or time.monotonic() - line.opened_at > KEEP_SECS:
        line.release()
        return None
    return line


@contextlib.asynccontextmanager
async def use(line: EarlyLine, config):
    """The already open session, in place of client.aio.live.connect(). Raises NotUsable if it can't be."""
    try:
        if same(config) != line.config:
            raise NotUsable("the settings changed")
        try:
            await asyncio.wait_for(line._up.wait(), 8)
        except asyncio.TimeoutError:
            pass
        if line.session is None:
            raise NotUsable("the early one did not open")
        yield line.session
    finally:
        line.release()
