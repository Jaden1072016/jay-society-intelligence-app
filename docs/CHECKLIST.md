# Implementation checklist

Updated 2026-12-11. Legend: ✅ done and tested · 🟡 built, waiting on a dependency · ⏳ not started · 🔒 needs owner approval

## Phase 1: Foundation
| Item | Status | Evidence |
|---|---|---|
| Private repo `jay-society-intelligence-app`, regular commits | ✅ | GitHub `main` |
| Railway: Postgres, `jsi-app`, `jsi-collector` (cron 10:15 UTC); `website` untouched | ✅ | Deployed 2026-12-11; website's last deploy still 2026-12-10 |
| Production health (API + DB + migrations) | ✅ | Railway health check `/api/health` passed |
| Owner auth: argon2, DB sessions, CSRF, Origin check, login rate limit | ✅ | `tests/test_api.py` |
| TikTok OAuth: dynamic registration, PKCE, session-bound one-time state, AES-GCM token store, single-flight refresh | ✅ (unit) / 🟡 (prod) | `tests/test_api.py`; production connect waits for owner login |
| vidIQ adapter + free balance reconciliation | ✅ (unit) / 🟡 (prod) | Waits for `VIDIQ_API_KEY` in Railway |
| Read-only tool allowlists; writes refused before any network call | ✅ | `tests/test_security_units.py` |
| Credit guard: reservation ledger, monthly/daily/per-call caps, provider balance, race-safe | ✅ | 10-thread race test: exactly 4 of 10 reservations granted at a 20-credit cap |
| Redaction (escaped CDN URLs, OAuth codes, Bearer, JWT) + PII drop | ✅ | `tests/test_security_units.py` |
| Call lineage + 90-day raw payload retention + cleanup job | ✅ | `provider_calls`, `raw_payloads`, `jobs.cleanup` |
| Manual JSON import (vidIQ creator videos) | ✅ | `/api/import` |
| Mobile PWA (manifest, icons, shell-only service worker) | ✅ | iPhone 14 screenshots checked; no console errors after login |
| Reconnect TikTok + real read from production | 🟡 | Needs owner: set password, sign in, tap Connect TikTok |
| Free vidIQ balance from production | 🟡 | Needs owner: add `VIDIQ_API_KEY` |

## Phase 2: Radar, SEO, trends, audience and watchlist, timing
| Item | Status | Notes |
|---|---|---|
| Daily collector: 60-day account backfill, all posts with retention, searches, related keywords, hashtags, CML chart + example videos, comments, weekly benchmarks | ✅ (fake-provider tests) / 🟡 (first live run) | Starts as soon as TikTok is connected |
| Daily Content Radar (spec weights, evidence labels, diversity, 5–10 ideas) | ✅ | End-to-end test on stored data |
| SEO keyword score (spec weights) | ✅ | `/api/keywords` |
| Hashtag sets (broad/mid/niche + brand) | ✅ | `/api/hashtags?category=` |
| Sound momentum (CML rank history) | ✅ | `/api/sounds` |
| Posting-time intelligence + 4 PM / 7 PM ET experiments | ✅ | Activity-hour timezone unverified (labelled hypothesis) |
| Audience profile vs measured followers | ✅ | Stats page |
| Watchlist: 13 seed creators (unverified until vidIQ resolves them), CRUD, rotation within budget, breakout detection | ✅ / 🟡 | 2 creators/day = 10 credits/day; first verification on first run |
| Comment questions/ideas (no identities) | ✅ | Stats page |

## Corrections (2026-12-11)
| Item | Status | Notes |
|---|---|---|
| Credit allocation | ✅ | Replaced "2 creators/day" with a paced plan. Renewable credits only; 30% on-demand reserve; released before reset. `tests/test_research.py` |
| Watchlist handles | ✅ / 🟡 | Setup check: kaicenat, ishowspeed, jasontheween and lacy confirmed. `@ddg` was wrong; it is now `@pontiacmadeddg`. The remaining 8 are confirmed by a batched sweep and then per-handle look-ups within the plan. Unresolved ones are marked "not found: fix handle". |
| Activity-hour timezone | ✅ | TikTok doesn't label it, and third-party guides disagree, though most say UTC. We now fit the hourly curve against the follower country mix. On the production-shaped curve UTC fits (r≈0.57) and ET does not (r≈−0.51). There is an owner override. |
| Evidence-backed ideas | ✅ | Ideas cite real comparable breakout videos (link, views, outlier score, follower count). Hooks come from comparables (AI-suggested); templates are labelled. Ideas with no comparable get ×0.85 and low confidence. Sub-median "top posts" are never cited. |
| Desktop layout | ✅ | Side rail at ≥960px, 1240px content, two-column cards (three at ≥1400px). Mobile is unchanged. Screenshots checked. |
| OAuth return page | ✅ | The callback now returns to `/more`. |
| Production data verification | ✅ | First production runs, 2026-12-11: 59 contiguous account days (Oct 13 to Dec 10), 20 of 20 posts, 0% nulls on post metrics, 58/59 days with hourly activity, no out-of-range values. Activity fits UTC (r=0.92 vs ET −0.15). Health report logged after every run and shown in More. |
| First-run fixes | ✅ | Health crashed on days without activity (JSON null). Hashtag keywords with spaces were rejected by TikTok. vidIQ sessions never read stated costs, so every paid call was refused. Per-step and refusal logging added. |

