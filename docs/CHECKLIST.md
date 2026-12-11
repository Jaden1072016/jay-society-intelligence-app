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

## Phase 3+ (preserved V2 scope)
| Phase | Scope | Status |
|---|---|---|
| 3 | Inspiration analysis (vidIQ short-form breakdown), small-creator breakout finder (outlier search), pgvector similarity | ⏳ next. Outlier and short-form tools must be verified on the API-key surface first (5–10 credits each) |
| 4 | Upload, publishing package (caption, hashtags, sound, time), Humanizer, post-performance analytics | ⏳. Humanizer needs an AI API key with a spend cap 🔒 |
| 5 | Editor, enhancement, automatic clipping (clip score 25/20/20/15/10/10) | ⏳ 🔒. Needs a media worker (FFmpeg) and private storage |
| 6 | Approval states (uploaded → … → confirmed published), scheduling, TikTok draft-to-inbox, Buffer evaluation | ⏳ 🔒. No publishing without explicit approval of the exact package |
| 7 | Algorithm lab (experiments, attribution) | ⏳ |

## Test results (latest)
- **Backend:** 77 passed (pytest, Postgres 16). Covers security units, data normalizers on real TikTok response shapes, budget caps and race, radar end-to-end, collector idempotency, OAuth state binding, expiry and single use, single-flight refresh, access control on every data route, CSRF, rate limit, handle validation, static path traversal, security headers.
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
4. **Unverified:** the TikTok follower-activity timezone.
5. **pgvector:** not installed yet. It will be added through Railway's extension tools in Phase 3.

## Cost
- **Before JSI:** projected $6.70 per month (website only).
- **After JSI:** checked after the first day of usage. The target is ≤ $15, with an alert before that.
