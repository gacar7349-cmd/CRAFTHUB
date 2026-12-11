"""Backward-compatible database imports.

New application code should import database primitives from
``backend.app.core.database``. This adapter keeps existing modules and tests
stable while the codebase is migrated incrementally.
"""

from backend.app.core.config import PROJECT_ROOT
from backend.app.core.database import Base, SessionLocal, engine, get_db, init_db

__all__ = ["Base", "PROJECT_ROOT", "SessionLocal", "engine", "get_db", "init_db"]
