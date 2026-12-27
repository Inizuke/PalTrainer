"""Palworld-Trainer (Einzelspieler): Overlay, mit F12 ein- und ausblenden."""
import ctypes
import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from ctypes import wintypes
from tkinter import ttk

import pymem

import diagnose
import lang
from build import Architect
from buffs import buffs
from game import Game, TrainerError
from invoker import Gone
from lang import tr
from pages import FEATURES, Pages
from paths import DATA, VERSION, load, own, save
from widgets import (ACCENT, BAD, BG, BIG, BOLD, CARD, FONT, ICONS, INK, LINE, MUTED, SIDE, SMALL, TEXT, TINY, TITLE, Button, Hinted, Look, Segments, Slider, Switch,
                     button, card, icon, label, paw, relabel, wrapped)
from windows import find_game, key_down, owner

VK_LBUTTON, VK_ESCAPE, VK_F12 = 0x01, 0x1B, 0x7B
SETTINGS_FILE = own("einstellungen.json")
# Dinge fuer den Moment: Sie sind beim naechsten Start nicht von selbst wieder an
MOMENTARY = {"freecam", "fly", "tempo", "visitor", "arena", "race", "waves", "hunt", "whirl", "piper", "fireworks"}
ERROR_FILE = DATA / "fehler.log"
MOUSE = {0x01: "Maus 1 (links)", 0x02: "Maus 2 (rechts)", 0x04: "Maus 3 (Mausrad)", 0x05: "Maus 4 (Seite)", 0x06: "Maus 5 (Seite)"}
EXTENDED = {*range(0x21, 0x2F), 0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5}  # Pfeile, Entf, Windows, rechtes Strg/Alt ...
KEYS = [k for k in range(1, 0xFF) if k not in (0x03, 0x10, 0x11, 0x12)]     # Umschalt/Strg/Alt gibt es noch einmal als links/rechts
user32, kernel32 = ctypes.windll.user32, ctypes.WinDLL("kernel32", use_last_error=True)
FAST = {"fast": (("dodge",), 0.002), "aim": (("aim",), 0.002), "cam": (("freecam",), 0), "fish": (("fish",), 0.02),  # eigene Threads: Funktionen, Pause
        "power": (("fly", "grab", "force", "whirl"), 0.008), "blade": (("blade",), 0.004)}
HOTKEYS = "cam_key", "fly_key"  # schalten auch bei ausgeblendetem Trainer


