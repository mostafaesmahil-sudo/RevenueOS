import { useContext, useState } from "react";
import { type Row, count, fromMills, localTime, mills, post, query, useLoad } from "./api";
import { Compare } from "./compare";
import { t } from "./i18n";
import { Act, Amount, type Col, Company, Empty, Facts, Form, From, Note, Page, Pages, Record, Said, Table, Tabs, Tag, Wait, Window, go, tone, useCompany, useMay } from "./ui";

const SIDES: [string, string, string][] = [["pos", "Sales system", "What the shops sold"], ["provider", "Card provider", "What the card machines recorded"], ["settlement", "Expected deposits", "After fees and VAT, grouped the way the provider pays"], ["bank", "Bank statement", "What arrived"]];
const ORDER = ["matched", "paid in another currency", "suggested", "timing difference", "unresolved variance", "potential leakage", "confirmed loss", "no file for these days", "not card money"];
const STEP: Record<number, string> = { 1: "Sale to card record", 3: "Deposit to bank" };
const target = (run: string, side: string, state: string) => side === "settlement" ? `runs/${run}/deposits${query({ state })}` : state === "matched" || state === "suggested" ? `runs/${run}/matches${query({ step: side === "bank" ? 3 : 1, final: state === "matched" })}` : state === "paid in another currency" ? `runs/${run}/exchange` : `runs/${run}/differences${query({ kind: state, step: side === "bank" ? 3 : 1 })}`;

// The money trail: the four sides of the same money, one under the other, on one scale.
export function Trail({ run, totals }: { run: string; totals: Row }) {
  return <>{Object.entries(totals).map(([cur, sides]: [string, any]) => {
    const size = (v: any) => Number(String(v ?? "0").replace("-", "")), all = (s: string) => ORDER.filter((k) => sides[s]?.[k]).map((k) => [k, sides[s][k]] as [string, Row]);
    const most = Math.max(...SIDES.map(([s]) => all(s).reduce((n, [, v]) => n + size(v.amount), 0)), 1); // only for the length of the bars
    return <section className="trail" key={cur} aria-label={`${t("Money trail")} ${cur}`}>{SIDES.filter(([s]) => sides[s]).map(([s, name, what]) => <div className="leg" key={s}>
      <div className="who"><h3>{t(name)}</h3><p>{t(what)}</p><Amount v={sides[s].total?.amount ?? "0"} c={cur} /></div>
      <div className="flow"><div className="bar">{all(s).map(([k, v]) => <a key={k} className={tone(k)} href={`#/${target(run, s, k)}`} style={{ flexGrow: size(v.amount) / most }} aria-hidden="true" tabIndex={-1} title={t(k)} />)}<i style={{ flexGrow: Math.max(0, 1 - all(s).reduce((n, [, v]) => n + size(v.amount), 0) / most) }} /></div>
        <ul>{all(s).map(([k, v]) => <li key={k}><a href={`#/${target(run, s, k)}`}><span className={`dot ${tone(k)}`} />{t(k)}</a> <Amount v={v.amount} c={cur} /> <small className="num">({count(v.count)})</small></li>)}</ul></div></div>)}</section>; })}</>;
}

