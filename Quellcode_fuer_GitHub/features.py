"""Grundklasse aller Schalter und die Schalter fuer Spieler, Waffen, Pals, Lager und Welt."""
import struct
import time

from invoker import CallError, ZeroAfterTick

FLAG = "LaserAimSocketName"  # irgendein vorhandener FName, unter dem unsere Werte laufen
taken = set()   # Figuren, die gerade in einer Show mitmachen: Niemand sonst darf an ihnen drehen


class Feature:
    key = label = hint = ""
    interval = 0.5   # Sekunden zwischen zwei tick()
    thread = "main"  # "slow": durchsucht alle Objekte, "fast": muss in Millisekunden reagieren

    def on(self, g, p):
        """Einmal beim Einschalten und nach jedem Respawn/Weltwechsel."""

    def tick(self, g, p):
        """Regelmaessig, solange der Schalter an ist."""

    def off(self, g, p):
        """Zustand des Spiels wiederherstellen."""


class GodMode(Feature):
    key, label, hint, interval = "god", "Unverwundbar", "Kein Schaden durch Monster, Stürze, Gift oder Ertrinken", 0.1

    def on(self, g, p):
        self.checked = 0

    def tick(self, g, p):
        ue = g.ue
        if not ue.u8(ue.off(p.comp, "bIsEnableMuteki")):
            g.inv.call(p.comp, "SetMuteki", flagName=FLAG, IsEnable=1)
        ue.w_u8(ue.off(p.comp, "IsImmortality"), 1)
        if time.monotonic() - self.checked > 1:
            self.checked = time.monotonic()
            self.full = struct.unpack("<q", g.inv.call(p.par, "GetMaxHP_withBuff"))[0]
        # Hunger und Temperatur ziehen HP am Unverwundbar-Schalter vorbei ab, deshalb zusaetzlich heilen
        if 0 < ue.i64(p.save("Hp")) < self.full:
            ue.w_u8(ue.off(p.comp, "bIsHPFixed"), 0)  # wuerde die Heilung blockieren
            g.inv.call(p.par, "FullRecoveryHP")

    def off(self, g, p):
        g.inv.call(p.comp, "SetMuteki", flagName=FLAG, IsEnable=0)
        g.ue.w_u8(g.ue.off(p.comp, "IsImmortality"), 0)


class NoHunger(Feature):
    key, label, hint = "hunger", "Kein Hunger", "Sättigung bleibt voll, kein Hungerschaden"

    def tick(self, g, p):
        ue = g.ue
        food, top = ue.f32(p.save("FullStomach")), ue.f32(p.save("MaxFullStomach"))
        if ue.u8(p.save("HungerType")) or food < top - 1:
            # Das Spiel aktualisiert den Hunger-Status nur bei einer Aenderung ueber SetFullStomach
            ue.w_f32(p.save("FullStomach"), top - 0.3)
            g.inv.call(p.par, "SetFullStomach", NextValue=top)


class Stamina(Feature):
    key, label, hint = "stamina", "Unendlich Ausdauer", "Sprinten, Klettern und Gleiten ohne Limit"

    def tick(self, g, p):
        g.ue.w_u8(g.ue.off(p.comp, "bIsInfinitySP"), 1)

    def off(self, g, p):
        g.ue.w_u8(g.ue.off(p.comp, "bIsInfinitySP"), 0)


class Speed(Feature):
    key, label, hint, interval = "speed", "Tempo ×2", "Gehen, Sprinten und Schwimmen", 5

    def tick(self, g, p, value=2.0):
        g.inv.call(p.move, "SetWalkSpeedMultiplier", flagName=FLAG, Speed=value)
        g.inv.call(p.move, "SetSwimSpeedMultiplier", flagName=FLAG, Speed=value)

    def off(self, g, p):
        self.tick(g, p, 1.0)


class Jump(Feature):
    key, label, hint, interval = "jump", "Sprunghöhe ×2", "Doppelt so hoch springen", 5

    def tick(self, g, p, value=2 ** 0.5):  # Hoehe waechst mit dem Quadrat der Absprunggeschwindigkeit
        g.inv.call(p.move, "SetJumpZVelocityMultiplier", flagName=FLAG, Rate=value)

    def off(self, g, p):
        self.tick(g, p, 1.0)


