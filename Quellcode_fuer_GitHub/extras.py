"""Shows: Pal-Arena, Pal-Rennen, Ueberlebenskampf, Schatzsuche, Karussell, Rattenfaenger, Feuerwerk, Kampfmusik und Kino-Modus."""
import math
import random
import struct
import time
import uuid

from features import FLAG, Feature, taken
from game import MAX_GUESTS, TrainerError
from icons import held
from invoker import CallError
from lang import tr
from powers import FALLING, FLYING, GONE, vec

RUN, WALK = 2, 1                                 # EPalMovementSpeedType
WILD = "BP_MonsterAIController_Wild_C"


# ---------------------------------------------------------------- Bausteine
def announce(g, p, text):
    """Schreibt eine Zeile ins Spiel selbst, denn beim Zuschauen ist der Trainer meist ausgeblendet."""
    data = tr(text)[:200].encode("utf-16-le") + bytes(2)
    if "note" not in g._cache:
        g._cache["note"] = g.ue.pm.allocate(1024)   # das Spiel kopiert den Text, der Platz bleibt fuer den naechsten
    at, size = g._cache["note"], len(data) // 2
    g.ue.write(at, data)
    g.inv.static("PalUtility", "SendSystemAnnounce", WorldContextObject=p.pawn, Message=struct.pack("<Qii", at, size, size))


def view(ue, p):
    """Blickrichtung in Grad, nur links/rechts."""
    return struct.unpack("<3d", ue.read(ue.off(p.pc, "ControlRotation"), 24))[1]


def go(g, brain, goal, straight=False):
    """Laesst eine Figur loslaufen: auf dem Wegenetz oder schnurgerade, und wenn das eine nicht geht, dann das andere."""
    for path in ((0, 1) if straight else (1, 0)):
        out = g.inv.call(brain, "MoveToLocation", Dest=vec(*goal), AcceptanceRadius=80.0, bStopOnOverlap=0, bUsePathfinding=path,
                         bProjectDestinationToNavigation=path, bCanStrafe=0, FilterClass=0, bAllowPartialPath=1)
        if out["ReturnValue"]:
            return True
    return False


def group_at(g, p):
    """Abstand der Gruppennummer in den Werten einer Figur. Wilde Pals mit gleicher Nummer sind fuer das Spiel Freunde, und ab Werk haben alle
    die Null. Das Feld hat keinen Namen, deshalb suchen wir im Spieler nach der Nummer seiner Gilde."""
    if "group" not in g._cache:
        par = g.ue.ptr(g.ue.off(g.ue.ptr(g.ue.off(p.pawn, "CharacterParameterComponent")), "IndividualParameter"))
        guild, size = g.inv.call(par, "GetGroupId"), g.ue.size("PalIndividualCharacterParameter")
        at = g.ue.read(par, size).find(guild) if any(guild) else -1
        if at < 0:
            raise TrainerError("Die Teams lassen sich in deiner Spielversion nicht trennen")
        g._cache["group"] = at
    return g._cache["group"]


def dismiss(g, p, handles):
    """Laesst nur diese selbst erzeugten Figuren verschwinden. Gefangene gehoeren jetzt dem Spieler, Besiegte raeumt das Spiel weg."""
    ue, inv, manager = g.ue, g.inv, 0
    for handle in handles:
        uid = g.guests.pop(handle, None)
        if not uid or not ue.alive(handle) or not ue.isa(handle, "PalIndividualCharacterHandle") \
                or ue.read(ue.off(handle, "ID", "InstanceId"), 16) != uid or not inv.call(handle, "TryGetIndividualActor"):
            continue
        par = inv.call(handle, "TryGetIndividualParameter")
        if par and not g.tame(par) and (ue.i64(ue.off(par, "SaveParameter", "Hp")) or 0) > 0:
            manager = manager or inv.static("PalUtility", "GetCharacterManager", WorldContextObject=p.pawn)
            inv.call(manager, "DespawnCharacterByHandle", Handle=handle, spawnCallback=bytes(16))


class Star:
    """Eine Figur, die gerade in einer Show mitmacht."""

    def __init__(self, g, actor, name="", handle=0):
        ue = g.ue
        get = lambda o, n: ue.ptr(ue.off(o, n))
        self.actor, self.name, self.handle, self.id = actor, name, handle, ue.ident(actor)
        self.brain, self.move = get(actor, "Controller"), get(actor, "CharacterMovement")
        self.par = get(get(actor, "CharacterParameterComponent"), "IndividualParameter")
        self.parts = tuple((o, ue.ident(o)) for o in (actor, self.brain, self.move, self.par))
        self.loose = actor in g.released     # hat der Spieler ihn einzeln aufgetaut? Das soll danach noch gelten
        taken.add(actor)

    def here(self, g):
        """Gibt es sie noch, und ist es noch dieselbe? Das Spiel vergibt Adressen neu."""
        return all(g.ue.alive(o) and g.ue.ident(o) == name for o, name in self.parts)

    def hp(self, g):
        return max(g.ue.i64(g.ue.off(self.par, "SaveParameter", "Hp")) or 0, 0) if self.here(g) else 0

    def fit(self, g):
        """Lebt, ist da und gehoert niemandem."""
        return self.hp(g) > 0 and not g.tame(self.par)

    def rate(self, g, value):
        g.inv.call(self.move, "SetWalkSpeedMultiplier", flagName=FLAG, Speed=value)

    def gait(self, g, kind):
        """Schritt oder Lauf: so stellt es auch die KI des Spiels ein."""
        legs = g.inv.call(self.brain, "GetAIActionComponent")
        if legs:
            g.inv.call(legs, "SetWalkSpeed_ForAIAction", MoveSpeedType=kind)

    def free(self, g):
        """Darf wieder tun, was sie will."""
        taken.discard(self.actor)
        g.frozen.discard(self.actor)
        if self.hp(g) > 0:
            g.hold(self.actor, self.brain, False)
            if not self.loose:
                g.released.discard(self.actor)


