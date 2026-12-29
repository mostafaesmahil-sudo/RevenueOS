from alembic import context
from sqlalchemy import text

from revenueos.core.config import url
from revenueos.core.db import connect

target = context.config.attributes.get("url") or url("owner")
with connect(target).connect() as c:
    context.configure(connection=c, transactional_ddl=True)
    with context.begin_transaction():
        c.execute(text("select pg_advisory_xact_lock(74110)"))  # two installers at once wait for each other
        context.run_migrations()
