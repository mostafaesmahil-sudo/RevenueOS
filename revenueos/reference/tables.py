from sqlalchemy import ARRAY, Boolean, Column, Date, DateTime, Integer, Table, Text, Uuid, text

from ..core.db import metadata
from ..identity.tables import new_id, now


def own(name, *cols):
    """A table of one organisation. The database adds the row protection."""
    return Table(name, metadata, Column("id", Uuid, **new_id), Column("org_id", Uuid, nullable=False), *cols, Column("created_at", DateTime(True), **now))


code, title = lambda: Column("code", Text, nullable=False), lambda: Column("name", Text, nullable=False)
active = lambda: Column("active", Boolean, nullable=False, server_default=text("true"))
currency = Table("currency", metadata, Column("code", Text, primary_key=True), Column("places", Integer, nullable=False))
legal_entity = own("legal_entity", code(), title(), Column("country", Text, nullable=False), Column("currency", Text, nullable=False), active())
branch = own("branch", Column("entity_id", Uuid, nullable=False), code(), title(), active())
provider = own("provider", code(), title(), Column("kind", Text, nullable=False), active())
calendar = own("calendar", title(), Column("weekend", ARRAY(Integer), nullable=False))
holiday = Table("holiday", metadata, Column("org_id", Uuid, primary_key=True), Column("calendar_id", Uuid, primary_key=True), Column("day", Date, primary_key=True), title())
payment_method = own("payment_method", code(), title(), Column("family", Text, nullable=False), active())
bank_account = own("bank_account", Column("entity_id", Uuid, nullable=False), Column("bank_name", Text, nullable=False), Column("number", Text, nullable=False), Column("currency", Text, nullable=False), active())
terminal = own("terminal", Column("provider_id", Uuid, nullable=False), Column("branch_id", Uuid, nullable=False), code(), active())
data_source = own("data_source", Column("kind", Text, nullable=False), title(), Column("provider_id", Uuid), Column("bank_account_id", Uuid), active(), Column("entity_id", Uuid), Column("currency", Text), Column("channel", Text, nullable=False, server_default=text("''")))
channel_code = own("channel_code", Column("provider_id", Uuid, nullable=False), code(), Column("channel", Text, nullable=False), active())
