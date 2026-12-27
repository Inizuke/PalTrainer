"""Kraefte: Fliegen, Telekinese, Machtstoss, eigene Groesse, schwebende Pals, Tempo der ganzen Welt."""
import math
import random
import struct
import time

from features import FLAG, Feature, taken
from fun import GONE, BulletTime
from game import TrainerError
from windows import FLY_KEYS, SHIFT, held

WALKING, FALLING, FLYING = 1, 3, 5                 # EMovementMode
HALF = 90                                          # halbe Hoehe der Figur


def vec(*v):
    return struct.pack("<3d", *v)


def ahead(ue, p):
    """Blickrichtung als Vektor der Laenge 1."""
    pitch, yaw, _ = (math.radians(v) for v in struct.unpack("<3d", ue.read(ue.off(p.pc, "ControlRotation"), 24)))
    return math.cos(yaw) * math.cos(pitch), math.sin(yaw) * math.cos(pitch), math.sin(pitch)


class Fly(Feature):
    """Das Spiel kennt einen Flugmodus fuer Figuren. Wir schalten ihn ein und geben das Tempo vor."""
    key, label = "fly", "Fliegen"
    hint = "WASD, Leertaste hoch, Strg runter, Umschalt schneller. Geist fliegt auch durch Wände"
    interval, thread = 0, "power"
    CHOICES = (("Aus", None), ("Ruhig", (12, False)), ("Schnell", (40, False)), ("Geist", (25, True)))   # m/s, durch Waende
    scale, SMOOTH, BOOST, solid = None, 0.12, 3, None

    def on(self, g, p):
        self.solid, self.move, self.last = None, [0.0, 0.0, 0.0], time.perf_counter()   # solid = (Figur, ist sie fest)

    def tick(self, g, p):
        ue, (pace, ghost) = g.ue, self.scale
        if ue.u8(ue.off(p.move, "MovementMode")) != FLYING:
            g.inv.call(p.move, "SetMovementMode", NewMovementMode=FLYING, NewCustomMode=0)
        if self.solid != (p.pawn, not ghost):
            self.solid = p.pawn, not ghost
            g.inv.call(p.pawn, "SetActorEnableCollision", bNewActorEnableCollision=not ghost)
        now = time.perf_counter()
        step, self.last = min(now - self.last, 0.1), now
        x, y, z = ahead(ue, p)
        side = math.hypot(x, y) or 1
        front, right, up = (sum(v[i] for k, v in FLY_KEYS.items() if held(ue, k)) for i in range(3))
        want = x * front - y / side * right, y * front + x / side * right, z * front + up
        size = math.hypot(*want)
        pace = pace * 100 * (self.BOOST if held(ue, SHIFT) else 1) / size if size else 0
        soft = 1 - math.exp(-step / self.SMOOTH)
        self.move = [v + (w * pace - v) * soft for v, w in zip(self.move, want)]
        ue.write(ue.off(p.move, "Velocity"), vec(*self.move))

    def off(self, g, p):
        """Setzt die Figur sanft ab, sonst faellt sie aus der Hoehe zu Tode oder steckt in einem Berg."""
        ue, flown, self.solid = g.ue, self.solid, None
        if (not flown or flown[0] != p.pawn) and ue.u8(ue.off(p.move, "MovementMode")) != FLYING:
            return  # nie geflogen oder inzwischen neu erschienen, und es haengt auch niemand nach einem Absturz des Trainers in der Luft
        x, y, z = g.position(p.pawn)
        ue.write(ue.off(p.move, "Velocity"), bytes(24))
        floor = self.floor(g, p, x, y, z)
        g.inv.call(p.pawn, "SetActorEnableCollision", bNewActorEnableCollision=1)
        if floor is not None:
            g.inv.call(p.pawn, "K2_SetActorLocation", NewLocation=vec(x, y, floor + HALF * Body.now(g, p) + 5), bSweep=0, bTeleport=1)
        g.inv.call(p.move, "SetMovementMode", NewMovementMode=FALLING, NewCustomMode=0)

    @staticmethod
    def floor(g, p, x, y, z):
        """Boden unter der Figur, und wenn darunter keiner ist, die Oberflaeche darueber."""
        below = g.ground(p, x, y, z, z - 90000)
        return g.ground(p, x, y) if below is None else below


