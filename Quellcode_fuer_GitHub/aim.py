"""Aimbot: fuehrt beim Zielen die Kamera aufs Ziel und berechnet bei Projektilen Flugzeit, Fallkurve und Vorhalt.

Waffen zielen auf die Schwachstelle (Kopf), Sphaeren auf die Koerpermitte. Schnelle Kugeln (500 m/s) fliegen praktisch
gerade, Pfeile, Raketen und Sphaeren im Bogen. Weil die Kamera versetzt hinter der Figur steht, trifft auch ein perfekt
stehendes Fadenkreuz bei Vorhalt nicht genau. Deshalb bekommt jedes eigene Geschoss beim Abschuss noch die berechnete Richtung.
"""
import math
import struct

from dodge import Radar, game_clock
from features import Feature
from windows import held

GRAVITY = 980.0            # cm/s², mal ProjectileGravityScale des Geschosses
CONE = 25                  # so weit darf ein Ziel neben dem Fadenkreuz liegen (Grad)
REACH = {"gun": 150, "ball": 36}   # Meter, weiter fliegt eine Sphaere nicht
LONGEST = 4.0              # laenger fliegt nichts Sinnvolles (Sekunden)
AWAY, CALM = 3.0, 1.0       # so viel Grad eigene Mausbewegung loest vom Ziel, und so ruhig muss die Maus sein, bevor er ein neues nimmt
NEARBY, BACK = 12, 3        # danach gilt nur, was so nah am Fadenkreuz liegt, und das alte Ziel erst, wenn man wieder genau darauf zielt
MEMORY = 0.12              # ueber so viele Sekunden zaehlt die Mausbewegung zusammen
AFTER = 0.8                # so lange nach dem Loslassen wird noch nachgefuehrt, der Wurf kommt erst mit der Animation
GUNS, BALLS = 1, 2


class Sight(Radar):
    """Kennt alle Figuren und Geschosse."""

    def __init__(self, ue):
        super().__init__(ue, "PalCharacter", "PalBullet")
        self.characters, self.bullets = self.found.values()


def angles(d):
    """(Neigung, Richtung) in Grad"""
    return math.degrees(math.atan2(d[2], math.hypot(d[0], d[1]))), math.degrees(math.atan2(d[1], d[0]))


def vector(pitch, yaw, length=1.0):
    p, y = math.radians(pitch), math.radians(yaw)
    return length * math.cos(p) * math.cos(y), length * math.cos(p) * math.sin(y), length * math.sin(p)


def turn(a, b):
    """Kuerzester Weg von Winkel a nach b."""
    return (b - a + 180) % 360 - 180


class Shot:
    """Flugverhalten eines Geschosses. speed 0 = trifft sofort (Hitscan)."""

    def __init__(self, speed, top=0.0, gravity=0.0, delay=0.0):
        self.speed, self.top, self.gravity, self.delay = speed, top, gravity * GRAVITY, delay

    def path(self, v, t):
        """Ort nach t Sekunden, gerechnet wie im Spiel: erst gerade, dann mit Schwerkraft, begrenzt aufs Hoechsttempo."""
        fall = max(0.0, t - self.delay)
        if not self.top or not self.gravity or not fall:
            return v[0] * t, v[1] * t, v[2] * t - self.gravity * fall * fall / 2
        lead = min(t, self.delay)
        x, y, z = (c * lead for c in v)
        steps = max(1, round(fall * 60))
        dt = fall / steps
        for _ in range(steps):
            new = v[0], v[1], v[2] - self.gravity * dt
            size = math.hypot(*new)
            if size > self.top:
                new = tuple(c * self.top / size for c in new)
            x, y, z = (p + (a + b) / 2 * dt for p, a, b in zip((x, y, z), v, new))
            v = new
        return x, y, z

    def solve(self, gap, motion=(0, 0, 0)):
        """Startrichtung, mit der ein Ziel getroffen wird. gap = Abstand zum Ziel, motion = dessen Tempo. None = zu weit weg."""
        if not self.speed:
            size = math.hypot(*gap) or 1
            return tuple(c / size for c in gap)
        lift, t = (0.0, 0.0, 0.0), math.hypot(*gap) / self.speed
        for _ in range(25):
            goal = [g + m * t + l for g, m, l in zip(gap, motion, lift)]
            size = math.hypot(*goal) or 1
            t = size / self.speed
            if t > LONGEST:
                return None
            at = self.path(tuple(c / size * self.speed for c in goal), t)
            miss = [g + m * t - a for g, m, a in zip(gap, motion, at)]
            if math.hypot(*miss) < 3:
                return tuple(c / size for c in goal)
            lift = tuple(l + m for l, m in zip(lift, miss))
        return None


