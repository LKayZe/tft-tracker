"""Construction des messages Discord (embeds)."""
from __future__ import annotations

import datetime as dt
import logging
import re

import discord

from .assets import EmojiManager, GameData
from .ranks import absolute_lp, average_rank, ordinal_fr, rank_label
from .riot import PLATFORM_TO_REGION

_MISSING_LOGGED: set[str] = set()     # objets sans icône déjà signalés dans les logs
log = logging.getLogger("tft-tracker")

STYLE_NAMES = {1: "bronze", 2: "silver", 3: "gold", 4: "prismatic"}
GOLD, GREEN, RED, BLURPLE, GREY = 0xF1C40F, 0x2ECC71, 0xE74C3C, 0x5865F2, 0x95A5A6


def placement_color(placement: int) -> int:
    if placement == 1:
        return GOLD
    return GREEN if placement <= 4 else RED


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 60}m {seconds % 60:02d}s"


def entry_label(entry: dict | None) -> str:
    if not entry:
        return "Non classé"
    return rank_label(entry.get("tier"), entry.get("rank"), entry.get("leaguePoints"))


async def rank_change_line(
    emojis: EmojiManager, before: dict | None, after: dict | None, delta: int | None, note: str | None
) -> str:
    e_after = await emojis.rank(after.get("tier") if after else None)
    if before and after and delta is not None:
        e_before = await emojis.rank(before.get("tier"))
        sign = f"{delta:+d}"
        return f"{e_before} {entry_label(before)} → {e_after} {entry_label(after)} (**{sign} LP**)"
    line = f"{e_after} {entry_label(after)}".strip()
    if note:
        line += f"\n-# {note}"
    return line


async def unit_lines(units: list[dict], data: GameData, emojis: EmojiManager, with_items=True) -> list[str]:
    lines = []
    for u in units:
        api = u.get("character_id", "?")
        info = data.unit(api)
        icon = await emojis.from_url("c", api, info["icon"])
        stars = "⭐" * int(u.get("tier") or 1)
        line = f"{icon} {info['name']} {stars}".strip()
        if with_items:
            # Icône quand elle existe, sinon le nom de l'objet (objet par objet)
            icons, missing = [], []
            for it in u.get("itemNames") or []:
                idata = data.item(it)
                icon = await emojis.from_url("i", it, idata["icon"])
                (icons if icon else missing).append(icon or idata["name"])
                if not icon and it not in _MISSING_LOGGED:
                    _MISSING_LOGGED.add(it)
                    log.info("Objet sans icône : %s (%s, icône %s)", it, idata["name"],
                             "introuvable" if not idata["icon"] else "non téléchargeable")
            if icons:
                line += " " + " ".join(icons)
            if missing:
                line += f" ({', '.join(missing)})"
        lines.append(line)
    return lines


async def trait_line(traits: list[dict], data: GameData, emojis: EmojiManager) -> str:
    active = [t for t in traits if int(t.get("style") or 0) > 0]
    active.sort(key=lambda t: (int(t.get("style") or 0), int(t.get("num_units") or 0)), reverse=True)
    parts = []
    for t in active:
        style = "unique" if int(t.get("tier_total") or 0) == 1 else STYLE_NAMES.get(int(t["style"]), "bronze")
        api = t.get("name", "?")
        info = data.trait(api)
        icon = await emojis.trait_icon(api, style, info["icon"])
        parts.append(f"{icon} {info['name']} ({t.get('num_units', 0)})")
    return ", ".join(parts) or "—"


async def result_embed(
    match: dict,
    puuid: str,
    platform: str,
    data: GameData,
    emojis: EmojiManager,
    *,
    before: dict | None,
    after: dict | None,
    delta: int | None,
    rank_note: str | None = None,
    display_name: str | None = None,
) -> discord.Embed:
    info = match["info"]
    me = next(p for p in info["participants"] if p["puuid"] == puuid)
    placement = int(me.get("placement") or 8)
    if hasattr(data, "fill_icons"):     # icônes d'un set que l'ancien export ne connaît pas encore
        units_api = [u.get("character_id", "") for u in me.get("units") or []]
        items_api = [i for u in me.get("units") or [] for i in u.get("itemNames") or []]
        traits_api = [t.get("name", "") for t in me.get("traits") or [] if int(t.get("style") or 0) > 0]
        await data.fill_icons(units_api, items_api, info.get("tft_set_number"), traits_api)
    name = display_name or f"{me.get('riotIdGameName', '?')}#{me.get('riotIdTagline', '?')}"

    stats = [f"⏱️ Durée : {fmt_duration(info.get('game_length', 0))}", f"Niveau {me.get('level', '?')}"]
    damage = me.get("total_damage_to_players")
    if damage:  # Riot renvoie parfois 0 ou rien : on n'affiche pas un faux « 0 dégâts »
        stats.append(f"{damage} dégâts infligés")
    header = [" · ".join(stats)]
    rank_block = ["**Changement de rang**",
                  await rank_change_line(emojis, before, after, delta, rank_note)]
    augments = []
    for a in me.get("augments") or []:
        adata = data.item(a)
        icon = await emojis.from_url("a", a, adata["icon"])
        augments.append(f"{icon} {adata['name']}".strip())
    aug_block = ["**Augments**", " · ".join(augments)] if augments else []
    trait_block = ["**Traits actifs**", await trait_line(me.get("traits") or [], data, emojis)]

    units = me.get("units") or []
    for with_items in (True, False):
        comp_block = ["**Composition**", *(await unit_lines(units, data, emojis, with_items))]
        description = "\n".join(header + [""] + rank_block + [""] + comp_block + [""]
                                + (aug_block + [""] if aug_block else []) + trait_block)
        if len(description) <= 4000:
            break
    description = description[:4096]

    embed = discord.Embed(
        title=f"{name} — {ordinal_fr(placement)} place",
        description=description,
        color=placement_color(placement),
    )
    thumb = data.companion_icon(me.get("companion"))
    if thumb:
        embed.set_thumbnail(url=thumb)
    match_id = match.get("metadata", {}).get("match_id", "?")
    region = PLATFORM_TO_REGION.get(platform, platform.upper())
    embed.set_footer(text=f"{region} | Ranked TFT | {match_id}")
    ts = info.get("game_datetime")
    if ts:
        embed.timestamp = dt.datetime.fromtimestamp(ts / 1000, tz=dt.timezone.utc)
    return embed


