"""Tests hors-ligne : faux client Riot + faux Discord. Lancer : python -m pytest -q"""
import asyncio
import os
import sys

import discord


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tracker import embeds  # noqa: E402
from tracker.assets import emoji_name, fallback_name, hexagon_png, to_emoji_png  # noqa: E402
from tracker.db import Database  # noqa: E402
from tracker.poller import Poller  # noqa: E402
from tracker.ranks import absolute_lp, average_rank, lp_delta  # noqa: E402

PUUID = "puuid-moi"


def make_match(match_id="EUW1_42", placement=4, queue=1100):
    return {
        "metadata": {"match_id": match_id, "participants": [PUUID, "autre"]},
        "info": {
            "game_datetime": 1764670000000, "game_length": 2179.4, "queue_id": queue,
            "participants": [{
                "puuid": PUUID, "placement": placement, "level": 8, "total_damage_to_players": 87,
                "riotIdGameName": "Moi", "riotIdTagline": "EUW",
                "companion": {"content_ID": "91f2e228-4e36-4dad-9a97-36036e3eca36"},
                "augments": ["TFT_Augment_Foo"],
                "traits": [
                    {"name": "TFT16_Yordle", "num_units": 8, "style": 4, "tier_current": 4, "tier_total": 4},
                    {"name": "TFT16_Defender", "num_units": 2, "style": 1, "tier_current": 1, "tier_total": 3},
                    {"name": "TFT16_StarForger", "num_units": 1, "style": 3, "tier_current": 1, "tier_total": 1},
                    {"name": "TFT16_Inactive", "num_units": 1, "style": 0, "tier_current": 0, "tier_total": 3},
                ],
                "units": [
                    {"character_id": "TFT16_Lulu", "tier": 2, "itemNames": []},
                    {"character_id": "TFT16_Rumble", "tier": 3,
                     "itemNames": ["TFT_Item_BlueBuff", "TFT_Item_RedBuff", "TFT_Item_RedBuff"]},
                    {"character_id": "TFT16_KobukoYuumi", "tier": 2, "itemNames": []},
                ],
            }, {"puuid": "autre", "placement": 1}],
        },
    }


class FakeData:
    def __init__(self):
        self.calls = 0

    async def refresh(self, force=False):
        self.calls += 1

    def unit(self, api):
        names = {"TFT16_KobukoYuumi": "Kobuko & Yuumi"}
        return {"name": names.get(api, fallback_name(api)), "icon": f"https://x/{api}.png"}

    def item(self, api):
        return {"name": fallback_name(api), "icon": f"https://x/{api}.png"}

    def trait(self, api):
        return {"name": fallback_name(api), "icon": None}

    def companion_icon(self, comp):
        return "https://x/companion.png"

    def save_match(self, match):
        self.saved = match["metadata"]["match_id"]


class FakeEmojis:
    async def from_url(self, prefix, api, url):
        return f"<:{emoji_name(prefix, api)}:1>"

    async def rank(self, tier):
        return f"<:rank_{tier.lower()}:1>" if tier else ""

    def trait_style(self, style):
        return f"<:trait_{style}:1>"

    async def trait_icon(self, api, style, url):
        return f"<:t{style[0]}_{api}:1>" if url else self.trait_style(style)

    def placement(self, place):
        return f"<:place_{place}:1>"


class FakeRiot:
    key_invalid = False
    last_ok = 0.0
    api_key = "RGAPI-old"

    def __init__(self):
        self.live = None
        self.entry = {"tier": "PLATINUM", "rank": "IV", "leaguePoints": 4, "wins": 10, "losses": 10,
                      "queueType": "RANKED_TFT"}
        self.match_obj = None
        self.ids = []

    async def active_game(self, puuid, platform):
        return self.live

    async def ranked_entry(self, puuid, platform):
        return dict(self.entry) if self.entry else None

    async def match_ids(self, puuid, platform, count=5):
        return self.ids

    async def match(self, mid, platform):
        return self.match_obj

    async def check_key(self, key, platform="euw1"):
        return 200 if key.startswith("RGAPI-good") else 403

    accounts: dict = {}

    async def account_by_riot_id(self, game_name, tag_line, platform):
        return self.accounts.get(f"{game_name}#{tag_line}")


class FakeMessage:
    def __init__(self, embed, mid):
        self.embeds = [embed]
        self.id = mid

    async def edit(self, embed):
        self.embeds = [embed]


class FakeChannel:
    id = 555

    def __init__(self):
        self.sent = []

    async def send(self, embed, view=None):
        m = FakeMessage(embed, len(self.sent) + 1)
        m.view = view
        self.sent.append(m)
        return m

    async def fetch_message(self, mid):
        return self.sent[mid - 1]


class FakeClient:
    def __init__(self, channel):
        self.channel = channel

    def get_channel(self, cid):
        return self.channel if cid == self.channel.id else None


# ---------------------------------------------------------------- rangs / LP
def test_absolute_lp_and_delta():
    assert absolute_lp("IRON", "IV", 0) == 0
    assert absolute_lp("PLATINUM", "IV", 4) == 1604
    assert absolute_lp("MASTER", "I", 50) == 2850
    # promotion Plat I 90 -> Émeraude IV 10 = +20
    before = {"tier": "PLATINUM", "rank": "I", "leaguePoints": 90}
    after = {"tier": "EMERALD", "rank": "IV", "leaguePoints": 10}
    assert lp_delta(before, after) == 20
    # démotion Or IV 0 -> Argent I 75 = -25
    assert lp_delta({"tier": "GOLD", "rank": "IV", "leaguePoints": 0},
                    {"tier": "SILVER", "rank": "I", "leaguePoints": 75}) == -25
    assert average_rank([absolute_lp("GOLD", "II", 50)]) == "Or II"


def test_emoji_names_valid():
    for api in ["TFT16_Lulu", "TFT_Item_GuinsoosRageblade", "TFT16_Augment_SomethingVeryVeryLongNameHere_Plus"]:
        n = emoji_name("i", api)
        assert 2 <= len(n) <= 32 and n.replace("_", "").isalnum()


def test_images():
    png = hexagon_png((200, 100, 50))
    assert png[:4] == b"\x89PNG"
    assert to_emoji_png(png)[:4] == b"\x89PNG"


# ---------------------------------------------------------------- embed
def test_result_embed():
    before = {"tier": "PLATINUM", "rank": "IV", "leaguePoints": 4}
    after = {"tier": "PLATINUM", "rank": "IV", "leaguePoints": 14}
    emb = asyncio.run(embeds.result_embed(
        make_match(), PUUID, "euw1", FakeData(), FakeEmojis(),
        before=before, after=after, delta=10, display_name="Moi#EUW"))
    d = emb.description
    print("\n" + emb.title + "\n" + d + "\n" + emb.footer.text)
    assert emb.title == "Moi#EUW — 4e place"
    assert emb.color.value == embeds.GREEN
    assert "Platine IV (4 LP) → <:rank_platinum:1> Platine IV (14 LP) (**+10 LP**)" in d
    assert "Kobuko & Yuumi ⭐⭐" in d and "⭐⭐⭐" in d
    assert d.index("Yordle") < d.index("Star Forger") < d.index("Defender")
    assert "Inactive" not in d and "trait_unique" in d and "trait_prismatic" in d
    assert emb.footer.text == "EUW | Ranked TFT | EUW1_42"
    assert emb.thumbnail.url == "https://x/companion.png"


