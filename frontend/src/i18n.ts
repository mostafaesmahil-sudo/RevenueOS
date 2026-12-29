// The screens speak English and Arabic. Sentences written by the engine and text from files stay as they were stored.
import { AR } from "./ar";
const kept = () => { try { return localStorage.getItem("revenueos-lang"); } catch { return null; } };
export const lang: "en" | "ar" = kept() === "ar" ? "ar" : "en";
document.documentElement.lang = lang;
document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
export const missing = new Set<string>(); // read by the browser test
(globalThis as any).revenueosMissing = missing;
export function t(s: string): string {
  if (lang === "en" || !s) return s;
  const cut = s.indexOf("\n"); // our sentence first, then the words of another system, which stay as they are
  if (cut > 0) return t(s.slice(0, cut)) + s.slice(cut);
  const numbers = s.match(/\d[\d-]*/g) ?? []; // a message with a number or a month in it is translated once, with # in their places
  let a = AR[s];
  if (a === undefined && numbers.length) { const k = AR[s.replace(/\d[\d-]*/g, "#")]; if (k) a = k.replace(/#/g, () => `\u2066${numbers.shift()}\u2069`); }
  if (a === undefined) missing.add(s);
  return a ?? s;
}
export function setLang(l: "en" | "ar") { try { localStorage.setItem("revenueos-lang", l); } catch { /* private window */ } location.reload(); }