class Comfort(Feature):
    key, label, hint, interval = "comfort", "Kälte- und Hitzeschutz", "Kein Frieren, kein Schwitzen, kein Frostrand im Bild", 0.1

    def on(self, g, p):
        self.level = 0
        self.body = g.ue.ptr(g.ue.off(p.pawn, "PalBodyTemperature"))
        g.inv.call(self.body, "RemoveHeatSource", UniqueName=FLAG)

    def tick(self, g, p):
        now = g.ue.i32(g.ue.off(self.body, "TemperatureInfo", "CurrentTemperature"))
        if now:  # unsichtbare Waermequelle (oder Kuehlung), die genau auf 0 ausgleicht
            self.level -= now
            g.inv.call(self.body, "RemoveHeatSource", UniqueName=FLAG)
            if self.level:
                g.inv.call(self.body, "AddHeatSource", UniqueName=FLAG, HeatLevel=self.level)

    def off(self, g, p):
        g.inv.call(g.ue.ptr(g.ue.off(p.pawn, "PalBodyTemperature")), "RemoveHeatSource", UniqueName=FLAG)


class Camera(Feature):
    key, label, hint, interval = "camera", "Kamera-Abstand", "Wie weit die Kamera hinter dir steht", 2
    CHOICES = (("Normal", 0), ("×1,5", 1.5), ("×2", 2.0), ("×3", 3.0))
    scale = 2.0

    def tick(self, g, p, scale=None):
        g.inv.call(g.ue.ptr(g.ue.off(p.pawn, "CameraBoom")), "SetCameraLengthScale", flagName=FLAG, Scale=scale or self.scale)

    def off(self, g, p):
        self.tick(g, p, 1.0)


class FieldOfView(Feature):
    key, label, hint, interval = "fov", "Sichtfeld", "Im Spiel ist bei 90° Schluss", 1
    CHOICES = (("Normal", None), ("100°", 100), ("110°", 110), ("120°", 120))
    LIMIT = 90
    normal = None

    def place(self, g):
        """(Adresse der Einstellung, Grundwert). Die Einstellung zaehlt nur, was ueber den Grundwert hinausgeht."""
        options = g.single("PalOptionSubsystem")
        return g.ue.off(options, "GraphicsSettings", "FOV"), g.ue.f32(g.ue.off(options, "BaseFov"))

    def tick(self, g, p):
        at, base = self.place(g)
        now = g.ue.f32(at)
        if base + now <= self.LIMIT:
            self.normal = now  # das hat der Spieler selbst eingestellt
        if abs(base + now - self.scale) > 0.01:
            g.ue.w_f32(at, self.scale - base)

    def off(self, g, p):
        at, base = self.place(g)
        if base + g.ue.f32(at) > self.LIMIT:  # so weit geht nur der Trainer
            g.ue.w_f32(at, self.LIMIT - base if self.normal is None else self.normal)


class Gravity(Feature):
    key, label, hint, interval = "gravity", "Schwerkraft", "Nur für dich. Im Kampf besser normal, das Ausweichen rechnet damit", 5
    CHOICES = (("Normal", None), ("Leicht", 0.6), ("Mond", 0.3), ("Feder", 0.12))
    scale = 1.0

    def tick(self, g, p, value=None):
        g.inv.call(p.move, "SetGravityZMultiplier", flagName=FLAG, Rate=value or self.scale)

    def off(self, g, p):
        self.tick(g, p, 1.0)


class Climb(Feature):
    key, label, hint, interval = "climb", "Klettern ×3", "Du kommst dreimal so schnell die Wand hoch", 1
    NORMAL = 125.0

    def tick(self, g, p, value=NORMAL * 3):
        g.ue.w_f32(g.ue.off(p.move, "ClimbMaxSpeed"), value)

    def off(self, g, p):
        self.tick(g, p, self.NORMAL)


