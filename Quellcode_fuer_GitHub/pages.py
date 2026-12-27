"""Die Seiten des Trainers: was auf ihnen steht und was ihre Knoepfe tun. Die Kreativ-Seiten stehen in creative.py.

Der Rahmen (Fenster, Suche, Zeilen mit Schaltern und Stufen, Meldungen, Auftraege) kommt aus App in trainer.py.
"""
import random
import time
import tkinter as tk
from tkinter import ttk

import lang
from aim import AimBot
from blade import Blade
from buffs import Feast, give
from build import BUILD_FEATURES
from creative import Creative
from dodge import AutoDodge
from extras import SHOWS
from extras_page import Extras
from features import (Ammo, Camera, Catch, Climb, Clock, Comfort, Deathless, Durability, Experience, FastReload, FieldOfView, FreezeWild, Fresh, GodMode,
                      Gravity, Hardship, Hatching, Jump, Loot, NoDecay, NoHunger, NoRaid, NoSpread, PalFood, Ranch, Regrow, Sanity, SpawnRate, Speed,
                      Stamina, Weight, WorkRate)
from fishing import Bait, EndlessBait, Fishing
from freecam import RANGE, FreeCam
from fun import BulletTime, Counter, Mood, Size
from game import ITEM_KINDS, MAX_SOULS, MAX_STARS, RELICS, TrainerError
from gather import Chests, Magnet
from icons import Icons
from lang import tr
from mounts import Gallop, Guardian, Tireless
from paths import VERSION
from plants import NoGrass
from powers import POWERS
from profiles import PROFILES
from rules import (RULES, Breeding, Builder, Camps, CampSize, Clinic, Condense, Crops, Diligent, Eager, Hatchling, Haul, Healing, Hurl, Lucky,
                   NightShift, NoHold, Points, Predators, Punch, Refill, Shield, Sneak, Stacking, Stun, Surgery, Swift, Trade, Trust, Weakspot)
from shuffle import Shuffle, Visitor
from weather import Weather
from widgets import (ACCENT, BAD, BG, CARD, FONT, MUTED, SIDE, SMALL, TITLE, Button, PalBox, SearchBox, SearchList, Segments, Switch, Tick, button, card, entry, fill,
                     int_entry, label, number, table, wrapped)
from xray import XRay

FEATURES = (GodMode, NoHunger, Comfort, Stamina, Speed, Jump, Camera, FreeCam, AutoDodge, Counter, BulletTime, AimBot, Catch, Ammo,
            FastReload, NoSpread, Durability, Blade, Mood, Size, FreezeWild, Shuffle, Visitor, SpawnRate, Fishing, Bait, EndlessBait, Magnet,
            Chests, Loot, Weight, Experience, Clock, Weather, Sanity, PalFood, NoDecay, NoRaid, WorkRate, Hatching, FieldOfView, XRay, Gravity, Climb,
            Hardship, Deathless, Fresh, Ranch, Regrow, Gallop, Tireless, Guardian, *RULES, Feast, *BUILD_FEATURES, NoGrass,
            *POWERS, *SHOWS)


