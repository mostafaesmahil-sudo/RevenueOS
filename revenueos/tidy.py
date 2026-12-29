"""Removes the details of old runs that a newer run of the same company and period replaced. Their totals, inputs and fingerprints stay, and so does every file and every record.
Only the owner of the database can do this: the program itself can never delete."""
import psycopg
from sqlalchemy.engine import make_url

PARTS = ("fee_assessment_line", "fee_assessment", "fx_difference", "open_item", "match_line", "recon_match", "finding", "settlement_line", "settlement")
OLD = """select r.id, r.org_id from recon_run r where r.status = 'finished' and r.cleared_at is null and r.created_at < now() - make_interval(days => %(days)s)
    and exists (select 1 from recon_run n where n.org_id = r.org_id and n.entity_id = r.entity_id and n.date_from = r.date_from and n.date_to = r.date_to and n.status = 'finished' and n.created_at > r.created_at)
    and not exists (select 1 from run_choice h where h.run_id = r.id) and not exists (select 1 from decision d where d.run_id = r.id) and not exists (select 1 from fee_claim f where f.run_id = r.id) and not exists (select 1 from exception_action a where a.run_id = r.id and a.kind = 'decision')
    and not exists (select 1 from ledger_run l where l.card_run_id = r.id) and not exists (select 1 from account_check k where k.card_run_id = r.id)
    and not exists (select 1 from period_close p, jsonb_array_elements(p.state->'items') i where i->>'link' = r.id::text) order by r.created_at"""


def tidy(url, days=30, really=True):
    """Returns the number of runs, and the bytes before and after."""
    u = make_url(url)
    with psycopg.connect(host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database, autocommit=True) as c:
        size = lambda: c.execute("select pg_database_size(current_database())").fetchone()[0]
        before, found = size(), c.execute(OLD, {"days": days}).fetchall()
        if not found or not really:
            return len(found), before, before
        with c.transaction():
            for t in (*PARTS, "recon_run"):  # the lock keeps everybody else out until the protection is back
                c.execute(f"alter table {t} disable trigger user")
            ids = [r[0] for r in found]
            for t in PARTS:
                c.execute(f"delete from {t} where run_id = any(%s)", [ids])
            c.execute("update recon_run set cleared_at = now() where id = any(%s)", [ids])
            for t in (*PARTS, "recon_run"):
                c.execute(f"alter table {t} enable trigger user")
            for i, org in found:
                c.execute("insert into audit_log(org_id, action, record, record_id) values (%s, 'details removed', 'recon_run', %s)", [org, str(i)])
        for t in PARTS:
            c.execute(f"vacuum full analyze {t}")
        return len(found), before, size()