# ---------------------------------------------------------------- cycle complet
def test_full_cycle(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_player(PUUID, "Moi", "EUW", "euw1")
    db.track(1, PUUID, 0)
    db.set_channel(1, 555)
    riot, channel = FakeRiot(), FakeChannel()
    poller = Poller(FakeClient(channel), db, riot, FakeData(), FakeEmojis(), history_every=3)

    # 1) il lance une ranked -> message "en cours"
    riot.live = {"gameId": 42, "platformId": "EUW1", "gameQueueConfigId": 1100,
                 "gameStartTime": 1764670000000}
    asyncio.run(poller.tick())
    assert len(channel.sent) == 1 and "en cours" in channel.sent[0].embeds[0].title
    assert db.get_player(PUUID)["lp"] == 4

    # 2) game finie mais Riot n'a pas encore le match -> rien de posté, message live marqué terminé
    riot.live = None
    asyncio.run(poller.tick())
    assert len(channel.sent) == 1
    assert "terminée" in channel.sent[0].embeds[0].title
    assert db.pending_for(PUUID)

    # 3) match dispo mais LP pas encore à jour -> on attend
    riot.match_obj = make_match()
    asyncio.run(poller.tick())
    assert len(channel.sent) == 1

    # 4) LP à jour (+10, 1 game de plus) -> carte de résultat
    riot.entry.update(leaguePoints=14, wins=11)
    asyncio.run(poller.tick())
    assert len(channel.sent) == 2
    result = channel.sent[1].embeds[0]
    assert "(**+10 LP**)" in result.description
    assert db.get_result("EUW1_42", PUUID)["lp_delta"] == 10
    assert channel.sent[1].view.children[0].item.custom_id == "lobby:EUW1_42"      # bouton « Voir le lobby »
    assert not db.pending_for(PUUID) and db.get_player(PUUID)["last_match_id"] == "EUW1_42"

    # 5) tours suivants : rien de nouveau, pas de doublon (même via l'historique)
    riot.ids = ["EUW1_42"]
    for _ in range(4):
        asyncio.run(poller.tick())
    assert len(channel.sent) == 2


def test_missed_by_spectator_uses_history(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_player(PUUID, "Moi", "EUW", "euw1")
    db.track(1, PUUID, 0)
    db.set_channel(1, 555)
    db.save_rank(PUUID, {"tier": "PLATINUM", "rank": "IV", "leaguePoints": 0, "wins": 5, "losses": 5})
    db.set_last_match(PUUID, "EUW1_1")
    riot, channel = FakeRiot(), FakeChannel()
    riot.ids = ["EUW1_99"]
    riot.match_obj = make_match("EUW1_99", placement=5)
    riot.entry = {"tier": "GOLD", "rank": "I", "leaguePoints": 90, "wins": 5, "losses": 6}
    poller = Poller(FakeClient(channel), db, riot, FakeData(), FakeEmojis(), history_every=1)
    asyncio.run(poller.tick())
    assert len(channel.sent) == 1
    emb = channel.sent[0].embeds[0]
    assert emb.color.value == embeds.RED and "(**-10 LP**)" in emb.description
    assert "Or I (90 LP)" in emb.description


def test_live_and_leaderboard_embeds(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    for i, (tier, rank, lp) in enumerate([("GOLD", "III", 97), ("DIAMOND", "IV", 0), (None, None, None)]):
        db.upsert_player(f"p{i}", f"Joueur{i}", "EUW", "euw1")
        db.track(1, f"p{i}", 0)
        db.save_rank(f"p{i}", {"tier": tier, "rank": rank, "leaguePoints": lp, "wins": 3, "losses": 2}
                     if tier else None)
    rows = db.guild_players(1)
    lb = asyncio.run(embeds.leaderboard_embed(rows, FakeEmojis()))
    print("\n" + lb.description + "\n" + lb.footer.text)
    assert lb.description.index("Joueur1") < lb.description.index("Joueur0") < lb.description.index("Joueur2")
    assert "Rang moyen" in lb.footer.text
    live = asyncio.run(embeds.live_embed(rows[:2], {"gameId": 1, "platformId": "EUW1", "gameStartTime": 1764670000000},
                                         FakeEmojis(), "euw1"))
    assert "2 joueurs" in live.title and "<t:1764670000:R>" in live.fields[0].value
    done = embeds.mark_live_finished(live)
    assert done.title == "🏁 2 joueurs dans la même ranked !"
    assert "⚪ Non classé" in lb.description


def test_spectator_403_falls_back_to_history(tmp_path):
    from tracker.riot import RiotError

    class Riot403(FakeRiot):
        spectator_calls = 0

        async def active_game(self, puuid, platform):
            Riot403.spectator_calls += 1
            raise RiotError(403, "/lol/spectator/tft/v5/...")

    db = Database(str(tmp_path / "t.db"))
    for i in range(3):
        db.upsert_player(f"{PUUID}{i}" if i else PUUID, f"J{i}", "EUW", "euw1")
        db.track(1, f"{PUUID}{i}" if i else PUUID, 0)
    db.set_channel(1, 555)
    db.save_rank(PUUID, {"tier": "PLATINUM", "rank": "IV", "leaguePoints": 4, "wins": 10, "losses": 10})
    db.set_last_match(PUUID, "EUW1_1")
    riot, channel = Riot403(), FakeChannel()
    riot.entry["leaguePoints"], riot.entry["wins"] = 14, 11
    poller = Poller(FakeClient(channel), db, riot, FakeData(), FakeEmojis(), history_every=3)

    asyncio.run(poller.tick())                 # cycle 1 : 403 -> désactivé, mais historique vérifié
    assert Riot403.spectator_calls == 1        # un seul appel refusé, pas un par joueur
    assert not poller.spectator_enabled
    riot.ids = ["EUW1_42"]
    riot.match_obj = make_match()
    asyncio.run(poller.tick())                 # cycle 2 : l'historique trouve la game
    assert Riot403.spectator_calls == 1
    results = [m for m in channel.sent if "place" in (m.embeds[0].title or "")]
    assert len(results) == 1 and "(**+10 LP**)" in results[0].embeds[0].description


def test_riot_active_game_uses_tft_spectator_only():
    """Plus de repli sur le spectator de LoL : seul spectator-tft-v5 est appelé, un 403 remonte tel quel."""
    import pytest
    from tracker.riot import RiotClient, RiotError

    class R(RiotClient):
        def __init__(self, refuse):
            super().__init__("k", None)
            self.paths, self.refuse = [], refuse

        async def _get(self, host, path, params=None, *, allow_404=True):
            self.paths.append(path)
            if self.refuse:
                raise RiotError(403, path)
            return {"gameId": 7, "gameQueueConfigId": 1100, "platformId": "EUW1"}

    r = R(refuse=False)
    assert asyncio.run(r.active_game("p", "euw1"))["gameId"] == 7
    assert r.paths == ["/lol/spectator/tft/v5/active-games/by-puuid/p"]
    r = R(refuse=True)
    with pytest.raises(RiotError):
        asyncio.run(r.active_game("p", "euw1"))
    assert r.paths == ["/lol/spectator/tft/v5/active-games/by-puuid/p"]

def test_fallback_names_unreal_engine_sets():
    cases = {
        "DA_Galio19": "Galio", "DA_TwistedFate19_UniqueTrait": "Twisted Fate", "DA_Mosher19_Emblem": "Emblème Slayer",
        "DA_RnB19": "R&B", "DA_KSante19": "K'Santé", "DA_18_Elderwood": "Elderwood",
        "TFT16_KobukoYuumi": "Kobuko Yuumi", "TFT_Item_InfinityEdge": "Infinity Edge",
        "DA_Kaisa19": "Kai'Sa", "DA_19_Ahri": "Ahri", "DA_Seraphine19_RisingStarTrait": "Seraphine",
        "DA_Component_RecurveBow": "Recurve Bow", "DA_Akali_TrueDamage19": "Akali True Damage",
    }
    for api, expected in cases.items():
        assert fallback_name(api) == expected, api


def test_square_icon_prefers_square_files():
    from tracker.assets import square_icon
    set18 = {"icon": "{f3b734c3102f71ed}",
             "squareIcon": "assets/characters/tft18_gromp/skins/base/images/t_18_gromp_teamplannersplash.tex",
             "tileIcon": "assets/characters/tft18_gromp/tft18_gromp_square.tex"}
    assert square_icon(set18).endswith("tft18_gromp_square.tex")
    assert square_icon({"icon": "{abc}"}) is None


def test_items_fall_back_one_by_one_and_damage_hidden():
    class PartialEmojis(FakeEmojis):
        async def from_url(self, prefix, api, url):
            return "" if "Emblem" in api else await super().from_url(prefix, api, url)

    m = make_match()
    me = m["info"]["participants"][0]
    me["units"][1]["itemNames"] = ["TFT_Item_BlueBuff", "DA_Mosher19_Emblem"]
    me["total_damage_to_players"] = 0
    emb = asyncio.run(embeds.result_embed(m, PUUID, "euw1", FakeData(), PartialEmojis(),
                                          before=None, after=None, delta=None))
    assert "<:i_BlueBuff:1> (Emblème Slayer)" in emb.description
    assert "dégâts" not in emb.description


def test_parse_result_card():
    emb = discord.Embed(title="az az#AZY — 3e place")
    emb.set_footer(text="EUW | Ranked TFT | EUW1_8063150009")
    assert embeds.parse_result_card(emb) == ("EUW1_8063150009", "az az#AZY")
    live = discord.Embed(title="🎮 Ranked TFT en cours")
    live.set_footer(text="EUW | Ranked TFT | EUW1_1")
    assert embeds.parse_result_card(live) is None


def test_db_migration_and_stored_ranks(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)   # base créée par la 1re version, sans les colonnes de rang
    old.execute("CREATE TABLE results (match_id TEXT, puuid TEXT, placement INTEGER, lp_delta INTEGER, "
                "played_at REAL, PRIMARY KEY (match_id, puuid))")
    old.execute("INSERT INTO results VALUES ('EUW1_1', 'p', 3, NULL, 0)")
    old.commit()
    old.close()
    db = Database(path)
    assert db.get_result("EUW1_1", "p")["rank_after"] is None          # ancienne ligne : inconnu
    db.add_result("EUW1_2", "p", 2, 15, 0, {"tier": "GOLD"}, None, "note")
    r = db.get_result("EUW1_2", "p")
    assert r["rank_before"] == '{"tier": "GOLD"}' and r["rank_after"] == "null" and r["rank_note"] == "note"


# ---------------------------------------------------------------- clé Riot
class AlertChannel(FakeChannel):
    async def send(self, content=None, embed=None, allowed_mentions=None):
        self.sent.append(content)


def make_keywatch(tmp_path, key="RGAPI-old"):
    from tracker.keywatch import KeyWatch
    env = tmp_path / ".env"
    env.write_text(f"DISCORD_TOKEN=x\nRIOT_API_KEY={key}\n")
    db = Database(str(tmp_path / "t.db"))
    db.set_channel(1187178196219723907, 555)
    riot, channel = FakeRiot(), AlertChannel()
    riot.api_key = key
    kw = KeyWatch(db, riot, str(env))
    return kw, riot, channel, env


def test_no_key_expiry_alerts_anymore(tmp_path):
    """Clé personnelle : plus aucune alerte, même 21 h après ou quand Riot refuse la clé."""
    import os
    kw, riot, channel, env = make_keywatch(tmp_path)
    t0 = os.path.getmtime(env)
    for h in (1, 21.5, 24.5, 26):
        asyncio.run(kw.check(now=t0 + h * 3600))
    riot.key_invalid = True
    asyncio.run(kw.check(now=t0 + 30 * 3600))
    assert channel.sent == []


def test_riot_403_marks_key_invalid_except_spectator():
    from tracker.riot import RiotClient, RiotError

    class Resp:
        def __init__(self, status):
            self.status, self.headers = status, {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def text(self):
            return "Forbidden"

    class Session:
        def get(self, url, **kw):
            return Resp(403)

    r = RiotClient("k", Session())
    try:
        asyncio.run(r._get("euw1", "/lol/spectator/tft/v5/active-games/by-puuid/p"))
    except RiotError:
        pass
    assert r.key_invalid is False                          # refus du spectator = politique, pas expiration
    try:
        asyncio.run(r._get("euw1", "/tft/league/v1/by-puuid/p"))
    except RiotError:
        pass
    assert r.key_invalid is True


# ---------------------------------------------------------------- icônes explore.communitydragon.org
FOLDERS_19 = ["ahri", "akali_kda", "akali_truedamage", "camille_", "chogath", "galio", "ksante", "leesin",
              "missfortune", "renataglasc", "seraphine", "twisted_fate", "vi", "viego"]


def test_explore_unit_folder_matching():
    from tracker.explore import match_folder
    cases = {"DA_19_Ahri": "ahri", "DA_AkaliKDA19": "akali_kda", "DA_Akali_TrueDamage19": "akali_truedamage",
             "DA_Camille19": "camille_", "DA_KSante19": "ksante", "DA_LeeSin19": "leesin", "DA_Vi19": "vi",
             "DA_Viego19": "viego", "DA_Seraphine19_Indie": "seraphine", "DA_TwistedFate19": "twisted_fate",
             "DA_MissFortune19": "missfortune", "DA_Gromp18_AP": None}
    for api, folder in cases.items():
        assert match_folder(api, FOLDERS_19) == folder, api


def test_explore_portrait_and_emblem_files():
    from tracker.explore import emblem_file, pick_portrait
    assert pick_portrait(["t_19_galio_mobile.png", "t_19_galio_teamplanner_portrait.png",
                          "t_19_galio_teamplanner_splash.png"]) == "t_19_galio_teamplanner_portrait.png"
    assert pick_portrait(["t_19_akalikda_unlock.png", "t_set19_akali_teamplanner_256x256.png"]) \
        == "t_set19_akali_teamplanner_256x256.png"
    files = ["t_bodyguard_emblem.png", "t_frontman19_emblem.png"]
    assert emblem_file("DA_Frontman19_Emblem", files) == "t_frontman19_emblem.png"
    assert emblem_file("DA_Bodyguard19_Emblem", files) == "t_bodyguard_emblem.png"
    assert emblem_file("DA_BlueBuff", files) is None


def test_explore_icons_resolve_with_cache():
    from tracker.explore import ExploreIcons
    root = "/json/tft/{}/tft/plugins/gamefeatures/set_19/content/"
    listings = {
        root.format("pbe") + "champions/": ["galio", "ahri"],
        root.format("pbe") + "champions/galio/ui/": ["t_19_galio_pc.png", "t_19_galio_teamplanner_portrait.png"],
        root.format("pbe") + "traits/_traiticons/iconitem/": ["t_frontman19_emblem.png"],
    }
    calls = []

    class Resp:
        def __init__(self, names):
            self.status = 200 if names is not None else 404
            self.names = names

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self, content_type=None):
            return [{"name": n} for n in self.names]

    class Session:
        def get(self, url, **kw):
            path = url.replace("https://explore.communitydragon.org", "")
            calls.append(path)
            return Resp(listings.get(path))

    ex = ExploreIcons(Session())
    url = asyncio.run(ex.unit_icon("DA_Galio19", 19))
    assert url == ("https://explore.communitydragon.org/tft/pbe/tft/plugins/gamefeatures/set_19/content/"
                   "champions/galio/ui/t_19_galio_teamplanner_portrait.png")
    n = len(calls)
    assert asyncio.run(ex.unit_icon("DA_Galio19", 19)) == url and len(calls) == n      # mis en cache
    assert asyncio.run(ex.emblem_icon("DA_Frontman19_Emblem", 19)).endswith("/iconitem/t_frontman19_emblem.png")
    assert asyncio.run(ex.unit_icon("DA_Inconnu19", 19)) is None


def test_healthcheck_heartbeat(tmp_path, monkeypatch):
    import time
    from tracker import healthcheck

    monkeypatch.setattr(healthcheck, "HEARTBEAT", tmp_path / "hb")
    monkeypatch.setenv("POLL_SECONDS", "60")
    assert not healthcheck.is_healthy()            # pas encore de battement
    healthcheck.beat()
    assert healthcheck.is_healthy()                # battement récent
    assert not healthcheck.is_healthy(now=time.time() + 181)  # trop vieux (> 3 min)


def test_setkey_rejects_bad_key_and_keeps_old(tmp_path):
    kw, riot, channel, env = make_keywatch(tmp_path)
    ok, msg = asyncio.run(kw.set_key("RGAPI-bad", now=1000.0))
    assert not ok and "HTTP 403" in msg
    assert riot.api_key == "RGAPI-old" and not kw.db.get_meta("key_override")


def test_setkey_switches_key(tmp_path):
    kw, riot, channel, env = make_keywatch(tmp_path)
    riot.key_invalid = True
    ok, msg = asyncio.run(kw.set_key("RGAPI-good-1", now=1000.0))
    assert ok and msg == "✅ Clé acceptée par Riot et utilisée dès maintenant."
    assert riot.api_key == "RGAPI-good-1" and riot.key_invalid is False
    assert kw.db.get_meta("key_override") == "RGAPI-good-1"
    asyncio.run(kw.check(now=2000.0))
    assert channel.sent == []


def test_setkey_survives_restart_until_env_changes(tmp_path):
    from tracker.keywatch import KeyWatch
    kw, riot, channel, env = make_keywatch(tmp_path)
    asyncio.run(kw.set_key("RGAPI-good-1", now=1000.0))
    asyncio.run(kw.set_key("RGAPI-good-2", now=2000.0))       # deux /setkey d'affilée

    riot2 = FakeRiot()                                        # redémarrage : RIOT_API_KEY inchangée
    riot2.api_key = "RGAPI-old"
    KeyWatch(kw.db, riot2, str(env))
    assert riot2.api_key == "RGAPI-good-2"

    riot3 = FakeRiot()                                        # redémarrage après mise à jour de RIOT_API_KEY
    riot3.api_key = "RGAPI-from-coolify"
    KeyWatch(kw.db, riot3, str(env))
    assert riot3.api_key == "RGAPI-from-coolify" and not kw.db.get_meta("key_override")


def test_env_reload_overrides_setkey(tmp_path):
    import os
    kw, riot, channel, env = make_keywatch(tmp_path)
    asyncio.run(kw.set_key("RGAPI-good-1", now=1000.0))
    env.write_text("DISCORD_TOKEN=x\nRIOT_API_KEY=RGAPI-local\n")
    os.utime(env, (5000, 5000))
    asyncio.run(kw.check(now=5010.0))
    assert riot.api_key == "RGAPI-local" and not kw.db.get_meta("key_override")


def test_setkey_command_only_on_alert_guild():
    import types
    import discord
    from discord import app_commands
    from tracker import commands
    client = discord.Client(intents=discord.Intents.none())
    bot = types.SimpleNamespace(tree=app_commands.CommandTree(client),
                                config=types.SimpleNamespace(key_alert_guild_id=111, key_alert_user_id=222))
    commands.register(bot)
    assert "setkey" not in [c.name for c in bot.tree.get_commands()]                      # pas global
    assert [c.name for c in bot.tree.get_commands(guild=discord.Object(id=111))] == ["setkey"]
    assert commands.re.fullmatch(commands.KEY_PATTERN, "RGAPI-1234abcd-12ab-34cd-56ef-1234567890ab")
    assert not commands.re.fullmatch(commands.KEY_PATTERN, "RGAPI-nope")


def test_setkey_command_refuses_others():
    import types
    import discord
    from discord import app_commands
    from tracker import commands

    calls = []

    class Resp:
        async def send_message(self, text, ephemeral=False):
            calls.append(("send", text, ephemeral))

        async def defer(self, ephemeral=False, thinking=False):
            calls.append(("defer", ephemeral))

    class Followup:
        async def send(self, text, ephemeral=False):
            calls.append(("followup", text, ephemeral))

    class KW:
        async def set_key(self, key):
            calls.append(("set_key", key))
            return True, "✅ ok"

    def inter(guild_id, user_id):
        return types.SimpleNamespace(guild_id=guild_id, user=types.SimpleNamespace(id=user_id),
                                     response=Resp(), followup=Followup())

    client = discord.Client(intents=discord.Intents.none())
    bot = types.SimpleNamespace(tree=app_commands.CommandTree(client), keywatch=KW(),
                                config=types.SimpleNamespace(key_alert_guild_id=111, key_alert_user_id=222))
    commands.register(bot)
    cmd = bot.tree.get_command("setkey", guild=discord.Object(id=111))
    key = "RGAPI-1234abcd-12ab-34cd-56ef-1234567890ab"

    asyncio.run(cmd.callback(inter(111, 999), key))           # autre personne
    asyncio.run(cmd.callback(inter(333, 222), key))           # bonne personne, autre serveur
    assert [c[0] for c in calls] == ["send", "send"] and all("⛔" in c[1] and c[2] for c in calls)

    calls.clear()
    asyncio.run(cmd.callback(inter(111, 222), key))           # toi, sur le serveur des alertes
    assert calls == [("defer", True), ("set_key", key), ("followup", "✅ ok", True)]


# ---------------------------------------------------------------- récap quotidien
def _paris(y, m, d, h=0, mi=0):
    import datetime as dt
    from zoneinfo import ZoneInfo
    return dt.datetime(y, m, d, h, mi, tzinfo=ZoneInfo("Europe/Paris")).timestamp()


def _recap_setup(tmp_path):
    from tracker.recap import DailyRecap
    db = Database(str(tmp_path / "t.db"))
    channel = FakeChannel()
    db.set_channel(1, channel.id)                 # serveur 1 : salon configuré
    db.set_channel(2, 777)                        # serveur 2 : personne n'y joue
    for puuid, name in (("p-a", "Alice"), ("p-b", "Bob"), ("p-c", "Chloe")):
        db.upsert_player(puuid, name, "EUW", "euw1")
        db.track(1, puuid, 0)
    db.track(2, "p-c", 0)
    db.save_rank("p-a", {"tier": "GOLD", "rank": "II", "leaguePoints": 40, "wins": 1, "losses": 1})
    recap = DailyRecap(FakeClient(channel), db, FakeEmojis(), "Europe/Paris")
    return db, channel, recap


def test_recap_day_bounds_handle_dst():
    import datetime as dt
    from tracker.recap import day_bounds, load_tz
    tz = load_tz("Europe/Paris")
    s, e = day_bounds(dt.date(2026, 3, 29), tz)   # passage à l'heure d'été : 23 h
    assert e - s == 23 * 3600
    s, e = day_bounds(dt.date(2026, 10, 25), tz)  # passage à l'heure d'hiver : 25 h
    assert e - s == 25 * 3600
    assert load_tz("Pas/Un_Fuseau").key == "Europe/Paris"


def test_recap_summarize_totals_and_order():
    from tracker.recap import summarize
    rows = [
        {"puuid": "a", "placement": 1, "lp_delta": 45, "game_name": "A"},
        {"puuid": "b", "placement": 8, "lp_delta": -30, "game_name": "B"},
        {"puuid": "a", "placement": 6, "lp_delta": -10, "game_name": "A"},
        {"puuid": "b", "placement": 4, "lp_delta": None, "game_name": "B"},
    ]
    s = summarize(rows)
    assert [x["player"]["game_name"] for x in s] == ["A", "B"]
    assert (s[0]["lp"], s[0]["games"], s[0]["avg"]) == (35, 2, 3.5)
    assert (s[1]["lp"], s[1]["games"], s[1]["unknown"]) == (-30, 2, 1)


def test_recap_posted_once_after_midnight_only_where_people_played(tmp_path):
    db, channel, recap = _recap_setup(tmp_path)
    asyncio.run(recap.check(now=_paris(2026, 12, 3, 18, 0)))       # 1er démarrage : rien
    assert channel.sent == [] and db.get_meta("recap_last_day") == "2026-12-02"

    db.add_result("M1", "p-a", 2, 38, _paris(2026, 12, 3, 20, 10))
    db.add_result("M2", "p-a", 7, -15, _paris(2026, 12, 3, 21, 0))
    db.add_result("M3", "p-b", 8, -42, _paris(2026, 12, 3, 23, 50))
    db.add_result("M0", "p-b", 1, 50, _paris(2026, 12, 2, 23, 59))  # la veille : ignorée
    db.add_result("M4", "p-a", 1, 60, _paris(2026, 12, 4, 0, 5))    # le lendemain : ignorée

    asyncio.run(recap.check(now=_paris(2026, 12, 3, 23, 59)))      # avant minuit : rien
    assert channel.sent == []
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 0, 0) + 30))   # minuit passé : récap
    assert len(channel.sent) == 1                                  # serveur 2 : personne n'a joué
    e = channel.sent[0].embeds[0]
    assert e.title == "📅 Récap du jeudi 3 décembre"
    alice, bob = e.description.split("\n🔴")
    assert "**Alice#EUW** : **+23 LP** (2 games · moy. 4,5)" in alice and "maintenant <:rank_gold:1> Or II (40 LP)" in alice
    assert "**Bob#EUW** : **-42 LP** (1 game · moy. 8,0)" in bob
    assert e.footer.text == "3 ranked jouée(s) · 2 joueur(s)"
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 0, 5)))        # pas de doublon
    assert len(channel.sent) == 1


