"""Configuration chargée depuis le fichier .env."""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Config:
    discord_token: str
    riot_api_key: str
    default_region: str
    poll_seconds: int
    history_every: int
    db_path: str
    data_dir: str
    cdragon_lang: str
    dev_guild_id: int | None
    key_alert_guild_id: int | None
    key_alert_user_id: int | None
    env_path: str
    recap_tz: str = "Europe/Paris"

    @classmethod
    def load(cls) -> "Config":
        token = os.getenv("DISCORD_TOKEN", "").strip()
        riot = os.getenv("RIOT_API_KEY", "").strip()
        missing = [n for n, v in (("DISCORD_TOKEN", token), ("RIOT_API_KEY", riot)) if not v]
        if missing:
            raise SystemExit(
                f"Variables manquantes dans .env : {', '.join(missing)}. "
                "Copie .env.example en .env et remplis-les."
            )
        data_dir = os.getenv("DATA_DIR", "data").strip() or "data"
        dev_guild = os.getenv("DEV_GUILD_ID", "").strip()
        return cls(
            discord_token=token,
            riot_api_key=riot,
            default_region=os.getenv("DEFAULT_REGION", "EUW").strip().upper() or "EUW",
            poll_seconds=max(30, _int("POLL_SECONDS", 60)),
            history_every=max(1, _int("HISTORY_EVERY", 3)),
            db_path=os.path.join(data_dir, "tracker.db"),
            data_dir=data_dir,
            cdragon_lang=os.getenv("CDRAGON_LANG", "fr_fr").strip() or "fr_fr",
            dev_guild_id=int(dev_guild) if dev_guild else None,
            # /setkey : serveur où la commande existe et seul utilisateur autorisé (par défaut : KayZe)
            key_alert_guild_id=_int("KEY_ALERT_GUILD_ID", 1187178196219723907) or None,
            key_alert_user_id=_int("KEY_ALERT_USER_ID", 386870742811410434) or None,
            env_path=os.path.abspath(os.getenv("ENV_FILE", ".env")),
            # Fuseau du récap quotidien posté à minuit
            recap_tz=os.getenv("RECAP_TZ", "").strip() or "Europe/Paris",
        )
