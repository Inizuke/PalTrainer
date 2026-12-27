"""Ruft Spielfunktionen (UFunctions) auf dem Game-Thread auf.

Der PalGameViewportClient bekommt eine kopierte VTable, in der nur der
Tick-Eintrag auf eine kleine Routine zeigt. Sie prueft jeden Frame einen
Briefkasten, fuehrt den Auftrag per ProcessEvent aus, wiederholt eine gewuenschte
Laufeingabe (hold) und springt dann in den echten Tick. Der Spielcode selbst bleibt unveraendert; uninstall() setzt den
VTable-Zeiger zurueck.
"""
import struct
import threading
import time

import pymem

from layout import BUILDS, LOADING, UPDATED

VT_ENTRIES = 400          # so viele Eintraege werden mindestens kopiert. Welcher davon Tick und ProcessEvent ist, sagt layout.py
SIZE = 0x20000
OLD, MAGIC = (0x3152454E49415254, 0x3252454E49415254, 0x3352454E49415254), 0x3452454E49415254
OFF_ORIG_VT, OFF_MAIL, OFF_CODE, OFF_VT, OFF_DATA = 0x8, 0x40, 0x100, 0x400, 0x2000
CPF_OUT, CPF_RETURN = 0x100, 0x400
GUEST = 0x3354534554594D21  # zweiter Kanal der Testskripte
OURS = b"TRAINER"         # so beginnt jede unserer Speicherseiten, gleich welcher Fassung


class CallError(RuntimeError):
    pass


class Gone(CallError):
    """Das Objekt ist gerade aus dem Spiel verschwunden, etwa ein besiegter Pal."""


def genuine(ue, vtable):
    """Die VTable des Spiels unter unseren Kopien. Beim Testen haengt manchmal eine zweite ueber der des laufenden Trainers."""
    for _ in range(4):
        if ue.inside(vtable):
            return vtable
        block = vtable - OFF_VT - 8
        head = ue.read(block, OFF_ORIG_VT + 8) if vtable > 0x10000 else None
        if not head or not (head.startswith(OURS) or struct.unpack_from("<Q", head)[0] in (GUEST, ZeroAfterTick.MAGIC)):
            break
        vtable = struct.unpack_from("<Q", head, OFF_ORIG_VT)[0]
    raise CallError(f"{UPDATED} (VTable)")


def copy_table(ue, vtable):
    """Die VTable samt dem Eintrag davor, mindestens so lang wie die echte."""
    count = max(VT_ENTRIES, len(ue.layout.slots(genuine(ue, vtable))) + 1)
    table = ue.read(vtable - 8, 8 * (count + 1)) if 8 * (count + 1) <= OFF_DATA - OFF_VT else None
    if not table:
        raise CallError(f"{UPDATED} (VTable)")
    return table


