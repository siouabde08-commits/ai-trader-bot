# -*- coding: utf-8 -*-
"""Command line interface:  python -m telegram_reader <command>"""

import argparse
import asyncio
import csv
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional

from .config import ReaderConfig
from .signals import parse_signal
from .storage import MessageStore


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("telethon").setLevel(logging.WARNING)


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    except ValueError:
        raise SystemExit(f"❌ Invalid date '{value}' (expected YYYY-MM-DD)")


def _channels_from(args, config: ReaderConfig) -> List[str]:
    """Channels given on the command line, from --from-file, or from .env."""
    refs = list(args.channels)
    if getattr(args, "from_file", None):
        from .reader import load_channel_file
        if not os.path.exists(args.from_file):
            raise SystemExit(f"❌ File not found: {args.from_file}")
        found = load_channel_file(args.from_file)
        if not found:
            raise SystemExit(f"❌ No channel found in {args.from_file} (expected @names or t.me links)")
        logging.info("📄 %s: %s channels", args.from_file, len(found))
        refs += found
    return refs or list(config.channels)


def _reader(config: ReaderConfig):
    from .reader import TelegramReader          # imported lazily so `export`/`search` work without Telethon
    return TelegramReader(config)


# --------------------------------------------------------------------- commands
async def cmd_login(args, config: ReaderConfig) -> int:
    reader = _reader(config)
    await reader.start()
    print("✅ Session saved as", f"{config.session}.session")
    await reader.stop()
    return 0


async def cmd_channels(args, config: ReaderConfig) -> int:
    reader = _reader(config)
    await reader.start()
    dialogs = await reader.list_dialogs(limit=args.limit, only_channels=not args.all)
    print(f"\n{'ID':>14}  {'KIND':<10} {'USERNAME':<24} TITLE")
    print("-" * 88)
    for dialog in dialogs:
        username = "@" + dialog["username"] if dialog["username"] else "-"
        print(f"{dialog['id']:>14}  {dialog['kind']:<10} {username:<24} {dialog['title']}")
    print(f"\n📋 {len(dialogs)} chats")
    await reader.stop()
    return 0


async def cmd_fetch(args, config: ReaderConfig) -> int:
    channels = _channels_from(args, config)
    if not channels:
        raise SystemExit("❌ No channels given. Use: fetch @channel | --from-file list.txt "
                         "(or set TELEGRAM_CHANNELS in .env)")
    config.download_media = args.media or config.download_media
    config.parse_signals = args.signals or config.parse_signals

    reader = _reader(config)
    await reader.start()
    totals = {"read": 0, "new": 0, "signals": 0}
    for ref in channels:
        try:
            result = await reader.fetch_history(
                ref,
                limit=args.limit,
                since_last=args.since_last,
                offset_date=_parse_date(args.until),
            )
        except Exception as exc:
            logging.error("❌ %s: %s", ref, exc)
            continue
        for key in totals:
            totals[key] += result[key]
    print(f"\n✅ Done: {totals['read']} read, {totals['new']} new, {totals['signals']} signals"
          f" -> {config.db_path}")
    await reader.stop()
    return 0


async def cmd_watch(args, config: ReaderConfig) -> int:
    channels = _channels_from(args, config)
    config.download_media = args.media or config.download_media
    config.parse_signals = args.signals or config.parse_signals

    reader = _reader(config)
    await reader.start()
    try:
        await reader.watch(channels, keywords=args.keyword, forward_to=args.forward_to)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n👋 Stopped")
    finally:
        await reader.stop()
    return 0


