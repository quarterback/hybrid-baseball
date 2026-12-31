"""Run Expectancy for O27.

Two RE tables, both keyed off `game_pa_log` state stamps:

  RE24-O27 — Run Expectancy by (bases_mask, outs_in_half).
    Standard sabermetric matrix adapted to O27's 27-out half. The
    `outs` axis is bucketed in groups of 3 (0-2, 3-5, …, 24-26) so the
    sample per cell is large enough to be useful — that gives a
    9 × 8 = 72-cell table instead of 27 × 8 = 216.

  RE-by-outs-remaining — coarser 1-D curve: expected runs scored from
    this state to end-of-half, given outs already recorded. Useful for
    the "how much offence is left?" headline plot.

Both tables are built from a single linear scan of every regulation
(phase=0) PA-log row. For each event we know:
  - the bucket (bases_before, outs_before)
  - how many runs scored from THIS PA to the end of the half

Rows are inserted in play order. ab_seq is local to each batter.
Use the regulation score and the pre-play margin to count future runs,
including runs scored on plays absent from the contact log.

Functions return plain dicts so the web layer can JSON-serialise them.
"""
from __future__ import annotations
from collections import defaultdict
from typing import Iterable

from o27v2 import db


# Bases mask: 3-bit, bit0 = 1B, bit1 = 2B, bit2 = 3B.
_BASES_LABELS = {
    0: "___",
    1: "1__",
    2: "_2_",
    3: "12_",
    4: "__3",
    5: "1_3",
    6: "_23",
    7: "123",
}


def bases_label(mask: int | None) -> str:
    """Render a base-mask as a 3-char glyph (1B/2B/3B occupied).
    `None` (legacy rows) renders as '???'.
    """
    if mask is None:
        return "???"
    return _BASES_LABELS.get(int(mask), "???")


