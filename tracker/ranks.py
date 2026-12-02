"""Calculs de rang et de LP."""
from __future__ import annotations

TIERS = [
    "IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM",
    "EMERALD", "DIAMOND", "MASTER", "GRANDMASTER", "CHALLENGER",
]
APEX_START = TIERS.index("MASTER")
DIVISIONS = ["IV", "III", "II", "I"]

TIER_FR = {
    "IRON": "Fer", "BRONZE": "Bronze", "SILVER": "Argent", "GOLD": "Or",
    "PLATINUM": "Platine", "EMERALD": "Émeraude", "DIAMOND": "Diamant",
    "MASTER": "Maître", "GRANDMASTER": "Grand Maître", "CHALLENGER": "Challenger",
}


def absolute_lp(tier: str | None, division: str | None, lp: int | None) -> int | None:
    """LP « absolus » : Fer IV 0 LP = 0, chaque division = 100, Maître+ = 2800 + LP."""
    if not tier or tier not in TIERS:
        return None
    idx = TIERS.index(tier)
    lp = lp or 0
    if idx >= APEX_START:
        return APEX_START * 400 + lp
    return idx * 400 + DIVISIONS.index(division or "IV") * 100 + lp


def rank_label(tier: str | None, division: str | None, lp: int | None = None, *, with_lp=True) -> str:
    if not tier:
        return "Non classé"
    name = TIER_FR.get(tier, tier.title())
    label = name if TIERS.index(tier) >= APEX_START else f"{name} {division}"
    if with_lp:
        label += f" ({lp or 0} LP)"
    return label


def average_rank(values: list[int]) -> str:
    if not values:
        return "—"
    avg = round(sum(values) / len(values))
    if avg >= APEX_START * 400:
        return f"Maître+ ({avg - APEX_START * 400} LP)"
    tier = TIERS[avg // 400]
    division = DIVISIONS[(avg % 400) // 100]
    return f"{TIER_FR[tier]} {division}"


def lp_delta(before: dict | None, after: dict | None) -> int | None:
    if not before or not after:
        return None
    a = absolute_lp(before.get("tier"), before.get("rank"), before.get("leaguePoints"))
    b = absolute_lp(after.get("tier"), after.get("rank"), after.get("leaguePoints"))
    if a is None or b is None:
        return None
    return b - a


def games_played(entry: dict | None) -> int:
    if not entry:
        return 0
    return int(entry.get("wins") or 0) + int(entry.get("losses") or 0)


def ordinal_fr(n: int) -> str:
    return "1re" if n == 1 else f"{n}e"
