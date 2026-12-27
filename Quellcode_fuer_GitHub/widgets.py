"""Aussehen des Trainers: Farben, Schriften und die gezeichneten Bausteine der Oberflaeche.

Tk kann keine runden Ecken. Karten, Knoepfe, Schalter und Felder sind deshalb kleine Bilder, die hier mit weichen Kanten
berechnet werden; ttk dehnt sie auf die noetige Groesse.
"""
import tkinter as tk
from tkinter import font, ttk

import numpy as np

from game import TrainerError
from lang import tr

BG, SIDE, CARD, FIELD = "#0e1218", "#131922", "#19212b", "#10161d"
LINE, SOFT, HOVER = "#27313e", "#27313e", "#334050"
TEXT, MUTED, ACCENT, INK, BAD = "#e9eff5", "#8896a6", "#3ecfb4", "#06211c", "#ff7d6e"
PICK = "#1f4a47"  # ausgewaehlte Tabellenzeile
FONT, SMALL, BOLD, TITLE = ("Segoe UI", 11), ("Segoe UI", 9), ("Segoe UI Semibold", 11), ("Segoe UI Semibold", 14)
BIG, TINY = ("Segoe UI Semibold", 17), ("Segoe UI Semibold", 9)
ICONS = {"home": "\ue80f", "player": "\ue77b", "fight": "\uf272", "bag": "\ue7b8", "world": "\ue774", "search": "\ue721", "off": "\ue7e8",
         "base": "\ue913", "art": "\ue790", "close": "\ue8bb", "ok": "\ue73e", "warn": "\ue7ba", "dice": "\ue8b1"}


# ---------------------------------------------------------------- Zeichnen
def rgb(color):
    return np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], float)


def blend(a, b, t):
    return "#" + "".join(f"{round(v):02x}" for v in rgb(a) * (1 - t) + rgb(b) * t)


def picture(pixels):
    h, w, _ = pixels.shape
    return tk.PhotoImage(data=f"P6 {w} {h} 255 ".encode() + np.clip(np.round(pixels), 0, 255).astype("u1").tobytes(), format="ppm")


def canvas(w, h, color):
    return np.tile(rgb(color), (h, w, 1))


def paint(pixels, cover, color):
    """cover = Deckkraft je Bildpunkt, 0 bis 1."""
    pixels += (rgb(color) - pixels) * cover[..., None]


def box(shape, x, y, w, h, r):
    """Deckkraft eines Rechtecks mit runden Ecken."""
    py, px = np.mgrid[:shape[0], :shape[1]] + 0.5
    dx, dy = np.abs(px - x - w / 2) - w / 2 + r, np.abs(py - y - h / 2) - h / 2 + r
    return np.clip(0.5 + r - np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) - np.minimum(np.maximum(dx, dy), 0), 0, 1)


def oval(shape, x, y, a, b, turn=0.0):
    """Deckkraft einer gedrehten Ellipse um (x, y)."""
    py, px = np.mgrid[:shape[0], :shape[1]] + 0.5
    c, s = np.cos(turn), np.sin(turn)
    u, v = (px - x) * c + (py - y) * s, (py - y) * c - (px - x) * s
    return np.clip(0.5 + (1 - np.hypot(u / a, v / b)) * min(a, b), 0, 1)


def tile(size, radius, fill, behind, edge=None):
    """Quadrat mit runden Ecken. ttk fuellt groessere Flaechen, indem es die Mitte wiederholt: ist sie klein, dauert das ewig."""
    pixels = canvas(size, size, behind)
    paint(pixels, box(pixels.shape, 0, 0, size, size, radius), edge or fill)
    if edge:
        paint(pixels, box(pixels.shape, 1, 1, size - 2, size - 2, radius - 1), fill)
    return picture(pixels)


def paw(size, color, behind, badge=None):
    """Pfotenabdruck, das Zeichen fuer alles mit Pals."""
    pixels, k = canvas(size, size, behind), size / 24
    if badge:
        paint(pixels, box(pixels.shape, 0, 0, size, size, size * 0.28), badge)
        k *= 0.78
    middle = size / 2
    for x, y, a, b, turn in ((0, 4.2, 5.4, 4.3, 0), (-7.4, -1.4, 2.0, 2.9, -0.45), (-2.9, -5.6, 2.1, 3.1, -0.12),
                             (2.9, -5.6, 2.1, 3.1, 0.12), (7.4, -1.4, 2.0, 2.9, 0.45)):
        paint(pixels, oval(pixels.shape, middle + x * k, middle + y * k, a * k, b * k, turn), color)
    return picture(pixels)


