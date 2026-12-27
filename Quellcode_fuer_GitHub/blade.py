"""Klingentanz: Bei jedem Schlag mit einer Nahkampfwaffe steht die Figur woanders um den Gegner herum.

Das Spiel spielt eine Schlagfolge als einen Bewegungsablauf mit einem Abschnitt je Schlag ab. Faengt ein Abschnitt an, bleiben noch 0,25 bis
0,4 s, bis die Klinge trifft. In dieser Zeit wechselt die Figur den Platz und dreht sich zum Gegner. Die Kamera gleitet derweil hinterher, sonst
wird einem schwindelig.
"""
import bisect
import math
import re
import struct
import time

from features import Feature
from fun import GONE
from powers import HALF, WALKING, FALLING, FLYING, vec

TOOLS = "axe", "torch", "lantern", "mining", "drone", "fishing", "cutter"   # Nahkampfwaffen, mit denen man nicht kaempft
RADIUS = 34                # der Figur, cm
STEP = 144                 # Grad von Schlag zu Schlag: fuenf Schlaege zeichnen einen Stern um den Gegner
UNEVEN, DROP = 150, 1000   # so weit darf der Boden vom Gegner abweichen, und so hoch darf ein fliegender schweben (cm)
HOVER, FALL = 120, 40      # ab da schwebt er, und so weit faellt die Figur, bis die Klinge trifft (cm)
WATER, WADE = 6, 50        # Strahlen auf diesem Kanal treffen nur Wasser, und so tief darf es sein (cm)
SOFT, FIRM, NORMAL = 4.0, 40.0, 20.0    # Tempo der Kamera beim Tanz, und ab wann man das Nachziehen nicht mehr sieht
SECOND = 0.3               # so weit ist die Wiederholung, wenn der erste Hieb getroffen hat und der zweite ausholt
EASE = 0.8                 # Sekunden, in denen sie danach wieder fest wird


