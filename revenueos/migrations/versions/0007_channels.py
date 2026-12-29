"""Sales channels, payment gateways, smaller storage, and old runs that keep only their totals."""
from pathlib import Path

from alembic import op

revision, down_revision = "0007", "0006"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0007_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
