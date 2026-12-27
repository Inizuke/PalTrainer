"""Spiellogik des Palworld-Trainers: Schalter, Editoren und Pal-Funktionen.

Alles laeuft ueber den Speicher (ue_reader) und ueber Funktionen, die das Spiel
selbst mitbringt (invoker). Nur Einzelspieler: ohne Host-Rechte bleibt alles aus.
"""
import math
import os
import pathlib
import random
import re
import shutil
import struct
import threading
import time

from invoker import CallError, Invoker
from lang import Name
from paths import DATA, load, own, save
from profiles import PROFILES, USED, wishes
from ue_reader import UE

RELICS = ("Fangkraft", "Hunger", "Schwimmtempo", "Haltbarkeit von Essen", "Sprungkraft", "Gleiter-Tempo",
          "Klettertempo", "Status-Resistenz", "Ausdauerverbrauch", "Sphären-Zielsuche", "EXP-Bonus",
          "Regenbogen-Passive", "Lauftempo")
MAX_STARS, MAX_SOULS = 4, 20
SOULS = "Rank_HP", "Rank_Attack", "Rank_Defence", "Rank_CraftSpeed"
TALENTS = "Talent_HP", "Talent_Melee", "Talent_Shot", "Talent_Defense"
LOWER_IS_BETTER = ("FullStomatch_Decrease", "Sanity_Decrease", "PlayerSP_DecreaseRate", "ShopBuyPrice_Money_Increase")
SPAWNED_FILE = own("generierte_pals.json")  # IDs der vom Trainer erzeugten Pals
BACKUPS = DATA / "backups"
XBOX = "Packages/PocketpairInc.Palworld_*/SystemAppData/wgs"  # Spielstaende der Fassung aus dem Microsoft Store, unter LOCALAPPDATA
PLACES_FILE = own("orte.json")  # selbst gemerkte Positionen
RARITY = ("Gewöhnlich", "Ungewöhnlich", "Selten", "Episch", "Legendär")
ITEM_KINDS = {"Weapon": "Waffe", "SpecialWeapon": "Spezialwaffe", "Armor": "Rüstung", "Accessory": "Accessoire", "Material": "Material",
              "Consume": "Verbrauch", "Ammo": "Munition", "Food": "Essen", "Essential": "Wichtiges", "Glider": "Gleiter",
              "Blueprint": "Bauplan", "CaptureItemModifier": "Sphären-Modul"}
UNNAMED = re.compile(r"-?|[a-z]{2}([-_][a-z]+)?[-_ ]text", re.I)  # so steht es im Spiel, wenn die Uebersetzung fehlt: de_Text, en_text ...
MAX_GUESTS = 24  # so viele selbst erzeugte Figuren gleichzeitig


class TrainerError(RuntimeError):
    """Meldung, die so in der Oberflaeche angezeigt wird."""


class Player:
    def __init__(self, ue, pc, pawn):
        self.pc, self.pawn = pc, pawn
        get = lambda o, n: ue.ptr(ue.off(o, n))
        self.comp = get(pawn, "CharacterParameterComponent")
        self.par = get(self.comp, "IndividualParameter")
        self.move = get(pawn, "CharacterMovement")
        self.shooter = get(pawn, "ShooterComponent")
        self.anim = get(get(pawn, "Mesh"), "AnimScriptInstance")
        self.state = get(pc, "PlayerState")
        self.tech = get(self.state, "TechnologyData")
        self.record = get(self.state, "RecordData")
        self.inventory = get(self.state, "InventoryData")
        if not all((self.comp, self.par, self.move, self.shooter, self.state, self.tech, self.record, self.inventory)):
            raise CallError("Spieler noch nicht vollständig geladen")
        self.uid = ue.read(ue.off(self.state, "PlayerUId"), 16)
        self.save = lambda *p: ue.off(self.par, "SaveParameter", *p)


def world_of(ue, actor):
    """Die Welt, in der eine Figur steht (Figur, Ebene, Welt), oder 0. Ist die Figur schon geloescht, kommt nie eine."""
    for _ in range(10):
        if not actor or ue.name(ue.cls(actor)) == "World":
            return actor
        actor = ue.outer(actor)
    return 0


LIVE = "PalCharacter", "PalIndividualCharacterSlot", "PalIndividualCharacterParameter", "PalMapObjectModel", "PalFishingSpotArea", \
    "PalNPCSpawnerBase", "HierarchicalInstancedStaticMeshComponent"


