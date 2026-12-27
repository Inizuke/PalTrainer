"""Liest die Unreal-Strukturen von Palworld per Pymem.

Keine festen Adressen: GNames und GUObjectArray werden im Datenbereich des Programms gesucht, Property-Offsets kommen aus der
Reflection des Spiels und die Abstaende der Engine selbst aus layout.py, das sie beim Verbinden nachprueft.
"""
import ctypes
import re
import struct
import threading
import time
from ctypes import wintypes

import numpy as np
import pymem

from layout import LOADING, UPDATED, Layout, LayoutError

PROCESSES = "Palworld-Win64-Shipping.exe", "Palworld-WinGDK-Shipping.exe"  # Steam, Xbox-App. Eigene Server (PalServer-...) nie
DEAD = 0x20200000             # dasselbe in der Objekttabelle: zerstoert, wartet nur noch auf die Speicherbereinigung
# Direkt statt ueber Pymem: ein Drittel schneller, und PyDLL gibt Pythons Sperre nicht her. Sonst schiebt sich bei jedem der vielen
# kleinen Zugriffe womoeglich ein anderer Thread dazwischen, und das Ausweichen kommt ein Bild zu spaet
READ = ctypes.PyDLL("kernel32").ReadProcessMemory
READ.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
READ.restype = wintypes.BOOL
GARBAGE_FLAGS = 0x60000000  # RF_BeginDestroyed/Garbage, prueft das Spiel selbst so
TYPES = {"Class", "ScriptStruct", "Enum", "BlueprintGeneratedClass", "WidgetBlueprintGeneratedClass", "AnimBlueprintGeneratedClass", "UserDefinedStruct",
         "UserDefinedEnum"}
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = wintypes.HANDLE


class NoGame(RuntimeError):
    """Meldung, die so in der Oberflaeche angezeigt wird."""


def running():
    """[(Prozessnummer, Dateiname)] aller laufenden Palworld-Spiele. Bekannte Namen zuerst, sonst jeder, der genauso aufgebaut ist."""
    found = [(e.th32ProcessID, e.szExeFile.decode("latin1", "replace")) for e in pymem.process.list_processes()]
    found = sorted({(pid, name) for pid, name in found if re.fullmatch(r"Palworld-(?!.*Server).+-Shipping\.exe", name, re.I)})
    return [x for x in found if x[1].lower() in map(str.lower, PROCESSES)] or found


def attach():
    """Oeffnet das laufende Spiel."""
    alive, refused = [], False
    for pid, name in running():
        handle = kernel32.OpenProcess(0x1F0FFF, False, pid)
        if not handle:
            refused = refused or ctypes.get_last_error() == 5  # Zugriff verweigert, sonst ist es gerade zu Ende gegangen
            continue
        code = wintypes.DWORD()
        ended = kernel32.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code)) and code.value != 259
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        if not ended:  # beendete stehen manchmal noch in der Liste
            alive.append((pid, name))
    if len(alive) > 1:
        raise NoGame("Palworld läuft mehrmals. Bitte nur ein Spiel offen lassen")
    if not alive:
        raise NoGame("Palworld läuft mit Administratorrechten. Starte es ohne oder den Trainer auch als Administrator" if refused else "Palworld läuft nicht")
    pm = pymem.Pymem()
    pm.open_process_from_id(alive[0][0])
    return pm, alive[0][1]