# ---------------------------------------------------------------- Effekte
EFFECTS = "/Game/Pal/Effect/"
TREE, BLAST = EFFECTS + "Common/Axe/NS_", "/Game/Others/Realistic_Starter_VFX_Pack_Niagara/Niagara/Explosion/NS_Explosion_Big_"
BANG = "/Game/Pal/Sound/Events/SE/Common/Explosion/AKE_General_Explosion"
STYLES = {   # {Effekt: Groesse}, Entfernung (m), Hoehe (m), Knall. Kein Effekt darf nachts mehr als ein Viertel des Bildes weiss machen
    "bunt": ({EFFECTS + path: size for path, size in {
        "Skill/LotusDragon/NS_UniqueSkill_LotusDragon_LotusBloom_Explosion": 1.2, "Skill/Mothman/GiantSpore/NS_UniqueSkill_Mothman_GiantSpore_Explosion": 1.3,
        "Skill/KingWhale/CreepingBubble/NS_CommonSkill_CreepingBubble_Explosion": 1.5, "Skill/HydroPump/NS_CommonSkill_HydroPump_Explosion": 2,
        "Skill/IcicleThrow/NS_CommonSkill_IcicleThrow_Impact": 2, "Skill/LilyQueen/SelfHeal/NS_UniqueSkill_LilyQueen_SelfHeal_Burst": 2.5,
        "Skill/DarkMechaDragon/WarpCommet/NS_UniqueSkill_DarkMechaDragon_WarpComet_Warp_Explosion": 2.5, "CoopSkill/ElecExplosion/NS_CoopSkill_ElecExplosion": 2.5,
        "Skill/GhostDragon/PhosphorousBeam/NS_UniqueSkill_GhostDragon_PhosphorousBeam_Explosion": 4, "CoopSkill/FlamedExplosion/NS_CoopSkill_FlamedExplosion": 4,
        "Skill/Inferno/NS_CommonSkill_Inferno_Explosion": 5, "Skill/DragonMeteor/NS_CommonSkill_DragonMeteor_Explosion": 6}.items()}, (20, 40), (12, 24), True),
    "petals": (dict.fromkeys((TREE + n for n in ("SakuraTreeDestroy", "TreeDestroy_Pink", "TreeDestroy_Red", "TreeDestroy_White", "TreeDestroy_Yellow",
                                                 "WorldTreeArea_TreeDestroy_Purple", "WorldTreeArea_TreeDestroy_Orange")), 2), (3, 14), (4, 8), False),
    "blast": (dict.fromkeys((BLAST + n for n in "567"), 2), (25, 45), (12, 26), True)}


class Sky:
    """Laedt Effekte, zuendet sie und raeumt sie wieder weg."""
    LIFE = 7   # Sekunden, dann ist auch ein Effekt weg, der von allein nicht aufhoert

    def __init__(self):
        self.stock, self.live, self.missing = {}, [], set()

    def load(self, g, path):
        """Laedt etwas aus dem Spiel und haelt es fest, sonst raeumt es die Speicherbereinigung mitten im Feuerwerk weg."""
        if path in self.missing:
            return 0
        if path not in self.stock:
            obj = 0
            try:
                soft = bytes(16) + g.inv.fname(path) + g.inv.fname(path.rpartition("/")[2]) + bytes(16)
                obj = g.inv.static("KismetSystemLibrary", "LoadAsset_Blocking", Asset=soft)
            except CallError:   # den Namen kennt diese Spielversion nicht
                if not g.ue.alive(g.inv.viewport):
                    raise
            if not obj:
                self.missing.add(path)
                return 0
            keep = held(g.ue, obj)
            keep.__enter__()
            self.stock[path] = obj, keep
        return self.stock[path][0]

    def fire(self, g, p, style, spot):
        """Zuendet einen zufaelligen Effekt des Stils. False, wenn es keinen davon gibt."""
        sizes, _, _, bang = STYLES[style]
        self.sweep(g)
        for path in random.sample(list(sizes), len(sizes)):
            effect = self.load(g, path)
            if effect:
                break
        else:
            return False
        comp = g.inv.static("NiagaraFunctionLibrary", "SpawnSystemAtLocation", WorldContextObject=p.pawn, SystemTemplate=effect, Location=vec(*spot),
                            Rotation=vec(0, random.uniform(0, 360), 0), Scale=vec(*[sizes[path]] * 3), bAutoDestroy=1, bAutoActivate=1,
                            PoolingMethod=0, bPreCullCheck=0)
        if comp:
            self.live.append((comp, g.ue.ident(comp), time.monotonic() + self.LIFE))
        sound = bang and self.load(g, BANG)
        if sound:
            g.inv.static("AkGameplayStatics", "PostEventAtLocation", AkEvent=sound, Location=vec(*spot), Orientation=bytes(24),
                         WorldContextObject=p.pawn)
        return True

    def sweep(self, g, everything=False):
        now, rest = time.monotonic(), []
        for comp, name, end in self.live:
            if not g.ue.alive(comp) or g.ue.ident(comp) != name:
                continue   # von allein ausgegangen
            if everything or now > end:
                g.inv.call(comp, "K2_DestroyComponent", Object=comp)
            else:
                rest.append((comp, name, end))
        self.live = rest

    def close(self, g):
        try:
            self.sweep(g, True)
        finally:
            self.live = []
            for _, keep in self.stock.values():
                keep.__exit__(None, None, None)
            self.stock = {}


