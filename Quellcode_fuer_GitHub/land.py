"""Gelaendekarte rund um die Figur: Baumstaemme, Felsen, Waende und Abbruchkanten.

Tastet in 16 Richtungen erst den Boden ab (zu steil, zu tief?) und schiebt dann eine Kugel in Koerpergroesse am Boden
entlang (Stamm oder Fels im Weg?). Das sind zwei Bilder Arbeit. Alles bleibt ein paar Sekunden gemerkt, auch wenn man sich
bewegt, und jeder zweite Durchgang schaut in die Luecken des vorigen.
"""
import math
import struct
import time

import numpy as np

REACH = (1.5, 3.0, 5.0, 7.5, 10.0)   # Stuetzstellen in Metern
FEET, HIP, BALL = 0.9, 0.95, 0.35    # Mitte bis Boden, Hoehe und Radius der Kugel
WALL, EDGE = 0.45, 1.1               # so nah darf die Mitte der Figur heran
KEEP = 6.0                           # Sekunden, bis etwas nicht mehr Gesehenes vergessen wird


class Land:
    def __init__(self, g, p):
        self.g, self.p, self.known, self.turn, self.pawns = g, p, {}, 0, {}
        self.points = np.zeros((0, 4))     # x, y (Welt, m), Radius, Abbruchkante?
        self.floors, self.floor = {}, np.zeros((0, 3))  # Bodenhoehen ringsum: x, y, z (Welt, m)
        self.free = np.zeros((0, 3))       # und davon die, zu denen nichts im Weg ist
        props = {k: v[0] for k, v in g.ue.props(g.ue.find_object("HitResult")).items()}
        self.at, self.steep, self.part = props["ImpactPoint"], props["ImpactNormal"], props["Component"]
        self.calls = {}
        for name in ("LineTraceSingle", "SphereTraceSingle"):
            _, params, size = g.inv.function(g.ue.find_object("Default__KismetSystemLibrary"), name)
            self.calls[name] = size, {q[0]: q[2] for q in params}

    def traces(self, name, lines):
        """lines: [(Anfang, Ende)] in Metern. Liefert je Linie None oder (Punkt, Steigung nach oben 0..1, Bauteil)."""
        size, off = self.calls[name]
        frames = []
        for a, b in lines:
            f = bytearray(size)
            struct.pack_into("<Q", f, off["WorldContextObject"], self.p.pawn)
            struct.pack_into("<3d", f, off["Start"], *(v * 100 for v in a))
            struct.pack_into("<3d", f, off["End"], *(v * 100 for v in b))
            f[off["bIgnoreSelf"]] = 1
            if "Radius" in off:
                struct.pack_into("<f", f, off["Radius"], BALL * 100)
            frames.append(bytes(f))
        out, hit = [], off["OutHit"]
        for r in self.g.inv.batch("KismetSystemLibrary", name, frames):
            if not r[off["ReturnValue"]]:
                out.append(None)
                continue
            at = struct.unpack_from("<3d", r, hit + self.at)
            out.append(([v / 100 for v in at], struct.unpack_from("<3d", r, hit + self.steep)[2], r[hit + self.part:hit + self.part + 8]))
        return out

    def living(self, weak):
        """Pals, Menschen und herumliegende Gegenstaende zaehlen nicht als Hindernis."""
        if weak not in self.pawns:
            ue = self.g.ue
            part = ue.weak_of(weak)
            owner = ue.outer(part) if part else 0
            self.pawns[weak] = bool(owner) and (ue.isa(owner, "PalCharacter") or "DropItem" in ue.name(ue.cls(owner)))
        return self.pawns[weak]

    def scan(self, me):
        """me: Mitte der Figur in Metern."""
        self.turn ^= 1
        angles = [(i + self.turn / 2) * math.pi / 8 for i in range(16)]
        ways = [(math.cos(a), math.sin(a)) for a in angles]
        spot = lambda w, s, z: (me[0] + w[0] * s, me[1] + w[1] * s, z)
        floor = self.traces("LineTraceSingle", [(spot(w, s, me[2] + min(0.5 + 0.8 * s, 5)), spot(w, s, me[2] - 3 - s)) for w in ways for s in REACH])
        found, sweeps, floors, legs = [], [], [(me[0], me[1], me[2] - FEET, -1, 0)], []
        for i, w in enumerate(ways):
            high, last = me[2] - FEET, 0.0
            for k, s in enumerate(REACH):
                hit, step = floor[i * len(REACH) + k], s - last
                rise = hit[0][2] - high if hit else -99
                if hit and self.living(hit[2]):
                    rise, hit = 0, None
                if rise < -(0.6 + 0.8 * step):
                    found.append((*spot(w, last + min(0.4 * step, 0.8), 0)[:2], EDGE, 1))
                    break
                if rise > 0.3 + 0.95 * step:
                    sweeps.append((spot(w, last, high + HIP), spot(w, s, high + HIP)))  # Fels oder Hang: wo genau?
                    legs.append((i, k))
                    break
                new = high + rise
                sweeps.append((spot(w, last, high + HIP), spot(w, s, new + HIP)))
                legs.append((i, k))
                if step > 1.6:  # dazwischen auch noch eine Stelle, dann muss niemand weiter weg als noetig
                    floors.append((*spot(w, (last + s) / 2, 0)[:2], (high + new) / 2, i, k))
                high, last = new, s
                floors.append((*spot(w, s, 0)[:2], new, i, k))
        blocked = {}
        for (i, k), hit in zip(legs, self.traces("SphereTraceSingle", sweeps)):
            if hit and hit[1] < 0.6 and not self.living(hit[2]):
                found.append((*hit[0][:2], WALL, 0))
                blocked[i] = min(k, blocked.get(i, 99))
        now = time.monotonic()
        for x, y, z, i, k in floors:
            self.floors[round(x), round(y)] = x, y, z, now, k < blocked.get(i, 99)
        self.floors = {k: v for k, v in self.floors.items() if now - v[3] < KEEP and math.hypot(v[0] - me[0], v[1] - me[1]) < 15}
        self.floor = np.array([v[:3] for v in self.floors.values()]).reshape(-1, 3)
        self.free = np.array([v[:3] for v in self.floors.values() if v[4]]).reshape(-1, 3)
        for x, y, radius, edge in found:
            self.known[round(x * 2), round(y * 2), edge] = x, y, radius, edge, now
        self.known = {k: v for k, v in self.known.items() if now - v[4] < KEEP and math.hypot(v[0] - me[0], v[1] - me[1]) < 25}
        self.points = np.array([v[:4] for v in self.known.values()]).reshape(-1, 4)

    def bump(self, x, y):
        """Hier haengt die Figur fest, auch wenn die Karte nichts zeigt."""
        self.known[round(x * 2), round(y * 2), 0] = x, y, 0.6, 0, time.monotonic()
        self.points = np.array([v[:4] for v in self.known.values()]).reshape(-1, 4)

    def rise(self, me, spots):
        """Wie viel hoeher (oder tiefer) als bei me liegt der Boden an den Stellen spots (N, 2)? Meter, unbekannt = 0."""
        floor = self.floor
        if not len(floor):
            return np.zeros(len(spots))
        far = np.hypot(floor[:, 0] - spots[:, :1], floor[:, 1] - spots[:, 1:])
        k = far.argmin(1)
        return np.where(far.min(1) < 2, floor[k, 2] - me[2], 0)

    def places(self, me, reach):
        """Freie Stellen auf dem Boden, hoechstens reach Meter weg: (Ort relativ zur Figur, Bodenhoehe in der Welt)."""
        free, points = self.free, self.points
        ways = free[:, :2] - me[:2]
        far = np.hypot(ways[:, 0], ways[:, 1])
        good = (far > 1) & (far < reach)
        if len(points):  # nicht direkt an einen Stamm oder eine Kante
            gap = np.hypot(free[:, :1] - points[:, 0], free[:, 1:2] - points[:, 1]) - points[:, 2]
            good &= gap.min(1) > 0.3
        return ways[good], free[good, 2]

    def near(self, me):
        """Hindernisse relativ zur Figur, nur was in der naechsten Sekunde zaehlt."""
        points = self.points
        if not len(points):
            return points
        points = points - (me[0], me[1], 0, 0)
        return points[np.hypot(points[:, 0], points[:, 1]) < 11]
