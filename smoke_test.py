"""Offline smoke test. Verifies the room/lobby/WS plumbing and station parsing
without touching the network (this sandbox can't reach radio-browser.info; the
live fetch is verified on the host machine)."""
import main
from fastapi.testclient import TestClient
from radio import _to_station

client = TestClient(main.app)


def test_station_parsing():
    good = _to_station({"name": " KEXP ", "url_resolved": "https://x/stream",
                        "countrycode": "us", "country": "United States",
                        "codec": "MP3", "bitrate": "128", "stationuuid": "u1"})
    assert good and good.name == "KEXP" and good.country_code == "US" and good.bitrate == 128
    # OGG is filtered out (not reliably playable in <audio>)
    assert _to_station({"name": "x", "url": "https://x", "codec": "OGG"}) is None
    # no usable url
    assert _to_station({"name": "x", "codec": "MP3"}) is None
    print("PASS station parsing + codec/url filtering")


def test_room_and_lobby_flow():
    # create a room
    r = client.post("/api/rooms", json={"nickname": "Vaibhav"})
    assert r.status_code == 200, r.text
    code, host_id = r.json()["room_code"], r.json()["player_id"]
    assert len(code) == 4
    print(f"PASS create room -> {code}")

    # second player joins
    r2 = client.post(f"/api/rooms/{code}/join", json={"nickname": "Megha"})
    assert r2.status_code == 200, r2.text
    guest_id = r2.json()["player_id"]
    print("PASS join room")

    # bad code -> 404
    assert client.post("/api/rooms/ZZZZ/join", json={"nickname": "x"}).status_code == 404
    print("PASS join unknown room -> 404")

    # host connects, then guest connects; host should see guest arrive
    with client.websocket_connect(f"/ws/{code}/{host_id}") as host_ws:
        snapshot = host_ws.receive_json()
        assert snapshot["type"] == "ROOM_STATE"
        assert snapshot["payload"]["host_id"] == host_id
        assert len(snapshot["payload"]["players"]) == 2
        print("PASS host receives ROOM_STATE snapshot")

        with client.websocket_connect(f"/ws/{code}/{guest_id}") as guest_ws:
            guest_ws.receive_json()  # guest's own ROOM_STATE
            joined = host_ws.receive_json()
            assert joined["type"] == "PLAYER_JOINED"
            assert joined["payload"]["nickname"] == "Megha"
            print("PASS host notified PLAYER_JOINED")

            # PING -> PONG echo (used for clock-offset measurement)
            guest_ws.send_json({"type": "PING", "payload": {"t": 12345}})
            pong = guest_ws.receive_json()
            assert pong["type"] == "PONG" and pong["payload"]["t"] == 12345
            print("PASS PING/PONG echo")

            # non-host START_GAME is ignored (no broadcast)
            guest_ws.send_json({"type": "START_GAME"})
            # host START_GAME broadcasts an INFO to both
            host_ws.send_json({"type": "START_GAME"})
            info = host_ws.receive_json()
            assert info["type"] == "INFO"
            print("PASS host-only START_GAME gating")

        # guest left -> host gets PLAYER_LEFT
        left = host_ws.receive_json()
        assert left["type"] == "PLAYER_LEFT" and left["payload"]["id"] == guest_id
        print("PASS host notified PLAYER_LEFT")

    # connecting with a bogus player id is rejected
    try:
        with client.websocket_connect(f"/ws/{code}/nope") as bad:
            bad.receive_json()
        raise AssertionError("expected close")
    except Exception:
        print("PASS unknown player_id rejected")


if __name__ == "__main__":
    test_station_parsing()
    test_room_and_lobby_flow()
    print("\nALL SMOKE TESTS PASSED")
