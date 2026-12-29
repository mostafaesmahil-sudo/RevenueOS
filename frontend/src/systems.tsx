import { useEffect, useState } from "react";
import { type Row, count, localTime, post, useLoad } from "./api";
import { t } from "./i18n";
import { Act, Empty, Facts, type F, Form, Note, Said, Table, Tag, Wait, Window, useMay } from "./ui";
import { FIELDS, KIND } from "./files";

// A sales system or an accounting system that is read directly. Nothing is connected until an administrator adds it, and the files keep working beside it.
const NAME: Record<string, string> = { odoo: "Odoo", netsuite: "NetSuite", web: "Another system" };
const need = (name: string, label: string, more: Partial<F> = {}): F => ({ name, label: t(label), need: true, ...more }), can = (name: string, label: string, more: Partial<F> = {}): F => ({ name, label: t(label), ...more });
const secret = (name: string, label: string, first: boolean): F => ({ name: `key.${name}`, label: t(label), type: "password", need: first, hint: first ? undefined : t("Empty keeps the one that is saved") });
const zone = (s: Row) => can("zone", "Time zone of the shops", { value: s.zone, hint: t("Empty means the time of the company's country. Otherwise write it as Asia/Riyadh") });

function fields(system: string, way: string, kind: string, s: Row, first: boolean): F[] {
  if (system === "odoo") return [need("address", "Address of Odoo", { value: s.address, hint: "https://name.odoo.com" }), ...(way === "old" ? [need("database", "Name of the database", { value: s.database }), need("login", "User", { value: s.login })] : [can("database", "Name of the database", { value: s.database, hint: t("Only when one address holds several databases") })]), secret("key", "Key of the user (API key)", first),
    can("company", "Number of the company in Odoo", { value: s.company, hint: t("Needed only when Odoo holds several companies. The test shows their numbers") }), ...(kind === "pos" ? [need("what", "What to read", { value: s.what || "till", options: [["till", t("Payments at the till")], ["online", t("Payments of the online shop")]] })] : [can("accounts", "Only these accounts", { value: s.accounts, hint: t("Codes with a comma between them. Empty means every account") })]), zone(s)];
  if (system === "netsuite") return [need("account", "Account number of NetSuite", { value: s.account, hint: "1234567, 1234567_SB1" }), ...(way === "m2m" ? [need("client", "Client number (Client ID)", { value: s.client })] : [secret("consumer_key", "Consumer key", first), secret("consumer_secret", "Consumer secret", first), secret("token", "Token ID", first), secret("token_secret", "Token secret", first)]),
    need("subsidiary", "Number of the subsidiary", { value: s.subsidiary, hint: t("Write 0 when NetSuite holds one company only") }), can("accounts", "Only these accounts", { value: s.accounts, hint: t("Codes with a comma between them. Empty means every account") }), can("book", "Number of the accounting book", { value: s.book, hint: t("Empty means the main book") })];
  return [need("address", "Address that gives the records", { value: s.address, hint: "https://name/orders?from={from}&to={to}" }), ...(way === "header" ? [need("header", "Name of the header", { value: s.header, hint: "X-Api-Key" })] : way === "basic" ? [need("login", "User", { value: s.login })] : []), ...(way === "none" ? [] : [secret("key", "Key", first)]),
    can("rows", "Where the list is in the answer", { value: s.rows, hint: t("For example data. Empty when the answer is the list itself") }), can("each", "A list inside each record", { value: s.each, hint: t("For example payments, when one order has several payments") }), can("next", "Where the next page is", { value: s.next, hint: t("For example links.next. Or write {page} in the address") }),
    need("utc", "Times without a zone are", { value: String(!!s.utc), options: [["false", t("the time of the shop")], ["true", "UTC"]] }), need("small", "Amounts are written as", { value: String(!!s.small), options: [["false", "12.50"], ["true", t("1250 for 12.50")]] }), zone(s)];
}
const WAYS: Record<string, [string, string][]> = {
  odoo: [["19", "Odoo 19 or later"], ["old", "Odoo 14 to 18"]],
  netsuite: [["m2m", "With a certificate (OAuth 2.0)"], ["tba", "With a token made before (TBA)"]],
  web: [["bearer", "A key (Bearer)"], ["header", "A key in its own header"], ["basic", "A user and a password"], ["none", "Without a key"]],
};
const HOW: Record<string, string[]> = {
  "odoo19": ["In Odoo, make a user that can only read, and open its preferences.", "Under Account security, make a new API key, and copy it here.", "Odoo gives a key an end. When it ends, make a new one and write it here."],
  "odooold": ["In Odoo, make a user that can only read, and open its preferences.", "Under Account security, make a new API key, and copy it here."],
  "netsuitem2m": ["In NetSuite, make an integration record with Client Credentials and REST Web Services, and copy its client number here.", "Save here. The program makes a certificate: download it, and give it to NetSuite under OAuth 2.0 Client Credentials Setup, with a role that can only read.", "NetSuite shows a certificate number. Write it here, then test."],
  "netsuitetba": ["Only for an integration that already exists. NetSuite does not accept new ones of this kind from version 2027.1."],
  "web": ["Ask the company of your system for the address of its records (API) and a key that can only read.", "Write {from} and {to} where the days belong.", "Save, then press Test: the program shows the fields, and you say what each one is."],
};
const split = (v: Row, system: string, way: string) => {
  const key: Row = {}, settings: Row = { [system === "web" ? "sign" : "way"]: way };
  for (const [k, x] of Object.entries(v)) k.startsWith("key.") ? (key[k.slice(4)] = x) : (settings[k] = k === "utc" || k === "small" ? x === "true" : x);
  return { settings, key };
};

