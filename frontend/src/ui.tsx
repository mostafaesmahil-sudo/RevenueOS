import { createContext, type FormEvent, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { type Row, get, localTime, money, query, useLoad } from "./api";
import { t } from "./i18n";

// ---------------------------------------------------------------- who and where
export type Me = { id: string; name: string; email: string; role: string; may: string[]; must_change: boolean; ai: "off" | "local" | "any" };
export const Who = createContext<Me>(null as any);
export const useMe = () => useContext(Who);
export const useMay = (what: string) => useMe().may.includes(what);
export function useHash() {
  const [h, set] = useState(location.hash);
  useEffect(() => { const f = () => set(location.hash); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  const [path, q = ""] = h.replace(/^#\/?/, "").split("?");
  return { parts: path.split("/").filter(Boolean), q: Object.fromEntries(new URLSearchParams(q)) as Record<string, string> };
}
export const go = (to: string) => { location.hash = `/${to}`; };

// ---------------------------------------------------------------- states always carry their words, never a colour alone
const TONE: Record<string, string> = {
  matched: "ok", approved: "ok", accepted: "ok", finished: "ok", closed: "ok", reviewed: "ok", "as agreed": "ok", "within tolerance": "ok", suggested: "hint", waiting: "hint", "waiting for approval": "hint", investigating: "hint", new: "hint", resolved: "hint", warned: "warn",
  "timing difference": "time", "unresolved variance": "warn", undercharge: "warn", "VAT difference": "warn", "cannot assess": "time", ignored: "time", "potential leakage": "bad", "proposed overcharge": "bad", "confirmed overcharge": "bad", rejected: "bad", refused: "bad", failed: "bad", high: "bad", "not complete": "warn", "nothing new": "off",
  proved: "ok", explained: "ok", ready: "ok", saved: "ok", open: "bad", differs: "bad", missing: "bad", "look at this": "warn", "needs a source": "warn", "needs its columns": "warn", reading: "hint", saving: "hint", "fee to book": "warn", "deposit to book": "warn", "not in the ledger": "bad", "not on the statement": "warn",
  "confirmed loss": "loss", "not card money": "off", "no file for these days": "off", "paid in another currency": "fx", "outside the period": "off", "taken back": "off", low: "off", normal: "off", "explained variance": "ok",
};
export const tone = (s: string) => TONE[s] ?? "off";
export const Tag = ({ s }: { s: string }) => <span className={`tag ${tone(s)}`}>{t(s)}</span>;
export const Amount = ({ v, c, signed }: { v: any; c?: string; signed?: boolean }) => <span className={`num ${signed && String(v).startsWith("-") ? "minus" : ""}`} dir="ltr">{money(v, c)}{c && v !== null && v !== undefined ? <small> {c}</small> : null}</span>;
export const Said = ({ children }: { children: ReactNode }) => <span dir="auto">{children}</span>; // sentences and text from files keep their own direction

// ---------------------------------------------------------------- page parts
export function Page({ title, lead, side, children }: { title: ReactNode; lead?: ReactNode; side?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = `${typeof title === "string" ? title : "RevenueOS"} | RevenueOS`; }, [title]);
  return <main id="main" tabIndex={-1}><header className="top"><div><h1>{title}</h1>{lead && <p>{lead}</p>}</div>{side && <div className="acts">{side}</div>}</header>{children}</main>;
}
export const Note = ({ kind = "info", children }: { kind?: string; children: ReactNode }) => <div className={`note ${kind}`} role={kind === "bad" ? "alert" : "status"}>{children}</div>;
export const Empty = ({ children }: { children: ReactNode }) => <p className="empty">{children}</p>;
export const Wait = ({ error }: { error?: string }) => (error ? <Note kind="bad">{t(error)}</Note> : <p className="empty" role="status">{t("Loading")}</p>);
export const Tabs = ({ items, at }: { items: [string, string, number?][]; at: string }) => <nav className="tabs">{items.map(([to, name, n]) => <a key={to} href={`#/${to}`} aria-current={to === at ? "page" : undefined}>{name}{n !== undefined && <span className="n">{n}</span>}</a>)}</nav>;
export const Facts = ({ of }: { of: [string, ReactNode][] }) => <dl className="facts">{of.filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;

export type Col = { h: string; c: (r: Row) => ReactNode; num?: boolean; wide?: boolean };
export function Table({ cols, rows, pick, picked, label }: { cols: Col[]; rows: Row[]; pick?: (r: Row) => void; picked?: Set<any>; label: string }) {
  return <div className="scroll" tabIndex={0} role="region" aria-label={label}><table><thead><tr>{pick && <th><span className="hide">{t("Choose")}</span></th>}{cols.map((c) => <th key={c.h} className={c.num ? "num" : ""}>{c.h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={r.id ?? i} className={picked?.has(r.id) ? "on" : ""}>{pick && <td><input type="checkbox" aria-label={`${t("Choose")} ${r.name ?? r.sentence ?? ""}`} checked={picked!.has(r.id)} onChange={() => pick(r)} /></td>}{cols.map((c) => <td key={c.h} className={`${c.num ? "num" : ""} ${c.wide ? "wide" : ""}`}>{c.c(r)}</td>)}</tr>)}</tbody></table></div>;
}
// lists come 200 at a time
export function Pages({ path, q = {}, cols, empty, label, pick, picked, onRows }: { path: string; q?: Record<string, any>; cols: Col[]; empty: string; label: string; pick?: (r: Row) => void; picked?: Set<any>; onRows?: (r: Row[]) => void }) {
  const url = path + query(q);
  const first = useLoad<Row[]>(url);
  const [more, set] = useState<{ url: string; rows: Row[]; end: boolean }>({ url, rows: [], end: false });
  const [error, fail] = useState("");
  useEffect(() => { set({ url, rows: [], end: false }); if (first.data) onRows?.(first.data); }, [url, first.data]);
  if (!first.data) return <Wait error={first.error} />;
  const extra = more.url === url ? more.rows : [], rows = [...first.data, ...extra], done = more.end || first.data.length < 200;
  if (!rows.length) return <Empty>{empty}</Empty>;
  const next = () => get(path + query({ ...q, after: rows[rows.length - 1].id })).then((r: Row[]) => { set({ url, rows: [...extra, ...r], end: r.length < 200 }); onRows?.([...rows, ...r]); }, (e) => fail(e.message));
  return <><Table cols={cols} rows={rows} pick={pick} picked={picked} label={label} />{error && <Note kind="bad">{t(error)}</Note>}<p className="more">{t("Shown")}: <b className="num">{rows.length}</b> {!done && <button onClick={next}>{t("Show more")}</button>}</p></>;
}

// ---------------------------------------------------------------- one company for every page, until another one is chosen
const kept = () => { try { return sessionStorage.getItem("revenueos-company") ?? ""; } catch { return ""; } };
export const keepCompany = (id: string) => { try { sessionStorage.setItem("revenueos-company", id); } catch { /* private window */ } dispatchEvent(new CustomEvent("company", { detail: id })); };
export function useCompany(q: Record<string, string>) {
  const { data } = useLoad<Row[]>("entities"), [want, set] = useState(q.company ?? kept() ?? ""), one = data?.find((x) => x.id === want);
  useEffect(() => { const f = (e: Event) => set((e as CustomEvent).detail); addEventListener("company", f); return () => removeEventListener("company", f); }, []);
  useEffect(() => { if (q.company !== undefined) keepCompany(q.company); }, [q.company]);
  return { all: data ?? [], id: one?.id as string | undefined };
}
export const Company = ({ c, set }: { c: { all: Row[]; id?: string }; set: (id: string) => void }) => c.all.length < 2 ? null : <label className="small"><span>{t("Company")}</span><select value={c.id ?? ""} onChange={(e) => { keepCompany(e.target.value); set(e.target.value); }}><option value="">{t("All companies")}</option>{c.all.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>;

// ---------------------------------------------------------------- windows and forms
export function Window({ title, close, children, wide }: { title: ReactNode; close: () => void; children: ReactNode; wide?: boolean }) {
  const d = useRef<HTMLDialogElement>(null);
  useEffect(() => { const x = d.current!; if (!x.open) x.showModal(); return () => x.close(); }, []);
  return <dialog ref={d} className={wide ? "wide" : ""} onCancel={(e) => { e.preventDefault(); close(); }} aria-label={typeof title === "string" ? title : undefined}><header><h2>{title}</h2><button className="plain" onClick={close}>{t("Close")}</button></header><div className="body">{children}</div></dialog>;
}
export type F = { name: string; label: string; type?: string; options?: [string, string][]; need?: boolean; hint?: string; value?: any; step?: string };
export function Form({ fields, submit, act, extra, danger }: { fields: F[]; submit: (v: Row) => Promise<any>; act: string; extra?: ReactNode; danger?: boolean }) {
  const [error, fail] = useState(""), [busy, set] = useState(false);
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const v: Row = {};
    for (const [k, x] of new FormData(e.currentTarget)) if (x !== "") v[k] = x;
    set(true); fail("");
    try { await submit(v); } catch (x: any) { fail(x.message); } finally { set(false); }
  };
  return <form onSubmit={send}>{fields.map((f) => <label key={f.name}><span>{f.label}{!f.need && <em> {t("optional")}</em>}</span>
    {f.options ? <select name={f.name} required={f.need} defaultValue={f.value ?? ""}>{!(f.need && f.options.length === 1) && <option value="">{t("Choose")}</option>}{f.options.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select>
      : f.type === "long" ? <textarea name={f.name} required={f.need} defaultValue={f.value} rows={3} dir="auto" />
        : <input name={f.name} type={f.type === "current" ? "password" : f.type ?? "text"} required={f.need} defaultValue={f.value} step={f.step} dir={f.type ? undefined : "auto"} autoComplete={f.type === "password" ? "new-password" : f.type === "current" ? "current-password" : "off"} />}
    {f.hint && <small>{f.hint}</small>}</label>)}{extra}{error && <Note kind="bad">{t(error)}</Note>}<button className={danger ? "go bad" : "go"} disabled={busy}>{busy ? t("Working") : act}</button></form>;
}
export function Act({ children, run, kind = "", disabled }: { children: ReactNode; run: () => Promise<any> | void; kind?: string; disabled?: boolean }) {
  const [busy, set] = useState(false), [error, fail] = useState("");
  return <span className="act"><button className={kind} disabled={busy || disabled} onClick={async () => { set(true); fail(""); try { await run(); } catch (e: any) { fail(e.message); } finally { set(false); } }}>{busy ? t("Working") : children}</button>{error && <Note kind="bad">{t(error)}</Note>}</span>;
}

// ---------------------------------------------------------------- the original row behind any record
export const Record = createContext<(id: number) => void>(() => {});
export function From({ r }: { r: Row }) {
  const open = useContext(Record), s = r.source?.[0];
  if (!r.txn_id && !s) return null;
  return <button className="link" onClick={() => open(r.txn_id ?? r.id)}>{s ? <><Said>{s.file}</Said>, {t("row")} {s.row}</> : t("Original row")}</button>;
}
export function RecordWindow({ id, close }: { id: number; close: () => void }) {
  const { data: r, error } = useLoad<Row>(`records/${id}`);
  const part = (k: string) => r?.parts.find((p: Row) => p.kind === k)?.amount;
  return <Window title={t("Record")} close={close} wide>{!r ? <Wait error={error} /> : <>
    <Facts of={[[t("Source"), t({ pos: "Sales system", provider: "Card provider", bank: "Bank statement" }[r.side as string] ?? r.side)], [t("Kind"), t(r.kind)], [t("Date"), <span dir="ltr">{r.date} {r.time ?? ""}</span>], [t("Amount"), <Amount v={r.amount} c={r.currency} />], [t("Fee"), part("fee") && <Amount v={part("fee")} c={r.currency} />], [t("VAT on fee"), part("vat_on_fee") && <Amount v={part("vat_on_fee")} c={r.currency} />], [t("Reference"), r.reference], [t("Settlement date"), r.posting_date], [t("Provider"), r.provider], [t("Branch"), r.branch], [t("Bank account"), r.account], [t("Terminal"), r.terminal_code], [t("Batch"), r.batch_code], [t("Card"), r.scheme], [t("Description"), r.description && <Said>{r.description}</Said>]]} />
    {r.rows.map((x: Row, i: number) => <section key={i}><h3>{t("The row as it is in the file")}</h3><p className="soft"><Said>{x.file}</Said>{x.sheet && <>, {x.sheet}</>}, {t("row")} {x.row}. {t("Imported by")} {x.imported_by}, <span dir="ltr">{localTime(x.imported_at)}</span></p>
      <div className="scroll"><table className="cells"><tbody>{Object.entries(x.cells).map(([k, v]) => <tr key={k}><th scope="row"><Said>{k}</Said></th><td><Said>{String(v ?? "")}</Said></td></tr>)}</tbody></table></div></section>)}</>}</Window>;
}
