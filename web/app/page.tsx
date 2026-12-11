"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, Confidence, CopyButton, Empty, ErrorNote, Label, Loading } from "@/components/ui";
import { api, fmtNum, fmtSlot, fmtWhen, todayET } from "@/lib/api";

type Comp = { value: number | null; weight: number; label: string };
type Idea = {
  id: number; rank: number; category: string; kind: string; title: string; action: string; hook: string | null;
  score: number; confidence: string; components: Record<string, Comp>;
  evidence: { text: string; label: string; source: string; ref?: string; kind?: string; items?: Comparable[] }[];
  hashtags: { tag: string; posts: number | null; size: string }[] | null; keywords: string[] | null;
  sound: { name: string; artist: string; rank: number } | null; post_time_et: string | null; status: string;
};
type Comparable = {
  video_id: string; handle: string; url: string | null; views: number | null; outlier_score: number | null;
  followers: number | null; concept: string | null; hook_visual: string | null; duration_s: number | null;
};
type Today = {
  run: { date_et: string; built_at: string; inputs: Record<string, any> } | null;
  ideas: Idea[];
  timing: { best_window_et: string | null; experiment_slots_et: string[]; confidence: string; notes: string[] } | null;
  account: { followers: number | null; videos: number | null; observed_at: string } | null;
  last7: Record<string, number | null> | null;
  prev7: Record<string, number | null> | null;
  last_job: { status: string; started_at: string; finished_at: string | null } | null;
  category_labels: Record<string, string>;
};

const COMP_NAMES: Record<string, string> = {
  trend_momentum: "Trend momentum", creator_breakout: "Creator breakout", audience_relevance: "Audience fit",
  own_history: "Your history", competition: "Room to win", feasibility: "Easy to make",
};
const KIND: Record<string, string> = {
  search_trend: "Search trend", sound: "Sound", creator_format: "Creator format", own_winner: "Your winner", breakout_format: "Breakout format",
};

function Comparables({ items }: { items: Comparable[] }) {
  if (!items.length) return null;
  return (
    <ul className="comps" aria-label="Comparable videos">
      {items.slice(0, 3).map((c) => (
        <li key={c.video_id}>
          <span className="score sm">{c.outlier_score != null ? `${c.outlier_score}x` : "?"}</span>
          <div className="grow">
            <strong>@{c.handle}</strong>{" "}
            <span className="muted">{fmtNum(c.views)} views · {fmtNum(c.followers)} followers</span>
            {c.concept && <div className="small clamp">{c.concept}</div>}
          </div>
          {c.url && <a href={c.url} target="_blank" rel="noopener noreferrer">Watch</a>}
        </li>
      ))}
    </ul>
  );
}

function delta(a?: number | null, b?: number | null) {
  if (a == null || b == null || b === 0) return null;
  return Math.round(((a - b) / b) * 100);
}

