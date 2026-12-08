import logging
import logging.handlers
import re
from pathlib import Path
from .config import Settings

_SENSITIVE = re.compile(r"(?i)(password|token|secret|authorization)=([^&\s]+)")

class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _SENSITIVE.sub(r"\1=[REDACTED]", super().format(record))

def configure_logging(settings: Settings) -> None:
    Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
    formatter = RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S%z")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    file_handler = logging.handlers.RotatingFileHandler(Path(settings.log_dir) / "latest.log", maxBytes=5000000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(settings.log_level.upper())
    root.addHandler(console)
    root.addHandler(file_handler)
