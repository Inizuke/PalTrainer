"""Nimmt Gras und Blumen weg, die durch Gebautes wachsen. Im Spielstand steht davon nichts, nach dem naechsten Laden ist alles wieder da.

Das Spiel hat zwei Sorten Zierpflanzen: einzeln gepflanzte, von denen genau die im Weg verschwinden, und Gras, das die Landschaft selbst
streut. Davon kennt das Spiel keine einzelnen Halme mehr, deshalb verschwindet es rund um Gebautes ganz. Baeume, Felsen und alles zum Sammeln
bleiben, denn nur Zierpflanzen haben keine Kollision."""
import struct

import numpy as np

import shapes
from build import Architect
from features import Feature

STEP = 25                       # Raster in cm
REACH = 25000                   # weiter weg sieht man kein Gras mehr
AROUND = 30                     # so viel Rand bleibt frei, Blueten sind breiter als ihr Stiel
BELOW, ABOVE = 250, 60          # so weit unter und ueber dem Bauteil darf die Pflanze im Boden stecken
FLOORS = ("foundation", "roof", "stair")
BATCH = 4000                    # so viele Pflanzen je Aufruf


def footprint(item):
    """Grundflaechen eines Bauteils als [x0, y0, x1, y1] oder nichts, wenn es keinen Boden bedeckt."""
    if item in shapes.boxes():
        return [(b[0], b[1], b[3], b[4]) for b in shapes.boxes()[item][1:] if b[2] < 60]
    return [(-200, -200, 200, 200)] if any(f in item.lower() for f in FLOORS) else []


