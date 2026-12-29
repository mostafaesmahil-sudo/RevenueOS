import { useRef, useState } from "react";
import { type Row, count, localTime, post, query, upload, useLoad } from "./api";
import { t } from "./i18n";
import { Bring } from "./systems";
import { Amount, Company, Empty, Facts, Form, Note, Page, Pages, Said, Table, Tag, Wait, Window, go, useCompany, useMay } from "./ui";

export const FIELDS: Record<string, [string, string, boolean?][]> = {
  pos: [["date", "Date", true], ["amount", "Amount", true], ["reference", "Reference"], ["branch", "Branch"], ["method", "Payment method"], ["card", "Card"], ["terminal", "Terminal"], ["time", "Time"], ["auth", "Approval code"], ["currency", "Currency"], ["type", "Kind"], ["state", "State"], ["channel", "Channel"]],
  provider: [["date", "Date", true], ["amount", "Amount", true], ["posting", "Settlement date"], ["reference", "Reference"], ["fee", "Fee"], ["vat", "VAT on fee"], ["net", "Net amount"], ["card", "Card"], ["terminal", "Terminal"], ["merchant", "Merchant number"], ["batch", "Batch"], ["time", "Time"], ["auth", "Approval code"], ["currency", "Currency"], ["type", "Kind"], ["state", "State"]],
  bank: [["date", "Date", true], ["credit", "Money in"], ["debit", "Money out"], ["amount", "Amount"], ["balance", "Balance"], ["reference", "Reference"], ["currency", "Currency"]],
  ledger: [["date", "Date", true], ["account", "Account"], ["debit", "Debit"], ["credit", "Credit"], ["amount", "Amount"], ["document", "Document number"], ["reference", "Reference"], ["description", "Description"], ["currency", "Currency"]],
};
const ASKS: [string, string, string, string, string?][] = [["day_first", "Order of the date", "Day first", "Month first"], ["decimal_comma", "A comma in an amount", "Cents come after it: 12,50", "It separates thousands: 1,250"], ["fee_includes_vat", "The fee column", "Holds the fee and its VAT", "Holds the fee only", "provider"]];
export const KIND: Record<string, string> = { pos: "Sales system", provider: "Card provider", bank: "Bank statement", ledger: "General ledger" };

export function Files({ q }: { q: Record<string, string> }) {
  const { data: all, error, reload } = useLoad<Row[]>("imports"), c = useCompany(q), data = all?.filter((r) => !c.id || r.entity_id === c.id);
  const may = useMay("import.run");
  return <Page title={t("Files")} lead={t("Every file is checked before it is saved, and the original rows are kept as they are.")} side={may && <a className="go" href="#/files/new">{t("Add files")}</a>}>
    <div className="line"><Company c={c} set={(x) => go(`files${query({ company: x })}`)} /></div><Bring company={c.id} saved={reload} />{!data ? <Wait error={error} /> : !data.length ? <Empty>{may ? t("No files yet. Add the sales file, the card provider's file and the bank statement.") : t("No files yet. A preparer adds them.")}</Empty>
      : <Table label={t("Files")} rows={data} cols={[{ h: t("File"), wide: true, c: (r) => <a href={`#/files/${r.id}`}><Said>{r.file}</Said></a> }, { h: t("Source"), c: (r) => r.source ?? t("A file of several companies") }, { h: t("Kind"), c: (r) => t(KIND[r.kind]) }, { h: t("Rows"), num: true, c: (r) => r.shared ? "" : count(r.rows_read) }, { h: t("Not used"), num: true, c: (r) => r.shared ? "" : count((r.rows_rejected ?? 0) + (r.rows_ignored ?? 0)) }, { h: t("State"), c: (r) => <Tag s={r.status} /> }, { h: t("Added"), c: (r) => <><span dir="ltr">{localTime(r.created_at)}</span>, <bdi>{r.by}</bdi></> }]} />}
  </Page>;
}

