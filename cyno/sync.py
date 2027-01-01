"""Cloud Knowledge Base & Remote Controller Sync Engine (Supabase).

Keeps Cynobot 100% local-first during live conversations (zero added voice latency,
works offline if campus Wi-Fi drops) while staying synchronized with the Cloud Web
Admin Dashboard via:
  1. Instant Realtime Broadcast / Postgres wakeup (< 300 ms after an admin clicks Save)
  2. Periodic lightweight revision check & telemetry heartbeat (fallback if WS drops)
  3. Local outbox queue so edits made in the desktop Cyno Control app also sync upstream
  4. Write-only remote command execution (kiosk unlock, live controls, backup API keys)

CLI:
    .venv/bin/python -m cyno.sync --seed    # Upload local KB, configs & media to Supabase
    .venv/bin/python -m cyno.sync --pull    # Pull latest KB, configs & media from Supabase
    .venv/bin/python -m cyno.sync --status  # Check cloud connection & revision
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import mimetypes
import os
import platform
import re
import time
from pathlib import Path
from typing import Any

import httpx
import psutil
from loguru import logger

from cyno import assistant, display, games, greeting, keys, kiosk, knowledge, wake
from cyno.control import envfile

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATE_PATH = DATA / "sync_state.json"
OUTBOX_PATH = DATA / "sync_outbox.json"


def _clean_url(url: str) -> str:
    return (url or "").strip().rstrip("/")


def load_cloud_config() -> dict[str, Any]:
    env = envfile.read()
    url = _clean_url(os.getenv("SUPABASE_URL") or env.get("SUPABASE_URL", ""))
    key = (os.getenv("SUPABASE_KEY") or env.get("SUPABASE_KEY", "")).strip()
    robot_id = (os.getenv("CYNO_ROBOT_ID") or env.get("CYNO_ROBOT_ID") or "iit-main").strip().lower()
    token = (os.getenv("CYNO_ROBOT_TOKEN") or env.get("CYNO_ROBOT_TOKEN", "")).strip()
    # Quota-saver defaults:
    #   CYNO_SYNC_MODE=kb_only  -> syncs Knowledge Base + card media only (skips continuous telemetry writes)
    #   CYNO_SYNC_AUTO=0        -> pauses background polling & Realtime WS; syncs KB on startup, local edit, or Sync Now
    # Set CYNO_SYNC_MODE=full and CYNO_SYNC_AUTO=1 in .env to re-enable live telemetry & Realtime push.
    mode = (os.getenv("CYNO_SYNC_MODE") or env.get("CYNO_SYNC_MODE") or "kb_only").strip().lower()
    if mode not in ("kb_only", "full", "paused"):
        mode = "kb_only"
    auto_raw = (os.getenv("CYNO_SYNC_AUTO") or env.get("CYNO_SYNC_AUTO") or "0").strip().lower()
    auto_sync = auto_raw in ("1", "true", "yes", "on")
    try:
        interval = max(30, min(3600, int(os.getenv("CYNO_SYNC_INTERVAL_SECS") or env.get("CYNO_SYNC_INTERVAL_SECS") or 300)))
    except ValueError:
        interval = 300
    configured = bool(url.startswith("https://") and key and robot_id and len(token) >= 16)
    return {
        "configured": configured,
        "url": url,
        "key": key,
        "robot_id": robot_id,
        "token": token,
        "token_hint": f"…{token[-4:]}" if len(token) >= 8 else "",
        "interval_secs": interval,
        "mode": mode,
        "auto_sync": auto_sync,
    }


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_sync_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"robot_id": "", "revision": 0, "last_sync_at": None, "last_error": None}


def _write_sync_state(**updates: Any) -> dict[str, Any]:
    cur = _read_sync_state()
    cur.update(updates)
    _atomic_write_json(STATE_PATH, cur)
    return cur


def _read_outbox() -> dict[str, Any]:
    try:
        data = json.loads(OUTBOX_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"kb": False, "configs": [], "media": []}


def mark_local_dirty(kb: bool = False, config_section: str | None = None, media_item: dict[str, str] | None = None) -> None:
    """Record a local Cyno Control edit so the sync worker pushes it upstream to Supabase."""
    cfg = load_cloud_config()
    if not cfg["configured"]:
        return
    box = _read_outbox()
    if kb:
        box["kb"] = True
    if config_section and config_section not in box["configs"]:
        box["configs"].append(config_section)
    if media_item and media_item not in box["media"]:
        box["media"].append(media_item)
    _atomic_write_json(OUTBOX_PATH, box)
    if _worker is not None:
        _worker.poke()


def _clear_outbox() -> None:
    if OUTBOX_PATH.exists():
        try:
            OUTBOX_PATH.unlink()
        except OSError:
            _atomic_write_json(OUTBOX_PATH, {"kb": False, "configs": [], "media": []})


def _collect_local_configs(sections: list[str] | None = None) -> dict[str, Any]:
    want = set(sections or ("assistant", "games", "game_content", "wake", "display"))
    out: dict[str, Any] = {}
    if "assistant" in want:
        out["assistant"] = assistant.load()
    if "games" in want:
        out["games"] = games.load_settings()
    if "game_content" in want and games.CONTENT_PATH.is_file():
        try:
            out["game_content"] = json.loads(games.CONTENT_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    if "wake" in want:
        out["wake"] = wake.load_settings()
    if "display" in want:
        out["display"] = {
            "face_frame": display.load_frame(),
            "chest_scene": display.load_scene(),
            "face_life": display.load_life(),
            "display_screens": display.load_screens(),
        }
    return out


class CloudSyncClient:
    """Async HTTP client for Supabase RPCs & Storage."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self._http = httpx.AsyncClient(
            timeout=15.0,
            headers={
                "apikey": cfg["key"],
                "Authorization": f"Bearer {cfg['key']}",
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def rpc(self, fn_name: str, params: dict[str, Any]) -> Any:
        r = await self._http.post(f"{self.cfg['url']}/rest/v1/rpc/{fn_name}", json=params)
        if r.status_code >= 400:
            raise RuntimeError(f"RPC {fn_name} failed ({r.status_code}): {r.text[:240]}")
        return r.json() if r.text else {}

    async def upload_media_file(self, kind: str, path: Path) -> dict[str, Any]:
        mime, _ = mimetypes.guess_type(path.name)
        headers = {
            "apikey": self.cfg["key"],
            "Authorization": f"Bearer {self.cfg['key']}",
            "Content-Type": mime or "application/octet-stream",
            "x-robot-id": self.cfg["robot_id"],
            "x-robot-token": self.cfg["token"],
            "x-media-kind": kind,
            "x-media-name": path.name,
        }
        r = await self._http.post(
            f"{self.cfg['url']}/functions/v1/robot-media",
            content=path.read_bytes(),
            headers=headers,
            timeout=40.0,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Media upload failed for {path.name} ({r.status_code}): {r.text[:200]}")
        return r.json()

    async def download_media_file(self, storage_path: str, dest: Path, expected_sha256: str = "") -> bool:
        if dest.is_file() and expected_sha256 and _sha256_file(dest) == expected_sha256:
            return False  # already cached with exact content hash
        url = f"{self.cfg['url']}/storage/v1/object/public/cyno-media/{storage_path.lstrip('/')}"
        r = await self._http.get(url, headers={}, timeout=30.0)
        if r.status_code != 200:
            logger.warning(f"[sync] media download skipped ({r.status_code}): {storage_path}")
            return False
        _atomic_write_bytes(dest, r.content)
        return True


async def seed_to_cloud(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Upload all local KB facts, configs, card images, and puzzle images to Supabase."""
    cfg = cfg or load_cloud_config()
    if not cfg["configured"]:
        raise RuntimeError("Supabase is not configured in .env (need SUPABASE_URL, SUPABASE_KEY, CYNO_ROBOT_TOKEN).")

    client = CloudSyncClient(cfg)
    try:
        uploaded_media: list[dict[str, Any]] = []
        # 1. Card images in data/media/
        if knowledge.MEDIA_DIR.is_dir():
            for name in knowledge.media_files():
                p = knowledge.MEDIA_DIR / name
                if p.is_file():
                    res = await client.upload_media_file("card", p)
                    uploaded_media.append({"kind": "card", "name": name, **res})
        # 2. Puzzle images in data/media/puzzles/
        if games.PUZZLE_DIR.is_dir():
            for name in games.puzzle_files():
                p = games.PUZZLE_DIR / name
                if p.is_file():
                    res = await client.upload_media_file("puzzle", p)
                    uploaded_media.append({"kind": "puzzle", "name": name, **res})

        # 3. Knowledge base + all config sections
        entries = knowledge._load()
        configs = _collect_local_configs()
        res = await client.rpc(
            "robot_push_bundle",
            {
                "p_robot_id": cfg["robot_id"],
                "p_token": cfg["token"],
                "p_entries": entries,
                "p_configs": configs,
                "p_media": None,  # already upserted by robot-media Edge Function
                "p_replace_entries": True,
            },
        )
        rev = int(res.get("revision") or 1)
        _clear_outbox()
        _write_sync_state(
            robot_id=cfg["robot_id"],
            revision=rev,
            last_sync_at=time.time(),
            last_error=None,
        )
        return {
            "ok": True,
            "robot_id": cfg["robot_id"],
            "revision": rev,
            "entries": len(entries),
            "media_uploaded": len(uploaded_media),
        }
    finally:
        await client.close()


class CloudSyncWorker:
    """Background async worker attached to cyno.server lifespan."""

    def __init__(self, bus) -> None:
        self.bus = bus
        self._wake = asyncio.Event()
        self._stop = False
        self._tasks: list[asyncio.Task] = []
        self._watching_until = 0.0
        self._realtime_connected = False
        self._syncing_lock = asyncio.Lock()
        psutil.cpu_percent(None)

    def poke(self, admin_watching: bool = False) -> None:
        if admin_watching:
            self._watching_until = time.time() + 25.0
        self._wake.set()

    def status_snapshot(self) -> dict[str, Any]:
        cfg = load_cloud_config()
        st = _read_sync_state()
        box = _read_outbox()
        dirty = bool(box.get("kb") or box.get("configs") or box.get("media"))
        return {
            "configured": cfg["configured"],
            "url": cfg["url"],
            "robot_id": cfg["robot_id"],
            "token_hint": cfg["token_hint"],
            "interval_secs": cfg["interval_secs"],
            "mode": cfg["mode"],
            "auto_sync": cfg["auto_sync"],
            "realtime": self._realtime_connected,
            "revision": st.get("revision", 0) if st.get("robot_id") == cfg["robot_id"] else 0,
            "last_sync_at": st.get("last_sync_at"),
            "last_error": st.get("last_error"),
            "pending_local": dirty,
        }

    def start(self) -> None:
        self._stop = False
        self._tasks = [
            asyncio.create_task(self._main_loop(), name="cyno-cloud-sync"),
            asyncio.create_task(self._realtime_loop(), name="cyno-cloud-realtime"),
        ]

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()

    async def sync_now(self, force: bool = True) -> dict[str, Any]:
        cfg = load_cloud_config()
        if not cfg["configured"]:
            return {"ok": False, "error": "Cloud sync is not configured in Settings."}
        async with self._syncing_lock:
            client = CloudSyncClient(cfg)
            try:
                await self._flush_outbox(client)
                pulled = await self._pull_and_apply(client, force=force)
                if cfg["mode"] == "full":
                    await self._send_heartbeat(client)
                return {"ok": True, **self.status_snapshot(), "pulled": pulled}
            except Exception as e:
                _write_sync_state(last_error=str(e)[:200])
                return {"ok": False, "error": str(e)}
            finally:
                await client.close()

    async def _flush_outbox(self, client: CloudSyncClient) -> None:
        box = _read_outbox()
        if not (box.get("kb") or box.get("configs") or box.get("media")):
            return
        kb_only = client.cfg.get("mode") == "kb_only"
        for item in box.get("media") or []:
            kind = "puzzle" if item.get("kind") == "puzzle" else "card"
            if kb_only and kind != "card":
                continue
            folder = games.PUZZLE_DIR if kind == "puzzle" else knowledge.MEDIA_DIR
            p = folder / Path(item.get("name", "")).name
            if p.is_file():
                await client.upload_media_file(kind, p)

        entries = knowledge._load() if box.get("kb") else None
        configs = None if kb_only else (_collect_local_configs(box.get("configs")) if box.get("configs") else None)
        if entries is not None or configs is not None:
            res = await client.rpc(
                "robot_push_bundle",
                {
                    "p_robot_id": client.cfg["robot_id"],
                    "p_token": client.cfg["token"],
                    "p_entries": entries,
                    "p_configs": configs,
                    "p_media": None,
                    "p_replace_entries": bool(box.get("kb")),
                },
            )
            _write_sync_state(
                robot_id=client.cfg["robot_id"],
                revision=int(res.get("revision") or 0),
                last_sync_at=time.time(),
                last_error=None,
            )
        _clear_outbox()

    async def _pull_and_apply(self, client: CloudSyncClient, force: bool = False) -> bool:
        st = _read_sync_state()
        local_rev = int(st.get("revision") or 0) if st.get("robot_id") == client.cfg["robot_id"] else 0

        if not force and local_rev > 0:
            chk = await client.rpc(
                "robot_check_revision",
                {"p_robot_id": client.cfg["robot_id"], "p_token": client.cfg["token"]},
            )
            remote_rev = int(chk.get("revision") or 0)
            pending_cmds = int(chk.get("pending_commands") or 0)
            if remote_rev == local_rev and pending_cmds == 0:
                _write_sync_state(last_sync_at=time.time(), last_error=None)
                return False

        bundle = await client.rpc(
            "robot_pull_bundle",
            {"p_robot_id": client.cfg["robot_id"], "p_token": client.cfg["token"]},
        )
        remote_rev = int(bundle.get("revision") or 0)
        entries = bundle.get("entries") or []
        configs = bundle.get("configs") or {}
        media = bundle.get("media") or []
        commands = bundle.get("commands") or []

        # If cloud is brand-new (0 entries & rev <= 1) and local already has IIT KB, auto-seed once!
        if not entries and remote_rev <= 1 and knowledge._load():
            logger.info("[sync] Cloud robot has 0 entries — seeding initial local KB & media to Supabase…")
            await seed_to_cloud(client.cfg)
            return True

        kb_only = client.cfg.get("mode") == "kb_only"
        # 1. Download any new or updated media files first so Chest cards never hit a 404.
        puzzle_changed = False
        keep_puzzles: set[str] = set()
        has_puzzle_manifest = (not kb_only) and any(m.get("kind") == "puzzle" for m in media)
        for m in media:
            kind = m.get("kind")
            if kb_only and kind != "card":
                continue
            name = Path(str(m.get("name") or "")).name
            storage_path = str(m.get("storage_path") or "")
            if not name or not storage_path:
                continue
            dest = (games.PUZZLE_DIR if kind == "puzzle" else knowledge.MEDIA_DIR) / name
            changed = await client.download_media_file(storage_path, dest, str(m.get("sha256") or ""))
            if kind == "puzzle":
                keep_puzzles.add(name)
                puzzle_changed = puzzle_changed or changed
        if has_puzzle_manifest and games.PUZZLE_DIR.is_dir():
            for existing in games.puzzle_files():
                if existing not in keep_puzzles:
                    games.remove_puzzle_image(existing)
                    puzzle_changed = True

        # 2. Apply Knowledge Base atomically
        if entries:
            try:
                cur_kb = json.loads(knowledge.KB_PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cur_kb = {}
            if cur_kb.get("entries") != entries:
                cur_kb["entries"] = entries
                _atomic_write_json(knowledge.KB_PATH, cur_kb)
                logger.info(f"[sync] Knowledge base updated from cloud ({len(entries)} facts, rev #{remote_rev})")

        if kb_only:
            # Commands from the web admin (new API keys, kiosk unlock) work in this mode too.
            if commands:
                await self._execute_commands(client, commands)
            _write_sync_state(
                robot_id=client.cfg["robot_id"],
                revision=remote_rev,
                last_sync_at=time.time(),
                last_error=None,
            )
            return True

        # 3. Apply Config sections + notify live StateBus (full mode only)
        bus_updates: dict[str, Any] = {}
        if isinstance(configs.get("assistant"), dict):
            old_greeting = assistant.load().get("greeting")
            acfg = configs["assistant"]
            assistant.save(
                str(acfg.get("greeting") or ""),
                str(acfg.get("instructions") or ""),
                acfg.get("strict"),
                acfg.get("on_topic"),
                acfg.get("social"),
            )
            if assistant.load().get("greeting") != old_greeting:
                asyncio.create_task(greeting.prepare())

        if isinstance(configs.get("games"), dict):
            old_games = games.load_settings()
            new_games = games.save_settings(configs["games"])
            if new_games != old_games or puzzle_changed:
                bus_updates["games_rev"] = int(time.time() * 1000)
        elif puzzle_changed:
            bus_updates["games_rev"] = int(time.time() * 1000)

        if isinstance(configs.get("game_content"), dict):
            _atomic_write_json(games.CONTENT_PATH, configs["game_content"])
            bus_updates["games_rev"] = int(time.time() * 1000)

        if isinstance(configs.get("wake"), dict):
            wcfg = wake.save_settings(configs["wake"])
            bus_updates["wake_settings"] = wcfg

        if isinstance(configs.get("display"), dict):
            dcfg = configs["display"]
            if isinstance(dcfg.get("face_frame"), dict):
                bus_updates["face_frame"] = display.save_frame(dcfg["face_frame"])
            if dcfg.get("chest_scene") in display.SCENES:
                bus_updates["chest_scene"] = display.save_scene(dcfg["chest_scene"])
            if isinstance(dcfg.get("face_life"), dict):
                bus_updates["face_life"] = display.save_life(dcfg["face_life"])
            if isinstance(dcfg.get("display_screens"), dict):
                display.save_screens(dcfg["display_screens"])

        if bus_updates and self.bus is not None:
            await self.bus.update(**bus_updates)

        # 4. Execute any pending remote commands
        if commands:
            await self._execute_commands(client, commands)

        _write_sync_state(
            robot_id=client.cfg["robot_id"],
            revision=remote_rev,
            last_sync_at=time.time(),
            last_error=None,
        )
        return True

    async def _send_heartbeat(self, client: CloudSyncClient) -> None:
        from cyno.stats import stats as cyno_stats

        mem = psutil.virtual_memory()
        st = _read_sync_state()
        local_rev = int(st.get("revision") or 0) if st.get("robot_id") == client.cfg["robot_id"] else 0
        bstate = self.bus.state if self.bus is not None else {}

        res = await client.rpc(
            "robot_heartbeat",
            {
                "p_robot_id": client.cfg["robot_id"],
                "p_token": client.cfg["token"],
                "p_state": {
                    "voice_status": bstate.get("voice_status", "OFFLINE"),
                    "expression": bstate.get("expression", "IDLE"),
                    "theme": bstate.get("theme", "RED"),
                    "wake_status": bstate.get("wake_status", "OFF"),
                    "user_text": bstate.get("user_text", ""),
                    "last_spoken_text": bstate.get("last_spoken_text", ""),
                    "chest_scene": bstate.get("chest_scene", "auto"),
                },
                "p_stats": cyno_stats.snapshot(),
                "p_system": {
                    "cpu": round(psutil.cpu_percent(None), 1),
                    "mem_used_gb": round(mem.used / 1e9, 1),
                    "mem_total_gb": round(mem.total / 1e9, 1),
                    "mem_percent": round(mem.percent, 1),
                    "os": f"{platform.system()} {platform.release()}",
                    "kiosk_open": kiosk.is_open(),
                    "chest_fps": display.chest_stats.get("fps"),
                },
                "p_wake": {
                    "ready": wake.is_ready(),
                    "model": wake.wake_model_name(),
                    "mic": wake.mic_meter_snapshot(),
                    "settings": wake.load_settings(),
                },
                "p_keys_masked": keys.status_snapshot(),
                "p_local_revision": local_rev,
            },
        )
        remote_rev = int(res.get("remote_revision") or 0)
        cmds = res.get("commands") or []
        if cmds:
            await self._execute_commands(client, cmds)
        if remote_rev > local_rev:
            await self._pull_and_apply(client, force=True)

    async def _execute_commands(self, client: CloudSyncClient, commands: list[dict[str, Any]]) -> None:
        for cmd in commands:
            cmd_id = cmd.get("id")
            action = str(cmd.get("action") or "")
            payload = cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {}
            if not cmd_id:
                continue
            try:
                result = await self._run_single_command(action, payload)
                await client.rpc(
                    "robot_ack_command",
                    {
                        "p_robot_id": client.cfg["robot_id"],
                        "p_token": client.cfg["token"],
                        "p_cmd_id": cmd_id,
                        "p_status": "done",
                        "p_result": result,
                    },
                )
            except Exception as e:
                logger.warning(f"[sync] Remote command {action} failed: {e}")
                try:
                    await client.rpc(
                        "robot_ack_command",
                        {
                            "p_robot_id": client.cfg["robot_id"],
                            "p_token": client.cfg["token"],
                            "p_cmd_id": cmd_id,
                            "p_status": "failed",
                            "p_result": {"error": str(e)[:240]},
                        },
                    )
                except Exception:
                    pass

    async def _run_single_command(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        port = os.getenv("PORT", "7860")
        if action == "set_state":
            if self.bus is not None:
                await self.bus.update(**payload)
            return {"applied": list(payload.keys())}
        if action == "open_kiosk":
            screens = display.load_screens()
            await asyncio.to_thread(
                kiosk.open_locked,
                f"http://localhost:{port}/chest/?kiosk=1",
                payload.get("screen", screens.get("chest", "auto")),
            )
            return {"kiosk_open": kiosk.is_open()}
        if action == "close_kiosk":
            await asyncio.to_thread(kiosk.close)
            return {"kiosk_open": False}
        if action == "open_display":
            page = "face" if payload.get("page") == "face" else "chest"
            screens = display.load_screens()
            await asyncio.to_thread(
                kiosk.open_display,
                page,
                f"http://localhost:{port}/{page}/",
                bool(payload.get("fullscreen", False)),
                payload.get("screen", screens.get(page, "auto")),
            )
            return {"opened": page}
        if action == "close_display":
            page = "face" if payload.get("page") == "face" else "chest"
            await asyncio.to_thread(kiosk.close_display, page)
            return {"closed": page}
        if action == "prepare_greeting":
            asyncio.create_task(greeting.prepare())
            return {"preparing": True}
        if action == "force_sync":
            return {"synced": True}
        if action == "reset_api_keys":
            keys.reset_cooldowns()
            return keys.status_snapshot()
        if action == "add_backup_keys":
            raw = str(payload.get("keys") or "")
            parts = [p.strip() for p in re.split(r"[\s,;]+", raw) if p.strip()]
            if not parts:
                raise ValueError("No API key provided")
            cur_env = envfile.read()
            existing: list[str] = []
            if cur_env.get("GOOGLE_API_KEY", "").strip():
                existing.append(cur_env["GOOGLE_API_KEY"].strip())
            for p in re.split(r"[\s,;]+", cur_env.get("GOOGLE_API_KEYS", "")):
                if p.strip() and p.strip() not in existing:
                    existing.append(p.strip())
            added = 0
            for k in parts:
                if k not in existing:
                    existing.append(k)
                    added += 1
            primary = existing[0] if existing else ""
            backups = ",".join(existing[1:]) if len(existing) > 1 else ""
            envfile.write({"GOOGLE_API_KEY": primary, "GOOGLE_API_KEYS": backups})
            keys.reload_from_env()
            return {"added": added, "total": keys.status_snapshot()["total"]}
        if action == "remove_api_key":
            idx = int(payload.get("index", -1))
            cur_env = envfile.read()
            existing = []
            if cur_env.get("GOOGLE_API_KEY", "").strip():
                existing.append(cur_env["GOOGLE_API_KEY"].strip())
            for p in re.split(r"[\s,;]+", cur_env.get("GOOGLE_API_KEYS", "")):
                if p.strip() and p.strip() not in existing:
                    existing.append(p.strip())
            if not (0 <= idx < len(existing)):
                raise ValueError("Key index out of range")
            existing.pop(idx)
            envfile.write({
                "GOOGLE_API_KEY": existing[0] if existing else "",
                "GOOGLE_API_KEYS": ",".join(existing[1:]) if len(existing) > 1 else "",
            })
            keys.reload_from_env()
            return {"total": keys.status_snapshot()["total"]}
        if action == "set_wake":
            wcfg = wake.save_settings(payload)
            if self.bus is not None:
                await self.bus.update(wake_settings=wcfg)
            return {"wake": wcfg}
        if action == "set_chest_scene":
            val = display.save_scene(str(payload.get("value", "auto")))
            if self.bus is not None:
                await self.bus.update(chest_scene=val)
            return {"chest_scene": val}
        if action == "set_face_life":
            life = display.save_life({**display.load_life(), **payload})
            if self.bus is not None:
                await self.bus.update(face_life=life)
            return {"face_life": life}
        if action == "set_face_frame":
            frame = display.save_frame({**display.load_frame(), **payload})
            if self.bus is not None:
                await self.bus.update(face_frame=frame)
            return {"face_frame": frame}
        if action == "restart_server":
            keys.reload_from_env()
            asyncio.create_task(greeting.prepare())
            return {"reloaded": True}
        raise ValueError(f"Unsupported command: {action}")

    async def _main_loop(self) -> None:
        first = True
        while not self._stop:
            cfg = load_cloud_config()
            if not cfg["configured"] or cfg["mode"] == "paused":
                await self._wake.wait()
                self._wake.clear()
                continue

            # In default quota-saver mode (auto_sync=False, mode=kb_only):
            #   - Pulls Knowledge Base + card media ONCE on startup
            #   - Sleeps indefinitely with ZERO Supabase calls until manually poked (Sync Now or local KB edit)
            async with self._syncing_lock:
                client = CloudSyncClient(cfg)
                try:
                    await self._flush_outbox(client)
                    await self._pull_and_apply(client, force=first)
                    if cfg["mode"] == "full":
                        await self._send_heartbeat(client)
                    first = False
                except Exception as e:
                    logger.debug(f"[sync] Cloud cycle deferred: {e}")
                    _write_sync_state(last_error=str(e)[:200])
                finally:
                    await client.close()

            if not cfg["auto_sync"]:
                await self._wake.wait()
                self._wake.clear()
                continue

            watching = cfg["mode"] == "full" and time.time() < self._watching_until
            wait_secs = 2.5 if watching else float(cfg["interval_secs"])
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait_secs)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _realtime_loop(self) -> None:
        """Subscribe to Supabase Realtime Broadcast only when CYNO_SYNC_AUTO=1 & CYNO_SYNC_MODE=full."""
        try:
            import websockets
        except ImportError:
            return

        while not self._stop:
            cfg = load_cloud_config()
            if not cfg["configured"] or not cfg["auto_sync"] or cfg["mode"] != "full":
                self._realtime_connected = False
                await asyncio.sleep(30.0)
                continue

            ws_base = cfg["url"].replace("https://", "wss://").replace("http://", "ws://")
            ws_url = f"{ws_base}/realtime/v1/websocket?apikey={cfg['key']}&vsn=1.0.0"
            topic = f"realtime:cyno-live:{cfg['robot_id']}"
            try:
                async with websockets.connect(ws_url, ping_interval=25, ping_timeout=15) as ws:
                    join_msg = {
                        "topic": topic,
                        "event": "phx_join",
                        "payload": {"config": {"broadcast": {"self": False}}},
                        "ref": "1",
                    }
                    await ws.send(json.dumps(join_msg))
                    self._realtime_connected = True
                    logger.info(f"[sync] Realtime channel active ({topic})")

                    async def _phx_heartbeat() -> None:
                        ref = 10
                        while not self._stop:
                            await asyncio.sleep(25.0)
                            ref += 1
                            await ws.send(json.dumps({
                                "topic": "phoenix",
                                "event": "heartbeat",
                                "payload": {},
                                "ref": str(ref),
                            }))

                    hb_task = asyncio.create_task(_phx_heartbeat())
                    try:
                        async for raw in ws:
                            try:
                                msg = json.loads(raw)
                            except ValueError:
                                continue
                            ev = msg.get("event")
                            if ev == "broadcast":
                                inner = msg.get("payload") or {}
                                b_ev = inner.get("event")
                                if b_ev == "admin_watching":
                                    self.poke(admin_watching=True)
                                elif b_ev in ("poke", "kb_changed", "config_changed", "command_queued"):
                                    self.poke(admin_watching=True)
                    finally:
                        hb_task.cancel()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug(f"[sync] Realtime reconnect in 8s: {e}")
            finally:
                self._realtime_connected = False
            await asyncio.sleep(8.0)


_worker: CloudSyncWorker | None = None


def start_worker(bus) -> CloudSyncWorker:
    global _worker
    if _worker is None:
        _worker = CloudSyncWorker(bus)
    _worker.start()
    return _worker


async def stop_worker() -> None:
    global _worker
    if _worker is not None:
        await _worker.stop()
        _worker = None


def get_status() -> dict[str, Any]:
    if _worker is not None:
        return _worker.status_snapshot()
    cfg = load_cloud_config()
    st = _read_sync_state()
    box = _read_outbox()
    return {
        "configured": cfg["configured"],
        "url": cfg["url"],
        "robot_id": cfg["robot_id"],
        "token_hint": cfg["token_hint"],
        "interval_secs": cfg["interval_secs"],
        "mode": cfg["mode"],
        "auto_sync": cfg["auto_sync"],
        "realtime": False,
        "revision": st.get("revision", 0) if st.get("robot_id") == cfg["robot_id"] else 0,
        "last_sync_at": st.get("last_sync_at"),
        "last_error": st.get("last_error"),
        "pending_local": bool(box.get("kb") or box.get("configs") or box.get("media")),
    }


async def trigger_sync() -> dict[str, Any]:
    if _worker is not None:
        return await _worker.sync_now(force=True)
    cfg = load_cloud_config()
    if not cfg["configured"]:
        return {"ok": False, "error": "Cloud sync is not configured in .env."}
    tmp = CloudSyncWorker(None)
    return await tmp.sync_now(force=True)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Cynobot Supabase Cloud Sync utility")
    parser.add_argument("--seed", action="store_true", help="Upload local KB, configs & media to Supabase")
    parser.add_argument("--pull", action="store_true", help="Pull latest KB, configs & media from Supabase")
    parser.add_argument("--status", action="store_true", help="Show current cloud sync status")
    args = parser.parse_args()

    if args.seed:
        res = asyncio.run(seed_to_cloud())
        print(json.dumps(res, indent=2))
        return 0
    if args.pull:
        res = asyncio.run(trigger_sync())
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    print(json.dumps(get_status(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
