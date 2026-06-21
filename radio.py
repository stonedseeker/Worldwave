"""Talks to the Radio Browser API (free, no key) to source live stations.

Docs ask for a descriptive User-Agent and that you spread load across mirrors
rather than hammering one host, so we discover the mirror list once and pick
one, with a hard-coded fallback if discovery fails.
"""
from __future__ import annotations

import logging
import random

import httpx

from engine import Station

log = logging.getLogger("worldwave.radio")

USER_AGENT = "Worldwave/0.1 (radio guessing game)"

SERVERS_URL = "https://api.radio-browser.info/json/servers"
FALLBACK_SERVERS = [
    "https://de1.api.radio-browser.info",
    "https://de2.api.radio-browser.info",
    "https://nl1.api.radio-browser.info",
    "https://fi1.api.radio-browser.info",
]

# An <audio> element reliably plays MP3 and AAC everywhere; OGG/OPUS/FLAC are
# patchy across browsers, so we filter to the safe set.
PLAYABLE_CODECS = {"MP3", "AAC", "AAC+", "AACP"}

# A spread of countries across continents so rounds aren't all US/DE.
DEFAULT_COUNTRY_POOL = [
    "JP", "BR", "FR", "ZA", "IN", "MX", "AU", "DE", "EG", "SE", "KR", "AR",
    "IT", "NG", "TH", "CA", "ES", "TR", "ID", "GR", "PL", "CL", "MA", "VN",
    "PT", "NO", "CZ", "PH", "KE", "CO", "NL", "UA", "RO", "PE", "FI", "NZ",
]


def _to_station(raw: dict, fallback_cc: str = "") -> Station | None:
    """Map one Radio Browser record to a Station, or None if unplayable."""
    codec = (raw.get("codec") or "").upper()
    url = raw.get("url_resolved") or raw.get("url") or ""  # url_resolved follows playlists
    if codec not in PLAYABLE_CODECS or not url.startswith("http"):
        return None
    return Station(
        uuid=raw.get("stationuuid", ""),
        name=(raw.get("name") or "Unknown").strip(),
        url=url,
        country_code=(raw.get("countrycode") or fallback_cc).upper(),
        country=raw.get("country", ""),
        codec=codec,
        bitrate=int(raw.get("bitrate") or 0),
    )


class RadioService:
    def __init__(self, country_pool: list[str] | None = None) -> None:
        self._base: str | None = None
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=5.0),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        self.country_pool = list(country_pool or DEFAULT_COUNTRY_POOL)

    async def _server(self) -> str:
        if self._base:
            return self._base
        try:
            r = await self._client.get(SERVERS_URL)
            r.raise_for_status()
            names = [f"https://{s['name']}" for s in r.json() if s.get("name")]
            self._base = random.choice(names) if names else random.choice(FALLBACK_SERVERS)
        except Exception as e:
            log.warning("mirror discovery failed (%s); using fallback", e)
            self._base = random.choice(FALLBACK_SERVERS)
        log.info("using radio-browser mirror: %s", self._base)
        return self._base

    async def stations_by_country(self, country_code: str, limit: int = 40) -> list[Station]:
        base = await self._server()
        params = {
            "countrycode": country_code,
            "hidebroken": "true",
            "order": "clickcount",   # popular stations are likelier to stay up
            "reverse": "true",
            "limit": str(limit),
        }
        # Note: no https filter needed -- the browser only ever talks to our
        # /stream proxy, so an http upstream can't trigger mixed-content blocks.
        r = await self._client.get(f"{base}/json/stations/search", params=params)
        r.raise_for_status()
        stations = [_to_station(raw, country_code) for raw in r.json()]
        return [s for s in stations if s is not None]

    async def validate(self, url: str) -> bool:
        """Confirm the stream actually returns audio bytes, fast."""
        try:
            async with self._client.stream("GET", url, headers={"Icy-MetaData": "0"}) as resp:
                if resp.status_code >= 400:
                    return False
                ctype = resp.headers.get("content-type", "").lower()
                if not any(t in ctype for t in ("audio", "mpegurl", "octet-stream")):
                    return False
                async for _ in resp.aiter_bytes():
                    return True  # at least one chunk arrived
            return False
        except Exception:
            return False

    async def pick_station(self, country_code: str, max_tries: int = 6) -> Station | None:
        try:
            stations = await self.stations_by_country(country_code)
        except Exception as e:
            log.warning("fetch failed for %s: %s", country_code, e)
            return None
        random.shuffle(stations)
        for st in stations[:max_tries]:
            if await self.validate(st.url):
                log.info("picked %s (%s) for %s", st.name, st.codec, st.country_code)
                return st
        return None

    async def random_station(self, exclude: set[str] | None = None) -> Station | None:
        exclude = exclude or set()
        candidates = [c for c in self.country_pool if c not in exclude]
        random.shuffle(candidates)
        for cc in candidates:
            st = await self.pick_station(cc)
            if st:
                return st
        return None

    async def close(self) -> None:
        await self._client.aclose()
