"""Passwords people choose themselves, accounts that can be stopped, sessions that end when nobody works, and failed sign-ins in the history."""
from pathlib import Path

from alembic import op

revision, down_revision = "0006", "0005"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0006_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
