"""Figuren: Haendler, Menschen, Gegner und Bosse in die Welt stellen, und die Angriffe eigener Pals frei aussuchen."""
import random

from game import TrainerError

HUMAN, UNIQUE, NAMES, PALS = "DT_PalHumanParameter", "DT_UniqueNPC", "DT_HumanNameText_Common", "DT_PalMonsterParameter"
WAZA, LEARNSET, SLOTS = "DT_WazaDataTable", "DT_WazaMasterLevel", 3
TRADER, OUTFIT, WANTED, ENEMY, PEOPLE, BOSS = KINDS = "Händler", "Verkleidet", "Kopfgeld", "Gegner", "Bewohner", "Boss"
PARTS = "hand", "head", "otomo", "servant", "avatar", "quest"   # Einzelteile und Begleiter der grossen Bosse
ELEMENTS = {"Normal": "Neutral", "Fire": "Feuer", "Water": "Wasser", "Leaf": "Pflanze", "Electricity": "Elektro", "Ice": "Eis",
            "Earth": "Erde", "Dark": "Finsternis", "Dragon": "Drache"}
TASKS = {"Läuft herum": "Wander", "Steht": "SalesPerson", "Sitzt am Boden": "GroundSit", "Betet": "Pray", "Schläft": "Sleep",
         "Liest": "Scholar_ReadBook"}
STOCK = {"Wie üblich": None, "Wüste": ("DesertShopTable", "Desert_00"), "Vulkan": ("VolcanoShopTable", "Volcano_00"),   # Waren, Pals
         "Wanderhändler": ("WanderShopTable", "Test_01"), "Zwielichtig": ("Dungeon_Shop_01", "Dark_0{}", 4), "Karawane": ("CaravanShop{}", "Test_00", 25),
         "Medaillen": ("MedalShop1", "Dark_03"), "Kopfgeld": ("BountyShop1", "Dark_04"), "Arena": ("ArenaShop1", "Dark_02")}


def people(g):
    """{Schluessel: (Name, Art, Figur, Rolle)}. Rolle = ID einer einmaligen Person, die auch ihr Gespraech mitbringt."""
    if "people" in g._cache:
        return g._cache["people"]
    ue, out = g.ue, {}
    read = lambda table, row, name: ue.fname(g.field(table, row, name))
    for pid, row in g.table(HUMAN).items():
        name = g.words(NAMES, read(HUMAN, row, "OverrideNameTextID"))
        if name:
            low = pid.lower()
            kind = TRADER if any(w in low for w in ("sales", "dealer", "trader", "merchant", "shop")) else OUTFIT if "kigurumi" in low \
                else WANTED if low.startswith("boss_") else ENEMY if read(HUMAN, row, "AIResponse") == "Kill_All" else PEOPLE
            out[pid] = name, kind, pid, "None"
    for role, row in g.table(UNIQUE).items():
        pid, name = read(UNIQUE, row, "CharacterID"), g.words(NAMES, read(UNIQUE, row, "NameTextID"))
        if name and pid in g.table(HUMAN):
            known = out.get(pid, (0, PEOPLE))[1]
            out[pid if out.get(pid, " ")[0] == name else "@" + role] = name, known, pid, role
    names = g.database()["names"]
    for pid in g.table(PALS):
        low = pid.lower()
        if low.startswith(("gym_", "raid_")) and not any(w in low for w in PARTS):
            strong = low[-2:] in ("_2", "_3")
            out[pid] = (names.get(low) or names.get(low.partition("_")[2]) or pid) + (" ★" * int(low[-1]) if strong else ""), BOSS, pid, "None"
    g._cache["people"] = out
    return out


def place(g, p, key, level, calm, task="Läuft herum", stock="Wie üblich"):
    """Stellt eine Figur vor den Spieler. Haendler bleiben immer an ihrem Platz."""
    if key not in people(g):
        raise TrainerError("Diese Figur gibt es nicht")
    name, kind, pid, role = people(g)[key]
    big = kind == BOSS
    job = 0 if big else g.ue.find_object(f"BP_AIAction_NPC_Relax_{TASKS['Steht' if kind == TRADER else task]}_C")
    brain = g._brain("BP_MonsterAIController_Wild_C" if big else "BP_NPCAIController_C")
    actor = g.summon(p, pid, name, level, brain, 1500 if big else 500, 0, calm or kind not in (BOSS, ENEMY, WANTED), 300 if big else 100, role, job)
    if kind == TRADER and STOCK[stock]:
        restock(g, actor, *STOCK[stock])
    return f"{name} (Level {level}) steht vor dir"


