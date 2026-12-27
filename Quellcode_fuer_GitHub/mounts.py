"""Eigene Pals an deiner Seite: Reittiere und Schutz fuer dein Team."""
from features import FLAG, Feature


def mount(g, p):
    """Figur, auf der der Spieler gerade reitet, sonst 0."""
    ue = g.ue
    rider = getattr(g, "rider", 0)
    if not rider or not ue.alive(rider) or ue.outer(rider) != p.pawn:
        rider = g.rider = g.first("PalRiderComponent", p.pawn)
    seat = ue.weak(ue.off(rider, "RidingMarker")) if rider else 0
    return ue.outer(seat)


class Riding(Feature):
    """Gemeinsamer Teil: gilt fuer das Tier, auf dem man sitzt, und wird beim Absteigen zurueckgenommen."""
    interval, on_now = 0.3, 0

    def tick(self, g, p):
        now = mount(g, p)
        if self.on_now and now != self.on_now:
            self.off(g, p)
        if now:
            self.on_now = now
            self.give(g, now)

    def off(self, g, p):
        if self.on_now and g.ue.alive(self.on_now) and g.ue.isa(self.on_now, "PalCharacter"):
            self.take(g, self.on_now)
        self.on_now = 0


class Gallop(Riding):
    key, label, hint = "gallop", "Tempo beim Reiten", "Am Boden, im Wasser und in der Luft"
    CHOICES = (("Normal", None), ("×1,5", 1.5), ("×2", 2), ("×3", 3))
    scale, told = 1.0, None

    def give(self, g, actor):
        if self.told != (actor, self.scale):
            self.set(g, actor, self.scale)
            self.told = actor, self.scale

    def take(self, g, actor):
        self.set(g, actor, 1.0)
        self.told = None

    @staticmethod
    def set(g, actor, scale):
        move = g.ue.ptr(g.ue.off(actor, "CharacterMovement"))
        g.inv.call(move, "SetWalkSpeedMultiplier", flagName=FLAG, Speed=scale)  # gilt auch fuers Fliegen
        g.inv.call(move, "SetSwimSpeedMultiplier", flagName=FLAG, Speed=scale)
        g.inv.call(move, "SetMaxAccelerationMultiplier", flagName=FLAG, Speed=scale)  # sonst dauert es ewig, bis er so schnell ist


class Tireless(Riding):
    key, label, hint = "tireless", "Reittiere werden nicht müde", "Sprinten und Fliegen kostet dein Reittier keine Ausdauer"

    def give(self, g, actor, value=1):
        g.ue.w_u8(g.ue.off(g.ue.ptr(g.ue.off(actor, "CharacterParameterComponent")), "bIsInfinitySP"), value)

    def take(self, g, actor):
        self.give(g, actor, 0)


class Guardian(Feature):
    key, label, hint, interval, thread = "guardian", "Team unverwundbar", "Deine Pals, die draußen sind, nehmen keinen Schaden, auch im Lager", 0.5, "slow"

    def __init__(self):
        self.safe = set()

    def tick(self, g, p):
        ue = g.ue
        for actor in g.live("PalCharacter"):
            comp = ue.ptr(ue.off(actor, "CharacterParameterComponent")) if actor != p.pawn else 0
            par = ue.ptr(ue.off(comp, "IndividualParameter")) if comp else 0
            if not par or not g.tame(par) \
                    or not ue.u8(ue.off(actor, "bIsPalActiveActor")):
                continue
            if not ue.u8(ue.off(comp, "bIsEnableMuteki")):
                g.inv.call(comp, "SetMuteki", flagName=FLAG, IsEnable=1)
                self.safe.add(actor)

    def off(self, g, p):
        ue = g.ue
        for actor in self.safe:
            if ue.alive(actor) and ue.isa(actor, "PalCharacter"):
                g.inv.call(ue.ptr(ue.off(actor, "CharacterParameterComponent")), "SetMuteki", flagName=FLAG, IsEnable=0)
        self.safe = set()
