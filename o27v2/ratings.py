"""Scouting grades for the active save. Only roster and tool data enter the model."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from functools import lru_cache
from statistics import fmean
from types import SimpleNamespace

from o27.engine import defense
from o27v2 import db, development


# Full-season ranges shared with the defensive runs projection on the stats page.
DRS_RANGE = {
    "C": 15., "SS": 12., "2B": 8., "CF": 8., "3B": 7., "LF": 5., "RF": 5.,
    "1B": 4., "DH": 0., "UT": 6., "P": 2.,
}
BANDS = (15, 45, 75, 90, 98)
_TOOLS = ("skill", "contact", "power", "eye", "speed", "baserunning",
          "defense", "arm", "defense_infield", "defense_outfield", "defense_catcher",
          "game_calling", "pitcher_skill", "command", "movement", "stamina")
_COLUMNS = ("id", "team_id", "position", "role_field_pos", "is_pitcher", "age", *_TOOLS)


def stars(percentile):
    return 1 + bisect_right(BANDS, percentile)


def percentile(ordered, score):
    """Midrank ties. A single player or a pool of identical players is average."""
    if not ordered:
        return None
    if score < ordered[0]:
        return 0.
    if score > ordered[-1]:
        return 100.
    if len(ordered) == 1:
        return 50.
    left, right = bisect_left(ordered, score), bisect_right(ordered, score)
    return 100 * (left + right - 1) / (2 * (len(ordered) - 1))


def _tools(player, growth=0):
    # Potential uses expected development only. Neither the sim RNG nor usage
    # history belongs in the projection.
    attrs = development._PITCHER_DEV_ATTRS if player.get("is_pitcher") else development._HITTER_DEV_ATTRS
    values = {}
    for attr in _TOOLS:
        value = player.get(attr)
        value = float(value) if value is not None else 50.
        if growth and attr in attrs:
            value = min(95., value + development._mu_for_attr(attr, growth))
        values[attr] = value
    return SimpleNamespace(**values, position=player.get("position") or "UT",
                           role_field_pos=player.get("role_field_pos") or "")


def _primary(t, pitcher):
    if pitcher:
        return .40*t.pitcher_skill + .25*t.command + .25*t.movement + .10*t.stamina
    return .30*t.contact + .30*t.power + .25*t.eye + .15*t.skill


def _running(t):
    return (t.speed + t.baserunning) / 2


def _glove(t, pos):
    # Use the engine's position, arm and range weights in 20–95 grade units.
    if pos == "P":
        return .8*t.defense + .2*t.arm
    unit = SimpleNamespace(**{key: getattr(t, key) / 100 for key in
                              ("speed", "arm", "defense", "defense_catcher",
                               "defense_infield", "defense_outfield")})
    grade = 100 * defense.position_defense_rating(unit, pos)
    if pos == "C":
        grade = .85*grade + .15*t.game_calling
    return min(95., max(20., grade))


def hitting_grade(player):
    return round(_primary(_tools(player), False))


def pitching_grade(player):
    return round(_primary(_tools(player), True))


def fielding_grade(player):
    tools = _tools(player)
    return round(_glove(tools, "P" if player.get("is_pitcher") else tools.position))


class Pool:
    """One reference population per role, across the entire active save."""

    def __init__(self, players, pitcher):
        self.pitcher = pitcher
        tools = [_tools(p) for p in players]
        self.primary_mean = fmean(_primary(t, pitcher) for t in tools) if tools else 50.
        self.running_mean = fmean(map(_running, tools)) if tools else 50.
        gloves = [_glove(t, "P" if pitcher else t.position) for t in tools]
        self.glove_mean = fmean(gloves) if gloves else 50.
        current = [self.values(t) for t in tools]
        self.curves = {key: sorted(v[key] for v in current)
                       for key in ("overall", "primary", "fielding")}
        self.cards = {p["id"]: self.grade(p, v) for p, v in zip(players, current)}

    def values(self, t):
        # Scouting estimates in full-season run units, at equal playing time.
        # Ten tool points buy 14 runs at bat/on the mound and two on the bases.
        primary = _primary(t, self.pitcher)
        offense = 1.4 * (primary - self.primary_mean)
        if not self.pitcher:
            offense += .20 * (_running(t) - self.running_mean)
        positions = {"P"} if self.pitcher else defense.eligible_positions(t) - {"P"}

        def field_value(pos):
            glove = _glove(t, pos) - self.glove_mean
            adjustment = 0 if self.pitcher else 4 * defense.POSITIONAL_VALUE.get(pos, 0)
            return glove * DRS_RANGE.get(pos, 4.) / 45 + adjustment

        field, _, best = max((field_value(pos), pos == t.position, pos)
                             for pos in positions or {t.position})
        return dict(primary=primary, fielding=_glove(t, "P" if self.pitcher else t.position),
                    off=offense, defense=field, best_position=best, overall=offense + field)

    def grade(self, player, current=None):
        current = current or self.values(_tools(player))
        age = player.get("age") or 27
        growth = sum(development._mu_age(year) for year in range(age + 1, development.PEAK_AGE + 1))
        peak = self.values(_tools(player, growth)) if growth else current
        result = {"role": "Pitching" if self.pitcher else "Batting", "values": current}
        for key, curve in self.curves.items():
            rank = percentile(curve, current[key])
            future = percentile(curve, max(current[key], peak[key]))
            result[key] = dict(percentile=rank, current=stars(rank) if rank is not None else None,
                               potential=stars(future) if future is not None else None)
        return result


@lru_cache(maxsize=4)
def _curves(save, roster):
    groups = {False: [], True: []}
    for row in roster:
        p = dict(zip(_COLUMNS, row))
        groups[bool(p["is_pitcher"])].append(p)
    return {role: Pool(group, role) for role, group in groups.items()}


def active_curves():
    # Compare only inputs that can change talent or eligibility. An ordinary
    # game changes the DB and habit_cup but leaves this cache key untouched.
    with db.get_conn() as conn:
        rows = conn.execute(f"""SELECT {','.join(_COLUMNS)} FROM players
                                WHERE team_id IS NOT NULL AND is_active=1 ORDER BY id""")
        roster = tuple(map(tuple, rows))
    return _curves(db._resolve_path(), roster)
