"""FFmpeg media engine: probe, analysis timelines, enhancement advice, automatic clipping, render.

Clip score (spec): 25% entertainment, 20% hook, 20% similarity to breakout comparables,
15% intensity, 10% coherence, 10% target fit. All are *estimated* from the audio/visual signal:
  entertainment  share of the clip above the video's 75th-percentile loudness (laughs, hype, drops)
  hook           loudness of the first 3 s plus a visual cut in the first 2 s
  similarity     duration and cut pacing vs breakout videos in the same category (missing if none)
  intensity      average loudness plus cuts per second
  coherence      clip starts/ends on natural pauses (music-only videos get a neutral score: dance and
                 music are never penalized for having no speech)
  target fit     length inside the category's target range
"""
from __future__ import annotations

import json
import math
import re
import shutil
import statistics
import subprocess
from pathlib import Path

from .. import intel

WEIGHTS = {"entertainment": 0.25, "hook": 0.20, "similarity": 0.20, "intensity": 0.15, "coherence": 0.10, "target_fit": 0.10}
TARGETS = {"videochat": (20, 60), "relatable": (10, 35), "dance": (8, 20), "lifestyle": (12, 35), "rizz": (15, 45), "interviews": (20, 60), "talking": (15, 50),
           "reactions": (12, 40), "gta": (12, 45), "streaming": (10, 40), "general": (12, 45)}
STEP = 0.5  # seconds per timeline sample
MAX_ANALYZE_S = 1800


class MediaUnavailable(RuntimeError):
    pass


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _run(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    if not available():
        raise MediaUnavailable("FFmpeg is not installed on this service")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def probe(path: Path) -> dict:
    r = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    if r.returncode != 0:
        raise ValueError("Not a readable video file")
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise ValueError("No video stream found")
    fps = None
    if v.get("avg_frame_rate") and "/" in v["avg_frame_rate"]:
        n, dd = v["avg_frame_rate"].split("/")
        fps = round(int(n) / int(dd), 2) if int(dd) else None
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    w, h = v.get("width"), v.get("height")
    if rot in (90, -90, 270, -270):
        w, h = h, w
    return {"duration": float(d.get("format", {}).get("duration") or v.get("duration") or 0), "width": w, "height": h,
            "fps": fps, "vcodec": v.get("codec_name"), "has_audio": a is not None, "acodec": a.get("codec_name") if a else None,
            "size_bytes": int(d.get("format", {}).get("size") or 0)}


def _loudness(path: Path, dur: float) -> tuple[list[float], float | None]:
    """Momentary loudness every STEP seconds plus the integrated loudness (LUFS).

    FFmpeg >= 6 prints the per-frame log only at -loglevel verbose; without it the timeline would be empty
    (that bug made every clip look equally quiet). Returns ([], None) when nothing could be measured."""
    r = _run(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "verbose", "-t", str(min(dur, MAX_ANALYZE_S)),
              "-i", str(path), "-af", "ebur128=framelog=verbose", "-f", "null", "-"])
    pts: dict[int, list[float]] = {}
    for m in re.finditer(r"t:\s*([\d.]+)\s+TARGET:.*?M:\s*(-?[\d.]+|-inf)", r.stderr):
        t, val = float(m.group(1)), m.group(2)
        lufs = -70.0 if val == "-inf" else max(-70.0, float(val))
        pts.setdefault(int(t / STEP), []).append(lufs)
    summ = re.search(r"Integrated loudness:\s*I:\s*(-?[\d.]+|-inf)", r.stderr)
    integrated = None
    if summ and summ.group(1) != "-inf" and float(summ.group(1)) > -69.5:
        integrated = round(float(summ.group(1)), 1)
    if not pts:
        return [], integrated
    n = int(math.ceil(min(dur, MAX_ANALYZE_S) / STEP))
    out, last = [], -70.0
    for i in range(n):
        if i in pts:
            last = statistics.mean(pts[i])
        out.append(round(last, 2))
    return out, integrated


def silence_threshold_db(integrated: float | None) -> float:
    """Pauses are judged relative to how loud the video is: -35 dB for normal speech, lower for quiet recordings
    (otherwise a quiet phone recording counts as one long pause and jump cuts would delete everything)."""
    if integrated is None:
        return -35.0
    return float(max(-60.0, min(-30.0, round(integrated - 16))))