function Result({ r }: { r: Row }) {
  const n = r.rows ?? {}, all = Object.entries(r.totals ?? {}).map(([id, v]: [string, any]) => ({ id, ...v }));
  return <><Facts of={Object.entries(n).map(([k, v]) => [t(k), typeof v === "number" ? count(v) : String(v)] as [string, string])} />
    {all.length > 0 && <Table label={t("Control totals")} rows={all} cols={[{ h: t("Currency"), c: (x) => (x.id === "unknown" ? t("Not known") : x.id) }, ...["read", "accepted", "rejected", "ignored"].map((k) => ({ h: t(k), num: true, c: (x: Row) => <Amount v={x[k]} c={x.id === "unknown" ? undefined : x.id} /> }))]} />}
    {r.reasons?.length > 0 && <><h3>{t("What was noticed")}</h3><Table label={t("What was noticed")} rows={r.reasons.map((x: Row) => ({ ...x, id: x.code }))} cols={[{ h: t("Reason"), wide: true, c: (x) => <Said>{t(x.text)}</Said> }, { h: t("Rows"), num: true, c: (x) => count(x.rows) }]} /></>}
    {Array.isArray(r.notes) && r.notes.length > 0 && <Note>{r.notes.map((x: any, i: number) => <p key={i}><Said>{typeof x === "string" ? x : x.text ?? JSON.stringify(x)}</Said></p>)}</Note>}</>;
}

type Item = { n: number; file: File; sheets?: string[]; fresh?: Row; source?: Row; offers?: Row[]; seen?: Row; error?: string; busy?: string; saved?: string; map: Record<string, string | null>; more: Row; changed?: boolean; stale?: boolean };
let last = 0;
// Several files at once. Each one is read, its source is recognised, and it is checked. Nothing is kept until Save.
export function NewFile() {
  const sources = useLoad<Row[]>("sources"), may = useMay("source.add"), [items, set] = useState<Item[]>([]), box = useRef<HTMLInputElement>(null), [busy, work] = useState(false);
  const put = (n: number, x: Partial<Item>) => set((l) => l.map((y) => (y.n === n ? { ...y, ...x } : y)));
  const part = (x: Item): Record<string, string> => (x.sheets ? { "X-Sheets": encodeURIComponent(JSON.stringify(x.sheets)) } : {});
  const head = (x: Item): Record<string, string> => ({ ...part(x), ...(x.changed ? { "X-Mapping": encodeURIComponent(JSON.stringify({ columns: x.map, ...x.more })) } : {}) });
  const check = async (x: Item, source: Row) => {
    x = { ...x, source };
    put(x.n, { source, map: x.map, more: x.more, changed: x.changed, busy: "check", error: undefined, seen: undefined });
    try { const seen = await upload(`imports/preview${query({ source: source.id })}`, x.file, head(x)); put(x.n, { seen, map: seen.mapping?.columns ?? {}, more: seen.mapping?.title_row ? { ...x.more, title_row: seen.mapping.title_row } : x.more, busy: undefined, stale: false }); } catch (e: any) { put(x.n, { error: e.message, busy: undefined }); }
  };
  const add = async (files: FileList | File[]) => {
    const fresh: Item[] = [...files].map((file) => ({ n: ++last, file, map: {}, more: {}, busy: "look" }));
    set((l) => [...l, ...fresh]);
    const waiting = [...fresh]; // its own list: the screen still reads the first one
    while (waiting.length) {
      const x = waiting.shift()!;
      try {
        const r = await upload("imports/recognise", x.file, part(x));
        if (r.parts?.length) { // one workbook with several files in it: each kind of sheet becomes its own card
          const parts: Item[] = r.parts.map((sheets: string[]) => ({ ...x, n: ++last, sheets }));
          set((l) => l.flatMap((y) => (y.n === x.n ? parts : [y]))); waiting.unshift(...parts); continue;
        }
        put(x.n, { offers: r.sources, fresh: r.sure ? undefined : r.new, busy: undefined });
        const s = r.sure && known.current.find((y) => y.id === r.sources[0].source);
        if (s) await check(x, s);
      } catch (e: any) { put(x.n, { error: e.message, busy: undefined }); }
    }
  };
  const made = async (x: Item, s: Row) => { sources.reload(); set((l) => l.map((y) => (y.n === x.n ? { ...y, fresh: undefined } : y))); await check({ ...x, fresh: undefined }, s); };
  const ready = items.filter((x) => useful(x) && !x.saved && !x.busy), left = items.filter((x) => !x.saved).length;
  const save = async () => {
    work(true);
    for (const x of ready) {
      put(x.n, { busy: "save" });
      try { const r = await upload(`imports${query({ source: x.source!.id })}`, x.file, head(x)); put(x.n, { saved: r.id, busy: undefined }); } catch (e: any) { put(x.n, { error: e.message, busy: undefined, seen: undefined }); }
    }
    work(false);
  };
  const known = useRef<Row[]>([]); if (sources.data) known.current = sources.data;
  if (!sources.data && !items.length) return <Page title={t("Add files")}><Wait error={sources.error} /></Page>;
  const open = known.current.filter((s) => s.active);
  return <Page title={t("Add files")} lead={t("Choose all the files of the period together. The program finds where each one comes from, and shows you what it read. Nothing is saved until you press Save.")} side={<><a href="#/guide">{t("How to do it")}</a><a href="#/files">{t("All files")}</a></>}>
    {!open.length && !may ? <Empty>{t("An administrator must first add a source in Setup.")}</Empty> : <>
      <div className="drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); add(e.dataTransfer.files); }}>
        <input ref={box} type="file" multiple className="hide" tabIndex={-1} aria-label={t("Choose files")} accept=".xlsx,.csv,.txt" onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = ""; }} /><button className={items.length ? "" : "go"} onClick={() => box.current?.click()}>{t("Choose files")}</button> <span>{t("or drop them here. Excel or CSV, up to 100 MB each.")}</span></div>
      {items.map((x) => <One key={x.n} x={x} sources={open} put={(y) => put(x.n, y)} check={(s, fresh, more) => check(more ? { ...x, map: {}, more, changed: true } : fresh ? { ...x, map: {}, more: {}, changed: false } : x, s)} made={(s) => made(x, s)} away={() => set((l) => l.filter((y) => y.n !== x.n))} />)}
      {items.length > 0 && <div className="acts start" aria-live="polite">{left > 0 && <button className="go" disabled={!ready.length || busy} onClick={save}>{busy ? t("Saving") : <>{t("Save the files that are ready")} ({ready.length})</>}</button>}{left === 0 && <><b>{t("All files are saved.")}</b> <a className="button" href="#/runs">{t("Go to reconciliation")}</a></>}</div>}</>}
  </Page>;
}

