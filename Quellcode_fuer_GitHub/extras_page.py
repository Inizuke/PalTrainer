"""Seiten Arena & Rennen und Show im Bereich Kreativ. App in trainer.py erbt davon, die Bausteine kommen aus creative.py."""
import extras
from creative import between
from game import TrainerError
from widgets import MUTED, SMALL, SearchBox, Segments, button, card, combo, int_entry, label, number

ANY, NOBODY = "Überraschung", "Kein Tipp"


class Extras:
    # ---------- Bausteine ----------
    def stage(self, cls):
        """Die Vorstellung selbst. Sie meldet sich ueber die Oberflaeche und schaltet sich am Ende allein aus."""
        t = self.trainer
        show = t.features[cls.key]
        show.report = lambda text, error=False: t.results.put((None, None, text) if error else (self.say, text, None))
        show.leave = lambda: t.wanted.discard(cls.key)
        return show

    def launch(self, cls, make, watch=True):
        """make() liefert den Auftrag, danach laeuft die Vorstellung von allein weiter. watch: gleich den Blick aufs Spiel freigeben."""
        self.busy(make, lambda text: (self.trainer.wanted.add(cls.key), self.say(text), watch and self.visible and self.hide()))

    def stop_shows(self):
        """Die Spiele haben keinen Schalter, Alles aus soll sie trotzdem beenden."""
        for cls in extras.GAMES:
            self.trainer.wanted.discard(cls.key)

    def end_show(self, cls):
        running = cls.key in self.trainer.wanted
        self.trainer.wanted.discard(cls.key)
        self.say(f"{cls.label} beendet" if running else "Gerade läuft nichts", not running)

    def load_extras(self):
        self.do(lambda: lambda g, p: g.database(), lambda db: [box.set_options([(ANY, ANY), *db["species"]]) for box in self.arena_kinds])

    # ---------- Arena und Rennen ----------
    def tab_games(self, page):
        box = card(page, "Pal-Arena")
        self.arena_kinds = []
        for i, team in enumerate(extras.Arena.TEAMS):
            row = self.line(box, team, not i)
            pick = SearchBox(row, 34)
            pick.set_options([(ANY, ANY)])
            pick.select(ANY)
            pick.pack(side="left")
            self.arena_kinds.append(pick)
        row = self.line(box)
        label(row, "Pals je Team").pack(side="left")
        self.arena_count = int_entry(row, 2, 4)
        self.arena_count.pack(side="left", padx=(8, 18))
        label(row, "Level").pack(side="left")
        self.arena_level = int_entry(row, 30, 4)
        self.arena_level.pack(side="left", padx=(8, 0))
        button(row, "Kampf starten", self.start_arena).pack(side="right")
        button(row, "Abbrechen", lambda: self.end_show(extras.Arena), main=False).pack(side="right", padx=8)
        self.entries.append(("Pal-Arena", "Zwei Teams kämpfen gegeneinander", self.building, None))

        box = card(page, "Pal-Rennen")
        row = self.line(box, first=True)
        label(row, "Starter").pack(side="left")
        self.race_count = int_entry(row, 5, 4)
        self.race_count.pack(side="left", padx=(8, 18))
        label(row, "Strecke").pack(side="left")
        self.race_length = int_entry(row, 40, 4)
        self.race_length.pack(side="left", padx=(8, 4))
        label(row, "m").pack(side="left")
        pace = Segments(row, ["Gleiche Chancen", "Echtes Tempo"], lambda name: pace.show(name))
        pace.pack(side="left", padx=18)
        self.race_pace = pace
        button(row, "Aufstellen", self.line_up).pack(side="right")
        row = self.line(box)
        label(row, "Dein Tipp").pack(side="left")
        self.race_tip = combo(row, [NOBODY, *(f"Bahn {i + 1}" for i in range(extras.Race.MOST))], 11, state="readonly")
        self.race_tip.set(NOBODY)
        self.race_tip.pack(side="left", padx=(8, 0))
        button(row, "Los!", self.run_race).pack(side="right")
        button(row, "Abbrechen", lambda: self.end_show(extras.Race), main=False).pack(side="right", padx=8)
        self.entries.append(("Pal-Rennen", "Wer ist zuerst im Ziel? Mit Tipp", self.building, None))

        row = self.line(card(page, "Überlebenskampf"), first=True)
        label(row, "Erste Welle mit Level").pack(side="left")
        self.waves_level = int_entry(row, 10, 4)
        self.waves_level.pack(side="left", padx=(8, 18))
        self.waves_best = label(row, "", SMALL, MUTED)
        self.waves_best.pack(side="left")
        self.show_best(self.settings.get("waves_best"))
        button(row, "Los!", self.start_waves).pack(side="right")
        button(row, "Abbrechen", lambda: self.end_show(extras.Waves), main=False).pack(side="right", padx=8)
        self.entries.append(("Überlebenskampf", extras.Waves.hint, self.building, None))

        row = self.line(card(page, "Schatzsuche"), first=True)
        label(row, "Im Umkreis von").pack(side="left")
        self.hunt_radius = int_entry(row, 150, 4)
        self.hunt_radius.pack(side="left", padx=(8, 4))
        label(row, "m").pack(side="left")
        button(row, "Verstecken", self.start_hunt).pack(side="right")
        button(row, "Abbrechen", lambda: self.end_show(extras.Hunt), main=False).pack(side="right", padx=8)
        self.entries.append(("Schatzsuche", extras.Hunt.hint, self.building, None))
        self.note(page, "Für Arena und Rennen sucht der Trainer um dich herum eine freie, ebene Fläche und dreht deine Kamera hin. Alle Ansagen stehen im Spiel. "
                        "Beim Rennen ist Bahn 1 dir am nächsten, es geht von links nach rechts. Die Pals räumt der Trainer danach wieder weg.")

    def peaceful(self):
        t = self.trainer
        if "mood" in t.wanted and t.features["mood"].scale == "calm":
            raise TrainerError("Bei der Laune „Friedlich“ kämpft niemand, stell sie erst auf „Normal“")

    def show_best(self, wave):
        self.waves_best.config(text=f"Dein Rekord: Welle {wave}" if wave else "")

    def start_waves(self):
        def make():
            self.peaceful()
            level, show = number(self.waves_level, "Level"), self.stage(extras.Waves)
            show.best = self.settings.get("waves_best") or 0
            show.record = lambda wave: self.trainer.results.put((lambda wave: (self.save("waves_best", wave), self.show_best(wave)), wave, None))
            return lambda g, p: show.start(g, p, level)
        self.launch(extras.Waves, make)

    def start_hunt(self):
        def make():
            radius, show = between(self.hunt_radius, "Umkreis", 40, 300), self.stage(extras.Hunt)
            return lambda g, p: show.start(g, p, radius)
        self.launch(extras.Hunt, make)

    def start_arena(self):
        def make():
            self.peaceful()
            kinds = [None if box.value(team) in (None, ANY) else box.value(team) for box, team in zip(self.arena_kinds, extras.Arena.TEAMS)]
            count, level, show = between(self.arena_count, "Pals je Team", 1, extras.Arena.MOST), number(self.arena_level, "Level"), self.stage(extras.Arena)
            return lambda g, p: show.start(g, p, kinds, count, level)
        self.launch(extras.Arena, make)

    def line_up(self):
        def make():
            count, length = between(self.race_count, "Starter", 2, extras.Race.MOST), between(self.race_length, "Strecke", 15, 80)
            fair, show = self.race_pace.chosen == "Gleiche Chancen", self.stage(extras.Race)
            return lambda g, p: show.start(g, p, count, length, fair)
        self.launch(extras.Race, make, watch=False)   # „Los!“ steht noch auf der Seite

    def run_race(self):
        def make():
            tip, show = self.race_tip.get(), self.stage(extras.Race)
            return lambda g, p: show.run(0 if tip == NOBODY else int(tip.split()[1]))
        self.do(make, lambda text: (self.say(text), self.visible and self.hide()))

    # ---------- Show ----------
    def tab_show(self, page):
        self.rows(page, "Wilde Pals um dich herum", extras.Whirl, extras.Piper)
        self.rows(page, "Himmel und Ton", extras.Fireworks, extras.Music)
        self.rows(page, "Zuschauen", extras.Cinema)
        self.note(page, "Karussell und Rattenfänger holen sich nur Pals, die gerade frei sind, und nie deine eigenen. Beim Ausschalten sind alle wieder "
                        "wie vorher.")
