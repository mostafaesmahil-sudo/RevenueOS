"""The general ledger as the accounting system exported it, its comparison with the bank and with the sales, and the closing of a month."""
from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, Integer, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB

from ..core.db import metadata
from ..identity.tables import new_id
from ..ledger.tables import money, org, serial
from ..matching.tables import made, uid, words
from ..reference.tables import active

line = lambda: (Column("entry_id", BigInteger), Column("txn_id", BigInteger))
ledger_account = Table("ledger_account", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), *words("code", "name", "role"), Column("bank_account_id", Uuid), Column("channel", Text, nullable=False, server_default=""), Column("provider_id", Uuid), Column("cash", Boolean, nullable=False, server_default="false"), Column("words", Text, nullable=False, server_default=""), active(), made())
ledger_entry = Table("ledger_entry", metadata, serial(), org(), uid("entity_id"), Column("source_row_id", BigInteger, nullable=False), *words("account_code"), Column("entry_date", Date, nullable=False), *words("currency"), Column("places", Integer, nullable=False), money("amount", nullable=False), *(Column(n, Text, nullable=False, server_default="") for n in ("reference", "document", "description")), uid("created_by"), made(), Column("void", Boolean, nullable=False, server_default="false"))
ledger_decision = Table("ledger_decision", metadata, Column("id", Uuid, **new_id), org(), uid("ledger_account_id"), *words("kind", "currency"), money("difference", nullable=False), *words("reason"), uid("created_by"), made())
ledger_decision_line = Table("ledger_decision_line", metadata, org(), uid("decision_id"), *line(), money("amount", nullable=False))
ledger_decision_verdict = Table("ledger_decision_verdict", metadata, uid("decision_id", primary_key=True), org(), Column("approved", Boolean, nullable=False), Column("note", Text, nullable=False, server_default=""), uid("decided_by"), made())
ledger_run = Table("ledger_run", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), uid("ledger_account_id"), uid("bank_account_id"), Column("date_from", Date, nullable=False), Column("date_to", Date, nullable=False), Column("before_id", Uuid), Column("card_run_id", Uuid), *words("currency"), money("ledger_balance"), money("bank_balance"), Column("bank_balance_from", Text, nullable=False, server_default=""), Column("inputs", JSONB, nullable=False),
                   Column("status", Text, nullable=False, server_default="running"), Column("totals", JSONB), uid("created_by"), made(), Column("finished_at", DateTime(True)))
ledger_match = Table("ledger_match", metadata, serial(), org(), uid("run_id"), *words("rule"), Column("final", Boolean, nullable=False), money("difference", nullable=False), *words("why"), Column("card_match_id", BigInteger), Column("decision_id", Uuid))
ledger_match_line = Table("ledger_match_line", metadata, org(), uid("run_id"), Column("match_id", BigInteger, nullable=False), *line(), money("amount", nullable=False))
ledger_open = Table("ledger_open", metadata, serial(), org(), uid("run_id"), *line(), money("amount", nullable=False), *words("class"), Column("why", Text, nullable=False, server_default=""), Column("carried", Boolean, nullable=False), Column("card_match_id", BigInteger))
account_check = Table("account_check", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), uid("ledger_account_id"), Column("date_from", Date, nullable=False), Column("date_to", Date, nullable=False), Column("before_id", Uuid), uid("card_run_id"), *words("currency"), money("ledger_balance"), Column("totals", JSONB, nullable=False), uid("created_by"), made())
account_check_line = Table("account_check_line", metadata, serial(), org(), uid("check_id"), Column("txn_id", BigInteger), Column("day", Date, nullable=False), money("amount", nullable=False), *words("why"), Column("carried", Boolean, nullable=False))
period_close = Table("period_close", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), Column("month", Date, nullable=False), *words("kind"), Column("note", Text, nullable=False, server_default=""), Column("state", JSONB, nullable=False), uid("created_by"), made())
period_close_verdict = Table("period_close_verdict", metadata, uid("close_id", primary_key=True), org(), Column("approved", Boolean, nullable=False), Column("note", Text, nullable=False, server_default=""), uid("decided_by"), made())
