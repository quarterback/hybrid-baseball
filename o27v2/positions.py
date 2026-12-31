"""Assign the eight fielders and offseason roles from tools, without position XP."""
from __future__ import annotations

from o27 import config
from o27.engine import defense
from o27v2 import archetypes, db, ratings, scout

FIELD = defense.CANONICAL_FIELDING_8
# Full-season projected runs per player moved off his listed position.
INCUMBENCY = 8.0
JOKER_TYPES = ("power", "speed", "contact")
STEP_DOWN = {"C": ("1B",), "SS": ("3B", "1B"), "CF": ("LF", "RF")}
# First minimize uncovered positions, then maximize projected value.
EMERGENCY = 10_000.
MISSING_BACKUP = 1_000.


def _match(scores):
    """Rectangular Hungarian assignment. Rows are jobs, columns are players.

    Augment one job at a time, using reduced costs to find a cheapest path
    to an unused player. One player can fill at most one job. Stable input
    order breaks exact ties. No external solver in the desktop bundle.
    """
    n, m = len(scores), len(scores[0])
    assert n <= m
    u, v = [0.] * (n + 1), [0.] * (m + 1)
    owner = [0] * (m + 1)
    for job in range(1, n + 1):
        owner[0] = job
        j = 0
        distance = [float("inf")] * (m + 1)
        previous = [0] * (m + 1)
        seen = set()
        while owner[j]:
            seen.add(j)
            i = owner[j]
            step = float("inf")
            for k in range(1, m + 1):
                if k in seen:
                    continue
                cost = -scores[i - 1][k - 1] - u[i] - v[k]
                if cost < distance[k]:
                    distance[k], previous[k] = cost, j
                if distance[k] < step:
                    step, next_j = distance[k], k
            for k in range(m + 1):
                if k in seen:
                    u[owner[k]] += step
                    v[k] -= step
                else:
                    distance[k] -= step
            j = next_j
        while j:
            owner[j] = owner[previous[j]]
            j = previous[j]
    return {i - 1: j - 1 for j, i in enumerate(owner[1:], 1) if i}


def _nickel_score(t):
    arm = scout.to_unit(t.arm)
    glove = scout.to_unit(max(t.defense, t.defense_infield, t.defense_outfield))
    if arm < config.POWER_PLAY_NICKEL_ARM_MIN or glove < config.POWER_PLAY_NICKEL_FIELD_MIN:
        return None
    return arm + glove


def assign(players, *, offseason=False, power_play=False):
    """Return (slot, player_id) pairs. Only the offseason caller writes assignments.

    League centering subtracts a constant per job, identical for every
    candidate. Use a neutral baseline here to avoid scanning other rosters.
    """
    rows = sorted((p for p in players if not p.get("is_pitcher")), key=lambda p: p["id"])
    if len(rows) < len(FIELD):
        return []
    slots = list(FIELD)
    # Three tactical jobs on a normal card. The eight gloves come first.
    slots += ["J_" + name for name in JOKER_TYPES[:len(rows) - len(FIELD)]]
    if offseason:
        for pos in ("C", "SS", "2B", "3B", "1B", "OF", "OF"):
            if len(slots) + int(power_play) < len(rows):
                slots.append("backup_" + pos)
    if power_play and len(slots) < len(rows):
        slots.append("N")

    scores = [[] for _ in slots]
    for p in rows:
        t = ratings.tools(p)
        eligible = t.eligible.copy()
        if offseason:
            # Allow a step down even after declining below a group's common
            # eligibility floor. There is no familiarity or experience meter.
            eligible.update(STEP_DOWN.get(t.position, ()))
        values = ratings.field_values(p)
        off = ratings.offensive_value(t)
        for i, slot in enumerate(slots):
            if slot.startswith("J_"):
                # Tactical pinch hitters get fewer trips. Reward the tool
                # used by the manager for that situation. No glove credit.
                score = .5 * off + .2 * (getattr(t, slot[2:]) - 50)
            elif slot == "N":
                grade = _nickel_score(t)
                score = 3 * grade if grade is not None else -EMERGENCY
            elif slot.startswith("backup_"):
                pos = slot[7:]
                choices = defense.OUTFIELD_POSITIONS if pos == "OF" else {pos}
                # Vacant backup slots must never cost us a legal starter.
                score = 0. if t.position in choices else (-.001 if eligible & choices else -MISSING_BACKUP)
            else:
                score = values[slot]
                if t.position == slot and not offseason:
                    score += INCUMBENCY + 1e-8  # keep the incumbent at exact equality
                if slot not in eligible:
                    score -= EMERGENCY
            scores[i].append(score)
    if slots[-1] == "N":
        # A vacant nickel is preferable to a forced assignment below the
        # arm/glove floor or an uncovered regular position.
        for i, row in enumerate(scores):
            row.append(0. if slots[i] == "N" else -2 * EMERGENCY)
    chosen = _match(scores)
    return [(slot, rows[chosen[i]]["id"]) for i, slot in enumerate(slots)
            if chosen[i] < len(rows) and (not offseason or scores[i][chosen[i]] > -MISSING_BACKUP)]


