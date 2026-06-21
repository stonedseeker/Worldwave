"""Domain models and in-memory room management.

Runtime game state lives here as plain dataclasses. Anything that must never
reach a client (a station's stream URL, the answer before reveal) is kept off
the `public()` serializers on purpose -- that boundary is the anti-cheat line.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from enum import Enum

# Join codes: no I/O/0/1 so they're easy to read aloud and type.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 4
MAX_NICK_LEN = 24


class GameState(str, Enum):
    LOBBY = "lobby"
    COUNTDOWN = "countdown"
    LISTENING = "listening"
    REVEAL = "reveal"
    GAME_OVER = "game_over"


@dataclass
class Station:
    uuid: str
    name: str
    url: str            # SECRET: never serialized to clients.
    country_code: str   # THE ANSWER: hidden until REVEAL.
    country: str
    codec: str
    bitrate: int


@dataclass
class Player:
    id: str
    nickname: str
    score: int = 0
    connected: bool = True
    is_host: bool = False

    def public(self) -> dict:
        return {
            "id": self.id,
            "nickname": self.nickname,
            "score": self.score,
            "connected": self.connected,
            "is_host": self.is_host,
        }


@dataclass
class Room:
    code: str
    host_id: str
    state: GameState = GameState.LOBBY
    players: dict[str, Player] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def public(self) -> dict:
        return {
            "code": self.code,
            "host_id": self.host_id,
            "state": self.state.value,
            "players": [p.public() for p in self.players.values()],
        }


def _clean_nick(nickname: str) -> str:
    return (nickname or "").strip()[:MAX_NICK_LEN] or "Player"


class RoomManager:
    """Owns every live room. Single process, single source of truth."""

    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}

    def _new_code(self) -> str:
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if code not in self.rooms:
                return code

    def create_room(self, nickname: str) -> tuple[Room, Player]:
        player = Player(id=secrets.token_hex(8), nickname=_clean_nick(nickname), is_host=True)
        room = Room(code=self._new_code(), host_id=player.id, players={player.id: player})
        self.rooms[room.code] = room
        return room, player

    def get(self, code: str) -> Room | None:
        return self.rooms.get((code or "").upper())

    def join(self, code: str, nickname: str) -> tuple[Room, Player]:
        room = self.get(code)
        if room is None:
            raise KeyError("room_not_found")
        if room.state != GameState.LOBBY:
            raise ValueError("game_in_progress")
        player = Player(id=secrets.token_hex(8), nickname=_clean_nick(nickname))
        room.players[player.id] = player
        return room, player

    def drop_empty(self, code: str) -> None:
        """Reap a room once everyone has disconnected."""
        room = self.rooms.get(code)
        if room and all(not p.connected for p in room.players.values()):
            self.rooms.pop(code, None)
