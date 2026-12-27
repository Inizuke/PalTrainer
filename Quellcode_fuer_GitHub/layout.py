"""Wo im Speicher was liegt: Abstaende der Engine, die nicht in der Reflection des Spiels stehen.

Nach einem Update koennen sie wandern. Deshalb wird jeder beim Verbinden (oder beim ersten Gebrauch) am laufenden Spiel nachgeprueft:
zuerst der Wert der bekannten Fassung, das kostet fast nichts, sonst eine Suche mit genau einem erlaubten Treffer. Als Pruefsteine
dienen Dinge, die jedes Unreal-Spiel hat (Guid besteht aus A, B, C, D ...) und der Maschinencode bekannter Spielfunktionen. Bleibt etwas
unklar, gibt es einen LayoutError statt eines geratenen Werts: dann bleibt nur der Teil aus, der ihn braucht. Hier wird nur gelesen.
"""
import re
import struct
import threading
import time

import numpy as np

UPDATED = "Palworld wurde aktualisiert und dieser Teil passt noch nicht"
LOADING = "Palworld lädt noch"
# Werte der Fassung, mit der alles geprueft wurde (Palworld 1.1.1, Unreal 5.1). Nur erste Kandidaten, ungeprueft wird keiner benutzt
KNOWN = {"item_step": 24, "item_object": 0, "item_flags": 8, "item_serial": 0x10,
         "flags": 0x8, "index": 0xC, "cls": 0x10, "name": 0x18, "outer": 0x20,
         "next": 0x28, "super": 0x40, "children": 0x48, "fields": 0x50, "size": 0x58, "default_object": 0x110,
         "f_class": 0x8, "f_next": 0x20, "f_name": 0x28,
         "p_dim": 0x38, "p_size": 0x3C, "p_flags": 0x40, "p_offset": 0x4C, "p_inner": 0x78,
         "func_flags": 0xB0, "func_code": 0xD8, "enum_names": 0x48, "row_map": 0x30, "text": 0x30,
         "transform": 0x240, "bounds": 0xF0, "clips": 0x78, "clip_at": 0x138, "world_seconds": 0x660, "real_seconds": 0x670,
         "process_event": 76, "tick": 98, "tick_component": 117}
BUILDS = ("6b20e3db-9c95000",)  # dieselbe Fassung, wie UE.build sie nennt (Steam)
# Felder ohne Reflection, die zwischen zwei bekannten liegen: Klasse, Feld davor, Abstand dazu, Feld danach (None = Ende), Abstand der beiden.
# Stimmt diese Umgebung noch genau, dann auch das Feld dazwischen
HIDDEN = {"answers": ("PalAIResponsePreset", "Discover_Player", 0, "Damaged_Smaller", 7),                 # acht Reaktionen, je ein Byte
          "rod_reach": ("PalFishingRodModule", "FishingRodState", 0x4, "TargetSpot", 0x28),           # Kopie von FishingMaxDistance
          "bullets_now": ("PalDynamicWeaponItemDataBase", "RemainingBullets", 0x8, "PassiveSkillList", 0x14),   # Vorhersage: Anzahl, 4 weiter "gesetzt"
          "bullets_later": ("PalDynamicWeaponItemDataBase", "InMagazineBulletItemId", 0x3C, None, 0x48),       # noch eine davon
          "weather_mark": ("PPSkyCreatorWeatherPreset", "Description", 0x14, "SkyAtmosphereSettings", 0x18)}  # 4 unbenutzte Bytes
RETRY = 3.0  # Sekunden, bevor nach einem Fehlschlag noch einmal gesucht wird


class LayoutError(RuntimeError):
    """Meldung, die so in der Oberflaeche angezeigt wird."""


def at(raw, offset, fmt):
    """Ein Wert aus einem gelesenen Stueck Speicher, None = liegt nicht mehr darin."""
    fmt = "<" + fmt
    if not raw or offset < 0 or offset + struct.calcsize(fmt) > len(raw):
        return None
    got = struct.unpack_from(fmt, raw, offset)
    return got[0] if len(got) == 1 else got