def _offseason_rows(rows, power_play):
    """Rebuild the role tags together so a former joker can field normally."""
    jobs = assign(rows, offseason=True, power_play=power_play)
    if not set(FIELD).issubset(slot for slot, _ in jobs):
        # No legal full assignment. Keep existing positions and use game-day
        # emergency coverage until the roster has enough eligible players.
        return
    by_id = {pid: slot for slot, pid in jobs}
    for row in rows:
        slot = by_id.get(row["id"])
        pos = row["position"]
        if slot in FIELD:
            pos = slot
        elif slot and slot.startswith("backup_"):
            backup = slot[7:]
            if backup != "OF":
                pos = backup
            elif pos not in defense.OUTFIELD_POSITIONS:
                t = ratings.tools(row)
                choices = t.eligible
                pos = max(sorted(choices & defense.OUTFIELD_POSITIONS),
                          key=lambda name: ratings.defensive_value(t, name))
        # Persist a real position and ordinary tools. Tactical roles expire
        # with the card, including for saves that formerly stored them.
        if pos in ratings.OFFENSE_ONLY | {"N", "NF", ""}:
            t = ratings.tools(row)
            pos = max(sorted(t.eligible), key=lambda name: ratings.defensive_value(t, name),
                      default="UT")
        updated = dict(row, position=pos, is_joker=0)
        archetype = archetypes.classify_position_player(updated)
        positions = archetypes.field_capable_positions(updated)
        yield (pos, 0, archetypes.classify_roster_slot(updated),
               ",".join(positions), int(archetypes.is_hit_capable(updated)),
               int(archetypes.is_run_capable(updated)), int(archetypes.is_two_way(updated)),
               archetype, row["id"])


def retire_legacy_roles(conn):
    """Convert legacy player labels once. Leave tools, salaries and stats intact."""
    legacy = conn.execute("""SELECT * FROM players WHERE is_pitcher=0 AND
        (is_joker=1 OR roster_slot='joker' OR position IN ('J','JKR','N','NF','DH')
         OR ',' || role_field_pos || ',' LIKE '%,N,%')""").fetchall()
    for original in legacy:
        row = dict(original)
        if row["is_joker"] or row["roster_slot"] == "joker":
            conn.execute("""UPDATE game_batter_stats SET game_position='J', entry_type='joker'
                            WHERE player_id=? AND COALESCE(game_position,'')=''
                              AND COALESCE(entry_type,'starter') IN ('starter','joker')""",
                         (row["id"],))
        t = ratings.tools(row)
        if t.position == "UT":
            row["position"] = max(sorted(t.eligible),
                                  key=lambda pos: ratings.defensive_value(t, pos), default="UT")
        conn.execute("""UPDATE players SET position=?, is_joker=0, roster_slot=?, archetype=?,
                        role_field_pos=?, role_hit=?, role_run=?, role_two_way=? WHERE id=?""",
                     (row["position"], archetypes.classify_roster_slot(row),
                      archetypes.classify_position_player(row), ",".join(sorted(t.eligible)),
                      int(archetypes.is_hit_capable(row)), int(archetypes.is_run_capable(row)),
                      int(archetypes.is_two_way(row)), row["id"]))


def realign_rosters():
    """One assignment per club, after development and any roster turnover."""
    with db.get_conn() as conn:
        teams = conn.execute("SELECT id, power_play_enabled FROM teams ORDER BY id").fetchall()
        moves = []
        for team in teams:
            rows = [dict(r) for r in conn.execute(
                """SELECT * FROM players WHERE team_id=? AND is_pitcher=0 AND is_active=1
                   ORDER BY id""", (team["id"],))]
            pp = bool(team["power_play_enabled"] or config.POWER_PLAY_ENABLED)
            updates = list(_offseason_rows(rows, pp))
            old = {p["id"]: p for p in rows}
            for pos, *_, pid in updates:
                was = old[pid]["position"]
                if was != pos:
                    moves.append(dict(team_id=team["id"], player_id=pid, previous=was,
                                      position=pos))
            conn.executemany("""UPDATE players SET position=?, is_joker=?, roster_slot=?,
                                role_field_pos=?, role_hit=?, role_run=?, role_two_way=?, archetype=?
                                WHERE id=?""", updates)
    return moves


def deploy(rows, fielders, plan):
    """Apply one card to game objects only. Never reclassify a saved player."""
    slots = {pid: slot for slot, pid in plan}
    starters, jokers, bench = [], [], []
    for row, player in zip(rows, fielders, strict=True):
        slot = slots.get(row["id"], "")
        tools = ratings.tools(row)
        player.position = tools.position
        player.game_position = ""
        tags = sorted(tools.eligible)
        if slot == "N":
            tags.append("N")
        player.role_field_pos = ",".join(tags)
        if slot.startswith("J_"):
            player.game_position = "J"
            player.roster_slot = "joker"
            player.archetype = slot[2:]
            jokers.append(player)
            continue
        if player.roster_slot == "joker" or row.get("is_joker"):
            ordinary = dict(row, is_joker=0)
            player.roster_slot = archetypes.classify_roster_slot(ordinary)
            player.archetype = archetypes.classify_position_player(ordinary)
            player.role_hit = archetypes.is_hit_capable(ordinary)
            player.role_run = archetypes.is_run_capable(ordinary)
            player.role_two_way = archetypes.is_two_way(ordinary)
        if slot in FIELD:
            player.game_position = slot
            starters.append(player)
        else:
            bench.append(player)
    return starters, jokers, bench


def select_fielders(rows, engine_players, power_play=False):
    """Share the club lineup rules with alternate competitions."""
    pairs = [(dict(row, id=row.get("id") or i + 1), ep) for i, (row, ep) in
             enumerate(zip(rows, engine_players, strict=True)) if not ep.is_pitcher]
    hitters = [row for row, _ in pairs]
    plan = assign(hitters, power_play=power_play)
    if not plan:
        plan = [(slot, row["id"]) for slot, row in zip(FIELD, hitters)]
    return deploy(hitters, [ep for _, ep in pairs], plan)
