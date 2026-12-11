# Architecture

## Deployment (Railway project `jay-society-intelligence`)
| Service | Role | Notes |
|---|---|---|
| `website` | Existing marketing site | **Untouched** |
| `Postgres` | Railway official PostgreSQL | pgvector is added via Railway's extension tools when Phase 3 needs embeddings |
| `jsi-app` | FastAPI API + static PWA | Sleeps when idle to save cost; runs migrations on start |
| `jsi-collector` | Same image, cron `15 10 * * *` UTC (5:15 AM EST / 6:15 AM EDT) | `python -m jsi.jobs daily`, then retention cleanup |

### ADR-1: lean deployment (documented deviation from spec section 2)
The spec names `jsi-web`, `jsi-api`, `jsi-worker` and `jsi-db`. Phase 1 merges web and API into one service, with the static Next.js export served by FastAPI. The "worker" is a Railway cron service. This keeps the bill inside the approved $10–15 per month. A long-running worker for FFmpeg and media processing (Phase 5) needs owner approval before it is created.

### ADR-2: provider adapters over MCP
- **TikTok:** the Business organic MCP server, with OAuth 2.1 dynamic client registration, PKCE S256 and server-side state bound to the owner session (10-minute TTL, single use). Tokens are encrypted with AES-256-GCM, using HKDF from `TOKEN_ENC_KEY` and the purpose string as associated data. Refresh is single-flight: an in-process lock plus a Postgres advisory lock, held across the whole refresh transaction.
- **vidIQ:** the MCP server with a Bearer API key. The free balance is checked every run. Paid calls reserve credits first and are never auto-retried; an ambiguous transport failure counts as spent until the balance reconciles.
- **Every call is recorded with lineage** in `provider_calls`: provider, tool, sanitized params, status, duration, request id, credits and job run. The sanitized payload is kept 90 days in `raw_payloads`, so derived rows can be rebuilt.
- **Status classification:** each result is classed as `ok`, `empty`, `provider_error`, `transport_error`, `refused` or `malformed`. TikTok `code != 0` is an error, and a valid-empty result is not.
- **Circuit breaker:** it opens for 5 minutes after 5 consecutive transport failures.

### ADR-3: data rules
- **UTC storage, America/New_York display.** A missing metric is NULL, never 0.
- **Zero-fill protection:** a later 0 never overwrites an observed positive daily value; the ignored zero is kept in `stale_overrides`.
- **Post snapshots dedupe on a metrics hash.** Unchanged observations extend `confirmed_until`.
- **Signed CDN thumbnail URLs are not stored.** Commenter names and IDs are dropped, and comments keep only the text plus a hashed comment key.

## Intelligence (backend/jsi/intel.py, radar.py)
Every number carries a label: measured, estimated, hypothesis or missing.

- **Opportunity score (Radar):**

  | Component | Weight |
  |---|---|
  | Trend momentum | 25% |
  | Comparable-creator breakout | 25% |
  | Audience relevance | 20% |
  | Own history | 15% |
  | Competition | 10% |
  | Feasibility | 5% |

  Missing components are dropped and the remaining weights renormalized. Confidence is high, medium or low by the share of the weight backed by data.
- **Candidate sources:**
  - TikTok search suggestions (trending and related to category seeds)
  - Commercial Music Library climbers
  - Watchlist breakouts, at 2x or more of the creator's median views
  - Your own recent winners, at 2x or more of your median
- **Diversity:** at most 2 ideas per category, 5–10 ideas in total.
- **SEO keyword score:**

  | Component | Weight |
  |---|---|
  | Relevance | 30% |
  | Proxy demand (search rank) | 20% |
  | Momentum (rank change across days) | 20% |
  | Competition (hashtag post count, log scale) | 15% |
  | Breakout evidence | 10% |
  | Freshness | 5% |
- **Posting times:** hourly follower activity (TikTok gives no timezone, so UTC is assumed and labelled a hypothesis), shifted 1 hour earlier, combined with your own views by posting hour. The 4 PM and 7 PM ET experiment slots are always offered.
- **Content-specific:** categories carry `needs_text` and `needs_speech` flags, so dance and music are not penalized for having no text or speech.

## Security
- **Owner login:** argon2 (`OWNER_PASSWORD` or `OWNER_PASSWORD_HASH`). A random 32-byte session token is stored hashed, in an HttpOnly, Secure, SameSite=Lax cookie that lasts 30 days.
- **CSRF:** write requests need the `x-csrf-token` header, held in memory only and rotated on page load, plus an Origin check.
- **Login rate limit:** 5 failures per IP per 15 minutes, 30 per day overall. Failed attempts are recorded outside the request transaction.
- **Headers:** CSP, `frame-ancestors 'none'`, nosniff, no-referrer, HSTS, and `no-store` on the API.
- **Logs** are JSON lines passed through the redactor, which un-escapes before matching. Known secret values, Bearer tokens, JWTs, OAuth codes and state, and CDN signatures are masked.
- **SSRF:** provider URLs are fixed in config. There is no user-supplied fetch in Phase 1, and the import endpoint accepts JSON only.
