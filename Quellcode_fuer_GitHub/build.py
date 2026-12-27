"""Freies Bauen: Schalter fuers Baumenue des Spiels, einzelne Objekte, ganze Gebaeude, Schriften, Bilder, eigene Bauplaene und Farben."""
import contextlib
import itertools
import math
import struct
import threading
import time

import farm
import shapes
from features import Feature
from game import TrainerError
from paths import HERE, load, own, save
from powers import Body

FILE = own("bauwerke.json")
SIZES = HERE / "objekte.json"    # gemessen: {ID: [Radius, Hoehe]} in Zentimetern
REFUSED = {"FastTravelPoint", "Ancient_AirConditioner", "DefenseMachinegun_AutoTurret", "CopperPit_2", "ManganesePit_2", "PalCage", "PalBoxV2"}
TABLE, ORIGINAL = "DT_BuildObjectDataTable", "DT_BuildObjectDataTable_Common"   # das Spiel benutzt die erste, die zweite bleibt unveraendert
COSTS = tuple(f"Material{i}_Count" for i in range(1, 5))
BANS = {"bIsInstallOnlyOnBase": 1, "bIsInstallOnlyInDoor": 1, "bIsInstallOnlyHubAround": 1, "bIsProhibitedInRaidBossArea": 1,
        "InstallMaxNumInBaseCamp": 4, "InstallNeighborThreshold": 4}
WATER = 6                      # Strahlen auf diesem Kanal treffen nur Wasser
FEET, KEEP = 88, 30            # so hoch ueber dem Boden liegt die Mitte der Figur, so viele Bauwerke lassen sich zuruecknehmen
LOCK, BUSY, ACTIVE = threading.Lock(), set(), set()   # Bautabelle: {(ID, Spalte)}, die ein Auftrag gerade auf null haelt, eingeschaltete TableRules
SELF_BUILD = 1e6               # Arbeit pro Sekunde, die eine Baustelle von allein leistet
GROUPS = {"Product": "Produktion", "Pal": "Pals", "Storage": "Lager", "Food": "Essen", "Infrastructure": "Technik", "Light": "Licht",
          "Foundation": "Bauteile", "Defense": "Verteidigung", "Other": "Sonstiges", "Furniture": "Möbel"}
COLORS = {"Rot": (0.8, 0.02, 0.02), "Orange": (0.9, 0.2, 0.01), "Gelb": (0.85, 0.6, 0.02), "Grün": (0.03, 0.45, 0.05), "Blau": (0.02, 0.12, 0.8),
          "Lila": (0.25, 0.03, 0.7), "Pink": (0.9, 0.1, 0.45), "Weiß": (0.95, 0.95, 0.95), "Schwarz": (0.01, 0.01, 0.01)}
RAINBOW, PLAIN = "Regenbogen", "Ohne Farbe"


def hue(t):
    """Farbe auf dem Farbkreis, t von 0 bis 1."""
    return tuple(min(max(abs((t * 6 + k) % 6 - 3) - 1, 0), 1) ** 2 for k in (0, 4, 2))


