"""Cases with a full history, decisions by two people, and payments in another currency."""
from pathlib import Path

from alembic import op

revision, down_revision = "0005", "0004"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0005_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
