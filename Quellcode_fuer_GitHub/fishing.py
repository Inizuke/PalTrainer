"""Angeln: hilft bei Anhieb und Kampf oder angelt ganz allein.

Das Spiel hat fuer alle Angeln einen gemeinsamen Satz Werte (Suchradius, Wartezeit, Balkengroesse). Die werden groesser gestellt,
den Rest macht der Trainer wie ein Spieler: zielen, werfen, beim Biss die Taste druecken, die Fangszene wegdruecken.
"""
import math
import random
import struct
import time

from features import Feature
from game import TrainerError

IDLE, AIM, WAIT, SHOW = 0, 1, 4, 8  # EPalFishingRodState: nichts, Zielen, Schwimmer liegt, Fang wird gezeigt
VALUES = {"OverrideSearchAreaRate": 40, "OverrideSearchProbability": 100, "CheckFishPickInterval": 0.3,  # Fische kommen von weiter her
          "SinkWaitMinTime": 0.4, "SinkWaitMaxTime": 1, "HitBarDefaultSize": 100, "SuccessFightCatchAmount": 400}
REACH, THROW = 30, 40          # m, so weit entfernte Fische werden versucht, und so weit reicht jetzt die Angel (sonst 15 m)
GRID = [(a, b) for a in (0, -0.6, 0.6) for b in (0, -0.6, 0.6)]  # Ersatzziele in der Angelstelle, falls das Ufer die Fische verdeckt
RAISE, TRY, PATIENCE = 0.5, 0.3, 30  # Sekunden: Angel heben, je Ziel zielen, ohne Biss warten
SCENE = 1.2                    # so lange ist der Fang zu sehen
PAUSE = 1.0                    # Sekunden zwischen zwei Wuerfen
BAITS, PLAIN = "DT_FishingBaitItem", "FishingBait_1"


