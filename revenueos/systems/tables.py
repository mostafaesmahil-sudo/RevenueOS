from sqlalchemy import Boolean, Column, Date, DateTime, Integer, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB

from ..core.db import metadata
from ..identity.tables import new_id, now

connection = Table("connection", metadata, Column("id", Uuid, **new_id), Column("org_id", Uuid, nullable=False), Column("source_id", Uuid, nullable=False), Column("system", Text, nullable=False), Column("settings", JSONB, nullable=False), Column("active", Boolean, nullable=False),
                   Column("every_day", Integer), Column("at_hour", Integer, nullable=False), Column("day_by", Uuid), Column("day_tried", Date), Column("created_by", Uuid, nullable=False), Column("created_at", DateTime(True), **now))
connection_pull = Table("connection_pull", metadata, Column("id", Uuid, **new_id), Column("org_id", Uuid, nullable=False), Column("connection_id", Uuid, nullable=False), Column("date_from", Date, nullable=False), Column("date_to", Date, nullable=False), Column("answer", Text, nullable=False),
                        Column("rows_read", Integer, nullable=False), Column("batch_id", Uuid), Column("said", Text, nullable=False), Column("theirs", Text, nullable=False), Column("alone", Boolean, nullable=False), Column("started_at", DateTime(True), nullable=False), Column("created_by", Uuid, nullable=False), Column("created_at", DateTime(True), **now))