def turned(a, b):
    """Quaternion: erst b, dann a."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz


def spin(yaw, tilt=0.0):
    """Quaternion: nach vorn gekippt um tilt, dann gedreht um yaw (Grad)."""
    a, b = math.radians(yaw) / 2, math.radians(-tilt) / 2
    return turned((0, 0, math.sin(a), math.cos(a)), (0, -math.sin(b), 0, math.cos(b)))


class Piece:
    """Ein Bauteil, wie es hingestellt wird."""
    __slots__ = "item", "spot", "turn", "scale", "color"

    def __init__(self, item, spot, turn, scale=1.0, color=None):
        self.item, self.spot, self.turn, self.scale, self.color = item, spot, turn, scale, color


class Architect:
    """Stellt Bauteile direkt in die Welt, fertig gebaut und ohne Material."""

    def __init__(self, stop=None):
        self.stop = stop or threading.Event()   # gesetzt: der Trainer wird beendet, Auftraege hoeren vorzeitig auf
        self.book, self.missing = {"placed": [], "plans": {}}, []
        for key, value in load(FILE, {}).items():
            if key in self.book and isinstance(value, type(self.book[key])):
                self.book[key] = value

    def save(self):
        save(FILE, self.book, ensure_ascii=False, separators=(",", ":"))

    # ---------- Auskunft ----------
    def catalog(self, g):
        """[(ID, Name, Gruppe, Groesse)] von allem, was allein stehen kann. Waende und Daecher brauchen ein Fundament, die gibt es als Gebaeude."""
        if "bau" not in g._cache:
            ue, out = g.ue, []
            master, kinds = g.table("DT_MapObjectMasterDataTable"), g._enum("EPalBuildObjectTypeA")
            parts = next(k for k, v in kinds.items() if v == "Foundation")
            sizes = load(SIZES, {})
            for item, row in g.table(TABLE).items():
                if item in REFUSED or ue.u8(g.field(TABLE, row, "TypeA")) == parts and not item.lower().endswith("foundation"):
                    continue
                other = ue.fname(g.field("DT_MapObjectMasterDataTable", master[item], "OverrideNameMsgID")) if item in master else "None"
                name = g.words("DT_MapObjectNameText", other if other != "None" else "MAPOBJECT_NAME_" + item)
                group = GROUPS.get(kinds.get(ue.u8(g.field(TABLE, row, "TypeA"))))
                if group and name:
                    out.append((item, name, group, sizes.get(item, (200, 200))))
            g._cache["bau"] = sorted(out, key=lambda x: (x[1].lower(), x[0]))
        return g._cache["bau"]

    @staticmethod
    def world(g):
        """{Modell} von allem, was gerade in der Welt steht. Abgerissenes lebt im Speicher noch weiter, in diesem Verzeichnis des Spiels aber nicht."""
        ue = g.ue
        at = ue.off(g.single("PalMapObjectManager"), "MapObjectModelMapForServer")
        count, bits = ue.i32(at + 8) or 0, ue.i32(at + 0x28) or 0
        raw = ue.read(ue.ptr(at), count * 0x20) if count else b""
        used = ue.read(ue.ptr(at + 0x20) or at + 0x10, (bits + 31) // 32 * 4) if bits else b""
        return {struct.unpack_from("<Q", raw, i * 0x20 + 16)[0] for i in range(min(count, bits, len(raw) // 0x20)) if used[i >> 3] >> (i & 7) & 1} - {0}

    def models(self, g):
        """Alles Gebaute der Welt."""
        ue = g.ue
        return [m for m in self.world(g) if ue.fname(ue.off(m, "BuildObjectId")) != "None"]

    @staticmethod
    def pose(g, model):
        """(Ort, Drehung, Groesse)"""
        v = struct.unpack("<4d3d8x3d8x", g.ue.read(g.ue.off(model, "InitialTransformCache"), 96))
        return v[4:7], v[:4], v[7:]

    @staticmethod
    def stand(g, p):
        """(Fusspunkt der Figur, Blickrichtung in Grad)"""
        x, y, z = g.position(p.pawn)
        return (x, y, z - FEET * Body.now(g, p)), struct.unpack("<3d", g.ue.read(g.ue.off(p.pc, "ControlRotation"), 24))[1]

    @staticmethod
    def floor(g, p, x, y, z, reach):
        """Bodenhoehe an dieser Stelle, solange sie nicht weiter als reach ueber oder unter z liegt. Sonst schwebt es eben."""
        hit = g.inv.static("KismetSystemLibrary", "LineTraceSingle", WorldContextObject=p.pawn, Start=struct.pack("<3d", x, y, z + reach),
                           End=struct.pack("<3d", x, y, z - reach), TraceChannel=0, bTraceComplex=0, bIgnoreSelf=1)
        at = g.ue.props(g.ue.find_object("HitResult"))["ImpactPoint"][0]
        return struct.unpack_from("<3d", hit["OutHit"], at)[2] if hit["ReturnValue"] else z

    # ---------- Setzen ----------
    def place(self, g, p, name, pieces):
        """Stellt alles hin, macht Baustellen fertig, streicht an und merkt es sich zum Zuruecknehmen."""
        ue, known = g.ue, self.world(g)
        manager, found = g.single("PalMapObjectManager"), {}
        try:
            with self.cleared(g, {x.item for x in pieces}, BANS):
                for x in pieces:
                    if self.stop.is_set():
                        break
                    s = x.scale
                    g.inv.call(manager, "RequestSpawnMapObjectByTransform_Server", MapObjectId=x.item,
                               Transform=struct.pack("<4d3d8x3d8x", *x.turn, *x.spot, s, s, s))
                found = self.settle(g, known, pieces)
        finally:  # auch was vor einem Fehler schon steht, soll sich zuruecknehmen lassen
            found = found or self.settle(g, known, pieces)
            if found:
                self.book["placed"] = (self.book["placed"] + [{"name": name, "ids": [ue.read(ue.off(m, "InstanceId"), 16).hex() for m in found]}])[-KEEP:]
                self.save()
        if not found:
            raise TrainerError(f"{name} ließ sich hier nicht hinstellen")
        self.color(g, [(m, found[m].color) for m in found if found[m].color])
        missing = len(pieces) - len(found)
        return f"{name} steht" + (f" ({len(found)} Teile" + (f", {missing} fanden keinen Halt)" if missing else ")") if len(pieces) > 1 else "")

    def settle(self, g, known, pieces):
        """{Modell: Bauteil} von allem, was wirklich dazugekommen ist."""
        ue, left, found = g.ue, {}, {}
        for x in pieces:
            left.setdefault((x.item, *(round(v) for v in x.spot)), x)
        news = time.monotonic()
        while left and time.monotonic() - news < 1:  # kommt eine Sekunde lang nichts mehr, fehlt der Halt oder der Platz
            for m in self.world(g) - known - set(found):
                spot, item = self.pose(g, m)[0], ue.fname(ue.off(m, "BuildObjectId"))
                key = item if item != "None" else ue.fname(ue.off(m, "MapObjectMasterDataId")), *(round(v) for v in spot)
                if key in left:
                    found[m], news = left.pop(key), time.monotonic()
                    self.finish(g, m)
            time.sleep(0.05)
        self.missing = list(left.values())
        return found

    @staticmethod
    def finish(g, model):
        """Laesst eine Baustelle sich selbst fertigbauen. True, wenn es eine war."""
        ue = g.ue
        process = ue.ptr(ue.off(model, "BuildProcess"))
        work = ue.ptr(ue.off(process, "BuildWork")) if process and ue.u8(ue.off(process, "State")) == 0 else 0
        if not work or not ue.alive(work):
            return False
        ue.w_f32(ue.off(work, "AutoWorkSelfAmountBySec"), SELF_BUILD)
        return True

    def item(self, g, p, item, turn=0, tilt=0, scale=1.0):
        """Ein einzelnes Objekt vor die Figur."""
        name, size = next((x[1::2] for x in self.catalog(g) if x[0] == item), (None, None))
        if not name:
            raise TrainerError("Dieses Objekt gibt es nicht")
        (x, y, z), yaw = self.stand(g, p)
        cos, sin = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        for more in (0, 200, 500, 900, 1400):  # steht dort schon etwas, dann eben dahinter
            far = 150 + size[0] * scale + more
            spot = x + far * cos, y + far * sin
            try:
                return self.place(g, p, name, [Piece(item, (*spot, self.floor(g, p, *spot, z, 300 + far / 2)), spin(yaw + 180 + turn, tilt), scale)])
            except TrainerError:
                if self.stop.is_set():
                    raise
        raise TrainerError(f"{name}: Hier ist vor dir kein Platz")

    def raise_parts(self, g, p, name, parts, style, far=300, up=0, stand=None):
        """Stellt Bauteile aus shapes in Blickrichtung auf, oder an der Stelle stand (Ort, Drehung). Was beim ersten Mal keinen Halt fand,
        bekommt danach neue Gelegenheiten, solange es dabei weitergeht."""
        (x, y, z), yaw = stand or self.stand(g, p)
        a, names = math.radians(yaw), shapes.STYLES[style]
        cos, sin = math.cos(a), math.sin(a)
        pieces = [Piece(names.get(role, role), (x + (px + far) * cos - py * sin, y + (px + far) * sin + py * cos, z + pz + up),
                        turned(spin(yaw), turn) if isinstance(turn, tuple) else spin(yaw + turn), 1.0, *color)
                  for role, px, py, pz, turn, *color in parts if role != "entry"]
        old, before = set(self.standing(g)), list(self.book["placed"])
        said = self.place(g, p, name, pieces)
        if not self.missing:
            return said
        left = self.missing
        try:
            if not self.stop.is_set():
                left = self.absent(g, old, left)
                for _ in range(3):                           # was auf einem spaeten Boden steht, haelt erst eine Runde nach ihm
                    count = len(left)
                    if left:
                        self.place(g, p, name, left)
                        left = self.absent(g, old, self.missing)
                    if not left or len(left) == count or self.stop.is_set():
                        break
        except TrainerError:
            pass
        finally:  # alle Runden zusammen sind ein Bauwerk, dazu gehoert auch, was erst nach dem Warten aufgetaucht ist
            mine = dict.fromkeys(i for w in self.book["placed"] if w not in before for i in w["ids"])
            want = {self.place_key(x.item, x.spot) for x in pieces}
            for i, m in self.standing(g).items():
                if i not in old and i not in mine and self.place_key(self.kind(g, m), self.pose(g, m)[0]) in want:
                    mine[i] = None
                    self.finish(g, m)
            self.book["placed"] = (before + [{"name": name, "ids": list(mine)}])[-KEEP:]
            self.save()
        self.missing = left
        return f"{name} steht ({len(pieces) - len(left)} Teile" + (f", {len(left)} fanden keinen Halt)" if left else ")")

    @staticmethod
    def kind(g, model):
        item = g.ue.fname(g.ue.off(model, "BuildObjectId"))
        return item if item != "None" else g.ue.fname(g.ue.off(model, "MapObjectMasterDataId"))

    @staticmethod
    def place_key(item, spot):
        return item, *(round(v / 5) for v in spot)

    def standing(self, g):
        """{Kennung: Modell} von allem in der Welt. Adressen taugen dafuer nicht, das Spiel vergibt sie nach einem Abriss neu."""
        return {g.ue.read(g.ue.off(m, "InstanceId"), 16).hex(): m for m in self.world(g)}

    def absent(self, g, old, pieces):
        """Bauteile, die wirklich nicht dastehen."""
        near = {(item, x + dx, y + dy, z + dz) for item, x, y, z in (self.place_key(self.kind(g, m), self.pose(g, m)[0])
                for i, m in self.standing(g).items() if i not in old) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)}
        return [x for x in pieces if self.place_key(x.item, x.spot) not in near]

    def owner(self, g, weak, known):
        """Worauf ein Strahl traf: "" fuer Erdboden, "?" fuer etwas, das wieder verschwindet, sonst was im Weg ist."""
        if weak not in known:
            ue, part = g.ue, g.ue.weak_of(weak)
            actor = part and ue.outer(part)
            name = ue.name(ue.cls(actor)) if actor else "?"
            known[weak] = ("" if "Landscape" in name else "?" if not actor or ue.isa(actor, "PalCharacter") or "Item" in name else
                           shapes.TREE if "Foliage" in name else shapes.BUILT if "BuildObject" in name else shapes.ROCK)
        return known[weak]

    def trace(self, g, p, name, lines, known, channel=0):
        """Viele Strahlen (LineTraceSingle) oder Kugeln (SphereTraceSingle) je Bild: [(Hoehe oder None, was getroffen wurde)]"""
        ue, inv, out = g.ue, g.inv, []
        at = {k: v[0] for k, v in ue.props(ue.find_object("HitResult")).items()}
        _, params, size = inv.function(ue.find_object("Default__KismetSystemLibrary"), name)
        off = {q[0]: q[2] for q in params}
        hit = off["OutHit"]
        for n in range(0, len(lines), 100):
            if self.stop.is_set():
                raise TrainerError("Der Trainer wird beendet")
            frames = []
            for x, y, top, low in lines[n:n + 100]:
                f = bytearray(size)
                struct.pack_into("<Q", f, off["WorldContextObject"], p.pawn)
                struct.pack_into("<3d", f, off["Start"], x, y, top)
                struct.pack_into("<3d", f, off["End"], x, y, low)
                f[off["TraceChannel"]], f[off["bIgnoreSelf"]] = channel, 1
                if "Radius" in off:
                    struct.pack_into("<f", f, off["Radius"], 100)
                frames.append(bytes(f))
            for r in inv.batch("KismetSystemLibrary", name, frames):
                out.append((struct.unpack_from("<3d", r, hit + at["ImpactPoint"])[2], self.owner(
                    g, r[hit + at["Component"]:hit + at["Component"] + 8], known)) if r[off["ReturnValue"]] else (None, ""))
        return out

    def survey(self, g, p, points, spot, yaw, up=3000, down=4000):
        """{(x, y): (Hoehe, was dort ist)} fuer Punkte vor der Figur. Der Strahl misst den Boden, durch Baeume geht er aber hindurch:
        die findet erst eine Kugel."""
        cos, sin, out, known = math.cos(math.radians(yaw)), math.sin(math.radians(yaw)), {}, {}
        points = list(points)
        lines = [(spot[0] + x * cos - y * sin, spot[1] + x * sin + y * cos, spot[2] + up, spot[2] - down) for x, y in points]
        for point, (z, kind), (top, thing) in zip(points, self.trace(g, p, "LineTraceSingle", lines, known), self.trace(g, p, "SphereTraceSingle", lines, known)):
            if thing in (shapes.TREE, shapes.BUILT):
                kind = thing
            elif thing == shapes.ROCK and kind == "" and z is not None and top - z > shapes.PEBBLE:
                z, kind = top, thing
            out[point] = None if z is None else z - spot[2], kind
        return out

    def shape(self, g, p, name, size, style):
        """Ein Gebaeude aus shapes. Es sucht sich vor der Figur einen freien Platz und passt sich dem Gelaende an."""
        if name == "Farm":
            return self.farm(g, p, size, style)
        parts, title, bridge = shapes.shape(name, size, style), f"{name} ({size}, {style})", name == "Brücke"
        spot, yaw = self.stand(g, p)
        inside, around = shapes.probes(parts, bridge)
        roofed = self.survey(g, p, [(0, 0)], spot, yaw)[0, 0]
        up = 3000 if roofed[0] is None or roofed[0] < 200 else 200     # unter einem Dach oder in einer Hoehle nicht von oben schauen
        spots = shapes.BRIDGES if bridge else shapes.SPOTS
        ground = shapes.tidy(self.survey(g, p, {(x + far, y + side) for x, y in inside | around for far, side in spots}, spot, yaw, up))
        a, built = math.radians(-yaw), []
        for m in self.models(g):
            (x, y, z), _, _ = self.pose(g, m)
            x, y = x - spot[0], y - spot[1]
            x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
            if -1000 < x < 26000 and abs(y) < 7000:
                built.append((x, y, z - spot[2]))
        found, notes = (shapes.span if bridge else shapes.choose)(parts, ground, built, spots)
        if not found:
            raise TrainerError(f"Vor dir ist kein Platz für {name} ({size}). Im Weg: {' und '.join(notes[:2]) or 'das Gelände'}. "
                               "Dreh dich in eine andere Richtung oder nimm eine kleinere Größe")
        far, side, high = found

        def height(x, y):
            z = ground.get(shapes.snap(x + far, y + side), (None,))[0]
            return None if z is None else z - high
        parts = [(role, x, y + side, *rest) for role, x, y, *rest in shapes.terrain(parts, height, 6 if bridge else 3)]
        said = self.raise_parts(g, p, title, parts, style, far, high)
        if far > spots[0][0] or side:
            said += f", {round(far / 100)} m vor dir" + (f" und {abs(side) // 100} m weiter {'rechts' if side > 0 else 'links'}" if side else "")
        inside = {shapes.TREE: "ein Baum steht mittendrin", shapes.ROCK: "ein Felsen ragt hinein", shapes.HANGS: "hinten reicht keine Treppe bis zum Boden"}
        return said + "".join(f", {inside[kind]}" for kind in notes if kind in inside)

    def home(self, g, p):
        """(Basis, in der die Figur steht, Behaelter ihrer Arbeiter, Radius in cm)"""
        ue, me, camps = g.ue, g.position(p.pawn), g.base_camps()
        if not camps:
            raise TrainerError("Du hast noch keine Basis. Stell zuerst eine Palbox auf")
        middle = lambda camp: struct.unpack("<3d", ue.read(ue.off(camp, "Transform", "Translation"), 24))
        camp, box = min(camps, key=lambda c: math.dist(me[:2], middle(c[0])[:2]))
        radius = ue.f32(ue.off(camp, "AreaRange"))
        if math.dist(me[:2], middle(camp)[:2]) > radius:
            raise TrainerError("Stell dich in deine Basis, die Farm entsteht rund um die Palbox")
        return camp, box, radius

    def fields(self, g, p, points, spot, yaw, palbox):
        """Bodenkarte fuer die Farm: wie survey, dazu Wasser und der ganze Umriss von allem, was schon steht."""
        front = self.survey(g, p, [(600, 0)], spot, yaw)[600, 0][0]
        up = 3000 if front is None or front < 200 else 200   # die Palbox steht unter einem Dach
        ground = self.survey(g, p, points, spot, yaw, up)
        a, cos, sin = math.radians(-yaw), math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        coarse = [q for q in points if not q[0] % 400 and not q[1] % 400]
        lines = [(spot[0] + x * cos - y * sin, spot[1] + x * sin + y * cos, spot[2] + up, spot[2] - 4000) for x, y in coarse]
        water = {q: z - spot[2] for q, (z, _) in zip(coarse, self.trace(g, p, "SphereTraceSingle", lines, {}, WATER)) if z is not None}
        for (x, y), (z, kind) in ground.items():
            near = [water[q] for q in ((i, j) for i in {x // 400 * 400, -(-x // 400) * 400} for j in {y // 400 * 400, -(-y // 400) * 400}) if q in water]
            x0, y0, x1, y1 = farm.PALBOX
            if near and (z is None or max(near) > z - 20):   # der Strahl endet oft schon an der Oberflaeche
                ground[x, y] = z, farm.WATER
            elif kind == shapes.BUILT and x0 - 200 < x < x1 + 200 and y0 - 200 < y < y1 + 200:
                ground[x, y] = z, "?"                        # das ist die Palbox selbst
        for m in self.world(g):
            if self.kind(g, m).startswith("TreasureBox"):         # Truhen und offen liegende Schaetze
                at = self.pose(g, m)[0]
                x, y = at[0] - spot[0], at[1] - spot[1]
                x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
                for q in itertools.product((x // 200 * 200, x // 200 * 200 + 200), (y // 200 * 200, y // 200 * 200 + 200)):
                    if q in ground:
                        ground[q] = ground[q][0], shapes.BUILT
        for m in self.models(g):
            if m != palbox:
                (x, y, z), item = self.pose(g, m)[0], self.kind(g, m)
                x, y = x - spot[0], y - spot[1]
                x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
                wide = (farm.reach_of(item) if item in shapes.boxes() else 283) + 100
                for i in range(math.ceil((x - wide) / 200) * 200, int(x + wide) + 1, 200):
                    for j in range(math.ceil((y - wide) / 200) * 200, int(y + wide) + 1, 200):
                        if (i, j) in ground and math.hypot(i - x, j - y) <= wide:
                            ground[i, j] = ground[i, j][0], shapes.BUILT
        return shapes.tidy(ground)

    def farm(self, g, p, size, style, seed=None):
        """Eine Farm rund um die Palbox, so weit die Basis reicht."""
        camp, workers, radius = self.home(g, p)
        ue, title = g.ue, f"Farm ({size}, {style})"
        palbox = self.standing(g).get(ue.read(ue.off(camp, "OwnerMapObjectInstanceId"), 16).hex())
        if not palbox:
            raise TrainerError("Die Palbox deiner Basis ist nicht zu finden")
        spot, (x, y, z, w), _ = self.pose(g, palbox)
        yaw = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
        ground = self.fields(g, p, farm.points(radius, size), spot, yaw, palbox)
        parts, plan = farm.design(radius, size, style, seed, ground, ue.i32(ue.off(workers, "SlotArray") + 8) or farm.WORKERS)
        if not parts:
            raise TrainerError(f"Rund um deine Palbox ist kein Platz für eine Farm. Im Weg: {' und '.join(plan.trouble())}")
        said, lost = self.raise_parts(g, p, title, parts, style, 0, stand=(spot, yaw)), plan.lost()
        said += f", {len(plan.sites)} Bereiche rund um die Palbox" + (f", kein Platz war für {' und '.join(filter(None, (', '.join(lost[:-1]), lost[-1])))}" if lost else "")
        gaps, me = [x.spot for x in self.missing], g.position(p.pawn)
        bags = [b for b in (self.pose(g, m)[0] for m in self.bags(g)) if any(math.dist(b, q) < 400 for q in gaps)] if gaps else []
        if bags:
            said += f". {len(bags)} Beutel liegen im Weg: Räum sie weg, nimm die Farm zurück und bau sie neu"
        elif any(math.dist(me, q) < 400 for q in gaps):
            said += ". Wo du stehst, fehlt ein Stück: Geh aus dem Weg, nimm die Farm zurück und bau sie neu"
        return said

    def text(self, g, p, words, style, color=None):
        """Schrift aus schwebenden Wuerfeln, weit genug weg, dass man sie lesen kann."""
        words = words.strip()
        dots = shapes.text(words)
        if not dots:
            raise TrainerError("Bitte einen Text eingeben")
        if len(words) > shapes.MAX_LETTERS:
            raise TrainerError(f"Höchstens {shapes.MAX_LETTERS} Zeichen")
        wide = len(dots[0])
        if color:
            dots = [[(hue(c / wide) if color == RAINBOW else COLORS[color]) if dot else None for c, dot in enumerate(row)] for row in dots]
        return self.raise_parts(g, p, f"„{words}“", shapes.blocks(dots), style, max(1500, wide * 200), 600)

    def picture(self, g, p, name, pixels, style):
        """Bild aus schwebenden Wuerfeln, jeder in seiner Farbe."""
        parts = shapes.blocks(pixels)
        if not parts:
            raise TrainerError("Das Bild ist leer")
        return self.raise_parts(g, p, name, parts, style, max(1500, len(pixels[0]) * 300), 600)

    # ---------- Zuruecknehmen ----------
    def undo(self, g, p, everything=False):
        """Nimmt das letzte Bauwerk zurueck, das der Trainer hingestellt hat, oder alle."""
        ue = g.ue
        here = {ue.read(ue.off(m, "InstanceId"), 16).hex(): m for m in self.models(g)}
        works = [w for w in reversed(self.book["placed"]) if any(i in here for i in w["ids"])]   # der Rest steht in einer anderen Welt
        works = works if everything else works[:1]
        if not works:
            raise TrainerError("Der Trainer hat hier nichts mehr stehen")
        try:
            self.remove(g, [here[i] for w in works for i in w["ids"] if i in here])
        finally:  # vergessen wird nur, was wirklich weg ist
            still = {ue.read(ue.off(m, "InstanceId"), 16).hex() for m in self.models(g)}
            for w in works:
                w["ids"] = [i for i in w["ids"] if i in still]
            self.book["placed"] = [w for w in self.book["placed"] if w["ids"]]
            self.save()
        if any(w["ids"] for w in works):
            raise TrainerError("Das Spiel hat nicht alles abgerissen. Was noch steht, lässt sich weiter zurücknehmen")
        return f"{works[0]['name']} verschwindet gleich wieder" if len(works) == 1 else f"{len(works)} Bauwerke verschwinden gleich wieder"

    def remove(self, g, models):
        """Reisst ab. Das Material gibt es dabei nicht zurueck, denn bezahlt hat es ja auch niemand."""
        ue, net = g.ue, g.single("PalNetworkMapObjectComponent")
        with self.cleared(g, {ue.fname(ue.off(m, "BuildObjectId")) for m in models}, dict.fromkeys(COSTS, 4)):
            for m in reversed(models):  # von oben nach unten, sonst stuerzt der Rest erst ein
                if self.stop.is_set():
                    break
                if ue.alive(m):  # beim Abriss kann schon ein Nachbar mit umgefallen sein
                    g.inv.call(net, "RequestDismantleObject_ToServer", InstanceId=ue.read(ue.off(m, "InstanceId"), 16))
            self.wait_gone(g, models)

    @staticmethod
    @contextlib.contextmanager
    def cleared(g, items, columns):
        """Setzt Spalten der Bautabelle fuer einen Augenblick auf null, zum Beispiel Verbote oder Kosten. Danach gilt wieder das Normale,
        ausser ein Schalter haelt die Spalte inzwischen selbst auf null."""
        ue, rows, saved = g.ue, g.table(TABLE), {}
        try:
            with LOCK:
                for item in items & rows.keys():
                    for name, size in columns.items():
                        at = g.field(TABLE, rows[item], name)
                        saved[item, name] = ue.read(at, size)
                        BUSY.add((item, name))
                        ue.write(at, bytes(size))
            yield
        finally:
            with LOCK:
                BUSY.difference_update(saved)
            rows, normal = g.table(TABLE), g.table(ORIGINAL)   # neu holen: die Welt kann inzwischen gewechselt haben
            table = g._tables[TABLE]
            with LOCK:
                for (item, name), value in saved.items():
                    if item in rows and not any(r.applied == table and r.covers(item, name) for r in ACTIVE):
                        ue.write(g.field(TABLE, rows[item], name), ue.read(g.field(ORIGINAL, normal[item], name), len(value)) if item in normal else value)

    def wait_gone(self, g, models):
        """Wartet, bis die Welt die Bauwerke nicht mehr kennt. Ihr Speicher lebt noch eine Weile weiter, der zaehlt nicht."""
        left, end = set(models), time.monotonic() + 15
        while left and time.monotonic() < end:
            if self.stop.is_set():
                end = min(end, time.monotonic() + 2)
            time.sleep(0.1)
            left &= self.world(g)

    def bags(self, g, radius=None, spot=None):
        """Beutel, die auf dem Boden liegen: [Modell]"""
        ue, out = g.ue, []
        for m in self.world(g):
            if ue.fname(ue.off(m, "MapObjectMasterDataId")).startswith("CommonDropItem"):
                if radius is None or math.dist(self.pose(g, m)[0], spot) <= radius * 100:
                    out.append(m)
        return out

    def sweep(self, g, p, radius=100, bags=None):
        """Raeumt herumliegende Beutel weg. Ein geleerter Beutel verschwindet im Spiel von selbst."""
        ue, bags = g.ue, self.bags(g, radius, g.position(p.pawn)) if bags is None else bags
        for m in bags:
            model = ue.ptr(ue.off(m, "ConcreteModel"))
            module = model and ue.alive(model) and g.inv.call(model, "GetItemContainerModule")
            box = module and ue.ptr(ue.off(module, "TargetContainer"))
            if not box or not ue.alive(box):
                continue
            for slot in ue.items(ue.off(box, "ItemSlotArray")):
                ue.w_i32(ue.off(slot, "StackCount"), 0)
            g.inv.call(model, "OnUpdateItemContainerContentInServer", Container=box)
        if not bags:
            raise TrainerError(f"Im Umkreis von {radius} m liegt nichts herum")
        return f"{len(bags)} Beutel weggeräumt"

    # ---------- Farbe ----------
    def color(self, g, jobs):
        """jobs: [(Modell, (r, g, b) oder None fuer die normale Farbe)]"""
        ue, net = g.ue, g.single("PalNetworkMapObjectComponent")
        for m, c in jobs:
            if self.stop.is_set():
                break
            if ue.alive(m):
                g.inv.call(net, "RequestPaint_ToServer", InstanceId=ue.read(ue.off(m, "InstanceId"), 16),
                           PaintData=struct.pack("<4fB3x", *(c or (1, 1, 1)), 1, 1 if c else 0))

    def paint(self, g, p, color, radius=30):
        """Streicht alles im Umkreis an."""
        ue, me, rows, jobs = g.ue, g.position(p.pawn), g.table(TABLE), []
        for m in self.models(g):
            spot, row = self.pose(g, m)[0], rows.get(ue.fname(ue.off(m, "BuildObjectId")))
            if row and ue.u8(g.field(TABLE, row, "bIsPaintable")) and math.dist(spot, me) <= radius * 100:
                turn = math.atan2(spot[1] - me[1], spot[0] - me[0]) / math.tau
                jobs.append((m, hue(turn % 1) if color == RAINBOW else COLORS.get(color)))
        if not jobs:
            raise TrainerError(f"Im Umkreis von {radius} m steht nichts, was man anstreichen kann")
        self.color(g, jobs)
        return f"{len(jobs)} Bauteile: {color}"

    # ---------- Eigene Bauplaene ----------
    def copy(self, g, p, name, radius):
        """Merkt sich alles Gebaute im Umkreis, bezogen auf Standort und Blickrichtung der Figur."""
        name = name.strip()
        if not name:
            raise TrainerError("Bitte einen Namen für den Bauplan eingeben")
        ue, (origin, yaw) = g.ue, self.stand(g, p)
        a, parts = math.radians(-yaw), []
        for m in self.models(g):
            item, (spot, turn, size) = ue.fname(ue.off(m, "BuildObjectId")), self.pose(g, m)
            if math.dist(spot[:2], origin[:2]) > radius * 100 or item == "PalBoxV2":
                continue
            x, y = spot[0] - origin[0], spot[1] - origin[1]
            brush = ue.ptr(ue.off(m, "Paint"))
            r, gr, b, _, painted = struct.unpack("<4fB", ue.read(ue.off(brush, "PaintData"), 17)) if brush else (0, 0, 0, 0, 0)
            parts.append([item, round(x * math.cos(a) - y * math.sin(a), 1), round(x * math.sin(a) + y * math.cos(a), 1), round(spot[2] - origin[2], 1),
                          [round(v, 5) for v in turned(spin(-yaw), turn)], round(size[0], 3), [round(v, 3) for v in (r, gr, b)] if painted else None])
        if not parts:
            raise TrainerError(f"Im Umkreis von {radius} m steht nichts Gebautes")
        self.book["plans"][name] = self.sorted(g, parts)
        self.save()
        return f"Bauplan „{name}“ gemerkt: {len(parts)} Teile"

    @staticmethod
    def sorted(g, parts):
        """Erst Fundamente, dann das uebrige Haus von unten nach oben, zuletzt die Einrichtung."""
        rows, kinds = g.table(TABLE), g._enum("EPalBuildObjectTypeA")

        def order(part):
            body = part[0] in rows and kinds.get(g.ue.u8(g.field(TABLE, rows[part[0]], "TypeA"))) == "Foundation"
            low = part[0].lower()
            return 0 if low.endswith("foundation") else 1 if body else 2, part[3] - (325 if "roof" in low and "slant" not in low else 0)
        return sorted(parts, key=order)

    def paste(self, g, p, name):
        parts = self.book["plans"].get(name)
        if not parts:
            raise TrainerError("Diesen Bauplan gibt es nicht mehr")
        (x, y, z), yaw = self.stand(g, p)
        a, known = math.radians(yaw), g.table(TABLE)
        pieces = [Piece(item, (x + px * math.cos(a) - py * math.sin(a), y + px * math.sin(a) + py * math.cos(a), z + pz),
                        turned(spin(yaw), turn), size, tuple(color) if color else None) for item, px, py, pz, turn, size, color in parts if item in known]
        return self.place(g, p, f"Bauplan „{name}“", pieces)

    def drop(self, name):
        if self.book["plans"].pop(name, None) is None:
            raise TrainerError("Bitte erst einen Bauplan auswählen")
        self.save()
        return f"Bauplan „{name}“ gelöscht"


# ---------------------------------------------------------------- Schalter fuer das Baumenue des Spiels
class TableRule(Feature):
    """Aendert Spalten der Bautabelle. Die unveraenderte Kopie des Spiels liefert die normalen Werte, auch nach einem Absturz des Trainers."""
    interval, columns, skip = 1, {}, ()
    applied = None

    def covers(self, item, name):
        return name in self.columns and item not in self.skip

    def tick(self, g, p):
        rows = g.table(TABLE)
        table = g._tables[TABLE]
        if self.applied != table:  # neue Welt, neue Tabelle
            with LOCK:
                for item, row in rows.items():
                    if item not in self.skip:
                        for name, size in self.columns.items():
                            g.ue.write(g.field(TABLE, row, name), bytes(size))
                self.applied = table
                ACTIVE.add(self)

    def off(self, g, p):
        rows, normal = g.table(TABLE), g.table(ORIGINAL)
        with LOCK:
            self.applied = None
            ACTIVE.discard(self)
            for item, row in rows.items():
                if item in normal:
                    for name, size in self.columns.items():
                        if (item, name) not in BUSY:  # das stellt cleared() zurueck, sobald der Auftrag fertig ist
                            g.ue.write(g.field(TABLE, row, name), g.ue.read(g.field(ORIGINAL, normal[item], name), size))


class FreeBuild(TableRule):
    key, label, hint = "freebuild", "Kostenlos bauen", "Im normalen Baumenü kostet nichts mehr Material"
    columns = dict.fromkeys(COSTS, 4)


class AnyPlace(TableRule):
    key, label, hint = "anyplace", "Überall bauen", "Auch außerhalb der Basis, enger beieinander und mehrere von allem, was es sonst nur einmal gibt"
    columns, skip = BANS, ("PalBoxV2",)


class QuickBuild(Feature):
    key, label, hint, interval, thread = "quickbuild", "Sofort fertig gebaut", "Baustellen bauen sich in einem Augenblick selbst fertig", 0.3, "slow"

    def on(self, g, p):
        self.done = set()

    def tick(self, g, p):
        ue, now = g.ue, Architect.world(g)
        self.done &= now
        for m in now - self.done:
            if not Architect.finish(g, m):
                process = ue.ptr(ue.off(m, "BuildProcess"))
                if not process or ue.u8(ue.off(process, "State")):
                    self.done.add(m)


class AllPlans(Feature):
    """Das Spiel fuehrt Listen, was erst freigeschaltet werden muss. Sind sie leer, ist alles frei. Im Spielstand steht davon nichts."""
    key, label, hint = "allplans", "Alle Baupläne und Rezepte", "Alles steht im Bau- und Handwerksmenü, ohne es freizuschalten. Beim Ausschalten ist es wie vorher"
    interval, LISTS = 1, {"DefaultLockBuildObjectNameArray": "UnlockBuildObjects", "DefaultLockRecipeNameArray": "UnlockItemRecipes"}

    def tick(self, g, p):
        for name in self.LISTS:
            g.ue.w_i32(g.ue.off(p.tech, name) + 8, 0)

    def off(self, g, p):
        ue, rows = g.ue, g.table("DT_TechnologyRecipeUnlock")
        for name, column in self.LISTS.items():
            at = ue.off(p.tech, name)
            if ue.i32(at + 8) == 0 and ue.ptr(at):  # die Eintraege liegen noch da, nur die Anzahl fehlt
                locked = set()
                for row in rows.values():
                    col = g.field("DT_TechnologyRecipeUnlock", row, column)
                    locked |= {ue.read(ue.ptr(col) + 8 * i, 8) for i in range(ue.i32(col + 8) or 0)}
                room = ue.i32(at + 12)
                count = 0
                while count < room and ue.read(ue.ptr(at) + 8 * count, 8) in locked:
                    count += 1
                ue.w_i32(at + 8, count)


BUILD_FEATURES = (FreeBuild, QuickBuild, AnyPlace, AllPlans)
