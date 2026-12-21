"""Données TFT (noms, icônes) depuis CommunityDragon + emojis d'application Discord."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import math
import os
import re
import time

import aiohttp
import discord
from PIL import Image, ImageDraw

from .explore import ExploreIcons

log = logging.getLogger(__name__)

CDRAGON = "https://raw.communitydragon.org/latest"
CDRAGON_PBE = "https://raw.communitydragon.org/pbe"   # serveur de test : souvent en avance sur un nouveau set
COMPANIONS_URL = f"{CDRAGON}/plugins/rcp-be-lol-game-data/global/default/v1/companions.json"
RANK_EMBLEM_URL = f"{CDRAGON}/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-{{tier}}.png"
CACHE_HOURS = 12


def game_asset_url(path: str | None, base: str = CDRAGON) -> str | None:
    """'ASSETS/Characters/X/HUD/X_Square.TFT_Set16.tex' -> URL .png CommunityDragon."""
    if not path or path.startswith("{"):      # « {hash} » : chemin inconnu de CommunityDragon
        return None
    p = re.sub(r"\.(tex|dds)$", ".png", path.lower())
    return f"{base}/game/{p}"


def plugin_asset_url(path: str | None) -> str | None:
    """'/lol-game-data/assets/ASSETS/...png' -> URL CommunityDragon."""
    if not path:
        return None
    prefix = "/lol-game-data/assets/"
    if path.startswith(prefix):
        path = path[len(prefix):]
    return f"{CDRAGON}/plugins/rcp-be-lol-game-data/global/default/{path.lower()}"


# Noms connus que la mise en forme automatique rendrait mal
SPECIAL_NAMES = {"RnB": "R&B", "KSante": "K'Santé", "KogMaw": "Kog'Maw", "RekSai": "Rek'Sai",
                 "KaiSa": "Kai'Sa", "Kaisa": "Kai'Sa", "ChoGath": "Cho'Gath", "VelKoz": "Vel'Koz", "KhaZix": "Kha'Zix",
                 "BelVeth": "Bel'Veth", "MonkeyKing": "Wukong", "JarvanIV": "Jarvan IV", "TahmKench": "Tahm Kench",
                 # Set 19 : nom interne de la synergie -> nom affiché en jeu (le logo et l'emblème portent ce nom)
                 "Mosher": "Slayer", "DemonVision": "Rock", "Glitterbomb": "Hyperpop",
                 "Virtuosos": "Classical", "Oceansong": "Beach Pop"}


# Noms provisoires laissés par Riot dans les données d'un set tout neuf (« Emblem CHANGEME »…) : l'entrée
# entière (nom et icône) est alors ignorée au profit du nom de secours et de l'icône trouvée ailleurs.
PLACEHOLDER_RE = re.compile(r"changeme|placeholder|^\s*$|^tft\d*_", re.IGNORECASE)


# Noms techniques provisoires que Riot renvoie encore dans les parties. Set 19 : l'emblème Prodigy s'appelle
# « TFT_Emblem_CHANGEME » (vu deux fois, sur des unités qui gagnaient Prodigy).
ITEM_API_FIXES = {"TFT_Emblem_CHANGEME": "DA_Prodigy19_Emblem"}


def is_placeholder(name: str | None) -> bool:
    return not name or bool(PLACEHOLDER_RE.search(name))


def fallback_name(api_name: str) -> str:
    """Nom lisible à partir d'un nom technique, quand CommunityDragon ne le connaît pas encore.

    'TFT16_KobukoYuumi' -> 'Kobuko Yuumi'   'DA_Galio19' -> 'Galio'
    'DA_TwistedFate19_UniqueTrait' -> 'Twisted Fate'   'DA_Mosher19_Emblem' -> 'Emblème Slayer'
    'DA_18_Elderwood' -> 'Elderwood'   'TFT_Item_InfinityEdge' -> 'Infinity Edge'
    """
    name = re.sub(r"^(TFT\d*|DA)_", "", api_name)
    name = re.sub(r"^(Item|Augment|\d+)_", "", name)
    name = re.sub(r"_?(Unique|RisingStar)Trait\d*", "", name)        # traits propres à une unité
    name = re.sub(r"^Component_", "", name)                          # composants d'objets
    name = re.sub(r"(?<=[A-Za-z])\d+(?=_|$)", "", name)          # Galio19 -> Galio
    emblem = re.match(r"^(.+?)_?Emblem(Item)?$", name)
    if emblem:                                                       # nom de la synergie comme en jeu
        return "Emblème " + trait_name(emblem.group(1))
    words = []
    for part in filter(None, name.split("_")):
        words.append(SPECIAL_NAMES.get(part) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", part))
    label = " ".join(words).strip()
    if label.endswith(" Emblem"):
        label = "Emblème " + label[: -len(" Emblem")]
    return label or api_name


# Noms de synergies affichés en jeu (en anglais), indexés par nom interne normalisé (minuscules, sans
# chiffres ni séparateurs). Utile pour un set que CommunityDragon ne décrit pas encore : l'API Riot ne
# renvoie que des noms internes, parfois très différents du nom en jeu (Mosher -> Slayer…).
TRAIT_NAMES = {
    # Set 19 : origines
    "beachpop": "Beach Pop", "oceansong": "Beach Pop",
    "classical": "Classical", "virtuoso": "Classical", "virtuosos": "Classical",
    "gufeng": "Gu Feng", "heavenscale": "Gu Feng",
    "hyperpop": "Hyperpop", "glitterbomb": "Hyperpop",
    "rock": "Rock", "demonvision": "Rock",
    "edm": "EDM", "heartsteel": "Heartsteel", "illbeats": "Illbeats", "ionicspark": "Ionic Spark",
    "jazz": "Jazz", "kda": "K/DA", "pentakill": "Pentakill", "rnb": "R&B", "truedamage": "True Damage",
    "eightbit": "8-Bit", "8bit": "8-Bit", "beatmaster": "Beat Master", "boyband": "Boy Band",
    "composer": "Composer", "country": "Country", "disco": "Disco", "emo": "Emo", "freestyle": "Freestyle",
    "goth": "Goth", "hypeman": "Hype Man", "indie": "Indie", "risingstar": "Rising Star", "superstar": "Superstar", "mariachi": "Mariachi",
    "melodicheart": "Melodic Heart", "onemonsterband": "One Monster Band", "producer": "Producer",
    "recordmogul": "Record Mogul", "synthwave": "Synthwave", "tango": "Tango", "windblessed": "Windblessed",
    # Set 19 : classes
    "arcanist": "Arcanist", "bodyguard": "Bodyguard", "choreographer": "Choreographer", "collab": "Collab",
    "encore": "Encore", "frontman": "Frontman", "hitmaker": "Hitmaker", "juggernaut": "Juggernaut",
    "manager": "Manager", "prodigy": "Prodigy", "renegade": "Renegade", "slayer": "Slayer", "mosher": "Slayer",
    "swiftstriker": "Swiftstriker", "trickshot": "Trickshot",
}

# Synergies propres à un champion (l'API les nomme d'après le champion : DA_TwistedFate19_UniqueTrait).
UNIQUE_TRAIT_NAMES = {
    "missfortune": "8-Bit", "rell": "Beat Master", "rakan": "Boy Band", "malzahar": "Composer",
    "alistar": "Country", "nunu": "Disco", "nunuwillump": "Disco", "amumu": "Emo", "akali": "Freestyle",
    "zeri": "Goth", "teemo": "Hype Man", "seraphine": "Indie", "nidalee": "Mariachi", "gwen": "Melodic Heart",
    "baron": "One Monster Band", "baronnashor": "One Monster Band", "sona": "Producer",
    "drmundo": "Record Mogul", "mundo": "Record Mogul", "garen": "Synthwave", "twistedfate": "Tango",
    "janna": "Windblessed",
}


def _trait_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def trait_name(api_name: str) -> str:
    """Nom en jeu (anglais) d'une synergie à partir de son nom technique.

    'DA_Mosher19' -> 'Slayer'   'DA_KDA19' -> 'K/DA'   'DA_TwistedFate19_UniqueTrait' -> 'Tango'
    'DA_Seraphine19_SuperstarTrait' -> 'Superstar' (Seraphine : Indie, puis Rising Star, puis Superstar)
    Inconnue : nom technique rendu lisible ('TFT16_Bastion' -> 'Bastion').
    """
    name = re.sub(r"^(TFT\d*|DA)_", "", api_name)
    name = re.sub(r"^\d+_", "", name)
    suffix = re.search(r"_?([A-Za-z]*)Trait\d*$", name)
    base = name[: suffix.start()] if suffix else name
    base = re.sub(r"(?<=[A-Za-z])\d+(?=_|$)", "", base)
    key = _trait_key(base)
    if suffix:
        stage = _trait_key(suffix.group(1))
        if stage in TRAIT_NAMES:                       # 'SuperstarTrait' -> 'Superstar'
            return TRAIT_NAMES[stage]
        if key in UNIQUE_TRAIT_NAMES:                  # 'UniqueTrait' : synergie du champion
            return UNIQUE_TRAIT_NAMES[key]
    if key in TRAIT_NAMES:
        return TRAIT_NAMES[key]
    for part in base.split("_"):                       # 'Seraphine_Indie' -> 'Indie'
        if _trait_key(part) in TRAIT_NAMES:
            return TRAIT_NAMES[_trait_key(part)]
    if key in UNIQUE_TRAIT_NAMES:
        return UNIQUE_TRAIT_NAMES[key]
    return fallback_name(api_name)


def item_key(api_name: str) -> str:
    """Clé de rapprochement d'un objet, indépendante des préfixes du set.

    'TFT_Item_Artifact_ZekesHerald', 'TFT19_Item_ZekesHerald' et 'DA_ZekesHerald19' -> 'zekesherald'.
    Sert quand Riot renvoie un nom technique que CommunityDragon range sous une autre variante.
    """
    name = api_name
    for _ in range(5):
        stripped = re.sub(r"^(TFT\d*|DA|Item|Artifact|Ornn|\d+)_", "", name, flags=re.IGNORECASE)
        if stripped == name:
            break
        name = stripped
    key = re.sub(r"[^a-z]", "", re.sub(r"\d+", "", name).lower())
    return re.sub(r"(?<=.)item$", "", key)          # 'MosherEmblemItem' et 'Mosher_Emblem' : même objet


def square_icon(champion: dict) -> str | None:
    """Icône carrée d'une unité : on préfère les fichiers *_square (sets Unreal Engine 18+)."""
    paths = [p for p in (champion.get("tileIcon"), champion.get("squareIcon"), champion.get("icon"))
             if p and not p.startswith("{")]
    for p in paths:
        if "square" in p.lower():
            return p
    return paths[0] if paths else None