class UE:
    def __init__(self):
        self.pm, self.exe = attach()
        self.start()

    def start(self):
        self._names = {}
        self._props = {}
        self._lines = {}             # {Klasse: Namen der Klasse und aller Basisklassen}
        self._where = {}             # {Name: Objekt} aus frueheren Suchen
        self._sizes = {}             # Antworten von size() und place(), die aendern sich im laufenden Spiel nicht
        self._chunks = {}            # {Nummer: Adresse} der Stuecke der Objekttabelle, sie bleiben immer liegen
        self._unwind = None
        self._shot, self._shooting = (-1.0, None), threading.Lock()
        try:
            self.base = self.pm.base_address
            self._read_header()
            self.layout = Layout(self)
            self._find_globals()
            self.layout.core()
        except BaseException as e:
            self.close()
            if isinstance(e, (TypeError, pymem.exception.PymemError)):
                raise NoGame(LOADING) from e  # das Programm ist noch gar nicht ganz da
            raise

    def close(self):
        """Gibt den Zugriff auf das Spiel wieder her."""
        try:
            self.pm.close_process()
        except Exception:
            pass

    # ---------- Rohzugriff ----------
    def read(self, addr, size):
        try:
            data = (ctypes.c_char * size)()
            return data.raw if READ(self.pm.process_handle, addr, data, size, None) else None
        except (TypeError, ValueError, ctypes.ArgumentError):
            return None

    def into(self, addr, target, size):
        """Liest direkt in einen vorhandenen Puffer (Adresse target im eigenen Speicher)."""
        return bool(READ(self.pm.process_handle, addr, target, size, None))

    def _unpack(self, fmt, addr, size):
        data = self.read(addr, size) if addr else None
        return struct.unpack(fmt, data)[0] if data else None

    def u8(self, a): return self._unpack("<B", a, 1)
    def i32(self, a): return self._unpack("<i", a, 4)
    def u32(self, a): return self._unpack("<I", a, 4)
    def i64(self, a): return self._unpack("<q", a, 8)
    def ptr(self, a): return self._unpack("<Q", a, 8) or 0
    def f32(self, a): return self._unpack("<f", a, 4)
    def f64(self, a): return self._unpack("<d", a, 8)

    def u16(self, a): return self._unpack("<H", a, 2)

    def write(self, a, data): self.pm.write_bytes(a, bytes(data), len(data))
    def w_u8(self, a, v): self.write(a, bytes([v]))
    def w_u16(self, a, v): self.write(a, struct.pack("<H", int(v)))
    def w_i32(self, a, v): self.write(a, struct.pack("<i", int(v)))
    def w_i64(self, a, v): self.pm.write_longlong(a, int(v))
    def w_f32(self, a, v): self.pm.write_float(a, float(v))

    def items(self, a):
        """Zeiger eines TArray<UObject*>."""
        n = self.i32(a + 8) or 0
        raw = self.read(self.ptr(a), n * 8) if 0 < n < 100000 else None
        return struct.unpack(f"<{n}Q", raw) if raw else ()

    # ---------- Programmdatei ----------
    def _read_header(self):
        """Bereiche des Programms und woran man genau diese Fassung wiedererkennt."""
        pe = self.base + (self.u32(self.base + 0x3C) or 0)
        head = self.read(pe, 24)
        if not head or head[:4] != b"PE\0\0":
            raise NoGame(LOADING)
        count, opt = struct.unpack("<H12xH", head[6:22])
        self.image = self.u32(pe + 0x50)
        self.build = f"{struct.unpack_from('<I', head, 8)[0]:08x}-{self.image:x}"  # Zeitstempel und Groesse, aendern sich mit jedem Update
        self.sections = {}
        for i in range(count):
            s = self.read(pe + 24 + opt + 40 * i, 40)
            size, rva = struct.unpack("<II", s[8:16])
            self.sections.setdefault(s[:8].rstrip(b"\0"), (self.base + rva, size))
        self._text = self.section(b".text")

    def section(self, name):
        """(Adresse, Groesse) eines Bereichs"""
        if name not in self.sections:
            raise LayoutError(f"{UPDATED} ({name.decode()} fehlt)")
        return self.sections[name]

    def inside(self, address):
        """Liegt die Adresse im Programm selbst?"""
        return bool(address) and self.base < address < self.base + self.image

    def runs(self, address):
        """Liegt dort Maschinencode des Programms?"""
        return bool(address) and self._text[0] <= address < self._text[0] + self._text[1]

    def unwind(self):
        """Ausnahmetabelle des Programms: Anfang, Ende und Zusatzdaten jeder Funktion."""
        if self._unwind is None:
            start, size = self.section(b".pdata")
            table = np.frombuffer(self.gather(start, size // 12 * 12), "<u4").reshape(-1, 3)
            self._unwind = table[table[:, 0] > 0]
        return self._unwind

    def gather(self, start, size):
        """Ein grosses Stueck am Rand des Lesbaren: was fehlt, wird zu Nullen."""
        return self.read(start, size) or b"".join(self.read(start + o, min(0x1000, size - o)) or bytes(min(0x1000, size - o)) for o in range(0, size, 0x1000))

    # ---------- Globale Tabellen ----------
    def _find_globals(self):
        start, size = self.section(b".data")
        data = self.gather(start, size & ~0xFFF)
        q = np.frombuffer(data, "<u8")
        d = np.frombuffer(data, "<i4")
        heap = (q > 0x10000) & (q < 0x7FFF00000000)

        # FNamePool: Block 0 beginnt immer mit "None", "ByteProperty". Davor stehen Nummer und Fuellstand des letzten Blocks
        self.gnames = 0
        for i in np.nonzero(heap & ((q & 0xFFFF) == 0))[0]:
            head = self.read(int(q[i]), 20)
            if head and head[2:6] == b"None" and head[8:20] == b"ByteProperty":
                self.gnames = start + int(i) * 8 - 0x10
                sizes, (last, cursor) = struct.unpack("<H4xH", head[:8]), (int(d[2 * i - 2]), int(d[2 * i - 1])) if i else (-1, 0)
                if [s & 0xFFC1 for s in sizes] != [4 << 6, 12 << 6] or not (0 <= last < 8192 and 0 < cursor <= 0x20000 and q[i + last]) or q[i + last + 1]:
                    raise LayoutError(f"{UPDATED} (Namen)")
                break

        # FChunkedFixedUObjectArray: Objects**, Prealloc*, Max, Num, MaxChunks, NumChunks
        self.gobjects = 0
        n = len(q) - 4
        mx, num, mc, nc = d[4::2][:n], d[5::2][:n], d[6::2][:n], d[7::2][:n]
        ok = heap[:n] & (num > 10000) & (num <= mx) & (nc == (num.astype("i8") + 65535) // 65536) & (mc >= nc) & (mc == mx // 65536)
        for i in np.nonzero(ok)[0]:
            if self.layout.items(self.ptr(int(q[i]))):
                self.gobjects = start + int(i) * 8
                break
        if not self.gnames or not self.gobjects:
            raise LayoutError(f"{LOADING} oder wurde aktualisiert (Namen und Objekte nicht gefunden)")

    # ---------- Namen ----------
    def fname(self, addr):
        data = self.read(addr, 8)
        if not data:
            return ""
        idx, num = struct.unpack("<II", data)
        return self.plain(idx) + (f"_{num - 1}" if num else "")

    def plain(self, idx):
        """Name zu einer Nummer im Namensverzeichnis."""
        if idx not in self._names:
            entry = self.ptr(self.gnames + 0x10 + (idx >> 16) * 8) + (idx & 0xFFFF) * 2 if idx >> 16 < 8192 else 0
            head = self.read(entry, 2)
            if not head:
                return ""
            h = head[0] | head[1] << 8
            raw = self.read(entry + 2, (h >> 6) * (2 if h & 1 else 1)) or b""
            self._names[idx] = raw.decode("utf-16le" if h & 1 else "latin1", "replace")
        return self._names[idx]

    def name_blocks(self):
        """Das ganze Namensverzeichnis, ein Stueck nach dem anderen."""
        last, cursor = struct.unpack("<II", self.read(self.gnames + 8, 8))
        for b in range(last + 1):
            yield self.read(self.ptr(self.gnames + 0x10 + b * 8), cursor if b == last else 0x20000) or b""

    def plain_many(self):
        """Wie plain, aber fuer viele tausend Namen auf einmal: liest das Verzeichnis nur einmal."""
        blocks = list(self.name_blocks())

        def plain(raw_name):
            number, start = raw_name >> 16 & 0xFFFF, (raw_name & 0xFFFF) * 2 + 2
            block = blocks[number] if number < len(blocks) else b""
            if start > len(block):
                return ""
            h = block[start - 2] | block[start - 1] << 8
            return block[start:start + (h >> 6) * (2 if h & 1 else 1)].decode("utf-16le" if h & 1 else "latin1", "replace")
        return plain

    def name_index(self, text):
        """Nummer eines Namens in genau dieser Schreibweise, None = gibt es nicht."""
        wide = any(ord(c) > 255 for c in text)
        want, sign = text.encode("utf-16le" if wide else "latin1"), len(text) << 6 | wide
        for b, raw in enumerate(self.name_blocks()):
            pos = raw.find(want)
            while pos >= 0:
                if pos % 2 == 0 and pos > 1 and (raw[pos - 2] | raw[pos - 1] << 8) & 0xFFC1 == sign:
                    return b << 16 | pos - 2 >> 1
                pos = raw.find(want, pos + 1)
        return None

    # ---------- UObject ----------
    def name(self, obj): return self.fname(obj + self.layout.name) if obj else ""
    def raw_name(self, obj): return self.read(obj + self.layout.name, 8)
    def cls(self, obj): return self.ptr(obj + self.layout.cls)
    def outer(self, obj): return self.ptr(obj + self.layout.outer) if obj else 0

    def spot(self, component):
        """Adresse des Orts einer Komponente in der Welt (drei f64), auch wenn sie an einer anderen haengt."""
        return component + self.layout.transform + 0x20

    def world(self, obj):
        """Welt, in der ein Objekt steht (0 = keine, es wird gerade geloescht)."""
        for _ in range(10):  # Figur, Ebene, Welt
            if not obj or self.name(self.cls(obj)) == "World":
                return obj
            obj = self.outer(obj)
        return 0

    def ident(self, struct_obj):
        """Eindeutiger Schluessel einer Klasse. Die Adresse allein reicht nicht: das Spiel entlaedt Klassen und vergibt sie neu."""
        return struct_obj, self.i64(struct_obj + self.layout.name)

    def supers(self, struct_obj):
        up = self.layout.super
        while struct_obj:
            yield struct_obj
            struct_obj = self.ptr(struct_obj + up)

    def isa(self, obj, class_name):
        return bool(obj) and any(self.name(c) == class_name for c in self.supers(self.cls(obj)))

    def chunk(self, number):
        if number not in self._chunks:
            at = self.ptr(self.ptr(self.gobjects) + number * 8)
            if not at:
                return 0
            self._chunks[number] = at
        return self._chunks[number]

    def item(self, obj):
        """Eintrag des Objekts in der Objekttabelle, 0 = steht nicht (mehr) darin."""
        idx, lay = self.i32(obj + self.layout.index) if obj else None, self.layout
        if idx is None or idx < 0 or not (chunk := self.chunk(idx >> 16)):
            return 0
        at = chunk + (idx & 0xFFFF) * lay.item_step
        return at if self.ptr(at + lay.item_object) == obj else 0

    def alive(self, obj):
        """Steht das Objekt noch in der Objekttabelle und ist nicht zerstoert?"""
        return bool(self.item(obj)) and not self.u32(obj + self.layout.flags) & GARBAGE_FLAGS

    def weak(self, addr):
        """TWeakObjectPtr -> Objekt (0, wenn ungueltig)."""
        return self.weak_of(self.read(addr, 8))

    def weak_of(self, raw):
        idx, serial = struct.unpack("<ii", raw) if raw else (0, 0)
        chunk, lay = self.chunk(idx >> 16) if 0 < idx < 1 << 25 else 0, self.layout
        item = self.read(chunk + (idx & 0xFFFF) * lay.item_step, lay.item_step) if chunk else None
        if not item or struct.unpack_from("<i", item, lay.item_serial)[0] != serial:
            return 0
        return 0 if struct.unpack_from("<I", item, lay.item_flags)[0] & DEAD else \
            struct.unpack_from("<Q", item, lay.item_object)[0]  # zerstoerte Objekte liegen noch bis zu einer Minute herum

    # ---------- Tabellen und Texte ----------
    def rows(self, table):
        """{Zeilenname: Adresse} einer UDataTable."""
        first = table + self.layout.row_map
        n = self.i32(first + 8) or 0
        raw = self.read(self.ptr(first), n * 0x18) if n > 0 else None
        out = {}
        for i in range(n if raw else 0):
            idx, num, row = struct.unpack_from("<IIQ", raw, i * 0x18)
            if row > 0x10000:
                out[self.plain(idx) + (f"_{num - 1}" if num else "")] = row
        return out

    def text(self, addr):
        """Anzeigetext eines FText in der aktuellen Spielsprache."""
        data = self.ptr(addr) + self.layout.text
        n = self.i32(data + 8) or 0
        raw = self.read(self.ptr(data), n * 2) if 0 < n < 4000 else None
        return raw.decode("utf-16le", "replace").rstrip("\0") if raw else ""

    def string(self, addr):
        """Inhalt eines FString."""
        n = self.i32(addr + 8) or 0
        raw = self.read(self.ptr(addr), n * 2) if 0 < n < 4000 else None
        return raw.decode("utf-16le", "replace").rstrip("\0") if raw else ""

    def enum(self, name):
        """{Wert: Name} einer Aufzaehlung (Name oder Objekt)."""
        first = (self.find_object(name) if isinstance(name, str) else name) + self.layout.enum_names
        n = self.i32(first + 8) or 0
        raw = self.read(self.ptr(first), n * 16) if 0 < n < 5000 else b""
        rows = [struct.unpack_from("<IIq", raw, 16 * i) for i in range(len(raw) // 16)]
        return {value: (self.plain(idx) + (f"_{num - 1}" if num else "")).split("::")[-1] for idx, num, value in rows}

    def row_struct(self, table):
        """Struct, der die Spalten einer UDataTable beschreibt."""
        return self.ptr(table + self.place("DataTable", "RowStruct"))

    def label(self, row):
        """Anzeigetext einer Zeile aus einer der Namenstabellen (DT_...NameText...)."""
        return self.text(row + self.place("PalLocalizedTextData", "TextData"))

    # ---------- Reflection ----------
    def fields(self, struct_obj):
        """FProperty-Adressen, die genau dieser Struct oder diese Funktion mitbringt."""
        f, after = self.ptr(struct_obj + self.layout.fields), self.layout.f_next
        while f:
            yield f
            f = self.ptr(f + after)

    def kind(self, field):
        """Art einer Property, zum Beispiel FloatProperty."""
        return self.fname(self.ptr(field + self.layout.f_class))

    def inner(self, field):
        """Struct, Klasse oder Aufzaehlung, zu der eine Property gehoert."""
        return self.ptr(field + self.layout.p_inner)

    def props(self, struct_obj):
        """{Property-Name: (Offset, FProperty)} inklusive Basisklassen."""
        key = self.ident(struct_obj)
        if key not in self._props:
            out, lay = {}, self.layout
            size = max(lay.p_offset + 4, lay.f_name + 8, lay.f_next + 8)
            for s in self.supers(struct_obj):
                f = self.ptr(s + lay.fields)
                while f:
                    raw = self.read(f, size)
                    if not raw:
                        break
                    idx, num = struct.unpack_from("<II", raw, lay.f_name)
                    out.setdefault(self.plain(idx) + (f"_{num - 1}" if num else ""), (struct.unpack_from("<i", raw, lay.p_offset)[0], f))
                    f = struct.unpack_from("<Q", raw, lay.f_next)[0]
            self._props[key] = out
        return self._props[key]

    def off(self, obj, *path):
        """Adresse einer Property; weitere Namen steigen in Structs ab."""
        st, addr, inner = self.cls(obj), obj, self.layout.p_inner
        for p in path:
            offset, f = self.props(st)[p]
            addr += offset
            st = self.ptr(f + inner)
        return addr

    def size(self, name):
        """Groesse eines Structs oder einer Klasse des Spiels in Bytes."""
        if name not in self._sizes:
            self._sizes[name] = self.i32(self._type(name) + self.layout.size)
        return self._sizes[name]

    def place(self, struct_name, *path):
        """Abstand eines Felds vom Anfang eines Structs oder einer Klasse, zum Beispiel place("Transform", "Translation")."""
        key = struct_name, *path
        if key not in self._sizes:
            st, out = self._type(struct_name), 0
            for p in path:
                offset, f = self.props(st)[p]
                out, st = out + offset, self.inner(f)
            self._sizes[key] = out
        return self._sizes[key]

    def _type(self, name):
        found = self.find_object(name)
        if not found:
            raise LayoutError(f"{UPDATED} ({name} fehlt)")
        return found

    def member(self, cls, name):
        """Funktion, die genau diese Klasse mitbringt (0 = keine)."""
        f, after = self.ptr(cls + self.layout.children) if cls else 0, self.layout.next
        while f and self.name(f) != name:
            f = self.ptr(f + after)
        return f

    def default(self, cls):
        """Vorlagenobjekt einer Klasse."""
        return self.ptr(cls + self.layout.default_object)

    # ---------- Suchen ----------
    def object_table(self, ordered=True):
        num, lay = self.i32(self.gobjects + 0x14), self.layout
        parts = []
        for c in range((num + 65535) // 65536):
            raw = self.read(self.chunk(c), min(65536, num - c * 65536) * lay.item_step)
            if raw:
                parts.append(np.frombuffer(raw, "<u8")[lay.item_object // 8::lay.item_step // 8])
        objs = np.concatenate(parts)
        if ordered:
            objs = np.sort(objs)
        return objs[objs > 0]

    def bulk(self, objs, offset, count=1):
        """count 8-Byte-Felder ab `offset` fuer alle Objekte, benachbarte in einem Rutsch. Eine Zeile je Objekt."""
        out, size = np.zeros((len(objs), count), "<u8"), 8 * count
        start = np.append(np.flatnonzero(np.diff(objs, prepend=0) > 0x2000), len(objs))
        for lo, hi in zip(start[:-1].tolist(), start[1:].tolist()):
            for i in range(lo, hi, 4096):
                g = objs[i:min(i + 4096, hi)]
                first = int(g[0])
                long = int(g[-1]) - first + offset + size
                block = np.empty((long + 7) // 8, "<u8")
                if self.into(first, block.ctypes.data, long):
                    at = ((g - g[0]).astype("i8") + offset) // 8
                    for k in range(count):
                        out[i:i + len(g), k] = block[at + k]
                else:
                    for j, o in enumerate(g.tolist()):
                        self.into(o + offset, out[i + j].ctypes.data, size)
        return out

    def snapshot(self, age=0):
        """(Objekte, ihre Klassen, ihre Namen) des ganzen Spiels. Wer gleichzeitig fragt, teilt sich eine Suche, aber nie eine, die
        schon vor der Frage angefangen hat. age: so viele Sekunden alt darf sie sein."""
        asked = time.perf_counter() - age
        with self._shooting:
            began, data = self._shot
            if data is None or began < asked:
                began, lay = time.perf_counter(), self.layout
                objs = self.object_table()
                first = min(lay.cls, lay.name)
                heads = self.bulk(objs, first, abs(lay.cls - lay.name) // 8 + 1)
                data = objs, heads[:, (lay.cls - first) // 8], heads[:, (lay.name - first) // 8]
                self._shot = began, data
                threading.Timer(3, self._forget, (began,)).start()
        return data

    def _forget(self, began):
        """Gibt die paar Megabyte wieder frei."""
        with self._shooting:
            if self._shot[0] == began:
                self._shot = -1.0, None

    def line(self, cls):
        """Namen einer Klasse und aller ihrer Basisklassen."""
        key = self.ident(cls)
        if key not in self._lines:
            self._lines[key] = {self.name(s) for s in self.supers(cls)}
        return self._lines[key]

    def is_template(self, obj):
        """Gehoert das Objekt zu einem Default-/Vorlagenobjekt? Funktionsaufrufe darauf lassen das Spiel abstuerzen."""
        while obj:
            name = self.name(obj)
            if name.startswith("Default__") or name.endswith("_GEN_VARIABLE"):
                return True
            obj = self.outer(obj)
        return False

    def find_instances(self, class_name, owner=None):
        """Alle echten Instanzen (keine Vorlagen) von class_name oder Unterklassen, auf Wunsch nur die, die owner gehoeren."""
        return self.find_all((class_name,), owner)[class_name]

    def find_all(self, names, owner=None):
        """{Klassenname: [Instanzen]} fuer mehrere Klassen mit einer einzigen Suche."""
        objs, classes, _ = self.snapshot()
        kinds = [(int(c), self.line(int(c))) for c in np.unique(classes) if c]
        out = {}
        for name in names:
            found = objs[np.isin(classes, [c for c, line in kinds if name in line])]
            if owner is not None:
                found = found[self.bulk(found, self.layout.outer)[:, 0] == owner]
            out[name] = [o for o in found.tolist() if not self.is_template(o)]
        return out

    def some(self, name, count):
        """Hoechstens count echte Instanzen, quer durch den Speicher verteilt. Fuer Stichproben: darf ein paar Sekunden alt sein."""
        objs, classes, _ = self.snapshot(2)
        found, out = objs[np.isin(classes, [int(c) for c in np.unique(classes) if c and name in self.line(int(c))])], []
        for o in found[np.argsort(np.arange(len(found)) * 7919 % max(len(found), 1), kind="stable")].tolist():
            if len(out) >= count:
                break
            if not self.is_template(o):
                out.append(o)
        return out

    def remember(self, known):
        """Fundorte, die jemand nebenbei erfahren hat. find_object prueft sie vor dem Benutzen."""
        self._where.update(known)

    def find_object(self, name):
        """Objekt mit genau diesem Namen (0 = nicht gefunden). Gibt es mehrere, zuerst eine Klasse, ein Struct oder eine Aufzaehlung."""
        known = self._where.get(name)
        if known and self.name(known) == name and self.alive(known):
            return known
        index = self.name_index(name)
        if index is None:
            return 0
        for age in (2, 0):  # erst in einer Suche von eben nachsehen, nur was dort fehlt, ist eine neue wert
            objs, _, names = self.snapshot(age)
            found = [o for o in objs[names == index].tolist() if self.name(o) == name]  # ohne angehaengte Nummer
            if found:
                break
        if found:
            self._where[name] = next((o for o in found if self.name(self.cls(o)) in TYPES), found[0]) if len(found) > 1 else found[0]
        return self._where[name] if found else 0