class Ammo(Feature):
    key, label, hint, interval = "ammo", "Unendlich Munition", "Magazin bleibt voll (Waffe einmal normal laden)", 0.01

    def __init__(self):
        self.loaded = set()

    def on(self, g, p):
        self.loaded.clear()

    def tick(self, g, p):
        ue = g.ue
        weapon, data = g.held_weapon(p)
        if not data or not ue.isa(data, "PalDynamicWeaponItemDataBase"):
            return
        size = max(ue.i32(ue.off(data, "MaxMagazineSize")) or 0,
                   ue.i32(ue.off(ue.ptr(ue.off(weapon, "ownWeaponStaticData")), "MagazineSize")) or 0)
        bullets = ue.off(data, "RemainingBullets")
        if not 0 < size < 10000:
            return
        # Nur Waffen auffuellen, die schon einmal geladen waren. InMagazineBulletItemId taugt dafuer nicht:
        # Beim Sturmgewehr steht dort auch mit vollem Magazin "None".
        if data not in self.loaded:
            if (ue.i32(bullets) or 0) <= 0:
                return
            self.loaded.add(data)
        # Hinter dem echten Wert liegen zwei lokale Vorhersagen (int + "gesetzt"-Byte), die Vorrang haben
        guess = [data + ue.layout.hidden(n) for n in ("bullets_now", "bullets_later")]
        for addr, used in ((bullets, 1), *((a, ue.u8(a + 4)) for a in guess)):
            if used and ue.i32(addr) < size:
                ue.w_i32(addr, size)


class FastReload(Feature):
    key, label, hint, interval = "reload", "Schnelles Nachladen", "Nachladen läuft 4× so schnell", 0.02
    RATE = 4.0
    weapon = 0

    def tick(self, g, p):
        ue = g.ue
        if ue.u8(ue.off(p.shooter, "bIsReloading")):
            weapon, _ = g.held_weapon(p)
            if weapon and weapon != self.weapon:
                g.inv.call(p.anim, "Montage_SetPlayRate", Montage=0, NewPlayRate=self.RATE)
                ue.w_f32(ue.off(weapon, "CustomTimeDilation"), self.RATE)
                self.weapon = weapon
        elif self.weapon:
            self.off(g, p)

    def off(self, g, p):
        if self.weapon and g.ue.alive(self.weapon):
            g.ue.w_f32(g.ue.off(self.weapon, "CustomTimeDilation"), 1.0)
        self.weapon = 0


class NoSpread(Feature):
    key, label, hint, interval = "spread", "Perfekte Genauigkeit", "Keine Streuung, kein Rückstoß", 0.1
    FIELDS = ("RecoilYawRange", "RecoilPitchTotalMax", "RecoilPowerRate")

    def __init__(self):
        self.saved = {}

    def on(self, g, p):
        off = lambda n: g.ue.off(p.shooter, n) - p.shooter
        ZeroAfterTick(g.ue, p.shooter, (off("CurrentBulletBlurRate"), off("RapidFireBlur")))

    def tick(self, g, p):
        ue = g.ue
        weapon, data = g.held_weapon(p)
        if data and weapon not in self.saved:
            self.saved[weapon] = [ue.f32(ue.off(weapon, f)) for f in self.FIELDS]
            for f in self.FIELDS:   # nicht ganz 0: Dadurch teilen manche Waffen, der Blick stuerzt dann auf den Boden
                ue.w_f32(ue.off(weapon, f), 0.001)

    def off(self, g, p):
        ZeroAfterTick.remove(g.ue, p.shooter)
        for weapon, values in self.saved.items():
            if g.ue.alive(weapon) and g.ue.isa(weapon, "PalWeaponBase"):
                for f, v in zip(self.FIELDS, values):
                    g.ue.w_f32(g.ue.off(weapon, f), v)
        self.saved = {}


class Durability(Feature):
    key, label, hint, interval = "durability", "Unendliche Haltbarkeit", "Werkzeuge, Waffen und Rüstung im Inventar", 1
    SETTING, NORMAL = "EquipmentDurabilityBaseDecreaseValue", 1.0

    def tick(self, g, p):
        ue = g.ue
        ue.w_f32(ue.off(g.settings, self.SETTING), 0.0)
        for data in g.item_data(p):
            if "MaxDurability" in ue.props(ue.cls(data)):
                now, top = ue.off(data, "Durability"), ue.f32(ue.off(data, "MaxDurability"))
                if top and top > 0 and ue.f32(now) < top:
                    ue.w_f32(now, top)

    def off(self, g, p):
        g.ue.w_f32(g.ue.off(g.settings, self.SETTING), self.NORMAL)