class Mower:
    def __init__(self):
        self.done, self.built, self.areas, self.hidden = {}, None, None, {}     # hidden: {Bauteil: Byte mit bVisible}

    def cover(self, g, spot):
        """Raster (Ecke, tiefster, hoechster Punkt je Feld) der bebauten Flaeche rund um spot."""
        n = 2 * REACH // STEP
        low, high = np.full((n, n), np.inf, "f4"), np.full((n, n), -np.inf, "f4")
        ox, oy = spot[0] - REACH, spot[1] - REACH
        for m in self.built:
            at, turn, _ = Architect.pose(g, m)
            if abs(at[0] - spot[0]) > REACH - 1500 or abs(at[1] - spot[1]) > REACH - 1500:
                continue
            x, y, z, w = turn
            yaw = np.arctan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
            c, s = np.cos(yaw), np.sin(yaw)
            for x0, y0, x1, y1 in footprint(Architect.kind(g, m)):
                u, v = np.meshgrid(np.arange(x0 - AROUND, x1 + AROUND + STEP / 2, STEP / 2), np.arange(y0 - AROUND, y1 + AROUND + STEP / 2, STEP / 2))
                i, j = ((at[0] + u * c - v * s - ox) // STEP).astype(int), ((at[1] + u * s + v * c - oy) // STEP).astype(int)
                np.minimum.at(low, (i, j), at[2])
                np.maximum.at(high, (i, j), at[2])
        return ox, oy, low, high

    def plants(self, g):
        """({Bauteil des Spiels: (Adresse, Anzahl)} aller einzeln gepflanzten Zierpflanzen, [Bauteile mit Gras der Landschaft])"""
        ue, single, spread = g.ue, {}, []
        for c in g.live("HierarchicalInstancedStaticMeshComponent"):
            if ue.isa(c, "FoliageInstancedStaticMeshComponent"):
                if not ue.u8(ue.off(c, "BodyInstance", "CollisionEnabled")):
                    at, count = struct.unpack("<Qi", ue.read(ue.off(c, "PerInstanceSMData"), 12))
                    if at and count > 0:
                        single[c] = at, count
            elif ue.isa(ue.outer(c), "LandscapeProxy") and (ue.i32(ue.off(c, "InstanceCountToRender")) or 0) > 0:
                spread.append(c)
        return single, spread

    def built_on(self, g, component):
        """Steht dort, wo dieses Gras waechst, etwas Gebautes?"""
        ox, oy, low, _ = self.areas
        x, y, z, dx, dy, dz = struct.unpack("<6d", g.ue.read(component + g.ue.layout.bounds, 48))
        part = low[max(int((x - dx - ox) // STEP), 0):max(int((x + dx - ox) // STEP), 0), max(int((y - dy - oy) // STEP), 0):max(int((y + dy - oy) // STEP), 0)]
        return bool((np.abs(part[np.isfinite(part)] - z) < dz + BELOW).any())

    @staticmethod
    def look(g, component):
        """Das Byte, in dem auch bVisible steckt."""
        return g.ue.u8(g.ue.off(component, "bVisible"))

    @staticmethod
    def show(g, component, on):
        g.inv.call(component, "SetVisibility", bNewVisibility=on, bPropagateToChildren=0)

    def restore(self, g):
        """Zeigt das Gras der Landschaft wieder. Einzeln Gepflanztes kommt beim naechsten Laden."""
        for c in set(self.hidden) & set(self.plants(g)[1]):
            self.show(g, c, 1)
        self.hidden = {}

    def mow(self, g, p):
        """Entfernt, was durch Gebautes waechst. Liefert, wie viele Pflanzen es waren. Ohne Aenderung kostet das fast nichts."""
        ue, built = g.ue, Architect.world(g)
        spot = g.position(p.pawn)
        if built != self.built or np.hypot(spot[0] - self.areas[0] - REACH, spot[1] - self.areas[1] - REACH) > REACH / 4:
            self.built, self.done = built, {}
            self.areas = self.cover(g, spot)
        ox, oy, low, high = self.areas
        gone = 0
        single, spread = self.plants(g)
        hidden, self.hidden = self.hidden, {}
        for c in spread:
            wanted = self.built_on(g, c)
            if wanted != (c in hidden and hidden[c] == self.look(g, c)):      # das Spiel vergibt Adressen neu, dann stimmt das Byte nicht
                self.show(g, c, not wanted)
            if wanted:
                self.hidden[c] = self.look(g, c)
        for c, (at, count) in single.items():
            if self.done.get(c) == (at, count):
                continue
            raw = ue.read(at, count * 128)
            place = struct.unpack("<3d", ue.read(ue.spot(c), 24))
            if not raw:
                continue
            spots = np.frombuffer(raw, "<f8").reshape(-1, 16)[:, 12:15] + place
            i, j = ((spots[:, 0] - ox) // STEP).astype(int), ((spots[:, 1] - oy) // STEP).astype(int)
            near = np.flatnonzero((i >= 0) & (j >= 0) & (i < len(low)) & (j < len(low)))
            z = spots[near, 2]
            hit = near[(z > low[i[near], j[near]] - BELOW) & (z < high[i[near], j[near]] + ABOVE)]
            for part in np.array_split(hit[::-1], len(hit) // BATCH + 1):     # von hinten, damit die uebrigen Nummern gueltig bleiben
                if len(part):
                    g.inv.call(c, "RemoveInstances", InstancesToRemove=[struct.pack("<i", k) for k in part])
            gone += len(hit)
            self.done[c] = struct.unpack("<Qi", ue.read(ue.off(c, "PerInstanceSMData"), 12))
        return gone


class NoGrass(Feature):
    key, label, hint = "nograss", "Kein Gras in Bauten", "Gras und Blumen wachsen nicht mehr durch Böden, Wege und Möbel"
    interval, thread = 3, "slow"

    def __init__(self):
        self.mower = Mower()

    def on(self, g, p):
        self.mower.built = None             # neue Welt oder neue Figur: alles noch einmal ansehen

    def tick(self, g, p):
        self.mower.mow(g, p)

    def off(self, g, p):
        self.mower.restore(g)