export default function TodayPage() {
  const [d, setD] = useState<Today | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [showDismissed, setShowDismissed] = useState(false);
  const load = useCallback(() => api<Today>("/api/today").then(setD).catch(setErr), []);
  useEffect(() => {
    load();
  }, [load]);

  async function makeIt(i: Idea) {
    const p = await api<{ id: number }>("/api/studio/packages", { method: "POST", body: { idea_id: i.id } });
    location.href = `/studio?pkg=${p.id}`;
  }

  async function setStatus(i: Idea, status: string) {
    const updated = await api<Idea>(`/api/ideas/${i.id}`, { method: "PATCH", body: { status } });
    setD((p) => (p ? { ...p, ideas: p.ideas.map((x) => (x.id === i.id ? updated : x)) } : p));
  }

  const views = d?.last7?.views;
  const dv = delta(views, d?.prev7?.views);
  const ideas = (d?.ideas || []).filter((i) => showDismissed || i.status !== "dismissed");
  const nextSlot = d?.timing?.best_window_et || d?.timing?.experiment_slots_et?.[0];

  return (
    <Shell>
      <div className="hello">
        <p className="muted">{todayET()}</p>
        <h1>Today&apos;s plan</h1>
      </div>
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && (
        <>
          <div className="stats3">
            <div>
              <b>{fmtNum(d.account?.followers)}</b>
              <span>followers</span>
            </div>
            <div>
              <b>{fmtNum(views)}</b>
              <span>
                views, 7 days{" "}
                {dv !== null && <em className={dv >= 0 ? "up" : "down"}>{dv >= 0 ? "+" : ""}{dv}%</em>}
              </span>
            </div>
            <div>
              <b>{nextSlot ? fmtSlot(nextSlot) : "n/a"}</b>
              <span>best post time</span>
            </div>
          </div>

          {!d.run && (
            <Empty title="No radar yet">
              The first Content Radar is built after the first data collection. Connect TikTok under{" "}
              <Link href="/more">More → Connections</Link>, then run a collection.
            </Empty>
          )}

          {d.run && (
            <p className="muted small">
              {ideas.length} ideas · built {fmtWhen(d.run.built_at)} from {d.run.inputs.keywords_scored} keywords,{" "}
              {d.run.inputs.sounds} sounds, {(d.run.inputs.breakout_posts ?? 0) + (d.run.inputs.creator_breakouts ?? 0)} breakout videos and your {d.run.inputs.own_videos} videos
            </p>
          )}

          <div className="cols">
          {ideas.map((i) => {
            const isOpen = open === i.id;
            const tags = (i.hashtags || []).map((h) => h.tag).join(" ");
            const comps = i.evidence.find((e) => e.kind === "comparables")?.items || [];
            const evidence = i.evidence.filter((e) => e.kind !== "comparables" && e.kind !== "comparable");
            const isTemplate = (i.hook || "").startsWith("Template:");
            return (
              <Card key={i.id} className={"idea" + (i.status === "dismissed" ? " dim" : "")}>
                <div className="idea-head">
                  <span className="rank">{i.rank}</span>
                  <span className="chip">{d.category_labels[i.category] || i.category}</span>
                  <span className="chip ghost">{KIND[i.kind] || i.kind}</span>
                  <span className="score" title="Opportunity score (0-100)">{Math.round(i.score)}</span>
                </div>
                <h2>{i.title}</h2>
                <p className="action">{i.action}</p>
                {i.hook && (
                  <p className="hook">
                    <span className="hook-k">Hook</span> {isTemplate ? i.hook!.replace(/^Template:\s*/, "") : i.hook}{" "}
                    <Label kind={isTemplate ? "template" : "ai-suggested"} />
                  </p>
                )}
                <div className="idea-meta">
                  {i.post_time_et && <span>Post {fmtSlot(i.post_time_et)} ET</span>}
                  <Confidence level={i.confidence} />
                  <span>{comps.length ? `${comps.length} comparable video${comps.length === 1 ? "" : "s"}` : "no comparable yet"}</span>
                </div>
                <Comparables items={comps} />
                {tags && (
                  <div className="tags">
                    <span>{tags}</span>
                    <CopyButton text={tags} />
                  </div>
                )}
                <div className="row gap">
                  <button className="btn small ghost" onClick={() => setOpen(isOpen ? null : i.id)} aria-expanded={isOpen}>
                    {isOpen ? "Hide why" : "Why this?"}
                  </button>
                  <span className="spacer" />
                  <button className="btn small primary" onClick={() => makeIt(i)}>Make this</button>
                  {i.status !== "saved" ? (
                    <button className="btn small" onClick={() => setStatus(i, "saved")}>Save</button>
                  ) : (
                    <button className="btn small on" onClick={() => setStatus(i, "new")}>Saved</button>
                  )}
                  {i.status !== "dismissed" ? (
                    <button className="btn small ghost" onClick={() => setStatus(i, "dismissed")}>Skip</button>
                  ) : (
                    <button className="btn small ghost" onClick={() => setStatus(i, "new")}>Restore</button>
                  )}
                </div>
                {isOpen && (
                  <div className="why">
                    <ul className="evidence">
                      {evidence.map((e, k) => (
                        <li key={k}>
                          <Label kind={e.label} /> {e.text}
                          {e.ref && (
                            <>
                              {" "}
                              <a href={e.ref} target="_blank" rel="noopener noreferrer">open</a>
                            </>
                          )}
                          <small className="muted"> · {e.source}</small>
                        </li>
                      ))}
                    </ul>
                    <table className="breakdown">
                      <tbody>
                        {Object.entries(i.components).map(([k, c]) => (
                          <tr key={k} className={c.value === null ? "missing" : ""}>
                            <th>{COMP_NAMES[k] || k}</th>
                            <td className="bar">
                              <span style={{ width: `${(c.value ?? 0) * 100}%` }} />
                            </td>
                            <td>{c.value === null ? "n/a" : Math.round(c.value * 100)}</td>
                            <td className="muted">{Math.round(c.weight * 100)}%</td>
                            <td><Label kind={c.label} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p className="muted small">
                      Components with no data are left out and the rest re-weighted, which lowers confidence.
                    </p>
                  </div>
                )}
              </Card>
            );
          })}
          </div>
          {d.ideas.some((i) => i.status === "dismissed") && (
            <button className="btn small ghost" onClick={() => setShowDismissed((s) => !s)}>
              {showDismissed ? "Hide skipped" : "Show skipped"}
            </button>
          )}
          {d.timing && (
            <Card>
              <h3>When to post</h3>
              <p>
                {d.timing.best_window_et ? (
                  <>Best measured window: <b>{fmtSlot(d.timing.best_window_et)} ET</b>. </>
                ) : null}
                Test slots: {d.timing.experiment_slots_et.map(fmtSlot).join(" and ")} ET.
              </p>
              <p className="muted small">Confidence: {d.timing.confidence}. <Link href="/research?tab=timing">Details</Link></p>
            </Card>
          )}
          {d.last_job && (
            <p className="muted small center">
              Last data refresh {fmtWhen(d.last_job.finished_at || d.last_job.started_at)} ({d.last_job.status})
            </p>
          )}
        </>
      )}
    </Shell>
  );
}
