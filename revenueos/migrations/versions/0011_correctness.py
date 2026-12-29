"""Closed months take no decision, access by company, which run counts, and checks of runs and of the history."""
from pathlib import Path

from alembic import op

revision, down_revision = "0011", "0010"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0011_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
