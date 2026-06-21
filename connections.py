"""Holds the live WebSocket objects, keyed by room then player.

Kept deliberately separate from game state in engine.py: this module moves
bytes, engine.py owns truth. Broadcasts tolerate dead sockets so one stale
connection can't break a room.
"""
from __future__ import annotations

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, dict[str, WebSocket]] = {}

    async def connect(self, room_code: str, player_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._rooms.setdefault(room_code, {})[player_id] = ws

    def disconnect(self, room_code: str, player_id: str) -> None:
        sockets = self._rooms.get(room_code)
        if sockets is not None:
            sockets.pop(player_id, None)
            if not sockets:
                self._rooms.pop(room_code, None)

    async def send(self, room_code: str, player_id: str, message: dict) -> None:
        ws = self._rooms.get(room_code, {}).get(player_id)
        if ws is not None:
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(room_code, player_id)

    async def broadcast(self, room_code: str, message: dict, exclude: str | None = None) -> None:
        for pid, ws in list(self._rooms.get(room_code, {}).items()):
            if pid == exclude:
                continue
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(room_code, pid)
