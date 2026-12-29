from sqlalchemy import Boolean, Column, DateTime, Integer, Table, Text, Uuid, text

from ..core.db import metadata

new_id = {"primary_key": True, "server_default": text("gen_random_uuid()")}
now = {"nullable": False, "server_default": text("now()")}

organization = Table("organization", metadata, Column("id", Uuid, **new_id), Column("name", Text, nullable=False), Column("reporting_currency", Text, nullable=False), Column("ai_mode", Text, nullable=False, server_default="off"), Column("created_at", DateTime(True), **now))
app_user = Table("app_user", metadata, Column("id", Uuid, **new_id), Column("email", Text, nullable=False), Column("name", Text, nullable=False), Column("password_hash", Text, nullable=False),
                 Column("active", Boolean, nullable=False, server_default=text("true")), Column("failed_count", Integer, nullable=False, server_default=text("0")), Column("locked_until", DateTime(True)), Column("created_at", DateTime(True), **now), Column("must_change", Boolean, nullable=False, server_default=text("false")))
membership = Table("membership", metadata, Column("org_id", Uuid, primary_key=True), Column("user_id", Uuid, primary_key=True), Column("role", Text, nullable=False), Column("created_at", DateTime(True), **now), Column("active", Boolean, nullable=False, server_default=text("true")), Column("all_companies", Boolean, nullable=False, server_default=text("true")))
membership_entity = Table("membership_entity", metadata, *(Column(n, Uuid, primary_key=True) for n in ("org_id", "user_id", "entity_id")), Column("created_at", DateTime(True), **now))
user_session = Table("user_session", metadata, Column("token_hash", Text, primary_key=True), Column("user_id", Uuid, nullable=False), Column("org_id", Uuid, nullable=False), Column("created_at", DateTime(True), **now), Column("expires_at", DateTime(True), nullable=False), Column("ended_at", DateTime(True)), Column("seen_at", DateTime(True), **now))
