"use client";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, ErrorNote, Loading } from "@/components/ui";
import { api, fmtNum, fmtWhen, setCsrf } from "@/lib/api";
import AudienceEditor from "@/components/AudienceEditor";

const ROADMAP = [
  { name: "Daily Content Radar, keywords, hashtags, sounds, timing, watchlist", phase: 2, status: "live" },
  { name: "Inspiration analyzer, breakout finder, comparable-backed ideas", phase: 3, status: "live" },
  { name: "Upload, publishing package, caption Humanizer, post-mortems", phase: 4, status: "live (AI rewrite needs an Anthropic key)" },
  { name: "Clip finder, enhancement, 9:16 render", phase: 5, status: "live (turn on video processing in Studio)" },
  { name: "Approval tied to the exact package, scheduling, manual posting", phase: 6, status: "live (JSI never posts for you)" },
  { name: "Algorithm lab: experiments and attribution", phase: 7, status: "live" },
];

export default function More() {
  const [c, setC] = useState<any>(null);
  const [jobs, setJobs] = useState<any>(null);
  const [settings, setSettings] = useState<any>(null);
  const [plan, setPlan] = useState<any>(null);
  const [health, setHealth] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    api("/api/connections").then(setC).catch(setErr);
    api("/api/jobs").then(setJobs).catch(() => {});
    api("/api/settings").then(setSettings).catch(() => {});
    api("/api/credits/plan").then(setPlan).catch(() => {});
    api("/api/health/data").then(setHealth).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const q = new URLSearchParams(location.search).get("tiktok");
    if (q === "connected") setMsg("TikTok connected.");
    else if (q) setMsg(`TikTok connection ${q}. Try again.`);
  }, [load]);

  async function run(label: string, fn: () => Promise<any>) {
    setBusy(label);
    setErr(null);
    try {
      const r = await fn();
      return r;
    } catch (e) {
      setErr(e);
    } finally {
      setBusy("");
      load();
    }
  }

  const tok = c?.tiktok?.token;
  const conn = c?.tiktok?.connection;
  const needsReconnect = conn?.status === "needs_reconnect";
  const b = c?.vidiq?.budget;

  return (
    <Shell title="More">
      {msg && <div className="note">{msg}</div>}
      <ErrorNote error={err} />
      {!c && !err && <Loading />}
      {c && (
        <div className="cols">
          <Card>
            <h3>TikTok</h3>
            {tok?.connected ? (
              <>
                <p>
                  {needsReconnect ? <b className="down">Needs reconnecting</b> : <b className="up">Connected</b>} · token renews automatically
                  {tok.refreshed_at ? `, last ${fmtWhen(tok.refreshed_at)}` : ""}
                </p>
                <p className="muted small">Read-only research tools only. Publishing tools are blocked in code.</p>
              </>
            ) : (
              <p>Not connected. You&apos;ll sign in on TikTok and come straight back.</p>
            )}
            <div className="row gap">
              <button
                className={"btn " + (tok?.connected && !needsReconnect ? "" : "primary")}
                disabled={!!busy}
                onClick={() =>
                  run("tt", async () => {
                    const r = await api<{ url: string }>("/api/oauth/tiktok/start", { method: "POST" });
                    location.href = r.url;
                  })
                }
              >
                {tok?.connected ? "Reconnect" : "Connect TikTok"}
              </button>
              {tok?.connected && (
                <button
                  className="btn ghost"
                  disabled={!!busy}
                  onClick={() => run("ttc", async () => {
                    const r = await api("/api/connections/tiktok/check", { method: "POST" });
                    setMsg(r.status === "ok" ? `TikTok works: ${fmtNum(r.followers)} followers, ${r.videos} videos.` : `TikTok check: ${r.status}`);
                  })}
                >
                  {busy === "ttc" ? "Checking…" : "Test"}
                </button>
              )}
            </div>
          </Card>

          <Card>
            <h3>AI</h3>
            <p className="small">Spend, mode, reviews and limits for the AI layer ($2/month cap).</p>
            <a className="btn" href="/ai">Open AI</a>
          </Card>

          <Card>
            <h3>vidIQ credits</h3>
            {!c.vidiq.configured ? (
              <p>Add VIDIQ_API_KEY in Railway (service Variables) to enable creator research.</p>
            ) : (
              <>
                <p>
                  <b>{b?.provider_balance ?? "?"}</b> credits left on vidIQ
                  {b?.provider_reset_at ? `, renews ${new Date(b.provider_reset_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}` : ""}
                </p>
                <p className="small">
                  App spend: {b?.used_today ?? 0} of {b?.daily_cap} today · {b?.used_this_month ?? 0} of {b?.monthly_cap} this month
                  {b?.enabled === false && <b className="down"> · paid calls paused</b>}
                </p>
                <button className="btn ghost small" disabled={!!busy} onClick={() => run("vq", async () => {
                  const r = await api("/api/connections/vidiq/check", { method: "POST" });
                  setMsg(`vidIQ works: ${r.total} credits left.`);
                })}>
                  {busy === "vq" ? "Checking…" : "Check balance (free)"}
                </button>
              </>
            )}
          </Card>

          {plan && c.vidiq.configured && (
            <Card>
              <h3>Credit plan</h3>
              <p className="small">
                <b>{plan.renewable ?? "?"}</b> renewable credits left, renewing in {plan.days_left} day{plan.days_left === 1 ? "" : "s"}.
                {" "}{plan.addon ? `${plan.addon} add-on credits are kept untouched.` : ""}
              </p>
              <p className="small">
                Automatic research: about <b>{plan.pace_per_day}</b> credits/day ({plan.today_auto} today) from a pool of {plan.auto_pool}.
                {" "}{plan.reserve_released ? "The on-demand reserve is released because the cycle ends soon." : `${plan.reserve} credits held for on-demand tools.`}
              </p>
              <ul className="list compact small muted">{plan.rules.map((r: string) => <li key={r}>{r}</li>)}</ul>
            </Card>
          )}

          {health && (
            <Card>
              <h3>Data health</h3>
              <p className="small">
                {health.ok ? <span className="up">All checks pass.</span> : <span className="down">{health.checks.filter((x: any) => !x.ok).length} check(s) need attention.</span>}
                {" "}{health.counts.own_videos} posts, {health.counts.account_daily} days of account data, {health.counts.breakout_posts} breakout videos.
              </p>
              <details className="small">
                <summary>Checks</summary>
                <ul className="list compact">
                  {health.checks.map((x: any) => (
                    <li key={x.check} className="row">
                      <span className="grow">{x.check}<div className="muted">{x.detail}</div></span>
                      <span className={x.ok ? "up" : "down"}>{x.ok ? "ok" : "check"}</span>
                    </li>
                  ))}
                </ul>
              </details>
            </Card>
          )}

          <Card>
            <h3>Data collection</h3>
            <p className="small">Runs automatically every morning before 7 AM ET.</p>
            <button className="btn" disabled={!!busy} onClick={() => run("job", async () => {
              await api("/api/jobs/daily", { method: "POST" });
              setMsg("Collection started. It takes a minute or two; refresh Today afterwards.");
            })}>
              Run collection now
            </button>
            {jobs?.runs?.length > 0 && (
              <ul className="list compact">
                {jobs.runs.slice(0, 5).map((r: any) => (
                  <li key={r.id} className="row small">
                    <span className="grow">{r.job} · {r.trigger}</span>
                    <span className={r.status === "ok" ? "up" : r.status === "running" ? "muted" : "down"}>{r.status}</span>
                    <span className="muted">{fmtWhen(r.started_at)}</span>
                  </li>
                ))}
              </ul>
            )}
            {jobs?.runs?.[0]?.summary?.steps && (
              <details className="small">
                <summary>Last run details</summary>
                <ul className="list compact">
                  {Object.entries(jobs.runs[0].summary.steps as Record<string, any>).map(([k, v]) => (
                    <li key={k} className="row">
                      <span className="grow">{k.replace("_", " ")}</span>
                      <span className={v.ok ? "up" : "down"}>{v.ok ? "ok" : v.skipped || v.refused || "failed"}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </Card>

          {settings?.audience_profile && settings?.categories && (
            <AudienceEditor profile={settings.audience_profile} categories={settings.categories}
              onSaved={() => { setMsg("Saved. The next daily run uses the new profile."); load(); }} />
          )}

          {settings && <SettingsCard settings={settings} onSaved={() => { setMsg("Saved."); load(); }} />}

          <ImportCard onDone={(n) => setMsg(`Imported ${n} videos.`)} />

          <Card>
            <h3>Roadmap</h3>
            <ul className="list compact">
              {ROADMAP.map((r) => (
                <li key={r.phase} className="row small">
                  <span className="chip ghost">P{r.phase}</span>
                  <div className="grow">
                    {r.name}
                    <div className={r.status === "live" ? "up" : "muted"}>{r.status}</div>
                  </div>
                </li>
              ))}
            </ul>
          </Card>

          <details className="card">
            <summary>Data sources</summary>
            <ul className="list compact">
              {c.capabilities.map((x: any) => (
                <li key={x.key} className="small">
                  <div className="row">
                    <span className="grow">{x.key.replaceAll("_", " ")}</span>
                    <span className="muted">{x.provider} · {x.cost}</span>
                    <span className={x.status === "verified" ? "up" : "muted"}>{x.status}</span>
                  </div>
                  {x.note && <div className="muted">{x.note}</div>}
                </li>
              ))}
            </ul>
          </details>

          <button className="btn ghost full" onClick={async () => {
            await api("/api/auth/logout", { method: "POST" });
            setCsrf(null);
            location.href = "/login";
          }}>Sign out</button>
        </div>
      )}
    </Shell>
  );
}

function SettingsCard({ settings, onSaved }: { settings: any; onSaved: () => void }) {
  const plan = settings.vidiq_plan || {};
  const [reserve, setReserve] = useState<number>(plan.reserve_credits ?? 20);
  const [topicDays, setTopicDays] = useState<number>(plan.topic_every_days ?? 7);
  const [tz, setTz] = useState<string>(settings.activity_hours_tz || "");
  const [slots, setSlots] = useState<string>((settings.posting_slots_et || []).join(", "));
  const [err, setErr] = useState<unknown>(null);
  return (
    <Card>
      <h3>Settings</h3>
      <label className="small">vidIQ credits held back for on-demand tools (analyze, search, checks)</label>
      <select className="select" value={reserve} onChange={(e) => setReserve(Number(e.target.value))}>
        {[0, 10, 20, 30, 40].map((n) => <option key={n} value={n}>{n} credits</option>)}
      </select>
      <label className="small">Re-research each category at most every</label>
      <select className="select" value={topicDays} onChange={(e) => setTopicDays(Number(e.target.value))}>
        {[3, 5, 7, 10, 14].map((n) => <option key={n} value={n}>{n} days</option>)}
      </select>
      <label className="small">Follower-activity hours are in</label>
      <select className="select" value={tz} onChange={(e) => setTz(e.target.value)}>
        <option value="">Automatic (fit to your follower countries)</option>
        <option value="UTC">UTC</option>
        <option value="America/New_York">New York time</option>
      </select>
      <label className="small">Experiment posting slots (ET, 24h)</label>
      <input value={slots} onChange={(e) => setSlots(e.target.value)} placeholder="16:00, 19:00" />
      <ErrorNote error={err} />
      <button className="btn" onClick={async () => {
        setErr(null);
        try {
          await api("/api/settings/vidiq_plan", { method: "PUT", body: { ...Object.fromEntries(Object.entries(plan).filter(([k]) => k !== "reserve_share")), reserve_credits: reserve, topic_every_days: topicDays } });
          await api("/api/settings/activity_hours_tz", { method: "PUT", body: tz || null });
          await api("/api/settings/posting_slots_et", { method: "PUT", body: slots.split(",").map((s) => s.trim()).filter(Boolean) });
          onSaved();
        } catch (e) { setErr(e); }
      }}>Save settings</button>
      <p className="muted small">Hard caps still apply on top (monthly and daily credit limits); the app stops paid calls before it goes over.</p>
    </Card>
  );
}

function ImportCard({ onDone }: { onDone: (n: number) => void }) {
  const [open, setOpen] = useState(false);
  const [handle, setHandle] = useState("");
  const [text, setText] = useState("");
  const [err, setErr] = useState<unknown>(null);
  if (!open) return <button className="btn ghost full" onClick={() => setOpen(true)}>Import creator videos (JSON)</button>;
  return (
    <Card>
      <h3>Import</h3>
      <p className="small muted">Paste a vidIQ creator-videos result (JSON) you already pulled elsewhere. Costs no credits here.</p>
      <input placeholder="@handle" value={handle} onChange={(e) => setHandle(e.target.value)} />
      <textarea rows={6} value={text} onChange={(e) => setText(e.target.value)} placeholder='{"videos": [...]}' />
      <ErrorNote error={err} />
      <button className="btn" onClick={async () => {
        setErr(null);
        try {
          const payload = JSON.parse(text);
          const r = await api("/api/import", { method: "POST", body: { kind: "creator_videos", handle, payload } });
          onDone(r.imported);
          setOpen(false);
        } catch (e) { setErr(e instanceof SyntaxError ? new Error("That isn't valid JSON") : e); }
      }}>Import</button>
    </Card>
  );
}
