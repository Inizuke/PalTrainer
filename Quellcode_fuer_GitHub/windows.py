"""Fenster und Tasten von Windows, wie sie mehrere Teile des Trainers brauchen."""
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
FLY_KEYS = {0x57: (1, 0, 0), 0x53: (-1, 0, 0), 0x44: (0, 1, 0), 0x41: (0, -1, 0), 0x20: (0, 0, 1), 0xA2: (0, 0, -1)}  # W S D A Leer Strg
SHIFT = 0xA0


def key_down(key):
    return bool(user32.GetAsyncKeyState(key) & 0x8000)


def owner(hwnd):
    """Prozess, dem ein Fenster gehoert."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def in_game(ue):
    """Ist das Spiel gerade vorne? Nur dann gelten seine Tasten."""
    return owner(user32.GetForegroundWindow()) == ue.pm.process_id


def held(ue, key):
    """Ist die Taste gedrueckt, waehrend das Spiel vorne ist?"""
    return bool(key) and key_down(key) and in_game(ue)


def find_game(pid):
    """Das sichtbare Fenster des Spiels, 0 wenn es keins gibt."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(h, _):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, name, 64)
        if name.value == "UnrealWindow" and owner(h) == pid and user32.IsWindowVisible(h):
            found.append(h)
        return True
    user32.EnumWindows(check, 0)
    return found[0] if found else 0