# ---------------------------------------------------------------- Stil
class Look:
    """Legt alle ttk-Stile an und haelt die Bilder fest, die Tk sonst vergisst."""
    icon_font = "Segoe UI Symbol"

    def __init__(self, root):
        self.root, self.images = root, {}
        self.scale = s = max(1.0, root.winfo_fpixels("1i") / 96)
        families = font.families(root)
        Look.icon_font = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), "Segoe UI Symbol")
        st = self.st = ttk.Style(root)
        st.theme_use("clam")
        px = lambda n: round(n * s)
        wide, size, r = px(260), px(90), px(8)
        self.frame("Card.TFrame", wide, px(11), CARD, BG)
        self.frame("Track.TFrame", size, r, FIELD, CARD)
        self.frame("Pop.TFrame", wide, px(11), CARD, BG, LINE)
        self.button("Main.TButton", size, r, ACCENT, blend(ACCENT, "#ffffff", 0.25), INK, (BG, CARD), BOLD, px)
        self.button("Soft.TButton", size, r, SOFT, HOVER, TEXT, (BG, CARD), FONT, px)
        self.button("Bad.TButton", size, r, BAD, blend(BAD, "#ffffff", 0.2), "#2a0b07", (BG, CARD), BOLD, px)
        self.button("Chip.TButton", size, px(13), blend(CARD, ACCENT, 0.22), blend(CARD, BAD, 0.45), TEXT, (CARD,), SMALL, px, (10, 4))
        self.button("Ghost.TButton", size, r, BG, SOFT, MUTED, (BG,), FONT, px, (10, 5))
        self.button("Seg.TButton", size, px(7), FIELD, SOFT, MUTED, (FIELD,), FONT, px, (10, 3))
        self.button("SegOn.TButton", size, px(7), ACCENT, ACCENT, INK, (FIELD,), BOLD, px, (10, 3))
        self.button("Tab.TButton", size, r, BG, CARD, MUTED, (BG,), FONT, px, (13, 5))
        self.button("TabOn.TButton", size, r, CARD, CARD, ACCENT, (BG,), BOLD, px, (13, 5))
        self.fields(st, size, r, px)
        self.table(st, px)
        self.bar(st, px)

    def keep(self, name, image):
        self.images[name] = image
        return image

    @staticmethod
    def slices(radius):
        """Nur der Rand mit den Rundungen bleibt fest, mindestens so gross ist das Element."""
        return {"border": radius + 1, "padding": 0, "width": 2 * radius + 2, "height": 2 * radius + 2, "sticky": "nsew"}

    def frame(self, name, size, radius, fill, behind, edge=None):
        part = name.replace(".", "")
        self.st.element_create(part, "image", self.keep(name, tile(size, radius, fill, behind, edge)), **self.slices(radius))
        self.st.layout(name, [(part, {"sticky": "nsew"})])
        self.st.configure(name, background=fill)

    def button(self, name, size, radius, fill, hover, ink, behinds, font_, px, pad=(14, 6)):
        """Je Untergrund eine Fassung: Main.TButton steht auf dem Fenster, Card.Main.TButton auf einer Karte."""
        for behind in behinds:
            full = ("Card." if behind == CARD and len(behinds) > 1 else "") + name
            part = full.replace(".", "")
            normal, over = (self.keep(full + str(i), tile(size, radius, c, behind)) for i, c in enumerate((fill, hover)))
            self.st.element_create(part, "image", normal, ("pressed", normal), ("active", over), **self.slices(radius))
            self.st.layout(full, [(part, {"sticky": "nsew", "children": [("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})]})])
            self.st.configure(full, foreground=ink, font=font_, padding=(px(pad[0]), px(pad[1])), anchor="center", background=fill, width=0)
            self.st.map(full, background=[("active", hover)])

    def fields(self, st, size, r, px):
        w, h = px(22), px(26)  # Pfeil der Auswahllisten: ein kleiner Winkel nach unten
        pixels = canvas(w, h, FIELD)
        py, x = np.mgrid[:h, :w] + 0.5
        slope = np.abs(py - h / 2 - px(2) + np.abs(x - w / 2 + px(2)))
        paint(pixels, np.clip(1.6 * self.scale - slope, 0, 1) * (np.abs(x - w / 2 + px(2)) < px(5)), MUTED)
        st.element_create("Pfeil", "image", self.keep("pfeil", picture(pixels)), sticky="", padding=0)
        for where, behind in (("", BG), ("Card.", CARD)):
            calm = self.keep(where + "feld", tile(size, r, FIELD, behind, LINE))
            busy = self.keep(where + "feldan", tile(size, r, FIELD, behind, ACCENT))
            part = where.replace(".", "") + "Feld"
            st.element_create(part, "image", calm, ("focus", busy), **self.slices(r) | {"padding": (1, 1, px(4), 1)})
            inner = [("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]
            st.layout(where + "Field.TEntry", [(part, {"sticky": "nsew", "children": inner})])
            inner = [("Pfeil", {"side": "right", "sticky": "ns"}),
                     ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]
            st.layout(where + "Field.TCombobox", [(part, {"sticky": "nsew", "children": inner})])
            for kind in ("TEntry", "TCombobox"):
                name = f"{where}Field.{kind}"
                st.configure(name, foreground=TEXT, insertcolor=TEXT, padding=(px(9), px(4)), fieldbackground=FIELD, background=FIELD,
                             selectbackground=PICK, selectforeground=TEXT)
                st.map(name, foreground=[("readonly", TEXT)], fieldbackground=[("readonly", FIELD)], background=[("active", FIELD)],
                       selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)])
        for k, v in (("background", CARD), ("foreground", TEXT), ("selectBackground", PICK), ("selectForeground", TEXT),
                     ("borderWidth", 0), ("highlightThickness", 0), ("font", FONT)):
            self.root.option_add(f"*TCombobox*Listbox.{k}", v)

    def table(self, st, px):
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
        st.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, font=FONT, rowheight=px(29), borderwidth=0)
        st.map("Treeview", background=[("selected", PICK)], foreground=[("selected", TEXT)])
        st.layout("Treeview.Heading", [("Treeheading.cell", {"sticky": "nsew"}), ("Treeheading.padding", {"sticky": "nsew", "children": [
            ("Treeheading.text", {"sticky": "ew"})]})])
        st.configure("Treeview.Heading", background=CARD, foreground=MUTED, font=SMALL, relief="flat", borderwidth=0, padding=(px(6), px(5)))
        st.map("Treeview.Heading", background=[("active", CARD)])

    def bar(self, st, px):
        w = px(10)
        thumbs = []
        for i, color in enumerate((HOVER, MUTED)):
            pixels = canvas(w, w * 3, CARD)
            paint(pixels, box(pixels.shape, 2, 0, w - 4, w * 3, (w - 4) / 2), color)
            thumbs.append(self.keep(f"griff{i}", picture(pixels)))
        st.element_create("Slim.thumb", "image", thumbs[0], ("active", thumbs[1]), border=(0, w), sticky="ns")
        st.layout("Slim.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Slim.thumb", {"expand": 1, "sticky": "nsew"})]})])
        st.configure("Slim.Vertical.TScrollbar", troughcolor=CARD, background=CARD, bordercolor=CARD, lightcolor=CARD, darkcolor=CARD,
                     borderwidth=0, relief="flat", width=w)

    def ticks(self):
        """Kaestchen ohne und mit Haken."""
        if "haken" not in self.images:
            n, out = round(20 * self.scale), []
            for on in (False, True):
                pixels = canvas(n, n, CARD)
                paint(pixels, box(pixels.shape, 0, 0, n, n, n * 0.28), ACCENT if on else HOVER)
                if not on:
                    paint(pixels, box(pixels.shape, 1.5, 1.5, n - 3, n - 3, n * 0.22), FIELD)
                else:
                    y, x = (np.mgrid[:n, :n] + 0.5) / n
                    for (ax, ay), (bx, by) in (((0.27, 0.52), (0.43, 0.68)), ((0.43, 0.68), (0.74, 0.34))):  # zwei Striche
                        t = np.clip(((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2), 0, 1)
                        paint(pixels, np.clip(1.5 - np.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)) * n, 0, 1), INK)
                out.append(picture(pixels))
            self.keep("haken", out)
        return self.images["haken"]

    def switch_frames(self):
        """Bilder des Schalters von aus bis an."""
        if "schalter" not in self.images:
            w, h, out = round(44 * self.scale), round(24 * self.scale), []
            for i in range(7):
                t = i / 6
                t = t * t * (3 - 2 * t)
                pixels = canvas(w, h, CARD)
                paint(pixels, box(pixels.shape, 0, 0, w, h, h / 2), blend(HOVER, ACCENT, t))
                r = h / 2 - 3 * self.scale
                paint(pixels, oval(pixels.shape, h / 2 + t * (w - h), h / 2, r, r), blend("#c3ccd6", "#ffffff", t))
                out.append(picture(pixels))
            self.keep("schalter", out)
        return self.images["schalter"]


