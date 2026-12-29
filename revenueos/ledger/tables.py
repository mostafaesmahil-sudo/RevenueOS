from sqlalchemy import ARRAY, BigInteger, Boolean, Column, Date, DateTime, Identity, Integer, Numeric, Table, Text, Time, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB

from ..core.db import metadata
from ..identity.tables import new_id, now

org = lambda: Column("org_id", Uuid, nullable=False)
serial = lambda: Column("id", BigInteger, Identity(always=True), primary_key=True)
money = lambda name, **k: Column(name, Numeric(20, 3), **k)

import_batch = Table("import_batch", metadata, Column("id", Uuid, **new_id), org(), Column("source_id", Uuid, nullable=False), Column("file_name", Text, nullable=False), Column("file_size", BigInteger, nullable=False), Column("sha256", Text, nullable=False),
                     Column("status", Text, nullable=False, server_default=text("'loading'")), Column("rows_read", Integer), Column("rows_rejected", Integer), Column("created_by", Uuid, nullable=False), Column("created_at", DateTime(True), **now), Column("finished_at", DateTime(True)),
                     Column("rows_ignored", Integer), Column("rows_blank", Integer), Column("companies", ARRAY(Uuid)), Column("mapping", JSONB), Column("parser", Text), Column("totals", JSONB), Column("notes", JSONB), Column("titles", ARRAY(Text)),
                     Column("taken_back_at", DateTime(True)), Column("taken_back_by", Uuid), Column("taken_back_why", Text))
import_mapping = Table("import_mapping", metadata, Column("id", Uuid, **new_id), org(), Column("source_id", Uuid, nullable=False), Column("signature", Text, nullable=False), Column("version", Integer, nullable=False), Column("mapping", JSONB, nullable=False), Column("created_by", Uuid, nullable=False), Column("created_at", DateTime(True), **now))
# The file exactly as it was read: every value as text, never changed. The cells are in the order of the titles of the import; older rows carry the titles themselves.
source_row = Table("source_row", metadata, serial(), org(), Column("batch_id", Uuid, nullable=False), Column("sheet", Text, nullable=False, server_default=text("''")), Column("row_no", Integer, nullable=False), Column("cells", JSONB, nullable=False),
                   Column("quality", Text, nullable=False), Column("reasons", ARRAY(Text), nullable=False, server_default=text("'{}'")), Column("fingerprint", Text, nullable=False, server_default=text("''")), Column("entity_id", Uuid))
# What the row means. A correction is a new version that names the one it replaces.
txn = Table("txn", metadata, serial(), org(), Column("side", Text, nullable=False), Column("kind", Text, nullable=False), Column("entity_id", Uuid), Column("branch_id", Uuid), Column("terminal_id", Uuid), Column("provider_id", Uuid), Column("bank_account_id", Uuid), Column("method_id", Uuid),
            Column("txn_date", Date, nullable=False), Column("txn_time", Time), Column("posting_date", Date), Column("currency", Text, nullable=False), Column("places", Integer, nullable=False), money("amount", nullable=False),
            Column("reference", Text, nullable=False, server_default=text("''")), Column("auth_code", Text, nullable=False, server_default=text("''")), Column("batch_code", Text, nullable=False, server_default=text("''")), Column("terminal_code", Text, nullable=False, server_default=text("''")), Column("channel", Text, nullable=False, server_default=text("''")), Column("description", Text, nullable=False, server_default=text("''")), Column("scheme", Text, nullable=False, server_default=text("''")), Column("merchant_code", Text, nullable=False, server_default=text("''")), Column("card_category", Text, nullable=False, server_default=text("''")),
            Column("version", Integer, nullable=False, server_default=text("1")), Column("replaces_id", BigInteger), Column("reason", Text, nullable=False, server_default=text("''")), Column("created_by", Uuid, nullable=False), Column("created_at", DateTime(True), **now), Column("void", Boolean, nullable=False, server_default=text("false")))
# Fee and VAT are separate records. They can never be added together by accident.
txn_component = Table("txn_component", metadata, Column("org_id", Uuid, nullable=False), Column("txn_id", BigInteger, primary_key=True), Column("kind", Text, primary_key=True), Column("currency", Text, nullable=False), Column("places", Integer, nullable=False), money("amount", nullable=False))
txn_source = Table("txn_source", metadata, Column("org_id", Uuid, nullable=False), Column("txn_id", BigInteger, primary_key=True), Column("source_row_id", BigInteger, primary_key=True))