class Pages(Creative, Extras):
    def contents(self):
        """(Bereich, Zeichen, Farbe, ((Seite, Funktion, die sie aufbaut), ...))"""
        return (
            ("Übersicht", "home", ACCENT, (("Übersicht", self.tab_home),)),
            ("Spieler", "player", "#6cb8ff", (("Überleben", self.tab_player), ("Bewegung", self.tab_moves), ("Werte", self.tab_progress),
                                              ("Totems", self.tab_relics), ("Kamera", self.tab_camera))),
            ("Kampf", "fight", "#ff8d7a", (("Ausweichen", self.tab_dodge), ("Zielen & Fangen", self.tab_aim), ("Waffen", self.tab_weapons),
                                               ("Nahkampf", self.tab_melee))),
            ("Pals", "paw", "#f4c95d", (("Meine Pals", self.tab_pals), ("Pal erzeugen", self.tab_spawn), ("In der Nähe", self.tab_wild),
                                        ("Verhalten & Nester", self.tab_nature), ("Team", self.tab_team), ("Reiten", self.tab_riding),
                                        ("Eier & Zucht", self.tab_breeding))),
            ("Sammeln", "bag", "#8edb7c", (("Angeln", self.tab_fishing), ("Beute", self.tab_loot), ("Gegenstände", self.tab_items))),
            ("Basis", "base", "#ef9bd0", (("Größe & Schutz", self.tab_base), ("Arbeiter", self.tab_workers), ("Essen & Buffs", self.tab_food),
                                           ("Farm & Vorräte", self.tab_farm))),
            ("Kreativ", "art", "#ffa657", (("Bauen", self.tab_build), ("Bauwerke", self.tab_works), ("Figuren", self.tab_people), ("Kräfte", self.tab_powers),
                                           ("Angriffe", self.tab_attacks), ("Spaß", self.tab_fun), ("Spiele", self.tab_games), ("Show", self.tab_show))),
            ("Welt", "world", "#b79cff", (("Himmel & Regeln", self.tab_world), ("Teleport", self.tab_travel))))

    def then(self, load):
        """Fuer do(): Meldung zeigen und danach die Liste der Seite neu laden."""
        return lambda text: (self.say(text), load())

    def bar(self, page):
        """Reihe fuer Knoepfe unter einer Karte."""
        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", pady=(8, 0))
        return row

    # ---------- Übersicht, Spieler ----------
    def tab_home(self, page):
        top = tk.Frame(page, bg=BG)
        top.pack(fill="x")
        self.tiles = {}
        for i, (key, title) in enumerate((("me", "Deine Figur"), ("time", "Uhrzeit im Spiel"), ("weapon", "In der Hand"))):
            top.columnconfigure(i, weight=1, uniform="kachel")
            outside = ttk.Frame(top, style="Card.TFrame", padding=(16, 7))
            outside.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 5, 0 if i == 2 else 5))
            box = tk.Frame(outside, bg=CARD)
            box.pack(fill="both", expand=True)
            label(box, title, SMALL, MUTED).pack(fill="x")
            big, small = label(box, "–", TITLE), label(box, "", SMALL, MUTED)
            big.pack(fill="x")
            small.pack(fill="x")
            self.tiles[key] = big, small
        box = card(page, "Gerade aktiv")
        self.chips = tk.Text(box, height=6, bg=CARD, bd=0, highlightthickness=0, cursor="arrow", wrap="char", padx=8, pady=4, font=FONT,
                             fg=MUTED, state="disabled", spacing1=2, spacing3=2)
        self.chips.pack(fill="x")
        box = card(page, "Deine Auswahl")
        side, _ = self.row(box, "autostart", "Automatisch speichern", "Was an ist, ist beim nächsten Start wieder an, außer Fliegen, freier Kamera, Tempo der Welt, Spielen und Show")
        auto = Switch(side, self.look, self.keep_all)
        if self.settings.get("autostart", True):
            auto.value, auto.at = True, len(auto.frames) - 1
            auto.config(image=auto.frames[-1])
        auto.pack()
        side, _ = self.row(box, "favorit", "Favoriten", "Eine Zusammenstellung, die du mit einem Klick wieder einschaltest, mit allen Stufen")
        button(side, "Einschalten", self.recall).pack(side="right")
        button(side, "Merken", self.remember, main=False).pack(side="right", padx=6)
        side, _ = self.row(box, "sprache", "Sprache / Language", "Gilt sofort. Namen aus dem Spiel bleiben in der Sprache des Spiels")
        self.tongue = Segments(side, list(lang.NAMES), lambda name: (self.tongue.show(name), self.speak(lang.NAMES[name])))
        self.tongue.show(next(n for n, code in lang.NAMES.items() if code == lang.now))
        self.tongue.pack()
        side, _ = self.row(box, "diagnose", "Diagnose", f"Bericht für die Fehlersuche, ohne persönliche Daten. Trainer {VERSION}")
        button(side, "Bericht speichern", self.diagnose, main=False).pack()
        self.note(page, "Oben rechts kannst du jede Funktion suchen. Ein Klick unter „Gerade aktiv“ schaltet sie aus.")

    def keep_all(self, on):
        if self.save("autostart", on):
            self.say("Deine Auswahl wird ab jetzt gespeichert" if on else "Beim nächsten Start ist alles aus")
        self.keep()

    def show_active(self):
        """Uebersicht und Zahlen in der Leiste, nur wenn sich etwas geaendert hat."""
        now = self.chosen()
        if now == self.active:
            return
        self.active = now
        self.keep()
        counts = {}
        for text in now:
            tab = next(t for _, _, t, k in self.entries if k == text.partition("=")[0])
            counts[self.tabs[tab]["area"]] = counts.get(self.tabs[tab]["area"], 0) + 1
        for area, w in self.areas.items():
            w["many"].config(text=counts.get(area, ""))
        self.count.config(text=f"{len(now)} aktiv" if now else "")
        self.all_off.config(fg=MUTED if now else SIDE)
        self.chips.config(state="normal")
        for w in self.chips.winfo_children():
            w.destroy()
        self.chips.delete("1.0", "end")
        for text in now:
            key, _, value = text.partition("=")
            chip = Button(self.chips, text=f"{self.trainer.features[key].label}{': ' + value if value else ''}   ×", style="Chip.TButton",
                          cursor="hand2", takefocus=0, command=lambda key=key: self.turn_off(key))
            self.chips.window_create("end", window=chip, padx=3, pady=3)
        if not now:
            self.chips.insert("end", tr("Noch nichts eingeschaltet. Such dir links einen Bereich aus."))
        self.chips.config(state="disabled")

    def tab_player(self, page):
        self.rows(page, "Schutz", GodMode, NoHunger, Comfort, Healing, Shield)
        self.rows(page, "Schwierigkeit", Hardship, Deathless)

    def tab_moves(self, page):
        self.rows(page, "Ausdauer", Stamina, Refill, Swift)
        self.rows(page, "Tempo und Sprung", Speed, Climb, Jump, Gravity)

    def tab_progress(self, page):
        self.progress = {}
        box = card(page, "Level und Punkte")
        for key, name, hint, job in (
                ("level", "Level", "Beim Hochsetzen vergibt das Spiel die Punkte selbst", lambda g, p, n: g.set_level(p, n)),
                ("status", "Freie Statuspunkte", "Zum Verteilen im Inventar", lambda g, p, n: g.set_status_points(p, n)),
                ("tech", "Technologiepunkte", "Für den Technologiebaum", lambda g, p, n: g.set_tech_points(p, n)),
                ("ancient", "Antike Technologiepunkte", "Gibt es sonst nur von Bossen", lambda g, p, n: g.set_tech_points(p, n, ancient=True))):
            side, now = self.row(box, key, name, hint)
            self.progress[key] = now, hint
            value = int_entry(side)
            apply = lambda e=None, value=value, name=name, job=job: self.do(lambda n=number(value, name): lambda g, p: job(g, p, n))
            button(side, "Setzen", lambda apply=apply: self.guard(apply)).pack(side="right")
            value.pack(side="right", padx=8)
            value.bind("<Return>", lambda e, apply=apply: self.guard(apply))
        self.rows(page, "Bei jedem Aufstieg", Points)
        self.note(page, "Level und Punkte oben werden einmal geschrieben und danach nicht festgehalten.")

    def tab_relics(self, page):
        grid = card(page, "Gesammelte Totems pro Sorte")
        self.relics = []
        for i, name in enumerate(RELICS):
            r, c = i % 7, i // 7 * 2
            label(grid, name, FONT).grid(row=r, column=c, sticky="w", padx=(14, 8), pady=5)
            e = int_entry(grid, 0, 6)
            e.grid(row=r, column=c + 1, padx=(0, 16), pady=5)
            self.relics.append(e)
        grid.columnconfigure((0, 2), weight=1)
        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", pady=12)
        button(row, "Alle setzen", lambda: self.do(
            lambda: (lambda v: lambda g, p: g.set_relics(p, v))([number(e, n) for e, n in zip(self.relics, RELICS)]))).pack(side="left")
        button(row, "Aktuelle Werte laden", self.load_relics, main=False).pack(side="left", padx=8)
        self.note(page, "Einlösen an der Statue der Kraft.")

    def load_relics(self):
        self.do(lambda: lambda g, p: g.relics(p), lambda v: [fill(e, n) for e, n in zip(self.relics, v)])

    def tab_camera(self, page):
        self.rows(page, "Ansicht", Camera, FieldOfView, XRay)
        box = self.rows(page, "Freie Kamera", FreeCam)
        self.key_row(box, "cam_key", "Taste für die freie Kamera", "Schaltet sie im Spiel ein und aus. Zum Ändern anklicken und Taste drücken",
                     0x79, lambda key: None, "Keine")
        self.note(page, "Die Figur bleibt stehen und reagiert so lange nicht auf Tasten, das Auto-Ausweichen läuft aber weiter. Fliegen geht nur, wenn "
                        f"das Spiel vorne ist, also mit F12 den Trainer ausblenden. Die Kamera kommt höchstens {RANGE} m weit von der Figur weg.")

    # ---------- Kampf ----------
    def tab_dodge(self, page):
        self.rows(page, "Angriffen entgehen", AutoDodge)
        self.heavy = wrapped(page, "", fg=BAD)
        self.heavy.pack(fill="x", padx=4, pady=(8, 0))
        self.note(page, "Vanilla: Die Figur tut nur, was du mit den Tasten auch könntest. Sie läuft, sprintet, springt und rollt mit den echten "
                        "Regeln und teilt sich die Ausdauer ein.\n"
                        "Teleport: Sie bleibt stehen, springt im letzten Moment ein paar Meter weiter und danach wieder zurück. Das kostet keine Ausdauer.\n"
                        "Beides: Sie läuft, und wenn das nicht reicht, teleportiert sie sich.\n"
                        "Es wirkt nur zu Fuß, nicht beim Reiten, Klettern, Gleiten oder Schwimmen.")
        self.rows(page, "Dazu noch Spaß", Counter, BulletTime)
        self.note(page, "Konter und Zeitlupe reagieren auf das Ausweichen, allein machen sie nichts.")

    def tab_aim(self, page):
        box = self.rows(page, "Zielen", AimBot)
        self.key_row(box, "aim_key", "Aimbot-Taste", "Zielt nur, solange du sie hältst. Zum Ändern anklicken und Taste drücken", 0x04,
                     lambda key: setattr(self.trainer.features["aim"], "hold", key), "Ohne Taste")
        self.rows(page, "Fangen", Catch)
        self.note(page, "Mit Taste zielt der Aimbot nur, solange du sie hältst, auch ohne rechte Maustaste. Ohne Taste greift er immer, wenn du zielst "
                        "oder schießt. Er nimmt das freie Ziel, das dem Fadenkreuz am nächsten ist, und rechnet Flugzeit und Fallkurve ein. "
                        "Friedliche NPCs lässt er in Ruhe. Neues Ziel: kurz loslassen und neu drücken.")

    def tab_weapons(self, page):
        self.rows(page, "Ausrüstung", Ammo, FastReload, NoSpread, Durability)
        self.rows(page, "Treffer", Weakspot, Sneak, Punch, Stun)
        self.weapon = label(page, "", SMALL, MUTED)
        self.weapon.pack(fill="x", padx=4, pady=8)

    def tab_melee(self, page):
        self.rows(page, "Schwert, Speer und Keule", Blade)
        self.note(page, "Nimm eine Nahkampfwaffe in die Hand und schlag zu. Der erste Schlag holt dich an einen Gegner heran, der bis zu 15 m weit weg ist, "
                        "und jeder weitere kommt aus einer anderen Richtung. Das geht auch bei Gegnern, die bis zu 10 m hoch fliegen.\n"
                        "Die Figur bleibt danach dort stehen, wo der letzte Schlag war. In tiefes Wasser und hinter Wände springt sie nicht. Äxte, Spitzhacken "
                        "und Fackeln schlagen wie gewohnt, und friedliche Menschen lässt der Klingentanz in Ruhe.")

    # ---------- Pals ----------
    def tab_pals(self, page):
        cols = (("name", "Pal", 210, True), ("level", "Level", 60, False), ("stars", "Sterne", 60, False), ("hp", "HP", 60, False),
                ("atk", "Angriff", 60, False), ("def", "Vert.", 60, False), ("work", "Arbeit", 60, False))
        self.tree = table(card(page, fill="both", expand=True), cols, 6)
        self.tree.bind("<<TreeviewSelect>>", self.pick_pal)
        self.pals = {}
        form = card(page, "Ausgewählten Pal bearbeiten")
        self.pal_fields = {}
        for i, (key, text) in enumerate((("stars", f"Sterne (0–{MAX_STARS})"), ("hp", "Seelen HP"), ("atk", "Seelen Angriff"),
                                         ("def", "Seelen Vert."), ("work", "Seelen Arbeit"))):
            label(form, text, SMALL, MUTED).grid(row=0, column=i, padx=(12, 4), pady=(6, 0), sticky="w")
            e = int_entry(form, 0, 7)
            e.grid(row=1, column=i, padx=(12, 4), pady=(3, 9), sticky="w")
            self.pal_fields[key] = e
            form.columnconfigure(i, weight=1)
        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", pady=(6, 0))
        button(row, "Speichern", self.save_pal).pack(side="left")
        button(row, "Alles auf Maximum", self.max_pal, main=False).pack(side="left", padx=8)
        button(row, "Liste neu laden", self.load_pals, main=False).pack(side="left")
        self.delete = button(row, "", lambda: self.guard(self.delete_pal), main=False)
        self.delete.pack(side="right")
        self.ask = wrapped(page, "")  # steht direkt unter dem Knopf und wird beim Loeschen zur Rueckfrage
        self.ask.pack(fill="x", padx=4, pady=(8, 0))
        self.fuse = None
        self.disarm()
        self.perfect_card(page, self.perfect_pal)

    def profile_bar(self, parent, below, picked=None):
        """(Reihe mit den Profilen, Hinweis zum gewaehlten). parent und below sind die Flaechen, auf denen sie liegen."""
        def pick(name):
            bar.show(name)
            hint.config(text=PROFILES[name])
            if picked:
                picked()

        bar, hint = Segments(parent, list(PROFILES), pick), wrapped(below, "")
        hint.config(text=PROFILES[bar.chosen])
        return bar, hint

    def perfect_card(self, page, command):
        """Karte, die den in der Liste gewaehlten Pal nach einem Profil perfekt macht. command(Profil)"""
        box = card(page, "Perfekt machen für …")
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", padx=12, pady=(5, 0))
        button(row, "Perfekt machen", lambda: command(bar.chosen)).pack(side="right")
        bar, hint = self.profile_bar(row, box)
        bar.pack(side="left")
        hint.pack(fill="x", padx=12, pady=(3, 5))

    def load_pals(self):
        self.do(lambda: lambda g, p: g.my_pals(p), self.show_pals)

    def show_pals(self, pals):
        self.disarm()
        old = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.pals = {str(x["par"]): x for x in pals}
        for key, x in self.pals.items():
            self.tree.insert("", "end", iid=key, values=(("★ " if x["spawned"] else "") + x["name"], x["level"], x["stars"], *x["souls"]))
        keep = [k for k in old if k in self.pals] or list(self.pals)[:1]
        if keep:
            self.tree.selection_set(keep[0])

    def pick_pal(self, _=None):
        x = self.pals.get((self.tree.selection() or [""])[0])
        self.disarm()
        if x:
            for e, v in zip(self.pal_fields.values(), (x["stars"], *x["souls"])):
                fill(e, v)

    def selected_pal(self):
        x = self.pals.get((self.tree.selection() or [""])[0])
        if not x:
            raise TrainerError("Bitte erst einen Pal in der Liste auswählen")
        return x

    def disarm(self):
        """Nimmt die Rueckfrage zurueck: nach der Zeit, bei anderer Auswahl, neuer Liste oder nach dem Loeschen."""
        if self.fuse:
            self.root.after_cancel(self.fuse)
        self.armed = self.fuse = None
        self.delete.config(text="Löschen", style="Soft.TButton")
        self.ask.config(text=f"Seelen: 0–{MAX_SOULS} pro Wert.  ★ = vom Trainer erzeugt.  Löschen geht bei allen eigenen Pals und ist endgültig.", fg=MUTED)

    def delete_pal(self):
        """Erster Klick fragt nach genau diesem Pal, zweiter Klick loescht ihn."""
        x = self.selected_pal()
        uid, caught = x["uid"], not x["spawned"]
        asked, since = self.armed or (None, 0)
        if asked != uid:
            self.disarm()
            self.armed = uid, time.monotonic()
            self.fuse = self.root.after(12000, self.disarm)
            self.delete.config(text="Wirklich löschen?", style="Bad.TButton")
            kind = "ein gefangener Pal, nicht vom Trainer erzeugt" if caught else "vom Trainer erzeugt"
            self.ask.config(text=f"{x['name']} (Level {x['level']}) ist {kind}. Für immer löschen? Dann klick noch einmal.", fg=BAD)
        elif time.monotonic() - since > 0.7:  # ein Doppelklick zaehlt nicht als Antwort
            self.disarm()
            self.do(lambda: lambda g, p: g.delete_pal(p, x["par"], uid, caught), self.then(self.load_pals))

    def max_pal(self):
        for e, v in zip(self.pal_fields.values(), (MAX_STARS, *[MAX_SOULS] * 4)):
            fill(e, v)
        self.save_pal()

    def perfect_pal(self, name):
        def make():
            x = self.selected_pal()
            return lambda g, p: g.perfect_pal(p, x["par"], name)
        self.do(make, self.then(self.load_pals))

    def save_pal(self):
        def make():
            x = self.selected_pal()
            stars, *souls = [number(e, "Wert") for e in self.pal_fields.values()]
            return lambda g, p: g.edit_pal(p, x["par"], stars, souls)
        self.do(make, self.then(self.load_pals))

    def tab_spawn(self, page):
        form = card(page, "Welcher Pal?")
        self.spawn, self.icons = {}, Icons()
        self.portrait = label(form)
        self.portrait.grid(row=0, column=0, padx=(12, 0), pady=3)
        label(form, "Pal").grid(row=0, column=1, sticky="w", padx=12)
        self.spawn["species"] = PalBox(form, self.look, self.icons)
        self.spawn["species"].grid(row=0, column=2, sticky="w")
        for event in ("<<ComboboxSelected>>", "<KeyRelease>"):
            self.spawn["species"].bind(event, lambda e: self.fit_profile(), add="+")
        button(form, "Zufall", self.roll_pal, main=False).grid(row=0, column=3, sticky="w", padx=8)
        label(form, "Level").grid(row=0, column=4, sticky="w", padx=(24, 12))
        self.spawn["level"] = int_entry(form, 1)
        self.spawn["level"].grid(row=0, column=5, sticky="w")
        self.show_icons()
        self.root.after(300, self.fetch_icons)

        form = card(page, "Perfekt ins Team")
        self.profile, hint = self.profile_bar(form, form, lambda: self.fit_profile(True))
        self.profile.grid(row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(5, 0))
        hint.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(3, 2))
        self.filled, self.fitted = [""] * 4, None  # was das Profil in die Felder geschrieben hat und fuer welche Art
        for i in range(1, 5):
            r, c = 2 + (i - 1) // 2, (i - 1) % 2
            box = self.spawn[f"p{i}"] = SearchBox(form, 32)
            box.grid(row=r, column=c, sticky="w", padx=(12, 0), pady=5)
        self.maxed = Tick(form, self.look, "Gleich mit 4 Sternen und allen Seelen auf 20")
        self.maxed.grid(row=4, column=0, sticky="w", padx=12, pady=6)
        self.to_base = Tick(form, self.look, "Direkt in die Basis zum Arbeiten")
        self.to_base.grid(row=4, column=1, sticky="w", padx=12, pady=6)
        button(form, "Ins Team holen", self.spawn_pal).grid(row=5, column=0, sticky="w", padx=12, pady=(3, 9))
        label(form, "Talente 100. Ist das Team voll, kommt der Pal in die Palbox", SMALL, MUTED).grid(row=5, column=1, sticky="w", padx=12)

        form = card(page, "Wild in die Welt")
        row = tk.Frame(form, bg=CARD)
        row.pack(fill="x", padx=12, pady=(8, 2))
        button(row, "Vor dich stellen", self.spawn_wild).pack(side="left")
        button(row, "Irgendeinen", self.spawn_random, main=False).pack(side="left", padx=8)
        self.alpha = Tick(row, self.look, "Als Alpha")
        self.alpha.pack(side="left", padx=8)
        self.peaceful = Tick(row, self.look, "Friedlich")
        self.peaceful.pack(side="left", padx=8)
        button(row, "Erzeugte entfernen", lambda: self.do(lambda: lambda g, p: g.tidy(p)), main=False).pack(side="right")
        wrapped(form, "Zum Kämpfen oder Fangen, mit zufälligen Talenten. Es zählen nur Pal und Level von oben, „Irgendeinen“ nimmt nur das Level. "
                      "Wer weit weg ist, verschwindet beim nächsten Mal, der Rest spätestens beim Beenden des Trainers.").pack(fill="x", padx=12, pady=(4, 8))

    def follow(self):
        """[(Feld, folgt noch dem Profil)] der vier Eigenschaften."""
        boxes = [self.spawn[f"p{i}"] for i in range(1, 5)]
        return [(b, b.get() == text) for b, text in zip(boxes, self.filled)]

    @staticmethod
    def merged(own, ids):
        """Vier Eigenschaften: own = eigene Wahl je Feld als (Wert,), sonst None, dann gilt die des Profils. Doppelt gibt es keine."""
        taken = [o[0] for o in own if o]
        return [o[0] if o else None if i in taken else i for o, i in zip(own, [*ids, *[None] * 4])]

    def fit_profile(self, again=False):
        """Holt die Eigenschaften des Profils fuer die gewaehlte Art. again: auch in Felder, die der Nutzer selbst geaendert hat."""
        pid, name = self.spawn["species"].exact() or "", self.profile.chosen
        self.show_icons()
        if self.spawn["p1"].options and (again or pid != self.fitted):
            self.fitted = pid
            self.do(lambda: lambda g, p: g.profile(name, pid), lambda ids: self.fill_passives(ids, again))

    def fill_passives(self, ids, again):
        fields = [(b, again or free) for b, free in self.follow()]
        new = self.merged([None if free else (b.exact(),) for b, free in fields], ids)
        for i, (b, free) in enumerate(fields):
            if free:
                b.select(new[i])
                self.filled[i] = b.get()

    def picked_species(self):
        pid = self.spawn["species"].value("Pal")
        if not pid:
            raise TrainerError("Bitte einen Pal auswählen")
        return pid

    def spawn_pal(self):
        def make():
            pid = self.picked_species()
            level = number(self.spawn["level"], "Level")
            own = [None if free else (b.value(f"Eigenschaft {i}"),) for i, (b, free) in enumerate(self.follow(), 1)]
            maxed, name, base = self.maxed.get(), self.profile.chosen, self.to_base.get()
            return lambda g, p: g.spawn_pal(p, pid, level, [v for v in self.merged(own, g.profile(name, pid)) if v], maxed, base)
        self.do(make)
        self.fit_profile()  # value() hat einen halb getippten Namen vielleicht gerade ergaenzt

    def spawn_wild(self):
        def make():
            pid = self.picked_species()
            level, alpha, calm = number(self.spawn["level"], "Level"), self.alpha.get(), self.peaceful.get()
            return lambda g, p: g.spawn_wild(p, pid, level, alpha, calm=calm)
        self.do(make)

    def spawn_random(self):
        def make():
            level, alpha, calm = number(self.spawn["level"], "Level"), self.alpha.get(), self.peaceful.get()
            return lambda g, p: g.spawn_random(p, level, alpha, calm=calm)
        self.do(make)

    def roll_pal(self):
        species = self.spawn["species"]
        if species.options:
            species.set(random.choice(species.options)[0])
            self.fit_profile()

    def show_icons(self, found=None):
        """Bild des gewaehlten Pals und die Bilder der offenen Liste. found: gerade geholte."""
        self.icons.add(found or {})
        species = self.spawn["species"]
        self.portrait.config(image=self.icons.get(species.exact(), round(64 * self.look.scale)))
        species.paint()

    def fetch_icons(self):
        """Holt fehlende Bilder nach und nach, aber nur solange die Seite offen ist: dann stoert es nicht beim Spielen."""
        t, species, g, p = self.trainer, self.spawn["species"], self.trainer.game, self.trainer.player
        is_open = lambda: self.visible and self.tab == "Pal erzeugen" and t.player is p and not t.stopping.is_set()
        if g and p and not t.fresh and is_open():
            seen = [species.exact(), *(species.hits[i][1] for i in species.visible()), *(pid for _, pid in species.options)]
            self.icons.collect(g, p, seen, is_open, lambda found: t.results.put((self.show_icons, found, None)), self.log_error)
        self.root.after(300, self.fetch_icons)

    def fill_lists(self, db):
        self.spawn["species"].set_options(db["species"])
        for i in range(1, 5):
            self.spawn[f"p{i}"].set_options(db["passives"])
        self.fit_profile(True)

    def tab_wild(self, page):
        cols = (("name", "Pal", 170, True), ("level", "Level", 50, False), ("dist", "Entf.", 60, False), ("gender", "", 30, False),
                ("talents", "HP/Ang./Vert.", 100, False), ("passives", "Eigenschaften", 250, True))
        self.wild_tree = table(card(page, fill="both", expand=True), cols, 8)
        row = self.bar(page)
        for i, (text, job) in enumerate((("Herholen", "wild_fetch"), ("Fangen", "wild_catch"),
                                         ("Einfrieren / Auftauen", "wild_freeze"), ("Angreifen lassen", "wild_fight"), ("Reiten", "wild_ride"))):
            button(row, text, lambda job=job: self.do_wild(job), main=i < 2).pack(side="left", padx=(0, 8))
        row = self.bar(page)
        label(row, "Level").pack(side="left")
        self.wild_lv = int_entry(row, 1, 6)
        self.wild_lv.pack(side="left", padx=8)
        button(row, "Setzen", lambda: self.do_wild("wild_level", lambda: number(self.wild_lv, "Level")), main=False).pack(side="left")
        label(row, "✦ = selten,  ❄ = eingefroren", SMALL, MUTED).pack(side="left", padx=16)
        button(row, "Alle entfernen", self.clear_wild, main=False).pack(side="right")
        self.perfect_card(page, lambda name: self.do_wild("wild_perfect", lambda: name))

    def load_wild(self):
        self.do(lambda: lambda g, p: g.wild_pals(p), self.show_wild)

    def show_wild(self, pals):
        old, top = self.wild_tree.selection(), self.wild_tree.yview()[0]
        self.wild_tree.delete(*self.wild_tree.get_children())
        for x in pals:
            self.wild_tree.insert("", "end", iid=str(x["actor"]), values=(
                ("❄ " if x["frozen"] else "") + x["name"], x["level"], f"{x['dist']} m", x["gender"], x["talents"], x["passives"]))
        keep = [k for k in old if self.wild_tree.exists(k)] or self.wild_tree.get_children()[:1]
        if keep:
            self.wild_tree.selection_set(keep[0])
        self.wild_tree.yview_moveto(top)

    def do_wild(self, job, more=None):
        """more() liefert, was der Auftrag ausser dem Pal noch braucht."""
        def make():
            pick = self.wild_tree.selection()
            if not pick:
                raise TrainerError("Bitte erst einen Pal in der Liste auswählen")
            extra = (more(),) if more else ()
            return lambda g, p: getattr(g, job)(p, int(pick[0]), *extra)
        self.do(make, self.then(self.load_wild))

    def clear_wild(self):
        self.do(lambda: lambda g, p: g.wild_clear(p), self.then(self.load_wild))

    def tab_nature(self, page):
        self.rows(page, "Benehmen und Aussehen", Mood, Size, FreezeWild)
        self.rows(page, "Was wo auftaucht", Shuffle, Visitor, SpawnRate)
        row = self.bar(page)
        button(row, "Nester jetzt neu würfeln", lambda: self.do(lambda: lambda g, p: self.trainer.features["shuffle"].now(g, p)), main=False).pack(side="left")
        self.note(page, "Die Nester ändern sich nur, solange der Trainer läuft. Deine Welt und ihre Einstellungen bleiben, wie sie sind.")

    def tab_team(self, page):
        self.rows(page, "Dein Team", Guardian, Eager, Stacking, Trust, Condense)
        self.rows(page, "Zum Spaß", Hurl)

    def tab_riding(self, page):
        self.rows(page, "Reittiere", Gallop, Tireless)
        self.note(page, "Das gilt für jedes Tier, auf dem du gerade sitzt. Unter „In der Nähe“ kannst du dich auch auf einen wilden Pal setzen, "
                        "ganz ohne Sattel. Absteigen geht wie sonst auch.")

    def tab_breeding(self, page):
        self.rows(page, "Eier", Hatching, Hatchling, Breeding)
        self.rows(page, "Wilde Pals", Lucky, Predators)
        self.note(page, "Beides gibt es nur unter Pals, die neu auftauchen. Reise dafür kurz weg und wieder zurück.")

    # ---------- Sammeln ----------
    def tab_fishing(self, page):
        self.rows(page, "Automatik", Fishing)
        self.rows(page, "Köder", Bait, EndlessBait)
        self.note(page, "Nimm eine Angel in die Hand und stell dich an eine Angelstelle. Jeder Biss kostet einen Köder, es gibt sie unter Gegenstände.\n\n"
                        "Bei „Komplett“ einfach stehen bleiben: Der Trainer wirft zum nächsten Fisch aus, bis du weggehst, die Waffe wechselst oder die "
                        "Köder alle sind. Leere Angelstellen füllen sich dabei sofort wieder.")

    def tab_loot(self, page):
        self.rows(page, "Einsammeln", Magnet, Chests)
        self.rows(page, "Menge und Gewicht", Loot, Weight)
        self.rows(page, "Bequemer", Trade, NoHold)
        self.note(page, "Was du selbst wegwirfst, lässt der Magnet liegen.")

    def tab_items(self, page):
        self.item_list = SearchList(page, (("Gegenstand", 380), ("Art", 130), ("Seltenheit", 120)), sorted(ITEM_KINDS.values()), self.give_item)
        self.item_list.pack(fill="both", expand=True)
        row = self.bar(page)
        label(row, "Anzahl").pack(side="left")
        self.item_count = int_entry(row, 1, 6)
        self.item_count.pack(side="left", padx=8)
        self.item_count.bind("<Return>", lambda e: self.give_item())
        button(row, "Ins Inventar", self.give_item).pack(side="left")
        self.note(page, "Waffen und Rüstung legt das Spiel gleich an, wenn ein Platz frei ist. Nicht stapelbare Sachen: höchstens 10 auf einmal.")

    def give_item(self):
        def make():
            item, count = self.item_list.picked("einen Gegenstand"), number(self.item_count, "Anzahl")
            return lambda g, p: g.give_item(p, item, count)
        self.do(make)

    # ---------- Basis ----------
    def tab_base(self, page):
        box = card(page, "Größe und Plätze")
        self.camp_hint = self.slider(box, CampSize)
        side, self.level_hint = self.row(box, "camplevel", "Basis-Level", "")
        self.camp_level = int_entry(side, 15, 5)
        button(side, "Hochstufen", self.raise_camp).pack(side="right")
        self.camp_level.pack(side="right", padx=8)
        self.note(page, "Beides bleibt, auch nach „Alles aus“. Die Größe gilt für alle deine Basen und wird bei jedem Start neu gesetzt, normal sind 35 m. "
                        "Machst du die Basis kleiner, liegen äußere Gebäude außerhalb und verfallen. Zurückstufen geht nicht, dabei würden Arbeiter "
                        "ihren Platz verlieren. Ab Level 8 gibt es Überfälle.")
        self.rows(page, "Schutz", NoRaid, NoDecay)
        self.rows(page, "Bauen", Builder, NoGrass)

    def load_camps(self):
        if self.trainer.player:
            self.do(lambda: lambda g, p: (self.trainer.features["campsize"].sizes(g), g.camp_level()), lambda now: self.show_camps(*now))

    def show_camps(self, sizes, level):
        now = " und ".join(f"{m} m" for m in sorted({round(s) for s in sizes}))
        self.camp_hint.config(text=f"{CampSize.hint}. " + (f"Gerade: {now}" if sizes else "Du hast noch keine, neue werden gleich so groß"))
        self.level_hint.config(text=f"Mehr Arbeiterplätze und mehr Basen. Gerade: Level {level[0]}, Plätze: {' und '.join(map(str, level[1]))}" if level[0]
                               else "Mehr Arbeiterplätze und mehr Basen. Du hast noch keine")
        bar = self.slider_of["campsize"]
        if not bar.on:
            bar.show(max(sizes, default=CampSize.LOW))

    def raise_camp(self):
        def make():
            level = number(self.camp_level, "Basis-Level")
            return lambda g, p: g.set_camp_level(p, level)
        self.do(make, self.then(self.load_camps))

    def tab_workers(self, page):
        self.rows(page, "Deine Lager-Pals", Sanity, Diligent, NightShift, Clinic)
        self.rows(page, "Arbeit", WorkRate, Haul)
        self.note(page, "Neue Pals schickst du unter Pals › Pal erzeugen gleich in die Basis, mehr Plätze gibt es unter Größe & Schutz.")

    def tab_food(self, page):
        self.rows(page, "Dauerhaft, solange der Trainer läuft", Feast, PalFood)
        box = card(page, "Einmal austeilen, mit eigener Dauer")
        row = self.line(box, "Wirkung", True)
        self.buff_box = SearchBox(row, 58)
        self.buff_box.pack(side="left")
        row = self.line(box, "Minuten")
        self.buff_time = int_entry(row, 60, 6)
        self.buff_time.pack(side="left")
        button(row, "Allen Lager-Pals geben", self.give_buff).pack(side="left", padx=12)
        self.note(page, "Das sind die Wirkungen aus der Küche des Spiels, nur ohne Kochen und Essen. Jeder Pal hat Platz für eine davon, die nächste "
                        "ersetzt sie. „Wird nicht hungrig“ geht zusätzlich. Ausgeteiltes zählt das Spiel selbst herunter, auch ohne Trainer.")

    def give_buff(self):
        def make():
            buff, minutes = self.buff_box.value("Wirkung"), number(self.buff_time, "Minuten")
            if not buff:
                raise TrainerError("Bitte eine Wirkung auswählen")
            return lambda g, p: give(g, p, buff, minutes)
        self.do(make)

    def tab_farm(self, page):
        self.rows(page, "Felder und Farm", Crops, Ranch)
        box = self.rows(page, "Vorräte und Ordnung", Fresh)
        side, _ = self.row(box, "sweep", "Beutel wegräumen", "Alles, was im Umkreis von 100 m in Beuteln am Boden liegt, ist dann weg")
        self.careful(side, "Wegräumen", lambda: self.do(lambda: lambda g, p: self.architect.sweep(g, p))).pack()

    # ---------- Welt ----------
    def tab_world(self, page):
        box = self.rows(page, "Himmel", Weather, Clock)
        side, self.clock = self.row(box, "hour", "Uhrzeit", "")
        for name, hour in (("Morgen", 7), ("Mittag", 12), ("Abend", 18), ("Nacht", 23)):
            button(side, name, lambda h=hour: self.do(lambda: lambda g, p: g.set_hour(p, h)), main=False).pack(side="left", padx=(4, 0))
        self.rows(page, "Regeln", Experience, Regrow, Camps, Surgery)
        self.note(page, "Im Spiel liegen fertige Regen-, Schnee- und Nebelhimmel, die es sonst nie zeigt. Das Wetter ist nur fürs Auge: Pals und "
                        "Temperatur ändern sich nicht.")

    def tab_travel(self, page):
        self.place_list = SearchList(page, (("Ort", 380), ("Art", 130), ("Entfernung", 120)),
                                     ("Schnellreise", "Alpha-Pal", "Kartenmarker", "Gemerkt"), self.travel, 9)
        self.place_list.pack(fill="both", expand=True)
        row = self.bar(page)
        button(row, "Hinreisen", self.travel).pack(side="left")
        button(row, "Zurück", lambda: self.travel("back"), main=False).pack(side="left", padx=8)
        button(row, "Vergessen", self.forget_place, main=False).pack(side="right")
        row = self.bar(page)
        label(row, "Diese Position merken als").pack(side="left")
        self.place_name = entry(row)
        self.place_name.pack(side="left", padx=8)
        self.place_name.bind("<Return>", lambda e: self.remember_place())
        button(row, "Merken", self.remember_place, main=False).pack(side="left")
        self.note(page, "Setz auf der Karte im Spiel einen Marker, dann taucht er hier auf. Bei Alphas landest du direkt neben dem Boss.")

    def load_places(self):
        self.do(lambda: lambda g, p: g.places(p), lambda places: self.place_list.set_rows(
            [(key, kind, (name, kind, f"{far} m" if far < 1000 else f"{far / 1000:.1f} km".replace(".", ","))) for key, name, kind, far, _ in places]))

    def travel(self, key=None):
        def make():
            goal = key or self.place_list.picked("einen Ort")
            return lambda g, p: g.travel(p, goal)
        self.say("Unterwegs …")
        self.do(make, self.then(self.load_places))

    def remember_place(self):
        self.do(lambda name=self.place_name.get(): lambda g, p: g.remember(p, name),
                lambda text: (self.say(text), self.place_name.delete(0, "end"), self.load_places()))

    def forget_place(self):
        def make():
            key = self.place_list.picked("einen Ort")
            return lambda g, p: g.forget(p, key)
        self.do(make, self.then(self.load_places))
