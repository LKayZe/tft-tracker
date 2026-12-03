"""Récap quotidien : à minuit, bilan des LP gagnés/perdus par joueur pendant la journée écoulée.

Le message n'est posté que sur les serveurs où au moins un joueur suivi a fait une ranked ce jour-là.
La vérification tourne dans la boucle de suivi (toutes les POLL_SECONDS) plutôt qu'avec un minuteur :
un redémarrage du bot autour de minuit ne fait donc pas sauter le récap.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord

from .assets import EmojiManager
from .db import Database
from .ranks import rank_label

log = logging.getLogger("tft-tracker")

DEFAULT_TZ = "Europe/Paris"
MAX_WAIT = 15 * 60          # à minuit, on attend jusqu'à 15 min que les dernières games soient traitées
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
GREEN, RED, GREY = 0x2ECC71, 0xE74C3C, 0x95A5A6


def load_tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Fuseau horaire %r inconnu pour le récap : utilisation de %s", name, DEFAULT_TZ)
        return ZoneInfo(DEFAULT_TZ)


def day_bounds(day: dt.date, tz: ZoneInfo) -> tuple[float, float]:
    """Début et fin (exclue) du jour en timestamps, changements d'heure compris (journées de 23 h ou 25 h)."""
    start = dt.datetime.combine(day, dt.time(0), tz)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tz)
    return start.timestamp(), end.timestamp()


def day_label(day: dt.date) -> str:
    return f"{JOURS[day.weekday()]} {day.day} {MOIS[day.month - 1]}"


def summarize(rows) -> list[dict]:
    """Regroupe les résultats par joueur : nombre de games, total de LP connus, placement moyen."""
    by_player: dict[str, dict] = {}
    for r in rows:
        s = by_player.setdefault(r["puuid"], {"player": r, "games": 0, "lp": 0, "unknown": 0, "placements": []})
        s["games"] += 1
        s["placements"].append(r["placement"])
        if r["lp_delta"] is None:
            s["unknown"] += 1
        else:
            s["lp"] += r["lp_delta"]
    for s in by_player.values():
        places = [p for p in s["placements"] if p]
        s["avg"] = sum(places) / len(places) if places else None
    # Les plus gros gains d'abord ; à égalité, celui qui a le plus joué
    return sorted(by_player.values(), key=lambda s: (s["lp"], s["games"]), reverse=True)


async def recap_embed(day: dt.date, summary: list[dict], emojis: EmojiManager) -> discord.Embed:
    lines = []
    for s in summary:
        p = s["player"]
        lp = s["lp"]
        icon = "🟢" if lp > 0 else "🔴" if lp < 0 else "⚪"
        games = f"{s['games']} game{'s' if s['games'] > 1 else ''}"
        avg = " · moy. " + f"{s['avg']:.1f}".replace(".", ",") if s["avg"] else ""
        unknown = f" · {s['unknown']} sans LP connus" if s["unknown"] else ""
        if p["tier"]:
            e = await emojis.rank(p["tier"]) or ""
            now = f"\n└ maintenant {e} {rank_label(p['tier'], p['rank'], p['lp'])}".replace("  ", " ")
        else:
            now = ""
        lp_txt = f"{lp:+d}" if lp else "0"
        lines.append(f"{icon} **{p['game_name']}#{p['tag_line']}** : **{lp_txt} LP** ({games}{avg}{unknown}){now}")
    total = sum(s["lp"] for s in summary)
    embed = discord.Embed(
        title=f"📅 Récap du {day_label(day)}",
        description="\n".join(lines)[:4096],
        color=GREEN if total > 0 else RED if total < 0 else GREY,
    )
    n_games = sum(s["games"] for s in summary)
    embed.set_footer(text=f"{n_games} ranked jouée(s) · {len(summary)} joueur(s)")
    return embed


class DailyRecap:
    def __init__(self, client: discord.Client, db: Database, emojis: EmojiManager, tz_name: str | None = None):
        self.client = client
        self.db = db
        self.emojis = emojis
        self.tz = load_tz(tz_name)

    async def check(self, now: float | None = None) -> None:
        """À appeler régulièrement : poste le récap de la veille une fois par jour, juste après minuit."""
        now = now or time.time()
        today = dt.datetime.fromtimestamp(now, self.tz).date()
        yesterday = today - dt.timedelta(days=1)
        last = self.db.get_meta("recap_last_day")
        if last is None:
            # Premier démarrage : pas de récap pour une journée que le bot n'a pas forcément suivie en entier
            self.db.set_meta("recap_last_day", yesterday.isoformat())
            return
        if last >= yesterday.isoformat():
            return
        # Une game finie à 23 h 58 n'est souvent publiée par Riot que quelques minutes plus tard :
        # on attend que la file des résultats soit vide, au plus MAX_WAIT après minuit.
        midnight, _ = day_bounds(today, self.tz)
        if self.db.has_pending() and now - midnight < MAX_WAIT:
            return
        # Si le bot était éteint plusieurs jours, seul le dernier jour complet est récapitulé (pas de rafale)
        self.db.set_meta("recap_last_day", yesterday.isoformat())
        await self.post(yesterday)

    async def post(self, day: dt.date) -> int:
        """Poste le récap du jour sur chaque serveur où quelqu'un a joué. Renvoie le nombre de messages."""
        start, end = day_bounds(day, self.tz)
        sent = 0
        for guild_id in self.db.guilds_with_channel():
            summary = summarize(self.db.guild_results_between(guild_id, start, end))
            if not summary:
                continue                    # personne n'a joué sur ce serveur : pas de message
            channel = self.client.get_channel(self.db.get_channel(guild_id))
            if channel is None:
                continue
            try:
                await channel.send(embed=await recap_embed(day, summary, self.emojis))
                sent += 1
            except discord.HTTPException as exc:
                log.warning("Récap du %s non envoyé sur %s : %s", day, guild_id, exc)
        if sent:
            log.info("Récap du %s posté sur %d serveur(s)", day, sent)
        return sent