def restock(g, actor, goods, pals, choices=1):
    """Richtet den Laden eines Haendlers neu ein, diesmal mit einer anderen Warenliste."""
    ue, pick = g.ue, random.randint(1, choices)
    for shop in ue.find_instances("PalVenderDataComponent", actor):
        for kind, table in (("item", goods), ("pal", pals)):
            if ue.u8(ue.off(shop, kind + "ShopLotteryType")):
                ue.write(ue.off(shop, kind + "ShopSimpleLotteryTableName"), g.inv.fname(table.format(pick)))
                ue.w_u8(ue.off(shop, kind + "ShopLotteryType"), 1)
        ue.write(ue.off(shop, "MyShopID"), bytes(16))  # sonst meint das Spiel, der Laden sei schon eingerichtet
        g.inv.call(shop, "SetupShopData")


# ---------------------------------------------------------------- Angriffe eigener Pals
def attacks(g):
    """[(Nummer, Beschriftung)] aller Angriffe, die jeder Pal lernen koennte."""
    return [(n, text) for n, text, special in _attacks(g) if not special]


def own_attacks(g, par):
    """Dazu die angeborenen der eigenen Art. Die von anderen Arten passen nicht zum Koerper."""
    ue, natural = g.ue, g._cache.get("learnset")
    if natural is None:
        natural = g._cache["learnset"] = {}
        for row in g.table(LEARNSET).values():
            natural.setdefault(ue.fname(g.field(LEARNSET, row, "PalId")).lower(), set()).add(ue.u16(g.field(LEARNSET, row, "WazaID")))
    now = natural.get(ue.fname(ue.off(par, "SaveParameter", "CharacterID")).lower().removeprefix("boss_"), set()) | set(learned(g, par))
    return [(n, text) for n, text, special in _attacks(g) if not special or n in now]


def _attacks(g):
    """[(Nummer, Beschriftung, angeboren)]"""
    if "attacks" not in g._cache:
        ue, out = g.ue, {}
        names, kinds = g._enum("EPalWazaID"), g._enum("EPalElementType")
        for row in g.table(WAZA).values():
            at = lambda n: g.field(WAZA, row, n)
            number = ue.u16(at("WazaType"))
            key, power = names.get(number, ""), ue.i32(at("Power"))
            name = g.words("DT_SkillNameText_Common", "ACTION_SKILL_" + key)
            if name and power > 1 and not ue.u8(at("DisabledData")) and not key.startswith("Human_"):
                out[number] = f"{name} ({ELEMENTS.get(kinds.get(ue.u8(at('Element'))), '?')}, {power})", key.startswith("Unique_")
        g._cache["attacks"] = sorted(((n, *text) for n, text in out.items()), key=lambda x: x[1].lower())
    return g._cache["attacks"]


def learned(g, par):
    """Nummern der Angriffe, die ein Pal gerade benutzt."""
    ue, at = g.ue, g.ue.off(par, "SaveParameter", "EquipWaza")
    return [ue.u16(ue.ptr(at) + 2 * i) for i in range(min(ue.i32(at + 8) or 0, SLOTS))]


def fighters(g, p):
    """Eigene Pals mit ihren Angriffen und dem, was sie lernen koennen."""
    return [{"par": x["par"], "name": x["name"], "level": x["level"], "now": learned(g, x["par"]),
             "choices": [(text, n) for n, text in own_attacks(g, x["par"])]} for x in g.my_pals(p)]


def teach(g, p, par, numbers):
    """Tauscht die Angriffe eines eigenen Pals aus."""
    known = dict(own_attacks(g, par))
    wanted = [n for n in dict.fromkeys(numbers) if n]
    if not wanted:
        raise TrainerError("Bitte mindestens einen Angriff auswählen")
    if par not in g.owned(p):
        raise TrainerError("Diesen Pal gibt es nicht mehr, bitte Liste neu laden")
    g.inv.call(par, "ClearEquipWaza")
    for n in wanted[:SLOTS]:
        g.inv.call(par, "AddEquipWaza", WazaID=n)
    now = learned(g, par)
    if now != wanted[:SLOTS]:
        raise TrainerError("Das Spiel hat nicht alle Angriffe angenommen")
    return "Neue Angriffe: " + ", ".join(known.get(n, "?").partition(" (")[0] for n in now)
