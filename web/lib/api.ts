// Same-origin API client. The CSRF token lives in memory only; the session is an HttpOnly cookie.
let csrf: string | null = null;
let sessionPromise: Promise<boolean> | null = null;

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function ensureSession(): Promise<boolean> {
  if (csrf) return true;
  if (!sessionPromise) {
    sessionPromise = fetch("/api/auth/session", { credentials: "same-origin" })
      .then(async (r) => {
        if (!r.ok) return false;
        csrf = (await r.json()).csrf;
        return true;
      })
      .catch(() => false)
      .finally(() => {
        sessionPromise = null;
      });
  }
  return sessionPromise;
}

export function setCsrf(token: string | null) {
  csrf = token;
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = opts.method || "GET";
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    if (!csrf) await ensureSession();
    if (csrf) headers["x-csrf-token"] = csrf;
  }
  if (opts.body !== undefined) headers["content-type"] = "application/json";
  const r = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (r.status === 401 && !path.startsWith("/api/auth/login")) {
    csrf = null;
    if (typeof window !== "undefined" && !location.pathname.startsWith("/login")) location.href = "/login";
    throw new ApiError(401, "Login required");
  }
  if (!r.ok) {
    let msg = `Request failed (${r.status})`;
    try {
      const j = await r.json();
      if (typeof j.detail === "string") msg = j.detail;
      else if (Array.isArray(j.detail)) msg = j.detail.map((d: any) => d.msg).join("; ");
    } catch {}
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

// ---------- formatting (display in America/New_York; storage is UTC)
const TZ = "America/New_York";

export function fmtNum(n: number | null | undefined): string {
  if (n === null || n === undefined) return "n/a";
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, "") + "B";
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
  if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
  return n.toLocaleString("en-US");
}

export function fmtPct(p: number | null | undefined, digits = 0): string {
  if (p === null || p === undefined) return "n/a";
  return (p * 100).toFixed(digits) + "%";
}

export function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return "never";
  const d = new Date(iso);
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  if (mins < 60 * 24) return `${Math.round(mins / 60)}h ago`;
  return d.toLocaleDateString("en-US", { timeZone: TZ, month: "short", day: "numeric" });
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = iso.length === 10 ? new Date(iso + "T12:00:00Z") : new Date(iso);
  return d.toLocaleDateString("en-US", { timeZone: TZ, month: "short", day: "numeric" });
}

export function fmtSlot(hhmm: string | null | undefined): string {
  if (!hhmm) return "";
  const [h, m] = hhmm.split(":").map(Number);
  const suffix = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return m ? `${h12}:${String(m).padStart(2, "0")} ${suffix}` : `${h12} ${suffix}`;
}

export function todayET(): string {
  return new Date().toLocaleDateString("en-US", { timeZone: TZ, weekday: "long", month: "long", day: "numeric" });
}

export async function csrfToken(): Promise<string | null> {
  if (!csrf) await ensureSession();
  return csrf;
}

export function uploadVideo(file: File, category: string, onProgress: (pct: number) => void): Promise<any> {
  return csrfToken().then(
    (token) =>
      new Promise((resolve, reject) => {
        const x = new XMLHttpRequest();
        x.open("PUT", `/api/studio/uploads?filename=${encodeURIComponent(file.name)}${category ? `&category=${encodeURIComponent(category)}` : ""}`);
        x.setRequestHeader("content-type", file.type || "video/mp4");
        if (token) x.setRequestHeader("x-csrf-token", token);
        x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
        x.onload = () => {
          let j: any = {};
          try { j = JSON.parse(x.responseText); } catch {}
          if (x.status >= 200 && x.status < 300) resolve(j);
          else reject(new ApiError(x.status, typeof j.detail === "string" ? j.detail : `Upload failed (${x.status})`));
        };
        x.onerror = () => reject(new ApiError(0, "Upload failed (network)"));
        x.send(file);
      }),
  );
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "not scheduled";
  return new Date(iso).toLocaleString("en-US", { timeZone: TZ, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + " ET";
}

export function fmtDur(s: number | null | undefined): string {
  if (s == null) return "";
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return m ? `${m}:${String(r).padStart(2, "0")}` : `${r}s`;
}
