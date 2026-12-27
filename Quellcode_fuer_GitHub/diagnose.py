"""Selbsttest beim Verbinden: Hat dieses Palworld noch alles, was die einzelnen Schalter brauchen?

Was das ist, steht in bedarf.json (erzeugt von bedarf.py). start() prueft es in einem eigenen Thread, dauert unter einer Sekunde und
liest nur. Danach steht in Check.bad, welcher Schalter warum nicht geht, und in diagnose.txt ein Bericht zum Weitergeben, ohne
Benutzername und Pfade.
"""
import ctypes
import getpass
import json
import pathlib
import platform
import re
import struct
import sys
import threading
import time
from ctypes import wintypes

import numpy as np

from lang import tr
from layout import BUILDS, HIDDEN, KNOWN, UPDATED, LayoutError
from ue_reader import TYPES

try:
    from paths import DATA  # dort darf der Trainer schreiben
except ImportError:
    DATA = pathlib.Path(__file__).parent
HERE = pathlib.Path(__file__).parent
NEEDS, REPORT, ERRORS = HERE / "bedarf.json", DATA / "diagnose.txt", DATA / "fehler.log"
WORDS = {"feld": "Feld", "funktion": "Funktion", "spalte": "Spalte", "klasse": "Klasse", "tabelle": "Tabelle", "aufzaehlung": "Aufzählung", "lage": "Lage",
         "versteckt": "Lage"}


