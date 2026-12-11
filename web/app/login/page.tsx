"use client";
import { useState } from "react";
import { api, setCsrf } from "@/lib/api";

export default function Login() {
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="login">
      <div className="brand">
        <div className="logo">JSI</div>
        <h1>Jay Society Intelligence</h1>
        <p className="muted">Private to @thejaysociety</p>
      </div>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr("");
          try {
            const r = await api<{ csrf: string }>("/api/auth/login", { method: "POST", body: { password: pw } });
            setCsrf(r.csrf);
            location.href = "/";
          } catch (e: any) {
            setErr(e.message || "Login failed");
          } finally {
            setBusy(false);
          }
        }}
      >
        <label htmlFor="pw">Password</label>
        <input id="pw" type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus />
        {err && <div className="error">{err}</div>}
        <button className="btn primary full" disabled={busy || !pw}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
