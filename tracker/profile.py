"""/profil : fiche d'un joueur (rang de la saison, forme récente, synergies et champions préférés)."""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict, defaultdict

import discord

from .assets import EmojiManager, GameData
from .ranks import rank_label
from .riot import PLATFORM_TO_REGION, RANKED_TFT_QUEUE, RiotError

log = logging.getLogger(__name__)

RECENT = 20                 # nombre de ranked analysées
TOP = 5                     # synergies / champions affichés
QUEUE_NAMES = {"RANKED_TFT": "Classé", "RANKED_TFT_DOUBLE_UP": "Double Up"}
BLURPLE = 0x5865F2


class MatchCache:
    """Parties déjà téléchargées (une partie ne change plus) : un 2e /profil ne coûte presque rien."""

    def __init__(self, size: int = 500):
        self.size = size
        self.items: OrderedDict[str, dict] = OrderedDict()

    def get(self, match_id: str) -> dict | None:
        m = self.items.get(match_id)
        if m is not None:
            self.items.move_to_end(match_id)
        return m

    def put(self, match_id: str, match: dict) -> None:
        self.items[match_id] = match
        self.items.move_to_end(match_id)
        while len(self.items) > self.size:
            self.items.popitem(last=False)


async def recent_ranked(riot, cache: MatchCache, puuid: str, platform: str, count: int = RECENT) -> list[dict]:
    """Les `count` dernières parties de l'historique, réduites aux ranked TFT, de la plus récente à la plus ancienne."""
    ids = await riot.match_ids(puuid, platform, count=count)
    sem = asyncio.Semaphore(5)

    async def one(mid: str) -> dict | None:
        cached = cache.get(mid)
        if cached is not None:
            return cached
        async with sem:
            try:
                m = await riot.match(mid, platform)
            except RiotError as exc:
                log.info("Profil, partie %s : %s", mid, exc)
                return None
        if m:
            cache.put(mid, m)
        return m

    matches = [m for m in await asyncio.gather(*(one(i) for i in ids)) if m]
    ranked = [m for m in matches if m["info"].get("queue_id") == RANKED_TFT_QUEUE]
    ranked.sort(key=lambda m: m["info"].get("game_datetime") or 0, reverse=True)
    return ranked


def me_in(match: dict, puuid: str) -> dict | None:
    return next((p for p in match["info"]["participants"] if p.get("puuid") == puuid), None)


def summarize(matches: list[dict], puuid: str) -> dict:
    """Placements (du plus récent au plus ancien), et pour chaque synergie / champion : parties et places."""
    placements: list[int] = []
    traits: dict[str, list[int]] = defaultdict(list)
    units: dict[str, list[int]] = defaultdict(list)
    for m in matches:
        me = me_in(m, puuid)
        if not me:
            continue
        place = int(me.get("placement") or 8)
        placements.append(place)
        for t in me.get("traits") or []:
            # synergies actives, hors synergies propres à un champion (toujours actives, peu parlantes)
            if int(t.get("style") or 0) > 0 and int(t.get("tier_total") or 0) != 1:
                traits[t.get("name", "?")].append(place)
        for cid in {u.get("character_id", "?") for u in me.get("units") or []}:
            units[cid].append(place)
    return {"placements": placements, "traits": dict(traits), "units": dict(units)}


def favorites(counter: dict[str, list[int]], limit: int = TOP) -> list[tuple[str, int, float]]:
    """(nom technique, parties, place moyenne) : les plus joués, puis la meilleure moyenne."""
    rows = [(k, len(v), sum(v) / len(v)) for k, v in counter.items()]
    rows.sort(key=lambda r: (-r[1], r[2]))
    return rows[:limit]


def streak(placements: list[int]) -> tuple[str, int] | None:
    """Série en cours à partir de la partie la plus récente : ('top', n) ou ('bottom', n), n ≥ 2."""
    if not placements:
        return None
    kind = "top" if placements[0] <= 4 else "bottom"
    n = 0
    for p in placements:
        if (p <= 4) != (kind == "top"):
            break
        n += 1
    return (kind, n) if n >= 2 else None