const useful = (x: Item) => !!x.seen?.ready && !x.stale && (x.seen.rows?.accepted ?? 0) > 0;
// A file that no source knows: its kind and name are filled in already, and one press adds the source with its card provider or bank account.
function NewSource({ x, made }: { x: Item; made: (s: Row) => void }) {
  const { data: firms } = useLoad<Row[]>("entities"), f = x.fresh!, open = (firms ?? []).filter((e) => e.active), last = useCompany({}).id;
  if (!firms) return null;
  if (!open.length) return <Note kind="bad">{t("An administrator must first add a company in Setup.")}</Note>;
  return <section className="fresh"><h4>{t("This file comes from a place the program does not know yet")}</h4><p className="soft">{t("Look at the words below, change them if they are wrong, then add it. Next time the program knows it.")}</p>
    <Form act={t("Add this source")} fields={[{ name: "kind", label: t("What is in the file?"), need: true, value: f.kind, options: Object.entries(KIND).map(([k, n]) => [k, t(n)] as [string, string]) }, { name: "name", label: t("Name, for example the provider or the bank"), need: true, value: f.name }, ...(open.length > 1 ? [{ name: "entity_id", label: t("Company"), need: true, value: open.some((e) => e.id === last) ? last : "", options: open.map((e) => [e.id, e.name] as [string, string]) }] : []), { name: "number", label: t("Account number"), value: f.number, hint: t("Only for a bank statement") }]}
      submit={async (v) => made(await post("imports/source", { entity_id: open[0].id, ...v }))} /></section>;
}

