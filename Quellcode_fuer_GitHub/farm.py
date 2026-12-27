"""Entwirft eine Farm rund um die Palbox, so weit wie die Basis reicht. Kein Spielzugriff.

Alles liegt auf einem Raster von 4 x 4 m, das an der Palbox ausgerichtet ist: Strassen, Haeuser, Felder und Weiden. Das Spiel lehnt jedes Fundament
ab, das ein anderes ueberlappt, deshalb ist ein Weg nur so lueckenlos. Zuerst suchen sich die Strassen den Boden, der flach und frei genug ist, dann
stellen sich die Module (Hofhaus, Feld, Weide, Schlafscheune ...) mit der Vorderseite an eine Strasse.

Alles in Zentimetern, die Palbox steht bei (0, 0, 0) und schaut nach +x. Bauteile wie in shapes, nur darf die Drehung auch ein Quaternion sein:
Felder und Wegplatten liegen schraeg am Hang.
"""
import collections
import functools
import heapq
import itertools
import math
import random

import numpy as np

import shapes
from shapes import BACK, FRONT, LEFT, RIGHT, W, rect

WATER = "Wasser"
STEP = 200                          # Raster der Hoehenkarte
EDGE = 120                          # Abstand zum Rand der Basis
LIFT, TILE = 14, 14                 # so hoch liegt ein Hausboden oder eine Wegplatte ueber der hoechsten Stelle darunter
DROP = 280                          # so viel darf der Boden unter einem Haus abfallen
ROUGH = 120                         # so viel Unterschied hat der Boden unter einem Wegfeld hoechstens
LEAN, BUMP = 0.18, 40               # Steigung und Unebenheit, die ein Feld vertraegt
CLIFF = 90                          # Stufe zwischen zwei Messpunkten, ab der dort niemand mehr geht
AIR = {"Teich": 160}                # so viel mehr Platz als sein Kasten braucht ein Modul im Spiel
SHORE = 900                         # so weit vom Wasser bleiben Module
USUAL, WORKERS = 6000, 15           # Radius und Arbeiter fuer das Bild in der Oberflaeche, das von der Basis nichts weiss
SHARE = 0.5, 0.75, 1                # so viel vom Radius nutzt jede Groesse, mindestens aber LEAST
LEAST = 3300
LIMIT = 340, 850, 1450              # so viele Bauteile hoechstens
RINGS = 7, 18                   # Abstand der Ringstrassen von der Palbox, in Feldern
# Baustoffe: (Haeuser, Wege und Sockel, Gewaechshaus). Jede Farm haelt sich ueberall an ihre drei. Holz pflastert nur dort, wo die Haeuser aus Stein sind
STUFF = {"Holz": ("Holz", "Stein", "Glas"), "Stein": ("Stein", "Holz", "Glas"), "Metall": ("Metall", "Stein", "Glas"), "Glas": ("Glas", "Stein", "Holz"),
         "Japanisch": ("Japanisch", "Stein", "Glas"), "Zukunft": ("Zukunft", "Metall", "Glas"), "Antik": ("Antik", "Stein", "Glas")}
PALBOX = tuple(shapes.extent("PalBoxV2")[k] for k in (0, 1, 3, 4))
LEANING = ("FarmBlock", "MonsterFarm", "MedicalPalBed")
TURNS = (1, 0), (0, 1), (-1, 0), (0, -1)                 # dorthin zeigt +x eines Moduls bei 0, 90, 180, 270 Grad
# n, m: Felder in die Tiefe und in die Breite, das Feld (0, 0) liegt vorn. side: so viele Felder davon links neben dem Boden. floor: Felder des Bodens
Module = collections.namedtuple("Module", "name parts n m side floor beds glass")
Site = collections.namedtuple("Site", "module i j turn cells front level")       # (i, j): Feld der Farm, auf dem (0, 0) liegt. front: Felder vor der Tuer


# ---------------------------------------------------------------- Module
def cover(p, n, m):
    """Dach ueber n mal m Feldern. Auf dem Dachboden steht, von aussen unsichtbar, eine Wand unter der zweiten Reihe: Die faende sonst keinen Halt."""
    if n % 2:
        p.hip(0, 0, n, m, 2)
        beams = [(0, j, BACK) for j in range(1, m - 1)]
    elif m % 2:
        p.gable(0, 0, n, m, 2)
        beams = [(i, j, s) for j in range(1, m - 1) for i, s in ((0, BACK), (n - 1, FRONT))]
    else:
        p.gable(0, 0, n, m, 2, "x")
        beams = [(i, j, s) for i in range(1, n - 1) for j, s in ((0, RIGHT), (m - 1, LEFT))]
    for i, j, s in beams:
        p.edge("wall", i, j, s, 2)


def hall(p, n, m, spots, back=False):
    """Offene Halle, zwei Stockwerke hoch. Zwischen den Saeulen (spots) liegen mindestens zwoelf Meter."""
    area = rect(0, 0, n, m)
    p.floor(area)
    p.pillars(spots, 0, 2)
    p.floor(area, 2, "roof")
    if back:
        for j in range(m):
            for k in range(2):
                p.edge("window" if k or j % 2 else "wall", n - 1, j, BACK, k)
    cover(p, n, m)


def terrace(p):
    """Pflastert unter allem, was schon dasteht, eine Terrasse und rueckt es in deren Mitte."""
    boxes = np.array([around(q) for q in p.parts])
    (x0, y0), (x1, y1) = boxes.min(axis=0)[:2], boxes.max(axis=0)[2:]
    n, m = math.ceil((x1 - x0) / W), math.ceil((y1 - y0) / W)
    dx, dy = (n - 1) * W / 2 - (x0 + x1) / 2, (m - 1) * W / 2 - (y0 + y1) / 2
    p.parts = [(q[0], q[1] + dx, q[2] + dy, *q[3:]) for q in p.parts]
    p.floor(rect(0, 0, n, m))
    return n, m


def corners(n, m):
    return [(i, j) for i in (-0.5, n - 0.5) for j in (-0.5, m - 0.5)]


def outdoor_kitchen(p):
    """Kueche unter freiem Himmel, wo der Boden fuer ein Haus zu uneben ist."""
    p.put("Shelf_Cask_Wood", 260, -260, 0, 180)
    p.put("CookingStove", 260, -60, 0, 180)
    p.put("CoolerBox", 260, 60, 0, 180)
    p.put("HugeKitchen" if p.size else "Barrel_Wood", 260, 260 if p.size else 160, 0, 180)
    p.dining(-0.15, 0, 0, 0, 4, False)
    p.put("CoolerPalFoodBox", -90, 300, 0, 180)
    p.put("post", -90, -300, 0)