class Fireworks(Feature):
    key, label, hint = "fireworks", "Feuerwerk", "Am Himmel vor dir. Nur fürs Auge, es verletzt niemanden"
    CHOICES = (("Aus", None), ("Bunt", "bunt"), ("Blüten", "petals"), ("Explosionen", "blast"))
    interval, thread, scale, SPREAD = 0.6, "slow", "bunt", 50

    def __init__(self):
        self.sky = Sky()

    def tick(self, g, p):
        _, far, up, _ = STYLES[self.scale]
        a, far = math.radians(view(g.ue, p) + random.uniform(-self.SPREAD, self.SPREAD)), random.uniform(*far) * 100
        x, y, z = g.position(p.pawn)
        if not self.sky.fire(g, p, self.scale, (x + far * math.cos(a), y + far * math.sin(a), z + random.uniform(*up) * 100)):
            raise TrainerError("Dieses Feuerwerk gibt es in deiner Spielversion nicht")

    def off(self, g, p):
        self.sky.close(g)


# ---------------------------------------------------------------- Vorstellungen mit Anfang und Ende
class Show(Feature):
    """Wird von der Seite gestartet, holt sich ihre Pals selbst und hoert von allein wieder auf. Je Tick kommt hoechstens ein Pal dazu,
    damit Auftraege der Oberflaeche und das Beenden des Trainers nicht warten muessen."""
    interval, thread, CURTAIN = 0.25, "slow", 8
    AGAIN, RAGE = 2.5, 10000.0   # Sekunden, Hass
    UNEVEN = 400                 # so viele cm darf ein Platz hoeher oder tiefer liegen als du
    stage, pawn, clock = "", 0, 0

    def __init__(self):
        self.report, self.leave = lambda text, error=False: None, lambda: None   # setzt die Seite
        self.queue, self.crew, self.hired, self.sky = [], [], set(), Sky()

    def begin(self, g, p, queue, level, places=()):
        """places: Plaetze (vor dir, neben dir) in Metern, die alle frei und eben sein muessen."""
        if self.stage:
            self.off(g, p)
        top = g.ue.i32(g.ue.off(g.settings, "CharacterMaxLevel"))
        if not 1 <= level <= top:
            raise TrainerError(f"Level muss zwischen 1 und {top} liegen")
        if len(queue) + len(g.guests) > MAX_GUESTS:
            raise TrainerError(f"Höchstens {MAX_GUESTS} Figuren auf einmal, bitte erst welche entfernen")
        self.origin, self.yaw = g.position(p.pawn), view(g.ue, p)
        if places:
            self.turn(g, p, places)
        self.pawn, self.stage, self.queue, self.level = p.pawn, "call", queue, level

    def turn(self, g, p, places):
        """Nimmt die erste Richtung, in der alles frei zu sehen und eben ist, am liebsten geradeaus, und dreht die Kamera dorthin."""
        ahead = self.yaw
        for side in (0, 30, -30, 60, -60, 90, -90, 135, -135, 180):
            self.yaw = ahead + side
            if all(self.open(g, p, place) for place in places):
                break
        else:
            far = max(math.hypot(*place) for place in places)
            raise TrainerError(f"Hier ist zu wenig Platz. Stell dich auf eine freie, ebene Fläche, {far:.0f} m in eine Richtung reichen")
        g.ue.write(g.ue.off(p.pc, "ControlRotation"), struct.pack("<2d", -8, self.yaw))
        self.sky.fire(g, p, "petals", self.spot(sum(a for a, _ in places) / len(places), sum(b for _, b in places) / len(places)))

    def open(self, g, p, place):
        """Hat dieser Platz Boden auf deiner Hoehe, und sieht man ihn von dir aus?"""
        x, y, z = self.spot(*place)
        floor = g.ground(p, x, y, z + self.UNEVEN, z - self.UNEVEN - 90)
        me = self.origin
        return floor is not None and not g.inv.static("KismetSystemLibrary", "LineTraceSingle", WorldContextObject=p.pawn, Start=vec(me[0], me[1], me[2] + 80),
                                                      End=vec(x, y, floor + 150), bIgnoreSelf=1)["ReturnValue"]

    def on(self, g, p):
        if self.pawn != p.pawn:   # neue Welt oder neu erschienen: die Pals von vorher gibt es nicht mehr
            self.forget()
            self.leave()
            self.sky.close(g)

    def tick(self, g, p):
        if not self.stage:
            return
        try:
            getattr(self, "do_" + self.stage)(g, p)
        except Exception:
            if g.same_player(p):   # sonst wechselt gerade die Welt, dann raeumt on() auf
                self.leave()
            raise

    def spot(self, ahead, right):
        """Ort in Metern vor und neben dem Platz, an dem alles angefangen hat."""
        a, (x, y, z) = math.radians(self.yaw), self.origin
        return (x + 100 * (ahead * math.cos(a) - right * math.sin(a)), y + 100 * (ahead * math.sin(a) + right * math.cos(a)), z)

    def hire(self, g, p, pid, place):
        """Holt einen friedlichen Pal an einen Ort und haelt ihn dort fest."""
        x, y, _ = g.position(p.pawn)
        dx, dy, before = place[0] - x, place[1] - y, set(g.guests)
        name = g.database()["names"].get(pid.lower(), pid)
        try:
            actor = g.summon(p, pid, name, self.level, g._brain(WILD), math.hypot(dx, dy), math.degrees(math.atan2(dy, dx)) - view(g.ue, p), True)
        finally:
            self.hired |= set(g.guests) - before
        star = Star(g, actor, name, next(iter(set(g.guests) - before), 0))
        self.crew.append(star)
        star.next, star.mind = 0, g.inv.call(star.brain, "GetAIActionComponent")
        g.hold(actor, star.brain, True)
        table = g.ue.ptr(g.ue.off(g.ue.ptr(g.ue.off(star.brain, "PalAISensor")), "AIResponsePreset"))
        if table:
            g.ue.write(table + g.ue.layout.hidden("answers"), bytes(8))   # auch nach einem Treffer nicht auf jemand anderen losgehen
        return star

    @staticmethod
    def bored(g, star):
        """Hat den Gegner aus den Augen verloren und geht wieder seiner Wege."""
        doing = g.ue.ptr(g.ue.off(star.mind, "CurrentAction"))
        return not doing or "WildLife" in g.ue.name(g.ue.cls(doing))

    def rush(self, g, star, foe):
        """Hetzt ihn auf jemanden. Ohne den Hass verliert er nach ein paar Sekunden die Lust."""
        star.next = time.monotonic() + self.AGAIN
        g.inv.call(g.inv.call(star.brain, "GetHateSystem"), "ChangeHate", Attacker=foe, PlusHateValue=self.RAGE)
        g.inv.call(star.brain, "ForceBattleStartToTarget", TargetActor=foe)

    def finish(self, g, p, text, winners=()):
        self.stage, self.clock = "end", time.monotonic() + self.CURTAIN
        self.report(text)
        announce(g, p, text)
        for star in winners[:3]:
            if star.here(g):
                x, y, z = g.position(star.actor)
                self.sky.fire(g, p, "bunt", (x, y, z + 600))

    def do_end(self, g, p):
        if time.monotonic() > self.clock:
            self.leave()

    def forget(self):
        for star in self.crew:
            taken.discard(star.actor)
        self.stage, self.queue, self.crew, self.hired = "", [], [], set()

    def off(self, g, p):
        if not self.stage and not self.hired:
            return
        for star in self.crew:
            g.frozen.discard(star.actor)
            g.released.discard(star.actor)
        hired = self.hired
        self.forget()
        try:
            dismiss(g, p, hired)
        finally:
            self.sky.close(g)


