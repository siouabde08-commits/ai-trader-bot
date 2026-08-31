# -*- coding: utf-8 -*-
"""Configuration for the Telegram channels reader.

Credentials are read from environment variables (or a local .env file) and are
never stored in the repository.  Get `api_id` / `api_hash` from
https://my.telegram.org -> API development tools.
"""

import os
from dataclasses import dataclass, field
from typing import List, Optional

ENV_FILE = ".env"


def load_env_file(path: str = ENV_FILE) -> dict:
    """Load simple KEY=VALUE pairs from a .env file into os.environ.

    Existing environment variables always win, so the shell can override the
    file.  Lines starting with '#' and blank lines are ignored.
    """
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            values[key] = value
            os.environ.setdefault(key, value)
    return values


def _split_list(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]


def _as_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "y")


@dataclass
class ReaderConfig:
    """Everything the reader needs to run."""

    api_id: int
    api_hash: str
    session: str = "telegram_reader"
    phone: Optional[str] = None
    db_path: str = "telegram_messages.db"
    channels: List[str] = field(default_factory=list)
    download_media: bool = False
    media_dir: str = "media"
    parse_signals: bool = False
    proxy: Optional[str] = None

    @classmethod
    def from_env(cls, env_file: str = ENV_FILE) -> "ReaderConfig":
        load_env_file(env_file)
        api_id = os.getenv("TELEGRAM_API_ID", "").strip()
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        if not api_id or not api_hash:
            raise SystemExit(
                "❌ Missing TELEGRAM_API_ID / TELEGRAM_API_HASH.\n"
                "   1) Open https://my.telegram.org -> API development tools\n"
                "   2) Copy .env.example to .env and fill in the values."
            )
        if not api_id.isdigit():
            raise SystemExit("❌ TELEGRAM_API_ID must be a number.")
        return cls(
            api_id=int(api_id),
            api_hash=api_hash,
            session=os.getenv("TELEGRAM_SESSION", "telegram_reader"),
            phone=os.getenv("TELEGRAM_PHONE") or None,
            db_path=os.getenv("TELEGRAM_DB", "telegram_messages.db"),
            channels=_split_list(os.getenv("TELEGRAM_CHANNELS")),
            download_media=_as_bool(os.getenv("TELEGRAM_DOWNLOAD_MEDIA"), False),
            media_dir=os.getenv("TELEGRAM_MEDIA_DIR", "media"),
            parse_signals=_as_bool(os.getenv("TELEGRAM_PARSE_SIGNALS"), False),
            proxy=os.getenv("TELEGRAM_PROXY") or None,
        )

    def proxy_tuple(self):
        """Parse a proxy string like 'socks5://host:port' into Telethon's format."""
        if not self.proxy:
            return None
        try:
            import socks  # provided by PySocks
        except ImportError:
            raise SystemExit("❌ TELEGRAM_PROXY is set but PySocks is not installed (pip install pysocks)")
        scheme, _, rest = self.proxy.partition("://")
        host, _, port = rest.partition(":")
        kinds = {"socks5": socks.SOCKS5, "socks4": socks.SOCKS4, "http": socks.HTTP}
        if scheme not in kinds or not host or not port.isdigit():
            raise SystemExit("❌ TELEGRAM_PROXY must look like socks5://host:port")
        return (kinds[scheme], host, int(port))
