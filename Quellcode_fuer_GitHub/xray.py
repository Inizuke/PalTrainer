"""Roentgenblick: schreibt Pals, Truhen, Eier und Totems mit Name und Entfernung ins Bild, auch durch Waende.

Das Zeichnen laeuft als eigener Prozess (python xray.py). So nimmt es dem Ausweichen keine Rechenzeit weg. Er liest nur mit und
veraendert im Spiel nichts. Der Trainer schickt ihm ueber die Standardeingabe, was er zeigen soll. Reisst die Leitung ab, beendet er sich.
"""
import ctypes
import json
import math
import os
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes

import lang
from features import Feature
from lang import tr
from windows import find_game, owner

user32 = ctypes.windll.user32
CLEAR = "#010203"                  # diese Farbe ist durchsichtig
MOST, NEAR_ENOUGH = 45, 2.5        # so viele Schilder auf einmal; naeher als das (m) sieht man es auch so
WILD, ALPHA, LUCKY, HUMAN, CHEST, EGG, RELIC, NOTE = "#e8edf5", "#ff7a6b", "#ffd75e", "#8fc7ff", "#ffb35c", "#ff9ee2", "#7dffb0", "#c9b6ff"
BIG = ("boss_", "gym_", "raid_", "predator_")
# Modus: {Art: Reichweite in m}
RARE = {"alpha": 500, "chest": 150, "egg": 250, "relic": 500, "note": 250}
MODES = {"rare": RARE, "pals": {"wild": 120, "human": 120, "alpha": 500}, "all": {**RARE, "wild": 120, "human": 120}}


class XRay(Feature):
    key, label = "xray", "Röntgenblick"
    hint = "Zeigt Namen und Entfernung im Bild, auch durch Wände. Seltenes: Alphas, Glückspals, Truhen, Eier, Totems, Notizen"
    CHOICES = (("Aus", None), ("Seltenes", "rare"), ("Pals", "pals"), ("Alles", "all"))
    scale, interval, thread = "rare", 0.5, "slow"
    child, born = None, 0

    def on(self, g, p):
        self.off(g, p)
        ue, start = g.ue, subprocess.STARTUPINFO()
        start.dwFlags, start.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 0
        view = ue.off(ue.ptr(ue.off(p.pc, "PlayerCameraManager")), "CameraCachePrivate", "POV")
        self.child = subprocess.Popen([sys.executable, os.path.abspath(__file__)], stdin=subprocess.PIPE, startupinfo=start,
                                      cwd=os.path.dirname(os.path.abspath(__file__)), creationflags=subprocess.CREATE_NO_WINDOW)
        self.told, self.born = None, time.monotonic()
        self.tell(names=g.database()["names"], view=view, pawn=p.pawn, trainer=os.getpid())

    def tell(self, **what):
        self.child.stdin.write((json.dumps({**what, "mode": self.scale, "sprache": lang.now}) + "\n").encode())
        self.child.stdin.flush()
        self.told = self.scale, lang.now

    def tick(self, g, p):
        if self.child.poll() is not None:
            if time.monotonic() - self.born < 10:
                return  # geht er immer wieder sofort zu, nicht im Sekundentakt neu starten
            self.on(g, p)
        if self.told != (self.scale, lang.now):
            self.tell()

    def off(self, g, p):
        if self.child:
            try:
                self.child.stdin.close()
                self.child.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                self.child.kill()
            self.child = None