class Catch(Feature):
    key, label, hint, interval = "catch", "100 % Fangrate", "Jede Sphäre sitzt (außer bei nicht fangbaren Bossen)", 1
    NORMAL = struct.pack("<3f", 0.444444, 0.333333, 0.222222)

    def tick(self, g, p, data=bytes(12)):
        array = g.ue.off(g.settings, "CaptureJudgeRateArray")
        if g.ue.i32(array + 8) != 3:
            raise CallError("Fang-Tabelle hat sich geändert")
        g.ue.write(g.ue.ptr(array), data)

    def off(self, g, p):
        self.tick(g, p, self.NORMAL)


class Sanity(Feature):
    key, label, hint, interval, thread = "sanity", "Zufriedene Lager-Pals", "SAN deiner Pals bleibt voll", 5, "slow"

    def tick(self, g, p):
        ue = g.ue
        for par in g.owned(p):
            value = ue.off(par, "SaveParameter", "SanityValue")
            if ue.f32(value) < 99:
                ue.w_f32(value, 100.0)


class NoDecay(Feature):
    key, label, hint, interval, thread = "decay", "Gebäude verfallen nicht", "Bauten verlieren mit der Zeit keine HP", 5, "slow"

    def __init__(self):
        self.saved = {}

    def tick(self, g, p):
        ue = g.ue
        for model in g.live("PalMapObjectModel"):
            rate = ue.off(model, "DeteriorationDamage")  # bei 0 ueberspringt das Spiel den Verfall ganz
            value = ue.f32(rate)
            if value and value > 0:
                self.saved[model] = value
                ue.w_f32(rate, 0.0)

    def off(self, g, p):
        for model, value in self.saved.items():
            if g.ue.alive(model) and g.ue.isa(model, "PalMapObjectModel"):
                g.ue.w_f32(g.ue.off(model, "DeteriorationDamage"), value)
        self.saved = {}


class FreezeWild(Feature):
    key, label, hint, interval, thread = "freeze", "Alle Wildpals einfrieren", "Pals im Umkreis von 80 m bleiben stehen", 1, "slow"

    def __init__(self):
        self.mine = set()

    def tick(self, g, p):
        for _, actor, _ in g.wild_actors(p, 80):
            if actor not in g.frozen | g.released:
                g.hold(actor, g.ue.ptr(g.ue.off(actor, "Controller")), True)
                self.mine.add(actor)

    def off(self, g, p):
        for actor in self.mine & g.frozen:
            controller = g.ue.ptr(g.ue.off(actor, "Controller")) if g.ue.alive(actor) and g.ue.isa(actor, "PalCharacter") else 0
            if controller:
                g.hold(actor, controller, False)
        g.frozen -= self.mine
        g.released.clear()
        self.mine = set()


class Rate(Feature):
    """Stufen fuer einen oder mehrere Zahlenwerte der Welt-Einstellungen, immer bezogen auf den eigenen Wert der Welt."""
    interval, fields, scale = 1, (), 1.0

    def tick(self, g, p):
        for name in self.fields:
            used, original = g.world_option(name)
            g.ue.w_f32(used, g.ue.f32(original) * self.scale)

    def off(self, g, p):
        for name in self.fields:
            used, original = g.world_option(name)
            g.ue.write(used, g.ue.read(original, 4))


class Experience(Rate):
    key, label, hint, fields = "exp", "Erfahrung", "EXP für dich und deine Pals", ("ExpRate",)
    CHOICES = (("Normal", None), ("×2", 2), ("×5", 5), ("×20", 20))


class Loot(Rate):
    key, label, hint, fields = "loot", "Beute", "Beim Abbauen und von besiegten Pals", ("CollectionDropRate", "EnemyDropItemRate")
    CHOICES = (("Normal", None), ("×2", 2), ("×3", 3), ("×5", 5))


class WorkRate(Rate):
    key, label, hint, fields = "work", "Arbeitstempo", "Herstellen und Bauen, du und deine Lager-Pals", ("WorkSpeedRate",)
    CHOICES = (("Normal", None), ("×2", 2), ("×5", 5), ("×20", 20))


