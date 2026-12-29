from sqlalchemy import ARRAY, BigInteger, Boolean, Column, Date, DateTime, Integer, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB

from ..core.db import metadata
from ..identity.tables import new_id, now
from ..ledger.tables import money, org, serial

uid = lambda name, **k: Column(name, Uuid, nullable=False, **k)
words = lambda *names: [Column(n, Text, nullable=False) for n in names]
made = lambda: Column("created_at", DateTime(True), **now)
settlement_rule = Table("settlement_rule", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), uid("provider_id"), Column("version", Integer, nullable=False), Column("params", JSONB, nullable=False), uid("created_by"), made())
settlement_rule_approval = Table("settlement_rule_approval", metadata, uid("rule_id", primary_key=True), org(), uid("approved_by"), made())
recon_run = Table("recon_run", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), Column("date_from", Date, nullable=False), Column("date_to", Date, nullable=False), Column("as_of", Date), *words("engine"), *(Column(n, JSONB, nullable=False) for n in ("limits", "inputs", "rules")), Column("contracts", JSONB, nullable=False, server_default="[]"), Column("decided", JSONB, nullable=False, server_default="{}"), *words("input_print"),
                  Column("status", Text, nullable=False, server_default="running"), Column("totals", JSONB), Column("result_print", Text), uid("created_by"), made(), Column("finished_at", DateTime(True)), Column("cleared_at", DateTime(True)))
settlement = Table("settlement", metadata, serial(), org(), uid("run_id"), *words("label"), Column("provider_id", Uuid), Column("due", Date, nullable=False), *words("currency"), Column("places", Integer, nullable=False), *(money(n, nullable=False) for n in ("gross", "fee", "vat", "net")), *words("basis"), Column("sales", Integer, nullable=False),
                   Column("terminals", ARRAY(Text), nullable=False), Column("batches", ARRAY(Text), nullable=False), *words("scheme"), Column("approved", Boolean), Column("margin", Boolean, nullable=False), Column("key", Text, nullable=False, server_default=""))
settlement_line = Table("settlement_line", metadata, org(), uid("run_id", primary_key=True), Column("settlement_id", BigInteger, nullable=False), Column("txn_id", BigInteger, primary_key=True))
recon_match = Table("recon_match", metadata, serial(), org(), uid("run_id"), Column("step", Integer, nullable=False), *words("rule", "type"), Column("final", Boolean, nullable=False), money("difference", nullable=False), Column("days", Integer, nullable=False), *words("currency", "why"), Column("decision_id", Uuid))
match_line = Table("match_line", metadata, org(), uid("run_id"), Column("match_id", BigInteger, nullable=False), *words("side"), Column("txn_id", BigInteger), Column("settlement_id", BigInteger), *words("part"), money("amount", nullable=False))
finding = Table("finding", metadata, serial(), org(), uid("run_id"), Column("step", Integer, nullable=False), *words("kind", "sentence"))
open_item = Table("open_item", metadata, serial(), org(), uid("run_id"), Column("step", Integer, nullable=False), *words("side"), Column("txn_id", BigInteger), Column("settlement_id", BigInteger), money("amount", nullable=False), *words("class"), Column("finding_id", BigInteger), Column("decision_id", Uuid))
run_choice = Table("run_choice", metadata, Column("id", Uuid, **new_id), org(), uid("run_id"), *words("reason"), uid("created_by"), made())
run_check = Table("run_check", metadata, Column("id", Uuid, **new_id), org(), uid("run_id"), *words("answer", "engine"), Column("places", JSONB, nullable=False), uid("created_by"), made())
