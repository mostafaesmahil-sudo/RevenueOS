"""The place for a person's own AI. It is off until an administrator opens it. And a file added by mistake can be taken back."""
from pathlib import Path

from alembic import op

revision, down_revision = "0009", "0008"


def _run(name):
    op.get_bind().exec_driver_sql((Path(__file__).parent / f"0009_{name}.sql").read_text(encoding="utf-8").replace("%", "%%"))


def upgrade():
    _run("up")


def downgrade():
    _run("down")
