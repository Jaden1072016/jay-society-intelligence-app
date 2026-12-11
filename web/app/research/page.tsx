"use client";
import { useEffect, useState } from "react";
import ColumnChart from "@/components/ColumnChart";
import Shell from "@/components/Shell";
import { Card, Confidence, CopyButton, Empty, ErrorNote, Label, Loading, Tabs } from "@/components/ui";
import { api, fmtNum, fmtSlot } from "@/lib/api";

const TABS = [
  { key: "keywords", label: "Keywords" },
  { key: "hashtags", label: "Hashtags" },
  { key: "sounds", label: "Sounds" },
  { key: "timing", label: "Timing" },
];

export default function Research() {
  const [tab, setTab] = useState("keywords");
  useEffect(() => {
    const t = new URLSearchParams(location.search).get("tab");
    if (t && TABS.some((x) => x.key === t)) setTab(t);
  }, []);
  return (
    <Shell title="Research">
      <Tabs tabs={TABS} value={tab} onChange={(k) => { setTab(k); history.replaceState(null, "", `?tab=${k}`); }} />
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
          <p className="muted small"><Label kind="hypothesis" /> TikTok doesn&apos;t say which timezone these hours use; we assume UTC until verified.</p>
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
