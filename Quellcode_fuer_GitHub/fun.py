"""Spass mit wilden Pals: Laune (Friedlich, Aengstlich, Angriffslustig, Krieg), Groesse, Zeitlupe und Konter beim Ausweichen."""
import math
import struct
import time

from dodge import AutoDodge, Radar
from features import Feature
from game import TrainerError, world_of
from invoker import Gone

NOTHING, FLEE, FIGHT, KILL = 0, 1, 2, 4   # EPalAIResponseType
SEE_ME, SEE_BIG, SEE_SAME, SEE_SMALL, HIT_ME, HIT_BIG, HIT_SAME, HIT_SMALL = range(8)
GONE = (KeyError, TypeError, ValueError, struct.error)     # die Figur ist zwischen zwei Lesezugriffen verschwunden
MOODS = {"calm": dict.fromkeys(range(8), NOTHING),  # auch gegen andere: sonst gehen sie auf deine Pals los und treffen dich mit
         "scared": {SEE_ME: FLEE, HIT_ME: FLEE},
         "angry": {SEE_ME: FIGHT, HIT_ME: FIGHT},
         "war": {SEE_ME: NOTHING, HIT_ME: NOTHING, **{i: KILL for i in (SEE_BIG, SEE_SAME, SEE_SMALL, HIT_BIG, HIT_SAME, HIT_SMALL)}}}


class Mood(Feature):
    """Jeder wilde Pal und NPC hat eine eigene kleine Tabelle, wie er auf den Spieler und auf andere reagiert."""
    key, label, hint = "mood", "Laune der wilden Pals", "Friedlich: niemand greift dich oder deine Pals an"
    interval, thread = 0.2, "slow"
    CHOICES = (("Normal", None), ("Friedlich", "calm"), ("Ängstlich", "scared"), ("Angriffslustig", "angry"), ("Krieg", "war"))
    scale, radar = None, None

    def on(self, g, p):
        self.radar, self.normal, self.sent = Radar(g.ue, "PalAIResponsePreset", "PalCharacter"), {}, {}
        offset = lambda cls, name: g.ue.props(g.ue.find_object(cls))[name][0]
        self.target = offset("PalActionBase", "DynamicParameter") + offset("ActionDynamicParameter", "ActionTarget")

    def tick(self, g, p):
        self.radar.scan()
        self.apply(g, MOODS[self.scale])
        if self.scale != "angry":
            self.appease(g, p)

    def appease(self, g, p):
        """Die Tabelle verhindert nur neue Kaempfe. Wer uns vorher schon bemerkt hat, greift Sekunden spaeter trotzdem an: Angriff abbrechen
        und nach Hause schicken, bei Friedlich jeden, der kaempft."""
        ue, now, calm = g.ue, time.monotonic(), self.scale == "calm"
        for actor in tuple(self.radar.found["PalCharacter"]):
            if not ue.alive(actor):
                continue
            try:
                control = ue.ptr(ue.off(actor, "Controller"))
                if not control or not any(kind in ue.name(ue.cls(control)) for kind in ("MonsterAIController_Wild", "NPCAIController")):
                    continue
                doer = ue.ptr(ue.off(actor, "ActionComponent"))
                strikes = self.attacks(ue, doer, None if calm else p.pawn)
                angry = strikes or calm and self.fighting(ue, control)
            except GONE:
                continue  # einer, der gerade verschwindet, darf die anderen nicht aufhalten
            if strikes:
                g.inv.call(doer, "CancelAllAction")
            if angry and now - self.sent.get(actor, 0) > 3:
                self.sent[actor] = now
                g.inv.call(control, "GoBack_Teritory")

    def attacks(self, ue, doer, me):
        """Laeuft gerade ein Angriff auf me, ohne Angabe auf irgendwen?"""
        action = ue.ptr(ue.off(doer, "CurrentAction")) if doer else 0
        return bool(action) and me in (None, ue.ptr(action + self.target)) and ue.isa(action, "PalActionWazaBase")

    @staticmethod
    def fighting(ue, control):
        mind = ue.ptr(ue.off(control, "PalAIBlackboard"))
        return bool(mind and "IsBattleMode_BB" in ue.props(ue.cls(mind)) and ue.u8(ue.off(mind, "IsBattleMode_BB")))

    def off(self, g, p):
        if not self.radar:  # der letzte Trainer ist vielleicht abgestuerzt
            self.on(g, p)
        self.radar.scan()
        self.apply(g, {})

    def apply(self, g, changes):
        ue, answers = g.ue, g.ue.layout.hidden("answers")
        for preset in tuple(self.radar.found["PalAIResponsePreset"]):
            if not ue.alive(preset):
                continue
            try:
                cls, now = ue.cls(preset), ue.read(preset + answers, 8)
                key = ue.ident(cls)
                if key not in self.normal:  # die Vorlage der Klasse bleibt unveraendert und kennt die normalen Werte
                    default = ue.find_object("Default__" + ue.name(cls))
                    self.normal[key] = ue.read(default + answers, 8) if default else now
                calm = g.calm.get(preset) == ue.ident(preset)  # friedlicher Besuch, siehe Game.spawn_wild()
                usual = bytes(4) + self.normal[key][4:] if calm else self.normal[key]
                new = bytes(changes.get(i, v) for i, v in enumerate(usual))
            except GONE:
                continue
            if now and new != now:
                ue.write(preset + answers, new)