class GameData:
    def __init__(self, session: aiohttp.ClientSession, data_dir: str, lang: str):
        self.session = session
        self.data_dir = data_dir
        self.lang = lang
        self.units: dict[str, dict] = {}
        self.items: dict[str, dict] = {}
        self.item_aliases: dict[str, dict] = {}
        self.traits: dict[str, dict] = {}
        self.trait_names_en: dict[str, str] = {}      # synergies toujours affichées en anglais, comme en jeu
        self.companions: dict[str, str] = {}
        self.loaded_at = 0.0
        self.forced_at = 0.0
        self.explore = ExploreIcons(session)

    async def fill_icons(self, units: list[str], items: list[str], set_number: int | None,
                         traits: list[str] = ()) -> None:
        """Complète les icônes manquantes (set tout juste sorti) depuis explore.communitydragon.org."""
        if not set_number:
            return
        for api in units:
            entry = self.unit(api)
            if not entry["icon"]:
                url = await self.explore.unit_icon(api, set_number)
                if url:
                    self.units[api] = {**entry, "icon": url}
        for api in items:
            api = ITEM_API_FIXES.get(api, api)
            entry = self.item(api)
            if entry["icon"]:
                continue
            if re.search(r"Emblem(Item)?$", api):
                url = await self.explore.emblem_icon(api, set_number)
            else:
                url = (await self.explore.item_icon(api)               # objets d'Ornn, composants…
                       or await self.explore.owner_item_icon(api, set_number))   # objet de Bard, de Gu Feng…
            if url:
                self.items[api] = {**entry, "icon": url}
        for api in traits:
            entry = self.trait(api)
            if not entry["icon"]:
                url = await self.explore.trait_icon(api, set_number, entry["name"])
                if url:
                    self.traits[api] = {**entry, "icon": url}

    def save_match(self, match: dict, keep: int = 30) -> None:
        """Garde une copie brute des derniers matchs dans data/matches (utile pour le diagnostic)."""
        try:
            folder = os.path.join(self.data_dir, "matches")
            os.makedirs(folder, exist_ok=True)
            mid = match.get("metadata", {}).get("match_id", "inconnu")
            with open(os.path.join(folder, f"{mid}.json"), "w", encoding="utf-8") as f:
                json.dump(match, f, ensure_ascii=False, indent=1)
            files = sorted((os.path.join(folder, n) for n in os.listdir(folder)), key=os.path.getmtime)
            for old in files[:-keep]:
                os.remove(old)
        except OSError as exc:
            log.warning("Sauvegarde du match impossible : %s", exc)

    async def _cached_json(self, url: str, filename: str, force: bool = False):
        path = os.path.join(self.data_dir, filename)
        fresh = (not force and os.path.exists(path)
                 and time.time() - os.path.getmtime(path) < CACHE_HOURS * 3600)
        if not fresh:
            try:
                async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as r:
                    r.raise_for_status()
                    raw = await r.read()
                os.makedirs(self.data_dir, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(raw)
            except Exception as exc:  # noqa: BLE001
                log.warning("Téléchargement impossible (%s) : %s", url, exc)
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return json.loads(f.read())

    async def refresh(self, force: bool = False) -> None:
        if force and time.time() - self.forced_at < 600:
            force = False            # au plus un re-téléchargement forcé toutes les 10 min
        if not force and time.time() - self.loaded_at < CACHE_HOURS * 3600:
            return
        if force:
            self.forced_at = time.time()
        # 1) données du jeu en ligne ; 2) PBE pour compléter ce que « latest » ne connaît pas encore
        units, items, traits, aliases = {}, {}, {}, {}
        for base, filename in ((CDRAGON, f"cdragon_tft_{self.lang}.json"),
                               (CDRAGON_PBE, f"cdragon_tft_pbe_{self.lang}.json")):
            data = await self._cached_json(f"{base}/cdragon/tft/{self.lang}.json", filename, force)
            if data:
                self._ingest(data, base, units, items, traits, aliases)
            del data
        if units or items or traits:
            self.units, self.items, self.traits, self.item_aliases = units, items, traits, aliases
        names_en = {api: t["name"] for api, t in traits.items()} if self.lang.startswith("en") else {}
        if not names_en:
            for base, filename in ((CDRAGON, "cdragon_tft_en_us.json"), (CDRAGON_PBE, "cdragon_tft_pbe_en_us.json")):
                data = await self._cached_json(f"{base}/cdragon/tft/en_us.json", filename, force)
                for st in (data or {}).get("setData", []):
                    for t in st.get("traits", []):
                        if t.get("apiName") and t.get("name") and t["apiName"] not in names_en:
                            names_en[t["apiName"]] = t["name"]
                del data
        if names_en:
            self.trait_names_en = names_en
        comps = await self._cached_json(COMPANIONS_URL, "companions.json", force)
        if comps:
            self.companions = {c["contentId"]: plugin_asset_url(c.get("loadoutsIcon"))
                               for c in comps if c.get("contentId")}
        self.loaded_at = time.time()
        log.info("Données TFT : %d unités, %d objets, %d traits, %d tacticiens",
                 len(self.units), len(self.items), len(self.traits), len(self.companions))

    @staticmethod
    def _ingest(data: dict, base: str, units: dict, items: dict, traits: dict,
                aliases: dict | None = None) -> None:
        """Ajoute les entrées absentes (la première source chargée reste prioritaire)."""
        for item in data.get("items", []):
            api = item.get("apiName")
            if api and api not in items:
                placeholder = is_placeholder(item.get("name"))
                items[api] = {"name": fallback_name(api) if placeholder else item["name"],
                              "icon": None if placeholder else game_asset_url(item.get("icon"), base)}
            if api and aliases is not None:
                key, entry = item_key(api), items[api]
                # une variante avec icône l'emporte sur une variante sans
                if key and (key not in aliases or (entry["icon"] and not aliases[key]["icon"])):
                    aliases[key] = entry
        for st in data.get("setData", []):
            for c in st.get("champions", []):
                api = c.get("apiName")
                if api and (api not in units or not units[api]["icon"]):
                    units[api] = {"name": fallback_name(api) if is_placeholder(c.get("name")) else c["name"],
                                  "icon": game_asset_url(square_icon(c), base), "cost": c.get("cost")}
            for t in st.get("traits", []):
                api = t.get("apiName")
                if api and api not in traits:
                    traits[api] = {"name": t.get("name") or fallback_name(api),
                                   "icon": game_asset_url(t.get("icon"), base)}

    def unit(self, api: str) -> dict:
        return self.units.get(api) or {"name": fallback_name(api), "icon": None}

    def item(self, api: str) -> dict:
        if api in ITEM_API_FIXES:
            api = ITEM_API_FIXES[api]
        if "changeme" in api.lower():
            # Autre nom technique provisoire de Riot : impossible de savoir quel objet c'est ;
            # pour un emblème, on montre la spatule plutôt qu'un texte.
            if "emblem" in api.lower():
                spatula = self.items.get("TFT_Item_Spatula") or {}
                return {"name": "Emblème", "icon": spatula.get("icon")}
            return {"name": "Objet inconnu", "icon": None}
        entry = self.items.get(api)
        if entry and entry["icon"]:
            return entry
        alias = self.item_aliases.get(item_key(api))
        if alias and alias["icon"]:
            return alias
        return entry or alias or {"name": fallback_name(api), "icon": None}

    def trait(self, api: str) -> dict:
        """Synergie : nom anglais (comme en jeu) quelle que soit la langue des autres noms."""
        entry = self.traits.get(api) or {"icon": None}
        return {**entry, "name": self.trait_names_en.get(api) or trait_name(api)}

    def companion_icon(self, companion: dict | None) -> str | None:
        if not companion:
            return None
        return self.companions.get(companion.get("content_ID", ""))


# --- Emojis -------------------------------------------------------------------

TRAIT_COLORS = {
    "bronze": (176, 116, 72),
    "silver": (170, 182, 190),
    "gold": (230, 186, 70),
    "prismatic": (196, 120, 255),
    "unique": (240, 110, 40),
}
TRAIT_FALLBACK = {"bronze": "🟫", "silver": "⬜", "gold": "🟨", "prismatic": "🟪", "unique": "🟧"}


# Emojis de placement pour /profil : carré arrondi avec le chiffre (or : 1re, vert : top 4, rouge : bottom 4)
PLACE_COLORS = {1: ((241, 196, 15), (40, 32, 0)), **{p: ((59, 165, 93), (255, 255, 255)) for p in (2, 3, 4)},
                **{p: ((218, 55, 60), (255, 255, 255)) for p in (5, 6, 7, 8)}}
PLACE_FALLBACK = {1: "🟨", 2: "🟩", 3: "🟩", 4: "🟩", 5: "🟥", 6: "🟥", 7: "🟥", 8: "🟥"}
BOLD_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def placement_png(place: int, size: int = 128) -> bytes:
    from PIL import ImageFont
    bg, fg = PLACE_COLORS[place]
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, size - 5, size - 5), radius=size // 5, fill=bg + (255,))
    path = next((p for p in BOLD_FONTS if os.path.exists(p)), None)
    fnt = ImageFont.truetype(path, int(size * 0.72)) if path else ImageFont.load_default(size=int(size * 0.72))
    d.text((size / 2, size / 2 + size * 0.02), str(place), font=fnt, fill=fg, anchor="mm")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def emoji_name(prefix: str, api_name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "", api_name)
    clean = re.sub(r"^TFT_?(Item_)?", "", clean) or clean
    name = f"{prefix}_{clean}"
    if len(name) > 32:
        digest = hashlib.sha1(api_name.encode()).hexdigest()[:6]
        name = f"{name[:25]}_{digest}"
    return name


