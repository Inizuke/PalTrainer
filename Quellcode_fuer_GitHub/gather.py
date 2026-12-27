"""Sammeln: Beute-Magnet und Truhen, die von allein aufgehen."""
import math
import struct
import time

from features import Feature

LOOSE = ("PalMapObjectPickableItemModelBase", "PalMapObjectPickableCharacterModelBase")  # Fundstuecke und Beute, Pal-Eier
DROPPED = "PalMapObjectDropItemModel"
CHEST = "PalMapObjectTreasureBoxModel"
AGAIN = 10      # Sekunden, bis etwas noch einmal versucht wird, das nicht ging (Inventar voll)
AT_ONCE = 6     # so viele auf einmal, sonst ruckelt das Spiel


class Nearby(Feature):
    """Gemeinsamer Teil: findet Objekte auf der Karte im Umkreis. wanted = Klassen ihrer Modelle."""
    interval, thread, wanted, scale = 0.4, "slow", (), 10

    def on(self, g, p):
        self.known, self.tried = {}, {}

    def around(self, g, p, radius):
        """[(Entfernung in m, Modell)], das Naechste zuerst."""
        ue, me, out, now = g.ue, g.position(p.pawn), [], time.monotonic()
        models = g.live("PalMapObjectModel", check=False)
        for m in models:
            if m not in self.known:
                concrete = ue.ptr(ue.off(m, "ConcreteModel"))
                if not concrete or not ue.alive(m):
                    continue  # wird gerade erst angelegt
                spot = struct.unpack("<3d", ue.read(ue.off(m, "InitialTransformCache", "Translation"), 24))
                self.known[m] = (concrete, spot) if any(ue.isa(concrete, k) for k in self.wanted) else None
        self.known = {m: v for m, v in self.known.items() if m in models}
        self.tried = {c: t for c, t in self.tried.items() if now - t < AGAIN}
        for m, found in self.known.items():
            if found and found[0] not in self.tried and (far := math.dist(found[1], me) / 100) <= radius and ue.alive(found[0]) \
                    and ue.ptr(ue.off(m, "ConcreteModel")) == found[0] and not ue.u8(ue.off(found[0], "bDisposed")):
                out.append((far, found[0]))
        return sorted(out)

    def tick(self, g, p):
        for _, model in self.around(g, p, self.scale)[:AT_ONCE]:
            self.tried[model] = time.monotonic()
            self.take(g, p, model)


class Magnet(Nearby):
    key, label, hint = "magnet", "Beute-Magnet", "Fundstücke, Beute und Pal-Eier im Umkreis kommen ins Inventar"
    CHOICES = (("Aus", None), ("10 m", 10), ("25 m", 25), ("60 m", 60))
    wanted = LOOSE

    def take(self, g, p, model):
        if g.ue.isa(model, DROPPED) and not g.ue.u8(g.ue.off(model, "bAutoPickedUp")):
            return  # hat der Spieler selbst weggeworfen
        if g.ue.isa(model, LOOSE[0]):
            g.inv.call(model, "RequestPickup", bByAutoPickup=1)
        else:
            g.inv.call(model, "RequestPickup")


class Chests(Nearby):
    key, label, hint = "chests", "Truhen öffnen", "Truhen in deiner Nähe gehen von allein auf, auch ohne Schlüssel"
    CHOICES = (("Aus", None), ("5 m", 5), ("15 m", 15), ("40 m", 40))
    scale, wanted = 5, (CHEST,)

    def take(self, g, p, model):
        if not g.ue.u8(g.ue.off(model, "bOpened")):
            g.inv.call(model, "RequestOpen_ServerInternal", RequestPlayerId=g.ue.i32(g.ue.off(p.state, "PlayerId")), IgnoreOpenItem=1)
