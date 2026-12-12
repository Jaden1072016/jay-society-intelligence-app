"use client";
import { useState } from "react";
import { Card, ErrorNote } from "@/components/ui";
import { api } from "@/lib/api";

type Audience = { ages: number[]; gender: string; interests: string[] };
type Category = {
  label: string; research_query: string; audience: Audience; include_terms: string[]; weak_terms?: string[];
  seeds: string[]; priority: number; feasibility?: number; enabled?: boolean; needs_text?: boolean; needs_speech?: boolean;
  research_weight?: number;
};
type Prefs = { max_ideas?: number; max_gaming_ideas?: number; min_originality?: number; min_score?: number };
type Profile = {
  brand: string; country: string; language: string; age_range: number[]; interests: string[];
  growth_goal?: string; exclude_terms: string[]; sensitive_terms: string[]; known_creators?: string[];
  content_preferences?: Prefs; [k: string]: unknown;
};

const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
const join = (a?: string[]) => (a || []).join(", ");

function Ages({ value, onChange }: { value: number[]; onChange: (v: number[]) => void }) {
  return (
    <div className="row">
      <input type="number" min={13} max={65} value={value[0]} onChange={(e) => onChange([Number(e.target.value), value[1]])} />
      <span className="muted">to</span>
      <input type="number" min={13} max={65} value={value[1]} onChange={(e) => onChange([value[0], Number(e.target.value)])} />
    </div>
  );
}

function Terms({ label, hint, value, onChange }: { label: string; hint?: string; value?: string[]; onChange: (v: string[]) => void }) {
  const [text, setText] = useState(join(value));
  return (
    <>
      <label className="small">{label}{hint && <span className="muted"> · {hint}</span>}</label>
      <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} onBlur={() => onChange(list(text))} />
    </>
  );
}