// how far each file reaches: files that stop on different days are normal, and what only one of them holds is shown apart
const FILES: [string, string][] = [["pos", "Sales system"], ["provider", "Card provider"], ["bank", "Bank statement"]];
function Reach({ of }: { of: Record<string, [string, string]> }) {
  return <Facts of={FILES.filter(([k]) => of[k]).map(([k, n]) => [t(n), <span key={k} dir="ltr">{of[k][0]} – {of[k][1]}</span>])} />;
}
function Start({ company, last, companies }: { company?: string; last?: Row; companies: Row[] }) {
  const covers = useLoad<Row[]>("covers"), [id, set] = useState(company ?? (companies.length === 1 ? companies[0].id : "")), of: Record<string, [string, string]> = {};
  for (const x of covers.data ?? []) if (x.entity_id === id) of[x.side] = [x.first, x.last];
  const both = [of.pos, of.provider].filter(Boolean), from = both.map((x) => x[0]).sort().pop(), to = both.map((x) => x[1]).sort()[0], fits = both.length === 2 && from! <= to!;
  if (!covers.data) return <Wait error={covers.error} />;
  return <>{companies.length > 1 && <label><span>{t("Company")}</span><select value={id} onChange={(e) => set(e.target.value)}><option value="">{t("Choose")}</option>{companies.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>}
    {id && <>{Object.keys(of).length > 0 && <><p className="soft">{t("How far each file reaches. They need not stop on the same day: what only one file holds is shown apart, not as a difference.")}</p><Reach of={of} /></>}
    <Form key={id} act={t("Start")} fields={[{ name: "date_from", label: t("From"), type: "date", need: true, value: fits ? from : last?.date_from }, { name: "date_to", label: t("To"), type: "date", need: true, value: fits ? to : last?.date_to, hint: fits ? t("These are the days that the sales and the card file both hold.") : undefined }, { name: "as_of", label: t("Looked at as of"), type: "date", hint: t("Decides what is overdue. Empty means the last day of the bank statement.") }]}
      submit={async (v) => { const r = await post("runs", { ...v, entity_id: id }); go(`runs/${r.id}`); }} /></>}</>;
}

// Each day is counted from one run only. The words say what this run still counts for.
const days = (p: string[][]) => p.map(([a, z], i) => <span key={a}>{i > 0 && ", "}<span dir="ltr">{a === z ? a : `${a} – ${z}`}</span></span>);
const whole = (r: Row) => r.counts?.length === 1 && r.counts[0][0] === r.date_from && r.counts[0][1] === r.date_to;
const Counts = ({ r }: { r: Row }) => r.status !== "finished" || r.cleared_at ? null : whole(r) ? <span className="tag ok">{t("counts")}</span> : r.counts.length ? <><span className="tag hint">{t("counts for some days")}</span> <small>{days(r.counts)}</small></> : <span className="tag off">{t("replaced")}</span>;
function Choose({ r, close, done }: { r: Row; close: () => void; done: () => void }) {
  return <Window title={t("Use this run")} close={close}><p>{t("This run will count for its days instead of the newer one. Nothing is deleted, your name and the reason stay in the history, and a later run replaces it again.")}</p><Form act={t("Use this run")} fields={[{ name: "reason", label: t("Why?"), type: "long", need: true }]} submit={async (v) => { await post(`runs/${r.id}/choose`, v); done(); close(); }} /></Window>;
}
const ANSWER: Record<string, [string, string]> = { same: ["ok", "The same. Calculated again from the files, rules and decisions it used, and every line equals what was stored."], different: ["bad", "Different. Something stored is not what the run calculates."], older: ["hint", "This run was made by an older engine, so it cannot be compared line by line. Its figures were not checked."] };
function CheckAgain({ r, reload }: { r: Row; reload: () => void }) {
  const [a, set] = useState<Row>(), last = a ?? r.checked;
  return <><h2>{t("Check this run again")}</h2><p className="soft">{t("Calculates the run again from what it used and compares every line. The run itself is not touched.")}</p><Act run={async () => { set(await post(`runs/${r.id}/check`, {})); reload(); }}>{t("Check again now")}</Act>
    {last && <Note kind={last.answer === "different" ? "bad" : undefined}>{t(ANSWER[last.answer][1])}{!a && <> <bdi>{last.by}</bdi>, <span dir="ltr">{localTime(last.at)}</span></>}{a?.details === false && a.answer === "same" && <> {t("The details of this run were removed, so only its fingerprint was compared.")}</>}</Note>}
    {a?.places?.length > 0 && <Table label={t("What is different")} rows={a!.places.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("What"), c: (x) => t(x.what) }, { h: t("Place"), c: (x) => <Said>{x.where}</Said> }, { h: t("Stored"), wide: true, c: (x) => <span dir="ltr">{x.stored}</span> }, { h: t("Calculated"), wide: true, c: (x) => <span dir="ltr">{x.calculated}</span> }]} />}</>;
}

