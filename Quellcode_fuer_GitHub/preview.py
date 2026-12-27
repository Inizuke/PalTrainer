"""Malt ein Gebaeude aus shapes als kleines Bild: schraeg von vorn, mit richtiger Verdeckung, Schatten und leuchtenden Lampen.

Jedes Bauteil besteht hier nur aus ein paar ebenen Flaechen. Ein Tiefenpuffer entscheidet fuer jeden Bildpunkt, welche davon vorn liegt.
"""
import functools
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import shapes
from shapes import H, W

TURN, TILT, FINE = 215, 30, 2     # Blickrichtung, Neigung, so viele Bildpunkte je Bildpunkt des fertigen Bildes
PLINTH = 45                       # so viel Fundament schaut aus dem Boden
SUN = np.array((-0.42, -0.24, 0.87))
GRASS, NIGHT = (92, 128, 66), (30, 34, 28)
R = W / 2
GLOWS = ("Lantern", "Torch", "Candle", "FireStand", "FirePlace", "Andon", "Irori")
# Wand, Boden, Dach, Sockel, Balken und Rahmen, Deckkraft der Flaechen
PAINT = {"Holz": ((134, 98, 68), (178, 136, 92), (190, 84, 52), (110, 78, 54), (92, 64, 44), 1),
         "Stein": ((156, 157, 162), (174, 175, 180), (112, 98, 104), (122, 124, 130), (108, 110, 116), 1),
         "Metall": ((150, 112, 90), (134, 126, 122), (104, 88, 84), (92, 84, 82), (88, 72, 64), 1),
         "Glas": ((126, 206, 178), (112, 184, 160), (92, 166, 144), (70, 128, 112), (196, 232, 220), 0.45),
         "Japanisch": ((228, 222, 208), (134, 148, 82), (78, 88, 100), (104, 92, 78), (86, 64, 50), 1),
         "Zukunft": ((232, 235, 240), (208, 213, 220), (186, 194, 206), (48, 64, 108), (96, 190, 222), 1),
         "Antik": ((198, 199, 192), (184, 186, 180), (164, 168, 166), (140, 144, 142), (92, 200, 208), 1)}
DARK, PANE = (52, 40, 34), (150, 190, 205)


# ---------------------------------------------------------------- Flaechen eines Bauteils, um seinen Mittelpunkt: [(Ecken, Farbe, Deckkraft)]
def box(x0, y0, z0, x1, y1, z1, color, solid=1):
    a, b, c, d, e, f, g, h = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    return [(q, color, solid) for q in ((a, b, d, c), (e, g, h, f), (a, e, f, b), (c, d, h, g), (b, f, h, d), (a, c, g, e))]


def prism(corners, z0, z1, color, solid=1):
    """Senkrechter Koerper ueber einer Grundflaeche."""
    low, high = [(x, y, z0) for x, y in corners], [(x, y, z1) for x, y in corners]
    n = len(corners)
    return [(high, color, solid), (low[::-1], color, solid)] + [((low[i], low[(i + 1) % n], high[(i + 1) % n], high[i]), color, solid) for i in range(n)]


def panel(half, z1, holes, color, solid, trim, thick=12):
    """Wand quer zu x mit einem Loch: (halbe Breite, unten, oben, Fuellung) oder ganz zu. Oben und unten laeuft ein Balken."""
    out = []
    if holes:
        y, low, high, fill, dense = holes
        out += box(-thick, -half, 0, thick, -y, z1, color, solid) + box(-thick, y, 0, thick, half, z1, color, solid)
        out += box(-thick, -y, high, thick, y, z1, color, solid) + (box(-thick, -y, 0, thick, y, low, color, solid) if low else [])
        for side in (-1, 1):
            out += box(-thick - 4, side * y - 7, low, thick + 4, side * y + 7, high, trim)
        out += box(-thick - 4, -y - 7, high - 6, thick + 4, y + 7, high + 8, trim)
        if fill:
            out += box(-3, -y, low, 3, y, high, fill, dense)
    else:
        out += box(-thick, -half, 0, thick, half, z1, color, solid)
    return out + box(-thick - 3, -half, 0, thick + 3, half, 14, trim) + box(-thick - 3, -half, z1 - 14, thick + 3, half, z1, trim)