# ---------------------------------------------------------------- Sprache
class Speaking:
    """Zeigt seinen Text in der eingestellten Sprache. Der uebrige Code setzt und liest nur den deutschen."""
    german, context = "", ""

    def __init__(self, parent, **kw):
        super().__init__(parent, **self.spoken(kw))

    def spoken(self, kw):
        if "text" in kw:
            self.german = kw["text"]
            kw = {**kw, "text": tr(self.german, self.context)}
        return kw

    def configure(self, cnf=None, **kw):
        return super().configure(**self.spoken({**cnf, **kw})) if isinstance(cnf, dict) else super().configure(cnf, **self.spoken(kw))
    config = configure

    def cget(self, key):
        return self.german if key == "text" else super().cget(key)
    __getitem__ = cget

    def relabel(self):
        self.configure(text=self.german)


class Label(Speaking, tk.Label):
    pass


class Button(Speaking, ttk.Button):
    pass


class Action(Button):
    """Knopf, der etwas tut. Der fuehrt manchmal ein anderes Wort als die Seite oder Stufe, die auf Deutsch genauso heisst."""
    context = "Knopf"


class Table(ttk.Treeview):
    def __init__(self, parent, cols, **kw):
        super().__init__(parent, columns=[c[0] for c in cols], show="headings", selectmode="browse", **kw)
        self.cols = cols
        for key, _, width, left in cols:
            self.column(key, width=width, minwidth=20, anchor="w" if left else "center")
        self.relabel()

    def relabel(self):
        for key, text, _, left in self.cols:
            self.heading(key, text=tr(text), anchor="w" if left else "center")