def outdoor_beds(p):
    """Betten im Freien, zwei Reihen mit dem Futter daneben."""
    row = (p.beds + 1) // 2
    for q in range(p.beds):
        p.put("MedicalPalBed_02", q // row * 230, (q % row - (row - 1) / 2) * 210, 0, 180)
    side = (row - 1) * 105 + 190
    p.put("PalFoodBox", 0, side, 0, 180)
    p.put("post", 0, -side, 0)
    p.put("bush", 230, side - 90 + reach_of(p.decor["bush"]), 0)


def farmhouse(p, deep):
    """Hofhaus: links die Stube mit Schlafboden, rechts die offene Kueche. Klein oder auf engem Raum (deep = 2) nur die Kueche."""
    if deep < 2:
        return outdoor_kitchen(p)
    if not p.size or deep < 3:
        hall(p, 3, 3, corners(3, 3))
        p.against("CookingStove", 1, 0, LEFT, 0, 70)
        p.against("CoolerBox", 1, 0, LEFT, 0, -70)
        p.against("Shelf_Cask_Wood", 2, 0, LEFT, 0)
        p.dining(2, 2, 0, 0, 4, False)
        p.item("CoolerPalFoodBox", 0, 0, 0, -90, -115)
        p.ceiling("lamp", 2, 2, 1)
        return
    n, house = deep, rect(0, 0, deep, 2)
    p.floor(rect(0, 0, n, 5))
    p.walls(house, 0, lambda i, j, s: "door" if (j, s) in ((1, FRONT),) or (i, j, s) == (1, 1, RIGHT) else "wall" if s == RIGHT else "window")
    p.walls(house, 1, lambda i, j, s: "wall" if s == RIGHT else "window")
    p.floor(house, 1, holes=[(1, 0)])
    p.stair(1, 0, FRONT, 0)
    p.edge("fence", 1, 0, RIGHT, 1)
    p.pillars([(-0.5, 4.5), (n - 0.5, 4.5)], 0, 2)
    p.floor(rect(0, 0, n, 5), 2, "roof")
    cover(p, n, 5)
    if n > 3:
        shapes.chimney(p, n - 0.5, -0.5, 4)
    # Kueche: Feuerstellen an der Hauswand, der Esstisch hinten, die Mitte bleibt frei
    p.against("HugeKitchen", n - 1, 2, LEFT, 0)
    p.against("CookingStove", 0, 2, LEFT, 0, 75)
    p.against("CoolerBox", 0, 2, LEFT, 0, -75)
    if n > 3:
        p.against("Shelf_Cask_Wood", 2, 2, LEFT, 0)
    p.dining(n - 1, 4, 0, 0, 4, False)
    p.item("CoolerPalFoodBox", 0, 4, 0, -90, 115)
    p.item("PalFoodBox", 0, 4, 0, 60, 115)
    p.ceiling("lamp", 0, 2, 1)                               # Lampen haengen nie ueber der Gasse, dort muessen grosse Pals durch
    p.ceiling("lamp", n - 1, 4, 1)
    # Stube
    p.against("shelf", n - 1, 1, BACK, 0)
    p.against("cabinet", n - 1, 0, LEFT, 0)
    p.against("chest", 0, 0, LEFT, 0)
    p.ceiling("lamp", 1, 1, 0)
    p.bedroom(n - 1, 0, BACK, 1)
    p.against("chest", n - 1, 1, BACK, 1)
    p.hang("torch", 0, 0.62, FRONT, 0, 200, outside=True)
    p.item("Barrel_Wood", 0, -1, 0, 40, 120)
    p.item("Box_Wood", 1, -1, 0, -60, 120)
    for i in range(2, n):
        p.item("bush", i, -1, 0, 0, 60)


def barn(p, deep):
    """Schlafscheune: vorne und hinten offen, die Betten an den Seiten, in der Mitte eine breite Gasse."""
    if deep < 2:
        return outdoor_beds(p)
    m, deep = (4, deep) if deep > 2 else (3, 3)
    hall(p, deep, m, corners(deep, m) + ([(1.5, -0.5), (1.5, m - 0.5)] if deep > 3 else []))
    right, end = m * W - W / 2, deep * W - W / 2 - 65        # MedicalPalBed_03 blieb im Spiel jedes Mal ohne Halt, deshalb nur die Strohbetten
    spans = [(65 - W / 2, end)] if deep < 4 else [(65 - W / 2, 1.5 * W - 65), (1.5 * W + 65, end)]     # an einer Saeule faende ein Bett keinen Platz
    rows = [a + 98 + q * 230 for a, b in spans for q in range(int((b - a - 196) // 230) + 1)]
    big = m > 3 and p.beds >= 8                             # ein grosses Lager fuer grosse Pals
    if big:
        p.put("MedicalPalBed_04", end - 213, -6, 0)
    files = [(0, x, y) for x in rows for y in (-97, right - 103)] + [(1, x, y) for x in rows for y in (120, right - 320) if m > 3]
    spots = [q for q in files if not (big and q[1] > end - 650 and q[2] < 200)]      # neben dem grossen Lager lehnt das Spiel auch 3,60 m Abstand noch ab
    for _, x, y in sorted(spots, key=lambda q: (q[0], -q[1]))[:p.beds - big]:       # erst die Plaetze am Rand
        p.put("MedicalPalBed_02", x, y, 0, 0 if y < right / 2 else 180)
    p.ceiling("lamp", 1, 0, 1)
    p.ceiling("lamp", 1, m - 1, 1)
    p.item("PalFoodBox", 0, m, 0, 0, -115)
    p.item("bush", deep - 1, m, 0, 0, -60)


def store(p, deep):
    """Lager: Truhen und Faesser an der Rueckwand, vorne und an den Seiten offen."""
    hall(p, 3, 3, corners(3, 3), p.size > 0)
    p.against("Shelf_Cask_Wood", 2, 0, BACK, 0)
    p.against("ItemChest_02", 2, 1, BACK, 0, -95)
    p.against("ItemChest_02", 2, 1, BACK, 0, 95)
    p.against("shelf", 2, 2, BACK, 0)
    p.item("Barrel_Wood", 0, 2, 0, 60, 130)
    p.ceiling("lamp", 2, 1, 1)
    if p.size:
        p.item("Box_Wood", 1, 2, 0, 100, 130)
        p.item("GuildChest", 1, 2, 0, -40, 130, 270)
        p.item("Barrel_Wood", 1, 3, 0, 0, -120)


def mill(p, deep):
    """Muehle und Silo neben der Kueche, der Brunnen dazwischen."""
    p.put("FlourMill", 0, 0, 0, 180)
    p.put("Silo", 0, 330, 0, 180)
    p.put("WellDecoration", 0, -330, 0, 180)
    for role, x, y in (("Barrel_Wood", 170, 330), ("Barrel_Wood", 170, 220), ("Box_Wood", 170, -265), ("post", -170, 190)):
        p.put(role, x, y, 0)
    terrace(p)


def bath(p, deep):
    """Badeplatz: vorne offen, hinten gruen."""
    if p.style == "Japanisch" and p.size and deep > 3:
        p.put("Spa3", 0, 0, 0, 180)
        back, wide = 420, (-330, 640)
        p.put("Shishiodoshi", 250, 690, 0, 180)
    else:
        pools = (0,) if not p.size or deep < 4 else (-240, 240)
        for y in pools:
            p.put("Spa", 0, y, 0, 180)
        back, wide = 290, (pools[0] - 300, pools[-1] + 230)
    green = "FurnitureTree03_Bamboo" if p.style == "Japanisch" else "bush"
    many = min(4, int((wide[1] - wide[0]) // (2 * reach_of(p.decor.get(green, green)) + 20)))
    for q in range(many):
        p.put(green, back, wide[0] + (wide[1] - wide[0]) * (q + 0.5) / many, 0, 90 * q)
    for y in wide:
        p.put("post", -100, y + (-60 if y < 0 else 60), 0)
    p.put("Bench_Wood", 60, wide[1] + 90, 0, 270)
    terrace(p)


def pasture(p, deep):
    """Weide mit Futterkiste, dazu ein Baum, der Schatten gibt."""
    p.put("MonsterFarm", 0, 0, 0, 180)
    p.put("PalFoodBox", -330, 610, 0)
    p.put("Barrel_Wood", -210, 600, 0)
    if p.size and deep > 3:
        p.put("tree", 250, 830, 0, 90 * p.rng.randrange(4))
    else:
        p.put("bush", 200, 620, 0)


def plots(p, rows, last, extras=True):
    """Beete Kante an Kante, vorne beginnend. Hinten steht last, dazu Blumen."""
    pitch = W if "Berries" in rows[0][0] else 1.5 * W
    wide = (len(rows[0]) - 1) * pitch / 2
    for i, row in enumerate(rows):
        for j, crop in enumerate(row):
            p.put("FarmBlockV2_" + crop, i * pitch, j * pitch - wide, 0)
    x = (len(rows) - 0.5) * pitch + 70
    if wide and extras:
        p.put("FlowerBed", x + 24, -wide, 0, 180)
    for q in range(3 * extras):
        p.put("YakushimaSunflower", x, wide + 60 - 70 * q, 0, 180)
    if last:
        p.put(last, x, 0, 0, 90)


def berries(p, deep):
    plots(p, [["Berries"] * 3] * (3 if deep > 3 else 2) if deep > 1 else [["Berries"] * 2], "Barrel_Wood" if deep > 1 else None)


def wheat(p, deep):
    """Weizenfeld. Ist es eng, wachsen Tomaten und Salat gleich mit darauf."""
    plots(p, [["wheet"] * 2] * 2 if deep > 3 else [["wheet", "tomato"], ["Lettuce", "wheet"]][:2 if deep > 2 else 1] if deep > 1 else [["wheet"]],
          "Box_Wood" if deep > 1 else None)


def vegetables(p, deep):
    """Kuechengarten: bis zu vier Sorten. Auf grossen Farmen steht er in einem Gewaechshaus, das vorn und hinten offen ist."""
    beds = ["tomato", "Lettuce", "Carrot", "Onion", "Potato"]
    p.rng.shuffle(beds)
    if p.size == 2 and deep > 3:
        hall(p, 4, 4, corners(4, 4) + [(1.5, -0.5), (1.5, 3.5)])
        for i, k in itertools.product(range(4), range(2)):
            p.edge("window", i, 0, LEFT, k)
            p.edge("window", i, 3, RIGHT, k)
        for q, crop in enumerate(beds[:4]):
            p.put("FarmBlockV2_" + crop, 270 + q // 2 * 600, 300 + q % 2 * 600, 0)
        p.put("PalFoodBox", -110, 1290, 0)
        p.put("Barrel_Wood", -120, -120, 0)
        return
    plots(p, [beds[:2], beds[2:4]] if p.size and deep > 2 else [beds[:2]], None)


def orchard(p, deep):
    """Obstgarten: Baeume auf Luecke, dazwischen eine Bank."""
    wide = max(map(abs, itertools.chain(*(shapes.extent(p.decor["tree"])[k:k + 2] for k in (0, 3)))))
    pitch = 2 * wide + 40
    for q in range(5):
        p.put("tree", q % 2 * pitch, (q - 2) * pitch * 0.56, 0, 90 * p.rng.randrange(4))
    p.put("Bench_Wood", -wide - 60, 0, 0, 180)
    p.put("Box_Wood", -wide - 70, 190, 0, 20)


def pond(p, deep):
    p.put("FishingPond1", 0, 0, 0, 180)
    for q, (x, y) in enumerate(((490, -250), (500, 0), (490, 250), (60, -480))):
        p.put("bush", x, y, 0, 90 * q)
    p.put("Bench_Wood", 0, 440, 0, 270)
    p.put("post", -190, 450, 0)


def rest(p, deep):
    """Rastplatz: Brunnen, Baenke und ein Baum."""
    p.put("Fountain" if p.style != "Holz" else "well", 0, 0, 0, 180)
    for y in (-270, 270):
        p.put("Bench_Wood", 0, y, 0, 90 if y < 0 else 270)
        p.put("post", -170, y, 0)
    if p.style == "Japanisch":
        p.put("JapaneseUmbrella", 60, 480, 0)
    n, m = terrace(p)
    p.put("tree", (n - 0.5) * W + 300, (m - 1) * W / 2, 0, 90 * p.rng.randrange(4))


def flowers(p, deep):
    """Blumengarten: Beete im Kreis um eine Laterne."""
    p.put("post", 0, 0, 0)
    for q in range(6):
        a = math.tau * (q + 0.5) / 6
        p.put("FlowerBed", 290 * math.cos(a), 290 * math.sin(a), 0, math.degrees(a))


KINDS = {"Hof": farmhouse, "Schlaf": barn, "Lager": store, "Mühle": mill, "Bad": bath, "Weide": pasture, "Beeren": berries, "Weizen": wheat,
         "Gemüse": vegetables, "Obst": orchard, "Teich": pond, "Rast": rest, "Blumen": flowers}
VILLAGE = "Hof", "Beeren", "Weizen", "Schlaf", "Gemüse", "Mühle", "Weide", "Bad", "Lager"           # das steht dicht an der Palbox, das Wichtigste zuerst
OUTSIDE = ("Weizen", "Obst", "Beeren", "Gemüse", "Rast", "Weide", "Teich", "Blumen", "Weizen", "Obst", "Bad", "Beeren", "Rast", "Weide", "Obst", "Lager")
ENDLESS = "Obst", "Blumen", "Rast"                       # die machen keine Arbeit, davon darf es mehr geben


WORDS = {"Hof": "die Küche", "Schlaf": "die Betten", "Beeren": "die Beeren", "Weizen": "den Weizen", "Gemüse": "das Gemüse", "Weide": "die Weide",
         "Bad": "das Bad", "Lager": "das Lager", "Mühle": "die Mühle"}
TINY = "Hof", "Schlaf", "Beeren", "Weizen"               # die gibt es notfalls auch ohne Haus oder mit ein, zwei Beeten
WEIGHT = {"Hof": 9, "Beeren": 7, "Weizen": 7, "Schlaf": 7, "Gemüse": 4, "Weide": 4, "Mühle": 3, "Bad": 3, "Lager": 3}


def most(workers, size):
    """So viele Module jeder Art versorgt die Belegschaft hoechstens."""
    crews = max(1, workers / 15)
    return {"Beeren": round((1, 2, 3)[size] * crews), "Weizen": round((1, 2, 3)[size] * crews), "Gemüse": round((1, 1, 2)[size] * crews),
            "Weide": round((1, 2, 3)[size] * crews), "Teich": size, "Bad": 1 + size // 2, "Lager": 1 + size // 2, "Mühle": 1, "Hof": 1,
            "Rast": 1 + 2 * size, "Blumen": 1 + 2 * size, "Obst": 3 + 4 * size}


# ---------------------------------------------------------------- Rechnen
def reach(radius, size):
    """So weit von der Palbox darf etwas stehen."""
    return min(radius, max(LEAST + EDGE, radius * SHARE[size])) - EDGE


def points(radius, size):
    """[(x, y)]: Stellen, an denen die Hoehe des Bodens gebraucht wird."""
    far = reach(radius, shapes.SIZES.index(size)) + STEP
    n = int(far // STEP) + 1
    return [(i * STEP, j * STEP) for i in range(-n, n + 1) for j in range(-n, n + 1) if math.hypot(i, j) * STEP <= far]


def around(part):
    """(x0, y0, x1, y1) eines Bauteils samt Drehung."""
    role, x, y, _, yaw = part[:5]
    box = shapes.extent(role)
    if shapes.structural(role):
        wide, thick = (30, 30) if "pillar" in role else (W / 2, 20) if role in shapes.WALLS + ("fence",) else (215, 215)
        box = -thick, -wide, 0, thick, wide, 0
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    xs, ys = zip(*((x + u * c - v * s, y + u * s + v * c) for u in (box[0], box[3]) for v in (box[1], box[4])))
    return min(xs), min(ys), max(xs), max(ys)


def move(points, x, y, yaw):
    """Aus dem Modul in die Farm."""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    points = np.asarray(points, float)
    return np.column_stack((x + points[:, 0] * c - points[:, 1] * s, y + points[:, 0] * s + points[:, 1] * c))


def distance(points, x, y, yaw, box):
    """Abstand vieler Punkte zu einem gedrehten Rechteck, innen 0."""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    dx, dy = points[..., 0] - x, points[..., 1] - y
    u, v = dx * c + dy * s, dy * c - dx * s
    return np.hypot(np.maximum(np.maximum(box[0] - u, u - box[2]), 0), np.maximum(np.maximum(box[1] - v, v - box[3]), 0))


def outline(box, x, y, yaw):
    return move([(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])], x, y, yaw)


def lean(yaw, gx, gy):
    """Drehung um yaw, dann so gekippt, dass es auf einem Boden mit der Steigung (gx, gy) flach aufliegt."""
    slope = math.hypot(gx, gy)
    if slope < 0.004:
        return yaw % 360
    a, half = math.atan(slope) / 2, math.radians(yaw) / 2
    ax, ay, aw, bz, bw = gy / slope * math.sin(a), -gx / slope * math.sin(a), math.cos(a), math.sin(half), math.cos(half)
    return ax * bw + ay * bz, ay * bw - ax * bz, aw * bz, aw * bw


# ---------------------------------------------------------------- Anordnung
class Farm:
    """radius in cm. ground wie von shapes.tidy, None ist eine Ebene. Ein Feld (i, j) hat seine Mitte bei (i * W, j * W), in den Tabellen
    steht es bei [i + n, j + n]."""

    def __init__(self, radius, size, style, seed=None, ground=None, workers=WORKERS):
        self.size, self.style, self.rng, self.workers, self.flat = size, style, random.Random(seed), workers, ground is None
        self.ground, self.reach = ground or {}, reach(radius, size)
        self.fine = int(self.reach // STEP) + 2
        side = 2 * self.fine + 1
        self.high, self.bad, wet = np.zeros((side, side)), np.zeros((side, side), bool), np.zeros((side, side), bool)
        if ground is not None:
            self.high[:], self.bad[:] = np.nan, True
            for (x, y), (z, kind) in ground.items():
                i, j = round(x / STEP) + self.fine, round(y / STEP) + self.fine
                if 0 <= i < side and 0 <= j < side:
                    wet[i, j] = kind == WATER
                    if z is not None:
                        self.high[i, j], self.bad[i, j] = z, kind != ""
            for _ in range(3):                               # am Rand von Unbekanntem gilt die Hoehe der Nachbarn, damit sich dort noch mitteln laesst
                gaps = np.argwhere(np.isnan(self.high))
                near = [self.high[max(i - 1, 0):i + 2, max(j - 1, 0):j + 2] for i, j in gaps]
                for (i, j), level in zip(gaps, [q[~np.isnan(q)].mean() if not np.isnan(q).all() else np.nan for q in near]):
                    self.high[i, j] = level
            for axis in (0, 1):                              # eine Abbruchkante ist ein Hindernis, kein Hang
                edge = np.abs(np.diff(self.high, axis=axis)) > CLIFF
                self.bad |= np.pad(edge, [(0, axis == 0), (0, axis == 1)]) | np.pad(edge, [(axis == 0, 0), (axis == 1, 0)])
        line = (np.arange(side) - self.fine) * STEP
        self.spots = np.stack(np.meshgrid(line, line, indexing="ij"), -1).astype(float)
        self.made = {}
        self.wet = wet
        self.fields(widen(wet, SHORE) if wet.any() else wet)
        self.clean()

    def fields(self, shore):
        """Fasst die Messpunkte zu Feldern zusammen: worauf ein Weg liegen kann (go) und worauf ein Modul (free)."""
        self.n = n = int(self.reach // W)
        side = 2 * n + 1
        at = np.clip(2 * (np.arange(side) - n)[:, None] + (-1, 0, 1) + self.fine, 0, 2 * self.fine)       # Messpunkte jedes Felds
        take = lambda table: table[at[:, None, :, None], at[None, :, None, :]].reshape(side, side, 9)
        self.low, self.top = take(self.high).min(axis=2), take(self.high).max(axis=2)
        cells = np.abs(np.arange(side) - n) * W + W / 2
        inside = np.hypot(cells[:, None], cells[None, :]) <= self.reach
        inside[n - 1:n + 1, n - 1:n + 2] = False             # die Palbox
        self.green = inside & ~take(self.bad).any(axis=2)    # frei von allem, was schon da ist
        with np.errstate(invalid="ignore"):
            self.go = self.green & (self.top - self.low <= ROUGH)
        self.free = self.green & ~take(shore).any(axis=2)

    def clean(self):
        side = 2 * self.n + 1
        self.street, self.taken = np.zeros((side, side), bool), np.zeros((side, side), bool)
        self.sites, self.small, self.stones, self.lanes, self.paved, self.wedges, self.count = [], [], set(), set(), {}, {}, 0

    def height(self, points):
        """Bodenhoehe, zwischen den Messpunkten gemittelt."""
        q = np.clip(np.asarray(points, float) / STEP + self.fine, 0, 2 * self.fine - 1e-6)
        i, j = q[:, 0].astype(int), q[:, 1].astype(int)
        u, v, h = q[:, 0] - i, q[:, 1] - j, self.high
        return (h[i, j] * (1 - u) + h[i + 1, j] * u) * (1 - v) + (h[i, j + 1] * (1 - u) + h[i + 1, j + 1] * u) * v

    def has(self, table, i, j):
        return abs(i) <= self.n and abs(j) <= self.n and bool(table[i + self.n, j + self.n])

    # ---------- Strassen ----------
    def plan(self):
        """[(Punkte, breit?)]: Strassen, wie sie auf ebenem Boden laegen. Die ersten fuehren von der Palbox weg."""
        n, rng, out = self.n, self.rng, []
        rings = [r for k, r in enumerate(RINGS) if r + 6 <= n and k < self.size]
        if not rings:                                        # wenig Platz: eine Dorfstrasse, dazu ein oder zwei Gassen
            shift, one, two, far = rng.choice((1, 2, 3)), rng.choice((-1, 1)), rng.randrange(4), min(n - 3, 10)
            out = [([(1, 0), (shift, 0), (shift, far)], False), ([(shift, 0), (shift, -far - 1)], False)]
            for lane in range(two):                          # die Gassen fuehren links oder rechts an der Palbox vorbei nach hinten, oder nach vorn
                at = (one * rng.randrange(2, 5) - (one < 0), -one * rng.randrange(2, 5) - (one > 0), one * 2)[lane]
                out.append(([(shift, at), (far if lane == 2 else -far, at)], False))
            return out
        out.append(([(1, 0), (rings[0], 0)], True))
        for a, b in ((0, 1), (-1, 0), (0, -1)):
            out.append(([(2, 0), (2, b * 3), (a * rings[0], b * rings[0])] if b else [(2, 3), (-4, 3), (-rings[0] - 1, 0)], False))
        for k, r in enumerate(rings):
            if k:                                            # Verbindungen zum Ring davor, jedes Mal an anderer Stelle
                for a, b in TURNS:
                    s = rng.randrange(-rings[k - 1] + 3, rings[k - 1] - 2)
                    lo, hi = (rings[k - 1], r) if a + b > 0 else (-rings[k - 1] - 1, -r - 1)
                    out.append(([(lo, s), (hi, s)] if a else [(s, lo), (s, hi)], k == 1 and (a, b) == (1, 0)))
            corner, cut = [], 3 if r > 7 else 2
            quarter = [(r, s) for s in (0, r // 2, r - cut)] + [(r - q // 2, r - cut + (q + 1) // 2) for q in range(1, 2 * cut)] + [(s, r) for s in (r - cut, r // 2)]
            for turn in range(4):
                for x, y in quarter:
                    if min(x, y) == r // 2 and k:            # die langen Seiten schwingen ein wenig
                        x, y = (x + rng.randrange(-1, 2), y) if x > y else (x, y + rng.randrange(-1, 2))
                    for _ in range(turn):
                        x, y = -y - 1, x
                    corner.append((x, y))
            out += [([a, b], False) for a, b in zip(corner, corner[1:] + corner[:1])]
        if n > rings[-1] + 8:                                # weiter draussen liegen Weiler: ein Weg hinaus, am Ende eine Quergasse
            for a, b in TURNS:
                s, r, far = rng.randrange(-8, 9), rings[-1], min(n - 6, rings[-1] + 11)
                lo, hi = (r, far) if a + b > 0 else (-r - 1, -far - 1)
                put = lambda along, over: (along, over) if a else (over, along)
                out += [([put(lo, s), put(hi, s), put(hi, s + 5)], False), ([put(hi, s), put(hi, s - 5)], False)]
        return out

    def streets(self):
        """Legt die Strassen dorthin, wo der Boden sie traegt. Was sich nicht verbinden laesst, entfaellt."""
        n, go = self.n, self.go
        self.lane = np.zeros_like(go)                        # hier passt eine Gasse von zwei Feldern hin, das kleinere Eck liegt auf dem Feld
        self.lane[:-1, :-1] = go[:-1, :-1] & go[1:, :-1] & go[:-1, 1:] & go[1:, 1:]
        with np.errstate(invalid="ignore"):
            self.toil = np.nan_to_num((self.top - self.low) / 40, nan=9)
        start = self.nearest((1, 0), 4)
        if not start:
            return
        self.lay([start], False)
        for points, wide in self.plan():
            at = None
            for goal in points:
                goal = self.nearest(goal, 3)
                if not goal:
                    continue
                if at is None:
                    at = goal if goal in self.lanes else None
                    path = None if at else self.search(goal, self.lanes, 34)
                    if path:
                        self.lay(path, False)
                        at = goal
                    continue
                far = abs(goal[0] - at[0]) + abs(goal[1] - at[1])
                path = self.search(at, {goal}, far * 2 + 10) or (None if goal in self.lanes else self.search(goal, self.lanes, 34))
                if path:
                    self.lay(path, wide)
                    at = goal
        for i, j in itertools.product((1, 2, 3), (-1, 0, 1)):    # der Platz vor der Palbox
            if self.has(go, i, j):
                self.stones.add((i, j))
                self.street[i + n, j + n] = True

    def nearest(self, spot, far):
        spots = [(i, j) for i in range(spot[0] - far, spot[0] + far + 1) for j in range(spot[1] - far, spot[1] + far + 1) if self.has(self.lane, i, j)]
        return min(spots, key=lambda q: (math.dist(q, spot), q), default=None)

    def search(self, start, goals, most):
        """Bequemster Weg von start zu einem der goals: [Feld] oder None. Abbiegen kostet, eine Strasse mitbenutzen spart."""
        heap, best, back = [(0, start, 4)], {(start, 4): 0}, {}
        while heap:
            cost, at, way = heapq.heappop(heap)
            if cost > best[at, way]:
                continue
            if at in goals:
                path, key = [at], (at, way)
                while key in back:
                    key = back[key]
                    path.append(key[0])
                return path[::-1]
            for turn, (dx, dy) in enumerate(TURNS):
                to = at[0] + dx, at[1] + dy
                if not self.has(self.lane, *to):
                    continue
                new = cost + (0.4 if to in self.lanes else 1 + self.toil[to[0] + self.n, to[1] + self.n]) + (0.5 if way not in (turn, 4) else 0)
                if new <= most and new < best.get((to, turn), 1e9):
                    best[to, turn], back[to, turn] = new, (at, way)
                    heapq.heappush(heap, (new, to, turn))
        return None

    def lay(self, path, wide):
        """Merkt sich, wo gepflastert wird (stones) und was als Strasse frei bleibt."""
        n = self.n
        self.lanes.update(path)
        for i, j in path:
            self.street[i + n:i + n + 2, j + n:j + n + 2] = True
            self.stones.update(itertools.product((i, i + 1), (j, j + 1)) if wide else ((i, j),))

    # ---------- Module ----------
    def module(self, name, deep):
        """Baut ein Modul und rueckt es ins Raster."""
        if (name, deep) not in self.made:
            p = shapes.Plan(self.size, self.style, self.rng)
            p.beds = min(self.need_beds(), 16 if deep > 2 else 8)
            KINDS[name](p, deep)
            boxes = np.array([around(q) for q in p.parts])
            low, top, side = boxes.min(axis=0), boxes.max(axis=0), 0
            floor = tuple((round(q[1] / W), round(q[2] / W)) for q in p.parts if q[0] == "foundation")
            if floor:
                parts = shapes.split(shapes.unique(p.parts))
                side = -min(math.floor((low[1] + 45 + W / 2) / W), 0)
                n, m = (math.floor((v - 45 + W / 2) / W) + 1 for v in top[2:])
                m += side
            else:
                air = AIR.get(name, 0)
                n, m = math.ceil((top[2] - low[0] + 20 + 2 * air) / W), math.ceil((top[3] - low[1] - 5 + 2 * air) / W)
                dx, dy = 20 + air - W / 2 - low[0], (m - 1) * W / 2 - (low[1] + top[3]) / 2
                parts = [(q[0], q[1] + dx, q[2] + dy, *q[3:]) for q in p.parts]
            made = Module(name, parts, n, m, side, floor, sum("PalBed" in q[0] for q in parts), name == "Gemüse" and bool(floor))
            if name in ENDLESS or made.beds:                 # jedes Mal ein wenig anders
                return made
            self.made[name, deep] = made
        return self.made[name, deep]

    def need_beds(self):
        return self.workers - sum(s.module.beds for s in self.sites)

    def doors(self, m):
        """Felder vor einem Modul, an die sein Weg heranfuehrt."""
        if not m.floor:
            return [(-1, m.m // 2)]
        wide = max(b for _, b in m.floor) + 1
        return [(-1, b) for b in range(max(wide // 2 - 1, 0), min(wide // 2 + 2, wide))]

    def settle(self, m, score):
        """Stellt ein Modul an die beste Stelle einer Strasse. score(i, j) bewertet seine Mitte, das Kleinste gewinnt."""
        n, side = self.n, 2 * self.n + 1
        built = np.zeros_like(self.taken)
        for q in (q for s in self.sites if s.module.floor for q in s.cells):
            built[q[0] + n, q[1] + n] = True
        shut, near, street, built = (np.pad(np.cumsum(np.cumsum(np.pad(q, 9, constant_values=edge), 0), 1), ((1, 0), (1, 0))) for q, edge in
                      ((~self.free | self.street | self.taken, True), (self.taken, False), (self.street, False), (built, False)))
        spots, line = [], np.arange(side)
        for turn, (c, s) in enumerate(TURNS):
            put = lambda a, b: (a * c - b * s, a * s + b * c)

            def total(table, ends, more=0):
                """Wie viele Felder von table liegen im Rechteck zwischen ends, more Felder groesser, fuer jede Stelle?"""
                (i0, i1), (j0, j1) = (sorted(q) for q in zip(*ends))
                a, b, u, v = (np.clip(line + 9 + q, 0, side + 18) for q in (i0 - more, i1 + 1 + more, j0 - more, j1 + 1 + more))
                return table[np.ix_(b, v)] - table[np.ix_(a, v)] - table[np.ix_(b, u)] + table[np.ix_(a, u)]
            ends = put(0, -m.side), put(m.n - 1, m.m - 1 - m.side)
            good = (total(shut, ends) == 0) & (total(near, ends, self.air) == 0)
            if m.floor and not self.air:                     # zwischen zwei Haeusern bleibt immer Luft
                good &= total(built, ends, 1) == 0
            if m.floor and not self.flat:                    # neben und hinter einem Haus kann eine Strasse hoeher liegen als sein Boden
                good &= total(street, (put(0, -m.side - 1), put(m.n, m.m - m.side))) == 0
            for a, b in self.doors(m):
                di, dj = put(a, b)
                there = np.zeros_like(good)
                there[max(-di, 0):side - max(di, 0), max(-dj, 0):side - max(dj, 0)] = self.street[max(di, 0):side + min(di, 0), max(dj, 0):side + min(dj, 0)]
                good &= there
            i, j = np.nonzero(good)
            value = score(i - n + (ends[0][0] + ends[1][0]) / 2, j - n + (ends[0][1] + ends[1][1]) / 2)
            spots += zip(value.tolist(), (i - n).tolist(), (j - n).tolist(), [turn] * len(i))
        found = []
        for value, i, j, turn in heapq.nsmallest(70, spots):
            site, steep = self.fits(m, i, j, turn)
            if site:                                         # unter den naechsten Stellen lieber eine flache: am Hang braucht es sonst hohe Daemme
                found.append((value + steep / 40, len(found), site))
                if self.flat or len(found) > 7:
                    break
        if not found:
            return False
        site = min(found)[2]
        self.sites.append(site)
        for a, b in site.cells:
            self.taken[a + n, b + n] = True
        self.count += len(m.parts)
        return True

    def fits(self, m, i, j, turn):
        """(Site, Hoehenunterschied darunter) oder (None, 0), wenn der Boden das Modul an dieser Stelle nicht traegt."""
        c, s = TURNS[turn]
        put = lambda a, b: (i + a * c - b * s, j + a * s + b * c)
        cells = [put(a, b) for a in range(m.n) for b in range(-m.side, m.m - m.side)]
        level = steep = 0
        if not self.flat:
            on = [put(a, b) for a, b in m.floor] or cells
            at = np.array(on) + self.n
            low, top = self.low[at[:, 0], at[:, 1]].min(), self.top[at[:, 0], at[:, 1]].max()
            if m.floor:
                level, steep = float(top), float(top - low)
                if not steep <= DROP:
                    return None, 0
            else:
                points = np.unique(np.concatenate([np.array(on) * 2 + q for q in itertools.product((-1, 0, 1), (-1, 0, 1))]), axis=0) * STEP
                h, a = self.height(points), np.column_stack((points, np.ones(len(points))))
                plane = np.linalg.lstsq(a, h, rcond=None)[0]
                if not np.hypot(*plane[:2]) <= LEAN or np.abs(a @ plane - h).max() > BUMP:
                    return None, 0
        wide = [b for a, b in m.floor if a == 0]
        front = [put(-1, b) for b in wide] if wide else [put(*q) for q in self.doors(m)]
        return Site(m, i, j, turn, cells, [q for q in front if self.has(self.street, *q)], level + LIFT), steep

    def arrange(self):
        """Probiert einige Strassenplaene und nimmt den, bei dem das meiste Wichtige Platz findet."""
        best = None
        for q in range(16):
            if q > (9 if self.n < 14 or not self.size else 4) and (best[0] < 12 or not self.wet.any()):
                break
            if q == 10:                                      # am Fluss ist es eng, dann stehen Module auch am Ufer
                self.fields(widen(self.wet, 250))
            self.clean()
            self.air = int(self.n > 13 or q % 2 == 0)       # so viele Felder bleiben zwischen Modulen, wo es eng ist, probiert er es auch ohne
            self.streets()
            missing = self.village() if self.lanes else VILLAGE
            value = sum(WEIGHT[name] for name in missing) + 0.001 * self.rng.random()
            if not best or value < best[0]:
                best = value, {k: self.__dict__[k] for k in ("street", "taken", "sites", "stones", "lanes", "count")}
            if value < 1:
                break
        self.__dict__.update(best[1])
        self.outer()
        if self.sites:
            self.pave()

    def village(self):
        """Stellt das Noetige rund um die Palbox: [was keinen Platz fand]"""
        room = LIMIT[self.size] * 0.93 - len(self.stones) * 1.1 - len(self.lanes) / 5
        self.room, missing, yard = room, [], (4, 0)
        for name in VILLAGE:
            home = yard if name in ("Gemüse", "Mühle", "Lager", "Schlaf") else None
            score = lambda i, j: np.hypot(i, j) + (0.8 * np.hypot(i - home[0], j - home[1]) if home is not None else 0)
            for deep in (4, 3, 2) + (1,) * (name in TINY):
                m = self.module(name, deep)
                if self.count + len(m.parts) <= room and self.settle(m, score):
                    break
            else:
                missing.append(name)
                continue
            if name == "Hof":
                yard = np.mean(self.sites[-1].cells, axis=0)
            if name == "Schlaf" and self.need_beds() > 2 and self.count < room * 0.8:
                self.settle(self.module(name, 4 if self.need_beds() > 7 else 1), score)
        return missing

    def outer(self):
        """Fuellt den Rest der Strassen, ueber den ganzen Radius verteilt."""
        top, misses, q, wishes = most(self.workers, self.size), 0, 0, itertools.cycle(OUTSIDE)
        have = lambda name: sum(s.module.name == name for s in self.sites)
        while misses < len(OUTSIDE) and self.lanes:
            q += 1
            name = "Schlaf" if self.need_beds() > 5 and not q % 4 else next(wishes)
            if name != "Schlaf" and have(name) >= top[name]:
                misses += 1
                continue
            far = self.n * math.sqrt(0.12 + 0.8 * (q * 0.618 % 1))
            same = [np.mean(s.cells, axis=0) for s in self.sites if s.module.name == name]
            score = lambda i, j: abs(np.hypot(i, j) - far) - 0.8 * np.min([np.minimum(np.hypot(i - a, j - b), 14) for a, b in same] or [0 * i], axis=0)
            m = self.module(name, 4 if misses < len(OUTSIDE) / 2 and not (name == "Gemüse" and same) else 3)
            misses = 0 if self.count + len(m.parts) <= self.room and self.settle(m, score) else misses + 1

    def lost(self):
        """Was zur Farm gehoert, aber nirgends Platz fand."""
        have = {s.module.name for s in self.sites}
        return [word for name, word in WORDS.items() if name not in have]

    def trouble(self):
        """Was am haeufigsten im Weg ist, hoechstens zweierlei."""
        kinds = collections.Counter(kind for (x, y), (z, kind) in self.ground.items() if kind and x * x + y * y < 2500 ** 2)
        return [kind for kind, _ in kinds.most_common(2)] or [shapes.STEEP]

    # ---------- Pflaster ----------
    def pave(self):
        """Pflastert die Strassen bis vor jede Tuer."""
        stones, near = set(self.stones), lambda q: [(q[0] + a, q[1] + b) for a, b in TURNS]
        stay = {q for s in self.sites for q in s.front} | set(itertools.product((1, 2, 3), (-1, 0, 1)))
        for s in self.sites:
            for q in s.front:
                stones.add(q)
                while not any(c in self.stones for c in [q] + near(q)):          # vom Rand der Gasse zum Pflaster
                    q = min((c for c in near(q) if self.has(self.street, *c)), key=lambda c: min(abs(c[0] - u) + abs(c[1] - v) for u, v in self.stones))
                    stones.add(q)
        for q in [c for q in sorted(stones) for c in near(q)]:                   # ein einzelnes Loch im Pflaster wird geschlossen
            if q not in stones and sum(c in stones for c in near(q)) > 2 and self.has(self.go, *q) and not self.has(self.taken, *q):
                stones.add(q)
        dead = lambda q: q in stones and q not in stay and sum(c in stones for c in near(q)) < 2
        ends = [q for q in sorted(stones) if dead(q)]
        while ends:                                          # Sackgassen, an denen nichts steht, fallen weg
            q = ends.pop()
            if dead(q):
                stones.discard(q)
                ends += near(q)
        self.grade(sorted(stones))
        self.round_off()

    def grade(self, stones):
        """Legt eine glatte Flaeche ueber den Boden: Jede Ecke des Rasters hat eine Hoehe, benachbarte Platten treffen sich dort. Die Flaeche folgt dem
        Boden, kruemmt sich aber nur sanft: Fundamente sind tief, an einem Knick stossen sie sonst unten zusammen, und das Spiel lehnt eins davon ab.
        Vor einer Haustuer ist sie eben und so hoch wie der Hausboden. paved: {Feld: (Hoehe der Mitte, Steigung nach x, nach y)}"""
        corners = lambda q: [(q[0] + a, q[1] + b) for a, b in ((0, 0), (1, 0), (0, 1), (1, 1))]       # Ecke (i, j) liegt bei ((i - 0.5) * W, (j - 0.5) * W)
        names = {c: k for k, c in enumerate(sorted({c for q in stones for c in corners(q)}))}
        there, rows, doors = set(stones), [], []
        for q in stones:
            a, b, c, d = (names[c] for c in corners(q))
            rows.append((25, ((a, 1), (b, -1), (c, -1), (d, 1))))                 # jede Platte ist eine Ebene
            for (dx, dy), pairs in (((1, 0), ((a, b), (c, d))), ((0, 1), ((a, c), (b, d)))):
                if (q[0] + dx, q[1] + dy) in there:          # zwei Platten hintereinander: kein Knick
                    for (u, v), end in zip(pairs, ((2, 0), (2, 1)) if dx else ((0, 2), (1, 2))):
                        rows.append((10, ((u, 1), (v, -2), (names[q[0] + end[0], q[1] + end[1]], 1))))
        for s in self.sites:
            if s.module.floor:
                a, b = TURNS[s.turn]
                edge = [names[c] for q in s.front if q in there for c in corners(q) if c in corners((q[0] + a, q[1] + b))]
                doors.append((sorted(set(edge)), s.level))
                rows += [(60, ((u, 1), (v, -1))) for u, v in zip(doors[-1][0], doors[-1][0][1:])]
        table = np.zeros((len(rows), len(names)))
        for k, (weight, row) in enumerate(rows):
            for c, sign in row:
                table[k, c] += weight * sign
        solve = np.linalg.inv(table.T @ table + np.eye(len(names)))
        want = self.height([((i - 0.5) * W, (j - 0.5) * W) for i, j in names]) + TILE
        spots = np.array([names[c] for q in stones for c in corners(q)]).reshape(-1, 4)
        offsets = np.array([(a, b) for a in (-190, 0, 190) for b in (-190, 0, 190)], float)
        middle = np.array(stones, float) * W
        below = self.height((middle[:, None] + offsets).reshape(-1, 2)).reshape(-1, 9)
        for turn in range(40):                               # was noch im Boden steckt, wird angehoben, die Nachbarn kommen mit
            high = solve @ want
            q = high[spots]
            gx, gy, z = (q[:, 1] + q[:, 3] - q[:, 0] - q[:, 2]) / 2 / W, (q[:, 2] + q[:, 3] - q[:, 0] - q[:, 1]) / 2 / W, q.mean(axis=1)
            lack = (below + 4 - z[:, None] - gx[:, None] * offsets[:, 0] - gy[:, None] * offsets[:, 1]).max(axis=1)
            more = np.zeros(len(want))
            np.maximum.at(more, spots.ravel(), np.repeat(np.maximum(lack, 0), 4))
            for edge, level in doors:
                if edge:
                    more[edge] = np.maximum(more[edge], (level - high[edge].mean()) * 2)
            if self.flat or more.max() < 2:
                break
            want += more * 1.3
        self.paved = {cell: (float(z[k]), float(gx[k]), float(gy[k])) for k, cell in enumerate(stones)}
        self.high_at = {c: float(high[k]) for c, k in names.items()}
        levels = iter([max(level, float(high[edge].mean())) if edge else level for edge, level in doors])
        self.sites = [s._replace(level=next(levels)) if s.module.floor else s for s in self.sites]

    def round_off(self):
        """Dreiecke machen die Ecken weich. wedges: {Feld: (Drehung, Hoehe der Mitte, Steigung nach x, nach y)}"""
        paved = self.paved
        near = lambda q: [k for k, (a, b) in enumerate(TURNS) if (q[0] + a, q[1] + b) in paved]
        bent = lambda q: len(k := near(q)) == 2 and (k[0] + k[1]) % 2 == 1
        front = {q for s in self.sites for q in s.front}
        beside = {(i + a, j + b) for s in self.sites if s.module.floor and not self.flat for i, j in s.cells for a, b in itertools.product((-1, 0, 1), (-1, 0, 1))}
        turn_of = lambda k: 270 if k == [0, 3] else k[0] * 90          # ungedreht liegt der rechte Winkel bei +x, +y
        for q in {(i + a, j + b) for i, j in paved for a, b in TURNS} - set(paved):      # innen kommt eins dazu
            k = near(q)
            if len(k) == 2 and (k[0] + k[1]) % 2 and q not in beside and self.has(self.green, *q) and not self.has(self.taken, *q):
                (a, b), (c, d) = (TURNS[t] for t in k)
                if (q[0] + a + c, q[1] + b + d) not in paved:
                    continue
                x, y = q
                corner = lambda u, v: self.high_at[x + (u + 1) // 2, y + (v + 1) // 2]     # u, v: -1 oder 1
                mid, p1, p2 = corner(a + c, b + d), corner(a - c, b - d), corner(c - a, d - b)
                # von der Ecke aus faellt es um mid - p1 gegen (c, d) und um mid - p2 gegen (a, b)
                gx, gy = ((mid - p1) * c + (mid - p2) * a) / W, ((mid - p1) * d + (mid - p2) * b) / W
                if math.hypot(gx, gy) < 0.25 and self.top[x + self.n, y + self.n] < max(mid, p1, p2) + 30:
                    self.wedges[q] = turn_of(k), (p1 + p2) / 2, gx, gy
        for q in [q for q in paved if bent(q) and q not in front]:                       # aussen bleibt von der Platte nur ein Dreieck
            k = near(q)
            if not any(bent((q[0] + TURNS[t][0], q[1] + TURNS[t][1])) for t in k) and not any((q[0] + a, q[1] + b) in self.wedges for a, b in TURNS):
                self.wedges[q] = turn_of(k), *paved[q]
        for q in self.wedges:
            paved.pop(q, None)

    def pavement(self):
        """[Bauteil] aller Wege. Liegt der Boden tief darunter, kommt noch ein Fundament unter die Platte."""
        out = []
        for role, cells in (("foundation", {q: (0, *v) for q, v in self.paved.items()}), ("wedge", self.wedges)):
            for (i, j), (yaw, z, gx, gy) in cells.items():
                out.append((role, i * W, j * W, z, lean(yaw, gx, gy)))
                if z - self.low[i + self.n, j + self.n] > 380:
                    out.append((role, i * W, j * W, z - W + 20, yaw))
        return out

    # ---------- Zierde ----------
    def spot_free(self, x, y, wide, gap=25):
        """Steht hier nichts und fuehrt hier keine Strasse durch?"""
        r = wide + gap
        cells = {(round(a / W), round(b / W)) for a in (x - r, x, x + r) for b in (y - r, y, y + r)}
        return all(self.has(self.green, *q) and not self.has(self.street, *q) and not self.has(self.taken, *q) and q not in self.wedges and q not in self.paved
                   for q in cells) and not any(
            math.hypot(x - a, y - b) < wide + r + 60 for a, b, r in self.small) and distance(np.array([(x, y)]), 0, 0, 0, PALBOX)[0] > r

    def place(self, role, x, y, yaw, gap=25):
        """[Bauteil], wenn dort Platz ist."""
        if not self.spot_free(x, y, reach_of(role), gap):
            return []
        self.small.append((x, y, reach_of(role)))
        return [(role, x, y, 0, yaw)]

    def dress(self, built):
        """Laternen und Buesche am Rand der Strassen, Baumgruppen dazwischen: [Bauteil]"""
        decor, rng, left, out = shapes.DECORS[self.style], self.rng, LIMIT[self.size] - built, []
        post, bush, n = decor["post"], decor["bush"], self.n
        edges = [((i, j), k) for i, j in sorted((int(a) - n, int(b) - n) for a, b in np.argwhere(self.street)) for k, (a, b) in enumerate(TURNS)
                 if not self.has(self.street, i + a, j + b)]
        busy = lambda q: sum((q[0] + a, q[1] + b) in self.paved for a, b in TURNS) > 2 or 1 <= q[0] <= 3 and abs(q[1]) < 2
        edges = [e for e in edges if any((e[0][0] + a, e[0][1] + b) in self.paved for a in (-1, 0, 1) for b in (-1, 0, 1))]
        lamps = []
        for gap, some in ((900, [e for e in edges if busy(e[0])]), (1500, edges)):       # erst an Kreuzungen und am Platz, dann unterwegs
            for (i, j), k in some:
                far = W / 2 + 35 + reach_of(post)
                x, y = i * W + TURNS[k][0] * far, j * W + TURNS[k][1] * far
                if len(out) < left and all(math.hypot(x - a, y - b) > gap for a, b in lamps) and (new := self.place(post, x, y, 0)):
                    lamps.append((x, y))
                    out += new
        rng.shuffle(edges)
        for (i, j), k in edges:
            far, along = W / 2 + 35 + reach_of(bush), rng.uniform(-120, 120)
            if len(out) < left * 0.6:
                out += self.place(bush, i * W + TURNS[k][0] * far + TURNS[k][1] * along, j * W + TURNS[k][1] * far + TURNS[k][0] * along, rng.randrange(360))
        return out + self.groves(decor, min(left - len(out), (28, 90, 170)[self.size], int((self.reach / 1000) ** 2 * 5)))

    def groves(self, decor, many):
        """Baumgruppen und Buesche in den Luecken."""
        out, rng = [], self.rng
        for _ in range(many * 3):
            r, a = self.reach * math.sqrt(rng.uniform(0.12, 1)), rng.uniform(0, math.tau)
            x, y = r * math.cos(a), r * math.sin(a)
            for k in range(rng.randrange(2, 6)):             # ein Baum oder zwei, darum herum Buesche
                if len(out) >= many:
                    return out
                out += self.place(decor["tree"] if k < 1 + (rng.random() < 0.4) else decor["bush"], x, y, rng.randrange(360), 60)
                b, far = rng.uniform(0, math.tau), rng.uniform(300, 560)
                x, y = x + far * math.cos(b), y + far * math.sin(b)
        return out

    # ---------- Hinstellen ----------
    def ground_part(self, part, x, y, yaw):
        """Setzt etwas, das draussen steht, auf den Boden an seiner Stelle. x, y, yaw: das Modul, zu dem es gehoert."""
        role, a, b, z, turn = part[:5]
        spot = move([(a, b)], x, y, yaw)
        turn += yaw
        if self.flat:
            return role, *spot[0], z, turn % 360
        box = shapes.extent(role)
        flat = role.startswith(LEANING)
        us = [u * (1 if flat else 0.6) for u in box[:5]]
        h00, h10, h11, h01 = self.height(move([(us[0], us[1]), (us[3], us[1]), (us[3], us[4]), (us[0], us[4])], *spot[0], turn))
        if not flat:
            return role, *spot[0], (h00 + h10 + h11 + h01) / 4 - 3 + z, turn % 360
        gu, gv = (h10 + h11 - h00 - h01) / 2 / (us[3] - us[0]), (h01 + h11 - h00 - h10) / 2 / (us[4] - us[1])
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        middle = (h00 + h10 + h11 + h01) / 4 - gu * (us[0] + us[3]) / 2 - gv * (us[1] + us[4]) / 2
        return role, *spot[0], middle + z, lean(turn, gu * c - gv * s, gu * s + gv * c)

    def raise_site(self, s):
        """Bauteile eines Moduls an seinem Platz. Haeuser stehen eben auf der Hoehe ihrer Strasse, wo noetig auf mehr Fundament."""
        x, y, yaw = s.i * W, s.j * W, s.turn * 90
        if not s.module.floor:
            return [self.ground_part(q, x, y, yaw) for q in s.module.parts]
        outside = {id(q) for q in shapes.loose(s.module.parts)}
        body = shapes.terrain([q for q in s.module.parts if id(q) not in outside], lambda a, b: min(float(self.height(move([(a, b)], x, y, yaw))[0]) - s.level, 0))
        out = [(q[0], *move([q[1:3]], x, y, yaw)[0], q[3] + s.level, (q[4] + yaw) % 360) for q in body]
        return out + [self.ground_part(q, x, y, yaw) for q in s.module.parts if id(q) in outside]

    def stuff(self, part, glass=False):
        """Gibt einem Bauteil den Baustoff, der ihm in dieser Farm zusteht. Der Hauptstoff bleibt eine Rolle, die anderen sind Namen aus dem Spiel."""
        main, base, accent = STUFF[self.style]
        kind = base if part[0] in ("foundation", "wedge") else accent if glass else main
        return (shapes.STYLES[kind].get(part[0], part[0]) if kind != main else part[0], *map(float, part[1:4]), *part[4:])

    def parts(self):
        out = [self.stuff(q, s.module.glass) for s in self.sites for q in self.raise_site(s)] + [self.stuff(q) for q in self.pavement()]
        return out + [self.stuff(self.ground_part(q, 0, 0, 0)) for q in self.dress(len(out))]


def widen(cells, room):
    """Alle Messpunkte, die hoechstens room von einem dieser Punkte entfernt sind."""
    k, side = int(room // STEP), len(cells)
    pad, out = np.pad(cells, k), np.zeros_like(cells)
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            if math.hypot(i, j) * STEP <= room:
                out |= pad[k + i:k + i + side, k + j:k + j + side]
    return out


@functools.cache
def reach_of(role):
    """Radius des Kreises, in den etwas in jeder Drehung passt."""
    box = shapes.extent(role)
    return math.hypot(max(-box[0], box[3]), max(-box[1], box[4]))


def design(radius, size, style, seed=None, ground=None, workers=WORKERS):
    """(Bauteile in Baureihenfolge, die fertige Farm). radius in cm, size aus shapes.SIZES. Ohne Bauteile war nirgends Platz."""
    if radius < 2000:
        raise ValueError(f"Radius {radius}: gemeint sind Zentimeter")
    f = Farm(radius, shapes.SIZES.index(size), style, seed, ground, workers)
    f.arrange()
    return f.parts() if f.sites else [], f


def flat(size, style, seed=None):
    """Die Farm auf ebenem Boden, mit Palbox, fuer das Bild in der Oberflaeche."""
    roles = {name: role for names in shapes.STYLES.values() for role, name in reversed(names.items())}      # das Bild kennt nur einen Baustoff
    return [("PalBoxV2", 0, 0, 0, 0)] + [(roles.get(q[0], q[0]), *q[1:]) for q in design(USUAL, size, style, seed)[0]]
