"""Wo der Trainer seine Dateien findet und ablegt.

Mitgeliefertes liegt neben dem Programm. Eigenes (Einstellungen, Bauplaene, Gelerntes) auch, solange man dort schreiben darf.
Liegt der Trainer zum Beispiel unter C:\\Programme, wandert Eigenes nach %LOCALAPPDATA%\\PalTrainer.
"""
import json
import os
import pathlib
import shutil
import uuid

VERSION = "1.0"
HERE = pathlib.Path(__file__).resolve().parent
SHIPPED = HERE / "vorgaben"     # Startwerte fuer Dateien, die der Trainer spaeter selbst weiterschreibt


def _home():
    try:
        probe = HERE / f"schreibtest_{uuid.uuid4().hex}"
        probe.touch()
        probe.unlink()
        return HERE
    except OSError:
        folder = pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "PalTrainer"
        folder.mkdir(parents=True, exist_ok=True)
        return folder


DATA = _home()


def own(name):
    """Datei, in die der Trainer schreibt. Beim allerersten Mal bekommt sie den mitgelieferten Anfangsstand."""
    file = DATA / name
    if not file.exists():
        for source in (SHIPPED / name, HERE / name):
            if source.is_file():
                try:
                    shutil.copyfile(source, file)
                except OSError:
                    return source
                break
    return file


def load(file, default):
    """Inhalt einer JSON-Datei. Fehlt sie, ist sie kaputt oder enthaelt sie etwas anderes, gilt default."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def save(file, data, **style):
    """Erst daneben schreiben, dann austauschen: Auch wenn der Rechner mittendrin ausgeht, bleibt die Datei heil."""
    fresh = file.with_name(f"{file.name}.neu")
    fresh.write_text(json.dumps(data, **style), encoding="utf-8")
    os.replace(fresh, file)
