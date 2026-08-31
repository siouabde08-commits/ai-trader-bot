# -*- coding: utf-8 -*-
"""The Telegram client itself: history download + live listening."""

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from .config import ReaderConfig
from .signals import parse_signal
from .storage import MessageStore

try:
    from telethon import TelegramClient, events
    from telethon.errors import FloodWaitError
    from telethon.tl.types import Channel, Chat, User
    TELETHON_AVAILABLE = True
except ImportError:  # keep the package importable without the dependency
    TELEGRAM_IMPORT_ERROR = (
        "❌ Telethon is not installed.\n"
        "   pip install -r requirements-telegram-reader.txt"
    )
    TELETHON_AVAILABLE = False

log = logging.getLogger("telegram_reader")

LINK_RE = re.compile(r"(?:https?://)?t\.me/(?:s/)?(?P<name>[A-Za-z0-9_]+)")
USERNAME_RE = re.compile(r"@([A-Za-z0-9_]{4,32})")
# t.me paths that are not channel names
RESERVED_NAMES = {"joinchat", "s", "c", "share", "proxy", "addstickers", "addtheme", "socks"}


def normalize_ref(ref: str) -> Any:
    """Turn '@name', 't.me/name', '-1001234567890' or '1234' into a Telethon ref."""
    ref = str(ref).strip()
    link = LINK_RE.search(ref)
    if link:
        return link.group("name")
    if ref.lstrip("-").isdigit():
        return int(ref)
    return ref.lstrip("@")


def extract_channel_refs(text: str) -> List[str]:
    """Pull channel references out of arbitrary pasted text.

    Understands t.me links, @usernames and bare numeric ids, so a page or a
    list copied from anywhere can be fed straight into ``--from-file``.
    Duplicates are removed while keeping the original order.
    """
    refs: List[str] = []
    for match in LINK_RE.finditer(text):
        name = match.group("name")
        if name.lower() not in RESERVED_NAMES:
            refs.append(name)
    for match in USERNAME_RE.finditer(text):
        refs.append(match.group(1))
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and line.lstrip("-").isdigit():
            refs.append(line)

    seen = set()
    unique = []
    for ref in refs:
        key = ref.lower()
        if key not in seen:
            seen.add(key)
            unique.append(ref)
    return unique


def load_channel_file(path: str) -> List[str]:
    """Read channel references from a text file (one per line, or pasted text)."""
    with open(path, "r", encoding="utf-8") as fh:
        return extract_channel_refs(fh.read())


def entity_kind(entity: Any) -> str:
    if isinstance(entity, User):
        return "user"
    if isinstance(entity, Chat):
        return "group"
    if isinstance(entity, Channel):
        return "megagroup" if getattr(entity, "megagroup", False) else "channel"
    return "unknown"


def entity_title(entity: Any) -> str:
    title = getattr(entity, "title", None)
    if title:
        return title
    first = getattr(entity, "first_name", "") or ""
    last = getattr(entity, "last_name", "") or ""
    return (first + " " + last).strip() or str(getattr(entity, "id", "?"))


def media_kind(message: Any) -> Optional[str]:
    if getattr(message, "photo", None):
        return "photo"
    if getattr(message, "video", None):
        return "video"
    if getattr(message, "voice", None):
        return "voice"
    if getattr(message, "audio", None):
        return "audio"
    if getattr(message, "document", None):
        return "document"
    if getattr(message, "webpage", None):
        return "webpage"
    return None


