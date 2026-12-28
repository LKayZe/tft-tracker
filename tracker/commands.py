"""Commandes slash."""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from . import embeds
from .lobby import lobby_view
from .profile import LADDER_TIERS, profile_bounds_now, profile_embed, profile_view, progress, recent_ranked
from .ranks import rank_label
from .riot import PLATFORM_TO_REGION, RANKED_TFT_QUEUE, REGIONS, RiotError

if TYPE_CHECKING:
    from bot import TrackerBot

log = logging.getLogger(__name__)

REGION_CHOICES = [app_commands.Choice(name=r, value=r) for r in REGIONS]
KEY_PATTERN = r"RGAPI-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def parse_riot_id(riot_id: str) -> tuple[str, str] | None:
    if "#" not in riot_id:
        return None
    name, tag = riot_id.rsplit("#", 1)
    name, tag = name.strip(), tag.strip()
    return (name, tag) if name and tag else None


def register(bot: "TrackerBot") -> None:
    tree = bot.tree

    async def tracked_autocomplete(inter: discord.Interaction, current: str):
        rows = bot.db.guild_players(inter.guild_id) if inter.guild_id else []
        ids = [f"{r['game_name']}#{r['tag_line']}" for r in rows]
        return [app_commands.Choice(name=i, value=i) for i in ids if current.lower() in i.lower()][:25]

    def find_player(inter: discord.Interaction, riot_id: str):
        parsed = parse_riot_id(riot_id)
        return bot.db.find_tracked(inter.guild_id, *parsed) if parsed else None

    @tree.command(name="setchannel", description="Choisir le salon où le bot poste les games")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(salon="Salon cible (par défaut : celui-ci)")
    async def setchannel(inter: discord.Interaction, salon: discord.TextChannel | None = None):
        channel = salon or inter.channel
        bot.db.set_channel(inter.guild_id, channel.id)
        await inter.response.send_message(f"✅ Les games seront postées dans {channel.mention}.")

    @tree.command(name="track", description="Suivre les ranked TFT d'un joueur")
    @app_commands.guild_only()
    @app_commands.describe(riot_id="Riot ID, ex : Pseudo#EUW", region="Serveur du joueur")
    @app_commands.choices(region=REGION_CHOICES)
    async def track(inter: discord.Interaction, riot_id: str, region: app_commands.Choice[str] | None = None):
        parsed = parse_riot_id(riot_id)
        if not parsed:
            await inter.response.send_message("❌ Format attendu : `Pseudo#TAG`", ephemeral=True)
            return
        await inter.response.defer()
        platform = REGIONS[region.value if region else bot.config.default_region][0]
        try:
            account = await bot.riot.account_by_riot_id(*parsed, platform)
            if not account:
                await inter.followup.send(f"❌ Joueur `{riot_id}` introuvable.")
                return
            puuid = account["puuid"]
            entry = await bot.riot.ranked_entry(puuid, platform)
            ids = await bot.riot.match_ids(puuid, platform, count=1)
        except RiotError as exc:
            await inter.followup.send(f"❌ Erreur API Riot ({exc.status}). Clé invalide ?")
            return
        bot.db.upsert_player(puuid, account["gameName"], account["tagLine"], platform)
        bot.db.save_rank(puuid, entry)
        if bot.db.get_player(puuid)["last_match_id"] is None:
            bot.db.set_last_match(puuid, ids[0] if ids else None)
        added = bot.db.track(inter.guild_id, puuid, inter.user.id)
        rank = entry and rank_label(entry["tier"], entry["rank"], entry["leaguePoints"]) or "Non classé"
        e = await bot.emoji_mgr.rank(entry["tier"] if entry else None)
        msg = (f"✅ **{account['gameName']}#{account['tagLine']}** est maintenant suivi — {e} {rank}"
               if added else f"ℹ️ **{account['gameName']}#{account['tagLine']}** était déjà suivi.")
        if not bot.db.get_channel(inter.guild_id):
            msg += "\n⚠️ Aucun salon configuré : utilise `/setchannel`."
        await inter.followup.send(msg)

    @tree.command(name="untrack", description="Arrêter de suivre un joueur")
    @app_commands.guild_only()
    @app_commands.autocomplete(riot_id=tracked_autocomplete)
    async def untrack(inter: discord.Interaction, riot_id: str):
        player = find_player(inter, riot_id)
        if not player:
            await inter.response.send_message("❌ Ce joueur n'est pas suivi ici.", ephemeral=True)
            return
        bot.db.untrack(inter.guild_id, player["puuid"])
        await inter.response.send_message(f"🗑️ {player['game_name']}#{player['tag_line']} n'est plus suivi.")

    @tree.command(name="list", description="Joueurs suivis sur ce serveur")
    @app_commands.guild_only()
    async def list_cmd(inter: discord.Interaction):
        rows = bot.db.guild_players(inter.guild_id)
        if not rows:
            await inter.response.send_message("Personne n'est suivi. Ajoute quelqu'un avec `/track`.")
            return
        lines = [f"{'🔴 ' if r['live_game_id'] else ''}**{r['game_name']}#{r['tag_line']}** "
                 f"({PLATFORM_TO_REGION.get(r['platform'], r['platform'])}) — "
                 f"{rank_label(r['tier'], r['rank'], r['lp'])}" for r in rows]
        await inter.response.send_message(embed=discord.Embed(
            title=f"👀 {len(rows)} joueur(s) suivi(s)", description="\n".join(lines)[:4096], color=embeds.BLURPLE))

    @tree.command(name="leaderboard", description="Classement des joueurs suivis")
    @app_commands.guild_only()
    async def leaderboard(inter: discord.Interaction):
        await inter.response.defer()
        # Rang frais pour l'affichage uniquement : on ne touche pas au rang de référence
        # enregistré en base, qui sert à calculer les LP de la prochaine game.
        rows = []
        for r in bot.db.guild_players(inter.guild_id):
            row = dict(r)
            if not bot.db.pending_for(r["puuid"]):
                try:
                    e = await bot.riot.ranked_entry(r["puuid"], r["platform"]) or {}
                    row.update(tier=e.get("tier"), rank=e.get("rank"), lp=e.get("leaguePoints"),
                               wins=e.get("wins"), losses=e.get("losses"))
                except RiotError as exc:
                    log.warning("Leaderboard, rang de %s : %s", r["game_name"], exc)
            rows.append(row)
        await inter.followup.send(embed=await embeds.leaderboard_embed(rows, bot.emoji_mgr))

    @tree.command(name="diagnostic", description="Tester ce que l'API Riot répond pour un joueur")
    @app_commands.guild_only()
    @app_commands.describe(riot_id="Riot ID, ex : Pseudo#EUW", region="Serveur du joueur")
    @app_commands.choices(region=REGION_CHOICES)
    @app_commands.autocomplete(riot_id=tracked_autocomplete)
    async def diagnostic(inter: discord.Interaction, riot_id: str, region: app_commands.Choice[str] | None = None):
        parsed = parse_riot_id(riot_id)
        if not parsed:
            await inter.response.send_message("❌ Format attendu : `Pseudo#TAG`", ephemeral=True)
            return
        await inter.response.defer()
        tracked = bot.db.find_tracked(inter.guild_id, *parsed)
        platform = REGIONS[region.value][0] if region else (
            tracked["platform"] if tracked else REGIONS[bot.config.default_region][0])
        acc_host, match_host = REGIONS[PLATFORM_TO_REGION[platform]][1:]
        ok = lambda s: "✅" if s == 200 else ("➖" if s == 404 else "❌")  # noqa: E731
        lines = [f"Plateforme : `{platform}` · comptes : `{acc_host}` · matchs : `{match_host}`"]

        s, acc = await bot.riot.raw_status(
            acc_host, f"/riot/account/v1/accounts/by-riot-id/{quote(parsed[0])}/{quote(parsed[1])}")
        lines.append(f"{ok(s)} Compte (account-v1) : **{s}**")
        if s != 200:
            await inter.followup.send("\n".join(lines))
            return
        puuid = acc["puuid"]

        s, body = await bot.riot.raw_status(platform, f"/tft/league/v1/by-puuid/{puuid}")
        queues = ", ".join(f"{e.get('queueType')} {e.get('tier', '')} {e.get('rank', '')} "
                           f"{e.get('leaguePoints', '')} LP" for e in body) if isinstance(body, list) else ""
        lines.append(f"{ok(s)} Rang (tft-league-v1) : **{s}** — {queues or 'aucune entrée classée'}")

        s, body = await bot.riot.raw_status(platform, f"/lol/spectator/tft/v5/active-games/by-puuid/{puuid}")
        live = (f"en game, file {body.get('gameQueueConfigId')}" if s == 200 and isinstance(body, dict)
                else "pas en game" if s == 404 else "refusé par Riot")
        lines.append(f"{ok(s)} Game en cours (spectator-tft-v5) : **{s}** — {live}")


        s, ids = await bot.riot.raw_status(match_host, f"/tft/match/v1/matches/by-puuid/{puuid}/ids?count=5")
        lines.append(f"{ok(s)} Historique (tft-match-v1) : **{s}** — "
                     f"{len(ids) if isinstance(ids, list) else 0} match(s)")
        if s == 200 and ids:
            s, m = await bot.riot.raw_status(match_host, f"/tft/match/v1/matches/{ids[0]}")
            q = m.get("info", {}).get("queue_id") if isinstance(m, dict) else None
            lines.append(f"{ok(s)} Dernier match `{ids[0]}` : **{s}** — file {q} "
                         f"({'ranked' if q == RANKED_TFT_QUEUE else 'pas ranked'})")
        await inter.followup.send(embed=discord.Embed(
            title=f"🩺 Diagnostic API Riot — {riot_id}", description="\n".join(lines), color=embeds.BLURPLE))

    @tree.command(name="lastgame", description="Afficher la dernière ranked d'un joueur suivi")
    @app_commands.guild_only()
    @app_commands.autocomplete(riot_id=tracked_autocomplete)
    async def lastgame(inter: discord.Interaction, riot_id: str):
        player = find_player(inter, riot_id)
        if not player:
            await inter.response.send_message("❌ Ce joueur n'est pas suivi ici.", ephemeral=True)
            return
        await inter.response.defer()
        puuid, platform = player["puuid"], player["platform"]
        await bot.data.refresh()
        try:
            match = None
            for mid in (await bot.riot.match_ids(puuid, platform, count=10))[:6]:
                m = await bot.riot.match(mid, platform)
                if m and m["info"].get("queue_id") == RANKED_TFT_QUEUE:
                    match = m
                    break
            entry = await bot.riot.ranked_entry(puuid, platform)
        except RiotError as exc:
            await inter.followup.send(f"❌ Erreur API Riot ({exc.status}).")
            return
        if not match:
            await inter.followup.send("Aucune ranked récente trouvée.")
            return
        bot.data.save_match(match)
        saved = bot.db.get_result(match["metadata"]["match_id"], puuid)
        delta = saved["lp_delta"] if saved else None
        note = (f"Variation enregistrée : {delta:+d} LP" if delta is not None
                else "Rang actuel (variation de LP inconnue pour cette game)")
        emb = await embeds.result_embed(match, puuid, platform, bot.data, bot.emoji_mgr,
                                        before=None, after=entry, delta=None, rank_note=note,
                                        display_name=f"{player['game_name']}#{player['tag_line']}")
        view = lobby_view(match["metadata"]["match_id"])
        await inter.followup.send(embed=emb, **({"view": view} if view else {}))


    @tree.command(name="profil", description="Fiche d'un joueur : rang, forme récente, synergies et champions préférés")
    @app_commands.guild_only()
    @app_commands.describe(riot_id="Riot ID, ex : Pseudo#EUW (suivi ou non)", region="Serveur du joueur")
    @app_commands.choices(region=REGION_CHOICES)
    @app_commands.autocomplete(riot_id=tracked_autocomplete)
    async def profil(inter: discord.Interaction, riot_id: str, region: app_commands.Choice[str] | None = None):
        parsed = parse_riot_id(riot_id)
        if not parsed:
            await inter.response.send_message("❌ Format attendu : `Pseudo#TAG`", ephemeral=True)
            return
        await inter.response.defer()
        tracked = bot.db.find_tracked(inter.guild_id, *parsed)
        platform = REGIONS[region.value][0] if region else (
            tracked["platform"] if tracked else REGIONS[bot.config.default_region][0])
        try:
            if tracked and not region:
                puuid, name = tracked["puuid"], f"{tracked['game_name']}#{tracked['tag_line']}"
            else:
                acc = await bot.riot.account_by_riot_id(*parsed, platform)
                if not acc:
                    await inter.followup.send(f"❌ Riot ID introuvable : `{riot_id}`")
                    return
                puuid, name = acc["puuid"], f"{acc.get('gameName', parsed[0])}#{acc.get('tagLine', parsed[1])}"
            await bot.data.refresh()
            entries = await bot.riot.ranked_entries(puuid, platform)
            matches = await recent_ranked(bot.riot, bot.matches, puuid, platform)
        except RiotError as exc:
            await inter.followup.send(f"❌ Erreur API Riot ({exc.status}).")
            return
        progress_lines = None
        if tracked and tracked["puuid"] == puuid:
            today_start, week_start = profile_bounds_now(bot.config.recap_tz)
            progress_lines = progress(bot.db.player_results_since(puuid, week_start), today_start, week_start)
        ladder = None
        solo = next((e for e in entries if e.get("queueType") == "RANKED_TFT"), None)
        if solo and solo.get("tier") in LADDER_TIERS:
            try:
                ladder = await bot.ladder.position(bot.riot, platform, puuid, solo)
            except RiotError as exc:
                log.info("Classement Master+ indisponible : %s", exc)
        embed = await profile_embed(name, platform, entries, matches, puuid, bot.data, bot.emoji_mgr,
                                    progress_lines, ladder)
        view = profile_view(name, platform)
        await inter.followup.send(embed=embed, **({"view": view} if view else {}))

    @tree.command(name="refresh", description="Régénérer les dernières cartes de résultat de ce salon")
    @app_commands.guild_only()
    @app_commands.describe(nombre="Nombre de cartes à régénérer (1 à 20, par défaut 5)")
    async def refresh(inter: discord.Interaction, nombre: app_commands.Range[int, 1, 20] = 5):
        await inter.response.defer(ephemeral=True, thinking=True)
        await bot.data.refresh(force=True)      # retélécharge noms et icônes (au plus toutes les 10 min)
        bot.emoji_mgr.reset_failures()
        done, skipped = 0, []
        async for msg in inter.channel.history(limit=200):
            if done >= nombre:
                break
            if msg.author.id != bot.user.id or not msg.embeds:
                continue
            card = embeds.parse_result_card(msg.embeds[0])
            if not card:
                continue                               # pas une carte de résultat
            match_id, riot_id = card
            player = find_player(inter, riot_id)
            if not player:
                skipped.append(f"{riot_id} (plus suivi)")
                continue
            try:
                match = await bot.riot.match(match_id, player["platform"])
            except RiotError as exc:
                skipped.append(f"{riot_id} (API Riot {exc.status})")
                continue
            if not match:
                skipped.append(f"{riot_id} (match introuvable)")
                continue
            bot.data.save_match(match)
            res = bot.db.get_result(match_id, player["puuid"])
            if res is not None and res["rank_after"] is not None:
                before, after = json.loads(res["rank_before"]), json.loads(res["rank_after"])
                delta, note = res["lp_delta"], res["rank_note"]
            else:                                      # ancienne carte : rang de l'époque non enregistré
                before, delta = None, res["lp_delta"] if res is not None else None
                try:
                    after = await bot.riot.ranked_entry(player["puuid"], player["platform"])
                except RiotError:
                    after = None
                note = (f"Variation enregistrée : {delta:+d} LP" if delta is not None else None)
            new = await embeds.result_embed(match, player["puuid"], player["platform"], bot.data, bot.emoji_mgr,
                                            before=before, after=after, delta=delta, rank_note=note,
                                            display_name=f"{player['game_name']}#{player['tag_line']}")
            try:
                await msg.edit(embed=new, view=lobby_view(match_id))     # ajoute aussi le bouton « Voir le lobby »
                done += 1
            except discord.HTTPException as exc:
                skipped.append(f"{riot_id} (édition refusée : {exc.status})")
        text = f"✅ {done} carte(s) régénérée(s)."
        if skipped:
            text += "\nIgnorées : " + ", ".join(skipped)
        if not done and not skipped:
            text = "Aucune carte de résultat trouvée dans les 200 derniers messages de ce salon."
        await inter.followup.send(text, ephemeral=True)

    # --- /setkey : uniquement sur le serveur du propriétaire, uniquement pour lui --------------------------------
    owner_guild, owner_id = bot.config.key_alert_guild_id, bot.config.key_alert_user_id
    if owner_guild and owner_id:
        @app_commands.command(name="setkey", description="Remplacer la clé API Riot (réservé au propriétaire du bot)")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.describe(cle="Nouvelle clé, ex : RGAPI-xxxxxxxx-xxxx-…")
        async def setkey(inter: discord.Interaction, cle: str):
            # Discord n'affiche la commande que sur ce serveur et aux gestionnaires, mais ces réglages
            # peuvent être modifiés par un admin : on revérifie ici serveur ET personne.
            if inter.guild_id != owner_guild or inter.user.id != owner_id:
                log.warning("/setkey refusé pour %s sur le serveur %s", inter.user.id, inter.guild_id)
                await inter.response.send_message("⛔ Commande réservée au propriétaire du bot.", ephemeral=True)
                return
            cle = cle.strip()
            if not re.fullmatch(KEY_PATTERN, cle):
                await inter.response.send_message(
                    "❌ Ça ne ressemble pas à une clé Riot (format `RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`).",
                    ephemeral=True)
                return
            await inter.response.defer(ephemeral=True, thinking=True)
            _, message = await bot.keywatch.set_key(cle)
            await inter.followup.send(message, ephemeral=True)

        tree.add_command(setkey, guild=discord.Object(id=owner_guild))
