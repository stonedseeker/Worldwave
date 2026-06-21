# Worldwave

A multiplayer "guess the country from the radio" game. A random live radio
station plays for everyone at once; players guess which country it's broadcast
from. Free to run — the only external dependency is the free, no-key
[Radio Browser](https://www.radio-browser.info/) API.

**This is steps 1–2 of the build:** the FastAPI skeleton, the live lobby over
WebSockets, and the anti-cheat audio relay, proven end to end with a
**Test signal** button. The round loop, guessing, scoring, and the reveal land
in the next steps.

## Run it (Windows)

```powershell
cd F:\Worldwave            # or wherever you put it
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8070 --reload
```

Open <http://localhost:8070>. Create a room, then:

- **Same Wi-Fi:** others join at `http://<your-LAN-IP>:8070` (find it with
  `ipconfig`). `--host 0.0.0.0` already exposes it to the LAN.
- **Friends elsewhere (free):** tunnel it with Cloudflare —
  `cloudflared tunnel --url http://localhost:8070` — and share the HTTPS URL it
  prints. WebSockets work over the tunnel as-is.

Press **Test signal** (host only) to pull a real live station and play it for
everyone. It currently reveals the answer on purpose — that's the dev harness,
removed once the real round loop is in.

## Layout

```
main.py          REST setup + WS lobby + /stream relay + dev preview
engine.py        Room / Player / Station models + RoomManager (in-memory state)
connections.py   ConnectionManager (live sockets, broadcasts)
radio.py         RadioService (Radio Browser client, filtering, validation)
static/          index.html + app.js (Alpine + Tailwind, no build step)
smoke_test.py    offline tests for the room/lobby/WS flow
```

## How the anti-cheat relay works

The browser never sees a station's real URL or name. The server stores
`token -> url` in memory and the client only ever requests `/stream/<token>`.
The relay also sends `Icy-MetaData: 0` upstream so the station's name isn't
interleaved into the audio bytes. The answer stays server-side until reveal.

## Notes

- State is in memory in one process — correct for a party game. To scale to
  many instances later, the only change is moving `RoomManager` state to Redis.
- `smoke_test.py` runs without network. The live Radio Browser fetch needs real
  internet, so verify **Test signal** on your machine, not in a sandbox.
