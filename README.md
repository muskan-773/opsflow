# OpsFlow — Operations Under Pressure

[![CI](https://github.com/muskan-773/opsflow/actions/workflows/ci.yml/badge.svg)](https://github.com/muskan-773/opsflow/actions/workflows/ci.yml)

**Live app:** https://opsflow-nine-steel.vercel.app  
**Live API:** https://opsflow-api-g631.onrender.com (`/docs` for Swagger UI, `/health` for health)  
**Author:** Muskan Kumari — Galgotias University  
**Repository:** https://github.com/muskan-773/opsflow

OpsFlow is an internal operations management system. Teams create operational
work items (incidents, customer issues, payments, compliance checks, tasks),
assign them, and move them through a strictly controlled workflow:
`Open → In Progress → Awaiting Approval → Resolved → Closed`, where only a team
Lead or Admin can approve.

The build focuses on **correctness under pressure** rather than feature count:
atomic task claiming, optimistic locking, idempotent creates, server-enforced
role-based access, an append-only activity trail written in the same database
transaction as every change, and a transactional outbox worker for reliable
background notifications.

> **Free-tier note:** the API (Render) and database (Neon) sleep when idle,
> so the first request after a pause can take ~30–60 seconds to wake up.

<!-- SCREENSHOT: dashboard — uncomment after adding docs/img/dashboard.png
![Dashboard](docs/img/dashboard.png)
-->

---

## Architecture

```mermaid
flowchart LR
    subgraph Browser["Frontend (React 18 + Vite)"]
        UI["Login · Dashboard · Work Items · Detail"]
    end

    subgraph Edge["Routing"]
        Proxy["Dev: Vite proxy :5173<br/>Docker: Nginx :80<br/>Prod: Vercel + CORS"]
    end

    subgraph API["FastAPI Backend :8000 (Render)"]
        Routes["Routes: /auth · /items · /dashboard"]
        Authz["permissions.py — team/role checks"]
        Services["Services: work_items · dashboard · outbox"]
    end

    subgraph DB["PostgreSQL (Neon)"]
        Core["users · teams · memberships<br/>work_items · comments"]
        Safety["activity_events (append-only)<br/>idempotency_keys"]
        Async["outbox_jobs · processed_notifications"]
    end

    Worker["worker.py — outbox processor<br/>(retry backoff + dedup)"]

    UI --> Proxy --> Routes --> Authz --> Services
    Services -->|"atomic conditional SQL"| Core
    Services -->|"same-transaction audit"| Safety
    Services -->|"same-transaction enqueue"| Async
    Worker -->|"poll pending jobs"| Async
```

**One rule to remember when explaining this project:** every mutation — item
update, its activity event, and its outbox job — is flushed inside a single
database transaction and committed together. Either all three persist, or none
do. The audit log can never disagree with the data.

---

## Tech Stack

| Layer | Choice | Why |
|---|---|---|
| Backend | Python · FastAPI · SQLAlchemy 2.x | Typed schemas (Pydantic), thin routes, testable service layer |
| Database | PostgreSQL (Neon in production) | ACID transactions, row locks, unique constraints |
| Driver | psycopg 3 (`psycopg[binary]`) | Modern binary driver, works on Render's Python image |
| Auth | JWT (python-jose) + bcrypt | Stateless bearer tokens, salted hashing |
| Frontend | React 18 · Vite · React Router v6 | Small, fast builds; plain fetch client (no extra deps) |
| Background | `worker.py` transactional outbox | Reliable notifications without an external queue |
| Tests | pytest · FastAPI TestClient | API-level tests for every critical behaviour |
| Hosting | Render (API + worker) · Vercel (frontend) · Neon (DB) | Free-tier production deployment |

---

## Live Demo

1. Open **https://opsflow-nine-steel.vercel.app**
2. Log in with any demo account below (the login page has quick-fill buttons).
3. Try the flows: create a work item, claim an unassigned urgent item, edit
   with optimistic locking, move an item through the workflow, approve as a
   Lead, and watch the activity timeline grow.

<!-- SCREENSHOT: login page — uncomment after adding docs/img/login.png
![Login](docs/img/login.png)
-->

---

## Demo Credentials

All passwords are bcrypt-hashed at seed time; nothing is stored in plaintext.

| Role | Team | Email | Password |
|------|------|-------|----------|
| Admin | All teams | `admin@opsflow.demo` | `admin123` |
| Lead | Operations | `lead.ops@opsflow.demo` | `lead123` |
| Lead | Payments | `lead.pay@opsflow.demo` | `lead123` |
| Lead | Support | `lead.sup@opsflow.demo` | `lead123` |
| Member | Operations | `member.ops@opsflow.demo` | `member123` |
| Member | Payments | `member.pay@opsflow.demo` | `member123` |
| Member | Support + Ops | `member.sup@opsflow.demo` | `member123` |
| Viewer | Operations | `viewer.ops@opsflow.demo` | `viewer123` |

Role powers (enforced **on the server** for every request):

- **Admin** — global superuser across all teams.
- **Lead** — read, create, edit any team item, assign/reassign, transition, **approve**.
- **Member** — create, claim unassigned items, edit own items, transition (not approve), comment.
- **Viewer** — read-only within the team.

<!-- SCREENSHOT: item detail with workflow buttons + activity — uncomment after adding docs/img/item-detail.png
![Item detail](docs/img/item-detail.png)
-->

---

## The Workflow (server-enforced state machine)

```
Open → In Progress → Awaiting Approval → Resolved → Closed
                       │ reject                 │ reopen
                       └────→ In Progress ←──────┘
```

Allowed transitions are a dictionary of `(from_status, to_status) → roles`:

| Transition | Who may do it |
|---|---|
| `open → in_progress` | member, lead, admin |
| `in_progress → awaiting_approval` | member, lead, admin |
| `awaiting_approval → resolved` **(approve)** | **lead, admin only** |
| `awaiting_approval → in_progress` (reject) | lead, admin |
| `resolved → closed` | lead, admin |
| `resolved → in_progress` (reopen) | lead, admin |

Anything outside this map returns **409**; the right transition by the wrong
role returns **403**. `Closed` is terminal.

---

## The Critical Behaviours

1. **Atomic claiming** — `UPDATE work_items SET assignee_id = :uid WHERE id = :id AND assignee_id IS NULL`. A concurrent second claim updates zero rows → **409**. The database row lock, not application code, guarantees exactly one winner.
2. **Optimistic locking** — every item carries a `version`. Updates run `WHERE id = :id AND version = :v` and bump the version; a stale edit matches zero rows → **409** with the current version, so nothing is silently overwritten.
3. **Idempotent creates** — `POST /items` accepts an `Idempotency-Key` header. The key and the full response are stored in the same transaction as the create; a retry replays the stored response (same item id, never a duplicate). Reusing a key with a different body returns **422**.
4. **Server-enforced authorization** — one module, `app/permissions.py`, resolves each user's role *per team* (from `memberships`) and is called as the first step of every service function. Cross-team reads and writes return **403**, even if the item id is guessed.
5. **Workflow enforcement** — the transition map above is checked on the server; approval additionally requires Lead/Admin.
6. **Transactional audit trail** — every status, assignment, priority and comment change inserts an append-only `activity_events` row inside the same transaction as the change. There is no update or delete path for history.
7. **Transactional outbox** — the same transaction also inserts an `outbox_jobs` row. A worker polls pending jobs, processes each with its own commit, retries failures with exponential backoff (2s/4s/8s, max 3 attempts), then dead-letters the job. The consumer records dispatches in `processed_notifications` keyed uniquely on `job_id`, so a job delivered twice produces exactly one notification.

Each of these has an automated test — see [Testing](#testing).

---

## Proving the Hard Parts (copy-paste)

Login and capture a token:

```bash
curl -s -X POST https://opsflow-api-g631.onrender.com/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"member.ops@opsflow.demo","password":"member123"}'
```

Create an item with an idempotency key — send the exact same request twice and
you get the same item id back, never a duplicate:

```bash
curl -s -X POST https://opsflow-api-g631.onrender.com/items \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-key-1' \
  -d '{"title":"Verify idempotency","type":"incident","priority":"high","team_id":1}'
```

Race two claims on the same unassigned item — exactly one `200`, one `409`:

```bash
curl -s -X POST $API/items/$ID/claim -H "Authorization: Bearer $T1" &
curl -s -X POST $API/items/$ID/claim -H "Authorization: Bearer $T2" &
wait
```

Try an invalid workflow jump (`open → closed`) and observe the rejection:

```bash
curl -s -X POST $API/items/$ID/transition \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"target_status":"closed"}'   # → 409: transition not allowed
```

<!-- SCREENSHOT: claim race showing one success + one 409 rollback — uncomment after adding docs/img/claim-race.gif
![Claim race](docs/img/claim-race.gif)
-->

---

## API Surface (selected)

Interactive docs: **https://opsflow-api-g631.onrender.com/docs**

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/auth/login` | JWT login → `{access_token, user}` |
| GET | `/auth/me` | Current user + team memberships |
| GET | `/items?status=&priority=&assignee_id=&q=&page=&size=` | Server-side search, filter, pagination |
| POST | `/items` | Create (optional `Idempotency-Key`) |
| GET | `/items/{id}` | Detail incl. comments + activity |
| PATCH | `/items/{id}` | Edit (sends `version` → 409 on stale) |
| POST | `/items/{id}/claim` | Atomic claim (409 if taken) |
| POST | `/items/{id}/assign` | Assign / reassign (Lead/Admin) |
| POST | `/items/{id}/transition` | Workflow move (409 invalid / 403 unauthorized) |
| POST | `/items/{id}/comments` | Add comment |
| GET | `/items/{id}/activity` | Paginated history |
| GET | `/dashboard` | Stats + "needs attention" lists |
| GET | `/health` | Liveness probe |

---

## Project Structure

```
opsflow/
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI app, CORS, guarded bootstrap route
│   │   ├── config.py          # Settings from environment / .env
│   │   ├── database.py        # Engine, session, per-request transaction
│   │   ├── models.py          # SQLAlchemy models + indexes
│   │   ├── schemas.py         # Pydantic request/response schemas
│   │   ├── auth.py            # JWT + bcrypt
│   │   ├── permissions.py     # Single authorization module (per team/role)
│   │   ├── activity.py        # Append-only audit writer
│   │   ├── idempotency.py     # Key store / replay
│   │   ├── routes/            # auth, work_items, dashboard
│   │   └── services/          # work_items, dashboard, outbox, seed_data
│   ├── tests/                 # 9 pytest suites (46 tests)
│   ├── worker.py              # Outbox background worker (CLI)
│   ├── seed.py                # Idempotent seeding CLI (self-heals demo hashes)
│   ├── Dockerfile · Dockerfile.worker · pytest.ini
├── frontend/
│   └── src/                   # api client, auth context, components, pages
├── render.yaml                # Blueprint: API web service + outbox worker
├── docker-compose.yml · .env.example
└── docs/                       # DESIGN.md · img/ (screenshots)
```

---

## Running Locally (no Docker)

Prerequisites: Python 3.12+, Node 18+, PostgreSQL 14+.

```bash
# 1. Databases (one-time, as a Postgres superuser)
psql -U postgres -c "CREATE USER opsflow WITH PASSWORD 'opsflowdev';"
psql -U postgres -c "CREATE DATABASE opsflow OWNER opsflow;"
psql -U postgres -c "CREATE DATABASE opsflow_test OWNER opsflow;"

# 2. Backend + seed + API
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python seed.py
uvicorn app.main:app --reload --port 8000

# 3. Outbox worker (separate terminal)
cd backend && source .venv/bin/activate
python worker.py --interval 2        # or --once for a single pass

# 4. Frontend (separate terminal)
cd frontend
npm install && npm run dev           # http://localhost:5173
```

## Running with Docker Compose

```bash
docker compose up --build
```

Starts PostgreSQL, seeds and serves the API (+ worker), and serves the frontend
through nginx reverse-proxying API paths. Compose values are **local
development placeholders only** — real secrets belong in environment variables
on your hosting platform, never in this repository.

---

## Testing

Tests run against an isolated `opsflow_test` database; each test executes
inside a transaction that rolls back, so tests are isolated and
order-independent. The full suite is **46 tests across 9 files**, and CI runs
the same command on every push (badge at the top).

```bash
cd backend && source .venv/bin/activate
pytest -v
```

| Suite | What it proves |
|---|---|
| `test_auth.py` | Login success/failure, `/auth/me`, 401 on protected routes |
| `test_work_items.py` | Create/list/update, pagination, filters, search |
| `test_concurrency.py` | Two real threads claim one item — exactly one wins |
| `test_optimistic_lock.py` | Stale-version edits rejected with 409 |
| `test_idempotency.py` | Repeated key → one item; mismatched reuse → 422 |
| `test_authz.py` | Cross-team read/create/transition → 403; admin override |
| `test_workflow.py` | Valid path, invalid jumps → 409, member approval → 403 |
| `test_outbox.py` | Same-transaction enqueue; duplicate processing → one notification; retry then dead-letter |
| `test_dashboard.py` | Server-side stats scoped to the user's teams |

---

## Production Deployment (current setup)

| Component | Platform | URL / notes |
|---|---|---|
| Database | Neon | `DATABASE_URL` env var on Render only |
| API | Render (Docker) | https://opsflow-api-g631.onrender.com |
| Worker | Render (background worker) | `backend/Dockerfile.worker`, `python worker.py --interval 5` |
| Frontend | Vercel | https://opsflow-nine-steel.vercel.app |

**Render (API) environment variables:**
`DATABASE_URL` (Neon, as `postgresql+psycopg://…`), `JWT_SECRET` (long random
value), `FRONTEND_ORIGIN=https://opsflow-nine-steel.vercel.app`,
`ACCESS_TOKEN_EXPIRE_MINUTES=480`, `ALLOW_DEMO_BOOTSTRAP=false`.

**Render (worker) environment variables:** the same `DATABASE_URL` and
`JWT_SECRET`.

**Vercel environment variable:** `VITE_API_URL=https://opsflow-api-g631.onrender.com`
(baked at build time — redeploy after changing it).

**Seeding production (idempotent, never deletes data):** either run
`python seed.py` in the Render service Shell, or temporarily set
`ALLOW_DEMO_BOOTSTRAP=true` on Render and
`POST https://opsflow-api-g631.onrender.com/bootstrap-demo`, then flip the
flag back to `false`. The endpoint is 403 while the flag is off.

`render.yaml` is committed as a blueprint for recreating the API and worker
services; secrets are marked `sync:false` so they stay dashboard-only.

---

## Known Limitations

- **No public sign-up** — accounts and teams are seeded; internal tools
  typically provision users via directory services (LDAP/SCIM).
- **Notifications simulate delivery** — the worker records dispatches in
  `processed_notifications`; wiring a real email/Slack sender is a handler
  change, not a schema change.
- **Tokens expire in 8 hours** — no refresh-token rotation yet.
- **Search uses SQL `ILIKE`** — fine at tens of thousands of rows; a
  `tsvector` + GIN index is the documented upgrade path at 10× scale.
- **Free-tier cold starts** — first request after idle can take ~30–60s.

## Next Steps (with another week)

1. PostgreSQL full-text search (`tsvector` + GIN) with ranking.
2. `LISTEN/NOTIFY` to wake the outbox worker instantly instead of polling.
3. Refresh-token rotation with revocation.
4. Team-member picker dropdown for the assign modal.
5. Monthly partitioning of `activity_events` and `outbox_jobs`.