## Radar 3 correction (2026-12-11)
- [x] Audit of production radar-2 ideas: 1 of 10 relevant ("monkey app rizz"); root causes recorded (trending phrases as ideas, substring relevance at 0.3, stock sounds at fixed 0.55, renormalised missing data, no category research)
- [x] Audience profile v2 (US, English, 18-29, personality-driven entertainment, new-audience goal) and 10 categories, each with its own audience, research query, match phrases, seeds and priority
- [x] Profile and categories editable in More, validated server-side (owner edits are never overwritten by default upgrades)
- [x] Brand and viewer gate (`fit.py`) applied before ranking: category match, exclusion and sensitive terms, viewer fit >= 0.5
- [x] Targeted vidIQ category research with follower tiers <100K / <25K / <5K; research before handle checks; bootstrap allowance
- [x] Breakout vs ordinary-post contrast (weekly)
- [x] Ideas only from researched breakouts; thin evidence labelled speculative; up to 7 ideas, max 2 per category
- [x] Full brief per idea (fit, inspiration links + metrics, opportunity, hook, steps, length, caption, keywords, hashtags, sound, post time, confidence, freshness)
- [x] vidIQ comparables tested: video-chat query 5/10 on brand after gate, GTA RP 8/8
- [x] Production regeneration with research credits (2026-12-12 run 12: 20 credits, gta/rizz/reactions/streaming, 80 videos)