class Reflection:
    """Was das laufende Spiel an Klassen, Feldern, Funktionen und Tabellen hat, nach Namen."""

    def __init__(self, ue):
        self.ue, self._own, self._functions, self._holders = ue, {}, {}, None
        objs, classes, names = ue.snapshot(2)
        plain = ue.plain_many()
        kinds = {int(c): ue.name(int(c)) for c in np.unique(classes) if c}
        pick = lambda wanted: np.isin(classes, [c for c, n in kinds.items() if wanted(n)])
        full = lambda raw: plain(raw) + (f"_{(raw >> 32) - 1}" if raw >> 32 else "")
        mine = pick(TYPES.__contains__)
        self.types = dict(zip(map(full, names[mine].tolist()), objs[mine].tolist()))
        mine = np.isin(classes, [c for c in kinds if "DataTable" in ue.line(c)])
        self.tables = {n: o for n, o in zip(map(full, names[mine].tolist()), objs[mine].tolist()) if not n.startswith("Default__")}

    # ---------- Nachschlagen
    def own(self, struct_obj):
        if struct_obj not in self._own:
            self._own[struct_obj] = {self.ue.fname(f + self.ue.layout.f_name): f for f in self.ue.fields(struct_obj)}
        return self._own[struct_obj]

    def field(self, struct_obj, name):
        """(Klasse, die es mitbringt, Property) oder (0, 0)"""
        for s in self.ue.supers(struct_obj):
            if name in self.own(s):
                return s, self.own(s)[name]
        return 0, 0

    def functions(self, cls):
        if cls not in self._functions:
            ue, out, f = self.ue, {}, self.ue.ptr(cls + self.ue.layout.children)
            while f:
                out[ue.name(f)] = f
                f = ue.ptr(f + ue.layout.next)
            self._functions[cls] = out
        return self._functions[cls]

    def function(self, cls, name):
        for s in self.ue.supers(cls):
            if name in self.functions(s):
                return s, self.functions(s)[name]
        return 0, 0

    def params(self, function):
        ue = self.ue
        return {ue.fname(p + ue.layout.f_name): self.shape(p) for p in ue.fields(function)}

    def shape(self, field):
        """[Art, Groesse, wovon]: aendert sich das, wuerde der Trainer etwas Falsches lesen oder schreiben."""
        ue, kind = self.ue, self.ue.kind(field)
        base = field + ue.layout.p_inner
        about = ""
        if kind in ("StructProperty", "ByteProperty", "EnumProperty"):
            inner = ue.ptr(base + 8 * (kind == "EnumProperty"))
            about = ue.name(inner) if inner else ""
        elif kind == "ArrayProperty":
            inner = ue.ptr(base)
            about = ue.kind(inner) if inner else ""
        return [kind, (ue.i32(field + ue.layout.p_size) or 0) * (ue.i32(field + ue.layout.p_dim) or 1), about]

    def start(self, kind):
        """Struct zum Loslaufen: eine Klasse oder mit row: die Zeilen einer Tabelle."""
        if kind.startswith("row:"):
            table = self.tables.get(kind[4:])
            return self.ue.ptr(self.ue.off(table, "RowStruct")) if table else 0
        return self.types.get(kind, 0)

    def follow(self, struct_obj, way):
        """(Klasse, die das erste Feld mitbringt, letzte Property) oder (0, 0)"""
        first = f = 0
        for name in way:
            home, f = self.field(struct_obj, name) if struct_obj else (0, 0)
            if not f:
                return 0, 0
            first, struct_obj = first or home, self.ue.inner(f) if self.ue.kind(f) == "StructProperty" else 0
        return first, f

    # ---------- Fuer bedarf.py
    def goal(self, kind, way):
        """(Klasse, auf die das Feld zeigt, Klasse der Eintraege einer Liste)"""
        ue = self.ue
        f = self.follow(self.start(kind), way)[1] if kind and not any(n.startswith("~") for n in way) else 0
        if not f:
            return None, None
        pointers = ("ObjectProperty", "ClassProperty", "WeakObjectProperty", "ObjectPtrProperty")
        if ue.kind(f) in pointers:
            return ue.name(ue.inner(f)), None
        if ue.kind(f) == "ArrayProperty" and ue.kind(ue.inner(f)) in pointers:
            return None, ue.name(ue.inner(ue.inner(f)))
        return None, None

    def holders(self, name, functions=False):
        """Alle Klassen, die ein Feld oder eine Funktion mit diesem Namen mitbringen."""
        if self._holders is None:
            self._holders = {}, {}
            for kind, obj in self.types.items():
                for n in self.own(obj):
                    self._holders[0].setdefault(n, []).append(kind)
                if self.ue.name(self.ue.cls(obj)).endswith("Class"):
                    for n in self.functions(obj):
                        self._holders[1].setdefault(n, []).append(kind)
        return self._holders[functions].get(name, [])

    def heirs(self, kind):
        base = self.types.get(kind)
        return {n for n, o in self.types.items() if base and base in self.ue.supers(o)}

    def few(self, homes):
        """Weiss niemand, welche Klasse gemeint ist, reichen acht als Stichprobe. Die von Palworld selbst zuerst."""
        return sorted(homes, key=lambda h: (not self.ue.name(h).startswith("Pal"), self.ue.name(h)))[:8]

    def describe(self, what, optional=False):
        """{Kennung: Angaben} eines Bedarfs, None = im heutigen Spiel nicht zu finden."""
        ue, art, name = self.ue, what[0], what[1]
        if art in ("lage", "versteckt"):
            return {f"{art}:{name}": {}}
        if name.startswith("~") and art in ("tabelle", "klasse", "aufzaehlung"):
            return None
        if art == "klasse":
            return {f"klasse:{name}": {}} if name in self.types else None
        if art == "tabelle":
            return {f"tabelle:{name}": {}} if name in self.tables else None
        if art == "aufzaehlung":
            return {f"aufzaehlung:{name}": {"werte": {v: k for k, v in ue.enum(self.types[name]).items()}}} if name in self.types else None
        if art == "spalte":
            row = self.start("row:" + name)
            if not row:
                return None
            wanted = [what[2]] if not what[2].startswith("~") else [n for n in ue.props(row) if re.fullmatch(what[2][1:], n)]
            found = {f"spalte:{name}.{c}": {"art": self.shape(self.field(row, c)[1])} for c in wanted if self.field(row, c)[1]}
            return found or None
        if art == "funktion":
            _, _, kind, used = what
            homes = []
            if kind in self.types:
                homes = [self.function(self.types[kind], name)[0]]
            if not any(homes):  # die Deklaration nennt oft nur die Basisklasse
                heirs = self.heirs(kind) if kind else None
                homes = [self.types[k] for k in self.holders(name, True) if heirs is None or k in heirs] or [self.types[k] for k in self.holders(name, True)]
            rows = {}
            for home in self.few(homes):
                params = self.params(self.functions(home)[name])
                if set(used) <= set(params):
                    rows[ue.name(home)] = {p: params[p] for p in used}
            return {f"funktion:{min(rows) if len(rows) == 1 else kind or '?'}.{name}({','.join(used)})": {"in": rows, "wahl": optional}} if rows else None
        kind, way = what[2], name.split(">")
        if any(n.startswith("~") for n in way):
            if len(way) > 1 or kind not in self.types:
                return None
            ways = [[n] for n in ue.props(self.types[kind]) if re.fullmatch(way[0][1:], n)]
        else:
            ways = [way]
        out = {}
        for way in ways:
            homes = [self.follow(self.start(kind), way)[0]] if kind else []
            if not any(homes):
                heirs = self.heirs(kind) if kind else None
                every = self.holders(way[0])
                homes = [self.types[k] for k in every if heirs is None or k in heirs] or [self.types[k] for k in every]
            rows = {ue.name(h): self.shape(self.follow(h, way)[1]) for h in self.few([h for h in homes if self.follow(h, way)[1]])}
            if rows:
                out[f"feld:{min(rows) if len(rows) == 1 else kind or '?'}.{'>'.join(way)}"] = {"in": rows, "wahl": optional}
        return out or None

    def version(self):
        return {"build": self.ue.build, **versions(self.ue)}

    # ---------- Pruefen
    def test(self, part, info):
        """(fehlt, Hinweis): fehlt = Grund, warum es nicht geht, sonst "". Was nur gerade nicht geladen ist, zaehlt nicht."""
        art, _, name = part.partition(":")
        ue = self.ue
        if art in ("lage", "versteckt"):
            try:
                getattr(ue.layout, name) if art == "lage" else ue.layout.hidden(name)
                return "", ""
            except LayoutError as e:
                return ("", str(e)) if "aktualisiert" not in str(e) else (f"Lage {name}", "")
        if art == "klasse":
            return ("", "") if name in self.types else ("", f"{name} ist nicht geladen") if name.endswith("_C") else (f"Klasse {name}", "")
        if art == "tabelle":
            return "", "" if name in self.tables else f"{name} ist nicht geladen"
        if art == "aufzaehlung":
            if name not in self.types:
                return f"Aufzählung {name}", ""
            now = {v: k for k, v in ue.enum(self.types[name]).items()}
            moved = [n for n, v in info["werte"].items() if now.get(n) != v and not n.endswith("MAX")]
            return "", f"{name}: andere Werte für {', '.join(moved[:5])}" if moved else ""
        if art == "spalte":
            table, _, column = name.partition(".")
            row = self.start("row:" + table)
            f = self.field(row, column)[1] if row else 0
            if not row or f and self.shape(f)[:2] == info["art"][:2]:
                return "", ""
            return f"Spalte {name}{' (andere Art)' if f else ''}", ""
        good, changed, gone, away = [], [], [], []
        plain = name.partition(".")[2]
        for home, old in info["in"].items():
            if home not in self.types:
                (away if home.endswith("_C") else gone).append(home)
                continue
            if art == "feld":
                f = self.follow(self.types[home], plain.split(">"))[1]
                (gone if not f else good if self.shape(f)[:2] == old[:2] else changed).append(home)
            else:
                f = self.function(self.types[home], plain.partition("(")[0])[1]
                now = self.params(f) if f else {}
                (gone if not f else good if all(p in now and now[p][:2] == v[:2] for p, v in old.items()) else changed).append(home)
        label = f"{WORDS[art]} {plain.partition('(')[0].replace('>', '.')}"
        if good or not gone and not changed or info.get("wahl"):
            return "", f"{label} fehlt in {', '.join(gone + changed)}" if gone + changed and len(info["in"]) < 4 else ""
        return label + (" (andere Art)" if changed else ""), ""


