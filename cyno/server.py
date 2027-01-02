"""Cyno brain server.

  /face/   head display (cyno/web/face)
  /chest/  chest touchscreen: holds the mic/speaker WebRTC link + captions/cards
  /ws      state bus for both displays
  /api/offer  WebRTC signalling for the voice pipeline

Run:  .venv/bin/python -m cyno.server
"""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from loguru import logger

from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from cyno import campus, devices, display, games, greeting, keys, kiosk, knowledge, sync, wake
from cyno.bus import StateBus
from cyno.voice import _make_noise_filter, open_early, run_voice_session

ROOT = Path(__file__).resolve().parent
# The face page ships inside this project, so it is there on every computer the code is
# copied to. (It used to be read from a "Facial Expression Demo" folder beside cyno-brain,
# which a fresh copy on another laptop did not have: the server then failed to start.)
FACE_DIR = ROOT / "web" / "face"
CHEST_DIR = ROOT / "web" / "chest"
SHARED_DIR = ROOT / "web" / "shared"  # theme.css: colours both screens use
WEB_ADMIN_DIR = ROOT.parent / "web-admin"

load_dotenv(ROOT.parent / ".env", override=True)

bus = StateBus()
bus.state["face_frame"] = display.load_frame()  # glow-ring alignment for the head screen
bus.state["chest_scene"] = display.load_scene()  # particle background: auto / full / light / off
bus.state["face_life"] = display.load_life()  # head screen: calm switch and sleep timer
bus.state["face_moment"] = None  # one-off face expression (hearts, wink, surprised)
bus.state["devices"] = devices.load()  # chosen mic / speaker / camera names ("" = default)
bus.state["wake_settings"] = wake.load_settings()  # wake-word + crowd filter settings
webrtc = SmallWebRTCRequestHandler()
_background: set[asyncio.Task] = set()  # keeps short jobs alive until they finish
_hung_up: set[str] = set()  # voice links cancelled by the visitor