async def live_embed(players: list, game: dict, emojis: EmojiManager, platform: str,
                     lobby_ranks: dict[str, dict | None] | None = None) -> discord.Embed:
    """Début de partie : les joueurs suivis, et tout le lobby quand Riot le donne (spectator-tft-v5)."""
    tracked = {p["puuid"]: p for p in players}
    participants = [p for p in game.get("participants") or [] if p.get("puuid")]
    lobby_ranks = lobby_ranks or {}
    lines, values = [], []
    if participants:
        rows = []
        for part in participants:
            pu = part["puuid"]
            if pu in tracked:                                    # rang frais de la base pour nos joueurs
                t = tracked[pu]
                entry = {"tier": t["tier"], "rank": t["rank"], "leaguePoints": t["lp"]} if t["tier"] else None
                name = f"{t['game_name']}#{t['tag_line']}"
            else:
                entry = lobby_ranks.get(pu)
                name = part.get("riotId") or "Joueur inconnu"
            value = absolute_lp(entry["tier"], entry.get("rank"), entry.get("leaguePoints")) if entry else None
            known = pu in tracked or pu in lobby_ranks          # rang lu (éventuellement « non classé »)
            rows.append((value, name, entry, pu in tracked, known))
            if value is not None:
                values.append(value)
        rows.sort(key=lambda r: -1 if r[0] is None else r[0], reverse=True)
        for value, name, entry, is_tracked, known in rows:
            label = discord.utils.escape_markdown(name)
            if entry and entry.get("tier"):
                e = await emojis.rank(entry["tier"])
                rank = f"{e} {rank_label(entry['tier'], entry.get('rank'), entry.get('leaguePoints'))}".strip()
            else:
                rank = "Non classé" if known else "rang inconnu"
            lines.append(f"{'🎯 **' + label + '**' if is_tracked else label} — {rank}")
    else:
        for p in players:
            e = await emojis.rank(p["tier"])
            lines.append(f"**{p['game_name']}#{p['tag_line']}** — {e} "
                         f"{rank_label(p['tier'], p['rank'], p['lp'])}".replace("  ", " "))
    title = "🎮 Ranked TFT en cours" if len(players) == 1 else f"🎮 {len(players)} joueurs dans la même ranked !"
    embed = discord.Embed(title=title, description="\n".join(lines), color=BLURPLE)
    start = int(game.get("gameStartTime") or 0) // 1000
    if start > 0:
        embed.add_field(name="Lancée", value=f"<t:{start}:R>")
    if participants and values:
        embed.add_field(name="Rang moyen du lobby", value=average_rank(values))
    region = PLATFORM_TO_REGION.get(platform, platform.upper())
    embed.set_footer(text=f"{region} | Ranked TFT | {game.get('platformId', '')}_{game.get('gameId', '')}")
    return embed


def mark_live_finished(embed: discord.Embed) -> discord.Embed:
    embed.title = "🏁 " + (embed.title or "").lstrip("🎮 ").replace("en cours", "terminée")
    embed.color = GREY
    for i, f in enumerate(embed.fields):
        if f.name == "Lancée":
            embed.remove_field(i)
            break
    embed.add_field(name="Statut", value="Game terminée — résultats ci-dessous")
    return embed


async def leaderboard_embed(players: list, emojis: EmojiManager) -> discord.Embed:
    def key(p):
        v = absolute_lp(p["tier"], p["rank"], p["lp"])
        return (v is not None, v or 0)

    ranked = sorted(players, key=key, reverse=True)
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for i, p in enumerate(ranked):
        pos = medals[i] if i < 3 else f"{i + 1}."
        region = PLATFORM_TO_REGION.get(p["platform"], p["platform"].upper())
        e = await emojis.rank(p["tier"]) or "⚪"
        if p["tier"]:
            stats = (f"{e} {rank_label(p['tier'], p['rank'], with_lp=False)} {p['lp'] or 0} LP"
                     f" — {p['wins'] or 0}V / {p['losses'] or 0}D")
        else:
            stats = f"{e} Non classé"
        lines.append(f"{pos} **{p['game_name']}#{p['tag_line']}** ({region})\n{stats}")
    values = [v for v in (absolute_lp(p["tier"], p["rank"], p["lp"]) for p in players) if v is not None]
    embed = discord.Embed(title="🏆 Classement TFT", description="\n".join(lines)[:4096] or "Personne n'est suivi.",
                          color=GOLD)
    embed.set_footer(text=f"{len(players)} joueur(s) suivi(s) | Rang moyen : {average_rank(values)}")
    return embed


def parse_result_card(embed: discord.Embed) -> tuple[str, str] | None:
    """(match_id, riot_id) d'une carte de résultat déjà postée, sinon None."""
    m_id = re.search(r"Ranked TFT \| (\S+_\d+)$", (embed.footer.text if embed.footer else None) or "")
    m_name = re.match(r"(.+#\S+) — .*place", embed.title or "")
    if not m_id or not m_name:
        return None
    return m_id.group(1), m_name.group(1)
