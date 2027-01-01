import { type ReactNode, useState } from "react";
import { type Row, count, fromMills, localTime, mills, query, useLoad } from "./api";
import { t } from "./i18n";
import { proofOf } from "./books";
import { Trail } from "./runs";
import { Blocks, Money } from "./views";
import { Amount, Note, Said, Table, Tag, Wait, go, keepCompany, useCompany } from "./ui";

// three states everywhere, always with their words: found on both sides, waiting for an answer, still open
const PARTS: [string, string, string][] = [["matched", "ok", "matched"], ["waits", "hint", "suggested"], ["open", "bad", "open"]];
const size = (v: any) => Math.abs(Number(v ?? 0)); // only for the length of a bar
const Pct = ({ v }: { v: any }) => <span className="num" dir="ltr">{v === null || v === undefined ? "–" : `${v}%`}</span>;

function Tile({ name, children, note, to, bad }: { name: string; children: ReactNode; note?: ReactNode; to?: string; bad?: boolean }) {
  const inside = <><span className="what">{t(name)}</span><b className={bad ? "bad" : ""}>{children}</b>{note && <small>{note}</small>}</>;
  return to ? <a className="tile" href={`#/${to}`}>{inside}</a> : <div className="tile">{inside}</div>;
}

// without an approved contract nothing was compared, and a zero would say the opposite
const OverNote = ({ o }: { o: Row }) => { return !o.checked && o.all > 0 ? t("No contract is approved, so the fees cannot be compared") : <>{count(o.n)} {t("fees above the contract")}{o.all > o.checked && <>. {count(o.all - o.checked)} {t("not assessed")}</>}</>; };
const Over = ({ o, c }: { o: Row; c?: string }) => { return !o.checked && o.all > 0 ? t("Not assessed") : <Amount v={o.amount} c={c} />; };
const SalesNote = ({ b }: { b: Row }) => <>{count(b.sales.n)} {t("sales by card")}{b.not_checked.n > 0 && <>. {t("Other sales, not checked here:")} <Amount v={b.not_checked.amount} /></>}</>;

function Days({ days, cur, run, sales, some }: { days: Row[]; cur: string; run: string; sales: boolean; some: Record<string, string> }) {
  const [at, set] = useState<number>(), most = Math.max(...days.map((d) => size(d.matched) + size(d.waits) + size(d.open)), 1), W = 1000, H = 170, step = W / Math.max(days.length, 10), wide = Math.min(step - 4, 46);
  const x = at === undefined ? undefined : days[at], to = (d: Row) => `runs/${run}/differences${query({ day: d.day, side: sales ? "pos" : "settlement", kind: "all", ...some })}`;
  return <figure className="days"><svg viewBox={`0 0 ${W} ${H + 24}`} role="img" aria-label={t(sales ? "Sales by day" : "Deposits by day")}>
    {[0.5, 1].map((k) => <line key={k} x1="0" x2={W} y1={H - k * (H - 12)} y2={H - k * (H - 12)} className="rule" />)}<line x1="0" x2={W} y1={H} y2={H} className="base" />
    {days.map((d, i) => { let y = H; return <g key={d.day} className={at === i ? "day on" : "day"} onMouseEnter={() => set(i)} onMouseLeave={() => set(undefined)} onClick={() => go(to(d))}><rect x={i * step} y="0" width={step} height={H + 24} className="hit" />
      {PARTS.map(([k, c]) => { const h = (size(d[k]) / most) * (H - 12); if (!h) return null; y -= h; return <rect key={k} className={`c-${c}`} x={i * step + (step - wide) / 2} y={y} width={wide} height={Math.max(h - 1.5, 1)} rx="2" />; })}
      <text x={i * step + step / 2} y={H + 17}>{Number(d.day.slice(8))}</text></g>; })}</svg>
    <figcaption aria-live="polite">{x ? <><b dir="ltr">{x.day}</b> {PARTS.filter(([k]) => size(x[k])).map(([k, c, n]) => <span key={k}><i className={`dot ${c}`} />{t(n)} <Amount v={x[k]} c={cur} /></span>)}</> : <>{PARTS.map(([k, c, n]) => <span key={k}><i className={`dot ${c}`} />{t(n)}</span>)}<span className="soft">{t("Point at a day to see its amounts. Press it to open its details.")}</span></>}</figcaption></figure>;
}

