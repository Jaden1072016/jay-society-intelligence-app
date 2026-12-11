# Jay Society Intelligence (JSI)

Private, owner-only content intelligence for TikTok **@thejaysociety**.
It collects first-party TikTok analytics and research data each morning. It adds budget-capped vidIQ creator research. Every day before 7 AM ET it turns this into a short, evidence-backed **Daily Content Radar**.

- **App:** https://jsi-app-production.up.railway.app. It is an installable PWA: in Safari, tap Share, then Add to Home Screen.
- **Status and progress:** [docs/CHECKLIST.md](docs/CHECKLIST.md)
- **How it is built:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Operating it:** [docs/RUNBOOK.md](docs/RUNBOOK.md)

## Layout
| Path | What |
|---|---|
| `backend/jsi` | FastAPI API, collectors, radar and intelligence, providers (TikTok MCP via OAuth, vidIQ MCP via API key) |
| `backend/migrations` | Alembic migrations |
| `backend/tests` | pytest suite (needs a local Postgres) |
| `web` | Next.js static-export PWA, served by the API |
| `Dockerfile` | One image for both Railway services |

## Safety rules enforced in code
- Research tools are read-only through explicit allowlists. Publish, comment, upload and similar tools are refused before any network call.
- vidIQ credits go through a reservation ledger with monthly, daily and per-call caps plus the live provider balance.
- Secrets live only in Railway variables. Logs and stored payloads are redacted, and commenter identities are never stored.
- Nothing is posted to TikTok. Publishing is a later, separately approved phase.
