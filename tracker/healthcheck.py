"""Health check « battement de cœur ».

Le bot touche un fichier à chaque tour de boucle tant qu'il est connecté à Discord.
Le health check (Coolify / Docker) vérifie que ce fichier est récent :

    python -m tracker.healthcheck     -> code 0 si sain, 1 sinon
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

HEARTBEAT = Path(os.getenv("HEARTBEAT_FILE") or Path(tempfile.gettempdir()) / "tft-tracker.heartbeat")


def beat() -> None:
    """Signale que le bot est vivant et connecté."""
    try:
        HEARTBEAT.touch()
    except OSError:
        pass  # le health check ne doit jamais faire tomber le bot


def max_age() -> float:
    """Âge maximal toléré : 3 tours de boucle, et au moins 3 minutes."""
    try:
        poll = int(os.getenv("POLL_SECONDS", "60"))
    except ValueError:
        poll = 60
    return max(3 * poll, 180)


def is_healthy(now: float | None = None) -> bool:
    try:
        age = (now if now is not None else time.time()) - HEARTBEAT.stat().st_mtime
    except OSError:
        return False
    return age < max_age()


if __name__ == "__main__":
    sys.exit(0 if is_healthy() else 1)
