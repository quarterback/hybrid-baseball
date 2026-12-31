"""Scouting grades for the active save. Only roster and tool data enter the model."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from functools import lru_cache
from statistics import fmean
from types import SimpleNamespace

from o27.engine import defense
from o27v2 import archetypes, db, development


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


OFFENSE_ONLY = {"J", "JKR", "DH", "PH"}


def field_positions(player):
    """A lineup job never grants or removes fielding ability."""
    if player.get("is_pitcher"):
        return {"P"}
    # An omitted subgrade cannot qualify a player at every position.
    raw = {k: 20 for k in ("defense_infield", "defense_outfield", "defense_catcher")
           if player.get(k) is None}
    result = set(archetypes.field_capable_positions({**player, **raw}))
    for pos in (player.get("role_field_pos") or "").split(","):
        if pos.strip() in defense.CANONICAL_FIELDING_8:
            result.add(pos.strip())
    if player.get("position") in defense.CANONICAL_FIELDING_8:
        result.add(player["position"])
    return result


def tools(player, growth=0):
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
    pos = player.get("position") or "UT"
    if pos in OFFENSE_ONLY | {"N", "NF"}:
        pos = "UT"
    eligible = field_positions({**player, **values} if growth else player)
    return SimpleNamespace(**values, position=pos, eligible=eligible)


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
    return round(_primary(tools(player), False))


def pitching_grade(player):
    return round(_primary(tools(player), True))


def fielding_grade(player):
    t = tools(player)
    return round(_glove(t, "P" if player.get("is_pitcher") else t.position))


def offensive_value(t, pitcher=False, primary_mean=50., running_mean=50.):
    value = 1.4 * (_primary(t, pitcher) - primary_mean)
    if not pitcher:
        value += .20 * (_running(t) - running_mean)
    return value


def defensive_value(t, pos, glove_mean=50.):
    """Projected contribution at a particular deployment, including position value."""
    if pos in OFFENSE_ONLY:
        return 0.
    glove = _glove(t, pos) - glove_mean
    adjustment = 0 if pos == "P" else 4 * defense.POSITIONAL_VALUE.get(pos, 0)
    return glove * DRS_RANGE.get(pos, 4.) / 45 + adjustment


@lru_cache(maxsize=8192)
def _field_values(grades):
    # At a fixed position, subtracting the league mean changes every
    # candidate by the same amount. Only the raw tool vector is needed.
    t = tools(dict(zip(_TOOLS, grades)))
    off = offensive_value(t)
    return {pos: off + defensive_value(t, pos) for pos in defense.CANONICAL_FIELDING_8}


def field_values(player):
    """Cached OFF + DEF at each starting spot, independent of game and save."""
    return _field_values(tuple(player.get(k) for k in _TOOLS))


class Pool:
    """One reference population per role, across the entire active save."""

    def __init__(self, players, pitcher):
        self.pitcher = pitcher
        group = [tools(p) for p in players]
        self.primary_mean = fmean(_primary(t, pitcher) for t in group) if group else 50.
        self.running_mean = fmean(map(_running, group)) if group else 50.
        gloves = [_glove(t, "P" if pitcher else t.position) for t in group]
        self.glove_mean = fmean(gloves) if gloves else 50.
        current = [self.values(t) for t in group]
        self.curves = {key: sorted(v[key] for v in current)
                       for key in ("overall", "primary", "fielding")}
        self.cards = {p["id"]: self.grade(p, v) for p, v in zip(players, current) if "id" in p}

    def values(self, t):
        # Scouting estimates in full-season run units, at equal playing time.
        # Ten tool points buy 14 runs at bat/on the mound and two on the bases.
        primary = _primary(t, self.pitcher)
        offense = offensive_value(t, self.pitcher, self.primary_mean, self.running_mean)
        positions = {"P"} if self.pitcher else t.eligible
        field, _, best = max((defensive_value(t, pos, self.glove_mean), pos == t.position, pos)
                             for pos in positions or {t.position})
        return dict(primary=primary, fielding=_glove(t, "P" if self.pitcher else t.position),
                    off=offense, defense=field, best_position=best, overall=offense + field)

    def grade(self, player, current=None):
        current = current or self.values(tools(player))
        age = player.get("age") or 27
        growth = sum(development._mu_age(year) for year in range(age + 1, development.PEAK_AGE + 1))
        peak = self.values(tools(player, growth)) if growth else current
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
