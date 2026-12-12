"use client";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, ErrorNote, Label, Loading } from "@/components/ui";
import { api, fmtNum, fmtWhen } from "@/lib/api";

const PURPOSE: Record<string, string> = {
  classify: "Research reads (originality, humor, viewer fit)", ideas: "Daily AI concepts", enrich: "AI read on every idea",
  inspiration: "Inspiration interpretation", caption: "Caption Humanizer", precheck: "Pre-post check",
  performance: "Performance review", taste: "Learning from your feedback", lab: "Lab readings", creators: "Watchlist creators",
};
const usd = (n: number | null | undefined) => (n == null ? "?" : `$${n < 0.01 && n > 0 ? n.toFixed(4) : n.toFixed(2)}`);

export default function AIPage() {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(() => { api("/api/ai").then(setD).catch(setErr); }, []);
  useEffect(load, [load]);

  async function setCfg(patch: Record<string, any>, ok: string) {
    setErr(null);
    setBusy("cfg");
    try {
      const keep = Object.fromEntries(Object.entries(d.config).filter(([k]) =>
        ["enabled", "model", "ideas_model", "monthly_usd_cap", "daily_usd_cap", "max_ideas", "mode", "compare_ai_slots"].includes(k)));
      await api("/api/settings/ai_engine", { method: "PUT", body: { ...keep, ...patch } });
      setMsg(ok);
      load();
    } catch (e) { setErr(e); } finally { setBusy(""); }
  }

  if (!d) return <Shell title="AI"><ErrorNote error={err} />{!err && <Loading />}</Shell>;
  const s = d.spend, m = d.mode, q = m.quality;
  const pct = Math.min(1, (s.month.usd || 0) / (s.monthly_cap_usd || 1));
  const keyMissing = String(d.reason).includes("ANTHROPIC_API_KEY");
  return (
    <Shell title="AI">
      {msg && <div className="note">{msg}</div>}
      <ErrorNote error={err} />
      <div className="cols">
        <Card>
          <h3>Status</h3>
          <p>{d.on ? <b className="up">On</b> : <b className="down">Off</b>} · {d.on ? `${d.model}` : d.reason}</p>
          {keyMissing && <p className="note small">Add ANTHROPIC_API_KEY in Railway (jsi-app → Variables). The key is never shown here.</p>}
          {!keyMissing && (
            <button className={"btn " + (d.config.enabled ? "ghost" : "primary")} disabled={!!busy} onClick={() =>
              setCfg({ enabled: !d.config.enabled }, d.config.enabled ? "AI layer turned off." : "AI layer turned on. It starts with the next daily run.")}>
              {d.config.enabled ? "Turn AI off" : "Turn AI on"}
            </button>
          )}
          <p className="muted small">The math stays deterministic: scores, views vs normal, lab verdicts and timing are computed, never guessed. AI reads and interprets; its claims are checked against the data before they are shown.</p>
        </Card>

        <Card>
          <h3>Spend <Label kind="measured" /></h3>
          <p><b>{usd(s.month.usd)}</b> of {usd(s.monthly_cap_usd)} this month · {usd(s.today.usd)} of {usd(s.daily_cap_usd)} today</p>
          <div className="meter" aria-label="Monthly AI budget used"><span style={{ width: `${pct * 100}%` }} className={pct > 0.8 ? "warn" : ""} /></div>
          <p className="muted small">
            {fmtNum(s.month.calls)} calls, {fmtNum(s.month.answers_from_cache)} answered from cache for $0 · {fmtNum(s.month.input_tokens)} input / {fmtNum(s.month.output_tokens)} output tokens
            {s.month.cache_read_tokens ? `, ${fmtNum(s.month.cache_read_tokens)} read from the prompt cache at 10% price` : ""}.
          </p>
          <p className="muted small">Every call reserves its worst-case cost before it runs; calls that would cross a cap are refused, also when several run at once. Dollars are from the real token counts.</p>
          {Object.keys(s.by_purpose).length > 0 && (
            <ul className="list compact small">
              {Object.entries(s.by_purpose as Record<string, any>).map(([k, v]) => (
                <li key={k} className="row"><span className="grow">{PURPOSE[k] || k}</span><span className="muted">{v.calls} calls</span><span>{usd(v.usd)}</span></li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <h3>AI vs library ideas</h3>
          <p className="small">
            Mode: <b>{m.effective === "full" ? "AI on every recommendation" : `compare (up to ${m.compare_ai_slots} AI concepts a day next to library ideas)`}</b>
            {m.setting !== "auto" && <span className="muted"> · set by you</span>}
          </p>
          <ul className="list compact small">
            {(["ai", "library"] as const).map((k) => (
              <li key={k} className="row">
                <span className="grow">{k === "ai" ? "AI concepts" : "Library ideas"}</span>
                <span className="muted">{q.sources[k].votes} votes</span>
                <span>{q.sources[k].would_record == null ? "-" : `${Math.round(q.sources[k].would_record * 100)}% would record`}</span>
                <span className="muted">{q.sources[k].negative == null ? "" : `${Math.round(q.sources[k].negative * 100)}% rejected`}</span>
              </li>
            ))}
          </ul>
          <p className="small">{q.validated ? <span className="up">Validated: the AI contributes to every recommendation.</span> : <>Not validated yet: {q.needs.join(", ") || "AI ideas are rated lower so far"}.</>}</p>
          <p className="muted small">{q.rule}</p>
          <label className="small">Mode</label>
          <select className="select" value={m.setting} disabled={!!busy} onChange={(e) => setCfg({ mode: e.target.value }, "Saved. Applies from the next daily run.")}>
            <option value="auto">Automatic (compare until validated by your votes)</option>
            <option value="compare">Always compare</option>
            <option value="full">AI on every recommendation now</option>
          </select>
        </Card>

        <Insights d={d} busy={busy} setBusy={setBusy} setErr={setErr} setMsg={setMsg} load={load} />

        <details className="card">
          <summary>Limits per task</summary>
          <p className="muted small">Inputs over the limit are refused before any spend; answers are reused from the cache while their inputs are unchanged.</p>
          <ul className="list compact small">
            {Object.entries(d.limits as Record<string, any>).map(([k, v]) => (
              <li key={k} className="row">
                <span className="grow">{PURPOSE[k] || k}</span>
                <span className="muted">{fmtNum(v.max_input_tokens)} in / {fmtNum(v.max_output_tokens)} out · cached {v.answer_cache_days} d</span>
              </li>
            ))}
          </ul>
        </details>
      </div>
    </Shell>
  );
}

function Insights({ d, busy, setBusy, setErr, setMsg, load }: any) {
  const perf = d.insights.performance?.data, lab = d.insights.lab?.data, taste = d.insights.taste?.data, cr = d.insights.creators?.data;
  return (
    <>
      <Card>
        <div className="row"><h3 className="grow">Your performance, interpreted <Label kind="ai-suggested" /></h3></div>
        {!perf && <p className="muted small">No review yet. It runs weekly, or when your posts change.</p>}
        {perf && (
          <>
            <p><b>{perf.headline}</b> <span className="muted small">{fmtWhen(d.insights.performance.at)}</span></p>
            {perf.working?.length > 0 && <><p className="small"><b>Working</b></p><ul className="ticks small">{perf.working.map((f: any, k: number) => <li key={k}>{f.finding} <span className="muted">({(f.post_ids || []).length} posts)</span></li>)}</ul></>}
            {perf.not_working?.length > 0 && <><p className="small"><b>Not working</b></p><ul className="ticks small">{perf.not_working.map((f: any, k: number) => <li key={k}>{f.finding}</li>)}</ul></>}
            {perf.next_week?.length > 0 && <><p className="small"><b>Next week</b></p><ul className="ticks small">{perf.next_week.map((x: string, k: number) => <li key={k}>{x}</li>)}</ul></>}
            {perf.hypotheses?.length > 0 && <><p className="small"><b>To test</b></p><ul className="ticks small">{perf.hypotheses.map((h: any, k: number) => <li key={k}>{h.hypothesis} <span className="muted">· test: {h.test}</span></li>)}</ul></>}
            {perf.dropped_unsupported > 0 && <p className="muted small">{perf.dropped_unsupported} claim(s) dropped because they cited no real post.</p>}
          </>
        )}
        <button className="btn small" disabled={!d.on || !!busy} onClick={async () => {
          setBusy("rev"); setErr(null);
          try { await api("/api/ai/review", { method: "POST" }); setMsg("Reviews refreshed."); load(); } catch (e) { setErr(e); } finally { setBusy(""); }
        }}>{busy === "rev" ? "Reviewing…" : "Refresh reviews now"}</button>
      </Card>
      {taste && (
        <Card>
          <h3>What I learned from your feedback <Label kind="ai-suggested" /></h3>
          {taste.likes?.length > 0 && <p className="small"><b>You like:</b> {taste.likes.join("; ")}</p>}
          {taste.dislikes?.length > 0 && <p className="small"><b>You pass on:</b> {taste.dislikes.join("; ")}</p>}
          {taste.notes_for_strategist?.length > 0 && <ul className="ticks small muted">{taste.notes_for_strategist.map((x: string, k: number) => <li key={k}>{x}</li>)}</ul>}
          <p className="muted small">Used as context for every AI task. Based on your votes on idea cards.</p>
        </Card>
      )}
      {lab?.experiments?.length > 0 && (
        <Card>
          <h3>Algorithm lab, interpreted <Label kind="ai-suggested" /></h3>
          <ul className="list compact small">
            {lab.experiments.map((x: any) => <li key={x.key}><b>{x.key}</b>: {x.reading}{x.next_step ? <div className="muted">Next: {x.next_step}</div> : null}</li>)}
          </ul>
          {lab.corrected > 0 && <p className="muted small">{lab.corrected} reading(s) corrected to match the statistics.</p>}
        </Card>
      )}
      {cr?.creators?.length > 0 && (
        <Card>
          <h3>Watchlist creators <Label kind="ai-suggested" /></h3>
          <ul className="list compact small">
            {cr.creators.map((c: any) => (
              <li key={c.handle}><b>@{c.handle}</b>: {c.takeaway}
                {c.what_beats_normal && <div className="muted">{c.what_beats_normal}</div>}
                {(c.cite_urls || []).slice(0, 2).map((u: string, j: number) => <a key={j} href={u} target="_blank" rel="noopener noreferrer"> post {j + 1}</a>)}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}
