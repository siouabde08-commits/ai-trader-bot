# -*- coding: utf-8 -*-
"""Tests for the Telegram reader (run: python -m unittest discover tests)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telegram_reader.reader import extract_channel_refs, load_channel_file, normalize_ref
from telegram_reader.signals import parse_signal
from telegram_reader.storage import MessageStore


class SignalParsingTests(unittest.TestCase):
    def test_english_signal(self):
        signal = parse_signal(
            "🚀 LONG #BTC/USDT\nEntry: 65000 - 65500\nTargets: 66000, 67000, 68500\n"
            "SL: 63900\nLeverage: 10x"
        )
        self.assertIsNotNone(signal)
        self.assertEqual(signal.symbol, "BTC/USDT")
        self.assertEqual(signal.side, "LONG")
        self.assertEqual(signal.entries, [65000.0, 65500.0])
        self.assertEqual(signal.targets, [66000.0, 67000.0, 68500.0])
        self.assertEqual(signal.stop_loss, 63900.0)
        self.assertEqual(signal.leverage, 10.0)

    def test_short_with_numbered_targets(self):
        signal = parse_signal("SHORT ETHUSDT entry 3200 tp1: 3150 tp2: 3100 stop loss 3280")
        self.assertEqual(signal.side, "SHORT")
        self.assertEqual(signal.symbol, "ETH/USDT")
        self.assertEqual(signal.targets, [3100.0, 3150.0])
        self.assertEqual(signal.stop_loss, 3280.0)

    def test_arabic_signal(self):
        signal = parse_signal(
            "صفقة شراء BTC/USDT\nالدخول: 65000\nالأهداف: 66000 - 67000\n"
            "وقف الخسارة: 64000\nالرافعة: 5x"
        )
        self.assertEqual(signal.side, "LONG")
        self.assertEqual(signal.symbol, "BTC/USDT")
        self.assertEqual(signal.stop_loss, 64000.0)

    def test_non_signal_text_is_ignored(self):
        for text in ["Good morning everyone", "BTC is pumping right now", "", None]:
            self.assertIsNone(parse_signal(text))


class NormalizeRefTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(normalize_ref("https://t.me/durov"), "durov")
        self.assertEqual(normalize_ref("t.me/s/durov"), "durov")
        self.assertEqual(normalize_ref("@durov"), "durov")
        self.assertEqual(normalize_ref("-1001234567890"), -1001234567890)


class ChannelListTests(unittest.TestCase):
    SAMPLE = (
        "# قنوات المنتجات\n"
        "https://t.me/store_dz — ملابس\n"
        "t.me/s/another_channel\n"
        "@Third_Channel و @third_channel مكرر\n"
        "https://t.me/joinchat/AAAAAE\n"
        "-1001234567890\n"
        "سطر نصي بدون قناة\n"
    )

    def test_extracts_links_usernames_and_ids(self):
        self.assertEqual(
            extract_channel_refs(self.SAMPLE),
            ["store_dz", "another_channel", "Third_Channel", "-1001234567890"],
        )

    def test_ignores_reserved_paths(self):
        self.assertEqual(extract_channel_refs("https://t.me/joinchat/AAA https://t.me/share/url"), [])

    def test_load_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "list.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.SAMPLE)
            self.assertEqual(load_channel_file(path)[0], "store_dz")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MessageStore(os.path.join(self.tmp.name, "test.db"))
        self.store.upsert_channel(777, "signals", "Crypto Signals", "channel")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _row(self, message_id, text="hello", ts=1756548000):
        return {
            "channel_id": 777, "message_id": message_id,
            "date": "2026-08-30T10:00:00+00:00", "date_ts": ts, "text": text,
        }

    def test_insert_is_idempotent(self):
        self.assertEqual(self.store.save_messages([self._row(1), self._row(2)]), 2)
        self.assertEqual(self.store.save_messages([self._row(1), self._row(2)]), 0)
        self.assertEqual(self.store.max_message_id(777), 2)

    def test_channel_lookup(self):
        self.assertEqual(self.store.channel_id_for("@signals"), 777)
        self.assertEqual(self.store.channel_id_for("Crypto Signals"), 777)
        self.assertEqual(self.store.channel_id_for("777"), 777)
        self.assertIsNone(self.store.channel_id_for("nope"))

    def test_search_and_stats(self):
        self.store.save_messages([self._row(1, "BTC breakout"), self._row(2, "just chatting")])
        self.assertEqual(len(self.store.query_messages(search="BTC")), 1)
        self.assertEqual(self.store.stats()["messages"], 2)

    def test_signals_are_unique_per_message(self):
        signal = parse_signal("LONG BTC/USDT entry 65000 sl 63000").as_dict()
        self.assertTrue(self.store.save_signal(777, 1, signal))
        self.assertFalse(self.store.save_signal(777, 1, signal))
        self.assertEqual(len(self.store.signals()), 1)


if __name__ == "__main__":
    unittest.main()
