"""Boucle de suivi : détecte les games en cours et publie les résultats."""
from __future__ import annotations

import logging
import time
from collections import defaultdict

import discord

from . import embeds
from .lobby import lobby_view
from .assets import EmojiManager, GameData
from .db import Database
from .keywatch import key_hash
from .ranks import games_played, lp_delta
from .riot import RANKED_TFT_QUEUE, RiotClient, RiotError

log = logging.getLogger(__name__)

MATCH_GIVE_UP = 45 * 60   # abandon si le match n'apparaît pas dans l'API après 45 min
LP_RETRIES = 6            # nb de tours à attendre la mise à jour des LP côté Riot
SPECTATOR_RETRY = 30 * 60  # si spectator est refusé, on réessaie toutes les 30 min


class Poller:
    def __init__(self, client: discord.Client, db: Database, riot: RiotClient,
                 data: GameData, emojis: EmojiManager, history_every: int):
        self.client = client
        self.db = db
        self.riot = riot
        self.data = data
        self.emojis = emojis
        self.history_every = history_every
        self.cycle = 0
        self.spectator_off_until = 0.0   # Riot refuse parfois spectator-tft (403)
        self.last_invalid_try = 0.0

    @property
    def spectator_enabled(self) -> bool:
        return time.time() >= self.spectator_off_until

    async def tick(self) -> None:
        self.cycle += 1
        if self.riot.key_invalid and time.time() - self.last_invalid_try < 600:
            return                      # clé refusée : on ne martèle pas l'API, essai toutes les 10 min
        self.last_invalid_try = time.time() if self.riot.key_invalid else 0.0
        await self.data.refresh()
        await self.sync_puuids()
        new_live: dict[str, list] = defaultdict(list)
        live_games: dict[str, dict] = {}
        ended: set[str] = set()
        # Sans spectator, l'historique devient la seule source : on le vérifie à chaque tour
        history_every = self.history_every if self.spectator_enabled else 1

        for p in self.db.active_players():
            puuid, platform = p["puuid"], p["platform"]
            game = None
            if self.spectator_enabled:
                try:
                    game = await self.riot.active_game(puuid, platform)
                except RiotError as exc:
                    if exc.status == 403:
                        self.spectator_off_until = time.time() + SPECTATOR_RETRY
                        log.warning(
                            "Riot refuse spectator-tft-v5 (403) alors que la "
                            "clé fonctionne. Détection des games en cours désactivée (nouvel essai dans %d min) ; "
                            "les résultats de fin de game passent par l'historique des matchs.",
                            SPECTATOR_RETRY // 60,
                        )
                        history_every = 1
                    else:
                        log.warning("Spectator %s#%s : %s", p["game_name"], p["tag_line"], exc)
                        if exc.status == 400:                    # PUUID chiffré pour une autre clé
                            self.db.set_meta("puuid_key", "")
                        continue

            in_ranked = bool(game) and game.get("gameQueueConfigId") == RANKED_TFT_QUEUE
            game_id = game.get("gameId") if in_ranked else None

            # La game suivie précédemment est terminée (ou il en a relancé une autre)
            if p["live_game_id"] and p["live_game_id"] != game_id and self.spectator_enabled:
                key = f"{p['live_platform']}_{p['live_game_id']}"
                self.db.add_pending(key, puuid)
                self.db.set_live(puuid, None, None)
                ended.add(key)

            if in_ranked and p["live_game_id"] != game_id:
                await self._refresh_rank(puuid, platform)
                self.db.set_live(puuid, game_id, game.get("platformId", platform.upper()))
                key = f"{game.get('platformId', platform.upper())}_{game_id}"
                new_live[key].append(puuid)
                live_games[key] = game
            elif not in_ranked and self.cycle % history_every == 0 and not self.db.pending_for(puuid):
                # Filet de sécurité si spectator a raté la game
                try:
                    ids = await self.riot.match_ids(puuid, platform, count=1)
                except RiotError as exc:
                    log.warning("Historique %s : %s", p["game_name"], exc)
                    ids = []
                if ids and ids[0] != p["last_match_id"] and not self.db.has_result(ids[0], puuid):
                    self.db.add_pending(ids[0], puuid)

        for key, puuids in new_live.items():
            await self._post_live(key, puuids, live_games[key])
        for key in ended:
            await self._finish_live(key)
        for p in self.db.active_players():
            for pend in self.db.pending_for(p["puuid"]):
                await self._process_pending(p, pend)

    async def sync_puuids(self, force: bool = False) -> None:
        """À chaque nouvelle clé Riot : retrouve le PUUID de chaque joueur depuis son Riot ID.
        Les PUUID sont chiffrés par projet Riot, donc ceux obtenus avec l'ancienne clé ne marchent plus."""
        current = key_hash(self.riot.api_key)
        if not force and self.db.get_meta("puuid_key") == current:
            return
        complete = True
        for p in self.db.active_players():
            try:
                acc = await self.riot.account_by_riot_id(p["game_name"], p["tag_line"], p["platform"])
            except RiotError as exc:
                log.warning("Riot ID %s#%s : %s", p["game_name"], p["tag_line"], exc)
                complete = False
                continue
            new = (acc or {}).get("puuid")
            if new and new != p["puuid"]:
                self.db.migrate_puuid(p["puuid"], new)
                log.info("PUUID de %s#%s mis à jour pour la nouvelle clé Riot", p["game_name"], p["tag_line"])
        if complete:
            self.db.set_meta("puuid_key", current)

    async def _refresh_rank(self, puuid: str, platform: str) -> dict | None:
        try:
            entry = await self.riot.ranked_entry(puuid, platform)
        except RiotError as exc:
            log.warning("Rang %s : %s", puuid[:8], exc)
            return None
        self.db.save_rank(puuid, entry)
        return entry

    def _channel_for(self, guild_id: int):
        channel_id = self.db.get_channel(guild_id)
        return self.client.get_channel(channel_id) if channel_id else None

    async def _lobby_ranks(self, game: dict, platform: str) -> dict[str, dict | None]:
        """Rang actuel des joueurs du lobby (spectator-tft-v5 donne les 8 participants)."""
        puuids = [p["puuid"] for p in game.get("participants") or [] if p.get("puuid")]
        lobby = getattr(self.client, "lobby", None)
        if not puuids or lobby is None:
            return {}
        return await lobby.fetch_ranks_for(self.riot, puuids, platform) or {}

    async def _post_live(self, key: str, puuids: list[str], game: dict) -> None:
        players = [self.db.get_player(x) for x in puuids]
        lobby_ranks = await self._lobby_ranks(game, players[0]["platform"]) if players else {}
        by_guild: dict[int, list] = defaultdict(list)
        for pl in players:
            for gid in self.db.guilds_tracking(pl["puuid"]):
                by_guild[gid].append(pl)
        for gid, pls in by_guild.items():
            channel = self._channel_for(gid)
            if not channel:
                continue
            try:
                emb = await embeds.live_embed(pls, game, self.emojis, pls[0]["platform"], lobby_ranks)
                msg = await channel.send(embed=emb)
                self.db.add_live_message(key, gid, channel.id, msg.id)
            except discord.HTTPException as exc:
                log.warning("Envoi live impossible (guild %s) : %s", gid, exc)

    async def _finish_live(self, key: str) -> None:
        # On attend que tous les joueurs suivis de cette game soient sortis
        if any(f"{p['live_platform']}_{p['live_game_id']}" == key for p in self.db.active_players()):
            return
        for row in self.db.live_messages(key):
            channel = self.client.get_channel(row["channel_id"])
            if not channel:
                continue
            try:
                msg = await channel.fetch_message(row["message_id"])
                if msg.embeds:
                    await msg.edit(embed=embeds.mark_live_finished(msg.embeds[0]))
            except discord.HTTPException:
                pass
        self.db.drop_live_messages(key)

    async def _process_pending(self, p, pend) -> None:
        puuid, platform, match_id = p["puuid"], p["platform"], pend["match_id"]
        try:
            match = await self.riot.match(match_id, platform)
        except RiotError as exc:
            log.warning("Match %s : %s", match_id, exc)
            return
        if not match:
            if time.time() - pend["since"] > MATCH_GIVE_UP:
                log.info("Match %s introuvable, abandon", match_id)
                self.db.drop_pending(match_id, puuid)
            return

        self.data.save_match(match)
        info = match["info"]
        if info.get("queue_id") != RANKED_TFT_QUEUE or not any(x["puuid"] == puuid for x in info["participants"]):
            self.db.drop_pending(match_id, puuid)
            self.db.set_last_match(puuid, match_id)
            return

        before = self.db.rank_snapshot(p)
        try:
            after = await self.riot.ranked_entry(puuid, platform)
        except RiotError as exc:
            log.warning("Rang %s : %s", p["game_name"], exc)
            return

        delta, note = None, None
        if before and after and games_played(after) > games_played(before):
            delta = lp_delta(before, after)
            if games_played(after) - games_played(before) > 1:
                note = f"Variation cumulée sur {games_played(after) - games_played(before)} games"
        elif before and after and pend["attempts"] < LP_RETRIES:
            self.db.bump_pending(match_id, puuid)   # Riot n'a pas encore mis à jour les LP
            return
        elif after and not before:
            note = "Premier classement enregistré"
        elif before or after:
            note = "LP pas encore mis à jour par Riot"

        self.db.save_rank(puuid, after)
        placement = next(x for x in info["participants"] if x["puuid"] == puuid).get("placement", 8)
        played_at = (info.get("game_datetime") or time.time() * 1000) / 1000
        self.db.add_result(match_id, puuid, placement, delta, played_at, before, after, note)
        self.db.drop_pending(match_id, puuid)
        self.db.set_last_match(puuid, match_id)

        emb = await embeds.result_embed(
            match, puuid, platform, self.data, self.emojis,
            before=before, after=after, delta=delta, rank_note=note,
            display_name=f"{p['game_name']}#{p['tag_line']}",
        )
        for gid in self.db.guilds_tracking(puuid):
            channel = self._channel_for(gid)
            if channel:
                try:
                    await channel.send(embed=emb, view=lobby_view(match_id))
                except discord.HTTPException as exc:
                    log.warning("Envoi résultat impossible (guild %s) : %s", gid, exc)