class Choice(ttk.Combobox):
    """Auswahlliste mit festen Eintraegen: get() und set() nehmen die deutschen. Wird sie leer angelegt, gehoeren die Eintraege
    dem Spieler, zum Beispiel seine Bauplaene, und bleiben, wie sie sind."""

    def __init__(self, parent, values=(), **kw):
        self.names, self.shown = list(values), {}
        super().__init__(parent, **kw)
        self.relabel()

    def get(self):
        text = super().get()
        return self.shown.get(text, text)

    def set(self, value):
        super().set(tr(value) if value in self.names else value)

    def relabel(self):
        if self.names:
            now, self.shown = self.get(), {tr(n): n for n in self.names}
            self["values"] = list(self.shown)
            self.set(now)


def relabel(widget):
    """Nach dem Umschalten der Sprache: beschriftet alles neu. Die Bedienelemente bleiben dabei samt ihrem Zustand stehen."""
    if hasattr(widget, "relabel"):
        widget.relabel()
    for child in widget.winfo_children():
        relabel(child)


# ---------------------------------------------------------------- Bausteine
class Switch(tk.Label):
    def __init__(self, parent, look, command):
        self.frames, self.at, self.value, self.command = look.switch_frames(), 0, False, command
        super().__init__(parent, image=self.frames[0], bg=parent["bg"], bd=0, cursor="hand2")
        self.bind("<Button-1>", lambda e: self.toggle())

    def toggle(self):
        self.set(not self.value)

    def set(self, value):
        if value != self.value:
            self.value = value
            self.slide()
            self.command(value)

    def slide(self):
        goal = len(self.frames) - 1 if self.value else 0
        if self.at != goal:
            self.at += 1 if goal > self.at else -1
            self.config(image=self.frames[self.at])
            self.after(14, self.slide)