class Grab(Feature):
    key, label = "grab", "Telekinese"
    hint = "Wer im Fadenkreuz steht, schwebt vor dir"
    interval, thread, hold = 0, "power", 0
    CHOICES = (("Aus", None), ("Fallen lassen", 0), ("Werfen", 2500), ("Weit werfen", 6000))
    scale, REACH, CONE, PULL, FASTEST = 2500, 60, 0.97, 8, 4000

    def __init__(self):
        self.prey, self.dazed = None, {}   # (Figur, KI, Bewegung, Abstand, vorher), {Figur: (KI, ab wann sie sich wieder ruehrt, vorher)}
                                           # vorher: war sie (eingefroren, einzeln aufgetaut)?

    def tick(self, g, p):
        ue, down, now = g.ue, held(g.ue, self.hold), time.monotonic()
        for actor, (_, when, _) in list(self.dazed.items()):
            if now > when:
                self.wake(g, actor)
        if down and not self.prey:
            self.prey = self.pick(g, p) or "niemand"  # erst beim naechsten Druck wieder suchen
        if self.prey == "niemand" or not self.prey:
            self.prey = self.prey if down else None
            return
        actor, _, move, far, _ = self.prey
        if not ue.alive(actor) or not ue.alive(move):
            self.prey = None
            return
        look = ahead(ue, p)
        if down:
            goal = [a + b * far + c for a, b, c in zip(g.position(p.pawn), look, (0, 0, 100))]
            pull = [(a - b) * self.PULL for a, b in zip(goal, g.position(actor))]
            slow = min(1, self.FASTEST / max(math.hypot(*pull), 1))
            ue.write(ue.off(move, "Velocity"), vec(*(v * slow for v in pull)))
        else:
            self.drop(g, look)

    def pick(self, g, p):
        """Das lebende Wesen, das der Bildmitte am naechsten ist. Eigene Pals nicht."""
        ue, best = g.ue, None
        view = ue.off(ue.ptr(ue.off(p.pc, "PlayerCameraManager")), "CameraCachePrivate", "POV", "Location")
        eye, look = struct.unpack("<3d", ue.read(view, 24)), ahead(ue, p)
        for actor in g.live("PalCharacter"):
            try:
                par = ue.ptr(ue.off(ue.ptr(ue.off(actor, "CharacterParameterComponent")), "IndividualParameter"))
                control = ue.ptr(ue.off(actor, "Controller"))
                if actor == p.pawn or not par or not control or g.tame(par) or (ue.i64(ue.off(par, "SaveParameter", "Hp")) or 0) <= 0:
                    continue
                way = [a - b for a, b in zip(g.position(actor), eye)]
                far = math.hypot(*way) or 1
                aim = sum(a * b for a, b in zip(way, look)) / far
                if far < self.REACH * 100 and aim > self.CONE and (not best or aim > best[0]):
                    best = aim, actor, control
            except GONE:
                continue
        if not best:
            return None
        _, actor, control = best
        before = self.dazed.pop(actor)[2] if actor in self.dazed else (actor in g.frozen, actor in g.released)   # nach einem Wurf haben wir ihn selbst angehalten
        move, body = ue.ptr(ue.off(actor, "CharacterMovement")), ue.ptr(ue.off(actor, "RootComponent"))
        g.hold(actor, control, True)
        g.inv.call(move, "SetMovementMode", NewMovementMode=FLYING, NewCustomMode=0)
        return actor, control, move, 500 + 2 * (ue.f32(ue.off(body, "CapsuleRadius")) or 50), before

    def drop(self, g, look=None):
        actor, control, move, _, before = self.prey
        self.prey = None
        g.inv.call(move, "SetMovementMode", NewMovementMode=FALLING, NewCustomMode=0)
        speed = [v * self.scale for v in look] if look and self.scale else (0, 0, 0)
        g.inv.call(actor, "LaunchCharacter", LaunchVelocity=vec(speed[0], speed[1], speed[2] + self.scale * 0.25 if look else 0), bXYOverride=1, bZOverride=1)
        self.dazed[actor] = control, time.monotonic() + 3, before

    def wake(self, g, actor):
        control, _, (frozen, loose) = self.dazed.pop(actor)
        if not frozen and g.ue.alive(actor) and g.ue.alive(control):
            g.hold(actor, control, False)
            if not loose:
                g.released.discard(actor)

    def off(self, g, p):
        if isinstance(self.prey, tuple) and g.ue.alive(self.prey[0]):
            self.drop(g)
        self.prey = None
        for actor in list(self.dazed):
            self.wake(g, actor)


