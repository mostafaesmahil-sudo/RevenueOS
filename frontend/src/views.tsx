import { type ReactNode, useEffect, useState } from "react";
import { type Row, fromMills, mills, query, useLoad, count } from "./api";
import { lang, t } from "./i18n";
import { Amount, Said, Window, useMe } from "./ui";

// ---------------------------------------------------------------- the page as a person likes it, kept in this browser
type Kept = { hidden: string[]; order: string[]; views: { name: string; to: string }[] };
const EMPTY: Kept = { hidden: [], order: [], views: [] };
function useKept(): [Kept, (k: Kept) => void] {
  const at = `revenueos-page-${useMe().id}`, read = () => { try { return { ...EMPTY, ...JSON.parse(localStorage.getItem(at) ?? "{}") }; } catch { return EMPTY; } }, [k, set] = useState<Kept>(read);
  return [k, (x) => { set(x); try { localStorage.setItem(at, JSON.stringify(x)); } catch { /* private window */ } }];
}

export type Block = { id: string; title: string; node: ReactNode; wide?: boolean };
export function Blocks({ all }: { all: Block[] }) {
  const [k, keep] = useKept(), at = (b: Block) => { const i = k.order.indexOf(b.id); return i < 0 ? 100 + all.indexOf(b) : i; }, sorted = [...all].sort((a, b) => at(a) - at(b)), here = location.hash.replace(/^#\//, ""), [name, call] = useState("");
  const move = (i: number, by: number) => { const ids = sorted.map((b) => b.id), [x] = ids.splice(i, 1); ids.splice(i + by, 0, x); keep({ ...k, order: ids }); };
  return <>{k.views.length > 0 && <nav className="views" aria-label={t("My views")}><span className="soft">{t("My views")}</span>{k.views.map((v) => <a key={v.name} href={`#/${v.to}`} aria-current={v.to === here ? "page" : undefined}><Said>{v.name}</Said></a>)}</nav>}
    <div className="two blocks">{sorted.filter((b) => !k.hidden.includes(b.id)).map((b) => <div key={b.id} className={b.wide ? "whole-row" : ""}>{b.node}</div>)}</div>
    <details className="arrange"><summary>{t("Arrange this page")}</summary><p className="soft">{t("Only for you, in this browser. It changes what you see, never a figure.")}</p>
      <ol>{sorted.map((b, i) => <li key={b.id}><label className="tick"><input type="checkbox" checked={!k.hidden.includes(b.id)} onChange={(e) => keep({ ...k, hidden: e.target.checked ? k.hidden.filter((x) => x !== b.id) : [...k.hidden, b.id] })} />{t(b.title)}</label><span className="acts"><button disabled={!i} aria-label={`${t("Move up")}: ${t(b.title)}`} onClick={() => move(i, -1)}>↑</button><button disabled={i === sorted.length - 1} aria-label={`${t("Move down")}: ${t(b.title)}`} onClick={() => move(i, 1)}>↓</button></span></li>)}</ol>
      <form className="line" onSubmit={(e) => { e.preventDefault(); if (name.trim()) { keep({ ...k, views: [...k.views.filter((v) => v.name !== name.trim()), { name: name.trim(), to: here }].slice(-12) }); call(""); } }}><label className="small"><span>{t("Save this choice of company, branch and channel as")}</span><input value={name} maxLength={40} onChange={(e) => call(e.target.value)} dir="auto" /></label><button disabled={!name.trim()}>{t("Save the view")}</button></form>
      {k.views.map((v) => <p key={v.name}><Said>{v.name}</Said> <button className="link" onClick={() => keep({ ...k, views: k.views.filter((x) => x !== v) })}>{t("Remove")}</button></p>)}
      {(k.hidden.length > 0 || k.order.length > 0) && <button className="plain" onClick={() => keep({ ...k, hidden: [], order: [] })}>{t("Back to the first order")}</button>}</details></>;
}

// ---------------------------------------------------------------- where is my money: one line for each provider
export function Money({ rows, cur, run }: { rows: Row[]; cur: string; run: string }) {
  const [ask, set] = useState<Row>(), odd = (r: Row) => fromMills(mills(r.open) - mills(r.later)), sum = (f: (r: Row) => any) => fromMills(rows.reduce((n, r) => n + mills(f(r)), 0n));
  if (!rows.length) return null;
  const cell = (r: Row, v: any, state?: string, bad?: boolean) => <td className="num"><a className={bad && Number(v) ? "minus" : ""} href={`#/runs/${run}/deposits${query({ provider: r.id, state })}`}><Amount v={v} /></a></td>;
  return <section className="card split money"><h3>{t("Where is my money?")}</h3><table><thead><tr><th>{t("Paid by")}</th><th className="num">{t("Card sales")}</th><th className="num">{t("Fees and VAT")}</th><th className="num">{t("Must be paid")}</th><th className="num">{t("Arrived")}</th><th className="num">{t("Needs an answer")}</th><th className="num">{t("Still on its way")}</th><th className="num">{t("Late or different")}</th><th className="num">{t("Waiting since")}</th><th><span className="hide">{t("Message")}</span></th></tr></thead>
    <tbody>{rows.map((r) => <tr key={r.id}><td><Said>{r.name ?? t("Not known")}</Said></td><td className="num"><Amount v={r.gross} /></td><td className="num"><Amount v={fromMills(mills(r.fee) + mills(r.vat))} /></td>{cell(r, r.total)}{cell(r, r.matched, "matched")}{cell(r, r.waits, "suggested")}{cell(r, r.later, "timing difference")}{cell(r, odd(r), undefined, true)}<td className="num">{r.late_days === null || r.late_days === undefined ? "–" : <>{count(r.late_days)} {t("days")}</>}</td><td>{r.late_n > 0 && <button className="link" onClick={() => set(r)}>{t("Write a message")}</button>}</td></tr>)}</tbody>
    {rows.length > 1 && <tfoot><tr><th>{t("Total")}</th>{[(r: Row) => r.gross, (r: Row) => fromMills(mills(r.fee) + mills(r.vat)), (r: Row) => r.total, (r: Row) => r.matched, (r: Row) => r.waits, (r: Row) => r.later, odd].map((f, i) => <td key={i} className="num"><Amount v={sum(f)} /></td>)}<td /><td /></tr></tfoot>}</table><small>{cur}</small>
    {ask && <Message r={ask} cur={cur} run={run} close={() => set(undefined)} />}</section>;
}

// The words for the provider. The program sends nothing: a person reads it, copies it and sends it.
function Message({ r, cur, run, close }: { r: Row; cur: string; run: string; close: () => void }) {
  const of = (state: string) => useLoad<Row[]>(`runs/${run}/settlements${query({ provider: r.id, state })}`), all = [of("potential leakage"), of("unresolved variance"), of("timing difference")], loaded = all.every((x) => x.data), [text, set] = useState(""), [done, say] = useState(false), [ar, speak] = useState(lang === "ar");
  useEffect(() => {
    if (!loaded) return;
    const open = all.flatMap((x) => x.data!).filter((d) => mills(d.open) > 0n).sort((a, b) => a.due.localeCompare(b.due)), total = fromMills(open.reduce((n, d) => n + mills(d.open), 0n)), money = (v: any) => String(v).replace(/(\.\d\d)0+$/, "$1").replace(/\B(?=(\d{3})+(?!\d)(?=\.|$))/g, ",");
    const lines = open.slice(0, 40).map((d) => ar ? `- ${d.due}: ${money(d.open)} ${cur}${d.batches?.length === 1 ? `، رقم الدفعة ${d.batches[0]}` : ""}${d.terminals?.length === 1 ? `، الجهاز ${d.terminals[0]}` : ""}` : `- ${d.due}: ${cur} ${money(d.open)}${d.batches?.length === 1 ? `, payment number ${d.batches[0]}` : ""}${d.terminals?.length === 1 ? `, terminal ${d.terminals[0]}` : ""}`), more = open.length - lines.length;
    set(ar ? `السادة ${r.name ?? ""}،\n\nراجعنا المبالغ المودعة في حسابنا، ولم نجد المبالغ التالية (${open.length} دفعة، الإجمالي ${money(total)} ${cur}):\n\n${lines.join("\n")}${more > 0 ? `\nو${more} دفعة أخرى.` : ""}\n\nنرجو إفادتنا بتاريخ الإيداع ورقم التحويل لكل دفعة، أو سبب التأخير.\n\nمع الشكر`
      : `Dear ${r.name ?? "team"},\n\nWe checked the deposits in our bank account and did not find these amounts (${open.length} ${open.length === 1 ? "payment" : "payments"}, ${cur} ${money(total)} in total):\n\n${lines.join("\n")}${more > 0 ? `\nand ${more} more payments.` : ""}\n\nPlease tell us the date and the transfer number of each payment, or the reason for the delay.\n\nThank you`);
    say(false);
  }, [loaded, ar]);
  return <Window title={<>{t("Write a message")}: <Said>{r.name}</Said></>} close={close} wide><p className="soft">{t("Read it, change it, then copy it into your own e-mail. The program sends nothing.")}</p>
    <div className="switch"><button aria-pressed={!ar} onClick={() => speak(false)} lang="en">English</button><button aria-pressed={ar} onClick={() => speak(true)} lang="ar">العربية</button></div>
    <label><span className="hide">{t("Message")}</span><textarea rows={14} dir={ar ? "rtl" : "ltr"} value={text} onChange={(e) => { set(e.target.value); say(false); }} /></label>
    <p className="acts start"><button className="go" disabled={!text} onClick={() => navigator.clipboard.writeText(text).then(() => say(true))}>{t("Copy the message")}</button>{done && <span role="status">{t("Copied")}</span>}</p></Window>;
}
