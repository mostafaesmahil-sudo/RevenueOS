import { useState } from "react";
import { type Row, post, useLoad } from "./api";
import { t } from "./i18n";
import { Form, Note, Page, Said, Wait, useMe } from "./ui";

const STEPS: [string, string, string, string, string][] = [
  ["Say once what the files are about", "admin", "Your companies, banks, card providers and branches, and one source for each file you will add. The program recognises the file from its source next time.", "setup/lists", "Setup"],
  ["Add the files of the period, all together", "preparer", "The sales file, the file of each card provider or gateway, the bank statements, and the ledger if you want the accounts proved. Choose them all in one go. The program finds which is which, reads the columns, and shows the rows it will not use and why.", "files/new", "Add files"],
  ["Start the run", "preparer", "Choose the company and the days. Each sale is looked for in the provider's file, the sales are gathered into the deposits the provider should pay, and each deposit is looked for in the bank.", "runs", "Reconciliation"],
  ["Read the result from the top", "preparer", "The overview shows what matched, what arrived and what may never arrive. Press any figure or any day, and you reach the rows behind it, down to the line in your file.", "", "Overview"],
  ["Work on what is left", "preparer", "Every open difference becomes a case with an owner, notes and evidence. Match by hand what belongs together, or accept a small loss. You write why.", "cases", "Cases"],
  ["A second person approves", "reviewer", "Nobody approves their own work. An approved decision counts from the next run.", "approvals", "Approvals"],
  ["Prove the accounts and close the month", "preparer", "The balance of each sales account must be exactly the money that has not arrived yet. Take the missing entries as a file for your accounting system, then ask to close the month.", "books/accounts", "Accounting"],
];
const FILES: [string, string, string][] = [
  ["Sales system", "Date and amount", "Reference, branch, channel, payment method, card, time"], ["Card provider", "Date and amount", "Fee, VAT, net amount, settlement date, merchant number, terminal, reference"],
  ["Bank statement", "Date and money in", "Money out, balance, description"], ["General ledger", "Date, and debit and credit", "Account code, document number, description. An export from any accounting system"]];
const PRACTICE = ["1 April sales system.csv", "2 April card file Bank A.csv", "3 April bank statement Bank A.csv"];

export function Guide() {
  return <Page title={t("How to do it")} lead={t("From the files to a closed month, in seven steps.")}>
    <ol className="guide">{STEPS.map(([name, who, what, to, where]) => <li key={name}><h2>{t(name)}</h2><p>{t(what)}</p><p className="soft">{t("Done by")}: {t(who)}. <a href={`#/${to}`}>{t(where)}</a></p></li>)}</ol>
    <section className="card"><h2>{t("Try it with three small files")}</h2><p>{t("Save them on your computer, then add all three together and start a run from 5 to 7 April 2026. They are invented, and made for the first company of the trial.")}</p><p className="acts">{PRACTICE.map((f) => <a key={f} className="button" href={`/practice/${encodeURIComponent(f)}`} download>{f}</a>)}</p></section>
    <h2>{t("What each file must hold")}</h2><div className="scroll"><table><thead><tr><th>{t("File")}</th><th>{t("Needed")}</th><th>{t("Better with")}</th></tr></thead><tbody>{FILES.map(([a, b, c]) => <tr key={a}><th scope="row">{t(a)}</th><td>{t(b)}</td><td>{t(c)}</td></tr>)}</tbody></table></div>
    <p className="soft">{t("The columns can have any title and any order, in English or Arabic. Lines above the table and total lines are recognised and left out.")}</p>
    <details><summary>{t("How the program matches")}</summary><p>{t("First by the reference together with the amount, never by the reference alone. When there is no reference, by the card, the day, the time and the amount, and only when there is one possible answer. Everything less certain is only suggested, and waits for a person.")}</p></details>
    <details><summary>{t("When one channel is paid through several banks")}</summary><p>{t("Tell the program in Setup which merchant number or terminal belongs to which channel. Then let it find the payment rule from the files: it sees which bank account receives each channel, and from which day a channel moved to another bank. A second person approves the rule.")}</p></details>
    <details><summary>{t("When the provider is a gateway and not a bank")}</summary><p>{t("Add it as a payment gateway, with its own file. Its deposits arrive in your bank account under its name, usually after its fees.")}</p></details>
  </Page>;
}

