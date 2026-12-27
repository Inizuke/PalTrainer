"""Kleine Bilder der Pals. Sie kommen einmal aus dem laufenden Spiel und liegen danach im Ordner icons, eine Datei je Art."""
import base64
import contextlib
import io
import struct
import threading
import time
import tkinter as tk

from invoker import CallError, Gone
from paths import DATA
from widgets import CARD, FIELD, HOVER, paw

FOLDER = DATA / "icons"
TABLE, LIBRARY = "DT_PalCharacterIconDataTable", "KismetRenderingLibrary"
CELL, SIDE = 64, 4              # Kantenlaenge eines Bildes, Bilder je Reihe und Spalte eines Blatts
PAUSE = 0.05                    # zwischen zwei Bildern, sonst ruckelt das Spiel
MAX_TROUBLE = 5                 # nach so vielen Fehlern ist fuer diesen Lauf Schluss
ROOT, DEAD = 1 << 30, 3 << 28   # Objekttabelle: nicht aufraeumen, wird gerade aufgeraeumt


def file(species):
    return FOLDER / f"{species.lower()}.png"


# ---------------------------------------------------------------- Spiel
def fetch(g, p, wanted, go=lambda: True, trouble=print):
    """Zeichnet die Bilder der Arten auf ein Blatt im Spiel, liest es einmal aus und speichert sie. {Art: hat ein Bild}
    Sobald go() False liefert, kommt nichts mehr dazu. Jedes Auslesen kostet das Spiel dauerhaft den Speicher eines Blatts."""
    from PIL import Image
    ue, inv, out, drawn, size = g.ue, g.inv, {}, [], CELL * SIDE
    rows, same = {}, {}
    for species, row in g.table(TABLE).items():  # Alphas und Varianten teilen sich ein Bild
        rows[species.lower()] = row, same.setdefault(asset(g, row)[1], [])
        rows[species.lower()][1].append(species.lower())
    call = lambda name, **args: inv.static(LIBRARY, name, WorldContextObject=p.pawn, **args)
    area = call("CreateRenderTarget2D", Width=size, Height=size, Format=3, ClearColor=bytes(16), bAutoGenerateMipMaps=0)
    with held(ue, area):
        try:
            begun = call("BeginDrawCanvasToRenderTarget", TextureRenderTarget=area)
            call("EndDrawCanvasToRenderTarget", Context=begun["Context"])
            call("ClearRenderTarget2D", TextureRenderTarget=area, ClearColor=bytes(16))
            for species in map(str.lower, wanted[:SIDE * SIDE]):
                if not go():
                    break
                if species in out:
                    continue
                row, group = rows.get(species, (0, [species]))
                try:
                    fine = bool(row) and draw(g, p, row, area, begun["Canvas"], len(drawn))
                except Exception:
                    if not g.same_player(p):
                        raise
                    fine = trouble(f"Bild von {species}") or False
                out.update(dict.fromkeys(group, fine))
                if fine:
                    drawn.append(group)
                time.sleep(PAUSE)
            if drawn:
                at, count, _ = struct.unpack("<Qii", call("ReadRenderTarget", TextureRenderTarget=area, bNormalize=1)["OutSamples"])
                sheet = Image.frombytes("RGBA", (size, size), ue.read(at, 4 * count), "raw", "BGRA")
                FOLDER.mkdir(exist_ok=True)
                for i, group in enumerate(drawn):
                    x, y = i % SIDE * CELL, i // SIDE * CELL
                    for species in group:
                        sheet.crop((x, y, x + CELL, y + CELL)).save(file(species))
        finally:
            inv.static(LIBRARY, "ReleaseRenderTarget2D", TextureRenderTarget=area)
    return out


def asset(g, row):
    """(Verweis auf das Bild einer Tabellenzeile, Paket und Name darin). Vorne merkt sich der Verweis, was schon geladen ist, das zaehlt nicht."""
    ue = g.ue
    offset, field = ue.props(ue.row_struct(g._tables[TABLE]))["Icon"]
    raw = ue.read(row + offset, ue.i32(field + ue.layout.p_size))
    return raw, raw[-32:-16]