class Check:
    """Ergebnis: bad = {Schalter: Grund}, hints = {Schalter: Auffaelliges, das nichts abschaltet}"""

    def __init__(self):
        self.ready, self.bad, self.hints, self.took, self.error, self.report = threading.Event(), {}, {}, 0.0, "", ""

    def reason(self, key):
        """Meldung fuer die Oberflaeche, wenn der Schalter mit diesem Spiel nicht geht, sonst ein leerer Text."""
        missing = self.bad.get(key) or self.bad.get("")
        return f"{UPDATED} ({missing[0]}{f' und {len(missing) - 1} weitere' if len(missing) > 1 else ''})" if missing else ""

    def run(self, ue, needs=None):
        began = time.perf_counter()
        data = needs or json.loads(NEEDS.read_text(encoding="utf-8"))
        world, results, parts = Reflection(ue), {}, list(data["teile"])
        for part, info in data["teile"].items():
            try:
                results[part] = world.test(part, info)
            except Exception as e:  # ein Eintrag darf die anderen nicht aufhalten, gerade raeumt das Spiel vielleicht etwas weg
                results[part] = "", f"{part}: {type(e).__name__}"
        known = ue.build in (*BUILDS, data["stand"].get("build"))  # dieselbe Fassung: dann passt alles, abgeschaltet wird nichts
        for key, switch in data["schalter"].items():
            missing, hints = ([x for i in switch["braucht"] if (x := results[parts[i]][k])] for k in (0, 1))
            if missing and not known:
                self.bad[key] = missing
            if hints or missing and known:
                self.hints[key] = hints + (missing if known else [])
        self.took, self.data = time.perf_counter() - began, data
        return self