def to_emoji_png(raw: bytes, size: int = 96) -> bytes:
    img = Image.open(io.BytesIO(raw)).convert("RGBA")
    bbox = img.getchannel("A").getbbox()
    if bbox:
        img = img.crop(bbox)
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    canvas = canvas.resize((size, size), Image.LANCZOS)
    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def hexagon_png(color: tuple[int, int, int], size: int = 96) -> bytes:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, r = size / 2, size * 0.46
    pts = [(c + r * math.cos(math.radians(60 * i - 90)), c + r * math.sin(math.radians(60 * i - 90)))
           for i in range(6)]
    darker = tuple(int(v * 0.55) for v in color)
    d.polygon(pts, fill=darker)
    inner = [(c + (x - c) * 0.78, c + (y - c) * 0.78) for x, y in pts]
    d.polygon(inner, fill=color)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def trait_emoji_png(icon_raw: bytes, color: tuple[int, int, int], size: int = 96) -> bytes:
    """Logo de la synergie (sombre, comme en jeu) posé sur l'hexagone de la couleur du palier."""
    base = Image.open(io.BytesIO(hexagon_png(color, size))).convert("RGBA")
    icon = Image.open(io.BytesIO(icon_raw)).convert("RGBA")
    bbox = icon.getchannel("A").getbbox()
    if bbox:
        icon = icon.crop(bbox)
    box = int(size * 0.5)
    ratio = box / max(icon.size)
    icon = icon.resize((max(1, round(icon.width * ratio)), max(1, round(icon.height * ratio))), Image.LANCZOS)
    dark = Image.new("RGBA", icon.size, (28, 24, 20, 255))
    dark.putalpha(icon.getchannel("A"))
    base.alpha_composite(dark, ((size - icon.width) // 2, (size - icon.height) // 2))
    out = io.BytesIO()
    base.save(out, format="PNG", optimize=True)
    return out.getvalue()


class EmojiManager:
    """Crée à la demande des emojis d'application (icônes d'unités, objets, rangs)."""

    MAX_EMOJIS = 1950

    def __init__(self, client: discord.Client, session: aiohttp.ClientSession):
        self.client = client
        self.session = session
        self.cache: dict[str, str] = {}
        self.failed: set[str] = set()
        self.lock = asyncio.Lock()

    def reset_failures(self) -> None:
        """Permet de réessayer les emojis qui avaient échoué (ex. icône publiée entre-temps)."""
        self.failed.clear()

    async def load(self) -> None:
        try:
            for e in await self.client.fetch_application_emojis():
                self.cache[e.name] = str(e)
            log.info("%d emojis d'application chargés", len(self.cache))
        except discord.HTTPException as exc:
            log.warning("Impossible de lister les emojis d'application : %s", exc)
        for style, color in TRAIT_COLORS.items():
            await self._ensure(f"trait_{style}", lambda c=color: hexagon_png(c))
        for place in PLACE_COLORS:
            await self._ensure(f"place_{place}", lambda p=place: placement_png(p))

    async def _download(self, url: str) -> bytes:
        async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            r.raise_for_status()
            return to_emoji_png(await r.read())

    async def _ensure(self, name: str, producer) -> str | None:
        if name in self.cache:
            return self.cache[name]
        if name in self.failed or len(self.cache) >= self.MAX_EMOJIS:
            return None
        async with self.lock:
            if name in self.cache:
                return self.cache[name]
            try:
                data = producer()
                if asyncio.iscoroutine(data):
                    data = await data
                emoji = await self.client.create_application_emoji(name=name, image=data)
                self.cache[name] = str(emoji)
                return self.cache[name]
            except Exception as exc:  # noqa: BLE001
                log.warning("Emoji %s non créé : %s", name, exc)
                self.failed.add(name)
                return None

    async def from_url(self, prefix: str, api_name: str, url: str | None) -> str:
        name = emoji_name(prefix, api_name)
        if name in self.cache:
            return self.cache[name]
        if not url:
            return ""
        return await self._ensure(name, lambda: self._download(url)) or ""

    async def rank(self, tier: str | None) -> str:
        if not tier:
            return ""
        t = tier.lower()
        return await self.from_url("rank", t, RANK_EMBLEM_URL.format(tier=t))

    async def _download_raw(self, url: str) -> bytes:
        async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            r.raise_for_status()
            return await r.read()

    async def trait_icon(self, api_name: str, style: str, url: str | None) -> str:
        """Logo de la synergie sur l'hexagone du palier ; à défaut, l'hexagone seul."""
        if url and style in TRAIT_COLORS:
            name = emoji_name(f"t{style[0]}", api_name)
            icon = await self._ensure(name, lambda: self._trait_png(url, TRAIT_COLORS[style]))
            if icon:
                return icon
        return self.trait_style(style)

    async def _trait_png(self, url: str, color: tuple[int, int, int]) -> bytes:
        return trait_emoji_png(await self._download_raw(url), color)

    def placement(self, place: int) -> str:
        """Emoji « chiffre dans un carré » ; à défaut, carré de couleur suivi du chiffre."""
        place = min(max(int(place), 1), 8)
        return self.cache.get(f"place_{place}") or f"{PLACE_FALLBACK[place]}{place}"

    def trait_style(self, style: str) -> str:
        return self.cache.get(f"trait_{style}") or TRAIT_FALLBACK[style]
