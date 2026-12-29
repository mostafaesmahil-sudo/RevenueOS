import { useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./app.css";
import { ApiError, get, post } from "./api";
import { Books } from "./books";
import { Cases, OneCase } from "./cases";
import { Files, NewFile, OneFile } from "./files";
import { FirstPassword, Home, PasswordForm, SignIn } from "./home";
import { Assistant, Guide } from "./guide";
import { lang, setLang, t } from "./i18n";
import { OneRun, Runs } from "./runs";
import { Approvals, Log, Setup } from "./setup";
import { type Me, Note, Page, Record, RecordWindow, Who, Window, useHash } from "./ui";

const MENU: [string, string, string?][] = [["", "Overview"], ["files", "Files"], ["runs", "Reconciliation"], ["cases", "Cases"], ["books", "Accounting"], ["approvals", "Approvals"], ["setup", "Setup"], ["log", "Activity log", "audit.read"]];

function App() {
  const [me, set] = useState<Me | null>(), [error, fail] = useState(""), [record, show] = useState<number>(), [own, change] = useState("");
  const { parts: [at = "", id, tab], q } = useHash();
  const load = useCallback(() => { get("me").then(set, (e: ApiError) => (e.status === 401 ? set(null) : fail(e.message))); }, []);
  useEffect(() => { load(); const f = () => { set(null); change(""); }; addEventListener("signed-out", f); return () => removeEventListener("signed-out", f); }, [load]);
  useEffect(() => { if (me) { document.getElementById("main")?.focus({ preventScroll: true }); scrollTo(0, 0); } }, [at, id, tab]);
  if (error) return <main className="door"><div className="box"><Note kind="bad">{t(error)}</Note><button onClick={() => location.reload()}>{t("Try again")}</button></div></main>;
  if (me === undefined) return null;
  if (!me) return <SignIn enter={load} />;
  const out = async () => { await post("sign-out").catch(() => 0); location.hash = ""; set(null); };
  if (me.must_change) return <FirstPassword done={load} out={out} />;
  return <Who.Provider value={me}><Record.Provider value={show}><a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>{t("Skip to the page")}</a>
    <header className="bar"><a className="brand" href="#/"><img src="/icon.svg" alt="" width="26" height="26" />RevenueOS</a><nav aria-label={t("Main menu")}>{MENU.filter(([, , need]) => !need || me.may.includes(need)).map(([to, name]) => <a key={to} href={`#/${to}`} aria-current={to === at ? "page" : undefined}>{t(name)}</a>)}</nav>
      <div className="me">{me.ai !== "off" && <a href="#/assistant">{t("Your own AI")}</a>}<a href="#/guide">{t("How to do it")}</a><button className="plain" onClick={() => setLang(lang === "ar" ? "en" : "ar")} lang={lang === "ar" ? "en" : "ar"}>{lang === "ar" ? "English" : "العربية"}</button><button className="plain" dir="auto" title={t("Change password")} onClick={() => change("form")}>{me.name}</button><button className="plain" onClick={out}>{t("Sign out")}</button></div></header>
    {at === "" ? <Home q={q} /> : at === "books" ? <Books part={id} id={tab} q={q} /> : at === "guide" ? <Guide /> : at === "assistant" ? <Assistant /> : at === "files" ? (id === "new" ? <NewFile /> : id ? <OneFile key={id} id={id} q={q} /> : <Files q={q} />) : at === "runs" ? (id ? <OneRun key={id} id={id} tab={tab} q={q} /> : <Runs q={q} />) : at === "cases" ? (id ? <OneCase key={id} id={id} /> : <Cases q={q} />)
      : at === "approvals" ? <Approvals /> : at === "setup" ? <Setup part={id} /> : at === "log" && me.may.includes("audit.read") ? <Log q={q} /> : <Page title={t("Page not found")}><p><a href="#/">{t("Overview")}</a></p></Page>}
    {own && <Window title={t("Change password")} close={() => change("")}>{own === "done" ? <p role="status">{t("Your password was changed. Your other sessions were ended.")}</p> : <PasswordForm done={() => change("done")} />}</Window>}
    {record !== undefined && <RecordWindow id={record} close={() => show(undefined)} />}</Record.Provider></Who.Provider>;
}
createRoot(document.getElementById("root")!).render(<App />);