def _silences(path: Path, dur: float, noise_db: float = -35.0) -> list[tuple[float, float]]:
    r = _run(["ffmpeg", "-hide_banner", "-nostats", "-t", str(min(dur, MAX_ANALYZE_S)), "-i", str(path),
              "-af", f"silencedetect=noise={noise_db}dB:d=0.35", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", r.stderr)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else dur
        out.append((max(0.0, s), e))
    return out


def _cuts(path: Path, dur: float) -> list[float]:
    r = _run(["ffmpeg", "-hide_banner", "-nostats", "-t", str(min(dur, MAX_ANALYZE_S)), "-i", str(path),
              "-vf", "scale=160:-2,select='gt(scene,0.32)',showinfo", "-an", "-f", "null", "-"])
    return [round(float(x), 2) for x in re.findall(r"pts_time:([\d.]+)", r.stderr)]


def analyze(path: Path, info: dict | None = None) -> dict:
    info = info or probe(path)
    dur = info["duration"]
    loud, integrated = _loudness(path, dur) if info["has_audio"] else ([], None)
    noise_db = silence_threshold_db(integrated)
    sil = _silences(path, dur, noise_db) if info["has_audio"] else []
    cuts = _cuts(path, dur)
    return {"step": STEP, "loudness": loud, "silences": sil, "cuts": cuts,
            "integrated_lufs_est": integrated, "silence_threshold_db": noise_db,
            "silence_share": round(sum(e - s for s, e in sil) / dur, 3) if dur else None,
            "cuts_per_s": round(len(cuts) / dur, 3) if dur else None}


# ------------------------------------------------------------------------------- enhancement advice
def enhancement_advice(info: dict, an: dict, category: str | None = None) -> list[dict]:
    tips = []
    w, h = info.get("width") or 0, info.get("height") or 0
    if w and h and w / h > 0.7:
        tips.append({"key": "reframe", "text": "Video is not vertical: reframe to 9:16 (fill or fit with blurred background).",
                     "default": True})
    if min(w, h) and min(w, h) < 720:
        tips.append({"key": "sharpen", "text": f"Low resolution ({w}x{h}); upscale to 1080x1920 with light sharpening.",
                     "default": True})
    lufs = an.get("integrated_lufs_est")
    if lufs is not None and (lufs < -20 or lufs > -9):
        tips.append({"key": "loudnorm", "text": f"Audio level about {lufs} LUFS; normalize to -14 LUFS (TikTok-friendly).",
                     "default": True})
    needs_speech = category not in ("dance", "lifestyle")
    if needs_speech and (an.get("silence_share") or 0) > 0.15:
        tips.append({"key": "jumpcut", "text": f"{round(an['silence_share'] * 100)}% of the video is pauses; remove gaps over 0.8 s.",
                     "default": category in ("talking", "interviews", "rizz", "reactions", "videochat", "relatable")})
    tips.append({"key": "color", "text": "Mild contrast and saturation lift.", "default": False})
    tips.append({"key": "denoise", "text": "Reduce background hiss in the audio.", "default": False})
    return tips


# ------------------------------------------------------------------------------- automatic clipping
def _pct_rank(vals: list[float]) -> list[float]:
    if not vals:
        return []
    s = sorted(vals)
    n = len(s)
    import bisect
    return [bisect.bisect_left(s, v) / max(1, n - 1) for v in vals]


def comparable_profile(posts: list[dict]) -> dict | None:
    """posts: breakout_dict()s. Median duration + share with fast pacing (from vidIQ's description)."""
    durs = [p["duration_s"] for p in posts if p.get("duration_s")]
    if len(durs) < 2:
        return None
    fast = [p for p in posts if "fast" in str(p.get("pacing") or p.get("style") or "").lower()]
    return {"median_duration": statistics.median(durs), "n": len(durs), "fast_share": len(fast) / len(posts)}


def score_clips(an: dict, duration: float, category: str = "general", comps: dict | None = None,
                top: int = 5) -> list[dict]:
    loud = an.get("loudness") or []
    norm = _pct_rank(loud)
    p75 = sorted(loud)[int(0.75 * (len(loud) - 1))] if loud else None
    cuts, sil = an.get("cuts") or [], an.get("silences") or []
    lo, hi = TARGETS.get(category, TARGETS["general"])
    lengths = sorted({min(duration, L) for L in (lo, (lo + hi) / 2, hi) if L <= duration + 0.01} or {duration})
    music_only = not sil and bool(loud)
    sil_ends = [e for _s, e in sil]
    sil_starts = [s for s, _e in sil]
    cands = []
    step = 1.0 if duration < 600 else 2.0
    for L in lengths:
        t = 0.0
        while t + L <= duration + 0.01:
            s, e = t, t + L
            a, b = int(s / STEP), max(int(s / STEP) + 1, int(e / STEP))
            seg, segn = loud[a:b], norm[a:b]
            ncuts = sum(1 for c in cuts if s <= c < e)
            comps_v: dict[str, tuple] = {}
            if seg:
                comps_v["entertainment"] = (round(sum(1 for x in seg if p75 is not None and x >= p75) / len(seg), 3), WEIGHTS["entertainment"], "estimated")
                head = segn[: max(1, int(3 / STEP))]
                cut_early = any(s <= c < s + 2 for c in cuts)
                comps_v["hook"] = (round(0.7 * statistics.mean(head) + 0.3 * (1.0 if cut_early else 0.0), 3), WEIGHTS["hook"], "estimated")
                comps_v["intensity"] = (round(0.65 * statistics.mean(segn) + 0.35 * min(1.0, (ncuts / L) / 0.5), 3), WEIGHTS["intensity"], "estimated")
            else:
                comps_v["entertainment"] = (None, WEIGHTS["entertainment"], "missing")
                comps_v["hook"] = (round(1.0 if any(s <= c < s + 2 for c in cuts) else 0.3, 3), WEIGHTS["hook"], "estimated")
                comps_v["intensity"] = (round(min(1.0, (ncuts / L) / 0.5), 3), WEIGHTS["intensity"], "estimated")
            if music_only or not loud:
                coh = 0.7
            else:
                start_ok = s < 0.3 or any(abs(s - x) <= 0.6 for x in sil_ends)
                end_ok = e > duration - 0.3 or any(abs(e - x) <= 0.6 for x in sil_starts)
                coh = 0.5 * start_ok + 0.5 * end_ok
            comps_v["coherence"] = (coh, WEIGHTS["coherence"], "estimated")
            fit = 1.0 if lo <= L <= hi else max(0.0, 1 - min(abs(L - lo), abs(L - hi)) / hi)
            comps_v["target_fit"] = (round(fit, 3), WEIGHTS["target_fit"], "estimated")
            if comps:
                md = comps["median_duration"]
                dur_sim = math.exp(-abs(L - md) / max(md, 1))
                pace = min(1.0, (ncuts / L) / 0.4)
                pace_sim = 1 - abs(pace - comps["fast_share"])
                comps_v["similarity"] = (round(0.6 * dur_sim + 0.4 * pace_sim, 3), WEIGHTS["similarity"], "estimated")
            else:
                comps_v["similarity"] = (None, WEIGHTS["similarity"], "missing")
            score, conf = intel.weighted(comps_v)
            cands.append({"start_s": round(s, 2), "end_s": round(e, 2), "score": score, "confidence": conf,
                          "components": {k: {"value": v, "weight": w, "label": lab} for k, (v, w, lab) in comps_v.items()}})
            t += step
    cands.sort(key=lambda c: -c["score"])
    picked: list[dict] = []
    for c in cands:
        if all(_overlap(c, p) < 0.3 for p in picked):
            c["start_s"] = _snap_start(c["start_s"], sil_ends)
            c["reasons"] = _reasons(c)
            picked.append(c)
        if len(picked) >= top:
            break
    return picked


def _overlap(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end_s"], b["end_s"]) - max(a["start_s"], b["start_s"]))
    return inter / min(a["end_s"] - a["start_s"], b["end_s"] - b["start_s"])


def _snap_start(s: float, sil_ends: list[float]) -> float:
    near = [x for x in sil_ends if 0 <= s - x <= 1.0]
    return round(max(near), 2) if near else s


def _reasons(c: dict) -> list[str]:
    comp = c["components"]
    out = []
    names = {"entertainment": "lots of loud/hype moments", "hook": "strong first 3 seconds", "similarity": "length and pace match breakout videos",
             "intensity": "high energy throughout", "coherence": "starts and ends on natural pauses", "target_fit": "ideal length for the category"}
    for k, v in sorted(comp.items(), key=lambda kv: -(kv[1]["value"] or 0)):
        if v["value"] is not None and v["value"] >= 0.6:
            out.append(names[k])
    return out[:3]


def silence_cut_segments(start: float, end: float, silences: list[tuple[float, float]], min_gap: float = 0.8,
                         pad: float = 0.12) -> list[tuple[float, float]]:
    """Keep [start, end] minus pauses longer than min_gap (each pause keeps `pad` on both sides)."""
    segs, cur = [], start
    for s, e in sorted(silences):
        if e <= start or s >= end or e - s < min_gap:
            continue
        cut_a, cut_b = max(start, s + pad), min(end, e - pad)
        if cut_a > cur + 0.2:
            segs.append((round(cur, 3), round(cut_a, 3)))
        cur = max(cur, cut_b)
    if end - cur > 0.2:
        segs.append((round(cur, 3), round(end, 3)))
    return segs or [(start, end)]


# ------------------------------------------------------------------------------- render
THREADS = 2


def render_error(code: int, stderr: str) -> str:
    """A readable reason: a killed process (usually out of memory) prints no error line of its own."""
    if code < 0 or code in (137, 139):
        return f"Render failed: FFmpeg was stopped by the system (code {code}), most likely out of memory"
    lines = [ln.strip() for ln in stderr.splitlines()
             if any(w in ln for w in ("Error", "error", "Invalid", "No such", "not supported", "failed"))]
    return f"Render failed (code {code}): " + ("; ".join(lines[-3:]) or stderr[-300:])


def build_render_cmd(src: Path, dst: Path, spec: dict, info: dict) -> list[str]:
    start, end = float(spec.get("start_s") or 0), float(spec.get("end_s") or info["duration"])
    segs = spec.get("segments") or [(start, end)]
    enh = set(spec.get("enhance") or [])
    frame = spec.get("frame", "fill")
    vf_tail = []
    if frame == "fit":
        vtail = ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
                 "[b]scale=1080:1920:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")
    else:
        vtail = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    if "sharpen" in enh:
        vf_tail.append("unsharp=5:5:0.6")
    if "color" in enh:
        vf_tail.append("eq=contrast=1.05:saturation=1.12")
    af = []
    if "denoise" in enh:
        af.append("afftdn=nf=-25")
    if "loudnorm" in enh:
        af.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    parts, concat_in = [], []
    for i, (a, b) in enumerate(segs):
        parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS[v{i}]")
        concat_in.append(f"[v{i}]")
        if info.get("has_audio"):
            parts.append(f"[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS[a{i}]")
            concat_in.append(f"[a{i}]")
    n = len(segs)
    if info.get("has_audio"):
        parts.append("".join(concat_in) + f"concat=n={n}:v=1:a=1[vc][ac]")
    else:
        parts.append("".join(concat_in) + f"concat=n={n}:v=1:a=0[vc]")
    vchain = f"[vc]{vtail}" + ("," + ",".join(vf_tail) if vf_tail else "") + ",fps=30,format=yuv420p[vout]"
    parts.append(vchain)
    maps = ["-map", "[vout]"]
    if info.get("has_audio"):
        parts.append("[ac]" + (",".join(af) if af else "anull") + "[aout]")
        maps += ["-map", "[aout]", "-c:a", "aac", "-b:a", "160k"]
    # Thread pools are capped: ffmpeg/x264 size them to the CPUs they can see (many on a shared host), and each
    # thread holds frame buffers. Uncapped, a 4K source can exceed the app's 1 GB memory limit and get killed.
    return ["ffmpeg", "-hide_banner", "-y", "-threads", str(THREADS), "-i", str(src),
            "-filter_complex_threads", "1", "-filter_complex", ";".join(parts), *maps,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", str(THREADS),
            "-x264-params", "rc-lookahead=20", "-movflags", "+faststart", str(dst)]


def render(src: Path, dst: Path, spec: dict, info: dict) -> dict:
    total = sum(b - a for a, b in (spec.get("segments") or [(spec.get("start_s") or 0, spec.get("end_s") or info["duration"])]))
    if total > 180:
        raise ValueError("Renders are limited to 3 minutes")
    r = _run(build_render_cmd(src, dst, spec, info), timeout=1200)
    if r.returncode != 0 or not dst.exists():
        raise RuntimeError(render_error(r.returncode, r.stderr or ""))
    return probe(dst)
