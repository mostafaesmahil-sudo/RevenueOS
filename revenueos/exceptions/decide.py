"""What two people decided, put into a run: matches made by hand, and losses that were accepted. The engine never makes these itself."""
from __future__ import annotations

from dataclasses import dataclass

from ..matching.model import LOSS, Match


@dataclass(frozen=True, slots=True)
class Decision:
    id: object
    kind: str                   # manual_match, exchange or write_off
    step: int
    lines: tuple                # (side, key, amount). key: "t|<record>" or "s|<settlement key>"
    why: str


def key_of(x):
    """A name that stays the same from run to run. Settlements are built again in every run, so their number does not."""
    return f"s|{x.key}" if hasattr(x, "due") else f"t|{x.id}"


def by_hand(step, left, right, decisions, out):
    """Books approved manual matches first. Returns the records that are left for the rules."""
    index, used = {key_of(x): x for x in (*left, *right)}, set()
    worth = lambda x: x.net if hasattr(x, "due") else x.minor
    for d in decisions:
        if d.kind != "manual_match" or d.step != step:
            continue
        got = [(side, index.get(k), a) for side, k, a in d.lines]
        here = [x for _, x, _ in got if x is not None]
        if all(x.margin for x in here):
            if len(here) == len(got):  # it belongs to another period, but nobody else may take these records
                used |= {x.id for x in here}
            continue
        if len(here) < len(got) or any(worth(x) != a or x.id in used for _, x, a in got):
            out.find(step, "decision_unused", f"A manual match could not be used, because a record of it is missing or has another amount now: {', '.join(x.label for x in here)}", f"decision|{d.id}")
            continue
        part = lambda x: "net" if hasattr(x, "due") else ""
        side = lambda s: [(x.id, part(x), a) for w, x, a in got if w == s]
        days = [x.due if hasattr(x, "due") else x.date for x in here]
        a, b = side("left"), side("right")
        used |= {x.id for x in here}
        out.matches.append(Match(step, "M", "manual", a, b, True, d.why, sum(x[2] for x in b) - sum(x[2] for x in a), (max(days) - min(days)).days, d.id))
    return [x for x in left if x.id not in used], [x for x in right if x.id not in used]


def accept_losses(out, index, decisions):
    """An approved loss stays an open item, under its own name. If more is open than was approved, the item is a problem again."""
    lost = {(d.step, k): (a, d.id) for d in decisions if d.kind == "write_off" for _, k, a in d.lines}
    for o in out.open:
        a, by = lost.pop((o.step, key_of(index[o.id])), (0, None))
        if a * o.minor > 0 and abs(o.minor) <= abs(a):
            o.cls, o.decision = LOSS, by
    named = {key_of(x): x for x in index.values()} if lost else {}
    for (step, k), (_, by) in lost.items():
        if k in named and not named[k].margin:
            out.find(step, "decision_unused", f"{named[k].label} was accepted as a loss, but it is not open any more", f"decision|{by}")