class Blade(Feature):
    key, label = "blade", "Klingentanz"
    hint = "Jeder Schlag mit Schwert, Speer oder Keule trifft aus einer anderen Richtung. Du teleportierst dich dabei um den Gegner"
    interval, thread = 0, "blade"
    CHOICES = (("Aus", None), ("Ein Gegner", False), ("Von Gegner zu Gegner", True))
    scale, REACH, STAY = False, 15, 1.2   # reihum?, Meter bis zum ersten Schlag, Sekunden, die ein Tanz nach dem letzten Schlag weitergeht

    def __init__(self):
        self.weapon, self.armed, self.target, self.lag, self.loose = 0, False, 0, None, False

    def on(self, g, p):
        ue = g.ue
        self.weapon, self.armed, self.target, self.last, self.until, self.angle = 0, False, 0, None, 0, None
        self.clip, self.lap = (0, 0), 0
        self.cuts, self.struck, self.gliding = {}, {}, False   # {Bewegungsablauf: Anfang jedes Schlags}, {Gegner: Schlaege}
        self.hand, self.shooting = ue.off(p.shooter, "HasWeapon"), ue.off(p.shooter, "bIsShooting")
        self.anim = ue.ptr(ue.off(ue.ptr(ue.off(p.pawn, "Mesh")), "AnimScriptInstance"))
        self.lag = self.spring(ue, p)
        hit = ue.props(ue.find_object("HitResult"))
        self.at = {n: hit[n][0] for n in ("ImpactPoint", "Component", "Distance")}

    def tick(self, g, p):
        ue, now = g.ue, time.perf_counter()
        weapon = ue.ptr(self.hand)
        if weapon != self.weapon:
            names = [ue.name(c) for c in ue.supers(ue.cls(weapon))] if ue.alive(weapon) else [""]
            self.weapon, self.armed = weapon, "BP_MeleeWeaponBase_C" in names and not any(t in names[0].lower() for t in TOOLS)
        cut = self.cut(ue) if self.armed else None
        if cut and cut != self.last:
            self.strike(g, p, now)
        if cut:
            self.until = now + self.STAY
        self.last = cut
        if self.loose and not cut:
            self.turning(g, p, True)
        if self.gliding:
            self.settle(ue, now)
        self.interval = 0 if self.armed else 0.1

    def turning(self, g, p, free):
        """Beim Schlagen dreht das Spiel die Figur in jedem Bild in die Blickrichtung. Fuer den Tanz muss es das lassen."""
        self.loose = not free
        if free:
            g.inv.call(p.shooter, "ResetOverrideRotationFlags")
        else:
            return p.shooter, "SetOverrideRotationFlags", {"bUseControllerRotationYaw": 0, "bOrientRotationToMovement": 0}

    def cut(self, ue):
        """(Ablauf, wievielter Durchlauf, wievielter Schlag darin) der laufenden Schlagfolge."""
        clips, spot = ue.layout.clips, ue.layout.clip_at
        raw = ue.read(self.anim + clips, 12)
        data, count = struct.unpack("<Qi", raw) if raw else (0, 0)
        entry = ue.ptr(data + 8 * (count - 1)) if 0 < count < 16 else 0
        montage, at = (ue.ptr(entry), ue.f32(entry + spot)) if entry else (0, None)
        if not montage or at is None or not ue.u8(self.shooting):
            return None
        if montage not in self.cuts:
            self.cuts[montage] = self.sections(ue, montage)
        starts, (old, reached) = self.cuts[montage], self.clip
        if entry != old or at < reached - 0.1:   # beginnt oder faengt wieder von vorn an
            self.lap += 1
        self.clip = entry, at
        return (self.lap, bisect.bisect(starts, at + 0.001)) if starts else None

    def sections(self, ue, montage):
        """Wann im Ablauf jeder Schlag anfaengt. Leer, wenn es keine Schlagfolge ist."""
        if not ue.isa(montage, "AnimMontage") or not re.search("Combo|Attack", ue.name(montage)):
            return []
        parts, kind = ue.off(montage, "CompositeSections"), ue.find_object("CompositeSection")
        data, count = struct.unpack("<Qi", ue.read(parts, 12))
        name, start = (ue.props(kind)[n][0] for n in ("SectionName", "LinkValue"))
        parts = {data + i * ue.size("CompositeSection") for i in range(min(count, 12))}
        loops = {part for part in parts if ue.fname(part + name) == "Loop"}   # Keulen: zwei Hiebe, die sich wiederholen
        begin, end = [ue.f32(part + start) for part in loops], ue.f32(ue.off(montage, "SequenceLength"))
        return sorted([ue.f32(part + start) for part in parts - loops] + [at + SECOND * (end - at) for at in begin])

    # ---------- Gegner ----------
    def foes(self, g, p, radius):
        """{Figur: (Mitte des sichtbaren Koerpers, Halbmesser, Unterkante, fliegt sie?)} aller Gegner im Umkreis. Menschen zaehlen nur, wenn
        sie kaempfen. Der Standpunkt hilft nicht: Bei Voegeln haengt der Koerper viele Meter darueber."""
        ue, out, me = g.ue, {}, g.position(p.pawn)
        for actor in g.live("PalCharacter"):
            try:
                control, spot = ue.ptr(ue.off(actor, "Controller")), g.position(actor)
                if actor == p.pawn or not control or math.dist(spot, me) > radius * 100:
                    continue
                par = ue.ptr(ue.off(ue.ptr(ue.off(actor, "CharacterParameterComponent")), "IndividualParameter"))
                if g.tame(par) or (ue.i64(ue.off(par, "SaveParameter", "Hp")) or 0) <= 0 or ue.u8(ue.off(actor, "bHidden")) & 0x80 \
                        or "MonsterAIController_Wild" not in ue.name(ue.cls(control)) and not ue.u8(ue.off(actor, "bIsBattleMode")):
                    continue
                x, y, z, wide, deep, tall = struct.unpack("<6d", ue.read(ue.ptr(ue.off(actor, "Mesh")) + ue.layout.bounds, 48))
                flies = ue.u8(ue.off(ue.ptr(ue.off(actor, "CharacterMovement")), "MovementMode")) == FLYING or z - tall > spot[2] + HOVER
                out[actor] = (x, y, z), 0.3 * (wide + deep), z - tall, flies
            except GONE:
                continue
        return out

    def pick(self, g, p, foes):
        """Bleibt beim alten Gegner, sonst nimmt er den, der am naechsten steht und am besten in der Blickrichtung liegt."""
        if self.target in foes and not self.scale:
            return self.target
        me, look = g.position(p.pawn), math.radians(g.facing(p))

        def rank(actor):
            x, y, z = (a - b for a, b in zip(foes[actor][0], me))
            away = abs((math.atan2(y, x) - look + math.pi) % (2 * math.pi) - math.pi)
            return self.struck.get(actor, 0) if self.scale else 0, math.hypot(x, y, z) / 100 + 4 * away
        return min(foes, key=rank, default=0)

    # ---------- Platzwechsel ----------
    def strike(self, g, p, now):
        ue = g.ue
        if ue.u8(ue.off(p.move, "MovementMode")) not in (WALKING, FALLING, FLYING):
            return   # schwimmt, klettert oder reitet
        if now > self.until:
            self.target, self.struck, self.angle = 0, {}, None
        foes = self.foes(g, p, self.REACH)
        target = self.pick(g, p, foes)
        if not target:
            return
        me, (spot, wide, low, flies) = g.position(p.pawn), foes[target]
        if self.angle is None or target != self.target and not self.scale:
            self.angle = math.degrees(math.atan2(me[1] - spot[1], me[0] - spot[0])) - STEP   # der erste Schlag kommt von da, wo man steht
        self.target, self.struck[target] = target, self.struck.get(target, 0) + 1
        found = self.place(g, p, target, spot, max(wide, 30) + RADIUS + 70, low, flies)
        if not found:
            return
        self.angle, new = found
        yaw = math.degrees(math.atan2(spot[1] - new[1], spot[0] - new[0]))
        self.glide(ue, True, SOFT)
        ue.write(ue.off(p.move, "Velocity"), bytes(24))
        g.inv.chain(self.turning(g, p, False), (p.pawn, "K2_SetActorLocationAndRotation",
                                                {"NewLocation": vec(*new), "NewRotation": vec(0, yaw, 0), "bSweep": 0, "bTeleport": 1}))

    def place(self, g, p, target, spot, far, low, flies):
        """(Winkel, Ort) der naechsten freien Stelle um den Gegner: Sie hat Boden, und nichts steht dazwischen."""
        ue, inv, top, deep = g.ue, g.inv, low + UNEVEN, low - (DROP if flies else UNEVEN)
        angles = [self.angle + STEP * i + (0 if i < 5 else 36) for i in range(1, 10)]
        spots = [(spot[0] + far * math.cos(math.radians(a)), spot[1] + far * math.sin(math.radians(a))) for a in angles]
        rays = [((x, y, top), (x, y, deep), channel) for channel in (0, WATER) for x, y in spots]
        rays += [((x, y, spot[2] if flies else low + HALF), spot, 0) for x, y in spots]
        _, params, size = inv.function(inv.library("KismetSystemLibrary"), "SphereTraceSingle")
        off, frames = {q[0]: q[2] for q in params}, []
        for start, end, channel in rays:
            f = bytearray(size)
            struct.pack_into("<Q", f, off["WorldContextObject"], p.pawn)
            struct.pack_into("<3d", f, off["Start"], *start)
            struct.pack_into("<3d", f, off["End"], *end)
            struct.pack_into("<f", f, off["Radius"], 25)
            f[off["TraceChannel"]], f[off["bIgnoreSelf"]] = channel, 1
            frames.append(bytes(f))
        hits = []
        for r in inv.batch("KismetSystemLibrary", "SphereTraceSingle", frames):
            hit = off["OutHit"]
            part = ue.weak_of(r[hit + self.at["Component"]:hit + self.at["Component"] + 8])
            hits.append((struct.unpack_from("<3d", r, hit + self.at["ImpactPoint"])[2], struct.unpack_from("<f", r, hit + self.at["Distance"])[0],
                         ue.outer(part) if part else 0) if r[off["ReturnValue"]] else None)
        n = len(spots)
        for angle, (x, y), floor, water, wall in zip(angles, spots, hits, hits[n:], hits[2 * n:]):
            if floor and floor[1] > 1 and (not water or water[0] < floor[0] + WADE) and (not wall or wall[2] == target):
                z = floor[0] + HALF + 3
                return angle % 360, (x, y, max(z, spot[2] + FALL) if flies else z)
        return None

    # ---------- Kamera ----------
    @staticmethod
    def spring(ue, p):
        """(Adresse des Schalters, des Tempos) fuer das Nachziehen der Kamera, das im Spiel normalerweise aus ist."""
        arm = ue.ptr(ue.off(p.pawn, "CameraBoom"))
        return ue.off(arm, "bDefaultEnableCameraLag"), ue.off(arm, "DefaultCameraLagSpeed")

    def glide(self, ue, on, speed):
        self.gliding = on
        ue.w_f32(self.lag[1], speed)
        ue.w_u8(self.lag[0], on)

    def settle(self, ue, now):
        """Nach dem Tanz wird die Kamera allmaehlich wieder fest, sonst ruckt sie."""
        done = (now - self.until) / EASE
        if done >= 1:
            self.glide(ue, False, NORMAL)
        elif done > 0:
            self.glide(ue, True, SOFT * (FIRM / SOFT) ** done)

    def off(self, g, p):
        g.inv.call(p.shooter, "ResetOverrideRotationFlags")
        self.lag = self.spring(g.ue, p)
        self.glide(g.ue, False, NORMAL)
        self.loose, self.target = False, 0
