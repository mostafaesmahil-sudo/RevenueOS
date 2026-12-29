"""Fees: contracts with versions, one frozen answer for every charge, and overcharges confirmed by a second person."""
from pathlib import Path

from alembic import op

revision, down_revision = "0004", "0003"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0004_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
