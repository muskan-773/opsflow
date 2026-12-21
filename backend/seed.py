#!/usr/bin/env python3
"""Seed CLI: creates tables, demo users/teams and (on an empty table) sample items.

Run from the backend directory:
  python seed.py            # local dev database (DATABASE_URL from env/.env)
  python seed.py            # inside the Render service shell -> seeds Neon

Safe to run repeatedly: nothing is deleted, missing rows are created, and demo
account password hashes are refreshed in place when they fail to verify.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from app.database import SessionLocal, init_db
from app.services.seed_data import run_seed


def main() -> None:
    print("[seed] Initializing database tables...")
    init_db()

    db = SessionLocal()
    try:
        summary = run_seed(db)
        db.commit()
        print("[seed] Seed completed successfully.")
        print(f"[seed] Summary: {summary}")
        print("\nDemo credentials:")
        print("  Admin:  admin@opsflow.demo       / admin123")
        print("  Lead:   lead.ops@opsflow.demo     / lead123")
        print("  Lead:   lead.pay@opsflow.demo     / lead123")
        print("  Lead:   lead.sup@opsflow.demo     / lead123")
        print("  Member: member.ops@opsflow.demo  / member123")
        print("  Member: member.pay@opsflow.demo   / member123")
        print("  Member: member.sup@opsflow.demo  / member123")
        print("  Viewer: viewer.ops@opsflow.demo  / viewer123")
    except Exception as e:
        db.rollback()
        print(f"[seed] Seed failed: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