def _later(coro):
    """Run something in the background and keep hold of it until it is done."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def _watch_internet():
    """Periodically check real internet connectivity and push changes to displays over StateBus."""
    from cyno.voice import is_online

    while True:
        try:
            # One slow answer is not an outage: ask again before telling everyone.
            online = await is_online(timeout=2.0) or await is_online(timeout=4.0)
            await bus.update(internet_online=online)
        except asyncio.CancelledError:
            return
        except Exception:
            pass
        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    wake.start_preload(bus)  # tiny.en + Silero VAD (~75 MB); server is usable immediately
    asyncio.create_task(greeting.prepare())  # record the online greeting once
    net_task = asyncio.create_task(_watch_internet())
    kiosk.publish_token()  # lets Cyno Control open and close the locked chest screen
    _later(asyncio.to_thread(_make_noise_filter, True))  # first use takes ~2 s: do it now, not with a visitor waiting
    _later(asyncio.to_thread(kiosk.restore_windows, int(os.getenv("PORT", "7860")), os.getenv("CYNO_RESTARTED") == "1"))
    sync.start_worker(bus)  # background Supabase KB/config sync + remote telemetry & commands
    yield
    net_task.cancel()
    await sync.stop_worker()
    kiosk.shutdown_all()  # don't leave wrapped windows or a locked kiosk behind when Cyno stops
    await webrtc.close()


app = FastAPI(title="Cyno Brain", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)

LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", *filter(None, os.getenv("CYNO_ALLOWED_HOSTS", "").replace(" ", "").split(","))}


class LocalOnly:
    """Only this robot's own pages may use the server. A website open in some browser on this computer
    could otherwise send it commands, or listen in through a name that points to this machine."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k: v.decode("latin-1") for k, v in scope["headers"] if k in (b"host", b"origin")}
            host = urlsplit("//" + headers.get(b"host", "")).hostname
            origin = headers.get(b"origin")
            if host not in LOCAL_NAMES or (origin is not None and urlsplit(origin).hostname not in LOCAL_NAMES):
                logger.warning(f"Refused a request from {origin or host}")
                if scope["type"] == "websocket":
                    await receive()
                    return await send({"type": "websocket.close", "code": 1008})
                return await Response("Not allowed", status_code=403)(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(LocalOnly)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await bus.connect(ws)
    try:
        while True:
            text = await ws.receive_text()  # displays mostly listen; the chest also sends its voice level
            if text.startswith('{"type":"LEVEL"'):
                try:
                    await bus.relay_level(ws, float(json.loads(text).get("v", 0)))
                except (ValueError, TypeError):
                    pass
    except WebSocketDisconnect:
        pass
    finally:
        bus.disconnect(ws)


@app.websocket("/ws/wake")
async def ws_wake_endpoint(ws: WebSocket):
    """Standby 16 kHz mono Int16 PCM stream from the chest screen for local wake-word detection."""
    await ws.accept()
    listener = wake.WakeListener()
    if wake.load_settings()["enabled"] and wake.is_ready() and bus.state.get("voice_status") == "OFFLINE":
        await bus.update(wake_status="LISTENING")
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            data = msg.get("bytes")
            if not data:
                continue
            event = await listener.feed(data)
            if event:
                from cyno.stats import stats

                stats.asked(by_wake=True)
                _later(open_early())
                await bus.update(
                    wake_status="TRIGGERED",
                    wake_last={"phrase": event["phrase"], "ts": event["ts"]},
                    expression="GREET",
                )
                await ws.send_text(json.dumps(event))
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug(f"/ws/wake closed: {e}")


@app.post("/api/wake/record")
async def record_wake_clips(body: dict):
    """From Cyno Control: save short clips for a while, to tune the wake word. The chest screen says so."""
    if not kiosk.token_ok(body.get("token", "")):
        return Response("Not allowed", status_code=403)
    until = wake.record_clips(body.get("minutes", 0))
    await bus.update(wake_recording=int(until * 1000) if wake.recording_until() else None)
    return {"ok": True, "until": wake.recording_until()}


@app.get("/api/wake")
async def get_wake():
    return {
        "settings": wake.load_settings(),
        "ready": wake.is_ready(),
        "error": wake.ready_error(),
        "model": wake.wake_model_name(),
        "mic": wake.mic_meter_snapshot(),
    }


@app.post("/api/wake")
async def set_wake(body: dict):
    """Cyno Control: live wake-word, crowd gate, and idle-timeout controls (no restart needed)."""
    cfg = wake.save_settings(body)
    if cfg["enabled"] and not wake.is_ready():
        wake.start_preload(bus)
    changes = {"wake_settings": cfg}
    if bus.state.get("voice_status") == "OFFLINE":
        changes["wake_status"] = "LISTENING" if (cfg["enabled"] and wake.is_ready()) else ("LOADING" if cfg["enabled"] else "OFF")
    await bus.update(**changes)
    return {
        "settings": cfg,
        "ready": wake.is_ready(),
        "error": wake.ready_error(),
        "model": wake.wake_model_name(),
        "mic": wake.mic_meter_snapshot(),
    }


@app.get("/api/wake/mic")
async def get_wake_mic():
    return wake.mic_meter_snapshot()


@app.post("/api/offer")
async def offer(request: SmallWebRTCRequest, background_tasks: BackgroundTasks):
    async def on_connection(connection: SmallWebRTCConnection):
        async def session():
            if connection.pc_id not in _hung_up:  # cancelled before it even began
                await run_voice_session(connection, bus)
            _hung_up.discard(connection.pc_id)

        background_tasks.add_task(session)

    return await webrtc.handle_web_request(request=request, webrtc_connection_callback=on_connection)


@app.post("/api/calling")
async def calling():
    """"Tap to talk" was pressed: get Gemini ready while the page sets up its voice link."""
    from cyno.stats import stats

    stats.asked(by_wake=False)
    _later(open_early())
    return {"ok": True}


@app.post("/api/hangup")
async def hangup(body: dict):
    """The visitor pressed Cancel. A link that never finished connecting would otherwise hold the robot for a minute."""
    connection = webrtc._pcs_map.get(str(body.get("pc_id", "")))
    if connection:
        _hung_up.add(connection.pc_id)
        await connection.disconnect()
    return {"ok": True}


@app.patch("/api/offer")
async def ice_candidate(request: SmallWebRTCPatchRequest):
    await webrtc.handle_patch_request(request)
    return {"status": "success"}


@app.get("/healthz")
async def healthz():
    """For cyno/supervise.py: answering at all is the proof."""
    return {"ok": True}


@app.get("/api/state")
async def get_state():
    return bus.state


@app.get("/api/stats")
async def get_stats():
    from cyno.stats import stats

    return {**stats.snapshot(), "debug": os.getenv("CYNO_DEBUG") == "1"}


@app.get("/api/control-summary")
async def get_control_summary():
    """Single batched endpoint for Cyno Control (replaces 4 separate 1 Hz polls)."""
    from cyno.stats import stats

    return {
        "state": bus.state,
        "stats": {**stats.snapshot(), "debug": os.getenv("CYNO_DEBUG") == "1"},
        "wake": {
            "settings": wake.load_settings(),
            "ready": wake.is_ready(),
            "error": wake.ready_error(),
            "model": wake.wake_model_name(),
            "mic": wake.mic_meter_snapshot(),
        },
        "keys": keys.status_snapshot(),
        "sync": sync.get_status(),
    }


@app.post("/api/state")
async def set_state(changes: dict):
    """Operator override (and testing): merge fields into the display state."""
    await bus.update(**changes)
    return bus.state


if os.getenv("CYNO_DEBUG") == "1":

    @app.post("/api/debug/outage")
    async def debug_outage(body: dict):
        """Rehearse a Wi-Fi drop: {"blocked": true} cuts Gemini, {"blocked": false} restores it."""
        from cyno.voice import is_online, simulate_outage

        blocked = bool(body.get("blocked"))
        await simulate_outage(blocked)
        await bus.update(internet_online=False if blocked else await is_online(timeout=2.0))
        return {"gemini_blocked": blocked}


@app.get("/api/face-frame")
async def get_face_frame():
    return bus.state["face_frame"]


@app.post("/api/face-frame")
async def set_face_frame(frame: dict):
    """Cyno Control's alignment sliders: save and move the face's glow ring live."""
    frame = display.save_frame({**bus.state["face_frame"], **frame})
    await bus.update(face_frame=frame)
    return frame


@app.get("/api/face-life")
async def get_face_life():
    return bus.state["face_life"]


@app.post("/api/face-life")
async def set_face_life(body: dict):
    """Cyno Control: Calm switch and how long before the face dozes off (applies at once)."""
    life = display.save_life({**bus.state["face_life"], **body})
    await bus.update(face_life=life)
    return life


@app.post("/api/chest-scene")
async def set_chest_scene(body: dict):
    """Cyno Control: how much 3D the chest screen draws (applies at once)."""
    try:
        value = display.save_scene(str(body.get("value")))
    except ValueError as e:
        return Response(str(e), status_code=400)
    await bus.update(chest_scene=value)
    return {"value": value}


@app.get("/api/chest-stats")
async def get_chest_stats():
    stats = dict(display.chest_stats)
    if stats:
        stats["age_secs"] = int(time.time() - stats.pop("at", 0))
    return {"scene": bus.state["chest_scene"], "stats": stats}


@app.post("/api/chest-stats")
async def post_chest_stats(body: dict):
    """The chest page reports its own frame rate every few seconds."""
    keep = {k: body[k] for k in ("fps", "particles", "quality", "renderer", "scene", "bench") if k in body}
    display.chest_stats.clear()
    display.chest_stats.update(keep, at=time.time())
    return {"ok": True}


@app.get("/api/cards")
def get_cards():
    """Every card, so the chest screen can fetch their pictures ahead of time."""
    from cyno import assistant

    return [knowledge.card(e) for e in knowledge._entries(assistant.load()["strict"])]


@app.get("/api/campus")
def get_campus():
    """What the home screen offers right now: today's events and the rooms it can guide people to."""
    return {"today": campus.today_card(), "rooms": campus.room_list()}


@app.post("/api/campus/reload")
async def reload_campus():
    """Cyno Control saved an event or a room: the chest screen asks again."""
    await bus.update(campus_rev=int(time.time() * 1000))
    return {"ok": True}


@app.get("/api/card/{fact_id}")
async def get_card(fact_id: str):
    """A fact's chest card, for the tap shortcuts on the home screen (works with no conversation)."""
    from cyno import assistant

    strict = assistant.load()["strict"]
    for entry in knowledge._entries(confirmed_only=strict):
        if entry["id"] == fact_id:
            return knowledge.card(entry)
    return Response("Unknown fact", status_code=404)


# ---- games (chest screen) ----


@app.get("/api/keys")
async def get_keys():
    return keys.status_snapshot()


@app.post("/api/keys/reload")
async def reload_keys():
    """Hot-reload Gemini API keys from .env without restarting the server."""
    keys.reload_from_env()
    return keys.status_snapshot()


@app.post("/api/keys/reset")
async def reset_keys():
    """Clear quota cooldowns so all configured keys can be tried again."""
    keys.reset_cooldowns()
    return keys.status_snapshot()


@app.get("/api/games")
async def get_games():
    from cyno.voice import is_online

    online = keys.has_any_key() and await is_online(1.0)
    return games.public_config(online)


@app.post("/api/games/score")
async def post_game_score(body: dict):
    try:
        result = games.submit_score(str(body.get("game")), str(body.get("level", "")), body.get("score", 0))
        await bus.moment("love" if result.get("is_best") else "surprised")  # hearts for a new best today
        return result
    except (ValueError, TypeError) as e:
        return Response(str(e), status_code=400)


@app.post("/api/games/reload")
async def reload_games():
    """Cyno Control changed the game settings or pictures: tell the chest to re-read them."""
    await bus.update(games_rev=int(time.time() * 1000))
    return {"ok": True}


@app.post("/api/chest-ui")
async def post_chest_ui(body: dict):
    """Chest screen reports its live UI state and acknowledges game_requests so nothing is silently missed."""
    cur = dict(bus.state.get("chest_ui") or {})
    for k in ("screen", "game_id", "minimised", "card_title", "ack_ts"):
        if k in body:
            cur[k] = body[k]
    await bus.update(chest_ui=cur)
    return {"ok": True, "chest_ui": cur}


# ---- deterministic Word Chain endpoints (synced between chest screen and voice pipeline) ----


@app.post("/api/wordchain/start")
async def wordchain_start():
    from cyno.voice import start_wordchain_round

    res = await start_wordchain_round(bus, speak=bus.state.get("voice_status") == "LIVE")
    return res["state"]


@app.post("/api/wordchain/pause")
async def wordchain_pause():
    from cyno.voice import wordchain_session

    wordchain_session.pause()
    state = wordchain_session.snapshot()
    await bus.update(wordchain=state)
    return state


@app.post("/api/wordchain/resume")
async def wordchain_resume():
    from cyno.voice import queue_wordchain_speech, wordchain_session

    res = wordchain_session.resume()
    state = wordchain_session.snapshot()
    await bus.update(wordchain=state)
    if res and bus.state.get("voice_status") == "LIVE":
        await queue_wordchain_speech(res["say"])
    return state


@app.post("/api/wordchain/stop")
async def wordchain_stop():
    from cyno.voice import wordchain_session

    wordchain_session.stop()
    state = wordchain_session.snapshot()
    await bus.update(wordchain=state)
    return state


# ---- mic / speaker / camera choice ----


@app.get("/api/devices")
async def get_devices():
    return {"seen": devices.seen, "chosen": bus.state["devices"]}


@app.post("/api/devices/seen")
async def devices_seen(found: dict):
    """The chest page reports the devices its browser can use."""
    return devices.report(found)


@app.post("/api/devices")
async def set_devices(choice: dict):
    chosen = devices.save(choice)
    await bus.update(devices=chosen)
    return chosen


@app.post("/api/devices/scan")
async def scan_devices():
    """Ask the chest page to look for devices again (it may ask for camera permission once)."""
    await bus.update(device_scan=int(time.time() * 1000))
    return {"ok": True}


# ---- native wrapped displays + locked chest screen (kiosk + PIN) ----


@app.get("/api/kiosk")
async def kiosk_status():
    return {**kiosk.status(), "saved_screens": display.load_screens()}


@app.post("/api/kiosk/open")
async def kiosk_open(body: dict):
    """From Cyno Control: open the chest screen in a locked, full-screen window."""
    if not kiosk.token_ok(body.get("token", "")):
        return Response("Not allowed", status_code=403)
    screens = display.load_screens()
    screen = body.get("screen", screens.get("chest", "auto"))
    try:
        await asyncio.to_thread(kiosk.open_locked, f"http://localhost:{os.getenv('PORT', '7860')}/chest/?kiosk=1", screen)
    except ValueError as e:
        return Response(str(e), status_code=400)
    return {**kiosk.status(), "saved_screens": screens}


@app.post("/api/kiosk/close")
async def kiosk_close(body: dict):
    """From Cyno Control (no PIN needed there)."""
    if not kiosk.token_ok(body.get("token", "")):
        return Response("Not allowed", status_code=403)
    await asyncio.to_thread(kiosk.close)
    return {**kiosk.status(), "saved_screens": display.load_screens()}


@app.post("/api/kiosk/unlock")
async def kiosk_unlock(body: dict):
    """From the PIN pad on the chest screen: the right PIN closes the locked window."""
    result = await asyncio.to_thread(kiosk.check_pin, str(body.get("pin", "")))
    if result["ok"]:
        async def unlock():
            await asyncio.sleep(0.6)  # let the page show "Unlocked" first
            await asyncio.to_thread(kiosk.close)

        _later(unlock())
    return result


@app.get("/api/displays")
async def displays_status(probe: int = 0):
    if probe:
        await asyncio.to_thread(kiosk.query_screens)
    return {**kiosk.status(), "saved_screens": display.load_screens()}


@app.post("/api/displays/open")
async def displays_open(body: dict):
    """Open Chest or Face in our shared low-resource wrapped window host (no browser needed)."""
    if not kiosk.token_ok(body.get("token", "")):
        return Response("Not allowed", status_code=403)
    page = "face" if body.get("page") == "face" else "chest"
    port = os.getenv("PORT", "7860")
    screens = display.load_screens()
    screen = body.get("screen", screens.get(page, "auto"))
    fullscreen = bool(body.get("fullscreen", False))
    st = await asyncio.to_thread(
        kiosk.open_display,
        page,
        f"http://localhost:{port}/{page}/",
        fullscreen,
        screen,
    )
    return {**st, "saved_screens": screens}


@app.post("/api/displays/close")
async def displays_close(body: dict):
    """Close Chest or Face wrapped window without touching the other display."""
    if not kiosk.token_ok(body.get("token", "")):
        return Response("Not allowed", status_code=403)
    page = "face" if body.get("page") == "face" else "chest"
    st = await asyncio.to_thread(kiosk.close_display, page)
    return {**st, "saved_screens": display.load_screens()}


@app.post("/api/displays/screens")
async def displays_set_screens(body: dict):
    """Save preferred monitor index ('auto', '0', '1', ...) for Chest and Face displays."""
    saved = display.save_screens(body)
    return {**kiosk.status(), "saved_screens": saved}


@app.get("/api/sync")
async def get_sync_status():
    return sync.get_status()


@app.post("/api/sync/now")
async def sync_now():
    """Force an immediate bidirectional sync with Supabase."""
    return await sync.trigger_sync()


@app.post("/api/sync/poke")
async def sync_poke():
    """Notify the running sync worker that local Cyno Control edited a file."""
    if sync._worker is not None:
        sync._worker.poke()
    return {"ok": True}


@app.post("/api/greeting/prepare")
async def prepare_greeting():
    """Cyno Control calls this after the greeting is edited."""
    asyncio.create_task(greeting.prepare())
    return {"ok": True}


@app.get("/api/memory/learned")
async def list_learned_memory():
    """List Q&As automatically learned from Gemini fallback for review/approval."""
    from cyno.memory import memory

    return {"entries": memory.list_learned(), "stats": memory.stats()}


@app.post("/api/memory/approve/{entry_id}")
async def approve_learned_memory(entry_id: int):
    """Promote an auto-learned Q&A into curated data/knowledge.json."""
    from cyno.memory import memory

    try:
        stored = memory.approve_to_kb(entry_id)
        if sync._worker is not None:
            sync._worker.poke()
        return {"ok": True, "entry": stored}
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.delete("/api/memory/learned/{entry_id}")
async def delete_learned_memory(entry_id: int):
    """Delete an auto-learned Q&A entry."""
    from cyno.memory import memory

    memory.delete_learned(entry_id)
    return {"ok": True}


@app.get("/api/voice-mode")
async def get_voice_mode(check_llm: bool = False):
    """Current voice engine mode (hybrid vs gemini_live) + live RAM/CPU/TTS health."""
    from cyno import voice_mode

    return voice_mode.health_snapshot(check_llm=check_llm)


@app.post("/api/voice-mode")
async def set_voice_mode(body: dict):
    """Instantly toggle Hybrid Local+Gemini vs Gemini Live Only (no restart needed)."""
    from cyno import voice_mode

    try:
        saved = voice_mode.save(
            mode=body.get("mode"),
            auto_rescue_to_gemini_live=body.get("auto_rescue_to_gemini_live"),
            min_free_ram_gb=body.get("min_free_ram_gb"),
            max_cpu_percent=body.get("max_cpu_percent"),
        )
        return {"ok": True, **voice_mode.health_snapshot(check_llm=False), **saved}
    except ValueError as e:
        raise HTTPException(400, str(e))


@lru_cache(maxsize=64)
def _render_qr_svg(data: str) -> bytes:
    import io

    import segno

    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=10, border=2, dark="#000", light="#fff")
    return buf.getvalue()


@app.get("/api/qr")
async def qr(data: str):
    """QR code (SVG) for a fact's link, made locally so it also works offline."""
    return Response(_render_qr_svg(data), media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.get("/")
async def root():
    return RedirectResponse("/chest/")


app.mount("/face", StaticFiles(directory=FACE_DIR, html=True), name="face")
app.mount("/chest", StaticFiles(directory=CHEST_DIR, html=True), name="chest")
app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")
if WEB_ADMIN_DIR.is_dir():
    app.mount("/admin", StaticFiles(directory=WEB_ADMIN_DIR, html=True), name="admin")
knowledge.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=knowledge.MEDIA_DIR), name="media")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "7860"))
    logger.info(f"Chest display: http://localhost:{port}/chest/   Face display: http://localhost:{port}/face/")
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)
