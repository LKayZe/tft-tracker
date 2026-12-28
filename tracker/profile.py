"""/profil : fiche d'un joueur (rang de la saison, forme récente, synergies et champions préférés)."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from urllib.parse import quote
from collections import OrderedDict, defaultdict

import discord

from .assets import EmojiManager, GameData
from .ranks import rank_label
from .riot import PLATFORM_TO_REGION, RANKED_TFT_QUEUE, RiotError

log = logging.getLogger(__name__)

RECENT = 20                 # nombre de ranked analysées
MAX_HISTORY = 40            # parties de l'historique parcourues au plus pour en trouver RECENT ranked
BATCH = 10
TOP = 5                     # synergies / champions affichés
QUEUE_NAMES = {"RANKED_TFT": "Classé", "RANKED_TFT_DOUBLE_UP": "Double Up"}
BLURPLE = 0x5865F2


APEX_TIERS = ("CHALLENGER", "GRANDMASTER", "MASTER")
LADDER_TIERS = APEX_TIERS + ("DIAMOND",)     # place exacte calculée jusqu'au Diamant
DIVISIONS = ("I", "II", "III", "IV")
LADDER_TTL = 3600            # listes gardées 1 h
PAGE_SIZE = 205              # joueurs par page de /tft/league/v1/entries
MAX_PAGES = 40               # au-delà (~8 000 joueurs au-dessus), trop d'appels Riot : pas de place affichée


class ApexLadder:
    """Place exacte d'un joueur sur son serveur, du Diamant au Challenger.

    Master et + : les trois listes complètes, triées par LP. Diamant : on compte les Master et +, puis les
    divisions Diamant au-dessus (pages de 205 joueurs non triés), puis les joueurs de sa division qui ont
    plus de LP. Plus bas, il y a trop de joueurs pour la limite d'une clé personnelle."""

    def __init__(self):
        self.apex: dict[str, tuple[float, list[tuple[int, int, str]]]] = {}
        self.divisions: dict[tuple[str, str, str], tuple[float, list[dict] | None]] = {}

    async def _apex_rows(self, riot, platform: str) -> list[tuple[int, int, str]]:
        cached = self.apex.get(platform)
        if not cached or time.time() - cached[0] > LADDER_TTL:
            rows = []
            for order, tier in enumerate(APEX_TIERS):
                league = await riot.apex_league(tier.lower(), platform)
                rows += [(-(e.get("leaguePoints") or 0), order, e["puuid"])
                         for e in league.get("entries") or [] if e.get("puuid")]
            rows.sort()
            cached = (time.time(), rows)
            self.apex[platform] = cached
        return cached[1]

    async def _division(self, riot, platform: str, tier: str, division: str, budget: list[int]) -> list[dict] | None:
        """Tous les joueurs d'une division, ou None si elle dépasse le budget de pages restant."""
        key = (platform, tier, division)
        cached = self.divisions.get(key)
        if cached and time.time() - cached[0] < LADDER_TTL:
            if cached[1] is not None:
                budget[0] -= -(-len(cached[1]) // PAGE_SIZE) or 1
            return cached[1]
        players: list[dict] | None = []
        page = 1
        while True:
            if budget[0] <= 0:
                players = None
                break
            budget[0] -= 1
            batch = await riot.league_page(tier, division, page, platform)
            players += batch
            if len(batch) < PAGE_SIZE:
                break
            page += 1
        self.divisions[key] = (time.time(), players)
        return players

    async def position(self, riot, platform: str, puuid: str, entry: dict | None = None) -> tuple[int, int] | None:
        """(place, joueurs comptés) ; None si le joueur est trop bas ou si le calcul coûterait trop d'appels."""
        tier = (entry or {}).get("tier") or "MASTER"
        if tier not in LADDER_TIERS:
            return None
        apex = await self._apex_rows(riot, platform)
        if tier in APEX_TIERS:
            pos = next((i + 1 for i, (_, _, pu) in enumerate(apex) if pu == puuid), None)
            return (pos, len(apex)) if pos else None
        budget = [MAX_PAGES]
        above = len(apex)
        mine = entry.get("rank")
        for division in DIVISIONS:
            players = await self._division(riot, platform, tier, division, budget)
            if players is None:
                return None
            if division == mine:
                lp = entry.get("leaguePoints") or 0
                return above + sum((p.get("leaguePoints") or 0) > lp for p in players) + 1, above + len(players)
            above += len(players)
        return None


# Slug de serveur sur tactics.tools (https://tactics.tools/player/euw/Pseudo/TAG)
TACTICS_REGIONS = {"euw1": "euw", "eun1": "eune", "tr1": "tr", "ru": "ru", "me1": "me", "na1": "na", "br1": "br",
                   "la1": "lan", "la2": "las", "kr": "kr", "jp1": "jp", "oc1": "oce", "sg2": "sg", "tw2": "tw",
                   "vn2": "vn"}


def tactics_url(riot_id: str, platform: str) -> str | None:
    if "#" not in riot_id or platform not in TACTICS_REGIONS:
        return None
    name, tag = riot_id.rsplit("#", 1)
    return f"https://tactics.tools/player/{TACTICS_REGIONS[platform]}/{quote(name, safe='')}/{quote(tag, safe='')}"


def profile_view(riot_id: str, platform: str) -> discord.ui.View | None:
    url = tactics_url(riot_id, platform)
    if not url:
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Voir sur tactics.tools", url=url, emoji="📊"))
    return view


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


async def recent_ranked(riot, cache: MatchCache, puuid: str, platform: str, count: int = RECENT,
                        max_history: int = MAX_HISTORY) -> list[dict]:
    """Les `count` dernières ranked TFT, de la plus récente à la plus ancienne. L'historique de Riot mélange
    toutes les files (normales, Double Up…) : on le parcourt par paquets de 10, jusqu'à `max_history` parties."""
    ids = await riot.match_ids(puuid, platform, count=max_history)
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

    ranked: list[dict] = []
    for i in range(0, len(ids), BATCH):
        batch = [m for m in await asyncio.gather(*(one(x) for x in ids[i:i + BATCH])) if m]
        ranked += [m for m in batch if m["info"].get("queue_id") == RANKED_TFT_QUEUE]
        if len(ranked) >= count:
            break
    ranked.sort(key=lambda m: m["info"].get("game_datetime") or 0, reverse=True)
    return ranked[:count]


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


def progress(rows: list, today_start: float, week_start: float) -> list[str]:
    """« Aujourd'hui : −15 LP (2 parties) », « 7 derniers jours : +62 LP (9 parties) »."""
    lines = []
    for label, start in (("Aujourd'hui", today_start), ("7 derniers jours", week_start)):
        games = [r for r in rows if r["played_at"] >= start]
        if not games:
            lines.append(f"{label} : aucune ranked")
            continue
        known = [r["lp_delta"] for r in games if r["lp_delta"] is not None]
        total = sum(known)
        approx = "≈ " if len(known) < len(games) else ""
        sign = "+" if total > 0 else ("−" if total < 0 else "")
        lp = f"**{approx}{sign}{abs(total)} LP**" if known else "LP inconnus"
        lines.append(f"{label} : {lp} ({len(games)} partie{'s' if len(games) > 1 else ''})")
    return lines


def progress_bounds(now: float, tz) -> tuple[float, float]:
    """Début du jour (fuseau du récap) et il y a 7 jours."""
    today = dt.datetime.fromtimestamp(now, tz).date()
    start = dt.datetime.combine(today, dt.time(0), tz).timestamp()
    return start, now - 7 * 86400


def profile_bounds_now(tz_name: str | None) -> tuple[float, float]:
    import time
    from .recap import load_tz
    return progress_bounds(time.time(), load_tz(tz_name))


def placement_rows(placements: list[int], emojis, per_row: int = 10) -> list[str]:
    """Lignes de 10 placements (emojis « chiffre dans un carré », collés quand ce sont de vrais emojis)."""
    icons = [emojis.placement(p) for p in placements]
    sep = "" if all(i.startswith("<") for i in icons) else " "
    return [sep.join(icons[i:i + per_row]) for i in range(0, len(icons), per_row)]


def placement_square(place: int) -> str:
    return "🟨" if place == 1 else ("🟩" if place <= 4 else "🟥")


def fmt_pct(part: int, total: int) -> str:
    return f"{round(100 * part / total)} %" if total else "—"


def fmt_avg(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


async def queue_block(entry: dict, emojis: EmojiManager, ladder_line: str | None = None) -> str:
    emblem = await emojis.rank(entry.get("tier"))
    rank = rank_label(entry.get("tier"), entry.get("rank"), entry.get("leaguePoints"))
    wins, losses = int(entry.get("wins") or 0), int(entry.get("losses") or 0)
    games = wins + losses
    # Pour TFT, les « wins » de Riot sont les top 4 (1re à 4e place), pas les 1res places
    line2 = f"{games} parties · {wins} top 4 ({fmt_pct(wins, games)})" if games else "Aucune partie cette saison"
    lines = [f"{emblem} **{rank}**".strip(), line2] + ([ladder_line] if ladder_line else [])
    return "\n".join(lines)


async def profile_embed(name: str, platform: str, entries: list[dict], matches: list[dict], puuid: str,
                        data: GameData, emojis: EmojiManager, progress_lines: list[str] | None = None,
                        ladder: tuple[int, int] | None = None) -> discord.Embed:
    stats = summarize(matches, puuid)
    placements = stats["placements"]
    embed = discord.Embed(title=f"Profil — {discord.utils.escape_markdown(name)}", color=BLURPLE)

    # Rang de la saison (Classé, puis Double Up s'il existe)
    by_queue = {e.get("queueType"): e for e in entries or []}
    ranked = by_queue.get("RANKED_TFT")
    region = PLATFORM_TO_REGION.get(platform, platform.upper())
    ladder_line = f"🏆 **#{ladder[0]}** {region}" if ladder else None
    embed.add_field(name="Classé", value=await queue_block(ranked, emojis, ladder_line) if ranked else "Non classé",
                    inline=True)
    if by_queue.get("RANKED_TFT_DOUBLE_UP"):
        embed.add_field(name="Double Up", value=await queue_block(by_queue["RANKED_TFT_DOUBLE_UP"], emojis),
                        inline=True)

    # Progression en LP (joueurs suivis : le bot enregistre les LP de chaque partie)
    if progress_lines:
        embed.add_field(name="Progression", value="\n".join(progress_lines), inline=False)

    # Forme récente
    if placements:
        n = len(placements)
        top4 = sum(p <= 4 for p in placements)
        top1 = sum(p == 1 for p in placements)
        lines = ["*La plus récente à gauche*",
                 *placement_rows(placements, emojis),
                 f"Place moyenne **{fmt_avg(sum(placements) / n)}** · Top 4 **{fmt_pct(top4, n)}** · "
                 f"Top 1 **{fmt_pct(top1, n)}**"]
        s = streak(placements)
        if s:
            lines.append(f"🔥 {s[1]} top 4 d'affilée" if s[0] == "top" else f"🧊 {s[1]} bottom 4 d'affilée")
        embed.add_field(name=f"{n} dernières ranked" if n > 1 else "Dernière ranked",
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

    embed.set_footer(text=f"{region} | Ranked TFT | statistiques sur les {len(placements)} dernières ranked")
    return embed
