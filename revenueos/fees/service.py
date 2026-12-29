"""Contracts, the fee results of a run, and claims. Every decision needs two people."""
import json
from decimal import Decimal

from sqlalchemy import text

from ..core.db import work
from ..core.money import Money, places
from ..identity.permissions import need_second_person
from .calc import Contract, Rule, conflicts

PAGE = 200


class Unclear(ValueError):
    pass


def _rule(r, currency):
    minor = lambda k: None if r[k] is None else Money.of(r[k], currency).minor
    return Rule(str(r["id"]), r["applies"], Decimal(r["rate"]), minor("fixed"), minor("minimum"), minor("maximum"), Decimal(r["vat_rate"]), r["scheme"], r["category"], str(r["branch_id"] or ""))


def load(c, entity, only=None):
    """Every approved version, with its rules. only: the versions that an earlier run used."""
    rules = {}
    for r in c.execute(text("select r.* from fee_rule r join fee_contract k on k.id = r.contract_id join fee_contract_approval a on a.contract_id = k.id where k.entity_id = :e order by r.name, r.id"), {"e": entity}).mappings():
        rules.setdefault(r["contract_id"], []).append(r)
    return [Contract(str(k["id"]), str(k["provider_id"]), k["version"], k["currency"], k["valid_from"], k["valid_to"], tuple(_rule(r, k["currency"]) for r in rules[k["id"]]), k["level"], k["rounding"], Money.of(k["tolerance"], k["currency"]).minor)
            for k in c.execute(text("select k.* from fee_contract k join fee_contract_approval a on a.contract_id = k.id where k.entity_id = :e and (cast(:o as text[]) is null or cast(k.id as text) = any(:o)) order by k.provider_id, k.version"), {"e": entity, "o": only}).mappings()]


def propose_contract(engine, person, entity, provider, data):
    person.need("decision.propose")
    cur, rules = data["currency"], [{**r, "id": r["name"]} for r in data["rules"]]
    for r in rules:
        if r["maximum"] is not None and r["maximum"] < (r["minimum"] or 0):
            raise Unclear(f"Rule {r['name']}: the maximum is below the minimum")
    for a, b in conflicts([_rule(r, cur) for r in rules]):
        raise Unclear(f"Rules {a} and {b} can both apply to the same sale. Make one of them more specific")
    v = {"o": person.org_id, "u": person.user_id, "e": entity, "p": provider}
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"contract/{entity}/{provider}"})
        k = c.execute(text("""insert into fee_contract(org_id, entity_id, provider_id, version, currency, places, valid_from, valid_to, level, rounding, tolerance, document, created_by)
            select :o, :e, :p, coalesce(max(version), 0) + 1, :cur, :places, :a, :b, :level, :rounding, :tolerance, :document, :u from fee_contract where entity_id = :e and provider_id = :p returning id, version"""),
                      {**v, "cur": cur, "places": places(cur), "a": data["valid_from"], "b": data["valid_to"], **{n: data[n] for n in ("level", "rounding", "document")}, "tolerance": Money.of(data["tolerance"], cur).amount}).mappings().one()
        for r in rules:
            c.execute(text("insert into fee_rule(org_id, contract_id, name, applies, scheme, category, branch_id, rate, fixed, minimum, maximum, vat_rate) values (:o, :k, :name, :applies, :scheme, :category, :branch_id, :rate, :fixed, :minimum, :maximum, :vat_rate)"), {**r, "o": person.org_id, "k": k["id"]})
        return dict(k)


def approve_contract(engine, person, contract):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select created_by from fee_contract where id = :k"), {"k": contract}).first()
        if not r:
            raise Unclear("This contract was not found")
        need_second_person(r[0], person.user_id)
        if c.execute(text("select 1 from fee_contract_approval where contract_id = :k"), {"k": contract}).first():
            raise Unclear("This contract is already approved")
        c.execute(text("insert into fee_contract_approval(contract_id, org_id, approved_by) values (:k, :o, :u)"), {"k": contract, "o": person.org_id, "u": person.user_id})


