# -*- coding: utf-8 -*-
"""
📡 Telegram Channels Reader
===========================
Standalone application that reads Telegram channels (history + live),
stores every message in SQLite, and can export / search / parse them.

Uses Telethon (MTProto user account) because the Bot API can only read
channels where the bot itself is an administrator.
"""

__version__ = "1.0.0"

from .config import ReaderConfig, load_env_file
from .storage import MessageStore

__all__ = ["ReaderConfig", "load_env_file", "MessageStore", "__version__"]
