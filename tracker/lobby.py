"""Bouton « Voir le lobby » : image des 8 compositions d'une partie (champions, étoiles, objets, pseudo)."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
from collections import OrderedDict

import time

import aiohttp
import discord
from PIL import Image, ImageDraw, ImageFont

from .assets import RANK_EMBLEM_URL
from .ranks import rank_label
from .riot import PLATFORM_TO_REGION, RiotError

log = logging.getLogger(__name__)

BUTTON_LABEL = "Voir le lobby"
BUTTON_EMOJI = "👀"
MATCH_ID_RE = r"[A-Z0-9]+_\d+"

# --- Mise en page (px) ---------------------------------------------------------
PAD = 16
HEADER_H = 52
ROW_H = 112
ROW_GAP = 6
LEFT_W = 295
PORTRAIT = 56
CELL_W = 64
ITEM = 19
STAR = 8
EMBLEM = 22
MISSING_UNITS_LOGGED: set[str] = set()      # un seul message de log par champion sans portrait
RANK_TTL = 600          # rang d'un joueur gardé 10 min (évite de redemander les 8 rangs à chaque clic)

BG = (30, 31, 34)
ROW_BG = (43, 45, 49)
ROW_TRACKED = (52, 56, 92)
ACCENT = (114, 137, 218)
TEXT = (242, 243, 245)
MUTED = (181, 186, 193)
PLACE_COLORS = {1: (241, 196, 15)}
TOP4, BOTTOM4 = (46, 204, 113), (231, 76, 60)
# Couleur du contour selon le coût du champion (1 à 5 PO ; au-delà, couleur des légendaires)
COST_COLORS = {1: (128, 128, 128), 2: (17, 178, 136), 3: (32, 122, 199), 4: (196, 64, 218), 5: (255, 185, 59)}
# Champ « rarity » de l'API : il ne donne pas le coût directement, et sa numérotation a changé.
# Anciens sets : 0, 1, 2, 4, 6 ; set 19 : 0, 1, 2, 3, 4 (les légendaires sont à 4).
OLD_RARITY_COST = {0: 1, 1: 2, 2: 3, 3: 3, 4: 4, 5: 4, 6: 5}
NEW_RARITY_COST = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5}
STAR_COLORS = {1: (192, 141, 92), 2: (199, 208, 216), 3: (245, 197, 66), 4: (92, 225, 230)}

FONT_PATHS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def font(size: int, bold: bool = True) -> ImageFont.ImageFont:
    for path in (FONT_PATHS if bold else FONT_PATHS[::-1]):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def match_platform(match_id: str) -> str | None:
    """'EUW1_8065239922' -> 'euw1' (None si la plateforme est inconnue)."""
    platform = match_id.split("_", 1)[0].lower()
    return platform if platform in PLATFORM_TO_REGION else None


def place_color(place: int) -> tuple[int, int, int]:
    return PLACE_COLORS.get(place) or (TOP4 if place <= 4 else BOTTOM4)


def rarity_scheme(match: dict) -> dict[int, int]:
    """Numérotation de « rarity » utilisée par cette partie : un 5 ou un 6 n'existe que dans l'ancienne,
    un 3 que dans la nouvelle ; sans indice, le set décide (19 et suivants : nouvelle)."""
    rarities = {int(u.get("rarity") or 0) for p in match["info"]["participants"] for u in p.get("units") or []}
    if rarities & {5, 6, 7, 8}:
        return OLD_RARITY_COST
    if 3 in rarities or int(match["info"].get("tft_set_number") or 0) >= 19:
        return NEW_RARITY_COST
    return OLD_RARITY_COST


def unit_cost(unit: dict, data, scheme: dict[int, int]) -> int:
    """Coût réel : celui des données du jeu s'il est connu, sinon déduit de « rarity »."""
    cost = data.unit(unit.get("character_id", "?")).get("cost")
    if isinstance(cost, int) and cost > 0:
        return cost
    rarity = int(unit.get("rarity") or 0)
    return scheme.get(rarity, 5 if rarity > max(scheme) else 1)


def cost_color(cost: int) -> tuple[int, int, int]:
    return COST_COLORS.get(cost, COST_COLORS[5] if cost > 5 else COST_COLORS[1])


def sorted_units(units: list[dict], data=None, scheme: dict[int, int] | None = None) -> list[dict]:
    """Du moins cher au plus cher, puis par étoiles (comme les sites de stats)."""
    if data is None:
        return sorted(units, key=lambda u: (int(u.get("rarity") or 0), int(u.get("tier") or 1)))
    return sorted(units, key=lambda u: (unit_cost(u, data, scheme or OLD_RARITY_COST), int(u.get("tier") or 1)))