def test_recap_skipped_when_nobody_played(tmp_path):
    db, channel, recap = _recap_setup(tmp_path)
    db.set_meta("recap_last_day", "2026-12-02")
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 0, 1)))
    assert channel.sent == [] and db.get_meta("recap_last_day") == "2026-12-03"


def test_recap_waits_for_pending_results_up_to_15_min(tmp_path):
    db, channel, recap = _recap_setup(tmp_path)
    db.set_meta("recap_last_day", "2026-12-02")
    db.add_result("M1", "p-a", 3, 12, _paris(2026, 12, 3, 22, 0))
    db.add_pending("M2", "p-b")                                    # game de 23 h 58 pas encore publiée
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 0, 1)))
    assert channel.sent == []
    db.add_result("M2", "p-b", 5, -8, _paris(2026, 12, 3, 23, 58))
    db.drop_pending("M2", "p-b")
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 0, 3)))
    assert len(channel.sent) == 1 and "Bob#EUW** : **-8 LP" in channel.sent[0].embeds[0].description

    db.add_result("M5", "p-a", 1, 40, _paris(2026, 12, 4, 23, 0))  # le lendemain, Riot traîne > 15 min
    db.add_pending("M6", "p-b")
    asyncio.run(recap.check(now=_paris(2026, 12, 5, 0, 10)))
    assert len(channel.sent) == 1
    asyncio.run(recap.check(now=_paris(2026, 12, 5, 0, 16)))
    assert len(channel.sent) == 2