class BulletTime(Feature):
    """Die Zeitlupe laeuft nach der Uhr des PCs, das Ausweichen nach der des Spiels: es bleibt darin genauso treffsicher."""
    key, label, hint = "slowmo", "Zeitlupe beim Ausweichen", "Matrix-Moment, wenn dich ein Angriff knapp verfehlt. Braucht Auto-Ausweichen"
    interval, thread = 0, "fast"
    CHOICES = (("Aus", None), ("Leicht", 0.5), ("Matrix", 0.2))
    scale, LENGTH, PAUSE = 1.0, 1.0, 5.0

    def on(self, g, p):
        dodge = AutoDodge.current
        self.seen, self.until, self.next = dodge.dodges if dodge else 0, 0, 0
        self.speed = self.flow(g, p)

    @staticmethod
    def flow(g, p):
        """Adresse der Spielgeschwindigkeit."""
        world = world_of(g.ue, p.pawn)
        if not world:
            raise TrainerError("Die Welt wechselt gerade")
        settings = g.ue.ptr(g.ue.off(g.ue.ptr(g.ue.off(world, "PersistentLevel")), "WorldSettings"))
        return g.ue.off(settings, "TimeDilation")

    def tick(self, g, p):
        dodge, now = AutoDodge.current, time.monotonic()
        if self.until and now > self.until:
            self.until = 0
            g.ue.w_f32(self.speed, 1.0)
        if dodge and dodge.dodges != self.seen:
            self.seen = dodge.dodges
            if now > self.next:
                self.until, self.next = now + self.LENGTH, now + self.LENGTH + self.PAUSE
                g.ue.w_f32(self.speed, self.scale)

    def off(self, g, p):
        g.ue.w_f32(self.flow(g, p), 1.0)


class Counter(Feature):
    key, label, hint = "counter", "Konter", "Wer dich angreift, fliegt beim Ausweichen selbst durch die Luft. Alphas nicht. Braucht Auto-Ausweichen"
    interval, thread = 0, "fast"

    def on(self, g, p):
        dodge = AutoDodge.current
        self.seen, self.kicked = dodge.dodges if dodge else 0, {}

    def tick(self, g, p):
        dodge, now = AutoDodge.current, time.monotonic()
        if not dodge or dodge.dodges == self.seen:
            return
        self.seen = dodge.dodges
        me = g.position(p.pawn)
        for actor in set(dodge.culprits):
            if actor not in dodge.near or dodge.parts[actor][4] or now - self.kicked.get(actor, 0) < 2:
                continue
            x, y, _ = (a - b for a, b in zip(g.position(actor), me))
            far = math.hypot(x, y) or 1
            if far < 3000:
                self.kicked[actor] = now
                try:
                    g.inv.call(actor, "LaunchCharacter", bXYOverride=1, bZOverride=1,
                               LaunchVelocity=struct.pack("<3d", x / far * 1400, y / far * 1400, 1300))
                except Gone:
                    continue


class Size(Feature):
    key, label, hint = "size", "Größe wilder Pals", "Im Umkreis von 80 m. Werte und Tempo bleiben"
    interval, thread = 1, "slow"
    CHOICES = (("Normal", None), ("Winzig", 0.35), ("Klein", 0.6), ("Groß", 1.8), ("Riesig", 3.0))
    scale = 1.0

    def __init__(self):
        self.normal, self.now = {}, {}   # {(Figur, Name): ...}, denn das Spiel vergibt Adressen neu

    def on(self, g, p):
        self.normal, self.now = {}, {}

    def tick(self, g, p):
        for _, actor, _ in g.wild_actors(p, 80):
            if self.now.get((actor, g.ue.ident(actor))) != self.scale:
                self.resize(g, actor, self.scale)

    def off(self, g, p):
        for actor, name in list(self.now):
            if g.ue.alive(actor) and g.ue.ident(actor) == name:
                self.resize(g, actor, 1.0)
        self.now = {}

    def resize(self, g, actor, scale):
        ue = g.ue
        at = ue.off(ue.ptr(ue.off(actor, "RootComponent")), "RelativeScale3D")
        who = actor, ue.ident(actor)
        if who not in self.now:
            self.normal[who] = struct.unpack("<3d", ue.read(at, 24))
        old = self.now.get(who, 1.0)
        self.now[who] = scale
        g.inv.call(actor, "SetActorScale3D", NewScale3D=struct.pack("<3d", *(v * scale for v in self.normal[who])))
        half = ue.f32(ue.off(ue.ptr(ue.off(actor, "RootComponent")), "CapsuleHalfHeight")) or 90
        lift = half * self.normal[who][2] * (scale - old)  # sonst steckt er danach im Boden oder schwebt
        if abs(lift) > 1:
            x, y, z = g.position(actor)
            g.inv.call(actor, "K2_SetActorLocation", NewLocation=struct.pack("<3d", x, y, z + lift + 2), bSweep=0, bTeleport=1)