def top_traits(traits: list[dict], data, limit: int = 3) -> list[str]:
    active = [t for t in traits if int(t.get("style") or 0) > 0 and int(t.get("tier_total") or 0) != 1]
    active.sort(key=lambda t: (int(t.get("style") or 0), int(t.get("num_units") or 0)), reverse=True)
    return [f"{data.trait(t.get('name', '?'))['name']} {t.get('num_units', 0)}" for t in active[:limit]]


def fit_text(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> str:
    if draw.textlength(text, font=fnt) <= width:
        return text
    while text and draw.textlength(text + "…", font=fnt) > width:
        text = text[:-1]
    return text + "…"


def square(img: Image.Image, size: int) -> Image.Image:
    """Recadre au centre en carré puis redimensionne."""
    side = min(img.size)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    return img.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)


def fit_icon(img: Image.Image, size: int) -> Image.Image:
    """Icône d'objet : rognée sur sa partie visible, centrée dans un carré."""
    bbox = img.getchannel("A").getbbox()
    if bbox:
        img = img.crop(bbox)
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    return canvas.resize((size, size), Image.LANCZOS)


def draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color) -> None:
    import math
    pts = []
    for i in range(10):
        rad = r if i % 2 == 0 else r * 0.45
        a = math.radians(-90 + 36 * i)
        pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
    draw.polygon(pts, fill=color, outline=(20, 20, 20))


def rank_text(entry: dict | None) -> str:
    """'Argent I · 65 LP', 'Maître · 120 LP', 'Non classé'."""
    if not entry or not entry.get("tier"):
        return "Non classé"
    return f"{rank_label(entry['tier'], entry.get('rank'), with_lp=False)} · {entry.get('leaguePoints', 0)} LP"


def emblem_url(entry: dict | None) -> str | None:
    return RANK_EMBLEM_URL.format(tier=entry["tier"].lower()) if entry and entry.get("tier") else None