class Arena(Show):
    key, label, hint = "arena", "Pal-Arena", "Zwei Teams treten gegeneinander an"
    TEAMS, MOST, LIMIT = ("Rot", "Blau"), 5, 180   # Pals je Team, Sekunden
    interval, AHEAD = 0.4, 15   # Sekunden, m vor dir

    def start(self, g, p, kinds, count, level):
        """kinds: je Team eine Art oder None fuer eine Ueberraschung."""
        species = [pid for _, pid in g.database()["species"]]
        kinds = [pid or random.choice(species) for pid in kinds]
        rows = [(team, kinds[team], (self.AHEAD + 3.5 * (i - (count - 1) / 2), (-7, 7)[team])) for i in range(count) for team in (0, 1)]
        self.begin(g, p, rows, level, [place for _, _, place in rows])
        self.group, self.signs = group_at(g, p), (uuid.uuid4().bytes, uuid.uuid4().bytes)
        self.names = [g.database()["names"].get(pid.lower(), pid) for pid in kinds]
        return f"{self.sides()}. Gleich geht es los, {self.AHEAD} m vor dir …"

    def sides(self):
        return " gegen ".join(f"{team} ({name})" for team, name in zip(self.TEAMS, self.names))

    def do_call(self, g, p):
        if self.queue:
            team, pid, place = self.queue.pop(0)
            star = self.hire(g, p, pid, self.spot(*place))
            star.team, star.foe, star.full = team, None, max(star.hp(g), 1)
            g.ue.write(star.par + self.group, self.signs[team])
            return
        self.stage, self.clock, self.count = "count", time.monotonic(), 3
        announce(g, p, self.sides())

    def do_count(self, g, p):
        if time.monotonic() < self.clock + 1.2:
            return
        self.clock = time.monotonic()
        if self.count:
            announce(g, p, f"{self.count} …")
            self.count -= 1
            return
        announce(g, p, "Kampf!")
        for star in self.crew:
            if star.here(g):
                g.hold(star.actor, star.brain, False)
        self.stage, self.began = "fight", time.monotonic()

    def do_fight(self, g, p):
        now, alive = time.monotonic(), ([], [])
        for star in self.crew:
            if star.fit(g):
                alive[star.team].append(star)
        if not all(alive) or now - self.began > self.LIMIT:
            return self.judge(g, p, alive)
        for team, enemies in ((alive[0], alive[1]), (alive[1], alive[0])):
            for star in team:
                if now >= star.next and (star.foe not in enemies or self.bored(g, star)):
                    at = g.position(star.actor)
                    star.foe = min(enemies, key=lambda e: math.dist(g.position(e.actor), at))
                    self.rush(g, star, star.foe.actor)

    def judge(self, g, p, alive):
        left = [sum(star.hp(g) / star.full for star in team) for team in alive]
        for team in alive:
            for star in team:
                g.hold(star.actor, star.brain, True)
        if abs(left[0] - left[1]) < 0.05:
            return self.finish(g, p, "Unentschieden!")
        best = left.index(max(left))
        count, rest = sum(star.team == best for star in self.crew), len(alive[best])
        self.finish(g, p, f"{self.TEAMS[best]} gewinnt mit {self.names[best]}! Noch {rest} von {count} auf den Beinen", alive[best])


