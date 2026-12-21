"""OpsFlow FastAPI application entry point.

Run with:
  cd backend && uvicorn app.main:app --reload --port 8000
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import init_db, get_db
from .routes import auth, work_items, dashboard
from .services.seed_data import run_seed

app = FastAPI(
    title="OpsFlow — Operations Under Pressure",
    description=(
        "Internal operations management API. "
        "Work items, team-based roles, atomic claiming, optimistic locking, "
        "idempotency, workflow enforcement, and append-only activity history."
    ),
    version="1.0.0",
    contact={"name": "Muskan Kumari"},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "http://localhost:3000"],
    # Any *.vercel.app deployment (main app or preview) may call the API.
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Current-Version"],
)

app.include_router(auth.router)
app.include_router(work_items.router)
app.include_router(dashboard.router)


@app.on_event("startup")
def on_startup():
    """Create tables on startup. Retries briefly so the backend can boot
    before Postgres is fully ready in docker-compose."""
    import time
    last_err = None
    for _ in range(15):
        try:
            init_db()
            return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(2)
    raise RuntimeError(f"Could not initialize database: {last_err}")


@app.get("/", tags=["health"])
def root():
    return {
        "service": "opsflow-api",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "service": "opsflow-api"}


@app.post("/bootstrap-demo", tags=["admin"])
def bootstrap_demo(db=Depends(get_db)):
    """Idempotent demo-data seeding for production, behind an env switch.

    Enabled only when ALLOW_DEMO_BOOTSTRAP=true is set on the service
    (Render). The seeding itself is non-destructive: creates missing teams/
    users/memberships, repairs demo password hashes that fail to verify, and
    never deletes or overwrites unrelated data. Runs inside the request
    transaction, so it commits atomically via get_db.
    """
    if not settings.allow_demo_bootstrap:
        raise HTTPException(
            status_code=403,
            detail="Demo bootstrap is disabled. Set ALLOW_DEMO_BOOTSTRAP=true to use it.",
        )
    summary = run_seed(db)  # commits with the request transaction
    return {"status": "seeded", "summary": summary}
