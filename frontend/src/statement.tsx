// Opening balance, sales, collected, closing balance: one line for each transaction.
import { useEffect, useState } from "react";
import { type Row, count, get, mills, query, useLoad } from "./api";
import { usePeriod } from "./books";
import { t } from "./i18n";
import { Amount, Empty, Facts, Note, Said, Table, Wait, go } from "./ui";

const KIND: Record<string, string> = { sale: "Sale", refund: "Refund", alone: "Paid without a sale", part: "Part of a deposit" };
const SHOW: [string, string][] = [["all", "All"], ["before", "Open from before"], ["collected", "Collected in the period"], ["open", "Still open at the end"]];
const has = (v: any) => mills(v) !== 0n;

export function Statement({ e, q }: { e: Row; q: Record<string, string> }) {
  const period = usePeriod(e), runs = useLoad<Row[]>("runs"), from = q.from ?? period?.[0], to = q.to ?? period?.[1], base = { company: e.id, from, to, channel: q.channel, currency: q.currency, show: q.show, find: q.find }, move = (x: Row) => go(`books/statement${query({ ...base, ...x })}`);
  const pick = <div className="line"><label className="small"><span>{t("From")}</span><input type="date" value={from ?? ""} onChange={(x) => x.target.value && move({ from: x.target.value, to: to && x.target.value > to ? x.target.value : to })} /></label><label className="small"><span>{t("To")}</span><input type="date" value={to ?? ""} onChange={(x) => x.target.value && move({ to: x.target.value, from: from && x.target.value < from ? x.target.value : from })} /></label></div>;
  if (!runs.data && !q.from) return <Wait error={runs.error} />;
  if (!from || !to) return <>{pick}<Empty>{t("Choose the first and the last day.")}</Empty></>;
  return <Period e={e} from={from} to={to} q={q} move={move} pick={pick} />;
}