class Tick(tk.Frame):
    """Kaestchen mit Text daneben."""

    def __init__(self, parent, look, text):
        super().__init__(parent, bg=parent["bg"], cursor="hand2")
        self.pictures, self.value = look.ticks(), False
        self.box = tk.Label(self, image=self.pictures[0], bg=self["bg"], bd=0)
        self.box.pack(side="left")
        name = label(self, text)
        name.pack(side="left", padx=(8, 0))
        for w in (self, self.box, name):
            w.bind("<Button-1>", self.toggle)

    def toggle(self, _=None):
        self.value = not self.value
        self.box.config(image=self.pictures[self.value])

    def get(self):
        return self.value


class Hinted(ttk.Entry):
    """Eingabefeld, in dem steht, wofuer es da ist, solange es leer ist."""

    def __init__(self, parent, hint, width):
        super().__init__(parent, width=width, font=FONT, style="Field.TEntry")
        self.hint = label(self, hint, SMALL, blend(FIELD, MUTED, 0.75), background=FIELD, cursor="xterm")
        self.hint.bind("<Button-1>", lambda e: self.focus_set())
        self.bind("<KeyRelease>", lambda e: self.show_hint(), add="+")
        self.bind("<FocusIn>", lambda e: self.hint.place_forget())
        self.bind("<FocusOut>", lambda e: self.show_hint())
        self.show_hint()

    def show_hint(self):
        if self.get() or self.focus_displayof() is self:
            self.hint.place_forget()
        else:
            self.hint.place(x=11, rely=0.5, anchor="w")

    def clear(self):
        self.delete(0, "end")
        self.show_hint()


class Segments(ttk.Frame):
    """Mehrere Stufen nebeneinander, eine davon ist gewaehlt."""

    def __init__(self, parent, names, command):
        super().__init__(parent, style="Track.TFrame", padding=3)
        self.command, self.chosen = command, names[0]
        self.buttons = {}
        for name in names:
            b = Button(self, text=name, style="Seg.TButton", cursor="hand2", takefocus=0, command=lambda n=name: self.command(n))
            b.pack(side="left")
            self.buttons[name] = b
        self.show(names[0])

    def show(self, chosen):
        self.chosen = chosen
        for name, b in self.buttons.items():
            b.config(style="SegOn.TButton" if name == chosen else "Seg.TButton")


class Slider(tk.Frame):
    """Regler zum Ziehen oder Anklicken. Beim Ziehen zeigt er nur an, command(Wert) kommt beim Loslassen. Grau, solange nichts gewaehlt ist."""

    def __init__(self, parent, look, low, high, step, unit, command):
        super().__init__(parent, bg=parent["bg"])
        self.low, self.high, self.step, self.unit, self.command = low, high, step, unit, command
        self.w, self.h, self.value, self.on, self.held = round(260 * look.scale), round(24 * look.scale), low, False, False
        self.edge = self.h / 2  # so weit bleibt die Mitte des Griffs vom Rand weg
        self.text = label(self, "", BOLD, width=6, anchor="e")
        self.text.pack(side="right")
        self.bar = tk.Label(self, bg=self["bg"], bd=0, padx=0, pady=0, cursor="hand2")
        self.bar.pack(side="right")
        self.bar.bind("<Button-1>", self.drag)
        self.bar.bind("<B1-Motion>", self.drag)
        self.bar.bind("<ButtonRelease-1>", self.drop)
        self.show(low)

    def show(self, value, on=False):
        if not self.held:  # wer gerade zieht, wird nicht gestoert
            self.value, self.on = value, on
            self.draw()

    def drag(self, event):
        self.held = self.on = True
        part = min(1, max(0, (event.x - self.edge) / (self.w - 2 * self.edge)))
        self.value = self.low + round(part * (self.high - self.low) / self.step) * self.step
        self.draw()

    def drop(self, _):
        if self.held:
            self.held = False
            self.command(self.value)

    def draw(self):
        w, h, color = self.w, self.h, ACCENT if self.on else MUTED
        x = self.edge + min(1, max(0, (self.value - self.low) / (self.high - self.low))) * (w - 2 * self.edge)
        pixels, thick = canvas(w, h, self["bg"]), h / 4
        paint(pixels, box(pixels.shape, 0, (h - thick) / 2, w, thick, thick / 2), HOVER)
        paint(pixels, box(pixels.shape, 0, (h - thick) / 2, x, thick, thick / 2), color)
        paint(pixels, oval(pixels.shape, x, h / 2, h * 0.38, h * 0.38), "#ffffff" if self.on else "#c3ccd6")
        self.image = picture(pixels)
        self.bar.config(image=self.image)
        self.text.config(text=f"{self.value:.0f} {self.unit}", fg=TEXT if self.on else MUTED)


