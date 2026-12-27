"""Rechnet Ausweichwege durch: viele moegliche Wege gleichzeitig gegen alle bekannten Trefferzonen.

Reine Mathematik ohne Spielzugriff. Alles in Metern und Sekunden, von oben gesehen, der Spieler steht jetzt bei (0, 0).
C = Anzahl der Wege, S = Anzahl der Zeitpunkte. Zwischen zwei Zeitpunkten wird die engste Stelle genau ausgerechnet,
sonst wuerden schnelle Geschosse einfach durch die Figur hindurchspringen.
"""
import functools
import math

import numpy as np

STEP = 0.04
TIMES = np.arange(33) * STEP
HORIZON = float(TIMES[-1])
FINE = np.arange(0, HORIZON, 0.005)
BODY, TALL = 0.28, 0.95       # Trefferflaeche der Figur: Radius und halbe Hoehe
BACK, FRONT = 0.45, 0.2       # beim Laufen reicht sie so viel weiter nach hinten und vorn
JOG, FAST, GRIP = 3.5, 5.0, 8.0  # normales Lauf- und Sprinttempo des Spiels und wie schnell er dabei die Richtung wechselt
ACCEL, SPURT = 19.5, 10.2     # Beschleunigung im Lauf (damit wird angelaufen und gewendet) und im Sprint
HALT = 40.0                   # so stark bremst er, wenn er stehen bleibt
ROLL = ((0.0, 0.0), (0.1, 1.79), (0.2, 3.36), (0.3, 4.51), (0.4, 5.28), (0.5, 5.81), (0.7, 6.46))  # Zeit, Weg
BEND = 4.0                    # Radius der Boegen, die ausser den geraden Wegen zur Wahl stehen
EARLY, BURN = 0.1, 0.22       # Explosion: Sicherheit davor (Bodenwellen) und uebliche Dauer
HOPS, GRAVITY = (8.0, 9.6), 15.7  # Absprungtempo fuer flache und hohe Spruenge (1,0 und 1,2 s in der Luft), Fallbeschleunigung
SAFE = 0.325                  # so lange schuetzt eine Rolle, danach geht es im Laufschritt weiter
GLIDE = 0.7                   # so lange dauert sie im Spiel wirklich, wenn man sie nicht abbricht, und erst dann geht die naechste
VAULT = 7.0                   # Absprungtempo des echten Sprungs: 1,56 m hoch, 0,89 s in der Luft
WAYS = np.array([(0.0, 0.0)] + [(math.cos(a), math.sin(a)) for a in (i * math.pi / 8 for i in range(16))])  # 0 = nichts tun
ROLLS = np.array([(WAYS[i], WAYS[1 + (i - 1 + side) % 16]) for i in range(1, 17) for side in (0, 4, -4)])  # Rolle, danach


FRAME = 0.0135                # alle Zeiten oben sind bei 75 Bildern pro Sekunde gemessen
DELAY = LAG = 0.0             # so viel spaeter wirkt ein Befehl und so viel spaeter beginnt und endet der Schutz einer Rolle


def tune(frame):
    """Weniger Bilder pro Sekunde: Ein Befehl wirkt erst im naechsten Bild, der Schutz einer Rolle beginnt zwei Bilder danach."""
    global DELAY, LAG
    frame = min(frame, 0.055)
    DELAY, LAG = max(frame - FRAME, 0.0), max(3 * frame - 0.03, 0.0)


def onward(after, speed, stand):
    """Weg nach der Rolle. stand: er ist dann fast stehen geblieben und muss erst wieder anlaufen."""
    ramp = speed / ACCEL
    return np.where(after < ramp, ACCEL / 2 * after * after, speed * (after - ramp / 2)) if stand else speed * after


def turn(a, b):
    """Kuerzester Weg von Winkel a nach b (Bogenmass)."""
    return (b - a + math.pi) % (2 * math.pi) - math.pi