class Race(Show):
    key, label, hint = "race", "Pal-Rennen", "Wer ist zuerst im Ziel?"
    MOST, LEVEL, FAIR, LIMIT, FRONT, LANE = 6, 10, 600, 60, 12, 4   # Starter, cm/s, Sekunden, m vor dir (mindestens), m je Bahn

    def start(self, g, p, count, length, fair):
        table = "DT_PalMonsterParameter"
        rows, sizes = g.table(table), {v: k for k, v in g._enum("EPalSizeType").items()}
        small = [pid for _, pid in g.database()["species"] if pid in rows and g.ue.u8(g.field(table, rows[pid], "Size")) <= sizes["M"]]
        self.front = max(self.FRONT, length / 2)   # sonst stuenden Start und Ziel links und rechts ausserhalb des Bildes
        lanes = [self.front + self.LANE * i for i in range(count)]
        self.begin(g, p, random.sample(small, count), self.LEVEL, [(lane, side * length / 2) for lane in lanes for side in (-1, 0, 1)])
        self.length, self.fair = length, fair
        return f"Die Starter kommen, {self.front:.0f} m vor dir auf der linken Seite …"

    def do_call(self, g, p):
        if self.queue:
            lane = len(self.crew)
            star = self.hire(g, p, self.queue.pop(0), self.spot(self.front + self.LANE * lane, -self.length / 2))
            star.lane, star.time, star.way, star.kick, star.form, star.still = lane + 1, None, 0.0, 0, 0, 0
            return
        self.stage = "ready"
        self.report("Startklar: " + " · ".join(f"{s.lane} {s.name}" for s in self.crew))

    def do_ready(self, g, p):
        """Wartet, bis jemand auf Los drueckt."""

    def run(self, tip):
        if self.stage != "ready":
            raise TrainerError("Stell erst die Starter auf" if self.stage in ("", "end") else "Noch einen Moment, es sind nicht alle da")
        if tip and tip > len(self.crew):
            raise TrainerError(f"Es starten nur {len(self.crew)}")
        self.tip, self.stage, self.count, self.clock = tip, "count", 3, 0
        return "Auf die Plätze …"

    def do_count(self, g, p):
        if time.monotonic() < self.clock + 1:
            return
        self.clock = time.monotonic()
        if self.count:
            announce(g, p, f"{self.count} …")
            self.count -= 1
            return
        announce(g, p, "Los!")
        for star in self.crew:
            if star.fit(g):
                star.gait(g, RUN)
        self.stage, self.began, self.last = "run", time.monotonic(), 0.0

    def way(self, g, star):
        """Zurueckgelegter Weg in m."""
        x, y, _ = g.position(star.actor)
        a, start = math.radians(self.yaw), self.spot(0, -self.length / 2)
        return ((y - start[1]) * math.cos(a) - (x - start[0]) * math.sin(a)) / 100

    def do_run(self, g, p):
        now = time.monotonic() - self.began
        for star in self.crew:
            if star.time is not None or not star.fit(g):
                continue
            way = self.way(g, star)
            if way >= self.length:   # zwischen zwei Blicken: genaue Zeit ausrechnen
                star.time = self.last + (now - self.last) * (self.length - star.way) / max(way - star.way, 0.01)
                star.way = way
                continue
            star.still, star.way = (star.still + 1 if way - star.way < 0.2 else 0), way
            if now >= star.form:   # mal laeuft es besser, mal schlechter
                star.form = now + random.uniform(1.5, 3)
                top = g.ue.f32(g.ue.off(star.move, "MaxWalkSpeed")) or self.FAIR
                star.rate(g, random.uniform(0.75, 1.3) * self.FAIR / top if self.fair else random.uniform(0.9, 1.1))
            if star.still >= 8 and now > 3:   # haengt fest: ein Satz nach vorn
                a, star.still, star.kick = math.radians(self.yaw), 0, 0
                g.inv.call(star.actor, "LaunchCharacter", LaunchVelocity=vec(-500 * math.sin(a), 500 * math.cos(a), 450), bXYOverride=1, bZOverride=1)
            elif now >= star.kick:
                star.kick = now + 2.5
                go(g, star.brain, self.spot(self.front + self.LANE * (star.lane - 1), self.length / 2 + 5), True)
        self.last = now
        if now > self.LIMIT or all(star.time is not None or not star.fit(g) for star in self.crew):
            self.judge(g, p)

    def judge(self, g, p):
        home = sorted((s for s in self.crew if s.time is not None), key=lambda s: s.time)
        if not home:
            return self.finish(g, p, "Keiner ist angekommen. Such dir eine ebene Wiese")
        first, seconds = home[0], lambda s: f"{s.time:.1f}".replace(".", ",")
        text = " · ".join(f"{i}. {s.name} ({seconds(s)} s)" for i, s in enumerate(home[:3], 1))
        if self.tip:
            text = ("Richtig getippt! " if self.tip == first.lane else "Leider falsch getippt. ") + text
        self.finish(g, p, text, [first])


