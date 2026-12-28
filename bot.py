"""TFT LP Tracker — point d'entrée.  Lancer avec : python bot.py"""
from __future__ import annotations

import asyncio
import logging

import aiohttp
import discord
from discord import app_commands

from tracker import commands, healthcheck
from tracker.assets import EmojiManager, GameData
from tracker.config import Config
from tracker.db import Database
from tracker.keywatch import KeyWatch
from tracker.lobby import LobbyButton, LobbyRenderer
from tracker.profile import ApexLadder, MatchCache
from tracker.poller import Poller
from tracker.recap import DailyRecap
from tracker.riot import RiotClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logging.getLogger("discord").setLevel(logging.WARNING)
log = logging.getLogger("tft-tracker")


class TrackerBot(discord.Client):
    def __init__(self, config: Config):
        super().__init__(intents=discord.Intents.default())
        self.config = config
        self.tree = app_commands.CommandTree(self)
        self.db = Database(config.db_path)
        self.session: aiohttp.ClientSession | None = None
        self.poll_task: asyncio.Task | None = None
        self.cleaned_guild_commands = False

    async def setup_hook(self) -> None:
        self.session = aiohttp.ClientSession()
        self.riot = RiotClient(self.config.riot_api_key, self.session)
        self.data = GameData(self.session, self.config.data_dir, self.config.cdragon_lang)
        self.emoji_mgr = EmojiManager(self, self.session)
        self.lobby = LobbyRenderer(self.session, self.data)
        self.matches = MatchCache()                  # parties déjà lues pour /profil
        self.ladder = ApexLadder()                   # place exacte des Master et + pour /profil
        self.add_dynamic_items(LobbyButton)          # bouton « Voir le lobby », y compris sur les anciennes cartes
        commands.register(self)

        await self.data.refresh(force=True)
        await self.emoji_mgr.load()

        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Commandes synchronisées sur le serveur de test %s", self.config.dev_guild_id)
        else:
            await self.tree.sync()
            log.info("Commandes synchronisées globalement (tous les serveurs)")

        # /setkey n'existe que sur le serveur du propriétaire (sauf s'il vient d'être synchronisé comme serveur de test)
        alert_guild = self.config.key_alert_guild_id
        if alert_guild and alert_guild != self.config.dev_guild_id:
            try:
                await self.tree.sync(guild=discord.Object(id=alert_guild))
                log.info("Commande /setkey synchronisée sur le serveur %s", alert_guild)
            except discord.HTTPException as exc:
                log.warning("Impossible de synchroniser /setkey sur %s : %s", alert_guild, exc)

        self.poller = Poller(self, self.db, self.riot, self.data, self.emoji_mgr, self.config.history_every)
        self.keywatch = KeyWatch(self.db, self.riot, self.config.env_path)
        self.recap = DailyRecap(self, self.db, self.emoji_mgr, self.config.recap_tz)
        self.poll_task = asyncio.create_task(self._poll_loop())

    async def _poll_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self.poller.tick()
            except Exception:  # noqa: BLE001 — la boucle ne doit jamais mourir
                log.exception("Erreur dans la boucle de suivi")
            if self.is_ready():
                healthcheck.beat()
            try:
                await self.keywatch.check()
            except Exception:  # noqa: BLE001
                log.exception("Erreur dans la surveillance de la clé Riot")
            try:
                await self.recap.check()
            except Exception:  # noqa: BLE001
                log.exception("Erreur dans le récap quotidien")
            await asyncio.sleep(self.config.poll_seconds)

    async def on_ready(self) -> None:
        log.info("Connecté en tant que %s — %d serveur(s), %d joueur(s) suivi(s)",
                 self.user, len(self.guilds), len(self.db.active_players()))
        if not self.config.dev_guild_id and not self.cleaned_guild_commands:
            self.cleaned_guild_commands = True
            await self._remove_test_guild_commands()

    async def _remove_test_guild_commands(self) -> None:
        """Supprime les commandes enregistrées pour un seul serveur (ancien mode DEV_GUILD_ID),
        sinon elles s'afficheraient en double avec les commandes globales."""
        for guild in self.guilds:
            if guild.id == self.config.key_alert_guild_id:
                continue      # déjà synchronisé au démarrage avec /setkey seul : ne pas l'effacer
            try:
                if await self.tree.fetch_commands(guild=guild):
                    self.tree.clear_commands(guild=guild)
                    await self.tree.sync(guild=guild)
                    log.info("Anciennes commandes de test retirées du serveur « %s »", guild.name)
            except discord.HTTPException as exc:
                log.warning("Nettoyage des commandes impossible sur %s : %s", guild.name, exc)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        log.info("Ajouté au serveur « %s » (%s) : utilise /setchannel puis /track là-bas", guild.name, guild.id)

    async def close(self) -> None:
        if self.poll_task:
            self.poll_task.cancel()
        if self.session:
            await self.session.close()
        await super().close()


def main() -> None:
    config = Config.load()
    TrackerBot(config).run(config.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