def test_recap_after_downtime_only_last_day(tmp_path):
    db, channel, recap = _recap_setup(tmp_path)
    db.set_meta("recap_last_day", "2026-11-28")                   # bot éteint plusieurs jours
    db.add_result("M1", "p-a", 3, 12, _paris(2026, 11, 30, 22, 0))
    db.add_result("M2", "p-a", 2, 20, _paris(2026, 12, 3, 22, 0))
    asyncio.run(recap.check(now=_paris(2026, 12, 4, 9, 0)))
    assert len(channel.sent) == 1 and "3 décembre" in channel.sent[0].embeds[0].title


# ---------------------------------------------------------------- icônes d'objets et de synergies
def test_item_key_matches_set_variants():
    from tracker.assets import item_key
    k = item_key("TFT_Item_ZekesHerald")
    assert k == "zekesherald"
    assert item_key("TFT_Item_Artifact_ZekesHerald") == k
    assert item_key("TFT19_Item_ZekesHerald") == k
    assert item_key("DA_ZekesHerald19") == k
    assert item_key("DA_Mosher19_Emblem") == item_key("TFT19_Item_MosherEmblemItem") == "mosheremblem"
    assert item_key("TFT5_Item_InfinityEdgeRadiant") != item_key("TFT_Item_InfinityEdge")  # objets radieux distincts


def test_gamedata_item_falls_back_to_alias_with_icon():
    from tracker.assets import GameData
    data = {"items": [
        {"apiName": "TFT_Item_Artifact_ZekesHerald", "name": "Héraut de Zeke", "icon": "ASSETS/Items/Zeke.tex"},
        {"apiName": "TFT19_Item_ZekesHerald", "name": "Héraut de Zeke", "icon": "{0123abcd}"},   # icône inconnue
    ], "setData": []}
    g = GameData(None, "/tmp", "fr_fr")
    units, items, traits, aliases = {}, {}, {}, {}
    GameData._ingest(data, "https://cd", units, items, traits, aliases)
    g.items, g.item_aliases = items, aliases
    for api in ("TFT19_Item_ZekesHerald", "DA_ZekesHerald19"):         # variante sans icône, puis inconnue
        e = g.item(api)
        assert e["name"] == "Héraut de Zeke" and e["icon"] == "https://cd/game/assets/items/zeke.png"
    assert g.item("DA_Inconnu19")["icon"] is None                      # rien d'approchant : nom de secours


def test_explore_emblem_and_trait_files():
    from tracker.explore import emblem_file, trait_file, trait_key
    files = ["t_frontman_emblem.png", "t_19_vanguard_emblem.png", "t_frontman19.png", "trait_icon_19_vanguard.png",
             "t_twistedfate_trait.png", "iconitem"]
    assert emblem_file("DA_Frontman19_Emblem", files) == "t_frontman_emblem.png"
    assert emblem_file("DA_Vanguard19_Emblem", files) == "t_19_vanguard_emblem.png"
    assert emblem_file("TFT19_Item_FrontmanEmblemItem", files) == "t_frontman_emblem.png"
    assert trait_key("DA_TwistedFate19_UniqueTrait") == "twistedfate"
    assert trait_file("DA_Frontman19", files) == "t_frontman19.png"
    assert trait_file("DA_Vanguard19", files) == "trait_icon_19_vanguard.png"
    assert trait_file("DA_TwistedFate19_UniqueTrait", files) == "t_twistedfate_trait.png"
    assert trait_file("DA_Absent19", files) is None


def test_trait_emoji_png_draws_logo_on_hexagon():
    import io
    from PIL import Image, ImageDraw
    from tracker.assets import TRAIT_COLORS, trait_emoji_png
    logo = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(logo).ellipse((8, 8, 56, 56), fill=(255, 255, 255, 255))   # logo blanc, comme CommunityDragon
    raw = io.BytesIO()
    logo.save(raw, format="PNG")
    out = Image.open(io.BytesIO(trait_emoji_png(raw.getvalue(), TRAIT_COLORS["gold"]))).convert("RGBA")
    assert out.size == (96, 96)
    assert out.getpixel((48, 48))[:3] == (28, 24, 20)                # centre : logo sombre
    assert out.getpixel((48, 20))[:3] == TRAIT_COLORS["gold"]       # entre logo et bord : hexagone doré
    assert out.getpixel((48, 9))[:3] == tuple(int(v * 0.55) for v in TRAIT_COLORS["gold"])  # liseré
    assert out.getpixel((1, 1))[3] == 0                             # coins transparents


def test_trait_line_uses_logo_when_known():
    from tracker import embeds

    class Data(FakeData):
        def trait(self, api):
            return {"name": fallback_name(api), "icon": "https://x/t.png" if api == "DA_Frontman19" else None}

    traits = [{"name": "DA_Frontman19", "style": 3, "num_units": 4, "tier_total": 3},
              {"name": "DA_Absent19", "style": 1, "num_units": 2, "tier_total": 3},
              {"name": "DA_Off19", "style": 0, "num_units": 1, "tier_total": 3}]
    line = asyncio.run(embeds.trait_line(traits, Data(), FakeEmojis()))
    assert line == "<:tg_DA_Frontman19:1> Frontman (4), <:trait_bronze:1> Absent (2)"


def test_explore_real_set19_layout():
    """Noms relevés sur explore.communitydragon.org (PBE, set 19, décembre 2026)."""
    from tracker.explore import item_folder, trait_file
    iconmask = ["t_traiticon_19_pentakill.png", "t_traiticon_19_trickshot.png", "t_traiticon_19_swiftstriker.png",
                "t_traiticon_19_juggernaut.png", "t_traiticon_19_virtuoso.png", "t_traiticon_19_rnb.png",
                "t_traiticon_19_kda.png", "t_traiticon_19_truedamage.png"]
    root = ["iconitem", "iconmask", "t_arcanist19.png"]
    assert trait_file("DA_Pentakill19", iconmask) == "t_traiticon_19_pentakill.png"
    assert trait_file("TFT19_Trickshot", iconmask) == "t_traiticon_19_trickshot.png"
    assert trait_file("DA_Virtuosos19", iconmask) == "t_traiticon_19_virtuoso.png"
    assert trait_file("DA_RnB19", iconmask) == "t_traiticon_19_rnb.png"
    assert trait_file("DA_Arcanist19", root) == "t_arcanist19.png"
    assert trait_file("DA_Arcanist19", iconmask) is None
    assert trait_file("DA_DemonVision19", iconmask + root) is None          # pas de logo publié : hexagone
    items = ["artifact_mittens", "artifact_lichbane", "artifact_talismanofascension", "component_spatula",
             "component_fryingpan", "infinityedge", "ionicspark", "spearofshojin"]
    assert item_folder("TFT_Item_Artifact_Mittens", items) == "artifact_mittens"
    assert item_folder("TFT_Item_Artifact_TalismanOfAscension", items) == "artifact_talismanofascension"
    assert item_folder("TFT_Item_Spatula", items) == "component_spatula"
    assert item_folder("TFT_Item_FryingPan", items) == "component_fryingpan"
    assert item_folder("TFT_Item_SpearOfShojin", items) == "spearofshojin"
    assert item_folder("TFT_Item_ZekesHerald", items) is None


def test_explore_icons_resolve_urls(monkeypatch):
    from tracker import explore
    listings = {
        "tft/plugins/gamefeatures/set_19/content/traits/_traiticons/": ["iconitem", "iconmask", "t_arcanist19.png"],
        "tft/plugins/gamefeatures/set_19/content/traits/_traiticons/iconmask/": ["t_traiticon_19_pentakill.png"],
        explore.ITEM_ROOT: ["artifact_mittens", "infinityedge"],
        explore.ITEM_ROOT + "artifact_mittens/": ["t_artifact_mittens.png"],
    }

    async def fake_list(self, channel, path):
        return listings.get(path, []) if channel == "pbe" else []      # set 19 : seulement sur le PBE

    async def no_raw(self, channel, path):
        return []

    monkeypatch.setattr(explore.ExploreIcons, "_list", fake_list)
    monkeypatch.setattr(explore.ExploreIcons, "_raw_list", no_raw)
    ex = explore.ExploreIcons(None)
    base = "https://explore.communitydragon.org/tft/pbe/"
    assert asyncio.run(ex.trait_icon("DA_Pentakill19", 19)) == \
        base + "tft/plugins/gamefeatures/set_19/content/traits/_traiticons/iconmask/t_traiticon_19_pentakill.png"
    assert asyncio.run(ex.trait_icon("DA_Arcanist19", 19)).endswith("_traiticons/t_arcanist19.png")
    assert asyncio.run(ex.item_icon("TFT_Item_Artifact_Mittens")) == \
        base + explore.ITEM_ROOT + "artifact_mittens/t_artifact_mittens.png"
    assert asyncio.run(ex.trait_icon("DA_DemonVision19", 19)) is None


