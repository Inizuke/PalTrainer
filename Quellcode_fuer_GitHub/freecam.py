"""Freie Kamera: der Blickpunkt fliegt allein durch die Welt, die Figur bleibt stehen.

Eine eigene Kamera (CameraActor) wird erzeugt und zum Blickpunkt gemacht, die Eingaben der Figur werden gesperrt. Maus und
Tasten liest der Trainer selbst. Ort und Drehung schreibt er gleich zu Beginn jedes Bildes direkt in die Kamera, das Spiel
liest sie erst am Ende des Bildes: so ruckelt nichts. Auto-Ausweichen und alle anderen Funktionen laufen weiter.
"""
import ctypes
import math
import struct
import threading
import time
from ctypes import wintypes

from features import FLAG, Feature
from game import world_of
from windows import FLY_KEYS, SHIFT, in_game, key_down

TURN = 0.07                   # Grad pro Mausschritt
SPEED, SLOWEST, FASTEST = 12.0, 1.0, 120.0  # Tempo in m/s, das Mausrad aendert es
BOOST = 4                     # Umschalt gehalten: so viel mal schneller
SMOOTH = 0.12                 # so viele Sekunden braucht die Kamera zum Anfahren und Bremsen
RANGE = 250                   # so weit darf sie von der Figur weg, sonst koennte das Spiel den Boden unter ihr entladen
user32 = ctypes.WinDLL("user32")  # eigene Fassung: run() legt hier die Typen der Aufrufe fest


# ---------------------------------------------------------------- Maus
class Device(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD), ("window", wintypes.HWND)]