class TelegramReader:
    """Reads one or more channels and persists everything into SQLite."""

    def __init__(self, config: ReaderConfig, store: Optional[MessageStore] = None):
        if not TELETHON_AVAILABLE:
            raise SystemExit(TELEGRAM_IMPORT_ERROR)
        self.config = config
        self.store = store or MessageStore(config.db_path)
        self.client = TelegramClient(
            config.session, config.api_id, config.api_hash, proxy=config.proxy_tuple()
        )
        self._entity_cache: Dict[str, Any] = {}

    # ----------------------------------------------------------------- lifecycle
    async def start(self) -> "TelegramReader":
        await self.client.start(phone=self.config.phone)
        me = await self.client.get_me()
        log.info("✅ Signed in as %s (id=%s)", entity_title(me), me.id)
        return self

    async def stop(self) -> None:
        await self.client.disconnect()
        self.store.close()

    async def __aenter__(self) -> "TelegramReader":
        return await self.start()

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    # ------------------------------------------------------------------ entities
    async def resolve(self, ref: str) -> Any:
        key = str(ref)
        if key not in self._entity_cache:
            entity = await self.client.get_entity(normalize_ref(ref))
            self._entity_cache[key] = entity
        return self._entity_cache[key]

    async def register(self, entity: Any) -> int:
        """Store the channel row and return its id."""
        self.store.upsert_channel(
            channel_id=entity.id,
            username=getattr(entity, "username", None),
            title=entity_title(entity),
            kind=entity_kind(entity),
        )
        return entity.id

    async def list_dialogs(self, limit: Optional[int] = None,
                           only_channels: bool = True) -> List[Dict[str, Any]]:
        """List the chats the signed-in account can read."""
        out = []
        async for dialog in self.client.iter_dialogs(limit=limit):
            entity = dialog.entity
            kind = entity_kind(entity)
            if only_channels and kind not in ("channel", "megagroup"):
                continue
            out.append({
                "id": entity.id,
                "title": entity_title(entity),
                "username": getattr(entity, "username", None),
                "kind": kind,
                "unread": dialog.unread_count,
            })
        return out

    # ------------------------------------------------------------------ messages
    def _row(self, message: Any, channel_id: int, media_path: Optional[str] = None) -> Dict[str, Any]:
        date = message.date or datetime.now(timezone.utc)
        sender = getattr(message, "sender", None)
        return {
            "channel_id": channel_id,
            "message_id": message.id,
            "date": date.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "date_ts": int(date.timestamp()),
            "text": message.message or "",
            "sender_id": getattr(message, "sender_id", None),
            "sender_name": getattr(message, "post_author", None) or (entity_title(sender) if sender else None),
            "reply_to": getattr(getattr(message, "reply_to", None), "reply_to_msg_id", None),
            "views": getattr(message, "views", None),
            "forwards": getattr(message, "forwards", None),
            "media_type": media_kind(message),
            "media_path": media_path,
        }

    async def _maybe_download(self, message: Any, channel_id: int) -> Optional[str]:
        if not self.config.download_media or not media_kind(message):
            return None
        if media_kind(message) == "webpage":
            return None
        target_dir = os.path.join(self.config.media_dir, str(channel_id))
        os.makedirs(target_dir, exist_ok=True)
        try:
            return await self.client.download_media(message, file=target_dir)
        except Exception as exc:                      # a single bad file must not stop the run
            log.warning("⚠️ media download failed for %s: %s", message.id, exc)
            return None

    def _handle_signal(self, row: Dict[str, Any]) -> Optional[str]:
        if not self.config.parse_signals:
            return None
        signal = parse_signal(row["text"])
        if not signal:
            return None
        self.store.save_signal(row["channel_id"], row["message_id"], signal.as_dict())
        return str(signal)

    async def fetch_history(self, ref: str, limit: Optional[int] = None,
                            since_last: bool = False, offset_date: Optional[datetime] = None,
                            progress_every: int = 200) -> Dict[str, Any]:
        """Download messages of one channel into the database.

        ``since_last`` continues from the newest message already stored, which
        makes repeated runs cheap and idempotent.
        """
        entity = await self.resolve(ref)
        channel_id = await self.register(entity)
        min_id = self.store.max_message_id(channel_id) if since_last else 0

        saved = seen = signals = 0
        batch: List[Dict[str, Any]] = []
        while True:
            try:
                async for message in self.client.iter_messages(
                    entity, limit=limit, min_id=min_id, offset_date=offset_date, reverse=since_last
                ):
                    seen += 1
                    media_path = await self._maybe_download(message, channel_id)
                    row = self._row(message, channel_id, media_path)
                    batch.append(row)
                    if self._handle_signal(row):
                        signals += 1
                    if len(batch) >= progress_every:
                        saved += self.store.save_messages(batch)
                        batch.clear()
                        log.info("… %s: %s read / %s new", entity_title(entity), seen, saved)
                break
            except FloodWaitError as exc:             # Telegram asked us to slow down
                log.warning("⏳ flood-wait: sleeping %s seconds", exc.seconds)
                await asyncio.sleep(exc.seconds + 1)

        saved += self.store.save_messages(batch)
        result = {
            "channel": entity_title(entity),
            "channel_id": channel_id,
            "read": seen,
            "new": saved,
            "signals": signals,
        }
        log.info("✅ %s: %s read, %s new, %s signals", result["channel"], seen, saved, signals)
        return result

    async def watch(self, refs: Iterable[str],
                    on_message: Optional[Callable[[Dict[str, Any], Any], None]] = None,
                    keywords: Optional[List[str]] = None,
                    forward_to: Optional[str] = None) -> None:
        """Listen for new posts until interrupted (Ctrl+C)."""
        entities = []
        for ref in refs:
            entity = await self.resolve(ref)
            await self.register(entity)
            entities.append(entity)
        if not entities:
            raise SystemExit("❌ No channels to watch. Pass channel names or set TELEGRAM_CHANNELS.")

        lowered = [k.lower() for k in (keywords or [])]
        forward_entity = await self.resolve(forward_to) if forward_to else None

        @self.client.on(events.NewMessage(chats=entities))
        async def _handler(event):                    # noqa: D401  (Telethon callback)
            message = event.message
            chat = await event.get_chat()
            channel_id = chat.id
            text = message.message or ""
            if lowered and not any(k in text.lower() for k in lowered):
                return
            media_path = await self._maybe_download(message, channel_id)
            row = self._row(message, channel_id, media_path)
            is_new = self.store.save_message(row)
            self.store.conn.commit()
            signal = self._handle_signal(row)

            title = entity_title(chat)
            preview = text.replace("\n", " ")[:160] or f"[{row['media_type'] or 'empty'}]"
            print(f"📩 {row['date']} | {title} | {preview}")
            if signal:
                print(f"   📊 signal: {signal}")
            if forward_entity is not None and is_new:
                try:
                    await self.client.forward_messages(forward_entity, message)
                except Exception as exc:
                    log.warning("⚠️ forward failed: %s", exc)
            if on_message:
                on_message(row, message)

        titles = ", ".join(entity_title(e) for e in entities)
        print(f"👂 Watching: {titles}\n   (Ctrl+C to stop)")
        await self.client.run_until_disconnected()