class Game:
    def __init__(self):
        self.ue = UE()
        self.inv = Invoker(self.ue)
        self.instance = self.ue.find_instances("PalGameInstance")[0]
        self._settings = 0
        self.frozen = set()    # wilde Pals, deren KI wir angehalten haben
        self.released = set()  # einzeln aufgetaute, die laesst "Alle einfrieren" in Ruhe
        self.back = None       # Position vor dem letzten Teleport
        self._cache = {}
        self._tables = None
        self._db = None
        self._radar, self._watch = None, threading.Lock()
        self.guests = {}       # {Handle: eindeutige ID} selbst erzeugte wilde Pals
        self.calm = {}         # {Reaktionstabelle: Kennung} die Friedlichen darunter, siehe _settle()
        self.saved = set()     # Welten, deren Spielstand schon gesichert ist, siehe save_world()

    # ---------- Objekte ----------
    def live(self, kind, check=True):
        """Wie find_instances, aber fuer staendige Abfragen: sieht nur nach, was sich seit dem letzten Mal geaendert hat. Das
        dauert Millisekunden statt einer halben Sekunde, in der sonst auch das Ausweichen langsamer waere."""
        ue = self.ue
        with self._watch:
            if not self._radar:
                from dodge import Radar
                self._radar = Radar(ue, *LIVE)
            self._radar.scan()
            if not check:  # der Aufrufer prueft selbst, was er davon braucht
                return set(self._radar.found[kind])
            found = [o for o in self._radar.found[kind] if ue.isa(o, kind) and ue.alive(o)]
        return sorted(found)

    def find_player(self):
        ue = self.ue
        local = ue.ptr(ue.ptr(ue.off(self.instance, "LocalPlayers")))
        pc = ue.ptr(ue.off(local, "PlayerController")) if local else 0
        pawn = ue.ptr(ue.off(pc, "Pawn")) if pc else 0
        if not pawn or not ue.isa(pawn, "PalPlayerCharacter"):
            return None
        if ue.u8(ue.off(pawn, "Role")) != 3:
            raise TrainerError("Kein Einzelspieler / nicht der Host: Trainer bleibt aus")
        return Player(ue, pc, pawn)

    def company(self, p):
        """Ist noch jemand in der Welt? Dann macht der Trainer Pause, er ist nur fuer dich allein da."""
        ue = self.ue
        return ue.i32(ue.off(ue.ptr(ue.off(world_of(ue, p.pawn), "GameState")), "PlayerArray") + 8) > 1

    def same_player(self, p):
        ue = self.ue
        return ue.alive(p.pc) and ue.ptr(ue.off(p.pc, "Pawn")) == p.pawn and ue.alive(p.pawn) and ue.alive(p.par)

    @property
    def settings(self):
        if not self.ue.alive(self._settings):
            self._settings = self.ue.find_instances("PalGameSetting")[0]
        return self._settings

    def single(self, class_name):
        """Objekt, von dem es im Spiel genau eines gibt."""
        if not self.ue.alive(self._cache.get(class_name, 0)):
            found = self.ue.find_instances(class_name)
            if not found:
                raise TrainerError(f"{class_name} nicht gefunden")
            self._cache[class_name] = found[0]
        return self._cache[class_name]

    def first(self, kind, owner=None):
        """Irgendein Objekt dieser Art, 0 wenn es keins gibt."""
        return next(iter(self.ue.find_instances(kind, owner)), 0)

    def table(self, name):
        if self._tables is None or not self.ue.alive(self._tables.get(name, 0)):
            self._tables = {self.ue.name(o): o for o in self.ue.find_instances("DataTable")}
        if name not in self._tables:
            raise TrainerError(f"Spieltabelle {name} nicht gefunden")
        return self.ue.rows(self._tables[name])

    def field(self, table, row, name):
        """Adresse einer Tabellenspalte."""
        return row + self.ue.props(self.ue.row_struct(self._tables[table]))[name][0]

    def held_weapon(self, p):
        """(Waffe, dynamische Daten) oder (0, 0)."""
        ue = self.ue
        weapon = ue.ptr(ue.off(p.shooter, "HasWeapon"))
        if not ue.alive(weapon):
            return 0, 0
        data = ue.ptr(ue.off(weapon, "ownWeaponDynamicData"))
        return weapon, data if ue.alive(data) else 0

    def item_data(self, p):
        """Dynamische Daten (Haltbarkeit, Magazin) aller Gegenstaende im Inventar."""
        ue = self.ue
        helper = ue.ptr(ue.off(p.inventory, "InventoryMultiHelper"))
        for container in ue.items(ue.off(helper, "Containers")) if helper else ():
            for slot in ue.items(ue.off(container, "ItemSlotArray")):
                data = ue.weak(ue.off(slot, "DynamicItemData"))
                if data:
                    yield data

    def weapon_name(self, weapon):
        item = self.ue.fname(self.ue.off(self.ue.ptr(self.ue.off(weapon, "ownWeaponStaticData")), "ID"))
        return next((x[1] for x in self._cache.get("items", ()) if x[0] == item), item)

    # ---------- Fortschritt ----------
    @property
    def top_level(self):
        return self.ue.i32(self.ue.off(self.settings, "CharacterMaxLevel"))

    def _check_level(self, level):
        if not 1 <= level <= self.top_level:
            raise TrainerError(f"Level muss zwischen 1 und {self.top_level} liegen")

    def stats(self, p):
        ue = self.ue
        weapon, data = self.held_weapon(p)
        return {
            "hp": (ue.i64(p.save("Hp")) or 0) // 1000,
            "level": ue.u8(p.save("Level")),
            "status": ue.u16(p.save("UnusedStatusPoint")),
            "tech": ue.i32(ue.off(p.tech, "TechnologyPoint")),
            "ancient": ue.i32(ue.off(p.tech, "bossTechnologyPoint")),
            "weapon": self.weapon_name(weapon) if weapon and data else "",
            "relics": self.relics(p),
            "time": self.world_time(),
            "load": (ue.f32(ue.off(p.inventory, "NowItemWeight")) or 0) / max(ue.f32(ue.off(p.inventory, "MaxInventoryWeight")) or 1, 1),
        }

    def set_level(self, p, level):
        ue, inv = self.ue, self.inv
        self._check_level(level)
        now = ue.u8(p.save("Level"))
        if level == now:
            return f"Du bist schon Level {level}"
        db = ue.find_instances("PalExpDatabase")[0]
        total = inv.call(db, "GetTotalExp", Level=level, IsPlayer=1)
        if level < now:
            ue.w_u8(p.save("Level"), level)
            ue.w_i64(p.save("Exp"), total)
            return f"Level auf {level} gesenkt (Punkte bleiben, bei Bedarf unten anpassen)"
        # 1 EXP fehlt noch: den Rest macht das Spiel, inklusive aller Punkte pro Level
        ue.w_i64(p.save("Exp"), total - 1)
        inv.call(db, "AddExpValue_forPlayerParty_Server", ExpValue=1,
                 GiftPlayerList=[struct.pack("<Q", p.pawn)], isCallDelegate=1)
        time.sleep(0.3)
        got = ue.u8(p.save("Level"))
        if got != level:
            raise TrainerError(f"Spiel hat nur Level {got} übernommen")
        return f"Level {level} erreicht"

    def set_status_points(self, p, n):
        self._check(n, 9999)
        self.ue.w_u16(p.save("UnusedStatusPoint"), n)
        return f"{n} freie Statuspunkte gesetzt"

    def set_tech_points(self, p, n, ancient=False):
        self._check(n, 99999)
        prop, notify = ("bossTechnologyPoint", "OnRep_BossTechnologyPoint") if ancient else \
                       ("TechnologyPoint", "OnRep_TechnologyPoint")
        self.ue.w_i32(self.ue.off(p.tech, prop), n)
        self.inv.call(p.tech, notify)
        return f"{n} {'antike ' if ancient else ''}Technologiepunkte gesetzt"

    @staticmethod
    def _check(n, top):
        if not 0 <= n <= top:
            raise TrainerError(f"Wert muss zwischen 0 und {top} liegen")

    # ---------- Totems ----------
    def relics(self, p):
        ue, out = self.ue, [0] * len(RELICS)
        entries = ue.off(p.record, "RelicPossessNumArray", "Entries")
        for i in range(min(ue.i32(entries + 8) or 0, 64)):
            kind, num = struct.unpack("<B3xi", ue.read(ue.ptr(entries) + 8 * i, 8))
            if kind < len(out):
                out[kind] = num
        return out

    def set_relics(self, p, values):
        ue = self.ue
        for v in values:
            self._check(v, 9999)
        entries = ue.off(p.record, "RelicPossessNumArray", "Entries")
        num, cap = ue.i32(entries + 8), ue.i32(entries + 12)
        have = [struct.unpack("<B3xi", ue.read(ue.ptr(entries) + 8 * i, 8)) for i in range(num)]
        want = dict(enumerate(values))
        merged = [(k, want.pop(k, n)) for k, n in have] + [(k, n) for k, n in want.items() if n]
        addr = ue.ptr(entries)
        if len(merged) > cap:
            addr, cap = self._game_buffer(8 * 32), 32
        ue.write(addr, b"".join(struct.pack("<B3xi", k, n) for k, n in merged))
        ue.write(entries, struct.pack("<Qii", addr, len(merged), cap))
        self.inv.call(p.record, "OnRep_RelicNumArray")
        return "Totems gesetzt. Einlösen kannst du sie an der Statue der Kraft"

    def _game_buffer(self, size):
        """Speicher aus dem Allokator des Spiels: nur den darf es spaeter freigeben."""
        raw = self.inv.static("KismetStringLibrary", "LeftPad", SourceString=bytes(16), ChCount=size // 2)
        addr, _, cap = struct.unpack("<Qii", raw)
        if not addr or cap * 2 < size:
            raise CallError("Kein Spielspeicher erhalten")
        return addr

    def words(self, table, key):
        """Text zu einem Schluessel in der Sprache des Spiels, leer wenn es keinen gibt."""
        if "lower_" + table not in self._cache:
            self._cache["lower_" + table] = {k.lower(): row for k, row in self.table(table).items()}
        row = self._cache["lower_" + table].get(key.lower())
        text = self.ue.label(row).replace("\xa0", " ").strip() if row else ""
        return "" if UNNAMED.fullmatch(text) else text

    # ---------- Pal-Daten ----------
    def database(self):
        """{'species': [(Anzeige, ID)], 'passives': [(Anzeige, ID)], 'names': {id: Name}}"""
        if self._db:
            return self._db
        ue = self.ue
        monsters, names, species, innate = self.table("DT_PalMonsterParameter"), {}, [], set()
        col = lambda row, name: self.field("DT_PalMonsterParameter", row, name)
        for pid, row in monsters.items():
            key = ue.fname(col(row, "OverrideNameTextID"))
            name = self.words("DT_PalNameText_Common", key if key != "None" else "PAL_NAME_" + pid)
            if not name:
                continue
            names[pid.lower()] = name
            if ue.u8(col(row, "IsPal")) and not ue.u8(col(row, "IsBoss")) and ue.i32(col(row, "ZukanIndex")) > 0 \
                    and not pid.lower().startswith("quest_") and not pid.lower().endswith("_oilrig"):
                species.append((name, pid))
                innate |= {ue.fname(col(row, f"PassiveSkill{i}")) for i in range(1, 5)}
        double = {n for n, _ in species if sum(n == m for m, _ in species) > 1}
        species = sorted((Name(f"{n} ({p})" if n in double else n), p) for n, p in species)

        effects = self._enum("EPalPassiveSkillEffectType")
        passives, skills = [], {}
        rows = self.table("DT_PassiveSkill_Main")
        col = lambda row, name: self.field("DT_PassiveSkill_Main", row, name)
        for sid, row in rows.items():
            gettable = sid in innate or any(ue.u8(col(row, f)) for f in
                                            ("AddPal", "AddRarePal", "AddWorldTreePal", "AddMutationPal"))
            name = self.words("DT_SkillNameText_Common", "PASSIVE_" + sid)
            rank = ue.i32(col(row, "Rank"))
            if name:
                skills[sid] = name
            if not gettable or rank < 1 or not name:
                continue
            good = True
            for i in range(1, 5):
                kind = effects.get(ue.u8(col(row, f"EffectType{i}")), "")
                value = ue.f32(col(row, f"EffectValue{i}"))
                if value and (value < 0) != (kind in LOWER_IS_BETTER):
                    good = False
            if good or sid in USED:  # Profile benutzen auch welche mit einem kleinen Nachteil
                passives.append((rank, name, sid))
        passives.sort(key=lambda x: (-x[0], x[1]))
        self._db = {"species": species, "names": names, "skills": skills, "passives": [(f"{n}  (Rang {r})", s) for r, n, s in passives]}
        return self._db

    def pal_name(self, pid, unknown="Pal"):
        """Name einer Art, ein Alpha heisst wie seine Art."""
        pid, names = pid.lower(), self.database()["names"]
        return names.get(pid) or names.get(pid.removeprefix("boss_")) or unknown

    def _enum(self, name):
        return self.ue.enum(name)

    def pal_id(self, par):
        """Eindeutige ID eines Pals, bleibt auch im Spielstand gleich."""
        return self.ue.read(self.ue.off(par, "IndividualId", "InstanceId"), 16)

    def tame(self, par):
        """Gehoert der Pal jemandem? In der Basis loescht das Spiel den Besitzer, dann verraet ihn nur sein Platz."""
        return any(any(self.ue.read(self.ue.off(par, "SaveParameter", n), 16) or b"") for n in ("OwnerPlayerUId", "SlotId"))

    def owned(self, p):
        """Daten aller Pals, die der Spieler wirklich besitzt, auch die Arbeiter seiner Basen.

        Nach dem Freilassen bleiben die Daten im Speicher liegen, samt Besitzer. Massgeblich
        ist deshalb, ob der Pal noch in einem Platz (Team, Palbox, Lager) sitzt.
        """
        ue = self.ue
        seated = set()
        for slot in self.live("PalIndividualCharacterSlot"):
            handle = ue.ptr(ue.off(slot, "Handle"))
            if handle:
                seated.add(ue.read(ue.off(handle, "ID", "InstanceId"), 16))
        out = []
        camps = {ue.read(ue.off(box, "ID"), 16) for _, box in self.base_camps()}
        for par in self.live("PalIndividualCharacterParameter"):
            if (ue.read(ue.off(par, "SaveParameter", "OwnerPlayerUId"), 16) == p.uid or self.seat(par)[:16] in camps) \
                    and not ue.u8(ue.off(par, "SaveParameter", "IsPlayer")) and self.pal_id(par) in seated and ue.alive(par):
                out.append(par)
        return out

    def my_pals(self, p):
        ue, out, spawned = self.ue, [], self._spawned()
        for par in self.owned(p):
            at = lambda n: ue.off(par, "SaveParameter", n)
            pid = ue.fname(at("CharacterID"))
            if pid != "None":
                uid = self.pal_id(par)
                out.append({"par": par, "id": pid, "uid": uid, "spawned": uid.hex() in spawned, "name": self.pal_name(pid, pid),
                            "level": ue.u8(at("Level")), "stars": max(0, ue.u8(at("Rank")) - 1),
                            "souls": tuple(ue.u8(at(n)) for n in SOULS)})
        return sorted(out, key=lambda x: (x["name"], -x["level"], x["par"]))

    def _spawned(self, add=None, drop=None):
        """IDs der selbst erzeugten Pals, dauerhaft gespeichert."""
        ids = set(load(SPAWNED_FILE, []))
        if add or drop:
            ids = (ids | {add} if add else ids) - {drop}
            save(SPAWNED_FILE, sorted(ids), indent=1)
        return ids

    def save_world(self):
        """Kopiert den Spielstand der geladenen Welt nach backups, einmal je Welt und Sitzung. Ohne gepruefte Kopie gibt es einen Fehler."""
        world = self._text(self.inv.call(self.instance, "GetSelectedWorldSaveDirectoryName"))
        if world in self.saved:
            return
        folder = pathlib.Path(self._text(self.inv.static("KismetSystemLibrary", "GetProjectSavedDirectory"))) / "SaveGames"
        found = [d for d in folder.glob(f"*/{world}") if (d / "Level.sav").is_file()] if re.fullmatch("[0-9A-Fa-f]{32}", world) else []
        if not found:  # dort heissen die Welten anders, deshalb alles auf einmal
            found = [d for d in pathlib.Path(os.environ.get("LOCALAPPDATA", "")).glob(XBOX) if d.is_dir()]
        if len(found) != 1:
            raise TrainerError("Nicht gelöscht: Den Spielstand dieser Welt habe ich zum Sichern nicht gefunden")
        content = lambda d: {f.relative_to(d): f.read_bytes() for f in d.rglob("*") if f.is_file() and f.relative_to(d).parts[0] != "backup"}
        target = BACKUPS / time.strftime("vor_Loeschen_%Y-%m-%d_%H%M%S") / world
        for _ in range(4):  # speichert das Spiel gerade, passt die Kopie nicht zusammen
            try:
                shutil.copytree(found[0], target, ignore=shutil.ignore_patterns("backup"), dirs_exist_ok=True)
                if content(target) == content(found[0]):
                    self.saved.add(world)
                    return
            except OSError:
                pass
            time.sleep(0.5)
        shutil.rmtree(target.parent, ignore_errors=True)  # eine halbe Kopie waere schlimmer als keine
        raise TrainerError("Nicht gelöscht: Der Spielstand ließ sich vorher nicht sichern")

    def _text(self, raw):
        """Text, den eine Funktion des Spiels geliefert hat."""
        addr, size, _ = struct.unpack("<Qii", raw)
        return (self.ue.read(addr, 2 * size - 2) or b"").decode("utf-16le", "replace") if 1 < size < 1000 else ""

    def _place(self, p, par, uid):
        """(Platz, Basis oder 0) eines eigenen Pals, den man gefahrlos wegnehmen kann. Der am Pal gemerkte Platz ist manchmal
        veraltet, dort sitzt dann womoeglich ein anderer. Deshalb zaehlt nur, in welchem Platz er wirklich steckt."""
        ue = self.ue
        cid = lambda box: ue.read(ue.off(box, "ID"), 16)
        if not ue.alive(par) or not ue.isa(par, "PalIndividualCharacterParameter") or self.pal_id(par) != uid:
            raise TrainerError("Diesen Pal gibt es nicht mehr, bitte Liste neu laden")
        if not self.tame(par) or par not in self.owned(p):
            raise TrainerError("Dieser Pal gehört dir nicht oder nicht mehr, bitte Liste neu laden")
        if any(ue.read(ue.off(par, "SaveParameter", "MapObjectConcreteInstanceIdAssignedToExpedition"), 16)):
            raise TrainerError("Dieser Pal ist auf einer Expedition, warte bis er zurück ist")
        holder = self.first("PalOtomoHolderComponentBase", p.pc)
        team = cid(ue.ptr(ue.off(holder, "CharacterContainer"))) if holder else None
        camps = {cid(box): camp for camp, box in self.base_camps()}
        storage = cid(ue.ptr(ue.off(ue.ptr(ue.off(p.state, "PalStorage")), "TargetContainer")))
        slots = [s for s in self.live("PalIndividualCharacterSlot") if ue.ptr(ue.off(s, "Handle"))
                 and ue.read(ue.off(ue.ptr(ue.off(s, "Handle")), "ID", "InstanceId"), 16) == uid]
        if len(slots) != 1:
            raise TrainerError("Dieser Pal wechselt gerade den Platz, bitte gleich noch einmal")
        box, number = ue.read(ue.off(slots[0], "ContainerId"), 16), ue.read(ue.off(slots[0], "SlotIndex"), 4)
        if box in camps:
            return box + number, camps[box]
        if box not in (team, storage):
            raise TrainerError("Dieser Pal ist weder im Team noch in der Palbox oder Basis. Hol ihn erst in die Palbox")
        actor = ue.ptr(ue.off(par, "IndividualActor"))  # auch verstaute Pals haben eine Figur, nur eben inaktiv
        if ue.alive(actor) and ue.u8(ue.off(actor, "bIsPalActiveActor")) != 0:
            raise TrainerError("Dieser Pal ist gerade draußen. Steig ab und ruf ihn erst zurück")
        if box == team and (ue.i64(ue.off(par, "SaveParameter", "Hp")) or 0) <= 0:  # das Team wartet noch auf seine Wiederbelebung
            raise TrainerError("Dieser Pal ist kampfunfähig. Leg ihn erst in die Palbox")
        return box + number, 0

    def _fetch_worker(self, p, par, uid, slot, camp):
        """Holt einen Arbeiter aus der Basis in die Palbox, wie es das Menue tut. Liefert seinen neuen Platz."""
        ue, inv = self.ue, self.inv
        page = inv.call(ue.ptr(ue.off(p.state, "PalStorage")), "GetPageIndexExistEmptySlot", StartPageIndex=0)
        if page < 0:
            raise TrainerError("Deine Palbox ist voll. Arbeiter müssen vor dem Löschen erst dorthin")
        net = self.first("PalNetworkBaseCampComponent")
        inv.call(net, "RequestMoveWorkerToPalBox_ToServer", BaseCampId=ue.read(ue.off(camp, "ID"), 16), SlotId=slot, CurrentPage=page,
                 ByMapObjectInstanceId=ue.read(ue.off(camp, "OwnerMapObjectInstanceId"), 16))
        for _ in range(15):
            time.sleep(0.2)
            try:
                slot, camp = self._place(p, par, uid)
            except TrainerError:
                continue  # noch unterwegs
            if not camp:
                return slot
        raise TrainerError("Nicht gelöscht: Der Pal kam nicht aus der Basis in die Palbox")

    def delete_pal(self, p, par, uid, caught):
        """Loescht einen eigenen Pal fuer immer. uid und caught sind das, wonach der Nutzer gefragt wurde. Stimmt es nicht mehr, passiert nichts."""
        ue = self.ue
        self._place(p, par, uid)
        if caught == (uid.hex() in self._spawned()):
            raise TrainerError("Die Liste ist veraltet, bitte neu laden")
        net = self.first("PalNetworkCharacterContainerComponent")
        if not net:
            raise TrainerError("Netzwerk-Komponente nicht gefunden")
        name = self.pal_name(ue.fname(ue.off(par, "SaveParameter", "CharacterID")))
        if caught:
            self.save_world()
        slot, camp = self._place(p, par, uid)  # das Sichern hat gedauert
        if camp:
            slot = self._fetch_worker(p, par, uid, slot, camp)
        self.inv.call(net, "RequestEmptySlot_ToServer_Rep", SlotId=slot)
        time.sleep(0.3)
        if par in self.owned(p):
            raise TrainerError("Das Spiel hat den Pal nicht entfernt")
        if not caught:
            self._spawned(drop=uid.hex())
        return f"{name} gelöscht"

    def edit_pal(self, p, par, stars, souls):
        ue = self.ue
        if not 0 <= stars <= MAX_STARS:
            raise TrainerError(f"Sterne: 0 bis {MAX_STARS}")
        if any(not 0 <= s <= MAX_SOULS for s in souls):
            raise TrainerError(f"Seelen: 0 bis {MAX_SOULS} pro Wert")
        at = lambda n: ue.off(par, "SaveParameter", n)
        if not ue.alive(par) or not ue.isa(par, "PalIndividualCharacterParameter") \
                or par not in self.owned(p):
            raise TrainerError("Diesen Pal gibt es nicht mehr, bitte Liste neu laden")
        ue.w_u8(at("Rank"), stars + 1)
        ue.w_u16(at("RankUpExp"), 0)
        for name, value in zip(SOULS, souls):
            ue.w_u8(at(name), value)
        self.inv.call(par, "FullRecoveryHP")
        return f"Gespeichert: {stars} Sterne, Seelen {'/'.join(map(str, souls))}"

    def profile(self, name, pid):
        """Die bis zu vier Eigenschaften eines Profils, passend zur Art (darf fehlen)."""
        if name not in PROFILES:
            raise TrainerError(f"Das Profil {name} gibt es nicht")
        ue, pid = self.ue, (pid or "").lower()
        rows = {k.lower(): row for k, row in self.table("DT_PalMonsterParameter").items()} if pid else {}
        row = rows.get(pid) or rows.get(pid.removeprefix("boss_"))
        kinds = [ue.u8(self.field("DT_PalMonsterParameter", row, n)) for n in ("ElementType1", "ElementType2")] if row else []
        known = self.table("DT_PassiveSkill_Main")
        return [s for s in dict.fromkeys(wishes(name, [k for k in kinds if k])) if s in known][:4]

    def perfect_pal(self, p, par, name):
        """Macht einen eigenen Pal perfekt: Sterne, Seelen, Talente und die Eigenschaften des Profils."""
        self.edit_pal(p, par, MAX_STARS, (MAX_SOULS,) * 4)
        now = self._perfect(par, name)
        pal = self.pal_name(self.ue.fname(self.ue.off(par, "SaveParameter", "CharacterID")))
        return f"{pal} ist jetzt perfekt: {name}{now}"

    def _perfect(self, par, name):
        """Volle Talente und die Eigenschaften des Profils. Liefert einen Zusatz fuer die Meldung."""
        ue = self.ue
        at = lambda n: ue.off(par, "SaveParameter", n)
        wanted = [self.inv.fname(s) for s in self.profile(name, ue.fname(at("CharacterID")))]
        for talent in TALENTS:
            ue.w_u8(at(talent), 100)
        skills = bytearray(ue.read(at("PassiveSkillList"), 16))
        self._force_passives(skills, 0, wanted)
        ue.write(at("PassiveSkillList"), skills)
        now = self._refresh(par)
        self.inv.call(par, "FullRecoveryHP")
        return "" if now else ". Die Eigenschaften wirken erst, wenn er neu erscheint"

    def _refresh(self, par):
        """Eine Figur in der Welt rechnet mit einer eigenen Kopie der Eigenschaften und merkt nicht, wenn sich die Liste aendert.
        Steigt ein Pal einen Stern auf, baut das Spiel diese Kopie samt Partnerfaehigkeit neu auf. Genau das loesen wir hier aus."""
        ue = self.ue
        actor = ue.ptr(ue.off(par, "IndividualActor"))
        if not ue.alive(actor):
            return True  # keine Figur: die naechste liest die neue Liste
        comp = ue.ptr(ue.off(actor, "PassiveSkillComponent"))
        rank = ue.u8(ue.off(par, "SaveParameter", "Rank"))
        try:
            self.inv.call(comp, "OnUpdateCharacterRank", NowRank=rank, OldRank=rank)
        except CallError:
            return False
        return True

    def team_full(self, p):
        holder = self.first("PalOtomoHolderComponentBase", p.pc)
        return not holder or self.inv.call(holder, "IsFullMember")

    def base_camps(self):
        """[(Modell der Basis, Behaelter ihrer Arbeiter)]"""
        ue, out = self.ue, []
        for camp in ue.find_instances("PalBaseCampModel"):
            director = ue.ptr(ue.off(camp, "WorkerDirector"))
            box = ue.ptr(ue.off(director, "CharacterContainer")) if ue.alive(director) else 0
            if ue.alive(box):
                out.append((camp, box))
        return out

    def camp_level(self):
        """(Level, Arbeiterplaetze jeder Basis). Ohne Basis (0, [])."""
        camps = self.base_camps()
        level = self.ue.i32(self.ue.off(camps[0][0], "Level_InGuildProperty")) if camps else 0
        return level, [self.ue.i32(self.ue.off(box, "SlotArray") + 8) or 0 for _, box in camps]

    def set_camp_level(self, p, level):
        """Stuft alle Basen hoch, ohne die Aufgaben an der Palbox. Das Level steht in der Gilde. Beim Zurueckstufen loescht das Spiel
        die Pals auf ueberzaehligen Plaetzen. Einfach mehr Plaetze zu schaffen, geht auch nicht: beim naechsten Laden der Welt gilt
        wieder das Level, mit derselben Folge."""
        now, top = self.camp_level()[0], len(self.table("DT_BaseCampLevelData"))
        if not now:
            raise TrainerError("Du hast noch keine Basis. Stell zuerst eine Palbox auf")
        if not now < level <= top:
            raise TrainerError(f"Deine Basis hat Level {now}, hoch geht es bis {top}. Zurück geht nicht, dabei gingen Pals verloren")
        camps = [camp for camp, _ in self.base_camps()]
        owner = self.ue.read(self.ue.off(camps[0], "GroupIdBelongTo"), 16)
        for guild in self.ue.find_instances("PalGroupGuildBase"):
            if self.ue.read(self.ue.off(guild, "ID"), 16) == owner:
                self.ue.w_i32(self.ue.off(guild, "BaseCampLevel"), level)
                self.inv.call(guild, "OnRep_BaseCampLevel", OldValue=now)
                for camp in camps:
                    self.inv.call(camp, "ReflectLevel_InGuildProperty_Internal", NewLevel=level)
        now, places = self.camp_level()
        if now != level:
            raise TrainerError("Das Spiel hat das neue Level nicht angenommen")
        return f"Basis-Level {level}, Arbeiterplätze: {' und '.join(map(str, places))}"

    def seat(self, par):
        """Platz eines Pals: ID des Behaelters und Nummer darin."""
        return self.ue.read(self.ue.off(par, "SaveParameter", "SlotId"), 0x14)

    def send_to_base(self, p, par):
        """Schickt einen Pal aus Team oder Palbox zum Arbeiten in die naechste Basis mit einem freien Platz."""
        ue, inv = self.ue, self.inv
        camps = self.base_camps()
        if not camps:
            raise TrainerError("Du hast noch keine Basis. Stell zuerst eine Palbox auf")
        me = self.position(p.pawn)
        camps.sort(key=lambda c: math.dist(me, struct.unpack("<3d", ue.read(ue.off(c[0], "Transform", "Translation"), 24))))
        for camp, box in camps:
            if inv.call(box, "FindEmptySlot"):
                break
        else:
            raise TrainerError("In deiner Basis ist kein Arbeiterplatz frei")
        net = self.first("PalNetworkBaseCampComponent")
        target = ue.read(ue.off(box, "ID"), 16)
        inv.call(net, "RequestMoveCharacterToWorker_ToServer", BaseCampId=ue.read(ue.off(camp, "ID"), 16), SlotId=self.seat(par),
                 ToContainerId=target, ByMapObjectInstanceId=ue.read(ue.off(camp, "OwnerMapObjectInstanceId"), 16))
        for _ in range(20):
            if self.seat(par)[:16] == target:
                return
            time.sleep(0.1)
        raise TrainerError("Das Spiel hat den Pal nicht in die Basis gelassen")

    def spawn_pal(self, p, pid, level, passives, maxed, base=False):
        """Erzeugt einen eigenen Pal. Er kommt ins Team, ist das voll in die Palbox, und mit base gleich zum Arbeiten in die Basis."""
        ue, inv = self.ue, self.inv
        if base and not any(inv.call(box, "FindEmptySlot") for _, box in self.base_camps()):
            raise TrainerError("In deiner Basis ist kein Arbeiterplatz frei" if self.base_camps()
                               else "Du hast noch keine Basis. Stell zuerst eine Palbox auf")
        self._check_level(level)
        if len(set(passives)) != len(passives):
            raise TrainerError("Jede Eigenschaft nur einmal auswählen")
        holder = self.first("PalOtomoHolderComponentBase", p.pc)
        if not holder:
            raise TrainerError("Pal-Team nicht gefunden")
        full = inv.call(holder, "IsFullMember")
        r = inv.static("PalUtility", "GetInitializedCharacterSaveParemter_PassiveSkillList",
                       WorldContextObject=p.pawn, CharacterID=pid, UniqueNPCID="None", Level=level,
                       OwnerPlayerUId=p.uid, outParameter=bytes(self._out_size("outParameter")),
                       DisableRandomPassiveSkill=1, PassiveSkillList=[inv.fname(s) for s in passives], RarePalAble=0)
        if not r["ReturnValue"]:
            raise TrainerError("Das Spiel konnte diesen Pal nicht anlegen")
        save = bytearray(r["outParameter"])
        at = {k: v[0] for k, v in ue.props(ue.inner(ue.props(ue.cls(p.par))["SaveParameter"][1])).items()}
        for name in TALENTS:
            save[at[name]] = 100
        if maxed:
            save[at["Rank"]] = MAX_STARS + 1
            for name in SOULS:
                save[at[name]] = MAX_SOULS
        self._force_passives(save, at["PassiveSkillList"], [inv.fname(s) for s in passives])
        manager = self._manager(p)
        handle = inv.call(manager, "CreateIndividual", InitParameter=bytes(save), spawnCallback=bytes(16))
        par = inv.call(handle, "TryGetIndividualParameter") if handle else 0
        if not par:
            raise TrainerError("Das Spiel konnte diesen Pal nicht anlegen")
        if full:  # so verteilt das Spiel geschenkte Pals: ins Team oder in die Palbox
            inv.call(p.state, "OnCreatedGrantedIndividualHandle_ServerInternal", IndividualId=ue.read(ue.off(par, "IndividualId"), 32) + bytes(16))
        elif not inv.call(holder, "AddOtomoHandleToFreeSlot", Handle=handle):
            raise TrainerError("Pal konnte nicht ins Team gelegt werden")
        for _ in range(20):
            if any(self.seat(par)[:16]):
                break
            time.sleep(0.1)
        else:
            raise TrainerError("Für diesen Pal ist weder im Team noch in der Palbox Platz")
        self._spawned(add=self.pal_id(par).hex())
        inv.call(par, "FullRecoveryHP")
        name = f"{self.database()['names'].get(pid.lower(), pid)} (Level {level})"
        if base:
            self.send_to_base(p, par)
            return f"{name} arbeitet jetzt in deiner Basis"
        return f"{name} ist in deiner Palbox" if full else f"{name} ist in deinem Team"

    def _force_passives(self, save, offset, wanted):
        """Angeborene Eigenschaften der Art duerfen die ausgewaehlten nicht verdraengen."""
        addr, num, cap = struct.unpack_from("<Qii", save, offset)
        born = [self.ue.read(addr + 8 * i, 8) for i in range(num)]
        final = (wanted + [b for b in born if b not in wanted])[:4]
        if len(final) > cap:
            addr, cap = self._game_buffer(8 * 4), 4
        if final:
            self.ue.write(addr, b"".join(final))
        struct.pack_into("<Qii", save, offset, addr, len(final), cap)

    # ---------- Wilde Pals ----------
    def spawn_random(self, p, level, alpha=False, turn=0.0, calm=False, **where):
        """Ein wilder Pal irgendeiner Art. Nicht jede hat einen Alpha."""
        species = [pid for _, pid in self.database()["species"]]
        if alpha:
            known = {k.lower() for k in self.table("DT_PalMonsterParameter")}
            species = [pid for pid in species if "boss_" + pid.lower() in known]
        return self.spawn_wild(p, random.choice(species), min(level, self.top_level), alpha, turn, calm, **where)

    def spawn_wild(self, p, pid, level, alpha, turn=0.0, calm=False, far=None, up=100):
        """Setzt einen echten wilden Pal in Blickrichtung (turn = Grad daneben) zum Spieler, mit zufaelligen Talenten und Eigenschaften.
        calm: faengt von sich aus keinen Kampf an und laeuft auch nicht weg. far, up: Abstand und Hoehe in cm."""
        name = self.database()["names"].get(pid.lower(), pid)
        if alpha:
            pid = next((k for k in self.table("DT_PalMonsterParameter") if k.lower() == "boss_" + pid.lower()), None)
            if not pid:
                raise TrainerError(f"Von {name} gibt es keinen Alpha")
        self.summon(p, pid, name, level, self._brain("BP_MonsterAIController_Wild_C"), far or (1200 if alpha else 700), turn, calm, up)
        return f"{'Alpha ' if alpha else ''}{name} (Level {level}) steht {'friedlich' if calm else 'wild'} {'neben' if turn else 'vor'} dir"

    def summon(self, p, pid, name, level, brain, far=700, turn=0.0, calm=False, up=100, unique="None", task=0):
        """Setzt irgendeine Figur in die Welt: far cm weit weg, up cm hoch. brain = Klasse der KI, task = Klasse der Beschaeftigung
        eines Menschen. Liefert die Figur."""
        ue, inv = self.ue, self.inv
        self._check_level(level)
        self.tidy(p, 150)
        if len(self.guests) >= MAX_GUESTS:
            raise TrainerError(f"Höchstens {MAX_GUESTS} auf einmal, bitte erst welche entfernen")
        r = inv.static("PalUtility", "GetInitializedCharacterSaveParemter_PassiveSkillList", WorldContextObject=p.pawn, CharacterID=pid,
                       UniqueNPCID=unique, Level=level, OwnerPlayerUId=bytes(16), outParameter=bytes(self._out_size("outParameter")),
                       DisableRandomPassiveSkill=0, PassiveSkillList=[], RarePalAble=1)
        if not r["ReturnValue"]:
            raise TrainerError(f"Das Spiel konnte {name} nicht anlegen")
        x, y, z = self.position(p.pawn)
        yaw = self.facing(p) + turn
        where = bytearray(ue.size("NetworkActorSpawnParameters"))
        for name, kind, *values in (("SpawnLocation", "<3d", x + far * math.cos(math.radians(yaw)), y + far * math.sin(math.radians(yaw)), z + up),
                                    ("SpawnRotation", "<3d", 0, yaw + 180, 0), ("SpawnScale", "<3d", 1, 1, 1), ("ControllerClass", "<Q", brain),
                                    ("SpawnCollisionHandlingOverride", "<B", 1), ("bNeedAdjustToFloor", "<B", 1)):
            struct.pack_into(kind, where, ue.place("NetworkActorSpawnParameters", name), *values)
        manager = self._manager(p)
        handle = inv.call(manager, "SpawnNewCharacter", InitParameter=bytes(r["outParameter"]), SpawnParameter=bytes(where), spawnCallback=bytes(16))
        actor = 0
        for _ in range(60):  # die Figur wird erst geladen
            actor = actor or handle and inv.call(handle, "TryGetIndividualActor")
            if actor:
                break
            time.sleep(0.1)
        if not actor:
            if handle:
                self._despawn(manager, handle)
            raise TrainerError(f"{name} ließ sich hier nicht erzeugen")
        self.guests[handle] = self.pal_id(inv.call(handle, "TryGetIndividualParameter"))
        self._settle(actor, calm, task)
        if up > 500:  # das Spiel setzt jede neue Figur erst einmal auf den Boden
            x, y, z = self.position(actor)
            inv.call(actor, "K2_SetActorLocation", NewLocation=struct.pack("<3d", x, y, z + up), bSweep=0, bTeleport=1)
            inv.call(ue.ptr(ue.off(actor, "CharacterMovement")), "SetMovementMode", NewMovementMode=3, NewCustomMode=0)
        return actor

    def _settle(self, actor, calm, task=0):
        """Richtet Sinne, Revier und KI so ein, wie es sonst das Nest tut. Ohne das steht der Pal nur reglos da."""
        ue, inv, brain = self.ue, self.inv, 0
        for _ in range(20):
            brain = ue.ptr(ue.off(actor, "Controller"))
            if brain:
                break
            time.sleep(0.05)
        if not brain:
            raise TrainerError("Der Pal ist da, rührt sich aber nicht")
        home = struct.pack("<3d", *self.position(actor))
        if ue.isa(brain, "BP_NPCAIController_C"):  # Menschen
            if task:
                inv.call(brain, "OverrideDefaultAction", DefaultAction=task)
            inv.call(brain, "SetSpawnedInfo", SpawnerLoc=home, ReturnRadius=10000.0, Otomo="None")
            inv.call(brain, "SetupAI_BP")
        else:
            inv.call(brain, "Set Spawnd Info", SpawnerLoc=home, ReturnRadius=10000.0, WalkRadius=3000.0, ReturnRadiusRate_Combat=1.0,
                     LeashType=0, LeashRadius=0.0)
            inv.call(brain, "SetupBySpawner")
        if calm:
            table = ue.ptr(ue.off(ue.ptr(ue.off(brain, "PalAISensor")), "AIResponsePreset"))
            if table:
                self.calm = {t: name for t, name in self.calm.items() if ue.ident(t) == name} | {table: ue.ident(table)}
                ue.write(table + ue.layout.hidden("answers"), bytes(4))
        inv.call(brain, "SetActiveAI", Active=1)

    def wild_clear(self, p, radius=150):
        """Laesst alle wilden Pals im Umkreis verschwinden, ohne sie zu besiegen. Ihr Nest fuellt sich spaeter ganz normal wieder."""
        ue, manager, gone = self.ue, self._manager(p), 0
        for _, actor, _ in self.wild_actors(p, radius):
            handle = ue.ptr(ue.off(ue.ptr(ue.off(actor, "CharacterParameterComponent")), "IndividualHandle"))
            if handle and ue.alive(handle):
                self._despawn(manager, handle)
                self.guests.pop(handle, None)
                gone += 1
        return {0: "Hier ist kein wilder Pal", 1: "1 wilder Pal entfernt"}.get(gone, f"{gone} wilde Pals entfernt")

    def _manager(self, p):
        """Verwalter aller Figuren der Welt."""
        return self.inv.static("PalUtility", "GetCharacterManager", WorldContextObject=p.pawn)

    def _despawn(self, manager, handle):
        self.inv.call(manager, "DespawnCharacterByHandle", Handle=handle, spawnCallback=bytes(16))

    def _brain(self, name):
        """Klasse einer KI, zum Beispiel die wilder Pals."""
        ue = self.ue
        if not ue.alive(self._cache.get(name, 0)):
            found = [ue.cls(c) for c in ue.find_instances(name)] or [ue.find_object(name)]
            if not found[0]:
                raise TrainerError("Geht erst, wenn irgendwo ein wilder Pal in der Nähe ist")
            self._cache[name] = found[0]
        return self._cache[name]

    def tidy(self, p, beyond=0):
        """Entfernt selbst erzeugte Figuren, die weiter weg sind als beyond Meter. Gefangene gehoeren jetzt dem Spieler."""
        ue, inv, gone, manager = self.ue, self.inv, 0, 0
        me = self.position(p.pawn)
        for handle, uid in list(self.guests.items()):
            same = ue.alive(handle) and ue.isa(handle, "PalIndividualCharacterHandle") and ue.read(ue.off(handle, "ID", "InstanceId"), 16) == uid
            actor = same and inv.call(handle, "TryGetIndividualActor")
            par = actor and inv.call(handle, "TryGetIndividualParameter")
            if not par or self.tame(par) or (ue.i64(ue.off(par, "SaveParameter", "Hp")) or 0) <= 0:
                del self.guests[handle]  # besiegt, gefangen oder schon weg
            elif math.dist(self.position(actor), me) >= beyond * 100:
                manager = manager or self._manager(p)
                self._despawn(manager, handle)
                del self.guests[handle]
                gone += 1
        return {0: "Es ist keiner mehr da", 1: "1 Figur entfernt"}.get(gone, f"{gone} Figuren entfernt")

    def wild_actors(self, p, radius):
        """[(Entfernung in m, Figur, Daten)] aller lebenden wilden Pals im Umkreis."""
        ue, out = self.ue, []
        me = self.position(p.pawn)
        for actor in self.live("PalCharacter"):
            try:
                controller = ue.ptr(ue.off(actor, "Controller"))
                comp = ue.ptr(ue.off(actor, "CharacterParameterComponent"))
                par = ue.ptr(ue.off(comp, "IndividualParameter")) if comp else 0
                if not (controller and par and "MonsterAIController_Wild" in ue.name(ue.cls(controller))):
                    continue
                at = lambda n: ue.off(par, "SaveParameter", n)
                dist = math.dist(self.position(actor), me) / 100
                if not self.tame(par) and (ue.i64(at("Hp")) or 0) > 0 and dist <= radius:
                    out.append((dist, actor, par))
            except (KeyError, TypeError):
                continue  # gerade eben verschwunden
        return sorted(out)

    def facing(self, p):
        """Blickrichtung des Spielers in Grad."""
        return struct.unpack("<3d", self.ue.read(self.ue.off(p.pc, "ControlRotation"), 24))[1]

    def position(self, actor):
        root = self.ue.ptr(self.ue.off(actor, "RootComponent"))
        raw = self.ue.read(self.ue.off(root, "RelativeLocation"), 24) if root else None
        return struct.unpack("<3d", raw) if raw else (1e9, 1e9, 1e9)

    def wild_pals(self, p, radius=150):
        ue, skills, out = self.ue, self.database()["skills"], []
        for dist, actor, par in self.wild_actors(p, radius):
            at = lambda n: ue.off(par, "SaveParameter", n)
            pid = ue.fname(at("CharacterID"))
            name = ("Alpha " if pid.lower().startswith("boss_") else "") + self.pal_name(pid, pid)
            count = ue.i32(at("PassiveSkillList") + 8) or 0
            passives = [ue.fname(ue.ptr(at("PassiveSkillList")) + 8 * i) for i in range(min(count, 8))]
            out.append({"actor": actor, "name": name + (" ✦" if ue.u8(at("IsRarePal")) else ""),
                        "level": ue.u8(at("Level")), "dist": round(dist), "gender": {1: "♂", 2: "♀"}.get(ue.u8(at("Gender")), ""),
                        "talents": "/".join(str(ue.u8(at(n))) for n in ("Talent_HP", "Talent_Shot", "Talent_Defense")),
                        "passives": ", ".join(skills.get(x, x) for x in passives), "frozen": actor in self.frozen})
        return out

    def _wild(self, p, actor):
        """(Name, Daten, Controller) eines wilden Pals, den es noch gibt."""
        ue = self.ue
        for _, a, par in self.wild_actors(p, 1e6) if ue.alive(actor) else ():
            if a == actor:
                return self.pal_name(ue.fname(ue.off(par, "SaveParameter", "CharacterID"))), par, ue.ptr(ue.off(a, "Controller"))
        raise TrainerError("Dieser Pal ist nicht mehr da, bitte Liste neu laden")

    def wild_ride(self, p, actor):
        """Setzt den Spieler auf einen wilden Pal, ganz ohne Sattel."""
        inv = self.inv
        rider = self.first("PalRiderComponent", p.pawn)
        if not rider or inv.call(rider, "IsRiding"):
            raise TrainerError("Steig erst ab")
        name, _, controller = self._wild(p, actor)
        seat = self.first("PalRideMarkerComponent", actor)
        if not seat:
            raise TrainerError(f"Auf {name} kann man nicht reiten")
        if math.dist(self.position(actor), self.position(p.pawn)) > 500:
            try:
                self.wild_fetch(p, actor)
                time.sleep(0.6)
            except TrainerError:
                pass  # vor dir ist kein Platz: dann steigst du dort auf, wo er steht
        self.hold(actor, controller, True)  # sonst laeuft er seine eigenen Wege
        if not inv.call(rider, "Ride", Marker=seat, bIsSkipAnimation=0):
            self.hold(actor, controller, False)
            raise TrainerError(f"{name} lässt dich gerade nicht aufsteigen")
        return f"Du reitest auf {name}. Nach dem Absteigen bleibt er stehen, bis du ihn auftaust"

    def wild_fetch(self, p, actor):
        name, _, _ = self._wild(p, actor)
        x, y, z = self.position(p.pawn)
        yaw = math.radians(self.facing(p))
        spot = struct.pack("<3d", x + 400 * math.cos(yaw), y + 400 * math.sin(yaw), z + 60)  # 4 m in Blickrichtung
        back = struct.pack("<4d", 0, 0, math.sin((yaw + math.pi) / 2), math.cos((yaw + math.pi) / 2))
        if not self.inv.static("PalUtility", "Teleport", Target=actor, Location=spot, Rotation=back,
                               bNoCheck=0, bAroundCheck=1)["ReturnValue"]:
            raise TrainerError(f"Vor dir ist kein Platz für {name}")
        return f"{name} steht vor dir"

    def wild_freeze(self, p, actor):
        name, _, controller = self._wild(p, actor)
        stop = actor not in self.frozen
        self.hold(actor, controller, stop)
        return f"{name} {'ist eingefroren' if stop else 'bewegt sich wieder'}"

    def hold(self, actor, controller, stop):
        """KI anhalten oder weiterlaufen lassen. Ein schon begonnener Weg muss extra abgebrochen werden."""
        self.inv.call(controller, "SetActiveAI", Active=0 if stop else 1)
        if stop:
            self.inv.call(controller, "StopMovement")
            self.inv.call(self.ue.ptr(self.ue.off(actor, "ActionComponent")), "CancelAllAction")
        (self.frozen.add if stop else self.frozen.discard)(actor)
        (self.released.discard if stop else self.released.add)(actor)

    def wild_fight(self, p, actor):
        name, _, controller = self._wild(p, actor)
        if actor in self.frozen:
            self.wild_freeze(p, actor)
        self.inv.call(controller, "ForceBattleStartToTarget", TargetActor=p.pawn)
        return f"{name} greift dich an"

    def wild_perfect(self, p, actor, name):
        pal, par, _ = self._wild(p, actor)
        return f"{pal} ist jetzt perfekt: {name}{self._perfect(par, name)}"

    def wild_level(self, p, actor, level):
        name, par, _ = self._wild(p, actor)
        ue = self.ue
        self._check_level(level)
        ue.w_i64(ue.off(par, "SaveParameter", "Exp"),
                 self.inv.call(ue.find_instances("PalExpDatabase")[0], "GetTotalExp", Level=level, IsPlayer=0))
        ue.w_u8(ue.off(par, "SaveParameter", "Level"), level)
        self.inv.call(par, "FullRecoveryHP")
        return f"{name} ist jetzt Level {level}"

    def wild_catch(self, p, actor):
        name, par, _ = self._wild(p, actor)
        if self.inv.call(par, "IsUncapturable"):
            raise TrainerError(f"{name} lässt sich im Spiel nicht fangen")
        if actor in self.frozen:
            self.wild_freeze(p, actor)
        uid = self.pal_id(par)
        self.inv.static("PalUtility", "PalCaptureSuccess", AttackerPlayer=p.pawn, Monster=actor)
        for _ in range(20):
            time.sleep(0.15)
            if any(self.pal_id(x) == uid for x in self.owned(p)):
                return f"{name} gefangen"
        raise TrainerError(f"Das Spiel hat {name} nicht übernommen")

    # ---------- Welt ----------
    def scale_items(self, name, scale):
        """Setzt einen Zahlenwert aller Gegenstaende auf scale mal den Wert aus der Tabelle des Spiels."""
        ue = self.ue
        items = ue.off(self.single("PalStaticItemDataAsset"), "StaticItemDataMap")
        first, count, rows, at = ue.ptr(items), ue.i32(items + 8), self.table("DT_ItemDataTable"), None
        for i in range(count):
            item = ue.ptr(first + 24 * i + 8)
            row = rows.get(ue.fname(first + 24 * i)) if item else None
            if row:
                at = at or ue.off(item, name) - item
                ue.w_f32(item + at, ue.f32(self.field("DT_ItemDataTable", row, name)) * scale)

    def world_option(self, name):
        """(Adresse des benutzten Werts, Adresse der unveraenderten Kopie) einer Welt-Einstellung.

        Das Spiel liest den ersten Wert bei jeder Benutzung neu. In den Spielstand schreibt es ihn nur,
        wenn man die Welt-Einstellungen im Menue aendert, und dabei gilt die Kopie.
        """
        options = self.single("PalOptionSubsystem")
        return self.ue.off(options, "OptionWorldSettings", name), self.ue.off(options, "OptionWorldSettingsCache", name)

    def world_time(self):
        """(Tag, Stunde, Minute)"""
        minutes = (self.ue.i64(self.ue.off(self.single("PalGameStateInGame"), "WorldTime")) or 0) // 600_000_000
        return minutes // 1440, minutes // 60 % 24, minutes % 60

    def set_hour(self, p, hour):
        self.inv.call(self.single("PalTimeManager"), "SetGameTime_FixDay", NextHour=hour)
        return f"Es ist jetzt {hour} Uhr"

    # ---------- Gegenstaende ----------
    def items(self, p):
        """[(ID, Name, Art, Seltenheit)] aller Gegenstaende, die man im Spiel regulaer bekommt."""
        if "items" not in self._cache:
            ue, out = self.ue, []
            kinds = self._enum("EPalItemTypeA")
            col = lambda row, name: self.field("DT_ItemDataTable", row, name)
            for item, row in self.table("DT_ItemDataTable").items():
                key = ue.fname(col(row, "OverrideName"))
                name = self.words("DT_ItemNameText_Common", key if key != "None" else "ITEM_NAME_" + item)
                kind = ITEM_KINDS.get(kinds.get(ue.u8(col(row, "TypeA"))))
                if kind and name and ue.u8(col(row, "bLegalInGame")):
                    out.append((item, name, kind, RARITY[min(ue.i32(col(row, "Rarity")), 4)]))
            self._cache["items"] = sorted(out, key=lambda x: (x[1].lower(), RARITY.index(x[3]), x[0]))
        return self._cache["items"]

    def worn(self, p, item):
        """Wie oft hat der Spieler diesen Gegenstand angelegt?"""
        ue, found = self.ue, 0
        for kind, name in self._enum("EPalPlayerInventoryType").items():
            if name in ("WeaponLoadout", "PlayerEquipArmor"):
                box = self.inv.call(p.inventory, "TryGetContainerFromInventoryType", inventoryType=kind)["OutContainer"]
                found += sum(ue.fname(ue.off(slot, "ItemId", "StaticId")) == item for slot in ue.items(ue.off(box, "ItemSlotArray")))
        return found

    def give_item(self, p, item, count):
        name = next((x[1] for x in self.items(p) if x[0] == item), None)
        if not name or not 1 <= count <= 9999:
            raise TrainerError("Anzahl: 1 bis 9999")
        if self.ue.i32(self.field("DT_ItemDataTable", self.table("DT_ItemDataTable")[item], "MaxStackCount")) == 1 and count > 10:
            raise TrainerError(f"{name} ist nicht stapelbar, höchstens 10 auf einmal")
        have = lambda: self.inv.call(p.inventory, "CountItemNum", StaticItemId=item)["ReturnValue"]
        before, worn = have(), self.worn(p, item)
        self.inv.call(p.inventory, "AddItem_ServerInternal", StaticItemId=item, Count=count, IsAssignPassive=1, LogDelay=0.0, bNotifyLog=1)
        now = have()
        if now <= before and self.worn(p, item) > worn:  # Waffen und Ruestung landen direkt in einem freien Ausruestungsplatz
            return f"{count} × {name} erhalten und angelegt"
        if now < before + count:  # was nicht mehr hineinpasst, legt das Spiel vor die Figur
            return f"Dein Inventar ist voll, {before + count - now} × {name} liegt vor dir am Boden"
        return f"{now - before} × {name} erhalten, jetzt {now} im Inventar"

    # ---------- Teleport ----------
    def _own_places(self, places=None):
        """{Name: [x, y, z, Blickrichtung]}"""
        if places is not None:
            save(PLACES_FILE, places, indent=1, ensure_ascii=False)
            return places
        return load(PLACES_FILE, {})

    def here(self, p):
        return [round(v, 1) for v in (*self.position(p.pawn), self.facing(p) % 360)]

    def remember(self, p, name):
        name = name.strip()
        if not name:
            raise TrainerError("Bitte einen Namen für die Position eingeben")
        self._own_places({**self._own_places(), name: self.here(p)})
        return f"„{name}“ gemerkt"

    def forget(self, p, key):
        kind, _, name = key.partition(":")
        places = self._own_places()
        if kind != "own" or name not in places:
            raise TrainerError("Vergessen geht nur bei selbst gemerkten Positionen")
        del places[name]
        self._own_places(places)
        return f"„{name}“ vergessen"

    def places(self, p):
        """[(Schluessel, Name, Art, Entfernung in m, (x, y, z, Blickrichtung))], das Naechste zuerst."""
        ue, out, names = self.ue, [], self.database()["names"]
        me = self.position(p.pawn)
        add = lambda key, name, kind, x, y, z, yaw: out.append((key, name, kind, round(math.dist(me[:2], (x, y)) / 100), (x, y, z, yaw)))
        for name, spot in self._own_places().items():
            add("own:" + name, name, "Gemerkt", *spot)
        markers = ue.off(self.single("PalLocationManager"), "CustomMarkers")
        raw = ue.read(ue.ptr(markers), 0x38 * min(ue.i32(markers + 8) or 0, 500)) or b""
        used = ue.read(ue.ptr(markers + 0x20) or markers + 0x10, 64)  # TMap<Guid, (Vector, int)>: ein Bit pro belegtem Eintrag
        for i in range(len(raw) // 0x38):
            if used[i // 8] >> i % 8 & 1:
                x, y = struct.unpack_from("<2d", raw, i * 0x38 + 16)
                add("mark:" + raw[i * 0x38:i * 0x38 + 16].hex(), f"Marker {i + 1}", "Kartenmarker", x, y, None, 0)
        for point in ue.find_instances("PalLocationPointFastTravel"):
            pid = ue.fname(ue.off(point, "FastTravelPointID"))
            name = self.words("DT_MapRespawnPointInfoText", pid)
            if name:
                spot = struct.unpack("<3d", ue.read(ue.off(point, "Location"), 24))
                add("fast:" + pid, name, "Schnellreise", *spot, float(ue.i32(ue.off(point, "RotationZ"))))
        for key, row in self.table("DT_BossSpawnerLoactionData").items():
            col = lambda name: self.field("DT_BossSpawnerLoactionData", row, name)
            pal = names.get(ue.fname(col("CharacterID")).lower().removeprefix("boss_"))
            if pal:
                add("boss:" + key, f"{pal}  (Level {ue.i32(col('Level'))})", "Alpha-Pal", *struct.unpack("<3d", ue.read(col("Location"), 24)), 0)
        return sorted(out, key=lambda x: x[3])

    def travel(self, p, key):
        """Reist zu einem Ort aus places() oder mit 'back' zur Position vor dem letzten Teleport."""
        if key == "back":
            if not self.back:
                raise TrainerError("Du bist noch nirgendwohin gereist")
            name, spot = "der letzten Position", self.back
        else:
            name, spot = next(((x[1], x[4]) for x in self.places(p) if x[0] == key), (None, None))
            if not spot:
                raise TrainerError("Diesen Ort gibt es nicht mehr")
        if self.inv.static("PalUtility", "IsInsideStage", TargetActor=p.pawn):
            raise TrainerError("Aus einem Dungeon heraus geht das nicht, bitte erst hinausgehen")
        here = self.here(p)
        x, y, z, yaw = spot
        self._sync_teleport(p, x, y, 90000.0 if z is None else z + 100, yaw)
        if z is None:  # ein Kartenmarker hat keine Hoehe: ueber dem Ziel ankommen und den Boden suchen
            z = self.ground(p, x, y)
            if z is None:
                self._sync_teleport(p, *here)
                raise TrainerError("Unter dem Marker ist kein Boden, du bist wieder am alten Platz")
            self.inv.static("PalUtility", "Teleport", Target=p.pawn, Location=struct.pack("<3d", x, y, z + 100),
                            Rotation=struct.pack("<4d", 0, 0, 0, 1), bNoCheck=1, bAroundCheck=0)
        self.back = here
        return f"Angekommen: {name}"

    def _sync_teleport(self, p, x, y, z, yaw):
        """Fernteleport des Spiels: blendet aus, laedt die Gegend und blendet wieder ein."""
        comp = self.inv.call(p.state, "GetSyncTeleportComp")
        if self.inv.call(comp, "IsTeleporting"):
            raise TrainerError("Du reist gerade schon")
        half = math.radians(yaw) / 2
        self.inv.call(comp, "SyncTeleport", Parameter=struct.pack("<Q3d4d16x", 0, x, y, z, 0, 0, math.sin(half), math.cos(half)))
        for _ in range(300):
            time.sleep(0.1)
            if not self.inv.call(comp, "IsTeleporting"):
                break
        if math.dist(self.position(p.pawn)[:2], (x, y)) > 3000:
            raise TrainerError("Das Spiel hat den Teleport nicht ausgeführt")

    def ground(self, p, x, y, top=88000, bottom=-20000):
        """Hoehe des Bodens an einer geladenen Stelle, None wenn zwischen top und bottom keiner ist."""
        out = self.inv.static("KismetSystemLibrary", "LineTraceSingle", WorldContextObject=p.pawn, Start=struct.pack("<3d", x, y, top),
                              End=struct.pack("<3d", x, y, bottom), TraceChannel=0, bTraceComplex=0, bIgnoreSelf=1)
        if not out["ReturnValue"]:
            return None
        hit = self.ue.props(self.ue.find_object("HitResult"))["ImpactPoint"][0]
        return struct.unpack_from("<3d", out["OutHit"], hit)[2]

    def _out_size(self, name):
        cdo = self.ue.find_object("Default__PalUtility")
        params = self.inv.function(cdo, "GetInitializedCharacterSaveParemter_PassiveSkillList")[1]
        return next(p[3] for p in params if p[0] == name)
