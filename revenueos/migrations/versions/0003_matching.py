"""Matching: provider rules with two people, frozen runs, matches and open items."""
from pathlib import Path

from alembic import op

revision, down_revision = "0003", "0002"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0003_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