class Course:
    """Viele Wege auf einmal: Orte und Tempo (C, S, 2), shield = Zeitabschnitte, in denen nichts trifft,
    height = Hoehe ueber dem Boden (C, S), nur bei Spruengen. jump = Zeitabschnitt, in dem sie teleportieren,
    before = wo sie bis eben standen, denn auch ein sofortiger Teleport dauert ein Bild."""
    height = jump = before = None

    def __init__(self, pos, vel, shield=None):
        self.pos, self.vel, self.shield, self.trouble = pos, vel, shield, np.zeros(len(pos))
        speed = np.hypot(vel[..., 0], vel[..., 1])[:, :-1]
        self.unit = vel[:, :-1] / np.maximum(speed, 0.01)[..., None]
        self.lean = np.minimum(speed / 7, 1)  # bei 7 m/s gemessen, langsamer lehnt sie sich weniger nach vorn

    @classmethod
    def walk(cls, now, idle=(0, 0), centers=(), speed=FAST):
        """now: jetziges Tempo, idle: Tempo, wenn der Trainer nichts tut, centers: Gegner, um die man herumlaufen kann."""
        now, times = np.asarray(now, float), np.maximum(TIMES - DELAY, 0)
        # wie im Spiel: Die Reibung dreht das Tempo in die neue Richtung, dazu kommt die Beschleunigung
        along = WAYS @ now
        side = now - along[:, None] * WAYS
        slide, back = np.hypot(side[:, 0], side[:, 1])[:, None], np.maximum(-along, 0)[:, None]
        knee = ACCEL / (2 * GRIP)
        still = np.log1p(back / knee) / (2 * GRIP)  # erst muss er bei einer Kehrtwende zum Stehen kommen
        pull = np.maximum(times[None] - still, 0)
        base = np.maximum(along, 0)[:, None]
        swing = np.where(along > JOG * 0.8, 0.5, 0.15)[:, None] * slide  # nur im Sprint nimmt er sein Tempo in die neue Richtung mit
        ahead = base + ACCEL * pull + swing * (np.exp(-GRIP * np.minimum(times[None], still)) - np.exp(-GRIP * times[None]))
        ahead -= (1 - SPURT / ACCEL) * np.maximum(ahead - np.maximum(base, JOG), 0)  # ab hier im Sprint
        brake = np.where(times[None] < still, knee - (back + knee) * np.exp(-2 * GRIP * times[None]), 0)
        vel = (np.minimum(ahead, speed) + brake)[..., None] * WAYS[:, None] + side[:, None] * np.exp(-GRIP * times)[None, :, None]
        change = np.asarray(idle, float) - now
        size = max(math.hypot(*change), 1e-6)
        vel[0] = now + change / size * np.minimum(times * HALT, size)[:, None]
        pos = np.concatenate((np.zeros((len(WAYS), 1, 2)), np.cumsum((vel[:, 1:] + vel[:, :-1]) * STEP / 2, 1)), 1)
        bends = [(BEND * math.cos(a), BEND * math.sin(a)) for a in (i * math.pi / 4 for i in range(8))]
        circles = [cls.circle(x, y, side, speed) for x, y in (*bends, *centers) for side in (1, -1)]
        course = cls(np.stack([*pos, *(c[0] for c in circles)]), np.stack([*vel, *(c[1] for c in circles)]))
        course.ways = np.stack([*WAYS, *(c[1][0] / speed for c in circles)])
        return course

    @staticmethod
    @functools.lru_cache(64)
    def circle(x, y, side, speed):
        """Im Kreis um (x, y) herum, Abstand bleibt gleich."""
        far = max(math.hypot(x, y), 1.5)
        angle = math.atan2(-y, -x) + side * speed / far * np.maximum(TIMES - 0.06, 0)
        c, s = np.cos(angle), np.sin(angle)
        return np.stack((x + far * c, y + far * s), 1), np.stack((-s, c), 1) * side * speed

    @classmethod
    def roll(cls, late=False, speed=FAST, wait=0.0, pace=(0, 0), full=False):
        """late: es trifft uns schon. Sonst zaehlt, dass der Schutz erst nach 0,03 s beginnt. wait: rollt erst so viel spaeter und
        laeuft bis dahin mit pace weiter. full: rollt ganz aus, statt nach dem Schutz abzubrechen."""
        end = SAFE + LAG
        stop = GLIDE + DELAY if full else end
        way = np.interp(np.clip(TIMES - wait - DELAY, 0, stop - DELAY), [t for t, _ in ROLL], [s for _, s in ROLL])[None, :, None]
        after = np.maximum(TIMES - wait - stop, 0)[None, :, None]
        first, then = ROLLS[:, 0][:, None], ROLLS[:, 1][:, None]
        vel = np.where(after > 0, then * speed, first * speed)
        course = cls(first * way + then * onward(after, speed, full) + np.minimum(TIMES, wait)[None, :, None] * np.asarray(pace, float), vel,
                     (TIMES[1:] < end + wait + 0.01) & (late | (TIMES[:-1] > 0.03 + LAG + wait)))
        course.again = GLIDE + 0.03 + FRAME + DELAY + LAG if full else end + 0.077 + LAG  # frueher schuetzt die naechste Rolle noch nicht
        return course

    @classmethod
    def charge(cls, now, wait, back=False, speed=FAST, full=False):
        """Anlauf: erst in eine Richtung laufen und dann, so spaet es geht, in dieselbe Richtung rollen. So kommt man viel weiter
        als aus dem Stand. now: jetziges Tempo, wait: so lange dauert der Anlauf auf jedem der 16 Laufwege.
        back: Kehrtwende, die Rolle geht dann genau entgegengesetzt (mitten durch das, was ihn verfolgt)."""
        base = cls.walk(now, speed=speed)
        ways = np.repeat(np.arange(1, 17), len(ROLLS) // 16)
        ways = 1 + (ways + 7) % 16 if back else ways
        wait = np.clip(np.asarray(wait)[ways - 1], 0, HORIZON)[:, None]
        end, then = SAFE + LAG, ROLLS[:, 1][:, None]
        stop = GLIDE + DELAY if full else end
        since = TIMES[None] - wait
        way = np.interp(np.clip(since - DELAY, 0, stop - DELAY), [t for t, _ in ROLL], [s for _, s in ROLL])[..., None]
        spot = np.stack([np.stack([np.interp(np.minimum(TIMES, w), TIMES, base.pos[i, :, a]) for a in (0, 1)], 1) for i, (w,) in zip(ways, wait)])
        rolls = since > 0
        pos = spot + ROLLS[:, 0][:, None] * way + then * onward(np.maximum(since - stop, 0), speed, full)[..., None]
        vel = np.where((since > stop)[..., None], then * speed, np.where(rolls[..., None], ROLLS[:, 0][:, None] * speed, base.vel[ways]))
        return cls(pos, vel, (since[:, 1:] < end + 0.01) & (since[:, :-1] > 0.03 + LAG - 0.01))

    @classmethod
    def plan(cls, base, picks, waits, speed=FAST):
        """Vanilla: erst eine Weile auf einem der Laufwege aus base, dann eine echte Rolle in eine der 16 Richtungen, auch mitten durch
        einen Strahl hindurch. picks: Nummern der Laufwege, waits: wie lange er dort jeweils laeuft."""
        ways, wait, side = np.repeat(picks, 16), np.repeat(waits, 16)[:, None], np.tile(WAYS[1:], (len(picks), 1))[:, None]
        k = np.minimum(TIMES, wait) / STEP
        i = np.minimum(k.astype(int), len(TIMES) - 2)
        part, rows = (k - i)[..., None], ways[:, None]
        spot = base.pos[rows, i] * (1 - part) + base.pos[rows, i + 1] * part
        since, stop = TIMES[None] - wait, GLIDE + DELAY
        way = np.interp(np.clip(since - DELAY, 0, GLIDE), [t for t, _ in ROLL], [s for _, s in ROLL]) + onward(np.maximum(since - stop, 0), speed, True)
        course = cls(spot + side * way[..., None], np.where((since > 0)[..., None], side * speed, base.vel[ways]),
                     (since[:, 1:] < SAFE + LAG + 0.01) & (since[:, :-1] > 0.02 + LAG))
        course.ways, course.wait, course.which = base.ways[ways], wait[:, 0], ways
        return course

    @classmethod
    def hop(cls, speed=FAST):
        """Spruenge auf der Stelle und in alle Richtungen. In der Luft bleibt das Tempo gleich, danach geht es so weiter."""
        ways, rise = np.tile(WAYS, (len(HOPS), 1)), np.repeat(HOPS, len(WAYS))[:, None]
        after = np.maximum(TIMES - 0.02 - DELAY, 0)
        course = cls(ways[:, None] * speed * TIMES[None, :, None], np.repeat(ways[:, None] * speed, len(TIMES), 1))
        course.ways, course.rise = ways, rise[:, 0]
        course.height = np.maximum(rise * after - GRAVITY / 2 * after * after, 0)
        return course

    @classmethod
    def vault(cls, run):
        """Ein echter Sprung: Er nimmt genau das Tempo mit, das man gerade hat, und laesst sich nicht mehr lenken."""
        run, after = np.asarray(run, float), np.maximum(TIMES - 0.02 - DELAY, 0)
        course = cls((run * TIMES[:, None])[None], np.broadcast_to(run, (1, len(TIMES), 2)))
        course.ways, course.rise = (run / max(math.hypot(*run), 1e-6))[None], np.array([VAULT])
        course.height = np.maximum(VAULT * after - GRAVITY / 2 * after * after, 0)[None]
        return course

    @classmethod
    def blink(cls, base, spots, start=-1, drift=(0, 0)):
        """Teleports: bis zum Zeitschritt start auf dem Weg base (S, 2), danach sofort an einer der Stellen spots (N, 2), -1 = jetzt.
        drift: so schnell laeuft der Spieler dabei selbst weiter. Der Sprung beruehrt nichts von dem, was dazwischen liegt."""
        there = spots[:, None] + np.asarray(drift, float) * TIMES[None, :, None]
        pos = np.where((np.arange(len(TIMES)) > start)[None, :, None], there, base[None])
        course = cls(pos, np.zeros_like(pos))
        course.jump = start if 0 <= start < len(TIMES) - 1 else None
        course.before = np.broadcast_to(base[0], pos[:, 0].shape) if start < 0 else None
        return course

    def land(self, points):
        """Gelaende beruecksichtigen. points (M, 4): x, y, Radius, Abbruchkante? An Baeumen und Felsen endet der Weg dort,
        die Figur steht dann also wirklich da. Beides kostet zusaetzlich (trouble), ein Absturz mehr als jeder Treffer."""
        if not len(points):
            return self
        far = np.hypot(self.pos[:, :, None, 0] - points[:, 0], self.pos[:, :, None, 1] - points[:, 1])
        inside = (far < points[:, 2]) & (far < far[:, :1] - 0.03)  # wer schon dicht dran steht, darf weg, aber nicht naeher
        edge = points[:, 3] > 0
        steps = np.arange(len(TIMES))
        first = lambda hit: np.where(hit.any(1), hit.argmax(1), len(TIMES))
        wall, fall = first((inside & ~edge).any(2)), first((inside & edge).any(2))
        stop = np.minimum(steps, np.minimum(wall, len(TIMES) - 1)[:, None])
        pos = np.take_along_axis(self.pos, stop[..., None], 1)
        vel = np.where((steps >= wall[:, None])[..., None], 0.0, self.vel)
        new = Course(pos, vel, self.shield)
        new.__dict__.update({k: v for k, v in self.__dict__.items() if k in ("ways", "rise", "height", "again", "wait", "which")})
        new.trouble = np.where(wall < len(TIMES), 4 - 2.5 * wall / len(TIMES), 0) \
            + np.where(fall < np.minimum(wall, len(TIMES)), 20 - 14 * fall / len(TIMES), 0)
        return new

    def at(self, t):
        """Orte aller Wege zum Zeitpunkt t."""
        if self.before is not None and t < 0.02:
            return self.before
        i = min(max(t, 0.0), HORIZON) / STEP
        k = min(int(i), len(TIMES) - 2)
        if k == self.jump:
            return self.pos[:, k + (i - k > 0.5)]
        return self.pos[:, k] + (self.pos[:, k + 1] - self.pos[:, k]) * (i - k)

    def distance(self, center, radius, half=(0, 0)):
        """Abstand zu einer Zone je Zeitabschnitt (C, S-1), negativ = Treffer. half: halbe Laenge einer laenglichen Zone, x und y,
        fuer alle Wege gleich oder je (C, 1)."""
        center = np.asarray(center, float)
        x, y = self.pos[..., 0] - center[..., 0], self.pos[..., 1] - center[..., 1]  # x und y getrennt, das ist doppelt so schnell
        size = half[0] ** 2 + half[1] ** 2
        size = size if isinstance(size, float) else np.max(size)
        if size > 0.01:
            k = np.minimum(np.maximum((x * half[0] + y * half[1]) / size, -1), 1)
            x, y = x - k * half[0], y - k * half[1]
        ax, ay = x[:, :-1], y[:, :-1]
        dx, dy = x[:, 1:] - ax, y[:, 1:] - ay
        k = np.minimum(np.maximum(-(ax * dx + ay * dy) / (dx * dx + dy * dy + 1e-9), 0), 1)
        nx, ny = ax + k * dx, ay + k * dy
        far = np.sqrt(nx * nx + ny * ny)
        if self.jump is not None:  # an beiden Enden gefaehrlich, aber nicht dazwischen
            rel = np.stack((x, y), -1)
            j, moving = self.jump, np.ndim(center) > 1 and np.shape(center)[-2] == len(TIMES)
            step = center[..., j + 1, :] - center[..., j, :] if moving else np.zeros(2)
            for spot, move in ((rel[:, j], -step), (rel[:, j + 1], step)):
                k = np.clip(-(spot * move).sum(-1) / ((move * move).sum(-1) + 1e-9), 0, 1)
                end = np.hypot(*(spot + np.reshape(k, (-1, 1)) * move).T)
                far[:, j] = end if move is not step else np.minimum(far[:, j], end)
        away = (nx * self.unit[..., 0] + ny * self.unit[..., 1]) / np.maximum(far, 0.05)
        return far - radius - BODY - self.lean * np.maximum(BACK * away, -FRONT * away)


class Threat:
    """Etwas, das treffen kann. clear(course) liefert den Abstand je Weg und Zeitabschnitt."""
    zone, tired, first, pierce = None, False, None, False  # pierce: trifft auch waehrend des Schutzes einer Rolle
    hard = 0.04    # ab diesem Abstand gilt es als Treffer. Knapp daneben kostet nur, sonst loest Messrauschen Rollen aus
    weight = 1.0

    def __init__(self, attacker, **more):
        self.attacker = attacker
        self.__dict__.update(more)

    def only(self, clear, active):
        return np.where(active, clear, 9.0)

    @staticmethod
    def window(start, end):
        return (TIMES[1:] > start) & (TIMES[:-1] < end)


def chase(course, hunters):
    """Flugbahnen nachlenkender Geschosse, fuer jeden Laufweg eine eigene (threat.path, C x S x 3).

    So rechnet das Spiel: Zielpunkt ist die Figur plus ihr Tempo mal lead Sekunden. Dorthin beschleunigt das Geschoss mit
    force m/s^2, wird dabei aber nie schneller als top. Nach hold Sekunden, sobald es der Figur naeher als limit kommt oder
    das Ziel mehr als cone Grad seitlich liegt, fliegt es geradeaus weiter. Andere (bend) drehen sich pro Sekunde um das
    bend-fache des Winkels, um den sie daneben zielen, und werden damit jede Sekunde um fade schwaecher.
    Vor dem Abschuss (left) wartet es und fliegt dann erst einmal genau dorthin, wo die Figur steht."""
    count, column = len(course.pos), lambda name: np.array([getattr(t, name) for t in hunters], float)[:, None]
    lead, force, top, hold, cone, left, limit, kick = (column(n) for n in ("lead", "force", "top", "hold", "cone", "left", "limit", "kick"))
    kick = np.where(kick > 0, kick, top)
    cone, left, reach = np.where(cone >= 180, -2, np.cos(np.radians(cone))), np.maximum(left, 0), np.where(limit > 0, (limit + BODY) ** 2, -1)
    bend, fade = column("bend"), column("fade")
    bends, limits, waits, leads = bool((bend > 0).any()), bool((limit > 0).any()), bool((left > 0).any()), bool((lead > 0).any())
    pace = np.gradient(course.pos, STEP, axis=1)
    pace[np.hypot(pace[..., 0], pace[..., 1]) > 2 * FAST] = 0  # ein Teleport ist fuer das Spiel kein Tempo
    one, still = np.ones(count), (0, 0, 0)  # x, y und z einzeln, das ist in numpy viel schneller als (.., 3)
    px, py, pz = (np.array([t.pos[k] for t in hunters], float)[:, None] * one for k in range(3))
    vx, vy, vz = (np.array([(*t.speed, -t.fall)[k] if t.left <= 0 else still[k] for t in hunters], float)[:, None] * one for k in range(3))
    path = np.empty((len(TIMES), 3, len(hunters), count))
    path[0] = px, py, pz
    steering, waiting = np.ones((len(hunters), count), bool), left > 0
    for i in range(1, len(TIMES)):
        mx, my = course.pos[:, i - 1, 0], course.pos[:, i - 1, 1]
        tz = 0.0 if course.height is None else course.height[:, i - 1]
        tx, ty = (mx + pace[:, i - 1, 0] * lead, my + pace[:, i - 1, 1] * lead) if leads else (mx, my)
        if waits:
            start = waiting & (left <= TIMES[i - 1])
            if start.any():
                ax, ay, az, since = mx - px, my - py, -pz, TIMES[i - 1] - left
                part = np.where(start, 1 / np.maximum(np.sqrt(ax * ax + ay * ay + az * az), 0.1), 0)
                fast, wide = part * (kick + force * since), part * (kick + force * since / 2) * since
                vx, vy, vz = np.where(start, ax * fast, vx), np.where(start, ay * fast, vy), np.where(start, az * fast, vz)
                px, py, pz = px + ax * wide, py + ay * wide, pz + az * wide
                waiting = waiting & ~start
                waits = bool(waiting.any())
        wx, wy, wz = tx - px, ty - py, tz - pz
        far = np.sqrt(wx * wx + wy * wy + wz * wz)
        turned = wx * vx + wy * vy + wz * vz < cone * far * np.sqrt(vx * vx + vy * vy + vz * vz)
        if limits:
            high = np.maximum(np.abs(pz - tz) - TALL + BODY, 0)
            turned |= (px - mx) ** 2 + (py - my) ** 2 + high * high < reach
        steering &= ~turned & (TIMES[i - 1] - left < hold) | waiting
        push = np.where(steering & ~waiting, force * STEP / np.maximum(far, 0.1), 0)
        ox, oy, oz = vx, vy, vz
        vx, vy, vz = vx + wx * push, vy + wy * push, vz + wz * push
        speed = np.sqrt(vx * vx + vy * vy + vz * vz)
        part = np.minimum(1, top / np.maximum(speed, 0.1))
        vx, vy, vz = vx * part, vy * part, vz * part
        if bends:
            speed, off = np.maximum(speed * part, 0.01), np.maximum(far, 0.01)
            angle = np.arccos(np.clip((vx * wx + vy * wy + vz * wz) / (speed * off), -1, 1))
            share = np.clip((bend - fade * np.maximum(TIMES[i - 1] - left, 0)) * STEP, 0, 1)
            size, go = np.maximum(np.sin(angle), 1e-3), (bend > 0) & ~waiting & (angle > 0.002) & (angle < 3.1)
            keep, new = np.sin((1 - share) * angle) / size, np.sin(share * angle) / size * speed / off
            vx, vy, vz = (np.where(go, keep * v + new * w, v) for v, w in ((vx, wx), (vy, wy), (vz, wz)))
        px, py, pz = px + (ox + vx) * (STEP / 2), py + (oy + vy) * (STEP / 2), pz + (oz + vz) * (STEP / 2)  # so rechnet auch das Spiel
        path[i] = px, py, pz
    path = path.transpose(2, 3, 0, 1)
    for k, t in enumerate(hunters):
        t.path, t.hunting = path[k], steering[k]


class Flying(Threat):
    """Eine sichtbare Zone, die liegt oder fliegt. pos, speed, fall, grav, half, radius, tall, last = so lange noch

    force, top, lead, hold, cone, bend, fade, left: lenkt nach oder wird erst in left Sekunden abgefeuert, siehe chase().
    bomb: noch nicht scharf, explodiert erst beim Aufprall oder nach fuse Sekunden. core = Radius des Geschosses selbst,
    nose = so weit ragt es nach vorn, etwa eine lange Rakete."""
    last, left, path, fall, grav = 9.0, 0.0, None, 0.0, 0.0
    force, top, lead, hold, cone, bomb, core, burn = 0.0, 0.0, 0.0, 0.5, 90.0, False, 0.5, BURN
    low = 0.0  # so tief unter uns liegt seine Mitte, wenn es am Boden platzt, 0 = unbekannt
    nose, bend, fade, fuse, limit, kick, hunting = 0.0, 0.0, 0.0, 9.0, 0.0, 0.0, False  # hunting je Weg: lenkt am Ende immer noch

    def chases(self):
        """Ist oder war es ein Verfolger, der uns beim Beruehren trifft?"""
        return bool(self.force or self.bend or self.limit) and not self.bomb and (self.left > 0 or math.hypot(*self.speed) > 5)

    def touches(self, course, ways=slice(None), spare=0.06):
        """Je Weg und FINE-Zeitpunkt: kommt es uns naeher als spare? Viel genauer als die Zeitschritte."""
        path = self.path
        if path is None:
            path = (np.asarray(self.pos[:2], float) + TIMES[:, None] * np.array(self.speed))[None]
        path = np.broadcast_to(path[..., :2], course.pos.shape)[ways]
        rel, long = path - course.pos[ways], math.hypot(*self.half)
        i = np.minimum((FINE / STEP).astype(int), len(TIMES) - 2)
        part = (FINE / STEP - i)[:, None]
        spot = rel[:, i] * (1 - part) + rel[:, i + 1] * part
        if long > 0.1:  # laenglich, liegt in Flugrichtung
            fly = path[:, i + 1] - path[:, i]
            fly = fly / np.maximum(np.hypot(fly[..., 0], fly[..., 1]), 1e-6)[..., None]
            spot = spot - np.clip((spot * fly).sum(-1), -long, long)[..., None] * fly
        return (np.hypot(spot[..., 0], spot[..., 1]) < self.radius + BODY + spare) & (FINE >= self.left) & (FINE < self.last)

    def contact(self, course, way):
        """Von wann bis wann es uns auf diesem Weg beruehrt."""
        near = self.touches(course, slice(way, way + 1))[0]
        return (FINE[near.argmax()], FINE[len(near) - 1 - near[::-1].argmax()]) if near.any() else (9.0, 9.0)

    def unshielded(self, rolls):
        """Je Rolle: Risiko (0 = kommt in der Schutzzeit an oder verfehlt uns, 9 = spaeter, dann hilft die naechste Rolle, 30 =
        genau dann, wenn uns nichts schuetzt) und Spielraum in Sekunden nach dem Beginn und vor dem Ende der Schutzzeit."""
        near = self.touches(rolls, spare=MISS)  # knapp daneben ist zu unsicher vorhergesagt
        start, end = 0.03 + LAG, SAFE - 0.012 + LAG
        again = rolls.again
        bad = near & ((FINE < start) | (FINE > end) & (FINE < again))
        risk = np.where(bad.any(1), 30.0, np.where((near & (FINE >= again)).any(1), 9.0, 0.0))
        now = near & (FINE < again)
        some = now.any(1)
        return risk, np.where(some, FINE[now.argmax(1)] - start, 9.0), np.where(some, end - FINE[len(FINE) - 1 - now[:, ::-1].argmax(1)], 9.0)

    def clear(self, course):
        if self.left > HORIZON:
            return None
        path = self.path  # (C, S, 3), ohne Nachlenken fuer alle Wege gleich (1, S, 3)
        if path is None:
            path = np.asarray(self.pos, float) + TIMES[:, None] * np.array((*self.speed, -self.fall))
            path[:, 2] -= self.grav / 2 * TIMES * TIMES
            path = path[None]
        if self.bomb:
            return self.burst(course, path)
        level = path[..., 2] if course.height is None else path[..., 2] - course.height
        high = np.abs(level) - self.tall - TALL < 0.15
        above = level > 0
        active = (high[:, 1:] | high[:, :-1] | (above[:, 1:] != above[:, :-1])) & (TIMES[:-1] < self.last) & (TIMES[1:] > self.left)
        return self.only(course.distance(path[..., :2], self.radius, self.half), active) if active.any() else None

    def burst(self, course, path):
        """Fliegt harmlos, solange es uns nicht direkt beruehrt, und trifft dann rund um den Einschlag am Boden."""
        down = path[..., 2] < (self.low or self.core - TALL)
        if self.force > 0 and 0 < self.top < 7:  # schwebt uns nach und platzt erst, wenn es uns ohne Schutz beruehrt oder die Zeit um ist
            down = np.zeros_like(down)
        some = down.any(1)
        land = np.where(some, down.argmax(1), len(TIMES) - 1)
        if self.fuse <= HORIZON:
            land, some = np.minimum(land, int(round(self.fuse / STEP))), np.ones_like(some)
        stop = np.minimum(np.arange(len(TIMES)), land[:, None])
        center = np.take_along_axis(path[..., :2], stop[..., None], 1)
        after = TIMES[None] - TIMES[land][:, None]
        armed = some[:, None] & (after[:, 1:] > -EARLY) & (after[:, :-1] < self.burn)
        level = (np.abs(path[:, :-1, 2]) < TALL + self.core) & (after[:, 1:] <= 0) & (TIMES[1:] > self.left)
        core = self.core
        if self.nose:  # die Spitze zuendet, auch schraeg von oben
            high = np.maximum(np.abs(path[..., 2]) - TALL + BODY, 0)
            wide = np.sqrt(np.maximum((core + self.nose + BODY) ** 2 - high * high, 0))
            core = np.maximum(wide[:, 1:], wide[:, :-1]) - BODY
            level = (core > 0) & (after[:, 1:] <= 0) & (TIMES[1:] > self.left)
        if not armed.any() and not level.any():
            return None
        return np.minimum(np.where(armed, course.distance(center, self.radius), 9.0),
                          np.where(level, course.distance(center, core), 9.0))


class Stream(Threat):
    """Dauerfeuer aus (x, y): in left Sekunden beginnt es, last Sekunden lang, alle paar Hundertstel ein Geschoss mit speed m/s,
    immer genau dorthin, wo man beim Abschuss steht. Wer in Bewegung bleibt und nicht zu nah dran ist, wird nie getroffen.
    Was schon fliegt, sieht man selbst (Flying)."""
    left, last, radius, spray = 0.0, 0.3, 0.05, 0.02
    swell, front = 0.0, 0.0  # Atem: die Kugeln werden unterwegs so viele Meter pro Sekunde groesser und beginnen so weit vor (x, y)

    def clear(self, course):
        if self.left > HORIZON:
            return None
        rel = course.pos - np.array((self.x, self.y))
        far = np.hypot(rel[..., 0], rel[..., 1])
        flies = np.maximum(far - self.front, 0) / self.speed
        when = TIMES - flies  # da wurde es abgeschossen
        i = np.clip(when / STEP, 0, len(TIMES) - 1.001)
        k = i.astype(int)
        part = np.where(k == course.jump, 0, i - k) if course.jump is not None else i - k
        a, b = (np.take_along_axis(rel, (k + n)[..., None], 1) for n in (0, 1))
        aim = a + (b - a) * part[..., None]
        size = np.maximum(np.hypot(aim[..., 0], aim[..., 1]), 0.1)
        off = np.abs(rel[..., 0] * aim[..., 1] - rel[..., 1] * aim[..., 0]) / size
        off = np.where((rel * aim).sum(-1) < 0, far, off) - self.radius - self.swell * flies - BODY - self.spray * far
        off = np.where((when > self.left - 0.02) & (when < self.left + self.last), off, 9.0)
        off = np.minimum(off[:, :-1], off[:, 1:])
        return np.where(off < 9, off - 0.3 * course.lean, 9.0)


class Blast(Threat):
    """Zuendet in left Sekunden dort, wo man fix Sekunden vorher steht (place = schon bekannter Ort)."""
    half, place, fix, last = (0, 0), None, 0.0, 0.12

    def clear(self, course):
        if self.left > HORIZON:
            return None
        center = np.asarray(self.place)[None, None] if self.place else course.at(self.left - self.fix)[:, None]
        return self.only(course.distance(center, self.radius, self.half), self.window(self.left - 0.02, self.left + self.last))


class Ring(Threat):
    """Ring am Boden um place, thick breit. In left Sekunden (negativ: schon so lange da) hat er aussen den Radius size und
    waechst mit pace m/s, oder zieht sich zusammen (pace < 0). Trifft alle, die nicht hoeher als level Meter sind.

    slow: so viel langsamer wird er pro Sekunde, bis er steht. square: Er merkt sich jeden, den das Quadrat um ihn herum am
    Boden erfasst, und trifft ihn beim Eintreffen, auch wenn er inzwischen springt. In der Luft sein muss man also von da an,
    bis der Ring vorbei ist. up: so viel hoeher als unser Boden liegt seiner, am Hang geht er ueber uns hinweg oder ist zu hoch
    zum Ueberspringen."""
    left, level, slow, square, up = 0.0, 1.45, 0.0, False, 0.0

    def clear(self, course):
        if self.left > HORIZON:
            return None
        since = TIMES - self.left
        moved = np.minimum(since, self.pace / self.slow) if self.slow else since
        outer = self.size + self.pace * moved - self.slow / 2 * moved * moved
        rel = course.pos - np.asarray(self.place)
        far = np.hypot(rel[..., 0], rel[..., 1])
        ahead = np.abs(rel).max(-1) if self.square else far
        gap = np.maximum(ahead - outer, outer - self.thick - far) - BODY
        feet = (0.0 if course.height is None else course.height) - self.up
        gap = np.where((since > -0.01) & (outer > 0) & (feet < self.level) & (feet + 2 * TALL > -self.level), gap, 9.0)
        return np.minimum(gap[:, :-1], gap[:, 1:])

    def pending(self, course):
        """Je Weg: Holt der Ring uns kurz nach dem Ende der Vorausschau ein? Davonspringen verschiebt das Problem nur."""
        since = HORIZON - self.left
        if self.pace < 0 or since < 0:
            return np.zeros(len(course.pos), bool)
        since = min(since, self.pace / self.slow) if self.slow else since
        outer = self.size + self.pace * since - self.slow / 2 * since * since
        pace = self.pace - self.slow * since
        gap = np.hypot(*(course.pos[:, -1] - np.asarray(self.place)).T) - BODY - outer
        return (gap > -self.thick) & (gap < 0.5 * pace)


class Follower(Threat):
    """Zieht der Figur wie an einem Gummiband hinterher: Tempo = Abstand mal pull, aber hoechstens top. Trifft ab left fuer last
    Sekunden. waits: vorher bleibt sie, wo sie ist."""
    left, last, top, waits = 0.0, 9.0, 99.0, False

    def clear(self, course):
        if self.left > HORIZON:
            return None
        path, part = np.empty_like(course.pos), 1 - math.exp(-self.pull * STEP)
        path[:, 0] = self.pos[:2]
        for i in range(1, len(TIMES)):
            way = course.pos[:, i - 1] - path[:, i - 1]
            far = np.maximum(np.hypot(way[:, 0], way[:, 1]), 0.01)
            path[:, i] = path[:, i - 1] + way * np.minimum(part, self.top * STEP / far)[:, None] * (not self.waits or TIMES[i] > self.left)
        return self.only(course.distance(path, self.radius + 0.15), self.window(self.left - 0.02, self.left + self.last))


class Digger(Threat):
    """Laeuft vom Einschlag bei pos aus unter der Erde mit pace m/s auf uns zu. wait Sekunden nachdem es uns erreicht hat, bricht es
    dort hervor, spaetestens aber in left Sekunden, wo immer es dann ist."""
    pace, wait, last = 11.0, 0.1, 0.2

    def clear(self, course):
        if self.left <= 0:
            return None
        n, steps = len(course.pos), np.arange(len(TIMES))
        path, met = np.empty_like(course.pos), np.full(n, 9.0)
        path[:, 0] = self.pos[:2]
        for i in steps[1:]:
            way = course.pos[:, i - 1] - path[:, i - 1]
            far = np.maximum(np.hypot(way[:, 0], way[:, 1]), 0.01)
            met = np.where((met > 8) & (far < 0.6), TIMES[i - 1], met)
            path[:, i] = path[:, i - 1] + way * np.minimum(1, self.pace * STEP / far)[:, None]
        late = met + self.wait >= self.left
        start = np.where(late, self.left, met + self.wait)
        k = np.minimum(np.where(late, max(self.left - 0.25, 0), met) / STEP, len(TIMES) - 1).astype(int)
        spot = np.where(late[:, None], course.pos[np.arange(n), k], path[np.arange(n), k])
        gap = course.distance(spot[:, None], self.radius)
        begin, end = np.where(late, start - 0.02, start - 0.05)[:, None], (start + self.last + np.where(late, 0, 0.05))[:, None]
        return np.where((TIMES[1:] > begin) & (TIMES[:-1] < end), gap, 9.0)


class Crawler(Threat):
    """Eine sichtbare Wurzel bei pos, die mit pace m/s auf uns zukriecht. Ist sie auf reach heran, bricht sie 0,1 bis 0,2 s
    danach aus, sonst nach left Sekunden (auf 0,1 s genau), wo immer sie dann gerade ist. Gemessen an 45 Ausbruechen.
    since: erst in so vielen Sekunden schlaegt bei pos das Geschoss ein, aus dem sie wird."""
    pace, reach, stop, since = 10.0, 1.1, 0.9, 0.0

    def clear(self, course):
        n = len(course.pos)
        path, met, end = np.empty_like(course.pos), np.full(n, 9.0), max(self.left + 0.08, 0.03)
        path[:, 0] = self.pos[:2]
        for i in range(1, len(TIMES)):
            way = course.pos[:, i - 1] - path[:, i - 1]
            far = np.maximum(np.hypot(way[:, 0], way[:, 1]), 0.01)
            met = np.where((met > 8) & (far < self.reach) & (TIMES[i - 1] >= self.since), TIMES[i - 1], met)
            step = min(self.pace * min(max(TIMES[i] - self.since, 0.0), STEP), max(0.0, end - TIMES[i - 1]) * self.pace)
            path[:, i] = path[:, i - 1] + way * (np.clip(far - self.stop, 0, step) * (TIMES[i - 1] < met + 0.2) / far)[:, None]
        start, stop = np.minimum(met + 0.09, self.left - 0.12)[:, None], np.minimum(met + 0.2, end)[:, None] + 0.22
        return np.where((TIMES[1:] > start) & (TIMES[:-1] < stop), course.distance(path, self.radius), 9.0)


class Around(Threat):
    """Zuendet in left Sekunden um den Gegner (x, y) herum, ahead Meter vor ihm in unsere Richtung."""
    ahead, last = 0.0, 0.3

    def clear(self, course):
        if self.left > HORIZON:
            return None
        me = np.array((self.x, self.y))
        to = course.at(self.left) - me
        center = me + to / np.maximum(np.hypot(to[:, 0], to[:, 1]), 0.1)[:, None] * self.ahead
        return self.only(course.distance(center[:, None], self.radius), self.window(self.left - 0.02, self.left + self.last))


class Fan(Threat):
    """Viele Zonen nacheinander in festem Muster vor dem Gegner bei (x, y), ausgerichtet auf die Stelle, an der man fix Sekunden
    vor dem Beginn steht (angle = Richtung, falls sie schon feststeht). spots: (Sekunden nach der ersten, voraus, seitlich,
    Winkel), long: halbe Laenge.
    loose: liegt stattdessen immer gleich um die Stelle herum, an der man fix Sekunden vor dem Beginn stand (place = schon bekannt)."""
    fix, angle, long, loose, place = 0.15, None, 0.0, False, None

    def clear(self, course):
        if self.left > HORIZON:
            return None
        me = np.array((self.x, self.y))
        if self.loose:
            me, to = np.asarray(self.place)[None] if self.place else course.at(self.left - self.fix), np.array([(1.0, 0.0)])
        elif self.angle is None:
            to = course.at(self.left - self.fix) - me
            to = to / np.maximum(np.hypot(to[:, 0], to[:, 1]), 0.1)[:, None]
        else:
            to = np.array([(math.cos(self.angle), math.sin(self.angle))])
        side = np.stack((-to[:, 1], to[:, 0]), 1)
        clear = None
        for after, ahead, beside, turned in self.spots:
            start = self.left + after
            if start < HORIZON and start + self.last > 0:
                half = (to * math.cos(turned) + side * math.sin(turned)) * self.long
                near = self.only(course.distance((me + to * ahead + side * beside)[:, None], self.radius, (half[:, :1], half[:, 1:])),
                                 self.window(start - 0.02, start + self.last))
                clear = near if clear is None else np.minimum(clear, near)
        return clear


class Swing(Threat):
    """Ein Gegner bei (x, y) mit Blickrichtung angle, der selbst zuschlaegt und dabei auf uns zulaeuft. speeds, turns: Tempo zu
    jedem der TIMES und um das Wievielfache des Winkels zu uns er sich pro Sekunde dreht. hits: (left, last, Radius, so weit vor
    ihm, so weit links von ihm, so hoch muss man springen, um darueber zu kommen, Bahn = None oder (Sekunden je Schritt, Stellen)).
    drift: laeuft zu jedem der TIMES um so viel neben seiner Blickrichtung. stick: rennt immer genau auf uns zu und nicht
    durch uns hindurch, sondern bleibt so dicht an uns haengen, auch waehrend einer Rolle."""
    hard, drift, stick, body, solid = 0.1, None, 0.0, 0.0, False

    def barred(self, course, path):
        """Durch einen Gegner, der steht oder nur langsam vorrueckt, kommt niemand hindurch: Dort endet auch jede Rolle, und wir
        stehen direkt vor ihm. Schnelle Stuermer (ab 15 m/s) rennen meist durch uns durch, ausser denen, die solid sind.
        body: ab diesem Abstand."""
        if not self.body or course.jump is not None:
            return course
        away = course.pos - path
        near = np.hypot(away[..., 0], away[..., 1])
        held = (near < self.body) & (near[:, :1] > self.body) & (self.solid | (np.asarray(self.speeds)[:len(TIMES)] < 15))
        if not (some := held.any(1)).any():
            return course
        first = np.where(some, held.argmax(1), len(TIMES) - 1)
        stop = np.take_along_axis(course.pos, first[:, None, None], 1)
        new = Course.__new__(Course)
        new.__dict__.update(course.__dict__)
        new.pos = np.where((np.arange(len(TIMES)) >= first[:, None])[..., None], stop, course.pos)
        return new

    # Wer weiter als away (Bogenmass) an uns vorbei ist, lenkt meist gar nicht mehr nach (41 von 51 Attacken), die uebrigen mit back je Sekunde
    away, back = 1.9, 0.0
    glue = 0.0  # so lange klebt er noch genau an uns, auch waehrend einer Rolle, und bleibt dann stehen

    def track(self, course, end):
        """Je Weg: wo der Gegner zu jedem der TIMES ist und wohin er schaut."""
        count = len(course.pos)
        path, ways = np.zeros(course.pos.shape), np.zeros(course.pos.shape)
        spot, angle = np.repeat([[float(self.x), float(self.y)]], count, 0), np.full(count, float(self.angle))
        for i in range(end):
            ahead = np.stack((np.cos(angle), np.sin(angle)), 1)
            path[:, i], ways[:, i] = spot, ahead
            to = course.pos[:, i] - spot
            if self.drift is not None:
                way = angle + self.drift[i]
                ahead = np.stack((np.cos(way), np.sin(way)), 1)
                to = np.stack((to[:, 0] * math.cos(self.drift[i]) + to[:, 1] * math.sin(self.drift[i]),
                               to[:, 1] * math.cos(self.drift[i]) - to[:, 0] * math.sin(self.drift[i])), 1)
            off = np.mod(np.arctan2(to[:, 1], to[:, 0]) - angle + math.pi, 2 * math.pi) - math.pi
            bend = off * min(1.0, self.turns[i] * STEP)
            if self.speeds[i] > 6:
                bend = np.where(np.abs(off) > self.away, np.sign(off) * self.back * STEP, bend)
            before, angle, spot = spot, angle + bend, spot + ahead * self.speeds[i] * STEP
            if self.stick and i + 1 < len(TIMES):
                way = course.pos[:, i + 1] - before
                far = np.maximum(np.hypot(*way.T), 0.01)
                spot = before + way * (np.clip(far - self.stick, 0, self.speeds[i] * STEP) / far)[:, None]
                angle = np.arctan2(way[:, 1], way[:, 0])
            if self.glue > (i + 1) * STEP and i + 1 < len(TIMES):
                spot, angle = course.pos[:, i + 1].copy(), np.full(count, float(self.angle))
        return path, ways

    def clear(self, course):
        count = len(course.pos)
        end = min(len(TIMES), int(max(left + last for left, last, *_ in self.hits) / STEP) + 3)
        path, ways = self.track(course, end)
        course = self.barred(course, path) if end > 2 else course
        side, clear = np.stack((-ways[..., 1], ways[..., 0]), -1), np.full((count, len(TIMES) - 1), 9.0)
        for left, last, radius, ahead, beside, top, trail in self.hits:
            if trail:  # die Kralle bleibt nicht, wo sie anfaengt
                step, spots = trail
                since = (TIMES - left) / step
                ahead, beside = (np.interp(since, np.arange(len(spots)), [s[i] for s in spots])[:, None] for i in (0, 1))
            active = self.window(left - 0.02, left + last)
            active[end - 1:] = False
            if course.height is not None:
                active = active & (np.minimum(course.height[:, :-1], course.height[:, 1:]) < top + 0.1)
            clear = np.minimum(clear, self.only(course.distance(path + ways * ahead + side * beside, radius), active))
        return clear


class Shot(Threat):
    """Wird in left Sekunden bei (x, y) dorthin abgefeuert, wo wir dann stehen. long = halbe Laenge des Geschosses, tall =
    halbe Hoehe, falls es flach genug zum Darueberspringen ist"""
    long, tall = 0.0, None

    def clear(self, course):
        if self.left > HORIZON:
            return None
        me = np.array((self.x, self.y))
        to = course.at(self.left) - me
        to = to / np.maximum(np.hypot(to[:, 0], to[:, 1]), 0.1)[:, None]
        flown = np.maximum(TIMES - self.left, 0) * self.speed
        clear = [course.distance(me + to[:, None] * (flown + ahead)[None, :, None], self.radius)
                 for ahead in ((-self.long, 0, self.long) if self.long else (0,))]
        active = TIMES[1:] > self.left
        if course.height is not None and self.tall is not None:  # zielt auf die Hoehe, in der wir beim Abfeuern sind
            aim = course.height[:, min(int(max(self.left, 0) / STEP), len(TIMES) - 1)][:, None]
            level = aim * flown / max(math.hypot(self.x, self.y), 0.5) - course.height
            near = np.abs(level) - self.tall - TALL < 0.15
            active = active & (near[:, 1:] | near[:, :-1])
        return self.only(np.minimum.reduce(clear), active)


class Beam(Threat):
    """Strahl, der am Gegner haengt und sich traege zum Spieler mitdreht. angle, width, length, follow, left

    Er reicht von start bis length Meter vor dem Gegner und liegt shift Meter weiter links als dessen Mitte.
    spray: springt zufaellig um so viel (Bogenmass) hin und her, dann ist der ganze Faecher gefaehrlich.
    early: so schnell dreht er sich mit, solange er noch nicht schiesst.
    turns: schwenkt stattdessen von selbst, um so viel bis zu jedem der TIMES. last = so lange noch.
    top: so hoch muss man springen, um darueber zu kommen, (direkt am Gegner, mehr je Meter)."""
    spray = start = shift = 0.0
    turns, top, last, early, seen = None, None, 99.0, 0.0, False

    def clear(self, course):
        if self.left > HORIZON:
            return None
        rel = course.pos - np.array((self.x, self.y))
        bearing = np.arctan2(rel[..., 1], rel[..., 0])
        angle = np.empty_like(bearing)
        angle[:, 0] = now = np.full(len(bearing), self.angle)
        keep = min(1.0, self.follow * STEP)
        if self.turns is not None:
            angle[:] = self.angle + self.turns
        for i in range(1, len(TIMES) if self.turns is None else 0):
            part = min(1.0, max(self.early, self.follow) * STEP) if TIMES[i] <= self.left else keep
            now = now + (np.mod(bearing[:, i - 1] - now + math.pi, 2 * math.pi) - math.pi) * part
            angle[:, i] = now
        c, s = np.cos(angle), np.sin(angle)
        along, side = rel[..., 0] * c + rel[..., 1] * s, rel[..., 1] * c - rel[..., 0] * s
        side = side - self.shift
        away = (course.unit[..., 1] * c[:, :-1] - course.unit[..., 0] * s[:, :-1]) * np.sign(side[:, :-1])
        lean = course.lean * np.where(away > 0, BACK * away, -FRONT * away)
        past = np.maximum(np.maximum(self.start - along, along - self.length), 0)  # so weit hinter oder vor dem Strahl
        gap = np.hypot(past, side) - self.width - self.spray * np.clip(along, 0, self.length)
        swept = self.sweeps(rel[:, :-1], angle[:, :-1], angle[:, 1:], rel[:, 1:])
        if course.jump is not None:  # davor strich er vielleicht ueber die alte Stelle, danach ueber die neue
            j = course.jump
            swept[:, j] = self.sweeps(rel[:, j], angle[:, j], angle[:, j + 1]) | self.sweeps(rel[:, j + 1], angle[:, j], angle[:, j + 1])
        if course.height is not None and self.top:
            over = course.height > self.top[0] + self.top[1] * along
            gap, swept = np.where(over, 9.0, gap), swept & ~(over[:, :-1] & over[:, 1:])
        gap = np.minimum(gap[:, :-1], gap[:, 1:])
        return self.only(np.where(swept, np.minimum(gap, -self.width), gap) - BODY - lean, self.window(self.left - 0.02, self.left + self.last))

    def sweeps(self, rel, before, after, then=None):
        """Streicht er dabei ueber diese Stelle (oder die Figur, die inzwischen bei then ist) hinweg? Weit draussen ist er so schnell,
        dass er am Anfang noch vor ihr ist und am Ende schon hinter ihr."""
        then = rel if then is None else then
        ahead = [r[..., 0] * np.cos(a) + r[..., 1] * np.sin(a) for r, a in ((rel, before), (then, after))]
        side = [r[..., 1] * np.cos(a) - r[..., 0] * np.sin(a) - self.shift for r, a in ((rel, before), (then, after))]
        reach = (ahead[0] > self.start) & (ahead[1] > self.start) & (np.maximum(*ahead) < self.length + 1)
        return reach & (side[0] * side[1] < 0)


GRAZE, NEAR = 15.0, 0.5        # knapp daneben kostet bis zu so viel, ab so vielen Metern Abstand nichts mehr
MISS = 0.6                     # so weit muss ein Verfolger an einer Rolle vorbeifliegen, damit man sich darauf verlassen kann
FADING = 3.0                   # so viel kostet jede Beruehrung in den letzten beiden Zeitabschnitten des Schutzes
RISING = 1.5                   # und im ersten: kommt der Befehl ein Bild spaeter an, trifft es noch
WILD = 0.9                     # an schnellen Stuermern nach dem Schutz um so viel weiter vorbei, so ungenau ist ihre Bahn bekannt
ASTRAY = 0.35                  # beim Teleport zaehlt so ein Stuermer schon als Treffer, wenn er uns nur so knapp verfehlen wuerde
SHAKE = 5.0                    # so viel kostet jeder Verfolger, der danach noch hinter uns her ist
SOON, LATER = 14.0, 5.0        # so viel kostet ein Treffer, der sofort kommt, und einer erst in 1,3 s


def rate(course, threats, spare=None):
    """(Kosten je Weg, erster Treffer je Weg). Jeder Angriff, der trifft, kostet 20 bis 36, knapp daneben bis 15.
    spare: fuer Teleports. Auch wer so knapp verfehlt wird, gilt als getroffen. Was erst spaeter trifft, zaehlt dafuer kaum, dann
    springt er eben noch einmal, statt vor lauter Weglaufen immer weiter vom Ausgangspunkt abzukommen."""
    leap, near = spare is not None, np.full(len(course.pos), 9.0)
    spare = spare or 0.0
    count = len(course.pos)
    cost, first = np.zeros(count), np.full(count, 9.0)
    hunters = [t for t in threats if (getattr(t, "force", 0) > 0 or getattr(t, "bend", 0) > 0) and t.left <= HORIZON]
    if hunters:
        chase(course, hunters)
    for threat in threats:
        clear = threat.clear(course)
        threat.first = np.full(count, 9.0)
        if clear is None:
            continue
        clear, berth = clear - threat.hard - spare, NEAR
        dash = min(max((max(threat.speeds[:16]) - 6) / 20, 0), 1) if isinstance(threat, Swing) else 0  # so schnell stuermt er heran
        if leap:
            clear = clear - ASTRAY * dash
        elif course.shield is not None:
            berth += WILD * dash
        if course.shield is not None and not threat.pierce:
            if not leap:  # beruehrt es uns noch kurz vor dem Ende des Schutzes, trifft es in Wirklichkeit oft gerade danach
                ends = course.shield & ~np.concatenate((course.shield[..., 2:], np.zeros_like(course.shield[..., :2])), -1)
                cost += FADING * threat.weight * ((clear < 0) & ends).sum(1)
                starts = course.shield & ~np.concatenate((np.zeros_like(course.shield[..., :1]), course.shield[..., :-1]), -1)
                cost += RISING * threat.weight * ((clear < 0) & starts).sum(1)
            clear = np.where(course.shield, 9.0, clear)
        hit = clear < 0
        some = hit.any(1)
        when = np.where(some, hit.argmax(1) * STEP, 9.0)
        near = np.minimum(near, clear.min(1))
        if leap:
            cost += 4 * threat.weight * (threat.weight < 1) * some
        else:
            cost += threat.weight * (some * (SOON - (SOON - LATER) * np.minimum(when, HORIZON) / HORIZON) + 3 * hit.mean(1)
                                     + GRAZE * np.clip(1 - clear.min(1) / berth, 0, 1) ** 2
                                     + 4 * np.clip(-clear[:, -1] / 3, 0, 1))  # steckt man am Ende noch tief drin?
            if getattr(threat, "limit", 0):  # lenkt immer noch nach: weglaufen schiebt es nur auf, nah vorbeilassen schuettelt es ab
                cost += SHAKE * threat.weight * (threat.hunting & ~some)
        if threat.weight == 1 and not threat.tired:  # nur echte Treffer sind eine Rolle wert
            threat.first = when
            first = np.minimum(first, when)
    if leap:
        cost += np.where(first < 9, 8 - 4 * np.minimum(first, HORIZON), 0) + 4 * np.clip(1 - near / NEAR, 0, 1) ** 2
    return cost, first
