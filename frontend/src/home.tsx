import { useEffect } from "react";
import { type Row, count, fromMills, mills, post, useLoad } from "./api";
import { lang, setLang, t } from "./i18n";
import { Dashboard } from "./dashboard";
import { ROLE } from "./setup";
import { Act, Amount, Form, Page, Table, Tag, Wait, useCompany, useMe } from "./ui";

const WAITING: Record<string, string> = { decision: "Decisions", claim: "Fee claims", rule: "Payment rules", contract: "Fee contracts", rate: "Exchange rates", ledger: "Matches in the ledger", month: "Months to close" };

export function Home({ q }: { q: Record<string, string> }) {
  const { data: o, error } = useLoad<Row>("overview"), me = useMe(), c = useCompany(q);
  if (!o) return <Page title={t("Overview")}><Wait error={error} /></Page>;
  const steps: [string, boolean, string, string][] = [
    ["Add your company, card providers and bank accounts", o.ready.companies > 0 && o.ready.providers > 0 && o.ready.accounts > 0, "setup/lists", "admin"],
    ["Add a preparer and a reviewer, because one person never approves their own work", o.ready.preparers > 0 && o.ready.reviewers > 0, "setup/people", "admin"],
    ["Add one source for each kind of file", o.ready.sources >= 3, "setup/lists", "admin"],
    ["Add the sales file, the provider's file and the bank statement", o.ready.files >= 3, "files/new", "preparer"],
    ["Start the first run", o.ready.runs > 0, "runs", "preparer"]];
  const cases = o.cases.filter((x: Row) => !c.id || x.entity_id === c.id).reduce((m: Map<string, Row>, x: Row) => { const k = [x.status, x.class, x.currency].join(), y = m.get(k); return m.set(k, y ? { ...y, cases: y.cases + x.cases, amount: x.amount === null ? y.amount : fromMills(mills(y.amount) + mills(x.amount)) } : x); }, new Map<string, Row>());
  const first = steps.some((s) => !s[1]), waiting = o.waiting.reduce((n: number, x: Row) => n + x.n, 0);
  return <Page title={o.organisation} lead={t(ROLE[me.role])}>
    {first && !o.runs.length && <section className="card"><h2>{t("First steps")}</h2><ol className="steps">{steps.map(([name, done, to, who]) => <li key={name} className={done ? "done" : ""}><a href={`#/${to}`}>{t(name)}</a> <small>{done ? t("Done") : t(who)}</small></li>)}</ol><p><a href="#/guide">{t("How to do it")}</a></p></section>}
    {o.runs.length > 0 && <Dashboard o={o} q={q} />}
    <div className="two"><section><header className="sub"><h2>{t("Open cases")}</h2><a href="#/cases">{t("All cases")}</a></header>{cases.size ? <Table label={t("Open cases")} rows={[...cases.values()].map((x: Row, i: number) => ({ ...x, id: i }))} cols={[{ h: t("State"), c: (x) => <a href={`#/cases?status=${x.status}`}><Tag s={x.status} /></a> }, { h: t("Class"), c: (x) => x.class && <Tag s={x.class} /> }, { h: t("Cases"), num: true, c: (x) => count(x.cases) }, { h: t("Amount"), num: true, c: (x) => x.currency && <Amount v={x.amount} c={x.currency} /> }]} /> : <p className="empty">{t("No open cases.")}</p>}</section>
      <section><header className="sub"><h2>{t("Waiting for a second person")}</h2><a href="#/approvals">{t("Approvals")}</a></header>{waiting ? <ul className="plain">{o.waiting.map((x: Row) => <li key={x.type}><a href="#/approvals">{t(WAITING[x.type])}</a> <b className="num">{x.n}</b></li>)}</ul> : <p className="empty">{t("Nothing is waiting.")}</p>}</section></div>
  </Page>;
}

export function PasswordForm({ done }: { done: () => void }) {
  return <Form act={t("Save the new password")} fields={[{ name: "current", label: t("Current password"), type: "current", need: true }, { name: "new", label: t("New password"), type: "password", need: true, hint: t("12 characters or more. A few unrelated words are good.") }, { name: "again", label: t("New password again"), type: "password", need: true }]}
    submit={async (v) => { if (v.new !== v.again) throw new Error("The two new passwords are different"); await post("password", { current: v.current, new: v.new }); done(); }} />;
}
export function FirstPassword({ done, out }: { done: () => void; out: () => void }) {
  return <main className="door" id="main"><div className="box"><h1>{t("Choose your own password")}</h1><p>{t("An administrator gave you the first one. Only you should know the next one.")}</p><PasswordForm done={done} /><button className="plain" onClick={out}>{t("Sign out")}</button></div></main>;
}

const TRAIL: [string, string][] = [["Sales system", "What the shops sold"], ["Card provider", "What the card machines recorded"], ["Expected deposits", "What must reach the bank after the fees"], ["Bank statement", "What arrived"]];
export function SignIn({ enter }: { enter: () => void }) {
  const { data: s, error } = useLoad<Row>("start");
  useEffect(() => { document.title = "RevenueOS"; }, []);
  return <main className="gate" id="main"><section className="about"><div className="mark"><img src="/icon.svg" alt="" width="52" height="52" /><b>RevenueOS</b></div>
      <h1>{t("Follow every sale until its money is in the bank.")}</h1><p>{t("RevenueOS compares your sales, the files of your card providers and gateways, your bank statements and your ledger. It shows what matched, what is late, what the fees really cost, and what may never arrive.")}</p>
      <ol className="path">{TRAIL.map(([name, what], i) => <li key={name} className={`p${i}`}><i aria-hidden="true" /><b>{t(name)}</b><span>{t(what)}</span></li>)}</ol>
      <p className="calm">{t("It runs on your own computer and works without the internet.")}</p></section>
    <section className="enter"><div className="in">{!s ? <Wait error={error} /> : s.demo ? <><h2>{t("Try it as one of four people")}</h2><p>{t("This is a trial with invented data. Everything is deleted when you close it.")}</p><div className="roles">{s.demo.map((r: string) => <Act key={r} run={async () => { await post("demo-sign-in", { role: r }); enter(); }}><b>{t(r)}</b><span>{t(ROLE[r])}</span></Act>)}</div></>
      : <><h2>{t("Sign in")}</h2><Form act={t("Sign in")} fields={[{ name: "email", label: t("E-mail"), type: "email", need: true }, { name: "password", label: t("Password"), type: "current", need: true, hint: t("Forgot it? An administrator can give you a new first password.") }]} submit={async (v) => { await post("sign-in", v); enter(); }} /></>}
      <button className="plain" onClick={() => setLang(lang === "ar" ? "en" : "ar")} lang={lang === "ar" ? "en" : "ar"}>{lang === "ar" ? "English" : "العربية"}</button>{s && <small> {t("Version")} {s.version}</small>}</div></section></main>;
}
