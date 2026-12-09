"""Stockage SQLite (un seul fichier : data/tracker.db)."""
from __future__ import annotations

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS guilds (
    guild_id   INTEGER PRIMARY KEY,
    channel_id INTEGER
);
CREATE TABLE IF NOT EXISTS players (
    puuid         TEXT PRIMARY KEY,
    game_name     TEXT NOT NULL,
    tag_line      TEXT NOT NULL,
    platform      TEXT NOT NULL,
    tier          TEXT,
    rank          TEXT,
    lp            INTEGER,
    wins          INTEGER,
    losses        INTEGER,
    rank_updated  REAL,
    last_match_id TEXT,
    live_game_id  INTEGER,
    live_platform TEXT
);
CREATE TABLE IF NOT EXISTS tracked (
    guild_id INTEGER NOT NULL,
    puuid    TEXT NOT NULL,
    added_by INTEGER,
    PRIMARY KEY (guild_id, puuid)
);
CREATE TABLE IF NOT EXISTS pending (
    match_id TEXT NOT NULL,
    puuid    TEXT NOT NULL,
    since    REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS live_messages (
    game_key   TEXT NOT NULL,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (game_key, guild_id)
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS results (
    match_id  TEXT NOT NULL,
    puuid     TEXT NOT NULL,
    placement INTEGER,
    lp_delta  INTEGER,
    played_at REAL,
    PRIMARY KEY (match_id, puuid)
);
"""


class Database:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        # Migrations : colonnes ajoutées après la première version
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(results)")}
        for col in ("rank_before", "rank_after", "rank_note"):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE results ADD COLUMN {col} TEXT")
        self.conn.commit()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur

    # --- réglages divers (clé/valeur) ---
    def get_meta(self, key: str) -> str | None:
        row = self._exec("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT INTO meta (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # --- guildes ---
    def set_channel(self, guild_id: int, channel_id: int) -> None:
        self._exec(
            "INSERT INTO guilds (guild_id, channel_id) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id",
            (guild_id, channel_id),
        )

    def get_channel(self, guild_id: int) -> int | None:
        row = self._exec("SELECT channel_id FROM guilds WHERE guild_id = ?", (guild_id,)).fetchone()
        return row["channel_id"] if row else None

    # --- joueurs ---
    def upsert_player(self, puuid: str, game_name: str, tag_line: str, platform: str) -> None:
        self._exec(
            "INSERT INTO players (puuid, game_name, tag_line, platform) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(puuid) DO UPDATE SET game_name = excluded.game_name, "
            "tag_line = excluded.tag_line, platform = excluded.platform",
            (puuid, game_name, tag_line, platform),
        )

    def get_player(self, puuid: str) -> sqlite3.Row | None:
        return self._exec("SELECT * FROM players WHERE puuid = ?", (puuid,)).fetchone()

    def find_tracked(self, guild_id: int, game_name: str, tag_line: str) -> sqlite3.Row | None:
        return self._exec(
            "SELECT p.* FROM players p JOIN tracked t ON t.puuid = p.puuid "
            "WHERE t.guild_id = ? AND lower(p.game_name) = lower(?) AND lower(p.tag_line) = lower(?)",
            (guild_id, game_name, tag_line),
        ).fetchone()

    def save_rank(self, puuid: str, entry: dict | None) -> None:
        e = entry or {}
        self._exec(
            "UPDATE players SET tier = ?, rank = ?, lp = ?, wins = ?, losses = ?, rank_updated = ? "
            "WHERE puuid = ?",
            (e.get("tier"), e.get("rank"), e.get("leaguePoints"), e.get("wins"),
             e.get("losses"), time.time(), puuid),
        )

    @staticmethod
    def rank_snapshot(player: sqlite3.Row) -> dict | None:
        if not player["tier"]:
            return None
        return {
            "tier": player["tier"], "rank": player["rank"], "leaguePoints": player["lp"],
            "wins": player["wins"], "losses": player["losses"],
        }

    def migrate_puuid(self, old: str, new: str) -> None:
        """Remplace un PUUID partout. Riot chiffre les PUUID différemment pour chaque clé de projet :
        en passant de la clé de dev à une clé personnelle, ceux de la base deviennent invalides."""
        if old == new:
            return
        c = self.conn
        if c.execute("SELECT 1 FROM players WHERE puuid = ?", (new,)).fetchone():
            c.execute("DELETE FROM players WHERE puuid = ?", (old,))          # déjà présent (re-/track)
        else:
            c.execute("UPDATE players SET puuid = ? WHERE puuid = ?", (new, old))
        for table in ("tracked", "pending", "results"):
            c.execute(f"UPDATE OR IGNORE {table} SET puuid = ? WHERE puuid = ?", (new, old))
            c.execute(f"DELETE FROM {table} WHERE puuid = ?", (old,))
        c.commit()

    def set_last_match(self, puuid: str, match_id: str | None) -> None:
        self._exec("UPDATE players SET last_match_id = ? WHERE puuid = ?", (match_id, puuid))

    def set_live(self, puuid: str, game_id: int | None, platform: str | None) -> None:
        self._exec(
            "UPDATE players SET live_game_id = ?, live_platform = ? WHERE puuid = ?",
            (game_id, platform, puuid),
        )

    def active_players(self) -> list[sqlite3.Row]:
        return self._exec(
            "SELECT * FROM players WHERE puuid IN (SELECT DISTINCT puuid FROM tracked)"
        ).fetchall()

    # --- suivi par serveur ---
    def track(self, guild_id: int, puuid: str, added_by: int) -> bool:
        cur = self._exec(
            "INSERT OR IGNORE INTO tracked (guild_id, puuid, added_by) VALUES (?, ?, ?)",
            (guild_id, puuid, added_by),
        )
        return cur.rowcount > 0

    def untrack(self, guild_id: int, puuid: str) -> None:
        self._exec("DELETE FROM tracked WHERE guild_id = ? AND puuid = ?", (guild_id, puuid))

    def guild_players(self, guild_id: int) -> list[sqlite3.Row]:
        return self._exec(
            "SELECT p.* FROM players p JOIN tracked t ON t.puuid = p.puuid WHERE t.guild_id = ? "
            "ORDER BY lower(p.game_name)",
            (guild_id,),
        ).fetchall()

    def guilds_tracking(self, puuid: str) -> list[int]:
        rows = self._exec("SELECT guild_id FROM tracked WHERE puuid = ?", (puuid,)).fetchall()
        return [r["guild_id"] for r in rows]

    # --- parties terminées en attente de traitement ---
    def add_pending(self, match_id: str, puuid: str) -> None:
        if self.has_result(match_id, puuid):
            return
        self._exec(
            "INSERT OR IGNORE INTO pending (match_id, puuid, since) VALUES (?, ?, ?)",
            (match_id, puuid, time.time()),
        )

    def pending_for(self, puuid: str) -> list[sqlite3.Row]:
        return self._exec(
            "SELECT * FROM pending WHERE puuid = ? ORDER BY since", (puuid,)
        ).fetchall()

    def bump_pending(self, match_id: str, puuid: str) -> None:
        self._exec(
            "UPDATE pending SET attempts = attempts + 1 WHERE match_id = ? AND puuid = ?",
            (match_id, puuid),
        )

    def drop_pending(self, match_id: str, puuid: str) -> None:
        self._exec("DELETE FROM pending WHERE match_id = ? AND puuid = ?", (match_id, puuid))

    # --- résultats ---
    def has_result(self, match_id: str, puuid: str) -> bool:
        return self._exec(
            "SELECT 1 FROM results WHERE match_id = ? AND puuid = ?", (match_id, puuid)
        ).fetchone() is not None

    def add_result(self, match_id: str, puuid: str, placement: int, delta: int | None, played_at: float,
                   before: dict | None = None, after: dict | None = None, note: str | None = None):
        # json.dumps(None) == "null" : NULL en base veut dire « rang non enregistré » (anciennes lignes)
        self._exec(
            "INSERT OR REPLACE INTO results (match_id, puuid, placement, lp_delta, played_at, "
            "rank_before, rank_after, rank_note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (match_id, puuid, placement, delta, played_at, json.dumps(before), json.dumps(after), note),
        )

    def has_pending(self) -> bool:
        return self._exec("SELECT 1 FROM pending LIMIT 1").fetchone() is not None

    def guilds_with_channel(self) -> list[int]:
        rows = self._exec("SELECT guild_id FROM guilds WHERE channel_id IS NOT NULL").fetchall()
        return [r["guild_id"] for r in rows]

    def guild_results_between(self, guild_id: int, start: float, end: float) -> list[sqlite3.Row]:
        """Parties des joueurs suivis par ce serveur terminées entre start (inclus) et end (exclu)."""
        return self._exec(
            "SELECT p.*, r.match_id, r.placement, r.lp_delta, r.played_at FROM results r "
            "JOIN tracked t ON t.puuid = r.puuid AND t.guild_id = ? "
            "JOIN players p ON p.puuid = r.puuid "
            "WHERE r.played_at >= ? AND r.played_at < ? ORDER BY r.played_at",
            (guild_id, start, end),
        ).fetchall()

    def player_results_since(self, puuid: str, start: float) -> list[sqlite3.Row]:
        """Parties enregistrées d'un joueur depuis `start` (pour la progression de /profil)."""
        return self._exec(
            "SELECT placement, lp_delta, played_at FROM results WHERE puuid = ? AND played_at >= ? "
            "ORDER BY played_at", (puuid, start),
        ).fetchall()

    def get_result(self, match_id: str, puuid: str) -> sqlite3.Row | None:
        return self._exec(
            "SELECT * FROM results WHERE match_id = ? AND puuid = ?", (match_id, puuid)
        ).fetchone()

    # --- messages « game en cours » ---
    def add_live_message(self, game_key: str, guild_id: int, channel_id: int, message_id: int):
        self._exec(
            "INSERT OR REPLACE INTO live_messages VALUES (?, ?, ?, ?)",
            (game_key, guild_id, channel_id, message_id),
        )

    def live_messages(self, game_key: str) -> list[sqlite3.Row]:
        return self._exec("SELECT * FROM live_messages WHERE game_key = ?", (game_key,)).fetchall()

    def drop_live_messages(self, game_key: str) -> None:
        self._exec("DELETE FROM live_messages WHERE game_key = ?", (game_key,))