export function Runs({ q }: { q: Record<string, string> }) {
  const { data: all, error } = useLoad<Row[]>("runs"), c = useCompany(q), data = all?.filter((r) => !c.id || r.entity_id === c.id);
  const [ask, set] = useState(false), may = useMay("recon.run"), companies = useLoad<Row[]>("entities");
  return <Page title={t("Reconciliation")} lead={t("Each run compares the files as they are now. An old run never changes.")} side={may && <button className="go" onClick={() => set(true)}>{t("New run")}</button>}>
    <div className="line"><Company c={c} set={(x) => go(`runs${query({ company: x })}`)} /></div>{!data ? <Wait error={error} /> : !data.length ? <Empty>{t("No runs yet. Add the files first, then start a run.")}</Empty> : <Table label={t("Reconciliation")} rows={data} cols={[{ h: t("Period"), c: (r) => <a href={`#/runs/${r.id}`} dir="ltr">{r.date_from} – {r.date_to}</a> }, { h: t("Company"), c: (r) => r.company }, { h: t("Looked at as of"), c: (r) => r.as_of }, { h: t("State"), c: (r) => <Tag s={r.status} /> }, { h: t("Counted"), c: (r) => <Counts r={r} /> }, { h: t("Made"), c: (r) => <><span dir="ltr">{localTime(r.created_at)}</span>, <bdi>{r.by}</bdi></> }]} />}
    {ask && companies.data && <Window title={t("New run")} close={() => set(false)}><Start company={c.id} last={data?.[0]} companies={companies.data} /></Window>}
  </Page>;
}

export function OneRun({ id, tab, q }: { id: string; tab?: string; q: Record<string, string> }) {
  const { data: r, error, reload } = useLoad<Row>(`runs/${id}`), may = useMay("recon.run"), [ask, set] = useState(false);
  if (!r) return <Page title={t("Reconciliation")}><Wait error={error} /></Page>;
  const at = `runs/${id}${tab ? `/${tab}` : ""}`, fx = Object.values(r.totals ?? {}).some((c: any) => c.settlement?.["paid in another currency"] || c.bank?.["paid in another currency"]) || r.decided?.rates?.length > 0;
  return <Page title={<span dir="ltr">{r.date_from} – {r.date_to}</span>} lead={<>{r.company}. {t("Looked at as of")} <span dir="ltr">{r.as_of}</span>. {t("Made by")} <bdi>{r.by}</bdi>, <span dir="ltr">{localTime(r.created_at)}</span></>} side={<><a href="#/runs">{t("All runs")}</a><a href={`/api/runs/${id}/report.xlsx`} download>{t("Excel report")}</a><a className="go" href={`/api/runs/${id}/formulas.xlsx`} download>{t("Excel with formulas")}</a></>}>
    <Tabs at={at} items={[[`runs/${id}`, t("Money trail")], [`runs/${id}/differences`, t("Differences")], [`runs/${id}/matches`, t("Matches")], [`runs/${id}/deposits`, t("Deposits")], [`runs/${id}/fees`, t("Fees")], ...(fx ? [[`runs/${id}/exchange`, t("Other currency")] as [string, string]] : []), [`runs/${id}/compare`, t("Compare with my sheet")], [`runs/${id}/details`, t("How it was made")]]} />
    {r.cleared_at && <Note>{t("The details of this run were removed to save space, because a newer run replaced it. Its totals stay.")}</Note>}
    {r.status === "finished" && !r.cleared_at && !whole(r) && <Note>{r.counts.length ? <>{t("A later run covers some of these days. This run still counts for")} {days(r.counts)}.</> : t("A later run replaced this one, so its figures are not in the totals. It stays here to read.")} {may && <button onClick={() => set(true)}>{t("Use this run")}</button>}</Note>}
    {r.chosen?.length > 0 && <p className="soft">{t("Chosen by")} <bdi>{r.chosen.at(-1).by}</bdi>, <span dir="ltr">{localTime(r.chosen.at(-1).at)}</span>: <Said>{r.chosen.at(-1).reason}</Said></p>}
    {ask && <Choose r={r} close={() => set(false)} done={reload} />}
    {!tab && <>{r.decided?.files && <Reach of={r.decided.files} />}<Trail run={id} totals={r.totals} />{r.rules.some((x: Row) => x.status !== "approved") && <Note>{t("For some providers, the way of paying is not approved yet, so their deposits are only suggested.")} <a href="#/setup/rules">{t("Payment rules")}</a></Note>}
      {r.cases.length > 0 && <p><a href="#/cases">{t("Open the cases")}</a>: {count(r.cases.reduce((n: number, x: Row) => n + x.cases, 0))}</p>}</>}
    {tab === "differences" && <Differences run={id} q={q} />}
    {tab === "matches" && <Matches run={id} q={q} />}
    {tab === "deposits" && <Deposits run={id} q={q} />}
    {tab === "fees" && <Fees run={id} q={q} />}
    {tab === "exchange" && <Exchange run={id} />}
    {tab === "compare" && <Compare run={id} />}
    {tab === "details" && <><Details r={r} /><CheckAgain r={r} reload={reload} /></>}
  </Page>;
}

