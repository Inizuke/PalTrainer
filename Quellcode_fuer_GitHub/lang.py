"""Sprache der Oberflaeche: Deutsch oder Englisch.

Der deutsche Text im Code ist zugleich der Schluessel, die englische Fassung steht in english.json. Uebersetzt wird erst beim Anzeigen
(widgets.py), alles andere arbeitet immer mit dem deutschen Text: Stufen, Seitennamen, Profile, Gemerktes.

Ein Schluessel mit {} ist ein Muster fuer zusammengesetzte Meldungen, "{} Pals entfernt" passt auf "3 Pals entfernt". {#} passt nur auf
Zahlen. In der Uebersetzung steht dann
    {}          das Eingesetzte, unveraendert: Namen von Pals, Gegenstaenden, Bauplaenen ...
    {t}         das Eingesetzte ist selbst ein Text des Trainers und wird auch uebersetzt
    {n}         das Eingesetzte enthaelt Zahlen: 1,5 wird 1.5
    {2} {2t}    das zweite Eingesetzte, wenn sich die Reihenfolge aendert
    {1:pal|pals}  Einzahl oder Mehrzahl, je nach dem ersten Eingesetzten
Heisst ein Knopf anders als die gleichnamige Seite, gibt es dafuer den Schluessel "[Knopf] Reiten".
"""
import ctypes
import re
from functools import lru_cache

from paths import HERE, load

NAMES = {"Deutsch": "de", "English": "en"}
SLOT = re.compile(r"\{(\d?)([tn]?)(?::([^{}|]*)\|([^{}|]*))?\}")
now = "de"
GLUE = "{}: {}", "{} ({}, {})", "{} ({})", "{}, {}", "{} und {}"
unknown = None   # Pruefung: eine Menge, in der alles ohne Uebersetzung landet


class Name(str):
    """Name aus dem Spiel oder vom Spieler. Er bleibt, wie er ist, auch wenn ein Text des Trainers zufaellig genauso heisst."""


def use(code):
    """Stellt die Sprache ein. Ohne gueltige Wahl gilt Deutsch auf einem deutschen Windows, sonst Englisch."""
    global now
    now = code if code in NAMES.values() else "de" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 7 else "en"


def tr(text, context=""):
    """Der Text in der eingestellten Sprache. context = wo er steht, falls es dafuer eine eigene Uebersetzung gibt."""
    if now == "de" or type(text) is not str:
        return text
    return book()[0].get(f"[{context}] {text}") or english(text)


@lru_cache(1)
def book():
    """(Feste Texte, Muster mit festem Anfang, uebrige Muster), jeweils die mit dem meisten festen Text zuerst. Ganz am Ende kommen die,
    die nur etwas verbinden, in der Reihenfolge von GLUE."""
    texts = load(HERE / "english.json", {})
    order = lambda k: (k in GLUE and GLUE.index(k) + 1, -len(re.sub(r"\{#?\}", "", k)))
    keys = sorted((k for k in texts if "{" in k), key=order)
    return texts, *([(pattern(k), texts[k]) for k in keys if k.startswith("{") == loose] for loose in (False, True))


def pattern(key):
    return re.compile("".join({"{}": "(.*?)", "{#}": r"(\d+(?:[.,]\d+)?)"}.get(part) or re.escape(part) for part in re.split(r"(\{#?\})", key)), re.S)


def numbers(text):
    return re.sub(r"(?<=\d) %", "%", re.sub(r"(?<=\d),(?=\d)", ".", text))


@lru_cache(4000)
def english(text):
    found = find(text)
    if found is None and unknown is not None and re.search(r"[^\W\d_]{2}", text):
        unknown.add(text)
    return numbers(text) if found is None else found


def find(text):
    texts, firm, loose = book()
    if text in texts and "{" not in text:
        return texts[text]
    done = match(text, firm)
    if done is None:
        head, _, rest = text.partition(": ")   # "Schalter: Meldung"
        said = find(rest) if rest and head in texts else None
        done = match(text, loose) if said is None else f"{texts[head]}: {said}"
    return done


def match(text, patterns):
    for key, goal in patterns:
        hit = key.fullmatch(text)
        if hit:
            return fill(goal, hit.groups())
    return None


def fill(goal, values):
    turn = iter(range(len(values)))

    def put(slot):
        at, kind, one, many = slot.groups()
        value = values[int(at) - 1 if at else next(turn)]
        if one is not None:
            return one if value == "1" else many
        return english(value) if kind == "t" else numbers(value) if kind == "n" else value
    return SLOT.sub(put, goal)