def railing(half, color):
    out = box(-6, -half, 84, 6, half, 98, color) + box(-5, -half, 40, 5, half, 50, color)
    for y in np.linspace(-half + 8, half - 8, 4):
        out += box(-7, y - 7, 0, 7, y + 7, 92, color)
    return out


def ball(x, y, z, r, tall, color):
    """Baumkrone: zwei Kraenze und zwei Kappen."""
    ring = lambda f, up: [(x + r * f * math.cos(a), y + r * f * math.sin(a), z + tall * up) for a in np.arange(7) * math.tau / 7]
    rows = [ring(0.55, -0.8), ring(1, -0.15), ring(0.8, 0.5), ring(0.35, 0.93)]
    out = [(rows[0][::-1], color, 1), (rows[-1], color, 1)]
    for low, high in zip(rows, rows[1:]):
        out += [((low[i], low[(i + 1) % 7], high[(i + 1) % 7], high[i]), color, 1) for i in range(7)]
    return out


@functools.lru_cache(4096)
def faces(role, style):
    wall, floor, roof, base, trim, solid = PAINT[style]
    corner = ((R, -R), (R, R), (-R, R))
    if role == "foundation":
        return box(-R, -R, -PLINTH, R, R, -14, base, 1) + box(-R, -R, -14, R, R, 0, floor, 1)
    if role == "wedge":
        return prism(corner, -PLINTH, 0, floor)
    if role in ("roof", "tile"):
        return box(-R, -R, -30, R, R, 0, roof if role == "tile" else floor, solid)
    if role in ("wedge_roof", "wedge_tile"):
        return prism(corner, -30, 0, roof if role == "wedge_tile" else floor, solid)
    if role in ("wall", "diagonal"):
        return panel(R if role == "wall" else R * math.sqrt(2), H, None, wall, solid, trim)
    if role == "window":
        return panel(R, H, (72, 105, 225, PANE, 0.55), wall, solid, trim)
    if role == "door":
        return panel(R, H, (62, 0, 232, DARK, 1), wall, solid, trim)
    if role == "gate":
        return panel(R, 2 * H, (130, 0, 460, None, 1), wall, solid, trim, 16)
    if role in ("triangle", "triangle_top"):
        side = ((-R, 0), (R, 0), (R, H)) if role == "triangle" else ((-R, 0), (R, H), (-R, H))
        out = [([(x, y, z) for y, z in side][::k], wall, solid) for x, k in ((-12, -1), (12, 1))]
        return out + [([(-12, *side[0]), (12, *side[0]), (12, *side[2]), (-12, *side[2])], trim, 1)]
    if role in ("fence", "diagonal_fence"):
        return railing(R if role == "fence" else R * math.sqrt(2), trim if solid == 1 and style != "Zukunft" else wall)
    if role == "pillar" or role.lower().endswith(("_pillar", "_pillars")):
        color = PAINT["Stein"][0] if role != "pillar" else trim if style in ("Holz", "Japanisch", "Metall") else wall
        return box(-20, -20, 0, 20, 20, H, color) + box(-27, -27, 0, 27, 27, 22, color) + box(-27, -27, H - 22, 27, 27, H, color)
    if role == "pyramid":
        rim, top = ((-215, -215, -12), (215, -215, -12), (215, 215, -12), (-215, 215, -12)), (0, 0, 165)
        return [((rim[i], rim[(i + 1) % 4], top), roof, solid) for i in range(4)] + [(rim[::-1], trim, solid)]
    if role == "slope":
        top, low = ((-R, H), (R + 12, -8)), ((R + 12, -34), (-R, H - 26))
        side = lambda y: [(x, y, z) for x, z in top + low]
        out = [([(-R, -R, H), (R + 12, -R, -8), (R + 12, R, -8), (-R, R, H)], roof, solid), ([(-R, R, H - 26), (R + 12, R, -34), (R + 12, -R, -34), (-R, -R, H - 26)], trim, solid)]
        return out + [(side(-R)[::-1], trim, 1), (side(R), trim, 1), ([(R + 12, -R, -34), (R + 12, R, -34), (R + 12, R, -8), (R + 12, -R, -8)], trim, 1)]
    if role == "corner":
        e = R + 12
        return [([(-R, -R, H), (e, -R, -8), (e, e, -8)], roof, solid), ([(-R, -R, H), (e, e, -8), (-R, e, -8)], roof, solid),
                ([(e, -R, -34), (e, e, -34), (e, e, -8), (e, -R, -8)], trim, 1), ([(e, e, -34), (-R, e, -34), (-R, e, -8), (e, e, -8)], trim, 1)]
    if role == "bevel":
        return [([(-R, -R, H), (R, -R, -4), (-R, R, -4)], roof, solid), ([(R, -R, -30), (-R, R, -30), (-R, R, -4), (R, -R, -4)], trim, 1)]
    if role == "stair":
        out, n = [], 7
        for k in range(n):
            x, z = R - (k + 1) * W / n, (k + 1) * H / n
            out += box(x, -R + 12, max(z - 70, 0), x + W / n + 4, R - 12, z, floor, solid if solid < 1 else 1)
        return out
    return furniture(role)


