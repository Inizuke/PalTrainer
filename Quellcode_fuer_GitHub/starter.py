"""Startet den Trainer und sagt verstaendlich Bescheid, wenn das nicht geht. Ohne Konsole saehe man sonst einfach gar nichts."""
import ctypes
import sys
import time
import traceback


def language():
    """(Deutsch?, Uebersetzer). Geht auch, wenn lang.py oder english.json fehlen, darum stehen die Meldungen unten in beiden Sprachen."""
    try:
        import lang
        from paths import DATA, load
        lang.use(load(DATA / "einstellungen.json", {}).get("sprache"))
        return lang.now == "de", lang.tr
    except Exception:
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 7, str


def tell(german, english):
    text = german if language()[0] else english
    ctypes.windll.user32.MessageBoxW(None, text, "Palworld Trainer", 0x10 | 0x10000)


def main():
    if sys.version_info < (3, 10) or sys.maxsize < 1 << 32:
        return tell("Der Trainer braucht Python ab Version 3.10 in der 64-Bit-Fassung.\n\nIm vollständigen Paket ist es schon dabei.",
                    "The trainer needs 64-bit Python 3.10 or newer.\n\nThe full package already includes it.")
    try:
        import trainer
        trainer.main()
    except ImportError as e:
        part = e.name or e
        tell(f"Es fehlt ein Teil des Trainers: {part}\n\nBitte das ZIP noch einmal vollständig entpacken und start.bat starten.",
             f"A part of the trainer is missing: {part}\n\nPlease extract the whole ZIP again and run start.bat.")
    except Exception as e:
        file = None
        try:
            from paths import DATA
            with (DATA / "fehler.log").open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Start\n{traceback.format_exc()}\n")
            file = DATA / "fehler.log"
        except Exception:
            pass
        tell(f"Der Trainer konnte nicht starten: {e}" + (f"\n\nEinzelheiten stehen in {file}" if file else ""),
             f"The trainer could not start: {language()[1](str(e))}" + (f"\n\nDetails are in {file}" if file else ""))


if __name__ == "__main__":
    main()
