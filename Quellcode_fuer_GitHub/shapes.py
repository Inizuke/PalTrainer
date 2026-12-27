"""Bauplaene: rechnet fertige Gebaeude, Schriften und Bilder in einzelne Bauteile um. Kein Spielzugriff.

Ein Bauteil ist (Rolle, x, y, z, Drehung[, Farbe]) in Zentimetern. +x zeigt vom Spieler weg, +y nach rechts, z = 0 ist der Boden.
Das Raster des Spiels: 400 breit, 325 hoch. Schraegen und Treppen steigen ungedreht nach -x.
"""
import functools
import math
import random

import paths
from game import TrainerError

W, H = 400, 325
THICK, SLAB = 15, 36          # halbe Dicke einer Wand, Dicke einer Decke
TO_X, TO_Y, BACK_X, BACK_Y = 180, 270, 0, 90   # so gedreht steigt eine Schraege nach +x, +y, -x, -y
SIZES = ("Klein", "Mittel", "Groß")

# Namen der Teile im Spiel, je Baustil. Die Reihenfolge ist die der Rollen. Was keine Rolle ist, gilt als Objekt-ID (Moebel, Lampen ...)
ROLES = ("foundation", "wall", "window", "door", "roof", "slope", "triangle", "stair", "fence", "pyramid", "corner", "gate",
         "pillar", "wedge", "wedge_roof", "diagonal", "diagonal_fence", "bevel", "valley", "triangle_top", "tile", "wedge_tile")
STYLES = {style: dict(zip(ROLES, names.split())) for style, names in {
    "Holz": "Wooden_foundation Wooden_wall Wood_WindowWall Wooden_DoorWall Wooden_roof Wood_SlantedRoof Wood_TriangleWall Wooden_stair "
            "Wood_Fence Wooden_PyramidRoof Wooden_TriangleStairsCorner Wooden_WallGate Wooden_pillar Wooden_TriangleFoundation "
            "Wooden_TriangleRoof Wooden_DiagonalWall Wood_DiagonalFence Wooden_SlopedRoofCorner Wooden_SlopedRoofCornerReverse "
            "Wood_TriangleWallReverse Wooden_roof Wooden_TriangleRoof",
    "Stein": "Stone_Foundation Stone_wall Stone_WindowWall Stone_DoorWall Stone_Roof Stone_SlantedRoof Stone_TriangleWall Stone_Stair "
             "Stone_Fence Stone_PyramidRoof Stone_TriangleStairsCorner Stone_WallGate Stone_pillar Stone_TriangleFoundation "
             "Stone_TriangleRoof Stone_DiagonalWall Stone_DiagonalFence Stone_SlopedRoofCorner Stone_SlopedRoofCornerReverse "
             "Stone_TriangleWallReverse Stone_Roof Stone_TriangleRoof",
    "Metall": "Metal_Foundation Metal_wall Metal_WindowWall Metal_DoorWall Metal_Roof Metal_SlantedRoof Metal_TriangleWall Metal_Stair "
              "Iron_Fence Iron_PyramidRoof Iron_TriangleStairsCorner Iron_WallGate Metal_pillars Iron_TriangleFoundation "
              "Iron_TriangleRoof Iron_DiagonalWall Iron_DiagonalFence Iron_SlopedRoofCorner Iron_SlopedRoofCornerReverse "
              "Iron_TriangleWallReverse Metal_Roof Iron_TriangleRoof",
    "Glas": "Glass_foundation Glass_wall Glass_WindowWall Glass_DoorWall Glass_roof Glass_SlantedRoof Glass_TriangleWall Glass_stair "
            "Glass_Fence Glass_PyramidRoof Glass_TriangleStairsCorner Glass_WallGate Glass_pillars Glass_TriangleFoundation "
            "Glass_TriangleRoof Glass_DiagonalWall Glass_DiagonalFence Glass_SlopedRoofCorner Glass_SlopedRoofCornerReverse "
            "Glass_TriangleWallReverse Glass_roof Glass_TriangleRoof",
    "Japanisch": "JapaneseStyle_foundation JapaneseStyle_wall_01 JapaneseStyle_WindowWall JapaneseStyle_DoorWall_01 JapaneseStyle_roof_01 "
                 "JapaneseStyle_SlantedRoof JapaneseStyle_TriangleWall JapaneseStyle_stair JapaneseStyle_Fence JapaneseStyle_PyramidRoof "
                 "JapaneseStyle_TriangleStairsCorner_01 JapaneseStyle_WallGate JapaneseStyle_Pillar JapaneseStyle_TriangleFoundation "
                 "JapaneseStyle_TriangleRoof_01 JapaneseStyle_DiagonalWall JapaneseStyle_DiagonalFence JapaneseStyle_SlopedRoofCorner "
                 "JapaneseStyle_SlopedRoofCornerReverse JapaneseStyle_TriangleWallReverse JapaneseStyle_roof_02 JapaneseStyle_TriangleRoof_02",
    "Zukunft": "SF_foundation SF_wall SF_WindowWall SF_DoorWall SF_roof SF_SlantedRoof SF_TriangleWall SF_stair SF_Fence SF_PyramidRoof "
               "SF_TriangleStairsCorner SF_WallGate SF_Pillars SF_TriangleFoundation SF_TriangleRoof SF_DiagonalWall SF_DiagonalFence "
               "SF_SlopedRoofCorner SF_SlopedRoofCornerReverse SF_TriangleWallReverse SF_roof SF_TriangleRoof",
    "Antik": "Ancient_foundation Ancient_wall Ancient_WindowWall Ancient_DoorWall Ancient_roof Ancient_SlantedRoof Ancient_TriangleWall "
             "Ancient_stair Ancient_Fence Ancient_PyramidRoof Ancient_TriangleStairsCorner Ancient_WallGate Ancient_Pillars "
             "Ancient_TriangleFoundation Ancient_TriangleRoof Ancient_DiagonalWall Ancient_DiagonalFence Ancient_SlopedRoofCorner "
             "Ancient_SlopedRoofCornerReverse Ancient_TriangleWallReverse Ancient_roof Ancient_TriangleRoof"}.items()}


# ---------------------------------------------------------------- Einrichtung
# Was in welchem Stil als Tisch, Lampe, Banner ... dient. Lampen, die Strom brauchen, bleiben ohne Basis dunkel: Licht machen deshalb Feuer und Kerzen
DECOR = ("lamp", "torch", "stand", "post", "fire", "table", "chair", "desk", "bed", "rug", "shelf", "cabinet", "sofa", "plant", "pot", "banner", "flag",
         "picture", "bush", "tree", "statue", "chest", "well", "clutter")
DECORS = {style: dict(zip(DECOR, names.split())) for style, names in {
    "Holz": "LanternTop WallTorch CandleStand FireStand Light_FirePlace01 TableSquare_Wood Chair01_Wood TableCircular_Wood PlayerBed_03 Rug04_Stone Shelf_Wood "
            "Shelf_Cask_Wood Bench_Wood Plant02_Plant Plant03_Plant Believer_Banner Believer_Flag Shelf_Hang02_Wood FurnitureBush02_Flower "
            "FurnitureTree01_Green GuardianDogStatue ItemChest WellDecoration Barrel_Wood",
    "Stein": "Light_CandleSticks_Top WallTorch02 CandleStand FireStand Light_FirePlace02 TableSquare_Wood Chair02_Stone Desk01_Stone PlayerBed_03 Rug02_Stone "
             "Shelf07_Stone Shelf06_Stone Sofa02_Stone Plant02_Plant Plant03_Plant FireCult_Banner FireCult_Flag Mirror01_Wall_Stone FurnitureBush01_Flower "
             "FurnitureTree02_Green LilyQueenStatue ItemChest_02 WellDecoration Barrel_Wood",
    "Metall": "LanternTop WallTorch CandleStand FireStand Light_FirePlace02 TableSquare01_Iron Chair02_Iron Desk01_Iron PlayerBed_02 Rug04_Stone Shelf01_Iron "
              "Shelf02_Iron Sofa02_Iron Plant04_Plant Television01_Iron Hunter_Banner Hunter_Flag Clock01_Wall_Iron FurnitureBush01_Green "
              "FurnitureTree03_Desert GuardianDogStatue ItemChest_03 Fountain Barrel01_Iron",
    "Glas": "LanternTop WallTorch02 CandleStand FireStand Light_FirePlace02 TableCircular01_Iron Chair01_Iron SF_Desk PlayerBed_03 Rug02_Stone Shelf02_Stone "
            "Shelf03_Stone Sofa02_Iron Plant01_Plant Plant03_Plant Police_Banner Police_Flag Ivy02 FurnitureBush01_Tropical FurnitureTree02_Tropical "
            "LilyQueenStatue ItemChest_03 Fountain Plant02_Plant",
    "Japanisch": "LanternTop WallTorch02 CandleStand FireStand Irori Fudukue Zabuton Fudukue PlayerBed_03 Rug04_Stone Tansu Shelf03_Stone Bench_Wood Seika Bonsai "
                 "Ninja_Banner Ninja_Flag Kakejiku FurnitureTree03_Bamboo FurnitureTree02_Cherry GuardianDogStatue Tansu Shishiodoshi Bonsai",
    "Zukunft": "LanternTop WallTorch02 CandleStand FireStand Light_FirePlace02 SF_Desk SF_Chair SF_Desk PlayerBed_03 Rug02_Stone Shelf04_Iron Shelf02_Iron "
               "Sofa02_Iron Plant01_Plant Plant03_Plant Scientist_Banner Scientist_Flag Clock01_Wall_Iron FurnitureBush01_Green FurnitureTree01_Snow "
               "LilyQueenStatue ItemChest_04 Fountain Box01_Iron",
    "Antik": "LanternTop WallTorch02 CandleStand FireStand Light_FirePlace02 TableSquare_Wood_None Chair02_Stone Desk01_Stone PlayerBed_03 Rug02_Stone "
             "Shelf05_Stone Shelf06_Stone Sofa02_Stone Plant01_Plant Plant03_Plant SkyIsland_Banner SkyIsland_Flag Mirror01_Wall_Stone "
             "FurnitureBush01_Flower FurnitureTree01_Yellow LilyQueenStatue ItemChest_03 Fountain Barrel_Wood"}.items()}
LOW = ("CannonDecoration", "CartDecoration", "GoldBars", "ToriiDecoration", "WellDecoration")   # ihr Pruefkasten beginnt direkt am Boden und stiesse an
CRATES = ("Box_Wood", "Barrel_Wood", "Box02_Iron")
BOXES = paths.HERE / "bauteile.json"   # {ID: [Farbe, Kasten, ...]}: grobe Form der Moebel, aus den Netzen des Spiels


@functools.cache
def boxes():
    return paths.load(BOXES, {})


@functools.cache
def extent(item):
    """[x0, y0, z0, x1, y1, z1] eines Moebels. Seine Vorderseite ist +x."""
    parts = boxes().get(item, ("", (-40, -40, 0, 40, 40, 100)))[1:]
    return [f(b[k] for b in parts) for k, f in enumerate((min, min, min, max, max, max))]


# ---------------------------------------------------------------- Zeichenbrett
SIDES = ((1, 0), (0, 1), (-1, 0), (0, -1))   # Seite s eines Feldes zeigt dorthin, eine Wand steht dort um s * 90 Grad gedreht
FRONT, RIGHT, BACK, LEFT = 2, 1, 0, 3        # vom Spieler aus gesehen