def placement_square(place: int) -> str:
    return "🟨" if place == 1 else ("🟩" if place <= 4 else "🟥")


def fmt_pct(part: int, total: int) -> str:
    return f"{round(100 * part / total)} %" if total else "—"


def fmt_avg(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


async def queue_block(entry: dict, emojis: EmojiManager) -> str:
    emblem = await emojis.rank(entry.get("tier"))
    rank = rank_label(entry.get("tier"), entry.get("rank"), entry.get("leaguePoints"))
    wins, losses = int(entry.get("wins") or 0), int(entry.get("losses") or 0)
    games = wins + losses
    line2 = f"{games} parties · {wins} top 1 ({fmt_pct(wins, games)})" if games else "Aucune partie cette saison"
    return f"{emblem} **{rank}**\n{line2}".strip()


async def profile_embed(name: str, platform: str, entries: list[dict], matches: list[dict], puuid: str,
                        data: GameData, emojis: EmojiManager) -> discord.Embed:
    stats = summarize(matches, puuid)
    placements = stats["placements"]
    embed = discord.Embed(title=f"Profil — {discord.utils.escape_markdown(name)}", color=BLURPLE)

    # Rang de la saison (Classé, puis Double Up s'il existe)
    by_queue = {e.get("queueType"): e for e in entries or []}
    ranked = by_queue.get("RANKED_TFT")
    embed.add_field(name="Classé", value=await queue_block(ranked, emojis) if ranked else "Non classé", inline=True)
    if by_queue.get("RANKED_TFT_DOUBLE_UP"):
        embed.add_field(name="Double Up", value=await queue_block(by_queue["RANKED_TFT_DOUBLE_UP"], emojis),
                        inline=True)

    # Forme récente
    if placements:
        n = len(placements)
        top4 = sum(p <= 4 for p in placements)
        top1 = sum(p == 1 for p in placements)
        lines = ["".join(placement_square(p) for p in placements),
                 "`" + " ".join(str(p) for p in placements) + "`",
                 f"Place moyenne **{fmt_avg(sum(placements) / n)}** · Top 4 **{fmt_pct(top4, n)}** · "
                 f"Top 1 **{fmt_pct(top1, n)}**"]
        s = streak(placements)
        if s:
            lines.append(f"🔥 {s[1]} top 4 d'affilée" if s[0] == "top" else f"🧊 {s[1]} bottom 4 d'affilée")
        embed.add_field(name=f"{n} dernières ranked (de la plus récente à la plus ancienne)",
                        value="\n".join(lines), inline=False)

        # Icônes d'un set tout neuf, puis synergies et champions préférés
        fav_traits, fav_units = favorites(stats["traits"]), favorites(stats["units"])
        if hasattr(data, "fill_icons"):
            set_number = matches[0]["info"].get("tft_set_number")
            await data.fill_icons([u for u, _, _ in fav_units], [], set_number, [t for t, _, _ in fav_traits])
        trait_lines = []
        for api, games, avg in fav_traits:
            info = data.trait(api)
            icon = await emojis.trait_icon(api, "gold", info["icon"])
            trait_lines.append(f"{icon} {info['name']} — {games} parties · moy. {fmt_avg(avg)}".strip())
        unit_lines = []
        for api, games, avg in fav_units:
            info = data.unit(api)
            icon = await emojis.from_url("c", api, info["icon"])
            unit_lines.append(f"{icon} {info['name']} — {games} parties · moy. {fmt_avg(avg)}".strip())
        if trait_lines:
            embed.add_field(name="Synergies les plus jouées", value="\n".join(trait_lines)[:1024], inline=False)
        if unit_lines:
            embed.add_field(name="Champions les plus joués", value="\n".join(unit_lines)[:1024], inline=False)

        thumb = data.companion_icon((me_in(matches[0], puuid) or {}).get("companion"))
        if thumb:
            embed.set_thumbnail(url=thumb)
    else:
        embed.add_field(name="Forme récente", value="Aucune ranked dans les dernières parties.", inline=False)

    region = PLATFORM_TO_REGION.get(platform, platform.upper())
    embed.set_footer(text=f"{region} | Ranked TFT | statistiques sur les {len(placements)} dernières ranked")
    return embed
