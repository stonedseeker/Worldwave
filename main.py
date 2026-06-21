"""Worldwave server.

Three transport paths to the browser:
  - REST   /api/...        room create / join (mints a player_id)
  - WS      /ws/{code}/{id} game events (lobby now; round loop in step 3)
  - HTTP   /stream/{token} the anti-cheat audio relay

State is in memory in a single process. That's the right call for a party
game; the only seam you'd touch to scale out later is moving RoomManager
state into Redis.
"""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from connections import ConnectionManager
from engine import GameState, Player, Room, RoomManager
from radio import USER_AGENT, RadioService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worldwave")

rooms = RoomManager()
conns = ConnectionManager()
radio = RadioService()

# token -> upstream stream URL. Lives only on the server, so the answer can
# never leak through the URL the browser sees.
ACTIVE_STREAMS: dict[str, str] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await radio.close()


app = FastAPI(title="Worldwave", lifespan=lifespan)


# --------------------------------------------------------------------------
# REST: room setup
# --------------------------------------------------------------------------
class NicknameBody(BaseModel):
    nickname: str


@app.post("/api/rooms")
async def create_room(body: NicknameBody):
    room, player = rooms.create_room(body.nickname)
    log.info("room %s created by %s", room.code, player.nickname)
    return {"room_code": room.code, "player_id": player.id}


@app.post("/api/rooms/{code}/join")
async def join_room(code: str, body: NicknameBody):
    try:
        room, player = rooms.join(code, body.nickname)
    except KeyError:
        raise HTTPException(404, "No room with that code.")
    except ValueError:
        raise HTTPException(409, "That game has already started.")
    return {"room_code": room.code, "player_id": player.id}


# --------------------------------------------------------------------------
# DEV harness: proves RadioService + relay + client playback end to end.
# Step 3 replaces this with the real round loop (and stops revealing the
# answer up front).
# --------------------------------------------------------------------------
@app.post("/api/rooms/{code}/preview")
async def preview(code: str, player_id: str):
    room = rooms.get(code)
    if room is None:
        raise HTTPException(404, "Room not found.")
    if room.host_id != player_id:
        raise HTTPException(403, "Only the room owner can start a test signal.")
    station = await radio.random_station()
    if station is None:
        raise HTTPException(503, "Couldn't find a live station right now. Try again.")
    token = secrets.token_urlsafe(12)
    ACTIVE_STREAMS[token] = station.url
    await conns.broadcast(code, {
        "type": "PREVIEW",
        "payload": {
            "stream_token": token,
            # DEV ONLY -- step 3 withholds this until REVEAL.
            "dev_answer": {
                "country": station.country,
                "country_code": station.country_code,
                "station": station.name,
                "codec": station.codec,
                "bitrate": station.bitrate,
            },
        },
    })
    return {"ok": True}


# --------------------------------------------------------------------------
# Audio relay (anti-cheat core)
# --------------------------------------------------------------------------
@app.get("/stream/{token}")
async def stream(token: str):
    url = ACTIVE_STREAMS.get(token)
    if url is None:
        raise HTTPException(404, "Unknown or expired stream.")

    client = httpx.AsyncClient(timeout=None, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    # Icy-MetaData: 0 asks upstream NOT to interleave station-name metadata into
    # the byte stream -- that metadata would otherwise reveal the answer.
    req = client.build_request("GET", url, headers={"Icy-MetaData": "0"})
    upstream = await client.send(req, stream=True)
    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, "Upstream station isn't responding.")

    media_type = upstream.headers.get("content-type", "audio/mpeg")

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    # Only a safe, non-identifying content-type is forwarded downstream.
    return StreamingResponse(body(), media_type=media_type)


# --------------------------------------------------------------------------
# WebSocket: lobby + live presence
# --------------------------------------------------------------------------
@app.websocket("/ws/{code}/{player_id}")
async def ws_endpoint(ws: WebSocket, code: str, player_id: str):
    room = rooms.get(code)
    if room is None or player_id not in room.players:
        await ws.accept()
        await ws.close(code=4404)  # client treats this as "room/player gone"
        return

    await conns.connect(room.code, player_id, ws)
    player = room.players[player_id]
    player.connected = True

    await conns.send(room.code, player_id, {"type": "ROOM_STATE", "payload": room.public()})
    await conns.broadcast(room.code, {"type": "PLAYER_JOINED", "payload": player.public()}, exclude=player_id)
    log.info("%s connected to %s", player.nickname, room.code)

    try:
        while True:
            msg = await ws.receive_json()
            await handle_message(room, player, msg)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.warning("ws error in %s: %s", room.code, e)
    finally:
        conns.disconnect(room.code, player_id)
        player.connected = False
        await conns.broadcast(room.code, {"type": "PLAYER_LEFT", "payload": {"id": player_id}})
        rooms.drop_empty(room.code)
        log.info("%s disconnected from %s", player.nickname, room.code)


async def handle_message(room: Room, player: Player, msg: dict) -> None:
    mtype = msg.get("type")
    payload = msg.get("payload") or {}

    if mtype == "PING":
        # Client measures clock offset / latency from the echoed timestamp.
        await conns.send(room.code, player.id, {"type": "PONG", "payload": {"t": payload.get("t")}})

    elif mtype == "START_GAME":
        if player.id != room.host_id:
            return  # only the room owner can start
        await conns.broadcast(room.code, {
            "type": "INFO",
            "payload": {"message": "The round loop lands in step 3 — for now use Test signal."},
        })

    else:
        await conns.send(room.code, player.id, {"type": "ERROR", "payload": {"message": f"Unknown message: {mtype}"}})


# Static files mounted LAST so /api, /ws and /stream routes win.
app.mount("/", StaticFiles(directory="static", html=True), name="static")
