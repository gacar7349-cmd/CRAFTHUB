"""Single source of truth for the CraftHub application version."""

from backend.app.core.config import PROJECT_ROOT


VERSION_FILE = PROJECT_ROOT / "VERSION"
DEFAULT_APP_VERSION = "0.1.4"


def _read_version() -> str:
    try:
        version = VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        # The production Docker context is backend/ and intentionally does
        # not include repository-level files such as VERSION.
        return DEFAULT_APP_VERSION
    return version or DEFAULT_APP_VERSION


APP_VERSION = _read_version()