class Mouse(threading.Thread):
    """Zaehlt die Bewegung der Maus mit (Raw Input), auch wenn der Zeiger im Spiel gefangen ist."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock, self.moved, self.window = threading.Lock(), [0, 0, 0], 0
        self.ready = threading.Event()
        self.start()
        self.ready.wait(2)

    def take(self):
        """(rechts, runter, Mausrad) seit dem letzten Mal."""
        with self.lock:
            out, self.moved = self.moved, [0, 0, 0]
        return out

    def run(self):
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4,
                                           wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        self.window = user32.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)  # nur fuer Nachrichten
        device = Device(1, 2, 0x100, self.window)  # Maus, auch im Hintergrund
        user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device))
        self.ready.set()
        message, data, size = wintypes.MSG(), ctypes.create_string_buffer(64), wintypes.UINT()
        get = user32.GetRawInputData
        get.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == 0xFF:  # WM_INPUT
                size.value = 64
                if get(message.lParam, 0x10000003, data, ctypes.byref(size), 24) >= 48 and not data.raw[0]:
                    absolute, buttons, wheel, _, x, y = struct.unpack_from("<HxxHhIii", data, 24)
                    with self.lock:
                        if not absolute & 1:
                            self.moved[0] += x
                            self.moved[1] += y
                        if buttons & 0x400:
                            self.moved[2] += wheel / 120
            user32.DefWindowProcW(message.hWnd, message.message, wintypes.WPARAM(message.wParam), wintypes.LPARAM(message.lParam))
        device = Device(1, 2, 1, None)  # abmelden
        user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device))
        user32.DestroyWindow(self.window)

    def stop(self):
        user32.PostThreadMessageW(self.native_id, 0x12, 0, 0)  # WM_QUIT


# ---------------------------------------------------------------- Funktion
class FreeCam(Feature):
    key, label, thread, interval = "freecam", "Freie Kamera", "cam", 0
    hint = "WASD fliegen, Maus schaut, Leertaste hoch, Strg runter, Umschalt schneller, Mausrad Tempo"

    def __init__(self):
        self.actor = self.eye = 0
        self.mouse, self.speed = None, SPEED

    def on(self, g, p):
        ue, inv = g.ue, g.inv
        manager = ue.ptr(ue.off(p.pc, "PlayerCameraManager"))
        view = lambda name: ue.off(manager, "CameraCachePrivate", "POV", name)
        self.place = list(struct.unpack("<3d", ue.read(view("Location"), 24)))
        self.pitch, self.yaw, _ = struct.unpack("<3d", ue.read(view("Rotation"), 24))
        self.pitch = (self.pitch + 180) % 360 - 180
        self.target = ue.off(manager, "ViewTarget", "Target")
        self.move, self.body = [0.0, 0.0, 0.0], ue.spot(ue.ptr(ue.off(p.pawn, "RootComponent")))
        where = struct.pack("<4d4d4d", 0, 0, 0, 1, *self.place, 0, 1, 1, 1, 0)
        out = inv.static("GameplayStatics", "BeginDeferredActorSpawnFromClass", WorldContextObject=p.pawn,
                         actorClass=ue.find_object("CameraActor"), SpawnTransform=where, collisionHandlingOverride=1)
        self.actor = out["ReturnValue"]
        inv.static("GameplayStatics", "FinishSpawningActor", Actor=self.actor, SpawnTransform=where)
        self.eye = ue.ptr(ue.off(self.actor, "CameraComponent"))
        inv.call(self.eye, "SetConstraintAspectRatio", bInConstrainAspectRatio=0)  # sonst schwarze Balken
        inv.call(self.eye, "SetFieldOfView", InFieldOfView=ue.f32(view("FOV")))
        self.write(ue)
        inv.call(p.pc, "SetViewTargetWithBlend", NewViewTarget=self.actor, BlendTime=0.0, BlendFunc=0, BlendExp=0.0, bLockOutgoing=0)
        inv.call(p.pc, "SetDisableInputFlag", flagName=FLAG, isDisable=1)
        # UWorld::RealTimeSeconds springt zu Beginn jedes Bildes weiter und laeuft auch in Zeitlupe normal
        self.clock, self.last, self.started = world_of(ue, p.pawn) + ue.layout.real_seconds, 0, time.monotonic()
        self.mouse = Mouse()
        self.mouse.take()

    def write(self, ue):
        p, y = math.radians(self.pitch) / 2, math.radians(self.yaw) / 2
        turn = math.sin(p) * math.sin(y), -math.sin(p) * math.cos(y), math.cos(p) * math.sin(y), math.cos(p) * math.cos(y)
        ue.write(self.eye + ue.layout.transform, struct.pack("<7d", *turn, *self.place))

    def tick(self, g, p):
        ue = g.ue
        view = ue.ptr(self.target)
        if view != self.actor and time.monotonic() - self.started > 1:
            if not ue.alive(self.actor):
                raise RuntimeError("die Kamera ist verschwunden, bitte aus- und wieder einschalten")
            self.mouse.take()
            if view != p.pawn:
                return time.sleep(0.05)  # eine Zwischenszene hat gerade die Ansicht
            g.inv.call(p.pc, "SetViewTargetWithBlend", NewViewTarget=self.actor, BlendTime=0.0, BlendFunc=0, BlendExp=0.0, bLockOutgoing=0)
            self.started = time.monotonic()
        end = time.perf_counter() + 0.05
        while (now := ue.f64(self.clock)) == self.last and time.perf_counter() < end:
            time.sleep(0.0005)
        step, self.last = min(max(now - self.last, 0), 0.1) if self.last else 0, now
        x, y, wheel = self.mouse.take()
        want = [0.0, 0.0, 0.0]
        if in_game(ue):  # nur steuern, wenn das Spiel vorne ist
            self.yaw = (self.yaw + x * TURN) % 360
            self.pitch = max(-89.0, min(89.0, self.pitch - y * TURN))
            self.speed = max(SLOWEST, min(FASTEST, self.speed * 1.2 ** wheel))
            ahead, right, up = (sum(v[i] for k, v in FLY_KEYS.items() if key_down(k)) for i in range(3))
            a, b = math.radians(self.yaw), math.radians(self.pitch)
            want = [math.cos(a) * math.cos(b) * ahead - math.sin(a) * right,
                    math.sin(a) * math.cos(b) * ahead + math.cos(a) * right, math.sin(b) * ahead + up]
            size = math.hypot(*want)
            if size:
                pace = self.speed * 100 * (BOOST if key_down(SHIFT) else 1) / size
                want = [v * pace for v in want]
        soft = 1 - math.exp(-step / SMOOTH)
        self.move = [v + (w - v) * soft for v, w in zip(self.move, want)]
        self.place = [a + v * step for a, v in zip(self.place, self.move)]
        me = struct.unpack("<3d", ue.read(self.body, 24))
        far = math.dist(self.place, me)
        if far > RANGE * 100:
            self.place = [m + (a - m) * RANGE * 100 / far for a, m in zip(self.place, me)]
        self.write(ue)

    def off(self, g, p):
        """Zurueck zur Figur. Raeumt auch auf, was ein abgestuerzter Trainer hinterlassen hat."""
        ue, inv = g.ue, g.inv
        if self.mouse:
            self.mouse.stop()
            self.mouse = None
        inv.call(p.pc, "SetDisableInputFlag", flagName=FLAG, isDisable=0)
        now = ue.ptr(ue.off(ue.ptr(ue.off(p.pc, "PlayerCameraManager")), "ViewTarget", "Target"))
        if now and ue.name(ue.cls(now)) == "CameraActor":
            inv.call(p.pc, "SetViewTargetWithBlend", NewViewTarget=p.pawn, BlendTime=0.0, BlendFunc=0, BlendExp=0.0, bLockOutgoing=0)
            inv.call(now, "K2_DestroyActor")
        self.actor = self.eye = 0