class Fishing(Feature):
    key, label, thread, interval = "fish", "Angeln", "fish", 0.03
    hint = "Helfen: Anhieb und Kampf gehen von allein. Komplett: wirft auch selbst aus"
    CHOICES = (("Aus", None), ("Helfen", "help"), ("Komplett", "all"))
    scale = "help"

    def on(self, g, p):
        ue = g.ue
        self.line, self.scene = g.first("PalFishingComponent", p.pawn), g.first("PalCutsceneComponent", p.pc)
        self.doer, self.net = ue.ptr(ue.off(p.pawn, "ActionComponent")), ue.find_instances("PalNetworkFishingComponent")[0]
        manager = ue.ptr(ue.off(p.pc, "PlayerCameraManager"))
        self.eye, self.view = ue.off(manager, "CameraCachePrivate", "POV", "Location"), ue.off(manager, "ViewTarget", "Target")
        self.look, self.speed = ue.off(p.pc, "ControlRotation"), ue.off(p.move, "Velocity")
        self.state, self.since, self.next, self.module, self.last, self.spot = IDLE, time.monotonic(), 0, 0, None, 0
        self.hooked = self.shown = self.aiming = False
        self.values(g, p, VALUES)

    def off(self, g, p):
        self.values(g, p, {})
        rod, _ = g.held_weapon(p)
        if rod and g.ue.isa(rod, "BP_FishingRodBase_C"):
            self.reach(g, rod, g.ue.f32(g.ue.off(rod, "FishingRodParameter", "FishingMaxDistance")))
        if getattr(self, "aiming", False):
            if self.state == WAIT:
                self.reel_in(g)
            self.lower(g, p)

    @staticmethod
    def values(g, p, changes):
        """Schreibt die normalen Werte des Spiels mit unseren Aenderungen."""
        ue = g.ue
        system = g.inv.static("PalUtility", "GetFishingSystem", WorldContextObject=p.pawn)
        if system:
            normal = ue.read(ue.off(ue.find_object("Default__BP_PalFishingSystem_C"), "CatchBattleParameter"), ue.size("PalFishingCatchBattleParameter"))
            start, new = ue.off(system, "CatchBattleParameter"), bytearray(normal)
            for name, value in changes.items():
                struct.pack_into("<f", new, ue.off(system, "CatchBattleParameter", name) - start, value)
            ue.write(start, new)

    @staticmethod
    def reach(g, rod, cm):
        module = g.ue.ptr(g.ue.off(rod, "FishingRodModule"))
        at = module + g.ue.layout.hidden("rod_reach")  # Kopie von FishingMaxDistance
        if module and 500 <= g.ue.f32(at) <= 10000:
            g.ue.w_f32(at, cm)

    # ---------- Ablauf ----------
    def tick(self, g, p):
        ue = g.ue
        rod, _ = g.held_weapon(p)
        if not rod or not ue.isa(rod, "BP_FishingRodBase_C"):
            self.state, self.aiming = IDLE, False
            return
        now, module = time.monotonic(), ue.ptr(ue.off(self.line, "FishingRodModule"))
        if module != self.module:
            self.reach(g, rod, THROW * 100)
            self.module = module
        state = ue.u8(ue.off(module, "FishingRodState")) if module else IDLE
        busy = ue.u8(ue.off(self.line, "IsFishingFlag")) or ue.ptr(ue.off(self.doer, "CurrentAction"))
        if state != self.state:
            if state in (IDLE, AIM):
                self.next = now + PAUSE
            self.state, self.since, self.hooked, self.shown = state, now, False, False
        if state == WAIT and now - self.since > 0.5 and not ue.i32(ue.off(self.line, "CurrentBaitItemInfoList") + 8):
            raise TrainerError("Ohne Köder beißt nichts an")
        if ue.u8(ue.off(self.line, "bIsHitInputAccepting")):
            if not self.hooked:
                self.hooked = True
                g.inv.call(self.line, "OnPressedFishingButton")
                time.sleep(0.05)
                g.inv.call(self.line, "OnReleasedFishingButton")
        elif state == SHOW:
            self.skip(g, now)
        elif self.scale == "all":
            if state == WAIT and (now - self.since > PATIENCE or now - self.since > 2 and not self.fish(ue, self.spot)):
                self.reel_in(g)
            elif self.aiming and state in (IDLE, AIM) and not busy:
                self.lower(g, p)
            elif state == IDLE and not busy:
                view = ue.ptr(self.view)
                if ue.name(ue.cls(view)) == "CameraActor":  # das Spiel zielt von der Kamera aus
                    raise TrainerError("Solange die freie Kamera an ist, werfe ich nicht neu aus")
                if now >= self.next and view == p.pawn and math.hypot(*struct.unpack("<3d", ue.read(self.speed, 24))) < 5:
                    self.next = time.monotonic() + PAUSE
                    self.cast(g, p, rod)

    def skip(self, g, now):
        """Drueckt die Fangszene weg, so wie es sonst der Spieler tut."""
        if not self.shown and g.inv.call(self.scene, "IsPlayingCutscene"):
            self.shown, self.since = True, now
        elif self.shown and now - self.since > SCENE:
            self.since = now
            g.inv.call(self.scene, "StopCutscene")

    def reel_in(self, g):
        action = g.ue.ptr(g.ue.off(self.doer, "CurrentAction"))
        if action and g.ue.isa(action, "BP_Action_Fishing_C"):
            g.inv.call(action, "OnCancelFishing")
            time.sleep(0.5)
            g.inv.call(self.net, "EndFishing_ToServer")
        self.since = time.monotonic()

    # ---------- Auswerfen ----------
    def cast(self, g, p, rod):
        ue, inv = g.ue, g.inv
        if not any(inv.call(p.inventory, "CountItemNum", StaticItemId=b)["ReturnValue"] for b in g.table("DT_FishingBaitItem")):
            raise TrainerError("Kein Köder im Inventar. Auf der Seite Gegenstände bekommst du welche, zum Beispiel mit der Suche nach Köder")
        targets = self.targets(g, p)
        ready, spot = [ue.off(rod, n) for n in ("CanFishingFlag", "IsVisibleReticle")], ue.off(ue.ptr(ue.off(rod, "FishingRodModule")), "TargetSpot")
        self.aiming = True
        self.aim(g, targets[0])
        inv.call(p.shooter, "StartAim")
        start = time.monotonic()
        for target in targets:
            begin = time.monotonic()
            while time.monotonic() < max(begin + TRY, start + RAISE):
                self.aim(g, target)
                time.sleep(0.02)
                if time.monotonic() > max(begin + 0.1, start + RAISE - 0.1) and ue.ptr(spot) and all(ue.u8(a) for a in ready):
                    self.last, self.spot = target, ue.ptr(spot)
                    return self.throw(g, p)
        self.last = None
        self.lower(g, p)
        raise TrainerError("Von hier aus komme ich nicht ans Wasser. Stell dich so, dass du freie Sicht auf die Fische hast")

    def throw(self, g, p):
        g.inv.call(p.shooter, "PullTrigger")
        start, flying = time.monotonic(), g.ue.off(self.line, "IsFishingFlag")
        while not g.ue.u8(flying):
            if time.monotonic() - start > 2:
                return self.lower(g, p)
            time.sleep(0.02)

    def targets(self, g, p):
        """Punkte im Wasser, das beste Ziel zuerst. Der Schwimmer muss nur in der Angelstelle liegen, die Fische kommen von allein.
        Leere Angelstellen fuellen sich sofort statt nach 15 bis 60 Minuten."""
        ue, me, fish, spare = g.ue, g.position(p.pawn), [], []
        for spot in g.live("PalFishingSpotArea"):
            box = ue.ptr(ue.off(spot, "SpotAreaVolume"))
            _, _, z, w, x, y, level, _, sx, sy, _, _ = struct.unpack("<12d", ue.read(box + ue.layout.transform, 96))
            if math.dist((x, y), me[:2]) > 100 * (REACH + 10):
                continue
            here = [g.position(f)[:2] + (level,) for f in self.fish(ue, spot)]
            if not here:
                self.refill(g, spot)
                continue
            fish += here
            ex, ey, _ = struct.unpack("<3d", ue.read(ue.off(box, "BoxExtent"), 24))
            c, s = 1 - 2 * z * z, 2 * z * w
            for a, b in GRID:
                a, b = a * ex * sx, b * ey * sy
                spare.append((x + a * c - b * s, y + a * s + b * c, level))
        far = lambda t: math.dist(t[:2], me[:2])
        spare.sort(key=lambda t: min(math.dist(t, f) for f in fish))
        found = [t for t in sorted(fish, key=far) + spare if far(t) <= REACH * 100]
        if self.last and any(math.dist(self.last, f) < 1500 for f in fish) and far(self.last) <= REACH * 100:
            found.insert(0, self.last)  # was zuletzt ging, geht meistens wieder
        if not found:
            raise TrainerError("Keine Fische in Reichweite. Geh an eine Angelstelle, leere füllen sich gleich wieder")
        return found

    @staticmethod
    def fish(ue, spot):
        return [f for f in ue.items(ue.off(spot, "FishShadowList")) if f and ue.alive(f)] if ue.alive(spot) else []

    @staticmethod
    def refill(g, spot):
        ue = g.ue
        for model in ue.find_instances("PalFishingSpotAreaModel"):
            if ue.ptr(ue.off(model, "SpotAreaActor")) == spot and ue.f32(ue.off(model, "RespawnTimeFinish")) > 0:
                ue.w_f32(ue.off(model, "RespawnTimeElapsed"), ue.f32(ue.off(model, "RespawnTimeFinish")))

    def aim(self, g, target):
        d = [a - b for a, b in zip(target, struct.unpack("<3d", g.ue.read(self.eye, 24)))]
        g.ue.write(self.look, struct.pack("<2d", math.degrees(math.atan2(d[2], math.hypot(d[0], d[1]))), math.degrees(math.atan2(d[1], d[0]))))

    def lower(self, g, p):
        self.aiming = False
        g.inv.call(p.shooter, "EndAim", bAllEndAim=1)


