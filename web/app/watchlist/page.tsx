"use client";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { Card, Empty, ErrorNote, Label, Loading } from "@/components/ui";
import { api, fmtDate, fmtNum, fmtWhen } from "@/lib/api";

type Creator = {
  id: number; handle: string; label: string | null; role: string; verified: boolean; active: boolean;
  last_collected_at: string | null; videos_tracked: number; notes: string | null; source: string;
};

export default function Watchlist() {
  const [d, setD] = useState<{ creators: Creator[]; breakouts: any[]; per_day: number } | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [handle, setHandle] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const [videos, setVideos] = useState<any[] | null>(null);
  const load = useCallback(() => api("/api/creators").then(setD).catch(setErr), []);
  useEffect(() => {
    load();
  }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    try {
      await api("/api/creators", { method: "POST", body: { handle } });
      setHandle("");
      load();
    } catch (e) {
      setErr(e);
    }
  }
  async function patch(c: Creator, body: object) {
    await api(`/api/creators/${c.id}`, { method: "PATCH", body });
    load();
  }
  async function remove(c: Creator) {
    if (!confirm(`Remove @${c.handle} from the watchlist?`)) return;
    await api(`/api/creators/${c.id}`, { method: "DELETE" });
    load();
  }
  async function toggle(c: Creator) {
    if (open === c.id) return setOpen(null);
    setOpen(c.id);
    setVideos(null);
    setVideos(await api(`/api/creators/${c.id}/videos`));
  }

  return (
    <Shell title="Watchlist">
      <ErrorNote error={err} />
      {!d && !err && <Loading />}
      {d && (
        <>
          {d.breakouts.length > 0 && (
            <Card>
              <h3>Breaking out now</h3>
              <ul className="list compact">
                {d.breakouts.slice(0, 8).map((b) => (
                  <li key={b.video_id}>
                    <div className="row">
                      <span className="score sm">{b.ratio}x</span>
                      <div className="grow">
                        <strong>@{b.handle}</strong> <span className="muted small">{fmtNum(b.views)} views</span>
                        <div className="small clamp">{b.caption || "(no caption)"}</div>
                      </div>
                      {b.url && <a className="btn small ghost" href={b.url} target="_blank" rel="noopener noreferrer">Open</a>}
                    </div>
                  </li>
                ))}
              </ul>
              <p className="muted small"><Label kind="estimated" /> Views compared with that creator&apos;s median.</p>
            </Card>
          )}
          <form className="row gap" onSubmit={add}>
            <input className="grow" placeholder="@handle or TikTok profile link" value={handle} onChange={(e) => setHandle(e.target.value)} aria-label="Add creator" />
            <button className="btn primary" disabled={!handle.trim()}>Add</button>
          </form>
          <p className="muted small">
            {d.per_day} creator{d.per_day === 1 ? "" : "s"} refreshed per day (5 vidIQ credits each, within your budget). Handles are confirmed the first time vidIQ finds them.
          </p>
          {d.creators.length === 0 && <Empty title="Your watchlist is empty" />}
          <ul className="list">
            {d.creators.map((c) => (
              <li key={c.id} className={c.active ? "" : "dim"}>
                <div className="row" onClick={() => toggle(c)}>
                  <div className="grow">
                    <strong>@{c.handle}</strong> {c.label && <span className="muted">{c.label}</span>}
                    <div className="muted small">
                      {c.verified ? "✓ confirmed" : "not yet confirmed"} · {c.videos_tracked} videos · updated {fmtWhen(c.last_collected_at)}
                    </div>
                  </div>
                  <span className="chip ghost">{c.role}</span>
                </div>
                {open === c.id && (
                  <div className="why">
                    {c.notes && <p className="small muted pre">{c.notes}</p>}
                    <div className="row gap">
                      <button className="btn small" onClick={() => patch(c, { role: c.role === "inspiration" ? "comparable" : "inspiration" })}>
                        Mark as {c.role === "inspiration" ? "comparable" : "inspiration"}
                      </button>
                      <button className="btn small" onClick={() => patch(c, { active: !c.active })}>{c.active ? "Pause" : "Resume"}</button>
                      <button className="btn small ghost danger" onClick={() => remove(c)}>Remove</button>
                    </div>
                    {!videos && <Loading />}
                    {videos && videos.length === 0 && <p className="muted small">No videos collected yet.</p>}
                    {videos && videos.length > 0 && (
                      <ul className="list compact">
                        {videos.slice(0, 12).map((v) => (
                          <li key={v.video_id} className="row">
                            <div className="grow small clamp">{v.caption || "(no caption)"}</div>
                            <span className="small">{fmtNum(v.views)}</span>
                            <span className="muted small">{fmtDate(v.posted_at)}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </Shell>
  );
}
