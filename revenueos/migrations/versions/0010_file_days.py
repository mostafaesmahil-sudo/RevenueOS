"""Money of days that the other file does not hold has its own place."""
from pathlib import Path

from alembic import op

revision, down_revision = "0010", "0009"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0010_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