# ---------------------------------------------------------------- Arbeits-Thread
class Trainer(threading.Thread):
    """Haelt die eingeschalteten Funktionen aktiv und fuehrt Auftraege der Oberflaeche aus."""

    def __init__(self):
        super().__init__(daemon=True)
        self.features = {c.key: c() for c in FEATURES}
        self.wanted, self.running, self.failed, self.due = set(), set(), {}, {}  # failed: {Funktion: letzte Meldung}
        self.lost = {}   # {Funktion: wie oft nacheinander ihr Ziel mitten im Aufruf verschwand}
        self.jobs, self.results = queue.Queue(), queue.Queue()
        self.stuck = {}  # {Funktion: vergebliche Versuche, sie auszuschalten}
        self.status, self.stats, self.pid = "Suche Palworld …", None, 0
        self.game = self.player = None
        self.check = None     # Selbsttest, welche Schalter zu diesem Palworld passen
        self.fresh = True
        self.paused = False   # jemand ist zu Besuch in der Welt
        self.stopping = threading.Event()

    def run(self):
        helpers = [threading.Thread(target=self.run_slow, daemon=True)]
        helpers += [threading.Thread(target=self.run_fast, args=(kind,), daemon=True) for kind in FAST]
        for h in helpers:
            h.start()
        next_check = 0
        while not self.stopping.is_set():
            try:
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + 0.3
                    self.connect()
                self.work()
            except Exception as e:  # Spiel laedt, wurde beendet oder Objekt ist gerade verschwunden
                self.status = str(e) or type(e).__name__
                self.stats = None
                if self.game and not self.game_alive():
                    self.game = self.player = None
                    self.running.clear()
                    self.pid = 0
                time.sleep(0.3)
            time.sleep(0.01)
        end = time.monotonic() + 8
        for h in helpers:
            h.join(max(0, end - time.monotonic()))
        self.shutdown()
        for h in helpers:
            h.join(2)  # wer dann noch arbeitet, scheitert am naechsten Aufruf und raeumt selbst auf

    def run_slow(self):
        """Auftraege der Oberflaeche und Funktionen, die alle Objekte durchsuchen."""
        while not self.stopping.is_set():
            g, p = self.game, self.player
            try:
                if g and p and not self.fresh:
                    self.update_all(g, p, "slow")
                self.run_jobs(g, p)
            except Exception:
                time.sleep(0.3)  # Welt wechselt gerade
            time.sleep(0.03)

    def game_alive(self):
        code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(wintypes.HANDLE(self.game.ue.pm.process_handle), ctypes.byref(code))) \
            and code.value == 259  # STILL_ACTIVE

    def connect(self):
        if self.game and not self.game_alive():
            raise RuntimeError("Palworld wurde beendet")
        if not self.game:
            try:
                self.game = Game()
            except pymem.exception.ProcessNotFound:
                raise RuntimeError("Palworld läuft nicht")
            self.pid = self.game.ue.pm.process_id
            self.fresh = True
        if not self.player or not self.game.same_player(self.player):
            self.player, self.stats = None, None
            self.running -= self.wanted  # neue Figur: alles neu anwenden. Was noch auszuschalten ist, bleibt stehen
            self.stuck.clear()
            player = self.game.find_player()
            if not player:
                self.status = "Warte auf eine geladene Welt …"
                return
            self.paused = self.game.company(player)  # vor der Zuweisung, sonst legen die anderen Threads schon los
            self.player = player
        self.paused = self.game.company(self.player)
        if self.paused:
            self.stats, self.status = None, "Pause, denn du bist nicht allein in der Welt"
            return
        if self.fresh:  # Reste eines hart beendeten Trainers zuruecksetzen, erst danach duerfen die anderen Threads loslegen
            self.check = diagnose.start(self.game.ue)
            if self.game.ue.build not in diagnose.BUILDS:
                self.check.ready.wait(15)  # unbekannte Fassung: erst nachsehen, was noch passt, dann erst etwas schreiben
            for f in self.features.values():
                if self.check.reason(f.key):
                    continue
                try:
                    f.off(self.game, self.player)
                except Exception:  # eine Funktion darf die anderen nicht aufhalten
                    log_error(f"{f.label} zuruecksetzen")
            self.fresh = False
        self.stats = self.game.stats(self.player)
        self.status = "Verbunden"

    def work(self):
        g, p = self.game, self.player
        if not (g and p):
            return
        self.update_all(g, p, "main")

    def run_fast(self, kind):
        """Auto-Ausweichen, Aimbot, freie Kamera, Kraefte: duerfen auf nichts anderes warten, auch nicht aufeinander."""
        while not self.stopping.is_set():
            g, p = self.game, self.player
            try:
                if g and p and not self.fresh:
                    self.update_all(g, p, kind)
            except Exception:
                time.sleep(0.3)  # Welt wechselt gerade
            time.sleep(FAST[kind][1] if self.running.intersection(FAST[kind][0]) else 0.05)

    def update_all(self, g, p, thread):
        for key, f in self.features.items():
            if f.thread != thread or self.stopping.is_set():
                continue
            try:
                if self.update(key, f, g, p):
                    self.failed.pop(key, None)
                    self.lost.pop(key, None)
            except Exception as e:
                if not g.same_player(p):
                    raise  # Welt wechselt gerade, connect() raeumt auf
                self.due[key] = time.monotonic() + 1
                if isinstance(e, Gone):
                    self.lost[key] = self.lost.get(key, 0) + 1
                    if self.lost[key] < 5:   # ein Pal wurde gerade besiegt oder eingefangen, beim naechsten Mal klappt es
                        continue
                if self.failed.get(key) != str(e):  # nur einmal melden, die anderen Funktionen laufen weiter
                    self.failed[key] = str(e)
                    self.results.put((None, None, f"{f.label}: {e}"))
                    if not isinstance(e, TrainerError):  # die sind nur Hinweise fuer den Spieler
                        log_error(f.label)

    def run_jobs(self, g, p):
        while not self.jobs.empty() and not self.stopping.is_set():
            job, done = self.jobs.get()
            try:
                if not (g and p):
                    raise TrainerError("Keine Welt geladen")
                if self.paused:
                    raise TrainerError("Der Trainer geht nur, wenn du allein in der Welt bist")
                self.results.put((done, job(g, p), None))
            except Exception as e:
                self.results.put((done, None, str(e) or type(e).__name__))

    def update(self, key, f, g, p):
        """True, wenn die Funktion gerade etwas getan hat und dabei alles gut ging."""
        if key in self.wanted and not self.paused:
            if self.check and (why := self.check.reason(key)):
                raise TrainerError(why)
            if time.monotonic() < self.due.get(key, 0) and (key in self.running or key in self.failed):
                return False
            if key not in self.running or key in self.stuck:
                f.on(g, p)
                self.running.add(key)
                self.stuck.pop(key, None)
            f.tick(g, p)
            self.due[key] = time.monotonic() + f.interval
        elif key in self.running:
            tries = self.stuck.get(key, 0)
            if tries >= 10 or tries and time.monotonic() < self.due.get(key, 0):
                return False  # nach zehn Versuchen erst wieder beim Beenden oder mit einer neuen Figur
            self.stuck[key] = tries + 1
            f.off(g, p)
            self.running.discard(key)
            self.stuck.pop(key, None)
        return True

    def shutdown(self):
        """Alles zuruecksetzen und aus dem Spiel aushaengen."""
        if not self.game or not self.game_alive():
            return
        try:
            if self.player and self.game.same_player(self.player):
                try:
                    self.game.tidy(self.player)  # selbst erzeugte wilde Pals nicht in der Welt lassen
                except Exception:
                    pass
                for key in list(self.running):
                    try:
                        self.features[key].off(self.game, self.player)
                    except Exception:
                        pass
        finally:
            self.game.inv.uninstall()


# ---------------------------------------------------------------- Tasten und Einstellungen
def key_name(key):
    if key in MOUSE:
        return MOUSE[key]
    text = ctypes.create_unicode_buffer(40)
    scan = user32.MapVirtualKeyW(key, 0)
    user32.GetKeyNameTextW(scan << 16 | (key in EXTENDED) << 24, text, 40)
    return text.value.capitalize() if scan and text.value else f"Taste {key}"


def log_error(what):
    """Details fuer die Fehlersuche, die Oberflaeche zeigt nur die Kurzfassung."""
    try:
        if ERROR_FILE.exists() and ERROR_FILE.stat().st_size > 200_000:
            ERROR_FILE.unlink()
        with ERROR_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what}\n{traceback.format_exc()}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- Overlay