class Force(Feature):
    key, label = "force", "Machtstoß"
    hint = "Auf Tastendruck fliegen alle wilden Pals und Menschen im Umkreis von 25 m davon"
    interval, thread, hold, down = 0.02, "power", 0, False

    def tick(self, g, p):
        down, before = held(g.ue, self.hold), self.down
        self.down = down
        if down and not before:
            self.push(g, p)

    @staticmethod
    def push(g, p, radius=25, power=2200):
        ue, me, hit = g.ue, g.position(p.pawn), 0
        for actor in g.live("PalCharacter"):
            try:
                par = ue.ptr(ue.off(ue.ptr(ue.off(actor, "CharacterParameterComponent")), "IndividualParameter"))
                x, y, z = (a - b for a, b in zip(g.position(actor), me))
                far = math.hypot(x, y) or 1
                if actor == p.pawn or not par or g.tame(par) or math.hypot(far, z) > radius * 100:
                    continue
            except GONE:
                continue
            speed = power * (1.2 - far / radius / 100)
            g.inv.call(actor, "LaunchCharacter", LaunchVelocity=vec(x / far * speed, y / far * speed, speed * 0.7), bXYOverride=1, bZOverride=1)
            hit += 1
        return f"{hit} weggeschleudert" if hit else f"Im Umkreis von {radius} m ist niemand"


class Body(Feature):
    key, label, hint = "body", "Deine Größe", "Nur die Figur ändert sich, Werte und Tempo bleiben"
    CHOICES = (("Normal", None), ("Winzig", 0.3), ("Klein", 0.6), ("Groß", 2.0), ("Riese", 5.0))
    interval, scale = 0.5, 1.0

    def tick(self, g, p):
        self.resize(g, p, self.scale)

    def off(self, g, p):
        self.resize(g, p, 1.0)

    @staticmethod
    def now(g, p):
        """Wie gross die Figur gerade ist, 1 = normal."""
        return g.ue.f64(g.ue.off(g.ue.ptr(g.ue.off(p.pawn, "RootComponent")), "RelativeScale3D"))

    @staticmethod
    def resize(g, p, scale):
        now = Body.now(g, p)
        if abs(now - scale) > 0.01:
            x, y, z = g.position(p.pawn)
            g.inv.call(p.pawn, "SetActorScale3D", NewScale3D=vec(scale, scale, scale))
            g.inv.call(p.pawn, "K2_SetActorLocation", NewLocation=vec(x, y, z + HALF * (scale - now) + 5), bSweep=0, bTeleport=1)


