import { useRef, useState } from "react";
import { type Row, count, query, upload } from "./api";
import { t } from "./i18n";
import { Amount, Note, Record, Said, Table, Tag } from "./ui";
import { useContext } from "react";

const LOOK: Record<string, string> = { you_open: "hint", you_open_maybe: "hint", you_closed: "bad", amount: "warn", not_here: "off", not_there: "off", same: "ok" };
const ASK: [string, string][] = [["reference", "Reference"], ["amount", "Amount"], ["found", "Found amount (bank or card file)"]];

// A person's own workbook beside this run. It is read, compared and forgotten.
export function Compare({ run }: { run: string }) {
  const [file, keep] = useState<File>(), [r, set] = useState<Row>(), [error, fail] = useState(""), [busy, work] = useState(false), [use, choose] = useState<Row>({}), box = useRef<HTMLInputElement>(null), record = useContext(Record);
  const heads = (sheet?: string, columns?: Row): Record_ => ({ ...(sheet ? { "X-Sheets": encodeURIComponent(JSON.stringify([sheet])) } : {}), ...(columns ? { "X-Columns": encodeURIComponent(JSON.stringify(columns)) } : {}) });
  const go = async (f: File, sheet?: string, columns?: Row) => {
    keep(f); work(true); fail("");
    try { const x = await upload(`compare${query({ run })}`, f, heads(sheet, columns)); set(x); choose(x.use); } catch (e: any) { fail(e.message); if (!sheet) set(undefined); }
    work(false);
  };
  const save = async () => {
    const a = await fetch(`/api/compare.xlsx${query({ run })}`, { method: "POST", headers: { "Content-Type": "application/octet-stream", ...heads(r!.sheet, r!.use) }, body: file });
    if (!a.ok) return fail((await a.json().catch(() => ({}))).detail ?? "The program did not answer");
    const url = URL.createObjectURL(await a.blob()), l = document.createElement("a"); l.href = url; l.download = "Compared with my workbook.xlsx"; l.click(); setTimeout(() => URL.revokeObjectURL(url), 10000);
  };
  const changed = r && ASK.some(([k]) => (use[k] ?? null) !== (r.use[k] ?? null)), same = r?.groups?.find((g: Row) => g.kind === "same"), other = r?.groups?.filter((g: Row) => g.kind !== "same") ?? [];
  return <><p>{t("Add the workbook in which you did this reconciliation by hand. The program puts your answer beside its own, and shows only where the two differ. The file is not saved.")}</p>
    <div className="drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files[0]) go(e.dataTransfer.files[0]); }}><input ref={box} type="file" className="hide" tabIndex={-1} aria-label={t("My workbook")} accept=".xlsx,.csv,.txt" onChange={(e) => { if (e.target.files?.[0]) go(e.target.files[0]); e.target.value = ""; }} /><button className={r ? "" : "go"} disabled={busy} onClick={() => box.current?.click()}>{busy ? t("Comparing") : t("Choose my workbook")}</button> <span>{file ? <Said>{file.name}</Said> : t("or drop it here")}</span></div>
    {error && <Note kind="bad"><Said>{t(error)}</Said></Note>}
    {r && <>{!r.groups && <Note kind="bad">{t("The program could not see which column is the reference and which is the amount. Choose them, then compare again.")}</Note>}
      <details open={!r.groups}><summary>{t("What was compared")}: <Said>{r.sheet}</Said></summary><div className="grid">{r.sheets.length > 1 && <label><span>{t("Sheet")}</span><select disabled={busy} value={r.sheet} onChange={(e) => go(file!, e.target.value)}>{r.sheets.map((s: string) => <option key={s}>{s}</option>)}</select></label>}
        {ASK.map(([k, name]) => <label key={k}><span>{t(name)}{k === "found" && <em> {t("optional")}</em>}</span><select disabled={busy} value={use[k] ?? ""} onChange={(e) => choose({ ...use, [k]: e.target.value || null })}><option value="">{t("Not in the file")}</option>{r.columns.map((c: string) => <option key={c}>{c}</option>)}</select></label>)}</div>
        <button className={changed ? "go" : ""} disabled={busy || !changed} onClick={() => go(file!, r.sheet, use)}>{t("Compare again")}</button></details>
      {r.groups && <><div className="tiles"><div className="tile"><span className="what">{t("The two agree")}</span><b>{count(same?.n ?? 0)}</b><small><Amount v={same?.yours ?? 0} c={r.currency} /></small></div><div className="tile"><span className="what">{t("To look at")}</span><b className={other.length ? "bad" : ""}>{count(other.reduce((n: number, g: Row) => n + g.n, 0))}</b><small>{t("items")}</small></div>
        <div className="tile"><span className="what">{t("Copied, not looked up")}</span><b className={r.typed ? "bad" : ""}>{r.typed_checked ? count(r.typed) : "–"}</b><small>{r.typed_checked ? <Amount v={r.typed_amount} c={r.currency} /> : t("Not checked in this file")}</small></div></div>
        {r.typed > 0 && <Note>{count(r.typed)} {t("rows say that the money was found, but their formula only copies the amount from the same row. Of these, the program found no money for")} {count(r.typed_bad)}.</Note>}
        <p className="acts start"><button onClick={save}>{t("All lines in Excel")}</button></p>
        {!other.length && <Note>{t("Your sheet and the program agree on every line.")}</Note>}
        {other.map((g: Row) => <details key={g.kind} className="list"><summary><i className={`dot ${LOOK[g.kind]}`} />{t(g.title)} <span className="n">{count(g.n)}</span> <Amount v={g.ours !== "0" && g.kind !== "not_here" ? g.ours : g.yours} c={r.currency} /></summary>
          <Table label={t(g.title)} rows={g.lines.map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("Reference"), c: (x) => (x.txn ? <button className="link" onClick={() => record(x.txn)}><Said>{x.reference}</Said></button> : <Said>{x.reference}</Said>) }, { h: t("Your rows"), c: (x) => <span dir="ltr">{x.rows.join(", ")}</span> }, { h: t("In your sheet"), num: true, c: (x) => <Amount v={x.yours} /> }, { h: t("Found in your sheet"), num: true, c: (x) => <><Amount v={x.found} />{x.typed && <small className="minus"> {t("copied")}</small>}</> }, { h: t("In the program"), num: true, c: (x) => <Amount v={x.ours} /> }, { h: t("Result in the program"), c: (x) => x.state && <Tag s={x.state} /> }]} />
          {g.n > g.lines.length && <p className="soft">{t("The largest 100 are shown. The Excel file has them all.")}</p>}</details>)}</>}</>}</>;
}
type Record_ = { [k: string]: string };
