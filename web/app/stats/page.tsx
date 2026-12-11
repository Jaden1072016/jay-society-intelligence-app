"use client";
import { useEffect, useState } from "react";
import ColumnChart from "@/components/ColumnChart";
import Shell from "@/components/Shell";
import { Bars, Card, Empty, ErrorNote, Loading } from "@/components/ui";
import { api, fmtDate, fmtNum, fmtPct, fmtWhen } from "@/lib/api";

const COUNTRY: Record<string, string> = { US: "United States", GB: "United Kingdom", CA: "Canada", DZ: "Algeria", MM: "Myanmar", IQ: "Iraq", MN: "Mongolia", NG: "Nigeria", BR: "Brazil", CO: "Colombia", UG: "Uganda", MX: "Mexico" };

export default function Stats() {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const [comments, setComments] = useState<any[] | null>(null);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [pm, setPm] = useState<Record<string, any>>({});
  const [openV, setOpenV] = useState<string | null>(null);
  async function toggle(id: string) {
    if (openV === id) return setOpenV(null);
    setOpenV(id);
    if (!pm[id]) {
      try { const r = await api(`/api/posts/${id}/postmortem`); setPm((p) => ({ ...p, [id]: r })); } catch { setPm((p) => ({ ...p, [id]: { lines: ["Not enough data yet."] } })); }
    }
  }
  useEffect(() => {
    api("/api/settings").then((st) => setLabels(Object.fromEntries(Object.entries(st.categories || {}).map(([k, v]: any) => [k, v.label])))).catch(() => {});
    api("/api/analytics").then(setD).catch(setErr);
    api<any[]>("/api/comments").then(setComments).catch(() => setComments([]));
  }, []);
  const s = d?.snapshot;
  const daily: any[] = (d?.daily || []).slice(-30);
  const target = d?.audience_profile;
  const us = s?.audience_countries?.find((c: any) => c.key === "US")?.pct;
  return (
    <Shell title="Stats">
      <p className="muted small"><a href="/lab">Algorithm lab →</a> experiments (4 PM vs 7 PM, short vs long) and where your views come from.</p>
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && !s && <Empty title="No account data yet">Connect TikTok and run a collection from More.</Empty>}
      {s && (
        <div className="cols">
          <div className="stats3">
            <div><b>{fmtNum(s.followers)}</b><span>followers</span></div>
            <div><b>{fmtNum(s.total_likes)}</b><span>total likes</span></div>
            <div><b>{fmtNum(s.videos)}</b><span>videos</span></div>
          </div>
          <p className="muted small center">Updated {fmtWhen(s.observed_at)}. TikTok reports with a 24-48 hour delay.</p>
          {daily.length > 0 && (
            <Card>
              <h3>Daily views</h3>
              <ColumnChart label="Daily video views, last 30 days" data={daily.map((x) => ({ x: fmtDate(x.date), y: x.views }))} />
            </Card>
          )}
          <Card>
            <h3>Your videos</h3>
            <p className="muted small">Tap a video for its post-mortem.</p>
            <ul className="list compact">
              {d.videos.slice(0, 20).map((v: any) => (
                <li key={v.item_id} onClick={() => toggle(v.item_id)} style={{ cursor: "pointer" }}>
                  <div className="small clamp">{v.caption || "(no caption)"}</div>
                  <div className="row small muted">
                    <span>{fmtNum(v.views)} views</span>
                    <span>{fmtPct(v.completion)} finished</span>
                    <span>{v.avg_watch != null ? `${v.avg_watch.toFixed(1)}s avg` : ""}</span>
                    <span className="grow" />
                    <span>{fmtDate(v.create_time)}</span>
                  </div>
                  {openV === v.item_id && (
                    <div className="why small">
                      {!pm[v.item_id] ? "Loading…" : (
                        <ul className="evidence">{pm[v.item_id].lines.map((l: string) => <li key={l}>{l}</li>)}</ul>
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </Card>
          {Object.keys(d.categories.categories || {}).length > 0 && (
            <Card>
              <h3>What works for you</h3>
              <ul className="list compact">
                {Object.entries(d.categories.categories as Record<string, any>)
                  .sort((a, b) => (b[1].index ?? 0) - (a[1].index ?? 0))
                  .map(([k, c]) => (
                    <li key={k} className="row">
                      <span className="grow">{labels[k] || k}</span>
                      <span className="small muted">{c.n} post{c.n === 1 ? "" : "s"}</span>
                      <b className={c.index >= 1 ? "up" : "down"}>{c.index ?? "n/a"}x</b>
                    </li>
                  ))}
              </ul>
              <p className="muted small">Median views by category compared with your overall median. Categories are estimated from captions.</p>
            </Card>
          )}
          <Card>
            <h3>Who follows you</h3>
            {s.audience_ages && <Bars rows={s.audience_ages} />}
            {s.audience_countries && <Bars rows={s.audience_countries.slice(0, 6).map((c: any) => ({ key: COUNTRY[c.key] || c.key, pct: c.pct }))} />}
            {s.audience_genders && <Bars rows={s.audience_genders} />}
            {target && us !== undefined && (
              <p className="small">
                Target: US, {target.age_range?.[0]}-{target.age_range?.[1]}. Right now {fmtPct(us)} of followers are in the US.
              </p>
            )}
          </Card>
          {comments && comments.length > 0 && (
            <Card>
              <h3>Questions and ideas from comments</h3>
              <ul className="list compact">
                {comments.slice(0, 10).map((c, i) => (
                  <li key={i} className="small">{c.is_question ? "❓ " : ""}{c.text}</li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      )}
    </Shell>
  );
}