class Plan:
    """Zeichnet auf dem Raster: Feld (i, j), Stockwerk k. i zaehlt vom Spieler weg, j nach rechts. Feldgruppen sind {(i, j): None oder Drehung},
    die Drehung gehoert zu einem abgeschraegten Eckfeld, von dem nur ein Dreieck uebrig ist."""

    def __init__(self, size, style, rng):
        self.size, self.style, self.rng, self.parts, self.decor = size, style, rng, [], DECORS[style]

    def put(self, role, x, y, z, yaw=0):
        role = self.decor.get(role, role)
        self.parts.append((role, x, y, z + 4 * (role in LOW or self.style == "Antik" and role in ("CandleStand", "FireStand")), yaw % 360))

    def cell(self, role, i, j, k, yaw=0):
        self.put(role, i * W, j * W, k * H, yaw)

    # ---------- Rohbau ----------
    def floor(self, area, k=0, role=None, holes=()):
        role = role or ("roof" if k else "foundation")
        for (i, j), cut in area.items():
            if (i, j) not in holes:
                self.cell(role if cut is None else {"foundation": "wedge", "roof": "wedge_roof", "tile": "wedge_tile"}[role], i, j, k, cut or 0)

    def edge(self, role, i, j, s, k, flip=False):
        dx, dy = SIDES[s]
        self.put(role, (i + dx / 2) * W, (j + dy / 2) * W, k * H, s * 90 + 180 * flip)

    def walls(self, area, k, look="wall", slanted="diagonal", stories=1):
        """Aussenwaende einer Feldgruppe. look(i, j, s) nennt das Teil oder None fuer eine Luecke."""
        for f in range(k, k + stories):
            for (i, j), cut in area.items():
                for s, (dx, dy) in enumerate(SIDES):
                    if (i + dx, j + dy) not in area and (cut is None or not self.open_side(cut, s)):
                        role = look(i, j, s) if callable(look) else look
                        if role:
                            self.edge(role, i, j, s, f)
                if cut is not None and slanted:
                    self.cell(slanted, i, j, f, cut + 225)

    @staticmethod
    def open_side(cut, s):
        """Fehlt dem Dreieck diese Seite? Ungedreht fehlen -x und -y."""
        return (s - cut // 90) % 4 in (2, 3)

    def fences(self, area, k, skip=()):
        self.walls(area, k, lambda i, j, s: None if (i, j, s) in skip else "fence", "diagonal_fence")

    def stair(self, i, j, s, k):
        """Treppe, die zur Seite s hin steigt."""
        self.cell("stair", i, j, k, s * 90 + 180)

    def pillars(self, spots, k, stories=1):
        """Saeulen auf Feldecken: (i, j) sind halbe Zahlen."""
        for f in range(k, k + stories):
            for i, j in spots:
                self.cell("pillar", i, j, f)

    # ---------- Daecher ----------
    def hip(self, i0, j0, n, m, k, cut=(), flat=None):
        """Walmdach ueber n mal m Feldern. cut: Feldgruppe, deren abgeschraegte Ecken die unterste Reihe nachzeichnet.
        flat: so viele Reihen, dann bleibt es offen."""
        rings = (min(n, m) + 1) // 2
        for i in range(n):
            for j in range(m):
                a, b = min(i, n - 1 - i), min(j, m - 1 - j)
                r, x, y = min(a, b), i0 + i, j0 + j
                if flat is not None and r >= flat:
                    continue
                if min(n, m) % 2 and r == rings - 1:
                    self.cell("pyramid", x, y, k + r)
                elif a == b:
                    turn = {(0, 0): 180, (1, 0): 270, (0, 1): 90, (1, 1): 0}[i >= n / 2, j >= m / 2]
                    self.cell("bevel" if cut and not r and cut[x, y] is not None else "corner", x, y, k + r, turn)
                elif a < b:
                    self.cell("slope", x, y, k + r, TO_X if i < n / 2 else BACK_X)
                else:
                    self.cell("slope", x, y, k + r, TO_Y if j < m / 2 else BACK_Y)

    def gable(self, i0, j0, n, m, k, along="y", ends=(True, True), attic="window"):
        """Satteldach, der First laeuft in Richtung along. ends: Giebel am Anfang und am Ende schliessen."""
        wide, long = (n, m) if along == "y" else (m, n)
        for a in range(wide):
            r, up = min(a, wide - 1 - a), a < wide / 2
            for b in range(long):
                i, j = (i0 + a, j0 + b) if along == "y" else (i0 + b, j0 + a)
                self.cell("slope", i, j, k + r, (TO_X if up else BACK_X) if along == "y" else (TO_Y if up else BACK_Y))
            for end, there in enumerate(ends):
                if there:
                    b = (long - 1) * end
                    i, j = (i0 + a, j0 + b) if along == "y" else (i0 + b, j0 + a)
                    s = (RIGHT if end else LEFT) if along == "y" else (BACK if end else FRONT)
                    for f in range(r):
                        self.edge(attic, i, j, s, k + f)
                    # die hohe Seite des Dreiecks zeigt zur Mitte
                    dx, dy = SIDES[s]
                    self.put("triangle", (i + dx / 2) * W, (j + dy / 2) * W, (k + r) * H, (270 if up else 90) if along == "y" else (0 if up else 180))

    # ---------- Einrichtung ----------
    def item(self, role, i, j, k, dx=0, dy=0, yaw=0, up=0):
        self.put(role, i * W + dx, j * W + dy, k * H + up, yaw)

    def against(self, role, i, j, s, k, along=0, gap=12):
        """Moebel mit dem Ruecken an der Wand auf Seite s. along: nach rechts, wenn man davor steht."""
        (dx, dy), back = SIDES[s], extent(self.decor.get(role, role))[0]
        far = W / 2 - THICK - gap - 10 * (self.style == "Glas") + back   # Glasfenster haben dicke Rahmen
        self.put(role, i * W + dx * far - dy * along, j * W + dy * far + dx * along, k * H, s * 90 + 180)

    def hang(self, role, i, j, s, k, high=190, along=0, outside=False):
        """Haengt etwas an die Wand auf Seite s, innen oder aussen."""
        (dx, dy), far = SIDES[s], W / 2 + (THICK + 9 * (self.style in ("Metall", "Glas")) if outside else -THICK)   # dort stehen Rahmen vor
        if role == "picture":                                # ein hoher Spiegel stiesse an die Decke
            high = min(high, H - SLAB - 12 - extent(self.decor[role])[5])
        self.put(role, i * W + dx * far - dy * along, j * W + dy * far + dx * along, k * H + high, s * 90 + 180 * (not outside))

    def ceiling(self, role, i, j, k):
        """Haengt etwas an die Decke ueber Stockwerk k."""
        self.put(role, i * W, j * W, (k + 1) * H - SLAB, 0)

    def dining(self, i, j, k, yaw=0, seats=4, rug=True):
        """Tisch mit Stuehlen, auf Wunsch auf einem Teppich."""
        table, chair = extent(self.decor["table"]), extent(self.decor["chair"])
        turn = lambda x, y: (x, y) if yaw % 180 == 0 else (-y, x)
        if rug and (extent(self.decor["rug"])[4] < 180 or i % 1 or j % 1):   # ein grosser stiesse in einem einzelnen Feld an die Waende
            self.item("rug", i, j, k, yaw=yaw)
        self.item("table", i, j, k, yaw=yaw)
        far, side = table[3] + chair[3] + 6, max(table[4] * 0.5, chair[4] + 8) if seats > 2 else 0
        for n in range(seats):
            front = 1 if n % 2 else -1
            x, y = turn(front * far, (side if n > 1 else -side) if seats > 2 else 0)
            self.item("chair", i, j, k, x, y, yaw + (180 if front > 0 else 0))

    def lounge(self, i, j, s, k):
        """Sofa an der Wand mit Teppich, Pflanze und Licht."""
        self.against("sofa", i, j, s, k)
        self.against("stand", i, j, s, k, along=155)
        self.against("plant", i, j, s, k, along=-160)

    def bedroom(self, i, j, s, k):
        """Bett mit dem Kopf an der Wand auf Seite s."""
        (dx, dy), bed = SIDES[s], extent(self.decor["bed"])
        self.item("bed", i, j, k, dx * (W / 2 - THICK - 4 - bed[3]), dy * (W / 2 - THICK - 4 - bed[4 - 1]), s * 90)
        self.against("stand", i, j, s, k, along=145)

    def entry(self, i, j, s=FRONT, k=0):
        """Merkt sich einen Eingang. Liegt der Boden davor tiefer, kommt dort eine Treppe hin (siehe terrain)."""
        self.edge("entry", i, j, s, k)


def rect(i0, j0, n, m, cut=0):
    """{(i, j): None oder Drehung}: Rechteck aus Feldern. cut: so viele Felder breit sind die Ecken abgeschraegt."""
    out = {}
    for i in range(n):
        for j in range(m):
            a, b = min(i, n - 1 - i), min(j, m - 1 - j)
            if a + b >= cut:
                out[i0 + i, j0 + j] = None
            elif a + b == cut - 1:
                out[i0 + i, j0 + j] = {(0, 0): 0, (1, 0): 90, (1, 1): 180, (0, 1): 270}[i >= n / 2, j >= m / 2]
    return out


# ---------------------------------------------------------------- Gebaeude
def chimney(p, i, j, stories):
    """Schornstein aus Saeulen an der Hauswand, aus Stein, ausser der Stil passt nicht dazu."""
    role = "Stone_pillar" if p.style in ("Holz", "Stein") else "pillar"
    for k in range(stories):
        p.cell(role, i, j, k)


def spiral(p, i, j, k, stories):
    """Treppenhaus in der Mitte eines achteckigen Turms: immer in dieselbe Richtung hinauf, oben im Kreis zurueck."""
    for f in range(k, k + stories):
        p.stair(i, j, RIGHT, f)
    for s in (FRONT, BACK, LEFT):
        p.edge("fence", i, j, s, k + stories)


def house(p):
    (cottage, villa, mansion)[p.size](p)


def cottage(p):
    body, porch = rect(0, -1, 2, 3), rect(-1, -1, 1, 3)
    p.floor(body | porch)
    p.walls(body, 0, lambda i, j, s: "door" if (j, s) == (0, FRONT) else "wall" if (i, j, s) in ((1, -1, BACK), (0, 1, RIGHT)) else "window")
    p.pillars([(-1.5, j) for j in (-1.5, -0.5, 0.5, 1.5)], 0)
    p.fences(porch, 0, {(-1, 0, FRONT), *((-1, j, BACK) for j in (-1, 0, 1))})
    p.entry(-1, 0)
    p.floor(body, 1, holes=[(1, 0)])
    p.floor(porch, 1, "roof")
    p.stair(1, 0, RIGHT, 0)
    p.walls(body, 1, lambda i, j, s: "door" if (j, s) == (0, FRONT) else "wall" if (i, s) == (1, BACK) and j == 0 else "window")
    p.fences(porch, 1, {(-1, j, BACK) for j in (-1, 0, 1)})
    for s in (FRONT, LEFT):
        p.edge("fence", 1, 0, s, 1)
    p.gable(0, -1, 2, 3, 2)
    chimney(p, 1.5, -1.5, 3)
    p.dining(0, 1, 0, 90, 2)
    p.against("fire", 1, -1, BACK, 0)
    p.against("shelf", 0, -1, LEFT, 0)
    p.ceiling("lamp", 0, 0, 0)
    p.bedroom(0, -1, LEFT, 1)
    p.against("chest", 1, 1, BACK, 1)
    p.hang("picture", 1, 0, BACK, 1, 170)
    p.item("stand", 0, 1, 1, 0, 130)
    p.item("plant", -1, -1, 0, 0, -120, 90)
    p.item("sofa", -1, 1, 0, 100, 0, 180)
    p.item("pot", -1, -1, 1, 0, 0)
    for s in (-1, 1):
        p.hang("torch", 0, s * 0.62, FRONT, 0, 200, outside=True)
        p.item("bush", -2, s * 1.2, 0, 60)


def villa(p):
    main, wing, porch = rect(0, -2, 4, 4), rect(-1, -2, 1, 2), rect(-1, 0, 1, 2)
    bay = {(0, 2): 270, (1, 2): None, (2, 2): 180}
    body = main | wing
    p.floor(body | porch | bay)

    def ground(i, j, s):
        if (i, j, s) == (0, 0, FRONT):
            return "door"
        if s == RIGHT and j == 1 and i < 3:
            return None
        return "wall" if (i, j, s) in ((3, -2, BACK), (1, -2, LEFT), (3, 0, BACK)) else "window"
    whole = body | {c: None for c in bay}
    p.walls(body, 0, lambda i, j, s: None if (i + SIDES[s][0], j + SIDES[s][1]) in bay else ground(i, j, s))
    p.walls(bay, 0, lambda i, j, s: None if (i + SIDES[s][0], j + SIDES[s][1]) in whole else "window")
    p.pillars([(-1.5, j) for j in (0.5, 1.5)], 0)
    p.fences(porch, 0, {(-1, 0, FRONT), (-1, 0, BACK), (-1, 1, BACK), (-1, 0, LEFT)})
    p.entry(-1, 0)
    p.floor(body, 1, holes=[(3, 0)])
    p.floor(porch, 1, "roof")
    p.stair(3, 0, LEFT, 0)
    p.walls(body, 1, lambda i, j, s: "door" if (i, j, s) == (0, 1, FRONT) else "wall" if (i, j, s) in ((3, -2, BACK), (1, 1, RIGHT), (3, 0, BACK)) else "window")
    p.fences(porch, 1, {(-1, 0, BACK), (-1, 1, BACK), (-1, 0, LEFT)})
    for s in (FRONT, RIGHT):
        p.edge("fence", 3, 0, s, 1)
    p.cell("bevel", 0, 2, 1, 90)
    p.cell("slope", 1, 2, 1, BACK_Y)
    p.cell("bevel", 2, 2, 1, 0)
    p.hip(0, -2, 4, 4, 2)
    p.gable(-1, -2, 1, 2, 2, "x")
    chimney(p, 2.5, -2.5, 3)
    for i in range(4):  # eine Wand mit Tuer teilt jedes Stockwerk
        p.edge("door" if i == 1 else "wall", i, -1, RIGHT, 0)
        p.edge("door" if i in (1, 3) else "wall", i, -1, RIGHT, 1)
    p.dining(0.5, -1.5, 0, 0, 4)
    p.against("fire", 3, -2, LEFT, 0)
    p.against("shelf", 3, -1, BACK, 0, -90)
    p.against("cabinet", 3, -1, RIGHT, 0)
    p.against("shelf", -1, -1, RIGHT, 0)
    p.lounge(1, 2, RIGHT, 0)
    p.item("rug", 1, 1, 0, yaw=90)
    p.against("chest", 0, 0, LEFT, 0)
    p.ceiling("lamp", 0, 0, 0)
    p.ceiling("lamp", 1, -1, 0)
    p.ceiling("lamp", 1, 1, 0)
    p.bedroom(3, -2, LEFT, 1)
    p.bedroom(0, -2, LEFT, 1)
    p.against("shelf", 2, -1, RIGHT, 1)
    p.against("desk", -1, -1, FRONT, 1)
    p.item("rug", 1, -2, 1, 0, 60)
    p.ceiling("lamp", 1, -1, 1)
    p.lounge(1, 1, RIGHT, 1)
    p.ceiling("lamp", 1, 0, 1)
    p.hang("picture", 1, 0, LEFT, 0, 170, 150)
    p.hang("picture", 2, 0, LEFT, 1, 170)
    p.against("plant", 2, 1, RIGHT, 1)
    p.item("sofa", -1, 1, 0, 100, 0, 180)
    p.item("plant", -1, 1, 1, 0, 100)
    for j in (0.38, -0.38):
        p.hang("torch", 0, j, FRONT, 0, 200, outside=True)
    p.hang("banner", -1, -1.5, FRONT, 1, 250, outside=True) if p.style in ("Metall", "Antik") else p.hang("Ivy01", -1, -1.5, FRONT, 1, 40, outside=True)
    for i, j in ((-2, -2), (-2, -1), (-1, 2.2), (4, -1), (4, 1), (1, -3)):
        p.item("bush", i, j, 0, 30 * (i % 2), 40)
    p.item("post", -2, 0.62, 0, 60)
    p.item("tree", -1.5, 4, 0)


def mansion(p):
    main, left, right = rect(0, -4, 4, 8), rect(-3, -4, 3, 2), rect(-3, 2, 3, 2)
    court, tower, wings = rect(-3, -2, 3, 4), rect(1, 4, 3, 3, 1), left | right
    body = main | wings
    p.floor(body | court | tower)
    joint = {(2, 3, RIGHT), (2, 4, LEFT)}

    def outside(k):
        def look(i, j, s):
            if (i, j, s) in joint:
                return ("door" if j == 3 else None) if k < 2 else "window"
            if (i + SIDES[s][0], j + SIDES[s][1]) in tower:
                return "wall"
            if s == FRONT and i == 0 and j in (-1, 0):
                return "door"
            if (i, s) == (3, BACK):
                return "wall" if j in (-3, 0, 3) else "window"
            if k == 0 and (i, j, s) in ((-2, -3, RIGHT), (-2, 2, LEFT)):
                return "door"
            return "window"
        return look
    for k in range(2):
        p.walls(body, k, outside(k))
    p.floor(body, 1, holes=[(3, -1), (3, 0)])
    p.stair(3, -1, LEFT, 0)
    p.stair(3, 0, RIGHT, 0)
    for j in (-1, 0):
        p.edge("fence", 3, j, FRONT, 1)
    p.hip(0, -4, 4, 8, 2)
    p.gable(-3, -4, 3, 2, 2, "x")
    p.gable(-3, 2, 3, 2, 2, "x")
    # Vorhalle mit hohen Saeulen, darueber ein Balkon und ein Giebel
    hall = rect(-1, -1, 1, 2)
    p.pillars([(-1.5, j) for j in (-1.5, -0.5, 0.5)], 0, 2)
    p.floor(hall, 1, "roof")
    p.fences(hall, 1, {(-1, j, BACK) for j in (-1, 0)})
    p.floor(hall, 2, "tile")
    p.gable(-1, -1, 1, 2, 2, "x", (True, False))
    # Turm mit Wendeltreppe
    stories = 4
    p.walls(tower, 0, lambda i, j, s: None if (i, j, s) in joint else "wall" if s == LEFT else "window", stories=2)
    p.walls(tower, 2, lambda i, j, s: "wall" if s == LEFT else "window", stories=2)
    for k in range(1, stories):
        p.floor(tower, k, holes=[(2, 5)])
    spiral(p, 2, 5, 0, stories - 1)
    p.hip(1, 4, 3, 3, stories, tower)
    chimney(p, 1.5, -4.5, 4)
    chimney(p, 2.5, -4.5, 3)
    # Raeume: Halle in der Mitte, links Wohnen, rechts Kueche und Arbeit
    for k in range(2):
        for i in range(4):
            p.edge("door" if i == 1 else "wall", i, -3, RIGHT, k)
            p.edge("door" if i == 1 else "wall", i, 1, RIGHT, k)
    for j in (-4, -3, 2, 3):
        p.edge("door" if j in (-3, 2) else "wall", 0, j, FRONT, 0)
        p.edge("door" if j in (-3, 2) else "wall", 0, j, FRONT, 1)
    p.dining(0.5, 2.5, 0, 0, 4)
    p.against("fire", 3, -4, LEFT, 0)
    p.lounge(3, -3, BACK, 0)
    p.item("rug", 2, -3.5, 0)
    p.against("shelf", 0, -4, LEFT, 0)
    p.against("shelf", 3, 2, BACK, 0)
    p.against("cabinet", 3, 3, BACK, 0)
    p.against("cabinet", -3, -4, LEFT, 0)
    p.dining(-2.5, 3, 0, 90, 2)
    p.against("desk", -3, -3, FRONT, 0)
    p.against("shelf", -1, -4, LEFT, 0)
    p.item("rug", 0.5, -0.5, 0, yaw=90)
    for j, along in ((-2, -100), (1, 100)):
        p.against("statue", 1, j, LEFT if j < 0 else RIGHT, 0) if p.style != "Antik" else p.against("plant", 2, j, LEFT if j < 0 else RIGHT, 0)
        p.against("stand", 0, j, FRONT, 0, along)
        p.against("sofa", 0, j, LEFT if j < 0 else RIGHT, 1)
        p.against("plant", 2, j, LEFT if j < 0 else RIGHT, 1)
        p.hang("picture", 1, j, LEFT if j < 0 else RIGHT, 1, 170, 150)
    for i, j, s in ((3, -4, LEFT), (0, -4, LEFT), (3, 3, RIGHT), (-3, -4, LEFT), (-3, 3, RIGHT)):
        p.bedroom(i, j, s, 1)
    p.against("desk", 0, 3, RIGHT, 1)
    p.against("shelf", 3, 2, BACK, 1)
    p.against("shelf", 3, -3, BACK, 1)
    p.against("chest", -1, -4, LEFT, 1)
    p.against("chest", -1, 3, RIGHT, 1)
    for k in range(2):
        for i, j in ((1, -4), (1, 2), (1, -1), (1, 0), (-2, -4), (-2, 3)):
            p.ceiling("lamp", i, j, k)
    p.item("desk", 2, 6, 3, 0, 0, 270)
    for k in (0, 1, 2, 3):
        p.hang("torch", 1, 5, FRONT, k, 210)
    # Hof
    p.item("Fountain", -2.5, -0.5, 0)
    for j in (-1.5, 0.5):
        p.item("sofa", -2.5, j, 0, 0, 0, 90 if j < 0 else 270)
        p.item("post", -3.3, j, 0)
    for j in (-1, 0):
        p.entry(-3, j)
    for i in (-3, -2, -1):
        for j in (-4, 3):
            p.item("bush", i, j * 1.0 + (-1.0 if j < 0 else 1.0), 0, 0, 60 if j < 0 else -60)
    for j in (-3.5, 2.5):
        p.hang("banner" if p.style != "Glas" else "Ivy01", -3, j, FRONT, 1, 260 if p.style != "Glas" else 40, outside=True)
        p.item("bush", -4, j, 0, 60, -100)
        p.item("bush", -4, j, 0, 60, 100)
    for j in (-1.38, -0.5, 0.38):
        p.hang("torch", 0, j, FRONT, 0, 200, outside=True)
    p.item("tree", 1, -6.4, 0)
    p.item("tree", 5.2, -2, 0)
    p.item("tree", -2, 6, 0)


def tower(p):
    base, stories, wide = p.size > 0, (3, 6, 10)[p.size], (0, 1, 2)[p.size]
    shaft, foot = rect(0, -1, 3, 3, 1), rect(-1, -2, 5, 5, 1)
    door = lambda i, j, s: "door" if s == FRONT else "window" if s != BACK else "wall"
    if base:
        p.floor(foot)
        p.walls(foot, 0, lambda i, j, s: "door" if (j, s) == (0, FRONT) else "wall" if j in (-2, 2) and i in (0, 2) or i in (-1, 3) and j else "window", stories=wide)
        for k in range(1, wide):
            p.floor(foot, k, holes=[(1, 0)])
        p.floor(foot, wide, holes=[(1, 0)])
        p.fences(foot, wide)
        p.pillars([(-0.5, -1.5), (2.5, -1.5), (-0.5, 1.5), (2.5, 1.5)], 0, wide)
        p.entry(-1, 0)
        p.dining(0, -1, 0, 90, 2)
        p.against("fire", 3, 0, BACK, 0)
        p.against("shelf", 1, -2, LEFT, 0)
        p.against("shelf", 1, 2, RIGHT, 0)
        p.against("chest", 0, 2, RIGHT, 0)
        for j in (-0.4, 0.4):
            p.hang("torch", -1, j, FRONT, 0, 185, outside=True)
        for i, j in ((-1.4, -1.4), (-1.4, 1.4), (3.4, -1.4), (3.4, 1.4)):
            p.item("stand" if p.style == "Japanisch" else "pot", i * 0.9 + 0.1, j * 0.9, wide)
        if wide > 1:
            p.lounge(3, 0, BACK, 1)
            p.bedroom(1, -2, LEFT, 1)
            p.against("desk", 1, 2, RIGHT, 1)
    else:
        p.floor(shaft)
        p.entry(0, 0)
        for j in (-0.4, 0.4):
            p.hang("torch", 0, j, FRONT, 0, 185, outside=True)
    ring = {stories - 1} if base else set()
    if p.size == 2:
        ring |= {6}
    for k in range(wide, stories):
        p.walls(shaft, k, door if k in ring or k in (0, wide) else lambda i, j, s: "window" if (s + k) % 2 else "wall")
        p.hang("torch", 1, -1, LEFT, k, 210, 130)
    for k in range(max(1, wide + 1), stories):
        if k in ring:
            p.floor(foot, k, "roof", holes=[(1, 0)])
            p.fences(foot, k)
        else:
            p.floor(shaft, k, holes=[(1, 0)])
        for s in (0, 2):
            if k not in ring:
                p.against(("shelf", "chest", "plant", "cabinet")[(k + s) % 4], 0 if s else 2, 0, s, k)
    if base:  # oben ein Umgang unter einem weiten Dach, darueber noch eine Stube und die Spitze
        p.floor(foot, stories, "roof", holes=[(1, 0)])
        p.pillars([(-1.5, j) for j in (-0.5, 0.5)] + [(3.5, j) for j in (-0.5, 0.5)] + [(i, j) for i in (0.5, 1.5) for j in (-2.5, 2.5)], stories - 1)
        p.walls(shaft, stories, "wall")
        p.hip(-1, -2, 5, 5, stories, foot, 1)
        p.floor(rect(0, -1, 3, 3), stories + 1, "roof", holes=[(1, 0)])
        p.walls(shaft, stories + 1, "window")
        p.hip(0, -1, 3, 3, stories + 2, shaft)
        spiral(p, 1, 0, 0, stories + 1)
        p.against("chest", 2, 0, BACK, stories + 1)
        p.against("stand", 0, 0, FRONT, stories + 1)
        for s, (i, j) in enumerate(((2, 0), (1, 1), (0, 0))):
            p.hang("banner", i, j, s, stories - 2, 175, outside=True)
    else:
        p.floor(shaft, stories, holes=[(1, 0)])
        p.fences(shaft, stories)
        spiral(p, 1, 0, 0, stories)
        p.pillars([(0.5, -0.5), (0.5, 0.5), (1.5, -0.5), (1.5, 0.5)], stories)
        p.cell("tile", 1, 0, stories + 1)
        p.cell("pyramid", 1, 0, stories + 1)
        p.item("fire" if p.style == "Japanisch" else "stand", 0, 0, stories, -60)
        p.hang("banner", 0, 0, FRONT, 2, 230, outside=True)

def castle(p):
    n, t, high, floors, keep = ((7, 1, 1, 2, 3), (9, 1, 2, 4, 3), (13, 3, 2, 4, 5))[p.size]   # Breite, Turmbreite, Mauerhoehe, Turmhoehe, Bergfried
    c, mid, last = t // 2, n // 2, n - 1                     # c: auf dieser Reihe laeuft die Mauer
    corners, towers = [(0, 0), (0, n - t), (n - t, n - t), (n - t, 0)], []
    for i, j in corners:
        area = rect(i, j, t, t, t // 2)
        if t > 1:  # zum Hof hin bleibt die Ecke stehen
            area[i + (0 if i else 2), j + (0 if j else 2)] = None
        towers.append(area)
    taken = {cell for area in towers for cell in area}
    line = {(i, j): None for i in range(c, n - c) for j in range(c, n - c) if (i in (c, last - c) or j in (c, last - c)) and (i, j) not in taken}
    yard = {(i, j): None for i in range(c + 1, last - c) for j in range(c + 1, last - c) if (i, j) not in taken}
    big = p.size == 2
    gates = rect(0, mid - 1, 2, 3) if big else {(c, mid): None}
    ground = {**yard, **line, **gates}
    for area in towers:
        ground.update(area)
    p.floor(ground)
    # Mauern mit Wehrgang
    walk = {cell: None for cell in line if not (big and cell in gates)}
    for i, j in walk:
        for s, (dx, dy) in enumerate(SIDES):
            if (i + dx, j + dy) not in ground and (i, j) not in gates:
                for k in range(high):
                    p.edge("window" if k and (i + j) % 2 else "wall", i, j, s, k)
                p.edge("fence", i, j, s, high)
            elif (i + dx, j + dy) in yard and (i, j) not in gates and (i, j) != (mid, c):
                p.edge("fence", i, j, s, high)
    p.floor(walk, high, "roof")
    spots = set()
    for q in range(t, n - t, 2):                             # Saeulen tragen den Wehrgang zum Hof hin
        spots |= {(c + 0.5, q + 0.5), (last - c - 0.5, q + 0.5), (q + 0.5, c + 0.5), (q + 0.5, last - c - 0.5)}
    p.pillars(sorted(x for x in spots if not (x[0] < 2 and abs(x[1] - mid) < 2)), 0, high)
    p.floor({(mid, c + 1): None}, high, "roof")
    for k in range(high):                                    # Aufgang an der linken Mauer
        p.stair(mid - high + k, c + 1, BACK, k)
    for s in (RIGHT, BACK):
        p.edge("fence", mid, c + 1, s, high)
    # Ecktuerme
    for q, (area, (i, j)) in enumerate(zip(towers, corners)):
        h = t // 2
        m, w = i + h, j + h
        rim = [(m + dx * h, w + dy * h, s) for s, (dx, dy) in enumerate(SIDES)]
        ways = {s for a, b, s in rim if (a + SIDES[s][0], b + SIDES[s][1]) in line}
        for k in range(floors):
            p.walls(area, k, lambda a, b, s: "door" if s in ways and (a, b, s) in rim and k in (0, high) else
                    "window" if k and (k + s) % 2 or t == 1 and k == floors - 1 else "wall")
        if t == 1:
            for k in range(high, floors, 2):
                p.floor(area, k)
                p.item("stand", i, j, k)
            p.cell("tile", i, j, floors)
            p.cell("pyramid", i, j, floors)
        else:
            for k in range(1, floors):
                p.floor(area, k, holes=[(m, w)])
                p.hang("torch", m, w - 1, LEFT, k, 210, 130)
            spiral(p, m, w, 0, floors - 1)
            p.hip(i, j, 3, 3, floors, area)
            p.against(("chest", "shelf", "cabinet", "chest")[q], m + (1 if i else -1), w, BACK if i else FRONT, 0)
        for a, b, s in rim:
            if s == FRONT and i == 0:
                p.hang("banner", a, b, s, floors - 2, 240 if floors > 2 else 500, outside=True)
            elif s not in ways:
                p.hang("torch", a, b, s, high - 1, 220, outside=True)
    # Tor
    if big:
        gatehouse(p, mid, gates, high)
        p.entry(0, mid)
    else:
        p.edge("gate", c, mid, FRONT, 0)
        if high > 1:
            p.edge("fence", c, mid, FRONT, high)
        for j in (mid - 1, mid + 1):
            p.hang("torch", c, j, FRONT, 0, 230, outside=True)
            p.item("bush", c, j, 0, -330)
        p.entry(c, mid)
    bergfried(p, keep, mid, last, c)
    # Hof
    far = last - c - 1
    p.item("well", c + 1 + (p.size > 0), far - (p.size > 0), 0)
    if p.size:
        p.item("CartDecoration", c + 4 if p.size == 1 else c + 2, c + 1 if p.size == 1 else c + 2, 0, 0, 0, 90)
        for k, (dx, dy) in enumerate(((110, 60), (110, -60), (-20, 120))):
            p.item(CRATES[k], c + 3 + (p.size > 1), far, 0, dx, dy)
        p.item("tree", far - 0.8 * big, c + 1 + 0.8 * big, 0)
        p.item("Bench_Wood", c + 1, far - 2, 0, 0, 0, 0)
        if big:
            for j in (mid - 3, mid + 3) if p.style not in ("Japanisch", "Metall") else ():   # dort ist das Gelaender zu dick
                p.item("CannonDecoration", 1, j, high, 0, 0, 180)
            p.item("tree", far - 0.8, far - 0.8, 0)
            p.item("bush", far - 3, far - 1, 0)
    for i in range(c + 2, last - c - 1, 3):
        p.item("post", i, c, high, 0, -100)
        p.item("post", i, last - c, high, 0, 100)


def gatehouse(p, mid, area, high):
    sides = ((mid - 1, LEFT, RIGHT), (mid + 1, RIGHT, LEFT))   # Wachstuben links und rechts der Durchfahrt
    for j, out, way in sides:
        for k in range(high):
            for i, s in ((0, FRONT), (1, BACK)):
                p.edge("window" if k else "wall", i, j, s, k)
                p.edge("door" if i and not k else "wall", i, j, way, k)
            p.edge("wall", 0, j, out, k)
        p.hang("banner", 0, j, FRONT, 1, 240, outside=True)
        p.item("clutter", 0, j, 0, -90, 100 if out == RIGHT else -100)
        p.item("bush", -1, j, 0, 60)
    for i, s in ((0, FRONT), (1, BACK)):
        p.edge("gate", i, mid, s, 0)
    p.floor({cell: None for cell in area if cell[1] != mid}, 1)
    p.floor(area, high)
    p.walls(area, high, lambda i, j, s: "door" if i == 1 and s in (LEFT, RIGHT) else "window")
    p.gable(0, mid - 1, 2, 3, high + 1)
    p.dining(0.5, mid, high, 90, 2, False)
    p.ceiling("lamp", 1, mid, 1)
    for s, j in ((LEFT, mid), (RIGHT, mid)):
        p.hang("torch", 0, j, s, 0, 230)


def bergfried(p, wide, mid, last, c):
    """Der grosse Turm im Hof, unten mit dem Thronsaal."""
    back = last - c - 1 - (p.size == 2)
    i0, j0, m = back - wide + 1, mid - wide // 2, back - wide // 2
    hall = rect(i0, j0, wide, wide, 1 if p.size == 1 else 0)
    stories = (2, 5, 3)[p.size]
    for k in range(stories):
        p.walls(hall, k, lambda i, j, s: "door" if k == 0 and (j, s) == (mid, FRONT) else "wall" if (k + i + j) % 2 and s != FRONT else "window")
    for k in range(1, stories):
        p.floor(hall, k, holes=[(m, mid)])
    for j in (-1, 1):
        p.hang("torch", i0, mid + 0.36 * j, FRONT, 0, 230, outside=True)
        if wide == 5:
            p.hang("banner", i0, mid + j, FRONT, stories - 1, 200, outside=True)
    if wide == 3:
        spiral(p, m, mid, 0, stories - 1)
        p.hip(i0, j0, 3, 3, stories, hall)
        p.hang("banner", i0, mid, FRONT, stories - 1, 60, outside=True) if p.size else None
        p.against("sofa", back, mid, BACK, 0)
        p.against("chest", back, mid, BACK, stories - 1)
        for k in range(stories):
            p.hang("torch", m, mid - 1, LEFT, k, 210, 130)
            if 0 < k < stories - 1:
                p.against(("shelf", "cabinet")[k % 2], back, mid, BACK, k)
        return
    p.pillars([(m + a, mid + b) for a in (-1.5, 1.5) for b in (-1.5, 1.5)], 0, stories)
    p.floor(hall, stories, holes=[(m, mid)])
    p.fences(hall, stories)
    tower, top = rect(m - 1, mid - 1, 3, 3, 1), stories + 3
    for k in range(stories, top):
        p.walls(tower, k, lambda i, j, s: "door" if k == stories and s in (FRONT, BACK) else "window" if (k + s) % 2 else "wall")
        if k > stories:
            p.floor(tower, k, holes=[(m, mid)])
        p.hang("torch", m, mid - 1, LEFT, k, 210, 130)
    p.hip(m - 1, mid - 1, 3, 3, top, tower)
    p.hang("banner", m - 1, mid, FRONT, top - 1, 200, outside=True)
    spiral(p, m, mid, 0, top - 1)
    p.item("Rug04_Stone", i0 + 0.5, mid, 0)
    p.against("Sofa01_Stone", back, mid, BACK, 0)
    for j in (-1, 1):
        side = RIGHT if j > 0 else LEFT
        p.against("fire", m, mid + 2 * j, side, 0)
        p.against("statue" if p.style in ("Holz", "Metall", "Japanisch") else "plant", back, mid + 2 * j, BACK, 0)
        p.item("stand", back, mid, 0, 60, 120 * j)
        p.against("shelf", m, mid + 2 * j, side, 1)
        p.hang("torch", i0, mid + j, FRONT, 0, 210)
        p.hang("torch", back, mid + j, BACK, 1, 210)
        p.bedroom(back, mid + 2 * j, side, 2)
        p.item("stand", i0, mid + 2 * j, stories, -100, 100 * j)
        p.item("stand", back, mid + 2 * j, stories, 100, 100 * j)
    p.dining(i0, mid + 1.5, 1, 90, 4, False)
    p.against("desk", i0, mid - 2, FRONT, 1)
    p.against("chest", back, mid, BACK, 1)
    p.against("cabinet", back, mid, BACK, 2)
    p.lounge(i0, mid + 2, FRONT, 2)


def pyramid(p):
    """Tempelpyramide: s ist eine Reihe Schraegen, f ein ebener Umgang. Obendrauf steht ein kleiner Tempel, innen liegen Gaenge und die Schatzkammer."""
    steps = ("ss", "sfs", "ssfss")[p.size]
    n, k, inside = 2 * len(steps) + 2, 0, []
    a, b = n // 2 - 1, n // 2                                # die beiden mittleren Reihen
    p.floor(rect(0, 0, n, n))
    for r, kind in enumerate(steps):
        rim = {(i, j): None for i, j in rect(r, r, n - 2 * r, n - 2 * r) if min(i, j, n - 1 - i, n - 1 - j) == r}
        if kind == "f":
            p.floor(rim, k, "roof")
            for i in (r, n - 1 - r):
                for j in (r, n - 1 - r):
                    p.item("post", i, j, k)
            inside.append((r + 1, k))                        # unter der Innenkante traegt eine Mauer
            continue
        for i, j in rim:
            low, side = min(i, n - 1 - i), min(j, n - 1 - j)
            if low == side:
                p.cell("corner", i, j, k, {(0, 0): 180, (1, 0): 270, (0, 1): 90, (1, 1): 0}[i > a, j > a])
            elif low > side:
                p.cell("slope", i, j, k, TO_Y if j <= a else BACK_Y)
            elif j in (a, b) and i <= a:
                p.stair(i, j, BACK, k)
            elif j not in (a, b) or r:                       # hinten geht es hinein
                p.cell("slope", i, j, k, TO_X if i <= a else BACK_X)
        k += 1
    for j, s in ((a, LEFT), (b, RIGHT)):
        p.entry(0, j)
        p.edge("door" if j == a else "wall", n - 2, j, BACK, 0)
        p.put("triangle", (n - 1) * W, (j + SIDES[s][1] / 2) * W, 0, 90)   # Wangen des Eingangs, die hohe Seite nach innen
        p.item("post", -1, j + (0.8 if j == b else -0.8), 0, 60)
    p.entry(n - 1, a, BACK)
    p.entry(n - 1, b, BACK)
    for q, (r, high) in enumerate(inside):
        room = rect(r, r, n - 2 * r, n - 2 * r)
        for f in range(high):
            p.walls(room, f, lambda i, j, s: "door" if f == 0 and s == FRONT and j == a else "wall")
        for i in (r, n - 1 - r):
            for j in (r, n - 1 - r):
                p.hang("torch", i, j, FRONT if i == r else BACK, 0, 210)
    top, spots = rect(a, a, 2, 2), [(i, j) for i in (a - 0.5, b + 0.5) for j in (a - 0.5, b + 0.5)]
    p.pillars(spots, 0, k + 1)
    p.floor(top, k, "roof")
    p.floor(top, k + 1, "tile")
    p.hip(a, a, 2, 2, k + 1)
    c = (n - 1) / 2
    p.item("statue", c, c, k, 60, 0, 180)
    for i, j in spots:
        p.item("stand", i, j, k, 60 if i < c else -60, 60 if j < c else -60)
    p.item("chest", c, c, 0)                                 # Schatzkammer
    many = 4 + 4 * p.size
    for q in range(many):
        w = math.tau * q / many
        p.item("GoldBars", c, c, 0, round(170 * math.cos(w)), round(230 * math.sin(w)), 45 * q)
    for s in (-1, 1):
        p.item("FireStand", c, c, 0, 0, 320 * s)


def maze(p):
    """Labyrinth mit genau einem Weg zwischen je zwei Feldern. Eingang vorne, Ausgang hinten, in Sackgassen gibt es etwas zu finden."""
    n, rng = (6, 9, 12)[p.size], p.rng
    area, start = rect(0, 0, n, n), (0, n // 2)
    open_, seen, stack = set(), {start}, [start]
    while stack:
        i, j = stack[-1]
        free = [(a, b) for a, b in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)) if 0 <= a < n and 0 <= b < n and (a, b) not in seen]
        if not free:
            stack.pop()
            continue
        step = rng.choice(free)
        open_.add(frozenset(((i, j), step)))
        seen.add(step)
        stack.append(step)
    end = n - 1, rng.randrange(1, n - 1)
    p.floor(area)
    for cell, s in ((start, FRONT), (end, BACK)):            # hohe Tore, von weitem zu sehen
        p.edge("gate", *cell, s, 0)
        p.entry(*cell, s)
        for side in (-1, 1):
            p.hang("torch", cell[0], cell[1] + side, s, 0, 230, outside=True)
    p.walls(area, 0, lambda i, j, s: None if (i, j, s) in ((*start, FRONT), (*end, BACK)) else "wall")
    for i, j in area:
        for s in (BACK, RIGHT):
            other = i + SIDES[s][0], j + SIDES[s][1]
            if other in area and frozenset(((i, j), other)) not in open_:
                p.edge("window" if rng.random() < 0.12 else "wall", i, j, s, 0)
    for i in (-0.5, n - 0.5):
        for j in (-0.5, n - 0.5):
            p.pillars([(i, j)], 0, 2)
    finds = [x for x in ("chest", "statue", "plant", "well", "clutter", "stand", "GoldBars", "bush") if max(map(abs, extent(p.decor.get(x, x)))) < 300]
    for i, j in sorted(seen - {start, end}):
        ways = [s for s, (dx, dy) in enumerate(SIDES) if frozenset(((i, j), (i + dx, j + dy))) in open_]
        shut = [s for s in range(4) if s not in ways]
        if len(ways) == 1:
            p.item(rng.choice(finds), i, j, 0, 0, 0, ways[0] * 90)
            p.hang("torch", i, j, (ways[0] + 2) % 4, 0, 230)
        elif len(ways) == 2 and rng.random() < 0.22:         # ueberdachtes Stueck Weg
            p.cell("tile", i, j, 1)
            p.ceiling("LanternTop", i, j, 0)
        elif shut and rng.random() < 0.3:
            p.hang(rng.choice(("Ivy01", "Ivy02", "torch")), i, j, shut[0], 0, 170)


def stairs(p):
    """Himmelstreppe: im Viereck um eine leere Mitte hinauf, an jeder Ecke ein Absatz. Ganz oben schwebt in der Mitte eine Tempelinsel."""
    side, runs = (5, 2) if not p.size else (7, 4 if p.size == 1 else 11)
    corners = (0, 0), (side + 1, 0), (side + 1, side + 1), (0, side + 1)
    p.floor({(0, 0): None})
    p.entry(0, 0)
    p.fences({(0, 0): None}, 0, {(0, 0, FRONT), (0, 0, BACK)})
    for r in range(runs):
        (dx, dy), (x, y) = SIDES[r % 4], corners[r % 4]
        for n in range(1, side + 1):
            k = r * side + n - 1
            p.stair(x + dx * n, y + dy * n, r % 4, k)
            if n % 3 == 2:                                   # frei haelt eine Treppe nur zwei Felder weit
                p.cell("foundation", x + dx * n, y + dy * n, k)
        (x, y), k, on = corners[(r + 1) % 4], (r + 1) * side, (r + 1) % 4
        p.floor({(x, y): None}, k, "foundation")
        p.fences({(x, y): None}, k, {(x, y, (r + 2) % 4), (x, y, on)})
        ox, oy = -SIDES[on][0], -SIDES[on][1]                # nach aussen zeigen die Laufrichtung und das Gegenteil der naechsten
        p.item("post", x, y, k, 130 * (dx + ox), 130 * (dy + oy))
        if r % 2 and r < runs - 1:
            p.item("Bench_Wood", x, y, k, ox * 145, oy * 145, on * 90)
    dx, dy = SIDES[on]
    half = side // 2 + 1
    path = {(x + dx * n, y + dy * n): None for n in range(1, half + 1)}
    top = rect(1, 1, side, side, side // 2)
    p.floor(path | top, k, "foundation")
    p.fences(path | top, k, {(x + dx, y + dy, (on + 2) % 4)})
    m, wide = half, 1 if side > 5 else 0                     # Tempel: Dach auf Saeulen, darunter die Statue
    p.pillars([(m + a, m + b) for a in (-wide - 0.5, wide + 0.5) for b in (-wide - 0.5, wide + 0.5)] +
              ([(m + a, m + b) for a in (-1.5, 1.5) for b in (-0.5, 0.5)] + [(m + a, m + b) for a in (-0.5, 0.5) for b in (-1.5, 1.5)] if wide else []), k)
    p.floor(rect(m - wide, m - wide, 2 * wide + 1, 2 * wide + 1), k + 1, "tile")
    p.hip(m - wide, m - wide, 2 * wide + 1, 2 * wide + 1, k + 1)
    p.item("statue", m, m, k, 0, 0, (on + 1) * 90 + 180)
    for a in (-1, 1):
        for b in (-1, 1):
            p.item("post", m + a * (wide + 0.3), m + b * (wide + 0.3), k)
        if wide:
            p.item("tree", m + a * 2.4 * abs(dx), m + a * 2.4 * abs(dy), k)


def bridge(p):
    long, piers = (11, 26, 51)[p.size], 5
    for i, j in rect(0, 0, long, 2):
        p.cell("roof" if i % piers else "foundation", i, j, 0)
        p.edge("fence", i, j, RIGHT if j else LEFT, 0)
    for i in range(0, long, piers):
        for j in range(2):                                   # unter der Fahrbahn stuetzen Boegen
            for step, s in ((1, BACK), (-1, FRONT)):
                if 0 <= i + step < long:
                    p.cell("slope", i + step, j, -1, s * 90 + 180)
    houses = {0, long - 1, *(range(2 * piers, long - piers - 1, 2 * piers) if p.size else ())}
    for i in sorted(houses):                                 # Tore: vier Saeulen, zwei Stockwerke hoch, darueber ein Dach
        p.pillars([(i + a, b) for a in (-0.5, 0.5) for b in (-0.5, 1.5)], 0, 2)
        p.floor(rect(i, 0, 1, 2), 2, "tile")
        for j in range(2):
            p.cell("pyramid", i, j, 2)
        p.put("LanternTop", i * W, W / 2, 2 * H - SLAB)
    for i in range(0, long, piers):
        if i not in houses:
            for j, side in ((0, -1), (1, 1)):                # Laternen auf den uebrigen Pfeilern, dazwischen Baenke
                p.item("post", i, j, 0, 0, 150 * side)
                p.item("Bench_Wood", i, j, 0, 150, 150 * side, -90 * side)
    for j in range(2):
        p.entry(0, j)
        p.entry(long - 1, j, BACK)


def platform(p):
    """Ebener Bauplatz: die Mitte bleibt frei, am Rand Gelaender, Laternen und auf jeder Seite ein Zugang."""
    n = (4, 8, 12)[p.size]
    area, gap = rect(0, 0, n, n), (n // 2 - 1, n // 2)
    p.floor(area)
    border(p, area, n, gap)
    for i in (0, n - 1):
        for j in (0, n - 1):
            p.item("post", i, j, 0, 140 if i else -140, 140 if j else -140)


def border(p, area, n, gap):
    """Gelaender mit einem Zugang in der Mitte jeder Seite."""
    p.walls(area, 0, lambda i, j, s: None if (j if s in (FRONT, BACK) else i) in gap else "fence", "diagonal_fence")
    for s, (dx, dy) in enumerate(SIDES):
        for g in gap:
            p.entry(*(((n - 1) * (dx > 0), g) if dx else (g, (n - 1) * (dy > 0))), s)


def pagoda(p):
    """Jedes zweite Stockwerk ist ein Dach: unten weit ueberstehend, darueber ein Umgang mit Gelaender."""
    tiers = ((3, 1), (5, 3, 1), (7, 5, 3, 1))[p.size]
    mid, k = tiers[0] // 2 + 1, 0
    yard = rect(0, 0, tiers[0] + 2, tiers[0] + 2)
    p.floor(yard)
    p.fences(yard, 0, {(0, mid, FRONT)})
    p.entry(0, mid)
    for wide in tiers:
        lo, end = mid - wide // 2, mid + wide // 2
        room, eaves = rect(lo, lo, wide, wide), rect(lo - 1, lo - 1, wide + 2, wide + 2)
        p.walls(room, k, lambda i, j, s: ("window" if wide == 1 and s != RIGHT else "door") if (j if s in (FRONT, BACK) else i) == mid else
                "wall" if (i + j) % 2 and wide > 3 else "window")
        if wide == 1:
            p.floor(eaves, k + 1, "tile")
            p.hip(lo - 1, lo - 1, 3, 3, k + 1)
            p.ceiling("LanternTop", mid, mid, k)
            break
        p.floor({cell: None for cell in eaves if cell not in room}, k + 1, "tile")
        p.hip(lo - 1, lo - 1, wide + 2, wide + 2, k + 1, flat=1)
        reach = wide / 2                                     # der Dachboden traegt das naechste Stockwerk, das zwei Felder schmaler ist
        core = [(mid + a, mid + b) for a in (2 - reach, reach - 2) for b in (2 - reach, reach - 2)] if wide > 3 else []
        p.pillars(core, k, 2)
        p.pillars([(mid + a, mid + b) for a in (-reach, reach) for b in (-reach, reach)], k + 1)
        for f in (1, 2):
            p.floor(room, k + f, holes=[(mid, mid)])
            p.stair(mid, mid, RIGHT, k + f - 1)
        p.fences(room, k + 2)
        for s in (FRONT, BACK):
            p.edge("fence", mid, mid, s, k + 2)
        for a in (lo - 1, end + 1):
            for b in (lo - 1, end + 1):
                p.ceiling("LanternTop", a, b, k)
        p.against("stand", lo, lo, FRONT, k)
        p.against("chest", end, lo, BACK, k)
        p.against("plant", end, end, BACK, k)
        if wide > 3:
            p.against("shelf", end, lo + 1, BACK, k)
            p.against("cabinet", end, end - 1, BACK, k)
            p.dining(lo + 0.5, lo + 1, k, 90, 2, False)
            p.lounge(lo, end - (wide > 5), FRONT, k)
            p.ceiling("lamp", lo + 1, lo + 1, k)
            p.ceiling("lamp", end - 1, end - 1, k)
        k += 2
    last = tiers[0] + 1
    for j, side in ((0, -1), (last, 1)):
        p.item("post", 0, j, 0, -100, 100 * side)
        p.item("tree", -1.4, j + 0.6 * side, 0)
    for side in (-1, 1):
        p.item("GuardianDogStatue" if p.style == "Japanisch" else "bush", -1, mid + 0.9 * side, 0, 0, 0, 180)
    if p.style == "Japanisch" and p.size:
        p.item("ToriiDecoration", -2.6, mid, 0)


def market(p):
    n = (5, 8, 12)[p.size]
    c = (n - 1) / 2
    gap = sorted({int(c), int(c + 0.5)})
    area = rect(0, 0, n, n, 2 if p.size == 2 else 1)
    p.floor(area)
    border(p, area, n, gap)
    for i, s in ((0, FRONT), (n - 1, BACK)) if p.size else ((0, FRONT),):   # Torbogen
        for j in gap:
            p.edge("gate", i, j, s, 0)
    p.item("well" if p.style == "Holz" else "Fountain", c, c, 0)
    free = [q for q in range(1 + (p.size > 0), n - 1 - (p.size > 0)) if q not in gap]
    low, high = (1, n - 2) if p.size else (0, n - 1)
    stalls = [(q, low, RIGHT) for q in free] + [(q, high, LEFT) for q in free] + [(x, q, s) for q in free for x, s in ((low, BACK), (high, FRONT)) if p.size]
    goods = [("Shelf_Cask_Wood", "Barrel_Wood"), ("shelf", "Box_Wood"), ("cabinet", "Barrel_Wood"), ("FlowerBed", "Plant02_Plant"), ("Shelf_Wood", "Box_Wood")]
    for q, (i, j, s) in enumerate(stalls):
        back = (s + 2) % 4
        p.pillars([(i + a, j + b) for a in (-0.5, 0.5) for b in (-0.5, 0.5)], 0)
        p.cell("tile", i, j, 1)
        p.cell("pyramid", i, j, 1)
        p.edge("window" if q % 2 else "wall", i, j, back, 0)
        for t in (1, 3):
            p.edge("fence", i, j, (s + t) % 4, 0)
        p.against(goods[q % 5][0], i, j, back, 0)
        (dx, dy) = SIDES[s]
        p.item(goods[q % 5][1], i, j, 0, 105 * dx - 100 * dy, 105 * dy + 100 * dx)
        p.ceiling("LanternTop", i, j, 0)
    for a in (-1, 1):
        for b in (-1, 1):
            p.item("post", c + a * 0.8, c + b * 0.8, 0)
            if p.size == 2:
                p.item("tree", c + a * 2.3, c + b * 2.3, 0)
                p.item("Bench_Wood", c + a * 1.4, c + b * 2.3, 0, 0, 0, 0 if a > 0 else 180)
        p.item("Bench_Wood", c + a, c, 0, 0, 0, 90 - 90 * a)


def homestead(p):
    """Hier nur auf ebenem Boden, fuer das Bild. Im Spiel liegt die Farm rund um die Palbox, siehe Architect.farm."""
    import farm                                              # braucht seinerseits dieses Modul
    p.parts = farm.flat(SIZES[p.size], p.style, p.rng.random())


SHAPES = {"Haus": (house, "Eingerichtet, mit Veranda, Balkon und Kamin. Groß eine Villa mit Hof und Turm"),
          "Turm": (tower, "Achteckig, Wendeltreppe innen, oben ein Umgang unter spitzem Dach"),
          "Burg": (castle, "Tor, Wehrgang, Ecktürme, Bergfried. Groß mit Torhaus und Thronsaal"),
          "Pyramide": (pyramid, "Stufentempel mit Prunktreppe. Hinten geht es zur Schatzkammer"),
          "Pagode": (pagoda, "Ein weites Dach über dem anderen, dazwischen Umgänge"),
          "Marktplatz": (market, "Überdachte Stände rund um einen Brunnen"),
          "Labyrinth": (maze, "Jedes Mal ein neues. In den Sackgassen gibt es etwas zu finden"),
          "Himmelstreppe": (stairs, "Im Viereck bis in die Wolken, oben schwebt eine Tempelinsel"),
          "Brücke": (bridge, "Mit Bögen, Laternen und Toren, dorthin wo du hinschaust"),
          "Plattform": (platform, "Ebener Bauplatz mit Geländer und Laternen"),
          "Farm": (homestead, "Rund um deine Palbox, so weit deine Basis reicht: Felder, Weiden, offene Küche, Lager, Betten, Bad und Wege")}


# ---------------------------------------------------------------- Reihenfolge
FLAT = ("foundation", "roof", "tile", "pyramid")
WEDGES = ("wedge", "wedge_roof", "wedge_tile")
WALLS = ("wall", "window", "door", "gate", "triangle", "triangle_top")
SLOPING = ("slope", "stair", "corner", "bevel", "valley")
FREE = 2                                                     # so viele Felder weit traegt sich eine Decke oder Schraege ohne Wand darunter


def joints(part):
    """(unten oder seitlich, oben): die Stellen, an denen sich ein Bauteil mit anderen verbindet, auf 10 cm genau."""
    role, x, y, z, yaw = part[:5]
    a = math.radians(yaw)
    at = lambda dx, dy, up, kind="": (round((x + dx * math.cos(a) - dy * math.sin(a)) / 10), round((y + dx * math.sin(a) + dy * math.cos(a)) / 10), round((z + up) / 10), kind)
    h = W / 2
    if role in FLAT:
        return [at(*s, 0) for s in ((h, 0), (0, h), (-h, 0), (0, -h))] + [at(u, v, 0, "c") for u in (h, -h) for v in (h, -h)], []
    if role in WEDGES:
        return [at(h, 0, 0), at(0, h, 0), at(0, 0, 0, "d"), at(h, h, 0, "c"), at(h, -h, 0, "c"), at(-h, h, 0, "c")], []
    if role in WALLS:
        return [at(0, 0, 0)], [at(0, 0, 2 * H if role == "gate" else H)] if role not in ("triangle", "triangle_top") else []
    if role == "diagonal":
        return [at(0, 0, 0, "d")], [at(0, 0, H, "d")]
    if role == "pillar" or role.lower().endswith(("_pillar", "_pillars")):
        return [at(0, 0, 0, "c")], [at(0, 0, H, "c")]
    if role in ("slope", "stair"):
        return [at(h, 0, 0), at(0, h, H / 2, "s"), at(0, -h, H / 2, "s")], [at(-h, 0, H)]
    if role == "corner":
        return [at(h, 0, 0), at(0, h, 0), at(-h, 0, H / 2, "s"), at(0, -h, H / 2, "s")], []
    if role == "bevel":
        return [at(0, 0, 0, "d"), at(-h, 0, H / 2, "s"), at(0, -h, H / 2, "s")], []
    if role == "diagonal_fence":
        return [at(0, 0, 0, "d")], []
    return ([at(0, 0, 0)], []) if role == "fence" else ([], [])


def structural(role):
    return role in ROLES or role.lower().endswith(("_pillar", "_pillars"))


def rank(part):
    """Von unten nach oben. Treppen und Schraegen erst nach den Gelaendern: ein Gelaender vor einer fertigen Treppe lehnt das Spiel ab,
    ebenso eine Dachspitze auf einer fertigen Decke aus Stein."""
    role, z = part[0], part[3]
    if role in ("foundation", "wedge"):
        return (0, 0) if z >= 0 else (-1, z)
    if not structural(role):
        return 2, z, extent(role)[5] > 10                    # Teppiche vor den Moebeln
    flat = role in ("roof", "tile", "wedge_roof", "wedge_tile")
    level = z - H if flat or role == "pyramid" else z + H if role in SLOPING else z
    return 1, level, 1 if flat else 0.9 if role == "pyramid" else 3 if "fence" in role else 4 if role in SLOPING else 0.5 if role in WALLS else 0


def arrange(parts):
    """(Bauteile in einer Reihenfolge, in der jedes schon Halt findet, Bauteile ohne Halt)"""
    parts = sorted(parts, key=rank)
    held, out, waiting = {}, [], []                          # held: Stelle -> freie Felder bis zur naechsten Stuetze

    def fits(part):
        role = part[0]
        if role in ("foundation", "wedge") or not structural(role):
            return 0
        near = [held[q] for q in joints(part)[0 if role not in SLOPING else 0] if q in held]
        if role in ("slope", "stair", "roof", "tile", "pyramid", "wedge_roof", "wedge_tile", "corner", "bevel", "valley"):
            near += [held[q] for q in joints(part)[1] if q in held]
            best = min(near, default=None)
            return None if best is None or best > FREE else best
        return 0 if near else None

    def take(part, far):
        role = part[0]
        low, high = joints(part)
        for q in low:
            far_here = far + 1 if role not in ("foundation", "wedge") and structural(role) else 0
            held[q] = min(held.get(q, 9), far_here)
        for q in high:
            held[q] = min(held.get(q, 9), 0 if role not in SLOPING else far + 1)
        out.append(part)
    for part in parts:
        far = fits(part)
        if far is None:
            waiting.append(part)
            continue
        take(part, far)
        again = True
        while waiting and again:                             # vielleicht hat dieses Teil einem frueheren Halt gegeben
            again = False
            for w in list(waiting):
                far = fits(w)
                if far is not None:
                    waiting.remove(w)
                    take(w, far)
                    again = True
    return out, waiting


def split(parts):
    """Eine diagonale Wand haelt nur auf der langen Seite eines Dreiecks: volle Felder darunter werden zu zwei Dreiecken."""
    cuts = {p[1:4]: p[4] for p in parts if p[0] in ("diagonal", "diagonal_fence")}
    halves, out = {"foundation": "wedge", "roof": "wedge_roof", "tile": "wedge_tile"}, []
    for p in parts:
        if p[0] in halves and p[1:4] in cuts:
            yaw = (cuts[p[1:4]] - 225) % 360                 # der eine Zentimeter haelt die beiden Haelften auseinander, sonst haetten sie denselben Ort
            out += [(halves[p[0]], *p[1:4], yaw), (halves[p[0]], p[1] + 1, *p[2:4], (yaw + 180) % 360)]
        else:
            out.append(p)
    return out


def unique(parts):
    """Teilen sich zwei Raeume eine Kante, steht dort nur ein Bauteil: lieber die Wand als das Gelaender."""
    taken, out = set(), []
    for p in sorted(parts, key=lambda p: "fence" in p[0]):
        if p[0] in WALLS + ("fence", "diagonal", "diagonal_fence", "pillar"):
            key = "pillar" if p[0] == "pillar" else p[4] % 180 if p[0].startswith("diagonal") else "edge", *(round(v) for v in p[1:4])
            if key in taken:
                continue
            taken.add(key)
        out.append(p)
    return out


def shape(name, size, style="Holz", seed=None):
    """Bauteile einer Form in Baureihenfolge. Vorne liegt bei x = 0. Mit dabei sind Marken der Rolle "entry" fuer Eingaenge, siehe terrain()."""
    plan = Plan(SIZES.index(size), style, random.Random(seed))
    SHAPES[name][0](plan)
    if name == "Farm":                                       # ihre Module sind schon geordnet, die Mitte ist die Palbox
        return plan.parts
    marks = [p for p in plan.parts if p[0] == "entry"]
    out, loose = arrange(split(unique([p for p in plan.parts if p[0] != "entry"])))
    ground = [p for p in out if p[0] in ("foundation", "wedge") and p[3] == 0]
    front, middle = min(p[1] for p in ground) - W / 2, (min(p[2] for p in ground) + max(p[2] for p in ground)) / 2
    return [(p[0], p[1] - front, p[2] - middle, *p[3:]) for p in out + loose + marks]


# ---------------------------------------------------------------- Gelaende
# Hoehen sind auf den Fusspunkt der Figur bezogen. ground: {(x, y): (Hoehe oder None, was dort steht)} auf einem Raster von 2 m
TREE, ROCK, BUILT, STEEP, HANGS = "Bäume", "Felsen", "etwas Gebautes", "ein steiler Hang", "Ende"
DEEP = 1200                   # hoeher als drei Stockwerke wird kein Sockel
ABOVE, PEBBLE = 100, 60       # so hoch liegt der Boden ueber der hoechsten Stelle, sonst wachsen Blumen hindurch (Lavendel wird 90 cm hoch). Kleinere Steine stoeren nicht
SPARE = 0.05                  # dieser Anteil der Flaeche darf an einem Felsen haengen, wenn es nirgends besser geht
STAIRS = 5                    # so viele Treppen fuehren hoechstens vom Eingang hinunter
START = 400                   # so weit vor der Figur beginnt ein Bauwerk, ein Vielfaches des Rasters
NEARBY = [(dx, dy) for dx in (-200, 0, 200) for dy in (-200, 0, 200)]
AROUND = sorted(((dx, dy) for dx in range(-800, 801, 200) for dy in range(-800, 801, 200) if dx or dy), key=lambda d: d[0] ** 2 + d[1] ** 2)


def places(near, far, side):
    """[(Abstand, seitlich)]: Plaetze, die in Frage kommen, der naechste zuerst."""
    return sorted(((x, y) for x in range(near, far + 1, W) for y in range(-side, side + 1, W)), key=lambda q: q[0] + 1.5 * abs(q[1]))


SPOTS = places(START, 6400, 1200)
BRIDGES = places(START + W, 2800, 800)   # vor einer Bruecke braucht die Treppe noch Platz


def snap(x, y):
    return round(x / 200) * 200, round(y / 200) * 200


def heading(yaw):
    return round(math.cos(math.radians(yaw))), round(math.sin(math.radians(yaw)))


def base_cells(parts, road=False):
    """{(x, y)}: Mitten der Felder, die auf dem Boden stehen. road: auch die, die nur darueber schweben."""
    return {snap(*p[1:3]) for p in parts if p[0] in ("foundation", "wedge", "roof" if road else "wedge") and p[3] == 0}


def loose(parts):
    """Was draussen auf der Wiese steht: Buesche, Baeume, Laternen."""
    cells = base_cells(parts, True)
    under = lambda x, y: any(abs(x - cx) <= W / 2 and abs(y - cy) <= W / 2 for cx, cy in cells)
    return [p for p in parts if 0 <= p[3] < 10 and p[0] != "entry" and not structural(p[0]) and not under(p[1], p[2])]


def probes(parts, road=False):
    """(Messpunkte unter dem Haus, Messpunkte drumherum)"""
    inside = {(x + dx, y + dy) for x, y in base_cells(parts, road) for dx, dy in NEARBY}
    around = {snap(p[1], p[2]) for p in loose(parts)}
    for _, x, y, _, yaw in (p for p in parts if p[0] == "entry"):
        dx, dy = heading(yaw)
        around |= {snap(x + dx * (200 + W * n), y + dy * (200 + W * n)) for n in range(STAIRS)}
    return inside, around - inside


def tidy(ground):
    """Traegt fuer Stellen, an denen ein Baum, Fels oder Pal den Boden verdeckt, die Hoehe der Nachbarn ein. Flache Felsen sind auch Boden."""
    out = {}
    for (x, y), (z, kind) in ground.items():
        if kind == "" and z is not None or kind == TREE:     # ein Baum ist nur im Weg, die Hoehe daneben stimmt
            out[x, y] = z, kind
            continue
        around = []
        for dx, dy in AROUND:
            other = ground.get((x + dx, y + dy))
            if other and other[0] is not None and other[1] in ("", TREE, ROCK if kind == ROCK else ""):
                around.append(other[0])
                if len(around) == 8:
                    break
        level = sorted(around)[len(around) // 2] if around else None
        if kind == ROCK and (level is None or abs(z - level) < PEBBLE):
            out[x, y] = z, ""
        else:
            out[x, y] = level, "" if kind == "?" else kind
    return out


def crowded(parts, built):
    """Funktion (Abstand, seitlich, Hoehe), ob dort schon etwas Gebautes steht. built: [(x, y, z)] von allem, was es gibt."""
    body, top = {snap(*p[1:3]) for p in parts if structural(p[0])}, max(p[3] for p in parts) + H
    near = lambda v: range(math.floor(v / 200) * 200 - 200, math.floor(v / 200) * 200 + 401, 200)
    return lambda far, side, high: any(
        high - 600 < z < high + top and any((sx, sy) in body and max(abs(sx - x + far), abs(sy - y + side)) < 330 for sx in near(x - far) for sy in near(y - side))
        for x, y, z in built)


def choose(parts, ground, built, spots=SPOTS):
    """Sucht den naechsten freien Platz: ((Abstand, seitlich, Hoehe des Erdgeschosses), [was sich nicht vermeiden liess])
    oder (None, [was ueberall stoert])."""
    inside, best, why, taken = probes(parts)[0], None, {}, crowded(parts, built)

    def no(reason):
        why[reason] = why.get(reason, 0) + 1
    for n, (far, side) in enumerate(spots):
        seen = [ground.get((x + far, y + side), (None, "")) for x, y in inside]
        levels = [z for z, _ in seen if z is not None]
        if len(levels) < len(seen) * 0.9 or max(levels) - min(levels) > DEEP:   # Abgrund oder noch nicht geladen
            no(STEEP)
            continue
        high, drop = max(levels) + ABOVE, max(levels) - min(levels)
        kinds = [kind for _, kind in seen if kind]
        if BUILT in kinds or taken(far, side, high):
            no(BUILT)
            continue
        if kinds.count(ROCK) > len(seen) * SPARE:
            no(ROCK)
            continue
        if not kinds and drop <= DEEP * 2 / 3:
            return (far, side, high), []
        rank_ = kinds.count(TREE) + 3 * kinds.count(ROCK), drop, n
        if best is None or rank_ < best[0]:
            best = rank_, (far, side, high), sorted(set(kinds))
    return best[1:] if best else (None, sorted(why, key=why.get, reverse=True))


def span(parts, ground, built, spots=BRIDGES):
    """Wie choose, fuer eine Bruecke: Sie schwebt ueber allem, was unter ihr liegt. Ueber der Ebene ist das ein Stockwerk, damit man die Boegen sieht,
    ueber einer Schlucht beginnt sie am Ufer. An beiden Enden fuehren Treppen hinunter, wo der Boden nah genug ist."""
    ground = {q: (z, "" if kind == ROCK else kind) for q, (z, kind) in ground.items()}   # ueber Felsen geht es hinweg
    inside, best, why, taken = probes(parts, True)[0], None, {}, crowded(parts, built)
    last = max(x for x, _ in inside)

    def no(reason):
        why[reason] = why.get(reason, 0) + 1
    for n, (far, side) in enumerate(spots):
        seen = {(x, y): ground.get((x + far, y + side), (None, "")) for x, y in inside}
        levels = [z for z, _ in seen.values() if z is not None]
        ends = [[z for (x, _), (z, _) in seen.items() if abs(x - end) <= W and z is not None] for end in (0, last)]
        if not ends[0]:
            no(STEEP)
            continue
        bank = min(max(e) for e in ends if e)
        gorge = sum(z < bank - 600 for z in levels) + len(seen) - len(levels) > 25   # gut zehn Meter weit
        high = max(levels) + (ABOVE if gorge else H + 5)
        if high - min(ends[0]) > H * (STAIRS - 1):
            no(STEEP)
            continue
        kinds = [kind for _, kind in seen.values() if kind]
        if BUILT in kinds or taken(far, side, high):
            no(BUILT)
            continue
        hangs = not ends[1] or high - min(ends[1]) > H * (STAIRS - 1)
        if not kinds and not hangs:
            return (far, side, high), []
        rank_ = hangs, kinds.count(TREE), n
        if best is None or rank_ < best[0]:
            best = rank_, (far, side, high), sorted(set(kinds)) + [HANGS] * hangs
    return best[1:] if best else (None, sorted(why, key=why.get, reverse=True))


def terrain(parts, height, deep=3):
    """Passt ein Gebaeude ans Gelaende an. height(x, y): Bodenhoehe unter dem Erdgeschoss (negativ) oder None.
    Wo Luft unter den Fundamenten waere, kommen weitere darunter, vor tiefer liegende Eingaenge Treppen, und Buesche ruecken auf den Boden."""
    cells, meadow, out, ways = base_cells(parts), {id(p) for p in loose(parts)}, [], []
    outer = {(x, y) for x, y in cells if any((x + dx * W, y + dy * W) not in cells for dx, dy in SIDES)}
    for _, x, y, z, yaw in (p for p in parts if p[0] == "entry"):
        (dx, dy), steps, below = heading(yaw), [], None
        for n in range(STAIRS + 1):
            sx, sy = x + dx * (200 + W * n), y + dy * (200 + W * n)
            below, edge = height(sx, sy), None if n else height(x, y)   # an der Schwelle selbst kann der Boden tiefer liegen als davor
            below = min(below, edge) if below is not None and edge is not None else below
            if below is None or below > z - H * n - 30:
                break
            steps.append(("stair", sx, sy, z - H * (n + 1), yaw))
            if below < z - H * (n + 1) - 60:
                steps.append(("foundation", sx, sy, z - H * (n + 1), 0))
        if below is not None and below > z - H * STAIRS - 30:   # sonst haengt das Ende in der Luft
            out += steps
            ways += [step[1:3] for step in steps]
    for p in parts:
        role, x, y, z = p[:4]
        if role == "entry":
            continue
        if id(p) in meadow:
            level, box = height(x, y), extent(role)
            wide = max(map(abs, (box[0], box[1], box[3], box[4])))
            if level is None or level < -DEEP or any(abs(x - a) < 210 + wide and abs(y - b) < 210 + wide for a, b in ways):
                continue
            z = min(level, 0) - 3 if level < 60 else level
            out.append((role, x, y, z, *p[4:]))
            continue
        out.append(p)
        if role in ("foundation", "wedge") and z == 0 and snap(x, y) in outer:
            around = [height(snap(x, y)[0] + dx, snap(x, y)[1] + dy) for dx, dy in NEARBY]
            low = min((v for v in around if v is not None), default=0)
            for n in range(1, min(deep, math.ceil((-low - 390) / W)) + 1):
                out.append((role, x, y, -W * n, *p[4:]))
    good, bad = arrange(out)
    return good + bad


# ---------------------------------------------------------------- Schrift und Bilder
FONT = {k: v.split("/") for k, v in {
    "A": ".###./#...#/#...#/#####/#...#/#...#/#...#", "B": "####./#...#/#...#/####./#...#/#...#/####.", "C": ".####/#..../#..../#..../#..../#..../.####",
    "D": "####./#...#/#...#/#...#/#...#/#...#/####.", "E": "#####/#..../#..../####./#..../#..../#####", "F": "#####/#..../#..../####./#..../#..../#....",
    "G": ".####/#..../#..../#..##/#...#/#...#/.###.", "H": "#...#/#...#/#...#/#####/#...#/#...#/#...#", "I": "###/.#./.#./.#./.#./.#./###",
    "J": "..###/...#./...#./...#./...#./#..#./.##..", "K": "#...#/#..#./#.#../##.../#.#../#..#./#...#", "L": "#..../#..../#..../#..../#..../#..../#####",
    "M": "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#", "N": "#...#/##..#/#.#.#/#..##/#...#/#...#/#...#", "O": ".###./#...#/#...#/#...#/#...#/#...#/.###.",
    "P": "####./#...#/#...#/####./#..../#..../#....", "Q": ".###./#...#/#...#/#...#/#.#.#/#..#./.##.#", "R": "####./#...#/#...#/####./#.#../#..#./#...#",
    "S": ".####/#..../#..../.###./....#/....#/####.", "T": "#####/..#../..#../..#../..#../..#../..#..", "U": "#...#/#...#/#...#/#...#/#...#/#...#/.###.",
    "V": "#...#/#...#/#...#/#...#/#...#/.#.#./..#..", "W": "#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...#", "X": "#...#/#...#/.#.#./..#../.#.#./#...#/#...#",
    "Y": "#...#/#...#/.#.#./..#../..#../..#../..#..", "Z": "#####/....#/...#./..#../.#.../#..../#####", "Ä": "#...#/...../.###./#...#/#####/#...#/#...#",
    "Ö": "#...#/...../.###./#...#/#...#/#...#/.###.", "Ü": "#...#/...../#...#/#...#/#...#/#...#/.###.", "ß": ".##../#..#./#..#./#.#../#..#./#..#./#.#..",
    "0": ".###./#...#/#..##/#.#.#/##..#/#...#/.###.", "1": "..#/.##/#.#/..#/..#/..#/..#", "2": ".###./#...#/....#/...#./..#../.#.../#####",
    "3": "####./....#/....#/.###./....#/....#/####.", "4": "#...#/#...#/#...#/#####/....#/....#/....#", "5": "#####/#..../####./....#/....#/#...#/.###.",
    "6": ".###./#..../#..../####./#...#/#...#/.###.", "7": "#####/....#/...#./..#../..#../..#../..#..", "8": ".###./#...#/#...#/.###./#...#/#...#/.###.",
    "9": ".###./#...#/#...#/.####/....#/....#/.###.", "!": "#/#/#/#/#/./#", "?": ".###./#...#/....#/...#./..#../...../..#..", ".": "./././././././#"[:-2],
    ",": "../../../../../.#/#.", "-": ".../.../.../###/.../.../...", "+": "...../..#../..#../#####/..#../..#../.....", ":": "././#/./#/./.",
    " ": ".../.../.../.../.../.../...", "'": "#/#/./././././"[:-1], "/": "....#/....#/...#./..#../.#.../#..../#....", "#": ".#.#./.#.#./#####/.#.#./#####/.#.#./.#.#.",
    "♥": ".#.#./#####/#####/#####/.###./..#../.....", "_": ".../.../.../.../.../.../###", "&": ".##../#..#./#..#./.##../#.#.#/#..#./.##.#",
    "=": "...../...../#####/...../#####/...../.....", "(": ".#/#./#./#./#./#./.#", ")": "#./.#/.#/.#/.#/.#/#."}.items()}
FONT["."] = [".", ".", ".", ".", ".", ".", "#"]
MAX_LETTERS, MAX_PIXELS = 16, 32


def text(words):
    """Bildpunkte einer Schrift: Zeilen aus True/False, von oben nach unten."""
    letters = [FONT[c] for c in (c if c in FONT else c.upper() for c in words) if c in FONT]
    return [[dot == "#" for k, letter in enumerate(letters) for dot in ("." if k else "") + letter[row]] for row in range(7)] if letters else []


def blocks(pixels):
    """Stellt Bildpunkte als schwebende Wand aus Wuerfeln auf. pixels: Zeilen aus True/False/None oder Farben (r, g, b)."""
    high, wide = len(pixels), max(map(len, pixels), default=0)
    return [("foundation", W / 2, (c - (wide - 1) / 2) * W, (high - r) * W, 0) + ((dot,) if isinstance(dot, tuple) else ())
            for r in range(high - 1, -1, -1) for c, dot in enumerate(pixels[r]) if dot]


def load(path):
    """Bildpunkte einer Bilddatei: Zeilen aus (r, g, b), wie das Spiel Farben rechnet, durchsichtige Stellen sind None."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            image = image.convert("RGBA")
            image = image.resize(shrink(*image.size))
    except ImportError:
        raise TrainerError("Für Bilder fehlt noch Pillow: python -m pip install pillow") from None
    except (OSError, ValueError):
        raise TrainerError("Diese Datei ist kein Bild, das ich lesen kann") from None
    wide, high = image.size
    dots = list(image.getdata())
    return [[tuple(round((c / 255) ** 2.2, 3) for c in dot[:3]) if dot[3] > 127 else None for dot in dots[y * wide:(y + 1) * wide]] for y in range(high)]


def shrink(width, height, limit=MAX_PIXELS):
    """Groesse, auf die ein Bild verkleinert wird, ohne es zu verzerren."""
    scale = min(1, limit / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))
