"""Auto-Ausweichen: sieht Trefferzonen kommen, laeuft aus dem Weg, springt darueber und rollt nur, wenn sonst nichts reicht.

Jeder Angriff im Spiel haengt an einem PalAttackFilter mit Angreifer und echten Kollisionszonen. Aus deren Form und
Bewegung laesst sich berechnen, wann und wo sie den Spieler erreichen. Dazu merkt sich der Trainer von jedem Angriff,
was wann wo passiert, und reagiert beim naechsten Mal schon vorher.

In jedem Takt werden alle Laufwege gegen alle Angriffe gleichzeitig durchgerechnet (course.py):
- Normal laufen (3,5 m/s) laedt 20 Ausdauer pro Sekunde auf. Sprinten (5 m/s) kostet 7 pro Sekunde, also nur, wenn es noetig ist.
- Springen kostet 10. Es hilft gegen alles Flache: Ringe, Bodenwellen, Wurfsterne. Dafuer kann man eine Sekunde lang nichts
  mehr aendern, gegen Verfolger und Strahlenbuendel wird deshalb nie gesprungen.
- Eine Rolle kostet 30 von 100, dafuer ignorieren die Trefferflaechen der Figur 0,025 bis 0,325 s nach ihrem Start alle
  Angriffe. Sie kommt erst kurz vor dem Einschlag, und bei Salven so getaktet, dass moeglichst wenige alle abdecken.

Der Vanilla-Modus tut nur, was ein Spieler mit seinen Tasten auch koennte: Eine Rolle geht alle 0,7 s, laesst sich nicht abbrechen
und nur, wenn genug Ausdauer da ist. Faellt sie auf 0, sperrt das Spiel Rolle und Sprint fuer 5 s, das darf nie passieren.

Gelernt wird je Angriff (Zeitpunkte, Orte) und je Effektklasse: wie lange vorher sich ein Einschlag ankuendigt, wie ein
Geschoss nachlenkt, wann ein Zeitzuender hochgeht, wie ein Strahl schwenkt. Feste Muster (Eiszapfen-Faecher) werden als
Ganzes gemerkt. Das steht in angriffe.json.

Schlaegt ein Pal selbst zu, verraet sein Bewegungsablauf den Treffer: Der liegt immer an derselben Stelle der Animation, auch
wenn der Pal vorher unterschiedlich weit rennen musste. Diese Stelle liest der Trainer mit.

Das Gelaende zaehlt mit (land.py): Baeume, Felsen und Abgruende sperren Wege, und Ringe am Hang laufen in ihrer eigenen
Hoehe weiter, also ueber oder unter der Figur.
"""
import math
import struct
import threading
import time

import numpy as np

import course as planner
from course import (BACK, BODY, BURN, FAST, GLIDE, GRAVITY, HORIZON, JOG, ROLLS, SAFE, STEP, TALL, TIMES, VAULT, WAYS,
                    Around, Beam, Blast, Course, Crawler, Digger, Fan, Flying, Follower, Ring, Shot, Stream, Swing, rate, turn)
from features import Feature
from game import world_of
from land import Land
from paths import load, own, save
from layout import LayoutError
from ue_reader import GARBAGE_FLAGS

LEARNED_FILE = own("angriffe.json")
# Nicht in der Reflection, on() holt sie aus ue.layout. Einer Komponente: Mitte, Ausdehnung, Radius und Drehung, Ort (+0x20), Groesse (+0x40).
# UAnimInstance: Liste der laufenden Bewegungsablaeufe, darin die Stelle in Sekunden
BOUNDS = TRANSFORM = CLIPS = CLIP_AT = 0
TWIN = "100", "Raid"           # SpecialCutter und RaidCutter
BIN = 0.05                    # so fein merkt er sich Tempo und Drehung waehrend eines Bewegungsablaufs
JUMP = 110                    # m/s, schneller rennt keiner: dann hat er sich teleportiert
TRAIL = 16                    # und so viele Stellen auf der Bahn eines Schlags
WAVE = "BP_SkillEffect_ExpandingAreaDamageBase_C"  # Bodenwelle: Radius waechst in 0,2 s, trifft nur, wer am Boden ist
SIGHT = 60                    # so weit entfernte Gegner werden beobachtet
AWAY = 300                    # und so weit die, deren Angriff noch laeuft: manche fliegen laengst davon, bevor es einschlaegt
LEAD = 0.12                   # so lange vor dem Einschlag beginnt eine Rolle
SHIELD = 0.025                # so lange nach ihrem Start schuetzt sie, bis SAFE
ROLL_TIME = 0.75              # so lange dauert die ganze Bewegung ohne Abbruch
ROLL_COST = 30                # Ausdauer pro Rolle von 100
JUMP_COST = 10                # und pro Sprung. Sprinten kostet 7 pro Sekunde, normal laufen bringt 20 pro Sekunde zurueck
TIRED = 4                     # so viel bleibt immer uebrig: bei 0 geht 5 s lang weder Rolle noch Sprint
COOLDOWN = 0.7                # so lange nach dem Beginn einer Rolle laesst das Spiel den Spieler nicht wieder rollen
LOW = 1.35                    # was hoeher ist, schafft ein echter Sprung nicht
SHIFT = 3.2                   # ab diesem Tempo in Laufrichtung wechselt er vom Lauf in den Sprint
SPIRAL = 0.5                  # so stark zieht es ihn beim Kreisen naeher an den Gegner, je Meter jenseits von 5 m
THIN = 0.07                   # laeuft er nur so knapp an etwas vorbei, darf er auch rollen: So genau ist keine Vorhersage
ROLL_PRICE = 8                # so viel schlechter wird ein Weg durch eine Rolle bewertet (ein Treffer kostet 20 bis 36)
SLOPE = 6                     # je Meter Hoehenunterschied (ab 0,7 m) wird ein Sprung so viel schlechter bewertet
JUMP_PRICE, SPRING = 4, 0.4   # ebenso fuer einen Sprung, der keine Ausdauer kostet, und so lange vorher kommt er in Frage
REACH = 10.5                  # hoechstens so weit teleportiert er sich, meistens reichen 2 bis 5 m
FEET = 1.08                   # so hoch ueber dem Boden landet er: die Figur ist bis zur Mitte 0,88 m hoch, den Rest zieht das Spiel sofort ab
BLINK = 2                     # so viele Zeitschritte vor dem Treffer springt er. Je spaeter, desto weniger kann der Gegner nachzielen
SPARE = 0.15                  # auch was ihn nur so knapp verfehlen wuerde, ist einen Sprung wert, der kostet ja nichts
AGAIN = 0.06                  # so lange nach einem Sprung stimmen die gelesenen Orte noch nicht wieder
HOME = 5                      # so weit darf das Ausweichen vom Ausgangspunkt wegfuehren, danach zieht es zurueck
LEINE = 4                     # zu Fuss kostet jeder Meter jenseits von LEASH + 2 so viel, ein Treffer 20 bis 36
FAR = 8                       # ab hier rollt er auch mitten durch einen Strahl zurueck nach Hause
LEASH = 12                    # Teleport: weiter weg nur, wenn sonst gar nichts hilft, und auch dann nur ein paar Meter
GUESS = 45                    # m/s, solange die Geschwindigkeit eines frischen Geschosses noch unbekannt ist
WALKING, SPRINTING, ROLLING = (1, 0), (6, 2), (6, 10)  # Bewegungsart und Unterart, 6 = Eigenes
TRIGGER = 0.8                 # so nah an einer liegenden Mine geht sie hoch
TOUCH = 0.5                   # Schwebeminen gehen hoch, wenn man ihnen auf den halben Explosionsradius nahe kommt
HOP, HIGHEST = 6.2, 13.0      # Sprung ueber Bodenwellen: Tempo nach oben, mindestens und hoechstens
LEVEL = {"ShrinkSpeed": 1.8, "ExpandSpeed": 1.45, "Outer": 1.25}  # so hoch muss man ueber die drei Arten von Ringen springen
WIDTH, SPREAD = 1.75, 2.0     # Breite einer Druckwelle ("Outer") und so lange breitet sie sich aus
HIGH = 0.46                   # der echte Sprung ist flacher, da muss der Ring genau unter seinem hoechsten Punkt durch
EASY = 1.5                    # ist der beste Weg im normalen Lauf nicht schlechter als das, wird nicht gesprintet
LEAP, LATE = 0.32, 0.2        # so lange vor einem Ring wird der beste Sprung gesucht, spaetestens dann wird gesprungen
BENDING = 2.0                 # manche Geschosse drehen sich pro Sekunde um HomingStregth mal so viel des Winkels zum Ziel
STEADY = 2.0                  # pull von Verfolgern, die immer gleich schnell sind und erst dicht bei uns langsamer werden
SMALL = 0.7                   # so gross (Radius in Metern) sind die Pals, an denen die Reichweite der Strahlen gelernt wurde
CLINGS = 0.6, 2.5             # haengt eine Kugel mit mindestens diesem Radius so dicht am Gegner, schlaegt er mit dem Koerper zu
LONG = 6.0                    # ab dieser halben Laenge ist ein Strahl ein Laser mit eigener Richtung
SHOCK = 0.1                   # so gross ist ein Ring, der sich nach einem Einschlag ausbreitet, im ersten Moment
FAST_FLAG = "BP_ActionStep_New_Rolling_C"  # unter diesem Namen steht unser Tempo in der Liste des Spiels
# Der Stampfer von Dazemu trifft in einem Rechteck vor ihm, ohne dass das Spiel dafuer eine Zone anmeldet: lernen kann man ihn
# also nicht. Gemessen: dreht sich bis 0,35 s vor dem Knall mit (stop), dann trifft er 0,3 s lang 12,3 m weit, 4 m zu jeder Seite.
UNSEEN = {"319": [{"t": 1.86, "kind": "beam", "r": 4.0, "len": 14.0, "n": 0.3, "k": 4.0, "stop": 0.35, "last": 0.32, "flee": 13.0}]}
FOLLOW = 3.1                  # Strahlen drehen pro Sekunde um das 3,1-fache des Winkels nach, um den man ihnen voraus ist


def rotate(q, v):
    """Vektor v mit dem Quaternion q drehen."""
    x, y, z, w = q
    t = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * t[0] + y * t[2] - z * t[1], v[1] + w * t[1] + z * t[0] - x * t[2],
            v[2] + w * t[2] + x * t[1] - y * t[0])


def yaw(q):
    """Drehung um die Senkrechte (Bogenmass)."""
    x, y, z, w = q
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def game_clock(g, p):
    """Uhr des Spiels statt der des PCs: so stimmen alle Zeiten auch bei Rucklern und in Zeitlupe."""
    ue, world = g.ue, world_of(g.ue, p.pawn)
    try:
        at = world + ue.layout.world_seconds
    except LayoutError:
        return time.monotonic
    return (lambda: ue.f64(at) or 0) if world else time.monotonic