function One({ x, sources, put, check, away, made }: { made: (s: Row) => void; x: Item; sources: Row[]; put: (y: Partial<Item>) => void; check: (s: Row, fresh?: boolean, more?: Row) => void; away: () => void }) {
  const may = useMay("source.add"), seen = x.seen, best = x.offers?.[0], rank = new Map((x.offers ?? []).map((o, i) => [o.source, i])), n = seen?.rows ?? {};
  const state = x.saved ? "saved" : x.busy === "save" ? "saving" : x.busy ? "reading" : x.error ? "refused" : !x.source ? "needs a source" : x.stale ? "check it again" : useful(x) ? "ready" : "needs its columns";
  return <article className="card file"><header><h3><Said>{x.file.name}{x.sheets && ` (${x.sheets.slice(0, 3).join(", ")}${x.sheets.length > 3 ? "…" : ""})`}</Said></h3><Tag s={state} /></header>
    {x.saved ? <p><a href={`#/files/${x.saved}`}>{t("Open this file")}</a></p> : <>
      <div className="line"><label className="small"><span>{t("Where does it come from?")}</span><select value={x.source?.id ?? ""} disabled={!!x.busy} onChange={(e) => { const s = sources.find((y) => y.id === e.target.value); s ? check(s, true) : put({ source: undefined, seen: undefined, map: {}, more: {}, changed: false }); }}><option value="">{t("Choose")}</option>{[...sources].sort((a, b) => (rank.get(a.id) ?? 99) - (rank.get(b.id) ?? 99)).map((s) => <option key={s.id} value={s.id}>{s.name} ({t(KIND[s.kind])})</option>)}</select></label>
        {x.source && best?.source === x.source.id && best!.why && <span className="soft">{t("Chosen because")} {t(best!.why)}</span>}<button className="plain" onClick={away} disabled={!!x.busy}>{t("Leave this file out")}</button></div>
      {!x.source && !x.busy && x.fresh && may && <NewSource x={x} made={made} />}
      {x.error && <Note kind="bad"><Said>{t(x.error)}</Said></Note>}
      {seen && !seen.ready && <Note kind="bad"><Said>{t(seen.problem)}</Said></Note>}
      {seen?.ready && !x.stale && !(n.accepted > 0) && <Note kind="bad">{t("No row of this file can be used. Look at the reasons below, change how it is read, then check it again.")}</Note>}
      {seen?.ready && !x.stale && <p className="sum"><b className="num">{count(n.accepted ?? 0)}</b> {t("rows will be used")}{(n.rejected ?? 0) > 0 && <>, <b className="num">{count(n.rejected)}</b> {t("refused")}</>}{(n.ignored ?? 0) > 0 && <>, <b className="num">{count(n.ignored)}</b> {t("left out")}</>}. {Object.entries(seen.totals ?? {}).map(([c, v]: [string, any]) => <span key={c}>{t("Total")}: <Amount v={v.accepted} c={c === "unknown" ? undefined : c} /> </span>)}</p>}
      {seen && <details open={!useful(x)}><summary>{t("How the columns were read")}{seen.remembered && <em> {t("remembered from last time")}</em>}</summary>{seen.top?.length > 0 && <label className="titles"><span>{t("The row that holds the titles")}</span><select disabled={!!x.busy} value={JSON.stringify(seen.mapping?.title_row ?? null)} onChange={(e) => check(x.source!, false, { ...x.more, title_row: JSON.parse(e.target.value) })}><option value="null">{t("Found by the program")}</option>{seen.top.map((r: Row) => { const at = JSON.stringify([r.sheet, r.row]); return <option key={at} value={at}>{r.row}: {r.cells.filter(Boolean).join(" | ").slice(0, 110)}</option>; })}</select></label>}<div className="grid">{FIELDS[x.source!.kind].map(([k, name, need]) => <label key={k}><span>{t(name)}{!need && <em> {t("optional")}</em>}</span><select value={x.map[k] ?? ""} onChange={(e) => put({ map: { ...x.map, [k]: e.target.value || null }, changed: true, stale: true })}><option value="">{t("Not in the file")}</option>{seen.columns.map((c: string) => <option key={c} value={c}>{c}</option>)}</select></label>)}
        {ASKS.filter(([, , , , kind]) => !kind || kind === x.source!.kind).map(([k, name, yes, no]) => <label key={k}><span>{t(name)}</span><select value={x.more[k] === undefined ? "" : String(x.more[k])} onChange={(e) => { const { [k]: _, ...rest } = x.more; put({ more: e.target.value ? { ...rest, [k]: e.target.value === "true" } : rest, changed: true, stale: true }); }}><option value="">{t("Decide from the file")}</option><option value="true">{t(yes)}</option><option value="false">{t(no)}</option></select></label>)}</div>
        <button className={x.stale ? "go" : ""} disabled={!x.stale || !!x.busy} onClick={() => check(x.source!)}>{t("Check again")}</button></details>}
      {seen?.ready && !x.stale && <details open={!useful(x)}><summary>{t("What was read, in detail")}</summary><Result r={seen} />{seen.examples?.length > 0 && <><h3>{t("Examples of rows that will not be used")}</h3><Table label={t("Examples of rows that will not be used")} rows={seen.examples.map((y: Row, i: number) => ({ ...y, id: i }))} cols={[{ h: t("Row"), num: true, c: (y) => y.row }, { h: t("State"), c: (y) => <Tag s={y.quality} /> }, { h: t("Reason"), wide: true, c: (y) => <Said>{y.reasons.map((r: string) => t(r)).join(". ")}</Said> }, { h: t("Content"), wide: true, c: (y) => <Cells v={y.cells} /> }]} /></>}</details>}</>}
  </article>;
}
const Cells = ({ v }: { v: any }) => <Said>{Object.values(v).filter((x) => x !== null && x !== "").join(" | ")}</Said>;