def render_lobby(match: dict, data, images: dict[str, Image.Image], tracked: set[str] = frozenset(),
                 ranks: dict[str, dict | None] | None = None) -> bytes:
    """Dessine le lobby. `images` : URL -> image déjà téléchargée (les absentes sont des cases vides).
    `ranks` : puuid -> entrée de classement (rang actuel) ; absent = ligne de rang omise."""
    info = match["info"]
    players = sorted(info["participants"], key=lambda p: int(p.get("placement") or 8))
    scheme = rarity_scheme(match)
    max_units = max([len(p.get("units") or []) for p in players] + [6])
    width = PAD * 2 + LEFT_W + CELL_W * max_units
    height = PAD * 2 + HEADER_H + len(players) * (ROW_H + ROW_GAP)
    img = Image.new("RGBA", (width, height), BG)
    d = ImageDraw.Draw(img)
    f_title, f_name, f_small, f_place = font(22), font(19), font(14, bold=False), font(20)
    f_rank = font(15)

    mid = match.get("metadata", {}).get("match_id", "?")
    secs = int(info.get("game_length") or 0)
    d.text((PAD, PAD), "Lobby", font=f_title, fill=TEXT)
    d.text((PAD + d.textlength("Lobby  ", font=f_title), PAD + 6),
           f"{mid} · {secs // 60}m {secs % 60:02d}s", font=f_small, fill=MUTED)

    y = PAD + HEADER_H
    for p in players:
        place = int(p.get("placement") or 8)
        is_tracked = p.get("puuid") in tracked
        d.rounded_rectangle((PAD, y, width - PAD, y + ROW_H), radius=8, fill=ROW_TRACKED if is_tracked else ROW_BG)
        if is_tracked:
            d.rectangle((PAD, y + 8, PAD + 3, y + ROW_H - 8), fill=ACCENT)

        # Place
        cx, cy = PAD + 30, y + ROW_H // 2
        d.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=place_color(place))
        d.text((cx, cy), str(place), font=f_place, fill=(20, 20, 20), anchor="mm")

        # Pseudo, niveau, synergies principales
        tx, text_w = PAD + 60, LEFT_W - 70
        name = f"{p.get('riotIdGameName') or '?'}#{p.get('riotIdTagline') or '?'}"
        d.text((tx, y + 14), fit_text(d, name, f_name, text_w), font=f_name, fill=TEXT)
        line_y = y + 42
        if ranks is not None:
            entry = ranks.get(p.get("puuid"))
            rx = tx
            emblem = images.get(emblem_url(entry) or "")
            if emblem is not None:
                img.alpha_composite(fit_icon(emblem, EMBLEM), (tx - 2, line_y - 3))
                rx += EMBLEM + 2
            d.text((rx, line_y), fit_text(d, rank_text(entry), f_rank, text_w - (rx - tx)), font=f_rank,
                   fill=TEXT if entry and entry.get("tier") else MUTED)
            line_y += 26
        traits = top_traits(p.get("traits") or [], data)
        details = " · ".join([f"Niv. {p.get('level', '?')}"] + traits)
        d.text((tx, line_y), fit_text(d, details, f_small, text_w), font=f_small, fill=MUTED)

        # Champions
        x = PAD + LEFT_W
        for u in sorted_units(p.get("units") or [], data, scheme):
            ux = x + (CELL_W - PORTRAIT) // 2
            stars = int(u.get("tier") or 1)
            for s in range(stars):
                sx = ux + PORTRAIT / 2 + (s - (stars - 1) / 2) * (STAR * 2 + 2)
                draw_star(d, sx, y + 12, STAR, STAR_COLORS.get(stars, STAR_COLORS[3]))
            py = y + 22
            d.rectangle((ux - 2, py - 2, ux + PORTRAIT + 1, py + PORTRAIT + 1), fill=cost_color(unit_cost(u, data, scheme)))
            portrait = images.get(data.unit(u.get("character_id", "?"))["icon"] or "")
            if portrait is not None:
                img.alpha_composite(square(portrait, PORTRAIT), (ux, py))
            else:
                d.rectangle((ux, py, ux + PORTRAIT - 1, py + PORTRAIT - 1), fill=(70, 72, 78))
            items = u.get("itemNames") or []
            ix = ux + (PORTRAIT - len(items) * (ITEM + 1)) // 2
            for it in items:
                icon = images.get(data.item(it)["icon"] or "")
                if icon is not None:
                    img.alpha_composite(fit_icon(icon, ITEM), (ix, py + PORTRAIT + 4))
                else:
                    d.rectangle((ix, py + PORTRAIT + 4, ix + ITEM - 1, py + PORTRAIT + 3 + ITEM), fill=(90, 92, 98))
                ix += ITEM + 1
            x += CELL_W
        y += ROW_H + ROW_GAP

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def lobby_urls(match: dict, data) -> list[str]:
    urls = []
    for p in match["info"]["participants"]:
        for u in p.get("units") or []:
            urls.append(data.unit(u.get("character_id", "?"))["icon"])
            urls.extend(data.item(it)["icon"] for it in u.get("itemNames") or [])
    return list(dict.fromkeys(u for u in urls if u))