def cmd_export(args, config: ReaderConfig) -> int:
    with MessageStore(config.db_path) as store:
        channel_id = store.channel_id_for(args.channel) if args.channel else None
        if args.channel and channel_id is None:
            raise SystemExit(f"❌ Unknown channel '{args.channel}' — run `channels` or `fetch` first.")
        rows = store.query_messages(
            channel_id=channel_id, search=args.search, since=args.since,
            until=args.until, limit=args.limit, ascending=True,
        )
    if not rows:
        print("⚠️ Nothing to export")
        return 1

    records = [dict(row) for row in rows]
    out = args.output
    if args.format == "json":
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)
    elif args.format == "jsonl":
        with open(out, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    elif args.format == "csv":
        with open(out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(records[0].keys()))
            writer.writeheader()
            writer.writerows(records)
    else:                                            # txt
        with open(out, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(f"[{record['date']}] {record['channel_title'] or record['channel_id']}\n")
                fh.write((record["text"] or "").strip() + "\n")
                fh.write("-" * 60 + "\n")
    print(f"✅ Exported {len(records)} messages -> {out}")
    return 0


def cmd_search(args, config: ReaderConfig) -> int:
    with MessageStore(config.db_path) as store:
        channel_id = store.channel_id_for(args.channel) if args.channel else None
        rows = store.query_messages(
            channel_id=channel_id, search=args.query, since=args.since,
            until=args.until, limit=args.limit,
        )
    for row in rows:
        preview = " ".join((row["text"] or "").split())[:200]
        print(f"[{row['date']}] {row['channel_title'] or row['channel_id']}: {preview}")
    print(f"\n🔎 {len(rows)} matches")
    return 0


def cmd_stats(args, config: ReaderConfig) -> int:
    with MessageStore(config.db_path) as store:
        stats = store.stats()
        print(f"\n🗄️  Database: {config.db_path}")
        print(f"   channels : {stats['channels']}")
        print(f"   messages : {stats['messages']}")
        print(f"   signals  : {stats['signals']}")
        print(f"   range    : {stats['first_date']} → {stats['last_date']}")
        print(f"\n{'MESSAGES':>10}  {'USERNAME':<24} TITLE")
        print("-" * 70)
        for row in store.channels():
            username = "@" + row["username"] if row["username"] else "-"
            print(f"{row['messages']:>10}  {username:<24} {row['title']}")
    return 0


def cmd_signals(args, config: ReaderConfig) -> int:
    """Re-parse stored messages (``--rescan``) and list the extracted signals."""
    with MessageStore(config.db_path) as store:
        if args.rescan:
            found = 0
            for row in store.query_messages(limit=None, ascending=True):
                signal = parse_signal(row["text"])
                if signal and store.save_signal(row["channel_id"], row["message_id"], signal.as_dict()):
                    found += 1
            print(f"🔄 Rescan added {found} signals")
        for row in store.signals(limit=args.limit):
            entries = ", ".join(str(x) for x in json.loads(row["entries"] or "[]"))
            targets = ", ".join(str(x) for x in json.loads(row["targets"] or "[]"))
            print(f"[{row['created_at']}] {row['channel_title'] or row['channel_id']} | "
                  f"{row['side']} {row['symbol']} | entry: {entries or '-'} | "
                  f"tp: {targets or '-'} | sl: {row['stop_loss'] or '-'}")
    return 0


# ----------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="telegram_reader",
        description="📡 Read Telegram channels: download history, listen live, search and export.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    parser.add_argument("--env", default=".env", help="path to the .env file (default: .env)")
    parser.add_argument("--db", help="override the SQLite path")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="sign in once and store the session file")

    p_channels = sub.add_parser("channels", help="list chats/channels the account can read")
    p_channels.add_argument("--limit", type=int, help="max chats to list")
    p_channels.add_argument("--all", action="store_true", help="include groups and private chats")

    p_fetch = sub.add_parser("fetch", help="download channel history into the database")
    p_fetch.add_argument("channels", nargs="*", help="@username, t.me link or numeric id")
    p_fetch.add_argument("--from-file", help="read the channel list from a text file (@names / t.me links)")
    p_fetch.add_argument("--limit", type=int, default=200, help="messages per channel (default 200, 0 = all)")
    p_fetch.add_argument("--since-last", action="store_true", help="only messages newer than what is stored")
    p_fetch.add_argument("--until", help="stop at this date (YYYY-MM-DD)")
    p_fetch.add_argument("--media", action="store_true", help="download photos/documents too")
    p_fetch.add_argument("--signals", action="store_true", help="parse trading signals while fetching")

    p_watch = sub.add_parser("watch", help="listen for new posts in real time")
    p_watch.add_argument("channels", nargs="*", help="@username, t.me link or numeric id")
    p_watch.add_argument("--from-file", help="read the channel list from a text file (@names / t.me links)")
    p_watch.add_argument("--keyword", action="append", default=[], help="only keep posts containing this word (repeatable)")
    p_watch.add_argument("--forward-to", help="forward matching posts to this chat (e.g. 'me')")
    p_watch.add_argument("--media", action="store_true", help="download media of new posts")
    p_watch.add_argument("--signals", action="store_true", help="parse trading signals live")

    p_export = sub.add_parser("export", help="export stored messages")
    p_export.add_argument("-o", "--output", default="messages.json", help="output file")
    p_export.add_argument("-f", "--format", choices=["json", "jsonl", "csv", "txt"], default="json")
    p_export.add_argument("--channel", help="limit to one channel (@username, id or title)")
    p_export.add_argument("--search", help="only messages containing this text")
    p_export.add_argument("--since", help="from date (YYYY-MM-DD)")
    p_export.add_argument("--until", help="to date (YYYY-MM-DD)")
    p_export.add_argument("--limit", type=int, help="max messages")

    p_search = sub.add_parser("search", help="search the stored messages")
    p_search.add_argument("query", help="text to look for")
    p_search.add_argument("--channel", help="limit to one channel")
    p_search.add_argument("--since", help="from date (YYYY-MM-DD)")
    p_search.add_argument("--until", help="to date (YYYY-MM-DD)")
    p_search.add_argument("--limit", type=int, default=50)

    sub.add_parser("stats", help="show what the database contains")

    p_signals = sub.add_parser("signals", help="list parsed trading signals")
    p_signals.add_argument("--rescan", action="store_true", help="re-parse all stored messages first")
    p_signals.add_argument("--limit", type=int, default=50)
    return parser


ASYNC_COMMANDS = {"login": cmd_login, "channels": cmd_channels, "fetch": cmd_fetch, "watch": cmd_watch}
SYNC_COMMANDS = {"export": cmd_export, "search": cmd_search, "stats": cmd_stats, "signals": cmd_signals}


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)

    if args.command in SYNC_COMMANDS:
        # These only touch the local database, so missing API keys must not block them.
        from .config import load_env_file
        load_env_file(args.env)
        try:
            config = ReaderConfig.from_env(args.env)
        except SystemExit:
            config = ReaderConfig(api_id=0, api_hash="",
                                  db_path=os.getenv("TELEGRAM_DB", "telegram_messages.db"))
    else:
        config = ReaderConfig.from_env(args.env)

    if args.db:
        config.db_path = args.db
    if getattr(args, "limit", None) == 0:
        args.limit = None

    if args.command in ASYNC_COMMANDS:
        return asyncio.run(ASYNC_COMMANDS[args.command](args, config))
    return SYNC_COMMANDS[args.command](args, config)


if __name__ == "__main__":
    sys.exit(main())
