"""Baut das mitgelieferte Python: laufzeit_bauen.py <entpackte MSI-Teile von python.org> <Ordner mit den Wheels> <Ziel>

Woher die Teile kommen, steht in LIESMICH_Werkzeug.txt. Installiert wird dabei nichts, alles sind Kopien.
"""
import pathlib
import shutil
import sys
import zipfile

KEEP = "python313.dll python3.dll vcruntime140.dll vcruntime140_1.dll python.exe pythonw.exe LICENSE.txt".split()
# Braucht der Trainer nicht: Testsachen, Entwicklungsumgebung, Paketverwaltung, Datenbanken, Netz-Server
SKIP_LIB = {"test", "idlelib", "ensurepip", "turtledemo", "lib2to3", "__pycache__", "venv", "pydoc_data", "dbm", "sqlite3", "wsgiref", "xmlrpc",
            "_pyrepl", "curses", "__phello__", "site-packages"}
SKIP_DLL = {"_sqlite3.pyd", "sqlite3.dll", "py.ico", "pyc.ico", "pyd.ico", "python_lib.cat"}
SKIP_TCL = {"nmake", "dde1.4", "reg1.3", "demos"}
SKIP_WHEEL = "/tests/", "/_examples/", "/f2py/", "/_core/include/", "/_core/lib/", "/random/lib/", ".lib", ".pyi", ".pxd", ".pyx", "/distutils/"


def build(parts, wheels, target):
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for name in KEEP:
        shutil.copy2(parts / name, target)
    drop = lambda names: lambda folder, found: [n for n in found if n in names or n == "__pycache__" or n.endswith(".lib")]
    shutil.copytree(parts / "Lib", target / "Lib", ignore=drop(SKIP_LIB))
    shutil.copytree(parts / "DLLs", target / "DLLs", ignore=drop(SKIP_DLL))
    shutil.copytree(parts / "tcl", target / "tcl", ignore=drop(SKIP_TCL))
    site = target / "Lib/site-packages"
    site.mkdir()
    for wheel in sorted(wheels.glob("*.whl")):
        with zipfile.ZipFile(wheel) as z:
            for name in z.namelist():
                if ".data/" not in name and not any(s in name if s.startswith("/") else name.endswith(s) for s in SKIP_WHEEL):
                    z.extract(name, site)
    # Mit dieser Datei zaehlt nur, was im Paket liegt: ein anderes Python oder Umgebungsvariablen auf dem Rechner stoeren nicht
    (target / "python313._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\\programm\n", encoding="utf-8")
    return sum(f.stat().st_size for f in target.rglob("*") if f.is_file())


if __name__ == "__main__":
    print(f"{build(*map(pathlib.Path, sys.argv[1:4])) / 2**20:.0f} MB")