class AimBot(Feature):
    key, label, hint = "aim", "Aimbot", "Hilft beim Zielen: Waffen auf den Kopf, Sphären auf den Körper"
    interval, thread = 0, "aim"
    CHOICES = (("Aus", None), ("Waffen", GUNS), ("Sphären", BALLS), ("Beides", GUNS | BALLS))
    scale = GUNS | BALLS
    hold = 0                   # Taste (Windows-Code), die gehalten werden muss. 0 = greift immer beim Zielen und Schiessen

    # ---------- Ein und aus ----------
    def on(self, g, p):
        ue = g.ue
        self.sight, self.scanned, self.checked, self.clock = Sight(ue), 0, 0, game_clock(g, p)
        self.parts, self.shots, self.flying = {}, {}, {}
        people = g.table("DT_PalHumanParameter")
        self.foes = {k for k, row in people.items() if ue.fname(g.field("DT_PalHumanParameter", row, "AIResponse")) == "Kill_All"}
        self.weapon, self.kind, self.shot = 0, None, None
        self.target, self.picked, self.until, self.last = 0, 0, 0, 0
        self.busy, self.chosen_for = False, None
        self.push, self.seen, self.wrote, self.left, self.free = (0.0, 0.0), None, None, 0, False
        camera = ue.ptr(ue.off(p.pc, "PlayerCameraManager"))
        self.view = ue.off(camera, "CameraCachePrivate", "POV", "Location")
        self.look = ue.off(p.pc, "ControlRotation")
        self.hand, self.flags = ue.off(p.shooter, "HasWeapon"), ue.off(p.shooter, "IsAimingFlags")
        self.shooting = ue.off(p.shooter, "bIsShooting")
        self.root = ue.ptr(ue.off(p.pawn, "RootComponent"))
        hit = ue.props(ue.find_object("HitResult"))
        self.h_distance, self.h_part = hit["Distance"][0], hit["Component"][0]

    def off(self, g, p):
        self.target = 0

    def vec(self, ue, address, count=3):
        raw = ue.read(address, 8 * count) if address else None
        return struct.unpack(f"<{count}d", raw) if raw else None

    # ---------- Ablauf ----------
    def tick(self, g, p):
        ue, now = g.ue, self.clock()
        busy, before = self.aiming(g, p, now), self.busy
        self.busy = busy
        if self.hold and not busy and self.kind != "ball":
            self.until = 0  # Taste losgelassen: sofort Schluss. Eine gerade geworfene Sphaere wird noch ausgerichtet
        if busy and (now > self.until or not before):  # neu angelegt: neues Ziel, und schon fliegende Geschosse nicht anfassen
            self.target, self.flying, self.left, self.free, self.push, self.seen = 0, {}, 0, False, (0.0, 0.0), None
            self.sight.scan()
            self.new_bullets(ue, p)
        if busy:
            self.until = now + AFTER
        if now > self.until:
            self.interval = 0.02
            if now - self.scanned > 0.3:  # Objektliste aktuell halten
                self.scanned = now
                self.sight.scan()
            return
        self.interval = 0
        if now - self.scanned > 0.004:
            self.scanned = now
            self.sight.scan()
        moved = self.nudge(ue, now)
        if busy and self.target and moved > AWAY:  # der Spieler zieht selbst weg, er will ein anderes Ziel
            self.left, self.target, self.free = self.target, 0, True
        if busy and self.kind != self.chosen_for or not self.usable(ue, p):  # Waffe und Sphaere haben andere Ziele
            self.target = 0
            if busy and now - self.picked > (0.03 if self.free else 0.08) and not (self.free and moved > CALM):
                self.picked, self.chosen_for = now, self.kind
                self.target = self.pick(g, p)
                self.free = self.free and not self.target
        if self.target:
            self.correct(ue, p)
            if busy or self.kind == "ball" and not self.hold:
                self.steer(ue, now)
        self.last = now

    def aiming(self, g, p, now):
        ue = g.ue
        weapon = ue.ptr(self.hand)
        if weapon != self.weapon or now - self.checked > 0.5:
            self.checked = now
            self.weapon, (self.kind, self.shot) = weapon, self.load(g, weapon)
        if not self.kind or not self.scale & (GUNS if self.kind == "gun" else BALLS):
            return False
        if self.hold:
            return held(ue, self.hold)
        data, count = struct.unpack("<Qi", ue.read(self.flags, 12))
        raw = ue.read(data, 12 * count) if data and 0 < count < 9 else b""  # TMap<Vorrang, bool>
        return any(raw[12 * i + 1] for i in range(len(raw) // 12)) or self.kind == "gun" and bool(ue.u8(self.shooting))

    def load(self, g, weapon):
        """('gun' | 'ball' | None, Flugverhalten) der Waffe in der Hand."""
        ue = g.ue
        if not ue.alive(weapon):
            return None, None
        names = [ue.name(c) for c in ue.supers(ue.cls(weapon))]
        thrown = "BP_ThrowWeaponBase_C" in names
        if not thrown and "BP_MeleeWeaponBase_C" in names:
            return None, None
        out = g.inv.call(weapon, "GetThrowObjectClass" if thrown else "GetCurrentBulletClass")
        cls = next(iter(out.values())) if isinstance(out, dict) else out
        if not cls or "ThrowPal" in ue.name(cls):  # den eigenen Pal wirft man selbst
            return None, None
        if cls not in self.shots:
            names = [ue.name(c) for c in ue.supers(cls)]
            default = ue.default(cls)
            if ue.name(default) != "Default__" + names[0]:
                default = ue.find_object("Default__" + names[0])
            move = ue.ptr(ue.off(default, "ProjectileMovement")) if "PalBullet" in names else 0
            get = lambda n: ue.f32(ue.off(move, n))
            delay = ue.f64(ue.off(default, "EnableGravityInterval")) if "BP_ThrowObjectBase_C" in names else 0
            guided = "BP_HomingMissile_C" in names or move and get("HomingAccelerationMagnitude")   # sucht sich seinen Weg selbst: einfach draufhalten
            shot = Shot(0) if guided or not move else Shot(get("InitialSpeed") or get("MaxSpeed"), get("MaxSpeed"), get("ProjectileGravityScale"), delay)
            self.shots[cls] = "ball" if any(n.startswith(("BP_ThrowCapture", "BP_Capture")) for n in names) else "gun", shot
        return self.shots[cls]

    # ---------- Ziel ----------
    def about(self, ue, actor):
        """Feste Adressen einer Figur: Mitte, Schwachstelle, Tempo, HP, Besitzer, versteckt."""
        if actor not in self.parts:
            comp = ue.ptr(ue.off(actor, "CharacterParameterComponent"))
            par = ue.ptr(ue.off(comp, "IndividualParameter")) if comp else 0
            root, move = ue.ptr(ue.off(actor, "RootComponent")), ue.ptr(ue.off(actor, "CharacterMovement"))
            controller = ue.ptr(ue.off(actor, "Controller"))
            if not (par and root and move and controller):
                return None  # wird gerade erst geladen
            head = 0
            for part in ue.items(ue.off(actor, "BlueprintCreatedComponents")):
                if part and ue.name(ue.cls(part)).startswith("PalBodyParts") and ue.u8(ue.off(part, "BodyPartsType")) == 0:
                    head = head or ue.spot(part)
            self.parts[actor] = {
                "body": ue.spot(root), "head": head, "motion": ue.off(move, "Velocity"), "hp": ue.off(par, "SaveParameter", "Hp"),
                "owner": [ue.off(par, "SaveParameter", n) for n in ("OwnerPlayerUId", "SlotId")], "player": ue.u8(ue.off(par, "SaveParameter", "IsPlayer")),
                "hidden": ue.off(actor, "bHidden"), "caught": ue.off(comp, "IsCapturedProcessing"), "battle": ue.off(actor, "bIsBattleMode"),
                "pal": "MonsterAIController_Wild" in ue.name(ue.cls(controller)),
                "foe": ue.fname(ue.off(par, "SaveParameter", "CharacterID")) in self.foes}
        return self.parts[actor]

    def alive(self, ue, actor):
        """Angaben ueber ein lohnendes Ziel: lebt, ist frei, sichtbar und steckt nicht schon in einer Sphaere."""
        info = self.about(ue, actor) if actor in self.sight.characters else None
        return info if info and not info["player"] and (ue.i64(info["hp"]) or 0) > 0 and not (ue.u8(info["hidden"]) or 0) & 0x80 \
            and not ue.u8(info["caught"]) and all(ue.read(a, 16) == bytes(16) for a in info["owner"]) else None

    def usable(self, ue, p):
        info = self.alive(ue, self.target) if self.target else None
        return info and math.dist(self.vec(ue, info["body"]), self.vec(ue, ue.spot(self.root))) < REACH[self.kind] * 120

    def pick(self, g, p):
        """Ziel, das dem Fadenkreuz am naechsten liegt und nicht verdeckt ist."""
        ue, found = g.ue, []
        self.parts = {a: v for a, v in self.parts.items() if a in self.sight.characters}
        x, y, z, pitch, yaw, _ = self.vec(ue, self.view, 6)
        me = self.vec(ue, ue.spot(self.root))
        for actor in tuple(self.sight.characters):
            info = self.alive(ue, actor) if actor != p.pawn else None
            if not info or not info["pal"] and (self.kind == "ball" or not (info["foe"] or ue.u8(info["battle"]))):
                continue  # Haendler und Dorfbewohner bleiben in Ruhe, solange sie nicht kaempfen
            spot = self.vec(ue, self.kind == "gun" and info["head"] or info["body"])
            far = math.dist(spot, me) / 100
            if far > REACH[self.kind]:
                continue
            up, side = angles((spot[0] - x, spot[1] - y, spot[2] - z))
            off = math.hypot(turn(pitch, up), turn(yaw, side) * math.cos(math.radians(up)))
            if off < (BACK if actor == self.left else NEARBY if self.free else CONE):
                found.append((off + far * 0.05, actor, info))
        for _, actor, info in sorted(found, key=lambda f: f[0])[:3]:
            if self.clear(g, p, actor, me, self.vec(ue, self.kind == "gun" and info["head"] or info["body"])):
                return actor
        return 0

    def clear(self, g, p, actor, me, spot):
        """Freie Schusslinie von der Figur aus. Die Kamera steht weiter hinten und wuerde anderes sehen."""
        r = g.inv.static("KismetSystemLibrary", "LineTraceSingle", WorldContextObject=p.pawn, Start=struct.pack("<3d", me[0], me[1], me[2] + 60),
                         End=struct.pack("<3d", *spot), bIgnoreSelf=1)
        if not r["ReturnValue"]:
            return True
        part = g.ue.weak_of(r["OutHit"][self.h_part:self.h_part + 8])
        return g.ue.outer(part) == actor or struct.unpack_from("<f", r["OutHit"], self.h_distance)[0] > math.dist(me, spot) - 60

    def solution(self, ue, start, shot):
        """Startrichtung vom Punkt start zum Ziel."""
        info = self.about(ue, self.target)
        spot = self.vec(ue, self.kind == "gun" and info["head"] or info["body"])
        gap = [a - b for a, b in zip(spot, start)]
        return gap, shot.solve(gap, self.vec(ue, info["motion"]) or (0, 0, 0))

    # ---------- Kamera ----------
    def nudge(self, ue, now):
        """Wie viel Grad hat der Spieler die Kamera gerade selbst bewegt? Das ist der Unterschied zu dem, was der Aimbot zuletzt
        eingestellt hat. Steht sie noch genau wie davor, kam das im Spiel nur nicht an. Nicht einfach den kleineren Unterschied
        nehmen: Ziehen und Gegenlenken heben sich sonst auf, und er laesst nie los."""
        look = self.vec(ue, self.look, 2)
        if self.seen:
            base = look if look == self.seen else self.wrote or self.seen
            up, side = turn(base[0], look[0]), turn(base[1], look[1])
            if up > 0 and self.kind == "gun" and ue.u8(self.shooting):
                up *= 0.3  # das ist meistens nur der Rueckstoss
            fade = math.exp(-min(max(now - self.last, 0), 0.5) / MEMORY)
            self.push = self.push[0] * fade + up, self.push[1] * fade + side * math.cos(math.radians(look[0]))
        self.seen, self.wrote = look, None
        return math.hypot(*self.push)

    def steer(self, ue, now):
        me = self.vec(ue, ue.spot(self.root))
        start = me[0], me[1], me[2] + 40  # ungefaehr die Hand, genau wird beim Abschuss gerechnet
        gap, direction = self.solution(ue, start, self.shot)
        if not direction:
            return
        size = math.hypot(*gap)
        eye = self.vec(ue, self.view)
        pitch, yaw = angles([s + d * size - e for s, d, e in zip(start, direction, eye)])
        old_pitch, old_yaw, _ = self.vec(ue, self.look)
        ease = 1 - math.exp(-min(now - self.last, 0.05) / 0.025)  # zuegig, aber ohne Sprung
        new = old_pitch + turn(old_pitch, pitch) * ease, old_yaw + turn(old_yaw, yaw) * ease
        ue.write(self.look, struct.pack("<2d", *new))
        self.wrote = new

    # ---------- Geschosse ----------
    def new_bullets(self, ue, p):
        """[(Adresse des Tempos, Tempo, Ort)] eigener Geschosse, die gerade losgeflogen sind."""
        out = []
        for b in tuple(self.sight.bullets):
            if b not in self.flying:
                move, root = ue.ptr(ue.off(b, "ProjectileMovement")), ue.ptr(ue.off(b, "RootComponent"))
                owner, shooter = ue.ptr(ue.off(b, "Owner")), ue.ptr(ue.off(b, "Instigator"))
                if not (move and root and (owner or shooter)):
                    continue  # noch nicht fertig erzeugt
                mine = owner in (self.weapon, p.pawn) or shooter == p.pawn
                self.flying[b] = [ue.off(move, "Velocity") if mine else 0, ue.spot(root), 0]
            address, place, before = self.flying[b]
            v = self.vec(ue, address)
            if not v:
                continue
            speed = math.hypot(*v)
            self.flying[b][2] = speed
            if speed > 100 > before:  # auch wiederverwendete Kugeln starten aus dem Stand
                out.append((address, v, self.vec(ue, place)))
        for b in [b for b in self.flying if b not in self.sight.bullets]:
            del self.flying[b]
        return out

    def correct(self, ue, p):
        """Gibt frisch abgefeuerten Geschossen die berechnete Richtung. Eine Schrotladung wird als Ganzes gedreht."""
        fresh = self.new_bullets(ue, p)
        if not fresh or not self.shot.speed:
            return
        speed = math.hypot(*fresh[0][1])
        shot = Shot(speed, self.shot.top, self.shot.gravity / GRAVITY, self.shot.delay)
        self.shot.speed = speed  # manche Waffen aendern das Tempo ihrer Geschosse
        _, direction = self.solution(ue, fresh[0][2], shot)
        if not direction:
            return
        middle = angles([sum(f[1][i] for f in fresh) for i in range(3)])
        up, side = (turn(a, b) for a, b in zip(middle, angles(direction)))
        if math.hypot(up, side) > 40:
            return  # der Schuss galt offensichtlich etwas anderem
        for address, v, _ in fresh:
            pitch, yaw = angles(v)
            ue.write(address, struct.pack("<3d", *vector(pitch + up, yaw + side, math.hypot(*v))))