const FEW = 5;
function Split({ title, rows: every, cur, to, last, name }: { title: string; name?: (r: Row) => ReactNode; rows: Row[]; cur: string; to: (r: Row) => string; last?: [string, (r: Row) => ReactNode] }) {
  const [whole, open] = useState(false), rows = whole ? every : every.slice(0, FEW), most = Math.max(...every.map((r) => size(r.total)), 1);
  if (!rows.length) return null;
  return <section className="card split"><h3>{t(title)}</h3><table><thead><tr><th><span className="hide">{t("Name")}</span></th><th className="num">{t("Total")}</th><th className="num">{t("Match rate")}</th><th className="num">{t("Still open")}</th>{last && <th className="num">{t(last[0])}</th>}</tr></thead><tbody>
    {rows.map((r) => <tr key={r.id}><td><a href={`#/${to(r)}`}>{name ? name(r) : <Said>{r.name ?? t("Not known")}</Said>}</a><div className="mini" aria-hidden="true">{PARTS.map(([k, c]) => size(r[k]) > 0 && <i key={k} className={`c-${c}`} style={{ width: `${(100 * size(r[k])) / most}%` }} />)}</div></td><td className="num"><Amount v={r.total} /></td><td className="num"><Pct v={r.rate} /></td><td className={`num ${size(r.open) ? "minus" : ""}`}><Amount v={r.open} /></td>{last && <td className="num">{last[1](r)}</td>}</tr>)}</tbody></table><small>{cur}</small>{every.length > FEW && <> <button className="link" onClick={() => open(!whole)}>{whole ? t("Show fewer") : <>{t("Show all")} ({count(every.length)})</>}</button></>}</section>;
}

