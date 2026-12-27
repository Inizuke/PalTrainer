"""Zufall: Nester mit ausgewuerfelten Pal-Arten und Ueberraschungsbesuch.

Jedes Nest traegt eine eigene Liste, welche Arten dort auftauchen. Nur die wird umgeschrieben, die Welt-Einstellungen und der
Spielstand bleiben unberuehrt. Vorher merkt er sich die normale Liste jedes Nests. Sind beim Einschalten schon die meisten anders
als in der Vorlage ihrer Klasse, ist der Trainer vorher abgestuerzt, dann gilt die Vorlage. Sonst nicht, denn einzelne Nester
weichen auch von sich aus davon ab.
"""
import random
import time

from features import Feature
from game import MAX_GUESTS

NEST = "PalNPCSpawnerBase"
GROUP, TRIBE = "PalSpawnerGroupInfo", "PalSpawnerOneTribeInfo"  # eine Gruppe und darin eine Art, bei der ganz vorne steht, welche
NOBODY = bytes(8)
COMMON, RARE = 0, 1            # EPalSpawnedCharacterType: Bosse und Besonderes bleiben, wo sie sind


class Shuffle(Feature):
    key, label = "shuffle", "Zufällige Nester"
    hint = "Überall tauchen andere Arten auf, bei jedem Besuch neu gewürfelt. Bosse bleiben"
    interval, thread, scale = 1, "slow", "kind"
    CHOICES = (("Aus", None), ("Arten", "kind"), ("Arten + Level", "all"))

    def __init__(self):
        self.nests, self.normal = {}, {}

    def on(self, g, p):
        self.nests, self.normal, self.mode, self.models = {}, {}, None, {}
        same = [now == model for nest in self.mine(g) for now, model in zip(self.entries(g.ue, nest), self.model(g.ue, nest))]
        self.crashed = same.count(True) < len(same) / 2
        self.kinds = [g.inv.fname(pid) for _, pid in g.database()["species"]]
        self.top = g.top_level

    def tick(self, g, p):
        ue, nests = g.ue, self.mine(g)
        if self.scale != self.mode:
            self.nests, self.mode = {}, self.scale
        for nest in nests:
            busy = bool(ue.i32(ue.off(nest, "IndividualHandleList") + 8)) or bool(ue.u8(ue.off(nest, "IsLoading")))
            if self.nests.get(nest) is None or self.nests[nest] and not busy:  # neu entdeckt oder gerade leer geworden
                self.roll(g, nest)
                if not busy:
                    ue.w_u8(ue.off(nest, "bIsFixSpawnGroup"), 0)  # sonst kommt dieselbe Gruppe wieder
            self.nests[nest] = busy
        self.nests = {n: b for n, b in self.nests.items() if n in nests}
        if len(self.normal) > 3000:  # laengst weg: die Welt laedt Nester nach und wirft sie wieder hinaus
            here = {self.ident(ue, n) for n in nests}
            self.normal = {k: v for k, v in self.normal.items() if k in here}

    def off(self, g, p):
        ue = g.ue
        for nest in self.mine(g):
            normal, spots, changed = self.normal.get(self.ident(ue, nest), ()), list(self.tribes(ue, nest)), False
            for spot, entry in zip(spots, normal) if len(spots) == len(normal) else ():
                if ue.read(spot, ue.size(TRIBE)) != entry:
                    ue.write(spot, entry)
                    changed = True
            if changed and not ue.i32(ue.off(nest, "IndividualHandleList") + 8):
                ue.w_u8(ue.off(nest, "bIsFixSpawnGroup"), 0)
        self.nests, self.normal = {}, {}

    @staticmethod
    def ident(ue, nest):
        return nest, ue.raw_name(nest)  # der Name dazu: Adressen werden wiederverwendet

    def entries(self, ue, nest):
        return [ue.read(a, ue.size(TRIBE)) for a in self.tribes(ue, nest)]

    def model(self, ue, nest):
        """Normale Liste laut Vorlage der Klasse."""
        cls = ue.cls(nest)
        if cls not in self.models:
            original = ue.find_object("Default__" + ue.name(cls))
            self.models[cls] = self.entries(ue, original) if original else []
        return self.models[cls]

    def now(self, g, p):
        """Tauscht auch die Pals aus, die gerade schon herumlaufen."""
        if not self.nests:
            return "Schalte erst „Zufällige Nester“ ein"
        count = 0
        for nest in self.mine(g):
            if g.ue.i32(g.ue.off(nest, "IndividualHandleList") + 8):
                self.roll(g, nest)
                g.ue.w_u8(g.ue.off(nest, "bIsFixSpawnGroup"), 0)
                g.inv.call(nest, "SpawnRequest_ByOutside", IsDeleteAliveCharacter=1)
                count += 1
        return f"{count} Nester neu ausgewürfelt" if count != 1 else "1 Nest neu ausgewürfelt"

    @staticmethod
    def mine(g):
        """Gewoehnliche Nester. Die der Quests heissen auch so, muessen aber bleiben."""
        ue = g.ue
        return [n for n in g.live(NEST) if ue.isa(n, "BP_PalSpawner_Standard_C") and "Quest" not in ue.name(ue.cls(n))
                and ue.u8(ue.off(n, "SpawnerType")) in (COMMON, RARE)]

    @staticmethod
    def tribes(ue, nest):
        """Adressen aller Eintraege, die eine Pal-Art haben koennen."""
        groups = ue.off(nest, "SpawnGroupList")
        first, count = ue.ptr(groups), ue.i32(groups + 8)
        for i in range(min(count, 100)):
            kinds = first + ue.size(GROUP) * i + ue.place(GROUP, "PalList")
            for k in range(min(ue.i32(kinds + 8), 20)):
                yield ue.ptr(kinds) + ue.size(TRIBE) * k

    def roll(self, g, nest):
        ue = g.ue
        key = self.ident(ue, nest)
        if key not in self.normal:
            self.normal[key] = self.model(ue, nest) if self.crashed else self.entries(ue, nest)
        for spot in self.tribes(ue, nest):
            if ue.read(spot, 8) == NOBODY:
                continue  # hier stehen Menschen
            ue.write(spot, random.choice(self.kinds))
            if self.scale == "all":
                level = random.randint(1, self.top)
                for name in ("Level", "Level_Max"):
                    ue.w_i32(spot + ue.place(TRIBE, name), level)


class Visitor(Feature):
    key, label = "visitor", "Überraschungsbesuch"
    hint = "Ein zufälliger Pal, etwa auf deinem Level, taucht auf. Er ist friedlich, bis du ihn angreifst"
    interval, thread, scale = 1, "slow", 300
    CHOICES = (("Aus", None), ("Alle 5 min", 300), ("Jede Minute", 60), ("Alle 15 s", 15))
    ALPHA = 0.12  # so oft ist es ein Alpha

    def on(self, g, p):
        self.last = time.monotonic() - 1e6  # der erste kommt gleich

    def tick(self, g, p):
        if time.monotonic() - self.last < self.scale:
            return
        self.last = time.monotonic()
        g.tidy(p, 150)
        if len(g.guests) < MAX_GUESTS:
            level = g.stats(p)["level"] + random.randint(-3, 3)
            g.spawn_random(p, max(1, level), random.random() < self.ALPHA, random.uniform(-180, 180), calm=True)
