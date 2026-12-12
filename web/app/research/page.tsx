"use client";
import { useEffect, useState } from "react";
import ColumnChart from "@/components/ColumnChart";
import Shell from "@/components/Shell";
import { Card, Confidence, CopyButton, Empty, ErrorNote, Label, Loading, Tabs, confirmCost } from "@/components/ui";
import { api, fmtDate, fmtNum, fmtSlot, fmtWhen } from "@/lib/api";

const TABS = [
  { key: "breakouts", label: "Breakouts" },
  { key: "inspiration", label: "Analyze" },
  { key: "keywords", label: "Keywords" },
  { key: "hashtags", label: "Hashtags" },
  { key: "sounds", label: "Sounds" },
  { key: "timing", label: "Timing" },
];

export default function Research() {
  const [tab, setTab] = useState("breakouts");
  useEffect(() => {
    const t = new URLSearchParams(location.search).get("tab");
    if (t && TABS.some((x) => x.key === t)) setTab(t);
  }, []);
  return (
    <Shell title="Research">
      <Tabs tabs={TABS} value={tab} onChange={(k) => { setTab(k); history.replaceState(null, "", `?tab=${k}`); }} />
      <p className="muted small">
        <a href="/watchlist">Watchlist →</a> creators you follow, their breakout posts and handle checks.
      </p>
      {tab === "breakouts" && <Breakouts />}
      {tab === "inspiration" && <Inspiration />}
      {tab === "keywords" && <Keywords />}
      {tab === "hashtags" && <Hashtags />}
      {tab === "sounds" && <Sounds />}
      {tab === "timing" && <Timing />}
    </Shell>
  );
}

function useData<T>(path: string) {
  const [d, setD] = useState<T | null>(null);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    setD(null);
    api<T>(path).then(setD).catch(setErr);
  }, [path]);
  return { d, err };
}