def label(parent, text="", font=FONT, fg=TEXT, **kw):
    return Label(parent, **{"text": text, "font": font, "fg": fg, "anchor": "w", "bd": 0, "padx": 0,
                               **({} if "background" in kw else {"bg": parent["bg"]}), **kw})


def icon(parent, name, size=13, fg=TEXT):
    return tk.Label(parent, text=ICONS[name], font=(Look.icon_font, size), fg=fg, bg=parent["bg"])


def wrapped(parent, text, font=SMALL, fg=MUTED):
    """Text, der sich an die Breite seines Platzes anpasst."""
    w = label(parent, text, font, fg, justify="left", wraplength=300)

    def fit(_):  # nur im sichtbaren Fenster: ein verstecktes richtet sich nach seinem Inhalt, beide wuerden sich endlos nachlaufen
        if w.winfo_toplevel().state() != "withdrawn" and int(str(w["wraplength"])) != w.winfo_width() > 60:
            w.config(wraplength=w.winfo_width())
    w.bind("<Configure>", fit)
    w.bind("<Map>", fit)
    return w


def button(parent, text, command, main=True, style=None):
    where = "Card." if parent["bg"] == CARD else ""
    return Action(parent, text=text, command=command, cursor="hand2", takefocus=0,
                  style=where + (style or ("Main.TButton" if main else "Soft.TButton")))


def entry(parent, width=24, **kw):
    return ttk.Entry(parent, width=width, font=FONT, style=("Card." if parent["bg"] == CARD else "") + "Field.TEntry", **kw)


def int_entry(parent, value="", width=8):
    check = parent.register(lambda s: s == "" or (s.isdigit() and len(s) < 7))
    e = entry(parent, width, justify="right", validate="key", validatecommand=(check, "%P"))
    e.insert(0, str(value))
    return e


def combo(parent, values, width, **kw):
    return Choice(parent, values, width=width, font=FONT, style=("Card." if parent["bg"] == CARD else "") + "Field.TCombobox", **kw)


def number(field, name):
    if not field.get():
        raise TrainerError(f"{name}: bitte eine ganze Zahl eingeben")
    return int(field.get())


def fill(field, value):
    field.delete(0, "end")
    field.insert(0, str(value))


def card(parent, title="", **pack):
    """Karte mit runden Ecken, liefert die Flaeche darin."""
    if title:
        label(parent, title, TINY, MUTED).pack(fill="x", padx=4, pady=(10, 4))
    outside = ttk.Frame(parent, style="Card.TFrame", padding=(4, 5))
    outside.pack(**{"fill": "x", "pady": (0, 4), **pack})
    inside = tk.Frame(outside, bg=CARD)
    inside.pack(fill="both", expand=True)
    return inside