def start(ue, done=None, needs=None):
    """Prueft im Hintergrund und schreibt den Bericht. Liefert sofort ein Check, dessen ready spaeter gesetzt wird."""
    check = Check()

    def work():
        try:
            ue.layout.everything()  # damit spaeter kein Schalter darauf warten muss
            check.run(ue, needs)
        except Exception as e:
            check.error = f"{type(e).__name__}: {e}"  # der Selbsttest ist nur ein Helfer: ohne ihn laeuft alles wie sonst
        try:
            check.report = report(ue, check)
            REPORT.write_text(check.report, encoding="utf-8")
        except Exception as e:
            check.error = check.error or f"Bericht nicht gespeichert, {type(e).__name__}: {e}"
        check.ready.set()
        if done:
            done(check)
    threading.Thread(target=work, daemon=True, name="Selbsttest").start()
    return check


# ---------------------------------------------------------------- Bericht
def versions(ue):
    """Spielfassung, soweit sie jemand verraet: das Spiel selbst und die Programmdatei."""
    out = {"spiel": "unbekannt", "engine": "unbekannt", "bauart": {"win64": "Steam", "wingdk": "Xbox"}.get(ue.exe.lower().split("-")[1] if "-" in ue.exe else "", "andere")}
    try:
        for game in ue.some("PalGameInstance", 2):
            out["spiel"] = ue.string(ue.off(game, "DisplayVersion")) or out["spiel"]
    except Exception:
        pass
    try:
        kernel32, version = ctypes.WinDLL("kernel32"), ctypes.WinDLL("version")
        path, size = ctypes.create_unicode_buffer(1000), wintypes.DWORD(1000)
        kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(ue.pm.process_handle), 0, path, ctypes.byref(size))
        room = version.GetFileVersionInfoSizeW(path, None)
        raw = ctypes.create_string_buffer(room)
        data, length = ctypes.c_void_p(), wintypes.UINT()
        if room and version.GetFileVersionInfoW(path, 0, room, raw) and version.VerQueryValueW(raw, "\\", ctypes.byref(data), ctypes.byref(length)):
            high, low = struct.unpack("<2I", ctypes.string_at(data.value + 8, 8))
            out["engine"] = f"{high >> 16}.{high & 0xFFFF}.{low >> 16}"
    except Exception:
        pass
    return out


