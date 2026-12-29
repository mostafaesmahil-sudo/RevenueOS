"""The general ledger: its accounts and lines, the comparison with the bank, and closing a month."""
from pathlib import Path

from alembic import op

revision, down_revision = "0008", "0007"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0008_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