class LobbyRenderer:
    """Télécharge les icônes (cache mémoire) et garde les dernières images de lobby."""

    MAX_IMAGES = 600
    MAX_RENDERS = 20

    def __init__(self, session: aiohttp.ClientSession, data):
        self.session = session
        self.data = data
        self.images: OrderedDict[str, Image.Image] = OrderedDict()
        self.renders: OrderedDict[str, bytes] = OrderedDict()
        self.ranks: dict[str, tuple[float, dict | None]] = {}
        self.sem = asyncio.Semaphore(8)

    async def _fetch(self, url: str) -> None:
        if url in self.images:
            self.images.move_to_end(url)
            return
        async with self.sem:
            try:
                async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as r:
                    r.raise_for_status()
                    raw = await r.read()
                self.images[url] = Image.open(io.BytesIO(raw)).convert("RGBA")
            except Exception as exc:  # noqa: BLE001 — une icône manquante ne doit pas bloquer l'image
                log.debug("Icône lobby %s : %s", url, exc)
                return
        while len(self.images) > self.MAX_IMAGES:
            self.images.popitem(last=False)

    async def fetch_ranks(self, riot, match: dict, platform: str | None) -> dict[str, dict | None] | None:
        """Rang actuel des 8 joueurs d'une partie terminée. None si aucun n'a pu être lu."""
        puuids = [p["puuid"] for p in match["info"]["participants"] if p.get("puuid")]
        return await self.fetch_ranks_for(riot, puuids, platform)

    async def fetch_ranks_for(self, riot, puuids: list[str], platform: str | None) -> dict[str, dict | None] | None:
        """Rang actuel de ces joueurs (en parallèle, gardé 10 min). None si aucun n'a pu être lu."""
        if not platform:
            return None
        now = time.time()

        async def one(puuid: str) -> None:
            cached = self.ranks.get(puuid)
            if cached and now - cached[0] < RANK_TTL:
                return
            try:
                self.ranks[puuid] = (now, await riot.ranked_entry(puuid, platform))
            except RiotError as exc:
                log.info("Rang lobby %s… : %s", puuid[:8], exc)

        await asyncio.gather(*(one(pu) for pu in puuids))
        if len(self.ranks) > 2000:
            self.ranks = {k: v for k, v in self.ranks.items() if now - v[0] < RANK_TTL}
        found = {pu: self.ranks[pu][1] for pu in puuids if pu in self.ranks}
        return found or None

    async def render(self, match: dict, tracked: set[str], ranks: dict[str, dict | None] | None = None) -> bytes:
        rank_key = "" if ranks is None else ",".join(
            f"{(e or {}).get('tier')}{(e or {}).get('rank')}{(e or {}).get('leaguePoints')}" for _, e in sorted(ranks.items()))
        key = f"{match.get('metadata', {}).get('match_id')}:{','.join(sorted(tracked))}:{rank_key}"
        if key in self.renders:
            return self.renders[key]
        info = match["info"]
        if hasattr(self.data, "fill_icons"):
            units = [u.get("character_id", "") for p in info["participants"] for u in p.get("units") or []]
            items = [i for p in info["participants"] for u in p.get("units") or [] for i in u.get("itemNames") or []]
            await self.data.fill_icons(list(dict.fromkeys(units)), list(dict.fromkeys(items)),
                                       info.get("tft_set_number"))
        urls = lobby_urls(match, self.data) + [u for u in map(emblem_url, (ranks or {}).values()) if u]
        await asyncio.gather(*(self._fetch(u) for u in dict.fromkeys(urls)))
        for cid in {u.get("character_id", "?") for p in info["participants"] for u in p.get("units") or []}:
            icon = self.data.unit(cid)["icon"]
            if (not icon or icon not in self.images) and cid not in MISSING_UNITS_LOGGED:
                MISSING_UNITS_LOGGED.add(cid)
                log.info("Champion sans icône : %s (%s)", cid, icon or "aucune icône trouvée")
        png = await asyncio.to_thread(render_lobby, match, self.data, dict(self.images), tracked, ranks)
        self.renders[key] = png
        while len(self.renders) > self.MAX_RENDERS:
            self.renders.popitem(last=False)
        return png


def load_saved_match(data_dir: str, match_id: str) -> dict | None:
    if not re.fullmatch(MATCH_ID_RE, match_id):
        return None
    try:
        with open(os.path.join(data_dir, "matches", f"{match_id}.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class LobbyButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"lobby:(?P<mid>{MATCH_ID_RE})"):
    """Bouton persistant : fonctionne sur les anciennes cartes, même après un redémarrage du bot."""

    def __init__(self, match_id: str):
        super().__init__(discord.ui.Button(label=BUTTON_LABEL, emoji=BUTTON_EMOJI,
                                           style=discord.ButtonStyle.secondary, custom_id=f"lobby:{match_id}"))
        self.match_id = match_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match):
        return cls(match["mid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        await interaction.response.defer(ephemeral=True, thinking=True)
        # La partie est redemandée à Riot : les PUUID d'un fichier enregistré avec une ancienne clé
        # ne permettraient plus de lire les rangs. Le fichier local ne sert qu'en secours.
        platform = match_platform(self.match_id)
        match, error = None, None
        if platform:
            try:
                match = await bot.riot.match(self.match_id, platform)
            except RiotError as exc:
                error = exc
            if match:
                bot.data.save_match(match)
        if match is None:
            match = load_saved_match(bot.config.data_dir, self.match_id)
        if match is None and error is not None:
            await interaction.followup.send(f"❌ Erreur API Riot ({error.status}).", ephemeral=True)
            return
        if not match:
            await interaction.followup.send("❌ Partie introuvable chez Riot.", ephemeral=True)
            return
        tracked = ({p["puuid"] for p in bot.db.guild_players(interaction.guild_id)}
                   if interaction.guild_id else set())
        ranks = await bot.lobby.fetch_ranks(bot.riot, match, platform)
        try:
            png = await bot.lobby.render(match, tracked, ranks)
        except Exception:  # noqa: BLE001
            log.exception("Image du lobby %s", self.match_id)
            await interaction.followup.send("❌ Impossible de dessiner le lobby.", ephemeral=True)
            return
        await interaction.followup.send(file=discord.File(io.BytesIO(png), filename=f"lobby_{self.match_id}.png"),
                                        ephemeral=True)


def lobby_view(match_id: str | None) -> discord.ui.View | None:
    if not match_id or not re.fullmatch(MATCH_ID_RE, match_id):
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(LobbyButton(match_id))
    return view