def furniture(item):
    look = shapes.boxes().get(item)
    if not look:
        return []
    color = tuple(min(int(int(look[0][k:k + 2], 16) * 1.15) + 8, 255) for k in (0, 2, 4))
    if item.startswith(("FurnitureTree", "FurnitureBush")):
        x0, y0, z0, x1, y1, z1 = shapes.extent(item)
        wide, tall = (x1 - x0 + y1 - y0) / 4 * 0.85, z1 - z0
        if "Tree" not in item:
            return ball(0, 0, tall * 0.45, wide, tall * 0.55, color)
        stem = box(-14, -14, 0, 14, 14, tall * 0.5, (104, 78, 56))
        return stem + ball(0, 0, tall * 0.5, wide, tall * 0.26, color) + ball(wide * 0.1, -wide * 0.1, tall * 0.76, wide * 0.7, tall * 0.24, color)
    if item == "ToriiDecoration":                            # der grobe Kasten waere eine Mauer
        parts = [(-34, side * 380 - 38, 0, 34, side * 380 + 38, 690) for side in (-1, 1)] + [(-30, -460, 500, 30, 460, 560), (-58, -544, 690, 58, 533, 798)]
        return [side for b in parts for side in box(*b, color)]
    return [side for b in look[1:] for side in box(*b, color)]


# ---------------------------------------------------------------- Malen
def camera():
    a, b = math.radians(TURN), math.radians(TILT)
    ahead = np.array((-math.cos(a) * math.cos(b), -math.sin(a) * math.cos(b), -math.sin(b)))
    right = np.array((-ahead[1], ahead[0], 0)) / math.cos(b)
    return np.array((right, np.cross(ahead, right), -ahead))   # rechts, oben, zum Betrachter hin


def scene(parts, style):
    """([(Ecken in der Welt, Normale, Farbe, Deckkraft, Bauteil)], [Lampen])"""
    out, lamps, names = [], [], shapes.STYLES[style]
    turns = {}
    for n, (role, x, y, z, yaw, *_) in enumerate(parts):
        a = math.radians(yaw)
        turn = turns.setdefault(yaw, np.array(((math.cos(a), math.sin(a), 0), (-math.sin(a), math.cos(a), 0), (0, 0, 1))))
        for corners, color, solid in faces(role if role in names or not role.lower().endswith("_foundation") else "foundation", style):
            p = np.array(corners, float) @ turn + (x, y, z)
            normal = np.cross(p[1] - p[0], p[2] - p[0])
            out.append((p, normal / (np.linalg.norm(normal) or 1), color, solid, n))
        if role not in names and any(word in role for word in GLOWS):
            box_ = shapes.extent(role)
            lamps.append((x, y, z + (box_[2] + box_[5]) / 2 + (box_[5] - box_[2]) * 0.2, 1.6 if "Fire" in role else 1))
    return out, lamps


