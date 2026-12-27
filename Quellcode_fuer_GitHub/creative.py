"""Seiten des Bereichs Kreativ: Bauen, Bauwerke, Figuren, Kraefte, Angriffe und Spass. App in trainer.py erbt davon."""
import pathlib
import random
import threading
import tkinter as tk
from tkinter import filedialog

import folk
import powers
import preview
import shapes
from build import BUILD_FEATURES, COLORS, GROUPS, PLAIN, RAINBOW
from game import TrainerError
from lang import tr
from widgets import BG, CARD, MUTED, SMALL, SearchBox, SearchList, Segments, Tick, button, card, combo, entry, int_entry, label, number, picture, rgb, table, wrapped

FREE = "–"   # leerer Angriffsplatz


def between(field, name, low, high):
    value = number(field, name)
    if not low <= value <= high:
        raise TrainerError(f"{name}: {low} bis {high}")
    return value


class Creative:
    # ---------- Bausteine ----------
    def line(self, parent, title="", first=False):
        """Zeile auf einer Karte mit Beschriftung links."""
        row = tk.Frame(parent, bg=parent["bg"])
        row.pack(fill="x", padx=12 if parent["bg"] == CARD else 0, pady=(7 if first else 2, 7))
        if title:
            label(row, title, width=10).pack(side="left")
        return row

    @staticmethod
    def pick(parent, values, width):
        box = combo(parent, list(values), width, state="readonly")
        box.set(next(iter(values)))
        return box

    def careful(self, parent, text, command):
        """Knopf, der erst beim zweiten Klick etwas tut."""
        def calm():
            b.config(text=text, style=quiet)
            b.armed = None

        def click():
            if b.armed:
                b.after_cancel(b.armed)
                calm()
                command()
            else:
                b.config(text="Wirklich?", style=quiet.replace("Soft", "Bad"))
                b.armed = b.after(4000, calm)

        b = button(parent, text, click, main=False)
        b.armed, quiet = None, str(b["style"])
        return b

    def busy(self, make, done=None):
        self.say("Einen Moment …")
        self.do(make, done)

    def load_creative(self):
        """Listen, die sich im Spiel nicht aendern."""
        self.do(lambda: lambda g, p: self.architect.catalog(g), lambda rows: self.object_list.set_rows([(i, kind, (n, kind)) for i, n, kind, _ in rows]))
        self.do(lambda: lambda g, p: folk.people(g), lambda people: self.people_list.set_rows(
            [(key, kind, (name, kind)) for key, (name, kind, _, _) in sorted(people.items(), key=lambda x: (x[1][0].lower(), x[0]))]))

    # ---------- Bauen ----------
    def tab_build(self, page):
        self.rows(page, "Baumenü des Spiels", *BUILD_FEATURES)
        tk.Frame(page, bg=BG, height=8).pack()
        label(page, "Siehst du ein großes Gebäude nur halb? Stell im Spiel unter Grafik die „Renderdistanz von Gebäuden“ auf MAX.",
              SMALL, MUTED).pack(side="bottom", anchor="w", padx=4, pady=(4, 0))
        row = tk.Frame(page, bg=BG)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        self.object_list = SearchList(page, (("Objekt zum Hinstellen", 480), ("Art", 150)), sorted(GROUPS.values()), self.build_item, 4)
        self.object_list.pack(fill="both", expand=True)
        self.object_at = {}
        for name, value in (("Größe %", 100), ("Drehen °", 0), ("Kippen °", 0)):
            label(row, name).pack(side="left")
            self.object_at[name] = int_entry(row, value, 5)
            self.object_at[name].pack(side="left", padx=(6, 14))
        button(row, "Hinstellen", self.build_item).pack(side="left")
        button(row, "Zurücknehmen", self.undo_build, main=False).pack(side="right")

    def build_item(self):
        def make():
            item = self.object_list.picked("ein Objekt")
            size, turn, tilt = (between(self.object_at[n], n, *span) for n, span in (("Größe %", (10, 1000)), ("Drehen °", (0, 360)), ("Kippen °", (0, 360))))
            return lambda g, p: self.architect.item(g, p, item, turn, tilt, size / 100)
        self.busy(make)

    def undo_build(self, everything=False):
        self.busy(lambda: lambda g, p: self.architect.undo(g, p, everything))

    # ---------- Bauwerke ----------
    def tab_works(self, page):
        box = card(page, "Gebäude")
        self.shape_image = tk.Label(box, bg=CARD, bd=0, cursor="hand2")
        self.shape_image.pack(side="right", padx=(0, 8))
        self.shape_large = tk.Label(page, bg=CARD, bd=0, cursor="hand2")   # grosse Ansicht, liegt nach einem Klick ueber der Seite
        row = self.line(box, first=True)
        self.shape_name = self.pick(row, shapes.SHAPES, 14)
        self.shape_name.pack(side="left")
        size = Segments(row, list(shapes.SIZES), lambda name: (size.show(name), self.show_shape()))
        size.show(shapes.SIZES[1])
        size.pack(side="left", padx=10)
        row = self.line(box)
        self.shape_size, self.shape_style = size, self.pick(row, shapes.STYLES, 14)
        self.shape_style.pack(side="left")
        button(row, "Bauen", self.build_shape).pack(side="left", padx=10)
        self.shape_about, self.shape_facts = wrapped(box, ""), label(box, "", SMALL, MUTED)
        self.shape_about.pack(fill="x", padx=12)
        self.shape_facts.pack(anchor="w", padx=12, pady=(1, 4))
        self.shape_wish = self.shape_drawn = self.shape_shown = self.painter = None
        for field in (self.shape_name, self.shape_style):
            field.bind("<<ComboboxSelected>>", lambda e: self.show_shape())
        self.shape_image.bind("<Map>", lambda e: self.show_shape())
        self.shape_image.bind("<Button-1>", lambda e: self.show_shape(True))
        self.shape_large.bind("<Button-1>", lambda e: self.shape_large.place_forget())

        colors = (PLAIN, RAINBOW, *COLORS)
        box = card(page, "Schrift und Bild aus schwebenden Blöcken, im Baustil von oben")
        row = self.line(box, first=True)
        self.sky_text = entry(row, 22)
        self.sky_text.pack(side="left")
        self.sky_text.bind("<Return>", lambda e: self.build_text())
        self.sky_color = self.pick(row, (RAINBOW, PLAIN, *COLORS), 11)
        self.sky_color.pack(side="left", padx=10)
        button(row, "Schreiben", self.build_text).pack(side="left")
        button(row, "Bild aus Datei …", self.build_picture, main=False).pack(side="right")

        box = card(page, "Anstreichen")
        row = self.line(box, first=True)
        self.paint_color = self.pick(row, colors[1:] + colors[:1], 11)
        self.paint_color.pack(side="left")
        label(row, "alles im Umkreis von").pack(side="left", padx=(12, 8))
        self.paint_far = int_entry(row, 30, 5)
        self.paint_far.pack(side="left")
        label(row, "m").pack(side="left", padx=(6, 0))
        button(row, "Anstreichen", self.paint_all).pack(side="right")

        box = card(page, "Eigene Baupläne")
        row = self.line(box, first=True)
        self.plan_name = entry(row, 22)
        self.plan_name.pack(side="left")
        label(row, "Umkreis").pack(side="left", padx=(12, 8))
        self.plan_far = int_entry(row, 15, 5)
        self.plan_far.pack(side="left")
        label(row, "m").pack(side="left", padx=(6, 0))
        button(row, "Alles hier merken", self.save_plan, main=False).pack(side="right")
        row = self.line(box)
        self.plans = combo(row, [], 22, state="readonly")
        self.plans.pack(side="left")
        button(row, "Hinstellen", self.build_plan).pack(side="right")
        self.careful(row, "Löschen", self.drop_plan).pack(side="right", padx=8)
        self.show_plans()

        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        button(row, "Letztes zurücknehmen", self.undo_build, main=False).pack(side="left")
        self.careful(row, "Alle zurücknehmen", lambda: self.undo_build(True)).pack(side="left", padx=8)
        self.note(page, "Der Trainer sucht vor dir Platz und passt alles ans Gelände an. Leere Kisten vor dem Zurücknehmen.")

    def show_shape(self, large=False):
        """Malt das gewaehlte Gebaeude in einem eigenen Faden, grosse brauchen bis zu einer Sekunde."""
        self.shape_wish = self.shape_name.get(), self.shape_size.chosen, self.shape_style.get(), *((600, 440) if large else (252, 128))
        self.shape_about.config(text=shapes.SHAPES[self.shape_wish[0]][1])
        if not large:
            self.shape_large.place_forget()
        if not self.painter:
            self.painter = threading.Thread(target=self.draw_shape, daemon=True)
            self.painter.start()
            self.root.after(20, self.hang_shape)

    def draw_shape(self):
        wish = None
        while wish != self.shape_wish:  # inzwischen etwas anderes gewaehlt
            wish = self.shape_wish
            try:
                self.shape_drawn = wish, preview.picture(*wish, tuple(int(v) for v in rgb(CARD))), preview.facts(*wish[:3])
            except Exception:  # ohne Bild laesst sich trotzdem bauen
                self.shape_drawn = wish, None, None

    def hang_shape(self):
        busy = self.painter.is_alive()   # erst fragen, dann schauen: danach kommt nichts mehr
        if self.shape_drawn and self.shape_drawn is not self.shape_shown:
            self.shape_shown = wish, image, facts = self.shape_drawn
            if image and wish == self.shape_wish:
                large = wish[3] > 300
                view = self.shape_large if large else self.shape_image
                view.picture = picture(preview.np.asarray(image))
                view.config(image=view.picture)
                if large:
                    view.place(relx=0.5, y=4, anchor="n")
                    view.lift()
                count, deep, wide, high = facts
                self.shape_facts.config(text=f"Etwa {count} Bauteile, {wide} x {deep} m, {high} m hoch, steht in {round(count / 55 + 2)} Sekunden")
        if busy:
            self.root.after(30, self.hang_shape)
            return
        self.painter = None
        if self.shape_drawn[0] != self.shape_wish:
            self.show_shape(self.shape_wish[3] > 300)

    def build_shape(self):
        name, size, style = self.shape_name.get(), self.shape_size.chosen, self.shape_style.get()

        def done(text):
            if name == "Farm":                       # ihre Wege und Felder liegen flach im Gras
                self.turn_on("nograss")
            self.say(text)
        self.busy(lambda: lambda g, p: self.architect.shape(g, p, name, size, style), done)

    def sky_paint(self):
        color = self.sky_color.get()
        return None if color == PLAIN else color

    def build_text(self):
        words, color, style = self.sky_text.get(), self.sky_paint(), self.shape_style.get()
        self.busy(lambda: lambda g, p: self.architect.text(g, p, words, style, color))

    def build_picture(self):
        path = filedialog.askopenfilename(parent=self.root, title=tr("Welches Bild?"), filetypes=[(tr("Bilder"), "*.png *.jpg *.jpeg *.gif *.bmp *.webp")])
        if path:
            style = self.shape_style.get()
            self.busy(lambda: (lambda pixels: lambda g, p: self.architect.picture(g, p, pathlib.Path(path).stem, pixels, style))(shapes.load(path)))

    def paint_all(self):
        def make():
            color, far = self.paint_color.get(), between(self.paint_far, "Umkreis", 1, 200)
            return lambda g, p: self.architect.paint(g, p, color, far)
        self.busy(make)

    def show_plans(self, chosen=None):
        names = sorted(self.architect.book["plans"], key=str.lower)
        self.plans["values"] = names
        self.plans.set(chosen if chosen in names else names[0] if names else "")

    def save_plan(self):
        def make():
            name, far = self.plan_name.get(), between(self.plan_far, "Umkreis", 1, 100)
            return lambda g, p: (self.architect.copy(g, p, name, far), name.strip())
        self.busy(make, lambda done: (self.say(done[0]), self.show_plans(done[1])))

    def build_plan(self):
        name = self.plans.get()
        self.busy(lambda: lambda g, p: self.architect.paste(g, p, name))

    def drop_plan(self):
        self.guard(lambda: self.say(self.architect.drop(self.plans.get())))
        self.show_plans()

    # ---------- Figuren ----------
    def tab_people(self, page):
        foot = tk.Frame(page, bg=BG)
        foot.pack(side="bottom", fill="x")
        self.people_list = SearchList(page, (("Figur", 480), ("Art", 150)), folk.KINDS, self.place_person, 7)
        self.people_list.pack(fill="both", expand=True)
        box = card(foot)
        row = self.line(box, first=True)
        label(row, "Level").pack(side="left")
        self.person_level = int_entry(row, 20, 5)
        self.person_level.pack(side="left", padx=(8, 18))
        label(row, "Menschen").pack(side="left")
        self.person_task = self.pick(row, folk.TASKS, 13)
        self.person_task.pack(side="left", padx=(8, 18))
        label(row, "Händler führt").pack(side="left")
        self.person_stock = self.pick(row, folk.STOCK, 13)
        self.person_stock.pack(side="left", padx=(8, 0))
        row = self.line(box)
        button(row, "Hinstellen", self.place_person).pack(side="left")
        button(row, "Irgendwen", lambda: self.place_person(True), main=False).pack(side="left", padx=8)
        self.person_calm = Tick(row, self.look, "Friedlich")
        self.person_calm.toggle()
        self.person_calm.pack(side="left", padx=8)
        button(row, "Erzeugte entfernen", lambda: self.do(lambda: lambda g, p: g.tidy(p)), main=False).pack(side="right")
        self.note(foot, "Bei Händlern kannst du ganz normal einkaufen und verkaufen. Wer weit weg ist, verschwindet beim nächsten Mal, der Rest "
                        "spätestens beim Beenden des Trainers. Mit ★ sind die schweren Fassungen der Bosse.")

    def place_person(self, anyone=False):
        def make():
            rows = self.people_list.shown or []
            if anyone and not rows:
                raise TrainerError("Die Liste ist noch leer")
            key = random.choice(rows)[0] if anyone else self.people_list.picked("eine Figur")
            level, calm, task, stock = number(self.person_level, "Level"), self.person_calm.get(), self.person_task.get(), self.person_stock.get()
            return lambda g, p: folk.place(g, p, key, level, calm, task, stock)
        self.busy(make)

    # ---------- Kraefte ----------
    def tab_powers(self, page):
        box = self.rows(page, "Du selbst", powers.Fly, powers.Body)
        self.key_row(box, "fly_key", "Taste zum Fliegen", "Schaltet das Fliegen im Spiel ein und aus, mit der zuletzt gewählten Stufe", 0x78, lambda key: None, "Keine")
        hold = lambda name: lambda key: setattr(self.trainer.features[name], "hold", key)
        box = self.rows(page, "Auf Tastendruck", powers.Grab)
        self.key_row(box, "grab_key", "Taste für Telekinese", "Halten zum Greifen. Loslassen wirft ihn in deine Blickrichtung oder lässt ihn fallen", 0x06, hold("grab"), "Keine")
        self.switches(box, powers.Force)
        self.key_row(box, "force_key", "Taste für den Machtstoß", "Zum Ändern anklicken und Taste drücken", 0x05, hold("force"), "Keine")
        self.note(page, "Geht nur, wenn das Spiel vorne ist, also mit F12 den Trainer ausblenden. Beim Ausschalten in der Luft landest du sanft.")

    # ---------- Angriffe ----------
    def tab_attacks(self, page):
        self.attack_tree = table(card(page, fill="both", expand=True), (("name", "Pal", 170, True), ("level", "Level", 50, False),
                                                                        ("attacks", "Angriffe", 480, True)), 8)
        self.attack_tree.bind("<<TreeviewSelect>>", lambda e: self.pick_attacker())
        self.fighters = {}
        form = card(page, "Angriffe aussuchen")
        self.attack_boxes = []
        for i in range(folk.SLOTS):
            row = self.line(form, f"Platz {i + 1}", not i)
            self.attack_boxes.append(SearchBox(row, 44))
            self.attack_boxes[-1].pack(side="left")
        row = tk.Frame(page, bg=BG)
        row.pack(fill="x", pady=(6, 0))
        button(row, "Übernehmen", self.save_attacks).pack(side="left")
        button(row, "Zufall", self.roll_attacks, main=False).pack(side="left", padx=8)
        button(row, "Liste neu laden", self.load_attacks, main=False).pack(side="right")
        self.note(page, "Jeder Pal kann jeden allgemeinen Angriff benutzen, in Klammern stehen Element und Stärke. Den angeborenen Angriff einer Art gibt "
                        "es nur für diese Art. Die Angriffe bleiben im Spielstand.")

    def load_attacks(self):
        self.do(lambda: lambda g, p: folk.fighters(g, p), self.show_attacks)

    def show_attacks(self, pals):
        old = self.attack_tree.selection()
        self.attack_tree.delete(*self.attack_tree.get_children())
        self.fighters = {str(x["par"]): x for x in pals}
        for key, x in self.fighters.items():
            known = dict((n, text) for text, n in x["choices"])
            self.attack_tree.insert("", "end", iid=key, values=(x["name"], x["level"], ", ".join(known.get(n, "?").partition(" (")[0] for n in x["now"])))
        keep = [k for k in old if k in self.fighters] or list(self.fighters)[:1]
        if keep:
            self.attack_tree.selection_set(keep[0])

    def attacker(self):
        x = self.fighters.get((self.attack_tree.selection() or [""])[0])
        if not x:
            raise TrainerError("Bitte erst einen Pal in der Liste auswählen")
        return x

    def pick_attacker(self):
        x = self.fighters.get((self.attack_tree.selection() or [""])[0])
        if x:
            for box, n in zip(self.attack_boxes, (x["now"] + [0] * folk.SLOTS)):
                box.set_options([(FREE, 0), *x["choices"]])
                box.select(n)

    def save_attacks(self):
        def make():
            par, numbers = self.attacker()["par"], [box.value(f"Platz {i}") for i, box in enumerate(self.attack_boxes, 1)]
            return lambda g, p: folk.teach(g, p, par, numbers)
        self.do(make, lambda text: (self.say(text), self.load_attacks()))

    def roll_attacks(self):
        def roll():
            for box, (_, n) in zip(self.attack_boxes, random.sample(self.attacker()["choices"], folk.SLOTS)):
                box.select(n)
        self.guard(roll)

    # ---------- Spass ----------
    def tab_fun(self, page):
        box = self.rows(page, "Wilde Pals", powers.Balloons)
        side, _ = self.row(box, "rain", "Pal-Regen", "Lauter zufällige, friedliche Pals fallen vom Himmel")
        button(side, "Regnen lassen", self.pal_rain).pack(side="right")
        self.rain_count = int_entry(side, 8, 4)
        self.rain_count.pack(side="right", padx=8)
        side, _ = self.row(box, "push", "Machtstoß ohne Taste", "Schleudert sofort alle im Umkreis von 25 m weg")
        button(side, "Wegschleudern", lambda: self.do(lambda: lambda g, p: powers.Force.push(g, p))).pack()
        side, _ = self.row(box, "tidy", "Aufräumen", "Alle Pals und Figuren, die der Trainer erzeugt hat, verschwinden wieder")
        button(side, "Entfernen", lambda: self.do(lambda: lambda g, p: g.tidy(p)), main=False).pack()
        self.rows(page, "Zeit", powers.Tempo)
        self.note(page, "Mehr zum Spielen: Laune, Größe und Nester unter Pals › Verhalten & Nester, Wetter und Uhrzeit unter Welt, "
                        "Pals werfen unter Pals › Team.")

    def pal_rain(self):
        def make():
            count, level = between(self.rain_count, "Anzahl", 1, 20), 10
            return lambda g, p: powers.rain(g, p, count, level, self.trainer.stopping)
        self.busy(make)