def anonymous(text):
    """Nimmt Pfade, Benutzer- und Rechnernamen sowie Steam-Nummern heraus."""
    text = re.sub(r"(?:[A-Za-z]:|\\\\[^\s\\/]+)[\\/](?:[^\\/:*?\"<>|\r\n]+[\\/])*", "…/", text)
    names = {pathlib.Path.home().name, platform.node()}
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    for name in sorted(filter(lambda n: len(n) > 2, names), key=len, reverse=True):
        text = re.sub(re.escape(name), "…", text, flags=re.I)
    return re.sub(r"\b7656\d{13}\b", "…", text)


def last_errors(count=8):
    """Die letzten Fehler, jeder nur mit Zeit, Schalter und Meldung."""
    try:
        blocks = re.split(r"\n(?=\d{4}-\d\d-\d\d )", ERRORS.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []
    out = []
    for block in blocks:
        lines = [line for line in block.strip().splitlines() if line.strip()]
        if lines:
            place = next((line.strip() for line in reversed(lines) if line.strip().startswith("File ")), "")
            out.append(f"{lines[0]} | {lines[-1] if len(lines) > 1 else ''} | {place}")
    return out[-count:]


def report(ue, check):
    """Text fuer den Bericht. ue, check = None: Der Trainer kam gar nicht erst ins Spiel."""
    data = getattr(check, "data", None) or {"stand": {}, "schalter": {}, "teile": {}}
    try:
        windows = f"{platform.release()} (Build {sys.getwindowsversion().build})"
    except Exception:
        windows = "unbekannt"
    if not ue or not check:
        return anonymous("\n".join(map(tr, ["Palworld-Trainer, nicht verbunden", time.strftime("%Y-%m-%d %H:%M"), f"Windows:   {windows}",
                                             f"Python:    {platform.python_version()}, numpy {np.__version__}", "", "Letzte Fehler:",
                                             *([f"  {e}" for e in last_errors()] or ["  keine"])]))) + "\n"
    names, now = {k: tr(v["name"]) for k, v in data["schalter"].items()}, versions(ue)
    lines = ["Palworld-Trainer, Selbsttest", time.strftime("%Y-%m-%d %H:%M"), "",
             f"Palworld:  {now['spiel']} ({now['bauart']}), Engine {now['engine']}, Kennung {ue.build}",
             f"Geprüft mit: {data['stand'].get('spiel', '?')}, Kennung {data['stand'].get('build', '?')}"
             + (" (dieselbe Fassung)" if ue.build in (*BUILDS, data["stand"].get("build")) else ""),
             f"Windows:   {windows}", f"Python:    {platform.python_version()}, numpy {np.__version__}",
             f"Dauer:     {check.took:.2f} s für {len(data['teile'])} Teile" + (f", abgebrochen: {check.error}" if check.error else ""), "",
             f"Geht nicht ({len(check.bad)}):" if check.bad else "Alle Schalter haben, was sie brauchen."]
    lines += [f"  {names.get(k) or k or tr('Grundlage')}: {', '.join(map(tr, v))}" for k, v in check.bad.items()]
    if check.hints:
        lines += ["", "Auffällig, schaltet aber nichts ab:"]
        lines += [f"  {names.get(k) or k}: {', '.join(map(tr, dict.fromkeys(v)))}" for k, v in check.hints.items()]
    lines += ["", "Lage im Speicher:"]
    for name in (*KNOWN, *HIDDEN):
        value, how = ue.layout.notes.get(name, (None, "nicht bestimmt"))
        lines.append(f"  {name:16}{value if value is None or name in ('process_event', 'tick', 'tick_component') else hex(value)}  {tr(how)}")
    lines += ["", "Letzte Fehler:"] + ([f"  {e}" for e in last_errors()] or ["  keine"])
    return anonymous("\n".join(map(tr, lines))) + "\n"
