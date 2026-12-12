"use client";
import { useState } from "react";

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <section className={"card " + className}>{children}</section>;
}

export function Loading() {
  return <div className="muted pad">Loading…</div>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="error">{error instanceof Error ? error.message : String(error)}</div>;
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

const LABEL_TEXT: Record<string, string> = {
  measured: "Measured",
  estimated: "Estimated",
  hypothesis: "Hypothesis",
  missing: "No data",
  "ai-suggested": "AI-suggested",
  template: "Template",
  inferred: "Inferred",
  unknown: "Unknown",
  "culture signal": "Culture signal",
  "influencer context": "Influencer context",
  test: "Test slot",
};

export function Label({ kind }: { kind: string }) {
  const k = (kind || "").toLowerCase();
  return <span className={"label label-" + k.replace(/\s+/g, "-")}>{LABEL_TEXT[k] || kind}</span>;
}

export function Confidence({ level }: { level: string }) {
  return (
    <span className={"conf conf-" + level} title={`Confidence: ${level}`}>
      <i />
      {level}
    </span>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="btn small ghost"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {}
      }}
    >
      {done ? "Copied" : label}
    </button>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: { key: string; label: string }[]; value: string; onChange: (k: string) => void }) {
  return (
    <div className="seg" role="tablist">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} className={value === t.key ? "on" : ""} onClick={() => onChange(t.key)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Bars({ rows, max }: { rows: { key: string; pct: number }[]; max?: number }) {
  const m = max ?? Math.max(...rows.map((r) => r.pct), 0.0001);
  return (
    <ul className="hbars">
      {rows.map((r) => (
        <li key={r.key}>
          <span className="k">{r.key}</span>
          <span className="track">
            <span className="fill" style={{ width: `${(r.pct / m) * 100}%` }} />
          </span>
          <span className="v">{(r.pct * 100).toFixed(1)}%</span>
        </li>
      ))}
    </ul>
  );
}

export async function confirmCost(credits: number, what: string): Promise<boolean> {
  return window.confirm(`${what}\n\nThis uses ${credits} vidIQ credits from your monthly budget. Continue?`);
}

export const HANDLE_STATUS: Record<string, { text: string; cls: string }> = {
  verified: { text: "✓ confirmed", cls: "ok" },
  unverified: { text: "checking soon", cls: "warn" },
  not_found: { text: "not found: fix handle", cls: "bad" },
  corrected: { text: "corrected", cls: "ok" },
};