def table(parent, cols, height, **kw):
    """Tabelle mit Bildlaufleiste. cols = [(Schluessel, Ueberschrift, Breite, links)]"""
    tree = Table(parent, cols, height=height, **kw)
    scroll = ttk.Scrollbar(parent, command=tree.yview, style="Slim.Vertical.TScrollbar")
    tree.config(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y", pady=4)
    tree.pack(side="left", fill="both", expand=True, padx=(6, 2), pady=(2, 4))
    return tree


class SearchBox(ttk.Combobox):
    """Auswahlliste, die beim Tippen filtert. options = [(Anzeige, Wert)]"""

    def __init__(self, parent, width=30):
        super().__init__(parent, width=width, font=FONT, style="Card.Field.TCombobox")
        self.options = self.german = []
        self.bind("<KeyRelease>", self.filter)

    def set_options(self, options):
        self.german = options
        self.options = [(tr(shown), value) for shown, value in options]
        self["values"] = [o[0] for o in self.options]

    def relabel(self):
        value = self.exact()
        self.set_options(self.german)
        if value is not None:
            self.select(value)

    def filter(self, event):
        if event.keysym not in ("Up", "Down", "Return", "Escape", "Tab"):
            text = self.get().lower()
            self["values"] = [o[0] for o in self.options if text in o[0].lower()]

    def exact(self):
        """Wert, wenn genau ein Eintrag der Liste dasteht, sonst None."""
        text = self.get().strip().lower()
        return next((value for shown, value in self.options if shown.lower() == text), None)

    def value(self, name):
        text = self.get().strip().lower()
        if not text:
            return None
        if self.exact() is not None:
            return self.exact()
        hits = [o for o in self.options if text in o[0].lower()]
        if len(hits) == 1:
            self.set(hits[0][0])
            return hits[0][1]
        raise TrainerError(f"{name}: „{self.get()}“ bitte aus der Liste wählen")

    def select(self, value):
        self.set(next((o[0] for o in self.options if o[1] == value), ""))


class PalBox(SearchBox):
    """Wie SearchBox, aber mit eigener Liste, die neben jedem Namen ein Bild zeigt. Die eingebaute von Tk kann nur Text."""
    ROWS = 10

    def __init__(self, parent, look, icons, width=30):
        super().__init__(parent, width)
        self.icons, self.edge, self.line = icons, round(32 * look.scale), round(38 * look.scale)
        self.hits, self.shown, self.before = [], {}, ""
        look.st.configure("Pals.Treeview", rowheight=self.line, indent=0)
        look.st.layout("Pals.Treeview.Item", [("Treeitem.padding", {"sticky": "nsew", "children": [
            ("Treeitem.image", {"side": "left", "sticky": ""}), ("Treeitem.text", {"side": "left", "sticky": ""})]})])
        self.pop = ttk.Frame(self.winfo_toplevel(), style="Pop.TFrame", padding=6)
        self.tree = ttk.Treeview(self.pop, show="tree", style="Pals.Treeview", selectmode="browse", takefocus=0, cursor="hand2")
        self.bar = ttk.Scrollbar(self.pop, command=self.tree.yview, style="Slim.Vertical.TScrollbar")
        self.tree.config(yscrollcommand=self.scrolled)
        self.bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Motion>", lambda e: self.mark(self.tree.identify_row(e.y), False))
        self.tree.bind("<ButtonRelease-1>", lambda e: self.take(self.tree.identify_row(e.y)))
        self.bind("<Button-1>", self.press)
        self.bind("<KeyPress>", lambda e: setattr(self, "before", self.get()))
        for key, step in (("Up", -1), ("Down", 1), ("Prior", 1 - self.ROWS), ("Next", self.ROWS - 1)):
            self.bind(f"<{key}>", lambda e, step=step: self.step(step))
        self.bind("<Return>", lambda e: self.is_open() and self.take(self.tree.focus()))
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<Unmap>", lambda e: self.close())
        self.bind("<FocusOut>", lambda e: self.after_idle(self.left))
        self.winfo_toplevel().bind("<Button-1>", lambda e: self.inside(e.widget) or self.close(), add="+")

    # ---------- Auf und zu
    def is_open(self):
        return bool(self.pop.winfo_manager())

    def open(self, options):
        """Zeigt die Liste unter dem Feld, markiert ist der gewaehlte Pal oder der erste Treffer."""
        if not options:
            return self.close()
        if options != self.hits:
            self.hits, self.shown = options, {}
            self.tree.delete(*self.tree.get_children())
            for i, (name, _) in enumerate(options):
                self.tree.insert("", "end", iid=str(i), text="  " + name)
        rows = min(len(options), self.ROWS)
        self.tree.config(height=rows)
        self.pop.place(in_=self, relx=0, rely=1.0, y=4, relwidth=1.0, height=rows * self.line + 14)
        self.pop.lift()
        self.pop.update_idletasks()
        picked = self.exact()
        self.mark(str(next((i for i, o in enumerate(options) if o[1] == picked), 0)))
        self.paint()

    def close(self):
        self.pop.place_forget()

    def inside(self, widget):
        return str(widget) == str(self) or str(widget).startswith(str(self.pop))

    def left(self):
        if self.winfo_exists() and not self.inside(self.tk.call("focus")):
            self.close()

    # ---------- Bedienung
    def press(self, event):
        if "textarea" in self.identify(event.x, event.y):
            return None  # nur den Cursor setzen
        self.focus_set()
        self.close() if self.is_open() else self.open(self.options)
        return "break"

    def filter(self, event):
        super().filter(event)
        if event.keysym not in ("Up", "Down", "Return", "Escape", "Tab") and self.get() != self.before:
            text = self.get().lower()
            self.open([o for o in self.options if text in o[0].lower()])

    def step(self, by):
        if self.is_open():
            self.mark(str(min(len(self.hits) - 1, max(0, int(self.tree.focus() or 0) + by))))
        else:
            self.open(self.options)
        return "break"

    def mark(self, row, scroll=True):
        if row and (row,) != self.tree.selection():
            self.tree.selection_set(row)
            self.tree.focus(row)
        if row and scroll:
            self.tree.see(row)

    def take(self, row):
        if row:
            self.set(self.hits[int(row)][0])
            self.icursor("end")
            self.close()
            self.focus_set()
            self.event_generate("<<ComboboxSelected>>")

    # ---------- Bilder
    def scrolled(self, first, last):
        self.bar.set(first, last)
        self.paint()

    def visible(self):
        """Nummern der Zeilen, die man gerade sieht."""
        first = round(self.tree.yview()[0] * len(self.hits))
        return range(first, min(first + self.ROWS + 1, len(self.hits))) if self.is_open() else ()

    def paint(self):
        """Bilder erst laden, wenn ihre Zeile zu sehen ist: so geht die Liste sofort auf."""
        for i in self.visible():
            image = self.icons.get(self.hits[i][1], self.edge)
            if self.shown.get(i) != image:
                self.shown[i] = image
                self.tree.item(str(i), image=image)


class SearchList(tk.Frame):
    """Tabelle mit Suchfeld und Auswahl der Art. rows = [(Schluessel, Art, Werte)]"""
    LIMIT = 300  # mehr Zeilen auf einmal machen das Tippen zaeh

    def __init__(self, parent, cols, kinds, command, height=11):
        super().__init__(parent, bg=BG)
        self.rows, self.shown = [], None
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self.text = Hinted(bar, "Suchen …", 28)
        self.text.pack(side="left")
        self.kind = combo(bar, ("Alle", *kinds), 16, state="readonly")
        self.kind.set("Alle")
        self.kind.pack(side="left", padx=8)
        self.count = label(bar, "", SMALL, MUTED)
        self.count.pack(side="right")
        self.text.bind("<KeyRelease>", lambda e: self.show(), add="+")
        self.kind.bind("<<ComboboxSelected>>", lambda e: self.show())
        self.tree = table(card(self, fill="both", expand=True), [(key, key, width, i == 0) for i, (key, width) in enumerate(cols)], height)
        self.tree.bind("<Double-1>", lambda e: self.tree.identify_row(e.y) and command())

    def relabel(self):
        self.shown = None
        self.show()

    def set_rows(self, rows):
        self.rows = rows
        self.show()

    def show(self):
        words, kind = self.text.get().lower().split(), self.kind.get()
        hits = [r for r in self.rows if kind in ("Alle", r[1]) and all(w in r[2][0].lower() for w in words)]
        if words:  # genaue Treffer zuerst, dann Woerter, die so anfangen
            text = " ".join(words)
            hits.sort(key=lambda r: (r[2][0].lower() != text, not r[2][0].lower().startswith(text)))
        self.count.config(text=f"{len(hits)} Einträge" if len(hits) <= self.LIMIT else f"{self.LIMIT} von {len(hits)}, Suche verfeinern")
        shown = hits[:self.LIMIT]
        if shown == self.shown:
            return
        old, top, same = self.tree.selection(), self.tree.yview()[0], self.shown and len(self.shown) == len(shown)
        self.shown = shown
        self.tree.delete(*self.tree.get_children())
        for key, _, values in shown:
            self.tree.insert("", "end", iid=key, values=(values[0], *map(tr, values[1:])))  # vorn steht ein Name aus dem Spiel
        keep = [k for k in old if self.tree.exists(k)] or self.tree.get_children()[:1]
        if keep:
            self.tree.selection_set(keep[0])
        if same:
            self.tree.yview_moveto(top)

    def picked(self, what):
        pick = self.tree.selection()
        if not pick:
            raise TrainerError(f"Bitte erst {what} in der Liste auswählen")
        return pick[0]