function Filter({ base, q, name, options, none }: { none?: string; base: string; q: Record<string, string>; name: string; options: [string, string][] }) {
  return <label className="small"><span>{t({ kind: "State", state: "State", step: "Step", final: "State", by: "Group by", side: "Side", provider: "Provider" }[name] ?? name)}</span><select value={q[name] ?? ""} onChange={(e) => go(base + query({ ...q, [name]: e.target.value }))}>{name !== "by" && <option value="">{none ?? t("All")}</option>}{options.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>;
}
function Find({ base, q }: { base: string; q: Record<string, string> }) {
  return <form className="find" role="search" onSubmit={(e) => { e.preventDefault(); go(base + query({ ...q, find: new FormData(e.currentTarget).get("find") })); }}><label className="small"><span>{t("Find")}</span><input key={q.find} type="search" name="find" defaultValue={q.find} placeholder={t("Reference, text or exact amount")} dir="auto" /></label><button>{t("Find")}</button></form>;
}
const STEPS: [string, string][] = [["1", "Sale to card record"], ["3", "Deposit to bank"]];

// ---------------------------------------------------------------- deciding by hand
export function Decide({ run, items, step, kind, caseId, close, reload }: { run: string; items: Row[]; step: number; kind: string; caseId?: number | string; close: () => void; reload?: () => void }) {
  const [done, set] = useState<Row>(), left = items.filter((x) => x.side === "pos" || x.side === "settlement"), right = items.filter((x) => !left.includes(x));
  const sum = (xs: Row[]) => fromMills(xs.reduce((n, x) => n + mills(x.amount), 0n)), c = items[0]?.currency;
  if (done) return <Window title={t("Sent for approval")} close={() => { reload?.(); close(); }}><p>{t("A second person must approve it. It is used from the next run.")}</p><p><a href="#/approvals" onClick={close}>{t("Approvals")}</a></p></Window>;
  return <Window title={t(kind === "write_off" ? "Accept as a loss" : "Match by hand")} close={close}>
    {kind === "write_off" ? <Facts of={[[t("Items"), count(items.length)], [t("Amount"), <Amount v={sum(items)} c={c} />]]} /> : items.every((x) => x.amount !== undefined) && <Facts of={[[t(step === 1 ? "Sales system" : "Expected deposits"), <Amount v={sum(left)} c={c} />], [t(step === 1 ? "Card provider" : "Bank statement"), <Amount v={sum(right)} c={c} />], [t("Difference"), <Amount signed v={fromMills(mills(sum(right)) - mills(sum(left)))} c={c} />]]} />}
    <Form act={t("Send for approval")} fields={[{ name: "reason", label: t("Why?"), type: "long", need: true, hint: t("The second person reads this, and it stays in the history.") }]}
      submit={async (v) => set(await post("decisions", { run_id: run, kind, step, transactions: items.map((x) => x.txn_id).filter(Boolean), settlements: items.map((x) => x.settlement_id).filter(Boolean), reason: v.reason, ...(caseId ? { case_id: Number(caseId) } : {}) }))} /></Window>;
}

function Differences({ run, q }: { run: string; q: Record<string, string> }) {
  const base = `runs/${run}/differences`, may = useMay("decision.propose"), [ask, set] = useState(""), [picked, pick] = useState<Map<number, Row>>(new Map());
  const some = [...picked.values()], one = new Set(some.map((x) => x.step)).size === 1, both = some.some((x) => ["pos", "settlement"].includes(x.side)) && some.some((x) => ["provider", "bank"].includes(x.side)), lost = some.every((x) => ["unresolved variance", "potential leakage"].includes(x.class)), cur = new Set(some.map((x) => x.currency)).size === 1;
  const people = useLoad<Row[]>(q.branch ? "branches" : null), sellers = useLoad<Row[]>(q.provider ? "providers" : null), only = [q.day, q.branch && (people.data?.find((x) => x.id === q.branch)?.name ?? t("Not known")), q.provider && (sellers.data?.find((x) => x.id === q.provider)?.name ?? t("Not known"))].filter(Boolean);
  return <>{only.length > 0 && <p className="only">{t("Only")}: <b><Said>{only.join(", ")}</Said></b> <a href={`#/${base}${query({ kind: q.kind, step: q.step, side: q.side })}`}>{t("Show everything")}</a></p>}<div className="line"><Filter base={base} q={q} name="side" options={SIDES.map(([v, n]) => [v, t(n)])} /><Filter base={base} q={q} name="kind" none={t("All that need work")} options={["potential leakage", "unresolved variance", "timing difference", "confirmed loss", "not card money", "all"].map((x) => [x, x === "all" ? t("All") : t(x)])} /><Filter base={base} q={q} name="step" options={STEPS.map(([v, n]) => [v, t(n)])} /><Find base={base} q={q} /><a className="button" href={`/api/runs/${run}/open.xlsx${query({ ...q, kind: q.kind === "all" ? "" : q.kind || (q.find ? "" : "problems") })}`} download>{t("This list in Excel")}</a></div>
    {may && <div className="picked" aria-live="polite">{some.length ? <><b>{t("Chosen")}: <span className="num">{some.length}</span></b><button disabled={!one || !both || !cur} onClick={() => set("manual_match")}>{t("Match by hand")}</button><button disabled={!one || !lost || !cur} onClick={() => set("write_off")}>{t("Accept as a loss")}</button><button className="plain" onClick={() => pick(new Map())}>{t("Clear")}</button>{!(one && cur) && <span>{t("Choose items of one step and one currency.")}</span>}</> : <span>{t("Choose items to match them by hand, or to accept them as a loss.")}</span>}</div>}
    <Pages label={t("Differences")} path={`runs/${run}/open`} q={{ kind: q.kind === "all" ? "" : q.kind || (q.find ? "" : "problems"), step: q.step, find: q.find, side: q.side, day: q.day, branch: q.branch, channel: q.channel, provider: q.provider }} empty={t("Nothing here.")} pick={may ? (r) => { const n = new Map(picked); n.has(r.id) ? n.delete(r.id) : n.set(r.id, r); pick(n); } : undefined} picked={new Set(picked.keys())}
      cols={[{ h: t("Date"), c: (r) => <span dir="ltr">{r.date}</span> }, { h: t("Side"), c: (r) => t(SIDES.find((s) => s[0] === r.side)![1]) }, { h: t("Explanation"), wide: true, c: (r) => <Said>{r.sentence || [r.name, r.description].filter(Boolean).join(", ")}</Said> }, { h: t("Amount"), num: true, c: (r) => <Amount v={r.amount} c={r.currency} /> }, { h: t("State"), c: (r) => <Tag s={r.class} /> }, { h: t("Original row"), c: (r) => (r.txn_id ? <From r={r} /> : <a href={`#/runs/${run}/deposits/${r.settlement_id}`}>{t("Deposit")} {r.name}</a>) }]} />
    {ask && <Decide run={run} items={some} step={some[0].step} kind={ask} close={() => { set(""); pick(new Map()); }} />}</>;
}

function Matches({ run, q }: { run: string; q: Record<string, string> }) {
  const base = `runs/${run}/matches`, [open, set] = useState<Row>();
  return <><div className="line"><Filter base={base} q={q} name="final" options={[["true", t("matched")], ["false", t("suggested")]]} /><Filter base={base} q={q} name="step" options={STEPS.map(([v, n]) => [v, t(n)])} /><Find base={base} q={q} /></div>
    <Pages label={t("Matches")} path={`runs/${run}/matches`} q={{ final: q.final, step: q.step, find: q.find }} empty={t("Nothing here.")} cols={[{ h: t("State"), c: (r) => <Tag s={r.final ? "matched" : "suggested"} /> }, { h: t("Why"), wide: true, c: (r) => <Said>{r.why}</Said> }, { h: t("Difference"), num: true, c: (r) => <Amount signed v={r.difference} c={r.currency} /> }, { h: t("Days apart"), num: true, c: (r) => r.days }, { h: t("Records"), c: (r) => <button className="link" onClick={() => set(r)}>{t("Open")} ({r.lines.length})</button> }]} />
    {open && <MatchWindow m={open} run={run} close={() => set(undefined)} />}</>;
}
function MatchWindow({ m, run, close }: { m: Row; run: string; close: () => void }) {
  return <Window title={t("Match")} close={close} wide><p><Tag s={m.final ? "matched" : "suggested"} /> {t(STEP[m.step])}. {t("Rule")} {m.rule}</p><p><Said>{m.why}</Said></p>
    <Table label={t("Records")} rows={m.lines.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Side"), c: (x) => t(SIDES.find((s) => s[0] === x.record)![1]) }, { h: t("Date"), c: (x) => <span dir="ltr">{x.date}</span> }, { h: t("Reference"), wide: true, c: (x) => <Said>{x.name} {x.description}</Said> }, { h: t("Amount"), num: true, c: (x) => <Amount v={x.amount} c={m.currency} /> }, { h: t("Original row"), c: (x) => (x.txn_id ? <From r={x} /> : <a href={`#/runs/${run}/deposits/${x.settlement_id}`} onClick={close}>{t("Its sales")}</a>) }]} /></Window>;
}

const DEPOSIT: Col[] = [{ h: t("Due"), c: (r) => <span dir="ltr">{r.due}</span> }, { h: t("Provider"), c: (r) => r.provider }, { h: t("Sales"), num: true, c: (r) => count(r.sales) }, { h: t("Gross"), num: true, c: (r) => <Amount v={r.gross} c={r.currency} /> }, { h: t("Fee"), num: true, c: (r) => <Amount v={r.fee} c={r.currency} /> }, { h: t("VAT on fee"), num: true, c: (r) => <Amount v={r.vat} c={r.currency} /> }, { h: t("Net"), num: true, c: (r) => <Amount v={r.net} c={r.currency} /> }, { h: t("Received on"), c: (r) => <span dir="ltr">{r.received_on}</span> }, { h: t("State"), c: (r) => <Tag s={r.state} /> }];
function Deposits({ run, q }: { run: string; q: Record<string, string> }) {
  const base = `runs/${run}/deposits`, id = location.hash.split("?")[0].split("/")[4], sellers = useLoad<Row[]>("providers");
  if (id) return <><p><a href={`#/${base}`}>{t("All deposits")}</a></p><Pages label={t("Sales in this deposit")} path={`runs/${run}/settlements/${id}`} empty={t("Nothing here.")} cols={[{ h: t("Date"), c: (r) => <span dir="ltr">{r.date}</span> }, { h: t("Reference"), c: (r) => r.reference }, { h: t("Kind"), c: (r) => t(r.kind) }, { h: t("Card"), c: (r) => r.scheme }, { h: t("Amount"), num: true, c: (r) => <Amount v={r.amount} c={r.currency} /> }, { h: t("Fee"), num: true, c: (r) => <Amount v={r.fee} c={r.currency} /> }, { h: t("VAT on fee"), num: true, c: (r) => <Amount v={r.vat} c={r.currency} /> }, { h: t("Original row"), c: (r) => <From r={r} /> }]} /></>;
  return <><div className="line"><Filter base={base} q={q} name="provider" options={(sellers.data ?? []).map((x) => [x.id, x.name])} /><Filter base={base} q={q} name="state" options={[...ORDER.filter((x) => x !== "not card money"), "outside the period"].map((x) => [x, t(x)])} /></div>
    <Pages label={t("Deposits")} path={`runs/${run}/settlements`} q={{ state: q.state, provider: q.provider }} empty={t("Nothing here.")} cols={[{ h: t("Deposit"), c: (r) => <a href={`#/${base}/${r.id}`}>{r.label}</a> }, ...DEPOSIT]} /></>;
}

const ANSWERS = ["proposed overcharge", "undercharge", "VAT difference", "cannot assess", "within tolerance", "as agreed"];
export function Fees({ run, q }: { run: string; q: Record<string, string> }) {
  const base = `runs/${run}/fees`, by = q.by ?? "scheme", kind = q.kind ?? "", { data: s, error, reload } = useLoad<Row>(`runs/${run}/fees${query({ by })}`), may = useMay("decision.propose"), [ask, set] = useState(false), [n, again] = useState(0);
  if (!s) return <Wait error={error} />;
  const over = s.classes.filter((x: Row) => x.status === "proposed overcharge");
  return <><h2>{t("Agreed and charged")}</h2><Table label={t("Agreed and charged")} rows={s.classes.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Answer"), c: (r) => <Tag s={r.status} /> }, { h: t("Sales"), num: true, c: (r) => count(r.records) }, { h: t("Fee agreed"), num: true, c: (r) => <Amount v={r.expected} c={r.currency} /> }, { h: t("Fee charged"), num: true, c: (r) => <Amount v={r.actual} c={r.currency} /> }, { h: t("Difference"), num: true, c: (r) => <Amount signed v={r.variance} c={r.currency} /> }, { h: t("VAT agreed"), num: true, c: (r) => <Amount v={r.vat_expected} c={r.currency} /> }, { h: t("VAT charged"), num: true, c: (r) => <Amount v={r.vat_actual} c={r.currency} /> }]} />
    {may && over.length > 0 && <Note>{t("The program only proposes an overcharge. To confirm it, send it with evidence to a second person.")} <button onClick={() => set(true)}>{t("Claim the overcharge")}</button></Note>}
    <h2>{t("Each fee")}</h2><div className="line"><Filter base={base} q={q} name="kind" options={ANSWERS.map((x) => [x, t(x)])} /></div>
    <Pages key={n} label={t("Each fee")} path={`runs/${run}/fees/checks`} q={{ kind }} empty={t("Nothing here.")} cols={[{ h: t("Reference"), c: (r) => r.name }, { h: t("Date"), c: (r) => <span dir="ltr">{r.date}</span> }, { h: t("Amount"), num: true, c: (r) => <Amount v={r.basis} c={r.currency} /> }, { h: t("Fee agreed"), num: true, c: (r) => <Amount v={r.expected} c={r.currency} /> }, { h: t("Fee charged"), num: true, c: (r) => <Amount v={r.actual} c={r.currency} /> }, { h: t("Answer"), c: (r) => <Tag s={r.status} /> }, { h: t("Why"), wide: true, c: (r) => <Said>{r.note}{r.rule && <small> ({r.rule}, {t("version")} {r.contract_version})</small>}</Said> }]} />
    <h2>{t("Rate really paid")}</h2><div className="line"><Filter base={base} q={{ ...q, by }} name="by" options={[["scheme", t("Card")], ["category", t("Card category")], ["branch", t("Branch")], ["day", t("Day")], ["month", t("Month")]]} /></div>
    <Table label={t("Rate really paid")} rows={s.charged.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Provider"), c: (r) => r.provider }, { h: t("Group"), c: (r) => t(r.group) }, { h: t("Sales"), num: true, c: (r) => count(r.records) }, { h: t("Gross"), num: true, c: (r) => <Amount v={r.gross} c={r.currency} /> }, { h: t("Fee"), num: true, c: (r) => <Amount v={r.fee} c={r.currency} /> }, { h: t("VAT on fee"), num: true, c: (r) => <Amount v={r.vat} c={r.currency} /> }, { h: t("Rate"), num: true, c: (r) => r.effective_rate && <span dir="ltr">{r.effective_rate}%</span> }]} />
    {ask && <Window title={t("Claim the overcharge")} close={() => set(false)}><p>{t("All proposed overcharges of this run that are not in a claim yet.")}</p><Form act={t("Send for approval")} fields={[{ name: "reason", label: t("Why?"), type: "long", need: true }, { name: "evidence", label: t("Evidence"), type: "long", need: true, hint: t("For example: the contract page and the provider's report.") }]} submit={async (v) => { await post("fee-claims", { run_id: run, outcome: "overcharge", ...v }); set(false); reload(); again(n + 1); }} /></Window>}</>;
}

function Exchange({ run }: { run: string }) {
  const { data, error } = useLoad<Row[]>(`runs/${run}/exchange`), open = useContext(Record);
  if (!data) return <Wait error={error} />;
  return data.length ? <Table label={t("Other currency")} rows={data.map((x) => ({ ...x, id: x.settlement_id }))} cols={[{ h: t("Deposit"), c: (r) => <a href={`#/runs/${run}/deposits/${r.settlement_id}`}>{r.label}</a> }, { h: t("Amount"), num: true, c: (r) => <Amount v={r.amount} c={r.currency} /> }, { h: t("Agreed rate"), num: true, c: (r) => <span dir="ltr">{String(r.rate).replace(/\.?0+$/, "")}</span> }, { h: t("Expected"), num: true, c: (r) => <Amount v={r.expected} c={r.target} /> }, { h: t("Received"), num: true, c: (r) => <Amount v={r.received} c={r.target} /> }, { h: t("Exchange difference"), num: true, c: (r) => <Amount signed v={r.difference} c={r.target} /> }, { h: t("State"), c: (r) => <Tag s={r.final ? "paid in another currency" : "suggested"} /> }, { h: t("Original row"), c: (r) => <button className="link" onClick={() => open(r.txn_id)}>{t("Open")}</button> }]} /> : <Empty>{t("No deposit was paid in another currency.")}</Empty>;
}

function Details({ r }: { r: Row }) {
  const providers = useLoad<Row[]>("providers");
  const names = Object.fromEntries((providers.data ?? []).map((p) => [p.id, p.name]));
  return <><h2>{t("Files used")}</h2><Table label={t("Files used")} rows={r.inputs.map((x: Row) => ({ ...x, id: x.import }))} cols={[{ h: t("File"), c: (x) => <a href={`#/files/${x.import}`}><Said>{x.file}</Said></a> }, { h: t("Fingerprint"), c: (x) => <code>{x.sha256.slice(0, 16)}</code> }]} />
    <h2>{t("Payment rules used")}</h2><Table label={t("Payment rules used")} rows={r.rules.map((x: Row) => ({ ...x, id: x.provider }))} cols={[{ h: t("Provider"), c: (x) => names[x.provider] ?? "" }, { h: t("State"), c: (x) => t(x.status) }, { h: t("Rule"), wide: true, c: (x) => <RuleText p={x.params} /> }]} />
    <Facts of={[[t("Decisions used"), count(r.decided?.decisions?.length ?? 0)], [t("Fee contracts"), count(r.contracts.length)], [t("Engine version"), r.engine], [t("Fingerprint of the input"), <code>{r.input_print?.slice(0, 24)}</code>], [t("Fingerprint of the result"), <code>{r.result_print?.slice(0, 24)}</code>]]} /><p className="soft">{t("The same files, rules and decisions always give the same fingerprints.")}</p></>;
}
const BY: Record<string, string> = { "": "All its deposits", merchant: "Merchant number", terminal: "Terminal", channel: "Channel" };
function Routes({ of }: { of: Row[] }) {
  const { data } = useLoad<Row[]>("accounts"), name = (i: string) => { const a = data?.find((x) => x.id === i); return a ? `${a.bank_name} ${a.number}` : ""; };
  return <span className="routes">{of.map((r, i) => <span key={i}>{t(BY[r.by ?? ""])} <Said>{r.value}</Said>{r.from && <> {t("from")} <span dir="ltr">{r.from}</span></>}: {t("paid to")} <b><Said>{name(r.account)}</Said></b>, {t(r.basis === "gross" ? "Paid before fees" : "Paid after fees")}, {r.keys?.length ? <>{t("Grouped by")} {r.keys.map((k: string) => t(k)).join(" + ")}</> : t("one deposit for each day")}</span>)}</span>;
}
const DAYS: Record<string, string> = { day: "on the same day", weekend_sun: "Friday and Saturday are paid on Sunday", weekend_mon: "Saturday and Sunday are paid on Monday", month: "at the end of the month" };
export function RuleText({ p }: { p: Row }) {
  const by = p.keys?.length ? p.keys.map((k: string) => t(k)).join(" + ") : t("one deposit for each day");
  return <>{t("Grouped by")}: {by}. {t(p.basis === "gross" ? "Paid before fees" : "Paid after fees")}. {p.days !== null && p.days !== undefined ? <>{t("Working days after the sale")}: {p.days}{p.cutoff && <>, {t("cut-off")} {p.cutoff}</>}</> : t(DAYS[p.schedule] ?? "once a week")}.{p.cards && Object.keys(p.cards).length > 0 && <> {t("Own rule for")}: {Object.keys(p.cards).join(", ")}.</>}{p.words?.length > 0 && <> {t("Its deposits say on the statement")}: <Said>{p.words.join(", ")}</Said>.</>}{p.routes?.length > 0 && <Routes of={p.routes} />}</>;
}