## Research Intelligence V4 (2026-12-12)
- [x] Qualitative audit of the 80 cached videos: most "breakouts" were clip pages of famous streamers, not small creators' own work
- [x] Originality classifier (`classify.py`): 5 original types, 4 culture types, uncertain; decided by vidIQ description, caption, tags/mentions and size, never by username alone
- [x] Three engines: Original Creator Discovery (only proof), Influencer Intelligence (watchlist's own videos, context only), Cultural & Trend Intelligence (reposts/edits/compilations, talking points only)
- [x] Influencer study replaces the empty `creatorHandles` sweep: one watchlist creator's latest videos per week (5 credits); profile-videos parser fixed (also fixes the weekly contrast)
- [x] Ten separate scoring dimensions with measured / estimated / inferred labels; unknown dimensions left out and lower confidence; viewer alignment inferred and capped below perfect; per-category personality (dance not penalised)
- [x] Concept library: specific, recordable ideas per category (record, steps, entertainment, why viewers return, hook, caption, keywords, tags, sound); variants rotate by date
- [x] SEO validation (`seo.py`): malformed, truncated, generic, unrelated and wrong-creator hashtags/keywords removed; removals shown in the brief
- [x] Research weights per category (15/15/15/10/10/10/8/7/5/5), owner-editable; research order follows weights, never-researched first
- [x] Content preferences (max ideas 5, max gaming 1, min score 70, min originality 0.6) and known-creator list, editable in More
- [x] No speculative filler: an idea needs original-creator proof
- [x] Acceptance test re-scoring the 80 cached production videos (18 original, 58 culture, 2 uncertain)
- [x] Production: regenerate (0 credits), audit log with engine classification, old vs new ranking (radar run 12, 4 ideas, all from original creators)
- [ ] Research the 6 categories with no data yet (Monkey/Omegle, interviews, talking, relatable, dance, lifestyle) at 20 credits/night
- [ ] Owner review of the actual recommendations before marking the Daily Content Radar complete

## Radar 5 and V2 audit (2026-12-12)
Status: the Daily Content Radar is **not complete**. It stays open until all ten categories are researched and you have reviewed real recommendations.
- [x] Up to five ideas, fewer when evidence is thin; no filler (unchanged rule, still enforced)
- [x] Feedback on every idea (would record / not my style / wrong audience / too generic / already done / save for later); stored in `idea_feedback`, undoable, capped and decaying score effects shown on the idea
- [x] Reaction ideas name the actual video (link, views, outlier, age, opportunity, angle, credit rules), or are held back when no fresh clip qualifies; original creators are never roast material
- [x] Every format has specific scenes; SEO follows the clip being reacted to
- [x] "Why this time?" on every idea: follower-activity evidence, one-hour-lead rule of thumb, time-zone assumption, test slots
- [x] Influencer intelligence uses only posts on the creator's own handle; the saved @kaicenat pull is imported (production run 13 shows his 10 own posts); context only cites posts that beat the creator's own median
- [x] Influencer study first each week, then categories; never-researched categories first
- [ ] Remaining categories researched (plan: 3 on 12-13, about 3 more when the reserve is released around 12-18; all ten by about 12-19 on renewable credits, no purchase)
- [x] Hybrid AI layer built (`ai.py`, Claude Haiku 5.5, structured output, validated by the math, dollar budget, one trial slot), **off**
- [ ] 🔒 AI layer on: needs your approval for an Anthropic API account and key (a purchase)
- [x] Comparison and cost estimates in `docs/AI_ENGINE.md`
- [x] Production: radar-5 run 13 (4 ideas; reaction target @balloonclips2025 named; posting times 1 PM / 4 PM / 7 PM ET with evidence)
- [ ] Owner review of radar-5 ideas with the new feedback buttons

### V2 feature audit (end-to-end run through the API with synthetic 1080p and vertical videos)
| Feature | Result |
|---|---|
| Upload, type and size check, private download | ✅ works |
| Analysis | 🐞→✅ Loudness timeline was always empty on FFmpeg 6 (per-frame log needs `-loglevel verbose`), so every clip looked equally quiet. Fixed; integrated loudness now from the EBU R128 summary |
| Automatic clipping | 🐞→✅ The best clip was 0-12 s and missed the hype moment; it now picks 40-52 s (the loud section) |
| Pause detection / jump cuts | 🐞→✅ A quiet recording counted as 100% pause; the threshold is now relative to the recording's loudness (7.8%) |
| Enhancements (reframe 9:16 fill/fit, loudnorm, sharpen) | ✅ 1080x1920 output; -24 and -56 LUFS sources normalized to -14.5 / -14.0 LUFS; 75 s 1080p clip analyzed in ~9 s, rendered in ~13 s locally |
| Humanizer (rules) | 🐞→✅ Deleting hype words broke sentences ("this is a!"); they are now replaced ("this is wild!") |
| Humanizer (AI) | ✅ Moved onto the shared AI layer (one switch, one dollar budget, two options); off until approved |
| Approval, scheduling, dispatch | ✅ hash-bound approval, edit voids it, at the time the package moves to "Time to post" with manual instructions; never calls a provider |
| Performance lab | 🐞→✅ The built-in timing test claimed 7 PM was nearer the follower peak (it is not) and never tested 1 PM; replaced with a 1 PM vs 4 PM vs 7 PM test with multi-arm verdicts |
| Inspiration analysis | ✅ offline tests only; not run live (10 credits each, run when you choose a video) |
| Draft captions for uploads | 🟡 still generic (category keyword) unless the package starts from a radar idea; start packages from an idea |
| Storage | 🔒 still temporary until you approve a small Railway volume |

## V6: AI across the app, persistent storage, production demonstration (2026-12-12)
Approved: Anthropic API at most $2/month; 5 GB volume within $15/month total.

| Item | Status |
|---|---|
| AI core: per-task token limits, worst-case reservation under a row lock, settled real cost, call ledger, answer cache, cached creator brief | ✅ tested (40 concurrent calls stay under the cap) |
| Full context: ideal viewer, brand preferences, categories, watchlist, 25 own posts with views vs usual, lab verdicts, feedback, taste memo | ✅ |
| Originality classification: AI read merged with the rules by fixed rules (influencer stays influencer; AI overrides only when sure) | ✅ |
| Ideal-viewer alignment: 50% vidIQ audience + 50% AI viewer fit, still capped | ✅ |
| Cultural/comedic context, angle, captions (Humanized), SEO flags on every idea | ✅ |
| Compare mode → full mode after feedback validation (deterministic gate) | ✅ tested both modes |
| Inspiration interpretation (category validated, fit clamped) | ✅ code; ⏳ real link queued, runs when vidIQ credits allow |
| Pre-post check: measured checks + AI review of 4 keyframes | ✅ tested with a real ffmpeg video |
| Performance review (claims without real post ids dropped), taste memo, lab readings (contradictions replaced), creator readings | ✅ tested |
| Frontend: AI page, AI read on ideas, inspiration reading, lab reading, pre-post check, storage bar, storage warning on Today | ✅ build passes, 390 px phone checked locally |
| Mobile layout: cards overflowed the phone width (grid children without `min-width: 0`, unbreakable URLs) | ✅ fixed: every page fits 390 px |
| Persistent volume, retention rules, capacity warnings, temp cleanup, never auto-delete originals | ✅ deployed, maintenance runs at start |
| Production Studio self-test with real footage | ⏳ first run found a real bug: 4K render killed at the 1 GB memory limit; fixed (thread caps, 783 → 409 MB); rerun pending |
| AI in production | ⏳ waits for the owner's `ANTHROPIC_API_KEY` |
| Owner phone check of feedback buttons, AI reads, uploads | ⏳ owner |

**Not complete.** The app is not marked complete until the self-test, AI in production and the inspiration test have been demonstrated.

## Phases 3-7
| Phase | Item | Status |
|---|---|---|
| 3 | Breakout finder: daily topic research by category, ad-hoc search (5 credits, confirm), small-creator filter | ✅ |
| 3 | Inspiration analyzer: vidIQ scene-by-scene breakdown (10 credits, confirm, async job poll) + similar breakouts | ✅ (unit) / 🟡 first live call |
| 3 | Similarity | ✅ category + token overlap. pgvector was not needed at this data size, so no new DB extension. |
| 4 | Upload (streamed, size-capped, type-checked, private, owner-only download) | ✅ |
| 4 | Publishing package with research defaults (keywords, hashtag set, sound, best slot, evidence) | ✅ |
| 4 | Humanizer: free rules; optional Claude rewrite through the shared AI layer (dollar budget) | ✅ / 🔒 AI needs your approval |
| 4 | Post-mortems (index vs recent median, completion, 3 s hold, sources, followers/1K views) | ✅ |
| 5 | Clip finder with spec score 25/20/20/15/10/10, non-overlapping top 5 | ✅ |
| 5 | Enhancement advice + render: 9:16 fill/fit, loudnorm, denoise, sharpen, color, jump cuts | ✅ |
| 5 | Runs on `jsi-app` (FFmpeg in the image), owner toggle, one job at a time | ✅ / 🔒 toggle is yours |
| 5 | Upload retention 30 days (cleanup job) | ✅ |
| 5 | Persistent storage | 🔒 Needs your approval for a small Railway volume. Until then, files are temporary. |
| 6 | Full state machine (uploaded → … → confirmed published), illegal moves refused | ✅ |
| 6 | Approval bound to the package hash; edits void it; review shows exactly what is approved | ✅ |
| 6 | Scheduling → "Time to post" → auto-confirm by caption match with the collected post | ✅ |
| 6 | TikTok draft-to-inbox / direct post | 🔒 Not wired. Manual posting only, and no write tool is allowlisted. Needs separate approval. |
| 6 | Buffer evaluation | Not adopted. Buffer would be a paid subscription and another party with posting rights. Manual posting with reminders covers the need at $0. |
| 7 | Algorithm lab: views-index experiments (1 PM vs 4 PM vs 7 PM, short vs long, keyword captions, owner-defined), bootstrap 90% CI, winner only when significant | ✅ |
| 7 | Attribution: impression-source shares, early vs recent, correlation with wins | ✅ |

## Test results (latest)
- **Backend:** 171 passed (2026-12-12, V6: AI layer, storage, self-test). Earlier: 157 passed (radar 5 + V2 audit fixes). Earlier: 140 passed (research intelligence V4). Earlier: 116 passed (radar 3). Earlier: 108 passed (after Phases 3–7). Earlier: 77 passed (pytest, Postgres 16). Covers security units, data normalizers on real TikTok response shapes, budget caps and race, radar end-to-end, collector idempotency, OAuth state binding, expiry and single use, single-flight refresh, access control on every data route, CSRF, rate limit, handle validation, static path traversal, security headers.
- **Frontend:** TypeScript strict and `next build` pass. Mobile screenshots checked.
- **Bugs found and fixed by tests:**
  - Failed logins were rolled back, so the rate limiter never triggered.
  - Concurrent token refresh could deadlock the event loop.
  - A refresh failure status was rolled back.
  - A `..` handle was accepted.

## Unresolved dependencies
1. **Owner:** set `OWNER_PASSWORD` and `VIDIQ_API_KEY` on `jsi-app` in Railway.
2. **Owner:** sign in to the app and tap Connect TikTok. This starts historical collection.
3. **Unverified until the first live run:** vidIQ `tiktok_profile_videos` field names. The normalizer accepts common aliases, and raw payloads are kept for re-derivation.
4. **Assumed:** the TikTok follower-activity hours are read as UTC (the overnight low at 7-9 UTC = 2-4 AM ET fits; if TikTok used local time, every suggested hour shifts). Changeable in Settings; the 1/4/7 PM lab test settles it with your own posts.
5. **pgvector:** not installed yet. It will be added through Railway's extension tools in Phase 3.

## Cost
- **Before JSI:** projected $6.70 per month (website only).
- **After JSI:** checked after the first day of usage. The target is ≤ $15, with an alert before that.