function Keywords() {
  const { d, err } = useData<any[]>("/api/keywords");
  const [open, setOpen] = useState<string | null>(null);
  if (err) return <ErrorNote error={err} />;
  if (!d) return <Loading />;
  if (!d.length) return <Empty title="No keyword data yet">Keywords come from TikTok search suggestions, collected daily.</Empty>;
  return (
    <>
      <p className="muted small">Ranked by SEO score: relevance to your audience, TikTok search rank, momentum, competition, creator breakouts and freshness.</p>
      <ul className="list">
        {d.map((k) => (
          <li key={k.keyword} onClick={() => setOpen(open === k.keyword ? null : k.keyword)}>
            <div className="row">
              <span className="score sm">{Math.round(k.score)}</span>
              <div className="grow">
                <strong>{k.keyword}</strong>
                <div className="muted small">
                  #{k.best_rank} in search · seen {k.days_seen} day{k.days_seen === 1 ? "" : "s"} · {k.category}
                </div>
              </div>
              <Confidence level={k.confidence} />
            </div>
            {open === k.keyword && (
              <div className="why">
                {Object.entries(k.components as Record<string, any>).map(([name, c]) => (
                  <div key={name} className="row small">
                    <span className="grow">{name.replace("_", " ")}</span>
                    <span>{c.value === null ? "n/a" : Math.round(c.value * 100)}</span>
                    <Label kind={c.label} />
                  </div>
                ))}
                <CopyButton text={k.keyword} label="Copy keyword" />
              </div>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

function Hashtags() {
  const [cat, setCat] = useState<string>("");
  const { d: settings } = useData<any>("/api/settings");
  const cats: Record<string, any> = settings?.categories || {};
  const { d, err } = useData<any[]>(cat ? `/api/hashtags?category=${cat}` : "/api/hashtags");
  return (
    <>
      <select className="select" value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Category">
        <option value="">All tracked hashtags</option>
        {Object.entries(cats).map(([k, v]) => (
          <option key={k} value={k}>{v.label} (ready-made set)</option>
        ))}
      </select>
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && cat && (
        <Card>
          <h3>Suggested set</h3>
          <p className="tagline">{d.map((h: any) => h.tag).join(" ")}</p>
          <CopyButton text={d.map((h: any) => h.tag).join(" ")} label="Copy set" />
          <ul className="list compact">
            {d.map((h: any) => (
              <li key={h.tag} className="row">
                <span className="grow">{h.tag}</span>
                <span className="chip ghost">{h.size}</span>
                <span className="muted small">{h.posts ? `${fmtNum(h.posts)} posts` : ""}</span>
              </li>
            ))}
          </ul>
          <p className="muted small">Mix: one broad tag, two mid-size, two niche, plus your brand tag. Counts are lifetime totals from TikTok.</p>
        </Card>
      )}
      {d && !cat && (
        d.length ? (
          <ul className="list">
            {d.map((h: any) => (
              <li key={h.tag} className="row">
                <div className="grow">
                  <strong>#{h.tag}</strong>
                  <div className="muted small">
                    {fmtNum(h.posts)} posts · {fmtNum(h.views)} views
                    {h.view_growth_pct !== null && <> · <span className={h.view_growth_pct > 0 ? "up" : ""}>+{h.view_growth_pct}% views since last check</span></>}
                  </div>
                </div>
                <span className="muted small">{h.openness !== null ? `room ${Math.round(h.openness * 100)}` : ""}</span>
              </li>
            ))}
          </ul>
        ) : <Empty title="No hashtag data yet" />
      )}
    </>
  );
}

function Sounds() {
  const { d, err } = useData<any[]>("/api/sounds");
  if (err) return <ErrorNote error={err} />;
  if (!d) return <Loading />;
  if (!d.length) return <Empty title="No sound data yet">Sounds come from TikTok&apos;s Commercial Music Library chart (US).</Empty>;
  return (
    <>
      <p className="muted small">TikTok Commercial Music Library, US, last 7 days. Cleared for business use; not every viral sound appears here.</p>
      <ul className="list">
        {d.map((s) => (
          <li key={s.id} className="row">
            <span className="score sm">#{s.rank}</span>
            <div className="grow">
              <strong>{s.name}</strong>
              <div className="muted small">{s.artist}{s.genres?.length ? ` · ${s.genres.join(", ").toLowerCase()}` : ""}</div>
            </div>
            {s.momentum !== null && (
              <span className={s.momentum > 0 ? "up" : s.momentum < 0 ? "down" : "muted"}>
                {s.momentum > 0 ? "▲" : s.momentum < 0 ? "▼" : "–"} {Math.abs(s.momentum)}
              </span>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

function Timing() {
  const { d, err } = useData<any>("/api/timing");
  if (err) return <ErrorNote error={err} />;
  if (!d) return <Loading />;
  const act: { hour: number; avg: number }[] = d.activity_by_hour_et || [];
  return (
    <>
      <Card>
        <h3>Post at</h3>
        {d.best_window_et ? (
          <p className="big">{fmtSlot(d.best_window_et)} <span className="muted small">ET</span></p>
        ) : (
          <p className="muted">Not enough activity data yet.</p>
        )}
        <p>Experiment slots: {d.experiment_slots_et.map(fmtSlot).join(", ")} ET. Rotate them and let the data decide.</p>
        <Confidence level={d.confidence} />
      </Card>
      {act.length > 0 && (
        <Card>
          <h3>When your followers are on TikTok</h3>
          <ColumnChart
            label="Average active followers by hour, Eastern Time"
            data={act.map((a) => ({ x: fmtSlot(`${String(a.hour).padStart(2, "0")}:00`), y: a.avg, tip: `${fmtSlot(`${String(a.hour).padStart(2, "0")}:00`)} ET, avg active followers` }))}
            format={(v) => Math.round(v).toString()}
          />
          <p className="muted small">
            <Label kind={d.activity_timezone?.label || "hypothesis"} /> TikTok doesn&apos;t label these hours. We read them as{" "}
            <b>{d.activity_timezone?.used === "UTC" ? "UTC" : "New York time"}</b>
            {d.activity_timezone?.fit_utc != null && (
              <> because they match your follower country mix far better that way (fit {d.activity_timezone.fit_utc} as UTC vs {d.activity_timezone.fit_et} as ET)</>
            )}
            {d.activity_timezone?.overridden && <> (your setting)</>}. You can override this in More → Settings.
          </p>
        </Card>
      )}
      {d.windows?.length > 0 && (
        <Card>
          <h3>Top windows</h3>
          <ul className="list compact">
            {d.windows.map((w: any) => (
              <li key={w.post_at_et} className="row">
                <span className="grow">Post {fmtSlot(w.post_at_et)}</span>
                <span className="muted small">peak {fmtSlot(w.peak_hour_et)}{w.own_index ? ` · your posts ${w.own_index}x` : ""}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {d.notes?.map((n: string) => <p key={n} className="muted small">{n}</p>)}
    </>
  );
}


type Breakout = {
  id: number; video_id: string; handle: string; url: string | null; caption: string | null; views: number | null;
  outlier_score: number | null; followers: number | null; duration_s: number | null; posted_at: string | null; concept: string | null;
  hook_visual: string | null; template: string | null; effort: string | null; categories: string[] | null; query_key: string; source: string;
};

function BreakoutCard({ b }: { b: Breakout }) {
  return (
    <Card>
      <div className="row">
        <span className="score sm" title="Views vs this creator's median">{b.outlier_score != null ? `${b.outlier_score}x` : "?"}</span>
        <div className="grow">
          <strong>@{b.handle}</strong>{" "}
          <span className="muted small">{fmtNum(b.followers)} followers · {fmtNum(b.views)} views · {fmtDate(b.posted_at)}</span>
        </div>
        {b.url && <a className="btn small ghost" href={b.url} target="_blank" rel="noopener noreferrer">Watch</a>}
      </div>
      {b.concept && <p className="small" style={{ marginTop: 8 }}>{b.concept}</p>}
      {b.hook_visual && <p className="hook small"><span className="hook-k">Hook</span> {b.hook_visual}</p>}
      <div className="row gap small muted">
        {b.template && <span className="chip ghost">{b.template}</span>}
        {b.effort && <span>effort: {b.effort}</span>}
        {b.duration_s != null && <span>{Math.round(b.duration_s)}s</span>}
      </div>
    </Card>
  );
}

function Breakouts() {
  const [cat, setCat] = useState("");
  const [small, setSmall] = useState(false);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [found, setFound] = useState<Breakout[] | null>(null);
  const [err2, setErr2] = useState<unknown>(null);
  const path = `/api/breakouts?source=topic${cat ? `&category=${cat}` : ""}${small ? "&max_followers=250000" : ""}`;
  const { d, err } = useData<{ posts: Breakout[]; researched: Record<string, string> }>(path);
  useEffect(() => {
    api("/api/settings").then((s) => setLabels(Object.fromEntries(Object.entries(s.categories || {}).map(([k, v]: any) => [k, v.label])))).catch(() => {});
  }, []);
  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (!(await confirmCost(5, `Search TikTok breakouts for "${q}"?`))) return;
    setBusy(true);
    setErr2(null);
    try {
      const r = await api("/api/breakouts/search", { method: "POST", body: { query: q, category: cat || null, confirm: true } });
      setFound(r.posts);
    } catch (e) { setErr2(e); } finally { setBusy(false); }
  }
  return (
    <>
      <p className="muted small">
        Videos that beat their creator&apos;s usual views, found by vidIQ for each of your categories (refreshed every few days
        within the credit plan). Use them as proof a format works before you film it.
      </p>
      <div className="row gap">
        <select className="select grow" value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Category">
          <option value="">All categories</option>
          {Object.entries(labels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <label className="check small"><input type="checkbox" checked={small} onChange={(e) => setSmall(e.target.checked)} /> Small creators only</label>
      </div>
      <form className="row gap" onSubmit={search}>
        <input className="grow" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find breakouts for a topic, e.g. gta rp police chase" maxLength={300} />
        <button className="btn" disabled={busy || q.trim().length < 3}>{busy ? "Searching…" : "Search (5 credits)"}</button>
      </form>
      <ErrorNote error={err2} />
      {found && (
        <>
          <h3>Search results</h3>
          {!found.length && <Empty title="No breakouts found for that search" />}
          <div className="cols">{found.map((b) => <BreakoutCard key={b.id} b={b} />)}</div>
        </>
      )}
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && !d.posts.length && <Empty title="No breakout research yet">The daily job researches one or more categories each day as credits allow.</Empty>}
      {d && d.researched && Object.keys(d.researched).length > 0 && (
        <p className="muted small">Researched: {Object.entries(d.researched).map(([k, v]) => `${labels[k] || k} ${fmtWhen(v)}`).join(" · ")}</p>
      )}
      {d && <div className="cols">{d.posts.map((b) => <BreakoutCard key={b.id} b={b} />)}</div>}
    </>
  );
}

function Inspiration() {
  const [list, setList] = useState<any[] | null>(null);
  const [url, setUrl] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [open, setOpen] = useState<any | null>(null);
  const load = () => api<any[]>("/api/inspiration").then(setList).catch(setErr);
  useEffect(() => {
    load();
  }, []);
  useEffect(() => {
    if (!list?.some((x) => x.status === "pending")) return;
    const t = setTimeout(load, 8000);
    return () => clearTimeout(t);
  }, [list]);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!(await confirmCost(10, "Break down this video scene by scene?"))) return;
    setErr(null);
    try {
      await api("/api/inspiration", { method: "POST", body: { url: url.trim(), confirm: true } });
      setUrl("");
      load();
    } catch (e) { setErr(e); }
  }
  return (
    <>
      <p className="muted small">
        Paste a TikTok, Reel or Short you want to learn from. vidIQ watches it and returns a scene-by-scene breakdown (10 credits),
        and JSI pairs it with similar breakout videos.
      </p>
      <form className="row gap" onSubmit={submit}>
        <input className="grow" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.tiktok.com/@creator/video/…" inputMode="url" />
        <button className="btn primary" disabled={url.trim().length < 10}>Analyze (10 credits)</button>
      </form>
      <ErrorNote error={err} />
      {!list && <Loading />}
      {list && !list.length && <Empty title="No analyses yet" />}
      <ul className="list">
        {list?.map((a) => (
          <li key={a.id}>
            <div className="row">
              <div className="grow">
                <a href={a.url} target="_blank" rel="noopener noreferrer" className="small">{a.url}</a>
                <div className="muted small">{fmtWhen(a.created_at)} · {a.status === "queued" ? "queued (runs when research credits allow)" : a.status}{a.category ? ` · ${a.category}` : ""}{a.queued_by === "system" ? " · test run" : ""}{a.ai ? " · AI read" : ""}{a.error ? ` · ${a.error}` : ""}</div>
              </div>
              {a.status === "ok" && (
                <button className="btn small" onClick={async () => setOpen(open?.id === a.id ? null : await api(`/api/inspiration/${a.id}`))}>
                  {open?.id === a.id ? "Close" : "Open"}
                </button>
              )}
            </div>
            {open?.id === a.id && (
              <div className="why">
                {open.ai && (
                  <div className="ai-read" style={{ marginBottom: 12 }}>
                    <p className="small"><Label kind="ai-suggested" /> What it means for Jay Society</p>
                    <p><b>Why it works:</b> {(open.ai.why_it_works || []).join("; ")}</p>
                    <p><b>Mechanism:</b> {open.ai.mechanism}</p>
                    {open.ai.cultural_context && open.ai.cultural_context !== "none" && <p><b>Context:</b> {open.ai.cultural_context}</p>}
                    <p><b>Fit for your viewer:</b> {Math.round((open.ai.viewer_fit || 0) * 100)}% · {open.ai.fit_reason}</p>
                    {open.ai.adaptation && (
                      <>
                        <p><b>Your version:</b> {open.ai.adaptation.title}. {open.ai.adaptation.record}</p>
                        {open.ai.adaptation.hook && <p><b>Hook:</b> {open.ai.adaptation.hook}</p>}
                        {open.ai.adaptation.scenes?.length > 0 && <ol className="steps-list small">{open.ai.adaptation.scenes.map((x: string, k: number) => <li key={k}>{x}</li>)}</ol>}
                        {open.ai.adaptation.differs && <p className="small"><b>How it differs:</b> {open.ai.adaptation.differs}</p>}
                      </>
                    )}
                    {open.ai.do_not_copy?.length > 0 && <p className="muted small">Don&apos;t copy: {open.ai.do_not_copy.join("; ")}</p>}
                  </div>
                )}
                <p className="small"><Label kind="ai-suggested" /> vidIQ&apos;s breakdown</p>
                <div className="pre small">{open.text}</div>
                {open.summary?.comparables?.length > 0 && (
                  <>
                    <h3 style={{ marginTop: 12 }}>Similar breakout videos</h3>
                    <div className="cols">{open.summary.comparables.map((b: Breakout) => <BreakoutCard key={b.video_id} b={b} />)}</div>
                  </>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}
