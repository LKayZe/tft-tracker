"""Gestion de la clé Riot : /setkey et rechargement à chaud du .env.

Plus d'alertes d'expiration : le bot utilise une clé personnelle, qui n'expire pas.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time

from dotenv import dotenv_values

from .db import Database
from .riot import RiotClient

log = logging.getLogger(__name__)

def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class KeyWatch:
    def __init__(self, db: Database, riot: RiotClient, env_path: str):
        self.db = db
        self.riot = riot
        self.env_path = env_path
        self.env_mtime = self._mtime()
        self._apply_saved_override()

    # --- clé définie avec /setkey ----------------------------------------------
    # La clé collée avec /setkey est gardée dans la base (sur le volume) pour survivre aux redémarrages.
    # Elle reste prioritaire tant que la clé de l'environnement (variable Coolify ou .env) n'a pas changé
    # depuis : si quelqu'un met à jour RIOT_API_KEY à l'ancienne, c'est cette nouvelle valeur qui gagne.
    def _apply_saved_override(self) -> None:
        override = self.db.get_meta("key_override")
        if not override:
            return
        if self.db.get_meta("key_override_env_hash") == key_hash(self.riot.api_key):
            self.riot.api_key = override
            log.info("Clé Riot définie avec /setkey utilisée (prioritaire sur RIOT_API_KEY)")
        else:
            self._clear_override()
            log.info("RIOT_API_KEY a changé depuis le dernier /setkey : la clé de l'environnement reprend la main")

    def _clear_override(self) -> None:
        self.db.set_meta("key_override", "")
        self.db.set_meta("key_override_env_hash", "")

    async def set_key(self, new_key: str, now: float | None = None) -> tuple[bool, str]:
        """Teste la clé auprès de Riot puis l'adopte. Renvoie (succès, message pour l'utilisateur)."""
        now = now or time.time()
        new_key = new_key.strip()
        if new_key == self.riot.api_key and not self.riot.key_invalid:
            return False, "ℹ️ C'est déjà la clé utilisée par le bot."
        status = await self.riot.check_key(new_key)
        if status != 200:
            reason = {0: "Riot injoignable", 401: "clé inconnue", 403: "clé refusée ou expirée"}.get(status, "")
            return False, (f"❌ Riot refuse cette clé (HTTP {status}{', ' + reason if reason else ''}). "
                           "L'ancienne clé est conservée.")
        # Empreinte de la clé de l'environnement : celle déjà notée si un /setkey précédent est actif,
        # sinon la clé actuelle (qui vient alors de l'environnement).
        env_hash = ((self.db.get_meta("key_override_env_hash") if self.db.get_meta("key_override") else "")
                    or key_hash(self.riot.api_key))
        self.riot.api_key = new_key
        self.riot.key_invalid = False
        self.riot.last_ok = now
        self.db.set_meta("key_override", new_key)
        self.db.set_meta("key_override_env_hash", env_hash)
        log.info("Nouvelle clé Riot définie avec /setkey")
        return True, "✅ Clé acceptée par Riot et utilisée dès maintenant."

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
        self._clear_override()                            # le .env modifié à la main reprend la main
        log.info("Nouvelle clé Riot chargée depuis .env (sans redémarrage)")
        return True

    async def check(self, now: float | None = None) -> None:
        """Appelé à chaque tour de la boucle : prend en compte un .env modifié à la main."""
        self.reload_env()