function Settings({ k, sources, done }: { k?: Row; sources: Row[]; done: () => void }) {
  const [source, pick] = useState<Row | undefined>(k ? { id: k.source_id, kind: k.kind } : sources.length === 1 ? sources[0] : undefined), [system, set] = useState<string>(k?.system ?? ""), [way, by] = useState<string>(k ? k.settings.way ?? k.settings.sign : "");
  const first = !k || way !== (k.settings.way ?? k.settings.sign), offers = Object.keys(NAME).filter((x) => x !== "netsuite" || source?.kind === "ledger");
  return <>{!k && <><label><span>{t("Which source does it fill?")}</span><select value={source?.id ?? ""} onChange={(e) => { pick(sources.find((s) => s.id === e.target.value)); set(""); }}><option value="">{t("Choose")}</option>{sources.map((s) => <option key={s.id} value={s.id}>{s.name} ({t(KIND[s.kind])})</option>)}</select></label>
    {source && <label><span>{t("System")}</span><select value={system} onChange={(e) => { set(e.target.value); by(WAYS[e.target.value]?.[0][0] ?? ""); }}><option value="">{t("Choose")}</option>{offers.map((x) => <option key={x} value={x}>{t(NAME[x])}</option>)}</select></label>}</>}
    {system && <label><span>{t(system === "odoo" ? "Version" : "How it knows who is asking")}</span><select value={way} onChange={(e) => by(e.target.value)}>{WAYS[system].map(([v, n]) => <option key={v} value={v}>{t(n)}</option>)}</select></label>}
    {system && <><details><summary>{t("How to prepare it")}</summary><ol>{HOW[system === "web" ? "web" : system + way].map((x) => <li key={x}>{t(x)}</li>)}</ol></details>
      <Form key={system + way} act={t("Save")} fields={[...fields(system, way, source!.kind, k?.settings ?? {}, first), ...(system === "netsuite" && way === "m2m" && k ? [can("certificate_id", "Certificate number that NetSuite shows", { value: k.settings.certificate_id })] : [])]}
        submit={async (v) => { const x = split(v, system, way); if (k) { if (k.system === "web") x.settings.fields = k.settings.fields; await post(`connections/${k.id}`, { settings: x.settings, ...(Object.keys(x.key).length ? { key: x.key } : {}) }); } else await post("connections", { source_id: source!.id, system, ...x }); done(); }} /></>}</>;
}

// The fields of the first records, and what each one is.
function Which({ k, seen, done }: { k: Row; seen: Row; done: () => void }) {
  const old = k.settings.fields ?? {}, say = (f: Row) => `${f.name}${f.value ? `: ${f.value}` : ""}`;
  return !seen.fields.length ? <Note kind="bad">{t("There is no record in the last seven days, so the fields are not known yet. Test again when there are some.")}</Note>
    : <><p>{t("Say which field is which. Only the fields you choose are kept.")}</p><Form act={t("Save the fields")} fields={FIELDS[k.kind].map(([f, label, must]) => ({ name: f, label: t(label), need: must && !(k.kind === "ledger" && f === "amount"), value: old[f], options: seen.fields.map((x: Row) => [x.name, say(x)] as [string, string]) }))} submit={async (v) => { await post(`connections/${k.id}`, { settings: { ...k.settings, certificate: undefined, until: undefined, fields: v } }); done(); }} /></>;
}

