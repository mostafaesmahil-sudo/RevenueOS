from sqlalchemy import BigInteger, Boolean, Column, Computed, Date, Integer, Numeric, Table, Text, Uuid

from ..core.db import metadata
from ..identity.tables import new_id
from ..ledger.tables import money, org, serial
from ..matching.tables import made, uid, words

fee_contract = Table("fee_contract", metadata, Column("id", Uuid, **new_id), org(), uid("entity_id"), uid("provider_id"), Column("version", Integer, nullable=False), *words("currency"), Column("places", Integer, nullable=False), Column("valid_from", Date, nullable=False), Column("valid_to", Date), *words("level", "rounding"), money("tolerance", nullable=False), *words("document"), uid("created_by"), made())
fee_rule = Table("fee_rule", metadata, Column("id", Uuid, **new_id), org(), uid("contract_id"), *words("name", "applies"), Column("scheme", Text, nullable=False, server_default=""), Column("category", Text, nullable=False, server_default=""), Column("branch_id", Uuid), Column("rate", Numeric(9, 6), nullable=False), money("fixed", nullable=False), money("minimum"), money("maximum"), Column("vat_rate", Numeric(6, 3), nullable=False))
fee_contract_approval = Table("fee_contract_approval", metadata, uid("contract_id", primary_key=True), org(), uid("approved_by"), made())
fee_assessment = Table("fee_assessment", metadata, serial(), org(), uid("run_id"), *words("level"), Column("txn_id", BigInteger), Column("settlement_id", BigInteger), Column("provider_id", Uuid), Column("contract_id", Uuid), Column("rule_id", Uuid), Column("records", Integer, nullable=False), *words("currency"), money("basis"), money("expected"), money("actual"), Column("variance", Numeric(20, 3), Computed("actual - expected", persisted=True)), money("vat_expected"), money("vat_actual"), *words("class", "note"))
fee_assessment_line = Table("fee_assessment_line", metadata, org(), uid("run_id", primary_key=True), Column("assessment_id", BigInteger, nullable=False), Column("txn_id", BigInteger, primary_key=True))
fee_claim = Table("fee_claim", metadata, Column("id", Uuid, **new_id), org(), uid("run_id"), *words("outcome", "reason"), Column("evidence", Text, nullable=False, server_default=""), uid("created_by"), made())
fee_claim_line = Table("fee_claim_line", metadata, org(), uid("claim_id", primary_key=True), uid("run_id"), Column("assessment_id", BigInteger, primary_key=True))
fee_claim_decision = Table("fee_claim_decision", metadata, uid("claim_id", primary_key=True), org(), Column("approved", Boolean, nullable=False), Column("note", Text, nullable=False, server_default=""), uid("decided_by"), made())
