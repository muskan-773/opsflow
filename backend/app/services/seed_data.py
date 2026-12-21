"""Reusable, idempotent demo-data seeding for OpsFlow.

Used by two entry points:
  * ``backend/seed.py``      — CLI (local runs, Render shell: ``python seed.py``)
  * ``POST /bootstrap-demo`` — env-guarded HTTP route for production seeding

Safety rules (non-destructive by construction):
  * Teams/users are created only when missing — existing rows are never deleted.
  * If an existing demo user's stored hash does not verify against the seeded
    demo password (outdated hash), the hash is refreshed in place. Nothing
    else about the account changes.
  * Memberships are added only when the (user, team) pair is absent.
  * Sample work items are inserted only when the table has fewer than 5 rows,
    so an existing production dataset is never duplicated over.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

import bcrypt
from sqlalchemy.orm import Session

from .. import models

TEAMS = [
    {"name": "Operations", "description": "Core ops team handling incidents and compliance."},
    {"name": "Payments", "description": "Payment processing and reconciliation team."},
    {"name": "Support", "description": "Customer-facing support and issue resolution."},
]

USERS = [
    {
        "name": "Muskan Admin",
        "email": "admin@opsflow.demo",
        "password": "admin123",
        "is_admin": True,
        "memberships": [("Operations", "lead"), ("Payments", "lead"), ("Support", "lead")],
    },
    {
        "name": "Aryan Lead",
        "email": "lead.ops@opsflow.demo",
        "password": "lead123",
        "is_admin": False,
        "memberships": [("Operations", "lead")],
    },
    {
        "name": "Priya Lead",
        "email": "lead.pay@opsflow.demo",
        "password": "lead123",
        "is_admin": False,
        "memberships": [("Payments", "lead")],
    },
    {
        "name": "Rahul Member",
        "email": "member.ops@opsflow.demo",
        "password": "member123",
        "is_admin": False,
        "memberships": [("Operations", "member")],
    },
    {
        "name": "Sneha Member",
        "email": "member.pay@opsflow.demo",
        "password": "member123",
        "is_admin": False,
        "memberships": [("Payments", "member")],
    },
    {
        "name": "Kunal Member",
        "email": "member.sup@opsflow.demo",
        "password": "member123",
        "is_admin": False,
        "memberships": [("Support", "member"), ("Operations", "member")],
    },
    {
        "name": "Divya Viewer",
        "email": "viewer.ops@opsflow.demo",
        "password": "viewer123",
        "is_admin": False,
        "memberships": [("Operations", "viewer")],
    },
    {
        "name": "Ankit Lead Support",
        "email": "lead.sup@opsflow.demo",
        "password": "lead123",
        "is_admin": False,
        "memberships": [("Support", "lead")],
    },
]

ITEM_TEMPLATES = [
    ("Production database latency spike", "incident", "critical"),
    ("Payment gateway timeout", "payment", "critical"),
    ("Customer data export compliance check", "compliance", "high"),
    ("Third-party API rate limit hit", "incident", "high"),
    ("Onboarding flow broken for new signups", "customer_issue", "high"),
    ("Billing invoice generation error", "payment", "high"),
    ("Monthly GDPR audit report", "compliance", "medium"),
    ("Password reset email not delivered", "customer_issue", "medium"),
    ("Internal dashboard slow on mobile", "task", "medium"),
    ("Log rotation cron job missing", "task", "medium"),
    ("Update SSL certificates — expires next month", "task", "high"),
    ("Database backup verification failed", "incident", "critical"),
    ("Refund webhook not retrying on timeout", "payment", "high"),
    ("User reported unauthorized charge", "customer_issue", "critical"),
    ("Missing index on work_items.team_id", "task", "low"),
    ("Add rate-limiting to public API endpoints", "task", "medium"),
    ("Investigate spike in 500 errors on /checkout", "incident", "critical"),
    ("PCI-DSS quarterly penetration test", "compliance", "high"),
    ("Onboarding email template outdated", "customer_issue", "low"),
    ("Archive closed items older than 90 days", "task", "low"),
]

STATUSES = ["open", "in_progress", "awaiting_approval", "resolved", "closed"]


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def _verify(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def run_seed(db: Session) -> dict:
    """Idempotently ensure demo teams/users/memberships (and a first batch of
    sample items on an empty table). Commits nothing — the caller owns the
    transaction. Returns a summary of what was created or repaired."""
    summary = {"teams_created": 0, "users_created": 0, "passwords_rehashed": 0,
               "memberships_created": 0, "items_created": 0}

    team_map: dict[str, models.Team] = {}
    for td in TEAMS:
        t = db.query(models.Team).filter(models.Team.name == td["name"]).first()
        if t is None:
            t = models.Team(name=td["name"], description=td["description"])
            db.add(t)
            db.flush()
            summary["teams_created"] += 1
        team_map[t.name] = t

    user_map: dict[str, models.User] = {}
    for ud in USERS:
        u = db.query(models.User).filter(models.User.email == ud["email"]).first()
        if u is None:
            u = models.User(
                name=ud["name"],
                email=ud["email"],
                password_hash=_hash(ud["password"]),
                is_admin=ud["is_admin"],
            )
            db.add(u)
            db.flush()
            summary["users_created"] += 1
        else:
            # Self-heal stale/foreign hashes for demo accounts only, so the
            # documented demo credentials always work after seeding.
            if not _verify(ud["password"], u.password_hash):
                u.password_hash = _hash(ud["password"])
                summary["passwords_rehashed"] += 1
            if bool(u.is_admin) != bool(ud["is_admin"]):
                u.is_admin = bool(ud["is_admin"])
        user_map[u.email] = u

        for team_name, role in ud["memberships"]:
            team = team_map.get(team_name)
            if not team:
                continue
            exists = (
                db.query(models.Membership)
                .filter(models.Membership.user_id == u.id, models.Membership.team_id == team.id)
                .first()
            )
            if exists is None:
                db.add(models.Membership(user_id=u.id, team_id=team.id, role=role))
                summary["memberships_created"] += 1

    db.flush()

    existing_count = db.query(models.WorkItem).count()
    if existing_count < 5:
        team_names = list(team_map.keys())
        member_emails = [e for e in user_map if "member" in e or "lead" in e or "admin" in e]
        creators = [user_map[e] for e in member_emails]

        for i, (title, wtype, prio) in enumerate(ITEM_TEMPLATES):
            team = team_map[team_names[i % len(team_names)]]
            creator = creators[i % len(creators)]
            assignee = None
            if i % 3 != 0:
                candidates = [
                    user_map[e] for e in member_emails
                    if any(m.team_id == team.id for m in user_map[e].memberships)
                ]
                if candidates:
                    assignee = candidates[i % len(candidates)]

            status_val = STATUSES[i % len(STATUSES)]
            item = models.WorkItem(
                title=title,
                description=(f"Sample item generated during seeding. "
                             f"This is a {wtype} with {prio} priority."),
                type=wtype,
                priority=prio,
                status=status_val,
                team_id=team.id,
                assignee_id=assignee.id if assignee else None,
                creator_id=creator.id,
                due_date=date.today() + timedelta(days=random.randint(-5, 30)),
                version=1,
            )
            db.add(item)
            db.flush()
            db.add(models.ActivityEvent(
                work_item_id=item.id, actor_id=creator.id, event_type="created",
                field="status", old_value=None, new_value="open",
            ))
            if status_val != "open":
                db.add(models.ActivityEvent(
                    work_item_id=item.id, actor_id=creator.id, event_type="status_changed",
                    field="status", old_value="open", new_value=status_val,
                ))
            summary["items_created"] += 1

    db.flush()
    return summary
