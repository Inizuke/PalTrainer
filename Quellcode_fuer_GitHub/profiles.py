"""Profile fuer perfekte Pals: welche vier Eigenschaften zu welcher Aufgabe passen.

Namen sind die Zeilen aus DT_PassiveSkill_Main. Die ersten vier, die es im Spiel gibt, gelten, der Rest ist Reserve.
Stufen derselben Eigenschaft schliessen sich nicht aus, das Spiel zaehlt sie zusammen.
"""
ELEMENT = "*"  # Platzhalter: Verstaerker fuer das Element der Art

PROFILES = {
    "Kampf": "Viel Schaden, kurze Abklingzeiten, stärkt das Element des Pals",
    "Zäh": "Hält viel aus, heilt sich selbst, immun gegen Gift und Verbrennung",
    "Arbeit": "Für Farm und Basis: dreifaches Tempo, auch nachts, wird schneller gestresst",
    "Weide": "Nur für Pals, die auf die Weide können: 3 Arbeitslevel mehr, auch nachts",
    "Reiten": "Doppeltes Lauftempo und viel Ausdauer, wird schneller hungrig",
    "Helfer": "Stärkt dich selbst: Angriff, Verteidigung, Heilung und Ausdauer",
}

SKILLS = {
    # Angriff +30, +20 und +10 %, Element +30 %, Abklingzeit -30 %
    "Kampf": ("PAL_ALLAttack_up3", "Legend", ELEMENT, "CoolTimeReduction_Up_1", "PAL_ALLAttack_up2", "Rare"),
    # Verteidigung +30, +25 und +20 %, nicht umzuwerfen, heilt sich selbst. Sakralleib (+50 %) kostet 30 % Angriff
    "Zäh": ("Deffence_up3", "MutationPal_Mutant", "MutationPal_Immortal", "Legend", "Deffence_up2", "Rare"),
    # Arbeitstempo +75, +90 und +50 %, der Vampir schlaeft nachts nicht
    "Arbeit": ("CraftSpeed_up3", "WorldTree_CraftSpeed", "CraftSpeed_up2", "Vampire", "CraftSpeed_up1", "Rare"),
    "Weide": ("WorkSuitabilityAddRank_MonsterFarm_2", "WorkSuitabilityAddRank_MonsterFarm_1", "Vampire", "PAL_Sanity_Down_3",
              "PAL_FullStomach_Down_3", "PAL_Sanity_Down_2"),
    # Lauftempo +30, +50 und +20 %, Ausdauer +75 %
    "Reiten": ("MoveSpeed_up_3", "WorldTree_MoveSpeed", "Legend", "Stamina_Up_3", "MoveSpeed_up_2", "Stamina_Up_1"),
    # Die Anomalie heilt auch den Spieler um 50 % schneller, der Heilcoach nur um 5 %
    "Helfer": ("TrainerATK_UP_1", "TrainerDEF_UP_1", "MutationPal_Mutant", "PlayerSP_DecreaseRate_Passive",
               "AutoHPRegeneRate_Passive", "TrainerWorkSpeed_UP_1"),
}

# EPalElementType: Normal, Feuer, Wasser, Pflanze, Elektro, Eis, Erde, Finsternis, Drache
BOOST = {i: f"ElementBoost_{n}_2_PAL" for i, n in enumerate(("Normal", "Fire", "Aqua", "Leaf", "Thunder", "Ice", "Earth", "Dark", "Dragon"), 1)}
# Diese verstaerken gleich beide Elemente einer Art
DOUBLE = {(2, 5): "EternalFlame", (8, 9): "Invader", (1, 4): "Salvation", (6, 8): "Witch", (3, 6): "Nushi"}
USED = {s for skills in SKILLS.values() for s in skills if s != ELEMENT} | set(BOOST.values()) | set(DOUBLE.values())


def wishes(name, elements=()):
    """Eigenschaften eines Profils, die wichtigste zuerst. elements: Elemente der Art, das Hauptelement zuerst."""
    boost = [DOUBLE.get(tuple(sorted(elements)))] + [BOOST.get(e) for e in elements]
    best = next((b for b in boost if b), None)
    return [s for s in (best if s == ELEMENT else s for s in SKILLS[name]) if s]