class App(Pages):
    WIDTH, HEIGHT = 980, 720
    TIP = "F12 blendet den Trainer aus und wieder ein"
    log_error, owner = staticmethod(log_error), staticmethod(owner)

    def __init__(self, enabled=()):
        self.trainer = Trainer()
        self.architect = Architect(self.trainer.stopping)
        front = user32.GetForegroundWindow()
        self.root = root = tk.Tk()
        root.withdraw()
        root.title("Palworld-Trainer")   # daran erkennt ihn auch xray.py, deshalb in jeder Sprache gleich
        root.overrideredirect(True)
        root.configure(bg=LINE)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.look = Look(root)
        self.switch_of, self.pick_of, self.steps_of, self.slider_of, self.title_of, self.hint_of, self.entries = {}, {}, {}, {}, {}, {}, []
        self.marked, self.broken = None, {}   # Selbsttest, dessen Ergebnis die Seiten zeigen, und {Schalter: sein normaler Hinweis}
        self.settings, self.asking, self.keys, self.pressed = load(SETTINGS_FILE, {}), None, {}, dict.fromkeys(HOTKEYS, False)
        lang.use(self.settings.get("sprache"))
        self.visible, self.f12_down, self.placed, self.loaded, self.ticks = False, False, False, False, 0
        self.game, self.spot, self.shown, self.on_top = 0, None, False, None  # Spielfenster und seine Lage, Zustand des Overlays
        self.calm, self.active, self.fly_step = None, None, None
        frame = tk.Frame(root, bg=BG)
        frame.pack(fill="both", expand=True, padx=1, pady=1)
        self.build_header(frame)
        self.build_pages(frame)
        self.build_finder(frame)
        for key in enabled:  # beim Start vorgewaehlt: trainer.py god hunger camera=×2 ...
            self.turn_on(key)
        self.keeping = not self.chosen()  # wer Schalter beim Start angibt, bekommt nur diese, seine gemerkte Auswahl bleibt unberuehrt
        self.say(self.TIP, calm=True)
        if self.keeping and self.settings.get("autostart", True):
            self.restore()
        self.trainer.start()
        if "verdeckt" not in enabled:
            self.show(False)
        else:  # Windows macht ein neues Fenster zum vorderen, auch wenn man es gar nicht sieht
            for wait in (1, 100, 500, 1500):
                root.after(wait, lambda: self.give_back(front))
        root.after(30, self.poll)
        root.after(300, self.refresh)

    # ---------- Rahmen ----------
    def build_header(self, parent):
        head = tk.Frame(parent, bg=SIDE)
        head.pack(fill="x")
        inner = tk.Frame(head, bg=SIDE)
        inner.pack(fill="x", padx=16, pady=11)
        logo = tk.Label(inner, image=self.look.keep("logo", paw(round(32 * self.look.scale), INK, SIDE, ACCENT)), bg=SIDE)
        logo.pack(side="left")
        title = label(inner, "Palworld-Trainer", TITLE)
        title.pack(side="left", padx=(12, 14))
        self.dot = label(inner, "●", SMALL, MUTED)
        self.dot.pack(side="left")
        self.state = label(inner, "", SMALL, MUTED)
        self.state.pack(side="left", padx=(5, 0))
        close = icon(inner, "off", 14, MUTED)
        close.config(cursor="hand2", padx=6)
        close.pack(side="right", padx=(12, 0))
        close.bind("<Button-1>", lambda e: self.quit())
        close.bind("<Enter>", lambda e: (close.config(fg=BAD), self.say("Trainer beenden und alles ausschalten", calm=True)))
        close.bind("<Leave>", lambda e: (close.config(fg=MUTED), self.say(self.TIP, calm=True)))
        self.find = Hinted(inner, "Funktion suchen …", 24)
        self.find.pack(side="right")
        icon(inner, "search", 12, MUTED).pack(side="right", padx=(0, 8))
        for w in (head, inner, title, logo, self.state):  # Fenster an der Kopfzeile verschieben
            w.bind("<Button-1>", lambda e: setattr(self, "grab", (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())))
            w.bind("<B1-Motion>", lambda e: self.root.geometry(f"+{e.x_root - self.grab[0]}+{e.y_root - self.grab[1]}"))

    def build_pages(self, parent):
        """Links die Bereiche, oben im Inhalt die Seiten des Bereichs."""
        side = tk.Frame(parent, bg=SIDE)
        side.pack(side="left", fill="y")
        right = tk.Frame(parent, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=20)
        foot = tk.Frame(right, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(6, 12))
        self.sign = icon(foot, "ok", 10, MUTED)
        self.sign.pack(side="left", anchor="n", pady=2)
        self.message = wrapped(foot, "")
        self.message.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.strip = tk.Frame(right, bg=BG)
        self.strip.pack(fill="x", pady=(12, 6))
        body = tk.Frame(right, bg=BG)
        body.pack(fill="both", expand=True)
        self.areas, self.tabs, self.last = {}, {}, {}
        for area, sign, tint, pages in self.contents():
            self.build_area(side, area, sign, tint)
            self.areas[area]["pages"] = [name for name, _ in pages]
            for name, build in pages:
                page = tk.Frame(body, bg=BG)
                self.tabs[name] = {"page": page, "area": area}
                self.entries.append((name, "", name, None))
                self.building = name
                build(page)
        self.all_off = label(side, "Alles aus", SMALL, MUTED, cursor="hand2")
        self.all_off.pack(side="bottom", pady=(0, 14))
        self.all_off.bind("<Button-1>", lambda e: self.turn_all_off())
        self.count = label(side, "", SMALL, ACCENT)
        self.count.pack(side="bottom", pady=(0, 2))
        last = self.view().get("seite")
        self.open_tab(last if last in self.tabs else "Übersicht")

    def build_area(self, side, area, sign, tint):
        row = tk.Frame(side, bg=SIDE, cursor="hand2")
        row.pack(fill="x", pady=(12 if not self.areas else 0, 2))
        bar = tk.Frame(row, bg=SIDE, width=3)
        bar.pack(side="left", fill="y")
        if sign == "paw":
            size = round(20 * self.look.scale)
            sign_ = tk.Label(row, image=self.look.keep("pfote", paw(size, tint, SIDE)), bg=SIDE)
            self.look.keep("pfotean", paw(size, tint, CARD))
        else:
            sign_ = icon(row, sign, 14, tint)
        sign_.pack(side="left", padx=(15, 12), pady=10)
        name = label(row, area, FONT, MUTED, width=10)
        name.pack(side="left", padx=(0, 4))
        many = label(row, "", TINY, tint, width=2)
        many.pack(side="left", padx=(0, 8))
        self.areas[area] = {"row": row, "bar": bar, "sign": sign_, "name": name, "many": many, "tint": tint, "paw": sign == "paw"}
        for w in (row, sign_, name, many):
            w.bind("<Button-1>", lambda e: self.open_tab(self.last.get(area) or self.areas[area]["pages"][0]))

    def open_tab(self, name):
        self.close_finder()
        area = self.tabs[name]["area"]
        for a, w in self.areas.items():
            on, back = a == area, CARD if a == area else SIDE
            for part in ("row", "sign", "name", "many"):
                w[part].config(bg=back)
            if w["paw"]:
                w["sign"].config(image=self.look.images["pfotean" if on else "pfote"])
            w["bar"].config(bg=w["tint"] if on else SIDE)
            w["name"].config(fg=TEXT if on else MUTED, font=BOLD if on else FONT)
        for w in self.strip.winfo_children():
            w.destroy()
        pages = self.areas[area]["pages"]
        for p in pages if len(pages) > 1 else ():
            Button(self.strip, text=p, style="TabOn.TButton" if p == name else "Tab.TButton", cursor="hand2", takefocus=0,
                   command=lambda p=p: self.open_tab(p)).pack(side="left", padx=(0, 4))
        if len(pages) == 1:
            label(self.strip, "Übersicht", BIG).pack(side="left", pady=(0, 1))
        for t in self.tabs.values():
            t["page"].pack_forget()
        self.tabs[name]["page"].pack(fill="both", expand=True)
        self.tab = self.last[area] = name
        load = {"Meine Pals": self.load_pals, "In der Nähe": self.load_wild, "Teleport": self.load_places,
                "Größe & Schutz": self.load_camps, "Angriffe": self.load_attacks}.get(name)
        if load:
            load()

    # ---------- Suche ----------
    def build_finder(self, parent):
        self.pop = ttk.Frame(parent, style="Pop.TFrame", padding=6)
        self.hits = []
        self.find.bind("<KeyRelease>", self.search, add="+")
        self.find.bind("<Return>", lambda e: self.hits and self.jump(*self.hits[0]))
        self.find.bind("<Escape>", lambda e: self.close_finder())

    def search(self, event):
        if event.keysym in ("Return", "Escape"):
            return
        words = self.find.get().lower().split()
        found = [(title, tab, key) for title, hint, tab, key in self.entries
                 if words and all(w in f"{tr(title)} {tr(hint)} {tr(tab)}".lower() for w in words)]
        found.sort(key=lambda f: (not tr(f[0]).lower().startswith(words[0]), words[0] not in tr(f[0]).lower()))
        self.hits = [(tab, key) for _, tab, key in found[:9]]
        for w in self.pop.winfo_children():
            w.destroy()
        if not words:
            return self.close_finder()
        for title, tab, key in found[:9]:
            row = tk.Frame(self.pop, bg=CARD, cursor="hand2")
            row.pack(fill="x")
            area = self.tabs[tab]["area"]
            parts = [row, label(row, title, FONT), label(row, area if tab in (title, area) else f"{area} · {tab}", SMALL, MUTED)]
            parts[1].pack(side="left", padx=(10, 24), pady=5)
            parts[2].pack(side="right", padx=10)
            for w in parts:
                w.bind("<Button-1>", lambda e, tab=tab, key=key: self.jump(tab, key))
                w.bind("<Enter>", lambda e, parts=parts: [x.config(bg=LINE) for x in parts])
                w.bind("<Leave>", lambda e, parts=parts: [x.config(bg=CARD) for x in parts])
        if not found:
            row = tk.Frame(self.pop, bg=CARD)
            row.pack(fill="x")
            label(row, "Nichts gefunden", FONT, MUTED).pack(padx=10, pady=5)
        self.pop.place(in_=self.find, relx=1.0, rely=1.0, y=6, anchor="ne")
        self.pop.lift()

    def close_finder(self):
        if hasattr(self, "pop"):
            self.pop.place_forget()
            self.hits = []
            self.find.clear()

    def jump(self, tab, key):
        """Oeffnet die Seite und laesst die gesuchte Funktion kurz aufleuchten."""
        self.open_tab(tab)
        self.root.focus_set()
        title = self.title_of.get(key)
        if title:
            title.config(fg=ACCENT)
            title.after(1600, lambda: title.config(fg=TEXT))

    # ---------- Zeilen ----------
    def row(self, parent, key, title, hint):
        """Eine Zeile auf einer Karte: links Name und Hinweis, rechts ist Platz fuer die Bedienung."""
        if parent.winfo_children():
            tk.Frame(parent, bg=LINE, height=1).pack(fill="x", padx=12)
        line = tk.Frame(parent, bg=CARD)
        line.pack(fill="x")
        side = tk.Frame(line, bg=CARD)
        side.pack(side="right", padx=(10, 12), pady=7)
        text = tk.Frame(line, bg=CARD)
        text.pack(side="left", fill="x", expand=True, padx=(12, 0), pady=7)
        name = label(text, title, BOLD)
        name.pack(fill="x")
        hint = wrapped(text, hint)
        hint.pack(fill="x")
        self.title_of[key], self.hint_of[key] = name, hint
        self.entries.append((title, hint["text"], self.building, key))
        return side, hint

    def switches(self, parent, *features):
        for f in features:
            side, _ = self.row(parent, f.key, f.label, f.hint)
            self.switch_of[f.key] = Switch(side, self.look, lambda on, f=f: self.switch(f, on))
            self.switch_of[f.key].pack()

    def choice(self, parent, feature):
        """Zeile mit mehreren Stufen statt An/Aus. feature.CHOICES = [(Text, Wert)], die erste Stufe schaltet aus."""
        side, _ = self.row(parent, feature.key, feature.label, feature.hint)
        values, off = dict(feature.CHOICES), feature.CHOICES[0][0]

        def pick(chosen):
            steps.show(chosen)
            if chosen == off:
                self.trainer.wanted.discard(feature.key)
            else:
                if feature.key == "fly":
                    self.fly_step = chosen
                self.trainer.features[feature.key].scale = values[chosen]
                self.trainer.due[feature.key] = 0  # sofort uebernehmen
                self.trainer.wanted.add(feature.key)
            self.say(f"{feature.label}: {chosen}")

        steps = Segments(side, list(values), pick)
        steps.pack()
        self.pick_of[feature.key], self.steps_of[feature.key] = pick, steps

    def slider(self, parent, feature):
        """Zeile mit einem Regler in Metern. Der Wert wird immer gemerkt und gehoert weder zur Auswahl noch zu „Alles aus“."""
        side, hint = self.row(parent, feature.key, feature.label, feature.hint)
        saved = self.settings.get(feature.key)

        def hold(value):
            self.trainer.features[feature.key].scale = value * 100
            self.trainer.due[feature.key] = 0
            self.trainer.wanted.add(feature.key)

        def pick(value):
            hold(value)
            if self.save(feature.key, value):
                self.say(f"{feature.label}: {value} m")

        bar = self.slider_of[feature.key] = Slider(side, self.look, feature.LOW, feature.HIGH, feature.STEP, "m", pick)
        bar.pack()
        if type(saved) in (int, float) and feature.LOW <= saved <= feature.HIGH:
            bar.show(saved, True)
            hold(saved)
        return hint

    def rows(self, parent, title, *features):
        area = card(parent, title)
        for f in features:
            self.choice(area, f) if hasattr(f, "CHOICES") else self.switches(area, f)
        return area

    def note(self, parent, text):
        wrapped(parent, text).pack(fill="x", padx=4, pady=(8, 0))

    # ---------- Auswahl merken ----------
    def chosen(self):
        """Alles, was gerade an ist, so wie es auch beim Start angegeben werden kann."""
        return [k for k, s in self.switch_of.items() if s.value] \
            + [f"{k}={s.chosen}" for k, s in self.steps_of.items() if s.chosen != next(iter(s.buttons))]

    def turn_on(self, text):
        key, _, value = text.partition("=")
        if key in self.switch_of:
            self.switch_of[key].set(True)
        elif key in self.pick_of:
            steps = list(self.steps_of[key].buttons)
            value = value or steps[1]  # ohne Wert die erste Stufe, die etwas tut
            if value in steps:
                self.pick_of[key](value)

    def turn_off(self, key):
        if key in self.switch_of:
            self.switch_of[key].set(False)
        else:
            self.pick_of[key](next(iter(self.steps_of[key].buttons)))

    def turn_all_off(self):
        for text in self.chosen():
            self.turn_off(text.partition("=")[0])
        self.stop_shows()
        self.say("Alles ausgeschaltet")

    def remember(self):
        mine = [c for c in self.chosen() if c != "freecam"]
        if self.save("favorit", mine):
            self.say(f"Gemerkt: {len(mine)} Funktionen" if len(mine) != 1 else "Gemerkt: 1 Funktion")

    def recall(self):
        for text in self.settings.get("favorit", ()):
            self.turn_on(str(text))
        self.say("Gemerkte Auswahl eingeschaltet" if self.settings.get("favorit") else "Du hast dir noch nichts gemerkt", not self.settings.get("favorit"))

    def restore(self):
        """Beim Start: alles wieder so, wie es zuletzt war."""
        for text in self.settings.get("zuletzt", self.settings.get("favorit", ())):
            self.turn_on(str(text))
        many = len(self.chosen())
        if many:
            self.say(f"Wieder eingeschaltet wie zuletzt: {many} Funktionen" if many != 1 else "Wieder eingeschaltet wie zuletzt: 1 Funktion")

    def keep(self):
        """Schreibt mit, was an ist, sobald sich etwas aendert. So geht auch nichts verloren, wenn der Rechner abstuerzt."""
        mine = [c for c in self.chosen() if c.partition("=")[0] not in MOMENTARY]
        if self.keeping and self.settings.get("autostart", True) and mine != self.settings.get("zuletzt"):
            self.save("zuletzt", mine)

    def keep_view(self):
        """Merkt sich, wo das Fenster im Spiel sass und welche Seite offen war."""
        view = {"seite": self.tab}
        if self.placed and self.spot:
            view["ort"] = [int(v) - edge for v, edge in zip(self.root.geometry().split("+")[1:], self.spot)]
        else:
            view["ort"] = self.view().get("ort")
        if self.keeping and view != self.settings.get("fenster"):
            self.save("fenster", view)

    def view(self):
        saved = self.settings.get("fenster")
        return saved if isinstance(saved, dict) else {}

    def save(self, name, value):
        self.settings[name] = value
        try:
            save(SETTINGS_FILE, self.settings, indent=1, ensure_ascii=False)
            return True
        except OSError as e:
            self.say(f"Gilt für jetzt, ließ sich aber nicht speichern: {e}", True)
            return False

    def speak(self, code):
        """Schaltet die Sprache um. Schalter, Eingaben und Listen bleiben stehen, nur ihre Beschriftung wechselt."""
        fields = self.follow()
        lang.use(code)
        relabel(self.root)
        self.filled = [box.get() if free else text for (box, free), text in zip(fields, self.filled)]
        self.active = None
        self.show_active()
        if self.save("sprache", code):
            self.say("Sprache: Deutsch")

    # ---------- Tasten festlegen ----------
    def key_row(self, parent, name, text, hint, default, setting, empty):
        """Zeile, in der man eine Taste festlegt. setting(Taste) uebernimmt sie, empty steht auf dem Knopf fuer 'keine'."""
        side, _ = self.row(parent, name, text, hint)
        none = button(side, empty, lambda: self.set_key(name, 0), main=False)
        none.pack(side="right", padx=(6, 0))
        chosen = button(side, "", lambda: self.ask_key(name), main=False)
        chosen.config(width=17)
        chosen.pack(side="right")
        self.keys[name] = {"text": text, "button": chosen, "none": none, "setting": setting, "key": default}
        saved = self.settings.get(name, default)
        self.show_key(name, saved if saved == 0 or saved in KEYS else default)

    def show_key(self, name, key):
        k = self.keys[name]
        k["key"] = key
        k["setting"](key)
        k["button"].config(text=key_name(key) if key else "Taste wählen", style="Card.Main.TButton" if key else "Card.Soft.TButton")
        k["none"].config(style="Card.Soft.TButton" if key else "Card.Main.TButton")

    def set_key(self, name, key):
        self.asking = None
        self.show_key(name, key)
        if self.save(name, key):
            self.say(f"{self.keys[name]['text']}: {key_name(key) if key else 'keine'}")

    def ask_key(self, name):
        if self.asking == (name, "warten"):  # noch einmal auf den Knopf geklickt: die linke Maustaste ist gemeint
            return self.set_key(name, VK_LBUTTON)
        if self.asking:
            self.show_key(self.asking[0], self.keys[self.asking[0]]["key"])
        self.asking = name, "loslassen"  # der Klick auf den Knopf selbst zaehlt nicht
        self.keys[name]["button"].config(text="Taste drücken …", style="Card.Bad.TButton")
        self.root.focus_set()            # sonst loest die Leertaste den Knopf noch einmal aus
        self.say("Jetzt die gewünschte Maus- oder Tastaturtaste drücken, Esc bricht ab")

    def read_key(self):
        """Wartet nach ask_key() auf die naechste gedrueckte Taste."""
        down = [k for k in KEYS if key_down(k)]
        name, state = self.asking
        if state == "loslassen":
            self.asking = name, "loslassen" if down else "warten"
        elif down:
            key = down[0]
            under = self.root.winfo_containing(*self.root.winfo_pointerxy())
            if key == VK_LBUTTON and under is self.keys[name]["button"]:
                return  # erledigt ask_key() beim Loslassen
            if key == VK_ESCAPE or key == VK_LBUTTON and under:  # woanders im Trainer hingeklickt
                self.asking = None
                self.show_key(name, self.keys[name]["key"])
                self.say("Taste nicht geändert")
            elif key == VK_F12:
                self.say("F12 blendet schon den Trainer ein und aus, bitte eine andere Taste", True)
            else:
                self.pressed = dict.fromkeys(HOTKEYS, True)  # derselbe Druck soll nicht gleich etwas ausloesen
                self.set_key(name, key)

    # ---------- Meldungen und Auftraege ----------
    def say(self, text, error=False, calm=False):
        """Meldung unten im Fenster. Nach ein paar Sekunden steht dort wieder der Hinweis auf F12."""
        if self.calm:
            self.root.after_cancel(self.calm)
        self.calm = None if calm else self.root.after(12000 if error else 6000, lambda: self.say(self.TIP, calm=True))
        color = MUTED if calm else BAD if error else ACCENT
        self.message.config(text=text, fg=color)
        self.sign.config(text=ICONS["warn" if error else "ok"], fg=BG if calm else color)

    def switch(self, feature, on):
        (self.trainer.wanted.add if on else self.trainer.wanted.discard)(feature.key)
        self.say(f"{feature.label}: {'an' if on else 'aus'}")

    def do(self, make, done=None):
        """make() prueft die Eingaben und liefert den Auftrag f(game, player)."""
        try:
            job = make()
        except TrainerError as e:
            return self.say(str(e), True)
        self.trainer.jobs.put((job, done or self.say))

    def guard(self, action):
        """Fuer Knoepfe, die ihre Eingabe schon vor dem Auftrag lesen."""
        try:
            action()
        except TrainerError as e:
            self.say(str(e), True)

    def mark(self, check):
        """Zeigt bei Schaltern, die mit diesem Palworld nicht gehen, den Grund an statt des Hinweises."""
        self.marked = check
        for key, text in self.broken.items():
            self.title_of[key].config(fg=TEXT)
            self.hint_of[key].config(text=text, fg=MUTED)
        self.broken = {key: self.hint_of[key]["text"] for key in self.title_of if key in self.trainer.features and check.reason(key)}
        for key in self.broken:
            self.title_of[key].config(fg=MUTED)
            self.hint_of[key].config(text=check.reason(key), fg=BAD)
        if self.broken:
            self.say(f"Palworld wurde aktualisiert, {len(self.broken)} Funktionen passen noch nicht. Der Rest geht wie immer", True)

    def diagnose(self):
        """Bericht zum Weitergeben, auch wenn die Verbindung gar nicht erst klappt."""
        t = self.trainer
        game = t.game
        state = diagnose.anonymous(tr(f"Trainer {VERSION}, Funktionen an: {len(self.chosen())}, Zustand: {t.status}"))
        text = state + "\n" + diagnose.report(game and game.ue, t.check)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        try:
            diagnose.REPORT.write_text(text, encoding="utf-8")
            self.say(f"Bericht kopiert und gespeichert: {diagnose.REPORT}")
        except OSError as e:
            self.say(f"Bericht kopiert, ließ sich aber nicht speichern: {e}", True)

    # ---------- Laufend ----------
    def refresh(self):
        t, s = self.trainer, self.trainer.stats
        ok = t.status == "Verbunden" and s
        self.dot.config(fg=ACCENT if ok else BAD)
        self.state.config(text="Verbunden" if ok else t.status)
        for key, (w, hint) in self.progress.items():
            w.config(text=f"Aktuell {s[key]}. {hint}" if s else hint)
        day, hour, minute = s["time"] if s else (0, 0, 0)
        weapon = (s["weapon"] or "Nichts") if s else "–"
        self.clock.config(text=f"Tag {day}, {hour:02}:{minute:02} Uhr" if s else "")
        self.weapon.config(text=(f"In der Hand: {weapon}" if s["weapon"] else "Gerade keine Waffe in der Hand") if s else "")
        for key, big, small in (("me", f"Level {s['level']}" if s else "–", f"{s['hp']} HP" if s else ""),
                                ("time", f"{hour:02}:{minute:02} Uhr" if s else "–", f"Tag {day}" if s else ""), ("weapon", weapon, "")):
            self.tiles[key][0].config(text=big)
            self.tiles[key][1].config(text=small)
        self.show_active()
        if t.check and t.check is not self.marked and t.check.ready.is_set():
            self.mark(t.check)
        self.warn_heavy(s["load"] if s else 0)
        if ok and not self.loaded:
            self.loaded = True
            self.do(lambda: lambda g, p: g.database(), self.fill_lists)
            self.do(lambda: lambda g, p: g.items(p), lambda items: self.item_list.set_rows([(i, kind, (n, kind, r)) for i, n, kind, r in items]))
            self.do(lambda: lambda g, p: buffs(g), self.buff_box.set_options)
            self.load_relics()
            self.load_creative()
            self.load_extras()
        self.ticks += 1
        every, load = {"In der Nähe": (10, self.load_wild), "Größe & Schutz": (10, self.load_camps),  # Entfernungen aendern sich staendig
                       "Teleport": (20, self.load_places)}.get(self.tab, (0, None))
        if load and ok and self.visible and self.ticks % every == 0 and self.trainer.jobs.empty():
            load()
        self.root.after(300, self.refresh)

    def warn_heavy(self, load):
        """Wer mehr traegt, als er kann, schleicht nur noch: dann klappt das Ausweichen zu Fuss nicht."""
        dodge = self.trainer.features["dodge"]
        text = "Du bist überladen und deshalb viel zu langsam zum Ausweichen. Stell unter Sammeln › Beute das Gewicht auf „Nichts“ oder leg etwas ab." \
            if load > 1 and "dodge" in self.trainer.wanted and dodge.scale != "blink" else ""
        if text != self.heavy["text"]:
            self.heavy.config(text=text)
            if text:
                self.say(text, True)

    def poll(self):
        down = key_down(VK_F12)
        if self.asking:
            self.read_key()
        elif down and not self.f12_down and self.in_front():
            self.hide() if self.visible else self.show()
        self.f12_down = down
        for name in HOTKEYS:
            key = self.keys[name]["key"]
            down = bool(key) and key_down(key)
            if down and not self.pressed[name] and not self.asking and self.in_front():
                feature = {"cam_key": "freecam", "fly_key": "fly"}[name]
                if feature in self.trainer.wanted:
                    self.turn_off(feature)
                else:
                    self.turn_on(f"fly={self.fly_step or 'Schnell'}" if feature == "fly" else feature)
                    if self.visible:
                        self.hide()  # fliegen kann man nur, wenn das Spiel vorne ist
            self.pressed[name] = down
        self.stick_to_game()
        while not self.trainer.results.empty():
            done, value, error = self.trainer.results.get()
            if error:
                self.say(error, True)
            elif value is not None:
                done(value)
        self.root.after(30, self.poll)

    # ---------- Fenster ----------
    def hwnd(self):
        return int(self.root.wm_frame(), 16)

    def game_window(self):
        if self.game and user32.IsWindow(self.game):
            return self.game
        self.game = find_game(self.trainer.pid) if self.trainer.pid else 0
        return self.game

    def stick_to_game(self):
        """Haelt das Overlay am Spielfenster: es wandert mit, verschwindet beim Minimieren und liegt nur dann ganz oben,
        wenn das Spiel oder der Trainer vorne ist. Sonst liegt es direkt ueber dem Spiel, also hinter anderen Programmen."""
        game = self.game_window()
        gone = game and user32.IsIconic(game)
        if game and not gone:  # auch solange es ausgeblendet ist: Tk vergisst eine Lage, die erst beim Einblenden kommt
            r = wintypes.RECT()
            user32.GetWindowRect(game, ctypes.byref(r))
            self.move_along((r.left, r.top, r.right, r.bottom))
        if self.shown != (self.visible and not gone):
            self.shown, self.on_top = not self.shown, None
            if not self.visible:
                self.root.withdraw()
            elif self.root.state() == "withdrawn":
                self.root.deiconify()
            else:  # Spiel minimiert oder wieder da, ohne dem Spiel dabei den Fokus zu nehmen
                user32.ShowWindow(wintypes.HWND(self.hwnd()), 4 if self.shown else 0)
        if not self.shown:
            return
        me, front = self.hwnd(), user32.GetForegroundWindow()
        on_top = bool(game) and (front == game or self.owner(front) == os.getpid())
        if on_top != self.on_top or not on_top and game and self.below(me) != game:
            self.on_top = on_top
            self.place(me, -1 if on_top else -2)
            above = user32.GetWindow(game, 3) if game and not on_top else 0  # das Fenster vor dem Spiel
            if above and above != me and not user32.GetWindowLongW(above, -20) & 8:
                self.place(me, above)

    def move_along(self, spot):
        if spot == self.spot:
            return
        left, top, right, bottom = spot
        if not self.placed:
            at = self.view().get("ort")
            dx, dy = at if isinstance(at, list) and len(at) == 2 and all(type(v) is int for v in at) else (60, 60)
            x, y, self.placed = left + dx, top + dy, True
        else:
            x, y = (int(v) + d for v, d in zip(self.root.geometry().split("+")[1:], (left - self.spot[0], top - self.spot[1])))
        x, y = max(left, min(x, right - self.WIDTH)), max(top, min(y, bottom - self.HEIGHT))
        self.spot = spot
        self.root.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")

    @staticmethod
    def place(hwnd, after):
        """Reihenfolge der Fenster aendern, ohne es zu verschieben oder zu aktivieren. -1 = immer oben, -2 = normal."""
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(after), 0, 0, 0, 0, 0x13)

    @staticmethod
    def below(hwnd):
        """Das naechste sichtbare Fenster darunter."""
        while hwnd := user32.GetWindow(hwnd, 2):
            if user32.IsWindowVisible(hwnd):
                return hwnd
        return 0

    def in_front(self):
        """F12 zaehlt nur, wenn das Spiel oder der Trainer vorne ist."""
        front = user32.GetForegroundWindow()
        return front in (self.hwnd(), self.game_window()) or not self.trainer.pid

    def focus(self, hwnd):
        """Windows laesst den Wechsel nur zu, wenn wir am Thread des vorderen Fensters haengen."""
        other = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        me = kernel32.GetCurrentThreadId()
        joined = other and other != me and user32.AttachThreadInput(me, other, True)
        user32.SetForegroundWindow(hwnd)
        if joined:
            user32.AttachThreadInput(me, other, False)

    def show(self, focus=True):
        self.visible = True
        if not self.game_window() and not self.placed:
            self.root.geometry(f"{self.WIDTH}x{self.HEIGHT}+60+60")
        self.stick_to_game()
        self.root.lift()
        self.on_top = None
        self.root.update_idletasks()
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(self.hwnd()), 33, ctypes.byref(ctypes.c_int(2)), 4)  # runde Ecken, ab Windows 11
        if focus:
            self.focus(self.hwnd())
            self.root.focus_force()
        self.stick_to_game()
        if self.tab == "Meine Pals":
            self.load_pals()

    def give_back(self, front):
        """Tastatur und Maus gehoeren wieder dem Fenster, das vorher vorne war."""
        if not self.visible and self.owner(user32.GetForegroundWindow()) == os.getpid():
            self.focus(front if user32.IsWindow(front) and user32.IsWindowVisible(front) else self.game_window())

    def hide(self):
        self.visible = False
        self.keep_view()
        self.stick_to_game()
        game = self.game_window()
        if game:
            self.focus(game)

    def quit(self):
        ours = self.owner(user32.GetForegroundWindow()) == os.getpid()
        self.keep()
        self.keep_view()
        self.root.withdraw()
        game = self.game_window()
        self.trainer.stopping.set()
        if game and ours:  # wer gerade woanders arbeitet, bleibt dort
            self.focus(game)
        self.root.update_idletasks()  # das Fenster ist sofort weg, aufgeraeumt wird dahinter in Ruhe
        self.trainer.join(20)
        self.root.destroy()


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    kernel32.CreateMutexW(None, False, "PalTrainerOverlay")
    if ctypes.get_last_error() == 183:  # laeuft schon
        lang.use(load(SETTINGS_FILE, {}).get("sprache"))
        user32.MessageBoxW(None, tr("Der Trainer läuft schon. Im Spiel F12 drücken."), tr("Palworld-Trainer"), 0x40)
        return
    App(sys.argv[1:]).root.mainloop()


if __name__ == "__main__":
    main()