function Period({ e, from, to, q, move, pick }: { e: Row; from: string; to: string; q: Record<string, string>; move: (x: Row) => void; pick: any }) {
  const at = { entity: e.id, date_from: from, date_to: to, channel: q.channel, currency: q.currency }, url = `statement${query({ ...at, show: q.show, find: q.find })}`, { data: d, error } = useLoad<Row>(url), [more, set] = useState<Row[]>([]), [wrong, fail] = useState(""), [busy, wait] = useState(false);
  useEffect(() => { set([]); fail(""); }, [url]);
  if (!d) return <>{pick}<Wait error={error} /></>;
  const s = d.totals, c = d.currency, never = d.never_matched, rows = [...d.lines, ...more], show = q.show ?? "all", money = (v: any) => <Amount signed v={v} />;
  const steps: [string, string, any][] = [["Opening balance", "Sold before the first day, and not collected by then", s.opening], ["Sales", "Sold in the period", s.sales], ...(has(s.refunds) ? [["Refunds", "Given back in the period", s.refunds] as [string, string, any]] : []), ["Collected", "Paid by the bank in the period, before the fees", has(s.collected) ? (String(s.collected).startsWith("-") ? String(s.collected).slice(1) : `-${s.collected}`) : s.collected], ...(has(s.cancelled) ? [["Cancelled", "Sold and cancelled in the sales system", String(s.cancelled).startsWith("-") ? String(s.cancelled).slice(1) : `-${s.cancelled}`] as [string, string, any]] : []), ["Closing balance", "Sold, and not collected by the last day", s.closing]];
  const next = () => { wait(true); get(url + (url.includes("?") ? "&" : "?") + `after=${rows.length}`).then((x: Row) => set([...more, ...x.lines]), (x) => fail(x.message)).finally(() => wait(false)); };
  return <><div className="line">{pick.props.children}
      {d.channels.length > 1 && <label className="small"><span>{t("Channel")}</span><select value={q.channel ?? ""} onChange={(x) => move({ channel: x.target.value })}><option value="">{t("All")}</option>{d.channels.map((x: string) => <option key={x} value={x}>{x === "none" ? t("Not known") : x}</option>)}</select></label>}
      {d.currencies.length > 1 && <label className="small"><span>{t("Currency")}</span><select value={c} onChange={(x) => move({ currency: x.target.value })}>{d.currencies.map((x: string) => <option key={x}>{x}</option>)}</select></label>}
      {d.matched && <span className="acts"><a className="button go" href={`/api/statement.xlsx${query({ ...at, currency: undefined })}`} download>{t("Statement in Excel")}</a></span>}</div>
    {!d.matched ? <Empty>{t("Match the sales with the provider and the bank first. The statement is made from that result.")}</Empty> : <>
      {d.old && <Note>{t("A file came after the last run. Match the sales again, so that what it brought is counted here.")} <a href="#/runs">{t("Reconciliation")}</a></Note>}
      {never?.count > 0 && <Note>{t("Some sales are of days that were never matched, so they are not in this statement.")} {count(never.count)}, <Amount v={never.amount} c={c} />, <span dir="ltr">{never.first} – {never.last}</span></Note>}
      {has(s.asks) && <Note>{t("A part of the closing balance was found, but only as a suggestion. When a person says yes and the sales are matched again, it counts as collected.")} <Amount v={s.asks} c={c} /></Note>}
      <div className="scroll"><table className="bridge"><tbody>{steps.map(([n, why, v]) => <tr key={n} className={n.endsWith("balance") ? "sum" : ""}><th scope="row">{t(n)}<small>{t(why)}</small></th><td className="num">{n.endsWith("balance") ? <Amount signed v={v} c={c} /> : money(v)}</td></tr>)}</tbody></table></div>
      <Facts of={[[t("Fees"), <Amount v={s.fee} c={c} />], [t("VAT on fees"), <Amount v={s.vat} c={c} />], [t("Received in the bank"), <Amount v={s.net} c={c} />]]} />
      {d.months.length > 1 && <><h2>{t("By month of sale")}</h2><Table label={t("By month of sale")} rows={d.months.map((m: Row) => ({ ...m, id: m.month }))} cols={[{ h: t("Sold in"), c: (m) => <span dir="ltr">{m.month}</span> }, { h: t("Opening balance"), num: true, c: (m) => money(m.opening) }, { h: t("Sales"), num: true, c: (m) => money(m.sales) }, ...(has(s.refunds) ? [{ h: t("Refunds"), num: true, c: (m: Row) => money(m.refunds) }] : []), { h: t("Collected"), num: true, c: (m) => money(m.collected) }, ...(d.months.some((m: Row) => has(m.cancelled)) ? [{ h: t("Cancelled"), num: true, c: (m: Row) => money(m.cancelled) }] : []), { h: t("Closing balance"), num: true, c: (m) => money(m.closing) }]} /></>}
      <h2>{t("Transactions")}</h2><div className="line"><label className="small"><span>{t("Show")}</span><select value={show} onChange={(x) => move({ show: x.target.value === "all" ? undefined : x.target.value })}>{SHOW.map(([k, n]) => <option key={k} value={k}>{t(n)}</option>)}</select></label>
        <form className="find" role="search" onSubmit={(x) => { x.preventDefault(); move({ find: new FormData(x.currentTarget).get("find") }); }}><label className="small"><span>{t("Find")}</span><input key={q.find} type="search" name="find" defaultValue={q.find} placeholder={t("Reference or text")} dir="auto" /></label><button>{t("Find")}</button></form><span className="soft">{count(d.found)} {t("transactions")}</span></div>
      {!rows.length ? <Empty>{t("Nothing here.")}</Empty> : <Table label={t("Transactions")} rows={rows} cols={[{ h: t("Sale date"), c: (r) => <span dir="ltr">{r.day}</span> }, { h: t("Reference"), c: (r) => <><Said>{r.reference || r.deposit || r.description}</Said>{r.kind !== "sale" && <small className="soft"> {t(KIND[r.kind])}</small>}</> }, { h: t("Channel"), c: (r) => <Said>{r.channel}</Said> }, { h: t("Opening balance"), num: true, c: (r) => has(r.opening) && money(r.opening) }, { h: t("Sales"), num: true, c: (r) => has(r.sales) && money(r.sales) }, { h: t("Collected"), num: true, c: (r) => has(r.collected) && money(r.collected) }, ...(rows.some((r) => has(r.cancelled)) ? [{ h: t("Cancelled"), num: true, c: (r: Row) => has(r.cancelled) && money(r.cancelled) }] : []), { h: t("Closing balance"), num: true, c: (r) => has(r.closing) && money(r.closing) }, { h: t("Collected on"), c: (r) => <span dir="ltr">{has(r.collected) ? r.came : ""}</span> }, { h: t("Why"), wide: true, c: (r) => has(r.closing) && <Said>{r.why}</Said> }]} />}
      {wrong && <Note kind="bad">{t(wrong)}</Note>}{rows.length < d.found && <p className="more"><button disabled={busy} onClick={next}>{t("Show more")}</button></p>}</>}</>;
}