def test_set19_mosher_is_slayer():
    """Ingame, la synergie interne « Mosher » s'appelle Slayer (logo, emblème et nom)."""
    from tracker.assets import fallback_name
    from tracker.explore import emblem_file, trait_file
    assert fallback_name("DA_Mosher19") == "Slayer"
    assert fallback_name("DA_Mosher19_Emblem") == "Emblème Slayer"
    iconmask = ["t_traiticon_19_slayer.png", "t_traiticon_19_superstar.png"]
    assert trait_file("DA_Mosher19", iconmask) == "t_traiticon_19_slayer.png"
    iconitem = ["t_slayer19_emblem.png", "t_pentakill_emblem.png", "t_superstar_emblem.png"]
    assert emblem_file("DA_Mosher19_Emblem", iconitem) == "t_slayer19_emblem.png"


def test_set19_demonvision_is_rock():
    """Demon Vision s'affiche Rock en jeu : logo « rock », mais emblème encore nommé « demonvision »."""
    from tracker.assets import fallback_name
    from tracker.explore import emblem_file, trait_file
    assert fallback_name("DA_DemonVision19") == "Rock"
    assert fallback_name("DA_DemonVision19_Emblem") == "Emblème Rock"
    assert trait_file("DA_DemonVision19", ["t_traiticon_19_rnb.png", "t_traiticon_19_rock.png"]) == "t_traiticon_19_rock.png"
    iconitem = ["t_demonvision19_emblem.png", "t_slayer19_emblem.png"]
    assert emblem_file("DA_DemonVision19_Emblem", iconitem) == "t_demonvision19_emblem.png"
    assert emblem_file("DA_Mosher19_Emblem", iconitem) == "t_slayer19_emblem.png"


def test_set19_glitterbomb_is_hyperpop():
    from tracker.assets import fallback_name
    from tracker.explore import emblem_file, trait_file
    assert fallback_name("DA_Glitterbomb19") == "Hyperpop"
    assert trait_file("DA_Glitterbomb19", ["t_traiticon_19_hyperpop.png", "t_traiticon_19_hypeman.png"]) \
        == "t_traiticon_19_hyperpop.png"
    assert emblem_file("DA_Glitterbomb19_Emblem", ["t_hyperpop19_emblem.png"]) == "t_hyperpop19_emblem.png"


def test_set19_virtuosos_classical_and_oceansong_beach_pop():
    from tracker.assets import fallback_name
    from tracker.explore import emblem_file, trait_file
    assert fallback_name("DA_Virtuosos19") == "Classical"
    assert trait_file("DA_Virtuosos19", ["t_traiticon_19_virtuoso.png"]) == "t_traiticon_19_virtuoso.png"
    assert fallback_name("DA_Oceansong19") == "Beach Pop"
    assert fallback_name("DA_Oceansong19_Emblem") == "Emblème Beach Pop"
    assert emblem_file("DA_Oceansong19_Emblem", ["t_oceansong19_emblem.png"]) == "t_oceansong19_emblem.png"
    assert trait_file("DA_Oceansong19", ["t_traiticon_19_rock.png", "t_traiticon_19_indie.png"]) is None


def test_trait_names_in_english_like_in_game():
    from tracker.assets import trait_name
    cases = {
        "DA_Mosher19": "Slayer", "DA_DemonVision19": "Rock", "DA_Glitterbomb19": "Hyperpop",
        "DA_Virtuosos19": "Classical", "DA_Oceansong19": "Beach Pop", "DA_Heavenscale19": "Gu Feng",
        "DA_KDA19": "K/DA", "DA_RnB19": "R&B", "DA_TrueDamage19": "True Damage", "DA_IonicSpark19": "Ionic Spark",
        "DA_IllBeats19": "Illbeats", "DA_HypeMan19": "Hype Man", "DA_SwiftStriker19": "Swiftstriker",
        "DA_Frontman19": "Frontman", "DA_19_Arcanist": "Arcanist", "DA_OneMonsterBand19": "One Monster Band",
        "DA_TwistedFate19_UniqueTrait": "Tango", "DA_Seraphine19_RisingStarTrait": "Rising Star",
        "DA_Seraphine19_SuperstarTrait": "Superstar", "DA_Seraphine19_IndieTrait": "Indie",
        "DA_Teemo19_UniqueTrait": "Hype Man", "DA_Garen19_UniqueTrait": "Synthwave",
        "DA_MissFortune19_UniqueTrait": "8-Bit", "TFT16_Bastion": "Bastion",
    }
    for api, expected in cases.items():
        assert trait_name(api) == expected, api


def test_gamedata_trait_uses_english_name_even_with_french_data():
    from tracker.assets import GameData
    data = GameData(None, "/tmp", "fr_fr")
    data.traits = {"TFT16_Bastion": {"name": "Rempart", "icon": "https://x/b.png"}}
    data.trait_names_en = {"TFT16_Bastion": "Bastion"}
    assert data.trait("TFT16_Bastion") == {"name": "Bastion", "icon": "https://x/b.png"}
    assert data.trait("DA_Mosher19") == {"name": "Slayer", "icon": None}


def test_unique_trait_logo_found_by_in_game_name():
    from tracker.explore import trait_file
    files = ["t_traiticon_19_hypeman.png", "t_traiticon_19_hyperpop.png", "t_traiticon_19_superstar.png",
             "t_traiticon_19_synchmancer.png", "t_traiticon_19_indie.png"]
    assert trait_file("DA_Teemo19_UniqueTrait", files) is None
    assert trait_file("DA_Teemo19_UniqueTrait", files, "Hype Man") == "t_traiticon_19_hypeman.png"
    assert trait_file("DA_Seraphine19_SuperstarTrait", files, "Superstar") == "t_traiticon_19_superstar.png"
    assert trait_file("DA_Garen19_UniqueTrait", files, "Synthwave") == "t_traiticon_19_synchmancer.png"
    assert trait_file("DA_TwistedFate19_UniqueTrait", files, "Tango") is None


def test_augment_item_icon_from_raw_item_icons(monkeypatch):
    """Randuin's Omen (objet d'augment) : icône dans item_icons/standard/ de raw.communitydragon.org."""
    from tracker import explore
    files = ["randuinsomen_xl.png", "zekes_herald.png", "warmogs_xl.png"]
    assert explore.raw_item_file("TFT_Item_RanduinsOmen", files) == "randuinsomen_xl.png"
    assert explore.raw_item_file("DA_RanduinsOmen19", files) == "randuinsomen_xl.png"
    assert explore.raw_item_file("TFT19_Item_ZekesHerald", files) == "zekes_herald.png"
    assert explore.raw_item_file("TFT_Item_Inconnu", files) is None

    async def fake_list(self, channel, path):
        return ["infinityedge"] if path == explore.ITEM_ROOT else []

    async def fake_raw(self, channel, path):
        return files if channel == "latest" and path == explore.RAW_ITEM_DIR else []

    monkeypatch.setattr(explore.ExploreIcons, "_list", fake_list)
    monkeypatch.setattr(explore.ExploreIcons, "_raw_list", fake_raw)
    ex = explore.ExploreIcons(None)
    assert asyncio.run(ex.item_icon("TFT_Item_RanduinsOmen")) == \
        "https://raw.communitydragon.org/latest/game/assets/maps/particles/tft/item_icons/standard/randuinsomen_xl.png"


def test_raw_listing_parses_html(monkeypatch):
    from tracker import explore
    html = ('<a href="../">../</a><a href="randuinsomen_xl.png">randuinsomen_xl.png</a>'
            '<a href="https://raw.communitydragon.org/latest/x/zekes_herald.png">zekes_herald.png</a>')

    class Resp:
        status = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def text(self): return html

    class Session:
        def get(self, url, **kw): return Resp()

    ex = explore.ExploreIcons(Session())
    assert asyncio.run(ex._raw_list("latest", explore.RAW_ITEM_DIR)) == ["randuinsomen_xl.png", "zekes_herald.png"]


# --- Bouton « Voir le lobby » ---------------------------------------------------------------------------

def _lobby_match(n_units=8):
    parts = []
    for place in range(1, 9):
        units = [{"character_id": f"DA_Unit{k}19", "tier": 1 + (k % 3), "rarity": [0, 1, 2, 4, 6][k % 5],
                  "itemNames": ["TFT_Item_InfinityEdge"] * (3 if k == 0 else 0)} for k in range(n_units)]
        parts.append({"puuid": f"p{place}", "placement": place, "level": 8, "riotIdGameName": f"Joueur Très Long Nom {place}",
                      "riotIdTagline": "EUW", "units": units,
                      "traits": [{"name": "DA_Mosher19", "style": 2, "num_units": 4, "tier_total": 3}]})
    parts.reverse()
    return {"metadata": {"match_id": "EUW1_8065239922"},
            "info": {"participants": parts, "game_length": 2069, "tft_set_number": 19}}


class _LobbyData:
    def unit(self, api):
        return {"name": api, "icon": f"https://x/{api}.png"}

    def item(self, api):
        return {"name": api, "icon": "https://x/item.png"}

    def trait(self, api):
        return {"name": fallback_name(api), "icon": None}