export function OneFile({ id, q }: { id: string; q: Record<string, string> }) {
  const { data: r, error, reload } = useLoad<Row>(`imports/${id}`), may = useMay("import.run"), [ask, set] = useState(false);
  const at = q.show ?? "rejected";
  if (!r) return <Page title={t("File")}><Wait error={error} /></Page>;
  return <Page title={<Said>{r.file}</Said>} lead={<>{r.source ?? t("A file of several companies")}. {t("Added by")} <bdi>{r.by}</bdi>, <span dir="ltr">{localTime(r.created_at)}</span></>} side={<>{may && !r.shared && r.status === "finished" && <button onClick={() => set(true)}>{t("Take this file back")}</button>}<a href="#/files">{t("All files")}</a></>}>
    {r.status === "taken back" && <Note kind="bad">{t("This file was taken back. Its rows stay here, but no new run counts them.")} <bdi>{r.taken_back_by}</bdi>, <span dir="ltr">{localTime(r.taken_back_at)}</span>. <Said>{r.taken_back_why}</Said></Note>}
    {ask && <Window title={t("Take this file back")} close={() => set(false)}><p>{t("Use this when a file was added by mistake, or read with the wrong columns. Nothing is deleted: earlier runs still show it, and new ones leave it out. The same file can then be added again. Afterwards, start a new run.")}</p><Form danger act={t("Take it back")} fields={[{ name: "reason", label: t("Why?"), type: "long", need: true }]} submit={async (v) => { await post(`imports/${id}/take-back`, v); set(false); reload(); }} /></Window>}
    {r.shared ? <Note>{t("This file also holds rows of companies that you do not work for. You see only the rows of yours, so its totals are not shown.")}</Note> : <><Facts of={[[t("Rows"), count(r.rows_read)], [t("rejected"), count(r.rows_rejected)], [t("ignored"), count(r.rows_ignored)], [t("Blank"), count(r.rows_blank)], [t("State"), <Tag s={r.status} />]]} />
    <Result r={{ totals: r.totals, reasons: r.reasons, notes: r.notes }} /></>}
    <h2>{t("Rows")}</h2><nav className="tabs">{["rejected", "ignored", "warned", "accepted"].map((x) => <a key={x} href={`#/files/${id}?show=${x}`} aria-current={x === at ? "page" : undefined}>{t(x)}</a>)}</nav>
    <Pages key={at} label={t("Rows")} path={`imports/${id}/rows`} q={{ quality: at }} empty={t("No rows here.")} cols={[{ h: t("Row"), num: true, c: (x) => x.row }, { h: t("Reason"), wide: true, c: (x) => <Said>{x.reasons.map((r: string) => t(r)).join(". ")}</Said> }, { h: t("Content"), wide: true, c: (x) => <Cells v={x.cells} /> }]} />
  </Page>;
}