export default function AudienceEditor({ profile, categories, onSaved }:
  { profile: Profile; categories: Record<string, Category | number>; onSaved: () => void }) {
  const [p, setP] = useState<Profile>(profile);
  const initial = Object.fromEntries(Object.entries(categories).filter(([k]) => !k.startsWith("_"))) as Record<string, Category>;
  const [cats, setCats] = useState<Record<string, Category>>(initial);
  const [order] = useState<string[]>(() => Object.keys(initial).sort((a, b) =>
    ((initial[b].research_weight ?? 5) - (initial[a].research_weight ?? 5)) || a.localeCompare(b)));
  const [added, setAdded] = useState<string[]>([]);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const keys = [...order.filter((k) => cats[k]), ...added];
  const setCat = (k: string, patch: Partial<Category>) => setCats((c) => ({ ...c, [k]: { ...c[k], ...patch } }));
  const prefs: Prefs = p.content_preferences || {};
  const setPref = (patch: Prefs) => setP({ ...p, content_preferences: { ...prefs, ...patch } });
  const totalWeight = keys.reduce((a, k) => a + (cats[k].enabled === false ? 0 : cats[k].research_weight ?? 5), 0);

  async function save() {
    setErr(null); setBusy(true);
    try {
      await api("/api/settings/audience_profile", { method: "PUT", body: p });
      await api("/api/settings/categories", { method: "PUT", body: cats });
      onSaved();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  function addCategory() {
    const name = prompt("Short name for the new category (for example: podcasts)");
    const key = (name || "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 24);
    if (!key || cats[key] || !/^[a-z]/.test(key)) return;
    setCats((c) => ({ ...c, [key]: { label: name || key, research_query: "", audience: { ages: [18, 29], gender: "mixed", interests: [] },
      include_terms: [], weak_terms: [], seeds: [], priority: 2, feasibility: 0.7, enabled: true, research_weight: 5 } }));
    setAdded((a) => [...a, key]);
  }

  return (
    <Card>
      <h3>Ideal viewer &amp; categories</h3>
      <p className="muted small">The Daily Content Radar only recommends formats that match an enabled category and pass these
        checks. Changes apply from the next daily run.</p>

      <label className="small">Brand</label>
      <textarea rows={3} value={p.brand} onChange={(e) => setP({ ...p, brand: e.target.value })} />
      <label className="small">Target viewer age</label>
      <Ages value={p.age_range} onChange={(v) => setP({ ...p, age_range: v })} />
      <div className="row">
        <div className="grow"><label className="small">Country</label>
          <input value={p.country} maxLength={2} onChange={(e) => setP({ ...p, country: e.target.value.toUpperCase() })} /></div>
        <div className="grow"><label className="small">Language</label>
          <input value={p.language} maxLength={2} onChange={(e) => setP({ ...p, language: e.target.value.toLowerCase() })} /></div>
      </div>
      <label className="small">Growth goal</label>
      <select className="select" value={p.growth_goal || "new_audience"} onChange={(e) => setP({ ...p, growth_goal: e.target.value })}>
        <option value="new_audience">Reach a new audience</option>
        <option value="both">New audience and current followers</option>
        <option value="current_followers">Current followers</option>
      </select>
      <Terms label="Interests" hint="comma separated" value={p.interests} onChange={(v) => setP({ ...p, interests: v })} />
      <Terms label="Never recommend topics containing" value={p.exclude_terms} onChange={(v) => setP({ ...p, exclude_terms: v })} />
      <Terms label="Sensitive phrasing (never turned into an idea)" value={p.sensitive_terms} onChange={(v) => setP({ ...p, sensitive_terms: v })} />
      <Terms label="Famous creators your audience follows" hint="videos mostly about them, posted by others, count as trend context, not proof"
        value={p.known_creators} onChange={(v) => setP({ ...p, known_creators: v })} />

      <h4>Today&apos;s ideas</h4>
      <div className="row">
        <div className="grow"><label className="small">Most ideas per day</label>
          <input type="number" min={1} max={10} value={prefs.max_ideas ?? 5}
            onChange={(e) => setPref({ max_ideas: Number(e.target.value) })} /></div>
        <div className="grow"><label className="small">Most gaming ideas (GTA + stream highlights)</label>
          <input type="number" min={0} max={10} value={prefs.max_gaming_ideas ?? 1}
            onChange={(e) => setPref({ max_gaming_ideas: Number(e.target.value) })} /></div>
      </div>
      <label className="small">Minimum score for an idea (0-100)</label>
      <input type="number" min={0} max={100} value={prefs.min_score ?? 70} onChange={(e) => setPref({ min_score: Number(e.target.value) })} />

      <h4>Categories</h4>
      <p className="muted small">Research weight = share of vidIQ research effort, not a posting quota. Enabled weights add up to {totalWeight}%.</p>
      <ul className="list compact">
        {keys.map((k) => {
          const c = cats[k];
          return (
            <li key={k}>
              <details open={added.includes(k)}>
                <summary className="row">
                  <span className="grow">{c.label}</span>
                  <span className="chip ghost">{c.research_weight ?? 5}%</span>
                  {c.enabled === false && <span className="chip warn">off</span>}
                </summary>
                <label className="row small">
                  <input type="checkbox" checked={c.enabled !== false} onChange={(e) => setCat(k, { enabled: e.target.checked })} />
                  Research and recommend this category
                </label>
                <label className="small">Name</label>
                <input value={c.label} onChange={(e) => setCat(k, { label: e.target.value })} />
                <label className="small">Research weight (%)</label>
                <input type="number" min={0} max={100} value={c.research_weight ?? 5}
                  onChange={(e) => setCat(k, { research_weight: Number(e.target.value) })} />
                <label className="small">Research query (what vidIQ searches for)</label>
                <textarea rows={3} value={c.research_query} onChange={(e) => setCat(k, { research_query: e.target.value })} />
                <label className="small">Audience for this category</label>
                <Ages value={c.audience.ages} onChange={(v) => setCat(k, { audience: { ...c.audience, ages: v } })} />
                <select className="select" value={c.audience.gender} onChange={(e) => setCat(k, { audience: { ...c.audience, gender: e.target.value } })}>
                  <option value="mixed">Mixed</option><option value="mostly male">Mostly male</option><option value="mostly female">Mostly female</option>
                </select>
                <Terms label="Audience interests" value={c.audience.interests} onChange={(v) => setCat(k, { audience: { ...c.audience, interests: v } })} />
                <Terms label="Match phrases" hint="a video must mention one" value={c.include_terms} onChange={(v) => setCat(k, { include_terms: v })} />
                <Terms label="Supporting phrases" hint="help, but never enough alone" value={c.weak_terms} onChange={(v) => setCat(k, { weak_terms: v })} />
                <Terms label="TikTok search seeds" value={c.seeds} onChange={(v) => setCat(k, { seeds: v })} />
              </details>
            </li>
          );
        })}
      </ul>
      <button className="btn ghost" onClick={addCategory}>Add category</button>
      <ErrorNote error={err} />
      <button className="btn" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save viewer & categories"}</button>
    </Card>
  );
}
