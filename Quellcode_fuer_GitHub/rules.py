"""Spielregeln: Das Spiel hat ein einziges Objekt mit fast 700 Zahlen (PalGameSetting), die es bei jeder Benutzung neu liest.

Die unveraenderten Werte stehen in der Vorlage derselben Klasse. Deshalb stimmt das Zurueckstellen auch dann, wenn der Trainer
einmal abgestuerzt ist. In den Spielstand kommt davon nichts."""
import struct

from buffs import workers
from dodge import Radar
from features import Feature

KIND = {"IntProperty": "<i", "FloatProperty": "<f", "BoolProperty": "<B"}
HOLDER, ORIGINAL = "PalGameSetting", "Default__BP_PalGameSetting_C"
NEEDS = "CharacterRankUpRequiredNumMap"  # Tabelle: Stern -> so viele gleiche Pals


class Rule(Feature):
    """fixed: Regel -> fester Wert. times: Regel -> Faktor. Hat der Schalter Stufen, gilt fuer die Regeln in steps deren Wert (scale),
    und die Regeln in rates werden damit malgenommen."""
    interval, scale = 1, None
    fixed, times, steps, rates = {}, {}, (), ()

    def entry(self, g, name):
        """(Adresse des benutzten Werts, Schreibweise, urspruenglicher Wert)"""
        ue, used = g.ue, g.single(HOLDER)
        home = getattr(g, "rule_home", 0)
        if not home or ue.name(home) != ORIGINAL:
            home = g.rule_home = ue.find_object(ORIGINAL)
        offset, field = ue.props(ue.cls(used))[name]
        kind = KIND[ue.fname(ue.ptr(field + 8))]
        return used + offset, kind, struct.unpack(kind, ue.read(home + offset, struct.calcsize(kind)))[0]

    def goals(self, g):
        names = {*self.fixed, *self.times, *self.steps, *self.rates}
        for name in names:
            address, kind, usual = self.entry(g, name)
            value = self.fixed.get(name)
            if value is None:
                value = usual * self.times[name] if name in self.times else self.scale if name in self.steps else usual * self.scale
            yield address, kind, usual, value

    def tick(self, g, p):
        for address, kind, _, value in self.goals(g):
            self.put(g, address, kind, value)

    def off(self, g, p):
        for name in {*self.fixed, *self.times, *self.steps, *self.rates}:
            address, kind, usual = self.entry(g, name)
            self.put(g, address, kind, usual)

    @staticmethod
    def put(g, address, kind, value):
        raw = struct.pack(kind, value if kind == "<f" else int(value))
        if g.ue.read(address, len(raw)) != raw:
            g.ue.write(address, raw)


# ---------------------------------------------------------------- Pals
class Lucky(Rule):
    key, label, hint = "lucky", "Glückspals", "So oft sind neu auftauchende Pals leuchtend und größer"
    steps, CHOICES = ("RarePal_AppearanceProbability",), (("Normal", None), ("1 %", 1), ("10 %", 10), ("Immer", 100))


class Predators(Rule):
    key, label, hint = "predators", "Raubpals", "So oft taucht statt eines wilden Pals ein starkes, wütendes auf"
    steps, CHOICES = ("PredatorPal_AppearanceProbability",), (("Normal", None), ("Nie", 0), ("25 %", 25), ("Immer", 100))


class Hatchling(Rule):
    key, label, hint = "hatchlevel", "Schlüpfen auf Level", "Gilt für jedes Ei, das du ab jetzt öffnest"
    steps, CHOICES = ("BuildObj_HatchedPalCharacterLevel",), (("Normal", None), ("20", 20), ("40", 40), ("60", 60))


class Breeding(Rule):
    key, label, hint = "breeding", "Besondere Zucht", "Eier enthalten immer Alphas, und Mutationen sind viel häufiger"
    fixed = {"Combi_BossPalRate": 1.0, "Combi_MutationRate": 1.0}