const soon = () => new Date(Date.now() + 90 * 864e5).toISOString().slice(0, 10); // a new certificate is offered in the last three months of the old one
const file = (name: string, words: string) => { const a = document.createElement("a"); a.href = `data:application/x-pem-file;charset=utf-8,${encodeURIComponent(words)}`; a.download = name; a.click(); };
export const Pull = ({ p }: { p: Row }) => <><Tag s={p.answer} /> {p.said ? <Said>{t(p.said)}</Said> : p.answer === "saved" ? <a href={`#/files/${p.batch_id}`}>{t("Open this file")}</a> : t("Every record is already here, or there are none.")}{p.theirs && <small className="theirs"><Said>{p.theirs}</Said></small>}</>;
const History = ({ k }: { k: Row }) => k.pulls.length ? <details><summary>{t("Last readings")}</summary><Table label={t("Last readings")} rows={k.pulls} cols={[{ h: t("Days"), c: (p) => <span dir="ltr">{p.date_from} – {p.date_to}</span> }, { h: t("Records"), num: true, c: (p) => count(p.rows_read) }, { h: t("Result"), wide: true, c: (p) => <Pull p={p} /> }, { h: t("When"), c: (p) => <><span dir="ltr">{localTime(p.created_at)}</span>, <bdi>{p.by}</bdi>{p.alone && <> ({t("by itself")})</>}</> }]} /></details> : null;

export function Connections() {
  const c = useLoad<Row[]>("connections"), sources = useLoad<Row[]>("sources"), [ask, set] = useState<Row | "new">(), [seen, show] = useState<Row>();
  if (!c.data || !sources.data) return <Wait error={c.error ?? sources.error} />;
  const taken = new Set(c.data.filter((k) => k.active).map((k) => k.source_id)), free = sources.data.filter((s) => s.active && (s.kind === "pos" || s.kind === "ledger") && !taken.has(s.id)), done = () => { set(undefined); show(undefined); c.reload(); };
  const now = (k: Row) => c.data!.find((x) => x.id === k.id) ?? k;
  return <><p>{t("The program can read your sales system and your accounting system directly, so nobody exports their files. It only reads: it never writes, changes or deletes anything there. The bank statement stays a file.")}</p>
    <Note>{t("Give it a user that can only read. The key stays on this computer, is never shown again, and is not in the backup.")}</Note>
    {!c.data.length && <Empty>{t("Nothing is connected. Files work as before.")}</Empty>}
    {c.data.map((k) => <article key={k.id} className="card"><header><h3><Said>{k.name}</Said>: {t(NAME[k.system])}</h3><Tag s={!k.active ? "not in use" : k.key && k.ready ? "ready" : "not complete"} /></header>
      <Facts of={[[t("Company"), <Said>{k.company}</Said>], [t("Kind"), t(KIND[k.kind])], [t("Address"), <bdi dir="ltr">{k.to}</bdi>], [t("Last day read"), k.last_day && <span dir="ltr">{k.last_day}</span>], [t("The certificate ends on"), k.until && <span dir="ltr">{k.until}</span>]]} />
      {k.active && !k.key && <Note kind="bad">{t("The key of this connection is not on this computer. Write it again.")}</Note>}
      {k.active && k.system === "netsuite" && k.settings.way === "m2m" && !k.ready && <Note>{t("Download the certificate, give it to NetSuite, then write the certificate number that NetSuite shows.")}</Note>}
      {k.active && k.system === "web" && !k.ready && <Note>{t("Test the connection first, and show which fields hold the date and the amount")}</Note>}
      <div className="acts">{k.active ? <><Act kind="go" run={async () => { show(undefined); show({ ...(await post(`connections/${k.id}/test`)), k }); }}>{t("Test")}</Act><button onClick={() => set(k)}>{t("Change")}</button>{k.settings.certificate && <button onClick={() => file("RevenueOS-certificate.pem", k.settings.certificate)}>{t("Download the certificate")}</button>}{k.until && k.until < soon() && <Act run={async () => { await post(`connections/${k.id}`, { new_certificate: true }); done(); }}>{t("New certificate")}</Act>}<Act kind="bad" run={async () => { await post(`connections/${k.id}`, { active: false }); done(); }}>{t("Close it")}</Act></> : !taken.has(k.source_id) && <Act run={async () => { await post(`connections/${k.id}`, { active: true }); done(); }}>{t("Open it again")}</Act>}</div>
      {seen?.k.id === k.id && !seen!.fields && <Note>{t("It works.")} {seen!.company && <Said>{seen!.company}</Said>} {t("Records of the last seven days")}: <b className="num">{count(seen!.records)}</b>. {t("Nothing was saved. A preparer brings the days from the Files page.")}</Note>}
      <History k={k} /></article>)}
    {free.length > 0 ? <p><button className="go" onClick={() => set("new")}>{t("Connect a system")}</button></p> : <p className="soft">{t("Every sales system and general ledger in the lists is connected. To connect another one, add its source under Lists first.")}</p>}
    {ask && <Window title={ask === "new" ? t("Connect a system") : `${t("Change")}: ${ask.name}`} close={() => set(undefined)}><Settings k={ask === "new" ? undefined : now(ask)} sources={free} done={done} /></Window>}
    {seen?.fields && <Window wide title={t("What is in the records")} close={() => show(undefined)}><Which k={now(seen.k)} seen={seen} done={done} /></Window>}</>;
}

