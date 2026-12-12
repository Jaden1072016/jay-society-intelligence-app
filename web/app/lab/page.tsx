"use client";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, Empty, ErrorNote, Label, Loading } from "@/components/ui";
import { api, fmtWhen } from "@/lib/api";

export default function Lab() {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const [form, setForm] = useState(false);
  const [aiLab, setAiLab] = useState<Record<string, any>>({});
  const load = () => api("/api/lab").then(setD).catch(setErr);
  useEffect(() => {
    load();
    api<any>("/api/ai").then((a) => setAiLab(Object.fromEntries((a.insights?.lab?.data?.experiments || []).map((x: any) => [x.key, x])))).catch(() => {});
  }, []);
  return (
    <Shell title="Algorithm lab">
      <p className="muted small">
        Each experiment compares your posts by <b>views index</b>: views divided by the median of your previous 10 posts, so account growth
        doesn&apos;t skew it. A winner is only called when both groups have enough posts and the 90% interval of the difference excludes zero.
      </p>
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && (
        <div className="split">
          <div>
            {!d.experiments.length && <Empty title="No experiments" />}
            {d.experiments.map((e: any) => <Experiment key={e.id} e={e} onChange={load} ai={aiLab[e.key]} />)}
            {!form ? <button className="btn ghost" onClick={() => setForm(true)}>New posting-time experiment</button> : <NewExperiment onDone={() => { setForm(false); load(); }} />}
          </div>
          <div>
            <Card>
              <h3>Where your views come from</h3>
              {d.attribution.posts === 0 ? <p className="muted small">No impression-source data yet.</p> : (
                <>
                  <table className="breakdown">
                    <thead><tr><th>Source</th><th>Typical share</th><th>Early → recent</th><th>Moves with wins</th></tr></thead>
                    <tbody>
                      {d.attribution.sources.slice(0, 8).map((s: any) => (
                        <tr key={s.source}>
                          <th>{s.source}</th>
                          <td>{Math.round(normPct(s.median_share) * 100)}%</td>
                          <td>{s.early_share != null ? `${Math.round(normPct(s.early_share) * 100)}% → ${Math.round(normPct(s.recent_share) * 100)}%` : "n/a"}</td>
                          <td>{s.corr_with_views_index == null ? "n/a" : s.corr_with_views_index > 0.3 ? "yes" : s.corr_with_views_index < -0.3 ? "inverse" : "no"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {d.attribution.notes.map((n: string) => <p key={n} className="small" style={{ marginTop: 8 }}>{n}</p>)}
                  <p className="muted small"><Label kind="measured" /> shares from TikTok · <Label kind="estimated" /> correlations over {d.attribution.posts} posts</p>
                </>
              )}
            </Card>
          </div>
        </div>
      )}
    </Shell>
  );
}

function normPct(v: number | null) {
  if (v == null) return 0;
  return v > 1 ? v / 100 : v;
}

function Experiment({ e, onChange, ai }: { e: any; onChange: () => void; ai?: any }) {
  const r = e.result || {};
  return (
    <Card>
      <div className="row">
        <strong className="grow">{e.title}</strong>
        <span className={"badge " + (r.winner ? "ok" : "")}>{r.verdict || "not evaluated"}</span>
      </div>
      <p className="small muted">{e.hypothesis}</p>
      {ai && (
        <div className="ai-read small">
          <Label kind="ai-suggested" /> {ai.reading}{ai.next_step ? <div className="muted">Next: {ai.next_step}</div> : null}
          {ai.corrected && <div className="muted">Corrected to match the statistics.</div>}
        </div>
      )}
      <table className="breakdown">
        <thead><tr><th>Group</th><th>Posts</th><th>Median index</th><th>Completion</th></tr></thead>
        <tbody>
          {(r.arms || []).map((a: any) => (
            <tr key={a.key}>
              <th>{a.label}{r.winner === a.key ? " ★" : ""}</th>
              <td>{a.n}{a.n < e.min_per_arm ? ` / ${e.min_per_arm}` : ""}</td>
              <td>{a.median_index == null ? "n/a" : `${a.median_index}x`}</td>
              <td>{a.median_completion == null ? "n/a" : `${Math.round(normPct(a.median_completion) * 100)}%`}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {r.diff_ci90 && (Array.isArray(r.diff_ci90)
        ? <p className="small muted">90% interval for the difference: {r.diff_ci90[0]} to {r.diff_ci90[1]}</p>
        : <p className="small muted">90% interval, best arm minus each other arm: {Object.entries(r.diff_ci90 as Record<string, number[]>).map(([k, v]) => `${k}: ${v[0]} to ${v[1]}`).join(" · ")}</p>)}
      <p className="muted small"><Label kind="estimated" /> {r.posts_considered ?? 0} posts considered · updated {fmtWhen(r.evaluated_at)}</p>
      {e.source === "owner" && (
        <button className="btn small ghost" onClick={async () => { await api(`/api/lab/experiments/${e.id}?status=archived`, { method: "PATCH" }); onChange(); }}>Archive</button>
      )}
    </Card>
  );
}

function NewExperiment({ onDone }: { onDone: () => void }) {
  const [title, setTitle] = useState("");
  const [a, setA] = useState("12,13,14");
  const [b, setB] = useState("21,22,23");
  const [err, setErr] = useState<unknown>(null);
  const hours = (s: string) => s.split(",").map((x) => parseInt(x.trim(), 10)).filter((n) => n >= 0 && n <= 23);
  return (
    <Card>
      <h3>New posting-time experiment</h3>
      <input placeholder="Name, e.g. Lunch vs late night" value={title} onChange={(e) => setTitle(e.target.value)} />
      <label className="small">Group A hours (ET, 0-23)</label>
      <input value={a} onChange={(e) => setA(e.target.value)} />
      <label className="small">Group B hours (ET, 0-23)</label>
      <input value={b} onChange={(e) => setB(e.target.value)} />
      <ErrorNote error={err} />
      <button className="btn" disabled={title.trim().length < 3} onClick={async () => {
        try {
          await api("/api/lab/experiments", { method: "POST", body: {
            title, hypothesis: `Posting at ${a} ET vs ${b} ET changes the views index.`, variable: "post_hour_et",
            arms: [{ key: "a", label: `${a} ET`, hours: hours(a) }, { key: "b", label: `${b} ET`, hours: hours(b) }],
          } });
          onDone();
        } catch (e) { setErr(e); }
      }}>Create</button>
    </Card>
  );
}
