"""Isolated settings for the backend test suite.

The application reads settings and creates its SQLAlchemy engine at import
time. These values therefore have to be installed before any test imports
``backend.app.main``. The suite must never connect to the developer's real
database or use the real Owner credentials.
"""

import os
import tempfile


os.environ["ENVIRONMENT"] = "test"
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["REDIS_URL"] = "redis://localhost:6379/15"
os.environ["SECRET_KEY"] = "test-only-secret-key-not-for-production-0123456789"
os.environ["OWNER_EMAIL"] = "test-owner@example.com"
os.environ["OWNER_PASSWORD"] = "test-owner-password-123"
os.environ["ALLOWED_ORIGINS"] = "http://testserver,http://localhost:5173"
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="crafthub-test-storage-")
