"""Surveillance de la clé Riot : rechargement à chaud du .env et alertes d'expiration.

Une clé de développement Riot expire 24 h après sa génération. L'API ne donne pas cette heure,
donc on la déduit du moment où la clé apparaît dans le .env (date de modification du fichier).
  - ~21 h après : alerte « expire dans ~3 h » avec mention de l'utilisateur ;
  - si Riot refuse la clé : alerte « expirée », le suivi se met en pause ;
  - quand une nouvelle clé fonctionne : message de confirmation.
Une clé qui marche encore 25 h après est considérée comme permanente (clé personnelle) :
plus aucune alerte pour elle.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time

import discord
from dotenv import dotenv_values

from .db import Database
from .riot import RiotClient

log = logging.getLogger(__name__)

KEY_LIFETIME = 24 * 3600
PRE_ALERT_AFTER = 21 * 3600       # ≈ 3 h avant l'expiration
PERMANENT_AFTER = 25 * 3600
PORTAL = "https://developer.riotgames.com"


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class KeyWatch:
    def __init__(self, client: discord.Client, db: Database, riot: RiotClient, env_path: str,
                 guild_id: int | None, user_id: int | None):
        self.client = client
        self.db = db
        self.riot = riot
        self.env_path = env_path
        self.guild_id = guild_id
        self.user_id = user_id
        self.env_mtime = self._mtime()

    def _mtime(self) -> float | None:
        try:
            return os.path.getmtime(self.env_path)
        except OSError:
            return None

    # --- rechargement à chaud ---------------------------------------------------
    def reload_env(self) -> bool:
        """Recharge RIOT_API_KEY si le .env a été modifié. Renvoie True si la clé a changé."""
        mtime = self._mtime()
        if mtime is None or mtime == self.env_mtime:
            return False
        self.env_mtime = mtime
        key = (dotenv_values(self.env_path).get("RIOT_API_KEY") or "").strip()
        if not key or key == self.riot.api_key:
            return False
        self.riot.api_key = key
        self.riot.key_invalid = False
        log.info("Nouvelle clé Riot chargée depuis .env (sans redémarrage)")
        return True

    # --- état de la clé courante ------------------------------------------------
    def _register_current_key(self, now: float) -> None:
        h = key_hash(self.riot.api_key)
        if self.db.get_meta("key_hash") == h:
            return
        previous_state = self.db.get_meta("key_state") or ""
        # La clé a été collée au plus tard à la dernière modification du .env
        seen = min(now, self._mtime() or now)
        self.db.set_meta("key_hash", h)
        self.db.set_meta("key_seen_at", str(seen))
        self.db.set_meta("key_state", "")
        if previous_state in ("pre_alerted", "expired"):
            self.db.set_meta("key_confirm_pending", "1")

    async def check(self, now: float | None = None) -> None:
        now = now or time.time()
        self.reload_env()
        self._register_current_key(now)
        seen = float(self.db.get_meta("key_seen_at") or now)
        state = self.db.get_meta("key_state") or ""
        age = now - seen

        if self.riot.key_invalid:
            if state != "expired":
                self.db.set_meta("key_state", "expired")
                await self._send(
                    f"❌ **La clé Riot a expiré** : le suivi des games est en pause.\n"
                    f"Régénère-la sur {PORTAL} puis colle-la dans `.env` et enregistre : "
                    f"le bot la recharge tout seul, sans redémarrage.")
            return

        works_since_key = self.riot.last_ok >= seen
        if self.db.get_meta("key_confirm_pending") and works_since_key:
            self.db.set_meta("key_confirm_pending", "")
            await self._send("✅ **Nouvelle clé Riot prise en compte**, le suivi reprend.", mention=False)

        if state == "" and PRE_ALERT_AFTER <= age < KEY_LIFETIME:
            self.db.set_meta("key_state", "pre_alerted")
            expires = int(seen + KEY_LIFETIME)
            await self._send(
                f"⏰ **La clé Riot expire bientôt** : vers <t:{expires}:t> (<t:{expires}:R>).\n"
                f"Régénère-la sur {PORTAL} puis colle-la dans `.env` et enregistre : "
                f"le bot la recharge tout seul.")
        elif (state in ("", "pre_alerted") and age >= PERMANENT_AFTER
              and self.riot.last_ok >= seen + KEY_LIFETIME + 600):   # marche encore après 24 h
            self.db.set_meta("key_state", "permanent")
            log.info("La clé Riot fonctionne depuis plus de 25 h : clé permanente, plus d'alertes.")

    async def _send(self, text: str, mention: bool = True) -> None:
        if not self.guild_id:
            log.warning("Alerte clé (pas de serveur configuré) : %s", text)
            return
        channel_id = self.db.get_channel(self.guild_id)
        channel = self.client.get_channel(channel_id) if channel_id else None
        if not channel:
            log.warning("Alerte clé non envoyée (aucun salon /setchannel sur %s) : %s", self.guild_id, text)
            return
        if mention and self.user_id:
            text = f"<@{self.user_id}> {text}"
        try:
            await channel.send(text, allowed_mentions=discord.AllowedMentions(users=True, roles=False,
                                                                              everyone=False))
        except discord.HTTPException as exc:
            log.warning("Alerte clé non envoyée : %s", exc)