class Waves(Show):
    key, label, hint = "waves", "Überlebenskampf", "Welle um Welle greifen sie dich an, und jede ist stärker"
    interval, REST, MOST, STEP, BOSS, FAR, LOST = 0.4, 6, 8, 3, 5, 14, 60   # Sekunden, Pals, Level je Welle, jede wievielte, m, m
    wave = best = 0

    def __init__(self):
        super().__init__()
        self.record = lambda wave: None   # setzt die Seite

    def start(self, g, p, level):
        self.begin(g, p, [], level)
        self.base, self.wave, self.stage, self.clock = level, 0, "rest", time.monotonic() + self.REST
        return "Mach dich bereit, gleich kommt Welle 1"

    def do_rest(self, g, p):
        if time.monotonic() < self.clock:
            return
        self.wave += 1
        self.level = min(self.base + self.STEP * (self.wave - 1), g.ue.i32(g.ue.off(g.settings, "CharacterMaxLevel")))
        species = [pid for _, pid in g.database()["species"]]
        if self.wave % self.BOSS:
            self.queue, what = random.sample(species, min(1 + self.wave, self.MOST)), f"{min(1 + self.wave, self.MOST)} Pals"
        else:
            known = {k.lower(): k for k in g.table("DT_PalMonsterParameter")}
            self.queue, what = [random.choice([known["boss_" + s.lower()] for s in species if "boss_" + s.lower() in known])], "ein Alpha"
        self.stage = "call"
        announce(g, p, f"Welle {self.wave}: {what}, Level {self.level}")

    def around(self, g, p):
        """Platz auf dem Boden rund um den Spieler."""
        a, (x, y, z) = random.uniform(0, math.tau), g.position(p.pawn)
        x, y = x + self.FAR * 100 * math.cos(a), y + self.FAR * 100 * math.sin(a)
        floor = g.ground(p, x, y, z + 1500, z - 3000)
        return x, y, z if floor is None else floor

    def do_call(self, g, p):
        if self.queue:
            self.hire(g, p, self.queue.pop(0), self.around(g, p))
            return
        for star in self.crew:
            if star.here(g):
                g.hold(star.actor, star.brain, False)
        self.stage = "fight"

    def do_fight(self, g, p):
        if (g.ue.i64(p.save("Hp")) or 0) <= 0:
            return self.finish(g, p, f"Du hast {self.wave - 1} Wellen überstanden" if self.wave != 2 else "Du hast eine Welle überstanden")
        now, me = time.monotonic(), g.position(p.pawn)
        for star in tuple(self.crew):
            if not star.fit(g):   # besiegt oder gefangen
                self.crew.remove(star)
                taken.discard(star.actor)
            elif math.dist(g.position(star.actor), me) > self.LOST * 100:   # weglaufen gilt nicht
                x, y, z = self.around(g, p)
                g.inv.call(star.actor, "K2_SetActorLocation", NewLocation=vec(x, y, z + 200), bSweep=0, bTeleport=1)
            elif now >= star.next and self.bored(g, star):
                self.rush(g, star, p.pawn)
        if self.crew:
            return
        text = f"Welle {self.wave} geschafft!"
        if self.wave > self.best:
            self.best = self.wave
            self.record(self.wave)
            text += " Neuer Rekord"
        self.stage, self.clock = "rest", now + self.REST
        self.report(text)
        announce(g, p, text)


class Hunt(Show):
    key, label, hint = "hunt", "Schatzsuche", "Kalt, wärmer, heiß: Irgendwo in der Nähe liegt etwas für dich"
    interval, FOUND, LIMIT, SAY = 0.5, 4, 900, 5   # Sekunden, m, Sekunden, Sekunden
    WARM = (150, "Eiskalt"), (80, "Kalt"), (40, "Lauwarm"), (15, "Warm"), (0, "Heiß")
    LOOT = {"Material": 30, "Munition": 50, "Essen": 5, "Verbrauch": 1, "Waffe": 1, "Rüstung": 1, "Accessoire": 1, "Sphären-Modul": 1}

    def start(self, g, p, radius):
        self.begin(g, p, [], 1)
        here = g.position(p.pawn)
        for _ in range(20):   # nur Stellen, zu denen auch ein Weg fuehrt
            out = g.inv.static("NavigationSystemV1", "K2_GetRandomReachablePointInRadius", WorldContextObject=p.pawn, Origin=vec(*here),
                               Radius=radius * 100.0, NavData=0, FilterClass=0)
            goal = struct.unpack("<3d", out["RandomLocation"])
            if out["ReturnValue"] and math.dist(goal, here) > radius * 50:
                break
        else:
            self.forget()
            raise TrainerError("Hier ist kein Platz für ein Versteck, geh erst ein Stück ins Freie")
        self.goal, self.stage, self.began, self.clock, self.before = goal, "seek", time.monotonic(), 0, math.dist(goal, here)
        return "Der Schatz ist versteckt. Such los!"

    def do_seek(self, g, p):
        now, far = time.monotonic(), math.dist(g.position(p.pawn), self.goal)
        if far < self.FOUND * 100:
            kind = random.choice(list(self.LOOT))
            item = random.choice([i for i, _, k, _ in g.items(p) if k == kind])
            got = g.give_item(p, item, self.LOOT[kind])
            self.sky.fire(g, p, "bunt", (*self.goal[:2], self.goal[2] + 700))
            return self.finish(g, p, f"Gefunden! {got}")
        if now - self.began > self.LIMIT:
            return self.finish(g, p, "Die Zeit ist um, der Schatz bleibt verborgen")
        if now >= self.clock:
            word = next(word for least, word in self.WARM if far >= least * 100)
            trend = "" if abs(far - self.before) < 200 else ", es wird wärmer" if far < self.before else ", es wird kälter"
            self.clock, self.before = now + self.SAY, far
            announce(g, p, word + trend)