def draw(parts, style, wide, high, back):
    view = camera()
    flat, lamps = scene(parts, style)
    every = np.concatenate([p for p, *_ in flat] + [meadow(flat, 60)]) @ view.T
    low, top = every.min(axis=0), every.max(axis=0)
    w, h = wide * FINE, high * FINE
    scale = min((w - 16 * FINE) / (top[0] - low[0]), (h - 14 * FINE) / (top[1] - low[1]))
    move = np.array((w / 2 - (low[0] + top[0]) / 2 * scale, h / 2 + (low[1] + top[1]) / 2 * scale))
    place = lambda p: (lambda q: np.column_stack((q[:, 0] * scale + move[0], move[1] - q[:, 1] * scale, q[:, 2])))(np.asarray(p, float) @ view.T)
    image = np.asarray(ground(flat, place, w, h, back), np.float32).copy()
    depth, group = np.full((h, w), -1e9, np.float32), np.full((h, w), -1, np.int32)
    glass = []
    for p, normal, color, solid, n in flat:
        if normal @ view[2] <= 0.001:                        # Rueckseite
            continue
        q = place(p)
        light = 0.62 + 0.42 * max(normal @ SUN, 0) + 0.05 * normal[2] + (n * 7919 % 13 - 6) * 0.004
        shade = np.minimum(np.array(color, np.float32) * light, 255)
        if solid < 1:
            glass.append((q[:, 2].mean(), n, q, shade, solid))
        else:
            fill(image, depth, group, q, shade, 1, n * 8 + int(abs(normal[0]) > 0.6) + 2 * int(abs(normal[1]) > 0.6))
    edges(image, depth, group)
    for _, n, q, shade, solid in sorted(glass, key=lambda x: x[0]):
        fill(image, depth, group, q, shade, solid, n)
    image = shine(image, depth, [(place([lamp[:3]])[0], lamp[3]) for lamp in lamps], scale)
    return Image.fromarray(np.clip(image, 0, 255).astype(np.uint8)).resize((wide, high), Image.LANCZOS)


def fill(image, depth, group, q, shade, solid, mark):
    """Fuellt eine ebene, nach aussen gewoelbte Flaeche, wo nichts davor liegt."""
    h, w = depth.shape
    x0, y0 = max(int(q[:, 0].min()), 0), max(int(q[:, 1].min()), 0)
    x1, y1 = min(int(q[:, 0].max()) + 2, w), min(int(q[:, 1].max()) + 2, h)
    if x0 >= x1 or y0 >= y1:
        return
    a, b, c = q[0], q[1], q[2]
    area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if abs(area) < 1e-6:
        return
    x, y = np.arange(x0, x1, dtype=np.float32) + 0.5, np.arange(y0, y1, dtype=np.float32)[:, None] + 0.5
    inside, n = None, len(q)
    for i in range(n):
        (ax, ay, _), (bx, by, _) = q[i], q[(i + 1) % n]
        side = ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) * math.copysign(1, area) >= -0.35 * (abs(bx - ax) + abs(by - ay))
        inside = side if inside is None else inside & side
    dx = ((b[2] - a[2]) * (c[1] - a[1]) - (c[2] - a[2]) * (b[1] - a[1])) / area
    dy = ((c[2] - a[2]) * (b[0] - a[0]) - (b[2] - a[2]) * (c[0] - a[0])) / area
    far = a[2] + dx * (x - a[0]) + dy * (y - a[1])
    part = np.s_[y0:y1, x0:x1]
    inside &= far > depth[part]
    if solid < 1:
        image[part][inside] = image[part][inside] * (1 - solid) + shade * solid
    else:
        image[part][inside], depth[part][inside], group[part][inside] = shade, far[inside], mark


