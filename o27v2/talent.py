"""Front offices use the card's Current projection, with one market per decision."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from o27v2 import ratings


# Translate rank continuously into the grade units used by asks, bids and budgets.
# Keep more precision than the six visible bands when comparing two players.
_SCALE = ((0, 20), (15, 38), (45, 48), (50, 50), (75, 59), (90, 66),
          (98, 76), (100, 90))
_current = ContextVar("talent_market", default=None)
_neutral = {role: ratings.Pool([], role) for role in (False, True)}


def _grade(rank):
    for (lo, a), (hi, b) in zip(_SCALE, _SCALE[1:]):
        if rank <= hi:
            return a + (b - a) * (rank - lo) / (hi - lo)
    return _SCALE[-1][1]


class Market:
    def __init__(self, pools):
        self.pools = pools
        self.scores = {}

    def evaluate(self, player):
        # Only the role, eligibility and underlying tools matter. Two active
        # and reserve players with identical tools receive the same grade.
        key = tuple(player.get(k) for k in ratings._COLUMNS if k not in ("id", "team_id", "age"))
        if key not in self.scores:
            pool = self.pools[bool(player.get("is_pitcher"))]
            runs = pool.values(ratings.tools(player))["overall"]
            rank = ratings.percentile(pool.curves["overall"], runs)
            if rank is None:
                # A league may have no active players at this role yet.
                grade = min(95., max(20., 50 + runs / 1.4))
            else:
                grade = _grade(rank)
            self.scores[key] = grade, rank, runs
        return self.scores[key]


@contextmanager
def market(players=None):
    """Pin the pre-transaction pool, including while an auction releases players."""
    if players is None and _current.get() is not None:
        yield _current.get()
        return
    if players is None:
        pools = ratings.active_curves()
    else:
        groups = {False: [], True: []}
        for p in players:
            groups[bool(p.get("is_pitcher"))].append(p)
        pools = {role: ratings.Pool(group, role) for role, group in groups.items()}
    board = Market(pools)
    token = _current.set(board)
    try:
        yield board
    finally:
        _current.reset(token)


def decision(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with market():
            return fn(*args, **kwargs)
    return wrapped


def evaluate(p):
    board = _current.get()
    if board is None:
        # A detached tool sheet can be evaluated before a save exists.
        board = Market(ratings.active_curves() if "team_id" in p else _neutral)
    return board.evaluate(p)


def overall(p):
    return round(evaluate(p)[0])


def rank_key(p):
    grade, _, runs = evaluate(p)
    return grade, runs


def stars(p):
    rank = evaluate(p)[1]
    return ratings.stars(rank) if rank is not None else None
