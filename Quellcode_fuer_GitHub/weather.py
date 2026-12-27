"""Wetter. Das Spiel bringt fertige Einstellungen fuer Regen, Gewitter, Schnee und Nebel mit, benutzt sie aber nie.

Der Himmel ueberblendet je nach Uhrzeit zwischen drei Vorlagen (Nacht, Daemmerung, Tag). In jede wird eine Mischung aus ihren
eigenen Farben und dem Wetter geschrieben. Ihre normalen Werte liegen solange in einer der unbenutzten Vorlagen, mit einem Zeichen
davor: So findet sie auch der naechste Trainer wieder. Den Himmel auf andere Vorlagen zeigen zu lassen geht nicht, dann raeumt
das Spiel die normalen weg.
"""
import struct

from features import Feature
from game import TrainerError

SKY = "BP_PPSkyCreatorWeatherPresetController_C"
PRESET = "PPSkyCreatorWeatherPreset"
SLOT, SETTINGS = "S_PPSkyCreatorTimePreset", "PPSkyCreatorWeatherSettings"  # (Uhrzeit, Vorlage), alle Einstellungen
MARK, SAVED = 4, b"K1ra"       # so viele unbenutzte Bytes liegen vor den Einstellungen, SAVED = hier liegt eine Sicherung
DAY = ("PPSC_pal_nightlight_2_remake", "PPSC_pal_sunrise_sunset_light_remake", "PPSC_pal_daylight_2_remake_work_1",
       "PPSC_pal_sunrise_sunset_light_remake", "PPSC_pal_nightlight_2_remake")  # so stehen sie normalerweise ueber den Tag
SAFES = {"PPSC_pal_nightlight_2_remake": "DT_PPSC_Weather_Clear_01", "PPSC_pal_sunrise_sunset_light_remake": "DT_PPSC_Weather_Clear_02",
         "PPSC_pal_daylight_2_remake_work_1": "DT_PPSC_Weather_Clear_03"}
START = "SkyAtmosphereSettings"  # ab hier liegt alles hintereinander
FX, GROUND, CLOUDS, FOG = "WeatherFXSettings", "WeatherMaterialFXSettings", "VolumetricCloudSettings", "ExponentialHeightFogSettings"


class Weather(Feature):
    key, label = "weather", "Wetter"
    hint = "Sonst scheint immer nur die Sonne"
    interval, scale = 1, "rain"
    CHOICES = (("Normal", None), ("Wolken", "cloud"), ("Nebel", "fog"), ("Regen", "rain"), ("Gewitter", "storm"), ("Schnee", "snow"))
    # Vorlage, uebernommene Teile, einzelne Werte: * mal, = fest
    RECIPE = {"cloud": ("DT_PPSC_Weather_Overcast_02", (CLOUDS,), {("SunLightSettings", "Intensity"): ("*", 0.45)}),
              "fog": ("DT_PPSC_Weather_Fog_02", (CLOUDS,), {("SunLightSettings", "Intensity"): ("*", 0.5), (FOG, "FogDensity"): ("=", 0.25)}),
              "rain": ("DT_PPSC_Weather_Rain_02", (FX, GROUND, CLOUDS), {("SunLightSettings", "Intensity"): ("*", 0.35)}),
              "storm": ("DT_PPSC_Weather_Storm_02", (FX, GROUND, CLOUDS), {("SunLightSettings", "Intensity"): ("*", 0.2)}),
              "snow": ("DT_PPSC_Weather_Snow_02", (FX, GROUND, CLOUDS), {("SunLightSettings", "Intensity"): ("*", 0.5)})}

    def on(self, g, p):
        self.done = None

    def tick(self, g, p):
        normal = self.normal(g)
        if self.done != (self.scale, normal):  # nach dem Laden einer Welt sind es neue
            self.mix(g, normal)
            self.done = self.scale, normal

    def off(self, g, p):
        ue, presets, size = g.ue, self.presets(g.ue), g.ue.size(SETTINGS)
        g.ue.layout.hidden("weather_mark")  # liegen die unbenutzten Bytes noch da?
        for name, preset in self.normal(g).items():
            safe = ue.off(presets[SAFES[name]], START)
            if ue.read(safe - MARK, MARK) == SAVED:
                ue.write(ue.off(preset, START), ue.read(safe, size))
                ue.write(safe - MARK, bytes(MARK))

    @staticmethod
    def presets(ue):
        return {ue.name(o): o for o in ue.find_instances(PRESET)}

    @staticmethod
    def normal(g):
        """{Name: Vorlage}, die drei, zwischen denen der Himmel ueber den Tag wechselt."""
        ue = g.ue
        spots = ue.off(g.single(SKY), "Weather Presets")
        slot = next(v[0] for k, v in ue.props(ue.find_object(SLOT)).items() if k.startswith("WeatherPreset"))
        found = [ue.ptr(ue.ptr(spots) + ue.size(SLOT) * i + slot) for i in range(min(ue.i32(spots + 8), 20))]
        if tuple(ue.name(o) for o in found) != DAY:
            raise TrainerError("Der Himmel ist hier anders aufgebaut, das Wetter bleibt, wie es ist")
        return dict(zip(DAY, found))

    def mix(self, g, normal):
        """Farben der Tageszeit, dazu das gewaehlte Wetter."""
        ue, presets, size = g.ue, self.presets(g.ue), g.ue.size(SETTINGS)
        g.ue.layout.hidden("weather_mark")
        template, parts, changes = self.RECIPE[self.scale]
        weather = ue.off(presets[template], START)
        for name, preset in normal.items():
            at, safe = ue.off(preset, START), ue.off(presets[SAFES[name]], START)
            if ue.read(safe - MARK, MARK) != SAVED:
                ue.write(safe, ue.read(at, size))
                ue.write(safe - MARK, SAVED)
            data, order = bytearray(ue.read(safe, size)), self.order(ue, preset)
            for part in parts:
                begin, end = order[part]
                data[begin:end] = ue.read(weather + begin, end - begin)
            for path, (how, value) in changes.items():
                spot = ue.off(preset, *path) - at
                struct.pack_into("<f", data, spot, value * struct.unpack_from("<f", data, spot)[0] if how == "*" else value)
            ue.write(at, data)

    @staticmethod
    def order(ue, preset):
        """{Teil: (Anfang, Ende)} innerhalb der Einstellungen."""
        start = ue.off(preset, START)
        begins = sorted((ue.off(preset, name) - start, name) for name in ue.props(ue.cls(preset)) if name.endswith("Settings"))
        return {name: (a, b) for (a, name), (b, _) in zip(begins, begins[1:] + [(ue.size(SETTINGS), "")])}