def draw(g, p, row, area, canvas, spot):
    """Laedt das Bild einer Tabellenzeile und zeichnet es in ein Feld des Blatts. False, wenn das Spiel nur einen Platzhalter hat."""
    ue, library, pair = g.ue, g.inv.library(LIBRARY), lambda a, b: struct.pack("<2d", a, b)
    image = g.inv.static("KismetSystemLibrary", "LoadAsset_Blocking", Asset=asset(g, row)[0])
    if not image:
        return False
    with held(ue, image):
        if "dummy" in ue.name(image).lower():
            return False
        g.inv.chain(
            (library, "BeginDrawCanvasToRenderTarget", {"WorldContextObject": p.pawn, "TextureRenderTarget": area}),
            (canvas, "K2_DrawTexture", {"RenderTexture": image, "ScreenPosition": pair(spot % SIDE * CELL, spot // SIDE * CELL),
                                        "ScreenSize": pair(CELL, CELL), "CoordinateSize": pair(1, 1), "PivotPoint": pair(0.5, 0.5),
                                        "RenderColor": struct.pack("<4f", 1, 1, 1, 1), "BlendMode": 0}),
            (library, "EndDrawCanvasToRenderTarget", {"WorldContextObject": p.pawn, "Context": struct.pack("<QQ", area, 0)}))
    return True


@contextlib.contextmanager
def held(ue, obj):
    """Solange raeumt das Spiel das Objekt nicht weg, sonst stuerzt es mitten in der Arbeit ab."""
    item = ue.item(obj)
    if not item:
        raise Gone("Objekt existiert nicht mehr")
    at = item + ue.layout.item_flags
    before = ue.u32(at)
    ue.write(at, struct.pack("<I", before | ROOT))
    try:
        if ue.item(obj) != item or ue.u32(at) & DEAD:
            raise CallError("Objekt wird gerade aufgeräumt")
        yield
    finally:
        if ue.item(obj) == item and not before & ROOT:
            ue.write(at, struct.pack("<I", ue.u32(at) & ~ROOT))


# ---------------------------------------------------------------- Oberflaeche
class Icons:
    """Gibt der Oberflaeche die gespeicherten Bilder und holt fehlende. Bis dahin steht dort eine Pfote."""

    def __init__(self):
        self.ready = {f.stem for f in FOLDER.glob("*.png")}
        self.without, self.trouble, self.images, self.thread = set(), 0, {}, None

    def get(self, species, size):
        key = (species or "").lower()
        if key in self.ready and (key, size) not in self.images:
            try:
                self.images[key, size] = load(file(key), size)
            except ImportError:  # kein Pillow
                self.ready.clear()
            except (OSError, ValueError, tk.TclError):  # Datei geloescht oder kaputt: neu holen
                self.ready.discard(key)
                file(key).unlink(missing_ok=True)
        if (key, size) in self.images:
            return self.images[key, size]
        if ("", size) not in self.images:
            self.images["", size] = paw(size, HOVER, CARD, FIELD)
        return self.images["", size]

    def collect(self, g, p, species, go, done, log):
        """Holt das naechste Blatt in einem eigenen Thread, das Wichtigste steht vorne. Danach done({Art: hat ein Bild})."""
        if self.trouble >= MAX_TROUBLE or self.thread and self.thread.is_alive():
            return
        known = self.ready | self.without
        wanted = list(dict.fromkeys(s for s in species if s and s.lower() not in known))[:SIDE * SIDE]
        if not wanted:
            return

        def trouble(what):
            self.trouble += 1
            log(what)

        def work():
            try:
                done(fetch(g, p, wanted, go, trouble))
            except Exception:
                if go():  # sonst wechselt gerade die Welt oder der Trainer geht zu
                    trouble("Bilder der Pals")
        self.thread = threading.Thread(target=work)  # kein daemon: das Blatt muss auch beim Beenden noch freigegeben werden
        self.thread.start()

    def add(self, found):
        for species, fine in found.items():
            (self.ready if fine else self.without).add(species)


def load(path, size):
    """Bild auf einem helleren Feld mit runden Ecken, sonst gehen dunkle Pals im dunklen Fenster unter."""
    from PIL import Image, ImageDraw
    with Image.open(path) as image:
        small = image.convert("RGBA").resize((size, size), Image.LANCZOS)
    shape = Image.new("L", (size * 4, size * 4))
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), size * 1.1, 255)
    back = Image.alpha_composite(Image.new("RGBA", (size, size), HOVER), small)
    back.putalpha(shape.resize((size, size), Image.LANCZOS))
    data = io.BytesIO()
    back.save(data, "PNG")
    return tk.PhotoImage(data=base64.b64encode(data.getvalue()))
