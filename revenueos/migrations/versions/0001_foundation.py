"""Foundation: organisations, people, reference data, original rows, canonical transactions, audit."""
from pathlib import Path

from alembic import op

revision, down_revision = "0001", None
HERE = Path(__file__).with_suffix("")


def _run(name):
    op.get_bind().exec_driver_sql((HERE.parent / f"0001_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