class Layout:
    """Die Werte sind Attribute. Fehlt eines noch, sucht __getattr__ die ganze Gruppe, zu der es gehoert."""
    LAZY = {"transform": "scene", "bounds": "scene", "clips": "montage", "clip_at": "montage", "world_seconds": "clock", "real_seconds": "clock",
            "text": "texts", "process_event": "events", "tick": "ticks", "tick_component": "component_ticks", "enum_names": "enums", "row_map": "tables"}

    def __init__(self, ue):
        self.ue, self.lock = ue, threading.RLock()
        self.notes, self.failed, self.places = {}, {}, {}  # {Wert: (Zahl, woher)}, {Gruppe: (Zeit, Meldung)}, siehe hidden()

    def __getattr__(self, name):
        group = Layout.LAZY.get(name)
        if not group:
            raise AttributeError(name) if name.startswith("_") or name not in KNOWN else LayoutError(f"{UPDATED} ({name})")
        with self.lock:
            if name in self.__dict__:
                return self.__dict__[name]
            when, why = self.failed.get(group, (-RETRY, ""))
            if time.monotonic() - when >= RETRY:
                try:
                    getattr(self, group)()
                    self.failed.pop(group, None)
                    return self.__dict__[name]
                except LayoutError as e:
                    why = str(e)
                except (TypeError, ValueError, IndexError, KeyError, struct.error):  # ein Pruefstein fehlt oder sieht ganz anders aus
                    why = f"{UPDATED} ({name})"
                self.failed[group] = time.monotonic(), why
            raise LayoutError(why)

    def set(self, name, value, how):
        self.notes[name] = value, how
        setattr(self, name, value)
        return value

    def pick(self, name, offsets, fits, how):
        """Der bekannte Wert, wenn er passt, sonst der einzige passende aus offsets."""
        known = KNOWN[name]
        if fits(known):
            return self.set(name, known, f"bestätigt: {how}")
        found = [o for o in offsets if fits(o)]
        if len(found) != 1:
            raise LayoutError(f"{UPDATED} ({name}: {len(found) or 'kein'} Treffer)")
        return self.set(name, found[0], f"verschoben: {how}")

    def everything(self):
        """Alles auf einmal pruefen. {Wert: Meldung} fuer das, was nicht geht."""
        bad = {}
        for name in KNOWN:
            try:
                getattr(self, name)
            except LayoutError as e:
                bad[name] = str(e)
        for name in HIDDEN:
            try:
                self.hidden(name)
            except LayoutError as e:
                bad[name] = str(e)
        return bad

    # ---------- Objekttabelle ----------
    def items(self, chunk):
        """Aufbau der Eintraege in der Objekttabelle: jedes Objekt traegt seine eigene Nummer in sich. False = das ist keine Objekttabelle."""
        ue = self.ue
        raw = ue.read(chunk, 0x10000)
        if not raw:
            return False
        steps = [(KNOWN["item_step"], KNOWN["item_object"])] + [(s, o) for s in range(16, 72, 8) for o in range(0, s, 8)]
        for step, first in steps:
            count = len(raw) // step
            objs = np.frombuffer(raw[:count * step], "<u8").reshape(count, step // 8)[:, first // 8]
            spots = np.flatnonzero((objs > 0x10000) & (objs < 0x7FFF00000000) & (objs % 8 == 0))
            if len(spots) < 100:
                continue
            spots = spots[:: max(1, len(spots) // 100)].tolist()
            heads = [(i, ue.read(int(objs[i]), 0x40)) for i in spots]
            if sum(h is not None and ue.inside(at(h, 0, "Q")) for _, h in heads) < 0.95 * len(heads):
                continue
            hits = [o for o in [KNOWN["index"], *range(8, 0x30, 4)] if sum(at(h, o, "i") == i for i, h in heads) >= 0.95 * len(heads)]
            if hits:
                for name, value in (("item_step", step), ("item_object", first), ("index", hits[0])):
                    how = "bestätigt" if value == KNOWN[name] else "verschoben"
                    self.set(name, value, f"{how}: Objekte tragen ihre eigene Nummer")
                return True
        return False

    # ---------- Grundgeruest ----------
    def core(self):
        """Objekte, Klassen, Properties und Funktionen. Ohne sie geht gar nichts, deshalb gleich beim Verbinden."""
        try:
            self.objects()
            self.structs()
            self.properties()
            self.functions()
        except (TypeError, ValueError, IndexError, KeyError, struct.error) as e:
            raise LayoutError(f"{UPDATED} (Grundgerüst: {type(e).__name__})") from e
        finally:
            self.known = None

    def objects(self):
        ue = self.ue
        everything = ue.object_table(False)
        heads = [ue.read(int(o), 0x60) for o in everything[:3000:20]]  # die eingebauten Klassen stehen ganz vorne
        heads = [h for h in heads if h]

        def root(offset):
            """Die Klasse aller Klassen ist ihre eigene Klasse."""
            ends = set()
            for h in heads:
                obj = at(h, offset, "Q")
                for _ in range(4):
                    up = ue.ptr(obj + offset) if obj and obj > 0x10000 else 0
                    if up == obj:
                        break
                    obj = up
                ends.add(obj if obj and up == obj else 0)
            return ends.pop() if len(ends) == 1 else 0
        meta = root(self.pick("cls", range(8, 0x50, 8), root, "die Klasse Class gehört zu sich selbst"))

        head = ue.read(meta, 0x60)
        self.pick("name", range(8, 0x50, 4), lambda o: ue.plain(at(head, o, "I")) == "Class" and at(head, o + 4, "I") == 0, "Name der Klasse Class")

        def package(o):
            up = at(head, o, "Q")
            return up and up != meta and ue.name(up) == "/Script/CoreUObject" and ue.ptr(up + o) == 0
        self.pick("outer", range(8, 0x50, 8), package, "Class liegt in CoreUObject")

        if self.name % 8:
            raise LayoutError(f"{UPDATED} (name)")
        plain = ue.plain_many()
        for table in (np.sort(everything[:100000]), np.sort(everything)):  # meist steht alles davon im ersten Drittel
            if self.packages(table, plain):
                break
        else:
            raise LayoutError(LOADING)

        # Vorlagen tragen RF_ClassDefaultObject (0x10), Klassen nicht, und keins von beiden ist zerstoert
        both = [(ue.read(self.anchor("Default__" + n), 0x30), ue.read(self.anchor(n), 0x30)) for n in ("Object", "Actor", "ActorComponent", "Pawn")]
        fits = lambda o: all((at(a, o, "I") or 0) & 0x60000011 == 0x11 and (at(b, o, "I") or 0) & 0x60000011 == 1 for a, b in both)
        self.pick("flags", range(8, 0x30, 4), fits, "Kennzeichen der Vorlagen und Klassen")

        # Eintraege der Objekttabelle: eingebaute Klassen sind verankert (RootSet), Seriennummern sind alle verschieden
        native = [ue.read(ue.item(self.anchor(n)), self.item_step) for n in ("Object", "Class", "Actor", "Pawn", "World", "Struct")]
        self.pick("item_flags", [o for o in range(0, self.item_step, 4) if not self.item_object <= o < self.item_object + 8],
                  lambda o: all((at(e, o, "I") or 0) & 0x60200000 == 0x40000000 for e in native), "eingebaute Klassen sind verankert")
        raw = np.frombuffer(ue.read(ue.chunk(0), self.item_step * 65536), "<i4").reshape(65536, -1)

        def serial(o):
            if o % 4 or o == self.item_flags or self.item_object <= o < self.item_object + 8 or o + 4 > self.item_step:
                return False
            used = raw[:, o // 4]
            used = used[used != 0]
            return len(used) > 20 and used.min() > 0 and len(np.unique(used)) == len(used)
        self.pick("item_serial", range(0, self.item_step, 4), serial, "Seriennummern kommen nur einmal vor")

    def packages(self, table, plain):
        """Sammelt {Name: [Objekte]} der beiden Pakete, die jedes Unreal-Spiel hat."""
        heads = self.ue.bulk(table, 0, max(self.cls, self.name, self.outer) // 8 + 1)
        outers, names = heads[:, self.outer // 8], heads[:, self.name // 8]
        self.vtables, self.known = np.unique(heads[:, 0]), {}  # bei der naechsten VTable hoert die vorige auf
        tops = {plain(name): obj for obj, name in zip(table[outers == 0].tolist(), names[outers == 0].tolist())}
        for top in ("/Script/CoreUObject", "/Script/Engine"):
            mine = outers == tops.get(top, -1 % (1 << 64))
            for obj, name in zip(table[mine].tolist(), names[mine].tolist()):
                self.known.setdefault(plain(name), []).append(obj)
        self.ue.remember({n: found[0] for n, found in self.known.items() if len(found) == 1})
        return all(n in self.known for n in ("Guid", "Actor", "World", "KismetSystemLibrary", "ActorComponent", "Default__Pawn"))

    def anchor(self, name, kind=None):
        """Ein Objekt aus CoreUObject oder Engine."""
        for obj in self.known.get(name, ()):
            if kind is None or self.ue.name(self.ue.cls(obj)) == kind:
                return obj
        raise LayoutError(f"{UPDATED} ({name} fehlt)")

    def structs(self):
        ue = self.ue
        line = [self.anchor(n, "Class") for n in ("Class", "Struct", "Field", "Object")] + [0]
        blobs = [ue.read(o, 0x120) for o in line[:-1]]
        self.pick("super", range(0x28, 0x90, 8), lambda o: all(at(b, o, "Q") == up for b, up in zip(blobs, line[1:])), "Class > Struct > Field > Object")

        sizes = [(ue.read(self.anchor(n, "ScriptStruct"), 0x120), size) for n, size in (("Guid", 16), ("Color", 4), ("LinearColor", 16), ("Transform", 96),
                                                                                       ("Vector", 24), ("Vector2D", 16))]
        self.pick("size", range(0x28, 0xC0, 4), lambda o: all(at(b, o, "i") == size for b, size in sizes), "Größe von Guid, Color, Vector ...")

        # Funktionen einer Klasse haengen als Kette an ihr
        actor = self.anchor("Actor", "Class")
        blob = ue.read(actor, 0x120)
        mine = lambda f: bool(f) and f % 8 == 0 and ue.ptr(f + self.outer) == actor and ue.name(ue.cls(f)) == "Function"
        self.pick("children", range(0x28, 0xA0, 8), lambda o: mine(at(blob, o, "Q")), "erste Funktion von Actor")
        first = at(blob, self.children, "Q")

        def chain(o):
            seen, f = set(), first
            while f and mine(f) and f not in seen:
                seen.add(f)
                f = ue.ptr(f + o)
            return not f and len(seen) > 20
        self.pick("next", range(0x20, 0x60, 8), chain, "Kette der Funktionen von Actor")

        line = [(ue.read(self.anchor(n, "Class"), 0x300), self.anchor("Default__" + n)) for n in ("Object", "Actor", "Pawn")]
        self.pick("default_object", range(0x60, 0x300, 8), lambda o: all(at(b, o, "Q") == default for b, default in line), "Default__Actor und andere")

    def letters(self, first, name, after):
        """Namen einer Kette von Feldern, hoechstens zehn."""
        out, ue = [], self.ue
        while first and len(out) < 10:
            out.append(ue.fname(first + name))
            first = ue.ptr(first + after)
        return out

    def properties(self):
        ue = self.ue
        guid, plane, vector = (self.anchor(n, "ScriptStruct") for n in ("Guid", "Plane", "Vector"))

        # Plane erbt X, Y, Z von Vector: eigene Felder hat sie nur W. Die zweite Kette der Engine (PropertyLink) liefe dort weiter
        def fields(o, name, after):
            return self.letters(ue.ptr(guid + o), name, after) == list("ABCD") and self.letters(ue.ptr(plane + o), name, after) == ["W"]
        now = KNOWN["fields"], KNOWN["f_name"], KNOWN["f_next"]
        found, how = [now], "bestätigt"
        if not fields(*now):
            named = [(o, n) for o in range(0x28, 0xB0, 8) for n in range(8, 0x60, 4)
                     if ue.fname(ue.ptr(guid + o) + n) == "A" and ue.fname(ue.ptr(plane + o) + n) == "W"]
            found, how = [(o, n, x) for o, n in named for x in range(8, 0x80, 8) if fields(o, n, x)], "verschoben"
            # Der Anfang der zweiten Kette zeigt auf dasselbe erste Feld. Bei Structs ohne eigene Felder geht aber nur sie weiter
            heads = [ue.read(o, 0x120) for objs in self.known.values() for o in objs if ue.name(ue.cls(o)) in ("Class", "ScriptStruct")]
            own = lambda a, b: any(at(h, a, "Q") == 0 != at(h, b, "Q") for h in heads)
            found = [f for f in found if all(own(f[0], g[0]) and not own(g[0], f[0]) for g in found if g[0] != f[0])]
        if len(found) != 1:
            raise LayoutError(f"{UPDATED} (fields: {len(found) or 'kein'} Treffer)")
        for name, value in zip(("fields", "f_name", "f_next"), found[0]):
            self.set(name, value, f"{how}: Guid = A B C D, Plane = W")

        def chain(struct_obj):
            f, out = ue.ptr(struct_obj + self.fields), []
            while f and len(out) < 500:
                out.append(f)
                f = ue.ptr(f + self.f_next)
            return out
        fields_of = lambda n: [ue.read(f, 0x100) or ue.read(f, 0x80) for f in chain(self.anchor(n, "ScriptStruct"))]
        g, v, c, t = (fields_of(n) for n in ("Guid", "Vector", "Color", "Transform"))
        kind = lambda blob, o: ue.fname(at(blob, o, "Q") or 0) if (at(blob, o, "Q") or 0) > 0x10000 else ""
        self.pick("f_class", range(0, 0x30, 8), lambda o: kind(g[0], o) in ("IntProperty", "UInt32Property") and kind(t[0], o) == "StructProperty"
                  and kind(v[0], o) == "DoubleProperty" and kind(c[0], o) == "ByteProperty", "Art der Felder von Guid, Vector, Color")
        rows = [(b, i * size, size) for fs, size in ((g, 4), (v, 8), (c, 1)) for i, b in enumerate(fs)]
        self.pick("p_offset", range(0x28, 0x78, 4), lambda o: all(at(b, o, "i") == want for b, want, _ in rows), "Lage der Felder von Guid, Vector, Color")
        self.pick("p_size", range(0x28, 0x78, 4), lambda o: all(at(b, o, "i") == size for b, _, size in rows), "Größe der Felder von Guid, Vector, Color")

        # Anzahl: ueberall 1, nur feste Felder haben mehr. Bei denen liegt das naechste Feld entsprechend weiter hinten
        many = []
        for objs in self.known.values():
            for obj in objs if len(many) < 6 else ():
                if ue.name(ue.cls(obj)) in ("Class", "ScriptStruct"):
                    blobs = [ue.read(f, 0x80) for f in chain(obj)]
                    for a, b in zip(blobs, blobs[1:]):
                        gap, size = (at(b, self.p_offset, "i") or 0) - (at(a, self.p_offset, "i") or 0), at(a, self.p_size, "i") or 0
                        if size >= 4 and gap >= 3 * size and gap % size == 0 and at(a, self.p_size - 4, "i") == gap // size:
                            many.append((a, gap // size))
        ones = [b for b, _, _ in rows]
        self.pick("p_dim", range(0x28, 0x78, 4), lambda o: len(many) > 1 and all(at(b, o, "i") == 1 for b in ones) and all(at(b, o, "i") == n for b, n in many),
                  "feste Felder der Engine")

        inner = [(t[0], "Quat"), (t[1], "Vector"), (t[2], "Vector")]
        fits = lambda o: all((at(b, o, "Q") or 0) == self.anchor(n, "ScriptStruct") for b, n in inner)
        self.pick("p_inner", range(0x40, 0xF8, 8), fits, "Transform besteht aus Quat, Vector, Vector")

    def functions(self):
        """Kennzeichen der Parameter und Funktionen. An ihnen haengt jeder Aufruf im Spiel."""
        ue = self.ue
        params = lambda f: {ue.fname(p + self.f_name): ue.read(p, 0x100) or ue.read(p, 0x80) for p in ue.fields(f)}
        get, move, begin, tick = (ue.member(self.anchor("Actor", "Class"), n) for n in ("K2_GetActorLocation", "K2_SetActorLocation", "ReceiveBeginPlay", "ReceiveTick"))
        trace = ue.member(self.anchor("KismetSystemLibrary", "Class"), "LineTraceSingle")
        a, b = params(get), params(move)
        guid = ue.read(ue.ptr(self.anchor("Guid", "ScriptStruct") + self.fields), 0x80)
        # Parameter 0x80, Ausgabe 0x100, Rueckgabe 0x400
        rows = [(a["ReturnValue"], 0x580), (b["NewLocation"], 0x80), (b["SweepHitResult"], 0x180), (b["bTeleport"], 0x80), (b["ReturnValue"], 0x580), (guid, 0)]
        self.pick("p_flags", range(0x28, 0x78, 4), lambda o: all((at(p, o, "Q") or 0) & 0x580 == want and at(p, o, "Q") for p, want in rows),
                  "Parameter von K2_SetActorLocation")
        # eingebaut 0x400, Ereignis 0x800, statisch 0x2000, aufrufbar 0x4000000, ueberschreibbar 0x8000000
        rows = [(ue.read(f, 0x140), want) for f, want in ((get, 0x4000400), (move, 0x4000400), (trace, 0x4002400), (begin, 0x8000800), (tick, 0x8000800))]
        self.pick("func_flags", range(self.size + 4, 0x130, 4), lambda o: all((at(r, o, "I") or 0) & 0xC002C00 == want for r, want in rows),
                  "eingebaute und überschreibbare Funktionen von Actor")

        # Rueckgabe von K2_GetActorLocation: eigener Code je eingebauter Funktion, ein gemeinsamer fuer alle ueberschreibbaren
        blobs = [ue.read(f, 0x140) for f in (get, move, trace, begin, tick)]

        def code(o):
            goals = [at(r, o, "Q") for r in blobs]
            return all(g and ue.runs(g) for g in goals) and goals[3] == goals[4] and len(set(goals)) == 4
        self.pick("func_code", range(self.size + 8, 0x138, 8), code, "Maschinencode von K2_GetActorLocation und anderen")

    # ---------- Maschinencode ----------
    def body(self, address, limit=0x4000):
        """Code einer Spielfunktion. Wo sie endet, steht in der Ausnahmetabelle des Programms."""
        ue = self.ue
        rva = address - ue.base
        table = ue.unwind()
        i = int(np.searchsorted(table[:, 0], rva, "right")) - 1
        if i < 0 or table[i, 1] <= rva:
            raw = ue.read(address, 0x80) or b""  # winzige Funktionen stehen nicht darin
            end = raw.find(b"\xcc\xcc")
            return raw[:end] if end >= 0 else raw
        end = int(table[i, 1])
        while i + 1 < len(table) and int(table[i + 1, 0]) - end < 16 and (ue.u8(ue.base + int(table[i + 1, 2])) or 0) >> 3 & 4:
            i += 1  # Fortsetzung derselben Funktion
            end = int(table[i, 1])
        return ue.read(address, min(end - rva, limit)) or b""

    def native(self, owner, name):
        """Code einer eingebauten Spielfunktion."""
        ue = self.ue
        f = ue.member(ue.find_object(owner), name)
        if not f or not (ue.u32(f + self.func_flags) or 0) & 0x400:
            raise LayoutError(f"{UPDATED} ({name} fehlt)")
        return self.body(ue.ptr(f + self.func_code))

    def slots(self, vtable):
        """Funktionen einer VTable bis zum Anfang der naechsten."""
        ue = self.ue
        i = int(np.searchsorted(self.vtables, vtable, "right"))
        end = int(self.vtables[i]) if i < len(self.vtables) else vtable + 0x2000
        out = []
        for f in struct.unpack(f"<{(n := min((end - vtable) // 8, 700))}Q", ue.read(vtable, 8 * n) or bytes(8 * n)):
            if not ue.runs(f):
                break
            out.append(f)
        return out

    def events(self):
        """ProcessEvent: die einzige Funktion von Object, die nachsieht, ob eine Spielfunktion eingebaut ist (FunctionFlags & 0x400)."""
        ue, flags = self.ue, self.func_flags
        whole, part = re.escape(struct.pack("<I", flags)), re.escape(struct.pack("<I", flags + 1))
        reg = rb"[\x80-\x83\x85-\x87]"
        test = re.compile(rb"\xf7" + reg + whole + rb"\x00\x04\x00\x00|\xf6" + reg + part + rb"\x04|\x0f\xba[\xa0-\xa3\xa5-\xa7]" + whole + rb"\x0a"
                          rb"|\x8b[\x80-\x83\x85-\x8b\x8d-\xbf]" + whole + rb".{0,24}?(?:\xa9|\xf7[\xc0-\xc7])\x00\x04\x00\x00", re.S)
        vtable = ue.ptr(ue.find_object("Default__Object"))
        bodies = [self.body(f, 0x1000) for f in self.slots(vtable)]
        fits = lambda s: 0 <= s < len(bodies) and bool(test.search(bodies[s]))
        found = [s for s in range(len(bodies)) if fits(s)]
        if len(found) != 1:  # hier zaehlt auch der bekannte Platz nur, wenn er der einzige ist: ein falscher Aufruf stuerzt ab
            raise LayoutError(f"{UPDATED} (ProcessEvent: {len(found) or 'kein'} Treffer)")
        slot = found[0]
        code = ue.ptr(vtable + 8 * slot)
        same = [ue.ptr(ue.ptr(ue.find_object("Default__" + n)) + 8 * slot) for n in ("GameViewportClient", "GameInstance", "DataTable", "KismetMathLibrary")]
        own = ue.ptr(ue.ptr(ue.find_object("Default__Actor")) + 8 * slot)  # Actor hat eine eigene Fassung, die am Ende die von Object ruft
        jumps = {own + m.start() + 5 + struct.unpack("<i", m.group(1))[0] for m in re.finditer(rb"(?s)(?=[\xe8\xe9](.{4}))", self.body(own))}
        if any(f != code for f in same) or own != code and code not in jumps:
            raise LayoutError(f"{UPDATED} (ProcessEvent ist nicht eindeutig)")
        self.set("process_event", slot, f"{'bestätigt' if slot == KNOWN['process_event'] else 'verschoben'}: prüft als Einzige FunctionFlags, Actor ruft sie")

    def ticks(self):
        """GameViewportClient::Tick. Mit einer Kommazahl (Dauer des Bilds in xmm1) ruft GameEngine an ihrem Feld GameViewport nur zwei auf: Tick
        und SetDropDetail. Tick ist zuerst deklariert und haengt an einer Bedingung mehr (nicht im Leerlauf)."""
        ue = self.ue
        engine = ue.find_object("Default__GameEngine")
        want = struct.pack("<I", ue.off(engine, "GameViewport") - engine)
        start, size = ue.section(b".text")
        jump = rb"(?:[\x74\x75].|\x0f[\x84\x85].{4})"
        call = re.compile(rb"\x48\x85\xc9" + jump + rb"((?:.{2,12}?" + jump + rb")?)\x48\x8b\x01.{0,12}?(?:\x0f\x28[\xc8-\xcf]|\x41\x0f\x28[\xc8-\xcf]"
                          rb"|\xf3\x0f\x10[\x08-\x0f\x48-\x4f\x88-\x8f]).{0,12}?\xff\x90(.{4})", re.S)
        found = {}  # {Platz: haengt an einer weiteren Bedingung}
        for begin in range(0, size, 0x1000000):  # in Stuecken, sonst liegen auf einmal 100 MB im Speicher
            text, pos = ue.read(start + begin, min(0x1000060, size - begin)) or b"", 0
            while (pos := text.find(want, pos)) >= 0:
                if text[pos - 3:pos - 1] in (b"\x48\x8b", b"\x49\x8b") and text[pos - 1] in b"\x88\x89\x8a\x8b\x8d\x8e\x8f" \
                        or text[pos - 4:pos] == b"\x49\x8b\x8c\x24":  # mov rcx, [GameEngine + GameViewport]
                    piece = text[pos + 4:pos + 0x54]
                    hit = call.search(piece)
                    if hit and hit.end() == piece.find(b"\xff\x90") + 6:  # der erste Aufruf danach muss es sein
                        place = struct.unpack("<I", hit.group(2))[0]
                        found[place] = found.get(place, False) or bool(hit.group(1))
                pos += 1
        slots = [place for place, checked in found.items() if checked]
        if len(found) != 2 or len(slots) != 1 or slots[0] != min(found) or slots[0] % 8:
            raise LayoutError(f"{UPDATED} (Bildtakt: {len(found) or 'kein'} Treffer)")
        slot = slots[0] // 8
        if slot >= len(self.slots(ue.ptr(ue.find_object("Default__GameViewportClient")))) or slot == self.process_event:
            raise LayoutError(f"{UPDATED} (Bildtakt)")
        self.set("tick", slot, f"{'bestätigt' if slot == KNOWN['tick'] else 'verschoben'}: so ruft GameEngine ihr GameViewport")

    def component_ticks(self):
        """ActorComponent::TickComponent. Der Taktgeber jeder Komponente (PrimaryComponentTick) ruft es als einziges mit einer Kommazahl auf."""
        ue = self.ue
        default = ue.find_object("Default__ActorComponent")
        ticker = ue.ptr(ue.off(default, "PrimaryComponentTick"))
        call = re.compile(rb"(?:\xf3\x0f(?:\x59|\x10)|\x0f\x28)[\xc8-\xcf](?:(?!\xff[\x90-\x97]|\xe8).){0,24}?\xff[\x90-\x97](.{4})", re.S)
        found = {struct.unpack("<I", m.group(1))[0] for i in range(4) if ue.runs(f := ue.ptr(ticker + 8 * i)) for m in call.finditer(self.body(f, 0x400))}
        found = {o for o in found if o % 8 == 0 and o < 8 * len(self.slots(ue.ptr(default)))}
        if len(found) != 1:
            raise LayoutError(f"{UPDATED} (Takt der Komponenten: {len(found) or 'kein'} Treffer)")
        slot = found.pop() // 8
        self.set("tick_component", slot, f"{'bestätigt' if slot == KNOWN['tick_component'] else 'verschoben'}: so ruft PrimaryComponentTick seine Komponente")

    def clock(self):
        """Uhren der Welt. GameplayStatics liest sie direkt, die Stelle steht also im Code dieser Funktionen."""
        load = re.compile(rb"\xf2\x0f\x10[\x80-\x83\x85-\x87](.{4})", re.S)
        got = {}
        for name in ("GetTimeSeconds", "GetUnpausedTimeSeconds", "GetRealTimeSeconds", "GetAudioTimeSeconds"):
            spots = {struct.unpack("<I", m.group(1))[0] for m in load.finditer(self.native("GameplayStatics", name))}
            if len(spots) != 1:
                raise LayoutError(f"{UPDATED} (Uhr der Welt)")
            got[name] = spots.pop()
        first = min(got.values())
        if sorted(got.values()) != [first, first + 8, first + 16, first + 24] or not 0x100 < first < 0x4000 or first % 8:
            raise LayoutError(f"{UPDATED} (Uhr der Welt)")
        for name, value in (("world_seconds", got["GetTimeSeconds"]), ("real_seconds", got["GetRealTimeSeconds"])):
            self.set(name, value, f"{'bestätigt' if value == KNOWN[name] else 'verschoben'}: Code von GameplayStatics")

    def montage(self):
        """Laufende Bewegungsablaeufe einer Figur und die Stelle darin, beides aus Montage_GetPosition."""
        code = self.native("AnimInstance", "Montage_GetPosition")
        spots = {struct.unpack("<I", m)[0] for m in re.findall(rb"(?s)\xf3\x0f\x10[\x80-\x83\x85-\x87](.{4})", code)}
        short = rb"[\x40-\x43\x45-\x4b\x4d-\x53\x55-\x5b\x5d-\x63\x65-\x6b\x6d-\x73\x75-\x7b\x7d-\x7f]"
        long = rb"[\x80-\x83\x85-\x8b\x8d-\x93\x95-\x9b\x9d-\xa3\xa5-\xab\xad-\xb3\xb5-\xbb\xbd-\xbf]"

        def loads(op):
            """Abstaende, von denen dieser Befehl laedt."""
            return {m[0] for m in re.findall(op + short + rb"(?s:(.))", code)} | \
                {struct.unpack("<I", m)[0] for m in re.findall(op + long + rb"(?s:(.{4}))", code)}
        counts, starts = loads(rb"[\x48-\x4f]\x63") | loads(rb"[^\x48-\x4f]\x8b"), loads(rb"[\x48-\x4f]\x8b")
        lists = {o for o in starts if o + 8 in counts and 0x28 <= o < 0x1000 and o % 8 == 0}
        if len(spots) != 1 or len(lists) != 1:
            raise LayoutError(f"{UPDATED} (Bewegungsabläufe)")
        for name, value in (("clips", lists.pop()), ("clip_at", spots.pop())):
            self.set(name, value, f"{'bestätigt' if value == KNOWN[name] else 'verschoben'}: Code von Montage_GetPosition")

    # ---------- Daten des Spiels ----------
    def scene(self):
        """Lage und Ausdehnung einer Komponente in der Welt. Haengt sie an keiner anderen, ist ihr Ort gleich der RelativeLocation."""
        ue, rows = self.ue, []
        # Lose Treffer-Kapseln aus Kaempfen sind nirgends angemeldet und haben keine Ausdehnung. Es zaehlt nur, was seine Figur traegt
        capsules = [c for c in ue.some("CapsuleComponent", 400) if ue.isa(ue.outer(c), "Actor") and ue.ptr(ue.off(ue.outer(c), "RootComponent")) == c][:100]
        for obj in capsules + ue.some("StaticMeshComponent", 150):
            raw = ue.read(obj, 0x400)
            place, size = ue.off(obj, "RelativeLocation") - obj, ue.off(obj, "RelativeScale3D") - obj
            spot = at(raw, place, "3d")
            if raw and spot and any(spot) and not ue.ptr(ue.off(obj, "AttachParent")):
                rows.append((raw, spot, at(raw, size, "3d"), obj in capsules))
        capsules = [r for r in rows if r[3]]
        if len(rows) < 5:
            raise LayoutError("Erst eine Welt laden")

        def placed(o):
            ok = 0
            for raw, spot, size, _ in rows:
                turn = at(raw, o, "4d")
                ok += bool(turn) and at(raw, o + 0x20, "3d") == spot and at(raw, o + 0x40, "3d") == size and abs(sum(v * v for v in turn) - 1) < 1e-3
            return ok >= 0.8 * len(rows)

        def around(o):
            ok = 0
            for raw, spot, _, _ in capsules:
                box = at(raw, o, "7d")
                ok += bool(box) and max(abs(a - b) for a, b in zip(box, spot)) < 1 and 0 < min(box[3:6]) and max(box[3:6]) < 1e5 \
                    and 0 < box[6] <= 1.01 * sum(v * v for v in box[3:6]) ** 0.5
            return len(capsules) > 2 and ok >= 0.8 * len(capsules)
        for name, fits, how in (("transform", placed, "Ort, Drehung und Größe freistehender Komponenten"),
                                ("bounds", around, "Mitte und Ausdehnung freistehender Kapseln")):
            try:
                self.pick(name, range(0x28, 0x3A0, 8), fits, how)
            except LayoutError:  # das andere geht vielleicht trotzdem
                pass

    def tables_ok(self, offset, samples):
        ue, good = self.ue, 0
        for table in samples:
            data, count, room = at(ue.read(table + offset, 16), 0, "Qii")
            raw = ue.read(data, 0x18 * min(count, 20)) if data > 0x10000 and 0 < count <= room < 1000000 else None
            rows = [struct.unpack_from("<IIQ", raw, i) for i in range(0, len(raw), 0x18)] if raw else []
            good += bool(rows) and all(ue.plain(n) and row > 0x10000 and row % 4 == 0 for n, _, row in rows if row)
        return good >= 0.6 * len(samples)  # leere Tabellen gibt es auch

    def tables(self):
        """Zeilen einer DataTable: eine TMap aus Name und Adresse gleich hinter RowStruct."""
        ue = self.ue
        samples = ue.some("DataTable", 60)
        if len(samples) < 5:
            raise LayoutError(LOADING)
        after = ue.off(samples[0], "RowStruct") - samples[0]
        self.pick("row_map", range(after + 8, after + 0x60, 8), lambda o: self.tables_ok(o, samples), "Zeilen der Spieltabellen")

    def texts(self):
        """Anzeigetext in der Sprache des Spielers, geprueft an den Namen in den Spieltabellen."""
        ue, blobs = self.ue, []
        for table in ue.some("DataTable", 1000):
            if len(blobs) >= 60:
                break
            row = ue.ptr(ue.off(table, "RowStruct"))
            field = next((o for o, f in ue.props(row).values() if ue.kind(f) == "TextProperty"), None) if row else None
            if field is not None:
                blobs += [ue.read(ue.ptr(a + field), 0x80) for a in list(ue.rows(table).values())[:20]]
        blobs = [b for b in blobs if b]

        def readable(raw, o):
            data, count, room = at(raw, o, "Qii") or (0, 0, 0)
            text = ue.read(data, 2 * count) if data > 0x10000 and 1 < count <= room < 20000 else None
            return bool(text) and text[-2:] == b"\0\0" and "\0" not in text[:-2].decode("utf-16le", "replace")
        if len(blobs) < 5:
            raise LayoutError(LOADING)
        self.pick("text", range(8, 0x70, 8), lambda o: sum(readable(b, o) for b in blobs) >= 0.7 * len(blobs), "Namen in den Spieltabellen")

    def enums(self):
        """Namen und Werte einer Aufzaehlung."""
        ue, enum = self.ue, self.ue.find_object("ECollisionChannel")
        head = ue.read(enum, 0x100)

        def fits(o):
            data, count, room = at(head, o, "Qii") or (0, 0, 0)
            raw = ue.read(data, 48) if data > 0x10000 and 20 < count <= room < 200 else None
            return bool(raw) and all(ue.plain(at(raw, 16 * i, "I")).split("::")[-1].startswith("ECC_") and at(raw, 16 * i + 8, "q") == i for i in range(3))
        self.pick("enum_names", range(0x28, 0x90, 8), fits, "Werte von ECollisionChannel")

    def hidden(self, name):
        """Abstand eines Felds aus HIDDEN. Hat sich seine Umgebung veraendert, gibt es einen Fehler."""
        if name not in self.places:
            ue = self.ue
            kind, before, shift, after, gap = HIDDEN[name]
            cls = ue.find_object(kind)
            props = ue.props(cls) if cls else {}
            end = ue.i32(cls + self.size) if cls and after is None else props.get(after, (None,))[0]
            if before not in props or end is None or end - props[before][0] != gap:
                raise LayoutError(f"{UPDATED} ({kind})" if cls else LOADING)
            self.places[name] = props[before][0] + shift
            self.notes[name] = self.places[name], f"bestätigt: liegt unverändert hinter {before}"
        return self.places[name]
