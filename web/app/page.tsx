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
  sound: { name: string; artist?: string; rank?: number; note?: string; label?: string } | null; post_time_et: string | null; status: string;
  evidence_level?: "researched" | "speculative" | null;
  details?: Details | null;
  feedback?: { id: number; kind: string }[];
};
type Inspiration = {
  url: string | null; handle: string; followers: number | null; views: number | null; outlier_score: number | null;
  creator_median: number | null; duration_s: number | null; posted_at: string | null; concept: string | null;
  type?: string; engine?: string;
};
type Signal = { text: string; label: string; url?: string; examples?: string[] };
type Details = {
  concept: string; template?: string | null; category_label: string; why_fit: string[]; opportunity: string;
  instructions: string[]; duration: string | null; caption: string; caption_label: string; pattern?: boolean;
  freshness: { newest_breakout_posted?: string | null; newest_age_days?: number | null; researched_at?: string | null };
  inspiration: Inspiration[];
  record?: string; entertainment?: string; why_audience?: string; why_return?: string; hook?: string;
  trend_evidence?: Signal[]; influencer_patterns?: Signal[];
  keywords?: { keyword: string; label: string; source: string }[];
  seo_removed?: { tag?: string; keyword?: string; why: string }[];
  target?: Target | null; beats?: string[]; differs?: string | null; feedback_applied?: string[];
  post_time?: { slot_et: string; label: string; confidence: string; why: string[] } | null;
  source?: "ai" | "library"; source_label?: string; trial?: boolean;
  ai_read?: {
    angle: string; cultural_context: string; humor_mechanism: string; viewer_note: string; caption_options: string[];
    sensitivity: string; seo_flags: { tag?: string; keyword?: string; why: string }[]; applied: boolean;
  };
};
type Target = {
  url: string; handle: string; views: number; outlier_score: number; age_days: number; kind: string; subject: string;
  opportunity: string; opportunity_label: string; angle: string; rules: string[]; type?: string;
};
const FEEDBACK: [string, string][] = [
  ["would_record", "I would record this"], ["not_my_style", "Not my style"], ["wrong_audience", "Wrong audience"],
  ["too_generic", "Too generic"], ["already_done", "Already done this"], ["save_for_later", "Save for later"],
];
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
  own_history: "Your history", competition: "Room to win",
  fit: "Brand + viewer fit", recency: "Recency", replicability: "Replicable by a small creator",
  small_creator: "Small-creator signal", evidence: "Evidence",
  brand_relevance: "Brand relevance", viewer_alignment: "Ideal-viewer alignment", originality: "Originality",
  personality: "Personality-driven", breakout_strength: "Breakout strength",
  evidence_quality: "Evidence quality", feasibility: "Production feasibility", follower_conversion: "Follower conversion (estimate)",
};

function ago(iso?: string | null) {
  if (!iso) return null;
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  return days <= 0 ? "today" : days === 1 ? "1 day ago" : `${days} days ago`;
}

function Inspirations({ items }: { items: Inspiration[] }) {
  if (!items.length) return null;
  return (
    <ul className="comps" aria-label="Inspiration videos">
      {items.map((c, k) => (
        <li key={k}>
          <span className="score sm" title="Views compared with this creator's usual (median) views">
            {c.outlier_score != null ? `${c.outlier_score}x` : "?"}
          </span>
          <div className="grow">
            <strong>@{c.handle}</strong>{" "}
            <span className="muted">
              {fmtNum(c.followers)} followers · {fmtNum(c.views)} views vs {fmtNum(c.creator_median)} usual
              {c.duration_s ? ` · ${Math.round(c.duration_s)}s` : ""}{c.posted_at ? ` · ${ago(c.posted_at)}` : ""}
            </span>
            {c.type && <div className="small"><span className="chip ok">{c.type}</span></div>}
            {c.concept && <div className="small clamp">{c.concept}</div>}
          </div>
          {c.url && <a href={c.url} target="_blank" rel="noopener noreferrer">Watch</a>}
        </li>
      ))}
    </ul>
  );
}