class Balloons(Feature):
    """Schwerkraft fuer jeden wilden Pal einzeln."""
    key, label, hint = "balloons", "Schwerelose Pals", "Wilde Pals im Umkreis von 60 m schweben wie Luftballons oder hüpfen wie auf dem Mond"
    interval, thread = 0.3, "slow"
    CHOICES = (("Normal", None), ("Mond", 0.15), ("Ballons", 0.0))
    scale, HOVER, SWAY, HOP = 0.0, 500, 150, 450   # cm, cm, cm/s

    def __init__(self):
        self.homes = {}   # {Figur: (Kennung, Hoehe, auf der sie losgeflogen ist, eingestellte Schwerkraft)}

    def tick(self, g, p):
        ue, now = g.ue, time.monotonic()
        for actor in taken & self.homes.keys():   # macht jetzt in einer Show mit
            self.let_go(g, actor)
        for _, actor, _ in g.wild_actors(p, 60):
            if actor in taken:
                continue
            z = g.position(actor)[2]
            name, scale, move = ue.ident(actor), self.scale, ue.ptr(ue.off(actor, "CharacterMovement"))
            known, home, rate = self.homes.get(actor, (None, z, None))
            if known != name:  # auch nach einem Weltwechsel, wenn an derselben Adresse jetzt ein anderer steht
                home, rate = z, None
            if rate != scale:
                self.homes[actor] = name, home, None
                self.pull(g, move, scale)
                self.homes[actor] = name, home, scale
            grounded = ue.u8(ue.off(move, "MovementMode")) == WALKING
            if scale:
                if grounded and random.random() < 0.15:
                    g.inv.call(actor, "LaunchCharacter", LaunchVelocity=vec(0, 0, self.HOP), bXYOverride=0, bZOverride=1)
            elif grounded:
                g.inv.call(actor, "LaunchCharacter", LaunchVelocity=vec(0, 0, 200), bXYOverride=0, bZOverride=1)
            else:
                goal = home + self.HOVER + self.SWAY * math.sin(now + actor % 7)
                ue.write(ue.off(move, "Velocity") + 16, struct.pack("<d", max(-200, min(200, goal - z))))

    @staticmethod
    def pull(g, move, rate):
        g.inv.call(move, "SetGravityZMultiplier", flagName=FLAG, Rate=rate)

    def off(self, g, p):
        for actor in list(self.homes):
            self.let_go(g, actor)

    def let_go(self, g, actor):
        if g.ue.alive(actor) and g.ue.ident(actor) == self.homes[actor][0]:
            self.pull(g, g.ue.ptr(g.ue.off(actor, "CharacterMovement")), 1.0)
        del self.homes[actor]


class Tempo(Feature):
    key, label, hint = "tempo", "Tempo der Welt", "Bei „Fast angehalten“ steht alles still, nur du bewegst dich normal weiter"
    CHOICES = (("Normal", None), ("Zeitlupe", (0.3, 1)), ("Fast angehalten", (0.05, 20)), ("Doppelt", (2, 1)), ("Vierfach", (4, 1)))
    interval, scale = 0.3, (1, 1)

    def tick(self, g, p):
        self.put(g, p, *self.scale)

    def off(self, g, p):
        self.put(g, p, 1, 1)

    @staticmethod
    def put(g, p, world, me):
        for at, value in ((BulletTime.flow(g, p), world), (g.ue.off(p.pawn, "CustomTimeDilation"), me)):
            if abs((g.ue.f32(at) or 0) - value) > 0.001:
                g.ue.w_f32(at, value)


def rain(g, p, count, level, stop):
    """Laesst zufaellige Pals vom Himmel fallen."""
    done = 0
    for _ in range(count):
        if stop.is_set():   # der Trainer wird beendet
            break
        try:
            g.spawn_random(p, level, turn=random.uniform(-180, 180), calm=True, up=random.uniform(2000, 4500), far=random.uniform(300, 1500))
            done += 1
        except TrainerError:
            if not done:
                raise
            break
    return f"Es regnet {done} Pals"


POWERS = (Fly, Grab, Force, Body, Balloons, Tempo)
