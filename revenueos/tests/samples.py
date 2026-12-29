"""The sample files, read by the importer and given to the engine without a database."""
from datetime import date
from pathlib import Path

from revenueos.imports import check, files
from revenueos.matching.model import Item

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def items(name, side):
    done = check.check(*files.read(SAMPLES / name), check.Context(side, "SAR", "SA", date(2026, 12, 26)))
    out = []
    for x in done.rows:
        t = x.txn
        if t:
            out.append(Item(f"{name[:12]}:{x.no}", f"{side} row {x.no}", t["txn_date"], t["amount"].minor, "SAR", t["kind"], t["txn_time"], t["reference"], t["auth_code"], t["terminal_code"], t["batch_code"], t["merchant_code"], t["scheme"], t["posting_date"],
                            t["fee"].minor if t["fee"] else 0, t["vat"].minor if t["vat"] else 0, provider=name if side == "provider" else None, text=t["description"], fee_known=bool(t["fee"]), vat_known=bool(t["vat"]), category=t["card_category"], card=t["scheme"] not in check.NOT_CARD))
    return out