function Signals({ items }: { items?: Signal[] }) {
  if (!items?.length) return null;
  return (
    <ul className="ticks">
      {items.map((t, k) => (
        <li key={k}>
          <Label kind={t.label} /> {t.text}
          {t.url && <> <a href={t.url} target="_blank" rel="noopener noreferrer">open</a></>}
          {(t.examples || []).slice(0, 2).map((u, j) => (
            <span key={j}> <a href={u} target="_blank" rel="noopener noreferrer">example {j + 1}</a></span>
          ))}
        </li>
      ))}
    </ul>
  );
}

function Brief({ i }: { i: Idea }) {
  const b = i.details!;
  const tags = (i.hashtags || []).map((h) => h.tag).join(" ");
  const v4 = !!b.record;
  return (
    <div className="brief">
      {v4 && (
        <div className="brief-sec">
          <h4>What to record <Label kind="ai-suggested" /></h4>
          <p>{b.record}</p>
          {b.entertainment && <p><b>Why it entertains:</b> {b.entertainment}</p>}
          {b.why_return && <p><b>Why viewers come back:</b> {b.why_return}</p>}
          {b.differs && <p><b>How yours differs from the proof:</b> {b.differs}</p>}
        </div>
      )}
      {b.target && (
        <div className="brief-sec">
          <h4>The video to react to <Label kind="measured" /></h4>
          <p>
            <a href={b.target.url} target="_blank" rel="noopener noreferrer">@{b.target.handle}: {b.target.subject}</a>
          </p>
          <p>{b.target.opportunity} <span className="muted small">({b.target.opportunity_label})</span></p>
          <p><b>Your angle:</b> {b.target.angle} <Label kind="ai-suggested" /></p>
          <ul className="ticks small">{b.target.rules.map((r, k) => <li key={k}>{r}</li>)}</ul>
        </div>
      )}
      {!!b.beats?.length && (
        <div className="brief-sec">
          <h4>Specific scenes <Label kind="ai-suggested" /></h4>
          <ul className="ticks">{b.beats.map((x, k) => <li key={k}>{x}</li>)}</ul>
        </div>
      )}
      {b.ai_read && <AIRead r={b.ai_read} />}
      <div className="brief-sec">
        <h4>Why it fits Jay Society</h4>
        <ul className="ticks">{b.why_fit.map((w, k) => <li key={k}>{w}</li>)}</ul>
      </div>
      <div className="brief-sec">
        <h4>{v4 ? "Original creators who prove it" : "The opportunity"} <Label kind={i.evidence_level === "researched" ? "measured" : "hypothesis"} /></h4>
        <p>{b.opportunity}</p>
        <Inspirations items={b.inspiration} />
      </div>
      {!!b.trend_evidence?.length && (
        <div className="brief-sec">
          <h4>Trends that support it</h4>
          <Signals items={b.trend_evidence} />
        </div>
      )}
      {!!b.influencer_patterns?.length && (
        <div className="brief-sec">
          <h4>What the big creators are doing <span className="muted small">(context, not a view target)</span></h4>
          <Signals items={b.influencer_patterns} />
        </div>
      )}
      {i.hook && (
        <div className="brief-sec">
          <h4>Hook (first 3 seconds) <Label kind="ai-suggested" /></h4>
          <p>{i.hook}</p>
        </div>
      )}
      {!!b.instructions?.length && (
        <div className="brief-sec">
          <h4>{v4 ? "How to execute it" : "How to record it"}</h4>
          <ol className="steps-list">{b.instructions.map((s, k) => <li key={k}>{s}</li>)}</ol>
        </div>
      )}
      <dl className="kv">
        {b.duration && (<><dt>Length</dt><dd>{b.duration}</dd></>)}
        <dt>Caption</dt>
        <dd>{b.caption} <CopyButton text={b.caption} /> <span className="muted small">{b.caption_label}</span></dd>
        {b.keywords?.length ? (
          <><dt>Keywords</dt><dd>{b.keywords.map((k, j) => <span key={j}>{j ? " · " : ""}{k.keyword} <Label kind={k.label} /></span>)}</dd></>
        ) : !!i.keywords?.length && (<><dt>Keywords</dt><dd>{i.keywords.join(" · ")} <Label kind="measured" /></dd></>)}
        {tags && (<><dt>Hashtags</dt><dd>{tags} <CopyButton text={tags} />
          {!!b.seo_removed?.length && (
            <div className="muted small">Removed as not about this video: {b.seo_removed.slice(0, 6).map((x) => x.tag || x.keyword).join(", ")}</div>
          )}</dd></>)}
        {i.sound && (
          <>
            <dt>Sound</dt>
            <dd>
              {i.sound.name}{i.sound.artist ? ` by ${i.sound.artist}` : ""} {i.sound.label && <Label kind={i.sound.label} />}
              {i.sound.note && <div className="muted small">{i.sound.note}</div>}
            </dd>
          </>
        )}
        {i.post_time_et && (
          <>
            <dt>Post at</dt>
            <dd>
              {fmtSlot(i.post_time_et)} ET {b.post_time && <Label kind={b.post_time.label} />}
              {b.post_time && (
                <details className="small">
                  <summary>Why this time?</summary>
                  <ul className="ticks">{b.post_time.why.map((w, k) => <li key={k}>{w}</li>)}</ul>
                </details>
              )}
            </dd>
          </>
        )}
        {!!b.feedback_applied?.length && (<><dt>Your feedback</dt><dd className="small">{b.feedback_applied.join("; ")}</dd></>)}
        <dt>Confidence</dt>
        <dd>
          <Confidence level={i.confidence} />{" "}
          <span className="muted small">
            {b.freshness?.newest_breakout_posted ? `newest evidence posted ${ago(b.freshness.newest_breakout_posted)}` : "no evidence video"}
            {b.freshness?.researched_at ? `, researched ${ago(b.freshness.researched_at)}` : ""}
          </span>
        </dd>
      </dl>
    </div>
  );
}
function AIRead({ r }: { r: NonNullable<Details["ai_read"]> }) {
  const none = (x: string) => !x || x.trim().toLowerCase() === "none";
  return (
    <div className="brief-sec ai-read">
      <h4>AI read <Label kind="ai-suggested" /></h4>
      <p><b>How to play it:</b> {r.angle}</p>
      <p><b>Why it&apos;s funny:</b> {r.humor_mechanism}</p>
      {!none(r.cultural_context) && <p><b>Context viewers need:</b> {r.cultural_context}</p>}
      <p><b>Ideal viewer:</b> {r.viewer_note}</p>
      {!none(r.sensitivity) && <p className="down small"><b>Careful:</b> {r.sensitivity}</p>}
      {r.caption_options?.length > 0 && (
        <ul className="list compact small">
          {r.caption_options.map((c, k) => <li key={k} className="row"><span className="grow">{c}</span><CopyButton text={c} /></li>)}
        </ul>
      )}
      {r.seo_flags?.length > 0 && (
        <p className="muted small">
          {r.applied ? "Removed" : "Would remove"}: {r.seo_flags.map((f) => `${f.tag || f.keyword} (${f.why})`).join("; ")}
          {!r.applied && " · compare mode: shown, not applied yet"}
        </p>
      )}
    </div>
  );
}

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
  const [storageMsg, setStorageMsg] = useState<string | null>(null);
  const load = useCallback(() => api<Today>("/api/today").then(setD).catch(setErr), []);
  useEffect(() => {
    load();
    api<any>("/api/studio/status").then((s) => setStorageMsg(s.storage?.level !== "ok" ? s.storage?.message : null)).catch(() => {});
  }, [load]);

  async function makeIt(i: Idea) {
    const p = await api<{ id: number }>("/api/studio/packages", { method: "POST", body: { idea_id: i.id } });
    location.href = `/studio?pkg=${p.id}`;
  }

  async function sendFeedback(i: Idea, kind: string) {
    const existing = (i.feedback || []).find((f) => f.kind === kind);
    if (existing) {
      await api(`/api/feedback/${existing.id}`, { method: "DELETE" });
    } else {
      await api(`/api/ideas/${i.id}/feedback`, { method: "POST", body: { kind } });
    }
    load();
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
      {storageMsg && <div className="note"><a href="/studio">{storageMsg}</a></div>}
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

          {d.run && d.run.inputs.algorithm === "radar-4" && (
            <p className="muted small">
              {d.run.inputs.researched_ideas} idea{d.run.inputs.researched_ideas === 1 ? "" : "s"} backed by original creators ·
              built {fmtWhen(d.run.built_at)} from {d.run.inputs.engines?.original || 0} original-creator videos
              ({d.run.inputs.original_creators} creators); {d.run.inputs.engines?.culture || 0} reposted clips, edits and
              compilations used only as trend context
              {d.run.inputs.categories_with_original_proof?.length ? ` · proof so far in: ${d.run.inputs.categories_with_original_proof.map((c: string) => d.category_labels[c] || c).join(", ")}` : ""}
            </p>
          )}
          {d.run && d.run.inputs.algorithm === "radar-3" && (
            <p className="muted small">
              {d.run.inputs.researched_ideas} researched{d.run.inputs.speculative_ideas ? ` + ${d.run.inputs.speculative_ideas} speculative` : ""} ·
              built {fmtWhen(d.run.built_at)} from {d.run.inputs.eligible_breakouts} on-brand breakout videos
              {Object.values(d.run.inputs.rejected || {}).length
                ? ` (${Object.values(d.run.inputs.rejected as Record<string, number>).reduce((a, b) => a + b, 0)} off-brand or off-audience videos filtered out)`
                : ""}
              {d.run.inputs.researched_categories?.length ? ` · researched: ${d.run.inputs.researched_categories.map((c: string) => d.category_labels[c] || c).join(", ")}` : ""}
            </p>
          )}
          {d.run && ["radar-3", "radar-4"].includes(d.run.inputs.algorithm) && ideas.length === 0 && (
            <Empty title="Nothing passed today's checks">
              No idea met the brand, ideal-viewer and evidence requirements today. Category research continues daily
              within the vidIQ credit plan; ideas appear here once real breakout videos back them.
            </Empty>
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
                  {i.evidence_level === "researched" && (
                    <span className="chip ok" title="Backed by real breakout videos">
                      {i.kind === "original_format" ? "Original creators" : "Researched"}{i.details?.inspiration?.length ? ` · ${new Set(i.details.inspiration.map((x) => x.handle)).size}` : ""}
                    </span>
                  )}
                  {i.evidence_level === "speculative" && (
                    <span className="chip warn" title="Fits your brand but no breakout video backs it yet">Speculative</span>
                  )}
                  {!i.evidence_level && <span className="chip ghost">{KIND[i.kind] || i.kind}</span>}
                  {i.details?.source === "ai" && (
                    <span className="chip ghost" title={i.details.source_label}>{i.details.trial ? "AI concept (trial)" : "AI concept"}</span>
                  )}
                  <span className="score" title="Opportunity score (0-100)">{Math.round(i.score)}</span>
                </div>
                <h2>{i.title}</h2>
                <p className="action">{i.action}</p>
                {i.details ? (
                  <Brief i={i} />
                ) : (
                  <>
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
                  </>
                )}
                <div className="row gap">
                  <button className="btn small ghost" onClick={() => setOpen(isOpen ? null : i.id)} aria-expanded={isOpen}>
                    {isOpen ? "Hide score" : "Score details"}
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
                {i.details && (
                  <div className="feedback" role="group" aria-label="Your feedback on this idea">
                    {FEEDBACK.map(([k, label]) => {
                      const on = (i.feedback || []).some((f) => f.kind === k);
                      return (
                        <button key={k} className={`btn small ${on ? "on" : "ghost"}`} aria-pressed={on}
                          onClick={() => sendFeedback(i, k)}>{label}</button>
                      );
                    })}
                  </div>
                )}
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
                      Only original-creator formats that pass the brand checks are scored. Unknown dimensions are left out of
                      the score (shown as n/a) and lower the confidence; ideal-viewer alignment is inferred, never measured.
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