class Invoker:
    def __init__(self, ue):
        self.ue = ue
        self.lock = threading.RLock()
        self._funcs = {}
        self._names = None
        self.block = 0
        self.install()

    # ---------- Einhaengen ----------
    def install(self):
        ue, found = self.ue, self.ue.find_all(("GameViewportClient", "PalGameInstance"))
        if not all(found.values()):
            raise CallError(LOADING)
        self.viewport, gi = found["GameViewportClient"][0], found["PalGameInstance"][0]
        slot_event, slot_tick = ue.layout.process_event, ue.layout.tick  # unklar = LayoutError, dann wird gar nichts geschrieben
        vt = ue.ptr(self.viewport)
        old = vt - OFF_VT - 8
        if ue.ptr(old) == MAGIC:  # Rest eines abgestuerzten Trainers weiterverwenden
            self.block, self.orig_vt = old, ue.ptr(old + OFF_ORIG_VT)
            self.check()
            return
        if ue.ptr(old) in OLD:  # ebenso, aber von einer frueheren Fassung: aushaengen und neu
            vt = ue.ptr(old + OFF_ORIG_VT)
            ue.pm.write_bytes(self.viewport, struct.pack("<Q", vt), 8)
        table, real = copy_table(ue, vt), genuine(ue, vt)
        tick = struct.unpack_from("<Q", table, 8 * (slot_tick + 1))[0]  # haengt schon jemand darin, laeuft dessen Routine danach
        event = struct.unpack_from("<Q", table, 8 * (slot_event + 1))[0]
        if event != ue.ptr(ue.ptr(gi) + 8 * slot_event) or not ue.runs(event) or not ue.runs(ue.ptr(real + 8 * slot_tick)) \
                or tick != (ue.ptr(real + 8 * slot_tick) if vt == real else vt - OFF_VT - 8 + OFF_CODE):
            raise CallError(f"{UPDATED} (VTable)")
        self.orig_vt = vt
        self.block = b = pymem.memory.allocate_memory(ue.pm.process_handle, SIZE)
        code = (
            b"\x53"                                          # push rbx
            b"\x48\x83\xEC\x40"                              # sub rsp, 40h
            b"\x48\x89\x4C\x24\x30"                          # mov [rsp+30h], rcx
            b"\xF3\x0F\x11\x4C\x24\x38"                      # movss [rsp+38h], xmm1
            b"\x48\xBB" + struct.pack("<Q", b + OFF_MAIL) +  # mov rbx, mailbox
            b"\xFF\x43\x60"                                  # inc dword [rbx+60h]  Bilder zaehlen
            b"\x83\x3B\x01"                                  # cmp dword [rbx], 1
            b"\x75\x1B"                                      # jne skip
            b"\x48\x8B\x4B\x08"                              # mov rcx, [rbx+8]   Objekt
            b"\x48\x8B\x53\x10"                              # mov rdx, [rbx+10h] UFunction
            b"\x4C\x8B\x43\x18"                              # mov r8,  [rbx+18h] Parameter
            b"\x48\x8B\x01"                                  # mov rax, [rcx]
            b"\xFF\x90" + struct.pack("<I", 8 * slot_event) +  # call [rax+PE]
            b"\xC7\x03\x02\x00\x00\x00"                      # mov dword [rbx], 2
            b"\x83\x3B\x03"                                  # skip: cmp dword [rbx], 3         ganzer Stapel?
            b"\x75\x33"                                      # jne walk
            b"\x48\x89\x74\x24\x28"                          # mov [rsp+28h], rsi
            b"\x48\x8B\x73\x58"                              # mov rsi, [rbx+58h] Liste, endet mit 0
            b"\x48\x8B\x0E"                                  # next: mov rcx, [rsi]
            b"\x48\x85\xC9"                                  # test rcx, rcx
            b"\x74\x17"                                      # jz end
            b"\x48\x8B\x56\x08"                              # mov rdx, [rsi+8]
            b"\x4C\x8B\x46\x10"                              # mov r8, [rsi+10h]
            b"\x48\x8B\x01"                                  # mov rax, [rcx]
            b"\xFF\x90" + struct.pack("<I", 8 * slot_event) +  # call [rax+PE]
            b"\x48\x83\xC6\x18"                              # add rsi, 18h
            b"\xEB\xE1"                                      # jmp next
            b"\xC7\x03\x02\x00\x00\x00"                      # end: mov dword [rbx], 2
            b"\x48\x8B\x74\x24\x28"                          # mov rsi, [rsp+28h]
            b"\x83\x7B\x20\x00"                              # walk: cmp dword [rbx+20h], 0   Bilder uebrig?
            b"\x7E\x23"                                      # jle done
            b"\xFF\x4B\x20"                                  # dec dword [rbx+20h]
            b"\x48\x8B\x43\x48"                              # mov rax, [rbx+48h] Figur
            b"\x48\x8B\x08"                                  # mov rcx, [rax]
            b"\x48\x3B\x4B\x50"                              # cmp rcx, [rbx+50h] gibt es sie noch?
            b"\x75\x13"                                      # jne done
            b"\x48\x8B\x43\x28"                              # mov rax, [rbx+28h] Ziel
            b"\x0F\x10\x43\x30"                              # movups xmm0, [rbx+30h]
            b"\x0F\x11\x00"                                  # movups [rax], xmm0
            b"\x48\x8B\x4B\x40"                              # mov rcx, [rbx+40h]
            b"\x48\x89\x48\x10"                              # mov [rax+10h], rcx
            b"\x48\x8B\x4C\x24\x30"                          # done: mov rcx, [rsp+30h]
            b"\xF3\x0F\x10\x4C\x24\x38"                      # movss xmm1, [rsp+38h]
            b"\x48\x83\xC4\x40"                              # add rsp, 40h
            b"\x5B"                                          # pop rbx
            b"\x48\xB8" + struct.pack("<Q", tick) +          # mov rax, Original-Tick
            b"\xFF\xE0"                                      # jmp rax
        )
        table = bytearray(table)
        struct.pack_into("<Q", table, 8 * (slot_tick + 1), b + OFF_CODE)
        pm = ue.pm
        pm.write_bytes(b + OFF_CODE, code, len(code))
        pm.write_bytes(b + OFF_VT, bytes(table), len(table))
        pm.write_bytes(b, struct.pack("<QQ", MAGIC, vt), 16)
        if ue.read(b + OFF_CODE, len(code)) != code:
            raise CallError("Code-Seite nicht lesbar")
        pm.write_bytes(self.viewport, struct.pack("<Q", b + OFF_VT + 8), 8)
        self.check()

    def check(self):
        """Eine Spielfassung, die wir noch nicht kennen: erst eine harmlose Rechnung im Spiel, bevor irgendetwas anderes aufgerufen wird."""
        if self.ue.build in BUILDS:
            return
        try:
            if self.static("KismetMathLibrary", "Add_IntInt", A=20, B=22) != 42:
                raise CallError(f"{UPDATED} (Funktionsaufrufe)")
        except Exception:
            self.uninstall()
            raise

    def uninstall(self):
        with self.lock:
            if self.block and self.ue.alive(self.viewport):
                self.ue.pm.write_bytes(self.viewport, struct.pack("<Q", self.orig_vt), 8)
            self.block = 0  # Speicher bleibt absichtlich reserviert: ein Frame koennte noch darin laufen

    def frame(self):
        """Nummer des Bildes. Sie steigt, sobald das Spiel alles bewegt hat: ab dann passen Uhr, Orte und Zonen zusammen."""
        return self.ue.u32(self.block + OFF_MAIL + 0x60) if self.block else None

    def hold(self, actor, address, vector, frames):
        """Schreibt den Vektor in den naechsten Bildern jedes Mal neu, zum Beispiel eine Laufeingabe. 0 Bilder = aufhoeren."""
        if not self.block:
            return
        ue, box = self.ue, self.block + OFF_MAIL
        if frames:
            ue.write(box + 0x28, struct.pack("<Q3d2Q", address, *vector, actor, ue.ptr(actor)))
        ue.write(box + 0x20, struct.pack("<i", frames))

    # ---------- FNames ----------
    def names(self):
        """{kleingeschriebener Name: Index} des kompletten Namenspools."""
        if self._names is None:
            ue, out = self.ue, {}
            last, cursor = ue.u32(ue.gnames + 8), ue.u32(ue.gnames + 12)
            for b in range(last + 1):
                size = cursor if b == last else 0x20000
                raw = ue.read(ue.ptr(ue.gnames + 0x10 + b * 8), size) or b""
                p = 0
                while p + 2 <= len(raw):
                    h = raw[p] | raw[p + 1] << 8
                    n = h >> 6
                    if not n:
                        break
                    if h & 1:
                        p += 2 + 2 * n
                    else:
                        out.setdefault(raw[p + 2:p + 2 + n].decode("latin1").lower(), b << 16 | p >> 1)
                        p += 2 + n
                    p += p & 1
            self._names = out
        return self._names

    def fname(self, text):
        """FName als 8 Bytes. 'Foo_3' wird wie in der Engine als (Foo, 4) gespeichert."""
        low = text.lower()
        if low in ("", "none"):
            return bytes(8)
        for _ in range(2):
            names = self.names()
            if low in names:
                return struct.pack("<II", names[low], 0)
            head, _, tail = low.rpartition("_")
            if tail.isdigit() and (tail == "0" or tail[0] != "0") and head in names:
                return struct.pack("<II", names[head], int(tail) + 1)
            self._names = None  # Pool ist evtl. gewachsen
        raise CallError(f"FName '{text}' existiert im Spiel nicht")

    # ---------- Aufruf ----------
    def function(self, obj, name):
        ue, cls, lay = self.ue, self.ue.cls(obj), self.ue.layout
        if (cls, name) not in self._funcs:
            for s in ue.supers(cls):
                f = ue.member(s, name)
                if f:
                    params = []
                    for p in ue.fields(f):
                        flags = ue.i64(p + lay.p_flags)
                        if flags & 0x80:  # CPF_Parm
                            params.append((ue.fname(p + lay.f_name), ue.kind(p)[:-8], ue.i32(p + lay.p_offset),
                                           ue.i32(p + lay.p_size) * ue.i32(p + lay.p_dim), flags))
                    self._funcs[cls, name] = f, params, ue.i32(f + lay.size)
                    return self._funcs[cls, name]
            raise CallError(f"Funktion {name} nicht gefunden")
        return self._funcs[cls, name]

    def _encode(self, kind, size, value, extra):
        if isinstance(value, (bytes, bytearray)) and kind != "Array":
            return bytes(value)
        if kind == "Name":
            return self.fname(value)
        if kind == "Float":
            return struct.pack("<f", value)
        if kind == "Double":
            return struct.pack("<d", value)
        if kind == "Array":  # Liste gleich grosser Byte-Elemente, liegt in unserer Seite
            data = b"".join(value)
            addr = extra(data) if data else 0
            return struct.pack("<Qii", addr, len(value), len(value))
        return int(value).to_bytes(size, "little", signed=int(value) < 0)

    def _decode(self, kind, size, raw):
        if kind == "Float":
            return struct.unpack("<f", raw)[0]
        if kind == "Double":
            return struct.unpack("<d", raw)[0]
        if kind in ("Struct", "Array", "Map", "Name", "Str", "Text"):
            return raw
        if kind == "Bool":
            return bool(raw[0])
        return int.from_bytes(raw, "little", signed=kind in ("Int", "Int64"))

    def call(self, obj, name, timeout=3.0, _static=False, **args):
        """Fuehrt obj.name(**args) aus. Liefert Rueckgabewert oder {Out-Parameter}."""
        ue = self.ue
        with self.lock:
            if not self.block:
                raise CallError("Invoker nicht installiert")
            if not ue.alive(obj):
                raise Gone("Objekt existiert nicht mehr")
            if not _static and ue.is_template(obj):
                raise CallError(f"{name}: Objekt ist nur eine Vorlage")
            func, params, size = self.function(obj, name)
            unknown = set(args) - {p[0] for p in params}
            if unknown:
                raise CallError(f"{name}: unbekannte Parameter {unknown}")
            frame = bytearray(size)
            base = self.block + OFF_DATA
            self._heap = base + ((size + 0x1F) & ~0xF)

            def extra(data):
                addr = self._heap
                if addr + len(data) > self.block + SIZE:
                    raise CallError("Parameter zu gross")
                ue.pm.write_bytes(addr, data, len(data))
                self._heap += (len(data) + 0x1F) & ~0xF
                return addr

            for pname, kind, off, psize, _ in params:
                if pname in args:
                    if kind in ("Object", "Class") and args[pname] and not ue.alive(args[pname]):
                        raise Gone(f"{name}.{pname}: Objekt existiert nicht mehr")
                    raw = self._encode(kind, psize, args[pname], extra)
                    if len(raw) != psize:
                        raise CallError(f"{name}.{pname}: {len(raw)} statt {psize} Bytes")
                    frame[off:off + psize] = raw
            if size:
                ue.pm.write_bytes(base, bytes(frame), size)
            mail = self.block + OFF_MAIL
            if ue.u32(mail) in (1, 3):
                raise CallError("Vorheriger Aufruf haengt noch")
            ue.pm.write_bytes(mail + 8, struct.pack("<QQQ", obj, func, base), 24)
            self.post(1, name, timeout)
            out = ue.read(base, size) if size else b""
            result = {}
            for pname, kind, off, psize, flags in params:
                if flags & (CPF_OUT | CPF_RETURN):
                    result[pname] = self._decode(kind, psize, out[off:off + psize])
            return result["ReturnValue"] if set(result) == {"ReturnValue"} else result

    def post(self, state, name, timeout=3.0):
        """Auftrag freigeben (1 = einzeln, 3 = Stapel) und auf das naechste Bild warten."""
        ue, mail = self.ue, self.block + OFF_MAIL
        ue.pm.write_bytes(mail, struct.pack("<I", state), 4)
        end = time.monotonic() + timeout
        while ue.u32(mail) != 2:
            if time.monotonic() > end:
                ue.pm.write_bytes(mail, struct.pack("<I", 0), 4)
                raise CallError(f"{name}: keine Antwort vom Spiel")
            time.sleep(0.002)

    def batch(self, class_name, name, frames):
        """Viele Aufrufe derselben Library-Funktion in einem einzigen Bild. frames: fertige Parameterbloecke, liefert sie gefuellt zurueck."""
        if not frames:
            return []
        ue = self.ue
        with self.lock:
            obj = self.library(class_name)
            func, _, size = self.function(obj, name)
            base, room = self.block + OFF_DATA, (size + 0xF) & ~0xF
            table = b"".join(struct.pack("<QQQ", obj, func, base + i * room) for i in range(len(frames))) + bytes(8)
            if room * len(frames) + len(table) > SIZE - OFF_DATA:
                raise CallError("Stapel zu gross")
            if ue.u32(self.block + OFF_MAIL) in (1, 3):
                raise CallError("Vorheriger Aufruf haengt noch")
            ue.write(base, b"".join(f.ljust(room, b"\0") for f in frames) + table)
            ue.write(self.block + OFF_MAIL + 0x58, struct.pack("<Q", base + room * len(frames)))
            self.post(3, name)
            raw = ue.read(base, room * len(frames))
            return [raw[i * room:i * room + size] for i in range(len(frames))]

    def chain(self, *calls):
        """Mehrere (Objekt, Funktion, Werte) nacheinander in einem einzigen Bild, zum Beispiel eine ganze Zeichnung. Ohne Rueckgabe."""
        ue = self.ue
        with self.lock:
            if not self.block:
                raise CallError("Invoker nicht installiert")
            blocks, table, at = b"", b"", self.block + OFF_DATA
            for obj, name, args in calls:
                func, params, size = self.function(obj, name)
                unknown = set(args) - {p[0] for p in params}
                if unknown:
                    raise CallError(f"{name}: unbekannte Parameter {unknown}")
                frame = bytearray((size + 0xF) & ~0xF)
                for pname, kind, off, psize, _ in params:
                    if pname in args:
                        if kind in ("Object", "Class") and not ue.alive(args[pname]):
                            raise Gone(f"{name}.{pname}: Objekt existiert nicht mehr")
                        frame[off:off + psize] = self._encode(kind, psize, args[pname], None)
                table += struct.pack("<QQQ", obj, func, at + len(blocks))
                blocks += frame
            if len(blocks) + len(table) + 8 > SIZE - OFF_DATA:
                raise CallError("Stapel zu gross")
            if ue.u32(self.block + OFF_MAIL) in (1, 3):
                raise CallError("Vorheriger Aufruf haengt noch")
            if not all(ue.alive(obj) for obj, _, _ in calls):
                raise Gone("Objekt existiert nicht mehr")
            ue.write(at, blocks + table + bytes(8))
            ue.write(self.block + OFF_MAIL + 0x58, struct.pack("<Q", at + len(blocks)))
            self.post(3, calls[0][1])

    def library(self, class_name):
        key = "Default__" + class_name
        if not hasattr(self, "_cdo"):
            self._cdo = {}
        if not self.ue.alive(self._cdo.get(key, 0)):
            self._cdo[key] = self.ue.find_object(key)
        return self._cdo[key]

    def static(self, class_name, name, **args):
        """Statische Funktion einer Blueprint-Library (ueber das Default-Objekt)."""
        return self.call(self.library(class_name), name, _static=True, **args)