# ---------------------------------------------------------------- ab hier: der eigene Prozess
class View:
    """Rechnet Orte der Welt in Bildpunkte um, so wie das Spiel."""

    def __init__(self, place, turn, fov, width, height):
        self.place, self.middle = place, (width / 2, height / 2)
        p, y, r = (math.radians(a) for a in turn)
        cp, sp, cy, sy, cr, sr = math.cos(p), math.sin(p), math.cos(y), math.sin(y), math.cos(r), math.sin(r)
        self.ahead = cp * cy, cp * sy, sp
        self.right = sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp
        self.up = -(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp
        self.zoom = width / 2 / math.tan(math.radians(min(max(fov, 5), 170)) / 2)

    def spot(self, at):
        """(x, y, Tiefe in cm) oder None, wenn es hinter der Kamera liegt."""
        gap = [a - b for a, b in zip(at, self.place)]
        x, y, z = (sum(a * b for a, b in zip(gap, axis)) for axis in (self.right, self.up, self.ahead))
        return (self.middle[0] + x / z * self.zoom, self.middle[1] - y / z * self.zoom, z) if z > 10 else None


class Scene:
    """Was es zu sehen gibt. look() sucht alle halbe Sekunde, spots() liest fuer jedes Bild nur noch die Orte."""

    def __init__(self, names, view, pawn):
        from dodge import Radar
        from ue_reader import UE
        self.ue, self.names, self.view, self.pawn = UE(), names, view, pawn
        self.radar = Radar(self.ue, "PalCharacter", "PalMapObjectModel", "PalLevelObjectRelic", "PalLevelObjectNote")
        self.known, self.mode, self.shown = {}, {}, []

    def camera(self):
        raw = self.ue.read(self.view, 0x34)
        if not raw:
            return None
        x, y, z, pitch, yaw, roll = struct.unpack_from("<6d", raw)
        return (x, y, z), (pitch, yaw, roll), struct.unpack_from("<f", raw, 0x30)[0]

    def place(self, actor):
        root = self.ue.ptr(self.ue.off(actor, "RootComponent"))
        return self.ue.off(root, "RelativeLocation") if root else 0

    def person(self, actor):
        """(Art, Name, Farbe, Adresse des Orts, wie hoch darueber das Schild steht, Prueffunktion)"""
        ue = self.ue
        if actor == self.pawn:
            return None
        comp = ue.ptr(ue.off(actor, "CharacterParameterComponent"))
        par = ue.ptr(ue.off(comp, "IndividualParameter")) if comp else 0
        if not par:
            return ()  # wird gerade erst geladen, spaeter noch einmal
        at = lambda n: ue.off(par, "SaveParameter", n)
        pid, owner, hp, shown = ue.fname(at("CharacterID")).lower(), (at("OwnerPlayerUId"), at("SlotId")), at("Hp"), ue.off(actor, "bHidden")
        if pid in ("", "none") or ue.u8(at("IsPlayer")):
            return () if not pid else None
        base = pid
        for start in BIG:
            base = base.removeprefix(start)
        name, level, lucky, big = self.names.get(pid) or self.names.get(base), ue.u8(at("Level")), ue.u8(at("IsRarePal")), pid.startswith(BIG)
        kind = "alpha" if big or lucky else "wild" if name else "human"
        color = LUCKY if lucky else ALPHA if big else WILD if name else HUMAN
        half = ue.f32(ue.off(ue.ptr(ue.off(actor, "RootComponent")), "CapsuleHalfHeight")) or 90
        text = f"{'✦ ' if lucky else ''}{name or tr('Mensch')}  Lv. {level}"
        here = lambda: all(ue.read(a, 16) == bytes(16) for a in owner) and (ue.i64(hp) or 0) > 0 and not (ue.u8(shown) or 0) & 0x80
        return kind, text, color, self.place(actor), half + 40, here

    def thing(self, model):
        ue = self.ue
        concrete = ue.ptr(ue.off(model, "ConcreteModel"))
        if not concrete:
            return ()
        chest, egg = ue.isa(concrete, "PalMapObjectTreasureBoxModel"), ue.isa(concrete, "PalMapObjectPickableCharacterModelBase") \
            or ue.isa(concrete, "PalMapObjectPalEggModel")
        if not chest and not egg:
            return None
        gone, opened = ue.off(concrete, "bDisposed"), ue.off(concrete, "bOpened") if chest else 0
        here = lambda: ue.ptr(ue.off(model, "ConcreteModel")) == concrete and not ue.u8(gone) and not (opened and ue.u8(opened))
        return ("chest", tr("Truhe"), CHEST) + (ue.off(model, "InitialTransformCache", "Translation"), 100, here) if chest else \
            ("egg", tr("Pal-Ei"), EGG) + (ue.off(model, "InitialTransformCache", "Translation"), 90, here)

    def treasure(self, actor, kind, name, color):
        picked, place = self.ue.off(actor, "bPickedInClient"), self.place(actor)
        return (kind, name, color, place, 90, lambda: not self.ue.u8(picked)) if place else ()

    def look(self, me):
        self.radar.scan()
        found, out = self.radar.found, []
        sorts = (("PalCharacter", self.person), ("PalMapObjectModel", self.thing),
                 ("PalLevelObjectRelic", lambda a: self.treasure(a, "relic", tr("Totem"), RELIC)),
                 ("PalLevelObjectNote", lambda a: self.treasure(a, "note", tr("Notiz"), NOTE)))
        every = set()
        for sort, describe in sorts:
            every |= found[sort]
            for o in found[sort]:
                entry = self.known.get(o, ())
                if entry == ():
                    try:
                        entry = describe(o)
                    except (KeyError, TypeError, struct.error):
                        entry = ()  # halb geladen oder gerade geloescht
                    self.known[o] = entry
                if not entry or entry[0] not in self.mode:
                    continue
                raw = self.ue.read(entry[3], 24)
                far = math.dist(struct.unpack("<3d", raw), me) / 100 if raw else 1e9
                if far <= self.mode[entry[0]] and entry[5]():
                    out.append((far, o, entry))
        self.known = {o: e for o, e in self.known.items() if o in every}
        out.sort(key=lambda x: x[0])
        self.shown = out[:MOST]

    def spots(self):
        for _, o, (_, text, color, place, up, _) in self.shown:
            raw = self.ue.read(place, 24)
            if raw:
                x, y, z = struct.unpack("<3d", raw)
                yield o, text, color, (x, y, z + up)


class Screen:
    def __init__(self):
        front = user32.GetForegroundWindow()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Palworld-Röntgenblick")
        self.root.overrideredirect(True)
        self.root.config(bg=CLEAR)
        self.root.attributes("-transparentcolor", CLEAR)
        self.canvas = tk.Canvas(self.root, bg=CLEAR, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self.me = int(self.root.wm_frame(), 16)
        # klickt durch, wird nie aktiv, steht nicht in der Taskleiste
        user32.SetWindowLongW(self.me, -20, user32.GetWindowLongW(self.me, -20) | 0x80000 | 0x20 | 0x08000000 | 0x80)
        if user32.GetForegroundWindow() == self.me and front:
            user32.SetForegroundWindow(front)
        self.orders, self.scene, self.trainer, self.game = [], None, 0, 0
        self.signs, self.free, self.box, self.visible, self.next_look = {}, [], None, False, 0
        self.closed = False
        threading.Thread(target=self.listen, daemon=True).start()
        self.root.after(10, self.draw)

    def listen(self):
        for line in sys.stdin.buffer:
            self.orders.append(json.loads(line))
        self.closed = True

    def obey(self):
        while self.orders:
            order = self.orders.pop(0)
            if "names" in order:
                self.scene, self.trainer = Scene(order["names"], order["view"], order["pawn"]), order["trainer"]
            if order["sprache"] != lang.now:
                lang.use(order["sprache"])
                self.scene.known = {}   # Schilder neu beschriften
            self.scene.mode, self.next_look = MODES[order["mode"]], 0

    def game_window(self):
        if not user32.IsWindow(self.game):
            self.game = find_game(self.scene.ue.pm.process_id)
        return self.game

    def fit(self):
        """Legt sich genau ueber das Bild des Spiels, aber nur solange das Spiel oder der Trainer vorne ist."""
        game, front = self.game_window(), user32.GetForegroundWindow()
        ok = bool(game) and not user32.IsIconic(game) and (front == game or owner(front) == self.trainer)
        if ok:
            r, at = wintypes.RECT(), wintypes.POINT(0, 0)
            user32.GetClientRect(game, ctypes.byref(r))
            user32.ClientToScreen(game, ctypes.byref(at))
            box = at.x, at.y, r.right, r.bottom
            if box != self.box and r.right > 100:
                self.box = box
                self.root.geometry(f"{box[2]}x{box[3]}+{box[0]}+{box[1]}")
        if ok != self.visible and self.box:
            self.visible = ok
            if ok:
                menu = user32.FindWindowW(None, "Palworld-Trainer")
                if self.root.state() == "withdrawn":
                    self.root.deiconify()
                user32.ShowWindow(self.me, 4)
                over = menu if menu and user32.IsWindowVisible(menu) and user32.GetWindowLongW(menu, -20) & 8 else -1
                user32.SetWindowPos(wintypes.HWND(self.me), wintypes.HWND(over), 0, 0, 0, 0, 0x13)
                if over != -1:
                    user32.SetWindowPos(wintypes.HWND(self.me), wintypes.HWND(menu), 0, 0, 0, 0, 0x13)
            else:
                user32.ShowWindow(self.me, 0)
        return self.visible

    def draw(self):
        if self.closed:
            return self.root.destroy()
        pause = 200
        try:
            self.obey()
            if self.scene and self.fit():
                pause = 10
                self.paint()
        except (OSError, struct.error, TypeError, KeyError):
            pause = 300  # Welt wechselt gerade
        self.root.after(pause, self.draw)

    def paint(self):
        camera = self.scene.camera()
        if not camera:
            return
        now = time.monotonic()
        if now >= self.next_look:
            self.next_look = now + 0.5
            self.scene.look(camera[0])
        width, height = self.box[2:]
        view, seen, c = View(*camera, width, height), set(), self.canvas
        for o, text, color, at in self.scene.spots():
            spot = view.spot(at)
            if not spot or not (-50 < spot[0] < width + 50 and -20 < spot[1] < height + 20) or spot[2] < NEAR_ENOUGH * 100:
                continue
            seen.add(o)
            x, y = round(spot[0]), round(spot[1])
            text = f"{text}  {math.dist(at, camera[0]) / 100:.0f} m"
            sign = self.signs.get(o)
            if not sign:
                pair = self.free.pop() if self.free else tuple(c.create_text(0, 0, font=("Segoe UI Semibold", 10), anchor="s") for _ in range(2))
                sign = self.signs[o] = [pair, None, None, None]
                c.itemconfig(pair[0], state="normal", fill="#0b0e13")
                c.itemconfig(pair[1], state="normal", fill=color)
            if sign[1] != text:
                sign[1] = text
                for item in sign[0]:
                    c.itemconfig(item, text=text)
            if (sign[2], sign[3]) != (x, y):
                sign[2:] = x, y
                c.coords(sign[0][0], x + 1, y + 1)
                c.coords(sign[0][1], x, y)
        for o in [o for o in self.signs if o not in seen]:
            pair = self.signs.pop(o)[0]
            for item in pair:
                c.itemconfig(item, state="hidden")
            self.free.append(pair)


if __name__ == "__main__":
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    Screen().root.mainloop()