class Condense(Rule):
    key, label, hint = "condense", "Verdichten mit einem Pal", "Jeder Stern kostet nur einen gleichen Pal"
    fixed = {"CharacterRankUpRequiredNumDefault": 1}

    def table(self, ue, holder):
        """[(Adresse der Anzahl, Stern, Anzahl)]"""
        at = holder + ue.props(ue.cls(holder))[NEEDS][0]
        data, count = struct.unpack("<Qi", ue.read(at, 12))
        raw = ue.read(data, 16 * count) if data and 0 < count < 20 else b""
        return [(data + 16 * i + 4, *struct.unpack_from("<2i", raw, 16 * i)) for i in range(len(raw) // 16)]

    def tick(self, g, p):
        super().tick(g, p)
        for address, _, count in self.table(g.ue, g.single(HOLDER)):
            if count > 1:
                g.ue.write(address, struct.pack("<i", 1))

    def off(self, g, p):
        super().off(g, p)
        usual = {star: count for _, star, count in self.table(g.ue, g.rule_home)}
        for address, star, _ in self.table(g.ue, g.single(HOLDER)):
            if star in usual:
                g.ue.write(address, struct.pack("<i", usual[star]))


class Stacking(Rule):
    key, label, hint = "stacking", "Partnerfähigkeiten stapeln", "Mehrere gleiche Pals im Team verstärken sich"
    fixed = {"bIsStackablePartnerSkillBySameTribe": 1}


class Eager(Rule):
    key, label, hint = "eager", "Pals ohne Pause", "Angriffe laden dreimal so schnell, Zurückrufen und Rufen geht sofort"
    fixed, times = {"ReturnOtomoPalCoolTime": 0.0}, {"OtomoWazaCoolDownSpeedRate": 3}


class Trust(Rule):
    key, label, hint = "trust", "Vertrauen", "Wie schnell Pals dir im Team, im Lager und beim Streicheln vertrauen"
    rates = ("FriendshipPoint_AutoIncrementOtomo", "FriendshipPoint_AutoIncrementActiveOtomo", "FriendshipPoint_AutoIncrementWorker",
             "FriendshipPoint_Petting", "FriendshipPoint_SleepOnSide")
    CHOICES = (("Normal", None), ("×5", 5), ("×20", 20), ("×100", 100))


class Clinic(Rule):
    key, label, hint = "clinic", "Sofort wieder fit", "Besiegte und kranke Pals erholen sich in der Box in Sekunden"
    fixed = {"PalBoxReviveTime": 0.1, "PalBoxTimePeriodRecoverySick": 5}


# ---------------------------------------------------------------- Lager
class Diligent(Rule):
    key, label, hint = "diligent", "Fleißige Pals", "Niemand faulenzt, randaliert, überfrisst sich oder wird krank"
    fixed = {"BaseCampWorkerEventTriggerProbability": 0.0}


class Crops(Rule):
    key, label, hint = "crops", "Felder", "So schnell wächst, was du angepflanzt hast"
    rates, CHOICES = ("FarmCropGrowupSpeedBySec",), (("Normal", None), ("×3", 3), ("×10", 10), ("×100", 100))


class Haul(Rule):
    """Die Regel WorkTransportingSpeedRate aendert am Tragen nichts (gemessen). Das Tempo steht an jedem Pal, das normale in der Tabelle."""
    key, label, hint = "haul", "Flinke Träger", "Lager-Pals laufen beim Tragen dreimal so schnell"
    fixed = {"WorkTransportingDelayTimeDropItem": 0.1}
    interval, thread, SPEED, speeds = 5, "slow", 3, None

    def hurry(self, g, times):
        ue = g.ue
        if not self.speeds:
            table = "DT_PalMonsterParameter"
            self.speeds = {species.lower(): ue.i32(g.field(table, row, "TransportSpeed")) for species, row in g.table(table).items()}
        for par in workers(g):
            usual = self.speeds.get(ue.fname(ue.off(par, "SaveParameter", "CharacterID")).lower())
            actor = ue.ptr(ue.off(par, "IndividualActor"))
            legs = ue.ptr(ue.off(actor, "CharacterMovement")) if usual and ue.alive(actor) else 0
            if ue.alive(legs):
                self.put(g, ue.off(legs, "TransportSpeed_Default"), "<f", usual * times)

    def tick(self, g, p):
        super().tick(g, p)
        self.hurry(g, self.SPEED)

    def off(self, g, p):
        super().off(g, p)
        self.hurry(g, 1)


class CampSize(Rule):
    """Die Regel gilt fuer neue Basen. Jede vorhandene hat ihre eigene Groesse, und die steht im Spielstand: off() laesst sie, wie sie ist.
    scale = Radius in cm."""
    key, label, hint = "campsize", "Größe der Basis", "So weit reicht sie um die Palbox. Der blaue Ring im Spiel zeigt es"
    interval, thread, steps, radar = 2, "slow", ("BaseCampAreaRange",), None
    LOW, HIGH, STEP = 35, 150, 5  # Meter, 35 ist normal

    def camps(self, g):
        """Adressen der Groesse aller Basen."""
        ue = g.ue
        if not self.radar or self.radar.ue is not ue:
            self.radar = Radar(ue, "PalBaseCampModel", "PalBuildObject")
        self.radar.scan()
        return [ue.off(m, "AreaRange") for m in self.radar.found["PalBaseCampModel"] if ue.isa(m, "PalBaseCampModel") and ue.alive(m)]

    def sizes(self, g):
        """Groesse jeder Basis in Metern."""
        return [g.ue.f32(at) / 100 for at in self.camps(g)]

    def rings(self, g):
        """Die Zylinder, mit denen das Spiel beim Bauen zeigt, wie weit die Basis reicht. Es laesst sie immer bei 35 m."""
        ue = g.ue
        for box in self.radar.found["PalBuildObject"] if self.radar else ():
            if ue.isa(box, "PalBuildObject") and "AreaRange" in ue.props(ue.cls(box)) and ue.alive(box) and not ue.is_template(box):
                yield from (c for c in (ue.ptr(ue.off(box, name)) for name in ("AreaRange", "AreaRange1")) if c)

    def tick(self, g, p):
        super().tick(g, p)
        for at in self.camps(g):
            self.put(g, at, "<f", self.scale)
        for k, ring in enumerate(self.rings(g)):
            size = self.scale / 50 + k % 2 / 100              # das Mesh ist 1 m breit, der zweite liegt knapp ausserhalb des ersten
            x, y, z = struct.unpack("<3d", g.ue.read(g.ue.off(ring, "RelativeScale3D"), 24))
            if abs(x - size) > 0.001:
                g.inv.call(ring, "SetRelativeScale3D", NewScale3D=struct.pack("<3d", size, size, z))


class NightShift(Rule):
    key, label, hint = "nightshift", "Nachtschicht", "Lager-Pals schlafen nicht. Für die Spielregeln ist dann immer Tag, dunkel wird es trotzdem"
    fixed = {"NightStartHour": 24, "NightEndHour": 0, "DarkPalSleepStartHour": 0, "DarkPalSleepEndHour": 0}


# ---------------------------------------------------------------- Spieler
class Healing(Rule):
    key, label, hint = "healing", "Heilung", "So schnell füllt sich deine Gesundheit von selbst"
    rates = ("AutoHPRegene_Percent_perSecond", "AutoHPRegene_Percent_perSecond_Sleeping")
    CHOICES = (("Normal", None), ("×5", 5), ("×20", 20))


class Shield(Rule):
    key, label, hint = "shield", "Schild lädt sofort", "Nach einem Treffer wartet dein Schild nur noch 1 statt 25 Sekunden und ist gleich voll"
    fixed = {"PlayerShield_RecoverStartTime": 1.0, "PlayerShield_RecoverPercentPerSecond": 100.0}


class Trade(Rule):
    key, label, hint = "trade", "Voller Verkaufspreis", "Händler zahlen den ganzen Wert statt nur ein Zehntel"
    fixed = {"SellItemRate": 1.0}


class Points(Rule):
    key, label, hint = "points", "Punkte pro Level", "Status- und Technologiepunkte bei jedem Aufstieg"
    rates, CHOICES = ("StatusPointPerLevel", "technologyPointPerLevel"), (("Normal", None), ("×2", 2), ("×5", 5))


class Refill(Rule):
    key, label, hint = "refill", "Ausdauer lädt schneller", "Für alle, die lieber mit normaler Ausdauer spielen"
    rates, CHOICES = ("StaminaRecover_PercentPerSecond",), (("Normal", None), ("×2", 2), ("×5", 5))


class Swift(Rule):
    key, label, hint = "swift", "Rolle ohne Pause", "Du kannst sofort wieder rollen statt erst nach 0,7 Sekunden"
    fixed = {"StepCooldownTime": 0.0}


class NoHold(Rule):
    key, label, hint = "nohold", "Nichts gedrückt halten", "Schatzkarten, Käfige, Eier und Munitionswahl reagieren sofort"
    fixed = {"LongPressInterval": 0.05, "LongPressInterval_EnemyCampCage": 0.05, "LongPressInterval_StartRaidBoss": 0.3,
             "LongPressInterval_ChangeBullet": 0.05, "LongPressInterval_GetHatchedPal": 0.05, "LongPressInterval_TreasureMapPoint": 0.05}


# ---------------------------------------------------------------- Treffer
class Weakspot(Rule):
    key, label, hint = "weakspot", "Schwachstellen", "Schaden bei Kopftreffern. Passt gut zum Aimbot"
    rates, CHOICES = ("DamageRate_WealPoint",), (("Normal", None), ("×2", 2), ("×4", 4))


class Sneak(Rule):
    key, label, hint = "sneak", "Schleichangriff von überall", "Auch von vorn zählt ein Treffer als Angriff aus dem Hinterhalt"
    fixed = {"SneakAttackBackJudgeAngle_Degree": 360.0}


class Punch(Rule):
    key, label, hint = "punch", "Wucht", "Treffer werfen Gegner leichter um und weiter weg"
    fixed, times = {"KnockBack_MaxHpPercent": 5}, {"KnockBack_Power": 2.5}


class Stun(Rule):
    key, label, hint = "stun", "Betäubung", "So lange bleiben betäubte Gegner liegen"
    rates, CHOICES = ("StunTime",), (("Normal", None), ("×3", 3), ("×10", 10))


# ---------------------------------------------------------------- Welt
class Camps(Rule):
    key, label, hint = "camps", "Gegnerlager kommen schnell wieder", "Geräumte Lager füllen sich dreißigmal so schnell"
    fixed = {"EnemyCampRespawnCoolTime": 1.0}


class Surgery(Rule):
    key, label, hint = "surgery", "Operationen ohne Limit", "Der Arzt operiert bis zu 99-mal am Tag"
    fixed = {"DoctorMaxSurgiCountInDay": 99}


class Builder(Rule):
    key, label, hint = "builder", "Freier bauen", "Dreimal so weit weg, am Hang, höher und ohne Boden unter dem Fundament"
    fixed = {"BuildSimulationLeanAngleMax": 89.0, "BuildSimulationFoundationFloatingAllowance": 100000.0}
    times = {"BuilderModeInstallableRange": 3, "PaintBuildModeInstallableRange": 3, "BuildingMaxZ": 5}


class Hurl(Rule):
    key, label, hint = "hurl", "Weitwurf", "Hochgehobene Pals fliegen beim Werfen sehr viel weiter"
    times = {"LiftupCharacterThrownVelocityScalar": 6}


PAL_RULES = (Lucky, Predators, Hatchling, Breeding, Condense, Stacking, Eager, Trust, Clinic)
BASE_RULES = (CampSize, Diligent, NightShift, Crops, Haul)
PLAYER_RULES = (Healing, Shield, Trade, Points, Hurl, Refill, Swift, NoHold)
HIT_RULES = (Weakspot, Sneak, Punch, Stun)
WORLD_RULES = (Camps, Surgery, Builder)
RULES = PAL_RULES + BASE_RULES + PLAYER_RULES + HIT_RULES + WORLD_RULES