def contracts(engine, person):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("""select k.id, k.entity_id, k.provider_id, p.name as provider, k.version, k.currency, k.valid_from, k.valid_to, k.level, k.rounding, k.tolerance, k.document, k.created_by, u.name as proposed_by, v.name as approved_by, a.created_at as approved_at,
              (select jsonb_agg(jsonb_build_object('name', r.name, 'applies', r.applies, 'scheme', r.scheme, 'category', r.category, 'branch_id', r.branch_id, 'rate', r.rate::text, 'fixed', r.fixed::text, 'minimum', r.minimum::text, 'maximum', r.maximum::text, 'vat_rate', r.vat_rate::text) order by r.name) from fee_rule r where r.contract_id = k.id) as rules
            from fee_contract k join provider p on p.id = k.provider_id join app_user u on u.id = k.created_by left join fee_contract_approval a on a.contract_id = k.id left join app_user v on v.id = a.approved_by order by p.name, k.version desc""")).mappings()]


# the engine says "proposed overcharge"; only an approved claim changes that word
STATUS = """case when d.approved and k.outcome = 'overcharge' then 'confirmed overcharge' when d.approved then 'explained variance' when k.id is not null then 'waiting for approval' else a.class end"""
CLAIMED = """left join lateral (select l.claim_id from fee_assessment_line mine join fee_assessment_line o on o.txn_id = mine.txn_id join fee_claim_line l on l.assessment_id = o.assessment_id left join fee_claim_decision x on x.claim_id = l.claim_id
      where mine.assessment_id = a.id and x.approved is distinct from false limit 1) z on a.class in ('proposed overcharge','undercharge','VAT difference') left join fee_claim k on k.id = z.claim_id left join fee_claim_decision d on d.claim_id = k.id"""
GROUPS = {"scheme": "coalesce(nullif(t.scheme, ''), 'not known')", "category": "coalesce(nullif(t.card_category, ''), 'not known')", "branch": "coalesce(b.name, 'not known')", "day": "t.txn_date::text", "month": "to_char(t.txn_date, 'YYYY-MM')"}


def summary(engine, person, run_id, by="scheme"):
    """What was charged, what was expected, and the effective rate. Fee and VAT stay apart, and so do currencies."""
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        q = lambda s: [dict(r) for r in c.execute(text(s), {"r": run_id}).mappings()]
        return {"classes": q(f"""select a.currency, {STATUS} as status, a.level, count(*) as checks, sum(a.records) as records, sum(a.actual) as actual, sum(a.expected) as expected, sum(a.variance) as variance, sum(a.vat_actual) as vat_actual, sum(a.vat_expected) as vat_expected
                    from fee_assessment a {CLAIMED} where a.run_id = :r group by 1, 2, 3 order by 1, 3, 2"""),
                "charged": q(f"""select p.name as provider, t.currency, {GROUPS[by]} as "group", count(*) as records, sum(t.amount) as gross, sum(f.amount) as fee, sum(v.amount) as vat, round(100 * sum(f.amount) / nullif(sum(t.amount), 0), 4) as effective_rate, round(avg(f.amount), t.places) as average_fee
                    from recon_run r join txn t on t.entity_id = r.entity_id and t.side = 'provider' and t.txn_date between r.date_from and r.date_to join fee_assessment_line l on l.run_id = r.id and l.txn_id = t.id left join provider p on p.id = t.provider_id
                    left join terminal m on m.id = t.terminal_id left join branch b on b.id = coalesce(t.branch_id, m.branch_id) left join txn_component f on f.txn_id = t.id and f.kind = 'fee' left join txn_component v on v.txn_id = t.id and v.kind = 'vat_on_fee' where r.id = :r group by 1, 2, 3, t.places order by 1, 2, 3""")}


