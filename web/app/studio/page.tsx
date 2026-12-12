"use client";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, CopyButton, Empty, ErrorNote, Label, Loading } from "@/components/ui";
import { api, fmtDateTime, fmtDur, fmtNum, fmtWhen, uploadVideo } from "@/lib/api";

const FLOW = ["uploaded", "researched", "edited", "rendered", "awaiting_approval", "approved", "queued", "needs_manual_finish", "confirmed_published"];
const STATE_TEXT: Record<string, string> = {
  uploaded: "Uploaded", researched: "Researched", edited: "Edited", rendered: "Rendered", awaiting_approval: "Needs your approval",
  approved: "Approved", queued: "Scheduled", dispatching: "Dispatching", provider_accepted: "Accepted", needs_manual_finish: "Time to post",
  failed: "Failed", unknown: "Unknown", confirmed_published: "Published", archived: "Archived",
};
const COMP: Record<string, string> = {
  entertainment: "Entertainment", hook: "Hook", similarity: "Like breakouts", intensity: "Intensity", coherence: "Clean cut", target_fit: "Length fit",
};

export default function Studio() {
  const [pkgId, setPkgId] = useState<number | null>(null);
  useEffect(() => {
    const p = new URLSearchParams(location.search).get("pkg");
    if (p) setPkgId(Number(p));
  }, []);
  const go = (id: number | null) => {
    setPkgId(id);
    history.replaceState(null, "", id ? `?pkg=${id}` : location.pathname);
    window.scrollTo(0, 0);
  };
  return (
    <Shell title="Studio">
      {pkgId ? <PackageView id={pkgId} onBack={() => go(null)} /> : <Overview onOpen={go} />}
    </Shell>
  );
}

function StatusCard({ st, reload }: { st: any; reload: () => void }) {
  const [err, setErr] = useState<unknown>(null);
  return (
    <Card>
      <h3>Studio setup</h3>
      <ul className="list compact small">
        <li className="row">
          <span className="grow">Video processing (analysis, clipping, rendering)</span>
          {st.processing_enabled ? <span className="badge ok">on</span> : <span className="badge warn">off</span>}
          <button className="btn small" onClick={async () => {
            if (!st.processing_enabled && !confirm("Turn on video processing? It runs FFmpeg on the existing jsi-app service (no new service). A 30-60 s clip takes about a minute of CPU, which costs well under one cent on Railway.")) return;
            try { await api("/api/settings/media_processing_enabled", { method: "PUT", body: !st.processing_enabled }); reload(); } catch (e) { setErr(e); }
          }}>{st.processing_enabled ? "Turn off" : "Turn on"}</button>
        </li>
        <li>
          <div className="row">
            <span className="grow">Storage</span>
            {st.storage_persistent ? <span className="badge ok">persistent</span> : <span className="badge warn">temporary</span>}
          </div>
          {st.storage && <StorageBar s={st.storage} />}
        </li>
        <li className="row">
          <span className="grow">Humanizer</span>
          <span className={"badge " + (st.humanizer_ai ? "ok" : "")}>{st.humanizer_ai ? `rules + AI (shared AI budget, $${st.ai_monthly_usd_cap}/month cap)` : "rules only (AI layer off)"}</span>
        </li>
        <li className="row">
          <span className="grow">Posting</span>
          <span className="badge">manual: you post in TikTok</span>
        </li>
      </ul>
      {!st.storage_persistent && (
        <p className="note small">Uploads are on the app&apos;s temporary disk and disappear when the app restarts. The 5 GB volume keeps them once it is mounted.</p>
      )}
      <SelfTest />
      <p className="muted small">Originals, approved videos and finished exports are kept. Only scratch files and renders you replaced (after 3 days) are cleaned up automatically; originals are never deleted automatically.</p>
      <ErrorNote error={err} />
    </Card>
  );
}

export function StorageBar({ s }: { s: any }) {
  const gb = (b: number) => (b / 1024 ** 3).toFixed(b < 1024 ** 3 ? 2 : 1);
  return (
    <div className="small">
      <div className="meter" aria-label="Storage used"><span className={s.level === "ok" ? "" : s.level} style={{ width: `${Math.min(100, s.pct * 100)}%` }} /></div>
      <span className="muted">{gb(s.used_bytes)} GB used of {gb(s.capacity_bytes)} GB · {gb(s.free_bytes)} GB free</span>
      {s.message && <div className={s.level === "full" ? "error" : "note"}>{s.message}</div>}
    </div>
  );
}

