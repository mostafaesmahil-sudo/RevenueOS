from sqlalchemy import BigInteger, Boolean, Column, Computed, Date, Integer, LargeBinary, Numeric, Table, Text, Uuid

from ..core.db import metadata
from ..identity.tables import new_id
from ..ledger.tables import money, org, serial
from ..matching.tables import made, uid, words

late = lambda *names: [Column(n, Text, nullable=False, server_default="") for n in names]
maybe = lambda *names: [Column(n, Uuid) for n in names]
fx_rate = Table("fx_rate", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), *words("source", "target"), Column("rate", Numeric(18, 8), nullable=False), Column("valid_from", Date, nullable=False), Column("valid_to", Date), *words("document"), uid("created_by"), made())
fx_rate_approval = Table("fx_rate_approval", metadata, uid("rate_id", primary_key=True), org(), uid("approved_by"), made())
fx_difference = Table("fx_difference", metadata, org(), uid("run_id", primary_key=True), Column("settlement_id", BigInteger, primary_key=True, autoincrement=False), Column("txn_id", BigInteger, nullable=False), uid("rate_id"), money("amount", nullable=False), *words("currency"), money("expected", nullable=False), money("received", nullable=False), *words("target"),
                      Column("difference", Numeric(20, 3), Computed("received - expected")), Column("final", Boolean, nullable=False), *words("why"), *maybe("decision_id"))
exception_case = Table("exception_case", metadata, serial(), org(), uid("entity_id"), *words("kind", "name"), *late("currency"), *words("title"), Column("status", Text, nullable=False, server_default="new"), Column("priority", Text, nullable=False, server_default="normal"), *maybe("owner_id"), Column("class", Text), money("amount", nullable=False, server_default="0"),
                       Column("items", Integer, nullable=False, server_default="0"), Column("day_from", Date), Column("day_to", Date), *maybe("last_run_id"), Column("seen_as_of", Date), *maybe("resolved_by"), Column("resolved_how", Text), uid("created_by"), made())
seen = lambda: (org(), uid("run_id", primary_key=True), Column("case_id", BigInteger, primary_key=True, autoincrement=False))
exception_sighting = Table("exception_sighting", metadata, *seen(), *words("class"), money("amount", nullable=False), Column("items", Integer, nullable=False), Column("day_from", Date, nullable=False), Column("day_to", Date, nullable=False))
exception_line = Table("exception_line", metadata, *seen(), Column("key", Text, primary_key=True), Column("txn_id", BigInteger), Column("day", Date, nullable=False), money("amount", nullable=False), *words("sentence"))
exception_action = Table("exception_action", metadata, serial(), org(), Column("case_id", BigInteger, nullable=False), *words("kind"), *late("status_from", "status_to"), *maybe("owner_id"), Column("priority", Text), *late("note"), *maybe("file_id", "decision_id", "run_id"), uid("created_by"), made())
evidence_file = Table("evidence_file", metadata, Column("id", Uuid, **new_id), org(), *words("name"), Column("size", Integer, nullable=False), *words("sha256"), Column("content", LargeBinary, nullable=False), uid("created_by"), made())
decision = Table("decision", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), uid("run_id"), Column("case_id", BigInteger), *words("kind"), Column("step", Integer, nullable=False), *maybe("undoes"), *words("currency"), money("difference", nullable=False, server_default="0"), *words("reason"), uid("created_by"), made())
decision_line = Table("decision_line", metadata, org(), uid("decision_id", primary_key=True), *words("side"), Column("key", Text, primary_key=True), *words("label"), money("amount", nullable=False))
decision_verdict = Table("decision_verdict", metadata, uid("decision_id", primary_key=True), org(), Column("approved", Boolean, nullable=False), *late("note"), uid("decided_by"), made())