// On the Files page, for the person who used to add the files.
export function Bring({ company, saved }: { company?: string; saved: () => void }) {
  const c = useLoad<Row[]>("connections"), may = useMay("import.run"), [ask, set] = useState<[Row, "days" | "daily"]>(), all = (c.data ?? []).filter((k) => k.active && (!company || k.entity_id === company)), busy = all.some((k) => k.reading !== null), done = () => { set(undefined); c.reload(); };
  useEffect(() => { if (!busy) return; const x = setInterval(c.reload, 1500); return () => clearInterval(x); }, [busy]);
  const newest = all.map((k) => k.pulls[0]?.id).join(); useEffect(() => { if (newest) saved(); }, [newest]);
  if (!all.length) return null;
  const day = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }, after = (d: string) => { const x = new Date(`${d}T12:00:00Z`); x.setUTCDate(x.getUTCDate() + 1); return x.toISOString().slice(0, 10); };
  return <section className="card"><h3>{t("Connected systems")}</h3>{all.map((k) => <div key={k.id} className="pull"><div><b><Said>{k.name}</Said></b> <span className="soft">{t(NAME[k.system])}{k.last_day && <>, {t("read up to")} <span dir="ltr">{k.last_day}</span></>}{k.every_day && <>, {t("each morning by itself")}</>}</span>
      {k.every_day && !k.day_works && <Note kind="bad">{t("The person who asked for the daily reading no longer adds files, so it stopped. Ask for it again.")}</Note>}
      {k.reading !== null ? <p role="status">{t("Reading")}: <b className="num">{count(k.reading)}</b></p> : k.pulls[0] && <p><Pull p={k.pulls[0]} /></p>}</div>
    {may && <div className="acts"><button className="go" disabled={k.reading !== null || !k.key || !k.ready} onClick={() => set([k, "days"])}>{t("Bring the days")}</button><button disabled={!k.key || !k.ready} onClick={() => set([k, "daily"])}>{t("Each morning")}</button></div>}
    {(!k.key || !k.ready) && <p className="soft">{t("An administrator must finish this connection in Setup.")}</p>}</div>)}
    {ask?.[1] === "days" && <Window title={`${t("Bring the days")}: ${ask[0].name}`} close={() => set(undefined)}><p>{t("Every record of these days is read and checked like a file. What is already here is not added again.")}</p><Form act={t("Bring them")} fields={[need("date_from", "From", { type: "date", value: ask[0].last_day && ask[0].last_day < day(-1) ? after(ask[0].last_day) : day(-1) }), need("date_to", "To", { type: "date", value: day(-1) })]} submit={async (v) => { await post(`connections/${ask[0].id}/bring`, v); done(); }} /></Window>}
    {ask?.[1] === "daily" && <Window title={`${t("Each morning")}: ${ask[0].name}`} close={() => set(undefined)}><p>{t("The program brings yesterday by itself, in your name, while it is running. A few days before it are read again, because an entry can be written late.")}</p><Form act={t("Save")} fields={[need("days", "Days that are read again", { type: "number", value: ask[0].every_day ?? 3 }), need("hour", "From this hour", { value: String(ask[0].at_hour), options: Array.from({ length: 24 }, (_, i) => [String(i), `${String(i).padStart(2, "0")}:00`]) })]} submit={async (v) => { await post(`connections/${ask[0].id}/every-day`, { days: Number(v.days), hour: Number(v.hour) }); done(); }} />
      {ask[0].every_day && <><h3>{t("No longer by itself?")}</h3><Act kind="bad" run={async () => { await post(`connections/${ask[0].id}/every-day`, { days: null }); done(); }}>{t("Stop the daily reading")}</Act></>}</Window>}</section>;
}
