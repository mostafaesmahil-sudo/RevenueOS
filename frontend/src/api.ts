// Talks to the program. Money arrives as exact text and stays text: it is never turned into an approximate number.
import { useCallback, useEffect, useState } from "react";

export type Row = Record<string, any>;
export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

const read = async (r: Response) => {
  if (r.ok) return r.json();
  const d = await r.json().catch(() => ({}));
  const said = Array.isArray(d.detail) ? d.detail.map((x: Row) => { const f = (x.loc ?? []).filter((p: any) => p !== "body").join(" "); const m = String(x.msg).replace(/^Value error, /, ""); return m === x.msg && f ? `${f}: ${m}` : m; }).join(". ") : d.detail;
  if (r.status === 401 && !location.hash.startsWith("#/sign-in")) window.dispatchEvent(new Event("signed-out"));
  throw new ApiError(r.status, (said || `The program did not answer (${r.status})`) + (d.theirs ? `\n${d.theirs}` : ""));
};
const send = (path: string, init?: RequestInit) => fetch(path, init).catch(() => { throw new ApiError(0, "The program is not running"); }).then(read);

export const get = (path: string) => send(`/api/${path}`);
export const post = (path: string, body: unknown = {}) => send(`/api/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const upload = (path: string, file: File, headers: Record<string, string> = {}) =>
  send(`/api/${path}`, { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(file.name), ...headers }, body: file });
export const query = (o: Record<string, any>) => { const q = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v)); const s = q.toString(); return s ? `?${s}` : ""; };

export function useLoad<T = any>(path: string | null) {
  const [s, set] = useState<{ data?: T; error?: string; for?: string | null }>({});
  const [n, again] = useState(0);
  useEffect(() => {
    if (!path) return;
    let live = true;
    get(path).then((data) => live && set({ data, for: path }), (e) => live && set({ error: e.message, for: path }));
    return () => { live = false; };
  }, [path, n]);
  return { data: s.for === path ? s.data : undefined, error: s.for === path ? s.error : undefined, reload: useCallback(() => again((x) => x + 1), []) };
}

// ---------------------------------------------------------------- exact money, as text
const PLACES: Record<string, number> = { KWD: 3, BHD: 3, OMR: 3, JOD: 3, JPY: 0 };
export function money(v: string | number | null | undefined, currency = "SAR") {
  if (v === null || v === undefined || v === "") return "";
  const [, sign, whole, part = ""] = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(v)) ?? [];
  if (whole === undefined) return String(v);
  const want = PLACES[currency] ?? 2;
  const cut = part.replace(/0+$/, "");
  const dec = cut.length > want ? cut : part.slice(0, want).padEnd(want, "0");
  return `${sign ? "\u2212" : ""}${whole.replace(/\B(?=(\d{3})+$)/g, ",")}${dec ? `.${dec}` : ""}`;
}
export const mills = (v: string | number) => { const [, s, w, p = ""] = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(v)) ?? ["", "", "0"]; const n = BigInt(w) * 1000n + BigInt((p + "000").slice(0, 3)); return s ? -n : n; };
export const fromMills = (n: bigint) => { const a = n < 0n ? -n : n; return `${n < 0n ? "-" : ""}${a / 1000n}.${String(a % 1000n).padStart(3, "0")}`; };
export const count = (n: number) => String(n ?? 0).replace(/\B(?=(\d{3})+$)/g, ",");
export const when = (v?: string) => (v ? v.slice(0, 16).replace("T", " ") : "");
export const localTime = (v?: string) => { if (!v) return ""; const d = new Date(v), p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; };