def edges(image, depth, group):
    """Zieht feine Linien nach, wo ein Bauteil vor einem anderen steht."""
    for axis in (0, 1):
        step = np.abs(np.diff(depth, axis=axis))
        line = (np.diff(group, axis=axis) != 0) * 0.1 + (step > 45) * 0.22
        part = np.s_[1:, :] if axis == 0 else np.s_[:, 1:]
        image[part] *= (1 - line)[..., None]


def meadow(flat, more):
    """Ecken der Wiese, more: so weit reicht sie ueber alles hinaus, was am Boden steht."""
    foot = np.concatenate([p[:, :2] for p, *_ in flat if p[:, 2].min() < H])
    (x0, y0), (x1, y1) = foot.min(axis=0) - more, foot.max(axis=0) + more
    return np.array([(x0, y0, -PLINTH), (x1, y0, -PLINTH), (x1, y1, -PLINTH), (x0, y1, -PLINTH)], float)


def ground(flat, place, w, h, back):
    """Eine Wiese unter dem Haus mit seinem Schatten."""
    plate, dark, picture = Image.new("L", (w, h)), Image.new("L", (w, h)), Image.new("RGB", (w, h), back)
    ImageDraw.Draw(plate).polygon([tuple(q[:2]) for q in place(meadow(flat, 160))], fill=255)
    pen = ImageDraw.Draw(dark)
    for p, normal, _, _, _ in flat:
        if normal @ SUN > 0.05 and p[:, 2].min() < 4000:
            up = (p[:, 2] + PLINTH)[:, None]
            cast = p - up * (SUN / SUN[2])
            pen.polygon([tuple(q[:2]) for q in place(cast)], fill=120)
    picture.paste(GRASS, mask=plate.filter(ImageFilter.GaussianBlur(5 * FINE)))
    shadow = Image.composite(dark.filter(ImageFilter.GaussianBlur(1.5 * FINE)), Image.new("L", (w, h)), plate.filter(ImageFilter.GaussianBlur(5 * FINE)))
    picture.paste(NIGHT, mask=shadow)
    return picture


def shine(image, depth, lamps, scale):
    """Warmer Schein um jede Lampe, die man sieht."""
    h, w = depth.shape
    for (x, y, far), power in lamps:
        r = max(150 * scale * power, 5 * FINE)
        x0, x1, y0, y1 = max(int(x - r), 0), min(int(x + r) + 1, w), max(int(y - r), 0), min(int(y + r) + 1, h)
        if x0 >= x1 or y0 >= y1 or not (0 <= int(y) < h and 0 <= int(x) < w) or depth[int(y), int(x)] > far + 60:
            continue
        gap = np.hypot(np.arange(x0, x1) - x, (np.arange(y0, y1) - y)[:, None]) / r
        glow = np.clip(1 - gap, 0, 1) ** 2 * 0.55 + (gap < 0.13) * 0.4
        image[y0:y1, x0:x1] += glow[..., None] * np.array((255, 196, 104), np.float32)
    return image


# ---------------------------------------------------------------- fuer die Oberflaeche
@functools.lru_cache(64)
def picture(name, size, style, wide, high, back=(24, 26, 32)):
    return draw([p for p in shapes.shape(name, size, style, 1) if p[0] != "entry"], style, wide, high, back)


@functools.lru_cache(256)
def facts(name, size, style):
    """(Anzahl Bauteile, Tiefe, Breite, Hoehe in Metern)"""
    parts = [p for p in shapes.shape(name, size, style, 1) if p[0] != "entry"]
    body = [p for p in parts if p[0] in shapes.FLAT + shapes.WEDGES + shapes.SLOPING]
    deep, wide = ((max(p[k] for p in body) - min(p[k] for p in body) + W) / 100 for k in (1, 2))
    return len(parts), round(deep), round(wide), round((max(p[3] for p in body) + H) / 100)