# ---------------------------------------------------------------- Wilde Pals rund um den Spieler
class Whirl(Feature):
    key, label, hint = "whirl", "Pal-Karussell", "Bis zu 12 wilde Pals aus der Nähe fliegen um dich herum"
    CHOICES = (("Aus", None), ("Karussell", "ring"), ("Wirbelsturm", "storm"), ("Herz", "heart"))
    interval, thread, scale = 0.012, "power", "ring"
    MOST, REACH, PULL, FASTEST = 12, 60, 3, 2200

    def __init__(self):
        self.crew, self.search, self.yaw = [], 0, 0

    def on(self, g, p):
        for star in self.crew:   # neue Welt oder neu erschienen
            taken.discard(star.actor)
        self.crew, self.search, self.yaw = [], 0, math.radians(view(g.ue, p))

    def goal(self, part, now):
        """Platz in cm neben dem Spieler. part = 0 bis 1, der wievielte im Kreis."""
        if self.scale == "ring":
            a = math.tau * part + now * 0.7
            return 1000 * math.cos(a), 1000 * math.sin(a), 350 + 120 * math.sin(2 * a + now)
        if self.scale == "storm":
            a, wide = math.tau * part * 2.4 + now * 1.6, 350 + 900 * part
            return wide * math.cos(a), wide * math.sin(a), 150 + 1100 * part
        a = math.tau * part + now * 0.45
        side, up = 50 * 16 * math.sin(a) ** 3, 50 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a) - math.cos(4 * a))
        return 1500 * math.cos(self.yaw) - side * math.sin(self.yaw), 1500 * math.sin(self.yaw) + side * math.cos(self.yaw), 1050 + up

    def tick(self, g, p):
        now = time.monotonic()
        if now >= self.search:
            self.gather(g, p)
            self.search = now + 2
        me, ue = g.position(p.pawn), g.ue
        if me[0] >= 1e9:
            return
        for i, star in enumerate(tuple(self.crew)):
            if not star.fit(g):
                self.crew.remove(star)
                taken.discard(star.actor)
                g.frozen.discard(star.actor)
                continue
            here, part = g.position(star.actor), i / len(self.crew)
            a, b = self.goal(part, now), self.goal(part, now + 0.05)
            move = [(m + x - h) * self.PULL + (y - x) / 0.05 for m, x, y, h in zip(me, a, b, here)]
            slow = min(1, self.FASTEST / max(math.hypot(*move), 1))
            ue.write(ue.off(star.move, "Velocity"), vec(*(v * slow for v in move)))

    def gather(self, g, p):
        """Holt neue dazu, und wen ein Treffer auf den Boden geworfen hat, der fliegt wieder mit."""
        for star in self.crew:
            if star.here(g) and g.ue.u8(g.ue.off(star.move, "MovementMode")) != FLYING:
                g.inv.call(star.move, "SetMovementMode", NewMovementMode=FLYING, NewCustomMode=0)
        for _, actor, _ in g.wild_actors(p, self.REACH):
            if len(self.crew) >= self.MOST:
                break
            if actor in taken or actor in g.frozen:
                continue
            try:
                star = Star(g, actor)
            except GONE:
                continue
            self.crew.append(star)
            g.hold(actor, star.brain, True)
            g.inv.call(star.move, "SetMovementMode", NewMovementMode=FLYING, NewCustomMode=0)
            g.inv.call(star.move, "SetOrientToVelocityFlag", flagName=FLAG, IsEnable=1)   # schaut dahin, wohin er fliegt
        if not self.crew:
            raise TrainerError(f"Im Umkreis von {self.REACH} m ist kein freier wilder Pal")

    def off(self, g, p):
        while self.crew:   # geht bei einem etwas schief, kommen die anderen beim naechsten Versuch dran
            star = self.crew.pop()
            if star.hp(g) > 0:
                g.ue.write(g.ue.off(star.move, "Velocity"), bytes(24))
                g.inv.call(star.move, "SetOrientToVelocityFlag", flagName=FLAG, IsEnable=0)
                self.land(g, p, star)
                g.inv.call(star.move, "SetMovementMode", NewMovementMode=FALLING, NewCustomMode=0)
            star.free(g)

    @staticmethod
    def land(g, p, star):
        """Setzt ihn auf den Boden, denn ein Sturz aus dem Herz kostet Leben."""
        x, y, z = g.position(star.actor)
        half = g.ue.f32(g.ue.off(g.ue.ptr(g.ue.off(star.actor, "RootComponent")), "CapsuleHalfHeight")) or 100
        floor = g.ground(p, x, y, z - half - 5, z - 5000)
        if floor is not None:
            g.inv.call(star.actor, "K2_SetActorLocation", NewLocation=vec(x, y, floor + half + 10), bSweep=0, bTeleport=1)