// ---------------------------------------------------------------- a person's own AI: the address, the model and the key stay in this browser
const kept = (id: string): Row => { try { return JSON.parse(localStorage.getItem(`revenueos-ai-${id}`) ?? "{}"); } catch { return {}; } };
const place = (a?: string) => { try { return new URL(a ?? "").origin; } catch { return a; } };
export function Assistant() {
  const me = useMe(), runs = useLoad<Row[]>("runs"), [own, keep] = useState<Row>(() => kept(me.id)), [run, pick] = useState(""), [said, tell] = useState<Row[]>([]), [change, set] = useState(!kept(me.id).address);
  const id = run || runs.data?.find((r) => r.status === "finished")?.id, sheet = useLoad<Row>(id ? `runs/${id}/ai-sheet` : null);
  if (me.ai === "off") return <Page title={t("Your own AI")}><Note>{t("The AI place is closed. An administrator can open it")}</Note></Page>;
  if (!runs.data) return <Page title={t("Your own AI")}><Wait error={runs.error} /></Page>;
  const save = async (v: Row) => { const n = { address: v.address, model: v.model, key: v.key ?? (place(v.address) === place(own.address) ? own.key : undefined) ?? "" }; try { localStorage.setItem(`revenueos-ai-${me.id}`, JSON.stringify(n)); } catch { /* private window */ } keep(n); set(false); };
  return <Page title={t("Your own AI")} lead={t("Ask about the totals of a run in your own words. It explains and never decides: the figures on the other pages are the ones that count.")} side={!change && <button onClick={() => set(true)}>{t("Change the connection")}</button>}>
    {change ? <section className="card narrow"><h2>{t("Connect your AI")}</h2><p>{t("Any AI that speaks the usual chat language works, on this computer or, when the administrator allows it, on the internet.")}</p><Form act={t("Save in this browser")} submit={save} fields={[{ name: "address", label: t("Address"), type: "url", need: true, value: own.address ?? "http://127.0.0.1:11434/v1", hint: t("The address of a model on this computer is already written.") }, { name: "model", label: t("Name of the model"), need: true, value: own.model }, { name: "key", label: t("Key"), type: "password", hint: t(own.key ? "Left empty, the key you gave before is used again, only for the same address." : "Only when the service needs one. It stays in this browser and is never saved by the program.") }]} />
      {own.address && <button className="plain" onClick={() => { localStorage.removeItem(`revenueos-ai-${me.id}`); keep({}); }}>{t("Forget this connection")}</button>}</section>
      : !id ? <p className="empty">{t("No runs yet. Add the files first, then start a run.")}</p> : <>
        <div className="line"><label className="small"><span>{t("Run")}</span><select value={id} onChange={(e) => { pick(e.target.value); }}>{runs.data.filter((r) => r.status === "finished" && !r.cleared_at).map((r) => <option key={r.id} value={r.id}>{r.company}, {r.date_from} – {r.date_to}</option>)}</select></label></div>
        <Form key={said.length} act={t("Ask")} fields={[{ name: "question", label: t("Your question"), type: "long", need: true, value: said.length ? "" : t("What needs attention first, and why?") }]} submit={async (v) => { const about = runs.data!.find((x) => x.id === id)!, r = await post(`runs/${id}/ask`, { question: v.question, address: own.address, model: own.model, key: own.key ?? "" }); tell((l) => [{ q: v.question, a: r.answer, about }, ...l]); }} />
        {said.map((x, i) => <article key={said.length - i} className="card"><h3><Said>{x.q}</Said></h3><p className="answer" dir="auto">{x.a}</p><small><Said>{x.about.company}</Said>, <span dir="ltr">{x.about.date_from} – {x.about.date_to}</span>. {t("Written by your AI. Check it against the figures.")} <a href={`#/runs/${x.about.id}`}>{t("Open the run")}</a></small></article>)}
        <details><summary>{t("See exactly what is sent to it")}</summary>{sheet.data ? <pre dir="ltr">{sheet.data.text}</pre> : <Wait error={sheet.error} />}</details></>}
  </Page>;
}