# ---------------------------------------------------------------- Koeder
class EndlessBait(Feature):
    key, label, interval = "endlessbait", "Köder gehen nie aus", 0.5
    hint = "Legt mit der Angel in der Hand den nächsten Köder nach, sobald er fehlt"
    active = False

    def on(self, g, p):
        EndlessBait.active = True

    def off(self, g, p):
        EndlessBait.active = False

    def tick(self, g, p):
        rod, _ = g.held_weapon(p)
        if Bait.active or not rod or not g.ue.isa(rod, "BP_FishingRodBase_C"):
            return  # Bait legt selbst nach, was es als Naechstes braucht
        used = g.ue.fname(g.ue.off(line(g, p), "UsedBaitItemId"))
        restock(g, p, used if used in g.table(BAITS) else PLAIN)


class Bait(Feature):
    key, label, interval = "bait", "Köder-Auswahl", 0.1
    hint = "Zufall: bei jedem Wurf ein anderer. Bester: der mit der meisten Zusatzbeute"
    CHOICES = (("Selbst wählen", None), ("Zufall", "random"), ("Bester", "best"))
    scale, active = "random", False

    def on(self, g, p):
        Bait.active = True
        self.line, self.state, self.next = line(g, p), IDLE, None
        col = lambda row: g.ue.f32(g.field(BAITS, row, "ItemLotteryAddDropPercent"))
        self.kinds = {name: col(row) for name, row in g.table(BAITS).items()}

    def off(self, g, p):
        Bait.active = False

    def tick(self, g, p):
        ue = g.ue
        rod, _ = g.held_weapon(p)
        module = ue.ptr(ue.off(self.line, "FishingRodModule"))
        if not rod or not module or not ue.isa(rod, "BP_FishingRodBase_C"):
            self.state = IDLE
            return
        state = ue.u8(ue.off(module, "FishingRodState"))
        if state == IDLE and (self.next is None or self.scale == "best"):
            self.next = self.choose(g, p)
        elif state == AIM and self.state != AIM and not self.take(g):
            return  # die Liste der Koeder ist noch nicht da, gleich noch einmal
        elif state == WAIT:
            self.next = None
        self.state = state

    def choose(self, g, p):
        """Mit endlosen Koedern kommt jede Sorte dran, sonst nur, was im Inventar liegt."""
        have = list(self.kinds) if EndlessBait.active else [k for k in self.kinds if owned(g, p, k)]
        if not have:
            return None
        pick = max(have, key=self.kinds.get) if self.scale == "best" else random.choice(have)
        if EndlessBait.active:
            restock(g, p, pick)
        return pick

    def take(self, g):
        """Beim Zielen legt das Spiel die Liste der Koeder an, dann steckt der gewuenschte auf den Haken."""
        ue, items = g.ue, on_offer(g.ue, self.line)
        if not items:
            return False
        if self.next in items:
            ue.w_i32(ue.off(self.line, "SelectedBaitIndex"), items.index(self.next))
            ue.write(ue.off(self.line, "SelectedBaitItemId"), g.inv.fname(self.next))
        return True


def line(g, p):
    found = g.first("PalFishingComponent", p.pawn)
    if not found:
        raise TrainerError("Angelschnur nicht gefunden")
    return found


def on_offer(ue, owner):
    """Koeder, die gerade zur Wahl stehen."""
    items, step = ue.off(owner, "CurrentBaitItemInfoList"), ue.size("PalStaticItemIdAndNum")
    return [ue.fname(ue.ptr(items) + step * i) for i in range(min(ue.i32(items + 8), 50))]


def owned(g, p, bait):
    return g.inv.call(p.inventory, "CountItemNum", StaticItemId=bait)["ReturnValue"]


def restock(g, p, bait):
    if not owned(g, p, bait):
        g.inv.call(p.inventory, "AddItem_ServerInternal", StaticItemId=bait, Count=1, IsAssignPassive=1, LogDelay=0.0, bNotifyLog=0)