def rows(engine, person, run_id, cls=None, after=0):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text(f"""select a.id, a.level, coalesce(t.reference, s.label) as name, coalesce(t.txn_date, s.due) as date, a.records, a.currency, a.basis, a.expected, a.actual, a.variance, a.vat_expected, a.vat_actual, a.class, {STATUS} as status, a.note, a.contract_id, r.name as rule, n.version as contract_version, k.id as claim_id
            from fee_assessment a {CLAIMED} left join txn t on t.id = a.txn_id left join settlement s on s.id = a.settlement_id left join fee_rule r on r.id = a.rule_id left join fee_contract n on n.id = a.contract_id
            where a.run_id = :r and a.id > :a and (cast(:c as text) is null or a.class = :c) order by a.id limit :n"""), {"r": run_id, "a": after, "c": cls, "n": PAGE}).mappings()]


def claim(engine, person, run_id, outcome, reason, evidence="", ids=None):
    """Without ids, every proposed overcharge of the run that is not in a claim yet."""
    person.need("decision.propose")
    with work(engine, person.org_id, person.user_id) as c:
        c.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"claim/{person.org_id}"})  # two people cannot claim one charge at the same moment
        if ids is None:
            ids = [r[0] for r in c.execute(text(f"""select a.id from fee_assessment a {CLAIMED} where a.run_id = :r and a.class = 'proposed overcharge' and k.id is null
                and not exists (select 1 from fee_assessment_line m join txn d on d.id = m.txn_id join recon_run n on n.id = m.run_id where m.assessment_id = a.id and period_is_closed(n.org_id, n.entity_id, d.txn_date)) order by a.id"""), {"r": run_id})]
        if not ids:
            raise Unclear("There is nothing to claim in this run, or its month is closed")
        if c.execute(text("select count(*) from fee_assessment where run_id = :r and id = any(:i)"), {"r": run_id, "i": ids}).scalar() != len(set(ids)):
            raise Unclear("Some of these fee checks do not belong to this run")
        k = c.execute(text("insert into fee_claim(org_id, run_id, outcome, reason, evidence, created_by) values (:o, :r, :w, :t, :e, :u) returning id"), {"o": person.org_id, "r": run_id, "w": outcome, "t": reason, "e": evidence, "u": person.user_id}).scalar()
        c.execute(text("insert into fee_claim_line(org_id, claim_id, run_id, assessment_id) select :o, :k, :r, unnest(cast(:i as bigint[]))"), {"o": person.org_id, "k": k, "r": run_id, "i": sorted(set(ids))})
        return {"id": str(k), "checks": len(set(ids))}


def decide(engine, person, claim_id, approved, note=""):
    person.need("decision.approve")
    with work(engine, person.org_id, person.user_id) as c:
        r = c.execute(text("select k.created_by, d.claim_id from fee_claim k left join fee_claim_decision d on d.claim_id = k.id where k.id = :k"), {"k": claim_id}).first()
        if not r or r[1]:
            raise Unclear("This claim is already decided" if r else "This claim was not found")
        need_second_person(r[0], person.user_id)
        c.execute(text("insert into fee_claim_decision(claim_id, org_id, approved, note, decided_by) values (:k, :o, :a, :n, :u)"), {"k": claim_id, "o": person.org_id, "a": approved, "n": note, "u": person.user_id})


def claims(engine, person):
    person.need("recon.read")
    with work(engine, person.org_id, person.user_id) as c:
        return [dict(r) for r in c.execute(text("""select k.id, k.run_id, k.outcome, k.reason, k.evidence, k.created_by, u.name as proposed_by, k.created_at, case when d.approved then 'approved' when not d.approved then 'refused' else 'waiting' end as status, d.note, v.name as decided_by, a.currency, count(*) as checks, sum(a.variance) as fee, sum(a.vat_actual - a.vat_expected) as vat
            from fee_claim k join fee_claim_line l on l.claim_id = k.id join fee_assessment a on a.id = l.assessment_id join app_user u on u.id = k.created_by left join fee_claim_decision d on d.claim_id = k.id left join app_user v on v.id = d.decided_by
            group by k.id, u.name, d.claim_id, v.name, a.currency order by k.created_at desc, k.id limit :n"""), {"n": PAGE}).mappings()]
