import { useState } from "react";
import { type Row, count, localTime, post, query, upload, useLoad } from "./api";
import { lang, t } from "./i18n";
import { Decide } from "./runs";
import { Act, Amount, Company, Empty, Facts, Form, From, Note, Page, Said, Table, Tag, Wait, Window, go, useCompany, useMay, useMe } from "./ui";

const OPEN = ["new", "investigating", "waiting", "resolved", "reviewed", "closed"];
export const STEP_NAME: Record<string, string> = { found: "Found by a run", note: "Note", file: "Evidence added", assign: "Owner changed", priority: "Priority changed", decision: "Decision", investigate: "Started looking", wait: "Waiting for an answer", resolve: "Resolved", gone: "Not found any more", review: "Reviewed", send_back: "Sent back", close: "Closed", reopen: "Opened again" };

export function Cases({ q }: { q: Record<string, string> }) {
  const c = useCompany(q), status = q.status ?? "open", { data, error } = useLoad<Row[]>(`cases${query({ status: status === "all" ? "" : status, owner: q.owner, entity: c.id })}`), me = useMe();
  const set = (o: Row) => go(`cases${query({ ...q, ...o })}`);
  return <Page title={t("Cases")} lead={t("Every difference that needs a person. A case stays the same from run to run.")}>
    <div className="line"><Company c={c} set={(x) => set({ company: x })} /><label className="small"><span>{t("State")}</span><select value={status} onChange={(e) => set({ status: e.target.value })}><option value="open">{t("All that are open")}</option>{OPEN.map((x) => <option key={x} value={x}>{t(x)}</option>)}<option value="all">{t("All")}</option></select></label>
      <label className="tick"><input type="checkbox" checked={q.owner === me.id} onChange={(e) => set({ owner: e.target.checked ? me.id : "" })} />{t("Mine only")}</label></div>
    {!data ? <Wait error={error} /> : !data.length ? <Empty>{t("No cases here. A run opens them by itself.")}</Empty> : <Table label={t("Cases")} rows={data} cols={[{ h: t("Case"), num: true, c: (r) => <a href={`#/cases/${r.id}`}>{r.id}</a> }, { h: t("Problem"), wide: true, c: (r) => <a href={`#/cases/${r.id}`}>{t(r.title)}</a> }, { h: t("Amount"), num: true, c: (r) => r.currency && <Amount v={r.amount} c={r.currency} /> }, { h: t("Items"), num: true, c: (r) => count(r.items) }, { h: t("Class"), c: (r) => r.class && <Tag s={r.class} /> }, { h: t("From"), c: (r) => <span dir="ltr">{r.day_from}</span> }, { h: t("Owner"), c: (r) => r.owner ?? <span className="soft">{t("Nobody")}</span> }, { h: t("State"), c: (r) => <Tag s={r.status} /> }]} />}
    {data?.length === 200 && <p className="soft">{t("Only the newest 200 are shown. Use the filter.")}</p>}
  </Page>;
}

const NEXT: Record<string, [string, string, string][]> = { // status -> action, label, who
  new: [["investigate", "Start looking", "exception.work"], ["wait", "Wait for an answer", "exception.work"], ["resolve", "Resolve", "exception.work"]], investigating: [["wait", "Wait for an answer", "exception.work"], ["resolve", "Resolve", "exception.work"]], waiting: [["investigate", "Continue looking", "exception.work"], ["resolve", "Resolve", "exception.work"]],
  resolved: [["review", "Approve the solution", "decision.approve"], ["send_back", "Send back", "decision.approve"], ["reopen", "Open again", "exception.work"]], reviewed: [["close", "Close the case", "exception.work"], ["send_back", "Send back", "decision.approve"]], closed: [["reopen", "Open again", "exception.work"]],
};
const NEEDS = ["resolve", "send_back", "reopen", "note"];

