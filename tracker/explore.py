"""Icônes du set en cours depuis explore.communitydragon.org.

Depuis le passage de TFT sous Unreal Engine, CommunityDragon publie les nouveaux sets dans un
nouvel explorateur, avant (ou à la place de) l'ancien export JSON. On y trouve notamment :
  tft/plugins/gamefeatures/set_19/content/champions/galio/ui/t_19_galio_teamplanner_portrait.png
  tft/plugins/gamefeatures/set_19/content/traits/_traiticons/iconitem/t_mosher19_emblem.png
Les listings de dossiers sont disponibles en JSON (/json/<chemin>/), ce qui évite de
télécharger l'index complet. Tout est mis en cache pour ménager leur serveur.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import aiohttp

log = logging.getLogger(__name__)

EXPLORE = "https://explore.communitydragon.org"
CHANNELS = ("latest", "pbe")          # « latest » d'abord, le PBE en secours
LISTING_TTL = 6 * 3600
HEADERS = {"User-Agent": "TFT-LP-Tracker (bot Discord privé, cache 6 h)"}

# Ordre de préférence des fichiers d'un dossier champions/<nom>/ui/
# « _adj » : variantes recadrées rangées dans ui/adjusted/ (Samira, set 19 : t_set19_samira_teamplanner_adj_256x256.png).
# En dernier recours, l'icône carrée à la racine du dossier (t_samira19_icon.png).
PORTRAIT_PATTERNS = [r"_teamplanner_portrait\.png$", r"teamplanner(_adj)?_\d+x\d+\.png$",
                     r"portrait(_adj)?_\d+x\d+\.png$", r"_mobile(_adj)?(_\d+x\d+)?\.png$", r"_pc(_adj)?(_\d+x\d+|\d*)\.png$",
                     r"^t_[a-z_]+\d*_icon\.png$"]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def unit_key(api_name: str) -> str:
    """'DA_Galio19' -> 'galio', 'DA_19_Ahri' -> 'ahri', 'DA_Seraphine19_Indie' -> 'seraphineindie'."""
    name = re.sub(r"^(TFT\d*|DA)_", "", api_name)
    name = re.sub(r"^\d+_", "", name)
    return _norm(re.sub(r"\d+", "", name))


def match_folder(api_name: str, folders: list[str]) -> str | None:
    """Dossier champions/<x> correspondant à une unité (égalité, sinon plus long préfixe commun)."""
    key = unit_key(api_name)
    by_norm = {_norm(f): f for f in folders}
    if key in by_norm:
        return by_norm[key]
    candidates = [n for n in by_norm if len(n) >= 3 and (key.startswith(n) or n.startswith(key))]
    return by_norm[max(candidates, key=len)] if candidates else None


def pick_portrait(files: list[str]) -> str | None:
    pngs = [f for f in files if f.endswith(".png")]
    for pattern in PORTRAIT_PATTERNS:
        for f in pngs:
            if re.search(pattern, f):
                return f
    return None


# Set 19 : certaines synergies ont un nom interne différent du nom affiché, et leurs fichiers
# (logo, parfois l'emblème) portent le nom affiché. 'Mosher' est la synergie Slayer (dossier traits/mosher/,
# mais t_traiticon_19_slayer.png et t_slayer19_emblem.png) ; 'DemonVision' est Rock (logo
# t_traiticon_19_rock.png, augment « rock » dans traits/demonvision/, mais emblème t_demonvision19_emblem.png) ;
# 'Glitterbomb' est Hyperpop (logo t_traiticon_19_hyperpop.png et emblème t_hyperpop19_emblem.png) ;
# 'Oceansong' est Beach Pop (emblème encore nommé t_oceansong19_emblem.png, logo pas encore publié).
# 'Virtuosos' s'affiche Classical mais son logo s'appelle t_traiticon_19_virtuoso.png : pas d'alias de fichier.
# 'Synthwave' (Garen) : seul logo sans synergie connue, t_traiticon_19_synchmancer.png (déduction).
TRAIT_FILE_ALIASES = {"mosher": "slayer", "demonvision": "rock", "glitterbomb": "hyperpop", "oceansong": "beachpop",
                      "synthwave": "synchmancer"}


def emblem_file(api_name: str, files: list[str]) -> str | None:
    """'DA_Mosher19_Emblem' -> 't_mosher19_emblem.png' (ou 't_mosher_emblem.png', 't_19_mosher_emblem.png'…)."""
    m = re.match(r"^(?:DA_|TFT\d*_)?(?:Item_)?(.+?)_?Emblem(?:Item)?$", api_name)
    if not m:
        return None
    trait = m.group(1).lower()
    trait_no_set = re.sub(r"\d+$", "", trait)
    names = [(trait, trait_no_set)]
    alias = TRAIT_FILE_ALIASES.get(_norm(trait_no_set))
    if alias:                                           # l'emblème peut porter l'un ou l'autre nom
        names.append((alias + trait[len(trait_no_set):], alias))
    for t, t_no_set in names:
        for candidate in (f"t_{t}_emblem.png", f"t_{t_no_set}_emblem.png"):
            if candidate in files:
                return candidate
    for _, t_no_set in names:
        wanted = _norm(t_no_set) + "emblem"           # rapprochement souple, chiffres et séparateurs ignorés
        for f in files:
            if f.endswith(".png") and _norm(re.sub(r"^t_|\.png$", "", f)) == wanted:
                return f
    return None


def trait_key(api_name: str) -> str:
    """'DA_Mosher19' -> 'mosher', 'TFT13_Academy' -> 'academy', 'DA_TwistedFate19_UniqueTrait' -> 'twistedfate'."""
    name = re.sub(r"^(TFT\d*|DA)_", "", api_name)
    name = re.sub(r"^\d+_", "", name)
    name = re.sub(r"_?(Unique|RisingStar)Trait\d*$", "", name)
    key = _norm(name)
    return TRAIT_FILE_ALIASES.get(key, key)


def _icon_stem(filename: str) -> str:
    """'t_traiticon_19_pentakill.png' -> 'pentakill', 't_arcanist19.png' -> 'arcanist'."""
    stem = filename.lower()
    stem = stem[:-4] if stem.endswith(".png") else stem
    for _ in range(4):
        new = re.sub(r"^(t_|trait_?icon_|icon_|\d+_)", "", stem)
        if new == stem:
            break
        stem = new
    return _norm(stem)


def trait_file(api_name: str, files: list[str], display_name: str | None = None) -> str | None:
    """Icône de synergie dans un listing (hors emblèmes).

    Set 19 : '_traiticons/iconmask/t_traiticon_19_pentakill.png', ou 't_arcanist19.png' à la racine.
    display_name (nom en jeu) sert aux synergies propres à un champion : 'DA_Teemo19_UniqueTrait' est
    'Hype Man', dont le logo est t_traiticon_19_hypeman.png.
    """
    key = trait_key(api_name)
    keys = [key]
    if display_name:
        shown = _norm(display_name)
        keys.append(TRAIT_FILE_ALIASES.get(shown, shown))
    pngs = [f for f in files if f.endswith(".png") and "emblem" not in f.lower()]
    for k in keys:
        for f in pngs:
            if len(k) >= 3 and _icon_stem(f) == k:
                return f
    if len(key) < 3:
        return None
    close = None
    for f in pngs:
        stem = _icon_stem(f)
        # 'virtuoso' pour 'Virtuosos', 'mosher_trait' pour 'Mosher' : petites différences tolérées
        if close is None and len(stem) >= 4 and (stem.startswith(key) or key.startswith(stem)) \
                and abs(len(stem) - len(key)) <= 6:
            close = f
    return close


ITEM_ROOT = "tft/plugins/gamefeatures/item_shared/content/item/"


def owner_item(api_name: str) -> tuple[str, str] | None:
    """Objet propre à un champion ou à une synergie : 'DA_Bard19_UniqueItem' -> ('Bard', 'UniqueItem'),
    'DA_Heavenscale19_HeavenlyPrayer' -> ('Heavenscale', 'HeavenlyPrayer')."""
    m = re.match(r"^(?:DA|TFT\d*)_(?:\d+_)?([A-Za-z]+?)\d*_([A-Za-z0-9_]+)$", api_name)
    return (m.group(1), m.group(2)) if m else None


def owner_item_folder(owner: str, item: str, folders: list[str]) -> str | None:
    """'bard19_uniqueitem', 'heavenscale19_heavenlyprayer' ou 'dangerousitem' (chiffres et « _ » ignorés)."""
    wanted = {_norm(item), _norm(owner + item)}
    return next((f for f in folders if _norm(f) in wanted), None)


def pick_item_png(files: list[str]) -> str | None:
    pngs = [f for f in files if f.lower().endswith(".png") and "disabled" not in f.lower()]
    return next((f for f in pngs if "icon" in f.lower()), pngs[0] if pngs else None)


def item_lookup_key(api_name: str) -> str:
    """Même rapprochement que assets.item_key (dupliqué pour éviter un import circulaire)."""
    name = api_name
    for _ in range(5):
        stripped = re.sub(r"^(TFT\d*|DA|Item|Artifact|Ornn|Component|Consumable|\d+)_", "", name, flags=re.IGNORECASE)
        if stripped == name:
            break
        name = stripped
    key = _norm(re.sub(r"\d+", "", name))
    return re.sub(r"(?<=.)item$", "", key)


def item_folder(api_name: str, folders: list[str]) -> str | None:
    """'TFT_Item_Artifact_Mittens' -> 'artifact_mittens', 'TFT_Item_InfinityEdge' -> 'infinityedge'."""
    key = item_lookup_key(api_name)
    if len(key) < 3:
        return None
    for f in folders:
        if "." in f:
            continue
        if _norm(re.sub(r"^(artifact|component|consumable)_", "", f.lower())) == key:
            return f
    return None


RAW = "https://raw.communitydragon.org"
# Objets donnés par des augments (Zeke's Herald, Randuin's Omen…) : ni dans item_shared/ ni (toujours)
# dans les données du jeu, mais leur icône est là, ex. 'randuinsomen_xl.png'.
RAW_ITEM_DIR = "game/assets/maps/particles/tft/item_icons/standard/"


def raw_item_file(api_name: str, files: list[str]) -> str | None:
    """'TFT_Item_RanduinsOmen' -> 'randuinsomen_xl.png', 'TFT_Item_ZekesHerald' -> 'zekes_herald.png'."""
    key = item_lookup_key(api_name)
    if len(key) < 3:
        return None
    for f in files:
        low = f.lower()
        if low.endswith(".png") and _norm(re.sub(r"_(xl|l|m|s|sm|small|large)$", "", low[:-4])) == key:
            return f
    return None


class ExploreIcons:
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.listings: dict[str, tuple[float, list[str]]] = {}
        self.resolved: dict[str, tuple[float, str | None]] = {}

    async def _list(self, channel: str, path: str) -> list[str]:
        key = f"{channel}/{path}"
        cached = self.listings.get(key)
        if cached and time.time() - cached[0] < LISTING_TTL:
            return cached[1]
        names: list[str] = []
        try:
            async with self.session.get(f"{EXPLORE}/json/tft/{channel}/{path}", headers=HEADERS,
                                        timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    names = [e["name"] for e in await r.json(content_type=None) if e.get("name")]
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.debug("Listing explore %s : %s", key, exc)
        self.listings[key] = (time.time(), names)
        return names

    async def _raw_list(self, channel: str, path: str) -> list[str]:
        """Fichiers .png d'un dossier de raw.communitydragon.org (page HTML de listing)."""
        key = f"raw:{channel}/{path}"
        cached = self.listings.get(key)
        if cached and time.time() - cached[0] < LISTING_TTL:
            return cached[1]
        names: list[str] = []
        try:
            async with self.session.get(f"{RAW}/{channel}/{path}", headers=HEADERS,
                                        timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    html = await r.text()
                    names = sorted(set(re.findall(r'href="(?:[^"]*/)?([^"/?#]+\.png)"', html, re.IGNORECASE)))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.debug("Listing raw %s : %s", key, exc)
        self.listings[key] = (time.time(), names)
        return names

    async def _resolve(self, cache_key: str, finder) -> str | None:
        cached = self.resolved.get(cache_key)
        if cached and (cached[1] or time.time() - cached[0] < LISTING_TTL):
            return cached[1]
        url = None
        for channel in CHANNELS:
            url = await finder(channel)
            if url:
                break
        self.resolved[cache_key] = (time.time(), url)
        return url

    async def unit_icon(self, api_name: str, set_number: int) -> str | None:
        root = f"tft/plugins/gamefeatures/set_{set_number}/content/champions/"

        async def finder(channel: str) -> str | None:
            folder = match_folder(api_name, await self._list(channel, root))
            if not folder:
                return None
            for sub in ("ui/", "ui/adjusted/", ""):
                f = pick_portrait(await self._list(channel, f"{root}{folder}/{sub}"))
                if f:
                    return f"{EXPLORE}/tft/{channel}/{root}{folder}/{sub}{f}"
            return None

        return await self._resolve(f"unit:{set_number}:{api_name}", finder)

    async def emblem_icon(self, api_name: str, set_number: int) -> str | None:
        root = f"tft/plugins/gamefeatures/set_{set_number}/content/traits/_traiticons/iconitem/"

        async def finder(channel: str) -> str | None:
            f = emblem_file(api_name, await self._list(channel, root))
            return f"{EXPLORE}/tft/{channel}/{root}{f}" if f else None

        return await self._resolve(f"emblem:{set_number}:{api_name}", finder)

    async def trait_icon(self, api_name: str, set_number: int, display_name: str | None = None) -> str | None:
        """Logo de synergie : dossier _traiticons/ puis ses sous-dossiers (hors iconitem, réservé aux emblèmes)."""
        root = f"tft/plugins/gamefeatures/set_{set_number}/content/traits/_traiticons/"

        async def finder(channel: str) -> str | None:
            entries = await self._list(channel, root)
            f = trait_file(api_name, entries, display_name)
            if f:
                return f"{EXPLORE}/tft/{channel}/{root}{f}"
            subs = [e for e in entries if "." not in e and e.lower() != "iconitem"]
            subs.sort(key=lambda e: e.lower() != "iconmask")         # set 19 : logos dans iconmask/
            for sub in subs[:6]:
                f = trait_file(api_name, await self._list(channel, f"{root}{sub}/"), display_name)
                if f:
                    return f"{EXPLORE}/tft/{channel}/{root}{sub}/{f}"
            return None

        return await self._resolve(f"trait:{set_number}:{api_name}", finder)

    async def owner_item_icon(self, api_name: str, set_number: int) -> str | None:
        """Objet d'un champion (champions/bard/bard19_uniqueitem/) ou d'une synergie
        (traits/heavenscale/trait/items/dangerousitem/) : t_bard19_uniqueitemicon.png…"""
        parts = owner_item(api_name)
        if not parts:
            return None
        owner, item = parts
        root = f"tft/plugins/gamefeatures/set_{set_number}/content/"

        async def finder(channel: str) -> str | None:
            places = []
            champ = match_folder(f"DA_{owner}", await self._list(channel, f"{root}champions/"))
            if champ and _norm(champ) == _norm(owner):
                places.append(f"{root}champions/{champ}/")
            trait = next((f for f in await self._list(channel, f"{root}traits/") if _norm(f) == _norm(owner)), None)
            if trait:
                places += [f"{root}traits/{trait}/trait/items/", f"{root}traits/{trait}/trait/"]
            for place in places:
                folder = owner_item_folder(owner, item, await self._list(channel, place))
                if folder:
                    f = pick_item_png(await self._list(channel, f"{place}{folder}/"))
                    if f:
                        return f"{EXPLORE}/tft/{channel}/{place}{folder}/{f}"
            return None

        return await self._resolve(f"owneritem:{set_number}:{api_name}", finder)

    async def item_icon(self, api_name: str) -> str | None:
        """Icône d'objet (objets d'Ornn, composants…) : item_shared/content/item/<objet>/t_<objet>.png,
        sinon les icônes d'objets d'augments (raw : item_icons/standard/)."""

        async def finder(channel: str) -> str | None:
            folder = item_folder(api_name, await self._list(channel, ITEM_ROOT))
            if not folder:
                f = raw_item_file(api_name, await self._raw_list(channel, RAW_ITEM_DIR))
                return f"{RAW}/{channel}/{RAW_ITEM_DIR}{f}" if f else None
            pngs = [f for f in await self._list(channel, f"{ITEM_ROOT}{folder}/") if f.endswith(".png")]
            best = f"t_{folder}.png" if f"t_{folder}.png" in pngs else (pngs[0] if pngs else None)
            return f"{EXPLORE}/tft/{channel}/{ITEM_ROOT}{folder}/{best}" if best else None

        return await self._resolve(f"item:{api_name}", finder)