class ZeroAfterTick:
    """Laesst den Tick eines einzelnen Objekts laufen und setzt danach Floats auf 0.

    Gleiche Technik wie oben: kopierte VTable, nur der Tick-Slot ist ersetzt.
    """
    MAGIC = 0x4F52455A4B434954

    def __init__(self, ue, obj, offsets):
        self.remove(ue, obj)
        vt = ue.ptr(obj)
        base_vt = ue.ptr(ue.find_object("Default__ActorComponent"))
        slot = 8 * ue.layout.tick_component
        tick = ue.ptr(vt + slot)
        if ue.ptr(base_vt + slot) == tick or ue.ptr(base_vt + slot + 8) != ue.ptr(vt + slot + 8) or not ue.inside(vt) or not ue.runs(tick):
            raise CallError(f"{UPDATED} (Takt der Komponenten)")
        table = bytearray(copy_table(ue, vt))
        block = pymem.memory.allocate_memory(ue.pm.process_handle, 0x2000)
        code = (
            b"\x53"                                     # push rbx
            b"\x48\x83\xEC\x20"                         # sub rsp, 20h
            b"\x48\x89\xCB"                             # mov rbx, rcx
            b"\x48\xB8" + struct.pack("<Q", tick) +     # mov rax, Original-Tick
            b"\xFF\xD0"                                 # call rax
            b"\x31\xC0" +                               # xor eax, eax
            b"".join(b"\x89\x83" + struct.pack("<I", o) for o in offsets) +  # mov [rbx+o], eax
            b"\x48\x83\xC4\x20"                         # add rsp, 20h
            b"\x5B\xC3"                                 # pop rbx; ret
        )
        struct.pack_into("<Q", table, slot + 8, block + OFF_CODE)
        ue.write(block + OFF_CODE, code)
        ue.write(block + OFF_VT, table)
        ue.write(block, struct.pack("<QQ", self.MAGIC, vt))
        if ue.read(block + OFF_CODE, len(code)) != code:
            raise CallError("Code-Seite nicht lesbar")
        ue.write(obj, struct.pack("<Q", block + OFF_VT + 8))

    @classmethod
    def remove(cls, ue, obj):
        """Haengt den Tick aus, auch wenn ihn ein abgestuerzter Trainer hinterlassen hat."""
        block = ue.ptr(obj) - OFF_VT - 8 if ue.alive(obj) else 0
        if block and ue.ptr(block) == cls.MAGIC:
            ue.write(obj, struct.pack("<Q", ue.ptr(block + OFF_ORIG_VT)))