export function OneCase({ id }: { id: string }) {
  const { data: k, error, reload } = useLoad<Row>(`cases/${id}`), me = useMe(), people = useLoad<Row[]>("people"), decide = useMay("decision.propose"), work = useMay("exception.work");
  const [ask, set] = useState<string>(""), [chosen, choose] = useState<Row[] | null>(null), [kind, setKind] = useState("write_off");
  if (!k) return <Page title={t("Case")}><Wait error={error} /></Page>;
  const s = k.suggestion, waiting = k.decisions.some((d: Row) => d.status === "waiting"), whole = k.lines.length > 0 && k.lines.every((x: Row) => x.step && (x.txn_id || x.settlement_id)) && k.lines.length === k.items;
  const act = async (kind: string, more: Row = {}) => { await post(`cases/${id}/steps`, { kind, ...more }); reload(); };
  return <Page title={`${t("Case")} ${k.id}: ${t(k.title)}`} lead={<><Tag s={k.status} /> {k.class && <Tag s={k.class} />} {k.company}</>} side={<a href="#/cases">{t("All cases")}</a>}>
    <Facts of={[[t("Amount"), k.currency && <Amount v={k.amount} c={k.currency} />], [t("Items"), count(k.items)], [t("Days"), <span dir="ltr">{k.day_from === k.day_to ? k.day_from : `${k.day_from} – ${k.day_to}`}</span>], [t("Owner"), k.owner ?? t("Nobody")], [t("Priority"), t(k.priority)], [t("Resolved by"), k.resolved_by && <>{k.resolved_by}{k.resolved_how === "gone" && <small> ({t("a new run did not find it")})</small>}</>]]} />
    {k.kind === "rule" && <Note>{t("Approve the payment rule of this provider, then run again.")} <a href="#/setup/rules">{t("Payment rules")}</a></Note>}
    {k.kind === "fee_unknown" && <Note>{t("Add and approve the fee contract, then run again.")} <a href="#/setup/contracts">{t("Fee contracts")}</a></Note>}
    <div className="acts start">
      {(NEXT[k.status] ?? []).filter(([, , who]) => me.may.includes(who)).map(([a, name], i) => a === "review" && k.resolved_id === me.id ? <span key={a} className="soft">{t("You resolved it, so another person must approve.")}</span>
        : NEEDS.includes(a) ? <button key={a} className={i === 0 ? "go" : ""} onClick={() => set(a)}>{t(name)}</button> : <Act key={a} kind={i === 0 ? "go" : ""} run={() => act(a)}>{t(name)}</Act>)}
      {work && k.status !== "closed" && <><button onClick={() => set("note")}>{t("Write a note")}</button><button onClick={() => set("file")}>{t("Add evidence")}</button><button onClick={() => set("assign")}>{t("Change owner")}</button><button onClick={() => set("priority")}>{t("Priority")}</button></>}
    </div>
    {s && <Note><p><Said>{s.why}</Said></p><p>{t("The records it would join")}: {s.txns.map((x: number, i: number) => <span key={x}>{i > 0 && ", "}<From r={{ txn_id: x }} /></span>)}{s.settlements.map((x: number) => <span key={x}>, <a href={`#/runs/${k.last_run_id}/deposits/${x}`}>{t("Deposit")}</a></span>)}</p>{waiting ? <p>{t("A decision for this case is waiting for a second person.")} <a href="#/approvals">{t("Approvals")}</a></p> : decide && <Act kind="go" run={() => { setKind(s.kind); choose([...s.txns.map((txn_id: number) => ({ txn_id })), ...s.settlements.map((settlement_id: number) => ({ settlement_id }))]); }}>{t("Confirm this match")}</Act>}</Note>}
    {decide && !s && whole && !waiting && !["closed"].includes(k.status) && <p><button onClick={() => { setKind("write_off"); choose(k.lines); }}>{t("Accept as a loss")}</button> <a href={`#/runs/${k.last_run_id}/differences${query({ kind: k.class })}`}>{t("Match by hand in the run")}</a></p>}
    <h2>{t("What was found")}</h2><Table label={t("What was found")} rows={k.lines.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Date"), c: (r) => <span dir="ltr">{r.day}</span> }, { h: t("Explanation"), wide: true, c: (r) => <Said>{r.sentence}</Said> }, { h: t("Amount"), num: true, c: (r) => k.currency && <Amount v={r.amount} c={k.currency} /> }, { h: t("Original row"), c: (r) => (r.txn_id ? <From r={r} /> : r.settlement_id ? <a href={`#/runs/${k.last_run_id}/deposits/${r.settlement_id}`}>{t("Deposit")}</a> : null) }]} />
    {k.items > k.lines.length && <p className="soft">{t("The first 200 are shown. The Excel report of the run has them all.")}</p>}
    {k.decisions.length > 0 && <><h2>{t("Decisions")}</h2>{k.decisions.map((d: Row) => <Decision key={d.id} d={d} reload={reload} />)}</>}
    <h2>{t("History")}</h2><ol className="history">{k.history.map((h: Row) => <li key={h.id}><time dir="ltr">{localTime(h.created_at)}</time><div><b>{t(STEP_NAME[h.kind])}</b> {h.status_from !== h.status_to && <span className="soft">{t(h.status_from)} {lang === "ar" ? "←" : "→"} {t(h.status_to)}</span>} <span><bdi>{h.by}</bdi></span>{h.after_close && <> <span className="tag hint">{t("added after closing")}</span></>}{h.kind === "assign" && <p>{h.owner ?? t("Nobody")}</p>}{h.priority && <p>{t(h.priority)}</p>}{h.note && <p><Said>{h.note}</Said></p>}{h.file_id && <p><a href={`/api/evidence/${h.file_id}`} download><Said>{h.file}</Said></a></p>}</div></li>)}</ol>
    <details><summary>{t("Runs that found it")} ({k.runs.length})</summary><Table label={t("Runs that found it")} rows={k.runs.map((x: Row) => ({ ...x, id: x.run_id }))} cols={[{ h: t("Period"), c: (r) => <a href={`#/runs/${r.run_id}`} dir="ltr">{r.date_from} – {r.date_to}</a> }, { h: t("Made"), c: (r) => <span dir="ltr">{localTime(r.created_at)}</span> }, { h: t("Items"), num: true, c: (r) => count(r.items) }, { h: t("Amount"), num: true, c: (r) => k.currency && <Amount v={r.amount} c={k.currency} /> }]} /></details>
    {ask && <Window title={t({ note: "Write a note", resolve: "Resolve", send_back: "Send back", reopen: "Open again", file: "Add evidence", assign: "Change owner", priority: "Priority" }[ask]!)} close={() => set("")}>
      {ask === "assign" ? <Form act={t("Save")} fields={[{ name: "owner_id", label: t("Owner"), value: k.owner_id ?? me.id, options: (people.data ?? []).filter((p) => p.active && ["preparer", "reviewer"].includes(p.role)).map((p) => [p.id, p.name]) }]} submit={async (v) => { await act(ask, v); set(""); }} />
        : ask === "priority" ? <Form act={t("Save")} fields={[{ name: "priority", label: t("Priority"), need: true, value: k.priority, options: ["high", "normal", "low"].map((x) => [x, t(x)]) }]} submit={async (v) => { await act(ask, v); set(""); }} />
          : ask === "file" ? <Form act={t("Save")} fields={[{ name: "file", label: t("File"), type: "file", need: true, hint: t("PDF, picture, Excel, Word, CSV, text or e-mail, up to 10 MB. Do not add files that show full card numbers.") }, { name: "note", label: t("Note") }]} submit={async (v) => { await upload(`evidence${query({ case: id })}`, v.file as File, v.note ? { "X-Note": encodeURIComponent(v.note) } : {}); set(""); reload(); }} />
            : <Form act={t("Save")} fields={[{ name: "note", label: t(ask === "resolve" ? "What was the cause, and what was done?" : "Note"), type: "long", need: true }]} submit={async (v) => { await act(ask, v); set(""); }} />}</Window>}
    {chosen && <Decide run={k.last_run_id} items={chosen.map((x) => ({ ...x, currency: k.currency, amount: kind === "write_off" ? x.amount : undefined }))} step={s?.step ?? k.lines[0].step} kind={kind} caseId={k.id} close={() => choose(null)} reload={reload} />}
  </Page>;
}

const SAID: Record<string, string> = { manual_match: "Match by hand", write_off: "Accept as a loss", exchange: "Payment in another currency", undo: "Take back a decision" };
export function Decision({ d, reload }: { d: Row; reload: () => void }) {
  const approve = useMay("decision.approve"), propose = useMay("decision.propose"), me = useMe(), [ask, set] = useState("");
  return <article className="card"><header><h3>{t(SAID[d.kind])}</h3><Tag s={d.status} /></header><p><Said>{d.reason}</Said></p><p className="soft">{t("Proposed by")} <bdi>{d.proposed_by}</bdi>, <span dir="ltr">{localTime(d.created_at)}</span>{d.decided_by && <>. {t("Decided by")} <bdi>{d.decided_by}</bdi>{d.note && <>: <Said>{d.note}</Said></>}</>}{d.case_id && <>. <a href={`#/cases/${d.case_id}`}>{t("Case")} {d.case_id}</a></>}</p>
    {d.lines && <Table label={t("Records")} rows={d.lines.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Side"), c: (x) => t(d.step === 1 ? (x.side === "left" ? "Sales system" : "Card provider") : x.side === "left" ? "Expected deposits" : "Bank statement") }, { h: t("Reference"), wide: true, c: (x) => <Said>{x.label}</Said> }, { h: t("Amount"), num: true, c: (x) => <Amount v={x.amount} c={d.kind === "exchange" ? undefined : d.currency} /> }]} />}
    {d.kind === "manual_match" && !/^-?0*\.?0*$/.test(String(d.difference)) && <p><b>{t("Difference")}:</b> <Amount signed v={d.difference} c={d.currency} /></p>}
    <div className="acts start">{d.status === "waiting" && approve && (d.created_by === me.id ? <span className="soft">{t("You proposed it, so another person must decide.")}</span> : <><Act kind="go" run={async () => { await post(`decisions/${d.id}/decide`, { approved: true }); reload(); }}>{t("Approve")}</Act><button onClick={() => set("refuse")}>{t("Refuse")}</button></>)}
      {d.status === "approved" && propose && d.kind !== "undo" && <button onClick={() => set("undo")}>{t("Take it back")}</button>}</div>
    {ask && <Window title={t(ask === "undo" ? "Take it back" : "Refuse")} close={() => set("")}><Form act={t(ask === "undo" ? "Send for approval" : "Refuse")} danger={ask !== "undo"} fields={[{ name: "why", label: t("Why?"), type: "long", need: true }]} submit={async (v) => { await (ask === "undo" ? post(`decisions/${d.id}/undo`, { reason: v.why }) : post(`decisions/${d.id}/decide`, { approved: false, note: v.why })); set(""); reload(); }} /></Window>}</article>;
}
