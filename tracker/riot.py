"""Client minimal pour l'API Riot (TFT), avec limiteur de débit."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from urllib.parse import quote

import aiohttp

log = logging.getLogger(__name__)

RANKED_TFT_QUEUE = 1100

# Nom affiché -> (plateforme, route account-v1, route tft-match-v1)
REGIONS: dict[str, tuple[str, str, str]] = {
    "EUW": ("euw1", "europe", "europe"),
    "EUNE": ("eun1", "europe", "europe"),
    "TR": ("tr1", "europe", "europe"),
    "RU": ("ru", "europe", "europe"),
    "ME": ("me1", "europe", "europe"),
    "NA": ("na1", "americas", "americas"),
    "BR": ("br1", "americas", "americas"),
    "LAN": ("la1", "americas", "americas"),
    "LAS": ("la2", "americas", "americas"),
    "KR": ("kr", "asia", "asia"),
    "JP": ("jp1", "asia", "asia"),
    "OCE": ("oc1", "asia", "sea"),
    "SEA": ("sg2", "asia", "sea"),
    "TW": ("tw2", "asia", "sea"),
    "VN": ("vn2", "asia", "sea"),
}
PLATFORM_TO_REGION = {v[0]: k for k, v in REGIONS.items()}


def match_route(platform: str) -> str:
    return REGIONS[PLATFORM_TO_REGION[platform]][2]


def account_route(platform: str) -> str:
    return REGIONS[PLATFORM_TO_REGION[platform]][1]


class RiotError(Exception):
    def __init__(self, status: int, url: str, body: str = ""):
        super().__init__(f"Riot API {status} sur {url} {body[:200]}")
        self.status = status


class RateLimiter:
    """Fenêtres glissantes. Clé dev / personnelle : 20 req/1 s et 100 req/2 min."""

    def __init__(self, limits: tuple[tuple[int, float], ...] = ((20, 1.0), (100, 120.0))):
        self.limits = limits
        self.max_window = max(w for _, w in limits)
        self.calls: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= self.max_window:
                    self.calls.popleft()
                wait = 0.0
                for count, window in self.limits:
                    recent = [t for t in self.calls if now - t < window]
                    if len(recent) >= count:
                        wait = max(wait, recent[len(recent) - count] + window - now)
                if wait <= 0:
                    self.calls.append(now)
                    return
                await asyncio.sleep(wait + 0.05)


class RiotClient:
    def __init__(self, api_key: str, session: aiohttp.ClientSession):
        self.api_key = api_key
        self.session = session
        self.limiters: dict[str, RateLimiter] = {}
        self.key_invalid = False
        self.last_ok = 0.0            # dernier appel réussi (time.time())

    async def _get(self, host: str, path: str, params: dict | None = None, *, allow_404=True):
        limiter = self.limiters.setdefault(host, RateLimiter())
        url = f"https://{host}.api.riotgames.com{path}"
        for attempt in range(4):
            await limiter.acquire()
            try:
                async with self.session.get(
                    url,
                    params=params,
                    headers={"X-Riot-Token": self.api_key},
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status == 200 or (resp.status == 404 and allow_404):
                        self.key_invalid = False
                        self.last_ok = time.time()
                        return await resp.json() if resp.status == 200 else None
                    if resp.status == 429:
                        retry = float(resp.headers.get("Retry-After", "5"))
                        log.warning("Rate limit Riot atteint, pause de %.0fs", retry)
                        await asyncio.sleep(retry + 0.5)
                        continue
                    # 401, ou 403 sur un endpoint autorisé (le spectator peut être refusé par la politique
                    # de la clé sans qu'elle soit expirée) : la clé n'est plus valable
                    if resp.status == 401 or (resp.status == 403 and "/spectator/" not in path):
                        if not self.key_invalid:
                            log.error("Clé Riot refusée (%s) : révoquée ou invalide. Remplace-la puis utilise "
                                      "/setkey (ou mets à jour .env en local).", resp.status)
                        self.key_invalid = True
                    if resp.status >= 500 and attempt < 3:
                        await asyncio.sleep(2 * (attempt + 1))
                        continue
                    raise RiotError(resp.status, path, await resp.text())
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                if attempt >= 3:
                    raise RiotError(0, path, str(exc)) from exc
                await asyncio.sleep(2 * (attempt + 1))
        raise RiotError(429, path, "trop de tentatives")

    # --- account-v1 ---
    async def account_by_riot_id(self, game_name: str, tag_line: str, platform: str):
        path = f"/riot/account/v1/accounts/by-riot-id/{quote(game_name)}/{quote(tag_line)}"
        return await self._get(account_route(platform), path)

    async def account_by_puuid(self, puuid: str, platform: str):
        return await self._get(account_route(platform), f"/riot/account/v1/accounts/by-puuid/{puuid}")

    # --- spectator ---
    async def active_game(self, puuid: str, platform: str):
        """Game TFT en cours (spectator-tft-v5), avec tout le lobby dans « participants »."""
        return await self._get(platform, f"/lol/spectator/tft/v5/active-games/by-puuid/{puuid}")

    # --- tft-league-v1 ---
    async def check_key(self, key: str, platform: str = "euw1") -> int:
        """Teste une clé (sans changer celle en service) : renvoie le code HTTP, 0 si Riot est injoignable."""
        await self.limiters.setdefault(platform, RateLimiter()).acquire()
        url = f"https://{platform}.api.riotgames.com/tft/status/v1/platform-data"
        try:
            async with self.session.get(url, headers={"X-Riot-Token": key},
                                        timeout=aiohttp.ClientTimeout(total=15)) as resp:
                return resp.status
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return 0

    async def raw_status(self, host: str, path: str) -> tuple[int, object]:
        """Pour /diagnostic : renvoie (code HTTP, corps JSON ou texte) sans lever d'erreur."""
        await self.limiters.setdefault(host, RateLimiter()).acquire()
        url = f"https://{host}.api.riotgames.com{path}"
        try:
            async with self.session.get(url, headers={"X-Riot-Token": self.api_key},
                                        timeout=aiohttp.ClientTimeout(total=15)) as resp:
                try:
                    body = await resp.json()
                except (aiohttp.ContentTypeError, ValueError):
                    body = await resp.text()
                return resp.status, body
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            return 0, str(exc)

    async def apex_league(self, tier: str, platform: str) -> dict:
        """Liste complète d'un palier « apex » : tier = challenger, grandmaster ou master."""
        return await self._get(platform, f"/tft/league/v1/{tier}") or {}

    async def league_page(self, tier: str, division: str, page: int, platform: str) -> list[dict]:
        """Une page (205 joueurs au plus, non triés) d'une division : tier = DIAMOND, division = I…IV."""
        return await self._get(platform, f"/tft/league/v1/entries/{tier}/{division}",
                               {"queue": "RANKED_TFT", "page": page}) or []

    async def ranked_entries(self, puuid: str, platform: str) -> list[dict]:
        """Toutes les files classées du joueur (Classé, Double Up…)."""
        return await self._get(platform, f"/tft/league/v1/by-puuid/{puuid}") or []

    async def ranked_entry(self, puuid: str, platform: str) -> dict | None:
        entries = await self.ranked_entries(puuid, platform)
        for e in entries:
            if e.get("queueType") == "RANKED_TFT":
                return e
        return None

    # --- tft-match-v1 ---
    async def match_ids(self, puuid: str, platform: str, count: int = 5) -> list[str]:
        path = f"/tft/match/v1/matches/by-puuid/{puuid}/ids"
        return await self._get(match_route(platform), path, {"count": count}) or []

    async def match(self, match_id: str, platform: str):
        return await self._get(match_route(platform), f"/tft/match/v1/matches/{match_id}")
