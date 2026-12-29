"""The approved cases (docs/scenarios) must come out of the engine exactly as they were signed."""
import json
from datetime import date, time
from decimal import Decimal as D
from pathlib import Path

import pytest

from revenueos.imports.values import code
from revenueos.matching.deposits import match_deposits
from revenueos.matching.model import Item, Limits, Result, Settlement, money
from revenueos.matching.sales import match_sales

ALL = json.loads((Path(__file__).resolve().parents[2] / "docs" / "scenarios" / "scenarios.json").read_text(encoding="utf-8"))
CASES = [s for s in ALL if {"matches", "open"} & set(s["expect"]) and not s["given"].get("contract")]
cents = lambda s: int(D(s) * 100)


def item(r, side):
    d, _, t = r["date"].partition(" ")
    return Item(r["id"], r["id"], date.fromisoformat(d), cents(r.get("amount") or r["gross"]), r["currency"], time=time.fromisoformat(t) if t else None, ref=code(r.get("ref", ""))[0], terminal=r.get("terminal", "") if side != "bank" else "", fee=cents(r.get("fee", "0")), vat=cents(r.get("vat", "0")), text=r.get("text", ""))


def play(s):
    g, e, out = s["given"], s["expect"], Result()
    steps = {x["step"] for x in e.get("matches", []) + e.get("open", [])}
    if 1 in steps:
        match_sales([item(r, "pos") for r in g.get("pos", [])], [item(r, "provider") for r in g.get("provider", [])], Limits(), out)
    if 3 in steps:
        G = [Settlement(r["id"], r["id"], date.fromisoformat(r["due"]), r["currency"], *(cents(r[k]) for k in ("gross", "fee", "vat", "net")), batches=frozenset([r["batch"]] if r["batch"] else [])) for r in g.get("settlement", [])]
        match_deposits(G, [item(r, "bank") for r in g.get("bank", [])], Limits(), out, date.fromisoformat(e["as_of"]) if "as_of" in e else None)
    return out


def test_most_cases_are_played():
    assert len(CASES) == 28


@pytest.mark.parametrize("s", CASES, ids=lambda s: s["id"])
def test_case(s):
    out, e = play(s), s["expect"]

    def side(lines):
        t = {}
        for i, _, a in lines:
            t[i] = t.get(i, 0) + a
        return {i: money(a, "SAR").replace(",", "") for i, a in t.items()}
    got = [dict(step=m.step, rule=m.rule, type=m.type, left=side(m.left), right=side(m.right), final=m.final) for m in out.matches]
    key = lambda m: json.dumps(m, sort_keys=True)
    assert sorted(got, key=key) == sorted(e.get("matches", []), key=key)
    assert sorted((o.step, o.id, money(o.minor, "SAR").replace(",", ""), o.cls) for o in out.open) == sorted((o["step"], o["id"], o["amount"], o["cls"]) for o in e.get("open", []))
    assert sorted(f.text for f in out.findings) == sorted(e.get("exceptions", []))
    assert all(m.why and not m.difference for m in out.matches)