def measure(ue, obj, seconds=1.0):
    """Notbehelf nach einem Update, wenn layout.py den Bildtakt nicht mehr findet. Nur von Hand zu benutzen, der Trainer ruft das nie auf.

    Jeder Eintrag der VTable laeuft kurz ueber einen Zaehler, der kein Register und kein Flag veraendert und in die echte Funktion springt.
    Liefert [(Platz, Aufrufe je Sekunde, Dauer aller Bilder zusammen / vergangene Zeit, Thread)]. Der Bildtakt kommt einmal je Bild, immer
    im selben Thread, und das Verhaeltnis ist 1. SetDropDetail sieht genauso aus und steht weiter hinten.
    """
    vt = ue.ptr(obj)
    real = ue.layout.slots(genuine(ue, vt))
    table = bytearray(copy_table(ue, vt))
    count, step, notes = len(real), 64, 0x4000
    block = pymem.memory.allocate_memory(ue.pm.process_handle, notes + 16 * count + step * count)
    code = b""
    for i in range(count):
        note, goal = block + notes + 16 * i, struct.unpack_from("<Q", table, 8 * (i + 1))[0]
        code += (
            b"\x9C\x50\x51"                                    # pushfq; push rax; push rcx
            b"\x48\xB8" + struct.pack("<Q", note) +            # mov rax, Notizzettel
            b"\xF0\xFF\x00"                                    # lock inc dword [rax]
            b"\xF3\x0F\x11\x48\x04"                            # movss [rax+4], xmm1
            b"\x65\x8B\x0C\x25\x48\x00\x00\x00"                # mov ecx, gs:[48h]   Thread
            b"\x89\x48\x08"                                    # mov [rax+8], ecx
            b"\x59\x58\x9D"                                    # pop rcx; pop rax; popfq
            b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", goal)).ljust(step, b"\xCC")  # jmp zur echten Funktion
        struct.pack_into("<Q", table, 8 * (i + 1), block + notes + 16 * count + step * i)
    ue.write(block + notes + 16 * count, code)
    ue.write(block + OFF_VT, table)
    ue.write(block, struct.pack("<QQ", GUEST, vt))
    if ue.read(block + notes + 16 * count, len(code)) != code:
        raise CallError("Code-Seite nicht lesbar")
    look = lambda: [struct.unpack_from("<IfI", raw, 16 * i) for i in range(count)] if (raw := ue.read(block + notes, 16 * count)) else []
    total, last, begin = [0.0] * count, [(0, 0.0, 0)] * count, time.perf_counter()
    ue.write(obj, struct.pack("<Q", block + OFF_VT + 8))
    try:
        while time.perf_counter() - begin < seconds:
            time.sleep(0.004)
            now = look()
            for i, (a, b) in enumerate(zip(last, now)):
                total[i] += (b[0] - a[0] & 0xFFFFFFFF) * b[1] if 0 < b[1] < 1 else 0
            last = now or last
    finally:
        if ue.ptr(obj) == block + OFF_VT + 8:
            ue.write(obj, struct.pack("<Q", vt))  # die Speicherseite bleibt liegen: ein Bild koennte noch darin laufen
    took = time.perf_counter() - begin
    return [(i, n / took, total[i] / took, thread) for i, (n, _, thread) in enumerate(last) if n]
