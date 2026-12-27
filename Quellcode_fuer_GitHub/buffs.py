"""Essens-Buffs fuer die Pals in der Basis, ohne dass jemand etwas isst.

Am Pal steht nur, welches Gericht er zuletzt gegessen hat und wie viele Sekunden es noch wirkt. Die Wirkung schlaegt das Spiel bei jeder
Benutzung neu in DT_StatusEffectFood nach, und es zaehlt die Sekunden selbst herunter (gemessen: eine alle 1,5 s, ein Buff haelt also laenger
als angegeben). Name und Zeit zu schreiben genuegt, genau das macht auch das Essen. Beides landet im Spielstand.
Ein Pal hat einen Platz fuer ein Gericht (mit bis zu zwei Wirkungen) und einen eigenen fuer "satt". Ein neues Gericht verdraengt das alte."""
from features import Feature
from game import TrainerError

TABLE, PARAMETER, FULL = "DT_StatusEffectFood", "PalIndividualCharacterParameter", "FullStomachKeep"
MEAL = "FoodWithStatusEffect", "Tiemr_FoodWithStatusEffect"          # der Schreibfehler steht so im Spiel
SATED = "FoodWithFullStomachKeep", "Tiemr_FoodWithFullStomachKeep"
KINDS = {"WorkSpeed": "Arbeitstempo +{} %", "Attack": "Angriff +{} %", "Defense": "Verteidigung +{} %", "SANResist": "{} % weniger Stress",
         "HungerResist": "{} % weniger Hunger", "Exp_Increase": "Erfahrung +{} %", "ExplosionResist": "{} % weniger Schaden durch Explosionen",
         "LeanBackAndKnockbackInvalid": "Nicht umzuwerfen", FULL: "Wird nicht hungrig"}
LONGEST = 24 * 60  # Minuten


def dishes(g):
    """{ID: (Sekunden, {Wirkung: Wert})} aller Gerichte ohne Nebenwirkung. Heiltraenke fehlen, die heilen nur ein paar HP pro Sekunde."""
    ue, names, out = g.ue, g._enum("EPalFoodStatusEffectType"), {}
    for dish, row in g.table(TABLE).items():
        at = lambda name: g.field(TABLE, row, name)
        effects = {names.get(ue.u8(at(f"EffectType{i}"))): ue.i32(at(f"EffectValue{i}")) for i in (1, 2)}
        effects.pop("None", None)
        seconds = ue.i32(at("EffectTime"))
        if seconds > 0 and effects and all(kind in KINDS and value > 0 for kind, value in effects.items()):
            out[dish] = seconds, effects
    return out


def describe(effects):
    return ", ".join(KINDS[kind].format(value) for kind, value in effects.items())


def buffs(g):
    """[(Anzeige, ID)] fuer eine Auswahlliste. Gerichte, die ein anderes in jeder Wirkung mindestens erreicht, fehlen."""
    known, best = dishes(g), {}
    for dish, (_, effects) in known.items():
        beaten = lambda other: all(other.get(kind, 0) >= value for kind, value in effects.items())
        if not any(beaten(other) and (other != effects or name in best) for name, (_, other) in known.items() if name != dish):
            best[dish] = effects
    title = lambda dish: g.words("DT_ItemNameText_Common", f"ITEM_NAME_{dish}")
    return sorted((describe(effects) + (f" ({title(dish)})" if title(dish) else ""), dish) for dish, effects in best.items())


def strongest(g, kind):
    """(ID, Sekunden) des Gerichts, das diese Wirkung am staerksten hat, bei Gleichstand das mit der besseren zweiten."""
    found = [(effects[kind], sum(effects.values()), dish, seconds) for dish, (seconds, effects) in dishes(g).items() if kind in effects]
    if not found:
        raise TrainerError("Kein Gericht im Spiel hat diese Wirkung")
    return max(found)[2:]


def workers(g):
    """Daten aller Pals, die gerade einen Arbeiterplatz haben. Der Platz am Pal selbst taugt nicht, der ist manchmal veraltet."""
    ue, ids = g.ue, set()
    for _, box in g.base_camps():
        for slot in ue.items(ue.off(box, "SlotArray")):
            handle = ue.ptr(ue.off(slot, "Handle")) if ue.alive(slot) else 0
            if ue.alive(handle):
                ids.add(ue.read(ue.off(handle, "ID", "InstanceId"), 16))
    return [par for par in g.live(PARAMETER) if g.pal_id(par) in ids]


def state(g, par, place=MEAL):
    """(Gericht, restliche Sekunden)"""
    name, timer = (g.ue.off(par, "SaveParameter", field) for field in place)
    return g.ue.fname(name), g.ue.i32(timer)


def put(g, par, dish, seconds, place=MEAL):
    if g.ue.alive(par):
        name, timer = (g.ue.off(par, "SaveParameter", field) for field in place)
        g.ue.write(name, g.inv.fname(dish))
        g.ue.w_i32(timer, seconds)


def give(g, p, buff, minuten):
    """Gibt allen Lager-Pals einmal den Buff, buff ist eine ID aus buffs()."""
    known = dishes(g)
    if buff not in known:
        raise TrainerError("Diesen Buff gibt es nicht")
    if not 1 <= minuten <= LONGEST:
        raise TrainerError(f"Die Dauer muss zwischen 1 und {LONGEST} Minuten liegen")
    pals = workers(g)
    if not pals:
        raise TrainerError("In deiner Basis arbeitet gerade kein Pal")
    effects = known[buff][1]
    for par in pals:
        put(g, par, buff, round(minuten * 60), SATED if FULL in effects else MEAL)
    return f"{len(pals)} Lager-Pals für mindestens {minuten} Minuten: {describe(effects)}"


class Feast(Feature):
    """Fuellt nur bis zur normalen Dauer des Gerichts nach. Stuerzt der Trainer ab, hoert der Buff also von selbst auf."""
    key, label = "feast", "Buff wie nach dem Essen"
    hint = "Deine Lager-Pals haben dauernd die Wirkung des besten Gerichts, ohne es zu essen. Es geht immer nur eine"
    CHOICES = (("Aus", None), ("Arbeit", "WorkSpeed"), ("Angriff", "Attack"), ("Abwehr", "Defense"), ("Genügsam", "SANResist"),
               ("Erfahrung", "Exp_Increase"))
    interval, thread, scale = 5, "slow", None

    def __init__(self):
        self.given = {}  # {Pal: (eindeutige ID, Gericht, Sekunden)}

    def tick(self, g, p):
        dish, seconds = strongest(g, self.scale)
        for par in workers(g):
            name, left = state(g, par)
            if name != dish or left < seconds / 2:
                put(g, par, dish, seconds)
            self.given[par] = g.pal_id(par), dish, seconds

    def off(self, g, p):
        """Was laenger wirkt, kommt aus give() und bleibt."""
        for par, (pid, dish, seconds) in self.given.items():
            if g.ue.alive(par) and g.ue.isa(par, PARAMETER) and g.pal_id(par) == pid:
                name, left = state(g, par)
                if name == dish and left <= seconds:
                    put(g, par, "None", 0)
        self.given = {}