const Pick = ({ name, value, options, none, set }: { name: string; value?: string; options: [string, string][]; none?: string; set: (v: string) => void }) => <label className="small"><span>{t(name)}</span><select value={value ?? ""} onChange={(e) => set(e.target.value)}>{none !== undefined && <option value="">{t(none)}</option>}{options.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>;

export function Dashboard({ o, q }: { o: Row; q: Record<string, string> }) {
  const all = useLoad<Row[]>("runs"), chosen = useCompany(q), company = o.runs.find((r: Row) => r.entity_id === chosen.id) ?? (!chosen.id && o.runs.length === 1 ? o.runs[0] : undefined), other = chosen.all.find((x) => x.id === chosen.id);
  const mine = (all.data ?? []).filter((r) => r.entity_id === company?.entity_id && r.status === "finished" && !r.cleared_at), run = company && (q.run && mine.some((r) => r.id === q.run) ? q.run : company.id);
  const d = useLoad<Row>(run ? `runs/${run}/dashboard${query({ branch: q.branch, channel: q.channel, provider: q.provider })}` : null);
  const to = (more: Record<string, string>) => go(query({ company: company?.entity_id, run: q.run, cur: q.cur, branch: q.branch, channel: q.channel, provider: q.provider, view: q.view, ...more }));
  const pick = chosen.all.length > 1 && <Pick name="Company" value={company?.entity_id ?? chosen.id} none="All companies" options={chosen.all.map((r: Row) => [r.id, r.name])} set={(v) => { keepCompany(v); go(v ? query({ company: v }) : ""); }} />;
  if (!company && other) return <><div className="line">{pick}</div><p className="empty">{t("This company has no finished run yet.")} <a href="#/files/new">{t("Add files")}</a></p></>;
  if (!company) return <Group q={q} pick={pick} />;
  const cs: Row[] = d.data?.currencies ?? [], b = cs.find((x) => x.currency === q.cur) ?? cs[0];
  const some = { branch: q.branch, channel: q.channel, provider: q.provider }, sold = !!(q.branch || q.channel), paid = q.view === "deposits" && !sold; // a deposit holds many branches and channels, so it has no share for one of them
  return <><div className="line">{pick}<Pick name="Period" value={run} options={(mine.length ? mine : [company]).map((r) => [r.id, `${r.date_from} – ${r.date_to} (${localTime(r.created_at)})`])} set={(v) => to({ run: v, branch: "", channel: "", provider: "" })} />
    {chosen.all.length < 2 && <b><Said>{company.company}</Said></b>}{b && <>{cs.length > 1 && <Pick name="Currency" value={b.currency} options={cs.map((x) => [x.currency, x.currency])} set={(v) => to({ cur: v })} />}{b.branches.length > 1 && <Pick name="Branch" none="All" value={q.branch} options={b.branches.map((x: Row) => [x.id, x.name ?? t("Not known")])} set={(v) => to({ branch: v })} />}{b.channels.length > 1 && <Pick name="Channel" none="All" value={q.channel} options={b.channels.map((x: Row) => [x.id, x.name ?? t("Not known")])} set={(v) => to({ channel: v })} />}{b.providers.length > 1 && <Pick name="Card provider" none="All" value={q.provider} options={b.providers.map((x: Row) => [x.id, x.name ?? t("Not known")])} set={(v) => to({ provider: v })} />}</>}
    <span className="acts"><a className="button" href={`/api/runs/${run}/report.xlsx`} download>{t("Excel report")}</a><a className="button" href={`/api/runs/${run}/formulas.xlsx`} download>{t("Excel with formulas")}</a><a className="button" href={`/api/runs/${run}/dashboard.xlsx${query({ branch: q.branch, channel: q.channel, provider: q.provider })}`} download>{t("This view in Excel")}</a><button onClick={() => print()}>{t("Print or PDF")}</button></span></div>
    {!b ? (d.data ? <p className="empty">{t("Nothing here.")}</p> : <Wait error={d.error} />) : <>
      <div className="tiles"><Tile name="Sales" to={`runs/${run}`} note={<SalesNote b={b} />}><Amount v={b.sales.total} c={b.currency} /></Tile>
        <Tile name="Match rate" to={sold ? `runs/${run}/differences${query({ kind: "all", side: "pos", ...some })}` : `runs/${run}/matches`} note={t("of the sales were found at the provider")}><Pct v={b.sales.rate} /></Tile>
        {!sold && <Tile name="Arrived in the bank" to={`runs/${run}/deposits${query({ provider: q.provider })}`} note={<><Pct v={b.deposits.rate} /> {t("of the deposits")}</>}><Amount v={b.deposits.matched} c={b.currency} /></Tile>}
        <Tile name="May never arrive" bad={b.lost.n > 0} to={`runs/${run}/differences${query({ kind: "potential leakage", ...some })}`} note={<>{count(b.lost.n)} {t("items to follow")}</>}><Amount v={b.lost.amount} c={b.currency} /></Tile>
        {!sold && <><Tile name="Fees and VAT" to={`runs/${run}/fees`} note={<>{b.fees.rate !== null && <><Pct v={b.fees.rate} /> {t("of the sales, before VAT")}</>}</>}><Amount v={fromMills(mills(b.fees.fee) + mills(b.fees.vat))} c={b.currency} /></Tile>
        <Tile name="Charged too much" bad={b.overcharge.n > 0} to={`runs/${run}/fees${query({ kind: "proposed overcharge" })}`} note={<OverNote o={b.overcharge} />}><Over o={b.overcharge} c={b.currency} /></Tile></>}</div>
      {[b.sales, ...(sold ? [] : [b.deposits])].some((x: Row) => x.apart_n > 0) && <p className="soft">{t("Some money is on days that the other file does not hold. It is no difference, so it is not in the match rate.")} <a href={`#/runs/${run}/differences${query({ kind: "no file for these days", ...some })}`}>{t("See it")}</a></p>}
      {sold && <p className="soft">{t("Deposits and fees are not shown here. One deposit holds the sales of many branches and channels, so they are known only for the whole company.")}</p>}
      <Blocks all={[
        ...(sold ? [] : [{ id: "money", title: "Where is my money?", wide: true, node: <Money rows={q.provider ? b.providers.filter((p: Row) => p.id === q.provider) : b.providers} cur={b.currency} run={run!} /> }]),
        { id: "days", title: "Sales and deposits by day", wide: true, node: <section className="card"><header><h3>{t(paid ? "Deposits by day" : "Sales by day")}</h3>{!sold && <span className="switch"><button aria-pressed={q.view !== "deposits"} onClick={() => to({ view: "" })}>{t("Sales")}</button><button aria-pressed={q.view === "deposits"} onClick={() => to({ view: "deposits" })}>{t("Deposits")}</button></span>}</header>
        <Days days={paid ? b.paid_days : b.days} cur={b.currency} run={run!} sales={!paid} some={some} />
        <details><summary>{t("The same as a table")}</summary><Table label={t("By day")} rows={(paid ? b.paid_days : b.days).map((x: Row) => ({ ...x, id: x.day }))} cols={[{ h: t("Date"), c: (x) => <a dir="ltr" href={`#/runs/${run}/differences${query({ day: x.day, side: paid ? "settlement" : "pos", kind: "all", ...some })}`}>{x.day}</a> }, { h: t("Items"), num: true, c: (x) => count(x.n) }, { h: t("Total"), num: true, c: (x) => <Amount v={x.total} /> }, { h: t("matched"), num: true, c: (x) => <Amount v={x.matched} /> }, { h: t("suggested"), num: true, c: (x) => <Amount v={x.waits} /> }, { h: t("open"), num: true, c: (x) => <Amount v={x.open} /> }, { h: t("Match rate"), num: true, c: (x) => <Pct v={x.rate} /> }]} /></details></section> },
        { id: "branches", title: "Branches", node: <Split title="Branches" rows={b.branches} cur={b.currency} to={(r) => `runs/${run}/differences${query({ ...some, branch: r.id, side: "pos", kind: "all" })}`} /> },
        ...(b.channels.length > 1 || b.channels[0]?.name ? [{ id: "channels", title: "Channels", node: <Split title="Channels" rows={b.channels} cur={b.currency} to={(r) => query({ company: company.entity_id, run: q.run, ...some, channel: r.id })} /> }] : []),
        ...(b.not_checked.n > 0 ? [{ id: "other", title: "Sales that are not checked here", node: <section className="card split"><h3>{t("Sales that are not checked here")}</h3><p className="soft">{t("No card file can prove them. They need the file of the delivery platform, or the cash count.")}</p><table><thead><tr><th>{t("Payment method")}</th><th className="num">{t("Items")}</th><th className="num">{t("Total")}</th></tr></thead><tbody>{b.not_checked.kinds.map((r: Row) => <tr key={r.id}><td>{["cash", "delivery", "other"].includes(r.name) ? t(r.name) : <Said>{r.name}</Said>}</td><td className="num">{count(r.n)}</td><td className="num"><Amount v={r.amount} /></td></tr>)}</tbody></table><small>{b.currency}</small></section> }] : []),
        ...(sold ? [] : [{ id: "providers", title: "Card providers and gateways", node: <Split title="Card providers and gateways" rows={b.providers} cur={b.currency} last={["Fee rate", (r) => <Pct v={r.fee_rate} />]} to={(r) => `runs/${run}/deposits${query({ provider: r.id })}`} /> }, { id: "accounts", title: "Bank accounts", node: <Split title="Bank accounts" rows={b.accounts} cur={b.currency} last={["Other money", (r) => <Amount v={r.other} />]} to={() => `runs/${run}/differences${query({ side: "bank", kind: "all" })}`} /> }]),
        { id: "ledger", title: "Accounts in the ledger", wide: true, node: <Ledger company={company.entity_id} /> },
        { id: "trail", title: "Money trail", wide: true, node: <details><summary>{t("Money trail")}</summary><Trail run={run} totals={(all.data ?? []).find((r) => r.id === run)?.totals ?? company.totals} /></details> },
      ]} /></>}</>;
}

// ---------------------------------------------------------------- every company together
const nice = (most: number) => { const p = 10 ** Math.floor(Math.log10(most / 3)), k = [1, 2, 5, 10].find((x) => x * p * 3.5 >= most) ?? 10; return k * p; };
function Both({ days, cur, sum, sold }: { days: Row[]; cur: string; sum: boolean; sold: boolean }) {
  const [at, set] = useState<number>(), [a, b] = sum ? ["sales_so_far", "arrived_so_far"] : ["sales", "arrived"], W = 1000, H = 230, L = 74, top = 10;
  const most = Math.max(...days.flatMap((d) => [Number(d[a]), Number(d[b])]), 1), low = Math.min(...days.flatMap((d) => [Number(d[a]), Number(d[b])]), 0), one = nice(most - low), marks: number[] = [];
  for (let k = Math.floor(low / one); k * one < most + one; k++) marks.push(k * one);
  const hi = marks[marks.length - 1], lo = marks[0], y = (v: any) => top + ((hi - Number(v)) / (hi - lo)) * (H - top), step = (W - L) / Math.max(days.length, 7), mid = (i: number) => L + (i + 0.5) * step, wide = Math.max(Math.min(step / 2 - 2, 20), 0.8), every = Math.ceil(days.length / 31), x = at === undefined ? undefined : days[at];
  const bar = (i: number, v: any, side: number, c: string) => Number(v) !== 0 && <rect className={c} x={mid(i) + (side ? 1 : -1 - wide)} y={Math.min(y(v), y(0))} width={wide} height={Math.max(Math.abs(y(v) - y(0)), 1)} rx={Math.min(2, wide / 3)} />;
  const line = (k: string, c: string) => <polyline className={c} points={days.map((d, i) => `${mid(i)},${y(d[k])}`).join(" ")} />;
  return <figure className="days both"><div className="wide"><svg viewBox={`0 0 ${W} ${H + 24}`} role="img" aria-label={t(sold ? "Sales by day" : sum ? "Sales so far and money arrived so far" : "Sales and money arrived, by day")}>
    {marks.map((m) => <g key={m}><line x1={L} x2={W} y1={y(m)} y2={y(m)} className={m === 0 ? "base" : "rule"} /><text className="axis" x={L - 9} y={y(m) + 4}>{count(Math.round(m)).replace(/^-/, "\u2212")}</text></g>)}
    {days.map((d, i) => <g key={d.day} className={at === i ? "day on" : "day"} onMouseEnter={() => set(i)} onMouseLeave={() => set(undefined)}><rect x={L + i * step} y="0" width={step} height={H + 24} className="hit" />{!sum && <>{bar(i, d[a], 0, "s-sold")}{!sold && bar(i, d[b], 1, "s-here")}</>}{i % every === 0 && <text x={mid(i)} y={H + 18}>{Number(d.day.slice(8))}</text>}</g>)}
    {sum && <g className="lines">{line(a, "s-sold")}{!sold && line(b, "s-here")}{at !== undefined && x && <><circle className="s-sold" cx={mid(at)} cy={y(x[a])} r="5" />{!sold && <circle className="s-here" cx={mid(at)} cy={y(x[b])} r="5" />}</>}</g>}</svg></div>
    <figcaption aria-live="polite">{x && <b dir="ltr">{x.day}</b>}<span><i className="dot s-sold" />{t(sum ? "Sales so far" : "Sales")} {x && <Amount v={x[a]} c={cur} />}</span>{!sold && <span><i className="dot s-here" />{t(sum ? "Arrived so far" : "Arrived in the bank")} {x && <Amount v={x[b]} c={cur} />}</span>}{!x && <span className="soft">{t("Point at a day to see its amounts.")}</span>}</figcaption></figure>;
}

function Where({ d, cur }: { d: Row; cur: string }) {
  const odd = fromMills(mills(d.open) - mills(d.later) - mills(d.lost) - mills(d.loss)), all: [string, string, any][] = [["Arrived in the bank", "ok", d.matched], ["Suggested, needs an answer", "hint", d.waits], ["Still on its way", "time", d.later], ["Not seen yet or different", "warn", odd], ["Deposits that may never arrive", "bad", d.lost], ["Accepted as lost", "loss", d.loss], ["No file for these days", "off", d.apart]], parts = all.filter(([, , v]) => size(v));
  if (!parts.length) return null;
  return <section className="card where"><h3>{t("Where the deposits are now")}</h3><p className="soft">{t("What the card providers must pay, after their fees")}: <Amount v={d.total} c={cur} /></p><div className="whole" aria-hidden="true">{parts.map(([n, c, v]) => <i key={n} className={`dot ${c}`} style={{ flexGrow: size(v) }} />)}</div>
    <ul>{parts.map(([n, c, v]) => <li key={n}><i className={`dot ${c}`} />{t(n)}<b><Amount v={v} c={cur} /></b></li>)}</ul></section>;
}

// the largest open points of every company, each one opens its own list
function First({ rows, cur, channel }: { rows: Row[]; cur: string; channel?: string }) {
  const [whole, open] = useState(false), all = rows.flatMap((r) => [
    { r, c: "bad", what: "May never arrive", n: r.lost.n, v: r.lost.amount, to: `runs/${r.run}/differences${query({ kind: "potential leakage", channel })}` },
    ...(channel ? [] : [{ r, c: "warn", what: "Charged too much", n: r.overcharge.n, v: r.overcharge.amount, to: `runs/${r.run}/fees${query({ kind: "proposed overcharge" })}` },
      { r, c: "hint", what: "Suggested, needs an answer", n: r.deposits.waits_n, v: r.deposits.waits, to: `runs/${r.run}/deposits${query({ state: "suggested" })}` }]),
  ]).filter((x) => x.n > 0).sort((a, b) => size(b.v) - size(a.v)), shown = whole ? all : all.slice(0, 5);
  return <section className="card first"><h3>{t("Look at these first")}</h3>{!all.length ? <p className="soft">{t("Nothing needs an answer.")}</p> : <ol>{shown.map((x) => <li key={x.r.id + x.what}><a href={`#/${x.to}`}><span><b><i className={`dot ${x.c}`} />{t(x.what)}</b><small><Said>{x.r.name}</Said>, {count(x.n)} {t("items to follow")}</small></span><Amount v={x.v} c={cur} /></a></li>)}</ol>}
    {all.length > 5 && <button className="link" onClick={() => open(!whole)}>{whole ? t("Show fewer") : <>{t("Show all")} ({count(all.length)})</>}</button>}</section>;
}

function Group({ q, pick }: { q: Record<string, string>; pick: ReactNode }) {
  const days = { date_from: q.from, date_to: q.to }, { data: g, error } = useLoad<Row>(`group${query({ ...days, channel: q.channel })}`);
  const to = (more: Record<string, string>) => go(query({ from: q.from, to: q.to, cur: q.cur, channel: q.channel, view: q.view, ...more }));
  if (!g) return <><div className="line">{pick}</div><Wait error={error} /></>;
  const b = g.currencies.find((x: Row) => x.currency === q.cur) ?? g.currencies[0], sold = !!q.channel, sum = q.view === "sum";
  const from = (r: Row) => <><Said>{r.name ?? t("Not known")}</Said> <small className="of"><Said>{r.company}</Said></small></>, most = b && Math.max(...b.companies.map((r: Row) => size(sold ? r.sales.total : r.deposits.total)), 1);
  return <><div className="line">{pick}<Pick name="Period" none="The last run of each company" value={q.from && `${q.from} ${q.to}`} options={g.periods.map((p: Row) => [`${p.date_from} ${p.date_to}`, `${p.date_from} – ${p.date_to} (${count(p.companies)})`])} set={(v) => { const [a = "", z = ""] = v.split(" "); to({ from: a, to: z, channel: "" }); }} />
    {b && <>{g.currencies.length > 1 && <Pick name="Currency" value={b.currency} options={g.currencies.map((x: Row) => [x.currency, x.currency])} set={(v) => to({ cur: v, channel: "" })} />}{(b.channels.length > 1 || sold) && <Pick name="Channel" none="All" value={q.channel} options={b.channels.map((x: Row) => [x.id, x.name ?? t("Not known")])} set={(v) => to({ channel: v })} />}
    <span className="acts"><a className="button" href={`/api/group.xlsx${query({ ...days, channel: q.channel })}`} download>{t("This view in Excel")}</a><button onClick={() => print()}>{t("Print or PDF")}</button></span></>}</div>
    {g.mixed && <Note>{t("The last runs of the companies cover different days. Choose a period to compare the same days.")}</Note>}
    {g.limited && <p className="soft">{t("Only the companies that you may see are added here.")}</p>}
    {g.without.length > 0 && <p className="soft">{t("Not in these figures, because there is no finished run")}: {g.without.map((x: Row, i: number) => <span key={x.id}>{i > 0 && ", "}<Said>{x.name}</Said></span>)}</p>}
    {!b ? <p className="empty">{t("Nothing here.")}</p> : <>
      <div className="tiles"><Tile name="Sales" note={<SalesNote b={b} />}><Amount v={b.sales.total} c={b.currency} /></Tile><Tile name="Match rate" note={t("of the sales were found at the provider")}><Pct v={b.sales.rate} /></Tile>
        {!sold && <><Tile name="Arrived in the bank" note={<><Pct v={b.deposits.rate} /> {t("of the deposits")}</>}><Amount v={b.deposits.matched} c={b.currency} /></Tile></>}
        <Tile name="May never arrive" bad={b.lost.n > 0} note={<>{count(b.lost.n)} {t("items to follow")}</>}><Amount v={b.lost.amount} c={b.currency} /></Tile>
        {!sold && <><Tile name="Fees and VAT" note={<>{b.fees.rate !== null && <><Pct v={b.fees.rate} /> {t("of the sales, before VAT")}</>}</>}><Amount v={fromMills(mills(b.fees.fee) + mills(b.fees.vat))} c={b.currency} /></Tile><Tile name="Charged too much" bad={b.overcharge.n > 0} note={<OverNote o={b.overcharge} />}><Over o={b.overcharge} c={b.currency} /></Tile></>}</div>
      {sold && <p className="soft">{t("Deposits and fees are not shown here. One deposit holds the sales of many branches and channels, so they are known only for the whole company.")}</p>}
      <div className="two">{!sold && <Where d={b.deposits} cur={b.currency} />}<First rows={b.companies} cur={b.currency} channel={q.channel} /></div>
      {b.days.length > 0 && <section className="card"><header><h3>{t(sold ? "Sales by day" : "Sales and money arrived")}</h3><span className="switch"><button aria-pressed={!sum} onClick={() => to({ view: "" })}>{t("Each day")}</button><button aria-pressed={sum} onClick={() => to({ view: "sum" })}>{t("So far")}</button></span></header>
        <Both days={b.days} cur={b.currency} sum={sum} sold={sold} />
        <details><summary>{t("The same as a table")}</summary><Table label={t("By day")} rows={b.days.map((x: Row) => ({ ...x, id: x.day }))} cols={[{ h: t("Date"), c: (x) => <span dir="ltr">{x.day}</span> }, { h: t("Sales"), num: true, c: (x) => <Amount v={x.sales} /> }, { h: t("Sales so far"), num: true, c: (x) => <Amount v={x.sales_so_far} /> }, ...(sold ? [] : [{ h: t("Arrived in the bank"), num: true, c: (x: Row) => <Amount v={x.arrived} /> }, { h: t("Arrived so far"), num: true, c: (x: Row) => <Amount v={x.arrived_so_far} /> }])]} /></details></section>}
      <section className="card split"><h3>{t("Companies")}</h3><table><thead><tr><th>{t("Company")}</th><th className="num">{t("Sales")}</th><th className="num">{t("Match rate")}</th>{!sold && <><th className="num">{t("Arrived in the bank")}</th><th className="num">{t("Still on its way")}</th></>}<th className="num">{t("May never arrive")}</th>{!sold && <><th className="num">{t("Fee rate")}</th><th className="num">{t("Charged too much")}</th></>}</tr></thead><tbody>
        {b.companies.map((r: Row) => { const d = sold ? r.sales : r.deposits; return <tr key={r.id}><td><a href={`#/${query({ company: r.id, run: r.run, cur: b.currency, channel: q.channel })}`}><Said>{r.name}</Said></a> <small className="days-of" dir="ltr">{r.date_from} – {r.date_to}</small><div className="mini" aria-hidden="true">{PARTS.map(([k, c]) => size(d[k]) > 0 && <i key={k} className={`c-${c}`} style={{ width: `${(100 * size(d[k])) / most}%` }} />)}</div></td>
          <td className="num"><a href={`#/runs/${r.run}`}><Amount v={r.sales.total} /></a></td><td className="num"><Pct v={r.sales.rate} /></td>{!sold && <><td className="num"><a href={`#/runs/${r.run}/deposits${query({ state: "matched" })}`}><Amount v={r.deposits.matched} /></a></td><td className="num"><a href={`#/runs/${r.run}/deposits${query({ state: "timing difference" })}`}><Amount v={r.deposits.later} /></a></td></>}
          <td className="num"><a className={r.lost.n ? "minus" : ""} href={`#/runs/${r.run}/differences${query({ kind: "potential leakage", channel: q.channel })}`}><Amount v={r.lost.amount} /></a></td>{!sold && <><td className="num"><a href={`#/runs/${r.run}/fees`}><Pct v={r.fees.rate} /></a></td><td className="num"><a className={r.overcharge.n ? "minus" : ""} href={`#/runs/${r.run}/fees${query({ kind: "proposed overcharge" })}`}><Over o={r.overcharge} /></a></td></>}</tr>; })}</tbody></table><small>{b.currency}</small></section>
      <div className="two">{(b.channels.length > 1 || b.channels[0]?.name) && <Split title="Channels" rows={b.channels} cur={b.currency} to={(r) => query({ from: q.from, to: q.to, cur: q.cur, view: q.view, channel: r.id })} />}
        <Split title="Branches" rows={b.branches} name={from} cur={b.currency} to={(r) => `runs/${r.run}/differences${query({ branch: r.own, channel: q.channel, side: "pos", kind: "all" })}`} />
        {!sold && <><Split title="Card providers and gateways" rows={b.providers} name={from} cur={b.currency} last={["Fee rate", (r) => <Pct v={r.fee_rate} />]} to={(r) => `runs/${r.run}/deposits${query({ provider: r.own })}`} />
        <Split title="Bank accounts" rows={b.accounts} name={from} cur={b.currency} last={["Other money", (r) => <Amount v={r.other} />]} to={(r) => `runs/${r.run}/differences${query({ side: "bank", kind: "all" })}`} /></>}</div></>}</>;
}

function Ledger({ company }: { company: string }) {
  const { data } = useLoad<Row[]>(`account-checks${query({ entity: company })}`), seen = new Set<string>();
  const rows = (data ?? []).filter((r) => !seen.has(r.ledger_account_id) && seen.add(r.ledger_account_id));
  if (!rows.length) return null;
  return <section><header className="sub"><h2>{t("Accounts in the ledger")}</h2><a href={`#/books/accounts${query({ company })}`}>{t("All accounts")}</a></header><Table label={t("Accounts in the ledger")} rows={rows} cols={[{ h: t("Account"), c: (r) => <a href={`#/books/accounts/${r.id}`}><Said>{r.code} {r.name}</Said></a> }, { h: t("Balance in the ledger"), num: true, c: (r) => <Amount v={r.totals.closing.ledger} c={r.currency} /> }, { h: t("Sales not collected yet"), num: true, c: (r) => <Amount v={r.totals.waiting.amount} c={r.currency} /> }, { h: t("Difference"), num: true, c: (r) => <Amount signed v={r.totals.difference} c={r.currency} /> }, { h: t("State"), c: (r) => <Tag s={proofOf(r.totals)} /> }]} /></section>;
}