class Weight(Feature):
    """Das Gewicht steht an jedem Gegenstand selbst, die Welt-Einstellung bleibt unberuehrt. Die Tabelle des Spiels hat die
    normalen Werte: so ist das Zurueckstellen auch dann richtig, wenn der Trainer einmal abgestuerzt ist."""
    key, label, interval, scale = "weight", "Gewicht der Gegenstände", 1, 1.0
    hint = "Ändert nur die Gegenstände selbst, die Welt-Einstellung bleibt wie sie ist"
    CHOICES = (("Normal", None), ("Halb", 0.5), ("Nichts", 0))
    applied = None

    def tick(self, g, p):
        state = p.inventory, self.scale
        if self.applied != state:
            self.write(g, self.scale)
            self.weigh(g, p)
            self.applied = state

    def off(self, g, p):
        self.write(g, 1)
        self.weigh(g, p)
        self.applied = None

    def write(self, g, scale):
        g.scale_items("Weight", scale)

    def weigh(self, g, p):
        """Das Spiel rechnet das Gewicht nur neu, wenn sich im Inventar etwas aendert."""
        helper = g.ue.ptr(g.ue.off(p.inventory, "InventoryMultiHelper"))
        g.inv.call(p.inventory, "OnUpdateInventoryContainer", Container=g.ue.items(g.ue.off(helper, "Containers"))[0])


class Hatching(Rate):
    key, label, hint, fields = "hatch", "Brutzeit der Eier", "Im Brutkasten", ("PalEggDefaultHatchingTime",)
    CHOICES = (("Normal", None), ("Halb", 0.5), ("Sofort", 0))


class SpawnRate(Rate):
    key, label, hint, fields = "spawn", "Menge wilder Pals", "Gilt für neu auftauchende Gruppen", ("PalSpawnNumRate",)
    CHOICES = (("Normal", None), ("×2", 2), ("×3", 3))


class Clock(Rate):
    key, label, hint, fields = "clock", "Tagesablauf", "Wie schnell Tag und Nacht vergehen", ("DayTimeSpeedRate", "NightTimeSpeedRate")
    CHOICES = (("Normal", None), ("Langsam", 0.3), ("Schnell", 5), ("Angehalten", 0))


class PalFood(Rate):
    key, label, hint, fields = "palfood", "Satte Pals", "Team und Lager-Pals werden nicht hungrig", ("PalStomachDecreaceRate",)
    scale = 0.0


class Hardship(Rate):
    key, label, hint, fields = "hardship", "Schaden an dir", "Zum Üben mit dem Ausweichen oder als Herausforderung", ("PlayerDamageRateDefense",)
    CHOICES = (("Normal", None), ("Halb", 0.5), ("×2", 2), ("×5", 5))


class Fresh(Feature):
    """Die Welt-Einstellung ItemCorruptionMultiplier liest das Spiel im laufenden Betrieb nicht. Es rechnet mit dem Wert
    am Gegenstand, und 0 heisst dort wie bei Holz oder Stein: verdirbt nie."""
    key, label, hint, interval = "fresh", "Essen verdirbt nicht", "In deinem Inventar und in Kisten", 1
    applied = None

    def tick(self, g, p):
        if self.applied != p.inventory:
            g.scale_items("CorruptionFactor", 0)
            self.applied = p.inventory

    def off(self, g, p):
        g.scale_items("CorruptionFactor", 1)
        self.applied = None


class Ranch(Rate):
    key, label, hint, fields = "ranch", "Farm-Pals", "So schnell legen sie auf der Farm Eier, Wolle und Milch ab", ("MonsterFarmActionSpeedRate",)
    CHOICES = (("Normal", None), ("×3", 3), ("×10", 10))


class Regrow(Rate):
    key, label, hint, fields = "regrow", "Nachwachsen", "So schnell kommen Bäume, Steine und Beeren wieder", ("CollectionObjectRespawnSpeedRate",)
    CHOICES = (("Normal", None), ("×3", 1 / 3), ("×10", 0.1))  # gemessen: der Wert ist die Wartezeit, 3 heisst dreimal so lange


class Deathless(Feature):
    key, label, hint, interval = "deathless", "Sterben kostet nichts", "Du behältst beim Tod alles, was du dabeihast", 1

    def tick(self, g, p):
        g.ue.w_u8(g.world_option("DeathPenalty")[0], 0)

    def off(self, g, p):
        used, original = g.world_option("DeathPenalty")
        g.ue.w_u8(used, g.ue.u8(original))


class NoRaid(Feature):
    key, label, hint, interval = "raid", "Keine Überfälle", "Feinde greifen dein Lager nicht mehr an", 1

    def tick(self, g, p):
        g.ue.w_u8(g.world_option("bEnableInvaderEnemy")[0], 0)

    def off(self, g, p):
        used, original = g.world_option("bEnableInvaderEnemy")
        g.ue.w_u8(used, g.ue.u8(original))