class Piper(Feature):
    key, label, hint = "piper", "Rattenfänger", "Wilde Pals aus der Nähe laufen dir im Gänsemarsch hinterher"
    CHOICES = (("Aus", None), ("5 Pals", 5), ("10 Pals", 10))
    interval, thread, scale = 0.4, "slow", 5
    REACH, LOST, GAP, PACE = 45, 90, 250, 800   # m, m, cm, cm/s

    def __init__(self):
        self.crew = []

    def on(self, g, p):
        for star in self.crew:
            taken.discard(star.actor)
        self.crew = []

    def tick(self, g, p):
        now, me = time.monotonic(), g.position(p.pawn)
        for star in tuple(self.crew):
            if not star.fit(g) or math.dist(g.position(star.actor), me) > self.LOST * 100:
                self.release(g, star)
        while len(self.crew) > self.scale:
            self.release(g, self.crew[-1])
        if len(self.crew) < self.scale:
            self.gather(g, p)
        ahead = p.pawn
        for star in self.crew:
            goal, here = g.position(ahead), g.position(star.actor)
            if now >= star.next and math.dist(goal, here) > star.gap + 150:
                star.next = now + 1.2
                far = math.dist(goal, here)
                go(g, star.brain, [h + (a - h) * (far - star.gap) / far for a, h in zip(goal, here)])
            ahead = star.actor

    def gather(self, g, p):
        for _, actor, _ in g.wild_actors(p, self.REACH):
            if len(self.crew) >= self.scale:
                break
            if actor in taken or actor in g.frozen:
                continue
            try:
                star = Star(g, actor)
            except GONE:
                continue
            ue = g.ue
            star.next, star.gap = 0, self.GAP + (ue.f32(ue.off(ue.ptr(ue.off(actor, "RootComponent")), "CapsuleRadius")) or 50)
            self.crew.append(star)
            g.hold(actor, star.brain, True)
            star.gait(g, RUN)
            star.rate(g, max(1, self.PACE / (ue.f32(ue.off(star.move, "MaxWalkSpeed")) or self.PACE)))
        if not self.crew:
            raise TrainerError(f"Im Umkreis von {self.REACH} m ist kein freier wilder Pal")

    def release(self, g, star):
        if star in self.crew:
            self.crew.remove(star)
        if star.here(g):
            g.inv.call(star.brain, "StopMovement")
            star.rate(g, 1.0)
            star.gait(g, WALK)
        star.free(g)

    def off(self, g, p):
        for star in tuple(self.crew):
            self.release(g, star)


# ---------------------------------------------------------------- Musik und Kino
class Music(Feature):
    """Das Spiel waehlt seine Kampfmusik nach dem staerksten Gegner. Wir sagen ihm einfach, wer das gerade sein soll."""
    key, label, hint = "music", "Musik", "Kampfmusik des Spiels, auch wenn gerade niemand kämpft"
    CHOICES = (("Normal", None), ("Niedlich", "Cute"), ("Cool", "Cool"), ("Legende", "Legend"), ("Turmboss", "TowerBoss"), ("Raidboss", "RaidBoss"))
    interval, thread, scale, playing = 2, "slow", "Cute", None

    @staticmethod
    def now(g):
        radio = g.single("BP_PalAudioWorldSubsystem_C")
        return radio, g.ue.u8(g.ue.off(radio, "BattleBGMRankCache"))

    @staticmethod
    def play(g, radio, battle, rank):
        g.inv.call(radio, "OnBattleModeChanged", IsBattleMode=battle)
        g.inv.call(radio, "On Change Battle BGM", Rank=rank)

    def on(self, g, p):
        self.playing = None

    def tick(self, g, p):
        rank = next((n for n, name in g._enum("EPalBattleBGMType").items() if name == self.scale), None)
        if rank is None:
            raise TrainerError("Diese Musik gibt es in deiner Spielversion nicht")
        radio, now = self.now(g)
        if self.playing != rank or now != rank:   # nach einem echten Kampf hat das Spiel umgeschaltet
            self.play(g, radio, 1, rank)
            self.playing = rank

    def off(self, g, p):
        """Zurueck zu dem, was wirklich los ist."""
        ue, (radio, now) = g.ue, self.now(g)
        fight = next(iter(ue.find_instances("PalPlayerBattleSituation", p.pawn)), 0)
        real = ue.u8(ue.off(fight, "CurrentMaxRank")) if fight else 0
        if self.playing is None and now == real:
            return
        g.inv.call(radio, "On Change Battle BGM", Rank=0)
        self.play(g, radio, bool(g.inv.call(p.pawn, "GetBattleMode")), real)
        self.playing = None


class Cinema(Feature):
    """Macht nur die Ebene mit den Anzeigen durchsichtig. SetVisibilityHUD vom Spiel nimmt auch Inventar und Menues weg."""
    key, label, hint = "cinema", "Kino-Modus", "Blendet Lebensbalken, Karte und alle anderen Anzeigen aus. Menüs gehen weiter auf"
    interval = 1

    @staticmethod
    def show(g, value):
        layer = g.ue.ptr(g.ue.off(g.single("PalHUDInGame"), "HUDLayout"))
        if layer and g.ue.f32(g.ue.off(layer, "RenderOpacity")) != value:
            g.inv.call(layer, "SetRenderOpacity", InOpacity=value)

    def tick(self, g, p):
        self.show(g, 0.0)

    def off(self, g, p):
        self.show(g, 1.0)


GAMES = (Arena, Race, Waves, Hunt)
SHOWS = (*GAMES, Whirl, Piper, Fireworks, Music, Cinema)