def _outs_bucket(outs: int) -> int:
    """Map raw outs (0..26) to a 3-out bucket (0..8).
    Out 27 is the half-ending out and never appears in outs_before, so
    we never need bucket 9.
    """
    return min(8, max(0, outs // 3))


_OUTS_BUCKET_LABELS = {
    0: "0-2", 1: "3-5", 2: "6-8",
    3: "9-11", 4: "12-14", 5: "15-17",
    6: "18-20", 7: "21-23", 8: "24-26",
}


def _team_in(team_ids, col="team_id"):
    """SQL fragment restricting `col` to team_ids, or '' when unfiltered."""
    if not team_ids:
        return ""
    ids = ",".join(str(int(t)) for t in team_ids)
    return f" AND {col} IN ({ids})"


def _iter_halves(team_ids=None) -> Iterable[list[dict]]:
    """Yield each regulation half as a list of PA-log rows ordered
    chronologically. Halves with NULL state stamps (legacy rows) are
    skipped.
    """
    # Keep both opponents when filtering. The chase starts with the
    # other team's regulation score on the board, even after a declaration.
    totals = {(r["game_id"], r["team_id"]): r["runs"] for r in db.fetchall("""
        SELECT game_id, team_id, SUM(runs) AS runs FROM game_batter_stats
        WHERE phase=0 GROUP BY game_id, team_id
    """)}
    rows = db.fetchall(
        """
        SELECT pa.game_id, pa.team_id, pa.phase, pa.outs_before, pa.bases_before,
               pa.score_diff_before, pa.runs_scored, g.home_bats_first,
               g.home_team_id, g.away_team_id
        FROM game_pa_log pa JOIN games g ON g.id=pa.game_id
        WHERE pa.phase=0 AND pa.outs_before IS NOT NULL"""
        + _team_in(team_ids, "pa.team_id")
        + " ORDER BY pa.game_id, pa.team_id, pa.id"
    )

    def annotate(half):
        first = half[0]
        gid, team = first["game_id"], first["team_id"]
        home = team == first["home_team_id"]
        opponent = first["away_team_id"] if home else first["home_team_id"]
        total = totals.get((gid, team))
        against = 0 if home == bool(first["home_bats_first"]) else totals.get((gid, opponent))
        # Older logs may lack batting order or a score stamp. For those
        # rows use the runs recorded on contact from this event onward.
        tail = 0
        for event in reversed(half):
            tail += event["runs_scored"] or 0
            margin = event["score_diff_before"]
            future = tail
            if (total is not None and against is not None and
                    first["home_bats_first"] is not None and margin is not None):
                scored = margin + against
                if 0 <= scored <= total:
                    future = total - scored
            event["future_runs"] = future
        first["half_runs"] = total if total is not None else tail
        return half

    current_key = None
    bucket: list[dict] = []
    for r in rows:
        key = (r["game_id"], r["team_id"], r["phase"])
        if key != current_key:
            if bucket:
                yield annotate(bucket)
            bucket = []
            current_key = key
        bucket.append(r)
    if bucket:
        yield annotate(bucket)


def build_re_table(team_ids=None) -> dict:
    """Build the RE24-O27 matrix.

    Returns:
        {
            "n_halves":  int,
            "n_events":  int,
            "league_avg_runs_per_half": float,
            "cells": [
                {
                    "bases":   int (0..7),
                    "bases_label": "12_" etc,
                    "outs_bucket": int (0..8),
                    "outs_label":  "0-2" etc,
                    "n":       int,        # event count in this cell
                    "re":      float,      # mean future runs
                    "re_std":  float,      # population stdev
                },
                ...
            ],
            # Convenience pivots for the template:
            "matrix": {bases_int: {outs_bucket_int: {n, re}}},
        }
    """
    sums:   dict[tuple[int, int], float] = defaultdict(float)
    sumsq:  dict[tuple[int, int], float] = defaultdict(float)
    counts: dict[tuple[int, int], int]   = defaultdict(int)

    n_halves = 0
    n_events = 0
    total_runs = 0
    for half in _iter_halves(team_ids):
        n_halves += 1
        n_events += len(half)
        total_runs += half[0]["half_runs"]
        for ev in half:
            bases = int(ev["bases_before"]) if ev["bases_before"] is not None else 0
            outs  = int(ev["outs_before"])  if ev["outs_before"]  is not None else 0
            bucket = _outs_bucket(outs)
            key = (bases, bucket)
            fr = ev["future_runs"]
            sums[key]   += fr
            sumsq[key]  += fr * fr
            counts[key] += 1

    cells: list[dict] = []
    matrix: dict[int, dict[int, dict]] = {}
    for (bases, ob), n in counts.items():
        mean = sums[(bases, ob)] / n if n else 0.0
        var  = (sumsq[(bases, ob)] / n - mean * mean) if n else 0.0
        std  = max(0.0, var) ** 0.5
        cell = {
            "bases":       bases,
            "bases_label": bases_label(bases),
            "outs_bucket": ob,
            "outs_label":  _OUTS_BUCKET_LABELS[ob],
            "n":           n,
            "re":          round(mean, 3),
            "re_std":      round(std, 3),
        }
        cells.append(cell)
        matrix.setdefault(bases, {})[ob] = {"n": n, "re": cell["re"]}

    cells.sort(key=lambda c: (c["outs_bucket"], c["bases"]))

    return {
        "n_halves": n_halves,
        "n_events": n_events,
        "league_avg_runs_per_half": (total_runs / n_halves) if n_halves else 0.0,
        "cells":    cells,
        "matrix":   matrix,
    }


def build_re_by_outs_remaining(team_ids=None) -> dict:
    """Run-expectancy curve indexed purely by outs already recorded.

    Returns:
        {
            "n_halves": int,
            "curve": [
                {"outs_so_far": 0, "outs_remaining": 27, "n": …, "re": …},
                {"outs_so_far": 1, "outs_remaining": 26, "n": …, "re": …},
                ...
                {"outs_so_far": 26, "outs_remaining": 1, "n": …, "re": …},
            ],
        }
    """
    sums:   dict[int, float] = defaultdict(float)
    counts: dict[int, int]   = defaultdict(int)

    n_halves = 0
    for half in _iter_halves(team_ids):
        n_halves += 1
        for ev in half:
            outs = int(ev["outs_before"] or 0)
            sums[outs] += ev["future_runs"]
            counts[outs] += 1

    curve = []
    for o in range(27):
        n = counts.get(o, 0)
        re = (sums[o] / n) if n else 0.0
        curve.append({
            "outs_so_far":    o,
            "outs_remaining": 27 - o,
            "n":              n,
            "re":             round(re, 3),
        })
    return {"n_halves": n_halves, "curve": curve}


def build_re_by_bases(team_ids=None) -> dict:
    """Marginal RE by base state (collapsed across outs)."""
    sums:   dict[int, float] = defaultdict(float)
    counts: dict[int, int]   = defaultdict(int)

    for half in _iter_halves(team_ids):
        for ev in half:
            bases = int(ev["bases_before"] or 0)
            sums[bases] += ev["future_runs"]
            counts[bases] += 1

    rows = []
    for b in range(8):
        n = counts.get(b, 0)
        rows.append({
            "bases":       b,
            "bases_label": bases_label(b),
            "n":           n,
            "re":          round((sums[b] / n) if n else 0.0, 3),
        })
    return {"rows": rows}