def bow(way):
    """(Tempo, Richtung, Drehung je Sekunde) einer Spur [(Zeit, Ort)], None = zu kurz, zu langsam oder zu ungleichmaessig"""
    if len(way) < 5 or way[-1][0] - way[0][0] < 0.12:
        return None
    (t0, a), (t1, b), (t2, c) = way[0], way[len(way) // 2], way[-1]
    one, two = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    first, pace = math.hypot(*one) / (t1 - t0), math.hypot(*two) / (t2 - t1)
    if not 5 < min(first, pace) or max(first, pace) > min(130, 2 * min(first, pace)):
        return None
    heading = math.atan2(two[1], two[0])
    rate = turn(math.atan2(one[1], one[0]), heading) / ((t2 - t0) / 2)
    return pace, heading + rate * (t2 - t1) / 2, rate


def arc(pos, pace, heading, rate, fall):
    """Weg einer Zone, die gleichmaessig im Kreis fliegt, zu allen TIMES des Planers."""
    way = heading + rate * planner.TIMES
    return np.stack((pos[0] + pace / rate * (np.sin(way) - math.sin(heading)),
                     pos[1] - pace / rate * (np.cos(way) - math.cos(heading)), pos[2] - fall * planner.TIMES), 1)[None]


class Radar:
    """Kennt alle Objekte der gewuenschten Klassen. Neue fallen beim Vergleich der
    Objekttabelle auf (2 ms), das ist viel schneller als jedes Mal zu suchen."""

    def __init__(self, ue, *kinds):
        self.ue, self.kind_of, self.pages, self.changes = ue, {}, [np.empty((0, 3), "<u8")] * 2, 0
        self.table = self.read()
        self.found = {k: set(v) for k, v in ue.find_all(kinds).items()}

    def read(self):
        """Liest abwechselnd in zwei feste Puffer, so ist die vorige Tabelle zum Vergleichen noch da."""
        ue, page, step = self.ue, self.pages[0], self.ue.layout.item_step
        num, chunks = ue.i32(ue.gobjects + 0x14), ue.ptr(ue.gobjects)
        parts = (num + 65535) // 65536
        if len(page) < parts * 65536:
            page = np.zeros((parts * 65536, step // 8), "<u8")
        for c, at in enumerate(struct.unpack(f"<{parts}Q", ue.read(chunks, parts * 8))):
            if not ue.into(at, page.ctypes.data + c * 65536 * step, min(65536, num - c * 65536) * step):
                raise OSError("Objekttabelle nicht lesbar")
        self.pages = [self.pages[1], page]
        return page[:num, ue.layout.item_object // 8]

    def scan(self):
        old, new = self.table, self.read()
        self.table = new
        n = min(len(old), len(new))
        changed = np.nonzero(old[:n] != new[:n])[0]
        for o in np.concatenate((old[changed], old[n:])):
            for known in self.found.values():
                if int(o) in known:
                    known.discard(int(o))
                    self.changes += 1
        for o in np.concatenate((new[changed], new[n:])):
            o = int(o)
            cls = self.ue.cls(o) if o else 0
            if not cls:
                continue
            key = self.ue.ident(cls)
            if key not in self.kind_of:
                names = {self.ue.name(s) for s in self.ue.supers(cls)}
                self.kind_of[key] = next((k for k in self.found if k in names), None)
            kind = self.kind_of[key]
            if kind and not self.ue.is_template(o):
                self.found[kind].add(o)
                self.changes += 1


GAP = 24000  # so viele Bytes zwischen zwei Objekten mitzulesen, geht noch schneller als ein eigener Zugriff


class Herd:
    """Liest dieselben Felder von sehr vielen Objekten auf einmal. Sie liegen im Speicher dicht beieinander, ein paar grosse
    Bloecke sind darum viel schneller gelesen als tausende einzelne Felder."""

    def __init__(self, ue, *fields):
        self.ue, self.fields, self.objects, self.state = ue, fields, np.zeros(0, "<u8"), None

    def read(self, objects, state):
        """Eine Spalte je Feld, dazu die Objekte in derselben Reihenfolge. state aendert sich, sobald die Menge eine andere ist."""
        if state != self.state:
            self.state = state
            self.objects = all_ = np.sort(np.fromiter(objects, "<u8", len(objects))).astype(np.int64)
            start = np.flatnonzero(np.diff(all_, prepend=-GAP - 1) > GAP)  # hier beginnt ein neuer Block
            end = np.append(start[1:], len(all_))
            long = all_[end - 1] - all_[start] + max(self.fields) + 8 + 15 & ~15
            at = np.cumsum(long) - long
            self.blocks = list(zip(all_[start].tolist(), at.tolist(), long.tolist()))
            self.buffer = np.zeros(int(long.sum()) // 8 + 2, "<u8")
            spots = all_ + np.repeat(at - all_[start], end - start)
            self.index = [(spots + f) // 8 for f in self.fields]
        base = self.buffer.ctypes.data
        for lo, at, long in self.blocks:
            if not self.ue.into(lo, base + at, long):  # eine Seite dazwischen fehlt: dann eben einzeln
                self.buffer[at // 8:(at + long) // 8] = 0
                for o in self.objects[np.searchsorted(self.objects, lo):np.searchsorted(self.objects, lo + long)]:
                    for f in self.fields:
                        self.ue.into(int(o) + f, base + at + int(o) - lo + f, 8)
        return self.objects, *(self.buffer[i] for i in self.index)


# ---------------------------------------------------------------- Geometrie
def along(line, spot):
    """Abstand eines Orts zu einem Streckenzug und das naechste Stueck davon."""
    best = (9e9, 0)
    for i, ((ax, ay), (bx, by)) in enumerate(zip(line, line[1:])):
        dx, dy = bx - ax, by - ay
        k = max(0.0, min(1.0, ((spot[0] - ax) * dx + (spot[1] - ay) * dy) / max(dx * dx + dy * dy, 1e-9)))
        best = min(best, (math.hypot(ax + k * dx - spot[0], ay + k * dy - spot[1]), i))
    return best


def straight(line):
    """Vereinfacht einen Streckenzug auf wenige gerade Stuecke (hoechstens 0,6 m daneben)."""
    if len(line) < 3:
        return line
    far, i = max((along([line[0], line[-1]], q)[0], i) for i, q in enumerate(line))
    return [line[0], line[-1]] if far < 0.6 else straight(line[:i + 1])[:-1] + straight(line[i:])


def free_beam(zone, now, angle, left, last, top):
    """Ein Strahl, der von selbst schwenkt: noch kurz so schnell weiter wie eben, und zwar um sein eigenes Ende."""
    half, (since, before, _) = math.hypot(*zone.half), next((t for t in reversed(zone.turns) if now - t[0] > 0.04), zone.turns[0])
    rate = turn(before, angle) / (now - since) if now - since > 0.025 else 0.0
    return Beam(zone.attacker, x=zone.pos[0] - half * math.cos(angle), y=zone.pos[1] - half * math.sin(angle), angle=angle, width=zone.radius,
                length=2 * half, follow=0.0, turns=rate * np.minimum(planner.TIMES, 0.3), left=left, last=last, zone=zone,
                tired=zone.fled > 1, top=top)


class Zone:
    """Eine Trefferzone von oben gesehen: Strecke mit Radius (Kugel = Strecke der Laenge 0). Meter relativ zum Spieler."""

    def __init__(self, now, body=False, aimed=False):
        self.born, self.body, self.aimed = now, body, aimed
        self.on = self.ever = self.learned = self.bullet = self.beam = False
        self.event, self.over = None, False   # gelerntes Ereignis dazu, schon wieder erloschen
        self.counted = self.spewed = False    # als Schuss gezaehlt, siehe hail() und spew()
        self.perched = None  # siehe perches(): schiesst in so vielen Sekunden
        self.sorted, self.shot = False, None  # siehe perches(): Herkunft geprueft, selbst schon geschossen und wohin
        self.launched = self.first = None     # wann losgeflogen, wann zum ersten Mal scharf
        self.track, self.fled = [], 0
        self.clung, self.leapt = 0, 0  # so oft hat es uns gleich nach einem Sprung wieder bedroht, zuletzt wann
        self.trail = []                       # laengere Spur, um Kurven zu erkennen
        self.pulls, self.pull = [], 0.0       # zieht uns wie an einem Gummiband hinterher: Tempo = Abstand mal pull
        self.farthest, self.swift, self.slack = 0, 0, now  # dabei groesster Abstand, hoechstes Tempo, seit wann langsamer als gedacht
        self.bearing, self.paces = 0.0, []    # in welcher Richtung wir am Anfang lagen und ihr letztes Tempo
        self.heading = 0.0                    # wohin sie am Anfang lief: ein Schuss fliegt geradeaus, ein Verfolger dreht mit
        self.sways, self.spray = [], 0.0      # nur Strahlen: letzte Richtungen und wie weit sie zufaellig streuen
        self.pos, self.half, self.radius, self.tall = (0, 0, 0), (0, 0), 0, 0
        self.speed, self.fall = (0, 0), 0
        self.motor, self.kind, self.start = None, "", (0, 0, 0)  # Antrieb laut Spiel, Klasse, Abschussort
        self.yaw = 0.0                        # Drehung des Effekts
        self.lift, self.swings = 0.0, []      # Anstieg bis ans Ende, Schwenks [(Sekunden, Winkel seit Beginn, Ort, Richtung)]
        self.snap = None                      # Lage im Moment, als sie scharf wurde
        self.parent = ""                      # Klasse, aus der sie genau hier entstanden ist, etwa ein fallender Kristall
        self.hull = 0                         # echte Trefferflaeche eines Geschosses, das keine Zone anmeldet
        self.hovers = self.flew = self.marks = self.crowded = False
        self.finish = self.size = 0           # wann erloschen und wie gross sie da war
        self.strike = None                    # Eintrag im Bewegungsablauf des Gegners, falls er selbst zuschlaegt
        self.within, self.since = "", 0       # in welchem Bewegungsablauf und seit wann
        self.cue, self.blow = None, None      # bei Explosionen neben dem Gegner: Stelle im Ablauf und Eintrag dazu
        self.soon = False                     # was sie ankuendigt, kam diesmal viel frueher als sonst
        self.shift = self.near = 0.0          # nur Strahlen: so weit links der Mitte und so weit vor dem Gegner beginnt er
        self.early = 0                        # nur Strahlen: so schnell drehte sich der Gegner vor dem Schuss nach
        self.rest = 0                         # liegt seit dieser Zeit am Boden und ist noch nicht explodiert
        self.until = None                     # nur bei vorausgesagten Zonen
        self.under = False                    # erschien genau unter uns
        self.tilts, self.cross = [], 0        # nur Strahlen: so hoch ging er zuletzt ueber uns hinweg, seit wann trifft er
        self.dug = None                       # brach nach diesem Einschlag aus dem Boden
        self.used = False                     # liegt noch da, ist aber schon explodiert
        self.root = 0                         # kriecht seit diesem Einschlag sichtbar auf uns zu und bricht dann aus
        self.pool = 0.0                       # so gross ist die Giftpfuetze
        self.drawn = []                       # nur Strahlen: wo ihr Ende ueber den Boden zog
        self.low = 0                          # nur Strahlen: wann er zuletzt gleich vor dem Gegner im Boden endete
        self.steep = None                     # nur Strahlen: von wann bis wann er steil nach unten zeigte
        self.lifts = []                       # und unter welchem Winkel zuletzt, denn gleich hebt er sich wieder
        self.above = False                    # nur Strahlen: ging erst einmal ueber uns hinweg
        self.settled = 0                        # wann sie an ihren Platz sprang: vorher liegt sie irgendwo, danach steht der Einschlag fest
        self.held, self.tag = None, ""        # wo sie am Gegner hing, als sie scharf wurde, und welches Glied sie ist

    def update(self, now, pos, radius, on, me=(0, 0, 0), half=(0, 0), tall=None):
        """pos und me in Weltkoordinaten: unsere eigenen Rollen duerfen nicht als Bewegung der Zone zaehlen."""
        if on and not self.ever:
            self.first = now
        self.ever = self.ever or on
        self.pos, self.radius, self.on = tuple(a - b for a, b in zip(pos, me)), radius, on
        self.half, self.tall = half, radius if tall is None else tall
        if self.track and pos != self.track[-1][1] and not (self.ever or self.motor or self.bullet or self.beam) and now - self.born > 0.3 \
                and math.dist(pos, self.track[-1][1]) > max(1.5, 60 * (now - self.track[-1][0])):
            self.settled, self.track, self.trail, self.launched, self.speed, self.fall = now, [], [], None, (0, 0), 0
        if not self.track or pos != self.track[-1][1]:  # Positionen aendern sich nur einmal pro Bild
            self.track = [x for x in self.track if now - x[0] < 0.06 + planner.LAG][-5:] + [(now, pos)]
            self.trail = [x for x in self.trail if now - x[0] < 0.31] + [(now, pos)]
        elif now - self.track[-1][0] > 0.06 + planner.LAG:
            self.track = [(now, pos)]
            self.speed, self.fall, self.trail = (0, 0), 0, []  # steht still
            if not self.ever and not self.motor and not self.bullet:
                self.launched = None  # flog nicht los, sondern sprang nur an seinen Platz
        (t0, a), (t1, b) = self.track[0], self.track[-1]
        flat = math.hypot(*self.pos[:2])
        if t1 - t0 > 0.012:  # kuerzer als ein Bild waere die Schaetzung wertlos
            self.speed = tuple((b[i] - a[i]) / (t1 - t0) for i in (0, 1))
            self.fall = (a[2] - b[2]) / (t1 - t0)
            if (on or not self.ever) and self.launched is None and flat > 1.5 and 12 < math.hypot(*self.speed) < (300 if self.straight() else 130):
                self.launched, self.start = t0, self.pos
        elif self.aimed and now == self.born and radius < 1.2 < flat:  # frisches Geschoss: kommt vermutlich direkt auf uns zu
            self.speed = -self.pos[0] / flat * GUESS, -self.pos[1] / flat * GUESS

    def curve(self):
        """Fliegt die Zone schon eine Weile im Bogen? Wie bow(), sonst None"""
        path = bow(self.trail)
        return path if path and 0.4 < abs(path[2]) < 4 else None

    def whirl(self):
        """Fliegt sie gerade eine enge Kurve, wie ein Bumerang? Dafuer reichen drei Schritte. Wie bow(), sonst None"""
        way = [self.trail[-1]] if self.trail else []
        for step in reversed(self.trail[:-1]):
            if len(way) < 3 and way[-1][0] - step[0] > 0.004:
                way.append(step)
        if len(way) < 3:
            return None
        (t2, c), (t1, b), (t0, a) = way
        if t2 - t0 > 0.12:
            return None
        one, two = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        pace = (math.hypot(*one) + math.hypot(*two)) / (t2 - t0)
        heading = math.atan2(two[1], two[0])
        rate = turn(math.atan2(one[1], one[0]), heading) / ((t2 - t0) / 2)
        return (pace, heading + rate * (t2 - t1) / 2, rate) if 20 < pace < 160 and 2.5 < abs(rate) < 20 else None

    def glides(self):
        """Bleibt sie seit einer Weile genau auf gleicher Hoehe?"""
        heights = [spot[2] for _, spot in self.trail]
        return len(heights) > 3 and self.trail[-1][0] - self.trail[0][0] > 0.09 and max(heights) - min(heights) < 0.02

    def straight(self):
        """Zweimal hintereinander in dieselbe Richtung: das ist ein sehr schnelles Geschoss und kein Teleport."""
        if len(self.track) < 3:
            return False
        a, b, c = (p for _, p in self.track[-3:])
        one, two = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(b, c)]
        return sum(p * q for p, q in zip(one, two)) > 0.98 * math.hypot(*one) * math.hypot(*two) > 1

    def gap(self):
        """Abstand des Koerpers zur Zone, negativ = drin."""
        x, y = -self.pos[0], -self.pos[1]
        hx, hy = self.half
        size = hx * hx + hy * hy
        if size > 0.01:
            k = max(-1.0, min(1.0, (x * hx + y * hy) / size))
            x, y = x - k * hx, y - k * hy
        return math.hypot(x, y) - self.radius - BODY

    def ahead(self):
        """So lang ist sie von oben gesehen."""
        return 2 * (math.hypot(*self.half) + self.radius)

    def height(self):
        """Senkrechter Abstand zum Koerper, negativ = auf gleicher Hoehe."""
        return abs(self.pos[2]) - self.tall - TALL


# ---------------------------------------------------------------- Funktion
def first_of(threats, way):
    """Wann der erste Treffer auf diesem Weg kommt."""
    return min((t.first[way] for t in threats if t.first is not None), default=9.0)


class AutoDodge(Feature):
    key, label = "dodge", "Auto-Ausweichen"
    hint, interval, thread = "Bringt dich rechtzeitig aus dem Weg, die Arten sind unten erklärt", 0, "fast"
    CHOICES = (("Aus", None), ("Vanilla", "walk"), ("Teleport", "blink"), ("Beides", "both"))
    scale = "walk"
    current = None  # der laufende Schalter, fuer Zeitlupe und Konter

    @property
    def vanilla(self):
        """Nur, was ein Spieler mit seinen Tasten auch koennte: siehe rollable(), hopping() und walk()."""
        return self.scale == "walk"

    def __init__(self):
        self.radar, self.borrowed, self.dodges = None, 0, 0
        self.culprits = []  # wer uns gerade zum Ausweichen gezwungen hat

    # ---------- Ein und aus ----------
    def on(self, g, p):
        global BOUNDS, TRANSFORM, CLIPS, CLIP_AT
        ue = g.ue
        BOUNDS, TRANSFORM, CLIPS, CLIP_AT = ue.layout.bounds, ue.layout.transform, ue.layout.clips, ue.layout.clip_at
        self.radar = Radar(ue, "PalCharacter", "PalAttackFilter", "ProjectileMovementComponent", "PalHitFilter")
        self.characters, self.filters, engines, self.plain = self.radar.found.values()
        self.plain -= self.filters  # einfache Filter: manche Schlaege rechnen ihren Schaden im Skript aus
        self.engines, self.engine_of, self.flights = engines, {}, {}  # Antriebe, {Geschoss: Antrieb}, dieser Takt
        self.wakes = []  # wo zuletzt ein Strahl ueber den Boden zog: [(Zeit, Strecke, Klasse, Gegner)], manchmal bricht er dort auf
        self.stood = {}   # wo die Pals zuletzt standen: {Pal: (Zeit, x, y, Tempo)}
        self.leaps = {}   # wann die Zonen dieser Klasse an ihren Platz sprangen: {(Gegner, Klasse): Zeit}
        self.strays = set()  # Einschlaege, die jemand anderem galten: {(Zeit, Gegner)}
        self.embers = []  # wo zuletzt ein Geschoss einschlug: [(Zeit, Ort in der Welt, Klasse, Gegner)], manche explodieren spaeter
        self.zones, self.near, self.moves, self.parts, self.waza_class = {}, {}, {}, {}, {}
        self.lost = []   # [(Zeit, Zone)], gerade erst verschwunden
        self.shots = {}  # {Gegner: [(Zeit, Tempo)]}, seine letzten Schuesse
        self.perch = {}  # Klasse schwebender Kugeln: nach welchen Zeiten sie bisher schossen
        self.spews = {}  # {Gegner: [(Zeit, Reichweite)]}, was zuletzt scharf direkt neben ihm erschien
        self.tails = []  # [(Gegner, Angriff)], schon vom naechsten Angriff abgeloest, aber die Folgen kommen erst noch
        self.run, self.leads, self.tracks, self.g = (0, 0), {}, {}, g
        self.clip_names, self.frames, self.frame, self.seen = {}, [], 0, 0
        self.effects, self.shapes, self.effect_class, self.bends, self.limits, self.spent, self.pulls, self.storms = {}, {}, {}, {}, {}, {}, {}, {}
        self.alarm = self.next_look = self.scanned = self.last_roll = self.last_jump = 0
        self.offset, self.last_me, self.floor, self.terrain, self.echoes, self.aloft = [0, 0], None, 0, None, [], False
        self.past, self.threats, self.beams, self.avoid, self.close, self.user = [], [], [], [], [], 0
        self.rays, self.eye = [], None  # die Strahlen des vorigen Bildes und wo wir da standen
        self.sheaf = False
        self.fans = {}  # Gegner, deren Strahlen von selbst durch einen Faecher schwenken: Ort und (Mitte, von, bis)
        self.walking = self.since = self.busy = self.dodged = self.changed = 0  # wann zuletzt gelaufen, losgelaufen, bedroht, ausgewichen
        self.landing = 0    # bis dahin sind wir nach einem gezielten Sprung noch in der Luft
        self.nearing = 0  # ab wann wieder geprueft wird, ob es naeher am Ausgangspunkt geht
        self.blinked, self.blinks, self.start = 0, 0, None  # letzter Teleport, wie viele, und wo wir vor dem ersten standen
        self.wary, self.sure = 0, 0  # wie viele Spruenge kurz hintereinander noetig waren, und bis wann feststeht, dass einer hilft
        self.way = WAYS[0]  # Laufrichtung
        self.fast, self.measured, self.alphas = False, 0, []
        self.stride, self.pace = 1.0, FAST  # so viel schneller oder langsamer als normal (Gepaeck, "Tempo ×2"), und wie schnell er laufen will
        self.toll, self.before, self.loose, self.rushing = ROLL_COST, None, True, False  # Ausdauer pro Rolle, wie viel vor der letzten da war, darf er rollen?
        self.life, self.aches = None, []  # letzter Stand der HP und die letzten Verluste [(Zeit, wie viel, Eintrag)], siehe ache()
        self.watched, self.watching = set(), 0
        self.learned = load(LEARNED_FILE, {})  # {Angriff: [Ereignis, ...]}
        self.learned.update({waza: [dict(e) for e in events] for waza, events in UNSEEN.items()})
        for events in self.learned.values():
            if isinstance(events, list):  # frueher galten Hoerner und Wirbel am Gegner als kurze Strahlen
                events[:] = [e for e in events if e["kind"] != "beam" or e["r"] < CLINGS[0] or e["len"] > CLINGS[1]]
        self.unsaved, self.fresh = 0, set()  # Angriffe, die er in dieser Sitzung zum ersten Mal sah
        props = lambda n: {k: v[0] for k, v in ue.props(ue.find_object(n)).items()}
        self.m_speed, motor = props("MovementComponent")["Velocity"], props("ProjectileMovementComponent")
        self.m_at = [motor[n] - self.m_speed for n in ("MaxSpeed", "ProjectileGravityScale", "HomingAccelerationMagnitude",
                                                       "HomingTargetComponent", "bIsHomingProjectile")]
        # {Effektklasse: {Merkmal: Wert}}, die wichtigsten Merkmale:
        # r, burn: Radius und Dauer der Explosion. arm: so lange vorher ist der Einschlag schon markiert
        # last: spaetestens dann, late: fruehestens, wenn ihr niemand nahe kam. fuse: liegt so lange als Mine
        # drop, latest: explodiert genau hier nach so langer Zeit (fruehestens, spaetestens), mit Radius size (oder grow mal dem
        # eigenen) fuer after Sekunden. timed, life: explodiert spaetestens nach so vielen Sekunden im Flug
        # wait, v: schwebt erst und fliegt dann so schnell los. home, cone: lenkt so lange und bis zu diesem Winkel nach
        # l, a: nach beiden Seiten so weit in dieser Richtung. swing, lever: schwenkt (Grad alle 0,1 s) um einen Punkt so weit neben der Mitte
        # by: bei diesen Angriffen. ring: danach laeuft ein Ring mit diesem Radius, dieser Breite und diesem Tempo los
        self.kinds = self.learned.setdefault("_", {})
        for info in self.kinds.values():
            if isinstance(info.get("v"), list) and max((v for v in info["v"] if v), default=0) > JUMP:
                del info["v"]  # in frueheren Fassungen zaehlten Teleports mit
        flt = props("PalAttackFilter")
        self.f_parts, self.f_attacker = flt["BoundPrimitiveComponents"], flt["Attacker"]
        self.zone_herd, self.fx_herd = Herd(ue, self.f_parts, self.f_parts + 8, self.f_attacker, ue.layout.outer), Herd(ue, ue.layout.outer)
        self.c_enabled = props("PrimitiveComponent")["BodyInstance"] + props("BodyInstance")["CollisionEnabled"]
        self.a_target = props("PalActionBase")["DynamicParameter"] + props("ActionDynamicParameter")["ActionTarget"]
        self.a_waza = props("PalActionWazaBase")["WazaID"]
        self.e_idle = props("PalSkillEffectBase")["bIsInactiveInObjectPool"]
        self.root = ue.ptr(ue.off(p.pawn, "RootComponent"))
        self.c_parent = ue.off(self.root, "AttachParent") - self.root
        self.mode, self.velocity = ue.off(p.move, "MovementMode"), ue.off(p.move, "Velocity")
        self.steer, self.push = ue.off(p.pawn, "ControlInputVector"), ue.off(p.move, "MaxAcceleration")
        self.steered = ue.off(p.pawn, "LastControlInputVector")
        self.stamina, self.spent_out = ue.off(p.comp, "SP"), ue.off(p.comp, "IsSPOverheat")
        self.cooler = self.find_cooler(g, p)
        responses = props("PrimitiveComponent")["BodyInstance"] + props("BodyInstance")["CollisionResponses"] + 15  # Angriffe
        self.shield = next((c + responses for c in ue.find_instances("PrimitiveComponent", p.pawn)
                            if ue.name(c).startswith("PalBodyParts")), 0)
        self.clock = game_clock(g, p)
        if ue.f32(self.push) > 5000:  # Rest von einem aelteren Trainer, der noch die Beschleunigung aenderte
            ue.w_f32(self.push, 2048)
        g.inv.call(p.move, "SetWalkSpeedMultiplier", flagName=FAST_FLAG, Speed=1.0)
        AutoDodge.current = self
        self.terrain, self.rough = Land(g, p), np.zeros((0, 4))
        threading.Thread(target=self.survey, args=(g, self.terrain), daemon=True).start()

    def off(self, g, p):
        AutoDodge.current = self.terrain = None
        if not self.radar:
            return
        g.inv.hold(p.pawn, self.steer, (0, 0, 0), 0)
        self.hurry(g, p, False)
        self.give_back(g, p)
        self.save()
        self.radar = None

    def give_back(self, g, p):
        """Die Ausdauer war nur fuer eine Rolle geliehen."""
        if self.borrowed:
            self.borrowed = 0
            g.ue.w_u8(g.ue.off(p.comp, "bIsInfinitySP"), 0)

    # ---------- Beobachten ----------
    def tick(self, g, p):
        frame = g.inv.frame()
        if frame == self.frame:
            return  # erst das naechste Bild bringt etwas Neues, mittendrin passen Uhr und Orte nicht zusammen
        now, count = self.clock(), frame - self.frame
        if 0 < count < 10 and 0.004 < (now - self.seen) / count < 0.1:
            self.frames = self.frames[-20:] + [(now - self.seen) / count]
            planner.tune(sorted(self.frames)[len(self.frames) // 2])
        self.frame, self.seen = frame, now
        if self.borrowed and now > self.borrowed:
            self.give_back(g, p)
        fight = now < self.alarm
        self.interval = 0 if fight else 0.012
        if now - self.scanned > (0.008 if fight else 0.5):
            self.scanned = now
            self.radar.scan()
            owners = {v: k for k, v in self.engine_of.items()}
            self.engine_of = {owners.get(m) or g.ue.outer(m): m for m in self.engines}
        me = struct.unpack("<3d", g.ue.read(self.root + BOUNDS, 24))
        own = now - self.blinked < 0.2  # das war unser eigener Teleport
        tail = max(0.1, 0.02 + 9 * sorted(self.frames)[len(self.frames) // 2]) if self.frames else 0.15  # so lange wirkt unser letzter Tastendruck nach
        if now > self.alarm + 60 or self.last_me and math.dist(me, self.last_me) > (1300 if own else 400):  # lange Ruhe oder weit gereist
            self.offset, self.start = [0, 0], None
        elif own or now - self.last_roll < ROLL_TIME + 0.1 or now - self.walking < tail or now < self.landing:  # eigene Schritte des Spielers zaehlen nicht
            self.offset = [o + (a - b) / 100 for o, a, b in zip(self.offset, me, self.last_me)]
        elif any(struct.unpack("<2d", g.ue.read(self.steered, 16))):
            self.user, self.offset, self.start = now, [0, 0], None  # der Spieler laeuft selbst, ab hier gilt der neue Ort
        if self.start:  # genauer als aufsummiert, und wer weggeschoben wurde, findet trotzdem zurueck
            self.offset = [me[0] / 100 - self.start[0], me[1] / 100 - self.start[1]]
        mode = tuple(g.ue.read(self.mode, 2))
        self.aloft = mode[0] == 3
        if not self.aloft:
            self.floor = me[2] / 100 - TALL
        self.jolt = math.dist(me[:2], self.last_me[:2]) / 100 if self.last_me and not own else 0
        if me != self.last_me or not self.past or now - self.past[-1][0] > 0.1:  # auch wer steht, war gerade eben noch hier
            self.past = [x for x in self.past if now - x[0] < 3] + [(now, me[0] / 100, me[1] / 100)]
        self.last_me = me
        if now >= self.next_look:
            self.next_look = now + 0.15
            self.look_around(g, p, me)
        self.rays = [(b, (self.eye[0] - me[0]) / 100, (self.eye[1] - me[1]) / 100) for b in self.beams if b.zone] if self.eye else []
        self.eye = me
        self.threats, self.beams, self.avoid, self.close, self.flights, self.fans = [], [], [], [], {}, {}
        self.sheaf = False  # drei oder mehr Strahlen vom selben Gegner zugleich
        self.shove = None  # wohin uns gleich ein Hindernis schiebt, das unter uns entsteht
        self.echoes = []  # Ringe von Einschlaegen, die erst noch kommen: zaehlen nur fuer Spruenge
        self.watch_attackers(g, p, me, now)
        if now > self.alarm:
            if now - self.measured > 3 and mode == WALKING:
                self.measured, self.stride = now, min(max(g.inv.call(p.move, "GetMaxSpeed") / 100 / JOG, 0.2), 4)
            self.zones.clear()
            self.leads.clear()
            if self.fast:
                self.hurry(g, p, False)
            self.save()
            return
        self.run = run = [v / 100 for v in struct.unpack("<2d", g.ue.read(self.velocity, 16))]
        self.watch_zones(g, p, me, now)
        self.ache(g, p, me, now)
        if any((z.on or not z.ever) and now - z.born < 30 for z in self.zones.values()):
            self.alarm = max(self.alarm, now + 1.5)  # es ist noch etwas unterwegs, auch wenn der Gegner laengst fertig ist
        since = now - self.last_roll
        self.loose = self.rollable(g, since)
        if self.vanilla:
            over = since > COOLDOWN - 0.05  # sie rollt immer ganz aus
        elif self.shield:
            safe = g.ue.u8(self.shield) != 1  # 0 = die Rolle schuetzt noch
            over = since > 0.1 + planner.LAG + planner.DELAY and not safe
            if since < 0.3 + planner.DELAY + planner.FRAME and mode == ROLLING:
                over = False  # so kurz nach der vorigen Rolle schuetzt die naechste gar nicht, und die uebernaechste dann auch nicht
        else:
            over = since > SAFE + 0.02 + planner.LAG
        # nur zu Fuss: beim Gleiten, Klettern, Schwimmen oder Reiten einzugreifen, waere gefaehrlicher als jeder Angriff
        ready = over and (mode in (WALKING, SPRINTING) or mode == ROLLING and since < ROLL_TIME)
        self.collect(now)
        self.rough = self.terrain.near([v / 100 for v in me])
        if ready:
            self.steer_clear(g, p, me, now, run, mode)
        elif self.scale != "walk" and over and mode[0] == 3 and me[2] / 100 - TALL - self.floor < 3:  # auch aus einem Sprung heraus
            threats = [t for t in self.threats if not isinstance(t, Ring)] if now < self.landing else self.threats
            course = Course.walk(run, run)
            self.flash(g, p, me, now, course.pos[0], self.judge(course, threats)[1][0], run)
        elif self.scale != "walk" and not over and mode == ROLLING and since > 0.08:  # noch schuetzt die Rolle, aber vielleicht nicht lange genug
            course = Course.walk(run, run)
            due = self.judge(course)[1][0]
            if since + due > SAFE - 0.03:
                self.flash(g, p, me, now, course.pos[0], due, run)

    def look_around(self, g, p, me):
        """Freie Pals und NPCs in Sichtweite, gefangene Pals gehoeren immer einem Spieler."""
        ue, near = g.ue, {}
        busy = {z.attacker for z in self.zones.values()} | {c for c, m in self.moves.items() if self.seen - m["start"] < 9}
        for c in self.characters:
            if c == p.pawn:
                continue
            if c not in self.parts:
                try:
                    comp = ue.ptr(ue.off(c, "CharacterParameterComponent"))
                    par = ue.ptr(ue.off(comp, "IndividualParameter")) if comp else 0
                    root, action = ue.ptr(ue.off(c, "RootComponent")), ue.ptr(ue.off(c, "ActionComponent"))
                    if not (par and root and action):
                        continue  # wird gerade erst geladen
                    seat = any(ue.read(ue.off(par, "SaveParameter", "SlotId"), 16) or b"")  # Lager-Pals haben keinen Besitzer, aber einen Platz
                    alpha = ue.fname(ue.off(par, "SaveParameter", "CharacterID")).lower().startswith(("boss_", "gym_", "raid_"))
                    mesh = ue.ptr(ue.off(c, "Mesh"))
                    self.parts[c] = root + BOUNDS, ue.off(par, "SaveParameter", "SlotId" if seat else "OwnerPlayerUId"), \
                        ue.off(par, "SaveParameter", "IsPlayer"), ue.off(action, "CurrentAction"), alpha, \
                        ue.off(mesh, "AnimScriptInstance") if mesh else 0, mesh and mesh + BOUNDS + 48
                except (KeyError, TypeError, struct.error):
                    continue  # halb geladen oder gerade geloescht: einer allein darf das Ausweichen nicht aufhalten
            pos, owner, is_player, action = self.parts[c][:4]
            raw = ue.read(pos, 24)
            if raw and math.dist(struct.unpack("<3d", raw), me) < (AWAY if c in busy else SIGHT) * 100 \
                    and ue.read(owner, 16) == bytes(16) and not ue.u8(is_player):
                near[c] = action
        self.near = near
        self.alphas = [self.relative(ue, c, me)[:2] for c in near if self.parts[c][4] and not ue.ptr(near[c])]
        self.parts = {c: v for c, v in self.parts.items() if c in self.characters}
        self.moves = {c: v for c, v in self.moves.items() if c in near}

    def relative(self, ue, c, me):
        raw = ue.read(self.parts[c][0], 24)
        return [(a - b) / 100 for a, b in zip(struct.unpack("<3d", raw), me)] if raw else (99, 99, 99)

    def muzzle(self, ue, c):
        """Gelernt sind Strahlen an kleinen Pals. Bei einem grossen beginnen sie weiter vorn und reichen um so viel weiter."""
        raw = ue.read(self.parts[c][6], 8) if c in self.parts and self.parts[c][6] else None
        return min(max(0.0, 0.45 * (struct.unpack("<d", raw)[0] / 100 - SMALL)), 8.0) if raw else 0.0

    def watch_attackers(self, g, p, me, now):
        """Merkt sich laufende Angriffe und sagt bekannte voraus."""
        ue = g.ue
        if time.monotonic() - self.watching > 0.2:
            self.watched = set()  # wir haben eine Weile nicht hingesehen
        self.watching = time.monotonic()
        for c, address in self.near.items():
            action, move, fresh = ue.ptr(address), self.moves.get(c), c in self.watched
            name = action and ue.raw_name(action)  # der naechste Angriff liegt oft an derselben Adresse, heisst aber anders
            if action and (not move or move["action"] != action or move["name"] != name):
                cls = ue.ident(ue.cls(action))
                if cls not in self.waza_class:
                    self.waza_class[cls] = ue.isa(action, "PalActionWazaBase")
                if self.waza_class[cls]:
                    if move and move["me"]:
                        self.tails.append((c, move))
                        self.keep(move)
                    goal = ue.ptr(action + self.a_target)
                    self.moves[c] = move = {"action": action, "name": name, "start": now, "waza": str(ue.u16(action + self.a_waza)),
                                            "me": goal == p.pawn and fresh, "rival": goal if goal != c and goal in self.parts else 0, "done": set()}
                    if move["waza"] == TWIN[0]:  # zwei verschiedene Attacken mit derselben Nummer
                        kind = ue.name(ue.cls(action))
                        self.note("action@" + TWIN[0], **{kind: (max, 1)})
                        move["waza"] += "b" if TWIN[1] in kind else ""
                    move["new"] = not self.learned.get(move["waza"])  # sonst ist der Beginn unbekannt
            self.watched.add(c)
            if not move:
                continue
            if action == move["action"]:
                self.alarm = max(self.alarm, now + 5)  # Geschosse fliegen nach dem Angriff noch weiter
                if move["rival"] and ue.ptr(action + self.a_target) == p.pawn:
                    move["rival"] = 0  # hat es sich anders ueberlegt und meint jetzt uns
                if move["me"]:
                    self.watch_clip(ue, c, move, me, now)
                    self.look_up(ue, c, me)
                    self.plunge(ue, c, move, me, now)
            else:
                self.keep(move)
            if move["me"] and now - move["start"] < 12:
                self.aligned(move)
                for i, event in enumerate(self.learned.get(move["waza"], ())):
                    if i not in move["done"]:
                        self.expect(g, p, c, move, i, event, me, now)
                if move["new"] and action == move["action"]:
                    self.beware(ue, c, me)
        self.tails = [(c, m) for c, m in self.tails if c in self.near and now - m["start"] < 9]
        for c, move in self.tails:
            self.aligned(move)
            for i, event in enumerate(self.learned.get(move["waza"], ())):
                if i not in move["done"] and event["kind"] in ("spot", "haunt"):
                    self.expect(g, p, c, move, i, event, me, now)
        self.hail(ue, me, now)
        self.perches(me, now)
        if self.scale != "walk":
            self.spew(ue, me, now)

    def foreign(self, zone):
        """Gilt der Angriff jemand anderem, etwa einem Pal? Dann kommt nichts davon hinter uns her. Treffen kann es uns trotzdem,
        wenn wir im Weg stehen."""
        return bool((zone.move or self.moves.get(zone.attacker) or {}).get("rival"))

    def ache(self, g, p, me, now):
        """Schaden, zu dem nichts Sichtbares passt: Manche Attacken rechnen ihren Treffer nur im Skript aus. Kommt er zweimal gleich
        lange nach dem Beginn, dann weicht er beim naechsten Mal schon vorher aus."""
        hp = (g.ue.i64(p.save("Hp")) or 0) / 1000
        lost, self.life = (self.life or hp) - hp, hp
        if lost < 0.5 or not hp:
            return
        steady = next((a for a in self.aches if abs(now - a[0] - 1) < 0.07 and abs(a[1] - lost) < 0.3 * lost + 1), None)
        note = None
        if steady:  # Gift oder Feuer, das jede Sekunde weiter brennt, hat mit dem Angriff nichts mehr zu tun
            if steady[2]:
                steady[2][0].remove(steady[2][1])
        else:
            guilty = [(c, m) for c, m in (*self.moves.items(), *self.tails) if m["me"] and now - m["start"] < 11]
            if len(guilty) == 1 and not self.explained(now):
                note = self.recall(g.ue, *guilty[0], me, now)
        self.aches = [a for a in self.aches if now - a[0] < 1.2] + [(now, lost, note)]

    def explained(self, now):
        """Ist gerade etwas Scharfes bei uns, oder eben erst dort verschwunden?"""
        for z in (*(z for z in self.zones.values() if z.on), *(z for when, z in self.lost if now - when < 0.15)):
            size = z.half[0] ** 2 + z.half[1] ** 2
            k = max(-1, min(1, -(z.pos[0] * z.half[0] + z.pos[1] * z.half[1]) / size)) if size > 0.01 else 0
            if math.hypot(z.pos[0] + k * z.half[0], z.pos[1] + k * z.half[1]) < z.radius + BODY + 1:
                return True
        return False

    def recall(self, ue, c, move, me, now):
        """Merkt sich den Treffer. Liefert (Liste, Eintrag), damit er sich wieder streichen laesst."""
        t, (x, y, _) = now - move["start"], self.relative(ue, c, me)
        known = self.learned.get(move["waza"], [])
        if t < 0.2 or any(e["kind"] not in ("sky", "far") and abs(e["t"] - t) < 0.15 for e in known):
            return None  # das war schon bekannt, es hat nur nicht gereicht
        pains = self.kinds.setdefault("pain@" + move["waza"], {}).setdefault("felt", [])
        note = [round(t, 3), round(math.hypot(x, y), 1)]
        same = [q for q in pains if abs(q[0] - t) < 0.05]
        pains.append(note)
        del pains[:-8]
        self.unsaved += 1
        if same and len(known) < 16:
            when, far = sum(q[0] for q in (*same, note)) / (len(same) + 1), max(q[1] for q in (*same, note))
            self.learned.setdefault(move["waza"], known).append({"t": round(when - 0.05, 2), "last": 0.15, "pain": 1,
                          **({"kind": "self", "r": round(far + 1, 1), "d": 0} if far < 12 else {"kind": "spot", "r": 1.5, "fix": 0.3, "fit": 0.5})})
        return pains, note

    def spew(self, ue, me, now):
        """Er wirft eins nach dem anderen, und jedes ist schon beim Erscheinen scharf: nicht direkt neben ihm landen."""
        for z in self.zones.values():
            if z.ever and not z.spewed:
                z.spewed = True
                if z.kind and not z.body and not z.beam and now - z.born < 0.1 and z.attacker in self.near:
                    x, y, _ = self.relative(ue, z.attacker, me)
                    far = math.hypot(z.pos[0] - x, z.pos[1] - y)
                    if far < 4:
                        self.spews.setdefault(z.attacker, []).append((now, far + z.radius))
        for c in list(self.spews):
            rows = self.spews[c] = [r for r in self.spews[c] if now - r[0] < 0.9]
            if not rows or c not in self.near:
                del self.spews[c]
            elif len(rows) > 2 and rows[-1][0] - rows[0][0] > 0.25:
                x, y, _ = self.relative(ue, c, me)
                self.avoid.append((x, y, min(max(r[1] for r in rows), 6) + 1))

    def hail(self, ue, me, now):
        """Dauerfeuer: zehn und mehr Schuesse pro Sekunde, jeder genau auf uns. Einzeln ausweichen geht nicht, in Bewegung bleiben schon."""
        for z in self.zones.values():
            if z.motor and not z.counted and z.launched is not None:
                z.counted, pace = True, math.hypot(*z.motor["speed"][:2])
                aimed = z.pos[0] * z.motor["speed"][0] + z.pos[1] * z.motor["speed"][1] < -0.98 * pace * math.hypot(*z.pos[:2])
                breath = "breath" in self.kinds.get(z.kind, {})  # auch jede Kugel eines Atems zielt genau auf uns, sie ist nur dicker
                if aimed and (12 if breath else 25) < pace < 100 and not z.motor["force"] and not z.motor["bend"] and now - z.launched < 0.1 \
                        and (self.vanilla or not breath):
                    shots = self.shots.setdefault(z.attacker, [])
                    if not shots or now - shots[-1][0] > 0.02:  # mehrere auf einmal zaehlen nur einmal
                        x, y, _ = self.relative(ue, z.attacker, me) if breath and z.attacker in self.near else (*z.pos[:2], 0)
                        shots.append((now, pace, breath and (z.radius, math.hypot(z.pos[0] - x, z.pos[1] - y), z.kind)))
        for c in list(self.shots):
            shots = self.shots[c] = [s for s in self.shots[c] if now - s[0] < 0.5]
            if not shots or c not in self.near:
                del self.shots[c]
                continue
            move, run = self.moves.get(c), [s for s in shots if s[0] > shots[-1][0] - 0.4]
            if len(run) < 4 or not move or not move["me"]:
                continue
            for e in self.learned.get(move["waza"], ()):
                if e["kind"] == "far":  # was sonst noch gelernt wurde, passt dazu nicht
                    for key in ("hug", "near", "last", "ends"):
                        e.pop(key, None)
            self.note("hail@" + move["waza"], t=(min, round(run[0][0] - move["start"], 1)), end=(max, round(now - move["start"], 1)),
                      v=(max, round(run[-1][1])))
            if run[-1][2]:
                size, front, kind = run[-1][2]
                self.note("hail@" + move["waza"], r=(max, round(min(size, 0.5), 2)), front=(min, round(front, 1)),
                          swell=(max, self.kinds.get(kind, {}).get("swell", 0)))
        for c, move in self.moves.items():
            info = self.kinds.get("hail@" + move["waza"])
            if info and "r" in info and not self.vanilla:
                continue  # fuer Teleports reicht es, die einzelnen Kugeln zu sehen
            if not info or not move["me"] or c not in self.near or ue.ptr(self.near[c]) != move["action"]:
                continue
            left = move["start"] + info["t"] - now
            if left < HORIZON and now - move["start"] < info["end"] + 0.3:
                x, y, _ = self.relative(ue, c, me)
                self.threats.append(Stream(c, x=x, y=y, speed=info["v"], left=max(left, 0.0), last=info["end"] + 0.3 - info["t"] + min(left, 0),
                                           radius=info.get("r", Stream.radius), front=info.get("front", 0), swell=info.get("swell", 0),
                                           spray=0.0 if "r" in info else Stream.spray))

    def perches(self, me, now):
        """Schwebende Kugeln, die nach einer festen Zeit selbst einen schnellen Schuss auf uns abgeben. Aus der Naehe bliebe keine Zeit,
        darauf zu reagieren. Also merken, nach wie vielen Sekunden diese Art schiesst, und ihn schon vorher einplanen."""
        still = [q for q in self.zones.values() if not (q.on or q.ever or q.body or q.beam) and q.track and math.hypot(*q.speed) < 1
                 and not self.foreign(q)]
        for z in self.zones.values():
            if z.sorted or not z.motor or not z.track or (pace := math.hypot(*z.motor["speed"][:2])) < 25:
                continue
            z.sorted = True
            if now - z.born > 0.1:
                continue
            spot, way = z.track[0][1], [v / pace for v in z.motor["speed"][:2]]
            found = []
            for q in still:
                back = [a - b for a, b in zip(spot, q.track[-1][1])]
                far = back[0] * way[0] + back[1] * way[1]
                if q.attacker == z.attacker and q.kind != z.kind and not (q.shot and q.shot[2]) and now - q.born > 0.4 and -0.5 < far < 3 \
                        and abs(back[0] * way[1] - back[1] * way[0]) < 1.1:
                    found.append((q.born, far, q))
            if found:
                born, far, q = min(found, key=lambda f: f[0])
                q.shot = (*(q.shot or (0, 0))[:2], True)
                times = self.perch[q.kind] = self.perch.get(q.kind, [])[-11:] + [z.track[0][0] - born - max(far, 0) / pace]
                usual = sorted(times)[len(times) // 2]
                if len(times) > 3 and sum(abs(t - usual) < 0.05 for t in times) > 0.7 * len(times):
                    old = self.kinds.setdefault(q.kind, {}).get("fires")
                    if not old or abs(old[0] - usual) > 0.02:
                        self.kinds[q.kind]["fires"], self.unsaved = [round(usual, 2), round(pace), round(max(z.radius, 0.3), 2)], self.unsaved + 1
        for q in still:
            fires = self.kinds.get(q.kind, {}).get("fires")
            left = q.born + fires[0] - now if fires else 9
            q.perched = left if 0 < left < 0.9 and not (q.shot and q.shot[2]) else None
            if not -0.12 < left < HORIZON or q.shot and q.shot[2]:
                continue
            x, y = q.track[-1][1][0] - me[0] / 100, q.track[-1][1][1] - me[1] / 100
            if left > 0:
                self.threats.append(Shot(q.attacker, x=x, y=y, left=left, radius=fires[2], speed=fires[1], perch=True))
                continue
            if not q.shot:
                q.shot = me[0] / 100, me[1] / 100, False  # ab jetzt steht fest, wohin
            to = q.shot[0] - me[0] / 100 - x, q.shot[1] - me[1] / 100 - y
            far = max(math.hypot(*to), 0.1)
            speed = to[0] / far * fires[1], to[1] / far * fires[1]
            self.threats.append(Flying(q.attacker, pos=(x - speed[0] * left, y - speed[1] * left, 0.0), speed=speed, half=(0, 0),
                                       radius=fires[2], tall=1.0))

    def clip(self, ue, c):
        """(Name, Stelle in Sekunden) des Bewegungsablaufs, den der Gegner gerade abspielt."""
        anim = ue.ptr(self.parts[c][5]) if self.parts[c][5] else 0
        raw = ue.read(anim + CLIPS, 12) if anim else None
        data, num = struct.unpack("<Qi", raw) if raw else (0, 0)
        entry = ue.ptr(data + 8 * (num - 1)) if 0 < num < 16 else 0  # der neueste steht hinten
        montage, at = (ue.ptr(entry), ue.f32(entry + CLIP_AT)) if entry else (0, None)
        if not montage or at is None or not 0 <= at < 60:
            return None
        key = ue.raw_name(montage)
        if key not in self.clip_names:
            self.clip_names[key] = ue.name(montage) if ue.isa(montage, "AnimMontage") else ""
        name, move = self.clip_names[key], self.moves.get(c)
        if move and ("FarSkill" in name or "NearSkill" in name):  # dieselbe Geste fuer viele Attacken: jede hat darin ihre eigenen Treffer
            name += "@" + move["waza"]
        return (name, at) if name else None

    def watch_clip(self, ue, c, move, me, now):
        """Schlaegt der Gegner selbst zu, dann immer an derselben Stelle seines Bewegungsablaufs. Wann der beginnt, haengt aber
        oft davon ab, wie weit er vorher rennen musste."""
        clip = self.clip(ue, c)
        if not clip:
            return self.keep(move)
        (name, at), (x, y, z) = clip, self.relative(ue, c, me)
        angle, place, old = self.facing(ue, c, x, y), (x + me[0] / 100, y + me[1] / 100), move.get("clip")
        if not old or old["name"] != name or at < old["at"] - 0.02:  # ein neuer, oder derselbe von vorn
            if old and now - old["now"] < 0.1:
                if old["name"] == name and old["at"] > 0.2:
                    self.looped(name, old, angle)
                elif old["name"] != name and at < 0.1 and "hits" in self.kinds.get(name, {}):
                    self.followed(old, name)
            self.keep(move)
            path = [*old["path"], (now, place)] if old and old["path"] and now - old["now"] < 0.1 else []
            move["clip"] = old = {"name": name, "at": at, "now": now, "begin": (now, at), "trail": [(now, place)], "path": path, "angle": angle, "pace": 0.0,
                                  "off": 0.0, "seen": {}, "spins": [], "turned": {}, "zone": Zone(now),
                                  "lap": old["lap"] + 1 if old and old["name"] == name and now - old["now"] < 0.1 else 0}
        elif now - old["now"] > 0.004:
            trail = old["trail"] = old["trail"][-3:]  # ueber mehrere Bilder gemessen, einzelne sind zu ungenau
            pace = math.dist(place, trail[0][1]) / (now - trail[0][0])
            row = old["seen"].setdefault(int(old["at"] / BIN), ([], []))
            if pace < JUMP:
                if math.hypot(x, y) < 22:  # weiter weg bewegt ihn das Spiel nur alle 0,3 s
                    row[0].append(pace)
            else:
                pace, old["path"] = old["pace"], []  # er hat sich teleportiert
            old["path"] = [x for x in old["path"] if now - x[0] < 0.18] + [(now, place)]
            if math.hypot(x, y) < 0.2 and math.hypot(*self.run) > 3:  # klebt an uns, waehrend wir laufen oder rollen
                if at - old.setdefault("glue", at) > 0.1 and at > self.kinds.get(name, {}).get("glue", 0) + 0.02:
                    self.note(name, glue=(max, round(at, 2)))
            else:
                old.pop("glue", None)
            if 0.15 < abs(old["off"]) < 1.6:  # ist er an uns vorbei, lenkt er nicht mehr
                row[1].append(turn(old["angle"], angle) / (now - old["now"]) / old["off"])
            spins = old["spins"] = [s for s in old["spins"] if now - s[0] < 0.1] + [(old["now"], old["angle"], old["off"], old["at"])]
            if now - spins[0][0] > 0.045:  # ueber mehrere Bilder: das Spiel dreht ihn nur einmal pro Bild weiter
                missed = sum(s[2] * (n - s[0]) for s, n in zip(spins, [s[0] for s in spins[1:]] + [now]))
                if abs(missed) > 0.18 * (now - spins[0][0]) and max(abs(s[2]) for s in spins) < 1.6:
                    old["turned"].setdefault(int((spins[0][3] + at) / 2 / BIN), []).append(turn(spins[0][1], angle) / missed)
                elif min(abs(s[2]) for s in spins) > 2 and pace > 6 and math.hypot(x, y) < 22:
                    old.setdefault("behind", []).append(turn(spins[0][1], angle) / (now - spins[0][0]) * (1 if spins[0][2] > 0 else -1))
                elif max(abs(s[2]) for s in spins) < 0.12 and abs(turn(spins[0][1] + spins[0][2], math.atan2(-y, -x))) > 0.1:
                    old["turned"].setdefault(int((spins[0][3] + at) / 2 / BIN), []).append(20)  # folgt uns ohne jeden Rueckstand
            trail.append((now, place))
            self.stuck(name, old, pace, math.hypot(x, y), now)
            self.stopped(ue, c, name, old, math.hypot(x, y), now)
            old.update(now=now, at=at, angle=angle, pace=pace, off=turn(angle, math.atan2(-y, -x)))
        move["aims"] = [a for a in move.get("aims", ()) if now - a[0] < 0.45] + [(now, angle, math.atan2(-y, -x))]
        info = self.kinds.get(name, {})
        (begin, first), loop = old["begin"], info.get("loop", 0)
        speed = min(max((at - first) / (now - begin), 0.3), 3) if now - begin > 0.1 else 1.0  # manche spielt das Spiel schneller ab
        level = z + me[2] / 100 - self.floor  # so hoch ueber unserem Boden ist seine Mitte
        parts = [(info, at, loop if loop > at else 0)]
        if info.get("next") and not loop:  # danach geht es sofort mit einem anderen weiter, etwa Ausholen und Ansturm
            after = self.kinds.get(info["next"][0], {})
            parts.append((after, at - info["next"][1], after.get("loop", 0)))
        hits = []
        for part, spot, again in parts:
            laps = range(1 + max(0, int((HORIZON * speed + spot) / again))) if again else (0,)  # faengt meist noch einmal von vorn an
            hits += [((h[0] + lap * again - spot) / speed, (h[1] or 0.3) / speed, *h[2:5], level + h[5] if len(h) > 5 else 99.0,
                      (BIN / speed, h[6]) if len(h) > 6 and h[6] else None)
                     for h in part.get("hits", ()) for lap in (laps if h[1] < again else (0,)) if h[0] + lap * again + (h[1] or 0.3) > spot]
        dash = len(parts) > 1 and old["pace"] > 8  # er stuermt heran und schlaegt zu, sobald er da ist, nicht nach fester Zeit
        soon, late = (0, HORIZON) if info.get("round") else ((info["next"] + [info["next"][1]])[2] - at, info["next"][1] - at) if dash else (0, 0)
        strikes = parts[1][0].get("hits", ()) if dash and info.get("round") else ()
        if strikes and min(h[0] for h in strikes) >= 0.1:  # schlaegt erst einen Moment nach der Landung zu, der Anflug selbst tut nichts
            lands = max(0.0, math.hypot(x, y) - 1.5) / old["pace"]
            hits = [(lands + h[0] / speed, (h[1] or 0.3) / speed, *h[2:5], level + h[5] if len(h) > 5 else 99.0, None) for h in strikes]
        elif dash and late - soon > 0.08:
            hits += [(max(soon, 0) / speed, (late - max(soon, 0) + h[0] + (h[1] or 0.3)) / speed, *h[2:5], level + h[5] if len(h) > 5 else 99.0, None)
                     for h in parts[1][0].get("hits", ()) if h[0] < 0.15 and late > 0]
        hits = self.distinct(h for h in hits if h[0] < HORIZON)
        if hits and abs(z) < 5:
            which = [int(len(parts) > 1 and at + t * speed >= info["next"][1]) for t in TIMES]
            ahead = [parts[w][1] + t * speed for w, t in zip(which, TIMES)]
            lap = np.array([int(a // parts[w][2]) if parts[w][2] else 0 for w, a in zip(which, ahead)])
            bins = [int((a - n * parts[w][2]) / BIN) for w, a, n in zip(which, ahead, lap)]

            def known(key, usual):
                rows = [part.get(self.own(part, key, move["waza"])) or part.get(key, ()) for part, _, _ in parts]
                return np.array([usual if i >= len(rows[w]) or rows[w][i] is None else rows[w][i] for w, i in zip(which, bins)], float)

            def starting():  # die erste Runde eines Ansturms ist langsamer, da nimmt er erst Anlauf
                rows = [part.get(self.own(part, "u", move["waza"]), ()) for part, _, _ in parts]
                return np.array([rows[w][i] if n + (old["lap"] if not w else 0) == 0 and i < len(rows[w]) and rows[w][i] is not None else -1.0
                                 for w, i, n in zip(which, bins, lap)])

            turns, paces = self.steering(known("k", 8.0), parts, which, bins, move["waza"]) * speed, known("v", old["pace"] / speed) * speed
            first_lap = starting() * speed
            paces = np.where(first_lap >= 0, first_lap, paces)
            if dash and info.get("round"):
                paces = np.maximum(paces, old["pace"])
            path = [x for x in old["path"] if x[0] >= begin]
            if loop > at and len(path) > 2 and path[-1][0] - path[0][0] > 0.06 and paces[0] > 3:  # im Dauerlauf stimmt das gemessene Tempo besser
                gauged = math.dist(path[0][1], path[-1][1]) / (path[-1][0] - path[0][0])
                if first_lap[0] >= 0:  # beschleunigt noch: mit dem vergleichen, was er in derselben Zeit sonst schafft
                    row = info[self.own(info, "u", move["waza"])]
                    part = [v for v in row[max(0, int((at - (path[-1][0] - path[0][0]) * speed) / BIN)):int(at / BIN) + 1] if v is not None]
                    paces *= min(max(gauged / max(sum(part) / len(part) * speed, 1), 0.7), 1.3) if part else 1
                else:
                    paces *= min(max(gauged / paces[0], 0.4), 1.3 if self.scale == "walk" else 9.0)
            turns[1:][lap[1:] > lap[:-1]] = parts[-1][0].get("aim", 1.0) / STEP  # zu Beginn jeder Runde richtet er sich neu aus
            # Manche drehen sich beim Ansturm wie ein Kreisel oder springen zurueck, waehrend sie uns ansehen
            course, drift = bow(old["path"]), None
            if course and course[0] > 8 and abs(turn(angle, course[1])) > 0.9:  # der Bogen selbst kommt schon vom Nachlenken
                drift = turn(angle, course[1]) * np.minimum.accumulate(paces > 5)
            size = ue.read(self.parts[c][0] + 24, 8) if self.vanilla and c in self.parts else None
            if info.get("room") and self.scale == "walk" and min(h[0] for h in hits) > 0.08:  # kreist laenger um uns, als eine Rolle schuetzt
                self.avoid.append((x, y, info["room"]))  # nur wer beim Absprung schon weit weg ist, muss bloss das Ende ueberstehen
                return
            self.threats.append(Swing(c, x=x, y=y, angle=angle, speeds=paces, turns=turns, hits=hits, drift=drift, stick=info.get("stick", 0),
                                      body=max(struct.unpack("<d", size)[0] / 100 + BODY, info.get("trunk", 0)) if size else 0.0, solid=bool(info.get("solid")), back=info.get(self.own(info, "back", move["waza"]), 0.0),
                                      glue=max(0.0, info.get("glue", 0) - at) / speed if math.hypot(x, y) < 0.3 else 0.0,
                                      zone=old["zone"], tired=old["zone"].fled > 1 and max(h[1] for h in hits) > 0.6))

    def look_up(self, ue, c, me):
        """Hoch ueber uns und scharf: gleich kommt er herunter, also nicht darunter stehen bleiben."""
        x, y, z = self.relative(ue, c, me)
        if 3 < z < 50 and math.hypot(x, y) < 12:
            wide = max((math.hypot(q.pos[0] - x, q.pos[1] - y) + q.radius for q in self.zones.values()
                        if q.attacker == c and q.on and (q.body or q.beam) and math.hypot(*q.half) < 1), default=0)
            if 0 < wide < 8:
                self.avoid.append((x, y, wide + 1.5))

    def plunge(self, ue, c, move, me, now):
        """Hoch gesprungen und jetzt im Sturzflug: wann und wo er aufschlaegt, verraet sein Falltempo."""
        x, y, z = self.relative(ue, c, me)
        here = x + me[0] / 100, y + me[1] / 100, z + me[2] / 100
        path = move["plunge"] = [p for p in move.get("plunge", ()) if now - p[0] < 0.12] + [(now, here)]
        since, sinks = now - path[0][0], path[0][1][2] - here[2]
        if since < 0.04 or sinks < 10 * since or z < 1 or math.hypot(x, y) > 16:
            return
        left = (here[2] - self.floor) / sinks * since
        if left > HORIZON:
            return
        info = self.kinds.get((move.get("clip") or {}).get("name"), {})
        hits = self.kinds.get(info.get("next", ("",))[0], {}).get("hits", ())
        crash = [h for h in hits if h[0] < 0.15]
        if self.scale == "walk" and max((h[2] for h in crash), default=0) < 3:
            return  # nur wer beim Aufprall weithin trifft: Der Sprung dauert je nach Entfernung verschieden lang, da irrt die gelernte Zeit
        size = max((h[2] + math.hypot(*h[3:5]) for h in crash), default=5.0)
        dx, dy = ((b - a) / since * left for a, b in zip(path[0][1], here[:2]))
        self.threats.append(Blast(c, left=max(left - 0.02, 0.0), place=(x + dx, y + dy), radius=min(size, 9.0),
                                  last=0.4 if self.scale != "walk" else 0.17))

    @staticmethod
    def distinct(hits):
        """Dieselbe Klinge ist oft mehrmals gelernt, je nachdem, wann sie zum ersten Mal zu sehen war."""
        kept = []
        for h in sorted(hits, key=lambda h: h[0]):
            if not any(k[0] + k[1] > h[0] + h[1] - 0.05 and abs(k[2] - h[2]) < 0.3 and k[5] > h[5] - 0.3 and math.dist(k[3:5], h[3:5]) < 0.7
                       and not (k[6] and h[6] and any(math.dist(a, b) > 0.7 for a, b in zip(k[6][1], h[6][1]))) for k in kept):
                kept.append(h)
        return kept

    @staticmethod
    def own(info, key, waza):
        """Manche Attacken teilen sich einen Ablauf und sind darin verschieden schnell: die zweite bekommt eigene Werte."""
        return key if info.get("waza", waza) == waza else key + waza

    def stuck(self, name, clip, pace, flat, now):
        """Rennt er durch uns hindurch oder bleibt er kurz vor uns haengen, selbst wenn wir wegrollen? Beruehren waere naeher."""
        if self.aloft:  # weggeschleudert fliegen wir zufaellig neben ihm her
            clip["touch"] = []
            return
        clip["touch"] = touch = [x for x in clip.get("touch", ()) if now - x[0] < 0.25] + [(now, flat, math.hypot(*self.run))] \
            if pace > 6 and 0.7 < flat < 1.6 else []
        gaps, own = [x[1] for x in touch], [x[2] for x in touch]
        # wer nur zufaellig gerade so schnell ist wie unsere Rolle, haelt den Abstand nicht, waehrend sie langsamer wird
        if len(gaps) > 5 and now - touch[0][0] > 0.18 and max(gaps) - min(gaps) < 0.15 and max(own) - min(own) > 7 and "hits" in self.kinds.get(name, {}):
            self.note(name, stick=(max, round(sum(gaps) / len(gaps), 1)))

    def stopped(self, ue, c, name, clip, flat, now):
        """Manche Stuermer prallen auf uns und bleiben vor uns stehen, statt durch uns hindurch zu rennen. Eine Rolle in sie hinein
        endet dann vor ihren Faeusten: Mitten in der Rolle aendert sich der Abstand kaum noch, und er ist so gross wie ihr Koerper."""
        size = ue.read(self.parts[c][0] + 24, 8) if self.vanilla and c in self.parts and 0.12 < now - self.last_roll < 0.42 else None
        wide = struct.unpack("<d", size)[0] / 100 + BODY if size else 0
        if size and now - self.last_roll < 0.3 and not self.aloft and clip["pace"] < 10 and wide + 0.25 < flat < wide + 1.6 and math.hypot(*self.run) < 3:
            clip["bump"] = bump = [*clip.get("bump", ()), flat][-12:]  # sein Koerper ist groesser als die Kapsel: Hier endet jede Rolle
            if len(bump) > 4 and max(bump) - min(bump) < 0.3 and "hits" in self.kinds.get(name, {}) and max(bump) > self.kinds[name].get("trunk", 0) + 0.1:
                self.note(name, trunk=(max, round(max(bump), 1)))
        clip["wall"] = wall = [*clip.get("wall", ()), (now, flat)][-16:] if size and not self.aloft and clip["pace"] < 6 and wide - 0.3 < flat < wide + 0.25 else []
        if len(wall) > 5 and now - wall[0][0] > 0.09 and max(f for _, f in wall) - min(f for _, f in wall) < 0.25 \
                and "hits" in self.kinds.get(name, {}) and not self.kinds[name].get("solid"):
            self.note(name, solid=(max, 1))

    def followed(self, old, name):
        """Auf diesen Ablauf folgt sofort ein anderer, bei dem er zuschlaegt."""
        info = self.kinds.setdefault(old["name"], {})
        end = round(old["at"], 2)
        old = info.get("next", ("", 0))
        if old[0] != name or end > old[1] + 0.015:
            info["next"] = [name, end, min(end, old[2] if len(old) > 2 else old[1])] if old[0] == name else [name, end]
            self.unsaved += 1
        elif end < (old[2] if len(old) > 2 else old[1]) - 0.05:  # mal frueher, mal spaeter: wohl, sobald er nah genug ist
            info["next"] = [name, old[1], end]
            self.unsaved += 1

    def looped(self, name, old, angle):
        """Derselbe Ablauf beginnt sofort von vorn: wie lang eine Runde ist und wie weit er sich dabei zu uns dreht."""
        info = self.kinds.get(name, {})
        if "hits" not in info:
            if not info.get("round"):  # laeuft so lange, bis er bei uns ist. Der Schlag danach kann also jederzeit kommen
                self.kinds.setdefault(name, {})["round"], self.unsaved = 1, self.unsaved + 1
            return
        if old["at"] > info.get("loop", 0) + 0.015:
            info["loop"] = round(old["at"], 2)
            self.unsaved += 1
        if abs(old["off"]) > 0.3:
            aim = min(max(turn(old["angle"], angle) / old["off"], 0), 1)
            aim = round((aim + info.get("aim", aim)) / 2, 1)
            self.unsaved += aim != info.get("aim")
            info["aim"] = aim

    def keep(self, move):
        """Merkt sich nach einem Bewegungsablauf mit Treffern, wie schnell der Gegner dabei war und wie gut er sich nachdrehte."""
        clip = move.pop("clip", None)
        info = self.kinds.get(clip["name"]) if clip else None
        if not info or "hits" not in info or not clip["seen"]:
            return
        info.setdefault("waza", move["waza"])
        speeds = "u" if info.get("loop") and not clip["lap"] else "v"
        paces, turns = (info.setdefault(self.own(info, key, move["waza"]), []) for key in (speeds, "k"))
        for i, (pace, follow) in clip["seen"].items():
            if i >= 80:
                continue
            for row in (paces, turns):
                row += [None] * (i + 1 - len(row))
            pace = round(sorted(pace)[len(pace) // 2], 1) if pace else None
            if pace is not None and paces[i] and paces[i] > 8 and pace < 0.5 * paces[i]:
                pace = None  # blieb haengen oder wartete diesmal
            if pace is not None and (paces[i] is None or abs(pace - paces[i]) > 0.3):
                paces[i] = pace if paces[i] is None or pace > paces[i] else round(paces[i] + 0.3 * (pace - paces[i]), 1)
                self.unsaved += 1
            if follow:
                follow = round(min(max(sorted(follow)[len(follow) // 2], 0), 20), 1)
                if turns[i] is None or abs(follow - turns[i]) > 0.5:
                    turns[i] = follow if turns[i] is None else round((follow + turns[i]) / 2, 1)
                    self.unsaved += 1

        if len(behind := sorted(clip.get("behind", ()))) > 4:  # so schnell dreht er noch zu uns, wenn er schon vorbei ist
            back, key = min(max(behind[len(behind) // 2], 0), 15), self.own(info, "back", move["waza"])
            if abs(back - info.get(key, 0)) > 0.4:
                info[key], self.unsaved = round((back + info.get(key, back)) / 2, 1), self.unsaved + 1
        rates = info.setdefault(self.own(info, "w", move["waza"]), [])
        for i, seen in clip["turned"].items():
            if i < 80:
                rates += [None] * (i + 1 - len(rates))
                rate_now = round(min(max(sorted(seen)[len(seen) // 2], 0), 20), 1)
                if rates[i] is None or abs(rate_now - rates[i]) > 0.4:
                    rates[i] = rate_now if rates[i] is None else round(rates[i] + 0.4 * (rate_now - rates[i]), 1)
                    self.unsaved += 1

    def steering(self, usual, parts, which, bins, waza):
        """Wie gut er sich zu uns nachdreht, je Zeitschritt. Die genauer gemessenen Werte (w) gehen vor, Luecken fuellt der naechste."""
        rows = [part.get(self.own(part, "w", waza)) or part.get("w", ()) for part, _, _ in parts]
        have = [np.array([i for i, v in enumerate(row) if v is not None]) for row in rows]
        for n, (w, i) in enumerate(zip(which, bins)):
            if len(have[w]) and (near := have[w][np.abs(have[w] - i).argmin()], abs(near - i) <= 4)[1]:
                usual[n] = rows[w][near]
        return usual

    def struck(self, ue, zone, now, clip=None):
        """Merkt sich, an welcher Stelle seines Bewegungsablaufs und wo genau der Gegner zuschlaegt."""
        clip = clip or self.clip(ue, zone.attacker)
        if not clip:
            return
        name, at = clip
        zone.within, zone.since = name, now
        (_, half, radius, (x, y, z), _), dx, dy = zone.snap, zone.pos[0] - zone.snap[3][0], zone.pos[1] - zone.snap[3][1]
        angle = self.facing(ue, zone.attacker, x, y)
        ahead, side = dx * math.cos(angle) + dy * math.sin(angle), dy * math.cos(angle) - dx * math.sin(angle)
        hits, top = self.kinds.setdefault(name, {}).setdefault("hits", []), round(zone.pos[2] + zone.tall - z, 2)
        hit = next((h for h in hits if abs(h[0] - at) < 0.04 and math.dist(h[3:5], (ahead, side)) < 1
                    and (h[7] if len(h) > 7 else "") == zone.tag), None)
        if not hit and len(hits) < 30:
            hit = [round(at, 3), 0, round(radius + math.hypot(*half), 2), round(ahead, 1), round(side, 1), top] + [[], zone.tag] * bool(zone.tag)
            hits.append(hit)
            self.unsaved += 1
        elif hit:
            hit[0] = min(hit[0], round(at, 3))
            if len(hit) < 6 or top > hit[5] + 0.05:
                hit[5:6] = [top]
                self.unsaved += 1
        zone.strike = hit

    def trace(self, ue, zone, me, now):
        """Merkt sich die Bahn eines Schlags: alle BIN Sekunden, wie weit vor und neben dem Gegner er gerade ist."""
        hit, i = zone.strike, int((now - zone.since) / BIN)
        path = hit[6] if len(hit) > 6 else []
        if len(hit) < 6 or not len(path) <= i < TRAIL:
            return
        x, y, _ = self.relative(ue, zone.attacker, me)
        angle, dx, dy = self.facing(ue, zone.attacker, x, y), zone.pos[0] - x, zone.pos[1] - y
        spot = [round(dx * math.cos(angle) + dy * math.sin(angle), 1), round(dy * math.cos(angle) - dx * math.sin(angle), 1)]
        hit[6:7] = [path + [spot] * (i + 1 - len(path))]
        self.unsaved += 1

    def expect(self, g, p, c, move, i, e, me, now):
        """Bekanntes Ereignis eines laufenden Angriffs: was gleich passiert, zaehlt schon jetzt als Bedrohung."""
        left, kind = move["start"] + e["t"] - now, e["kind"]  # Sekunden, bis es passiert
        if kind in ("spot", "self") and "signs" in move and any(abs(e["r"] - r) < 0.15 and left < arm - 0.3 for r, arm in move["signs"].items()):
            move["done"].add(i)  # so etwas kuendigt dieser Angriff vorher sichtbar an, diesmal kommt es also nicht
            return
        if kind == "fan":
            if left < -e["spots"][-1][0] - 0.5:
                move["done"].add(i)
            elif left < 1.4 and e.get("loose"):  # liegt um die Stelle herum, an der wir am Anfang standen
                fix = next((s.get("fix", 0) for s in self.learned[move["waza"]] if s["kind"] == "spot" and abs(s["t"] - e["t"]) < 0.15), 0)
                place = move.get("anchor") or left < fix and min(self.past, key=lambda h: abs(h[0] - now - left + fix), default=(0, 0, 0))[1:]
                self.threats.append(Fan(c, x=0, y=0, left=left, radius=e["r"], long=e["l"], spots=e["spots"], loose=True, fix=fix,
                                        place=(place[0] - me[0] / 100, place[1] - me[1] / 100) if place else None,
                                        last=self.kinds.get(e["c"], {}).get("burn", 0.3)))
            elif left < 1.4 and "ok" in e:
                x, y, _ = self.relative(g.ue, c, me)
                angle = None
                if left < 0:  # ab jetzt steht die Richtung fest
                    if "aim" not in move:
                        move["aim"] = x + me[0] / 100, y + me[1] / 100, self.facing(g.ue, c, x, y)
                    x, y, angle = move["aim"][0] - me[0] / 100, move["aim"][1] - me[1] / 100, move["aim"][2]
                self.threats.append(Fan(c, x=x, y=y, left=left, radius=e["r"], long=e["l"], angle=angle, spots=e["spots"],
                                        last=self.kinds.get(e["c"], {}).get("burn", 0.3)))
            return
        if kind == "pull":  # der Sog reicht weit: sofort los, sonst reicht die Zeit nicht
            if left < -e.get("last", 0) - 0.1:
                move["done"].add(i)
            elif left < 5:
                x, y, _ = self.relative(g.ue, c, me)
                self.avoid.append((x, y, e["r"] + 1))
            return
        if kind == "far" and "hug" in e:  # Atem, der ueber alles hinwegstreicht: dicht am Gegner laeuft man schneller herum, als er sich dreht
            if -e["hug"] - 0.2 < left < 2.5 and g.ue.ptr(self.near[c]) == move["action"]:
                x, y, _ = self.relative(g.ue, c, me)
                self.close.append((x, y, 3.2 + self.muzzle(g.ue, c), 1.2))
            return
        if kind == "far" and "near" in e and -e["last"] - 0.2 < left < (1.8 if e.get("ends") else 1.4) and g.ue.ptr(self.near[c]) == move["action"]:
            x, y, _ = self.relative(g.ue, c, me)
            self.avoid.append((x, y, e["near"] + (0.8 if e.get("ends") else 4)))
            if e.get("ends"):  # weiter kommen seine Geschosse nicht
                move["spared"] = move["start"] + e["t"] + e["last"] if math.hypot(x, y) > e["near"] else 0
                return
        if kind == "far":  # Geschosse erscheinen rund um den Gegner und lenken nach: rechtzeitig Abstand gewinnen
            if left < 1.4 and g.ue.ptr(self.near[c]) == move["action"]:
                x, y, _ = self.relative(g.ue, c, me)
                self.threats.append(Around(c, x=x, y=y, left=max(left, 0), radius=13, last=2, weight=0.3))
            return
        if kind == "melee" and e.get("clip"):  # das verraet sein Bewegungsablauf genauer
            move["done"].add(i)
            return
        if kind == "melee" and self.vanilla and self.animated(move, left):
            return
        if e.get("lift"):  # so lange endete der Strahl noch vor dem Gegner im Boden. Bis er bei uns ist, dauert es einen Moment
            low = any(z.steep and now - z.steep[1] < 0.05 and z.attacker == c for z in self.zones.values())
            left = max(left + 0.15, 0.12) if low else left + 0.15 if left > -0.12 else -9
            if left > 0 and any(b.zone and b.left > 0 for b in self.beams if b.attacker == c):
                return  # man sieht schon, wie er sich hebt
        if kind == "sky" or left < (-0.1 if kind in ("spot", "self") else -e["last"] if "flee" in e else -0.03):
            if not e.get("lift") or now - move["start"] > e["t"] + 0.5:
                move["done"].add(i)
            return
        x, y, _ = self.relative(g.ue, c, me)
        if e.get("flee"):  # reicht nicht weit: ganz heraus laufen
            self.avoid.append((x, y, e["flee"] + self.muzzle(g.ue, c) + 0.6))
        elif kind == "beam" and e.get("k", FOLLOW) > 8 and left < 3:  # dreht zu schnell mit: nur ausserhalb der Reichweite ist man sicher
            self.avoid.append((x, y, e["len"] + self.muzzle(g.ue, c) + 0.6))
        elif kind == "beam" and left < 3:
            self.hug(g.ue, c, x, y, abs(e.get("o", 0)) + e["r"], e.get("k", FOLLOW))
        if kind == "self" and e["r"] + e.get("d", 0) > 5 and 0 < left < 4:  # grosse Explosion: 1,3 s Vorlauf reichen nicht, um herauszukommen
            self.avoid.append((x, y, e["r"] + e.get("d", 0) + 0.8))
        if kind == "shot" and e.get("a") and 0 < e.get("m", 99) < 7 and left < 3 and (size := self.kinds.get(e.get("c"), {}).get("size", 0)) > 4:
            self.avoid.append((x, y, size + 3))
        if left > 1.4 or kind == "shot" and now + left < move.get("spared", 0):
            return
        flat = math.hypot(x, y) or 1
        if kind == "wave":
            rise, lead, top = self.over(g.ue, c, e, me)
            hop = not self.vanilla or top < LOW and self.hopping(g, now)
            if left < (lead if hop else LEAD + planner.LAG):
                move["done"].add(i)
                if flat < e["r"] + 1 and not self.clears(g.ue, me, top, max(left, 0)):
                    if hop:
                        self.jump(g, p, rise, now)
                    elif self.loose:  # sie ist kuerzer als der Schutz einer Rolle
                        self.step(g, p, *(self.way if any(self.way) else (1, 0)), now)
        elif kind == "beam":
            self.beams.append(Beam(c, x=x, y=y, angle=self.facing(g.ue, c, x, y), width=e["r"], length=e["len"] + self.muzzle(g.ue, c) - e["r"],
                                   start=e.get("n", e["r"]), shift=e.get("o", 0), follow=e.get("k", FOLLOW) if left > e.get("stop", 0) else 0,
                                   early=e.get("k0", 0), spray=e.get("s", 0), left=max(0.0, left), last=e.get("last", 99.0) + min(left, 0)))
        elif kind == "haunt":  # eine Wolke, die uns verfolgt, faengt an zu regnen. Sie ist oft schon vorher zu sehen
            spots = [z.pos for z in self.zones.values() if z.pull and z.attacker == c]
            signs = [z.pos for z in self.zones.values() if z.attacker == c and self.foretold(z, self.kinds.get(z.kind, {}))
                     and not z.over and abs(z.born + self.kinds[z.kind]["drop"] - now - left) < 0.3]  # oder ihr Platz ist markiert
            self.threats.append(Follower(c, pos=min(spots or signs, key=lambda s: math.hypot(*s[:2]), default=(0, 0)), pull=e["k"],
                                         waits=not spots,
                                         top=self.kinds.get(e.get("c"), {}).get("top", 99.0), radius=e["r"], left=max(left, 0),
                                         last=e.get("last", 4)))
        elif kind == "self":  # um den Gegner herum, d Meter vor ihm
            self.threats.append(Around(c, x=x, y=y, left=left, ahead=e.get("d", 0), radius=e["r"],
                                       last=e.get("last", 0.3)))
        elif kind == "spot":  # zuendet dort, wo wir stehen oder kurz vorher standen
            if "push" in e and left < 0.6:
                self.shove = math.cos(e["push"]), math.sin(e["push"])
            if e["r"] >= 4 and left < 0.3 and any(isinstance(t, Swing) and t.attacker == c and t.speeds[0] < 3 and any(abs(h[0] - left) < 0.15 and abs(h[2] - e["r"]) < 0.3 for h in t.hits)
                                   for t in self.threats):
                return  # er ist gelandet und explodiert gleich: das steht schon in seinem Bewegungsablauf, und dort stimmt der Ort genau
            half, place, fix, more = (0, 0), None, e.get("fix", 0), e.get("fit", 0)
            if "lag" in e and self.scale != "walk":  # der Ort gleitet uns hinterher: erst im letzten Moment und etwas weiter springen
                fix, more = min(fix, 0.1), more + e["lag"]
            if e.get("l"):
                a = math.atan2(-y, -x) + e.get("a", 0)
                half = e["l"] * math.cos(a), e["l"] * math.sin(a)
            if left < fix and self.past:  # der Ort steht schon fest
                _, ox, oy = min(self.past, key=lambda h: abs(h[0] - now - left + fix))
                place = ox - me[0] / 100, oy - me[1] / 100
                if e.get("l") and abs(e.get("a", 0)) < 0.2:  # ein Riss laeuft vom Gegner genau durch diesen Ort, nicht durch unseren jetzigen
                    a = math.atan2(place[1] - y, place[0] - x) + e.get("a", 0)
                    half = e["l"] * math.cos(a), e["l"] * math.sin(a)
                ray, rx, ry = next(((b, b.x + dx, b.y + dy) for b, dx, dy in self.rays if b.attacker == c and b.left <= 0), (None, 0, 0)) \
                    if "tip" in e and self.scale != "walk" else (None, 0, 0)
                if ray:  # explodiert am Ende seines Strahls, und der dreht sich bis dahin noch weiter zu uns
                    to = math.atan2(-ry, -rx)
                    a = to + ((ray.angle - to + math.pi) % (2 * math.pi) - math.pi) * math.exp(-ray.follow * max(left, 0))
                    place = rx + (ray.length + e["tip"]) * math.cos(a), ry + (ray.length + e["tip"]) * math.sin(a)
                    more = e.get("fit", 0) + 0.3
                if e.get("short"):  # er landet so viele Meter vor diesem Ort
                    near = e["short"] / max(math.hypot(x - place[0], y - place[1]), e["short"])
                    place = place[0] + (x - place[0]) * near, place[1] + (y - place[1]) * near
                _, sx, sy = min(self.past, key=lambda h: abs(h[0] - move["start"]))
                if e["t"] - fix < 0.3 and math.hypot(sx - ox, sy - oy) > 0.7:  # vielleicht stand er schon ganz am Anfang fest
                    self.threats.append(Blast(c, left=left, radius=e["r"], half=half, place=(sx - me[0] / 100, sy - me[1] / 100),
                                              last=e.get("last", 0.12)))
            self.threats.append(Blast(c, left=left, radius=e["r"] + more, half=half, place=place, fix=fix,
                                      last=e.get("last", 0.12)))
            if "fix" not in e:  # noch unklar, wann der Ort feststeht: vorsichtshalber loslaufen, dann lernt er es auch
                self.threats.append(Blast(c, left=left, radius=e["r"], half=half, fix=0.5, weight=0.3))
        elif e.get("a") or e.get("b"):  # lenkt nach
            info = self.kinds.get(e.get("c"), {})
            self.threats.append(Flying(c, pos=(x, y, 0), speed=(0, 0), half=(0, 0), radius=e["r"], tall=e["r"], left=max(left, 0.001),
                                       force=e.get("a", 0), bend=e.get("b", 0), fade=e.get("f", 0), top=e.get("m", e["v"]), kick=e["v"],
                                       lead=flat / e["lead"] if e.get("lead") else 0,
                                       hold=info.get("home", 9 if "limit" in info else 0.5), limit=info.get("limit", 0),
                                       cone=info.get("cone", 180 if "limit" in info else 90)))
        else:  # "shot" fliegt los, "melee" springt uns an
            speed = max(e["v"], 8)
            if e.get("d"):  # beginnt so weit vor ihm
                near = max(0.05, 1 - e["d"] / flat)
                x, y, flat = x * near, y * near, flat * near
            burst = e.get("burst", 0) if 2 <= e.get("burst", 0) == e["r"] else 0
            first = len(self.threats)
            digs = burst and "dug" in self.kinds.get(e.get("after"), {})  # hier explodiert nicht das Geschoss, sondern erst seine Wurzel
            self.threats.append(Shot(c, x=x, y=y, left=left, radius=0.5 if digs else min(e["r"], 1.2) if burst else e["r"], speed=speed, long=e.get("l", 0),
                                     tall=e.get("h")))
            if burst and "boom" not in e and "dug" not in self.kinds.get(e.get("after"), {}):  # schlaegt bei uns ein und brennt dort noch einen Moment
                self.threats.append(Blast(c, left=max(left, 0) + flat / speed, radius=burst, fix=flat / speed,
                                          last=self.kinds.get(e.get("after"), {}).get("burn", 0.3)))
            if "boom" in e:  # explodiert dort, wo wir beim Abschuss standen. Darueberspringen hilft nicht
                self.threats.append(Blast(c, left=max(left, 0) + flat / speed, radius=e["boom"], fix=flat / speed))
            wide = max(e["r"], e.get("boom", 0), burst) + BODY  # so weit vorher beruehrt er uns schon
            if digs:  # kurz nach dem Einschlag bricht dicht bei uns die Wurzel aus: eine Rolle im letzten Moment uebersteht beides
                self.threats[first].tight = True
            if kind == "shot" and self.vanilla and (flat - wide) / speed > 0.1 + planner.LAG + planner.DELAY:
                for t in self.threats[first:]:
                    t.unseen = True
            for info in self.kinds.values() if kind == "shot" else ():
                if "ring" in info and move["waza"] in info.get("by", ()):  # schlaegt da ein, wo wir gerade stehen
                    size, thick, pace, slow = (*info["ring"], 0)[:4]
                    self.echoes.append(Ring(c, place=(0, 0), left=max(left, 0) + flat / speed, size=size, thick=thick, pace=pace,
                                            slow=slow, square=not slow, level=LEVEL["Outer" if slow else "ExpandSpeed"]))

    def hug(self, ue, c, x, y, wide, follow):
        """Mehrere Strahlen nebeneinander, die sich mitdrehen: zur Seite kommt man nie weiter als Tempo durch follow und damit
        nicht heraus. Dicht am Gegner kann man aber schneller um ihn herumlaufen, als er sich dreht."""
        raw = ue.read(self.parts[c][0] + 24, 8)
        if raw and follow <= 8 and wide + BODY + BACK > FAST / follow:
            size = struct.unpack("<d", raw)[0] / 100
            self.close.append((x, y, size + BODY + 0.5, size + BODY))

    def beware(self, ue, c, me):
        """Noch nie gesehener Angriff: in Bewegung bleiben, das hilft gegen fast alles und kostet nichts. Gerollt wird dafuer nicht."""
        x, y, _ = self.relative(ue, c, me)
        self.threats += [Shot(c, x=x, y=y, left=0.25, radius=0.8, speed=30, weight=0.3),
                         Beam(c, x=x, y=y, angle=self.facing(ue, c, x, y), width=1.0, length=35, follow=FOLLOW, left=0.4, weight=0.3),
                         Blast(c, left=0.9, radius=2.5, fix=0.6, weight=0.3),
                         Around(c, x=x, y=y, left=0.6, radius=4.0, weight=0.3)]

    def in_sight(self, move, now, info, radius):
        """Liegt schon sichtbar herum und zuendet irgendwann: wo in dieser Zeit etwas entsteht, weiss man nicht aus der Erinnerung besser."""
        if not move:
            return
        move.setdefault("signs", {})[round(radius, 1)] = info["arm"]
        if info.get("last", 0) > info["arm"] + 0.5:
            for i, e in enumerate(self.learned.get(move["waza"], ())):
                if e["kind"] in ("spot", "self") and abs(e["r"] - radius) < 0.15 and info["arm"] - 0.2 < move["start"] + e["t"] - now < info["last"] + 0.2:
                    move["done"].add(i)

    def animated(self, move, left):
        """Zeigt der laufende Bewegungsablauf (oder der, der darauf folgt) diesen Schlag schon? Dann nicht doppelt und ungenauer warnen."""
        clip = move.get("clip")
        info = self.kinds.get(clip["name"], {}) if clip else {}
        parts = [(info, clip["at"])] if clip else []
        if info.get("next"):
            parts.append((self.kinds.get(info["next"][0], {}), clip["at"] - info["next"][1]))
        return any(h[0] - at - 0.3 < left < h[0] + (h[1] or 0.3) - at + 0.1 for part, at in parts for h in part.get("hits", ()))

    def happened(self, move, now, kinds):
        """Ein vorausgesagtes Ereignis ist eingetreten, ab jetzt gilt nur noch die echte Zone."""
        if move:
            for i, e in enumerate(self.learned.get(move["waza"], ())):
                if e["kind"] in kinds and abs(move["start"] + e["t"] - now) < 0.2:
                    move["done"].add(i)
                    return e
        return None

    def collect(self, now):
        """Alle sichtbaren Zonen dazunehmen, die uns in der naechsten Sekunde erreichen koennten."""
        for when, spot, kind, attacker in self.embers:
            if now - when < 1.5 and self.kinds.get(kind, {}).get("digs", 0) > 2 and (when, attacker) not in self.strays:
                for z in self.zones.values():
                    if z.attacker == attacker and not z.root and not z.body and not z.beam and z.kind != kind and abs(z.born - when) < 0.25 \
                            and 8 < math.hypot(*z.speed) < 12 and self.comes(z) and math.dist(z.track[0][1][:2], spot[:2]) < 3 + 10 * (now - when):
                        z.root = when
        for key, z in self.zones.items():
            speed, m, info, foreign = math.hypot(*z.speed), z.motor, self.kinds.get(z.kind, {}), self.foreign(z)
            if z.settled:
                self.leaps[z.attacker, z.kind] = z.settled
            if z.root:
                left = z.root + next((self.kinds[k]["dig"] for t, _, k, _ in self.embers if t == z.root), 1.0) - now
                if left > -0.15 and not any(o.dug == z.root for o in self.zones.values()):
                    self.threats.append(Crawler(z.attacker, pos=z.pos, left=left, radius=z.radius + 0.2))
                continue
            if z.pool:
                if z.height() < 1.5 and z.gap() < 12:
                    self.threats.append(Flying(z.attacker, pos=z.pos, speed=(0, 0), half=(0, 0), radius=z.pool, tall=1.0, zone=z))
                continue
            if m and self.slides(z):
                m, z.fall = None, 0  # faellt nicht und explodiert nicht
            clip = (z.move or {}).get("clip")
            if z.strike and z.strike[1] and clip and (z.within == clip["name"] or "hits" in self.kinds.get(clip["name"], {})):
                continue  # steckt schon im Bewegungsablauf
            if z.pull and not m:
                if "bang" in info:
                    self.outrun(z, info, z.born + info["bang"] - now)
                if z.on and not z.bullet and z.height() < 1.5:
                    last = max(0.05, z.first + info["burn"] + 0.05 - now) if "burn" in info else 9
                    self.threats.append(Follower(z.attacker, pos=z.pos, pull=z.pull, top=info.get("top", 99.0), radius=z.radius,
                                                 last=last, zone=z, tired=z.fled > 1))
                continue
            if foreign and not m and "pull" in info and "bang" in info:  # folgt einem anderen und geht dort riesig hoch
                left = z.born + info["bang"] - now
                if -info.get("after", 1.0) < left < 1.5:
                    self.threats.append(Blast(z.attacker, left=max(0.0, left - 0.05), place=tuple(z.pos[:2]), radius=info["size"] + 1, zone=z,
                                              last=info.get("after", 1.0) + min(left, 0) + 0.1))
                self.leave(z.pos, info["size"] + 1, left)
            if z.on and z.swings and ("swing" in info or abs(z.swings[-1][1]) > 0.03):
                self.sweep(z, info, now)
                continue
            quick = m and math.hypot(speed, z.fall) > 3
            coming = not z.body and not z.ever and not z.on and (speed > 8 or quick) or z.bullet and quick and not z.hull  # zuendet erst beim Einschlag
            waiting = m and not quick and not z.ever and z.launched is None and m["force"] and "v" in info and not foreign
            steers = m and (m["force"] or m["bend"])
            if z.rest:
                self.mine(z, info, now)
                continue
            if m and quick and not foreign and info.get("digs", 0) > 2 and (left := self.falls(z)) < 0.6:  # wo es einschlaegt, kommt gleich eine Wurzel heraus
                self.threats.append(Crawler(z.attacker, pos=[a + v * left for a, v in zip(z.pos, z.speed)], left=left + info["dig"],
                                            radius=info["deep"] + 0.2, since=left + 0.03))
            if self.foretold(z, info) and (quick or not m or z.height() < 1 or "under" in info):  # Ort und Zeitpunkt stehen fest
                left = self.falls(z) if quick and not z.bullet else z.born + info["drop"] - now
                spot = [a + v * max(left, 0) for a, v in zip(z.pos, z.speed)] if quick else z.pos[:2]
                size = info.get("size") or z.radius * info.get("grow", 1)
                self.leave(spot, size, left)
                if -0.1 < left < 1.5 and not z.over:
                    early, ring = 0.0 if z.bullet else 0.1, info.get("ring")  # ein Kristall trifft schon beim Fallen
                    long, angle = info.get("l", 0), z.yaw + info.get("a", 0)
                    self.threats.append(Blast(z.attacker, left=max(0, left - early), place=tuple(spot), zone=z, radius=size,
                                              half=(long * math.cos(angle), long * math.sin(angle)), last=early + 0.02
                                              + info["latest"] - info["drop"] + (0 if ring else info.get("after", 0.4))))
                    if ring:
                        size, thick, pace, slow = (*ring, 0)[:4]
                        self.threats.append(Ring(z.attacker, place=spot, left=left, size=size, thick=thick, pace=pace, slow=slow,
                                                 square=not slow, level=LEVEL["Outer" if slow else "ExpandSpeed"]))
                if (m or not z.on) and speed < 3:
                    continue
            if z.beam or not z.on and not coming and not waiting and (z.ever or z.radius < 0.4 or key[0] in self.spent):
                continue
            if z.gap() > 9 + (info["v"] if waiting else speed) * 1.3 or quick and not steers and self.lands(z) > 10 + z.radius:
                continue
            if "brief" in info and quick and z.gap() > 0.3 + speed * max(0, z.born + info["brief"] + 0.02 - now):
                continue  # erlischt, bevor es uns erreicht
            if z.marks and not z.on and not z.ever and "leap" in info and speed < 1 and not coming:
                placed = z.settled or self.leaps.get((z.attacker, z.kind), 0)
                if placed > z.born and z.height() < 0.5:  # vorher liegen alle aufeinander, da sagt ihr Ort noch nichts
                    due = placed + info["leap"] - now
                    self.leave(z.pos, z.radius, due)
                    self.threats.append(Blast(z.attacker, left=max(0, due), place=z.pos[:2], half=z.half, radius=z.radius, zone=z,
                                              last=info.get("burn", 0.3)))
                continue
            if z.marks and not z.on and not z.ever and "arm" in info and speed < 1 and not coming:
                if info.get("late", 0) > info["arm"] + 0.5 or info["arm"] > 2.5:  # was lange herumliegt, ist meist eine Mine
                    self.drifter(z, info, now)
                elif z.height() < 0.5:  # der Einschlag ist markiert, Ort und Zeitpunkt stehen fest
                    self.leave(z.pos, z.radius, z.born + info["arm"] - now)
                    self.threats.append(Blast(z.attacker, left=max(0, z.born + info["arm"] - now), place=z.pos[:2], half=z.half,
                                              radius=z.radius, zone=z,
                                              last=info.get("burn", 0.3) + max(0, info.get("last", 0) - info["arm"])))
                continue
            soon = min(max(z.gap(), 0) / max(speed, 1), 1)  # Flammen werden unterwegs groesser
            wide = max(z.radius, info.get("girth", 0), min(z.radius + info.get("swell", 0) * soon, info.get("wide", 0)))
            threat = Flying(z.attacker, pos=z.pos, speed=z.speed, half=z.half, radius=wide, tall=z.tall + wide - z.radius, fall=z.fall,
                            zone=z, tired=z.fled > 1)  # klebt es an uns, kosten weitere Rollen nur Ausdauer
            if m:
                threat.grav, threat.force, threat.top, threat.lead = m["grav"], m["force"], m["top"], m["lead"]
                threat.bend, threat.fade = m["bend"], m["fade"]
                threat.limit = m["limit"]
                threat.hold = info.get("home", 9 if m["limit"] else 0.5) - (now - (z.launched or now))
                threat.cone = info.get("cone", 180 if m["limit"] else 90)
                if waiting:  # schwebt noch einen Moment und fliegt dann auf uns zu
                    threat.left, threat.top = max(0.01, z.born + info.get("wait", 0) - now), info["v"]
                if coming or waiting:
                    threat.bomb, threat.core, threat.burn = True, z.core, info.get("burn", BURN)
            threat.low = info.get("low", 0.0)
            if steers and 0 < m["top"] < 7 and z.on and info.get("size", 0) > 4:  # ein lahmer Verfolger, der jederzeit platzen kann: weglaufen
                self.avoid += [(z.pos[0] + z.speed[0] * 0.8, z.pos[1] + z.speed[1] * 0.8, info["size"] + 7)] * 4  # viel wichtiger als der Rueckweg
            if info.get("timed"):  # explodiert bei Beruehrung und nach einer festen Zeit
                threat.bomb, threat.core, threat.radius, threat.burn = True, z.radius, info["size"], info.get("after", BURN)
                threat.fuse = max(0.0, z.born + info["life"] - now)
            elif z.bullet and max(info.get("size", 0), (z.event or info).get("boom", 0)) >= 4:  # explodiert riesig, sobald es irgendwo ankommt
                threat.bomb, threat.core, threat.burn = True, z.radius, info.get("after", 0.12)
                threat.radius = max(info.get("size", 0), (z.event or info).get("boom", 0)) + (0.6 if z.gap() > 6 else 0.2)  # wo genau, ist unsicher
            elif self.scale != "walk" and z.bullet and steers and quick and max(0.5, z.radius + 0.3) <= info.get("size", 0) < 4:  # verfehlt es uns, explodiert es daneben am Boden
                threat.bomb, threat.core, threat.radius, threat.burn = True, z.radius, info["size"], info.get("after", 0.3)
            elif (z.hull or quick and not steers) and z.event and z.event.get("burst", 0) > z.radius + 0.3 \
                    and "dug" not in self.kinds.get(z.event["after"], {}):  # unterwegs trifft nur das Geschoss, am Boden seine Explosion
                threat.bomb, threat.core, threat.radius = True, z.radius, z.event["burst"]
                threat.burn = self.kinds.get(z.event["after"], {}).get("burn", 0.3)
            elif (z.bullet or quick) and not steers and info.get("blow", 0) > z.radius + 0.3:  # dasselbe bei Geschossen, die fern vom Gegner erscheinen
                threat.bomb, threat.core, threat.radius = True, z.radius, info["blow"]
                threat.burn = info.get("smoke", 0.3)
            elif self.scale != "walk" and quick and not steers and info.get("bang_r", 0) > z.radius + 0.3 and not info.get("glide"):  # so auch hier
                threat.bomb, threat.core, threat.radius, threat.burn = True, z.radius, info["bang_r"], info["bang_s"]
            if threat.bomb and not waiting and not coming and speed > 5 and (long := math.hypot(*z.half)) > 0.2:
                threat.nose = min(long * math.hypot(speed, z.fall) / speed, 2.0)
            bow = None if steers or threat.bomb or waiting else z.curve() or (None if self.scale == "walk" or m else z.whirl())
            if bow:  # kreist, etwa ein Tornado: geradeaus gerechnet laege das nach einer halben Sekunde zwei Meter daneben
                threat.path = arc(z.pos, *bow, z.fall)
            if not z.on and not coming and not waiting:
                threat.weight = 0.25  # noch nicht scharf: rauslaufen ja, rollen nein
            elif z.body:
                threat.hard = 0.25
            elif z.event and "last" in z.event and not z.launched:
                threat.last = max(0.08, z.first + z.event["last"] + 0.04 - now)
            elif z.on and speed < 1 and "burn" in info:
                threat.last = max(0.04, z.first + info["burn"] + 0.02 - now)
            self.threats.append(threat)
        for when, spot, kind, attacker in self.embers:
            info = self.kinds.get(kind, {})
            left = when + info.get("relay", -9) - now
            if left > -0.1 and info["relast"] - info["relay"] < 0.35:
                place = spot[0] - self.last_me[0] / 100, spot[1] - self.last_me[1] / 100
                self.leave(place, info["blast"], left)
                if left < 1.5:
                    self.threats.append(Blast(attacker, left=max(0, left - 0.03), place=place, radius=info["blast"],
                                              last=info["relast"] - info["relay"] + info.get("after", 0.5)))
            if info.get("digs", 0) > 2 and (when, attacker) not in self.strays and -0.1 < now - when < info["dig"] + 0.05 and not any(when in (z.dug, z.root) for z in self.zones.values()):
                self.threats.append(Digger(attacker, pos=self.burrow(when, spot, now), left=max(when + info["dig"] - now, 0.001),
                                           radius=info["deep"] + 0.2))
        for when, trail, kind, attacker in self.wakes:
            info = self.kinds.get(kind, {})
            left = when + info.get("wake", -9) - now
            if left > -0.4:
                here = [v / 100 for v in self.last_me[:2]]
                for a, b in zip(trail, trail[1:]):
                    place, half = [(u + v) / 2 - w for u, v, w in zip(a, b, here)], [(v - u) / 2 for u, v in zip(a, b)]
                    if along([a, b], here)[0] < 12:
                        self.threats.append(Blast(attacker, left=max(left - 0.03, 0), place=tuple(place), half=tuple(half), radius=info["wide"] + 0.2, last=0.42 + min(left, 0)))
        self.breathe(now)
        self.threats += self.beams

    def breathe(self, now):
        """Ein Atem besteht aus vielen Kugeln kurz nacheinander, und der Kopf dreht sich dabei. Die naechsten Kugeln vorausrechnen."""
        rows = {}
        for z in self.zones.values():
            if z.kind and z.first and not z.beam and not z.body and now - z.first < 1 and not (z.motor and (z.motor["force"] or z.motor["bend"])):
                x, y = (a + b / 100 - c for a, b, c in zip(z.pos[:2], self.last_me, z.home))  # so weit ist sie schon geflogen
                if math.hypot(x, y) > 0.4 and math.hypot(*z.speed) > 6:
                    rows.setdefault(z.attacker, []).append((z.first, math.atan2(y, x), z))
        for attacker, row in rows.items():
            row = sorted(row, key=lambda r: r[0])[-8:]
            gaps = [b[0] - a[0] for a, b in zip(row, row[1:])]
            if len(row) < 5 or max(gaps) > 0.25 or min(gaps) < 0.03 or max(gaps) > 1.8 * min(gaps) or now - row[-1][0] > 2.5 * max(gaps):
                continue
            pause, first, z = sum(gaps) / len(gaps), row[-1][0], row[-1][2]
            times, ways = np.array([r[0] - first for r in row]), np.unwrap([r[1] for r in row])
            rate, angle = np.polyfit(times, ways, 1)  # einzelne Kugeln streuen um ein paar Grad
            known = self.kinds.get("hail@" + z.move["waza"]) if z.move else None
            if not 0.25 < abs(rate) < 4 or np.abs(ways - angle - rate * times).max() > 0.45 or known and (self.vanilla or "r" not in known):
                continue
            homes = np.array([r[2].home[:2] for r in row])  # ein Maul bewegt sich gleichmaessig, ein Buendel von Laeufen springt hin und her
            if np.abs(homes - np.stack([np.polyval(np.polyfit(times, h, 1), times) for h in homes.T], 1)).max() > 0.5:
                continue
            for kind in {r[2].kind for r in row}:
                if "breath" not in self.kinds.setdefault(kind, {}) and self.scale == "walk":  # wer springt, reisst seinen Kopf mit herum
                    self.kinds[kind]["breath"], self.unsaved = 1, self.unsaved + 1
                    if z.move and z.move["waza"] in self.learned:
                        self.learned[z.move["waza"]][:] = [e for e in self.learned[z.move["waza"]] if e["kind"] != "shot"]
            for e in self.learned.get(z.move["waza"], ()) if z.move else ():
                if e["kind"] == "far" and self.scale == "walk" and now - z.move["start"] - e["t"] > e.get("hug", 0) + 0.1:
                    e["hug"], self.unsaved = round(now - z.move["start"] - e["t"], 1), self.unsaved + 1
            info, (x, y, _) = self.kinds[z.kind], self.relative(self.g.ue, attacker, self.last_me)
            dx, dy = z.home[0] - self.last_me[0] / 100 - x, z.home[1] - self.last_me[1] / 100 - y
            flight, wide = math.hypot(*z.speed), min(z.snap[2] + 0.35 * info.get("swell", 0), info.get("wide", 9)) if z.snap else z.radius
            for k in range(1, 15):
                left = first + k * pause - now
                if left > planner.HORIZON:
                    break
                c, s = math.cos(rate * k * pause), math.sin(rate * k * pause)
                a, left = angle + rate * k * pause, max(left, 0.01)
                vx, vy = flight * math.cos(a), flight * math.sin(a)
                self.threats.append(Flying(attacker, pos=(x + dx * c - dy * s - vx * left, y + dx * s + dy * c - vy * left, z.pos[2]), speed=(vx, vy),
                                           half=(0, 0), radius=wide + 0.2, tall=wide, left=left, last=left + 1))

    def burrow(self, when, spot, now):
        """Vom Einschlag aus laeuft unter der Erde etwas auf uns zu: wo ist es jetzt?"""
        x, y, last = *spot[:2], when
        for t, hx, hy in (*(h for h in self.past if h[0] > when), (now, *(v / 100 for v in self.last_me[:2]))):
            far, step = math.dist((x, y), (hx, hy)), Digger.pace * (t - last)
            if far > 0.01:
                x, y = x + (hx - x) * min(1, step / far), y + (hy - y) * min(1, step / far)
            last = t
        return x - self.last_me[0] / 100, y - self.last_me[1] / 100

    def burst(self, zone, kind):
        """Kam sie aus einer sichtbaren Bombe mit Zeitzuender oder einem anderen Geschoss, das gerade genau dort einschlug? Dann hat
        sich nichts eingegraben."""
        hits = [spot for when, spot, _, a in self.embers if a == zone.attacker and abs(zone.first - when) < 0.06]
        hits += [z.track[-1][1] for z in self.zones.values() if z is not zone and z.attacker == zone.attacker and z.bullet and not z.root and z.track
                 and (math.hypot(*z.speed) > 5 or abs(zone.first - z.rest) < 0.06)]
        if any(math.dist(spot[:2], zone.home[:2]) < 1 for spot in hits):
            return True
        seen = [(spot, k) for when, spot, k, a in self.embers if a == zone.attacker and abs(zone.first - when) < 0.2]
        seen += [(z.track[-1][1], z.kind) for z in self.zones.values() if z is not zone and z.attacker == zone.attacker and z.track]
        return any(k not in (kind, zone.kind) and self.kinds.get(k, {}).get("timed") and math.dist(spot[:2], zone.home[:2]) < zone.radius + 0.5
                   for spot, k in seen)

    def dig(self, zone):
        """Erkennt Zonen, die immer gleich lange nach dem Einschlag eines Geschosses dort hervorbrechen, wo wir stehen, egal wo es
        einschlug. Stand man dicht am Einschlag, kommen sie sofort. Liefert, ob das eine davon ist."""
        if zone.motor or zone.launched or not 1.2 < zone.radius < 4.5 or math.hypot(*zone.half) > 1 or self.foreign(zone):
            return False
        for when, spot, kind, attacker in reversed(self.embers):
            wait = zone.first - when
            if attacker != zone.attacker or kind == zone.kind or not 0.02 < wait < 2.5:
                continue
            info = self.kinds.setdefault(kind, {})
            if self.burst(zone, kind):
                for name in ("dig", "digs", "deep"):
                    info.pop(name, None)
                return False
            close = min((math.dist(zone.home[:2], h[1:]) for h in self.past if -0.6 < h[0] - zone.first <= 0), default=9)
            if info.get("digs", 0) < 3 and close < 0.8 and math.dist(spot[:2], zone.home[:2]) > 4:
                if "digs" not in info or wait > info["dig"] + 0.05:
                    info.update(digs=0, deep=0, dig=round(wait, 2))
                if wait > info["dig"] - 0.05:  # frueher kommt sie nur, wenn sie uns schon erreicht hat
                    info.update(digs=info["digs"] + 1, deep=max(round(zone.radius, 2), info["deep"]))
                self.unsaved += 1
            if info.get("digs", 0) > 2 and wait < info["dig"] + 0.1:
                zone.dug = when
                self.note(zone.kind, dug=(max, 1))
                known = self.learned.get(zone.move["waza"], [])
                known[:] = [e for e in known if e["kind"] != "spot" or abs(e["r"] - info["deep"]) > 0.6]  # ihre festen Zeiten stimmten nie genau
                return True
            return False
        return False

    def slides(self, zone):
        """Eine Bodenwelle: Sie gleitet auf gleicher Hoehe dicht ueber dem Boden, lange bevor sie scharf wird."""
        if zone.bullet or zone.pos[2] > 0.3 - TALL or math.hypot(*zone.speed) < 3 \
                or zone.motor and (zone.motor["force"] or zone.motor["bend"]):
            return False
        if zone.glides():
            self.note(zone.kind, glide=(max, 1))
        return "glide" in self.kinds.get(zone.kind, {})

    @staticmethod
    def comes(zone):
        """Bewegt sie sich genau auf uns zu?"""
        flat, speed = math.hypot(*zone.pos[:2]), math.hypot(*zone.speed)
        return -(zone.pos[0] * zone.speed[0] + zone.pos[1] * zone.speed[1]) >= 0.95 * flat * speed

    def follow(self, zone, now):
        """Erkennt Zonen ohne Antrieb, die umso schneller auf uns zugleiten, je weiter weg sie sind."""
        if zone.beam or zone.body or not zone.track or zone.track[-1][0] != now or self.foreign(zone):
            return
        info = self.kinds.get(zone.kind, {})
        if any(a == zone.attacker and k != zone.kind and abs(zone.born - when) < 0.3 and math.dist(spot[:2], zone.home[:2]) < 2.5
               for when, spot, k, a in self.embers):
            return  # laeuft von einem Einschlag aus los: das ist noch derselbe Schuss, siehe dig()
        if zone.beam or "chases" in info:
            return  # ein Strahl, der hinterherschwenkt, laeuft uns nicht nach
        zone.pull = zone.pull or info.get("pull", 0)
        flat, speed = math.hypot(*zone.pos[:2]), math.hypot(*zone.speed)
        if flat < 0.4 or speed < 0.6:
            return
        if not self.comes(zone) or speed > 9 and not zone.pull:  # so schnell zieht keine Wolke, das ist ein Geschoss
            zone.pulls = []
            return
        zone.paces = zone.paces[-14:] + [speed]
        usual, bearing = sorted(zone.paces)[len(zone.paces) // 2] if len(zone.paces) > 7 else 0, math.atan2(-zone.pos[1], -zone.pos[0])
        zone.farthest, zone.swift = max(zone.farthest, flat), max(zone.swift, usual)
        if zone.pull:
            if speed > 0.7 * zone.pull * flat:
                zone.slack = now
            if zone.kind and usual and ("top" in info or now - zone.slack > 0.3):  # schneller wird sie nicht, egal wie weit weg wir sind
                self.note(zone.kind, top=(max, round(usual, 1)))
            return
        if any(z.kind == zone.kind and z is not zone and math.hypot(*z.speed) > 0.6 and math.hypot(*z.pos[:2]) > 1 and not self.comes(z)
               for z in self.zones.values()):
            zone.pulls = []  # ihre Geschwister laufen anderswohin, dann meint sie auch nicht uns
            return
        heading = math.atan2(zone.speed[1], zone.speed[0])
        zone.bearing, zone.heading = (zone.bearing, zone.heading) if zone.pulls else (bearing, heading)
        zone.pulls = zone.pulls[-39:] + [(speed / flat, flat)]
        ratio, far = sorted(r for r, _ in zone.pulls), [f for _, f in zone.pulls]
        n, paces = len(ratio), sorted(r * f for r, f in zone.pulls)
        if n >= 20 and not zone.bullet and abs(turn(zone.bearing, bearing)) > 0.5 and paces[-1 - n // 10] - paces[n // 10] < 0.15 * paces[n // 2]:
            zone.pull = STEADY  # immer gleich schnell und trotz unserer Boegen immer genau auf uns zu
            self.note(zone.kind, pull=(max, STEADY), top=(max, round(paces[n // 2], 1)))
            return
        if n >= 12 and abs(turn(zone.heading, heading)) > 0.15 and max(far) > 1.5 * min(far) and ratio[-1 - n // 10] - ratio[n // 10] < 0.25 * ratio[n // 2]:
            zone.pull = round(ratio[n // 2], 2)
            self.note(zone.kind, pull=(max, zone.pull))
            if zone.swift < 0.7 * zone.pull * zone.farthest:
                self.note(zone.kind, top=(max, round(zone.swift, 1)))

    def haunt(self, zone):
        """Merkt sich, wann eine solche Wolke anfaengt zu treffen."""
        known = self.learned.get(zone.move["waza"], []) if zone.move else []
        if zone.bullet:
            known[:] = [e for e in known if e["kind"] != "shot"]  # war kein Schuss, sondern die Wolke auf dem Weg zu uns
        elif zone.move and zone.first:
            t = zone.first - zone.move["start"]
            known[:] = [e for e in known if e["kind"] not in ("spot", "self", "shot") or abs(e["t"] - t) > 0.4]
            zone.event = self.remember(zone.move, zone.first, {"kind": "haunt", "c": zone.kind, "r": round(zone.radius, 2), "k": zone.pull})
        zone.learned = True

    def mine(self, z, info, now):
        """Liegt nach dem Flug am Boden: geht hoch, wenn man drauftritt oder die Zeit um ist."""
        if any(o is not z and o.first and not o.bullet and o.attacker == z.attacker and o.kind != z.kind and o.radius > 0.6
               and o.first > z.rest - 0.15 and math.dist(o.home[:2], z.track[-1][1][:2]) < 1 for o in self.zones.values() if z.track):
            z.used = True  # ist schon explodiert, hier liegt nur noch der Rest
        if z.used:
            return
        lies, radius = now - z.rest, info.get("r", 1.5)
        if lies > info.get("fuse", 5) + 0.5 or math.hypot(*z.pos[:2]) > 10 + radius:
            return
        same = dict(pos=z.pos, speed=(0, 0), half=(0, 0), zone=z)
        self.threats.append(Flying(z.attacker, radius=TRIGGER, tall=TRIGGER, **same))
        if info.get("timed"):  # tickt schon seit dem Abwurf
            self.threats.append(Blast(z.attacker, left=max(0, z.born + info["life"] - now), place=z.pos[:2], radius=info["size"],
                                      last=info.get("after", BURN)))
        elif "fuse" in info:
            self.threats.append(Blast(z.attacker, left=max(0, info["fuse"] - lies), place=z.pos[:2], radius=radius, last=info.get("burn", BURN)))
        else:
            self.threats.append(Flying(z.attacker, radius=radius, tall=radius, weight=0.25, **same))

    def sprouts(self, ue, zone, attacker, me):
        """Beginnt der Strahl beim Gegner?"""
        x, y, _ = self.relative(ue, attacker, me)
        cx, cy, half = zone.pos[0] - x, zone.pos[1] - y, math.hypot(*zone.half)
        aside = abs(cx * zone.half[1] - cy * zone.half[0]) / max(half, 0.01)
        return aside < 1.5 and abs(math.hypot(cx, cy) - half) < (4 if aside < 0.3 else 2) + self.muzzle(ue, attacker)  # langer Hals

    def draw(self, ue, zone, attacker, me):
        """Zeichnet auf, wo das ferne Ende eines Strahls den Boden beruehrt."""
        x, y, _ = self.relative(ue, attacker, me)
        out = 1 if (zone.pos[0] - x) * zone.half[0] + (zone.pos[1] - y) * zone.half[1] > 0 else -1
        spot = tuple(a + out * b + c / 100 for a, b, c in zip(zone.pos, zone.half, me))
        if -2.5 < zone.pos[2] - abs(zone.lift) < 1 and len(zone.drawn) < 80 and (not zone.drawn or math.dist(zone.drawn[-1], spot) > 0.7):
            zone.drawn.append(spot)

    def follows(self, ue, part, attacker, pos, now):
        """Zieht dort gerade ein Strahl entlang oder war es kurz vorher so, und haengt die Zone gar nicht am Gegner?"""
        lines = [z.drawn for z in self.zones.values() if z.drawn and z.attacker == attacker and z.on] \
            + [trail for when, trail, _, who in self.wakes if who == attacker and now - when < 2]
        return any(along([line[0], *line], pos)[0] < 2.5 for line in lines) and not self.hangs_on(ue, part, attacker)

    def planted(self, ue, part, attacker, pos, me):
        """Steht noch harmlos irgendwo in der Gegend, etwa eine angekuendigte Wassersaeule: gehoert zwar ihm, ist aber nicht sein Koerper."""
        x, y, _ = self.relative(ue, attacker, me)
        far = math.hypot(pos[0] - me[0] / 100 - x, pos[1] - me[1] / 100 - y)
        return ue.u8(part + self.c_enabled) not in (1, 3) and far > 3 + self.muzzle(ue, attacker) and not self.hangs_on(ue, part, attacker)

    def woke(self, zone):
        """Erkennt Explosionen entlang der Strecke, die kurz vorher ein Strahl ueber den Boden gezogen hat."""
        for when, trail, kind, attacker in reversed(self.wakes):
            wait, info = zone.first - when, self.kinds.setdefault(kind, {})
            if attacker != zone.attacker or not 0.2 < wait < 2.5 or zone.radius > 4 or along(trail, zone.home)[0] > 1.5:
                continue
            row = [z for z in self.zones.values() if z.attacker == attacker and z.first and abs(z.first - zone.first) < 0.05 and not z.beam and not z.body
                   and along(trail, z.home)[0] < 1.5]
            if len(row) > 4 or abs(wait - info.get("wake", 9)) < 0.1:
                self.note(kind, wake=(min, round(wait, 2)), wide=(max, round(zone.radius, 2)))
                return True
        return False

    def whips(self, ue, zone, attacker, me):
        """Glied einer Peitsche: Es haengt am Gegner, bewegt sich aber schnell an ihm entlang."""
        x, y, _ = self.relative(ue, attacker, me)
        a, dx, dy = self.facing(ue, attacker, x, y), zone.pos[0] - x, zone.pos[1] - y
        spot, long = (dx * math.cos(a) + dy * math.sin(a), dy * math.cos(a) - dx * math.sin(a)), math.hypot(*zone.half, zone.lift)
        zone.held = zone.held or (spot, long)
        return math.dist(zone.held[0], spot) > 2 and abs(long - zone.held[1]) < 0.2 and long < 3  # ein Strahl waechst oder ist laenger

    @staticmethod
    def loosened(zone, motor):
        """Hing das Geschoss erst am Gegner und fliegt jetzt mit eigenem Antrieb los?"""
        if not motor:
            return False
        (a, b), (x, y, _) = zone.speed, motor["speed"]
        return math.hypot(a, b) > 5 and a * x + b * y > 0.9 * math.hypot(a, b) * math.hypot(x, y) > 0

    def let_go(self, zone, now):
        """Ab jetzt ist es ein ganz normales Geschoss."""
        zone.beam, zone.learned, zone.event, zone.launched, zone.start = False, False, None, now, zone.pos
        if zone.move and zone.first:
            known, t = self.learned.get(zone.move["waza"], []), zone.first - zone.move["start"]
            known[:] = [e for e in known if e["kind"] != "beam" or abs(e["t"] - t) > 0.15]

    def chasing(self, zone):
        """Kein Strahl mit festem Schwenk, dafuer brennt er zu lange: Er dreht sich hinter uns her."""
        zone.beam, zone.learned, zone.swings, zone.event = True, False, [], None
        self.note(zone.kind, chases=(max, 1))
        for name in ("swing", "lever", "burn", "pull", "top"):
            self.kinds[zone.kind].pop(name, None)
        zone.pull, zone.pulls = 0.0, []
        if zone.move:
            known, t = self.learned.get(zone.move["waza"], []), zone.first - zone.move["start"]
            known[:] = [e for e in known if e["kind"] not in ("spot", "fan", "self", "haunt") or abs(e["t"] - t) > 0.3]

    @staticmethod
    def swing(zone, now):
        """Beobachtet lange Strahlen, die nicht dem Spieler folgen, sondern von selbst schwenken."""
        angle, pos = math.atan2(zone.half[1], zone.half[0]), zone.track[-1][1]
        if not zone.swings:
            zone.swings.append((0.0, 0.0, pos, angle))
        elif abs(turn(zone.swings[-1][3], angle)) > 0.0005 or now - zone.first - zone.swings[-1][0] > 0.05:
            zone.swings.append((now - zone.first, zone.swings[-1][1] + turn(zone.swings[-1][3], angle), pos, angle))

    @staticmethod
    def lever(swings):
        """So weit liegt die Mitte vom Drehpunkt entfernt, in Richtung des Strahls."""
        (_, _, p, a), (_, _, q, b) = swings[0], max(swings, key=lambda s: abs(s[1]))
        ux, uy = math.cos(b) - math.cos(a), math.sin(b) - math.sin(a)
        return ((q[0] - p[0]) * ux + (q[1] - p[1]) * uy) / max(ux * ux + uy * uy, 1e-6)

    def sweep(self, z, info, now):
        """Ein schwenkender Strahl. Beim ersten Mal wird sein Tempo hochgerechnet, danach ist der ganze Verlauf bekannt."""
        since, total = now - z.first, z.swings[-1][1]
        if "swing" in info:
            steps = np.arange(len(info["swing"])) * 0.1
            ahead = np.radians(np.interp(since + TIMES, steps, info["swing"]) - np.interp(since, steps, info["swing"]))
            arm, sides = info["lever"], (math.copysign(1, total),) if abs(total) > 0.02 else (1, -1)  # wohin, sieht man erst dann
        else:
            before = next((s for s in reversed(z.swings) if since - s[0] > 0.05), z.swings[0])
            ahead = (total - before[1]) / max(since - before[0], 0.02) * TIMES
            arm, sides = self.lever(z.swings), (1,)
        long, angle = math.hypot(*z.half), z.swings[-1][3]
        slope = z.lift / long
        for side in sides:
            self.threats.append(Beam(z.attacker, x=z.pos[0] - arm * math.cos(angle), y=z.pos[1] - arm * math.sin(angle), angle=angle,
                                     width=z.radius, start=arm - long, length=arm + long, follow=0, left=0.0, zone=z,
                                     last=max(0.04, z.first + info["burn"] + 0.02 - now) if "burn" in info else 99.0,
                                     turns=side * ahead, top=self.ceiling(z.pos[2] - arm * slope, z.radius, slope)))

    @staticmethod
    def ceiling(level, radius, slope):
        """So hoch muessen die Fuesse sein, um ueber einen Strahl zu springen, der am Anfang level Meter ueber unserer Mitte liegt."""
        return level + radius + TALL + 0.1, slope

    def leave(self, place, radius, left):
        """Aus grossen Explosionen kommt man nur heraus, wenn man frueher losgeht, als der Planer vorausrechnet."""
        if radius > 4.5 and 1 < left < 4:
            self.avoid.append((place[0], place[1], radius + 0.8))

    def outrun(self, z, info, left):
        """Ein Zeichen, das uns langsam folgt und in left Sekunden riesig hochgeht. Was es bis dahin um sich sammelt, zieht sich
        zusammen, also so frueh wie moeglich hinaus."""
        after = info.get("after", 1.0)
        if left < -after:
            return
        self.avoid += [(z.pos[0], z.pos[1], info["size"] + (9 if left > 0.5 else 3))] * 2  # wichtiger als in der Naehe zu bleiben
        self.threats.append(Follower(z.attacker, pos=z.pos, pull=z.pull, top=info.get("top", 99.0), radius=info["size"] + 1.5,
                                     left=max(0.0, left - 0.05), last=after + min(left, 0) + 0.1, zone=z))

    def drifter(self, z, info, now):
        """Schwebt als Mine in der Luft: geht hoch, sobald man ihr nahe kommt, spaetestens aber nach einer festen Zeit."""
        if z.height() > 0.2:
            return
        same = dict(pos=z.pos, speed=(0, 0), half=(0, 0), zone=z)
        touch = z.radius * TOUCH + 0.1
        self.threats.append(Flying(z.attacker, radius=touch, tall=touch, left=max(0.0, z.born + min(info["arm"], 1.0) - now), **same))
        self.threats.append(Flying(z.attacker, radius=z.radius, tall=z.radius, weight=0.1, **same))  # in Ruhe herausgehen
        self.threats.append(Blast(z.attacker, left=max(0, z.born + info.get("late", info["arm"]) - now), place=z.pos[:2], radius=z.radius,
                                  last=info.get("burn", 0.4), zone=z))

    def falls(self, z):
        """In wie vielen Sekunden schlaegt etwas Fallendes auf dem Boden auf?"""
        height, g, fall = max(0.0, z.pos[2] + self.last_me[2] / 100 - self.floor), z.motor["grav"], z.fall
        if g > 0.1:
            return (-fall + math.sqrt(fall * fall + 2 * g * height)) / g
        return height / fall if fall > 0.1 else 9.0

    @staticmethod
    def lands(z):
        """Wie nah kommt uns ein Geschoss, das nicht nachlenkt, bis es am Boden ankommt?"""
        height, g, fall = z.pos[2] + TALL, z.motor["grav"], z.fall
        t = 1.4
        if g > 0.1:
            t = (-fall + math.sqrt(max(fall * fall + 2 * g * height, 0))) / g
        elif fall > 0.1:
            t = height / fall
        t = min(max(t, 0), 1.4)
        size = z.speed[0] ** 2 + z.speed[1] ** 2
        k = min(max(-(z.pos[0] * z.speed[0] + z.pos[1] * z.speed[1]) / size, 0), t) if size > 0.01 else 0
        return math.hypot(z.pos[0] + z.speed[0] * k, z.pos[1] + z.speed[1] * k)

    def launch(self, zone, now, motor):
        """Das Spiel verraet Tempo, Schwerkraft und Nachlenken eines Geschosses genau, geschaetzt werden muss dann nichts."""
        pace, zone.motor = math.hypot(*motor["speed"]), motor
        zone.speed, zone.fall = motor["speed"][:2], -motor["speed"][2]
        if pace > 5 and not zone.crowded and now - zone.born < 0.05 and math.hypot(*zone.pos[:2]) < 2.5:
            self.crowd(zone, now)
        if pace > 5 and not zone.flew and math.hypot(*zone.pos[:2]) > 1:
            zone.flew, zone.launched, zone.start = True, now, zone.pos
            if zone.hovers and 0.05 < now - zone.born < 1.5:
                self.note(zone.kind, wait=(min, round(now - zone.born, 2)), v=(max, round(motor["top"])))
            zone.learned = True
            zone.event = self.shoot(self.g.ue, zone, self.kinds.get(zone.kind, {}).get("r") or zone.radius)
        if zone.event and motor["force"] > 1.1 * zone.event.get("a", 999):  # lenkt anfangs noch schwach
            zone.event["a"] = round(motor["force"])
            self.unsaved += 1
        zone.hovers = zone.hovers or pace < 0.1 and motor["top"] < 1  # bekommt sein Tempo erst noch
        if zone.launched and pace < 0.5 and (zone.bullet or not zone.ever):
            zone.rest = zone.rest or now
        else:
            zone.rest = 0

    def homing(self, owner, speed, goal, at, now, limit):
        """Lernt je Geschossklasse, wie lange und bis zu welchem Winkel sie nachlenkt. Kam es der Figur naeher als limit, hat
        es deshalb aufgehoert, das sagt darueber nichts aus."""
        state = self.tracks.get(owner)
        if math.hypot(*speed) < 3:
            self.tracks.pop(owner, None)
            return
        way = [a / 100 - b for a, b in zip(goal, at)] if goal and at else None
        size = math.hypot(*way) * math.hypot(*speed) if way else 0
        angle = math.degrees(math.acos(max(-1, min(1, sum(a * b for a, b in zip(way, speed)) / size)))) if size > 0.1 else None
        if way and not state:
            self.tracks[owner] = [now, angle or 0, math.hypot(*way)]
        elif way:
            state[1:] = angle or 0, math.hypot(*way)
        elif state:  # gerade eben aufgehoert
            del self.tracks[owner]
            if limit and state[2] < limit + TALL + 0.03 * math.hypot(*speed):
                return
            if state[1] > 50:
                self.note(self.name_of(owner), cone=(min, round(state[1] + 2)))
            elif now - state[0] > 0.2:
                self.note(self.name_of(owner), home=(max, round(now - state[0], 2)))

    def note(self, kind, **news):
        """Merkt sich eine Eigenschaft einer Geschossklasse, je nach Regel den groessten oder kleinsten Wert."""
        info = self.kinds.setdefault(kind, {})
        for name, (rule, value) in news.items():
            best = rule(info.get(name, value), value)
            if name not in info or abs(best - info[name]) > 0.015:
                info[name] = best
                self.unsaved += 1

    def name_of(self, owner):
        return self.g.ue.name(self.g.ue.cls(owner))

    def flight(self, ue, owner, pos, here, now, move=None):
        """Antrieb eines Geschosses: Tempo, Schwerkraft und ob es nachlenkt. None = hat keinen, dann wird geschaetzt."""
        if owner in self.flights:
            return self.flights[owner]
        engine, out = self.engine_of.get(owner), None
        raw = ue.read(engine + self.m_speed, max(self.m_at) + 8) if engine else None
        if raw:
            speed = [v / 100 for v in struct.unpack_from("<3d", raw)]
            top, scale, force = (struct.unpack_from("<f", raw, at)[0] for at in self.m_at[:3])
            out = {"speed": speed, "grav": 9.8 * scale, "force": 0.0, "top": top / 100 if top else 999.0, "lead": 0.0,
                   "bend": 0.0, "fade": 0.0, "limit": 0.0}
            key = ue.ident(ue.cls(owner))
            if key in self.limits:  # kommt es der Figur so nahe, hoert es auf zu lenken
                form = self.shape(ue, ue.ptr(owner + self.limits[key]) or 0)
                if form and 0.3 < form[2] < 8:
                    out["limit"] = form[2]
                    self.note(self.name_of(owner), limit=(max, round(form[2], 2)))
            own = self.bends.get(key)  # lenkt nicht mit dem Antrieb, sondern im Skript
            goal = ue.weak(engine + self.m_speed + self.m_at[3]) if raw[self.m_at[4]] & 0x80 and (force > 1 or own) else 0
            spot = ue.read(goal + TRANSFORM + 0x20, 24) if goal else None
            if spot:
                gx, gy, _ = (a / 100 - b for a, b in zip(struct.unpack("<3d", spot), here))
                ours, rival = math.hypot(gx, gy), move and move["rival"]
                if rival in self.parts:  # lenkt es zu dem anderen, auf den der Angriff zielt?
                    rx, ry, _ = self.relative(ue, rival, [v * 100 for v in here])
                    ours = ours if ours < math.hypot(gx - rx, gy - ry) else 99
                if ours < 8 and own:
                    out["bend"], out["fade"] = (BENDING * (ue.f64(owner + at) or 0) for at in own)
                elif ours < 8:  # sonst gilt es jemand anderem
                    out["force"] = force / 100
                    vx, vy = self.run
                    size = vx * vx + vy * vy  # Zielpunkt = Figur + Tempo * lead
                    out["lead"] = min(max((gx * vx + gy * vy) / size, 0), 0.6) if size > 9 else self.leads.get(owner, 0.12)
                    self.leads[owner] = out["lead"]
            if not (move and move["rival"]):
                self.homing(owner, speed, struct.unpack("<3d", spot) if spot and out["force"] else None, pos, now, out["limit"])
        self.flights[owner] = out
        return out

    def facing(self, ue, c, x, y):
        """Blickrichtung des Gegners: dorthin geht der Strahl los."""
        raw = ue.read(self.parts[c][0] - BOUNDS + TRANSFORM, 32)
        if not raw:
            return math.atan2(-y, -x)
        ahead = rotate(struct.unpack("<4d", raw), (1, 0, 0))
        return math.atan2(ahead[1], ahead[0])

    def shape(self, ue, part):
        """(Mitte, halbe Laenge von oben, Radius, halbe Hoehe, Anstieg bis ans Ende) einer Kollisionszone in Metern, Mitte in
        Weltkoordinaten."""
        cls = ue.ident(ue.cls(part))
        if cls not in self.shapes:
            kind = next((k for k in ("Capsule", "Sphere", "Box") if ue.isa(part, k + "Component")), None)
            names = {"Capsule": ("CapsuleRadius", "CapsuleHalfHeight"), "Sphere": ("SphereRadius",), "Box": ("BoxExtent",)}
            self.shapes[cls] = kind, [ue.off(part, n) - part for n in names.get(kind, ())]
        kind, at = self.shapes[cls]
        raw = ue.read(part + TRANSFORM, 0x58)
        if not raw or not kind:
            box = ue.read(part + BOUNDS, 56)
            if not box:
                return None
            b = [v / 100 for v in struct.unpack("<7d", box)]
            return b[:3], (0, 0), max(b[3:5]), b[5], 0
        q, pos = struct.unpack_from("<4d", raw), [v / 100 for v in struct.unpack_from("<3d", raw, 0x20)]
        size = [abs(v) / 100 for v in struct.unpack_from("<3d", raw, 0x40)]
        if kind == "Sphere":
            r = (ue.f32(part + at[0]) or 0) * min(size)
            return pos, (0, 0), r, r, 0
        if kind == "Capsule":
            r = (ue.f32(part + at[0]) or 0) * min(size[:2])
            axis = rotate(q, (0, 0, max(0.0, (ue.f32(part + at[1]) or 0) * size[2] - r)))
            return pos, axis[:2], r, abs(axis[2]) + r, axis[2]
        ext = struct.unpack("<3d", ue.read(part + at[0], 24))
        axes = sorted((rotate(q, [ext[i] * size[i] if i == k else 0 for i in range(3)]) for k in range(3)),
                      key=lambda a: -math.hypot(a[0], a[1]))
        wide = math.hypot(*axes[1][:2])
        long = math.hypot(*axes[0][:2])
        scale = max(0.0, long - wide) / long if long else 0
        return pos, (axes[0][0] * scale, axes[0][1] * scale), wide, sum(abs(a[2]) for a in axes), axes[0][2]

    def hangs_on(self, ue, part, attacker):
        for _ in range(8):
            part = ue.ptr(part + self.c_parent)
            if not part:
                return False
            if ue.outer(part) == attacker:
                return True
        return False

    def clings(self, ue, part, attacker, form, me):
        """Kugel dicht um den Gegner, etwa ein Wirbel: damit rennt er uns um, ein Strahl waere laenglich."""
        (x, y, _), half, radius = form[:3]
        px, py, _ = self.relative(ue, attacker, me)
        far = math.hypot(x - me[0] / 100 - px, y - me[1] / 100 - py) + radius
        return radius >= CLINGS[0] and math.hypot(*half) < 0.3 and far < CLINGS[1] + 2 * self.muzzle(ue, attacker) \
            and self.hangs_on(ue, part, attacker)

    def effect(self, ue, owner):
        """Was fuer ein Effekt besitzt den Filter? None (z. B. der Gegner selbst), 'wave', 'other' oder bei Ringen
        'ShrinkSpeed' (zieht sich zusammen), 'ExpandSpeed' (breitet sich aus) oder 'Outer' (Druckwelle, wird dabei langsamer)."""
        cls = ue.cls(owner)
        key = ue.ident(cls)
        if key not in self.effect_class:
            names = [ue.name(s) for s in ue.supers(cls)]
            own = set(ue.props(cls)) if "PalSkillEffectBase" in names else set()
            ring = {"CurrentExpansion", "RingThickness"} <= own and next((n for n in ("ShrinkSpeed", "ExpandSpeed") if n in own), "")
            if {"ExpandSpeed", "AttackTrigger_Outer", "CollisionLifetime"} <= own:
                ring = "Outer"
            if {"HomingStregth", "HomingAttenuation"} <= own:
                self.bends[key] = [ue.props(cls)[n][0] for n in ("HomingStregth", "HomingAttenuation")]
            if "HomingLimit" in own:
                self.limits[key] = ue.props(cls)["HomingLimit"][0]
            if {"PullRadius", "EnablePull"} <= own:
                self.pulls[key] = [ue.props(cls)[n][0] for n in ("PullRadius", "EnablePull")]
            self.effect_class[key] = None if not own else "wave" if WAVE in names else ring or "other"
        return self.effect_class[key]

    def watch_zones(self, g, p, me, now):
        ue, seen, here = g.ue, {}, [v / 100 for v in me]
        carriers, empty, pals = set(), [], np.fromiter(self.near, "<u8", len(self.near))
        f, data, num, attacker, owner = self.zone_herd.read(self.filters, (self.radar.changes, len(self.filters)))
        ours = np.isin(attacker, pals)
        rows = list(zip(*(column[ours].tolist() for column in (f, data, num, attacker, owner))))
        state = self.radar.changes, len(self.plain), int(4 * now)  # wem sie gehoeren, aendert sich nie
        if state != self.fx_herd.state:
            self.owners = self.fx_herd.read(self.plain, state)
        for f in self.owners[0][np.isin(self.owners[1], pals)].tolist():
            raw = ue.read(f + self.f_parts, 12)
            if raw:
                rows.append((f, *struct.unpack("<Qi", raw), *[ue.outer(f)] * 2))
        for f, data, num, attacker, owner in rows:
            num = num & 0xffffffff
            if f in self.spent and self.spent[f] != ue.raw_name(owner):
                del self.spent[f]  # das Spiel hat den Speicher laengst neu vergeben
            if (ue.u32(owner + ue.layout.flags) or 0) & GARBAGE_FLAGS:
                continue  # laengst zerstoert, trifft nicht mehr
            mine = effect = self.effect(ue, owner)
            if effect and ue.u8(owner + self.e_idle):
                self.spent.pop(f, None)
                continue  # liegt nur im Vorrat, trifft nicht
            move = self.moves.get(attacker)
            if effect and self.pulls and ue.ident(ue.cls(owner)) in self.pulls:
                self.suction(ue, owner, move, me, now)
            if not num:
                if effect:
                    empty.append((f, owner, effect, attacker, move))
                continue
            if not 0 < num <= 64:
                continue
            for i in range(num):
                part = ue.weak(data + 8 * i)
                form = self.shape(ue, part) if part else None
                if not form:
                    continue
                pos, half, radius, tall, lift = form
                source = ue.outer(part)  # Geschosse koennen bei ihrem Verteiler angemeldet sein, sogar beim Gegner selbst
                effect = mine or ("other" if source != attacker and source in self.engine_of else None)
                source = source if effect else owner
                if source != owner and source in self.engine_of:
                    carriers.add(source)
                    self.effect(ue, source)
                else:
                    source = owner
                zone = self.zones.get((f, part))
                if not zone:
                    body = owner == attacker or not effect and ue.outer(owner) == attacker or self.clings(ue, part, attacker, form, me) \
                        or effect and "ram" in self.kinds.get(self.name_of(source), {})
                    if body and not effect and (self.follows(ue, part, attacker, pos, now) or self.planted(ue, part, attacker, pos, me)):
                        body = False  # gehoert zwar ihm, bricht aber irgendwo aus dem Boden
                    # Zonen gleich zu Beginn gehoeren zu Rammangriffen, bekannte Angriffe kennen ihre Abschusszeit
                    fresh = move and move["me"] and move["waza"] not in self.learned and now - move["start"] > 0.2
                    zone = Zone(now, body, bool(fresh) and not body)
                    zone.attacker, zone.beam = attacker, not body and (
                        self.hangs_on(ue, part, attacker) or bool(effect) and "chases" in self.kinds.get(self.name_of(source), {}))
                    zone.move = move if move and now - move["start"] < 12 else None
                    for c, old in self.tails:  # vielleicht noch vom vorigen Angriff
                        if c == attacker and any(e["kind"] in ("spot", "haunt") and abs(old["start"] + e["t"] - now) < 0.25
                                                 for e in self.learned.get(old["waza"], ())):
                            zone.move = old
                    zone.kind = self.name_of(source) if effect and not body else f"#{zone.move['waza']}" if zone.move and not body and not zone.beam else ""
                    zone.tag = ue.name(part) if body and effect else ""
                    zone.marks = bool(zone.kind) and ue.u8(part + self.c_enabled) not in (1, 3)  # erst nur angekuendigt
                    zone.aimed = zone.aimed and not zone.marks and zone.kind not in self.kinds
                    base = ue.read(ue.ptr(ue.off(source, "RootComponent")) + TRANSFORM, 32) if effect else None
                    zone.yaw = yaw(struct.unpack("<4d", base)) if base else 0.0
                    if zone.marks and not zone.beam and "arm" in self.kinds.get(zone.kind, {}):
                        self.happened(zone.move, now + self.kinds[zone.kind]["arm"], ("spot", "self"))
                        self.in_sight(zone.move, now, self.kinds[zone.kind], radius)
                    zone.turns, zone.top, zone.home = [], 0, tuple(pos)
                    zone.under = effect and not body and math.dist(pos[:2], here[:2]) < 0.4
                    self.puddle(zone, pos, radius)
                on = ue.u8(part + self.c_enabled) in (1, 3)
                zone.update(now, tuple(pos), radius, on, here, half, tall)
                zone.lift = lift
                if zone.beam and effect and on and self.loosened(zone, self.flight(ue, source, pos, here, now, zone.move)):
                    self.let_go(zone, now)
                if effect and on and not zone.body and math.hypot(*half) > 1.5:
                    self.draw(ue, zone, attacker, me)
                free = effect and not zone.beam and not zone.body  # bewegt sich unabhaengig vom Gegner
                motor = self.flight(ue, source, pos, here, now, zone.move) if free else None
                if motor and math.hypot(*motor["speed"]) < 0.1 and (on and (zone.pull or math.hypot(*zone.speed) > 0.5) or self.slides(zone)):
                    motor = zone.motor = None  # der Antrieb steht still, etwas anderes bewegt die Zone
                if free and on and not motor and math.hypot(*half) > 3:
                    self.swing(zone, now)
                    if now - zone.first > 1.8 and self.sprouts(ue, zone, attacker, me):
                        self.chasing(zone)
                if motor:
                    zone.core = min(0.5, radius)
                    if on and zone.first == now:
                        lay = self.zones.get((f, 0), zone).rest
                        if lay and now - lay > 0.5:
                            self.note(zone.kind, fuse=(max, round(now - lay, 2)))
                    self.launch(zone, now, motor)
                if on and zone.first == now and zone.marks and zone.launched is None and math.hypot(*zone.speed) < 1 \
                        and 0.1 < now - zone.born < 15:
                    self.note(zone.kind, arm=(min, round(now - zone.born, 2)), last=(max, round(now - zone.born, 2)))
                    if zone.settled and 0.15 < (gap := now - zone.settled) < 3 and abs(gap - self.kinds.get(zone.kind, {}).get("leap", gap)) < 0.08:
                        self.note(zone.kind, leap=(min, round(now - zone.settled, 2)))
                    self.remember(zone.move, now, {"kind": "sky"})  # kuendigt sich jedes Mal selbst an
                    if zone.gap() > 0.6:  # wir haben sie nicht ausgeloest
                        self.note(zone.kind, late=(min, round(now - zone.born, 2)))
                if on and zone.body and zone.strike and zone.move.get("clip"):
                    clip = zone.move["clip"]
                    if clip["name"] != zone.within and 0.1 < now - clip["begin"][0] < 0.4:  # bleibt im naechsten Ablauf scharf
                        zone.strike[1:3] = max(zone.strike[1], round(clip["begin"][0] - zone.since, 2)), \
                            max(zone.strike[2], round(radius + math.hypot(*half), 2))
                        zone.snap = pos, half, radius, self.relative(ue, attacker, me), here
                        self.struck(ue, zone, clip["begin"][0], (clip["name"], clip["begin"][1]))
                if on and zone.body and zone.strike:
                    self.trace(ue, zone, me, now)
                if zone.ever and not on:
                    if mine:
                        self.spent[f] = ue.raw_name(owner)  # ausgebrannt, der Effekt liegt nur noch herum
                    self.ended(zone, now)
                if on and zone.first == now:
                    zone.snap = pos, half, radius, self.relative(ue, attacker, me), here
                    zone.early = self.aiming(zone) if effect else 0
                    if zone.body and zone.move and zone.move["me"]:
                        self.struck(ue, zone, now)
                    clip = (zone.move or {}).get("clip")
                    if free and not motor and clip and clip["begin"][0] - zone.move["start"] > 0.5:
                        x, y, _ = zone.snap[3]  # wann der Ablauf beginnt, ist jedes Mal anders, die Stelle darin nicht
                        a, dx, dy = self.facing(ue, attacker, x, y), zone.pos[0] - x, zone.pos[1] - y
                        zone.cue = clip["name"], round(clip["at"], 3), round(dx * math.cos(a) + dy * math.sin(a), 1), \
                            round(dy * math.cos(a) - dx * math.sin(a), 1), round(zone.pos[2] + zone.tall - zone.snap[3][2], 2)
                    zone.event = self.happened(zone.move, now, ("spot", "self", "haunt") if not zone.beam else ("beam",))
                if zone.under and zone.event and self.jolt > 1.2 and 0 < now - zone.born < 0.12:  # fest wie eine Eissaeule: schob uns zur Seite
                    zone.under, push = False, math.atan2(here[1] - zone.home[1], here[0] - zone.home[0])
                    if abs(turn(zone.event.get("push", 9), push)) > 0.3:
                        zone.event["push"] = round(push, 2)
                        self.unsaved += 1
                clip = zone.beam and on and (zone.move or {}).get("clip")
                if clip and clip["pace"] > 8 and min(now - zone.first, clip["now"] - clip["begin"][0]) > 0.06 and zone.ahead() < 10:
                    zone.beam, zone.body = False, True  # kein Strahl: Er rennt selbst los und hat die Zone vor sich
                    if zone.kind:
                        self.note(zone.kind, ram=(max, 1))
                    zone.kind, known = "", self.learned.get(zone.move["waza"], [])
                    known[:] = [e for e in known if e["kind"] != "beam"]
                    zone.snap = pos, half, radius, self.relative(ue, attacker, me), here
                    since = max(zone.first, clip["begin"][0])  # vielleicht war sie schon beim Ausholen an
                    self.struck(ue, zone, since, (clip["name"], max(clip["at"] - (now - since), 0.001)))
                if zone.beam and on and effect and zone.ahead() < 4.5 and self.whips(ue, zone, attacker, me):
                    self.note(self.name_of(source), ram=(max, 1))  # ab dem naechsten Mal merkt er sich die Bahn
                if zone.beam:
                    self.watch_beam(ue, zone, me, now)
                else:
                    seen[f, part] = zone
                    if effect and not motor:
                        self.follow(zone, now)
                        if zone.pull and zone.on and not zone.learned:
                            self.haunt(zone)
                    self.learn(ue, zone, now)
                    continue
                seen[f, part] = zone
        for f, owner, effect, attacker, move in empty:
            if owner not in carriers:  # sonst ist es ueber seine Trefferflaeche schon bekannt
                self.watch_effect(g, p, f, owner, effect, attacker, move, here, now, seen)
        for key, zone in self.zones.items():
            if key not in seen:
                if zone.motor and now - zone.born < 0.25:
                    self.spurt(zone, now)
                if not zone.learned:
                    self.learn(ue, zone, now, True)  # schon wieder weg
                self.ended(zone, now)
                self.lost.append((now, zone))
        self.lost = [x for x in self.lost if now - x[0] < 0.4]
        self.zones = {k: z for k, z in seen.items() if not z.beam}
        self.effects = {k: v for k, v in self.effects.items() if k in seen or now - v[1] < 0.3}
        for key, zone in seen.items():
            if zone.beam:
                self.zones[key] = zone

    def origin(self, zone, pos, near):
        """Effekte desselben Gegners, die bis eben genau hier waren."""
        old = [z for z in (*self.zones.values(), *(z for _, z in self.lost)) if z is not zone and z.attacker == zone.attacker
               and z.kind and z.kind != zone.kind and not z.beam and z.track and zone.born - z.born > 0.3]
        return sorted((z for z in old if math.dist(z.track[-1][1][:2], pos[:2]) < near), key=lambda z: math.dist(z.track[-1][1][:2], pos[:2]))

    def bang(self, zone):
        """Genau hier schlug eben ein geworfenes Geschoss ein: so gross ist die Explosion, die seine Art ausloest."""
        if zone.body or zone.motor or zone.launched or not 1 < zone.radius < 4.5 or math.hypot(*zone.half) > 1:
            return
        for when, spot, kind, attacker in self.embers:
            if attacker == zone.attacker and kind != zone.kind and -0.05 < when - zone.first < 0.15 and math.dist(spot[:2], zone.home[:2]) < 1:
                self.note(kind, bang_r=(max, round(zone.radius, 1)), bang_s=(max, self.kinds.get(zone.kind, {}).get("burn", 0.3)))

    def inherit(self, zone):
        """Erkennt Explosionen, die sich vorher genau hier angekuendigt haben, als fallender Kristall oder mit einem Zeichen
        am Boden. Beim naechsten Mal stehen Ort, Zeitpunkt und Groesse schon fest, sobald das Zeichen erscheint."""
        if zone.radius > 1 and -1.1 < zone.pos[2] < -0.5:  # wie tief sinkt so ein Geschoss, bis es am Boden platzt?
            for old in self.zones.values():
                if old.attacker == zone.attacker and old.kind != zone.kind and old.launched and old.motor and old.motor["grav"] > 0 and old.track \
                        and math.dist(old.track[-1][1], zone.home) < 1:
                    self.note(old.kind, low=(max, round(zone.pos[2], 2)))
                    break
        for old in self.origin(zone, zone.home, 1.5) if zone.radius > 4.5 else ():
            if old.pull and not old.motor:  # es lief uns bis eben hinterher
                self.note(old.kind, bang=(min, round(zone.first - old.born, 2)), size=(max, round(zone.radius, 2)))
                zone.parent = old.kind
                return
        for when, spot, kind, _ in self.embers if zone.radius > 2 else ():  # hier steckt schon eine Weile etwas im Boden
            if math.dist(spot[:2], zone.home[:2]) < 0.8 and 0.4 < zone.first - when < 5 and kind != zone.kind:
                self.note(kind, relay=(min, round(zone.first - when, 2)), relast=(max, round(zone.first - when, 2)), blast=(max, round(zone.radius, 2)))
                zone.parent = kind
                return
        for old in self.origin(zone, zone.home, 0.25):
            age, falls = zone.first - old.born, not old.bullet
            if old.bullet and old.flew:  # flog bis eben noch: hat es einen Zeitzuender?
                info, way = self.kinds.setdefault(old.kind, {}), round(math.dist(old.home, old.track[-1][1]), 1)
                if abs(info.get("life", 0) - age) < 0.06 and (age > 2 or abs(info.get("way", way) - way) > 0.3 * way) and not info.get("timed"):
                    info["timed"] = True  # gleich lange unterwegs, obwohl der Weg ein anderer war oder ein Schuss laengst da waere
                if age > info.get("life", 0):
                    info["way"] = way
                self.note(old.kind, life=(max, round(age, 2)), size=(max, round(zone.radius, 2)))
                zone.parent = old.kind
                return
            if math.dist(old.home[:2], zone.home[:2]) > 0.25 or age > 4 or old.launched and old.bullet \
                    or falls and (abs(old.finish - zone.first) > 0.06 + planner.DELAY or old.size < 0.25):
                continue
            if not self.announce(old, zone.move, age):
                if old.soon:
                    zone.parent = old.kind
                    return
                continue
            zone.parent = old.kind
            if falls:
                self.kinds[old.kind]["under"] = 1  # faellt senkrecht, der Ort steht also schon fest, solange sie noch schwebt
            self.note(old.kind, **({"grow": (max, round(zone.radius / old.size, 2))} if falls else {"size": (max, round(zone.radius, 2))}))
            half = zone.snap[1]
            if math.hypot(*half) > 0.3:  # laengliche Explosion: ihre Richtung haengt an der des Zeichens
                self.kinds[old.kind].update(l=round(math.hypot(*half), 1), a=round(math.atan2(half[1], half[0]) - old.yaw, 2))
                self.unsaved += 1
            return

    @staticmethod
    def foretold(z, info):
        """Kuendigt die Zone eine Explosion an? Manche Klassen gibt es auch bei anderen Angriffen, dort bedeuten sie nichts."""
        return "drop" in info and not z.beam and not z.body and info["latest"] - info["drop"] < 0.35 \
            and (not z.move or z.move["waza"] in info["by"])

    def watch_beam(self, ue, zone, me, now):
        """Haengt am Gegner: als mitdrehenden Strahl behandeln, nicht als Geschoss."""
        x, y, _ = self.relative(ue, zone.attacker, me)
        cx, cy = zone.pos[0] - x, zone.pos[1] - y
        bearing, half = math.atan2(-y, -x), math.hypot(*zone.half)
        if half > LONG:  # die Richtung des Strahls selbst, er kann auch neben dem Gegner beginnen
            angle = math.atan2(zone.half[1], zone.half[0])
            angle += math.pi if cx * zone.half[0] + cy * zone.half[1] < 0 else 0
            ahead, zone.shift = cx * math.cos(angle) + cy * math.sin(angle), cy * math.cos(angle) - cx * math.sin(angle)
            zone.near = ahead - half
        else:
            angle, ahead, zone.shift, zone.near = math.atan2(cy, cx), math.hypot(cx, cy), 0.0, min(zone.radius, math.hypot(cx, cy))  # eine Kugel um ihn herum ist auch innen gefaehrlich
        length = ahead + half + zone.radius
        high, foreign = zone.height() > 0.6, self.foreign(zone)
        free = half > LONG and (self.scissors(zone, x, y, angle) or foreign)
        if zone.on:
            zone.top = max(zone.top, length)
            if length < 0.35 * zone.top > 5:  # er endet dicht vor dem Gegner im Boden
                zone.steep = (zone.steep or (now,))[0], now
                if length < 5:
                    zone.low = now
            elif zone.steep:
                if zone.steep[1] - zone.steep[0] > 0.3 and now - zone.steep[1] < 0.1:
                    self.remember(zone.move, max(zone.low, zone.steep[0]), {**self.beam_event(ue, zone), "lift": 1})  # beim naechsten Mal rechnet er damit
                zone.steep = None
            if not foreign:
                self.jitter(zone, angle, bearing, 40 if self.scale == "walk" else 13)
            if zone.spray and not free:
                angle = bearing
            if free and zone.turns and abs(turn(zone.turns[-1][1], angle)) > 0.5:  # im ersten Bild liegt er noch irgendwie, das war keine Drehung
                zone.turns = []
            zone.turns = [t for t in zone.turns if now - t[0] < 0.12] + [(now, angle, bearing)]
            t0, a0, b0 = zone.turns[0]
            if now - t0 > 0.08 and abs(turn(a0, b0)) > 0.12:
                zone.follow = getattr(zone, "follow", []) + [max(0.0, turn(a0, angle) / turn(a0, b0) / (now - t0))]
            slope = zone.lift / half * (1 if cx * zone.half[0] + cy * zone.half[1] > 0 else -1) if half > 0.3 else 0
            left, last = self.sinks(zone, now, slope, math.hypot(x, y) - ahead) if half > LONG else (0.0, 99.0)
            least, most, count = self.kinds.get(zone.kind, {}).get("glow", (0, 99, 0))
            if count > 1 and most - least < 0.35:  # dann ist auch bekannt, wann er wieder ausgeht
                last = min(last, max(0.08, most + 0.04 - (now - zone.first)))
            if left > 0.2:
                zone.above, zone.cross = True, 0
            if zone.steep and zone.steep[1] == now and half > LONG and not foreign:
                self.rises(zone, x, y, angle, length, slope, last, now)
            if not left and not zone.cross and length > math.hypot(x, y):
                zone.cross = now
            if free and not high and left < 1.4:
                self.beams.append(free_beam(zone, now, angle, left, last, self.ceiling(zone.pos[2] - half * slope, zone.radius, slope)))
                if self.scale == "walk" and not foreign:
                    self.hug(ue, zone.attacker, x, y, abs(zone.shift) + zone.radius, self.follow_of(zone))
            elif not high and left < 1.4:
                self.beams.append(Beam(zone.attacker, x=x, y=y, angle=angle, width=zone.radius, length=ahead + half, start=zone.near,
                                       shift=zone.shift, follow=0.0 if foreign else self.follow_of(zone), spray=zone.spray, left=left, last=last, zone=zone,
                                       tired=zone.fled > 1, top=self.ceiling(zone.pos[2] - ahead * slope, zone.radius, slope)))
                if half > LONG and not zone.spray and not foreign:
                    self.hug(ue, zone.attacker, x, y, abs(zone.shift) + zone.radius, self.follow_of(zone))
        elif zone.ever and not zone.learned:
            self.learn_beam(ue, zone)
        elif not zone.ever and half > LONG and not high and zone.move and not foreign:
            self.aims(zone, x, y, angle, ahead + half, now)

    def rises(self, zone, x, y, angle, length, slope, last, now):
        """Der Strahl endet vor uns im Boden und hebt sich gerade: Wann streicht er ueber uns hinweg?"""
        zone.lifts = [t for t in zone.lifts if now - t[0] < 0.1] + [(now, math.atan(-slope))]
        (since, before), (_, tilt), far = zone.lifts[0], zone.lifts[-1], math.hypot(x, y)
        rate = (before - tilt) / (now - since) if now - since > 0.05 else 0
        if rate > 0.3 and far > length:
            left = max(0.0, tilt - math.atan2(-slope * length, far)) / (rate * 1.4)  # er wird dabei noch schneller
            if left < 0.6:
                self.beams = [b for b in self.beams if b.zone or b.attacker != zone.attacker]  # genauer als das Gelernte
                self.beams.append(Beam(zone.attacker, x=x, y=y, angle=angle, width=zone.radius, length=zone.top, start=zone.near,
                                       shift=zone.shift, follow=self.follow_of(zone), left=left, last=max(0.1, last - left), zone=zone,
                                       tired=zone.fled > 1))

    def aims(self, zone, x, y, angle, length, now):
        """Ein Zielstrahl, der noch nichts tut: wo er gleich trifft, sieht man an ihm selbst besser als am gelernten Durchschnitt."""
        start = zone.move["start"]
        e = min((e for e in self.learned.get(zone.move["waza"], ()) if e["kind"] == "beam"), key=lambda e: abs(start + e["t"] - now), default=None)
        left = start + e["t"] - now if e else 9
        if not -0.1 < left < 0.8 or length < 0.6 * e["len"]:
            return
        self.beams = [b for b in self.beams if b.zone or b.seen or b.attacker != zone.attacker]
        self.beams.append(Beam(zone.attacker, x=x, y=y, angle=angle, width=max(zone.radius, e["r"]), length=max(length, e["len"]),
                               start=zone.near, shift=zone.shift, follow=e.get("k", FOLLOW) if left > e.get("stop", 0) else 0,
                               early=max(zone.early or 0, e.get("k0", 0)), left=max(0.0, left), last=e.get("last", 99.0) + min(left, 0), seen=True))

    def scissors(self, zone, x, y, angle):
        """Ab drei Strahlen zugleich, die auseinandergehen, zielen sie nicht auf uns, sondern schwenken durch einen festen Faecher
        vor dem Gegner. Merkt sich, wie breit der ist: neben und hinter dem Gegner ist man sicher. Liegen sie alle parallel, ist es
        ein einziger dicker Strahl, und der verfolgt uns wie jeder andere."""
        crowd = [z.half for z in self.zones.values() if z.beam and z.attacker == zone.attacker and z.kind == zone.kind
                 and math.hypot(*z.half) > LONG]
        self.sheaf = self.sheaf or len(crowd) > 2
        if not zone.move:
            return False
        if "scissors" not in zone.move and (len(crowd) < 3 or max(
                abs(zone.half[0] * b - zone.half[1] * a) / math.hypot(*zone.half) / math.hypot(a, b) for a, b in crowd) < 0.15):
            return False
        fan = zone.move.setdefault("scissors", [angle, 0.0, 0.0])
        off = turn(fan[0], angle)
        fan[1], fan[2] = min(fan[1], off), max(fan[2], off)
        self.fans[zone.attacker] = x, y, fan
        return True

    @staticmethod
    def sinks(zone, now, slope, further):
        """Geht der Strahl noch ueber uns hinweg? (Sekunden, bis er sich auf unsere Hoehe gesenkt hat, wie lange er dann trifft)"""
        rise = zone.pos[2] + slope * further
        zone.tilts = [t for t in zone.tilts if now - t[0] < 0.12] + [(now, rise)]
        spare, (since, before) = rise - TALL - zone.radius, zone.tilts[0]
        if spare < 0.4:
            return 0.0, 99.0
        rate = (before - rise) / (now - since) if now - since > 0.03 else 0
        if rate > 3:
            return spare / rate, 2 * (TALL + zone.radius) / rate + 0.1
        if rate > -1 and (spare < 1.2 or now - zone.born < 0.5):
            return spare / 6, 99.0  # frisch, oder er senkt sich langsam auf uns: der zielt noch, also nicht stehen bleiben
        return 9.0, 9.0

    @staticmethod
    def jitter(zone, angle, bearing, window):
        """Erkennt Maschinengewehre: die Richtung springt jedes Bild zufaellig um uns herum, statt nachzulaufen. window: in so vielen
        Bildern. Wer sich dauernd teleportiert, laesst auch einen gewoehnlichen Strahl hin und her schwenken, aber langsamer."""
        if zone.sways and abs(turn(zone.sways[-1][0], angle)) < 0.001:
            return  # noch dasselbe Bild
        zone.sways = zone.sways[-39:] + [(angle, turn(bearing, angle))]
        steps = [turn(a[0], b[0]) for a, b in zip(zone.sways[-window:], zone.sways[-window:][1:])]
        if sum(a * b < 0 and min(abs(a), abs(b)) > 0.05 for a, b in zip(steps, steps[1:])) >= 4:
            off = sorted(o for _, o in zone.sways)
            zone.spray = max(zone.spray, min((off[-1] - off[0]) / 2, 0.6))

    @staticmethod
    def aiming(zone):
        """Wie schnell hat er sich in der halben Sekunde vor dem Schuss nachgedreht? 0 = nicht zu erkennen."""
        aims = [a for a in (zone.move or {}).get("aims", ()) if a[0] <= zone.first]
        if len(aims) < 5 or aims[-1][0] - aims[0][0] < 0.2 or abs(turn(aims[0][2], aims[-1][2])) < 0.15:
            return 0  # wir liefen nicht um ihn herum
        off = sum(abs(turn(a, b)) for _, a, b in aims) / len(aims)
        return min(20.0, max(0.0, abs(turn(aims[0][1], aims[-1][1])) / (aims[-1][0] - aims[0][0]) / max(off, 0.03)))

    @staticmethod
    def follow_of(zone):
        if zone.spray:
            return 20.0
        seen = sorted(getattr(zone, "follow", ()))
        return min(20.0, max(1.5, seen[len(seen) // 2])) if len(seen) > 8 else FOLLOW

    def puddle(self, zone, pos, radius):
        """Giftpfuetze: hat selbst keine Kollision und vergiftet jeden, der darin steht. Das Geschoss davor merkt sich, wie gross sie wird."""
        if "Swamp" in zone.kind:
            zone.pool = max(radius, 1.8)
            for z in self.zones.values():
                if z.launched and z.attacker == zone.attacker and z.kind and z.kind != zone.kind and math.dist(z.track[-1][1][:2], pos[:2]) < 1:
                    self.note(z.kind, blow=(max, round(max(radius, 1.8), 1)), smoke=(max, 3.0))

    def suction(self, ue, owner, move, me, now):
        """Ein Sturm, der alles in sein Zentrum zieht, so schnell wie man laeuft: da kommt nur weg, wer vorher draussen ist."""
        size, on = self.pulls[ue.ident(ue.cls(owner))]
        size = (ue.f64(owner + size) or 0) / 100
        if not 3 < size < 60 or not ue.u8(owner + on):
            return
        root = ue.ptr(ue.off(owner, "RootComponent"))
        raw = ue.read(root + TRANSFORM + 0x20, 16) if root else None
        if raw:
            x, y = struct.unpack("<2d", raw)
            self.avoid.append(((x - me[0]) / 100, (y - me[1]) / 100, size + 1))
        first, seen = self.storms.get(owner, (now, now))
        self.storms[owner] = first, _ = first if now - seen < 0.3 else now, now
        if not move or first < move["start"]:  # der ist noch vom vorigen Angriff
            return
        event = next((e for e in self.learned.get(move["waza"], ()) if e["kind"] == "pull"), None) \
            or self.remember(move, first, {"kind": "pull", "r": round(size, 1)})
        if event and now - move["start"] - event["t"] > event.get("last", 0) + 0.1:
            event["last"], self.unsaved = round(now - move["start"] - event["t"], 1), self.unsaved + 1

    def watch_effect(self, g, p, f, owner, effect, attacker, move, here, now, seen):
        """Effekt ohne angemeldete Zone: Bodenwelle oder ein Geschoss, das erst beim Einschlag explodiert."""
        ue = g.ue
        if effect in LEVEL:
            state = self.effects.setdefault(f, [effect, now, now])
            state[1] = now
            self.ring(owner, attacker, move, here, now, effect, now - state[2], state)
            return
        if effect == "wave":
            if f in self.effects:
                self.effects[f][1] = now
                return
            self.effects[f] = ["wave", now]
            radius, high = ((ue.f64(ue.off(owner, n)) or 0) / 100 for n in ("ImpactRaidus", "ImpactHeight"))
            x, y, z = self.relative(ue, attacker, [v * 100 for v in here])
            raw = ue.read(ue.ptr(ue.off(owner, "RootComponent")) + TRANSFORM + 0x30, 8)
            up = struct.unpack("<d", raw)[0] / 100 - here[2] - z if raw else 0
            self.remember(move, now, {"kind": "wave", "r": round(radius, 1), "h": round(high, 1), "u": round(up, 1)})
            me = [v * 100 for v in here]
            top = self.over(ue, attacker, {"h": high, "u": up}, me)[2]
            if math.hypot(x, y) < radius + 1 and now - self.last_roll > 0.4 and self.loose and not self.clears(ue, me, top, 0):
                self.step(g, p, *(self.way if any(self.way) else (1, 0)), now)  # kam unerwartet: sie ist kuerzer als der Schutz einer Rolle
            return
        root = ue.ptr(ue.off(owner, "RootComponent"))
        raw = ue.read(root + TRANSFORM, 56) if root else None
        if not raw:
            return
        pos = tuple(v / 100 for v in struct.unpack_from("<3d", raw, 0x20))
        zone = self.zones.get((f, 0))
        if not zone and self.hangs_on(ue, root, attacker):
            return  # Lichtspiel am Gegner, etwa beim Aufladen
        if not zone:
            zone = Zone(now)
            zone.bullet, zone.attacker, zone.beam, zone.move = True, attacker, False, move
            zone.kind, zone.home = self.name_of(owner), pos
            shots = [e for e in self.learned.get(move["waza"], ()) if e["kind"] == "shot"] if move else ()
            zone.blast = self.kinds.get(zone.kind, {}).get("r") or max((e["r"] for e in shots), default=1.0)
            form = self.shape(ue, root)
            zone.core = min(max(form[2] if form else 0.5, 0.3), 1.5)
            zone.hull = 0 if "r" in self.kinds.get(zone.kind, {}) else self.hull(ue, owner)
            self.puddle(zone, pos, 0)
        zone.yaw = yaw(struct.unpack_from("<4d", raw))
        motor = self.flight(ue, owner, pos, here, now, zone.move)
        flies = math.hypot(*(motor["speed"] if motor else zone.speed)) > (3 if motor else 8)
        form = self.shape(ue, zone.hull) if zone.hull else None
        if form:
            pos, half, radius, tall, zone.lift = form
            zone.update(now, tuple(pos), radius, flies and ue.u8(zone.hull + self.c_enabled) in (1, 3), here, half, tall)
        else:
            zone.update(now, pos, zone.blast, flies, here)
        seen[f, 0] = zone
        if not motor:
            self.follow(zone, now)
        if motor:
            self.launch(zone, now, motor)
        elif zone.pull:  # fliegt nicht, sondern zieht uns hinterher
            if zone.event or not zone.learned:
                self.haunt(zone)
                zone.event = None
        elif zone.launched and not zone.learned:
            zone.learned = True
            zone.event = self.shoot(ue, zone, zone.blast)

    @staticmethod
    def hull(ue, owner):
        """Die Trefferflaeche eines Geschosses, das keine Zone anmeldet. Andere Bauteile suchen nur Ziele oder Gras."""
        best = 0, 0
        for part in ue.items(ue.off(owner, "BlueprintCreatedComponents")):
            if part and ue.isa(part, "ShapeComponent") and ue.name(part) not in ("HomingLimit", "MovementSphereRoot", "FoliageDetector"):
                size = (ue.f64(part + BOUNDS + 48) or 0) / 100
                if best[0] < size < 4:
                    best = size, part
        return best[1]

    def ring(self, owner, attacker, move, here, now, kind, age, state):
        """Ein Ring, der sich von allen Seiten zusammenzieht oder nach einem Einschlag ausbreitet. Ihm entkommt man nicht zu
        Fuss, aber mit einem Sprung."""
        ue = self.g.ue
        root = ue.ptr(ue.off(owner, "RootComponent"))
        raw = ue.read(root + TRANSFORM + 0x20, 24) if root else None
        if not raw:
            return
        x, y, z = (a / 100 - b for a, b in zip(struct.unpack("<3d", raw), here))
        grows, slow = kind != "ShrinkSpeed", 0
        if kind == "Outer":
            form = self.shape(ue, ue.ptr(ue.off(owner, "AttackTrigger_Outer")))
            life, top = ue.f32(ue.off(owner, "CollisionLifetime")) or 2, ue.f64(ue.off(owner, "ExpandSpeed")) / 100
            if not form or age > life:
                return
            size, thick, slow = form[2], WIDTH, top / SPREAD
            speed = max(top - slow * age, 0.01)
        else:
            size, thick, speed = (ue.f64(ue.off(owner, n)) / 100 for n in ("CurrentExpansion", "RingThickness", kind))
        begin = SHOCK
        if kind == "ExpandSpeed":  # manche wachsen schneller, als dort steht, und fangen groesser an
            name = ue.name(ue.cls(owner))
            if age > 0.1 and len(state) == 3:
                state.append((now, size))
            elif len(state) == 4 and now - state[3][0] > 0.6:
                real = (size - state[3][1]) / (now - state[3][0]) / speed
                state.append(real)
                if 0.12 < abs(real - 1) < 1 and "surge" not in self.kinds.get(name, {}):
                    self.kinds.setdefault(name, {})["surge"] = [round(max(size - real * speed * age, SHOCK), 1), round(real, 2)]
                    self.unsaved += 1
            begin, more = self.kinds.get(name, {}).get("surge", (SHOCK, 1))
            speed *= more
        if grows and not age:
            self.remember(move, now, {"kind": "sky"})
            fresh = Zone(now)
            fresh.attacker = attacker
            for rock in self.origin(fresh, (x + here[0], y + here[1]), 0.5)[:1]:  # der Einschlag, aus dem er entstanden ist
                known = self.announce(rock, move, now - rock.born, ring=[begin, round(thick, 2), round(speed, 1)] + [slow] * bool(slow))
                if known and math.dist(rock.home[:2], (x + here[0], y + here[1])) < 0.3:
                    self.kinds[rock.kind]["under"] = 1  # fiel senkrecht: der Ort steht schon fest, solange er noch schwebt
        if age < 0.05:  # vorher stehen noch die Werte vom letzten Mal drin
            if not grows:
                return
            size = begin + speed * age
        if abs(z) < 7:
            up = z + here[2] - self.floor
            self.threats.append(Ring(attacker, place=(x, y), size=size, thick=thick, pace=speed if grows else -speed, slow=slow,
                                     up=math.copysign(max(abs(up) - 0.5, 0), up),  # in der Ebene liegt er bis zu 0,5 m hoch
                                     square=kind == "ExpandSpeed", level=LEVEL[kind]))

    def announce(self, sign, move, age, **what):
        """Merkt sich: sign kuendigt bei diesem Angriff an, dass nach age Sekunden genau dort etwas passiert. Nur das erste zaehlt."""
        info = self.kinds.get(sign.kind, {})
        if age > info.get("drop", 9) + 0.35:
            return False
        if sign.soon:
            return False
        sure = info.get("sure", 3 if "drop" in info else 0)
        if age < info.get("latest", 0) - 0.35:  # viel frueher als sonst: Ausreisser an einem Baum oder Hang, oder lagen wir falsch?
            sign.soon = True
            when, count = info.get("early", (age, 0))
            info["early"] = [round(age, 2), count + 1 if abs(when - age) < 0.1 else 1]
            self.unsaved += 1
            if info["early"][1] <= sure:
                return False
            del info["drop"], info["latest"], info["early"]
            info["sure"] = 1
        elif info.get("early", (0, 0))[1]:  # doch wieder wie gewohnt
            info["early"][1] -= 1
        elif sure < 3:
            self.kinds.setdefault(sign.kind, {})["sure"] = sure + 1
        self.note(sign.kind, drop=(min, round(age, 2)), latest=(max, round(age, 2)))
        info = self.kinds[sign.kind]
        by = info.setdefault("by", [])
        if move and move["waza"] not in by:
            by.append(move["waza"])
        info.update(what)
        self.unsaved += bool(what)
        return True

    # ---------- Lernen ----------
    def shoot(self, ue, zone, radius):
        """Merkt sich einen Abschuss: wann, wie schnell und ob das Geschoss nachlenkt."""
        raw = ue.read(self.parts[zone.attacker][0], 56) if zone.attacker in self.parts else None
        size, m = struct.unpack("<7d", raw)[3] / 100 if raw else 1, zone.motor
        x, y, _ = self.relative(ue, zone.attacker, self.last_me)
        if m and math.hypot(*zone.speed) < 1:
            return self.remember(zone.move, zone.launched, {"kind": "sky"})  # faellt vom Himmel, das sieht man rechtzeitig
        sudden = math.hypot(*zone.speed) > 100  # so schnell da, dass es egal ist, wo genau es losfliegt
        dx, dy, flat = zone.start[0] - x, zone.start[1] - y, math.hypot(x, y) or 1
        ahead, aside = -(dx * x + dy * y) / flat, abs(dx * y - dy * x) / flat
        barrel = size + 3 < math.hypot(dx, dy) < size + 7 and ahead > 0 and aside < 1.5 + 0.15 * ahead and math.hypot(*zone.speed) > 20  # langer Arm als Kanone
        if "breath" in self.kinds.get(zone.kind, {}):  # ob eine Kugel uns trifft, haengt nur davon ab, wo der Kopf gerade hinzeigt
            return self.remember(zone.move, zone.launched, {"kind": "far"})
        if not sudden and not barrel and (zone.hovers or math.hypot(dx, dy) > size + 3):
            return self.remember(zone.move, zone.launched, {"kind": "far"})
        pace = max(math.hypot(*zone.speed), 0.1)
        along = abs(zone.half[0] * zone.speed[0] + zone.half[1] * zone.speed[1]) / pace  # halbe Laenge und Breite im Flug
        across = abs(zone.half[0] * zone.speed[1] - zone.half[1] * zone.speed[0]) / pace
        event = {"kind": "shot", "r": round(radius + across, 2), "v": max(8, round(pace))}
        if along > 1:
            event["l"] = round(along, 1)
        if barrel:
            event["d"] = round(ahead, 1)
        if zone.hull and zone.tall < 0.8:
            event["h"] = round(zone.tall, 2)
        if m and m["force"]:
            far = math.hypot(x, y)  # so viele Sekunden zielt es voraus: Abstand zum Gegner durch lead
            event.update(a=round(m["force"]), c=zone.kind, lead=round(far / m["lead"]) if m["lead"] > 0.03 else 0, m=min(round(m["top"]), 200))
        if m and m["bend"]:
            event.update(b=round(m["bend"], 1), f=round(m["fade"], 1), c=zone.kind)
        return self.remember(zone.move, zone.launched, event)

    def crowd(self, zone, now):
        """Dauerfeuer, das erst neben uns erscheint und sofort trifft: bis wohin und wie lange man dem Gegner fernbleiben muss."""
        zone.crowded, move = True, zone.move
        raw = self.g.ue.read(self.parts[zone.attacker][0], 56) if zone.attacker in self.parts else None
        if not move or not move["me"] or zone.hovers or not raw:
            return
        x, y, _ = self.relative(self.g.ue, zone.attacker, self.last_me)
        reach, times = math.hypot(zone.pos[0] - x, zone.pos[1] - y), move.setdefault("crowd", [])
        if reach < struct.unpack("<7d", raw)[3] / 100 + 3:
            return  # kommt ganz normal aus dem Maul
        times.append(now - move["start"])
        if len(times) < 4 or times[-1] - times[0] < 0.3:
            return
        known = self.learned.setdefault(move["waza"], [])
        event = next((e for e in known if e["kind"] == "far"), None)
        if not event and len(known) < 12:
            event = {"t": round(times[0], 2), "kind": "far"}
            known.append(event)
            known.sort(key=lambda e: e["t"])
            self.renumber(move, event)
        if event and (reach + zone.radius > event.get("near", 0) + 0.1 or times[-1] - event["t"] > event.get("last", 0) + 0.1):
            event["near"] = round(max(reach + zone.radius, event.get("near", 0)), 1)
            event["last"] = round(max(times[-1] - event["t"], event.get("last", 0)), 1)
            self.unsaved += 1

    def spurt(self, zone, now):
        """Dauerfeuer, dessen Geschosse nach wenigen Metern erloeschen: ausserhalb davon passiert gar nichts."""
        move, pace = zone.move, math.hypot(*zone.motor["speed"])
        if not move or not move["me"] or pace < 25 or zone.gap() < 1.5 or zone.pos[2] < 0.3 - TALL or zone.attacker not in self.parts:
            return  # hat uns oder den Boden getroffen, das sagt nichts ueber seine Reichweite
        if "hail@" + move["waza"] in self.kinds:
            return
        x, y, _ = self.relative(self.g.ue, zone.attacker, self.last_me)
        ends = math.hypot(zone.pos[0] - x, zone.pos[1] - y) + zone.radius + pace * 0.02
        shots = move.setdefault("spurt", [])
        shots.append((zone.born - move["start"], ends))
        if len(shots) < 6 or shots[-1][0] - shots[0][0] < 0.4:
            return
        self.note(zone.kind, brief=(max, round(now - zone.born, 2)))
        known = self.learned.setdefault(move["waza"], [])
        event = next((e for e in known if e["kind"] == "far"), None)
        if not event:
            if len(known) >= 12:
                return
            event = {"t": round(shots[0][0], 2), "kind": "far"}
            known.append(event)
            known.sort(key=lambda e: e["t"])
            self.renumber(move, event)
        ends, last = max(s[1] for s in shots), shots[-1][0] - event["t"]
        if ends > event.get("near", 0) + 0.1 or last > event.get("last", 0) + 0.1 or not event.get("ends"):
            event.update(near=round(max(ends, event.get("near", 0)), 1), last=round(max(last, event.get("last", 0)), 1), ends=1)
            self.unsaved += 1

    def aligned(self, move):
        """Wurde aus der Liste der Ereignisse etwas geloescht? Dann stimmen die Nummern der erledigten nicht mehr."""
        known, old = self.learned.get(move["waza"], ()), move.get("list")
        if old is None:
            move["list"] = list(known)
        elif len(old) != len(known) or any(a is not b for a, b in zip(old, known)):
            self.renumber(move)

    def renumber(self, move, new=None):
        """Die Liste der Ereignisse hat sich mitten im Angriff geaendert: Was erledigt war, bleibt erledigt, das neue ist eben passiert,
        und alles andere kommt noch. move["list"]: die Liste, zu der die Nummern gehoeren."""
        known = self.learned.get(move["waza"], [])
        for m in [move, *(m for m in self.moves.values() if m is not move and m["waza"] == move["waza"])]:
            gone = [m["list"][i] for i in m["done"] if i < len(m.get("list", ()))] + ([new] if m is move and new else [])
            m["done"], m["list"] = {i for i, e in enumerate(known) if any(e is g for g in gone)}, list(known)

    def remember(self, move, when, event):
        """Merkt sich ein Ereignis des Angriffs. Beim naechsten Mal wird schon vorher reagiert."""
        if not move or not move["me"]:
            return None
        t = round(when - move["start"], 3 if "l" in event else 2)
        if not 0.05 < t < 11.5:
            return None
        known = self.learned.setdefault(move["waza"], [])
        if event["kind"] in ("far", "sky") and known:
            return None  # es reicht zu wissen, dass der Angriff nicht mehr neu ist
        if not known:
            self.fresh.add(move["waza"])
        if when - self.blinked < 12 and move["waza"] not in self.fresh:  # wer herumspringt, kann nicht messen, wohin gezielt wurde
            return next((e for e in known if e["kind"] == event["kind"] and abs(e["t"] - t) < 0.25
                         and abs(e.get("o", 0) - event.get("o", 0)) < 0.6), None)
        for e in known:
            if e["kind"] == event["kind"] and abs(e["t"] - t) < (0.12 if event["kind"] == "shot" and ("l" in event or "a" in event) else 0.25) \
                    and abs(e.get("o", 0) - event.get("o", 0)) < 0.6:
                changed = "l" in event and abs(e["t"] - t) > 0.004
                if event.get("lift") and (abs(t - e["t"]) > 0.02 or "lift" not in e):
                    e["t"], e["lift"], changed = round((e["t"] + t) / 2, 2), 1, True
                elif event["kind"] == "beam" and t < e["t"] - 0.02 and not e.get("sure"):  # lieber zu frueh damit rechnen als zu spaet
                    e["t"], changed = t, True
                if changed:  # bei sehr schnellen Geschossen zaehlt jede Hundertstel: Mittelwert bilden
                    e["t"] = round(e["t"] + 0.3 * (t - e["t"]), 3)
                for k in ("r", "v", "len", "l", "a", "s", "m", "k0"):
                    if event.get(k, 0) > e.get(k, 0) + 0.05:
                        e[k], changed = event[k], True
                if "fix" in event and (event["fix"] > e.get("fix", 0) + 0.05 if event["fit"] < 0.25 > e.get("fit", 9)
                                       else event["fit"] < e.get("fit", 9)):  # wer stehen blieb, hat nicht gesehen, dass der Ort laengst feststand
                    e["fix"], e["fit"], changed = event["fix"], event["fit"], True
                if "k" in event and abs(event["k"] - e.get("k", 0)) > 1:
                    e["k"], changed = event["k"] if "s" in event else round((event["k"] + e.get("k", event["k"])) / 2, 1), True
                self.unsaved += changed
                return e
        if len(known) >= 12:
            shots = [e for e in known if e["kind"] == "shot"]
            if event["kind"] not in ("spot", "self") or event.get("r", 0) < 4 or len(shots) < 6:
                return None
            known.remove(shots[-1])  # die grosse Explosion am Ende ist wichtiger als der letzte von vielen Schuessen
        event = {"t": t, **event}
        if event["kind"] == "self":
            known[:] = [e for e in known if e["kind"] != "spot" or abs(e["t"] - t) > 0.25]
        if event["kind"] == "shot":  # was bisher als Explosion am Boden galt, war nur der Einschlag dieses Geschosses
            known[:] = [e for e in known if e["kind"] != "spot" or not 2 / event["v"] < e["t"] - t < 1.5]
        known.append(event)
        known.sort(key=lambda e: e["t"])
        self.renumber(move, event)
        self.unsaved += 1
        return event

    def ended(self, zone, now):
        """Merkt sich, wie lange eine Zone scharf war."""
        event = zone.event
        if zone.over or not zone.ever:
            return
        zone.over, zone.finish, zone.size = True, now, zone.radius
        if len(zone.drawn) > 1 and zone.kind and not zone.body:
            self.wakes = [w for w in self.wakes if now - w[0] < 4] + [(now, straight(zone.drawn), zone.kind, zone.attacker)]
        if zone.kind and zone.track and not zone.body and not zone.root and (zone.launched or zone.radius > 4.5 and not zone.beam):  # oder eine erste Druckwelle
            self.embers = [e for e in self.embers if now - e[0] < 5][-40:] + [(now, zone.track[-1][1], zone.kind, zone.attacker)]
            self.strays = {s for s in self.strays if now - s[0] < 5} | ({(now, zone.attacker)} if self.foreign(zone) else set())
        if zone.kind and zone.snap and not zone.beam and not zone.body and now - zone.first > 0.1 and zone.radius > zone.snap[2] * 1.3 + 0.3:
            self.note(zone.kind, swell=(max, round((zone.radius - zone.snap[2]) / (now - zone.first), 1)), wide=(max, round(zone.radius, 2)))
        if zone.blow and now - zone.first > zone.blow[1] + 0.02:
            zone.blow[1] = round(now - zone.first, 2)
            self.unsaved += 1
        if zone.strike and now - zone.since > zone.strike[1] + 0.02:
            zone.strike[1] = round(now - zone.since, 2)
            self.unsaved += 1
        if zone.strike and zone.radius + math.hypot(*zone.half) > zone.strike[2] + 0.05:  # wurde unterwegs groesser
            zone.strike[2] = round(zone.radius + math.hypot(*zone.half), 2)
            self.unsaved += 1
        if len(zone.swings) > 5 and "chases" not in self.kinds.get(zone.kind, {}) and max(abs(s[1]) for s in zone.swings) > 0.15:
            info, end = self.kinds.setdefault(zone.kind, {}), zone.swings[-1][0]
            if len(info.get("swing", ())) < end * 10:
                info["swing"] = [round(math.degrees(v), 1) for v in np.interp(np.arange(0, end + 0.1, 0.1), *zip(*((s[0], abs(s[1])) for s in zone.swings)))]
                info["lever"] = round(self.lever(zone.swings), 1)
                self.unsaved += 1
        if zone.kind and zone.beam and not zone.body and now - zone.first > 0.3:  # die Brenndauer eines Strahls ist fast immer genau gleich
            low, high, count = self.kinds.setdefault(zone.kind, {}).get("glow", (99, 0, 0))
            self.kinds[zone.kind]["glow"] = [round(min(low, now - zone.first), 2), round(max(high, now - zone.first), 2), min(count + 1, 9)]
            self.unsaved += 1
        if zone.kind and not zone.bullet and not zone.beam and (math.hypot(*zone.speed) < 1 and now - zone.first < 3 or zone.pull):
            self.note(zone.kind, burn=(max, round(now - zone.first, 2)))
            if zone.parent:
                self.note(zone.parent, after=(max, round(now - zone.first, 2)))
            if zone.motor:  # Einschlag eines Geschosses
                self.note(zone.kind, r=(max, round(zone.radius, 2)))
        if event and event["kind"] in ("spot", "self", "haunt") and now - zone.first > event.get("last", 0) + 0.03:
            event["last"] = round(now - zone.first, 2)
            self.unsaved += 1

    def save(self):
        if self.unsaved:
            self.unsaved = 0
            save(LEARNED_FILE, self.learned)

    def learn_beam(self, ue, zone):
        zone.learned = True
        pos, half, radius, (x, y, _), here = zone.snap or ((0, 0, 0), (0, 0), 0, (0, 0, 0), (0, 0, 0))
        far, long = math.hypot(pos[0] - here[0] - x, pos[1] - here[1] - y), math.hypot(*half)
        if radius > 2.5 and (long < 1 or far < 1.5):  # kein Strahl, sondern eine Explosion um ihn herum oder sein ganzer Koerper
            clip = (zone.move or {}).get("clip")
            if zone.kind and (far > 1.5 or long > 1 or clip and clip["pace"] > 4):  # ein Stoss mit Horn oder Schnauze: das verraet sein Bewegungsablauf genauer
                self.note(zone.kind, ram=(max, 1))
                return
            self.remember(zone.move, zone.first, {"kind": "self", "r": round(max(radius, zone.radius), 2), "d": round(far, 1) if far > 1.5 else 0})
        elif zone.top > 1:
            event, when = self.beam_event(ue, zone), zone.first
            if zone.above and not zone.cross:
                return  # ging die ganze Zeit ueber uns hinweg
            if zone.move and zone.cross - zone.first > 0.15 and "chases" not in self.kinds.get(zone.kind, {}):  # kam erst von oben herunter
                when, known = zone.cross, self.learned.get(zone.move["waza"], [])
                known[:] = [e for e in known if e["kind"] != "beam" or abs(zone.move["start"] + e["t"] - zone.first) > 0.1]
            self.remember(zone.move, when, {**event, "s": round(zone.spray, 2)} if zone.spray else event)

    def beam_event(self, ue, zone):
        event = {"kind": "beam", "r": round(zone.snap[2], 2), "len": round(zone.top - self.muzzle(ue, zone.attacker), 1), "k": round(self.follow_of(zone), 1),
                 "n": round(zone.near, 1), "o": round(zone.shift, 1)}
        if zone.early > event["k"] + 1:
            event["k0"] = round(zone.early, 1)
        return event

    def learn(self, ue, zone, now, gone=False):
        """Ordnet eine Zone ein, sobald klar ist, ob sie fliegt oder liegt."""
        if zone.learned or zone.bullet or not zone.ever or not zone.move:
            return
        if zone.beam:
            return self.learn_beam(ue, zone)
        moving = zone.launched is not None
        if not moving and not gone and now - zone.first < 0.12:
            return  # erst sehen, ob sie sich bewegt
        long, first = math.hypot(*zone.half), math.hypot(*zone.snap[1]) if zone.snap else 99
        if zone.kind and not zone.body and long > 1.5 * first + 0.1 and self.sprouts(ue, zone, zone.attacker, self.last_me) \
                and (long > 4 or not gone and zone.on and now - zone.first < 0.2):
            zone.top = max(zone.top, 2 * long + zone.radius)
            if not gone and zone.on and now - zone.first < 0.35:
                return  # waechst noch
            zone.learned = True
            self.remember(zone.move, zone.first, self.beam_event(ue, zone))
            return
        zone.learned = True
        if "glide" in self.kinds.get(zone.kind, {}):
            return  # sieht man jedes Mal frueh genug kommen
        if not zone.body and (self.woke(zone) or zone.kind and self.dig(zone)):
            self.remember(zone.move, zone.first, {"kind": "sky"})
            return
        if "dug" in self.kinds.get(zone.kind, {}) and self.foreign(zone):
            return
        if zone.kind and not zone.marks:
            self.inherit(zone)
            self.bang(zone)
        info = self.kinds.get(zone.kind, {})
        if zone.parent or "swing" in info or max(info.get("late", 0), info.get("last", 0)) > info.get("arm", 9) + 0.5:
            if zone.cue and zone.radius > 1.2 and math.hypot(*zone.cue[2:4]) < 8 and zone.parent \
                    and not {"timed", "drop", "bang", "arm"} & self.kinds.get(zone.parent, {}).keys():
                self.erupt(zone, round(zone.radius, 2), info)  # das Geschoss davor verraet nicht, wann es explodiert
            self.remember(zone.move, zone.first, {"kind": "sky"})
            return
        pos, half, radius, (x, y, _), here = zone.snap
        radius = round(max(radius, zone.radius), 2)
        if zone.body:
            if not moving or math.hypot(*zone.speed) < 40:
                event = self.remember(zone.move, zone.launched or zone.first, {"kind": "melee", "r": min(radius, 4),
                                                                                      "v": max(8, round(math.hypot(*zone.speed)))})
                if event and zone.strike and zone.strike[0] >= 0.25:  # sonst kaeme die Warnung zu spaet
                    event["clip"] = 1
            return
        if moving:
            self.shoot(ue, zone, min(radius, 4))
            return
        shot = False
        for z in self.zones.values():  # genau hier schlug eben ein Geschoss ein: so gross ist die Explosion dieser Art
            if zone.kind and (z.bullet or z.motor) and z.launched and z.kind and z.kind != zone.kind and z.attacker == zone.attacker and radius < 4 \
                    and math.dist(z.pos, zone.pos) < 0.7 and math.hypot(*z.half) < 0.3:
                shot = True
                self.note(z.kind, blow=(max, round(radius, 1)))
                if "burn" in self.kinds.get(zone.kind, {}):
                    self.note(z.kind, smoke=(max, self.kinds[zone.kind]["burn"]))
        if zone.motor:
            return  # Einschlag eines Geschosses, den Ort verraet beim naechsten Mal wieder seine Flugbahn
        if zone.kind and not zone.marks and not shot and self.fanned(zone, pos, radius, half, (x + here[0], y + here[1])):
            return
        cx, cy, cz = (a - b for a, b in zip(pos, here))
        flat, long = math.hypot(x, y) or 1, math.hypot(*half)
        k = max(-1.0, min(1.0, -(cx * half[0] + cy * half[1]) / (long * long))) if long > 0.1 else 0
        spread = [(self.beside(hx - pos[0], hy - pos[1], half), t) for t, hx, hy in self.past if t <= zone.first]
        if math.hypot(cx + k * half[0], cy + k * half[1]) - radius > 1.5 or cz - zone.tall - TALL > 1:
            zone.learned = gone  # schwebt noch irgendwo und fliegt vielleicht gleich los, oder es faellt herunter
            best = min(spread, default=(9, 0))[0]
            if best < 0.25 and cz - zone.tall - TALL < 1:  # traf eine Stelle, von der wir laengst weg sind: dann stand der Ort so lange fest
                for e in self.learned.get(zone.move["waza"], ()):
                    if e["kind"] == "spot" and abs(zone.move["start"] + e["t"] - zone.first) < 0.15 and e.get("fit", 9) < 0.25:
                        fixed = round(zone.first - max(zone.move["start"], *(t for d, t in spread if d < best + 0.15)), 2)
                        if fixed > e["fix"] + 0.05:
                            e["fix"] = fixed
                            self.unsaved += 1
            return
        bullet = next((z for z in self.zones.values() if z.bullet and z.launched and z.attacker == zone.attacker
                       and math.dist(z.pos[:2], zone.pos[:2]) < 5), None)
        shots = [e for e in self.learned.get(zone.move["waza"], ()) if e["kind"] == "shot"
                 and e["t"] + 2 / e["v"] < zone.first - zone.move["start"]]  # so lange fliegt es mindestens
        crash = radius >= 3 and math.hypot(cx - x, cy - y) < 1 and not (bullet and math.dist(bullet.pos[:2], zone.pos[:2]) < 1.5)
        if not crash and (bullet or any(e["r"] <= radius for e in shots)):  # crash = der Gegner selbst schlaegt ein
            for e in shots:  # Einschlag eines Geschosses: so gross ist seine Explosion
                if zone.kind and radius > e.get("burst", 0):
                    e["burst"], e["after"] = radius, zone.kind
                    self.unsaved += 1
                if radius > e["r"]:
                    if radius < 4:
                        e["r"] = radius
                    elif radius > e.get("boom", 0):  # riesige Explosion am Ende: unterwegs trifft trotzdem nur das Geschoss
                        e["boom"] = min(radius, 12)
                    else:
                        continue
                    self.unsaved += 1
            return
        to_pal, to_me = math.hypot(cx - x, cy - y), math.hypot(cx, cy)
        ahead = -((cx - x) * x + (cy - y) * y) / flat  # so weit vor dem Gegner, in unsere Richtung
        aimed = min(spread, default=(9, 0))[0] < 0.5  # liegt dort, wo wir stehen oder gerade noch standen
        dives = crash and aimed and (zone.move.get("clip") or {}).get("pace", 0) > 8  # stuerzt sich dorthin, wo wir eben standen
        if any(e["kind"] == "self" and abs(zone.move["start"] + e["t"] - zone.first) < 0.25 and abs(e["d"] - to_pal) < 0.5
               for e in self.learned.get(zone.move["waza"], ())):
            aimed = False  # schon als Zone vor dem Gegner bekannt, diesmal lag sie nur zufaellig auf unserem Weg
        if zone.cue and self.burst(zone, ""):
            return
        if zone.cue and long < 1 and to_me > 0.8 and to_pal < 12 and not aimed:
            self.erupt(zone, radius, info)
            self.remember(zone.move, zone.first, {"kind": "sky"})
        elif long < 1 and to_me > 0.8 and not dives and (to_pal < 1.5 or not aimed and ahead > 0 and to_pal < 12):
            zone.event = self.remember(zone.move, zone.first, {"kind": "self", "r": radius, "d": round(to_pal if to_pal > 1.5 else 0, 1)})
        else:
            event = {"kind": "spot", "r": radius}
            if long > 1:  # ein Strahl oder eine Wand: wie liegt sie zur Linie zwischen Gegner und Figur?
                event["l"], event["a"] = round(long, 1), round((math.atan2(half[1], half[0]) - math.atan2(-y, -x) + math.pi / 2) % math.pi - math.pi / 2, 2)
            if spread and max(spread)[0] > 1.5:
                best = min(spread)[0]
                if best < 0.7:
                    fixed = zone.first - max(zone.move["start"], *(t for d, t in spread if d < best + 0.15))  # vorher wusste er nicht, wohin
                    event["fix"], event["fit"] = round(fixed, 2) if fixed > 0.05 else 0, round(best, 2)
            zone.event = self.remember(zone.move, zone.first, event)

    def erupt(self, zone, radius, info):
        """Explosion neben dem Gegner, immer an derselben Stelle seines Bewegungsablaufs."""
        name, at, front, side, top = zone.cue
        hits = self.kinds.setdefault(name, {}).setdefault("hits", [])
        zone.blow = next((h for h in hits if abs(h[0] - at) < 0.1 and math.dist(h[3:5], (front, side)) < 1.5), None)
        if not zone.blow and len(hits) < 30:
            zone.blow = [at, round(info.get("burn", 0.3), 2), radius, front, side, top]
            hits.append(zone.blow)
            self.unsaved += 1

    def fanned(self, zone, pos, radius, half, pal):
        """Sammelt Zonen, die ohne Vorwarnung nacheinander entstehen. Liegen sie beim zweiten Mal wieder genauso vor dem Gegner,
        ist es ein festes Muster mit bekannten Luecken. Liefert, ob die Zone zu einem solchen gehoert."""
        move = zone.move
        group = move.setdefault("fan", {}).setdefault(zone.kind, {})
        fresh = zone not in group  # wird fuer dieselbe Zone mehrmals gefragt
        group[zone] = zone.first, pos[0], pos[1], *pal, math.atan2(half[1], half[0])
        known = self.learned.setdefault(move["waza"], [])
        event = next((e for e in known if e["kind"] == "fan" and e["c"] == zone.kind), None)
        first = min(group.values())
        if event and "ok" in event:
            if not event.get("loose"):
                return True
            move["anchor"] = first[1:3]
            return zone.first > first[0] + 0.05  # die erste in der Mitte lernt er auch einzeln, daher weiss er, wann der Ort feststeht
        if not fresh or not 6 <= len(group) <= 60 or event and len(group) < len(event["spots"]):
            return False
        group = list(group.values())
        start, _, _, px, py, _ = min(group)
        ways = [math.atan2(b - py, a - px) for _, a, b, *_ in group]
        way = math.atan2(sum(map(math.sin, ways)), sum(map(math.cos, ways)))
        c, s = math.cos(way), math.sin(way)
        spots = sorted([round(t - start, 2), round((a - px) * c + (b - py) * s, 1), round((b - py) * c - (a - px) * s, 1),
                        round((turned - way + math.pi / 2) % math.pi - math.pi / 2, 2)] for t, a, b, _, _, turned in group)
        base = [[round(t - start, 2), round(a - first[1], 1), round(b - first[2], 1), round((turned + math.pi / 2) % math.pi - math.pi / 2, 2)]
                for t, a, b, _, _, turned in sorted(group) if t > start + 0.05]  # nach der Welt ausgerichtet statt nach dem Gegner
        if len(base) != len(group) - 1 or min((math.dist(first[1:3], h[1:]) for h in self.past), default=9) > 0.7:
            base = []  # nur wenn die allererste allein und bei uns einschlug
        if event and len(spots) == len(event["spots"]) and event.get("by") != move["start"]:
            turns, stays = self.alike(spots, event["spots"]), self.alike(base, event.get("base"))
            if turns != stays:  # passt beides, kam der Angriff zufaellig aus derselben Richtung, dann entscheidet das naechste Mal
                known[:] = [e for e in known if e is event or e["kind"] not in ("spot", "self", "shot")
                            or not (0.1 if stays else -0.1) < e["t"] - event["t"] < spots[-1][0] + 0.3]
                event["ok"] = 1
                self.renumber(move, event)
                if stays:
                    event["loose"], event["spots"] = 1, base
                event.pop("base", None)
                event.pop("by", None)
                self.unsaved += 1
                return True
        known[:] = [e for e in known if e is not event]
        known.append(fan := {"t": round(start - move["start"], 2), "kind": "fan", "c": zone.kind, "r": radius, "l": round(math.hypot(*half), 2), "spots": spots, "by": move["start"],
                      **({"base": base} if base else {})})
        known.sort(key=lambda e: e["t"])
        self.renumber(move, fan)
        self.unsaved += 1
        return False

    @staticmethod
    def alike(new, old):
        """Ist es dasselbe Muster aus (Sekunden, x, y, Winkel)?"""
        if not new or not old or len(new) != len(old):
            return False
        off = sorted(min((math.dist(p[1:3], q[1:3]) for q in old if abs(p[0] - q[0]) < 0.06), default=9) for p in new)
        return off[len(off) * 3 // 4] < 1.2 and sum(off) / len(off) < 0.8

    @staticmethod
    def beside(x, y, half):
        """Abstand eines Punktes von einer Strecke um den Nullpunkt."""
        size = half[0] ** 2 + half[1] ** 2
        k = max(-1.0, min(1.0, (x * half[0] + y * half[1]) / size)) if size > 0.01 else 0
        return math.hypot(x - k * half[0], y - k * half[1])

    # ---------- Ausweichen ----------
    def steer_clear(self, g, p, me, now, run, mode):
        """Den besten Weg suchen: nichts tun, laufen oder rollen."""
        if self.scale != "walk":  # eben losgeflogen: der vorhergesagte Schuss ist der, den man jetzt sieht, er zielt nicht noch einmal
            fired = {t.attacker for t in self.threats if isinstance(t, Flying) and t.zone and now - t.zone.born < 0.06 and math.hypot(*t.speed) > 15}
            self.threats = [t for t in self.threats if not (isinstance(t, Shot) and t.left < 0.06 and t.attacker in fired)]
        for t in self.threats if self.vanilla else ():
            move = self.moves.get(t.attacker) or getattr(t.zone, "move", None)
            t.pierce = bool(move) and "pierce@" + move["waza"] in self.kinds
        if self.threats or self.avoid or self.close:
            idle = run if now - self.user < 0.3 else (0, 0)  # der Spieler laeuft selbst weiter
            if self.close:  # durch den Gegner hindurch geht es nicht
                self.rough = np.vstack((self.rough, [(x, y, size, 0) for x, y, _, size in self.close[:1]]))
            elif self.scale == "walk" and (walls := self.walls(g, me, now)):
                self.rough = np.vstack((self.rough, walls))
            centers = sorted({(b.x, b.y) for b in self.beams[:6]})[:3]
            course = Course.walk(run, idle, centers, JOG * self.stride).land(self.rough)
            hail = any(isinstance(t, Stream) and t.left < 0.6 for t in self.threats)  # da hilft Laufen viel mehr als Springen
            if self.scale == "blink" and not hail:
                here = Course(course.pos[:1], course.vel[:1])
                due = rate(here, self.threats, SPARE)[1][0]
                if due < 9 or self.avoid:
                    self.busy = now
                far = any(reach - math.hypot(x, y) > REACH - 1.5 for x, y, reach in self.avoid)  # zu gross fuer einen Sprung
                if due > 8 and not far:
                    self.slip(g, p, me, now, self.foresee(here, None)[0][0] + self.taste(np.zeros((1, 2)))[0])
                if due > 8 and not far or due < 9 and self.flash(g, p, me, now, course.pos[0], due, idle):
                    self.stay(g, p, now, run, mode)
                    return
            rings = [t for t in self.threats if isinstance(t, Ring)]
            others = [t for t in self.threats if t not in rings]
            course, cost, first, wave, best = self.gaits(g, run, idle, centers, course, rings, others, now)
            if self.vanilla and not rings and self.scheme(g, p, me, course, cost, first, best, others, now, run, mode):
                return
            if 0.03 + planner.LAG < first[best] < 9 and self.scale != "blink" \
                    and not any(isinstance(t, Flying) and t.first[best] < 9 and t.chases() for t in others):
                price, k = self.charge(g, run, others, first, now)  # weglaufen reicht nicht, also schon jetzt Anlauf fuer die Rolle nehmen
                if price < cost[best] - 2:
                    best = k
            if first.min() < 9 or self.avoid:
                self.busy = now
            if (self.scale == "both" or hail and self.scale != "walk") and (due := min(first[best], wave[best])) < 4 * STEP + planner.LAG \
                    and self.flash(g, p, me, now, course.pos[best], due, idle):
                if now - self.blinked > 0.05 and best:  # noch nicht so weit: bis dahin weiterlaufen
                    self.walk(g, p, course.ways[best], me, now, run, mode)
                return
            if rings and self.leap(g, p, wave[best], now):
                return
            lead = LEAD + planner.LAG
            if lead < first[best] < max(SPRING, lead + 0.2) and self.spring(g, p, cost[best], now):
                return
            if self.vanilla and (k := self.bolt(best, cost[best])) is not None:
                self.tumble(g, p, k, [t for t in self.threats if t.first[best] < 0.35], now)
                return
            if self.vanilla and (k := self.relay(course, best)) is not None:
                self.tumble(g, p, k, [t for t in self.threats if t.first[best] < 0.35], now)
                return
            plan = self.salvo(course, best, cost[best])
            if plan is not None:
                if plan >= 0:
                    self.tumble(g, p, plan, [t for t in self.threats if t.first[best] < 0.4], now)
                    return
            elif self.vanilla and first[best] < 9 and all(getattr(t, "unseen", False) for t in others if t.first[best] <= lead + STEP) \
                    and any(t.first[best] <= lead + STEP for t in others):
                pass  # der Schuss ist noch gar nicht gefallen, und das kann auch spaeter sein. Sieht man ihn, reicht die Zeit noch zum Rollen
            else:
                due = self.volley(best)  # bei Salven zaehlt jede Hundertstel
                if (first[best] <= lead if due is None else due < 0.006 + planner.DELAY) and self.roll(g, p, cost[best], first[best], best, now):
                    return
                if due is None and first[best] > lead and cost[best] > ROLL_PRICE:
                    way = Course(course.pos[best:best + 1], course.vel[best:best + 1])
                    # weit draussen auch mitten durch den Strahl zurueck nach Hause, statt immer weiter vor ihm wegzulaufen
                    if (math.hypot(*self.offset) > FAR or self.judge(way, others, THIN)[1][0] <= lead) and self.roll(g, p, cost[best], 9.0, best, now):
                        return
                    if math.hypot(*self.offset) > FAR:  # dicht hinter ihm: erst etwas Vorsprung holen, dann umdrehen und hindurch
                        turned = Course.charge(run, np.full(16, 0.2), True, self.pace, self.vanilla).land(self.rough)
                        price = self.judge(turned, others)[0] + self.taste(turned.pos[:, -1]) + turned.trouble + ROLL_PRICE
                        k = int(price.argmin())
                        if price[k] < cost[best] - 4:
                            self.walk(g, p, -ROLLS[k][0], me, now, run, mode)
                            return
            if first[0] < 0.2 and first[best] > first[0] + 0.1:
                self.count(now)  # ohne den Laufschritt haette es gerade getroffen
            if best:
                self.walk(g, p, course.ways[best], me, now, run, mode)
                return
            if now - self.walking < 0.1 and first[0] < 9:
                return  # kurz weiter, die Richtung eines frischen Geschosses steht erst im naechsten Bild fest
        self.stay(g, p, now, run, mode)

    def weigh(self, course, rings, others, now):
        """Laufwege bewerten: (Kosten, erster Treffer, wann ein Ring ankommt, der beste)"""
        _, wave = rate(course, rings)  # gegen Ringe hilft kein Laufweg, sie sollen keinen beeinflussen
        cost, first = rate(course, others)
        danger = cost[0] > 0.3
        cost += self.taste(course.pos[:, -1])
        cost[1:] += course.trouble[1:] + 0.5 + self.blocked(course.ways[1:])
        if (danger or self.avoid) and now - self.walking < 0.15:  # nicht hin und her, aber auch nicht laenger als noetig
            cost[1:] -= course.ways[1:] @ self.way > 0.9
        return cost, first, wave, int(cost.argmin())

    def gaits(self, g, run, idle, centers, course, rings, others, now):
        """Normal laufen laedt die Ausdauer dreimal so schnell auf, wie Sprinten sie verbraucht. Also nur sprinten, wenn es einen
        Unterschied macht, und dabei moeglichst genug fuer die naechste Rolle uebrig lassen."""
        self.pace = JOG * self.stride
        if now - self.walking > 0.3:
            self.rushing = False
        jog = self.weigh(course, rings, others, now)
        cost, first, _, best = jog
        hit, left = first[best] < 9, g.ue.i64(self.stamina) / 1000
        if not hit and cost[best] < EASY or g.ue.u8(self.spent_out) or left < (TIRED if hit else self.toll + TIRED + 2):
            return course, *jog
        kept = [(t, t.first, t.path, t.hunting) if isinstance(t, Flying) else (t, t.first) for t in rings + others]
        fast = Course.walk(run, idle, centers, FAST * self.stride).land(self.rough)
        sprint = self.weigh(fast, rings, others, now)
        # einem Strahl, der hinterherschwenkt, entkommt man nur mit gleichmaessigem Tempo, da zaehlt jeder Meter Vorsprung
        chased = hit and any(isinstance(t, (Beam, Follower)) and when[best] < 9 for t, when, *_ in kept)
        due, need = sprint[1][sprint[3]], self.toll + TIRED / 2 + 1
        broke = due < 9 and left - 7 * due < need < left + 20 * min(due, first[best])  # hilft auch Sprinten nicht, brauchen wir die Ausdauer zum Rollen
        if not broke and sprint[0][sprint[3]] < cost[best] + (0.3 if chased or self.rushing else -0.3):
            self.rushing = True
            self.pace = FAST * self.stride
            return fast, *sprint
        self.rushing = False
        for t, when, *trail in kept:
            t.first = when
            if trail:
                t.path, t.hunting = trail
        return course, *jog

    def scheme(self, g, p, me, course, cost, first, best, others, now, run, mode):
        """Vanilla: Reicht Laufen nicht, einen Plan suchen: ein Stueck laufen, dann rollen, notfalls mitten durch den Strahl zurueck.
        Dabei gelten Abklingzeit und Ausdauer, wer zu frueh umdreht, laeuft sonst in den Strahl, bevor er wieder rollen darf.
        True = der Plan steuert dieses Bild."""
        left = g.ue.i64(self.stamina) / 1000
        if first[best] <= 0.03 + planner.LAG or cost[best] < ROLL_PRICE or left < self.toll + TIRED / 2 or g.ue.u8(self.spent_out) \
                or not any(isinstance(t, (Beam, Follower)) for t in others) \
                or any(t.first[best] < 9 and not isinstance(t, (Beam, Follower)) for t in others):  # Explosionen: das regelt roll genauer
            return False
        ready = max(0.0, COOLDOWN + 0.01 - (now - self.last_roll))
        picks = np.argsort(cost)[:6]
        due = np.minimum(first[picks], planner.HORIZON)[:, None] - LEAD - planner.LAG
        waits = np.maximum(np.concatenate((ready + np.tile((0.0, 0.12, 0.28, 0.44), (len(picks), 1)), due, due - 0.08), 1), ready)
        waits = np.where(waits < 0.01, 0.0, np.ceil((waits + 0.025) / STEP) * STEP - 0.025)  # so beginnt der Schutz genau an einem Zeitschritt
        plans = Course.plan(course, np.repeat(picks, waits.shape[1]), waits.ravel(), self.pace).land(self.rough)
        after = left - self.toll
        price = self.judge(plans, others)[0] + self.taste(plans.pos[:, -1]) + plans.trouble + self.blocked(np.tile(planner.WAYS[1:], (len(plans.pos) // 16, 1))) \
            + ROLL_PRICE * (1 + max(0.0, 60 - after) / 60) + 1.5 * (1 - plans.wait) - (plans.ways @ self.way > 0.9) * (now - self.walking < 0.15)
        k = int(price.argmin())
        if price[k] > cost[best] - 2:
            return False
        if plans.wait[k] <= 0:
            if not self.loose:
                return False
            self.tumble(g, p, k % 16 * 3, [t for t in others if t.first[best] < 0.4], now)
            return True
        if not plans.which[k]:
            return False
        self.walk(g, p, plans.ways[k], me, now, run, mode)
        return True

    def rollable(self, g, since):
        """Darf er jetzt rollen? Dieselben Regeln wie im Spiel, und danach muss noch etwas Ausdauer uebrig sein."""
        ue = g.ue
        if self.before and 0.06 < since < 0.3:
            cost, self.before = (self.before - ue.i64(self.stamina)) / 1000, None
            if 5 < cost < 90:
                self.toll = cost
        if not self.vanilla:
            return True
        return since > 0.1 and (ue.f32(self.cooler) if self.cooler else since) >= COOLDOWN and not ue.u8(self.spent_out) \
            and ue.i64(self.stamina) > (self.toll + TIRED / 2) * 1000

    def hopping(self, g, now):
        """Kann er jetzt springen? Im Spiel nur vom Boden aus, nicht waehrend einer Rolle, und auch das kostet Ausdauer."""
        ue = g.ue
        return tuple(ue.read(self.mode, 2)) in (WALKING, SPRINTING) and now - self.last_jump > 0.3 \
            and ue.i64(self.stamina) > (JUMP_COST + TIRED) * 1000 and not ue.u8(self.spent_out)

    @staticmethod
    def find_cooler(g, p):
        """Zaehlt im Spiel die Sekunden seit der letzten Rolle. Wo er liegt, verraet die Funktion, die ihn auf 0 setzt."""
        ue, at = g.ue, g.ue.ptr(g.inv.function(p.pc, "StartStepCoolDownCoolTimer")[0] + g.ue.layout.func_code)
        code = ue.read(at, 64) or b""
        i = code.find(b"\xe9")
        body = ue.read(at + i + 5 + struct.unpack_from("<i", code, i + 1)[0], 10) if 0 <= i < 59 else None
        return p.pc + struct.unpack_from("<i", body, 2)[0] if body and body[:2] == b"\xc7\x81" and body[6:] == bytes(4) else 0

    def charge(self, g, run, others, first, now):
        """Der beste Anlauf mit einer Rolle am Ende: (Kosten, Laufweg)"""
        wait = first[1:17] - LEAD - planner.LAG
        if self.vanilla:
            wait = np.maximum(wait, COOLDOWN + 0.01 - (now - self.last_roll))
            if g.ue.u8(self.spent_out) or g.ue.i64(self.stamina) < (self.toll + TIRED / 2) * 1000:
                return 99.0, 0
        course = Course.charge(run, wait, speed=self.pace, full=self.vanilla).land(self.rough)
        cost = self.judge(course, others)[0] + self.taste(course.pos[:, -1]) + course.trouble + ROLL_PRICE \
            + self.blocked(ROLLS[:, 0]) - 2.0 * (ROLLS[:, 0] @ self.way > 0.9) * (self.clock() - self.walking < 0.15)
        k = int(cost.argmin())
        return cost[k], 1 + k * 16 // len(ROLLS)

    def stay(self, g, p, now, run, mode):
        """Stehen bleiben, und wenn alles vorbei ist, zurueck zum Ausgangspunkt."""
        if now - self.walking < 0.3:
            g.inv.hold(p.pawn, self.steer, (0, 0, 0), 0)
            if mode == SPRINTING and self.fast:
                self.gait(g, p, WALKING, now)
        if mode != ROLLING:
            self.go_home(g, p, now, run)
        if self.fast and now - self.walking > 0.4:
            self.hurry(g, p, False)

    # ---------- Teleport ----------
    def flash(self, g, p, me, now, base, due, drift):
        """Im letzten Moment an eine freie Stelle teleportieren. base: unser Weg bis dahin, due: Sekunden bis zum Treffer auf diesem Weg,
        drift: Tempo, mit dem der Spieler selbst laeuft. False = kein Teleport hilft hier (etwa weil der Gegner noch nachzielt), sonst
        ist er entweder schon gesprungen, oder es reicht, das erst spaeter zu tun."""
        if now - self.blinked < AGAIN or due > HORIZON:
            return True
        hit = int(due / STEP + 0.5)
        limit = BLINK + round(planner.LAG / STEP)
        if hit > limit + 3 and now < self.sure:
            return True  # noch Zeit, und eben erst nachgerechnet
        spots, floor, extra = self.landings(g, me)
        if not len(spots):
            return False
        for t in self.threats:  # explodiert ein Geschoss noch dort, wo wir eben standen, muss die neue Stelle weit genug weg sein
            if isinstance(t, Flying) and t.first is not None and t.first[0] <= due + STEP and math.hypot(*t.speed) > 5:
                extra = extra + 12 * (np.hypot(*spots.T) < t.radius + BODY + 0.5)
        order = extra.argsort()
        order = order[extra[order] < 100]
        home, here = np.hypot(*(spots + self.offset).T), math.hypot(*self.offset)
        out = ((home > LEASH) & (home > here - 1))[order]
        order, outside = order[~out], order[out][:60]  # nach draussen erst, wenn drinnen wirklich nichts mehr geht
        busy = sum(isinstance(t, Flying) and t.left <= HORIZON and bool(t.force or t.bend) for t in self.threats) > 4
        few, many = (40, 50) if busy else (60, 100)  # viele Verfolger zugleich sind teuer zu rechnen, und zu spaet ist schlimmer als ungenau
        near, rest = order[:few], order[few:]
        groups = near, rest[::1 + len(rest) // many]  # erst die naechsten Stellen, die weiter weg nur, wenn das nicht reicht

        later = [t for t in self.threats if getattr(t, "perch", False)]  # zielt erst beim Abschuss, dem weicht dann der naechste Sprung aus
        sure = [t for t in self.threats if t not in later]
        opening = [t for t in sure if isinstance(t, Beam) and t.turns is not None and t.left <= 0]  # Strahlen, die auseinanderschwenken

        def best(start, spare=SPARE, groups=groups, gain=0.32, enough=4):
            found, least = (0, False, False), 1e9
            for some in groups:
                if len(some):
                    course = Course.blink(base, spots[some], start, drift)
                    cost, first = self.foresee(course, spare, sure)
                    fine = first >= due + gain  # was danach noch kommt, ist den naechsten Sprung wert
                    if opening and start == 0:  # er kommt schon im naechsten Bild an, dann duerfen sie dort nicht mehr sein
                        fine = fine & (self.judge(Course.blink(base, spots[some], -1, drift), opening, 0.0)[1] > 0)
                    if later:
                        soon = self.judge(course, later, spare)[1]
                        fine, first = fine & (soon >= due + 0.1), np.minimum(first, soon)
                    total = cost + extra[some] + 60 * ~fine
                    k = int(total.argmin())
                    if fine[k] and total[k] < least:
                        found, least = (int(some[k]), True, first[k] > 8), total[k]
                        if cost[k] < enough:
                            break
            return found

        if hit <= limit + 1:
            for start in (0, -1)[hit < 1:1 + (hit < 2)]:  # im naechsten Bild; ist es schon da, zaehlt nur noch, dass wir ueberhaupt wegkommen
                fine = False
                if self.wary and now - self.blinked < 0.6:  # der letzte Sprung hat nicht gereicht, es lenkt nach: weiter weg davon
                    close = order[np.hypot(*(spots[order] + self.offset).T) < 2 * HOME]  # aber nicht immer weiter fort vom Ausgangspunkt
                    k, fine, quiet = best(start, SPARE + 0.5 * min(self.wary, 3), (close[:few],))
                if not fine:
                    k, fine, quiet = best(start)
                if fine:
                    break
            if fine and (hit <= limit or quiet):
                self.vanish(g, p, me, spots[k], floor[k], now)
            if fine:
                return True
        fine = any(best(start, groups=groups if hit > limit + 1 else (near,), enough=1e9)[1] for start in {hit - 1, hit - limit} if start >= 0)
        self.sure = now + (0.12 if hit > limit + 7 else 0.045) if fine else 0
        if not fine:  # nirgends ist lange Ruhe, etwa weil er erst beim Abschuss zielt: wenigstens so viel Zeit gewinnen, dass der naechste Sprung hilft
            k, fine, _ = best(0, gain=0.2)
            if not fine and len(outside):
                k, fine, _ = best(0, groups=(outside,))
            if not fine and hit <= limit + 1:  # von dort gleich noch einmal, vielleicht ist bis dahin etwas frei
                k, fine, _ = best(0, gain=0.1)
            if fine and hit <= limit:
                self.vanish(g, p, me, spots[k], floor[k], now)
        return fine

    def foresee(self, course, spare=SPARE, threats=None):
        """Wie judge, aber auch die Flugbahnen der Verfolger bleiben die, die zu den Laufwegen gehoeren."""
        threats = self.threats if threats is None else threats
        paths = [(t.path, t.hunting) if isinstance(t, Flying) else None for t in threats]
        result = self.judge(course, threats, spare)
        for t, kept in zip(threats, paths):
            if kept:
                t.path, t.hunting = kept
        return result

    def landings(self, g, me):
        """Wohin er springen koennte: (Stellen relativ zu uns, Bodenhoehen, was unabhaengig vom Angriff gegen sie spricht)."""
        land = self.terrain
        spots, floor = land.places([v / 100 for v in me], REACH) if land else ((), ())
        if not len(spots):
            return spots, floor, spots
        home = np.hypot(*(spots + self.offset).T)  # wer springt, kann genauso gut in der Naehe des Ausgangspunkts bleiben
        extra = 0.25 * np.hypot(*spots.T) + 0.08 * home + 0.5 * np.maximum(home - 6, 0) + self.taste(spots)
        out = (home > LEASH) & (home > math.hypot(*self.offset) - 1)  # mehrere Spruenge nacheinander fuehrten sonst immer weiter fort
        extra += np.where(out, 25 + 15 * (home - LEASH), 0)
        for x, y, wide, busy in self.bodies(g, me):  # nicht in einen Koerper hinein, und lieber nicht direkt daneben oder vors Maul
            far = np.hypot(spots[:, 0] - x, spots[:, 1] - y) - wide
            extra += np.where(far < 0.8, 200, 0) + (0.8 * np.clip(5 - far, 0, 5) if busy else np.clip(1.5 - far / 2, 0, 1.5))
        lurks = np.zeros(len(spots))  # was noch schlafend herumsteht, feuert vielleicht gleich los: daneben bliebe keine Zeit mehr
        for z in self.zones.values():
            if not (z.on or z.ever or z.body or z.beam or z.bullet and z.perched is None) and z.radius < 2.5 and math.hypot(*z.speed) < 1:
                lurks += np.clip(5 - np.hypot(spots[:, 0] - z.pos[0], spots[:, 1] - z.pos[1]), 0, 5)
        extra += 0.6 * np.minimum(lurks, 10)
        return spots, floor, extra

    def slip(self, g, p, me, now, worry):
        """Noch trifft nichts, aber hier entsteht gleich etwas, etwa ein Tornado mitten auf uns: vorher aus dem Bereich springen.
        worry: wie schlecht es ist, hier zu bleiben."""
        if worry < 3 or now - self.blinked < 0.5:
            return
        spots, floor, extra = self.landings(g, me)
        if len(spots):
            cost, first = self.foresee(Course.blink(np.zeros((len(TIMES), 2)), spots), None)
            cost = cost + extra + 60 * (first < 9)
            k = int(cost.argmin())
            if cost[k] < worry - 2.5 and first[k] > 8:
                self.vanish(g, p, me, spots[k], floor[k], now)

    def vanish(self, g, p, me, spot, floor, now):
        """Steht im naechsten Bild dort. Im Laufmodus stellt das Spiel die Figur dabei gleich auf den Boden."""
        if self.start is None and math.hypot(*self.offset) < 0.3 and me[2] / 100 - self.floor < TALL + 0.3:
            self.start = me[0] / 100, me[1] / 100, me[2] / 100 + FEET - TALL
        self.count(now)
        for t in self.threats:
            if t.zone and t.first is not None and t.first[0] < 0.2:
                # klebt es an uns, bringt auch der zwanzigste Sprung nichts. Ein Strahl, der nur immer wieder vorbeischwenkt, klebt nicht
                z = t.zone
                z.clung, z.leapt = z.clung + 1 if now - z.leapt < 0.2 else 0, now
                if z.clung == 20:
                    z.fled = 2
        g.inv.hold(p.pawn, self.steer, (0, 0, 0), 0)
        g.inv.call(p.pawn, "K2_SetActorLocation", NewLocation=struct.pack("<3d", me[0] + spot[0] * 100, me[1] + spot[1] * 100,
                                                                          (floor + FEET) * 100), bSweep=0, bTeleport=1)
        self.wary = self.wary + 1 if now - self.blinked < 0.6 else 1
        self.blinked, self.blinks = now, self.blinks + 1

    def return_home(self, g, p, now):
        """Nach dem Kampf mit einem Sprung zurueck, genau dorthin, wo wir standen."""
        me = [v / 100 for v in self.last_me]
        spot = np.array([[self.start[0] - me[0], self.start[1] - me[1]]])
        far = float(np.hypot(*spot[0]))
        if far > 20 or any(math.hypot(x - spot[0][0], y - spot[0][1]) < size + 0.8 for x, y, size, _ in self.bodies(g, self.last_me)) \
                or self.foresee(Course.blink(np.zeros((len(TIMES), 2)), spot))[1][0] < 9:
            return False
        if far > 0.3:
            back = self.start
            self.vanish(g, p, self.last_me, spot[0], back[2] - FEET, now)
        return True

    def nearer(self, g, p, now):
        """Weit abgedraengt, der Gegner greift noch an, aber gerade droht nichts: ein Sprung naeher an den Ausgangspunkt."""
        self.nearing, me, far = now + 0.15, self.last_me, math.hypot(*self.offset)
        spots, floor, extra = self.landings(g, me)
        if not len(spots):
            return
        home = np.hypot(*(spots + self.offset).T)
        some = np.flatnonzero((home < far - 3) & (extra < 100))
        some = some[home[some].argsort()][:80]
        if len(some):
            cost, first = self.foresee(Course.blink(np.zeros((len(TIMES), 2)), spots[some]), SPARE + 0.3)
            total = cost + 0.5 * home[some] + self.taste(spots[some]) + 60 * (first < 9)
            k = int(total.argmin())
            if first[k] > 8 and cost[k] < 1:
                self.vanish(g, p, me, spots[some[k]], floor[some[k]], now)

    def walls(self, g, me, now):
        """Koerper stehender Pals sind Hindernisse wie Felsen. Wer gerade rennt oder springt, ist gleich woanders."""
        out = []
        for c in self.near:
            raw = g.ue.read(self.parts[c][0], 32) if c in self.parts else None
            if not raw:
                continue
            x, y, _, wide = (v / 100 for v in struct.unpack("<4d", raw))
            when, ax, ay, pace = self.stood.get(c, (0, x, y, 0.0))
            if now - when > 0.06:
                pace = math.hypot(x - ax, y - ay) / (now - when) if now - when < 0.5 else 0.0
                self.stood[c] = now, x, y, pace
            x, y = x - me[0] / 100, y - me[1] / 100
            if pace < 2.5 and math.hypot(x, y) < 9 + wide:
                out.append((x, y, wide + BODY, 0))
        return out

    def bodies(self, g, me):
        """Wo Pals stehen, wie breit sie sind und ob sie gerade angreifen: [(x, y, Radius, ja)]."""
        out = []
        for c in self.near:
            raw = g.ue.read(self.parts[c][0], 56)
            if raw:
                x, y, _, wide = struct.unpack("<4d", raw[:32])
                out.append(((x - me[0]) / 100, (y - me[1]) / 100, wide / 100, c in self.moves and self.seen - self.moves[c]["start"] < 9))
        return out

    # ---------- Rollen ----------
    def salvo(self, course, best, walking):
        """Verfolger, denen man zu Fuss nicht entkommt: im letzten Moment rollen, und zwar so, dass moeglichst alle waehrend
        der Schutzzeit ankommen. None = darum geht es nicht, -1 = noch warten, sonst die Nummer der Rolle."""
        hunters = [t for t in self.threats if isinstance(t, Flying) and t.chases() and t.weight == 1 and not t.tired]
        near = [t for t in hunters if t.first[best] < 9 and (t.force or t.bend)]
        if not near or not self.loose or min(t.first[best] for t in self.threats) < min(t.first[best] for t in near) - STEP:
            return None
        when = min((t.contact(course, best)[0] for t in near), default=9) - SHIELD - 0.015 - planner.LAG  # spaeter waere es zu spaet
        if when > 0.1:
            return -1
        rolls = Course.roll(speed=self.pace, full=self.vanilla).land(self.rough)
        cost, _ = self.judge(rolls, [t for t in self.threats if t not in hunters])
        self.judge(rolls, hunters, trails=True)
        cost += self.taste(rolls.pos[:, -1]) + rolls.trouble
        parts = [t.unshielded(rolls) for t in hunters]
        risk = sum(p[0] for p in parts)
        early, late = np.minimum.reduce([p[1] for p in parts]), np.minimum.reduce([p[2] for p in parts])  # Spielraum vorn und hinten
        cost += 6 * np.clip(1 - np.minimum(early, late) / 0.06, 0, 1)
        k = int((cost + risk).argmin())
        if (risk[k] or late[k] < early[k]) and when > 0.012 + planner.DELAY:
            return -1  # gleich passt es besser
        return k if cost[k] + risk[k] + ROLL_PRICE < walking else None

    def bolt(self, best, price):
        """Manche Angriffe treffen auch mitten in einer Rolle, ihr Schutz hilft da nichts. Also frueh losrollen, sobald man damit aus der
        Zone herauskommt und zu Fuss nicht. Nummer der Rolle oder None."""
        if not self.loose or not any(t.pierce and t.weight == 1 and not t.tired and t.first is not None and t.first[best] < 9 for t in self.threats):
            return None
        rolls = Course.roll(speed=self.pace, full=self.vanilla).land(self.rough)
        cost, _ = self.judge(rolls)
        cost = cost + self.taste(rolls.pos[:, -1]) + rolls.trouble
        k = int(cost.argmin())
        return k if cost[k] < price - 5 else None

    def relay(self, course, best):
        """Zwei Treffer kurz nacheinander: Die zweite Rolle geht erst COOLDOWN nach der ersten. Also muss die erste so frueh beginnen, dass
        die zweite noch rechtzeitig kommt, und so spaet, dass ihr Schutz den ersten Treffer ganz abdeckt. Nummer der Rolle oder None."""
        if not self.loose or first_of(self.threats, best) > 0.4:
            return None
        spans, chaser = [], False
        for t in self.threats:
            if t.first is None or t.weight < 1 or t.tired or getattr(t, "unseen", False):
                continue
            if t.first[best] > 8:
                chaser = chaser or isinstance(t, Flying) and t.force > 0 and not t.bomb  # lenkt nach und kommt gleich auch noch
                continue
            if isinstance(t, (Beam, Stream, Follower, Ring, Crawler)) or getattr(t, "tight", False):
                return None  # brennt laenger, da hilft kein Takt
            if isinstance(t, Flying) and not t.bomb:
                spans.append(t.contact(course, best))
            elif (near := t.clear(course)) is not None and (hit := near[best] - t.hard < 0).any():
                a = int(hit.argmax())
                spans.append((a * STEP, (a + int((~hit[a:]).argmax()) if not hit[a:].all() else len(hit)) * STEP))
        spans = sorted(s for s in spans if s[0] < 9)
        if not spans:
            return None
        start, end = spans[0][0], max(b for a, b in spans if a < spans[0][0] + 0.25)
        after = min((a for a, _ in spans if a >= start + 0.25), default=start + 0.6 if chaser else 9)
        if end - start > SAFE - 0.06 or after - SHIELD - COOLDOWN - 0.05 > start - LEAD:
            return None  # brennt zu lange, oder es reicht auch so
        if end - SAFE + 0.02 - planner.LAG > planner.FRAME / 2:
            return None  # noch zu frueh, der Schutz muss bis zum Ende des ersten Treffers reichen
        rolls = Course.roll(speed=self.pace, full=self.vanilla).land(self.rough)
        cost, later = self.judge(rolls)
        return int((cost + self.taste(rolls.pos[:, -1]) + rolls.trouble + 50 * (later < COOLDOWN + 0.02)).argmin())

    def volley(self, best):
        """Gegen sehr schnelle Geschosse hilft nur Rollen. Kommen mehrere Salven, muessen die Rollen so liegen, dass moeglichst
        wenige davon alle abdecken. Liefert die Sekunden bis zur naechsten Rolle, None = hier geht es nicht darum."""
        spans = []
        for t in self.threats:
            if t.first[best] > 8:
                continue
            if isinstance(t, Shot) and t.speed > 100:
                far, pace, long, left = math.hypot(t.x, t.y), t.speed, t.long, t.left
            elif isinstance(t, Flying) and math.hypot(*t.speed) > 100:
                pace, long, left = math.hypot(*t.speed), math.hypot(*t.half), 0
                far = -(t.pos[0] * t.speed[0] + t.pos[1] * t.speed[1]) / pace
            elif t.first[best] < LEAD + planner.LAG:
                return None  # etwas anderes ist dringender
            else:
                continue
            spans.append((left + max(0.0, (far - long) / pace), left + (far + long) / pace))
        spans.sort()
        spans, plans = spans[:6], []
        for cuts in range(1 << max(0, len(spans) - 1)):  # alle Arten, sie auf aufeinanderfolgende Rollen zu verteilen
            groups = [[spans[0]]] if spans else []
            for i, span in enumerate(spans[1:]):
                if cuts >> i & 1:
                    groups.append([])
                groups[-1].append(span)
            start, spare = 9.0, 9.0
            for group in reversed(groups):
                lo = max(e for _, e in group) - SAFE - planner.LAG
                hi = min(group[0][0] - SHIELD - planner.LAG, start - (COOLDOWN + 0.02 if self.vanilla else SAFE + 0.01))  # die naechste Rolle geht erst nach dieser
                spare, start = min(spare, hi - lo), max((lo + hi) / 2, hi - 0.05)
            plans.append((spare < 0, len(groups), -spare, start))
        plan = min(plans)
        return None if not spans or plan[0] else plan[3]

    def taste(self, ends):
        """Was ausser Treffern und Gelaende noch zaehlt: nah am Ausgangspunkt bleiben und fremde Alphas in Ruhe lassen."""
        far = np.maximum(0, np.hypot(*(ends + self.offset).T) - HOME)
        cost = np.where(far < 5, 0.06 * far * far, 0.6 * far - 1.5)  # ein Treffer kostet immer noch mehr als der Umweg
        # zu Fuss braucht es manchmal etwas mehr Platz, sonst kaeme er aus den ganz grossen Explosionen nicht heraus
        cost = cost + (LEINE * np.maximum(0, far + HOME - LEASH - 2) if self.scale == "walk" else 3 * np.maximum(0, far + HOME - LEASH))
        for x, y, reach in self.avoid:
            cost += 0.8 * np.maximum(0, reach - np.hypot(ends[:, 0] - x, ends[:, 1] - y))
        for x, y, reach, _ in self.close[:1]:
            cost += 1.5 * np.maximum(0, np.hypot(ends[:, 0] - x, ends[:, 1] - y) - reach)
        for x, y, (middle, low, high) in self.fans.values():
            off = np.mod(np.arctan2(ends[:, 1] - y, ends[:, 0] - x) - middle + math.pi, 2 * math.pi) - math.pi
            cost += 8 * ((off > low - 0.3) & (off < high + 0.3))
        if self.vanilla:  # vor einem Strahl, der lange hinterherschwenkt, laeuft er im Kreis: eng um den Gegner herum bleibt er dabei nah am Ausgangspunkt
            for x, y in {(b.x, b.y) for b in self.beams if b.follow and b.last > 0.8 and b.left < 1.2}:
                cost += SPIRAL * np.maximum(0, np.hypot(ends[:, 0] - x, ends[:, 1] - y) - 5)
        for x, y in self.alphas:
            cost += 2 * np.clip(1 - np.hypot(ends[:, 0] - x, ends[:, 1] - y) / 20, 0, 1)
        return cost

    def blocked(self, ways):
        """Gegen das Hindernis, das gleich unter uns entsteht, kaeme man nicht an: nur in die Richtung, in die es uns schiebt."""
        return 1.2 * (ways @ self.shove < 0.5) if self.shove else 0

    def count(self, now):
        """Merkt sich ein gelungenes Ausweichen und vor wem, fuer Zeitlupe und Konter."""
        self.culprits = [t.attacker for t in self.threats if t.first is not None and t.first[0] < 0.3]  # None = noch nicht bewertet
        if now - self.dodged > 0.5:
            self.dodges += 1
        self.dodged = now

    def roll(self, g, p, walking, walked, best, now):
        """Rollt, wenn das besser ist als jeder Laufweg."""
        if not self.loose:
            return False
        course = Course.roll(late=walked < STEP, speed=self.pace, full=self.vanilla).land(self.rough)
        if self.hasty(best) or self.patient(best):
            return False
        risk, later = self.judge(course)
        cost = risk + self.taste(course.pos[:, -1]) + course.trouble + self.blocked(np.array([way for way, _ in ROLLS]))
        k = int(cost.argmin())
        solid = any(getattr(t, "solid", 0) for t in self.threats if t.first[best] <= LEAD + planner.LAG + STEP)  # an dem kommt keiner vorbei
        wait = self.early(best) if risk[k] > 12 or solid else None
        brief = self.early(best, True) if self.vanilla and wait is None else None  # das ganze Schlagfenster passt in den Schutz
        if wait or brief:
            return False
        frame = planner.DELAY + planner.FRAME
        if risk[k] > 12 and walked > 0.03 + planner.LAG + 1.5 * frame:  # zu frueh, um danach draussen zu sein?
            course = Course.roll(speed=self.pace, wait=frame, pace=self.run, full=self.vanilla).land(self.rough)
            if (self.judge(course)[0] + self.taste(course.pos[:, -1]) + course.trouble).min() < cost[k] - 1:
                return False
        if wait is None and cost[k] + ROLL_PRICE > walking:
            if walked > 8:
                return False
            k = int((cost - 15 * np.minimum(later, planner.HORIZON)).argmin())  # etwas trifft danach trotzdem noch. Aber erst spaeter,
            if later[k] < walked + 0.25:  # und bis dahin ist wieder Zeit fuer die naechste Rolle: Ein Strahl brennt oft sekundenlang
                return False
        due = [t for t in self.threats if t.first[best] <= LEAD + planner.LAG + STEP]
        if self.vanilla and wait is None and walked > STEP and self.centered(course, k, due):
            return False
        self.tumble(g, p, k, due, now)
        return True

    def centered(self, course, k, due):
        """Rennt ein Gegner durch uns hindurch, zaehlt, wie lange er uns auf genau dieser Rolle beruehrt: Der Schutz soll davor
        und danach gleich viel Luft haben. True = ein Bild spaeter passt es besser."""
        if not due or not all(isinstance(t, Swing) or isinstance(t, Flying) and not t.bomb for t in due):
            return False
        way = Course(course.pos[k:k + 1], course.vel[k:k + 1])
        self.judge(way, due, trails=True)  # berechnet auch die Bahnen der Verfolger
        near = [c[0] - t.hard for t in due if (c := t.clear(way)) is not None]
        if not near:
            return False
        near = np.minimum.reduce(near)
        hit = near < 0
        if not hit.any():
            return False
        a = int(hit.argmax())
        b = a + int((~hit[a:]).argmax()) - 1 if not hit[a:].all() else len(hit) - 1
        start = a * STEP + (STEP * near[a - 1] / (near[a - 1] - near[a]) if a and near[a - 1] < 2 else 0)
        end = b * STEP + (STEP * -near[b] / (near[b + 1] - near[b]) if b + 1 < len(hit) and near[b + 1] < 2 else STEP)
        frame = planner.DELAY + planner.FRAME
        early, late = start - SHIELD - planner.LAG, SAFE + planner.LAG - end  # so viel Luft vorn und hinten, wenn er jetzt rollt
        return end - start < 0.34 and early > late + frame and early > frame + 0.02

    def patient(self, best):
        """Eine Wurzel bricht erst aus, wenn sie bei uns ist. Wer schon vorher rollt, laeuft ihr nur davon, und sie kommt an, wenn
        der Schutz vorbei ist. True = noch warten."""
        due = [t for t in self.threats if t.first[best] <= LEAD + planner.LAG + STEP]
        for t in due:
            if isinstance(t, (Crawler, Digger)):
                if t.left < 0.1 + planner.LAG or not getattr(t, "since", 0) and math.hypot(*t.pos[:2]) < Crawler.reach + 0.05:
                    return False
            elif getattr(t, "tight", False) or isinstance(t, Flying) and t.zone and "digs" in self.kinds.get(t.zone.kind, {}):
                if t.first[best] < 0.06 + planner.LAG:
                    return False
            else:
                return False
        return bool(due)

    def hasty(self, best):
        """Eine grosse Explosion, die fast so lange brennt, wie eine Rolle schuetzt: Wer zu frueh rollt, ist am Ende des Schutzes
        noch nicht ganz draussen. Also erst rollen, wenn der Schutz gerade noch rechtzeitig beginnt."""
        due = [t for t in self.threats if t.first[best] <= LEAD + planner.LAG + STEP]
        start = min((t.left for t in due if isinstance(t, Blast) and t.radius >= 4 and 0.24 <= t.last <= 0.34), default=0)
        begins = [t.left if isinstance(t, Blast) else min((left for left, last, *_ in t.hits if left + last > 0), default=9)
                  if isinstance(t, Swing) else 0 for t in due]  # dieselbe Explosion steht manchmal auch in seinem Bewegungsablauf
        return start > 4 * (planner.DELAY + planner.FRAME) + 0.015 and min(begins) > start - 0.05

    def early(self, best, brief=False):
        """Ein Schlag, der etwa so lang ist wie der Schutz einer Rolle: Da zaehlt jedes Bild. True = eins noch warten, False =
        jetzt passt es am besten, None = darum geht es hier nicht."""
        due = [t for t in self.threats if t.first[best] <= LEAD + planner.LAG + STEP]
        spans = [(left, left + last) for t in due if isinstance(t, Swing) for left, last, *_ in t.hits if left + last > 0]
        if brief:  # auch eine kurze Explosion am Boden muss ganz in den Schutz passen
            spans += [(max(t.left, 0), t.left + t.last) for t in due if isinstance(t, Blast) and t.left + t.last > 0]
        if not spans or not all(isinstance(t, (Swing, Blast) if brief else Swing) for t in due):
            return None
        start, end = min(spans)[0], max(end for _, end in spans)
        if brief and end - start > 0.28:
            return None
        if end - start > 0.34:  # mehrere Schlaege, zu lang fuer eine Rolle: erst einmal den vorderen ueberstehen, dann kommt die naechste
            start, end = min(spans)
            for left, right in sorted(spans):
                end = max(end, right) if left < end + 0.06 else end
        frame = planner.DELAY + planner.FRAME  # der Schutz beginnt 3 Bilder nach dem Befehl und dauert 0,3 s
        if 0.34 < end - start < 0.46 and start > 3 * frame - 0.02:  # etwas zu lang: dann so spaet, wie es gerade noch geht
            return start > 4 * frame - 0.02
        if end - start > 0.34 or start < 3 * frame - 0.02:
            return None
        return end > 3 * frame + 0.3 and start - 4 * frame > -0.01 and start + end > 7 * frame + 0.31

    def tumble(self, g, p, k, bound, now):
        """Rolle Nummer k ausfuehren. bound: davor weicht sie aus."""
        for t in bound:
            if t.zone:  # erst wenn es nach drei Rollen gleich wieder da ist, klebt es. Ein Strahl darf ruhig mehrmals vorbeikommen
                z = t.zone
                z.clung, z.leapt = z.clung + 1 if now - z.leapt < 0.7 else 1, now
                z.fled = 2 if z.clung > 2 else 0
        (dx, dy), after = ROLLS[k]
        self.step(g, p, dx, dy, now)
        self.culprits = [t.attacker for t in bound]
        self.way, self.walking = after, now + (GLIDE if self.vanilla else SAFE + planner.LAG)
        self.since = self.walking

    def step(self, g, p, dx, dy, now):
        """Rollt jetzt sofort in diese Richtung."""
        ue = g.ue
        flag = ue.off(p.comp, "bIsInfinitySP")
        self.before = ue.i64(self.stamina)
        if not self.vanilla and self.before < (self.toll + 1) * 1000 and (self.borrowed or not ue.u8(flag)):
            ue.w_u8(flag, 1)  # reicht nicht mehr: diese Rolle ist gratis, sonst waere die Figur danach erschoepft
            self.borrowed = now + 0.2
        self.last_roll = now
        g.inv.hold(p.pawn, self.steer, (0, 0, 0), 0)
        g.inv.call(p.pc, "DoStep", Axis=0, StepDirection=struct.pack("<2d", dx, dy))
        g.inv.call(p.pawn, "K2_SetActorRotation", NewRotation=struct.pack("<3d", 0, math.degrees(math.atan2(dy, dx)), 0),
                   bTeleportPhysics=0)
        self.dodges, self.dodged = self.dodges + 1, now

    def leap(self, g, p, when, now):
        """Springt im richtigen Moment ueber einen Ring, und zwar dorthin, wo auch sonst nichts trifft."""
        if when < 9:
            self.busy = now
        if when > (HIGH if self.vanilla else LEAP) + planner.DELAY or when < 0.02:  # noch zu frueh, oder er hat uns schon erfasst
            return False
        if now - self.last_jump < 0.25:
            return True  # schon abgesprungen, das Spiel zeigt es erst im naechsten Bild
        course, cost, first, k = self.hops()
        grounded = self.vanilla and not self.hopping(g, now)
        if first[k] < 9 or grounded:
            if when > LATE + planner.LAG:
                return False  # noch etwas warten, vielleicht passt es dann genau
            if not self.loose:
                return False
            rolls = Course.roll(speed=self.pace, full=self.vanilla).land(self.rough)
            price, _ = self.judge(rolls)
            price += self.taste(rolls.pos[:, -1]) + rolls.trouble + ROLL_PRICE
            if grounded or price.min() < cost[k]:  # am Hang liegt der Ring manchmal zu hoch
                if when <= LEAD + planner.LAG:
                    self.tumble(g, p, int(price.argmin()), [t for t in self.threats if isinstance(t, Ring)], now)
                return when <= LEAD + planner.LAG
        self.take_off(g, p, course.ways[k], course.rise[k], now)
        return True

    def spring(self, g, p, walking, now):
        """Springt ueber alles, was flach genug ist, statt zu rollen: das kostet keine Ausdauer. Dafuer kann man eine Sekunde
        lang nichts mehr aendern, also nur, wenn bis zur Landung alles frei ist."""
        if now - self.last_jump < 0.25:
            return True
        if self.vanilla and not self.hopping(g, now):
            return False
        if self.sheaf or self.fans or any(getattr(t, "force", 0) or getattr(t, "bend", 0) for t in self.threats):
            return False  # Verfolger lenken in der Luft einfach nach, und Strahlenbuendel schwenken unterdessen wieder zurueck
        if any(t.zone and self.kinds.get(t.zone.kind, {}).get("digs", 0) > 2 for t in self.threats if hasattr(t, "zone")):
            return False  # aus dem Einschlag wird gleich etwas auf uns zulaufen, dann muss man am Boden sein
        course, cost, first, k = self.hops(0.25)
        if first[k] < 9 or cost[k] + JUMP_PRICE > walking:
            return False
        self.take_off(g, p, course.ways[k], course.rise[k], now)
        return True

    def judge(self, course, threats=None, spare=None, trails=False):
        """Rollen oder Spruenge bewerten. Die Trefferzeiten der Laufwege (first) und die Bahnen der Verfolger dorthin behalten die
        Bedrohungen dabei. trails: die Bahnen zu den neuen Wegen werden gleich noch gebraucht."""
        threats = self.threats if threats is None else threats
        walks = [(t.first, t.path, t.hunting) if isinstance(t, Flying) else (t.first,) for t in threats]
        result = rate(course, threats, spare)
        for threat, (first, *trail) in zip(threats, walks):
            threat.first = first
            if trail and not trails:
                threat.path, threat.hunting = trail
        return result

    def hops(self, spare=0.0):
        """Alle Spruenge bewerten: (Wege, Kosten, erster Treffer, bester). spare: so viel Abstand muss mindestens bleiben, denn
        in der Luft laesst sich nichts mehr nachbessern."""
        course, threats = (Course.vault(self.run) if self.vanilla else Course.hop()).land(self.rough), self.threats + self.echoes
        pace = math.hypot(*self.run) if self.vanilla else FAST
        usual = [t.hard for t in threats]
        for t in threats:
            t.hard += spare
        cost, first = self.judge(course, threats)
        for t, hard in zip(threats, usual):
            t.hard = hard
        cost += self.taste(course.pos[:, -1]) + course.trouble + 0.1 * course.rise
        for ring in threats:
            if isinstance(ring, Ring):
                cost += 8 * ring.pending(course)
        if self.terrain and self.last_me:  # bergab dauert der Sprung laenger, bergauf kuerzer, beides macht ihn unsicher
            me = [v / 100 for v in self.last_me]
            lands = course.ways * (pace * 2 / GRAVITY * course.rise)[:, None] + me[:2]
            cost += SLOPE * np.maximum(np.abs(self.terrain.rise((*me[:2], self.floor), lands)) - 0.7, 0)
        return course, cost, first, int(cost.argmin())

    def take_off(self, g, p, way, rise, now):
        g.inv.hold(p.pawn, self.steer, (0, 0, 0), 0)
        if self.vanilla:
            g.inv.call(p.pawn, "Jump")
        else:
            g.inv.call(p.pawn, "LaunchCharacter", LaunchVelocity=struct.pack("<3d", *(way * FAST * 100), rise * 100), bXYOverride=1, bZOverride=1)
        self.landing = now + 2 * rise / GRAVITY + 0.05
        self.way, self.walking, self.since, self.last_jump = way, now, self.landing, now
        self.count(now)

    def walk(self, g, p, way, me, now, run, mode):
        if now - self.walking > 0.15 or self.way @ way < 0.7:
            self.since = now
        elif now - self.since > 0.3 and not self.close and run[0] * way[0] + run[1] * way[1] < 2:
            self.terrain.bump(me[0] / 100 + way[0] * 0.8, me[1] / 100 + way[1] * 0.8)  # haengt irgendwo fest
            self.since = now
        self.way, self.walking = way, now
        g.inv.hold(p.pawn, self.steer, (way[0] * 3, way[1] * 3, 0), 8)
        self.hurry(g, p, True)
        if self.vanilla and mode == ROLLING:
            return  # die Richtung gilt, sobald sie ausgerollt ist
        # Der Lauf beschleunigt doppelt so stark wie der Sprint: damit anlaufen und wenden, dann sprinten. Ausser im Vanilla-Modus
        # bricht das zugleich den Rest einer Rolle ab, sie rutscht sonst nur aus
        ahead = run[0] * way[0] + run[1] * way[1]
        shift = (SHIFT - 0.5 if mode == SPRINTING else SHIFT) * self.stride
        gait = SPRINTING if self.pace > JOG * self.stride * 1.05 and ahead > shift else WALKING
        if mode != gait and now - self.changed > (0.1 if mode == ROLLING else 0.03):
            self.gait(g, p, gait, now)

    def gait(self, g, p, gait, now):
        """Zwischen Lauf und echtem Sprint wechseln, so wie mit der Sprinttaste."""
        self.changed = now
        g.inv.call(p.move, "SetMovementMode", NewMovementMode=gait[0], NewCustomMode=gait[1])

    def go_home(self, g, p, now, run):
        """Nach dem Kampf in Ruhe zurueck zum Ausgangspunkt, um Hindernisse herum."""
        far = math.hypot(*self.offset)
        if now - self.busy < 0.8 or now - self.user < 1 or far < (0.4 if now - self.walking < 0.1 else 1.2):
            return
        if self.scale == "blink" and self.start:
            if now - self.busy < 6 and any(m["me"] and c in self.near and g.ue.ptr(self.near[c]) == m["action"] for c, m in self.moves.items()):
                if far > 1.6 * HOME and now - self.blinked > 0.65 and now > self.nearing:
                    self.nearer(g, p, now)
                return  # der Gegner ist noch mitten im Angriff, dort ginge es gleich wieder los
            if self.return_home(g, p, now) or self.threats:
                return  # wieder da, oder erst einmal abwarten: zu Fuss kaeme er dem, was dort noch wirkt, nur zu nahe
        course = Course.walk(run, speed=JOG * self.stride).land(self.rough)
        left = np.hypot(*(course.pos[:, int(min(far / JOG / self.stride, 1.2) / STEP)] + self.offset).T) + course.trouble
        left[1:] -= 0.3 * (course.ways[1:] @ self.way > 0.9)
        for t in self.threats:  # nicht durch etwas hindurch, das noch herumliegt, etwa eine Giftpfuetze
            near = t.clear(course) if isinstance(t, Flying) and math.hypot(*t.speed) < 1 else None
            if near is not None:
                left += 3 * (near.min(1) < 0.15) + 4 * np.clip(0.6 - near.min(1), 0, 0.6)  # auch den Rand nicht streifen
        best = int(left.argmin())
        if not best or left[best] > far - 0.1:
            return  # kein Durchkommen
        way = course.ways[best]
        self.hurry(g, p, False)
        self.walking = self.since = now
        self.way = way
        g.inv.hold(p.pawn, self.steer, (way[0] * 3, way[1] * 3, 0), 8)

    def survey(self, g, land):
        """Haelt die Gelaendekarte aktuell, in einem eigenen Takt, damit das Ausweichen nicht darauf wartet. In Ruhe nur ab und
        zu und nur, wenn wilde Pals in der Naehe sind, damit sie beim ersten Angriff schon da ist."""
        last, when = None, 0
        while self.terrain is land:
            me, now = self.last_me, time.monotonic()
            if self.clock() < self.alarm:
                ready = now - when > (0.15 if last and math.dist(me, last) > 100 else 0.6)
            else:
                ready = self.near and now - when > 1 and (not last or math.dist(me, last) > 300) \
                    and tuple(g.ue.read(self.mode, 2) or ()) in (WALKING, SPRINTING)
            if me and ready:
                last, when = me, now
                try:
                    land.scan((me[0] / 100, me[1] / 100, min(me[2] / 100, self.floor + TALL)))  # im Sprung vom Boden aus
                except Exception:  # Welt wechselt gerade
                    time.sleep(1)
            time.sleep(0.02)

    def hurry(self, g, p, on):
        """Merkt sich, ob gerade der Trainer laeuft. Danach normal weitergehen, statt im Sprint zu bleiben."""
        if on == self.fast:
            return
        self.fast = on
        if not on and self.clock() - self.walking < 0.6 and tuple(g.ue.read(self.mode, 2)) == SPRINTING:  # sonst sprintet der Spieler selbst
            self.gait(g, p, WALKING, self.clock())

    def over(self, ue, c, wave, me):
        """Bodenwellen erfassen in 0,2 s alles rundherum, aber nur bis zu einer festen Hoehe ueber dem Gegner.
        Liefert, wie schnell man abspringen muss, um darueber zu kommen, wie lange vorher und wie hoch sie ist."""
        top = self.relative(ue, c, me)[2] + wave.get("u", 0) + wave.get("h", 0.6) + me[2] / 100 - self.floor + 0.1
        rise = VAULT if self.vanilla else min(max(HOP, math.sqrt(2 * GRAVITY * max(top + 0.3, 0))), HIGHEST)
        return rise, (rise - math.sqrt(max(rise * rise - 2 * GRAVITY * max(top, 0), 0))) / GRAVITY + 0.05 + planner.DELAY, top

    def clears(self, ue, me, top, left):
        """Traegt uns ein Sprung, der schon laeuft, ueber eine Bodenwelle, die in left Sekunden losgeht und 0,2 s dauert?"""
        if ue.u8(self.mode) != 3:
            return False
        high, up = me[2] / 100 - TALL - self.floor, struct.unpack("<d", ue.read(self.velocity + 16, 8))[0] / 100
        return min(high + up * t - GRAVITY / 2 * t * t for t in (left, left + 0.22)) > max(top, 0)

    def jump(self, g, p, rise, now):
        """Springt, ohne die Richtung zu aendern. Das klappt auch mitten in einer Rolle oder in der Luft."""
        self.last_jump, self.landing = now, now + 2 * rise / GRAVITY + 0.05
        if self.vanilla:
            g.inv.call(p.pawn, "Jump")
        else:
            g.inv.call(p.pawn, "LaunchCharacter", LaunchVelocity=struct.pack("<3d", 0, 0, rise * 100), bXYOverride=0, bZOverride=1)
        self.count(now)
