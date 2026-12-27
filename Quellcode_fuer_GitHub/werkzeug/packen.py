"""Packt den Trainer zum Weitergeben: packen.py [Zielordner]. Ergebnis ist PalTrainer_<Fassung>.zip, das ohne Installation laeuft.

Eigenes (Einstellungen, Orte, Bauplaene, Spielstaende) und Bilder aus dem Spiel bleiben draussen.
"""
import ast
import getpass
import pathlib
import re
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
CODE, RUNTIME = HERE.parent, HERE / "laufzeit" / "python"
sys.path.insert(0, str(CODE))
from paths import VERSION  # noqa: E402

DATA = "objekte.json", "bauteile.json", "bedarf.json", "english.json"   # gemessene Werte, gelten fuer alle
START_VALUES = "angriffe.json",               # schreibt der Trainer beim Spielen selbst weiter
SECRET = [re.escape(getpass.getuser()).encode(), rb"7656119\d{10}", rb"[\w.]+@(?:hotmail|gmail|outlook|gmx|web)\.\w+", rb"C:[\\/]+Users[\\/]+\w"]


def modules():
    """Alles, was starter.py direkt oder ueber andere Module laedt."""
    seen, todo = set(), ["starter"]
    while todo:
        name = todo.pop()
        file = CODE / f"{name}.py"
        if name in seen or not file.exists():
            continue
        seen.add(name)
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            todo += [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
    return sorted(seen)


def files():
    names = modules()
    spare = {f.stem for f in CODE.glob("*.py")} - set(names)
    if spare:
        print("Nicht dabei, weil sie niemand laedt:", *sorted(spare))
    yield CODE / "start.bat", "start.bat"
    for name in ("LIESMICH.txt", "README.txt", "ANLEITUNG.txt", "GUIDE.txt"):
        yield CODE / name, name
    for name in names:
        yield CODE / f"{name}.py", f"programm/{name}.py"
    for name in DATA:
        if (CODE / name).exists():
            yield CODE / name, f"programm/{name}"
    for name in START_VALUES:
        yield CODE / name, f"programm/vorgaben/{name}"
    for file in RUNTIME.rglob("*"):
        if file.is_file() and "__pycache__" not in file.parts:
            yield file, f"python/{file.relative_to(RUNTIME).as_posix()}"


def main():
    target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else CODE / "weitergeben")
    if not (RUNTIME / "pythonw.exe").exists():
        sys.exit("Das mitgelieferte Python fehlt, siehe LIESMICH_Werkzeug.txt")
    content = list(files())
    for file, name in content:
        if not name.startswith("python/"):
            for pattern in SECRET:
                hit = re.search(pattern, file.read_bytes(), re.IGNORECASE)
                if hit:
                    sys.exit(f"Abbruch, persoenliche Angabe in {name}: {hit[0][:40]!r}")
    target.mkdir(parents=True, exist_ok=True)
    out = target / f"PalTrainer_{VERSION}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for file, name in content:
            z.write(file, f"PalTrainer/{name}")
    print(f"{out} mit {len(content)} Dateien, {out.stat().st_size / 2**20:.0f} MB")


if __name__ == "__main__":
    main()