function Overview({ onOpen }: { onOpen: (id: number) => void }) {
  const [st, setSt] = useState<any>(null);
  const [list, setList] = useState<any[] | null>(null);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [cat, setCat] = useState("");
  const [prog, setProg] = useState<number | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const load = useCallback(() => {
    api("/api/studio/status").then(setSt).catch(setErr);
    api<any[]>("/api/studio/packages").then(setList).catch(setErr);
  }, []);
  useEffect(() => {
    load();
    api("/api/settings").then((s) => setLabels(Object.fromEntries(Object.entries(s.categories || {}).map(([k, v]: any) => [k, v.label])))).catch(() => {});
  }, [load]);
  async function onFile(f: File | undefined) {
    if (!f) return;
    setErr(null);
    setProg(0);
    try {
      const r = await uploadVideo(f, cat, setProg);
      onOpen(r.package_id);
    } catch (e) { setErr(e); } finally { setProg(null); }
  }
  return (
    <div className="split">
      <div>
        <Card>
          <h3>New video</h3>
          <p className="small muted">Upload raw footage. JSI attaches research (keywords, hashtags, best time), finds the best clips and prepares a posting package for you to approve.</p>
          <select className="select" value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Category">
            <option value="">Category: decide from research</option>
            {Object.entries(labels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <input type="file" accept="video/mp4,video/quicktime,video/x-m4v,video/webm" disabled={prog !== null} onChange={(e) => onFile(e.target.files?.[0])} />
          {prog !== null && <p className="small">Uploading… {Math.round(prog * 100)}%</p>}
          <button className="btn ghost small" onClick={async () => {
            const p = await api("/api/studio/packages", { method: "POST", body: { category: cat || null } });
            onOpen(p.id);
          }}>Or start a package without a video</button>
          <ErrorNote error={err} />
        </Card>
        {!list && <Loading />}
        {list && !list.length && <Empty title="No packages yet">Upload a video, or tap Make this on a Today idea.</Empty>}
        <div className="cols">
          {list?.map((p) => (
            <Card key={p.id}>
              <div className="row">
                <strong className="grow clamp">{p.title}</strong>
                <span className={"state " + p.state}>{STATE_TEXT[p.state] || p.state}</span>
              </div>
              <p className="muted small">{labels[p.category] || p.category} · {fmtDateTime(p.scheduled_for)} · updated {fmtWhen(p.updated_at)}</p>
              {p.caption && <p className="small clamp">{p.caption}</p>}
              <button className="btn small" onClick={() => onOpen(p.id)}>Open</button>
            </Card>
          ))}
        </div>
      </div>
      <div>{st && <StatusCard st={st} reload={load} />}</div>
    </div>
  );
}

function Steps({ state }: { state: string }) {
  const i = FLOW.indexOf(state);
  return (
    <div className="steps" aria-label="Progress">
      {FLOW.map((s, k) => <span key={s} className={k < i ? "done" : k === i ? "now" : ""}>{STATE_TEXT[s]}</span>)}
    </div>
  );
}

function toLocalInput(iso: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  const off = d.getTimezoneOffset();
  return new Date(d.getTime() - off * 60000).toISOString().slice(0, 16);
}

function PackageView({ id, onBack }: { id: number; onBack: () => void }) {
  const [p, setP] = useState<any>(null);
  const [asset, setAsset] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [caption, setCaption] = useState("");
  const [tags, setTags] = useState("");
  const [sound, setSound] = useState("");
  const [when, setWhen] = useState("");
  const [suggest, setSuggest] = useState<any>(null);
  const [review, setReview] = useState<any>(null);
  const [clip, setClip] = useState<number | null>(null);
  const [enh, setEnh] = useState<string[]>([]);
  const [frame, setFrame] = useState("fill");
  const [jump, setJump] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const x = await api(`/api/studio/packages/${id}`);
      setP(x);
      setCaption(x.caption || "");
      setTags((x.hashtags || []).map((h: any) => h.tag || h).join(" "));
      setSound(x.sound?.name || "");
      setWhen(toLocalInput(x.scheduled_for));
      if (x.source) {
        const a = await api(`/api/studio/assets/${x.source.id}`);
        setAsset(a);
        if (a.clips?.length) setClip((c) => c ?? a.clips[0].id);
        if (!enh.length && a.analysis?.advice) setEnh(a.analysis.advice.filter((t: any) => t.default && t.key !== "reframe" && t.key !== "jumpcut").map((t: any) => t.key));
        if (a.analysis?.advice?.some((t: any) => t.key === "jumpcut" && t.default)) setJump(true);
      }
    } catch (e) { setErr(e); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  useEffect(() => {
    load();
    api("/api/studio/status").then(setSt).catch(() => {});
  }, [load]);
  // poll while analysis/render runs
  useEffect(() => {
    if (busy !== "analyze" && busy !== "render") return;
    const t = setInterval(async () => {
      const x = await api(`/api/studio/packages/${id}`);
      if (busy === "render" && x.render?.id !== p?.render?.id) { setBusy(null); load(); }
      if (busy === "analyze" && x.source) {
        const a = await api(`/api/studio/assets/${x.source.id}`);
        if (a.clips?.length || a.status === "failed") { setBusy(null); setAsset(a); load(); }
      }
    }, 3000);
    return () => clearInterval(t);
  }, [busy, id, load, p]);

  async function act(name: string, fn: () => Promise<any>, ok?: string) {
    setErr(null);
    setMsg(null);
    setBusy(name);
    try {
      const r = await fn();
      if (r && r.id === id && r.state) setP(r);
      if (ok) setMsg(ok);
      if (name !== "analyze" && name !== "render") { setBusy(null); load(); }
    } catch (e) { setErr(e); setBusy(null); }
  }
  const save = (body: object, ok = "Saved.") => act("save", () => api(`/api/studio/packages/${id}`, { method: "PATCH", body }), ok);

  if (!p) return err ? <ErrorNote error={err} /> : <Loading />;
  const video = p.render || p.source;
  const editable = !["dispatching", "confirmed_published", "archived"].includes(p.state);
  const r = p.research || {};
  return (
    <>
      <button className="btn small ghost" onClick={onBack}>← All packages</button>
      <div className="row" style={{ margin: "10px 0 0" }}>
        <h2 className="grow">{p.title}</h2>
        <span className={"state " + p.state}>{STATE_TEXT[p.state] || p.state}</span>
      </div>
      <Steps state={p.state} />
      {msg && <div className="note">{msg}</div>}
      <ErrorNote error={err} />
      {p.state === "needs_manual_finish" && (
        <Card className="idea">
          <h3>Time to post</h3>
          <p>Download the video, open TikTok, paste the caption and add the sound. JSI then confirms the post when it appears in your analytics.</p>
          <div className="row gap">
            {video && <a className="btn primary" href={video.file_url} download>Download video</a>}
            <CopyButton text={`${p.caption || ""} ${(p.hashtags || []).map((h: any) => h.tag).join(" ")}`.trim()} label="Copy caption + hashtags" />
            <button className="btn" onClick={() => act("posted", () => api(`/api/studio/packages/${id}/mark-posted`, { method: "POST" }), "Marked as posted.")}>I posted it</button>
          </div>
        </Card>
      )}
      <div className="split">
        <div>
          <Card>
            <h3>Video</h3>
            {video ? (
              <>
                <video className="preview" src={video.file_url} controls playsInline preload="metadata" />
                <p className="muted small">
                  {p.render ? "Rendered version" : "Original upload"} · {video.probe ? `${video.probe.width}x${video.probe.height}, ${fmtDur(video.probe.duration)}` : ""} · {fmtNum(Math.round(video.size_bytes / 1024 / 1024 * 10) / 10)} MB
                  {" "}· <a href={video.file_url} download>Download</a>
                </p>
              </>
            ) : (
              <p className="muted">No video yet. Upload one from the Studio page.</p>
            )}
          </Card>
          {asset && (
            <Card>
              <h3>Automatic clips</h3>
              {!asset.clips?.length && (
                <>
                  <p className="small muted">Scores every possible clip on entertainment 25%, hook 20%, likeness to breakout videos 20%, intensity 15%, clean cut 10% and length fit 10%.</p>
                  <button className="btn" disabled={!st?.processing_enabled || busy === "analyze"} onClick={() => act("analyze", () => api(`/api/studio/assets/${asset.id}/analyze`, { method: "POST" }))}>
                    {busy === "analyze" ? "Analyzing…" : "Find the best clips"}
                  </button>
                  {!st?.processing_enabled && <p className="muted small">Turn on video processing in Studio setup first.</p>}
                </>
              )}
              {asset.clips?.length > 0 && (
                <ul className="list compact">
                  {asset.clips.map((c: any) => (
                    <li key={c.id}>
                      <label className="check">
                        <input type="radio" name="clip" checked={clip === c.id} onChange={() => setClip(c.id)} />
                        <span className="score sm">{Math.round(c.score)}</span>
                        <span className="grow">{fmtDur(c.start_s)} to {fmtDur(c.end_s)} <span className="muted">({fmtDur(c.end_s - c.start_s)})</span>
                          <div className="muted small">{(c.reasons || []).join(" · ")}</div></span>
                      </label>
                      <details className="small"><summary>Score breakdown</summary>
                        {Object.entries(c.components).map(([k, v]: any) => (
                          <div key={k} className="row"><span className="grow">{COMP[k] || k} ({Math.round(v.weight * 100)}%)</span><span>{v.value == null ? "n/a" : Math.round(v.value * 100)}</span><Label kind={v.label} /></div>
                        ))}
                      </details>
                    </li>
                  ))}
                  <li>
                    <label className="check"><input type="radio" name="clip" checked={clip === null} onChange={() => setClip(null)} /> Use the whole video</label>
                  </li>
                </ul>
              )}
              {asset.analysis?.advice && (
                <>
                  <h3 style={{ marginTop: 12 }}>Enhancements</h3>
                  {asset.analysis.advice.filter((t: any) => !["reframe", "jumpcut"].includes(t.key)).map((t: any) => (
                    <label key={t.key} className="check small">
                      <input type="checkbox" checked={enh.includes(t.key)} onChange={(e) => setEnh(e.target.checked ? [...enh, t.key] : enh.filter((x) => x !== t.key))} />
                      {t.text}
                    </label>
                  ))}
                  {asset.analysis.advice.some((t: any) => t.key === "jumpcut") && (
                    <label className="check small"><input type="checkbox" checked={jump} onChange={(e) => setJump(e.target.checked)} /> Cut out pauses longer than 0.8 s</label>
                  )}
                  <label className="small">Vertical framing</label>
                  <select className="select" value={frame} onChange={(e) => setFrame(e.target.value)}>
                    <option value="fill">Fill 9:16 (crop the sides)</option>
                    <option value="fit">Fit whole frame (blurred background)</option>
                  </select>
                  <button className="btn primary" disabled={!st?.processing_enabled || busy === "render" || !editable} onClick={() => act("render", () => api(`/api/studio/packages/${id}/render`, {
                    method: "POST", body: { clip_id: clip, enhance: enh, frame, jumpcut: jump },
                  }), "Rendering… this takes about a minute.")}>{busy === "render" ? "Rendering…" : "Render 1080x1920"}</button>
                </>
              )}
            </Card>
          )}
          <Card>
            <h3>Caption</h3>
            <textarea rows={4} value={caption} onChange={(e) => setCaption(e.target.value)} maxLength={2200} disabled={!editable} />
            <div className="row gap">
              <button className="btn small" disabled={!editable} onClick={() => save({ caption })}>Save caption</button>
              <button className="btn small ghost" disabled={!caption.trim()} onClick={() => act("h", async () => setSuggest(await api(`/api/studio/packages/${id}/humanize`, { method: "POST", body: { mode: "rules", text: caption } })))}>Humanize (free)</button>
              {st?.humanizer_ai && (
                <button className="btn small ghost" disabled={!caption.trim()} onClick={() => act("h", async () => setSuggest(await api(`/api/studio/packages/${id}/humanize`, { method: "POST", body: { mode: "ai", text: caption } })))}>Rewrite with AI</button>
              )}
            </div>
            {suggest && (
              <div className="why">
                {suggest.error || suggest.reason ? <p className="small down">{suggest.error || suggest.reason}</p> : (
                  <>
                    <p className="small"><Label kind={suggest.label || "estimated"} /> Suggested:</p>
                    <p className="hook">{suggest.text}</p>
                    {suggest.changes?.length > 0 && <p className="muted small">{suggest.changes.join(" · ")}</p>}
                    {suggest.changes?.length === 0 && suggest.by === "rules" && <p className="muted small">Already sounds natural.</p>}
                    <button className="btn small" onClick={() => { setCaption(suggest.text); setSuggest(null); }}>Use this</button>
                  </>
                )}
              </div>
            )}
            <label className="small">Hashtags</label>
            <input value={tags} onChange={(e) => setTags(e.target.value)} disabled={!editable} placeholder="#gta #gtarp #jaysociety" />
            <label className="small">Sound (optional)</label>
            <input value={sound} onChange={(e) => setSound(e.target.value)} disabled={!editable} placeholder="Track name - artist" />
            <label className="small">Post at (your local time)</label>
            <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} disabled={!editable} />
            <button className="btn" disabled={!editable} onClick={() => save({
              caption,
              hashtags: tags.split(/\s+/).filter(Boolean),
              sound: sound.trim() ? { ...(p.sound || {}), name: sound.trim() } : null,
              scheduled_for: when ? new Date(when).toISOString() : null,
            })}>Save package</button>
          </Card>
        </div>
        <div>
          <Card>
            <h3>Approval</h3>
            {["uploaded", "researched", "edited", "rendered"].includes(p.state) && (
              <button className="btn primary full" onClick={() => act("req", () => api(`/api/studio/packages/${id}/request-approval`, { method: "POST" }))}>Ready for review</button>
            )}
            {p.state === "awaiting_approval" && !review && (
              <button className="btn primary full" onClick={() => act("rev", async () => setReview(await api(`/api/studio/packages/${id}/review`)))}>Review exactly what will be posted</button>
            )}
            {review && p.state === "awaiting_approval" && (
              <div>
                <dl className="kv">
                  <dt>Video</dt><dd>{review.video ? `${review.video.filename} (${fmtDur(review.video.probe?.duration)})` : "none"}</dd>
                  <dt>Caption</dt><dd>{review.caption}</dd>
                  <dt>Hashtags</dt><dd>{(review.hashtags || []).map((h: any) => h.tag).join(" ")}</dd>
                  <dt>Sound</dt><dd>{review.sound?.name || "original audio"}</dd>
                  <dt>When</dt><dd>{fmtDateTime(review.scheduled_for)}</dd>
                  <dt>Action</dt><dd>{review.action_text}</dd>
                </dl>
                <button className="btn primary full" onClick={() => act("approve", () => api(`/api/studio/packages/${id}/approve`, { method: "POST", body: { package_hash: review.package_hash } }), "Approved. Changing anything voids the approval.").then(() => setReview(null))}>Approve exactly this</button>
                <button className="btn ghost full" onClick={() => setReview(null)}>Not yet</button>
              </div>
            )}
            {p.state === "approved" && (
              <>
                <p className="small">Approved {fmtWhen(p.approved_at)}. Schedule it to get a reminder at the posting time.</p>
                <button className="btn primary full" onClick={() => act("queue", () => api(`/api/studio/packages/${id}/queue`, { method: "POST" }), "Scheduled.")}>Schedule for {fmtDateTime(p.scheduled_for)}</button>
                <button className="btn ghost full" onClick={() => act("un", () => api(`/api/studio/packages/${id}/unapprove`, { method: "POST" }))}>Withdraw approval</button>
              </>
            )}
            {p.state === "queued" && (
              <>
                <p className="small">Scheduled for <b>{fmtDateTime(p.scheduled_for)}</b>. At that time it moves to “Time to post”.</p>
                <button className="btn ghost full" onClick={() => act("un", () => api(`/api/studio/packages/${id}/unapprove`, { method: "POST" }))}>Unschedule</button>
              </>
            )}
            {p.state === "confirmed_published" && <p className="up">Published{p.published_item_id ? ` · matched to post ${p.published_item_id}` : ""}.</p>}
            <p className="muted small">JSI never posts for you. Approval is tied to this exact video, caption, hashtags, sound and time; editing any of them asks for approval again.</p>
            {p.state !== "archived" && <button className="btn small ghost danger" onClick={() => confirm("Archive this package?") && act("arch", () => api(`/api/studio/packages/${id}/archive`, { method: "POST" })).then(onBack)}>Archive</button>}
          </Card>
          <Precheck id={id} pre={r.precheck} aiOn={!!st?.humanizer_ai} onDone={load} />
          <Card>
            <h3>Research behind this package</h3>
            {r.timing?.best_window_et && <p className="small">Best window {r.timing.best_window_et} ET (activity hours read as {r.timing.basis}).</p>}
            {r.keywords?.length > 0 && <p className="small">Keywords: {r.keywords.map((k: any) => k.keyword).join(", ")}</p>}
            <ul className="evidence">
              {(r.evidence || []).filter((e: any) => e.text).map((e: any, k: number) => (
                <li key={k}><Label kind={e.label} /> {e.text} {e.ref && <a href={e.ref} target="_blank" rel="noopener noreferrer">open</a>}</li>
              ))}
            </ul>
            {(r.notes || []).map((n: string) => <p key={n} className="muted small">{n}</p>)}
          </Card>
          <details className="card">
            <summary>History</summary>
            <ul className="list compact small">
              {(p.history || []).slice().reverse().map((h: any, k: number) => (
                <li key={k}>{fmtWhen(h.at)} · {STATE_TEXT[h.from] || h.from} → {STATE_TEXT[h.to] || h.to} · {h.by}{h.note ? ` · ${h.note}` : ""}</li>
              ))}
            </ul>
          </details>
        </div>
      </div>
    </>
  );
}

function Precheck({ id, pre, aiOn, onDone }: { id: number; pre: any; aiOn: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const VERDICT: Record<string, string> = { ready: "Ready to post", small_fixes: "Small fixes first", rework: "Needs rework" };
  return (
    <Card>
      <h3>Check before posting</h3>
      <p className="muted small">Measured checks (framing, length, loudness, pauses, caption, hashtags) {aiOn ? "plus an AI review of 4 frames, the caption and the hashtags" : "(AI review is off)"}.</p>
      <button className="btn" disabled={busy} onClick={async () => {
        setBusy(true); setErr(null);
        try { await api(`/api/studio/packages/${id}/precheck`, { method: "POST" }); onDone(); } catch (e) { setErr(e); } finally { setBusy(false); }
      }}>{busy ? "Checking…" : pre ? "Check again" : "Run check"}</button>
      <ErrorNote error={err} />
      {pre && (
        <>
          <ul className="list compact small">
            {pre.checks.map((c: any) => (
              <li key={c.check} className="row"><span className="grow">{c.check} <Label kind="measured" /></span><span className="muted">{c.value}</span><span className={c.ok ? "up" : "down"}>{c.ok ? "ok" : "fix"}</span></li>
            ))}
          </ul>
          {pre.ai && (
            <div className="ai-read">
              <p><b>{VERDICT[pre.ai.verdict] || pre.ai.verdict}</b> <Label kind="ai-suggested" /> <span className="muted small">hook {pre.ai.hook_strength}/10 · {pre.ai.frames} frames seen</span></p>
              <p className="small"><b>Hook:</b> {pre.ai.hook_read}</p>
              <p className="small"><b>Clarity:</b> {pre.ai.clarity}</p>
              <p className="small"><b>Ideal viewer:</b> {pre.ai.viewer_fit}</p>
              <p className="small"><b>Caption:</b> {pre.ai.caption_feedback}</p>
              <p className="small"><b>Hashtags:</b> {pre.ai.hashtag_feedback}</p>
              {pre.ai.fixes?.length > 0 && <ol className="steps-list small">{pre.ai.fixes.map((f: string, k: number) => <li key={k}>{f}</li>)}</ol>}
            </div>
          )}
          {pre.ai_error && <p className="muted small">{pre.ai_error}</p>}
          <p className="muted small">Checked {fmtWhen(pre.at)}</p>
        </>
      )}
    </Card>
  );
}

function SelfTest() {
  const [t, setT] = useState<any>(null);
  useEffect(() => { api("/api/studio/selftest").then(setT).catch(() => {}); }, []);
  if (!t?.steps) return null;
  const per = t.persistence;
  return (
    <details className="small">
      <summary>Last self-test: {t.ok ? <span className="up">passed</span> : <span className="down">failed</span>} {fmtWhen(t.at)}</summary>
      {t.footage && <p className="muted">Footage: <a href={t.footage.page} target="_blank" rel="noopener noreferrer">{t.footage.title}</a> ({t.footage.license}, {t.footage.duration} s)</p>}
      <ul className="list compact">
        {Object.entries(t.steps as Record<string, any>).map(([k, v]) => (
          <li key={k} className="row"><span className="grow">{k.replaceAll("_", " ")}</span><span className={v.ok ? "up" : "down"}>{v.ok ? "ok" : "failed"}</span></li>
        ))}
        {per && <li className="row"><span className="grow">files from the previous run still stored</span><span className={per.all_kept ? "up" : "down"}>{per.all_kept ? "yes" : "no"}</span></li>}
      </ul>
      <p className="muted">A test package marked “not for posting”, archived at the end. Nothing is sent to TikTok.</p>
    </details>
  );
}