def test_lobby_image_has_all_players_sorted_and_tracked_highlight():
    import io as _io
    from PIL import Image
    from tracker import lobby
    unit_img = Image.new("RGBA", (64, 80), (10, 200, 10, 255))
    item_img = Image.new("RGBA", (40, 40), (200, 10, 10, 255))
    images = {f"https://x/DA_Unit{k}19.png": unit_img for k in range(8)} | {"https://x/item.png": item_img}
    png = lobby.render_lobby(_lobby_match(), _LobbyData(), images, tracked={"p3"})
    img = Image.open(_io.BytesIO(png)).convert("RGB")
    assert img.size == (lobby.PAD * 2 + lobby.LEFT_W + lobby.CELL_W * 8,
                        lobby.PAD * 2 + lobby.HEADER_H + 8 * (lobby.ROW_H + lobby.ROW_GAP))
    row_y = lambda place: lobby.PAD + lobby.HEADER_H + (place - 1) * (lobby.ROW_H + lobby.ROW_GAP)
    # 1re ligne : pastille dorée ; 3e ligne : joueur suivi surligné ; 8e : pastille rouge
    assert img.getpixel((lobby.PAD + 30, row_y(1) + lobby.ROW_H // 2 - 12)) == lobby.PLACE_COLORS[1]
    assert img.getpixel((lobby.PAD + 1, row_y(3) + lobby.ROW_H // 2)) == lobby.ACCENT
    assert img.getpixel((lobby.PAD + 30, row_y(8) + lobby.ROW_H // 2 - 12)) == lobby.BOTTOM4
    # Portrait (vert) et objet (rouge) du premier champion de la 1re ligne
    ux = lobby.PAD + lobby.LEFT_W + (lobby.CELL_W - lobby.PORTRAIT) // 2
    assert img.getpixel((ux + 28, row_y(1) + 22 + 28)) == (10, 200, 10)
    assert img.getpixel((ux + 28, row_y(1) + 22 + lobby.PORTRAIT + 4 + 9)) == (200, 10, 10)


def test_lobby_image_without_icons_still_renders():
    from tracker import lobby
    assert lobby.render_lobby(_lobby_match(n_units=0), _LobbyData(), {})[:8] == b"\x89PNG\r\n\x1a\n"


def test_lobby_helpers():
    from tracker import lobby
    assert lobby.match_platform("EUW1_8065239922") == "euw1"
    assert lobby.match_platform("XX9_1") is None
    assert lobby.lobby_view("pas un id") is None
    view = lobby.lobby_view("EUW1_8065239922")
    button = view.children[0].item
    assert button.custom_id == "lobby:EUW1_8065239922" and button.label == "Voir le lobby" and str(button.emoji) == "👀"
    m = lobby.LobbyButton.__discord_ui_compiled_template__.fullmatch("lobby:EUW1_8065239922")
    assert m and m["mid"] == "EUW1_8065239922"
    assert asyncio.run(lobby.LobbyButton.from_custom_id(None, None, m)).match_id == "EUW1_8065239922"
    units = [{"rarity": 6, "tier": 1}, {"rarity": 0, "tier": 2}, {"rarity": 0, "tier": 1}]
    assert [(u["rarity"], u["tier"]) for u in lobby.sorted_units(units)] == [(0, 1), (0, 2), (6, 1)]
    assert lobby.lobby_urls(_lobby_match(2), _LobbyData()) == \
        ["https://x/DA_Unit019.png", "https://x/item.png", "https://x/DA_Unit119.png"]


def test_lobby_renderer_downloads_once_and_caches(tmp_path):
    import io as _io
    from PIL import Image
    from tracker import lobby
    buf = _io.BytesIO()
    Image.new("RGBA", (20, 20), (1, 2, 3, 255)).save(buf, format="PNG")
    calls = []

    class Resp:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def raise_for_status(self): pass
        async def read(self): return buf.getvalue()

    class Session:
        def get(self, url, **kw):
            calls.append(url)
            return Resp()

    r = lobby.LobbyRenderer(Session(), _LobbyData())
    match = _lobby_match(2)
    png = asyncio.run(r.render(match, set()))
    assert png[:4] == b"\x89PNG" and len(calls) == 3
    assert asyncio.run(r.render(match, set())) == png and len(calls) == 3        # image gardée en cache
    saved = tmp_path / "matches"
    saved.mkdir()
    (saved / "EUW1_1.json").write_text('{"metadata": {"match_id": "EUW1_1"}}')
    assert lobby.load_saved_match(str(tmp_path), "EUW1_1") == {"metadata": {"match_id": "EUW1_1"}}
    assert lobby.load_saved_match(str(tmp_path), "../secret") is None


def test_lobby_ranks_text_emblem_and_cache():
    import io as _io
    from PIL import Image
    from tracker import lobby
    from tracker.riot import RiotError
    assert lobby.rank_text({"tier": "SILVER", "rank": "I", "leaguePoints": 65}) == "Argent I · 65 LP"
    assert lobby.rank_text({"tier": "GRANDMASTER", "rank": "I", "leaguePoints": 412}) == "Grand Maître · 412 LP"
    assert lobby.rank_text(None) == "Non classé"
    assert lobby.emblem_url({"tier": "SILVER"}).endswith("/emblem-silver.png") and lobby.emblem_url(None) is None

    calls = []

    class Riot:
        async def ranked_entry(self, puuid, platform):
            calls.append((puuid, platform))
            if puuid == "p8":
                raise RiotError(429, "/tft/league")
            return None if puuid == "p7" else {"tier": "SILVER", "rank": "I", "leaguePoints": 65}

    r = lobby.LobbyRenderer(None, _LobbyData())
    match = _lobby_match(0)
    ranks = asyncio.run(r.fetch_ranks(Riot(), match, "euw1"))
    assert len(calls) == 8 and calls[0][1] == "euw1"
    assert ranks["p1"]["tier"] == "SILVER" and ranks["p7"] is None and "p8" not in ranks
    asyncio.run(r.fetch_ranks(Riot(), match, "euw1"))
    assert len(calls) == 9                    # seuls les rangs en échec sont redemandés
    assert asyncio.run(r.fetch_ranks(Riot(), match, None)) is None

    emblem = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    emblem.paste((90, 140, 250, 255), (30, 30, 70, 70))
    images = {lobby.emblem_url({"tier": "SILVER"}): emblem}
    png = lobby.render_lobby(match, _LobbyData(), images, ranks=ranks)
    img = Image.open(_io.BytesIO(png)).convert("RGB")
    y1 = lobby.PAD + lobby.HEADER_H
    assert img.getpixel((lobby.PAD + 60 - 2 + lobby.EMBLEM // 2, y1 + 42 - 3 + lobby.EMBLEM // 2)) == (90, 140, 250)


def test_placeholder_emblem_name_and_icon_are_replaced():
    """« Emblem CHANGEME » (nom provisoire de Riot) : nom de secours + icône cherchée dans les emblèmes."""
    from tracker.assets import GameData, fallback_name, is_placeholder
    assert is_placeholder("Emblem CHANGEME") and is_placeholder("") and is_placeholder(None)
    assert is_placeholder("TFT19_Item_ProdigyEmblemItem") and not is_placeholder("Emblème Prodigy")
    assert fallback_name("TFT19_Item_ProdigyEmblemItem") == "Emblème Prodigy"
    assert fallback_name("DA_Prodigy19_Emblem") == "Emblème Prodigy"
    assert fallback_name("DA_Mosher19_Emblem") == "Emblème Slayer"
    assert fallback_name("TFT_Item_InfinityEdge") == "Infinity Edge"
    data = {"items": [{"apiName": "TFT19_Item_ProdigyEmblemItem", "name": "Emblem CHANGEME",
                       "icon": "ASSETS/Maps/TFT/Icons/Items/Placeholder.tex"}], "setData": []}
    units, items, traits = {}, {}, {}
    GameData._ingest(data, "https://x", units, items, traits, {})
    assert items["TFT19_Item_ProdigyEmblemItem"] == {"name": "Emblème Prodigy", "icon": None}


def test_emblem_file_for_set19_item_api_names():
    from tracker.explore import emblem_file
    files = ["t_prodigy19_emblem.png", "t_pentakill_emblem.png", "t_slayer19_emblem.png"]
    assert emblem_file("TFT19_Item_ProdigyEmblemItem", files) == "t_prodigy19_emblem.png"
    assert emblem_file("DA_Prodigy19_Emblem", files) == "t_prodigy19_emblem.png"


# --- Nouvelle clé Riot : PUUID chiffrés par projet ----------------------------------------------------------

def test_migrate_puuid_keeps_tracking_history_and_pending(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_player("old", "KayZe", "CASE", "euw1")
    db.track(1, "old", 9)
    db.track(2, "old", 9)
    db.add_pending("EUW1_1", "old")
    db.add_result("EUW1_0", "old", 3, 20, 1000.0)
    db.migrate_puuid("old", "new")
    assert db.get_player("old") is None and db.get_player("new")["game_name"] == "KayZe"
    assert [r["puuid"] for r in db.guild_players(1)] == ["new"] and db.guilds_tracking("new") == [1, 2]
    assert [r["match_id"] for r in db.pending_for("new")] == ["EUW1_1"]
    assert db.get_result("EUW1_0", "new")["placement"] == 3 and db.get_result("EUW1_0", "old") is None


def test_poller_resyncs_puuids_when_key_changes(tmp_path):
    from tracker.poller import Poller
    db = Database(str(tmp_path / "t.db"))
    db.upsert_player("old", "KayZe", "CASE", "euw1")
    db.track(1, "old", 9)
    riot = FakeRiot()
    riot.accounts = {"KayZe#CASE": {"puuid": "new"}}
    poller = Poller(FakeClient(FakeChannel()), db, riot, FakeData(), FakeEmojis(), 5)
    asyncio.run(poller.sync_puuids())
    assert db.get_player("new") is not None and db.get_player("old") is None
    calls = []
    riot.account_by_riot_id = lambda *a: calls.append(a)       # même clé : pas de nouvelle synchro
    asyncio.run(poller.sync_puuids())
    assert calls == []


def test_live_embed_shows_whole_lobby_sorted_by_rank():
    from tracker.embeds import live_embed
    player = {"puuid": "me", "game_name": "KayZe", "tag_line": "CASE", "tier": "SILVER", "rank": "I", "lp": 65,
              "platform": "euw1"}
    game = {"gameId": 9, "platformId": "EUW1", "gameStartTime": 1_700_000_000_000,
            "participants": [{"puuid": "me", "riotId": "KayZe#CASE"},
                             {"puuid": "a", "riotId": "Koshi#3168"},
                             {"puuid": "b", "riotId": "Daft_*#EXT"},
                             {"puuid": "c", "riotId": "Inconnu#1"}]}
    ranks = {"a": {"tier": "DIAMOND", "rank": "II", "leaguePoints": 34}, "b": None}
    emb = asyncio.run(live_embed([player], game, FakeEmojis(), "euw1", ranks))
    lines = emb.description.split("\n")
    assert lines[0].startswith("Koshi#3168 — ") and "Diamant II (34 LP)" in lines[0]
    assert lines[1].startswith("🎯 **KayZe#CASE**") and "Argent I (65 LP)" in lines[1]
    assert sorted(lines[2:]) == ["Daft\\_\\*#EXT — Non classé", "Inconnu#1 — rang inconnu"]
    fields = {f.name: f.value for f in emb.fields}
    assert "Rang moyen du lobby" in fields


# --- /profil -----------------------------------------------------------------------------------------------

def _profile_match(mid, when, place, traits, units, queue=1100):
    return {"metadata": {"match_id": mid},
            "info": {"queue_id": queue, "game_datetime": when, "tft_set_number": 19,
                     "participants": [{"puuid": "me", "placement": place, "companion": {},
                                       "traits": [{"name": t, "style": s, "tier_total": tt, "num_units": 3}
                                                  for t, s, tt in traits],
                                       "units": [{"character_id": u} for u in units]},
                                      {"puuid": "other", "placement": 9 - place}]}}


def test_profile_summary_favorites_and_streak():
    from tracker import profile
    ms = [_profile_match("EUW1_3", 300, 2, [("DA_Mosher19", 2, 3), ("DA_TwistedFate19_UniqueTrait", 1, 1)],
                         ["DA_Ziggs19", "DA_Ziggs19", "DA_Lux19"]),
          _profile_match("EUW1_2", 200, 1, [("DA_Mosher19", 3, 3)], ["DA_Ziggs19"]),
          _profile_match("EUW1_1", 100, 7, [("DA_KDA19", 1, 4), ("DA_Mosher19", 0, 3)], ["DA_Lux19"])]
    s = profile.summarize(ms, "me")
    assert s["placements"] == [2, 1, 7]
    assert s["traits"] == {"DA_Mosher19": [2, 1], "DA_KDA19": [7]}       # inactive et synergie unique exclues
    assert s["units"] == {"DA_Ziggs19": [2, 1], "DA_Lux19": [2, 7]}      # un champion compte une fois par partie
    assert profile.favorites(s["units"]) == [("DA_Ziggs19", 2, 1.5), ("DA_Lux19", 2, 4.5)]
    assert profile.streak([2, 1, 7]) == ("top", 2)
    assert profile.streak([6, 8, 5, 1]) == ("bottom", 3)
    assert profile.streak([3, 6]) is None and profile.streak([]) is None


def test_recent_ranked_keeps_ranked_only_and_uses_cache():
    from tracker import profile
    games = {"EUW1_1": _profile_match("EUW1_1", 100, 4, [], []),
             "EUW1_2": _profile_match("EUW1_2", 300, 1, [], [], queue=1090),
             "EUW1_3": _profile_match("EUW1_3", 200, 6, [], [])}
    calls = []

    class Riot:
        async def match_ids(self, puuid, platform, count=5):
            return list(games)

        async def match(self, mid, platform):
            calls.append(mid)
            return games[mid]

    cache = profile.MatchCache()
    ranked = asyncio.run(profile.recent_ranked(Riot(), cache, "me", "euw1"))
    assert [m["metadata"]["match_id"] for m in ranked] == ["EUW1_3", "EUW1_1"]     # normale exclue, récente d'abord
    asyncio.run(profile.recent_ranked(Riot(), cache, "me", "euw1"))
    assert len(calls) == 3                                                         # 2e appel : tout vient du cache


def test_profile_embed_fields():
    from tracker import profile
    ms = [_profile_match("EUW1_2", 200, 1, [("DA_Mosher19", 3, 3)], ["DA_Ziggs19"]),
          _profile_match("EUW1_1", 100, 3, [("DA_Mosher19", 2, 3)], ["DA_Ziggs19"])]
    entries = [{"queueType": "RANKED_TFT", "tier": "GOLD", "rank": "I", "leaguePoints": 51, "wins": 12, "losses": 48},
               {"queueType": "RANKED_TFT_DOUBLE_UP", "tier": "SILVER", "rank": "III", "leaguePoints": 93,
                "wins": 0, "losses": 5}]
    emb = asyncio.run(profile.profile_embed("KayZe#CASE", "euw1", entries, ms, "me", FakeData(), FakeEmojis()))
    f = {x.name: x.value for x in emb.fields}
    assert emb.title == "Profil — KayZe#CASE"
    assert "**Or I (51 LP)**" in f["Classé"] and "60 parties · 12 top 4 (20 %)" in f["Classé"]
    assert "Argent III (93 LP)" in f["Double Up"]
    recent = f["2 dernières ranked"]
    assert recent.startswith("*La plus récente à gauche*\n<:place_1:1><:place_3:1>\n") and "Place moyenne **2,0**" in recent
    assert "🔥 2 top 4" in recent and "Progression" not in f
    assert "Slayer — 2 parties · moy. 2,0" in f["Synergies les plus jouées"]
    assert "Ziggs — 2 parties · moy. 2,0" in f["Champions les plus joués"]
    assert emb.footer.text == "EUW | Ranked TFT | statistiques sur les 2 dernières ranked"
    empty = asyncio.run(profile.profile_embed("X#1", "euw1", [], [], "me", FakeData(), FakeEmojis()))
    assert {x.name: x.value for x in empty.fields}["Classé"] == "Non classé"


def test_recent_ranked_walks_history_until_20_ranked():
    from tracker import profile
    # 40 parties : une sur deux est une normale -> il faut 40 parties pour trouver 20 ranked
    games = {f"EUW1_{i}": _profile_match(f"EUW1_{i}", 1000 - i, 4, [], [], queue=1100 if i % 2 else 1090)
             for i in range(40)}
    asked = {}

    class Riot:
        async def match_ids(self, puuid, platform, count=5):
            asked["count"] = count
            return list(games)[:count]

        async def match(self, mid, platform):
            return games[mid]

    ranked = asyncio.run(profile.recent_ranked(Riot(), profile.MatchCache(), "me", "euw1"))
    assert asked["count"] == 40 and len(ranked) == 20
    assert ranked[0]["metadata"]["match_id"] == "EUW1_1"                         # la plus récente d'abord

    calls = []
    only_ranked = {k: _profile_match(k, 1000 - i, 4, [], []) for i, k in enumerate(games)}

    class Riot2(Riot):
        async def match(self, mid, platform):
            calls.append(mid)
            return only_ranked[mid]

    assert len(asyncio.run(profile.recent_ranked(Riot2(), profile.MatchCache(), "me", "euw1"))) == 20
    assert len(calls) == 20                                                      # arrêt dès 20 ranked trouvées


def test_profile_progress_lines():
    from tracker import profile
    now, day, week = 10_000_000.0, 9_990_000.0, 10_000_000.0 - 7 * 86400
    rows = [{"played_at": week + 10, "lp_delta": 40, "placement": 2},
            {"played_at": day + 10, "lp_delta": -25, "placement": 6},
            {"played_at": day + 20, "lp_delta": 10, "placement": 4}]
    assert profile.progress(rows, day, week) == ["Aujourd'hui : **−15 LP** (2 parties)",
                                                  "7 derniers jours : **+25 LP** (3 parties)"]
    rows.append({"played_at": day + 30, "lp_delta": None, "placement": 1})
    assert profile.progress(rows, day, week)[0] == "Aujourd'hui : **≈ −15 LP** (3 parties)"
    assert profile.progress([], day, week) == ["Aujourd'hui : aucune ranked", "7 derniers jours : aucune ranked"]
    import datetime as dt
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Paris")
    t = dt.datetime(2026, 12, 9, 19, 45, tzinfo=tz).timestamp()
    start, wk = profile.progress_bounds(t, tz)
    assert start == dt.datetime(2026, 12, 9, 0, 0, tzinfo=tz).timestamp() and wk == t - 7 * 86400
    emb = asyncio.run(profile.profile_embed("A#1", "euw1", [], [], "me", FakeData(), FakeEmojis(),
                                            ["Aujourd'hui : aucune ranked"]))
    assert {x.name: x.value for x in emb.fields}["Progression"] == "Aujourd'hui : aucune ranked"


def test_placement_emojis_and_rows():
    import io as _io
    from PIL import Image
    from tracker import profile
    from tracker.assets import EmojiManager, PLACE_COLORS, placement_png
    img = Image.open(_io.BytesIO(placement_png(1))).convert("RGBA")
    assert img.size == (128, 128) and img.getpixel((14, 64))[:3] == PLACE_COLORS[1][0]
    assert img.getpixel((0, 0))[3] == 0                                     # coins transparents
    assert Image.open(_io.BytesIO(placement_png(7))).convert("RGB").getpixel((14, 64)) == PLACE_COLORS[7][0]

    em = EmojiManager.__new__(EmojiManager)
    em.cache = {"place_1": "<:place_1:9>"}
    assert em.placement(1) == "<:place_1:9>" and em.placement(6) == "🟥6" and em.placement(12) == "🟥8"
    rows = profile.placement_rows(list(range(1, 9)) * 3, FakeEmojis())
    assert len(rows) == 3 and rows[0].count("<:place_") == 10 and " " not in rows[0]
    assert profile.placement_rows([2, 6], em) == ["🟩2 🟥6"]                 # repli : séparés par des espaces


def test_lobby_border_colors_follow_real_cost():
    """Set 19 : « rarity » vaut 0 à 4 (légendaires à 4) ; anciens sets : 0, 1, 2, 4, 6."""
    from tracker import lobby

    def match(rarities, set_number=19):
        return {"info": {"tft_set_number": set_number, "participants": [
            {"units": [{"character_id": f"DA_U{r}19", "rarity": r} for r in rarities]}]}}

    class Data(_LobbyData):
        def unit(self, api):
            return {"name": api, "icon": None, "cost": 7 if api == "DA_Baron19" else None}

    new = lobby.rarity_scheme(match([0, 1, 2, 3, 4]))
    assert new == lobby.NEW_RARITY_COST
    assert lobby.rarity_scheme(match([0, 2, 4])) == lobby.NEW_RARITY_COST              # set 19 sans 4-coût
    assert lobby.rarity_scheme(match([0, 4, 6], 15)) == lobby.OLD_RARITY_COST
    assert lobby.rarity_scheme(match([0, 2, 4], 15)) == lobby.OLD_RARITY_COST
    d = Data()
    assert lobby.unit_cost({"character_id": "DA_Jhin19", "rarity": 4}, d, new) == 5     # légendaire → or
    assert lobby.cost_color(5) == lobby.COST_COLORS[5] == (255, 185, 59)
    assert lobby.unit_cost({"character_id": "DA_Lux19", "rarity": 3}, d, new) == 4      # 4-coût → violet
    assert lobby.unit_cost({"character_id": "DA_Baron19", "rarity": 9}, d, new) == 7    # coût des données d'abord
    assert lobby.cost_color(7) == lobby.COST_COLORS[5]
    order = lobby.sorted_units([{"character_id": "a", "rarity": 4}, {"character_id": "b", "rarity": 3, "tier": 2},
                                {"character_id": "c", "rarity": 0}], d, new)
    assert [u["character_id"] for u in order] == ["c", "b", "a"]


def test_lobby_image_legendary_border_is_gold():
    import io as _io
    from PIL import Image
    from tracker import lobby
    m = {"metadata": {"match_id": "EUW1_1"}, "info": {"tft_set_number": 19, "game_length": 60, "participants": [
        {"puuid": "p", "placement": 1, "riotIdGameName": "A", "riotIdTagline": "1", "traits": [],
         "units": [{"character_id": "DA_Leg19", "rarity": 4, "tier": 1}]}]}}
    img = Image.open(_io.BytesIO(lobby.render_lobby(m, _LobbyData(), {}))).convert("RGB")
    ux = lobby.PAD + lobby.LEFT_W + (lobby.CELL_W - lobby.PORTRAIT) // 2
    assert img.getpixel((ux - 1, lobby.PAD + lobby.HEADER_H + 22 + 20)) == lobby.COST_COLORS[5]


def test_owner_item_icons_for_bard_and_gu_feng(monkeypatch):
    """Objets du patch : DA_Bard19_UniqueItem (dossier du champion), DA_Heavenscale19_* (dossier de la synergie)."""
    from tracker import explore
    assert explore.owner_item("DA_Bard19_UniqueItem") == ("Bard", "UniqueItem")
    assert explore.owner_item("DA_Heavenscale19_HeavenlyPrayer") == ("Heavenscale", "HeavenlyPrayer")
    assert explore.owner_item("TFT_Item_InfinityEdge") == ("Item", "InfinityEdge")
    assert explore.owner_item("DA_Galio19") is None
    root = "tft/plugins/gamefeatures/set_19/content/"
    listings = {
        f"{root}champions/": ["bard", "baronnashor", "galio"],
        f"{root}champions/bard/": ["audio", "bard19_uniqueitem", "ui"],
        f"{root}champions/bard/bard19_uniqueitem/": ["t_bard19_uniqueitemicon.png",
                                                     "t_bard19_uniqueitemicon_disabled.png"],
        f"{root}traits/": ["heavenscale", "kda"],
        f"{root}traits/heavenscale/trait/items/": ["dangerousitem", "heavenscale19_heavenlyprayer"],
        f"{root}traits/heavenscale/trait/items/dangerousitem/": ["t_guofeng19_beastscroll_itemicon.png"],
        f"{root}traits/heavenscale/trait/items/heavenscale19_heavenlyprayer/":
            ["t_guofeng19_heavenlyscroll_itemicon.png"],
    }

    async def fake_list(self, channel, path):
        return listings.get(path, []) if channel == "pbe" else []

    monkeypatch.setattr(explore.ExploreIcons, "_list", fake_list)
    ex = explore.ExploreIcons(None)
    base = f"https://explore.communitydragon.org/tft/pbe/{root}"
    assert asyncio.run(ex.owner_item_icon("DA_Bard19_UniqueItem", 19)) == \
        base + "champions/bard/bard19_uniqueitem/t_bard19_uniqueitemicon.png"
    assert asyncio.run(ex.owner_item_icon("DA_Heavenscale19_DangerousItem", 19)) == \
        base + "traits/heavenscale/trait/items/dangerousitem/t_guofeng19_beastscroll_itemicon.png"
    assert asyncio.run(ex.owner_item_icon("DA_Heavenscale19_HeavenlyPrayer", 19)) == \
        base + "traits/heavenscale/trait/items/heavenscale19_heavenlyprayer/t_guofeng19_heavenlyscroll_itemicon.png"
    assert asyncio.run(ex.owner_item_icon("DA_Nobody19_Thing", 19)) is None


def test_changeme_emblem_shows_spatula():
    from tracker.assets import GameData
    data = GameData(None, "/tmp", "fr_fr")
    data.items = {"TFT_Item_Spatula": {"name": "Spatule", "icon": "https://x/spatula.png"}}
    assert data.item("TFT_Other_Emblem_CHANGEME") == {"name": "Emblème", "icon": "https://x/spatula.png"}
    # set 19 : l'emblème Prodigy porte le nom provisoire « TFT_Emblem_CHANGEME »
    assert data.item("TFT_Emblem_CHANGEME") == {"name": "Emblème Prodigy", "icon": None}
    data.items["DA_Prodigy19_Emblem"] = {"name": "Emblème Prodigy", "icon": "https://x/prodigy.png"}
    assert data.item("TFT_Emblem_CHANGEME")["icon"] == "https://x/prodigy.png"
    assert data.item("TFT_Item_CHANGEME") == {"name": "Objet inconnu", "icon": None}


def test_changeme_emblem_icon_filled_as_prodigy():
    from tracker.assets import GameData

    class Explore:
        async def emblem_icon(self, api, set_number):
            return "https://x/t_prodigy19_emblem.png" if api == "DA_Prodigy19_Emblem" else None

    data = GameData(None, "/tmp", "fr_fr")
    data.explore = Explore()
    asyncio.run(data.fill_icons([], ["TFT_Emblem_CHANGEME"], 19))
    assert data.item("TFT_Emblem_CHANGEME") == {"name": "Emblème Prodigy", "icon": "https://x/t_prodigy19_emblem.png"}


def test_portrait_in_ui_adjusted_for_samira(monkeypatch):
    """Samira (set 19) : portraits dans champions/samira/ui/adjusted/, avec « _adj » dans le nom."""
    from tracker import explore
    adjusted = ["t_set19_samira_champunlock_adj_512x256.png", "t_set19_samira_mobile_adj_512x512.png",
                "t_set19_samira_pc_adj_256x152.png", "t_set19_samira_portrait_adj_128x128.png",
                "t_set19_samira_teamplanner_adj_256x256.png"]
    assert explore.pick_portrait(adjusted) == "t_set19_samira_teamplanner_adj_256x256.png"
    assert explore.pick_portrait(["t_samira19_icon.png", "t_samira19_spellicon.png"]) == "t_samira19_icon.png"
    assert explore.pick_portrait(["t_olaf19icon_new.png", "t_19_olaf_teamplanner_portrait.png"]) == \
        "t_19_olaf_teamplanner_portrait.png"
    root = "tft/plugins/gamefeatures/set_19/content/champions/"
    listings = {root: ["olaf", "samira"], f"{root}samira/": ["audio", "chronos", "ui", "t_samira19_icon.png"],
                f"{root}samira/ui/": ["adjusted"], f"{root}samira/ui/adjusted/": adjusted}

    async def fake_list(self, channel, path):
        return listings.get(path, []) if channel == "pbe" else []

    monkeypatch.setattr(explore.ExploreIcons, "_list", fake_list)
    url = asyncio.run(explore.ExploreIcons(None).unit_icon("DA_Samira19", 19))
    assert url.endswith(f"{root}samira/ui/adjusted/t_set19_samira_teamplanner_adj_256x256.png")


def test_apex_ladder_position_and_cache():
    from tracker import profile
    calls = []
    leagues = {"challenger": [{"puuid": "c1", "leaguePoints": 1500}, {"puuid": "c2", "leaguePoints": 1200}],
               "grandmaster": [{"puuid": "g1", "leaguePoints": 900}, {"puuid": "g2", "leaguePoints": 1250}],
               "master": [{"puuid": "m1", "leaguePoints": 300}, {"puuid": "me", "leaguePoints": 450}]}

    class Riot:
        async def apex_league(self, tier, platform):
            calls.append((tier, platform))
            return {"entries": leagues[tier]}

    ladder = profile.ApexLadder()
    assert asyncio.run(ladder.position(Riot(), "euw1", "me")) == (5, 6)       # trié par LP sur les 3 paliers
    assert asyncio.run(ladder.position(Riot(), "euw1", "g2")) == (2, 6)
    assert asyncio.run(ladder.position(Riot(), "euw1", "absent")) is None
    assert len(calls) == 3                                                       # une seule lecture (cache 30 min)


def test_tactics_tools_link():
    from tracker import profile
    assert profile.tactics_url("KayZe#CASE", "euw1") == "https://tactics.tools/player/euw/KayZe/CASE"
    assert profile.tactics_url("az az#AZY", "euw1") == "https://tactics.tools/player/euw/az%20az/AZY"
    assert profile.tactics_url("Quân không ap#ta1", "euw1").startswith("https://tactics.tools/player/euw/Qu%C3%A2n")
    assert profile.tactics_url("sans-tag", "euw1") is None
    button = profile.profile_view("KayZe#CASE", "euw1").children[0]
    assert button.url == "https://tactics.tools/player/euw/KayZe/CASE" and button.label == "Voir sur tactics.tools"


def test_profile_embed_shows_ladder_position():
    from tracker import profile
    entries = [{"queueType": "RANKED_TFT", "tier": "MASTER", "rank": "I", "leaguePoints": 450, "wins": 30, "losses": 20}]
    emb = asyncio.run(profile.profile_embed("Pro#EUW", "euw1", entries, [], "me", FakeData(), FakeEmojis(),
                                            ladder=(412, 5321)))
    classe = {f.name: f.value for f in emb.fields}["Classé"]
    assert classe.endswith("\n🏆 **#412** EUW") and "5321" not in classe


def test_diamond_ladder_position_counts_divisions_above(monkeypatch):
    """D2 7 LP : Master et + (3), tout le Diamant I (300, sur 2 pages), puis les D2 avec plus de 7 LP (2)."""
    from tracker import profile
    pages = []
    d1 = [{"puuid": f"d1_{i}", "leaguePoints": i % 100} for i in range(300)]
    d2 = [{"puuid": "me", "leaguePoints": 7}, {"puuid": "a", "leaguePoints": 50}, {"puuid": "b", "leaguePoints": 8},
          {"puuid": "c", "leaguePoints": 7}, {"puuid": "d", "leaguePoints": 0}]

    class Riot:
        async def apex_league(self, tier, platform):
            return {"entries": [{"puuid": f"{tier}1", "leaguePoints": 100}]}

        async def league_page(self, tier, division, page, platform):
            pages.append((tier, division, page))
            data = {"I": d1, "II": d2}.get(division, [])
            return data[(page - 1) * 205: page * 205]

    ladder = profile.ApexLadder()
    me = {"tier": "DIAMOND", "rank": "II", "leaguePoints": 7}
    assert asyncio.run(ladder.position(Riot(), "euw1", "me", me)) == (3 + 300 + 2 + 1, 308)
    assert pages == [("DIAMOND", "I", 1), ("DIAMOND", "I", 2), ("DIAMOND", "II", 1)]
    asyncio.run(ladder.position(Riot(), "euw1", "me", me))
    assert len(pages) == 3                                                    # tout vient du cache (1 h)
    assert asyncio.run(ladder.position(Riot(), "euw1", "x", {"tier": "EMERALD", "rank": "I"})) is None

    monkeypatch.setattr(profile, "MAX_PAGES", 1)                              # trop de pages : pas de place
    assert asyncio.run(profile.ApexLadder().position(Riot(), "euw1", "me", me)) is None
