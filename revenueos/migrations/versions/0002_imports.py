"""File imports: control totals, remembered column choices, rows set aside by rule."""
from pathlib import Path

from alembic import op

revision, down_revision = "0002", "0001"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0002_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
